# weicoz-ask

个人 weicoz skills 的总览与 Help 入口。

## 适用场景

- 不知道某个任务该用哪个个人 Skill
- 想查看个人 Skill 的分组和用途
- 需要把目标、输入、约束和验收标准压缩成一行专业提示词
- 需要区分相近 Skill 的适用边界

## 主要行为

1. 读取仓库 README 分组和各 Skill 的 frontmatter，不维护重复清单。
2. 按用户原话关键词查找候选 Skill。
3. 读取前 2–3 个候选的说明，选出一个主 Skill。
4. 解释推荐理由和相近候选差异。
5. 生成一行可直接复制的调用提示词，包含目标、输入、约束、交付物和验收标准。

## 调用

```bash
node scripts/ask.mjs
node scripts/ask.mjs 竞品
node scripts/ask.mjs --check
```

Codex 可使用 `$weicoz-ask`，其他支持斜杠调用的 Harness 可使用 `/weicoz-ask`。
