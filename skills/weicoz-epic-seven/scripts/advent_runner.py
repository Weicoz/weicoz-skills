#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中降临本通用编队/导航/战斗结算与托管监控自动化模块（v1.9.0）。

两层解耦架构（完全复用 scripts/e7_fast_driver.py：nemu_ipc + 持久 ADB + FastOcrEngine，零硬编码）：
- Layer A（通用可复用原语）：
  1. 大厅入场清弹窗（标题页轻触 + 常见签到/活动弹窗关闭 + 零买体力守卫）
  2. 战斗 -> 赛季 -> 降临导航与难度切换（hard / hell / epic_hell）
  3. 宠物配置（88,639 -> 同行 482,616）与托管战斗入口（224,679）
  4. 3队×4选3菱形槽位坐标与战力 OCR 增量守卫
  5. 属性+职业双筛选 0 翻页选人（每次先点「全部」复位防二次反选）
  6. 黄色 + 防重选守卫与英雄详情页「传送英雄」自动 keyevent 4 自愈
  7. 跨队占位检测（CP 增量 0 或冲突提示）与「需先覆盖原队槽位释放」自动排程/指引、同队换位
  8. 备战页 / 战斗中 `?`（1004,40）攻掠首领读取
  9. 战斗监控状态机（CLEAR / FAILED / 跳过 / 阶段追踪 / 心跳血量 / 严禁自动买体力硬守卫）
  10. 零损耗安全撤退（暂停 1240,40 -> 放弃战斗 -> 结束）与结算页离开（126,660）/ 下一个难度（1180,593）
- Layer B（指定降临场景声明式编队与执行）：
  通过 JSON 策略文件或 CLI 参数声明目标难度与 3队×3人（4选3）阵容配置；
  默认 --dry-run 严格 0 点击只输出执行计划，显式 --execute 才执行实机点击；
  硬性禁止自动消耗生命之叶（叶子）或天空石购买/恢复行动力。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Callable, Protocol, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_fast_driver as fd

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


ADVENT_SCHEMA_VERSION: str = "1.9.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
ALLOW_AUTO_STAMINA_REFILL: bool = False

ADVENT_TEAM_IDS: tuple[int, ...] = (1, 2, 3)
ADVENT_SLOT_POSITIONS: tuple[str, ...] = ("front", "top", "bot", "back")
ADVENT_MAX_HEROES_PER_TEAM: int = 3
ADVENT_VALID_DIFFS: tuple[str, ...] = ("hard", "hell", "epic_hell")
ADVENT_DIFF_ZH: dict[str, str] = {
    "hard": "困难",
    "hell": "地狱",
    "epic_hell": "超地狱",
}

# 1280x720 国际服简中降临本 2026-12-09 实屏标定坐标表
ADVENT_NAV_COORDS: dict[str, tuple[int, int]] = {
    "title_tap": (640, 360),
    "lobby_battle": (1210, 324),
    "battle_tab_general": (126, 120),
    "battle_tab_season": (308, 120),
    "battle_tab_activity": (504, 120),
    "season_scroll_start": (1100, 400),
    "season_scroll_end": (150, 400),
    "season_advent_card": (1040, 420),
    "back_top_left": (48, 34),
}

ADVENT_DIFF_COORDS: dict[str, tuple[int, int]] = {
    "hard": (980, 260),
    "hell": (980, 395),
    "epic_hell": (980, 528),
}

ADVENT_PREP_COORDS: dict[str, tuple[int, int]] = {
    "pet_config": (88, 639),
    "pet_accompany": (482, 616),
    "delegated_battle": (224, 679),
    "team_manage": (442, 658),
    "boss_guide": (616, 658),
    "battle_start": (918, 659),
    "popup_close_bottom": (640, 694),
    "guide_scroll_start": (640, 560),
    "guide_scroll_end": (640, 180),
}

ADVENT_BATTLE_COORDS: dict[str, tuple[int, int]] = {
    "battle_help_icon": (1004, 40),
    "pause_btn": (1240, 40),
    "give_up_btn": (639, 274),
    "confirm_end_btn": (748, 460),
}

# 降临首领攻略弹窗 P1 / P2 / P3 页签标定坐标（优先 OCR 定位页签文字，未命中时回退）
ADVENT_GUIDE_PHASE_TABS: dict[str, tuple[int, int]] = {
    "P1": (295, 165),
    "P2": (455, 165),
    "P3": (615, 165),
}
ADVENT_GUIDE_PHASE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "P1": ("1阶段", "第1阶段", "第一阶段", "Phase1", "P1"),
    "P2": ("2阶段", "第2阶段", "第二阶段", "Phase2", "P2"),
    "P3": ("3阶段", "第3阶段", "第三阶段", "Phase3", "P3"),
}
GUIDE_UI_NOISE_LINES: tuple[str, ...] = (
    "点击关闭",
    "关闭",
    "攻掠首领",
    "首领攻略",
    "1阶段",
    "2阶段",
    "3阶段",
    "第1阶段",
    "第2阶段",
    "第3阶段",
    "P1",
    "P2",
    "P3",
)

BOSS_MECHANIC_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "counter_offturn_punish",
        "反击/非回合攻击惩罚或增伤",
        ("反击", "非自己回合", "追加攻击", "夹攻", "额外攻击", "非回合"),
    ),
    (
        "buff_dispel",
        "驱散/解除强化需求",
        ("驱散", "解除强化", "强化效果", "免疫", "护盾", "无敌", "无法强化"),
    ),
    (
        "burn_debuff_detonate",
        "烧伤/弱化引爆与净化需求",
        ("烧伤", "引爆", "激爆", "弱化效果", "解除弱化", "中毒", "出血", "炸弹"),
    ),
    (
        "crit_vulnerability",
        "暴击/非暴击与叠加易伤机制",
        ("暴击", "易伤", "叠加", "伤害增加", "所受伤害", "暴击抵抗"),
    ),
    (
        "element_class_rule",
        "属性/职业限制或克制机制",
        ("火焰", "寒气", "自然", "光明", "黑暗", "属性", "精灵师", "骑士", "战士", "射手", "魔导士", "盗贼"),
    ),
    (
        "cr_speed_control",
        "速攻值/速度与回合拉条机制",
        ("速攻值", "速度", "追加回合", "行动条", "减速"),
    ),
    (
        "phase_enrage_summon",
        "阶段转换/狂暴/召唤机制",
        ("狂暴", "阶段转换", "召唤", "分身", "生命值", "血量低于"),
    ),
)

WIPE_REASON_CATEGORIES: tuple[str, ...] = (
    "dispel_gap",
    "dps_shortfall",
    "survivability",
    "timeout",
    "unknown",
)
GEAR_SWAP_FORBIDDEN_CONFIG_KEYS: tuple[str, ...] = (
    "allow_gear_swap",
    "regear",
    "swap_gear",
    "equip_change",
    "auto_regear",
)
DISPEL_GAP_LOG_KEYWORDS: tuple[str, ...] = (
    "未驱散",
    "驱散失败",
    "强化效果",
    "护盾",
    "免疫",
    "反击",
    "无敌",
    "防爆",
)
DPS_SHORTFALL_LOG_KEYWORDS: tuple[str, ...] = (
    "狂暴",
    "伤害不足",
    "输出不足",
    "回合上限",
    "破盾失败",
)
SURVIVABILITY_LOG_KEYWORDS: tuple[str, ...] = (
    "烧伤",
    "引爆",
    "激爆",
    "暴毙",
    "秒杀",
    "阵亡",
    "全灭",
    "眩晕",
)

ADVENT_SETTLE_COORDS: dict[str, tuple[int, int]] = {
    "leave_btn": (126, 660),
    "next_diff_btn": (1180, 593),
    "confirm_btn": (1153, 660),
    "clear_tap": (645, 446),
    "safe_continue_tap": (1140, 665),
}

# 3队×4选3 菱形槽位实屏标定坐标（3 组横向等距 dx≈327px，每组内菱形对称 front/top/bot/back）
ADVENT_SLOTS: dict[tuple[int, str], tuple[int, int]] = {
    (1, "front"): (248, 340),
    (1, "top"): (165, 295),
    (1, "bot"): (165, 390),
    (1, "back"): (82, 340),
    (2, "front"): (575, 340),
    (2, "top"): (492, 295),
    (2, "bot"): (492, 390),
    (2, "back"): (408, 340),
    (3, "front"): (902, 340),
    (3, "top"): (820, 295),
    (3, "bot"): (820, 390),
    (3, "back"): (736, 340),
}

# 各队底部「队伍战斗力」OCR ROI（x1, y1, x2, y2）
ADVENT_TEAM_CP_BOXES: dict[int, tuple[int, int, int, int]] = {
    1: (20, 460, 260, 510),
    2: (345, 460, 585, 510),
    3: (675, 460, 915, 510),
}

# 降临「管理队伍」右侧筛选面板与列表标定坐标（属性 + 职业双筛选可实现 0 翻页直达目标英雄）
ADVENT_TEAM_FILTER_COORDS: dict[str, Any] = {
    "toggle": (1070, 92),
    "sort_level": (958, 204),
    "attributes": {
        "all": (459, 202),
        "fire": (530, 202),
        "ice": (600, 202),
        "wind": (668, 202),
        "light": (735, 202),
        "dark": (801, 202),
    },
    "classes": {
        "all": (459, 295),
        "warrior": (530, 295),
        "knight": (600, 295),
        "assassin": (668, 295),
        "ranger": (735, 295),
        "mage": (801, 295),
        "manauser": (867, 295),
    },
    "grades": {
        "all": (459, 388),
        "6": (530, 388),
        "5": (600, 388),
        "4": (668, 388),
        "3": (735, 388),
    },
    "right_list_roi": (1000, 140, 1270, 710),
    "right_list_card_x": 1120,
    "right_list_safe_y_min": 155,
    "right_list_safe_y_max": 655,
    "yellow_plus_roi": (920, 150, 995, 690),
    "yellow_plus_x_offset": -5,
    "yellow_plus_same_row_tol_px": 45,
    "yellow_plus_min_pixels": 40,
    "detail_guard_roi": (1120, 645, 1260, 695),
    "list_scroll_top_start": (1140, 210),
    "list_scroll_top_end": (1140, 670),
    "list_scroll_down_start": (1140, 560),
    "list_scroll_down_end": (1140, 260),
    "list_nudge_start": (1140, 560),
    "list_nudge_end": (1140, 340),
}

# 关键字与安全红线词表
STAMINA_REFILL_KEYWORDS: tuple[str, ...] = (
    "行动力不足",
    "补充行动力",
    "购买行动力",
    "恢复行动力",
    "使用生命之叶",
    "生命之叶",
    "消耗天空石",
    "天空石购买",
    "使用天空石",
    "需要行动力",
    "行动力商店",
)
STAMINA_FORBIDDEN_BUTTON_KEYWORDS: tuple[str, ...] = (
    "购买",
    "生命之叶",
    "叶子",
    "天空石",
    "恢复",
    "补充",
    "商店",
)
STAMINA_FORBIDDEN_CONFIG_KEYS: tuple[str, ...] = (
    "allow_stamina_refill",
    "auto_buy_stamina",
    "auto_refill_stamina",
    "buy_stamina",
    "buy_energy",
    "use_leif",
    "use_leaf",
    "use_skystone",
    "refill_with_leif",
    "refill_with_skystone",
)
LOBBY_DISMISS_KEYWORDS: tuple[str, ...] = (
    "本日不再显示",
    "不再显示",
    "点击关闭",
    "关闭",
    "确认",
    "领取",
    "跳过",
)
DETAIL_PAGE_KEYWORDS: tuple[str, ...] = ("传送英雄", "英雄详情")
CROSS_TEAM_CONFLICT_KEYWORDS: tuple[str, ...] = (
    "其他队伍",
    "已配置",
    "已编成",
    "已在队伍",
    "无法配置",
    "重复配置",
)
VICTORY_KEYWORDS: tuple[str, ...] = (
    "CLEAR",
    "胜利",
    "战斗结果",
    "获得的道具",
    "伤害量",
    "下一个难度",
)
DEFEAT_KEYWORDS: tuple[str, ...] = (
    "FAILED",
    "失败",
    "DEFEAT",
    "可配戴装备",
)
SKIP_KEYWORDS: tuple[str, ...] = ("跳过", "SKIP")
PREP_KEYWORDS: tuple[str, ...] = ("战斗开始", "攻掠首领")
DIFF_SELECT_KEYWORD: str = "请选择要进行的难度"

ATTRIBUTE_ALIASES: dict[str, str] = {
    "all": "all",
    "全部": "all",
    "fire": "fire",
    "flame": "fire",
    "火": "fire",
    "火焰": "fire",
    "ice": "ice",
    "water": "ice",
    "frost": "ice",
    "水": "ice",
    "寒气": "ice",
    "冰": "ice",
    "wind": "wind",
    "earth": "wind",
    "nature": "wind",
    "木": "wind",
    "自然": "wind",
    "light": "light",
    "光": "light",
    "光明": "light",
    "dark": "dark",
    "暗": "dark",
    "黑暗": "dark",
}

ROLE_ALIASES: dict[str, str] = {
    "all": "all",
    "全部": "all",
    "warrior": "warrior",
    "战士": "warrior",
    "knight": "knight",
    "骑士": "knight",
    "assassin": "assassin",
    "thief": "assassin",
    "盗贼": "assassin",
    "刺客": "assassin",
    "ranger": "ranger",
    "射手": "ranger",
    "mage": "mage",
    "魔导士": "mage",
    "法师": "mage",
    "manauser": "manauser",
    "soulweaver": "manauser",
    "soul_weaver": "manauser",
    "精灵师": "manauser",
    "奶妈": "manauser",
}

POS_ALIASES: dict[str, str] = {
    "front": "front",
    "前": "front",
    "前排": "front",
    "右": "front",
    "top": "top",
    "上": "top",
    "上排": "top",
    "bot": "bot",
    "bottom": "bot",
    "下": "bot",
    "下排": "bot",
    "back": "back",
    "后": "back",
    "后排": "back",
    "左": "back",
}


