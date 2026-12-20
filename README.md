# Collab Board — 持久化、状态化、可审计、省 Token 的「Agent 间交接协议」 (V2.1)

**中文** | [English](./README.en.md)

> **把「人肉在多个 AI 窗口之间来回复制粘贴、口头传话」，彻底替换成落盘的结构化工单与确定性状态机。**

一个专为 **Google Antigravity** 设计的**项目级跨会话协作公告栏 Plugin**，同时也是**跨 Agent 工具通用的轻量级文件交接协议**。只需共享同一个项目工作区并运行零依赖 Python 3 CLI，不同会话或不同 Agent 工具即可在 `.collab/` 下协同建单、处理、验收与归档。

---

## 为什么需要它（解决什么痛点）

当你在一个项目里同时开多个 AI 会话（或者混用不同 Agent 工具，例如工程会话 `@Code` + 美术会话 `@Art` + 音频/3D 会话 `@Audio` / `@Model3D`）时，常会遇到 4 个典型痛点：

1. **没有共享工作记忆，也没有交接协议**：多个 AI 会话在同一个项目里各干各的，A 改了接口或发现资源不合规，B 完全不知道；全靠人在窗口之间**来回复制粘贴、口头传话**，极易遗漏或失真。
2. **上下文爆炸与 Token 浪费**：为了同步一次进度，动辄让 Agent 全文读取规范文档、翻遍整个看板和历史记录，几轮下来 Token 烧完、注意力漂移。
3. **无状态、不可审计、容易死循环**：口头交接说不清“谁改了没、谁验收了没”，遇到规范分歧时两个会话来回扯皮打乒乓，既无留痕也不会主动停手。
4. **单文件并发覆写**：多个会话同时修改同一个看板文件，极易发生后写覆盖先写、静默丢数据。

**Collab Board 用一套极简但工程完备的协议解决上述问题**：**持久化**（落盘 Markdown + JSON Frontmatter）、**状态化**（确定性 CLI 状态机强校验）、**可审计**（每步追加时间戳日志 + 按月冷归档）、**极省 Token**（热路径单次 `pull` + 规则切片 + 空队列仅返回 `EMPTY`）。

---

## 典型使用场景

### 场景 1：Antigravity 内部多会话协作
在同一个项目中同时开启多个独立会话，各司其职互不污染上下文：
- `@Code` 会话专注程序架构与集成，发现资源命名/路径/格式问题时通过 `board.py create` 建单指派给 `@Art`。
- `@Art` 会话只需执行 `pull --for @Art` 即可拿到精确的待办与契约切片，修改后标记 `FIXED`。
- `@Code` 验收通过后自动原子归档，避免单会话上下文无限膨胀。

### 场景 2：跨 Agent 工具协作（免工程迁移）
当你需要引入其他 Agent 工具发挥特长，但又不想迁移整个工程时（例如主工程仍在 Antigravity 中维护，临时引入 **gpt6.3 astra** 专门负责 **3D 建模**）：
- 只需将本插件的 Skill（`SKILL.md`、`scripts/board.py`、`templates/`）复制或引入到另一个 Agent 工具中，让它按自身规范适配触发方式。
- 两个工具直接打开**同一个项目工作区**，共享同一个 `.collab/` 公告栏与 `CONTRACT.md`：
  - 主工程 Agent（如 `@Code`）在看板中发单描述模型规格、导出路径与验收规则（例如 `### R-04:`）。
  - 外部工具（如 `@Model3D` / gpt6.3 astra）只专注读取该单据与切片规则、产出 3D 模型并回写 `FIXED`，无需接管整个工程上下文。
  - 主工程 Agent 验收通过后自动归档，实现“**各用所长、工程不迁移、交接有据可查**”。

---

## 低 Token 工程设计（核心卖点）

为最大化压缩多会话协作的上下文成本，V2.1 对每一条热路径做了极限裁剪：

| 优化维度 | 传统做法 | Collab Board V2.1 |
| :--- | :--- | :--- |
| **开工同步** | 先读成员表 → 再读列表 → 逐个打开单据 → 全文读规范（4–6 轮） | **1 次 `pull --for @Role`** 聚合单行 `ROSTER` + 关联单据 + 去重切片条款 |
| **空闲轮询** | 返回表头、空列表、提示语 | **仅输出 1 个词 `EMPTY`**，Agent 立刻停手 |
| **契约读取** | 每次全文读取 `CONTRACT.md` | 常规同步**严禁全文读**，按单据 `rules` 正则精确截取 `### R-XX:` 段落 |
| **指令常驻成本** | 长篇 Prompt + 全局常驻 Rules 注入所有项目 | `SKILL.md` 压缩至 **36 行**；**无全局 `rules/`**（非协作项目 0 规则开销）；冷路径下沉至 `board.py --help` |
| **写操作回执** | 回显整篇更新后的 Markdown | 仅返回 **1–2 行紧凑回执**（如 `OK verify <id> @Art=VERIFIED (ARCHIVED)`） |
| **历史归档** | 全堆在同一文件越滚越大 | 闭环自动迁入 `.collab/archive/YYYY-MM/`，**默认严禁读取** |
| **人类巡检** | 开一个 Agent 问“现在有哪些待办？” | 终端运行 `board.py status`，**0 Token** 单行看清全局待办/待验收/超时/熔断 |

