# weicoz skills

面向 AI Agent 与终端用户的自研技能集合（支持 DSH、Codex、Claude Code、Antigravity、Kimi Code）。

每个 Skill 独立成目录，自带 `version`，通过软链接挂到各 harness 的 skills 目录。共 **99 个在用 Skill**，另归档 **3 个已弃用 Skill**。

---

主仓库：[CNB](https://cnb.cool/jy-project/weicoz-skills)。保留 [GitHub](https://github.com/Weicoz/weicoz-skills) 与 [Codeberg](https://codeberg.org/jy_project/weicoz-skills) 远端。

## 快速开始

**1. 克隆仓库**

```bash
git clone https://cnb.cool/jy-project/weicoz-skills.git
cd weicoz-skills
```

**2. 挂到 harness**

每个 harness 读取各自的 skills 目录。把需要的 Skill 软链进去即可（指向本仓库，不要复制正文）：

```bash
SKILL=weicoz-feishu-task-tracker
ln -s "$PWD/skills/$SKILL" ~/.agents/skills/$SKILL         # 通用入口
ln -s "$PWD/skills/$SKILL" ~/.dsh/skills/$SKILL            # DSH
ln -s "$PWD/skills/$SKILL" ~/.codex/skills/$SKILL          # Codex
ln -s "$PWD/skills/$SKILL" ~/.claude/skills/$SKILL         # Claude Code
ln -s "$PWD/skills/$SKILL" ~/.kimi-code/skills/$SKILL      # Kimi Code
ln -s "$PWD/skills/$SKILL" ~/.gemini/config/skills/$SKILL  # Antigravity
```

只挂需要的，不必全量。同一 Skill 只维护一份源文件，多入口全部指向它。

挂载数量多时用脚本一次建好，并随时检查有没有指错地方：

```bash
./scripts/sync-skills.sh           # 只检查：软链是否都指向本仓库
./scripts/sync-skills.sh --apply   # 修复：重指漂移的软链、补上缺失挂载
./scripts/sync-skills.sh --apply --skill weicoz-feishu-task-tracker   # 只处理一个
./scripts/skill-sync-audit.sh      # 一站式只读巡检：主仓未提交/三远端/跨设备/备份仓/上游外部 skill 更新与分层状态
```

脚本只管理 `weicoz-*` 条目，不碰其他 Skill。harness 目录可用 `WEICOZ_SKILL_HARNESS_DIRS`（冒号分隔）覆盖。

**3. 配置私有凭据**

需要外部服务的 Skill 带 `config.example.yaml` 模板。复制到 `~/.config/<skill-name>/config.yaml`，填真实值，权限设 `600`。**真实配置永不进 Git。**

```bash
mkdir -p ~/.config/weicoz-feishu-task-tracker
cp skills/weicoz-feishu-task-tracker/config.example.yaml ~/.config/weicoz-feishu-task-tracker/config.yaml
chmod 600 ~/.config/weicoz-feishu-task-tracker/config.yaml
```

环境变量类配置参考 [.env.example](./.env.example)。

---

## Skill 清单

版本号取自各 `SKILL.md` frontmatter 的 `version` 字段。

#### 游戏与串流诊断

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-gaming-optimization`](skills/weicoz-gaming-optimization/) | 1.0.0 | NVIDIA驱动、DLSS模型与逐游戏建议；可恢复A/B及串流验收；公开来源与本地现场附件分离 |
| [`weicoz-mesh-p2p-ops`](skills/weicoz-mesh-p2p-ops/) | 1.0.2 | P2P 组网排障（EasyTier/Tailscale/DERP）、广播风暴与 WebRTC 云串流 TUN 冲突诊断、链路验收及移动端单 VPN 共存方案 |
| [`weicoz-azur-promilia-homestead`](skills/weicoz-azur-promilia-homestead/) | 1.1.0 | 《蓝色星原：旅谣》家园劳作与奇波牧场自动化重配：批扫小屋、纯本地 OCR+HSV 像素解析器（Fail-Closed 单格复核零 LLM 读图）、匈牙利算法最优配队、牧场去童工满编与闭环核验 |
| [`weicoz-azur-promilia-daily`](skills/weicoz-azur-promilia-daily/) | 1.2.0 | 《蓝色星原：旅谣》ok-ap MCP 日常编排：模拟器严格互斥防卡死守卫、提权互动启动与升级版权弹窗阻塞 MCP 1 次安全重启自愈（--wait-mcp 默认 90s）、带 15s 弱加载 OCR 到达守卫与页签核验的星赐缺口智能选关（排除基础训练）、可选 weicoz-local-ai-suite 只读视觉定位（locate）与失败视觉诊断/一次性坐标兜底（--local-ai-diag，默认关闭且 503 优雅降级）、游戏内自动战斗防错、升级弹窗/切页超时/大月卡 30s 跳转超时有界自愈 |
| [`weicoz-epic-seven`](skills/weicoz-epic-seven/) | 1.17.1 | 《第七史诗》国际服统一规则真源与全链路运维中枢：`gear_rules.json` v2.2 单一规则真源与 47 黄金用例/I1–I14 形式化证明、公共高速实机驱动底座（`e7_fast_driver.py`：`nemu_ipc` 11ms 内存直读 + 持久 `adb shell` 36ms 断线重连 + 零硬编码动态环境探测 `discover_adb_and_nemu` + 分级快速 OCR + 视觉金币守卫）、全链路确定性实机自动化（`expedition` 纯 3 远征像素极速轮转引擎：0.57ms 像素门禁/13ms 微裁 OCR/防卡顿数据就绪校验/战斗零全屏 OCR/进战网络异常快检/异常自动记单与可选 `--auto-recover`/`--wait-reconnect` 断线每 3 分钟自动连线检测与连通秒冷重启续跑/光暗水 3 远征×阶段 3/2/1 全难度零死等快轮/单房仅打 1 次四重硬锁/天空石永久硬禁+生命之叶 3 重像素硬锁/一键领奖、`recover` 15 态分级重登异常自愈（含前台包名/桌面拉起、`APP_UPDATE_REQUIRED` 零副作用 Fail-Closed、无进展 BACK 早停）与有界 3 分钟连线守候目标导航及可选 `--local-ai-diag` 失败现场只读视觉诊断附注、`faults` 统一异常反馈单稳定根因指纹去重脱敏管理与可选 `local_ai_diag` 附注、`lock` 按 ID 自动上锁解锁与 I8 保护、`craft` 钢铁工坊 10 连敲铁与炼金塔定向炼制、`apply-mod` 属性变换石 6 重门禁打石状态机、`daily-audit` 每日 07:00 日清只读巡检与抓包增量对比、`shop-audit` 暗影商会/降临交易所/支线商店清点与确认式购买、`blessing-assign` 6 座 30 槽星座祝福塞槽器、`delegate` 通用原生托管、`inspect` 纯只读实屏巡检含 `BlessingIconMatcher` 图标 ZNCC 匹配、`fact-check` STOVE 官方核验、`advent` 降临编队/情报采录/试阵矩阵、`equip` 全自动零金换装含副词条 1–4 实测代价模型/三大卡顿热点状态确认/套装弹窗绝对锚点、`vault-move`/`select-batch`/`batch-enhance`/`reforge`/`find-bag`/`clean-bag`/`clean-vault`）、AES/Fribbels 统一驱动（`sync-aes`/`driver-status`/`capture`）、声明式多波次配装编排（`regear-plan`）与 15 项机械硬门禁交互式 HTML 审核报告（`regear-report --strict-exit`） |

#### 游戏攻略与资料

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-game-guide`](skills/weicoz-game-guide/) | 1.0.0 | 任意游戏的攻略库与问答：1 主源 + 2–3 交叉源、证据登记、版本更新与 Orca 周更自动化 |

