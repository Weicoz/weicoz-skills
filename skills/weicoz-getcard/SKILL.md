---
name: weicoz-getcard
version: 2.0.0
description: GetSeed（得到录音卡）BLE 只读采集、本地 SQLite 归档、全链路离线转写（Silero VAD + SenseVoice/Whisper）、本地 3D-Speaker CAM++ 熟人声纹库、全文检索、watch 守护与每日 5 板块复盘（Gemini Helium/Neon 自动分级路由）的脱敏薄壳入口。通过 WEARABLE_VOICE_LOGGER_DIR 定位 tools/getseed/getcard 执行，默认 100% 只读且本地离线。
---

# weicoz-getcard

GetSeed（得到录音卡）BLE 只读采集、本地统一 SQLite 归档与全链路离线转写/声纹/每日复盘薄壳 Skill。核心实现维护于独立工程仓 `wearable-voice-logger` 的 `tools/getseed/getcard`，本 Skill 仅保留安全约束、精确命令契约、每日复盘工作流与薄转发脚本 `scripts/getcard.sh`。

## 1. 前置条件与发现机制

- **可执行入口定位**：优先运行 `scripts/getcard.sh <子命令> [参数...]`，其按以下顺序定位并 `exec` 透传全部参数与退出码：
  1. `$WEARABLE_VOICE_LOGGER_DIR/tools/getseed/getcard`（已显式设置时严格校验，不存在直接报错返回 `127`）；
  2. `$HOME/File/git/wearable-voice-logger/tools/getseed/getcard`（默认回退路径）。
  未找到时输出清晰配置指引：
  ```bash
  export WEARABLE_VOICE_LOGGER_DIR="/path/to/wearable-voice-logger"
  ```
- **本地离线引擎与模型依赖**：默认 `sync` / `transcribe` / `voiceprint` 全部在本机离线执行：
  - 先经 **Silero VAD** 过滤静音与非语音片段（反幻觉门控）；
  - 优先用本地 **SenseVoice**（覆盖普通话/粤语/情绪与声学事件）或回退 `whisper-cli`（`~/.cache/whisper/ggml-large-v3-turbo-q5_0.bin`），输出**精确墙钟时间轴**；
  - 用本地 **3D-Speaker CAM++** 标定熟人声纹角色（`owner` / `family` / `client` / `colleague` / `other`）。
  - 模型缺失时 fail-closed 报错并引导执行 `download-model`（国内网络可加 `--mirror`）。
- **隐私与零上传声明**：采集、归档、转写与声纹识别均在本机离线完成，`daily-digest` 默认 `--backend bundle` 零外发（除非用户显式传入 `--ingest-url` 推送至自建归档接口或显式切换在线后端）。
- **常用环境变量**（见仓库根目录 `.env.example`）：
  - `WEARABLE_VOICE_LOGGER_DIR`：可选，指向 `wearable-voice-logger` 仓库根目录。
  - `VOICE_ARCHIVE_DIR`：可选，覆盖默认归档目录（默认 `~/VoiceArchive`）。

## 2. 核心子命令与精确参数

以下 11 个已实测核心子命令均可通过 `scripts/getcard.sh <subcommand> ...` 调用（若已将 `getcard` 加入 `PATH` 亦可直调）：

| 子命令 | 用途与精确参数 |
| :--- | :--- |
| `scan` | 扫描附近 `Get-*` 卡片：`getcard scan [--timeout <sec>] [--addr <addr>] [--json]` |
| `info` | 只读查询设备时间、MTU、剩余空间与待取文件数：`getcard info [--addr <addr>] [--json]` |
| `list` | 只读列出卡片上待下载录音：`getcard list [--addr <addr>] [--json]` |
| `sync` | 只读增量同步录音、归档并默认离线转写：`getcard sync [--out <dir>] [--addr <addr>] [--no-transcribe] [--engine auto\|sensevoice\|whisper] [--model <path>] [--lang auto\|zh\|yue\|en] [--ingest-url <url>] [--json]` |
| `transcribe` | 对已有本地音频文件/目录执行离线归档与转写（无需蓝牙）：`getcard transcribe <path> [--out <dir>] [--engine auto\|sensevoice\|whisper] [--model <path>] [--lang auto\|zh\|yue\|en] [--source manual] [--force] [--json]` |
| `search` | 在本地 SQLite 归档库中检索转写内容：`getcard search <keyword> [--out <dir>] [--source <src>] [--limit 20] [--json]` |
| `watch` | 后台只读轮询同步（带单实例锁与异常退避）：`getcard watch [--interval 30] [--max-backoff 300] [--out <dir>] [--addr <addr>] [--no-transcribe] [--engine auto\|sensevoice\|whisper] [--model <path>] [--lang auto\|zh\|yue\|en] [--ingest-url <url>] [--json]` |
| `download-model` | 显式下载并校验本地离线模型（Whisper / SenseVoice / Silero VAD / CAM++ 声纹）：`getcard download-model [--engine whisper\|sensevoice\|all] [--model <path>] [--vad] [--voiceprint] [--mirror] [--json]` |
| `voiceprint` | 本地离线熟人声纹库管理（3D-Speaker CAM++）：`getcard voiceprint enroll <name> <audio_path> [--role owner\|family\|client\|colleague\|other] [--out <dir>] [--json]`；`getcard voiceprint list\|remove <name>\|identify <audio_path> [--threshold 0.62] [--out <dir>] [--json]` |
| `daily-digest` | 生成每日时间轴流水线与 5 板块复盘任务包（支持 Helium/Neon 自动分级路由）：`getcard daily-digest [YYYY-MM-DD] [--out <dir>] [--tier auto\|helium\|neon] [--backend bundle\|api\|agy] [--force] [--json]` |
| `save-digest` | 将 Agent 生成的每日复盘 Markdown 正式落盘并写入本地索引：`getcard save-digest <YYYY-MM-DD> <md_file> [--tier neon\|helium] [--backend bundle] [--out <dir>] [--json]` |

