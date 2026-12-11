#!/usr/bin/env python3
"""《第七史诗》批量强化智能选装计划 + 实机五元组核验选装 + registry.json 一键生成器。"""
from __future__ import annotations

import json
import math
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
import batch_enhancer as be
import e7_fast_driver as fd
import equip_runner as er
import gear_eval as ge

AUDIT_SCHEMA_VERSION: str = "1.3"
MAX_BATCH_SLOTS: int = 16
FILTER_POPUP_GUARD_KEYWORD: str = "显示内容"
EMPTY_SELECTION_HINTS: tuple[str, ...] = ("未选择道具", "未选择装备", "尚未选择")
SUPPORTED_SORT_MODES: tuple[str, ...] = ("obtained", "score")
DEFAULT_PANEL_WAIT_S: float = 0.22
DEFAULT_PROBE_WAIT_S: float = 0.22
DEFAULT_PRESCAN_ES_TOLERANCE: float = 4.0
DEFAULT_QUICK_SCORE_TOLERANCE: float = 4.0
EMPTY_CELL_STD_THRESHOLD: float = 22.0

# 1280x720 国际服简体中文 Origin 8.8 背包「管理 -> 批量强化」选装页实机标定坐标
# 注意：该页筛选弹窗不存在「隐藏已配戴/隐藏最大强化」复选框，严禁向 (308,624)/(308,670) 发点击
BATCH_SELECT_COORDS: dict[str, Any] = {
    "manage_btn": (1189, 107),
    "batch_enhance_entry": (1172, 228),
    "clear_btn": (941, 673),
    "enter_batch_btn": (1114, 672),
    "enter_batch_btn_roi": (1035, 650, 1210, 695),
    "empty_selection_roi": (830, 120, 1275, 715),
    "detail_card_roi": (860, 110, 1265, 640),
    "detail_card_tight_roi": (860, 110, 1265, 475),
    "detail_card_header_roi": fd.RIGHT_CARD_HEADER_ROI,
    "detail_card_score_roi": fd.RIGHT_CARD_SCORE_ROI,
    "grid_roi": (120, 140, 820, 680),
    "filter_btn": (910, 108),
    "filter_popup_guard_roi": (250, 140, 680, 260),
    "view_detail": (609, 218),
    "sort_by": {
        "obtained": (747, 220),
        "score": (767, 444),
    },
    "set_btn": (371, 328),
    "substat_btn": (373, 561),
    "grid_swipe_down": (445, 580, 445, 220, 350),
    "slot_tabs": {
        "All": (181, 118),
        "Weapon": (260, 116),
        "Helmet": (339, 118),
        "Armor": (421, 116),
        "Necklace": (499, 116),
        "Ring": (577, 120),
        "Boots": (655, 117),
    },
}

_BATCH_COUNT_RE = re.compile(r"批量强化\s*[（(]\s*(\d+)\s*[）)]")

_SET_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "DestructionSet": ("破灭套", "毁灭套", "破灭", "毁灭"),
    "PenetrationSet": ("贯通套", "穿透套", "贯通", "穿透"),
    "ProtectionSet": ("保护套", "守护套", "保护", "守护"),
    "HitSet": ("命中套", "命中"),
    "ResistSet": ("抵抗套", "抗性套", "抵抗", "抗性"),
    "InjurySet": ("伤口套", "伤痕套", "伤口", "伤痕"),
    "ReversalSet": ("逆袭套", "逆转套", "逆袭", "逆转"),
    "RiposteSet": ("回击套", "反制套", "回击", "反制"),
}
_GEAR_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "Weapon": ("武器",),
    "Helmet": ("头盔", "头饰"),
    "Armor": ("铠甲", "盔甲"),
    "Necklace": ("项链",),
    "Ring": ("戒指",),
    "Boots": ("鞋子", "靴子"),
}
_RANK_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "Epic": ("异界传说", "传说"),
    "Heroic": ("英雄",),
    "Rare": ("稀有",),
}
_ALL_GEAR_OCR_TOKENS: tuple[str, ...] = tuple(
    tok for toks in _GEAR_OCR_VARIANTS.values() for tok in toks
)
_CARD_STAT_LABEL_PAT: str = (
    r"(?:攻击力|攻击%|固定攻|生命值|生命%|固定血|防御力|防御%|固定防|"
    r"速度|暴击率|暴击伤害|效果命中|效果抗性)"
)
_CARD_STAT_PAIR_RE = re.compile(
    rf"({_CARD_STAT_LABEL_PAT})[\s|｜:+：]*(\d+)\s*([%％])?"
)
_STAT_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "AttackPercent": ("攻击力", "攻击%"),
    "Attack": ("攻击力", "固定攻"),
    "HealthPercent": ("生命值", "生命%"),
    "Health": ("生命值", "固定血"),
    "DefensePercent": ("防御力", "防御%"),
    "Defense": ("防御力", "固定防"),
    "Speed": ("速度",),
    "CriticalHitChancePercent": ("暴击率",),
    "CriticalHitDamagePercent": ("暴击伤害",),
    "EffectivenessPercent": ("效果命中",),
    "EffectResistancePercent": ("效果抗性",),
}
_PCT_STATS = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})


class BatchSelectorSafetyError(RuntimeError):
    """批量选装规划与实机五元组核验安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _parse_sets_filter(sets_raw: str | list[str] | None) -> set[str]:
    if not sets_raw:
        return set()
    tokens = sets_raw if isinstance(sets_raw, list) else re.split(r"[,，\s]+", str(sets_raw))
    out: set[str] = set()
    for tok in tokens:
        t = str(tok or "").strip()
        if not t:
            continue
        out.add(be._normalize_set(t))
    return out


def parse_explicit_ids(
    ids: str | list[str] | None = None,
    ids_file: str = "",
) -> list[str]:
    """解析 --ids 与 --ids-file（支持逗号/空白分隔、JSON 数组/cards/ids 对象或每行一 ID），保序去重。"""
    raw_tokens: list[str] = []
    if ids:
        if isinstance(ids, str):
            raw_tokens.extend(re.split(r"[,，\s]+", ids))
        else:
            for item in ids:
                raw_tokens.extend(re.split(r"[,，\s]+", str(item or "")))
    path = str(ids_file or "").strip()
    if path:
        if not os.path.isfile(path):
            raise BatchSelectorSafetyError("CONFIG_ERROR", f"找不到 --ids-file 指定文件: {path}")
        with open(path, encoding="utf-8") as f:
            content = f.read().strip()
        if content:
            parsed_json: Any = None
            try:
                parsed_json = json.loads(content)
            except json.JSONDecodeError:
                parsed_json = None
            if isinstance(parsed_json, list):
                for entry in parsed_json:
                    if isinstance(entry, dict) and entry.get("id") is not None:
                        raw_tokens.append(str(entry["id"]))
                    elif entry is not None:
                        raw_tokens.append(str(entry))
            elif isinstance(parsed_json, dict):
                seq = parsed_json.get("ids") or parsed_json.get("cards") or parsed_json.get("items") or []
                if not isinstance(seq, list):
                    raise BatchSelectorSafetyError("CONFIG_ERROR", f"--ids-file JSON 缺少合法 ids/cards 列表: {path}")
                for entry in seq:
                    if isinstance(entry, dict) and entry.get("id") is not None:
                        raw_tokens.append(str(entry["id"]))
                    elif entry is not None:
                        raw_tokens.append(str(entry))
            else:
                for line in content.splitlines():
                    clean = line.split("#", 1)[0].strip()
                    if clean:
                        raw_tokens.extend(re.split(r"[,，\s]+", clean))

    seen: set[str] = set()
    out: list[str] = []
    for tok in raw_tokens:
        t = str(tok or "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def is_filter_popup_open(popup_ocr_text: str) -> bool:
    """依据筛选弹窗守卫 ROI (250,140,680,260) OCR 是否含「显示内容」判断弹窗是否展开。"""
    return FILTER_POPUP_GUARD_KEYWORD in _compact(popup_ocr_text)


def is_empty_selection_hint(right_panel_text: str) -> bool:
    """判定右侧详情区 OCR 是否为 0 选中态提示（如 Origin 8.8「未选择道具。」）。"""
    comp = _compact(right_panel_text)
    if not comp:
        return False
    return any(hint in comp for hint in EMPTY_SELECTION_HINTS)


def parse_batch_selected_count(btn_text: str) -> int | None:
    """解析右下角「批量强化 (N)」按钮 OCR 文本中的当前已选数量。

    仅在明确提取到括号数字 (N) 或纯无括号文本「批量强化」时返回整数；
    遇含括号/杂字符却未提得数字（如「批量强化 (O)」）一律返回 None（防误判为 0）。
    """
    raw = str(btn_text or "").strip()
    if not raw:
        return None
    m = _BATCH_COUNT_RE.search(raw)
    if m:
        return int(m.group(1))
    if _compact(raw) == "批量强化":
        return 0
    return None


def select_substat_for_filter(
    target: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> str:
    """优先借用 equip_runner 最小副词条排序选出筛选弹窗副能力值条件。"""
    ordered = er.order_substats_for_sub1(target, inventory_items)
    for sub in ordered:
        st = str(sub.get("type") or "").strip()
        if st and st != "All" and st in bf.STAT_FILTER_COORDS:
            return st
    for sub in target.get("substats") or ():
        if isinstance(sub, dict):
            st = str(sub.get("type") or "").strip()
            if st and st != "All" and st in bf.STAT_FILTER_COORDS:
                return st
    return ""


def group_targets_by_gear_set(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按首次出现的 (gear, set) 保序分组遍历，减少重复切部位页签与重开套装子面板。"""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    order: list[tuple[str, str]] = []
    for item in targets:
        key = (str(item.get("gear") or "").strip(), str(item.get("set") or "").strip())
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)
    out: list[dict[str, Any]] = []
    for key in order:
        out.extend(groups[key])
    return out


def build_batch_sort_init_plan(
    sort_by: str = "obtained",
    *,
    panel_wait_s: float = DEFAULT_PANEL_WAIT_S,
) -> list[dict[str, Any]]:
    """整批选装开始前一次性切换排序：先点另一排序项再点目标项确保严格降序，每次点击后均做弹窗守卫。"""
    if sort_by not in SUPPORTED_SORT_MODES:
        raise BatchSelectorSafetyError(
            "CONFIG_ERROR",
            f"不支持的排序方式 sort_by={sort_by}，仅支持 {SUPPORTED_SORT_MODES}",
        )
    w = max(0.0, float(panel_wait_s))
    other = "score" if sort_by == "obtained" else "obtained"
    fbtn = BATCH_SELECT_COORDS["filter_btn"]
    return [
        {"action": "ensure_filter_open", "label": "sort_init_open_1", "xy": fbtn, "wait_s": w},
        {"action": "tap", "label": "view:detail", "xy": BATCH_SELECT_COORDS["view_detail"], "wait_s": w},
        {
            "action": "tap",
            "label": f"sort_prime:{other}",
            "xy": BATCH_SELECT_COORDS["sort_by"][other],
            "wait_s": w,
        },
        {"action": "ensure_filter_open", "label": "sort_init_open_2", "xy": fbtn, "wait_s": w},
        {
            "action": "tap",
            "label": f"sort:{sort_by}",
            "xy": BATCH_SELECT_COORDS["sort_by"][sort_by],
            "wait_s": w,
        },
        {"action": "ensure_filter_closed", "label": "sort_init_close", "xy": fbtn, "wait_s": w},
    ]