#### 小游戏开发（Cocos Creator 3.8 + 微信小游戏）

编辑器自动化统一走 [funplay-cocos-mcp](https://github.com/FunplayAI/funplay-cocos-mcp)；开工先读 `weicoz-game-flow`。

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-game-flow`](skills/weicoz-game-flow/) | 1.11.1 | 总流程：先找乐趣（灰盒）再工程化，人工检查点集中到 4 个节点与验收包，衔接 Matt 流程 |
| [`weicoz-game-design`](skills/weicoz-game-design/) | 1.8.0 | 参考视频抽帧拆解、可量化对标指标、可解关卡生成器、数值、交互、IP 安全 |
| [`weicoz-cocos-dev`](skills/weicoz-cocos-dev/) | 1.6.0 | 规则核与视图分层、主控组件、Cocos 坑点、离线类型检查脚本、微信与抖音存档/分享/广告/隐私、后台资料次数与上线检查 |
| [`weicoz-cocos-run`](skills/weicoz-cocos-run/) | 1.11.2 | 预检、一键 web 验收（cocos-verify，缩小范围不出通过、试玩结果由运行器复核）、试玩运行器与联系图、标准测试钩子模板、预览与手机地址自检、验证分级 |
| [`weicoz-game-assets`](skills/weicoz-game-assets/) | 1.7.0 | 美术方向与风格锚点、素材契约、网格图切分裁边检查、字体授权与字形核对、导入与首包预算 |

#### 飞书与办公自动化

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-feishu-task-tracker`](skills/weicoz-feishu-task-tracker/) | 2.1.0 | 读飞书任务清单、盘点逾期临期、写评论并 @ 负责人、改状态与进度、同步关注人；含只读盘点与评论写入两个脚本 |
| [`weicoz-feishu-receipt-base`](skills/weicoz-feishu-receipt-base/) | 1.1.1 | 银行与微信证据收款入账、金额和字段校验、渠道返点对账与开发绩效核算 |
| [`weicoz-feishu-salary-base`](skills/weicoz-feishu-salary-base/) | 1.0.0 | 飞书工资多维表读写、按月生成草稿、导入个税表回填社保与个税 |
| [`weicoz-mail-guard`](skills/weicoz-mail-guard/) | 1.4.4 | 多邮箱只读拉取、单次调用 brief 简报、默认直跑可选子代理、验证码与登录链接提取、时间与来源邮箱强制标注 |
| [`weicoz-monthly-reconciliation-xlsx`](skills/weicoz-monthly-reconciliation-xlsx/) | 1.0.0 | 按固定 Excel 模板生成月度对账单，不改列、先预览后生成 |
| [`weicoz-harness-notify`](skills/weicoz-harness-notify/) | 1.0.0 | 为 Codex / Claude Code / DSH / AGY 安装并验证完成通知（Bark、TG、飞书、ntfy） |
| [`weicoz-md2pdf`](skills/weicoz-md2pdf/) | 1.0.0 | Markdown 转固定 A4 排版 PDF，中文不丢字，表格不塌列，一条命令批量出稿 |