class AdventSafetyError(RuntimeError):
    """降临本实机操作安全门禁触发异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.details = details or {}


class AdventDriverProtocol(Protocol):
    """降临本自动化驱动协议（生产实现复用 E7FastDriver，单测可完全离线注入桩）。"""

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

    def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
        ...

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        ...

    def verify_env(self) -> dict[str, Any]:
        ...

    def close(self) -> None:
        ...


class LiveAdventDriver:
    """实机降临驱动：完全基于 e7_fast_driver.E7FastDriver（nemu_ipc + 持久 ADB + FastOcrEngine）。"""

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
    ) -> None:
        self.fast = fast_driver or fd.E7FastDriver(
            adb=adb,
            serial=serial,
            nemu_folder=nemu_folder,
            nemu_instance_id=nemu_instance_id,
            backend=backend,
            out_dir=out_dir,
        )
        self._sleep_fn = sleep_fn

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

    def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
        frame = self.snap() if img is None else img
        return self.fast.ocr_line(box, img=frame)

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        frame = self.snap() if img is None else img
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
                out.append({
                    "text": text,
                    "score": score,
                    "cx": cx,
                    "cy": cy,
                    "box": [x1, y1, x2, y2],
                })
        out.sort(key=lambda d: (d["cy"] // 25, d["cx"]))
        return out

    def verify_env(self) -> dict[str, Any]:
        frame = self.snap()
        w, h = fd.frame_size(frame)
        ok = (w, h) == EXPECTED_RESOLUTION
        if not ok:
            raise AdventSafetyError(
                "RESOLUTION_MISMATCH",
                f"当前截屏分辨率为 {w}x{h}，必须为 {EXPECTED_RESOLUTION[0]}x{EXPECTED_RESOLUTION[1]}",
                {"width": w, "height": h, "expected": list(EXPECTED_RESOLUTION)},
            )
        return {
            "resolution": f"{w}x{h}",
            "capture_backend": self.fast.capturer.last_backend,
            "ok": True,
        }

    def close(self) -> None:
        self.fast.close()


# ============================================================================
# Layer A 纯函数原语与不变量守卫（离线完全可测）
# ============================================================================

def normalize_attribute(value: str) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return "all"
    if raw in ATTRIBUTE_ALIASES:
        return ATTRIBUTE_ALIASES[raw]
    raise ValueError(f"不支持的属性筛选值: {value!r}（可选: all/fire/ice/wind/light/dark）")


def normalize_role(value: str) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return "all"
    if raw in ROLE_ALIASES:
        return ROLE_ALIASES[raw]
    raise ValueError(
        f"不支持的职业筛选值: {value!r}（可选: all/warrior/knight/assassin/ranger/mage/manauser）"
    )


def normalize_slot_pos(value: str) -> str:
    raw = str(value or "").strip().lower()
    if raw in POS_ALIASES:
        return POS_ALIASES[raw]
    raise ValueError(f"不支持的菱形槽位: {value!r}（可选: front/top/bot/back）")


def normalize_diff(value: str) -> str:
    raw = str(value or "").strip().lower()
    alias = {
        "hard": "hard",
        "困难": "hard",
        "hell": "hell",
        "地狱": "hell",
        "epic_hell": "epic_hell",
        "epic-hell": "epic_hell",
        "epichell": "epic_hell",
        "超地狱": "epic_hell",
    }
    if raw in alias:
        return alias[raw]
    raise ValueError(f"不支持的降临难度: {value!r}（可选: hard/hell/epic_hell）")


def parse_cp(text: str) -> int:
    """解析队伍战斗力文本（自动剔除逗号与杂字，无数字返回 0）。"""
    digits = re.sub(r"[^0-9]", "", str(text or ""))
    return int(digits) if digits else 0


def normalize_hero_text(text: str) -> str:
    """规范化英雄名称文本（剔除空白、中点、星号、加号等 OCR 噪声）。"""
    return re.sub(r"[\s·・•★☆\+\-_]", "", str(text or "")).lower()


def match_hero_name(ocr_text: str, name: str, aliases: Sequence[str] = ()) -> bool:
    """判断右侧英雄列表 OCR 文本是否匹配目标英雄名或其别名。"""
    clean_ocr = normalize_hero_text(ocr_text)
    if not clean_ocr:
        return False
    candidates = [name, *aliases]
    for cand in candidates:
        clean_cand = normalize_hero_text(cand)
        if clean_cand and clean_cand in clean_ocr:
            return True
    return False


def find_box(
    boxes: Sequence[dict[str, Any]],
    keywords: str | Sequence[str],
) -> dict[str, Any] | None:
    """在 OCR 框列表中按关键字顺序查找首个命中框（忽略内部空白）。"""
    kw_list = [keywords] if isinstance(keywords, str) else list(keywords)
    for kw in kw_list:
        clean_kw = re.sub(r"\s+", "", kw)
        if not clean_kw:
            continue
        for box in boxes:
            text = re.sub(r"\s+", "", str(box.get("text") or ""))
            if clean_kw in text:
                return box
    return None


def find_yellow_plus(
    img: Any,
    *,
    roi: tuple[int, int, int, int] | None = None,
    min_pixels: int | None = None,
) -> tuple[int, int] | None:
    """在右侧英雄卡片左缘检测黄色 `+` 按钮质心 (x, y)（支持 BGR ndarray 与纯 Python 2D 列表）。"""
    if img is None:
        return None
    x1, y1, x2, y2 = roi or ADVENT_TEAM_FILTER_COORDS["yellow_plus_roi"]
    threshold_px = int(
        ADVENT_TEAM_FILTER_COORDS["yellow_plus_min_pixels"] if min_pixels is None else min_pixels
    )
    if np is not None and isinstance(img, np.ndarray):
        if img.ndim < 3 or img.size == 0:
            return None
        h, w = int(img.shape[0]), int(img.shape[1])
        cx1, cy1 = max(0, min(w, int(x1))), max(0, min(h, int(y1)))
        cx2, cy2 = max(cx1, min(w, int(x2))), max(cy1, min(h, int(y2)))
        if cx2 <= cx1 or cy2 <= cy1:
            return None
        sub = img[cy1:cy2, cx1:cx2]
        b = sub[:, :, 0].astype(np.int16)
        g = sub[:, :, 1].astype(np.int16)
        r = sub[:, :, 2].astype(np.int16)
        mask = (r > 200) & (g > 170) & (b < 90)
        ys, xs = np.where(mask)
        if len(xs) < threshold_px:
            return None
        return (int(round(float(xs.mean()))) + cx1, int(round(float(ys.mean()))) + cy1)

    if not img or not img[0]:
        return None
    h, w = len(img), len(img[0])
    cx1, cy1 = max(0, min(w, int(x1))), max(0, min(h, int(y1)))
    cx2, cy2 = max(cx1, min(w, int(x2))), max(cy1, min(h, int(y2)))
    sum_x = 0
    sum_y = 0
    count = 0
    for y in range(cy1, cy2):
        row = img[y]
        for x in range(cx1, cx2):
            px = row[x]
            if px[2] > 200 and px[1] > 170 and px[0] < 90:
                sum_x += x
                sum_y += y
                count += 1
    if count < threshold_px:
        return None
    return (int(round(sum_x / count)), int(round(sum_y / count)))


def should_skip_card_reselect(
    plus_xy: tuple[int, int] | None,
    hero_y: int,
    *,
    tol_px: int | None = None,
) -> bool:
    """黄色 `+` 防重选守卫：若黄色 `+` 已在目标卡片同行（±tol_px），返回 True 严禁二次点卡。"""
    if plus_xy is None:
        return False
    tol = int(ADVENT_TEAM_FILTER_COORDS["yellow_plus_same_row_tol_px"] if tol_px is None else tol_px)
    return abs(int(plus_xy[1]) - int(hero_y)) <= tol


def is_hero_detail_page(text: str) -> bool:
    """判断右下角/全屏 OCR 是否误入英雄详情页（「传送英雄」特征）。"""
    clean = re.sub(r"\s+", "", str(text or ""))
    return any(kw in clean for kw in DETAIL_PAGE_KEYWORDS)


def assert_no_auto_stamina_refill(config: dict[str, Any]) -> None:
    """硬守卫：严禁任何策略或参数启用自动消耗叶子/天空石买体力。"""
    if ALLOW_AUTO_STAMINA_REFILL:
        raise AdventSafetyError(
            "STAMINA_GUARD_TAMPERED",
            "ALLOW_AUTO_STAMINA_REFILL 必须恒为 False",
        )
    if not isinstance(config, dict):
        return
    for key in STAMINA_FORBIDDEN_CONFIG_KEYS:
        if config.get(key):
            raise AdventSafetyError(
                "STAMINA_REFILL_FORBIDDEN",
                f"禁止配置 {key}={config.get(key)!r}：严禁自动消耗生命之叶或天空石购买/恢复行动力",
                {"forbidden_key": key},
            )
    nested = config.get("stamina") or config.get("energy") or config.get("battle")
    if isinstance(nested, dict):
        for key in STAMINA_FORBIDDEN_CONFIG_KEYS:
            if nested.get(key):
                raise AdventSafetyError(
                    "STAMINA_REFILL_FORBIDDEN",
                    f"禁止嵌套配置 {key}={nested.get(key)!r}：严禁自动消耗生命之叶或天空石买体力",
                    {"forbidden_key": key},
                )


def detect_stamina_refill_popup(
    texts: str,
    boxes: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """检测行动力不足/叶子/天空石购买弹窗，并返回安全关闭坐标（严禁命中购买/叶子/天空石按钮）。"""
    clean = re.sub(r"\s+", "", str(texts or ""))
    matched = [kw for kw in STAMINA_REFILL_KEYWORDS if kw in clean]
    if not matched:
        return {"detected": False, "matched_keywords": [], "safe_close_xy": None}

    safe_close_xy: tuple[int, int] | None = None
    for b in boxes or ():
        btxt = re.sub(r"\s+", "", str(b.get("text") or ""))
        if any(forb in btxt for forb in STAMINA_FORBIDDEN_BUTTON_KEYWORDS):
            continue
        if any(ok_kw in btxt for ok_kw in ("取消", "点击关闭", "关闭")):
            safe_close_xy = (int(b["cx"]), int(b["cy"]))
            break
    return {
        "detected": True,
        "matched_keywords": matched,
        "safe_close_xy": safe_close_xy,
    }


def detect_battle_phase(
    texts: str,
    phase_roster: dict[int, Sequence[str]] | None = None,
) -> str:
    """根据当前局 3 队阵容花名册识别战斗阶段（P1/P2/P3），无硬编码个人阵容。"""
    if not phase_roster:
        return ""
    clean = normalize_hero_text(texts)
    if not clean:
        return ""
    for team_id in ADVENT_TEAM_IDS:
        names = phase_roster.get(team_id) or ()
        for name in names:
            cand = normalize_hero_text(name)
            if cand and cand in clean:
                return f"P{team_id}"
    return ""


def extract_hp_tokens(boxes: Sequence[dict[str, Any]]) -> list[str]:
    """提取战斗画面中的血量分数令牌（如 12345/50000），用于心跳监控。"""
    tokens: list[str] = []
    for box in boxes:
        txt = str(box.get("text") or "").strip()
        if "/" in txt and any(ch.isdigit() for ch in txt):
            tokens.append(txt)
    return tokens


def classify_battle_screen(
    texts: str,
    boxes: Sequence[dict[str, Any]],
    *,
    phase_roster: dict[int, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """纯函数战斗画面状态机判定（优先拦截买体力弹窗 -> 跳过 -> 胜利/CLEAR -> 失败/FAILED -> 导航态 -> 战斗中）。"""
    refill = detect_stamina_refill_popup(texts, boxes)
    if refill["detected"]:
        return {
            "state": "STAMINA_REFILL",
            "matched_keywords": refill["matched_keywords"],
            "safe_close_xy": refill["safe_close_xy"],
        }

    skip_box = find_box(boxes, SKIP_KEYWORDS)
    if skip_box is not None:
        return {
            "state": "SKIP",
            "tap_xy": (int(skip_box["cx"]), int(skip_box["cy"])),
            "text": skip_box["text"],
        }

    clean = re.sub(r"\s+", "", str(texts or ""))
    has_victory = any(kw in clean for kw in VICTORY_KEYWORDS)
    has_defeat = any(kw in clean for kw in DEFEAT_KEYWORDS)

    if has_victory and not has_defeat:
        next_box = find_box(boxes, "下一个难度")
        leave_box = find_box(boxes, "离开")
        return {
            "state": "VICTORY",
            "next_diff_xy": (
                (int(next_box["cx"]), int(next_box["cy"]))
                if next_box is not None
                else ADVENT_SETTLE_COORDS["next_diff_btn"]
            ),
            "leave_xy": (
                (int(leave_box["cx"]), int(leave_box["cy"]))
                if leave_box is not None
                else ADVENT_SETTLE_COORDS["leave_btn"]
            ),
        }

    if has_defeat and not has_victory:
        leave_box = find_box(boxes, "离开")
        return {
            "state": "DEFEAT",
            "leave_xy": (
                (int(leave_box["cx"]), int(leave_box["cy"]))
                if leave_box is not None
                else ADVENT_SETTLE_COORDS["leave_btn"]
            ),
        }

    if DIFF_SELECT_KEYWORD in clean:
        return {"state": "DIFF_SELECT"}

    if all(kw in clean for kw in PREP_KEYWORDS):
        return {"state": "PREP"}

    phase = detect_battle_phase(texts, phase_roster)
    return {
        "state": "IN_BATTLE",
        "phase": phase,
        "hp_tokens": extract_hp_tokens(boxes)[:3],
    }


def verify_coordinate_invariants() -> dict[str, Any]:
    """校验 1280x720 坐标表不变量（界内、3队×4槽共12槽、横向严格递增、菱形几何对称）。"""
    w, h = EXPECTED_RESOLUTION
    errors: list[str] = []

    def _check_xy(name: str, xy: tuple[int, int]) -> None:
        x, y = int(xy[0]), int(xy[1])
        if not (0 <= x <= w and 0 <= y <= h):
            errors.append(f"{name} 越界: ({x}, {y})")

    for tbl_name, tbl in (
        ("ADVENT_NAV_COORDS", ADVENT_NAV_COORDS),
        ("ADVENT_DIFF_COORDS", ADVENT_DIFF_COORDS),
        ("ADVENT_PREP_COORDS", ADVENT_PREP_COORDS),
        ("ADVENT_BATTLE_COORDS", ADVENT_BATTLE_COORDS),
        ("ADVENT_SETTLE_COORDS", ADVENT_SETTLE_COORDS),
        ("ADVENT_GUIDE_PHASE_TABS", ADVENT_GUIDE_PHASE_TABS),
    ):
        for k, xy in tbl.items():
            _check_xy(f"{tbl_name}.{k}", xy)

    if not (
        ADVENT_GUIDE_PHASE_TABS["P1"][0]
        < ADVENT_GUIDE_PHASE_TABS["P2"][0]
        < ADVENT_GUIDE_PHASE_TABS["P3"][0]
    ):
        errors.append("首领攻略阶段页签 X 坐标未严格递增")

    # 3队×4菱形槽共 12 个
    if len(ADVENT_SLOTS) != 12:
        errors.append(f"ADVENT_SLOTS 数量必须为 12，当前为 {len(ADVENT_SLOTS)}")

    for t in ADVENT_TEAM_IDS:
        for pos in ADVENT_SLOT_POSITIONS:
            if (t, pos) not in ADVENT_SLOTS:
                errors.append(f"缺少槽位 ({t}, {pos})")
            else:
                _check_xy(f"ADVENT_SLOTS[{t},{pos}]", ADVENT_SLOTS[(t, pos)])
        if (t, "back") in ADVENT_SLOTS and (t, "front") in ADVENT_SLOTS:
            bx, by = ADVENT_SLOTS[(t, "back")]
            tx, ty = ADVENT_SLOTS[(t, "top")]
            bt_x, bt_y = ADVENT_SLOTS[(t, "bot")]
            fx, fy = ADVENT_SLOTS[(t, "front")]
            if not (bx < tx == bt_x < fx):
                errors.append(f"T{t} 菱形 X 顺序异常: back={bx}, top={tx}, bot={bt_x}, front={fx}")
            if not (ty < by == fy < bt_y):
                errors.append(f"T{t} 菱形 Y 顺序异常: top={ty}, back={by}, front={fy}, bot={bt_y}")

    # 队伍间 X 递增且无重叠
    if ADVENT_SLOTS[(1, "front")][0] >= ADVENT_SLOTS[(2, "back")][0]:
        errors.append("T1 与 T2 菱形槽位横向重叠")
    if ADVENT_SLOTS[(2, "front")][0] >= ADVENT_SLOTS[(3, "back")][0]:
        errors.append("T2 与 T3 菱形槽位横向重叠")

    # 难度卡片 Y 严格递增
    if not (
        ADVENT_DIFF_COORDS["hard"][1]
        < ADVENT_DIFF_COORDS["hell"][1]
        < ADVENT_DIFF_COORDS["epic_hell"][1]
    ):
        errors.append("难度卡片 Y 坐标未严格递增")

    # 战力框界内且横向不重叠
    for t in ADVENT_TEAM_IDS:
        x1, y1, x2, y2 = ADVENT_TEAM_CP_BOXES[t]
        if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
            errors.append(f"ADVENT_TEAM_CP_BOXES[{t}] 非法: {(x1, y1, x2, y2)}")
    if ADVENT_TEAM_CP_BOXES[1][2] >= ADVENT_TEAM_CP_BOXES[2][0]:
        errors.append("T1 与 T2 战力 ROI 重叠")
    if ADVENT_TEAM_CP_BOXES[2][2] >= ADVENT_TEAM_CP_BOXES[3][0]:
        errors.append("T2 与 T3 战力 ROI 重叠")

    # 筛选属性行与职业行递增
    attr_xs = [ADVENT_TEAM_FILTER_COORDS["attributes"][k][0] for k in ("all", "fire", "ice", "wind", "light", "dark")]
    if attr_xs != sorted(attr_xs) or len(set(attr_xs)) != len(attr_xs):
        errors.append(f"属性筛选 X 未严格递增: {attr_xs}")
    cls_xs = [
        ADVENT_TEAM_FILTER_COORDS["classes"][k][0]
        for k in ("all", "warrior", "knight", "assassin", "ranger", "mage", "manauser")
    ]
    if cls_xs != sorted(cls_xs) or len(set(cls_xs)) != len(cls_xs):
        errors.append(f"职业筛选 X 未严格递增: {cls_xs}")

    return {"ok": len(errors) == 0, "errors": errors}


# ============================================================================
# Layer B 声明式编队与策略解析（3队×4选3，零硬编码，默认 --dry-run）
# ============================================================================

def parse_cli_team_arg(team_id: int, spec: str) -> list[dict[str, Any]]:
    """解析 CLI 快捷队伍字符串，如 'front:英雄A:ice:knight,back:英雄B:ice:manauser,top:英雄C'。"""
    if not spec or not spec.strip():
        return []
    entries: list[dict[str, Any]] = []
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        fields = [f.strip() for f in part.split(":")]
        if len(fields) < 2:
            raise ValueError(
                f"--team{team_id} 项格式须为 'pos:hero_name[:attribute[:role]]'，收到: {part!r}"
            )
        pos = normalize_slot_pos(fields[0])
        hero_name = fields[1]
        if not hero_name:
            raise ValueError(f"--team{team_id} 槽位 {pos} 缺少英雄名")
        attr = normalize_attribute(fields[2]) if len(fields) >= 3 and fields[2] else "all"
        role = normalize_role(fields[3]) if len(fields) >= 4 and fields[3] else "all"
        entries.append({
            "team": team_id,
            "pos": pos,
            "name": hero_name,
            "aliases": [],
            "attribute": attr,
            "role": role,
            "grade": "all",
        })
    return entries


def validate_advent_plan(raw_plan: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化声明式降临策略（严格 3队×4选3 上限、0 跨队重复、零买体力硬守卫与跨队迁移释放排程）。"""
    assert_no_auto_stamina_refill(raw_plan)

    diff = normalize_diff(str(raw_plan.get("diff") or "hard"))
    scenario = str(raw_plan.get("scenario") or raw_plan.get("name") or "generic_advent").strip()
    teams_raw = raw_plan.get("teams")
    slots_list: list[dict[str, Any]] = []

    if isinstance(teams_raw, dict):
        for k, members in teams_raw.items():
            team_id = int(str(k).lstrip("Tt"))
            if team_id not in ADVENT_TEAM_IDS:
                raise ValueError(f"非法队伍编号: {k!r}（仅支持 1/2/3）")
            if isinstance(members, dict):
                for pos_k, val in members.items():
                    if isinstance(val, str):
                        item = {"team": team_id, "pos": pos_k, "name": val}
                    elif isinstance(val, dict):
                        item = {"team": team_id, "pos": pos_k, **val}
                    else:
                        raise ValueError(f"T{team_id}.{pos_k} 成员定义非法: {val!r}")
                    slots_list.append(item)
            elif isinstance(members, list):
                for val in members:
                    if not isinstance(val, dict):
                        raise ValueError(f"T{team_id} 成员须为对象: {val!r}")
                    slots_list.append({"team": team_id, **val})
            else:
                raise ValueError(f"T{team_id} 定义须为 dict 或 list")
    elif isinstance(teams_raw, list):
        for val in teams_raw:
            if not isinstance(val, dict):
                raise ValueError(f"teams 列表元素须为对象: {val!r}")
            slots_list.append(dict(val))
    elif teams_raw is not None:
        raise ValueError("teams 必须为 dict 或 list")

    normalized_slots: list[dict[str, Any]] = []
    seen_team_pos: set[tuple[int, str]] = set()
    seen_heroes: dict[str, tuple[int, str]] = {}
    team_counts: dict[int, int] = {1: 0, 2: 0, 3: 0}

    for entry in slots_list:
        team_id = int(entry.get("team", 0))
        if team_id not in ADVENT_TEAM_IDS:
            raise ValueError(f"非法队伍编号: {team_id}（仅支持 1/2/3）")
        pos = normalize_slot_pos(str(entry.get("pos") or entry.get("slot") or ""))
        name = str(entry.get("name") or entry.get("hero") or "").strip()
        if not name:
            raise ValueError(f"T{team_id}.{pos} 缺少英雄名称")
        if (team_id, pos) in seen_team_pos:
            raise ValueError(f"槽位重复声明: T{team_id}.{pos}")
        seen_team_pos.add((team_id, pos))

        hero_key = normalize_hero_text(name)
        if hero_key in seen_heroes:
            prev_t, prev_p = seen_heroes[hero_key]
            raise ValueError(
                f"英雄 {name!r} 重复出现在 T{prev_t}.{prev_p} 与 T{team_id}.{pos}（降临 3 队禁止重复上场）"
            )
        seen_heroes[hero_key] = (team_id, pos)
        team_counts[team_id] += 1
        if team_counts[team_id] > ADVENT_MAX_HEROES_PER_TEAM:
            raise ValueError(
                f"T{team_id} 超过降临 4 选 3 上限（最多 {ADVENT_MAX_HEROES_PER_TEAM} 人，收到 {team_counts[team_id]} 人）"
            )

        raw_aliases = entry.get("aliases") or []
        aliases = [str(a).strip() for a in raw_aliases if str(a).strip()]
        attr = normalize_attribute(str(entry.get("attribute") or entry.get("element") or "all"))
        role = normalize_role(str(entry.get("role") or entry.get("class") or "all"))
        grade = str(entry.get("grade") or "all").strip()
        if grade not in ("all", "6", "5", "4", "3"):
            raise ValueError(f"T{team_id}.{pos} 级别筛选值非法: {grade!r}")

        normalized_slots.append({
            "team": team_id,
            "pos": pos,
            "slot_xy": list(ADVENT_SLOTS[(team_id, pos)]),
            "name": name,
            "aliases": aliases,
            "attribute": attr,
            "role": role,
            "grade": grade,
            "dual_filter_zero_scroll": attr != "all" and role != "all",
        })

    # 检测跨队迁移占位：若提供 current_teams，自动重排放置顺序并生成先覆盖释放提示
    current_owner: dict[str, tuple[int, str]] = {}
    current_raw = raw_plan.get("current_teams")
    if isinstance(current_raw, dict):
        for k, members in current_raw.items():
            ct = int(str(k).lstrip("Tt"))
            if isinstance(members, dict):
                for pk, hname in members.items():
                    if hname:
                        current_owner[normalize_hero_text(str(hname))] = (ct, normalize_slot_pos(pk))

    cross_team_hints: list[dict[str, Any]] = []
    if current_owner:
        moving_keys: set[str] = set()
        for slot in normalized_slots:
            hkey = normalize_hero_text(slot["name"])
            if hkey in current_owner:
                old_t, old_p = current_owner[hkey]
                if old_t != slot["team"]:
                    moving_keys.add(hkey)
                    cross_team_hints.append({
                        "hero": slot["name"],
                        "from": f"T{old_t}.{old_p}",
                        "to": f"T{slot['team']}.{slot['pos']}",
                        "hint": (
                            f"{slot['name']} 当前位于 T{old_t}.{old_p}，"
                            f"降临跨队编入 T{slot['team']}.{slot['pos']} 前必须先在 T{old_t}.{old_p} "
                            f"覆盖替换其他英雄以释放占位"
                        ),
                    })
        if moving_keys:
            # 将非跨队迁移（可覆盖释放旧槽位）的操作排在前面，跨队迁移英雄排在后面
            non_moving = [s for s in normalized_slots if normalize_hero_text(s["name"]) not in moving_keys]
            moving = [s for s in normalized_slots if normalize_hero_text(s["name"]) in moving_keys]
            normalized_slots = non_moving + moving

    phase_roster: dict[int, list[str]] = {1: [], 2: [], 3: []}
    for slot in normalized_slots:
        phase_roster[slot["team"]].append(slot["name"])
        for al in slot["aliases"]:
            phase_roster[slot["team"]].append(al)

    return {
        "schema_version": ADVENT_SCHEMA_VERSION,
        "scenario": scenario,
        "diff": diff,
        "diff_zh": ADVENT_DIFF_ZH[diff],
        "diff_xy": list(ADVENT_DIFF_COORDS[diff]),
        "team_counts": team_counts,
        "total_heroes": len(normalized_slots),
        "slots": normalized_slots,
        "phase_roster": phase_roster,
        "cross_team_release_hints": cross_team_hints,
        "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
        "allow_auto_stamina_refill": False,
    }


