# weicoz-app-review-preflight

面向 **Apple App Store（iOS）** 与 **腾讯应用宝（Android）**（深度适配 **uni-app** 云打包与离线打包）的多仓联合 AI 上架预审技能。

## 设计动机

App Store 与应用宝审核普遍采用「遇首个阻断项即停审（Fail-Fast）」机制，且常只给模糊驳回文案，极易导致开发者陷入 4–6 轮「挤牙膏式」返工。本 Skill 将社区口碑验证的多套正交开源工具串成一条 **全量收集（Fail-Collect）+ Skeptic 反证** 预审流水线：

1. **内置 uni-app 静态审计**（`scripts/uniapp-static-audit.py`）：零第三方依赖，解析 `manifest.json`、`androidPrivacy.json`（含 `disagreeMode.loadNativePlugins` 默认值校验与禁注释校验），支持 uni-app 条件编译（`#ifdef/#ifndef APP-ANDROID / APP-IOS`）精准排查双端对立红线（iOS `plus.runtime.quit`、`itms-services://`、检查更新、`plus.runtime.install`、兑换码、未装微信隐藏、`UIBackgroundModes`、`ITSAppUsesNonExemptEncryption`、1024×1024 图标 Alpha 通道 `ITMS-90717`；应用宝 `App.vue` 剪贴板/传感器/自启动权限、HTTPS 与隐私政策正文 7 项 + manifest 权限交叉核验），并检查 `PrivacyInfo.xcprivacy` 与业务源码占位符。
2. **双端成品包离线硬检**：`RevylAI/greenlight`（`.ipa` / `.apk`）+ `MobSF`（Docker REST API），解决 uni-app 云打包无本地 Xcode/Gradle 工程的盲区。
3. **App Store 最新条款 + 中国区规则**：`rorkai/App-Store-Connect-CLI`（`asc`）+ `truongduy2611/app-store-preflight-skills`（含 `2026-10-16` 新规与 `references/rules/metadata/china_storefront.md` 中国深度合成 DST 海外 AI 禁提规则）+ `devsemih/appstore-review-skill`（双端产物补查与申诉模板）；中国区 ICP 备案见 `references/checklist-appstore-cn.md`。
4. **应用宝动态隐私防线**：优先解析 DCloud「uni隐私合规检测」/ 腾讯优测（UTest）报告回溯源码；本地有 Root 安卓机或模拟器时，支持隔离安装 `zhengjim/camille`（锁定 `frida==16.0.0` + `opencv-python`，运行时加 `-npp` 防 macOS GUI 异常）。
5. **纯视觉全角落 UI 巡检**：`web-infra-dev/midscene`（纯视觉 VLM，无视 uni-app WebView/nvue 边界）+ 真机优先委派 `weicoz-pinky-phone`（Android 与 iPhone `--ios` 双端支持；无 Pinky 时回退 `mobile-next/mobile-mcp`）。
6. **统一聚合输出**（`scripts/merge-preflight-reports.py`）：将多轨产物按去重与严重度排序合并为 `preflight-report.json` 与 `preflight-report.md`。

## 快速使用

```bash
# 1. 只读检查本机环境与已安装仓库
bash scripts/preflight-env.sh --check

# 2. 按需自动拉取安装缺失工具（core / ui / camille / all）
bash scripts/preflight-env.sh --install core

# 3. 单独运行 uni-app 静态配置与源码全量预检（离线打包改 --build-mode offline；自研 UTS 插件可加 --include-uni-modules）
python3 scripts/uniapp-static-audit.py --project /path/to/uniapp-project --platforms both --build-mode cloud --out report.json

# 4. 运行脚本单元测试
python3 -m unittest discover -s scripts -p 'test_*.py'
```

## 环境变量

见仓库根目录 `.env.example` 中的 `APP_REVIEW_*` 与 `MOBSF_*` / `MIDSCENE_*` 条目：
- `APP_REVIEW_TOOLS_DIR`：第三方预审仓库拉取与存放目录，默认 `$HOME/.local/share/weicoz-app-review-preflight/tools`。
- `MOBSF_URL`：本地 MobSF 地址，默认 `http://127.0.0.1:8000`。
- `MOBSF_API_KEY`：MobSF REST API Key（只放本机环境，不入库、不写入报告）。
- `MIDSCENE_MODEL_BASE_URL` / `MIDSCENE_MODEL_API_KEY` / `MIDSCENE_MODEL_NAME` / **`MIDSCENE_MODEL_FAMILY`（必填）** / `MIDSCENE_MODEL_PROTOCOL`（可选 `openai-chat` 或 `openai-responses`）：Midscene 视觉模型配置。
