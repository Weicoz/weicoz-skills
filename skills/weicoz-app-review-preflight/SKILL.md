---
name: weicoz-app-review-preflight
version: 1.3.1
description: >
  App Store（iOS）与腾讯应用宝（安卓，重点适配 uni-app）多仓联合 AI 上架预审与拒审排查流程。
  触发场景：提交 App Store 或应用宝前全量自检、连续被拒原因排查、uni-app 双端合规与包体扫描、AI 自动巡检 App 界面角落、起草拒审申诉与审核备注。
  自动探测并按需拉取安装缺失工具，真机优先委派 `weicoz-pinky-phone`，经 Skeptic 反证去重并强制输出具体原因、条款号与硬证据。
---

# App Store & 应用宝多仓联合 AI 上架预审

本 Skill 解决移动应用（尤其 **uni-app**）提交 **Apple App Store** 与 **腾讯应用宝** 时「遇首错即停审、只给模糊结论、挤牙膏式反复驳回」的问题。

> **路径约定**：下文 `<SKILL_DIR>` 均指本 `SKILL.md` 所在目录（例如 `~/.agents/skills/weicoz-app-review-preflight` 或实际软链源目录），执行脚本时必须展开为绝对路径，**不得**在用户业务仓库内使用裸相对路径 `scripts/...`。

## 核心原则

1. **全量收集（Fail-Collect）**：单轮预审必须跑完所有已就绪轨道，不得在发现首个 `blocker` 时提前终止。
2. **强制原因与硬证据**：每条风险必须绑定「平台条款号 + 具体原因 + 硬证据（`文件:行号` / 包体字段 / 调用栈 / 截图）+ 复现步骤 + 修复方案」；缺少证据项必须标 `unconfirmed` 并附人工核验方法，不得猜测或静默跳过。
3. **Skeptic 二次反证**：静态正则与上游扫描告警（含 `uniapp-static-audit.py` 启发式项与 `greenlight` 正则项）默认 `skeptic_verified: false`，必须经阶段 3 读取源码/包体原文二次核验，过滤已知误报（见 `references/repo-stack-and-install.md`）。
4. **只审不盲改、安装先确认**：本流程默认只读审查并交付报告；拉取大体积镜像/依赖（如 MobSF 约 1~2GB）、启动常驻 Docker 容器、修改业务代码或向商店提审前，必须取得用户确认。

---

## 阶段 0：向用户说明前置环境与材料清单

开工前，向用户清晰列出**环境准备清单**与**需提供的材料/资料**。缺项时跳过对应依赖轨道并在报告标「未验证（缺材料）」，继续执行其余可运行轨道。

### A. 用户需要准备的本机环境

| 环境项 | 用途 | 对应轨道 | 必需级别 |
|---|---|---|---|
| **macOS + Homebrew + Git + Python 3.10+ + Node.js 20+** | 运行 `greenlight`、`asc`、静态与聚合脚本、`Midscene`、`mobile-mcp` | 全轨道基础 | 必需 |
| **Docker Desktop（或 OrbStack / Colima）** | 运行 `MobSF` 静态扫描 `.apk` 与 `.ipa`（镜像约 1~2GB） | 轨道 3 | 强烈推荐 |
| **真机操控通道（二选一）**：已接通 **Pinky**（委派 `weicoz-pinky-phone`）或 **`mobile-mcp`**（需注册到宿主 MCP） | 真机打开 App、冷启动隐私弹窗复核、点击遍历、截图排障与实时日志 | 轨道 6（真机） | 真机巡检必需 |
| **Xcode + iOS Simulator**（含 iPhone 与 iPad Air 机型；Midscene 需启动 WebDriverAgent 监听 `:8100`） | iOS 全角落视觉巡检与 iPad 兼容布局检查 | 轨道 6（iOS 模拟器） | iOS UI 巡检必需 |
| **视觉模型配置**（`MIDSCENE_MODEL_API_KEY` + **必填 `MIDSCENE_MODEL_FAMILY`** + `MIDSCENE_MODEL_NAME` + 可选 `MIDSCENE_MODEL_PROTOCOL`） | 驱动 `Midscene.js` 纯视觉断言（仅放 `~/.zsh_secrets`，不进仓库） | 轨道 6（纯视觉） | UI 巡检必需 |
| **已 Root 安卓测试机或模拟器** | 运行 `camille`（锁 `frida==16.0.0` + `opencv-python`）复现同意前 SDK 偷采 | 轨道 5 备选 | 可选 |

