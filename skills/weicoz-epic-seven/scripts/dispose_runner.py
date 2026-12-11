#!/usr/bin/env python3
"""《第七史诗》1280x720 背包整理模式按 ID 精准出售 / 萃取状态机（默认 --dry-run，严格 Fail-Closed）。

核心能力与不可绕过硬门禁：
1. 输入解析与硬红线拦截（validate_dispose_targets）：
   - 仅支持 --action sell | extract，必须提供 --ids / --ids-file 与 --export 完整五元组元数据；
   - 已穿戴、保管箱、任何已锁定装备一律 Fail-Closed 拦截（已锁装备须先用 lock --unlock 解锁）；
   - extract 严禁 enhance > 0 或 effective_level >= 88（--allow-max15 不可放宽）；
   - sell 默认严禁 +15（仅显式 --allow-max15 时放行未锁 +15）。
2. 零降质极速管线：
   - 复用 (gear, set) 分组 + 增量筛选复用 + 仅翻页后同组回顶；
   - 复用 0.05ms 单帧 4x4 详细视图预筛（跳过空格与红/紫左边框不符格，全格为空安全回退全页）；
   - 复用两段式详情卡核验（14ms 头栏+官分 ±4 容差快拒 -> 收紧区/全卡 scale=2 100% 五元组核验 + 实屏锁态二次复核）；
   - 复用 NemuIpcInput + 双阶段变化+稳定帧等待（翻页、筛选弹窗、卡片切换、二次确认弹窗均防半帧抢跑）。
3. 严查选中与二次确认弹窗 OCR 核验：
   - 每次点选/反选均核验选中计数（兼容 0 选中态隐藏按钮 + 「未选择道具。」），防 UI 防抖吞反选；
   - 点击出售(424,104) / 萃取(576,103) 后强制对二次确认弹窗做 OCR 核验（含动作关键字、无跨动作串词、
     无禁词、件数吻合），任一失配立刻点取消并 Fail-Closed 熔断；--stop-at-confirm 停在弹窗供金丝雀核验。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Callable, Iterable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import batch_selector as bs
import e7_fast_driver as fd
import gear_eval as ge
import lock_runner as lr

DISPOSE_SCHEMA_VERSION: str = "1.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
DEFAULT_QUICK_SCORE_TOLERANCE: float = 4.0

# Origin 8.8 1280x720 国际服简中背包整理模式实测坐标
# 路径：背包 -> 装备 -> 管理(1189,107) -> 整理(1172,170)
DISPOSE_COORDS: dict[str, Any] = {
    "manage_btn": (1189, 107),
    "arrange_entry": (1172, 170),
    "quick_select_btn": (209, 104),
    "sell_btn": (424, 104),
    "extract_btn": (576, 103),
    "reset_selection_btn": (808, 108),
    "filter_btn": (911, 108),
    "cancel_btn": (1188, 108),
    "filter_popup_guard_roi": (250, 140, 680, 260),
    "view_detail": bf.FILTER_COORDS["view"]["detail"],
    "set_btn": bf.FILTER_COORDS["set_btn"],
    "main_stat_btn": bf.FILTER_COORDS["main_stat_btn"],
    "substat_btn": bf.FILTER_COORDS["substat_btn"],
    "slot_tabs": dict(lr.LOCK_COORDS["slot_tabs"]),
    "grid_swipe_down": (445, 580, 445, 220, 350),
    "grid_roi": (120, 140, 820, 680),
    "card_roi": (840, 120, 1270, 680),
    "card_tight_roi": fd.RIGHT_CARD_TIGHT_ROI,
    "empty_selection_roi": (830, 120, 1275, 715),
    "lock_icon_roi": lr.LOCK_COORDS["lock_icon_roi"],
    "selected_count_roi": (350, 80, 660, 130),
    "confirm_modal_roi": (320, 150, 960, 580),
    "modal_confirm_btn": (755, 515),
    "modal_cancel_btn": (525, 515),
}

DISPOSE_ACTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "sell": ("出售", "贩卖"),
    "extract": ("萃取",),
}

DISPOSE_MODAL_FORBIDDEN_WORDS: tuple[str, ...] = (
    "天空石",
    "书签",
    "神秘",
    "强化石",
    "神器",
    "锁定",
    "已锁定",
    "购买",
    "重置",
    "分解英雄",
    "传送",
    "召唤",
    "消耗金币",
    "解除装备",
)

_SELECTED_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:出售|萃取|已选|选择|选中)\s*[（(]\s*(\d+)\s*[）)]"),
    re.compile(r"[（(]\s*(\d+)\s*[）)]"),
    re.compile(r"(?:已选|选择|选中|共)\s*(\d+)\s*(?:个|件)?"),
    re.compile(r"(\d+)\s*/\s*\d+"),
)

_MODAL_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:出售|萃取|已选|选择|选中|共)\s*[（(]?\s*(\d+)\s*[）)]?\s*(?:个|件)"),
    re.compile(r"(?<!\+)(\d+)\s*(?:个|件)(?:装备|道具)?"),
    re.compile(r"(?:出售|萃取)\s*[（(]\s*(\d+)\s*[）)]"),
)


class DisposeSafetyError(RuntimeError):
    """精准出售/萃取状态机 Fail-Closed 安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def parse_dispose_selected_count(bar_text: str) -> int | None:
    """解析整理模式顶栏（出售/萃取按钮或选中计数角标）的已选数量；无法确定返回 None。"""
    raw = str(bar_text or "").strip()
    if not raw:
        return None
    for pat in _SELECTED_COUNT_PATTERNS:
        m = pat.search(raw)
        if m:
            return int(m.group(1))
    comp = _compact(raw)
    if comp in ("出售", "萃取", "出售萃取"):
        return 0
    return None


