#!/usr/bin/env python3
"""《第七史诗》1280x720 属性变换石实机打石确定性状态机（6 重前置硬门禁 + 弹窗全量 OCR 熔断，Fail-Closed）。"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
import re
import sys
import tempfile
import time
from typing import Any, Callable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import batch_enhancer as be
import e7_fast_driver as fd
import gear_eval as ge
import regear_report as rgr

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

AUDIT_SCHEMA_VERSION: str = "1.0"
CHECKPOINT_SCHEMA_VERSION: str = "1.0"
MIN_EFFECTIVE_GS_GAIN_FLOOR: float = 4.0
MIN_NET_TOTAL_GS_DELTA_FLOOR: float = 0.0
MIN_REMOD_SPEED_GAIN_FLOOR: float = 1.5
MIN_ALLOWED_LEVEL: int = 85
MAX_ENHANCE_LEVEL: int = 15
MIN_NON_MAX_ENHANCE: int = 9
MAX_BAG_PAGES: int = 4
MAX_GEM_PAGES: int = 4
DEFAULT_SETTLE_MAX_POLLS: int = 6
DEFAULT_SETTLE_POLL_INTERVAL_S: float = 0.60
GEM_COST_PER_MOD: int = 1

PAGE_GUARD_REQUIRED_KEYWORDS: tuple[str, ...] = ("属性转换",)
CONFIRM_POPUP_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
DONE_KEYWORDS: tuple[str, ...] = ("转换完成", "属性转换完成", "变更完成")
VALID_GEM_GRADES: frozenset[str] = frozenset({"greater", "lesser"})
VALID_RANKS: frozenset[str] = frozenset({"Epic", "Heroic"})

# 1280x720 国际服简体中文属性转换实机坐标模板（支持外部 coord_overrides 覆写）
MOD_COORDS: dict[str, Any] = {
    "header_roi": (0, 0, 520, 90),
    "gold_roi": (718, 14, 875, 52),
    "bag_detail_roi": (820, 110, 1260, 640),
    "enter_mod_btn": (990, 675),
    "bag_grid_swipe_down": (450, 580, 450, 200, 350),
    "substat_row_centers": (
        (260, 322),
        (260, 376),
        (260, 430),
        (260, 484),
    ),
    "substat_row_rois": (
        (80, 298, 450, 346),
        (80, 352, 450, 400),
        (80, 406, 450, 454),
        (80, 460, 450, 508),
    ),
    "substat_highlight_rois": (
        (72, 296, 458, 348),
        (72, 350, 458, 402),
        (72, 404, 458, 456),
        (72, 458, 458, 510),
    ),
    "gem_grade_tabs": {
        "greater": (830, 165),
        "lesser": (680, 165),
    },
    "gem_grid_xs": (640, 760, 880, 1000, 1120),
    "gem_grid_ys": (260, 385, 510),
    "gem_card_half": (55, 55),
    "gem_swipe_down": (880, 520, 880, 240, 350),
    "gem_stock_roi": (760, 535, 1160, 600),
    "apply_mod_btn": (1120, 658),
    "popup_roi": (280, 140, 1000, 640),
    "confirm_btn": (768, 565),
    "cancel_btn": (512, 565),
    "result_roi": (70, 260, 1180, 560),
    "done_dismiss": (640, 660),
    "back_btn": (48, 34),
}

# 游戏实机 UI 官方简体中文全称（严禁使用 ge.STAT_ZH 缩写做实屏匹配）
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

STAT_UI_ALIASES: dict[str, tuple[str, ...]] = {
    "Attack": ("攻击力", "固定攻"),
    "AttackPercent": ("攻击力", "攻击%"),
    "Health": ("生命值", "固定血"),
    "HealthPercent": ("生命值", "生命%"),
    "Defense": ("防御力", "固定防"),
    "DefensePercent": ("防御力", "防御%"),
    "Speed": ("速度",),
    "CriticalHitChancePercent": ("暴击率",),
    "CriticalHitDamagePercent": ("暴击伤害", "暴伤"),
    "EffectivenessPercent": ("效果命中",),
    "EffectResistancePercent": ("效果抗性",),
}

GEAR_UI_ALIASES: dict[str, tuple[str, ...]] = {
    "Weapon": ("武器",),
    "Helmet": ("头盔",),
    "Armor": ("铠甲", "衣服"),
    "Necklace": ("项链",),
    "Ring": ("戒指",),
    "Boots": ("鞋子",),
}

_GEAR_INPUT_ALIASES: dict[str, str] = {
    "weapon": "Weapon",
    "武器": "Weapon",
    "helmet": "Helmet",
    "头盔": "Helmet",
    "armor": "Armor",
    "衣服": "Armor",
    "铠甲": "Armor",
    "necklace": "Necklace",
    "项链": "Necklace",
    "ring": "Ring",
    "戒指": "Ring",
    "boots": "Boots",
    "鞋子": "Boots",
}

_RANK_INPUT_ALIASES: dict[str, str] = {
    "epic": "Epic",
    "红": "Epic",
    "传说": "Epic",
    "heroic": "Heroic",
    "紫": "Heroic",
    "英雄": "Heroic",
    "rare": "Rare",
    "蓝": "Rare",
    "稀有": "Rare",
    "good": "Good",
    "绿": "Good",
    "优秀": "Good",
    "normal": "Normal",
    "白": "Normal",
    "一般": "Normal",
}

_GRADE_INPUT_ALIASES: dict[str, str] = {
    "greater": "greater",
    "上级": "greater",
    "上级变换石": "greater",
    "lesser": "lesser",
    "下级": "lesser",
    "下级变换石": "lesser",
}

_PCT_STATS: frozenset[str] = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})

_FLAT_STATS: frozenset[str] = frozenset({"Attack", "Health", "Defense"})
_LESSER_RANGE_SCALE: float = 0.60

_THOUSAND_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:,\d{3})*(?!\d))")
_GOLD_RE = re.compile(r"(\d[\d,]{3,})")
_ENHANCE_RE = re.compile(r"(?:[+＋]\s*(\d{1,2})(?![\d%％]))")
_STOCK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:持有量|持有|拥有|库存|数量)\s*[:：]?\s*(\d[\d,]*)"),
    re.compile(r"(?<!\d)(\d[\d,]*)\s*[/／]\s*1(?![\d%％])"),
    re.compile(r"[xX×]\s*(\d[\d,]*)"),
    re.compile(r"(?<!\d)(\d[\d,]*)\s*(?:个|颗)"),
    re.compile(r"^\s*(\d[\d,]*)\s*$"),
)
_GEM_COST_ONE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:变换石|转换石|石头)[^0-9\n]{0,10}(?:[xX×]\s*)?1(?![\d%％])"),
    re.compile(r"(?:消耗|使用|所需|需求|扣除)[^0-9\n]{0,8}1\s*(?:个|颗)(?!\d)"),
    re.compile(r"(?:数量|消耗石)[^0-9\n]{0,6}1(?![\d%％])"),
    re.compile(r"(?:/|／)\s*1(?![\d%％])"),
    re.compile(r"[xX×]\s*1(?![\d%％])"),
    re.compile(r"(?<!\d)1\s*(?:个|颗)"),
)
_GEM_COST_NON_ONE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:变换石|转换石|石头)[^0-9\n]{0,10}(?:[xX×]\s*)?(?:[2-9]|\d{2,})(?![\d%％])"),
    re.compile(r"[xX×]\s*(?:[2-9]|\d{2,})(?![\d%％])"),
    re.compile(r"(?<!\d)(?:[2-9]|\d{2,})\s*(?:个|颗)"),
    re.compile(r"(?:/|／)\s*(?:[2-9]|\d{2,})(?![\d%％])"),
)


class ModSafetyError(RuntimeError):
    """属性变换石实机打石状态机 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


_COMPILED_RULES_CACHE: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
_DEFAULT_RULES_MTIME_CACHE: tuple[str, int, dict[str, Any]] | None = None


def _load_default_rules() -> dict[str, Any]:
    """按文件 mtime 缓存默认 gear_rules.json，兼顾热更新与批量吞吐。"""
    global _DEFAULT_RULES_MTIME_CACHE
    resolved = ge.resolve_gear_rules_path(None)
    try:
        mtime_ns = os.stat(resolved).st_mtime_ns
    except OSError:
        return ge.load_gear_rules()
    if (
        _DEFAULT_RULES_MTIME_CACHE is not None
        and _DEFAULT_RULES_MTIME_CACHE[0] == resolved
        and _DEFAULT_RULES_MTIME_CACHE[1] == mtime_ns
    ):
        return _DEFAULT_RULES_MTIME_CACHE[2]
    loaded = ge.load_gear_rules(resolved)
    _DEFAULT_RULES_MTIME_CACHE = (resolved, mtime_ns, loaded)
    return loaded


def _ge_rules_arg(rules: dict[str, Any] | None) -> dict[str, Any] | None:
    """将内存 rules 字典包装为 gear_eval 已编译缓存句柄，避免批量校验重复编译规则表。"""
    if rules is None:
        return None
    if "_compiled_bundle" in rules:
        return rules
    rid = id(rules)
    cached = _COMPILED_RULES_CACHE.get(rid)
    if cached is not None and cached[0] is rules:
        return cached[1]
    wrapped = {"_compiled_bundle": ge._get_rules_bundle(rules)}
    if len(_COMPILED_RULES_CACHE) > 16:
        _COMPILED_RULES_CACHE.clear()
    _COMPILED_RULES_CACHE[rid] = (rules, wrapped)
    return wrapped


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_thousand_commas(text: str) -> str:
    return _THOUSAND_COMMA_RE.sub("", str(text or ""))


def _safe_float(val: Any, default: float | None = None) -> float | None:
    if val is None or isinstance(val, bool):
        return default
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return default
    return fv if math.isfinite(fv) else default


def _safe_int(val: Any, default: int | None = None) -> int | None:
    fv = _safe_float(val, None)
    if fv is None:
        return default
    return int(round(fv))


