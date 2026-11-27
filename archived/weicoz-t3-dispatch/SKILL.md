---
name: weicoz-t3-dispatch
version: 1.4.0
status: deprecated
disable-model-invocation: true
description: "[已弃用] 已归档停用，本机与跨机多代理派单已统一改用 Orca（orca-cli / orchestration）。原用途：经本机 T3 Code（t3 CLI）把编码任务派给其他 harness。"
---

> [!WARNING]
> **已弃用（2026-11-27 归档）**：T3 Code 已在全机卸载，本 Skill 不再维护或启用。所有本机与跨机器多代理派单请改用 Orca（`orchestration` 与 `orca-cli`；先跑 `orca status --json` 并按 `orca skills get <名>` 读版本匹配指南）。

# T3 Code 任务分发

单票与整份规格的委派流程（确认卡粒度、验收、合入 integration）见 `weicoz-agent-implement` 与 `weicoz-agent-implement-spec`，它们默认用本技能派每张票。

T3 Code 是本机的多 harness 图形客户端。它的 `t3` CLI 可以新开会话、给会话发消息、读会话状态。用它派单的好处：每个任务在 T3 界面里是一个可见会话，用户能旁观和插话。

## 授权

- 每个新任务首次派出前，展示确认卡并等用户明确同意。沉默、含糊或只回“嗯”不算同意。
- 同一任务的续派、打回修复，在 provider、模型和范围都不变时免确认。
- 换 provider 或模型、扩大范围、触及真机/生产/共享环境、同一任务连续两轮验收不通过：重新确认。
- 冒烟会话也会消耗额度，写进确认卡。

确认卡：

```
准备经 T3 派单（等你确认）：
- harness：<provider id>（<显示名>），模型：<模型串>
- 项目与基线：<仓库> @ <短哈希>，分支 <branch>，worktree <路径>
- 本地未提交改动：无／有（说明处理）
- 提示词要点：<一两句>；可写范围：<目录>
- 首次使用该 provider：会先跑一次冒烟会话
回复「确认」后派出。
```

## 前置检查

```bash
t3 --version                     # CLI 存在
scripts/t3-models.sh             # provider 实例 id 与可用模型串
```

- `--provider` 与 `--model` 必须同时传。模型串取 `t3-models.sh` 输出的原文，例如 `'["magpie","auto/deepseek-v4.1-flash"]'`，整串加单引号。
- 报错 `Model X is not advertised by provider Y` 表示模型串不对。
- 某 provider 还没有历史模型串时，请用户先在 T3 界面用它开一个会话，再重跑脚本；模型串取自历史会话原样值。
- T3 服务端必须在运行（桌面 App 开着，或 `t3 serve`）。
- CLI 与服务端版本不一致时，会混入 `WARN ... Database migration history diverges` 警告块。实测两点：t3 的日志写 **stdout**，不写 stderr；该警告由内部 `logWarning` 打印，**不改变命令退出码**——`thread list` 退出 1 时伴随的是真实错误（如 `SecretStoreSecureError`），不是警告本身。
- 手工敲命令统一加全局参数 `--log-level none`。本目录脚本经 `scripts/t3-lib.sh` 的 `t3_call` 调用 t3：成功时过滤该警告块，失败时把原始输出原样打到 stderr（不用 `2>/dev/null` 吞掉真错误），退出码原样返回。`scripts/t3-json.py` 再按 JSON 行兜底。

## 分支守卫

派单脚本自动把守卫写进提示词，不依赖派单者记得写。

1. **派单时自动加开头**：`t3-start.sh` 用 `git -C <worktree> branch --show-current` 取分支，把固定开头拼在任务文件前面，合并写入临时文件再派，**不改原任务文件**。开头三条：
   - 开工先 `git branch --show-current`，必须等于该 worktree 当前分支，不等就停下报告；
   - 所有提交只落在该分支；
   - `git add` 只加具体文件，不用 `-A`。
   worktree 处于 detached HEAD 时取不到分支名，脚本拒派（退出 3）。`--dry-run` 只打印拼接后的完整提示词，不登记项目、不起会话；核对提示词用它。
