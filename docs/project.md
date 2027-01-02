# weicoz-skills · 项目总导航

- **目标**：维护跨 Harness（DSH、Codex、Claude Code、Antigravity、Kimi Code、Grok）通用的开源自研 Skill 主仓、分级上下文瘦身工具与确定性 Lint 护栏。
- **当前阶段**：线上观察（更新日期：2026-12-28）
- **当前阻塞与待决**：无
- **最近关键决定**：2026-12-28 通过 `weicoz-skill-tiers` 将常驻模型可见 Skill 压至 ≤90（新建 `weicoz-hub-lark` 收纳飞书官方 CLI 技能、下沉非重心与 0 调用项、消除 L3 引用缺口）并补齐 `docs/project.md`；2026-12-27 合入防文字防线回流元 Lint（`scripts/prose-creep-lint.py`）。
- **验证与交付入口**：`./scripts/validate-skills.sh`、`python3 skills/weicoz-skill-tiers/scripts/skill_tiers.py status`、`python3 -m unittest skills/weicoz-skill-tiers/scripts/test_skill_tiers.py scripts/test_lints.py scripts/test_prose_creep_lint.py`；主仓手册见 [README.md](../README.md)、开发红线见 [AGENTS.md](../AGENTS.md)、Lint 契约见 [lint-contract.md](./lint-contract.md)。

---

## 仓库结构

| 路径 | 职责 | 说明 |
| --- | --- | --- |
| `skills/` | 在用自研 Skill 主目录 | 共 105 个独立 `weicoz-*` Skill，各目录含 `SKILL.md`（带语义化 `version`）、按需配 `README.md` / `scripts/` / `references/` |
| `archived/` | 已弃用 Skill 归档 | 共 3 个历史 Skill，不再挂载到各 Harness |
| `docs/` | 仓库级导航与契约文档 | 本文件（`project.md`）与确定性门禁契约 [lint-contract.md](./lint-contract.md) |
| `scripts/` | 校验、挂载、巡检与 Lint 工具 | 开源卫生门禁、软链同步、预算/回流 Lint 及其单元测试 |
| `.githooks/` | 本地提交前自动护栏 | 由 `./scripts/install-hooks.sh` 启用，提交前自动运行校验与增量回归 |
| `.env.example` | 环境变量清单模板 | 所有新增外部端点/密钥/存储目录变量必须同步登记（仅留空值） |

---

## 核心文档索引

- [界面设计与评审](../skills/weicoz-ui-pro/README.md) 同步至 0.39.0，保留离线对照模板、七个目标词与内联脚本检查。[使用与同步检查](guide.md#界面设计与离线对比)。
- **[AGENTS.md](../AGENTS.md)**：开源合规红线（零硬编码私有 IP/凭据/绝对用户路径）、配置解耦、双协议（`chat` / `respond`）兼容与职责单一委派规范。
- **[README.md](../README.md)**：快速开始、Harness 软链挂载、全量 105 个在用 Skill 版本清单、版本号规范与目录约定。
- [云平台需求拆解](../skills/weicoz-cloud-explain/README.md) 从具体需求出发，对照代码和平台版本，解释现状、缺口与建议，附可运行的虚构预约示例。
- **[使用指南](guide.md)** 收录 UI 设计统一入口。1.1.0 增加分阶段读原文和隔离回归。1.1.1 修复五类路由反例并补齐 Impeccable 低对比自动断言。1.1.2 按分句识别否定、已完成项和并列目标，区分技术方案与选稿。1.1.3 修复非职责限定词误截断前文与「别」字复合词误滤。1.1.4 修复带宾语的否定、跨分句列举与「只要……就行」的分流。1.2.0 放开跨模型视觉增强并补充冲突优先级与护栏。1.3.0 合并唯一冲突优先级、新增「按阶段选型决策表」与开源去私有化参考 `ux-craft.md`（`route.py` 零改动）。固定旧摘要的调用方仍须独立复核新版，见[版本复验](../skills/weicoz-ui-style-flow/README.md#版本复验)。
- **[docs/lint-contract.md](./lint-contract.md)**：确定性 `lint` / `precheck` 双轨退出码（`0`/`1`/`2`）、统一 JSON 输出格式与现役脚本说明。
- **[INSTALLED_SKILLS.md](../INSTALLED_SKILLS.md)**：跨 Harness 已安装外部与自研 Skill 来源及常用度索引。

---

## 常用校验与运维命令

```bash
# 1. 仓库元数据、开源卫生与本机软链校验
./scripts/validate-skills.sh
./scripts/validate-skills.sh --no-links          # 仅校验仓库内容（CI / 无 Harness 环境）

# 2. 软链挂载与一站式只读巡检
./scripts/sync-skills.sh                         # 检查 weicoz-* 软链指向
./scripts/skill-sync-audit.sh --no-upstream      # 离线巡检主仓/多远端/备份仓/分层状态

# 3. Skill 分层管理（L1 常驻 / L2 短描述桩 / L3 领域 Hub）
python3 skills/weicoz-skill-tiers/scripts/skill_tiers.py plan
python3 skills/weicoz-skill-tiers/scripts/skill_tiers.py apply
python3 skills/weicoz-skill-tiers/scripts/skill_tiers.py status
python3 skills/weicoz-skill-tiers/scripts/skill_tiers.py deps

# 4. 仓库级 Lint 与核心回归单测
python3 scripts/agents-md-lint.py
python3 scripts/skill-budget-lint.py skills --mode warn
python3 scripts/prose-creep-lint.py skills --mode warn --compact
python3 -m unittest skills/weicoz-skill-tiers/scripts/test_skill_tiers.py scripts/test_lints.py scripts/test_prose_creep_lint.py
```

---

## 发布与多远端约定

- **开源红线**：严禁提交 `.env`、`*.pem`、`*.key`、真实凭据、私有 IP/端口、私有主机名或含个人用户名的绝对路径；路径一律由 `$HOME` / `Path.home()` 或环境变量动态解析。
- **三远端同步**：主仓变更通过校验后，用中文提交说明提交并推送至 `origin`（CNB）、`github` 与 `codeberg` 三个远端。
- **跨设备核查**：如需巡检额外开发机上的本仓同步状态，通过私有环境变量 `WEICOZ_SKILL_EXTRA_HOSTS` 按需配置，不写入仓库文件。
