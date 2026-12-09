#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中远征队全自动刷本与安全补体模块（v1.0.0，开源零硬编码）。

全面复用 scripts/e7_fast_driver.py（E7FastDriver / FastScreenCapture / PersistentAdbShell /
FastOcrEngine / wait_until），实现远征队闭环自动化：
1. 动态解析远征主地图 3 张首领通缉卡（不写死固定位置）与默认首领->远征队映射（支持 --team-map 覆写）。
2. 首领招募列表页：非公开招募（邀请通缉）优先 -> 公开招募（公共通缉）兜底 -> 支持下滚扫第 2 页 ->
   过滤阶段（默认 1,2,3，可选 --prefer-high-level）-> 自动跳过 8/8 满房/不可入场 -> 空列表自动刷新轮转。
3. 远征房间页（可选 --allow-sweep 且校验亮起与赛季最高伤害记录，默认关闭稳妥进战）-> 准备战斗页切对应首领队 ->
   防卡顿到达确认（点击被吞最多安全重试 2 次，彻底超时 Fail-Closed 绝不盲点）。
4. 行动力不足「生命之叶」补体硬门禁（最高安全优先级）：
   - 天空石永久硬禁（ALLOW_SKYSTONE_HARD_LOCK=False），任何参数或弹窗含禁词均强制拦截；
   - 默认 --max-leifs 0（遇体力不足立即安全取消弹窗并优雅停机返回 OUT_OF_STAMINA）；
   - 仅当 --max-leifs N 与 --confirm-max-leifs N 为相等正整数时允许消耗生命之叶，且内置累计计数强熔断；
   - 点击前强制 OCR 核验选中区域含「生命之叶」且确认按钮不含天空石/商城/礼包等禁词，未识别立即取消。
5. 战斗监控（自动开启右上角自动战斗 -> 结算识别 -> 实时逐场 stdout 战报 -> 周期与轮转点击「查看全部结果」）
   与 JSON + Markdown 审计报告 / 断点续跑落盘。
6. 默认 --dry-run（严格 0 点击），仅显式 --execute 才驱动实机点击；暴露标准 CLI 挂接接口
   register_subparser / run_cli / main 以便接入 e7_cli.py expedition。
