#!/usr/bin/env python3
"""《第七史诗》1280x720 钢铁工坊无损重铸确定性状态机（5 重硬代码安全门禁，Fail-Closed）。"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Callable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import batch_enhancer as be
import e7_fast_driver as fd
import gear_eval as ge

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

AUDIT_SCHEMA_VERSION: str = "1.0"
MIN_REFORGED_ES_FLOOR: float = 85.0
DEFAULT_MIN_REFORGED_ES: float = 93.0
MIN_REFORGED_SPD_FLOOR: int = 12
DEFAULT_MIN_REFORGED_SPD: int = 15
DEFAULT_MIN_ESSENCE_RESERVE: int = 400
REFORGE_ESSENCE_COST: int = 200
REFORGE_GOLD_COST: int = 350000
MAX_GRID_PAGES: int = 4
DEFAULT_DONE_MAX_POLLS: int = 6
DEFAULT_DONE_POLL_INTERVAL_S: float = 0.65
SLOT_GLOW_Y_RANGE: tuple[int, int] = (172, 180)
SLOT_GLOW_HALF_WIDTH: int = 20
SLOT_GLOW_BLUE_THRESHOLD: float = 85.0
DISCRIMINATIVE_SPEED_MIN: float = 5.0
PAGE_GUARD_REQUIRED_KEYWORDS: tuple[str, ...] = ("钢铁工坊", "重铸装备")
CONFIRM_POPUP_KEYWORD: str = "只能重铸1次"
CONFIRM_POPUP_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
DONE_POPUP_KEYWORD: str = "完成重铸"

# 1280x720 国际服简体中文钢铁工坊无损重铸实机标定坐标
REFORGE_COORDS: dict[str, Any] = {
    "quick_menu": (1240, 33),
    "steel_workshop": (1190, 380),
    "reforge_tab": (50, 180),
    "hunt_tabs": {
        "wyvern": (190, 110),
        "golem": (275, 110),
        "banshee": (360, 110),
        "azimanak": (445, 110),
        "caides": (530, 110),
        "otherworld": (615, 110),
        "manifest": (700, 110),
    },
    "slot_tabs": {
        "Weapon": (950, 158),
        "Helmet": (1005, 158),
        "Armor": (1062, 158),
        "Necklace": (1120, 158),
        "Ring": (1178, 158),
        "Boots": (1235, 158),
    },
    "blank_left": (200, 300),
    "filter_btn": (1197, 107),
    "filter_set_dropdown": (630, 229),
    "filter_set_all": bf.SET_FILTER_COORDS["All"],
    "filter_set_close": (580, 183),
    "filter_main_dropdown": (630, 322),
    "filter_main_all": bf.STAT_FILTER_COORDS["All"],
    "filter_main_close": (580, 276),
    "filter_sub_dropdown": (630, 462),
    "filter_sub_all": bf.STAT_FILTER_COORDS["All"],
    "filter_sub_close": (580, 368),
    "sort_by_substat": (1054, 310),
    "sort_by_score": (1055, 445),
    "grid_xs": (950, 1040, 1130, 1220),
    "grid_ys": (230, 355),
    "grid_swipe_down": (1085, 430, 1085, 210, 350),
    "header_roi": (0, 0, 520, 90),
    "preview_roi": (240, 420, 800, 670),
    "essence_roi": (950, 570, 1220, 630),
    "gold_roi": (680, 10, 960, 50),
    "popup_roi": (300, 140, 980, 640),
    "reforge_btn": (1145, 657),
    "confirm_btn": (797, 611),
    "cancel_btn": (408, 611),
    "done_dismiss": (640, 680),
}

HUNT_ZH: dict[str, str] = {
    "wyvern": "龙讨伐",
    "golem": "木讨伐",
    "banshee": "水讨伐",
    "azimanak": "暗讨伐",
    "caides": "光讨伐",
    "otherworld": "异界精髓",
    "manifest": "转换显现石",
}

# 游戏实机重铸顶栏与确认弹窗官方简体中文精髓全称（y=110 实机逐格标定）
HUNT_ESSENCE_ZH: dict[str, str] = {
    "wyvern": "古龙心脏",
    "golem": "漆黑碎片",
    "banshee": "黄昏精髓",
    "azimanak": "根源外壳",
    "caides": "恶魔的证据",
    "otherworld": "邪念碎片",
    "manifest": "显现之石",
}

SET_TO_HUNT: dict[str, str] = {
    "SpeedSet": "wyvern",
    "CriticalSet": "wyvern",
    "HitSet": "wyvern",
    "AttackSet": "golem",
    "HealthSet": "golem",
    "DefenseSet": "golem",
    "ProtectionSet": "golem",
    "DestructionSet": "banshee",
    "LifestealSet": "banshee",
    "CounterSet": "banshee",
    "ResistSet": "banshee",
    "ImmunitySet": "azimanak",
    "UnitySet": "azimanak",
    "RageSet": "azimanak",
    "PenetrationSet": "caides",
    "RevengeSet": "caides",
    "InjurySet": "caides",
    "TorrentSet": "caides",
    "ReversalSet": "otherworld",
    "RiposteSet": "otherworld",
    "FervorSet": "otherworld",
    "WeakeningSet": "otherworld",
    "WarfareSet": "otherworld",
    "PursuitSet": "otherworld",
}

# 游戏实机重铸预览区与确认弹窗官方简体中文属性全称（严禁使用 ge.STAT_ZH 缩写）
STAT_UI_ZH: dict[str, str] = {
    "Attack": "攻击力",
    "AttackPercent": "攻击力",
    "Health": "生命值",
    "HealthPercent": "生命值",
    "Defense": "防御力",
    "DefensePercent": "防御力",
    "Speed": "速度",
    "CriticalHitChancePercent": "暴击率",
    "CriticalHitDamagePercent": "暴击伤害",
    "EffectivenessPercent": "效果命中",
    "EffectResistancePercent": "效果抗性",
}
_UI_STAT_VALUES: frozenset[str] = frozenset(STAT_UI_ZH.values())
_PCT_STATS: frozenset[str] = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})

_ESSENCE_RE = re.compile(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)")
_GOLD_RE = re.compile(r"(\d[\d,]{3,})")
_THOUSAND_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:,\d{3})*(?!\d))")
_LEVEL_ARROW_RE = re.compile(
    r"(?:Lv\.?|道具等级|装备等级)[\s|｜:：]*(?<!\d)(\d{2})(?![\d%％])"
    r"(?:[\s|｜]*(?:->|→|▶|>>?|»|[vV])[\s|｜]*|[\s|｜]+)(?:Lv\.?\s*)?(\d{2})(?![\d%％])",
    re.IGNORECASE,
)
_SCORE_ARROW_RE = re.compile(
    r"(?:装备分数|分数|ES)[\s|｜:：]*(?<!\d)(\d{2,3})(?![\d%％])"
    r"(?:[\s|｜]*(?:->|→|▶|>>?|»|[vV])[\s|｜]*|[\s|｜]+)(?<!\d)(\d{2,3})(?![\d%％])",
    re.IGNORECASE,
)
_SPD_ARROW_RE = re.compile(
    r"速度(?:\s*[（(]\s*\d\s*[)）])?[\s|｜:：]*(?<!\d)(\d{1,2})(?![\d%％])"
    r"(?:[\s|｜]*(?:->|→|▶|>>?|»|[vV])[\s|｜]*|[\s|｜]+)(?<!\d)(\d{1,2})(?![\d%％])"
)


class ReforgeSafetyError(RuntimeError):
    """钢铁工坊无损重铸安全门禁 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def validate_reforge_thresholds(min_reforged_es: float, min_reforged_spd: int) -> tuple[float, int]:
    """硬锁重铸价值准入下限，严禁 NaN/Inf/bool 或放宽至低价值垃圾装。"""
    if isinstance(min_reforged_es, bool) or isinstance(min_reforged_spd, bool):
        raise ReforgeSafetyError("THRESHOLD_VIOLATION", "重铸价值阈值禁止传入布尔值")
    try:
        es_val = float(min_reforged_es)
        spd_float = float(min_reforged_spd)
    except (TypeError, ValueError) as exc:
        raise ReforgeSafetyError("THRESHOLD_VIOLATION", f"非法重铸价值阈值: {exc}") from exc
    if not math.isfinite(es_val) or es_val < MIN_REFORGED_ES_FLOOR:
        raise ReforgeSafetyError(
            "THRESHOLD_VIOLATION",
            f"禁止放宽或传入非法重铸 ES 下限: min_reforged_es={es_val} < {MIN_REFORGED_ES_FLOOR}",
            {"min_reforged_es": str(min_reforged_es), "floor": MIN_REFORGED_ES_FLOOR},
        )
    if not math.isfinite(spd_float) or int(spd_float) < MIN_REFORGED_SPD_FLOOR:
        raise ReforgeSafetyError(
            "THRESHOLD_VIOLATION",
            f"禁止放宽或传入非法重铸速度下限: min_reforged_spd={min_reforged_spd} < {MIN_REFORGED_SPD_FLOOR}",
            {"min_reforged_spd": str(min_reforged_spd), "floor": MIN_REFORGED_SPD_FLOOR},
        )
    return es_val, int(spd_float)


