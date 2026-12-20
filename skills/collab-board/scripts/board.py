#!/usr/bin/env python3
"""V2.1 Maildir Cross-Session Collaboration Board CLI (stdlib-only, cross-platform).

Hot-path low-token commands:
  pull      Single-call context bundle for @Role (ROSTER + actionable tickets + sliced CONTRACT rules;
            prints single-line `EMPTY` when nothing is actionable).
  status    Zero-token global queue summary for human terminal pre-check.
  create    Create a sharded ticket in .collab/open/ (supports --rules R-01,R-03).
  update    Update caller's own target status (FIXED|ACK|BLOCKED); auto-archives all-ACK fyi.
  verify    Initiator-only pass/reject; auto-archives all-VERIFIED task;
            triggers BLOCKED_HUMAN circuit breaker when bounce_count >= 2.
  rule      Enable/disable/check workspace-scoped .agents/rules/collab-board.md (on|off|status).

Cold-path commands:
  init      Initialize <project-root>/.collab/ (+ .agents/rules/collab-board.md unless --no-rule).
  register  Register or update a member in .collab/ROSTER.md (ACTIVE|INACTIVE).
  list      Tabular overview of open tickets sorted by priority with [STALE] & [BLOCKED_HUMAN] flags.
  unlock    Clear BLOCKED_HUMAN lock after human arbitration and reset bounce_count to 0.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import secrets
import sys
import tempfile
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

VALID_ROSTER_STATUSES = {"ACTIVE", "INACTIVE"}
VALID_TYPES = {"task", "fyi"}
VALID_PRIORITIES = ("P0", "P1", "P2")
PRIORITY_RANK = {p: idx for idx, p in enumerate(VALID_PRIORITIES)}
VALID_UPDATE_STATUSES = {"FIXED", "ACK", "BLOCKED"}
BOUNCE_LIMIT = 2
LOCK_SLOTS = 16
LOCK_TIMEOUT_SECONDS = 10.0

ROLE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
TICKET_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9_-]+$")
RULE_ID_RE = re.compile(r"^R-\d+$")
CONTRACT_RULE_HEADING_RE = re.compile(r"^#{2,3}\s+(R-\d+)\s*[:：]\s*(.+?)\s*$")
ANY_HEADING_RE = re.compile(r"^#{1,3}\s+")
INLINE_RULE_RE = re.compile(r"\bR-\d{2,}\b")

MAIN_EPILOG = """\
Storage Layout (strictly scoped to <project-root>/.collab/, NEVER ~/):
  .collab/CONTRACT.md                       Static rules using `### R-01: <title>` headings
  .collab/ROSTER.md                         Member table (@Role, desc, scope, ACTIVE|INACTIVE)
  .collab/reports/                          Externalized long logs or >5 path lists
  .collab/open/<YYYYMMDD>-<from>-<4hex>.md  Active tickets (JSON frontmatter + Markdown body)
  .collab/archive/YYYY-MM/<ticket>.md       Monthly cold archive (NEVER read by default)
  .collab/.locks/                           Internal OS advisory file locks (serialized RMW)
  .agents/rules/collab-board.md             Workspace always_on anchor rule (installed by init / rule on)

Ticket Frontmatter Schema (JSON between `---` lines):
  id, type (task|fyi), priority (P0|P1|P2), title, from (@Role),
  targets ({@Role: OPEN|FIXED|VERIFIED|ACK|BLOCKED|BLOCKED_HUMAN}),
  rules ([R-01, ...]), bounce_count (int), blocked_human (bool),
  created_at, updated_at

State Machine & Rules:
  - task: OPEN -> FIXED (target via `update`) -> VERIFIED (initiator via `verify --result pass`).
          `verify` strictly requires target status == FIXED (OPEN/BLOCKED targets are rejected).
          Auto-archived to archive/YYYY-MM/ ONLY when ALL targets are VERIFIED.
          `verify --result reject` returns target to OPEN and increments bounce_count;
          bounce_count >= 2 triggers BLOCKED_HUMAN lock (all agents must stop -> human decides -> `unlock`).
  - fyi:  OPEN -> ACK (target via `update`).
          Auto-archived to archive/YYYY-MM/ ONLY when ALL targets are ACK.

Common Troubleshooting:
  - "not registered in ROSTER.md": Run `board.py register --role @Role --scope "..." --desc "..."`.
  - "expected FIXED": Target has not submitted a fix yet; wait for `update --status FIXED` before `verify`.
  - "locked in BLOCKED_HUMAN": Stop agent loop, summarize disagreement for user, update CONTRACT.md,
    then run `board.py unlock <id> --note "human decision"`.
  - "Permission denied": Only targets may call `update`; only `from` initiator may call `verify`.
  - Run `board.py <subcommand> --help` for full subcommand options and examples.
"""


@dataclass
class RosterEntry:
    role_id: str      # Canonical '@Role'
    desc: str         # 职责边界
    scope: str        # 负责目录/路径范围
    status: str       # ACTIVE | INACTIVE
    line_index: int


def _now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _now_iso() -> str:
    return _now_local().replace(microsecond=0).isoformat()


def _parse_iso(ts: str) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(ts)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_now_local().tzinfo)
        return parsed
    except (ValueError, TypeError):
        return None


def _resolve_project_root(root_arg: str | None) -> tuple[Path, Path]:
    root = Path(root_arg).resolve() if root_arg else Path.cwd().resolve()
    home = Path.home().resolve()
    if root == home:
        raise SystemExit(
            "[ERROR] Refusing to use user home directory (~/) as project root. "
            "Collaboration data must remain strictly project-scoped."
        )
    if root.parent == root:
        raise SystemExit(
            f"[ERROR] Refusing to use filesystem root ({root}) as project root."
        )
    collab_dir = (root / ".collab").resolve()
    if not collab_dir.is_relative_to(root):
        raise SystemExit("[ERROR] Resolved .collab path escapes project root.")
    return root, collab_dir


def _ensure_within(path: Path, base: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(base.resolve()):
        raise SystemExit(f"[ERROR] Path escapes .collab boundary: {resolved}")
    return resolved


def _replace_with_retry(src: str | Path, dst: Path, retries: int = 8) -> None:
    """Atomic os.replace with brief backoff for transient Windows NTFS sharing locks."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == retries - 1:
                raise
            time.sleep(0.015 * (attempt + 1))


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 LF text atomically via same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_name = fh.name
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_name, path)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _atomic_move_to_archive(src: Path, archive_root: Path, month: str | None = None) -> Path:
    """Atomically move a closed ticket from open/ into archive/YYYY-MM/."""
    target_month = month or _now_local().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", target_month):
        raise SystemExit(f"[ERROR] Invalid archive month: {target_month!r}")
    dest_dir = _ensure_within(archive_root / target_month, archive_root)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = _ensure_within(dest_dir / src.name, archive_root)
    _replace_with_retry(src, dest_path)
    return dest_path


