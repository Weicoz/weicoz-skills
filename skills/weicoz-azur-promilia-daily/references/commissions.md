# 《蓝色星原：旅谣》ok-ap 委托关卡表与星赐巡检参考

## 1. `ok-ap` 委托分组与体力消耗

对应 `ok-ap` `CommissionDailyTask` 配置键 `"选择委托"`：

| 分组键 | 游戏内分类 | 单次体力 | 3 倍上限 | 合法关卡名 | 默认策略 |
| :--- | :--- | :---: | :---: | :--- | :--- |
| `daily_material` | 基础材料（基础训练） | 30 | 90 | `银光闪闪`、`结晶萃取`、`千锤百炼` | **默认排除** |
| `daily_boss` | 首领挑战（星赐/突破材料） | 30 | 90 | `无惧之战砧`、`凋零的挽歌`、`温和的雷鸣`、`深巢梦魇`、`林间幻梦`、`吞噬之渊`、`焚灼之域` | 星赐缺口首选 |
| `daily_equipment` | 武备获取 | 40 | 120 | `苍雷之卫`、`烈炎之佑`、`常青之庇`、`湍流之守`、`丘薮之陲`、`长风之护`、`厚岩之盾`、`严寒之屏`、`日月之捍`、`急炽之御` | 缺武备时选用 |
| `event` | 活动委托（v0.11.3+） | 20 / 30（按章节动态读取） | 60 / 90 | `祖灵战歌`（`ancestral_war_song`） | 由 `ok-ap` 活动配置指定；`COMMISSION_COSTS` 无固定键，战斗残局续跑自动安全跳过防 `KeyError` |

## 2. 1920×1080 基准 UI 坐标（星赐纯 OCR 巡检）

所有坐标以归一化比例 `(rx, ry)` 表示，运行时按当前游戏窗口宽高缩放：

| 界面 / 元素 | 归一化坐标 `(rx, ry)` | 说明 |
| :--- | :---: | :--- |
| 打开角色界面 | 按键 `c` | 弱加载 OCR 轮询到达守卫（最长 `15s`，直到命中 `星赐` / `DETAILS` / `临阶度`） |
| 底部「星赐」页签 | OCR 优先定位，回退 `(0.165, 0.955)` | 点击后轮询验证进入星赐界面（命中 `临阶度` / `未赐予` / `可赐予` / `已赐予` / `前往升级` / `全部赐予`）再扫描槽位 |
| 左侧主力角色槽位 1–4 | `(0.042, 0.140)` / `0.228` / `0.318` / `0.408` | ①②③ 为当前编队，④ 为首位替补 |
| 临阶度切换左/右箭头 | `(0.669, 0.160)` / `(0.766, 0.160)` | 顶部 `< III >` / `< IV >` |
| 「未赐予」节点点击偏移 | `(badge_x - 0.02, badge_y + 0.05)` | 徽章位于节点圆环右上方 |
| 「星赐信息」弹窗「前往获取」 | OCR 定位 `前往获取` 按钮中心 | 点击后弹出「副本来源」列表 |
| 「星赐信息」/「角色」右上角返回/关闭 | `(0.973, 0.037)` | 返回箭头与 `X` 均位于右上角 |

## 3. 常见运行异常与自愈对照

| 报错 / 现象 | 根因 | 处理方式 |
| :--- | :--- | :--- |
| `app_launch_failed`（经非提权启动器拉 `ok-ap.cmd`） | `ok-ap.cmd` 内含 `fltmc` UAC 自提权 | 使用 `okap_daily.py launch` 通过高权限交互计划任务拉到 `WinSta0\Default` |
| MCP `HTTP 500 Internal Server Error` | 轮询时每次重新 `initialize` 建新会话 | 复用单个 `McpClient` 与 `mcp-session-id` |
| `CombatTeamError: 队伍中的三名角色均为「默认」` | 未在 `ok-ap`「角色管理」绑定角色头像且关闭了游戏内自动战斗 | 将 `CommissionDailyTask.json` 的 `"使用游戏内自动战斗"` 设为 `true`（需目标关卡已解锁 `F1` 自动战斗） |
| `家园每日` 报 `PageNotFoundError: Unknown page.` | 收菜触发「~收获物品~」或「~家园等级提升~」全屏弹窗 | 循环点击 `safe_box` 清空弹窗回到 `page_home` / `page_main` 后继续 |
| `委托每日` 切页 5 秒报 `Unknown page.` | `F4` 进委托页淡入动画超过 `ui_goto` 3s 容忍期 | v1.3.0 在首次 `PageNotFoundError` 后轮询等待最多 `5.0s`（每 `0.5s` 检查 `page_commission` / `page_main`），确认到达后自动重试续跑 |
| `InputFocusError` / `SetCursorPos` 窗口焦点失效 | 后台窗口未置前导致真实鼠标/键盘输入被拒 | v1.3.0 在点击/按键/导航前统一调用 `src.interaction.mouse.ensure_foreground(hwnd, activate=True)`（旧版回退 `interaction.activate()`） |
| 冷启停在「开始旅程」登录页或 WGC→BitBlt 回退超时 | 游戏冷启动进入大世界耗时较长或捕获器回退触发单次超时 | v1.3.0 在 `clear_popups_to_known` 之前先调用 `d.ensure_main(time_out=150)`，超时后先二次核验 `page_main` 并允许最多 1 次有界重试 |
| `launch` 因残留 JSON 提前误报 `mcp_ready=true` 或 90s 超时 | 上次退出遗留死 PID 连接文件，或 16GB CPU 冷启 OpenVINO 耗时 ~141s | v1.3.0 将 `--wait-mcp` 默认升至 `180s`，过滤死 PID 残留文件（可选 `--prune-stale-mcp`）并实际 MCP `initialize` 探活通过才判就绪 |
| `EMULATOR_COEXIST_BLOCKED`（拒启） | 本机同时运行 MuMu / 雷电等安卓模拟器，16GB 内存易卡死 | 先关闭模拟器再运行 `launch`，或确认内存充足后显式传 `--allow-emulator-coexist` |
| `ok-ap` 升级后 MCP 长时间无连接文件 | `logs/ok-script.log` 出现 `update success, show copyright` 且 `main_window.json` 已写入新版本，Qt 模态框阻塞 MCP 启动 | `okap_daily.py launch` 自动仅重启 1 次 `ok-ap` 进程（绝不强杀游戏）并在 `180s` 窗口内重等 MCP 活体探活就绪 |
| `CHAR_PAGE_LOAD_TIMEOUT` / `XINGCI_TAB_NOT_READY` | 弱加载下角色页 15s 未加载或点击星赐页签未切换成功 | Fail-Closed 中止扫描（不误报全 0），排查卡顿或弹窗后重试 `scan-xingci` |
