#!/usr/bin/env python3
"""《第七史诗》重登/异常自愈状态机（v1.2.0，开源零硬编码）。

全面复用 e7_fast_driver.py（通过可注入 RecoveryDriverProtocol 支持 100% 离线单测，
本模块内零 mock）与 fault_tracker.py，提供：
1. 15 态画面分类器 classify_recovery_screen(boxes, frame_info=None)：精准识别
   前台脱离/安卓桌面（APP_NOT_IN_FOREGROUND）、客户端强制更新（APP_UPDATE_REQUIRED）、
   版本服失败、code:301/302、网络重试弹窗、标题页、登录公告/签到/消费弹窗、
   大厅、战斗菜单、赛季大厅、远征地图/招募/结算、骑士团大厅/团战与未知过渡页。
2. 纯标准库轻量 HTTPS/TLS 连通性探针 probe_connectivity() 与有界 3 分钟连线守候
   wait_for_connectivity()：默认探测公开官方页，支持 E7_CONNECTIVITY_PROBE_URL /
   E7_PROXY_URL / HTTPS_PROXY / HTTP_PROXY（零硬编码私有端口），一旦报通立即触发
   冷重启重登上线；受 max_reconnect_probes / max_reconnect_wait_s /
   max_online_relogin_cycles 三重上限保护，超时即 Fail-Closed（RECONNECT_WATCH_TIMEOUT）写故障单。
3. 分级自愈状态机 E7RecoveryRunner：
   - 默认 dry_run=True（严格 0 点击、0 am force-stop、0 sleep、0 联网探测、0 外部副作用）；
   - 永久硬禁点击商店/礼包/天空石/召唤/充值/购买按钮（SKYSTONE_FORBIDDEN_KEYWORDS）；
   - 遇普通断线重试弹窗先点重试（max_tap_retries=2）；
   - 遇连续 2 次 code:301/302 或重试耗尽/无法连接版本服时执行冷重启（严格受 max_cold_restarts=1 限制）；
   - 冷重启后仍持续断联：默认立即 Fail-Closed（NETWORK_UNREACHABLE_AFTER_RESTART）写单；
     显式开启 --wait-reconnect 后进入每 180s 自动连线巡检，连通即秒冷重启重登并导航至目标页；
   - 成功进游戏后安全清弹窗并按目标导航至 lobby / battle / season / expedition_map / guild_war。
4. 标准 CLI 挂钩（register_subparser / run_cli / main），注册 `recover` 子命令。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import http.client
import json
import math
import os
import re
import ssl
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Protocol, Sequence
import urllib.error
import urllib.parse
import urllib.request

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import e7_fast_driver as fd  # noqa: E402
import fault_tracker as ft  # noqa: E402
import local_ai_diag as laid  # noqa: E402

RECOVERY_SCHEMA_VERSION: str = "1.2.0"
EXPECTED_RESOLUTION: tuple[int, int] = (1280, 720)
ENV_ANDROID_PACKAGE: str = "E7_ANDROID_PACKAGE"
DEFAULT_ANDROID_PACKAGE: str = "com.stove.epic7.google"
ENV_CONNECTIVITY_PROBE_URL: str = "E7_CONNECTIVITY_PROBE_URL"
DEFAULT_CONNECTIVITY_PROBE_URL: str = "https://page.onstove.com/"
ENV_PROXY_URL: str = "E7_PROXY_URL"
DEFAULT_RECONNECT_INTERVAL_S: float = 180.0
DEFAULT_MAX_RECONNECT_WAIT_S: float = 3600.0
DEFAULT_MAX_RECONNECT_PROBES: int = 20
DEFAULT_PROBE_TIMEOUT_S: float = 8.0
DEFAULT_LOCAL_AI_TIMEOUT_S: float = laid.DEFAULT_DIAG_TIMEOUT_S
DEFAULT_MAX_ONLINE_RELOGIN_CYCLES: int = 2
DEFAULT_MAX_APP_LAUNCHES: int = 2
DEFAULT_MAX_POPUP_BACK_STAGNATION: int = 4
DEFAULT_FG_PROBE_TIMEOUT_S: float = 3.0
POPUP_STAGNATION_SIMILARITY_THRESHOLD: float = 0.85
_ALLOWED_URL_SCHEMES: tuple[str, ...] = ("http", "https")
VALID_TARGETS: tuple[str, ...] = ("lobby", "battle", "season", "expedition_map", "guild_war")

_ANDROID_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_DUMPSYS_PKG_ACT_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)/[^\s}]+")
_DUMPSYS_BRACE_PKG_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\}")
_IGNORED_SYSTEM_OVERLAY_PACKAGES: frozenset[str] = frozenset({"com.android.systemui"})
_FOREGROUND_PROBE_COMMANDS: tuple[str, ...] = (
    "dumpsys window windows | grep -E 'mCurrentFocus|mFocusedApp'",
    "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'",
    "dumpsys activity activities | grep -E 'topResumedActivity|mResumedActivity|mFocusedApp'",
)
_CLOCK_TOKEN_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_FPS_TOKEN_RE = re.compile(r"(?i)(?:\b\d+(?:\.\d+)?\s*fps\b|\bfps\s*[:：]?\s*\d+(?:\.\d+)?\b)")
_COUNTDOWN_TOKEN_RE = re.compile(r"(?i)\b\d+(?:\.\d+)?\s*(?:天|日|小时|时|分|秒|hrs?|mins?|secs?|[hms])\b")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_WORD_RE = re.compile(r"[a-z]{2,}")
_NETWORK_CODE_RE = re.compile(r"(?i)code\s*[:：]\s*(\d+)")
# 货币价签正则：
# - 仅对无 US/NT/HK 前缀的裸 [¥￥$€] + 纯整数排除裸体力分数（如 "$50/360"、"$1250/360"、"$50 / 360"、"￥50/360"、"€50/360"）；
# - 对周期/限购价签（"$4.99/30天"、"￥30/30天"、"30元/30天"、"US$4.99/30天"、"NT$150/30日"、"USD 4.99/30 days"、"CNY 30/30天"、"￥68/1次"、"68元特权"）必须全量命中。
_CURRENCY_PRICE_RE = re.compile(
    r"(?i)(?:"
    r"(?:us|nt|hk)[¥￥$€]\s*\d+(?:[.,]\d+)*|"
    r"[¥￥$€]\s*\d+(?:,\d+)*\.\d+|"
    r"[¥￥$€]\s*\d+(?:,\d+)*(?!\d|[.,]\d|\s*/\s*\d+(?!\d|\s*(?:天|日|月|周|年|次|个|days?|months?|weeks?)))|"
    r"\b(?:cny|usd|krw|jpy|twd|hkd)\s*[:：]?\s*\d+(?:[.,]\d+)*|"
    r"\d+(?:[.,]\d+)*\s*(?:元|(?:cny|usd|krw|jpy|twd|hkd)\b)"
    r")"
)

# 强促销/购买弹窗关键词（无条件压过大厅与骑士团大厅锚点，强制拦截为消费弹窗）
STRONG_COMMERCE_POPUP_KEYWORDS: tuple[str, ...] = (
    "礼包",
    "组合包",
    "购买",
    "立即购买",
    "充值",
    "特惠",
    "限时特惠",
    "限时礼包",
    "推荐礼包",
    "月卡",
    "支付",
    "氪金",
    "花费",
    "消耗天空石",
    "使用天空石",
    "立即前往",
    "前往商店",
    "pack",
    "package",
    "buy",
    "purchase",
    "topup",
    "recharge",
)

# 大厅/骑士团等界面常驻导航消费入口词（不单独在大厅/骑士团大厅触发弹窗，但 check_tap_safety 仍永久硬禁点击）
NAV_COMMERCE_KEYWORDS: tuple[str, ...] = (
    "商店",
    "商城",
    "天空石",
    "召唤",
    "shop",
    "store",
    "skystone",
    "summon",
)

# 永久硬禁消费/商店/抽卡/购买关键词全集（绝不允许任何恢复动作误点消费入口）
SKYSTONE_FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    *STRONG_COMMERCE_POPUP_KEYWORDS,
    *NAV_COMMERCE_KEYWORDS,
)

# 允许在登录公告/签到/礼包弹窗上点击的安全关闭按钮词（移除「不再显示」复选框防反复勾选，必须通过禁词校验）
SAFE_POPUP_CLOSE_KEYWORDS: tuple[str, ...] = (
    "点击关闭",
    "关闭",
    "取消",
    "跳过",
    "稍后再说",
    "下次再说",
    "close",
    "cancel",
    "skip",
)

# 仅在非消费/非礼包普通签到或公告弹窗中允许点击的确认/领取词
SAFE_NON_COMMERCE_ACK_KEYWORDS: tuple[str, ...] = (
    "领取",
    "全部领取",
    "确认",
    "确定",
    "知道了",
)

# 客户端强制更新弹窗高置信短语（仅保留无歧义客户端强更措辞，避免误伤常规公告/活动/商店页）
APP_UPDATE_STRONG_KEYWORDS: tuple[str, ...] = (
    "应用程序更新通知",
    "有新的应用程序更新",
    "请更新应用程序",
    "需要更新应用程序",
    "應用程式更新通知",
    "有新的應用程式更新",
    "請更新應用程式",
    "需要更新應用程式",
    "app update notice",
    "application update notice",
    "a new version of the app",
    "new version of the app",
    "new app version is available",
    "please update the app",
    "please update your app",
)

# 宽泛商店跳转线索：必须与客户端更新上下文共现、且无常规公告/大厅反证与消费促销词才触发
APP_UPDATE_STORE_CUES: tuple[str, ...] = (
    "点击跳转至商店",
    "點擊跳轉至商店",
    "请前往商店更新",
    "前往商店更新",
    "請前往商店更新",
    "跳转至商店更新",
    "跳轉至商店更新",
    "跳转至商店",
    "跳轉至商店",
    "go to store",
    "go to the store",
    "move to store",
)
APP_UPDATE_CONTEXT_CUES: tuple[str, ...] = (
    "应用程序",
    "應用程式",
    "客户端",
    "客戶端",
    "新版本",
    "最新版本",
    "强制更新",
    "強制更新",
    "点击重试",
    "點擊重試",
    "app:",
    "app update",
    "update required",
    "force update",
    "new version",
    "latest version",
    "version",
    "client",
    "retry",
)
# 游戏内常规公告/活动/大厅反证词（出现任一即拒绝判为 APP_UPDATE_REQUIRED）
APP_UPDATE_COUNTER_EVIDENCE_KEYWORDS: tuple[str, ...] = (
    "本日不再显示",
    "今日不再显示",
    "不再显示",
    "更新公告",
    "维护公告",
    "活动更新",
    "支线",
    "圣域",
    "光辉里程碑",
    "update event",
    "event notice",
    "patch notes",
    "maintenance notice",
)

# 安卓 / MuMu 桌面（Launcher）高置信系统图标与佐证词（逐框独立匹配，消除子串双计）
LAUNCHER_STRONG_KEYWORDS: tuple[str, ...] = (
    "play商店",
    "googleplay",
    "playstore",
    "play游戏",
    "playgames",
    "游戏中心",
    "应用中心",
    "应用商店",
    "系统应用",
    "每日新发现",
    "通讯录",
    "文件管理器",
    "文件管理",
    "多开器",
)
LAUNCHER_SUPPORT_KEYWORDS: tuple[str, ...] = (
    "第七史诗",
    "epicseven",
    "chrome",
    "浏览器",
    "相册",
    "图库",
    "相机",
    "计算器",
    "时钟",
    "日历",
    "桌面",
    "mumu",
    "雷电",
    "应用宝",
    "taptap",
    "qooapp",
    "设置",
)
# 游戏内强锚点（出现任一即禁止纯 OCR 兜底判为桌面 APP_NOT_IN_FOREGROUND）
INGAME_NON_LAUNCHER_ANCHORS: tuple[str, ...] = (
    "圣域",
    "光辉里程碑",
    "今日不再显示",
    "本日不再显示",
    "不再显示",
    "更新公告",
    "维护公告",
    "轻触屏幕",
    "轻触画面",
    "tap to start",
    "touch to start",
    "修复资源",
    "无法连接至版本服务器",
    "网络连接失败",
    "网络连接异常",
    "我的通缉传单",
    "暗影商会",
    "骑士团大厅",
    "敌方骑士团",
)
_LAUNCHER_NON_ICON_CUES: tuple[str, ...] = (
    "请",
    "已登录",
    "维护",
    "公告",
    "更新",
    "活动",
    "奖励",
    "。",
    "，",
    "！",
)

VERSION_SERVER_KEYWORDS: tuple[str, ...] = (
    "无法连接至版本服务器",
    "网络连接失败",
    "连接至版本服务器失败",
    "版本服务器",
)

NETWORK_RETRY_KEYWORDS: tuple[str, ...] = (
    "网络连接异常",
    "与服务器的连接已中断",
    "连接已中断",
    "重新连接",
    "点击重试",
    "网络不稳定",
)

RETRY_BUTTON_KEYWORDS: tuple[str, ...] = (
    "点击重试",
    "重试",
    "重新连接",
    "确认",
    "确定",
    "retry",
)

TITLE_SCREEN_KEYWORDS: tuple[str, ...] = (
    "轻触",
    "点击画面",
    "点击屏幕",
    "tap to start",
    "touch to start",
    "tap screen",
    "smilegate",
    "修复资源",
    "点击开始",
)

STRONG_POPUP_KEYWORDS: tuple[str, ...] = (
    "本日不再显示",
    "今日不再显示",
    "不再显示",
    "今日不再",
    "点击关闭",
    "每日签到",
    "签到奖励",
    "更新公告",
    "维护公告",
    "限时礼包",
    "推荐礼包",
    "特惠礼包",
    "通知",
)

SOFT_POPUP_KEYWORDS: tuple[str, ...] = (
    "公告",
    "活动",
    "签到",
)

LOBBY_KEYWORDS: tuple[str, ...] = ("秘密商店", "圣域", "光辉里程碑", "战斗", "史诗通行券", "竞技场", "支线故事")
BATTLE_MENU_KEYWORDS: tuple[str, ...] = ("赛季", "一般", "-般", "—般", "讨伐", "深渊", "精灵祭坛", "迷宫", "考验殿堂", "欧多马顿塔", "裂痕")
SEASON_LOBBY_KEYWORDS: tuple[str, ...] = ("暗影商会", "暗影情报商人委托", "持有的暗影硬币", "星座考验", "远征队", "降临")
EXPEDITION_MAP_KEYWORDS: tuple[str, ...] = ("我的通缉传单", "远征队期限", "我的传单扫荡", "同伴传单扫荡")
EXPEDITION_GUIDE_CO_KEYWORDS: tuple[str, ...] = ("远征队", "通缉传单", "传单扫荡")
EXPEDITION_RECRUIT_KEYWORDS: tuple[str, ...] = ("非公开招募", "公开招募")
EXPEDITION_SETTLE_KEYWORDS: tuple[str, ...] = ("远征队列表", "战斗结果")
GUILD_WAR_KEYWORDS: tuple[str, ...] = ("要塞", "战争准备", "敌方骑士团")
GUILD_LOBBY_KEYWORDS: tuple[str, ...] = ("骑士团团战", "骑士团大厅", "骑士团成员", "骑士团捐献")

# 1280x720 国际服简体中文默认导航坐标（运行时优先用当前屏 OCR 框中心坐标，未命中时回退）
DEFAULT_RECOVERY_COORDS: dict[str, tuple[int, int]] = {
    "title_tap": (640, 360),
    "retry_default": (640, 455),
    "popup_close_bottom": (640, 694),
    "back_top_left": (48, 34),
    "lobby_battle": (1210, 324),
    "lobby_guild": (1010, 650),
    "battle_tab_season": (308, 120),
    "season_expedition": (640, 360),
    "guild_war_entry": (640, 360),
}

# 大厅左上角玩家头像禁点区（严禁在大厅点击左上返回键坐标）
LOBBY_AVATAR_FORBIDDEN_RECT: tuple[int, int, int, int] = (0, 0, 95, 75)

TARGET_STATE_MAP: dict[str, str] = {
    "lobby": "LOBBY",
    "battle": "BATTLE_MENU",
    "season": "SEASON_LOBBY",
    "expedition_map": "EXPEDITION_MAP",
    "guild_war": "GUILD_WAR",
}


class RecoverySafetyError(RuntimeError):
    """自愈状态机安全红线/硬锁触发异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.details = details or {}


class RecoveryDriverProtocol(Protocol):
    """自愈驱动协议（生产复用 E7FastDriver，单测可完全离线注入桩）。"""

    def snap(self) -> Any:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        ...

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.0,
        label: str = "",
    ) -> None:
        ...

    def keyevent_back(self, wait_s: float = 1.0, label: str = "") -> None:
        ...

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        ...

    def force_stop(self, package: str) -> str:
        ...

    def launch_app(self, package: str) -> str:
        ...

    def close(self) -> None:
        ...


