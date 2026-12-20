---
{
  "id": "20261202-code-a1b2",
  "type": "task",
  "priority": "P1",
  "title": "简明单据标题（示例模板，实际请用 board.py create 生成）",
  "from": "@Code",
  "targets": {
    "@Art": "OPEN",
    "@Audio": "OPEN"
  },
  "rules": [
    "R-02"
  ],
  "bounce_count": 0,
  "blocked_human": false,
  "created_at": "2026-12-02T00:00:00+08:00",
  "updated_at": "2026-12-02T00:00:00+08:00"
}
---

## 问题描述与期望规范

- **涉及路径**: `<相对路径1>`, `<相对路径2>`（超 5 个路径或 10 行日志请外置至 `.collab/reports/<slug>.md`）
- **问题描述**: <客观现象与影响；同类批量问题合并为单条并写明总数>
- **期望规范**: <引用 CONTRACT.md 规则号如 R-02 及客观可验收标准>

## 处理记录

- `2026-12-02T00:00:00+08:00` `[@Code]` `CREATE`: 创建单据（priority=`P1`, type=`task`, targets=`@Art, @Audio`, rules=`R-02`）