def build_select_filter_plan(
    target: dict[str, Any],
    *,
    sort_by: str = "obtained",
    inventory_items: Iterable[dict[str, Any]] | None = None,
    prev_gear: str | None = None,
    prev_set: str | None = None,
    prev_sub: str | None = None,
    include_view_detail: bool = False,
    panel_wait_s: float = DEFAULT_PANEL_WAIT_S,
) -> list[dict[str, Any]]:
    """生成单件跨筛选直达动作序列（0 复选框、0 主能力值、0 重复排序点击，子面板配对收起并支持增量跳步）。"""
    if sort_by not in SUPPORTED_SORT_MODES:
        raise BatchSelectorSafetyError(
            "CONFIG_ERROR",
            f"不支持的排序方式 sort_by={sort_by}，仅支持 {SUPPORTED_SORT_MODES}",
        )
    w = max(0.0, float(panel_wait_s))
    steps: list[dict[str, Any]] = []
    gear = str(target.get("gear") or "").strip()
    set_name = str(target.get("set") or "").strip()
    sub_name = select_substat_for_filter(target, inventory_items=inventory_items)

    slot_tabs = BATCH_SELECT_COORDS["slot_tabs"]
    need_gear = bool(gear in slot_tabs and gear != prev_gear)
    need_set = prev_set is None or set_name != prev_set
    need_sub = prev_sub is None or sub_name != prev_sub

    if need_gear:
        steps.append({
            "action": "tap",
            "label": f"slot_tab:{gear}",
            "xy": slot_tabs[gear],
            "wait_s": w,
        })

    if not (include_view_detail or need_set or need_sub):
        return steps

    steps.append({
        "action": "ensure_filter_open",
        "label": "open_filter",
        "xy": BATCH_SELECT_COORDS["filter_btn"],
        "wait_s": w,
    })
    if include_view_detail:
        steps.append({
            "action": "tap",
            "label": "view:detail",
            "xy": BATCH_SELECT_COORDS["view_detail"],
            "wait_s": w,
        })

    if need_set:
        set_btn = BATCH_SELECT_COORDS["set_btn"]
        steps.append({"action": "tap", "label": "open_set_panel", "xy": set_btn, "wait_s": w})
        steps.append({
            "action": "tap",
            "label": "reset_set_all",
            "xy": bf.SET_FILTER_COORDS["All"],
            "wait_s": w,
        })
        if set_name and set_name != "All" and set_name in bf.SET_FILTER_COORDS:
            steps.append({
                "action": "tap",
                "label": f"set:{set_name}",
                "xy": bf.SET_FILTER_COORDS[set_name],
                "wait_s": w,
            })
        steps.append({"action": "tap", "label": "close_set_panel", "xy": set_btn, "wait_s": w})

    if need_sub:
        sub_btn = BATCH_SELECT_COORDS["substat_btn"]
        steps.append({"action": "tap", "label": "open_sub_panel", "xy": sub_btn, "wait_s": w})
        steps.append({
            "action": "tap",
            "label": "reset_sub_all",
            "xy": bf.STAT_FILTER_COORDS["All"],
            "wait_s": w,
        })
        if sub_name and sub_name in bf.STAT_FILTER_COORDS:
            steps.append({
                "action": "tap",
                "label": f"sub:{sub_name}",
                "xy": bf.STAT_FILTER_COORDS[sub_name],
                "wait_s": w,
            })
        steps.append({"action": "tap", "label": "close_sub_panel", "xy": sub_btn, "wait_s": w})

    steps.append({
        "action": "ensure_filter_closed",
        "label": "close_filter",
        "xy": BATCH_SELECT_COORDS["filter_btn"],
        "wait_s": w,
    })
    return steps


def build_select_filter_reset_plan(*, panel_wait_s: float = DEFAULT_PANEL_WAIT_S) -> list[dict[str, Any]]:
    """选装收尾复位动作：切回 All 部位页签并将套装/副能力值子面板复位为 All（配对收起）。"""
    w = max(0.0, float(panel_wait_s))
    set_btn = BATCH_SELECT_COORDS["set_btn"]
    sub_btn = BATCH_SELECT_COORDS["substat_btn"]
    return [
        {
            "action": "tap",
            "label": "reset_slot_all",
            "xy": BATCH_SELECT_COORDS["slot_tabs"]["All"],
            "wait_s": w,
        },
        {
            "action": "ensure_filter_open",
            "label": "reset_open_filter",
            "xy": BATCH_SELECT_COORDS["filter_btn"],
            "wait_s": w,
        },
        {"action": "tap", "label": "reset_open_set_panel", "xy": set_btn, "wait_s": w},
        {"action": "tap", "label": "reset_set_all", "xy": bf.SET_FILTER_COORDS["All"], "wait_s": w},
        {"action": "tap", "label": "reset_close_set_panel", "xy": set_btn, "wait_s": w},
        {"action": "tap", "label": "reset_open_sub_panel", "xy": sub_btn, "wait_s": w},
        {"action": "tap", "label": "reset_sub_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": w},
        {"action": "tap", "label": "reset_close_sub_panel", "xy": sub_btn, "wait_s": w},
        {
            "action": "ensure_filter_closed",
            "label": "reset_close_filter",
            "xy": BATCH_SELECT_COORDS["filter_btn"],
            "wait_s": w,
        },
    ]


def classify_grid_card_rank_color(rgb_pixels: Iterable[tuple[int, int, int]]) -> str:
    """依据详细网格卡片左上角边框 RGB 采样判定红装(Epic)/紫装(Heroic)/极暗空槽(empty)/未知(unknown)。"""
    pts = list(rgb_pixels)
    if not pts:
        return "unknown"
    n = float(len(pts))
    avg_r = sum(int(p[0]) for p in pts) / n
    avg_g = sum(int(p[1]) for p in pts) / n
    avg_b = sum(int(p[2]) for p in pts) / n
    if max(avg_r, avg_g, avg_b) < 16.0:
        return "empty"
    if avg_r >= 140.0 and (avg_r - avg_g) >= 40.0 and (avg_r - avg_b) >= 35.0:
        return "Epic"
    if avg_r >= 95.0 and avg_b >= 115.0 and (avg_r - avg_g) >= 22.0 and (avg_b - avg_g) >= 25.0:
        return "Heroic"
    return "unknown"


def prescan_detail_grid_from_frame(
    bgr_frame: Any = None,
    *,
    rgb_cache: list[list[tuple[int, int, int]]] | None = None,
    gray_cache: list[list[int]] | None = None,
    include_score_ocr: bool = False,
    ocr_engine: Any | None = None,
    ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
    frame_path: str = "",
    empty_std_threshold: float = EMPTY_CELL_STD_THRESHOLD,
) -> list[dict[str, Any]]:
    """公共单帧 4x4 详细网格零点击预筛（供 batch_selector / lock_runner / dispose_runner 共享）。

    Origin 8.8 实机标定铁律：
    1) 空格判定：格子中心 (cx=189+col*171, cy=196+row*129) 裁剪 [cy-55:cy+65, cx-80:cx+85]，
       非空格 std=43.7..63.0，空格(含亮底纹 mean=38) std=9.9..16.8；统一以 std < 22.0 判空；
    2) 零点击批读官分：对全部非空格按左下官分精确区 [sy-15:sy+15, sx-26:sx+26] (sx=cx, sy=249+row*129)
       单次调用 ocr_lines 批量识别（整页 ~0.7s，0 点击），结合品质左边框 RGB（红/紫）直达目标格。
    """
    np_mod = fd.np
    use_np_bgr = (
        np_mod is not None
        and bgr_frame is not None
        and isinstance(bgr_frame, np_mod.ndarray)
        and bgr_frame.ndim >= 3
        and bgr_frame.shape[2] >= 3
    )
    if use_np_bgr:
        h, w = int(bgr_frame.shape[0]), int(bgr_frame.shape[1])
    elif rgb_cache is not None and gray_cache is not None and rgb_cache:
        h = len(rgb_cache)
        w = len(rgb_cache[0]) if h else 0
    else:
        return []

    std_thr = max(0.0, float(empty_std_threshold))
    summaries: list[dict[str, Any]] = []
    batch_ocr_indices: list[int] = []
    batch_ocr_crops: list[Any] = []
    cell_idx = 0

    for row_i, row in enumerate(bf.DETAIL_GRID["row_y"]):
        main_y = int(row["main"])
        cy = 196 + row_i * 129
        sy = 249 + row_i * 129
        for col_i, cx in enumerate(bf.DETAIL_GRID["card_x"]):
            cx_i = int(cx)
            sx = 189 + col_i * 171
            bx0, bx1 = max(0, cx_i - 54), min(w, cx_i - 10)
            by0, by1 = max(0, main_y - 12), min(h, main_y - 4)
            px0, px1 = max(0, cx_i - 80), min(w, cx_i + 85)
            py0, py1 = max(0, cy - 55), min(h, cy + 65)

            if use_np_bgr:
                b_strip = bgr_frame[by0:by1, bx0:bx1:2]
                if b_strip.size > 0:
                    avg_b = float(b_strip[:, :, 0].mean())
                    avg_g = float(b_strip[:, :, 1].mean())
                    avg_r = float(b_strip[:, :, 2].mean())
                    rank_color = classify_grid_card_rank_color(
                        [(int(round(avg_r)), int(round(avg_g)), int(round(avg_b)))]
                    )
                else:
                    rank_color = "unknown"
                cell_patch = bgr_frame[py0:py1, px0:px1]
                cell_std = float(cell_patch.std()) if cell_patch.size > 0 else 0.0
                visually_empty = cell_std < std_thr
            else:
                assert rgb_cache is not None and gray_cache is not None
                border_pts: list[tuple[int, int, int]] = []
                for py in range(by0, by1):
                    r_line = rgb_cache[py]
                    for px in range(bx0, bx1, 2):
                        border_pts.append(r_line[px])
                rank_color = classify_grid_card_rank_color(border_pts)
                vals: list[float] = []
                for py in range(py0, py1, 4):
                    g_line = gray_cache[py]
                    for px in range(px0, px1, 4):
                        vals.append(float(g_line[px]))
                if vals:
                    mean_v = sum(vals) / len(vals)
                    var_v = sum((v - mean_v) * (v - mean_v) for v in vals) / len(vals)
                    cell_std = math.sqrt(var_v)
                else:
                    cell_std = 0.0
                visually_empty = cell_std < std_thr

            score_roi = (
                max(0, sx - 26),
                max(0, sy - 15),
                min(w, sx + 26),
                min(h, sy + 15),
            )
            score_val: float | None = None
            if include_score_ocr:
                if ocr_fn is not None:
                    score_txt = str(ocr_fn(frame_path, score_roi) or "").strip()
                    if score_txt:
                        try:
                            score_val = be.parse_official_score(score_txt)
                        except be.BatchEnhanceSafetyError:
                            score_val = None
                elif (not visually_empty) and ocr_engine is not None and bgr_frame is not None:
                    batch_ocr_indices.append(cell_idx)
                    batch_ocr_crops.append(fd.crop_roi(bgr_frame, score_roi))

            is_empty = bool(visually_empty and score_val is None)
            if not is_empty and rank_color == "empty":
                rank_color = "unknown"
            summaries.append({
                "cell_index": cell_idx,
                "empty": is_empty,
                "cell_std": round(cell_std, 2),
                "rank_color": rank_color,
                "score": score_val,
            })
            cell_idx += 1

    # 单次批量 ocr_lines 读全页全部非空格官分（0 模拟器点击）
    if batch_ocr_crops and ocr_engine is not None:
        batch_texts: list[str] = []
        try:
            lines_fn = getattr(ocr_engine, "ocr_lines", None)
            if callable(lines_fn):
                batch_texts = [str(t or "").strip() for t in lines_fn(batch_ocr_crops)]
            else:
                line_fn = getattr(ocr_engine, "ocr_single_line", None)
                if callable(line_fn):
                    batch_texts = [str(line_fn(c) or "").strip() for c in batch_ocr_crops]
        except (ImportError, RuntimeError, ValueError, OSError):
            batch_texts = []
        for idx_pos, target_cell in enumerate(batch_ocr_indices):
            if idx_pos >= len(batch_texts) or not batch_texts[idx_pos]:
                continue
            try:
                summaries[target_cell]["score"] = be.parse_official_score(batch_texts[idx_pos])
            except be.BatchEnhanceSafetyError:
                parsed_int = fd.parse_quick_score_int(batch_texts[idx_pos])
                if parsed_int is not None:
                    summaries[target_cell]["score"] = float(parsed_int)
    return summaries


def prefilter_detail_grid_candidates(
    target: dict[str, Any],
    cell_summaries: list[dict[str, Any]],
    *,
    target_es: float | None = None,
    es_tolerance: float = DEFAULT_PRESCAN_ES_TOLERANCE,
) -> tuple[list[int], list[int]]:
    """单帧 4x4 详细网格预筛：按左下官分(target_es±tol)与左上边框红/紫颜色筛选高优候选格，未命中再回退剩余非空格。"""
    target_rank = str(target.get("rank") or "").strip()
    if target_es is None:
        raw_es = target.get("es") if target.get("es") is not None else target.get("official_score")
        target_es = float(raw_es) if raw_es is not None else None
    tol = max(0.0, float(es_tolerance))

    priority_scored: list[tuple[float, int]] = []
    fallback: list[int] = []
    for item in cell_summaries:
        idx = int(item["cell_index"])
        if bool(item.get("empty", False)):
            continue
        rank_color = str(item.get("rank_color") or "unknown").strip()
        if rank_color == "empty":
            continue
        score_raw = item.get("score")
        score_val = float(score_raw) if score_raw is not None else None

        rank_ok = (not target_rank) or (rank_color in (target_rank, "unknown", ""))
        score_ok = True
        diff = tol + 1.0
        if target_es is not None and score_val is not None:
            diff = abs(score_val - target_es)
            score_ok = diff <= tol
        elif target_es is None or score_val is None:
            diff = tol * 0.5

        if rank_ok and score_ok:
            priority_scored.append((diff, idx))
        else:
            fallback.append(idx)

    priority_scored.sort(key=lambda pair: (pair[0], pair[1]))
    return [idx for _, idx in priority_scored], fallback


