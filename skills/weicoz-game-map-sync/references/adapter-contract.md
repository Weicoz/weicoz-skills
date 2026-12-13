# 新游戏适配器工程契约与接入规范

本参考规范如何在独立工程仓（`${WEICOZ_GAME_MAP_SYNC_HUB_DIR}`，兼容旧名 `${GAME_HUB_DIR}`）中接入任意单机游戏，使其无缝对接 `weicoz-game-map-sync` 的 6 阶段流水线与防抖自动化调度。

> 架构红线：`weicoz-skills` 仅保留本 Skill 编排文档与协议参考；具体解包脚本、规则真源、锚点标定表、单测夹具与状态缓存一律维护于独立工程仓 `${WEICOZ_GAME_MAP_SYNC_HUB_DIR}`。

---

## 1. 标准目录结构（`${WEICOZ_GAME_MAP_SYNC_HUB_DIR}`）

```text
${WEICOZ_GAME_MAP_SYNC_HUB_DIR}/
├── shared/                        # 跨游戏共享基础库
│   ├── safe_copy.*                # 只读隔离拷贝（含 SQLite -wal/-shm）、临时目录清理、SHA-256 指纹
│   ├── projection.*               # Tier 3 Delaunay / 锚点仿射投影、歧义比门禁、跨表零重叠校验
│   ├── gamersky_client.*          # <mapData> 发现、getMap、getLandmarkList、gsComment、限流写与强回读
│   ├── state_store.*              # state.json 原子落盘、防抖与失败冷却状态机
│   └── predicate_guard.*          # 单键谓词 Fail-Closed 校验器、strict is True 判定、NG+ 守卫
├── games/
│   └── <game-slug>/               # 单游戏适配器根目录（如 phantom-blade-zero、silksong）
│       ├── adapter.yaml           # 游戏元信息、引擎分类、存档环境变量模板、mapId、传送锚点术语
│       ├── cli.*                  # 统一 4 命令入口（unpack / analyze / precheck / sync）
│       ├── unpacker.*             # 阶段 1：引擎专用只读存档解包器
│       ├── mapper.*               # 阶段 3：Tier 1/2/3 确定性映射器与章节/周目硬守卫
│       ├── rules/
│       │   ├── tier1_unique.json  # 唯一装备/技能/关键道具/传送点/唯一 BOSS 精确映射表
│       │   ├── tier2_world.json   # 经实证的任务子进度与物理世界交互规则表
│       │   ├── tier3_anchors.json # 离线游戏资产坐标投影锚点与双门禁参数（按需）
│       │   └── missables.json     # 阶段 4：高危易错过声明式预警规则
│       ├── tests/
│       │   ├── test_mapper.*      # 正反例单测、未进章隔离、NG+ 降级、跨表零重叠、谓词 Fail-Closed
│       │   └── fixtures/          # 脱敏最小构造夹具（严禁入库个人真实存档或 SteamID）
│       └── COVERAGE.md            # 覆盖边界与留空申报单
└── state/                         # 运行态目录（必须加入 .gitignore，永不提交 Git）
    └── <game-slug>/
        ├── map_cache.json         # getMap + getLandmarkList 本地只读缓存
        ├── comments_cache.json    # gsComment 高赞评论摘要缓存
        └── state.json             # 指纹、上次同步时间、上次尝试与冷却记录
```

### `adapter.yaml` 最小元信息模板