2. **收尾审计**：`scripts/t3-audit.sh <worktree> [--branch <目标分支>]` 列出近 24 小时内、所有本地分支上署名含 “via DSH” 的提交，凡不在目标分支上的都报警，给出提交号、摘要与所在分支。
   - 目标分支默认取 worktree 当前分支；`--hours` 改窗口，`--author` 改署名匹配串。
   - 署名匹配查提交正文（含 `Co-Authored-By: … via DSH` 尾注）、作者与提交者。DSH 的落款在正文尾注里，`%an` 通常是普通姓名，只查作者会漏。
   - 默认只在“没落在目标分支”时报警；`--strict` 连“落在目标分支但同时出现在别的分支”一起报。
   - 退出码 0 无异常、1 有异常、3 参数错误；只读，不改仓库。验收通过、合并前后各跑一次。

## 派单流程

1. **建 worktree**：用 worktrunk，不用 T3 的 `--worktree`。
   ```bash
   wt switch --create <branch> --no-cd      # 生成 <仓库>/.worktrees/<branch 中 / 换成 ->
   ```
2. **冒烟**（该 provider 本机首次使用时）：
   ```bash
   t3 --log-level none thread start --provider <id> --model '<模型串>' --title "冒烟测试" --wait --json <worktree> "只回复 OK"
   ```
   结果 `"status":"completed","reply":"OK"` 即通。
3. **派单**：一条命令登记项目、起会话、设推理等级。
   ```bash
   export T3_PROVIDER=<provider 实例 id>
   export T3_MODEL='<模型串>'
   scripts/t3-start.sh <worktree> "<任务名>" task.md      # stdout 倒数第二行是 threadId，末行是下一步命令
   ```
   - 脚本顺序：取当前分支拼分支守卫（见「分支守卫」）→ 项目未登记时 `t3 project add`（名称默认取 worktree 目录名，`--project-title` 可改），已登记则翻完所有分页按根路径找项目 id → `t3-resolve.py` 按模型查推理选项 → `thread start --option <选项id>=<值> --json`（首轮就按该等级跑）→ 解析 threadId。
   - DSH 默认值（2026-11 实测；provider 实例名以 `scripts/t3-models.sh` 为准）：`T3_PROVIDER=acpRegistry_dsh`，`T3_MODEL='["magpie","auto/deepseek-v4.1-flash"]'`。
   - 用户偏好：DSH 派单一律 `max`（`T3_EFFORT` 或 `--effort` 可改）。推理选项的 id 与取值随 provider 不同：DSH、Codex 是 `reasoning_effort`（`high`、`max`），Antigravity 是 `thought_level`（`low`、`medium`、`high`、`xhigh`）。脚本按模型从 MCP `orchestrator_capabilities` 查；写 `max` 而模型没有 `max` 时取最高一档（Antigravity 即 `xhigh`），等级不支持时在起会话前报错并列出可选值。不设时多数模型默认 `high`，`magpie` 路由组默认为空。
   - 多个 `t3-start.sh` 可以并行跑（如同一任务同时派 DSH 与 AGY）。签令牌、查项目的一段由 `t3-lib.sh` 的目录锁串行化，令牌用完即吊销。
   - 中途改等级，或旧版 t3（`thread start` 没有 `--option`）：`scripts/t3-effort.sh <threadId> <provider id> '<模型串>' <等级>`，设置后读回校验；内部签 5 分钟 full-access 令牌、校验后即吊销。旧版起的会话首轮按默认等级跑，要首轮就用高等级时先发一句「只回复 OK」起会话，设好再发正式任务。
   - 手工起会话：`t3 --log-level none thread start --provider <id> --model '<模型串>' --option reasoning_effort=max --title "<任务名>" --json <项目 id> - < task.md`（选项 id 按上一条换）。
   - 提示词必须写明：已在独立 worktree、可写范围、完成判据、提交但不合并不推送、交付说明格式。
   - 脚本成功后 stdout 给出可直接照抄的 `t3-wait.sh` 命令，接着按第 4 步挂监测。