def validate_essence_reserve(min_essence_reserve: Any) -> int:
    """硬锁精髓预留线为非负有限整数，严禁布尔值或负数。"""
    if isinstance(min_essence_reserve, bool):
        raise ReforgeSafetyError("THRESHOLD_VIOLATION", "精髓预留线禁止传入布尔值")
    try:
        val_f = float(min_essence_reserve)
    except (TypeError, ValueError) as exc:
        raise ReforgeSafetyError("THRESHOLD_VIOLATION", f"非法精髓预留线: {exc}") from exc
    if not math.isfinite(val_f) or int(val_f) < 0:
        raise ReforgeSafetyError("THRESHOLD_VIOLATION", f"精髓预留线不得为负或非有限值: {min_essence_reserve}")
    return int(val_f)


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_thousand_commas(text: str) -> str:
    return _THOUSAND_COMMA_RE.sub("", str(text or ""))


def _token_in_text(token: str, raw_text: str, compact_text: str) -> bool:
    """带数字与百分号边界保护的 token 匹配，杜绝 95 命中 950 或 16 命中 16%/160。"""
    tok = _strip_thousand_commas(_compact_text(token))
    if not tok:
        return False
    if not re.search(r"\d", tok):
        return tok in compact_text
    raw_norm = _strip_thousand_commas(raw_text)
    compact_norm = _strip_thousand_commas(compact_text)
    esc = re.escape(tok).replace(r"\%", r"[%％]").replace("％", r"[%％]")
    prefix = r"(?<!\d)" if tok[0].isdigit() else ""
    suffix = r"(?![\d%％])" if tok[-1].isdigit() else ""
    pat = re.compile(f"{prefix}{esc}{suffix}")
    return bool(pat.search(raw_norm) or pat.search(compact_norm))


def _stat_pair_in_text(ui_name: str, val_tok: str, raw_text: str, compact_text: str) -> bool:
    """校验「官方中文属性名 + 对应数值」在弹窗/预览文本中成对命中（兼容可选跳数括号与分隔符）。"""
    name_clean = _compact_text(ui_name)
    val_clean = _strip_thousand_commas(_compact_text(val_tok))
    if not name_clean or not val_clean:
        return False
    raw_norm = _strip_thousand_commas(raw_text)
    compact_norm = _strip_thousand_commas(compact_text)
    val_esc = re.escape(val_clean).replace(r"\%", r"[%％]").replace("％", r"[%％]")
    val_suffix = r"(?![\d%％])" if val_clean[-1].isdigit() else ""
    pat_raw = re.compile(
        f"{re.escape(name_clean)}(?:\\s*[（(]\\s*\\d\\s*[)）])?[\\s|｜:：+]*{val_esc}{val_suffix}"
    )
    pat_compact = re.compile(
        f"{re.escape(name_clean)}(?:[（(]\\d[)）])?[|｜:：+]*{val_esc}{val_suffix}"
    )
    return bool(pat_raw.search(raw_norm) or pat_compact.search(compact_norm))


def verify_reforge_page_header(text: str) -> tuple[bool, list[str]]:
    """在页守卫校验：顶栏 OCR 必须同时包含「钢铁工坊」与「重铸装备」，防跨日重置大厅/签到弹窗盲点。"""
    compact = _compact_text(text)
    missing = [kw for kw in PAGE_GUARD_REQUIRED_KEYWORDS if kw not in compact]
    return len(missing) == 0, missing


def _verify_main_and_substats(
    raw: str,
    compact: str,
    target: dict[str, Any],
) -> tuple[bool, str, bool, int, list[str], list[str]]:
    """严格校验主属性名值与全部 4/4 副属性名称及重铸前数值逐条成对命中。"""
    main_type = str(target.get("main", "") or "").strip()
    main_ui_name = STAT_UI_ZH.get(main_type, main_type if main_type in _UI_STAT_VALUES else "")
    main_val_tok = _format_ui_stat_value(main_type, target.get("main_value"))
    ok_main = bool(main_ui_name and main_val_tok) and _stat_pair_in_text(
        main_ui_name, main_val_tok, raw, compact
    )
    valid_subs = [
        s for s in (target.get("substats") or [])
        if isinstance(s, dict) and str(s.get("type", "") or "").strip()
    ]
    matched_substats: list[str] = []
    missing_substats: list[str] = []
    for sub in valid_subs:
        st = str(sub.get("type", "") or "").strip()
        sub_ui_name = STAT_UI_ZH.get(st, st if st in _UI_STAT_VALUES else "")
        sub_val_tok = _format_ui_stat_value(st, sub.get("value"))
        pair_label = f"{sub_ui_name or st}:{sub_val_tok or '?'}"
        if sub_ui_name and sub_val_tok and _stat_pair_in_text(sub_ui_name, sub_val_tok, raw, compact):
            matched_substats.append(pair_label)
        else:
            missing_substats.append(pair_label)
    ok_substats = len(valid_subs) == 4 and len(matched_substats) == 4 and len(missing_substats) == 0
    return (
        ok_main,
        f"{main_ui_name}:{main_val_tok}",
        ok_substats,
        len(valid_subs),
        matched_substats,
        missing_substats,
    )