def _priority_key(it: dict[str, Any], ev: dict[str, Any]) -> tuple[Any, ...]:
    lv = int(ev.get("effective_level", it.get("level", 85)))
    enh = int(it.get("enhance", 0))
    spd = int(ev.get("spd", 0))
    es = float(ev.get("es", 0.0))
    verdict = str(ev.get("verdict", ""))
    is_lv88_5spd = 1 if (lv >= 88 and spd >= 5) else 0
    is_lv88_high = 1 if (lv >= 88 and es >= 32.0) else 0
    is_semi_fast = 1 if (enh > 0 and (spd >= 8 or es >= 52.0)) else 0
    is_lv85_fast = 1 if (spd >= 4 or verdict.startswith("🔥")) else 0
    verdict_tier = 3 if verdict.startswith("🔥") else (2 if verdict.startswith("✅") else (1 if verdict.startswith("💎") else 0))
    return (is_lv88_5spd, is_lv88_high, is_semi_fast, is_lv85_fast, lv, verdict_tier, spd, es, -enh)


_OFFENSE_SUBSTATS = frozenset({
    "AttackPercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "Attack",
})
_SURV_OR_EFF_SUBSTATS = frozenset({
    "HealthPercent",
    "DefensePercent",
    "Health",
    "Defense",
    "EffectivenessPercent",
})


def _is_divergent_zero_spd_heroic(
    it: dict[str, Any],
    ev: dict[str, Any],
    *,
    scarce_sets: frozenset[str] | set[str] | None = None,
) -> tuple[bool, str]:
    """判定是否为「0 速 + 三向分散 / 命中抗性双冲 + 低分(<25) 普通套 Lv<=85 紫+0」低价值胚。"""
    if str(it.get("rank") or "") != "Heroic":
        return False, ""
    if int(it.get("enhance", 0)) != 0:
        return False, ""
    eff_lv = int(ev.get("effective_level", ge.effective_level(it)))
    if eff_lv > 85:
        return False, ""
    es = float(ev.get("es", 0.0))
    if es >= 25.0:
        return False, ""

    sub_types = {
        str(s.get("type") or "").strip()
        for s in (it.get("substats") or ())
        if isinstance(s, dict) and str(s.get("type") or "").strip()
    }
    spd = int(ev.get("spd", 0) or 0)
    if spd > 0 or "Speed" in sub_types:
        return False, ""

    set_name = str(it.get("set") or "").strip()
    protected = scarce_sets if scarce_sets is not None else ge.DEFAULT_SCARCE_SETS
    if (
        set_name in protected
        or str(ev.get("scarcity") or "") == "unknown"
        or (set_name and set_name not in ge.SET_ZH)
    ):
        return False, ""

    has_eff = "EffectivenessPercent" in sub_types
    has_res = "EffectResistancePercent" in sub_types
    if has_eff and has_res:
        return True, "0速低分普通套紫+0命中/抗性双冲"
    has_offense = bool(sub_types & _OFFENSE_SUBSTATS)
    has_surv_or_eff = bool(sub_types & _SURV_OR_EFF_SUBSTATS)
    if has_offense and has_res and has_surv_or_eff:
        return True, "0速低分普通套紫+0三向分散"
    return False, ""


def _matches_mode(mode: str, it: dict[str, Any], ev: dict[str, Any]) -> bool:
    enh = int(it.get("enhance", 0))
    lv = int(ev.get("effective_level", it.get("level", 85)))
    spd = int(ev.get("spd", 0))
    es = float(ev.get("es", 0.0))
    verdict = str(ev.get("verdict", ""))
    if mode == "all":
        return True
    if mode == "godroll":
        return enh == 0 and (lv >= 88 or es >= 29.0 or spd >= 4 or verdict.startswith("🔥"))
    if mode == "speedcheck":
        return verdict.startswith("🔥") or (enh == 0 and spd >= 3)
    if mode == "semi":
        return enh > 0
    raise BatchSelectorSafetyError("CONFIG_ERROR", f"不支持的选装模式: {mode}")


def select_batch_candidates(
    export_path: str,
    *,
    location: str = "bag",
    sets: str | list[str] | None = None,
    ids: str | list[str] | None = None,
    ids_file: str = "",
    min_level: int = 85,
    max_enhance: int = 14,
    mode: str = "all",
    limit: int = MAX_BATCH_SLOTS,
    include_yellow: bool = False,
    stage: str = "",
    rules: dict[str, Any] | None = None,
    max_limit: int = MAX_BATCH_SLOTS,
) -> dict[str, Any]:
    """从 Fribbels 导数 JSON 离线筛出高价值待强化清单（或按 --ids/--ids-file 精确入池）并生成 registry.json。"""
    if location not in ("bag", "vault", "all"):
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"非法位置参数: {location}")
    if mode not in ("godroll", "speedcheck", "semi", "all"):
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"非法筛选模式: {mode}")
    lim = int(limit)
    if lim < 1 or lim > max_limit:
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"limit={lim} 超出合法区间 1..{max_limit}")

    with open(export_path, encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("items", data) if isinstance(data, dict) else data
    heroes = data.get("heroes", []) if isinstance(data, dict) else []
    if not isinstance(items, list):
        raise BatchSelectorSafetyError("CONFIG_ERROR", "导出 JSON 缺少合法 items 列表")

    equipped_ids: set[str] = set()
    for h in heroes:
        if not isinstance(h, dict):
            continue
        eq = h.get("equipment")
        if isinstance(eq, dict):
            for gear_item in eq.values():
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped_ids.add(str(gear_item["id"]))
        elif isinstance(eq, list):
            for gear_item in eq:
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped_ids.add(str(gear_item["id"]))
    rules_obj = rules if rules is not None else ge.load_gear_rules()
    prof = (
        ge.AccountProfile.for_stage(stage, rules=rules_obj)
        if stage
        else ge.AccountProfile.from_items(items, rules=rules_obj)
    )
    explicit_ids = parse_explicit_ids(ids=ids, ids_file=ids_file)
    set_filter = _parse_sets_filter(sets)
    scarce_sets = frozenset(
        ((rules_obj.get("scarcity") or {}).get("default_scarce"))
        or ge.DEFAULT_SCARCE_SETS
    )
    excluded_low_value = 0
    low_value_warnings: dict[str, str] = {}

    if explicit_ids:
        item_by_id: dict[str, dict[str, Any]] = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("id") or "").strip()
            ingame_id = str(it.get("ingameId") or "").strip()
            if iid:
                item_by_id[iid] = it
            if ingame_id and ingame_id not in item_by_id:
                item_by_id[ingame_id] = it
        missing = [tid for tid in explicit_ids if tid not in item_by_id]
        if missing:
            raise BatchSelectorSafetyError(
                "IDS_NOT_FOUND",
                f"导出 JSON 中未找到指定装备 ID: {missing}",
                {"missing_ids": missing},
            )
        pool = []
        for tid in explicit_ids[:lim]:
            it = item_by_id[tid]
            if (
                bool(str(it.get("equippedByName") or "").strip())
                or bool(str(it.get("ingameEquippedId") or "").strip())
                or (str(it.get("id") or "") in equipped_ids)
            ):
                raise BatchSelectorSafetyError(
                    "CONFIG_ERROR",
                    f"指定装备 {tid} 当前已穿戴，无法进入批量强化池",
                    {"id": tid},
                )
            rank = str(it.get("rank", "") or "")
            if rank not in ("Epic", "Heroic"):
                raise BatchSelectorSafetyError(
                    "CONFIG_ERROR",
                    f"指定装备 {tid} 品质为 {rank}，批量强化仅允许 Epic/Heroic",
                    {"id": tid, "rank": rank},
                )
            enh = int(it.get("enhance", 0))
            if enh < 0 or enh >= 15:
                raise BatchSelectorSafetyError(
                    "CONFIG_ERROR",
                    f"指定装备 {tid} 当前强化 +{enh} 不可继续强化",
                    {"id": tid, "enhance": enh},
                )
            pool.append(it)
        evals = ge.evaluate_batch(pool, profile=prof, rules=rules_obj, include_mod_potential=False) if pool else []
        chosen = []
        for it, ev in zip(pool, evals):
            is_low, reason = _is_divergent_zero_spd_heroic(it, ev, scarce_sets=scarce_sets)
            if is_low:
                low_value_warnings[str(it.get("id") or "")] = reason
            chosen.append((_priority_key(it, ev), it, ev))
        eligible_total = len(chosen)
    else:
        pool = []
        for it in items:
            if (
                bool(str(it.get("equippedByName") or "").strip())
                or bool(str(it.get("ingameEquippedId") or "").strip())
                or (str(it.get("id") or "") in equipped_ids)
            ):
                continue
            rank = str(it.get("rank", "") or "")
            if rank not in ("Epic", "Heroic"):
                continue
            enh = int(it.get("enhance", 0))
            if enh < 0 or enh > int(max_enhance):
                continue
            eff_lv = ge.effective_level(it)
            if eff_lv < int(min_level):
                continue
            in_vault = ge.is_in_storage(it)
            if location == "bag" and in_vault:
                continue
            if location == "vault" and not in_vault:
                continue
            if set_filter and str(it.get("set", "")) not in set_filter:
                continue
            pool.append(it)

        evals = ge.evaluate_batch(pool, profile=prof, rules=rules_obj, include_mod_potential=False) if pool else []
        eligible: list[tuple[tuple[Any, ...], dict[str, Any], dict[str, Any]]] = []
        for it, ev in zip(pool, evals):
            verdict = str(ev.get("verdict", ""))
            if verdict.startswith("❌"):
                continue
            if verdict.startswith("⚠️") and not include_yellow:
                continue
            if not _matches_mode(mode, it, ev):
                continue
            is_low, _ = _is_divergent_zero_spd_heroic(it, ev, scarce_sets=scarce_sets)
            if is_low:
                excluded_low_value += 1
                continue
            eligible.append((_priority_key(it, ev), it, ev))

        eligible.sort(key=lambda row: row[0], reverse=True)
        chosen = eligible[:lim]
        eligible_total = len(eligible)

    cards: list[dict[str, Any]] = []
    plan_rows: list[dict[str, Any]] = []
    warnings_list: list[dict[str, str]] = []
    for idx, (_, it, ev) in enumerate(chosen):
        sn = str(it.get("set", ""))
        gear = str(it.get("gear", ""))
        mt = str((it.get("main") or {}).get("type", ""))
        mv = float((it.get("main") or {}).get("value", 0) or 0)
        subs = [
            {
                "type": s["type"],
                "value": float(s["value"]),
                "rolls": int(s.get("rolls", 1) or 1),
            }
            for s in it.get("substats", ())
        ]
        card_entry = {
            "slot": idx,
            "id": str(it.get("id", f"cand-{idx}")),
            "name": str(it.get("name") or f"{ge.SET_ZH.get(sn, sn)}·{ge.GEAR_ZH.get(gear, gear)}"),
            "set": sn,
            "gear": gear,
            "level": int(ev.get("effective_level", it.get("level", 85))),
            "rank": str(it.get("rank", "Epic")),
            "enhance": int(it.get("enhance", 0)),
            "main": {"type": mt, "value": mv},
            "locked": ge.is_locked(it),
            "substats": subs,
        }
        if idx < MAX_BATCH_SLOTS:
            card_entry = be.normalize_registry_entry(card_entry)
        cards.append(card_entry)
        warn_reason = low_value_warnings.get(card_entry["id"], "")
        row_obj: dict[str, Any] = {
            **card_entry,
            "location": "vault" if ge.is_in_storage(it) else "bag",
            "set_zh": ge.SET_ZH.get(sn, sn),
            "gear_zh": ge.GEAR_ZH.get(gear, gear),
            "main_zh": ge.STAT_ZH.get(mt, mt),
            "es": ev["es"],
            "gs": ev["gs"],
            "spd": ev["spd"],
            "verdict": ev["verdict"],
        }
        if warn_reason:
            row_obj["warning"] = warn_reason
            warnings_list.append({"id": card_entry["id"], "reason": warn_reason})
        plan_rows.append(row_obj)

    return {
        "account_stage": prof.stage,
        "location": location,
        "mode": "ids" if explicit_ids else mode,
        "explicit_ids": list(explicit_ids),
        "min_level": int(min_level),
        "max_enhance": int(max_enhance),
        "include_yellow": bool(include_yellow),
        "pool_scanned": len(pool),
        "eligible_total": eligible_total,
        "excluded_low_value": excluded_low_value,
        "warnings": warnings_list,
        "selected_count": len(cards),
        "cards": cards,
        "plan_rows": plan_rows,
    }


def _strip_thousand_commas(text: str) -> str:
    """清洗千分位逗号（如 2,700 -> 2700），防止大数值主/副属性断字失配。"""
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", str(text or ""))


