---
name: weicoz-pstack-sync
version: 1.0.0
description: 无克隆增量同步上游 pstack-claude 技能集与代理参考文档：基于 GitHub Git Trees API 按目录 SHA 精确增改删，经 skills-manager-cli 部署并自动衔接 weicoz-skill-tiers 分层与护栏，零改动上游正文且兼容 Matt 与 Orca 升级。用于“更新 pstack”“检查 pstack 上游更新”“同步 pstack 技能”“校准 pstack 分层”时调用。
---

# weicoz-pstack-sync

无克隆增量同步上游 `michael-denyer/pstack-claude`（或其他兼容仓库）技能集：保持上游原文 0 字节改动，通过 `skills-manager-cli` 管理安装与升级，并自动触发 `weicoz-skill-tiers` 维护 L2/L3 分层与前置护栏。

## 触发与前置条件

- 适用场景：首次无克隆安装 pstack、检查或拉取 pstack 上游新增/修改/删除、同步上游 `agents/*.md` 参考文档、校验跨文件引用与分层一致。
- 必需依赖：`python3`（标准库）、`gh`（已认证 GitHub CLI）、`skills-manager-cli`、`weicoz-skill-tiers`。
- 私有配置默认读取 `$SKILL_TIERS_HOME/pstack-sync.config.json`（默认 `~/.agents/skill-tiers/pstack-sync.config.json`，格式见 [references/config.example.json](references/config.example.json)），无需把个人预设名写进仓库。

## 核心命令

```bash
S="$(readlink -f ~/.agents/skills/weicoz-pstack-sync)/scripts/pstack_sync.py"
# 若本 skill 位于 L3 分层桩下，直接从 library 定位真实目录：
[ -f "$S" ] || S="$(readlink -f ~/.agents/skill-tiers/library/weicoz-pstack-sync)/scripts/pstack_sync.py"

python3 "$S"                         # 默认 dry-run：拉取 Git Trees 快照并汇报增/改/删计划，不写盘
python3 "$S" --apply                 # 执行实际同步、预设写入、全端部署、manifest 备份与 skill_tiers apply
python3 "$S" --force                 # 即使上游 HEAD SHA 未变，也强制核对并刷新分层（可配 --apply）
python3 "$S" --only deslop,teach     # 仅小范围烟测指定上游 skill，不覆盖全量 head_sha
python3 "$S" --allow-non-skill-changes --apply   # 确认 plugins/pstack 非 skills/agents 变更安全后放行
```

## 标准工作流

1. **只读预演**：始终先跑无参 dry-run，向用户展示上游 `HEAD`、新增/更新/删除列表、代理参考文档变动以及是否存在非 `skills/agents` 文件变更。
2. **确认放行**：若上游仅技能更新且用户已明确要求同步，直接加 `--apply`；若检测到 `plugins/pstack/` 非 `skills/agents` 变更（如 hooks/工具映射变化）或存在删除项，先核查差异并获确认后再加 `--allow-non-skill-changes --apply`。
3. **自动闭环**：`--apply` 会依次执行代理文档同步 → `skills-manager-cli` 增量安装/批量预设与全端部署/更新 → 备份 `manifest.json` → `skill_tiers.py plan` 预演（失败自动回滚）→ `skill_tiers.py apply` → 处理上游移除项并复跑 `apply` → 运行 `skill_tiers.py deps` 与跨文件引用审计 → 原子写回 `pstack-sync.json`。
4. **收尾核验**：同步结束后检查 `skill_tiers.py status` 确认 `漂移：0 项`。

## 配置与环境变量

优先级：`CLI 参数 > 环境变量 > pstack-sync.config.json > 内置通用默认值`。

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `PSTACK_SYNC_CONFIG` | 私有配置文件路径 | `$SKILL_TIERS_HOME/pstack-sync.config.json` |
| `PSTACK_SYNC_REPO` | 上游仓库 `owner/repo` | `michael-denyer/pstack-claude` |
| `PSTACK_SYNC_BRANCH` | 上游分支 | `main` |
| `PSTACK_SYNC_PRESETS` | 逗号分隔的 `skills-manager-cli` 预设名 | 空（跳过预设写入） |
| `SKILL_TIERS_HOME` | 分层数据根目录 | `~/.agents/skill-tiers` |
| `SKILLS_MANAGER_HOME` | skills-manager 根目录 | `~/.skills-manager` |
| `SKILL_TIERS_SCRIPT` | `skill_tiers.py` 路径覆盖 | 自动从 `~/.agents/skills/weicoz-skill-tiers` 解析 |

## 红线

- 不得克隆整仓到本地替代增量同步。
- 不得修改 `~/.skills-manager/skills/` 中任何上游 skill 正文（pstack 或 Matt）或 Orca 内置 skill。
- 撞名校验命中任何非 pstack 已装 skill、L1 或其他 Hub 条目时必须中止并报告，不得强行覆盖。
- 仅在总控主开发机运行；远端纯执行机默认不安装 pstack。