### B. 用户需要提供的项目材料与资料

1. **必供基础材料**：源码根目录路径、目标平台（`App Store` / `应用宝` / `双端`）、打包方式（`DCloud 云打包` / `本地离线打包` / `原生工程`）、构建工具版本（iOS 须确认已切至 **Xcode 26 / iOS 26 SDK**，对应 HBuilderX 正式版）。
2. **包体与线上资料（强烈建议备齐）**：
   - 最新云打包或离线打包产出的 **`.ipa`** 与 **`.apk`**；
   - **前几轮被拒原文、邮件或后台截图**（建回归用例与起草申诉）；
   - **公网 HTTPS 可访问的《隐私政策》与《用户协议》URL**（正文须含主体四一致、联系方式/投诉渠道、生效日期、DCloud 与三方 SDK 清单、系统权限及用途清单、双清单入口、注销与未成年人条款）；
   - **免人工验证码（或固定万能验证码）且已配置完整演示权限的审核测试账号与密码**；
   - **后端审核环境确认**：API/CDN 是否放行**海外 IP 与 IPv6**（防 Apple 海外审核节点白屏吃 `2.1`），以及若含 Apple IAP，服务端收据校验是否支持 **`21007` 自动回退沙箱**；
   - **App Store Connect（可选）**：`asc` 已认证登录态或导出元数据；
   - **应用宝/中国区资质信息**：App ICP 备案号（含是否需公安联网备案）、软著/电子版权全称、开放平台实名主体名称（核对「App 名/后台登记名/软著全称/隐私政策正文名」四一致）、行业特许资质；
   - **官方动态隐私检测报告（强烈推荐）**：上传 `.apk` 到 **DCloud「uni隐私合规检测」** 或 **腾讯优测（UTest）** 导出的报告。

---

## 阶段 1：环境探测与缺失仓库自动拉取安装

先执行只读探测脚本：

```bash
bash "<SKILL_DIR>/scripts/preflight-env.sh" --check
```

若发现缺失组件，向用户汇报缺失清单与下载体量（例如 MobSF 镜像约 1~2GB、npm/pip 依赖数百 MB）；获授权后按需执行安装（工具存放于 `${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}`）：

```bash
# 核心组：greenlight + asc + truongduy2611/devsemih 规则仓 + MobSF 镜像
bash "<SKILL_DIR>/scripts/preflight-env.sh" --install core

# UI 巡检组：@midscene/android + @midscene/ios + @midscene/cli + @mobilenext/mobile-mcp
bash "<SKILL_DIR>/scripts/preflight-env.sh" --install ui

# 可选：本地动态隐私 Hook（隔离 venv 锁定 frida==16.0.0 + frida-tools==12.0.0 + opencv-python）
bash "<SKILL_DIR>/scripts/preflight-env.sh" --install camille
```

选型理由、避坑淘汰红榜与已知误报清单见 `references/repo-stack-and-install.md`。

---

## 阶段 2：多仓联合全量扫描（6 条轨道，遇错不停）

统一输出目录设为 `OUT_DIR="${WEICOZ_OUTPUT_ROOT:-$HOME/.local/share/weicoz-app-review-preflight/out}/$(date +%Y%m%d-%H%M%S)"`（默认落在用户数据目录而非业务仓库内，避免误提交报告）与 `TOOLS_DIR="${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}"`。

### 轨道 1：uni-app / 源码与配置静态审计（必跑）

```bash
python3 "<SKILL_DIR>/scripts/uniapp-static-audit.py" \
  --project "<源码根目录>" \
  --platforms both \
  --build-mode "<cloud|offline>" \
  --check-urls \
  --out "$OUT_DIR/track1-uniapp-static.json"
# 若需同步排查自研 UTS 插件代码，可追加 --include-uni-modules
```

同步读取业务源码，对照 `references/dual-platform-conflicts.md`（**双端对立规则冲突矩阵**，排查修好一端却踩爆另一端）、`references/checklist-appstore-cn.md` 与 `references/checklist-yingyongbao.md` 补查语义项。