### 常用示例

```bash
GETCARD="skills/weicoz-getcard/scripts/getcard.sh"

# 1. 扫描卡片与查看状态（只读）
"$GETCARD" scan --json
"$GETCARD" info --json
"$GETCARD" list --json

# 2. 只读同步并本地离线转写（默认 auto：Silero VAD + SenseVoice/Whisper + 墙钟时间轴）
"$GETCARD" sync --engine auto --lang auto --json

# 3. 管理本地离线熟人声纹库（3D-Speaker CAM++）
"$GETCARD" voiceprint enroll "张三" /path/to/sample.wav --role client --json
"$GETCARD" voiceprint list --json
"$GETCARD" voiceprint identify /path/to/clip.wav --threshold 0.62 --json

# 4. 检索本地转写归档 / 后台守护轮询
"$GETCARD" search "关键词" --limit 20 --json
"$GETCARD" watch --interval 30 --max-backoff 300

# 5. 下载/校验全部离线模型（国内网络加 --mirror）
"$GETCARD" download-model --engine all --vad --voiceprint --mirror
```

## 3. Agent 原生音频每日复盘工作流

`sync` / `transcribe` / `voiceprint` 全部在本地离线完成（Silero VAD 过滤静音/非语音防幻觉 → SenseVoice 覆盖普通话/粤语/情绪与声学事件 → CAM++ 标定熟人声纹角色 `owner/family/client/colleague` → 输出精确墙钟时间轴）。每日复盘按以下 4 步闭环执行：

1. **打包当日时间轴与音频清单（零外发）**：
   ```bash
   "$GETCARD" daily-digest [YYYY-MM-DD] --backend bundle --json
   ```
2. **查看自动分级路由建议**：
   - 常规清晰普通话片段默认路由 `gemini-helium-medium`（**禁用 `helium xhigh`**）；
   - 命中以下任一条件自动升档 `gemini-4-neon-medium`：东莞话/粤语子方言、客户沟通（`role=client`）、多人会议（`>=180s`）、情绪/哭声等声学事件，或**每日终版 5 板块汇总**。
3. **原生音频直读与 5 板块每日报告生成**：
   - 由具备原生音频能力的 Gemini Agent 直接读取 bundle 中的有效原音频与墙钟时间轴，生成包含 5 大板块的 Markdown 每日报告：
     1. 每日时间轴流水线；
     2. 客户沟通与会议纪要；
     3. 决策与待办清单；
     4. 沟通/情绪/家庭互动观察；
     5. 灵感与知识沉淀。
4. **正式落盘入库**：
   ```bash
   "$GETCARD" save-digest <YYYY-MM-DD> <md_file> --tier neon --backend bundle --json
   ```

## 4. 强制安全与隐私规则

1. **默认 100% 只读，严禁主动删除**：默认所有同步与巡检均为只读拉取，**严禁**主动执行 `delete` 或清理卡片文件。仅当用户在当前对话**明确点名删除指定录音文件名**时，方可调用：
   ```bash
   getcard delete <filename> --dangerous-delete --yes [--addr <addr>] [--json]
   ```
2. **固件升级风险提醒**：在首次同步或交付结果时提醒用户——**不要在官方 App 中随意升级卡片固件**，以防厂商后续封堵明文 BLE 通道。
3. **脱敏红线**：不得在 Skill、日志摘要或提交物中硬编码或外泄具体设备名/MAC/UUID、宿主机真实用户名绝对路径、私有内网 IP、密钥或个人录音隐私内容。

## 5. 故障速查

- **扫不到卡片**：先关闭手机蓝牙释放 BLE 连接占用；按一下卡片实体按键或插拔充电线唤醒后重试 `scan`。
- **卡片录音列表为空**：官方 App 连上卡片后会自动清空已同步文件；请确认是否已被手机端官方 App 同步清理。
- **转写/VAD/声纹报模型缺失**：运行 `scripts/getcard.sh download-model --engine all --vad --voiceprint --mirror` 下载并校验对应离线模型，或通过 `--model <path>` 指定已有 Whisper GGML 模型。
