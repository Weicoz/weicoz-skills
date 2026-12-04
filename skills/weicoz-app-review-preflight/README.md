# weicoz-app-review-preflight

面向 **Apple App Store（iOS）** 与 **腾讯应用宝（Android）**（深度适配 **uni-app** 云打包与离线打包）的多仓联合 AI 上架预审技能。

## 设计动机

App Store 与应用宝审核普遍采用「遇首个阻断项即停审（Fail-Fast）」机制，且常只给模糊驳回文案，极易导致开发者陷入 4–6 轮「挤牙膏式」返工。本 Skill 将社区口碑验证的多套正交开源工具串成一条 **全量收集（Fail-Collect）+ Skeptic 反证** 预审流水线：

1. **内置 uni-app 静态审计**（`scripts/uniapp-static-audit.py`）：零第三方依赖，专扫开源通用工具忽略的 `manifest.json`、`androidPrivacy.json`、`PrivacyInfo.xcprivacy`、`pages.json` 与代码红线。
2. **双端成品包离线硬检**：`RevylAI/greenlight`（`.ipa` / `.apk`）+ `MobSF`（Docker REST API），解决 uni-app 云打包无本地 Xcode/Gradle 工程的盲区。
3. **App Store 最新条款 + 中国区规则**：`rorkai/App-Store-Connect-CLI`（`asc`）+ `truongduy2611/app-store-preflight-skills`（含 `2026-10-16` 新规与 `china_storefront.md`）+ `devsemih/appstore-review-skill`（ITMS `.ipa` 检查与申诉模板）。
4. **应用宝动态隐私防线**：优先解析 DCloud「uni隐私合规检测」/ 腾讯优测（UTest）报告回溯源码；本地有 Root 安卓机或模拟器时，支持隔离安装 `zhengjim/camille`（锁定 `frida==16.0.0` 规避 Frida 17 崩溃）。
5. **纯视觉全角落 UI 巡检**：`web-infra-dev/midscene`（纯视觉 VLM，无视 uni-app WebView/nvue 边界）+ 真机优先委派 `weicoz-pinky-phone`（无 Pinky 时回退 `mobile-next/mobile-mcp`）。

## 快速使用

```bash
# 1. 只读检查本机环境与已安装仓库
bash scripts/preflight-env.sh --check

# 2. 按需自动拉取安装缺失工具（core / ui / camille / all）
bash scripts/preflight-env.sh --install core

# 3. 单独运行 uni-app 静态配置与源码全量预检
python3 scripts/uniapp-static-audit.py --project /path/to/uniapp-project --platforms both --out report.json

# 4. 运行脚本单元测试
python3 -m unittest discover -s scripts -p 'test_*.py'
```

## 环境变量

见仓库根目录 `.env.example` 中的 `APP_REVIEW_*` 与 `MOBSF_*` / `MIDSCENE_*` 条目：
- `APP_REVIEW_TOOLS_DIR`：第三方预审仓库拉取与存放目录，默认 `$HOME/.local/share/weicoz-app-review-preflight/tools`。
- `MOBSF_URL`：本地 MobSF 地址，默认 `http://127.0.0.1:8000`。
- `MOBSF_API_KEY`：MobSF REST API Key（只放本机环境，不入库、不写入报告）。
- `MIDSCENE_MODEL_BASE_URL` / `MIDSCENE_MODEL_API_KEY` / `MIDSCENE_MODEL_NAME`：Midscene 视觉模型配置。