#### 客户需求、报价与交付文档

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-pm-requirements-from-docs`](skills/weicoz-pm-requirements-from-docs/) | 1.0.0 | 把客户需求材料整理成 PM 可读的需求文档：业务模型、流程、身份、奖励、报价 |
| [`weicoz-custom-feature-checklist`](skills/weicoz-custom-feature-checklist/) | 1.0.0 | 把沟通记录整理成可交付功能清单初稿，只留定制部分并区分待确认项 |
| [`weicoz-gameplay-rules`](skills/weicoz-gameplay-rules/) | 1.0.0 | 把已定案的客户玩法写成条款式规则说明，可直接发给客户逐条核对签字 |
| [`weicoz-client-model-explainer`](skills/weicoz-client-model-explainer/) | 1.0.0 | 用费曼技巧与 ASCII 图向零背景读者完整解释客户模式，保留功能、奖励、限制及冲突 |
| [`weicoz-demand-mindmap-organizer`](skills/weicoz-demand-mindmap-organizer/) | 1.0.0 | 把沟通记录整理成客户可读需求导图，直接产出可打开的 .xmind 文件 |
| [`weicoz-requirement-spec-writer`](skills/weicoz-requirement-spec-writer/) | 1.0.0 | 追问澄清需求边界，生成并持续维护 SPEC.md / PRD |
| [`weicoz-project-quote-estimator`](skills/weicoz-project-quote-estimator/) | 1.0.0 | 生成可签约核对的逐项报价与第三方成本文档（含服务器、上架费） |
| [`weicoz-custom-contract-docx`](skills/weicoz-custom-contract-docx/) | 1.0.0 | 按 .docx 模板生成定制开发合同并完成渲染验收 |
| [`weicoz-jy-design-demand-archive`](skills/weicoz-jy-design-demand-archive/) | 1.0.0 | 把客户沟通与附件归档到 jy-design 项目目录，再产出导图、需求或报价 |
| [`weicoz-mode-commerce-research`](skills/weicoz-mode-commerce-research/) | 1.0.0 | 研究模式电商、社群团购、多层级分销的商业模式与系统表达 |

#### 产品机会与市场调研

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-ai-product-opportunity`](skills/weicoz-ai-product-opportunity/) | 1.0.0 | 用购买理由、供需失衡、MVP 闭环、Alpha 窗口评估 AI 产品机会 |
| [`weicoz-startup-pressure-test`](skills/weicoz-startup-pressure-test/) | 1.0.0 | 用早期创业框架压测想法，给 strong / weak / pivot 判定与两周计划 |
| [`weicoz-always-on-track-founder`](skills/weicoz-always-on-track-founder/) | 1.0.0 | 把创业直播笔记转成可执行的决策与行动系统 |
| [`weicoz-brd-market-research`](skills/weicoz-brd-market-research/) | 1.0.0 | 3 小时 BRD 流程评估产品机会，输出 GO / NO-GO 决策 |
| [`weicoz-brd-kdroi-fusion`](skills/weicoz-brd-kdroi-fusion/) | 1.0.0 | KDRoi 关键词 Gate + 6 步 BRD，一体评估出海产品机会 |
| [`weicoz-demand-mining-kdroi`](skills/weicoz-demand-mining-kdroi/) | 1.0.0 | 基于搜索量、CPC、KD 做工具站需求挖掘与四步验证 |
| [`weicoz-first-keyword-free-tools`](skills/weicoz-first-keyword-free-tools/) | 1.0.0 | 用免费工具从一个种子词里选出值得先做的第一个关键词 |
| [`weicoz-liu-xiaopai-perspective`](skills/weicoz-liu-xiaopai-perspective/) | 1.0.0 | 以刘小排的思维框架与表达方式做产品决策与效率诊断 |
| [`weicoz-cn-demand-liu-xiaopai`](skills/weicoz-cn-demand-liu-xiaopai/) | 1.0.0 | 中文平台近 30 天痛点挖掘，再用刘小排视角判断可持续交易 |
| [`weicoz-reddit-pain-evidence`](skills/weicoz-reddit-pain-evidence/) | 1.0.0 | 从 Reddit 帖子与评论挖真实痛点，按抱怨型标准判定真需求 |
| [`weicoz-reddit-pain-liu-xiaopai`](skills/weicoz-reddit-pain-liu-xiaopai/) | 1.0.0 | Reddit 痛点证据 + 刘小排视角 + 可持续交易判断一体化 |
| [`weicoz-reddit-opportunity-semrush`](skills/weicoz-reddit-opportunity-semrush/) | 1.0.0 | Reddit 需求交叉验证后用 Semrush 门槛筛选，输出机会报告 |
| [`weicoz-reddit-research-automation`](skills/weicoz-reddit-research-automation/) | 1.0.0 | 可定时、可重复的 Reddit 研究流水线，产出带证据的 Markdown 报告 |
| [`weicoz-toolify-month-rank-filter`](skills/weicoz-toolify-month-rank-filter/) | 1.0.0 | 查 Toolify 月度 AI 工具榜，按访问量、增长、类型筛选 |
| [`weicoz-semrush-ego-browser`](skills/weicoz-semrush-ego-browser/) | 1.0.0 | 用真实浏览器操作 Semrush，按 KD / Volume / CPC 阈值提取数据 |