def _atomic_write_text(path: str, text: str) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd_num, tmp_path = tempfile.mkstemp(prefix=".mod_tmp_", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd_num, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return abs_path


def _atomic_write_json(path: str, payload: Any) -> str:
    return _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _normalize_gear_slot(raw: Any) -> str:
    tok = str(raw or "").strip()
    if tok in ge.GEAR_ZH:
        return tok
    return _GEAR_INPUT_ALIASES.get(tok.lower(), tok)


def _normalize_rank(raw: Any, *, default_if_empty: str = "Epic") -> str:
    tok = str(raw or "").strip()
    if not tok:
        return default_if_empty
    if tok in ge.RANK_ZH:
        return tok
    return _RANK_INPUT_ALIASES.get(tok.lower(), tok)


def _normalize_set_name(raw: Any, rules: dict[str, Any] | None = None) -> str:
    tok = str(raw or "").strip()
    if not tok:
        return ""
    zh_map = (rules or _load_default_rules()).get("sets", {}).get("zh", {})
    if tok in zh_map:
        return tok
    if tok in bf._SET_ALIASES:
        return bf._SET_ALIASES[tok]
    for eng, zh in zh_map.items():
        if tok == zh or tok == zh.replace("套", "套装"):
            return eng
    low = tok.lower()
    for eng in zh_map:
        if eng.lower() == low:
            return eng
    return tok


def _normalize_stat_type(raw: Any) -> str:
    tok = str(raw or "").strip()
    if not tok:
        return ""
    if tok in STAT_UI_ZH:
        return tok
    if tok in bf._STAT_ALIASES:
        return bf._STAT_ALIASES[tok]
    low = tok.lower()
    for k in STAT_UI_ZH:
        if k.lower() == low:
            return k
    return tok


def _normalize_gem_grade(raw: Any) -> str:
    tok = str(raw or "").strip()
    if not tok:
        return "greater"
    return _GRADE_INPUT_ALIASES.get(tok.lower(), tok.lower())


def _format_ui_stat_value(stat_type: str, value: Any) -> str:
    fv = _safe_float(value, None)
    if fv is None or fv <= 0:
        return ""
    iv = int(round(fv))
    return f"{iv}%" if stat_type in _PCT_STATS else str(iv)


def _stat_gs_weight(stat_type: str, rules: dict[str, Any]) -> float:
    weights = rules.get("substat_gs_weights") or {}
    if stat_type in weights:
        return float(weights[stat_type])
    divisors = rules.get("flat_gs_divisors") or {}
    if stat_type in divisors and float(divisors[stat_type]) > 0:
        return 1.0 / float(divisors[stat_type])
    return 0.0


def _stat_gs_value(stat_type: str, value: float, rules: dict[str, Any]) -> float:
    return round(float(value) * _stat_gs_weight(stat_type, rules), 2)


def lookup_expected_mod_range(
    to_stat: str,
    source_rolls: int,
    level: int,
    gem_grade: str = "greater",
    rules: dict[str, Any] | None = None,
) -> tuple[float, float] | None:
    """从 gear_rules.json 单一规则真源查询预期打石数值区间 [min, max]。"""
    r = rules if rules is not None else _load_default_rules()
    mg = r.get("mod_gem") or {}
    tier_key = "reforged_greater_ranges" if level >= 90 else "unreforged_greater_ranges"
    stat_tbl = (mg.get(tier_key) or {}).get(to_stat)
    if not isinstance(stat_tbl, dict):
        return None
    clamped = max(1, min(6, int(source_rolls)))
    raw_rng = stat_tbl.get(str(clamped))
    if not isinstance(raw_rng, (list, tuple)) or len(raw_rng) != 2:
        return None
    lo, hi = float(raw_rng[0]), float(raw_rng[1])
    if gem_grade == "lesser":
        lo = max(1.0, float(math.floor(lo * _LESSER_RANGE_SCALE)))
        hi = max(lo, float(math.floor(hi * _LESSER_RANGE_SCALE)))
    return lo, hi


def _normalize_inventory(raw_inv: Any, rules: dict[str, Any]) -> dict[str, int] | None:
    """将多种库存字典格式统一标准化为 `SetName:StatType` 或 `StatType` -> int 计数。"""
    if raw_inv is None:
        return None
    if not isinstance(raw_inv, dict):
        raise ModSafetyError("INVALID_INVENTORY", "变换石库存必须为 JSON 对象")
    out: dict[str, int] = {}
    for k, v in raw_inv.items():
        if isinstance(v, dict):
            sn = _normalize_set_name(k, rules)
            for sk, sv in v.items():
                st = _normalize_stat_type(sk)
                cnt = _safe_int(sv, None)
                if cnt is None or cnt < 0:
                    raise ModSafetyError("INVALID_INVENTORY", f"非法库存数值: {k}.{sk}={sv}")
                out[f"{sn}:{st}"] = cnt
        elif isinstance(k, tuple) and len(k) == 2:
            sn = _normalize_set_name(k[0], rules)
            st = _normalize_stat_type(k[1])
            cnt = _safe_int(v, None)
            if cnt is None or cnt < 0:
                raise ModSafetyError("INVALID_INVENTORY", f"非法库存数值: {k}={v}")
            out[f"{sn}:{st}"] = cnt
        else:
            ks = str(k).strip()
            cnt = _safe_int(v, None)
            if cnt is None or cnt < 0:
                raise ModSafetyError("INVALID_INVENTORY", f"非法库存数值: {ks}={v}")
            sep = ":" if ":" in ks else ("|" if "|" in ks else "")
            if sep:
                parts = [p.strip() for p in ks.split(sep)]
                sn = _normalize_set_name(parts[0], rules)
                st = _normalize_stat_type(parts[1])
                if len(parts) >= 3:
                    gr = _normalize_gem_grade(parts[2])
                    out[f"{sn}:{st}:{gr}"] = cnt
                else:
                    out[f"{sn}:{st}"] = cnt
            else:
                st = _normalize_stat_type(ks)
                out[st] = cnt
    return out


def resolve_inventory_bucket(
    inventory: dict[str, int],
    set_name: str,
    to_stat: str,
    gem_grade: str = "greater",
) -> tuple[str, int]:
    """按 套装:属性:品级 -> 套装:属性 -> 属性 顺序解析库存桶与当前余量；缺失按 0 处理（Fail-Closed）。"""
    for key in (f"{set_name}:{to_stat}:{gem_grade}", f"{set_name}:{to_stat}", to_stat):
        if key in inventory:
            return key, int(inventory[key])
    return f"{set_name}:{to_stat}", 0


def _infer_effective_gs_gain(
    substats: list[dict[str, Any]],
    from_stat: str,
    from_val: float,
    to_stat: str,
    expected_val: float,
    rules: dict[str, Any],
) -> tuple[float, float]:
    """当计划未显式给出增益时，按 gear_rules.json 权重与协同簇估算 (effective_gs_gain, net_total_gs_delta)。"""
    src_gs = _stat_gs_value(from_stat, from_val, rules)
    tgt_gs = _stat_gs_value(to_stat, expected_val, rules)
    net_delta = round(tgt_gs - src_gs, 2)
    other_nf = {
        s["type"]
        for s in substats
        if s["type"] != from_stat and s["type"] not in _FLAT_STATS
    }
    clusters = rules.get("cohesive_clusters") or []
    best_cluster: set[str] = set()
    best_overlap = -1
    for cl in clusters:
        cset = set(cl.get("stats") or ())
        ov = len(other_nf & cset) + (1 if to_stat in cset else 0)
        if ov > best_overlap:
            best_overlap = ov
            best_cluster = cset
    src_eff = 0.0 if (from_stat in _FLAT_STATS or (best_cluster and from_stat not in best_cluster)) else src_gs
    tgt_eff = 0.0 if (to_stat in _FLAT_STATS or (best_cluster and to_stat not in best_cluster)) else tgt_gs
    eff_gain = round(tgt_eff - src_eff, 2)
    return eff_gain, net_delta


def _extract_role_tags(raw_task: dict[str, Any]) -> set[str]:
    tags: set[str] = set()
    for raw_t in (raw_task.get("role_tags") or ()):
        s = str(raw_t or "").strip().lower()
        if s:
            tags.add(s)
    for field in ("hero_role", "role"):
        raw_r = str(raw_task.get(field) or "").strip().lower()
        if not raw_r:
            continue
        for part in re.split(r"[\s,/|+]+", raw_r):
            if not part:
                continue
            tags.add(part)
            if part in rgr._TANK_SUPPORT_ROLES:
                tags.add("tank_support")
            if part in rgr._HIGH_RES_ROLES or part.startswith("er_"):
                tags.add("high_res")
            if part in rgr._HIGH_EFF_ROLES:
                tags.add("high_eff")
            if part in rgr._AUTO_CRIT_ROLES:
                tags.add("auto_crit")
    return tags


def normalize_mod_task(
    raw: dict[str, Any],
    idx: int = 0,
    *,
    rules: dict[str, Any] | None = None,
    items_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """将 Check #8 / e7_cli mod / 显式 mod_plan.json 条目标准化为统一任务结构。"""
    if not isinstance(raw, dict):
        raise ModSafetyError("INVALID_PLAN", f"计划第 {idx} 项必须为 JSON 对象")
    r = rules if rules is not None else _load_default_rules()
    item_id = str(raw.get("item_id") or raw.get("id") or f"mod-{idx + 1}").strip()
    embedded = raw.get("item") if isinstance(raw.get("item"), dict) else None
    ref_item = embedded or ((items_by_id or {}).get(item_id) if item_id else None) or {}

    gear = _normalize_gear_slot(raw.get("gear") or raw.get("slot") or ref_item.get("gear") or "")
    set_name = _normalize_set_name(raw.get("set") or ref_item.get("set") or "", r)
    level_raw = raw.get("level")
    if level_raw is None:
        level_raw = ge.effective_level(ref_item) if ref_item else 0
    level = _safe_int(level_raw, 0) or 0
    enhance_raw = raw.get("enhance")
    if enhance_raw is None:
        enhance_raw = ref_item.get("enhance")
    enhance = _safe_int(enhance_raw, 0) if enhance_raw is not None else 0
    rank_raw = raw.get("rank") if raw.get("rank") is not None else ref_item.get("rank")
    rank = _normalize_rank(rank_raw, default_if_empty="Epic")

    main_obj = raw.get("main") if raw.get("main") is not None else ref_item.get("main")
    if isinstance(main_obj, dict):
        main_type = _normalize_stat_type(main_obj.get("type") or "")
        main_val = _safe_float(main_obj.get("value"), 0.0) or 0.0
    else:
        main_type = _normalize_stat_type(main_obj or raw.get("main_stat") or "")
        main_val = _safe_float(raw.get("main_value"), 0.0) or 0.0

    raw_subs = raw.get("substats") if raw.get("substats") is not None else ref_item.get("substats") or []
    substats: list[dict[str, Any]] = []
    for s in raw_subs:
        if not isinstance(s, dict):
            continue
        st = _normalize_stat_type(s.get("type") or "")
        sv = _safe_float(s.get("value"), 0.0) or 0.0
        entry: dict[str, Any] = {
            "type": st,
            "value": sv,
            "modified": ge._as_bool(s.get("modified", False)),
        }
        if s.get("rolls") is not None and not isinstance(s.get("rolls"), bool):
            ri = _safe_int(s.get("rolls"), None)
            if ri is not None:
                entry["rolls"] = ri
        substats.append(entry)

    from_stat = _normalize_stat_type(raw.get("from_stat") or raw.get("source_stat") or "")
    to_stat = _normalize_stat_type(raw.get("to_stat") or raw.get("target_stat") or "")
    gem_grade = _normalize_gem_grade(raw.get("gem_grade") or raw.get("grade") or raw.get("mod_grade") or "greater")

    src_sub = next((s for s in substats if s["type"] == from_stat), None)
    src_val_explicit = _safe_float(raw.get("source_value"), None)
    source_value = float(src_sub["value"]) if src_sub is not None else (src_val_explicit or 0.0)
    rolls_explicit = _safe_int(raw.get("source_rolls") if raw.get("source_rolls") is not None else raw.get("rolls"), None)
    if rolls_explicit is not None and rolls_explicit >= 1:
        source_rolls = rolls_explicit
    elif src_sub is not None and src_sub.get("rolls") is not None:
        source_rolls = max(1, int(src_sub["rolls"]))
    elif src_sub is not None:
        source_rolls = max(1, int(ge._est_ref_rolls(src_sub)))
    else:
        source_rolls = 1

    exp_rng = raw.get("expected_range")
    exp_min = _safe_float(raw.get("expected_min"), None)
    exp_max = _safe_float(raw.get("expected_max"), None)
    if (exp_min is None or exp_max is None) and isinstance(exp_rng, (list, tuple)) and len(exp_rng) == 2:
        exp_min = _safe_float(exp_rng[0], exp_min)
        exp_max = _safe_float(exp_rng[1], exp_max)
    if exp_min is None or exp_max is None:
        calc_rng = lookup_expected_mod_range(to_stat, source_rolls, level, gem_grade, rules=r)
        if calc_rng is not None:
            if exp_min is None:
                exp_min = calc_rng[0]
            if exp_max is None:
                exp_max = calc_rng[1]

    exp_val = _safe_float(raw.get("expected_value"), None)
    if exp_val is None and exp_min is not None and exp_max is not None:
        quality = float((r.get("mod_gem") or {}).get("expected_roll_quality", 0.50))
        exp_val = round(exp_min + (exp_max - exp_min) * quality, 2)

    can_recalc = bool(substats) and source_value > 0 and (exp_val is not None and exp_val > 0)
    calc_eff, calc_net = _infer_effective_gs_gain(
        substats,
        from_stat,
        source_value,
        to_stat,
        exp_val or 0.0,
        r,
    )
    has_eff_key = "effective_gs_gain" in raw and raw["effective_gs_gain"] is not None
    raw_eff = _safe_float(raw.get("effective_gs_gain"), None) if has_eff_key else None
    if can_recalc:
        eff_gain = min(raw_eff, calc_eff) if raw_eff is not None else calc_eff
    else:
        eff_gain = raw_eff if has_eff_key else calc_eff

    net_raw_present = any(
        k in raw and raw[k] is not None
        for k in ("net_total_gs_delta", "total_gs_delta", "tot_gs_delta")
    )
    raw_net: float | None = None
    if net_raw_present:
        for k in ("net_total_gs_delta", "total_gs_delta", "tot_gs_delta"):
            if k in raw and raw[k] is not None:
                raw_net = _safe_float(raw[k], None)
                break
    if can_recalc:
        net_delta = min(raw_net, calc_net) if raw_net is not None else calc_net
    else:
        net_delta = raw_net if net_raw_present else calc_net

    allow_speed_raw = raw.get("allow_speed_mod", False)
    allow_speed_mod = isinstance(allow_speed_raw, bool) and allow_speed_raw is True

    r_ge = _ge_rules_arg(r)
    role_tags = sorted(_extract_role_tags(raw))
    hero_role = str(raw.get("hero_role") or raw.get("role") or "").strip()
    min_reserve = ge.get_mod_gem_min_reserve(to_stat, rules=r_ge) if to_stat else int(
        ((r.get("mod_gem") or {}).get("min_reserve") or {}).get("default", 2)
    )

    return {
        "index": idx,
        "item_id": item_id,
        "gear": gear,
        "gear_zh": ge.GEAR_ZH.get(gear, gear),
        "set": set_name,
        "set_zh": ge.set_display_name(set_name, rules=r_ge) if set_name else "",
        "level": level,
        "enhance": enhance,
        "rank": rank,
        "rank_zh": ge.RANK_ZH.get(rank, rank),
        "main": main_type,
        "main_value": main_val,
        "substats": substats,
        "from_stat": from_stat,
        "from_stat_zh": ge.STAT_ZH.get(from_stat, from_stat),
        "from_ui_zh": STAT_UI_ZH.get(from_stat, from_stat),
        "source_value": source_value,
        "source_rolls": source_rolls,
        "to_stat": to_stat,
        "to_stat_zh": ge.STAT_ZH.get(to_stat, to_stat),
        "to_ui_zh": STAT_UI_ZH.get(to_stat, to_stat),
        "gem_grade": gem_grade,
        "expected_min": exp_min,
        "expected_max": exp_max,
        "expected_value": exp_val,
        "effective_gs_gain": eff_gain,
        "net_total_gs_delta": net_delta,
        "calc_effective_gs_gain": calc_eff if can_recalc else None,
        "calc_net_total_gs_delta": calc_net if can_recalc else None,
        "hero": str(raw.get("hero") or ""),
        "hero_zh": str(raw.get("hero_zh") or raw.get("hero") or ""),
        "hero_role": hero_role,
        "role_tags": role_tags,
        "allow_speed_mod": allow_speed_mod,
        "min_reserve": min_reserve,
        "verdict": str(raw.get("verdict") or ""),
        "stop_loss": ge._as_bool(raw.get("stop_loss", False)),
    }


def load_mod_plan(
    plan_path: str,
    *,
    export_path: str = "",
    inventory_path: str = "",
    rules: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int] | None]:
    """加载属性变换石计划 JSON（兼容 Check #8 审计 JSON、tasks 列表或纯数组）及可选库存表。"""
    if not os.path.isfile(plan_path):
        raise FileNotFoundError(f"未找到属性变换石计划文件: {plan_path}")
    with open(plan_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    r = rules if rules is not None else _load_default_rules()

    items_by_id: dict[str, dict[str, Any]] = {}
    if export_path and os.path.isfile(export_path):
        with open(export_path, "r", encoding="utf-8") as ef:
            exp_data = json.load(ef)
        for it in (exp_data.get("items") or ()):
            if isinstance(it, dict) and it.get("id") is not None:
                items_by_id[str(it["id"])] = it

    raw_inv: Any = None
    if isinstance(raw, list):
        raw_tasks = raw
    elif isinstance(raw, dict):
        for inv_key in ("gem_inventory", "inventory", "stock", "mod_gem_inventory"):
            if inv_key in raw and raw[inv_key] is not None:
                raw_inv = raw[inv_key]
                break
        if isinstance(raw.get("tasks"), list):
            raw_tasks = raw["tasks"]
        elif isinstance(raw.get("items"), list):
            raw_tasks = raw["items"]
        elif isinstance(raw.get("mod_gems"), dict) and isinstance(raw["mod_gems"].get("approved"), list):
            raw_tasks = raw["mod_gems"]["approved"]
        elif isinstance(raw.get("mod_gems"), list):
            raw_tasks = raw["mod_gems"]
        elif isinstance(raw.get("approved"), list):
            raw_tasks = raw["approved"]
        else:
            raise ModSafetyError("INVALID_PLAN", f"计划文件缺少 tasks / items / mod_gems 列表: {plan_path}")
    else:
        raise ModSafetyError("INVALID_PLAN", f"计划文件根节点必须为列表或对象: {plan_path}")

    if inventory_path:
        if not os.path.isfile(inventory_path):
            raise FileNotFoundError(f"未找到变换石库存文件: {inventory_path}")
        with open(inventory_path, "r", encoding="utf-8") as inf:
            raw_inv = json.load(inf)

    inventory = _normalize_inventory(raw_inv, r)
    tasks = [normalize_mod_task(item, idx, rules=r, items_by_id=items_by_id) for idx, item in enumerate(raw_tasks)]
    return tasks, inventory


def _check_task_gates_without_inventory(
    task: dict[str, Any],
    *,
    rules: dict[str, Any],
    allow_non_max: bool = False,
) -> list[dict[str, str]]:
    """执行单件任务的 1/2/3/5/6 重硬门禁（不含跨件共享的门禁 4 库存扣减）。"""
    violations: list[dict[str, str]] = []
    mg = rules.get("mod_gem") or {}
    from_stat = task["from_stat"]
    to_stat = task["to_stat"]
    set_name = task["set"]
    gear = task["gear"]
    level = int(task["level"])
    enhance = int(task["enhance"])
    rank = task["rank"]
    substats = task["substats"]

    if gear not in ge.GEAR_ZH:
        violations.append({"gate": "G5", "code": "GATE_INVALID_SLOT", "message": f"未知装备部位: '{gear}'"})
    if not set_name:
        violations.append({"gate": "G2", "code": "GATE_MISSING_SET", "message": "缺少装备套装信息"})
    if from_stat not in STAT_UI_ZH:
        violations.append({"gate": "G5", "code": "GATE_INVALID_FROM_STAT", "message": f"未知源词条: '{from_stat}'"})
    if to_stat not in STAT_UI_ZH:
        violations.append({"gate": "G5", "code": "GATE_INVALID_TO_STAT", "message": f"未知目标词条: '{to_stat}'"})
    if task["gem_grade"] not in VALID_GEM_GRADES:
        violations.append({
            "gate": "G3",
            "code": "GATE_INVALID_GEM_GRADE",
            "message": f"非法变换石品级: '{task['gem_grade']}'（仅支持 greater/lesser）",
        })

    # 门禁 5：源存在性与已改装重洗核验
    src_sub = next((s for s in substats if s["type"] == from_stat), None)
    if len(substats) != 4:
        violations.append({
            "gate": "G5",
            "code": "GATE_SUBSTAT_COUNT_INVALID",
            "message": f"装备当前副词条数为 {len(substats)}，必须为 4 条才允许打石",
        })
    if src_sub is None:
        violations.append({
            "gate": "G5",
            "code": "GATE_SOURCE_MISSING",
            "message": f"源词条 {task['from_stat_zh']} 不存在于装备当前 4 条副词条中",
        })
    else:
        other_subs = [s for s in substats if s is not src_sub]
        other_types = {s["type"] for s in other_subs}
        other_modified = next((s for s in other_subs if ge._as_bool(s.get("modified", False))), None)
        if other_modified is not None:
            om_zh = ge.STAT_ZH.get(other_modified["type"], other_modified["type"])
            violations.append({
                "gate": "G5",
                "code": "GATE_OTHER_SLOT_MODIFIED",
                "message": f"该装备已改装其他词条（{om_zh}），锁定仅可重洗已改装槽位",
            })
        if to_stat in other_types:
            violations.append({
                "gate": "G5",
                "code": "GATE_TARGET_DUPLICATE",
                "message": f"目标词条 {task['to_stat_zh']} 与其余 3 条副词条重复",
            })
        if task["main"] and to_stat == task["main"]:
            violations.append({
                "gate": "G5",
                "code": "GATE_TARGET_DUPLICATE_MAIN",
                "message": f"目标词条 {task['to_stat_zh']} 与装备主属性重复",
            })
        src_is_mod = ge._as_bool(src_sub.get("modified", False))
        if from_stat == to_stat and not src_is_mod:
            violations.append({
                "gate": "G5",
                "code": "GATE_SAME_STAT_UNMODIFIED",
                "message": f"源词条 {task['from_stat_zh']} 未处于已改装状态，禁止原地洗为同名属性",
            })
        elif from_stat == to_stat and src_is_mod:
            exp_v = task.get("expected_value")
            if exp_v is None or float(exp_v) <= float(task["source_value"]):
                violations.append({
                    "gate": "G5",
                    "code": "GATE_NO_IMPROVEMENT_REMOD",
                    "message": f"已改装槽位重洗预期值 {exp_v} 未高于当前值 {task['source_value']}",
                })

    # 门禁 1：禁洗速度硬锁
    if from_stat == "Speed" or to_stat == "Speed":
        min_spd_gain = max(MIN_REMOD_SPEED_GAIN_FLOOR, float(mg.get("min_remod_speed_gain", MIN_REMOD_SPEED_GAIN_FLOOR)))
        src_locked_spd = (
            from_stat == "Speed"
            and to_stat == "Speed"
            and src_sub is not None
            and ge._as_bool(src_sub.get("modified", False))
        )
        exp_v = _safe_float(task.get("expected_value"), None)
        spd_gain = (exp_v - float(task["source_value"])) if exp_v is not None else -1.0
        speed_exempt = bool(task["allow_speed_mod"] and src_locked_spd and spd_gain >= min_spd_gain)
        if not speed_exempt:
            violations.append({
                "gate": "G1",
                "code": "GATE_SPEED_FORBIDDEN",
                "message": (
                    f"禁洗速度硬锁触发（{task['from_stat_zh']}->{task['to_stat_zh']}）；"
                    f"仅当显式 allow_speed_mod=true 且锁定已改装速度槽重洗且预期提升>={min_spd_gain}速时才可豁免"
                ),
            })

    # 门禁 2：尊重套装核心属性 + 部位禁出 + 角色定位保护
    set_protected = set((mg.get("set_protected_stats") or {}).get(set_name) or ())
    if from_stat in set_protected and to_stat != from_stat:
        violations.append({
            "gate": "G2",
            "code": "GATE_SET_PROTECTED_STAT",
            "message": f"禁止洗掉 {task['set_zh']} 核心受保护属性「{task['from_stat_zh']}」",
        })
    slot_forbidden = set((mg.get("slot_forbidden_stats") or {}).get(gear) or ())
    if to_stat in slot_forbidden:
        violations.append({
            "gate": "G2",
            "code": "GATE_SLOT_FORBIDDEN_STAT",
            "message": f"{task['gear_zh']} 部位禁止洗入「{task['to_stat_zh']}」",
        })
    roles = set(task.get("role_tags") or ())
    if "tank_support" in roles and to_stat in rgr._OFFENSE_MOD_TARGETS:
        violations.append({
            "gate": "G2",
            "code": "GATE_ROLE_OFFENSE_ON_SUPPORT",
            "message": f"肉盾/奶妈/辅助定位禁止洗入输出词条「{task['to_stat_zh']}」",
        })
    if "high_res" in roles and from_stat == "EffectResistancePercent" and to_stat != from_stat:
        violations.append({
            "gate": "G2",
            "code": "GATE_ROLE_PROTECTED_RES",
            "message": "高抗定位禁止洗掉效果抗性%",
        })
    if "high_eff" in roles and from_stat == "EffectivenessPercent" and to_stat != from_stat:
        violations.append({
            "gate": "G2",
            "code": "GATE_ROLE_PROTECTED_EFF",
            "message": "高命中/先手控制定位禁止洗掉效果命中%",
        })
    if "auto_crit" in roles and to_stat == "CriticalHitChancePercent":
        violations.append({
            "gate": "G2",
            "code": "GATE_ROLE_CR_ON_AUTOCRIT",
            "message": "必暴/不可暴击角色禁止洗入暴击率%",
        })
    for rtag in roles:
        if rtag in rgr.KIT_PROTECTED_SOURCES and from_stat in rgr.KIT_PROTECTED_SOURCES[rtag] and to_stat != from_stat:
            violations.append({
                "gate": "G2",
                "code": "GATE_ROLE_KIT_PROTECTED",
                "message": f"角色定位({rtag})核心受保护词条「{task['from_stat_zh']}」禁止洗掉",
            })
            break

    # 门禁 3：净收益与总 GS 守卫
    min_eff_gain = max(MIN_EFFECTIVE_GS_GAIN_FLOOR, float(mg.get("min_effective_gs_gain", MIN_EFFECTIVE_GS_GAIN_FLOOR)))
    eff_gain = task.get("effective_gs_gain")
    net_delta = task.get("net_total_gs_delta")
    exp_min = task.get("expected_min")
    exp_max = task.get("expected_max")
    if exp_min is None or exp_max is None or exp_min <= 0 or exp_max < exp_min:
        violations.append({
            "gate": "G3",
            "code": "GATE_INVALID_EXPECTED_RANGE",
            "message": f"预期变换数值区间非法: [{exp_min}, {exp_max}]",
        })
    if eff_gain is None or float(eff_gain) < min_eff_gain:
        violations.append({
            "gate": "G3",
            "code": "GATE_INSUFFICIENT_GS_GAIN",
            "message": f"有效 GS 增益 {eff_gain} < {min_eff_gain:.1f}，不符合打石门槛",
        })
    calc_net = task.get("calc_net_total_gs_delta")
    if (
        net_delta is None
        or float(net_delta) < MIN_NET_TOTAL_GS_DELTA_FLOOR
        or (calc_net is not None and float(calc_net) < MIN_NET_TOTAL_GS_DELTA_FLOOR)
    ):
        violations.append({
            "gate": "G3",
            "code": "GATE_NEGATIVE_TOTAL_GS",
            "message": (
                f"净总 GS 变化 {net_delta} (重算={calc_net}) < "
                f"{MIN_NET_TOTAL_GS_DELTA_FLOOR:.1f}，违反零负总 GS 守卫"
            ),
        })

    # 门禁 6：等级、强化、品质与止损装守卫
    if level < MIN_ALLOWED_LEVEL:
        violations.append({
            "gate": "G6",
            "code": "GATE_LOW_LEVEL",
            "message": f"Lv{level} <= 84 装备严禁使用属性变换石",
        })
    if rank not in VALID_RANKS:
        violations.append({
            "gate": "G6",
            "code": "GATE_LOW_RANK",
            "message": f"品质 {task['rank_zh']}({rank}) 不满足红/紫装门槛，严禁打石",
        })
    if enhance < MAX_ENHANCE_LEVEL:
        if not allow_non_max or enhance < MIN_NON_MAX_ENHANCE:
            violations.append({
                "gate": "G6",
                "code": "GATE_NOT_MAX_ENHANCE",
                "message": f"强化等级 +{enhance} 未满 +15（仅显式 --allow-non-max 且 >=+{MIN_NON_MAX_ENHANCE} 才允许）",
            })
    if task["stop_loss"] or str(task["verdict"]).startswith("❌"):
        violations.append({
            "gate": "G6",
            "code": "GATE_STOPLOSS_GEAR",
            "message": f"装备已标记止损装（{task['verdict'] or 'stop_loss=true'}），严禁浪费变换石",
        })
    elif len(substats) == 4 and gear in ge.GEAR_ZH and set_name and level >= MIN_ALLOWED_LEVEL and rank in VALID_RANKS:
        eval_item = {
            "gear": gear,
            "set": set_name,
            "rank": rank,
            "level": level,
            "enhance": enhance,
            "main": {"type": task["main"], "value": task["main_value"]},
            "substats": substats,
        }
        ev = ge.evaluate_piece(eval_item, rules=_ge_rules_arg(rules))
        if str(ev.get("verdict") or "").startswith("❌"):
            violations.append({
                "gate": "G6",
                "code": "GATE_STOPLOSS_GEAR",
                "message": f"装备经单一规则真源判定为止损装（{ev['verdict']}），严禁打石",
            })

    return violations


def validate_mod_plan(
    tasks: list[dict[str, Any]],
    *,
    gem_inventory: dict[str, int] | None = None,
    rules: dict[str, Any] | None = None,
    allow_non_max: bool = False,
) -> dict[str, Any]:
    """执行全批次 6 重前置硬门禁校验 + 逐颗库存扣减模拟（0 点击）。"""
    r = rules if rules is not None else _load_default_rules()
    r_ge = _ge_rules_arg(r)
    sim_inv: dict[str, int] | None = dict(gem_inventory) if gem_inventory is not None else None
    initial_inv: dict[str, int] | None = dict(gem_inventory) if gem_inventory is not None else None
    bucket_planned: dict[str, int] = {}
    bucket_meta: dict[str, dict[str, Any]] = {}

    approved: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    task_results: list[dict[str, Any]] = []

    for task in tasks:
        violations = _check_task_gates_without_inventory(task, rules=r, allow_non_max=allow_non_max)
        min_res = ge.get_mod_gem_min_reserve(task["to_stat"], rules=r_ge) if task["to_stat"] else 2
        stock_before: int | None = None
        stock_after: int | None = None
        bucket_key = f"{task['set']}:{task['to_stat']}"

        if sim_inv is not None:
            bucket_key, stock_before = resolve_inventory_bucket(
                sim_inv,
                task["set"],
                task["to_stat"],
                task["gem_grade"],
            )
            bucket_meta.setdefault(
                bucket_key,
                {
                    "bucket": bucket_key,
                    "set": task["set"],
                    "set_zh": task["set_zh"],
                    "stat": task["to_stat"],
                    "stat_zh": task["to_stat_zh"],
                    "initial_stock": int((initial_inv or {}).get(bucket_key, stock_before)),
                    "min_reserve": min_res,
                },
            )
            if stock_before - GEM_COST_PER_MOD < min_res:
                violations.append({
                    "gate": "G4",
                    "code": "GATE_BELOW_MIN_RESERVE",
                    "message": (
                        f"库存预留底线拦截：{task['set_zh']}·{task['to_stat_zh']} 当前模拟余量 {stock_before}，"
                        f"消耗 1 颗后剩余 {stock_before - 1} < min_reserve({min_res})"
                    ),
                })

        entry = {
            **task,
            "min_reserve": min_res,
            "stock_bucket": bucket_key,
            "stock_before_sim": stock_before,
            "stock_after_sim": stock_before,
            "preflight_ok": len(violations) == 0,
            "violations": violations,
        }
        if not violations:
            if sim_inv is not None:
                stock_after = int(stock_before or 0) - GEM_COST_PER_MOD
                sim_inv[bucket_key] = stock_after
                bucket_planned[bucket_key] = bucket_planned.get(bucket_key, 0) + GEM_COST_PER_MOD
                entry["stock_after_sim"] = stock_after
            approved.append(entry)
        else:
            rejected.append(entry)
        task_results.append(entry)

    inventory_table: list[dict[str, Any]] = []
    if sim_inv is not None and initial_inv is not None:
        all_keys = list(dict.fromkeys([*bucket_meta.keys(), *initial_inv.keys()]))
        for bkey in all_keys:
            meta = bucket_meta.get(bkey)
            if meta is None:
                parts = bkey.split(":")
                sn = parts[0] if len(parts) >= 2 else ""
                st = parts[1] if len(parts) >= 2 else parts[0]
                mres = ge.get_mod_gem_min_reserve(st, rules=r_ge) if st in STAT_UI_ZH else 2
                meta = {
                    "bucket": bkey,
                    "set": sn,
                    "set_zh": ge.set_display_name(sn, rules=r_ge) if sn else "通用",
                    "stat": st,
                    "stat_zh": ge.STAT_ZH.get(st, st),
                    "initial_stock": int(initial_inv.get(bkey, 0)),
                    "min_reserve": mres,
                }
            used = bucket_planned.get(bkey, 0)
            rem = int(sim_inv.get(bkey, meta["initial_stock"]))
            inventory_table.append({
                **meta,
                "planned_use": used,
                "remaining_stock": rem,
                "reserve_ok": rem >= meta["min_reserve"],
            })

    return {
        "all_passed": len(rejected) == 0,
        "approved": approved,
        "rejected": rejected,
        "task_results": task_results,
        "simulated_inventory_after": sim_inv,
        "inventory_table": inventory_table,
    }


def _stat_pair_in_text(stat_type: str, val_tok: str, raw_text: str, compact_text: str) -> bool:
    """校验官方简体中文属性名 + 对应数值成对命中（带数字和百分号边界保护）。"""
    aliases = STAT_UI_ALIASES.get(stat_type, (STAT_UI_ZH.get(stat_type, stat_type),))
    val_clean = _strip_thousand_commas(_compact_text(val_tok))
    if not val_clean:
        return False
    raw_norm = _strip_thousand_commas(raw_text)
    compact_norm = _strip_thousand_commas(compact_text)
    val_esc = re.escape(val_clean).replace(r"\%", r"[%％]").replace("％", r"[%％]")
    val_suffix = r"(?![\d%％])" if val_clean[-1].isdigit() else ""
    for alias in aliases:
        name_clean = _compact_text(alias)
        if not name_clean:
            continue
        pat_raw = re.compile(
            f"{re.escape(name_clean)}(?:\\s*[（(]\\s*\\d\\s*[)）])?[\\s|｜:：+]*{val_esc}{val_suffix}"
        )
        pat_compact = re.compile(
            f"{re.escape(name_clean)}(?:[（(]\\d[)）])?[|｜:：+]*{val_esc}{val_suffix}"
        )
        if pat_raw.search(raw_norm) or pat_compact.search(compact_norm):
            return True
    return False


def _stat_name_in_text(stat_type: str, compact_text: str) -> bool:
    aliases = STAT_UI_ALIASES.get(stat_type, (STAT_UI_ZH.get(stat_type, stat_type),))
    return any(_compact_text(alias) in compact_text for alias in aliases if alias)


def _gem_card_matches_stat(stat_type: str, compact_text: str) -> bool:
    """区分百分比与固定值变换石卡片：_PCT_STATS 须含 %/％，_FLAT_STATS 须排除 %/％。"""
    if not _stat_name_in_text(stat_type, compact_text):
        return False
    has_pct = ("%" in compact_text) or ("％" in compact_text)
    if stat_type in _PCT_STATS:
        return has_pct
    if stat_type in _FLAT_STATS:
        return not has_pct
    return True


def verify_mod_page_header(text: str) -> tuple[bool, list[str]]:
    """在页守卫校验：顶部 OCR 必须包含「属性转换」。"""
    compact = _compact_text(text)
    missing = [kw for kw in PAGE_GUARD_REQUIRED_KEYWORDS if kw not in compact]
    return len(missing) == 0, missing


def verify_quintuple_card(
    card_text: str,
    task: dict[str, Any],
    *,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """核对装备五元组：部位 + 套装 + 主属性 + 4/4 副属性 + 强化等级。"""
    raw = str(card_text or "").strip()
    compact = _compact_text(raw)

    # 1) 部位
    gear_aliases = GEAR_UI_ALIASES.get(task["gear"], (task["gear_zh"],))
    ok_gear = any(_compact_text(a) in compact for a in gear_aliases if a)

    # 2) 套装
    set_zh = task.get("set_zh") or ge.set_display_name(task["set"], rules=_ge_rules_arg(rules))
    set_tokens = [set_zh]
    if set_zh.endswith("套") and not set_zh.endswith("套装"):
        set_tokens.append(f"{set_zh}装")
        set_tokens.append(set_zh[:-1])
    for alias, eng in bf._SET_ALIASES.items():
        if eng == task["set"]:
            set_tokens.append(alias)
    ok_set = any(_compact_text(tok) in compact for tok in set_tokens if tok)

    # 3) 主属性
    main_val_tok = _format_ui_stat_value(task["main"], task["main_value"])
    ok_main = bool(task["main"] and main_val_tok) and _stat_pair_in_text(
        task["main"],
        main_val_tok,
        raw,
        compact,
    )

    # 4) 4/4 副属性
    matched_subs: list[str] = []
    missing_subs: list[str] = []
    for sub in task["substats"]:
        st = sub["type"]
        vt = _format_ui_stat_value(st, sub["value"])
        lbl = f"{STAT_UI_ZH.get(st, st)}:{vt}"
        if vt and _stat_pair_in_text(st, vt, raw, compact):
            matched_subs.append(lbl)
        else:
            missing_subs.append(lbl)
    ok_substats = len(task["substats"]) == 4 and len(matched_subs) == 4 and len(missing_subs) == 0

    # 5) 强化等级
    target_enh = int(task["enhance"])
    found_enhs = [int(m.group(1)) for m in _ENHANCE_RE.finditer(raw)]
    ok_enhance = target_enh in found_enhs

    return {
        "ok": bool(ok_gear and ok_set and ok_main and ok_substats and ok_enhance),
        "ok_gear": ok_gear,
        "ok_set": ok_set,
        "ok_main": ok_main,
        "ok_substats": ok_substats,
        "matched_substats": matched_subs,
        "missing_substats": missing_subs,
        "ok_enhance": ok_enhance,
        "found_enhances": found_enhs,
    }


def detect_substat_row_highlight_bgr(bgr_frame: Any, row_idx: int) -> bool:
    """像素检测「属性转换」左侧源词条行是否呈高亮选中态（青蓝/金亮外框）。"""
    rois = MOD_COORDS["substat_highlight_rois"]
    if row_idx < 0 or row_idx >= len(rois) or bgr_frame is None:
        return False
    crop = fd.crop_roi(bgr_frame, rois[row_idx])
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return False
        h, w = crop.shape[:2]
        if h < 6 or w < 6:
            return False
        strips = [crop[:3, :, :], crop[-3:, :, :], crop[:, :3, :], crop[:, -3:, :]]
        hit_edges = 0
        for st in strips:
            b = st[:, :, 0].astype(np.int16)
            g = st[:, :, 1].astype(np.int16)
            r = st[:, :, 2].astype(np.int16)
            cyan_mask = (b - r >= 15) & (g >= 80) & (b >= 110)
            gold_mask = (r - b >= 35) & (r >= 170) & (g >= 130)
            ratio = float((cyan_mask | gold_mask).sum()) / float(max(1, b.size))
            if ratio >= 0.22:
                hit_edges += 1
        return hit_edges >= 2
    if isinstance(crop, list) and crop and isinstance(crop[0], list):
        h = len(crop)
        w = len(crop[0])
        if h < 6 or w < 6:
            return False
        strips_py = [
            [px for row in crop[:3] for px in row],
            [px for row in crop[-3:] for px in row],
            [row[x] for row in crop for x in range(3)],
            [row[x] for row in crop for x in range(w - 3, w)],
        ]
        hit_edges = 0
        for pts in strips_py:
            hits = sum(
                1 for b, g, r in pts
                if ((b - r >= 15 and g >= 80 and b >= 110) or (r - b >= 35 and r >= 170 and g >= 130))
            )
            if hits / max(1, len(pts)) >= 0.22:
                hit_edges += 1
        return hit_edges >= 2
    return False


def verify_source_row_selected(
    row_text: str,
    is_highlighted: bool,
    from_stat: str,
    source_value: float,
) -> dict[str, Any]:
    """核验源词条已被选中：像素高亮 + OCR 命中源词条名值。"""
    raw = str(row_text or "").strip()
    compact = _compact_text(raw)
    val_tok = _format_ui_stat_value(from_stat, source_value)
    ok_ocr = bool(val_tok) and _stat_pair_in_text(from_stat, val_tok, raw, compact)
    return {
        "ok": bool(is_highlighted and ok_ocr),
        "is_highlighted": bool(is_highlighted),
        "ok_ocr": ok_ocr,
        "row_text": raw,
    }


def parse_gem_stock_ocr(text: str) -> int | None:
    """解析实机游戏内当前变换石实时库存数，不可解析一律返回 None（Fail-Closed）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    norm = _strip_thousand_commas(raw)
    for pat in _STOCK_PATTERNS:
        m = pat.search(norm)
        if m:
            try:
                val = int(m.group(1))
                if val >= 0:
                    return val
            except ValueError:
                continue
    return None


def parse_gold_amount(text: str) -> int | None:
    """解析顶栏金币余额（支持千分位逗号）。"""
    m = _GOLD_RE.search(str(text or ""))
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _expected_range_in_text(to_stat: str, exp_min: float, exp_max: float, raw_text: str, compact_text: str) -> bool:
    """校验弹窗内预期变换区间（如 5%~9% / 5% - 9% / 44~58）与计划完全一致。"""
    lo_i = int(round(exp_min))
    hi_i = int(round(exp_max))
    pct = r"[%％]" if to_stat in _PCT_STATS else ""
    pct_opt = r"[%％]?" if to_stat in _PCT_STATS else ""
    raw_norm = _strip_thousand_commas(raw_text)
    compact_norm = _strip_thousand_commas(compact_text)
    pat = re.compile(
        rf"(?<!\d){lo_i}{pct_opt}\s*(?:~|～|-|—|至|到)\s*{hi_i}{pct}(?![\d%％])"
    )
    return bool(pat.search(raw_norm) or pat.search(compact_norm))


def verify_mod_confirm_popup(popup_raw: str, task: dict[str, Any]) -> dict[str, Any]:
    """最终确认弹窗全量 OCR 核验（M3 Fail-Closed）：源名+目标名+消耗1+预期区间+零禁词。"""
    raw = str(popup_raw or "").strip()
    compact = _compact_text(raw)

    ok_source = _stat_name_in_text(task["from_stat"], compact)
    ok_target = _stat_name_in_text(task["to_stat"], compact)

    norm_raw = _strip_thousand_commas(raw)
    has_cost_one = any(p.search(norm_raw) or p.search(compact) for p in _GEM_COST_ONE_PATTERNS)
    has_cost_other = any(p.search(norm_raw) or p.search(compact) for p in _GEM_COST_NON_ONE_PATTERNS)
    ok_cost = bool(has_cost_one and not has_cost_other)

    exp_min = task.get("expected_min")
    exp_max = task.get("expected_max")
    ok_range = (
        exp_min is not None
        and exp_max is not None
        and _expected_range_in_text(task["to_stat"], float(exp_min), float(exp_max), raw, compact)
    )

    forbidden_hits = [kw for kw in CONFIRM_POPUP_FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0

    ok_speed_guard = True
    if not task.get("allow_speed_mod", False):
        if task["from_stat"] == "Speed" or task["to_stat"] == "Speed":
            ok_speed_guard = False
        elif re.search(r"速度\s*(?:->|→|▶|变为|转换为)|(?:->|→|▶|变为|转换为)\s*速度", compact):
            ok_speed_guard = False

    passed = bool(ok_source and ok_target and ok_cost and ok_range and ok_no_forbidden and ok_speed_guard)
    missing_fields: list[str] = []
    if not ok_source:
        missing_fields.append(f"source_stat({task['from_ui_zh']})")
    if not ok_target:
        missing_fields.append(f"target_stat({task['to_ui_zh']})")
    if not ok_cost:
        missing_fields.append("gem_cost_1")
    if not ok_range:
        missing_fields.append(f"expected_range({exp_min}~{exp_max})")
    if not ok_no_forbidden:
        missing_fields.append(f"forbidden({','.join(forbidden_hits)})")
    if not ok_speed_guard:
        missing_fields.append("speed_guard")

    return {
        "ok": passed,
        "ok_source": ok_source,
        "ok_target": ok_target,
        "ok_cost": ok_cost,
        "ok_range": ok_range,
        "ok_no_forbidden": ok_no_forbidden,
        "ok_speed_guard": ok_speed_guard,
        "forbidden_hits": forbidden_hits,
        "missing_fields": missing_fields,
        "popup_text": raw,
    }


def parse_mod_result_value(
    result_raw: str,
    to_stat: str,
    expected_min: float | None = None,
    expected_max: float | None = None,
) -> dict[str, Any]:
    """回读属性转换落定后的新词条数值与完成态。"""
    raw = str(result_raw or "").strip()
    compact = _compact_text(raw)
    has_done_kw = any(kw in compact for kw in DONE_KEYWORDS)
    norm_raw = _strip_thousand_commas(raw)
    pct_req = r"[%％]" if to_stat in _PCT_STATS else r"(?![%％])"
    aliases = STAT_UI_ALIASES.get(to_stat, (STAT_UI_ZH.get(to_stat, to_stat),))

    new_val: float | None = None
    for alias in aliases:
        pat = re.compile(
            rf"{re.escape(alias)}[\s|｜:：+]*(\d{{1,4}}){pct_req}(?!\d)"
        )
        matches = [float(m.group(1)) for m in pat.finditer(norm_raw)]
        if matches:
            in_rng = [
                v for v in matches
                if (expected_min is None or v >= float(expected_min))
                and (expected_max is None or v <= float(expected_max))
            ]
            new_val = in_rng[-1] if in_rng else matches[-1]
            break

    in_expected_range = (
        new_val is not None
        and (expected_min is None or new_val >= float(expected_min))
        and (expected_max is None or new_val <= float(expected_max))
    )
    return {
        "settled": bool(has_done_kw or in_expected_range),
        "has_done_keyword": has_done_kw,
        "new_value": new_val,
        "in_expected_range": in_expected_range,
        "raw_text": raw,
    }


def select_discriminative_substat(task: dict[str, Any]) -> str:
    """选取背包内置筛选最具区分度的副属性：优先速度(>=5)，否则取最高值副属性。"""
    subs = [s for s in (task.get("substats") or []) if s.get("type") in bf.STAT_FILTER_COORDS]
    if not subs:
        return ""
    spd = next((s for s in subs if s["type"] == "Speed" and float(s.get("value", 0)) >= 5.0), None)
    if spd is not None:
        return "Speed"
    best = max(subs, key=lambda s: (int(s.get("rolls", 1)), float(s.get("value", 0))))
    return str(best["type"])


def build_bag_search_tap_plan(task: dict[str, Any]) -> list[dict[str, Any]]:
    """复用 bag_finder.build_filter_tap_plan 生成背包直达目标装备的筛选点击计划。"""
    set_arg = task["set"] if task["set"] in bf.SET_FILTER_COORDS else None
    main_arg = task["main"] if task["main"] in bf.STAT_FILTER_COORDS else None
    sub_key = select_discriminative_substat(task)
    sub_arg = sub_key if sub_key in bf.STAT_FILTER_COORDS else None
    return bf.build_filter_tap_plan(
        set_name=set_arg,
        main_stat=main_arg,
        substat=sub_arg,
        view="detail",
        hide_equipped=False,
        hide_max=False,
    )


def load_checkpoint(path: str) -> dict[str, Any]:
    """加载断点续跑 checkpoint JSON（缺失时返回标准空结构）。"""
    empty: dict[str, Any] = {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "completed": {},
        "skipped": {},
        "stopped": {},
        "inventory_after": {},
        "updated_at": "",
    }
    if not path or not os.path.isfile(path):
        return empty
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ModSafetyError("INVALID_CHECKPOINT", f"checkpoint 文件必须为 JSON 对象: {path}")
    for k, default in empty.items():
        data.setdefault(k, dict(default) if isinstance(default, dict) else default)
    return data


def save_checkpoint(path: str, checkpoint: dict[str, Any]) -> str:
    """原子落盘 checkpoint JSON（临时文件 + os.replace）。"""
    payload = dict(checkpoint)
    payload["schema_version"] = CHECKPOINT_SCHEMA_VERSION
    payload["updated_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    return _atomic_write_json(path, payload)


class ModDriver(Protocol):
    """属性变换石打石驱动协议（实机 ADB 与离线 FakeDriver 共享契约）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.4, label: str = "") -> None:
        ...

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.4,
        label: str = "",
    ) -> None:
        ...

    def read_header_text(self) -> str:
        ...

    def read_bag_detail_text(self) -> str:
        ...

    def read_substat_row_text(self, row_idx: int) -> str:
        ...

    def is_substat_row_highlighted(self, row_idx: int) -> bool:
        ...

    def read_gem_card_text(self, cell_idx: int) -> str:
        ...

    def read_gem_stock_text(self) -> str:
        ...

    def read_popup_text(self) -> str:
        ...

    def read_result_text(self) -> str:
        ...

    def read_gold_text(self) -> str:
        ...


class AdbModDriver:
    """基于公共高速驱动 e7_fast_driver 的属性变换石实机驱动（nemu_ipc + 持久 adb + 分级 OCR）。"""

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
        disc = fd.discover_adb_and_nemu(adb_path=adb, nemu_folder=nemu_folder, serial=serial)
        self.adb = str(disc["adb_path"] or "adb")
        self.serial = str(disc["serial"] or "")
        self.nemu_folder = str(disc["nemu_folder"] or "") or fd.resolve_nemu_folder(nemu_folder, self.adb)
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
            fallback_name="mod_fallback.png",
        )
        self._shell: fd.PersistentAdbShell | None = shell
        self._frame_path = ""
        self._bgr_cache: Any = None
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

    def __enter__(self) -> AdbModDriver:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def verify_environment(self) -> None:
        if not self.serial:
            raise ModSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise ModSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise ModSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        self._frame_seq += 1
        bgr = self._capturer.snap()
        if bgr is not None:
            w, h = fd.frame_size(bgr)
            if (w, h) != ac.EXPECTED_RESOLUTION:
                raise ModSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
            self._bgr_cache = bgr
            self._gray_cache = None
            self._frame_path = self._capturer.last_path or f"nemu_ram_{self._frame_seq:04d}"
            return self._frame_path
        shot_path = self._capturer.last_path
        if not shot_path:
            os.makedirs(self.out_dir, exist_ok=True)
            shot = os.path.join(self.out_dir, f"mod_{self._frame_seq:04d}.png")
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
            raise ModSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._bgr_cache = None
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.4, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.4,
        label: str = "",
    ) -> None:
        self._get_shell().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def _ensure_frame(self) -> None:
        if self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()

    def _ocr_roi(self, roi: tuple[int, int, int, int], *, single_line: bool = False) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._bgr_cache is not None:
            if single_line:
                fast = self._ocr.ocr_line(self._bgr_cache, roi)
                if fast:
                    return fast
            return self._ocr.ocr_full(self._bgr_cache, roi)
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def read_header_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["header_roi"], single_line=True)

    def read_bag_detail_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["bag_detail_roi"], single_line=False)

    def read_substat_row_text(self, row_idx: int) -> str:
        rois = MOD_COORDS["substat_row_rois"]
        if row_idx < 0 or row_idx >= len(rois):
            return ""
        return self._ocr_roi(rois[row_idx], single_line=True)

    def is_substat_row_highlighted(self, row_idx: int) -> bool:
        self._ensure_frame()
        return detect_substat_row_highlight_bgr(self._bgr_cache, row_idx)

    def read_gem_card_text(self, cell_idx: int) -> str:
        xs = MOD_COORDS["gem_grid_xs"]
        ys = MOD_COORDS["gem_grid_ys"]
        cols = len(xs)
        row_i, col_i = divmod(cell_idx, cols)
        if row_i >= len(ys):
            return ""
        cx, cy = xs[col_i], ys[row_i]
        hw, hh = MOD_COORDS["gem_card_half"]
        return self._ocr_roi((cx - hw, cy - hh, cx + hw, cy + hh), single_line=False)

    def read_gem_stock_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["gem_stock_roi"], single_line=True)

    def read_popup_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["popup_roi"], single_line=False)

    def read_result_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["result_roi"], single_line=False)

    def read_gold_text(self) -> str:
        return self._ocr_roi(MOD_COORDS["gold_roi"], single_line=True)


