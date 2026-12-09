#!/usr/bin/env python3
"""《第七史诗》纯只读零消耗实屏巡检器（v1.10.0，开源零硬编码）。

严格只读、零资源消耗、Fail-Closed（绝不将未读到的数据伪装成 0 或已完成）：
1. 免费换装与大厅 Buff 巡检（inspect_buffs / --buffs）+ 换装前置门禁 assert_free_unequip()；
2. 当季「星座的祝福」6 座 30 槽实屏采录（inspect_blessing_slots / --blessing-slots），
   导出完全兼容 regear_pipeline.py 与 regear_report.py Check #12 的标准 blessing_slots.json；
3. 活动中心逐页逐档核验（inspect_events / --events），严禁未逐档确认全部 claimed 即判完成；
4. 大厅核心资产与背包/保管箱容量采数（inspect_resources / --resources），解析失败返回 null 而非 0；
5. 统一只读导航护栏（动作白名单 + 写操作禁词熔断 + 弹窗自动关闭返回），默认 --dry-run，
   支持 --mock-frames-dir 离线解析与 --execute 实时只读采数。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import struct
import sys
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_fast_driver as fd

INSPECTOR_SCHEMA_VERSION: str = "1.10.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION

# ---------------------------------------------------------------------------
# 1. 只读护栏常量（动作白名单 & 写操作禁词黑名单）
# ---------------------------------------------------------------------------

SAFE_READONLY_ACTIONS: frozenset[str] = frozenset(
    {
        "snap_only",
        "open_buff_popup",
        "scroll_buff_popup",
        "close_popup",
        "navigate_back",
        "open_battle",
        "open_battle_season",
        "open_constellation_trial",
        "open_blessing",
        "select_constellation_emblem",
        "select_constellation_tab",
        "scroll_blessing",
        "open_events",
        "select_event_tab",
        "scroll_event_list",
        "scroll_event_detail",
        "open_event_detail",
        "open_bag_capacity",
        "open_vault_capacity",
    }
)

# 严禁在只读巡检过程中触碰的任何写操作/消耗类词条（简体/繁体/英文）
FORBIDDEN_WRITE_KEYWORDS: tuple[str, ...] = (
    "全部领取",
    "一键领取",
    "领取奖励",
    "领取",
    "領取",
    "确认购买",
    "购买",
    "購買",
    "支付",
    "消耗",
    "恢复行动力",
    "使用生命之叶",
    "生命之叶恢复",
    "天空石购买",
    "解除装备",
    "更换装备",
    "出售",
    "萃取",
    "强化",
    "重铸",
    "重置祝福",
    "确认重置",
    "传送英雄",
    "删除",
    "丢弃",
    "召唤",
    "claim all",
    "claim reward",
    "claim",
    "receive all",
    "receive",
    "purchase",
    "buy now",
    "buy",
    "unequip",
    "sell",
    "extract",
    "enhance",
    "reforge",
    "reset blessing",
    "delete",
    "summon",
)

# 弹窗级高危写操作确认提示（出现即必须立刻中止或取消退出）
HAZARD_POPUP_KEYWORDS: tuple[str, ...] = (
    "确认购买",
    "是否购买",
    "是否消耗",
    "确认消耗",
    "恢复行动力",
    "行动力不足",
    "使用生命之叶",
    "使用天空石",
    "解除装备费用",
    "确认解除装备",
    "确认重置",
    "重置星座的祝福",
    "要萃取装备",
    "要出售装备",
    "confirm purchase",
    "insufficient energy",
    "spend skystone",
    "unequip cost",
)

SAFE_EXIT_ACTIONS: frozenset[str] = frozenset({"close_popup", "navigate_back"})
SAFE_EXIT_TEXT_HINTS: tuple[str, ...] = ("关闭", "点击关闭", "返回", "取消", "close", "back", "cancel")

# 大厅专属左侧导航锚点（同时命中「秘密商店」+「史诗通行券」即确认位于大厅；
# 大厅左上 (39, 30) 为玩家头像而非返回键，严禁在大厅点击 (39, 30)！）
LOBBY_ANCHOR_ROI: tuple[int, int, int, int] = (0, 120, 110, 620)
LOBBY_ANCHOR_KEYWORDS: tuple[str, str] = ("秘密商店", "史诗通行券")

# 当季「精灵圆舞曲」6 座星盘纹章默认巡检顺序
BLESSING_STARMAP_ORDER: tuple[str, ...] = ("gemini", "leo", "sagittarius", "aries", "libra", "virgo")

# 1280x720 国际服简体中文实屏标定只读导航与裁剪 ROI（仅含只读视图、翻页与安全关闭坐标）
INSPECT_COORDS: dict[str, Any] = {
    "lobby_buff_bar_tap": (189, 101),
    "buff_popup_scroll_start": (640, 560),
    "buff_popup_scroll_end": (640, 220),
    "popup_close_safe": (640, 694),
    "popup_close_top_right": (1186, 78),
    "back_top_left": (39, 30),
    "lobby_avatar_forbidden": (39, 30),
    "lobby_battle_tap": (1210, 324),
    "battle_season_tap": (308, 120),
    "season_constellation_trial_tap": (431, 321),
    "trial_hub_blessing_tap": (738, 621),
    "lobby_event_banner_tap": (108, 224),
    "event_list_scroll_start": (220, 560),
    "event_list_scroll_end": (220, 220),
    "event_detail_scroll_start": (820, 560),
    "event_detail_scroll_end": (820, 220),
    "blessing_tab_scroll_start": (1050, 360),
    "blessing_tab_scroll_end": (260, 360),
    # 星座祝福 6 座星盘主页（非横排页签！按 双子/狮子/射手/白羊/天秤/处女 纹章中心排列）
    "blessing_constellation_tabs": (
        (350, 220),
        (970, 220),
        (157, 410),
        (1168, 410),
        (422, 560),
        (884, 560),
    ),
    "blessing_constellation_emblems": {
        "gemini": (350, 220),
        "leo": (970, 220),
        "sagittarius": (157, 410),
        "aries": (1168, 410),
        "libra": (422, 560),
        "virgo": (884, 560),
    },
    "lobby_bag_icon_tap": (1118, 36),
    "bag_vault_tab_tap": (55, 660),
}

LOBBY_TOP_BAR_ROIS: dict[str, tuple[int, int, int, int]] = {
    "arena_flags": (610, 14, 682, 47),
    "energy": (681, 14, 793, 50),
    "skystone": (825, 18, 905, 50),
    "buff_button": (161, 92, 213, 111),
    "left_menu": LOBBY_ANCHOR_ROI,
}

BATTLE_HERO_TOP_BAR_ROIS: dict[str, tuple[int, int, int, int]] = {
    "gold": (660, 18, 795, 50),
}

BUFF_ROIS: dict[str, tuple[int, int, int, int]] = {
    "lobby_top_buff_bar": (150, 86, 225, 118),
    "buff_popup_panel": (145, 95, 1135, 650),
    "buff_popup_close": (592, 683, 688, 705),
}

# 5 个圆形祝福槽位内图标搜索 ROI（相对各 slot_card 左上角，32x32 容差窗适配 20x20 实拍模板）
# 职业图标在圆槽左上角（中心 23+76i, 172），属性图标在圆槽右上角（中心 74+76i, 172）
BLESSING_SLOT_ICON_OFFSETS: dict[str, tuple[int, int, int, int]] = {
    "role": (0, 2, 32, 34),
    "attribute": (48, 2, 80, 34),
}

BLESSING_ROIS: dict[str, Any] = {
    "header": (15, 98, 220, 138),
    "points": (240, 98, 370, 138),
    "score_and_tier": (100, 260, 300, 385),
    "total_score": (165, 291, 237, 320),
    "active_level": (159, 349, 245, 377),
    "trial_hub_blessing_btn": (687, 605, 789, 637),
    # 左上 5 个圆形槽位（水平等距 pitch=76px，各 80x84px；Slot 4/5 底部带橙色 X2 徽章）
    "slot_cards": (
        (8, 154, 88, 238),
        (84, 154, 164, 238),
        (160, 154, 240, 238),
        (236, 154, 316, 238),
        (312, 154, 392, 238),
    ),
    "x2_badges": (
        (257, 220, 295, 235),
        (333, 220, 371, 235),
    ),
    "slot_icon_offsets": BLESSING_SLOT_ICON_OFFSETS,
}

EVENT_ROIS: dict[str, tuple[int, int, int, int]] = {
    "event_list_panel": (40, 100, 410, 660),
    "event_detail_header": (430, 95, 1230, 200),
    "event_detail_body": (430, 200, 1230, 660),
}

# 大厅顶栏仅展示旗帜/行动力/天空石，绝不展示金币；金币须在战斗或英雄页 (660,18,795,50) 读取
RESOURCE_ROIS: dict[str, dict[str, Any]] = {
    "gold": {
        "label_zh": "金币",
        "kind": "int",
        "page": "battle_or_hero",
        "roi": (660, 18, 795, 50),
        "fallback_roi": (650, 12, 805, 54),
    },
    "skystone": {
        "label_zh": "天空石",
        "kind": "int",
        "page": "lobby",
        "roi": (825, 18, 905, 50),
        "fallback_roi": (818, 12, 912, 54),
    },
    "leif": {
        "label_zh": "生命之叶",
        "kind": "int",
        "page": "hero_or_stamina",
        "roi": (445, 14, 540, 52),
        "fallback_roi": (435, 10, 550, 56),
    },
    "energy": {
        "label_zh": "行动力",
        "kind": "energy",
        "page": "lobby",
        "roi": (681, 14, 793, 50),
        "fallback_roi": (675, 10, 800, 54),
    },
    "covenant_bookmarks": {
        "label_zh": "誓约书签",
        "kind": "int",
        "page": "summon_or_shop",
        "roi": (555, 56, 700, 94),
        "fallback_roi": (540, 52, 715, 98),
    },
    "mystic_medals": {
        "label_zh": "神秘奖牌",
        "kind": "int",
        "page": "summon_or_shop",
        "roi": (720, 56, 875, 94),
        "fallback_roi": (705, 52, 890, 98),
    },
    "equipment_bag": {
        "label_zh": "装备背包",
        "kind": "capacity",
        "page": "bag",
        "roi": (1020, 86, 1165, 126),
        "fallback_roi": (990, 80, 1185, 132),
    },
    "equipment_vault": {
        "label_zh": "装备保管箱",
        "kind": "capacity",
        "page": "vault",
        "roi": (1020, 86, 1165, 126),
        "fallback_roi": (990, 80, 1185, 132),
    },
}

# ---------------------------------------------------------------------------
# 2. 领域常量（与 regear_report.py / regear_pipeline.py Check #12 完全对齐）
# ---------------------------------------------------------------------------

BLESSING_CONSTELLATION_COUNT: int = 6
BLESSING_SLOTS_PER_CONSTELLATION: int = 5
BLESSING_DEFAULT_EXPECTED_SLOTS: int = 30
BLESSING_SKIP_UNIVERSAL_EXPECTED_SLOTS: int = 25
BLESSING_NIGHTMARE_MIN_ES: int = 1600

# 每座 5 槽默认倍率：前 3 槽 1x，后 2 槽 2x
BLESSING_DEFAULT_MULTIPLIERS: tuple[int, ...] = (1, 1, 1, 2, 2)

# 星座祝福槽位纯图标模板目录、键名与默认 ZNCC 阈值（Fail-Closed）
DEFAULT_BLESSING_ICONS_DIR: str = os.path.join(os.path.dirname(SCRIPT_DIR), "references", "blessing_icons")
BLESSING_ATTR_ICON_KEYS: tuple[str, ...] = ("fire", "ice", "earth", "light", "dark")
BLESSING_ROLE_ICON_KEYS: tuple[str, ...] = ("knight", "warrior", "thief", "ranger", "mage", "soul_weaver")
BLESSING_ICON_DEFAULT_MIN_SCORE: float = 0.78
BLESSING_ICON_DEFAULT_MIN_MARGIN: float = 0.06
BLESSING_ICON_NO_ICON_MAX_SCORE: float = 0.55
BLESSING_ICON_STATUS_MATCHED: str = "MATCHED"
BLESSING_ICON_STATUS_UNRESTRICTED: str = "UNRESTRICTED"
BLESSING_ICON_STATUS_LOW_CONFIDENCE: str = "LOW_CONFIDENCE"
BLESSING_ICON_STATUS_MISSING_TEMPLATE: str = "MISSING_TEMPLATE"

_BLESSING_ATTR_ICON_FILE_ALIASES: dict[str, tuple[str, ...]] = {
    "fire": ("attr_fire.png",),
    "ice": ("attr_ice.png",),
    "earth": ("attr_earth.png", "attr_wind.png"),
    "light": ("attr_light.png",),
    "dark": ("attr_dark.png",),
}
_BLESSING_ROLE_ICON_FILE_ALIASES: dict[str, tuple[str, ...]] = {
    "knight": ("role_knight.png",),
    "warrior": ("role_warrior.png",),
    "thief": ("role_thief.png", "role_assassin.png"),
    "ranger": ("role_ranger.png",),
    "mage": ("role_mage.png",),
    "soul_weaver": ("role_soul_weaver.png", "role_manauser.png"),
}

_ANY_TOKENS: frozenset[str] = frozenset({"any", "all", "*", "不限", "任意", "无限制", "通用", "全部"})

_ELEMENT_ALIASES: dict[str, str] = {
    "fire": "fire",
    "火": "fire",
    "火系": "fire",
    "火属性": "fire",
    "火焰": "fire",
    "ice": "ice",
    "water": "ice",
    "寒气": "ice",
    "寒氣": "ice",
    "水": "ice",
    "水系": "ice",
    "水属性": "ice",
    "冰": "ice",
    "wind": "wind",
    "earth": "wind",
    "自然": "wind",
    "自然属性": "wind",
    "木": "wind",
    "木系": "wind",
    "木属性": "wind",
    "light": "light",
    "光": "light",
    "光系": "light",
    "光属性": "light",
    "光明": "light",
    "dark": "dark",
    "暗": "dark",
    "暗系": "dark",
    "暗属性": "dark",
    "黑暗": "dark",
}

_ROLE_ALIASES: dict[str, str] = {
    "warrior": "warrior",
    "战士": "warrior",
    "戰士": "warrior",
    "knight": "knight",
    "骑士": "knight",
    "騎士": "knight",
    "assassin": "assassin",
    "thief": "assassin",
    "盗贼": "assassin",
    "盜賊": "assassin",
    "刺客": "assassin",
    "ranger": "ranger",
    "射手": "ranger",
    "mage": "mage",
    "魔导士": "mage",
    "魔導士": "mage",
    "法师": "mage",
    "manauser": "manauser",
    "mana_user": "manauser",
    "mana-user": "manauser",
    "soulweaver": "manauser",
    "soul_weaver": "manauser",
    "soul-weaver": "manauser",
    "soul weaver": "manauser",
    "sw": "manauser",
    "精灵师": "manauser",
    "精靈師": "manauser",
}

_ZODIAC_ALIASES: dict[str, str] = {
    "aries": "aries",
    "ram": "aries",
    "白羊座": "aries",
    "白羊": "aries",
    "牡羊座": "aries",
    "牡羊": "aries",
    "taurus": "taurus",
    "bull": "taurus",
    "金牛座": "taurus",
    "金牛": "taurus",
    "gemini": "gemini",
    "twins": "gemini",
    "双子座": "gemini",
    "雙子座": "gemini",
    "双子": "gemini",
    "cancer": "cancer",
    "crab": "cancer",
    "巨蟹座": "cancer",
    "巨蟹": "cancer",
    "leo": "leo",
    "lion": "leo",
    "狮子座": "leo",
    "獅子座": "leo",
    "狮子": "leo",
    "virgo": "virgo",
    "maiden": "virgo",
    "处女座": "virgo",
    "處女座": "virgo",
    "处女": "virgo",
    "室女座": "virgo",
    "libra": "libra",
    "scales": "libra",
    "天秤座": "libra",
    "天秤": "libra",
    "天平座": "libra",
    "scorpio": "scorpio",
    "scorpion": "scorpio",
    "scorpius": "scorpio",
    "天蝎座": "scorpio",
    "天蠍座": "scorpio",
    "天蝎": "scorpio",
    "sagittarius": "sagittarius",
    "archer": "sagittarius",
    "射手座": "sagittarius",
    "人马座": "sagittarius",
    "人馬座": "sagittarius",
    "capricorn": "capricorn",
    "capricornus": "capricorn",
    "goat": "capricorn",
    "摩羯座": "capricorn",
    "魔羯座": "capricorn",
    "摩羯": "capricorn",
    "山羊座": "capricorn",
    "aquarius": "aquarius",
    "waterbearer": "aquarius",
    "water_bearer": "aquarius",
    "water-bearer": "aquarius",
    "water bearer": "aquarius",
    "水瓶座": "aquarius",
    "水瓶": "aquarius",
    "宝瓶座": "aquarius",
    "pisces": "pisces",
    "fish": "pisces",
    "双鱼座": "pisces",
    "雙魚座": "pisces",
    "双鱼": "pisces",
}

ZODIAC_ZH_LABELS: dict[str, str] = {
    "aries": "白羊座",
    "taurus": "金牛座",
    "gemini": "双子座",
    "cancer": "巨蟹座",
    "leo": "狮子座",
    "virgo": "处女座",
    "libra": "天秤座",
    "scorpio": "天蝎座",
    "sagittarius": "射手座",
    "capricorn": "摩羯座",
    "aquarius": "水瓶座",
    "pisces": "双鱼座",
}

ZODIAC_EN_TITLE: dict[str, str] = {k: k.capitalize() for k in ZODIAC_ZH_LABELS}

# 活动中心严格 6 分类状态
EVENT_STATUS_CLAIMED: str = "claimed"
EVENT_STATUS_CLAIMABLE: str = "claimable"
EVENT_STATUS_IN_PROGRESS: str = "in_progress"
EVENT_STATUS_COMPLETED_UNVERIFIED: str = "completed_unverified"
EVENT_STATUS_EXPIRED: str = "expired"
EVENT_STATUS_UNKNOWN: str = "unknown"

EVENT_VALID_STATUSES: frozenset[str] = frozenset(
    {
        EVENT_STATUS_CLAIMED,
        EVENT_STATUS_CLAIMABLE,
        EVENT_STATUS_IN_PROGRESS,
        EVENT_STATUS_COMPLETED_UNVERIFIED,
        EVENT_STATUS_EXPIRED,
        EVENT_STATUS_UNKNOWN,
    }
)

EVENT_STATUS_ZH: dict[str, str] = {
    EVENT_STATUS_CLAIMED: "已领取",
    EVENT_STATUS_CLAIMABLE: "可领取/待领",
    EVENT_STATUS_IN_PROGRESS: "进行中",
    EVENT_STATUS_COMPLETED_UNVERIFIED: "仅见完成（未逐档核实）",
    EVENT_STATUS_EXPIRED: "已结束",
    EVENT_STATUS_UNKNOWN: "未知（待核实）",
}

DEFAULT_URGENT_DAYS: float = 3.0
DEFAULT_FREE_UNEQUIP_MIN_CONFIDENCE: float = 0.70

# ---------------------------------------------------------------------------
# 3. 异常定义与只读护栏
# ---------------------------------------------------------------------------


class ScreenInspectorError(RuntimeError):
    """实屏巡检器基础异常。"""

    def __init__(self, message: str, *, code: str = "INSPECTOR_ERROR", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ReadOnlyViolationError(ScreenInspectorError):
    """只读护栏熔断异常（非法动作名或目标区命中写操作禁词）。"""

    def __init__(self, message: str, *, code: str = "READONLY_VIOLATION", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, details=details)


def _compact_lower(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).lower()


def _nospace_lower(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "").strip()).lower()


def find_forbidden_write_keywords(text: str) -> list[str]:
    """检测文本是否命中任何写操作/资源消耗禁词。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    compact = _compact_lower(raw)
    nospace = _nospace_lower(raw)
    hits: list[str] = []
    for kw in FORBIDDEN_WRITE_KEYWORDS:
        kw_low = kw.lower()
        if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
            if kw_low in nospace:
                hits.append(kw)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", compact):
                hits.append(kw)
    return hits


def find_hazard_popup_keywords(ocr_lines: Sequence[str]) -> list[str]:
    """检测整页 OCR 是否出现高危写操作/消耗二次确认弹窗。"""
    joined = " | ".join(str(x or "") for x in ocr_lines)
    compact = _compact_lower(joined)
    nospace = _nospace_lower(joined)
    hits: list[str] = []
    for kw in HAZARD_POPUP_KEYWORDS:
        kw_low = kw.lower()
        if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
            if kw_low in nospace:
                hits.append(kw)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", compact):
                hits.append(kw)
    return hits