4. **巡检（固定流程）**：起会话后**立刻**把等待挂到宿主后台作业（例如 Bash 工具的 `run_in_background`），完成后再读正文并验收。监测是派单的一部分，任务发出后马上挂上。
   ```bash
   scripts/t3-wait.sh <threadId> [超时秒，默认 5400] [--project <路径>]   # 0 完成；1 失败或等待输入；2 超时；3 参数错误（输出首词 DONE、TIMEOUT、ERROR）
   scripts/t3-last.sh <threadId> [--project <路径>]                      # 只打印最后一条 assistant 正文
   ```
   - 顺序固定：`t3-start.sh` → 立刻后台挂 `t3-wait.sh` → 唤醒后 `t3-last.sh` 读正文 → 验收（第 5 步）。`t3-start.sh` 末行就是这条命令，路径含空格时已加好引号，可整行照抄。
   - `t3-wait.sh` 放后台运行；向用户报告时写“已派并已挂监测，完成后我验收”。
   - 退出 1（等待输入或失败）、退出 2（超时）都要回报用户，不静默重试。
   - 完成判据是 `t3 thread list --project` 里该线程状态不再是 `running`；不传 `--project` 时按线程所属项目查询。
   - `t3-last.sh` 去掉 t3 告警日志与 JSON 残行，只输出正文；传 `--project` 时还能把 `mcp:84354ccf` 这类前缀还原成完整 id。
   - 用户问进度时：`t3 --log-level none thread show --messages 3 <threadId>`；等待交给后台作业。
5. **验收**：在 worktree 里自己跑完成判据中的命令（测试、类型检查、构建、截图），查看 `git log`、`git diff --stat <基线>..`。代理自述不算通过。
6. **打回**：
   ```bash
   scripts/t3-ask.sh <threadId> fix.md       # send → wait → last 一步完成
   # 或只发不等下一轮：t3 --log-level none thread send <threadId> - < fix.md
   ```
   - `t3 thread send` 返回 `Sent.`（线程空闲，立刻开跑）或 `Queued.`（线程忙，排到下一轮），两者都算发出成功，不重发。
   - 只发消息时，发出后再挂 `scripts/t3-wait.sh` 等下一轮。
7. **合并与清理**：验收通过后由发起方合并。删 worktree 前先确认没有绑定它的存活线程：
   ```bash
   t3 --log-level none thread list --project <worktree 路径> --json    # 仍有 running 或未归档线程时保留该目录
   ```
   - 线程还在跑、或要留着续派时，worktree 不删；先归档或结束会话再删目录。删前确认其中未提交的产物（截图、日志）已导出。
   - 长期线程（上线、运营、巡检）用固定 worktree，不随某次合并删除，后续只给它发消息。
   - 不再续派时：
     ```bash
     wt remove <branch>
     t3 project remove <worktree 路径或项目 id>
     ```
     `t3 project remove` 只能删空项目。项目下还有会话时报 `ProjectLiveServerDeclaredResponseError ... invalid_command`（实测：空项目删除成功，含会话的项目失败，本机与 m4 同样）。有会话时的做法：
     - 在 T3 界面里删除或归档会话后再删项目（未验证）；
     - 或用 MCP `t3_project_delete`，传 `force:true`；该工具要求 full-access 客户端，`auto-accept-edits` 令牌会被拒（`capability_denied`）。未获用户同意前不要为此升级到 full-access。
     - 会话的运行模式比 MCP 令牌宽时，`t3_thread_organize archive` 被拒（`runtime_mode_escalation_denied`）。CLI 派出的会话默认 full-access。
     不确定时保留项目，并告知用户。

## 发消息：立即引导还是排队

`t3` CLI 没有引导参数，线程忙时 `t3 thread send` 只排队。需要立即生效时用 `scripts/t3-send.sh <threadId> <消息|->`，它走 MCP 的 `t3_thread_send`：先读线程状态，空闲则起新一轮，运行中则显式 `steer`，当轮改向。