def verify_confirm_popup(
    popup_raw: str,
    target: dict[str, Any],
    preview: dict[str, Any],
    *,
    hunt_used: str = "",
) -> dict[str, Any]:
    """最终确认弹窗严格全量核验（无 85/90 图标角标依赖）：只能重铸1次 + 200 + 精髓全称 + 禁词 + 主属 + 4/4 副属。"""
    raw = str(popup_raw or "").strip()
    compact = _compact_text(raw)

    ok_kw = CONFIRM_POPUP_KEYWORD in compact
    ok_cost = _token_in_text(str(REFORGE_ESSENCE_COST), raw, compact)
    hunt_key = str(hunt_used or target.get("hunt", "") or "").strip().lower()
    expected_essence = HUNT_ESSENCE_ZH.get(hunt_key, "")
    ok_essence_name = bool(expected_essence) and expected_essence in compact
    forbidden_hits = [kw for kw in CONFIRM_POPUP_FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0

    m_lv = _LEVEL_ARROW_RE.search(raw) or _LEVEL_ARROW_RE.search(compact)
    lv_before = int(m_lv.group(1)) if m_lv else None
    lv_after = int(m_lv.group(2)) if m_lv else None
    # 弹窗内 85/90 为极小图标角标容易 OCR 漏读，允许缺失，但若检出非法跃迁（如 88->90）仍必拦
    ok_level = (m_lv is None) or (lv_before == 85 and lv_after == 90)

    (
        ok_main,
        main_expected,
        ok_substats,
        sub_count,
        matched_substats,
        missing_substats,
    ) = _verify_main_and_substats(raw, compact, target)

    ok_tokens = all(
        _token_in_text(tok, raw, compact) for tok in (target.get("must_tokens") or [])
    )
    ok_es = (
        preview.get("es_after") is None
        or _token_in_text(str(int(round(float(preview["es_after"])))), raw, compact)
    )
    ok_spd = (
        preview.get("spd_after") is None
        or _token_in_text(str(int(preview["spd_after"])), raw, compact)
    )

    passed = (
        ok_kw
        and ok_cost
        and ok_essence_name
        and ok_no_forbidden
        and ok_level
        and ok_main
        and ok_substats
        and ok_tokens
        and ok_es
        and ok_spd
    )
    return {
        "ok": passed,
        "has_keyword": ok_kw,
        "ok_cost": ok_cost,
        "expected_essence": expected_essence,
        "ok_essence_name": ok_essence_name,
        "forbidden_hits": forbidden_hits,
        "ok_no_forbidden": ok_no_forbidden,
        "ok_level": ok_level,
        "level_before": lv_before,
        "level_after": lv_after,
        "ok_main": ok_main,
        "main_expected": main_expected,
        "ok_substats": ok_substats,
        "substats_expected_count": sub_count,
        "matched_substats": matched_substats,
        "missing_substats": missing_substats,
        "ok_tokens": ok_tokens,
        "ok_es": ok_es,
        "ok_spd": ok_spd,
        "popup_text": raw,
    }


def _format_ui_stat_value(stat_type: str, value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(fv) or fv <= 0:
        return ""
    iv = int(round(fv))
    return f"{iv}%" if stat_type in _PCT_STATS else str(iv)


def _derive_ui_must_tokens(
    *,
    main_type: str = "",
    main_value: Any = None,
    substats: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    reforged_spd: int = 0,
    reforged_es: float = 0.0,
    spd_rolls_known: bool = False,
    max_tokens: int = 4,
) -> list[str]:
    """按实机重铸预览区与确认弹窗原文推导 must_tokens（禁用缩写与套装名）。"""
    candidates: list[str] = []

    def _add(tok: str) -> None:
        clean = str(tok or "").strip()
        if clean and clean not in candidates:
            candidates.append(clean)

    main_ui = STAT_UI_ZH.get(main_type, main_type if main_type in _UI_STAT_VALUES else "")
    if main_ui:
        _add(main_ui)

    valid_subs = [s for s in substats if isinstance(s, dict) and str(s.get("type", "") or "").strip()]

    def _sub_rank(sub: dict[str, Any]) -> tuple[int, int, float]:
        st = str(sub.get("type", ""))
        val = float(sub.get("value", 0) or 0)
        rolls = int(sub.get("rolls", 0) or 0)
        is_spd = 1 if st == "Speed" and val >= 8 else 0
        norm_val = val * 2.0 if st == "Speed" else (val if st in _PCT_STATS else val / 10.0)
        return (is_spd, rolls, norm_val)

    ranked_subs = sorted(valid_subs, key=_sub_rank, reverse=True)
    spd_sub = next((s for s in ranked_subs if s.get("type") == "Speed"), None)
    if spd_sub is not None:
        spd_before_tok = _format_ui_stat_value("Speed", spd_sub.get("value"))
        if spd_before_tok:
            _add(spd_before_tok)
        cur_spd = int(round(float(spd_sub.get("value", 0) or 0)))
        if reforged_spd > cur_spd and (spd_rolls_known or spd_sub.get("rolls") is not None):
            _add(str(int(reforged_spd)))

    for sub in ranked_subs:
        if sub is spd_sub:
            continue
        val_tok = _format_ui_stat_value(str(sub.get("type", "")), sub.get("value"))
        if val_tok:
            _add(val_tok)
        if len(candidates) >= max_tokens:
            break

    if len(candidates) < max_tokens:
        for sub in ranked_subs:
            st = str(sub.get("type", ""))
            ui_name = STAT_UI_ZH.get(st, st if st in _UI_STAT_VALUES else "")
            if ui_name:
                _add(ui_name)
            if len(candidates) >= max_tokens:
                break

    if len(candidates) < max_tokens:
        main_val_tok = _format_ui_stat_value(main_type, main_value)
        if main_val_tok:
            _add(main_val_tok)

    if len(candidates) < 2 and reforged_spd > 0:
        _add(str(int(reforged_spd)))
    if len(candidates) < 2 and reforged_es > 0:
        _add(str(int(round(reforged_es))))

    return candidates[:max(2, max_tokens)]


def parse_essence_stock(text: str) -> tuple[int, int]:
    """解析钢铁工坊精髓库存（必须为 'XXXX/200'，cost != 200 严格 Fail-Closed 抛 PARSE_ERROR）。"""
    raw = str(text or "").strip()
    m = _ESSENCE_RE.search(raw)
    if not m:
        raise ReforgeSafetyError("PARSE_ERROR", f"无法解析重铸精髓库存: '{raw}'")
    avail = int(m.group(1).replace(",", ""))
    cost = int(m.group(2).replace(",", ""))
    if cost != REFORGE_ESSENCE_COST:
        raise ReforgeSafetyError(
            "PARSE_ERROR",
            f"重铸精髓消耗应为 {REFORGE_ESSENCE_COST}，实读 '{raw}' (cost={cost})，拒绝击穿预留线",
            {"raw": raw, "available": avail, "cost": cost, "expected_cost": REFORGE_ESSENCE_COST},
        )
    return avail, cost


def parse_gold_amount(text: str) -> int | None:
    """解析顶部金币余量（允许含逗号或噪声前缀，无法解析时返回 None）。"""
    raw = str(text or "").strip()
    matches = _GOLD_RE.findall(raw)
    if not matches:
        return None
    nums = [int(tok.replace(",", "")) for tok in matches]
    return max(nums) if nums else None


def parse_reforge_preview(text: str) -> dict[str, Any]:
    """解析重铸预览区文本：核对 85 -> 90 等级、重铸前后官分与速度。"""
    raw = str(text or "").strip()
    if not raw:
        raise ReforgeSafetyError("PARSE_ERROR", "重铸预览区 OCR 为空")
    compact = _compact_text(raw)
    m_lv = _LEVEL_ARROW_RE.search(raw) or _LEVEL_ARROW_RE.search(compact)
    if m_lv:
        lv_before, lv_after = int(m_lv.group(1)), int(m_lv.group(2))
    else:
        raise ReforgeSafetyError("PARSE_ERROR", f"无法从预览区确认 85->90 重铸等级: '{raw}'")
    if lv_before != 85 or lv_after != 90:
        raise ReforgeSafetyError(
            "VALUE_GATE_REJECTED",
            f"非法重铸等级跃迁 {lv_before}->{lv_after}（仅允许 85->90）",
            {"level_before": lv_before, "level_after": lv_after},
        )
    es_before: float | None = None
    es_after: float | None = None
    m_es = _SCORE_ARROW_RE.search(raw) or _SCORE_ARROW_RE.search(compact)
    if m_es:
        es_before, es_after = float(m_es.group(1)), float(m_es.group(2))
    spd_before: int | None = None
    spd_after: int | None = None
    m_spd = _SPD_ARROW_RE.search(raw) or _SPD_ARROW_RE.search(compact)
    if m_spd:
        spd_before, spd_after = int(m_spd.group(1)), int(m_spd.group(2))
    return {
        "level_before": lv_before,
        "level_after": lv_after,
        "es_before": es_before,
        "es_after": es_after,
        "spd_before": spd_before,
        "spd_after": spd_after,
        "raw_text": raw,
        "compact_text": compact,
    }


def is_manifest_gear_code(code: Any) -> bool:
    """判断装备 code 是否为炼制/转换装（以 'eal85' 或 'eal' 开头，直接归入 manifest 页签）。"""
    return str(code or "").strip().lower().startswith("eal")


def is_non_reforgeable_code(code: Any) -> bool:
    """判断装备 code 是否为不可重铸特殊唯一装（如 eus* 深渊 85 吸血套等）。"""
    return str(code or "").strip().lower().startswith("eus")


def route_hunt_by_code(code: Any, set_name: str = "") -> str | None:
    """按装备 code 前缀确定性路由精髓页签；不可重铸特殊装（eus*）返回 None，未知前缀回退 SET_TO_HUNT。"""
    c = str(code or "").strip().lower()
    if c:
        if c.startswith("eus"):
            return None
        if c.startswith("eal85") or c.startswith("eal"):
            return "manifest"
        if c.startswith("ecp6") or "_chaos" in c:
            return "otherworld"
        if c.startswith(("ecw6", "edw6")):
            return "wyvern"
        if c.startswith(("ecg6", "edg6")):
            return "golem"
        if c.startswith(("ecb6", "edb6")):
            return "banshee"
        if c.startswith(("ecq6", "edq6")):
            return "azimanak"
        if c.startswith(("ecd6", "edd6")):
            return "caides"
    sn = str(set_name or "").strip()
    if sn and sn in SET_TO_HUNT:
        return SET_TO_HUNT[sn]
    return "manifest" if sn else None


def slot_tab_blue_mean(rgb: list[list[tuple[int, int, int]]], slot_x: int) -> float:
    """计算部位图标底部蓝光条（y=172..180, x-20..x+20）的 Blue 通道均值（RGB[2] 即 BGR[0]）。"""
    h = len(rgb)
    w = len(rgb[0]) if h else 0
    if h == 0 or w == 0:
        return 0.0
    y0 = max(0, SLOT_GLOW_Y_RANGE[0])
    y1 = min(h, SLOT_GLOW_Y_RANGE[1] + 1)
    x0 = max(0, int(slot_x) - SLOT_GLOW_HALF_WIDTH)
    x1 = min(w, int(slot_x) + SLOT_GLOW_HALF_WIDTH + 1)
    if y0 >= y1 or x0 >= x1:
        return 0.0
    total_b = 0.0
    count = 0
    for y in range(y0, y1):
        row = rgb[y]
        for x in range(x0, x1):
            total_b += float(row[x][2])
            count += 1
    return total_b / count if count else 0.0


def detect_active_slot_tab(
    rgb: list[list[tuple[int, int, int]]],
    threshold: float = SLOT_GLOW_BLUE_THRESHOLD,
) -> str | None:
    """检测当前激活的部位过滤 tab（实测未激活 25-27，激活态 ~225.2；Blue 均值 > 85.0 判定激活）。"""
    best_slot: str | None = None
    best_mean = 0.0
    for slot, (sx, _) in REFORGE_COORDS["slot_tabs"].items():
        mean_b = slot_tab_blue_mean(rgb, sx)
        if mean_b > best_mean:
            best_mean = mean_b
            best_slot = slot
    return best_slot if best_mean > float(threshold) else None


def slot_tab_blue_mean_bgr(bgr: Any, slot_x: int) -> float:
    """计算内存 BGR 帧（ndarray 或 2D 列表）中部位蓝光条（y=172..180, x±20）的 Blue 通道均值（BGR[0]）。"""
    if np is not None and isinstance(bgr, np.ndarray):
        if bgr.ndim < 3 or bgr.size == 0:
            return 0.0
        h, w = int(bgr.shape[0]), int(bgr.shape[1])
        y0 = max(0, SLOT_GLOW_Y_RANGE[0])
        y1 = min(h, SLOT_GLOW_Y_RANGE[1] + 1)
        x0 = max(0, int(slot_x) - SLOT_GLOW_HALF_WIDTH)
        x1 = min(w, int(slot_x) + SLOT_GLOW_HALF_WIDTH + 1)
        if y0 >= y1 or x0 >= x1:
            return 0.0
        return float(bgr[y0:y1, x0:x1, 0].mean())
    w, h = fd.frame_size(bgr)
    if h == 0 or w == 0:
        return 0.0
    y0 = max(0, SLOT_GLOW_Y_RANGE[0])
    y1 = min(h, SLOT_GLOW_Y_RANGE[1] + 1)
    x0 = max(0, int(slot_x) - SLOT_GLOW_HALF_WIDTH)
    x1 = min(w, int(slot_x) + SLOT_GLOW_HALF_WIDTH + 1)
    if y0 >= y1 or x0 >= x1:
        return 0.0
    total_b = 0.0
    count = 0
    for y in range(y0, y1):
        row = bgr[y]
        for x in range(x0, x1):
            total_b += float(row[x][0])
            count += 1
    return total_b / count if count else 0.0


def detect_active_slot_tab_bgr(
    bgr: Any,
    threshold: float = SLOT_GLOW_BLUE_THRESHOLD,
) -> str | None:
    """基于内存 BGR 帧极速检测当前蓝光激活部位 tab。"""
    best_slot: str | None = None
    best_mean = 0.0
    for slot, (sx, _) in REFORGE_COORDS["slot_tabs"].items():
        mean_b = slot_tab_blue_mean_bgr(bgr, sx)
        if mean_b > best_mean:
            best_mean = mean_b
            best_slot = slot
    return best_slot if best_mean > float(threshold) else None


def select_discriminative_substat(target: dict[str, Any]) -> str:
    """为内置副属性筛选挑选最具区分度副词条：速度>=5 选 Speed，否则选强化跳数/数值最高副属性。"""
    substats = target.get("substats") or []
    valid_subs: list[dict[str, Any]] = []
    for sub in substats:
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type", "") or "").strip()
        if st and st != "All" and st in bf.STAT_FILTER_COORDS:
            valid_subs.append(sub)
    for sub in valid_subs:
        if sub.get("type") == "Speed" and float(sub.get("value", 0) or 0) >= DISCRIMINATIVE_SPEED_MIN:
            return "Speed"
    if not valid_subs:
        spd_before = float(target.get("spd_before", 0) or 0)
        if spd_before >= DISCRIMINATIVE_SPEED_MIN:
            return "Speed"
        return ""

    def _rank_key(sub: dict[str, Any]) -> tuple[int, float]:
        st = str(sub.get("type", ""))
        val = float(sub.get("value", 0) or 0)
        rolls = int(sub.get("rolls", 0) or 0)
        if st == "Speed":
            weighted = val * 2.0
        elif st == "CriticalHitChancePercent":
            weighted = val * 1.6
        elif st == "CriticalHitDamagePercent":
            weighted = val * 1.14
        elif st in _PCT_STATS:
            weighted = val
        else:
            weighted = val / 10.0
        return (rolls, weighted)

    best = max(valid_subs, key=_rank_key)
    return str(best.get("type", ""))


def build_reforge_filter_plan(target: dict[str, Any]) -> dict[str, Any]:
    """根据目标装备构建钢铁工坊重铸页精准筛选计划（复用 bag_finder 套装与属性坐标）。"""
    raw_set = str(target.get("set", "") or "").strip()
    raw_main = str(target.get("main", "") or "").strip()
    set_key = raw_set if raw_set in bf.SET_FILTER_COORDS and raw_set != "All" else ""
    main_key = raw_main if raw_main in bf.STAT_FILTER_COORDS and raw_main != "All" else ""
    sub_key = select_discriminative_substat(target)
    set_missing = bool(raw_set) and not set_key
    main_missing = bool(raw_main) and not main_key
    can_filter = bool(set_key or main_key or sub_key)
    fully_narrowed = can_filter and not set_missing and not main_missing
    return {
        "set_key": set_key,
        "main_key": main_key,
        "sub_key": sub_key,
        "can_filter": can_filter,
        "fully_narrowed": fully_narrowed,
    }


def _normalize_hunt(raw: str, set_name: str = "", code: str = "") -> str:
    if is_non_reforgeable_code(code):
        raise ReforgeSafetyError(
            "NON_REFORGEABLE_ITEM",
            f"装备 code='{code}' 为不可重铸特殊唯一装（eus*），严禁进入重铸清单",
            {"code": code, "set": set_name},
        )
    routed_code = route_hunt_by_code(code, "")
    if routed_code is not None:
        return routed_code
    s = str(raw or "").strip().lower()
    if s in REFORGE_COORDS["hunt_tabs"]:
        return s
    zh_rev = {v: k for k, v in HUNT_ZH.items()}
    ess_rev = {v: k for k, v in HUNT_ESSENCE_ZH.items()}
    raw_clean = str(raw or "").strip()
    if raw_clean in zh_rev:
        return zh_rev[raw_clean]
    if raw_clean in ess_rev:
        return ess_rev[raw_clean]
    if set_name and set_name in SET_TO_HUNT:
        return SET_TO_HUNT[set_name]
    raise ReforgeSafetyError("PLAN_ERROR", f"无法识别重铸精髓类别: hunt='{raw}', set='{set_name}'")


def _normalize_plan_target(entry: dict[str, Any], idx: int) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise ReforgeSafetyError("PLAN_ERROR", f"第 {idx} 项重铸计划必须为对象")
    set_raw = str(entry.get("set", "") or "").strip()
    set_name = be._normalize_set(set_raw) if set_raw else ""
    gear_raw = str(entry.get("gear", "") or entry.get("slot", "") or "").strip()
    gear = be._normalize_gear(gear_raw)
    code = str(entry.get("code", "") or "").strip()
    hunt = _normalize_hunt(str(entry.get("hunt", "") or ""), set_name, code)
    fallback_hunt = str(entry.get("fallback_hunt", "manifest") or "manifest").strip().lower()
    if fallback_hunt not in REFORGE_COORDS["hunt_tabs"]:
        fallback_hunt = "manifest"
    must_tokens = [str(t).strip() for t in (entry.get("must_tokens") or []) if str(t).strip()]
    main_raw = entry.get("main")
    if isinstance(main_raw, dict):
        main_type = str(main_raw.get("type", "") or "").strip()
        main_value = main_raw.get("value")
    else:
        main_type = str(main_raw or "").strip()
        main_value = entry.get("main_value")
    subs_list = list(entry.get("substats") or [])
    ref_spd_val = int(entry.get("reforged_spd", 0) or 0)
    ref_es_val = float(entry.get("reforged_es", 0.0) or 0.0)
    if not must_tokens:
        must_tokens = _derive_ui_must_tokens(
            main_type=main_type,
            main_value=main_value,
            substats=subs_list,
            reforged_spd=ref_spd_val,
            reforged_es=ref_es_val,
            spd_rolls_known=ref_spd_val > 0,
        )
    if len(must_tokens) < 2:
        raise ReforgeSafetyError(
            "PLAN_CONFLICT",
            f"第 {idx} 项重铸计划缺少足够特征 must_tokens（至少需 2 项，当前 {must_tokens}）",
            {"index": idx, "must_tokens": must_tokens},
        )
    return {
        "id": str(entry.get("id", f"reforge-{idx}")),
        "code": code,
        "hunt": hunt,
        "fallback_hunt": fallback_hunt,
        "set": set_name,
        "set_zh": ge.SET_ZH.get(set_name, set_name or "未知套"),
        "gear": gear,
        "gear_zh": ge.GEAR_ZH.get(gear, gear),
        "main": main_type,
        "main_value": main_value,
        "es_before": float(entry.get("es_before", 0.0) or 0.0),
        "reforged_es": float(entry.get("reforged_es", 0.0) or 0.0),
        "spd_before": int(entry.get("spd_before", 0) or 0),
        "reforged_spd": int(entry.get("reforged_spd", 0) or 0),
        "must_tokens": must_tokens,
        "substats": subs_list,
    }


def load_reforge_plan(plan_path: str) -> list[dict[str, Any]]:
    """加载并校验白名单重铸计划 JSON（支持 list、{'targets': [...]} 或 {'items': [...]}）。"""
    with open(plan_path, encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict):
        entries = raw.get("targets") if "targets" in raw else raw.get("items")
    else:
        entries = raw
    if not isinstance(entries, list) or not entries:
        raise ReforgeSafetyError("PLAN_ERROR", "重铸计划为空，请提供至少 1 件目标装备")
    return [_normalize_plan_target(e, idx) for idx, e in enumerate(entries)]


def build_reforge_plan_from_export(
    export_path: str,
    *,
    min_reforged_es: float = DEFAULT_MIN_REFORGED_ES,
    min_reforged_spd: int = DEFAULT_MIN_REFORGED_SPD,
    limit: int = 20,
    stage: str = "",
    rules: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """从 Fribbels 导出 JSON 自动生成高价值 Lv85+15 -> Lv90 无损重铸白名单计划。"""
    es_min, spd_min = validate_reforge_thresholds(min_reforged_es, min_reforged_spd)
    with open(export_path, encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("items", data) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ReforgeSafetyError("PLAN_ERROR", "导出 JSON 缺少合法 items 列表")
    rules_obj = rules if rules is not None else ge.load_gear_rules()
    if stage:
        prof = ge.AccountProfile.for_stage(stage, rules=rules_obj)
    else:
        prof = ge.AccountProfile.from_items(items, rules=rules_obj)
    rec = ge.recommend_reforge(items, profile=prof, rules=rules_obj)
    plan: list[dict[str, Any]] = []
    for idx, it in enumerate(rec):
        _, r_es, r_spd = ge.estimate_reforged_lv90(it, rules=rules_obj)
        if r_es < es_min and r_spd < spd_min:
            continue
        sn = str(it.get("set", "") or "")
        gear = str(it.get("gear", "") or "")
        if gear not in REFORGE_COORDS["slot_tabs"]:
            continue
        code = str(it.get("code", "") or "").strip()
        routed_hunt = route_hunt_by_code(code, sn)
        if routed_hunt is None:
            continue
        hunt = routed_hunt
        cur_spd = int(ge.spd_sub(it))
        cur_es = float(ge.est_ingame_es(it, rules=rules_obj))
        main_obj = it.get("main") if isinstance(it.get("main"), dict) else {}
        mt = str(main_obj.get("type", "") or "")
        mv = main_obj.get("value")
        substats_out: list[dict[str, Any]] = []
        for s in it.get("substats", ()):
            sub_entry: dict[str, Any] = {"type": s["type"], "value": s["value"]}
            if s.get("rolls") is not None:
                sub_entry["rolls"] = int(s["rolls"])
            substats_out.append(sub_entry)
        spd_rolls_known = any(s.get("type") == "Speed" and s.get("rolls") is not None for s in substats_out)
        must_tokens = _derive_ui_must_tokens(
            main_type=mt,
            main_value=mv,
            substats=substats_out,
            reforged_spd=int(r_spd),
            reforged_es=round(r_es, 1),
            spd_rolls_known=spd_rolls_known,
        )
        plan.append({
            "id": str(it.get("id", f"export-{idx}")),
            "code": code,
            "hunt": hunt,
            "fallback_hunt": "manifest",
            "set": sn,
            "set_zh": ge.SET_ZH.get(sn, sn),
            "gear": gear,
            "gear_zh": ge.GEAR_ZH.get(gear, gear),
            "main": mt,
            "main_value": mv,
            "es_before": round(cur_es, 1),
            "reforged_es": round(r_es, 1),
            "spd_before": cur_spd,
            "reforged_spd": int(r_spd),
            "must_tokens": must_tokens,
            "substats": substats_out,
        })
        if len(plan) >= max(1, int(limit)):
            break
    return plan


class ReforgeDriver(Protocol):
    """钢铁工坊无损重铸驱动协议（实机 ADB 与离线 FakeDriver 共用同一契约）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ...

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None:
        ...

    def read_header_text(self) -> str:
        ...

    def read_preview_text(self) -> str:
        ...

    def read_essence_text(self) -> str:
        ...

    def read_gold_text(self) -> str:
        ...

    def read_popup_text(self) -> str:
        ...

    def get_active_slot_tab(self) -> str | None:
        ...


class AdbReforgeDriver:
    """基于公共高速驱动 e7_fast_driver 的钢铁工坊重铸驱动（11ms 内存抓帧 + 持久 adb + 分级 OCR）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
        capturer: fd.FastScreenCapture | None = None,
        shell: fd.PersistentAdbShell | None = None,
    ) -> None:
        self.adb = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
        self.serial = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
        self.nemu_folder = fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self._ocr_fn = ocr_fn
        self._ocr = ocr_engine or fd.get_shared_fast_ocr()
        self._capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="reforge_fallback.png",
        )
        self._shell: fd.PersistentAdbShell | None = shell
        self._frame_path = ""
        self._bgr_cache: Any = None
        self._rgb_cache: list[list[tuple[int, int, int]]] | None = None
        self._gray_cache: list[list[int]] | None = None
        self._frame_seq = 0

    def _get_shell(self) -> fd.PersistentAdbShell:
        if self._shell is None:
            self._shell = fd.PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None

    def __enter__(self) -> AdbReforgeDriver:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def verify_environment(self) -> None:
        if not self.serial:
            raise ReforgeSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise ReforgeSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise ReforgeSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        self._frame_seq += 1
        bgr = self._capturer.snap()
        if bgr is not None:
            w, h = fd.frame_size(bgr)
            if (w, h) != ac.EXPECTED_RESOLUTION:
                raise ReforgeSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
            self._bgr_cache = bgr
            self._rgb_cache = None
            self._gray_cache = None
            self._frame_path = self._capturer.last_path or f"nemu_ram_{self._frame_seq:04d}"
            return self._frame_path
        shot_path = self._capturer.last_path
        if not shot_path:
            os.makedirs(self.out_dir, exist_ok=True)
            shot = os.path.join(self.out_dir, f"reforge_{self._frame_seq:04d}.png")
            shot_path, _ = ac.capture_screen(
                self.adb,
                self.serial,
                shot,
                nemu_folder=self.nemu_folder,
                instance_id=self.nemu_instance_id,
            )
        rgb = be.decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise ReforgeSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._bgr_cache = None
        self._rgb_cache = rgb
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None:
        self._get_shell().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def _ensure_frame(self) -> None:
        if self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()

    def _ocr_roi_legacy(self, roi: tuple[int, int, int, int]) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def _ocr_single_line_or_full(
        self,
        roi: tuple[int, int, int, int],
        validator: Callable[[str], bool],
    ) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None or self._bgr_cache is None:
            return self._ocr_roi_legacy(roi)
        fast_txt = self._ocr.ocr_line(self._bgr_cache, roi)
        if fast_txt and validator(fast_txt):
            return fast_txt
        full_txt = self._ocr.ocr_full(self._bgr_cache, roi)
        return full_txt or fast_txt

    def _ocr_bands_or_full(
        self,
        roi: tuple[int, int, int, int],
        validator: Callable[[list[tuple[int, int]], str], bool],
    ) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None or self._bgr_cache is None:
            return self._ocr_roi_legacy(roi)
        bands, lines = self._ocr.ocr_bands_lines(self._bgr_cache, roi)
        fast_txt = " | ".join(t for t in lines if t)
        if fast_txt and validator(bands, fast_txt):
            return fast_txt
        full_txt = self._ocr.ocr_full(self._bgr_cache, roi)
        return full_txt or fast_txt

    def read_header_text(self) -> str:
        return self._ocr_single_line_or_full(
            REFORGE_COORDS["header_roi"],
            lambda txt: verify_reforge_page_header(txt)[0],
        )

    def read_preview_text(self) -> str:
        return self._ocr_bands_or_full(
            REFORGE_COORDS["preview_roi"],
            lambda bands, txt: (
                len(bands) >= 3
                and bool(_LEVEL_ARROW_RE.search(txt))
                and bool(_SCORE_ARROW_RE.search(txt))
            ),
        )

    def read_preview_text_full(self) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None or self._bgr_cache is None:
            return self._ocr_roi_legacy(REFORGE_COORDS["preview_roi"])
        return self._ocr.ocr_full(self._bgr_cache, REFORGE_COORDS["preview_roi"])

    def read_essence_text(self) -> str:
        return self._ocr_single_line_or_full(
            REFORGE_COORDS["essence_roi"],
            lambda txt: bool(_ESSENCE_RE.search(txt)),
        )

    def read_gold_text(self) -> str:
        return self._ocr_single_line_or_full(
            REFORGE_COORDS["gold_roi"],
            lambda txt: bool(_GOLD_RE.search(txt)),
        )

    def read_popup_text(self) -> str:
        return self._ocr_bands_or_full(
            REFORGE_COORDS["popup_roi"],
            lambda bands, txt: (
                (DONE_POPUP_KEYWORD in _compact_text(txt))
                or (len(bands) >= 3 and CONFIRM_POPUP_KEYWORD in _compact_text(txt))
            ),
        )

    def read_popup_text_full(self, scale: int = 1) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None or self._bgr_cache is None:
            return self._ocr_roi_legacy(REFORGE_COORDS["popup_roi"])
        return self._ocr.ocr_full(self._bgr_cache, REFORGE_COORDS["popup_roi"], scale=scale)

    def get_active_slot_tab(self) -> str | None:
        self._ensure_frame()
        if self._bgr_cache is not None:
            return detect_active_slot_tab_bgr(self._bgr_cache)
        if self._rgb_cache is None:
            return None
        return detect_active_slot_tab(self._rgb_cache)


class ReforgeStateMachine:
    """钢铁工坊无损重铸 5 重门禁状态机（默认 dry_run=True，0 不可逆点击）。"""

    def __init__(
        self,
        targets: list[dict[str, Any]],
        driver: ReforgeDriver | None = None,
        *,
        min_reforged_es: float = DEFAULT_MIN_REFORGED_ES,
        min_reforged_spd: int = DEFAULT_MIN_REFORGED_SPD,
        min_essence_reserve: int = DEFAULT_MIN_ESSENCE_RESERVE,
        dry_run: bool = True,
        wave_label: str = "",
        audit_log: str = "",
        out_dir: str = "",
        max_done_polls: int = DEFAULT_DONE_MAX_POLLS,
        poll_interval_s: float = DEFAULT_DONE_POLL_INTERVAL_S,
        max_grid_pages: int = MAX_GRID_PAGES,
        use_builtin_filter: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        es_min, spd_min = validate_reforge_thresholds(min_reforged_es, min_reforged_spd)
        reserve_val = validate_essence_reserve(min_essence_reserve)
        self.targets = [_normalize_plan_target(t, i) for i, t in enumerate(targets)]
        self.driver = driver
        self.min_reforged_es = es_min
        self.min_reforged_spd = spd_min
        self.min_essence_reserve = reserve_val
        self.dry_run = bool(dry_run)
        self.wave_label = str(wave_label or "").strip()
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.max_done_polls = max(1, int(max_done_polls))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        self.max_grid_pages = max(1, min(MAX_GRID_PAGES, int(max_grid_pages)))
        self.use_builtin_filter = bool(use_builtin_filter)
        self.sleep_fn = sleep_fn
        self._filter_dirty = False
        self.executed: list[dict[str, Any]] = []
        self.skipped_reserve: list[dict[str, Any]] = []
        self.skipped_not_found: list[dict[str, Any]] = []
        self.skipped_value: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.last_audit_files: tuple[str, str] | None = None
        self._started_mono: float | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.5, label: str = "") -> None:
        if self.dry_run:
            raise ReforgeSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下禁止点击: xy={xy}, label={label}",
                {"xy": xy, "label": label},
            )
        assert self.driver is not None
        self.driver.tap(xy, wait_s=wait_s, label=label)

    def _safe_swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        *,
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> bool:
        if self.dry_run:
            raise ReforgeSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下禁止滑动: start={start_xy}, end={end_xy}, label={label}",
                {"start_xy": start_xy, "end_xy": end_xy, "label": label},
            )
        assert self.driver is not None
        swipe_fn = getattr(self.driver, "swipe", None)
        if not callable(swipe_fn):
            return False
        swipe_fn(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s, label=label)
        return True

    def _passes_value_gate(self, es_after: float | None, spd_after: int | None) -> bool:
        es_min, spd_min = validate_reforge_thresholds(self.min_reforged_es, self.min_reforged_spd)
        es_ok = es_after is not None and es_after >= es_min
        spd_ok = spd_after is not None and spd_after >= spd_min
        return es_ok or spd_ok

    def _matches_target(self, target: dict[str, Any], preview: dict[str, Any]) -> bool:
        """预览页强校验：道具等级 85->90 + must_tokens + 价值门禁 + 主属性名值 + 4/4 副属性名值。"""
        if preview.get("level_before") != 85 or preview.get("level_after") != 90:
            return False
        tokens = target.get("must_tokens") or []
        if not tokens:
            return False
        raw_txt = preview["raw_text"]
        compact = preview["compact_text"]
        for tok in tokens:
            if not _token_in_text(tok, raw_txt, compact):
                return False
        if not self._passes_value_gate(preview.get("es_after"), preview.get("spd_after")):
            return False
        ok_main, _, ok_substats, _, _, _ = _verify_main_and_substats(raw_txt, compact, target)
        if not (ok_main and ok_substats):
            return False
        return True

    def _assert_on_reforge_page(self, context_label: str = "") -> None:
        """在页守卫：每件装备开始找装前核对顶栏含「钢铁工坊」与「重铸装备」，否则 Fail-Closed 熔断。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        read_hdr = getattr(self.driver, "read_header_text", None)
        if not callable(read_hdr):
            raise ReforgeSafetyError(
                "PAGE_GUARD_FAILED",
                "驱动缺少顶栏 OCR 能力 read_header_text()，拒绝在未确认重铸页状态时盲点",
                {"context": context_label},
            )
        header_raw = str(read_hdr() or "").strip()
        ok, missing = verify_reforge_page_header(header_raw)
        if not ok:
            raise ReforgeSafetyError(
                "PAGE_GUARD_FAILED",
                f"当前不在钢铁工坊重铸页（顶栏缺少 {missing}，实读 '{header_raw}'），已 Fail-Closed 熔断禁止盲点",
                {"context": context_label, "missing": missing, "header_text": header_raw},
            )

    def _select_slot_tab_idempotent(self, target_slot: str) -> bool:
        """部位栏幂等切换：仅当当前蓝光激活部位 != 目标部位时点击，防重复点击反选关闭。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        detect_fn = getattr(self.driver, "get_active_slot_tab", None)
        active_slot = detect_fn() if callable(detect_fn) else None
        if active_slot == target_slot:
            return False
        self._safe_tap(REFORGE_COORDS["slot_tabs"][target_slot], wait_s=0.4, label=f"slot_tab:{target_slot}")
        return True

    def _apply_reforge_filter(self, target: dict[str, Any]) -> tuple[bool, bool]:
        """按目标装备执行内置精准筛选器序列，返回 (filter_applied, allow_paging_fallback)。"""
        if not self.use_builtin_filter:
            return False, True
        fplan = build_reforge_filter_plan(target)
        if not fplan["can_filter"]:
            return False, True

        blank = REFORGE_COORDS["blank_left"]
        self._safe_tap(blank, wait_s=0.2, label="filter_clear_popup_1")
        self._safe_tap(blank, wait_s=0.2, label="filter_clear_popup_2")
        self._safe_tap(REFORGE_COORDS["filter_btn"], wait_s=0.35, label="filter_drawer_open")

        # 套装筛选：下拉 -> All -> 目标套装 -> 点标题关弹层
        self._safe_tap(REFORGE_COORDS["filter_set_dropdown"], wait_s=0.3, label="filter_set_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_set_all"], wait_s=0.25, label="filter_set_all")
        if fplan["set_key"]:
            self._safe_tap(
                bf.SET_FILTER_COORDS[fplan["set_key"]],
                wait_s=0.25,
                label=f"filter_set:{fplan['set_key']}",
            )
        self._safe_tap(REFORGE_COORDS["filter_set_close"], wait_s=0.25, label="filter_set_close")

        # 主能力值筛选：下拉 -> All -> 目标主属 -> 点标题关弹层
        self._safe_tap(REFORGE_COORDS["filter_main_dropdown"], wait_s=0.3, label="filter_main_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_main_all"], wait_s=0.25, label="filter_main_all")
        if fplan["main_key"]:
            self._safe_tap(
                bf.STAT_FILTER_COORDS[fplan["main_key"]],
                wait_s=0.25,
                label=f"filter_main:{fplan['main_key']}",
            )
        self._safe_tap(REFORGE_COORDS["filter_main_close"], wait_s=0.25, label="filter_main_close")

        # 副能力值筛选：下拉 -> All -> 最具区分度副属 -> 点标题关弹层
        self._safe_tap(REFORGE_COORDS["filter_sub_dropdown"], wait_s=0.3, label="filter_sub_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_sub_all"], wait_s=0.25, label="filter_sub_all")
        if fplan["sub_key"]:
            self._safe_tap(
                bf.STAT_FILTER_COORDS[fplan["sub_key"]],
                wait_s=0.25,
                label=f"filter_sub:{fplan['sub_key']}",
            )
        self._safe_tap(REFORGE_COORDS["filter_sub_close"], wait_s=0.25, label="filter_sub_close")

        # 排序：按所选副属性降序使目标直达第 1 格；无副属性筛选时回退按装备分数排序
        if fplan["sub_key"]:
            self._safe_tap(REFORGE_COORDS["sort_by_substat"], wait_s=0.3, label="sort_by_substat")
        else:
            self._safe_tap(REFORGE_COORDS["sort_by_score"], wait_s=0.3, label="sort_by_score")
        self._safe_tap(REFORGE_COORDS["filter_btn"], wait_s=0.35, label="filter_drawer_close")
        self._filter_dirty = True
        return True, not fplan["fully_narrowed"]

    def _reset_reforge_filter(self) -> None:
        """全批次结束后重置重铸筛选器回 All 并恢复按装备分数排序 (1055, 445)。"""
        if not self._filter_dirty or self.dry_run or self.driver is None:
            return
        blank = REFORGE_COORDS["blank_left"]
        self._safe_tap(blank, wait_s=0.2, label="reset_clear_popup_1")
        self._safe_tap(blank, wait_s=0.2, label="reset_clear_popup_2")
        self._safe_tap(REFORGE_COORDS["filter_btn"], wait_s=0.35, label="reset_drawer_open")

        self._safe_tap(REFORGE_COORDS["filter_set_dropdown"], wait_s=0.3, label="reset_set_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_set_all"], wait_s=0.25, label="reset_set_all")
        self._safe_tap(REFORGE_COORDS["filter_set_close"], wait_s=0.25, label="reset_set_close")

        self._safe_tap(REFORGE_COORDS["filter_main_dropdown"], wait_s=0.3, label="reset_main_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_main_all"], wait_s=0.25, label="reset_main_all")
        self._safe_tap(REFORGE_COORDS["filter_main_close"], wait_s=0.25, label="reset_main_close")

        self._safe_tap(REFORGE_COORDS["filter_sub_dropdown"], wait_s=0.3, label="reset_sub_dropdown")
        self._safe_tap(REFORGE_COORDS["filter_sub_all"], wait_s=0.25, label="reset_sub_all")
        self._safe_tap(REFORGE_COORDS["filter_sub_close"], wait_s=0.25, label="reset_sub_close")

        self._safe_tap(REFORGE_COORDS["sort_by_score"], wait_s=0.3, label="reset_sort_by_score")
        self._safe_tap(REFORGE_COORDS["filter_btn"], wait_s=0.35, label="reset_drawer_close")
        self._filter_dirty = False

    def _scan_hunt_tab_for_target(
        self,
        hunt: str,
        target: dict[str, Any],
    ) -> tuple[str, int, dict[str, Any] | None]:
        """切精髓页签 + 部位蓝光幂等切换 + 内置精准筛选直达前 8 格（仅降级回退允许翻页）。"""
        assert self.driver is not None
        reserve_min = validate_essence_reserve(self.min_essence_reserve)
        self._safe_tap(REFORGE_COORDS["hunt_tabs"][hunt], wait_s=0.5, label=f"hunt_tab:{hunt}")
        self._select_slot_tab_idempotent(target["gear"])
        _, allow_paging = self._apply_reforge_filter(target)
        pages_limit = self.max_grid_pages if allow_paging else 1

        seen_previews: set[str] = set()
        essence_checked = False
        avail = 0
        grid_xs = REFORGE_COORDS["grid_xs"]
        grid_ys = REFORGE_COORDS["grid_ys"]
        sx1, sy1, sx2, sy2, s_dur = REFORGE_COORDS["grid_swipe_down"]

        for page_idx in range(pages_limit):
            page_new_previews = 0
            last_cell_has_preview = False
            for r_idx, gy in enumerate(grid_ys):
                for c_idx, gx in enumerate(grid_xs):
                    is_last_cell = (r_idx == len(grid_ys) - 1) and (c_idx == len(grid_xs) - 1)
                    self._safe_tap(
                        (gx, gy),
                        wait_s=0.35,
                        label=f"select_grid:p{page_idx + 1}:{gx},{gy}",
                    )
                    self.driver.refresh_frame()
                    raw_prev = self.driver.read_preview_text()
                    if not raw_prev.strip():
                        continue
                    if is_last_cell:
                        last_cell_has_preview = True
                    prev_key = _compact_text(raw_prev)
                    if prev_key in seen_previews:
                        continue
                    seen_previews.add(prev_key)
                    page_new_previews += 1
                    try:
                        prev = parse_reforge_preview(raw_prev)
                    except ReforgeSafetyError:
                        continue
                    if not essence_checked:
                        avail, cost = parse_essence_stock(self.driver.read_essence_text())
                        essence_checked = True
                        if avail - max(cost, REFORGE_ESSENCE_COST) < reserve_min:
                            return "reserve_low", avail, None
                    if self._matches_target(target, prev):
                        return "matched", avail, prev
                    full_prev_fn = getattr(self.driver, "read_preview_text_full", None)
                    if (
                        callable(full_prev_fn)
                        and prev.get("level_before") == 85
                        and prev.get("level_after") == 90
                        and self._passes_value_gate(prev.get("es_after"), prev.get("spd_after"))
                    ):
                        full_raw = str(full_prev_fn() or "").strip()
                        if full_raw and _compact_text(full_raw) != prev_key:
                            try:
                                full_prev = parse_reforge_preview(full_raw)
                                if self._matches_target(target, full_prev):
                                    return "matched", avail, full_prev
                            except ReforgeSafetyError:
                                pass
            if page_new_previews == 0 or not last_cell_has_preview:
                break
            if page_idx + 1 < pages_limit:
                swiped = self._safe_swipe(
                    (sx1, sy1),
                    (sx2, sy2),
                    duration_ms=s_dur,
                    wait_s=0.45,
                    label=f"grid_page_down:{hunt}:p{page_idx + 1}->p{page_idx + 2}",
                )
                if not swiped:
                    break

        if not essence_checked:
            raw_ess = self.driver.read_essence_text()
            if _ESSENCE_RE.search(raw_ess):
                avail, cost = parse_essence_stock(raw_ess)
                if avail - max(cost, REFORGE_ESSENCE_COST) < reserve_min:
                    return "reserve_low", avail, None
        return "not_found", avail, None

    def _execute_single_reforge(
        self,
        target: dict[str, Any],
        hunt_used: str,
        essence_before: int,
        preview: dict[str, Any],
    ) -> dict[str, Any]:
        """门禁 3：预览 + 二次确认弹窗双锁 + 账实核对（-350,000 金币 / -200 精髓）。"""
        assert self.driver is not None
        gold_before = parse_gold_amount(self.driver.read_gold_text())
        self._safe_tap(REFORGE_COORDS["reforge_btn"], wait_s=0.6, label=f"reforge:{target['id']}")
        confirm_shot = self.driver.refresh_frame()
        popup_raw = self.driver.read_popup_text()
        chk = verify_confirm_popup(popup_raw, target, preview, hunt_used=hunt_used)
        if not chk["ok"]:
            full_popup_fn = getattr(self.driver, "read_popup_text_full", None)
            if callable(full_popup_fn):
                popup_full = str(full_popup_fn() or "").strip()
                if popup_full and _compact_text(popup_full) != _compact_text(popup_raw):
                    chk_full = verify_confirm_popup(popup_full, target, preview, hunt_used=hunt_used)
                    if chk_full["ok"]:
                        chk = chk_full
        if not chk["ok"]:
            self._safe_tap(REFORGE_COORDS["cancel_btn"], wait_s=0.4, label=f"cancel_mismatch:{target['id']}")
            raise ReforgeSafetyError(
                "CONFIRM_POPUP_MISMATCH",
                f"目标 {target['id']} 重铸最终确认弹窗全量核验未通过，已点击取消中止",
                {"id": target["id"], "confirm_frame": confirm_shot, **chk},
            )
        self._safe_tap(REFORGE_COORDS["confirm_btn"], wait_s=0.8, label=f"confirm:{target['id']}")
        done_ok = False
        done_polls_used = 0
        for poll in range(self.max_done_polls):
            done_polls_used = poll + 1
            self.driver.refresh_frame()
            done_text = _compact_text(self.driver.read_popup_text())
            if DONE_POPUP_KEYWORD in done_text:
                done_ok = True
                break
            if poll + 1 < self.max_done_polls and self.poll_interval_s > 0:
                self.sleep_fn(self.poll_interval_s)
        if not done_ok:
            raise ReforgeSafetyError(
                "DONE_TIMEOUT",
                f"目标 {target['id']} 点击确认后轮询 {self.max_done_polls} 次未检测到 '{DONE_POPUP_KEYWORD}' 结算提示",
                {"id": target["id"], "done_polls": done_polls_used},
            )
        self._safe_tap(REFORGE_COORDS["done_dismiss"], wait_s=0.5, label=f"dismiss_done:{target['id']}")
        self.driver.refresh_frame()
        ess_after_raw = self.driver.read_essence_text()
        essence_after: int | None = None
        if not _ESSENCE_RE.search(ess_after_raw):
            first_xy = (REFORGE_COORDS["grid_xs"][0], REFORGE_COORDS["grid_ys"][0])
            self._safe_tap(first_xy, wait_s=0.35, label=f"reselect_after_done:{target['id']}")
            self.driver.refresh_frame()
            ess_after_raw = self.driver.read_essence_text()
        if _ESSENCE_RE.search(ess_after_raw) or self.driver.read_preview_text().strip():
            essence_after, _ = parse_essence_stock(ess_after_raw)
        else:
            self.warnings.append(
                f"目标 {target['id']} 重铸后当前页签已无剩余装备，未显示精髓余额，改以金币扣减核对"
            )
        gold_after = parse_gold_amount(self.driver.read_gold_text())
        if essence_after is not None and essence_before - essence_after != REFORGE_ESSENCE_COST:
            raise ReforgeSafetyError(
                "ACCOUNTING_MISMATCH",
                f"重铸后精髓扣减异常: {essence_before} -> {essence_after}（预期 -{REFORGE_ESSENCE_COST}）",
                {"essence_before": essence_before, "essence_after": essence_after},
            )
        if gold_before is not None and gold_after is not None:
            if gold_before - gold_after != REFORGE_GOLD_COST:
                raise ReforgeSafetyError(
                    "ACCOUNTING_MISMATCH",
                    f"重铸后金币扣减异常: {gold_before} -> {gold_after}（预期 -{REFORGE_GOLD_COST}）",
                    {"gold_before": gold_before, "gold_after": gold_after},
                )
        return {
            "id": target["id"],
            "hunt": hunt_used,
            "set": target["set"],
            "set_zh": target["set_zh"],
            "gear": target["gear"],
            "gear_zh": target["gear_zh"],
            "level_before": preview["level_before"],
            "level_after": preview["level_after"],
            "es_before": preview["es_before"],
            "es_after": preview["es_after"],
            "spd_before": preview["spd_before"],
            "spd_after": preview["spd_after"],
            "essence_before": essence_before,
            "essence_after": essence_after,
            "gold_before": gold_before,
            "gold_after": gold_after,
            "done_polls": done_polls_used,
        }

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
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
            "min_reforged_es": self.min_reforged_es,
            "min_reforged_spd": self.min_reforged_spd,
            "min_essence_reserve": self.min_essence_reserve,
            "planned_count": len(self.targets),
            "executed_count": len(self.executed),
            "skipped_reserve_count": len(self.skipped_reserve),
            "targets": list(self.targets),
            "executed": list(self.executed),
            "skipped_reserve": list(self.skipped_reserve),
            "skipped_not_found": list(self.skipped_not_found),
            "skipped_value": list(self.skipped_value),
            "warnings": list(self.warnings),
        }
        if error is not None:
            rep["error"] = dict(error)
        return rep

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        paths = be.resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_reforge_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def run(self) -> dict[str, Any]:
        """执行重铸规划或实机 5 重门禁重铸，正常/异常均自动落盘审计。"""
        self._started_mono = time.monotonic()
        self.last_audit_files = None
        try:
            return self._run_inner()
        except ReforgeSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self.persist_audit(aborted)
            raise

    def _run_inner(self) -> dict[str, Any]:
        if self.dry_run:
            for t in self.targets:
                if (t["reforged_es"] > 0 or t["reforged_spd"] > 0) and not self._passes_value_gate(
                    t["reforged_es"], t["reforged_spd"]
                ):
                    self.skipped_value.append(t)
            rep = self._build_report("dry_run_planned")
            self.persist_audit(rep)
            return rep

        if self.driver is None:
            raise ReforgeSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 ReforgeDriver")
        self.driver.verify_environment()

        for target in self.targets:
            if (target["reforged_es"] > 0 or target["reforged_spd"] > 0) and not self._passes_value_gate(
                target["reforged_es"], target["reforged_spd"]
            ):
                self.skipped_value.append(target)
                continue
            self._assert_on_reforge_page(target["id"])
            hunts_to_try = [target["hunt"]]
            if target["fallback_hunt"] and target["fallback_hunt"] not in hunts_to_try:
                hunts_to_try.append(target["fallback_hunt"])
            matched = False
            saw_reserve_low = False
            for hunt in hunts_to_try:
                outcome, avail, prev = self._scan_hunt_tab_for_target(hunt, target)
                if outcome == "reserve_low":
                    saw_reserve_low = True
                    self.skipped_reserve.append({
                        "id": target["id"],
                        "hunt": hunt,
                        "hunt_zh": HUNT_ZH.get(hunt, hunt),
                        "available": avail,
                        "min_reserve": self.min_essence_reserve,
                    })
                    self.warnings.append(
                        f"精髓余量不足预留线：跳过 {HUNT_ZH.get(hunt, hunt)} 页签（{avail}/200 < 预留 {self.min_essence_reserve}），继续检查备选页签"
                    )
                    continue
                if outcome == "matched" and prev is not None:
                    rec = self._execute_single_reforge(target, hunt, avail, prev)
                    self.executed.append(rec)
                    matched = True
                    break
            if not matched and not saw_reserve_low:
                self.skipped_not_found.append({"id": target["id"], "hunts_tried": hunts_to_try})

        if self._filter_dirty:
            self._assert_on_reforge_page("batch_reset")
            self._reset_reforge_filter()
        rep = self._build_report("completed")
        self.persist_audit(rep)
        return rep