class ReadOnlyGuard:
    """严格只读导航护栏：白名单动作 + 目标文本禁词熔断 + dry_run 零点击硬锁。"""

    def __init__(self, *, dry_run: bool = True) -> None:
        self.dry_run = bool(dry_run)
        self.planned_actions: list[dict[str, Any]] = []
        self.executed_actions: list[dict[str, Any]] = []
        self.blocked_events: list[dict[str, Any]] = []

    def assert_action_allowed(self, action: str) -> None:
        if action not in SAFE_READONLY_ACTIONS:
            evt = {"action": action, "code": "DISALLOWED_ACTION"}
            self.blocked_events.append(evt)
            raise ReadOnlyViolationError(
                f"只读护栏熔断：动作 '{action}' 不在只读白名单中，严禁执行",
                code="DISALLOWED_ACTION",
                details=evt,
            )

    def assert_text_safe_to_tap(self, action: str, text: str) -> None:
        hits = find_forbidden_write_keywords(text)
        if not hits:
            return
        # 即使是关闭/返回动作，也严禁点击写着写操作禁词的按钮（例如「领取并关闭」）
        evt = {"action": action, "text": text, "matched_keywords": hits, "code": "FORBIDDEN_WRITE_KEYWORD"}
        self.blocked_events.append(evt)
        raise ReadOnlyViolationError(
            f"只读护栏熔断：动作 '{action}' 目标文本命中写操作禁词 {hits}（原文: {text!r}）",
            code="FORBIDDEN_WRITE_KEYWORD",
            details=evt,
        )

    def assert_popup_safe(self, ocr_lines: Sequence[str], *, context: str = "") -> None:
        hits = find_hazard_popup_keywords(ocr_lines)
        if hits:
            evt = {"context": context, "matched_keywords": hits, "code": "HAZARD_POPUP_DETECTED"}
            self.blocked_events.append(evt)
            raise ReadOnlyViolationError(
                f"只读护栏熔断：检测到高危消耗/写操作确认弹窗 {hits}（上下文: {context or 'unknown'}）",
                code="HAZARD_POPUP_DETECTED",
                details=evt,
            )

    def safe_tap(
        self,
        driver: Any,
        action: str,
        xy: tuple[int, int],
        *,
        label_text: str = "",
        check_box: tuple[int, int, int, int] | None = None,
        wait_s: float = 0.15,
        desc: str = "",
    ) -> dict[str, Any]:
        """受只读白名单与禁词双重保护的安全点击。"""
        self.assert_action_allowed(action)
        observed_text = str(label_text or "").strip()
        if observed_text:
            self.assert_text_safe_to_tap(action, observed_text)

        record = {
            "type": "tap",
            "action": action,
            "xy": [int(xy[0]), int(xy[1])],
            "desc": desc,
            "dry_run": self.dry_run,
        }
        if self.dry_run:
            self.planned_actions.append(record)
            return record

        if driver is None:
            raise ScreenInspectorError("实时执行模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

        # 实机点击前若提供了校验区域且未显式给文本，则先 OCR 目标按钮做禁词熔断
        if check_box is not None and not observed_text and hasattr(driver, "ocr_line"):
            try:
                observed_text = str(driver.ocr_line(check_box) or "").strip()
            except Exception:
                observed_text = ""
            if observed_text:
                record["observed_text"] = observed_text
                self.assert_text_safe_to_tap(action, observed_text)

        driver.tap((int(xy[0]), int(xy[1])), wait_s=wait_s)
        self.executed_actions.append(record)
        return record

    def safe_swipe(
        self,
        driver: Any,
        action: str,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        *,
        duration_ms: int = 320,
        wait_s: float = 0.30,
        desc: str = "",
    ) -> dict[str, Any]:
        """受只读白名单保护的安全滑动（仅限翻页浏览）。"""
        self.assert_action_allowed(action)
        record = {
            "type": "swipe",
            "action": action,
            "start_xy": [int(start_xy[0]), int(start_xy[1])],
            "end_xy": [int(end_xy[0]), int(end_xy[1])],
            "duration_ms": int(duration_ms),
            "desc": desc,
            "dry_run": self.dry_run,
        }
        if self.dry_run:
            self.planned_actions.append(record)
            return record

        if driver is None:
            raise ScreenInspectorError("实时执行模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

        driver.swipe(
            (int(start_xy[0]), int(start_xy[1])),
            (int(end_xy[0]), int(end_xy[1])),
            duration_ms=int(duration_ms),
            wait_s=wait_s,
        )
        self.executed_actions.append(record)
        return record

    def summary(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "readonly_enforced": True,
            "planned_count": len(self.planned_actions),
            "executed_count": len(self.executed_actions),
            "blocked_count": len(self.blocked_events),
            "planned_actions": list(self.planned_actions),
            "executed_actions": list(self.executed_actions),
            "blocked_events": list(self.blocked_events),
        }


# ---------------------------------------------------------------------------
# 4. 通用解析辅助与离线 Mock 帧加载器
# ---------------------------------------------------------------------------


def _normalize_ocr_entries(entries: Sequence[Any] | str | None) -> list[dict[str, Any]]:
    """标准化 OCR 行列表为 [{'text': str, 'confidence': float | None, 'confidence_source': str}]。

    严禁对缺少真实置信度来源的纯文本伪造 0.90 高置信度。
    """
    if entries is None:
        return []
    if isinstance(entries, str):
        raw_parts = [p.strip() for p in re.split(r"[\r\n|]+", entries) if p.strip()]
        return [{"text": p, "confidence": None, "confidence_source": "missing"} for p in raw_parts]
    out: list[dict[str, Any]] = []
    for item in entries:
        if isinstance(item, str):
            txt = item.strip()
            if txt:
                out.append({"text": txt, "confidence": None, "confidence_source": "missing"})
        elif isinstance(item, Mapping):
            txt = str(item.get("text") or item.get("ocr_text") or "").strip()
            if not txt:
                continue
            has_conf = ("confidence" in item and item.get("confidence") is not None) or (
                "score" in item and item.get("score") is not None
            )
            conf: float | None = None
            conf_src = str(item.get("confidence_source") or ("ocr" if has_conf else "missing"))
            if has_conf:
                conf_raw = item.get("confidence") if item.get("confidence") is not None else item.get("score")
                try:
                    conf = max(0.0, min(1.0, float(conf_raw)))
                except (TypeError, ValueError):
                    conf = 0.0
            entry: dict[str, Any] = {
                "text": txt,
                "confidence": conf,
                "confidence_source": conf_src,
            }
            for coord_key in ("cx", "cy", "box"):
                if coord_key in item and item.get(coord_key) is not None:
                    entry[coord_key] = item[coord_key]
            out.append(entry)
        elif isinstance(item, (tuple, list)) and item:
            txt = str(item[0] or "").strip()
            if not txt:
                continue
            conf_val: float | None = None
            conf_src = "missing"
            if len(item) >= 2 and item[1] is not None:
                conf_src = "ocr"
                try:
                    conf_val = max(0.0, min(1.0, float(item[1])))
                except (TypeError, ValueError):
                    conf_val = 0.0
            out.append({"text": txt, "confidence": conf_val, "confidence_source": conf_src})
    return out


def _read_json_if_exists(path: str) -> Any:
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_mock_section(mock_frames_dir: str, section: str) -> tuple[Any, str]:
    """从 --mock-frames-dir 读取指定模块离线 mock 帧（支持分文件 JSON、manifest.json 与 PNG）。"""
    if not mock_frames_dir:
        return None, ""
    if not os.path.isdir(mock_frames_dir):
        raise FileNotFoundError(f"离线 mock 帧目录不存在: {mock_frames_dir}")

    candidates = [
        os.path.join(mock_frames_dir, f"{section}.json"),
        os.path.join(mock_frames_dir, f"{section.replace('_', '-')}.json"),
    ]
    for cand in candidates:
        data = _read_json_if_exists(cand)
        if data is not None:
            return data, cand

    manifest_path = os.path.join(mock_frames_dir, "manifest.json")
    manifest = _read_json_if_exists(manifest_path)
    if isinstance(manifest, dict) and section in manifest:
        return manifest[section], f"{manifest_path}#{section}"

    # 分页 JSON 自动聚合（如 blessing_1.json..blessing_6.json / event_1.json..）
    prefix = "blessing_" if section == "blessing_slots" else ("event_" if section == "events" else f"{section}_")
    numbered = sorted(
        f for f in os.listdir(mock_frames_dir) if f.startswith(prefix) and f.endswith(".json")
    )
    if numbered:
        items = [_read_json_if_exists(os.path.join(mock_frames_dir, fname)) for fname in numbered]
        return items, os.path.join(mock_frames_dir, f"{prefix}*.json")

    # 若存在同名 PNG，则返回路径交由上层按 ROI OCR 解析
    png_path = os.path.join(mock_frames_dir, f"{section}.png")
    if os.path.isfile(png_path):
        return {"png_path": png_path}, png_path

    return None, ""


def parse_countdown_text(text: str) -> tuple[str | None, int | None]:
    """解析常见倒计时字符串，返回 (规范化原文片段, 剩余秒数)；无法解析时返回 (None, None)。"""
    raw = str(text or "").strip()
    if not raw:
        return None, None

    # 1. HH:MM:SS 或 DD:HH:MM:SS
    m_colon = re.search(r"(?<!\d)(\d{1,3}):(\d{1,2}):(\d{2})(?!\d)", raw)
    if m_colon:
        h, m, s = int(m_colon.group(1)), int(m_colon.group(2)), int(m_colon.group(3))
        if m < 60 and s < 60:
            return m_colon.group(0), h * 3600 + m * 60 + s

    # 2. 中文单位：X天 Y小时 Z分 W秒（避免全可选分组在索引 0 产生空匹配）
    zh_re = re.compile(
        r"(?:(\d+)\s*[天日]\s*)?(?:(\d+)\s*(?:小时|小時|时|時)\s*)?(?:(\d+)\s*(?:分钟|分鐘|分)\s*)?(?:(\d+)\s*秒)?"
    )
    for m_zh in zh_re.finditer(raw):
        if any(m_zh.group(i) is not None for i in range(1, 5)):
            d = int(m_zh.group(1) or 0)
            h = int(m_zh.group(2) or 0)
            m = int(m_zh.group(3) or 0)
            s = int(m_zh.group(4) or 0)
            matched = m_zh.group(0).strip()
            if matched:
                return matched, d * 86400 + h * 3600 + m * 60 + s

    # 3. 英文单位：Xd Yh Zm Ws（避免全可选分组空匹配，并防误匹配普通单词内字母）
    en_re = re.compile(
        r"(?:(?<!\d)(\d+)\s*d(?:ays?)?(?![a-z])\s*)?"
        r"(?:(?<!\d)(\d+)\s*h(?:ours?|rs?)?(?![a-z])\s*)?"
        r"(?:(?<!\d)(\d+)\s*m(?:ins?|inutes?)?(?![a-z])\s*)?"
        r"(?:(?<!\d)(\d+)\s*s(?:ecs?)?(?![a-z]))?",
        flags=re.IGNORECASE,
    )
    for m_en in en_re.finditer(raw):
        if any(m_en.group(i) is not None for i in range(1, 5)):
            d = int(m_en.group(1) or 0)
            h = int(m_en.group(2) or 0)
            m = int(m_en.group(3) or 0)
            s = int(m_en.group(4) or 0)
            matched = m_en.group(0).strip()
            if matched:
                return matched, d * 86400 + h * 3600 + m * 60 + s

    return None, None


# ---------------------------------------------------------------------------
# 5. 模块 1：免费换装与大厅 Buff 巡检 + assert_free_unequip 前置门禁
# ---------------------------------------------------------------------------

_FREE_UNEQUIP_POSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"免费\s*解除\s*装备", re.IGNORECASE),
    re.compile(r"免費\s*解除\s*裝備", re.IGNORECASE),
    re.compile(r"解除\s*装备\s*(?:费用)?\s*免费", re.IGNORECASE),
    re.compile(r"装备\s*解除\s*费用\s*(?:免费|减少\s*100%|全免)", re.IGNORECASE),
    re.compile(r"免费\s*换装", re.IGNORECASE),
    re.compile(r"free\s+unequip", re.IGNORECASE),
    re.compile(r"unequip\s+(?:cost\s+)?free", re.IGNORECASE),
    re.compile(r"free\s+equipment\s+(?:removal|unequip)", re.IGNORECASE),
)

_BUFF_INACTIVE_HINTS: tuple[str, ...] = (
    "未激活",
    "未开启",
    "尚未开始",
    "即将开启",
    "已结束",
    "已过期",
    "已到期",
    "not active",
    "inactive",
    "expired",
    "ended",
    "coming soon",
)

_GLOBAL_BUFF_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("free_unequip", "免费解除装备", re.compile(r"免费\s*解除\s*装备|解除\s*装备.*免费|免费\s*换装|free\s+unequip|unequip.*free", re.IGNORECASE)),
    ("gold_boost", "金币获得量增加", re.compile(r"金币.*(?:增加|加成|UP|\+)|gold\s*(?:boost|buff|\+)", re.IGNORECASE)),
    ("exp_boost", "经验值获得量增加", re.compile(r"经验.*(?:增加|加成|UP|\+)|exp\s*(?:boost|buff|\+)", re.IGNORECASE)),
    ("hunt_material_boost", "讨伐材料获得量增加", re.compile(r"讨伐.*(?:材料|增加|加成|UP)|hunt\s*(?:material|buff)", re.IGNORECASE)),
    ("rune_boost", "符文获得量增加", re.compile(r"符文.*(?:增加|双倍|2倍|加成|UP)|rune\s*(?:boost|buff|2x)", re.IGNORECASE)),
    ("ap_boost", "贡献度获得量增加", re.compile(r"贡献度.*(?:增加|加成|UP)|ap\s*(?:boost|buff)", re.IGNORECASE)),
    ("spirit_altar_all_open", "精灵祭坛全属性开放", re.compile(r"精灵祭坛.*(?:全部|全属性|开放)|all\s+spirit\s+altar", re.IGNORECASE)),
)


def _line_has_inactive_hint(text: str) -> bool:
    low = _compact_lower(text)
    ns = _nospace_lower(text)
    for hint in _BUFF_INACTIVE_HINTS:
        if any("\u4e00" <= ch <= "\u9fff" for ch in hint):
            if hint in ns:
                return True
        elif hint in low:
            return True
    return False


def parse_buffs_from_ocr(ocr_entries: Sequence[Any] | str | None) -> dict[str, Any]:
    """从大厅顶栏/Buff 弹窗 OCR 行解析当前激活的全局 Buff 与免费换装状态。"""
    entries = _normalize_ocr_entries(ocr_entries)
    raw_lines = [e["text"] for e in entries]
    if not entries:
        return {
            "verified": False,
            "status": "unverified",
            "free_unequip_active": False,
            "remaining_text": None,
            "remaining_seconds": None,
            "confidence": 0.0,
            "evidence_lines": [],
            "active_buffs": [],
            "raw_ocr_lines": [],
            "unconfirmed_reasons": ["buff_ocr_empty"],
        }

    active_buffs: list[dict[str, Any]] = []
    seen_buff_keys: set[str] = set()
    free_hit_indices: list[int] = []
    free_inactive_evidence: list[str] = []

    for idx, entry in enumerate(entries):
        txt = entry["text"]
        conf = entry["confidence"]
        inactive = _line_has_inactive_hint(txt)

        # 检查免费解除装备专用模式
        if any(pat.search(txt) for pat in _FREE_UNEQUIP_POSITIVE_PATTERNS):
            if inactive:
                free_inactive_evidence.append(txt)
            else:
                free_hit_indices.append(idx)

        # 检查通用活动 Buff 列表
        for b_key, b_label, pat in _GLOBAL_BUFF_PATTERNS:
            if pat.search(txt) and not inactive:
                rem_txt, rem_sec = parse_countdown_text(txt)
                if rem_txt is None and idx + 1 < len(entries):
                    nxt_txt = entries[idx + 1]["text"]
                    if not any(p.search(nxt_txt) for _, _, p in _GLOBAL_BUFF_PATTERNS):
                        rem_txt, rem_sec = parse_countdown_text(nxt_txt)
                if rem_sec == 0:
                    continue
                if b_key not in seen_buff_keys:
                    seen_buff_keys.add(b_key)
                    active_buffs.append(
                        {
                            "key": b_key,
                            "name_zh": b_label,
                            "active": True,
                            "remaining_text": rem_txt,
                            "remaining_seconds": rem_sec,
                            "confidence": round(conf, 4) if conf is not None else None,
                            "evidence_line": txt,
                        }
                    )

    free_evidence_lines: list[str] = []
    free_rem_text: str | None = None
    free_rem_seconds: int | None = None
    free_confs: list[float] = []
    free_missing_conf = False
    unconfirmed_reasons: list[str] = []

    for idx in free_hit_indices:
        line_txt = entries[idx]["text"]
        free_evidence_lines.append(line_txt)
        entry_conf = entries[idx].get("confidence")
        if entry_conf is not None:
            free_confs.append(float(entry_conf))
        else:
            free_missing_conf = True
        r_txt, r_sec = parse_countdown_text(line_txt)
        if r_txt is None and idx + 1 < len(entries):
            nxt = entries[idx + 1]["text"]
            if _line_has_inactive_hint(nxt):
                free_inactive_evidence.append(nxt)
                continue
            # 严格排除包含其他 Buff 名称/关键词的行，防止窃取金币/经验等其他 Buff 倒计时
            is_other_buff = any(
                b_key != "free_unequip" and pat.search(nxt) for b_key, _, pat in _GLOBAL_BUFF_PATTERNS
            )
            if not is_other_buff:
                r_txt, r_sec = parse_countdown_text(nxt)
                if r_txt is not None:
                    free_evidence_lines.append(nxt)
        if r_txt is not None and free_rem_text is None:
            free_rem_text = r_txt
            free_rem_seconds = r_sec

    if free_rem_seconds is not None and free_rem_seconds <= 0:
        unconfirmed_reasons.append("free_unequip_countdown_zero")
        free_active = False
    elif free_hit_indices and not free_inactive_evidence:
        if free_rem_text is None or free_rem_seconds is None:
            unconfirmed_reasons.append("free_unequip_remaining_time_missing")
            free_active = False
        else:
            free_active = True
    else:
        free_active = False
        if free_inactive_evidence:
            unconfirmed_reasons.append("free_unequip_marked_inactive_or_ended")

    if free_hit_indices and not free_inactive_evidence and free_missing_conf and not free_confs:
        unconfirmed_reasons.append("free_unequip_confidence_unverified")

    # 计算置信度：激活或命中时取命中行最高真实置信度（缺真实置信度严禁伪造，保持 None）
    if free_active:
        confidence: float | None = round(max(free_confs), 4) if free_confs else None
        status = "active" if not unconfirmed_reasons else "unconfirmed"
        verified = len(unconfirmed_reasons) == 0
    elif free_hit_indices and not free_inactive_evidence and "free_unequip_remaining_time_missing" in unconfirmed_reasons:
        confidence = round(max(free_confs), 4) if free_confs else None
        status = "unconfirmed"
        verified = False
    else:
        valid_confs = [float(e["confidence"]) for e in entries if e.get("confidence") is not None]
        confidence = round(sum(valid_confs) / len(valid_confs), 4) if valid_confs else None
        status = "inactive"
        verified = True
        if free_inactive_evidence:
            free_evidence_lines.extend(free_inactive_evidence)

    return {
        "verified": verified,
        "status": status,
        "free_unequip_active": free_active,
        "remaining_text": free_rem_text,
        "remaining_seconds": free_rem_seconds,
        "confidence": confidence,
        "confidence_verified": confidence is not None,
        "evidence_lines": free_evidence_lines,
        "active_buffs": active_buffs,
        "raw_ocr_lines": raw_lines,
        "unconfirmed_reasons": unconfirmed_reasons,
    }


def is_lobby_screen(source: Any, *, img: Any = None) -> bool:
    """判定当前画面是否已在大厅主页（同时命中「秘密商店」+「史诗通行券」）。

    防误点铁律：大厅左上 (39, 30) 是玩家头像而非返回按钮，
    只要本函数返回 True，所有返回循环严禁点击 (39, 30)。
    """
    if source is None:
        return False
    if isinstance(source, str):
        joined = _nospace_lower(source)
    elif isinstance(source, (list, tuple, set)):
        entries = _normalize_ocr_entries(list(source))
        joined = _nospace_lower(" ".join(e["text"] for e in entries))
    else:
        entries = _ocr_entries_from_driver_box(source, LOBBY_ANCHOR_ROI, img=img)
        joined = _nospace_lower(" ".join(e["text"] for e in entries))
    return all(kw in joined for kw in LOBBY_ANCHOR_KEYWORDS)


def safe_navigate_back_to_lobby(
    driver: Any,
    guard: ReadOnlyGuard,
    *,
    max_steps: int = 6,
    wait_s: float = 0.25,
    desc: str = "只读安全返回大厅（命中大厅锚点立即停手，严禁误点左上头像）",
) -> dict[str, Any]:
    """受大厅锚点守卫保护的返回循环：一旦检测到「秘密商店」+「史诗通行券」立刻停止，绝不点击 (39, 30)。"""
    steps = max(1, int(max_steps))
    taps_done = 0
    for step_idx in range(steps):
        if driver is not None and not guard.dry_run:
            if hasattr(driver, "snap"):
                driver.snap()
            if is_lobby_screen(driver):
                return {
                    "reached_lobby": True,
                    "taps_done": taps_done,
                    "stopped_reason": "lobby_anchor_detected",
                }
        guard.safe_tap(
            driver,
            "navigate_back",
            INSPECT_COORDS["back_top_left"],
            wait_s=wait_s,
            desc=f"{desc}（第 {step_idx + 1}/{steps} 步）",
        )
        taps_done += 1
        if guard.dry_run:
            return {
                "reached_lobby": False,
                "taps_done": 0,
                "stopped_reason": "dry_run_planned_single_back",
            }
    if driver is not None and hasattr(driver, "snap"):
        driver.snap()
        if is_lobby_screen(driver):
            return {
                "reached_lobby": True,
                "taps_done": taps_done,
                "stopped_reason": "lobby_anchor_detected",
            }
    return {
        "reached_lobby": False,
        "taps_done": taps_done,
        "stopped_reason": "max_steps_reached",
    }