#### 内容写作与公众号

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-wechat-article-writer`](skills/weicoz-wechat-article-writer/) | 1.0.0 | 公众号文章写作：选题、标题、大纲、正文、改写、审稿与头条压缩 |
| [`weicoz-wechat-official-account-operator`](skills/weicoz-wechat-official-account-operator/) | 1.0.0 | 公众号运营：定位、选题、发布计划、增长转化与数据复盘 |
| [`weicoz-wechat-save-template-deploy`](skills/weicoz-wechat-save-template-deploy/) | 1.0.0 | wechat-save-template 本地预检、远端部署与会话存档入库验证 |

#### 视觉设计与图像提示词

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-gptimage2-prompts`](skills/weicoz-gptimage2-prompts/) | 1.0.0 | GPT-Image-2 提示词总入口：判断场景并补齐主体、文字、构图、比例 |
| [`weicoz-gptimage2-commercial-visuals`](skills/weicoz-gptimage2-commercial-visuals/) | 1.0.0 | 电商主图、品牌海报、Banner、产品套图的商业视觉提示词 |
| [`weicoz-gptimage2-info-ui-text`](skills/weicoz-gptimage2-info-ui-text/) | 1.0.0 | 信息图、UI 截图、中文长文字海报等文字密集图提示词 |
| [`weicoz-gptimage2-style-reference-edit`](skills/weicoz-gptimage2-style-reference-edit/) | 1.0.0 | 风格化、参考图编辑、真实摄影、角色一致性与艺术玩法提示词 |
| [`weicoz-goosedesigns`](skills/weicoz-goosedesigns/) | 1.0.0 | 做页面前先检索本地视觉参考库，保证设计多样性 |
| [`weicoz-page-design-harness`](skills/weicoz-page-design-harness/) | 1.0.0 | 按产品、用户、约束与验收标准设计与审查页面 |
| [`weicoz-page-layout-ascii-guide`](skills/weicoz-page-layout-ascii-guide/) | 1.0.0 | 内容已知但不知如何排版时，产出 ASCII 页面骨架 |
| [`weicoz-ui-pro`](skills/weicoz-ui-pro/) | 0.29.1 | 面向 AI Agent 的专业级界面设计方法（免登录自研版）：单方向深化、记忆点打磨、多风格同屏对比与 10 分制评审，支持上游同步 |
| [`weicoz-tree-swimlane-diagram`](skills/weicoz-tree-swimlane-diagram/) | 1.0.0 | 树状泳道流程图：竖向泳道 + 角色标题 + 判断分支，交付前验遮挡 |