def verify_dispose_confirm_modal(
    modal_text: str,
    *,
    action: str,
    expected_count: int,
    allow_max15: bool = False,
) -> tuple[bool, list[str], int | None]:
    """二次确认弹窗强制 OCR 核验：动作关键字 + 无跨动作串词 + 0 禁词 + 件数严格吻合。"""
    act = str(action or "").strip().lower()
    if act not in DISPOSE_ACTION_KEYWORDS:
        return False, [f"未知动作类型: {action!r}"], None
    raw = str(modal_text or "").strip()
    comp = _compact(raw)
    if not comp:
        return False, ["二次确认弹窗 OCR 为空，Fail-Closed 拒绝确认"], None

    reasons: list[str] = []
    req_kws = DISPOSE_ACTION_KEYWORDS[act]
    if not any(kw in comp for kw in req_kws):
        reasons.append(f"弹窗缺少动作关键字 {req_kws}")

    other_act = "extract" if act == "sell" else "sell"
    other_kws = DISPOSE_ACTION_KEYWORDS[other_act]
    cross_hits = [kw for kw in other_kws if kw in comp]
    if cross_hits:
        reasons.append(f"弹窗出现跨动作关键字 {cross_hits}（预期 {act}）")

    forbid_hits = [w for w in DISPOSE_MODAL_FORBIDDEN_WORDS if w in comp]
    if act == "sell" and not allow_max15:
        if ("最大强化" in comp) or bool(re.search(r"(?<!\d)\+\s*15(?!\d)", raw)):
            forbid_hits.append("+15/最大强化")
    if forbid_hits:
        reasons.append(f"弹窗命中安全禁词: {forbid_hits}")

    parsed_count: int | None = None
    for pat in _MODAL_COUNT_PATTERNS:
        m = pat.search(raw)
        if m:
            parsed_count = int(m.group(1))
            break
    if parsed_count is None:
        reasons.append(f"弹窗未能解析处置件数（预期 {expected_count} 件）")
    elif parsed_count != int(expected_count):
        reasons.append(f"弹窗件数不符: 预期 {expected_count} 件，实读 {parsed_count} 件")

    return len(reasons) == 0, reasons, parsed_count


