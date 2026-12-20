---
name: collab-board
description: >-
  Project-scoped V2.1 Maildir cross-session collaboration board (.collab/) via
  board.py CLI. Activate ONLY when the user explicitly mentions the collab
  board, .collab/, cross-session handoff/sync, or assigns a role (@Art, @Code);
  NEVER activate during ordinary single-session work or casual chat.
---

# 跨会话协作公告栏（V2.1 热路径指令）

## 硬红线（严禁违反）
1. **严格项目隔离**：仅操作当前项目根目录 `.collab/`；严禁读写 `~/` 或跨项目看板。
2. **显式触发与身份确认**：仅在用户明确提及协作看板或分配角色时启用；未声明角色先询问用户。
3. **禁止越权与手改**：所有状态变更必须通过 [board.py](./scripts/board.py) 执行，严禁手改 Frontmatter、覆盖他人子状态或由接收方删除/验收单据。
4. **冷热与切片禁令**：默认**严禁读取 `.collab/archive/`**；常规同步**严禁全文读取 `.collab/CONTRACT.md`**（仅依 `pull` 切片条款，仅在修订契约或单据未标 `rules` 且无法判断规范时按需全文读取）。
5. **熔断即停**：遇 `BLOCKED_HUMAN`（退回 ≥2 次）立即停手，严禁继续派单或修改，直接向用户汇总分歧，待裁决并修订 `CONTRACT.md` 后再 `unlock`。

## 标准两步协作循环
- **显式启用自动挂规则**：在当前工作区首次显式启用本 Skill 时，若 `.collab/` 未初始化则先确认并运行 `init`（自动生成 `.collab/` 与 `.agents/rules/collab-board.md`）；若 `.collab/` 已存在但缺少 `.agents/rules/collab-board.md`，先自动运行 `rule on` 加载工作区防遗忘规则（单工作区停用运行 `rule off`）。
- **开工同步（1 次调用）**：运行 `pull --for @<角色>`；若输出 `EMPTY`，立即结束同步。
- **执行或验收**：处理指派给本人的 `OPEN` 单据，或核查本人发起且含 `FIXED` 的待验收单据；建单时同类批量问题合并为单条，长日志或超 5 个路径外置至 `.collab/reports/`。
- **完工回写（1 次调用）**：按角色运行 `update` / `verify` / `create`；`fyi` 全员 `ACK`、`task` 全员 `VERIFIED` 后由脚本自动原子归档。
- **事后契约固化**：每当 `task` 全员验收归档后，评估是否属可复发规范漏洞；若是，向用户提议在 `.collab/CONTRACT.md` 新增 `### R-XX:` 条款及本地校验脚本。

## 热路径命令速查
（以下 `<board.py>` 指 `~/.gemini/config/plugins/collab-board/skills/collab-board/scripts/board.py`，或使用本目录 `./scripts/board.py` 的实际绝对路径）
- 拉取最小完备包：`python <board.py> pull --for @Role [--stale-days 3]`
- 建单 / 广播：`python <board.py> create --from @A --to @B,@C --type task|fyi --priority P0|P1|P2 [--rules R-01,R-02] --title "标题" --body "说明"`
- 更新本人子状态：`python <board.py> update <id> --by @Role --status FIXED|ACK|BLOCKED --note "说明"`
- 发起方验收：`python <board.py> verify <id> --by @From --target @To --result pass|reject --note "说明"`
- 工作区规则开关：`python <board.py> rule on|off|status`
- 终端零 Token 预检：`python <board.py> status`

## 冷路径与帮助下沉
- 首次初始化（`init`）、注册/停用角色（`register`）、解除熔断（`unlock`）、全表筛选（`list`）及完整参数、状态机、Schema 与报错排查，统一运行 `python <board.py> --help`（或 `<子命令> --help`）查看。
