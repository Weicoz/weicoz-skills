---
name: weicoz-game-map-sync
version: 1.1.0
description: >-
  跨游戏通用的「单机游戏存档解析 × 电子地图自动同步 × 防遗漏预警 × 顺路攻略」薄编排入口。
  适用于任意单机游戏（UE5 PBZS/GVAS、Unity BinaryFormatter+AES-ECB .dat、明文 JSON/SQLite 等存档）对接游民星空等互动电子地图：
  执行只读隔离存档解包、自动发现 mapId 与高赞评论采集、零误标确定性三层映射、高危易错过前置预警、经登录态浏览器限流增量标完成与全量回读闭环、零消耗静默防抖定时同步，以及按章节与地图先后顺序生成带统一传送锚点的避坑攻略；同时规范新游戏适配器接入与上线前红队审查门禁。
  当用户提到“同步游戏存档到电子地图”“点亮游民地图已完成点位”“分析存档查漏补缺”“生成易错过预警”“按当前进度出顺路避坑攻略”“给新单机游戏接入电子地图同步”或排查误标/防抖定时同步问题时触发。
---

# 通用单机游戏存档 × 电子地图同步与顺路攻略（v1.1.0）

本 Skill 为**薄编排层**，仅沉淀跨游戏流程、决策树、零误标红线与接口契约；各游戏具体解包器、映射表、单测夹具与运行状态全部放在独立工程仓（`${WEICOZ_GAME_MAP_SYNC_HUB_DIR}`，兼容旧名 `${GAME_HUB_DIR}`），严禁把游戏专用重型脚本、真实存档或全量点位数据写入 `weicoz-skills`。完整人类手册见 [`README.md`](./README.md)。

## 0. 任务分型与参考路由

| 任务类型 | 核心执行路径 | 必读参考文档 |
| :--- | :--- | :--- |
| 日常同步与防遗漏分析 | 阶段 1 → 2 → 3 → 4 → 5 → 6 | [`references/gamersky-api.md`](./references/gamersky-api.md) |
| 静默定时防抖检查 | 阶段 6 本地 `precheck` → 达阈值再走阶段 1–5 | [`references/adapter-contract.md`](./references/adapter-contract.md) |
| 生成顺路避坑攻略 | 阶段 1 + 2（含高赞评论）+ 4 + 6 攻略输出 | [`references/gamersky-api.md`](./references/gamersky-api.md) |
| 接入新游戏 / 改映射规则 | 适配器开发 → 离线单测 → 独立只读红队审查 | [`references/adapter-contract.md`](./references/adapter-contract.md) + [`references/zero-false-mark-checklist.md`](./references/zero-false-mark-checklist.md) |
| 排查误标 / 上线前审计 | 对照 12 条铁律逐项核验 dry-run 差异与边界 | [`references/zero-false-mark-checklist.md`](./references/zero-false-mark-checklist.md) |

## 1. 核心 6 阶段标准工作流

### 阶段 1：只读存档探查与安全解包

1. **隔离复制再读**：先将目标存档复制到独立临时目录（如 `${TEMP}/game-map-sync-<slug>-<ts>`）再解析，绝不在运行中游戏存档目录直接读写、加锁或修改时间戳；SQLite 必须连同 `-wal`/`-shm` 一并拷贝至隔离临时目录，并以只读模式（`file:<tmp_db>?mode=ro`）打开，不得在存在 `-wal` 时附加 `immutable=1`（否则会忽略未合入 WAL 事务；仅确认无 `-wal` 时才可选 `immutable=1`）。
2. **按引擎选解包路线**：
   - **UE5（`PBZS` / `GVAS` `.sav`）**：校验文件魔数 → 剥离外层压缩容器（Oodle/Zlib）→ 解析 GVAS 属性树、`FName` 与 `GameplayTag`。
   - **Unity（`BinaryFormatter` + `AES-ECB` `.dat` / JSON）**：只读拷贝主档与备份档 → 剥离头尾/Base64 → 解密为只读 JSON AST，提取 `playerData` 与 `sceneData`。
   - **明文 JSON / SQLite**：直接只读校验 Schema 或只读查询导出标准化快照。
3. **清理临时副本**：解析完成后删除临时目录中的存档副本。

> **完成判据**：产出含源路径占位、修改时间、`SHA-256` 指纹、周目计数（`cycle_count`）与标准化只读快照的解包结果，源存档目录零写入。

### 阶段 2：互动地图发现与点位/评论采集