def build_execution_plan(
    plan_cfg: dict[str, Any],
    *,
    navigate: bool = False,
    pet: bool = False,
    delegated: bool = False,
    team_setup: bool = False,
    boss_guide: bool = False,
    battle: bool = False,
    retreat: bool = False,
    settle: str = "leave",
    max_seconds: int = 720,
) -> dict[str, Any]:
    """构建降临本离线执行计划（供 --dry-run 输出审查与 --execute 分步驱动）。"""
    validated = validate_advent_plan(plan_cfg)
    steps: list[dict[str, Any]] = []

    if retreat:
        steps.append({
            "stage": "safe_retreat",
            "desc": "战斗中安全撤退（零体力/门票损耗）",
            "coords": {
                "pause": list(ADVENT_BATTLE_COORDS["pause_btn"]),
                "give_up": list(ADVENT_BATTLE_COORDS["give_up_btn"]),
                "confirm_end": list(ADVENT_BATTLE_COORDS["confirm_end_btn"]),
            },
        })
    if navigate:
        steps.append({
            "stage": "enter_lobby_and_navigate_advent",
            "desc": "大厅入场清弹窗 -> 战斗 -> 赛季 -> 降临入口",
            "coords": {
                "lobby_battle": list(ADVENT_NAV_COORDS["lobby_battle"]),
                "battle_tab_season": list(ADVENT_NAV_COORDS["battle_tab_season"]),
                "season_advent_card": list(ADVENT_NAV_COORDS["season_advent_card"]),
                "diff_card": validated["diff_xy"],
            },
        })
    if pet:
        steps.append({
            "stage": "configure_pet",
            "desc": "配置宠物同行" + ("并打开托管战斗" if delegated else ""),
            "coords": {
                "pet_config": list(ADVENT_PREP_COORDS["pet_config"]),
                "pet_accompany": list(ADVENT_PREP_COORDS["pet_accompany"]),
                "delegated_battle": list(ADVENT_PREP_COORDS["delegated_battle"]) if delegated else None,
            },
        })
    if team_setup:
        steps.append({
            "stage": "team_setup",
            "desc": f"3队×4选3 编队（共 {validated['total_heroes']} 名英雄，含黄色+防重选与详情页自愈）",
            "open_team_manage_xy": list(ADVENT_PREP_COORDS["team_manage"]),
            "slots": validated["slots"],
            "cross_team_release_hints": validated["cross_team_release_hints"],
        })
    if boss_guide:
        steps.append({
            "stage": "read_boss_guide",
            "desc": "读取攻掠首领机制（备战页 616,658 / 战斗中 ? 1004,40）",
            "coords": {
                "prep_boss_guide": list(ADVENT_PREP_COORDS["boss_guide"]),
                "battle_help_icon": list(ADVENT_BATTLE_COORDS["battle_help_icon"]),
            },
        })
    if battle:
        steps.append({
            "stage": "battle_and_monitor",
            "desc": f"启动降临[{validated['diff_zh']}]并监控至 CLEAR/FAILED（超时 {max_seconds}s，结算={settle}）",
            "diff": validated["diff"],
            "start_xy": list(ADVENT_PREP_COORDS["battle_start"]),
            "settle": settle,
            "settle_coords": {
                "leave": list(ADVENT_SETTLE_COORDS["leave_btn"]),
                "next_diff": list(ADVENT_SETTLE_COORDS["next_diff_btn"]),
            },
            "max_seconds": int(max_seconds),
            "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
        })

    if not steps:
        steps.append({
            "stage": "plan_preview_only",
            "desc": "未指定执行动作开关（可加 --navigate / --pet / --team-setup / --boss-guide / --battle / --retreat）",
        })

    return {
        "schema_version": ADVENT_SCHEMA_VERSION,
        "plan": validated,
        "steps": steps,
        "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
        "allow_auto_stamina_refill": False,
    }