def _ticket_lock_name(ticket_stem: str) -> str:
    """Map ticket ID to a fixed lock stripe to avoid unbounded lockfile growth and unlink races."""
    slot = zlib.crc32(ticket_stem.encode("utf-8")) % LOCK_SLOTS
    return f"ticket-{slot:02x}"


@contextlib.contextmanager
def _file_lock(
    collab_dir: Path, lock_name: str, timeout: float = LOCK_TIMEOUT_SECONDS
) -> Iterator[None]:
    """Cross-platform exclusive advisory file lock (POSIX flock / Windows msvcrt.locking).

    Locks a dedicated companion file under `.collab/.locks/` (never the target file itself) so
    `os.replace` on target files never hits Windows sharing violations, and never unlinks lockfiles
    to avoid POSIX inode-replacement races.
    """
    locks_dir = _ensure_within(collab_dir / ".locks", collab_dir)
    locks_dir.mkdir(parents=True, exist_ok=True)
    locks_gitignore = locks_dir / ".gitignore"
    if not locks_gitignore.exists():
        try:
            locks_gitignore.write_text("*\n", encoding="utf-8", newline="\n")
        except OSError:
            pass

    lock_path = _ensure_within(locks_dir / f"{lock_name}.lock", locks_dir)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SystemExit(
                        f"[ERROR] Timed out after {timeout:g}s waiting for lock `{lock_name}`."
                    )
                time.sleep(0.02)
        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _normalize_role(raw: str) -> str:
    cleaned = raw.strip().strip("`").strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    if not ROLE_PATTERN.fullmatch(cleaned):
        raise SystemExit(
            f"[ERROR] Invalid Role ID: {raw!r}. Use letters, digits, '_' or '-' (e.g. @Art, @Code)."
        )
    return f"@{cleaned}"


def _parse_rules_arg(raw_rules: str | None) -> list[str]:
    if not raw_rules:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for token in raw_rules.split(","):
        rule_id = token.strip().upper()
        if not rule_id:
            continue
        if not RULE_ID_RE.fullmatch(rule_id):
            raise SystemExit(
                f"[ERROR] Invalid rule ID {token.strip()!r}. Expected format like R-01, R-02."
            )
        if rule_id not in seen:
            seen.add(rule_id)
            result.append(rule_id)
    return result


def _clean_md_cell(text: str) -> str:
    return text.replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _parse_roster(roster_path: Path) -> tuple[list[str], list[RosterEntry], int | None, int | None]:
    if not roster_path.exists():
        raise SystemExit("[ERROR] .collab/ROSTER.md not found. Run `board.py init` first.")
    lines = roster_path.read_text(encoding="utf-8").splitlines()
    entries: list[RosterEntry] = []
    table_header: int | None = None
    table_end: int | None = None

    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if table_header is None:
                if len(cells) >= 4 and cells[0].lower() == "role id":
                    table_header = i
                    table_end = i + 1
            else:
                if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
                    table_end = i + 1
                elif len(cells) >= 4:
                    role_id = _normalize_role(cells[0])
                    desc = cells[1]
                    scope = cells[2]
                    status = cells[3].strip("`").strip().upper()
                    entries.append(
                        RosterEntry(
                            role_id=role_id,
                            desc=desc,
                            scope=scope,
                            status=status,
                            line_index=i,
                        )
                    )
                    table_end = i + 1
        elif table_header is not None and stripped != "":
            break

    return lines, entries, table_header, table_end


def _roster_lookup(entries: list[RosterEntry]) -> dict[str, RosterEntry]:
    return {e.role_id.lower(): e for e in entries}


def _parse_contract_rules(contract_path: Path) -> dict[str, str]:
    """Slice `## R-XX: ...` or `### R-XX: ...` sections from .collab/CONTRACT.md."""
    if not contract_path.exists():
        return {}
    lines = contract_path.read_text(encoding="utf-8").splitlines()
    rules: dict[str, str] = {}
    i = 0
    total = len(lines)
    while i < total:
        m = CONTRACT_RULE_HEADING_RE.match(lines[i])
        if m:
            rule_id = m.group(1).upper()
            start = i
            i += 1
            while i < total:
                nxt = lines[i]
                if ANY_HEADING_RE.match(nxt) or nxt.strip() == "---":
                    break
                i += 1
            end = i
            while end > start + 1 and lines[end - 1].strip() == "":
                end -= 1
            rules[rule_id] = "\n".join(lines[start:end])
            continue
        i += 1
    return rules


def _load_ticket(ticket_path: Path) -> tuple[dict[str, object], str]:
    """Parse JSON frontmatter delimited by '---' lines and return (meta, body)."""
    text = ticket_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SystemExit(f"[ERROR] Missing opening '---' frontmatter in {ticket_path.name}")
    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        raise SystemExit(f"[ERROR] Missing closing '---' frontmatter in {ticket_path.name}")

    raw_json = "\n".join(lines[1:closing_idx])
    try:
        meta = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ERROR] Corrupted JSON frontmatter in {ticket_path.name}: {exc}") from exc
    if not isinstance(meta, dict):
        raise SystemExit(f"[ERROR] Frontmatter root in {ticket_path.name} must be a JSON object.")

    body = "\n".join(lines[closing_idx + 1 :]).lstrip("\n")
    return meta, body


def _serialize_ticket(meta: dict[str, object], body: str) -> str:
    """Serialize metadata as indented UTF-8 JSON frontmatter + Markdown body."""
    ordered_keys = (
        "id",
        "type",
        "priority",
        "title",
        "from",
        "targets",
        "rules",
        "bounce_count",
        "blocked_human",
        "created_at",
        "updated_at",
    )
    ordered: dict[str, object] = {}
    for k in ordered_keys:
        if k in meta:
            ordered[k] = meta[k]
    for k, v in meta.items():
        if k not in ordered:
            ordered[k] = v

    front = json.dumps(ordered, ensure_ascii=False, indent=2)
    clean_body = body.strip("\n")
    return f"---\n{front}\n---\n\n{clean_body}\n"


def _append_log(body: str, timestamp: str, actor: str, action: str, note: str) -> str:
    clean_note = note.replace("\r", " ").replace("\n", " ").strip()
    log_line = f"- `{timestamp}` `[{actor}]` `{action}`: {clean_note}"
    trimmed = body.rstrip("\n")
    if "## 处理记录" in trimmed:
        return f"{trimmed}\n{log_line}"
    return f"{trimmed}\n\n## 处理记录\n\n{log_line}"