def _trim_stats_section(text: str) -> str:
    """截断到「装备分数」或属性段之后的套装效果说明之前，防下方套装效果串入副属性匹配。"""
    cleaned = _strip_thousand_commas(text)
    pos = cleaned.find("装备分数")
    if pos > 0:
        return cleaned[:pos]
    first_stat = _CARD_STAT_PAIR_RE.search(cleaned)
    if first_stat is not None:
        tail_pos = cleaned.find("套装", first_stat.end())
        if tail_pos > first_stat.end():
            return cleaned[:tail_pos]
    return cleaned


def _extract_card_stat_pairs(stats_text: str) -> list[dict[str, Any]]:
    """按出现顺序提取详情卡属性区内的 (属性名, 数值, 是否百分比, 起止位置) 列表；第 0 项即主属性行。"""
    norm_text = _strip_thousand_commas(stats_text)
    pairs: list[dict[str, Any]] = []
    for m in _CARD_STAT_PAIR_RE.finditer(norm_text):
        label = m.group(1)
        val = int(m.group(2))
        is_pct = bool(m.group(3)) or label.endswith("%")
        pairs.append({
            "label": label,
            "value": val,
            "is_pct": is_pct,
            "span": m.span(),
        })
    return pairs


def _detect_card_ranks(stats_text: str) -> list[str]:
    """精准识别详情卡品质，防品名含「英雄」（如「不屈的蜘蛛英雄」）误判品质。"""
    text = str(stats_text or "")
    compact = _compact(text)
    if not compact:
        return []
    combo_ranks: list[str] = []
    for rk, toks in _RANK_OCR_VARIANTS.items():
        if any(
            f"{_compact(tok)}{_compact(g)}" in compact
            for tok in toks
            for g in _ALL_GEAR_OCR_TOKENS
        ):
            combo_ranks.append(rk)
    if combo_ranks:
        return combo_ranks

    pairs = _extract_card_stat_pairs(text)
    head_raw = text[: pairs[0]["span"][0]] if pairs else text
    tokens = [seg.strip() for seg in re.split(r"[|｜\r\n]+", head_raw) if seg.strip()]
    header_parts: list[str] = []
    for seg in tokens:
        seg_c = _compact(seg)
        if re.fullmatch(r"(?:Lv\.?)?\+?\d+", seg_c, re.IGNORECASE):
            continue
        header_parts.append(seg_c)
        if any(g in seg_c for g in _ALL_GEAR_OCR_TOKENS) or len(header_parts) >= 1:
            break
    head_compact = "".join(header_parts)
    if not head_compact:
        return []
    return [
        rk
        for rk, toks in _RANK_OCR_VARIANTS.items()
        if any(_compact(tok) in head_compact for tok in toks)
    ]


def _main_stat_value_matches(*, enhance: int, target_val: float | None, actual_val: int) -> bool:
    """校验主属性数值：+15 严格精确匹配；+0..+14 兼容 Fribbels +15 投影值与游戏实屏基础值。"""
    if target_val is None or target_val <= 0:
        return True
    t_int = int(round(float(target_val)))
    if enhance >= 15:
        return actual_val == t_int
    if actual_val == t_int:
        return True
    base_est = float(target_val) / 5.0
    if base_est < 5.0:
        return False
    if enhance == 0:
        tol = max(2, int(round(base_est * 0.10)))
        return (base_est - tol) <= actual_val <= (base_est + tol)
    low = max(1, int(math.floor(base_est * 0.90)))
    high = int(math.ceil(float(target_val)))
    return low <= actual_val <= high


def _find_adjacent_stat_span(
    text: str,
    stat_type: str,
    value: float | None,
    used_spans: list[tuple[int, int]],
    *,
    allow_projected_range: bool = False,
    enhance: int = 15,
) -> tuple[int, int] | None:
    """按「属性中文名 + 紧邻精确数字边界（兼容 | 管道符与千分位逗号、严格区分有无 %）」匹配单条属性。"""
    norm_text = _strip_thousand_commas(text)
    variants = _STAT_OCR_VARIANTS.get(stat_type, (ge.STAT_ZH.get(stat_type, stat_type),))
    names_pat = "|".join(re.escape(v) for v in variants if v)
    if not names_pat:
        return None
    is_pct = stat_type in _PCT_STATS
    pct_tail = r"\s*[%％]" if is_pct else r"(?!\s*[%％])"
    if value is not None and value > 0:
        ival = int(round(float(value)))
        pat = re.compile(rf"(?:{names_pat})[\s|｜:+：]*(?<!\d){ival}(?!\d){pct_tail}")
        for m in pat.finditer(norm_text):
            s, e = m.span()
            if any(not (e <= us or s >= ue) for us, ue in used_spans):
                continue
            return s, e
        if allow_projected_range and enhance < 15:
            pat_any = re.compile(rf"(?:{names_pat})[\s|｜:+：]*(?<!\d)(\d+)(?!\d){pct_tail}")
            for m in pat_any.finditer(norm_text):
                s, e = m.span()
                if any(not (e <= us or s >= ue) for us, ue in used_spans):
                    continue
                actual = int(m.group(1))
                if _main_stat_value_matches(enhance=enhance, target_val=value, actual_val=actual):
                    return s, e
        return None
    pat = re.compile(rf"(?:{names_pat})(?:[\s|｜:+：]*\d+(?:\.\d+)?{pct_tail})?")
    for m in pat.finditer(norm_text):
        s, e = m.span()
        if any(not (e <= us or s >= ue) for us, ue in used_spans):
            continue
        return s, e
    return None


_STANDARD_EQUIP_LEVELS: tuple[int, ...] = (70, 71, 75, 78, 80, 85, 88, 90)


def _check_card_header_level(stats_text: str, pairs: list[dict[str, Any]], target_lv: int) -> tuple[bool, str]:
    """仅在首个属性行之前的卡头区核验目标等级，排除 +N 强化数字并拒绝冲突标准装备等级。"""
    if target_lv <= 0:
        return True, ""
    head_raw = stats_text[: pairs[0]["span"][0]] if pairs else stats_text
    head_no_enh = re.sub(r"[+＋]\s*\d{1,2}(?!\d)", " ", head_raw)
    has_target = bool(re.search(rf"(?:Lv\.?\s*|(?<!\d)){target_lv}(?!\d)", head_no_enh, re.IGNORECASE))
    if not has_target:
        return False, f"等级不匹配: 卡头未见精确 Lv{target_lv}"
    conflicts = [
        lv for lv in _STANDARD_EQUIP_LEVELS
        if lv != target_lv
        and re.search(rf"(?:Lv\.?\s*|(?<!\d)){lv}(?!\d)", head_no_enh, re.IGNORECASE)
    ]
    if conflicts:
        return False, f"等级冲突: 目标 Lv{target_lv} 但卡头同时出现 Lv{conflicts}"
    return True, ""


def verify_quintuple_match(target: dict[str, Any], detail_ocr_text: str) -> tuple[bool, list[str]]:
    """五元组严格核验（套装 + 部位 + 品质 + 等级/强化 + 首行主属性隔离 + 副词条精确匹配），兼容 fast_ocr 管道串。"""
    raw_text = _strip_thousand_commas(str(detail_ocr_text or ""))
    compact = _compact(raw_text)
    if not compact:
        return False, ["右侧详情卡 OCR 为空"]
    reasons: list[str] = []

    sn = str(target.get("set", ""))
    set_tokens = _SET_OCR_VARIANTS.get(sn, (ge.SET_ZH.get(sn, sn), ge.SET_ZH.get(sn, sn).rstrip("套")))
    if not any(_compact(tok) in compact for tok in set_tokens if tok):
        reasons.append(f"套装不匹配: 预期 {set_tokens}")

    gear = str(target.get("gear", ""))
    gear_tokens = _GEAR_OCR_VARIANTS.get(gear, (ge.GEAR_ZH.get(gear, gear),))
    if not any(_compact(tok) in compact for tok in gear_tokens if tok):
        reasons.append(f"部位不匹配: 预期 {gear_tokens}")

    stats_text = _trim_stats_section(raw_text)
    pairs = _extract_card_stat_pairs(stats_text)

    lv = int(target.get("level", 85))
    ok_lv, lv_err = _check_card_header_level(stats_text, pairs, lv)
    if not ok_lv:
        reasons.append(lv_err)

    target_rank = str(target.get("rank") or "").strip()
    if target_rank in _RANK_OCR_VARIANTS:
        card_ranks = _detect_card_ranks(stats_text)
        if card_ranks and (target_rank not in card_ranks or len(card_ranks) > 1):
            reasons.append(f"品质不匹配: 预期 {target_rank}，实读 {card_ranks}")

    enh = int(target.get("enhance", 0))
    has_max_flag = ("最大强化" in _compact(stats_text)) or bool(re.search(r"\bMAX\b", stats_text, re.IGNORECASE))
    if enh == 0:
        if re.search(r"\+\s*[1-9]\d?(?!\s*[%％])", stats_text) or has_max_flag:
            reasons.append("强化等级冲突: 目标为 +0 但详情卡含已强化标记")
    else:
        has_exact_enh = bool(re.search(rf"(?<!\d)\+\s*{enh}(?!\d)(?!\s*[%％])", stats_text))
        if not (has_exact_enh or (enh == 15 and has_max_flag)):
            reasons.append(f"强化等级不匹配: 未见精确 +{enh}")

    used_spans: list[tuple[int, int]] = []
    main_obj = target.get("main") or {}
    if isinstance(main_obj, dict):
        mt = str(main_obj.get("type", ""))
        mv = float(main_obj.get("value", 0) or 0)
    else:
        mt = str(main_obj)
        mv = 0.0

    # 首行主属性隔离：属性段第 0 项必须匹配目标主属性类型与数值，绝不与下方副词条互串
    main_variants = _STAT_OCR_VARIANTS.get(mt, (ge.STAT_ZH.get(mt, mt),))
    expected_is_pct = mt in _PCT_STATS
    if not pairs:
        reasons.append(f"主属性不匹配: 预期 {ge.STAT_ZH.get(mt, mt)}" + (f" {int(round(mv))}" if mv > 0 else ""))
    else:
        first = pairs[0]
        if (first["label"] not in main_variants) or (bool(first["is_pct"]) != expected_is_pct):
            suf = "%" if first["is_pct"] else ""
            reasons.append(
                f"主属性类型不匹配: 预期 {ge.STAT_ZH.get(mt, mt)}({mt})，首行实读 {first['label']} {first['value']}{suf}"
            )
        elif not _main_stat_value_matches(enhance=enh, target_val=mv if mv > 0 else None, actual_val=int(first["value"])):
            suf = "%" if first["is_pct"] else ""
            reasons.append(
                f"主属性不匹配: 预期 {ge.STAT_ZH.get(mt, mt)} {int(round(mv))}，首行实读 {first['label']} {first['value']}{suf}"
            )
        else:
            used_spans.append(first["span"])

    sub_start = pairs[0]["span"][1] if pairs else 0
    sub_region = stats_text[sub_start:]
    sub_used: list[tuple[int, int]] = []
    subs = list(target.get("substats") or [])
    matched_subs = 0
    for s in subs:
        st_type = str(s.get("type", ""))
        val = float(s.get("value", 0) or 0)
        sub_span = _find_adjacent_stat_span(sub_region, st_type, val, sub_used)
        if sub_span is not None:
            sub_used.append(sub_span)
            matched_subs += 1
    if subs and matched_subs < len(subs):
        reasons.append(f"副词条不完全匹配: 命中 {matched_subs}/{len(subs)}")

    return len(reasons) == 0, reasons


def _extract_substat_sig(card: dict[str, Any], *, label: str) -> dict[str, float]:
    """提取卡片规范副词条映射 {stat_type: float_value}（用于 16 槽确定性对齐）。"""
    raw_subs = card.get("substats")
    out: dict[str, float] = {}
    if isinstance(raw_subs, dict):
        for k, v in raw_subs.items():
            st = be._normalize_stat_type(str(k))
            out[st] = round(float(v), 2)
    elif isinstance(raw_subs, (list, tuple)):
        for row in raw_subs:
            if not isinstance(row, dict):
                raise BatchSelectorSafetyError("SLOT_ALIGN_CONFLICT", f"{label} 副词条结构非法: {row}")
            st = be._normalize_stat_type(str(row.get("type") or ""))
            if row.get("value") is None:
                raise BatchSelectorSafetyError("SLOT_ALIGN_CONFLICT", f"{label} 副词条缺少数值: {row}")
            out[st] = round(float(row["value"]), 2)
    else:
        raise BatchSelectorSafetyError("SLOT_ALIGN_CONFLICT", f"{label} 缺少副词条列表")
    if not out:
        raise BatchSelectorSafetyError("SLOT_ALIGN_CONFLICT", f"{label} 副词条为空，无法对齐")
    return out