def validate_dispose_targets(
    raw_items: list[dict[str, Any]],
    *,
    action: str,
    allow_max15: bool = False,
    equipped_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """对所有待出售/萃取装备执行不可绕过的 Fail-Closed 硬红线拦截并规范化输出。"""
    act = str(action or "").strip().lower()
    if act not in ("sell", "extract"):
        raise DisposeSafetyError("CONFIG_ERROR", f"不支持的 --action={action!r}（仅支持 sell / extract）")
    if not raw_items:
        raise DisposeSafetyError("NO_TARGETS", "未解析到任何目标装备，请提供 --ids 或 --ids-file。")

    eq_set = equipped_ids or set()
    normalized: list[dict[str, Any]] = []
    for it in raw_items:
        tid = str(it.get("id") or it.get("ingameId") or "").strip()
        if not tid:
            raise DisposeSafetyError("TARGET_INCOMPLETE", f"目标条目缺少 id: {it}")

        # 1. 已穿戴拦截
        if lr._is_item_equipped(it, eq_set):
            raise DisposeSafetyError(
                "EQUIPPED_ITEM_FORBIDDEN",
                f"装备 {tid} 当前已穿戴在英雄身上，严禁直接 {act}。",
                {"id": tid, "action": act},
            )

        # 2. 保管箱拦截（背包整理模式仅操作背包内装备）
        if ge.is_in_storage(it):
            raise DisposeSafetyError(
                "VAULT_ITEM_FORBIDDEN",
                f"装备 {tid} 位于保管箱（storage=True），背包整理模式严禁操作。",
                {"id": tid, "action": act},
            )

        # 3. 任何已锁定装备一律 Fail-Closed 拦截（不可被 --allow-max15 覆盖）
        if ge.is_locked(it):
            raise DisposeSafetyError(
                "LOCKED_ITEM_FORBIDDEN",
                f"装备 {tid} 当前处于已锁定状态，严禁 {act}（请先用 e7_cli.py lock --unlock --confirm-unlock --execute 解锁）。",
                {"id": tid, "action": act},
            )

        try:
            enh = int(it.get("enhance") or 0)
        except (TypeError, ValueError):
            enh = 0
        eff_lv = int(ge.effective_level(it))

        # 4. extract 硬红线：严禁 enhance > 0 或 level >= 88
        if act == "extract":
            if enh > 0:
                raise DisposeSafetyError(
                    "EXTRACT_ENHANCED_FORBIDDEN",
                    f"装备 {tid} 强化等级为 +{enh} (>0)，萃取硬红线严禁处置已强化装备。",
                    {"id": tid, "enhance": enh},
                )
            if eff_lv >= 88:
                raise DisposeSafetyError(
                    "EXTRACT_LV88_FORBIDDEN",
                    f"装备 {tid} 有效等级为 Lv{eff_lv} (>=88)，萃取硬红线严禁处置 Lv88+ 装备。",
                    {"id": tid, "level": eff_lv},
                )

        # 5. sell 硬红线：默认严禁 +15（仅显式 --allow-max15 时放行）
        if act == "sell" and enh >= 15 and not allow_max15:
            raise DisposeSafetyError(
                "SELL_MAX15_FORBIDDEN",
                f"装备 {tid} 为 +{enh} 满强装备，出售默认严禁处置 +15（确需出售请显式追加 --allow-max15）。",
                {"id": tid, "enhance": enh},
            )

        norm = lr._normalize_target_item(it, action=act)
        try:
            lr._validate_target_quintuple_fields(norm)
        except lr.LockSafetyError as exc:
            raise DisposeSafetyError(exc.code, exc.message, exc.details) from exc
        norm["effective_level"] = eff_lv
        normalized.append(norm)
    return normalized


def load_dispose_targets(
    *,
    action: str,
    ids: str | Iterable[Any] | None = None,
    ids_file: str = "",
    export_path: str = "",
    allow_max15: bool = False,
) -> dict[str, Any]:
    """从 --ids / --ids-file + --export 加载目标装备并执行全部 Fail-Closed 硬红线预审。"""
    act = str(action or "").strip().lower()
    if act not in ("sell", "extract"):
        raise DisposeSafetyError("CONFIG_ERROR", f"不支持的 --action={action!r}（仅支持 sell / extract）")

    exp_items: list[dict[str, Any]] = []
    exp_heroes: list[dict[str, Any]] = []
    exp_index: dict[str, dict[str, Any]] = {}
    if export_path and str(export_path).strip():
        try:
            exp_items, exp_heroes = lr._load_export_json(str(export_path).strip())
        except lr.LockSafetyError as exc:
            raise DisposeSafetyError(exc.code, exc.message, exc.details) from exc
        for it in exp_items:
            if not isinstance(it, dict):
                continue
            for k in ("id", "ingameId"):
                val = str(it.get(k) or "").strip()
                if val and val not in exp_index:
                    exp_index[val] = it

    id_list = bs.parse_explicit_ids(
        ids=ids if isinstance(ids, (str, list)) else (list(ids) if ids is not None else None),
        ids_file=ids_file,
    )
    if not id_list:
        raise DisposeSafetyError("NO_TARGETS", "未解析到任何目标装备 ID，请提供 --ids 或 --ids-file。")

    raw_selected: list[dict[str, Any]] = []
    missing_ids: list[str] = []
    for tid in id_list:
        found = exp_index.get(tid)
        if found is None:
            missing_ids.append(tid)
        else:
            raw_selected.append(found)
    if missing_ids:
        raise DisposeSafetyError(
            "IDS_NOT_FOUND_IN_EXPORT",
            f"以下目标 ID 未在 --export 中找到（缺少五元组元数据，禁止盲点）: {missing_ids}",
            {"missing_ids": missing_ids},
        )

    equipped_ids = lr._collect_equipped_ids(exp_heroes)
    targets = validate_dispose_targets(
        raw_selected,
        action=act,
        allow_max15=allow_max15,
        equipped_ids=equipped_ids,
    )
    return {
        "targets": targets,
        "inventory_items": exp_items,
    }


class DisposeDriver(Protocol):
    """整理模式精准出售/萃取底层驱动协议（兼容真机与离线 Mock）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> Any:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        ...

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        ...

    def read_card_text(self) -> str:
        ...

    def read_confirm_modal_text(self) -> str:
        ...


class AdbDisposeDriver:
    """1280x720 Origin 8.8 整理模式实机驱动（nemu_ipc 截屏 + NemuIpcInput + 双阶段帧差等待 + 分级 OCR）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        rotate_touch: str | bool = "auto",
        out_dir: str = "",
        capturer: fd.FastScreenCapture | None = None,
        touch_input: Any | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
    ) -> None:
        disc = fd.discover_adb_and_nemu(adb_path=adb, nemu_folder=nemu_folder, serial=serial)
        self.adb = str(disc["adb_path"] or "adb")
        self.serial = str(disc["serial"] or "")
        self.nemu_folder = str(disc["nemu_folder"] or "") or fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.rotate_touch = rotate_touch
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="dispose_fallback.png",
        )
        self._touch_input = touch_input
        self.ocr = ocr_engine or fd.get_shared_fast_ocr()
        self.last_frame: Any = None

    def _get_touch_input(self) -> Any:
        if self._touch_input is None:
            self._touch_input = fd.NemuIpcInput(
                adb=self.adb,
                serial=self.serial,
                nemu_folder=self.nemu_folder,
                instance_id=self.nemu_instance_id,
                rotate_touch=self.rotate_touch,
                auto_fallback=True,
            )
        return self._touch_input

    def verify_environment(self) -> None:
        if not self.serial:
            raise DisposeSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise DisposeSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise DisposeSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> Any:
        frame = self.capturer.snap()
        w, h = fd.frame_size(frame)
        if frame is not None and (w, h) != EXPECTED_RESOLUTION:
            raise DisposeSafetyError("ENVIRONMENT_ERROR", f"截屏实际分辨率为 {w}x{h}，非 1280x720，已中止")
        self.last_frame = frame
        return frame

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_touch_input().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self._get_touch_input().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def wait_for_ui_change(
        self,
        roi: tuple[int, int, int, int] | None,
        baseline: Any,
        *,
        timeout_s: float = 1.2,
        diff_threshold: float = 6.0,
        min_wait_s: float = 0.04,
    ) -> bool:
        if baseline is None:
            self.refresh_frame()
            return True
        changed, latest = fd.wait_for_frame_change(
            self.refresh_frame,
            roi,
            baseline,
            timeout_s=timeout_s,
            poll_s=0.025,
            diff_threshold=diff_threshold,
            min_wait_s=min_wait_s,
            settle_threshold=1.5,
            settle_poll_s=0.03,
            settle_frames=1,
        )
        if latest is None:
            self.refresh_frame()
        return changed

    def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return bs.prescan_detail_grid_from_frame(frame, include_score_ocr=True, ocr_engine=self.ocr)

    def read_card_quick_probe(self) -> dict[str, str]:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.read_card_quick_probe(frame)

    def read_card_tight_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.read_card_tight(frame, scale=2)

    def read_card_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.ocr_full(frame, DISPOSE_COORDS["card_roi"], scale=2)

    def read_filter_popup_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.ocr_full(frame, DISPOSE_COORDS["filter_popup_guard_roi"])

    def read_selected_count_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        roi = DISPOSE_COORDS["selected_count_roi"]
        line_txt = str(self.ocr.ocr_line(frame, roi) or "").strip()
        if line_txt and parse_dispose_selected_count(line_txt) is not None and any(ch.isdigit() for ch in line_txt):
            return line_txt
        return str(self.ocr.ocr_full(frame, roi, scale=2) or "").strip()

    def read_empty_selection_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        roi = DISPOSE_COORDS["empty_selection_roi"]
        txt = str(self.ocr.ocr_line(frame, roi) or "").strip()
        if bs.is_empty_selection_hint(txt):
            return txt
        return str(self.ocr.ocr_full(frame, roi, scale=1) or "").strip()

    def read_lock_icon_crop(self) -> Any:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return fd.crop_roi(frame, DISPOSE_COORDS["lock_icon_roi"])

    def read_confirm_modal_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return str(self.ocr.ocr_full(frame, DISPOSE_COORDS["confirm_modal_roi"], scale=2) or "").strip()

    def close(self) -> None:
        if self._touch_input is not None:
            self._touch_input.close()
            self._touch_input = None


