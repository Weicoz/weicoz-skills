#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中远征队像素极速轮转与安全补体模块（v1.16.0，开源零硬编码）。

全面复用 scripts/e7_fast_driver.py（E7FastDriver / FastScreenCapture / PersistentAdbShell /
FastOcrEngine / wait_until）、scripts/fault_tracker.py 与 scripts/e7_recovery.py，实现 0.57ms 像素门禁 + 13ms 微裁 OCR 的极速远征闭环：
1. 纯像素快速状态分类器 classify_screen_pixels（<1ms/帧，兼容 NumPy 与纯 Python 2D list，frame=None 优雅回退）：
   识别主地图、招募空列表/有房间、准备页、体力弹窗、战斗中、结算与黑屏加载，热路径彻底告别 4.3s 全屏 DBNet OCR。
2. 防卡顿数据就绪强门禁 _wait_recruit_list_ready + 单行微裁扫描 scan_recruit_rows_fast：
   切换页签/刷新后严格区分「网络加载中」与「没有招募中的远征队」（绝不误判空列表），空行 0 OCR 直接跳过。
3. 光/暗/水 3 远征 × 阶段 3/2/1 全难度时间优先极速轮转（默认 --fast-rotate）：
   地图私邀优先 -> 同页 3>2>1 全收不跳过 -> 空首领刷新冷却 0 等待直切下只 -> 跨首领多轮循环（--max-empty-cycles 6）。
4. 战斗监控零全屏 OCR + 进战加载网络异常快检：首领绿血条在屏期间 0 次全屏 ocr_boxes() + 0.35s 双帧纯像素 AUTO 校验，
   血条消失时微裁秒识结算直点「远征队列表 (129,660)」；进战加载轮询与战斗监控检出持续网络弹窗立即返回 NETWORK_ERROR_POPUP。
5. 统一异常自动记单与可选断线 3 分钟自动连线守候自愈：实机执行期捕获 ExpeditionSafetyError 自动写 fault_tracker 单（--dry-run 严格 0 写）；
   默认 Fail-Closed 不自动重登（--max-net-recoveries 0），显式开启 --auto-recover / --wait-reconnect 时
   仅对纯网络类 NETWORK_ERROR_POPUP 触发 e7_recovery（支持每 180s 自动连线检测、连通即秒冷重启重登）回到远征主地图续刷，
   完整保留已跑场次、用叶、天空石基线与已打房间去重状态。
6. 完整保留全部硬安全红线：0 大模型读图、天空石永久硬禁（SKYSTONE_DECREASED_ABORT + 顶栏复核）、
   生命之叶双标确认 + 3 重视觉硬锁、once_per_room=True 四重硬锁、被抢杀弹窗、灰态扫荡回退与 --dry-run 严格 0 点击。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Protocol, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_fast_driver as fd
import e7_recovery as er_rec
import fault_tracker as ft

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


EXPEDITION_SCHEMA_VERSION: str = "1.16.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
ALLOW_SKYSTONE_HARD_LOCK: bool = False

DEFAULT_MAX_RUNS: int = 30
DEFAULT_MAX_REFRESHES: int = 8
DEFAULT_FAST_MAX_REFRESHES: int = 1
DEFAULT_REFRESH_WAIT_S: float = 3.0
DEFAULT_CLAIM_INTERVAL: int = 3
DEFAULT_BATTLE_TIMEOUT_S: float = 480.0
DEFAULT_BATTLE_POLL_INTERVAL_S: float = 3.0
DEFAULT_BATTLE_LOAD_TIMEOUT_S: float = 15.0
DEFAULT_TRANSITION_TIMEOUT_S: float = 12.0
DEFAULT_TRANSITION_POLL_S: float = 0.08
DEFAULT_TAP_WAIT_S: float = 0.9
DEFAULT_FAST_TAP_WAIT_S: float = 0.15
DEFAULT_MAX_EMPTY_CYCLES: int = 6
DEFAULT_EMPTY_CYCLE_WAIT_S: float = 2.0
DEFAULT_RECRUIT_READY_TIMEOUT_S: float = 6.0
DEFAULT_MIN_WAIT_POLLS: int = 2
DEFAULT_MAX_LAG_RETRIES: int = 2
DEFAULT_MAX_UNAVAILABLE_RETRIES: int = 5

PIXEL_ROW_LIT_MIN_MEAN: float = 22.0
PIXEL_ROW_EMPTY_MAX_MEAN: float = 15.0
PIXEL_MAP_GREEN_MIN_PX: int = 1000
PIXEL_MAP_MIN_FRAME_MEAN: float = 75.0
PIXEL_PREP_SLOT_BLUE_MIN_PX: int = 300
PIXEL_LEAF_GREEN_HINT_MIN_PX: int = 200
PIXEL_BATTLE_HP_GREEN_MIN_PX: int = 800
PIXEL_BATTLE_HP_GREEN_LOW_PX: int = 400
PIXEL_TAB_GOLD_MIN_PX: int = 60
PIXEL_TAB_GOLD_MARGIN_PX: int = 20

STAMINA_LEFT_YELLOW_MIN_PX: int = 80
STAMINA_RIGHT_YELLOW_MAX_PX: int = 20
STAMINA_LEAF_GREEN_MIN_PX: int = 40
TEAM_SLOT_HIGHLIGHT_MIN_PX: int = 30
TEAM_SLOT_HIGHLIGHT_MARGIN_PX: int = 25
AUTO_BATTLE_ACTIVE_MIN_PX: int = 25
AUTO_BATTLE_SPIN_MIN_DIFF: float = 3.0
AUTO_BATTLE_SPIN_SAMPLE_DELAY_S: float = 0.35

VALID_EXPEDITION_LEVELS: tuple[int, ...] = (1, 2, 3)
VALID_TEAM_SLOTS: tuple[int, ...] = (1, 2, 3, 4, 5)
MAP_SLOT_ORDER: tuple[str, ...] = ("slot_tl", "slot_tr", "slot_bm")
SINGLE_CHAR_ELEMENT_ALIASES: frozenset[str] = frozenset({"光", "水", "暗", "火", "木"})

# 首领规范字典（官方简中名、元素、别名与默认远征队槽位）
EXP_BOSS_CATALOG: dict[str, dict[str, Any]] = {
    "moroi": {
        "id": "moroi",
        "name_zh": "痛苦的追随者莫洛伊",
        "element_zh": "光",
        "default_team": 5,
        "aliases": (
            "moroi",
            "light",
            "光",
            "光远征",
            "痛苦的追随者莫洛伊",
            "痛苦的追随者",
            "莫洛伊",
            "莫落伊",
        ),
    },
    "symaqus": {
        "id": "symaqus",
        "name_zh": "绝望的史托玛库斯",
        "element_zh": "水",
        "default_team": 3,
        "aliases": (
            "symaqus",
            "ice",
            "water",
            "水",
            "水远征",
            "绝望的史托玛库斯",
            "绝望的斯托玛库斯",
            "史托玛库斯",
            "斯托玛库斯",
        ),
    },
    "gigantes": {
        "id": "gigantes",
        "name_zh": "破灭的巨灵",
        "element_zh": "暗",
        "default_team": 4,
        "aliases": (
            "gigantes",
            "dark",
            "暗",
            "暗远征",
            "破灭的巨灵",
            "破灭的互灵",
            "毁灭的吉甘特斯",
            "吉甘特斯",
            "巨灵",
            "破灭的",
        ),
    },
    "pherus": {
        "id": "pherus",
        "name_zh": "凶恶的佩鲁斯",
        "element_zh": "火",
        "default_team": 2,
        "aliases": (
            "pherus",
            "fire",
            "火",
            "火远征",
            "凶恶的佩鲁斯",
            "布鲁塔尔佩鲁斯",
            "佩鲁斯",
        ),
    },
    "lich": {
        "id": "lich",
        "name_zh": "破灭的里奇",
        "element_zh": "木",
        "default_team": 1,
        "aliases": (
            "lich",
            "earth",
            "wind",
            "木",
            "木远征",
            "破灭的里奇",
            "蓝色古木里奇",
            "里奇",
        ),
    },
}

DEFAULT_BOSS_TEAM_MAP: dict[str, int] = {
    boss_id: int(meta["default_team"]) for boss_id, meta in EXP_BOSS_CATALOG.items()
}

# ============================================================================
# 1280x720 国际服简中远征实机标定 UI 坐标（2026-12-09 实屏采集，支持 config 覆写）
# ============================================================================

EXP_MAP_COORDS: dict[str, Any] = {
    "slots": {
        "slot_tl": {
            "tap": (450, 225),
            "name_roi": (380, 155, 595, 235),
            "count_roi": (395, 235, 595, 305),
        },
        "slot_tr": {
            "tap": (950, 225),
            "name_roi": (875, 155, 1095, 235),
            "count_roi": (890, 235, 1095, 305),
        },
        "slot_bm": {
            "tap": (785, 535),
            "name_roi": (725, 455, 945, 535),
            "count_roi": (735, 535, 945, 605),
        },
    },
    "claim_all_btn": (861, 665),
    "my_posters_btn": (1115, 665),
    "boss_guide_btn": (1115, 595),
    "back_btn": (48, 34),
    "claim_confirm_btn": (640, 560),
    "claim_close_btn": (640, 690),
    "claim_modal_btn_roi": (360, 470, 920, 625),
}

EXP_RECRUIT_COORDS: dict[str, Any] = {
    "tab_private": (712, 102),
    "tab_public": (936, 102),
    "tab_ongoing": (1162, 102),
    "refresh_btn": (1177, 156),
    "refresh_cooldown_roi": (1050, 140, 1240, 175),
    "sort_btn": (960, 155),
    "back_btn": (48, 34),
    "row_ys": (250, 365, 480, 595),
    "level_roi_x": (835, 1060),
    "level_roi_dy": (-48, -8),
    "members_roi_x": (1112, 1255),
    "members_roi_dy": (-48, -10),
    "enter_btn_x": 1185,
    "enter_roi_x": (1112, 1255),
    "enter_roi_dy": (-18, 28),
    "list_scroll_start": (880, 580),
    "list_scroll_end": (880, 210),
    "list_scroll_top_start": (880, 220),
    "list_scroll_top_end": (880, 600),
}

EXP_ROOM_COORDS: dict[str, Any] = {
    "sweep_btn": (1000, 660),
    "sweep_roi": (920, 628, 1075, 692),
    "friend_sweep_count_roi": (948, 569, 1260, 599),
    "prep_battle_btn": (1148, 659),
    "back_btn": (48, 34),
    "sweep_confirm_btn": (748, 460),
    "sweep_confirm_roi": (640, 415, 880, 520),
    "sweep_cancel_btn": (532, 460),
}

EXP_PREP_COORDS: dict[str, Any] = {
    "team_slots": {
        1: (68, 102),
        2: (68, 162),
        3: (68, 222),
        4: (68, 282),
        5: (68, 342),
    },
    "team_title_roi": (180, 55, 560, 115),
    "top_skystone_roi": (875, 16, 962, 52),
    "start_battle_btn": (1110, 668),
    "back_btn": (48, 34),
}

# 实屏标定 1280x720「行动力不足」双卡弹窗坐标（左卡=生命之叶 1->80，右卡=天空石 30->60）
EXP_STAMINA_COORDS: dict[str, Any] = {
    "popup_roi": (260, 110, 1020, 610),
    "title_roi": (500, 130, 780, 190),
    "leif_card_tap": (495, 372),
    "leif_card_roi": (380, 305, 610, 440),
    "leif_border_roi": (420, 285, 570, 320),
    "leif_border_bottom_roi": (420, 430, 570, 460),
    "leif_icon_roi": (395, 325, 465, 405),
    "skystone_card_tap": (785, 372),
    "skystone_card_roi": (665, 305, 895, 440),
    "skystone_border_roi": (705, 285, 855, 320),
    "skystone_border_bottom_roi": (705, 430, 855, 460),
    "cancel_btn": (533, 550),
    "cancel_btn_roi": (445, 520, 625, 585),
    "buy_btn": (748, 550),
    "buy_btn_roi": (660, 520, 840, 585),
    "close_btn": (960, 150),
}

EXP_BATTLE_COORDS: dict[str, Any] = {
    "auto_battle_btn": (1126, 36),
    "auto_battle_roi": (1100, 14, 1154, 60),
    "pause_btn": (1240, 36),
}

EXP_SETTLE_COORDS: dict[str, Any] = {
    "list_btn": (129, 660),
    "confirm_btn": (1168, 660),
    "leave_btn": (126, 665),
    "center_tap": (640, 360),
}

# 实机 1280x720 0.57ms 像素快检与 13ms 微裁单行 OCR 区域
EXP_PIXEL_ROIS: dict[str, Any] = {
    "row_lit_x": (1120, 1250),
    "row_lit_dy": (-45, 35),
    "map_green_roi": (1030, 645, 1240, 690),
    "map_btn_roi": (1065, 648, 1215, 682),
    "battle_hp_green_roi": (280, 35, 750, 52),
    "recruit_header_roi": (630, 80, 1020, 124),
    "recruit_empty_roi": (805, 395, 1025, 440),
    "recruit_tab_gold_rois": {
        "private": (580, 78, 800, 126),
        "public": (805, 78, 1028, 126),
        "ongoing": (1032, 78, 1255, 126),
    },
    "fast_level_x": (845, 945),
    "fast_level_dy": (-44, -12),
    "fast_members_x": (1140, 1235),
    "fast_members_dy": (-44, -6),
    "fast_enter_x": (1145, 1230),
    "fast_enter_dy": (-12, 26),
    "fast_discoverer_x": (655, 830),
    "fast_discoverer_dy": (-12, 26),
    "settle_list_roi": (65, 642, 195, 678),
    "settle_title_roi": (535, 160, 745, 220),
    "settle_damage_roi": (550, 355, 730, 415),
}

# ============================================================================
# 安全红线与页面关键词字典
# ============================================================================

SKYSTONE_FORBIDDEN_CONFIG_KEYS: tuple[str, ...] = (
    "allow_skystone",
    "use_skystone",
    "buy_skystone",
    "refill_with_skystone",
    "auto_buy_skystone",
    "allow_skystone_refill",
)

SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS: tuple[str, ...] = (
    "天空石",
    "商城",
    "商店",
    "礼包",
    "充值",
    "付费",
    "购买天空石",
    "消耗天空石",
    "使用天空石",
)

STAMINA_TITLE_KEYWORDS: tuple[str, ...] = (
    "行动力不足",
    "恢复行动力",
    "补充行动力",
    "购买行动力",
)

MAP_EXCLUSIVE_KEYWORDS: tuple[str, ...] = (
    "我的通缉传单",
    "远征队期限",
    "我的传单扫荡",
)

RECRUIT_DRAWER_KEYWORDS: tuple[str, ...] = (
    "非公开招募",
    "公开招募",
    "重新整理",
    "没有招募中的远征队",
)

RECRUIT_EMPTY_KEYWORDS: tuple[str, ...] = (
    "没有招募中的远征队",
)

ROOM_PAGE_KEYWORDS: tuple[str, ...] = (
    "远征队参与现状",
    "参与现状",
    "伤害量现状",
)

PREP_STATIC_IGNORED_PHRASES: tuple[str, ...] = (
    "辅助英雄无法参与",
    "无法使用辅助英雄",
)

ROOM_UNAVAILABLE_KEYWORDS: tuple[str, ...] = (
    "人数已满",
    "已满",
    "已结束",
    "远征队结束",
    "已击退首领",
    "无法再入场",
    "战斗已结束",
    "无法参与",
    "不可入场",
    "无法入场",
    "已参加",
    "已经参与",
    "已经参加",
    "无法再次参与",
    "已解散",
    "已讨伐",
    "超过参与人数",
)

ROW_UNAVAILABLE_KEYWORDS: tuple[str, ...] = (
    "不可入场",
    "无法入场",
    "已满",
    "已结束",
    "参与中",
    "已参与",
    "已参加",
    "战斗中",
    "查看结果",
    "已讨伐",
    "完成",
)

ROW_ENTERABLE_WHITELIST: tuple[str, ...] = (
    "入场",
)

BATTLE_HUD_KEYWORDS: tuple[str, ...] = (
    "AUTO",
    "自动",
    "回合",
    "首领",
    "暂停",
    "X1",
    "X2",
    "技能",
)

NETWORK_ERROR_KEYWORDS: tuple[str, ...] = (
    "网络连接异常",
    "点击重试",
    "与服务器的连接已中断",
    "连接已中断",
    "网络不稳定",
    "无法连接至版本服务器",
    "网络连接失败",
    "重新连接",
    "连接不稳定",
    "网络连接",
    "网络错误",
    "网络异常",
    "断线",
    "服务器连接",
    "通信错误",
    "连接已断开",
    "重试连接",
)
_NETWORK_CODE_RE = re.compile(r"(?i)code\s*[:：]\s*\d+")

SETTLE_STRONG_KEYWORDS: tuple[str, ...] = (
    "远征队列表",
    "战斗结果",
    "狂暴化",
    "讨伐成功",
    "讨伐失败",
    "战斗胜利",
    "战斗失败",
    "远征队结果",
    "点击画面继续",
    "伤害贡献",
    "远征点数",
    "获得奖励",
    "挑战结束",
    "战斗结束",
    "再次挑战",
    "胜利",
    "失败",
    "累计伤害",
    "贡献度",
)

SETTLE_ACTION_KEYWORDS: tuple[str, ...] = (
    "离开",
    "确认",
    "返回",
)

CLAIM_MODAL_KEYWORDS: tuple[str, ...] = (
    "全部领取",
    "远征奖励",
    "获得奖励",
    "已领取",
    "远征结果",
    "领取奖励",
)

SWEEP_DISABLED_KEYWORDS: tuple[str, ...] = (
    "无法扫荡",
    "无最高伤害记录",
    "需要通关记录",
    "未达成",
)

SWEEP_RECORD_KEYWORDS: tuple[str, ...] = (
    "最高伤害",
    "赛季最高",
    "最佳记录",
    "历史最高",
)


class ExpeditionSafetyError(RuntimeError):
    """远征队自动化安全门禁与 Fail-Closed 异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.details = details or {}


class ExpeditionDriverProtocol(Protocol):
    """远征队驱动协议（生产复用 E7FastDriver，离线单测 100% 可注入桩）。"""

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

    def keyevent_back(self, wait_s: float = 0.8, label: str = "") -> None:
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


class LiveExpeditionDriver:
    """实机远征驱动：统一经 E7FastDriver 单次发现 adb/serial/nemu 并复用截屏/持久触控/OCR。"""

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

    def keyevent_back(self, wait_s: float = 0.8, label: str = "") -> None:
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
        if (w, h) != EXPECTED_RESOLUTION:
            raise ExpeditionSafetyError(
                "RESOLUTION_MISMATCH",
                f"当前截屏分辨率为 {w}x{h}，必须为 {EXPECTED_RESOLUTION[0]}x{EXPECTED_RESOLUTION[1]}",
                {"width": w, "height": h, "expected": list(EXPECTED_RESOLUTION)},
            )
        return {
            "resolution": f"{w}x{h}",
            "capture_backend": self.fast.capturer.last_backend,
            "ok": True,
        }

    def force_stop(self, package: str) -> str:
        pkg = er_rec.resolve_android_package(package)
        return self.fast.exec(f"am force-stop {pkg}")

    def launch_app(self, package: str) -> str:
        pkg = er_rec.resolve_android_package(package)
        return self.fast.exec(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1")

    def close(self) -> None:
        self.fast.close()


# ============================================================================
# 纯函数：坐标不变量、视觉像素硬锁、首领别名、策略门禁与 OCR 解析原语
# ============================================================================

def _is_valid_point(pt: Any) -> bool:
    if not isinstance(pt, (tuple, list)) or len(pt) != 2:
        return False
    x, y = int(pt[0]), int(pt[1])
    return 0 <= x < EXPECTED_RESOLUTION[0] and 0 <= y < EXPECTED_RESOLUTION[1]


def _is_valid_roi(roi: Any) -> bool:
    if not isinstance(roi, (tuple, list)) or len(roi) != 4:
        return False
    x1, y1, x2, y2 = int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3])
    return (
        0 <= x1 < x2 <= EXPECTED_RESOLUTION[0]
        and 0 <= y1 < y2 <= EXPECTED_RESOLUTION[1]
    )


def _point_in_roi(cx: int, cy: int, roi: tuple[int, int, int, int]) -> bool:
    return int(roi[0]) <= int(cx) <= int(roi[2]) and int(roi[1]) <= int(cy) <= int(roi[3])


def default_expedition_coords() -> dict[str, Any]:
    """返回完整深拷贝的默认 1280x720 远征坐标表。"""
    return {
        "map": copy.deepcopy(EXP_MAP_COORDS),
        "recruit": copy.deepcopy(EXP_RECRUIT_COORDS),
        "room": copy.deepcopy(EXP_ROOM_COORDS),
        "prep": copy.deepcopy(EXP_PREP_COORDS),
        "stamina": copy.deepcopy(EXP_STAMINA_COORDS),
        "battle": copy.deepcopy(EXP_BATTLE_COORDS),
        "settle": copy.deepcopy(EXP_SETTLE_COORDS),
    }


def verify_expedition_coordinate_invariants(
    coords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """校验 1280x720 远征全量坐标与 ROI 几何不变量。"""
    cfg = coords if coords is not None else default_expedition_coords()
    errors: list[str] = []

    map_c = cfg.get("map", {})
    slots = map_c.get("slots", {})
    for slot_name in MAP_SLOT_ORDER:
        slot = slots.get(slot_name)
        if not isinstance(slot, dict):
            errors.append(f"map.slots.{slot_name} 缺失")
            continue
        if not _is_valid_point(slot.get("tap")):
            errors.append(f"map.slots.{slot_name}.tap 越界: {slot.get('tap')}")
        if not _is_valid_roi(slot.get("name_roi")):
            errors.append(f"map.slots.{slot_name}.name_roi 越界: {slot.get('name_roi')}")
        if not _is_valid_roi(slot.get("count_roi")):
            errors.append(f"map.slots.{slot_name}.count_roi 越界: {slot.get('count_roi')}")
    for key in ("claim_all_btn", "my_posters_btn", "boss_guide_btn", "back_btn", "claim_confirm_btn", "claim_close_btn"):
        if not _is_valid_point(map_c.get(key)):
            errors.append(f"map.{key} 越界: {map_c.get(key)}")
    if not _is_valid_roi(map_c.get("claim_modal_btn_roi")):
        errors.append(f"map.claim_modal_btn_roi 越界: {map_c.get('claim_modal_btn_roi')}")

    rec_c = cfg.get("recruit", {})
    for key in ("tab_private", "tab_public", "tab_ongoing", "refresh_btn", "sort_btn", "back_btn"):
        if not _is_valid_point(rec_c.get(key)):
            errors.append(f"recruit.{key} 越界: {rec_c.get(key)}")
    if not _is_valid_roi(rec_c.get("refresh_cooldown_roi")):
        errors.append(f"recruit.refresh_cooldown_roi 越界: {rec_c.get('refresh_cooldown_roi')}")
    row_ys = rec_c.get("row_ys", ())
    if not isinstance(row_ys, (tuple, list)) or len(row_ys) != 4:
        errors.append(f"recruit.row_ys 须为 4 行中心纵坐标: {row_ys}")
    else:
        for idx, y in enumerate(row_ys):
            lv_roi = build_recruit_row_level_roi(int(y), rec_c)
            mb_roi = build_recruit_row_members_roi(int(y), rec_c)
            eb_pt = (int(rec_c["enter_btn_x"]), int(y))
            if not _is_valid_roi(lv_roi):
                errors.append(f"recruit.row[{idx}].level_roi 越界: {lv_roi}")
            if not _is_valid_roi(mb_roi):
                errors.append(f"recruit.row[{idx}].members_roi 越界: {mb_roi}")
            if not _is_valid_point(eb_pt):
                errors.append(f"recruit.row[{idx}].enter_btn 越界: {eb_pt}")

    room_c = cfg.get("room", {})
    for key in ("sweep_btn", "prep_battle_btn", "back_btn", "sweep_confirm_btn", "sweep_cancel_btn"):
        if not _is_valid_point(room_c.get(key)):
            errors.append(f"room.{key} 越界: {room_c.get(key)}")
    for rkey in ("sweep_roi", "sweep_confirm_roi", "friend_sweep_count_roi"):
        if not _is_valid_roi(room_c.get(rkey)):
            errors.append(f"room.{rkey} 越界: {room_c.get(rkey)}")

    prep_c = cfg.get("prep", {})
    team_slots = prep_c.get("team_slots", {})
    for tid in VALID_TEAM_SLOTS:
        if not _is_valid_point(team_slots.get(tid)):
            errors.append(f"prep.team_slots[{tid}] 越界: {team_slots.get(tid)}")
    if not _is_valid_point(prep_c.get("start_battle_btn")):
        errors.append(f"prep.start_battle_btn 越界: {prep_c.get('start_battle_btn')}")
    for rkey in ("team_title_roi", "top_skystone_roi"):
        if not _is_valid_roi(prep_c.get(rkey)):
            errors.append(f"prep.{rkey} 越界: {prep_c.get(rkey)}")

    stam_c = cfg.get("stamina", {})
    for rkey in (
        "popup_roi",
        "title_roi",
        "leif_card_roi",
        "leif_border_roi",
        "leif_border_bottom_roi",
        "leif_icon_roi",
        "skystone_card_roi",
        "skystone_border_roi",
        "skystone_border_bottom_roi",
        "cancel_btn_roi",
        "buy_btn_roi",
    ):
        if not _is_valid_roi(stam_c.get(rkey)):
            errors.append(f"stamina.{rkey} 越界: {stam_c.get(rkey)}")
    for pkey in ("leif_card_tap", "skystone_card_tap", "cancel_btn", "buy_btn", "close_btn"):
        if not _is_valid_point(stam_c.get(pkey)):
            errors.append(f"stamina.{pkey} 越界: {stam_c.get(pkey)}")

    battle_c = cfg.get("battle", {})
    if not _is_valid_point(battle_c.get("auto_battle_btn")):
        errors.append(f"battle.auto_battle_btn 越界: {battle_c.get('auto_battle_btn')}")
    if not _is_valid_roi(battle_c.get("auto_battle_roi")):
        errors.append(f"battle.auto_battle_roi 越界: {battle_c.get('auto_battle_roi')}")

    settle_c = cfg.get("settle", {})
    for key in ("list_btn", "confirm_btn", "leave_btn", "center_tap"):
        if not _is_valid_point(settle_c.get(key)):
            errors.append(f"settle.{key} 越界: {settle_c.get(key)}")

    for rkey in (
        "map_green_roi",
        "map_btn_roi",
        "battle_hp_green_roi",
        "recruit_header_roi",
        "recruit_empty_roi",
        "settle_list_roi",
        "settle_title_roi",
        "settle_damage_roi",
    ):
        if not _is_valid_roi(EXP_PIXEL_ROIS.get(rkey)):
            errors.append(f"pixel.{rkey} 越界: {EXP_PIXEL_ROIS.get(rkey)}")
    for tab_k, tab_roi in EXP_PIXEL_ROIS["recruit_tab_gold_rois"].items():
        if not _is_valid_roi(tab_roi):
            errors.append(f"pixel.recruit_tab_gold_rois.{tab_k} 越界: {tab_roi}")
    if isinstance(row_ys, (tuple, list)) and len(row_ys) == 4:
        for idx, y in enumerate(row_ys):
            for name, roi in (
                ("row_lit_roi", build_recruit_row_lit_roi(int(y))),
                ("fast_level_roi", build_fast_recruit_level_roi(int(y))),
                ("fast_members_roi", build_fast_recruit_members_roi(int(y))),
                ("fast_enter_roi", build_fast_recruit_enter_roi(int(y))),
                ("fast_discoverer_roi", build_fast_recruit_discoverer_roi(int(y))),
            ):
                if not _is_valid_roi(roi):
                    errors.append(f"pixel.row[{idx}].{name} 越界: {roi}")

    return {"ok": len(errors) == 0, "errors": errors}


def resolve_expedition_coords(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并用户 coord_overrides 并强制执行 1280x720 边界不变量检查。"""
    merged = default_expedition_coords()
    if overrides:
        if not isinstance(overrides, dict):
            raise ValueError("coord_overrides 必须为字典对象")
        for section, payload in overrides.items():
            if section not in merged or not isinstance(payload, dict):
                raise ValueError(f"coord_overrides 包含未知或非法分组: {section}")
            for key, val in payload.items():
                if section == "prep" and key == "team_slots" and isinstance(val, dict):
                    for k_slot, pt in val.items():
                        merged["prep"]["team_slots"][int(k_slot)] = (int(pt[0]), int(pt[1]))
                elif section == "map" and key == "slots" and isinstance(val, dict):
                    for slot_name, slot_cfg in val.items():
                        if slot_name not in merged["map"]["slots"] or not isinstance(slot_cfg, dict):
                            raise ValueError(f"非法 map.slots 覆盖项: {slot_name}")
                        for sk, sv in slot_cfg.items():
                            merged["map"]["slots"][slot_name][sk] = tuple(int(x) for x in sv)
                elif isinstance(val, (list, tuple)):
                    merged[section][key] = tuple(int(x) for x in val)
                else:
                    merged[section][key] = val
    inv = verify_expedition_coordinate_invariants(merged)
    if not inv["ok"]:
        raise ValueError("坐标覆写越界: " + "; ".join(inv["errors"]))
    return merged