# ============================================================================
# Module 4 纯函数原语：首领情报结构化采录 + 零损耗试阵矩阵分析与对比表
# ============================================================================

def normalize_phase_label(phase: str) -> str:
    """规范化降临阶段标签为 P1 / P2 / P3。"""
    raw = re.sub(r"\s+", "", str(phase or "")).upper()
    alias = {
        "1": "P1",
        "P1": "P1",
        "PHASE1": "P1",
        "1阶段": "P1",
        "第1阶段": "P1",
        "2": "P2",
        "P2": "P2",
        "PHASE2": "P2",
        "2阶段": "P2",
        "第2阶段": "P2",
        "3": "P3",
        "P3": "P3",
        "PHASE3": "P3",
        "3阶段": "P3",
        "第3阶段": "P3",
    }
    if raw in alias:
        return alias[raw]
    raise ValueError(f"不支持的降临阶段标识: {phase!r}（可选: P1/P2/P3）")


def phase_to_depth(phase: str) -> int:
    raw = str(phase or "").strip().upper()
    return {"P1": 1, "P2": 2, "P3": 3}.get(raw, 0)


def extract_boss_mechanics(lines: Sequence[str]) -> list[dict[str, Any]]:
    """从去重后的首领攻略行列表中提取结构化机制词条与证据原文。"""
    mechanics: list[dict[str, Any]] = []
    for category, label_zh, keywords in BOSS_MECHANIC_RULES:
        matched_kws: list[str] = []
        evidence: list[str] = []
        for line in lines:
            clean = re.sub(r"\s+", "", str(line or ""))
            if not clean:
                continue
            hits = [kw for kw in keywords if kw in clean]
            if hits:
                for kw in hits:
                    if kw not in matched_kws:
                        matched_kws.append(kw)
                if line not in evidence:
                    evidence.append(str(line))
        if matched_kws:
            mechanics.append({
                "category": category,
                "label_zh": label_zh,
                "matched_keywords": matched_kws,
                "evidence_lines": evidence,
            })
    return mechanics


def parse_boss_guide_phase(phase_id: str, raw_pages: Sequence[str]) -> dict[str, Any]:
    """解析单阶段首领攻略 OCR 多页文本：去重、提标题与结构化机制词条。"""
    norm_phase = normalize_phase_label(phase_id)
    noise_set = {re.sub(r"\s+", "", n).lower() for n in GUIDE_UI_NOISE_LINES}
    dedup_lines: list[str] = []
    seen_norm: set[str] = set()

    for page in raw_pages:
        parts = re.split(r"[|\r\n]+", str(page or ""))
        for part in parts:
            txt = re.sub(r"\s+", " ", part).strip()
            if not txt:
                continue
            norm = re.sub(r"\s+", "", txt).lower()
            if norm in noise_set or norm in seen_norm:
                continue
            seen_norm.add(norm)
            dedup_lines.append(txt)

    title = ""
    for line in dedup_lines:
        if any(tok in line for tok in ("阶段", "首领", "Boss", "BOSS", "之", "【")) or len(line) <= 24:
            title = line
            break
    if not title and dedup_lines:
        title = dedup_lines[0]
    if not title:
        title = f"{norm_phase} 阶段机制"

    mechanics = extract_boss_mechanics(dedup_lines)
    tags = [m["label_zh"] for m in mechanics]
    return {
        "phase": norm_phase,
        "title": title,
        "tags": tags,
        "mechanics": mechanics,
        "lines": dedup_lines,
        "page_count": len(raw_pages),
    }


def render_boss_guide_markdown(guide: dict[str, Any]) -> str:
    """将结构化首领情报 JSON 渲染为可直接归档的 Markdown 机制档案。"""
    phases = list(guide.get("phases") or [])
    diff_val = str(guide.get("diff") or "-")
    scenario = str(guide.get("scenario") or "generic_advent")
    trigger = guide.get("trigger_xy") or []
    lines = [
        f"# 降临首领机制档案：{scenario}",
        "",
        f"- **难度**：`{diff_val}`",
        f"- **采集入口**：`{'战斗中 ?' if guide.get('in_battle') else '备战页攻掠首领'}` `{trigger}`",
        f"- **模式**：`{guide.get('mode', 'execute')}`",
        "",
        "## 阶段机制总览",
        "",
        "| 阶段 | 阶段标题 | 命中机制标签 | 条目数 |",
        "| --- | --- | --- | --- |",
    ]
    for ph in phases:
        tag_str = " / ".join(ph.get("tags") or []) or "无显著机制词条"
        lines.append(
            f"| {ph.get('phase', '-')} | {ph.get('title', '-')} | {tag_str} | {len(ph.get('lines') or [])} |"
        )

    for ph in phases:
        lines.extend([
            "",
            f"## {ph.get('phase', '?')} — {ph.get('title', '')}",
            "",
        ])
        mechs = ph.get("mechanics") or []
        if mechs:
            lines.append("### 识别机制词条")
            for m in mechs:
                kws = ", ".join(m.get("matched_keywords") or [])
                lines.append(f"- **{m['label_zh']}**（关键词：`{kws}`）")
            lines.append("")
        lines.append("### 去重 OCR 原文")
        raw_lines = ph.get("lines") or []
        if raw_lines:
            for item in raw_lines:
                lines.append(f"- {item}")
        else:
            lines.append("- （无有效文本）")
    lines.append("")
    return "\n".join(lines)