#### 编码代理协作与派单

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-session-hub`](skills/weicoz-session-hub/) | 2.0.0 | 总控会话协调多个代理会话：默认优先 Orca，不可用时回退 Herdr pane 或 Claude Code 会话消息，派任务、收汇报、验收 |
| [`weicoz-session-recall`](skills/weicoz-session-recall/) | 1.0.1 | 跨 harness 检索历史会话，回答“我以前做过什么”（支持经 `weicoz-local-ai-suite` 阶段 3 本地重排并优雅回退） |
| [`weicoz-claude-account-ops`](skills/weicoz-claude-account-ops/) | 1.0.0 | Claude Code 多账号切换运维：固定顺序、三项前置检查、槽位凭据修复 |
| [`weicoz-agent-implement`](skills/weicoz-agent-implement/) | 2.0.0 | 把单张票据委派给编码代理实现（默认经 Orca 派单，备选本机 Codex CLI），派单方监控与验收 |
| [`weicoz-agent-implement-spec`](skills/weicoz-agent-implement-spec/) | 2.0.0 | 按依赖图编排整份规格，每票经 Orca 派单（默认）并统一合并验收 |
| [`weicoz-multi-worktree-dev-v3`](skills/weicoz-multi-worktree-dev-v3/) | 1.0.0 | 多 worktree 隔离开发与精确集成，按风险分级验证（当前版本） |
| [`weicoz-worktrunk`](skills/weicoz-worktrunk/) | 1.1.1 | 优先用 worktrunk（wt）替代 git worktree，写时复制复用构建缓存；发现旧用法主动建议迁移并给出切换流程 |
| [`weicoz-log-driven-ai-development`](skills/weicoz-log-driven-ai-development/) | 1.0.0 | 用日志把关键流程与结果变得可查，便于 AI 排查与验证 |
| [`weicoz-ai-dev-os`](skills/weicoz-ai-dev-os/) | 1.0.0 | 安装或同步项目级 AI 开发治理、宪法、SDD 与架构护栏 |
| [`weicoz-codex-context-window-override`](skills/weicoz-codex-context-window-override/) | 1.0.0 | 用 model_catalog_json 修改 Codex 上下文窗口，含备份与回滚 |
| [`weicoz-code-review`](skills/weicoz-code-review/) | 1.7.0 | 省 token 的本地代码审查：fork 给 Sonnet 执行、Haiku 批量打分过滤误报，主对话只收报告；规范文件从基础分支读，查假测试，审查范围含未提交与未跟踪文件，高风险目录加独立审查；装有 open-code-review（`ocr`）时大档追加语言规则清单，`WEICOZ_CR_OCR=1` 时由 agy（Gemini）读 ocr delegate 选出的范围与规则做跨家审查，无需配置 ocr 模型（Claude Code 需先运行 `scripts/install-agents.sh`） |
| [`weicoz-ask`](skills/weicoz-ask/) | 1.0.0 | 全部自研 skill 的总导航：脚本现读 README 分组与各 SKILL.md，按关键词找该用哪个 weicoz skill；开发流程下一步交给 weicoz-ask-dev |
| [`weicoz-ask-dev`](skills/weicoz-ask-dev/) | 1.3.2 | 这套开发 skill 的导航：脚本读仓库状态判断当前节点（未建仓、验证未接入、实现中、待合并、待实现、空闲），再说明该用哪个 skill；覆盖 Matt 主流程与 weicoz/pstack 外挂、Web 与小游戏分支、委派 |
| [`weicoz-verify`](skills/weicoz-verify/) | 1.8.0 | 通用验证约定：唯一结论行、秒级/快检/全检三档、修复上限、评分配置防改、证据留存、合并与上传门禁、四级验证状态、防自评与分层 UX 审查（客观 UX 体检清单、量化体验指标留证与深度设计评审委派）；按项目类型选适配器（Cocos、Web、自建）；Web 适配器 web-verify.mjs |
| [`weicoz-govern`](skills/weicoz-govern/) | 1.2.1 | 长期项目定期体检：AGENTS.md 体积、零断言端到端流程与缺功能地图、文档死链与疑似过期、孤儿测试与假测试、worktree 清理候选；规则严进常删，删除前必须列清单确认（retro 的补充） |
| [`weicoz-implement-verified`](skills/weicoz-implement-verified/) | 1.4.0 | 照 Matt implement / implement-spec 原文执行，前置测试频率纪律，收尾必跑全检，审查用 weicoz-code-review，收尾跑项目验证命令交证据 |
| [`weicoz-app-review-preflight`](skills/weicoz-app-review-preflight/) | 1.3.1 | App Store（iOS）与应用宝（安卓，重点适配 uni-app）多仓联合 AI 上架预审：自动探测并按需拉取安装缺失工具、6 轨全量扫描（配置/条件编译双端对立冲突/图标 Alpha/隐私正文与权限交叉核验/IPA/APK/ASC/隐私/纯视觉 UI，真机优先委派 `weicoz-pinky-phone`）、Skeptic 反证、多轨聚合与强制原因证据输出 |

#### 浏览器与信息获取

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-ego-browser-reddit`](skills/weicoz-ego-browser-reddit/) | 1.0.0 | 用 ego-browser 查 Reddit、抓评论并落盘归档 |
| [`weicoz-ego-browser-x`](skills/weicoz-ego-browser-x/) | 1.0.0 | 用 ego-browser 查 x.com、抓线程并落盘归档 |
| [`weicoz-last30days-cn-bridge`](skills/weicoz-last30days-cn-bridge/) | 1.0.0 | last30days-cn 的本地修复封装，保留官方 skill 可升级 |

