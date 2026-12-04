---
name: weicoz-app-review-preflight
version: 1.1.0
description: >
  面向 App Store（iOS）与腾讯应用宝（安卓，重点适配 uni-app 云打包/离线打包）的多仓联合 AI 上架预审全流程。
  自动探测并按需拉取安装缺失的开源预审仓库与工具（greenlight、asc、truongduy2611/app-store-preflight-skills、devsemih/appstore-review-skill、MobSF、Midscene、mobile-mcp、可选 camille），
  真机实测与排障优先委派 `weicoz-pinky-phone`（无 Pinky 时回退 `mobile-mcp`），
  明确告知用户需准备的环境与提审材料，一次跑完全量静态配置、成品 IPA/APK 二进制、动态隐私合规与纯视觉全角落 UI 巡检，经 Skeptic 反证去重后，为每条风险输出具体原因、平台条款号、硬证据与修复动作，彻底杜绝平台“挤牙膏式”多轮驳回。
  适用于：App Store / 应用宝提交前自检、连续被拒原因全量排查、uni-app 双端上架合规检查、AI 自动巡检 App 界面角落、起草拒审申诉与审核备注。
---

# App Store & 应用宝多仓联合 AI 上架预审

本 Skill 解决移动应用（尤其 **uni-app**）提交 **Apple App Store** 与 **腾讯应用宝** 时「遇首错即停审、只给模糊结论、反复驳回拉长审核周期」的问题。

## 核心原则

1. **全量收集（Fail-Collect）**：单轮预审必须跑完所有已就绪轨道，不得在发现首个 `blocker` 时提前终止。
2. **强制原因与硬证据**：每条风险必须绑定「平台条款号 + 具体原因 + 硬证据（`文件:行号` / 包体字段 / 调用栈 / 截图路径）+ 复现步骤 + 修复方案」；缺少证据项必须标 `unconfirmed` 并附人工核验步骤，不得猜测或静默跳过。
3. **Skeptic 二次反证**：每条静态或正则告警必须经二次核验，重点过滤各上游工具已知误报（见 `references/repo-stack-and-install.md`）。
4. **只审不盲提**：本流程默认**只读检查并产出整改清单**；修改业务代码、自动安装系统软件或向商店提交构建前，必须取得用户确认。

---

## 阶段 0：向用户说明前置环境与材料清单

开工前，先盘点用户已有条件，并向用户清晰列出**环境准备清单**与**需提供的材料/资料**。缺少某项材料时，跳过对应依赖轨道并在最终报告标「未验证（缺材料）」，**继续执行其余可运行的轨道**。

### A. 用户需要准备的本机环境

| 环境项 | 用途 | 对应轨道 | 必需级别 |
|---|---|---|---|
| **macOS + Homebrew + Git + Python 3.10+ + Node.js 20+** | 运行 `greenlight`、`asc`、静态脚本、`Midscene`、`mobile-mcp` | 全轨道基础 | 必需 |
| **Docker Desktop（或 OrbStack / Colima）** | 一键运行 `MobSF` 静态扫描 `.apk` 与 `.ipa` | 轨道 3（包体安全/权限） | 强烈推荐 |
| **真机操控通道（二选一）**：已接通 **Pinky**（委派 `weicoz-pinky-phone`）或 **Android `adb` / iOS USB + `mobile-mcp`** | 真机打开 App、点击遍历、冷启动隐私弹窗复核、截图排障与实时日志 | 轨道 6（真机巡检） | 真机巡检必需 |
| **Xcode + iOS Simulator**（含 iPhone 与 iPad Air 机型） | iOS 全角落视觉巡检与 iPad 兼容布局检查（避开真机 WDA 签名折腾） | 轨道 6（iOS 模拟器巡检） | iOS UI 巡检必需 |
| **视觉模型 API Key**（如 OpenAI / Gemini / Qwen-VL） | 驱动 `Midscene.js` 纯视觉断言（环境变量配置，不写进仓库） | 轨道 6（纯视觉断言） | UI 巡检必需 |
| **已 Root 安卓测试机或模拟器**（仅本地抓隐私调用栈时需要） | 运行 `camille`（锁 `frida==16.0.0`）复现同意隐私前 SDK 偷采 | 轨道 5 备选（无则用官方检测报告） | 可选 |

### B. 用户需要提供的项目材料与资料