1. **自动发现 `mapId`**：从游民星空对应游戏互动地图页 HTML 内嵌 `<mapData urlKey="..." mapId="...">` 自动提取 `mapId` 与 `urlKey`，不靠记忆手填 ID。
2. **拉取全量点位基线**：调用 `getMap` 获取图层/楼层、区域分组、分类树与坐标边界，再调用 `getLandmarkList` 获取全量点位及当前账号已标完成基线（原始字段 `landmarks[].isUserLabeledYiWanCheng`）。
3. **采集高赞玩家评论**：调用 `gsComment` 接口并在 POST 请求体指定 `order: "tuiJian"` 拉取高赞评论，提取暗道入口、机关先后顺序、触发前提与版本 BUG 提示，用于阶段 4 双源核验与阶段 6 攻略避坑。

完整协议、参数与限流规范见 [`references/gamersky-api.md`](./references/gamersky-api.md)。

> **完成判据**：本地缓存全量点位与当前已标基线，并获得目标区域未拿点位的高赞评论摘要。

### 阶段 3：绝对零误标确定性映射（双门禁分层 + 硬守卫）

核心原则：**宁漏不误（Zero False-Positive First）**。未经过存档前后实证的普通可堆叠材料、商店可重复买道具、可复用机制或无独立持久标志的点位一律留空，并在适配器 `COVERAGE.md` 中公开申报边界。

| 分层 | 映射对象 | 强制判定标准 |
| :--- | :--- | :--- |
| **Tier 1** | 唯一资产 / ID 精确匹配 | 唯一装备、技能、法术、关键道具、已激活传送点、已击杀唯一 BOSS、已消费唯一钥匙；按唯一 ID 或唯一实例键精确匹配 |
| **Tier 2** | 任务子进度与物理世界交互 | 经真档实证顺序的 `GlobalTags` / `Branch` / `DoorOpen` / `Broken` / `Triggered` 严格判定 `is True`（或显式成功终态值）；严禁把 `QC_Started`、首次 NPC 对话、中途分支或任务失败/锁死 tag 当完成 |
| **Tier 3** | 离线游戏资产坐标投影双门禁 | 同时过**空间门禁**（Delaunay 三角剖分或标定锚点映射 + 距离阈值）与**属性门禁**（语义类型匹配 + 精确数值 0 容差 + 次近/最近歧义比门禁 + 跨表零重叠）；任一不达标即丢弃 |

**三道全局硬守卫（缺一不可）**：
- **已探索章节/场景硬门禁**：依据存档已访问章节/场景或已激活锚点构建白名单，未进入的章节一律短路拦截，阻断跨章前缀或共享资产泄漏。
- **一周目守卫（`CycleCount == 0`）**：涉及跨周目继承字段（如 `MaxAmount`、全局图鉴或守恒总量计数）在 `CycleCount > 0`（NG+）时自动降级禁用。
- **单键谓词 Fail-Closed**：规则谓词仅允许显式声明的单键或明确逻辑结构；遇未知键、多键混写或类型异常立即报错终止，绝不静默忽略或宽松真值强转。

12 条完整零误标铁律与红队反例见 [`references/zero-false-mark-checklist.md`](./references/zero-false-mark-checklist.md)。

> **完成判据**：生成确定性待标增量集合 `to_mark`、留空豁免清单与覆盖统计，且所有硬守卫零告警。

### 阶段 4：易错过预警与双源核验

1. 将推进主线、击杀关键 BOSS 或切换世界态后可能永久消失/锁死的点位抽象为声明式 `missables.json`。
2. 基于实档进度把每个条目精确归入四态之一：
   - **`at_risk`**：已进入高危窗口，推进下一主线/节点前必须优先处理；
   - **`safe`**：目标已完成，或尚未进入不可逆触发窗口；
   - **`missed`**：存档证实截止触发点已过且目标未获得；
   - **`advisory`**：非永久错过，但影响支线奖励、隐藏路线或前置体验的强建议提示。
3. 结合阶段 2 高赞评论（`gsComment`）交叉核验触发条件与截止点；存档证据与评论存在分歧时并列注明，禁止以未核实传言覆盖存档事实。

> **完成判据**：输出四态分级清晰的防遗漏预警表，每条 `at_risk` 均标明截止触发条件、关联点位 ID 与核验依据。

### 阶段 5：增量同步与强回读闭环

1. **严格增量写入**：仅计算差集 `to_mark = computed_completed - remote_already_marked`；默认只增标完成态（`labelLandmark` → `yiWanCheng`），取消标红（`cancelLabelLandmark`）仅在人工显式纠偏或回滚时经用户确认触发。
2. **登录态浏览器限流执行**：经本机已登录浏览器（如 `ego-browser`）同源发起写请求，并发 `<= 4`、单请求间隔 `>= 80ms`。遇到登录失效、验证码或风控拦截立刻中止并交用户手动接管，严禁绕过或导出明文 Cookie。
3. **全量回读强核验**：写入结束后必须重新调用 `getLandmarkList` 拉取远端最新状态，校验 `missingInMarked = to_mark - actual_remote_marked == []`。
4. **收尾与原子推进状态**：关闭本次同步临时打开的浏览器标签页/独立窗口空间；仅在 `missingInMarked == []` 且零部分失败时，以临时文件原子替换写入本地 `state.json` 推进存档指纹。**出现任何部分失败或回读缺漏时，绝不推进指纹**。

