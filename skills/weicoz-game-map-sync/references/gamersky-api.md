# 游民星空互动地图只读与增量同步协议参考

本参考定义 `weicoz-game-map-sync` 阶段 2（发现与采集）与阶段 5（增量同步与强回读闭环）对接游民星空互动电子地图的实测 HTTP 端点、必填请求体字段、响应解析路径、鉴权边界与限流护栏。

> 严格开源原则：严禁在任何配置、日志、代码或文档中硬编码个人游民 UID（`userId`）、明文 Cookie、登录 Token 或私有代理地址。

---

## 1. 地图发现协议（`<mapData>` 自动提取）

新游戏接入或首次同步前，不得凭经验硬编码猜测 `mapId`，统一通过目标游戏的游民互动地图公开页自动发现：

1. 请求或使用浏览器打开游戏对应的游民互动地图公开页（如 `https://map.gamersky.com/...` 或 `https://www.gamersky.com/tools/map/...`）。
2. 从页面 HTML 源码中解析实测内嵌节点 **`<mapData urlKey="..." mapId="...">`**，提取以下页面级发现字段并缓存至 `${WEICOZ_GAME_MAP_SYNC_STATE_DIR}/<slug>/map_meta.json`：
   - `urlKey`：地图页面路径键；
   - `mapId`：地图整数标识（对应后续接口请求体中的 `gameMapId`）。
3. 地图的图层/楼层列表（`layers`/`floors`）、区域/章节分组、标点分类树及底图坐标边界（`coordinateSystem`）**不属于 `<mapData>`**，统一由下文 `getMap` 接口响应获取并合并缓存。
4. 若页面缺失 `<mapData urlKey="..." mapId="...">` 或属性结构变更，立即 Fail-Closed 报错提示检查页面改版，禁止回退到猜测 ID。

---

## 2. 只读数据采集接口（实测端点与字段契约）

### 2.1 `getMap`（地图图层、分类树与坐标边界）

- **端点**：`POST https://mapapi.gamersky.com/map/getMap`
- **请求体（JSON）**：
  ```json
  {
    "gameMapId": 12345
  }
  ```
- **核心响应解析路径**：
  - 标点分类树：`map.landmarkCatalogGroups[*].landmarkCatalogs[*]`（提取各分类 `id`、名称与图标映射）；
  - 图层、楼层、区域分组与底图坐标边界（`layers` / `floors` / `coordinateSystem`）：从 `map` 响应体提取并落盘缓存，供 Tier 3 离线坐标投影标定与章节映射使用；
  - 底图瓦片与渲染参数（用于离线拼接地图定位截图）：`map.mapTileUrlsRoot`（含 `{z}/{x}_{y}` 占位符模板）、`map.mapTileZoomMin`、`map.mapTileZoomMax`、`map.mapTileSize`（为 0 时按 256）、`map.mapDefaultZoom`、`map.regionName` / `map.name`。前端为 Mapbox GL 栅格源时，点位 `(x, y)` 直接作为经度/纬度，按标准 Web Mercator 换算全局像素：`wx = (x+180)/360 * 2^z * tileSize`，`wy = (1 - asinh(tan(rad(y)))/pi)/2 * 2^z * tileSize`，瓦片号 `tx = floor(wx/tileSize), ty = floor(wy/tileSize)`。
- **调用策略**：本地只读缓存；当游戏大版本更新或缓存过期时重新拉取并核对分类 ID 变更。

### 2.2 `getLandmarkList`（全量点位与远端已标基线）

- **端点**：`POST https://mapapi.gamersky.com/landmark/getLandmarkList`
- **请求体（JSON）**：
  ```json
  {
    "gameMapId": 12345,
    "keyword": null,
    "catalogIdsSelected": [],
    "userLabelTypeName": null,
    "userId": "<runtime_uid_from_logged_in_session>",
    "isConditionNoneEnable": false
  }
  ```
  - `userId` 必须在运行时从本机已登录浏览器会话上下文动态读取，严禁写入配置文件或 Git。
  - `catalogIdsSelected` 传全部分类 ID 或按需筛选列表（依据游戏地图实际要求与 `getMap` 分类树构造）。