class DisposeStateMachine:
    """Origin 8.8 背包整理模式按 ID 精准出售/萃取确定性状态机（默认 --dry-run，严格 Fail-Closed）。"""

    def __init__(
        self,
        targets: list[dict[str, Any]],
        *,
        action: str,
        driver: DisposeDriver | None = None,
        dry_run: bool = True,
        stop_at_confirm: bool = False,
        allow_max15: bool = False,
        already_in_arrange: bool = True,
        allow_partial: bool = False,
        confirm_xy: tuple[int, int] | None = None,
        inventory_items: Iterable[dict[str, Any]] | None = None,
        max_grid_pages: int = 3,
        quick_score_tolerance: float = DEFAULT_QUICK_SCORE_TOLERANCE,
        audit_log: str = "",
        out_dir: str = "",
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        act = str(action or "").strip().lower()
        if act not in ("sell", "extract"):
            raise DisposeSafetyError("CONFIG_ERROR", f"不支持的动作: {action!r}（仅支持 sell / extract）")
        self.action = act
        self.allow_max15 = bool(allow_max15)
        self.targets = list(targets)
        self.driver = driver
        self.dry_run = bool(dry_run)
        self.stop_at_confirm = bool(stop_at_confirm)
        self.already_in_arrange = bool(already_in_arrange)
        self.allow_partial = bool(allow_partial)
        self.confirm_xy = confirm_xy or DISPOSE_COORDS["modal_confirm_btn"]
        self.inventory_items = list(inventory_items or ())
        self.max_grid_pages = max(1, int(max_grid_pages))
        self.quick_score_tolerance = max(0.0, float(quick_score_tolerance))
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self._clock_fn = clock_fn
        self._t0 = self._clock_fn()

        self.selected_items: list[dict[str, Any]] = []
        self.missing_items: list[dict[str, Any]] = []
        self.rejected_cells: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.modal_ocr_text: str = ""
        self.modal_parsed_count: int | None = None
        self.confirmed: bool = False
        self.filter_reused_count: int = 0
        self.prescan_skipped_cells: int = 0
        self.quick_rejected_cells: int = 0
        self.full_ocr_calls: int = 0
        self._active_filter: dict[str, Any] | None = None
        self._last_right_main: str | None = None
        self._scrolled_down: bool = False
        self.last_audit_files: tuple[str, str] | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.15, label: str = "") -> None:
        if self.dry_run:
            raise DisposeSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式严禁点击模拟器: xy={xy}, label={label}",
                {"xy": list(xy), "label": label},
            )
        assert self.driver is not None
        self.driver.tap(xy, wait_s=wait_s, label=label)

    def _tap_and_wait_roi(
        self,
        xy: tuple[int, int],
        *,
        roi: tuple[int, int, int, int] | None,
        fallback_wait_s: float,
        label: str,
        timeout_s: float = 1.2,
    ) -> None:
        assert self.driver is not None
        wait_fn = getattr(self.driver, "wait_for_ui_change", None)
        baseline = getattr(self.driver, "last_frame", None)
        if callable(wait_fn) and baseline is not None:
            self._safe_tap(xy, wait_s=0.0, label=label)
            wait_fn(roi, baseline, timeout_s=timeout_s)
            return
        self._safe_tap(xy, wait_s=fallback_wait_s, label=label)
        self.driver.refresh_frame()

    def _ensure_filter_popup(self, want_open: bool, *, label: str, wait_s: float = 0.45) -> None:
        assert self.driver is not None
        read_popup = getattr(self.driver, "read_filter_popup_text", None)
        if callable(read_popup):
            self.driver.refresh_frame()
            cur_open = lr.is_filter_popup_open(str(read_popup() or ""))
            if cur_open == want_open:
                return
            self._tap_and_wait_roi(
                DISPOSE_COORDS["filter_btn"],
                roi=DISPOSE_COORDS["filter_popup_guard_roi"],
                fallback_wait_s=wait_s,
                label=label,
                timeout_s=1.2,
            )
            return
        self._safe_tap(DISPOSE_COORDS["filter_btn"], wait_s=wait_s, label=label)

    def _read_selected_count(self) -> int | None:
        assert self.driver is not None
        read_cnt = getattr(self.driver, "read_selected_count_text", None)
        if not callable(read_cnt):
            return None
        raw = str(read_cnt() or "").strip()
        parsed = parse_dispose_selected_count(raw)
        if parsed is not None:
            return parsed
        if not raw:
            read_empty = getattr(self.driver, "read_empty_selection_text", None)
            right_txt = str(read_empty() or "").strip() if callable(read_empty) else str(self.driver.read_card_text() or "").strip()
            if bs.is_empty_selection_hint(right_txt):
                return 0
        return None

    def _read_selected_count_strict(self, *, stage: str) -> int:
        assert self.driver is not None
        val = self._read_selected_count()
        if val is None:
            self.driver.refresh_frame()
            val = self._read_selected_count()
        if val is None:
            raise DisposeSafetyError(
                "SELECTION_COUNT_UNREADABLE",
                f"{stage} 无法解析整理模式已选计数，Fail-Closed 熔断。",
                {"stage": stage},
            )
        return val

    def _deselect_cell_verified(
        self,
        cell_idx: int,
        xy: tuple[int, int],
        *,
        count_before: int | None,
        count_increased: bool,
        label: str,
    ) -> None:
        assert self.driver is not None
        if not count_increased:
            self._safe_tap(xy, wait_s=0.18, label=label)
            return
        assert count_before is not None
        last_cnt = count_before + 1
        for attempt in range(2):
            tap_lbl = label if attempt == 0 else f"{label}_retry"
            self._tap_and_wait_roi(
                xy,
                roi=DISPOSE_COORDS["empty_selection_roi"],
                fallback_wait_s=0.22,
                label=tap_lbl,
                timeout_s=1.2,
            )
            last_cnt = self._read_selected_count_strict(stage=f"dispose_deselect:{cell_idx}:{attempt}")
            if last_cnt == count_before:
                return
        raise DisposeSafetyError(
            "DESELECT_VERIFY_FAILED",
            f"错装反选后计数未回落：预期 {count_before}，实读 {last_cnt}",
            {"expected": count_before, "actual": last_cnt, "xy": list(xy)},
        )

    def _apply_filter_for_target(self, target: dict[str, Any]) -> None:
        assert self.driver is not None
        gear = str(target.get("gear") or target.get("slot") or "").strip()
        set_key = str(target.get("set") or "").strip()
        main_obj = target.get("main") if isinstance(target.get("main"), dict) else {}
        main_type = str(main_obj.get("type") or target.get("main_type") or "").strip()
        use_set = set_key if set_key in bf.SET_FILTER_COORDS else None
        use_main = (
            main_type
            if (gear in lr._RIGHT_SIDE_SLOTS and main_type in bf.STAT_FILTER_COORDS)
            else None
        )
        use_sub = lr.select_minimal_substat(target, inventory_items=self.inventory_items) or None
        sig = {"gear": gear, "set": use_set, "main": use_main, "sub": use_sub}
        supports_main = (gear in lr._RIGHT_SIDE_SLOTS) or (gear in ("", "All"))

        prev = self._active_filter
        if prev is not None:
            same_gear = gear == prev["gear"]
            need_set = use_set != prev["set"]
            need_main = supports_main and (use_main != self._last_right_main)
            need_sub = use_sub != prev["sub"]
            if same_gear and not (need_set or need_main or need_sub):
                self.filter_reused_count += 1
                if self._scrolled_down:
                    reset_xy = DISPOSE_COORDS["slot_tabs"].get(gear, DISPOSE_COORDS["slot_tabs"]["All"])
                    self._tap_and_wait_roi(
                        reset_xy,
                        roi=DISPOSE_COORDS["grid_roi"],
                        fallback_wait_s=0.3,
                        label=f"slot_tab_top:{gear or 'All'}",
                        timeout_s=1.2,
                    )
                    self._scrolled_down = False
                return
            if not same_gear and gear in DISPOSE_COORDS["slot_tabs"]:
                self._tap_and_wait_roi(
                    DISPOSE_COORDS["slot_tabs"][gear],
                    roi=DISPOSE_COORDS["grid_roi"],
                    fallback_wait_s=0.3,
                    label=f"slot_tab:{gear}",
                    timeout_s=1.2,
                )
                self._scrolled_down = False
            if not (need_set or need_main or need_sub):
                self.filter_reused_count += 1
                self._active_filter = sig
                if supports_main:
                    self._last_right_main = use_main
                return
            self._ensure_filter_popup(True, label="open_filter")
            if need_set:
                self._safe_tap(DISPOSE_COORDS["set_btn"], wait_s=0.25, label="open_set_panel")
                self._safe_tap(bf.SET_FILTER_COORDS["All"], wait_s=0.2, label="reset_set_all")
                if use_set:
                    self._safe_tap(bf.SET_FILTER_COORDS[use_set], wait_s=0.25, label=f"set:{use_set}")
                self._safe_tap(DISPOSE_COORDS["set_btn"], wait_s=0.25, label="close_set_panel")
            if need_main:
                self._safe_tap(DISPOSE_COORDS["main_stat_btn"], wait_s=0.25, label="open_main_panel")
                self._safe_tap(bf.STAT_FILTER_COORDS["All"], wait_s=0.2, label="reset_main_all")
                if use_main:
                    self._safe_tap(bf.STAT_FILTER_COORDS[use_main], wait_s=0.25, label=f"main:{use_main}")
                self._safe_tap(DISPOSE_COORDS["main_stat_btn"], wait_s=0.25, label="close_main_panel")
            if need_sub:
                self._safe_tap(DISPOSE_COORDS["substat_btn"], wait_s=0.25, label="open_sub_panel")
                self._safe_tap(bf.STAT_FILTER_COORDS["All"], wait_s=0.2, label="reset_sub_all")
                if use_sub:
                    self._safe_tap(bf.STAT_FILTER_COORDS[use_sub], wait_s=0.25, label=f"sub:{use_sub}")
                self._safe_tap(DISPOSE_COORDS["substat_btn"], wait_s=0.25, label="close_sub_panel")
            self._ensure_filter_popup(False, label="close_filter")
            self._active_filter = sig
            if supports_main:
                self._last_right_main = use_main
            self._scrolled_down = False
            return

        # 首次初始化筛选态
        if gear in DISPOSE_COORDS["slot_tabs"]:
            self._tap_and_wait_roi(
                DISPOSE_COORDS["slot_tabs"][gear],
                roi=DISPOSE_COORDS["grid_roi"],
                fallback_wait_s=0.3,
                label=f"slot_tab:{gear}",
                timeout_s=1.2,
            )
        self._ensure_filter_popup(True, label="open_filter")
        self._safe_tap(DISPOSE_COORDS["view_detail"], wait_s=0.25, label="view:detail")
        self._safe_tap(DISPOSE_COORDS["set_btn"], wait_s=0.25, label="open_set_panel")
        self._safe_tap(bf.SET_FILTER_COORDS["All"], wait_s=0.2, label="reset_set_all")
        if use_set:
            self._safe_tap(bf.SET_FILTER_COORDS[use_set], wait_s=0.25, label=f"set:{use_set}")
        self._safe_tap(DISPOSE_COORDS["set_btn"], wait_s=0.25, label="close_set_panel")
        if supports_main:
            self._safe_tap(DISPOSE_COORDS["main_stat_btn"], wait_s=0.25, label="open_main_panel")
            self._safe_tap(bf.STAT_FILTER_COORDS["All"], wait_s=0.2, label="reset_main_all")
            if use_main:
                self._safe_tap(bf.STAT_FILTER_COORDS[use_main], wait_s=0.25, label=f"main:{use_main}")
            self._safe_tap(DISPOSE_COORDS["main_stat_btn"], wait_s=0.25, label="close_main_panel")
            self._last_right_main = use_main
        self._safe_tap(DISPOSE_COORDS["substat_btn"], wait_s=0.25, label="open_sub_panel")
        self._safe_tap(bf.STAT_FILTER_COORDS["All"], wait_s=0.2, label="reset_sub_all")
        if use_sub:
            self._safe_tap(bf.STAT_FILTER_COORDS[use_sub], wait_s=0.25, label=f"sub:{use_sub}")
        self._safe_tap(DISPOSE_COORDS["substat_btn"], wait_s=0.25, label="close_sub_panel")
        self._ensure_filter_popup(False, label="close_filter")
        self._active_filter = sig
        self._scrolled_down = False

    def _resolve_page_cell_indices(
        self,
        target: dict[str, Any],
        grid_cells: list[tuple[int, int]],
    ) -> list[int]:
        all_indices = list(range(len(grid_cells)))
        assert self.driver is not None
        prescan_fn = getattr(self.driver, "prescan_detail_grid_cells", None)
        if not callable(prescan_fn):
            return all_indices
        self.driver.refresh_frame()
        summaries = [
            s for s in prescan_fn()
            if isinstance(s, dict) and 0 <= int(s.get("cell_index", -1)) < len(grid_cells)
        ]
        if not summaries:
            return all_indices
        non_empty = [
            s for s in summaries
            if not bool(s.get("empty", False)) and str(s.get("rank_color") or "") != "empty"
        ]
        if not non_empty:
            return all_indices
        target_rank = str(target.get("rank") or "").strip()
        rank_matched = [
            s for s in non_empty
            if (not target_rank) or str(s.get("rank_color") or "unknown").strip() in (target_rank, "unknown", "")
        ]
        if not rank_matched:
            self.prescan_skipped_cells += len(grid_cells)
            return []
        raw_es = target.get("es") if target.get("es") is not None else target.get("official_score")
        target_es = float(raw_es) if raw_es is not None else None
        tol = max(0.0, float(self.quick_score_tolerance))
        priority_scored: list[tuple[float, int]] = []
        fallback_non_empty: list[int] = []
        for s in rank_matched:
            idx = int(s["cell_index"])
            sc_raw = s.get("score")
            if target_es is not None and sc_raw is not None:
                diff = abs(float(sc_raw) - target_es)
                if diff <= tol:
                    priority_scored.append((diff, idx))
                else:
                    fallback_non_empty.append(idx)
            else:
                priority_scored.append((tol * 0.5, idx))
        priority_scored.sort(key=lambda pair: (pair[0], pair[1]))
        priority_idx = [idx for _, idx in priority_scored]
        ordered = priority_idx if priority_idx else [int(s["cell_index"]) for s in rank_matched]
        self.prescan_skipped_cells += max(0, len(grid_cells) - len(ordered))
        return ordered

    def _verify_card_two_stage(self, target: dict[str, Any]) -> dict[str, Any]:
        assert self.driver is not None
        quick_fn = getattr(self.driver, "read_card_quick_probe", None)
        if callable(quick_fn):
            probe = quick_fn()
            if isinstance(probe, dict):
                q_ok, q_reason = fd.quick_check_card_header_score(
                    target,
                    str(probe.get("header") or ""),
                    str(probe.get("score") or ""),
                    score_tolerance=self.quick_score_tolerance,
                )
                if not q_ok:
                    self.quick_rejected_cells += 1
                    return {"matched": False, "quick_rejected": True, "reasons": [q_reason]}

        self.full_ocr_calls += 1
        tight_fn = getattr(self.driver, "read_card_tight_text", None)
        if callable(tight_fn):
            tight_text = str(tight_fn() or "")
            chk = lr.verify_left_card_quintuple(target, tight_text)
            if chk["matched"]:
                return chk
            if (not tight_text.strip()) or (not chk.get("ok_set", True)):
                return lr.verify_left_card_quintuple(target, str(self.driver.read_card_text() or ""))
            return chk
        return lr.verify_left_card_quintuple(target, str(self.driver.read_card_text() or ""))

    def _locate_and_select_target(self, target: dict[str, Any]) -> bool:
        assert self.driver is not None
        self._apply_filter_for_target(target)
        grid_cells = lr._default_grid_cells()
        sw = DISPOSE_COORDS["grid_swipe_down"]
        has_count_guard = callable(getattr(self.driver, "read_selected_count_text", None))

        for page in range(self.max_grid_pages):
            indices = self._resolve_page_cell_indices(target, grid_cells)
            for idx in indices:
                xy = grid_cells[idx]
                count_before = (
                    self._read_selected_count_strict(stage=f"dispose_before:{idx}")
                    if has_count_guard
                    else None
                )
                self._tap_and_wait_roi(
                    xy,
                    roi=DISPOSE_COORDS["card_roi"],
                    fallback_wait_s=0.18,
                    label=f"dispose_cell_p{page}_i{idx}",
                    timeout_s=1.2,
                )
                count_after: int | None = None
                if has_count_guard:
                    assert count_before is not None
                    count_after = self._read_selected_count_strict(stage=f"dispose_after:{idx}")
                    delta = count_after - count_before
                    if abs(delta) > 1:
                        self.driver.refresh_frame()
                        count_after = self._read_selected_count_strict(stage=f"dispose_after_retry:{idx}")
                        delta = count_after - count_before
                        if abs(delta) > 1:
                            raise DisposeSafetyError(
                                "SELECTION_COUNT_ANOMALY",
                                f"单格点选计数发生物理不可能跳变：{count_before} -> {count_after}",
                                {"before": count_before, "after": count_after, "cell_index": idx},
                            )
                    if delta == -1:
                        self._tap_and_wait_roi(
                            xy,
                            roi=DISPOSE_COORDS["empty_selection_roi"],
                            fallback_wait_s=0.18,
                            label=f"restore_already_picked:{idx}",
                            timeout_s=1.2,
                        )
                        restored = self._read_selected_count_strict(stage=f"dispose_restore:{idx}")
                        if restored != count_before:
                            raise DisposeSafetyError(
                                "SELECTION_COUNT_REGRESSION",
                                f"已选数从 {count_before} 跌至 {count_after} 且恢复后实读 {restored}",
                                {"before": count_before, "after": count_after, "restored": restored},
                            )
                        continue
                    if delta == 0:
                        continue

                count_increased = (
                    count_before is not None and count_after is not None and (count_after - count_before) == 1
                )
                chk = self._verify_card_two_stage(target)
                if chk["matched"]:
                    # 实屏锁图标二次兜底：防 export 过时把实屏已锁装混入出售/萃取！
                    read_lock = getattr(self.driver, "read_lock_icon_crop", None)
                    if callable(read_lock):
                        crop = read_lock()
                        if crop is not None:
                            probe = lr.detect_lock_icon_state(crop)
                            if probe["state"] != "unlocked":
                                self._deselect_cell_verified(
                                    idx,
                                    xy,
                                    count_before=count_before,
                                    count_increased=count_increased,
                                    label=f"deselect_live_locked:{idx}",
                                )
                                raise DisposeSafetyError(
                                    "LIVE_LOCKED_ITEM_ABORT",
                                    f"装备 {target['id']} 实屏锁态为 {probe['state']}（非 unlocked），Fail-Closed 熔断。",
                                    {"id": target["id"], "pixel_probe": probe},
                                )
                    return True

                self._deselect_cell_verified(
                    idx,
                    xy,
                    count_before=count_before,
                    count_increased=count_increased,
                    label=f"deselect_mismatch:{idx}",
                )
                self.rejected_cells.append({
                    "page": page,
                    "cell_index": idx,
                    "reasons": chk.get("reasons", []),
                })

            if page + 1 < self.max_grid_pages:
                wait_fn = getattr(self.driver, "wait_for_ui_change", None)
                baseline = getattr(self.driver, "last_frame", None)
                if callable(wait_fn) and baseline is not None:
                    self.driver.swipe(
                        (sw[0], sw[1]),
                        (sw[2], sw[3]),
                        duration_ms=sw[4],
                        wait_s=0.0,
                        label="dispose_next_page",
                    )
                    wait_fn(DISPOSE_COORDS["grid_roi"], baseline, timeout_s=1.4)
                else:
                    self.driver.swipe(
                        (sw[0], sw[1]),
                        (sw[2], sw[3]),
                        duration_ms=sw[4],
                        wait_s=0.35,
                        label="dispose_next_page",
                    )
                self._scrolled_down = True
        return False

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": DISPOSE_SCHEMA_VERSION,
            "rule_version": ge.RULE_VERSION,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": round(max(0.0, self._clock_fn() - self._t0), 3),
            "mode": "dry-run" if self.dry_run else "execute",
            "action": self.action,
            "allow_max15": self.allow_max15,
            "stop_at_confirm": self.stop_at_confirm,
            "status": status,
            "confirmed": self.confirmed,
            "planned_count": len(self.targets),
            "selected_count": len(self.selected_items),
            "missing_count": len(self.missing_items),
            "rejected_count": len(self.rejected_cells),
            "filter_reused_count": self.filter_reused_count,
            "prescan_skipped_cells": self.prescan_skipped_cells,
            "quick_rejected_cells": self.quick_rejected_cells,
            "full_ocr_calls": self.full_ocr_calls,
            "modal_ocr_text": self.modal_ocr_text,
            "modal_parsed_count": self.modal_parsed_count,
            "targets": self.targets,
            "selected_items": self.selected_items,
            "missing_items": self.missing_items,
            "warnings": self.warnings,
            "error": error,
        }

    def _persist_audit(self, report: dict[str, Any]) -> None:
        json_path = self.audit_log
        if not json_path and self.out_dir:
            json_path = os.path.join(self.out_dir, f"dispose_{self.action}_audit.json")
        if not json_path:
            return
        self.last_audit_files = write_dispose_audit_report(report, json_path)

    def run(self) -> dict[str, Any]:
        # 无论 dry-run 还是 execute，先执行不可绕过的全量硬红线复验
        validate_dispose_targets(
            self.targets,
            action=self.action,
            allow_max15=self.allow_max15,
        )
        if self.dry_run:
            report = self._build_report("dry_run_ok")
            self._persist_audit(report)
            return report

        if self.driver is None:
            raise DisposeSafetyError("DRIVER_MISSING", "execute 模式缺少可用 DisposeDriver 实例。")

        try:
            self.driver.verify_environment()
            if not self.already_in_arrange:
                self._tap_and_wait_roi(
                    DISPOSE_COORDS["manage_btn"],
                    roi=(1050, 90, 1265, 320),
                    fallback_wait_s=0.6,
                    label="open_manage_menu",
                    timeout_s=1.2,
                )
                self._tap_and_wait_roi(
                    DISPOSE_COORDS["arrange_entry"],
                    roi=DISPOSE_COORDS["selected_count_roi"],
                    fallback_wait_s=0.8,
                    label="enter_arrange_mode",
                    timeout_s=1.4,
                )

            ordered = lr.group_lock_targets(self.targets, inventory_items=self.inventory_items)
            for target in ordered:
                if self._locate_and_select_target(target):
                    self.selected_items.append(target)
                else:
                    self.missing_items.append({"id": target["id"], "set_zh": target["set_zh"], "gear_zh": target["gear_zh"]})

            if not self.selected_items:
                raise DisposeSafetyError("NO_ITEMS_SELECTED", "未在整理列表命中任何目标装备，严禁触发出售/萃取。")
            if (not self.allow_partial) and len(self.selected_items) != len(self.targets):
                raise DisposeSafetyError(
                    "DISPOSE_TARGETS_INCOMPLETE",
                    (
                        f"计划处置 {len(self.targets)} 件但仅选中 {len(self.selected_items)} 件 "
                        f"（缺失 {[m['id'] for m in self.missing_items]}），默认 Fail-Closed 中止不触发出售/萃取。"
                    ),
                    {"planned": len(self.targets), "selected": len(self.selected_items)},
                )

            if callable(getattr(self.driver, "read_selected_count_text", None)):
                live_cnt = self._read_selected_count_strict(stage="pre_action_count")
                if live_cnt != len(self.selected_items):
                    raise DisposeSafetyError(
                        "SELECTED_COUNT_MISMATCH",
                        f"动作前复核已选计数不符：预期 {len(self.selected_items)} 件，实读 {live_cnt} 件，Fail-Closed 中止。",
                        {"expected": len(self.selected_items), "actual": live_cnt},
                    )

            action_btn = DISPOSE_COORDS["sell_btn"] if self.action == "sell" else DISPOSE_COORDS["extract_btn"]
            self._tap_and_wait_roi(
                action_btn,
                roi=DISPOSE_COORDS["confirm_modal_roi"],
                fallback_wait_s=0.6,
                label=f"open_confirm_{self.action}",
                timeout_s=1.4,
            )
            self.modal_ocr_text = str(self.driver.read_confirm_modal_text() or "").strip()
            modal_ok, modal_reasons, modal_cnt = verify_dispose_confirm_modal(
                self.modal_ocr_text,
                action=self.action,
                expected_count=len(self.selected_items),
                allow_max15=self.allow_max15,
            )
            self.modal_parsed_count = modal_cnt
            if not modal_ok:
                self._safe_tap(DISPOSE_COORDS["modal_cancel_btn"], wait_s=0.4, label="cancel_bad_modal")
                raise DisposeSafetyError(
                    "CONFIRM_MODAL_MISMATCH",
                    f"二次确认弹窗核验失败（已自动点取消）: {modal_reasons}",
                    {"reasons": modal_reasons, "modal_ocr": self.modal_ocr_text},
                )

            if self.stop_at_confirm:
                report = self._build_report("stopped_at_confirm")
                self._persist_audit(report)
                return report

            self._tap_and_wait_roi(
                self.confirm_xy,
                roi=DISPOSE_COORDS["confirm_modal_roi"],
                fallback_wait_s=0.8,
                label=f"confirm_{self.action}",
                timeout_s=1.5,
            )
            self.confirmed = True
            report = self._build_report("completed")
            self._persist_audit(report)
            return report
        except DisposeSafetyError as exc:
            err_obj = {"code": exc.code, "message": exc.message, "details": exc.details}
            report = self._build_report("aborted", error=err_obj)
            self._persist_audit(report)
            raise


