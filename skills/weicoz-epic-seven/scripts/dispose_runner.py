#!/usr/bin/env python3
"""《第七史诗》1280x720 背包整理模式按 ID 精准出售 / 萃取状态机（默认 --dry-run，严格 Fail-Closed）。

核心能力与不可绕过硬门禁（Origin 8.8 实机标定）：
1. 输入解析与硬红线拦截（validate_dispose_targets）：
   - 仅支持 --action sell | extract，必须提供 --ids / --ids-file 与 --export 完整五元组元数据（按规范主 id 去重）；
   - 已穿戴、保管箱（storage 或 location==vault）、任何已锁定装备（locked 或 locked_in_export）一律 Fail-Closed 拦截；
   - 非法/缺失/负值 enhance 与缺失/<=0 level 直接抛 TARGET_INCOMPLETE，严禁静默降级为 0/85；
   - extract 严禁 enhance > 0 或 effective_level >= 88（--allow-max15 不可放宽）；
   - sell 默认严禁 +15（仅显式 --allow-max15 时放行未锁 +15）。
2. 整理模式页面守卫与零误触红线：
   - 整理模式顶栏无 slot_tabs（Armor(421,116) 紧邻出售(424,104)、Ring(577,120) 紧邻萃取(576,103)），
     严禁在整理模式点击普通背包 slot_tabs；仅可在普通背包页（确认顶栏见「管理」且无「出售/萃取」）
     按需切部位后再进管理(1189,107)->整理(1172,170)；整理模式内翻页回顶一律向上滑回。
   - 进入整理模式后强制 pre_clear_check（计数区 (710,82,815,130) + 右侧「未选择道具。」），非 0 自动清空并回读归 0。
3. 零降质极速管线与二次确认闭环：
   - 复用 4x4 单帧预筛（std<22 判空 + 红/紫边框 + ocr_lines 批读官分，priority 命中即停、未命中顺延回退 0 漏检）；
   - 复用两段式详情卡核验（14ms 头栏+官分 ±4 容差快拒 -> 收紧区 scale=2，任意失配回退全卡复核，强制核验 Lv{level}）；
   - 点击出售(424,104)/萃取(576,103) 后强制弹窗 OCR + 确认按钮 OCR 核验（sell 严格匹配「确定要出售选中的N件道具」；
     extract 核验「萃取装备/装备根源」并拦截 +1..+15/＋15/最大强化），点击确认后必验弹窗关闭或结算文案才置 confirmed=True。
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

DISPOSE_SCHEMA_VERSION: str = "1.1"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION
DEFAULT_QUICK_SCORE_TOLERANCE: float = 4.0
DEFAULT_POST_CONFIRM_TIMEOUT_S: float = 4.0
DEFAULT_POST_CONFIRM_POLL_S: float = 0.25
_UNSET: Any = object()

# Origin 8.8 1280x720 国际服简中背包整理模式实机标定坐标
# 警告：整理模式顶栏无 slot_tabs，严禁在整理模式点击 bag_slot_tabs（Armor/Ring 紧邻出售/萃取按钮）！
DISPOSE_COORDS: dict[str, Any] = {
    "manage_btn": (1189, 107),
    "arrange_entry": (1172, 170),
    "quick_select_btn": (209, 105),
    "sell_btn": (424, 104),
    "extract_btn": (576, 103),
    "selected_count_roi": (740, 92, 788, 120),
    "reset_selection_btn": (808, 108),
    "filter_btn": (911, 108),
    "cancel_btn": (1189, 108),
    "top_bar_guard_roi": (180, 75, 1250, 135),
    "filter_popup_guard_roi": (250, 140, 680, 260),
    "view_detail": (609, 218),
    "set_btn": (372, 328),
    "main_stat_btn": (372, 421),
    "substat_btn": (373, 561),
    "hide_equipped_box": (308, 624),
    "hide_equipped_box_roi": (300, 616, 316, 632),
    "hide_max_box": (308, 671),
    "hide_max_box_roi": (300, 663, 316, 679),
    # 仅允许在普通背包页（顶栏含「管理」且无「出售/萃取」）使用，整理模式内严禁触碰
    "bag_slot_tabs": dict(lr.LOCK_COORDS["slot_tabs"]),
    "grid_swipe_down": (445, 580, 445, 220, 350),
    "grid_swipe_up": (445, 220, 445, 580, 350),
    "grid_roi": (120, 140, 820, 680),
    "card_roi": (840, 120, 1270, 680),
    "card_tight_roi": fd.RIGHT_CARD_TIGHT_ROI,
    "empty_selection_roi": (970, 425, 1135, 465),
    "empty_card_std_roi": (840, 140, 1265, 360),
    "lock_icon_roi": lr.LOCK_COORDS["lock_icon_roi"],
    "confirm_modal_roi": (320, 150, 960, 580),
    "modal_confirm_btn": (747, 528),
    "modal_confirm_btn_sell": (747, 528),
    "modal_confirm_btn_extract": (747, 527),
    "modal_confirm_btn_roi": (680, 500, 815, 558),
    "modal_cancel_btn": (533, 529),
    "modal_cancel_btn_sell": (533, 529),
    "modal_cancel_btn_extract": (533, 528),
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

# 剥离 | 后仅匹配整理模式计数区或带显式标签的选中计数，严禁匹配 N/M（防背包容量 1017/1200 或套装 0/4 误判）
_SLASH_RATIO_RE = re.compile(r"\d+\s*/\s*\d+")
_BRACKET_COUNT_RE = re.compile(r"\[\s*(\d{1,3}|[Oo])\s*\]")
_LABELED_COUNT_RE = re.compile(r"(?:已选|选择|选中|出售|萃取)\s*[（(\[]?\s*(\d{1,3})\s*[）)\]]?(?:\s*(?:个|件))?")
_PURE_INT_COUNT_RE = re.compile(r"^\s*[\[\(（]?\s*(\d{1,3})\s*[\]\)）]?\s*$")

# 出售弹窗严格件数正则（移除宽泛 (\d+)(个|件)，防奖励数量被误判为处置件数）
_SELL_MODAL_COUNT_RE = re.compile(r"(?:确定要)?出售选中的?\s*(\d+)\s*件道具")
_EXTRACT_MODAL_COUNT_RE = re.compile(r"(?:确定要)?萃取选中的?\s*(\d+)\s*件道具")
_ANY_ENH_PLUS_RE = re.compile(r"(?<!\d)[+＋]\s*[1-9]\d?(?!\d)(?!\s*[%％])")
_MAX15_PLUS_RE = re.compile(r"(?<!\d)[+＋]\s*15(?!\d)(?!\s*[%％])")

REQUIRED_DISPOSE_DRIVER_METHODS: tuple[str, ...] = (
    "verify_environment",
    "refresh_frame",
    "tap",
    "swipe",
    "read_card_text",
    "read_selected_count_text",
    "read_empty_selection_text",
    "read_confirm_modal_text",
    "read_confirm_button_text",
    "read_top_bar_text",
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


def is_normal_bag_top_bar(top_bar_text: str) -> bool:
    """确认当前处于普通背包页：顶栏含「管理」且不含「出售」「萃取」。"""
    comp = _compact(top_bar_text)
    return ("管理" in comp) and ("出售" not in comp) and ("萃取" not in comp)


def is_arrange_mode_top_bar(top_bar_text: str) -> bool:
    """确认当前处于 Origin 8.8 整理模式：顶栏含「出售/萃取」且含「取消/快速选择」。"""
    comp = _compact(top_bar_text)
    return (("出售" in comp) or ("萃取" in comp)) and (("取消" in comp) or ("快速选择" in comp))


def parse_dispose_selected_count(bar_text: str) -> int | None:
    """解析整理模式选中计数区 (710,82,815,130) OCR 文本。

    剥离 | / ｜ 分隔符并屏蔽 N/M 容量/套装比值（如 1017/1200、0/4）；
    优先匹配方括号形式 [N]（兼容实屏 [0] 误读为 [O]/[o] 归 0），再回退纯数字/带标签安全正则。
    """
    raw = str(bar_text or "").replace("|", " ").replace("｜", " ").strip()
    if not raw:
        return None
    # 移除所有 N/M 比值片段（防背包容量 1017/1200 或套装 (0/4) 误判为选中计数）
    cleaned = _SLASH_RATIO_RE.sub(" ", raw).strip()
    if not cleaned:
        return None
    m_brk = _BRACKET_COUNT_RE.search(cleaned)
    if m_brk:
        tok = m_brk.group(1)
        val = 0 if tok in ("O", "o") else int(tok)
        return val if 0 <= val <= 199 else None
    m_pure = _PURE_INT_COUNT_RE.fullmatch(cleaned)
    if m_pure:
        val = int(m_pure.group(1))
        return val if 0 <= val <= 199 else None
    m_lbl = _LABELED_COUNT_RE.search(cleaned)
    if m_lbl:
        val = int(m_lbl.group(1))
        return val if 0 <= val <= 199 else None
    return None


def verify_confirm_button_text(btn_text: str, *, action: str) -> tuple[bool, str]:
    """点击二次确认按钮前对按钮区 OCR 校验：须含「确认」或对应动作词，且绝不含「取消」。"""
    comp = _compact(btn_text)
    if not comp:
        return False, "二次确认按钮区 OCR 为空，拒绝盲点"
    if "取消" in comp:
        return False, f"确认按钮区实读含「取消」({btn_text!r})，拒绝点击"
    act = str(action or "").strip().lower()
    allowed = ("确认", "确定", "萃取") if act == "extract" else ("确认", "确定", "出售")
    if not any(tok in comp for tok in allowed):
        return False, f"确认按钮区未见预期文案 {allowed}，实读={btn_text!r}"
    return True, "ok"


def verify_dispose_confirm_modal(
    modal_text: str,
    *,
    action: str,
    expected_count: int,
    allow_max15: bool = False,
) -> tuple[bool, list[str], int | None]:
    """二次确认弹窗强制 OCR 核验：动作关键字 + 无跨动作串词 + 0 禁词 + 严格件数校验。

    - sell 实测正文：「出售」「确定要出售选中的{N}件道具？」（严格正则核验 N == expected_count）；
    - extract 实测正文：「萃取装备：要萃取装备以获得装备根源吗？」（无件数字样，核验萃取装备/装备根源并拦截 +1..+15/＋15/最大强化）。
    """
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
    if act == "extract":
        if ("最大强化" in comp) or bool(re.search(r"\bMAX\b", raw, re.IGNORECASE)) or bool(_ANY_ENH_PLUS_RE.search(raw)):
            forbid_hits.append("已强化/+N/最大强化")
    elif act == "sell" and not allow_max15:
        if ("最大强化" in comp) or bool(re.search(r"\bMAX\b", raw, re.IGNORECASE)) or bool(_MAX15_PLUS_RE.search(raw)):
            forbid_hits.append("+15/＋15/最大强化")
    if forbid_hits:
        reasons.append(f"弹窗命中安全禁词: {forbid_hits}")

    parsed_count: int | None = None
    if act == "sell":
        m_sell = _SELL_MODAL_COUNT_RE.search(comp)
        if m_sell:
            parsed_count = int(m_sell.group(1))
        if parsed_count is None:
            reasons.append(f"出售弹窗未匹配「确定要出售选中的{expected_count}件道具」（防奖励数误判）")
        elif parsed_count != int(expected_count):
            reasons.append(f"出售弹窗件数不符: 预期 {expected_count} 件，实读 {parsed_count} 件")
    else:
        if ("萃取装备" not in comp) and ("装备根源" not in comp):
            reasons.append("萃取弹窗缺少「萃取装备」或「装备根源」核心文案")
        m_ext = _EXTRACT_MODAL_COUNT_RE.search(comp)
        if m_ext:
            parsed_count = int(m_ext.group(1))
            if parsed_count != int(expected_count):
                reasons.append(f"萃取弹窗件数不符: 预期 {expected_count} 件，实读 {parsed_count} 件")
        else:
            parsed_count = int(expected_count)

    return len(reasons) == 0, reasons, parsed_count


def _parse_strict_int_field(item: dict[str, Any], key: str, *, tid: str) -> int:
    raw = item.get(key)
    if raw is None or isinstance(raw, bool):
        raise DisposeSafetyError(
            "TARGET_INCOMPLETE",
            f"装备 {tid} 缺少合法整数 {key} 字段（严禁静默降级默认值）。",
            {"id": tid, "field": key, "raw": raw},
        )
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise DisposeSafetyError(
            "TARGET_INCOMPLETE",
            f"装备 {tid} 的 {key}={raw!r} 非合法整数。",
            {"id": tid, "field": key, "raw": raw},
        ) from exc
    if isinstance(raw, float) and not raw.is_integer():
        raise DisposeSafetyError(
            "TARGET_INCOMPLETE",
            f"装备 {tid} 的 {key}={raw!r} 非整数。",
            {"id": tid, "field": key, "raw": raw},
        )
    return val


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

        # 2. 保管箱拦截（同时校验 storage 与规范化后的 location==vault，防二次传入绕过）
        if ge.is_in_storage(it) or str(it.get("location") or "").strip().lower() == "vault":
            raise DisposeSafetyError(
                "VAULT_ITEM_FORBIDDEN",
                f"装备 {tid} 位于保管箱（vault/storage），背包整理模式严禁操作。",
                {"id": tid, "action": act},
            )

        # 3. 已锁装备拦截（同时校验 ge.is_locked 与 locked_in_export，绝不可被 --allow-max15 覆盖）
        if ge.is_locked(it) or bool(it.get("locked_in_export", False)):
            raise DisposeSafetyError(
                "LOCKED_ITEM_FORBIDDEN",
                f"装备 {tid} 当前处于已锁定状态，严禁 {act}（请先用 e7_cli.py lock --unlock --confirm-unlock --execute 解锁）。",
                {"id": tid, "action": act},
            )

        # 4. 严格校验 enhance（0..15）与 level（>0），绝不静默降级为 0/85
        enh = _parse_strict_int_field(it, "enhance", tid=tid)
        if enh < 0 or enh > 15:
            raise DisposeSafetyError(
                "TARGET_INCOMPLETE",
                f"装备 {tid} 的强化等级 enhance={enh} 超出合法区间 0..15。",
                {"id": tid, "enhance": enh},
            )
        raw_lv = _parse_strict_int_field(it, "level", tid=tid)
        if raw_lv <= 0:
            raise DisposeSafetyError(
                "TARGET_INCOMPLETE",
                f"装备 {tid} 的等级 level={raw_lv} 非法（必须 > 0）。",
                {"id": tid, "level": raw_lv},
            )
        eff_lv = max(raw_lv, int(ge.effective_level(it)))

        # 5. extract 硬红线：严禁 enhance > 0 或 level >= 88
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

        # 6. sell 硬红线：默认严禁 +15（仅显式 --allow-max15 时放行）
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
        norm["level"] = raw_lv
        norm["enhance"] = enh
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
    """从 --ids / --ids-file + --export 加载目标装备（按规范主 id 去重）并执行全部 Fail-Closed 硬红线预审。"""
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
    seen_canonical: set[str] = set()
    missing_ids: list[str] = []
    for tid in id_list:
        found = exp_index.get(tid)
        if found is None:
            missing_ids.append(tid)
            continue
        canonical = str(found.get("id") or found.get("ingameId") or tid).strip()
        if canonical in seen_canonical:
            continue
        seen_canonical.add(canonical)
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
    """整理模式精准出售/萃取底层驱动必填安全契约（禁止 Fail-Open 缺失关键读屏能力）。"""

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

    def read_selected_count_text(self) -> str:
        ...

    def read_empty_selection_text(self) -> str:
        ...

    def read_confirm_modal_text(self) -> str:
        ...

    def read_confirm_button_text(self) -> str:
        ...

    def read_top_bar_text(self) -> str:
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
        try:
            text = str(self.ocr.read_right_card_structured(frame) or "").strip()
            if text:
                return text
        except (ImportError, RuntimeError, ValueError, KeyError, OSError):
            pass
        return self.read_card_text()

    def read_card_text(self) -> str:
        """全卡回退读取：若全卡 ocr_full 漏读橙色 +N 强化徽章，补充一次 2x 纯 CRNN enh 微裁安全补齐。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        full_txt = fd.normalize_ocr_nfkc(self.ocr.ocr_full(frame, DISPOSE_COORDS["card_roi"], scale=2))
        if not _ANY_ENH_PLUS_RE.search(full_txt):
            try:
                enh_crop = fd._upscale_crop_2x(fd.crop_roi(frame, fd.RIGHT_CARD_STRUCTURED_ROIS["enh"]))
                enh_raw = fd.normalize_ocr_nfkc(self.ocr.ocr_line(enh_crop))
                m_enh = _ANY_ENH_PLUS_RE.search(enh_raw)
                if m_enh:
                    lv_digits = re.search(r"\d+", m_enh.group(0))
                    if lv_digits and 1 <= int(lv_digits.group(0)) <= 15:
                        enh_tok = f"+{int(lv_digits.group(0))}"
                        return f"{enh_tok} | {full_txt}" if full_txt else enh_tok
            except (ImportError, RuntimeError, ValueError, KeyError, OSError):
                pass
        return full_txt

    def read_filter_popup_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.ocr_full(frame, DISPOSE_COORDS["filter_popup_guard_roi"])

    def read_top_bar_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return str(self.ocr.ocr_full(frame, DISPOSE_COORDS["top_bar_guard_roi"], scale=1) or "").strip()

    def read_selected_count_text(self) -> str:
        """读取整理模式实测计数区 (740,92,788,120)：优先纯 CRNN 1x/2x（~12ms、0 DBNet），双空再回退 ocr_full。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        roi = DISPOSE_COORDS["selected_count_roi"]
        txt1 = fd.normalize_ocr_nfkc(self.ocr.ocr_line(frame, roi))
        if parse_dispose_selected_count(txt1) is not None:
            return txt1
        up_crop = fd._upscale_crop_2x(fd.crop_roi(frame, roi))
        txt_2x = fd.normalize_ocr_nfkc(self.ocr.ocr_line(up_crop))
        if parse_dispose_selected_count(txt_2x) is not None:
            return txt_2x
        txt2 = fd.normalize_ocr_nfkc(self.ocr.ocr_full(frame, roi, scale=2))
        if parse_dispose_selected_count(txt2) is not None:
            return txt2
        txt3 = fd.normalize_ocr_nfkc(self.ocr.ocr_full(frame, roi, scale=3))
        return txt3 or txt2 or txt_2x or txt1

    def read_empty_selection_text(self) -> str:
        """热路径纯 CRNN 读「未选择道具。」单行精确框 (970,425,1135,465)（~9ms，严禁回退整卡 ocr_full）。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        roi = DISPOSE_COORDS["empty_selection_roi"]
        txt = fd.normalize_ocr_nfkc(self.ocr.ocr_line(frame, roi))
        if txt:
            return txt
        if fd.np is not None and isinstance(frame, fd.np.ndarray) and frame.ndim >= 2 and frame.size > 0:
            std_crop = fd.crop_roi(frame, DISPOSE_COORDS["empty_card_std_roi"])
            if isinstance(std_crop, fd.np.ndarray) and std_crop.size > 0 and float(std_crop.std()) < 18.0:
                up_crop = fd._upscale_crop_2x(fd.crop_roi(frame, roi))
                return fd.normalize_ocr_nfkc(self.ocr.ocr_line(up_crop))
        return ""

    def read_checkbox_crop(self, name: str) -> Any:
        roi_key = f"{name}_box_roi"
        if roi_key not in DISPOSE_COORDS:
            raise DisposeSafetyError("CONFIG_ERROR", f"未知筛选复选框标识: {name!r}")
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return fd.crop_roi(frame, DISPOSE_COORDS[roi_key])

    def read_confirm_modal_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return str(self.ocr.ocr_full(frame, DISPOSE_COORDS["confirm_modal_roi"], scale=2) or "").strip()

    def read_confirm_button_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        roi = DISPOSE_COORDS["modal_confirm_btn_roi"]
        txt = str(self.ocr.ocr_line(frame, roi) or "").strip()
        if txt:
            return txt
        return str(self.ocr.ocr_full(frame, roi, scale=2) or "").strip()

    def read_lock_icon_crop(self) -> Any:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return fd.crop_roi(frame, DISPOSE_COORDS["lock_icon_roi"])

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
        already_in_arrange: bool = False,
        allow_partial: bool = False,
        confirm_xy: tuple[int, int] | None = None,
        inventory_items: Iterable[dict[str, Any]] | None = None,
        max_grid_pages: int = 3,
        quick_score_tolerance: float = DEFAULT_QUICK_SCORE_TOLERANCE,
        post_confirm_timeout_s: float = DEFAULT_POST_CONFIRM_TIMEOUT_S,
        post_confirm_poll_s: float = DEFAULT_POST_CONFIRM_POLL_S,
        rule_version: str = "",
        audit_log: str = "",
        out_dir: str = "",
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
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
        default_confirm = (
            DISPOSE_COORDS["modal_confirm_btn_extract"]
            if act == "extract"
            else DISPOSE_COORDS["modal_confirm_btn_sell"]
        )
        default_cancel = (
            DISPOSE_COORDS["modal_cancel_btn_extract"]
            if act == "extract"
            else DISPOSE_COORDS["modal_cancel_btn_sell"]
        )
        self.confirm_xy = confirm_xy or default_confirm
        self.cancel_xy = default_cancel
        self.inventory_items = list(inventory_items or ())
        self.max_grid_pages = max(1, int(max_grid_pages))
        self.quick_score_tolerance = max(0.0, float(quick_score_tolerance))
        self.post_confirm_timeout_s = max(0.0, float(post_confirm_timeout_s))
        self.post_confirm_poll_s = max(0.01, float(post_confirm_poll_s))
        self.rule_version = str(rule_version or ge.RULE_VERSION)
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self._clock_fn = clock_fn
        self._sleep_fn = sleep_fn
        self._t0 = self._clock_fn()

        self.selected_items: list[dict[str, Any]] = []
        self.missing_items: list[dict[str, Any]] = []
        self.rejected_cells: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.modal_ocr_text: str = ""
        self.modal_parsed_count: int | None = None
        self.pre_cleared_count: int = 0
        self.confirmed: bool = False
        self.filter_reused_count: int = 0
        self.prescan_skipped_cells: int = 0
        self.quick_rejected_cells: int = 0
        self.full_ocr_calls: int = 0
        self._in_arrange_mode: bool = False
        self._arrange_slot_tab: str = "All"
        self._has_any_selection: bool = False
        self._filter_checkbox_state: dict[str, bool] = {"hide_equipped": False, "hide_max": False}
        self._active_filter: dict[str, Any] | None = None
        self._last_right_main: Any = _UNSET
        self._scrolled_pages: int = 0
        self.last_audit_files: tuple[str, str] | None = None

    def _validate_driver_contract(self) -> None:
        if self.driver is None:
            raise DisposeSafetyError("DRIVER_MISSING", "execute 模式缺少可用 DisposeDriver 实例。")
        missing = [
            name for name in REQUIRED_DISPOSE_DRIVER_METHODS
            if not callable(getattr(self.driver, name, None))
        ]
        if missing:
            raise DisposeSafetyError(
                "DRIVER_CONTRACT_ERROR",
                f"DisposeDriver 缺少必填安全契约方法（严禁 Fail-Open 跳过）: {missing}",
                {"missing_methods": missing},
            )

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.15, label: str = "") -> None:
        if self.dry_run:
            raise DisposeSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式严禁点击模拟器: xy={xy}, label={label}",
                {"xy": list(xy), "label": label},
            )
        if self._in_arrange_mode and ("slot_tab" in label):
            raise DisposeSafetyError(
                "ARRANGE_SLOT_TAB_FORBIDDEN",
                f"整理模式顶栏无部位页签，严禁点击 slot_tab 坐标 {xy}（紧邻出售/萃取按钮）！",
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

    def _enter_and_verify_arrange_mode(self, single_gear: str = "") -> None:
        """页面守卫 + 安全进入整理模式：仅确认处于普通背包页时才切部位页签再点 管理->整理。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        top_txt = str(self.driver.read_top_bar_text() or "").strip()
        target_tab = (
            single_gear
            if (single_gear and single_gear in DISPOSE_COORDS["bag_slot_tabs"])
            else "All"
        )
        if self.already_in_arrange:
            if not is_arrange_mode_top_bar(top_txt):
                raise DisposeSafetyError(
                    "ARRANGE_PAGE_GUARD_FAILED",
                    f"--already-in-arrange 但顶栏非整理模式（实读={top_txt!r}），Fail-Closed 中止。",
                    {"top_bar": top_txt},
                )
            self._in_arrange_mode = True
            self._arrange_slot_tab = target_tab
            return

        if is_arrange_mode_top_bar(top_txt):
            self._in_arrange_mode = True
            self._arrange_slot_tab = target_tab
            return

        if not is_normal_bag_top_bar(top_txt):
            raise DisposeSafetyError(
                "ARRANGE_PAGE_GUARD_FAILED",
                f"当前既非普通背包页也非整理模式（顶栏={top_txt!r}），严禁盲点管理/部位页签。",
                {"top_bar": top_txt},
            )

        # 仅在确认处于普通背包页（见「管理」且无「出售/萃取」）时才切单部位或 All 页签，绝不在整理态点 slot_tabs
        self._tap_and_wait_roi(
            DISPOSE_COORDS["bag_slot_tabs"][target_tab],
            roi=DISPOSE_COORDS["grid_roi"],
            fallback_wait_s=0.35,
            label=f"bag_slot_tab:{target_tab}",
            timeout_s=1.2,
        )
        self._arrange_slot_tab = target_tab
        self._tap_and_wait_roi(
            DISPOSE_COORDS["manage_btn"],
            roi=(1050, 90, 1265, 320),
            fallback_wait_s=0.5,
            label="open_manage_menu",
            timeout_s=1.2,
        )
        self._tap_and_wait_roi(
            DISPOSE_COORDS["arrange_entry"],
            roi=DISPOSE_COORDS["top_bar_guard_roi"],
            fallback_wait_s=0.6,
            label="enter_arrange_mode",
            timeout_s=1.4,
        )
        after_top = str(self.driver.read_top_bar_text() or "").strip()
        if not is_arrange_mode_top_bar(after_top):
            raise DisposeSafetyError(
                "ARRANGE_PAGE_GUARD_FAILED",
                f"点击管理->整理后顶栏未进入整理模式（实读={after_top!r}），Fail-Closed 中止。",
                {"top_bar": after_top},
            )
        self._in_arrange_mode = True

    def _read_selected_count(self) -> int | None:
        assert self.driver is not None
        # 优先检查右侧 empty_selection_roi：命中「未选择道具」直接判 0，彻底免疫 [0] 误读为 [O] 或 10
        right_txt = str(self.driver.read_empty_selection_text() or "").strip()
        if bs.is_empty_selection_hint(right_txt):
            return 0
        raw_cnt = str(self.driver.read_selected_count_text() or "").strip()
        return parse_dispose_selected_count(raw_cnt)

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

    def _ensure_clean_arrange_start(self) -> None:
        """进入整理模式后强制 pre_clear_check：非 0 自动点击重置或取消重进，并回读确认归 0。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        cur = self._read_selected_count_strict(stage="pre_clear_check")
        if cur == 0:
            return
        initial = cur
        # 尝试 1：点击计数/重置图标区 (762,106)
        self._tap_and_wait_roi(
            DISPOSE_COORDS["reset_selection_btn"],
            roi=DISPOSE_COORDS["empty_selection_roi"],
            fallback_wait_s=0.4,
            label="pre_clear_reset_btn",
            timeout_s=1.2,
        )
        rem = self._read_selected_count_strict(stage="pre_clear_verify_reset")
        if rem == 0:
            self.pre_cleared_count = initial
            return
        # 尝试 2：取消退出整理再重进（彻底清空残留，每步强制顶栏守卫绝不盲点）
        self._tap_and_wait_roi(
            DISPOSE_COORDS["cancel_btn"],
            roi=DISPOSE_COORDS["top_bar_guard_roi"],
            fallback_wait_s=0.5,
            label="pre_clear_cancel_arrange",
            timeout_s=1.2,
        )
        top_after_cancel = str(self.driver.read_top_bar_text() or "").strip()
        if not is_normal_bag_top_bar(top_after_cancel):
            raise DisposeSafetyError(
                "PRE_CLEAR_FAILED",
                f"取消退出整理后顶栏未回到普通背包页（实读={top_after_cancel!r}），拒绝盲点管理/整理。",
                {"initial": initial, "top_bar": top_after_cancel},
            )
        self._in_arrange_mode = False
        self._tap_and_wait_roi(
            DISPOSE_COORDS["manage_btn"],
            roi=(1050, 90, 1265, 320),
            fallback_wait_s=0.5,
            label="pre_clear_reopen_manage",
            timeout_s=1.2,
        )
        self._tap_and_wait_roi(
            DISPOSE_COORDS["arrange_entry"],
            roi=DISPOSE_COORDS["top_bar_guard_roi"],
            fallback_wait_s=0.6,
            label="pre_clear_reenter_arrange",
            timeout_s=1.4,
        )
        top_after_reenter = str(self.driver.read_top_bar_text() or "").strip()
        if not is_arrange_mode_top_bar(top_after_reenter):
            raise DisposeSafetyError(
                "PRE_CLEAR_FAILED",
                f"取消重进整理后顶栏未回到整理模式（实读={top_after_reenter!r}），Fail-Closed 熔断。",
                {"initial": initial, "top_bar": top_after_reenter},
            )
        self._in_arrange_mode = True
        rem2 = self._read_selected_count_strict(stage="pre_clear_verify_reenter")
        if rem2 == 0:
            self.pre_cleared_count = initial
            return
        raise DisposeSafetyError(
            "PRE_CLEAR_FAILED",
            f"整理模式启动前残留 {initial} 件已选装，重置与退出重进后仍残留 {rem2} 件，Fail-Closed 熔断。",
            {"initial": initial, "remaining": rem2},
        )

    def _best_effort_abort_cleanup(self) -> None:
        """中途熔断时尽力清空已选装；点击前必须实读顶栏确认仍在整理模式，已回普通背包严禁盲点 reset/cancel。"""
        if self.dry_run or self.driver is None or not self._in_arrange_mode:
            return
        if self.stop_at_confirm or self.confirmed:
            return
        if not (self.selected_items or self._has_any_selection):
            return
        try:
            self.driver.refresh_frame()
            top_txt = str(self.driver.read_top_bar_text() or "").strip()
            if is_normal_bag_top_bar(top_txt) or (not is_arrange_mode_top_bar(top_txt)):
                self._in_arrange_mode = False
                return
            self.driver.tap(DISPOSE_COORDS["reset_selection_btn"], wait_s=0.25, label="abort_cleanup_reset")
        except Exception:
            pass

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

    def _apply_checkboxes_idempotent(self, *, want_hide_equipped: bool, want_hide_max: bool) -> bool | None:
        """整理模式筛选弹窗内复选框幂等勾选与回读确认；未确认翻转时返回 None 防状态漂移。"""
        assert self.driver is not None
        read_cb = getattr(self.driver, "read_checkbox_crop", None)
        if not callable(read_cb):
            for name, want in (("hide_equipped", want_hide_equipped), ("hide_max", want_hide_max)):
                if self._filter_checkbox_state.get(name, False) != want:
                    self._safe_tap(DISPOSE_COORDS[f"{name}_box"], wait_s=0.4, label=f"toggle_{name}")
                    self._filter_checkbox_state[name] = want
            return bool(self._filter_checkbox_state["hide_max"])

        self.driver.refresh_frame()
        hide_max_synced: bool | None = None
        for name, want in (("hide_equipped", want_hide_equipped), ("hide_max", want_hide_max)):
            crop = read_cb(name)
            if crop is None:
                continue
            probe = lr.detect_checkbox_state(crop)
            state = probe["state"]
            expected = "checked" if want else "unchecked"
            if state == expected:
                self._filter_checkbox_state[name] = want
                if name == "hide_max":
                    hide_max_synced = want
            elif state in ("checked", "unchecked"):
                self._safe_tap(DISPOSE_COORDS[f"{name}_box"], wait_s=0.5, label=f"toggle_{name}")
                self.driver.refresh_frame()
                after = lr.detect_checkbox_state(read_cb(name))
                if after["state"] == expected:
                    self._filter_checkbox_state[name] = want
                    if name == "hide_max":
                        hide_max_synced = want
                else:
                    if after["state"] in ("checked", "unchecked"):
                        self._filter_checkbox_state[name] = (after["state"] == "checked")
                    self.warnings.append(f"整理筛选复选框 {name} 回读未确认翻转: {after}")
                    if name == "hide_max":
                        hide_max_synced = None
            else:
                self.warnings.append(f"整理筛选复选框 {name} 状态 unknown，已跳过点击")
                if name == "hide_max":
                    hide_max_synced = None
        return hide_max_synced

    def _scroll_grid_back_to_top(self) -> None:
        """整理模式内严禁点 slot_tabs，翻页后一律向上滑回网格顶部。"""
        assert self.driver is not None
        if self._scrolled_pages <= 0:
            return
        sw_up = DISPOSE_COORDS["grid_swipe_up"]
        wait_fn = getattr(self.driver, "wait_for_ui_change", None)
        for idx in range(self._scrolled_pages):
            baseline = getattr(self.driver, "last_frame", None)
            if callable(wait_fn) and baseline is not None:
                self.driver.swipe(
                    (sw_up[0], sw_up[1]),
                    (sw_up[2], sw_up[3]),
                    duration_ms=sw_up[4],
                    wait_s=0.0,
                    label=f"dispose_scroll_top:{idx}",
                )
                wait_fn(DISPOSE_COORDS["grid_roi"], baseline, timeout_s=1.2)
            else:
                self.driver.swipe(
                    (sw_up[0], sw_up[1]),
                    (sw_up[2], sw_up[3]),
                    duration_ms=sw_up[4],
                    wait_s=0.3,
                    label=f"dispose_scroll_top:{idx}",
                )
        self._scrolled_pages = 0

    def _select_common_group_substat(self, group_targets: list[dict[str, Any]]) -> str | None:
        """为同 (gear, set) 多目标组选取交集副词条（单目标沿用最稀缺副词条，多目标无交集则不设副属防误藏目标）。"""
        if not group_targets:
            return None
        if len(group_targets) == 1:
            return lr.select_minimal_substat(group_targets[0], inventory_items=self.inventory_items) or None
        common: set[str] | None = None
        for t in group_targets:
            subs = {
                str(s.get("type") or "").strip()
                for s in (t.get("substats") or ())
                if isinstance(s, dict) and str(s.get("type") or "").strip() in bf.STAT_FILTER_COORDS
            }
            common = subs if common is None else (common & subs)
            if not common:
                return None
        if not common:
            return None
        synth = dict(group_targets[0])
        synth["substats"] = [{"type": st, "value": 1} for st in sorted(common)]
        return lr.select_minimal_substat(synth, inventory_items=self.inventory_items) or None

    def _apply_filter_for_group(self, group_targets: list[dict[str, Any]]) -> None:
        """整理模式内增量筛选复用（支持同 (gear, set) 整组共享筛选，0 次 slot_tabs 点击，_UNSET 防主属残留）。"""
        assert self.driver is not None
        if not group_targets:
            return
        rep_target = group_targets[0]
        gear = str(rep_target.get("gear") or rep_target.get("slot") or "").strip()
        set_key = str(rep_target.get("set") or "").strip()
        use_set = set_key if set_key in bf.SET_FILTER_COORDS else None
        if gear in lr._RIGHT_SIDE_SLOTS:
            main_types = {
                str(
                    (t.get("main") if isinstance(t.get("main"), dict) else {}).get("type")
                    or t.get("main_type")
                    or ""
                ).strip()
                for t in group_targets
            }
            single_main = next(iter(main_types)) if len(main_types) == 1 else ""
            use_main = single_main if single_main in bf.STAT_FILTER_COORDS else None
        else:
            use_main = None
        use_sub = self._select_common_group_substat(group_targets)
        want_hide_max = all(lr.should_hide_max_for_target(t) for t in group_targets)
        # 仅当整理模式继承自左三部位页签时禁用主属性筛选；All 与右三页签下允许设置/复位主属性（防右三主属残留）
        supports_main = self._arrange_slot_tab not in lr._LEFT_SIDE_SLOTS

        prev = self._active_filter
        if prev is not None:
            prev_hide_max = prev.get("hide_max")
            need_cb = (prev_hide_max is None) or (want_hide_max != bool(prev_hide_max))
            need_set = use_set != prev["set"]
            need_main = supports_main and (use_main != self._last_right_main)
            need_sub = use_sub != prev["sub"]
            if not (need_cb or need_set or need_main or need_sub):
                self.filter_reused_count += 1
                self._scroll_grid_back_to_top()
                return
            self._ensure_filter_popup(True, label="open_filter")
            synced_hide_max: bool | None = prev_hide_max
            if need_cb:
                synced_hide_max = self._apply_checkboxes_idempotent(
                    want_hide_equipped=True,
                    want_hide_max=want_hide_max,
                )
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
            self._active_filter = {
                "set": use_set,
                "main": use_main,
                "sub": use_sub,
                "hide_max": synced_hide_max,
            }
            if supports_main:
                self._last_right_main = use_main
            self._scrolled_pages = 0
            return

        # 首次初始化整理模式筛选（0 次 slot_tabs 点击，复选框严格置于子面板展开之前）
        self._ensure_filter_popup(True, label="open_filter")
        self._safe_tap(DISPOSE_COORDS["view_detail"], wait_s=0.25, label="view:detail")
        init_hide_max = self._apply_checkboxes_idempotent(
            want_hide_equipped=True,
            want_hide_max=want_hide_max,
        )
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
        self._active_filter = {
            "set": use_set,
            "main": use_main,
            "sub": use_sub,
            "hide_max": init_hide_max,
        }
        self._scrolled_pages = 0

    def _apply_filter_for_target(self, target: dict[str, Any]) -> None:
        self._apply_filter_for_group([target])

    def _resolve_page_cell_groups_multi(
        self,
        remaining: list[dict[str, Any]],
        grid_cells: list[tuple[int, int]],
    ) -> tuple[list[int], list[int]]:
        """单帧 4x4 预筛（支持同组多目标，0 漏检）：官分落在任意剩余目标 es±4 内优先，其余非空格顺延回退。"""
        all_indices = list(range(len(grid_cells)))
        assert self.driver is not None
        prescan_fn = getattr(self.driver, "prescan_detail_grid_cells", None)
        if not callable(prescan_fn):
            return all_indices, []
        self.driver.refresh_frame()
        summaries = [
            s for s in prescan_fn()
            if isinstance(s, dict) and 0 <= int(s.get("cell_index", -1)) < len(grid_cells)
        ]
        if not summaries:
            return all_indices, []
        non_empty = [
            s for s in summaries
            if not bool(s.get("empty", False)) and str(s.get("rank_color") or "") != "empty"
        ]
        if not non_empty:
            return all_indices, []
        empty_skipped = max(0, len(grid_cells) - len(non_empty))
        target_ranks = {str(t.get("rank") or "").strip() for t in remaining}
        if "" in target_ranks or not target_ranks:
            rank_matched = non_empty
        else:
            rank_matched = [
                s for s in non_empty
                if str(s.get("rank_color") or "unknown").strip() in (target_ranks | {"unknown", ""})
            ]
        if not rank_matched:
            self.prescan_skipped_cells += empty_skipped
            return [int(s["cell_index"]) for s in non_empty], []
        wrong_rank_skipped = max(0, len(non_empty) - len(rank_matched))
        self.prescan_skipped_cells += empty_skipped + wrong_rank_skipped

        target_es_vals: list[float] = []
        for t in remaining:
            raw_es = t.get("es") if t.get("es") is not None else t.get("official_score")
            if raw_es is not None:
                target_es_vals.append(float(raw_es))
        tol = max(0.0, float(self.quick_score_tolerance))
        priority_scored: list[tuple[float, int]] = []
        fallback_non_empty: list[int] = []
        for s in rank_matched:
            idx = int(s["cell_index"])
            sc_raw = s.get("score")
            if target_es_vals and sc_raw is not None:
                min_diff = min(abs(float(sc_raw) - tes) for tes in target_es_vals)
                if min_diff <= tol:
                    priority_scored.append((min_diff, idx))
                else:
                    fallback_non_empty.append(idx)
            else:
                priority_scored.append((tol * 0.5, idx))
        priority_scored.sort(key=lambda pair: (pair[0], pair[1]))
        priority_idx = [idx for _, idx in priority_scored]
        if not priority_idx:
            return fallback_non_empty, []
        return priority_idx, fallback_non_empty

    def _resolve_page_cell_groups(
        self,
        target: dict[str, Any],
        grid_cells: list[tuple[int, int]],
    ) -> tuple[list[int], list[int]]:
        return self._resolve_page_cell_groups_multi([target], grid_cells)

    def _verify_card_two_stage_multi(
        self,
        remaining: list[dict[str, Any]],
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """两段式详情卡多目标核验：14ms 头栏+官分快拒 -> 固定行微裁批读（失配回退全卡），命中任一剩余目标即返回。"""
        assert self.driver is not None
        candidates = list(remaining)
        quick_fn = getattr(self.driver, "read_card_quick_probe", None)
        if callable(quick_fn):
            probe = quick_fn()
            if isinstance(probe, dict):
                hdr = str(probe.get("header") or "")
                sc = str(probe.get("score") or "")
                passed: list[dict[str, Any]] = []
                last_reason = "quick_rejected"
                for t in candidates:
                    q_ok, q_reason = fd.quick_check_card_header_score(
                        t, hdr, sc, score_tolerance=self.quick_score_tolerance
                    )
                    if q_ok:
                        passed.append(t)
                    else:
                        last_reason = q_reason
                if not passed:
                    self.quick_rejected_cells += 1
                    return None, {"matched": False, "quick_rejected": True, "reasons": [last_reason]}
                candidates = passed

        self.full_ocr_calls += 1
        tight_fn = getattr(self.driver, "read_card_tight_text", None)
        last_chk: dict[str, Any] = {"matched": False, "reasons": ["未匹配任何剩余目标"]}
        if callable(tight_fn):
            try:
                tight_text = str(tight_fn() or "")
            except (ImportError, RuntimeError, ValueError, KeyError, OSError):
                tight_text = ""
            if tight_text:
                for t in candidates:
                    chk = lr.verify_left_card_quintuple(t, tight_text)
                    if chk["matched"]:
                        return t, chk
                    last_chk = chk
            # Stage-1 通过但固定行微裁失配或异常：统一回退全卡复核一次防漏检
            full_text = str(self.driver.read_card_text() or "")
            for t in candidates:
                chk = lr.verify_left_card_quintuple(t, full_text)
                if chk["matched"]:
                    return t, chk
                last_chk = chk
            return None, last_chk

        full_text = str(self.driver.read_card_text() or "")
        for t in candidates:
            chk = lr.verify_left_card_quintuple(t, full_text)
            if chk["matched"]:
                return t, chk
            last_chk = chk
        return None, last_chk

    def _verify_card_two_stage(self, target: dict[str, Any]) -> dict[str, Any]:
        _, chk = self._verify_card_two_stage_multi([target])
        return chk

    def _deselect_cell_verified(
        self,
        cell_idx: int,
        xy: tuple[int, int],
        *,
        count_before: int,
        label: str,
    ) -> None:
        assert self.driver is not None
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

    def _locate_and_select_group(
        self,
        group_targets: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """页面外层循环（Page-Outer-Loop）：同 (gear, set) 组按页单次扫描同时匹配全部剩余目标 + 触底停滑。"""
        assert self.driver is not None
        if not group_targets:
            return [], []
        self._apply_filter_for_group(group_targets)
        if len(group_targets) > 1:
            self.filter_reused_count += len(group_targets) - 1
        grid_cells = lr._default_grid_cells()
        sw = DISPOSE_COORDS["grid_swipe_down"]

        remaining: list[dict[str, Any]] = list(group_targets)
        matched_items: list[dict[str, Any]] = []

        for page in range(self.max_grid_pages):
            if not remaining:
                break
            priority_idx, fallback_idx = self._resolve_page_cell_groups_multi(remaining, grid_cells)
            probed_on_page: set[int] = set()
            for scan_group in (priority_idx, fallback_idx):
                if not remaining:
                    if scan_group is fallback_idx and fallback_idx:
                        self.prescan_skipped_cells += len(fallback_idx)
                    break
                for idx in scan_group:
                    if not remaining:
                        break
                    if idx in probed_on_page:
                        continue
                    probed_on_page.add(idx)
                    xy = grid_cells[idx]
                    count_before = self._read_selected_count_strict(stage=f"dispose_before:{idx}")
                    self._tap_and_wait_roi(
                        xy,
                        roi=DISPOSE_COORDS["card_roi"],
                        fallback_wait_s=0.18,
                        label=f"dispose_cell_p{page}_i{idx}",
                        timeout_s=1.2,
                    )
                    self._has_any_selection = True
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

                    self._has_any_selection = True
                    matched_t, chk = self._verify_card_two_stage_multi(remaining)
                    if matched_t is not None:
                        # 若驱动提供实屏锁图标读取能力：仅放行 unlocked 或「整理模式纯暗底无锁图标」；
                        # 任何 locked、亮白/金色像素或弹窗遮挡导致的 unknown 一律 Fail-Closed 熔断
                        read_lock = getattr(self.driver, "read_lock_icon_crop", None)
                        if callable(read_lock):
                            crop = read_lock()
                            if crop is not None:
                                probe = lr.detect_lock_icon_state(crop)
                                is_arrange_dark_no_icon = (
                                    int(probe.get("total_pixels", 0)) > 0
                                    and int(probe.get("bright_pixels", 0)) == 0
                                    and int(probe.get("gold_pixels", 0)) == 0
                                    and int(probe.get("other_bright_pixels", 0)) == 0
                                    and float(probe.get("dark_ratio", 0.0)) >= 0.98
                                )
                                if probe["state"] != "unlocked" and not is_arrange_dark_no_icon:
                                    self._deselect_cell_verified(
                                        idx,
                                        xy,
                                        count_before=count_before,
                                        label=f"deselect_live_locked:{idx}",
                                    )
                                    raise DisposeSafetyError(
                                        "LIVE_LOCKED_ITEM_ABORT",
                                        f"装备 {matched_t['id']} 实屏锁态为 {probe['state']}（非 unlocked），Fail-Closed 熔断。",
                                        {"id": matched_t["id"], "pixel_probe": probe},
                                    )
                        matched_items.append(matched_t)
                        remaining.remove(matched_t)
                        continue

                    self._deselect_cell_verified(
                        idx,
                        xy,
                        count_before=count_before,
                        label=f"deselect_mismatch:{idx}",
                    )
                    self.rejected_cells.append({
                        "page": page,
                        "cell_index": idx,
                        "reasons": chk.get("reasons", []),
                    })

            if not remaining:
                break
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
                    wait_fn(fd.END_OF_LIST_GRID_ROI, baseline, timeout_s=1.4)
                else:
                    self.driver.swipe(
                        (sw[0], sw[1]),
                        (sw[2], sw[3]),
                        duration_ms=sw[4],
                        wait_s=0.35,
                        label="dispose_next_page",
                    )
                    if baseline is not None:
                        self.driver.refresh_frame()
                after_frame = getattr(self.driver, "last_frame", None)
                if fd.is_grid_swipe_at_end(baseline, after_frame):
                    break
                self._scrolled_pages += 1
        return matched_items, remaining

    def _locate_and_select_target(self, target: dict[str, Any]) -> bool:
        matched, _ = self._locate_and_select_group([target])
        return bool(matched)

    def _check_post_confirm_once(self) -> tuple[bool, str, str]:
        """单次检查确认后弹窗关闭/结算文案或退出整理态，返回 (settled, modal_after, top_after)。"""
        assert self.driver is not None
        modal_after = str(self.driver.read_confirm_modal_text() or "").strip()
        modal_comp = _compact(modal_after)
        top_after = str(self.driver.read_top_bar_text() or "").strip()

        if self.action == "extract":
            if "已获得装备根源" in modal_comp:
                self._in_arrange_mode = False
                return True, modal_after, top_after
            still_modal = ("要萃取装备" in modal_comp) or ("萃取装备" in modal_comp)
            if (not still_modal) and is_normal_bag_top_bar(top_after):
                self._in_arrange_mode = False
                return True, modal_after, top_after
            return False, modal_after, top_after

        # sell 确认后核验：弹窗不再停留「确定要出售/出售选中/件道具」且出现结算文案 / 退出整理态 / 选中数归 0
        still_sell_modal = (
            ("确定要出售" in modal_comp)
            or ("出售选中" in modal_comp)
            or ("件道具" in modal_comp)
        )
        if not still_sell_modal:
            if ("已出售" in modal_comp) or ("已获得" in modal_comp) or is_normal_bag_top_bar(top_after):
                if is_normal_bag_top_bar(top_after):
                    self._in_arrange_mode = False
                return True, modal_after, top_after
            post_cnt = self._read_selected_count()
            if post_cnt == 0:
                return True, modal_after, top_after
        return False, modal_after, top_after

    def _verify_post_confirm_settled(self) -> None:
        """点击确认后轮询核验结算（默认超时 4.0s >= 3.5s，步长 0.25s），绝不无条件置 confirmed=True。"""
        assert self.driver is not None
        deadline = self._clock_fn() + max(0.0, float(self.post_confirm_timeout_s))
        poll_s = max(0.01, float(self.post_confirm_poll_s))
        modal_after = ""
        top_after = ""
        attempt = 0
        while True:
            if attempt > 0:
                self.driver.refresh_frame()
            settled, modal_after, top_after = self._check_post_confirm_once()
            if settled:
                return
            now = self._clock_fn()
            if now >= deadline:
                break
            self._sleep_fn(min(poll_s, max(0.0, deadline - now)))
            attempt += 1
        if self.action == "extract":
            raise DisposeSafetyError(
                "CONFIRM_POST_VERIFY_FAILED",
                f"点击萃取确认后未见「已获得装备根源」或退出整理态（modal={modal_after!r}, top={top_after!r}）。",
                {"modal_after": modal_after, "top_after": top_after},
            )
        raise DisposeSafetyError(
            "CONFIRM_POST_VERIFY_FAILED",
            f"点击出售确认后未确认弹窗关闭或归 0 结算（modal={modal_after!r}, top={top_after!r}）。",
            {"modal_after": modal_after, "top_after": top_after},
        )

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": DISPOSE_SCHEMA_VERSION,
            "rule_version": self.rule_version,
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
            "pre_cleared_count": self.pre_cleared_count,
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
        # 无论 dry-run 还是 execute，先执行不可绕过的全量硬红线复验并写回规范化目标
        self.targets = validate_dispose_targets(
            self.targets,
            action=self.action,
            allow_max15=self.allow_max15,
        )
        if self.dry_run:
            report = self._build_report("dry_run_ok")
            self._persist_audit(report)
            return report

        self._validate_driver_contract()
        assert self.driver is not None

        try:
            self.driver.verify_environment()
            unique_gears = {str(t.get("gear") or "").strip() for t in self.targets if str(t.get("gear") or "").strip()}
            single_gear = next(iter(unique_gears)) if len(unique_gears) == 1 else ""
            self._enter_and_verify_arrange_mode(single_gear=single_gear)
            self._ensure_clean_arrange_start()

            ordered = lr.group_lock_targets(self.targets, inventory_items=self.inventory_items)
            grouped_batches: list[list[dict[str, Any]]] = []
            for t in ordered:
                g_key = (str(t.get("gear") or ""), str(t.get("set") or ""))
                if grouped_batches:
                    p_key = (str(grouped_batches[-1][0].get("gear") or ""), str(grouped_batches[-1][0].get("set") or ""))
                    if g_key == p_key:
                        grouped_batches[-1].append(t)
                        continue
                grouped_batches.append([t])

            for group in grouped_batches:
                picked_list, missed_list = self._locate_and_select_group(group)
                self.selected_items.extend(picked_list)
                for miss in missed_list:
                    self.missing_items.append({
                        "id": miss["id"],
                        "set_zh": miss["set_zh"],
                        "gear_zh": miss["gear_zh"],
                    })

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
                self._safe_tap(self.cancel_xy, wait_s=0.4, label="cancel_bad_modal")
                raise DisposeSafetyError(
                    "CONFIRM_MODAL_MISMATCH",
                    f"二次确认弹窗核验失败（已自动点取消）: {modal_reasons}",
                    {"reasons": modal_reasons, "modal_ocr": self.modal_ocr_text},
                )

            if self.stop_at_confirm:
                report = self._build_report("stopped_at_confirm")
                self._persist_audit(report)
                return report

            btn_txt = str(self.driver.read_confirm_button_text() or "").strip()
            btn_ok, btn_reason = verify_confirm_button_text(btn_txt, action=self.action)
            if not btn_ok:
                self._safe_tap(self.cancel_xy, wait_s=0.4, label="cancel_bad_confirm_btn")
                raise DisposeSafetyError(
                    "CONFIRM_BTN_MISMATCH",
                    f"二次确认按钮核验失败（已自动点取消）: {btn_reason}",
                    {"button_text": btn_txt},
                )

            self._tap_and_wait_roi(
                self.confirm_xy,
                roi=DISPOSE_COORDS["confirm_modal_roi"],
                fallback_wait_s=0.8,
                label=f"confirm_{self.action}",
                timeout_s=1.5,
            )
            self._verify_post_confirm_settled()
            self.confirmed = True
            report = self._build_report("completed")
            self._persist_audit(report)
            return report
        except DisposeSafetyError as exc:
            self._best_effort_abort_cleanup()
            err_obj = {"code": exc.code, "message": exc.message, "details": exc.details}
            report = self._build_report("aborted", error=err_obj)
            self._persist_audit(report)
            raise
        except Exception:
            self._best_effort_abort_cleanup()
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
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules_obj = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        rule_ver = str(rules_obj.get("rule_version") or ge.RULE_VERSION)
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
            rule_version=rule_ver,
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