- **核心响应解析路径**：
  - 点位列表：`landmarks[*]`，至少保留 `id`（`landmarkId`）、名称、所属分类、所属图层/区域、平面坐标 `(x, y)` 与说明；
  - **原始已标完成字段**：**`landmarks[].isUserLabeledYiWanCheng`**（布尔值）。本地适配器如需输出归一化字段（如 `isMarked` / `markStatus`），必须以 `isUserLabeledYiWanCheng === true` 为唯一真源，严禁混淆原始响应字段名与内部归一化字段名。
- **双重用途**：
  1. **阶段 2 基线采集**：拉取全量点位定义与 `remote_already_marked` 基线；
  2. **阶段 5 写后强回读核验**：批量写入结束后必重调全量 `getLandmarkList`，以最新 `landmarks[].isUserLabeledYiWanCheng === true` 校验所有目标点位已真实落库。

### 2.3 `gsComment`（高赞玩家评论采集）

- **端点**：`POST https://router.gamersky.com/@/gsComment/comment/list/6.0.0/0/PC`
- **请求体（JSON，注意 `order: "tuiJian"` 为请求体字段而非 URL query 参数）**：
  ```json
  {
    "commentContentType": "gameMap",
    "commentContentSubType": "<gameId>",
    "contentId": "<landmarkId>",
    "order": "tuiJian",
    "pageIndex": 1,
    "pageSize": 10
  }
  ```
- **核心响应解析路径**：
  - 评论正文：`listElements[].commentInfo.contentInHtml`（清洗 HTML 标签后归档摘要）；
  - 点赞数：`listElements[].commentInfo.praisesCountCaption`（按高赞筛选 Top N，默认单点位前 5–10 条，避免无谓抓取）。
- **采信边界**：
  - 评论仅用于**走法纠偏、隐藏入口提示、阶段 4 易错过双源核验与 BUG 预警**；
  - 严禁把玩家评论单独作为阶段 3 标完成（`yiWanCheng`）的确定性依据；
  - 评论之间或评论与当前游戏版本冲突时，在输出中标注日期与“存在分歧”。

### 2.4 `getLandmark`（点位详情与点位原图，攻略配图用）

- **端点**：`POST https://mapapi.gamersky.com/landmark/getLandmark`
- **请求体（JSON）**：`{"landmarkId": 987654}`
- **核心响应解析路径**：
  - 点位说明与坐标：`landmark.description`（HTML，可能含 `<img>` 实机图）、`landmark.x`、`landmark.y`；
  - 点位内实图/原图：`landmark.landmarkMetas[*].imageUrl`（形如 `//img1b.gamersky.com/.../tiny_<uid>_<id>.jpg`）。规范化：补 `https:`，将路径中 `/tiny_` 替换为 `/origin_` 下载原图，原图 404 时回退原缩略图 URL；视频封面 `landmark.landmarkMetaVideoCoverImageUrl` 可作补充。
  - 部分点位详情本身无配图（`landmarkMetas` 为空且 `description` 无 `<img>`），此时攻略中仍必须提供地图定位截图并明示「点位详情暂无配图」。
- **限流与缓存**：`mapapi.gamersky.com` 高频串行请求偶发 `SSL EOF`，建议串行间隔 `>= 0.25s`、失败指数退避重试（最多 4–5 次）并做本地 JSON 与瓦片磁盘缓存；写接口仍需走第 3 节登录态浏览器通道。

---

## 3. 写接口协议（增量标完成与人工纠偏）

### 3.1 `labelLandmark`（标记完成）

- **端点**：`POST https://mapapi.gamersky.com/userLandmarkLabel/labelLandmark`
- **请求体（JSON）与凭证模式**：
  ```json
  {
    "landmarkId": 987654,
    "labelTypeName": "yiWanCheng",
    "userId": "<runtime_uid_from_logged_in_session>"
  }
  ```
  - 浏览器 `fetch` 必须显式携带 **`credentials: "include"`** 与 `Content-Type: application/json`。
- **增量差集原则**：
  ```text
  to_mark = sorted(set(computed_completed) - set(remote_already_marked))
  ```
  - 仅提交 `to_mark` 中的点位；若 `to_mark` 为空，跳过全部写请求直接进入收尾；严禁对已标记点位全量重放。