def format_dispose_summary(report: dict[str, Any]) -> str:
    """格式化全简体中文精准出售/萃取预演或执行报告。"""
    act_zh = "精准出售" if report.get("action") == "sell" else "精准萃取"
    lines = [
        f"=== 装备按 ID {act_zh}报告 [{str(report.get('mode', '')).upper()}] ===",
        (
            f"状态: {report.get('status')} | 动作: {act_zh} | 计划: {report.get('planned_count', 0)} 件 | "
            f"选中: {report.get('selected_count', 0)} 件 | 缺失: {report.get('missing_count', 0)} 件 | "
            f"已确认: {report.get('confirmed', False)}"
        ),
    ]
    if report.get("modal_ocr_text"):
        lines.append(f"二次确认弹窗 OCR: {report['modal_ocr_text']}")
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code')}] {err.get('message')}")
    lines.extend([
        "",
        "| ID | 套装·部位 | 品质/等级/强化 | 主属性 | 副属性 | ES/速 | 拟动作 |",
        "| :--- | :--- | :---: | :--- | :--- | :---: | :---: |",
    ])
    for t in report.get("targets") or ():
        subs_str = " / ".join(
            f"{ge.STAT_ZH.get(s['type'], s['type'])} {s['value']}"
            for s in (t.get("substats") or ())
        )
        m_obj = t.get("main") or {}
        m_str = f"{t.get('main_zh', m_obj.get('type', ''))} {m_obj.get('value', '')}"
        lines.append(
            f"| {t['id']} | {t['set_zh']}·{t['gear_zh']} | "
            f"{t.get('rank_zh', '')} Lv{t.get('level', 85)} +{t.get('enhance', 0)} | "
            f"{m_str} | {subs_str} | {t.get('es', 0)}/{t.get('spd', 0)} | {act_zh} |"
        )
    if report.get("mode") == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式（0 点击）；确认无误后加 --execute（可先加 --stop-at-confirm 金丝雀核验）。")
    return "\n".join(lines)