def build_recruit_row_level_roi(y: int, recruit_coords: dict[str, Any] | None = None) -> tuple[int, int, int, int]:
    rc = recruit_coords or EXP_RECRUIT_COORDS
    x1, x2 = int(rc["level_roi_x"][0]), int(rc["level_roi_x"][1])
    dy1, dy2 = int(rc["level_roi_dy"][0]), int(rc["level_roi_dy"][1])
    return (x1, int(y) + dy1, x2, int(y) + dy2)


def build_recruit_row_members_roi(y: int, recruit_coords: dict[str, Any] | None = None) -> tuple[int, int, int, int]:
    rc = recruit_coords or EXP_RECRUIT_COORDS
    x1, x2 = int(rc["members_roi_x"][0]), int(rc["members_roi_x"][1])
    dy1, dy2 = int(rc["members_roi_dy"][0]), int(rc["members_roi_dy"][1])
    return (x1, int(y) + dy1, x2, int(y) + dy2)


def build_recruit_row_enter_roi(y: int, recruit_coords: dict[str, Any] | None = None) -> tuple[int, int, int, int]:
    rc = recruit_coords or EXP_RECRUIT_COORDS
    x1, x2 = int(rc["enter_roi_x"][0]), int(rc["enter_roi_x"][1])
    dy1, dy2 = int(rc["enter_roi_dy"][0]), int(rc["enter_roi_dy"][1])
    return (x1, int(y) + dy1, x2, int(y) + dy2)


def build_recruit_row_lit_roi(y: int) -> tuple[int, int, int, int]:
    """构建招募行亮起像素检测微区（row 0 y=250 -> (1120, 205, 1250, 285)）。"""
    x1, x2 = EXP_PIXEL_ROIS["row_lit_x"]
    dy1, dy2 = EXP_PIXEL_ROIS["row_lit_dy"]
    return (int(x1), max(0, int(y) + int(dy1)), int(x2), min(EXPECTED_RESOLUTION[1], int(y) + int(dy2)))


def build_fast_recruit_level_roi(y: int) -> tuple[int, int, int, int]:
    x1, x2 = EXP_PIXEL_ROIS["fast_level_x"]
    dy1, dy2 = EXP_PIXEL_ROIS["fast_level_dy"]
    return (int(x1), int(y) + int(dy1), int(x2), int(y) + int(dy2))


def build_fast_recruit_members_roi(y: int) -> tuple[int, int, int, int]:
    x1, x2 = EXP_PIXEL_ROIS["fast_members_x"]
    dy1, dy2 = EXP_PIXEL_ROIS["fast_members_dy"]
    return (int(x1), int(y) + int(dy1), int(x2), int(y) + int(dy2))


def build_fast_recruit_enter_roi(y: int) -> tuple[int, int, int, int]:
    x1, x2 = EXP_PIXEL_ROIS["fast_enter_x"]
    dy1, dy2 = EXP_PIXEL_ROIS["fast_enter_dy"]
    return (int(x1), int(y) + int(dy1), int(x2), int(y) + int(dy2))


def build_fast_recruit_discoverer_roi(y: int) -> tuple[int, int, int, int]:
    x1, x2 = EXP_PIXEL_ROIS["fast_discoverer_x"]
    dy1, dy2 = EXP_PIXEL_ROIS["fast_discoverer_dy"]
    return (int(x1), int(y) + int(dy1), int(x2), int(y) + int(dy2))


def normalize_boss_id(raw: str) -> str:
    """将首领英文 ID、官方简中名或实机 OCR 别名归一化为 boss_id（最长别名优先，单字属性仅精确匹配）。"""
    txt = re.sub(r"[\s·•:：\-_（）()]+", "", str(raw or "")).strip().lower()
    if not txt:
        return ""
    for boss_id in EXP_BOSS_CATALOG:
        if txt == boss_id:
            return boss_id
    # 先做精确匹配，再按别名长度降序做子串匹配（防止「破灭的」抢先吞掉「破灭的里奇」）
    candidates: list[tuple[int, str, str]] = []
    for boss_id, meta in EXP_BOSS_CATALOG.items():
        for alias in meta["aliases"]:
            norm_alias = re.sub(r"[\s·•:：\-_（）()]+", "", str(alias)).strip().lower()
            if not norm_alias:
                continue
            if txt == norm_alias:
                return boss_id
            if norm_alias not in SINGLE_CHAR_ELEMENT_ALIASES:
                candidates.append((len(norm_alias), norm_alias, boss_id))
    candidates.sort(key=lambda item: -item[0])
    for _, norm_alias, boss_id in candidates:
        if norm_alias in txt:
            return boss_id
    return ""


def parse_refresh_cooldown_seconds(raw: str) -> float | None:
    """解析招募刷新按钮冷却文字（如 '剩余时间：4秒' / '剩余时间:12秒'），返回剩余秒数。"""
    txt = re.sub(r"\s+", "", str(raw or ""))
    if not txt:
        return None
    m = re.search(r"剩余时间[：:]?(\d+(?:\.\d+)?)秒?", txt)
    if m:
        return float(m.group(1))
    return None


def boss_display_name(boss_id: str) -> str:
    meta = EXP_BOSS_CATALOG.get(boss_id)
    return str(meta["name_zh"]) if meta else boss_id


def parse_boss_filter(raw: str | Sequence[str] | None) -> list[str]:
    """解析 --bosses 参数：'all' 或空返回空列表（代表自动识别地图全部 3 首领），否则返回去重有序列表。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() == "all":
            return []
        tokens = [t.strip() for t in re.split(r"[,，\s]+", cleaned) if t.strip()]
    else:
        tokens = [str(t).strip() for t in raw if str(t).strip()]
    if not tokens or (len(tokens) == 1 and tokens[0].lower() == "all"):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        bid = normalize_boss_id(tok)
        if not bid:
            raise ValueError(f"无法识别的远征首领名称或别名: {tok}")
        if bid not in seen:
            seen.add(bid)
            out.append(bid)
    return out


def parse_levels(raw: str | Sequence[int] | None) -> tuple[int, ...]:
    """解析 --levels 参数（默认 1,2,3），严格限制在 {1, 2, 3}。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return VALID_EXPEDITION_LEVELS
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,，\s]+", raw.strip()) if p.strip()]
    else:
        parts = [str(p).strip() for p in raw if str(p).strip()]
    if not parts:
        raise ValueError("levels 不能为空")
    out: list[int] = []
    for p in parts:
        if not p.isdigit():
            raise ValueError(f"非法远征阶段值: {p}")
        val = int(p)
        if val not in VALID_EXPEDITION_LEVELS:
            raise ValueError(f"远征阶段仅支持 1/2/3，收到: {val}")
        if val not in out:
            out.append(val)
    return tuple(sorted(out))


def parse_team_map(raw: str | dict[str, Any] | None) -> dict[str, int]:
    """解析 --team-map 覆写并合并到默认首领->远征队映射（队伍槽位严格 1..5）。"""
    merged = dict(DEFAULT_BOSS_TEAM_MAP)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return merged

    entries: dict[str, Any] = {}
    if isinstance(raw, dict):
        entries = dict(raw)
    else:
        text = raw.strip()
        if text.startswith("{"):
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("--team-map JSON 必须为对象")
            entries = parsed
        else:
            for item in re.split(r"[,，]+", text):
                tok = item.strip()
                if not tok:
                    continue
                if "=" in tok:
                    k, v = tok.split("=", 1)
                elif ":" in tok:
                    k, v = tok.split(":", 1)
                else:
                    raise ValueError(f"--team-map 格式错误（应为 boss=team）: {tok}")
                entries[k.strip()] = v.strip()

    for raw_k, raw_v in entries.items():
        bid = normalize_boss_id(str(raw_k))
        if not bid:
            raise ValueError(f"--team-map 包含未知首领: {raw_k}")
        if isinstance(raw_v, bool):
            raise ValueError(f"--team-map 队伍槽位不得为布尔值: {raw_k}={raw_v!r}")
        try:
            team_id = int(raw_v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"--team-map 队伍槽位必须为整数 1..5: {raw_k}={raw_v}") from exc
        if team_id not in VALID_TEAM_SLOTS:
            raise ValueError(f"--team-map 队伍槽位越界（仅 1..5）: {raw_k}={team_id}")
        merged[bid] = team_id
    return merged


def parse_team_names(raw: str | dict[str, Any] | None) -> dict[int, str]:
    """解析可选自定义远征队名映射（例如 {5: '光远征'} 或 '5=光远征,3=水远征'）。"""
    out: dict[int, str] = {}
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return out
    entries: dict[str, Any] = {}
    if isinstance(raw, dict):
        entries = {str(k): v for k, v in raw.items()}
    else:
        text = raw.strip()
        if text.startswith("{"):
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("--team-names JSON 必须为对象")
            entries = {str(k): v for k, v in parsed.items()}
        else:
            for item in re.split(r"[,，]+", text):
                tok = item.strip()
                if not tok:
                    continue
                if "=" in tok:
                    k, v = tok.split("=", 1)
                elif ":" in tok:
                    k, v = tok.split(":", 1)
                else:
                    raise ValueError(f"--team-names 格式错误（应为 slot=队名）: {tok}")
                entries[k.strip()] = v.strip()
    for raw_k, raw_v in entries.items():
        if not str(raw_k).strip().isdigit():
            raise ValueError(f"--team-names 槽位必须为 1..5: {raw_k}")
        tid = int(str(raw_k).strip())
        if tid not in VALID_TEAM_SLOTS:
            raise ValueError(f"--team-names 槽位越界（仅 1..5）: {tid}")
        name = str(raw_v or "").strip()
        if name:
            out[tid] = name
    return out


def _parse_strict_int(val: Any, name: str, *, allow_none: bool = False) -> int | None:
    """严格整数转换：拒绝 bool（防止 JSON true/false 绕过整数上限校验）。"""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} 不能为空")
    if isinstance(val, bool):
        raise ExpeditionSafetyError(
            "INVALID_LEIF_LIMIT" if "leif" in name else "INVALID_CONFIG",
            f"{name} 不得为布尔值: {val!r}",
            {"field": name, "value": val},
        )
    if isinstance(val, int):
        return val
    if isinstance(val, str) and re.fullmatch(r"[+-]?\d+", val.strip()):
        return int(val.strip())
    raise ExpeditionSafetyError(
        "INVALID_LEIF_LIMIT" if "leif" in name else "INVALID_CONFIG",
        f"{name} 必须为整数: {val!r}",
        {"field": name, "value": val},
    )


