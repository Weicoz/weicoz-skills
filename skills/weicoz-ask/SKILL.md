---
name: weicoz-ask
version: 1.1.0
description: 个人 weicoz skills 总览与 Help 入口：按用户的目标、输入、约束和交付物，找出最适合的 weicoz skill，说明为什么、具体做什么、如何调用，并生成一行可直接复制的专业提示词。用于“不知道该用哪个 skill”“我的 skill 里有没有能做 X 的”“这件事怎么说给 AI”“我有哪些个人 skill”。开发流程下一步问 weicoz-ask-dev；第三方 skill 用 weicoz-skill-tiers 的 find。
---

# weicoz-ask

范围只限个人 weicoz skills（`skills/` 下的自研 skill）。清单不手写：脚本每次现读仓库 README 的“Skill 清单”分组和各 `SKILL.md` 的 frontmatter，新增 skill 后自动可查。

## 1. 先分流

| 用户问的 | 交给 |
| --- | --- |
| 开发项目“现在该干什么”“下一步用哪个 skill” | `weicoz-ask-dev`（读仓库状态判断节点） |
| 小游戏项目的阶段与检查点 | `weicoz-game-flow` |
| 第三方或非 weicoz skill，或要知道分层位置 | `weicoz-skill-tiers` 的 `find <关键词>` |
| 其余：“有没有能做 X 的 weicoz skill”“我有哪些 skill”“不知道怎么描述任务” | 本 skill 第 2–4 节 |

## 2. 查找

`<skill 目录>` 是本文件所在目录；用了分层工具时是 `~/.agents/skill-tiers/library/weicoz-ask`。

```bash
node <skill 目录>/scripts/ask.mjs                # 按 README 分组列出全部
node <skill 目录>/scripts/ask.mjs 飞书 收款       # 按关键词排序，最多 8 条
node <skill 目录>/scripts/ask.mjs --check        # 列出 README 漏分组的 skill
```

- 关键词用用户原话里的名词，中英都试；无匹配时换同义词再查一次，仍无就如实说“仓库里没有”，再转 `skill_tiers.py find`。
- 脚本找不到仓库时，按其报错设置 `WEICOZ_SKILLS_REPO`。
- 候选不止一个时，读前 2–3 个的 `SKILL.md` 开头和 description，按适用条件区分，不凭名字猜。

## 3. 生成一行专业提示词

当用户不知道该用哪个 skill，或知道目标但不会组织任务时，先选择一个主 Skill，再生成一行可直接复制的提示词。提示词必须包含：

- `Skill`：调用名，Codex 使用 `$weicoz-...`，其他支持斜杠调用的 Harness 使用 `/weicoz-...`
- `目标`：要完成的结果
- `对象/输入`：项目、文件、链接、数据或当前状态
- `约束`：只读、不得改代码、预算、时间、隐私和授权边界
- `交付与验收`：希望得到什么产物，怎样判断完成

推荐的一行格式：

```text
$<skill-name> 请对 <对象> 完成 <目标>；输入为 <材料/路径/链接>；遵守 <约束>；交付 <产物>，并用 <验收标准> 验证。
```

输出时先用一句话说明推荐的 Skill 和理由，再单独给出这一行提示词。用户只要提示词时，只输出这一行。

示例：

```text
$weicoz-competitor-reverse-engineering 请对 TallyStmt 做一轮竞品逆向分析；输入为现网首页、定价页、2 个直接竞品和公开差评；只读，不登录、不上传敏感文件、不改代码；按六问交付证据、推测、未确认、最小实验、埋点和验收指标。
```

如果没有足够信息，先问一个最短的关键问题。若仓库没有合适的 weicoz skill，再转 `weicoz-skill-tiers` 的 `find <关键词>`，不得凭名字硬配。

## 4. 回答格式

- 首句给推荐的 skill 名和一句理由。
- 有相近候选时，用一行说明它们的区别和各自何时用。
- 写出调用方式：`/<name>`（Codex 为 `$<name>`）；调用被拒或找不到时读 `~/.agents/skill-tiers/library/<name>/SKILL.md` 执行。
- 用户只要清单时，原样给脚本的分组输出，不加评价。
- 用户需要生成提示词时，必须给出一行完整提示词，不把字段拆成模板让用户自行填空。

## 5. 维护

新增 skill 后在仓库 README 的对应 `####` 分组表里加一行；`ask.mjs --check` 退出码 1 表示有漏分组。