### 轨道 2：成品 `.ipa` / `.apk` 离线二进制硬检（有包体必跑）

```bash
# 1) RevylAI/greenlight 离线扫包（不调用需登录付费云的 verify）
greenlight preflight "<源码根目录>" --ipa "<app.ipa>" --format json > "$OUT_DIR/track2-greenlight-ios.json"
greenlight preflight "<源码根目录>" --apk "<app.apk>" --format json > "$OUT_DIR/track2-greenlight-android.json"

# 2) devsemih 产物专项补查（ITMS 隐私清单与安卓包体）
bash "$TOOLS_DIR/appstore-review-skill/scripts/inspect-ios-build.sh" "<app.ipa>" > "$OUT_DIR/track2-itms-ios.txt"
bash "$TOOLS_DIR/appstore-review-skill/scripts/inspect-android-build.sh" "<app.apk>" > "$OUT_DIR/track2-build-android.txt"
```

### 轨道 3：MobSF 静态安全与权限基线（Docker 可用时必跑）

使用 `MOBSF_BASE="${MOBSF_URL:-http://127.0.0.1:8000}"` 与显式 `MOBSF_API_KEY`（绝不把 Key 写入报告或日志）：

```bash
# 1) 复用已有容器或显式注入 Key 启动，并轮询 /login 等待服务就绪（冷启动通常需 15~60 秒）
if docker ps -a --format '{{.Names}}' | grep -qx 'weicoz-mobsf'; then
  docker start weicoz-mobsf >/dev/null
else
  docker run -d --name weicoz-mobsf -p 127.0.0.1:8000:8000 \
    -e "MOBSF_API_KEY=${MOBSF_API_KEY:?请先在环境设置 MOBSF_API_KEY}" \
    opensecurity/mobile-security-framework-mobsf:latest
fi
for _ in $(seq 1 30); do
  curl -fsS "$MOBSF_BASE/login" >/dev/null 2>&1 && break
  sleep 2
done

# 2) 三步 REST API 扫描示例（.apk / .ipa 通用；校验 hash 字段防上传失败报错）
UPLOAD_JSON="$(curl -sS -F "file=@<app.apk>" "$MOBSF_BASE/api/v1/upload" -H "Authorization: $MOBSF_API_KEY")"
FILE_HASH="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); h=d.get("hash"); assert h, f"MobSF 上传失败: {d}"; print(h)' "$UPLOAD_JSON")"
curl -sS -X POST "$MOBSF_BASE/api/v1/scan" -H "Authorization: $MOBSF_API_KEY" -d "hash=$FILE_HASH" >/dev/null
curl -sS -X POST "$MOBSF_BASE/api/v1/report_json" -H "Authorization: $MOBSF_API_KEY" -d "hash=$FILE_HASH" > "$OUT_DIR/track3-mobsf-apk.json"
```

提取关键项：Android `targetSdkVersion`、Android 14 前台服务 `foregroundServiceType`、V1/V2/V3 签名（加固包另用 `apksigner verify -v <app.apk>` 复验）、`lib/arm64-v8a` 64 位 `.so`、高危权限（含 `RECEIVE_BOOT_COMPLETED` 等自启动项）、`exported` 组件、明文 HTTP、三方 SDK 清单；iOS ATS、URL Schemes、`UIBackgroundModes`、`ITSAppUsesNonExemptEncryption`、危险 API、硬编码密钥。

### 轨道 4：App Store 元数据 + 2026-10-16 新规 + 中国区规则（目标含 iOS 必跑）

```bash
# 拉取线上元数据（目录参数为 --dir，--output 仅控输出格式）
asc metadata pull --app "<APP_ID>" --dir "$OUT_DIR/asc-metadata"
asc validate --app "<APP_ID>" --ipa "<app.ipa>" --check-urls --output json > "$OUT_DIR/track4-asc-validate.json"
```

加载 `$TOOLS_DIR/app-store-preflight-skills` 中匹配 App 类型的清单与 **`references/rules/metadata/china_storefront.md`**（中国深度合成 DST 规则：禁止中区元数据与功能提及未获许可的海外 AI 服务如 ChatGPT/Claude/Gemini 等），并结合 `references/checklist-appstore-cn.md` 核对 **中国区 App ICP 备案**、**Xcode 26 / iOS 26 SDK 基线**、**海外 IP / IPv6 与 IAP `21007` 沙箱容错**、审核测试账号与 2026-10-16 新规。

