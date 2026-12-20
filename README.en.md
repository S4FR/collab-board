# Collab Board — Cross-Session Collaboration Board for Antigravity (V2.1)

**English** | [中文](./README.md)

A **project-scoped cross-session collaboration board plugin** for **Google Antigravity**, built for structured handoff, bidirectional verification, and status synchronization between independent role-based sessions in the same workspace (e.g., `@Art`, `@Code`, `@Audio`, `@Design`). Because it uses plain Maildir files plus a zero-dependency Python CLI, **other agent tools** can reuse it by simply copying and lightly adapting the skill directory to share the exact same `.collab/` board.

---

## Use Cases

### 1. Multi-Session Collaboration Inside Antigravity
Run multiple specialized sessions in parallel within the same project without polluting each other's context:
- `@Code` focuses on architecture and integration, creating tickets assigned to `@Art` via `board.py create` when asset naming, path, or format issues arise.
- `@Art` runs `pull --for @Art` to receive only actionable tickets and sliced contract rules, fixes them, and marks `FIXED`.
- `@Code` verifies the changes and the ticket is automatically archived, preventing unbounded single-session context growth.

### 2. Cross-Tool Agent Collaboration (No Project Migration)
Bring in another agent tool for a specialized task without migrating your whole project (for example, keeping your main project in Antigravity while bringing in **gpt6.3 astra** specifically for **3D modeling**):
- Copy or adapt the skill (`SKILL.md`, `scripts/board.py`, `templates/`) into the other agent tool.
- Both tools open the **same workspace** and share the same `.collab/` board and `CONTRACT.md`:
  - The main engineering agent (`@Code`) opens a ticket describing model specs, export paths, and contract rule IDs (e.g., `### R-04:`).
  - The external tool (`@Model3D` / gpt6.3 astra) reads only that ticket and its sliced rules, produces the 3D assets, and marks `FIXED` without taking over the entire codebase context.
  - The main agent verifies and auto-archives the ticket — letting each tool do what it does best with clean, auditable handoffs.

---

## Core Features

- **Project-Scoped Physical Isolation**: All collaboration data lives strictly inside `<project-root>/.collab/`. Reading or writing global `~/` boards or crossing project boundaries is forbidden.
- **Maildir Sharding (One File per Ticket)**: Active tickets are stored as `<YYYYMMDD>-<from>-<4hex>.md` inside `.collab/open/`, preventing concurrent creation conflicts across sessions.
- **Pure-Skill Global Plugin + Opt-In Workspace Rule**: The global plugin ships with **no always-on global `rules/`**, so non-collab projects incur **zero rule overhead**. When initialized or explicitly enabled in a workspace, it automatically mounts a concise `.agents/rules/collab-board.md` (`trigger: always_on`) with the dynamically resolved `board.py` path to prevent drift in long sessions or after context compaction.
- **Low-Token Hot Path**:
  - `pull --for @Role`: Single call returns a minimal bundle (one-line `ROSTER` + priority-sorted actionable tickets + deduplicated sliced rules from `CONTRACT.md`), or a single-line `EMPTY` when nothing is actionable.
  - Ultra-compact `SKILL.md` (≤ 40 lines); cold-path docs and troubleshooting live in `board.py --help`.
  - Write commands emit compact 1–2 line receipts instead of echoing full Markdown.
  - `status`: Zero-token one-line global queue summary for humans in the terminal.
- **Zero-Dependency Deterministic State Machine**: `board.py` uses only the Python 3 standard library, works cross-platform (Windows / macOS / Linux), and performs atomic writes via temp file + `os.replace`.
- **Multicast Assignment & All-Closed Archiving**: Supports `@Art,@Audio` with independent per-recipient sub-statuses. `fyi` tickets auto-archive only when **all** recipients are `ACK`; `task` tickets auto-archive only when **all** recipients are `VERIFIED` (cold archive `.collab/archive/YYYY-MM/` is forbidden to read by default).
- **Anti-Ping-Pong Circuit Breaker**: After 2 `verify --result reject` bounces, the ticket locks as `BLOCKED_HUMAN`, forcing agents to stop and escalate to human arbitration and `CONTRACT.md` updates before running `unlock`.

---

## Implementation & Design Principles

1. **Maildir Sharding & Atomic Writes**
   - Each ticket is stored as an independent `.collab/open/<YYYYMMDD>-<from>-<4hex>.md` file (JSON frontmatter + Markdown body and append-only log), eliminating single-file write contention.
   - `board.py` uses only Python 3 stdlib with `temp file + fsync + os.replace` atomic writes and `os.replace` atomic moves to archive.
