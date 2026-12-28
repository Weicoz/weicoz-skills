# weicoz-game-map-sync：通用单机游戏存档 × 电子地图同步与顺路攻略（v1.1.0）

面向人类玩家与维护者的完整手册（Agent 精炼编排入口见 [`SKILL.md`](./SKILL.md)）。

本 Skill 遵循 **「薄 Skill 编排 + 独立工程仓实现」** 架构：本仓库仅维护跨游戏通用工作流、游民地图协议契约、适配器标准与 12 条零误标红队清单；各游戏的存档解包器、确定性映射规则、离线单测与运行态状态全部放在独立工程仓（`${WEICOZ_GAME_MAP_SYNC_HUB_DIR}`，兼容旧名 `${GAME_HUB_DIR}`）中维护。

---

## 一、架构与仓间分工

```text
┌──────────────────────────────────────────────────────────┐
│  weicoz-skills / skills/weicoz-game-map-sync             │
│  - SKILL.md                          (6 阶段编排与红线)   │
│  - references/gamersky-api.md        (游民地图与评论协议) │
│  - references/adapter-contract.md    (新游戏适配器契约)   │
│  - references/zero-false-mark-checklist.md (12 条铁律)   │
└────────────────────────────┬─────────────────────────────┘
                             │ 按契约编排 CLI 与审查门禁
                             ▼
┌──────────────────────────────────────────────────────────┐
│  ${WEICOZ_GAME_MAP_SYNC_HUB_DIR} (独立游戏同步工程仓，零入库于本仓) │
│  - shared/        : 只读隔离拷贝、指纹、投影、回读、状态机  │
│  - games/<slug>/  : unpack / analyze / precheck / sync   │
│  - state/         : 本地 state.json 与地图只读缓存        │
└──────────────┬─────────────────────────────┬─────────────┘
               ▼                             ▼
┌────────────────────────────┐  ┌──────────────────────────┐
│ 本地游戏存档（严格只读拷贝） │  │ 游民星空互动地图           │
│ - UE5 PBZS / GVAS (.sav)   │  │ - 只读：getMap/Landmark  │
│ - Unity AES-ECB (.dat)     │  │ - 评论：gsComment 避坑    │
│ - Plain JSON / SQLite      │  │ - 写：ego-browser 限流同步│
└────────────────────────────┘  └──────────────────────────┘
```

---

## 二、核心 6 阶段流水线

1. **只读存档探查与安全解包**：先复制到临时目录再解析，不锁不写运行中游戏目录；按引擎路由（UE5 / Unity / JSON / SQLite）。
2. **互动地图发现与点位/评论采集**：从 `<mapData urlKey="..." mapId="...">` 自动提取 `mapId`，经 `getMap` / `getLandmarkList` 拉全量点位，并用 `gsComment`（POST body `order: "tuiJian"`）拉高赞玩家评论辅助避坑。
3. **绝对零误标确定性映射**：Tier 1 唯一资产精确匹配 → Tier 2 经实证的任务/物理交互键（严禁把 `QC_Started` / 失败 tag 当完成）→ Tier 3 离线坐标投影双门禁（Delaunay/锚点 + 语义/精确数值 0 容差 + 歧义比门禁 + 跨表零重叠）；叠加已探索章节门禁、`CycleCount == 0` 一周目守卫与单键谓词 Fail-Closed。
4. **易错过预警与双源核验**：声明式 `missables.json` 输出 `at_risk` / `safe` / `missed` / `advisory` 四态，结合存档事实与高赞评论交叉核验。
5. **增量同步与强回读闭环**：经已登录浏览器（如 `ego-browser`）并发 `<= 4`、间隔 `>= 80ms` 调用 `labelLandmark(yiWanCheng)`，结束后全量回读 `getLandmarkList` 校验 `missingInMarked == []` 并关闭临时浏览器空间，仅完全成功才原子推进 `state.json`。
6. **零消耗静默防抖自动化 + 按地图顺序攻略**：每 5 分钟两段式本地只读 `precheck`（先 `stat` 判变，需核对哈希时先隔离拷贝再算 `SHA-256`），距上次存盘静置满 20 分钟自动同步（失败带冷却防连发）；攻略按「章节 → 地图先后顺序」编排，且仅对传送锚点按游戏官方 `anchor_label` 使用加粗括号格式（如 `**（铃铛：xxx）**` / `**（未点亮铃铛：xxx）**`、`**（长椅/钟道：xxx）**` / `**（未点亮长椅/钟道：xxx）**`）；每条攻略除点位链接外须带地图定位截图（必带、清晰可定位）与点位详情实图（源站无图时明示），由确定性脚本幂等生成注入。