def resolve_android_package(package: str = "") -> str:
    """动态解析游戏包名：入参 > E7_ANDROID_PACKAGE > com.stove.epic7.google，并校验包名合法性。"""
    pkg = (package or os.environ.get(ENV_ANDROID_PACKAGE, "")).strip() or DEFAULT_ANDROID_PACKAGE
    if not _ANDROID_PACKAGE_RE.fullmatch(pkg):
        raise RecoverySafetyError(
            "INVALID_ANDROID_PACKAGE",
            f"非法 Android 包名: {pkg!r}",
            {"package": pkg},
        )
    return pkg


def _extract_pkg_from_dumpsys_line(line: str) -> str | None:
    m_act = _DUMPSYS_PKG_ACT_RE.search(line)
    if m_act:
        cand = m_act.group(1).strip()
        if _ANDROID_PACKAGE_RE.fullmatch(cand):
            return cand
    m_brace = _DUMPSYS_BRACE_PKG_RE.search(line)
    if m_brace:
        cand = m_brace.group(1).strip()
        if _ANDROID_PACKAGE_RE.fullmatch(cand):
            return cand
    return None


def parse_foreground_package(dumpsys_output: str) -> str | None:
    """从只读 dumpsys window / dumpsys activity 输出按严格优先级解析前台应用包名；永不返回 systemui。

    优先级：topResumedActivity > mFocusedApp > 非 systemui 的 mCurrentFocus > mResumedActivity。
    """
    if not dumpsys_output:
        return None
    top_resumed_pkg: str | None = None
    focused_app_pkg: str | None = None
    current_focus_pkg: str | None = None
    resumed_activity_pkg: str | None = None

    for raw_line in str(dumpsys_output).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if top_resumed_pkg is None and re.search(r"\btopResumedActivity\b", line):
            cand = _extract_pkg_from_dumpsys_line(line)
            if cand and cand.lower() not in _IGNORED_SYSTEM_OVERLAY_PACKAGES:
                top_resumed_pkg = cand
        if focused_app_pkg is None and re.search(r"\bmFocusedApp\b", line):
            cand = _extract_pkg_from_dumpsys_line(line)
            if cand and cand.lower() not in _IGNORED_SYSTEM_OVERLAY_PACKAGES:
                focused_app_pkg = cand
        if current_focus_pkg is None and re.search(r"\bmCurrentFocus\b", line):
            cand = _extract_pkg_from_dumpsys_line(line)
            if cand and cand.lower() not in _IGNORED_SYSTEM_OVERLAY_PACKAGES:
                current_focus_pkg = cand
        if resumed_activity_pkg is None and re.search(r"\bmResumedActivity\b", line):
            cand = _extract_pkg_from_dumpsys_line(line)
            if cand and cand.lower() not in _IGNORED_SYSTEM_OVERLAY_PACKAGES:
                resumed_activity_pkg = cand

    return top_resumed_pkg or focused_app_pkg or current_focus_pkg or resumed_activity_pkg


def _parse_strict_int(value: Any, name: str, *, min_value: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须为整数（拒绝 bool/float），收到: {value!r}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} 必须 >= {min_value}，收到: {value}")
    return int(value)


def _parse_strict_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    allow_zero: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须为数值（拒绝 bool），收到: {value!r}")
    fval = float(value)
    if math.isnan(fval) or math.isinf(fval):
        raise ValueError(f"{name} 必须为有限数值，收到: {value!r}")
    if min_value is not None:
        if allow_zero:
            if fval < min_value:
                raise ValueError(f"{name} 必须 >= {min_value}，收到: {fval}")
        else:
            if fval <= min_value:
                raise ValueError(f"{name} 必须 > {min_value}，收到: {fval}")
    return fval


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_URL_USERINFO_RE = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)([^/\s]+)@")
_SCHEMELESS_PROXY_CRED_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9._%+-])([^\s/@:'\"<>]+:[^\s/'\"<>]+)@([A-Za-z0-9.\[\]-]+(?::\d+)?)"
)
_DISALLOWED_COLON_PREFIX_RE = re.compile(
    r"(?i)^(?:file|javascript|ftp|ftps|socks(?:4a?|5h?)?|data|mailto|wss?|gopher|ldap|https?):"
)


def _sanitize_probe_text(text: Any, *, max_chars: int = 240) -> str:
    raw = str(text or "")
    raw = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", raw)
    raw = _SCHEMELESS_PROXY_CRED_RE.sub(r"[REDACTED]@\2", raw)
    clean = ft.sanitize_text(raw).strip()
    if len(clean) > max_chars:
        return clean[: max_chars - 3] + "..."
    return clean


def _has_url_control_or_whitespace(url: str) -> bool:
    return any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url)


def _has_raw_control_chars(raw: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw)


def _validate_parsed_port(url: str, parsed: urllib.parse.SplitResult, kind: str) -> None:
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"非法{kind}端口: {_sanitize_probe_text(url)!r}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"非法{kind}端口（须在 1..65535）: {_sanitize_probe_text(url)!r}")


def resolve_probe_url(probe_url: str | None = None) -> str:
    """解析探针 URL：probe_url > E7_CONNECTIVITY_PROBE_URL > 默认公开页面，仅允许 http/https 且严校端口与控制符。"""
    raw_in = str(probe_url if probe_url is not None else "")
    if raw_in:
        if _has_raw_control_chars(raw_in):
            raise ValueError(f"非法探针 URL（禁止包含控制字符/CRLF）: {_sanitize_probe_text(raw_in)!r}")
        raw = raw_in.strip()
    else:
        env_raw = str(os.environ.get(ENV_CONNECTIVITY_PROBE_URL, "") or "")
        if _has_raw_control_chars(env_raw):
            raise ValueError(f"非法探针 URL（禁止包含控制字符/CRLF）: {_sanitize_probe_text(env_raw)!r}")
        raw = env_raw.strip()
    if not raw:
        raw = DEFAULT_CONNECTIVITY_PROBE_URL
    if _has_url_control_or_whitespace(raw):
        raise ValueError(f"非法探针 URL（禁止包含空白或控制字符）: {_sanitize_probe_text(raw)!r}")
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"非法探针 URL（仅允许 http:// 或 https:// 且须包含主机名）: {_sanitize_probe_text(raw)!r}"
        )
    _validate_parsed_port(raw, parsed, "探针 URL ")
    return raw