def assert_expedition_safety_policy(
    *,
    max_leifs: Any = 0,
    confirm_max_leifs: Any = None,
    allow_skystone: bool = False,
    raw_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """最高安全门禁校验：天空石永久硬禁 + 生命之叶默认 0 且 >0 强制双标一致授权（严拒 bool）。"""
    if ALLOW_SKYSTONE_HARD_LOCK:
        raise ExpeditionSafetyError("SKYSTONE_POLICY_CORRUPTED", "内部天空石硬锁异常")
    if bool(allow_skystone):
        raise ExpeditionSafetyError(
            "SKYSTONE_FORBIDDEN",
            "天空石补体永久硬禁：无论任何参数均禁止使用天空石购买行动力",
        )
    if isinstance(raw_config, dict):
        for bad_key in SKYSTONE_FORBIDDEN_CONFIG_KEYS:
            if bool(raw_config.get(bad_key)):
                raise ExpeditionSafetyError(
                    "SKYSTONE_FORBIDDEN",
                    f"配置文件包含禁用的天空石参数 {bad_key}=true，已强制拦截",
                    {"forbidden_key": bad_key},
                )

    parsed_max = _parse_strict_int(max_leifs, "max_leifs")
    assert parsed_max is not None
    if parsed_max < 0:
        raise ExpeditionSafetyError("INVALID_LEIF_LIMIT", f"max_leifs 不可为负数: {parsed_max}")

    parsed_confirm = _parse_strict_int(confirm_max_leifs, "confirm_max_leifs", allow_none=True)

    if parsed_max == 0:
        if parsed_confirm is not None and parsed_confirm != 0:
            raise ExpeditionSafetyError(
                "LEIF_CONFIRM_MISMATCH",
                f"max_leifs=0 但 confirm_max_leifs={parsed_confirm} 不一致",
                {"max_leifs": parsed_max, "confirm_max_leifs": parsed_confirm},
            )
        return {
            "allow_skystone": False,
            "skystone_guard": "PERMANENT_HARD_LOCK",
            "max_leifs": 0,
            "confirm_max_leifs": 0,
            "leif_guard": "HARD_LOCKED_ZERO",
        }

    if parsed_confirm is None:
        raise ExpeditionSafetyError(
            "LEIF_SECOND_CHECK_REQUIRED",
            f"启用生命之叶补体（--max-leifs {parsed_max}）必须同时传入相等的 --confirm-max-leifs {parsed_max}",
            {"max_leifs": parsed_max},
        )
    if parsed_confirm != parsed_max:
        raise ExpeditionSafetyError(
            "LEIF_CONFIRM_MISMATCH",
            f"生命之叶双标授权不一致：max_leifs={parsed_max} != confirm_max_leifs={parsed_confirm}",
            {"max_leifs": parsed_max, "confirm_max_leifs": parsed_confirm},
        )
    return {
        "allow_skystone": False,
        "skystone_guard": "PERMANENT_HARD_LOCK",
        "max_leifs": parsed_max,
        "confirm_max_leifs": parsed_confirm,
        "leif_guard": "EXPLICIT_DUAL_CONFIRMED",
    }


def parse_map_count_text(raw: str) -> dict[str, Any]:
    """解析远征主地图首领卡 count_roi 文本（通缉数量或积分进度，仅明确满额时置 is_maxed）。"""
    text = str(raw or "").strip()
    out: dict[str, Any] = {
        "raw": text,
        "poster_count": None,
        "points_current": None,
        "points_max": None,
        "is_maxed": False,
    }
    if not text:
        return out
    norm = re.sub(r"\s+", "", text)
    if any(k in norm for k in ("已完成", "奖励已满", "全部获得", "MAX", "已达成")):
        out["is_maxed"] = True
    ratio_m = re.search(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)", norm)
    if ratio_m:
        cur_v = int(ratio_m.group(1).replace(",", ""))
        max_v = int(ratio_m.group(2).replace(",", ""))
        if max_v >= 1000:
            out["points_current"] = cur_v
            out["points_max"] = max_v
            if cur_v >= max_v:
                out["is_maxed"] = True
        else:
            out["poster_count"] = cur_v
        return out
    num_m = re.search(r"(\d+)", norm)
    if num_m:
        out["poster_count"] = int(num_m.group(1))
    return out


def parse_recruit_level(raw: str) -> int | None:
    """解析招募条目阶段文本（如 '阶段:3' / '阶段 2' / '1阶段' / 'Lv.3'）。"""
    text = str(raw or "").strip()
    if not text:
        return None
    norm = text.replace("：", ":").replace(" ", "")
    patterns = (
        r"阶段[:\-]?([123])",
        r"([123])阶段",
        r"(?:lv\.?|level|tier|stage)([123])",
        r"([123])级",
    )
    for pat in patterns:
        m = re.search(pat, norm, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def parse_recruit_members(raw: str) -> tuple[int, int] | None:
    """解析招募条目人数（如 '(5/8)' / '8/8'），返回 (current, max)。"""
    text = str(raw or "").strip()
    if not text:
        return None
    m = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if not m:
        return None
    cur_v = int(m.group(1))
    max_v = int(m.group(2))
    if max_v <= 0:
        return None
    return (cur_v, max_v)


def is_row_unavailable(level_text: str, members_text: str, enter_text: str = "") -> bool:
    """白名单优先判断招募行是否不可入场：右侧按钮必须含「入场」且不得命中满房/已参加/不可入场等黑名单。"""
    combined = f"{level_text} {members_text} {enter_text}"
    if any(k in combined for k in ROW_UNAVAILABLE_KEYWORDS):
        return True
    parsed_members = parse_recruit_members(members_text)
    if parsed_members is not None and parsed_members[0] >= parsed_members[1]:
        return True
    enter_clean = re.sub(r"\s+", "", str(enter_text or ""))
    if not any(w in enter_clean for w in ROW_ENTERABLE_WHITELIST):
        return True
    return False


def make_candidate_key(row: dict[str, Any]) -> tuple[Any, ...]:
    """生成招募条目的轻量标识，用于在同一列表快照内跳过刚抢满/不可用的行。"""
    return (
        str(row.get("source_tab", "")),
        int(row.get("page", 0)),
        int(row.get("row_index", -1)),
        row.get("level"),
        str(row.get("members_raw", "")).strip(),
    )


def make_room_dedup_key(boss_id: str, level: Any, discoverer: str) -> tuple[str, int, str] | None:
    """生成会话内单房间去重键 (boss_id, level, discoverer)；无 discoverer 时返回 None。"""
    disc = str(discoverer or "").strip()
    if not boss_id or level is None or not disc:
        return None
    return (str(boss_id), int(level), disc)


def select_best_recruit_candidate(
    rows: Sequence[dict[str, Any]],
    *,
    allowed_levels: Sequence[int] = VALID_EXPEDITION_LEVELS,
    prefer_high_level: bool = False,
    exclude_keys: set[tuple[Any, ...]] | None = None,
    source_tab: str = "",
    boss_id: str = "",
    completed_room_keys: set[tuple[str, int, str]] | None = None,
) -> dict[str, Any] | None:
    """从扫描到的招募列表行中筛选并挑选最优可入场房间（自动排除已打过的会话去重键）。"""
    allowed = set(int(lv) for lv in allowed_levels)
    excluded = exclude_keys or set()
    completed_rooms = completed_room_keys or set()
    eligible: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        lv = row.get("level")
        if lv is None or int(lv) not in allowed:
            continue
        if bool(row.get("unavailable", False)):
            continue
        m_cur = row.get("members_current")
        m_max = row.get("members_max")
        if m_cur is not None and m_max is not None and int(m_cur) >= int(m_max):
            continue
        item = dict(row)
        if source_tab and not item.get("source_tab"):
            item["source_tab"] = source_tab
        if make_candidate_key(item) in excluded:
            continue
        dedup_key = make_room_dedup_key(boss_id, lv, str(item.get("discoverer", "")))
        if dedup_key is not None and dedup_key in completed_rooms:
            continue
        item.setdefault("scan_order", idx)
        eligible.append(item)

    if not eligible:
        return None

    if prefer_high_level:
        eligible.sort(
            key=lambda r: (
                -int(r["level"]),
                int(r["members_current"]) if r.get("members_current") is not None else 99,
                int(r.get("page", 0)),
                int(r.get("row_index", r["scan_order"])),
            )
        )
    else:
        eligible.sort(
            key=lambda r: (
                int(r.get("page", 0)),
                int(r.get("row_index", r["scan_order"])),
            )
        )
    return eligible[0]


def join_boxes_text(boxes: Sequence[dict[str, Any]]) -> str:
    return " | ".join(str(b.get("text") or "").strip() for b in boxes if str(b.get("text") or "").strip())


def find_box_by_keywords(
    boxes: Sequence[dict[str, Any]],
    keywords: Sequence[str],
    *,
    min_y: int = 0,
    max_y: int = EXPECTED_RESOLUTION[1],
    min_x: int = 0,
    max_x: int = EXPECTED_RESOLUTION[0],
    exclude_keywords: Sequence[str] = (),
) -> dict[str, Any] | None:
    """在 OCR 框列表中按关键词与坐标区域安全定位目标框。"""
    for box in boxes:
        txt = str(box.get("text") or "").strip()
        if not txt:
            continue
        cx = int(box.get("cx", 0))
        cy = int(box.get("cy", 0))
        if not (min_x <= cx <= max_x and min_y <= cy <= max_y):
            continue
        if exclude_keywords and any(ex in txt for ex in exclude_keywords):
            continue
        if any(k in txt for k in keywords):
            return box
    return None


# ------------------------------------------------------------------
# 视觉像素原语（BGR 格式，兼容 numpy ndarray 与纯 Python 2D 列表）
# ------------------------------------------------------------------

def count_yellow_border_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计指定 ROI 内暖奶油黄/暖金选中边框像素数（覆盖实机 RGB=[240,238,209] 及金色光晕，严拒白/灰/蓝灰）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        mask = (r >= 150) & (g >= 120) & ((r - b) >= 22)
        return int(mask.sum())
    cnt = 0
    for row in crop:
        for px in row:
            b_v, g_v, r_v = int(px[0]), int(px[1]), int(px[2])
            if r_v >= 150 and g_v >= 120 and (r_v - b_v) >= 22:
                cnt += 1
    return cnt


def count_team_slot_active_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计准备战斗页槽位选中高亮像素（实机亮蓝 b>140 且 b-r>20，兼容暖金，严拒白/浅灰文字 |b-r|<=20）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        bright_blue = (b > 140) & ((b - r) > 20)
        warm_gold = (r >= 180) & (g >= 135) & (b <= 110) & ((r - b) >= 75)
        return int((bright_blue | warm_gold).sum())
    cnt = 0
    for row in crop:
        for px in row:
            b_v, g_v, r_v = int(px[0]), int(px[1]), int(px[2])
            if (b_v > 140 and (b_v - r_v) > 20) or (
                r_v >= 180 and g_v >= 135 and b_v <= 110 and (r_v - b_v) >= 75
            ):
                cnt += 1
    return cnt


def count_green_leaf_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计生命之叶图标 ROI 内绿色像素数（g > r + 15 且 g > b + 15）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        mask = (g > r + 15) & (g > b + 15) & (g >= 80)
        return int(mask.sum())
    cnt = 0
    for row in crop:
        for px in row:
            b_v, g_v, r_v = int(px[0]), int(px[1]), int(px[2])
            if g_v > r_v + 15 and g_v > b_v + 15 and g_v >= 80:
                cnt += 1
    return cnt


def _roi_mean_brightness(frame: Any, roi: tuple[int, int, int, int]) -> float:
    """计算指定 ROI 的平均像素亮度（BGR 三通道均值，兼容 NumPy 与纯 Python 2D 列表）。"""
    if frame is None:
        return 0.0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.size == 0:
            return 0.0
        return float(crop.mean())
    total = 0
    count = 0
    for row in crop:
        for px in row:
            total += int(px[0]) + int(px[1]) + int(px[2])
            count += 3
    return (total / count) if count else 0.0


def _count_map_green_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计远征主地图右下绿按钮像素数（(g - r > 15) & (g > 45)）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        return int(((g - r > 15) & (g > 45)).sum())
    cnt = 0
    for row in crop:
        for px in row:
            g_v, r_v = int(px[1]), int(px[2])
            if (g_v - r_v) > 15 and g_v > 45:
                cnt += 1
    return cnt


def _count_battle_hp_green_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计战斗顶栏首领绿血条像素数（(g > 140) & (g - b > 40)）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        return int(((g > 140) & ((g - b) > 40)).sum())
    cnt = 0
    for row in crop:
        for px in row:
            b_v, g_v = int(px[0]), int(px[1])
            if g_v > 140 and (g_v - b_v) > 40:
                cnt += 1
    return cnt


def _count_slot_blue_pixels(frame: Any, roi: tuple[int, int, int, int]) -> int:
    """统计准备战斗页左侧队槽亮蓝像素数（(b > 140) & (b - r > 20)）。"""
    if frame is None:
        return 0
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return 0
        b = crop[:, :, 0].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        return int(((b > 140) & ((b - r) > 20)).sum())
    cnt = 0
    for row in crop:
        for px in row:
            b_v, r_v = int(px[0]), int(px[2])
            if b_v > 140 and (b_v - r_v) > 20:
                cnt += 1
    return cnt


def _estimate_frame_mean(frame: Any) -> float:
    """降采样快速估算整帧亮度均值（用于区分纯黑加载帧，耗时 <0.02ms）。"""
    if frame is None:
        return 0.0
    if np is not None and isinstance(frame, np.ndarray):
        if frame.size == 0:
            return 0.0
        return float(frame[::16, ::16].mean())
    total = 0
    count = 0
    for row in frame[::16]:
        for px in row[::16]:
            total += int(px[0]) + int(px[1]) + int(px[2])
            count += 3
    return (total / count) if count else 0.0


def classify_screen_pixels(
    frame: Any,
    coords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """纯像素快速状态分类器（实测 ~0.57ms/帧，兼容 NumPy 与纯 Python 2D list，frame=None 优雅降级）。

    输出核心像素指标与 state_hint：
    - r0_mean / row_means / lit_rows：招募行 0..3 入场按钮区亮度与亮起行下标（>=22.0 亮起，空行 0 OCR）
    - map_green：主地图右下绿按钮像素（实机 ~7837 vs 招募/弹窗 0）
    - slot_blue：准备页左栏 5 队槽最大亮蓝像素（实机 ~1331 vs 房间 45 / 地图 19 / 招募 0）
    - leaf_green：体力弹窗左卡绿叶像素（实机 841~1319 vs 战斗/房间 0）
    - hp_green：战斗顶栏首领血条亮绿像素（实机 ~5664 vs 结算 0）
    - tab_active_gold / active_tab：招募页顶栏 3 个页签（private/public/ongoing）暖金激活像素与当前页签
    """
    if frame is None:
        return {
            "available": False,
            "r0_mean": 0.0,
            "row_means": [],
            "lit_rows": [],
            "map_green": 0,
            "slot_blue": 0,
            "leaf_green": 0,
            "hp_green": 0,
            "tab_active_gold": {"private": 0, "public": 0, "ongoing": 0},
            "active_tab": None,
            "frame_mean": 0.0,
            "state_hint": "UNKNOWN",
        }

    rec_c = coords["recruit"] if (coords and "recruit" in coords) else EXP_RECRUIT_COORDS
    prep_c = coords["prep"] if (coords and "prep" in coords) else EXP_PREP_COORDS
    stam_c = coords["stamina"] if (coords and "stamina" in coords) else EXP_STAMINA_COORDS

    row_ys = [int(y) for y in rec_c.get("row_ys", EXP_RECRUIT_COORDS["row_ys"])]
    row_means = [round(_roi_mean_brightness(frame, build_recruit_row_lit_roi(y)), 2) for y in row_ys]
    r0_mean = row_means[0] if row_means else 0.0
    lit_rows = [idx for idx, m in enumerate(row_means) if m >= PIXEL_ROW_LIT_MIN_MEAN]

    map_green = _count_map_green_pixels(frame, tuple(EXP_PIXEL_ROIS["map_green_roi"]))

    team_slots = prep_c.get("team_slots", EXP_PREP_COORDS["team_slots"])
    slot_blue = 0
    for tid in VALID_TEAM_SLOTS:
        pt = team_slots.get(tid)
        if pt is None:
            continue
        cx, cy = int(pt[0]), int(pt[1])
        s_roi = (
            max(0, cx - 63),
            max(0, cy - 24),
            min(EXPECTED_RESOLUTION[0], cx + 77),
            min(EXPECTED_RESOLUTION[1], cy + 24),
        )
        sb = _count_slot_blue_pixels(frame, s_roi)
        if sb > slot_blue:
            slot_blue = sb

    leaf_green = count_green_leaf_pixels(frame, tuple(stam_c["leif_icon_roi"]))
    hp_green = _count_battle_hp_green_pixels(frame, tuple(EXP_PIXEL_ROIS["battle_hp_green_roi"]))

    tab_rois = EXP_PIXEL_ROIS["recruit_tab_gold_rois"]
    tab_gold = {
        t_name: count_yellow_border_pixels(frame, tuple(t_roi))
        for t_name, t_roi in tab_rois.items()
    }
    ranked_tabs = sorted(tab_gold.items(), key=lambda kv: kv[1], reverse=True)
    active_tab: str | None = None
    if ranked_tabs and ranked_tabs[0][1] >= PIXEL_TAB_GOLD_MIN_PX:
        second_v = ranked_tabs[1][1] if len(ranked_tabs) > 1 else 0
        if (ranked_tabs[0][1] - second_v) >= PIXEL_TAB_GOLD_MARGIN_PX:
            active_tab = ranked_tabs[0][0]

    frame_mean = round(_estimate_frame_mean(frame), 2)

    if hp_green >= PIXEL_BATTLE_HP_GREEN_MIN_PX:
        state_hint = "BATTLE"
    elif (
        map_green >= PIXEL_MAP_GREEN_MIN_PX
        and frame_mean >= PIXEL_MAP_MIN_FRAME_MEAN
        and slot_blue < PIXEL_PREP_SLOT_BLUE_MIN_PX
    ):
        state_hint = "MAP"
    elif (
        active_tab is None
        and leaf_green >= PIXEL_LEAF_GREEN_HINT_MIN_PX
        and map_green < PIXEL_MAP_GREEN_MIN_PX
        and slot_blue < PIXEL_PREP_SLOT_BLUE_MIN_PX
    ):
        state_hint = "STAMINA_POPUP"
    elif slot_blue >= PIXEL_PREP_SLOT_BLUE_MIN_PX:
        state_hint = "PREP"
    elif active_tab is not None:
        if lit_rows:
            state_hint = "RECRUIT_HAS_ROWS"
        elif r0_mean < PIXEL_ROW_EMPTY_MAX_MEAN:
            state_hint = "RECRUIT_EMPTY"
        else:
            state_hint = "RECRUIT_LOADING"
    elif frame_mean < 12.0:
        state_hint = "BLACK_LOADING"
    elif r0_mean < PIXEL_ROW_EMPTY_MAX_MEAN:
        state_hint = "RECRUIT_EMPTY"
    elif r0_mean >= 45.0 and lit_rows:
        state_hint = "RECRUIT_HAS_ROWS"
    else:
        state_hint = "SETTLE_OR_ROOM"

    return {
        "available": True,
        "r0_mean": r0_mean,
        "row_means": row_means,
        "lit_rows": lit_rows,
        "map_green": map_green,
        "slot_blue": slot_blue,
        "leaf_green": leaf_green,
        "hp_green": hp_green,
        "tab_active_gold": tab_gold,
        "active_tab": active_tab,
        "frame_mean": frame_mean,
        "state_hint": state_hint,
    }


def verify_stamina_leif_visual_lock(
    frame: Any,
    stamina_coords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """体力弹窗视觉硬锁：验证左卡亮黄选中边框显著高于右卡，且左卡命中绿叶图标像素。"""
    sc = stamina_coords or EXP_STAMINA_COORDS
    if frame is None:
        return {
            "has_frame": False,
            "left_yellow": 0,
            "right_yellow": 0,
            "leaf_green": 0,
            "border_ok": False,
            "leaf_icon_ok": False,
            "ok": False,
        }
    left_yellow = count_yellow_border_pixels(frame, tuple(sc["leif_border_roi"]))
    if sc.get("leif_border_bottom_roi"):
        left_yellow += count_yellow_border_pixels(frame, tuple(sc["leif_border_bottom_roi"]))
    right_yellow = count_yellow_border_pixels(frame, tuple(sc["skystone_border_roi"]))
    if sc.get("skystone_border_bottom_roi"):
        right_yellow += count_yellow_border_pixels(frame, tuple(sc["skystone_border_bottom_roi"]))
    leaf_green = count_green_leaf_pixels(frame, tuple(sc["leif_icon_roi"]))
    border_ok = (
        left_yellow >= STAMINA_LEFT_YELLOW_MIN_PX
        and right_yellow <= STAMINA_RIGHT_YELLOW_MAX_PX
    )
    leaf_icon_ok = leaf_green >= STAMINA_LEAF_GREEN_MIN_PX
    return {
        "has_frame": True,
        "left_yellow": left_yellow,
        "right_yellow": right_yellow,
        "leaf_green": leaf_green,
        "border_ok": border_ok,
        "leaf_icon_ok": leaf_icon_ok,
        "ok": border_ok and leaf_icon_ok,
    }


def _parse_held_count_from_boxes(card_boxes: Sequence[dict[str, Any]]) -> int | None:
    """在单张卡片 ROI 内解析持有量（兼容全角/半角冒号 `持有：1416` / `持有:1416`）。"""
    joined = " ".join(str(b.get("text") or "").strip() for b in card_boxes)
    m = re.search(r"持有\s*[：:]\s*([\d,]+)", joined)
    if m:
        return int(m.group(1).replace(",", ""))
    m2 = re.search(r"持有\s*([\d,]+)", joined)
    if m2:
        return int(m2.group(1).replace(",", ""))
    return None


def _parse_plain_int_text(raw: str) -> int | None:
    txt = str(raw or "").strip()
    if not txt or "/" in txt:
        return None
    m = re.search(r"([\d,]+)", txt)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def classify_stamina_popup(
    boxes: Sequence[dict[str, Any]],
    *,
    frame: Any = None,
    stamina_coords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按实机 1280x720 双卡弹窗结构核验行动力不足弹窗（不依赖「生命之叶」中文文字）。"""
    sc = stamina_coords or EXP_STAMINA_COORDS
    title_roi = tuple(sc["title_roi"])
    leif_roi = tuple(sc["leif_card_roi"])
    sky_roi = tuple(sc["skystone_card_roi"])

    full_text = join_boxes_text(boxes)
    title_boxes = [b for b in boxes if _point_in_roi(int(b.get("cx", 0)), int(b.get("cy", 0)), title_roi)]
    left_boxes = [b for b in boxes if _point_in_roi(int(b.get("cx", 0)), int(b.get("cy", 0)), leif_roi)]
    right_boxes = [b for b in boxes if _point_in_roi(int(b.get("cx", 0)), int(b.get("cy", 0)), sky_roi)]

    title_text = join_boxes_text(title_boxes)
    left_text = join_boxes_text(left_boxes)
    right_text = join_boxes_text(right_boxes)

    is_stamina_popup = any(k in title_text for k in STAMINA_TITLE_KEYWORDS) or any(
        k in full_text for k in STAMINA_TITLE_KEYWORDS
    )

    leif_held = _parse_held_count_from_boxes(left_boxes)
    skystone_held = _parse_held_count_from_boxes(right_boxes)

    # 先剥离「持有：N」子串再校验 80/60，避免恰好持有 60 片生命之叶时误触发错位拦截
    left_card_body = re.sub(r"持有\s*[：:]?\s*[\d,]+", "", left_text)
    left_has_80 = bool(re.search(r"(?<!\d)80(?!\d)", left_card_body))
    left_has_60_mismatch = bool(re.search(r"(?<!\d)60(?!\d)", left_card_body))
    left_forbidden_hits = [fk for fk in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS if fk in left_text]

    cancel_roi = tuple(sc.get("cancel_btn_roi", EXP_STAMINA_COORDS["cancel_btn_roi"]))
    buy_roi = tuple(sc.get("buy_btn_roi", EXP_STAMINA_COORDS["buy_btn_roi"]))

    cancel_box = find_box_by_keywords(
        boxes,
        ("取消", "关闭"),
        min_x=int(cancel_roi[0]),
        max_x=int(cancel_roi[2]),
        min_y=int(cancel_roi[1]),
        max_y=int(cancel_roi[3]),
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )

    # 严格仅在 buy_btn_roi (660,520,840,585) 内检测购买按钮与禁词，彻底避开 y=486 处「商店」免责声明
    buy_box: dict[str, Any] | None = None
    confirm_forbidden_hits: list[str] = []
    for box in boxes:
        txt = str(box.get("text") or "").strip()
        cx = int(box.get("cx", 0))
        cy = int(box.get("cy", 0))
        if not txt or not _point_in_roi(cx, cy, buy_roi):
            continue
        hits = [fk for fk in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS if fk in txt]
        if hits:
            confirm_forbidden_hits.extend(hits)
            continue
        if any(k in txt for k in ("购买", "使用", "确认", "恢复")):
            if buy_box is None:
                buy_box = box

    # 若无左卡内容而弹窗直接提示天空石购买，标为纯天空石弹窗
    has_skystone_only = (
        is_stamina_popup
        and not left_boxes
        and any(k in full_text for k in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS)
    )

    visual = verify_stamina_leif_visual_lock(frame, sc)

    return {
        "is_stamina_popup": is_stamina_popup,
        "title_text": title_text,
        "left_text": left_text,
        "right_text": right_text,
        "leif_held": leif_held,
        "skystone_held": skystone_held,
        "left_has_80": left_has_80,
        "left_has_60_mismatch": left_has_60_mismatch,
        "left_forbidden_hits": sorted(set(left_forbidden_hits)),
        "confirm_forbidden_hits": sorted(set(confirm_forbidden_hits)),
        "has_skystone_only": has_skystone_only,
        "cancel_box": cancel_box,
        "buy_box": buy_box if not confirm_forbidden_hits else None,
        "visual": visual,
        "full_text": full_text,
    }


def is_in_battle_hud(boxes: Sequence[dict[str, Any]]) -> bool:
    """强判定战斗进行中 HUD（右上角 cy<130「伤害量」或顶栏 cy<55「Lv.90」），杜绝战中误判结算。"""
    for box in boxes:
        txt = str(box.get("text") or "").strip()
        if not txt:
            continue
        cy = int(box.get("cy", 0))
        if cy < 130 and "伤害量" in txt:
            return True
        if cy < 55 and re.search(r"lv\.?\s*\d+", txt, re.IGNORECASE):
            return True
    return False


def _parse_grouped_damage_int(raw: str) -> int | None:
    """解析结算伤害数值（兼容千位逗号与 OCR 误识别的点号，如 '306.687' -> 306687）。"""
    txt = str(raw or "").strip()
    if not txt:
        return None
    m = re.fullmatch(r"(\d{1,3}(?:[,.]\d{3})+|\d{4,})", txt)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", "").replace(".", ""))
    except ValueError:
        return None


def has_already_participated_on_room(boxes: Sequence[dict[str, Any]]) -> bool:
    """检查房间页左下角「我的排名」区域 (x<260, y>620) 是否已有名次（非「无排名」），避开左侧其他玩家排名。"""
    zone_boxes = [
        b
        for b in boxes
        if int(b.get("cx", 999)) < 260 and int(b.get("cy", 0)) > 620
    ]
    if not zone_boxes:
        return False
    zone_text = join_boxes_text(zone_boxes)
    if "无排名" in zone_text:
        return False
    for b in zone_boxes:
        txt = str(b.get("text") or "").strip()
        if not txt or txt == "我的排名":
            continue
        cleaned = txt.replace("我的排名", "").strip()
        if not cleaned:
            continue
        if re.search(r"(?:第?\s*[1-8]\s*[名位]|^[1-8]$)", cleaned):
            return True
        if _parse_grouped_damage_int(cleaned) is not None:
            return True
    return False


def has_already_participated_on_prep(boxes: Sequence[dict[str, Any]]) -> bool:
    """检查准备战斗页右下角 (x>900, y>550) 可战斗次数是否 <3（如 2/3、1/3、0/3 或 可进行2次）。"""
    zone_boxes = [
        b
        for b in boxes
        if int(b.get("cx", 0)) > 900 and int(b.get("cy", 0)) > 550
    ]
    if not zone_boxes:
        return False
    zone_text = join_boxes_text(zone_boxes)
    if re.search(r"(?<!\d)[012]\s*/\s*3(?!\d)", zone_text):
        return True
    if re.search(r"可进行\s*[012]\s*次", zone_text):
        return True
    return False


def detect_settlement_state(boxes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """解析实机战斗结算页信号、伤害量与退出按钮（排除战斗 HUD/断线/大招无字帧，优先点左下「远征队列表」）。"""
    if not boxes:
        return {
            "settled": False,
            "network_error": False,
            "in_battle_hud": False,
            "outcome": "UNKNOWN",
            "damage": None,
            "action_box": None,
            "strong_hits": [],
            "full_text": "",
        }

    full_text = join_boxes_text(boxes)
    if any(k in full_text for k in NETWORK_ERROR_KEYWORDS):
        return {
            "settled": False,
            "network_error": True,
            "in_battle_hud": False,
            "outcome": "NETWORK_ERROR",
            "damage": None,
            "action_box": None,
            "strong_hits": [],
            "full_text": full_text,
        }

    if is_in_battle_hud(boxes):
        return {
            "settled": False,
            "network_error": False,
            "in_battle_hud": True,
            "outcome": "IN_BATTLE",
            "damage": None,
            "action_box": None,
            "strong_hits": [],
            "full_text": full_text,
        }

    strong_hits = [k for k in SETTLE_STRONG_KEYWORDS if k in full_text]
    # 优先级 1：左下角「远征队列表」(129,660) 直退招募列表，绝不误点 (1006,660)「战斗结果」
    list_box = find_box_by_keywords(
        boxes,
        ("远征队列表",),
        min_x=0,
        max_x=300,
        min_y=600,
        max_y=720,
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )
    bottom_leave_left = find_box_by_keywords(
        boxes,
        ("离开",),
        min_x=0,
        max_x=300,
        min_y=520,
        max_y=720,
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )
    bottom_right_action = find_box_by_keywords(
        boxes,
        SETTLE_ACTION_KEYWORDS,
        min_x=1080,
        max_x=1280,
        min_y=600,
        max_y=720,
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS + ("战斗结果",),
    )
    action_box = list_box or bottom_leave_left or bottom_right_action

    is_non_settle_page = any(
        k in full_text for k in ("战斗开始", "准备战斗", "非公开招募", "公开招募", "查看全部结果")
    )
    settled = (not is_non_settle_page) and (
        bool(strong_hits) or list_box is not None or bottom_leave_left is not None
    )

    outcome = "UNKNOWN"
    if "胜利" in full_text or "讨伐成功" in full_text:
        outcome = "VICTORY"
    elif "失败" in full_text or "全灭" in full_text:
        outcome = "DEFEAT"
    elif "狂暴化" in full_text:
        outcome = "ENRAGED"
    elif settled:
        outcome = "SETTLED"

    # 解析结算伤害量：兼容同行「伤害量 1,234,567」与实机居中「伤害量」(638,333) 下方独立数值框「306.687」(639,385)
    damage: int | None = None
    dmg_m = re.search(r"(?:伤害量|累计伤害|伤害贡献|伤害)\s*[：:]?\s*(\d{1,3}(?:[,.]\d{3})+|\d{4,})", full_text)
    if dmg_m:
        damage = _parse_grouped_damage_int(dmg_m.group(1))
    if damage is None:
        center_dmg_label = find_box_by_keywords(boxes, ("伤害量",), min_x=400, max_x=880, min_y=200, max_y=450)
        if center_dmg_label is not None:
            lx, ly = int(center_dmg_label["cx"]), int(center_dmg_label["cy"])
            for b in boxes:
                bx, by = int(b.get("cx", 0)), int(b.get("cy", 0))
                if abs(bx - lx) <= 160 and -10 <= (by - ly) <= 95:
                    parsed = _parse_grouped_damage_int(str(b.get("text") or ""))
                    if parsed is not None:
                        damage = parsed
                        break

    return {
        "settled": settled,
        "network_error": False,
        "in_battle_hud": False,
        "outcome": outcome,
        "damage": damage,
        "action_box": action_box,
        "strong_hits": strong_hits,
        "full_text": full_text,
    }


def is_auto_icon_spinning(
    frame1: Any,
    frame2: Any,
    roi: tuple[int, int, int, int],
    *,
    min_mean_diff: float = AUTO_BATTLE_SPIN_MIN_DIFF,
) -> bool:
    """双帧旋转检测：E7 自动战斗 🔄A 开启时为旋转白/青白箭头（实机 0.4s 平均差 ~50.26，静止 ~0.0）。"""
    if frame1 is None or frame2 is None:
        return False
    c1 = fd.crop_roi(frame1, roi)
    c2 = fd.crop_roi(frame2, roi)
    if np is not None and isinstance(c1, np.ndarray) and isinstance(c2, np.ndarray):
        if c1.size == 0 or c1.shape != c2.shape:
            return False
        mean_diff = float(np.abs(c1.astype(np.float32) - c2.astype(np.float32)).mean())
        return mean_diff >= float(min_mean_diff)
    if not c1 or not c2 or len(c1) != len(c2):
        return False
    total_diff = 0
    total_vals = 0
    for row1, row2 in zip(c1, c2):
        if len(row1) != len(row2):
            return False
        for p1, p2 in zip(row1, row2):
            total_diff += abs(int(p1[0]) - int(p2[0])) + abs(int(p1[1]) - int(p2[1])) + abs(int(p1[2]) - int(p2[2]))
            total_vals += 3
    if total_vals == 0:
        return False
    return (total_diff / total_vals) >= float(min_mean_diff)


def _extract_battle_hud_damage(boxes: Sequence[dict[str, Any]]) -> int | None:
    """读取战斗右上角 HUD「伤害量」下方/近邻实时累计伤害（用于判断战斗是否推进中）。"""
    for box in boxes:
        cx = int(box.get("cx", 0))
        cy = int(box.get("cy", 0))
        if cx < 940 or cy < 60 or cy > 175:
            continue
        txt = str(box.get("text") or "").strip()
        if not txt or "伤害量" in txt:
            continue
        val = _parse_grouped_damage_int(txt)
        if val is not None:
            return val
        if txt.isdigit():
            return int(txt)
    return None


def is_auto_battle_enabled(
    frame: Any,
    boxes: Sequence[dict[str, Any]],
    auto_roi: tuple[int, int, int, int],
    *,
    frame2: Any = None,
    min_spin_diff: float = AUTO_BATTLE_SPIN_MIN_DIFF,
) -> bool:
    """判断战斗右上角自动战斗是否已开启（优先双帧旋转检测 + 高饱和色块，绝不把静止银白 OFF 误判为 ON）。"""
    full_text = join_boxes_text(boxes)
    if "自动战斗关闭" in full_text or "手动战斗" in full_text:
        return False
    if "自动战斗中" in full_text or "自动战斗开启" in full_text:
        return True
    if frame is None:
        return False
    if frame2 is not None and is_auto_icon_spinning(frame, frame2, auto_roi, min_mean_diff=min_spin_diff):
        return True
    crop = fd.crop_roi(frame, auto_roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return False
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        warm_gold = (r >= 185) & (g >= 140) & (b <= 105) & ((r - b) >= 75)
        vivid_green = (g >= 165) & (b <= 125) & ((g - r) >= 25) & ((g - b) >= 30)
        active_px = int((warm_gold | vivid_green).sum())
        return active_px >= AUTO_BATTLE_ACTIVE_MIN_PX
    active_px = 0
    for row in crop:
        for px in row:
            b_v, g_v, r_v = int(px[0]), int(px[1]), int(px[2])
            warm_gold = r_v >= 185 and g_v >= 140 and b_v <= 105 and (r_v - b_v) >= 75
            vivid_green = g_v >= 165 and b_v <= 125 and (g_v - r_v) >= 25 and (g_v - b_v) >= 30
            if warm_gold or vivid_green:
                active_px += 1
                if active_px >= AUTO_BATTLE_ACTIVE_MIN_PX:
                    return True
    return False


def measure_team_slot_highlight_scores(
    frame: Any,
    team_slots: dict[int, tuple[int, int]],
) -> dict[int, int]:
    """测量准备战斗页左侧全部 5 个队伍槽位的选中高亮像素分值（实机亮蓝 + 兼容暖金，x=5..145, y±24）。"""
    scores: dict[int, int] = {}
    for tid in VALID_TEAM_SLOTS:
        pt = team_slots.get(tid)
        if pt is None or frame is None:
            scores[tid] = 0
            continue
        cx, cy = int(pt[0]), int(pt[1])
        roi = (
            max(0, cx - 63),
            max(0, cy - 24),
            min(EXPECTED_RESOLUTION[0], cx + 77),
            min(EXPECTED_RESOLUTION[1], cy + 24),
        )
        scores[tid] = count_team_slot_active_pixels(frame, roi)
    return scores


def is_team_slot_highlighted(
    frame: Any,
    boxes: Sequence[dict[str, Any]],
    team_id: int,
    team_slots: dict[int, tuple[int, int]],
    *,
    team_title_roi: tuple[int, int, int, int] = EXP_PREP_COORDS["team_title_roi"],
    custom_team_names: dict[int, str] | None = None,
) -> bool:
    """通过 5 槽相对高亮比较 + 标题 ROI 辅助判定目标远征队是否已选中（支持自定义队名如「光远征」）。

    严禁全屏搜索「队伍{id}」（左侧 5 个未选中槽位均同时在屏，全屏搜索必误判）。
    """
    tid = int(team_id)
    title_boxes = [
        b for b in boxes if _point_in_roi(int(b.get("cx", 0)), int(b.get("cy", 0)), team_title_roi)
    ]
    title_text = join_boxes_text(title_boxes)
    names_map = custom_team_names or {}

    # 若标题 ROI 明确显示了其他已配置槽位的自定义队名，直接判冲突
    if title_text and names_map:
        for other_id, other_name in names_map.items():
            if other_id != tid and other_name and other_name in title_text:
                return False

    if frame is not None:
        scores = measure_team_slot_highlight_scores(frame, team_slots)
        target_score = scores.get(tid, 0)
        other_scores = [sc for k, sc in scores.items() if k != tid]
        max_other = max(other_scores) if other_scores else 0

        # 只要另一个槽位明显高亮，绝不放行
        if max_other >= TEAM_SLOT_HIGHLIGHT_MIN_PX and max_other >= target_score:
            return False

        # 目标槽位必须唯一且显著高于所有非目标槽位
        if (
            target_score >= TEAM_SLOT_HIGHLIGHT_MIN_PX
            and (target_score - max_other) >= TEAM_SLOT_HIGHLIGHT_MARGIN_PX
            and target_score >= max_other * 2
        ):
            return True
        return False

    # 仅在完全无图像帧时，才回退到 team_title_roi 精确队名匹配（绝不搜左侧栏）
    if not title_text:
        return False
    custom_name = names_map.get(tid, "")
    if custom_name and custom_name in title_text:
        return True
    upper_title = title_text.upper().replace(" ", "")
    return any(
        marker in upper_title
        for marker in (f"队伍{tid}", f"远征队{tid}", f"编队{tid}", f"TEAM{tid}")
    )


def is_frame_non_black(frame: Any, *, min_mean: float = 12.0) -> bool:
    """判断画面是否非纯黑过场（用于离开准备页后的稳健进战判定）。"""
    if frame is None:
        return True
    if np is not None and isinstance(frame, np.ndarray):
        if frame.size == 0:
            return False
        return float(frame.mean()) >= min_mean
    total = 0
    count = 0
    for row in frame[::16]:
        for px in row[::16]:
            total += int(px[0]) + int(px[1]) + int(px[2])
            count += 3
    return (total / count) >= min_mean if count else False


def is_sweep_available(frame: Any, boxes: Sequence[dict[str, Any]], sweep_roi: tuple[int, int, int, int]) -> bool:
    """校验远征房间页「扫荡」按钮亮起且存在赛季最高伤害记录。"""
    full_text = join_boxes_text(boxes)
    if any(k in full_text for k in SWEEP_DISABLED_KEYWORDS):
        return False
    sweep_box = find_box_by_keywords(
        boxes,
        ("扫荡",),
        min_x=840,
        max_x=1080,
        min_y=610,
        max_y=715,
        exclude_keywords=SWEEP_DISABLED_KEYWORDS,
    )
    if sweep_box is None:
        return False
    if not any(k in full_text for k in SWEEP_RECORD_KEYWORDS):
        return False
    if frame is not None:
        crop = fd.crop_roi(frame, sweep_roi)
        if np is not None and isinstance(crop, np.ndarray) and crop.ndim >= 3 and crop.size > 0:
            bright = int((crop.max(axis=2) > 130).sum())
            if bright < 15:
                return False
    return True


# ============================================================================
# 报告与断点续跑持久化（JSON + Markdown）
# ============================================================================

def render_expedition_markdown_report(report: dict[str, Any]) -> str:
    """将结构化远征报告渲染为清晰的简体中文 Markdown 审计报告。"""
    sky_before = report.get("skystones_before")
    sky_after = report.get("skystones_after")
    sky_line = f"`{sky_before}` -> `{sky_after}`" if (sky_before is not None or sky_after is not None) else "`未采集`"
    lines: list[str] = [
        "# 《第七史诗》远征队自动化审计报告",
        "",
        f"- Schema 版本：`{report.get('schema_version', EXPEDITION_SCHEMA_VERSION)}`",
        f"- 运行模式：`{report.get('mode', 'dry_run')}`",
        f"- 执行结果：`{'成功' if report.get('ok') else '异常/中止'}`（停止原因：`{report.get('stop_reason', 'UNKNOWN')}`）",
        f"- 生成时间：`{report.get('generated_at', '')}`",
        f"- 完成场次：`{report.get('runs_completed', 0)} / {report.get('max_runs', 0)}`",
        f"- 生命之叶消耗：`{report.get('leifs_used', 0)} / {report.get('safety', {}).get('max_leifs', 0)}`（天空石永久硬禁）",
        f"- 天空石复核：{sky_line}",
        f"- 查看全部结果次数：`{report.get('claim_all_count', 0)}`",
        f"- 防卡顿重试次数：`{report.get('lag_retries', 0)}`",
        f"- 网络自愈次数：`{report.get('net_recoveries_used', 0)}`",
        (
            f"- 断线连线探针次数：`{report.get('reconnect_probes_total', 0)}`"
            f"（累计守候 `{float(report.get('reconnect_wait_elapsed_s', 0.0)):.1f}s`）"
        ),
        "",
        "## 首领与队伍映射",
        "",
        "| 首领 ID | 官方简中名 | 远征队槽位 | 地图位置 |",
        "| --- | --- | :---: | :---: |",
    ]
    team_map = report.get("team_map") or {}
    detected_map = report.get("detected_bosses") or {}
    for boss_id, team_id in team_map.items():
        slot_name = detected_map.get(boss_id, {}).get("slot", "-")
        lines.append(f"| `{boss_id}` | {boss_display_name(boss_id)} | 队伍 {team_id} | {slot_name} |")

    runs = report.get("runs") or []
    lines.extend(["", "## 单场战报明细", ""])
    if not runs:
        lines.append("（本次无实机战斗记录）")
    else:
        lines.extend([
            "| # | 首领 | 阶段 | 来源 | 队伍 | 方式 | 用叶 | 耗时(s) | 伤害 | 结算 |",
            "| :---: | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ])
        for r in runs:
            mode_label = "扫荡" if r.get("sweep_used") else "进战"
            src_label = "非公开" if r.get("source_tab") == "private" else "公开"
            dmg_txt = f"{r['damage']:,}" if isinstance(r.get("damage"), int) else "-"
            lines.append(
                f"| {r.get('run_index')} | {r.get('boss_zh')} | 阶段:{r.get('level')} | {src_label} | "
                f"队{r.get('team_id')} | {mode_label} | {r.get('leifs_used_this_run', 0)} | "
                f"{r.get('duration_s', 0.0):.1f} | {dmg_txt} | {r.get('outcome', 'UNKNOWN')} |"
            )

    net_log = report.get("net_recovery_log") or []
    if net_log:
        lines.extend(
            [
                "",
                "## 网络自愈与连线检测记录",
                "",
                "| # | 触发码 | 成功 | 状态/错误码 | 冷重启 | 连线探针 | 守候耗时(s) |",
                "| :---: | --- | :---: | --- | :---: | :---: | :---: |",
            ]
        )
        for entry in net_log:
            st_label = str(entry.get("error_code") or entry.get("status") or "-")
            lines.append(
                f"| {entry.get('attempt', 0)} | `{entry.get('trigger_code', '')}` | "
                f"`{bool(entry.get('ok'))}` | `{st_label}` | "
                f"{int(entry.get('cold_restarts_used', 0))} | "
                f"{int(entry.get('reconnect_probes_total', 0))} | "
                f"{float(entry.get('reconnect_wait_elapsed_s', 0.0)):.1f} |"
            )

    if report.get("error"):
        lines.extend(["", "## 中止/告警信息", "", f"- `{report.get('code', 'ERROR')}`: {ft.sanitize_text(report.get('error'))}"])
        ticket = report.get("fault_ticket")
        if isinstance(ticket, dict) and ticket.get("fault_id"):
            lines.append(
                f"- 故障反馈单：`{ticket.get('fault_id')}`"
                f"（fingerprint=`{ticket.get('fingerprint', '')}`, count=`{ticket.get('count', 1)}`）"
            )
    lines.append("")
    return "\n".join(lines)


def write_expedition_reports(
    report: dict[str, Any],
    *,
    json_path: str = "",
    md_path: str = "",
) -> dict[str, str]:
    """落盘 JSON 与同名 Markdown 审计报告。"""
    written: dict[str, str] = {}
    if json_path:
        parent = os.path.dirname(os.path.abspath(json_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        written["json_path"] = json_path
        if not md_path:
            base, _ = os.path.splitext(json_path)
            md_path = f"{base}.md"
    if md_path:
        parent_md = os.path.dirname(os.path.abspath(md_path))
        if parent_md:
            os.makedirs(parent_md, exist_ok=True)
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(render_expedition_markdown_report(report))
        written["md_path"] = md_path
    return written


def save_checkpoint(path: str, state: dict[str, Any]) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def load_checkpoint(path: str) -> dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"checkpoint JSON 必须为对象: {path}")
    return data


# ============================================================================
# 远征队自动化状态机执行器
# ============================================================================

class ExpeditionRunner:
    """《第七史诗》远征队闭环自动化状态机（默认 dry_run=True，0 点击）。"""

    def __init__(
        self,
        driver: ExpeditionDriverProtocol | None = None,
        *,
        dry_run: bool = True,
        bosses: str | Sequence[str] | None = "all",
        levels: str | Sequence[int] | None = "1,2,3",
        prefer_high_level: bool = True,
        team_map: str | dict[str, Any] | None = None,
        team_names: str | dict[str, Any] | None = None,
        max_runs: int = DEFAULT_MAX_RUNS,
        max_refreshes: int | None = None,
        refresh_wait_s: float = DEFAULT_REFRESH_WAIT_S,
        claim_interval: int = DEFAULT_CLAIM_INTERVAL,
        max_leifs: Any = 0,
        confirm_max_leifs: Any = None,
        allow_skystone: bool = False,
        allow_sweep: bool = False,
        skip_maxed: bool = True,
        fast_rotate: bool = True,
        max_empty_cycles: int | None = None,
        empty_cycle_wait_s: float = DEFAULT_EMPTY_CYCLE_WAIT_S,
        recruit_ready_timeout_s: float = DEFAULT_RECRUIT_READY_TIMEOUT_S,
        battle_timeout_s: float = DEFAULT_BATTLE_TIMEOUT_S,
        battle_poll_interval_s: float = DEFAULT_BATTLE_POLL_INTERVAL_S,
        battle_load_timeout_s: float = DEFAULT_BATTLE_LOAD_TIMEOUT_S,
        transition_timeout_s: float = DEFAULT_TRANSITION_TIMEOUT_S,
        transition_poll_s: float = DEFAULT_TRANSITION_POLL_S,
        max_lag_retries: int = DEFAULT_MAX_LAG_RETRIES,
        max_unavailable_retries: int = DEFAULT_MAX_UNAVAILABLE_RETRIES,
        tap_wait_s: float | None = None,
        coord_overrides: dict[str, Any] | None = None,
        raw_config: dict[str, Any] | None = None,
        checkpoint_path: str = "",
        record_faults: bool = True,
        fault_dir: str | None = None,
        auto_recover: bool = False,
        max_net_recoveries: Any = None,
        wait_reconnect: bool = False,
        reconnect_interval_s: Any = er_rec.DEFAULT_RECONNECT_INTERVAL_S,
        max_reconnect_wait_s: Any = er_rec.DEFAULT_MAX_RECONNECT_WAIT_S,
        max_reconnect_probes: Any = er_rec.DEFAULT_MAX_RECONNECT_PROBES,
        probe_url: str | None = None,
        proxy_url: str | None = None,
        probe_fn: Callable[[], dict[str, Any]] | None = None,
        android_package: str = "",
        recovery_runner_factory: Callable[..., Any] | None = None,
        progress_cb: Callable[[str], None] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.safety = assert_expedition_safety_policy(
            max_leifs=max_leifs,
            confirm_max_leifs=confirm_max_leifs,
            allow_skystone=allow_skystone,
            raw_config=raw_config,
        )
        eff_fast_rotate = bool(fast_rotate)
        raw_refreshes = (
            (DEFAULT_FAST_MAX_REFRESHES if eff_fast_rotate else DEFAULT_MAX_REFRESHES)
            if max_refreshes is None
            else max_refreshes
        )
        raw_empty_cycles = (
            (DEFAULT_MAX_EMPTY_CYCLES if eff_fast_rotate else 1)
            if max_empty_cycles is None
            else max_empty_cycles
        )
        eff_tap_wait_s = (
            (DEFAULT_FAST_TAP_WAIT_S if eff_fast_rotate else DEFAULT_TAP_WAIT_S)
            if tap_wait_s is None
            else float(tap_wait_s)
        )
        parsed_runs = _parse_strict_int(max_runs, "max_runs")
        parsed_refreshes = _parse_strict_int(raw_refreshes, "max_refreshes")
        parsed_claim = _parse_strict_int(claim_interval, "claim_interval")
        parsed_empty_cycles = _parse_strict_int(raw_empty_cycles, "max_empty_cycles")
        net_recoveries_explicit = max_net_recoveries is not None
        parsed_net_recoveries = (
            _parse_strict_int(max_net_recoveries, "max_net_recoveries")
            if net_recoveries_explicit
            else 0
        )
        assert (
            parsed_runs is not None
            and parsed_refreshes is not None
            and parsed_claim is not None
            and parsed_empty_cycles is not None
            and parsed_net_recoveries is not None
        )
        if parsed_runs < 1:
            raise ValueError(f"max_runs 必须 >= 1，收到: {parsed_runs}")
        if parsed_refreshes < 0:
            raise ValueError(f"max_refreshes 必须 >= 0，收到: {parsed_refreshes}")
        if parsed_empty_cycles < 1:
            raise ValueError(f"max_empty_cycles 必须 >= 1，收到: {parsed_empty_cycles}")
        if parsed_net_recoveries < 0:
            raise ValueError(f"max_net_recoveries 必须 >= 0，收到: {parsed_net_recoveries}")
        if float(refresh_wait_s) < 0:
            raise ValueError(f"refresh_wait_s 必须 >= 0，收到: {refresh_wait_s}")
        if float(empty_cycle_wait_s) < 0:
            raise ValueError(f"empty_cycle_wait_s 必须 >= 0，收到: {empty_cycle_wait_s}")
        if float(recruit_ready_timeout_s) < 0:
            raise ValueError(f"recruit_ready_timeout_s 必须 >= 0，收到: {recruit_ready_timeout_s}")
        if parsed_claim < 0:
            raise ValueError(f"claim_interval 必须 >= 0，收到: {parsed_claim}")

        parsed_reconnect_interval = er_rec._parse_strict_float(
            reconnect_interval_s, "reconnect_interval_s", min_value=0.0
        )
        parsed_max_reconnect_wait = er_rec._parse_strict_float(
            max_reconnect_wait_s, "max_reconnect_wait_s", min_value=0.0
        )
        parsed_max_reconnect_probes = er_rec._parse_strict_int(
            max_reconnect_probes, "max_reconnect_probes", min_value=1
        )
        eff_wait_reconnect = bool(wait_reconnect)
        clean_probe_url = str(probe_url).strip() if probe_url is not None and str(probe_url).strip() else None
        clean_proxy_url = str(proxy_url).strip() if proxy_url is not None and str(proxy_url).strip() else None
        resolved_probe_url = (
            er_rec.resolve_probe_url(clean_probe_url)
            if (eff_wait_reconnect or clean_probe_url is not None)
            else er_rec.DEFAULT_CONNECTIVITY_PROBE_URL
        )
        resolved_proxy_url = (
            er_rec.resolve_proxy_url(
                clean_proxy_url,
                target_scheme=urllib.parse.urlsplit(resolved_probe_url).scheme.lower(),
            )
            if (eff_wait_reconnect or clean_proxy_url is not None)
            else ""
        )
        eff_auto_recover = bool(auto_recover) or eff_wait_reconnect
        eff_max_net_recoveries = parsed_net_recoveries
        auto_promoted_net_recoveries = False
        if eff_wait_reconnect and (not net_recoveries_explicit) and eff_max_net_recoveries == 0:
            eff_max_net_recoveries = 2
            auto_promoted_net_recoveries = True

        self.driver = driver
        self.dry_run = bool(dry_run)
        self.boss_filter = parse_boss_filter(bosses)
        self.allowed_levels = parse_levels(levels)
        self.prefer_high_level = bool(prefer_high_level)
        self.fast_rotate = eff_fast_rotate
        self.max_empty_cycles = parsed_empty_cycles
        self.empty_cycle_wait_s = float(empty_cycle_wait_s)
        self.recruit_ready_timeout_s = float(recruit_ready_timeout_s)
        self.team_map = parse_team_map(team_map)
        self.team_names = parse_team_names(team_names)
        self.max_runs = parsed_runs
        self.max_refreshes = parsed_refreshes
        self.refresh_wait_s = float(refresh_wait_s)
        self.claim_interval = parsed_claim
        self.max_leifs = int(self.safety["max_leifs"])
        self.allow_sweep = bool(allow_sweep)
        self.once_per_room: bool = True
        self.skip_maxed = bool(skip_maxed)
        self.battle_timeout_s = float(battle_timeout_s)
        self.battle_poll_interval_s = float(battle_poll_interval_s)
        self.battle_load_timeout_s = max(0.0, float(battle_load_timeout_s))
        self.transition_timeout_s = float(transition_timeout_s)
        self.transition_poll_s = float(transition_poll_s)
        self.max_lag_retries = max(0, int(max_lag_retries))
        self.max_unavailable_retries = max(1, int(max_unavailable_retries))
        self.tap_wait_s = max(0.0, eff_tap_wait_s)
        self.coords = resolve_expedition_coords(coord_overrides)
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self.record_faults = bool(record_faults)
        self.fault_dir = str(fault_dir).strip() if fault_dir is not None and str(fault_dir).strip() else None
        self.auto_recover = eff_auto_recover
        self.max_net_recoveries = eff_max_net_recoveries
        self.wait_reconnect = eff_wait_reconnect
        self._auto_promoted_net_recoveries = auto_promoted_net_recoveries
        self.reconnect_interval_s = parsed_reconnect_interval
        self.max_reconnect_wait_s = parsed_max_reconnect_wait
        self.max_reconnect_probes = parsed_max_reconnect_probes
        self.probe_url = clean_probe_url
        self.proxy_url = clean_proxy_url
        self.resolved_probe_url = resolved_probe_url
        self.resolved_proxy_url = resolved_proxy_url
        self._probe_fn = probe_fn
        self.android_package = str(android_package or "").strip()
        self._recovery_runner_factory = recovery_runner_factory
        self._progress_cb = progress_cb
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

        self.actions_executed: int = 0
        self.tap_log: list[dict[str, Any]] = []
        self.lag_retries: int = 0
        self.net_recoveries_used: int = 0
        self.net_recovery_log: list[dict[str, Any]] = []
        self.reconnect_probes_total: int = 0
        self.reconnect_wait_elapsed_s: float = 0.0
        self.last_fault_ticket: dict[str, Any] | None = None
        self.leifs_used: int = 0
        self.leif_refill_log: list[dict[str, Any]] = []
        self.skystones_before: int | None = None
        self.skystones_after: int | None = None
        self.claim_all_count: int = 0
        self.runs: list[dict[str, Any]] = []
        self.completed_room_keys: set[tuple[str, int, str]] = set()
        self.detected_bosses: dict[str, dict[str, Any]] = {}
        self.runs_since_claim: int = 0
        self.env_info: dict[str, Any] = {}
        self._last_frame: Any = None
        self._last_boxes: list[dict[str, Any]] = []
        self._last_pixel_info: dict[str, Any] = classify_screen_pixels(None)

        if self.checkpoint_path and os.path.isfile(self.checkpoint_path):
            ckpt = load_checkpoint(self.checkpoint_path)
            self.leifs_used = max(0, int(ckpt.get("leifs_used", 0)))
            self.claim_all_count = max(0, int(ckpt.get("claim_all_count", 0)))
            if ckpt.get("skystones_before") is not None:
                self.skystones_before = int(ckpt["skystones_before"])
            if ckpt.get("skystones_after") is not None:
                self.skystones_after = int(ckpt["skystones_after"])
            if ckpt.get("reconnect_probes_total") is not None:
                self.reconnect_probes_total = max(0, int(ckpt["reconnect_probes_total"]))
            if ckpt.get("reconnect_wait_elapsed_s") is not None:
                self.reconnect_wait_elapsed_s = max(0.0, float(ckpt["reconnect_wait_elapsed_s"]))
            prev_room_keys = ckpt.get("completed_room_keys")
            if isinstance(prev_room_keys, list):
                for item in prev_room_keys:
                    if isinstance(item, (list, tuple)) and len(item) == 3:
                        dedup_key = make_room_dedup_key(str(item[0]), item[1], str(item[2]))
                        if dedup_key is not None:
                            self.completed_room_keys.add(dedup_key)
            prev_runs = ckpt.get("runs")
            if isinstance(prev_runs, list):
                self.runs = list(prev_runs)

    def _emit(self, msg: str) -> None:
        if self._progress_cb is not None:
            self._progress_cb(msg)

    def _safe_tap(self, xy: tuple[int, int], label: str, *, wait_s: float | None = None) -> None:
        if self.dry_run:
            raise ExpeditionSafetyError("DRY_RUN_VIOLATION", f"dry-run 模式下严禁执行点击: {label} {xy}")
        if self.driver is None:
            raise ExpeditionSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法点击 {label}")
        pt = (int(xy[0]), int(xy[1]))
        eff_wait = self.tap_wait_s if wait_s is None else max(0.0, float(wait_s))
        self.actions_executed += 1
        self.tap_log.append({"type": "tap", "xy": list(pt), "label": label})
        self.driver.tap(pt, wait_s=eff_wait, label=label)

    def _safe_swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        label: str,
        *,
        duration_ms: int = 350,
        wait_s: float | None = None,
    ) -> None:
        if self.dry_run:
            raise ExpeditionSafetyError("DRY_RUN_VIOLATION", f"dry-run 模式下严禁执行滑动: {label}")
        if self.driver is None:
            raise ExpeditionSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法滑动 {label}")
        s_pt = (int(start_xy[0]), int(start_xy[1]))
        e_pt = (int(end_xy[0]), int(end_xy[1]))
        eff_wait = self.tap_wait_s if wait_s is None else max(0.0, float(wait_s))
        self.actions_executed += 1
        self.tap_log.append({"type": "swipe", "start": list(s_pt), "end": list(e_pt), "label": label})
        self.driver.swipe(s_pt, e_pt, duration_ms=duration_ms, wait_s=eff_wait, label=label)

    def _safe_back(self, label: str, *, wait_s: float | None = None) -> None:
        if self.dry_run:
            raise ExpeditionSafetyError("DRY_RUN_VIOLATION", f"dry-run 模式下严禁执行返回: {label}")
        if self.driver is None:
            raise ExpeditionSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法返回 {label}")
        eff_wait = self.tap_wait_s if wait_s is None else max(0.0, float(wait_s))
        self.actions_executed += 1
        self.tap_log.append({"type": "back", "label": label})
        self.driver.keyevent_back(wait_s=eff_wait, label=label)

    def _refresh_frame_only(self) -> tuple[Any, dict[str, Any]]:
        """零全屏 OCR 极速抓帧并计算 0.57ms 像素特征（同步清空陈旧 _last_boxes 防跨页/冷却串读）。"""
        assert self.driver is not None
        frame = self.driver.snap()
        px = classify_screen_pixels(frame, self.coords)
        self._last_frame = frame
        self._last_boxes = []
        self._last_pixel_info = px
        return frame, px

    def _refresh_screen(self) -> tuple[Any, list[dict[str, Any]]]:
        assert self.driver is not None
        frame = self.driver.snap()
        boxes = self.driver.ocr_boxes(frame)
        self._last_frame = frame
        self._last_boxes = boxes
        self._last_pixel_info = classify_screen_pixels(frame, self.coords)
        return frame, boxes

    def _wait_until(
        self,
        pred: Callable[[], bool],
        *,
        timeout_s: float | None = None,
        interval_s: float | None = None,
        max_polls: int = 20,
        min_polls: int = DEFAULT_MIN_WAIT_POLLS,
        use_ocr: bool = True,
    ) -> bool:
        """轮询等待目标条件成立（支持 use_ocr=False 走 0.57ms 纯像素快检，且至少轮询 min_polls 次）。"""
        eff_timeout = self.transition_timeout_s if timeout_s is None else float(timeout_s)
        eff_interval = self.transition_poll_s if interval_s is None else float(interval_s)
        eff_min_polls = min(max(1, int(min_polls)), max(1, int(max_polls)))
        polls_done = 0

        def _counted_refresh() -> Any:
            nonlocal polls_done
            polls_done += 1
            if use_ocr:
                return self._refresh_screen()
            return self._refresh_frame_only()

        if eff_interval > 0:
            eff_polls = max(max_polls, int(eff_timeout / max(eff_interval, 0.02)) + 10)
            ok = fd.wait_until(
                pred,
                timeout=eff_timeout,
                interval=eff_interval,
                on_poll=_counted_refresh,
                max_polls=eff_polls,
                sleep_fn=self._sleep_fn,
                clock_fn=self._clock_fn,
            )
        else:
            ok = fd.wait_until(
                pred,
                timeout=max(eff_timeout, 1.0),
                interval=0.001,
                on_poll=_counted_refresh,
                max_polls=max_polls,
                sleep_fn=lambda _: None,
                clock_fn=self._clock_fn,
            )

        if ok:
            return True
        while polls_done < eff_min_polls:
            if eff_interval > 0:
                self._sleep_fn(eff_interval)
            _counted_refresh()
            if pred():
                return True
        return False

    def _tap_and_wait_arrival(
        self,
        xy: tuple[int, int],
        label: str,
        pred: Callable[[], bool],
        *,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        max_polls: int = 8,
        fail_code: str = "PAGE_TRANSITION_TIMEOUT",
        fail_message: str = "",
        use_ocr: bool = True,
    ) -> bool:
        """统一防卡顿页面到达轮询器：重试前先复查 pred 防止把已打开页面点关，彻底超时 Fail-Closed。"""
        eff_retries = self.max_lag_retries if max_retries is None else max(0, int(max_retries))
        attempts = 1 + eff_retries
        retries_used = 0
        for attempt in range(attempts):
            if attempt > 0:
                if pred():
                    return True
                if use_ocr:
                    self._refresh_screen()
                else:
                    self._refresh_frame_only()
                if pred():
                    return True
                retries_used += 1
                self.lag_retries += 1
            tap_label = label if attempt == 0 else f"{label}_retry{attempt}"
            self._safe_tap(xy, tap_label)
            if self._wait_until(pred, timeout_s=timeout_s, max_polls=max_polls, use_ocr=use_ocr):
                return True
        if fail_code:
            if self.driver is not None:
                self._refresh_screen()
                if self._has_network_error_popup():
                    ocr_txt = join_boxes_text(self._last_boxes)
                    raise ExpeditionSafetyError(
                        "NETWORK_ERROR_POPUP",
                        f"页面切换等待期间检测到网络异常弹窗（{label}）: {ocr_txt}",
                        {"label": label, "ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                    )
            raise ExpeditionSafetyError(
                fail_code,
                fail_message or f"页面切换到达确认超时（已重试 {retries_used} 次）: {label}",
                {"label": label, "xy": [int(xy[0]), int(xy[1])], "retries": retries_used},
            )
        return False

    # ------------------------------------------------------------------
    # 页面识别与动态扫描原语
    # ------------------------------------------------------------------

    def _has_settle_list_micro_hint(self) -> bool:
        """13ms 微裁检查左下角 (65,642,195,678) 是否存在结算页特征「远征队列表」/「战斗结果」。"""
        if self.driver is None or self._last_frame is None:
            return False
        txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["settle_list_roi"]), img=self._last_frame) or ""
        ).strip()
        return ("远征队列表" in txt) or ("战斗结果" in txt)

    def _verify_map_bottom_right_micro_ocr(self) -> bool:
        """13ms 微裁核验右下角按钮 (1065,648,1215,682)：确认主地图「通缉/传单」，严拒「准备战斗/战斗开始/确认」。"""
        if self.driver is None or self._last_frame is None:
            return True
        txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["map_btn_roi"]), img=self._last_frame) or ""
        ).strip()
        if any(k in txt for k in ("准备战斗", "战斗开始", "确认")):
            return False
        if any(k in txt for k in ("通缉", "传单")):
            return True
        if not txt and not self._has_settle_list_micro_hint():
            return True
        return False

    def _is_on_map_page_fast(self) -> bool:
        """优先凭 0.57ms 像素 + 13ms 右下微裁判定远征主地图（兼容背景森林绿与暖色山丘，排他结算/房间/准备）。"""
        if self._last_frame is not None:
            px = classify_screen_pixels(self._last_frame, self.coords)
            self._last_pixel_info = px
            if (
                px["slot_blue"] >= PIXEL_PREP_SLOT_BLUE_MIN_PX
                or px["hp_green"] >= PIXEL_BATTLE_HP_GREEN_MIN_PX
            ):
                return False
            if px["map_green"] >= PIXEL_MAP_GREEN_MIN_PX:
                if px["frame_mean"] < PIXEL_MAP_MIN_FRAME_MEAN:
                    return False
                if self.driver is not None:
                    return self._verify_map_bottom_right_micro_ocr()
                return True
            if px["active_tab"] is not None or px["leaf_green"] >= PIXEL_LEAF_GREEN_HINT_MIN_PX:
                return False
        return self._is_on_map_page()

    def _verify_recruit_header_micro_ocr(self) -> bool:
        """13ms 微裁核验招募页顶栏 (630,80,1020,124)：确认招募页签文字，严禁空串放行防结算淡入假阳。"""
        if self.driver is None or self._last_frame is None:
            return True
        txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["recruit_header_roi"]), img=self._last_frame) or ""
        ).strip()
        if not txt:
            return False
        if any(k in txt for k in ("Result", "result", "最佳记录", "狂暴化", "战斗结果", "远征队列表")):
            return False
        if any(k in txt for k in ("招募", "非公开", "公开", "进行中")):
            return True
        return False

    def _is_on_recruit_page_fast(self) -> bool:
        """优先凭 0.57ms 顶栏页签暖金像素 + 13ms 顶栏微裁判定招募列表页（兼容莫洛伊立绘绿光）。"""
        if self._last_frame is not None:
            px = classify_screen_pixels(self._last_frame, self.coords)
            self._last_pixel_info = px
            if (
                px["map_green"] >= PIXEL_MAP_GREEN_MIN_PX
                or px["slot_blue"] >= PIXEL_PREP_SLOT_BLUE_MIN_PX
                or px["hp_green"] >= PIXEL_BATTLE_HP_GREEN_MIN_PX
            ):
                return False
            if px["active_tab"] is not None:
                if self.driver is not None:
                    return self._verify_recruit_header_micro_ocr()
                return True
        return self._is_on_recruit_page()

    def _is_on_prep_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return "战斗开始" in txt

    def _is_on_room_page(self) -> bool:
        """严格判定远征房间页：先排除准备战斗页，且「准备战斗」仅允许匹配底部按钮区 cy>560（拒左上角标题）。"""
        if self._is_on_prep_page():
            return False
        txt = join_boxes_text(self._last_boxes)
        if any(k in txt for k in ROOM_PAGE_KEYWORDS):
            return True
        bottom_prep_btn = find_box_by_keywords(self._last_boxes, ("准备战斗",), min_y=561, max_y=720)
        return bottom_prep_btn is not None

    def _is_on_recruit_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in RECRUIT_DRAWER_KEYWORDS)

    def _is_on_map_page(self) -> bool:
        """严格判定远征主地图：先排除招募抽屉/房间页/准备页，仅凭地图独有锚点判定。"""
        if self._is_on_recruit_page() or self._is_on_room_page() or self._is_on_prep_page():
            return False
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in MAP_EXCLUSIVE_KEYWORDS)

    def _has_room_unavailable_notice(self) -> bool:
        """检测房间不可用弹窗（先剔除准备页右侧静态文案「辅助英雄无法参与」，杜绝误触发）。"""
        txt = join_boxes_text(self._last_boxes)
        for ignored in PREP_STATIC_IGNORED_PHRASES:
            txt = txt.replace(ignored, "")
        return any(k in txt for k in ROOM_UNAVAILABLE_KEYWORDS)

    def _is_stamina_popup_open(self) -> bool:
        return bool(
            classify_stamina_popup(
                self._last_boxes,
                frame=self._last_frame,
                stamina_coords=self.coords["stamina"],
            )["is_stamina_popup"]
        )

    def _has_network_error_popup(self) -> bool:
        """检测网络异常/断线重连/点击重试/版本服/错误码弹窗。"""
        txt = join_boxes_text(self._last_boxes)
        if not txt:
            return False
        if any(k in txt for k in NETWORK_ERROR_KEYWORDS):
            return True
        if _NETWORK_CODE_RE.search(txt):
            return True
        return False

    def _infer_page_state(self) -> str:
        """基于当前缓存的 OCR/像素信息推断脱敏页面状态（供 fault_tracker 记单）。"""
        if self._has_network_error_popup():
            return "NETWORK_ERROR"
        if self._is_stamina_popup_open():
            return "STAMINA_POPUP"
        if self._has_room_unavailable_notice():
            return "ROOM_UNAVAILABLE"
        if self._is_on_prep_page():
            return "PREP"
        if self._is_on_room_page():
            return "ROOM"
        if self._is_on_recruit_page():
            return "RECRUIT"
        if self._is_on_map_page():
            return "EXPEDITION_MAP"
        if self._last_boxes and detect_settlement_state(self._last_boxes)["settled"]:
            return "SETTLEMENT"
        if self._last_boxes and is_in_battle_hud(self._last_boxes):
            return "BATTLE"
        px = self._last_pixel_info
        if isinstance(px, dict) and px.get("available"):
            if px.get("hp_green", 0) >= PIXEL_BATTLE_HP_GREEN_MIN_PX:
                return "BATTLE"
            if px.get("slot_blue", 0) >= PIXEL_PREP_SLOT_BLUE_MIN_PX:
                return "PREP"
        return "UNKNOWN"

    def _build_repro_cmd(self) -> str:
        """生成脱敏复现命令（不含用户私有路径、IP 或凭据）。"""
        bosses_arg = ",".join(self.boss_filter) if self.boss_filter else "all"
        levels_arg = ",".join(str(lv) for lv in self.allowed_levels)
        parts = [
            "python e7_cli.py expedition",
            f"--bosses {bosses_arg}",
            f"--levels {levels_arg}",
            f"--max-runs {self.max_runs}",
            f"--max-leifs {self.max_leifs}",
        ]
        if self.max_leifs > 0:
            parts.append(f"--confirm-max-leifs {self.max_leifs}")
        if not self.fast_rotate:
            parts.append("--no-fast-rotate")
        if self.auto_recover and self.max_net_recoveries > 0:
            parts.append(f"--auto-recover --max-net-recoveries {self.max_net_recoveries}")
        if self.wait_reconnect:
            parts.append(
                f"--wait-reconnect --reconnect-interval-s {self.reconnect_interval_s:g} "
                f"--max-reconnect-wait-s {self.max_reconnect_wait_s:g} "
                f"--max-reconnect-probes {self.max_reconnect_probes}"
            )
        parts.append("--execute")
        return " ".join(parts)

    def record_safety_fault(
        self,
        exc: ExpeditionSafetyError,
        *,
        severity: str = "P1",
    ) -> dict[str, Any] | None:
        """实机执行期捕获 ExpeditionSafetyError 时幂等写入 fault_tracker 故障单（dry_run 严格 0 写入）。"""
        if self.dry_run or not self.record_faults:
            return None
        cached = getattr(exc, "_recorded_fault_ticket", None)
        if isinstance(cached, dict) and cached.get("fault_id"):
            self.last_fault_ticket = dict(cached)
            return dict(cached)

        details = exc.details if isinstance(getattr(exc, "details", None), dict) else {}
        page_state = str(details.get("page_state") or "").strip() or self._infer_page_state()
        ocr_snippet = str(
            details.get("ocr_snippet")
            or details.get("ocr_text")
            or details.get("last_ocr")
            or join_boxes_text(self._last_boxes)
        ).strip()
        if len(ocr_snippet) > 400:
            ocr_snippet = ocr_snippet[:400]
        eff_sev = (
            "P0"
            if exc.code in ("SKYSTONE_DECREASED_ABORT", "SKYSTONE_FORBIDDEN", "DRY_RUN_VIOLATION", "RECONNECT_WATCH_TIMEOUT")
            else severity
        )
        tap_log_payload: list[Any] = list(self.tap_log)
        if self.net_recovery_log:
            last_rec = self.net_recovery_log[-1]
            if last_rec.get("reconnect_probe_log"):
                tap_log_payload.append(
                    {
                        "type": "reconnect_probe_log",
                        "reconnect_probes_total": self.reconnect_probes_total,
                        "reconnect_wait_elapsed_s": round(self.reconnect_wait_elapsed_s, 4),
                        "probes": list(last_rec.get("reconnect_probe_log") or []),
                    }
                )
        try:
            rec = ft.record_fault(
                script="expedition_runner",
                error_code=exc.code,
                message=str(exc),
                page_state=page_state,
                ocr_snippet=ocr_snippet,
                tap_log=tap_log_payload,
                repro_cmd=self._build_repro_cmd(),
                severity=eff_sev,
                fault_dir=self.fault_dir,
            )
        except OSError:
            return None
        ticket = {
            "fault_id": str(rec.get("fault_id", "")),
            "fingerprint": str(rec.get("fingerprint", "")),
            "count": int(rec.get("count", 1)),
            "status": str(rec.get("status", "OPEN")),
        }
        setattr(exc, "_recorded_fault_ticket", ticket)
        self.last_fault_ticket = dict(ticket)
        return ticket

    def _build_recovery_driver(self) -> Any | None:
        """为 e7_recovery 构造复用同一底层连接的安全恢复驱动（优先包装 LiveRecoveryDriver 保留分辨率门禁）。"""
        drv = self.driver
        if drv is None:
            return None
        fast_drv = getattr(drv, "fast", None)
        if fast_drv is not None:
            return er_rec.LiveRecoveryDriver(fast_driver=fast_drv, sleep_fn=self._sleep_fn)
        if hasattr(drv, "force_stop") and hasattr(drv, "launch_app"):
            return drv
        return None

    def _attempt_network_recovery(
        self,
        exc: ExpeditionSafetyError,
    ) -> tuple[bool, dict[str, Any] | None]:
        """仅在显式开启 --auto-recover 且仅针对纯网络类 NETWORK_ERROR_POPUP 时触发 e7_recovery 回远征主地图。"""
        if self.dry_run:
            return False, None
        if not self.auto_recover or self.max_net_recoveries <= 0:
            return False, None
        if exc.code != "NETWORK_ERROR_POPUP":
            return False, None
        if self.net_recoveries_used >= self.max_net_recoveries:
            return False, None

        rec_driver = self._build_recovery_driver()
        if rec_driver is None and self._recovery_runner_factory is None:
            return False, None

        attempt_no = self.net_recoveries_used + 1
        watch_note = (
            f"（wait_reconnect=True, interval={self.reconnect_interval_s:g}s, "
            f"max_probes={self.max_reconnect_probes}, max_wait={self.max_reconnect_wait_s:g}s"
            f"{', auto_promoted_max_net_recoveries=2' if self._auto_promoted_net_recoveries else ''}）"
            if self.wait_reconnect
            else ""
        )
        self._emit(
            f"[expedition] 检测到纯网络异常 {exc.code}，启动第 {attempt_no}/{self.max_net_recoveries} 次 "
            f"e7_recovery 自动恢复并导航回远征主地图{watch_note}..."
        )
        rec_kwargs: dict[str, Any] = {
            "dry_run": False,
            "record_faults": False,
            "fault_dir": self.fault_dir,
            "package": self.android_package,
            "wait_reconnect": self.wait_reconnect,
            "reconnect_interval_s": self.reconnect_interval_s,
            "max_reconnect_wait_s": self.max_reconnect_wait_s,
            "max_reconnect_probes": self.max_reconnect_probes,
            "probe_url": self.probe_url,
            "proxy_url": self.proxy_url,
            "probe_fn": self._probe_fn,
            "sleep_fn": self._sleep_fn,
            "clock_fn": self._clock_fn,
            "progress_cb": self._progress_cb,
        }
        try:
            if self._recovery_runner_factory is not None:
                rec_runner = self._recovery_runner_factory(driver=rec_driver, **rec_kwargs)
            else:
                rec_runner = er_rec.E7RecoveryRunner(rec_driver, **rec_kwargs)
            rec_res = rec_runner.recover(target="expedition_map")
        except er_rec.RecoverySafetyError as r_exc:
            self.net_recoveries_used += 1
            wrapped_code = f"RECOVERY_{r_exc.code}"
            self.net_recovery_log.append(
                {
                    "attempt": attempt_no,
                    "trigger_code": exc.code,
                    "ok": False,
                    "status": "SAFETY_ABORT",
                    "final_state": "UNKNOWN",
                    "error_code": wrapped_code,
                    "actions_executed": 0,
                    "cold_restarts_used": 0,
                    "reconnect_probes_total": 0,
                    "reconnect_wait_elapsed_s": 0.0,
                    "online_relogin_cycles_used": 0,
                    "reconnect_probe_log": [],
                }
            )
            raise ExpeditionSafetyError(
                wrapped_code,
                str(r_exc),
                {
                    "trigger_code": exc.code,
                    "recovery_error_code": r_exc.code,
                    "recovery_details": dict(getattr(r_exc, "details", {}) or {}),
                    "ocr_text": join_boxes_text(self._last_boxes),
                    "page_state": self._infer_page_state(),
                },
            ) from r_exc
        self.net_recoveries_used += 1
        probes_used = int(rec_res.get("reconnect_probes_total", 0) or 0)
        wait_elapsed = round(float(rec_res.get("reconnect_wait_elapsed_s", 0.0) or 0.0), 4)
        probe_log = list(rec_res.get("reconnect_probe_log") or [])
        online_cycles = int(rec_res.get("online_relogin_cycles_used", 0) or 0)
        self.reconnect_probes_total += probes_used
        self.reconnect_wait_elapsed_s = round(self.reconnect_wait_elapsed_s + wait_elapsed, 4)
        summary = {
            "attempt": attempt_no,
            "trigger_code": exc.code,
            "ok": bool(rec_res.get("ok")),
            "status": str(rec_res.get("status", "")),
            "final_state": str(rec_res.get("final_state", "")),
            "error_code": str(rec_res.get("error_code", "")),
            "actions_executed": int(rec_res.get("actions_executed", 0)),
            "cold_restarts_used": int(rec_res.get("cold_restarts_used", 0)),
            "reconnect_probes_total": probes_used,
            "reconnect_wait_elapsed_s": wait_elapsed,
            "online_relogin_cycles_used": online_cycles,
            "reconnect_probe_log": probe_log,
        }
        self.net_recovery_log.append(summary)

        if not summary["ok"]:
            if summary["error_code"] == "RECONNECT_WATCH_TIMEOUT":
                raise ExpeditionSafetyError(
                    "RECONNECT_WATCH_TIMEOUT",
                    str(rec_res.get("message") or "断线连线检测超时，已 Fail-Closed 中止"),
                    {
                        "trigger_code": exc.code,
                        "recovery": {
                            "ok": False,
                            "status": summary["status"],
                            "final_state": summary["final_state"],
                            "error_code": summary["error_code"],
                            "cold_restarts_used": summary["cold_restarts_used"],
                            "reconnect_probes_total": probes_used,
                            "reconnect_wait_elapsed_s": wait_elapsed,
                        },
                        "ocr_text": join_boxes_text(self._last_boxes),
                        "page_state": summary["final_state"] or "NETWORK_ERROR",
                    },
                )
            return False, rec_res

        # 回读核实已回到远征主地图，杜绝假成功盲刷
        self._refresh_screen()
        if not self._is_on_map_page():
            summary["ok"] = False
            summary["error_code"] = "RECOVERY_NOT_ON_EXPEDITION_MAP"
            return False, rec_res
        self._emit(
            f"[expedition] 第 {attempt_no}/{self.max_net_recoveries} 次网络自愈成功"
            f"（actions={summary['actions_executed']} restarts={summary['cold_restarts_used']} "
            f"probes={probes_used} wait={wait_elapsed:.1f}s），已回到远征主地图继续刷本"
        )
        return True, rec_res

    def _is_in_battle_or_settled(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        if any(k in txt for k in NETWORK_ERROR_KEYWORDS):
            return False
        if self._is_stamina_popup_open() or self._has_room_unavailable_notice():
            return False
        if self._is_on_prep_page() or self._is_on_room_page() or self._is_on_recruit_page() or self._is_on_map_page():
            return False
        if detect_settlement_state(self._last_boxes)["settled"]:
            return True
        upper = txt.upper()
        if any(k in upper for k in BATTLE_HUD_KEYWORDS):
            return True
        # 已离开准备页/房间页/招募页/地图页且画面非黑屏，即视为进入战斗界面
        return is_frame_non_black(self._last_frame)

    def _read_top_skystones(self) -> int | None:
        """从顶部资源栏精准读取天空石（优先 _last_boxes 865<=cx<=970, cy<=55 避开左侧金币，无框回退 ocr_line）。"""
        for b in self._last_boxes:
            cx = int(b.get("cx", 0))
            cy = int(b.get("cy", 999))
            if 865 <= cx <= 970 and cy <= 55:
                val = _parse_plain_int_text(str(b.get("text") or ""))
                if val is not None:
                    return val
        assert self.driver is not None
        roi = tuple(self.coords["prep"]["top_skystone_roi"])
        raw = self.driver.ocr_line(roi, img=self._last_frame)
        return _parse_plain_int_text(raw)

    def _assert_skystones_not_decreased(self, new_val: int | None, context_label: str) -> None:
        if new_val is None:
            return
        if self.skystones_before is None:
            self.skystones_before = new_val
        self.skystones_after = new_val
        if new_val < self.skystones_before:
            raise ExpeditionSafetyError(
                "SKYSTONE_DECREASED_ABORT",
                f"检测到天空石下降（{self.skystones_before} -> {new_val}，阶段={context_label}），已立即熔断中止！",
                {
                    "skystones_before": self.skystones_before,
                    "skystones_after": new_val,
                    "context": context_label,
                },
            )

    def scan_expedition_map(self) -> dict[str, dict[str, Any]]:
        """在远征主地图动态识别 3 张首领通缉卡（优先复用 _last_boxes 多行聚合，0 额外 OCR；无框再回退 ocr_line）。"""
        assert self.driver is not None
        frame = self._last_frame if self._last_frame is not None else self.driver.snap()
        self._last_frame = frame
        slots_cfg = self.coords["map"]["slots"]
        detected: dict[str, dict[str, Any]] = {}
        cached_boxes = list(self._last_boxes)

        for slot_name in MAP_SLOT_ORDER:
            sc = slots_cfg[slot_name]
            name_roi = tuple(sc["name_roi"])
            count_roi = tuple(sc["count_roi"])
            card_roi = (
                max(0, min(int(name_roi[0]), int(count_roi[0])) - 25),
                max(0, int(name_roi[1]) - 20),
                min(EXPECTED_RESOLUTION[0], max(int(name_roi[2]), int(count_roi[2])) + 25),
                min(EXPECTED_RESOLUTION[1], int(count_roi[3]) + 20),
            )
            card_boxes = [
                b for b in cached_boxes if _point_in_roi(int(b.get("cx", 0)), int(b.get("cy", 0)), card_roi)
            ]

            name_raw = ""
            count_raw = ""
            boss_id = ""
            if card_boxes:
                split_y = int(count_roi[1])
                name_parts: list[str] = []
                count_parts: list[str] = []
                for b in card_boxes:
                    txt = str(b.get("text") or "").strip()
                    if not txt:
                        continue
                    cy = int(b.get("cy", 0))
                    is_count_like = ("完成" in txt) or bool(re.search(r"\d+\s*/\s*\d+", txt)) or txt.isdigit()
                    if is_count_like or cy >= split_y + 10:
                        count_parts.append(txt)
                    else:
                        name_parts.append(txt)
                name_raw = "".join(name_parts).strip()
                count_raw = " ".join(count_parts).strip()
                boss_id = normalize_boss_id(name_raw)
                if not boss_id:
                    boss_id = normalize_boss_id("".join(str(b.get("text") or "") for b in card_boxes))
            else:
                name_raw = self.driver.ocr_line(name_roi, img=frame)
                count_raw = self.driver.ocr_line(count_roi, img=frame)
                boss_id = normalize_boss_id(name_raw)
                if not boss_id:
                    sub_boxes = self.driver.ocr_boxes(frame, crop=name_roi)
                    boss_id = normalize_boss_id(join_boxes_text(sub_boxes))

            if not boss_id:
                continue
            count_info = parse_map_count_text(count_raw)
            detected[boss_id] = {
                "boss_id": boss_id,
                "boss_zh": boss_display_name(boss_id),
                "slot": slot_name,
                "tap": tuple(sc["tap"]),
                "team_id": int(self.team_map.get(boss_id, DEFAULT_BOSS_TEAM_MAP[boss_id])),
                "name_raw": name_raw,
                "count_info": count_info,
                "is_maxed": bool(count_info["is_maxed"]),
            }
        self.detected_bosses = detected
        return detected

    def _resolve_target_boss_queue(self, detected: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """按 --bosses 过滤顺序与动态地图解析结果构建本轮刷本首领队列（极速模式下私邀数 >0 优先）。"""
        if self.boss_filter:
            ordered_ids = [bid for bid in self.boss_filter if bid in detected]
        else:
            ordered_ids = list(detected.keys())
        queue: list[dict[str, Any]] = []
        for bid in ordered_ids:
            info = detected[bid]
            if self.skip_maxed and info.get("is_maxed"):
                self._emit(f"[expedition] 跳过已满额首领: {info['boss_zh']} ({bid})")
                continue
            queue.append(info)
        if self.fast_rotate and len(queue) > 1:
            def _poster_rank(item: dict[str, Any]) -> tuple[int, int]:
                cnt_info = item.get("count_info") or {}
                p_cnt = cnt_info.get("poster_count")
                if isinstance(p_cnt, int) and p_cnt > 0:
                    return (0, -p_cnt)
                return (1, 0)

            queue.sort(key=_poster_rank)
        return queue

    def _wait_recruit_list_ready(
        self,
        tab_name: str,
        *,
        timeout_s: float | None = None,
    ) -> str:
        """防卡顿数据刷新强就绪门禁：严格区分行已渲染 / 明确空列表 / 网络加载中，绝不误判空列表。

        返回值：
        - "HAS_ROWS": 至少 1 行像素亮度 >= 22.0，数据已就绪；
        - "CONFIRMED_EMPTY": r0_mean < 15.0 且空列表微区 (805,395,1025,440) 明确读出「没有招募」；
        - "FALLBACK_OCR": frame 为 None，需回退旧 OCR 路径；
        - "TIMEOUT": 超时仍未确认，交由上层安全回退 OCR 核验。
        """
        assert self.driver is not None
        eff_timeout = self.recruit_ready_timeout_s if timeout_s is None else max(0.0, float(timeout_s))
        eff_interval = self.transition_poll_s
        deadline = self._clock_fn() + eff_timeout
        max_polls = (
            max(6, int(eff_timeout / max(eff_interval, 0.02)) + 10)
            if eff_interval > 0
            else 20
        )
        empty_roi = tuple(EXP_PIXEL_ROIS["recruit_empty_roi"])

        for poll_idx in range(max_polls):
            frame, px = self._refresh_frame_only()
            if not px["available"] or frame is None:
                return "FALLBACK_OCR"
            if px["active_tab"] is not None and px["active_tab"] != tab_name:
                pass
            elif px["lit_rows"]:
                return "HAS_ROWS"
            elif px["r0_mean"] < PIXEL_ROW_EMPTY_MAX_MEAN:
                empty_txt = self.driver.ocr_line(empty_roi, img=frame)
                if "没有招募" in str(empty_txt or ""):
                    return "CONFIRMED_EMPTY"

            if eff_interval > 0:
                if self._clock_fn() >= deadline:
                    break
                self._sleep_fn(eff_interval)
            elif poll_idx >= max_polls - 1:
                break
        return "TIMEOUT"

    def scan_recruit_rows_fast(
        self,
        *,
        page_index: int = 0,
        frame: Any = None,
    ) -> list[dict[str, Any]]:
        """单行微裁快速扫描：仅对像素亮起行（mean>=22.0）跑 4 框 13ms ocr_line()，空行 0 OCR 直接跳过。"""
        assert self.driver is not None
        eff_frame = self._last_frame if frame is None else frame
        if eff_frame is None:
            eff_frame = self.driver.snap()
            self._last_frame = eff_frame
        px = classify_screen_pixels(eff_frame, self.coords)
        self._last_pixel_info = px
        if not px["available"] or not px["lit_rows"]:
            return []

        rc = self.coords["recruit"]
        row_ys = [int(y) for y in rc["row_ys"]]
        rows: list[dict[str, Any]] = []
        for idx in px["lit_rows"]:
            if idx < 0 or idx >= len(row_ys):
                continue
            y_int = row_ys[idx]
            lv_txt = str(self.driver.ocr_line(build_fast_recruit_level_roi(y_int), img=eff_frame) or "").strip()
            mb_txt = str(self.driver.ocr_line(build_fast_recruit_members_roi(y_int), img=eff_frame) or "").strip()
            en_txt = str(self.driver.ocr_line(build_fast_recruit_enter_roi(y_int), img=eff_frame) or "").strip()
            disc_txt = str(self.driver.ocr_line(build_fast_recruit_discoverer_roi(y_int), img=eff_frame) or "").strip()
            level = parse_recruit_level(lv_txt)
            members = parse_recruit_members(mb_txt)
            if level is None and members is None and not en_txt:
                continue
            unavail = is_row_unavailable(lv_txt, mb_txt, en_txt)
            rows.append({
                "page": page_index,
                "row_index": idx,
                "y": y_int,
                "level": level,
                "level_raw": lv_txt,
                "discoverer": disc_txt,
                "members_current": members[0] if members else None,
                "members_max": members[1] if members else None,
                "members_raw": mb_txt,
                "enter_raw": en_txt,
                "unavailable": unavail,
                "enter_xy": (int(rc["enter_btn_x"]), y_int),
            })
        return rows

    def scan_recruit_rows(self, *, page_index: int = 0) -> list[dict[str, Any]]:
        """解析当前招募列表可见最多 4 行（优先直接复用 _last_boxes 按 Y 带分区，无候选框时回退 ocr_line）。"""
        assert self.driver is not None
        rc = self.coords["recruit"]
        row_ys = [int(y) for y in rc["row_ys"]]
        y_min = row_ys[0] - 60
        y_max = row_ys[-1] + 55

        row_zone_boxes = [
            b
            for b in self._last_boxes
            if 640 <= int(b.get("cx", 0)) <= 1265
            and y_min <= int(b.get("cy", 0)) < y_max
            and not any(ek in str(b.get("text") or "") for ek in RECRUIT_EMPTY_KEYWORDS)
        ]

        rows: list[dict[str, Any]] = []
        if row_zone_boxes:
            for idx, y_int in enumerate(row_ys):
                band_y1 = y_int - 60
                band_y2 = y_int + 55
                band_boxes = [b for b in row_zone_boxes if band_y1 <= int(b.get("cy", 0)) < band_y2]
                if not band_boxes:
                    continue
                info_boxes = [b for b in band_boxes if 640 <= int(b.get("cx", 0)) < 1080]
                btn_boxes = [b for b in band_boxes if 1080 <= int(b.get("cx", 0)) <= 1265]

                lv_txt = ""
                level: int | None = None
                discoverer = ""
                for b in info_boxes:
                    txt = str(b.get("text") or "").strip()
                    if not txt:
                        continue
                    if level is None:
                        parsed_lv = parse_recruit_level(txt)
                        if parsed_lv is not None:
                            level = parsed_lv
                            lv_txt = txt
                            continue
                    if int(b.get("cx", 0)) < 835 and "发现者" not in txt and not discoverer:
                        discoverer = txt

                mb_txt = ""
                members: tuple[int, int] | None = None
                en_parts: list[str] = []
                enter_xy = (int(rc["enter_btn_x"]), y_int)
                for b in btn_boxes:
                    txt = str(b.get("text") or "").strip()
                    if not txt:
                        continue
                    parsed_mb = parse_recruit_members(txt)
                    if parsed_mb is not None and members is None:
                        members = parsed_mb
                        mb_txt = txt
                        continue
                    en_parts.append(txt)
                    if any(w in txt for w in ROW_ENTERABLE_WHITELIST) and not any(
                        bk in txt for bk in ROW_UNAVAILABLE_KEYWORDS
                    ):
                        enter_xy = (int(b.get("cx", rc["enter_btn_x"])), int(b.get("cy", y_int)))

                en_txt = " ".join(en_parts).strip()
                if level is None and members is None and not en_txt:
                    continue
                unavail = is_row_unavailable(lv_txt, mb_txt, en_txt)
                rows.append({
                    "page": page_index,
                    "row_index": idx,
                    "y": y_int,
                    "level": level,
                    "level_raw": lv_txt,
                    "discoverer": discoverer,
                    "members_current": members[0] if members else None,
                    "members_max": members[1] if members else None,
                    "members_raw": mb_txt,
                    "enter_raw": en_txt,
                    "unavailable": unavail,
                    "enter_xy": enter_xy,
                })
            return rows

        # 降级回退路径：当 _last_boxes 行区无框（例如仅 stub ocr_line 的单测）时逐行调用 ocr_line
        frame = self.driver.snap()
        self._last_frame = frame
        for idx, y_int in enumerate(row_ys):
            lv_roi = build_recruit_row_level_roi(y_int, rc)
            mb_roi = build_recruit_row_members_roi(y_int, rc)
            en_roi = build_recruit_row_enter_roi(y_int, rc)
            lv_txt = self.driver.ocr_line(lv_roi, img=frame)
            mb_txt = self.driver.ocr_line(mb_roi, img=frame)
            en_txt = self.driver.ocr_line(en_roi, img=frame)
            level = parse_recruit_level(lv_txt)
            members = parse_recruit_members(mb_txt)
            if level is None and members is None and not en_txt.strip():
                continue
            unavail = is_row_unavailable(lv_txt, mb_txt, en_txt)
            rows.append({
                "page": page_index,
                "row_index": idx,
                "y": y_int,
                "level": level,
                "level_raw": lv_txt,
                "discoverer": "",
                "members_current": members[0] if members else None,
                "members_max": members[1] if members else None,
                "members_raw": mb_txt,
                "enter_raw": en_txt,
                "unavailable": unavail,
                "enter_xy": (int(rc["enter_btn_x"]), y_int),
            })
        return rows

    _scan_recruit_page_rows = scan_recruit_rows

    def _ensure_on_recruit_page_for_boss(self, boss_info: dict[str, Any]) -> None:
        """确保当前真实处于招募列表页（优先 0.57ms 像素快检，异常退回准备/房间/地图时安全恢复）。"""
        self._refresh_frame_only()
        if self._is_on_recruit_page_fast():
            return
        self._refresh_screen()
        if self._is_on_recruit_page():
            return
        if self._is_stamina_popup_open():
            stamina_info = classify_stamina_popup(
                self._last_boxes,
                frame=self._last_frame,
                stamina_coords=self.coords["stamina"],
            )
            self._cancel_stamina_popup(stamina_info, "stamina_recover_cancel")
        if self._has_room_unavailable_notice():
            self._dismiss_room_unavailable_popup()
        if self._is_on_prep_page():
            self._tap_and_wait_arrival(
                tuple(self.coords["prep"]["back_btn"]),
                "prep_recover_back",
                lambda: self._is_on_room_page() or self._is_on_recruit_page() or self._is_on_map_page(),
                fail_code="PAGE_RECOVER_TIMEOUT",
                fail_message="准备页异常退回失败",
            )
        if self._is_on_room_page():
            self._tap_and_wait_arrival(
                tuple(self.coords["room"]["back_btn"]),
                "room_recover_back",
                lambda: self._is_on_recruit_page() or self._is_on_map_page(),
                fail_code="PAGE_RECOVER_TIMEOUT",
                fail_message="房间页异常退回招募列表失败",
            )
        if self._is_on_map_page():
            self._enter_boss_recruit_from_map(boss_info)
        if not self._is_on_recruit_page_fast():
            raise ExpeditionSafetyError(
                "PAGE_DESYNC_NOT_RECRUIT",
                "跨页状态恢复后仍未处于招募列表页，已 Fail-Closed 中止",
                {"ocr_text": join_boxes_text(self._last_boxes)},
            )

    def _scan_tab_for_candidate(
        self,
        tab_name: str,
        *,
        boss_id: str = "",
        exclude_keys: set[tuple[Any, ...]] | None = None,
    ) -> dict[str, Any] | None:
        """在指定页签（private/public）执行防卡顿数据就绪门禁 + 微裁快扫（必要时下滚扫第 2 页）。"""
        if not self._is_on_recruit_page_fast():
            self._refresh_screen()
            if not self._is_on_recruit_page():
                raise ExpeditionSafetyError("PAGE_DESYNC_NOT_RECRUIT", "非招募列表页严禁点击页签")
        rc = self.coords["recruit"]
        tab_xy = tuple(rc["tab_private"] if tab_name == "private" else rc["tab_public"])
        self._safe_tap(tab_xy, f"recruit_tab_{tab_name}")

        ready_state = self._wait_recruit_list_ready(tab_name)
        if ready_state == "CONFIRMED_EMPTY":
            return None

        used_fast_rows = False
        page1_rows: list[dict[str, Any]] = []
        if ready_state == "HAS_ROWS":
            page1_rows = self.scan_recruit_rows_fast(page_index=0, frame=self._last_frame)
            if page1_rows:
                used_fast_rows = True

        if not used_fast_rows:
            self._wait_until(
                lambda: self._is_on_recruit_page() and not self._has_room_unavailable_notice(),
                timeout_s=min(1.5, self.transition_timeout_s),
                max_polls=4,
            )
            if any(k in join_boxes_text(self._last_boxes) for k in RECRUIT_EMPTY_KEYWORDS):
                return None
            page1_rows = self._scan_recruit_page_rows(page_index=0)

        best_p1 = select_best_recruit_candidate(
            page1_rows,
            allowed_levels=self.allowed_levels,
            prefer_high_level=self.prefer_high_level,
            exclude_keys=exclude_keys,
            source_tab=tab_name,
            boss_id=boss_id,
            completed_room_keys=self.completed_room_keys if self.once_per_room else None,
        )
        max_wanted_lv = max(self.allowed_levels)
        need_page2 = (
            len(page1_rows) >= len(rc["row_ys"])
            and (
                best_p1 is None
                or (self.prefer_high_level and int(best_p1["level"]) < max_wanted_lv)
            )
        )
        if not need_page2:
            if best_p1 is not None:
                best_p1["source_tab"] = tab_name
            return best_p1

        self._safe_swipe(
            tuple(rc["list_scroll_start"]),
            tuple(rc["list_scroll_end"]),
            f"recruit_scroll_p2_{tab_name}",
        )
        page2_rows: list[dict[str, Any]] = []
        if used_fast_rows:
            self._refresh_frame_only()
            page2_rows = self.scan_recruit_rows_fast(page_index=1, frame=self._last_frame)
        if not page2_rows:
            self._refresh_screen()
            page2_rows = self.scan_recruit_rows(page_index=1)
        best_p2 = select_best_recruit_candidate(
            page2_rows,
            allowed_levels=self.allowed_levels,
            prefer_high_level=self.prefer_high_level,
            exclude_keys=exclude_keys,
            source_tab=tab_name,
            boss_id=boss_id,
            completed_room_keys=self.completed_room_keys if self.once_per_room else None,
        )
        if best_p2 is not None and (
            best_p1 is None
            or (self.prefer_high_level and int(best_p2["level"]) > int(best_p1["level"]))
        ):
            best_p2["source_tab"] = tab_name
            return best_p2

        if best_p1 is not None:
            self._safe_swipe(
                tuple(rc["list_scroll_top_start"]),
                tuple(rc["list_scroll_top_end"]),
                f"recruit_scroll_back_p1_{tab_name}",
            )
            best_p1["source_tab"] = tab_name
            return best_p1
        return None

    def _tap_recruit_refresh_respecting_cooldown(
        self,
        label: str,
        *,
        skip_on_cooldown: bool = False,
    ) -> bool:
        """点击重新整理 (1177,156) 前读取冷却区；极速轮转遇冷却 0 等待跳过，返回 False。"""
        assert self.driver is not None
        rc = self.coords["recruit"]
        cd_raw = str(self.driver.ocr_line(tuple(rc["refresh_cooldown_roi"]), img=self._last_frame) or "").strip()
        cd_sec = parse_refresh_cooldown_seconds(cd_raw)
        if cd_sec is None and ("重新整理" not in cd_raw):
            cd_sec = parse_refresh_cooldown_seconds(join_boxes_text(self._last_boxes))
        if cd_sec is not None and cd_sec > 0:
            if skip_on_cooldown:
                self._emit(f"[expedition] 刷新冷却中（剩余 {cd_sec}s），极速轮转 0 等待跳过并切换下一首领")
                return False
            self._sleep_fn(min(cd_sec + 0.3, max(self.refresh_wait_s, 15.0)))
        self._safe_tap(tuple(rc["refresh_btn"]), label, wait_s=0.0)
        eff_wait = min(self.refresh_wait_s, 0.25) if self.fast_rotate else self.refresh_wait_s
        if eff_wait > 0:
            self._sleep_fn(eff_wait)
        return True

    def _find_candidate_with_refresh(
        self,
        boss_info: dict[str, Any],
        *,
        exclude_keys: set[tuple[Any, ...]] | None = None,
        force_refresh_first: bool = False,
        skip_on_cooldown: bool = False,
    ) -> dict[str, Any] | None:
        """非公开招募优先 -> 公开招募兜底 -> 支持跳过刚失效行并在必要时刷新最多 max_refreshes 次。"""
        active_excludes = set(exclude_keys or set())

        if force_refresh_first and self.max_refreshes > 0:
            refreshed = self._tap_recruit_refresh_respecting_cooldown(
                "recruit_refresh_after_unavailable",
                skip_on_cooldown=skip_on_cooldown,
            )
            if not refreshed:
                return None
            active_excludes.clear()

        for refresh_idx in range(self.max_refreshes + 1):
            for tab_name in ("private", "public"):
                cand = self._scan_tab_for_candidate(
                    tab_name,
                    boss_id=str(boss_info.get("boss_id", "")),
                    exclude_keys=active_excludes,
                )
                if cand is not None:
                    cand["refreshes_used"] = refresh_idx
                    return cand
            if refresh_idx < self.max_refreshes:
                self._emit(
                    f"[expedition] {boss_info['boss_zh']} 暂无可用房间，刷新 ({refresh_idx + 1}/{self.max_refreshes})..."
                )
                refreshed = self._tap_recruit_refresh_respecting_cooldown(
                    f"recruit_refresh_{refresh_idx + 1}",
                    skip_on_cooldown=skip_on_cooldown,
                )
                if not refreshed:
                    return None
                active_excludes.clear()
        return None

    # ------------------------------------------------------------------
    # 行动力不足「生命之叶」补体 3 重硬锁（实机 1280x720 校准，最高安全优先级）
    # ------------------------------------------------------------------

    def _cancel_stamina_popup(self, classified: dict[str, Any], label: str) -> None:
        """安全点击取消 (530, 550) 并轮询确认行动力不足弹窗已真正关闭。"""
        cancel_box = classified.get("cancel_box")
        cancel_xy = (
            (int(cancel_box["cx"]), int(cancel_box["cy"]))
            if cancel_box is not None
            else tuple(self.coords["stamina"]["cancel_btn"])
        )
        self._tap_and_wait_arrival(
            cancel_xy,
            label,
            lambda: not self._is_stamina_popup_open(),
            fail_code="STAMINA_CANCEL_TIMEOUT",
            fail_message=f"点击取消关闭行动力弹窗超时: {label}",
        )

    def _handle_stamina_popup(self, boxes: Sequence[dict[str, Any]], frame: Any = None) -> tuple[bool, str]:
        """执行实机 1280x720「行动力不足」3 重硬锁补体流程。

        返回 (refilled_ok, stop_reason):
        - (True, ""): 3 重硬锁全过、购买弹窗已关闭且天空石未下降，leifs_used += 1；
        - (False, reason): 安全取消弹窗并轮询关闭后优雅停机。
        """
        eff_frame = self._last_frame if frame is None else frame
        sc = self.coords["stamina"]
        classified = classify_stamina_popup(boxes, frame=eff_frame, stamina_coords=sc)
        if not classified["is_stamina_popup"]:
            return False, ""

        # 记录弹窗右侧天空石基线并检查跨弹窗是否异常减少
        self._assert_skystones_not_decreased(classified.get("skystone_held"), "stamina_popup_open")

        # 硬门禁 1：纯天空石/商城弹窗直接取消并熔断
        if classified["has_skystone_only"]:
            self._cancel_stamina_popup(classified, "stamina_cancel_skystone_blocked")
            raise ExpeditionSafetyError(
                "SKYSTONE_POPUP_BLOCKED",
                "检测到仅含天空石/商城选项的行动力弹窗，已强制取消并拦截",
                {"ocr_text": classified["full_text"]},
            )

        # 硬门禁 2：默认 max_leifs=0 或累计已达上限 -> 取消并优雅停机
        if self.max_leifs <= 0:
            self._cancel_stamina_popup(classified, "stamina_cancel_zero_leifs")
            return False, "OUT_OF_STAMINA"
        if self.leifs_used >= self.max_leifs:
            self._cancel_stamina_popup(classified, "stamina_cancel_leif_limit")
            return False, "LEIF_LIMIT_REACHED"

        # 硬门禁 3：左卡生命之叶持有量校验（==0 立即优雅停机；未解析 >0 严禁盲买）
        leif_held_initial = classified.get("leif_held")
        if leif_held_initial is not None and leif_held_initial <= 0:
            self._cancel_stamina_popup(classified, "stamina_cancel_leifs_depleted")
            return False, "LEIFS_DEPLETED"
        if leif_held_initial is None:
            self._cancel_stamina_popup(classified, "stamina_cancel_leif_holding_unverified")
            raise ExpeditionSafetyError(
                "STAMINA_LEIF_HOLDING_UNVERIFIED",
                "未能从左卡解析出生命之叶持有量 > 0，已 Fail-Closed 取消购买",
                {"left_text": classified["left_text"], "full_text": classified["full_text"]},
            )

        skystones_before_buy = classified.get("skystone_held")
        if skystones_before_buy is None:
            skystones_before_buy = self.skystones_before

        # 3 重硬锁第 1 步：显式点击左卡 (495, 372) 并刷新抓帧
        self._safe_tap(tuple(sc["leif_card_tap"]), "stamina_select_leif_card")
        after_frame, after_boxes = self._refresh_screen()
        verified = classify_stamina_popup(after_boxes, frame=after_frame, stamina_coords=sc)

        # 复核天空石未下降
        self._assert_skystones_not_decreased(verified.get("skystone_held"), "stamina_after_select_left")

        # 3 重硬锁第 2 步：像素双硬锁（左卡亮黄边框显著高于右卡 + 绿叶图标像素）+ 左卡 OCR 校验
        vis = verified["visual"]
        if not vis["border_ok"]:
            self._cancel_stamina_popup(verified, "stamina_cancel_border_lock_failed")
            raise ExpeditionSafetyError(
                "SKYSTONE_SELECTION_DETECTED",
                (
                    f"左卡亮黄选中边框硬锁未通过（left_yellow={vis['left_yellow']} "
                    f"right_yellow={vis['right_yellow']}），疑似误选中右卡天空石，已强制取消"
                ),
                {"visual": vis, "left_text": verified["left_text"]},
            )
        if not vis["leaf_icon_ok"]:
            self._cancel_stamina_popup(verified, "stamina_cancel_leaf_icon_failed")
            raise ExpeditionSafetyError(
                "STAMINA_LEAF_ICON_MISMATCH",
                f"左卡绿叶图标像素不足（leaf_green={vis['leaf_green']} < {STAMINA_LEAF_GREEN_MIN_PX}），已强制取消",
                {"visual": vis},
            )
        leif_held_verified = verified.get("leif_held")
        if leif_held_verified is None or leif_held_verified <= 0:
            self._cancel_stamina_popup(verified, "stamina_cancel_leif_zero_after_select")
            return False, "LEIFS_DEPLETED"
        if not verified["left_has_80"] or verified["left_has_60_mismatch"]:
            self._cancel_stamina_popup(verified, "stamina_cancel_left_ocr_mismatch")
            raise ExpeditionSafetyError(
                "STAMINA_LEFT_CARD_MISMATCH",
                f"左卡 OCR 未匹配 80 体力或疑似错位含 60（left_text={verified['left_text']!r}），已强制取消",
                {"left_text": verified["left_text"]},
            )
        if verified["left_forbidden_hits"] or verified["confirm_forbidden_hits"]:
            hits = sorted(set(verified["left_forbidden_hits"] + verified["confirm_forbidden_hits"]))
            self._cancel_stamina_popup(verified, "stamina_cancel_forbidden_confirm")
            raise ExpeditionSafetyError(
                "SKYSTONE_CONFIRM_BLOCKED",
                f"行动力弹窗左卡或购买按钮命中禁词 {hits}，已强制取消",
                {"forbidden_hits": hits, "ocr_text": verified["full_text"]},
            )

        buy_box = verified.get("buy_box")
        buy_xy = (
            (int(buy_box["cx"]), int(buy_box["cy"]))
            if buy_box is not None
            else tuple(sc["buy_btn"])
        )
        if self.leifs_used >= self.max_leifs:
            self._cancel_stamina_popup(verified, "stamina_cancel_leif_race_guard")
            return False, "LEIF_LIMIT_REACHED"

        # 3 重硬锁第 3 步：点击购买 (745, 550) -> 轮询确认弹窗关闭 -> 复核天空石未下降 -> 仅此时 leifs_used += 1
        self._safe_tap(buy_xy, f"stamina_buy_leif_{self.leifs_used + 1}")
        closed = self._wait_until(lambda: not self._is_stamina_popup_open(), max_polls=8)

        # 尝试从关闭后顶栏或仍未关闭的弹窗右侧复核天空石数量
        post_skystones: int | None = None
        if closed:
            post_skystones = self._read_top_skystones()
        else:
            still_info = classify_stamina_popup(self._last_boxes, frame=self._last_frame, stamina_coords=sc)
            post_skystones = still_info.get("skystone_held")
        if skystones_before_buy is not None and post_skystones is not None:
            self.skystones_before = (
                skystones_before_buy if self.skystones_before is None else self.skystones_before
            )
            self.skystones_after = post_skystones
            if post_skystones < skystones_before_buy:
                raise ExpeditionSafetyError(
                    "SKYSTONE_DECREASED_ABORT",
                    f"购后复核发现天空石减少（{skystones_before_buy} -> {post_skystones}），已紧急熔断！",
                    {"skystones_before": skystones_before_buy, "skystones_after": post_skystones},
                )
        if not closed:
            still_info = classify_stamina_popup(self._last_boxes, frame=self._last_frame, stamina_coords=sc)
            self._cancel_stamina_popup(still_info, "stamina_cancel_buy_not_closed")
            raise ExpeditionSafetyError(
                "STAMINA_BUY_NOT_CLOSED",
                "点击购买后行动力弹窗未关闭，已取消并中止（未计次防状态失真）",
                {"ocr_text": still_info["full_text"]},
            )

        self.leifs_used += 1
        self.leif_refill_log.append({
            "index": self.leifs_used,
            "max_leifs": self.max_leifs,
            "leif_held_before": leif_held_verified,
            "skystones_before": skystones_before_buy,
            "skystones_after": post_skystones,
            "visual": vis,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })
        self._emit(
            f"[expedition] 行动力不足，3 重硬锁校验通过，已消耗生命之叶 ({self.leifs_used}/{self.max_leifs}) "
            f"[left_y={vis['left_yellow']} right_y={vis['right_yellow']} leaf_g={vis['leaf_green']}]"
        )
        return True, ""

    # ------------------------------------------------------------------
    # 房间页 -> 准备战斗页 -> 战斗监控 -> 多步结算与领取全部结果
    # ------------------------------------------------------------------

    def _dismiss_room_unavailable_popup(self) -> None:
        ok_box = find_box_by_keywords(
            self._last_boxes,
            ("点击关闭", "确认", "关闭"),
            min_y=360,
            max_y=640,
            exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
        )
        ok_xy = (
            (int(ok_box["cx"]), int(ok_box["cy"]))
            if ok_box is not None
            else tuple(self.coords["room"]["sweep_confirm_btn"])
        )
        self._tap_and_wait_arrival(
            ok_xy,
            "room_unavailable_confirm",
            lambda: not self._has_room_unavailable_notice(),
            fail_code="",
        )

    def _enter_room_from_recruit(self, candidate: dict[str, Any]) -> str:
        """点击招募条目「入场」，优先判半透明不可用弹窗再判房间页，防被背景文字遮蔽。"""
        enter_xy = tuple(candidate["enter_xy"])
        self._tap_and_wait_arrival(
            enter_xy,
            f"recruit_enter_lv{candidate['level']}",
            lambda: self._has_room_unavailable_notice() or self._is_on_room_page(),
            fail_code="PAGE_TRANSITION_TIMEOUT",
            fail_message="点击远征「入场」后进入房间页超时",
        )
        # 弹窗优先级严格高于背景房间文字
        if self._has_room_unavailable_notice():
            self._dismiss_room_unavailable_popup()
            return "UNAVAILABLE"
        return "ROOM"

    def _try_sweep_in_room(
        self,
        boss_info: dict[str, Any],
        candidate: dict[str, Any],
        run_index: int,
    ) -> dict[str, Any] | None:
        """若 --allow-sweep 开启且房间页扫荡亮起并有赛季最高伤害记录，执行扫荡。"""
        if not self.allow_sweep:
            return None
        sweep_roi = tuple(self.coords["room"]["sweep_roi"])
        if not is_sweep_available(self._last_frame, self._last_boxes, sweep_roi):
            return None

        t0 = self._clock_fn()
        leifs_before = self.leifs_used
        self._safe_tap(tuple(self.coords["room"]["sweep_btn"]), f"room_sweep_{boss_info['boss_id']}")
        frame, boxes = self._refresh_screen()

        if classify_stamina_popup(boxes, frame=frame, stamina_coords=self.coords["stamina"])["is_stamina_popup"]:
            refilled, stop_reason = self._handle_stamina_popup(boxes, frame=frame)
            if not refilled:
                return {"_stop_reason": stop_reason}
            self._safe_tap(tuple(self.coords["room"]["sweep_btn"]), f"room_sweep_after_leif_{boss_info['boss_id']}")
            _, boxes = self._refresh_screen()

        # 确认按钮严格限定在弹窗按钮 ROI 内且仅匹配确认/确定（严禁点中正文里的「扫荡」）
        sc_roi = tuple(self.coords["room"]["sweep_confirm_roi"])
        confirm_box = find_box_by_keywords(
            boxes,
            ("确认", "确定"),
            min_x=sc_roi[0],
            max_x=sc_roi[2],
            min_y=sc_roi[1],
            max_y=sc_roi[3],
            exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
        )
        if confirm_box is None:
            # 灰态扫荡点击无效且未进结算页：严禁假报 SWEEP_DONE，返回 None 无缝回退正常准备战斗
            if not detect_settlement_state(self._last_boxes)["settled"]:
                self._emit(
                    f"[expedition] {boss_info['boss_zh']} 扫荡未弹出确认框（疑似灰态/未达门槛），回退正常进战"
                )
                return None
        else:
            self._safe_tap((int(confirm_box["cx"]), int(confirm_box["cy"])), "room_sweep_confirm")
            arrived = self._wait_until(
                lambda: (
                    detect_settlement_state(self._last_boxes)["settled"]
                    or not self._is_on_room_page()
                ),
                timeout_s=max(5.0, self.transition_timeout_s),
                max_polls=16,
            )
            if not arrived and self._is_on_room_page():
                self._emit(f"[expedition] {boss_info['boss_zh']} 扫荡确认后仍停留在房间页，回退正常进战")
                return None

        settle_info = detect_settlement_state(self._last_boxes)
        if settle_info["settled"] or self._is_on_room_page():
            self._exit_settlement()

        duration_s = round(max(0.0, self._clock_fn() - t0), 2)
        return {
            "run_index": run_index,
            "boss_id": boss_info["boss_id"],
            "boss_zh": boss_info["boss_zh"],
            "level": int(candidate["level"]),
            "source_tab": str(candidate.get("source_tab", "public")),
            "team_id": int(boss_info["team_id"]),
            "sweep_used": True,
            "leifs_used_this_run": self.leifs_used - leifs_before,
            "duration_s": duration_s,
            "damage": settle_info.get("damage"),
            "outcome": "SWEEP_DONE",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }

    def _select_team_on_prep(self, team_id: int) -> None:
        """在准备战斗页切换到指定首领队并通过 5 槽相对高亮像素校验选中态（有帧无自定义队名时 0 OCR）。"""
        team_slots = self.coords["prep"]["team_slots"]
        slot_xy = tuple(team_slots[int(team_id)])
        title_roi = tuple(self.coords["prep"]["team_title_roi"])
        need_ocr = (self._last_frame is None) or bool(self.team_names)
        self._tap_and_wait_arrival(
            slot_xy,
            f"prep_select_team_{team_id}",
            lambda: is_team_slot_highlighted(
                self._last_frame,
                self._last_boxes,
                int(team_id),
                team_slots,
                team_title_roi=title_roi,
                custom_team_names=self.team_names,
            ),
            fail_code="TEAM_SELECT_TIMEOUT",
            fail_message=f"切换远征队 {team_id} 相对高亮校验超时（未选中或疑似卡顿吞点）",
            use_ocr=need_ocr,
        )

    def _start_battle_with_stamina_guard(self, boss_info: dict[str, Any]) -> tuple[bool, str]:
        """点击「战斗开始 (1110,668)」：离开准备页即进入被动加载等待，严禁重按误触 S3/灵魂燃烧。"""
        start_xy = tuple(self.coords["prep"]["start_battle_btn"])
        for _cycle in range(2):
            left_prep = False
            attempts = 1 + self.max_lag_retries
            for attempt in range(attempts):
                if attempt > 0:
                    self.lag_retries += 1
                tap_label = (
                    f"prep_start_battle_{boss_info['boss_id']}"
                    if attempt == 0
                    else f"prep_start_battle_{boss_info['boss_id']}_retry{attempt}"
                )
                self._safe_tap(start_xy, tap_label)
                # 仅等待离开准备页或出现体力/网络异常/不可用弹窗；一旦离开准备页绝不重按 (1110,668)
                changed = self._wait_until(
                    lambda: (
                        self._is_stamina_popup_open()
                        or self._has_network_error_popup()
                        or self._has_room_unavailable_notice()
                        or not self._is_on_prep_page()
                    ),
                    max_polls=8,
                )
                if changed:
                    left_prep = True
                    break

            if not left_prep:
                raise ExpeditionSafetyError(
                    "PAGE_TRANSITION_TIMEOUT",
                    f"{boss_info['boss_zh']} 点击「战斗开始」后仍停留在准备页",
                )

            if self._is_stamina_popup_open():
                refilled, stop_reason = self._handle_stamina_popup(self._last_boxes, frame=self._last_frame)
                if not refilled:
                    return False, stop_reason
                continue

            if self._has_network_error_popup():
                ocr_txt = join_boxes_text(self._last_boxes)
                raise ExpeditionSafetyError(
                    "NETWORK_ERROR_POPUP",
                    f"{boss_info['boss_zh']} 点击「战斗开始」后检测到网络异常弹窗: {ocr_txt}",
                    {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                )

            if self._has_room_unavailable_notice():
                self._dismiss_room_unavailable_popup()
                return False, "ROOM_UNAVAILABLE"

            # 已离开准备页：零点击被动等待加载过场结束进入战斗/结算（连续 2 帧网络异常弹窗防抖立即中止，防单帧弱网抖动误判）
            net_err_streak = 0

            def _battle_load_ready_or_net_err() -> bool:
                nonlocal net_err_streak
                if self._is_stamina_popup_open():
                    net_err_streak = 0
                    return True
                if self._has_network_error_popup():
                    net_err_streak += 1
                    return net_err_streak >= 2
                net_err_streak = 0
                return self._is_in_battle_or_settled() or self._has_room_unavailable_notice()

            loaded = self._wait_until(
                _battle_load_ready_or_net_err,
                timeout_s=self.battle_load_timeout_s,
                max_polls=30,
            )
            if not loaded:
                if self._has_network_error_popup():
                    ocr_txt = join_boxes_text(self._last_boxes)
                    raise ExpeditionSafetyError(
                        "NETWORK_ERROR_POPUP",
                        f"{boss_info['boss_zh']} 进战加载期间检测到网络异常弹窗: {ocr_txt}",
                        {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                    )
                raise ExpeditionSafetyError(
                    "BATTLE_LOAD_TIMEOUT",
                    f"{boss_info['boss_zh']} 离开准备页后超过 {self.battle_load_timeout_s:.1f}s 未完成进战加载",
                )
            if self._is_stamina_popup_open():
                refilled, stop_reason = self._handle_stamina_popup(self._last_boxes, frame=self._last_frame)
                if not refilled:
                    return False, stop_reason
                continue
            if self._has_network_error_popup():
                ocr_txt = join_boxes_text(self._last_boxes)
                raise ExpeditionSafetyError(
                    "NETWORK_ERROR_POPUP",
                    f"{boss_info['boss_zh']} 进战加载期间检测到网络异常弹窗: {ocr_txt}",
                    {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                )
            if self._has_room_unavailable_notice():
                self._dismiss_room_unavailable_popup()
                return False, "ROOM_UNAVAILABLE"
            return True, ""

        raise ExpeditionSafetyError(
            "STAMINA_REFILL_LOOP",
            "使用生命之叶补体后仍连续弹出体力不足，已 Fail-Closed 中止",
        )

    def _ensure_auto_battle_enabled(self, auto_state: dict[str, Any]) -> bool:
        """双帧旋转校验 + 连续 2 次静态战斗 HUD 门禁：旋转中绝不误关，静止停滞单场最多点 1 次 (1126,36)。"""
        if auto_state.get("tapped"):
            return False
        if not self._last_boxes:
            return False
        hud_active = is_in_battle_hud(self._last_boxes) or any(
            k in join_boxes_text(self._last_boxes).upper() for k in BATTLE_HUD_KEYWORDS
        )
        if not hud_active:
            return False

        cur_dmg = _extract_battle_hud_damage(self._last_boxes)
        prev_dmg = auto_state.get("last_hud_damage")
        if cur_dmg is not None:
            auto_state["last_hud_damage"] = cur_dmg
            if prev_dmg is not None and cur_dmg > prev_dmg:
                auto_state["static_streak"] = 0
                return False

        auto_roi = tuple(self.coords["battle"]["auto_battle_roi"])
        auto_btn = tuple(self.coords["battle"]["auto_battle_btn"])
        if is_auto_battle_enabled(self._last_frame, self._last_boxes, auto_roi):
            auto_state["static_streak"] = 0
            return False

        # 隔 0.35s 采第 2 帧校验 🔄A 白色旋转箭头（旋转中绝不误点）
        frame2 = None
        if self.driver is not None and self._last_frame is not None:
            self._sleep_fn(AUTO_BATTLE_SPIN_SAMPLE_DELAY_S)
            frame2 = self.driver.snap()
        if frame2 is not None and is_auto_battle_enabled(
            self._last_frame, self._last_boxes, auto_roi, frame2=frame2
        ):
            auto_state["static_streak"] = 0
            return False

        auto_state["static_streak"] = int(auto_state.get("static_streak", 0)) + 1
        if auto_state["static_streak"] >= 2:
            self._safe_tap(auto_btn, "battle_enable_auto")
            auto_state["tapped"] = True
            return True
        return False

    def _ensure_auto_battle_enabled_pixels(self, auto_state: dict[str, Any]) -> bool:
        """战斗零全屏 OCR 模式的纯像素自动战斗校验（0.35s 双帧旋转检测 + 连续 2 次静态才点 1 次）。"""
        if auto_state.get("tapped") or self._last_frame is None:
            return False
        auto_roi = tuple(self.coords["battle"]["auto_battle_roi"])
        auto_btn = tuple(self.coords["battle"]["auto_battle_btn"])
        if is_auto_battle_enabled(self._last_frame, (), auto_roi):
            auto_state["static_streak"] = 0
            return False
        frame2 = None
        if self.driver is not None:
            self._sleep_fn(AUTO_BATTLE_SPIN_SAMPLE_DELAY_S)
            frame2 = self.driver.snap()
        if frame2 is not None and is_auto_battle_enabled(self._last_frame, (), auto_roi, frame2=frame2):
            auto_state["static_streak"] = 0
            return False
        auto_state["static_streak"] = int(auto_state.get("static_streak", 0)) + 1
        if auto_state["static_streak"] >= 2:
            self._safe_tap(auto_btn, "battle_enable_auto")
            auto_state["tapped"] = True
            return True
        return False

    def _detect_settlement_fast_micro_ocr(
        self,
        *,
        allow_title_only: bool = False,
    ) -> dict[str, Any] | None:
        """战斗血条消失后用 13ms 微裁 ocr_line 秒识结算页（默认需列表按钮或标题+伤害，防狂暴化首帧误判）。"""
        if self.driver is None or self._last_frame is None:
            return None
        list_txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["settle_list_roi"]), img=self._last_frame) or ""
        ).strip()
        title_txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["settle_title_roi"]), img=self._last_frame) or ""
        ).strip()
        combined = f"{title_txt} | {list_txt}".strip(" |")
        if any(k in combined for k in NETWORK_ERROR_KEYWORDS):
            return {
                "settled": False,
                "network_error": True,
                "in_battle_hud": False,
                "outcome": "NETWORK_ERROR",
                "damage": None,
                "action_box": None,
                "strong_hits": [],
                "full_text": combined,
            }
        has_list_btn = ("远征队列表" in list_txt) or ("离开" in list_txt)
        title_lower = title_txt.lower()
        title_markers = (
            "狂暴化",
            "讨伐成功",
            "讨伐失败",
            "战斗胜利",
            "战斗失败",
            "战斗结果",
            "远征队结果",
            "胜利",
            "失败",
        )
        has_title = any(k in title_txt for k in title_markers) or ("result" in title_lower)
        if not (has_list_btn or has_title):
            return None

        dmg_txt = str(
            self.driver.ocr_line(tuple(EXP_PIXEL_ROIS["settle_damage_roi"]), img=self._last_frame) or ""
        ).strip()
        damage = _parse_grouped_damage_int(dmg_txt)
        if damage is None and dmg_txt.isdigit():
            damage = int(dmg_txt)

        if not has_list_btn and not (has_title and (damage is not None or allow_title_only)):
            return None

        outcome = "SETTLED"
        if "胜利" in title_txt or "讨伐成功" in title_txt:
            outcome = "VICTORY"
        elif "失败" in title_txt or "全灭" in title_txt:
            outcome = "DEFEAT"
        elif "狂暴化" in title_txt:
            outcome = "ENRAGED"

        list_xy = tuple(self.coords["settle"]["list_btn"])
        action_box: dict[str, Any] | None = None
        if has_list_btn:
            action_box = {
                "text": list_txt or "远征队列表",
                "cx": int(list_xy[0]),
                "cy": int(list_xy[1]),
            }
        synth_boxes: list[dict[str, Any]] = []
        if title_txt:
            synth_boxes.append({"text": title_txt, "cx": 640, "cy": 188})
        if dmg_txt:
            synth_boxes.append({"text": "伤害量", "cx": 640, "cy": 333})
            synth_boxes.append({"text": dmg_txt, "cx": 640, "cy": 385})
        if action_box is not None:
            synth_boxes.append(action_box)
        self._last_boxes = synth_boxes

        return {
            "settled": True,
            "network_error": False,
            "in_battle_hud": False,
            "outcome": outcome,
            "damage": damage,
            "action_box": action_box,
            "strong_hits": [k for k in title_markers if k in title_txt],
            "full_text": f"{title_txt} | {dmg_txt} | {list_txt}".strip(" |"),
        }

    def _monitor_battle_until_settled(self) -> dict[str, Any]:
        """监控战斗：首领绿血条存在时 0 次全屏 ocr_boxes()，血条消失微裁秒识结算，兼容旧单测。"""
        auto_state: dict[str, Any] = {
            "tapped": False,
            "static_streak": 0,
            "last_hud_damage": None,
        }
        pixel_battle_seen = False
        low_hp_streak = 0
        mid_hp_streak = 0
        ocr_net_err_streak = 0
        if self._last_frame is None and not self._last_boxes and self.driver is not None:
            self._refresh_frame_only()

        deadline = self._clock_fn() + max(0.0, self.battle_timeout_s)
        max_polls = (
            max(5, int(self.battle_timeout_s / max(self.battle_poll_interval_s, 0.05)) + 5)
            if self.battle_poll_interval_s > 0
            else 50
        )
        for poll_idx in range(max_polls):
            px = (
                classify_screen_pixels(self._last_frame, self.coords)
                if self._last_frame is not None
                else classify_screen_pixels(None)
            )
            self._last_pixel_info = px
            use_pixel_only_refresh = False

            if px["available"] and px["hp_green"] >= PIXEL_BATTLE_HP_GREEN_MIN_PX:
                pixel_battle_seen = True
                low_hp_streak = 0
                mid_hp_streak = 0
                use_pixel_only_refresh = True
                self._ensure_auto_battle_enabled_pixels(auto_state)
            elif pixel_battle_seen and px["available"] and px["hp_green"] < PIXEL_BATTLE_HP_GREEN_LOW_PX:
                use_pixel_only_refresh = True
                mid_hp_streak = 0
                low_hp_streak += 1
                fast_settle = self._detect_settlement_fast_micro_ocr(allow_title_only=(low_hp_streak >= 2))
                if fast_settle is not None:
                    if fast_settle.get("settled"):
                        return fast_settle
                    if fast_settle.get("network_error"):
                        self._emit(
                            f"[expedition] 战斗监控微裁检测到网络断线/重连弹窗，已中止: {fast_settle['full_text']}"
                        )
                        raise ExpeditionSafetyError(
                            "NETWORK_ERROR_POPUP",
                            f"战斗监控检测到网络断线/重连弹窗，已 Fail-Closed 中止: {fast_settle['full_text']}",
                            {"last_ocr": fast_settle["full_text"]},
                        )
                elif low_hp_streak >= 3:
                    self._refresh_screen()
                    fallback_settle = detect_settlement_state(self._last_boxes)
                    if fallback_settle["settled"]:
                        return fallback_settle
                    if fallback_settle.get("network_error"):
                        self._emit(
                            f"[expedition] 战斗监控全屏兜底检测到网络断线/重连弹窗，已中止: {fallback_settle['full_text']}"
                        )
                        raise ExpeditionSafetyError(
                            "NETWORK_ERROR_POPUP",
                            f"战斗监控检测到网络断线/重连弹窗，已 Fail-Closed 中止: {fallback_settle['full_text']}",
                            {"last_ocr": fallback_settle["full_text"]},
                        )
                    low_hp_streak = 0
            elif pixel_battle_seen and px["available"]:
                use_pixel_only_refresh = True
                mid_hp_streak += 1
                if mid_hp_streak >= 3:
                    self._refresh_screen()
                    if self._has_network_error_popup():
                        ocr_txt = join_boxes_text(self._last_boxes)
                        self._emit(
                            f"[expedition] 战斗监控中段血条复查检测到网络断线/重连弹窗，已中止: {ocr_txt}"
                        )
                        raise ExpeditionSafetyError(
                            "NETWORK_ERROR_POPUP",
                            f"战斗监控中段血条复查检测到网络断线/重连弹窗，已 Fail-Closed 中止: {ocr_txt}",
                            {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                        )
                    mid_settle = detect_settlement_state(self._last_boxes)
                    if mid_settle["settled"]:
                        return mid_settle
                    mid_hp_streak = 0
            elif self._last_boxes:
                settle = detect_settlement_state(self._last_boxes)
                if settle["settled"]:
                    return settle
                if settle.get("network_error"):
                    ocr_net_err_streak += 1
                    if ocr_net_err_streak >= 2:
                        self._emit(
                            f"[expedition] 战斗监控连续检测到网络断线/重连弹窗，已中止: {settle['full_text']}"
                        )
                        raise ExpeditionSafetyError(
                            "NETWORK_ERROR_POPUP",
                            f"战斗监控检测到网络断线/重连弹窗，已 Fail-Closed 中止: {settle['full_text']}",
                            {"last_ocr": settle["full_text"]},
                        )
                else:
                    ocr_net_err_streak = 0
                    self._ensure_auto_battle_enabled(auto_state)

            if self.battle_poll_interval_s > 0:
                if self._clock_fn() >= deadline:
                    break
                self._sleep_fn(self.battle_poll_interval_s)
            elif poll_idx >= max_polls - 1:
                break
            if use_pixel_only_refresh:
                self._refresh_frame_only()
            else:
                self._refresh_screen()

        if self.driver is not None:
            self._refresh_screen()
            if self._has_network_error_popup():
                ocr_txt = join_boxes_text(self._last_boxes)
                raise ExpeditionSafetyError(
                    "NETWORK_ERROR_POPUP",
                    f"战斗监控超时复查检测到网络断线/重连弹窗，已中止: {ocr_txt}",
                    {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                )
        raise ExpeditionSafetyError(
            "BATTLE_MONITOR_TIMEOUT",
            f"远征战斗监控超过 {self.battle_timeout_s:.1f}s 未检测到结算页",
            {"last_ocr": join_boxes_text(self._last_boxes)},
        )

    def _exit_settlement(self, *, max_steps: int = 8) -> None:
        """多步结算安全退回：强校验真正离开结算页（严禁结算淡入金光或右下绿确认键提前返回）。"""
        pixel_driven = False
        for step in range(max_steps):
            still_settle_micro = self._has_settle_list_micro_hint()
            if still_settle_micro or (
                self._last_pixel_info.get("available")
                and (
                    self._last_pixel_info.get("map_green", 0) >= PIXEL_MAP_GREEN_MIN_PX
                    or self._last_pixel_info.get("active_tab") is not None
                )
            ):
                pixel_driven = True
            if not still_settle_micro and (self._is_on_recruit_page_fast() or self._is_on_map_page_fast()):
                return
            if (
                not still_settle_micro
                and self._is_on_room_page()
                and not detect_settlement_state(self._last_boxes)["settled"]
            ):
                self._tap_and_wait_arrival(
                    tuple(self.coords["room"]["back_btn"]),
                    "settle_room_back_to_recruit",
                    lambda: (
                        not self._has_settle_list_micro_hint()
                        and (self._is_on_recruit_page_fast() or self._is_on_map_page_fast())
                    ),
                    fail_code="SETTLE_EXIT_TIMEOUT",
                    fail_message="结算后落回房间页，退回招募页超时",
                )
                return

            settle = detect_settlement_state(self._last_boxes)
            if settle.get("network_error"):
                raise ExpeditionSafetyError(
                    "NETWORK_ERROR_POPUP",
                    f"结算退回期间检测到网络断线/重连弹窗，已 Fail-Closed 中止: {settle['full_text']}",
                )
            action_box = settle.get("action_box")
            if action_box is not None:
                tap_xy = (int(action_box["cx"]), int(action_box["cy"]))
                tap_label = f"settle_exit_step_{step + 1}"
            elif still_settle_micro:
                tap_xy = tuple(self.coords["settle"]["list_btn"])
                tap_label = f"settle_exit_step_{step + 1}"
            else:
                tap_xy = tuple(self.coords["settle"]["center_tap"])
                tap_label = f"settle_advance_center_{step + 1}"
            prev_sig = join_boxes_text(self._last_boxes)
            prev_had_list_btn = still_settle_micro
            self._safe_tap(tap_xy, tap_label)

            def _settle_advanced() -> bool:
                px = self._last_pixel_info
                if px.get("available"):
                    has_list_now = self._has_settle_list_micro_hint()
                    if (not has_list_now) and (self._is_on_recruit_page_fast() or self._is_on_map_page_fast()):
                        return True
                    if (not prev_had_list_btn) and has_list_now:
                        return True
                    if pixel_driven:
                        return False
                if self.driver is not None and self._last_frame is not None:
                    self._last_boxes = self.driver.ocr_boxes(self._last_frame)
                return (
                    self._is_on_recruit_page()
                    or self._is_on_map_page()
                    or self._is_on_room_page()
                    or (join_boxes_text(self._last_boxes) != prev_sig)
                )

            self._wait_until(
                _settle_advanced,
                timeout_s=min(6.0, self.transition_timeout_s),
                max_polls=15,
                use_ocr=False,
            )

        if not self._has_settle_list_micro_hint() and (
            self._is_on_recruit_page_fast() or self._is_on_map_page_fast()
        ):
            return
        if self._is_on_room_page():
            self._tap_and_wait_arrival(
                tuple(self.coords["room"]["back_btn"]),
                "settle_room_back_final",
                lambda: (
                    not self._has_settle_list_micro_hint()
                    and (self._is_on_recruit_page_fast() or self._is_on_map_page_fast())
                ),
                fail_code="SETTLE_EXIT_TIMEOUT",
                fail_message="结算后从房间页退回招募页超时",
            )
            return
        if self.driver is not None:
            self._refresh_screen()
            if self._has_network_error_popup():
                ocr_txt = join_boxes_text(self._last_boxes)
                raise ExpeditionSafetyError(
                    "NETWORK_ERROR_POPUP",
                    f"结算退回超时复查检测到网络断线/重连弹窗，已中止: {ocr_txt}",
                    {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                )
        raise ExpeditionSafetyError(
            "SETTLE_EXIT_TIMEOUT",
            f"连续 {max_steps} 步结算点击后仍未返回招募页或远征地图",
            {"last_ocr": join_boxes_text(self._last_boxes)},
        )

    def _return_to_map_from_recruit(self) -> None:
        if self._is_on_map_page_fast():
            return

        def _arrived_map() -> bool:
            px = self._last_pixel_info
            if px.get("available"):
                if (
                    px["map_green"] >= PIXEL_MAP_GREEN_MIN_PX
                    and px["frame_mean"] >= PIXEL_MAP_MIN_FRAME_MEAN
                    and px["slot_blue"] < PIXEL_PREP_SLOT_BLUE_MIN_PX
                    and px["hp_green"] < PIXEL_BATTLE_HP_GREEN_MIN_PX
                    and self._verify_map_bottom_right_micro_ocr()
                ):
                    return True
                if px["map_green"] < PIXEL_MAP_GREEN_MIN_PX and px["active_tab"] is not None:
                    return False
            if self.driver is not None and self._last_frame is not None:
                self._last_boxes = self.driver.ocr_boxes(self._last_frame)
            return self._is_on_map_page()

        self._tap_and_wait_arrival(
            tuple(self.coords["recruit"]["back_btn"]),
            "recruit_back_to_map",
            _arrived_map,
            fail_code="RETURN_MAP_TIMEOUT",
            fail_message="从招募列表返回远征主地图超时",
            use_ocr=False,
        )

    def _enter_boss_recruit_from_map(self, boss_info: dict[str, Any]) -> None:
        def _arrived_recruit() -> bool:
            px = self._last_pixel_info
            if px.get("available"):
                if (
                    px["map_green"] >= PIXEL_MAP_GREEN_MIN_PX
                    and px["frame_mean"] >= PIXEL_MAP_MIN_FRAME_MEAN
                ):
                    return False
                if px["active_tab"] is not None:
                    return self._is_on_recruit_page_fast()
            if self.driver is not None and self._last_frame is not None:
                self._last_boxes = self.driver.ocr_boxes(self._last_frame)
            return self._is_on_recruit_page()

        self._tap_and_wait_arrival(
            tuple(boss_info["tap"]),
            f"map_open_{boss_info['boss_id']}",
            _arrived_recruit,
            fail_code="ENTER_RECRUIT_TIMEOUT",
            fail_message=f"点击首领 {boss_info['boss_zh']} 进入招募列表超时",
            use_ocr=False,
        )

    def claim_all_results_on_map(self) -> bool:
        """在远征主地图点击「查看全部结果 (861, 665)」领奖：轮询等待弹窗弹出并确认彻底关闭回干净主地图。"""
        if not self._is_on_map_page():
            self._refresh_screen()
        if not self._is_on_map_page():
            return False

        self._safe_tap(tuple(self.coords["map"]["claim_all_btn"]), "map_claim_all_results")
        self.claim_all_count += 1
        self.runs_since_claim = 0

        btn_roi = tuple(self.coords["map"]["claim_modal_btn_roi"])
        close_fallback_xy = tuple(self.coords["map"]["claim_close_btn"])

        def _inspect_claim_modal(
            boxes: Sequence[dict[str, Any]],
        ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, bool]:
            modal_btn = find_box_by_keywords(
                boxes,
                ("全部领取", "领取", "确认", "关闭"),
                min_x=btn_roi[0],
                max_x=btn_roi[2],
                min_y=btn_roi[1],
                max_y=btn_roi[3],
                exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
            )
            close_hint_box = find_box_by_keywords(
                boxes,
                ("点击关闭",),
                min_y=620,
                max_y=720,
                exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
            )
            top_title_box = find_box_by_keywords(boxes, ("查看全部结果",), min_y=0, max_y=220)
            full_text = join_boxes_text(boxes)
            modal_visible = (
                modal_btn is not None
                or close_hint_box is not None
                or top_title_box is not None
                or any(k in full_text for k in CLAIM_MODAL_KEYWORDS)
            )
            return modal_btn, close_hint_box, top_title_box, modal_visible

        def _is_claim_modal_open() -> bool:
            _, _, _, modal_visible = _inspect_claim_modal(self._last_boxes)
            return bool(modal_visible or not self._is_on_map_page())

        def _is_claim_modal_closed() -> bool:
            modal_btn, close_hint_box, top_title_box, modal_visible = _inspect_claim_modal(self._last_boxes)
            return (
                modal_btn is None
                and close_hint_box is None
                and top_title_box is None
                and (not modal_visible)
                and self._is_on_map_page()
            )

        # 极速模式下 tap_wait_s=0.15s，服务端返回「查看全部结果」弹窗通常需 0.8~1.5s，先轮询等待弹窗弹出
        modal_appeared = self._wait_until(
            _is_claim_modal_open,
            timeout_s=min(2.5, self.transition_timeout_s),
            interval_s=min(0.25, self.transition_poll_s) if self.transition_poll_s > 0 else 0.0,
            max_polls=4 if self.transition_poll_s <= 0 else 10,
            min_polls=2,
        )

        if modal_appeared:
            for step in range(4):
                if step > 0:
                    self._refresh_screen()
                boxes = self._last_boxes
                modal_btn, close_hint_box, top_title_box, modal_visible = _inspect_claim_modal(boxes)
                if modal_btn is not None:
                    self._safe_tap((int(modal_btn["cx"]), int(modal_btn["cy"])), f"claim_all_step_{step + 1}")
                    if self._wait_until(
                        _is_claim_modal_closed,
                        timeout_s=min(3.0, self.transition_timeout_s),
                        max_polls=6,
                    ):
                        break
                elif close_hint_box is not None:
                    self._safe_tap(
                        (int(close_hint_box["cx"]), int(close_hint_box["cy"])),
                        f"claim_all_click_close_{step + 1}",
                    )
                    if self._wait_until(
                        _is_claim_modal_closed,
                        timeout_s=min(3.0, self.transition_timeout_s),
                        max_polls=6,
                    ):
                        break
                elif top_title_box is not None:
                    self._safe_tap(close_fallback_xy, f"claim_all_close_fallback_{step + 1}")
                    if self._wait_until(
                        _is_claim_modal_closed,
                        timeout_s=min(3.0, self.transition_timeout_s),
                        max_polls=6,
                    ):
                        break
                elif modal_visible or not self._is_on_map_page():
                    self._safe_tap(tuple(self.coords["map"]["claim_confirm_btn"]), f"claim_all_fallback_{step + 1}")
                    if self._wait_until(
                        _is_claim_modal_closed,
                        timeout_s=min(3.0, self.transition_timeout_s),
                        max_polls=6,
                    ):
                        break
                else:
                    break

        self._emit(f"[expedition] 已执行「查看全部结果」领取奖励（累计第 {self.claim_all_count} 次）")
        return True

    def _format_single_run_report(self, record: dict[str, Any]) -> str:
        src_zh = "非公开招募" if record.get("source_tab") == "private" else "公开招募"
        mode_zh = "扫荡" if record.get("sweep_used") else "进战"
        dmg_part = f" 伤害={record['damage']:,}" if isinstance(record.get("damage"), int) else ""
        return (
            f"[远征战报 #{record['run_index']}/{self.max_runs}] "
            f"首领={record['boss_zh']}({record['boss_id']}) 阶段={record['level']} "
            f"来源={src_zh} 队伍={record['team_id']} 方式={mode_zh} "
            f"耗时={record['duration_s']:.1f}s 本场用叶={record['leifs_used_this_run']} "
            f"(累计用叶={self.leifs_used}/{self.max_leifs}){dmg_part} 结算={record['outcome']}"
        )

    def _persist_checkpoint(self, stop_reason: str) -> None:
        if self.dry_run or not self.checkpoint_path:
            return
        save_checkpoint(
            self.checkpoint_path,
            {
                "schema_version": EXPEDITION_SCHEMA_VERSION,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "stop_reason": stop_reason,
                "runs_completed": len(self.runs),
                "leifs_used": self.leifs_used,
                "skystones_before": self.skystones_before,
                "skystones_after": self.skystones_after,
                "claim_all_count": self.claim_all_count,
                "lag_retries": self.lag_retries,
                "net_recoveries_used": self.net_recoveries_used,
                "reconnect_probes_total": self.reconnect_probes_total,
                "reconnect_wait_elapsed_s": round(self.reconnect_wait_elapsed_s, 4),
                "completed_room_keys": [
                    [boss_id, int(lv), disc] for boss_id, lv, disc in sorted(self.completed_room_keys)
                ],
                "runs": self.runs,
            },
        )

    def build_dry_run_summary(self) -> dict[str, Any]:
        """构造 dry-run 策略、首领映射、安全门禁与坐标预检摘要（严格 0 点击）。"""
        inv = verify_expedition_coordinate_invariants(self.coords)
        return {
            "schema_version": EXPEDITION_SCHEMA_VERSION,
            "mode": "dry_run",
            "ok": bool(inv["ok"]),
            "stop_reason": "DRY_RUN_PREVIEW",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "actions_executed": 0,
            "runs_completed": len(self.runs),
            "max_runs": self.max_runs,
            "leifs_used": self.leifs_used,
            "skystones_before": self.skystones_before,
            "skystones_after": self.skystones_after,
            "claim_all_count": self.claim_all_count,
            "lag_retries": 0,
            "net_recoveries_used": 0,
            "reconnect_probes_total": 0,
            "reconnect_wait_elapsed_s": 0.0,
            "strategy": {
                "boss_filter": self.boss_filter if self.boss_filter else ["all"],
                "allowed_levels": list(self.allowed_levels),
                "prefer_high_level": self.prefer_high_level,
                "fast_rotate": self.fast_rotate,
                "max_empty_cycles": self.max_empty_cycles,
                "tap_wait_s": self.tap_wait_s,
                "recruit_priority": ["private", "public"],
                "max_refreshes": self.max_refreshes,
                "refresh_wait_s": self.refresh_wait_s,
                "claim_interval": self.claim_interval,
                "allow_sweep": self.allow_sweep,
                "once_per_room": self.once_per_room,
                "skip_maxed": self.skip_maxed,
                "max_lag_retries": self.max_lag_retries,
                "max_unavailable_retries": self.max_unavailable_retries,
                "record_faults": self.record_faults,
                "auto_recover": self.auto_recover,
                "max_net_recoveries": self.max_net_recoveries,
                "wait_reconnect": self.wait_reconnect,
                "wait_reconnect_auto_promoted_net_recoveries": self._auto_promoted_net_recoveries,
                "reconnect_interval_s": self.reconnect_interval_s,
                "max_reconnect_wait_s": self.max_reconnect_wait_s,
                "max_reconnect_probes": self.max_reconnect_probes,
                "probe_url": (
                    er_rec._sanitize_probe_text(self.resolved_probe_url)
                    if (self.wait_reconnect or self.probe_url is not None)
                    else ""
                ),
                "proxy_configured": bool(self.resolved_proxy_url),
            },
            "team_map": dict(self.team_map),
            "team_names": dict(self.team_names),
            "boss_catalog": {
                bid: {
                    "name_zh": meta["name_zh"],
                    "element_zh": meta["element_zh"],
                    "team_id": int(self.team_map[bid]),
                }
                for bid, meta in EXP_BOSS_CATALOG.items()
            },
            "safety": dict(self.safety),
            "coordinate_invariants": inv,
            "detected_bosses": {},
            "runs": list(self.runs),
        }

    def build_error_report(self, exc: Exception) -> dict[str, Any]:
        """保留真实运行态（含已消耗生命之叶/已完成场次/天空石基线）生成异常审计报告。"""
        code = getattr(exc, "code", "RUNTIME_ERROR")
        ticket: dict[str, Any] | None = None
        if isinstance(exc, ExpeditionSafetyError) and not self.dry_run and self.record_faults:
            ticket = self.record_safety_fault(exc)
        report = self._build_final_report(ok=False, stop_reason=str(code), env_info=self.env_info)
        report["mode"] = "dry_run" if self.dry_run else "execute"
        report["code"] = str(code)
        report["error"] = ft.sanitize_text(str(exc))
        if ticket is not None:
            report["fault_ticket"] = {
                "fault_id": ticket["fault_id"],
                "fingerprint": ticket["fingerprint"],
                "count": ticket["count"],
            }
        return report

    def run(self) -> dict[str, Any]:
        """主执行入口：dry_run=True 返回完整策略摘要且 0 点击；dry_run=False 运行实机远征循环。"""
        if self.dry_run:
            return self.build_dry_run_summary()
        if self.driver is None:
            exc = ExpeditionSafetyError("DRIVER_MISSING", "执行模式（--execute）缺少实机 driver")
            self.record_safety_fault(exc)
            raise exc
        try:
            return self._run_execute_loop()
        except ExpeditionSafetyError as exc:
            self._persist_checkpoint(exc.code)
            self.record_safety_fault(exc)
            raise

    def _run_execute_loop(self) -> dict[str, Any]:
        assert self.driver is not None
        while True:
            try:
                self.env_info = self.driver.verify_env()
                self._refresh_screen()
                if not self._is_on_map_page():
                    if self._has_network_error_popup():
                        ocr_txt = join_boxes_text(self._last_boxes)
                        raise ExpeditionSafetyError(
                            "NETWORK_ERROR_POPUP",
                            f"进入远征前检测到网络异常弹窗: {ocr_txt}",
                            {"ocr_text": ocr_txt, "page_state": "NETWORK_ERROR"},
                        )
                    raise ExpeditionSafetyError(
                        "NOT_ON_EXPEDITION_MAP",
                        "请先进入远征主地图页面（含「查看全部结果」/「我的通缉传单」）后再执行",
                        {"ocr_text": join_boxes_text(self._last_boxes)},
                    )

                detected = self.scan_expedition_map()
                if not detected:
                    raise ExpeditionSafetyError("NO_BOSSES_DETECTED", "远征主地图未识别到任何当期首领卡片")

                queue = self._resolve_target_boss_queue(detected)
                if not queue:
                    return self._build_final_report(
                        ok=True,
                        stop_reason="ALL_TARGET_BOSSES_MAXED_OR_MISSING",
                        env_info=self.env_info,
                    )

                stop_reason = "MAX_RUNS_REACHED"
                boss_idx = 0
                empty_bosses_in_cycle = 0
                empty_cycles = 0
                skip_cd_on_rotate = self.fast_rotate and len(queue) > 1

                while len(self.runs) < self.max_runs:
                    if empty_bosses_in_cycle >= len(queue):
                        empty_cycles += 1
                        empty_bosses_in_cycle = 0
                        if empty_cycles >= self.max_empty_cycles:
                            stop_reason = "NO_CANDIDATES_ACROSS_ALL_BOSSES"
                            break
                        self._emit(
                            f"[expedition] 第 {empty_cycles}/{self.max_empty_cycles} 轮 3 远征均暂无房间，"
                            f"等待 {self.empty_cycle_wait_s:.1f}s 后继续下一轮极速轮转..."
                        )
                        if self.empty_cycle_wait_s > 0:
                            self._sleep_fn(self.empty_cycle_wait_s)

                    boss_info = queue[boss_idx % len(queue)]
                    self._enter_boss_recruit_from_map(boss_info)

                    found_any_for_boss = False
                    boss_stopped_globally = False
                    unavailable_streak = 0
                    excluded_candidates: set[tuple[Any, ...]] = set()
                    force_refresh_next = False

                    while len(self.runs) < self.max_runs:
                        if unavailable_streak >= self.max_unavailable_retries:
                            self._emit(
                                f"[expedition] {boss_info['boss_zh']} 连续 {unavailable_streak} 次房间不可用，轮转下一首领"
                            )
                            break

                        self._ensure_on_recruit_page_for_boss(boss_info)
                        candidate = self._find_candidate_with_refresh(
                            boss_info,
                            exclude_keys=excluded_candidates,
                            force_refresh_first=force_refresh_next,
                            skip_on_cooldown=skip_cd_on_rotate,
                        )
                        force_refresh_next = False
                        if candidate is None:
                            break

                        room_state = self._enter_room_from_recruit(candidate)
                        if room_state == "UNAVAILABLE":
                            unavailable_streak += 1
                            excluded_candidates.add(make_candidate_key(candidate))
                            if unavailable_streak >= 2:
                                force_refresh_next = True
                            continue

                        room_dedup_key = make_room_dedup_key(
                            boss_info["boss_id"], candidate.get("level"), str(candidate.get("discoverer", ""))
                        )
                        if self.once_per_room and has_already_participated_on_room(self._last_boxes):
                            self._emit(
                                f"[expedition] {boss_info['boss_zh']} 房间已有「我的排名」(ALREADY_PARTICIPATED)，跳过不打第 2 次"
                            )
                            unavailable_streak += 1
                            excluded_candidates.add(make_candidate_key(candidate))
                            if room_dedup_key is not None:
                                self.completed_room_keys.add(room_dedup_key)
                            self._ensure_on_recruit_page_for_boss(boss_info)
                            continue

                        run_index = len(self.runs) + 1
                        sweep_rec = self._try_sweep_in_room(boss_info, candidate, run_index)
                        if sweep_rec is not None:
                            if "_stop_reason" in sweep_rec:
                                stop_reason = str(sweep_rec["_stop_reason"])
                                boss_stopped_globally = True
                                break
                            unavailable_streak = 0
                            excluded_candidates.clear()
                            if room_dedup_key is not None:
                                self.completed_room_keys.add(room_dedup_key)
                            found_any_for_boss = True
                            empty_bosses_in_cycle = 0
                            empty_cycles = 0
                            self.runs.append(sweep_rec)
                            self.runs_since_claim += 1
                            self._emit(self._format_single_run_report(sweep_rec))
                            self._persist_checkpoint("IN_PROGRESS")
                        else:
                            self._tap_and_wait_arrival(
                                tuple(self.coords["room"]["prep_battle_btn"]),
                                f"room_prep_battle_{boss_info['boss_id']}",
                                lambda: self._has_room_unavailable_notice() or self._is_on_prep_page(),
                                fail_code="PAGE_TRANSITION_TIMEOUT",
                                fail_message="点击「准备战斗」后进入准备页超时",
                            )
                            if self._has_room_unavailable_notice():
                                self._dismiss_room_unavailable_popup()
                                unavailable_streak += 1
                                excluded_candidates.add(make_candidate_key(candidate))
                                force_refresh_next = True
                                self._ensure_on_recruit_page_for_boss(boss_info)
                                continue

                            if self.once_per_room and has_already_participated_on_prep(self._last_boxes):
                                self._emit(
                                    f"[expedition] {boss_info['boss_zh']} 准备页剩余次数 <3 (ALREADY_PARTICIPATED)，立即退出绝不重复战斗"
                                )
                                unavailable_streak += 1
                                excluded_candidates.add(make_candidate_key(candidate))
                                if room_dedup_key is not None:
                                    self.completed_room_keys.add(room_dedup_key)
                                self._ensure_on_recruit_page_for_boss(boss_info)
                                continue

                            self._select_team_on_prep(int(boss_info["team_id"]))

                            t0 = self._clock_fn()
                            leifs_before = self.leifs_used
                            started, reason = self._start_battle_with_stamina_guard(boss_info)
                            if not started:
                                if reason == "ROOM_UNAVAILABLE":
                                    unavailable_streak += 1
                                    excluded_candidates.add(make_candidate_key(candidate))
                                    force_refresh_next = True
                                    self._ensure_on_recruit_page_for_boss(boss_info)
                                    continue
                                stop_reason = reason or "OUT_OF_STAMINA"
                                boss_stopped_globally = True
                                break

                            settle = self._monitor_battle_until_settled()
                            duration_s = round(max(0.0, self._clock_fn() - t0), 2)
                            rec = {
                                "run_index": run_index,
                                "boss_id": boss_info["boss_id"],
                                "boss_zh": boss_info["boss_zh"],
                                "level": int(candidate["level"]),
                                "discoverer": str(candidate.get("discoverer", "")),
                                "source_tab": str(candidate.get("source_tab", "public")),
                                "team_id": int(boss_info["team_id"]),
                                "sweep_used": False,
                                "leifs_used_this_run": self.leifs_used - leifs_before,
                                "duration_s": duration_s,
                                "damage": settle.get("damage"),
                                "outcome": settle.get("outcome", "SETTLED"),
                                "timestamp": datetime.now().isoformat(timespec="seconds"),
                            }
                            unavailable_streak = 0
                            excluded_candidates.clear()
                            if room_dedup_key is not None:
                                self.completed_room_keys.add(room_dedup_key)
                            found_any_for_boss = True
                            empty_bosses_in_cycle = 0
                            empty_cycles = 0
                            self.runs.append(rec)
                            self.runs_since_claim += 1
                            self._emit(self._format_single_run_report(rec))
                            self._persist_checkpoint("IN_PROGRESS")
                            self._exit_settlement()

                        if self.claim_interval > 0 and self.runs_since_claim >= self.claim_interval:
                            if not self._is_on_map_page_fast():
                                self._return_to_map_from_recruit()
                            self.claim_all_results_on_map()
                            if len(self.runs) < self.max_runs:
                                self._enter_boss_recruit_from_map(boss_info)

                        if len(self.runs) < self.max_runs and self._is_on_map_page_fast():
                            self._enter_boss_recruit_from_map(boss_info)

                    if boss_stopped_globally:
                        break

                    if not self._is_on_map_page_fast():
                        self._return_to_map_from_recruit()
                    if self.claim_interval > 0 and self.runs_since_claim > 0:
                        self.claim_all_results_on_map()

                    if len(self.runs) >= self.max_runs:
                        break
                    if not found_any_for_boss:
                        empty_bosses_in_cycle += 1
                    boss_idx += 1

                if self.claim_interval > 0 and self._is_on_map_page_fast() and self.runs_since_claim > 0:
                    self.claim_all_results_on_map()

                self._persist_checkpoint(stop_reason)
                return self._build_final_report(ok=True, stop_reason=stop_reason, env_info=self.env_info)
            except ExpeditionSafetyError as exc:
                recovered, rec_res = self._attempt_network_recovery(exc)
                if recovered:
                    continue
                if rec_res is not None:
                    exc.details["recovery"] = {
                        "ok": bool(rec_res.get("ok")),
                        "status": str(rec_res.get("status", "")),
                        "final_state": str(rec_res.get("final_state", "")),
                        "error_code": str(rec_res.get("error_code", "")),
                        "cold_restarts_used": int(rec_res.get("cold_restarts_used", 0)),
                        "reconnect_probes_total": int(rec_res.get("reconnect_probes_total", 0) or 0),
                        "reconnect_wait_elapsed_s": round(
                            float(rec_res.get("reconnect_wait_elapsed_s", 0.0) or 0.0), 4
                        ),
                    }
                raise

    def _build_final_report(
        self,
        *,
        ok: bool,
        stop_reason: str,
        env_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "schema_version": EXPEDITION_SCHEMA_VERSION,
            "mode": "execute",
            "ok": ok,
            "stop_reason": stop_reason,
            "out_of_stamina": stop_reason in ("OUT_OF_STAMINA", "LEIF_LIMIT_REACHED", "LEIFS_DEPLETED"),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "env": env_info or {},
            "actions_executed": self.actions_executed,
            "runs_completed": len(self.runs),
            "max_runs": self.max_runs,
            "leifs_used": self.leifs_used,
            "leif_refill_log": list(self.leif_refill_log),
            "skystones_before": self.skystones_before,
            "skystones_after": self.skystones_after,
            "claim_all_count": self.claim_all_count,
            "lag_retries": self.lag_retries,
            "net_recoveries_used": self.net_recoveries_used,
            "reconnect_probes_total": self.reconnect_probes_total,
            "reconnect_wait_elapsed_s": round(self.reconnect_wait_elapsed_s, 4),
            "net_recovery_log": list(self.net_recovery_log),
            "team_map": dict(self.team_map),
            "detected_bosses": self.detected_bosses,
            "safety": dict(self.safety),
            "strategy": {
                "once_per_room": self.once_per_room,
                "fast_rotate": self.fast_rotate,
                "prefer_high_level": self.prefer_high_level,
                "max_refreshes": self.max_refreshes,
                "max_empty_cycles": self.max_empty_cycles,
                "tap_wait_s": self.tap_wait_s,
                "record_faults": self.record_faults,
                "auto_recover": self.auto_recover,
                "max_net_recoveries": self.max_net_recoveries,
                "wait_reconnect": self.wait_reconnect,
                "wait_reconnect_auto_promoted_net_recoveries": self._auto_promoted_net_recoveries,
                "reconnect_interval_s": self.reconnect_interval_s,
                "max_reconnect_wait_s": self.max_reconnect_wait_s,
                "max_reconnect_probes": self.max_reconnect_probes,
                "probe_url": (
                    er_rec._sanitize_probe_text(self.resolved_probe_url)
                    if (self.wait_reconnect or self.probe_url is not None)
                    else ""
                ),
                "proxy_configured": bool(self.resolved_proxy_url),
            },
            "runs": list(self.runs),
            "tap_log": list(self.tap_log[-60:]),
        }


# ============================================================================
# CLI 挂接层（标准接口：register_subparser / run_cli / main）
# ============================================================================

def _load_config_file(path: str) -> dict[str, Any]:
    if not path:
        return {}
    if not os.path.isfile(path):
        raise ValueError(f"配置文件不存在: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须为 JSON 对象: {path}")
    return data


def _pick_cli_or_cfg(cli_val: Any, cfg: dict[str, Any], key: str, default: Any) -> Any:
    if cli_val is not None:
        return cli_val
    if key in cfg and cfg[key] is not None:
        return cfg[key]
    return default


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `expedition` 子命令。"""
    p = subparsers.add_parser(
        "expedition",
        help="远征队全自动寻队/刷新/切队/生命之叶补体（天空石硬禁）/结算领奖（默认 --dry-run）",
    )
    p.add_argument(
        "--bosses",
        default=None,
        help="目标首领列表（默认 all 自动识别地图 3 首领；支持逗号分隔如 moroi,symaqus,gigantes 或中文名）",
    )
    p.add_argument("--levels", default=None, help="允许入场的远征阶段（默认 1,2,3 全收不跳过）")
    p.add_argument(
        "--prefer-high-level",
        action="store_true",
        default=None,
        help="同页优先选择高阶段房间（3 > 2 > 1，默认开启；阶段 2/1 仍立刻入场不跳过）",
    )
    p.add_argument(
        "--no-prefer-high-level",
        dest="prefer_high_level",
        action="store_false",
        default=None,
        help="关闭高阶段优先排序，按列表顺序入场",
    )
    p.add_argument(
        "--fast-rotate",
        action="store_true",
        default=None,
        help="开启 3 远征像素极速轮转模式（默认开启：私邀优先、冷却 0 等待直切下只、跨首领多轮扫荡）",
    )
    p.add_argument(
        "--no-fast-rotate",
        dest="fast_rotate",
        action="store_false",
        default=None,
        help="关闭极速轮转，回退传统单首领深刷模式（默认 max_refreshes=8）",
    )
    p.add_argument("--max-empty-cycles", type=int, default=None, help="极速轮转全首领空列表最大循环轮数（默认 6）")
    p.add_argument("--team-map", default=None, help="覆写默认首领->远征队映射（如 moroi=5,symaqus=3 或 JSON）")
    p.add_argument("--team-names", default=None, help="可选自定义远征队名映射（如 5=光远征,3=水远征 或 JSON）")
    p.add_argument("--max-runs", type=int, default=None, help="最大执行场次（默认 30）")
    p.add_argument(
        "--max-refreshes",
        type=int,
        default=None,
        help="单首领空列表最大刷新次数（极速轮转默认 1，--no-fast-rotate 默认 8）",
    )
    p.add_argument("--refresh-wait", type=float, default=None, help="每次刷新等待秒数（默认 3.0）")
    p.add_argument("--claim-interval", type=int, default=None, help="每完成 N 场领取全部结果（默认 3）")
    p.add_argument(
        "--max-leifs",
        type=int,
        default=None,
        help="允许使用生命之叶上限（默认 0；>0 必须同时传相等的 --confirm-max-leifs）",
    )
    p.add_argument(
        "--confirm-max-leifs",
        type=int,
        default=None,
        help="生命之叶消费双标二次确认值（须与 --max-leifs 严格相等）",
    )
    p.add_argument(
        "--allow-sweep",
        action="store_true",
        default=None,
        help="允许在房间页扫荡亮起且有赛季最高伤害记录时直接扫荡（默认关闭）",
    )
    p.add_argument("--no-skip-maxed", dest="skip_maxed", action="store_false", default=None, help="不跳过地图已满额首领")
    p.add_argument("--battle-timeout", type=float, default=None, help="单场战斗最大监控秒数（默认 480）")
    p.add_argument("--battle-poll-interval", type=float, default=None, help="战斗状态轮询间隔秒数（默认 3.0）")
    p.add_argument(
        "--record-faults",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="执行期捕获安全异常时是否自动记录 fault_tracker 故障单（默认开启，可用 --no-record-faults 关闭；--dry-run 严禁写单）",
    )
    p.add_argument("--fault-dir", default=None, help="覆盖故障单存储目录（默认 E7_FAULT_DIR 或 ~/.weicoz-e7/faults）")
    p.add_argument(
        "--auto-recover",
        action="store_true",
        default=None,
        help="显式开启纯网络异常（NETWORK_ERROR_POPUP）自动调用 e7_recovery 恢复回远征主地图续刷（默认关闭）",
    )
    p.add_argument(
        "--max-net-recoveries",
        type=int,
        default=None,
        help="允许网络异常自动重登恢复的最大次数（默认 0 即 Fail-Closed；开启 --wait-reconnect 且未显式传此参数时自动补为 2，显式传 0 则尊重 0 不自动重登）",
    )
    p.add_argument(
        "--wait-reconnect",
        action="store_true",
        default=None,
        help="开启断线后每 3 分钟自动连线检测，连通立即冷重启重登回远征主地图续刷（默认关闭；严禁绕过干跑/天空石/叶子/单房红线）",
    )
    p.add_argument(
        "--reconnect-interval-s",
        type=float,
        default=None,
        help=f"断线连线探针轮询间隔秒数（默认 {int(er_rec.DEFAULT_RECONNECT_INTERVAL_S)}，即 3 分钟）",
    )
    p.add_argument(
        "--max-reconnect-wait-s",
        type=float,
        default=None,
        help=f"断线连线守候总时长硬上限秒数（默认 {int(er_rec.DEFAULT_MAX_RECONNECT_WAIT_S)}，即 60 分钟）",
    )
    p.add_argument(
        "--max-reconnect-probes",
        type=int,
        default=None,
        help=f"断线连线探针最大次数硬上限（默认 {er_rec.DEFAULT_MAX_RECONNECT_PROBES}）",
    )
    p.add_argument(
        "--probe-url",
        default=None,
        help=f"覆盖连通性探针 URL（默认读 {er_rec.ENV_CONNECTIVITY_PROBE_URL} 或 {er_rec.DEFAULT_CONNECTIVITY_PROBE_URL}）",
    )
    p.add_argument(
        "--proxy-url",
        default=None,
        help=f"覆盖探针代理 URL（默认读 {er_rec.ENV_PROXY_URL} > HTTPS_PROXY/HTTP_PROXY > 直连）",
    )
    p.add_argument("--package", default="", help="可选 Android 游戏包名（供 --auto-recover 使用，留空读 E7_ANDROID_PACKAGE）")
    p.add_argument("--config", default="", help="可选 JSON 配置文件（支持 coord_overrides 坐标覆写）")
    p.add_argument("--resume", default="", help="可选断点续跑 checkpoint JSON 路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", action="store_true")
    return p


def run_cli(args: Any, *, driver: ExpeditionDriverProtocol | None = None) -> int:
    """`expedition` 子命令统一执行入口（兼容 e7_cli.py 与独立脚本调用，异常不丢态审计）。"""
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    resume_path = str(getattr(args, "resume", "") or "").strip()

    ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not audit_log and out_dir:
        audit_log = os.path.join(out_dir, f"expedition_report_{ts_tag}.json")
    checkpoint_path = (
        resume_path
        if resume_path
        else (os.path.join(out_dir, "expedition_checkpoint.json") if (out_dir and is_execute) else "")
    )

    owns_driver = False
    eff_driver = driver
    runner: ExpeditionRunner | None = None
    try:
        cfg_path = str(getattr(args, "config", "") or "").strip()
        raw_cfg = _load_config_file(cfg_path) if cfg_path else {}

        bosses = _pick_cli_or_cfg(getattr(args, "bosses", None), raw_cfg, "bosses", "all")
        levels = _pick_cli_or_cfg(getattr(args, "levels", None), raw_cfg, "levels", "1,2,3")
        fast_rotate = bool(
            _pick_cli_or_cfg(getattr(args, "fast_rotate", None), raw_cfg, "fast_rotate", True)
        )
        prefer_high_level = bool(
            _pick_cli_or_cfg(getattr(args, "prefer_high_level", None), raw_cfg, "prefer_high_level", True)
        )
        team_map = _pick_cli_or_cfg(getattr(args, "team_map", None), raw_cfg, "team_map", None)
        team_names = _pick_cli_or_cfg(getattr(args, "team_names", None), raw_cfg, "team_names", None)
        max_runs = _pick_cli_or_cfg(getattr(args, "max_runs", None), raw_cfg, "max_runs", DEFAULT_MAX_RUNS)
        default_refreshes = DEFAULT_FAST_MAX_REFRESHES if fast_rotate else DEFAULT_MAX_REFRESHES
        max_refreshes = _pick_cli_or_cfg(
            getattr(args, "max_refreshes", None), raw_cfg, "max_refreshes", default_refreshes
        )
        default_empty_cycles = DEFAULT_MAX_EMPTY_CYCLES if fast_rotate else 1
        max_empty_cycles = _pick_cli_or_cfg(
            getattr(args, "max_empty_cycles", None), raw_cfg, "max_empty_cycles", default_empty_cycles
        )
        refresh_wait_s = float(
            _pick_cli_or_cfg(getattr(args, "refresh_wait", None), raw_cfg, "refresh_wait", DEFAULT_REFRESH_WAIT_S)
        )
        claim_interval = _pick_cli_or_cfg(
            getattr(args, "claim_interval", None), raw_cfg, "claim_interval", DEFAULT_CLAIM_INTERVAL
        )
        # 严禁在 assert_expedition_safety_policy 之前对 max_leifs / confirm_max_leifs 做 int() 强转（拦 bool）
        raw_max_leifs = _pick_cli_or_cfg(getattr(args, "max_leifs", None), raw_cfg, "max_leifs", 0)
        raw_confirm_leifs = _pick_cli_or_cfg(
            getattr(args, "confirm_max_leifs", None), raw_cfg, "confirm_max_leifs", None
        )
        allow_skystone = bool(
            _pick_cli_or_cfg(getattr(args, "allow_skystone", None), raw_cfg, "allow_skystone", False)
        )
        allow_sweep = bool(_pick_cli_or_cfg(getattr(args, "allow_sweep", None), raw_cfg, "allow_sweep", False))
        skip_maxed = bool(_pick_cli_or_cfg(getattr(args, "skip_maxed", None), raw_cfg, "skip_maxed", True))
        battle_timeout_s = float(
            _pick_cli_or_cfg(getattr(args, "battle_timeout", None), raw_cfg, "battle_timeout", DEFAULT_BATTLE_TIMEOUT_S)
        )
        battle_poll_s = float(
            _pick_cli_or_cfg(
                getattr(args, "battle_poll_interval", None),
                raw_cfg,
                "battle_poll_interval",
                DEFAULT_BATTLE_POLL_INTERVAL_S,
            )
        )
        coord_overrides = raw_cfg.get("coord_overrides")
        record_faults = bool(_pick_cli_or_cfg(getattr(args, "record_faults", None), raw_cfg, "record_faults", True))
        fault_dir = _pick_cli_or_cfg(getattr(args, "fault_dir", None), raw_cfg, "fault_dir", None)
        auto_recover = bool(_pick_cli_or_cfg(getattr(args, "auto_recover", None), raw_cfg, "auto_recover", False))
        raw_max_net_recoveries = _pick_cli_or_cfg(
            getattr(args, "max_net_recoveries", None), raw_cfg, "max_net_recoveries", None
        )
        wait_reconnect = bool(_pick_cli_or_cfg(getattr(args, "wait_reconnect", None), raw_cfg, "wait_reconnect", False))
        raw_reconnect_interval_s = _pick_cli_or_cfg(
            getattr(args, "reconnect_interval_s", None),
            raw_cfg,
            "reconnect_interval_s",
            er_rec.DEFAULT_RECONNECT_INTERVAL_S,
        )
        raw_max_reconnect_wait_s = _pick_cli_or_cfg(
            getattr(args, "max_reconnect_wait_s", None),
            raw_cfg,
            "max_reconnect_wait_s",
            er_rec.DEFAULT_MAX_RECONNECT_WAIT_S,
        )
        raw_max_reconnect_probes = _pick_cli_or_cfg(
            getattr(args, "max_reconnect_probes", None),
            raw_cfg,
            "max_reconnect_probes",
            er_rec.DEFAULT_MAX_RECONNECT_PROBES,
        )
        probe_url = _pick_cli_or_cfg(getattr(args, "probe_url", None), raw_cfg, "probe_url", None)
        proxy_url = _pick_cli_or_cfg(getattr(args, "proxy_url", None), raw_cfg, "proxy_url", None)
        android_package = str(
            _pick_cli_or_cfg(
                getattr(args, "package", None) or None,
                raw_cfg,
                "package",
                "",
            )
            or ""
        ).strip()

        if eff_driver is None and is_execute:
            inst_raw = str(getattr(args, "nemu_instance_id", "") or "").strip()
            eff_driver = LiveExpeditionDriver(
                adb=str(getattr(args, "adb", "") or "").strip(),
                serial=str(getattr(args, "serial", "") or "").strip(),
                nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                nemu_instance_id=int(inst_raw) if inst_raw != "" else None,
                out_dir=out_dir,
            )
            owns_driver = True

        runner = ExpeditionRunner(
            eff_driver,
            dry_run=not is_execute,
            bosses=bosses,
            levels=levels,
            prefer_high_level=prefer_high_level,
            fast_rotate=fast_rotate,
            max_empty_cycles=max_empty_cycles,
            team_map=team_map,
            team_names=team_names,
            max_runs=max_runs,
            max_refreshes=max_refreshes,
            refresh_wait_s=refresh_wait_s,
            claim_interval=claim_interval,
            max_leifs=raw_max_leifs,
            confirm_max_leifs=raw_confirm_leifs,
            allow_skystone=allow_skystone,
            allow_sweep=allow_sweep,
            skip_maxed=skip_maxed,
            battle_timeout_s=battle_timeout_s,
            battle_poll_interval_s=battle_poll_s,
            coord_overrides=coord_overrides,
            raw_config=raw_cfg,
            checkpoint_path=checkpoint_path,
            record_faults=record_faults,
            fault_dir=fault_dir,
            auto_recover=auto_recover,
            max_net_recoveries=raw_max_net_recoveries,
            wait_reconnect=wait_reconnect,
            reconnect_interval_s=raw_reconnect_interval_s,
            max_reconnect_wait_s=raw_max_reconnect_wait_s,
            max_reconnect_probes=raw_max_reconnect_probes,
            probe_url=probe_url,
            proxy_url=proxy_url,
            android_package=android_package,
            progress_cb=(None if getattr(args, "json_out", False) else (lambda msg: print(msg, flush=True))),
        )
        res = runner.run()
        written = write_expedition_reports(res, json_path=audit_log)
        if written:
            res["artifacts"] = written

        if getattr(args, "json_out", False):
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[expedition] mode={res['mode']} ok={res['ok']} stop={res['stop_reason']} "
                f"runs={res['runs_completed']}/{res['max_runs']} "
                f"leifs={res['leifs_used']}/{res['safety']['max_leifs']} "
                f"claims={res['claim_all_count']} actions={res['actions_executed']} "
                f"net_rec={res.get('net_recoveries_used', 0)} probes={res.get('reconnect_probes_total', 0)}",
                flush=True,
            )
        return 0 if res.get("ok") else 1
    except (ExpeditionSafetyError, ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        safe_err = ft.sanitize_text(str(exc))
        if runner is not None:
            runner._persist_checkpoint(str(getattr(exc, "code", "RUNTIME_ERROR")))
            err = runner.build_error_report(exc)
        else:
            err = {
                "schema_version": EXPEDITION_SCHEMA_VERSION,
                "mode": "execute" if is_execute else "dry_run",
                "ok": False,
                "stop_reason": getattr(exc, "code", "INVALID_CONFIG"),
                "code": getattr(exc, "code", "INVALID_CONFIG"),
                "error": safe_err,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "actions_executed": 0,
                "runs_completed": 0,
                "max_runs": 0,
                "leifs_used": 0,
                "skystones_before": None,
                "skystones_after": None,
                "claim_all_count": 0,
                "lag_retries": 0,
                "net_recoveries_used": 0,
                "reconnect_probes_total": 0,
                "reconnect_wait_elapsed_s": 0.0,
                "safety": {"allow_skystone": False, "max_leifs": 0},
                "runs": [],
            }
        if audit_log:
            written_err = write_expedition_reports(err, json_path=audit_log)
            if written_err:
                err["artifacts"] = written_err
        if getattr(args, "json_out", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            print(f"[expedition] 中止: {safe_err}", file=sys.stderr, flush=True)
        return 1
    finally:
        if owns_driver and eff_driver is not None:
            eff_driver.close()


run_expedition_cli = run_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》远征队全自动刷本与安全补体 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or (raw_argv[0] != "expedition" and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["expedition", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