#### 本机环境与运维

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-free-token-checkin`](skills/weicoz-free-token-checkin/) | 1.0.1 | 每日签到 AI 免费额度：运行 Magpie 签到、回读每日额度与余额，区分自动发放、网页签到、客户端签到；不代登录 |
| [`weicoz-magpie-sync`](skills/weicoz-magpie-sync/) | 1.0.0 | 同步本地与远端 Magpie 配置，使用同一 WebDAV 账号的独立目录备份，密钥只存本机密钥库 |
| [`weicoz-mac-procmon`](skills/weicoz-mac-procmon/) | 1.0.0 | 查本机 CPU / 内存 / 磁盘异常，做进程归因与告警排查 |
| [`weicoz-pinky-phone`](skills/weicoz-pinky-phone/) | 1.2.1 | 用 Pinky 操作真机（Android / iPhone `--ios`）：MCP 客户端、预检、自动恢复选路、审批与接管、读屏兜底、转账边界（零硬编码） |
| [`weicoz-abc-enterprise-transfer`](skills/weicoz-abc-enterprise-transfer/) | 1.0.0 | 农行企业掌银单笔转账填单到最终确认页；不代点最终确定，不代输密码、验证码和 Key宝 |
| [`weicoz-mac-rescue`](skills/weicoz-mac-rescue/) | 1.0.0 | 卡顿与磁盘满的现场急救：swap 吃盘、僵尸启动项、进程泄漏、系统进程误判 |
| [`weicoz-harness-config-sync`](skills/weicoz-harness-config-sync/) | 2.0.5 | 同步 Codex / DSH / agy / Kimi Code 与可选 Shell 配置，支持预览、冲突保护、设备覆盖与回滚 |
| [`weicoz-skill-tiers`](skills/weicoz-skill-tiers/) | 1.9.0 | skill 分层与日常同步巡检：L1 常驻、L2 短描述桩、L3 领域 Hub 收纳且可手动 /name 调用；集成 `skill-sync-audit.sh` 每次必查主仓/跨设备未提交改动、备份仓同步与上游外部 skill 更新 |
| [`weicoz-pstack-sync`](skills/weicoz-pstack-sync/) | 1.0.0 | 无克隆增量同步上游 pstack-claude 技能集与代理参考文档：基于 GitHub Git Trees API 按目录 SHA 增改删、自动冲突保护并衔接 weicoz-skill-tiers 分层与护栏 |
| [`weicoz-dsh-repos-update-check`](skills/weicoz-dsh-repos-update-check/) | 1.0.0 | 只读检查 DSH 本体与已装插件仓库的更新和实装差异 |
| [`weicoz-frp-port-dispatch`](skills/weicoz-frp-port-dispatch/) | 1.0.0 | 配置、迁移与排查 FRP 端口转发与开机自启 |
| [`weicoz-claude-citadel-routing`](skills/weicoz-claude-citadel-routing/) | 1.1.1 | 排查 Bettbox 域名打不开、Fake-IP、WebRTC 串流与错误出口，维护 Claude Citadel 单主源分流规则并验证实网结果 |
| [`weicoz-claude-signup-ops`](skills/weicoz-claude-signup-ops/) | 1.0.0 | Claude 网页注册：BitBrowser 指纹窗口、出口与分流核验、cf_clearance 复用、Proton/邮箱与 hCaptcha 人工接管 |
| [`weicoz-3a-game-manifest`](skills/weicoz-3a-game-manifest/) | 1.0.0 | 从 3a.lol 提取 Steam 入库清单并归档，附画质帧率预测 |
| [`weicoz-wsy-ops`](skills/weicoz-wsy-ops/) | 1.0.0 | 经 wsy CLI 排查与升级已部署的 WSY PHP 项目：读文件日志、只读查库，变更走计划并经宿主弹窗批准后执行、可回滚 |
| [`weicoz-apple-id-signup`](skills/weicoz-apple-id-signup/) | 1.1.0 | 注册任意区域 Apple ID（App Store 外区）：选国家填表、验证人工接管、凭据落盘，并按区域生成账单地址与电话（TR/US/JP/HK/UK 等模板） |
| [`weicoz-local-ai-suite`](skills/weicoz-local-ai-suite/) | 1.1.0 | 调用内网本地多模态与决策网关（RapidOCR / D3-mini 默认 / D3-flash 独占 / OmniParser v2 / Qwen3-VL-4B / VLX-2B），支持 `session-recall` 重排与 `ego-browser` 本地闭环加速，断连或内存护栏触发时优雅降级；强制在回答中披露调用场景、耗时与模型明细 |

#### 视频与视觉

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-astryx-patch`](skills/weicoz-astryx-patch/) | 0.1.0 | oil-ui-pro 的 Astryx 补丁：项目用 @astryxdesign/core 时，用 CLI 实时查组件与模板、主题只改 CSS 变量、DESIGN.md 记录 token；新建 React 后台时列为可选组件库 |
| [`weicoz-video-frame-density`](skills/weicoz-video-frame-density/) | 1.0.0 | 修复深色视频「画面太空」：覆盖率诊断、程序化氛围层、第二层信息重构，附帧号/字幕/音效/文档防漂移规则 |
| [`weicoz-video-shotcraft-patch`](skills/weicoz-video-shotcraft-patch/) | 1.6.0 | 做解说片或宣传片的总入口（自行加载 video-shotcraft 与 weicoz-zero-tts）：旁白当时钟、字级对齐与识别回读、按字卡点核对、素材选材（素材库与 AI 生成）与来源登记、字幕与安全区、配音语速校准、多音字检查、只重渲改动镜头、成片音频检查（响度、旁白与背景差、识别比对、agy 盲听）、独立审查循环 |
| [`weicoz-zero-tts`](skills/weicoz-zero-tts/) | 1.6.0 | 远端 GPU 语音合成（主力 Qwen3-TTS，备用 GPT-SoVITS）：音色库与试听页、字级时间与识别回读、逐句漂移分析、远端运维脚本，本机只用标准库客户端 |