1. **必供基础材料**：
   - App 源码根目录路径（uni-app 需含 `manifest.json`、`pages.json`、`androidPrivacy.json` 及页面代码）；
   - 目标发布平台：`App Store` / `应用宝` / `双端`；
   - 打包方式：`DCloud 云打包` / `本地离线原生打包` / `原生工程`。
2. **包体与线上资料（强烈建议备齐，缺项则跳过对应轨道）**：
   - 最新打出的 **`.ipa`（iOS）** 与 **`.apk`（Android）** 安装包路径（uni-app 云打包尤为关键，底座与原生插件真实权限仅体现在成品包内）；
   - **前几轮被拒原文、邮件或后台截图**（用于建立回归用例与起草申诉）；
   - **公网可访问的《隐私政策》与《用户协议》URL**；
   - **免验证码或固定验证码的审核测试账号与密码**（含权限说明与登录路径）；
   - **App Store Connect（可选）**：`asc` CLI 已登录态或导出的元数据 JSON（名称、副标题、简介、关键词、隐私标签、内购商品 ID、审核备注）；
   - **应用宝/国内资质资料（用于文字一致性核对）**：App ICP 备案号、软件著作权/电子版权名称、主体名称、行业特许资质（如涉及社交/医疗/金融/AI）；
   - **官方动态隐私检测报告（强烈推荐）**：由用户上传云打包 `.apk` 到 **DCloud 官方「uni隐私合规检测」** 或 **腾讯优测（UTest）隐私合规测试** 导出的 PDF/HTML/截图报告（用于轨道 5 精准回溯代码）。

---

## 阶段 1：环境探测与缺失仓库自动拉取安装

先执行只读探测脚本，禁止靠记忆猜测本机已装工具：

```bash
bash scripts/preflight-env.sh --check
```

脚本会检查工具根目录 `${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}` 以及系统 PATH 中的全部组件状态。

若检测到所需仓库或 CLI 未安装，列出缺失清单与安装方式；获用户授权后按需执行自动拉取与安装（可全装或按轨道选择）：

```bash
# 安装静态与包体扫描核心组（greenlight + asc + Apple 规则仓 + MobSF 镜像）
bash scripts/preflight-env.sh --install core

# 安装全角落 AI UI 巡检组（midscene + mobile-mcp）
bash scripts/preflight-env.sh --install ui

# 可选：安装本地动态隐私 Hook（camille，隔离 venv 锁定 frida==16.0.0）
bash scripts/preflight-env.sh --install camille

# 或一键拉取安装全部（不含 camille；加 --with-camille 包含）
bash scripts/preflight-env.sh --install all
```

选型依据、安装细节与已知淘汰坑（禁用 `mjmirza` 全局 Bash Hook、避开不支持 iOS 真机的 `Maestro`、macOS 停更的 `AppScan`、不支持云打包的 `PrivacySentry`）见 `references/repo-stack-and-install.md`。

---

## 阶段 2：多仓联合全量扫描（6 条轨道，遇错不停）

按顺序或并行执行所有条件具备的轨道，结果统一落盘到 `${WEICOZ_OUTPUT_ROOT:-./app-review-preflight-out}/<timestamp>/`。

### 轨道 1：uni-app / 源码与配置确定性静态审计（必跑）

运行内置零依赖脚本，一次扫全配置与代码红线（加 `--check-urls` 实测隐私协议外链连通性）：

```bash
python3 scripts/uniapp-static-audit.py \
  --project "<源码根目录>" \
  --platforms both \
  --check-urls \
  --out "<输出目录>/track1-uniapp-static.json"
```

同步读取业务代码补扫脚本未覆盖的语义项：
- **App Store 规则** → 读取 `references/checklist-appstore-cn.md`
- **应用宝规则** → 读取 `references/checklist-yingyongbao.md`

### 轨道 2：App Store 成品 `.ipa` 二进制离线硬检（有 `.ipa` 必跑）

同时利用两个高互补工具扫描云打包 `.ipa`（绕开 uni-app 缺本地 Xcode 工程的短板）：

```bash
# 1) RevylAI/greenlight 离线二进制与隐私清单扫描（不调用需登录云服务的 verify）
greenlight preflight "<源码根目录>" --ipa "<app.ipa>" --format json > "<输出目录>/track2-greenlight.json"

# 2) 若已拉取 devsemih/appstore-review-skill，运行其 ITMS 产物专项脚本补查
bash "${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}/appstore-review-skill/scripts/inspect-ios-build.sh" "<app.ipa>" > "<输出目录>/track2-itms.txt"
```

