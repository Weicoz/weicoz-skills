# 多仓选型矩阵、安装命令与避坑红榜

本参考文档基于截至 **2026-12-04** 的 GitHub 一手仓库源码、Issues/PR 及中英文社区口碑核查整理。

## 一、入选黄金组合（职责正交，无冗余重叠）

| 轨道 | 选用仓库 / 工具 | 协议 | 职责定位 | 安装方式（`preflight-env.sh` 自动执行） | 已知局限与防误报处理 |
|---|---|---|---|---|---|
| 轨道 1 | 内置 `scripts/uniapp-static-audit.py` | 本仓协议 | 专扫 uni-app `manifest.json`、`androidPrivacy.json`、`PrivacyInfo.xcprivacy`、占位符与隐私外链 | 随本 Skill 自带（Python 3 标准库，零依赖） | 仅覆盖静态配置与文本线索，动态行为交由轨道 5/6 |
| 轨道 2 | [`RevylAI/greenlight`](https://github.com/RevylAI/greenlight) | MIT | 离线毫秒级扫云打包 `.ipa` / `.apk` 的 plist、隐私清单、Required Reason API | `brew install revylai/tap/greenlight` 或 `go install github.com/RevylAI/greenlight/cmd/greenlight@latest` | 末次更新 `2026-08-05`，未含 `2026-10-16` 新规；**Issue `#30`：`loadSdk` 误报 Google Ads/ATT**，须经 Skeptic 反证；忽略付费云命令 `verify` |
| 轨道 2 辅 | [`devsemih/appstore-review-skill`](https://github.com/devsemih/appstore-review-skill) | MIT | `scripts/inspect-ios-build.sh` 补查 ITMS-91053/91061/90683；提供拒审回复模板与防误报 `evals/` | `git clone` 至 `$APP_REVIEW_TOOLS_DIR/appstore-review-skill` | 社区规模较小，作为 `.ipa` 补检与拒审申诉参考，不替代主规则库 |
| 轨道 3 | [`MobSF/Mobile-Security-Framework-MobSF`](https://github.com/MobSF/Mobile-Security-Framework-MobSF) | GPL-3.0 | APK + IPA 静态基线（权限、TargetSDK、V2/V3 签名、64 位 `.so`、导出组件、三方 SDK、明文 HTTP） | `docker pull opensecurity/mobile-security-framework-mobsf:latest` | 无法抓「同意隐私前偷调 API」；启动日志会打印 API Key，**不得将 Key 写入报告或日志** |
| 轨道 4 | [`rorkai/App-Store-Connect-CLI`](https://github.com/rorkai/App-Store-Connect-CLI) (`asc`) | MIT | 拉取线上 ASC 元数据、隐私标签、测试账号、IAP 配置并跑 `asc validate`（替代笨重 Ruby `fastlane`） | `brew install asc` 或官方安装脚本 | 迭代极快，子命令偶有演进，定期 `brew upgrade asc` |
| 轨道 4 | [`truongduy2611/app-store-preflight-skills`](https://github.com/truongduy2611/app-store-preflight-skills) | MIT | 同步至 **Apple 2026-10-16 指南**，按 10 类 App 拆分，**内置 `china_storefront.md` 中国区商店规则** | `git clone` 至 `$APP_REVIEW_TOOLS_DIR/app-store-preflight-skills` | 纯 Markdown 规则，Xcode 目录检查由 AI 映射到 uni-app 结构 |
| 轨道 5 主 | DCloud「uni隐私合规检测」 / 腾讯优测（UTest） | 官方服务 | 直接对齐工信部 164/337 号文与应用宝机审口径，精准抓云打包 APK 同意前偷采堆栈 | 用户于官网/开放平台上传 `.apk` 导出报告交给本 Skill 解析 | 闭源云测；作为发布前权威门禁，与开源工具互补 |
| 轨道 5 备 | [`zhengjim/camille`](https://github.com/zhengjim/camille) | 无协议（仅本地自测） | 黑盒动态 Hook 云打包 APK，定位「未同意前哪个 SDK 偷采 IMEI/OAID/MAC/应用列表」 | `git clone` 至 `$APP_REVIEW_TOOLS_DIR/camille` + 独立 venv **严格锁定 `frida==16.0.0 frida-tools==12.0.0`** | **Frida 17+ 必崩（Issue `#55`）**；需 Root 真机/模拟器与同版本 `frida-server`；漏检 Native JNI |
| 轨道 6 真机首选 | 本仓技能 **`weicoz-pinky-phone`**（Pinky + Magpie MCP） | 同本仓 | 操控已接通的真实 Android / iPhone：打开 App、冷启动弹窗核对、点按遍历、截图排障与人工接管（不复制其脚本，直接委派） | 本机挂载 `weicoz-pinky-phone` 并配好 `PINKY_EASYTIER_ADB`（可选） | 仅适用于已安装 Pinky 环境；无 Pinky 时无缝回退 `mobile-mcp` |
| 轨道 6 视觉主力 | [`web-infra-dev/midscene`](https://github.com/web-infra-dev/midscene) | MIT | 字节 Web Infra 出品，纯视觉 VLM 驱动，**天然通吃 uni-app WebView/nvue/H5 混合页**，原生 `aiAssert` 与 HTML 截图报告 | `npm` / `npx` 安装 `@midscene/android`、`@midscene/ios` | Android 走 ADB 极稳；iOS 真机 WDA 签名折腾，**优先在 Xcode iOS Simulator 跑全量**；控制截图步数与 VLM 模型成本 |
| 轨道 6 开源回退 | [`mobile-next/mobile-mcp`](https://github.com/mobile-next/mobile-mcp) | Apache-2.0 | 无 Pinky 时的跨端真机/模拟器 MCP，负责卸载重装、交互探索、真机终验与 `logcat`/iOS 崩溃日志 | `npx @mobilenext/mobile-mcp@latest install` | **Issue `#140`**：高分辨率真机截图连续回传易超上下文，须控制单轮截图数量或缩放 |

---

## 二、明确淘汰或慎用的高关注仓库（避坑红榜）

1. **`mjmirza/app-store-compliance`（慎用，禁止安装其 Hook）**：
   - 外部实测误报率极高（Issue `#2431` 实测 16 条中 13 条误报，`#2468`/`#2397` 误报注释与变量名，`#2471` macOS 沙箱下静默失效）；
   - 许可证为非 OSI 的 **OpenRoots ORA 2.3**（禁止 AI 训练，营收超 2000 万美元收 0.5% 版权费）；
   - 不识别 uni-app `manifest.json` 也不扫 `.ipa`。仅可人工浏览其公开拒审目录作思路参考，**不得运行其 `install.sh` 注入全局 Hook**。
2. **`mobile-dev-inc/Maestro`（不作 iOS 真机主力）**：
   - 官方 README 与 Issue `#686` 明确确认**不支持 iOS 物理真机**，且 WebView 控件探测存在历史顽疾（`#1126`）；仅适合作为模拟器固定回归补充，不能替代纯视觉巡检。
3. **`TongchengOpenSource/AppScan`（macOS 淘汰）**：
   - README 明确挂出「暂停发布 macOS 官方安装包」，且长期停更、模拟器连接报错多。
4. **`allenymt/PrivacySentry`（uni-app 云打包淘汰）**：
   - 强依赖本地 Android Gradle + ASM 编译期插桩，uni-app 云打包无接入入口，且 AGP 8.x 兼容问题多（`#126`）。
5. **`ilan-uzan/app-store-preflight`（不作运行工具）**：
   - 建仓当天提交后停更，扫描器不支持跨端配置（`#1`）；**仅吸收其「Skeptic 独立反证降误报」机制**内化到本 Skill 阶段 3。
6. **`bytedance/UI-TARS-desktop`（已归档）** 与 **`JoshuaRileyDev/app-store-connect-mcp-server`（已归档）**：均已归档停维，勿选。
7. **`droidrun/mobilerun`（次选）**：需在设备安装 Portal/WDA 组件，本机配置重于 `mobile-mcp` + `midscene`，仅在刚需云真机接收真实 SMS 验证码时考虑。