#### 交付与表达规范

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-ste`](skills/weicoz-ste/) | 1.0.0 | 交付表达规范：结论先行、状态严谨、证据可查、决策选项化 |

#### 其他

| Skill | 版本 | 说明 |
| --- | --- | --- |
| [`weicoz-laike-chat-data`](skills/weicoz-laike-chat-data/) | 1.0.0 | 经来客AI控制端只读 MCP 查询售后客户群聊天、图片原图、AI 回复建议与知识库；地址与令牌走环境变量 |
| [`weicoz-life-design`](skills/weicoz-life-design/) | 1.0.0 | 用设计思维探索人生方向，生成可试错的人生原型 |

### 已归档（已弃用）

已停止维护并移出 `skills/`，不再加载到各 harness；仅作历史留档。

| Skill | 版本 | 替代方案与说明 |
| --- | --- | --- |
| [`weicoz-remote-dispatch`](archived/weicoz-remote-dispatch/) | 1.8.0 | [已弃用] 经 SSH 派单已停用，统一改用 Orca（`orchestration` / `orca-cli`） |
| [`weicoz-t3-dispatch`](archived/weicoz-t3-dispatch/) | 1.4.0 | [已弃用] T3 Code 已卸载停用，统一改用 Orca（`orchestration` / `orca-cli`） |
| [`weicoz-ui-studio`](archived/weicoz-ui-studio/) | 1.2.1 | [已弃用] 界面设计与评审统一改用 `weicoz-ui-pro`（`oil-ui-pro` 的免登录同步版） |

---

## 已安装外部 Skill 清单（来源与常用度）

除本仓库自研的 `weicoz-*` Skill 外，本机跨各 Agent Harness 共管理并安装了 250+ 个外部/上游开源 Skill。
完整清单包含名称、上游 Git 仓库地址、简明概况及基于真实调用计算的 1–5 星常用度评级，详见 **[INSTALLED_SKILLS.md](./INSTALLED_SKILLS.md)**。

| 常用等级 | 定位与判定标准 | 示例代表 |
| :---: | :--- | :--- |
| **5 星** ⭐⭐⭐⭐⭐ | **核心常驻 / 每日必用**（调用极多或全局 L1 核心工具） | `web-access`, `ego-browser`, `playwright-cli`, `caveman`, `tdd`, `code-review` |
| **4 星** ⭐⭐⭐⭐ | **高频常用 / 关键专项**（频繁调用或 L2 高频工具） | `last30days`, `codebase-design`, `prototype`, `implement`, `weicoz-feishu-task-tracker` |
| **3 星** ⭐⭐⭐ | **中频实用 / 常用桩**（L2 短描述桩，模型按需自动调用） | `aihot`, `answer-me-with-html`, `beautiful-article`, `gpt-image-2`, `huashu-slides` |
| **2 星** ⭐⭐ | **低频备用 / 辅助转换**（偶发专项任务或辅助工具） | `ascii-art`, `baoyu-comic`, `airtable`, `cloudflare`, `resend-cli` |
| **1 星** ⭐ | **按需专项 / 领域收纳**（L3 领域 Hub 收纳，按需检索调用） | 各垂直领域专业库（SEO 纵深审查、竞品深度挖掘、特定社媒采集等） |

> 👉 **查看完整 249 项 Skill 清单与来源链接**：[INSTALLED_SKILLS.md](./INSTALLED_SKILLS.md)

---

## 版本号规范

每个 Skill 的 `SKILL.md` frontmatter 必须带 `version`，格式为语义化版本 `MAJOR.MINOR.PATCH`。

| 位 | 何时递增 | 例子 |
| --- | --- | --- |
| MAJOR | 破坏性变更：删参数、改配置键名、改输出契约 | 配置从环境变量改为 YAML 文件 |
| MINOR | 新增能力且向后兼容：加脚本、加配置项、加流程分支 | 新增「催办」流程 |
| PATCH | 修正与润色：改错别字、修命令示例、补边界说明 | 修正 `@` 语法示例 |

改动 Skill 时必须同步升版本，并在同一次提交里更新本 README 的版本表。校验脚本会检查 `version` 是否存在。

---

## 开源设计原则与配置规范

**本项目为开源代码仓库。所有 Skill 必须遵循“零硬编码、全面解耦”的安全与可移植性原则：**

1. **严禁硬编码敏感信息**：
   - 严禁在脚本、Prompt、测试用例或文档中硬编码任何私有服务器公网 IP、内网 IP（如 `43.x.x.x`、`10.x.x.x`、`192.168.x.x`）、特定端口或个人域名。
   - 严禁硬编码任何真实 API Key、Token 或认证密钥。
   - 严禁硬编码个人绝对路径（如 `/Users/<username>/...`），一律使用 `HOME` 环境变量或 `path.join(homedir(), ...)` 动态解析。
2. **全量支持环境变量与外部配置**：
   - 所有外部服务请求、端点地址（API Base URL）、模型选择、数据输出根目录必须优先读取对应的环境变量。
   - 变量命名保持规范大写前缀，新增变量必须在根目录的 `.env.example` 中补充空模版与用途说明。
3. **默认端点合规与优雅降级**：
   - 若 Skill 提供默认端点，只能指向公共官方 API（如 `https://api.deepseek.com/v1`）或本地回环地址（`http://127.0.0.1:端口`），不得默认连向私有中转服务器。
   - 当必需配置缺失时，工具必须输出清晰易懂的人性化配置指引，不得静默失败或异常崩溃。