def format_reforge_summary(report: dict[str, Any]) -> str:
    """将重铸审计报告格式化为简明中文汇总表。"""
    wave_seg = f" | 波次: {report['wave_label']}" if report.get("wave_label") else ""
    lines = [
        f"=== 钢铁工坊无损重铸报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 规则: v{report.get('rule_version', ge.RULE_VERSION)} | "
            f"门槛: 重铸ES>={report['min_reforged_es']} 或 重铸速>={report['min_reforged_spd']} | "
            f"精髓预留>={report['min_essence_reserve']}{wave_seg}"
        ),
        (
            f"计划: {report['planned_count']} 件 | 已重铸: {report['executed_count']} 件 | "
            f"精髓预留跳过: {report['skipped_reserve_count']} 件 | 耗时: {report['duration_s']}s"
        ),
    ]
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")
    lines.extend([
        "",
        "| ID | 精髓类别 | 套装·部位 | 重铸前ES→后ES | 重铸前速→后速 |",
        "| :--- | :---: | :--- | :---: | :---: |",
    ])
    rows = report["executed"] if report["executed"] else report["targets"]
    for item in rows:
        hunt_zh = HUNT_ZH.get(item.get("hunt", ""), item.get("hunt", ""))
        es_b = item.get("es_before", 0)
        es_a = item.get("es_after", item.get("reforged_es", 0))
        sp_b = item.get("spd_before", 0)
        sp_a = item.get("spd_after", item.get("reforged_spd", 0))
        lines.append(
            f"| {item['id']} | {hunt_zh} | {item['set_zh']}·{item['gear_zh']} | "
            f"{es_b}→{es_a} | {sp_b}→{sp_a} |"
        )
    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式，未执行任何重铸点击；加 --execute 才操作实机。")
    return "\n".join(lines)