def _normalize_ticket_stem(raw_id: str) -> str:
    stem = raw_id.strip()
    if stem.endswith(".md"):
        stem = stem[:-3]
    if not TICKET_ID_SAFE_RE.fullmatch(stem):
        raise SystemExit(f"[ERROR] Invalid ticket ID: {raw_id!r}")
    return stem


def _resolve_open_ticket(open_dir: Path, raw_id: str) -> Path:
    stem = _normalize_ticket_stem(raw_id)
    candidate = _ensure_within(open_dir / f"{stem}.md", open_dir)
    if not candidate.exists():
        raise SystemExit(f"[ERROR] Open ticket not found: .collab/open/{stem}.md")
    return candidate


def _match_key_ci(mapping: dict[str, str], role: str) -> str | None:
    target_lower = role.lower()
    for k in mapping:
        if k.lower() == target_lower:
            return k
    return None


def _compute_ticket_flags(
    meta: dict[str, object],
    roster_map: dict[str, RosterEntry],
    now: dt.datetime,
    stale_days: float,
) -> tuple[bool, list[str]]:
    """Return (blocked_human, stale_reasons)."""
    targets = meta.get("targets")
    if not isinstance(targets, dict):
        targets = {}
    ticket_type = str(meta.get("type", "task")).lower()
    blocked_human = bool(meta.get("blocked_human", False)) or any(
        str(v) == "BLOCKED_HUMAN" for v in targets.values()
    )
    updated_at = str(meta.get("updated_at", meta.get("created_at", "")))
    updated_dt = _parse_iso(updated_at)

    stale_reasons: list[str] = []
    if updated_dt is not None:
        age_days = (now - updated_dt).total_seconds() / 86400.0
        if age_days >= stale_days:
            stale_reasons.append(f"idle {age_days:.1f}d>={stale_days:g}d")

    closed_state = "VERIFIED" if ticket_type == "task" else "ACK"
    for t_role, t_status in targets.items():
        if str(t_status) == closed_state:
            continue
        member = roster_map.get(t_role.lower())
        if member is None:
            stale_reasons.append(f"unregistered:{t_role}")
        elif member.status == "INACTIVE":
            stale_reasons.append(f"inactive:{t_role}")

    return blocked_human, stale_reasons


def _extract_ticket_rules(meta: dict[str, object], body: str) -> list[str]:
    """Use explicit metadata `rules` when present; fallback to inline R-XX scan if empty."""
    raw_rules = meta.get("rules")
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(raw_rules, list) and raw_rules:
        for item in raw_rules:
            rid = str(item).strip().upper()
            if RULE_ID_RE.fullmatch(rid) and rid not in seen:
                seen.add(rid)
                out.append(rid)
        return out

    for match in INLINE_RULE_RE.findall(body):
        rid = match.upper()
        if rid not in seen:
            seen.add(rid)
            out.append(rid)
    return out


def _workspace_rule_path(root: Path) -> Path:
    return _ensure_within(root / ".agents" / "rules" / "collab-board.md", root)


def _install_workspace_rule(root: Path, templates_dir: Path, force: bool = False) -> str:
    """Install workspace-scoped always_on anchor rule; returns created|updated|exists."""
    rule_path = _workspace_rule_path(root)
    existed = rule_path.exists()
    if existed and not force:
        return "exists"
    rule_text = (
        (templates_dir / "RULE.template.md")
        .read_text(encoding="utf-8")
        .replace("{{BOARD_PY}}", Path(__file__).resolve().as_posix())
    )
    _atomic_write_text(rule_path, rule_text)
    return "updated" if existed else "created"


