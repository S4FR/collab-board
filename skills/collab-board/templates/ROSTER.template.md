# 协作成员注册表（Active Roster）

> **作用域**：仅限当前项目根目录（`.collab/ROSTER.md`）。
> **准入与先读规则**：任意会话首次介入本项目协作前，必须先读取本表识别现有成员与职责边界；未登记角色须先运行 `board.py register` 注册。不再参与协作的角色标记为 `INACTIVE`，`board.py list` 会自动对指派给 `INACTIVE` 成员的未闭环单据标注 `[STALE]`。

- **项目名称**：`{{PROJECT_NAME}}`
- **初始化日期**：`{{DATE}}`

| Role ID | 职责边界 | 负责目录/路径范围 | 状态 |
| :--- | :--- | :--- | :--- |
| `@Art` | 美术资源、UI 切图、动画与资产导出 | `assets/` | `ACTIVE` |
| `@Code` | 程序架构、加载管线、构建脚本与集成验收 | `src/`, `scripts/` | `ACTIVE` |