def _cards_align_compatible(sel: dict[str, Any], sel_sig: dict[str, float], obs: dict[str, Any], obs_sig: dict[str, float]) -> bool:
    if set(sel_sig.keys()) != set(obs_sig.keys()):
        return False
    for st, sv in sel_sig.items():
        if abs(sv - obs_sig[st]) > 0.01:
            return False
    if obs.get("enhance") is not None:
        if int(obs["enhance"]) != int(sel.get("enhance", 0)):
            return False
    obs_score = obs.get("official_score")
    sel_score = sel.get("official_score")
    if obs_score is not None and sel_score is not None:
        if abs(float(obs_score) - float(sel_score)) > 1.0:
            return False
    for key in ("set", "gear", "rank"):
        ov = str(obs.get(key) or "").strip()
        sv = str(sel.get(key) or "").strip()
        if ov and sv and ov != sv:
            return False
    if obs.get("level") is not None and sel.get("level") is not None:
        if int(obs["level"]) != int(sel["level"]):
            return False
    return True


def align_registry_to_batch_screen(
    selected_cards: list[dict[str, Any]],
    observed_cards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """进入批量强化 4x4 预览页后，按副词条+强化等级+可选官分做严格唯一双向匹配，重排对齐真实 slot。

    若数量不一致、存在未匹配槽位或存在重复歧义（无法唯一确定映射），一律 Fail-Closed 抛出 SLOT_ALIGN_CONFLICT。
    """
    n = len(selected_cards)
    if n == 0 and len(observed_cards) == 0:
        return []
    if len(observed_cards) != n:
        raise BatchSelectorSafetyError(
            "SLOT_ALIGN_CONFLICT",
            f"选装数({n})与 4x4 预览页实读卡片数({len(observed_cards)})不一致，已拒绝写出登记表",
            {"selected_count": n, "observed_count": len(observed_cards)},
        )

    seen_slots: set[int] = set()
    obs_list: list[tuple[int, dict[str, Any], dict[str, float]]] = []
    for idx, obs in enumerate(observed_cards):
        if not isinstance(obs, dict) or obs.get("slot") is None:
            raise BatchSelectorSafetyError("SLOT_ALIGN_CONFLICT", f"实屏卡片[{idx}]缺少 slot 字段")
        slot = int(obs["slot"])
        if not (0 <= slot < MAX_BATCH_SLOTS) or slot in seen_slots:
            raise BatchSelectorSafetyError(
                "SLOT_ALIGN_CONFLICT",
                f"实屏槽位编号非法或重复: slot={slot}",
                {"slot": slot},
            )
        seen_slots.add(slot)
        obs_sig = _extract_substat_sig(obs, label=f"实屏槽位 {slot}")
        obs_list.append((slot, obs, obs_sig))

    sel_sigs = [
        _extract_substat_sig(card, label=f"已选卡 {card.get('id', i)}")
        for i, card in enumerate(selected_cards)
    ]

    sel_adj: dict[int, set[int]] = {i: set() for i in range(n)}
    obs_adj: dict[int, set[int]] = {j: set() for j in range(n)}
    for i, sel in enumerate(selected_cards):
        for j, (_, obs, obs_sig) in enumerate(obs_list):
            if _cards_align_compatible(sel, sel_sigs[i], obs, obs_sig):
                sel_adj[i].add(j)
                obs_adj[j].add(i)

    unmatched_sel = set(range(n))
    unmatched_obs = set(range(n))
    sel_to_obs: dict[int, int] = {}

    while unmatched_sel:
        zero_sel = [i for i in sorted(unmatched_sel) if not sel_adj[i]]
        zero_obs = [j for j in sorted(unmatched_obs) if not obs_adj[j]]
        if zero_sel or zero_obs:
            miss_ids = [str(selected_cards[i].get("id", i)) for i in zero_sel]
            miss_slots = [obs_list[j][0] for j in zero_obs]
            raise BatchSelectorSafetyError(
                "SLOT_ALIGN_CONFLICT",
                f"4x4 槽位对齐失败，存在无法匹配的卡片/槽位: missing_ids={miss_ids}, unmatched_slots={miss_slots}",
                {"missing_ids": miss_ids, "unmatched_slots": miss_slots},
            )
        progressed = False
        forced_pairs: list[tuple[int, int]] = []
        for i in sorted(unmatched_sel):
            if len(sel_adj[i]) == 1:
                j = next(iter(sel_adj[i]))
                forced_pairs.append((i, j))
        for j in sorted(unmatched_obs):
            if len(obs_adj[j]) == 1:
                i = next(iter(obs_adj[j]))
                if (i, j) not in forced_pairs:
                    forced_pairs.append((i, j))
        for i, j in forced_pairs:
            if i not in unmatched_sel or j not in unmatched_obs:
                continue
            if j not in sel_adj[i]:
                raise BatchSelectorSafetyError(
                    "SLOT_ALIGN_CONFLICT",
                    f"4x4 槽位唯一配对冲突: card={selected_cards[i].get('id', i)}, slot={obs_list[j][0]}",
                )
            sel_to_obs[i] = j
            unmatched_sel.remove(i)
            unmatched_obs.remove(j)
            for other_j in list(sel_adj[i]):
                obs_adj[other_j].discard(i)
            for other_i in list(obs_adj[j]):
                sel_adj[other_i].discard(j)
            sel_adj[i].clear()
            obs_adj[j].clear()
            progressed = True
        if not progressed:
            ambig_ids = [str(selected_cards[i].get("id", i)) for i in sorted(unmatched_sel)]
            ambig_slots = [obs_list[j][0] for j in sorted(unmatched_obs)]
            raise BatchSelectorSafetyError(
                "SLOT_ALIGN_CONFLICT",
                f"4x4 槽位存在重复或对称歧义，无法唯一对齐: ids={ambig_ids}, slots={ambig_slots}",
                {"ambiguous_ids": ambig_ids, "ambiguous_slots": ambig_slots},
            )

    aligned: list[dict[str, Any]] = []
    for i, j in sorted(sel_to_obs.items(), key=lambda pair: obs_list[pair[1]][0]):
        slot, _, _ = obs_list[j]
        updated = dict(selected_cards[i])
        updated["slot"] = slot
        aligned.append(be.normalize_registry_entry(updated))
    return aligned


class BatchSelectorDriver(Protocol):
    """实机批量选装驱动协议（支持离线 FakeDriver 测试）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ...

    def read_detail_card_text(self) -> str:
        ...


class AdbBatchSelectorDriver:
    """复用 e7_fast_driver（nemu_ipc 截屏 + NemuIpcInput 原生触控 + 双阶段帧差等待 + 分级 OCR）的实机批量选装驱动。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        rotate_touch: str | bool = "auto",
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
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
        self._ocr_fn = ocr_fn
        self._capturer = capturer
        self._touch_input = touch_input
        self._ocr_engine = ocr_engine
        self._frame_path = ""
        self._bgr_cache: Any = None
        self._rgb_cache: list[list[tuple[int, int, int]]] | None = None
        self._gray_cache: list[list[int]] | None = None
        self._frame_seq = 0

    def _get_capturer(self) -> fd.FastScreenCapture:
        if self._capturer is None:
            self._capturer = fd.FastScreenCapture(
                adb=self.adb,
                serial=self.serial,
                nemu_folder=self.nemu_folder,
                nemu_instance_id=self.nemu_instance_id,
                out_dir=self.out_dir,
                fallback_name="select_batch_fallback.png",
            )
        return self._capturer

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

    def _get_fast_ocr(self) -> fd.FastOcrEngine:
        return self._ocr_engine if self._ocr_engine is not None else fd.get_shared_fast_ocr()

    def _ensure_rgb_gray_caches(self) -> None:
        if self._rgb_cache is not None and self._gray_cache is not None:
            return
        if self._bgr_cache is not None and fd.np is not None and isinstance(self._bgr_cache, fd.np.ndarray):
            arr = self._bgr_cache
            rgb_arr = arr[:, :, ::-1]
            self._rgb_cache = [[(int(px[0]), int(px[1]), int(px[2])) for px in row] for row in rgb_arr.tolist()]
            gray_arr = (
                0.114 * arr[:, :, 0].astype(fd.np.float32)
                + 0.587 * arr[:, :, 1].astype(fd.np.float32)
                + 0.299 * arr[:, :, 2].astype(fd.np.float32)
            ).round().astype(fd.np.uint8)
            self._gray_cache = gray_arr.tolist()
            return
        if self._frame_path and os.path.isfile(self._frame_path):
            rgb = be.decode_png_rgb(self._frame_path)
            self._rgb_cache = rgb
            self._gray_cache = [
                [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
                for row in rgb
            ]

    def verify_environment(self) -> None:
        if not self.serial:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def _snap_bgr_raw(self) -> Any:
        frame = self._get_capturer().snap()
        if frame is not None:
            w, h = fd.frame_size(frame)
            if (w, h) != ac.EXPECTED_RESOLUTION:
                raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
            self._frame_seq += 1
            self._bgr_cache = frame
            self._rgb_cache = None
            self._gray_cache = None
            self._frame_path = f"nemu_ram_{self._frame_seq:04d}"
            return frame
        return None

    def refresh_frame(self) -> str:
        if self._ocr_fn is None:
            bgr = self._snap_bgr_raw()
            if bgr is not None:
                return self._frame_path
        os.makedirs(self.out_dir, exist_ok=True)
        self._frame_seq += 1
        shot = os.path.join(self.out_dir, f"select_batch_{self._frame_seq:04d}.png")
        shot_path, _ = ac.capture_screen(self.adb, self.serial, shot)
        rgb = be.decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._rgb_cache = rgb
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        try:
            self._bgr_cache = fd.load_bgr_from_file(shot_path)
        except Exception:
            self._bgr_cache = None
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_touch_input().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 350,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self._get_touch_input().swipe((int(x1), int(y1)), (int(x2), int(y2)), duration_ms=int(duration_ms), wait_s=wait_s)

    def wait_for_ui_change(
        self,
        roi: tuple[int, int, int, int] | None,
        baseline: Any,
        *,
        timeout_s: float = 1.2,
        diff_threshold: float = 6.0,
        min_wait_s: float = 0.04,
    ) -> bool:
        """双阶段动态帧差等待（变化确认 + 稳定帧确认），更新 _bgr_cache 并防止读到过渡半帧。

        当注入了基于落盘路径的 _ocr_fn 时，始终走落盘 refresh_frame 路径，绝不覆写 _frame_path 为内存伪路径。
        """
        if self._ocr_fn is not None:
            def _disk_snap() -> Any:
                self.refresh_frame()
                return self._bgr_cache

            if baseline is None:
                self.refresh_frame()
                return True
            changed, _ = fd.wait_for_frame_change(
                _disk_snap,
                roi,
                baseline,
                timeout_s=timeout_s,
                poll_s=0.05,
                diff_threshold=diff_threshold,
                min_wait_s=min_wait_s,
                settle_threshold=1.5,
                settle_poll_s=0.05,
                settle_frames=1,
            )
            return changed
        if baseline is None:
            self.refresh_frame()
            return True
        changed, latest = fd.wait_for_frame_change(
            self._snap_bgr_raw,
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

    def _ocr_roi(self, roi: tuple[int, int, int, int], *, scale: int = 1) -> str:
        if not self._frame_path and self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._bgr_cache is not None:
            try:
                fast_ocr = self._get_fast_ocr()
                return str(fast_ocr.ocr_full(self._bgr_cache, roi, scale=scale) or "").strip()
            except (ImportError, RuntimeError):
                pass
        self._ensure_rgb_gray_caches()
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def read_detail_card_quick_probe(self) -> dict[str, str]:
        """两段式核验第一段（~14-27ms）：单行快读右侧详情卡头栏 + 官分（与 detail_card_roi 对齐）。"""
        if self._bgr_cache is None:
            self.refresh_frame()
        if self._bgr_cache is not None and self._ocr_fn is None:
            try:
                return self._get_fast_ocr().read_card_quick_probe(
                    self._bgr_cache,
                    header_roi=BATCH_SELECT_COORDS["detail_card_header_roi"],
                    score_roi=BATCH_SELECT_COORDS["detail_card_score_roi"],
                )
            except (ImportError, RuntimeError, ValueError, OSError):
                pass
        return {"header": "", "score": ""}

    def read_detail_card_tight_text(self) -> str:
        """固定行微裁 15 框批读（热态 ~150ms、NFKC 零丢字），异常或不可用时回退完整详情卡。"""
        if self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()
        if self._bgr_cache is not None and self._ocr_fn is None:
            try:
                text = str(
                    self._get_fast_ocr().read_right_card_structured(self._bgr_cache)
                    or ""
                ).strip()
                if text:
                    return text
            except (ImportError, RuntimeError, ValueError, KeyError, OSError):
                pass
        return self.read_detail_card_text()

    def read_detail_card_text(self) -> str:
        return self._ocr_roi(BATCH_SELECT_COORDS["detail_card_roi"], scale=2)

    def read_empty_selection_text(self) -> str:
        """0 选中态核验：快速读取右侧 (830,120,1275,715) 是否显示「未选择道具。」。"""
        if not self._frame_path and self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()
        roi = BATCH_SELECT_COORDS["empty_selection_roi"]
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._bgr_cache is not None:
            try:
                fast_ocr = self._get_fast_ocr()
                line_fn = getattr(fast_ocr, "ocr_line", None)
                if callable(line_fn):
                    txt = str(line_fn(self._bgr_cache, roi) or "").strip()
                    if is_empty_selection_hint(txt):
                        return txt
                return str(fast_ocr.ocr_full(self._bgr_cache, roi, scale=1) or "").strip()
            except (ImportError, RuntimeError):
                pass
        return self._ocr_roi(roi, scale=1)

    def read_filter_popup_text(self) -> str:
        return self._ocr_roi(BATCH_SELECT_COORDS["filter_popup_guard_roi"], scale=1)

    def read_enter_batch_btn_text(self) -> str:
        """优先轻量 ocr_line(13ms) 读右下角「批量强化 (N)」按钮数字；仅明确含括号数字才短路，否则交 ocr_full 复核。"""
        if not self._frame_path and self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()
        roi = BATCH_SELECT_COORDS["enter_batch_btn_roi"]
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._bgr_cache is not None:
            try:
                fast_ocr = self._get_fast_ocr()
                line_fn = getattr(fast_ocr, "ocr_line", None)
                if callable(line_fn):
                    line_txt = str(line_fn(self._bgr_cache, roi) or "").strip()
                    if _BATCH_COUNT_RE.search(line_txt):
                        return line_txt
                return str(fast_ocr.ocr_full(self._bgr_cache, roi, scale=2) or "").strip()
            except (ImportError, RuntimeError):
                pass
        self._ensure_rgb_gray_caches()
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
        """单帧 4x4 详细网格预筛：提取 16 格左上边框红/紫颜色、图标区亮度与左下官分（0 点击、0 详情卡 OCR）。"""
        if self._bgr_cache is None and (self._rgb_cache is None or self._gray_cache is None):
            self.refresh_frame()
        fast_ocr = None
        if self._ocr_fn is None and self._bgr_cache is not None:
            try:
                fast_ocr = self._get_fast_ocr()
            except (ImportError, RuntimeError, ValueError, OSError):
                fast_ocr = None
        return prescan_detail_grid_from_frame(
            self._bgr_cache,
            rgb_cache=self._rgb_cache,
            gray_cache=self._gray_cache,
            include_score_ocr=True,
            ocr_engine=fast_ocr,
            ocr_fn=self._ocr_fn,
            frame_path=self._frame_path,
        )

    def read_batch_screen_cards(self, expected_count: int) -> list[dict[str, Any]]:
        """进入批量强化 4x4 预览页后，复用 batch_enhancer 彩色 ocr_full(scale=2/3) 徽章与图标模板读取前 N 张卡。"""
        if self._bgr_cache is None and (self._gray_cache is None or self._rgb_cache is None):
            self.refresh_frame()
        self._ensure_rgb_gray_caches()
        enh_drv = be.AdbBatchEnhanceDriver(
            adb=self.adb,
            serial=self.serial,
            out_dir=self.out_dir,
            ocr_fn=self._ocr_fn,
        )
        enh_drv._frame_path = self._frame_path
        enh_drv._bgr_cache = self._bgr_cache
        enh_drv._rgb_cache = self._rgb_cache
        enh_drv._gray_cache = self._gray_cache
        templates = bf.load_stat_icons()
        observed: list[dict[str, Any]] = []
        for slot in range(min(int(expected_count), MAX_BATCH_SLOTS)):
            raw = enh_drv.read_card(slot)
            enh_raw = str(raw.get("enhance_text") or "").strip()
            enh_val: int | None = None
            try:
                if not enh_raw:
                    raise be.BatchEnhanceSafetyError("PARSE_ERROR", "empty")
                enh_val = be.parse_enhance_level(enh_raw)
            except be.BatchEnhanceSafetyError:
                # 复用 batch_enhancer 彩色 ocr_full(scale=3) 重扫兜底，避免把橙色 +4/+6 误当 +0
                retry = str(enh_drv.rescan_enhance_badge_2x(slot) or "").strip()
                if not retry:
                    enh_val = 0
                else:
                    try:
                        enh_val = be.parse_enhance_level(retry)
                    except be.BatchEnhanceSafetyError as exc:
                        raise BatchSelectorSafetyError(
                            "SLOT_ALIGN_CONFLICT",
                            f"4x4 槽位 {slot} 强化徽章 3x 重扫仍无法解析: '{retry}'",
                            {"slot": slot, "raw": enh_raw, "retry": retry},
                        ) from exc
            score_val: float | None = None
            score_raw = str(raw.get("score_text") or "").strip()
            if score_raw:
                try:
                    score_val = be.parse_official_score(score_raw)
                except be.BatchEnhanceSafetyError:
                    score_val = None
            subs: list[dict[str, Any]] = []
            for row in raw.get("sub_rows") or ():
                txt = str(row.get("text") or "").strip()
                if not txt:
                    continue
                icon_base, _, _ = bf.match_stat_icon(
                    row["icon_roi"],
                    templates,
                    min_score=be.MIN_ICON_SCORE_FLOOR,
                    min_margin=be.MIN_ICON_MARGIN_FLOOR,
                )
                if icon_base == "UNKNOWN":
                    raise BatchSelectorSafetyError(
                        "SLOT_ALIGN_CONFLICT",
                        f"4x4 槽位 {slot} 第 {int(row.get('row_index', 0)) + 1} 行属性图标识别失败",
                    )
                try:
                    parsed = be.parse_substat_line(txt)
                except be.BatchEnhanceSafetyError:
                    retry_txt = enh_drv.rescan_substat_row_2x(slot, int(row.get("row_index", 0)))
                    parsed = be.parse_substat_line(retry_txt)
                    txt = retry_txt
                st = bf.resolve_stat_type(icon_base, txt)
                if st == "UNKNOWN":
                    raise BatchSelectorSafetyError(
                        "SLOT_ALIGN_CONFLICT",
                        f"4x4 槽位 {slot} 属性图标 '{icon_base}' 与文本 '{txt}' 无法映射",
                    )
                subs.append({"type": st, "value": float(parsed["value"])})
            observed.append({
                "slot": slot,
                "enhance": enh_val,
                "official_score": score_val,
                "substats": subs,
            })
        return observed

    def close(self) -> None:
        if self._touch_input is not None:
            self._touch_input.close()
            self._touch_input = None


def _default_detail_grid_cells() -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for row in bf.DETAIL_GRID["row_y"]:
        cy = int(row["main"]) + 28
        for cx in bf.DETAIL_GRID["card_x"]:
            cells.append((int(cx), cy))
    return cells


class BatchSelectorStateMachine:
    """实机五元组核验选装状态机（支持跨筛选分组直达、单帧预筛、单调计数防误反选与 16 槽自动对齐）。"""

    def __init__(
        self,
        plan: dict[str, Any],
        driver: BatchSelectorDriver | None = None,
        *,
        dry_run: bool = True,
        enter_batch: bool = False,
        use_filter: bool = False,
        sort_by: str = "obtained",
        max_grid_pages: int = 2,
        panel_wait_s: float = DEFAULT_PANEL_WAIT_S,
        probe_wait_s: float = DEFAULT_PROBE_WAIT_S,
        enable_grid_prescan: bool = True,
        prescan_es_tolerance: float = DEFAULT_PRESCAN_ES_TOLERANCE,
        auto_pre_clear: bool = True,
        inventory_items: Iterable[dict[str, Any]] | None = None,
        out_registry: str = "",
        wave_label: str = "",
        audit_log: str = "",
        out_dir: str = "",
        grid_cells: list[tuple[int, int]] | None = None,
    ) -> None:
        if sort_by not in SUPPORTED_SORT_MODES:
            raise BatchSelectorSafetyError(
                "CONFIG_ERROR",
                f"不支持的排序方式 sort_by={sort_by}，仅支持 {SUPPORTED_SORT_MODES}",
            )
        self.plan = plan
        self.driver = driver
        self.dry_run = bool(dry_run)
        self.enter_batch = bool(enter_batch)
        self.use_filter = bool(use_filter)
        self.sort_by = str(sort_by)
        self.max_grid_pages = max(1, int(max_grid_pages))
        self.panel_wait_s = max(0.0, float(panel_wait_s))
        self.probe_wait_s = max(0.0, float(probe_wait_s))
        self.enable_grid_prescan = bool(enable_grid_prescan)
        self.prescan_es_tolerance = max(0.0, float(prescan_es_tolerance))
        self.auto_pre_clear = bool(auto_pre_clear)
        self.inventory_items = list(inventory_items) if inventory_items is not None else None
        self.out_registry = str(out_registry or "").strip()
        self.wave_label = str(wave_label or "").strip()
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.grid_cells = list(grid_cells) if grid_cells is not None else _default_detail_grid_cells()
        self.selected_cards: list[dict[str, Any]] = []
        self.rejected_cells: list[dict[str, Any]] = []
        self.slot_aligned: bool = False
        self.prescan_skipped_cells: int = 0
        self.quick_rejected_cells: int = 0
        self.pre_cleared_count: int = 0
        self.last_audit_files: tuple[str, str] | None = None
        self._started_mono: float | None = None
        self._es_by_id: dict[str, float] = {}
        for row in self.plan.get("plan_rows") or ():
            if isinstance(row, dict) and row.get("id") is not None and row.get("es") is not None:
                self._es_by_id[str(row["id"])] = float(row["es"])

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = DEFAULT_PANEL_WAIT_S, label: str = "") -> None:
        if self.dry_run:
            raise BatchSelectorSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下严禁发送点击: xy={xy}, label={label}",
                {"xy": xy, "label": label},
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
        """点击后优先走双阶段帧变化+稳定帧等待（流畅秒过、卡顿自动等渲染完毕）；无 BGR 帧时安全回退常规等待+刷帧。"""
        assert self.driver is not None
        wait_fn = getattr(self.driver, "wait_for_ui_change", None)
        baseline = getattr(self.driver, "_bgr_cache", None)
        if callable(wait_fn) and baseline is not None:
            self._safe_tap(xy, wait_s=0.0, label=label)
            wait_fn(roi, baseline, timeout_s=timeout_s)
            return
        self._safe_tap(xy, wait_s=fallback_wait_s, label=label)
        self.driver.refresh_frame()

    def _ensure_filter_popup(self, want_open: bool, *, xy: tuple[int, int], wait_s: float, label: str) -> None:
        assert self.driver is not None
        read_popup = getattr(self.driver, "read_filter_popup_text", None)
        if not callable(read_popup):
            self._safe_tap(xy, wait_s=wait_s, label=label)
            return
        self.driver.refresh_frame()
        cur_open = is_filter_popup_open(str(read_popup() or ""))
        if cur_open == want_open:
            return
        self._tap_and_wait_roi(
            xy,
            roi=BATCH_SELECT_COORDS["filter_popup_guard_roi"],
            fallback_wait_s=wait_s,
            label=label,
            timeout_s=1.2,
        )

    def _execute_filter_steps(self, steps: list[dict[str, Any]]) -> None:
        for step in steps:
            action = str(step.get("action", "tap"))
            xy = tuple(step["xy"])
            wait_s = float(step.get("wait_s", self.panel_wait_s))
            label = str(step.get("label", ""))
            if action == "ensure_filter_open":
                self._ensure_filter_popup(True, xy=xy, wait_s=wait_s, label=label)
            elif action == "ensure_filter_closed":
                self._ensure_filter_popup(False, xy=xy, wait_s=wait_s, label=label)
            else:
                self._safe_tap(xy, wait_s=wait_s, label=label)

    def _read_empty_selection_panel_text(self) -> str:
        assert self.driver is not None
        read_empty = getattr(self.driver, "read_empty_selection_text", None)
        if callable(read_empty):
            return str(read_empty() or "").strip()
        read_detail = getattr(self.driver, "read_detail_card_text", None)
        if callable(read_detail):
            return str(read_detail() or "").strip()
        return ""

    def _read_selected_count(self) -> int | None:
        assert self.driver is not None
        read_btn = getattr(self.driver, "read_enter_batch_btn_text", None)
        if not callable(read_btn):
            return None
        raw_btn = str(read_btn() or "").strip()
        parsed = parse_batch_selected_count(raw_btn)
        if parsed is not None:
            return parsed
        # Origin 8.8 实机铁证：0 选中态时右下角「批量强化 (N)」按钮完全隐藏（OCR 为空），
        # 同时右侧整区显示「未选择道具。」；仅在此双条件满足时判 0，双空或非空错码一律 Fail-Closed 返回 None。
        if not raw_btn:
            right_txt = self._read_empty_selection_panel_text()
            if is_empty_selection_hint(right_txt):
                return 0
        return None

    def _read_selected_count_strict(self, *, stage: str) -> int:
        """读取已选计数；遇 None 时重刷重读 1 次，仍失败则 Fail-Closed 抛异常绝不盲点。"""
        assert self.driver is not None
        val = self._read_selected_count()
        if val is None:
            self.driver.refresh_frame()
            val = self._read_selected_count()
        if val is None:
            raise BatchSelectorSafetyError(
                "SELECTION_COUNT_UNREADABLE",
                f"{stage} 无法解析右下角「批量强化 (N)」已选计数（重刷重读 1 次仍失败），已安全熔断",
                {"stage": stage},
            )
        return val

    def _ensure_clean_selection_start(self) -> None:
        """FLT-23810f06869c 根治：开选前检测右下角残留已选装，非 0 时自动点击清空并回读确认归 0。"""
        if not self.auto_pre_clear:
            return
        assert self.driver is not None
        if not callable(getattr(self.driver, "read_enter_batch_btn_text", None)):
            return
        self.driver.refresh_frame()
        cur = self._read_selected_count_strict(stage="pre_clear_check")
        if cur <= 0:
            return
        initial = cur
        remaining = cur
        for attempt in range(2):
            self._safe_tap(
                BATCH_SELECT_COORDS["clear_btn"],
                wait_s=0.4,
                label=f"pre_clear_selection:{attempt}",
            )
            self.driver.refresh_frame()
            remaining = self._read_selected_count_strict(stage=f"pre_clear_verify:{attempt}")
            if remaining == 0:
                self.pre_cleared_count = initial
                return
        raise BatchSelectorSafetyError(
            "PRE_CLEAR_FAILED",
            f"启动前清空残留已选装失败（原 {initial} 件，清空重试后仍残留 {remaining} 件），已安全熔断",
            {"initial": initial, "remaining": remaining},
        )

    def _resolve_page_cell_order(self, target: dict[str, Any] | None) -> tuple[list[int], list[int]]:
        """若驱动支持单帧 4x4 预筛且已开启，优先返回高优候选格与回退非空格；否则返回全格顺序。"""
        all_indices = list(range(len(self.grid_cells)))
        if not self.enable_grid_prescan or target is None:
            return all_indices, []
        assert self.driver is not None
        prescan_fn = getattr(self.driver, "prescan_detail_grid_cells", None)
        if not callable(prescan_fn):
            return all_indices, []
        self.driver.refresh_frame()
        summaries = [
            s for s in prescan_fn()
            if isinstance(s, dict) and 0 <= int(s.get("cell_index", -1)) < len(self.grid_cells)
        ]
        if not summaries:
            return all_indices, []
        tid = str(target.get("id") or "")
        target_es = self._es_by_id.get(tid)
        priority, fallback = prefilter_detail_grid_candidates(
            target,
            summaries,
            target_es=target_es,
            es_tolerance=self.prescan_es_tolerance,
        )
        if not priority and not fallback:
            return all_indices, []
        return priority, fallback

    def _deselect_cell_verified(
        self,
        cell_idx: int,
        xy: tuple[int, int],
        *,
        count_before: int | None,
        count_increased: bool,
        label: str,
    ) -> None:
        """取消勾选错装并严查选中计数回落至 count_before（防 UI 防抖吞点击，吞掉则重试 1 次，仍失败 Fail-Closed）。"""
        assert self.driver is not None
        if not count_increased:
            self._safe_tap(xy, wait_s=self.probe_wait_s, label=label)
            return
        assert count_before is not None
        last_count = count_before + 1
        for attempt in range(2):
            tap_lbl = label if attempt == 0 else f"{label}_retry"
            self._tap_and_wait_roi(
                xy,
                roi=BATCH_SELECT_COORDS["empty_selection_roi"],
                fallback_wait_s=self.probe_wait_s,
                label=tap_lbl,
                timeout_s=1.2,
            )
            last_count = self._read_selected_count_strict(stage=f"deselect:{cell_idx}:{attempt}")
            if last_count == count_before:
                return
        raise BatchSelectorSafetyError(
            "DESELECT_VERIFY_FAILED",
            f"错装反选后计数未回落：预期 {count_before}，实读 {last_count}",
            {"expected": count_before, "actual": last_count, "xy": list(xy)},
        )

    def _quick_probe_matches_any(self, candidates: list[dict[str, Any]]) -> tuple[bool, list[str]]:
        """两段式核验第一段（14ms 单行头栏+官分 ±4 容差）：全候选明确不符才快拒；缺读/模糊一律放行至完整核验。"""
        assert self.driver is not None
        quick_fn = getattr(self.driver, "read_detail_card_quick_probe", None)
        if not callable(quick_fn):
            return True, []
        probe = quick_fn()
        if not isinstance(probe, dict):
            return True, []
        hdr = str(probe.get("header") or "")
        sc = str(probe.get("score") or "")
        reasons: list[str] = []
        for cand in candidates:
            cid = str(cand.get("id") or "")
            cand_with_es = cand
            if cand.get("es") is None and cid in self._es_by_id:
                cand_with_es = {**cand, "es": self._es_by_id[cid]}
            ok, reason = fd.quick_check_card_header_score(
                cand_with_es,
                hdr,
                sc,
                score_tolerance=DEFAULT_QUICK_SCORE_TOLERANCE,
            )
            if ok:
                return True, []
            reasons.append(reason)
        return False, reasons

    def _read_detail_card_for_verify(self, candidates: list[dict[str, Any]]) -> tuple[str, int | None, list[str]]:
        """两段式核验第二段：优先收紧属性区 scale=2，任意失配统一回退全卡 scale=2 复核一次再判拒。"""
        assert self.driver is not None
        tight_fn = getattr(self.driver, "read_detail_card_tight_text", None)
        if callable(tight_fn):
            tight_text = str(tight_fn() or "")
            for idx, cand in enumerate(candidates):
                ok, _ = verify_quintuple_match(cand, tight_text)
                if ok:
                    return tight_text, idx, []
        full_text = str(self.driver.read_detail_card_text() or "")
        matched_idx: int | None = None
        last_reasons: list[str] = []
        for idx, cand in enumerate(candidates):
            ok, reasons = verify_quintuple_match(cand, full_text)
            if ok:
                matched_idx = idx
                break
            last_reasons = reasons
        return full_text, matched_idx, last_reasons

    def _probe_cell(
        self,
        cell_idx: int,
        xy: tuple[int, int],
        candidates: list[dict[str, Any]],
        prev_detail_compact: str | None,
    ) -> tuple[int | None, str | None]:
        assert self.driver is not None
        has_count_guard = callable(getattr(self.driver, "read_enter_batch_btn_text", None))
        count_before: int | None = None
        if has_count_guard:
            count_before = self._read_selected_count_strict(stage=f"probe_before:{cell_idx}")

        self._tap_and_wait_roi(
            xy,
            roi=BATCH_SELECT_COORDS["detail_card_roi"],
            fallback_wait_s=self.probe_wait_s,
            label=f"probe_cell:{cell_idx}",
            timeout_s=1.2,
        )
        count_after: int | None = None
        if has_count_guard:
            assert count_before is not None
            count_after = self._read_selected_count_strict(stage=f"probe_after:{cell_idx}")
            delta = count_after - count_before
            if abs(delta) > 1:
                # 物理不可能跳变（单点仅可能 -1 / 0 / +1）：重刷重读 1 次，仍异常 Fail-Closed 熔断
                self.driver.refresh_frame()
                count_after = self._read_selected_count_strict(stage=f"probe_after_retry:{cell_idx}")
                delta = count_after - count_before
                if abs(delta) > 1:
                    raise BatchSelectorSafetyError(
                        "SELECTION_COUNT_ANOMALY",
                        f"单格探测计数发生物理不可能跳变：{count_before} -> {count_after} (delta={delta})",
                        {"cell_index": cell_idx, "before": count_before, "after": count_after},
                    )
            if delta == -1:
                # 精确单格误反选：立刻补点恢复并严格校验恢复回 count_before
                self._tap_and_wait_roi(
                    xy,
                    roi=BATCH_SELECT_COORDS["empty_selection_roi"],
                    fallback_wait_s=self.probe_wait_s,
                    label=f"reselect_already_picked:{cell_idx}",
                    timeout_s=1.2,
                )
                count_restored = self._read_selected_count_strict(stage=f"restore:{cell_idx}")
                if count_restored != count_before:
                    raise BatchSelectorSafetyError(
                        "SELECTION_COUNT_REGRESSION",
                        f"已选数量从 {count_before} 跌落至 {count_after} 且补点后实读 {count_restored}",
                        {"before": count_before, "after": count_after, "restored": count_restored},
                    )
                self.rejected_cells.append({
                    "cell_index": cell_idx,
                    "xy": list(xy),
                    "reasons": ["已勾选装备防误反选自动恢复"],
                })
                return None, prev_detail_compact
            if delta == 0:
                self.rejected_cells.append({
                    "cell_index": cell_idx,
                    "xy": list(xy),
                    "reasons": ["空槽位或不可选格子（已选计数未增加）"],
                })
                return None, prev_detail_compact

        count_increased = count_before is not None and count_after is not None and (count_after - count_before) == 1

        # 两段式核验第一段：14ms 官分(±4容差)+头栏快拒，命中全部不符直接反选跳过，省去 90% 重 OCR
        quick_ok, quick_reasons = self._quick_probe_matches_any(candidates)
        if not quick_ok:
            self.quick_rejected_cells += 1
            self._deselect_cell_verified(
                cell_idx,
                xy,
                count_before=count_before,
                count_increased=count_increased,
                label=f"deselect_mismatch:{cell_idx}",
            )
            self.rejected_cells.append({
                "cell_index": cell_idx,
                "xy": list(xy),
                "reasons": quick_reasons,
            })
            return None, prev_detail_compact

        detail_text, matched_idx, last_reasons = self._read_detail_card_for_verify(candidates)
        cur_compact = _compact(detail_text)
        if not cur_compact or (not count_increased and prev_detail_compact is not None and cur_compact == prev_detail_compact):
            if count_increased:
                self._deselect_cell_verified(
                    cell_idx,
                    xy,
                    count_before=count_before,
                    count_increased=True,
                    label=f"deselect_empty_detail:{cell_idx}",
                )
            self.rejected_cells.append({
                "cell_index": cell_idx,
                "xy": list(xy),
                "reasons": ["空槽位或详情卡未变化（残留详情保护）"],
            })
            return None, prev_detail_compact

        if matched_idx is not None:
            return matched_idx, cur_compact

        # 严格五元组不匹配：立刻再点一次取消勾选并严查计数回落，绝不把错装带入批量强化池
        self._deselect_cell_verified(
            cell_idx,
            xy,
            count_before=count_before,
            count_increased=count_increased,
            label=f"deselect_mismatch:{cell_idx}",
        )
        self.rejected_cells.append({
            "cell_index": cell_idx,
            "xy": list(xy),
            "reasons": last_reasons,
        })
        return None, cur_compact

    def _write_registry_if_requested(self, cards: list[dict[str, Any]]) -> str:
        if not self.out_registry:
            return ""
        rdir = os.path.dirname(os.path.abspath(self.out_registry))
        if rdir:
            os.makedirs(rdir, exist_ok=True)
        payload = {"cards": cards}
        with open(self.out_registry, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return self.out_registry

    def _build_report(
        self,
        status: str,
        final_cards: list[dict[str, Any]],
        *,
        error: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        elapsed = (
            round(max(0.0, time.monotonic() - self._started_mono), 2)
            if self._started_mono is not None
            else 0.0
        )
        rep: dict[str, Any] = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "rule_version": ge.RULE_VERSION,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": elapsed,
            "wave_label": self.wave_label,
            "mode": "dry-run" if self.dry_run else "execute",
            "status": status,
            "account_stage": self.plan.get("account_stage", "mid_late"),
            "location": self.plan.get("location", "bag"),
            "filter_mode": self.plan.get("mode", "all"),
            "use_filter": self.use_filter,
            "sort_by": self.sort_by,
            "slot_aligned": self.slot_aligned,
            "prescan_skipped_cells": self.prescan_skipped_cells,
            "quick_rejected_cells": self.quick_rejected_cells,
            "pre_cleared_count": self.pre_cleared_count,
            "pool_scanned": self.plan.get("pool_scanned", 0),
            "eligible_total": self.plan.get("eligible_total", 0),
            "excluded_low_value": self.plan.get("excluded_low_value", 0),
            "warnings": list(self.plan.get("warnings") or []),
            "selected_count": len(final_cards),
            "rejected_count": len(self.rejected_cells),
            "out_registry": self.out_registry,
            "cards": final_cards,
            "plan_rows": self.plan.get("plan_rows", []),
            "rejected_cells": list(self.rejected_cells),
        }
        if error is not None:
            rep["error"] = dict(error)
        return rep

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        paths = be.resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_selector_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def run(self) -> dict[str, Any]:
        self._started_mono = time.monotonic()
        self.last_audit_files = None
        try:
            return self._run_inner()
        except BatchSelectorSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                list(self.selected_cards),
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self.persist_audit(aborted)
            raise

    def _run_inner(self) -> dict[str, Any]:
        planned_cards = list(self.plan.get("cards") or [])
        if self.dry_run:
            self._write_registry_if_requested(planned_cards)
            rep = self._build_report("dry_run_planned", planned_cards)
            self.persist_audit(rep)
            return rep

        if self.driver is None:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 BatchSelectorDriver")
        self.driver.verify_environment()
        self._ensure_clean_selection_start()

        if self.use_filter:
            swipe_fn = getattr(self.driver, "swipe", None)
            sx1, sy1, sx2, sy2, sdur = BATCH_SELECT_COORDS["grid_swipe_down"]
            ordered_targets = group_targets_by_gear_set(planned_cards)
            # 整批开始前仅执行一次排序初始化（先切另一项再切目标项，确保严格降序且不重复翻转）
            if ordered_targets:
                self._execute_filter_steps(
                    build_batch_sort_init_plan(self.sort_by, panel_wait_s=self.panel_wait_s)
                )
            prev_gear: str | None = None
            prev_set: str | None = None
            prev_sub: str | None = None
            scrolled_down = False
            for target in ordered_targets:
                if len(self.selected_cards) >= MAX_BATCH_SLOTS:
                    break
                cur_gear = str(target.get("gear") or "").strip()
                cur_set = str(target.get("set") or "").strip()
                cur_sub = select_substat_for_filter(target, inventory_items=self.inventory_items)
                steps = build_select_filter_plan(
                    target,
                    sort_by=self.sort_by,
                    inventory_items=self.inventory_items,
                    prev_gear=None if scrolled_down else prev_gear,
                    prev_set=prev_set,
                    prev_sub=prev_sub,
                    include_view_detail=False,
                    panel_wait_s=self.panel_wait_s,
                )
                if not steps and scrolled_down:
                    slot_tabs = BATCH_SELECT_COORDS["slot_tabs"]
                    reset_xy = slot_tabs.get(cur_gear, slot_tabs["All"])
                    steps = [{
                        "action": "tap",
                        "label": f"slot_tab:{cur_gear or 'All'}",
                        "xy": reset_xy,
                        "wait_s": self.panel_wait_s,
                    }]
                if steps:
                    self._execute_filter_steps(steps)
                    scrolled_down = False
                prev_gear, prev_set, prev_sub = cur_gear, cur_set, cur_sub

                found = False
                prev_detail_compact: str | None = None
                for page in range(self.max_grid_pages):
                    priority_idx, fallback_idx = self._resolve_page_cell_order(target)
                    for scan_group in (priority_idx, fallback_idx):
                        for cell_idx in scan_group:
                            xy = self.grid_cells[cell_idx]
                            matched_idx, prev_detail_compact = self._probe_cell(
                                cell_idx,
                                xy,
                                [target],
                                prev_detail_compact,
                            )
                            if matched_idx is not None:
                                picked = dict(target)
                                picked["slot"] = len(self.selected_cards)
                                self.selected_cards.append(be.normalize_registry_entry(picked))
                                found = True
                                if scan_group is priority_idx and fallback_idx:
                                    self.prescan_skipped_cells += len(fallback_idx)
                                break
                        if found:
                            break
                    if found:
                        break
                    if page + 1 < self.max_grid_pages and callable(swipe_fn):
                        wait_fn = getattr(self.driver, "wait_for_ui_change", None)
                        baseline = getattr(self.driver, "_bgr_cache", None)
                        if baseline is None:
                            baseline = getattr(self.driver, "last_frame", None)
                        if callable(wait_fn) and baseline is not None:
                            swipe_fn(sx1, sy1, sx2, sy2, duration_ms=sdur, wait_s=0.0, label=f"grid_page:{page + 1}")
                            wait_fn(fd.END_OF_LIST_GRID_ROI, baseline, timeout_s=1.4)
                        else:
                            swipe_fn(sx1, sy1, sx2, sy2, duration_ms=sdur, wait_s=0.45, label=f"grid_page:{page + 1}")
                            if baseline is not None:
                                self.driver.refresh_frame()
                        after_frame = getattr(self.driver, "_bgr_cache", None)
                        if after_frame is None:
                            after_frame = getattr(self.driver, "last_frame", None)
                        if fd.is_grid_swipe_at_end(baseline, after_frame):
                            break
                        scrolled_down = True
            # 仅在循环正常结束时复位筛选器与 All 页签（安全熔断时不向未知界面盲点）
            if ordered_targets:
                self._execute_filter_steps(build_select_filter_reset_plan(panel_wait_s=self.panel_wait_s))
        else:
            remaining = list(planned_cards)
            prev_detail_compact = None
            non_empty_indices = list(range(len(self.grid_cells)))
            if self.enable_grid_prescan and callable(getattr(self.driver, "prescan_detail_grid_cells", None)):
                self.driver.refresh_frame()
                raw_summaries = [
                    s for s in self.driver.prescan_detail_grid_cells()
                    if isinstance(s, dict) and 0 <= int(s.get("cell_index", -1)) < len(self.grid_cells)
                ]
                filtered_non_empty = [
                    int(s["cell_index"])
                    for s in raw_summaries
                    if not bool(s.get("empty", False)) and str(s.get("rank_color") or "") != "empty"
                ]
                if filtered_non_empty:
                    self.prescan_skipped_cells += max(0, len(self.grid_cells) - len(filtered_non_empty))
                    non_empty_indices = filtered_non_empty
            for cell_idx in non_empty_indices:
                xy = self.grid_cells[cell_idx]
                if not remaining or len(self.selected_cards) >= MAX_BATCH_SLOTS:
                    break
                matched_idx, prev_detail_compact = self._probe_cell(
                    cell_idx,
                    xy,
                    remaining,
                    prev_detail_compact,
                )
                if matched_idx is not None:
                    picked = dict(remaining.pop(matched_idx))
                    picked["slot"] = len(self.selected_cards)
                    self.selected_cards.append(be.normalize_registry_entry(picked))

        if self.enter_batch and self.selected_cards:
            self._safe_tap(BATCH_SELECT_COORDS["enter_batch_btn"], wait_s=0.8, label="enter_batch_enhance")
            read_batch_fn = getattr(self.driver, "read_batch_screen_cards", None)
            if callable(read_batch_fn):
                self.driver.refresh_frame()
                observed_cards = read_batch_fn(len(self.selected_cards))
                self.selected_cards = align_registry_to_batch_screen(self.selected_cards, observed_cards)
                self.slot_aligned = True

        self._write_registry_if_requested(self.selected_cards)
        rep = self._build_report("completed", self.selected_cards)
        self.persist_audit(rep)
        return rep


def format_selector_summary(report: dict[str, Any]) -> str:
    """将批量选装规划/核验结果格式化为简明中文表格。"""
    wave_seg = f" | 波次: {report['wave_label']}" if report.get("wave_label") else ""
    lines = [
        f"=== 批量强化智能选装报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 账号阶段: {report['account_stage']} | "
            f"位置: {report['location']} | 模式: {report['filter_mode']}{wave_seg}"
        ),
        (
            f"扫描池: {report['pool_scanned']} 件 | 合规候选: {report['eligible_total']} 件 | "
            f"入选: {report['selected_count']} 件 | 误触反选: {report['rejected_count']} 件"
        ),
    ]
    if report.get("out_registry"):
        lines.append(f"输出登记表: {report['out_registry']}")
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")
    lines.extend([
        "",
        "| 槽位 | 位置 | 套装·部位 | 等级/品质 | 强化 | 主属性 | 速 | 估ES | 判定 |",
        "| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ])
    rows = report.get("plan_rows") or []
    row_by_id = {str(r.get("id", "")): r for r in rows}
    for card in report.get("cards", []):
        r = row_by_id.get(str(card.get("id", "")), {})
        loc_zh = "保管箱" if r.get("location") == "vault" else "背包"
        sn = card.get("set", "")
        gr = card.get("gear", "")
        mt = (card.get("main") or {}).get("type", "")
        lines.append(
            f"| {card['slot']} | {loc_zh} | {ge.SET_ZH.get(sn, sn)}·{ge.GEAR_ZH.get(gr, gr)} | "
            f"Lv{card['level']} {card['rank']} | +{card['enhance']} | {ge.STAT_ZH.get(mt, mt)} | "
            f"{r.get('spd', 0)} | {r.get('es', 0)} | {r.get('verdict', '')} |"
        )
    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 离线规划模式，未向模拟器发送任何点击；加 --execute 才实机点选核验。")
    return "\n".join(lines)


def write_selector_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    jdir = os.path.dirname(os.path.abspath(json_path))
    if jdir:
        os.makedirs(jdir, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    if not md_path:
        stem, ext = os.path.splitext(json_path)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{json_path}.md"
    mdir = os.path.dirname(os.path.abspath(md_path))
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(format_selector_summary(report) + "\n")
    return json_path, md_path


def run_select_batch(args: Any) -> int:
    """e7_cli.py select-batch 子命令入口（默认 --dry-run 离线规划生成 registry.json）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    export_path = str(getattr(args, "export", "") or getattr(args, "json", "") or "").strip()
    if not export_path:
        export_path = os.environ.get("E7_EXPORT_JSON", "").strip()
    if not export_path:
        print("错误：必须通过 --export <fribbels.json>（或 E7_EXPORT_JSON）提供装备导出文件。", file=sys.stderr)
        return 2
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    out_registry = str(getattr(args, "out_registry", "") or "").strip()
    sm: BatchSelectorStateMachine | None = None
    t0 = time.monotonic()
    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        plan = select_batch_candidates(
            export_path,
            location=str(getattr(args, "location", "bag") or "bag"),
            sets=str(getattr(args, "sets", "") or ""),
            ids=str(getattr(args, "ids", "") or ""),
            ids_file=str(getattr(args, "ids_file", "") or ""),
            min_level=int(getattr(args, "min_level", 85)),
            max_enhance=int(getattr(args, "max_enhance", 14)),
            mode=str(getattr(args, "mode", "all") or "all"),
            limit=int(getattr(args, "limit", MAX_BATCH_SLOTS)),
            include_yellow=bool(getattr(args, "include_yellow", False)),
            stage=str(getattr(args, "stage", "") or ""),
            rules=rules,
        )
        driver: BatchSelectorDriver | None = None
        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbBatchSelectorDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
        sm = BatchSelectorStateMachine(
            plan,
            driver=driver,
            dry_run=dry_run,
            enter_batch=bool(getattr(args, "enter_batch", False)),
            use_filter=bool(getattr(args, "use_filter", False)),
            sort_by=str(getattr(args, "sort_by", "obtained") or "obtained"),
            out_registry=out_registry,
            wave_label=wave_label,
            audit_log=audit_log,
            out_dir=out_dir,
        )
        try:
            report = sm.run()
        finally:
            close_fn = getattr(driver, "close", None)
            if callable(close_fn):
                close_fn()
    except (
        BatchSelectorSafetyError,
        be.BatchEnhanceSafetyError,
        ValueError,
        FileNotFoundError,
        json.JSONDecodeError,
        RuntimeError,
    ) as exc:
        if sm is None or sm.last_audit_files is None:
            paths = be.resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
            if paths is not None:
                err_obj = {
                    "code": getattr(exc, "code", type(exc).__name__),
                    "message": str(exc),
                    "details": dict(getattr(exc, "details", {}) or {}),
                }
                fallback = (
                    sm._build_report("aborted", list(sm.selected_cards), error=err_obj)
                    if sm is not None
                    else {
                        "schema_version": AUDIT_SCHEMA_VERSION,
                        "rule_version": ge.RULE_VERSION,
                        "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "duration_s": round(max(0.0, time.monotonic() - t0), 2),
                        "wave_label": wave_label,
                        "mode": "dry-run" if dry_run else "execute",
                        "status": "aborted",
                        "account_stage": str(getattr(args, "stage", "") or "mid_late"),
                        "location": str(getattr(args, "location", "bag") or "bag"),
                        "filter_mode": str(getattr(args, "mode", "all") or "all"),
                        "pool_scanned": 0,
                        "eligible_total": 0,
                        "selected_count": 0,
                        "rejected_count": 0,
                        "out_registry": out_registry,
                        "cards": [],
                        "plan_rows": [],
                        "rejected_cells": [],
                        "error": err_obj,
                    }
                )
                write_selector_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_selector_summary(report))
    return 0
