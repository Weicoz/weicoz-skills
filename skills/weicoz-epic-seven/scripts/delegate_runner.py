#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中通用原生「托管战斗」自动化编排模块（v1.0.0，开源零硬编码）。

复用 scripts/e7_fast_driver.py（FastScreenCapture + PersistentAdbShell + FastOcrEngine），
适用于降临（advent）、讨伐（hunt）、精灵祭坛（altar）、支线（sidestory）、裂隙（rift）五类副本：
1. 硬安全门禁：
   - 默认 dry_run=True（仅显式 --execute 才执行实机点击）；
   - 默认硬锁 max_leifs=0 且 allow_skystone=False（天空石永久硬禁；仅显式 --max-leifs N 且二次校验数值匹配才允许消耗叶子）；
   - 托管前置双检查：宠物同行检查（支持实测坐标 (88,639)->(482,616) 自动同行或报错中止）+ 1 次首通记录检查。
2. 托管弹窗确定性操控（1280x720 简中校准坐标，支持 config 覆写）：
   - 打开托管弹窗 (224,679) -> 强制勾选「优先使用持有的行动力 (571,322)」并像素/OCR 回读确认；
   - 按自然体力预算 --energy-budget（默认 80 体力/格，如 400=5/100）计算并校准滑块，max_leifs=0 时严禁超出当前持有体力；
   - 点击「开始 (640,628)」与「确认 (748,460)」前均执行弹窗全量 OCR 核验与禁词拦截，不符立即取消中止；
   - 确认后轮询校验「托管战斗已开始」toast 或运行态标识，返回结构化 JSON。
3. 托管状态查询与结算收菜：
   - check_delegated_status()：只读查询运行态、剩余场次与剩余时间（供跨游切换前安全检查复用）；
   - collect_delegated_result()：完成后安全结算并解析结构化战果。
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


DELEGATE_SCHEMA_VERSION: str = "1.0.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
ALLOW_SKYSTONE_HARD_LOCK: bool = False
DEFAULT_ENERGY_PER_UNIT: int = 80
LEIF_ENERGY_VALUE: int = 80
DEFAULT_SLIDER_MAX_UNITS: int = 100
DEFAULT_ENERGY_BUDGET: int = 400
DEFAULT_CHECKBOX_MIN_PIXELS: int = 18

DELEGATE_VALID_MODES: tuple[str, ...] = ("advent", "hunt", "altar", "sidestory", "rift")
DELEGATE_MODE_ZH: dict[str, str] = {
    "advent": "降临",
    "hunt": "讨伐",
    "altar": "精灵祭坛",
    "sidestory": "支线",
    "rift": "裂隙",
}

# 1280x720 国际服简中托管战斗实测校准坐标（可由 config.coord_overrides 覆写）
DELEGATE_COORDS: dict[str, Any] = {
    "open_delegate_btn": (224, 679),
    "pet_config_btn": (88, 639),
    "pet_accompany_btn": (482, 616),
    "prefer_stamina_checkbox": (571, 322),
    "prefer_stamina_box_roi": (556, 307, 586, 337),
    "slider_track_left": (412, 412),
    "slider_track_right": (868, 412),
    "slider_minus_btn": (374, 412),
    "slider_plus_btn": (906, 412),
    "start_btn": (640, 628),
    "confirm_btn": (748, 460),
    "cancel_btn": (532, 460),
    "popup_close_btn": (956, 128),
    "status_entry_btn": (1152, 588),
    "collect_confirm_btn": (640, 615),
    "top_energy_roi": (510, 10, 660, 52),
    "pet_icon_roi": (50, 600, 126, 675),
}

SKYSTONE_FORBIDDEN_CONFIG_KEYS: tuple[str, ...] = (
    "allow_skystone",
    "use_skystone",
    "buy_skystone",
    "refill_with_skystone",
    "auto_buy_skystone",
)

DELEGATE_FORBIDDEN_POPUP_KEYWORDS: tuple[str, ...] = (
    "天空石",
    "消耗天空石",
    "使用天空石",
    "购买行动力",
    "补充行动力",
    "恢复行动力",
    "叶子不足",
    "生命之叶不足",
    "行动力不足",
    "行动力商店",
)

PET_MISSING_KEYWORDS: tuple[str, ...] = (
    "需先配置宠物才可开始托管战斗",
    "需先配置宠物",
    "先配置宠物",
    "没有配置宠物",
    "未配置宠物",
    "没有同行宠物",
)

FIRST_CLEAR_REQUIRED_KEYWORDS: tuple[str, ...] = (
    "为预估战斗时长，需要留下1次通关记录",
    "为预估战斗时长,需要留下1次通关记录",
    "为预估战斗时长",
    "需要留下1次通关记录",
    "留下1次通关记录",
    "至少通关1次",
    "尚无通关记录",
)

DELEGATE_POPUP_KEYWORDS: tuple[str, ...] = (
    "托管战斗",
    "优先使用持有的行动力",
    "开始托管",
    "预计消耗",
    "预计完成",
)

DELEGATE_STARTED_KEYWORDS: tuple[str, ...] = (
    "托管战斗已开始",
    "已开始托管战斗",
    "托管战斗进行中",
    "托管进行中",
)

DELEGATE_RUNNING_KEYWORDS: tuple[str, ...] = (
    "托管战斗进行中",
    "托管进行中",
    "托管中",
    "剩余时间",
    "剩余场次",
    "剩余次数",
)

DELEGATE_COMPLETED_KEYWORDS: tuple[str, ...] = (
    "托管战斗已完成",
    "托管战斗结束",
    "托管完成",
    "托管结果",
    "查看托管结果",
    "领取托管奖励",
)


class DelegateSafetyError(RuntimeError):
    """托管战斗安全门禁触发异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.details = details or {}


class DelegateDriverProtocol(Protocol):
    """托管战斗驱动协议（生产实现复用 E7FastDriver，单测可完全离线注入桩）。"""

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


class LiveDelegateDriver:
    """实机托管驱动：完全复用 e7_fast_driver.py（FastScreenCapture + PersistentAdbShell + FastOcrEngine）。"""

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
        if (w, h) != EXPECTED_RESOLUTION:
            raise DelegateSafetyError(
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
# 纯函数校验、坐标覆写、视觉勾选回读与 OCR 解析原语（离线 100% 可测）
# ============================================================================

def normalize_delegate_mode(mode: str) -> str:
    raw = str(mode or "advent").strip().lower()
    aliases = {
        "advent": "advent",
        "降临": "advent",
        "hunt": "hunt",
        "讨伐": "hunt",
        "altar": "altar",
        "精灵祭坛": "altar",
        "祭坛": "altar",
        "sidestory": "sidestory",
        "side_story": "sidestory",
        "支线": "sidestory",
        "支线故事": "sidestory",
        "rift": "rift",
        "裂隙": "rift",
        "异界之隙": "rift",
    }
    if raw in aliases:
        return aliases[raw]
    raise ValueError(
        f"不支持的托管副本类型: {mode!r}（可选: {'/'.join(DELEGATE_VALID_MODES)}）"
    )


def resolve_delegate_coords(coord_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并默认 1280x720 坐标与可选 config 覆写，并校验所有坐标界内。"""
    coords = dict(DELEGATE_COORDS)
    if coord_overrides:
        if not isinstance(coord_overrides, dict):
            raise ValueError("coord_overrides 必须为字典")
        for key, val in coord_overrides.items():
            if key not in coords:
                raise ValueError(f"未知坐标覆写键: {key!r}")
            if not isinstance(val, (list, tuple)) or len(val) != len(coords[key]):
                raise ValueError(f"坐标覆写 {key!r} 维度非法: {val!r}")
            coords[key] = tuple(int(v) for v in val)
    inv = verify_delegate_coordinate_invariants(coords)
    if not inv["ok"]:
        raise ValueError(f"托管坐标不变量校验失败: {'; '.join(inv['errors'])}")
    return coords