### 轨道 5：应用宝与国内隐私合规动态防线（目标含应用宝必跑）

1. **主路径（优先，对齐应用宝机审口径）**：解析用户提供的 **DCloud「uni隐私合规检测」** 或 **腾讯优测（UTest）** 报告，把违规堆栈与 SDK 映射回 `manifest.json`、`androidPrivacy.json`、原生插件与代码行号；未提供时标「动态同意前零采集」为 `unconfirmed` 并引导上传 `.apk` 检测。
2. **本地开源补位（仅限备有 Root 安卓机/模拟器且已装 `camille`）**：
   - 必须切入 `$TOOLS_DIR/camille` 工作目录（相对读取 `./script.js` 与 `utlis/sdk.json`），加 **`-npp`** 避开 macOS 子进程 OpenCV GUI 异常，并同步留存 stdout 日志以免依赖 `xlrd` 解析 `.xls`：
     ```bash
     (cd "$TOOLS_DIR/camille" && .venv/bin/python camille.py "<包名>" -npp -f "$OUT_DIR/track5-camille.xls" | tee "$OUT_DIR/track5-camille.log")
     ```
   - **重要判定规则（防 `-npp` 假阴性）**：上游 `camille.py` 在 `-npp` 模式下会把全部记录的「同意隐私政策前/后」列强制写为**「同意隐私政策后」**，**严禁采信该列文字**。必须严格按**操作时间窗**判定：冷启动后停留在隐私弹窗 10 秒不点击同意，该时间窗内日志中出现的**任何**敏感 API 调用均为**已确认的同意前违规采集**（写进 Finding 时必须注明“按未点同意前 10 秒时间窗实测，忽略 `-npp` 强制状态列”）；若在桌面终端人工运行，也可去掉 `-npp` 用 OpenCV 窗口手动点同意切换状态。结束时发送 `SIGINT`（Ctrl+C）落盘 `.xls`。

### 轨道 6：双端全角落 AI 视觉 + 交互巡检（有真机/模拟器时必跑）

**通道互斥铁律（防 ADB / lease 冲突）**：同一台 Android 真机**严禁并发混跑** `weicoz-pinky-phone` 与 `Midscene` / `mobile-mcp` / `camille`（Pinky 自带独立 `adb` 且选路可能重启 adb server）。使用 Pinky 完成后必须先调用 `phone_release`，再切其他工具；批量遍历优先使用独立模拟器。

- **真机实测与交互探索（优先委派 `weicoz-pinky-phone`）**：
  - **Android 真机**：运行 `weicoz-pinky-phone` 的 `pinky_call.py doctor` → `connect "<任务>"` → `phone_launch` / `phone_observe` → 结束必调 `phone_release`。
  - **iPhone 真机**：运行 `pinky_call.py doctor --ios`（只检 hub，不要求先建 lease）→ `connect --ios "<任务>"`（**同时连接多台手机时必须加 `--device <id 或名称>`**，跳过 Android adb 选路，经 Pinky CoreDevice/helper 直连）。
  - 遇短信验证码、2FA、支付/系统授权确认页，严格按 `weicoz-pinky-phone` 执行 `phone_handoff` 交用户接管。
- **无 Pinky 环境（开源回退）**：经 `npx @mobilenext/mobile-mcp@latest install` 注册并重启宿主后，用 `mobile-mcp` 操作双端真机/模拟器并抓取 `mobile_get_device_logs` / `mobile_list_crashes`（注意 Issue `#140`，单轮控制高分屏截图回传数量）。
- **纯视觉全角落批量巡检（`Midscene.js`，无视 uni-app WebView/nvue 边界）**：
  - 确认已配置 `MIDSCENE_MODEL_API_KEY` + `MIDSCENE_MODEL_FAMILY` + `MIDSCENE_MODEL_NAME`；
  - Android 走 ADB（`"$TOOLS_DIR/midscene-runner/node_modules/.bin/midscene" <flow.yaml>` 或 `@midscene/android` 脚本）；
  - iOS 优先跑 **Xcode Simulator（iPhone + iPad Air）**——注意 **iOS Simulator 同样须提前启动 WebDriverAgent 监听 `http://localhost:8100/status`**（仅免真机开发者签名与 `iproxy`），确认连通后再执行 `@midscene/ios` 巡检脚本并导出带红框截图的 HTML 报告。