```yaml
slug: "<game-slug>"
title: "<游戏官方简体中文名>"
engine: "ue5"                       # ue5 | unity | plain_json | sqlite
save_path_env: "WEICOZ_GAME_MAP_SYNC_SAVE_PATH" # 优先读取的存档路径环境变量（兼容旧名 SAVE_PATH）
save_path_hint: "${LOCALAPPDATA}/<GameName>/Saved/SaveGames/<Slot>.sav"
map_provider: "gamersky"
map_entry_url: "https://map.gamersky.com/..."
map_id: ""                          # 由 <mapData urlKey="..." mapId="..."> 自动发现后回填或动态读取
anchor_label: "传送点"               # 游戏官方传送点术语（如：铃铛 / 长椅/钟道 / 赐福；未点亮写 **（未点亮<anchor_label>：xxx）**）
debounce_minutes: 20                # 环境变量 WEICOZ_GAME_MAP_SYNC_DEBOUNCE_MIN 优先级高于本项
cooldown_minutes: 15                # 环境变量 WEICOZ_GAME_MAP_SYNC_COOLDOWN_MIN 优先级高于本项
```

> 参数优先级：`CLI 显式参数 > 环境变量（WEICOZ_GAME_MAP_SYNC_*，兼容旧名 GAME_HUB_DIR / SAVE_PATH） > adapter.yaml 默认值`。

---

## 2. 统一 CLI 接口契约（4 个标准子命令）

每个游戏适配器必须暴露以下 4 个标准子命令（推荐统一通过 `${WEICOZ_GAME_MAP_SYNC_HUB_DIR}` 根 CLI 路由，如 `game-sync <game-slug> <subcommand>`），并支持 `--json` 输出结构化结果。

### 2.1 `unpack`（阶段 1：只读隔离解包）

```bash
game-sync <slug> unpack --save "${WEICOZ_GAME_MAP_SYNC_SAVE_PATH}" --out "<readonly_snapshot.json>" [--json]
```

- **行为约束**：必须先将 `--save` 指向的文件/目录复制到独立临时目录再解包；源目录零写入、零锁文件；结束后删除临时副本。
- **标准输出字段**：`game_slug`、`engine`、`save_sha256`、`save_mtime_iso`、`cycle_count`、`explored_chapters`、`snapshot_path`。
- **退出码**：`0` 成功；`2` 存档路径不存在或不可读；`3` 存档魔数/解密/Schema 不兼容（Fail-Closed）。

### 2.2 `analyze`（阶段 3 + 4：离线零误标分析与易错过预警）

```bash
game-sync <slug> analyze --save "${WEICOZ_GAME_MAP_SYNC_SAVE_PATH}" --map-cache "<map_cache.json>" [--out "<report.json>"] [--dry-run] [--json]
```

- **行为约束**：纯离线只读，不启动浏览器、不发起任何写请求；强制执行 Tier 1/2/3 确定性映射、已探索章节门禁、`CycleCount == 0` 守卫、单键谓词 Fail-Closed 与跨表零重叠断言。
- **标准输出字段**：
  - `save_sha256`、`cycle_count`、`explored_chapters`
  - `computed_completed_ids`（全量实证已完成点位 ID）
  - `to_mark_ids`（相对 `map_cache` 已标基线的增量差集）
  - `missables`（含 `at_risk` / `safe` / `missed` / `advisory` 四态分组）
  - `skipped_unverified_categories`（按“宁漏不误”原则显式留空的分类列表）
  - `guard_violations`（非空时必须非零退出码 Fail-Closed，严禁产出 `to_mark_ids`）

### 2.3 `precheck`（阶段 6：零消耗防抖预检）

```bash
game-sync <slug> precheck --save "${WEICOZ_GAME_MAP_SYNC_SAVE_PATH}" --state "<state.json>" --debounce-min 20 --cooldown-min 15 --json
```

