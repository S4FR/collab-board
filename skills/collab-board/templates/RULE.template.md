---
trigger: always_on
---

# Collab Board 工作区防遗忘锚点（V2.1）

- **唯一脚本入口**：`{{BOARD_PY}}`（所有 `.collab/` 状态变更必须调用该脚本，严禁手改 Frontmatter、越权改他人状态或手动归档）。
- **隔离与冷热禁令**：仅操作当前项目 `.collab/`（严禁读写 `~/`）；默认严禁读取 `.collab/archive/`，常规同步严禁全文读取 `.collab/CONTRACT.md`（通过 `pull` 按 `rules` 切片）。
- **显式角色闭环**：仅在本会话已显式声明协作角色（如 `@Art`、`@Code`）时执行——开工 1 次 `pull --for @Role`（`EMPTY` 即停），完工 1 次 `update`/`verify`/`create`；遇 `BLOCKED_HUMAN` 立即停手交由人类裁决；停用本工作区常驻规则可运行 `board.py rule off`。
