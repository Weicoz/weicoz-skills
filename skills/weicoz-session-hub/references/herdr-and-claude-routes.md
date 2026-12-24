# 路线二（Herdr pane）与路线三（Claude Code 会话消息）操作细则

当默认路线一（Orca）不可用、目标机未接入 Orca、用户点名 Herdr 或需走 Claude Code 会话消息（含云端/Remote Control 会话）时，按需完整读取本文档。

## 1. 路线二（备选）：Herdr pane

先确认 `test "${HERDR_ENV:-}" = 1`（Windows PowerShell：`$env:HERDR_ENV -eq "1"`），再读 `herdr --skill` 和 `herdr agent`、`herdr pane` 帮助。命令语法以已安装版本为准。不得为探查语法省略参数运行会修改布局的命令，也不得运行裸 `herdr`。

### 1.1 开 pane
1. **复用优先**：用 `herdr agent list`、`herdr pane list --workspace "$HERDR_WORKSPACE_ID"` 查现有 pane，同一任务优先复用。
2. **看布局**：`herdr pane layout --pane "$HERDR_PANE_ID"`。宽 pane 向右分，窄或高的 pane 向下分；多条工作线交替方向，避免切出过窄的列或过矮的行。
3. **切分**：`herdr pane split --current --direction right --cwd "$PWD" --no-focus`，从返回的 `.result.pane.pane_id` 取 ID，不要猜。

### 1.2 登记：状态存在 Herdr 的 pane 标签里
工作线状态不放上下文也不另建账本，写成持久化的 pane 标签：
- **格式**：`hub|<总控 pane ID>|<工作线>|<状态>|<ListAgents 名，可省>`。状态只用：`已派单`、`待验收`、`已验收`、`已打回`、`受阻`。标签支持中文和长文本，但字段内禁用 `|`。
- **何时写**：`agent start` 或 `pane run` 成功后立即 `herdr pane rename <pane_id> "<标签>"`；派单、收到汇报、验收、打回时更新状态字段。
- **恢复**：换会话或压缩后，先 `herdr pane list`（不带 `--workspace`），筛出 `hub|<总控 pane ID>|` 前缀，或用本技能 `scripts/hub-ls [前缀]`（Windows：`python scripts\hub-ls`）列出 pane ID、代理状态、工作线、登记状态和会话名。总控换 pane 时，筛 `hub|` 前缀经用户确认后接管，并更新标签里的总控 ID。
- **范围**：完成判据与派单原文放派单说明文件，不塞标签；路线一 Orca 任务由 Orca Run/Dispatch 登记，云端会话写进分支或 PR，不用 Herdr 标签。
- **Herdr 重启后**：标签、布局和 pane ID 会恢复，但 pane 内进程全停。恢复时须用 `hub-ls` 或 `herdr pane process-info --pane <pane_id>` 核对“已派单/待验收”线的进程是否存活；不在的改为“受阻”，在原 pane 用代理自带续跑命令（如 Codex resume、Claude Code `--resume`）接回。

### 1.3 已识别代理（`herdr agent` 类型清单，如 claude、codex、kimi）
1. **起代理**：`herdr agent start <名字> --kind <类型> --pane <pane_id>`，名字匹配 `[a-z][a-z0-9_-]{0,31}`。返回 `agent_not_ready` 时用 `herdr agent read <名字>` 交用户处理提示，再 `herdr agent wait <名字> --until idle`。
2. **派单**：`herdr agent prompt <名字> "<派单说明>" --wait --timeout <毫秒>`。
   - `agent_blocked`：消息未发出，读界面交用户处理后再派单。
   - `--wait` 正常返回且状态 `blocked`：消息已发出、代理中途等审批，读界面交用户决定，不得重发、不得代点同意。
   - `timeout` 或 `agent_prompt_stalled`：不能证明未送达，不得重发；先 `herdr agent get` 与 `read` 确认状态，再 `herdr agent wait` 继续等（长编码任务超时属常态）。
3. **读结果**：`herdr agent read <名字> --source recent-unwrapped --lines 200`。状态 `idle` 或 `done` 表示可接输入，`unknown` 不能证明完成。

