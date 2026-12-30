# weicoz-elemental-loop

项目级三件套决策闭环（受 `@poteto` 2026-12-28 提出的三基础 Skill 思路及开源社区实现 `frankchu91/elemental-agent-skills` 启发，按本仓库规范与中文项目工程实践轻量重写）。

## 定位与互补关系

| 文件 | 回答的问题 | 与现有文档的分工 |
| --- | --- | --- |
| `docs/project.md` | 现在做到哪了、有什么阻塞？ | 现状导航与交付入口（继续保留） |
| `docs/PRINCIPLES.md` | 遇权衡冲突时选哪边？ | 5–9 条项目级硬取舍规则（`P1`–`Pn`），区别于 `AGENTS.md` 流程规范 |
| `docs/GOALS.md` | 怎样量化判定做得好不好？ | 3–5 条总目标 + 子系统目标（`G1`–`Gn`），强约束基线与护栏 |
| `docs/research/*.md` | 这个新需求值不值得做？ | 先用最低成本可证伪实验出 `adopt/adapt/reject/ask` 裁决并留档 |

## 目录结构

```text
skills/weicoz-elemental-loop/
├── SKILL.md
├── README.md
├── references/
│   ├── PRINCIPLES.template.md
│   ├── GOALS.template.md
│   └── research-note.template.md
└── scripts/
    ├── elemental_lint.py
    └── test_elemental_lint.py
```

## 快速上手

```bash
# 在目标仓库初始化三件套（默认写到 docs/，不覆盖已有文件）
python3 scripts/elemental_lint.py init /path/to/repo

# 校验三件套结构、必填字段、护栏与编号引用
python3 scripts/elemental_lint.py check /path/to/repo --json

# 创建实证研究记录
python3 scripts/elemental_lint.py new-note /path/to/repo "评估缓存分层方案"

# 查看项目闭环健康摘要
python3 scripts/elemental_lint.py audit /path/to/repo --json

# 运行内置单测
python3 -m unittest scripts/test_elemental_lint.py
```

## 校验规则与退出码契约

`elemental_lint.py` 遵循统一 Lint JSON 契约：
- `0`：通过（`--strict` 下无错误且无警告）
- `1`：拦截（发现结构缺失、空护栏、非法裁决、未知 `P<n>`/`G<n>` 引用或未填占位符）
- `2`：运行错误（路径不存在或参数异常）

核心机检项：
1. `PRINCIPLES.md`：编号唯一性（`P<n>`）、必填字段（规则/依据/裁决样例，兼容英文字段）、空话词告警、数量建议（5–9 条）、未填占位符拦截。
2. `GOALS.md`：编号唯一性（`G<n>`）、五字段必填（指标/基线/目标/护栏/测法，禁填 `无`/`暂无`/`待定`/`none`/`N/A`/`TBD`）、基线日期与 90 天过期告警、子系统目标必须映射到已知 `G<n>`。
3. `docs/research/*.md`：单一合法裁决（`adopt`/`adapt`/`reject`/`ask`）、引用的 `P<n>`/`G<n>` 必须存在（自动排除 `P50`/`P90`/`P95`/`P99` 等分位数）、未填占位符拦截。