class ModStateMachine:
    """属性变换石 6 重门禁 + 全量弹窗核验确定性状态机（默认 dry_run=True，0 点击）。"""

    def __init__(
        self,
        tasks: list[dict[str, Any]],
        driver: ModDriver | None = None,
        *,
        gem_inventory: dict[str, int] | None = None,
        rules: dict[str, Any] | None = None,
        dry_run: bool = True,
        allow_non_max: bool = False,
        allow_partial: bool = False,
        checkpoint_path: str = "",
        audit_log: str = "",
        out_dir: str = "",
        wave_label: str = "",
        max_bag_pages: int = MAX_BAG_PAGES,
        max_gem_pages: int = MAX_GEM_PAGES,
        max_settle_polls: int = DEFAULT_SETTLE_MAX_POLLS,
        poll_interval_s: float = DEFAULT_SETTLE_POLL_INTERVAL_S,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rules = rules if rules is not None else ge.load_gear_rules()
        self.tasks = [
            t if ("from_ui_zh" in t and "min_reserve" in t) else normalize_mod_task(t, i, rules=self.rules)
            for i, t in enumerate(tasks)
        ]
        self.driver = driver
        self.gem_inventory = _normalize_inventory(gem_inventory, self.rules) if gem_inventory is not None else None
        self.dry_run = bool(dry_run)
        self.allow_non_max = bool(allow_non_max)
        self.allow_partial = bool(allow_partial)
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.wave_label = str(wave_label or "").strip()
        self.max_bag_pages = max(1, min(MAX_BAG_PAGES, int(max_bag_pages)))
        self.max_gem_pages = max(1, min(MAX_GEM_PAGES, int(max_gem_pages)))
        self.max_settle_polls = max(1, int(max_settle_polls))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        self.progress_callback = progress_callback
        self.sleep_fn = sleep_fn

        self.checkpoint = load_checkpoint(self.checkpoint_path) if self.checkpoint_path else {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "completed": {},
            "skipped": {},
            "stopped": {},
            "inventory_after": {},
            "updated_at": "",
        }
        self.preflight: dict[str, Any] = {}
        self.executed: list[dict[str, Any]] = []
        self.skipped_checkpoint: list[dict[str, Any]] = []
        self.skipped_not_found: list[dict[str, Any]] = []
        self.stopped_reserve: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.last_audit_files: tuple[str, str] | None = None
        self._started_mono: float | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.4, label: str = "") -> None:
        if self.dry_run:
            raise ModSafetyError(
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
        wait_s: float = 0.4,
        label: str = "",
    ) -> bool:
        if self.dry_run:
            raise ModSafetyError(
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

    def _emit_progress(self, event: dict[str, Any]) -> None:
        if self.progress_callback is not None:
            self.progress_callback(dict(event))

    def _persist_checkpoint(self, live_inventory: dict[str, int] | None = None) -> None:
        if not self.checkpoint_path:
            return
        if live_inventory is not None:
            self.checkpoint["inventory_after"] = dict(live_inventory)
        save_checkpoint(self.checkpoint_path, self.checkpoint)

    def _assert_on_mod_page(self, item_id: str) -> None:
        assert self.driver is not None
        self.driver.refresh_frame()
        header = str(self.driver.read_header_text() or "").strip()
        ok, missing = verify_mod_page_header(header)
        if not ok:
            raise ModSafetyError(
                "PAGE_GUARD_FAILED",
                f"目标 {item_id} 当前不在「属性转换」页面（顶栏缺少 {missing}，实读 '{header}'），已 Fail-Closed 熔断",
                {"item_id": item_id, "missing": missing, "header_text": header},
            )

    def _find_gear_in_bag_and_enter_mod(self, task: dict[str, Any]) -> bool:
        """复用 bag_finder 筛选直达目标装备，核对五元组后点击进入「属性转换」。"""
        assert self.driver is not None
        tap_plan = build_bag_search_tap_plan(task)
        for step in tap_plan:
            self._safe_tap(step["xy"], wait_s=float(step.get("wait_s", 0.35)), label=f"bag_filter:{step['step']}")

        card_xs = bf.DETAIL_GRID["card_x"]
        row_ys = [row["main"] for row in bf.DETAIL_GRID["row_y"]]
        sx1, sy1, sx2, sy2, s_dur = MOD_COORDS["bag_grid_swipe_down"]
        seen_cards: set[str] = set()

        for page_i in range(self.max_bag_pages):
            page_new = 0
            for gy in row_ys:
                for gx in card_xs:
                    self._safe_tap((gx, gy), wait_s=0.30, label=f"bag_card:p{page_i + 1}:{gx},{gy}")
                    self.driver.refresh_frame()
                    detail_txt = str(self.driver.read_bag_detail_text() or "").strip()
                    if not detail_txt:
                        continue
                    key = _compact_text(detail_txt)
                    if key in seen_cards:
                        continue
                    seen_cards.add(key)
                    page_new += 1
                    chk = verify_quintuple_card(detail_txt, task, rules=self.rules)
                    if chk["ok"]:
                        self._safe_tap(MOD_COORDS["enter_mod_btn"], wait_s=0.50, label=f"enter_mod:{task['item_id']}")
                        self._assert_on_mod_page(task["item_id"])
                        return True
            if page_new == 0:
                break
            if page_i + 1 < self.max_bag_pages:
                if not self._safe_swipe((sx1, sy1), (sx2, sy2), duration_ms=s_dur, wait_s=0.40, label="bag_swipe_down"):
                    break
        return False

    def _select_source_substat(self, task: dict[str, Any]) -> int:
        """选定源词条并像素 + OCR 双重确认高亮。"""
        assert self.driver is not None
        centers = MOD_COORDS["substat_row_centers"]
        for row_idx, center_xy in enumerate(centers):
            self.driver.refresh_frame()
            row_txt = str(self.driver.read_substat_row_text(row_idx) or "").strip()
            val_tok = _format_ui_stat_value(task["from_stat"], task["source_value"])
            if not _stat_pair_in_text(task["from_stat"], val_tok, row_txt, _compact_text(row_txt)):
                continue
            self._safe_tap(center_xy, wait_s=0.35, label=f"select_source_row:{row_idx}:{task['from_stat']}")
            self.driver.refresh_frame()
            highlighted = bool(self.driver.is_substat_row_highlighted(row_idx))
            confirm_txt = str(self.driver.read_substat_row_text(row_idx) or "").strip()
            sel_chk = verify_source_row_selected(confirm_txt, highlighted, task["from_stat"], task["source_value"])
            if not sel_chk["ok"]:
                raise ModSafetyError(
                    "SOURCE_HIGHLIGHT_FAILED",
                    f"目标 {task['item_id']} 源词条行 {row_idx} 未通过像素高亮+OCR 双重确认",
                    {"item_id": task["item_id"], "row_idx": row_idx, **sel_chk},
                )
            return row_idx
        raise ModSafetyError(
            "SOURCE_ROW_NOT_FOUND",
            f"目标 {task['item_id']} 在属性转换页未找到源词条 {task['from_ui_zh']}:{task['source_value']}",
            {"item_id": task["item_id"], "from_stat": task["from_stat"], "source_value": task["source_value"]},
        )

    def _select_target_gem_and_verify_stock(self, task: dict[str, Any]) -> tuple[int, int]:
        """选定目标品级与目标属性变换石，并执行实机 OCR 库存底线校验（ocr_stock - 1 >= min_reserve）。"""
        assert self.driver is not None
        grade_tab_xy = MOD_COORDS["gem_grade_tabs"][task["gem_grade"]]
        self._safe_tap(grade_tab_xy, wait_s=0.30, label=f"gem_grade:{task['gem_grade']}")

        xs = MOD_COORDS["gem_grid_xs"]
        ys = MOD_COORDS["gem_grid_ys"]
        sx1, sy1, sx2, sy2, s_dur = MOD_COORDS["gem_swipe_down"]
        grade_zh = "上级" if task["gem_grade"] == "greater" else "下级"

        matched_cell = -1
        for page_i in range(self.max_gem_pages):
            self.driver.refresh_frame()
            for r_i, gy in enumerate(ys):
                for c_i, gx in enumerate(xs):
                    cell_idx = r_i * len(xs) + c_i
                    card_txt = str(self.driver.read_gem_card_text(cell_idx) or "").strip()
                    if not card_txt:
                        continue
                    compact = _compact_text(card_txt)
                    has_stat = _gem_card_matches_stat(task["to_stat"], compact)
                    has_wrong_grade = ("下级" in compact if task["gem_grade"] == "greater" else "上级" in compact)
                    has_grade = (grade_zh in compact) or (not has_wrong_grade)
                    if has_stat and has_grade:
                        self._safe_tap(
                            (gx, gy),
                            wait_s=0.35,
                            label=f"select_gem:{task['to_stat']}:{task['gem_grade']}:c{cell_idx}",
                        )
                        matched_cell = cell_idx
                        break
                if matched_cell >= 0:
                    break
            if matched_cell >= 0:
                break
            if page_i + 1 < self.max_gem_pages:
                if not self._safe_swipe((sx1, sy1), (sx2, sy2), duration_ms=s_dur, wait_s=0.40, label="gem_swipe_down"):
                    break

        if matched_cell < 0:
            raise ModSafetyError(
                "TARGET_GEM_NOT_FOUND",
                f"目标 {task['item_id']} 未找到 {task['set_zh']} {grade_zh}{task['to_ui_zh']} 变换石",
                {"item_id": task["item_id"], "to_stat": task["to_stat"], "gem_grade": task["gem_grade"]},
            )

        self.driver.refresh_frame()
        stock_raw = str(self.driver.read_gem_stock_text() or "").strip()
        ocr_stock = parse_gem_stock_ocr(stock_raw)
        if ocr_stock is None:
            raise ModSafetyError(
                "OCR_STOCK_UNREADABLE",
                f"目标 {task['item_id']} 无法从 OCR 读取变换石实时库存（实读 '{stock_raw}'），Fail-Closed 中止",
                {"item_id": task["item_id"], "stock_raw": stock_raw},
            )
        return matched_cell, ocr_stock

    def _execute_single_mod(
        self,
        task: dict[str, Any],
        ocr_stock_before: int,
    ) -> dict[str, Any]:
        """点击变换 -> 最终确认弹窗全量 OCR 核验（不符立即点取消熔断）-> 确认 -> 轮询落定回读新数值与金币。"""
        assert self.driver is not None
        gold_before = parse_gold_amount(self.driver.read_gold_text())
        self._safe_tap(MOD_COORDS["apply_mod_btn"], wait_s=0.50, label=f"apply_mod:{task['item_id']}")
        confirm_frame = self.driver.refresh_frame()
        popup_raw = str(self.driver.read_popup_text() or "").strip()
        popup_chk = verify_mod_confirm_popup(popup_raw, task)
        if not popup_chk["ok"]:
            self._safe_tap(MOD_COORDS["cancel_btn"], wait_s=0.35, label=f"cancel_popup_mismatch:{task['item_id']}")
            raise ModSafetyError(
                "CONFIRM_POPUP_MISMATCH",
                f"目标 {task['item_id']} 最终确认弹窗全量 OCR 核验未通过（缺失/违例: {popup_chk['missing_fields']}），已点击取消熔断",
                {"item_id": task["item_id"], "confirm_frame": confirm_frame, **popup_chk},
            )

        self._safe_tap(MOD_COORDS["confirm_btn"], wait_s=0.60, label=f"confirm_mod:{task['item_id']}")
        settled_info: dict[str, Any] = {"settled": False, "new_value": None, "in_expected_range": False, "raw_text": ""}
        polls_used = 0
        for poll in range(self.max_settle_polls):
            polls_used = poll + 1
            self.driver.refresh_frame()
            res_raw = str(self.driver.read_result_text() or "").strip()
            settled_info = parse_mod_result_value(
                res_raw,
                task["to_stat"],
                task.get("expected_min"),
                task.get("expected_max"),
            )
            if settled_info["settled"]:
                break
            if poll + 1 < self.max_settle_polls and self.poll_interval_s > 0:
                self.sleep_fn(self.poll_interval_s)
        if not settled_info["settled"]:
            raise ModSafetyError(
                "SETTLE_TIMEOUT",
                f"目标 {task['item_id']} 点击确认后轮询 {self.max_settle_polls} 次未检测到转换落定结果",
                {"item_id": task["item_id"], "polls": polls_used, "last_text": settled_info["raw_text"]},
            )

        self._safe_tap(MOD_COORDS["done_dismiss"], wait_s=0.35, label=f"dismiss_done:{task['item_id']}")
        self.driver.refresh_frame()
        gold_after = parse_gold_amount(self.driver.read_gold_text())
        gold_delta = (gold_before - gold_after) if (gold_before is not None and gold_after is not None) else None
        self._safe_tap(MOD_COORDS["back_btn"], wait_s=0.40, label=f"exit_mod:{task['item_id']}")

        return {
            "item_id": task["item_id"],
            "gear": task["gear"],
            "gear_zh": task["gear_zh"],
            "set": task["set"],
            "set_zh": task["set_zh"],
            "from_stat": task["from_stat"],
            "from_stat_zh": task["from_stat_zh"],
            "source_value": task["source_value"],
            "to_stat": task["to_stat"],
            "to_stat_zh": task["to_stat_zh"],
            "gem_grade": task["gem_grade"],
            "expected_min": task["expected_min"],
            "expected_max": task["expected_max"],
            "new_value": settled_info["new_value"],
            "in_expected_range": settled_info["in_expected_range"],
            "ocr_stock_before": ocr_stock_before,
            "ocr_stock_after": ocr_stock_before - GEM_COST_PER_MOD,
            "min_reserve": task["min_reserve"],
            "gold_before": gold_before,
            "gold_after": gold_after,
            "gold_delta": gold_delta,
            "settle_polls": polls_used,
        }

    def _build_report(
        self,
        status: str,
        *,
        live_inventory: dict[str, int] | None = None,
        error: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        elapsed = (
            round(max(0.0, time.monotonic() - self._started_mono), 2)
            if self._started_mono is not None
            else 0.0
        )
        rep: dict[str, Any] = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "rule_version": self.rules.get("rule_version", ge.RULE_VERSION),
            "timestamp_iso": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
            "duration_s": elapsed,
            "wave_label": self.wave_label,
            "mode": "dry-run" if self.dry_run else "execute",
            "status": status,
            "allow_non_max": self.allow_non_max,
            "allow_partial": self.allow_partial,
            "planned_count": len(self.tasks),
            "approved_count": len(self.preflight.get("approved") or []),
            "rejected_count": len(self.preflight.get("rejected") or []),
            "executed_count": len(self.executed),
            "skipped_checkpoint_count": len(self.skipped_checkpoint),
            "skipped_not_found_count": len(self.skipped_not_found),
            "stopped_reserve_count": len(self.stopped_reserve),
            "preflight": self.preflight,
            "executed": list(self.executed),
            "skipped_checkpoint": list(self.skipped_checkpoint),
            "skipped_not_found": list(self.skipped_not_found),
            "stopped_reserve": list(self.stopped_reserve),
            "live_inventory_after": dict(live_inventory) if live_inventory is not None else None,
            "warnings": list(self.warnings),
        }
        if error is not None:
            rep["error"] = dict(error)
        return rep

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        paths = be.resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_mod_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def run(self) -> dict[str, Any]:
        """执行 6 重前置门禁校验 + 预演或实机状态机，正常/异常均自动原子落盘审计。"""
        self._started_mono = time.monotonic()
        self.last_audit_files = None
        live_inv = dict(self.gem_inventory) if self.gem_inventory is not None else None
        try:
            return self._run_inner(live_inv)
        except ModSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                live_inventory=live_inv,
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self._persist_checkpoint(live_inv)
            self.persist_audit(aborted)
            raise

    def _run_inner(self, live_inv: dict[str, int] | None) -> dict[str, Any]:
        completed_ids = set((self.checkpoint.get("completed") or {}).keys())
        pending_tasks: list[dict[str, Any]] = []
        for t in self.tasks:
            if t["item_id"] in completed_ids:
                self.skipped_checkpoint.append({"item_id": t["item_id"], "reason": "already_completed_in_checkpoint"})
            else:
                pending_tasks.append(t)

        self.preflight = validate_mod_plan(
            pending_tasks,
            gem_inventory=live_inv,
            rules=self.rules,
            allow_non_max=self.allow_non_max,
        )

        if self.dry_run:
            status = "dry_run_planned" if self.preflight["all_passed"] else "dry_run_rejected"
            rep = self._build_report(status, live_inventory=self.preflight.get("simulated_inventory_after"))
            self.persist_audit(rep)
            return rep

        if not self.preflight["all_passed"] and not self.allow_partial:
            first_rej = self.preflight["rejected"][0]
            first_v = first_rej["violations"][0]
            raise ModSafetyError(
                "PREFLIGHT_REJECTED",
                (
                    f"前置 6 重硬门禁拦截 {len(self.preflight['rejected'])} 件任务，已拒绝执行（0 点击）；"
                    f"首条违例 [{first_v['code']}] {first_rej['item_id']}: {first_v['message']}"
                ),
                {
                    "rejected_count": len(self.preflight["rejected"]),
                    "first_item_id": first_rej["item_id"],
                    "first_violation": first_v,
                },
            )

        if self.driver is None:
            raise ModSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 ModDriver")
        self.driver.verify_environment()

        approved_tasks = list(self.preflight["approved"])
        total = len(approved_tasks)
        stopped_by_reserve = False

        for idx, task in enumerate(approved_tasks, 1):
            min_res = int(task["min_reserve"])
            if live_inv is not None:
                bkey, sim_cur = resolve_inventory_bucket(live_inv, task["set"], task["to_stat"], task["gem_grade"])
                if sim_cur - GEM_COST_PER_MOD < min_res:
                    stopped_by_reserve = True
                    rec_stop = {
                        "item_id": task["item_id"],
                        "set": task["set"],
                        "to_stat": task["to_stat"],
                        "stock_before": sim_cur,
                        "min_reserve": min_res,
                        "source": "live_sim_guard",
                    }
                    self.stopped_reserve.append(rec_stop)
                    self.checkpoint["stopped"][task["item_id"]] = rec_stop
                    self._persist_checkpoint(live_inv)
                    self._emit_progress({"index": idx, "total": total, "status": "stopped_reserve_floor", **rec_stop})
                    break

            found = self._find_gear_in_bag_and_enter_mod(task)
            if not found:
                rec_nf = {"item_id": task["item_id"], "set": task["set"], "gear": task["gear"]}
                self.skipped_not_found.append(rec_nf)
                self.checkpoint["skipped"][task["item_id"]] = rec_nf
                self._persist_checkpoint(live_inv)
                self._emit_progress({"index": idx, "total": total, "status": "not_found", **rec_nf})
                continue

            self._select_source_substat(task)
            _, ocr_stock = self._select_target_gem_and_verify_stock(task)

            if ocr_stock - GEM_COST_PER_MOD < min_res:
                self._safe_tap(MOD_COORDS["back_btn"], wait_s=0.35, label=f"stop_reserve_back:{task['item_id']}")
                stopped_by_reserve = True
                rec_stop = {
                    "item_id": task["item_id"],
                    "set": task["set"],
                    "set_zh": task["set_zh"],
                    "to_stat": task["to_stat"],
                    "to_stat_zh": task["to_stat_zh"],
                    "ocr_stock": ocr_stock,
                    "min_reserve": min_res,
                    "source": "live_ocr_guard",
                }
                self.stopped_reserve.append(rec_stop)
                self.warnings.append(
                    f"实时 OCR 库存底线触发：{task['set_zh']}·{task['to_stat_zh']} 实读库存 {ocr_stock}，"
                    f"打石后 {ocr_stock - 1} < min_reserve({min_res})，已立即停止全批次"
                )
                if live_inv is not None:
                    bkey, _ = resolve_inventory_bucket(live_inv, task["set"], task["to_stat"], task["gem_grade"])
                    live_inv[bkey] = ocr_stock
                self.checkpoint["stopped"][task["item_id"]] = rec_stop
                self._persist_checkpoint(live_inv)
                self._emit_progress({"index": idx, "total": total, "status": "stopped_reserve_floor", **rec_stop})
                break

            rec = self._execute_single_mod(task, ocr_stock)
            self.executed.append(rec)
            if live_inv is not None:
                bkey, _ = resolve_inventory_bucket(live_inv, task["set"], task["to_stat"], task["gem_grade"])
                live_inv[bkey] = ocr_stock - GEM_COST_PER_MOD
            self.checkpoint["completed"][task["item_id"]] = rec
            self._persist_checkpoint(live_inv)
            self._emit_progress({"index": idx, "total": total, "status": "executed", **rec})

        final_status = "stopped_reserve_floor" if stopped_by_reserve else "completed"
        rep = self._build_report(final_status, live_inventory=live_inv)
        self.persist_audit(rep)
        return rep


def format_mod_summary(report: dict[str, Any]) -> str:
    """将属性变换石打石审计报告格式化为官方简体中文 Markdown 汇总表。"""
    wave_seg = f" | 波次: {report['wave_label']}" if report.get("wave_label") else ""
    lines = [
        f"=== 属性变换石实机打石报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 规则: v{report.get('rule_version', ge.RULE_VERSION)} | "
            f"计划: {report['planned_count']} 件 | 门禁通过: {report['approved_count']} 件 | "
            f"门禁拦截: {report['rejected_count']} 件 | 已完成: {report['executed_count']} 件 | "
            f"耗时: {report['duration_s']}s{wave_seg}"
        ),
    ]
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")

    lines.extend([
        "",
        "### 逐件打石清单",
        "| 装备 ID | 套装·部位 | 源词条 → 目标词条 | 预期区间 | 有效GS增益 | 总GS净变化 | 状态 / 原因 |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
    ])
    exec_by_id = {e["item_id"]: e for e in (report.get("executed") or [])}
    task_rows = (report.get("preflight") or {}).get("task_results") or []
    for t in task_rows:
        u = "%" if t["to_stat"] in _PCT_STATS else ""
        rng_str = (
            f"{int(round(t['expected_min']))}~{int(round(t['expected_max']))}{u}"
            if (t.get("expected_min") is not None and t.get("expected_max") is not None)
            else "N/A"
        )
        eg = f"{float(t['effective_gs_gain']):+.1f}" if t.get("effective_gs_gain") is not None else "N/A"
        nd = f"{float(t['net_total_gs_delta']):+.1f}" if t.get("net_total_gs_delta") is not None else "N/A"
        if t["item_id"] in exec_by_id:
            ex = exec_by_id[t["item_id"]]
            nv = ex.get("new_value")
            st_lbl = f"✅ 已完成（新值 {nv}{u}）" if nv is not None else "✅ 已完成"
        elif t.get("preflight_ok"):
            st_lbl = "✅ 门禁通过（待执行）"
        else:
            codes = ",".join(v["code"] for v in (t.get("violations") or []))
            st_lbl = f"❌ 拦截({codes})"
        lines.append(
            f"| {t['item_id']} | {t['set_zh']}·{t['gear_zh']} | "
            f"{t['from_stat_zh']}({t['source_value']}) → {t['to_stat_zh']} | "
            f"{rng_str} | {eg} | {nd} | {st_lbl} |"
        )

    inv_table = (report.get("preflight") or {}).get("inventory_table") or []
    if inv_table:
        lines.extend([
            "",
            "### 变换石库存与预留底线校验表（remaining vs min_reserve）",
            "| 套装 | 目标属性 | 初始库存 | 拟消耗 | 预期剩余 | min_reserve | 校验 |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ])
        for row in inv_table:
            ok_lbl = "✅ 安全" if row["reserve_ok"] else "❌ 低于底线"
            lines.append(
                f"| {row['set_zh']} | {row['stat_zh']} | {row['initial_stock']} | "
                f"-{row['planned_use']} | {row['remaining_stock']} | {row['min_reserve']} | {ok_lbl} |"
            )

    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式（0 点击）；确认清单与库存底线无误后加 --execute 执行实机打石。")
    return "\n".join(lines)


def write_mod_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    """原子落盘审计 JSON 与同名 Markdown 汇总。"""
    written_json = _atomic_write_json(json_path, report)
    if not md_path:
        stem, ext = os.path.splitext(json_path)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{json_path}.md"
    written_md = _atomic_write_text(md_path, format_mod_summary(report) + "\n")
    return written_json, written_md


def register_mod_runner_subparser(sub: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `apply-mod` 子命令（供集成阶段统一挂接）。"""
    p = sub.add_parser(
        "apply-mod",
        help="属性变换石实机打石 6 重硬门禁状态机（默认 --dry-run，0 点击；加 --execute 才实机操作）",
    )
    p.add_argument("--plan", default="", help="属性变换石打石计划 JSON 路径（兼容 Check #8 / e7_cli mod 输出）")
    p.add_argument("--inventory", default="", help="可选变换石实时库存 JSON 路径（覆盖计划内 gem_inventory）")
    p.add_argument("--export", default="", help="可选 Fribbels 导出 JSON 路径（用于按 item_id 补齐装备属性）")
    p.add_argument("--rules", default="", help="可选自定义 gear_rules.json 路径")
    p.add_argument("--allow-non-max", action="store_true", help="显式允许对 +9~+14 未满级装备打石（默认严禁）")
    p.add_argument("--allow-partial", action="store_true", help="跳过未过前置门禁的单件，仅执行通过项（默认任一失败全批拒绝）")
    p.add_argument("--checkpoint", default="", help="原子断点续跑 checkpoint JSON 路径")
    for flag in (
        "--adb",
        "--serial",
        "--nemu-folder",
        "--nemu-instance-id",
        "--out-dir",
        "--audit-log",
        "--wave-label",
    ):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true", help="预演模式（默认开启，严格 0 点击）")
    p.add_argument("--execute", action="store_true", help="显式启用实机打石执行（须同时通过 6 重门禁）")
    p.add_argument("--json-out", action="store_true", help="以结构化 JSON 输出审计报告")
    return p


register_subparser = register_mod_runner_subparser


def run_apply_mod_cli(
    args: Any,
    *,
    driver: ModDriver | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> int:
    """`apply-mod` 子命令统一执行入口（兼容 e7_cli.py 挂接与独立 CLI 运行）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    plan_path = str(getattr(args, "plan", "") or "").strip()
    if not plan_path:
        print("错误：必须通过 --plan <mod_plan.json> 提供属性变换石打石计划。", file=sys.stderr)
        return 2

    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    checkpoint = str(getattr(args, "checkpoint", "") or "").strip()
    allow_non_max = bool(getattr(args, "allow_non_max", False))
    allow_partial = bool(getattr(args, "allow_partial", False))

    sm: ModStateMachine | None = None
    owns_driver = False
    active_driver = driver
    t0 = time.monotonic()

    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        tasks, gem_inv = load_mod_plan(
            plan_path,
            export_path=str(getattr(args, "export", "") or "").strip(),
            inventory_path=str(getattr(args, "inventory", "") or "").strip(),
            rules=rules,
        )
        if not dry_run and active_driver is None:
            inst_raw = getattr(args, "nemu_instance_id", None)
            active_driver = AdbModDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
            owns_driver = True

        sm = ModStateMachine(
            tasks,
            driver=active_driver,
            gem_inventory=gem_inv,
            rules=rules,
            dry_run=dry_run,
            allow_non_max=allow_non_max,
            allow_partial=allow_partial,
            checkpoint_path=checkpoint,
            audit_log=audit_log,
            out_dir=out_dir,
            wave_label=wave_label,
            progress_callback=progress_callback,
        )
        report = sm.run()
    except (ModSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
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
                        "timestamp_iso": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                        "duration_s": round(max(0.0, time.monotonic() - t0), 2),
                        "wave_label": wave_label,
                        "mode": "dry-run" if dry_run else "execute",
                        "status": "aborted",
                        "allow_non_max": allow_non_max,
                        "allow_partial": allow_partial,
                        "planned_count": 0,
                        "approved_count": 0,
                        "rejected_count": 0,
                        "executed_count": 0,
                        "skipped_checkpoint_count": 0,
                        "skipped_not_found_count": 0,
                        "stopped_reserve_count": 0,
                        "preflight": {"all_passed": False, "approved": [], "rejected": [], "task_results": []},
                        "executed": [],
                        "skipped_checkpoint": [],
                        "skipped_not_found": [],
                        "stopped_reserve": [],
                        "live_inventory_after": None,
                        "warnings": [],
                        "error": err_obj,
                    }
                )
                write_mod_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        if owns_driver and active_driver is not None:
            close_fn = getattr(active_driver, "close", None)
            if callable(close_fn):
                close_fn()

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_mod_summary(report))

    if report["status"] in ("dry_run_rejected", "aborted"):
        return 2
    return 0


run_cli = run_apply_mod_cli


def main() -> int:
    parser = argparse.ArgumentParser(description="《第七史诗》属性变换石实机打石状态机独立入口")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_mod_runner_subparser(sub)
    ns = parser.parse_args()
    return run_apply_mod_cli(ns)


if __name__ == "__main__":
    sys.exit(main())