def write_report_pair(out_report: str, payload: dict[str, Any], markdown: str) -> dict[str, str]:
    """根据 --out-report 路径同时落盘 JSON 与 Markdown 报告文件。"""
    if not out_report:
        return {}
    abs_path = os.path.abspath(out_report)
    root, ext = os.path.splitext(abs_path)
    if ext.lower() == ".md":
        md_path = abs_path
        json_path = f"{root}.json"
    elif ext.lower() == ".json":
        json_path = abs_path
        md_path = f"{root}.md"
    else:
        json_path = f"{abs_path}.json"
        md_path = f"{abs_path}.md"
    parent = os.path.dirname(json_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(markdown)
    return {"json_path": json_path, "md_path": md_path}


def assert_zero_gear_swap(config: dict[str, Any]) -> None:
    """硬守卫：试阵矩阵严禁拆穿或改动任何英雄装备（零拆装断言）。"""
    if not isinstance(config, dict):
        return
    if config.get("zero_gear_swap") is False:
        raise AdventSafetyError(
            "GEAR_SWAP_FORBIDDEN",
            "试阵矩阵强制零拆装（zero_gear_swap 不得设为 False）",
        )
    for key in GEAR_SWAP_FORBIDDEN_CONFIG_KEYS:
        if config.get(key):
            raise AdventSafetyError(
                "GEAR_SWAP_FORBIDDEN",
                f"试阵矩阵禁止配置 {key}={config.get(key)!r}：严禁拆穿或修改英雄装备",
                {"forbidden_key": key},
            )


_NON_HP_PCT_RE = re.compile(
    r"(?:速攻值|行动条|拉条|暴击|攻击|防御|命中|抗性|伤害|增伤|减伤|回复|治疗|护盾|穿透|概率|几率|效果|CR|ATK|DEF|SPD|CRIT)",
    re.IGNORECASE,
)
_EXPLICIT_HP_PCT_RE = re.compile(
    r"(?:HP|血量|生命(?:值)?|首领|BOSS)\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)


def parse_boss_hp_pct(boxes: Sequence[dict[str, Any]], texts: str = "") -> float | None:
    """从战斗帧 OCR 提取 Boss 血量百分比（支持 '25000/100000' 分数或带血量上下文的百分比，排除拉条/Buff 百分比）。"""
    best_pct: float | None = None
    items: list[tuple[str, int | None]] = [
        (str(b.get("text") or ""), int(b["cy"]) if isinstance(b, dict) and b.get("cy") is not None else None)
        for b in (boxes or ())
    ]
    if texts:
        items.append((str(texts), None))

    for raw, cy in items:
        for m_ratio in re.finditer(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)", raw):
            cur = int(m_ratio.group(1).replace(",", ""))
            tot = int(m_ratio.group(2).replace(",", ""))
            if tot >= 1000 and 0 <= cur <= tot:
                pct = round(cur * 100.0 / tot, 2)
                if best_pct is None or pct < best_pct:
                    best_pct = pct
        for m_pct in _EXPLICIT_HP_PCT_RE.finditer(raw):
            val = float(m_pct.group(1))
            if 0.0 <= val <= 100.0:
                pct = round(val, 2)
                if best_pct is None or pct < best_pct:
                    best_pct = pct
        # 仅在 Boss 顶栏血条区域 (0 < cy <= 140) 且不含拉条/Buff 词时，允许裸百分比兜底
        if cy is not None and 0 < cy <= 140 and not _NON_HP_PCT_RE.search(raw):
            for m_bare in re.finditer(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%", raw):
                val = float(m_bare.group(1))
                if 0.0 <= val <= 100.0:
                    pct = round(val, 2)
                    if best_pct is None or pct < best_pct:
                        best_pct = pct
    return best_pct


def classify_wipe_reason(
    outcome: str,
    *,
    reached_phase: str,
    target_phase: str,
    min_boss_hp_pct: float | None,
    elapsed_s: int,
    battle_logs: Sequence[str] = (),
) -> str:
    """团灭原因分类：dispel_gap / dps_shortfall / survivability / timeout / unknown（通关返回 none）。"""
    out = str(outcome or "").upper()
    if out in ("VICTORY", "TARGET_PHASE_CLEARED"):
        return "none"
    if out == "TIMEOUT":
        return "timeout"

    joined = re.sub(r"\s+", "", " ".join(str(x) for x in battle_logs))
    if any(kw in joined for kw in DISPEL_GAP_LOG_KEYWORDS):
        return "dispel_gap"
    if any(kw in joined for kw in DPS_SHORTFALL_LOG_KEYWORDS):
        return "dps_shortfall"
    if any(kw in joined for kw in SURVIVABILITY_LOG_KEYWORDS):
        return "survivability"

    target_d = phase_to_depth(target_phase)
    reached_d = phase_to_depth(reached_phase)
    if target_d > 0 and 0 < reached_d < target_d:
        return "survivability"
    if int(elapsed_s) > 0 and int(elapsed_s) < 60:
        return "survivability"
    if min_boss_hp_pct is not None and float(min_boss_hp_pct) >= 30.0 and int(elapsed_s) >= 60:
        return "dps_shortfall"
    if min_boss_hp_pct is not None and float(min_boss_hp_pct) < 30.0 and int(elapsed_s) >= 60:
        return "survivability"
    return "unknown"


def _merge_candidate_teams(
    base_teams: dict[str, Any] | None,
    cand: dict[str, Any],
    target_phase: str,
) -> Any:
    if cand.get("teams") is not None:
        if isinstance(base_teams, dict) and isinstance(cand["teams"], dict):
            merged = dict(base_teams)
            merged.update(cand["teams"])
            return merged
        return cand["teams"]
    if cand.get("team") is not None:
        team_id = str(phase_to_depth(target_phase) or 1)
        merged = dict(base_teams) if isinstance(base_teams, dict) else {}
        merged[team_id] = cand["team"]
        return merged
    raise ValueError(f"候选方案 {cand.get('id') or cand.get('name')!r} 缺少 teams 或 team 字段")


def validate_trial_matrix(
    raw_matrix: dict[str, Any],
    *,
    max_failures_override: int | None = None,
) -> dict[str, Any]:
    """校验并规范化降临零损耗试阵矩阵 JSON（零拆装断言 + 禁买体力硬守卫 + 每套阵容 4选3 校验）。"""
    if not isinstance(raw_matrix, dict):
        raise ValueError("试阵矩阵 JSON 顶层必须为对象")
    assert_no_auto_stamina_refill(raw_matrix)
    assert_zero_gear_swap(raw_matrix)

    scenario = str(raw_matrix.get("scenario") or raw_matrix.get("name") or "advent_trial_matrix").strip()
    diff = normalize_diff(str(raw_matrix.get("diff") or "hell"))
    target_phase = normalize_phase_label(str(raw_matrix.get("target_phase") or "P2"))
    per_trial_timeout_s = int(raw_matrix.get("per_trial_timeout_s") or raw_matrix.get("max_seconds") or 240)
    if per_trial_timeout_s <= 0:
        raise ValueError(f"per_trial_timeout_s 必须大于 0: {per_trial_timeout_s}")

    raw_max_fail = (
        max_failures_override
        if max_failures_override is not None
        else raw_matrix.get("max_consecutive_failures", 3)
    )
    max_consecutive_failures = int(raw_max_fail)
    if max_consecutive_failures <= 0:
        raise ValueError(f"max_consecutive_failures 必须大于 0: {max_consecutive_failures}")

    retreat_on_target_clear = bool(raw_matrix.get("retreat_on_target_phase_clear", False))
    base_teams = raw_matrix.get("base_teams") if isinstance(raw_matrix.get("base_teams"), dict) else None
    raw_cands = raw_matrix.get("candidates")
    if not isinstance(raw_cands, list) or not raw_cands:
        raise ValueError("试阵矩阵必须包含非空 candidates 列表")

    validated_candidates: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, cand in enumerate(raw_cands, start=1):
        if not isinstance(cand, dict):
            raise ValueError(f"candidates[{idx - 1}] 必须为对象")
        assert_no_auto_stamina_refill(cand)
        assert_zero_gear_swap(cand)
        cid = str(cand.get("id") or f"cand_{idx}").strip()
        if cid in seen_ids:
            raise ValueError(f"候选方案 id 重复: {cid!r}")
        seen_ids.add(cid)
        cname = str(cand.get("name") or cid).strip()
        merged_teams = _merge_candidate_teams(base_teams, cand, target_phase)
        cand_plan = validate_advent_plan({
            "scenario": f"{scenario}:{cid}",
            "diff": diff,
            "teams": merged_teams,
            "current_teams": cand.get("current_teams") or raw_matrix.get("current_teams"),
        })
        validated_candidates.append({
            "id": cid,
            "name": cname,
            "notes": str(cand.get("notes") or "").strip(),
            "plan": cand_plan,
        })

    return {
        "schema_version": ADVENT_SCHEMA_VERSION,
        "scenario": scenario,
        "diff": diff,
        "diff_zh": ADVENT_DIFF_ZH[diff],
        "target_phase": target_phase,
        "per_trial_timeout_s": per_trial_timeout_s,
        "max_consecutive_failures": max_consecutive_failures,
        "retreat_on_target_phase_clear": retreat_on_target_clear,
        "zero_gear_swap_asserted": True,
        "zero_stamina_loss_guard": True,
        "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
        "candidate_count": len(validated_candidates),
        "candidates": validated_candidates,
    }


def rank_trial_results(trials: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """按通关状态、推进阶段深度、Boss 最低血量%（越低越好）与存活时长（越长越好）排序。"""

    def _sort_key(item: dict[str, Any]) -> tuple[int, int, float, int]:
        cleared = 1 if item.get("cleared") else 0
        depth = int(item.get("phase_depth") or phase_to_depth(str(item.get("reached_phase") or "")))
        hp = item.get("min_boss_hp_pct")
        hp_val = float(hp) if hp is not None else 101.0
        surv = int(item.get("survival_s") or 0)
        return (-cleared, -depth, hp_val, -surv)

    ordered = sorted((dict(t) for t in trials), key=_sort_key)
    for idx, entry in enumerate(ordered, start=1):
        entry["rank"] = idx
    return ordered


def render_trial_matrix_markdown(report: dict[str, Any]) -> str:
    """生成试阵矩阵横向对比 Markdown 报告（含熔断摘要与排名表）。"""
    ranked = list(report.get("ranked_trials") or [])
    skipped = list(report.get("skipped_candidates") or [])
    guard_val = report.get("stamina_guard", "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE")
    breaker_zh = "已触发" if report.get("circuit_breaker_triggered") else "未触发"
    consec = report.get("consecutive_failures", 0)
    max_fail = report.get("max_consecutive_failures", 3)
    lines = [
        f"# 降临零损耗试阵矩阵对比报告：{report.get('scenario', 'advent_trial_matrix')}",
        "",
        f"- **难度**：`{report.get('diff', '-')}`（{report.get('diff_zh', '-')}） | **目标阶段**：`{report.get('target_phase', '-')}`",
        (
            f"- **执行模式**：`{report.get('mode', 'execute')}` | "
            f"**零拆装断言**：`{report.get('zero_gear_swap_asserted', True)}` | "
            f"**零买体力守卫**：`{guard_val}`"
        ),
        f"- **连败熔断**：`{breaker_zh}`（连败 `{consec}/{max_fail}`）",
        "",
        "## 候选阵容横向对比（按推进深度与存活时长排序）",
        "",
        "| 排名 | 候选方案 | 目标阶段 | 进入阶段 | Boss 最低血量% | 存活时长(s) | 是否通关 | 团灭原因 | 结果状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in ranked:
        hp_str = f"{row['min_boss_hp_pct']:.1f}%" if row.get("min_boss_hp_pct") is not None else "-"
        cleared_str = "是" if row.get("cleared") else "否"
        lines.append(
            f"| {row.get('rank', '-')} | {row.get('name', row.get('candidate_id', '-'))} | "
            f"{row.get('target_phase', '-')} | {row.get('reached_phase') or '-'} | "
            f"{hp_str} | {row.get('survival_s', 0)} | {cleared_str} | "
            f"{row.get('wipe_reason', 'unknown')} | {row.get('outcome', '-')} |"
        )
    if skipped:
        lines.extend([
            "",
            "## 熔断跳过方案",
            "",
            ", ".join(f"`{cid}`" for cid in skipped),
        ])
    lines.append("")
    return "\n".join(lines)


# ============================================================================
# Layer A + B 状态机执行器（AdventRunner）
# ============================================================================

class AdventRunner:
    """《第七史诗》降临本通用原语与声明式编队/战斗监控执行器。"""

    def __init__(
        self,
        driver: AdventDriverProtocol | None,
        *,
        dry_run: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        progress_cb: Callable[[str], None] | None = None,
    ) -> None:
        self.driver = driver
        self.dry_run = bool(dry_run)
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._progress_cb = progress_cb
        self.action_log: list[dict[str, Any]] = []

    def _emit(self, msg: str) -> None:
        if self._progress_cb is not None:
            self._progress_cb(msg)

    def _require_live(self, op_name: str) -> AdventDriverProtocol:
        if self.dry_run:
            raise AdventSafetyError(
                "DRY_RUN_VIOLATION",
                f"--dry-run 模式下禁止执行实机动作: {op_name}",
            )
        if self.driver is None:
            raise AdventSafetyError("DRIVER_MISSING", f"执行 {op_name} 需要有效 driver")
        return self.driver

    def _safe_tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        drv = self._require_live(f"tap({label or xy})")
        drv.tap(xy, wait_s=wait_s, label=label)
        self.action_log.append({
            "action": "tap",
            "label": label,
            "xy": [int(xy[0]), int(xy[1])],
            "wait_s": float(wait_s),
        })

    def _safe_swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.0,
        label: str = "",
    ) -> None:
        drv = self._require_live(f"swipe({label})")
        drv.swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s, label=label)
        self.action_log.append({
            "action": "swipe",
            "label": label,
            "start_xy": [int(start_xy[0]), int(start_xy[1])],
            "end_xy": [int(end_xy[0]), int(end_xy[1])],
            "duration_ms": int(duration_ms),
            "wait_s": float(wait_s),
        })

    def _safe_back(self, wait_s: float = 1.0, label: str = "keyevent_back") -> None:
        drv = self._require_live(f"keyevent_back({label})")
        drv.keyevent_back(wait_s=wait_s, label=label)
        self.action_log.append({
            "action": "keyevent_back",
            "label": label,
            "wait_s": float(wait_s),
        })

    def _scan_screen(self, crop: tuple[int, int, int, int] | None = None) -> tuple[Any, list[dict[str, Any]], str]:
        drv = self._require_live("scan_screen")
        img = drv.snap()
        boxes = drv.ocr_boxes(img, crop=crop)
        texts = " | ".join(str(b.get("text") or "") for b in boxes)
        return img, boxes, texts

    def _abort_if_stamina_popup(self, texts: str, boxes: Sequence[dict[str, Any]], context: str) -> dict[str, Any]:
        """硬守卫：任何阶段出现行动力不足/叶子/天空石弹窗，安全关闭后立即中止返回。"""
        refill = detect_stamina_refill_popup(texts, boxes)
        if not refill["detected"]:
            return refill
        if refill["safe_close_xy"] is not None:
            self._safe_tap(refill["safe_close_xy"], wait_s=1.0, label=f"stamina_guard_close_{context}")
        else:
            self._safe_back(wait_s=1.0, label=f"stamina_guard_back_{context}")
        self._emit(f"[STAMINA_GUARD] 检测到买体力/消耗叶子或天空石弹窗({refill['matched_keywords']})，已安全关闭并中止")
        return refill

    # --- Layer A-1: 大厅入场清弹窗 ---
    def enter_lobby(self, max_steps: int = 12) -> dict[str, Any]:
        dismissed: list[str] = []
        for step_idx in range(max(1, int(max_steps))):
            _, boxes, texts = self._scan_screen()
            refill = self._abort_if_stamina_popup(texts, boxes, "enter_lobby")
            if refill["detected"]:
                return {"ok": False, "status": "STAMINA_EXHAUSTED_ABORT", "dismissed": dismissed}
            if ("战斗" in texts and "英雄" in texts) or ("支线故事" in texts and "战斗" in texts):
                return {"ok": True, "status": "IN_LOBBY", "steps": step_idx, "dismissed": dismissed}
            if "轻触画面开始" in texts or ("修复资源" in texts and "全球" in texts):
                self._safe_tap(ADVENT_NAV_COORDS["title_tap"], wait_s=5.0, label="title_tap_start")
                dismissed.append("title_screen")
                continue
            hit = find_box(boxes, LOBBY_DISMISS_KEYWORDS)
            if hit is not None:
                self._safe_tap((int(hit["cx"]), int(hit["cy"])), wait_s=1.5, label=f"dismiss_{hit['text']}")
                dismissed.append(str(hit["text"]))
                continue
            self._safe_back(wait_s=1.5, label=f"lobby_back_{step_idx}")
        return {"ok": False, "status": "LOBBY_TIMEOUT", "steps": max_steps, "dismissed": dismissed}

    # --- Layer A-2: 战斗 -> 赛季 -> 降临导航 ---
    def navigate_to_advent(self, *, scroll_season: bool = True) -> dict[str, Any]:
        lobby_res = self.enter_lobby()
        if not lobby_res["ok"]:
            return {"ok": False, "stage": "enter_lobby", **lobby_res}
        self._safe_tap(ADVENT_NAV_COORDS["lobby_battle"], wait_s=2.0, label="lobby_to_battle")
        self._safe_tap(ADVENT_NAV_COORDS["battle_tab_season"], wait_s=1.5, label="battle_tab_season")
        if scroll_season:
            self._safe_swipe(
                ADVENT_NAV_COORDS["season_scroll_start"],
                ADVENT_NAV_COORDS["season_scroll_end"],
                duration_ms=350,
                wait_s=1.2,
                label="battle_season_scroll_right",
            )
        _, boxes, texts = self._scan_screen()
        advent_box = find_box(boxes, ("降临", "Advent"))
        target_xy = (
            (int(advent_box["cx"]), int(advent_box["cy"]))
            if advent_box is not None
            else ADVENT_NAV_COORDS["season_advent_card"]
        )
        self._safe_tap(target_xy, wait_s=2.2, label="season_to_advent")
        _, post_boxes, post_texts = self._scan_screen()
        in_diff = DIFF_SELECT_KEYWORD in re.sub(r"\s+", "", post_texts) or find_box(post_boxes, ("困难", "地狱")) is not None
        return {"ok": in_diff, "status": "AT_ADVENT_DIFF_SELECT" if in_diff else "ADVENT_NAV_UNCONFIRMED"}

    def select_difficulty(self, diff: str) -> dict[str, Any]:
        norm_diff = normalize_diff(diff)
        xy = ADVENT_DIFF_COORDS[norm_diff]
        self._safe_tap(xy, wait_s=2.0, label=f"select_advent_{norm_diff}")
        _, boxes, texts = self._scan_screen()
        refill = self._abort_if_stamina_popup(texts, boxes, f"select_{norm_diff}")
        if refill["detected"]:
            return {"ok": False, "status": "STAMINA_EXHAUSTED_ABORT", "diff": norm_diff}
        in_prep = find_box(boxes, "战斗开始") is not None
        return {
            "ok": in_prep,
            "status": "AT_PREP" if in_prep else "NO_START_BTN",
            "diff": norm_diff,
            "diff_xy": list(xy),
        }

    # --- Layer A-3: 宠物配置（88,639 -> 同行 482,616）与托管战斗 ---
    def configure_pet(self, *, open_delegated: bool = False) -> dict[str, Any]:
        self._safe_tap(ADVENT_PREP_COORDS["pet_config"], wait_s=1.5, label="open_pet_select")
        _, boxes, _ = self._scan_screen()
        accompany_box = find_box(boxes, "同行")
        accompany_xy = (
            (int(accompany_box["cx"]), int(accompany_box["cy"]))
            if accompany_box is not None
            else ADVENT_PREP_COORDS["pet_accompany"]
        )
        self._safe_tap(accompany_xy, wait_s=1.2, label="pet_confirm_accompany")
        if open_delegated:
            self._safe_tap(ADVENT_PREP_COORDS["delegated_battle"], wait_s=1.5, label="open_delegated_battle")
        return {
            "ok": True,
            "pet_config_xy": list(ADVENT_PREP_COORDS["pet_config"]),
            "accompany_xy": list(accompany_xy),
            "delegated_opened": bool(open_delegated),
        }

    # --- Layer A-4: 详情页自愈、战力读数与属性+职业双筛选 ---
    def open_team_manage(self) -> dict[str, Any]:
        self._safe_tap(ADVENT_PREP_COORDS["team_manage"], wait_s=1.6, label="open_team_manage")
        return {"ok": True, "xy": list(ADVENT_PREP_COORDS["team_manage"])}

    def ensure_in_team_manage(self, max_retries: int = 3) -> dict[str, Any]:
        """详情页自愈：若右下角检测到「传送英雄」，自动执行 keyevent 4 退回编队界面。"""
        drv = self._require_live("ensure_in_team_manage")
        healed_count = 0
        guard_roi = ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        for _ in range(max(1, int(max_retries))):
            img = drv.snap()
            txt = drv.ocr_line(guard_roi, img=img)
            if is_hero_detail_page(txt):
                healed_count += 1
                self._emit(f"[HEAL] 检测到英雄详情页({txt!r})，执行 keyevent 4 返回编队")
                self._safe_back(wait_s=1.1, label=f"heal_hero_detail_{healed_count}")
                continue
            return {"ok": True, "healed_count": healed_count}
        return {"ok": False, "healed_count": healed_count, "status": "DETAIL_PAGE_STUCK"}

    def read_team_cps(self, img: Any = None) -> dict[int, int]:
        drv = self._require_live("read_team_cps")
        frame = drv.snap() if img is None else img
        return {t: parse_cp(drv.ocr_line(ADVENT_TEAM_CP_BOXES[t], img=frame)) for t in ADVENT_TEAM_IDS}

    def apply_hero_filter(
        self,
        *,
        attribute: str = "all",
        role: str = "all",
        grade: str = "all",
        sort_level: bool = True,
    ) -> dict[str, Any]:
        """属性+职业双筛选（先点全部复位防二次反选，通常 0 翻页直接命中目标英雄）。"""
        norm_attr = normalize_attribute(attribute)
        norm_role = normalize_role(role)
        norm_grade = str(grade or "all").strip()
        if norm_grade not in ADVENT_TEAM_FILTER_COORDS["grades"]:
            raise ValueError(f"非法级别筛选: {norm_grade!r}")

        _, boxes, _ = self._scan_screen()
        if find_box(boxes, ("亲密度", "刻印")) is None:
            self._safe_tap(ADVENT_TEAM_FILTER_COORDS["toggle"], wait_s=0.8, label="open_advent_filter")

        self._safe_tap(ADVENT_TEAM_FILTER_COORDS["attributes"]["all"], wait_s=0.3, label="filter_attr_all")
        if norm_attr != "all":
            self._safe_tap(
                ADVENT_TEAM_FILTER_COORDS["attributes"][norm_attr],
                wait_s=0.3,
                label=f"filter_attr_{norm_attr}",
            )

        self._safe_tap(ADVENT_TEAM_FILTER_COORDS["classes"]["all"], wait_s=0.3, label="filter_role_all")
        if norm_role != "all":
            self._safe_tap(
                ADVENT_TEAM_FILTER_COORDS["classes"][norm_role],
                wait_s=0.3,
                label=f"filter_role_{norm_role}",
            )

        if norm_grade != "all":
            self._safe_tap(ADVENT_TEAM_FILTER_COORDS["grades"]["all"], wait_s=0.3, label="filter_grade_all")
            self._safe_tap(
                ADVENT_TEAM_FILTER_COORDS["grades"][norm_grade],
                wait_s=0.3,
                label=f"filter_grade_{norm_grade}",
            )

        if sort_level:
            self._safe_tap(ADVENT_TEAM_FILTER_COORDS["sort_level"], wait_s=0.3, label="filter_sort_level")

        self._safe_tap(ADVENT_TEAM_FILTER_COORDS["toggle"], wait_s=0.7, label="close_advent_filter")
        return {
            "ok": True,
            "attribute": norm_attr,
            "role": norm_role,
            "grade": norm_grade,
            "sort_level": bool(sort_level),
            "dual_filter": norm_attr != "all" and norm_role != "all",
        }

    def scroll_hero_list_to_top(self, swipes: int = 3) -> None:
        for i in range(max(1, int(swipes))):
            self._safe_swipe(
                ADVENT_TEAM_FILTER_COORDS["list_scroll_top_start"],
                ADVENT_TEAM_FILTER_COORDS["list_scroll_top_end"],
                duration_ms=180,
                wait_s=0.35,
                label=f"scroll_list_top_{i}",
            )

    def swap_team_slots(self, team: int, pos_a: str, pos_b: str) -> dict[str, Any]:
        """同队槽位互换（先点槽位 A，再点同队槽位 B）。"""
        if team not in ADVENT_TEAM_IDS:
            raise ValueError(f"非法队伍编号: {team}")
        na = normalize_slot_pos(pos_a)
        nb = normalize_slot_pos(pos_b)
        xy_a = ADVENT_SLOTS[(team, na)]
        xy_b = ADVENT_SLOTS[(team, nb)]
        self._safe_tap(xy_a, wait_s=0.5, label=f"swap_t{team}_{na}")
        self._safe_tap(xy_b, wait_s=0.7, label=f"swap_t{team}_{nb}")
        return {"ok": True, "team": team, "from": na, "to": nb}

    # --- Layer A-5 & A-6: 黄色 + 防重选 + 详情页自愈 + 战力增量守卫 + 跨队占位检测 ---
    def place_hero_from_row(
        self,
        hero_y: int,
        label: str,
        team: int,
        pos: str,
        *,
        min_cp_delta: int = 1,
    ) -> dict[str, Any]:
        """将当前可见列表行 hero_y 处的英雄编入 (team, pos)，含防重选、自愈与战力增量守卫。"""
        drv = self._require_live("place_hero_from_row")
        norm_pos = normalize_slot_pos(pos)
        heal_pre = self.ensure_in_team_manage()
        if not heal_pre["ok"]:
            return {"ok": False, "status": "DETAIL_PAGE_STUCK", "hero": label, "team": team, "pos": norm_pos}

        safe_max = int(ADVENT_TEAM_FILTER_COORDS["right_list_safe_y_max"])
        if int(hero_y) > safe_max:
            self._safe_swipe(
                ADVENT_TEAM_FILTER_COORDS["list_nudge_start"],
                ADVENT_TEAM_FILTER_COORDS["list_nudge_end"],
                duration_ms=280,
                wait_s=0.6,
                label=f"nudge_{label}",
            )
            return {"ok": False, "status": "NUDGED_RESCAN", "hero": label, "team": team, "pos": norm_pos}

        img = drv.snap()
        plus = find_yellow_plus(img)
        reselect_skipped = False
        if should_skip_card_reselect(plus, int(hero_y)):
            reselect_skipped = True
        else:
            self._safe_tap(
                (int(ADVENT_TEAM_FILTER_COORDS["right_list_card_x"]), int(hero_y)),
                wait_s=0.7,
                label=f"select_{label}",
            )
            heal_post = self.ensure_in_team_manage()
            if not heal_post["ok"]:
                return {"ok": False, "status": "DETAIL_PAGE_STUCK", "hero": label, "team": team, "pos": norm_pos}
            img = drv.snap()
            plus = find_yellow_plus(img)

        if plus is None:
            return {
                "ok": False,
                "status": "NO_YELLOW_PLUS",
                "hero": label,
                "team": team,
                "pos": norm_pos,
                "reselect_skipped": reselect_skipped,
            }

        cp_before = self.read_team_cps(img)[team]
        plus_x = int(plus[0]) + int(ADVENT_TEAM_FILTER_COORDS["yellow_plus_x_offset"])
        plus_y = int(plus[1])
        self._safe_tap((plus_x, plus_y), wait_s=0.5, label=f"plus_{label}")

        sx, sy = ADVENT_SLOTS[(team, norm_pos)]
        self._safe_tap((sx, sy), wait_s=0.8, label=f"place_{label}_t{team}_{norm_pos}")

        after_img, after_boxes, after_texts = self._scan_screen()
        cp_after = self.read_team_cps(after_img)[team]
        delta = cp_after - cp_before
        has_conflict_toast = any(kw in re.sub(r"\s+", "", after_texts) for kw in CROSS_TEAM_CONFLICT_KEYWORDS)
        cp_changed = abs(delta) >= max(1, int(min_cp_delta))

        if has_conflict_toast or not cp_changed:
            hint = (
                f"编入 {label} -> T{team}.{norm_pos} 未检测到有效战力变化（{cp_before:,} -> {cp_after:,}）。"
                f"若该英雄已在其他队伍占位，请先在原队伍用其他英雄覆盖替换释放，再编入 T{team}.{norm_pos}。"
            )
            self._emit(f"[CROSS_TEAM_HINT] {hint}")
            return {
                "ok": False,
                "status": "CROSS_TEAM_OCCUPIED_OR_NO_CHANGE",
                "cross_team_occupied": True,
                "hint": hint,
                "hero": label,
                "team": team,
                "pos": norm_pos,
                "slot_xy": [sx, sy],
                "cp_before": cp_before,
                "cp_after": cp_after,
                "delta": delta,
                "reselect_skipped": reselect_skipped,
            }

        self._emit(
            f"[PLACED] {label} -> T{team}.{norm_pos} | CP {cp_before:,} -> {cp_after:,} ({delta:+,})"
        )
        return {
            "ok": True,
            "status": "PLACED",
            "hero": label,
            "team": team,
            "pos": norm_pos,
            "slot_xy": [sx, sy],
            "cp_before": cp_before,
            "cp_after": cp_after,
            "delta": delta,
            "reselect_skipped": reselect_skipped,
            "healed_count": heal_pre["healed_count"],
        }

    def place_hero_spec(
        self,
        slot_spec: dict[str, Any],
        *,
        max_pages: int = 6,
        min_cp_delta: int = 1,
    ) -> dict[str, Any]:
        """按声明式槽位配置执行属性+职业双筛选 -> 列表扫描（双筛选默认 0 翻页）-> 上阵与 CP 守卫。"""
        name = str(slot_spec["name"])
        aliases = list(slot_spec.get("aliases") or [])
        team = int(slot_spec["team"])
        pos = normalize_slot_pos(str(slot_spec["pos"]))
        attr = normalize_attribute(str(slot_spec.get("attribute") or "all"))
        role = normalize_role(str(slot_spec.get("role") or "all"))
        grade = str(slot_spec.get("grade") or "all")

        self.ensure_in_team_manage()
        if attr != "all" or role != "all" or grade != "all":
            self.apply_hero_filter(attribute=attr, role=role, grade=grade, sort_level=True)

        dual_filter = attr != "all" and role != "all"
        eff_pages = 2 if dual_filter else max(1, int(max_pages))
        list_roi = ADVENT_TEAM_FILTER_COORDS["right_list_roi"]
        y_min = int(ADVENT_TEAM_FILTER_COORDS["right_list_safe_y_min"])

        for page in range(eff_pages):
            for _attempt in range(2):
                _, boxes, _ = self._scan_screen(crop=list_roi)
                hit = next(
                    (
                        b for b in boxes
                        if match_hero_name(str(b.get("text") or ""), name, aliases)
                        and int(b.get("cy", 0)) >= y_min
                    ),
                    None,
                )
                if hit is None:
                    break
                res = self.place_hero_from_row(
                    int(hit["cy"]),
                    name,
                    team,
                    pos,
                    min_cp_delta=min_cp_delta,
                )
                if res.get("status") == "NUDGED_RESCAN":
                    continue
                res["pages_scrolled"] = page
                return res
            if page + 1 < eff_pages:
                self._safe_swipe(
                    ADVENT_TEAM_FILTER_COORDS["list_scroll_down_start"],
                    ADVENT_TEAM_FILTER_COORDS["list_scroll_down_end"],
                    duration_ms=320,
                    wait_s=0.7,
                    label=f"scroll_list_{name}_{page}",
                )

        return {
            "ok": False,
            "status": "HERO_NOT_FOUND",
            "hero": name,
            "team": team,
            "pos": pos,
            "pages_scrolled": eff_pages - 1,
        }

    # --- Layer A-7: 备战页 / 战斗中 ? 攻掠首领读取 ---
    def read_boss_guide(self, *, in_battle: bool = False, scroll_pages: int = 2) -> dict[str, Any]:
        trigger_xy = (
            ADVENT_BATTLE_COORDS["battle_help_icon"]
            if in_battle
            else ADVENT_PREP_COORDS["boss_guide"]
        )
        self._safe_tap(trigger_xy, wait_s=1.5, label="open_battle_help" if in_battle else "open_boss_guide")
        pages: list[str] = []
        for idx in range(max(1, int(scroll_pages) + 1)):
            _, _, texts = self._scan_screen()
            pages.append(texts)
            if idx < int(scroll_pages):
                self._safe_swipe(
                    ADVENT_PREP_COORDS["guide_scroll_start"],
                    ADVENT_PREP_COORDS["guide_scroll_end"],
                    duration_ms=350,
                    wait_s=0.9,
                    label=f"boss_guide_scroll_{idx + 1}",
                )
        _, close_boxes, _ = self._scan_screen()
        close_btn = find_box(close_boxes, ("点击关闭", "关闭"))
        if close_btn is not None:
            self._safe_tap((int(close_btn["cx"]), int(close_btn["cy"])), wait_s=0.8, label="close_boss_guide")
        else:
            self._safe_back(wait_s=0.8, label="close_boss_guide_back")
        return {
            "ok": True,
            "in_battle": bool(in_battle),
            "trigger_xy": list(trigger_xy),
            "pages": pages,
        }

    # --- Layer A-8: 零损耗安全撤退 ---
    def safe_retreat(self, max_attempts: int = 3) -> dict[str, Any]:
        for attempt in range(max(1, int(max_attempts))):
            _, boxes, texts = self._scan_screen()
            clean = re.sub(r"\s+", "", texts)
            if any(k in clean for k in (DIFF_SELECT_KEYWORD, "战斗开始", "离开", "FAILED", "CLEAR")):
                return {"ok": True, "status": "ALREADY_OUT_OF_BATTLE", "attempts": attempt}

            self._safe_tap(ADVENT_BATTLE_COORDS["pause_btn"], wait_s=1.2, label="pause_for_retreat")
            _, pause_boxes, _ = self._scan_screen()
            gb = find_box(pause_boxes, "放弃战斗")
            if gb is not None:
                self._safe_tap((int(gb["cx"]), int(gb["cy"])), wait_s=1.2, label="tap_give_up")
                _, confirm_boxes, _ = self._scan_screen()
                ok_btn = find_box(confirm_boxes, ("结束", "确认"))
                confirm_xy = (
                    (int(ok_btn["cx"]), int(ok_btn["cy"]))
                    if ok_btn is not None
                    else ADVENT_BATTLE_COORDS["confirm_end_btn"]
                )
                self._safe_tap(confirm_xy, wait_s=2.5, label="confirm_give_up")
                return {"ok": True, "status": "RETREATED", "attempts": attempt + 1}
            self._sleep_fn(1.0)
        return {"ok": False, "status": "RETREAT_FAILED", "attempts": max_attempts}

    # --- Layer A-9: 结算页处理（离开 126,660 / 下一个难度 1180,593） ---
    def settle_battle_result(self, *, action: str = "leave", max_steps: int = 12) -> dict[str, Any]:
        if action not in ("leave", "next_diff", "none"):
            raise ValueError(f"非法结算动作: {action!r}（可选: leave/next_diff/none）")
        if action == "none":
            return {"ok": True, "status": "SETTLE_SKIPPED"}

        for step_idx in range(max(1, int(max_steps))):
            _, boxes, texts = self._scan_screen()
            refill = self._abort_if_stamina_popup(texts, boxes, "settle")
            if refill["detected"]:
                return {"ok": False, "status": "STAMINA_EXHAUSTED_ABORT", "steps": step_idx}

            clean = re.sub(r"\s+", "", texts)
            if action == "next_diff":
                next_box = find_box(boxes, "下一个难度")
                if next_box is not None:
                    self._safe_tap((int(next_box["cx"]), int(next_box["cy"])), wait_s=2.0, label="settle_next_diff")
                    return {"ok": True, "status": "ENTERED_NEXT_DIFF", "steps": step_idx + 1}
                if all(k in clean for k in PREP_KEYWORDS):
                    return {"ok": True, "status": "ENTERED_NEXT_DIFF", "steps": step_idx}

            if DIFF_SELECT_KEYWORD in clean:
                return {"ok": True, "status": "AT_DIFF_SELECT", "steps": step_idx}

            if all(k in clean for k in PREP_KEYWORDS):
                self._safe_tap(ADVENT_NAV_COORDS["back_top_left"], wait_s=1.5, label="prep_back_to_diff")
                continue

            hit = find_box(boxes, ("离开", "确认", "领取", "点击关闭", "关闭", "跳过", "CLEAR"))
            if hit is not None:
                self._safe_tap((int(hit["cx"]), int(hit["cy"])), wait_s=1.8, label=f"settle_{hit['text']}")
            else:
                fallback_xy = (
                    ADVENT_SETTLE_COORDS["next_diff_btn"]
                    if action == "next_diff" and step_idx == 0
                    else ADVENT_SETTLE_COORDS["safe_continue_tap"]
                )
                self._safe_tap(fallback_xy, wait_s=1.8, label=f"settle_fallback_{action}")

        return {"ok": False, "status": "SETTLE_TIMEOUT", "steps": max_steps}

    # --- Layer A-10: 战斗启动与全自动监控 ---
    def monitor_battle(
        self,
        diff: str,
        *,
        max_seconds: int = 720,
        poll_interval_s: float = 3.5,
        heartbeat_interval_s: float = 45.0,
        phase_roster: dict[int, Sequence[str]] | None = None,
        auto_settle: str = "leave",
        start_from_prep: bool = True,
        stop_after_phase: str = "",
    ) -> dict[str, Any]:
        norm_diff = normalize_diff(diff)
        stop_depth = phase_to_depth(normalize_phase_label(stop_after_phase)) if stop_after_phase else 0
        if start_from_prep:
            _, boxes, texts = self._scan_screen()
            refill = self._abort_if_stamina_popup(texts, boxes, f"pre_start_{norm_diff}")
            if refill["detected"]:
                return {"ok": False, "outcome": "STAMINA_EXHAUSTED_ABORT", "diff": norm_diff}
            sb = find_box(boxes, "战斗开始")
            if sb is None:
                return {"ok": False, "outcome": "NO_START_BTN", "diff": norm_diff}
            self._safe_tap((int(sb["cx"]), int(sb["cy"])), wait_s=4.0, label=f"start_{norm_diff}")

        t0 = self._clock_fn()
        outcome = "TIMEOUT"
        last_phase = ""
        phase_events: list[dict[str, Any]] = []
        battle_logs: list[str] = []
        min_boss_hp_pct: float | None = None
        last_hb = -heartbeat_interval_s
        settle_res: dict[str, Any] | None = None

        while (self._clock_fn() - t0) < float(max_seconds):
            _, boxes, texts = self._scan_screen()
            elapsed = int(max(0.0, self._clock_fn() - t0))
            if texts:
                battle_logs.append(texts)
            hp_pct = parse_boss_hp_pct(boxes, texts)
            if hp_pct is not None and (min_boss_hp_pct is None or hp_pct < min_boss_hp_pct):
                min_boss_hp_pct = hp_pct

            verdict = classify_battle_screen(texts, boxes, phase_roster=phase_roster)
            state = verdict["state"]

            if state == "STAMINA_REFILL":
                self._abort_if_stamina_popup(texts, boxes, f"battle_{norm_diff}")
                outcome = "STAMINA_EXHAUSTED_ABORT"
                break

            if state == "SKIP":
                self._safe_tap(verdict["tap_xy"], wait_s=1.5, label=f"skip_{norm_diff}")
                continue

            if state == "VICTORY":
                outcome = "VICTORY"
                min_boss_hp_pct = 0.0
                self._emit(f"[{elapsed}s] 降临[{ADVENT_DIFF_ZH[norm_diff]}] 胜利 CLEAR")
                settle_res = self.settle_battle_result(action=auto_settle)
                break

            if state == "DEFEAT":
                outcome = "DEFEAT"
                self._emit(f"[{elapsed}s] 降临[{ADVENT_DIFF_ZH[norm_diff]}] 失败 FAILED (阶段={last_phase or '?'})")
                settle_action = "leave" if auto_settle == "next_diff" else auto_settle
                settle_res = self.settle_battle_result(action=settle_action)
                break

            phase = str(verdict.get("phase") or "")
            if phase and phase != last_phase:
                last_phase = phase
                phase_events.append({"phase": phase, "elapsed_s": elapsed})
                self._emit(f"[{elapsed}s] 降临[{ADVENT_DIFF_ZH[norm_diff]}] 进入 {phase}")
                if stop_depth > 0 and phase_to_depth(phase) > stop_depth:
                    outcome = "TARGET_PHASE_CLEARED"
                    settle_res = self.safe_retreat()
                    break

            if (elapsed - last_hb) >= heartbeat_interval_s:
                last_hb = float(elapsed)
                self._emit(
                    f"[{elapsed}s] 心跳 phase={last_phase or '?'} hp={verdict.get('hp_tokens') or []}"
                )

            if poll_interval_s > 0:
                self._sleep_fn(poll_interval_s)

        elapsed_total = int(max(0.0, self._clock_fn() - t0))
        return {
            "ok": outcome in ("VICTORY", "TARGET_PHASE_CLEARED"),
            "diff": norm_diff,
            "outcome": outcome,
            "last_phase": last_phase,
            "phase_events": phase_events,
            "min_boss_hp_pct": min_boss_hp_pct,
            "battle_logs": battle_logs,
            "elapsed_s": elapsed_total,
            "settle": settle_res,
        }

    # --- Module 4-1: 首领情报三阶段自动采录（--dump-guide） ---
    def dump_boss_guide(
        self,
        *,
        in_battle: bool = True,
        scroll_pages: int = 1,
        phases: Sequence[str] = ("P1", "P2", "P3"),
        diff: str = "",
        scenario: str = "generic_advent",
        out_report: str = "",
        phase_tab_coords: dict[str, tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        """点击首领攻略 ?(1004,40) 或备战入口，依次切换读取 P1/P2/P3 页签并输出 JSON+Markdown 机制档案。"""
        norm_phases = [normalize_phase_label(p) for p in phases]
        tab_coords = dict(ADVENT_GUIDE_PHASE_TABS)
        if phase_tab_coords:
            for k, xy in phase_tab_coords.items():
                tab_coords[normalize_phase_label(k)] = (int(xy[0]), int(xy[1]))
        trigger_xy = (
            ADVENT_BATTLE_COORDS["battle_help_icon"]
            if in_battle
            else ADVENT_PREP_COORDS["boss_guide"]
        )

        if self.dry_run:
            dry_payload = {
                "schema_version": ADVENT_SCHEMA_VERSION,
                "mode": "dry_run",
                "ok": True,
                "scenario": scenario,
                "diff": diff or "unknown",
                "in_battle": bool(in_battle),
                "trigger_xy": list(trigger_xy),
                "phase_tabs": {p: list(tab_coords[p]) for p in norm_phases},
                "scroll_pages": int(scroll_pages),
                "phases": [
                    {"phase": p, "title": f"{p}（dry-run 待采录）", "tags": [], "mechanics": [], "lines": []}
                    for p in norm_phases
                ],
                "actions_executed": 0,
            }
            md = render_boss_guide_markdown(dry_payload)
            dry_payload["markdown"] = md
            dry_payload["report_files"] = write_report_pair(out_report, dry_payload, md)
            return dry_payload

        drv = self._require_live("dump_boss_guide")
        env_info = drv.verify_env()
        self._safe_tap(trigger_xy, wait_s=1.2, label="dump_guide_open_help" if in_battle else "dump_guide_open_prep")

        captured_phases: list[dict[str, Any]] = []
        for idx_p, ph in enumerate(norm_phases):
            _, tab_boxes, tab_texts = self._scan_screen()
            refill = self._abort_if_stamina_popup(tab_texts, tab_boxes, f"dump_guide_{ph}")
            if refill["detected"]:
                return {
                    "schema_version": ADVENT_SCHEMA_VERSION,
                    "mode": "execute",
                    "ok": False,
                    "status": "STAMINA_EXHAUSTED_ABORT",
                    "phases": captured_phases,
                    "actions_executed": len(self.action_log),
                }
            hit_tab = find_box(tab_boxes, ADVENT_GUIDE_PHASE_KEYWORDS[ph])
            tab_xy = (int(hit_tab["cx"]), int(hit_tab["cy"])) if hit_tab is not None else tab_coords[ph]
            if idx_p > 0 or hit_tab is not None:
                self._safe_tap(tab_xy, wait_s=0.7, label=f"dump_guide_tab_{ph}")

            raw_pages: list[str] = []
            for s_idx in range(max(1, int(scroll_pages) + 1)):
                _, _, page_txt = self._scan_screen()
                raw_pages.append(page_txt)
                if s_idx < int(scroll_pages):
                    self._safe_swipe(
                        ADVENT_PREP_COORDS["guide_scroll_start"],
                        ADVENT_PREP_COORDS["guide_scroll_end"],
                        duration_ms=320,
                        wait_s=0.6,
                        label=f"dump_guide_scroll_{ph}_{s_idx + 1}",
                    )
            captured_phases.append(parse_boss_guide_phase(ph, raw_pages))

        _, close_boxes, _ = self._scan_screen()
        close_btn = find_box(close_boxes, ("点击关闭", "关闭"))
        if close_btn is not None:
            self._safe_tap((int(close_btn["cx"]), int(close_btn["cy"])), wait_s=0.7, label="dump_guide_close")
        else:
            self._safe_back(wait_s=0.7, label="dump_guide_close_back")

        payload = {
            "schema_version": ADVENT_SCHEMA_VERSION,
            "mode": "execute",
            "ok": True,
            "scenario": scenario,
            "diff": diff or "unknown",
            "in_battle": bool(in_battle),
            "trigger_xy": list(trigger_xy),
            "env": env_info,
            "phases": captured_phases,
            "actions_executed": len(self.action_log),
            "action_log": list(self.action_log),
        }
        md = render_boss_guide_markdown(payload)
        payload["markdown"] = md
        payload["report_files"] = write_report_pair(out_report, payload, md)
        return payload

    # --- Module 4-2: 零损耗试阵矩阵运行器（--trial-matrix） ---
    def run_trial_matrix(
        self,
        matrix_cfg: dict[str, Any],
        *,
        max_failures: int | None = None,
        poll_interval_s: float = 3.5,
        out_report: str = "",
    ) -> dict[str, Any]:
        """按声明式候选阵容矩阵自动换队试打、记录指标、零损耗撤退、连败熔断并输出对比表。"""
        validated = validate_trial_matrix(matrix_cfg, max_failures_override=max_failures)

        if self.dry_run:
            dry_trials = [
                {
                    "rank": idx,
                    "candidate_id": c["id"],
                    "name": c["name"],
                    "target_phase": validated["target_phase"],
                    "reached_phase": "",
                    "phase_depth": 0,
                    "min_boss_hp_pct": None,
                    "survival_s": 0,
                    "cleared": False,
                    "wipe_reason": "unknown",
                    "outcome": "DRY_RUN_PLANNED",
                }
                for idx, c in enumerate(validated["candidates"], start=1)
            ]
            dry_report = {
                "schema_version": ADVENT_SCHEMA_VERSION,
                "mode": "dry_run",
                "ok": True,
                "scenario": validated["scenario"],
                "diff": validated["diff"],
                "diff_zh": validated["diff_zh"],
                "target_phase": validated["target_phase"],
                "per_trial_timeout_s": validated["per_trial_timeout_s"],
                "max_consecutive_failures": validated["max_consecutive_failures"],
                "consecutive_failures": 0,
                "circuit_breaker_triggered": False,
                "zero_gear_swap_asserted": True,
                "zero_stamina_loss_guard": True,
                "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
                "candidates": validated["candidates"],
                "trials": dry_trials,
                "ranked_trials": dry_trials,
                "skipped_candidates": [],
                "actions_executed": 0,
            }
            md = render_trial_matrix_markdown(dry_report)
            dry_report["markdown"] = md
            dry_report["report_files"] = write_report_pair(out_report, dry_report, md)
            return dry_report

        drv = self._require_live("run_trial_matrix")
        env_info = drv.verify_env()
        trials: list[dict[str, Any]] = []
        skipped_candidates: list[str] = []
        consecutive_failures = 0
        circuit_breaker_triggered = False
        stamina_aborted = False
        max_fail_limit = int(validated["max_consecutive_failures"])
        target_phase = validated["target_phase"]
        stop_phase = target_phase if validated["retreat_on_target_phase_clear"] else ""

        for idx_c, cand in enumerate(validated["candidates"]):
            if consecutive_failures >= max_fail_limit:
                circuit_breaker_triggered = True
                skipped_candidates = [c["id"] for c in validated["candidates"][idx_c:]]
                self._emit(
                    f"[CIRCUIT_BREAKER] 连续失败达到 {consecutive_failures}/{max_fail_limit}，熔断跳过 {skipped_candidates}"
                )
                break

            # 每轮开始先扫描当前页：若上一轮结算/撤退后停在难度选择页，先重选难度进备战页再开管理队伍
            _, pre_boxes, pre_texts = self._scan_screen()
            pre_clean = re.sub(r"\s+", "", pre_texts)
            at_diff_select = (
                DIFF_SELECT_KEYWORD in pre_clean
                or (
                    find_box(pre_boxes, ("困难", "地狱", "极狱")) is not None
                    and find_box(pre_boxes, "战斗开始") is None
                )
            )
            if at_diff_select:
                sel_res = self.select_difficulty(validated["diff"])
                if sel_res.get("status") == "STAMINA_EXHAUSTED_ABORT":
                    stamina_aborted = True
                    skipped_candidates = [c["id"] for c in validated["candidates"][idx_c:]]
                    break
                if not sel_res.get("ok"):
                    consecutive_failures += 1
                    trials.append({
                        "candidate_id": cand["id"],
                        "name": cand["name"],
                        "diff": validated["diff"],
                        "target_phase": target_phase,
                        "reached_phase": "",
                        "phase_depth": 0,
                        "min_boss_hp_pct": None,
                        "survival_s": 0,
                        "cleared": False,
                        "outcome": "ENTER_PREP_FAILED",
                        "wipe_reason": "unknown",
                        "retreated_zero_loss": True,
                        "team_cps": {},
                    })
                    continue

            cand_plan = cand["plan"]
            self.open_team_manage()
            placed_ok = True
            failed_slots: list[dict[str, Any]] = []
            for slot in cand_plan["slots"]:
                s_res = self.place_hero_spec(slot)
                if not s_res.get("ok"):
                    placed_ok = False
                    failed_slots.append(s_res)
            team_cps = self.read_team_cps()
            self._safe_tap(ADVENT_NAV_COORDS["back_top_left"], wait_s=1.0, label=f"trial_exit_manage_{cand['id']}")

            if not placed_ok:
                consecutive_failures += 1
                trials.append({
                    "candidate_id": cand["id"],
                    "name": cand["name"],
                    "diff": validated["diff"],
                    "target_phase": target_phase,
                    "reached_phase": "",
                    "phase_depth": 0,
                    "min_boss_hp_pct": None,
                    "survival_s": 0,
                    "cleared": False,
                    "outcome": "TEAM_SETUP_FAILED",
                    "wipe_reason": "unknown",
                    "retreated_zero_loss": True,
                    "team_cps": team_cps,
                    "failed_slots": failed_slots,
                })
                continue

            battle_res = self.monitor_battle(
                validated["diff"],
                max_seconds=validated["per_trial_timeout_s"],
                poll_interval_s=poll_interval_s,
                phase_roster=cand_plan["phase_roster"],
                auto_settle="leave",
                start_from_prep=True,
                stop_after_phase=stop_phase,
            )
            outcome = str(battle_res.get("outcome") or "UNKNOWN")
            retreated_zero_loss = False
            if outcome == "STAMINA_EXHAUSTED_ABORT":
                stamina_aborted = True
                trials.append({
                    "candidate_id": cand["id"],
                    "name": cand["name"],
                    "diff": validated["diff"],
                    "target_phase": target_phase,
                    "reached_phase": str(battle_res.get("last_phase") or ""),
                    "phase_depth": phase_to_depth(str(battle_res.get("last_phase") or "")),
                    "min_boss_hp_pct": battle_res.get("min_boss_hp_pct"),
                    "survival_s": int(battle_res.get("elapsed_s") or 0),
                    "cleared": False,
                    "outcome": outcome,
                    "wipe_reason": "unknown",
                    "retreated_zero_loss": True,
                    "team_cps": team_cps,
                })
                skipped_candidates = [c["id"] for c in validated["candidates"][idx_c + 1:]]
                break

            if outcome == "TIMEOUT":
                ret_res = self.safe_retreat()
                retreated_zero_loss = bool(ret_res.get("ok"))
            elif outcome in ("DEFEAT", "TARGET_PHASE_CLEARED"):
                retreated_zero_loss = True

            reached_phase = str(battle_res.get("last_phase") or "")
            cleared = outcome in ("VICTORY", "TARGET_PHASE_CLEARED")
            wipe_reason = classify_wipe_reason(
                outcome,
                reached_phase=reached_phase,
                target_phase=target_phase,
                min_boss_hp_pct=battle_res.get("min_boss_hp_pct"),
                elapsed_s=int(battle_res.get("elapsed_s") or 0),
                battle_logs=battle_res.get("battle_logs") or (),
            )

            if cleared:
                consecutive_failures = 0
            else:
                consecutive_failures += 1

            trials.append({
                "candidate_id": cand["id"],
                "name": cand["name"],
                "diff": validated["diff"],
                "target_phase": target_phase,
                "reached_phase": reached_phase,
                "phase_depth": phase_to_depth(reached_phase),
                "min_boss_hp_pct": battle_res.get("min_boss_hp_pct"),
                "survival_s": int(battle_res.get("elapsed_s") or 0),
                "cleared": cleared,
                "outcome": outcome,
                "wipe_reason": wipe_reason,
                "retreated_zero_loss": retreated_zero_loss,
                "phase_events": battle_res.get("phase_events") or [],
                "team_cps": team_cps,
            })

        if consecutive_failures >= max_fail_limit:
            circuit_breaker_triggered = True
        ranked = rank_trial_results(trials)
        any_cleared = any(t.get("cleared") for t in trials)
        report = {
            "schema_version": ADVENT_SCHEMA_VERSION,
            "mode": "execute",
            "ok": (not stamina_aborted) and (any_cleared or not circuit_breaker_triggered),
            "scenario": validated["scenario"],
            "diff": validated["diff"],
            "diff_zh": validated["diff_zh"],
            "target_phase": target_phase,
            "per_trial_timeout_s": validated["per_trial_timeout_s"],
            "max_consecutive_failures": max_fail_limit,
            "consecutive_failures": consecutive_failures,
            "circuit_breaker_triggered": circuit_breaker_triggered,
            "stamina_aborted": stamina_aborted,
            "zero_gear_swap_asserted": True,
            "zero_stamina_loss_guard": True,
            "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
            "env": env_info,
            "trials": trials,
            "ranked_trials": ranked,
            "skipped_candidates": skipped_candidates,
            "actions_executed": len(self.action_log),
            "action_log": list(self.action_log),
        }
        md = render_trial_matrix_markdown(report)
        report["markdown"] = md
        report["report_files"] = write_report_pair(out_report, report, md)
        return report

    # --- Layer B: 编排执行入口 ---
    def execute_plan(
        self,
        plan_cfg: dict[str, Any],
        *,
        navigate: bool = False,
        pet: bool = False,
        delegated: bool = False,
        team_setup: bool = False,
        boss_guide: bool = False,
        battle: bool = False,
        retreat: bool = False,
        settle: str = "leave",
        max_seconds: int = 720,
    ) -> dict[str, Any]:
        """按声明式策略执行（默认 dry_run=True 严格 0 点击返回计划；dry_run=False 执行实机操作）。"""
        built = build_execution_plan(
            plan_cfg,
            navigate=navigate,
            pet=pet,
            delegated=delegated,
            team_setup=team_setup,
            boss_guide=boss_guide,
            battle=battle,
            retreat=retreat,
            settle=settle,
            max_seconds=max_seconds,
        )
        if self.dry_run:
            return {
                "schema_version": ADVENT_SCHEMA_VERSION,
                "mode": "dry_run",
                "ok": True,
                "actions_executed": 0,
                **built,
            }

        drv = self._require_live("execute_plan")
        env_info = drv.verify_env()
        validated = built["plan"]
        results: dict[str, Any] = {"env": env_info}
        overall_ok = True

        if retreat:
            r_res = self.safe_retreat()
            results["retreat"] = r_res
            overall_ok = overall_ok and bool(r_res.get("ok"))

        if navigate and overall_ok:
            n_res = self.navigate_to_advent()
            results["navigate"] = n_res
            if n_res.get("ok"):
                d_res = self.select_difficulty(validated["diff"])
                results["select_difficulty"] = d_res
                overall_ok = overall_ok and bool(d_res.get("ok"))
            else:
                overall_ok = False

        if pet and overall_ok:
            p_res = self.configure_pet(open_delegated=delegated)
            results["pet"] = p_res
            overall_ok = overall_ok and bool(p_res.get("ok"))

        if team_setup and overall_ok:
            self.open_team_manage()
            placed: list[dict[str, Any]] = []
            failed: list[dict[str, Any]] = []
            for slot in validated["slots"]:
                s_res = self.place_hero_spec(slot)
                if s_res.get("ok"):
                    placed.append(s_res)
                else:
                    failed.append(s_res)
            cps = self.read_team_cps()
            results["team_setup"] = {
                "ok": len(failed) == 0,
                "placed": placed,
                "failed": failed,
                "team_cps": cps,
                "total_cp": sum(cps.values()),
            }
            overall_ok = overall_ok and (len(failed) == 0)

        if boss_guide and overall_ok:
            g_res = self.read_boss_guide(in_battle=False)
            results["boss_guide"] = g_res
            overall_ok = overall_ok and bool(g_res.get("ok"))

        if battle and overall_ok:
            b_res = self.monitor_battle(
                validated["diff"],
                max_seconds=max_seconds,
                phase_roster=validated["phase_roster"],
                auto_settle=settle,
                start_from_prep=True,
            )
            results["battle"] = b_res
            overall_ok = overall_ok and bool(b_res.get("ok"))

        return {
            "schema_version": ADVENT_SCHEMA_VERSION,
            "mode": "execute",
            "ok": overall_ok,
            "actions_executed": len(self.action_log),
            "plan": validated,
            "results": results,
            "action_log": list(self.action_log),
            "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
            "allow_auto_stamina_refill": False,
        }


def _load_plan_file(plan_path: str) -> dict[str, Any]:
    with open(plan_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("策略 JSON 顶层必须为对象")
    return data


def _write_audit(path: str, payload: dict[str, Any]) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def dump_boss_guide(
    driver: AdventDriverProtocol | None = None,
    *,
    dry_run: bool = True,
    in_battle: bool = True,
    scroll_pages: int = 1,
    phases: Sequence[str] = ("P1", "P2", "P3"),
    diff: str = "",
    scenario: str = "generic_advent",
    out_report: str = "",
) -> dict[str, Any]:
    """模块级快捷入口：自动采录降临首领 P1/P2/P3 机制情报并输出 JSON + Markdown。"""
    runner = AdventRunner(driver, dry_run=dry_run)
    return runner.dump_boss_guide(
        in_battle=in_battle,
        scroll_pages=scroll_pages,
        phases=phases,
        diff=diff,
        scenario=scenario,
        out_report=out_report,
    )


def run_trial_matrix(
    matrix_cfg: dict[str, Any],
    *,
    driver: AdventDriverProtocol | None = None,
    dry_run: bool = True,
    max_failures: int | None = None,
    poll_interval_s: float = 3.5,
    out_report: str = "",
) -> dict[str, Any]:
    """模块级快捷入口：执行降临零损耗试阵矩阵与连败熔断对比分析。"""
    runner = AdventRunner(driver, dry_run=dry_run)
    return runner.run_trial_matrix(
        matrix_cfg,
        max_failures=max_failures,
        poll_interval_s=poll_interval_s,
        out_report=out_report,
    )


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册完整 `advent` 子命令（含 --dump-guide / --trial-matrix / --max-failures / --out-report）。"""
    padv = subparsers.add_parser(
        "advent",
        help="降临本 3队×4选3 编队/导航/宠物托管/战斗监控/首领情报采录与零损耗试阵矩阵（默认 --dry-run）",
    )
    padv.add_argument("--plan", default="", help="声明式降临策略 JSON 文件路径（含难度与 3队×3人阵容）")
    padv.add_argument("--diff", choices=["hard", "hell", "epic_hell"], default="", help="目标难度（hard/hell/epic_hell）")
    padv.add_argument("--team1", default="", help="快捷覆盖 1 队阵容（如 'front:英雄A:ice:knight,back:英雄B'）")
    padv.add_argument("--team2", default="", help="快捷覆盖 2 队阵容")
    padv.add_argument("--team3", default="", help="快捷覆盖 3 队阵容")
    padv.add_argument("--navigate", action="store_true", help="从大厅清弹窗并导航至战斗->赛季->降临")
    padv.add_argument("--pet", action="store_true", help="配置宠物同行（88,639 -> 482,616）")
    padv.add_argument("--delegated", action="store_true", help="配置宠物同行后打开托管战斗（224,679）")
    padv.add_argument("--team-setup", action="store_true", help="执行 3队×4选3 编队与战力 OCR 增量核验")
    padv.add_argument("--boss-guide", action="store_true", help="读取攻掠首领机制说明")
    padv.add_argument("--dump-guide", action="store_true", help="自动切换采录首领 P1/P2/P3 机制并输出 JSON+Markdown 档案")
    padv.add_argument("--trial-matrix", default="", help="零损耗试阵矩阵 JSON 配置文件路径")
    padv.add_argument("--max-failures", type=int, default=None, help="试阵矩阵最大连败熔断次数（覆盖矩阵 JSON）")
    padv.add_argument("--out-report", default="", help="首领情报或试阵矩阵报告输出路径（自动同步生成 .json 与 .md）")
    padv.add_argument("--battle", action="store_true", help="启动战斗并监控至 CLEAR/FAILED（严禁自动买体力）")
    padv.add_argument("--settle", choices=["leave", "next_diff", "none"], default="leave", help="战后结算动作")
    padv.add_argument("--max-seconds", type=int, default=720, help="单场战斗监控超时秒数（默认 720）")
    padv.add_argument("--retreat", action="store_true", help="战斗中零损耗安全撤退（暂停->放弃战斗->结束）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log"):
        padv.add_argument(flag, default="")
    padv.add_argument("--dry-run", action="store_true")
    padv.add_argument("--execute", action="store_true")
    padv.add_argument("--json-out", action="store_true")
    return padv


def run_advent_cli(args: Any) -> int:
    """e7_cli.py advent 子命令入口（默认 --dry-run，显式 --execute 才实机操作）。"""
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    if not audit_log and out_dir:
        ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
        audit_log = os.path.join(out_dir, f"advent_audit_{ts_tag}.json")

    driver: LiveAdventDriver | None = None
    try:
        plan_path = str(getattr(args, "plan", "") or "").strip()
        trial_matrix_path = str(getattr(args, "trial_matrix", "") or "").strip()
        dump_guide_flag = bool(getattr(args, "dump_guide", False))
        max_failures_raw = getattr(args, "max_failures", None)
        max_failures = int(max_failures_raw) if max_failures_raw is not None else None
        out_report = str(getattr(args, "out_report", "") or "").strip()

        plan_cfg: dict[str, Any] = _load_plan_file(plan_path) if plan_path else {}

        diff_arg = str(getattr(args, "diff", "") or "").strip()
        if diff_arg:
            plan_cfg["diff"] = diff_arg
        elif "diff" not in plan_cfg:
            plan_cfg["diff"] = "hard"

        cli_slots: list[dict[str, Any]] = []
        for tid in ADVENT_TEAM_IDS:
            raw_t = str(getattr(args, f"team{tid}", "") or "").strip()
            if raw_t:
                cli_slots.extend(parse_cli_team_arg(tid, raw_t))
        if cli_slots:
            plan_cfg["teams"] = cli_slots

        navigate = bool(getattr(args, "navigate", False))
        pet = bool(getattr(args, "pet", False))
        delegated = bool(getattr(args, "delegated", False))
        team_setup = bool(getattr(args, "team_setup", False))
        boss_guide = bool(getattr(args, "boss_guide", False))
        battle = bool(getattr(args, "battle", False))
        retreat = bool(getattr(args, "retreat", False))
        settle = str(getattr(args, "settle", "leave") or "leave").strip()
        max_seconds = int(getattr(args, "max_seconds", 720) or 720)

        if is_execute:
            inst_raw = getattr(args, "nemu_instance_id", "")
            driver = LiveAdventDriver(
                adb=str(getattr(args, "adb", "") or "").strip(),
                serial=str(getattr(args, "serial", "") or "").strip(),
                nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                nemu_instance_id=int(inst_raw) if str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )

        runner = AdventRunner(
            driver,
            dry_run=not is_execute,
            progress_cb=lambda msg: print(msg, flush=True),
        )
        if trial_matrix_path:
            matrix_cfg = _load_plan_file(trial_matrix_path)
            if diff_arg:
                matrix_cfg["diff"] = diff_arg
            res = runner.run_trial_matrix(
                matrix_cfg,
                max_failures=max_failures,
                out_report=out_report,
            )
            _write_audit(audit_log, res)
            if getattr(args, "json_out", False):
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"[advent:trial-matrix] mode={res['mode']} ok={res['ok']} diff={res['diff']} "
                    f"target={res['target_phase']} trials={len(res.get('trials') or [])} "
                    f"breaker={res.get('circuit_breaker_triggered')}"
                )
            return 0 if res.get("ok") else 1

        if dump_guide_flag:
            res = runner.dump_boss_guide(
                in_battle=not navigate,
                diff=str(plan_cfg.get("diff") or ""),
                scenario=str(plan_cfg.get("scenario") or "generic_advent"),
                out_report=out_report,
            )
            _write_audit(audit_log, res)
            if getattr(args, "json_out", False):
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(
                    f"[advent:dump-guide] mode={res['mode']} ok={res['ok']} "
                    f"phases={len(res.get('phases') or [])} actions={res.get('actions_executed', 0)}"
                )
            return 0 if res.get("ok") else 1

        res = runner.execute_plan(
            plan_cfg,
            navigate=navigate,
            pet=pet,
            delegated=delegated,
            team_setup=team_setup,
            boss_guide=boss_guide,
            battle=battle,
            retreat=retreat,
            settle=settle,
            max_seconds=max_seconds,
        )
        _write_audit(audit_log, res)
        if getattr(args, "json_out", False):
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            pl = res["plan"]
            print(
                f"[advent] mode={res['mode']} ok={res['ok']} diff={pl['diff']}({pl['diff_zh']}) "
                f"heroes={pl['total_heroes']} actions={res['actions_executed']} "
                f"stamina_guard={res['stamina_guard']}"
            )
            for st in res.get("steps") or ():
                print(f"  - [{st['stage']}] {st['desc']}")
            for hint in pl.get("cross_team_release_hints") or ():
                print(f"  ! [跨队占位提示] {hint['hint']}")
        return 0 if res.get("ok") else 1
    except (AdventSafetyError, ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        err = {
            "schema_version": ADVENT_SCHEMA_VERSION,
            "mode": "execute" if is_execute else "dry_run",
            "ok": False,
            "error": str(exc),
            "code": getattr(exc, "code", "INVALID_PLAN"),
            "stamina_guard": "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE",
        }
        _write_audit(audit_log, err)
        if getattr(args, "json_out", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            print(f"[advent] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


run_cli = run_advent_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》降临本自动化与零损耗试阵 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or (raw_argv[0] != "advent" and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["advent", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return run_advent_cli(args)


if __name__ == "__main__":
    sys.exit(main())
