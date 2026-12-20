# Collab Board — Antigravity 跨会话协作公告栏 (V2.1)

一个专为 **Google Antigravity** 设计的**项目级跨会话协作公告栏 Plugin**，用于解决同一个工作区内、不同职责的独立会话（例如 `@Art` 美术资产会话、`@Code` 工程代码会话、`@Audio` 音频会话、`@Design` 策划配置会话）之间的结构化交接、双向验收与状态同步问题。

---

## 核心特性

- **项目级物理隔离**：所有协作数据严格限定在当前项目的 `<project-root>/.collab/` 下，严禁读写 `~/` 全局目录或跨项目串台。
- **Maildir 分片存储（一单一个文件）**：活跃单据以 `<YYYYMMDD>-<from>-<4hex>.md` 分片存放于 `.collab/open/`，支持多会话并发建单零冲突。
- **纯 Skill 插件 + 工作区按需 Rule**：全局插件本身不带常驻 `rules/`，非协作项目 **0 规则开销**；仅在需要的工作区初始化/显式启用时，自动挂载约 5 行的 `.agents/rules/collab-board.md`（`trigger: always_on`），防止长会话与上下文压缩后遗忘。脚本路径会在挂载时动态写入当前本机实际路径。
- **低 Token 热路径设计**：
  - `pull --for @Role`：单次调用返回最小完备包（单行 `ROSTER` + 排序后的关联单据 + 按规则编号自动切片的 `CONTRACT.md` 条款）；空队列仅输出单行 `EMPTY`。
  - 极限压缩的 `SKILL.md`（≤ 40 行），冷路径说明与排错全部下沉至 `board.py --help`。
  - 写操作仅输出 1–2 行紧凑回执，避免污染上下文。
  - `status`：供人类在终端零 Token 预检全局队列。
- **零第三方依赖确定性状态机**：`board.py` 仅使用 Python 3 标准库，跨平台兼容（Windows / macOS / Linux），采用临时文件 + `os.replace` 原子写入。
- **多端指派与全员闭环归档**：支持 `@Art,@Audio` 一对多独立子状态追踪；`fyi` 须全员 `ACK`、`task` 须全员 `VERIFIED` 后才自动原子移入 `.collab/archive/YYYY-MM/`（默认禁止 Agent 读取归档）。
- **防乒乓死循环熔断**：`verify --result reject` 累计退回 2 次自动锁定 `BLOCKED_HUMAN`，强制停手交由人类裁决并修订契约后再 `unlock`。

---

## 架构一览

```text
全局插件层（~/.gemini/config/plugins/collab-board/）
├── plugin.json
├── README.md
├── LICENSE
└── skills/collab-board/
    ├── SKILL.md                    # 精简热路径指令（无全局常驻 rules/）
    ├── scripts/board.py            # 零依赖原子写入 CLI 状态机
    └── templates/
        ├── CONTRACT.template.md    # ### R-01: ... 可切片契约模板
        ├── ROSTER.template.md      # 成员注册表模板
        ├── TICKET.template.md      # JSON Frontmatter 单据模板
        └── RULE.template.md        # 工作区 always_on 防遗忘锚点（动态填入 {{BOARD_PY}}）

项目工作区层（<project-root>/）
├── .agents/rules/collab-board.md   # 按工作区自动挂载/卸载的常驻规则
└── .collab/
    ├── CONTRACT.md                 # 静态规范契约（规则编号 R-01, R-02...）
    ├── ROSTER.md                   # 活跃成员花名册（ACTIVE / INACTIVE）
    ├── reports/                    # 外置长日志或超过 5 个路径的明细
    ├── open/*.md                   # 活跃单据分片
    └── archive/YYYY-MM/*.md        # 按月冷归档（默认禁读）
```

---

## 安装

将本仓库克隆或复制到 Antigravity 全局插件目录：

- **Windows**：`%USERPROFILE%\.gemini\config\plugins\collab-board\`
- **macOS / Linux**：`~/.gemini/config/plugins/collab-board/`

平时在 Customizations 中保持插件**开启**即可（无全局常驻规则，对普通项目几乎零开销）。

---

## 快速使用

在需要多会话协作的项目中，直接对会话说明角色即可（例如：`启用 collab-board，我是 @Code`）。

常用 CLI 命令（由 Agent 自动调用，也可在终端手动运行）：

```bash
# 1. 初始化项目看板与工作区防遗忘规则
python <plugin-dir>/skills/collab-board/scripts/board.py init

# 2. 注册新角色 / 标记停用
python <plugin-dir>/skills/collab-board/scripts/board.py register --role @Audio --scope "assets/audio/" --desc "音效与BGM"

# 3. 人类零 Token 预检全局队列
python <plugin-dir>/skills/collab-board/scripts/board.py status

# 4. Agent 开工拉取最小完备包（无待办时仅输出 EMPTY）
python <plugin-dir>/skills/collab-board/scripts/board.py pull --for @Art

# 5. 建单 / 广播（支持一对多与规则编号关联）
python <plugin-dir>/skills/collab-board/scripts/board.py create \
  --from @Code --to @Art,@Audio --type task --priority P1 --rules R-01,R-02 \
  --title "技能资源命名对齐" --body "请统一为 snake_case。"

# 6. 处理并回写本人子状态 / 发起方验收
python <plugin-dir>/skills/collab-board/scripts/board.py update <id> --by @Art --status FIXED --note "已完成重命名"
python <plugin-dir>/skills/collab-board/scripts/board.py verify <id> --by @Code --target @Art --result pass --note "扫描通过"

# 7. 解除熔断 / 单独开关当前工作区常驻规则
python <plugin-dir>/skills/collab-board/scripts/board.py unlock <id> --note "人类裁决结论"
python <plugin-dir>/skills/collab-board/scripts/board.py rule on|off|status
```

查看完整参数、Frontmatter Schema 与排错说明：

```bash
python <plugin-dir>/skills/collab-board/scripts/board.py --help
```

## License

[MIT](./LICENSE)