| 情况 | 命令 | 效果 |
| --- | --- | --- |
| 决策变了、补条件、发现安排不合理要纠偏 | `t3-send.sh <id> "<消息>"`（默认） | 空闲即开跑；运行中引导当前轮 |
| 任务方向错了，要截停重来 | `t3-send.sh <id> "<新指令>" --restart` | 中断当前轮，以新指令重开 |
| 只截停，不给新任务 | `t3-send.sh <id> "<原因>" --interrupt` | 中断当前轮 |
| 补充材料、非紧急后续 | `t3-send.sh <id> "<消息>" --queue` | 排到下一轮，不打断 |

- 默认立即：方向变化与纠偏的价值在当轮，排到下一轮时已经做偏了。只有确认不影响当前轮时才用 `--queue`。
- 线程工作中判断是否该截停：读 `t3-last.sh` 看它在做什么，与用户新决策冲突就 `--restart` 或 `--interrupt`，不等它做完。
- 发送后用 `t3-wait.sh` 继续监测；`t3-send.sh` 输出 `SENT <模式>` 即送达。
- 脚本内部签 5 分钟 full-access 令牌（发送权限不能低于线程的权限），用完吊销。

## 派单模板默认值

派单前问不清的归档位置与体积处理，按下面默认值写进提示词，不为此单独打断用户。

| 项 | 默认 |
| --- | --- |
| 产物位置 | 项目内，如 `docs/…`；项目已有归档约定时用它的 |
| 构建产物、缓存 | 已被 `.gitignore` 覆盖的不提交；未覆盖的写明“不提交” |
| 大文件与二进制（截图、视频、模型、安装包） | 写明“不提交”；需要留证的放仓库外，或换成小体积替代 |
| 敏感内容（凭据、密钥、私有地址、真机截图里的账号） | 放仓库外，仓库内只留占位与环境变量名 |

- 提示词必须逐项写明哪些路径“不提交”，否则代理会把大文件一起 `git add`。
- “仓库外”只写位置约定（如 `~/.config/weicoz-secrets/<game>/`），不写真实路径、密钥或 AppID。

## 派单做法（经验）

- 按路径引用项目时，T3 会解析到同仓库里已登记的别的 worktree，线程因此落在错误目录。`t3-start.sh` 先登记该 worktree 并取项目 id，之后起会话、`t3-wait.sh`、`t3-last.sh`、`t3-reuse.sh` 的 `--project` 都传这个 id（起会话后的提示行已带）。任务开头仍核对分支（脚本自动加守卫），收尾用审计脚本查提交落点；提交落错分支时，读出有效内容手工并入（`cherry-pick` 到较新的文件会冲突）。
- DSH 会话的写根只有它的工作目录，写不了家目录（`~/.zsh_secrets`、`~/.config`）和别的 worktree。需要改家目录凭据或跨 worktree 的步骤，由主会话做，或让用户开 full-access 会话；派单时写明。
- 同一 worktree 里每个文件只有一个写入线程：按目录划分写权限，`git add` 只加具体文件；补充需求等线程空闲再发，或并到同一线程。
- 需要用户的步骤（扫码、登录等，清单见 `weicoz-cocos-run` “需要用户或真机的步骤”）：线程把页面停在可操作处并写清要做什么，用户回话后再续派。
- `t3_project_list` 分页返回，每页 20 个，`nextCursor` 是下一页游标。只看第一页会把已登记的项目判成「查不到」；查项目一律用 `scripts/t3-resolve.py project <根路径>`。
- 各脚本吊销令牌时会清掉所有 `t3-dispatch` 令牌。自己在脚本外签了令牌（`t3-mcp.py login`）又并行跑脚本，令牌会被吊销；要么放进 `t3_lock` … `t3_revoke_tokens` 之间，要么等脚本跑完再签。
- zsh 下 `for p in "a b"` 配 `set -- $p` 不拆词。监测循环用显式变量或数组，并检查 `t3-wait.sh` 退出码：3 是参数错误，不是完成。
- `Database migration history diverges` 警告走 stdout，先过滤再解析；退出码为 1 时按真实错误处理。