def write_dispose_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    abs_json = lr._atomic_write_json(json_path, report)
    if not md_path:
        stem, ext = os.path.splitext(abs_json)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{abs_json}.md"
    abs_md = os.path.abspath(md_path)
    mdir = os.path.dirname(abs_md)
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(abs_md, "w", encoding="utf-8") as fh:
        fh.write(format_dispose_summary(report) + "\n")
    return abs_json, abs_md


def register_dispose_subparser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 dispose 子命令解析器（默认 --dry-run，严格 Fail-Closed）。"""
    p = sub.add_parser(
        "dispose",
        help="Origin 8.8 整理模式按 ID 精准出售/萃取（五元组核验 + 二次弹窗 OCR 门禁，默认 --dry-run）",
    )
    p.add_argument("--action", choices=["sell", "extract"], required=True, help="处置动作：sell(出售) 或 extract(萃取)")
    p.add_argument("--ids", default="", help="逗号分隔装备 ID 列表")
    p.add_argument("--ids-file", dest="ids_file", default="", help="装备 ID 列表文件（JSON 或每行一 ID）")
    p.add_argument("--export", default="", help="Fribbels 导出 JSON 路径（留空读 E7_EXPORT_JSON）")
    p.add_argument("--json", default="", help="--export 别名")
    p.add_argument("--allow-max15", dest="allow_max15", action="store_true", help="显式允许出售 +15（仅 sell 生效，绝不影响 extract 与已锁装）")
    p.add_argument("--stop-at-confirm", dest="stop_at_confirm", action="store_true", help="通过二次弹窗 OCR 核验后停在弹窗供金丝雀人工确认")
    p.add_argument("--already-in-arrange", dest="already_in_arrange", action="store_true", help="当前已在背包整理页，跳过管理->整理导航")
    p.add_argument("--allow-partial", dest="allow_partial", action="store_true", help="允许仅命中部分目标时继续弹窗（默认全部命中才放行）")
    p.add_argument("--confirm-xy", dest="confirm_xy", default="", help="可选覆盖二次确认按钮坐标 'x,y'")
    p.add_argument("--max-pages", dest="max_pages", type=int, default=3, help="背包网格最大翻页数（默认 3）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--audit-log", "--rules"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", dest="dry_run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", dest="json_out", action="store_true")
    return p


def run_dispose_cli(args: Any) -> int:
    """e7_cli.py dispose 子命令主入口（默认 --dry-run 严格 0 点击，显式 --execute 才实机执行）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    action = str(getattr(args, "action", "") or "").strip().lower()
    export_path = str(getattr(args, "export", "") or getattr(args, "json", "") or "").strip()
    if not export_path:
        export_path = os.environ.get("E7_EXPORT_JSON", "").strip()
    ids_raw = str(getattr(args, "ids", "") or "").strip()
    ids_file = str(getattr(args, "ids_file", "") or "").strip()
    allow_max15 = bool(getattr(args, "allow_max15", False))
    stop_at_confirm = bool(getattr(args, "stop_at_confirm", False))
    already_in_arrange = bool(getattr(args, "already_in_arrange", False))
    allow_partial = bool(getattr(args, "allow_partial", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()

    driver: DisposeDriver | None = None
    try:
        confirm_xy = ac._parse_confirm_xy(getattr(args, "confirm_xy", ""))
        loaded = load_dispose_targets(
            action=action,
            ids=ids_raw,
            ids_file=ids_file,
            export_path=export_path,
            allow_max15=allow_max15,
        )
        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbDisposeDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
        sm = DisposeStateMachine(
            loaded["targets"],
            action=action,
            driver=driver,
            dry_run=dry_run,
            stop_at_confirm=stop_at_confirm,
            allow_max15=allow_max15,
            already_in_arrange=already_in_arrange,
            allow_partial=allow_partial,
            confirm_xy=confirm_xy,
            inventory_items=loaded["inventory_items"],
            max_grid_pages=int(getattr(args, "max_pages", 3) or 3),
            audit_log=audit_log,
            out_dir=out_dir,
        )
        report = sm.run()
    except (DisposeSafetyError, bs.BatchSelectorSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_dispose_summary(report))
    return 0


def _build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》按 ID 精准出售 / 萃取独立 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_dispose_subparser(sub)
    return parser


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("dispose", "-h", "--help"):
        argv = ["dispose", *argv]
    sys.exit(run_dispose_cli(_build_standalone_parser().parse_args(argv)))