### 3.2 `cancelLabelLandmark`（取消标记，默认禁用）

- **端点**：`POST https://mapapi.gamersky.com/userLandmarkLabel/cancelLabelLandmark`
- **请求体（JSON）**：与 `labelLandmark` 同构（`{"landmarkId": <int>, "labelTypeName": "yiWanCheng", "userId": <uid>}`），`credentials: "include"`。
- **使用前提**：默认自动同步链路**绝不调用** `cancelLabelLandmark`（防止多档切换、回档或临时读错档清掉用户手动标记）；仅在误标按 ID 白名单回滚或用户显式确认重置差集时启用。

---

## 4. 登录态与浏览器执行通道

- **执行通道**：复用本机用户已登录游民账号的真实浏览器会话（优先 `ego-browser`），在同源地图页上下文执行带 `credentials: "include"` 的 `fetch`，由浏览器自然携带会话 Cookie 与同源请求头。
- **零凭据泄漏**：禁止提取、打印、缓存或落盘原始 Cookie 字符串、认证 Token 或个人 `userId`。
- **认证与风控中断**：
  - 检测到未登录响应码、401/403 鉴权失败、登录跳转、滑块/图形验证码或风控弹窗时，**立即停止后续写入**；
  - 明确向用户报告「认证/风控阻塞」与已完成/未完成进度，交由用户在浏览器手动恢复登录后重跑；
  - 严禁绕过登录态检查或自动化破解验证码。

---

## 5. 并发限流、容错与强回读闭环契约

| 控制项 | 强制下限 / 阈值 | 说明 |
| :--- | :--- | :--- |
| 并发数 | `<= 4` | 控制同时在途的 `labelLandmark` 请求数，防止触发平台限流 |
| 请求间隔 | `>= 80ms` | 每次请求发包之间保留最小节流间隔，大批量时可适度放大 |
| 瞬时故障重试 | `<= 2` 次（指数退避） | 仅针对网络超时或 5xx 瞬时异常；遇到 401/403/429/验证码立刻熔断不重试 |
| 写后全量回读 | **强制必跑** | 全部写请求结束后重调 `getLandmarkList`，绝不以单个写接口 HTTP 200 替代结果验证 |
| 临时浏览器清理 | **强制必做** | 同步完毕（无论成功或中止）均关闭本次临时打开的标签页/隔离窗口空间，不残留后台页 |

### 强回读验收判定与原子指纹推进

```text
actual_remote_marked = {
  item["id"]
  for item in getLandmarkList()["landmarks"]
  if item.get("isUserLabeledYiWanCheng") is True
}
missingInMarked = sorted(set(to_mark) - actual_remote_marked)
```

1. **仅当 `missingInMarked == []` 且本次写入无未恢复异常时**：
   - 将新的存档指纹（`save_sha256`、`save_mtime`、`last_sync_at`、`last_marked_count`）先写入 `state.json.tmp`，刷盘后原子重命名为 `state.json`。
2. **当 `missingInMarked` 非空或出现任何部分写入失败时**：
   - **严禁推进 `state.json` 中的 `save_sha256`**；
   - 仅更新 `last_attempt_at` 与 `last_error` 触发重试冷却（默认 15 分钟），并在报告中列出 `missingInMarked` 明细供排查或冷却后自动补标。

---

## 6. 常见异常与标准处置

| 现象 | 根因分类 | 标准动作 |
| :--- | :--- | :--- |
| 页面无 `<mapData urlKey="..." mapId="...">` | 页面改版或 URL 失效 | Fail-Closed 停止，提示核对地图入口 URL |
| `getLandmarkList` 返回未登录或全量 `isUserLabeledYiWanCheng` 缺失 | 浏览器会话过期或 `userId` 未就绪 | 中止同步，标记认证阻塞，通知用户刷新登录态 |
| `labelLandmark` 触发 429 / 风控 | 批量过密或平台限流 | 立即熔断停止，保留原指纹，写入 `last_attempt_at` 进入冷却 |
| 写入全部 200 但 `missingInMarked` 非空 | 服务端静默丢弃或参数漂移 | 判定本次同步失败，拒绝推进指纹，输出缺失 ID 列表与样本响应供排查 |