协议细节见 [`references/gamersky-api.md`](./references/gamersky-api.md)。

> **完成判据**：`missingInMarked == []`、临时浏览器空间已关闭、`state.json` 已原子更新并记录本次增量数量与指纹。

### 阶段 6：零消耗静默防抖自动化 + 按地图顺序攻略交付

#### 6.1 零消耗静默防抖定时同步
- **每 5 分钟本地只读预检**：定时调用适配器 `precheck`，采用两段式隔离检查——先对源存档执行轻量 `stat`（`mtime` + 文件大小）判变，仅当元数据变化且需要核对指纹时，先将存档只读隔离拷贝至临时目录再计算 `SHA-256` 并立即清理副本，全程不直接读锁原存档目录，**0 浏览器启动、0 网络写请求、0 LLM 消耗**。
- **20 分钟静默防抖阈值**：检测到存档变化后，仅当距上次存盘已静置满 `20` 分钟（可通过 `${WEICOZ_GAME_MAP_SYNC_DEBOUNCE_MIN}` 覆盖 `adapter.yaml` 配置）才触发阶段 1–5 静默同步，避免游玩途中频繁自动存档引发无效抖动。
- **失败重试冷却**：同步失败记录 `last_attempt_at`，冷却期内（默认 `15` 分钟，`${WEICOZ_GAME_MAP_SYNC_COOLDOWN_MIN}` 优先于 `adapter.yaml`）不连发重试；认证失效单次提醒后挂起等待登录恢复。

#### 6.2 按地图顺序输出顺路避坑攻略
- **推进顺序**：严格按 **「章节 → 地图先后顺序」** 编排，合并同区域未拿重要收集、支线触发与 `at_risk` 高危易错过项，减少折返，并融入高赞评论中的暗道、机关与避坑提醒。
- **传送锚点唯一加粗格式（强规范）**：
  - 每条行动步骤必须明确写出最近的传送锚点，并按 `adapter.yaml` 定义的官方 `anchor_label`（锚点术语）使用统一加粗括号格式：
    - 已点亮锚点：`**（<锚点术语>：xxx）**`（如 `**（铃铛：xxx）**` / `**（长椅/钟道：xxx）**` / `**（传送点：xxx）**`）
    - 未点亮锚点：`**（未点亮<锚点术语>：xxx）**`（如 `**（未点亮铃铛：xxx）**` / `**（未点亮长椅：xxx）**` / `**（未点亮传送点：xxx）**`，并注明从最近已点亮锚点前往的路线）
  - **正文中除传送锚点外，普通地名、道具名、NPC 名、BOSS 名一律不加粗**，保证扫读时一眼锁定传送落点。
- **攻略配图双证据（地图截图必带）**：攻略条目除电子地图点位直链外，必须同时给出：①**对应位置的地图定位截图（必带，源站无图点位也不得省略）**——可用局部截图，但必须清晰、方便用户在整张地图中定位（推荐「区域总览小图标出放大框 + 局部放大图标出目标高亮环、目标名标签与最近传送锚点参考」合成图，底图自带地名/锚点标注）；②**点位内的实图/原图**——取自 `getLandmark` 详情 `landmarkMetas[].imageUrl`（`tiny_` 前缀换 `origin_` 取原图）与详情正文图，源站确无点位图时显式注明「点位详情暂无配图」。
  - 配图与注入优先由工程仓**确定性脚本**拉取合成、幂等写入并落盘缓存图片（校验图片文件真实存在且非空），严禁 LLM 凭空手写图片 URL 或漏掉地图截图。

> **完成判据**：攻略严格遵循章节与地图先后顺序、`at_risk` 优先前置，全篇传送锚点格式零混用，且每个 actionable 点位条目均带可打开的地图定位截图与点位图（或明确的源站无图说明）。

## 2. 环境变量与零硬编码约定

所有路径与参数通过环境变量或占位符注入（空模板维护于仓库根 [`.env.example`](../../.env.example)），**配置优先级：`CLI 显式参数 > 环境变量 > adapter.yaml 默认值`**：