def verify_delegate_coordinate_invariants(coords: dict[str, Any] | None = None) -> dict[str, Any]:
    """校验 1280x720 托管坐标表几何不变量。"""
    tbl = coords or DELEGATE_COORDS
    w, h = EXPECTED_RESOLUTION
    errors: list[str] = []

    for key, val in tbl.items():
        if len(val) == 2:
            x, y = int(val[0]), int(val[1])
            if not (0 <= x <= w and 0 <= y <= h):
                errors.append(f"{key} 越界: ({x}, {y})")
        elif len(val) == 4:
            x1, y1, x2, y2 = (int(v) for v in val)
            if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
                errors.append(f"{key} ROI 非法: {(x1, y1, x2, y2)}")
        else:
            errors.append(f"{key} 坐标格式非法: {val!r}")

    if tbl["slider_track_left"][0] >= tbl["slider_track_right"][0]:
        errors.append("滑块左端 X 必须严格小于右端 X")

    cbx, cby = tbl["prefer_stamina_checkbox"]
    rx1, ry1, rx2, ry2 = tbl["prefer_stamina_box_roi"]
    if not (rx1 <= cbx <= rx2 and ry1 <= cby <= ry2):
        errors.append("prefer_stamina_checkbox 未落在 prefer_stamina_box_roi 内")

    return {"ok": len(errors) == 0, "errors": errors}


