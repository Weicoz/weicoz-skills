# 确定性 Lint / Precheck 契约与沉淀规范

本仓库所有确定性检查脚本（`lint`）与前置变化探测脚本（`precheck`）遵循统一的双轨退出码与 JSON 输出契约，供本机开发、`.githooks/pre-commit` 与各类 AI Harness 调度器直接消费。

## 1. 沉淀准则

- **重复 ≥2 次且可机检必须沉淀**：跨会话重复执行 ≥2 次的固定核查、预算审计、链接/配置核对与变化探测，必须沉淀为纯标准库脚本（`precheck` 或 `lint`），不得仅停留在口头提醒。
- **低频一次性项不得过度脚本化**：只出现一次或高度依赖语义裁决的事项保持人工或规则说明，避免维护僵尸脚本。
- **拦截优先级：结构/测试/Lint 优先于文字规则**：被纠正或同类缺陷再次出现时，优先通过单元测试、类型检查、结构约束或确定性 Lint 拦截；确实无法机检时才补充文字规则并说明原因。

## 2. 双轨退出码契约

| 脚本类别 | 退出码 `0` | 退出码 `1` | 退出码 `2` |
| --- | --- | --- | --- |
| `lint`（确定性门禁） | **通过**：`errors` 为空（允许有 `warnings`） | **拦截**：存在至少 1 条 `errors` | **运行/参数错误**：无法完成检查（如路径/参数非法、Git 环境异常） |
| `precheck`（变化/触发探测） | **唤醒**：命中变化或触发条件，需要唤醒后续执行器 | **跳过**：无变化或未命中条件，静默跳过 | **运行/参数错误**：探测异常，不得静默吞错 |

## 3. 统一 JSON 输出格式

所有 `lint` 与 `precheck` 脚本向 `stdout` 输出合法 UTF-8 JSON（支持 `--compact` 输出单行紧凑 JSON，默认 2 空格缩进）：

```json
{
  "ok": true,
  "gate": "skill-budget-lint",
  "mode": "warn",
  "metrics": {
    "scanned": 98,
    "errors": 0,
    "warnings": 0
  },
  "errors": [
    {
      "rule": "name_mismatch",
      "target": "weicoz-example",
      "line": 1,
      "detail": "foo != weicoz-example"
    }
  ],
  "warnings": [
    {
      "rule": "dangling_relative_ref",
      "target": "weicoz-example",
      "line": 42,
      "detail": "references/missing.md not found under weicoz-example"
    }
  ]
}
```

### 字段约定

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | `bool` | `lint`：`len(errors) == 0`；`precheck`：探测正常完成且无运行错误 |
| `gate` | `string` | 门禁唯一标识，与脚本主名一致（如 `agents-md-lint`、`skill-budget-lint`） |
| `mode` | `"warn" \| "strict" \| "error"` | 执行档位（按脚本契约）；`warn` 下提示项仅进 `warnings`，`strict` / `error` 下升级为 `errors` 阻断 |
| `metrics` | `object` | 量化指标对象（扫描数、字节数、行数、命中数、错误/警告计数等） |
| `errors` | `array<object>` | 阻断项列表，每项必含 `rule`、`target`、`line`、`detail` 四键，可按脚本契约附带可选扩展字段 `excerpt` |
| `warnings` | `array<object>` | 提示项列表，每项必含 `rule`、`target`、`line`、`detail` 四键，可按脚本契约附带可选扩展字段 `excerpt` |

> 开源卫生要求：脚本默认路径必须经 `Path.home()`、环境变量或 CLI 参数解析，不得硬编码真实用户名、私有 IP、端口或明文凭据；密钥命中的 `detail` 一律脱敏为 `"redacted"`。

## 4. 现役 Lint 脚本与接入点

### 4.1 `scripts/agents-md-lint.py`

校验用户级全局 `AGENTS.md` 体积上限、密钥卫生、重复 `RTK.md` 导入及各 Harness 软链/`@` 导入一致性。

```bash
python3 scripts/agents-md-lint.py
python3 scripts/agents-md-lint.py --source ~/.agents/AGENTS.md --max-lines 65 --max-bytes 10240 --compact
python3 scripts/agents-md-lint.py --no-links --source /path/to/AGENTS.md
```

关键参数：`--source`、`--symlink`（可重复）、`--import PATH=MARKER`（可重复）、`--optional-symlink`（可重复）、`--max-lines 65`、`--max-bytes 10240`、`--no-links`、`--mode strict|warn`、`--compact`。

### 4.2 `scripts/skill-budget-lint.py`

校验 `SKILL.md` 的 YAML frontmatter 合法性、L1 `description` 字符预算、正文体积预算、缺少 `references/` 拆分候选与相对路径断链提示。