| 环境变量 | 用途 | 默认/占位与兼容说明 |
| :--- | :--- | :--- |
| `WEICOZ_GAME_MAP_SYNC_HUB_DIR` | 独立游戏同步工程仓根目录 | 必填，存放各游戏适配器、共享库与单测（兼容旧名 `GAME_HUB_DIR`） |
| `WEICOZ_GAME_MAP_SYNC_SAVE_PATH` | 当前游戏存档文件或目录路径 | 可引用 `${LOCALAPPDATA}` / `${APPDATA}` / `${HOME}`（兼容旧名 `SAVE_PATH`） |
| `WEICOZ_GAME_MAP_SYNC_GAME` | 当前目标游戏 slug | 如 `phantom-blade-zero`、`silksong` |
| `WEICOZ_GAME_MAP_SYNC_STATE_DIR` | 本地 `state.json` 与只读缓存目录 | 默认 `${WEICOZ_GAME_MAP_SYNC_HUB_DIR}/state` |
| `WEICOZ_GAME_MAP_SYNC_DEBOUNCE_MIN` | 存盘静置防抖分钟数 | 默认 `20`（高于 `adapter.yaml` 的 `debounce_minutes`） |
| `WEICOZ_GAME_MAP_SYNC_COOLDOWN_MIN` | 失败重试冷却分钟数 | 默认 `15`（高于 `adapter.yaml` 的 `cooldown_minutes`） |

严禁在任何文档、脚本、规则表或测试用例中写入个人 SteamID、游民 UID、明文 Cookie、私有 IP/端口或宿主机绝对用户路径。

## 3. 新游戏接入标准与参考案例

接入新游戏时，必须先读 [`references/adapter-contract.md`](./references/adapter-contract.md)，在 `${WEICOZ_GAME_MAP_SYNC_HUB_DIR}/games/<game-slug>/` 下按统一目录结构与 4 命令 CLI 契约（`unpack` / `analyze` / `precheck` / `sync`）实现并提交 `COVERAGE.md`。

**参考案例与当前验证状态**：
- **《影之刃零》（`phantom-blade-zero`，已实机真档验证）**：UE5（`PBZS`/`GVAS`）存档解包、Tier 1/2/3 三层映射含世界交互 tag 与已探索章节硬门禁、传送锚点使用 `**（铃铛：xxx）**` / `**（未点亮铃铛：xxx）**`。
- **《空洞骑士：丝之歌》（`silksong`，跨引擎参考适配器）**：已完成线上地图目录对接与加密 `.dat` 仿真闭环验证，**待真实 `user1.dat` 实机验证**；采用 Unity（`BinaryFormatter` + `AES-ECB` `.dat`）存档解密、`playerData`/`sceneData` 映射与易错过预警，传送锚点使用 `**（长椅/钟道：xxx）**` / `**（未点亮长椅/钟道：xxx）**`。

## 4. 强制质量门禁（首次写入电子地图前必过）

任何新游戏适配器上线，或既有映射规则、坐标投影、守卫逻辑发生改动，在**首次写入真实电子地图前**必须依次通过两道门禁：

1. **离线自动化单测全绿**：覆盖 Tier 1/2/3 正反例（含 `QC_Started`、任务失败 tag、共享 BOSS 原型、多键谓词拦截）、未进入章节隔离、`CycleCount > 0` NG+ 降级与跨表零重叠断言。
2. **独立只读对抗式红队审查通过**：派独立只读审查者对照 [`references/zero-false-mark-checklist.md`](./references/zero-false-mark-checklist.md) 12 条铁律审查代码、规则、`COVERAGE.md` 与真档 `--dry-run` 差异报告；所有 P0/P1 误标风险归零后才可解除 `--dry-run` 执行写入。

## 5. 不可违背红线

1. **永远隔离只读**：先复制存档至临时目录再解析，绝不直连读写或锁定运行中游戏存档目录。
2. **宁漏不误零误标**：未实证的普通可堆叠材料与可复用机制一律留空；严禁把 `QC_Started`、首次对话或任务失败 tag 标为已完成。
3. **未过双门禁禁写地图**：未通过离线单测与独立只读对抗式红队审查的新映射或规则改动，严禁向电子地图发起真实写入。
4. **强回读才推进指纹**：写入后必跑 `getLandmarkList` 全量回读验证 `missingInMarked == []` 并关闭临时浏览器空间；部分失败绝不更新 `state.json`。
5. **严禁绕过登录与风控**：登录失效、验证码或风控弹窗立刻中止并交用户接管，绝不导出或硬编码 Cookie/UID。
6. **锚点唯一加粗规范**：攻略按「章节 → 地图先后顺序」输出，全篇仅对传送锚点使用加粗括号格式，不加粗普通地名、道具或 BOSS。
7. **绝对开源脱敏**：代码、规则、日志与文档零个人 SteamID、零游民 UID、零 Cookie、零私有 IP/端口、零本机绝对用户路径。