- **必检视觉与交互清单**：冷启动隐私弹窗顺序、摘要说明与拒绝降级（Android 仅浏览/退出；iOS 禁主动退出）、协议外链可打开与正文 9 要素（含权限清单与设置页双清单入口）、登录/一键登录复选框**默认未勾选**、游客态与 Apple 登录（4.8，且浏览态禁强绑手机号；中国区发帖/评论类可在发布时按需实名绑定并在备注说明法规依据）、未装微信时微信登录按钮已隐藏（4.2.3）、敏感权限同步告知（Android）与拒权不崩溃/不反复骚扰（iOS 禁带取消按钮的前置拦截弹窗）、4 步内可达账号注销与个性化推荐开关、「设置-关于」展示 ICP 备案号并可跳转 `beian.miit.gov.cn`、iOS 无外部下载/检查更新弹窗与兑换码绕过 IAP、IAP 与恢复购买及订阅页协议链接、抽奖页中奖概率（3.1.1）与 `Apple is not a sponsor` 声明（5.3.2）、全 Tab/二级页白屏/死链/占位符/刘海遮挡与 **iPad 布局错位**（2.4.1）。

---

## 阶段 3：Skeptic 交叉反证与去重汇总

1. **逐条反证并写出裁决文件**：对 `skeptic_verified: false` 的全部候选问题（含 `greenlight` `#30` `loadSdk` 误报、正则占位符/登录线索/4.8 豁免等），读取原始 `文件:行号` 或包体原文核实真伪，将裁决写入 `$OUT_DIR/skeptic-decisions.json`（推荐直接用原始输出可得的 `{"match": {"location": "utils/sdk.js:18"}, "verdict": "false_positive | confirmed", "reason": "..."}` 精确匹配；若按 `finding_id` 匹配 `GL-*`，先不带 `--skeptic` 跑一次聚合读取生成的 ID）。
2. **多轨聚合与误报剔除**：运行聚合脚本自动去重、按 `--skeptic` 剔除误报入 `suppressed_fp_log`、置真问题为 `skeptic_verified: true`，并自动补全 6 轨矩阵（未运行轨道自动标 `跳过` / `未验证`）：
   ```bash
   python3 "<SKILL_DIR>/scripts/merge-preflight-reports.py" \
     --track1 "$OUT_DIR/track1-uniapp-static.json" \
     --greenlight "$OUT_DIR/track2-greenlight-ios.json" \
     --greenlight "$OUT_DIR/track2-greenlight-android.json" \
     --skeptic "$OUT_DIR/skeptic-decisions.json" \
     --out-dir "$OUT_DIR"
   ```
   （其余轨道整理的 findings JSON 可通过重复 `--extra-findings <file.json>` 一并合入。）

---

## 阶段 4：交付产物与收尾清理

按 `references/report-schema.md` 交付：
1. `preflight-report.json` 与 `preflight-report.md`（按 `blocker` → `likely` → `watch` → `unconfirmed` 分组，附 Skeptic 过滤记录）；
2. 按需附 **App Store Reviewer Notes 草稿**、**应用宝审核留言草稿**、以及（若用户提供了历史驳回记录）**历史拒审逐条回复草稿**（App Store 遇 2.1/2.5.4/4.2/4.3 误判或隐蔽路径时建议附操作演示视频与分步截图；应用宝合规驳回重提建议同步递增 `versionCode` 与 `versionName`）；
3. 若本轮启动了 `weicoz-mobsf` Docker 容器，收尾时主动询问用户是保留常驻容器还是执行 `docker stop weicoz-mobsf`。

## 完成判据

- 具备条件的轨道全部跑完，未遇首错中止；
- 全部 `confirmed` 发现均经 Skeptic 复核并附具体原因、条款号、硬证据与修复动作；
- 跳过轨道与未覆盖条款均如实标 `未验证` / `未确认` 及人工确认方法；
- 真机使用后已执行 `phone_release`，未擅自修改未授权代码或提审商店。
