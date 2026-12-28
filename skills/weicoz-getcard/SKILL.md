---
name: weicoz-getcard
version: 1.0.0
description: GetSeed（得到录音卡）BLE 只读采集、本地 SQLite 归档、全链路离线 whisper-cli 转写、全文检索与 watch 守护轮询的脱敏薄壳入口。通过 WEARABLE_VOICE_LOGGER_DIR 定位 tools/getseed/getcard 执行，默认 100% 只读且音频不出本机。用于扫描/拉取得到录音卡录音、本地离线转写音频、检索历史转写记录或启动后台同步守护。
---

# weicoz-getcard

GetSeed（得到录音卡）BLE 只读采集、本地统一 SQLite 归档与全链路离线 `whisper-cli` 转写薄壳 Skill。核心实现维护于独立工程仓 `wearable-voice-logger` 的 `tools/getseed/getcard`，本 Skill 仅保留安全约束、精确命令契约与薄转发脚本 `scripts/getcard.sh`。

## 1. 前置条件与发现机制

- **可执行入口定位**：优先运行 `scripts/getcard.sh <子命令> [参数...]`，其按以下顺序定位并 `exec` 透传全部参数与退出码：
  1. `$WEARABLE_VOICE_LOGGER_DIR/tools/getseed/getcard`（已显式设置时严格校验，不存在直接报错返回 `127`）；
  2. `$HOME/File/git/wearable-voice-logger/tools/getseed/getcard`（默认回退路径）。
  未找到时输出清晰配置指引：
  ```bash
  export WEARABLE_VOICE_LOGGER_DIR="/path/to/wearable-voice-logger"
  ```
- **本地离线转写依赖**：需要本机已安装 `whisper-cli` 与模型文件 `~/.cache/whisper/ggml-large-v3-turbo-q5_0.bin`。模型缺失时 fail-closed 报错并引导执行 `download-model`（国内网络可加 `--mirror`）。
- **隐私与零上传声明**：采集、归档与 `whisper-cli` 转写均在本机离线完成，**音频不出本机、零云端上传**（除非用户显式传入 `--ingest-url` 推送至自建归档接口）。
- **常用环境变量**（见仓库根目录 `.env.example`）：
  - `WEARABLE_VOICE_LOGGER_DIR`：可选，指向 `wearable-voice-logger` 仓库根目录。
  - `VOICE_ARCHIVE_DIR`：可选，覆盖默认归档目录（默认 `~/VoiceArchive`）。

## 2. 核心子命令与精确参数

以下 8 个已实测核心子命令均可通过 `scripts/getcard.sh <subcommand> ...` 调用（若已将 `getcard` 加入 `PATH` 亦可直调）：

| 子命令 | 用途与精确参数 |
| :--- | :--- |
| `scan` | 扫描附近 `Get-*` 卡片：`getcard scan [--timeout <sec>] [--addr <addr>] [--json]` |
| `info` | 只读查询设备时间、MTU、剩余空间与待取文件数：`getcard info [--addr <addr>] [--json]` |
| `list` | 只读列出卡片上待下载录音：`getcard list [--addr <addr>] [--json]` |
| `sync` | 只读增量同步录音、归档并默认离线转写：`getcard sync [--out <dir>] [--addr <addr>] [--no-transcribe] [--model <path>] [--lang zh] [--ingest-url <url>] [--json]` |
| `transcribe` | 对已有本地音频文件/目录执行离线归档与转写（无需蓝牙）：`getcard transcribe <path> [--out <dir>] [--model <path>] [--lang zh] [--source manual] [--force] [--json]` |
| `search` | 在本地 SQLite 归档库中检索转写内容：`getcard search <keyword> [--out <dir>] [--source <src>] [--limit 20] [--json]` |
| `watch` | 后台只读轮询同步（带单实例锁与异常退避）：`getcard watch [--interval 30] [--max-backoff 300] [--out <dir>] [--addr <addr>] [--no-transcribe] [--model <path>] [--lang zh] [--ingest-url <url>] [--json]` |
| `download-model` | 显式下载并校验本地 `ggml-large-v3-turbo-q5_0.bin` 模型：`getcard download-model [--model <path>] [--mirror] [--json]` |

### 常用示例

```bash
GETCARD="skills/weicoz-getcard/scripts/getcard.sh"

# 1. 扫描卡片与查看状态（只读）
"$GETCARD" scan --json
"$GETCARD" info --json
"$GETCARD" list --json

# 2. 只读同步并本地离线转写（默认中文）
"$GETCARD" sync --lang zh --json

# 3. 检索本地转写归档
"$GETCARD" search "关键词" --limit 20 --json

# 4. 后台守护轮询（单实例锁 + 异常退避）
"$GETCARD" watch --interval 30 --max-backoff 300

# 5. 下载/校验离线模型（国内网络加 --mirror）
"$GETCARD" download-model --mirror
```

## 3. 强制安全与隐私规则

1. **默认 100% 只读，严禁主动删除**：默认所有同步与巡检均为只读拉取，**严禁**主动执行 `delete` 或清理卡片文件。仅当用户在当前对话**明确点名删除指定录音文件名**时，方可调用：
   ```bash
   getcard delete <filename> --dangerous-delete --yes [--addr <addr>] [--json]
   ```
2. **固件升级风险提醒**：在首次同步或交付结果时提醒用户——**不要在官方 App 中随意升级卡片固件**，以防厂商后续封堵明文 BLE 通道。
3. **脱敏红线**：不得在 Skill、日志摘要或提交物中硬编码或外泄具体设备名/MAC/UUID、宿主机真实用户名绝对路径、私有内网 IP 或个人录音隐私内容。

## 4. 故障速查

- **扫不到卡片**：先关闭手机蓝牙释放 BLE 连接占用；按一下卡片实体按键或插拔充电线唤醒后重试 `scan`。
- **卡片录音列表为空**：官方 App 连上卡片后会自动清空已同步文件；请确认是否已被手机端官方 App 同步清理。
- **转写报模型缺失**：运行 `scripts/getcard.sh download-model --mirror` 下载并校验 `ggml-large-v3-turbo-q5_0.bin`，或通过 `--model <path>` 指定已有 GGML 模型。