def cmd_init(args: argparse.Namespace) -> int:
    root, collab_dir = _resolve_project_root(args.root)
    templates_dir = Path(__file__).resolve().parent.parent / "templates"
    project_name = args.project_name or root.name
    today = _now_local().date().isoformat()

    contract_path = _ensure_within(collab_dir / "CONTRACT.md", collab_dir)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)
    archive_dir = _ensure_within(collab_dir / "archive", collab_dir)
    reports_dir = _ensure_within(collab_dir / "reports", collab_dir)

    if not args.force and (contract_path.exists() or roster_path.exists()):
        print("ERROR init: .collab/CONTRACT.md or ROSTER.md already exists (use --force to overwrite).")
        return 1

    collab_dir.mkdir(parents=True, exist_ok=True)
    open_dir.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    contract_text = (
        (templates_dir / "CONTRACT.template.md")
        .read_text(encoding="utf-8")
        .replace("{{PROJECT_NAME}}", project_name)
        .replace("{{DATE}}", today)
    )
    roster_text = (
        (templates_dir / "ROSTER.template.md")
        .read_text(encoding="utf-8")
        .replace("{{PROJECT_NAME}}", project_name)
        .replace("{{DATE}}", today)
    )

    _atomic_write_text(contract_path, contract_text)
    _atomic_write_text(roster_path, roster_text)

    if args.no_rule:
        print("OK init .collab/ (CONTRACT.md, ROSTER.md, open/, archive/, reports/)")
        print("TIP: 个人多会话请将 .collab/ 加入 .gitignore；如需工作区防遗忘规则可运行 board.py rule on。")
    else:
        _install_workspace_rule(root, templates_dir, force=args.force)
        print("OK init .collab/ + .agents/rules/collab-board.md")
        print("TIP: 个人多会话请将 .collab/ 与 .agents/rules/collab-board.md 加入 .gitignore；团队协作请纳入 Git 并完善 CONTRACT.md。")
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    _, collab_dir = _resolve_project_root(args.root)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    if not roster_path.exists():
        raise SystemExit("[ERROR] .collab/ROSTER.md not found. Run `board.py init` first.")

    role_id = _normalize_role(args.role)
    status = args.status.strip().upper()
    if status not in VALID_ROSTER_STATUSES:
        raise SystemExit(f"[ERROR] Invalid status: {status!r}. Allowed: ACTIVE, INACTIVE.")

    with _file_lock(collab_dir, "roster"):
        lines, entries, table_header, table_end = _parse_roster(roster_path)
        if table_header is None or table_end is None:
            raise SystemExit("[ERROR] Roster table header (`| Role ID | ... |`) not found in .collab/ROSTER.md.")

        lookup = _roster_lookup(entries)
        existing = lookup.get(role_id.lower())

        if existing is None:
            if not args.scope or not args.desc:
                raise SystemExit("[ERROR] Registering a new role requires both --scope and --desc.")
            desc = _clean_md_cell(args.desc)
            scope_clean = _clean_md_cell(args.scope)
            if not scope_clean.startswith("`"):
                scope_clean = f"`{scope_clean}`"
            new_row = f"| `{role_id}` | {desc} | {scope_clean} | `{status}` |"
            lines.insert(table_end, new_row)
            action = "added"
            final_role = role_id
        else:
            final_role = existing.role_id
            desc = _clean_md_cell(args.desc) if args.desc else existing.desc
            if args.scope:
                scope_clean = _clean_md_cell(args.scope)
                if not scope_clean.startswith("`"):
                    scope_clean = f"`{scope_clean}`"
            else:
                scope_clean = existing.scope
            updated_row = f"| `{final_role}` | {desc} | {scope_clean} | `{status}` |"
            lines[existing.line_index] = updated_row
            action = "updated"

        _atomic_write_text(roster_path, "\n".join(lines).rstrip() + "\n")

    print(f"OK register {final_role} [{status}] scope={scope_clean.strip('`')} ({action})")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    _, collab_dir = _resolve_project_root(args.root)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)
    archive_dir = _ensure_within(collab_dir / "archive", collab_dir)
    open_dir.mkdir(parents=True, exist_ok=True)

    _, roster_entries, _, _ = _parse_roster(roster_path)
    roster_map = _roster_lookup(roster_entries)

    from_role_norm = _normalize_role(args.from_role)
    from_member = roster_map.get(from_role_norm.lower())
    if from_member is None:
        raise SystemExit(
            f"[ERROR] Initiator {from_role_norm} is not registered in .collab/ROSTER.md. "
            "Run `board.py register` first."
        )
    if from_member.status != "ACTIVE":
        raise SystemExit(
            f"[ERROR] Initiator {from_member.role_id} is {from_member.status} in ROSTER.md."
        )
    from_role = from_member.role_id

    raw_targets = [t.strip() for t in args.to.split(",") if t.strip()]
    if not raw_targets:
        raise SystemExit("[ERROR] --to must specify at least one target role (e.g. @Art or @Art,@Audio).")

    targets: dict[str, str] = {}
    for rt in raw_targets:
        t_norm = _normalize_role(rt)
        t_member = roster_map.get(t_norm.lower())
        if t_member is None:
            raise SystemExit(
                f"[ERROR] Target {t_norm} is not registered in .collab/ROSTER.md. "
                "Register the role before assigning tickets."
            )
        if t_member.status != "ACTIVE":
            raise SystemExit(
                f"[ERROR] Target {t_member.role_id} is {t_member.status} in ROSTER.md; cannot assign new tickets."
            )
        if t_member.role_id.lower() == from_role.lower():
            raise SystemExit(
                f"[ERROR] Self-assignment is not allowed ({from_role} -> {t_member.role_id})."
            )
        targets[t_member.role_id] = "OPEN"

    ticket_type = args.type.strip().lower()
    if ticket_type not in VALID_TYPES:
        raise SystemExit(f"[ERROR] Invalid --type {ticket_type!r}. Allowed: task, fyi.")

    priority = args.priority.strip().upper()
    if priority not in PRIORITY_RANK:
        raise SystemExit(f"[ERROR] Invalid --priority {priority!r}. Allowed: P0, P1, P2.")

    rules = _parse_rules_arg(args.rules)

    title = args.title.replace("\r", " ").replace("\n", " ").strip()
    if not title:
        raise SystemExit("[ERROR] --title must not be empty.")

    if args.body_file:
        body_input = Path(args.body_file).read_text(encoding="utf-8").strip()
    elif args.body is not None:
        body_input = args.body.replace("\\n", "\n").strip()
    else:
        raise SystemExit("[ERROR] Provide either --body or --body-file.")

    now = _now_local()
    now_iso = now.replace(microsecond=0).isoformat()
    date_tag = now.strftime("%Y%m%d")
    month_tag = now.strftime("%Y-%m")
    from_slug = from_role.lstrip("@").lower()

    target_str = ",".join(targets.keys())
    rule_suffix = f", rules=`{','.join(rules)}`" if rules else ""

    with _file_lock(collab_dir, "create"):
        ticket_id = ""
        ticket_path: Path | None = None
        for _ in range(32):
            candidate_id = f"{date_tag}-{from_slug}-{secrets.token_hex(2)}"
            cand_open = _ensure_within(open_dir / f"{candidate_id}.md", collab_dir)
            cand_arch = archive_dir / month_tag / f"{candidate_id}.md"
            if not cand_open.exists() and not cand_arch.exists():
                ticket_id = candidate_id
                ticket_path = cand_open
                break
        if ticket_path is None:
            raise SystemExit("[ERROR] Failed to allocate a unique ticket ID after 32 attempts.")

        meta: dict[str, object] = {
            "id": ticket_id,
            "type": ticket_type,
            "priority": priority,
            "title": title,
            "from": from_role,
            "targets": targets,
            "rules": rules,
            "bounce_count": 0,
            "blocked_human": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        body = (
            f"## 问题描述与期望规范\n\n{body_input}\n\n"
            f"## 处理记录\n\n"
            f"- `{now_iso}` `[{from_role}]` `CREATE`: 创建单据（priority=`{priority}`, type=`{ticket_type}`, targets=`{target_str}`{rule_suffix}）"
        )
        _atomic_write_text(ticket_path, _serialize_ticket(meta, body))

    rules_part = f" rules={','.join(rules)}" if rules else ""
    print(f"OK create {ticket_id} [{priority}][{ticket_type}] -> {target_str}{rules_part}")
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    """Single-call hot-path pull: ROSTER + actionable tickets + sliced CONTRACT rules, or `EMPTY`."""
    _, collab_dir = _resolve_project_root(args.root)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    contract_path = _ensure_within(collab_dir / "CONTRACT.md", collab_dir)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)

    _, roster_entries, _, _ = _parse_roster(roster_path)
    roster_map = _roster_lookup(roster_entries)
    role_norm = _normalize_role(args.for_role)
    role_lower = role_norm.lower()
    stale_days = float(args.stale_days)
    now = _now_local()

    matched: list[dict[str, object]] = []
    if open_dir.exists():
        for md_file in sorted(open_dir.glob("*.md")):
            meta, body = _load_ticket(md_file)
            targets = meta.get("targets")
            if not isinstance(targets, dict):
                targets = {}
            from_role = str(meta.get("from", ""))
            ticket_type = str(meta.get("type", "task")).lower()
            priority = str(meta.get("priority", "P2")).upper()

            blocked_human, stale_reasons = _compute_ticket_flags(meta, roster_map, now, stale_days)

            target_key = _match_key_ci(targets, role_norm)
            is_initiator = from_role.lower() == role_lower
            is_involved = is_initiator or (target_key is not None)

            actions: list[str] = []
            if blocked_human and is_involved:
                actions.append("BLOCKED_HUMAN")
            if not blocked_human:
                if target_key is not None and str(targets[target_key]) == "OPEN":
                    actions.append("TODO")
                if is_initiator and ticket_type == "task" and any(
                    str(v) == "FIXED" for v in targets.values()
                ):
                    actions.append("TO_VERIFY")

            if not actions:
                continue

            matched.append(
                {
                    "id": str(meta.get("id", md_file.stem)),
                    "priority": priority,
                    "priority_rank": PRIORITY_RANK.get(priority, 99),
                    "type": ticket_type,
                    "title": str(meta.get("title", "")),
                    "from": from_role,
                    "targets": targets,
                    "bounce_count": int(meta.get("bounce_count", 0)),
                    "blocked_human": blocked_human,
                    "stale_reasons": stale_reasons,
                    "actions": actions,
                    "updated_at": str(meta.get("updated_at", meta.get("created_at", ""))),
                    "rules": _extract_ticket_rules(meta, body),
                    "body": body.strip(),
                }
            )

    if not matched:
        print("EMPTY")
        return 0

    matched.sort(key=lambda r: (r["priority_rank"], str(r["updated_at"]), str(r["id"])))

    # 1. Single-line roster summary
    roster_summary = ", ".join(f"{m.role_id}({m.status})" for m in roster_entries)
    print(f"ROSTER: {roster_summary}")

    # 2. Inline actionable tickets sorted by priority
    referenced_rules: list[str] = []
    seen_rules: set[str] = set()
    for item in matched:
        tags = [f"[{item['priority']}]", f"[{item['type']}]"]
        for act in item["actions"]:
            tags.append(f"[{act}]")
        if item["stale_reasons"]:
            tags.append("[STALE]")
        targets_dict = item["targets"]
        assert isinstance(targets_dict, dict)
        t_str = ",".join(f"{k}:{v}" for k, v in targets_dict.items())
        rule_list = item["rules"]
        assert isinstance(rule_list, list)
        for rid in rule_list:
            if rid not in seen_rules:
                seen_rules.add(rid)
                referenced_rules.append(rid)
        rules_str = f" | rules={','.join(rule_list)}" if rule_list else ""
        stale_str = f" | stale={'; '.join(item['stale_reasons'])}" if item["stale_reasons"] else ""

        print("---")
        print(
            f"{''.join(tags)} {item['id']} | {item['title']} | from={item['from']} "
            f"| targets={t_str}{rules_str} | bounce={item['bounce_count']}{stale_str}"
        )
        if item["blocked_human"]:
            print("!! BLOCKED_HUMAN: 立即停手，汇总分歧交由人类裁决并修订 CONTRACT.md 后再执行 unlock。")
        print(item["body"])

    # 3. Deduplicated sliced contract rules
    if referenced_rules:
        contract_rules = _parse_contract_rules(contract_path)
        print("=== CONTRACT RULES ===")
        for rid in referenced_rules:
            if rid in contract_rules:
                print(contract_rules[rid])
            else:
                print(f"### {rid}: [NOT FOUND in .collab/CONTRACT.md]")

    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Zero-token single-line global queue summary for human terminal pre-check."""
    _, collab_dir = _resolve_project_root(args.root)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)

    _, roster_entries, _, _ = _parse_roster(roster_path)
    roster_map = _roster_lookup(roster_entries)
    stale_days = float(args.stale_days)
    now = _now_local()

    role_order: list[str] = [m.role_id for m in roster_entries]
    open_counts: dict[str, int] = {r: 0 for r in role_order}
    verify_counts: dict[str, int] = {r: 0 for r in role_order}
    stale_total = 0
    blocked_total = 0

    def _canonical(role: str) -> str:
        m = roster_map.get(role.lower())
        if m is not None:
            return m.role_id
        if role not in open_counts:
            role_order.append(role)
            open_counts[role] = 0
            verify_counts[role] = 0
        return role

    if open_dir.exists():
        for md_file in sorted(open_dir.glob("*.md")):
            meta, _ = _load_ticket(md_file)
            targets = meta.get("targets")
            if not isinstance(targets, dict):
                targets = {}
            ticket_type = str(meta.get("type", "task")).lower()
            from_role = _canonical(str(meta.get("from", "")))

            blocked_human, stale_reasons = _compute_ticket_flags(meta, roster_map, now, stale_days)
            if stale_reasons:
                stale_total += 1
            if blocked_human:
                blocked_total += 1
                continue

            for t_role, t_status in targets.items():
                canon = _canonical(t_role)
                if str(t_status) == "OPEN":
                    open_counts[canon] += 1

            if ticket_type == "task" and any(str(v) == "FIXED" for v in targets.values()):
                verify_counts[from_role] += 1

    parts: list[str] = []
    for role in role_order:
        member = roster_map.get(role.lower())
        is_active = member is None or member.status == "ACTIVE"
        if is_active or open_counts[role] > 0 or verify_counts[role] > 0:
            suffix = "(INACTIVE)" if not is_active else ""
            parts.append(f"{role}{suffix}: {open_counts[role]} open, {verify_counts[role]} to-verify")

    parts.append(f"Stale: {stale_total}")
    parts.append(f"Blocked: {blocked_total}")
    print(" | ".join(parts))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    _, collab_dir = _resolve_project_root(args.root)
    roster_path = _ensure_within(collab_dir / "ROSTER.md", collab_dir)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)

    _, roster_entries, _, _ = _parse_roster(roster_path)
    roster_map = _roster_lookup(roster_entries)

    for_filter = _normalize_role(args.for_role).lower() if args.for_role else None
    from_filter = _normalize_role(args.from_role).lower() if args.from_role else None
    stale_days = float(args.stale_days)
    now = _now_local()

    records: list[dict[str, object]] = []
    if open_dir.exists():
        for md_file in sorted(open_dir.glob("*.md")):
            meta, body = _load_ticket(md_file)
            targets = meta.get("targets")
            if not isinstance(targets, dict):
                targets = {}
            from_role = str(meta.get("from", ""))
            if for_filter is not None and _match_key_ci(targets, f"@{for_filter.lstrip('@')}") is None:
                continue
            if from_filter is not None and from_role.lower() != from_filter:
                continue

            ticket_type = str(meta.get("type", "task"))
            priority = str(meta.get("priority", "P2")).upper()
            bounce_count = int(meta.get("bounce_count", 0))
            updated_at = str(meta.get("updated_at", meta.get("created_at", "")))
            blocked_human, stale_reasons = _compute_ticket_flags(meta, roster_map, now, stale_days)

            flags: list[str] = []
            if blocked_human:
                flags.append("[BLOCKED_HUMAN]")
            if stale_reasons:
                flags.append("[STALE]")

            records.append(
                {
                    "id": str(meta.get("id", md_file.stem)),
                    "priority": priority,
                    "priority_rank": PRIORITY_RANK.get(priority, 99),
                    "type": ticket_type,
                    "from": from_role,
                    "targets": targets,
                    "rules": _extract_ticket_rules(meta, body),
                    "bounce_count": bounce_count,
                    "blocked_human": blocked_human,
                    "stale": bool(stale_reasons),
                    "stale_reasons": stale_reasons,
                    "flags": flags,
                    "updated_at": updated_at,
                    "title": str(meta.get("title", "")),
                }
            )

    records.sort(key=lambda r: (r["priority_rank"], str(r["updated_at"]), str(r["id"])))

    if args.json:
        for r in records:
            r.pop("priority_rank", None)
        print(json.dumps({"ok": True, "count": len(records), "tickets": records}, ensure_ascii=False, indent=2))
        return 0

    if not records:
        print("EMPTY")
        return 0

    print("| ID | Pri | Type | From | Targets | Rules | Bounce | Flags | Updated | Title |")
    print("| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |")
    for r in records:
        targets_dict = r["targets"]
        assert isinstance(targets_dict, dict)
        t_summary = ", ".join(f"{k}:{v}" for k, v in targets_dict.items())
        rule_list = r["rules"]
        assert isinstance(rule_list, list)
        r_summary = ",".join(rule_list) if rule_list else "-"
        flag_str = " ".join(r["flags"]) if r["flags"] else "-"
        if r["stale_reasons"]:
            flag_str += f" ({'; '.join(r['stale_reasons'])})"
        updated_short = str(r["updated_at"])[:16].replace("T", " ")
        print(
            f"| `{r['id']}` | `{r['priority']}` | `{r['type']}` | `{r['from']}` "
            f"| {t_summary} | {r_summary} | {r['bounce_count']} | {flag_str} | `{updated_short}` | {r['title']} |"
        )
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    root, collab_dir = _resolve_project_root(args.root)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)
    archive_dir = _ensure_within(collab_dir / "archive", collab_dir)

    stem = _normalize_ticket_stem(args.id)
    actor = _normalize_role(args.by)
    new_status = args.status.strip().upper()
    if new_status not in VALID_UPDATE_STATUSES:
        raise SystemExit(f"[ERROR] Invalid --status {new_status!r}. Allowed: FIXED, ACK, BLOCKED.")

    with _file_lock(collab_dir, _ticket_lock_name(stem)):
        ticket_path = _resolve_open_ticket(open_dir, stem)
        meta, body = _load_ticket(ticket_path)
        ticket_id = str(meta.get("id", ticket_path.stem))

        if bool(meta.get("blocked_human", False)):
            print(f"ERROR BLOCKED_HUMAN {ticket_id}: locked after bounce >= {BOUNCE_LIMIT}; escalate to human and run unlock.")
            return 1

        targets = meta.get("targets")
        if not isinstance(targets, dict):
            raise SystemExit(f"[ERROR] Invalid targets map in {ticket_path.name}")

        target_key = _match_key_ci(targets, actor)
        if target_key is None:
            raise SystemExit(
                f"[ERROR] Permission denied: {actor} is not listed in targets ({', '.join(targets.keys())})."
            )

        ticket_type = str(meta.get("type", "")).lower()
        if ticket_type == "task" and new_status == "ACK":
            raise SystemExit("[ERROR] Cannot use ACK on a `task` ticket; use FIXED or BLOCKED.")
        if ticket_type == "fyi" and new_status == "FIXED":
            raise SystemExit("[ERROR] Cannot use FIXED on an `fyi` ticket; use ACK or BLOCKED.")

        if str(targets[target_key]) == "VERIFIED":
            raise SystemExit(f"[ERROR] Target {target_key} is already VERIFIED and cannot be overwritten.")

        now_iso = _now_iso()
        targets[target_key] = new_status
        meta["updated_at"] = now_iso
        body = _append_log(body, now_iso, target_key, new_status, args.note)

        if ticket_type == "fyi" and targets and all(str(st) == "ACK" for st in targets.values()):
            month_tag = _now_local().strftime("%Y-%m")
            body = _append_log(
                body,
                now_iso,
                "SYSTEM",
                "ARCHIVED",
                f"All recipients ACKed fyi; automatically archived to .collab/archive/{month_tag}/.",
            )
            _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
            dest_path = _atomic_move_to_archive(ticket_path, archive_dir, month=month_tag)
            archive_rel = str(dest_path.relative_to(root)).replace("\\", "/")
            print(f"OK update {ticket_id} {target_key}={new_status} (ARCHIVED -> {archive_rel})")
        else:
            _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
            print(f"OK update {ticket_id} {target_key}={new_status}")

    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    root, collab_dir = _resolve_project_root(args.root)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)
    archive_dir = _ensure_within(collab_dir / "archive", collab_dir)

    stem = _normalize_ticket_stem(args.id)
    actor = _normalize_role(args.by)
    target_req = _normalize_role(args.target)
    result = args.result.strip().lower()
    if result not in {"pass", "reject"}:
        raise SystemExit(f"[ERROR] Invalid --result {result!r}. Allowed: pass, reject.")

    with _file_lock(collab_dir, _ticket_lock_name(stem)):
        ticket_path = _resolve_open_ticket(open_dir, stem)
        meta, body = _load_ticket(ticket_path)
        ticket_id = str(meta.get("id", ticket_path.stem))

        if bool(meta.get("blocked_human", False)):
            print(f"ERROR BLOCKED_HUMAN {ticket_id}: locked after bounce >= {BOUNCE_LIMIT}; escalate to human and run unlock.")
            return 1

        ticket_type = str(meta.get("type", "")).lower()
        if ticket_type != "task":
            raise SystemExit(
                f"[ERROR] `verify` only applies to `task` tickets ({ticket_id} is `{ticket_type}`)."
            )

        initiator = str(meta.get("from", ""))
        if actor.lower() != initiator.lower():
            raise SystemExit(
                f"[ERROR] Permission denied: only initiator {initiator} may call `verify` (got {actor})."
            )

        targets = meta.get("targets")
        if not isinstance(targets, dict):
            raise SystemExit(f"[ERROR] Invalid targets map in {ticket_path.name}")

        target_key = _match_key_ci(targets, target_req)
        if target_key is None:
            raise SystemExit(
                f"[ERROR] Target {target_req} is not in ticket targets ({', '.join(targets.keys())})."
            )

        current_status = str(targets[target_key]).upper()
        if current_status == "VERIFIED":
            raise SystemExit(f"[ERROR] Target {target_key} is already VERIFIED.")
        if current_status != "FIXED":
            raise SystemExit(
                f"[ERROR] Cannot verify {target_key}: current status is {current_status}, expected FIXED. "
                f"Wait for {target_key} to submit `update --status FIXED` first."
            )

        now_iso = _now_iso()
        meta["updated_at"] = now_iso

        if result == "pass":
            targets[target_key] = "VERIFIED"
            body = _append_log(body, now_iso, initiator, f"VERIFY PASS {target_key}", args.note)
            if targets and all(str(st) == "VERIFIED" for st in targets.values()):
                month_tag = _now_local().strftime("%Y-%m")
                body = _append_log(
                    body,
                    now_iso,
                    "SYSTEM",
                    "ARCHIVED",
                    f"All recipients VERIFIED; automatically archived to .collab/archive/{month_tag}/.",
                )
                _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
                dest_path = _atomic_move_to_archive(ticket_path, archive_dir, month=month_tag)
                archive_rel = str(dest_path.relative_to(root)).replace("\\", "/")
                print(f"OK verify {ticket_id} {target_key}=VERIFIED (ARCHIVED -> {archive_rel})")
                print("NEXT: 评估是否属可复发规范漏洞；若是，提议向 .collab/CONTRACT.md 新增 ### R-XX: 条款。")
            else:
                _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
                pending = ",".join(f"{k}:{v}" for k, v in targets.items() if str(v) != "VERIFIED")
                print(f"OK verify {ticket_id} {target_key}=VERIFIED (PENDING: {pending})")
            return 0

        # result == "reject"
        bounce_count = int(meta.get("bounce_count", 0)) + 1
        meta["bounce_count"] = bounce_count
        body = _append_log(
            body, now_iso, initiator, f"VERIFY REJECT {target_key} (bounce #{bounce_count})", args.note
        )
        if bounce_count >= BOUNCE_LIMIT:
            meta["blocked_human"] = True
            targets[target_key] = "BLOCKED_HUMAN"
            body = _append_log(
                body,
                now_iso,
                "SYSTEM",
                "BLOCKED_HUMAN",
                (
                    f"bounce_count reached {bounce_count} (>={BOUNCE_LIMIT}); anti-ping-pong circuit breaker triggered. "
                    "All agents MUST stop editing/re-assigning and escalate to human arbitration."
                ),
            )
            _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
            print(f"ALERT BLOCKED_HUMAN {ticket_id} {target_key}=BLOCKED_HUMAN (bounce={bounce_count}/{BOUNCE_LIMIT})")
            print("STOP: 禁止继续派单或修改，立即向用户汇报分歧，裁决并修订 CONTRACT.md 后执行 unlock。")
        else:
            targets[target_key] = "OPEN"
            _atomic_write_text(ticket_path, _serialize_ticket(meta, body))
            print(f"OK verify {ticket_id} {target_key}=OPEN (REJECT bounce={bounce_count}/{BOUNCE_LIMIT})")
    return 0


def cmd_unlock(args: argparse.Namespace) -> int:
    _, collab_dir = _resolve_project_root(args.root)
    open_dir = _ensure_within(collab_dir / "open", collab_dir)

    stem = _normalize_ticket_stem(args.id)
    actor = _normalize_role(args.by) if args.by else "HUMAN"

    with _file_lock(collab_dir, _ticket_lock_name(stem)):
        ticket_path = _resolve_open_ticket(open_dir, stem)
        meta, body = _load_ticket(ticket_path)
        ticket_id = str(meta.get("id", ticket_path.stem))

        targets = meta.get("targets")
        if not isinstance(targets, dict):
            raise SystemExit(f"[ERROR] Invalid targets map in {ticket_path.name}")

        is_locked = bool(meta.get("blocked_human", False)) or any(
            str(v) == "BLOCKED_HUMAN" for v in targets.values()
        )
        if not is_locked:
            print(f"ERROR unlock {ticket_id}: ticket is not in BLOCKED_HUMAN state.")
            return 1

        now_iso = _now_iso()
        meta["blocked_human"] = False
        meta["bounce_count"] = 0
        meta["updated_at"] = now_iso

        restored: list[str] = []
        for k, v in list(targets.items()):
            if str(v) in {"BLOCKED_HUMAN", "BLOCKED"}:
                targets[k] = "OPEN"
                restored.append(k)

        body = _append_log(body, now_iso, actor, "UNLOCK -> OPEN", args.note)
        _atomic_write_text(ticket_path, _serialize_ticket(meta, body))

    restored_str = ",".join(restored) if restored else "none"
    print(f"OK unlock {ticket_id} restored={restored_str} -> OPEN (bounce=0)")
    return 0


def cmd_rule(args: argparse.Namespace) -> int:
    """Manage workspace-scoped .agents/rules/collab-board.md (on|off|status)."""
    root, _ = _resolve_project_root(args.root)
    templates_dir = Path(__file__).resolve().parent.parent / "templates"
    rule_path = _workspace_rule_path(root)
    action = args.rule_action

    if action == "status":
        if rule_path.exists():
            print("RULE: ON (.agents/rules/collab-board.md)")
        else:
            print("RULE: OFF")
        return 0

    if action == "on":
        outcome = _install_workspace_rule(root, templates_dir, force=args.force)
        if outcome == "exists":
            print("OK rule on .agents/rules/collab-board.md (already enabled)")
        elif outcome == "updated":
            print("OK rule on .agents/rules/collab-board.md (updated)")
        else:
            print("OK rule on .agents/rules/collab-board.md")
        return 0

    # action == "off"
    if not rule_path.exists():
        print("OK rule off (already absent)")
        return 0

    rule_path.unlink()
    rules_dir = rule_path.parent
    agents_dir = rules_dir.parent
    if rules_dir.exists() and not any(rules_dir.iterdir()):
        rules_dir.rmdir()
    if agents_dir.exists() and not any(agents_dir.iterdir()):
        agents_dir.rmdir()
    print("OK rule off (removed .agents/rules/collab-board.md)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="board.py",
        description="V2.1 Maildir Cross-Session Collaboration Board CLI (.collab/).",
        epilog=MAIN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Explicit project root directory (defaults to CWD; refuses ~/ and filesystem root).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init",
        help="Initialize .collab/ directory and V2.1 templates in current project root.",
        description=(
            "Creates .collab/CONTRACT.md, ROSTER.md, open/, archive/, reports/ and "
            ".agents/rules/collab-board.md (unless --no-rule). Refuses overwrite unless --force."
        ),
    )
    p_init.add_argument("--project-name", default=None, help="Project display name (defaults to folder name).")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing CONTRACT.md, ROSTER.md, and rule.")
    p_init.add_argument("--no-rule", action="store_true", help="Skip installing .agents/rules/collab-board.md.")
    p_init.set_defaults(func=cmd_init)

    p_rule = sub.add_parser(
        "rule",
        help="Manage workspace-scoped .agents/rules/collab-board.md (on|off|status).",
        description="Install, remove, or inspect the workspace always_on anchor rule without touching .collab/ data.",
    )
    p_rule.add_argument("rule_action", choices=["on", "off", "status"], help="Action: on, off, or status.")
    p_rule.add_argument("--force", action="store_true", help="Overwrite existing rule file when using `on`.")
    p_rule.set_defaults(func=cmd_rule)

    p_reg = sub.add_parser(
        "register",
        help="Register a new role or update an existing role in .collab/ROSTER.md.",
        description=(
            "Example (add): board.py register --role @Audio --scope 'assets/audio/' --desc '音效导出' --status ACTIVE\n"
            "Example (deactivate): board.py register --role @Audio --status INACTIVE"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_reg.add_argument("--role", required=True, help="Role ID (e.g. @Art, @Code, @Audio).")
    p_reg.add_argument("--scope", default=None, help="Owned directory/path scope (required when adding new role).")
    p_reg.add_argument("--desc", default=None, help="Role responsibility description (required when adding new role).")
    p_reg.add_argument(
        "--status",
        default="ACTIVE",
        choices=sorted(VALID_ROSTER_STATUSES),
        help="Member status (default: ACTIVE).",
    )
    p_reg.set_defaults(func=cmd_register)

    p_pull = sub.add_parser(
        "pull",
        help="Hot-path single-call bundle for @Role (ROSTER + actionable tickets + sliced CONTRACT rules, or EMPTY).",
        description=(
            "Collects: (1) tickets where @Role is OPEN, (2) tasks from @Role with any FIXED target, "
            "(3) BLOCKED_HUMAN tickets involving @Role. Prints `EMPTY` if none match."
        ),
    )
    p_pull.add_argument("--for", dest="for_role", required=True, help="Role ID to pull actionable context for.")
    p_pull.add_argument(
        "--stale-days",
        type=float,
        default=3.0,
        help="Flag tickets idle for >= N days as [STALE] (default: 3).",
    )
    p_pull.set_defaults(func=cmd_pull)

    p_stat = sub.add_parser(
        "status",
        help="Zero-token one-line global queue summary for human terminal pre-check.",
        description="Summarizes per-role open / to-verify counts plus Stale and Blocked totals without reading archive/.",
    )
    p_stat.add_argument(
        "--stale-days",
        type=float,
        default=3.0,
        help="Idle threshold in days for Stale count (default: 3).",
    )
    p_stat.set_defaults(func=cmd_status)

    p_create = sub.add_parser(
        "create",
        help="Create a new sharded ticket in .collab/open/ with optional --rules linkage.",
        description=(
            "Example: board.py create --from @Code --to @Art,@Audio --type task --priority P1 "
            "--rules R-01,R-02 --title '命名对齐' --body '详见说明'"
        ),
    )
    p_create.add_argument("--from", dest="from_role", required=True, help="Initiator Role ID (must be ACTIVE in ROSTER.md).")
    p_create.add_argument("--to", required=True, help="Comma-separated ACTIVE target Role IDs (e.g. @Art,@Audio).")
    p_create.add_argument("--type", required=True, choices=sorted(VALID_TYPES), help="Ticket type: task or fyi.")
    p_create.add_argument("--priority", required=True, choices=list(VALID_PRIORITIES), help="Priority: P0, P1, P2.")
    p_create.add_argument("--rules", default=None, help="Comma-separated CONTRACT rule IDs (e.g. R-01,R-03).")
    p_create.add_argument("--title", required=True, help="Concise ticket title.")
    p_create.add_argument("--body", default=None, help="Problem description and expected spec (supports \\n).")
    p_create.add_argument("--body-file", default=None, help="Read ticket body from a UTF-8 file instead of --body.")
    p_create.set_defaults(func=cmd_create)

    p_list = sub.add_parser(
        "list",
        help="List open tickets in a compact priority-sorted table (cold-path inspection).",
        description="Scans .collab/open/ only (never reads archive/), sorted P0 -> P1 -> P2.",
    )
    p_list.add_argument("--for", dest="for_role", default=None, help="Filter tickets targeting @Role.")
    p_list.add_argument("--from", dest="from_role", default=None, help="Filter tickets initiated by @Role.")
    p_list.add_argument(
        "--stale-days",
        type=float,
        default=3.0,
        help="Flag tickets idle for >= N days as [STALE] (default: 3).",
    )
    p_list.add_argument("--json", action="store_true", help="Output structured JSON.")
    p_list.set_defaults(func=cmd_list)

    p_upd = sub.add_parser(
        "update",
        help="Update caller's own target sub-status (FIXED|ACK|BLOCKED); auto-archives all-ACK fyi.",
        description="Caller must be listed in ticket `targets`. Never modifies peer target statuses.",
    )
    p_upd.add_argument("id", help="Ticket ID (with or without .md).")
    p_upd.add_argument("--by", required=True, help="Caller Role ID (must be in ticket targets).")
    p_upd.add_argument("--status", required=True, choices=sorted(VALID_UPDATE_STATUSES), help="New status.")
    p_upd.add_argument("--note", required=True, help="Concise processing note appended to log.")
    p_upd.set_defaults(func=cmd_update)

    p_ver = sub.add_parser(
        "verify",
        help="Initiator-only pass/reject on a FIXED target; auto-archives all-VERIFIED task or triggers BLOCKED_HUMAN.",
        description=(
            "Only the ticket's `from` initiator may call `verify`, and target status must be FIXED "
            "(OPEN/BLOCKED targets are rejected). 2nd reject locks the ticket as BLOCKED_HUMAN until `unlock`."
        ),
    )
    p_ver.add_argument("id", help="Ticket ID (with or without .md).")
    p_ver.add_argument("--by", required=True, help="Initiator Role ID (must match ticket `from`).")
    p_ver.add_argument("--target", required=True, help="Target Role ID being verified.")
    p_ver.add_argument("--result", required=True, choices=["pass", "reject"], help="Verification outcome.")
    p_ver.add_argument("--note", required=True, help="Verification or rejection note.")
    p_ver.set_defaults(func=cmd_verify)

    p_unl = sub.add_parser(
        "unlock",
        help="Unlock a BLOCKED_HUMAN ticket after human arbitration and reset bounce_count to 0.",
        description="Restores BLOCKED_HUMAN/BLOCKED targets to OPEN while preserving already-VERIFIED targets.",
    )
    p_unl.add_argument("id", help="Ticket ID (with or without .md).")
    p_unl.add_argument("--note", required=True, help="Human arbitration decision & CONTRACT update summary.")
    p_unl.add_argument("--by", default=None, help="Optional unlocker tag (defaults to HUMAN).")
    p_unl.set_defaults(func=cmd_unlock)

    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