## 选会话：续用还是新开

派单前先跑 `scripts/t3-reuse.sh --project <路径> --keyword <任务关键词> [--model '<模型串>']`：它列出项目内线程，按状态、空闲时间、条目数、模型、标题逐项判定，末行给出 `续用 <threadId>` 或 `新开`（阈值由 `T3_CACHE_MIN` 默认 60、`T3_MAX_ITEMS` 默认 150 调整）。结论与下表不一致时，以对任务的判断为准。

| 情况 | 选择 | 原因 |
| --- | --- | --- |
| 同一对象的下一步（同一网页登录态、同一批文件、验收后打回修复、等用户扫码后继续） | 续用该线程：`t3 thread send` | 线程已持有页面、文件和决策上下文；缓存未过期时续用最省 |
| 线程空闲或在等输入，上次活动在缓存有效期内 | 续用 | 命中缓存，省重读 |
| 换 worktree、分支或写入范围 | 新开 | 线程工作目录与沙箱写根固定，换不了 |
| 新任务与旧线程无共同对象 | 新开 | 旧上下文只增加噪声与费用 |
| 旧线程上下文已很长，或已验收收尾 | 新开 | 长上下文放大每轮成本，已收尾的线程留作记录 |
| 需要换模型 | 新开 | 线程内换不了模型；只改推理等级可用 `t3-effort.sh`，下一轮生效 |
| 要与旧线程并行 | 新开 | 一个线程同一时刻只处理一轮 |

- 缓存有效期以供应商为准，DSH 路由的时效未确认；拿不准时看线程上次活动时间，近一小时内按有效估算。
- 续用忙线程时用 `t3-send.sh`（见“发消息：立即引导还是排队”）：先读 `t3-last.sh` 看它停在哪，方向冲突就引导或截停，无冲突再排队。
- 续用后同样重挂 `t3-wait.sh`。

## 常用命令

| 目的 | 命令 |
| --- | --- |
| 起会话（含登记项目、effort、下一步提示） | `scripts/t3-start.sh <worktree> <标题> <任务文件>` |
| 等一轮结束 | `scripts/t3-wait.sh <threadId> [超时秒]` |
| 取最后一条回复正文 | `scripts/t3-last.sh <threadId>` |
| 发消息并等回复 | `scripts/t3-ask.sh <threadId> <消息文件>` |
| 只看将派出的完整提示词（不派） | `scripts/t3-start.sh <worktree> <标题> <任务文件> --dry-run` |
| 审计提交是否落错分支 | `scripts/t3-audit.sh <worktree> [--branch <目标分支>]` |
| 列出项目下会话 | `t3 --log-level none thread list --project <路径> --json` |
| 看状态与最新回复 | `t3 --log-level none thread show --messages N <threadId>` |
| 同步等待一轮结束（无超时） | `t3 --log-level none thread send --wait <threadId> <消息>`（退出码 1 失败，2 等待用户回答） |
| 网页查看 | `t3 thread show --json` 返回的 `thread.link` |

## 失败处理

- 状态为等待输入（`t3-wait.sh` 退出 1，回复里有提问）：把问题转给用户，不替用户回答业务决策。
- 同一任务连续两轮验收不通过：停下，向用户报告并建议换模型或换 harness，等确认。
- `t3` 命令报连接错误：先确认 T3 服务端在运行，再重试一次；仍失败就报告，不改派到其他工具。

## 跨机器派单（本机 T3 派到另一台机器）

用本机 T3 把会话派到远端机器（例：m4）。`thread start` 不能指定远端；要经 MCP 的 `t3_thread_launch` 带 `environmentId`。2026-11 实测通过（T3 `0.1.10-nightly.20261112.4580`，远端 macOS，codex provider）。

### 一次性准备