4. **双协议兼容支持（chat 与 respond）**：
   - 调用 LLM 模型时，必须同时支持 `chat`（Chat Completions，`/chat/completions`）与 `respond`（Responses API，`/responses`）两种标准协议。
   - 支持通过环境变量显式指定，或根据端点特征路径/宿主网关配置自适应推断，并具备通用的多字段响应解析能力。

---

## 目录约定

```text
skills/<skill-name>/
├── SKILL.md              # 必需：name / version / description + 操作指引
├── README.md             # 可选：维护者备注（口径、坑、实现细节）
├── config.example.yaml   # 可选：私有配置模板（真实配置放 ~/.config/）
├── references/           # 可选：参考资料、格式示例、发现流程
└── scripts/ 或 bin/      # 可选：实现脚本
```

- 每个 Skill 独立存放在 `skills/<skill-name>/`。
- `SKILL.md` frontmatter 的 `name` 必须与目录名完全一致。
- `SKILL.md` 写使用说明（Agent 读它执行）；`README.md` 写维护者备注（人读它改它）。
- 环境变量规范请参考 `.env.example`，本机私有变量推荐保存在本地环境变量配置（如 `~/.zshrc`）。
- 普通输出路径优先使用 `$WEICOZ_OUTPUT_ROOT`，未配置时回退使用当前工作目录。

---

## 校验与质量保证

提交前执行校验脚本：

```bash
./scripts/validate-skills.sh
```

脚本检查五项：

1. `skills/weicoz-*/` 下必须有 `SKILL.md`。
2. frontmatter 的 `name` 必须等于目录名。
3. frontmatter 必须有 `version` 字段，格式为 `X.Y.Z`。
4. 必须被本 README 的清单收录。
5. 不得出现疑似凭据（私钥、`sk-`、`ghp_`、`xox[baprs]-`、`AIza`、`AKIA`）与 `.env`/`.pem`/`.key` 文件。

第 6 项由 `scripts/sync-skills.sh` 承担：各 harness 目录里的 `weicoz-*` 必须指向本仓库，而不是历史备份库。`validate-skills.sh` 会顺带调用它；本机没有 harness 目录时（例如 CI 或新克隆）自动跳过。

**自动护栏**：安装 pre-commit hook，提交时自动跑校验。

```bash
./scripts/install-hooks.sh
```

安装后 `core.hooksPath` 指向 `.githooks/`。hook 提交前跑 `validate-skills.sh --no-links`（仓库内容不通过则阻止提交），再检查软链漂移——漂移属本机状态，只提示不阻止。用 `git commit --no-verify` 可临时跳过。

更多 Agent 协作与开发约束，请参阅 [AGENTS.md](./AGENTS.md)。