def resolve_proxy_url(proxy_url: str | None = None, *, target_scheme: str = "https") -> str:
    """解析代理地址：proxy_url > E7_PROXY_URL > HTTPS_PROXY/HTTP_PROXY > 直连（严禁硬编码私有端口）。"""
    raw_explicit = str(proxy_url if proxy_url is not None else "")
    if raw_explicit and _has_raw_control_chars(raw_explicit):
        raise ValueError(f"非法代理 URL（禁止包含控制字符/CRLF）: {_sanitize_probe_text(raw_explicit)!r}")
    explicit = raw_explicit.strip()
    raw_env_e7 = str(os.environ.get(ENV_PROXY_URL, "") or "") if not explicit else ""
    if raw_env_e7 and _has_raw_control_chars(raw_env_e7):
        raise ValueError(f"非法代理 URL（禁止包含控制字符/CRLF）: {_sanitize_probe_text(raw_env_e7)!r}")
    env_e7 = raw_env_e7.strip()
    chosen = explicit or env_e7
    strict = bool(chosen)
    if not chosen:
        env_keys = (
            ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
            if target_scheme.lower() == "https"
            else ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy")
        )
        for key in env_keys:
            raw_val = str(os.environ.get(key, "") or "")
            if raw_val and _has_raw_control_chars(raw_val):
                raise ValueError(f"非法代理 URL（禁止包含控制字符/CRLF）: {_sanitize_probe_text(raw_val)!r}")
            val = raw_val.strip()
            if val:
                chosen = val
                break
    if not chosen:
        return ""
    if _has_url_control_or_whitespace(chosen):
        raise ValueError(f"非法代理 URL（禁止包含空白或控制字符）: {_sanitize_probe_text(chosen)!r}")

    # 在 urlsplit 之前处理无 :// 的代理写法（修复 HTTPS_PROXY=proxy.example.test:8080 被误拆为 scheme）
    if "://" not in chosen:
        if strict or _DISALLOWED_COLON_PREFIX_RE.match(chosen) or "/" in chosen:
            raise ValueError(
                f"非法代理 URL（仅允许 http:// 或 https:// 且须包含主机名）: {_sanitize_probe_text(chosen)!r}"
            )
        chosen = f"http://{chosen}"

    parsed = urllib.parse.urlsplit(chosen)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"非法代理 URL（仅允许 http:// 或 https:// 且须包含主机名）: {_sanitize_probe_text(chosen)!r}"
        )
    _validate_parsed_port(chosen, parsed, "代理 URL ")
    return chosen


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟踪重定向：收到 301/302 即已证明 TLS 握手与服务端响应畅通。"""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _ = (req, fp, code, msg, headers, newurl)
        return None


def probe_connectivity(
    *,
    probe_url: str | None = None,
    proxy_url: str | None = None,
    probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
    clock_fn: Callable[[], float] = time.monotonic,
    opener_factory: Callable[[dict[str, str], ssl.SSLContext], Any] | None = None,
) -> dict[str, Any]:
    """轻量 HTTPS/TLS 连通性探针（纯标准库，HEAD，405 回退极小 GET）。

    - TLS 握手成功且收到任意非 5xx HTTP 状态码（如 200/301/302/403）判定 online=True；
    - SSLError / URLError / ConnectionError / TimeoutError / HTTPException / 5xx 判定 online=False 并脱敏错误摘要。
    """
    resolved_url = resolve_probe_url(probe_url)
    timeout_val = _parse_strict_float(probe_timeout_s, "probe_timeout_s", min_value=0.0, allow_zero=False)
    target_scheme = urllib.parse.urlsplit(resolved_url).scheme.lower()
    resolved_proxy = resolve_proxy_url(proxy_url, target_scheme=target_scheme)
    proxies = {"http": resolved_proxy, "https": resolved_proxy} if resolved_proxy else {}
    ssl_ctx = ssl.create_default_context()

    if opener_factory is not None:
        opener = opener_factory(proxies, ssl_ctx)
    else:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies),
            urllib.request.HTTPSHandler(context=ssl_ctx),
            _NoRedirectHandler(),
        )

    t0 = clock_fn()
    method_used = "HEAD"
    status_code: int | None = None
    online = False
    error_summary = ""

    def _do_request(method: str) -> int:
        headers = {"User-Agent": "weicoz-epic-seven/1.17.0"}
        if method == "GET":
            headers["Range"] = "bytes=0-63"
        req = urllib.request.Request(resolved_url, method=method, headers=headers)
        resp = opener.open(req, timeout=timeout_val)
        try:
            code = int(getattr(resp, "status", None) or resp.getcode() or 200)
            if method == "GET" and hasattr(resp, "read"):
                resp.read(64)
            return code
        finally:
            if hasattr(resp, "close"):
                resp.close()

    try:
        try:
            code = _do_request("HEAD")
            if code == 405:
                method_used = "GET"
                code = _do_request("GET")
            status_code = code
        except urllib.error.HTTPError as http_exc:
            try:
                code = int(getattr(http_exc, "code", 0) or 0)
                reason = str(getattr(http_exc, "reason", "") or "")
            finally:
                if hasattr(http_exc, "close"):
                    http_exc.close()
            if code == 405:
                method_used = "GET"
                try:
                    status_code = _do_request("GET")
                except urllib.error.HTTPError as get_exc:
                    try:
                        status_code = int(getattr(get_exc, "code", 0) or 0)
                        get_reason = str(getattr(get_exc, "reason", "") or "")
                    finally:
                        if hasattr(get_exc, "close"):
                            get_exc.close()
                    if status_code >= 500 or status_code in (407, 408):
                        error_summary = _sanitize_probe_text(f"HTTP {status_code}: {get_reason}")
            else:
                status_code = code
                if status_code >= 500 or status_code in (407, 408):
                    error_summary = _sanitize_probe_text(f"HTTP {status_code}: {reason}")

        if status_code is not None and 100 <= status_code < 500 and status_code not in (407, 408):
            online = True
            error_summary = ""
        elif status_code in (407, 408):
            online = False
            if not error_summary:
                error_summary = _sanitize_probe_text(f"HTTP {status_code} proxy/request failure")
        elif status_code is not None and status_code >= 500:
            online = False
            if not error_summary:
                error_summary = _sanitize_probe_text(f"HTTP {status_code} server error")
        else:
            online = False
            if not error_summary:
                error_summary = "invalid HTTP status"
    except (
        ssl.SSLError,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        ConnectionError,
        OSError,
    ) as exc:
        online = False
        status_code = None
        error_summary = _sanitize_probe_text(f"{type(exc).__name__}: {exc}")

    latency_ms = round(max(0.0, (clock_fn() - t0) * 1000.0), 2)
    return {
        "online": online,
        "status_code": status_code,
        "method": method_used,
        "url": _sanitize_probe_text(resolved_url),
        "proxy_used": bool(resolved_proxy),
        "latency_ms": latency_ms,
        "error": error_summary,
        "timestamp": _utc_now_iso(),
    }


def wait_for_connectivity(
    *,
    reconnect_interval_s: float = DEFAULT_RECONNECT_INTERVAL_S,
    max_reconnect_wait_s: float = DEFAULT_MAX_RECONNECT_WAIT_S,
    max_reconnect_probes: int = DEFAULT_MAX_RECONNECT_PROBES,
    probe_url: str | None = None,
    proxy_url: str | None = None,
    probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
    probe_fn: Callable[[], dict[str, Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    progress_cb: Callable[[str], None] | None = None,
    attempt_offset: int = 0,
) -> dict[str, Any]:
    """有界 3 分钟连线巡检循环：每轮等待 reconnect_interval_s 后探测一次，一旦连通立即返回。"""
    interval_s = _parse_strict_float(reconnect_interval_s, "reconnect_interval_s", min_value=0.0, allow_zero=True)
    max_wait_s = _parse_strict_float(max_reconnect_wait_s, "max_reconnect_wait_s", min_value=0.0, allow_zero=True)
    max_probes = _parse_strict_int(max_reconnect_probes, "max_reconnect_probes", min_value=1)
    timeout_s = _parse_strict_float(probe_timeout_s, "probe_timeout_s", min_value=0.0, allow_zero=False)
    offset = _parse_strict_int(attempt_offset, "attempt_offset", min_value=0)

    if probe_fn is None:
        resolved_url = resolve_probe_url(probe_url)
        target_scheme = urllib.parse.urlsplit(resolved_url).scheme.lower()
        resolved_proxy = resolve_proxy_url(proxy_url, target_scheme=target_scheme)

        def _default_probe() -> dict[str, Any]:
            return probe_connectivity(
                probe_url=resolved_url,
                proxy_url=resolved_proxy or None,
                probe_timeout_s=timeout_s,
                clock_fn=clock_fn,
            )

        eff_probe_fn = _default_probe
    else:
        eff_probe_fn = probe_fn

    t0 = clock_fn()
    probe_log: list[dict[str, Any]] = []
    timeout_reason = "MAX_RECONNECT_PROBES_EXCEEDED"

    for _ in range(max_probes):
        elapsed = max(0.0, clock_fn() - t0)
        remaining = max_wait_s - elapsed
        if interval_s > 0:
            if remaining <= 0:
                timeout_reason = "MAX_RECONNECT_WAIT_EXCEEDED"
                break
            wait_s = min(interval_s, remaining)
            next_attempt = offset + len(probe_log) + 1
            if progress_cb is not None:
                progress_cb(
                    f"[recover:reconnect] 网络未通，守候 {wait_s:.0f}s 后执行第 "
                    f"{next_attempt}/{offset + max_probes} 次连线检测（已等 {elapsed:.0f}s / 上限 {max_wait_s:.0f}s）..."
                )
            sleep_fn(wait_s)
        else:
            if remaining < 0 or (max_wait_s == 0.0 and len(probe_log) >= 1):
                timeout_reason = "MAX_RECONNECT_WAIT_EXCEEDED"
                break

        attempt_no = offset + len(probe_log) + 1
        raw_res = eff_probe_fn()
        if isinstance(raw_res, dict):
            is_online = bool(raw_res.get("online"))
            raw_code = raw_res.get("status_code")
            status_code = int(raw_code) if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
            err_txt = "" if is_online else _sanitize_probe_text(raw_res.get("error", ""))
            ts = str(raw_res.get("timestamp") or _utc_now_iso())
        else:
            is_online = bool(raw_res)
            status_code = None
            err_txt = "" if is_online else "probe_returned_false"
            ts = _utc_now_iso()

        entry: dict[str, Any] = {
            "attempt": attempt_no,
            "online": is_online,
            "status_code": status_code,
            "error": err_txt,
            "timestamp": ts,
        }
        probe_log.append(entry)

        if progress_cb is not None:
            if is_online:
                progress_cb(
                    f"[recover:reconnect] 第 {attempt_no} 次连线检测已连通"
                    f"（HTTP {status_code if status_code is not None else 'OK'}），立即触发冷重启重登上线！"
                )
            else:
                progress_cb(
                    f"[recover:reconnect] 第 {attempt_no} 次连线检测未通"
                    f"（status={status_code}, error={err_txt or 'unreachable'}）"
                )

        if is_online:
            return {
                "online": True,
                "probes_run": len(probe_log),
                "elapsed_s": round(max(0.0, clock_fn() - t0), 4),
                "reason": "ONLINE",
                "probe_log": probe_log,
            }

        elapsed_after = max(0.0, clock_fn() - t0)
        if elapsed_after >= max_wait_s and (max_wait_s > 0 or interval_s > 0):
            timeout_reason = "MAX_RECONNECT_WAIT_EXCEEDED"
            break
    else:
        timeout_reason = "MAX_RECONNECT_PROBES_EXCEEDED"

    return {
        "online": False,
        "probes_run": len(probe_log),
        "elapsed_s": round(max(0.0, clock_fn() - t0), 4),
        "reason": timeout_reason,
        "probe_log": probe_log,
    }


class LiveRecoveryDriver:
    """实机恢复驱动：全面复用 e7_fast_driver.py（FastScreenCapture + PersistentAdbShell + FastOcrEngine）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        backend: str = "",
        out_dir: str = "",
        fast_driver: fd.E7FastDriver | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        fg_probe_timeout_s: float = DEFAULT_FG_PROBE_TIMEOUT_S,
    ) -> None:
        if fast_driver is not None:
            self.fast = fast_driver
        else:
            self.fast = fd.E7FastDriver(
                adb=adb,
                serial=serial,
                nemu_folder=nemu_folder,
                nemu_instance_id=nemu_instance_id,
                backend=backend,
                out_dir=out_dir,
            )
        self._sleep_fn = sleep_fn
        self._fg_probe_timeout_s = _parse_strict_float(
            fg_probe_timeout_s, "fg_probe_timeout_s", min_value=0.0, allow_zero=False
        )

    def snap(self) -> Any:
        return self.fast.snap()

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        _ = label
        self.fast.tap(xy, wait_s=0.0)
        if wait_s > 0:
            self._sleep_fn(wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.0,
        label: str = "",
    ) -> None:
        _ = label
        self.fast.swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=0.0)
        if wait_s > 0:
            self._sleep_fn(wait_s)

    def keyevent_back(self, wait_s: float = 1.0, label: str = "") -> None:
        _ = label
        self.fast.exec("input keyevent 4")
        if wait_s > 0:
            self._sleep_fn(wait_s)

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        frame = self.snap() if img is None else img
        if frame is None:
            return []
        try:
            w, h = fd.frame_size(frame)
        except (TypeError, IndexError):
            w, h = 0, 0
        if (w, h) != EXPECTED_RESOLUTION:
            raise RecoverySafetyError(
                "RESOLUTION_MISMATCH",
                f"当前截屏分辨率为 {w}x{h}，必须为 {EXPECTED_RESOLUTION[0]}x{EXPECTED_RESOLUTION[1]}，拒绝继续盲点默认坐标",
                {"width": w, "height": h, "expected": list(EXPECTED_RESOLUTION)},
            )
        ox, oy = 0, 0
        sub = frame
        if crop is not None:
            sub = fd.crop_roi(frame, crop)
            ox, oy = int(crop[0]), int(crop[1])
        ts = self.fast.ocr._get_ts()
        raw_res = ts.detect_and_ocr(sub) or []
        out: list[dict[str, Any]] = []
        for item in raw_res:
            pts = getattr(item, "box", None)
            if pts is None and isinstance(item, dict):
                pts = item.get("box")
            text = self.fast.ocr._unwrap_text(item)
            score_val = getattr(item, "score", None)
            if score_val is None and isinstance(item, dict):
                score_val = item.get("score", 1.0)
            score = round(float(score_val if score_val is not None else 1.0), 3)
            if pts is not None and len(pts) >= 2:
                xs = [float(p[0]) for p in pts]
                ys = [float(p[1]) for p in pts]
                x1, x2 = int(min(xs) + ox), int(max(xs) + ox)
                y1, y2 = int(min(ys) + oy), int(max(ys) + oy)
                cx = int(round((min(xs) + max(xs)) / 2 + ox))
                cy = int(round((min(ys) + max(ys)) / 2 + oy))
            else:
                x1, y1, x2, y2, cx, cy = ox, oy, ox, oy, ox, oy
            if text:
                out.append(
                    {
                        "text": text,
                        "score": score,
                        "cx": cx,
                        "cy": cy,
                        "box": [x1, y1, x2, y2],
                    }
                )
        out.sort(key=lambda d: (d["cy"] // 25, d["cx"]))
        return out

    def force_stop(self, package: str) -> str:
        pkg = resolve_android_package(package)
        return self.fast.exec(f"am force-stop {pkg}")

    def launch_app(self, package: str) -> str:
        pkg = resolve_android_package(package)
        return self.fast.exec(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1")

    def _run_foreground_probe_cmd(self, cmd: str, timeout_s: float) -> str:
        """执行单条短超时轻量前台探针：优先独立短超时 adb 子进程（不阻塞持久 shell），桩驱动走守护线程限时调用。"""
        adb_path = str(getattr(self.fast, "adb", "") or "").strip()
        serial = str(getattr(self.fast, "serial", "") or "").strip()
        if adb_path and serial:
            proc = subprocess.run(
                [adb_path, "-s", serial, "shell", cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                check=False,
            )
            return str(proc.stdout or "")

        result_box: dict[str, Any] = {}

        def _worker() -> None:
            try:
                result_box["out"] = str(self.fast.exec(cmd) or "")
            except Exception as exc:
                result_box["err"] = exc

        th = threading.Thread(target=_worker, daemon=True)
        th.start()
        th.join(timeout=timeout_s)
        if th.is_alive():
            raise TimeoutError(f"foreground probe timed out after {timeout_s:g}s: {cmd}")
        if "err" in result_box:
            raise result_box["err"]
        return str(result_box.get("out") or "")

    def get_foreground_package(self, timeout_s: float | None = None) -> str | None:
        """带短超时与轻量过滤的只读前台包名探针；单命令异常/超时继续尝试备选命令，全失败返回 None 降级 OCR。"""
        eff_timeout = (
            self._fg_probe_timeout_s
            if timeout_s is None
            else _parse_strict_float(timeout_s, "timeout_s", min_value=0.0, allow_zero=False)
        )
        for cmd in _FOREGROUND_PROBE_COMMANDS:
            try:
                out = self._run_foreground_probe_cmd(cmd, eff_timeout)
            except Exception:
                continue
            pkg = parse_foreground_package(out)
            if pkg:
                return pkg
        return None

    def save_snapshot(self, local_path: str, frame: Any = None) -> str:
        """尽最大努力将现场截屏写入 local_path（供故障单可选只读诊断使用），失败静默返回空串。"""
        saved = _persist_frame_png(frame, local_path)
        if saved:
            return saved
        try:
            capturer = getattr(self.fast, "capturer", None)
            if capturer is not None and hasattr(capturer, "snap_to_file"):
                path, _used = capturer.snap_to_file(local_path)
                if path and os.path.isfile(path):
                    return path
        except Exception:
            pass
        return ""

    def close(self) -> None:
        self.fast.close()


def _persist_frame_png(frame: Any, out_path: str) -> str:
    """将内存帧对象（PIL Image 或 BGR ndarray）无异常保存为 PNG；不支持时返回空串。"""
    if frame is None or not out_path:
        return ""
    try:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        # 1) PIL.Image.Image 或兼容 .save(path) 对象
        save_fn = getattr(frame, "save", None)
        if callable(save_fn):
            save_fn(out_path)
            return out_path if os.path.isfile(out_path) else ""
        # 2) NumPy BGR/BGRA ndarray（优先 cv2.imwrite，其次标准库 zlib PNG 编码）
        shape = getattr(frame, "shape", None)
        if shape is not None and len(shape) == 3 and shape[2] in (3, 4):
            cv2_mod = getattr(fd, "cv2", None)
            if cv2_mod is not None and hasattr(cv2_mod, "imwrite"):
                if cv2_mod.imwrite(out_path, frame) and os.path.isfile(out_path):
                    return out_path
            h, w, ch = int(shape[0]), int(shape[1]), int(shape[2])
            if h > 0 and w > 0 and hasattr(frame, "tobytes"):
                raw_bgr = frame.tobytes()
                if len(raw_bgr) == h * w * ch:
                    import struct
                    import zlib

                    rows: list[bytes] = []
                    stride = w * ch
                    for row_i in range(h):
                        row = raw_bgr[row_i * stride : (row_i + 1) * stride]
                        rgba_row = bytearray(w * 4)
                        for px in range(w):
                            off = px * ch
                            dst = px * 4
                            rgba_row[dst] = row[off + 2]
                            rgba_row[dst + 1] = row[off + 1]
                            rgba_row[dst + 2] = row[off]
                            rgba_row[dst + 3] = row[off + 3] if ch == 4 else 255
                        rows.append(b"\x00" + bytes(rgba_row))
                    compressed = zlib.compress(b"".join(rows), level=1)

                    def _chunk(tag: bytes, data: bytes) -> bytes:
                        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
                        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

                    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
                    png_bytes = (
                        b"\x89PNG\r\n\x1a\n"
                        + _chunk(b"IHDR", ihdr)
                        + _chunk(b"IDAT", compressed)
                        + _chunk(b"IEND", b"")
                    )
                    with open(out_path, "wb") as fh:
                        fh.write(png_bytes)
                    return out_path if os.path.isfile(out_path) else ""
    except Exception:
        return ""
    return ""


# ============================================================================
# 安全守卫与纯函数画面分类器（100% 离线可测）
# ============================================================================


def _normalize_boxes(boxes: Sequence[Any] | None) -> list[dict[str, Any]]:
    norm: list[dict[str, Any]] = []
    if not boxes:
        return norm
    for item in boxes:
        if isinstance(item, str):
            txt = item.strip()
            if txt:
                norm.append({"text": txt, "score": 1.0, "cx": None, "cy": None, "box": None})
            continue
        if not isinstance(item, dict):
            continue
        txt = str(item.get("text", "") or "").strip()
        if not txt:
            continue
        bx = item.get("box")
        cx = item.get("cx")
        cy = item.get("cy")
        if (cx is None or cy is None) and isinstance(bx, (list, tuple)) and len(bx) == 4:
            try:
                cx = int(round((float(bx[0]) + float(bx[2])) / 2))
                cy = int(round((float(bx[1]) + float(bx[3])) / 2))
            except (TypeError, ValueError):
                cx, cy = None, None
        norm.append(
            {
                "text": txt,
                "score": float(item.get("score", 1.0) or 1.0),
                "cx": int(cx) if cx is not None else None,
                "cy": int(cy) if cy is not None else None,
                "box": list(bx) if isinstance(bx, (list, tuple)) and len(bx) == 4 else None,
            }
        )
    return norm


def find_strong_commerce_keywords(text: str) -> list[str]:
    """检测文本是否命中强促销/购买弹窗词或货币价签（无条件压过大厅与骑士团大厅锚点）。"""
    raw = str(text or "")
    compact = re.sub(r"\s+", "", raw).lower()
    hits: list[str] = []
    for kw in STRONG_COMMERCE_POPUP_KEYWORDS:
        kw_low = kw.lower()
        if kw_low in compact and kw not in hits:
            hits.append(kw)
    if _CURRENCY_PRICE_RE.search(raw) and "CURRENCY_PRICE" not in hits:
        hits.append("CURRENCY_PRICE")
    return hits


def find_forbidden_keywords(text: str, *, allow_lobby_secret_shop_anchor: bool = False) -> list[str]:
    """检测文本是否命中永久硬禁消费关键词（含强促销词、常驻导航商店/召唤词及货币价签）。"""
    raw = str(text or "")
    if allow_lobby_secret_shop_anchor:
        raw = raw.replace("秘密商店", "")
    compact = re.sub(r"\s+", "", raw).lower()
    hits: list[str] = []
    for kw in SKYSTONE_FORBIDDEN_KEYWORDS:
        kw_low = kw.lower()
        if kw_low in compact and kw not in hits:
            hits.append(kw)
    if _CURRENCY_PRICE_RE.search(raw) and "CURRENCY_PRICE" not in hits:
        hits.append("CURRENCY_PRICE")
    return hits


def _box_xy(box: dict[str, Any]) -> tuple[int, int] | None:
    cx = box.get("cx")
    cy = box.get("cy")
    if cx is not None and cy is not None:
        return (int(cx), int(cy))
    return None


def _find_safe_box(
    boxes: list[dict[str, Any]],
    keywords: Sequence[str],
    *,
    reject_forbidden: bool = True,
) -> dict[str, Any] | None:
    for kw in keywords:
        kw_low = kw.lower()
        for item in boxes:
            txt = item["text"]
            if kw_low in txt.lower():
                if reject_forbidden and find_forbidden_keywords(txt):
                    continue
                return item
    return None


def _box_contains_or_near(box: dict[str, Any], xy: tuple[int, int], pad: int = 24) -> bool:
    bx = box.get("box")
    x, y = xy
    if bx is not None and len(bx) == 4:
        x1, y1, x2, y2 = bx
        return (x1 - pad) <= x <= (x2 + pad) and (y1 - pad) <= y <= (y2 + pad)
    bxy = _box_xy(box)
    if bxy is not None:
        return abs(bxy[0] - x) <= pad and abs(bxy[1] - y) <= pad
    return False


def check_tap_safety(
    boxes: Sequence[Any] | None,
    xy: tuple[int, int],
    *,
    label: str = "",
    current_state: str = "",
) -> tuple[bool, list[str]]:
    """点击前安全门禁：严禁命中消费/商店/天空石/购买按钮，严禁在大厅点击左上头像区。"""
    norm = _normalize_boxes(boxes)
    label_hits = find_forbidden_keywords(label)
    if label_hits:
        return False, label_hits

    if current_state == "LOBBY":
        ax1, ay1, ax2, ay2 = LOBBY_AVATAR_FORBIDDEN_RECT
        if ax1 <= xy[0] <= ax2 and ay1 <= xy[1] <= ay2:
            return False, ["LOBBY_AVATAR_FORBIDDEN"]

    for item in norm:
        if _box_contains_or_near(item, xy, pad=22):
            hits = find_forbidden_keywords(item["text"])
            if hits:
                return False, hits
    return True, []


def _extract_network_code(joined_text: str) -> str:
    m = _NETWORK_CODE_RE.search(joined_text)
    return m.group(1) if m else ""


def _build_snippet(boxes: list[dict[str, Any]], max_chars: int = 240) -> str:
    joined = " | ".join(b["text"] for b in boxes if b.get("text"))
    if len(joined) > max_chars:
        return joined[: max_chars - 3] + "..."
    return joined


def _screen_token_set(boxes: list[dict[str, Any]]) -> frozenset[str]:
    """构建顺序无关的画面归一化词元集合（过滤时钟/FPS/倒计时/纯数字与标点），用于抗噪停滞检测。"""
    tokens: set[str] = set()
    for item in boxes:
        raw = str(item.get("text", "") or "").strip()
        if not raw:
            continue
        cleaned = _CLOCK_TOKEN_RE.sub(" ", raw)
        cleaned = _FPS_TOKEN_RE.sub(" ", cleaned)
        cleaned = _COUNTDOWN_TOKEN_RE.sub(" ", cleaned)
        cleaned_low = cleaned.lower()

        for run in _CJK_RUN_RE.findall(cleaned_low):
            if len(run) == 1:
                tokens.add(run)
            else:
                for i in range(len(run) - 1):
                    tokens.add(run[i : i + 2])
        for word in _LATIN_WORD_RE.findall(cleaned_low):
            if word != "fps":
                tokens.add(word)
    return frozenset(tokens)


def _screen_signatures_similar(
    tokens_a: frozenset[str],
    tokens_b: frozenset[str],
    threshold: float = POPUP_STAGNATION_SIMILARITY_THRESHOLD,
) -> bool:
    """基于 Dice 系数判断两帧词元集合是否高度相似（兼顾空集合与极短集合安全边界）。"""
    if not tokens_a or not tokens_b:
        return False
    if min(len(tokens_a), len(tokens_b)) <= 2:
        return tokens_a == tokens_b
    overlap = len(tokens_a & tokens_b)
    dice = (2.0 * overlap) / (len(tokens_a) + len(tokens_b))
    return dice >= threshold


def _detect_app_update_required(joined: str, joined_lower: str) -> list[str]:
    """高置信检测客户端强制更新弹窗（覆盖简中/繁中/英文，引入常规公告/大厅反证防误伤）。"""
    compact_lower = re.sub(r"\s+", "", joined_lower)
    for counter_kw in APP_UPDATE_COUNTER_EVIDENCE_KEYWORDS:
        ck_low = counter_kw.lower()
        if ck_low in joined_lower or re.sub(r"\s+", "", ck_low) in compact_lower:
            return []

    hits: list[str] = []
    for kw in APP_UPDATE_STRONG_KEYWORDS:
        kw_low = kw.lower()
        kw_compact = re.sub(r"\s+", "", kw_low)
        if (kw_low in joined_lower or kw_compact in compact_lower) and kw not in hits:
            hits.append(kw)
    if hits:
        return hits

    store_hits = [
        kw
        for kw in APP_UPDATE_STORE_CUES
        if kw.lower() in joined_lower or re.sub(r"\s+", "", kw.lower()) in compact_lower
    ]
    ctx_hits = [
        kw
        for kw in APP_UPDATE_CONTEXT_CUES
        if kw.lower() in joined_lower or re.sub(r"\s+", "", kw.lower()) in compact_lower
    ]
    commerce_check_text = (
        joined.replace("请前往商店更新", "")
        .replace("前往商店更新", "")
        .replace("請前往商店更新", "")
    )
    if store_hits and ctx_hits and not find_strong_commerce_keywords(commerce_check_text):
        return list(dict.fromkeys(ctx_hits + store_hits))
    return []


def _match_launcher_box_keyword(raw_text: str) -> tuple[str, str] | None:
    """对单个 OCR 框匹配至多一个桌面图标词，返回 (tier, kw) 或 None（屏蔽长句公告与子串双计）。"""
    compact = re.sub(r"\s+", "", raw_text.lower())
    if not compact or len(compact) > 18:
        return None
    if any(cue in compact for cue in _LAUNCHER_NON_ICON_CUES):
        return None
    for kw in LAUNCHER_STRONG_KEYWORDS:
        if kw in compact:
            return ("strong", kw)
    for kw in LAUNCHER_SUPPORT_KEYWORDS:
        if kw in compact:
            return ("support", kw)
    return None


def _detect_launcher_ocr(boxes: list[dict[str, Any]], joined_lower: str) -> list[str]:
    """纯 OCR 兜底识别安卓/MuMu 桌面（遇游戏内强锚点直拒，要求至少 2 个独立框命中非重叠桌面信号）。"""
    compact_joined = re.sub(r"\s+", "", joined_lower)
    for anchor in INGAME_NON_LAUNCHER_ANCHORS:
        a_low = anchor.lower()
        if a_low in joined_lower or re.sub(r"\s+", "", a_low) in compact_joined:
            return []

    strong_matches: list[tuple[int, str]] = []
    support_matches: list[tuple[int, str]] = []
    for idx, item in enumerate(boxes):
        matched = _match_launcher_box_keyword(str(item.get("text", "") or ""))
        if matched is None:
            continue
        tier, kw = matched
        if tier == "strong":
            strong_matches.append((idx, kw))
        else:
            support_matches.append((idx, kw))

    if not strong_matches:
        return []

    distinct_hits: list[str] = []
    used_box_indices: set[int] = set()
    for idx, kw in strong_matches + support_matches:
        if idx in used_box_indices:
            continue
        # 禁止同一词或真子串关系重复计数
        if any(kw == prev or kw in prev or prev in kw for prev in distinct_hits):
            continue
        used_box_indices.add(idx)
        distinct_hits.append(kw)

    if len(used_box_indices) >= 2 and len(distinct_hits) >= 2:
        return distinct_hits
    return []


def classify_recovery_screen(
    boxes: Sequence[Any] | None,
    frame_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """根据当前帧 OCR 框（及可选帧元数据/前台包名）精准分类 15 种画面与可安全操作坐标。"""
    norm = _normalize_boxes(boxes)
    snippet = _build_snippet(norm)
    joined = " ".join(b["text"] for b in norm)
    joined_lower = joined.lower()
    finfo = frame_info or {}

    base: dict[str, Any] = {
        "state": "UNKNOWN",
        "confidence": 0.0,
        "matched_keywords": [],
        "error_code": "",
        "retry_xy": None,
        "close_xy": None,
        "forbidden_popup": False,
        "strong_popup": False,
        "action_hint": "wait",
        "ocr_snippet": snippet,
    }

    # 0. APP_NOT_IN_FOREGROUND（最高优先级：ADB 前台包名探针确认非目标游戏包名；忽略 systemui 瞬态覆盖）
    fg_confirmed_in_game = False
    raw_fg_pkg = finfo.get("foreground_package")
    fg_pkg = str(raw_fg_pkg).strip() if isinstance(raw_fg_pkg, str) else ""
    if (
        fg_pkg
        and _ANDROID_PACKAGE_RE.fullmatch(fg_pkg)
        and fg_pkg.lower() not in _IGNORED_SYSTEM_OVERLAY_PACKAGES
    ):
        raw_target_pkg = finfo.get("target_package")
        target_pkg = str(raw_target_pkg).strip() if isinstance(raw_target_pkg, str) and str(raw_target_pkg).strip() else ""
        if not target_pkg:
            try:
                target_pkg = resolve_android_package()
            except RecoverySafetyError:
                target_pkg = DEFAULT_ANDROID_PACKAGE
        if fg_pkg.lower() != target_pkg.lower():
            base.update(
                {
                    "state": "APP_NOT_IN_FOREGROUND",
                    "confidence": 0.99,
                    "matched_keywords": [f"foreground_package:{fg_pkg}"],
                    "action_hint": "launch_app",
                }
            )
            return base
        fg_confirmed_in_game = True

    if not norm:
        if finfo.get("is_black") or (
            isinstance(finfo.get("mean_luma"), (int, float)) and float(finfo["mean_luma"]) < 8.0
        ):
            base["action_hint"] = "wait_black_screen"
        return base

    # 0.5. APP_UPDATE_REQUIRED（高于 VERSION_SERVER_ERROR / NETWORK_RETRY_POPUP / LOGIN_POPUP 与 OCR 桌面）
    update_hits = _detect_app_update_required(joined, joined_lower)
    if update_hits:
        base.update(
            {
                "state": "APP_UPDATE_REQUIRED",
                "confidence": 0.99,
                "matched_keywords": update_hits,
                "error_code": "APP_UPDATE_REQUIRED",
                "forbidden_popup": True,
                "strong_popup": True,
                "action_hint": "fail_closed_app_update_required",
            }
        )
        return base

    # 0.6. APP_NOT_IN_FOREGROUND（纯 OCR 安卓/MuMu 桌面兜底；前台包名已证实游戏在前台时直接跳过）
    if not fg_confirmed_in_game:
        launcher_hits = _detect_launcher_ocr(norm, joined_lower)
        if launcher_hits:
            base.update(
                {
                    "state": "APP_NOT_IN_FOREGROUND",
                    "confidence": 0.97,
                    "matched_keywords": launcher_hits,
                    "action_hint": "launch_app",
                }
            )
            return base

    # 1. VERSION_SERVER_ERROR（无法连接版本服 / 网络连接失败）
    ver_hits = [kw for kw in VERSION_SERVER_KEYWORDS if kw in joined]
    net_code = _extract_network_code(joined)
    if ver_hits:
        retry_box = _find_safe_box(norm, RETRY_BUTTON_KEYWORDS)
        base.update(
            {
                "state": "VERSION_SERVER_ERROR",
                "confidence": 0.98,
                "matched_keywords": ver_hits,
                "error_code": net_code,
                "retry_xy": _box_xy(retry_box) if retry_box else None,
                "action_hint": "cold_restart_or_fail_closed",
            }
        )
        return base

    # 2. NETWORK_CODE_ERROR（提取 code : 301 / code: 302 等网络错误码）
    if net_code:
        retry_box = _find_safe_box(norm, RETRY_BUTTON_KEYWORDS)
        base.update(
            {
                "state": "NETWORK_CODE_ERROR",
                "confidence": 0.97,
                "matched_keywords": [f"code:{net_code}"],
                "error_code": net_code,
                "retry_xy": _box_xy(retry_box) if retry_box else DEFAULT_RECOVERY_COORDS["retry_default"],
                "action_hint": "retry_then_cold_restart",
            }
        )
        return base

    # 3. NETWORK_RETRY_POPUP（普通断线/网络连接异常重试弹窗）
    retry_hits = [kw for kw in NETWORK_RETRY_KEYWORDS if kw in joined]
    if retry_hits:
        retry_box = _find_safe_box(norm, RETRY_BUTTON_KEYWORDS)
        base.update(
            {
                "state": "NETWORK_RETRY_POPUP",
                "confidence": 0.95,
                "matched_keywords": retry_hits,
                "retry_xy": _box_xy(retry_box) if retry_box else DEFAULT_RECOVERY_COORDS["retry_default"],
                "action_hint": "tap_retry",
            }
        )
        return base

    # 预先评估大厅/骑士团大厅及各真实主导航页锚点与弹窗/消费信号（强促销与强弹窗判定严格高于 TITLE_SCREEN）
    # 注意：「秘密商店」不得作为大厅单关键词锚点，避免在秘密商店内页（秘密商店+天空石+立即更新）误判为 LOBBY 绕过防误点拦截
    lobby_hits = [kw for kw in LOBBY_KEYWORDS if kw in joined]
    is_lobby_anchored = len(lobby_hits) >= 2 or any(kw in joined for kw in ("圣域", "光辉里程碑"))
    guild_lobby_hits = [kw for kw in GUILD_LOBBY_KEYWORDS if kw in joined]
    is_guild_anchored = bool(guild_lobby_hits)

    recruit_hits = [kw for kw in EXPEDITION_RECRUIT_KEYWORDS if kw in joined]
    settle_hits = [kw for kw in EXPEDITION_SETTLE_KEYWORDS if kw in joined]
    exp_map_hits = [kw for kw in EXPEDITION_MAP_KEYWORDS if kw in joined]
    if (
        not exp_map_hits
        and "首领攻略" in joined
        and any(kw in joined for kw in EXPEDITION_GUIDE_CO_KEYWORDS)
    ):
        exp_map_hits = ["首领攻略", *[kw for kw in EXPEDITION_GUIDE_CO_KEYWORDS if kw in joined]]
    season_hits = [kw for kw in SEASON_LOBBY_KEYWORDS if kw in joined]
    is_season_anchored = (
        any(kw in joined for kw in ("暗影商会", "暗影情报商人委托", "持有的暗影硬币"))
        or ("远征队" in joined and any(kw in joined for kw in ("降临", "星座考验", "赛季")))
        or len(season_hits) >= 2
    )
    gw_hits = [kw for kw in GUILD_WAR_KEYWORDS if kw in joined]
    battle_hits = [kw for kw in BATTLE_MENU_KEYWORDS if kw in joined]
    has_general_tab = any(kw in joined for kw in ("一般", "-般", "—般"))
    is_battle_anchored = (
        (
            "赛季" in joined
            and (
                has_general_tab
                or any(kw in joined for kw in ("战斗", "讨伐", "深渊", "精灵祭坛", "迷宫", "考验殿堂", "欧多马顿塔", "裂痕"))
            )
        )
        or len(battle_hits) >= 2
        or any(kw in joined for kw in ("讨伐", "深渊", "精灵祭坛", "考验殿堂", "欧多马顿塔"))
    )
    is_subpage_nav_anchored = bool(
        recruit_hits or settle_hits or exp_map_hits or is_season_anchored or gw_hits or is_battle_anchored
    )
    is_any_nav_anchored = is_lobby_anchored or is_guild_anchored or is_subpage_nav_anchored

    strong_popup_hits = [kw for kw in STRONG_POPUP_KEYWORDS if kw in joined]
    soft_popup_hits = [kw for kw in SOFT_POPUP_KEYWORDS if kw in joined]
    subpage_non_activity_soft_hits = [kw for kw in soft_popup_hits if kw != "活动"]
    strong_commerce_hits = find_strong_commerce_keywords(joined)
    commerce_hits = find_forbidden_keywords(joined, allow_lobby_secret_shop_anchor=True)

    # 4. LOGIN_POPUP（优先于 TITLE_SCREEN）：
    # - 强促销/购买词（含价格正则，已排除顶栏体力比值如 $50/360）与强弹窗词无条件压过所有页面锚点；
    # - 命中真实主导航子页（赛季大厅/战斗菜单/远征/团战）时，不得因页签字样「活动」「活动品」或常驻导航词误判弹窗，
    #   但若出现「公告」「签到」等非活动软弹窗词仍按弹窗拦截；
    # - 大厅/骑士团大厅锚定时，常驻导航图标（活动/公告/商店/召唤/成员商店）不触发弹窗。
    is_popup = (
        bool(strong_commerce_hits)
        or bool(strong_popup_hits)
        or (bool(soft_popup_hits) and not is_any_nav_anchored)
        or (
            bool(subpage_non_activity_soft_hits)
            and is_subpage_nav_anchored
            and not is_lobby_anchored
            and not is_guild_anchored
        )
        or (bool(commerce_hits) and not is_any_nav_anchored)
    )
    if is_popup:
        forbidden_popup = bool(strong_commerce_hits or commerce_hits)
        strong_popup = bool(strong_commerce_hits or strong_popup_hits)
        close_box = _find_safe_box(norm, SAFE_POPUP_CLOSE_KEYWORDS, reject_forbidden=True)
        # 仅当非消费/非礼包弹窗时才允许点「确认/领取」；消费弹窗严禁点确认/购买，只能点明确关闭或 keyevent_back
        if close_box is None and not forbidden_popup:
            close_box = _find_safe_box(norm, SAFE_NON_COMMERCE_ACK_KEYWORDS, reject_forbidden=True)
        close_xy = _box_xy(close_box) if close_box else None
        matched = list(dict.fromkeys(strong_popup_hits + soft_popup_hits + strong_commerce_hits + commerce_hits))
        base.update(
            {
                "state": "LOGIN_POPUP",
                "confidence": 0.92,
                "matched_keywords": matched,
                "close_xy": close_xy,
                "forbidden_popup": forbidden_popup,
                "strong_popup": strong_popup,
                "action_hint": "tap_safe_close" if close_xy else "keyevent_back",
            }
        )
        return base

    # 5. TITLE_SCREEN（标题页 / 轻触进入：严禁含消费词或已锚定导航页的画面落入标题盲点）
    title_hits = [kw for kw in TITLE_SCREEN_KEYWORDS if kw.lower() in joined_lower]
    if title_hits and not is_any_nav_anchored and not commerce_hits:
        base.update(
            {
                "state": "TITLE_SCREEN",
                "confidence": 0.94,
                "matched_keywords": title_hits,
                "action_hint": "tap_title_center",
            }
        )
        return base

    # 6. EXPEDITION_RECRUIT（远征招募页）
    if recruit_hits:
        base.update(
            {
                "state": "EXPEDITION_RECRUIT",
                "confidence": 0.95,
                "matched_keywords": recruit_hits,
                "action_hint": "return_to_expedition_map",
            }
        )
        return base

    # 7. EXPEDITION_SETTLE（远征结算页）
    if settle_hits:
        base.update(
            {
                "state": "EXPEDITION_SETTLE",
                "confidence": 0.94,
                "matched_keywords": settle_hits,
                "action_hint": "return_to_expedition_map",
            }
        )
        return base

    # 8. EXPEDITION_MAP（远征队主地图）
    if exp_map_hits:
        base.update(
            {
                "state": "EXPEDITION_MAP",
                "confidence": 0.96,
                "matched_keywords": exp_map_hits,
                "action_hint": "at_expedition_map",
            }
        )
        return base

    # 9. SEASON_LOBBY（赛季大厅）
    if is_season_anchored:
        base.update(
            {
                "state": "SEASON_LOBBY",
                "confidence": 0.95,
                "matched_keywords": season_hits,
                "action_hint": "at_season_lobby",
            }
        )
        return base

    # 10. GUILD_WAR（骑士团团战战场/备战页）
    if gw_hits:
        base.update(
            {
                "state": "GUILD_WAR",
                "confidence": 0.95,
                "matched_keywords": gw_hits,
                "action_hint": "at_guild_war",
            }
        )
        return base

    # 11. GUILD_LOBBY（骑士团大厅）
    if guild_lobby_hits and not is_lobby_anchored:
        base.update(
            {
                "state": "GUILD_LOBBY",
                "confidence": 0.92,
                "matched_keywords": guild_lobby_hits,
                "action_hint": "enter_guild_war_or_back",
            }
        )
        return base

    # 12. BATTLE_MENU（战斗菜单）
    if is_battle_anchored:
        base.update(
            {
                "state": "BATTLE_MENU",
                "confidence": 0.94,
                "matched_keywords": battle_hits,
                "action_hint": "at_battle_menu",
            }
        )
        return base

    # 13. LOBBY（大厅）
    if is_lobby_anchored:
        base.update(
            {
                "state": "LOBBY",
                "confidence": 0.95,
                "matched_keywords": lobby_hits,
                "action_hint": "at_lobby",
            }
        )
        return base

    return base


def format_recovery_markdown(result: dict[str, Any]) -> str:
    """将恢复执行结果渲染为简洁清晰的 Markdown 审计报告。"""
    lines: list[str] = [
        "# Epic Seven Recovery Audit Report",
        "",
        f"- Schema Version: `{result.get('schema_version', RECOVERY_SCHEMA_VERSION)}`",
        f"- Mode: `{result.get('mode', 'dry_run')}` | OK: `{result.get('ok', False)}` | Status: `{result.get('status', '')}`",
        f"- Target: `{result.get('target', '')}` | Final State: `{result.get('final_state', '')}`",
        f"- Package: `{result.get('package', '')}` | Error Code: `{result.get('error_code', '') or 'NONE'}`",
        (
            f"- Stats: steps={result.get('steps_taken', 0)}, actions={result.get('actions_executed', 0)}, "
            f"tap_retries={result.get('tap_retries_used', 0)}, cold_restarts={result.get('cold_restarts_used', 0)}, "
            f"app_launches={result.get('app_launches_used', 0)}, "
            f"reconnect_probes={result.get('reconnect_probes_total', 0)}, "
            f"reconnect_wait={float(result.get('reconnect_wait_elapsed_s', 0.0)):.1f}s, "
            f"elapsed={result.get('elapsed_s', 0.0):.3f}s"
        ),
        "",
    ]
    fault_rec = result.get("fault_record")
    if isinstance(fault_rec, dict) and fault_rec.get("fault_id"):
        lines.append(
            f"> 已自动写入故障反馈单：`{fault_rec['fault_id']}` "
            f"(`{fault_rec.get('error_code', '')}`, count={fault_rec.get('count', 1)})"
        )
        diag = fault_rec.get("local_ai_diag")
        if isinstance(diag, dict):
            attr = diag.get("attribution") if isinstance(diag.get("attribution"), dict) else {}
            d_st = str(diag.get("status", "") or "").replace("\r", " ").replace("\n", " ").replace("`", "'").strip()
            cat = str(attr.get("category") or "-").replace("\r", " ").replace("\n", " ").replace("`", "'").strip()
            el_cnt = len(diag.get("elements")) if isinstance(diag.get("elements"), list) else 0
            lines.append(
                f"> 可选本地视觉诊断附注（仅参考）：`status={d_st}` | "
                f"`category={cat}` | `elements={el_cnt}`"
            )
        lines.append("")

    probe_log = result.get("reconnect_probe_log") or []
    if probe_log:
        lines.extend(
            [
                "## 连线探针轨迹（Reconnect Probe Log）",
                "",
                "| Attempt | Online | Status | Error | Timestamp |",
                "| ---: | :---: | :---: | :--- | :--- |",
            ]
        )
        for p_entry in probe_log:
            p_err = str(p_entry.get("error", "")).replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {p_entry.get('attempt', 0)} | `{p_entry.get('online', False)}` | "
                f"`{p_entry.get('status_code')}` | {p_err or '-'} | `{p_entry.get('timestamp', '')}` |"
            )
        lines.append("")

    action_log = result.get("action_log") or []
    if action_log:
        lines.extend(
            [
                "## 执行轨迹（Action Log）",
                "",
                "| Step | Screen State | Action | Detail |",
                "| ---: | :--- | :--- | :--- |",
            ]
        )
        for entry in action_log:
            detail = str(entry.get("detail", "")).replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {entry.get('step', 0)} | `{entry.get('state', '')}` | `{entry.get('action', '')}` | {detail} |"
            )
        lines.append("")
    else:
        lines.append("> 未执行任何设备动作（0 点击 / 0 重启）。")
        lines.append("")
    return "\n".join(lines)


# ============================================================================
# 分级自愈状态机 E7RecoveryRunner
# ============================================================================


class E7RecoveryRunner:
    """《第七史诗》分级重登/断线/弹窗自愈与目标导航状态机。"""

    def __init__(
        self,
        driver: RecoveryDriverProtocol | None = None,
        *,
        dry_run: bool = True,
        max_tap_retries: int = 2,
        max_cold_restarts: int = 1,
        max_app_launches: int = DEFAULT_MAX_APP_LAUNCHES,
        max_popup_back_stagnation: int = DEFAULT_MAX_POPUP_BACK_STAGNATION,
        max_steps: int = 25,
        max_unknown_streak: int = 4,
        boot_unknown_streak: int = 20,
        record_faults: bool = True,
        fault_dir: str | None = None,
        package: str = "",
        cold_restart_wait_s: float = 2.0,
        post_launch_wait_s: float = 8.0,
        step_wait_s: float = 0.8,
        wait_reconnect: bool = False,
        reconnect_interval_s: float = DEFAULT_RECONNECT_INTERVAL_S,
        max_reconnect_wait_s: float = DEFAULT_MAX_RECONNECT_WAIT_S,
        max_reconnect_probes: int = DEFAULT_MAX_RECONNECT_PROBES,
        probe_timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
        max_online_relogin_cycles: int = DEFAULT_MAX_ONLINE_RELOGIN_CYCLES,
        probe_url: str | None = None,
        proxy_url: str | None = None,
        probe_fn: Callable[[], dict[str, Any]] | None = None,
        foreground_pkg_fn: Callable[[], str | None] | None = None,
        local_ai_diag: bool = False,
        local_ai_timeout_s: float = DEFAULT_LOCAL_AI_TIMEOUT_S,
        out_dir: str = "",
        diagnose_fn: Callable[..., dict[str, Any]] | None = None,
        coord_overrides: dict[str, Sequence[int]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        progress_cb: Callable[[str], None] | None = None,
    ) -> None:
        parsed_tap_retries = _parse_strict_int(max_tap_retries, "max_tap_retries", min_value=0)
        parsed_cold_restarts = _parse_strict_int(max_cold_restarts, "max_cold_restarts", min_value=0)
        parsed_app_launches = _parse_strict_int(max_app_launches, "max_app_launches", min_value=0)
        parsed_popup_stagnation = _parse_strict_int(
            max_popup_back_stagnation, "max_popup_back_stagnation", min_value=1
        )
        parsed_max_steps = _parse_strict_int(max_steps, "max_steps", min_value=1)
        parsed_unknown_streak = _parse_strict_int(max_unknown_streak, "max_unknown_streak", min_value=1)
        parsed_boot_unknown = _parse_strict_int(boot_unknown_streak, "boot_unknown_streak", min_value=1)
        parsed_cold_wait = _parse_strict_float(cold_restart_wait_s, "cold_restart_wait_s", min_value=0.0)
        parsed_post_launch = _parse_strict_float(post_launch_wait_s, "post_launch_wait_s", min_value=0.0)
        parsed_step_wait = _parse_strict_float(step_wait_s, "step_wait_s", min_value=0.0)
        parsed_reconnect_interval = _parse_strict_float(
            reconnect_interval_s, "reconnect_interval_s", min_value=0.0
        )
        parsed_max_reconnect_wait = _parse_strict_float(
            max_reconnect_wait_s, "max_reconnect_wait_s", min_value=0.0
        )
        parsed_max_reconnect_probes = _parse_strict_int(
            max_reconnect_probes, "max_reconnect_probes", min_value=1
        )
        parsed_probe_timeout = _parse_strict_float(
            probe_timeout_s, "probe_timeout_s", min_value=0.0, allow_zero=False
        )
        parsed_online_relogin_cycles = _parse_strict_int(
            max_online_relogin_cycles, "max_online_relogin_cycles", min_value=1
        )
        parsed_local_ai_timeout = _parse_strict_float(
            local_ai_timeout_s, "local_ai_timeout_s", min_value=0.0, allow_zero=False
        )

        self.wait_reconnect = bool(wait_reconnect)
        self.local_ai_diag = bool(local_ai_diag)
        self.local_ai_timeout_s = parsed_local_ai_timeout
        self.out_dir = str(out_dir or "").strip()
        self.diagnose_fn = diagnose_fn
        self.probe_url = str(probe_url).strip() if probe_url is not None and str(probe_url).strip() else None
        self.proxy_url = str(proxy_url).strip() if proxy_url is not None and str(proxy_url).strip() else None
        self.probe_fn = probe_fn
        self.foreground_pkg_fn = foreground_pkg_fn

        # 若开启断线守候或显式传入 probe_url / proxy_url，提前做 scheme 校验（即使 dry-run 也快速拦截非法 URL）
        self.resolved_probe_url = (
            resolve_probe_url(self.probe_url)
            if (self.wait_reconnect or self.probe_url is not None)
            else DEFAULT_CONNECTIVITY_PROBE_URL
        )
        target_scheme = urllib.parse.urlsplit(self.resolved_probe_url).scheme.lower()
        self.resolved_proxy_url = (
            resolve_proxy_url(self.proxy_url, target_scheme=target_scheme)
            if (self.wait_reconnect or self.proxy_url is not None)
            else ""
        )

        self.driver = driver
        self.dry_run = bool(dry_run)
        self.max_tap_retries = parsed_tap_retries
        self.max_cold_restarts = parsed_cold_restarts
        self.max_app_launches = parsed_app_launches
        self.max_popup_back_stagnation = parsed_popup_stagnation
        self.max_steps = parsed_max_steps
        self.max_unknown_streak = parsed_unknown_streak
        self.boot_unknown_streak = parsed_boot_unknown
        self.record_faults = bool(record_faults)
        self.fault_dir = fault_dir
        self.package = resolve_android_package(package)
        self.cold_restart_wait_s = parsed_cold_wait
        self.post_launch_wait_s = parsed_post_launch
        self.step_wait_s = parsed_step_wait
        self.reconnect_interval_s = parsed_reconnect_interval
        self.max_reconnect_wait_s = parsed_max_reconnect_wait
        self.max_reconnect_probes = parsed_max_reconnect_probes
        self.probe_timeout_s = parsed_probe_timeout
        self.max_online_relogin_cycles = parsed_online_relogin_cycles
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        self.progress_cb = progress_cb

        self.coords: dict[str, tuple[int, int]] = dict(DEFAULT_RECOVERY_COORDS)
        if coord_overrides:
            for k, v in coord_overrides.items():
                if isinstance(v, (list, tuple)) and len(v) == 2:
                    self.coords[str(k)] = (int(v[0]), int(v[1]))

    def _emit(self, msg: str) -> None:
        if self.progress_cb is not None:
            self.progress_cb(msg)

    def _require_live_driver(self) -> RecoveryDriverProtocol:
        if self.dry_run:
            raise RecoverySafetyError("DRY_RUN_VIOLATION", "dry_run 模式下严禁触碰实机驱动")
        if self.driver is None:
            raise RecoverySafetyError("DRIVER_NOT_CONFIGURED", "execute 模式必须提供 driver")
        return self.driver

    def _safe_tap(
        self,
        boxes: list[dict[str, Any]],
        xy: tuple[int, int],
        *,
        label: str,
        current_state: str,
        wait_s: float | None = None,
    ) -> None:
        drv = self._require_live_driver()
        ok, hits = check_tap_safety(boxes, xy, label=label, current_state=current_state)
        if not ok:
            raise RecoverySafetyError(
                "FORBIDDEN_TAP_BLOCKED",
                f"安全门禁拦截点击 ({xy[0]}, {xy[1]}) label={label!r}，命中禁词/禁区: {hits}",
                {"xy": list(xy), "label": label, "state": current_state, "hits": hits},
            )
        drv.tap(xy, wait_s=self.step_wait_s if wait_s is None else wait_s, label=label)

    def _safe_back(self, *, label: str, wait_s: float | None = None) -> None:
        drv = self._require_live_driver()
        drv.keyevent_back(wait_s=self.step_wait_s if wait_s is None else wait_s, label=label)

    def _perform_cold_restart(self) -> dict[str, str]:
        drv = self._require_live_driver()
        stop_out = str(drv.force_stop(self.package) or "")
        if self.cold_restart_wait_s > 0:
            self.sleep_fn(self.cold_restart_wait_s)
        launch_out = str(drv.launch_app(self.package) or "")
        if self.post_launch_wait_s > 0:
            self.sleep_fn(self.post_launch_wait_s)
        return {"force_stop_out": stop_out, "launch_out": launch_out}

    def _perform_app_launch(self) -> str:
        drv = self._require_live_driver()
        launch_out = str(drv.launch_app(self.package) or "")
        if self.post_launch_wait_s > 0:
            self.sleep_fn(self.post_launch_wait_s)
        return launch_out

    def _probe_foreground_package(self, drv: RecoveryDriverProtocol) -> str | None:
        """安全探测当前前台包名：探针异常、离线或未实现时静默返回 None，不阻断游戏内恢复。"""
        probe_callable: Callable[[], str | None] | None = self.foreground_pkg_fn
        if probe_callable is None:
            cand = getattr(drv, "get_foreground_package", None)
            if callable(cand):
                probe_callable = cand
        if probe_callable is None:
            return None
        try:
            raw = probe_callable()
        except Exception:
            return None
        if not isinstance(raw, str):
            return None
        pkg = raw.strip()
        if (
            not pkg
            or not _ANDROID_PACKAGE_RE.fullmatch(pkg)
            or pkg.lower() in _IGNORED_SYSTEM_OVERLAY_PACKAGES
        ):
            return None
        return pkg

    def _resolve_failure_screenshot(self, last_frame: Any = None, *, snapshot_path: str = "") -> str:
        """定位或落盘失败现场截图路径（仅在开启 local_ai_diag 时按需落盘，绝不抛出异常）。"""
        try:
            cand_snap = str(snapshot_path or "").strip()
            if cand_snap and os.path.isfile(cand_snap):
                return cand_snap
            if isinstance(last_frame, str) and os.path.isfile(last_frame):
                return last_frame
            if isinstance(last_frame, dict):
                for key in ("image_path", "snapshot_path", "path"):
                    val = str(last_frame.get(key) or "").strip()
                    if val and os.path.isfile(val):
                        return val
            if not self.local_ai_diag:
                return ""
            snap_dir = self.out_dir or os.path.join(ft.resolve_fault_dir(self.fault_dir), "snapshots")
            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
            out_path = os.path.join(snap_dir, f"recovery_diag_{ts_tag}.png")
            if last_frame is not None:
                saved = _persist_frame_png(last_frame, out_path)
                if saved:
                    return saved
            save_fn = getattr(self.driver, "save_snapshot", None)
            if callable(save_fn):
                saved = str(save_fn(out_path, frame=last_frame) or "").strip()
                if saved and os.path.isfile(saved):
                    return saved
            fast_obj = getattr(self.driver, "fast", None)
            capturer = getattr(fast_obj, "capturer", None) if fast_obj is not None else None
            last_cap_path = str(getattr(capturer, "last_path", "") or "").strip()
            if last_cap_path and os.path.isfile(last_cap_path):
                return last_cap_path
        except Exception:
            return ""
        return ""

    def _record_failure_fault(
        self,
        *,
        error_code: str,
        message: str,
        page_state: str,
        ocr_snippet: str,
        action_log: list[dict[str, Any]],
        target: str,
        severity: str = "P0",
        reconnect_probe_log: list[dict[str, Any]] | None = None,
        reconnect_wait_elapsed_s: float = 0.0,
        last_frame: Any = None,
        snapshot_path: str = "",
    ) -> dict[str, Any] | None:
        if self.dry_run or not self.record_faults:
            return None
        repro_parts = [
            f"python e7_recovery.py recover --target {target} --execute",
            f"--max-tap-retries {self.max_tap_retries}",
            f"--max-cold-restarts {self.max_cold_restarts}",
        ]
        if self.wait_reconnect:
            repro_parts.extend(
                [
                    "--wait-reconnect",
                    f"--reconnect-interval-s {self.reconnect_interval_s:g}",
                    f"--max-reconnect-wait-s {self.max_reconnect_wait_s:g}",
                    f"--max-reconnect-probes {self.max_reconnect_probes}",
                ]
            )
        if self.local_ai_diag:
            repro_parts.append("--local-ai-diag")
        repro = " ".join(repro_parts)
        tap_log_payload: list[Any] = list(action_log)
        if reconnect_probe_log:
            tap_log_payload.append(
                {
                    "action": "reconnect_probe_log",
                    "probes_total": len(reconnect_probe_log),
                    "wait_elapsed_s": round(float(reconnect_wait_elapsed_s), 4),
                    "probes": list(reconnect_probe_log),
                }
            )

        resolved_shot = ""
        diag_payload: dict[str, Any] | None = None
        if self.local_ai_diag:
            resolved_shot = self._resolve_failure_screenshot(last_frame, snapshot_path=snapshot_path)
            if resolved_shot and os.path.isfile(resolved_shot):
                context_hint = (
                    f"error_code={error_code}; target={target}; page_state={page_state}; "
                    f"ocr={ocr_snippet[:120]}; msg={message[:120]}"
                )
                diag_callable = self.diagnose_fn or laid.diagnose_unknown_screen
                try:
                    diag_payload = diag_callable(
                        resolved_shot,
                        context_hint,
                        enabled=True,
                        timeout_s=self.local_ai_timeout_s,
                    )
                except Exception as exc:
                    diag_payload = {
                        "schema_version": laid.DIAG_SCHEMA_VERSION,
                        "ok": False,
                        "status": "degraded",
                        "called": True,
                        "advisory_only": True,
                        "fallback": True,
                        "reason": f"diag_hook_error:{type(exc).__name__}",
                        "detail": ft.sanitize_text(str(exc))[:200],
                    }

        try:
            return ft.record_fault(
                script="e7_recovery",
                error_code=error_code,
                message=message,
                page_state=page_state,
                ocr_snippet=ocr_snippet,
                tap_log=tap_log_payload,
                repro_cmd=repro,
                snapshot_path=resolved_shot or snapshot_path,
                severity=severity,
                fault_dir=self.fault_dir,
                local_ai_diag=diag_payload,
            )
        except (TypeError, ValueError) as exc:
            if diag_payload is None:
                raise
            degraded_diag = {
                "schema_version": laid.DIAG_SCHEMA_VERSION,
                "ok": False,
                "status": "degraded",
                "called": True,
                "advisory_only": True,
                "fallback": True,
                "reason": f"diag_serialization_error:{type(exc).__name__}",
                "detail": ft.sanitize_text(str(exc))[:200],
            }
            return ft.record_fault(
                script="e7_recovery",
                error_code=error_code,
                message=message,
                page_state=page_state,
                ocr_snippet=ocr_snippet,
                tap_log=tap_log_payload,
                repro_cmd=repro,
                snapshot_path=resolved_shot or snapshot_path,
                severity=severity,
                fault_dir=self.fault_dir,
                local_ai_diag=degraded_diag,
            )

    def _find_nav_xy(
        self,
        boxes: list[dict[str, Any]],
        keywords: Sequence[str],
        fallback_key: str,
    ) -> tuple[int, int]:
        box = _find_safe_box(boxes, keywords, reject_forbidden=True)
        if box is not None:
            bxy = _box_xy(box)
            if bxy is not None:
                return bxy
        return self.coords[fallback_key]

    def _build_dry_run_plan(self, target: str, t0: float) -> dict[str, Any]:
        step_4_desc = (
            f"冷重启后仍断线时进入有界连线守候：每 {self.reconnect_interval_s:g}s 自动探针检测"
            f"（上限 {self.max_reconnect_probes} 次 / {self.max_reconnect_wait_s:g}s / 连通重登 {self.max_online_relogin_cycles} 轮），"
            "连通即立刻冷重启重登上线，超限 Fail-Closed（RECONNECT_WATCH_TIMEOUT）并写 fault_tracker 反馈单"
            if self.wait_reconnect
            else "冷重启后仍断线/版本服报错立即 Fail-Closed（NETWORK_UNREACHABLE_AFTER_RESTART）并写 fault_tracker 反馈单"
        )
        result: dict[str, Any] = {
            "schema_version": RECOVERY_SCHEMA_VERSION,
            "ok": True,
            "mode": "dry_run",
            "status": "DRY_RUN_PLAN",
            "target": target,
            "target_state": TARGET_STATE_MAP[target],
            "final_state": "DRY_RUN_NOT_EXECUTED",
            "error_code": "",
            "message": "dry-run 演练完成：严格 0 点击、0 am force-stop、0 sleep、0 联网探测、0 外部副作用；传 --execute 可启动实机自愈。",
            "package": self.package,
            "steps_taken": 0,
            "actions_executed": 0,
            "tap_retries_used": 0,
            "cold_restarts_used": 0,
            "app_launches_used": 0,
            "reconnect_probes_total": 0,
            "reconnect_wait_elapsed_s": 0.0,
            "online_relogin_cycles_used": 0,
            "reconnect_probe_log": [],
            "elapsed_s": round(max(0.0, self.clock_fn() - t0), 4),
            "action_log": [],
            "fault_record": None,
            "safety_policy": {
                "dry_run_default": True,
                "zero_side_effects_in_dry_run": True,
                "zero_network_probe_in_dry_run": True,
                "max_tap_retries": self.max_tap_retries,
                "max_cold_restarts": self.max_cold_restarts,
                "max_app_launches": self.max_app_launches,
                "max_popup_back_stagnation": self.max_popup_back_stagnation,
                "max_steps": self.max_steps,
                "forbidden_keywords_count": len(SKYSTONE_FORBIDDEN_KEYWORDS),
                "skystone_and_shop_hard_locked": True,
                "lobby_avatar_guard_enabled": True,
                "launcher_detection_enabled": True,
                "fail_closed_on_app_update_required": True,
                "fail_closed_on_post_restart_network_error": True,
                "wait_reconnect": self.wait_reconnect,
                "reconnect_interval_s": self.reconnect_interval_s,
                "max_reconnect_wait_s": self.max_reconnect_wait_s,
                "max_reconnect_probes": self.max_reconnect_probes,
                "max_online_relogin_cycles": self.max_online_relogin_cycles,
                "probe_timeout_s": self.probe_timeout_s,
                "probe_url": _sanitize_probe_text(self.resolved_probe_url),
                "proxy_configured": bool(self.resolved_proxy_url),
                "local_ai_diag": self.local_ai_diag,
                "local_ai_timeout_s": self.local_ai_timeout_s,
                "local_ai_diag_advisory_only": True,
                "zero_local_ai_call_in_dry_run": True,
            },
            "plan": {
                "step_1": "识别当前画面状态（15 态分类器：含前台包名/桌面检测与客户端强更 Fail-Closed 拦截）",
                "step_2": f"不在前台/桌面受控拉起 {self.package}（上限 {self.max_app_launches} 次）；普通断线弹窗点击重试（上限 {self.max_tap_retries} 次）",
                "step_3": f"连续 2 次 code:301/302、重试耗尽或版本服报错时冷重启 {self.package}（上限 {self.max_cold_restarts} 次）",
                "step_4": step_4_desc,
                "step_5": f"安全关闭登录公告/签到弹窗（严禁误点商店/礼包/天空石，连续 {self.max_popup_back_stagnation} 次无进展 BACK 早停），导航至目标 {target} ({TARGET_STATE_MAP[target]})",
            },
        }
        result["audit_markdown"] = format_recovery_markdown(result)
        return result

    def _navigate_from_ingame(
        self,
        state: str,
        target: str,
        boxes: list[dict[str, Any]],
    ) -> tuple[str, str]:
        """在已进游戏状态下执行一步导航，返回 (action_name, detail)。"""
        # 远征结算页 / 招募页先退回远征主地图
        if state == "EXPEDITION_SETTLE":
            btn = _find_safe_box(boxes, ("远征队列表", "离开", "返回", "确认", "确定"), reject_forbidden=True)
            if btn is not None and _box_xy(btn) is not None:
                xy = _box_xy(btn)
                assert xy is not None
                self._safe_tap(boxes, xy, label="expedition_settle_exit", current_state=state)
                return "tap_settle_exit", f"tap {list(xy)} ({btn['text']})"
            self._safe_back(label="expedition_settle_back")
            return "keyevent_back", "from EXPEDITION_SETTLE"

        if state == "EXPEDITION_RECRUIT":
            btn = _find_safe_box(boxes, ("取消", "关闭", "返回"), reject_forbidden=True)
            if btn is not None and _box_xy(btn) is not None:
                xy = _box_xy(btn)
                assert xy is not None
                self._safe_tap(boxes, xy, label="expedition_recruit_exit", current_state=state)
                return "tap_recruit_exit", f"tap {list(xy)} ({btn['text']})"
            self._safe_back(label="expedition_recruit_back")
            return "keyevent_back", "from EXPEDITION_RECRUIT"

        if target == "lobby":
            self._safe_back(label=f"back_to_lobby_from_{state}")
            return "keyevent_back", f"navigate toward LOBBY from {state}"

        if target == "battle":
            if state == "LOBBY":
                xy = self._find_nav_xy(boxes, ("战斗",), "lobby_battle")
                self._safe_tap(boxes, xy, label="lobby_to_battle", current_state=state)
                return "tap_battle", f"tap {list(xy)}"
            self._safe_back(label=f"back_to_battle_from_{state}")
            return "keyevent_back", f"navigate toward BATTLE_MENU from {state}"

        if target == "season":
            if state == "LOBBY":
                xy = self._find_nav_xy(boxes, ("战斗",), "lobby_battle")
                self._safe_tap(boxes, xy, label="lobby_to_battle", current_state=state)
                return "tap_battle", f"tap {list(xy)}"
            if state == "BATTLE_MENU":
                xy = self._find_nav_xy(boxes, ("赛季",), "battle_tab_season")
                self._safe_tap(boxes, xy, label="battle_to_season", current_state=state)
                return "tap_season", f"tap {list(xy)}"
            self._safe_back(label=f"back_to_season_from_{state}")
            return "keyevent_back", f"navigate toward SEASON_LOBBY from {state}"

        if target == "expedition_map":
            if state == "LOBBY":
                xy = self._find_nav_xy(boxes, ("战斗",), "lobby_battle")
                self._safe_tap(boxes, xy, label="lobby_to_battle", current_state=state)
                return "tap_battle", f"tap {list(xy)}"
            if state == "BATTLE_MENU":
                xy = self._find_nav_xy(boxes, ("赛季",), "battle_tab_season")
                self._safe_tap(boxes, xy, label="battle_to_season", current_state=state)
                return "tap_season", f"tap {list(xy)}"
            if state == "SEASON_LOBBY":
                xy = self._find_nav_xy(boxes, ("远征队",), "season_expedition")
                self._safe_tap(boxes, xy, label="season_to_expedition", current_state=state)
                return "tap_expedition", f"tap {list(xy)}"
            self._safe_back(label=f"back_to_expedition_from_{state}")
            return "keyevent_back", f"navigate toward EXPEDITION_MAP from {state}"

        if target == "guild_war":
            if state == "LOBBY":
                xy = self._find_nav_xy(boxes, ("骑士团",), "lobby_guild")
                self._safe_tap(boxes, xy, label="lobby_to_guild", current_state=state)
                return "tap_guild", f"tap {list(xy)}"
            if state == "GUILD_LOBBY":
                xy = self._find_nav_xy(boxes, ("骑士团团战", "团战"), "guild_war_entry")
                self._safe_tap(boxes, xy, label="guild_to_war", current_state=state)
                return "tap_guild_war", f"tap {list(xy)}"
            self._safe_back(label=f"back_to_guild_war_from_{state}")
            return "keyevent_back", f"navigate toward GUILD_WAR from {state}"

        raise ValueError(f"未知目标: {target!r}")

    def recover(self, target: str = "lobby") -> dict[str, Any]:
        """执行分级异常恢复并导航到目标页面。"""
        clean_target = str(target or "lobby").strip().lower()
        if clean_target not in VALID_TARGETS:
            raise ValueError(f"不支持的目标 target={target!r}，必须为 {VALID_TARGETS} 之一")

        t0 = self.clock_fn()
        if self.dry_run:
            return self._build_dry_run_plan(clean_target, t0)

        drv = self._require_live_driver()
        goal_state = TARGET_STATE_MAP[clean_target]

        action_log: list[dict[str, Any]] = []
        reconnect_probe_log: list[dict[str, Any]] = []
        reconnect_wait_elapsed_s = 0.0
        online_relogin_cycles = 0
        tap_retries_used = 0
        cold_restarts_used = 0
        app_launches_used = 0
        cycle_cold_restarts_used = 0
        actions_executed = 0
        consecutive_code_errors = 0
        restarted_for_network = False
        in_cold_boot_phase = False
        pending_nav_transition = False
        title_tap_streak = 0
        unknown_streak = 0
        popup_streak = 0
        popup_back_same_sig_streak = 0
        last_popup_back_tokens: frozenset[str] = frozenset()
        last_state = "UNKNOWN"
        last_snippet = ""
        last_frame: Any = None
        max_total_steps = (
            self.max_steps * (1 + self.max_online_relogin_cycles)
            if self.wait_reconnect
            else self.max_steps
        )
        cycle_steps = 0
        total_steps = 0

        def _finalize(
            *,
            ok: bool,
            status: str,
            error_code: str,
            message: str,
            steps_taken: int,
            fault_record: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            res: dict[str, Any] = {
                "schema_version": RECOVERY_SCHEMA_VERSION,
                "ok": ok,
                "mode": "execute",
                "status": status,
                "target": clean_target,
                "target_state": goal_state,
                "final_state": last_state,
                "error_code": error_code,
                "message": message,
                "package": self.package,
                "steps_taken": steps_taken,
                "actions_executed": actions_executed,
                "tap_retries_used": tap_retries_used,
                "cold_restarts_used": cold_restarts_used,
                "app_launches_used": app_launches_used,
                "reconnect_probes_total": len(reconnect_probe_log),
                "reconnect_wait_elapsed_s": round(reconnect_wait_elapsed_s, 4),
                "online_relogin_cycles_used": online_relogin_cycles,
                "reconnect_probe_log": list(reconnect_probe_log),
                "elapsed_s": round(max(0.0, self.clock_fn() - t0), 4),
                "action_log": action_log,
                "fault_record": fault_record,
                "safety_policy": {
                    "dry_run_default": True,
                    "skystone_and_shop_hard_locked": True,
                    "max_tap_retries": self.max_tap_retries,
                    "max_cold_restarts": self.max_cold_restarts,
                    "max_app_launches": self.max_app_launches,
                    "max_popup_back_stagnation": self.max_popup_back_stagnation,
                    "max_steps": self.max_steps,
                    "launcher_detection_enabled": True,
                    "fail_closed_on_app_update_required": True,
                    "wait_reconnect": self.wait_reconnect,
                    "reconnect_interval_s": self.reconnect_interval_s,
                    "max_reconnect_wait_s": self.max_reconnect_wait_s,
                    "max_reconnect_probes": self.max_reconnect_probes,
                    "max_online_relogin_cycles": self.max_online_relogin_cycles,
                    "local_ai_diag": self.local_ai_diag,
                    "local_ai_timeout_s": self.local_ai_timeout_s,
                    "local_ai_diag_advisory_only": True,
                },
            }
            res["audit_markdown"] = format_recovery_markdown(res)
            return res

        def _fail_or_wait_reconnect(
            *,
            step_no: int,
            state_name: str,
            default_err_code: str,
            default_msg: str,
            detail_tag: str = "",
        ) -> dict[str, Any] | None:
            """遇到网络断联上限时：未开启 wait_reconnect 立即 Fail-Closed；开启后进入有界 3 分钟连线守候。"""
            nonlocal reconnect_wait_elapsed_s, online_relogin_cycles
            nonlocal tap_retries_used, cold_restarts_used, cycle_cold_restarts_used
            nonlocal actions_executed, consecutive_code_errors, restarted_for_network
            nonlocal in_cold_boot_phase, pending_nav_transition, title_tap_streak, unknown_streak, popup_streak
            nonlocal popup_back_same_sig_streak, last_popup_back_tokens
            nonlocal cycle_steps

            if not (self.wait_reconnect and default_err_code == "NETWORK_UNREACHABLE_AFTER_RESTART"):
                action_log.append(
                    {
                        "step": step_no,
                        "state": state_name,
                        "action": "fail_closed",
                        "detail": detail_tag or default_err_code,
                    }
                )
                fault = self._record_failure_fault(
                    error_code=default_err_code,
                    message=default_msg,
                    page_state=state_name,
                    ocr_snippet=last_snippet,
                    action_log=action_log,
                    target=clean_target,
                    severity="P0",
                    reconnect_probe_log=reconnect_probe_log,
                    reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                    last_frame=last_frame,
                )
                return _finalize(
                    ok=False,
                    status="FAILED",
                    error_code=default_err_code,
                    message=default_msg,
                    steps_taken=step_no,
                    fault_record=fault,
                )

            # 防死循环上限 1：连通后重登上线连续失败上限
            if online_relogin_cycles >= self.max_online_relogin_cycles:
                err_code = "RECONNECT_WATCH_TIMEOUT"
                msg = (
                    f"连通性探针报通后重登上线连续失败达到上限 "
                    f"({online_relogin_cycles}/{self.max_online_relogin_cycles} 轮)，"
                    f"累计探针 {len(reconnect_probe_log)} 次，已 Fail-Closed 终止。"
                )
                action_log.append(
                    {
                        "step": step_no,
                        "state": state_name,
                        "action": "reconnect_watch_timeout",
                        "detail": (
                            f"MAX_ONLINE_RELOGIN_CYCLES_EXCEEDED "
                            f"({online_relogin_cycles}/{self.max_online_relogin_cycles})"
                        ),
                    }
                )
                fault = self._record_failure_fault(
                    error_code=err_code,
                    message=msg,
                    page_state=state_name,
                    ocr_snippet=last_snippet,
                    action_log=action_log,
                    target=clean_target,
                    severity="P0",
                    reconnect_probe_log=reconnect_probe_log,
                    reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                    last_frame=last_frame,
                )
                return _finalize(
                    ok=False,
                    status="FAILED",
                    error_code=err_code,
                    message=msg,
                    steps_taken=step_no,
                    fault_record=fault,
                )

            # 防死循环上限 2：剩余探针次数 / 剩余守候总时长
            remaining_probes = self.max_reconnect_probes - len(reconnect_probe_log)
            remaining_wait_s = max(0.0, self.max_reconnect_wait_s - reconnect_wait_elapsed_s)
            if remaining_probes <= 0 or (
                (self.reconnect_interval_s > 0 or self.max_reconnect_wait_s > 0) and remaining_wait_s <= 0.0
            ):
                reason_code = (
                    "MAX_RECONNECT_PROBES_EXCEEDED"
                    if remaining_probes <= 0
                    else "MAX_RECONNECT_WAIT_EXCEEDED"
                )
                err_code = "RECONNECT_WATCH_TIMEOUT"
                msg = (
                    f"断线连线守候达到上限（{reason_code}，"
                    f"probes={len(reconnect_probe_log)}/{self.max_reconnect_probes}，"
                    f"wait={reconnect_wait_elapsed_s:.1f}s/{self.max_reconnect_wait_s:.1f}s），已 Fail-Closed 终止。"
                )
                action_log.append(
                    {
                        "step": step_no,
                        "state": state_name,
                        "action": "reconnect_watch_timeout",
                        "detail": reason_code,
                    }
                )
                fault = self._record_failure_fault(
                    error_code=err_code,
                    message=msg,
                    page_state=state_name,
                    ocr_snippet=last_snippet,
                    action_log=action_log,
                    target=clean_target,
                    severity="P0",
                    reconnect_probe_log=reconnect_probe_log,
                    reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                    last_frame=last_frame,
                )
                return _finalize(
                    ok=False,
                    status="FAILED",
                    error_code=err_code,
                    message=msg,
                    steps_taken=step_no,
                    fault_record=fault,
                )

            watch_res = wait_for_connectivity(
                reconnect_interval_s=self.reconnect_interval_s,
                max_reconnect_wait_s=remaining_wait_s,
                max_reconnect_probes=remaining_probes,
                probe_url=self.probe_url,
                proxy_url=self.proxy_url,
                probe_timeout_s=self.probe_timeout_s,
                probe_fn=self.probe_fn,
                sleep_fn=self.sleep_fn,
                clock_fn=self.clock_fn,
                progress_cb=self.progress_cb,
                attempt_offset=len(reconnect_probe_log),
            )
            reconnect_probe_log.extend(watch_res["probe_log"])
            reconnect_wait_elapsed_s += float(watch_res["elapsed_s"])

            if not watch_res["online"]:
                err_code = "RECONNECT_WATCH_TIMEOUT"
                reason_code = str(watch_res.get("reason") or "RECONNECT_WATCH_TIMEOUT")
                msg = (
                    f"断线连线守候超时仍未连通（{reason_code}，"
                    f"probes={len(reconnect_probe_log)}/{self.max_reconnect_probes}，"
                    f"wait={reconnect_wait_elapsed_s:.1f}s/{self.max_reconnect_wait_s:.1f}s），已 Fail-Closed 终止。"
                )
                action_log.append(
                    {
                        "step": step_no,
                        "state": state_name,
                        "action": "reconnect_watch_timeout",
                        "detail": f"{reason_code} (probes={len(reconnect_probe_log)})",
                    }
                )
                fault = self._record_failure_fault(
                    error_code=err_code,
                    message=msg,
                    page_state=state_name,
                    ocr_snippet=last_snippet,
                    action_log=action_log,
                    target=clean_target,
                    severity="P0",
                    reconnect_probe_log=reconnect_probe_log,
                    reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                    last_frame=last_frame,
                )
                return _finalize(
                    ok=False,
                    status="FAILED",
                    error_code=err_code,
                    message=msg,
                    steps_taken=step_no,
                    fault_record=fault,
                )

            # 一旦连通：立即重置本轮步数与网络重试/冷重启计数并立刻冷重启重登上线
            online_relogin_cycles += 1
            cycle_steps = 0
            tap_retries_used = 0
            consecutive_code_errors = 0
            cycle_cold_restarts_used = 0
            pending_nav_transition = False
            title_tap_streak = 0
            unknown_streak = 0
            popup_streak = 0
            popup_back_same_sig_streak = 0
            last_popup_back_tokens = frozenset()

            self._perform_cold_restart()
            cold_restarts_used += 1
            cycle_cold_restarts_used = 1
            actions_executed += 1
            restarted_for_network = True
            in_cold_boot_phase = True
            last_probe = reconnect_probe_log[-1] if reconnect_probe_log else {}
            action_log.append(
                {
                    "step": step_no,
                    "state": state_name,
                    "action": "reconnect_online_cold_restart",
                    "detail": (
                        f"probe #{last_probe.get('attempt', len(reconnect_probe_log))} online "
                        f"(HTTP {last_probe.get('status_code')}), cycle {online_relogin_cycles}/{self.max_online_relogin_cycles}, "
                        f"force-stop & launch {self.package}"
                    ),
                }
            )
            return None

        while cycle_steps < self.max_steps and total_steps < max_total_steps:
            total_steps += 1
            cycle_steps += 1
            step = total_steps
            frame = drv.snap()
            last_frame = frame
            fg_pkg = self._probe_foreground_package(drv)
            fg_mismatch = bool(fg_pkg and fg_pkg.lower() != self.package.lower())
            try:
                raw_boxes = drv.ocr_boxes(frame)
            except RecoverySafetyError as exc:
                if fg_mismatch and exc.code == "RESOLUTION_MISMATCH":
                    raw_boxes = []
                else:
                    raise
            norm_boxes = _normalize_boxes(raw_boxes)
            frame_info: dict[str, Any] = {"target_package": self.package}
            if fg_pkg is not None:
                frame_info["foreground_package"] = fg_pkg
            cls = classify_recovery_screen(norm_boxes, frame_info=frame_info)
            state = cls["state"]
            last_state = state
            last_snippet = cls["ocr_snippet"]

            if state != "LOGIN_POPUP":
                popup_back_same_sig_streak = 0
                last_popup_back_tokens = frozenset()

            if self.wait_reconnect:
                self._emit(
                    f"[recover] cycle_step={cycle_steps}/{self.max_steps} "
                    f"total={total_steps}/{max_total_steps} state={state} code={cls['error_code']}"
                )
            else:
                self._emit(f"[recover] step={step}/{self.max_steps} state={state} code={cls['error_code']}")

            if state == goal_state:
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "reached_target",
                        "detail": f"已到达目标状态 {goal_state}",
                    }
                )
                return _finalize(
                    ok=True,
                    status="RECOVERED",
                    error_code="",
                    message=f"成功恢复并到达目标页面 {clean_target} ({goal_state})",
                    steps_taken=step,
                )

            # ---- 0. 客户端强制更新弹窗：立即 Fail-Closed（严禁点击跳转/BACK/冷重启/连线等待）----
            if state == "APP_UPDATE_REQUIRED":
                err_code = "APP_UPDATE_REQUIRED"
                msg = (
                    f"检测到客户端强制更新弹窗（package={self.package}），"
                    "请人工前往应用商店更新客户端后重试；已立即 Fail-Closed 终止（0 点击、0 重启、0 联网等待）。"
                )
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "fail_closed",
                        "detail": f"{err_code} (matched={cls.get('matched_keywords', [])[:6]})",
                    }
                )
                fault = self._record_failure_fault(
                    error_code=err_code,
                    message=msg,
                    page_state=state,
                    ocr_snippet=last_snippet,
                    action_log=action_log,
                    target=clean_target,
                    severity="P0",
                    reconnect_probe_log=reconnect_probe_log,
                    reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                    last_frame=last_frame,
                )
                return _finalize(
                    ok=False,
                    status="FAILED",
                    error_code=err_code,
                    message=msg,
                    steps_taken=step,
                    fault_record=fault,
                )

            # ---- 0.5. 应用不在前台 / 安卓桌面：受控拉起目标游戏包名并设上限防闪退死循环 ----
            if state == "APP_NOT_IN_FOREGROUND":
                pending_nav_transition = False
                title_tap_streak = 0
                unknown_streak = 0
                popup_streak = 0
                consecutive_code_errors = 0
                if app_launches_used >= self.max_app_launches:
                    err_code = "APP_LAUNCH_LIMIT_EXCEEDED"
                    msg = (
                        f"应用不在前台且受控拉起达到上限（{app_launches_used}/{self.max_app_launches}，"
                        f"package={self.package}），疑似闪退或包未就绪，已 Fail-Closed 终止。"
                    )
                    action_log.append(
                        {
                            "step": step,
                            "state": state,
                            "action": "fail_closed",
                            "detail": f"{err_code} ({app_launches_used}/{self.max_app_launches})",
                        }
                    )
                    fault = self._record_failure_fault(
                        error_code=err_code,
                        message=msg,
                        page_state=state,
                        ocr_snippet=last_snippet,
                        action_log=action_log,
                        target=clean_target,
                        severity="P1",
                        reconnect_probe_log=reconnect_probe_log,
                        reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                        last_frame=last_frame,
                    )
                    return _finalize(
                        ok=False,
                        status="FAILED",
                        error_code=err_code,
                        message=msg,
                        steps_taken=step,
                        fault_record=fault,
                    )

                self._perform_app_launch()
                app_launches_used += 1
                actions_executed += 1
                in_cold_boot_phase = True
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "launch_app",
                        "detail": (
                            f"launch {self.package} ({app_launches_used}/{self.max_app_launches}, "
                            f"matched={cls.get('matched_keywords', [])[:4]})"
                        ),
                    }
                )
                continue

            # ---- A. 严重网络/版本服错误 ----
            if state == "VERSION_SERVER_ERROR":
                in_cold_boot_phase = False
                pending_nav_transition = False
                title_tap_streak = 0
                unknown_streak = 0
                popup_streak = 0
                if cycle_cold_restarts_used >= self.max_cold_restarts:
                    err_code = (
                        "NETWORK_UNREACHABLE_AFTER_RESTART"
                        if cold_restarts_used > 0
                        else "COLD_RESTART_BUDGET_EXHAUSTED"
                    )
                    msg = (
                        "冷重启后仍无法连接至版本服务器，"
                        "确认为网络/代理节点或官方维护故障，已 Fail-Closed 终止。"
                    )
                    terminal = _fail_or_wait_reconnect(
                        step_no=step,
                        state_name=state,
                        default_err_code=err_code,
                        default_msg=msg,
                    )
                    if terminal is not None:
                        return terminal
                    continue

                self._perform_cold_restart()
                cold_restarts_used += 1
                cycle_cold_restarts_used += 1
                actions_executed += 1
                restarted_for_network = True
                in_cold_boot_phase = True
                tap_retries_used = 0
                consecutive_code_errors = 0
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "cold_restart",
                        "detail": f"force-stop & launch {self.package} ({cycle_cold_restarts_used}/{self.max_cold_restarts})",
                    }
                )
                continue

            # ---- B. code:301 / code:302 网络错误码 ----
            if state == "NETWORK_CODE_ERROR":
                in_cold_boot_phase = False
                pending_nav_transition = False
                title_tap_streak = 0
                unknown_streak = 0
                popup_streak = 0
                consecutive_code_errors += 1
                code_tag = cls.get("error_code") or "unknown"

                if restarted_for_network and cycle_cold_restarts_used >= self.max_cold_restarts:
                    err_code = "NETWORK_UNREACHABLE_AFTER_RESTART"
                    msg = (
                        f"冷重启后仍持续返回网络错误 code:{code_tag}，"
                        "确认为网络/代理节点或官方维护故障，已 Fail-Closed 终止。"
                    )
                    terminal = _fail_or_wait_reconnect(
                        step_no=step,
                        state_name=state,
                        default_err_code=err_code,
                        default_msg=msg,
                        detail_tag=f"{err_code} (code:{code_tag})",
                    )
                    if terminal is not None:
                        return terminal
                    continue

                need_restart = consecutive_code_errors >= 2 or tap_retries_used >= self.max_tap_retries
                if need_restart:
                    if cycle_cold_restarts_used < self.max_cold_restarts:
                        self._perform_cold_restart()
                        cold_restarts_used += 1
                        cycle_cold_restarts_used += 1
                        actions_executed += 1
                        restarted_for_network = True
                        in_cold_boot_phase = True
                        tap_retries_used = 0
                        consecutive_code_errors = 0
                        action_log.append(
                            {
                                "step": step,
                                "state": state,
                                "action": "cold_restart",
                                "detail": f"code:{code_tag} 连续触发冷重启 ({cycle_cold_restarts_used}/{self.max_cold_restarts})",
                            }
                        )
                        continue
                    err_code = (
                        "NETWORK_UNREACHABLE_AFTER_RESTART"
                        if cold_restarts_used > 0
                        else "COLD_RESTART_BUDGET_EXHAUSTED"
                    )
                    msg = f"code:{code_tag} 重试与冷重启预算耗尽（max_cold_restarts={self.max_cold_restarts}）"
                    terminal = _fail_or_wait_reconnect(
                        step_no=step,
                        state_name=state,
                        default_err_code=err_code,
                        default_msg=msg,
                    )
                    if terminal is not None:
                        return terminal
                    continue

                # 首次遇 code:301/302 且有 tap 重试额度：尝试 1 次点击重试，若复现立即升级冷重启
                retry_xy = cls["retry_xy"] or self.coords["retry_default"]
                self._safe_tap(norm_boxes, retry_xy, label=f"network_code_{code_tag}_retry", current_state=state)
                tap_retries_used += 1
                actions_executed += 1
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "tap_retry",
                        "detail": f"code:{code_tag} tap {list(retry_xy)} ({tap_retries_used}/{self.max_tap_retries})",
                    }
                )
                continue

            # ---- C. 普通网络断线重试弹窗 ----
            if state == "NETWORK_RETRY_POPUP":
                in_cold_boot_phase = False
                pending_nav_transition = False
                title_tap_streak = 0
                unknown_streak = 0
                popup_streak = 0
                consecutive_code_errors = 0
                if tap_retries_used < self.max_tap_retries:
                    retry_xy = cls["retry_xy"] or self.coords["retry_default"]
                    self._safe_tap(norm_boxes, retry_xy, label="network_popup_retry", current_state=state)
                    tap_retries_used += 1
                    actions_executed += 1
                    action_log.append(
                        {
                            "step": step,
                            "state": state,
                            "action": "tap_retry",
                            "detail": f"tap {list(retry_xy)} ({tap_retries_used}/{self.max_tap_retries})",
                        }
                    )
                    continue

                if cycle_cold_restarts_used < self.max_cold_restarts:
                    self._perform_cold_restart()
                    cold_restarts_used += 1
                    cycle_cold_restarts_used += 1
                    actions_executed += 1
                    restarted_for_network = True
                    in_cold_boot_phase = True
                    tap_retries_used = 0
                    action_log.append(
                        {
                            "step": step,
                            "state": state,
                            "action": "cold_restart",
                            "detail": f"重试耗尽升级冷重启 {self.package} ({cycle_cold_restarts_used}/{self.max_cold_restarts})",
                        }
                    )
                    continue

                err_code = (
                    "NETWORK_UNREACHABLE_AFTER_RESTART"
                    if (restarted_for_network or cold_restarts_used > 0)
                    else "NETWORK_RETRY_EXHAUSTED"
                )
                msg = f"网络重试与冷重启均耗尽仍断线（tap_retries={tap_retries_used}, cold_restarts={cold_restarts_used}）"
                terminal = _fail_or_wait_reconnect(
                    step_no=step,
                    state_name=state,
                    default_err_code=err_code,
                    default_msg=msg,
                )
                if terminal is not None:
                    return terminal
                continue

            # ---- D. 标题页（轻触进入；点后进入大厅加载黑屏同样享有 boot_unknown_streak 宽容窗口）----
            if state == "TITLE_SCREEN":
                pending_nav_transition = False
                unknown_streak = 0
                popup_streak = 0
                consecutive_code_errors = 0
                title_tap_streak += 1
                xy = self.coords["title_tap"]
                title_wait_s = max(self.step_wait_s * 2.5, 2.0) if title_tap_streak >= 6 else self.step_wait_s
                self._safe_tap(norm_boxes, xy, label="title_screen_enter", current_state=state, wait_s=title_wait_s)
                in_cold_boot_phase = True
                actions_executed += 1
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "tap_title",
                        "detail": f"tap {list(xy)} (streak={title_tap_streak}, wait_s={title_wait_s:.2f})",
                    }
                )
                continue

            # ---- E. 登录公告 / 签到 / 推送弹窗（含商店防误买守卫与导航过渡帧单帧确认防误踢）----
            if state == "LOGIN_POPUP":
                in_cold_boot_phase = False
                title_tap_streak = 0
                unknown_streak = 0
                consecutive_code_errors = 0
                close_xy = cls.get("close_xy")
                forbidden_popup = bool(cls.get("forbidden_popup"))
                strong_popup = bool(cls.get("strong_popup"))

                # 刚执行正向页面导航后若首帧仅命中弱信号（无强促销/价签/强弹窗词、无关闭按钮），
                # 先静默等待 1 帧确认落地，避免半渲染过渡帧误按 BACK 被踢回大厅；次帧仍判定弹窗则立即安全关闭。
                if pending_nav_transition and not strong_popup and close_xy is None:
                    pending_nav_transition = False
                    if self.step_wait_s > 0:
                        self.sleep_fn(self.step_wait_s)
                    action_log.append(
                        {
                            "step": step,
                            "state": state,
                            "action": "wait_transition",
                            "detail": (
                                f"defer weak popup during nav transition "
                                f"(forbidden_popup={forbidden_popup}, matched={cls.get('matched_keywords', [])[:6]})"
                            ),
                        }
                    )
                    continue

                pending_nav_transition = False
                popup_streak += 1

                # 若存在明确安全关闭坐标且弹窗连续处理次数不高，校验后点击；否则一律走 keyevent_back
                if close_xy is not None and popup_streak <= 3:
                    safe_ok, hits = check_tap_safety(norm_boxes, close_xy, label="popup_safe_close", current_state=state)
                    if safe_ok:
                        popup_back_same_sig_streak = 0
                        last_popup_back_tokens = frozenset()
                        self._safe_tap(norm_boxes, close_xy, label="popup_safe_close", current_state=state)
                        actions_executed += 1
                        action_log.append(
                            {
                                "step": step,
                                "state": state,
                                "action": "tap_popup_close",
                                "detail": f"safe close at {list(close_xy)} (forbidden_popup={forbidden_popup})",
                            }
                        )
                        continue
                    action_log.append(
                        {
                            "step": step,
                            "state": state,
                            "action": "guard_blocked_popup_tap",
                            "detail": f"blocked {list(close_xy)} hits={hits}, fallback keyevent_back",
                        }
                    )

                cur_popup_tokens = _screen_token_set(norm_boxes)
                if _screen_signatures_similar(cur_popup_tokens, last_popup_back_tokens):
                    popup_back_same_sig_streak += 1
                    if popup_back_same_sig_streak >= self.max_popup_back_stagnation:
                        err_code = "POPUP_DISMISS_STALLED"
                        msg = (
                            f"连续 {popup_back_same_sig_streak} 次在 LOGIN_POPUP 执行 BACK 后画面无任何变化"
                            f"（上限 {self.max_popup_back_stagnation}），已早停 Fail-Closed 终止。"
                        )
                        action_log.append(
                            {
                                "step": step,
                                "state": state,
                                "action": "fail_closed",
                                "detail": (
                                    f"{err_code} (unchanged_backs={popup_back_same_sig_streak}/"
                                    f"{self.max_popup_back_stagnation})"
                                ),
                            }
                        )
                        fault = self._record_failure_fault(
                            error_code=err_code,
                            message=msg,
                            page_state=state,
                            ocr_snippet=last_snippet,
                            action_log=action_log,
                            target=clean_target,
                            severity="P1",
                            reconnect_probe_log=reconnect_probe_log,
                            reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
                            last_frame=last_frame,
                        )
                        return _finalize(
                            ok=False,
                            status="FAILED",
                            error_code=err_code,
                            message=msg,
                            steps_taken=step,
                            fault_record=fault,
                        )
                else:
                    last_popup_back_tokens = cur_popup_tokens
                    popup_back_same_sig_streak = 0

                self._safe_back(label="popup_keyevent_back")
                actions_executed += 1
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "keyevent_back",
                        "detail": (
                            f"dismiss popup safely via BACK "
                            f"(forbidden_popup={forbidden_popup}, matched={cls.get('matched_keywords', [])[:6]})"
                        ),
                    }
                )
                continue

            # ---- F. 未知页 / 黑屏 / 加载中（冷重启启动阶段采用宽容 boot_unknown_streak）----
            if state == "UNKNOWN":
                unknown_streak += 1
                eff_unknown_limit = self.boot_unknown_streak if in_cold_boot_phase else self.max_unknown_streak
                if unknown_streak >= eff_unknown_limit:
                    err_code = "UNKNOWN_SCREEN_TIMEOUT"
                    msg = (
                        f"连续 {unknown_streak} 步处于未知/加载/黑屏界面"
                        f"（上限 {eff_unknown_limit}，boot_phase={in_cold_boot_phase}），已 Fail-Closed 终止。"
                    )
                    action_log.append({"step": step, "state": state, "action": "fail_closed", "detail": err_code})
                    fault = self._record_failure_fault(
                        error_code=err_code,
                        message=msg,
                        page_state=state,
                        ocr_snippet=last_snippet,
                        action_log=action_log,
                        target=clean_target,
                        severity="P1",
                        last_frame=last_frame,
                    )
                    return _finalize(
                        ok=False,
                        status="FAILED",
                        error_code=err_code,
                        message=msg,
                        steps_taken=step,
                        fault_record=fault,
                    )
                if self.step_wait_s > 0:
                    self.sleep_fn(self.step_wait_s)
                action_log.append(
                    {
                        "step": step,
                        "state": state,
                        "action": "wait_loading",
                        "detail": f"unknown streak {unknown_streak}/{eff_unknown_limit} (boot_phase={in_cold_boot_phase})",
                    }
                )
                continue

            # ---- G. 已进入游戏内可识别界面：重置断线计数并按目标导航 ----
            in_cold_boot_phase = False
            title_tap_streak = 0
            unknown_streak = 0
            popup_streak = 0
            popup_back_same_sig_streak = 0
            last_popup_back_tokens = frozenset()
            consecutive_code_errors = 0
            restarted_for_network = False
            tap_retries_used = 0

            act_name, detail = self._navigate_from_ingame(state, clean_target, norm_boxes)
            pending_nav_transition = act_name in (
                "tap_battle",
                "tap_season",
                "tap_expedition",
                "tap_guild",
                "tap_guild_war",
            )
            actions_executed += 1
            action_log.append({"step": step, "state": state, "action": act_name, "detail": detail})

        # 超出步数上限熔断（单轮 cycle_steps 或总步数 max_total_steps）
        err_code = "MAX_STEPS_EXCEEDED"
        msg = (
            f"超过最大恢复步数上限（cycle_steps={cycle_steps}/{self.max_steps}, "
            f"total_steps={total_steps}/{max_total_steps}），最终停留在 {last_state}，未到达 {goal_state}。"
        )
        action_log.append({"step": total_steps, "state": last_state, "action": "fail_closed", "detail": err_code})
        fault = self._record_failure_fault(
            error_code=err_code,
            message=msg,
            page_state=last_state,
            ocr_snippet=last_snippet,
            action_log=action_log,
            target=clean_target,
            severity="P1",
            reconnect_probe_log=reconnect_probe_log,
            reconnect_wait_elapsed_s=reconnect_wait_elapsed_s,
            last_frame=last_frame,
        )
        return _finalize(
            ok=False,
            status="FAILED",
            error_code=err_code,
            message=msg,
            steps_taken=total_steps,
            fault_record=fault,
        )