---

## 三、环境变量配置（零硬编码）

变量模板同步维护于仓库根 [`.env.example`](../../.env.example)，本地私有值仅配置于个人环境变量文件（如 `~/.zshrc` 或本机环境变量），绝不入库；**优先级：`CLI 参数 > 环境变量 > adapter.yaml 默认值`**：

| 环境变量 | 说明 | 默认/示例占位与兼容说明 |
| :--- | :--- | :--- |
| `WEICOZ_GAME_MAP_SYNC_HUB_DIR` | 独立游戏同步工程仓路径 | `${HOME}/dev/game-map-hub`（兼容旧名 `GAME_HUB_DIR`） |
| `WEICOZ_GAME_MAP_SYNC_SAVE_PATH` | 当前游戏存档文件或目录路径 | `${LOCALAPPDATA}/<Game>/Saved/SaveGames`（兼容旧名 `SAVE_PATH`） |
| `WEICOZ_GAME_MAP_SYNC_GAME` | 默认游戏 slug | `phantom-blade-zero` / `silksong` |
| `WEICOZ_GAME_MAP_SYNC_STATE_DIR` | 本地状态与缓存目录 | 默认 `${WEICOZ_GAME_MAP_SYNC_HUB_DIR}/state` |
| `WEICOZ_GAME_MAP_SYNC_DEBOUNCE_MIN` | 存盘静置防抖阈值（分钟） | `20`（高于 `adapter.yaml` 配置） |
| `WEICOZ_GAME_MAP_SYNC_COOLDOWN_MIN` | 同步失败重试冷却（分钟） | `15`（高于 `adapter.yaml` 配置） |

---

## 四、参考案例与验证状态

| 游戏 | 验证状态 | 引擎与存档形态 | 映射特点 | 传送锚点规范 |
| :--- | :--- | :--- | :--- | :--- |
| 《影之刃零》（`phantom-blade-zero`） | **已实机真档验证** | UE5（`PBZS` / `GVAS` `.sav`） | 三层确定性映射、世界交互 `GlobalTags`、已探索章节硬门禁与一周目守卫 | `**（铃铛：xxx）**` / `**（未点亮铃铛：xxx）**` |
| 《空洞骑士：丝之歌》（`silksong`） | **跨引擎参考适配器**（已完成线上地图目录对接与加密 `.dat` 仿真闭环验证，待真实 `user1.dat` 实机验证） | Unity（`BinaryFormatter` + `AES-ECB` `.dat`） | `playerData` / `sceneData` 持久化字段映射、防遗漏预警与评论交叉核验 | `**（长椅/钟道：xxx）**` / `**（未点亮长椅/钟道：xxx）**` |

---

## 五、上线前质量门禁与本地验证

新游戏接入或映射规则变更在**首次写入真实电子地图前**必须满足：
1. 独立工程仓离线单测全绿（正反例、未进章隔离、NG+ 降级、跨表零重叠）。
2. 独立只读对抗式红队审查逐项通过 [`references/zero-false-mark-checklist.md`](./references/zero-false-mark-checklist.md) 的 12 条铁律，P0/P1 清零。

本仓库结构与开源隐私校验命令：

```bash
bash scripts/validate-skills.sh --no-links
```