def _ocr_entries_from_driver_box(
    driver: Any,
    box: tuple[int, int, int, int],
    *,
    img: Any = None,
) -> list[dict[str, Any]]:
    """优先读取 e7_fast_driver / OCR 引擎真实 box 置信度；纯 str 回退绝不伪造置信度。"""
    ox, oy = int(box[0]), int(box[1])

    # 1. 驱动直接暴露 ocr_boxes（含真实 score 与坐标）
    if hasattr(driver, "ocr_boxes"):
        try:
            raw_boxes = driver.ocr_boxes(img=img, crop=box)
        except TypeError:
            raw_boxes = driver.ocr_boxes(box)
        if raw_boxes:
            return _normalize_ocr_entries(raw_boxes)

    # 2. 直接经 e7_fast_driver.ocr._get_ts().detect_and_ocr 读取真实置信度与坐标
    ocr_engine = getattr(driver, "ocr", None)
    frame = img if img is not None else getattr(driver, "last_frame", None)
    if ocr_engine is not None and frame is not None and hasattr(ocr_engine, "_get_ts"):
        try:
            ts = ocr_engine._get_ts()
            crop = fd.crop_roi(frame, box)
            raw_res = ts.detect_and_ocr(crop) or []
            parsed_boxes: list[dict[str, Any]] = []
            for item in raw_res:
                txt = ocr_engine._unwrap_text(item) if hasattr(ocr_engine, "_unwrap_text") else str(item or "").strip()
                if not txt:
                    continue
                score_val = getattr(item, "score", None)
                if score_val is None and isinstance(item, Mapping):
                    score_val = item.get("score", item.get("confidence"))
                pts = getattr(item, "box", None)
                if pts is None and isinstance(item, Mapping):
                    pts = item.get("box")
                entry: dict[str, Any] = {
                    "text": txt,
                    "confidence": round(float(score_val), 4) if score_val is not None else None,
                    "confidence_source": "ocr_detect" if score_val is not None else "missing",
                }
                if pts is not None and len(pts) >= 2:
                    xs = [float(p[0]) for p in pts]
                    ys = [float(p[1]) for p in pts]
                    entry["box"] = [int(min(xs) + ox), int(min(ys) + oy), int(max(xs) + ox), int(max(ys) + oy)]
                    entry["cx"] = int(round((min(xs) + max(xs)) / 2 + ox))
                    entry["cy"] = int(round((min(ys) + max(ys)) / 2 + oy))
                parsed_boxes.append(entry)
            if parsed_boxes:
                parsed_boxes.sort(key=lambda d: (int(d.get("cy", oy)) // 20, int(d.get("cx", ox))))
                return parsed_boxes
        except Exception:
            pass

    # 3. 回退到纯文本 ocr_full / ocr_line：保持 confidence=None，绝不伪造 0.90
    if hasattr(driver, "ocr_full"):
        txt = driver.ocr_full(box)
        if txt:
            return _normalize_ocr_entries(txt)
    if hasattr(driver, "ocr_line"):
        txt = driver.ocr_line(box)
        if txt:
            return _normalize_ocr_entries(txt)
    return []


def inspect_buffs(
    driver: Any = None,
    *,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    ocr_lines: Sequence[Any] | str | None = None,
    guard: ReadOnlyGuard | None = None,
) -> dict[str, Any]:
    """巡检大厅顶栏与 Buff 弹窗，识别全部活跃活动 Buff 及「免费解除装备」状态。"""
    active_guard = guard or ReadOnlyGuard(dry_run=dry_run)

    # 路径 A：显式传入 OCR 证据（单测 / 外部已抓帧复用）
    if ocr_lines is not None:
        parsed = parse_buffs_from_ocr(ocr_lines)
        parsed["mode"] = "direct_ocr"
        parsed["guard"] = active_guard.summary()
        return parsed

    # 路径 B：离线 mock 帧目录解析
    if mock_frames_dir:
        mock_data, src_path = _load_mock_section(mock_frames_dir, "buffs")
        if mock_data is None:
            return {
                "verified": False,
                "status": "unverified",
                "mode": "mock_offline",
                "source": mock_frames_dir,
                "free_unequip_active": False,
                "remaining_text": None,
                "remaining_seconds": None,
                "confidence": 0.0,
                "evidence_lines": [],
                "active_buffs": [],
                "raw_ocr_lines": [],
                "unconfirmed_reasons": ["mock_buffs_frame_missing"],
                "guard": active_guard.summary(),
            }
        entries: list[Any] = []
        if isinstance(mock_data, dict):
            if "png_path" in mock_data and driver is not None and hasattr(driver, "ocr"):
                img = fd.load_bgr_from_file(mock_data["png_path"])
                if img is not None:
                    entries.extend(_normalize_ocr_entries(driver.ocr.ocr_full(img, BUFF_ROIS["buff_popup_panel"])))
            else:
                for key in ("top_bar_lines", "popup_lines", "ocr_lines", "lines"):
                    val = mock_data.get(key)
                    if isinstance(val, list):
                        entries.extend(val)
        elif isinstance(mock_data, list):
            entries.extend(mock_data)
        parsed = parse_buffs_from_ocr(entries)
        parsed["mode"] = "mock_offline"
        parsed["source"] = src_path
        parsed["guard"] = active_guard.summary()
        return parsed

    # 路径 C：默认 dry-run（严格 0 点击，不伪造激活或未激活）
    if dry_run:
        active_guard.safe_tap(
            None,
            "open_buff_popup",
            INSPECT_COORDS["lobby_buff_bar_tap"],
            desc="点击大厅「增益效果」(189,101) 打开只读活动 Buff 弹窗",
        )
        active_guard.safe_swipe(
            None,
            "scroll_buff_popup",
            INSPECT_COORDS["buff_popup_scroll_start"],
            INSPECT_COORDS["buff_popup_scroll_end"],
            desc="在增益效果弹窗内向下滚动 1 次，读取首屏以下隐藏 Buff（含免费解除装备）",
        )
        active_guard.safe_tap(
            None,
            "close_popup",
            INSPECT_COORDS["popup_close_safe"],
            desc="读取后立即点击底部关闭 (640,694) 返回大厅",
        )
        return {
            "verified": False,
            "status": "dry_run_unverified",
            "mode": "dry_run",
            "free_unequip_active": False,
            "remaining_text": None,
            "remaining_seconds": None,
            "confidence": 0.0,
            "evidence_lines": [],
            "active_buffs": [],
            "raw_ocr_lines": [],
            "unconfirmed_reasons": ["dry_run_mode_no_live_capture"],
            "planned_rois": {k: list(v) for k, v in BUFF_ROIS.items()},
            "guard": active_guard.summary(),
        }

    # 路径 D：实时只读采数（--execute）
    if driver is None:
        return {
            "verified": False,
            "status": "unverified",
            "mode": "execute",
            "free_unequip_active": False,
            "remaining_text": None,
            "remaining_seconds": None,
            "confidence": 0.0,
            "evidence_lines": [],
            "active_buffs": [],
            "raw_ocr_lines": [],
            "unconfirmed_reasons": ["driver_unavailable"],
            "guard": active_guard.summary(),
        }

    collected: list[dict[str, Any]] = []
    if hasattr(driver, "snap"):
        driver.snap()
    top_entries = _ocr_entries_from_driver_box(driver, BUFF_ROIS["lobby_top_buff_bar"])
    collected.extend(top_entries)

    popup_opened = False
    try:
        active_guard.safe_tap(
            driver,
            "open_buff_popup",
            INSPECT_COORDS["lobby_buff_bar_tap"],
            wait_s=0.35,
            desc="只读点击大厅「增益效果」(189,101) 打开 Buff 弹窗",
        )
        popup_opened = True
        if hasattr(driver, "snap"):
            driver.snap()
        popup_entries = _ocr_entries_from_driver_box(driver, BUFF_ROIS["buff_popup_panel"])
        active_guard.assert_popup_safe([e["text"] for e in popup_entries], context="buff_popup_page_1")
        collected.extend(popup_entries)

        # 弹窗内向下滚动 1 次读取首屏以下剩余 Buff（如免费解除装备）
        if hasattr(driver, "swipe"):
            active_guard.safe_swipe(
                driver,
                "scroll_buff_popup",
                INSPECT_COORDS["buff_popup_scroll_start"],
                INSPECT_COORDS["buff_popup_scroll_end"],
                duration_ms=320,
                wait_s=0.30,
                desc="在增益效果弹窗内向下滚动 1 次读取隐藏 Buff（含免费解除装备）",
            )
            if hasattr(driver, "snap"):
                driver.snap()
            popup_entries_p2 = _ocr_entries_from_driver_box(driver, BUFF_ROIS["buff_popup_panel"])
            active_guard.assert_popup_safe([e["text"] for e in popup_entries_p2], context="buff_popup_page_2")
            seen_texts = {e["text"] for e in popup_entries}
            for ent in popup_entries_p2:
                if ent["text"] not in seen_texts:
                    collected.append(ent)
                    seen_texts.add(ent["text"])
    finally:
        if popup_opened:
            active_guard.safe_tap(
                driver,
                "close_popup",
                INSPECT_COORDS["popup_close_safe"],
                wait_s=0.20,
                desc="只读关闭增益效果弹窗 (640,694) 返回大厅",
            )

    parsed = parse_buffs_from_ocr(collected)
    parsed["mode"] = "execute"
    parsed["guard"] = active_guard.summary()
    return parsed


def assert_free_unequip(
    driver: Any,
    allow_paid: bool = False,
    *,
    min_confidence: float = DEFAULT_FREE_UNEQUIP_MIN_CONFIDENCE,
    mock_frames_dir: str = "",
    ocr_lines: Sequence[Any] | str | None = None,
    guard: ReadOnlyGuard | None = None,
) -> dict[str, Any]:
    """确定性换装前置门禁：供 equip_runner.py 在 --execute 换装前调用。

    Fail-Closed 铁律：
    - 未显式 allow_paid=True 时，必须明确检出「免费解除装备」已激活、verified=True、
      confidence >= min_confidence 且倒计时未归零，才返回 allowed=True；
    - 任何缺失 driver、OCR 空读、异常、低置信度或未激活情况一律返回 allowed=False 阻断实机换装。
    """
    inspection: dict[str, Any] | None = None
    inspect_error: str | None = None

    can_inspect = (ocr_lines is not None) or bool(mock_frames_dir) or (driver is not None)
    if can_inspect:
        try:
            inspection = inspect_buffs(
                driver=driver,
                dry_run=False if (driver is not None and not mock_frames_dir and ocr_lines is None) else True,
                mock_frames_dir=mock_frames_dir,
                ocr_lines=ocr_lines,
                guard=guard,
            )
        except Exception as exc:
            inspect_error = str(exc)

    if allow_paid:
        return {
            "allowed": True,
            "code": "ALLOWED_PAID_OVERRIDE",
            "reason": "已显式传入 allow_paid=True，允许付费换装（已跳过免费换装强制阻断）",
            "allow_paid": True,
            "free_unequip_active": bool(inspection.get("free_unequip_active")) if inspection else False,
            "remaining_text": inspection.get("remaining_text") if inspection else None,
            "remaining_seconds": inspection.get("remaining_seconds") if inspection else None,
            "confidence": inspection.get("confidence", 0.0) if inspection else 0.0,
            "evidence_lines": list(inspection.get("evidence_lines") or []) if inspection else [],
            "inspection": inspection,
            "error": inspect_error,
        }

    if inspect_error is not None:
        return {
            "allowed": False,
            "code": "BUFF_INSPECT_ERROR",
            "reason": f"免费换装巡检异常，按 Fail-Closed 阻断实机换装防误扣金币: {inspect_error}",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": None,
            "remaining_seconds": None,
            "confidence": 0.0,
            "evidence_lines": [],
            "inspection": inspection,
            "error": inspect_error,
        }

    if inspection is None:
        return {
            "allowed": False,
            "code": "DRIVER_UNAVAILABLE",
            "reason": "缺少实时 driver 或离线 Buff 证据且未开启 allow_paid，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": None,
            "remaining_seconds": None,
            "confidence": 0.0,
            "evidence_lines": [],
            "inspection": None,
            "error": None,
        }

    if not inspection.get("verified"):
        return {
            "allowed": False,
            "code": "BUFF_INSPECT_UNVERIFIED",
            "reason": "未能核实大厅 Buff 状态，Fail-Closed 阻断实机换装防误扣金币",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": inspection.get("remaining_seconds"),
            "confidence": float(inspection.get("confidence") or 0.0),
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    is_active = inspection.get("free_unequip_active") is True
    raw_conf = inspection.get("confidence")
    conf = float(raw_conf) if raw_conf is not None else None
    rem_sec = inspection.get("remaining_seconds")
    unconfirmed_reasons = list(inspection.get("unconfirmed_reasons") or [])

    if not is_active:
        return {
            "allowed": False,
            "code": "FREE_UNEQUIP_INACTIVE",
            "reason": "未检测到「免费解除装备」Buff 激活且 allow_paid=False，Fail-Closed 阻断实机换装防误扣金币",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": rem_sec,
            "confidence": conf if conf is not None else 0.0,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    if unconfirmed_reasons:
        return {
            "allowed": False,
            "code": "FREE_UNEQUIP_UNCONFIRMED",
            "reason": f"免费解除装备存在未确认项 {unconfirmed_reasons}，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": rem_sec,
            "confidence": conf if conf is not None else 0.0,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    if conf is None:
        return {
            "allowed": False,
            "code": "CONFIDENCE_UNVERIFIED",
            "reason": "免费解除装备缺少真实 OCR 置信度，严禁伪造高分，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": rem_sec,
            "confidence": None,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    if conf < float(min_confidence):
        return {
            "allowed": False,
            "code": "LOW_CONFIDENCE",
            "reason": f"免费解除装备 OCR 置信度 {conf:.2f} 低于门禁阈值 {min_confidence:.2f}，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": rem_sec,
            "confidence": conf,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    if rem_sec is None:
        return {
            "allowed": False,
            "code": "FREE_UNEQUIP_REMAINING_MISSING",
            "reason": "免费解除装备缺少有效剩余倒计时，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": None,
            "confidence": conf,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    if rem_sec <= 0:
        return {
            "allowed": False,
            "code": "FREE_UNEQUIP_EXPIRED",
            "reason": "免费解除装备剩余倒计时已归零，Fail-Closed 阻断换装",
            "allow_paid": False,
            "free_unequip_active": False,
            "remaining_text": inspection.get("remaining_text"),
            "remaining_seconds": rem_sec,
            "confidence": conf,
            "evidence_lines": list(inspection.get("evidence_lines") or []),
            "inspection": inspection,
            "error": None,
        }

    return {
        "allowed": True,
        "code": "FREE_UNEQUIP_ACTIVE",
        "reason": f"已确认「免费解除装备」激活（剩余: {inspection.get('remaining_text') or '未知'}，置信度: {conf:.2f}）",
        "allow_paid": False,
        "free_unequip_active": True,
        "remaining_text": inspection.get("remaining_text"),
        "remaining_seconds": rem_sec,
        "confidence": conf,
        "evidence_lines": list(inspection.get("evidence_lines") or []),
        "inspection": inspection,
        "error": None,
    }


# ---------------------------------------------------------------------------
# 6. 模块 2：当季「星座的祝福」6 座 30 槽实屏采录与标准 JSON 导出
# ---------------------------------------------------------------------------

_EMPTY_SLOT_HINTS: tuple[str, ...] = ("空槽", "未配置", "点击配置", "请选择英雄", "配置英雄", "empty", "unassigned")
_MULTIPLIER_2X_RE = re.compile(r"(?:2\s*[x×倍]|[x×]\s*2|双倍|200%)", re.IGNORECASE)
_MULTIPLIER_1X_RE = re.compile(r"(?:1\s*[x×倍]|[x×]\s*1|100%)", re.IGNORECASE)
_TIER_RE = re.compile(r"(?:(?:激活\s*Lv\.?|档位|阶段|等级|Lv\.?|Tier)\s*([0-5])|([0-5])\s*(?:级|档|阶段))", re.IGNORECASE)
_SCORE_LABEL_RE = re.compile(
    r"(?:合计分数|总分|分数|装备分数|ES|Score|积分)\s*(?:[:：|]\s*)*([0-9][0-9,]{0,6})",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 6.1 星座的祝福槽位纯图标 ZNCC 模板匹配器与 ROI 裁剪导出（OpenCV / NumPy / 纯标准库兜底）
# ---------------------------------------------------------------------------


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _decode_png_gray_stdlib(path: str) -> list[list[int]]:
    """纯标准库 PNG 灰度解码（支持 8-bit 灰度/RGB/LA/RGBA 及全部 5 种行滤波，零第三方依赖）。"""
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:8] != fd.PNG_SIG:
        raise ValueError(f"非有效 PNG 文件: {path}")
    pos, w, h, bit_d, ctype, idat = 8, 0, 0, 0, 0, bytearray()
    while pos + 8 <= len(raw):
        clen = struct.unpack("!I", raw[pos:pos + 4])[0]
        tag = raw[pos + 4:pos + 8]
        chunk = raw[pos + 8:pos + 8 + clen]
        pos += 12 + clen
        if tag == b"IHDR":
            w, h, bit_d, ctype = struct.unpack("!IIBB", chunk[:10])
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if bit_d != 8 or ctype not in (0, 2, 4, 6) or w <= 0 or h <= 0:
        raise ValueError(f"不支持的 PNG 格式 ({w}x{h}, depth={bit_d}, type={ctype}): {path}")
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    data = zlib.decompress(bytes(idat))
    stride = w * bpp
    prev = bytearray(stride)
    rows: list[list[int]] = []
    idx = 0
    for _ in range(h):
        ftype = data[idx]
        cur = bytearray(data[idx + 1:idx + 1 + stride])
        idx += 1 + stride
        if ftype == 1:
            for x in range(bpp, stride):
                cur[x] = (cur[x] + cur[x - bpp]) & 0xFF
        elif ftype == 2:
            for x in range(stride):
                cur[x] = (cur[x] + prev[x]) & 0xFF
        elif ftype == 3:
            for x in range(stride):
                left = cur[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + ((left + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            for x in range(stride):
                a = cur[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + _paeth_predictor(a, prev[x], c)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"未知 PNG 行滤波类型 {ftype}: {path}")
        if ctype == 0:
            rows.append(list(cur))
        elif ctype == 4:
            rows.append([cur[x] for x in range(0, stride, 2)])
        else:
            rows.append(
                [
                    int(round(0.299 * cur[x] + 0.587 * cur[x + 1] + 0.114 * cur[x + 2]))
                    for x in range(0, stride, bpp)
                ]
            )
        prev = cur
    return rows


def _load_icon_template_gray(path: str) -> Any:
    """加载单张图标模板为 2D 灰度矩阵（优先 cv2 + np，缺失时无缝回退纯标准库 PNG 解码）。"""
    if fd.np is not None and fd.cv2 is not None:
        try:
            buf = fd.np.fromfile(path, dtype=fd.np.uint8)
            img = fd.cv2.imdecode(buf, fd.cv2.IMREAD_GRAYSCALE)
            if img is not None and img.size > 0:
                return img
        except Exception:
            pass
    return _decode_png_gray_stdlib(path)


def _write_crop_png(path: str, crop: Any) -> tuple[int, int]:
    """将 BGR 或灰度裁剪图编码写入 PNG（兼容 Unicode 路径，无 OpenCV 时走纯标准库编码）。"""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    if fd.np is not None and isinstance(crop, fd.np.ndarray):
        if crop.ndim < 2 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
            raise ValueError("裁剪区为空，无法写入 PNG")
        h, w = int(crop.shape[0]), int(crop.shape[1])
        if fd.cv2 is not None:
            ok, enc = fd.cv2.imencode(".png", crop)
            if ok:
                with open(path, "wb") as fh:
                    fh.write(enc.tobytes())
                return w, h
        grid = crop.tolist()
    else:
        grid = crop
        if not grid or not grid[0]:
            raise ValueError("裁剪区为空，无法写入 PNG")
        h, w = len(grid), len(grid[0])

    sample = grid[0][0]
    if isinstance(sample, (list, tuple)):
        ch = len(sample)
        if ch >= 4:
            ctype = 6
            rows = b"".join(
                b"\x00" + bytes(v for px in row for v in (int(px[2]) & 255, int(px[1]) & 255, int(px[0]) & 255, int(px[3]) & 255))
                for row in grid
            )
        elif ch == 3:
            ctype = 2
            rows = b"".join(
                b"\x00" + bytes(v for px in row for v in (int(px[2]) & 255, int(px[1]) & 255, int(px[0]) & 255))
                for row in grid
            )
        else:
            ctype = 0
            rows = b"".join(b"\x00" + bytes(int(px[0]) & 255 for px in row) for row in grid)
    else:
        ctype = 0
        rows = b"".join(b"\x00" + bytes(int(v) & 255 for v in row) for row in grid)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = _chunk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, ctype, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(rows, 1))
    with open(path, "wb") as fh:
        fh.write(fd.PNG_SIG + ihdr + idat + _chunk(b"IEND", b""))
    return w, h


def _to_gray_2d_float(img: Any, *, is_bgr: bool = True) -> list[list[float]]:
    if img is None:
        return []
    if hasattr(img, "tolist"):
        img = img.tolist()
    if not img or not img[0]:
        return []
    first = img[0][0]
    if isinstance(first, (list, tuple)):
        if is_bgr:
            return [[0.114 * float(px[0]) + 0.587 * float(px[1]) + 0.299 * float(px[2]) for px in row] for row in img]
        return [[0.299 * float(px[0]) + 0.587 * float(px[1]) + 0.114 * float(px[2]) for px in row] for row in img]
    return [[float(v) for v in row] for row in img]


def _zncc_max_stdlib(roi: list[list[float]], tpl: list[list[float]]) -> float:
    rh = len(roi)
    rw = len(roi[0]) if rh else 0
    th = len(tpl)
    tw = len(tpl[0]) if th else 0
    if rh < th or rw < tw or th == 0 or tw == 0:
        return 0.0
    n = th * tw
    t_flat = [v for row in tpl for v in row]
    t_mean = sum(t_flat) / n
    t_zero = [v - t_mean for v in t_flat]
    t_norm = math.sqrt(sum(v * v for v in t_zero))
    if t_norm <= 1e-9:
        return 0.0
    best = -1.0
    for dy in range(rh - th + 1):
        for dx in range(rw - tw + 1):
            p_flat = [roi[dy + y][dx + x] for y in range(th) for x in range(tw)]
            p_mean = sum(p_flat) / n
            dot = 0.0
            p_ss = 0.0
            for pv, tv in zip(p_flat, t_zero):
                dz = pv - p_mean
                dot += dz * tv
                p_ss += dz * dz
            sc = 0.0 if p_ss <= 1e-9 else dot / (t_norm * math.sqrt(p_ss))
            if sc > best:
                best = sc
    return best if best > -1.0 else 0.0


def _zncc_max_score(roi: Any, tpl: Any, *, is_bgr: bool = True, force_stdlib: bool = False) -> float:
    """计算 ROI 与灰度模板的最大归一化互相关系数 ZNCC（支持 OpenCV / NumPy / 纯标准库兜底）。"""
    if roi is None or tpl is None:
        return 0.0
    if not force_stdlib and fd.np is not None:
        np_mod = fd.np
        r_arr = np_mod.asarray(roi, dtype=np_mod.float32)
        t_arr = np_mod.asarray(tpl, dtype=np_mod.float32)
        if r_arr.size == 0 or t_arr.size == 0:
            return 0.0
        if r_arr.ndim == 3:
            if is_bgr:
                r_arr = 0.114 * r_arr[..., 0] + 0.587 * r_arr[..., 1] + 0.299 * r_arr[..., 2]
            else:
                r_arr = 0.299 * r_arr[..., 0] + 0.587 * r_arr[..., 1] + 0.114 * r_arr[..., 2]
        if t_arr.ndim == 3:
            t_arr = 0.299 * t_arr[..., 0] + 0.587 * t_arr[..., 1] + 0.114 * t_arr[..., 2]
        if r_arr.ndim != 2 or t_arr.ndim != 2:
            return 0.0
        if r_arr.shape[0] < t_arr.shape[0] or r_arr.shape[1] < t_arr.shape[1]:
            return 0.0
        if float(np_mod.std(r_arr)) <= 1e-6 or float(np_mod.std(t_arr)) <= 1e-6:
            return 0.0
        if fd.cv2 is not None:
            val = float(fd.cv2.matchTemplate(r_arr, t_arr, fd.cv2.TM_CCOEFF_NORMED).max())
            return 0.0 if (math.isnan(val) or math.isinf(val)) else val
        th, tw = int(t_arr.shape[0]), int(t_arr.shape[1])
        t0 = t_arr - float(t_arr.mean())
        t_norm = float(np_mod.linalg.norm(t0))
        best = -1.0
        for dy in range(int(r_arr.shape[0]) - th + 1):
            for dx in range(int(r_arr.shape[1]) - tw + 1):
                patch = r_arr[dy:dy + th, dx:dx + tw]
                p0 = patch - float(patch.mean())
                p_norm = float(np_mod.linalg.norm(p0))
                sc = 0.0 if p_norm <= 1e-6 else float(np_mod.sum(p0 * t0) / (t_norm * p_norm))
                if sc > best:
                    best = sc
        return best if best > -1.0 else 0.0
    return _zncc_max_stdlib(_to_gray_2d_float(roi, is_bgr=is_bgr), _to_gray_2d_float(tpl, is_bgr=False))


def get_blessing_slot_icon_rois(
    slot_index: int,
    *,
    slot_cards: Sequence[tuple[int, int, int, int]] | None = None,
    icon_offsets: Mapping[str, tuple[int, int, int, int]] | None = None,
) -> dict[str, tuple[int, int, int, int]]:
    """计算单个祝福槽位（0..4）在 1280x720 帧中的属性图标与职业图标绝对裁剪 ROI。"""
    cards = tuple(slot_cards) if slot_cards is not None else tuple(BLESSING_ROIS["slot_cards"])
    if slot_index < 0 or slot_index >= len(cards):
        raise IndexError(f"祝福槽位索引越界: {slot_index}（有效范围 0..{len(cards) - 1}）")
    offsets = dict(BLESSING_SLOT_ICON_OFFSETS)
    if icon_offsets is not None:
        offsets.update(icon_offsets)
    cx1, cy1, cx2, cy2 = cards[slot_index]
    rois: dict[str, tuple[int, int, int, int]] = {}
    for kind in ("attribute", "role"):
        dx1, dy1, dx2, dy2 = offsets[kind]
        rx1 = max(cx1, min(cx2, cx1 + int(dx1)))
        ry1 = max(cy1, min(cy2, cy1 + int(dy1)))
        rx2 = max(rx1, min(cx2, cx1 + int(dx2)))
        ry2 = max(ry1, min(cy2, cy1 + int(dy2)))
        rois[kind] = (rx1, ry1, rx2, ry2)
    return rois


def export_blessing_icon_crops(
    frame: Any,
    out_dir: str,
    *,
    prefix: str = "",
    slot_cards: Sequence[tuple[int, int, int, int]] | None = None,
    icon_offsets: Mapping[str, tuple[int, int, int, int]] | None = None,
) -> dict[str, Any]:
    """纯函数：从单张星座的祝福帧切出 5 个槽位的原始属性/职业图标 ROI 并落盘，供单线程真机标定建库。"""
    fw, fh = fd.frame_size(frame)
    if fw <= 0 or fh <= 0:
        raise ValueError("输入帧为空，无法导出星座祝福图标裁剪图")
    if not str(out_dir or "").strip():
        raise ValueError("out_dir 不能为空")
    os.makedirs(out_dir, exist_ok=True)
    cards = tuple(slot_cards) if slot_cards is not None else tuple(BLESSING_ROIS["slot_cards"])
    crops_meta: list[dict[str, Any]] = []
    file_prefix = str(prefix or "").strip()
    for s_idx in range(len(cards)):
        rois = get_blessing_slot_icon_rois(s_idx, slot_cards=cards, icon_offsets=icon_offsets)
        for kind, suffix in (("attribute", "attr"), ("role", "role")):
            box = rois[kind]
            crop = fd.crop_roi(frame, box)
            cw, ch = fd.frame_size(crop)
            if cw <= 0 or ch <= 0:
                continue
            fname = f"{file_prefix}slot_{s_idx + 1}_{suffix}.png"
            out_path = os.path.join(out_dir, fname)
            written_w, written_h = _write_crop_png(out_path, crop)
            crops_meta.append(
                {
                    "slot_index": s_idx,
                    "slot_no": s_idx + 1,
                    "kind": kind,
                    "roi": list(box),
                    "size": [written_w, written_h],
                    "path": out_path,
                }
            )
    return {
        "out_dir": out_dir,
        "frame_size": [fw, fh],
        "count": len(crops_meta),
        "crops": crops_meta,
    }


class BlessingIconMatcher:
    """星座的祝福 6 座 30 槽纯图标灰度 ZNCC 模板匹配器（Fail-Closed，绝不猜测或伪造属性/职业）。"""

    def __init__(
        self,
        icons_dir: str = "",
        *,
        min_score: float = BLESSING_ICON_DEFAULT_MIN_SCORE,
        min_margin: float = BLESSING_ICON_DEFAULT_MIN_MARGIN,
        no_icon_max_score: float = BLESSING_ICON_NO_ICON_MAX_SCORE,
        slot_cards: Sequence[tuple[int, int, int, int]] | None = None,
        icon_offsets: Mapping[str, tuple[int, int, int, int]] | None = None,
        attr_templates: Mapping[str, Any] | None = None,
        role_templates: Mapping[str, Any] | None = None,
    ) -> None:
        self.icons_dir = (
            (icons_dir or "").strip()
            or os.environ.get("E7_BLESSING_ICONS_DIR", "").strip()
            or DEFAULT_BLESSING_ICONS_DIR
        )
        self.min_score = float(min_score)
        self.min_margin = float(min_margin)
        self.no_icon_max_score = float(no_icon_max_score)
        self.slot_cards = tuple(slot_cards) if slot_cards is not None else tuple(BLESSING_ROIS["slot_cards"])
        self.icon_offsets = dict(BLESSING_SLOT_ICON_OFFSETS)
        if icon_offsets is not None:
            self.icon_offsets.update(icon_offsets)
        self.load_errors: list[str] = []
        self.attr_templates: dict[str, Any] = (
            dict(attr_templates)
            if attr_templates is not None
            else self._load_group(_BLESSING_ATTR_ICON_FILE_ALIASES)
        )
        self.role_templates: dict[str, Any] = (
            dict(role_templates)
            if role_templates is not None
            else self._load_group(_BLESSING_ROLE_ICON_FILE_ALIASES)
        )

    def _load_group(self, file_aliases: Mapping[str, Sequence[str]]) -> dict[str, Any]:
        loaded: dict[str, Any] = {}
        if not self.icons_dir or not os.path.isdir(self.icons_dir):
            return loaded
        for key, candidates in file_aliases.items():
            for fname in candidates:
                fpath = os.path.join(self.icons_dir, fname)
                if not os.path.isfile(fpath):
                    continue
                try:
                    loaded[key] = _load_icon_template_gray(fpath)
                    break
                except Exception as exc:
                    self.load_errors.append(f"{fname}:{exc}")
        return loaded

    @property
    def loaded_attr_keys(self) -> list[str]:
        return [k for k in BLESSING_ATTR_ICON_KEYS if k in self.attr_templates]

    @property
    def loaded_role_keys(self) -> list[str]:
        return [k for k in BLESSING_ROLE_ICON_KEYS if k in self.role_templates]

    @property
    def missing_attr_keys(self) -> list[str]:
        return [k for k in BLESSING_ATTR_ICON_KEYS if k not in self.attr_templates]

    @property
    def missing_role_keys(self) -> list[str]:
        return [k for k in BLESSING_ROLE_ICON_KEYS if k not in self.role_templates]

    def summary(self) -> dict[str, Any]:
        return {
            "icons_dir": self.icons_dir,
            "min_score": self.min_score,
            "min_margin": self.min_margin,
            "loaded_attr_keys": self.loaded_attr_keys,
            "loaded_role_keys": self.loaded_role_keys,
            "missing_attr_keys": self.missing_attr_keys,
            "missing_role_keys": self.missing_role_keys,
            "ready": (len(self.missing_attr_keys) == 0 and len(self.missing_role_keys) == 0),
            "load_errors": list(self.load_errors),
        }

    def get_slot_icon_rois(self, slot_index: int) -> dict[str, tuple[int, int, int, int]]:
        return get_blessing_slot_icon_rois(
            slot_index,
            slot_cards=self.slot_cards,
            icon_offsets=self.icon_offsets,
        )

    def _match_one(
        self,
        roi: Any,
        templates: Mapping[str, Any],
        canonicalizer: Callable[[Any], str | None],
        *,
        expected_keys: Sequence[str] | None = None,
        is_bgr: bool = True,
        force_stdlib: bool = False,
    ) -> dict[str, Any]:
        if not templates:
            return {
                "value": None,
                "icon_key": None,
                "status": BLESSING_ICON_STATUS_MISSING_TEMPLATE,
                "score": 0.0,
                "margin": 0.0,
                "best_candidate": None,
            }
        scores: list[tuple[float, str]] = []
        for key, tpl in templates.items():
            sc = _zncc_max_score(roi, tpl, is_bgr=is_bgr, force_stdlib=force_stdlib)
            scores.append((sc, key))
        scores.sort(reverse=True)
        top_score, top_key = scores[0]
        second_score = scores[1][0] if len(scores) > 1 else 0.0
        margin = top_score - second_score
        has_missing_templates = bool(expected_keys and any(k not in templates for k in expected_keys))
        if top_score < self.min_score:
            # 模板库不完整且低分未命中：可能该槽位图标尚未收录模板，Fail-Closed 标 MISSING_TEMPLATE 绝不误猜
            st = BLESSING_ICON_STATUS_MISSING_TEMPLATE if has_missing_templates else BLESSING_ICON_STATUS_LOW_CONFIDENCE
            return {
                "value": None,
                "icon_key": None,
                "status": st,
                "score": round(top_score, 4),
                "margin": round(margin, 4),
                "best_candidate": top_key,
            }
        if margin < self.min_margin:
            return {
                "value": None,
                "icon_key": None,
                "status": BLESSING_ICON_STATUS_LOW_CONFIDENCE,
                "score": round(top_score, 4),
                "margin": round(margin, 4),
                "best_candidate": top_key,
            }
        canonical = canonicalizer(top_key)
        if canonical is None:
            return {
                "value": None,
                "icon_key": None,
                "status": BLESSING_ICON_STATUS_LOW_CONFIDENCE,
                "score": round(top_score, 4),
                "margin": round(margin, 4),
                "best_candidate": top_key,
            }
        return {
            "value": canonical,
            "icon_key": top_key,
            "status": BLESSING_ICON_STATUS_MATCHED,
            "score": round(top_score, 4),
            "margin": round(margin, 4),
            "best_candidate": top_key,
        }

    def match_attribute(self, roi: Any, *, is_bgr: bool = True, force_stdlib: bool = False) -> dict[str, Any]:
        """匹配槽位属性图标（fire/ice/earth/light/dark），未达阈值或无模板 Fail-Closed 返回 None。"""
        return self._match_one(
            roi,
            self.attr_templates,
            parse_constraint_attribute,
            expected_keys=BLESSING_ATTR_ICON_KEYS,
            is_bgr=is_bgr,
            force_stdlib=force_stdlib,
        )

    def match_role(self, roi: Any, *, is_bgr: bool = True, force_stdlib: bool = False) -> dict[str, Any]:
        """匹配槽位职业图标（knight/warrior/thief/ranger/mage/soul_weaver），未达阈值或无模板 Fail-Closed 返回 None。"""
        return self._match_one(
            roi,
            self.role_templates,
            parse_constraint_role,
            expected_keys=BLESSING_ROLE_ICON_KEYS,
            is_bgr=is_bgr,
            force_stdlib=force_stdlib,
        )

    @staticmethod
    def _combine_status(attr_status: str, role_status: str) -> str:
        resolved_ok = {BLESSING_ICON_STATUS_MATCHED, BLESSING_ICON_STATUS_UNRESTRICTED}
        if (
            attr_status in resolved_ok
            and role_status in resolved_ok
            and (attr_status == BLESSING_ICON_STATUS_MATCHED or role_status == BLESSING_ICON_STATUS_MATCHED)
        ):
            return BLESSING_ICON_STATUS_MATCHED
        if (
            attr_status == BLESSING_ICON_STATUS_MISSING_TEMPLATE
            or role_status == BLESSING_ICON_STATUS_MISSING_TEMPLATE
        ):
            return BLESSING_ICON_STATUS_MISSING_TEMPLATE
        return BLESSING_ICON_STATUS_LOW_CONFIDENCE

    def match_slot_crops(
        self,
        attr_crop: Any,
        role_crop: Any,
        *,
        slot_no: int | None = None,
        is_bgr: bool = True,
        force_stdlib: bool = False,
    ) -> dict[str, Any]:
        """对已裁剪的属性/职业图标 ROI 执行双通道 ZNCC 匹配。

        当该维度模板完整就绪（0 缺失）、同槽另一维度已高分命中且本侧 ZNCC < no_icon_max_score 时，
        对应前 3 槽（1x）仅单侧带限制图标的真实布局，严格识别为无限制 "any"（UNRESTRICTED）；
        模板不完整、双侧皆未命中或处于灰区分数时一律 Fail-Closed 返回 None。
        """
        attr_res = self.match_attribute(attr_crop, is_bgr=is_bgr, force_stdlib=force_stdlib)
        role_res = self.match_role(role_crop, is_bgr=is_bgr, force_stdlib=force_stdlib)

        if (
            attr_res["status"] == BLESSING_ICON_STATUS_MATCHED
            and not self.missing_role_keys
            and role_res["status"] == BLESSING_ICON_STATUS_LOW_CONFIDENCE
            and float(role_res.get("score", 1.0)) < self.no_icon_max_score
        ):
            role_res = {
                **role_res,
                "value": "any",
                "icon_key": None,
                "status": BLESSING_ICON_STATUS_UNRESTRICTED,
                "unrestricted": True,
            }
        elif (
            role_res["status"] == BLESSING_ICON_STATUS_MATCHED
            and not self.missing_attr_keys
            and attr_res["status"] == BLESSING_ICON_STATUS_LOW_CONFIDENCE
            and float(attr_res.get("score", 1.0)) < self.no_icon_max_score
        ):
            attr_res = {
                **attr_res,
                "value": "any",
                "icon_key": None,
                "status": BLESSING_ICON_STATUS_UNRESTRICTED,
                "unrestricted": True,
            }

        combined = self._combine_status(attr_res["status"], role_res["status"])
        return {
            "slot_no": slot_no,
            "required_attribute": attr_res["value"],
            "required_role": role_res["value"],
            "icon_match_status": combined,
            "attribute": attr_res,
            "role": role_res,
        }

    def match_slot(
        self,
        frame: Any,
        slot_index: int,
        *,
        is_bgr: bool = True,
        force_stdlib: bool = False,
    ) -> dict[str, Any]:
        """从完整 1280x720 帧按槽位索引裁剪属性/职业图标 ROI 并执行 ZNCC 匹配。"""
        rois = self.get_slot_icon_rois(slot_index)
        attr_crop = fd.crop_roi(frame, rois["attribute"]) if frame is not None else []
        role_crop = fd.crop_roi(frame, rois["role"]) if frame is not None else []
        res = self.match_slot_crops(
            attr_crop,
            role_crop,
            slot_no=slot_index + 1,
            is_bgr=is_bgr,
            force_stdlib=force_stdlib,
        )
        res["rois"] = {k: list(v) for k, v in rois.items()}
        return res


def detect_blessing_slot_visual_state(
    frame: Any,
    slot_index: int,
    *,
    slot_cards: Sequence[tuple[int, int, int, int]] | None = None,
) -> dict[str, Any]:
    """从 1280x720 星座祝福详情帧检测单槽像素状态（已放英雄 / 空槽 '+' / 未解锁锁头）与橙色 X2 徽章。

    纯背景/极暗合成帧返回 visual_state='unknown'，不干扰单测与 Fail-Closed 门禁。
    """
    cards = tuple(slot_cards) if slot_cards is not None else tuple(BLESSING_ROIS["slot_cards"])
    if frame is None or slot_index < 0 or slot_index >= len(cards):
        return {
            "visual_state": "unknown",
            "slot_state_hint": None,
            "is_locked": False,
            "x2_badge_detected": False,
            "multiplier_hint": None,
        }
    fw, fh = fd.frame_size(frame)
    if fw < 400 or fh < 245:
        return {
            "visual_state": "unknown",
            "slot_state_hint": None,
            "is_locked": False,
            "x2_badge_detected": False,
            "multiplier_hint": None,
        }
    cx1, cy1, cx2, cy2 = cards[slot_index]
    cx = (cx1 + cx2) // 2
    cy = cy1 + 41  # 圆槽中心 y≈195
    inner = fd.crop_roi(frame, (cx - 20, cy - 16, cx + 20, cy + 18))
    left_arm = fd.crop_roi(frame, (cx - 12, cy - 2, cx - 8, cy + 3))
    right_arm = fd.crop_roi(frame, (cx + 9, cy - 2, cx + 13, cy + 3))
    x2_box = fd.crop_roi(frame, (cx - 18, cy1 + 66, cx + 18, min(fh, cy1 + 81)))

    def _mean_gray(crop: Any) -> float:
        g = _to_gray_2d_float(crop, is_bgr=True)
        if not g or not g[0]:
            return 0.0
        vals = [v for row in g for v in row]
        return sum(vals) / len(vals)

    def _orange_ratio(crop: Any) -> float:
        if crop is None:
            return 0.0
        if fd.np is not None and isinstance(crop, fd.np.ndarray) and crop.ndim == 3 and crop.size > 0:
            b = crop[..., 0]
            g = crop[..., 1]
            r = crop[..., 2]
            mask = (r > 180) & (g > 50) & (g < 140) & (b < 60)
            return float(mask.mean())
        rows = crop.tolist() if hasattr(crop, "tolist") else crop
        if not rows or not rows[0]:
            return 0.0
        total = 0
        hits = 0
        for row in rows:
            for px in row:
                if isinstance(px, (list, tuple)) and len(px) >= 3:
                    total += 1
                    b_v, g_v, r_v = int(px[0]), int(px[1]), int(px[2])
                    if r_v > 180 and 50 < g_v < 140 and b_v < 60:
                        hits += 1
        return (hits / total) if total else 0.0

    mean_v = _mean_gray(inner)
    l_v = _mean_gray(left_arm)
    r_v = _mean_gray(right_arm)
    o_ratio = _orange_ratio(x2_box)
    x2_detected = o_ratio >= 0.35

    # 纯暗底合成帧（如单测 24/255 空白帧）不做视觉状态臆断
    if mean_v < 45.0:
        return {
            "visual_state": "unknown",
            "slot_state_hint": None,
            "is_locked": False,
            "x2_badge_detected": x2_detected,
            "multiplier_hint": 2 if x2_detected else None,
            "mean_v": round(mean_v, 2),
            "orange_ratio": round(o_ratio, 4),
        }

    if mean_v > 105.0:
        v_state = "filled"
        s_hint = "filled"
        is_locked = False
    elif l_v > 130.0 and r_v > 130.0:
        v_state = "open_plus"
        s_hint = "empty"
        is_locked = False
    else:
        v_state = "locked"
        s_hint = "empty"
        is_locked = True

    return {
        "visual_state": v_state,
        "slot_state_hint": s_hint,
        "is_locked": is_locked,
        "x2_badge_detected": x2_detected,
        "multiplier_hint": 2 if x2_detected else 1,
        "mean_v": round(mean_v, 2),
        "left_arm_v": round(l_v, 2),
        "right_arm_v": round(r_v, 2),
        "orange_ratio": round(o_ratio, 4),
    }


def parse_blessing_constellation_image(
    frame: Any,
    *,
    ocr_engine: Any = None,
    icon_matcher: BlessingIconMatcher | None = None,
    constellation_index: int = 1,
    slot_index_offset: int = 0,
    source_path: str = "",
) -> dict[str, Any]:
    """纯离线/单帧解析一张 1280x720 星座祝福详情截图（星座名、合计分数、激活等级与 5 槽属性/职业/倍率/状态）。"""
    matcher = icon_matcher or BlessingIconMatcher()
    ocr = ocr_engine
    if ocr is None and hasattr(fd, "get_shared_fast_ocr"):
        try:
            ocr = fd.get_shared_fast_ocr()
        except Exception:
            ocr = None

    header_lines: list[str] = []
    if ocr is not None and frame is not None:
        hdr_txt = str(ocr.ocr_full(frame, BLESSING_ROIS["header"]) or "").strip()
        sc_txt = str(ocr.ocr_full(frame, BLESSING_ROIS["score_and_tier"]) or "").strip()
        if hdr_txt:
            header_lines.extend(p.strip() for p in hdr_txt.split("|") if p.strip())
        if sc_txt:
            header_lines.extend(p.strip() for p in sc_txt.split("|") if p.strip())
        # 若主区未识别出分数或等级，用紧框兜底补读
        joined_tmp = " | ".join(header_lines)
        if not _SCORE_LABEL_RE.search(joined_tmp):
            num_txt = str(ocr.ocr_line(frame, BLESSING_ROIS["total_score"]) or "").strip()
            num_digits = re.sub(r"[^0-9,]", "", num_txt)
            if num_digits:
                header_lines.append(f"合计分数 {num_digits}")
        if not _TIER_RE.search(joined_tmp):
            lv_txt = str(ocr.ocr_line(frame, BLESSING_ROIS["active_level"]) or "").strip()
            if lv_txt:
                header_lines.append(lv_txt)

    raw_slots: list[dict[str, Any]] = []
    for s_idx in range(BLESSING_SLOTS_PER_CONSTELLATION):
        icon_res = matcher.match_slot(frame, s_idx)
        vis = detect_blessing_slot_visual_state(frame, s_idx)
        slot_payload: dict[str, Any] = {
            "icon_match": icon_res,
            "visual_state": vis["visual_state"],
            "is_locked": vis["is_locked"],
            "x2_badge_detected": vis["x2_badge_detected"],
        }
        if vis["multiplier_hint"] in (1, 2):
            slot_payload["multiplier"] = vis["multiplier_hint"]
        if vis["slot_state_hint"] == "empty":
            slot_payload["is_empty"] = True
        elif vis["slot_state_hint"] == "filled":
            slot_payload["is_filled_portrait"] = True
        raw_slots.append(slot_payload)

    parsed = parse_blessing_constellation_frame(
        {
            "header_ocr": header_lines,
            "slots": raw_slots,
            "source_path": source_path,
        },
        constellation_index=constellation_index,
        slot_index_offset=slot_index_offset,
        icon_matcher=matcher,
    )
    if source_path:
        parsed["source_path"] = source_path
    return parsed


def parse_constraint_attribute(raw: Any, *, allow_single_cn_substring: bool = True) -> str | None:
    """严格解析属性限制：仅识别明确属性词或明确「不限」，无法识别返回 None（绝不脑补）。"""
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    low = txt.lower()
    if low in _ANY_TOKENS:
        return "any"
    if low in _ELEMENT_ALIASES:
        return _ELEMENT_ALIASES[low]
    # 在复合文本中搜索显式标注（优先匹配多字属性词，避免把英雄名如「暗影罗季」中的单字误判为属性）
    tokens = {tok.strip().lower() for tok in re.split(r"[\s/|·:：,，]+", txt) if tok.strip()}
    for alias in sorted(_ELEMENT_ALIASES.keys(), key=len, reverse=True):
        if any("\u4e00" <= ch <= "\u9fff" for ch in alias):
            if len(alias) == 1 and not allow_single_cn_substring:
                if alias in tokens:
                    return _ELEMENT_ALIASES[alias]
                continue
            if alias in txt:
                return _ELEMENT_ALIASES[alias]
        else:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
                return _ELEMENT_ALIASES[alias]
    if any(tok in txt for tok in ("属性不限", "不限属性", "全属性", "任意属性")):
        return "any"
    return None


def parse_constraint_role(raw: Any) -> str | None:
    """严格解析职业限制：仅识别明确职业词或明确「不限」，无法识别返回 None（绝不脑补）。"""
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    low = txt.lower()
    if low in _ANY_TOKENS:
        return "any"
    if low in _ROLE_ALIASES:
        return _ROLE_ALIASES[low]
    # 防止把「射手座」误识别为职业「射手」
    cleaned = txt.replace("射手座", "")
    cleaned_low = cleaned.lower()
    for alias in sorted(_ROLE_ALIASES.keys(), key=len, reverse=True):
        if any("\u4e00" <= ch <= "\u9fff" for ch in alias):
            if alias in cleaned:
                return _ROLE_ALIASES[alias]
        else:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", cleaned_low):
                return _ROLE_ALIASES[alias]
    if any(tok in txt for tok in ("职业不限", "不限职业", "全职业", "任意职业")):
        return "any"
    return None


def parse_constraint_zodiac(raw: Any, *, allow_short_cn: bool = True) -> str | None:
    """严格解析星座限制（12 星座或显式「不限」），未识别返回 None。"""
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    low = txt.lower()
    if low in _ANY_TOKENS:
        return "any"
    if low in _ZODIAC_ALIASES:
        return _ZODIAC_ALIASES[low]
    for alias in sorted(_ZODIAC_ALIASES.keys(), key=len, reverse=True):
        if any("\u4e00" <= ch <= "\u9fff" for ch in alias):
            if not allow_short_cn and not alias.endswith("座"):
                continue
            if alias in txt:
                return _ZODIAC_ALIASES[alias]
        else:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
                return _ZODIAC_ALIASES[alias]
    if any(tok in txt for tok in ("星座不限", "不限星座", "通用星座", "任意星座")):
        return "any"
    return None


def _parse_int_clean(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float):
        return int(round(raw)) if raw >= 0 else None
    txt = str(raw).strip()
    if not txt:
        return None
    m = re.fullmatch(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)", txt.replace(" ", ""))
    if m:
        return int(m.group(1).replace(",", ""))
    return None


def _extract_hero_name_from_ocr(raw_ocr_lines: Sequence[str], constellation_name: str = "") -> str:
    """从槽位原始 OCR 文本中回退提取英雄名（剔除属性/职业/星座/倍率/分数/空槽等噪声）。"""
    ignore_tokens: set[str] = set(_ANY_TOKENS)
    ignore_tokens.update(_nospace_lower(k) for k in _ELEMENT_ALIASES)
    ignore_tokens.update(_nospace_lower(k) for k in _ROLE_ALIASES)
    ignore_tokens.update(_nospace_lower(k) for k in _ZODIAC_ALIASES)
    ignore_tokens.update(_nospace_lower(h) for h in _EMPTY_SLOT_HINTS)
    if constellation_name:
        ignore_tokens.add(_nospace_lower(constellation_name))

    def _clean_candidate(line: str) -> str:
        s = _SCORE_LABEL_RE.sub(" ", line)
        s = _MULTIPLIER_2X_RE.sub(" ", s)
        s = _MULTIPLIER_1X_RE.sub(" ", s)
        s = _TIER_RE.sub(" ", s)
        s = re.sub(r"\bLv\.?\s*\d+\b", " ", s, flags=re.IGNORECASE)
        parts = [tok.strip() for tok in re.split(r"[\s/|·:：,，]+", s) if tok.strip()]
        kept: list[str] = []
        for tok in parts:
            low_tok = _nospace_lower(tok)
            if not low_tok or low_tok in ignore_tokens:
                continue
            if re.fullmatch(r"[0-9.,+%×xX-]+", tok):
                continue
            kept.append(tok)
        return " ".join(kept).strip()

    for line in raw_ocr_lines:
        raw_line = str(line or "").strip()
        if not raw_line:
            continue
        low_full = _nospace_lower(raw_line)
        if low_full in ignore_tokens or re.fullmatch(r"[0-9.,+%×xX-]+", raw_line):
            continue
        cand = _clean_candidate(raw_line)
        if not cand:
            continue
        if re.search(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9_ -]{1,}", cand):
            return cand
    return ""


def _parse_blessing_slot_record(
    raw_slot: Any,
    *,
    constellation_name: str,
    constellation_zodiac: str | None,
    is_universal: bool,
    global_slot_index: int,
    slot_no: int,
    icon_matcher: BlessingIconMatcher | None = None,
    frame: Any = None,
) -> dict[str, Any]:
    """解析单个祝福槽位：严格区分清晰识别、明确空槽与未识别（null + unconfirmed_reasons）。"""
    default_mult = BLESSING_DEFAULT_MULTIPLIERS[slot_no - 1] if 1 <= slot_no <= 5 else 1
    unconfirmed: list[str] = []
    warnings: list[str] = []

    if not isinstance(raw_slot, Mapping):
        raw_text = str(raw_slot or "").strip()
        raw_slot_map: dict[str, Any] = {"raw_ocr": [raw_text] if raw_text else []}
    else:
        raw_slot_map = dict(raw_slot)

    raw_ocr_lines = [e["text"] for e in _normalize_ocr_entries(raw_slot_map.get("raw_ocr") or raw_slot_map.get("ocr_lines"))]
    joined_ocr = " | ".join(raw_ocr_lines)

    # 0. 纯图标 ZNCC 模板匹配（优先于文本兜底；未加载模板或低置信度严格 Fail-Closed 返回 None）
    icon_match: dict[str, Any] | None = None
    icon_match_status: str | None = None
    raw_icon_match = raw_slot_map.get("icon_match")
    if isinstance(raw_icon_match, Mapping):
        icon_match = dict(raw_icon_match)
        raw_st = icon_match.get("icon_match_status")
        icon_match_status = str(raw_st) if raw_st is not None else None
    elif raw_slot_map.get("attr_crop") is not None or raw_slot_map.get("role_crop") is not None:
        matcher = icon_matcher or BlessingIconMatcher()
        icon_match = matcher.match_slot_crops(
            raw_slot_map.get("attr_crop"),
            raw_slot_map.get("role_crop"),
            slot_no=slot_no,
        )
        icon_match_status = str(icon_match["icon_match_status"])
    elif frame is not None and 1 <= slot_no <= len(BLESSING_ROIS["slot_cards"]):
        matcher = icon_matcher or BlessingIconMatcher()
        icon_match = matcher.match_slot(frame, slot_no - 1)
        icon_match_status = str(icon_match["icon_match_status"])
    elif raw_slot_map.get("icon_match_status") is not None:
        icon_match_status = str(raw_slot_map.get("icon_match_status"))

    # 1. 倍率解析（显式字段 > OCR > 默认前3槽1x/后2槽2x）
    multiplier: int = default_mult
    raw_mult = raw_slot_map.get("multiplier", raw_slot_map.get("score_multiplier"))
    if raw_mult is not None and not isinstance(raw_mult, bool):
        try:
            mv = int(round(float(raw_mult)))
            if mv in (1, 2):
                multiplier = mv
            else:
                warnings.append(f"unexpected_multiplier:{raw_mult}")
        except (TypeError, ValueError):
            if _MULTIPLIER_2X_RE.search(str(raw_mult)):
                multiplier = 2
            elif _MULTIPLIER_1X_RE.search(str(raw_mult)):
                multiplier = 1
    elif joined_ocr:
        if _MULTIPLIER_2X_RE.search(joined_ocr):
            multiplier = 2
        elif _MULTIPLIER_1X_RE.search(joined_ocr):
            multiplier = 1
    if multiplier != default_mult:
        warnings.append(f"multiplier_differs_from_position_default:{multiplier}!=default_{default_mult}")

    # 2. 限制星座（显式字段 -> OCR -> 所属非通用星座名）
    raw_zodiac = raw_slot_map.get("required_zodiac", raw_slot_map.get("zodiac"))
    req_zodiac = parse_constraint_zodiac(raw_zodiac)
    if req_zodiac is None and joined_ocr:
        req_zodiac = parse_constraint_zodiac(joined_ocr, allow_short_cn=False)
    if req_zodiac is None:
        if is_universal:
            # 通用星座只有在显式声明通用/不限时才填 "any"；否则若未识别也标 null
            if raw_slot_map.get("universal_any_confirmed") or any(tok in joined_ocr for tok in ("不限", "任意", "通用")):
                req_zodiac = "any"
        elif constellation_zodiac:
            req_zodiac = constellation_zodiac
    if req_zodiac is None:
        unconfirmed.append("required_zodiac_unrecognized")

    # 3. 限制属性（优先图标 ZNCC 匹配，其次显式字段与 OCR；未清晰识别必须为 None，绝不脑补）
    icon_attr_val = None
    if isinstance(icon_match, Mapping):
        attr_info = icon_match.get("attribute")
        if isinstance(attr_info, Mapping) and attr_info.get("status") in (
            BLESSING_ICON_STATUS_MATCHED,
            BLESSING_ICON_STATUS_UNRESTRICTED,
        ):
            icon_attr_val = attr_info.get("value")
        elif icon_match.get("required_attribute"):
            icon_attr_val = icon_match.get("required_attribute")
    req_attr = parse_constraint_attribute(icon_attr_val)
    if req_attr is None:
        raw_attr = raw_slot_map.get(
            "required_attribute",
            raw_slot_map.get("attribute", raw_slot_map.get("element", raw_slot_map.get("attribute_icon"))),
        )
        req_attr = parse_constraint_attribute(raw_attr)
    if req_attr is None and joined_ocr:
        req_attr = parse_constraint_attribute(joined_ocr, allow_single_cn_substring=False)
    if req_attr is None:
        unconfirmed.append("required_attribute_unrecognized")

    # 4. 限制职业（优先图标 ZNCC 匹配，其次显式字段与 OCR；未清晰识别必须为 None，绝不脑补）
    icon_role_val = None
    if isinstance(icon_match, Mapping):
        role_info = icon_match.get("role")
        if isinstance(role_info, Mapping) and role_info.get("status") in (
            BLESSING_ICON_STATUS_MATCHED,
            BLESSING_ICON_STATUS_UNRESTRICTED,
        ):
            icon_role_val = role_info.get("value")
        elif icon_match.get("required_role"):
            icon_role_val = icon_match.get("required_role")
    req_role = parse_constraint_role(icon_role_val)
    if req_role is None:
        raw_role = raw_slot_map.get(
            "required_role",
            raw_slot_map.get("role", raw_slot_map.get("class", raw_slot_map.get("role_icon"))),
        )
        req_role = parse_constraint_role(raw_role)
    if req_role is None and joined_ocr:
        req_role = parse_constraint_role(joined_ocr)
    if req_role is None:
        unconfirmed.append("required_role_unrecognized")

    # 5. 英雄名与槽位状态（区分 filled / empty / unverified；实机仅传 raw_ocr 时支持回退提取）
    raw_hero = raw_slot_map.get("hero", raw_slot_map.get("hero_name", raw_slot_map.get("name")))
    hero_str = str(raw_hero).strip() if raw_hero is not None else ""
    is_explicit_empty = bool(raw_slot_map.get("is_empty")) or any(h in _nospace_lower(joined_ocr) for h in _EMPTY_SLOT_HINTS)
    is_filled_portrait = bool(raw_slot_map.get("is_filled_portrait"))
    if hero_str and any(h == _nospace_lower(hero_str) for h in _EMPTY_SLOT_HINTS):
        is_explicit_empty = True
        hero_str = ""
    if not hero_str and not is_explicit_empty and raw_ocr_lines:
        hero_str = _extract_hero_name_from_ocr(raw_ocr_lines, constellation_name=constellation_name)

    hero: str | None
    if hero_str:
        hero = hero_str
        slot_state = "filled"
    elif is_filled_portrait:
        hero = None
        slot_state = "filled"
    elif is_explicit_empty:
        hero = None
        slot_state = "empty"
    else:
        hero = None
        slot_state = "unverified"
        unconfirmed.append("hero_unrecognized")

    # 6. 分数（raw_es 为未乘倍率原始分，expected_es 为乘倍率后的槽位加权分，与 Check #12 严格对齐）
    raw_score = raw_slot_map.get("raw_es", raw_slot_map.get("score", raw_slot_map.get("es")))
    if raw_score is None and raw_slot_map.get("expected_es") is not None:
        exp_val = _parse_int_clean(raw_slot_map.get("expected_es"))
        raw_score = (exp_val // multiplier) if (exp_val is not None and multiplier > 0) else exp_val
    score = _parse_int_clean(raw_score)
    if score is None and joined_ocr:
        m_sc = _SCORE_LABEL_RE.search(joined_ocr)
        if m_sc:
            score = _parse_int_clean(m_sc.group(1))
    if slot_state == "filled" and score is None and not is_filled_portrait:
        unconfirmed.append("score_unrecognized")
    elif slot_state == "empty" and score is None:
        # 空槽无英雄分数，保持 score=None，不计入失败，只记状态为 empty
        pass

    weighted_score = (score * multiplier) if score is not None else None
    verified = (len(unconfirmed) == 0) and (slot_state in ("filled", "empty"))

    slot_out: dict[str, Any] = {
        "slot_index": global_slot_index,
        "slot_no": slot_no,
        "constellation": constellation_name,
        "required_zodiac": req_zodiac,
        "required_attribute": req_attr,
        "required_role": req_role,
        "multiplier": multiplier,
        "hero": hero,
        "expected_es": weighted_score,
        "raw_es": score,
        "score": score,
        "weighted_score": weighted_score,
        "slot_state": slot_state,
        "icon_match_status": icon_match_status,
        "verified": verified,
        "unconfirmed_reasons": unconfirmed,
        "warnings": warnings,
        "raw_ocr": raw_ocr_lines,
    }
    if "visual_state" in raw_slot_map:
        slot_out["visual_state"] = raw_slot_map["visual_state"]
    if "is_locked" in raw_slot_map:
        slot_out["is_locked"] = bool(raw_slot_map["is_locked"])
    if "x2_badge_detected" in raw_slot_map:
        slot_out["x2_badge_detected"] = bool(raw_slot_map["x2_badge_detected"])
    if isinstance(icon_match, Mapping):
        slot_out["icon_match"] = {
            "attribute": icon_match.get("attribute"),
            "role": icon_match.get("role"),
        }
    return slot_out


def parse_blessing_constellation_frame(
    frame_data: Mapping[str, Any] | None,
    *,
    constellation_index: int,
    slot_index_offset: int,
    icon_matcher: BlessingIconMatcher | None = None,
) -> dict[str, Any]:
    """解析单座祝福星座（含名称、总分、1–5 档位与 5 个槽位）。"""
    if not isinstance(frame_data, Mapping):
        empty_slots = [
            {
                "slot_index": slot_index_offset + s_idx,
                "slot_no": s_idx + 1,
                "constellation": "",
                "required_zodiac": None,
                "required_attribute": None,
                "required_role": None,
                "multiplier": BLESSING_DEFAULT_MULTIPLIERS[s_idx],
                "hero": None,
                "expected_es": None,
                "raw_es": None,
                "score": None,
                "weighted_score": None,
                "slot_state": "unverified",
                "icon_match_status": None,
                "verified": False,
                "unconfirmed_reasons": ["constellation_not_scanned"],
                "warnings": [],
                "raw_ocr": [],
            }
            for s_idx in range(BLESSING_SLOTS_PER_CONSTELLATION)
        ]
        return {
            "constellation_index": constellation_index,
            "name": None,
            "constellation": "",
            "zodiac": None,
            "is_universal": constellation_index == BLESSING_CONSTELLATION_COUNT,
            "boss_element": None,
            "total_score": None,
            "tier": None,
            "verified": False,
            "unconfirmed_reasons": ["constellation_not_scanned"],
            "slots": empty_slots,
            "raw_ocr": [],
        }

    header_ocr = [e["text"] for e in _normalize_ocr_entries(frame_data.get("header_ocr") or frame_data.get("raw_ocr"))]
    header_joined = " | ".join(header_ocr)

    is_universal = bool(frame_data.get("is_universal", frame_data.get("universal", False)))
    raw_name = str(frame_data.get("name") or frame_data.get("constellation") or "").strip()
    if not raw_name and header_joined:
        z_from_hdr = parse_constraint_zodiac(header_joined, allow_short_cn=False)
        if z_from_hdr and z_from_hdr in ZODIAC_EN_TITLE:
            raw_name = ZODIAC_EN_TITLE[z_from_hdr]
        elif any(tok in header_joined for tok in ("通用", "星辰的祝福", "Universal")):
            raw_name = "Universal"
            is_universal = True

    if any(tok in raw_name.lower() for tok in ("universal", "通用", "全星座")):
        is_universal = True

    zodiac = parse_constraint_zodiac(frame_data.get("zodiac") or raw_name)
    if zodiac == "any":
        is_universal = True

    boss_element = parse_constraint_attribute(
        frame_data.get("boss_element", frame_data.get("element", header_joined))
    )
    if is_universal and boss_element is None:
        boss_element = "any"

    # 总分与档位（1-5级）
    total_score = _parse_int_clean(frame_data.get("total_score", frame_data.get("score")))
    if total_score is None and header_joined:
        m_ts = _SCORE_LABEL_RE.search(header_joined)
        if m_ts:
            total_score = _parse_int_clean(m_ts.group(1))

    tier: int | None = None
    raw_tier = frame_data.get("tier", frame_data.get("level", frame_data.get("grade")))
    if raw_tier is not None and not isinstance(raw_tier, bool):
        t_val = _parse_int_clean(raw_tier)
        if t_val is not None and 0 <= t_val <= 5:
            tier = t_val
        else:
            m_tr = _TIER_RE.search(str(raw_tier))
            if m_tr:
                tier = int(m_tr.group(1) or m_tr.group(2))
    elif header_joined:
        m_tr = _TIER_RE.search(header_joined)
        if m_tr:
            tier = int(m_tr.group(1) or m_tr.group(2))

    c_unconfirmed: list[str] = []
    if not raw_name:
        c_unconfirmed.append("constellation_name_unrecognized")
    if total_score is None:
        c_unconfirmed.append("total_score_unrecognized")
    if tier is None:
        c_unconfirmed.append("tier_unrecognized")

    raw_slots = frame_data.get("slots")
    if not isinstance(raw_slots, list):
        raw_slots = []
    raw_frame_img = frame_data.get("frame", frame_data.get("image"))

    parsed_slots: list[dict[str, Any]] = []
    for s_idx in range(BLESSING_SLOTS_PER_CONSTELLATION):
        s_raw = raw_slots[s_idx] if s_idx < len(raw_slots) else None
        if s_raw is None:
            parsed_slots.append(
                {
                    "slot_index": slot_index_offset + s_idx,
                    "slot_no": s_idx + 1,
                    "constellation": raw_name,
                    "required_zodiac": zodiac if (zodiac and not is_universal) else None,
                    "required_attribute": None,
                    "required_role": None,
                    "multiplier": BLESSING_DEFAULT_MULTIPLIERS[s_idx],
                    "hero": None,
                    "expected_es": None,
                    "raw_es": None,
                    "score": None,
                    "weighted_score": None,
                    "slot_state": "unverified",
                    "icon_match_status": None,
                    "verified": False,
                    "unconfirmed_reasons": ["slot_ocr_missing"],
                    "warnings": [],
                    "raw_ocr": [],
                }
            )
        else:
            parsed_slots.append(
                _parse_blessing_slot_record(
                    s_raw,
                    constellation_name=raw_name,
                    constellation_zodiac=zodiac,
                    is_universal=is_universal,
                    global_slot_index=slot_index_offset + s_idx,
                    slot_no=s_idx + 1,
                    icon_matcher=icon_matcher,
                    frame=raw_frame_img,
                )
            )

    all_slots_verified = all(s["verified"] for s in parsed_slots)
    if not all_slots_verified:
        c_unconfirmed.append("contains_unverified_slots")

    return {
        "constellation_index": constellation_index,
        "name": raw_name or None,
        "constellation": raw_name,
        "zodiac": zodiac,
        "zodiac_zh": ZODIAC_ZH_LABELS.get(zodiac, "通用" if is_universal else None) if zodiac else ("通用" if is_universal else None),
        "is_universal": is_universal,
        "boss_element": boss_element,
        "total_score": total_score,
        "tier": tier,
        "verified": (len(c_unconfirmed) == 0),
        "unconfirmed_reasons": c_unconfirmed,
        "slots": parsed_slots,
        "raw_ocr": header_ocr,
    }


def build_blessing_slots_payload(
    constellation_frames: Sequence[Mapping[str, Any] | None],
    *,
    skip_universal: bool = False,
    mode: str = "mock_offline",
    source: str = "",
    icon_matcher: BlessingIconMatcher | None = None,
) -> dict[str, Any]:
    """汇总 6 座 30 槽采录结果，生成兼容 regear_pipeline / regear_report Check #12 的标准对象。"""
    target_constellations = 5 if skip_universal else BLESSING_CONSTELLATION_COUNT
    expected_slots = BLESSING_SKIP_UNIVERSAL_EXPECTED_SLOTS if skip_universal else BLESSING_DEFAULT_EXPECTED_SLOTS

    constellations: list[dict[str, Any]] = []
    flat_slots: list[dict[str, Any]] = []
    scanned_count = 0

    for c_idx in range(target_constellations):
        raw_c = constellation_frames[c_idx] if c_idx < len(constellation_frames) else None
        if raw_c is not None:
            scanned_count += 1
        parsed_c = parse_blessing_constellation_frame(
            raw_c,
            constellation_index=c_idx + 1,
            slot_index_offset=len(flat_slots),
            icon_matcher=icon_matcher,
        )
        constellations.append(parsed_c)
        flat_slots.extend(parsed_c["slots"])

    filled_slots = sum(1 for s in flat_slots if s["slot_state"] == "filled")
    empty_slots = sum(1 for s in flat_slots if s["slot_state"] == "empty")
    verified_slots = sum(1 for s in flat_slots if s["verified"])
    unverified_slots = len(flat_slots) - verified_slots

    weighted_vals = [s["weighted_score"] for s in flat_slots if s["weighted_score"] is not None]
    observed_weighted_es = sum(weighted_vals) if weighted_vals else None
    all_filled_scored = filled_slots == expected_slots and all(s["weighted_score"] is not None for s in flat_slots)
    expected_total_es = observed_weighted_es if all_filled_scored else None

    unconfirmed_reasons: list[str] = []
    if scanned_count < target_constellations:
        unconfirmed_reasons.append(f"constellations_incomplete:{scanned_count}/{target_constellations}")
    if unverified_slots > 0:
        unconfirmed_reasons.append(f"unverified_slots:{unverified_slots}/{expected_slots}")

    return {
        "schema_version": INSPECTOR_SCHEMA_VERSION,
        "mode": mode,
        "source": source,
        "expected_slots": expected_slots,
        "skip_universal": bool(skip_universal),
        "nightmare_min_es": BLESSING_NIGHTMARE_MIN_ES,
        "constellation_count": target_constellations,
        "slots_per_constellation": BLESSING_SLOTS_PER_CONSTELLATION,
        "scanned_constellations": scanned_count,
        "total_slots": len(flat_slots),
        "filled_slots": filled_slots,
        "empty_slots": empty_slots,
        "verified_slots": verified_slots,
        "unverified_slots": unverified_slots,
        "complete": (scanned_count == target_constellations and unverified_slots == 0),
        "verified": (scanned_count == target_constellations and unverified_slots == 0),
        "expected_total_es": expected_total_es,
        "observed_weighted_es": observed_weighted_es,
        "unconfirmed_reasons": unconfirmed_reasons,
        "constellations": constellations,
        "slots": flat_slots,
    }


def export_blessing_slots_json(blessing_result: Mapping[str, Any], out_path: str) -> str:
    """导出标准 blessing_slots.json（直接兼容 regear_pipeline.py 与 regear_report.py --blessing-json）。"""
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(dict(blessing_result), fh, ensure_ascii=False, indent=2)
    return out_path


def inspect_blessing_slots(
    driver: Any = None,
    *,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    constellation_frames: Sequence[Mapping[str, Any] | None] | None = None,
    constellation_image_paths: Sequence[str] | None = None,
    skip_universal: bool = False,
    out_blessing_json: str = "",
    guard: ReadOnlyGuard | None = None,
    icon_matcher: BlessingIconMatcher | None = None,
    ocr_engine: Any = None,
) -> dict[str, Any]:
    """当季「星座的祝福」6 座 30 槽只读采录状态机（基于 6 座星盘纹章导航与实拍图标模板匹配）。"""
    active_guard = guard or ReadOnlyGuard(dry_run=dry_run)
    target_constellations = 5 if skip_universal else BLESSING_CONSTELLATION_COUNT

    # 路径 A0：直接传入 1280x720 实拍 PNG 路径列表做离线回放
    if constellation_image_paths is not None:
        active_matcher = icon_matcher or BlessingIconMatcher()
        parsed_constellations: list[dict[str, Any]] = []
        flat_slots: list[dict[str, Any]] = []
        for c_idx in range(target_constellations):
            img_path = constellation_image_paths[c_idx] if c_idx < len(constellation_image_paths) else ""
            if img_path and os.path.isfile(img_path):
                frame = fd.load_bgr_from_file(img_path)
                c_parsed = parse_blessing_constellation_image(
                    frame,
                    ocr_engine=ocr_engine,
                    icon_matcher=active_matcher,
                    constellation_index=c_idx + 1,
                    slot_index_offset=len(flat_slots),
                    source_path=os.path.basename(img_path),
                )
            else:
                c_parsed = parse_blessing_constellation_frame(
                    None,
                    constellation_index=c_idx + 1,
                    slot_index_offset=len(flat_slots),
                    icon_matcher=active_matcher,
                )
            parsed_constellations.append(c_parsed)
            flat_slots.extend(c_parsed["slots"])

        expected_slots = BLESSING_SKIP_UNIVERSAL_EXPECTED_SLOTS if skip_universal else BLESSING_DEFAULT_EXPECTED_SLOTS
        scanned_count = sum(1 for c in parsed_constellations if c.get("name"))
        filled_slots = sum(1 for s in flat_slots if s["slot_state"] == "filled")
        empty_slots = sum(1 for s in flat_slots if s["slot_state"] == "empty")
        verified_slots = sum(1 for s in flat_slots if s["verified"])
        unverified_slots = len(flat_slots) - verified_slots
        unconfirmed_reasons: list[str] = []
        if scanned_count < target_constellations:
            unconfirmed_reasons.append(f"constellations_incomplete:{scanned_count}/{target_constellations}")
        if unverified_slots > 0:
            unconfirmed_reasons.append(f"unverified_slots:{unverified_slots}/{expected_slots}")
        res: dict[str, Any] = {
            "schema_version": INSPECTOR_SCHEMA_VERSION,
            "mode": "offline_png_replay",
            "source": f"{len(constellation_image_paths)} png frames",
            "expected_slots": expected_slots,
            "skip_universal": bool(skip_universal),
            "nightmare_min_es": BLESSING_NIGHTMARE_MIN_ES,
            "constellation_count": target_constellations,
            "slots_per_constellation": BLESSING_SLOTS_PER_CONSTELLATION,
            "scanned_constellations": scanned_count,
            "total_slots": len(flat_slots),
            "filled_slots": filled_slots,
            "empty_slots": empty_slots,
            "verified_slots": verified_slots,
            "unverified_slots": unverified_slots,
            "complete": (scanned_count == target_constellations and unverified_slots == 0),
            "verified": (scanned_count == target_constellations and unverified_slots == 0),
            "expected_total_es": None,
            "observed_weighted_es": sum(int(c["total_score"]) for c in parsed_constellations if c.get("total_score") is not None),
            "unconfirmed_reasons": unconfirmed_reasons,
            "constellations": parsed_constellations,
            "slots": flat_slots,
            "icon_matcher": active_matcher.summary(),
            "guard": active_guard.summary(),
        }
        if out_blessing_json:
            export_blessing_slots_json(res, out_blessing_json)
            res["exported_json"] = out_blessing_json
        return res

    # 路径 A：直接传入结构化帧
    if constellation_frames is not None:
        res = build_blessing_slots_payload(
            constellation_frames,
            skip_universal=skip_universal,
            mode="direct_frames",
            icon_matcher=icon_matcher,
        )
        res["guard"] = active_guard.summary()
        if out_blessing_json:
            export_blessing_slots_json(res, out_blessing_json)
            res["exported_json"] = out_blessing_json
        return res

    # 路径 B：离线 mock 帧目录（支持 JSON 或 6 张 slot_<zodiac>.png 原图回放）
    if mock_frames_dir:
        mock_data, src_path = _load_mock_section(mock_frames_dir, "blessing_slots")
        if mock_data is None and os.path.isdir(mock_frames_dir):
            png_paths = [
                os.path.join(mock_frames_dir, f"slot_{z}.png")
                for z in BLESSING_STARMAP_ORDER
                if os.path.isfile(os.path.join(mock_frames_dir, f"slot_{z}.png"))
            ]
            if png_paths:
                return inspect_blessing_slots(
                    constellation_image_paths=png_paths,
                    skip_universal=skip_universal,
                    out_blessing_json=out_blessing_json,
                    guard=active_guard,
                    icon_matcher=icon_matcher,
                    ocr_engine=ocr_engine,
                )
        frames_list: list[Mapping[str, Any] | None] = []
        if isinstance(mock_data, dict):
            if isinstance(mock_data.get("constellations"), list):
                frames_list = list(mock_data["constellations"])
            elif isinstance(mock_data.get("frames"), list):
                frames_list = list(mock_data["frames"])
        elif isinstance(mock_data, list):
            frames_list = list(mock_data)

        res = build_blessing_slots_payload(
            frames_list,
            skip_universal=skip_universal,
            mode="mock_offline",
            source=src_path or mock_frames_dir,
            icon_matcher=icon_matcher,
        )
        if not frames_list and "mock_blessing_frames_missing" not in res["unconfirmed_reasons"]:
            res["unconfirmed_reasons"].append("mock_blessing_frames_missing")
        res["guard"] = active_guard.summary()
        if out_blessing_json:
            export_blessing_slots_json(res, out_blessing_json)
            res["exported_json"] = out_blessing_json
        return res

    # 路径 C：默认 dry-run（严格 0 点击，输出 6 座星盘纹章导航与逐座进出只读采录计划）
    if dry_run:
        active_guard.safe_tap(
            None,
            "open_battle",
            INSPECT_COORDS["lobby_battle_tap"],
            desc="大厅 -> 战斗 (1210,324)",
        )
        active_guard.safe_tap(
            None,
            "open_battle_season",
            INSPECT_COORDS["battle_season_tap"],
            desc="战斗 -> 赛季 (308,120)",
        )
        active_guard.safe_tap(
            None,
            "open_constellation_trial",
            INSPECT_COORDS["season_constellation_trial_tap"],
            desc="赛季 -> 星座考验 (431,321)",
        )
        active_guard.safe_tap(
            None,
            "open_blessing",
            INSPECT_COORDS["trial_hub_blessing_tap"],
            desc="星座考验 -> 星座祝福 6 座星盘主页 (738,621)",
        )
        tabs = INSPECT_COORDS["blessing_constellation_tabs"]
        for idx in range(target_constellations):
            tab_xy = tabs[idx % len(tabs)]
            z_key = BLESSING_STARMAP_ORDER[idx % len(BLESSING_STARMAP_ORDER)]
            z_zh = ZODIAC_ZH_LABELS.get(z_key, z_key)
            active_guard.safe_tap(
                None,
                "select_constellation_tab",
                tab_xy,
                desc=f"从星盘点击第 {idx + 1} 座纹章「{z_zh}」{tab_xy}，采录 5 槽（前3槽1x/后2槽X2）",
            )
            active_guard.safe_tap(
                None,
                "navigate_back",
                INSPECT_COORDS["back_top_left"],
                desc=f"采录「{z_zh}」完毕，点击左上返回 (39,30) 回到 6 座星盘主页",
            )
        active_guard.safe_tap(
            None,
            "navigate_back",
            INSPECT_COORDS["back_top_left"],
            desc="全部星座采录完毕，安全返回上级（命中大厅锚点即停，严禁在大厅点(39,30)）",
        )
        res = build_blessing_slots_payload(
            [],
            skip_universal=skip_universal,
            mode="dry_run",
            icon_matcher=icon_matcher,
        )
        res["unconfirmed_reasons"].append("dry_run_mode_no_live_capture")
        res["planned_rois"] = {
            "header": list(BLESSING_ROIS["header"]),
            "score_and_tier": list(BLESSING_ROIS["score_and_tier"]),
            "total_score": list(BLESSING_ROIS["total_score"]),
            "active_level": list(BLESSING_ROIS["active_level"]),
            "slot_cards": [list(b) for b in BLESSING_ROIS["slot_cards"]],
            "slot_icon_offsets": {k: list(v) for k, v in BLESSING_SLOT_ICON_OFFSETS.items()},
        }
        res["guard"] = active_guard.summary()
        return res

    # 路径 D：实时只读状态机（--execute，假定已位于 6 座星盘主页或逐座进出）
    if driver is None:
        res = build_blessing_slots_payload([], skip_universal=skip_universal, mode="execute", icon_matcher=icon_matcher)
        res["unconfirmed_reasons"].append("driver_unavailable")
        res["guard"] = active_guard.summary()
        return res

    tabs = INSPECT_COORDS["blessing_constellation_tabs"]
    active_matcher = icon_matcher or BlessingIconMatcher()
    captured_frames: list[dict[str, Any]] = []
    try:
        for idx in range(target_constellations):
            tab_xy = tabs[idx % len(tabs)]
            z_key = BLESSING_STARMAP_ORDER[idx % len(BLESSING_STARMAP_ORDER)]
            z_zh = ZODIAC_ZH_LABELS.get(z_key, z_key)
            active_guard.safe_tap(
                driver,
                "select_constellation_tab",
                tab_xy,
                wait_s=0.35,
                desc=f"从 6 座星盘只读点入第 {idx + 1} 座「{z_zh}」{tab_xy}",
            )
            cur_frame: Any = None
            if hasattr(driver, "snap"):
                cur_frame = driver.snap()
            hdr_entries = _ocr_entries_from_driver_box(driver, BLESSING_ROIS["header"])
            score_entries = _ocr_entries_from_driver_box(driver, BLESSING_ROIS["score_and_tier"])
            active_guard.assert_popup_safe(
                [e["text"] for e in hdr_entries + score_entries],
                context=f"blessing_constellation_{idx + 1}",
            )
            slot_frames: list[dict[str, Any]] = []
            for s_idx, s_box in enumerate(BLESSING_ROIS["slot_cards"]):
                s_entries = _ocr_entries_from_driver_box(driver, s_box)
                icon_match_res = active_matcher.match_slot(cur_frame, s_idx)
                vis = detect_blessing_slot_visual_state(cur_frame, s_idx)
                sf: dict[str, Any] = {
                    "raw_ocr": [e["text"] for e in s_entries],
                    "icon_match": icon_match_res,
                }
                if vis["visual_state"] != "unknown":
                    sf["visual_state"] = vis["visual_state"]
                    sf["is_locked"] = vis["is_locked"]
                    sf["x2_badge_detected"] = vis["x2_badge_detected"]
                    if vis["multiplier_hint"] in (1, 2):
                        sf["multiplier"] = vis["multiplier_hint"]
                    if not sf["raw_ocr"]:
                        if vis["slot_state_hint"] == "empty":
                            sf["is_empty"] = True
                        elif vis["slot_state_hint"] == "filled":
                            sf["is_filled_portrait"] = True
                slot_frames.append(sf)
            captured_frames.append(
                {
                    "header_ocr": [e["text"] for e in hdr_entries + score_entries],
                    "slots": slot_frames,
                }
            )
            # 退出单座详情回到 6 座星盘（严禁误在大厅点击 (39,30)）
            if not is_lobby_screen(driver):
                active_guard.safe_tap(
                    driver,
                    "navigate_back",
                    INSPECT_COORDS["back_top_left"],
                    wait_s=0.30,
                    desc=f"退出「{z_zh}」详情返回 6 座星盘主页",
                )
    finally:
        if not is_lobby_screen(driver):
            active_guard.safe_tap(
                driver,
                "navigate_back",
                INSPECT_COORDS["back_top_left"],
                wait_s=0.25,
                desc="星座的祝福采录结束，只读返回上级",
            )

    res = build_blessing_slots_payload(
        captured_frames,
        skip_universal=skip_universal,
        mode="execute",
        icon_matcher=active_matcher,
    )
    res["icon_matcher"] = active_matcher.summary()
    res["guard"] = active_guard.summary()
    if out_blessing_json:
        export_blessing_slots_json(res, out_blessing_json)
        res["exported_json"] = out_blessing_json
    return res


# ---------------------------------------------------------------------------
# 7. 模块 3：活动中心逐页逐档核验（严禁误判已完成导致漏领奖励）
# ---------------------------------------------------------------------------

_EVENT_CLAIMED_RE = re.compile(
    r"(?:已全部领取|已全部領取|全部已领取|全部已領取|已领取|已領取|领取完毕|領取完畢|领取完成|已获得|已獲得|claimed|received|collected)",
    re.IGNORECASE,
)
_EVENT_CLAIMABLE_RE = re.compile(
    r"(?:可领取|可領取|待领取|待領取|点击领取|领取奖励|領取獎勵|立即领取|获得奖励|claim\s*reward|claimable|(?<![a-z])claim(?![a-z])|(?<![a-z])receive(?![a-z]))",
    re.IGNORECASE,
)
_EVENT_EXPIRED_RE = re.compile(r"(?:已结束|已結束|已过期|已過期|活动结束|expired|ended)", re.IGNORECASE)
_EVENT_IN_PROGRESS_RE = re.compile(
    r"(?:进行中|進行中|未达成|未達成|未完成|前往|去完成|挑战|挑戰|in\s*progress|ongoing|incomplete)",
    re.IGNORECASE,
)
_EVENT_COMPLETED_ONLY_RE = re.compile(
    r"(?:全部完成|已完成|任务完成|目标达成|已达成|达成|完成|completed|all\s*done|clear|done)",
    re.IGNORECASE,
)
_PROGRESS_PAIR_RE = re.compile(r"(?<!\d)(\d+)\s*/\s*(\d+)(?!\d)")
_REMAINING_D_DASH_RE = re.compile(r"\bD\s*[-－]\s*(\d+)\b", re.IGNORECASE)
_REMAINING_DAYS_RE = re.compile(r"(?:剩余|剩餘|还有|還有|距离结束)?\s*(\d+)\s*[天日](?:\s*(\d+)\s*(?:小时|小時|时))?", re.IGNORECASE)
_REMAINING_HOURS_ONLY_RE = re.compile(r"(?:剩余|剩餘|还有|還有)\s*(\d+)\s*(?:小时|小時|时|h)", re.IGNORECASE)
_DEADLINE_DATE_RE = re.compile(r"(?:截止|至|~|-)\s*(20\d{2}[./-]\d{1,2}[./-]\d{1,2}(?:\s+\d{1,2}:\d{2})?)")


def parse_event_remaining_days(text: str) -> tuple[float | None, str | None]:
    """从活动剩余时间/截止文案提取 (remaining_days, deadline_text)；无法解析返回 (None, None)。"""
    raw = str(text or "").strip()
    if not raw:
        return None, None

    deadline_text: str | None = None
    m_dl = _DEADLINE_DATE_RE.search(raw)
    if m_dl:
        deadline_text = m_dl.group(1).strip()

    m_dd = _REMAINING_D_DASH_RE.search(raw)
    if m_dd:
        return float(int(m_dd.group(1))), deadline_text or m_dd.group(0)

    m_days = _REMAINING_DAYS_RE.search(raw)
    if m_days:
        days = int(m_days.group(1))
        hours = int(m_days.group(2) or 0)
        return round(days + hours / 24.0, 2), deadline_text or m_days.group(0).strip()

    m_hrs = _REMAINING_HOURS_ONLY_RE.search(raw)
    if m_hrs:
        hrs = int(m_hrs.group(1))
        return round(hrs / 24.0, 2), deadline_text or m_hrs.group(0).strip()

    c_txt, c_sec = parse_countdown_text(raw)
    if c_sec is not None:
        return round(c_sec / 86400.0, 2), deadline_text or c_txt

    return None, deadline_text


def classify_event_tier(
    raw_text: str,
    *,
    has_red_dot: bool = False,
    explicit_status: str | None = None,
) -> tuple[str, str]:
    """对单个活动子任务/档位执行严格 6 分类，返回 (status, reason)。"""
    if explicit_status and explicit_status in EVENT_VALID_STATUSES:
        # 红点防覆盖：即使外部标注非可领，存在红点时仍强制标为 claimable
        if has_red_dot and explicit_status != EVENT_STATUS_CLAIMABLE:
            return EVENT_STATUS_CLAIMABLE, "red_dot_override"
        return explicit_status, "explicit_status"

    txt = str(raw_text or "").strip()
    if has_red_dot:
        return EVENT_STATUS_CLAIMABLE, "red_dot_detected"
    if not txt:
        return EVENT_STATUS_UNKNOWN, "tier_ocr_empty"

    # 1. 先检查“已领取”（防止「已领取/已全部领取」被误匹配为「领取」）
    has_claimed = bool(_EVENT_CLAIMED_RE.search(txt))
    # 剔除「已全部领取/全部已领取/已领取/领取完毕/领取完成/无法领取/claimed/received」后再检可领词
    scrubbed = re.sub(
        r"(?:已全部领取|已全部領取|全部已领取|全部已領取|已领取|已領取|领取完毕|領取完畢|领取完成|无法领取|不可领取|claimed|received|collected)",
        "",
        txt,
        flags=re.IGNORECASE,
    )
    has_claimable = bool(_EVENT_CLAIMABLE_RE.search(scrubbed)) or ("领取" in scrubbed and "无法" not in scrubbed and "不可" not in scrubbed)

    if has_claimable:
        return EVENT_STATUS_CLAIMABLE, "claimable_button_detected"
    if has_claimed:
        return EVENT_STATUS_CLAIMED, "claimed_verified"
    if _EVENT_EXPIRED_RE.search(txt):
        return EVENT_STATUS_EXPIRED, "expired_keyword"

    # 2. 检查进度 x/y（x < y 为进行中；x >= y 但未见「已领取」严禁判 claimed！）
    m_prog = _PROGRESS_PAIR_RE.search(txt)
    if m_prog:
        cur, tot = int(m_prog.group(1)), int(m_prog.group(2))
        if tot > 0 and cur < tot:
            return EVENT_STATUS_IN_PROGRESS, f"progress_incomplete:{cur}/{tot}"
        if tot > 0 and cur >= tot:
            return EVENT_STATUS_COMPLETED_UNVERIFIED, f"progress_full_but_claim_unverified:{cur}/{tot}"

    if _EVENT_IN_PROGRESS_RE.search(txt):
        return EVENT_STATUS_IN_PROGRESS, "in_progress_keyword"

    # 3. 仅见「完成/达成」但未确认领取 -> 严禁标为 claimed
    if _EVENT_COMPLETED_ONLY_RE.search(txt):
        return EVENT_STATUS_COMPLETED_UNVERIFIED, "completed_text_without_claimed_proof"

    return EVENT_STATUS_UNKNOWN, "unclassified_tier_text"


def _parse_single_event(raw_event: Mapping[str, Any], *, urgent_days: float = DEFAULT_URGENT_DAYS) -> dict[str, Any]:
    """解析单个活动（含逐档明细、整体状态推导、剩余天数与告警级别）。"""
    title = str(raw_event.get("title") or raw_event.get("name") or "").strip() or "未命名活动"
    tab = str(raw_event.get("tab") or raw_event.get("category") or "").strip()
    summary_text = str(raw_event.get("summary_text") or raw_event.get("card_text") or "").strip()
    has_red_dot = bool(raw_event.get("has_red_dot", False))
    all_pages_scanned = bool(raw_event.get("all_pages_scanned", True))

    rem_days = raw_event.get("remaining_days")
    if rem_days is not None and not isinstance(rem_days, bool):
        try:
            remaining_days: float | None = float(rem_days)
        except (TypeError, ValueError):
            remaining_days = None
    else:
        remaining_days = None

    deadline_text = str(raw_event.get("deadline_text") or "").strip() or None
    time_source = str(raw_event.get("time_text") or raw_event.get("remaining_text") or summary_text)
    if remaining_days is None or deadline_text is None:
        parsed_days, parsed_dl = parse_event_remaining_days(time_source)
        if remaining_days is None:
            remaining_days = parsed_days
        if deadline_text is None:
            deadline_text = parsed_dl

    raw_tiers = raw_event.get("tiers")
    detail_inspected = bool(raw_event.get("detail_inspected", isinstance(raw_tiers, list) and len(raw_tiers) > 0))
    parsed_tiers: list[dict[str, Any]] = []
    pending_rewards: list[str] = []

    if isinstance(raw_tiers, list):
        for idx, t in enumerate(raw_tiers):
            if isinstance(t, Mapping):
                t_name = str(t.get("name") or t.get("label") or f"档位{idx + 1}").strip()
                t_raw = str(t.get("raw_text") or t.get("status_text") or t.get("ocr_text") or "").strip()
                t_red = bool(t.get("has_red_dot", False))
                t_explicit = str(t.get("status") or "").strip() or None
                t_reward = str(t.get("reward") or "").strip()
            else:
                t_name = f"档位{idx + 1}"
                t_raw = str(t or "").strip()
                t_red = False
                t_explicit = None
                t_reward = ""
            t_status, t_reason = classify_event_tier(t_raw, has_red_dot=t_red, explicit_status=t_explicit)
            parsed_tiers.append(
                {
                    "tier_index": idx + 1,
                    "name": t_name,
                    "status": t_status,
                    "status_zh": EVENT_STATUS_ZH[t_status],
                    "reason": t_reason,
                    "reward": t_reward or None,
                    "has_red_dot": t_red,
                    "raw_text": t_raw,
                }
            )
            if t_status in (EVENT_STATUS_CLAIMABLE, EVENT_STATUS_IN_PROGRESS, EVENT_STATUS_COMPLETED_UNVERIFIED):
                reward_label = t_reward or t_name
                pending_rewards.append(f"{reward_label}({EVENT_STATUS_ZH[t_status]})")

    # 汇总各状态计数
    tier_counts = {s: 0 for s in EVENT_VALID_STATUSES}
    for t in parsed_tiers:
        tier_counts[t["status"]] += 1

    unconfirmed_reasons: list[str] = []
    if not detail_inspected or not parsed_tiers:
        unconfirmed_reasons.append("not_verified_tier_by_tier")
    if not all_pages_scanned:
        unconfirmed_reasons.append("event_pages_not_fully_scanned")

    # 严格活动整体状态推导（严禁未逐档确认全部 claimed 即判已完成！）
    if has_red_dot or tier_counts[EVENT_STATUS_CLAIMABLE] > 0:
        status = EVENT_STATUS_CLAIMABLE
        all_claimed = False
    elif tier_counts[EVENT_STATUS_IN_PROGRESS] > 0:
        status = EVENT_STATUS_IN_PROGRESS
        all_claimed = False
    elif not detail_inspected or not parsed_tiers or not all_pages_scanned:
        # 未进入逐档详情或未翻完全部分页：即使 summary 写着「已完成」也绝不判 claimed
        card_status, _ = classify_event_tier(summary_text, has_red_dot=has_red_dot)
        if card_status == EVENT_STATUS_CLAIMABLE:
            status = EVENT_STATUS_CLAIMABLE
        elif card_status == EVENT_STATUS_EXPIRED:
            status = EVENT_STATUS_EXPIRED
        elif card_status == EVENT_STATUS_IN_PROGRESS:
            status = EVENT_STATUS_IN_PROGRESS
        elif card_status in (EVENT_STATUS_CLAIMED, EVENT_STATUS_COMPLETED_UNVERIFIED):
            # 概览页单见「已领取/已完成」未逐档展开 -> 强制降级 completed_unverified
            status = EVENT_STATUS_COMPLETED_UNVERIFIED
        else:
            status = EVENT_STATUS_UNKNOWN
        all_claimed = False
    elif tier_counts[EVENT_STATUS_COMPLETED_UNVERIFIED] > 0:
        status = EVENT_STATUS_COMPLETED_UNVERIFIED
        all_claimed = False
        unconfirmed_reasons.append("has_completed_unverified_tiers")
    elif tier_counts[EVENT_STATUS_UNKNOWN] > 0:
        status = EVENT_STATUS_COMPLETED_UNVERIFIED if tier_counts[EVENT_STATUS_CLAIMED] > 0 else EVENT_STATUS_UNKNOWN
        all_claimed = False
        unconfirmed_reasons.append("has_unknown_tiers")
    elif tier_counts[EVENT_STATUS_CLAIMED] == len(parsed_tiers) and len(parsed_tiers) > 0:
        status = EVENT_STATUS_CLAIMED
        all_claimed = True
    elif tier_counts[EVENT_STATUS_EXPIRED] == len(parsed_tiers) and len(parsed_tiers) > 0:
        status = EVENT_STATUS_EXPIRED
        all_claimed = False
    else:
        status = EVENT_STATUS_UNKNOWN
        all_claimed = False

    is_expiring_soon = (remaining_days is not None) and (remaining_days <= float(urgent_days))
    alert_level = "none"
    alert_reason: str | None = None
    if status == EVENT_STATUS_CLAIMABLE:
        alert_level = "critical" if is_expiring_soon else "high"
        alert_reason = (
            f"存在 {max(1, tier_counts[EVENT_STATUS_CLAIMABLE])} 项可领取奖励且临近到期（剩余 {remaining_days} 天）"
            if is_expiring_soon
            else f"存在 {max(1, tier_counts[EVENT_STATUS_CLAIMABLE])} 项可领取/红点待领奖励"
        )
    elif status == EVENT_STATUS_IN_PROGRESS and is_expiring_soon:
        alert_level = "urgent"
        alert_reason = f"活动进行中且临近到期（剩余 {remaining_days} 天 <= {urgent_days} 天）"
    elif status == EVENT_STATUS_COMPLETED_UNVERIFIED:
        alert_level = "warn"
        alert_reason = "仅见完成字样或未逐档展开核验，严禁视作已全部领取"

    if not pending_rewards and status == EVENT_STATUS_CLAIMABLE:
        fallback_reward = str(raw_event.get("pending_reward_summary") or "").strip()
        if fallback_reward:
            pending_rewards.append(fallback_reward)

    return {
        "title": title,
        "tab": tab or None,
        "status": status,
        "status_zh": EVENT_STATUS_ZH[status],
        "all_claimed": all_claimed,
        "detail_inspected": detail_inspected,
        "all_pages_scanned": all_pages_scanned,
        "has_red_dot": has_red_dot,
        "remaining_days": remaining_days,
        "deadline_text": deadline_text,
        "is_expiring_soon": is_expiring_soon,
        "alert_level": alert_level,
        "alert_reason": alert_reason,
        "pending_rewards": pending_rewards,
        "tier_counts": tier_counts,
        "tiers": parsed_tiers,
        "unconfirmed_reasons": unconfirmed_reasons,
        "summary_text": summary_text,
    }


def _event_sort_key(ev: Mapping[str, Any]) -> tuple[int, float, str]:
    """紧急度置顶排序：临期可领 > 可领 > 临期进行中 > 未逐档核实 > 非临期进行中 > 已领取 > 已过期。"""
    st = ev.get("status", EVENT_STATUS_UNKNOWN)
    exp = bool(ev.get("is_expiring_soon", False))
    rem = ev.get("remaining_days")
    rem_sort = float(rem) if rem is not None else 9999.0
    if st == EVENT_STATUS_CLAIMABLE and exp:
        prio = 0
    elif st == EVENT_STATUS_CLAIMABLE:
        prio = 1
    elif st == EVENT_STATUS_IN_PROGRESS and exp:
        prio = 2
    elif st == EVENT_STATUS_COMPLETED_UNVERIFIED:
        prio = 3
    elif st == EVENT_STATUS_IN_PROGRESS:
        prio = 4
    elif st == EVENT_STATUS_UNKNOWN:
        prio = 5
    elif st == EVENT_STATUS_CLAIMED:
        prio = 6
    else:
        prio = 7
    return (prio, rem_sort, str(ev.get("title") or ""))


def evaluate_events(
    raw_events: Sequence[Mapping[str, Any]],
    *,
    urgent_days: float = DEFAULT_URGENT_DAYS,
    mode: str = "mock_offline",
    source: str = "",
) -> dict[str, Any]:
    """汇总全部活动中心核验结果、置顶告警与待领奖励摘要。"""
    parsed = [_parse_single_event(ev, urgent_days=urgent_days) for ev in raw_events]
    parsed.sort(key=_event_sort_key)

    status_counts = {s: 0 for s in EVENT_VALID_STATUSES}
    alerts: list[dict[str, Any]] = []
    pending_rewards_summary: list[dict[str, Any]] = []

    for ev in parsed:
        status_counts[ev["status"]] += 1
        if ev["alert_level"] != "none":
            alerts.append(
                {
                    "title": ev["title"],
                    "status": ev["status"],
                    "alert_level": ev["alert_level"],
                    "remaining_days": ev["remaining_days"],
                    "deadline_text": ev["deadline_text"],
                    "reason": ev["alert_reason"],
                    "pending_rewards": ev["pending_rewards"],
                }
            )
        if ev["pending_rewards"] or ev["status"] in (EVENT_STATUS_CLAIMABLE, EVENT_STATUS_IN_PROGRESS):
            pending_rewards_summary.append(
                {
                    "title": ev["title"],
                    "status": ev["status"],
                    "remaining_days": ev["remaining_days"],
                    "pending_rewards": ev["pending_rewards"],
                }
            )

    all_events_fully_claimed = bool(parsed) and all(ev["all_claimed"] for ev in parsed)
    unconfirmed_reasons: list[str] = []
    if not parsed:
        unconfirmed_reasons.append("no_events_scanned")
    if status_counts[EVENT_STATUS_COMPLETED_UNVERIFIED] > 0:
        unconfirmed_reasons.append(f"completed_unverified_events:{status_counts[EVENT_STATUS_COMPLETED_UNVERIFIED]}")
    if status_counts[EVENT_STATUS_UNKNOWN] > 0:
        unconfirmed_reasons.append(f"unknown_events:{status_counts[EVENT_STATUS_UNKNOWN]}")

    return {
        "schema_version": INSPECTOR_SCHEMA_VERSION,
        "mode": mode,
        "source": source,
        "urgent_days_threshold": float(urgent_days),
        "verified": bool(parsed) and status_counts[EVENT_STATUS_UNKNOWN] == 0 and status_counts[EVENT_STATUS_COMPLETED_UNVERIFIED] == 0,
        "all_events_fully_claimed": all_events_fully_claimed,
        "total_events": len(parsed),
        "status_counts": status_counts,
        "alert_count": len(alerts),
        "alerts": alerts,
        "pending_rewards_summary": pending_rewards_summary,
        "events": parsed,
        "unconfirmed_reasons": unconfirmed_reasons,
    }


def inspect_events(
    driver: Any = None,
    *,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    raw_events: Sequence[Mapping[str, Any]] | None = None,
    urgent_days: float = DEFAULT_URGENT_DAYS,
    max_pages: int = 3,
    guard: ReadOnlyGuard | None = None,
) -> dict[str, Any]:
    """活动中心逐页逐档只读核验入口。"""
    active_guard = guard or ReadOnlyGuard(dry_run=dry_run)

    if raw_events is not None:
        res = evaluate_events(raw_events, urgent_days=urgent_days, mode="direct_events")
        res["guard"] = active_guard.summary()
        return res

    if mock_frames_dir:
        mock_data, src_path = _load_mock_section(mock_frames_dir, "events")
        ev_list: list[Mapping[str, Any]] = []
        if isinstance(mock_data, dict):
            if isinstance(mock_data.get("events"), list):
                ev_list = [e for e in mock_data["events"] if isinstance(e, Mapping)]
        elif isinstance(mock_data, list):
            ev_list = [e for e in mock_data if isinstance(e, Mapping)]
        res = evaluate_events(ev_list, urgent_days=urgent_days, mode="mock_offline", source=src_path or mock_frames_dir)
        if not ev_list and "mock_events_frame_missing" not in res["unconfirmed_reasons"]:
            res["unconfirmed_reasons"].append("mock_events_frame_missing")
        res["guard"] = active_guard.summary()
        return res

    if dry_run:
        active_guard.safe_tap(
            None,
            "open_events",
            INSPECT_COORDS["lobby_event_banner_tap"],
            desc="只读打开活动中心页面",
        )
        for page_i in range(max(1, int(max_pages)) - 1):
            active_guard.safe_swipe(
                None,
                "scroll_event_list",
                INSPECT_COORDS["event_list_scroll_start"],
                INSPECT_COORDS["event_list_scroll_end"],
                desc=f"只读翻页浏览活动列表第 {page_i + 2} 页（严禁点击任何领取按钮）",
            )
        active_guard.safe_tap(
            None,
            "navigate_back",
            INSPECT_COORDS["back_top_left"],
            desc="活动中心核验完毕，只读返回大厅",
        )
        res = evaluate_events([], urgent_days=urgent_days, mode="dry_run")
        res["unconfirmed_reasons"].append("dry_run_mode_no_live_capture")
        res["planned_rois"] = {k: list(v) for k, v in EVENT_ROIS.items()}
        res["guard"] = active_guard.summary()
        return res

    if driver is None:
        res = evaluate_events([], urgent_days=urgent_days, mode="execute")
        res["unconfirmed_reasons"].append("driver_unavailable")
        res["guard"] = active_guard.summary()
        return res

    captured_events: list[dict[str, Any]] = []
    seen_event_keys: set[str] = set()
    opened = False
    list_x1, list_y1, list_x2, list_y2 = EVENT_ROIS["event_list_panel"]
    list_mid_x = (list_x1 + list_x2) // 2
    try:
        active_guard.safe_tap(
            driver,
            "open_events",
            INSPECT_COORDS["lobby_event_banner_tap"],
            wait_s=0.45,
            desc="只读打开活动中心",
        )
        opened = True
        for page_idx in range(max(1, int(max_pages))):
            if hasattr(driver, "snap"):
                driver.snap()
            list_entries = _ocr_entries_from_driver_box(driver, EVENT_ROIS["event_list_panel"])
            if list_entries:
                n_items = len(list_entries)
                step_y = max(36, (list_y2 - list_y1 - 40) // max(1, n_items))
                for item_idx, item in enumerate(list_entries):
                    item_title = str(item.get("text") or "").strip()
                    if not item_title:
                        continue
                    item_key = _nospace_lower(item_title)
                    if item_key in seen_event_keys:
                        continue
                    seen_event_keys.add(item_key)
                    tap_x = int(item.get("cx") or list_mid_x)
                    tap_y = int(item.get("cy") or min(list_y2 - 20, list_y1 + 30 + item_idx * step_y))
                    active_guard.safe_tap(
                        driver,
                        "select_event_tab",
                        (tap_x, tap_y),
                        wait_s=0.35,
                        desc=f"只读点选左侧活动项: {item_title}",
                    )
                    if hasattr(driver, "snap"):
                        driver.snap()
                    hdr_entries = _ocr_entries_from_driver_box(driver, EVENT_ROIS["event_detail_header"])
                    body_entries = _ocr_entries_from_driver_box(driver, EVENT_ROIS["event_detail_body"])
                    all_page_lines = [e["text"] for e in hdr_entries + body_entries]
                    active_guard.assert_popup_safe(
                        all_page_lines, context=f"events_page_{page_idx + 1}_item_{item_idx + 1}"
                    )
                    title = hdr_entries[0]["text"] if hdr_entries else item_title
                    captured_events.append(
                        {
                            "title": title,
                            "time_text": " ".join(e["text"] for e in hdr_entries),
                            "detail_inspected": bool(body_entries),
                            "tiers": [
                                {"name": f"条目{i + 1}", "raw_text": e["text"]} for i, e in enumerate(body_entries)
                            ],
                        }
                    )
            else:
                hdr_entries = _ocr_entries_from_driver_box(driver, EVENT_ROIS["event_detail_header"])
                body_entries = _ocr_entries_from_driver_box(driver, EVENT_ROIS["event_detail_body"])
                all_page_lines = [e["text"] for e in hdr_entries + body_entries]
                active_guard.assert_popup_safe(all_page_lines, context=f"events_page_{page_idx + 1}")
                if hdr_entries or body_entries:
                    title = hdr_entries[0]["text"] if hdr_entries else f"活动页_{page_idx + 1}"
                    captured_events.append(
                        {
                            "title": title,
                            "time_text": " ".join(e["text"] for e in hdr_entries),
                            "detail_inspected": bool(body_entries),
                            "tiers": [
                                {"name": f"条目{i + 1}", "raw_text": e["text"]} for i, e in enumerate(body_entries)
                            ],
                        }
                    )
            if page_idx + 1 < max(1, int(max_pages)):
                active_guard.safe_swipe(
                    driver,
                    "scroll_event_list",
                    INSPECT_COORDS["event_list_scroll_start"],
                    INSPECT_COORDS["event_list_scroll_end"],
                    wait_s=0.35,
                    desc=f"活动中心只读下滑至第 {page_idx + 2} 页",
                )
    finally:
        if opened and not is_lobby_screen(driver):
            active_guard.safe_tap(
                driver,
                "navigate_back",
                INSPECT_COORDS["back_top_left"],
                wait_s=0.25,
                desc="活动中心只读退出返回大厅",
            )

    res = evaluate_events(captured_events, urgent_days=urgent_days, mode="execute")
    res["guard"] = active_guard.summary()
    return res


# ---------------------------------------------------------------------------
# 8. 模块 4：大厅核心资产与背包容量采数（失败必返 null 绝非 0）
# ---------------------------------------------------------------------------

_INT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9.])([0-9]{1,3}(?:[,\s][0-9]{3})+|[0-9]+)(?![A-Za-z0-9.])")
_UNIT_NUM_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*([万萬wWkKmM])")
_SLASH_PAIR_RE = re.compile(r"([0-9][0-9,\s]{0,9})\s*/\s*([0-9][0-9,\s]{0,9})")


def parse_resource_int(raw_text: Any, *, confidence: float = 0.90) -> dict[str, Any]:
    """解析单个整数型资产（金币/天空石/叶子/书签/神秘）：失败严格 value=None、verified=False。"""
    txt = str(raw_text or "").strip()
    if not txt:
        return {
            "value": None,
            "raw_text": "",
            "confidence": 0.0,
            "verified": False,
            "reason": "ocr_empty",
        }
    # 排除明显的占位符/乱码/负号
    if re.search(r"[?？]|^[-—_]+$", txt):
        return {
            "value": None,
            "raw_text": txt,
            "confidence": 0.0,
            "verified": False,
            "reason": "placeholder_or_garbled",
        }

    # 支持缩写单位（如 1.2万 / 3.5M）
    m_unit = _UNIT_NUM_RE.search(txt)
    if m_unit:
        num = float(m_unit.group(1))
        unit = m_unit.group(2).lower()
        factor = 10000 if unit in ("万", "萬", "w") else (1000 if unit == "k" else 1_000_000)
        return {
            "value": int(round(num * factor)),
            "raw_text": txt,
            "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
            "verified": True,
            "reason": None,
        }

    # 常规整数/千分位格式（如 "619,695,945" / "0"）
    cleaned = re.sub(r"(?:金币|天空石|生命之叶|誓约书签|神秘奖牌|gold|skystone|[:：+])", " ", txt, flags=re.IGNORECASE).strip()
    # 若残留非数字字母噪声（如 "abc12" / "O0l"），Fail-Closed 拒收
    if re.search(r"[A-Za-z\u4e00-\u9fff]", cleaned):
        return {
            "value": None,
            "raw_text": txt,
            "confidence": 0.0,
            "verified": False,
            "reason": "unexpected_non_numeric_chars",
        }
    m_int = _INT_TOKEN_RE.search(cleaned)
    if not m_int:
        return {
            "value": None,
            "raw_text": txt,
            "confidence": 0.0,
            "verified": False,
            "reason": "parse_failed",
        }
    val = int(re.sub(r"[,\s]", "", m_int.group(1)))
    return {
        "value": val,
        "raw_text": txt,
        "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
        "verified": True,
        "reason": None,
    }


def parse_capacity_pair(raw_text: Any, *, confidence: float = 0.90, allow_single_int: bool = False) -> dict[str, Any]:
    """解析 `used/max` 格式（装备背包、装备保管箱或行动力 curr/max），失败严格 value=None 而非 0。"""
    txt = str(raw_text or "").strip()
    if not txt:
        return {
            "value": None,
            "used": None,
            "max": None,
            "max_value": None,
            "free": None,
            "usage_ratio": None,
            "raw_text": "",
            "confidence": 0.0,
            "verified": False,
            "reason": "ocr_empty",
        }

    m_pair = _SLASH_PAIR_RE.search(txt)
    if m_pair:
        used = int(re.sub(r"[,\s]", "", m_pair.group(1)))
        cap_max = int(re.sub(r"[,\s]", "", m_pair.group(2)))
        if cap_max <= 0:
            return {
                "value": None,
                "used": None,
                "max": None,
                "max_value": None,
                "free": None,
                "usage_ratio": None,
                "raw_text": txt,
                "confidence": 0.0,
                "verified": False,
                "reason": "invalid_zero_max_capacity",
            }
        # 行动力可大幅超出上限（如 1500/154），背包/保管箱仅允许小幅超限（如邮件/奖励溢出），极端异常拒收
        if (not allow_single_int) and used > cap_max * 2:
            return {
                "value": None,
                "used": None,
                "max": None,
                "max_value": None,
                "free": None,
                "usage_ratio": None,
                "raw_text": txt,
                "confidence": 0.0,
                "verified": False,
                "reason": f"implausible_capacity_ratio:{used}/{cap_max}",
            }
        return {
            "value": used,
            "used": used,
            "max": cap_max,
            "max_value": cap_max,
            "free": max(0, cap_max - used),
            "usage_ratio": round(used / cap_max, 4),
            "raw_text": txt,
            "confidence": round(max(0.0, min(1.0, float(confidence))), 4),
            "verified": True,
            "reason": None,
        }

    if allow_single_int:
        single = parse_resource_int(txt, confidence=confidence)
        return {
            "value": single["value"],
            "used": single["value"],
            "max": None,
            "max_value": None,
            "free": None,
            "usage_ratio": None,
            "raw_text": single["raw_text"],
            "confidence": single["confidence"],
            "verified": single["verified"],
            "reason": single["reason"],
        }

    return {
        "value": None,
        "used": None,
        "max": None,
        "max_value": None,
        "free": None,
        "usage_ratio": None,
        "raw_text": txt,
        "confidence": 0.0,
        "verified": False,
        "reason": "missing_capacity_slash",
    }


def _extract_raw_and_conf(item: Any) -> tuple[str, float]:
    if item is None:
        return "", 0.0
    if isinstance(item, Mapping):
        txt = str(item.get("raw_text") if item.get("raw_text") is not None else item.get("text", "")).strip()
        try:
            conf = float(item.get("confidence", 0.90))
        except (TypeError, ValueError):
            conf = 0.0
        return txt, conf
    if isinstance(item, (tuple, list)) and item:
        txt = str(item[0] or "").strip()
        if len(item) >= 2 and item[1] is not None:
            try:
                conf = float(item[1])
            except (TypeError, ValueError):
                conf = 0.0
        elif len(item) >= 2:
            conf = 0.0
        else:
            conf = 0.90
        return txt, conf
    return str(item).strip(), 0.90


def parse_resources_snapshot(
    raw_map: Mapping[str, Any],
    *,
    mode: str = "mock_offline",
    source: str = "",
) -> dict[str, Any]:
    """解析全部 8 项核心资产与背包/保管箱容量，任何识别失败严格 value=None 而非 0。"""
    metrics: dict[str, dict[str, Any]] = {}
    verified_count = 0
    unconfirmed_keys: list[str] = []

    for key, spec in RESOURCE_ROIS.items():
        raw_entry = raw_map.get(key)
        explicit_unconfirmed = (
            isinstance(raw_entry, Mapping) and str(raw_entry.get("status") or "").upper() == "UNCONFIRMED"
        )
        if explicit_unconfirmed:
            reason_str = str(raw_entry.get("reason") or "UNCONFIRMED:not_on_target_page")
            kind = spec["kind"]
            if kind == "int":
                entry = {
                    "key": key,
                    "label_zh": spec["label_zh"],
                    "value": None,
                    "raw_text": "",
                    "confidence": 0.0,
                    "verified": False,
                    "status": "UNCONFIRMED",
                    "reason": reason_str,
                }
            elif kind == "energy":
                entry = {
                    "key": key,
                    "label_zh": spec["label_zh"],
                    "value": None,
                    "max_value": None,
                    "raw_text": "",
                    "confidence": 0.0,
                    "verified": False,
                    "status": "UNCONFIRMED",
                    "reason": reason_str,
                }
            else:
                entry = {
                    "key": key,
                    "label_zh": spec["label_zh"],
                    "value": None,
                    "used": None,
                    "max": None,
                    "free": None,
                    "usage_ratio": None,
                    "raw_text": "",
                    "confidence": 0.0,
                    "verified": False,
                    "status": "UNCONFIRMED",
                    "reason": reason_str,
                }
            metrics[key] = entry
            unconfirmed_keys.append(key)
            continue

        raw_txt, conf = _extract_raw_and_conf(raw_entry)
        kind = spec["kind"]
        if kind == "int":
            parsed = parse_resource_int(raw_txt, confidence=conf)
            entry = {
                "key": key,
                "label_zh": spec["label_zh"],
                "value": parsed["value"],
                "raw_text": parsed["raw_text"],
                "confidence": parsed["confidence"],
                "verified": parsed["verified"],
                "status": "CONFIRMED" if parsed["verified"] else "UNCONFIRMED",
                "reason": parsed["reason"],
            }
        elif kind == "energy":
            parsed = parse_capacity_pair(raw_txt, confidence=conf, allow_single_int=True)
            entry = {
                "key": key,
                "label_zh": spec["label_zh"],
                "value": parsed["value"],
                "max_value": parsed["max_value"],
                "raw_text": parsed["raw_text"],
                "confidence": parsed["confidence"],
                "verified": parsed["verified"],
                "status": "CONFIRMED" if parsed["verified"] else "UNCONFIRMED",
                "reason": parsed["reason"],
            }
        else:
            parsed = parse_capacity_pair(raw_txt, confidence=conf, allow_single_int=False)
            entry = {
                "key": key,
                "label_zh": spec["label_zh"],
                "value": parsed["value"],
                "used": parsed["used"],
                "max": parsed["max"],
                "free": parsed["free"],
                "usage_ratio": parsed["usage_ratio"],
                "raw_text": parsed["raw_text"],
                "confidence": parsed["confidence"],
                "verified": parsed["verified"],
                "status": "CONFIRMED" if parsed["verified"] else "UNCONFIRMED",
                "reason": parsed["reason"],
            }
        metrics[key] = entry
        if entry["verified"]:
            verified_count += 1
        else:
            unconfirmed_keys.append(key)

    return {
        "schema_version": INSPECTOR_SCHEMA_VERSION,
        "mode": mode,
        "source": source,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "total_metrics": len(RESOURCE_ROIS),
        "verified_count": verified_count,
        "unverified_count": len(unconfirmed_keys),
        "all_verified": (len(unconfirmed_keys) == 0),
        "unconfirmed_keys": unconfirmed_keys,
        "metrics": metrics,
    }


def inspect_resources(
    driver: Any = None,
    *,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    raw_ocr_map: Mapping[str, Any] | None = None,
    page_context: str = "auto",
    include_bag_vault: bool = True,
    guard: ReadOnlyGuard | None = None,
) -> dict[str, Any]:
    """采录大厅/战斗页核心资产与装备背包/保管箱容量。

    实屏防错读铁律：
    - 大厅（命中「秘密商店」+「史诗通行券」或 page_context='lobby'）顶栏仅展示行动力 (681,14,793,50) 与天空石 (825,18,905,50)，
      绝不在大厅读取金币（防止错读其他位置或截断数字），未进入战斗/英雄页的金币严格 Fail-Closed 标 UNCONFIRMED；
    - 战斗/英雄页（page_context='battle_or_hero'）读取金币 (660,18,795,50) 与可见顶栏资源。
    """
    active_guard = guard or ReadOnlyGuard(dry_run=dry_run)

    if raw_ocr_map is not None:
        res = parse_resources_snapshot(raw_ocr_map, mode="direct_ocr")
        res["guard"] = active_guard.summary()
        return res

    if mock_frames_dir:
        mock_data, src_path = _load_mock_section(mock_frames_dir, "resources")
        data_map: dict[str, Any] = {}
        if isinstance(mock_data, Mapping):
            if isinstance(mock_data.get("roi_ocr"), Mapping):
                data_map = dict(mock_data["roi_ocr"])
            elif isinstance(mock_data.get("metrics"), Mapping):
                data_map = dict(mock_data["metrics"])
            else:
                data_map = dict(mock_data)
        res = parse_resources_snapshot(data_map, mode="mock_offline", source=src_path or mock_frames_dir)
        res["guard"] = active_guard.summary()
        return res

    if dry_run:
        if include_bag_vault:
            active_guard.safe_tap(
                None,
                "open_bag_capacity",
                INSPECT_COORDS["lobby_bag_icon_tap"],
                desc="只读打开装备背包查看 used/max 容量",
            )
            active_guard.safe_tap(
                None,
                "open_vault_capacity",
                INSPECT_COORDS["bag_vault_tab_tap"],
                desc="只读切换至装备保管箱查看 used/max 容量",
            )
            active_guard.safe_tap(
                None,
                "navigate_back",
                INSPECT_COORDS["back_top_left"],
                desc="容量采数完毕，只读返回大厅（命中大厅锚点即停，严禁在大厅点(39,30)）",
            )
        res = parse_resources_snapshot({}, mode="dry_run")
        res["planned_rois"] = {k: list(v["roi"]) for k, v in RESOURCE_ROIS.items()}
        res["guard"] = active_guard.summary()
        return res

    if driver is None:
        res = parse_resources_snapshot({}, mode="execute")
        res["guard"] = active_guard.summary()
        return res

    collected: dict[str, Any] = {}
    if hasattr(driver, "snap"):
        driver.snap()

    ctx_norm = str(page_context or "auto").strip().lower()
    if ctx_norm == "auto":
        effective_page = "lobby" if is_lobby_screen(driver) else "all"
    elif ctx_norm in ("battle", "hero", "battle_or_hero"):
        effective_page = "battle_or_hero"
    elif ctx_norm == "lobby":
        effective_page = "lobby"
    else:
        effective_page = "all"

    if effective_page == "lobby":
        allowed_top_keys = ("energy", "skystone")
    elif effective_page == "battle_or_hero":
        allowed_top_keys = ("gold", "energy", "skystone")
    else:
        allowed_top_keys = ("gold", "skystone", "leif", "energy", "covenant_bookmarks", "mystic_medals")

    for key in ("gold", "skystone", "leif", "energy", "covenant_bookmarks", "mystic_medals"):
        spec = RESOURCE_ROIS[key]
        if key not in allowed_top_keys:
            collected[key] = {
                "status": "UNCONFIRMED",
                "reason": f"UNCONFIRMED:requires_{spec.get('page', 'target')}_page(current={effective_page})",
            }
            continue
        txt = driver.ocr_line(spec["roi"]) if hasattr(driver, "ocr_line") else ""
        if not str(txt or "").strip() and hasattr(driver, "ocr_line"):
            txt = driver.ocr_line(spec["fallback_roi"])
        collected[key] = str(txt or "").strip()

    bag_opened = False
    if include_bag_vault:
        try:
            active_guard.safe_tap(
                driver,
                "open_bag_capacity",
                INSPECT_COORDS["lobby_bag_icon_tap"],
                wait_s=0.35,
                desc="只读打开装备背包采数",
            )
            bag_opened = True
            if hasattr(driver, "snap"):
                driver.snap()
            bag_spec = RESOURCE_ROIS["equipment_bag"]
            bag_txt = driver.ocr_line(bag_spec["roi"]) if hasattr(driver, "ocr_line") else ""
            if not str(bag_txt or "").strip() and hasattr(driver, "ocr_line"):
                bag_txt = driver.ocr_line(bag_spec["fallback_roi"])
            collected["equipment_bag"] = str(bag_txt or "").strip()

            active_guard.safe_tap(
                driver,
                "open_vault_capacity",
                INSPECT_COORDS["bag_vault_tab_tap"],
                wait_s=0.35,
                desc="只读切换装备保管箱采数",
            )
            if hasattr(driver, "snap"):
                driver.snap()
            vault_spec = RESOURCE_ROIS["equipment_vault"]
            vault_txt = driver.ocr_line(vault_spec["roi"]) if hasattr(driver, "ocr_line") else ""
            if not str(vault_txt or "").strip() and hasattr(driver, "ocr_line"):
                vault_txt = driver.ocr_line(vault_spec["fallback_roi"])
            collected["equipment_vault"] = str(vault_txt or "").strip()
        finally:
            if bag_opened and not is_lobby_screen(driver):
                active_guard.safe_tap(
                    driver,
                    "navigate_back",
                    INSPECT_COORDS["back_top_left"],
                    wait_s=0.25,
                    desc="背包/保管箱采数完毕，只读返回大厅",
                )
    else:
        for cap_key in ("equipment_bag", "equipment_vault"):
            collected[cap_key] = {
                "status": "UNCONFIRMED",
                "reason": f"UNCONFIRMED:bag_vault_not_opened(current={effective_page})",
            }

    res = parse_resources_snapshot(collected, mode="execute")
    res["page_context"] = effective_page
    res["guard"] = active_guard.summary()
    return res


# ---------------------------------------------------------------------------
# 9. Markdown 资产与巡检简报格式化（兼容每日 07:00 清点流程）
# ---------------------------------------------------------------------------


def _fmt_int(val: int | None) -> str:
    return f"{val:,}" if val is not None else "待确认（未验证）"


def _fmt_conf(val: Any) -> str:
    if val is None:
        return "未验证(null)"
    try:
        return f"{float(val):.2f}"
    except (TypeError, ValueError):
        return "未验证(null)"


def format_resources_markdown(resources_result: Mapping[str, Any]) -> str:
    """输出核心资产与背包容量 Markdown 简报片段（绝不把 null 伪装成 0）。"""
    metrics = resources_result.get("metrics") or {}
    lines = [
        "### 核心资产与背包容量实屏清点",
        "",
        "| 项目 | 数值 / 占用 | 核验状态 | 原始 OCR |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for key, spec in RESOURCE_ROIS.items():
        m = metrics.get(key) or {}
        label = spec["label_zh"]
        verified = bool(m.get("verified"))
        raw_txt = str(m.get("raw_text") or "—")
        if not verified:
            val_str = "待确认（OCR未验证）"
            st_str = f"未验证（{m.get('reason') or 'unknown'}）"
        elif spec["kind"] == "capacity":
            used, cap_max = m.get("used"), m.get("max")
            ratio = m.get("usage_ratio")
            pct = f" ({ratio * 100:.1f}%)" if ratio is not None else ""
            val_str = f"{used}/{cap_max}{pct}"
            st_str = f"已核验 ({_fmt_conf(m.get('confidence'))})"
        elif spec["kind"] == "energy":
            val = m.get("value")
            mx = m.get("max_value")
            val_str = f"{val:,}/{mx:,}" if (val is not None and mx is not None) else _fmt_int(val)
            st_str = f"已核验 ({_fmt_conf(m.get('confidence'))})"
        else:
            val_str = _fmt_int(m.get("value"))
            st_str = f"已核验 ({_fmt_conf(m.get('confidence'))})"
        lines.append(f"| {label} | {val_str} | {st_str} | `{raw_txt}` |")
    return "\n".join(lines)


def format_inspection_markdown(report: Mapping[str, Any]) -> str:
    """输出完整只读实屏巡检 Markdown 简报。"""
    lines: list[str] = [
        f"## 《第七史诗》纯只读实屏巡检简报（mode={report.get('mode', 'unknown')}）",
        "",
    ]

    buffs = report.get("buffs")
    if isinstance(buffs, Mapping):
        free_str = "已激活" if buffs.get("free_unequip_active") else ("未激活" if buffs.get("verified") else "未验证（Fail-Closed 阻断换装）")
        rem_str = buffs.get("remaining_text") or "待确认"
        raw_conf = buffs.get("confidence")
        conf_str = f"{float(raw_conf):.2f}" if raw_conf is not None else "未验证(null)"
        lines.extend(
            [
                "### 大厅 Buff 与免费换装门禁",
                "",
                f"- **免费解除装备**：{free_str}（剩余：{rem_str}，置信度：{conf_str}）",
            ]
        )
        act_list = buffs.get("active_buffs") or []
        if act_list:
            names = "、".join(f"{b.get('name_zh')}({b.get('remaining_text') or '未知'})" for b in act_list)
            lines.append(f"- **其他活跃 Buff**：{names}")
        lines.append("")

    blessing = report.get("blessing_slots")
    if isinstance(blessing, Mapping):
        lines.extend(
            [
                "### 星座的祝福（6 座 30 槽）",
                "",
                f"- 采录星座：{blessing.get('scanned_constellations', 0)}/{blessing.get('constellation_count', 6)} 座，"
                f"已填槽：{blessing.get('filled_slots', 0)}/{blessing.get('expected_slots', 30)}，"
                f"已核验槽：{blessing.get('verified_slots', 0)}，未核验槽：{blessing.get('unverified_slots', 0)}",
                "",
            ]
        )

    events = report.get("events")
    if isinstance(events, Mapping):
        lines.append("### 活动中心逐档核验")
        lines.append("")
        alerts = events.get("alerts") or []
        if alerts:
            lines.append("**置顶告警（可领 / 临期 / 未逐档核实）**：")
            for al in alerts:
                lines.append(
                    f"- `[{al.get('alert_level', 'warn').upper()}]` **{al.get('title')}**："
                    f"{al.get('reason')}（待领：{', '.join(al.get('pending_rewards') or ['见详情'])}）"
                )
        else:
            lines.append(f"- 已核验活动数：{events.get('total_events', 0)}，当前无置顶告警。")
        lines.append("")

    resources = report.get("resources")
    if isinstance(resources, Mapping):
        lines.append(format_resources_markdown(resources))
        lines.append("")

    return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------------------
# 10. 总控编排器与统一 CLI 契约
# ---------------------------------------------------------------------------


def run_inspection(
    *,
    driver: Any = None,
    do_buffs: bool = False,
    do_blessing: bool = False,
    do_events: bool = False,
    do_resources: bool = False,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    skip_universal: bool = False,
    urgent_days: float = DEFAULT_URGENT_DAYS,
    out_blessing_json: str = "",
    icon_matcher: BlessingIconMatcher | None = None,
) -> dict[str, Any]:
    """统一执行选定的只读实屏巡检子模块并汇总报告。"""
    if not any((do_buffs, do_blessing, do_events, do_resources)):
        do_buffs = do_blessing = do_events = do_resources = True

    mode = "mock_offline" if mock_frames_dir else ("dry_run" if dry_run else "execute")
    guard = ReadOnlyGuard(dry_run=(True if mock_frames_dir else dry_run))

    report: dict[str, Any] = {
        "schema_version": INSPECTOR_SCHEMA_VERSION,
        "mode": mode,
        "readonly_enforced": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    if do_buffs:
        report["buffs"] = inspect_buffs(
            driver=driver,
            dry_run=dry_run,
            mock_frames_dir=mock_frames_dir,
            guard=guard,
        )
    if do_blessing:
        report["blessing_slots"] = inspect_blessing_slots(
            driver=driver,
            dry_run=dry_run,
            mock_frames_dir=mock_frames_dir,
            skip_universal=skip_universal,
            out_blessing_json=out_blessing_json,
            guard=guard,
            icon_matcher=icon_matcher,
        )
    if do_events:
        report["events"] = inspect_events(
            driver=driver,
            dry_run=dry_run,
            mock_frames_dir=mock_frames_dir,
            urgent_days=urgent_days,
            guard=guard,
        )
    if do_resources:
        report["resources"] = inspect_resources(
            driver=driver,
            dry_run=dry_run,
            mock_frames_dir=mock_frames_dir,
            guard=guard,
        )

    report["guard"] = guard.summary()
    report["ok"] = True
    return report


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册标准 `inspect` 子命令。"""
    p = subparsers.add_parser(
        "inspect",
        help="纯只读零消耗实屏巡检（免费换装 Buff / 星座的祝福 6×5 槽 / 活动中心逐档核验 / 大厅资产与背包容量）",
    )
    p.add_argument("--buffs", action="store_true", help="巡检大厅 Buff 与免费解除装备状态")
    p.add_argument("--blessing-slots", action="store_true", help="采录当季星座的祝福 6 座 30 槽并输出标准结构")
    p.add_argument("--events", action="store_true", help="逐页逐档核验活动中心领取状态与临期告警")
    p.add_argument("--resources", action="store_true", help="采录大厅核心资产与装备背包/保管箱容量")
    p.add_argument("--all", action="store_true", help="执行全部 4 项只读巡检（未指定单项时默认启用）")
    p.add_argument("--skip-universal", action="store_true", help="星座的祝福跳过第 6 座通用星座（25 槽模式）")
    p.add_argument("--urgent-days", type=float, default=DEFAULT_URGENT_DAYS, help="活动临期置顶告警天数阈值（默认 3 天）")
    p.add_argument("--out-json", default="", help="输出巡检快照 JSON 路径")
    p.add_argument("--out-blessing-json", default="", help="可选单独导出标准 blessing_slots.json（兼容 Check #12）")
    p.add_argument("--out-md", default="", help="输出 Markdown 巡检/资产简报路径")
    p.add_argument("--mock-frames-dir", default="", help="离线 mock 帧目录（无需真机即可走通解析管线）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true", help="仅规划只读扫描步骤，严格 0 实机点击（默认）")
    p.add_argument("--execute", action="store_true", help="显式启用实时只读采数（仍严格受只读白名单与禁词熔断保护）")
    p.add_argument("--json-out", action="store_true", help="标准输出打印完整 JSON")
    return p


def _write_text_file(path: str, content: str) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def run_cli(args: Any) -> int:
    """`inspect` 子命令标准执行入口。"""
    do_all = bool(getattr(args, "all", False))
    do_buffs = do_all or bool(getattr(args, "buffs", False))
    do_blessing = do_all or bool(getattr(args, "blessing_slots", False))
    do_events = do_all or bool(getattr(args, "events", False))
    do_resources = do_all or bool(getattr(args, "resources", False))

    mock_frames_dir = str(getattr(args, "mock_frames_dir", "") or "").strip()
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False)) and not bool(mock_frames_dir)
    out_json = str(getattr(args, "out_json", "") or "").strip()
    out_blessing_json = str(getattr(args, "out_blessing_json", "") or "").strip()
    out_md = str(getattr(args, "out_md", "") or "").strip()

    driver: fd.E7FastDriver | None = None
    if is_execute:
        inst_raw = str(getattr(args, "nemu_instance_id", "") or "").strip()
        driver = fd.E7FastDriver(
            adb=str(getattr(args, "adb", "") or "").strip(),
            serial=str(getattr(args, "serial", "") or "").strip(),
            nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
            nemu_instance_id=int(inst_raw) if inst_raw else None,
            out_dir=str(getattr(args, "out_dir", "") or "").strip(),
        )

    try:
        report = run_inspection(
            driver=driver,
            do_buffs=do_buffs,
            do_blessing=do_blessing,
            do_events=do_events,
            do_resources=do_resources,
            dry_run=not is_execute,
            mock_frames_dir=mock_frames_dir,
            skip_universal=bool(getattr(args, "skip_universal", False)),
            urgent_days=float(getattr(args, "urgent_days", DEFAULT_URGENT_DAYS)),
            out_blessing_json=out_blessing_json,
        )
        if out_json:
            _write_text_file(out_json, json.dumps(report, ensure_ascii=False, indent=2))
        md_text = format_inspection_markdown(report)
        if out_md:
            _write_text_file(out_md, md_text)

        if getattr(args, "json_out", False):
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(md_text, end="")
        return 0 if report.get("ok") else 1
    except (ScreenInspectorError, FileNotFoundError, ValueError) as exc:
        err_payload = {
            "schema_version": INSPECTOR_SCHEMA_VERSION,
            "ok": False,
            "error": str(exc),
            "code": getattr(exc, "code", "INSPECTOR_ERROR"),
        }
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[inspect] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


run_inspect_cli = run_cli


def main(argv: Sequence[str] | None = None) -> int:
    """独立命令行入口（同时兼容 `screen_inspector.py inspect --buffs` 与 `screen_inspector.py --buffs`）。"""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="《第七史诗》纯只读零消耗实屏巡检器 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)

    if not raw_argv:
        raw_argv = ["inspect", "--dry-run"]
    elif raw_argv[0] not in ("inspect", "-h", "--help"):
        raw_argv = ["inspect", *raw_argv]

    args = parser.parse_args(raw_argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