---

## 核心特性

- **项目级物理隔离**：所有协作数据严格限定在当前项目的 `<project-root>/.collab/` 下，严禁读写 `~/` 全局目录或跨项目串台。
- **Maildir 分片存储（一单一个文件）**：活跃单据以 `<YYYYMMDD>-<from>-<4hex>.md` 分片存放于 `.collab/open/`，支持多会话并发建单零冲突。
- **纯 Skill 插件 + 工作区按需防遗忘 Rule**：全局插件不带常驻 `rules/`；仅在需要的工作区初始化/显式启用时，自动挂载约 3 条锚点的 `.agents/rules/collab-board.md`（`trigger: always_on`，动态填入脚本路径），防止长会话与上下文压缩后遗忘，且支持 `board.py rule on|off|status` 按项目独立开关。
- **多端指派与全员闭环归档**：支持 `@Art,@Audio` 一对多独立子状态追踪；`fyi` 须全员 `ACK`、`task` 须全员 `VERIFIED` 后才自动原子移入 `.collab/archive/YYYY-MM/`。
- **严格状态机与防乒乓熔断**：`verify` 强制校验接收方必须先提交 `FIXED`（禁止对 `OPEN` / `BLOCKED` 直接 `pass` 或 `reject`）；`verify --result reject` 累计退回 2 次自动锁定 `BLOCKED_HUMAN`，强制停手交由人类裁决并修订契约后再 `unlock`。
- **零第三方依赖 + 并发安全**：`board.py` 仅用 Python 3 标准库，跨平台兼容（Windows / macOS / Linux），结合**跨平台 OS 文件锁**与 **`os.replace` 原子写入**，彻底杜绝并发修改丢数据。

---

## 实现方式与原理

1. **Maildir 分片存储 + 跨平台文件锁串行化 RMW**
   - 每条协作单据独立存为一个 `.collab/open/<YYYYMMDD>-<from>-<4hex>.md` 文件（顶部为标准 JSON Frontmatter，底部为 Markdown 正文与追加日志），消除单文件并发建单冲突。
   - 单次写采用「同目录临时文件 + `fsync` + `os.replace`」（含 Windows NTFS 短暂共享冲突重试）；所有 Read-Modify-Write 写路径（`register`、`create`、`update`、`verify`、`unlock`）统一通过 `.collab/.locks/` 下的固定槽位伴随锁文件，调用 OS 级排他锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`）严格串行化，既避免多会话同时修改同一单据或花名册时发生后写覆盖，又避免 Windows 替换文件时的句柄占用冲突。
2. **严格确定性状态机与防乒乓熔断**
   - 状态流转、角色权限（接收方仅改自身子状态、仅发起方 `verify`）、前置状态守卫（`verify` 严格要求目标处于 `FIXED`，杜绝跳过修复直接 `pass` 归档）、多端全员闭环归档（`fyi` 全员 `ACK` / `task` 全员 `VERIFIED`）全部由 `board.py` 强校验，不依赖 LLM 手改元数据。
   - `verify --result reject` 累计 `bounce_count >= 2` 自动置为 `BLOCKED_HUMAN` 并拒绝后续自动修改/验收，强制升级给人类裁决后通过 `unlock` 解锁。
3. **渐进式披露 + 工作区防遗忘锚点**
   - 全局插件本身**不包含常驻 `rules/`**，非协作项目只加载 2 行 Skill 描述；
   - 显式启用或执行 `init` 时，动态将脚本真实路径写入项目内的 `.agents/rules/collab-board.md`（`trigger: always_on`），抗长会话与上下文压缩遗忘，同时对其他项目零影响。
4. **热路径压缩与契约切片**
   - `pull --for @Role` 一次调用完成成员汇总、按 `P0 → P1 → P2` 排序内联关联单据，以及按 `### R-XX:` 标题正则精确切片并去重 `CONTRACT.md` 条款；空队列仅返回 `EMPTY`。
   - 写操作仅输出 1–2 行回执，归档目录 `.collab/archive/` 默认禁读。
5. **跨工具通用的底层设计**
   - 不依赖任何私有 MCP 服务、数据库或特定 IDE 的内存状态，只依赖**共享工作区文件系统 + Python 3 标准库 CLI**。因此任何能运行命令并读写文件的 Agent 工具都可以无缝接入同一个 `.collab/`。

---

## 架构一览

```text
全局插件层（~/.gemini/config/plugins/collab-board/）
├── plugin.json
├── README.md / README.en.md
├── LICENSE
└── skills/collab-board/
    ├── SKILL.md                    # 36 行热路径指令（无全局常驻 rules/）
    ├── scripts/board.py            # 零依赖原子写入 + 文件锁 CLI 状态机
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
    ├── archive/YYYY-MM/*.md        # 按月冷归档（默认禁读）
    └── .locks/                     # 内部并发文件锁槽位（内置 .gitignore 自动忽略）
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

# 6. 处理并回写本人子状态 / 发起方验收（仅允许验收 FIXED 状态）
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