> **防误报提醒**：`greenlight` 截至 `v0.2.0` 存在已知源码正则误报（Issue `#30`：`loadSdk` 误报为 Google Ads/ATT），必须在阶段 3 经 Skeptic 反证。

### 轨道 3：APK + IPA 静态安全与权限基线（Docker 可用时必跑）

启动本地 MobSF 容器（仅绑定 `127.0.0.1:8000`），通过 REST API 上传 `.apk` 与 `.ipa` 获取 JSON 报告：

```bash
# 启动示例（若尚未运行）
docker run -d --name weicoz-mobsf -p 127.0.0.1:8000:8000 opensecurity/mobile-security-framework-mobsf:latest
```

重点提取以下字段并写入轨道 3 汇总（**注意：不得把 MobSF API Key 写入报告或日志**）：
- Android：`targetSdkVersion`、`minSdkVersion`、V1/V2/V3 签名状态、`.so` 是否包含完整 `arm64-v8a`、高危权限与 `exported` 组件、明文 HTTP 域名、嵌入第三方 SDK 清单；
- iOS：ATS 配置、私有/危险 API 线索、URL Schemes、硬编码密钥。

### 轨道 4：App Store 元数据 + 2026-10-16 新规 + 中国区规则审查（目标含 iOS 必跑）

1. 若 `asc` CLI 已认证，拉取线上真实元数据与审核信息：
   ```bash
   asc metadata pull --app "<APP_ID>" --output "<输出目录>/asc-metadata"
   asc validate --app "<APP_ID>"
   ```
2. 加载已拉取的 `${APP_REVIEW_TOOLS_DIR}/app-store-preflight-skills` 规则文件（重点加载匹配 App 类型的清单及 **`china_storefront.md`** 中国区 ICP 备案规则），结合 `references/checklist-appstore-cn.md` 逐项核对：
   - 审核测试账号是否免人工验证码可用；
   - 隐私营养标签与实际收集 SDK 是否一致；
   - 2026-10-16 新规（1.2 生成式 AI/UGC 举报拉黑、2.3.14 创意素材禁虚假折扣、2.5.19 禁隐藏开关、3.1.1(a) 支付外链）。

### 轨道 5：应用宝与国内隐私合规动态防线（目标含应用宝必跑）

1. **主路径（优先，对齐应用宝真实机审口径）**：
   - 检查用户是否已提供 **DCloud「uni隐私合规检测」** 或 **腾讯优测（UTest）** 报告；
   - 若已提供，逐条提取其中违规堆栈、SDK 名称与触发时机，映射回 uni-app `manifest.json`、`androidPrivacy.json`、三方原生插件与业务代码行号；
   - 若未提供，明确引导用户上传云打包 `.apk` 跑一次官方检测（并将「动态同意前零采集」标为 `unconfirmed`）。
2. **本地开源补位（用户备有 Root 安卓机/模拟器且已装 `camille` 时）**：
   - 使用隔离 venv 中的 `frida==16.0.0` 运行 `camille.py <包名> -ns -f <输出目录>/track5-camille.xls`，**冷启动后停留在隐私弹窗页 10 秒不点击同意**，捕获所有违规前置调用栈，再点击同意遍历核心功能。

### 轨道 6：双端全角落 AI 视觉 + 交互巡检（有真机/模拟器时必跑）