1. **远端装同版本 T3**：`curl -fsSL https://t3.codes/install.sh | T3CODE_VERSION=<本机 t3 --version 的版本> sh`。脚本只写 `~/.t3` 与 `~/.local/bin`。远端到 GitHub 很慢时，把本机 `~/.t3/runtime/versions/<版本>/` 打包拷过去，再 `ln -s .../t3 ~/.local/bin/t3`（同为 macOS arm64 才可）。
2. **远端只开 LAN**：`t3 up --lan --no-connect --yes`。不要裸用 `--yes`（新机器默认开 T3 Connect）。同时装一个后台服务。
3. **远端开关联环境**：在远端 `~/.t3/userdata/settings.json` 加 `"linkedEnvironmentsEnabled": true`（等同界面 Settings → Labs），本机同样要开。否则报 `Linked environments is off`。
4. **远端登记项目**：`ssh <远端> 't3 project add --title <名> <目录>'`（目录须是 git 仓库）。
5. **远端冒烟**：`ssh <远端> "t3 thread start --provider codex --model <模型> --wait --json <目录> '只回复 OK'"`。provider 与模型取远端已装 harness 的实际值（codex 的模型见远端 `~/.codex/models_cache.json`）。
6. **配对并 link**：`t3 environment link` 拒绝明文 http 的非本机地址（`is plain http`）。无 https 或 Tailscale 时，开 SSH 隧道，再 link 回环地址：
   ```bash
   ssh -f -N -o ExitOnForwardFailure=yes -L 127.0.0.1:13773:127.0.0.1:3773 <远端>
   CODE=$(ssh <远端> "t3 pair --label dispatch-link --ttl 10m" | sed -n 's/^Token: //p')
   t3 environment link http://127.0.0.1:13773 --pairing-code "$CODE" --access auto-accept-edits
   t3 environment list        # 应显示 reachable
   ```
   `--access` 取够用的最低档。link 有效期 30 天；隧道断开后状态变为不可达，需重开隧道。

### 派单

```bash
export T3_MCP_TOKEN=$(scripts/t3-mcp.py login)      # 默认 auto-accept-edits；T3_MCP_ACCESS 可改
scripts/t3-mcp.py call t3_environment_links         # 取远端 environmentId
scripts/t3-mcp.py call t3_project_list '{"environmentId":"<id>"}'
scripts/t3-mcp.py call t3_thread_launch '{"environmentId":"<id>","projectId":"<远端项目id>","title":"<任务>","modelSelection":{"instanceId":"codex","model":"<模型>"},"runtimeMode":"auto-accept-edits","message":"<提示词>"}'
scripts/t3-mcp.py call t3_thread_wait '{"environmentId":"<id>","threadId":"<threadId>"}'   # 阻塞到本轮结束
scripts/t3-mcp.py call t3_thread_read '{"environmentId":"<id>","threadId":"<threadId>"}'
```

- `login` 做的事：签 5 分钟管理会话 → 换绑定权限的一次性配对码 → OAuth（PKCE）换 MCP 令牌，管理会话随即吊销。`t3 auth session issue` 签的普通 bearer 令牌不能调 `/mcp`（401 `invalid_mcp_credential`），必须走这条路。
- 令牌有效期 30 天，只放进程环境变量，不写文件、不进输出。收工后吊销：`t3 auth session list` 找 `client: t3-dispatch`，`t3 auth session revoke <id>`。
- 会话的运行模式不能高于令牌的权限。远端项目要事先在远端登记；本机路径与远端路径不同，worktree 由远端自己管理（未验证 `workspaceStrategy:worktree` 在远端的行为）。
- 备选：`ssh <远端> 't3 thread start ...'` 直接在远端开会话，实测可行；本机 T3 界面看不到该会话的派发关系。

### 安全与清理

- 开 LAN 后，同网段任何人拿到配对码就能接入；配对码只是唯一门槛，TTL 用 10 分钟内，用后即失效，不回显、不写文件。
- 令牌与 link 的 `--access` 用最小够用档，不用 full-access。
- 收工清理：`t3 environment unlink <id>`；本机 `t3 auth session revoke` 吊销 MCP 令牌；关隧道；远端不再需要时 `t3 up --no-lan`。远端项目的清理见“派单流程”第 8 步。