- **行为约束**：每 5 分钟由定时调度调用；采用两段式隔离检查——第一段仅对源存档执行轻量 `stat`（`mtime` + `size`）判变；第二段仅当元数据变化且需要核对内容指纹时，先将存档只读隔离拷贝至临时目录再计算 `SHA-256` 并立即清理副本，严格保持对运行中游戏存档目录零读锁，**0 浏览器进程、0 网络请求、0 LLM 调用**。
- **标准决策枚举（`decision`）**：
  - `NO_CHANGE`：存档指纹与 `state.json` 一致，直接静默结束；
  - `DEBOUNCING`：存档已变化，但距上次修改未满 `debounce_min`（默认 20 分钟），继续等待；
  - `COOLDOWN`：上次同步失败仍在 `cooldown_min`（默认 15 分钟）冷却期内，暂不重试；
  - `AUTH_PAUSED`：处于登录态失效挂起状态，等待用户恢复登录；
  - `READY_TO_SYNC`：存档已变化、静置满阈值且无冷却阻塞，允许触发 `sync --apply`；
  - `SAVE_MISSING`：目标存档路径不存在。

### 2.4 `sync`（阶段 5：增量写入 + 强回读闭环）

```bash
# 默认演练模式（0 远端写入，用于核验与红队审查）
game-sync <slug> sync --save "${WEICOZ_GAME_MAP_SYNC_SAVE_PATH}" --state "<state.json>" [--map-cache "<map_cache.json>"] [--refresh-map] --dry-run --json

# 显式放行真实增量写入（仅在单测 + 独立红队审查通过后启用）
game-sync <slug> sync --save "${WEICOZ_GAME_MAP_SYNC_SAVE_PATH}" --state "<state.json>" [--map-cache "<map_cache.json>"] [--refresh-map] --apply --concurrency 4 --interval-ms 80 --json
```

- **行为约束**：
  1. 默认 `--dry-run`；仅显式 `--apply` 才写电子地图；
  2. `map_cache.json` 默认读取 `${WEICOZ_GAME_MAP_SYNC_STATE_DIR}/<slug>/map_cache.json`；若文件缺失、超过缓存有效期或传入 `--refresh-map`，在分析前自动经 `getMap` + `getLandmarkList` 刷新只读缓存；
  3. 经已登录浏览器（如 `ego-browser`）并发 `<= 4`、间隔 `>= 80ms` 调用 `labelLandmark(yiWanCheng)`；
  4. 写完必调 `getLandmarkList` 全量回读并计算 `missingInMarked`；
  5. 无论成功或失败均关闭临时浏览器空间；
  6. 仅 `missingInMarked == []` 且零异常时原子更新 `state.json` 指纹；部分失败只记 `last_attempt_at` 与 `last_error`，绝不推进指纹。

---

## 3. 引擎分类解包模板

### 3.1 UE5（`PBZS` / `GVAS` `.sav`）

- **典型案例**：《影之刃零》（`phantom-blade-zero`，**已实机真档验证**）。
- **解包步骤**：
  1. 隔离复制 `.sav` 至临时目录；
  2. 检查文件头魔数：若为封装压缩容器（如 `PBZS` + Oodle/Zlib 块）先解压还原裸 `GVAS` 载荷；
  3. 解析 GVAS Header、CustomVersion 与 Property 树，提取 `NameProperty`、`BoolProperty`、`IntProperty`、`StructProperty`、`ArrayProperty` 与 `GameplayTagContainer`；
  4. 显式提取 `CycleCount`（或等效多周目字段）与已解锁传送锚点/章节访问记录作为全局硬守卫输入。

### 3.2 Unity（`BinaryFormatter` + `AES-ECB` `.dat` / JSON）

- **典型案例**：《空洞骑士：丝之歌》（`silksong`，**跨引擎参考适配器**：已完成线上地图目录对接与加密 `.dat` 仿真闭环验证，待真实 `user1.dat` 实机验证）。
- **解包步骤**：
  1. 隔离复制目标存档槽（如 `user1.dat`）至临时目录，绝不碰 `.bak` 写入锁；
  2. 剥离 Unity `BinaryFormatter` 封装头尾与 Base64 外壳；
  3. 使用对应公开算法参数执行 AES-ECB 解密与 PKCS7 填充校验，还原只读 JSON AST；
  4. 规范化导出 `playerData`（技能、装备、道具、主线开关、周目状态）与 `sceneData`（场景级 `persistentBoolItems`、`persistentIntItems`、可破坏物、长椅/钟道锚点）。