```bash
python3 scripts/skill-budget-lint.py skills --mode warn --max-desc-chars 400 --max-body-bytes 16384
python3 scripts/skill-budget-lint.py skills --tracked-only --mode strict --compact
```

规则分级：
- **硬错误（`warn` 与 `strict` 均阻断）**：`root_missing`、`missing_frontmatter`、`missing_name`、`name_mismatch`、`duplicate_name`、`missing_description`。
- **预算项（`warn` 提示、`strict` 阻断）**：`desc_over_budget`、`skill_md_over_budget`、`extract_references_candidate`。
- **断链提示（恒为 `warn`，绝不硬阻断）**：`dangling_relative_ref`；自动换算含 YAML frontmatter 偏移的真实行号，并豁免兄弟 Skill 引用、本 Skill `assets/templates/` 或 `references/` 同名模板目标路径、外部 Skill 及 `$VAR/` 路径。

### 4.3 Git 钩子与回归测试

- **`.githooks/pre-commit`**：
  1. 复用 `scripts/validate-skills.sh --no-links --tracked-only`（元数据与开源卫生硬门禁）；
  2. 涉及 `skills/` 暂存改动时增量运行 `skill-budget-lint.py --tracked-only --mode warn`，输出精简预算提示且不拦截提交（若出现硬错误如缺失 frontmatter/name 不匹配仍会按退出码 `1` 拦截）；
  3. 涉及 `scripts/agents-md-lint.py`、`scripts/skill-budget-lint.py`、`scripts/test_lints.py` 或 `.githooks/pre-commit` 时自动运行 `python3 -m unittest scripts/test_lints.py`。
- **单元测试**：`python3 -m unittest scripts/test_lints.py`。

### 4.4 `skills/weicoz-0to1-ship/scripts/research_ux_lint.mjs`

面向 0→1 新产品（自主立项、指定项目直接开工、复制旧底座、旧站重构与跨窗口交接）的需求调研、竞品实操与 UX 验收确定性 JSON Lint，完全遵守本契约双轨退出码（`0/1/2`）与统一 JSON 字段（含 `structural_only: true` 与声明“不替代真实验收”）。

```bash
node skills/weicoz-0to1-ship/scripts/research_ux_lint.mjs --file <规格记录.md> --stage predev --mode strict
node skills/weicoz-0to1-ship/scripts/research_ux_lint.mjs --dir <项目目录> --stage launch --mode strict --compact
```

关键能力：拦截缺失立项要素与证据、网页说明伪充实操、表面成功（按钮/200/截图）冒充产物核验、`E__→R__→T__` 与本地文件断链、未验证冒充通过、缺三态分离汇报（文档齐备/产品实现/生产验证）、关键上线门禁失败宣称可上线、敏感信息入证据（`detail: "redacted"`）与跨项目授权污染；同时合法放行带原因与补验动作的 `未验证` 及带合理理由的 `跳过/不适用`。

- **单元测试**：`node --test skills/weicoz-0to1-ship/scripts/research_ux_lint.test.mjs`（随 `.githooks/pre-commit` 在 `skills/weicoz-0to1-*/` 变更时自动执行全量 0→1 回归）。

### 4.5 `scripts/prose-creep-lint.py`

防文字防线回流元 Lint（Prose-Creep Meta-Lint），扫描 Skill 与 `references/*.md` 中本应下沉为代码门禁的手工核对清单与确定性断言：

```bash
python3 scripts/prose-creep-lint.py skills/weicoz-epic-seven --mode error --compact
python3 scripts/prose-creep-lint.py skills --mode warn --compact
python3 scripts/prose-creep-lint.py skills --tracked-only --mode warn --json-out report.json
```

规则集合：
- `PROSE-CREEP-001`：手工逐项核对清单（含「执行后必须逐项检查 / 人工核对以下 / 确认以下全部字段」等非 CLI 指针清单元数据）。
- `PROSE-CREEP-002`：自然语言写死可代码校验的数值/格式/统计/存在性/隐私/回读断言（未指向对应可执行 CLI 门禁）。
- `PROSE-CREEP-003`：连续 `>=3` 条无 CLI 门禁绑定与 `<!-- human-gate: ... -->` 豁免的固定后置文字检查块。
- **降噪与精准作用域**：跳过 frontmatter/代码块/多行注释，排除路由导航表与 `<!-- rule-index: readonly -->` 只读 Rule-ID 速查表（不放行普通文字核对表），白名单放行短 CLI 门禁指针，`<!-- human-gate: <rule_id_or_reason> -->` 仅豁免紧邻 1 条列表项或 1 段且拒绝空/占位理由。
- **单元测试与变异回放**：`python3 -m unittest scripts/test_prose_creep_lint.py -v`。