**执行策略（真机优先委派 `weicoz-pinky-phone`）**：
- **真机实测与交互巡检（Android / iPhone）**：若本机已挂载并连通 **`weicoz-pinky-phone`**（`preflight-env.sh --check` 显示 Pinky 就绪），**真机操作直接委派 `weicoz-pinky-phone`**（按其流程 `doctor` → `connect` → `phone_launch` → `phone_observe`/点按/截屏 → 结束后 `phone_release`），无需额外配置 `mobile-mcp`。遇到登录验证码、2FA、系统权限/支付确认页时，严格按 `weicoz-pinky-phone` 规则执行 `phone_handoff` 交用户接管。
- **无 Pinky 环境（纯开源回退）**：改用 **`mobile-next/mobile-mcp`** 操控双端真机/模拟器、清缓存重装与抓取 `logcat` / iOS 崩溃日志。
- **全角落纯视觉批量巡检（双端 + iPad 适配）**：配合 **`Midscene.js`（`@midscene/android` / `@midscene/ios`）** 对 uni-app WebView/nvue 混合页做纯视觉 `aiAssert` 并导出带红框标注的 HTML 回放报告；iOS 批量遍历优先在 **Xcode Simulator（iPhone + iPad Air）** 跑完以避开真机 WDA 签名折腾，真机仅做支付/第三方登录/系统弹窗终验。
- **单步必检视觉与行为断言（审核员黄金路径 + BFS 角落探索）**：
  1. 卸载重装冷启动：是否先弹隐私弹窗？「同意」与「拒绝」按钮是否同等显著？点击「拒绝」是否优雅退出/降级而非闪退？
  2. 隐私政策 / 用户协议外链点击：能否正常打开、正文是否包含 DCloud 框架声明与完整三方 SDK 清单？
  3. 游客态与登录路径：未登录能否浏览基础功能（5.1.1(v)）？含微信/QQ 登录时 iOS 是否同屏展示 Sign in with Apple（4.8）？测试账号能否一次登录？
  4. 敏感权限触发：触发相机/相册/定位前是否同步弹窗告知目的？拒绝非必要权限后是否仍可正常使用其他功能？
  5. 账号注销与个性化开关：设置页 4 步内能否直达「注销账号」与「关闭个性化推荐」？
  6. 支付与内购（如涉及）：iOS 虚拟商品是否走 Apple IAP 且带「恢复购买」按钮？是否无微信/支付宝虚拟商品外链？
  7. 全 Tab / 全二级页遍历：逐屏检查白屏、死链、无响应按钮、`TODO`/`测试`/`Lorem` 占位文案、刘海屏/灵动岛遮挡、**iPad 布局错位**（2.4.1）。
- **防崩溃提醒**：使用 `mobile-mcp` 时遵守大图节流，避免连续回传超高分辨率原图触发上下文膨胀（Issue `#140`）。

---

## 阶段 3：Skeptic 交叉反证与去重

生成最终报告前，必须对所有轨道汇总的候选问题逐条执行反证：
1. **核对源码/包体原文**：针对 `greenlight`、`MobSF` 或关键词扫出的每条告警，读取原始 `文件:行号` 或包体配置确认是否真问题（例如排除注释、构建脚本、`loadSdk` 误报）。
2. **跨轨道去重合并**：同一根因被多工具命中时（如 `manifest.json` 缺权限说明同时被轨道 1 与轨道 2 命中），合并为 1 条 Finding，在 `evidence` 中并列保留全部来源证据。
3. **强制保留未确认项**：跳过或无法自动验证的条款（如无 `.ipa` 跳过轨道 2、无真机跳过轨道 6、主观裁量条款 4.3），**不得删除**，必须写入 `unconfirmed` 区块并写清人工核验方法。

---

## 阶段 4：输出标准报告与提审配套件

严格按照 `references/report-schema.md` 生成以下产物并交用户审阅：
1. **`preflight-report.json`**：机器可读全量问题清单（含 `finding_id`、`platform`、`guideline_ref`、`status`、`severity`、`location`、`reason`、`evidence`、`remediation`）。
2. **`preflight-report.md`**：按 `blocker` → `likely` → `watch` → `unconfirmed` 分组的人可读全量报告，以及每个轨道的执行与验证状态表（工作与验证解耦）。
3. **提审辅助文案**（按需生成）：
   - **App Store Reviewer Notes 草稿**（说明测试账号、关键功能验证路径、合规整改点）；
   - **应用宝审核留言草稿**（说明原生 `template` 弹窗、权限同步告知与 SDK 声明位置）；
   - **历史拒审逐条回复草稿**（当用户提供了历史驳回记录时，可参考 `devsemih/appstore-review-skill` 格式逐条回应并提供整改截图位）。

## 完成判据

- 全部具备条件的扫描轨道均已跑完，未因首错提前中断；
- 每条 `confirmed` 发现均含具体原因、平台条款号、可核查证据与可执行修复动作；
- 未运行轨道与无法自动判定的条款均明确标 `未验证` / `未确认` 并写明原因与人工确认方法；
- 未擅自提交商店审核或修改未经授权的业务代码。