"""
from __future__ import annotations

import argparse
import copy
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


EXPEDITION_SCHEMA_VERSION: str = "1.0.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
ALLOW_SKYSTONE_HARD_LOCK: bool = False

DEFAULT_MAX_RUNS: int = 30
DEFAULT_MAX_REFRESHES: int = 8
DEFAULT_REFRESH_WAIT_S: float = 3.0
DEFAULT_CLAIM_INTERVAL: int = 3
DEFAULT_BATTLE_TIMEOUT_S: float = 480.0
DEFAULT_BATTLE_POLL_INTERVAL_S: float = 3.0
DEFAULT_TRANSITION_TIMEOUT_S: float = 3.5
DEFAULT_TRANSITION_POLL_S: float = 0.08
DEFAULT_MAX_LAG_RETRIES: int = 2
VALID_EXPEDITION_LEVELS: tuple[int, ...] = (1, 2, 3)
VALID_TEAM_SLOTS: tuple[int, ...] = (1, 2, 3, 4, 5)
MAP_SLOT_ORDER: tuple[str, ...] = ("slot_tl", "slot_tr", "slot_bm")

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
            "毁灭的吉甘特斯",
            "吉甘特斯",
            "巨灵",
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
    "claim_all_btn": (865, 665),
    "my_posters_btn": (1115, 665),
    "boss_guide_btn": (1115, 595),
    "back_btn": (48, 34),
    "claim_confirm_btn": (640, 615),
}

EXP_RECRUIT_COORDS: dict[str, Any] = {
    "tab_private": (555, 102),
    "tab_public": (735, 102),
    "tab_active": (910, 102),
    "refresh_btn": (1105, 155),
    "sort_btn": (960, 155),
    "back_btn": (48, 34),
    "row_ys": (240, 355, 470, 585),
    "level_roi_x": (815, 1060),
    "level_roi_dy": (-48, -8),
    "members_roi_x": (1090, 1225),
    "members_roi_dy": (-44, -6),
    "enter_btn_x": 1150,
    "enter_roi_x": (1085, 1225),
    "enter_roi_dy": (-16, 28),
    "list_scroll_start": (880, 580),
    "list_scroll_end": (880, 210),
    "list_scroll_top_start": (880, 220),
    "list_scroll_top_end": (880, 600),
}

EXP_ROOM_COORDS: dict[str, Any] = {
    "sweep_btn": (965, 668),
    "sweep_roi": (885, 635, 1045, 700),
    "prep_battle_btn": (1150, 668),
    "back_btn": (48, 34),
    "sweep_confirm_btn": (748, 460),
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
    "team_panel_roi": (12, 70, 235, 385),
    "team_title_roi": (180, 55, 560, 115),
    "start_battle_btn": (1110, 668),
    "back_btn": (48, 34),
}

EXP_STAMINA_COORDS: dict[str, Any] = {
    "popup_roi": (260, 110, 1020, 610),
    "leif_card_fallback": (495, 355),
    "confirm_btn_fallback": (748, 520),
    "cancel_btn": (532, 520),
    "close_btn": (960, 150),
}

EXP_BATTLE_COORDS: dict[str, Any] = {
    "auto_battle_btn": (1105, 42),
    "auto_battle_roi": (1060, 14, 1158, 74),
    "pause_btn": (1240, 42),
}

EXP_SETTLE_COORDS: dict[str, Any] = {
    "confirm_btn": (1150, 665),
    "leave_btn": (126, 665),
    "center_tap": (640, 360),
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

STAMINA_POPUP_KEYWORDS: tuple[str, ...] = (
    "行动力不足",
    "恢复行动力",
    "补充行动力",
    "购买行动力",
    "使用生命之叶",
    "生命之叶",
)

LEIF_DEPLETED_KEYWORDS: tuple[str, ...] = (
    "生命之叶不足",
    "叶子不足",
    "持有的生命之叶不足",
    "持有:0",
    "持有0",
    "0/1",
)

MAP_PAGE_KEYWORDS: tuple[str, ...] = (
    "查看全部结果",
    "我的通缉传单",
    "通缉传单",
    "远征队",
)

RECRUIT_PAGE_KEYWORDS: tuple[str, ...] = (
    "非公开招募",
    "公开招募",
    "重新整理",
    "进行中",
)

ROOM_PAGE_KEYWORDS: tuple[str, ...] = (
    "远征队参与现状",
    "准备战斗",
    "参与现状",
    "伤害量现状",
)

PREP_PAGE_KEYWORDS: tuple[str, ...] = (
    "战斗开始",
    "队伍配置",
    "远征队",
    "编成",
)

ROOM_UNAVAILABLE_KEYWORDS: tuple[str, ...] = (
    "人数已满",
    "已满",
    "已结束",
    "战斗已结束",
    "无法参与",
    "不可入场",
    "无法入场",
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
    "完成",
)

BATTLE_HUD_KEYWORDS: tuple[str, ...] = (
    "AUTO",
    "自动",
    "回合",
    "首领",
    "暂停",
    "x1",
    "x2",
    "技能",
)

SETTLE_STRONG_KEYWORDS: tuple[str, ...] = (
    "战斗结果",
    "伤害量",
    "远征队结果",
    "挑战结束",
    "胜利",
    "失败",
    "累计伤害",
    "贡献度",
)

SETTLE_ACTION_KEYWORDS: tuple[str, ...] = (
    "确认",
    "离开",
    "返回",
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
    """实机远征驱动：全面复用 e7_fast_driver.py（FastScreenCapture + PersistentAdbShell + FastOcrEngine）。"""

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
            capturer = fd.FastScreenCapture(
                adb=adb,
                serial=serial,
                nemu_folder=nemu_folder,
                nemu_instance_id=nemu_instance_id,
                backend=backend,
                out_dir=out_dir,
            )
            shell = fd.PersistentAdbShell(adb, serial)
            ocr_engine = fd.FastOcrEngine()
            self.fast = fd.E7FastDriver(
                adb=adb,
                serial=serial,
                nemu_folder=nemu_folder,
                nemu_instance_id=nemu_instance_id,
                backend=backend,
                out_dir=out_dir,
                capturer=capturer,
                shell=shell,
                ocr_engine=ocr_engine,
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

    def close(self) -> None:
        self.fast.close()


# ============================================================================
# 纯函数：坐标不变量校验、首领别名解析、策略门禁与 OCR 解析原语（100% 离线可测）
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
    for key in ("claim_all_btn", "my_posters_btn", "boss_guide_btn", "back_btn", "claim_confirm_btn"):
        if not _is_valid_point(map_c.get(key)):
            errors.append(f"map.{key} 越界: {map_c.get(key)}")

    rec_c = cfg.get("recruit", {})
    for key in ("tab_private", "tab_public", "tab_active", "refresh_btn", "sort_btn", "back_btn"):
        if not _is_valid_point(rec_c.get(key)):
            errors.append(f"recruit.{key} 越界: {rec_c.get(key)}")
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
    if not _is_valid_roi(room_c.get("sweep_roi")):
        errors.append(f"room.sweep_roi 越界: {room_c.get('sweep_roi')}")

    prep_c = cfg.get("prep", {})
    team_slots = prep_c.get("team_slots", {})
    for tid in VALID_TEAM_SLOTS:
        if not _is_valid_point(team_slots.get(tid)):
            errors.append(f"prep.team_slots[{tid}] 越界: {team_slots.get(tid)}")
    if not _is_valid_point(prep_c.get("start_battle_btn")):
        errors.append(f"prep.start_battle_btn 越界: {prep_c.get('start_battle_btn')}")

    stam_c = cfg.get("stamina", {})
    if not _is_valid_roi(stam_c.get("popup_roi")):
        errors.append(f"stamina.popup_roi 越界: {stam_c.get('popup_roi')}")
    for key in ("leif_card_fallback", "confirm_btn_fallback", "cancel_btn", "close_btn"):
        if not _is_valid_point(stam_c.get(key)):
            errors.append(f"stamina.{key} 越界: {stam_c.get(key)}")

    battle_c = cfg.get("battle", {})
    if not _is_valid_point(battle_c.get("auto_battle_btn")):
        errors.append(f"battle.auto_battle_btn 越界: {battle_c.get('auto_battle_btn')}")
    if not _is_valid_roi(battle_c.get("auto_battle_roi")):
        errors.append(f"battle.auto_battle_roi 越界: {battle_c.get('auto_battle_roi')}")

    settle_c = cfg.get("settle", {})
    for key in ("confirm_btn", "leave_btn", "center_tap"):
        if not _is_valid_point(settle_c.get(key)):
            errors.append(f"settle.{key} 越界: {settle_c.get(key)}")

    return {"ok": len(errors) == 0, "errors": errors}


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


def normalize_boss_id(raw: str) -> str:
    """将首领英文 ID、官方简中名或常见别名归一化为规范 boss_id，无法匹配返回空串。"""
    txt = re.sub(r"[\s·•:：\-_（）()]+", "", str(raw or "")).strip().lower()
    if not txt:
        return ""
    for boss_id, meta in EXP_BOSS_CATALOG.items():
        if txt == boss_id:
            return boss_id
        for alias in meta["aliases"]:
            norm_alias = re.sub(r"[\s·•:：\-_（）()]+", "", str(alias)).strip().lower()
            if norm_alias and (txt == norm_alias or norm_alias in txt):
                return boss_id
    return ""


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
        try:
            team_id = int(raw_v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"--team-map 队伍槽位必须为整数 1..5: {raw_k}={raw_v}") from exc
        if team_id not in VALID_TEAM_SLOTS:
            raise ValueError(f"--team-map 队伍槽位越界（仅 1..5）: {raw_k}={team_id}")
        merged[bid] = team_id
    return merged


def assert_expedition_safety_policy(
    *,
    max_leifs: int = 0,
    confirm_max_leifs: int | None = None,
    allow_skystone: bool = False,
    raw_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """最高安全门禁校验：天空石永久硬禁 + 生命之叶默认 0 且 >0 强制双标一致授权。"""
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

    if isinstance(max_leifs, bool) or not isinstance(max_leifs, int):
        raise ExpeditionSafetyError("INVALID_LEIF_LIMIT", f"max_leifs 必须为非负整数: {max_leifs!r}")
    if max_leifs < 0:
        raise ExpeditionSafetyError("INVALID_LEIF_LIMIT", f"max_leifs 不可为负数: {max_leifs}")

    if max_leifs == 0:
        if confirm_max_leifs is not None and int(confirm_max_leifs) != 0:
            raise ExpeditionSafetyError(
                "LEIF_CONFIRM_MISMATCH",
                f"max_leifs=0 但 confirm_max_leifs={confirm_max_leifs} 不一致",
                {"max_leifs": max_leifs, "confirm_max_leifs": confirm_max_leifs},
            )
        return {
            "allow_skystone": False,
            "skystone_guard": "PERMANENT_HARD_LOCK",
            "max_leifs": 0,
            "confirm_max_leifs": 0,
            "leif_guard": "HARD_LOCKED_ZERO",
        }

    if confirm_max_leifs is None:
        raise ExpeditionSafetyError(
            "LEIF_SECOND_CHECK_REQUIRED",
            f"启用生命之叶补体（--max-leifs {max_leifs}）必须同时传入相等的 --confirm-max-leifs {max_leifs}",
            {"max_leifs": max_leifs},
        )
    if isinstance(confirm_max_leifs, bool) or int(confirm_max_leifs) != max_leifs:
        raise ExpeditionSafetyError(
            "LEIF_CONFIRM_MISMATCH",
            f"生命之叶双标授权不一致：max_leifs={max_leifs} != confirm_max_leifs={confirm_max_leifs}",
            {"max_leifs": max_leifs, "confirm_max_leifs": confirm_max_leifs},
        )
    return {
        "allow_skystone": False,
        "skystone_guard": "PERMANENT_HARD_LOCK",
        "max_leifs": max_leifs,
        "confirm_max_leifs": int(confirm_max_leifs),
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
    """判断招募列表单行是否明确不可入场（满房/已结束/参与中/不可入场）。"""
    combined = f"{level_text} {members_text} {enter_text}"
    if any(k in combined for k in ROW_UNAVAILABLE_KEYWORDS):
        return True
    parsed_members = parse_recruit_members(members_text)
    if parsed_members is not None and parsed_members[0] >= parsed_members[1]:
        return True
    return False


def select_best_recruit_candidate(
    rows: Sequence[dict[str, Any]],
    *,
    allowed_levels: Sequence[int] = VALID_EXPEDITION_LEVELS,
    prefer_high_level: bool = False,
) -> dict[str, Any] | None:
    """从扫描到的招募列表行中筛选并挑选最优可入场房间。"""
    allowed = set(int(lv) for lv in allowed_levels)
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


def classify_stamina_popup(boxes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """核验行动力不足弹窗：严格定位生命之叶卡片、拦截天空石/商城/礼包禁词与零叶耗尽。"""
    full_text = join_boxes_text(boxes)
    is_stamina_popup = any(k in full_text for k in STAMINA_POPUP_KEYWORDS)
    leif_box = find_box_by_keywords(
        boxes,
        ("生命之叶",),
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )
    cancel_box = find_box_by_keywords(
        boxes,
        ("取消", "关闭"),
        min_y=100,
        max_y=690,
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )

    confirm_box: dict[str, Any] | None = None
    confirm_forbidden_hits: list[str] = []
    for box in boxes:
        txt = str(box.get("text") or "").strip()
        cy = int(box.get("cy", 0))
        if not txt or cy < 380:
            continue
        hits = [fk for fk in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS if fk in txt]
        if cy >= 430 and hits:
            confirm_forbidden_hits.extend(hits)
            continue
        if any(k in txt for k in ("购买", "使用", "确认", "恢复")):
            if hits:
                confirm_forbidden_hits.extend(hits)
                continue
            if confirm_box is None:
                confirm_box = box

    # 检查确认按钮周边近邻文本是否含天空石/商城/礼包禁词
    if confirm_box is not None:
        bcx, bcy = int(confirm_box["cx"]), int(confirm_box["cy"])
        for near in boxes:
            ntxt = str(near.get("text") or "").strip()
            if not ntxt:
                continue
            if abs(int(near.get("cx", 0)) - bcx) <= 130 and abs(int(near.get("cy", 0)) - bcy) <= 45:
                hits = [fk for fk in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS if fk in ntxt]
                if hits:
                    confirm_forbidden_hits.extend(hits)

    # 检查生命之叶卡片自身是否提示 0 / 不足
    leif_depleted = any(k in full_text.replace(" ", "") for k in LEIF_DEPLETED_KEYWORDS)
    if leif_box is not None and not leif_depleted:
        leif_txt = str(leif_box.get("text") or "").strip().replace(" ", "")
        if re.search(r"(?:[(（]0[)）]|[:：]0$|[x×]0$)", leif_txt):
            leif_depleted = True
    if leif_box is not None and not leif_depleted:
        lcx, lcy = int(leif_box["cx"]), int(leif_box["cy"])
        for near in boxes:
            ntxt = str(near.get("text") or "").strip().replace(" ", "")
            if abs(int(near.get("cx", 0)) - lcx) <= 110 and abs(int(near.get("cy", 0)) - lcy) <= 55:
                if ntxt in ("0", "x0", "×0", "0个", "保有0", "持有0", "(0)", "（0）"):
                    leif_depleted = True
                    break

    has_skystone_only = (leif_box is None) and any(k in full_text for k in SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS)
    return {
        "is_stamina_popup": is_stamina_popup,
        "leif_box": leif_box,
        "confirm_box": confirm_box if not confirm_forbidden_hits else None,
        "cancel_box": cancel_box,
        "confirm_forbidden_hits": sorted(set(confirm_forbidden_hits)),
        "has_skystone_only": has_skystone_only,
        "leif_depleted": leif_depleted,
        "full_text": full_text,
    }


def detect_settlement_state(boxes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """解析战斗结算页信号、伤害量与胜负状态。"""
    full_text = join_boxes_text(boxes)
    strong_hits = [k for k in SETTLE_STRONG_KEYWORDS if k in full_text]
    bottom_action = find_box_by_keywords(
        boxes,
        SETTLE_ACTION_KEYWORDS,
        min_y=520,
        max_y=720,
        exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
    )
    settled = bool(strong_hits) or (
        bottom_action is not None and not any(k in full_text for k in ("战斗开始", "准备战斗", "非公开招募"))
    )

    outcome = "UNKNOWN"
    if "胜利" in full_text or "讨伐成功" in full_text:
        outcome = "VICTORY"
    elif "失败" in full_text or "全灭" in full_text:
        outcome = "DEFEAT"
    elif settled:
        outcome = "SETTLED"

    damage: int | None = None
    dmg_m = re.search(r"(?:伤害量|累计伤害|伤害)[:：\s]*([\d,]+)", full_text)
    if dmg_m:
        try:
            damage = int(dmg_m.group(1).replace(",", ""))
        except ValueError:
            damage = None

    return {
        "settled": settled,
        "outcome": outcome,
        "damage": damage,
        "action_box": bottom_action,
        "strong_hits": strong_hits,
        "full_text": full_text,
    }


def is_auto_battle_enabled(frame: Any, boxes: Sequence[dict[str, Any]], auto_roi: tuple[int, int, int, int]) -> bool:
    """判断战斗右上角自动战斗是否已开启（优先 OCR 文本提示，次选 ROI 亮绿/亮金像素）。"""
    full_text = join_boxes_text(boxes).upper()
    if "AUTO:OFF" in full_text or "自动战斗关闭" in full_text or "手动" in full_text:
        return False
    if "AUTO:ON" in full_text or "自动战斗中" in full_text or "自动战斗开启" in full_text:
        return True
    if frame is None:
        return True
    crop = fd.crop_roi(frame, auto_roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return True
        b = crop[:, :, 0]
        g = crop[:, :, 1]
        r = crop[:, :, 2]
        active_px = int((((g > 165) & (r > 120)) | ((r > 190) & (g > 150) & (b < 110))).sum())
        return active_px >= 25
    active_px = 0
    for row in crop:
        for px in row:
            if (px[1] > 165 and px[2] > 120) or (px[2] > 190 and px[1] > 150 and px[0] < 110):
                active_px += 1
                if active_px >= 25:
                    return True
    return False


def is_team_slot_highlighted(
    frame: Any,
    boxes: Sequence[dict[str, Any]],
    team_id: int,
    slot_xy: tuple[int, int],
) -> bool:
    """校验准备战斗页左侧目标队伍槽位已选中（OCR 文本或高亮像素确认）。"""
    full_text = join_boxes_text(boxes)
    team_markers = (
        f"队伍{team_id}",
        f"远征队{team_id}",
        f"编队{team_id}",
        f"队{team_id}",
        f"TEAM{team_id}",
        f"TEAM {team_id}",
    )
    upper_text = full_text.upper().replace(" ", "")
    if any(m.replace(" ", "") in upper_text for m in team_markers):
        return True
    if frame is None:
        return False
    cx, cy = int(slot_xy[0]), int(slot_xy[1])
    roi = (max(0, cx - 35), max(0, cy - 22), min(EXPECTED_RESOLUTION[0], cx + 55), min(EXPECTED_RESOLUTION[1], cy + 22))
    crop = fd.crop_roi(frame, roi)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return False
        b = crop[:, :, 0]
        g = crop[:, :, 1]
        r = crop[:, :, 2]
        hl = int((((r > 190) & (g > 155) & (b < 110)) | ((g > 180) & (b > 170))).sum())
        return hl >= 20
    hl = 0
    for row in crop:
        for px in row:
            if (px[2] > 190 and px[1] > 155 and px[0] < 110) or (px[1] > 180 and px[0] > 170):
                hl += 1
                if hl >= 20:
                    return True
    return False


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
    has_record_text = any(k in full_text for k in SWEEP_RECORD_KEYWORDS)
    if not has_record_text:
        return False
    # 若有像素帧，额外确认按钮非全暗灰态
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
    lines: list[str] = [
        "# 《第七史诗》远征队自动化审计报告",
        "",
        f"- Schema 版本：`{report.get('schema_version', EXPEDITION_SCHEMA_VERSION)}`",
        f"- 运行模式：`{report.get('mode', 'dry_run')}`",
        f"- 执行结果：`{'成功' if report.get('ok') else '异常/中止'}`（停止原因：`{report.get('stop_reason', 'UNKNOWN')}`）",
        f"- 生成时间：`{report.get('generated_at', '')}`",
        f"- 完成场次：`{report.get('runs_completed', 0)} / {report.get('max_runs', 0)}`",
        f"- 生命之叶消耗：`{report.get('leifs_used', 0)} / {report.get('safety', {}).get('max_leifs', 0)}`（天空石永久硬禁）",
        f"- 查看全部结果次数：`{report.get('claim_all_count', 0)}`",
        f"- 防卡顿重试次数：`{report.get('lag_retries', 0)}`",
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

    if report.get("error"):
        lines.extend(["", "## 中止/告警信息", "", f"- `{report.get('code', 'ERROR')}`: {report.get('error')}"])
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
        prefer_high_level: bool = False,
        team_map: str | dict[str, Any] | None = None,
        max_runs: int = DEFAULT_MAX_RUNS,
        max_refreshes: int = DEFAULT_MAX_REFRESHES,
        refresh_wait_s: float = DEFAULT_REFRESH_WAIT_S,
        claim_interval: int = DEFAULT_CLAIM_INTERVAL,
        max_leifs: int = 0,
        confirm_max_leifs: int | None = None,
        allow_skystone: bool = False,
        allow_sweep: bool = False,
        skip_maxed: bool = True,
        battle_timeout_s: float = DEFAULT_BATTLE_TIMEOUT_S,
        battle_poll_interval_s: float = DEFAULT_BATTLE_POLL_INTERVAL_S,
        transition_timeout_s: float = DEFAULT_TRANSITION_TIMEOUT_S,
        transition_poll_s: float = DEFAULT_TRANSITION_POLL_S,
        max_lag_retries: int = DEFAULT_MAX_LAG_RETRIES,
        tap_wait_s: float = 0.25,
        coord_overrides: dict[str, Any] | None = None,
        raw_config: dict[str, Any] | None = None,
        checkpoint_path: str = "",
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
        if int(max_runs) < 1:
            raise ValueError(f"max_runs 必须 >= 1，收到: {max_runs}")
        if int(max_refreshes) < 0:
            raise ValueError(f"max_refreshes 必须 >= 0，收到: {max_refreshes}")
        if float(refresh_wait_s) < 0:
            raise ValueError(f"refresh_wait_s 必须 >= 0，收到: {refresh_wait_s}")
        if int(claim_interval) < 0:
            raise ValueError(f"claim_interval 必须 >= 0，收到: {claim_interval}")

        self.driver = driver
        self.dry_run = bool(dry_run)
        self.boss_filter = parse_boss_filter(bosses)
        self.allowed_levels = parse_levels(levels)
        self.prefer_high_level = bool(prefer_high_level)
        self.team_map = parse_team_map(team_map)
        self.max_runs = int(max_runs)
        self.max_refreshes = int(max_refreshes)
        self.refresh_wait_s = float(refresh_wait_s)
        self.claim_interval = int(claim_interval)
        self.max_leifs = int(self.safety["max_leifs"])
        self.allow_sweep = bool(allow_sweep)
        self.skip_maxed = bool(skip_maxed)
        self.battle_timeout_s = float(battle_timeout_s)
        self.battle_poll_interval_s = float(battle_poll_interval_s)
        self.transition_timeout_s = float(transition_timeout_s)
        self.transition_poll_s = float(transition_poll_s)
        self.max_lag_retries = max(0, int(max_lag_retries))
        self.tap_wait_s = max(0.0, float(tap_wait_s))
        self.coords = resolve_expedition_coords(coord_overrides)
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self._progress_cb = progress_cb
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

        self.actions_executed: int = 0
        self.tap_log: list[dict[str, Any]] = []
        self.lag_retries: int = 0
        self.leifs_used: int = 0
        self.leif_refill_log: list[dict[str, Any]] = []
        self.claim_all_count: int = 0
        self.runs: list[dict[str, Any]] = []
        self.detected_bosses: dict[str, dict[str, Any]] = {}
        self.runs_since_claim: int = 0
        self._last_frame: Any = None
        self._last_boxes: list[dict[str, Any]] = []

        if self.checkpoint_path and os.path.isfile(self.checkpoint_path):
            ckpt = load_checkpoint(self.checkpoint_path)
            self.leifs_used = max(0, int(ckpt.get("leifs_used", 0)))
            self.claim_all_count = max(0, int(ckpt.get("claim_all_count", 0)))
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

    def _refresh_screen(self) -> tuple[Any, list[dict[str, Any]]]:
        assert self.driver is not None
        frame = self.driver.snap()
        boxes = self.driver.ocr_boxes(frame)
        self._last_frame = frame
        self._last_boxes = boxes
        return frame, boxes

    def _wait_until(
        self,
        pred: Callable[[], bool],
        *,
        timeout_s: float | None = None,
        interval_s: float | None = None,
        max_polls: int = 20,
    ) -> bool:
        eff_timeout = self.transition_timeout_s if timeout_s is None else float(timeout_s)
        eff_interval = self.transition_poll_s if interval_s is None else float(interval_s)
        return fd.wait_until(
            pred,
            timeout=eff_timeout,
            interval=eff_interval,
            on_poll=self._refresh_screen,
            max_polls=max_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )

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
    ) -> bool:
        """统一防卡顿页面到达轮询器：被卡顿吞点时最多安全重试 max_retries 次，彻底超时 Fail-Closed。"""
        eff_retries = self.max_lag_retries if max_retries is None else max(0, int(max_retries))
        attempts = 1 + eff_retries
        retries_used = 0
        for attempt in range(attempts):
            if attempt > 0:
                retries_used += 1
                self.lag_retries += 1
            tap_label = label if attempt == 0 else f"{label}_retry{attempt}"
            self._safe_tap(xy, tap_label)
            if self._wait_until(pred, timeout_s=timeout_s, max_polls=max_polls):
                return True
        if fail_code:
            raise ExpeditionSafetyError(
                fail_code,
                fail_message or f"页面切换到达确认超时（已重试 {retries_used} 次）: {label}",
                {"label": label, "xy": [int(xy[0]), int(xy[1])], "retries": retries_used},
            )
        return False

    # ------------------------------------------------------------------
    # 页面识别与动态扫描原语
    # ------------------------------------------------------------------

    def _is_on_map_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in ("查看全部结果", "我的通缉传单"))

    def _is_on_recruit_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in ("非公开招募", "公开招募", "重新整理"))

    def _is_on_room_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in ROOM_PAGE_KEYWORDS)

    def _is_on_prep_page(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        if "准备战斗" in txt and "战斗开始" not in txt:
            return False
        return "战斗开始" in txt

    def _is_in_battle_or_settled(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        if any(k in txt for k in ("战斗开始", "准备战斗", "非公开招募", "公开招募", "查看全部结果")):
            return False
        if detect_settlement_state(self._last_boxes)["settled"]:
            return True
        upper = txt.upper()
        return any(k.upper() in upper for k in BATTLE_HUD_KEYWORDS)

    def _has_room_unavailable_notice(self) -> bool:
        txt = join_boxes_text(self._last_boxes)
        return any(k in txt for k in ROOM_UNAVAILABLE_KEYWORDS)

    def scan_expedition_map(self) -> dict[str, dict[str, Any]]:
        """在远征主地图动态 OCR 识别 3 张首领通缉卡，返回 {boss_id: slot_info}。"""
        assert self.driver is not None
        frame = self.driver.snap()
        self._last_frame = frame
        slots_cfg = self.coords["map"]["slots"]
        detected: dict[str, dict[str, Any]] = {}
        for slot_name in MAP_SLOT_ORDER:
            sc = slots_cfg[slot_name]
            name_raw = self.driver.ocr_line(tuple(sc["name_roi"]), img=frame)
            count_raw = self.driver.ocr_line(tuple(sc["count_roi"]), img=frame)
            boss_id = normalize_boss_id(name_raw)
            if not boss_id:
                sub_boxes = self.driver.ocr_boxes(frame, crop=tuple(sc["name_roi"]))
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
        """按 --bosses 过滤顺序与动态地图解析结果构建本轮刷本首领队列。"""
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
        return queue

    def _scan_recruit_page_rows(self, *, page_index: int) -> list[dict[str, Any]]:
        """扫描当前招募列表可见的最多 4 行条目。"""
        assert self.driver is not None
        frame = self.driver.snap()
        self._last_frame = frame
        rc = self.coords["recruit"]
        rows: list[dict[str, Any]] = []
        for idx, y in enumerate(rc["row_ys"]):
            y_int = int(y)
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
                "members_current": members[0] if members else None,
                "members_max": members[1] if members else None,
                "members_raw": mb_txt,
                "enter_raw": en_txt,
                "unavailable": unavail,
                "enter_xy": (int(rc["enter_btn_x"]), y_int),
            })
        return rows

    def _scan_tab_for_candidate(self, tab_name: str) -> dict[str, Any] | None:
        """在指定页签（private/public）扫描第 1 页与必要时第 2 页，返回最优可入场条目。"""
        rc = self.coords["recruit"]
        tab_xy = tuple(rc["tab_private"] if tab_name == "private" else rc["tab_public"])
        self._safe_tap(tab_xy, f"recruit_tab_{tab_name}")

        page1_rows = self._scan_recruit_page_rows(page_index=0)
        best_p1 = select_best_recruit_candidate(
            page1_rows,
            allowed_levels=self.allowed_levels,
            prefer_high_level=self.prefer_high_level,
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
        page2_rows = self._scan_recruit_page_rows(page_index=1)
        best_p2 = select_best_recruit_candidate(
            page2_rows,
            allowed_levels=self.allowed_levels,
            prefer_high_level=self.prefer_high_level,
        )
        if best_p2 is not None and (
            best_p1 is None
            or (self.prefer_high_level and int(best_p2["level"]) > int(best_p1["level"]))
        ):
            best_p2["source_tab"] = tab_name
            return best_p2

        if best_p1 is not None:
            # 回到第 1 页再点击第 1 页条目，确保坐标精确一致
            self._safe_swipe(
                tuple(rc["list_scroll_top_start"]),
                tuple(rc["list_scroll_top_end"]),
                f"recruit_scroll_back_p1_{tab_name}",
            )
            best_p1["source_tab"] = tab_name
            return best_p1
        return None

    def _find_candidate_with_refresh(self, boss_info: dict[str, Any]) -> dict[str, Any] | None:
        """非公开招募优先 -> 公开招募兜底 -> 列表为空按 refresh_wait 刷新最多 max_refreshes 次。"""
        rc = self.coords["recruit"]
        for refresh_idx in range(self.max_refreshes + 1):
            for tab_name in ("private", "public"):
                cand = self._scan_tab_for_candidate(tab_name)
                if cand is not None:
                    cand["refreshes_used"] = refresh_idx
                    return cand
            if refresh_idx < self.max_refreshes:
                self._emit(
                    f"[expedition] {boss_info['boss_zh']} 暂无可用房间，刷新 ({refresh_idx + 1}/{self.max_refreshes})..."
                )
                self._safe_tap(tuple(rc["refresh_btn"]), f"recruit_refresh_{refresh_idx + 1}", wait_s=0.0)
                if self.refresh_wait_s > 0:
                    self._sleep_fn(self.refresh_wait_s)
        return None

    # ------------------------------------------------------------------
    # 行动力不足「生命之叶」补体硬门禁（最高安全优先级）
    # ------------------------------------------------------------------

    def _cancel_stamina_popup(self, classified: dict[str, Any], label: str) -> None:
        cancel_box = classified.get("cancel_box")
        if cancel_box is not None:
            self._safe_tap((int(cancel_box["cx"]), int(cancel_box["cy"])), label)
        else:
            self._safe_tap(tuple(self.coords["stamina"]["cancel_btn"]), label)

    def _handle_stamina_popup(self, boxes: Sequence[dict[str, Any]]) -> tuple[bool, str]:
        """处理行动力不足弹窗。

        返回 (refilled_ok, stop_reason):
        - (True, ""): 生命之叶补体成功并计数 +1，可重试点击战斗开始；
        - (False, reason): 安全取消弹窗并触发优雅停机或 Fail-Closed 中止。
        """
        classified = classify_stamina_popup(boxes)
        if not classified["is_stamina_popup"]:
            return False, ""

        # 硬门禁 1：天空石永久硬禁（纯天空石弹窗直接取消）
        if classified["has_skystone_only"]:
            self._cancel_stamina_popup(classified, "stamina_cancel_skystone_blocked")
            raise ExpeditionSafetyError(
                "SKYSTONE_POPUP_BLOCKED",
                "检测到仅含天空石/商城选项的行动力弹窗，已强制取消并拦截",
                {"ocr_text": classified["full_text"]},
            )

        # 硬门禁 2：默认 max_leifs=0 或已达上限，直接安全取消并优雅停机
        if self.max_leifs <= 0:
            self._cancel_stamina_popup(classified, "stamina_cancel_zero_leifs")
            return False, "OUT_OF_STAMINA"
        if self.leifs_used >= self.max_leifs:
            self._cancel_stamina_popup(classified, "stamina_cancel_leif_limit")
            return False, "LEIF_LIMIT_REACHED"

        # 硬门禁 3：未通过 OCR 识别到「生命之叶」卡片，立即 Fail-Closed 取消
        leif_box = classified.get("leif_box")
        if leif_box is None:
            self._cancel_stamina_popup(classified, "stamina_cancel_no_leif_card")
            raise ExpeditionSafetyError(
                "STAMINA_LEIF_NOT_FOUND",
                "行动力弹窗未通过 OCR 定位到「生命之叶」选项，已 Fail-Closed 取消",
                {"ocr_text": classified["full_text"]},
            )

        # 硬门禁 4：检测到生命之叶已耗尽
        if classified["leif_depleted"]:
            self._cancel_stamina_popup(classified, "stamina_cancel_leifs_depleted")
            return False, "LEIFS_DEPLETED"

        # 先点击 OCR 定位到的「生命之叶」卡片，再重新抓帧核验最终确认按钮
        self._safe_tap((int(leif_box["cx"]), int(leif_box["cy"])), "stamina_select_leif")
        _, verify_boxes = self._refresh_screen()
        verified = classify_stamina_popup(verify_boxes)

        if verified["leif_box"] is None:
            self._cancel_stamina_popup(verified, "stamina_cancel_leif_verify_lost")
            raise ExpeditionSafetyError(
                "STAMINA_LEIF_VERIFY_FAILED",
                "选中生命之叶后复检未命中「生命之叶」，已取消",
                {"ocr_text": verified["full_text"]},
            )
        if verified["confirm_forbidden_hits"]:
            self._cancel_stamina_popup(verified, "stamina_cancel_forbidden_confirm")
            raise ExpeditionSafetyError(
                "SKYSTONE_CONFIRM_BLOCKED",
                f"行动力确认按钮或近邻区域命中禁词 {verified['confirm_forbidden_hits']}，已强制取消",
                {"forbidden_hits": verified["confirm_forbidden_hits"], "ocr_text": verified["full_text"]},
            )
        if verified["leif_depleted"]:
            self._cancel_stamina_popup(verified, "stamina_cancel_leifs_depleted_after_select")
            return False, "LEIFS_DEPLETED"

        confirm_box = verified.get("confirm_box")
        if confirm_box is None:
            self._cancel_stamina_popup(verified, "stamina_cancel_no_safe_confirm")
            raise ExpeditionSafetyError(
                "STAMINA_CONFIRM_NOT_FOUND",
                "行动力弹窗未定位到安全确认按钮，已 Fail-Closed 取消",
                {"ocr_text": verified["full_text"]},
            )

        # 二次防超限断言
        if self.leifs_used >= self.max_leifs:
            self._cancel_stamina_popup(verified, "stamina_cancel_leif_race_guard")
            return False, "LEIF_LIMIT_REACHED"

        self.leifs_used += 1
        self.leif_refill_log.append({
            "index": self.leifs_used,
            "max_leifs": self.max_leifs,
            "confirm_text": confirm_box.get("text", ""),
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })
        self._emit(f"[expedition] 行动力不足，已通过 OCR 核验使用生命之叶 ({self.leifs_used}/{self.max_leifs})")
        self._safe_tap((int(confirm_box["cx"]), int(confirm_box["cy"])), f"stamina_confirm_leif_{self.leifs_used}")
        self._refresh_screen()
        return True, ""

    # ------------------------------------------------------------------
    # 房间页 -> 准备战斗页 -> 战斗监控 -> 结算与领取全部结果
    # ------------------------------------------------------------------

    def _dismiss_room_unavailable_popup(self) -> None:
        ok_box = find_box_by_keywords(
            self._last_boxes,
            ("确认", "关闭"),
            exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
        )
        if ok_box is not None:
            self._safe_tap((int(ok_box["cx"]), int(ok_box["cy"])), "room_unavailable_confirm")
        else:
            self._safe_tap(tuple(self.coords["room"]["sweep_confirm_btn"]), "room_unavailable_confirm_fallback")

    def _enter_room_from_recruit(self, candidate: dict[str, Any]) -> str:
        """点击招募条目「入场」，确认到达房间页或识别已满/失效回退。返回 'ROOM' / 'UNAVAILABLE'。"""
        enter_xy = tuple(candidate["enter_xy"])
        arrived = self._tap_and_wait_arrival(
            enter_xy,
            f"recruit_enter_lv{candidate['level']}",
            lambda: self._is_on_room_page() or self._has_room_unavailable_notice(),
            fail_code="PAGE_TRANSITION_TIMEOUT",
            fail_message="点击远征「入场」后进入房间页超时",
        )
        if arrived and self._has_room_unavailable_notice() and not self._is_on_room_page():
            self._dismiss_room_unavailable_popup()
            return "UNAVAILABLE"
        return "ROOM"

    def _try_sweep_in_room(self, boss_info: dict[str, Any], candidate: dict[str, Any], run_index: int) -> dict[str, Any] | None:
        """若 --allow-sweep 开启且房间页扫荡亮起并有赛季最高伤害记录，执行扫荡。"""
        if not self.allow_sweep:
            return None
        sweep_roi = tuple(self.coords["room"]["sweep_roi"])
        if not is_sweep_available(self._last_frame, self._last_boxes, sweep_roi):
            return None

        t0 = self._clock_fn()
        leifs_before = self.leifs_used
        self._safe_tap(tuple(self.coords["room"]["sweep_btn"]), f"room_sweep_{boss_info['boss_id']}")
        _, boxes = self._refresh_screen()

        if classify_stamina_popup(boxes)["is_stamina_popup"]:
            refilled, stop_reason = self._handle_stamina_popup(boxes)
            if not refilled:
                return {"_stop_reason": stop_reason}
            self._safe_tap(tuple(self.coords["room"]["sweep_btn"]), f"room_sweep_after_leif_{boss_info['boss_id']}")
            _, boxes = self._refresh_screen()

        # 若有扫荡二次确认弹窗，安全点击确认
        confirm_box = find_box_by_keywords(
            boxes,
            ("确认", "扫荡"),
            min_y=360,
            max_y=600,
            exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
        )
        if confirm_box is not None:
            self._safe_tap((int(confirm_box["cx"]), int(confirm_box["cy"])), "room_sweep_confirm")
            self._refresh_screen()

        settle_info = detect_settlement_state(self._last_boxes)
        if settle_info["settled"]:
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
        """在准备战斗页切换到指定首领队并校验左侧高亮/标题。"""
        slot_xy = tuple(self.coords["prep"]["team_slots"][int(team_id)])
        self._tap_and_wait_arrival(
            slot_xy,
            f"prep_select_team_{team_id}",
            lambda: is_team_slot_highlighted(self._last_frame, self._last_boxes, int(team_id), slot_xy),
            fail_code="TEAM_SELECT_TIMEOUT",
            fail_message=f"切换远征队 {team_id} 校验超时（疑似卡顿吞点）",
        )

    def _start_battle_with_stamina_guard(self, boss_info: dict[str, Any]) -> tuple[bool, str]:
        """点击「战斗开始」，拦截行动力弹窗并确认进入战斗（支持卡顿重试）。"""
        start_xy = tuple(self.coords["prep"]["start_battle_btn"])
        for _cycle in range(2):
            arrived = self._tap_and_wait_arrival(
                start_xy,
                f"prep_start_battle_{boss_info['boss_id']}",
                lambda: (
                    self._is_in_battle_or_settled()
                    or classify_stamina_popup(self._last_boxes)["is_stamina_popup"]
                    or self._has_room_unavailable_notice()
                ),
                fail_code="PAGE_TRANSITION_TIMEOUT",
                fail_message=f"{boss_info['boss_zh']} 点击「战斗开始」后未进入战斗且无弹窗",
            )
            if not arrived:
                return False, "START_BATTLE_TIMEOUT"
            if self._has_room_unavailable_notice():
                self._dismiss_room_unavailable_popup()
                return False, "ROOM_UNAVAILABLE"
            if classify_stamina_popup(self._last_boxes)["is_stamina_popup"]:
                refilled, stop_reason = self._handle_stamina_popup(self._last_boxes)
                if not refilled:
                    return False, stop_reason
                continue
            return True, ""
        raise ExpeditionSafetyError(
            "STAMINA_REFILL_LOOP",
            "使用生命之叶补体后仍连续弹出体力不足，已 Fail-Closed 中止",
        )

    def _monitor_battle_until_settled(self) -> dict[str, Any]:
        """监控战斗：确保自动战斗开启，轮询直到出现结算页或超时 Fail-Closed。"""
        auto_roi = tuple(self.coords["battle"]["auto_battle_roi"])
        auto_btn = tuple(self.coords["battle"]["auto_battle_btn"])
        checked_auto = False

        deadline = self._clock_fn() + max(0.0, self.battle_timeout_s)
        max_polls = (
            max(5, int(self.battle_timeout_s / max(self.battle_poll_interval_s, 0.05)) + 5)
            if self.battle_poll_interval_s > 0
            else 50
        )
        for poll_idx in range(max_polls):
            settle = detect_settlement_state(self._last_boxes)
            if settle["settled"]:
                return settle
            if not checked_auto:
                checked_auto = True
                if not is_auto_battle_enabled(self._last_frame, self._last_boxes, auto_roi):
                    self._safe_tap(auto_btn, "battle_enable_auto")
            if self.battle_poll_interval_s > 0:
                if self._clock_fn() >= deadline:
                    break
                self._sleep_fn(self.battle_poll_interval_s)
            elif poll_idx >= max_polls - 1:
                break
            self._refresh_screen()

        raise ExpeditionSafetyError(
            "BATTLE_MONITOR_TIMEOUT",
            f"远征战斗监控超过 {self.battle_timeout_s:.1f}s 未检测到结算页",
            {"last_ocr": join_boxes_text(self._last_boxes)},
        )

    def _exit_settlement(self) -> None:
        """点击结算页确认/离开，轮询确认返回招募页或远征地图。"""
        settle = detect_settlement_state(self._last_boxes)
        action_box = settle.get("action_box")
        exit_xy = (
            (int(action_box["cx"]), int(action_box["cy"]))
            if action_box is not None
            else tuple(self.coords["settle"]["confirm_btn"])
        )
        self._tap_and_wait_arrival(
            exit_xy,
            "settle_exit",
            lambda: self._is_on_recruit_page() or self._is_on_map_page(),
            fail_code="SETTLE_EXIT_TIMEOUT",
            fail_message="点击结算确认/离开后未返回招募页或远征地图",
        )

    def _return_to_map_from_recruit(self) -> None:
        if self._is_on_map_page():
            return
        self._tap_and_wait_arrival(
            tuple(self.coords["recruit"]["back_btn"]),
            "recruit_back_to_map",
            self._is_on_map_page,
            fail_code="RETURN_MAP_TIMEOUT",
            fail_message="从招募列表返回远征主地图超时",
        )

    def _enter_boss_recruit_from_map(self, boss_info: dict[str, Any]) -> None:
        self._tap_and_wait_arrival(
            tuple(boss_info["tap"]),
            f"map_open_{boss_info['boss_id']}",
            self._is_on_recruit_page,
            fail_code="ENTER_RECRUIT_TIMEOUT",
            fail_message=f"点击首领 {boss_info['boss_zh']} 进入招募列表超时",
        )

    def claim_all_results_on_map(self) -> bool:
        """在远征主地图点击「查看全部结果 (865, 665)」领取所有已完成远征积分与奖励。"""
        if not self._is_on_map_page():
            self._refresh_screen()
        if not self._is_on_map_page():
            return False

        self._safe_tap(tuple(self.coords["map"]["claim_all_btn"]), "map_claim_all_results")
        self.claim_all_count += 1
        self.runs_since_claim = 0

        for step in range(4):
            _, boxes = self._refresh_screen()
            if self._is_on_map_page() and step > 0:
                break
            btn = find_box_by_keywords(
                boxes,
                ("全部领取", "领取", "确认", "关闭"),
                exclude_keywords=SKYSTONE_FORBIDDEN_BUTTON_KEYWORDS,
            )
            if btn is not None:
                self._safe_tap((int(btn["cx"]), int(btn["cy"])), f"claim_all_step_{step + 1}")
            elif not self._is_on_map_page():
                self._safe_tap(tuple(self.coords["map"]["claim_confirm_btn"]), f"claim_all_fallback_{step + 1}")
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
        if not self.checkpoint_path:
            return
        save_checkpoint(
            self.checkpoint_path,
            {
                "schema_version": EXPEDITION_SCHEMA_VERSION,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "stop_reason": stop_reason,
                "runs_completed": len(self.runs),
                "leifs_used": self.leifs_used,
                "claim_all_count": self.claim_all_count,
                "lag_retries": self.lag_retries,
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
            "claim_all_count": self.claim_all_count,
            "lag_retries": 0,
            "strategy": {
                "boss_filter": self.boss_filter if self.boss_filter else ["all"],
                "allowed_levels": list(self.allowed_levels),
                "prefer_high_level": self.prefer_high_level,
                "recruit_priority": ["private", "public"],
                "max_refreshes": self.max_refreshes,
                "refresh_wait_s": self.refresh_wait_s,
                "claim_interval": self.claim_interval,
                "allow_sweep": self.allow_sweep,
                "skip_maxed": self.skip_maxed,
                "max_lag_retries": self.max_lag_retries,
            },
            "team_map": dict(self.team_map),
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

    def run(self) -> dict[str, Any]:
        """主执行入口：dry_run=True 返回完整策略摘要且 0 点击；dry_run=False 运行实机远征循环。"""
        if self.dry_run:
            return self.build_dry_run_summary()
        if self.driver is None:
            raise ExpeditionSafetyError("DRIVER_MISSING", "执行模式（--execute）缺少实机 driver")

        env_info = self.driver.verify_env()
        self._refresh_screen()
        if not self._is_on_map_page():
            raise ExpeditionSafetyError(
                "NOT_ON_EXPEDITION_MAP",
                "请先进入远征主地图页面（含「查看全部结果」/「我的通缉传单」）后再执行",
                {"ocr_text": join_boxes_text(self._last_boxes)},
            )

        detected = self.scan_expedition_map()
        if not detected:
            raise ExpeditionSafetyError(
                "NO_BOSSES_DETECTED",
                "远征主地图未识别到任何当期首领卡片",
            )

        queue = self._resolve_target_boss_queue(detected)
        if not queue:
            return self._build_final_report(
                ok=True,
                stop_reason="ALL_TARGET_BOSSES_MAXED_OR_MISSING",
                env_info=env_info,
            )

        stop_reason = "MAX_RUNS_REACHED"
        boss_idx = 0
        consecutive_empty_bosses = 0

        while len(self.runs) < self.max_runs:
            if consecutive_empty_bosses >= len(queue):
                stop_reason = "NO_CANDIDATES_ACROSS_ALL_BOSSES"
                break

            boss_info = queue[boss_idx % len(queue)]
            self._enter_boss_recruit_from_map(boss_info)

            found_any_for_boss = False
            boss_stopped_globally = False

            while len(self.runs) < self.max_runs:
                candidate = self._find_candidate_with_refresh(boss_info)
                if candidate is None:
                    break

                room_state = self._enter_room_from_recruit(candidate)
                if room_state == "UNAVAILABLE":
                    continue

                run_index = len(self.runs) + 1
                sweep_rec = self._try_sweep_in_room(boss_info, candidate, run_index)
                if sweep_rec is not None:
                    if "_stop_reason" in sweep_rec:
                        stop_reason = str(sweep_rec["_stop_reason"])
                        boss_stopped_globally = True
                        break
                    found_any_for_boss = True
                    consecutive_empty_bosses = 0
                    self.runs.append(sweep_rec)
                    self.runs_since_claim += 1
                    self._emit(self._format_single_run_report(sweep_rec))
                    self._persist_checkpoint("IN_PROGRESS")
                else:
                    # 房间页 -> 准备战斗页
                    self._tap_and_wait_arrival(
                        tuple(self.coords["room"]["prep_battle_btn"]),
                        f"room_prep_battle_{boss_info['boss_id']}",
                        self._is_on_prep_page,
                        fail_code="PAGE_TRANSITION_TIMEOUT",
                        fail_message="点击「准备战斗」后进入准备页超时",
                    )
                    self._select_team_on_prep(int(boss_info["team_id"]))

                    t0 = self._clock_fn()
                    leifs_before = self.leifs_used
                    started, reason = self._start_battle_with_stamina_guard(boss_info)
                    if not started:
                        if reason == "ROOM_UNAVAILABLE":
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
                        "source_tab": str(candidate.get("source_tab", "public")),
                        "team_id": int(boss_info["team_id"]),
                        "sweep_used": False,
                        "leifs_used_this_run": self.leifs_used - leifs_before,
                        "duration_s": duration_s,
                        "damage": settle.get("damage"),
                        "outcome": settle.get("outcome", "SETTLED"),
                        "timestamp": datetime.now().isoformat(timespec="seconds"),
                    }
                    found_any_for_boss = True
                    consecutive_empty_bosses = 0
                    self.runs.append(rec)
                    self.runs_since_claim += 1
                    self._emit(self._format_single_run_report(rec))
                    self._persist_checkpoint("IN_PROGRESS")
                    self._exit_settlement()

                # 达到周期领取阈值时回远征地图领取全部结果
                if self.claim_interval > 0 and self.runs_since_claim >= self.claim_interval:
                    if not self._is_on_map_page():
                        self._return_to_map_from_recruit()
                    self.claim_all_results_on_map()
                    if len(self.runs) < self.max_runs:
                        self._enter_boss_recruit_from_map(boss_info)

                # 若结算后直接回到了地图，需要重新进该首领招募页（除非已达上限）
                if len(self.runs) < self.max_runs and self._is_on_map_page():
                    self._enter_boss_recruit_from_map(boss_info)

            if boss_stopped_globally:
                break

            # 轮转下一个首领或收尾前返回主地图并领取未领奖励
            if not self._is_on_map_page():
                self._return_to_map_from_recruit()
            if self.runs_since_claim > 0:
                self.claim_all_results_on_map()

            if len(self.runs) >= self.max_runs:
                break
            if not found_any_for_boss:
                consecutive_empty_bosses += 1
            boss_idx += 1

        if self._is_on_map_page() and self.runs_since_claim > 0:
            self.claim_all_results_on_map()

        self._persist_checkpoint(stop_reason)
        return self._build_final_report(ok=True, stop_reason=stop_reason, env_info=env_info)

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
            "claim_all_count": self.claim_all_count,
            "lag_retries": self.lag_retries,
            "team_map": dict(self.team_map),
            "detected_bosses": self.detected_bosses,
            "safety": dict(self.safety),
            "runs": list(self.runs),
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
    p.add_argument(
        "--levels",
        default=None,
        help="允许入场的远征阶段（默认 1,2,3）",
    )
    p.add_argument(
        "--prefer-high-level",
        action="store_true",
        default=None,
        help="优先选择高阶段房间（3 > 2 > 1）",
    )
    p.add_argument(
        "--team-map",
        default=None,
        help="覆写默认首领->远征队映射（如 moroi=5,symaqus=3,gigantes=4 或 JSON）",
    )
    p.add_argument("--max-runs", type=int, default=None, help="最大执行场次（默认 30）")
    p.add_argument("--max-refreshes", type=int, default=None, help="单首领空列表最大刷新次数（默认 8）")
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
    p.add_argument(
        "--no-skip-maxed",
        dest="skip_maxed",
        action="store_false",
        default=None,
        help="不跳过地图上已满额的首领",
    )
    p.add_argument("--battle-timeout", type=float, default=None, help="单场战斗最大监控秒数（默认 480）")
    p.add_argument("--battle-poll-interval", type=float, default=None, help="战斗状态轮询间隔秒数（默认 3.0）")
    p.add_argument("--config", default="", help="可选 JSON 配置文件（支持 coord_overrides 坐标覆写）")
    p.add_argument("--resume", default="", help="可选断点续跑 checkpoint JSON 路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", action="store_true")
    return p


def run_cli(args: Any, *, driver: ExpeditionDriverProtocol | None = None) -> int:
    """`expedition` 子命令统一执行入口（兼容 e7_cli.py 与独立脚本调用）。"""
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    resume_path = str(getattr(args, "resume", "") or "").strip()

    ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not audit_log and out_dir:
        audit_log = os.path.join(out_dir, f"expedition_report_{ts_tag}.json")
    checkpoint_path = resume_path or (os.path.join(out_dir, "expedition_checkpoint.json") if out_dir else "")

    owns_driver = False
    eff_driver = driver
    try:
        cfg_path = str(getattr(args, "config", "") or "").strip()
        raw_cfg = _load_config_file(cfg_path) if cfg_path else {}

        bosses = _pick_cli_or_cfg(getattr(args, "bosses", None), raw_cfg, "bosses", "all")
        levels = _pick_cli_or_cfg(getattr(args, "levels", None), raw_cfg, "levels", "1,2,3")
        prefer_high_level = bool(
            _pick_cli_or_cfg(getattr(args, "prefer_high_level", None), raw_cfg, "prefer_high_level", False)
        )
        team_map = _pick_cli_or_cfg(getattr(args, "team_map", None), raw_cfg, "team_map", None)
        max_runs = int(_pick_cli_or_cfg(getattr(args, "max_runs", None), raw_cfg, "max_runs", DEFAULT_MAX_RUNS))
        max_refreshes = int(
            _pick_cli_or_cfg(getattr(args, "max_refreshes", None), raw_cfg, "max_refreshes", DEFAULT_MAX_REFRESHES)
        )
        refresh_wait_s = float(
            _pick_cli_or_cfg(getattr(args, "refresh_wait", None), raw_cfg, "refresh_wait", DEFAULT_REFRESH_WAIT_S)
        )
        claim_interval = int(
            _pick_cli_or_cfg(getattr(args, "claim_interval", None), raw_cfg, "claim_interval", DEFAULT_CLAIM_INTERVAL)
        )
        max_leifs = int(_pick_cli_or_cfg(getattr(args, "max_leifs", None), raw_cfg, "max_leifs", 0))
        raw_confirm = _pick_cli_or_cfg(getattr(args, "confirm_max_leifs", None), raw_cfg, "confirm_max_leifs", None)
        confirm_max_leifs = int(raw_confirm) if raw_confirm is not None else None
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
            team_map=team_map,
            max_runs=max_runs,
            max_refreshes=max_refreshes,
            refresh_wait_s=refresh_wait_s,
            claim_interval=claim_interval,
            max_leifs=max_leifs,
            confirm_max_leifs=confirm_max_leifs,
            allow_skystone=allow_skystone,
            allow_sweep=allow_sweep,
            skip_maxed=skip_maxed,
            battle_timeout_s=battle_timeout_s,
            battle_poll_interval_s=battle_poll_s,
            coord_overrides=coord_overrides,
            raw_config=raw_cfg,
            checkpoint_path=checkpoint_path,
            progress_cb=lambda msg: print(msg, flush=True),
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
                f"claims={res['claim_all_count']} actions={res['actions_executed']}",
                flush=True,
            )
        return 0 if res.get("ok") else 1
    except (ExpeditionSafetyError, ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        err = {
            "schema_version": EXPEDITION_SCHEMA_VERSION,
            "mode": "execute" if is_execute else "dry_run",
            "ok": False,
            "stop_reason": getattr(exc, "code", "INVALID_CONFIG"),
            "code": getattr(exc, "code", "INVALID_CONFIG"),
            "error": str(exc),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "actions_executed": 0,
            "runs_completed": 0,
            "max_runs": 0,
            "leifs_used": 0,
            "claim_all_count": 0,
            "lag_retries": 0,
            "safety": {"allow_skystone": False, "max_leifs": 0},
            "runs": [],
        }
        if audit_log:
            write_expedition_reports(err, json_path=audit_log)
        if getattr(args, "json_out", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            print(f"[expedition] 中止: {exc}", file=sys.stderr, flush=True)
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
