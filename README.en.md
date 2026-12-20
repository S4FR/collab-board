# Collab Board — A Persistent, Stateful, Auditable, Low-Token Agent-to-Agent Handoff Protocol (V2.1)

**English** | [中文](./README.md)

> **Replace "humans copy-pasting and playing telephone between AI chat windows" with on-disk structured tickets and a deterministic state machine.**

A **project-scoped cross-session collaboration board plugin** for **Google Antigravity**, and a **tool-agnostic file-based handoff protocol** for multi-agent work. Any session or external agent tool sharing the same workspace can create, update, verify, and archive structured tickets in `.collab/` using a zero-dependency Python 3 CLI.

---

## Why Collab Board (The Pain Points It Solves)

When multiple AI sessions (or different agent tools — e.g., `@Code`, `@Art`, `@Audio`, `@Model3D`) work inside the same project, four problems quickly surface:

1. **No shared working memory and no handoff protocol**: Each AI session operates in isolation. When Agent A changes an interface or finds broken assets, Agent B has no idea — forcing humans to **copy-paste errors and relay instructions by hand**, losing details along the way.
2. **Token bloat & context pollution**: Syncing across sessions often burns thousands of tokens re-reading entire guidelines, full task lists, and stale history on every turn.
3. **Unstructured, unauditable, prone to ping-pong loops**: Informal handoffs lose track of who fixed what and who verified it; when specs are ambiguous, agents bounce fixes back and forth indefinitely without stopping.
4. **Concurrent single-file clobbering**: Two sessions editing a shared board file simultaneously silently overwrite each other's changes.

**Collab Board turns informal relay into a lightweight engineering protocol**: **persistent** (on-disk Markdown + JSON frontmatter), **stateful** (enforced by a deterministic CLI state machine), **auditable** (append-only timestamped logs + monthly cold archive), and **ultra low-token** (single-call `pull` + sliced contract rules + single-word `EMPTY` idle response).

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

## Low-Token Engineering Design

V2.1 aggressively compresses every hot path to minimize context consumption:

| Dimension | Typical Workflow | Collab Board V2.1 |
| :--- | :--- | :--- |
| **Session Sync** | Read roster → list tasks → open each ticket → read full spec (4–6 turns) | **1 call `pull --for @Role`**: one-line `ROSTER` + relevant tickets + deduplicated rule slices |
| **Idle Queue** | Empty tables, headers, boilerplate hints | **Single word `EMPTY`** — agent terminates sync immediately |
| **Contract Reads** | Re-read full `CONTRACT.md` every turn | **Full reads banned on routine sync**; regex-slices only cited `### R-XX:` sections |
| **Instruction Footprint** | Bloated prompts + global always-on rules in every project | **36-line `SKILL.md`**; **no global `rules/`** (zero overhead on unrelated projects); cold docs in `board.py --help` |
| **Write Receipts** | Echo full updated Markdown back to terminal | **1–2 line compact receipt** (e.g. `OK verify <id> @Art=VERIFIED (ARCHIVED)`) |
| **Closed History** | Accumulates inside active board forever | Auto-moved to `.collab/archive/YYYY-MM/` (**banned from default reads**) |
| **Human Pre-Check** | Ask an agent "what's pending?" | Run `board.py status` in terminal — **0 tokens** for a one-line global summary |

---

## Core Features

- **Project-Scoped Physical Isolation**: All collaboration data lives strictly inside `<project-root>/.collab/`. Reading or writing global `~/` boards or crossing project boundaries is forbidden.
- **Maildir Sharding (One File per Ticket)**: Active tickets are stored as `<YYYYMMDD>-<from>-<4hex>.md` inside `.collab/open/`, preventing concurrent creation conflicts across sessions.
- **Pure-Skill Global Plugin + Opt-In Workspace Anchor Rule**: The global plugin ships with **no always-on global `rules/`**. When initialized or explicitly enabled in a workspace, it automatically mounts a concise `.agents/rules/collab-board.md` (`trigger: always_on`, dynamically injecting the resolved `board.py` path) to prevent drift in long sessions or after context compaction, toggleable per workspace via `board.py rule on|off|status`.
- **Multicast Assignment & All-Closed Archiving**: Supports `@Art,@Audio` with independent per-recipient sub-statuses. `fyi` tickets auto-archive only when **all** recipients are `ACK`; `task` tickets auto-archive only when **all** recipients are `VERIFIED`.
- **Strict State Guards & Anti-Ping-Pong Circuit Breaker**: `verify` strictly requires target status `FIXED` (rejecting premature `pass`/`reject` on `OPEN` or `BLOCKED` targets). After 2 `verify --result reject` bounces, the ticket locks as `BLOCKED_HUMAN`, forcing agents to stop and escalate to human arbitration and `CONTRACT.md` updates before running `unlock`.
- **Zero-Dependency + Concurrency-Safe**: `board.py` uses only the Python 3 standard library across Windows / macOS / Linux, combining **cross-platform OS file locking** with **`os.replace` atomic writes** to prevent silent lost updates under concurrent writes.

---

## Implementation & Design Principles

1. **Maildir Sharding + Cross-Platform File Locks for RMW Safety**
   - Each ticket lives in `.collab/open/<YYYYMMDD>-<from>-<4hex>.md` (JSON frontmatter + Markdown body and append-only log), eliminating single-file write contention.
   - Single writes use `same-dir temp file + fsync + os.replace` (with Windows NTFS transient sharing-lock retry). All Read-Modify-Write operations (`register`, `create`, `update`, `verify`, `unlock`) acquire OS-level exclusive advisory locks (`fcntl.flock` on POSIX / `msvcrt.locking` on Windows) on fixed companion lock slots under `.collab/.locks/`. Locking companion files instead of target files prevents lost concurrent updates while avoiding Windows `os.replace` handle conflicts and POSIX unlink-inode races.
2. **Strict Deterministic State Machine & Circuit Breaker**
   - Role checks, write boundaries, strict `FIXED` pre-state validation on `verify`, multicast closure rules (`all ACK` for `fyi` / `all VERIFIED` for `task`), and bounce-count locking (`bounce_count >= 2` → `BLOCKED_HUMAN`) are all enforced deterministically by `board.py`.
3. **Progressive Disclosure + Workspace Anchor Rule**
   - No global `rules/` ship inside the plugin, keeping unrelated projects clean.
   - `init` / `rule on` dynamically injects the real script path into `.agents/rules/collab-board.md` (`trigger: always_on`) so long-running sessions never forget the workflow.
4. **Hot-Path Compression & Contract Rule Slicing**
   - `pull --for @Role` collapses "read roster → filter queue → open tickets → read contract" into **1 CLI call**, priority-sorting (`P0 → P1 → P2`), slicing only referenced `### R-XX:` headings via regex, and returning `EMPTY` when idle.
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
    ├── SKILL.md                    # 36-line hot-path instructions (no global rules/)
    ├── scripts/board.py            # Stdlib-only atomic + file-locked CLI state machine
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
    ├── archive/YYYY-MM/*.md        # Monthly cold archive (do not read by default)
    └── .locks/                     # Internal advisory lock slots (auto-gitignored)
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

# 6. Update own sub-status / initiator verification (target must be FIXED)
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