### 3.3 明文 JSON / SQLite

- **明文 JSON**：隔离拷贝后以 UTF-8 只读解析，先过必需顶层键 Schema 校验，再归一化为适配器内部模型。
- **SQLite（`.db` / `.sqlite`）**：**必须同时拷贝主文件及同前缀 `-wal`、`-shm` 文件**至隔离临时目录，使用只读 URI（`file:<tmp_db>?mode=ro`）打开查询，防止锁写运行中游戏数据库并完整读取未 checkpoint 的 WAL 事务（禁止在存在 `-wal` 时附加 `immutable=1`，否则 SQLite 会忽略 WAL 导致读到旧快照；仅确认不存在 `-wal` 文件时才可选 `immutable=1`）。

---

## 4. `missables.json` 声明式预警契约

```json
{
  "schema_version": "1.0",
  "game_slug": "<game-slug>",
  "items": [
    {
      "id": "missable-ch2-npc-quest",
      "title": "第二章某支线前置对话与唯一信物",
      "chapter": "第二章",
      "cutoff_description": "击败第二章关底 BOSS 进入世界态切换后永久消失",
      "risk_window_predicate": { "tag_true": "Chapter2_Entered" },
      "cutoff_passed_predicate": { "boss_defeated": "Boss_Ch2_Final" },
      "completed_predicate": { "item_owned": "KeyItem_QuestToken" },
      "severity": "missable",
      "related_landmark_ids": ["100234", "100235"],
      "verification_notes": "存档实证 + 游民高赞评论双源确认"
    }
  ]
}
```

**四态求值顺序（确定性、无歧义，避免第一章提前触发后章 `advisory`）**：
1. `completed_predicate` 为真 → **`safe`**；
2. 否则若 `cutoff_passed_predicate` 为真 → **`missed`**；
3. 否则若 `risk_window_predicate` 为真：
   - 若 `severity == "advisory"` → **`advisory`**；
   - 否则 → **`at_risk`**；
4. 其余尚未进入触发窗口 → **`safe`**。

---

## 5. 覆盖边界申报模板（`COVERAGE.md`）

每个适配器上线前必须在 `games/<game-slug>/COVERAGE.md` 诚实申报覆盖范围与主动留空边界，供红队审查与用户核对：

```markdown
# <游戏名> 电子地图覆盖边界申报

- 适配器版本：`x.y.z`
- 验证游戏版本 / 构建号：`<version>`
- 适用周目范围：一周目全量支持；NG+（`CycleCount > 0`）守恒类规则自动降级

## 已实证覆盖（零误标承诺）
| 点位大类 | 映射层级 | 存档真源字段 | 保护守卫 |
| :--- | :---: | :--- | :--- |
| 传送锚点（铃铛/长椅等） | Tier 1 | `<field>` | 唯一 ID 精确匹配 |
| 唯一 BOSS / 装备 / 技能 | Tier 1 | `<field>` | 实例唯一键 + 章节门禁 |
| 支线子进度 / 机关门 | Tier 2 | `<field>` | 严格 `is True` + 章节门禁 |
| 离线资产坐标投影点位 | Tier 3 | `<field>` | Delaunay/锚点 + 0 容差 + 歧义比 + 跨表零重叠 |

## 主动留空分类（宁漏不误）
| 点位大类 | 留空原因 | 用户处置建议 |
| :--- | :--- | :--- |
| 普通可堆叠素材 / 消耗品 | 存档无独立点位级拾取标志 | 手动标记或忽略 |
| 可重复刷新机制 / 随机掉落 | 无法区分来源与是否首清 | 手动标记 |

## 上线前门禁签核
- 离线单测命令与通过时间：`<cmd> / <YYYY-MM-DD>`
- 独立只读对抗式红队审查：`<通过结论 / P0=0, P1=0>`
```