2. **Progressive Disclosure + Workspace Anchor Rule**
   - No global `rules/` ship inside the plugin, keeping unrelated projects clean.
   - `init` / `rule on` dynamically injects the real script path into `.agents/rules/collab-board.md` (`trigger: always_on`) so long-running sessions never forget the workflow.
3. **Hot-Path Compression & Contract Rule Slicing**
   - `pull --for @Role` collapses "read roster → filter queue → open tickets → read contract" into **1 CLI call**, slicing only referenced `### R-XX:` headings via regex and returning `EMPTY` when idle.
   - Compact receipts and the default ban on reading `.collab/archive/` keep context usage minimal.
4. **Deterministic State Machine & Circuit Breaker**
   - Role checks, write boundaries, multicast closure rules, and bounce-count locking (`bounce_count >= 2` → `BLOCKED_HUMAN`) are all enforced by `board.py`, never by manual LLM edits.
5. **Tool-Agnostic Interoperability**
   - Zero dependency on proprietary MCP servers, databases, or IDE memory. Any agent tool capable of reading/writing workspace files and running Python 3 can join the same `.collab/` board.

---

## Architecture

```text
Global Plugin Layer (~/.gemini/config/plugins/collab-board/)
├── plugin.json
├── README.md / README.en.md
├── LICENSE
└── skills/collab-board/
    ├── SKILL.md                    # Compact hot-path instructions (no global rules/)
    ├── scripts/board.py            # Stdlib-only atomic CLI state machine
    └── templates/
        ├── CONTRACT.template.md    # Sliceable ### R-01: ... contract template
        ├── ROSTER.template.md      # Member roster template
        ├── TICKET.template.md      # JSON frontmatter ticket template
        └── RULE.template.md        # Workspace always_on anchor ({{BOARD_PY}})

Project Workspace Layer (<project-root>/)
├── .agents/rules/collab-board.md   # Per-workspace toggleable anchor rule
└── .collab/
    ├── CONTRACT.md                 # Static rules (R-01, R-02...)
    ├── ROSTER.md                   # Active roster (ACTIVE / INACTIVE)
    ├── reports/                    # Externalized long logs / >5 path lists
    ├── open/*.md                   # Active sharded tickets
    └── archive/YYYY-MM/*.md        # Monthly cold archive (do not read by default)
```

---

## Installation

Clone or copy this repository into Antigravity's global plugins directory:

- **Windows**: `%USERPROFILE%\.gemini\config\plugins\collab-board\`
- **macOS / Linux**: `~/.gemini/config/plugins/collab-board/`

Keep the plugin **enabled** in Customizations (no global always-on rules, negligible overhead for unrelated projects).

---

## Quick Start

In any project where you want multi-session collaboration, explicitly declare your role in the session (e.g., `Enable collab-board, I am @Code`).

Common CLI commands (called automatically by the agent, or directly in your terminal):

```bash
# 1. Initialize .collab/ and mount the workspace anchor rule
python <plugin-dir>/skills/collab-board/scripts/board.py init

# 2. Register a new role / mark inactive
python <plugin-dir>/skills/collab-board/scripts/board.py register --role @Audio --scope "assets/audio/" --desc "SFX and BGM"

# 3. Zero-token global queue pre-check for humans
python <plugin-dir>/skills/collab-board/scripts/board.py status

# 4. Pull minimal actionable bundle for an agent (prints EMPTY if none)
python <plugin-dir>/skills/collab-board/scripts/board.py pull --for @Art

# 5. Create a ticket / broadcast (supports multicast and rule linkage)
python <plugin-dir>/skills/collab-board/scripts/board.py create \
  --from @Code --to @Art,@Audio --type task --priority P1 --rules R-01,R-02 \
  --title "Align skill asset naming" --body "Use snake_case across assets."

# 6. Update own sub-status / initiator verification
python <plugin-dir>/skills/collab-board/scripts/board.py update <id> --by @Art --status FIXED --note "Renamed assets"
python <plugin-dir>/skills/collab-board/scripts/board.py verify <id> --by @Code --target @Art --result pass --note "Checks passed"

# 7. Unlock after human arbitration / toggle workspace rule
python <plugin-dir>/skills/collab-board/scripts/board.py unlock <id> --note "Human decision recorded"
python <plugin-dir>/skills/collab-board/scripts/board.py rule on|off|status
```

For full options, frontmatter schema, and troubleshooting:

```bash
python <plugin-dir>/skills/collab-board/scripts/board.py --help
```

## License

[MIT](./LICENSE)