### 1.4 不能用 `agent start` 启动的代理与普通命令（如 DSH、测试、服务）
`--kind` 清单外的代理启动后若在 `herdr agent list` 中被识别（如 DSH 显示为 `dsh-tui`），先 `herdr agent rename <pane_id> <名字>` 再按代理命令派单（首次先发短指令验证）。不被识别的按普通命令处理：
1. **启动**：`herdr pane run <pane_id> "<启动命令>"`。
2. **派单**：`herdr pane run <pane_id> "<派单说明>"`（长文本或含换行先写文件再让代理读）。
3. **等待与读取**：`herdr pane wait-output <pane_id> --match "[汇报]" --timeout <毫秒>`，`herdr pane read <pane_id> --source recent-unwrapped`，靠汇报标记和回读产物验收。

### 1.5 混用：Herdr 启停监看 + SendMessage 回报（双端 Claude Code 推荐）
1. 按上文开 pane、`herdr agent start <名字> --kind claude --pane <pane_id>`。
2. 调 `ListAgents` 认出刚启动的新会话（Herdr 名与 `ListAgents` 名不同），让子会话首条回报带 `$HERDR_PANE_ID` 核对映射。
3. 派单走 `SendMessage`（可加 `notify_when_idle: true`），监看走 `herdr agent get`（`blocked` 时读界面交用户）。
4. 权限模式不同导致消息被扣审批时，改用 `herdr agent prompt` 派单。

### 1.6 Windows、接管与跨机通用规则
- **Windows**：PowerShell 中用 `$env:HERDR_PANE_ID`、`$env:HERDR_WORKSPACE_ID`，`--cwd "$PWD"` 可用，脚本用 `python scripts\<脚本名>`。
- **用户接管**：再派单前先读一遍最新输出，避免与用户直接输入冲突。
- **显式指定目标**：必须显式传 pane ID、代理名或 `--current`，避免落到用户焦点 pane。
- **跨机器**：须用户要求或授权；优先走路线一 Orca（按 `orchestration` 的 `references/placement-and-remote.md` 选机并用 `--on <server>`）；未接入 Orca 再用 `herdr --machine <标签>`，先查远端负载，发现与后续每条命令带同一前缀、远端 pane ID 重新查，不得与 `--session`、`--remote` 同用。

## 2. 路线三：Claude Code 会话消息
1. **开子会话**：请用户在其他终端、桌面端或云端开 Claude Code 会话，或开后台任务。
2. **列出**：调 `ListAgents`，地址原样填打印名，仅重名或报错时附 `[ref]`。
3. **派单**：`SendMessage({to: "<名字>", message: "<派单说明>"})`。第一行预览必须写清意图；`@文件路径` 不会附带正文，要发原文或让对方自读路径。
4. **等完成**：本机会话可加 `notify_when_idle: true`（仅主会话可订阅，可能过期）；“空闲”也可能是等用户回答，必须回读结果；不得循环调 `ListAgents` 或反复催问。
5. **收汇报**：子会话回复时把派单消息的 `from` 原样填进 `to`，不猜总控名。
6. **云端会话**：能收不能回发，不得要求回复；派单时让它写进仓库分支/PR，或请用户从网页/桌面端贴回结果。
7. **送达不等于执行**：权限模式不同会先交对方用户审批，可能过期或拒收；本机有 `[Cross-session delivery notice]`，Remote Control/云端/桌面端不回报，沉默不等于同意。
8. **不转嫁权限**：总控被拒或会被拦的操作不得派给子会话代做，交回用户决定。
9. **补充指令**：继续用 `SendMessage`；用户直接在子会话改方向的，以用户为准并更新分工表。

## 3. 常见坑
- 让云端会话“做完回复我”：无法回发，总控白等。
- 两个会话写同一文件或同一分支：后写覆盖先写；必须先定唯一写入者。
- Herdr 派单超时后重发：同一单被执行两次。
- 用 `--kind dsh` 等非清单类型起代理：直接报错，改为普通命令启动。
- 混用时拿 Herdr 名去 `SendMessage`：两端名字不同，必须用 `ListAgents` 名。
- 把总控被拒命令派给宽权限子会话：绕过用户权限决定，禁止。
- 开了 pane 忘打标签：压缩后成孤儿 pane。