def write_reforge_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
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
        f.write(format_reforge_summary(report) + "\n")
    return json_path, md_path


def run_reforge(args: Any) -> int:
    """e7_cli.py reforge 子命令入口（默认 --dry-run，显式 --execute 才实机重铸）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    export_path = str(getattr(args, "export", "") or getattr(args, "json", "") or "").strip()
    plan_path = str(getattr(args, "plan", "") or "").strip()
    if not export_path and not plan_path:
        export_path = os.environ.get("E7_EXPORT_JSON", "").strip()
    if not export_path and not plan_path:
        print("错误：必须通过 --export <fribbels.json> 或 --plan <plan.json> 提供重铸来源。", file=sys.stderr)
        return 2
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    min_es = float(getattr(args, "min_es", DEFAULT_MIN_REFORGED_ES))
    min_spd = int(getattr(args, "min_spd", DEFAULT_MIN_REFORGED_SPD))
    min_reserve = int(getattr(args, "min_reserve", DEFAULT_MIN_ESSENCE_RESERVE))
    sm: ReforgeStateMachine | None = None
    driver: ReforgeDriver | None = None
    t0 = time.monotonic()
    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        if plan_path:
            targets = load_reforge_plan(plan_path)
        else:
            targets = build_reforge_plan_from_export(
                export_path,
                min_reforged_es=min_es,
                min_reforged_spd=min_spd,
                limit=int(getattr(args, "limit", 20)),
                stage=str(getattr(args, "stage", "") or ""),
                rules=rules,
            )
        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbReforgeDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
        sm = ReforgeStateMachine(
            targets,
            driver=driver,
            min_reforged_es=min_es,
            min_reforged_spd=min_spd,
            min_essence_reserve=min_reserve,
            dry_run=dry_run,
            wave_label=wave_label,
            audit_log=audit_log,
            out_dir=out_dir,
        )
        report = sm.run()
    except (ReforgeSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        if sm is None or sm.last_audit_files is None:
            paths = be.resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
            if paths is not None:
                err_obj = {
                    "code": getattr(exc, "code", type(exc).__name__),
                    "message": str(exc),
                    "details": dict(getattr(exc, "details", {}) or {}),
                }
                fallback = (
                    sm._build_report("aborted", error=err_obj)
                    if sm is not None
                    else {
                        "schema_version": AUDIT_SCHEMA_VERSION,
                        "rule_version": ge.RULE_VERSION,
                        "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "duration_s": round(max(0.0, time.monotonic() - t0), 2),
                        "wave_label": wave_label,
                        "mode": "dry-run" if dry_run else "execute",
                        "status": "aborted",
                        "min_reforged_es": min_es,
                        "min_reforged_spd": min_spd,
                        "min_essence_reserve": min_reserve,
                        "planned_count": 0,
                        "executed_count": 0,
                        "skipped_reserve_count": 0,
                        "targets": [],
                        "executed": [],
                        "skipped_reserve": [],
                        "skipped_not_found": [],
                        "skipped_value": [],
                        "warnings": [],
                        "error": err_obj,
                    }
                )
                write_reforge_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_reforge_summary(report))
    return 0