# ============================================================================
# CLI 挂钩契约（register_subparser / run_cli / main）
# ============================================================================


def _write_text_file(path: str, content: str) -> None:
    if not path:
        return
    ft._atomic_write_text(path, content)


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `recover` 子命令。"""
    p = subparsers.add_parser(
        "recover",
        help="《第七史诗》重登/断线/弹窗分级自愈与目标导航（默认 --dry-run，0 点击 0 重启）",
    )
    p.add_argument(
        "--target",
        choices=list(VALID_TARGETS),
        default="lobby",
        help="恢复后导航目标页面（lobby / battle / season / expedition_map / guild_war，默认 lobby）",
    )
    p.add_argument("--dry-run", action="store_true", help="只输出恢复计划与安全声明（默认开启，0 副作用）")
    p.add_argument("--execute", action="store_true", help="显式开启实机执行模式")
    p.add_argument("--max-tap-retries", type=int, default=2, help="普通网络重试弹窗最大点击次数（默认 2）")
    p.add_argument("--max-cold-restarts", type=int, default=1, help="最大冷重启次数硬上限（默认 1）")
    p.add_argument(
        "--max-app-launches",
        type=int,
        default=DEFAULT_MAX_APP_LAUNCHES,
        help=f"应用不在前台/安卓桌面时受控拉起最大次数上限（默认 {DEFAULT_MAX_APP_LAUNCHES}）",
    )
    p.add_argument(
        "--max-popup-back-stagnation",
        type=int,
        default=DEFAULT_MAX_POPUP_BACK_STAGNATION,
        help=f"LOGIN_POPUP 连续无进展 BACK 早停阈值（默认 {DEFAULT_MAX_POPUP_BACK_STAGNATION}）",
    )
    p.add_argument("--max-steps", type=int, default=25, help="最大状态机步数熔断上限（默认 25）")
    p.add_argument("--post-launch-wait", type=float, default=8.0, help="冷重启 launch_app 后的启动等待秒数（默认 8.0）")
    p.add_argument("--boot-unknown-streak", type=int, default=20, help="冷重启启动阶段宽容未知/黑屏步数上限（默认 20）")
    p.add_argument(
        "--wait-reconnect",
        action="store_true",
        help="冷重启后仍断线时开启每 3 分钟自动连线检测，连通即立刻冷重启重登上线（默认关闭保持 Fail-Closed）",
    )
    p.add_argument(
        "--reconnect-interval-s",
        type=float,
        default=DEFAULT_RECONNECT_INTERVAL_S,
        help=f"断线连线探针轮询间隔秒数（默认 {int(DEFAULT_RECONNECT_INTERVAL_S)}，即 3 分钟）",
    )
    p.add_argument(
        "--max-reconnect-wait-s",
        type=float,
        default=DEFAULT_MAX_RECONNECT_WAIT_S,
        help=f"断线连线守候总时长硬上限秒数（默认 {int(DEFAULT_MAX_RECONNECT_WAIT_S)}，即 60 分钟）",
    )
    p.add_argument(
        "--max-reconnect-probes",
        type=int,
        default=DEFAULT_MAX_RECONNECT_PROBES,
        help=f"断线连线探针最大次数硬上限（默认 {DEFAULT_MAX_RECONNECT_PROBES}）",
    )
    p.add_argument(
        "--probe-url",
        default=None,
        help=f"覆盖连通性探针 URL（默认读 {ENV_CONNECTIVITY_PROBE_URL} 或 {DEFAULT_CONNECTIVITY_PROBE_URL}，仅允许 http/https）",
    )
    p.add_argument(
        "--proxy-url",
        default=None,
        help=f"覆盖探针代理 URL（默认读 {ENV_PROXY_URL} > HTTPS_PROXY/HTTP_PROXY > 直连，严禁硬编码私有端口）",
    )
    p.add_argument(
        "--record-faults",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="失败时是否自动写入 fault_tracker 反馈单（默认开启，可用 --no-record-faults 关闭）",
    )
    p.add_argument(
        "--local-ai-diag",
        action="store_true",
        default=False,
        help="可选开启 weicoz-local-ai-suite 失败现场只读视觉诊断附注写入故障单（默认关闭，绝不用于点击或消费决策）",
    )
    p.add_argument(
        "--local-ai-timeout",
        type=float,
        default=DEFAULT_LOCAL_AI_TIMEOUT_S,
        help=f"可选本地视觉诊断单次总超时预算秒数（默认 {DEFAULT_LOCAL_AI_TIMEOUT_S:g}）",
    )
    p.add_argument("--fault-dir", default=None, help="覆盖故障单存储目录（默认 E7_FAULT_DIR）")
    p.add_argument("--package", default="", help="Android 游戏包名（默认 E7_ANDROID_PACKAGE 或 com.stove.epic7.google）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log", "--md-out"):
        p.add_argument(flag, default="")
    p.add_argument("--json-out", action="store_true", help="输出标准 JSON 格式审计结果")
    return p


def run_cli(args: Any, *, driver: RecoveryDriverProtocol | None = None) -> int:
    """`recover` 子命令统一执行入口（兼容 e7_cli.py 与独立脚本运行）。"""
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    target = str(getattr(args, "target", "lobby") or "lobby").strip().lower()
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    md_out = str(getattr(args, "md_out", "") or "").strip()
    json_out = bool(getattr(args, "json_out", False))

    # --dry-run 时默认零落盘：仅 --execute 才由 --out-dir 自动派生审计路径；显式传 --audit-log/--md-out 除外
    if is_execute and not audit_log and out_dir:
        ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
        audit_log = os.path.join(out_dir, f"recovery_audit_{ts_tag}.json")

    owns_driver = False
    eff_driver = driver
    try:
        if eff_driver is None and is_execute:
            inst_raw = getattr(args, "nemu_instance_id", "")
            eff_driver = LiveRecoveryDriver(
                adb=str(getattr(args, "adb", "") or "").strip(),
                serial=str(getattr(args, "serial", "") or "").strip(),
                nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                nemu_instance_id=int(inst_raw) if str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
            owns_driver = True

        runner = E7RecoveryRunner(
            eff_driver,
            dry_run=not is_execute,
            max_tap_retries=getattr(args, "max_tap_retries", 2),
            max_cold_restarts=getattr(args, "max_cold_restarts", 1),
            max_app_launches=getattr(args, "max_app_launches", DEFAULT_MAX_APP_LAUNCHES),
            max_popup_back_stagnation=getattr(
                args, "max_popup_back_stagnation", DEFAULT_MAX_POPUP_BACK_STAGNATION
            ),
            max_steps=getattr(args, "max_steps", 25),
            boot_unknown_streak=getattr(args, "boot_unknown_streak", 20),
            post_launch_wait_s=getattr(args, "post_launch_wait", 8.0),
            wait_reconnect=bool(getattr(args, "wait_reconnect", False)),
            reconnect_interval_s=getattr(args, "reconnect_interval_s", DEFAULT_RECONNECT_INTERVAL_S),
            max_reconnect_wait_s=getattr(args, "max_reconnect_wait_s", DEFAULT_MAX_RECONNECT_WAIT_S),
            max_reconnect_probes=getattr(args, "max_reconnect_probes", DEFAULT_MAX_RECONNECT_PROBES),
            probe_url=getattr(args, "probe_url", None),
            proxy_url=getattr(args, "proxy_url", None),
            record_faults=bool(getattr(args, "record_faults", True)),
            local_ai_diag=bool(getattr(args, "local_ai_diag", False)),
            local_ai_timeout_s=getattr(args, "local_ai_timeout", DEFAULT_LOCAL_AI_TIMEOUT_S),
            out_dir=out_dir,
            fault_dir=getattr(args, "fault_dir", None),
            package=str(getattr(args, "package", "") or ""),
            progress_cb=(None if json_out else (lambda msg: ft.safe_print_text(msg, flush=True))),
        )
        res = runner.recover(target=target)

        if audit_log:
            _write_text_file(audit_log, json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        if md_out:
            _write_text_file(md_out, res.get("audit_markdown", ""))

        if json_out:
            ft.safe_print_json(res)
        else:
            ft.safe_print_text(
                f"[recover] mode={res['mode']} target={res['target']} ok={res['ok']} "
                f"status={res['status']} final={res['final_state']} actions={res['actions_executed']} "
                f"restarts={res['cold_restarts_used']} probes={res.get('reconnect_probes_total', 0)}"
            )
        return 0 if res.get("ok") else 1
    except (RecoverySafetyError, ValueError, TypeError, OSError) as exc:
        safe_err = ft.sanitize_text(str(exc))
        err = {
            "schema_version": RECOVERY_SCHEMA_VERSION,
            "mode": "execute" if is_execute else "dry_run",
            "target": target,
            "ok": False,
            "status": "ERROR",
            "error_code": getattr(exc, "code", "INVALID_CONFIG"),
            "error": safe_err,
        }
        if audit_log:
            _write_text_file(audit_log, json.dumps(err, ensure_ascii=False, indent=2) + "\n")
        if json_out:
            ft.safe_print_json(err)
        else:
            ft.safe_print_text(f"[recover] 中止: {safe_err}", stream=sys.stderr)
        return 1
    finally:
        if owns_driver and eff_driver is not None:
            eff_driver.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》重登/异常自愈状态机 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    ft.configure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or (raw_argv[0] != "recover" and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["recover", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