def assert_delegate_safety_policy(
    *,
    max_leifs: int = 0,
    confirm_max_leifs: int | None = None,
    allow_skystone: bool = False,
    raw_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """硬安全门禁：天空石永久硬禁；默认 max_leifs=0，>0 时必须提供一致二次校验值。"""
    if ALLOW_SKYSTONE_HARD_LOCK:
        raise DelegateSafetyError("SKYSTONE_LOCK_TAMPERED", "ALLOW_SKYSTONE_HARD_LOCK 必须恒为 False")
    if allow_skystone:
        raise DelegateSafetyError(
            "SKYSTONE_FORBIDDEN",
            "天空石消耗永久硬禁（allow_skystone 必须为 False）",
        )
    if isinstance(raw_config, dict):
        for key in SKYSTONE_FORBIDDEN_CONFIG_KEYS:
            if raw_config.get(key):
                raise DelegateSafetyError(
                    "SKYSTONE_FORBIDDEN",
                    f"禁止配置 {key}={raw_config.get(key)!r}：天空石消耗永久硬禁",
                    {"forbidden_key": key},
                )
        nested = raw_config.get("safety") or raw_config.get("stamina") or raw_config.get("energy")
        if isinstance(nested, dict):
            for key in SKYSTONE_FORBIDDEN_CONFIG_KEYS:
                if nested.get(key):
                    raise DelegateSafetyError(
                        "SKYSTONE_FORBIDDEN",
                        f"禁止嵌套配置 {key}={nested.get(key)!r}：天空石消耗永久硬禁",
                        {"forbidden_key": key},
                    )

    eff_leifs = int(max_leifs)
    if eff_leifs < 0:
        raise ValueError(f"max_leifs 不得为负数: {eff_leifs}")
    if eff_leifs > 0:
        if confirm_max_leifs is None:
            raise DelegateSafetyError(
                "LEIF_SECOND_CHECK_REQUIRED",
                f"显式允许消耗生命之叶（max_leifs={eff_leifs}）时必须传入一致的 confirm_max_leifs 二次校验值",
                {"max_leifs": eff_leifs},
            )
        if int(confirm_max_leifs) != eff_leifs:
            raise DelegateSafetyError(
                "LEIF_CONFIRM_MISMATCH",
                f"生命之叶二次校验不匹配: max_leifs={eff_leifs} != confirm_max_leifs={confirm_max_leifs}",
                {"max_leifs": eff_leifs, "confirm_max_leifs": int(confirm_max_leifs)},
            )

    return {
        "max_leifs": eff_leifs,
        "allow_skystone": False,
        "skystone_guard": "PERMANENTLY_BLOCKED",
        "leif_guard": "HARD_LOCKED_ZERO" if eff_leifs == 0 else f"EXPLICIT_CONFIRMED_MAX_{eff_leifs}",
    }


def compute_slider_plan(
    energy_budget: int,
    *,
    current_energy: int | None = None,
    max_leifs: int = 0,
    energy_per_unit: int = DEFAULT_ENERGY_PER_UNIT,
    max_units: int = DEFAULT_SLIDER_MAX_UNITS,
    coords: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """根据自然体力预算计算滑块档位、目标坐标与预期自然体力/叶子消耗。"""
    budget = int(energy_budget)
    unit_cost = int(energy_per_unit)
    cap_units = int(max_units)
    leif_cap = int(max_leifs)
    if budget <= 0:
        raise ValueError(f"energy_budget 必须大于 0: {budget}")
    if unit_cost <= 0 or cap_units <= 0:
        raise ValueError(f"energy_per_unit/max_units 必须大于 0: {unit_cost}/{cap_units}")

    raw_units = budget // unit_cost
    if raw_units < 1:
        raise DelegateSafetyError(
            "BUDGET_BELOW_MIN_UNIT",
            f"自然体力预算 {budget} 低于单格最小消耗 {unit_cost}，无法设置托管滑块",
            {"energy_budget": budget, "energy_per_unit": unit_cost},
        )
    target_units = min(cap_units, raw_units)
    target_energy = target_units * unit_cost

    expected_natural_energy = target_energy
    expected_leifs = 0
    if current_energy is not None:
        cur = int(current_energy)
        if cur < 0:
            raise ValueError(f"current_energy 不得为负数: {cur}")
        if leif_cap == 0:
            if target_energy > cur:
                raise DelegateSafetyError(
                    "INSUFFICIENT_NATURAL_ENERGY",
                    f"max_leifs=0 硬锁下目标消耗体力 {target_energy} 超过当前持有行动力 {cur}，拒绝开启托管",
                    {
                        "target_energy": target_energy,
                        "current_energy": cur,
                        "target_units": target_units,
                    },
                )
            expected_natural_energy = target_energy
            expected_leifs = 0
        else:
            max_total = cur + leif_cap * LEIF_ENERGY_VALUE
            if target_energy > max_total:
                raise DelegateSafetyError(
                    "INSUFFICIENT_TOTAL_ENERGY",
                    (
                        f"目标消耗体力 {target_energy} 超过当前行动力({cur}) + "
                        f"允许叶子({leif_cap}×{LEIF_ENERGY_VALUE}={leif_cap * LEIF_ENERGY_VALUE})"
                    ),
                    {
                        "target_energy": target_energy,
                        "current_energy": cur,
                        "max_leifs": leif_cap,
                        "leif_energy_value": LEIF_ENERGY_VALUE,
                        "max_total_energy": max_total,
                    },
                )
            expected_natural_energy = min(target_energy, cur)
            deficit = max(0, target_energy - cur)
            expected_leifs = (
                (deficit + LEIF_ENERGY_VALUE - 1) // LEIF_ENERGY_VALUE if deficit > 0 else 0
            )
            if expected_leifs > leif_cap:
                raise DelegateSafetyError(
                    "LEIF_LIMIT_EXCEEDED",
                    f"预计消耗叶子 {expected_leifs} 超过上限 max_leifs={leif_cap}",
                    {"expected_leifs": expected_leifs, "max_leifs": leif_cap},
                )

    tbl = coords or DELEGATE_COORDS
    lx, ly = tbl["slider_track_left"]
    rx, _ = tbl["slider_track_right"]
    ratio = (target_units - 1) / max(1, cap_units - 1)
    slider_x = int(round(lx + ratio * (rx - lx)))

    return {
        "energy_budget": budget,
        "energy_per_unit": unit_cost,
        "target_units": target_units,
        "slider_max": cap_units,
        "slider_label": f"{target_units}/{cap_units}",
        "target_energy": target_energy,
        "current_energy": current_energy,
        "expected_natural_energy": expected_natural_energy,
        "expected_leifs": expected_leifs,
        "slider_target_xy": [slider_x, int(ly)],
    }


def _find_box(boxes: Sequence[dict[str, Any]], keywords: str | Sequence[str]) -> dict[str, Any] | None:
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


def parse_current_energy(text: str) -> int | None:
    """解析顶栏当前持有行动力（如 '480/154' 或 '480' -> 480）。"""
    clean = re.sub(r"[,，\s]+", "", str(text or ""))
    if not clean:
        return None
    m_ratio = re.search(r"(\d+)\s*/\s*\d+", clean)
    if m_ratio:
        return int(m_ratio.group(1))
    m_num = re.search(r"(\d+)", clean)
    return int(m_num.group(1)) if m_num else None


def is_prefer_stamina_checked(
    img: Any,
    *,
    roi: tuple[int, int, int, int] | None = None,
    min_pixels: int = DEFAULT_CHECKBOX_MIN_PIXELS,
    ocr_texts: str = "",
) -> bool:
    """像素+OCR 双重回读「优先使用持有的行动力」复选框是否已勾选。"""
    clean = re.sub(r"\s+", "", str(ocr_texts or ""))
    if "优先使用持有的行动力[已勾选]" in clean or "优先使用持有的行动力✓" in clean:
        return True
    if "优先使用持有的行动力[未勾选]" in clean:
        return False

    if img is None:
        return False
    box = roi or DELEGATE_COORDS["prefer_stamina_box_roi"]
    crop = fd.crop_roi(img, box)
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return False
        b = crop[:, :, 0].astype(np.int16)
        g = crop[:, :, 1].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        # 勾选勾号/高亮填充：亮绿/青绿或亮金白勾选像素
        green_check = (g > 150) & ((g - r) >= 20) & ((g - b) >= 15)
        bright_check = (g > 195) & (r > 165) & (b < 140)
        cyan_check = (g > 180) & (b > 170) & (r < 120)
        count = int((green_check | bright_check | cyan_check).sum())
        return count >= int(min_pixels)

    if not crop or not crop[0]:
        return False
    count = 0
    for row in crop:
        for px in row:
            b_val, g_val, r_val = int(px[0]), int(px[1]), int(px[2])
            is_green = g_val > 150 and (g_val - r_val) >= 20 and (g_val - b_val) >= 15
            is_bright = g_val > 195 and r_val > 165 and b_val < 140
            is_cyan = g_val > 180 and b_val > 170 and r_val < 120
            if is_green or is_bright or is_cyan:
                count += 1
                if count >= int(min_pixels):
                    return True
    return False


def detect_delegate_preflight_blockers(texts: str, boxes: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """检测托管前置双检查拦截项（缺宠物 / 缺首通记录）。"""
    _ = boxes
    clean = re.sub(r"\s+", "", str(texts or ""))
    pet_hits = [kw for kw in PET_MISSING_KEYWORDS if re.sub(r"\s+", "", kw) in clean]
    clear_hits = [kw for kw in FIRST_CLEAR_REQUIRED_KEYWORDS if re.sub(r"\s+", "", kw) in clean]
    return {
        "pet_missing": len(pet_hits) > 0,
        "pet_keywords": pet_hits,
        "first_clear_missing": len(clear_hits) > 0,
        "first_clear_keywords": clear_hits,
    }


def parse_delegate_popup(texts: str, boxes: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """解析托管设置弹窗 / 二次确认弹窗全量 OCR 信息。"""
    raw = str(texts or "")
    clean = re.sub(r"\s+", "", raw)
    forbidden_hits = [kw for kw in DELEGATE_FORBIDDEN_POPUP_KEYWORDS if kw in clean]
    in_popup = any(kw in clean for kw in DELEGATE_POPUP_KEYWORDS)

    # 滑块刻度 N/100（仅匹配弹窗区域 cy > 200 且分母固定为 100，严防错抓顶栏行动力如 480/154）
    slider_current: int | None = None
    slider_max: int | None = None
    slider_pat = re.compile(r"(?<!\d)(\d{1,3})\s*/\s*100(?!\d)")
    if boxes:
        has_cy = any(isinstance(b, dict) and b.get("cy") is not None for b in boxes)
        for box in boxes:
            if not isinstance(box, dict):
                continue
            if has_cy and int(box.get("cy") or 0) <= 200:
                continue
            m_box = slider_pat.search(str(box.get("text") or ""))
            if m_box:
                cand = int(m_box.group(1))
                if 0 <= cand <= DEFAULT_SLIDER_MAX_UNITS:
                    slider_current = cand
                    slider_max = DEFAULT_SLIDER_MAX_UNITS
                    break
    else:
        m_slider = slider_pat.search(raw)
        if m_slider:
            cand = int(m_slider.group(1))
            if 0 <= cand <= DEFAULT_SLIDER_MAX_UNITS:
                slider_current = cand
                slider_max = DEFAULT_SLIDER_MAX_UNITS

    # 预计场次
    estimated_runs: int | None = None
    for pat in (
        r"(?:预计|战斗|重复)?(?:场次|次数)[:：]?\s*(\d+)",
        r"(\d+)\s*(?:次|场)",
    ):
        m_runs = re.search(pat, clean)
        if m_runs:
            estimated_runs = int(m_runs.group(1))
            break

    # 预计耗时与完成时间
    estimated_duration = ""
    m_dur = re.search(r"(\d{1,2}:\d{2}:\d{2}|\d+小时\d+分(?:钟)?|\d+分\d+秒|\d+分钟?)", clean)
    if m_dur:
        estimated_duration = m_dur.group(1)

    estimated_finish_time = ""
    m_fin = re.search(r"(?:预计完成|完成时间|结束时间)[:：]?(\d{1,2}:\d{2})", clean)
    if m_fin:
        estimated_finish_time = m_fin.group(1)

    # 预计消耗行动力
    planned_energy: int | None = None
    for pat in (
        r"(?:消耗|预计消耗|使用)?(?:持有的)?(?:行动力|体力)[:：x×]?(\d+)",
        r"(?:行动力|体力)\s*[-:：]?\s*(\d+)",
    ):
        m_en = re.search(pat, clean)
        if m_en:
            planned_energy = int(m_en.group(1))
            break

    # 预计消耗生命之叶（默认为 0；若出现非零数字则如实提取）
    planned_leifs = 0
    mentions_leif = ("生命之叶" in clean) or ("叶子" in clean)
    for pat in (
        r"(?:消耗|使用)?(?:生命之叶|叶子)[:：x×]?(\d+)",
        r"(\d+)\s*(?:个)?(?:生命之叶|叶子)",
    ):
        m_lf = re.search(pat, clean)
        if m_lf:
            planned_leifs = int(m_lf.group(1))
            break

    # 检查是否明确提到消耗叶子但未标明 0（如 "使用生命之叶恢复"）
    ambiguous_leif_consume = (
        mentions_leif
        and planned_leifs == 0
        and any(w in clean for w in ("使用生命之叶", "消耗生命之叶", "消耗叶子", "使用叶子"))
        and "生命之叶0" not in clean
        and "生命之叶:0" not in clean
        and "生命之叶：0" not in clean
        and "叶子0" not in clean
    )

    return {
        "in_delegate_popup": in_popup,
        "slider_current": slider_current,
        "slider_max": slider_max,
        "estimated_runs": estimated_runs,
        "estimated_duration": estimated_duration,
        "estimated_finish_time": estimated_finish_time,
        "planned_energy": planned_energy,
        "planned_leifs": planned_leifs,
        "ambiguous_leif_consume": ambiguous_leif_consume,
        "forbidden_hits": forbidden_hits,
        "raw_text": raw,
        "box_count": len(boxes or ()),
    }


def verify_delegate_popup_safety(
    parsed: dict[str, Any],
    *,
    max_energy: int,
    max_leifs: int = 0,
    expected_leifs: int = 0,
    current_energy: int | None = None,
) -> dict[str, Any]:
    """点击开始/确认前强制全量弹窗 OCR 核验：发现禁词、超预算或非法叶子消耗立即拒绝。"""
    reasons: list[dict[str, Any]] = []
    forbidden = list(parsed.get("forbidden_hits") or [])
    if forbidden:
        reasons.append({
            "code": "FORBIDDEN_POPUP_KEYWORD",
            "message": f"弹窗命中禁词: {forbidden}",
            "keywords": forbidden,
        })

    planned_leifs = int(parsed.get("planned_leifs") or 0)
    if parsed.get("ambiguous_leif_consume") and max_leifs == 0:
        reasons.append({
            "code": "LEIF_FORBIDDEN",
            "message": "max_leifs=0 硬锁下检测到不明数量生命之叶消耗文案",
        })
    if max_leifs == 0 and planned_leifs > 0:
        reasons.append({
            "code": "LEIF_FORBIDDEN",
            "message": f"max_leifs=0 硬锁下弹窗拟消耗生命之叶 {planned_leifs} 个",
            "planned_leifs": planned_leifs,
        })
    elif planned_leifs > max_leifs:
        reasons.append({
            "code": "LEIF_LIMIT_EXCEEDED",
            "message": f"弹窗拟消耗生命之叶 {planned_leifs} 超过上限 max_leifs={max_leifs}",
            "planned_leifs": planned_leifs,
            "max_leifs": max_leifs,
        })
    elif max_leifs > 0 and expected_leifs > 0 and planned_leifs > expected_leifs:
        reasons.append({
            "code": "LEIF_POPUP_MISMATCH",
            "message": f"弹窗拟消耗叶子 {planned_leifs} 高于计划值 {expected_leifs}",
            "planned_leifs": planned_leifs,
            "expected_leifs": expected_leifs,
        })

    planned_energy = parsed.get("planned_energy")
    if planned_energy is None:
        reasons.append({
            "code": "PLANNED_ENERGY_UNKNOWN",
            "message": "弹窗 OCR 未识别到预计消耗行动力，严格 Fail-Closed 拒绝放行",
        })
    else:
        pe = int(planned_energy)
        if pe > int(max_energy):
            reasons.append({
                "code": "ENERGY_BUDGET_EXCEEDED",
                "message": f"弹窗预计消耗体力 {pe} 超过预算上限 {max_energy}",
                "planned_energy": pe,
                "max_energy": int(max_energy),
            })
        if max_leifs == 0:
            if current_energy is None:
                reasons.append({
                    "code": "CURRENT_ENERGY_UNKNOWN",
                    "message": "max_leifs=0 下无法确认当前持有行动力，严格 Fail-Closed 拒绝放行",
                })
            elif pe > int(current_energy):
                reasons.append({
                    "code": "INSUFFICIENT_NATURAL_ENERGY",
                    "message": f"max_leifs=0 下弹窗预计消耗体力 {pe} 超过当前持有行动力 {current_energy}",
                    "planned_energy": pe,
                    "current_energy": int(current_energy),
                })

    return {
        "ok": len(reasons) == 0,
        "reasons": reasons,
        "primary_code": reasons[0]["code"] if reasons else "OK",
    }


def parse_delegated_status_screen(texts: str, boxes: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """只读解析当前界面托管战斗运行状态（供跨游切换前安全检查复用）。"""
    raw = str(texts or "")
    clean = re.sub(r"\s+", "", raw)
    is_completed = any(kw in clean for kw in DELEGATE_COMPLETED_KEYWORDS)
    is_running = (not is_completed) and (
        any(kw in clean for kw in DELEGATE_RUNNING_KEYWORDS)
        or ("托管" in clean and bool(re.search(r"\d+\s*/\s*\d+", clean)))
    )

    completed_runs: int | None = None
    total_runs: int | None = None
    remaining_runs: int | None = None

    m_prog = re.search(r"(\d+)\s*/\s*(\d+)", clean)
    if m_prog and ("托管" in clean or is_running or is_completed):
        completed_runs = int(m_prog.group(1))
        total_runs = int(m_prog.group(2))
        remaining_runs = max(0, total_runs - completed_runs)

    m_rem = re.search(r"剩余(?:场次|次数)?[:：]?(\d+)\s*(?:次|场)?", clean)
    if m_rem:
        remaining_runs = int(m_rem.group(1))

    remaining_time = ""
    m_time = re.search(
        r"(?:剩余(?:时间)?[:：]?)?(\d{1,2}:\d{2}:\d{2}|\d+小时\d+分(?:钟)?|\d+分\d+秒|\d+分钟)",
        clean,
    )
    if m_time and (is_running or "剩余" in clean):
        remaining_time = m_time.group(1)

    if is_completed:
        state = "COMPLETED"
    elif is_running:
        state = "RUNNING"
    elif clean:
        state = "IDLE"
    else:
        state = "UNKNOWN"

    is_unknown = state == "UNKNOWN"
    return {
        "ok": not is_unknown,
        "status": "error" if is_unknown else "ok",
        "read_only": True,
        "state": state,
        "active": True if is_unknown else (state == "RUNNING"),
        "completed": state == "COMPLETED",
        "has_uncollected_reward": state == "COMPLETED",
        "completed_runs": completed_runs,
        "total_runs": total_runs,
        "remaining_runs": remaining_runs,
        "remaining_time": remaining_time,
        "box_count": len(boxes or ()),
        "raw_text": raw,
    }


def parse_delegated_result_screen(texts: str, boxes: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """解析托管战斗结算页战果（总场次、胜负、消耗与奖励摘要）。"""
    raw = str(texts or "")
    clean = re.sub(r"\s+", "", raw)

    wins: int | None = None
    losses: int | None = None
    total_runs: int | None = None

    m_wl = re.search(r"(\d+)\s*胜\s*(\d+)\s*(?:负|败)", clean)
    if m_wl:
        wins = int(m_wl.group(1))
        losses = int(m_wl.group(2))
        total_runs = wins + losses
    else:
        m_w = re.search(r"胜利[:：]?(\d+)", clean)
        m_l = re.search(r"失败[:：]?(\d+)", clean)
        if m_w:
            wins = int(m_w.group(1))
        if m_l:
            losses = int(m_l.group(1))
        if wins is not None or losses is not None:
            total_runs = (wins or 0) + (losses or 0)

    if total_runs is None:
        m_tot = re.search(r"(?:总|完成)?(?:场次|次数)[:：]?(\d+)", clean)
        if m_tot:
            total_runs = int(m_tot.group(1))

    stamina_spent: int | None = None
    m_st = re.search(r"(?:消耗)?(?:行动力|体力)[:：]?(\d+)", clean)
    if m_st:
        stamina_spent = int(m_st.group(1))

    leifs_spent = 0
    m_lf = re.search(r"(?:消耗)?(?:生命之叶|叶子)[:：]?(\d+)", clean)
    if m_lf:
        leifs_spent = int(m_lf.group(1))

    rewards: list[str] = []
    skip_tokens = ("托管", "确认", "领取", "关闭", "胜利", "失败", "行动力", "生命之叶", "结果")
    for b in boxes or ():
        txt = str(b.get("text") or "").strip()
        if not txt or len(txt) < 2:
            continue
        if any(sk in txt for sk in skip_tokens):
            continue
        if txt not in rewards:
            rewards.append(txt)

    return {
        "total_runs": total_runs,
        "wins": wins,
        "losses": losses,
        "stamina_spent": stamina_spent,
        "leifs_spent": leifs_spent,
        "skystone_spent": 0,
        "rewards": rewards,
        "raw_text": raw,
    }


def build_delegate_plan(
    *,
    content_type: str = "advent",
    energy_budget: int = DEFAULT_ENERGY_BUDGET,
    current_energy: int | None = None,
    max_leifs: int = 0,
    confirm_max_leifs: int | None = None,
    allow_skystone: bool = False,
    auto_pet: bool = False,
    energy_per_unit: int = DEFAULT_ENERGY_PER_UNIT,
    coord_overrides: dict[str, Any] | None = None,
    raw_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构建离线托管执行计划并完成全部前置策略/预算/坐标校验。"""
    norm_mode = normalize_delegate_mode(content_type)
    safety = assert_delegate_safety_policy(
        max_leifs=max_leifs,
        confirm_max_leifs=confirm_max_leifs,
        allow_skystone=allow_skystone,
        raw_config=raw_config,
    )
    coords = resolve_delegate_coords(coord_overrides)
    slider = compute_slider_plan(
        energy_budget,
        current_energy=current_energy,
        max_leifs=safety["max_leifs"],
        energy_per_unit=energy_per_unit,
        coords=coords,
    )

    steps = [
        {
            "stage": "preflight_pet_and_first_clear_check",
            "desc": "检查宠物同行状态与 1 次通关记录（缺首通立即中止）",
            "auto_pet": bool(auto_pet),
            "coords": {
                "pet_config_btn": list(coords["pet_config_btn"]),
                "pet_accompany_btn": list(coords["pet_accompany_btn"]),
            },
        },
        {
            "stage": "open_delegate_popup",
            "desc": f"打开[{DELEGATE_MODE_ZH[norm_mode]}]托管战斗设置弹窗并 OCR 核验",
            "coords": {"open_delegate_btn": list(coords["open_delegate_btn"])},
        },
        {
            "stage": "enforce_prefer_stamina_checkbox",
            "desc": "强制勾选「优先使用持有的行动力」并像素/OCR 回读确认",
            "coords": {
                "prefer_stamina_checkbox": list(coords["prefer_stamina_checkbox"]),
                "prefer_stamina_box_roi": list(coords["prefer_stamina_box_roi"]),
            },
        },
        {
            "stage": "calibrate_slider",
            "desc": f"校准托管滑块至 {slider['slider_label']}（目标体力 {slider['target_energy']}）",
            "slider": slider,
        },
        {
            "stage": "ocr_verify_and_confirm_start",
            "desc": "点击开始与二次确认前均执行弹窗全量 OCR 核验与禁词拦截，确认后轮询运行态",
            "coords": {
                "start_btn": list(coords["start_btn"]),
                "confirm_btn": list(coords["confirm_btn"]),
                "cancel_btn": list(coords["cancel_btn"]),
            },
        },
    ]

    return {
        "schema_version": DELEGATE_SCHEMA_VERSION,
        "content_type": norm_mode,
        "content_type_zh": DELEGATE_MODE_ZH[norm_mode],
        "safety": safety,
        "slider": slider,
        "auto_pet": bool(auto_pet),
        "coords": {k: list(v) for k, v in coords.items()},
        "steps": steps,
    }


# ============================================================================
# 托管战斗执行器（DelegateRunner）与外部复用辅助函数
# ============================================================================

class DelegateRunner:
    """《第七史诗》通用原生托管战斗确定性状态机执行器。"""

    def __init__(
        self,
        driver: DelegateDriverProtocol | None,
        *,
        dry_run: bool = True,
        coord_overrides: dict[str, Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        progress_cb: Callable[[str], None] | None = None,
    ) -> None:
        self.driver = driver
        self.dry_run = bool(dry_run)
        self._coord_overrides = dict(coord_overrides) if coord_overrides else None
        self.coords = resolve_delegate_coords(self._coord_overrides)
        self._sleep_fn = sleep_fn
        self._progress_cb = progress_cb
        self.action_log: list[dict[str, Any]] = []

    def _emit(self, msg: str) -> None:
        if self._progress_cb is not None:
            self._progress_cb(msg)

    def _require_driver(self, op_name: str) -> DelegateDriverProtocol:
        if self.driver is None:
            raise DelegateSafetyError("DRIVER_MISSING", f"执行 {op_name} 需要有效 driver")
        return self.driver

    def _require_live(self, op_name: str) -> DelegateDriverProtocol:
        if self.dry_run:
            raise DelegateSafetyError(
                "DRY_RUN_VIOLATION",
                f"--dry-run 模式下禁止执行实机动作: {op_name}",
            )
        return self._require_driver(op_name)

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
        duration_ms: int = 320,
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

    def _safe_back(self, wait_s: float = 0.8, label: str = "keyevent_back") -> None:
        drv = self._require_live(f"keyevent_back({label})")
        drv.keyevent_back(wait_s=wait_s, label=label)
        self.action_log.append({
            "action": "keyevent_back",
            "label": label,
            "wait_s": float(wait_s),
        })

    def _scan_screen(self, *, readonly: bool = False) -> tuple[Any, list[dict[str, Any]], str]:
        drv = self._require_driver("scan_screen") if readonly else self._require_live("scan_screen")
        img = drv.snap()
        boxes = drv.ocr_boxes(img)
        texts = " | ".join(str(b.get("text") or "") for b in boxes)
        return img, boxes, texts

    def _safe_cancel_popup(self, boxes: Sequence[dict[str, Any]], context: str) -> None:
        cancel_box = _find_box(boxes, ("取消", "点击关闭", "关闭"))
        if cancel_box is not None:
            self._safe_tap((int(cancel_box["cx"]), int(cancel_box["cy"])), wait_s=0.8, label=f"cancel_{context}")
        else:
            self._safe_tap(tuple(self.coords["cancel_btn"]), wait_s=0.8, label=f"cancel_fallback_{context}")

    def _attach_pet(self) -> dict[str, Any]:
        self._safe_tap(tuple(self.coords["pet_config_btn"]), wait_s=1.2, label="open_pet_config")
        _, boxes, _ = self._scan_screen()
        acc_box = _find_box(boxes, "同行")
        acc_xy = (
            (int(acc_box["cx"]), int(acc_box["cy"]))
            if acc_box is not None
            else tuple(self.coords["pet_accompany_btn"])
        )
        self._safe_tap(acc_xy, wait_s=1.0, label="confirm_pet_accompany")
        return {
            "ok": True,
            "pet_config_xy": list(self.coords["pet_config_btn"]),
            "accompany_xy": list(acc_xy),
        }

    def _ensure_prefer_stamina_checked(self, img: Any, texts: str) -> bool:
        roi = tuple(self.coords["prefer_stamina_box_roi"])
        if is_prefer_stamina_checked(img, roi=roi, ocr_texts=texts):
            return True
        for attempt in range(2):
            self._safe_tap(
                tuple(self.coords["prefer_stamina_checkbox"]),
                wait_s=0.5,
                label=f"check_prefer_stamina_{attempt + 1}",
            )
            post_img, _, post_texts = self._scan_screen()
            if is_prefer_stamina_checked(post_img, roi=roi, ocr_texts=post_texts):
                return True
        return False

    def _calibrate_slider(self, slider_plan: dict[str, Any], initial_parsed: dict[str, Any]) -> dict[str, Any]:
        target_units = int(slider_plan["target_units"])
        current_units = initial_parsed.get("slider_current")
        if current_units == target_units:
            return {"ok": True, "slider_units": target_units, "adjusted": False}

        sx, sy = slider_plan["slider_target_xy"]
        self._safe_tap((int(sx), int(sy)), wait_s=0.45, label=f"slider_tap_{target_units}")
        _, boxes, texts = self._scan_screen()
        parsed = parse_delegate_popup(texts, boxes)
        cur = parsed.get("slider_current")

        # 精确 +/- 微调最多 5 步，确保严格落到目标档位
        for step in range(5):
            if cur is None or cur == target_units:
                break
            if cur < target_units:
                self._safe_tap(tuple(self.coords["slider_plus_btn"]), wait_s=0.25, label=f"slider_plus_{step + 1}")
            else:
                self._safe_tap(tuple(self.coords["slider_minus_btn"]), wait_s=0.25, label=f"slider_minus_{step + 1}")
            _, boxes, texts = self._scan_screen()
            parsed = parse_delegate_popup(texts, boxes)
            cur = parsed.get("slider_current")

        return {
            "ok": cur is not None and cur == target_units,
            "slider_units": cur,
            "target_units": target_units,
            "adjusted": True,
            "parsed": parsed,
        }

    def start_delegated_battle(
        self,
        *,
        content_type: str = "advent",
        energy_budget: int = DEFAULT_ENERGY_BUDGET,
        current_energy: int | None = None,
        max_leifs: int = 0,
        confirm_max_leifs: int | None = None,
        allow_skystone: bool = False,
        auto_pet: bool = False,
        energy_per_unit: int = DEFAULT_ENERGY_PER_UNIT,
        confirm_poll_attempts: int = 5,
        confirm_poll_interval_s: float = 0.8,
        raw_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行通用原生托管战斗编排（默认 dry_run=True 严格 0 点击）。"""
        plan = build_delegate_plan(
            content_type=content_type,
            energy_budget=energy_budget,
            current_energy=current_energy,
            max_leifs=max_leifs,
            confirm_max_leifs=confirm_max_leifs,
            allow_skystone=allow_skystone,
            auto_pet=auto_pet,
            energy_per_unit=energy_per_unit,
            coord_overrides=self._coord_overrides,
            raw_config=raw_config,
        )
        if self.dry_run:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "dry_run",
                "ok": True,
                "status": "DRY_RUN_PLAN_READY",
                "actions_executed": 0,
                **plan,
            }

        drv = self._require_live("start_delegated_battle")
        env_info = drv.verify_env()

        # 读取战前页顶栏当前持有行动力（若调用方未显式覆写）；无法确认时严格 Fail-Closed
        prep_img, prep_boxes, prep_texts = self._scan_screen()
        eff_current_energy = current_energy
        if eff_current_energy is None:
            top_energy_txt = drv.ocr_line(tuple(self.coords["top_energy_roi"]), img=prep_img)
            eff_current_energy = parse_current_energy(top_energy_txt)
        if eff_current_energy is None:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "CURRENT_ENERGY_UNREADABLE_ABORT",
                "reason_code": "CURRENT_ENERGY_UNKNOWN",
                "message": "无法确认当前持有行动力（顶栏 OCR 为空），严格 Fail-Closed 中止托管",
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 基于实读当前行动力再次校验自然体力预算红线
        slider_plan = compute_slider_plan(
            energy_budget,
            current_energy=eff_current_energy,
            max_leifs=plan["safety"]["max_leifs"],
            energy_per_unit=energy_per_unit,
            coords=self.coords,
        )

        # 前置检查（战前页若直接暴露无宠物提示）
        pre_blockers = detect_delegate_preflight_blockers(prep_texts, prep_boxes)
        pet_attached = False
        if pre_blockers["first_clear_missing"]:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "FIRST_CLEAR_REQUIRED_ABORT",
                "message": "为预估战斗时长，需要留下1次通关记录；请先手动或自动通关 1 局后再开启托管战斗",
                "matched_keywords": pre_blockers["first_clear_keywords"],
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }
        if pre_blockers["pet_missing"]:
            if not auto_pet:
                return {
                    "schema_version": DELEGATE_SCHEMA_VERSION,
                    "mode": "execute",
                    "content_type": plan["content_type"],
                    "ok": False,
                    "status": "PET_REQUIRED_ABORT",
                    "message": "当前战前页未配置同行宠物，请先配置宠物或传 --auto-pet 自动同行",
                    "matched_keywords": pre_blockers["pet_keywords"],
                    "actions_executed": len(self.action_log),
                    "action_log": list(self.action_log),
                }
            self._attach_pet()
            pet_attached = True

        # 点击托管战斗入口 (224, 679) 并校验弹窗
        self._safe_tap(tuple(self.coords["open_delegate_btn"]), wait_s=1.0, label="open_delegate_popup")
        popup_img, popup_boxes, popup_texts = self._scan_screen()
        blockers = detect_delegate_preflight_blockers(popup_texts, popup_boxes)

        if blockers["first_clear_missing"]:
            self._safe_cancel_popup(popup_boxes, "first_clear_missing")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "FIRST_CLEAR_REQUIRED_ABORT",
                "message": "为预估战斗时长，需要留下1次通关记录；请先通关 1 局后再开启托管战斗",
                "matched_keywords": blockers["first_clear_keywords"],
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        if blockers["pet_missing"]:
            self._safe_cancel_popup(popup_boxes, "pet_missing")
            if not auto_pet:
                return {
                    "schema_version": DELEGATE_SCHEMA_VERSION,
                    "mode": "execute",
                    "content_type": plan["content_type"],
                    "ok": False,
                    "status": "PET_REQUIRED_ABORT",
                    "message": "需先配置宠物才可开始托管战斗（可传 --auto-pet 自动同行）",
                    "matched_keywords": blockers["pet_keywords"],
                    "actions_executed": len(self.action_log),
                    "action_log": list(self.action_log),
                }
            self._attach_pet()
            pet_attached = True
            self._safe_tap(tuple(self.coords["open_delegate_btn"]), wait_s=1.0, label="reopen_delegate_popup")
            popup_img, popup_boxes, popup_texts = self._scan_screen()
            re_blockers = detect_delegate_preflight_blockers(popup_texts, popup_boxes)
            if re_blockers["pet_missing"]:
                self._safe_cancel_popup(popup_boxes, "pet_still_missing")
                return {
                    "schema_version": DELEGATE_SCHEMA_VERSION,
                    "mode": "execute",
                    "content_type": plan["content_type"],
                    "ok": False,
                    "status": "PET_REQUIRED_ABORT",
                    "message": "自动配置宠物同行后仍提示缺少宠物，已安全中止",
                    "actions_executed": len(self.action_log),
                    "action_log": list(self.action_log),
                }
            if re_blockers["first_clear_missing"]:
                self._safe_cancel_popup(popup_boxes, "first_clear_after_pet")
                return {
                    "schema_version": DELEGATE_SCHEMA_VERSION,
                    "mode": "execute",
                    "content_type": plan["content_type"],
                    "ok": False,
                    "status": "FIRST_CLEAR_REQUIRED_ABORT",
                    "message": "为预估战斗时长，需要留下1次通关记录；请先通关 1 局后再开启托管战斗",
                    "actions_executed": len(self.action_log),
                    "action_log": list(self.action_log),
                }

        parsed_popup = parse_delegate_popup(popup_texts, popup_boxes)
        if not parsed_popup["in_delegate_popup"]:
            self._safe_back(wait_s=0.8, label="delegate_popup_not_detected_back")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "DELEGATE_POPUP_NOT_FOUND",
                "message": "点击托管入口后未识别到托管设置弹窗，已安全中止",
                "raw_text": popup_texts,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 强制勾选「优先使用持有的行动力 (571, 322)」并像素/OCR 回读确认
        checked_ok = self._ensure_prefer_stamina_checked(popup_img, popup_texts)
        if not checked_ok:
            _, cur_boxes, _ = self._scan_screen()
            self._safe_cancel_popup(cur_boxes, "prefer_stamina_unchecked")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "PREFER_STAMINA_UNCHECKED_ABORT",
                "message": "未能确认勾选「优先使用持有的行动力」，已立即取消并中止托管",
                "prefer_stamina_checked": False,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 校准滑块档位
        slider_res = self._calibrate_slider(slider_plan, parsed_popup)
        if not slider_res["ok"]:
            _, cur_boxes, _ = self._scan_screen()
            self._safe_cancel_popup(cur_boxes, "slider_mismatch")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "SLIDER_CALIBRATION_ABORT",
                "message": (
                    f"托管滑块校准未达目标档位（实读 {slider_res['slider_units']} != 目标 {slider_plan['target_units']}），已取消中止"
                ),
                "slider": slider_res,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 点击开始 (640, 628) 前全量弹窗 OCR 安全核验
        _, pre_start_boxes, pre_start_texts = self._scan_screen()
        pre_start_parsed = parse_delegate_popup(pre_start_texts, pre_start_boxes)
        pre_start_check = verify_delegate_popup_safety(
            pre_start_parsed,
            max_energy=slider_plan["target_energy"],
            max_leifs=plan["safety"]["max_leifs"],
            expected_leifs=slider_plan["expected_leifs"],
            current_energy=eff_current_energy,
        )
        if not pre_start_check["ok"]:
            self._safe_cancel_popup(pre_start_boxes, "pre_start_safety_abort")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "PRE_START_OCR_ABORT",
                "reason_code": pre_start_check["primary_code"],
                "reasons": pre_start_check["reasons"],
                "popup_ocr": pre_start_parsed,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 点击开始 (640, 628)
        self._safe_tap(tuple(self.coords["start_btn"]), wait_s=0.9, label="delegate_start_btn")

        # 点击确认 (748, 460) 前强制二次弹窗全量 OCR 核验
        _, pre_confirm_boxes, pre_confirm_texts = self._scan_screen()
        pre_confirm_parsed = parse_delegate_popup(pre_confirm_texts, pre_confirm_boxes)
        pre_confirm_check = verify_delegate_popup_safety(
            pre_confirm_parsed,
            max_energy=slider_plan["target_energy"],
            max_leifs=plan["safety"]["max_leifs"],
            expected_leifs=slider_plan["expected_leifs"],
            current_energy=eff_current_energy,
        )
        if not pre_confirm_check["ok"]:
            self._safe_cancel_popup(pre_confirm_boxes, "pre_confirm_safety_abort")
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "content_type": plan["content_type"],
                "ok": False,
                "status": "PRE_CONFIRM_OCR_ABORT",
                "reason_code": pre_confirm_check["primary_code"],
                "reasons": pre_confirm_check["reasons"],
                "popup_ocr": pre_confirm_parsed,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 点击确认 (748, 460)
        self._safe_tap(tuple(self.coords["confirm_btn"]), wait_s=0.8, label="delegate_confirm_btn")

        # 确认后轮询校验「托管战斗已开始」toast 或主页托管运行态标识
        started_confirmed = False
        confirm_evidence = ""
        for poll_idx in range(max(1, int(confirm_poll_attempts))):
            _, post_boxes, post_texts = self._scan_screen()
            clean_post = re.sub(r"\s+", "", post_texts)
            status_probe = parse_delegated_status_screen(post_texts, post_boxes)
            if any(kw in clean_post for kw in DELEGATE_STARTED_KEYWORDS) or (
                status_probe.get("ok") and status_probe["active"]
            ):
                started_confirmed = True
                confirm_evidence = post_texts
                break
            if poll_idx + 1 < int(confirm_poll_attempts) and confirm_poll_interval_s > 0:
                self._sleep_fn(confirm_poll_interval_s)

        eff_energy_used = (
            pre_confirm_parsed["planned_energy"]
            if pre_confirm_parsed["planned_energy"] is not None
            else (
                pre_start_parsed["planned_energy"]
                if pre_start_parsed["planned_energy"] is not None
                else slider_plan["expected_natural_energy"]
            )
        )
        eff_leifs_used = max(pre_start_parsed["planned_leifs"], pre_confirm_parsed["planned_leifs"])
        eff_runs = pre_confirm_parsed["estimated_runs"] or pre_start_parsed["estimated_runs"]
        eff_duration = pre_confirm_parsed["estimated_duration"] or pre_start_parsed["estimated_duration"]
        eff_finish = pre_confirm_parsed["estimated_finish_time"] or pre_start_parsed["estimated_finish_time"]

        return {
            "schema_version": DELEGATE_SCHEMA_VERSION,
            "mode": "execute",
            "content_type": plan["content_type"],
            "content_type_zh": plan["content_type_zh"],
            "ok": started_confirmed,
            "status": "DELEGATED_STARTED" if started_confirmed else "DELEGATED_START_UNCONFIRMED",
            "env": env_info,
            "pet_attached": pet_attached,
            "prefer_stamina_checked": True,
            "slider_units": slider_res["slider_units"],
            "slider_max": slider_plan["slider_max"],
            "estimated_runs": eff_runs,
            "estimated_duration": eff_duration,
            "estimated_finish_time": eff_finish,
            "natural_energy_used": eff_energy_used,
            "leifs_used": eff_leifs_used,
            "skystone_used": 0,
            "confirm_evidence": confirm_evidence,
            "safety": plan["safety"],
            "actions_executed": len(self.action_log),
            "action_log": list(self.action_log),
        }

    def check_delegated_status(self) -> dict[str, Any]:
        """只读检测当前是否存在运行中托管战斗及剩余场次/时间（严格 0 点击，供跨游切换安全检查复用）。"""
        _, boxes, texts = self._scan_screen(readonly=True)
        parsed = parse_delegated_status_screen(texts, boxes)
        return {
            "schema_version": DELEGATE_SCHEMA_VERSION,
            "actions_executed": 0,
            **parsed,
        }

    def collect_delegated_result(self) -> dict[str, Any]:
        """托管战斗完成后安全结算收菜并返回结构化战果（默认 dry_run=True 严格 0 点击）。"""
        if self.dry_run:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "dry_run",
                "ok": True,
                "status": "DRY_RUN_COLLECT_PLAN_READY",
                "actions_executed": 0,
                "coords": {
                    "status_entry_btn": list(self.coords["status_entry_btn"]),
                    "collect_confirm_btn": list(self.coords["collect_confirm_btn"]),
                },
            }

        drv = self._require_live("collect_delegated_result")
        env_info = drv.verify_env()
        _, boxes, texts = self._scan_screen()
        status = parse_delegated_status_screen(texts, boxes)

        if status.get("state") == "UNKNOWN" or not status.get("ok"):
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "ok": False,
                "status": "DELEGATED_STATUS_UNKNOWN",
                "message": "当前画面托管状态无法识别（UNKNOWN），严格 Fail-Closed 拒绝结算",
                "delegated_status": status,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }
        if status["active"]:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "ok": False,
                "status": "DELEGATED_STILL_RUNNING",
                "message": "托管战斗仍在运行中，严禁提前中断结算",
                "delegated_status": status,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        # 若尚未在结算详情弹窗中，点击完成入口打开结果页
        result_box = _find_box(boxes, ("查看托管结果", "托管战斗已完成", "托管战斗结束", "托管完成", "查看结果"))
        if result_box is not None and _find_box(boxes, ("胜利", "获得", "消耗")) is None:
            self._safe_tap((int(result_box["cx"]), int(result_box["cy"])), wait_s=1.2, label="open_delegate_result")
            _, boxes, texts = self._scan_screen()
        elif not status["completed"] and _find_box(boxes, ("托管结果", "托管战斗结果")) is None:
            return {
                "schema_version": DELEGATE_SCHEMA_VERSION,
                "mode": "execute",
                "ok": False,
                "status": "NO_COMPLETED_DELEGATED_BATTLE",
                "message": "当前画面未检测到已完成待结算的托管战斗",
                "delegated_status": status,
                "actions_executed": len(self.action_log),
                "action_log": list(self.action_log),
            }

        parsed_result = parse_delegated_result_screen(texts, boxes)
        confirm_box = _find_box(boxes, ("领取", "确认", "点击关闭", "关闭"))
        confirm_xy = (
            (int(confirm_box["cx"]), int(confirm_box["cy"]))
            if confirm_box is not None
            else tuple(self.coords["collect_confirm_btn"])
        )
        self._safe_tap(confirm_xy, wait_s=1.0, label="collect_delegate_confirm")

        return {
            "schema_version": DELEGATE_SCHEMA_VERSION,
            "mode": "execute",
            "ok": True,
            "status": "DELEGATED_COLLECTED",
            "env": env_info,
            "result": parsed_result,
            "actions_executed": len(self.action_log),
            "action_log": list(self.action_log),
        }


def check_delegated_status(
    driver: DelegateDriverProtocol | None = None,
    *,
    adb: str = "",
    serial: str = "",
    nemu_folder: str = "",
    nemu_instance_id: int | None = None,
    coord_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """模块级只读辅助入口：检测当前托管战斗运行态及剩余场次/时间（供模块 5 跨游切换前安全检查复用）。"""
    owns_driver = driver is None
    eff_driver: DelegateDriverProtocol = driver or LiveDelegateDriver(
        adb=adb,
        serial=serial,
        nemu_folder=nemu_folder,
        nemu_instance_id=nemu_instance_id,
    )
    try:
        runner = DelegateRunner(eff_driver, dry_run=True, coord_overrides=coord_overrides)
        return runner.check_delegated_status()
    finally:
        if owns_driver:
            eff_driver.close()


def collect_delegated_result(
    driver: DelegateDriverProtocol | None = None,
    *,
    dry_run: bool = True,
    adb: str = "",
    serial: str = "",
    nemu_folder: str = "",
    nemu_instance_id: int | None = None,
    coord_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """模块级收菜结算辅助入口：托管完成后安全结算并返回结构化战果。"""
    owns_driver = (driver is None) and (not dry_run)
    eff_driver: DelegateDriverProtocol | None = driver
    if owns_driver:
        eff_driver = LiveDelegateDriver(
            adb=adb,
            serial=serial,
            nemu_folder=nemu_folder,
            nemu_instance_id=nemu_instance_id,
        )
    try:
        runner = DelegateRunner(eff_driver, dry_run=dry_run, coord_overrides=coord_overrides)
        return runner.collect_delegated_result()
    finally:
        if owns_driver and eff_driver is not None:
            eff_driver.close()


# ============================================================================
# CLI 契约：register_subparser(subparsers) / run_cli(args) / main()
# ============================================================================

def _load_config_file(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("托管配置 JSON 顶层必须为对象")
    return data


def _write_audit(path: str, payload: dict[str, Any]) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `delegate` 子命令。"""
    p = subparsers.add_parser(
        "delegate",
        help="通用原生托管战斗自动化（降临/讨伐/精灵祭坛/支线/裂隙，默认 --dry-run 且 0 叶子 0 天空石硬锁）",
    )
    p.add_argument(
        "--mode",
        choices=list(DELEGATE_VALID_MODES),
        default=None,
        help="目标副本类型（advent/hunt/altar/sidestory/rift，默认 advent）",
    )
    p.add_argument(
        "--action",
        choices=["start", "status", "collect"],
        default="start",
        help="执行动作：start（开启托管）/ status（只读状态查询）/ collect（完成收菜）",
    )
    p.add_argument(
        "--energy-budget",
        type=int,
        default=None,
        help="自然体力预算（默认 400，按单格 80 换算为滑块 5/100）",
    )
    p.add_argument(
        "--energy-per-unit",
        type=int,
        default=None,
        help="托管滑块单格消耗体力（默认 80）",
    )
    p.add_argument(
        "--current-energy",
        type=int,
        default=None,
        help="可选当前持有行动力（用于 dry-run 校验或跳过顶栏 OCR 读数）",
    )
    p.add_argument(
        "--max-leifs",
        type=int,
        default=None,
        help="允许消耗生命之叶上限（默认硬锁 0；>0 必须同时传一致的 --confirm-max-leifs）",
    )
    p.add_argument(
        "--confirm-max-leifs",
        type=int,
        default=None,
        help="生命之叶消费二次校验值（仅 --max-leifs > 0 时需要且须严格相等）",
    )
    p.add_argument(
        "--auto-pet",
        action="store_true",
        help="缺宠物时自动按 (88,639)->(482,616) 配置同行（默认直接报错中止）",
    )
    p.add_argument("--config", default="", help="可选 JSON 配置文件（支持 coord_overrides 坐标覆写）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", action="store_true")
    return p


def _pick_cli_or_cfg(cli_val: Any, cfg: dict[str, Any], key: str, default: Any) -> Any:
    """参数优先级合并：显式 CLI > raw_cfg > 常量默认值。"""
    if cli_val is not None:
        return cli_val
    if key in cfg and cfg[key] is not None:
        return cfg[key]
    return default


def run_cli(args: Any, *, driver: DelegateDriverProtocol | None = None) -> int:
    """`delegate` 子命令统一执行入口（兼容 e7_cli.py 与独立脚本运行）。"""
    action = str(getattr(args, "action", "start") or "start").strip().lower()
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    if not audit_log and out_dir:
        ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
        audit_log = os.path.join(out_dir, f"delegate_audit_{ts_tag}.json")

    owns_driver = False
    eff_driver = driver
    try:
        cfg_path = str(getattr(args, "config", "") or "").strip()
        raw_cfg: dict[str, Any] = _load_config_file(cfg_path) if cfg_path else {}

        mode_cli = getattr(args, "mode", None)
        if isinstance(mode_cli, str) and not mode_cli.strip():
            mode_cli = None
        content_type = str(_pick_cli_or_cfg(mode_cli, raw_cfg, "mode", "advent")).strip() or "advent"
        energy_budget = int(
            _pick_cli_or_cfg(getattr(args, "energy_budget", None), raw_cfg, "energy_budget", DEFAULT_ENERGY_BUDGET)
        )
        energy_per_unit = int(
            _pick_cli_or_cfg(
                getattr(args, "energy_per_unit", None), raw_cfg, "energy_per_unit", DEFAULT_ENERGY_PER_UNIT
            )
        )
        raw_current_energy = _pick_cli_or_cfg(getattr(args, "current_energy", None), raw_cfg, "current_energy", None)
        current_energy = int(raw_current_energy) if raw_current_energy is not None else None
        max_leifs = int(_pick_cli_or_cfg(getattr(args, "max_leifs", None), raw_cfg, "max_leifs", 0))
        raw_confirm_leifs = _pick_cli_or_cfg(
            getattr(args, "confirm_max_leifs", None), raw_cfg, "confirm_max_leifs", None
        )
        confirm_max_leifs = int(raw_confirm_leifs) if raw_confirm_leifs is not None else None
        allow_skystone = bool(_pick_cli_or_cfg(getattr(args, "allow_skystone", None), raw_cfg, "allow_skystone", False))
        auto_pet = bool(getattr(args, "auto_pet", False)) or bool(raw_cfg.get("auto_pet", False))
        coord_overrides = raw_cfg.get("coord_overrides")

        need_live_driver = (action == "status") or is_execute
        if eff_driver is None and need_live_driver:
            inst_raw = getattr(args, "nemu_instance_id", "")
            eff_driver = LiveDelegateDriver(
                adb=str(getattr(args, "adb", "") or "").strip(),
                serial=str(getattr(args, "serial", "") or "").strip(),
                nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                nemu_instance_id=int(inst_raw) if str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
            owns_driver = True

        runner = DelegateRunner(
            eff_driver,
            dry_run=not is_execute,
            coord_overrides=coord_overrides,
            progress_cb=lambda msg: print(msg, flush=True),
        )
        if action == "status":
            res = runner.check_delegated_status()
        elif action == "collect":
            res = runner.collect_delegated_result()
        else:
            res = runner.start_delegated_battle(
                content_type=content_type,
                energy_budget=energy_budget,
                current_energy=current_energy,
                max_leifs=max_leifs,
                confirm_max_leifs=confirm_max_leifs,
                allow_skystone=allow_skystone,
                auto_pet=auto_pet,
                energy_per_unit=energy_per_unit,
                raw_config=raw_cfg,
            )

        _write_audit(audit_log, res)
        if getattr(args, "json_out", False):
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            status_val = res.get("status") or res.get("state") or "UNKNOWN"
            print(
                f"[delegate] action={action} mode={res.get('mode', 'readonly')} "
                f"ok={res.get('ok')} status={status_val} actions={res.get('actions_executed', 0)}"
            )
        return 0 if res.get("ok") else 1
    except (DelegateSafetyError, ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        err = {
            "schema_version": DELEGATE_SCHEMA_VERSION,
            "action": action,
            "mode": "execute" if is_execute else "dry_run",
            "ok": False,
            "code": getattr(exc, "code", "INVALID_CONFIG"),
            "error": str(exc),
        }
        _write_audit(audit_log, err)
        if getattr(args, "json_out", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            print(f"[delegate] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if owns_driver and eff_driver is not None:
            eff_driver.close()


run_delegate_cli = run_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》通用原生托管战斗自动化 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or (raw_argv[0] != "delegate" and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["delegate", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
