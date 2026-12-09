#!/usr/bin/env python3
"""《第七史诗》1280x720 钢铁工坊 10 连敲铁 & 炼金塔定向炼制确定性状态机（Fail-Closed）。

核心模式与不可违背硬红线：
1. 模式一 --mode forge（钢铁工坊敲铁）：
   - 在页守卫：顶栏同时命中「钢铁工坊」与「制作装备」（防 18:00 跨日重置弹签到切回大厅后盲点）；
   - 资源预留硬拦：金币低于 --min-gold-reserve（默认 50,000,000）或讨伐材料低于 --min-mat-reserve（默认 2000）立即熔断停机；
   - 10 连结果逐格读取并调用 gear_eval.evaluate_piece（v2.2）评估：绿灯/赌速/极值/未知新套自动点击上锁并像素回读确认；
   - 零未授权删装铁律：模块内严禁包含任何出售/萃取坐标或操作，废胚仅记入 craft_audit.json 与汇总表。
2. 模式二 --mode conversion（炼金术师之塔定向炼制）：
   - 在页守卫：顶栏同时命中「炼金术师之塔」与「装备炼制」；
   - 转换根源预留硬拦：余额不足 --min-gem-reserve + 1 立即停机；
   - 炼制前 5 项全量 OCR 校验：「套装名 + 部位 + 主属性 + 品质满格（传说）+ 零禁词（出售/萃取/删除/天空石）」，
     任一不符立即点取消熔断；
   - 落定后读取成品属性并用 v2.2 gear_eval 评估、绿灯可选自动上锁并落盘结构化审计 JSON + Markdown + JSONL。
3. 默认 --dry-run（严格 0 点击）：输出完整材料/金币消耗估算、预留底线校验与执行计划；显式 --execute 才实机执行。
"""
from __future__ import annotations

import argparse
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
import e7_fast_driver as fd
import gear_eval as ge
import lock_runner as lr

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

CRAFT_SCHEMA_VERSION: str = "1.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION

DEFAULT_MAX_CRAFTS: int = 10
HARD_MAX_CRAFTS_LIMIT: int = 500
DEFAULT_MIN_GOLD_RESERVE: int = 50_000_000
DEFAULT_MIN_MAT_RESERVE: int = 2000
DEFAULT_CONVERSION_MAX_COUNT: int = 1
DEFAULT_MIN_GEM_RESERVE: int = 2
CONVERSION_GOLD_COST: int = 100_000
CONVERSION_CORE_COST: int = 70

FORGE_PAGE_GUARD_KEYWORDS: tuple[str, ...] = ("钢铁工坊", "制作装备")
CONVERSION_PAGE_GUARD_TOWER: str = "炼金术师之塔"
CONVERSION_PAGE_GUARD_TITLES: tuple[str, ...] = ("装备炼制", "炼制装备")
FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
CONVERSION_CONFIRM_KEYWORDS: tuple[str, ...] = ("装备炼制", "炼制装备", "炼制", "制作", "确认", "确定")
EPIC_GRADE_KEYWORDS: tuple[str, ...] = ("传说", "Epic")
LOWER_GRADE_KEYWORDS: tuple[str, ...] = ("英雄", "稀有", "高级", "一般", "Heroic", "Rare")

FORGE_HUNTS: tuple[str, ...] = ("wyvern", "golem", "banshee", "azimanak", "caides")
FORGE_HUNT_ZH: dict[str, str] = {
    "wyvern": "双足飞龙（龙讨伐）",
    "golem": "魔像（木讨伐）",
    "banshee": "报丧妖（水讨伐）",
    "azimanak": "阿吉玛纳克（暗讨伐）",
    "caides": "凯戴斯（光讨伐）",
}
FORGE_HUNT_MAT_ZH: dict[str, str] = {
    "wyvern": "深渊之爪",
    "golem": "血红钢铁",
    "banshee": "报丧妖精髓",
    "azimanak": "女王卫队之爪",
    "caides": "扭曲之核",
}
FORGE_HUNT_SETS: dict[str, tuple[str, ...]] = {
    "wyvern": ("SpeedSet", "CriticalSet", "HitSet"),
    "golem": ("AttackSet", "HealthSet", "DefenseSet", "ProtectionSet"),
    "banshee": ("DestructionSet", "LifestealSet", "CounterSet", "ResistSet"),
    "azimanak": ("ImmunitySet", "UnitySet", "RageSet"),
    "caides": ("PenetrationSet", "RevengeSet", "InjurySet", "TorrentSet"),
}

# Lv85 钢铁工坊保守单次基准消耗（左侧 42 爪/70,000 金币，右侧 55 爪/92,000 金币；实机支持按屏幕 OCR 覆盖）
FORGE_UNIT_COST: dict[str, dict[str, int]] = {
    "Weapon": {"mat": 42, "gold": 70_000},
    "Helmet": {"mat": 42, "gold": 70_000},
    "Armor": {"mat": 42, "gold": 70_000},
    "Necklace": {"mat": 55, "gold": 92_000},
    "Ring": {"mat": 55, "gold": 92_000},
    "Boots": {"mat": 55, "gold": 92_000},
}

# 各部位合法主属性（供炼金塔定向炼制前置参数守卫）
LEGAL_SLOT_MAINS: dict[str, tuple[str, ...]] = {
    "Weapon": ("Attack",),
    "Helmet": ("Health",),
    "Armor": ("Defense",),
    "Necklace": (
        "CriticalHitDamagePercent",
        "CriticalHitChancePercent",
        "HealthPercent",
        "DefensePercent",
        "AttackPercent",
        "Health",
        "Defense",
        "Attack",
    ),
    "Ring": (
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "EffectivenessPercent",
        "EffectResistancePercent",
        "Attack",
        "Health",
        "Defense",
    ),
    "Boots": (
        "Speed",
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "Attack",
        "Health",
        "Defense",
    ),
}

# 1280x720 钢铁工坊敲铁坐标（严禁包含任何出售/萃取按钮坐标）
FORGE_COORDS: dict[str, Any] = {
    "header_roi": (0, 0, 560, 90),
    "gold_roi": (680, 10, 960, 52),
    "mat_roi": (760, 540, 1080, 610),
    "hunt_tabs": {
        "wyvern": (200, 120),
        "golem": (315, 120),
        "banshee": (430, 120),
        "azimanak": (545, 120),
        "caides": (660, 120),
    },
    "slot_tabs": {
        "Weapon": (190, 220),
        "Helmet": (190, 290),
        "Armor": (190, 360),
        "Necklace": (190, 430),
        "Ring": (190, 500),
        "Boots": (190, 570),
    },
    "craft_1_btn": (880, 650),
    "craft_10_btn": (1110, 650),
    "result_grid_10": (
        (465, 250), (575, 250), (685, 250), (795, 250), (905, 250),
        (465, 385), (575, 385), (685, 385), (795, 385), (905, 385),
    ),
    "result_card_roi": (30, 110, 405, 625),
    "result_lock_btn": (356, 168),
    "result_lock_icon_roi": (338, 150, 374, 186),
    "result_confirm_btn": (1140, 660),
}

# 1280x720 炼金术师之塔定向炼制坐标（严禁包含任何出售/萃取按钮坐标）
CONVERSION_COORDS: dict[str, Any] = {
    "header_roi": (0, 0, 600, 90),
    "gold_roi": (680, 10, 960, 52),
    "gem_roi": (740, 520, 1060, 590),
    "preview_roi": (220, 110, 1060, 620),
    "confirm_popup_roi": (340, 180, 940, 640),
    "craft_btn": (1110, 655),
    "confirm_btn": (795, 610),
    "cancel_btn": (485, 610),
    "result_card_roi": (380, 120, 900, 620),
    "result_lock_btn": (845, 172),
    "result_lock_icon_roi": (827, 154, 863, 190),
    "result_confirm_btn": (640, 665),
}

_SLOT_ALIASES: dict[str, str] = {
    "weapon": "Weapon", "武器": "Weapon",
    "helmet": "Helmet", "头盔": "Helmet", "头饰": "Helmet",
    "armor": "Armor", "铠甲": "Armor", "盔甲": "Armor", "衣服": "Armor",
    "necklace": "Necklace", "项链": "Necklace",
    "ring": "Ring", "戒指": "Ring",
    "boots": "Boots", "鞋子": "Boots", "靴子": "Boots",
}

_SET_ALIASES: dict[str, str] = {
    **{k.lower(): k for k in ge.SET_ZH},
    **{v: k for k, v in ge.SET_ZH.items()},
    **{v.rstrip("套"): k for k, v in ge.SET_ZH.items()},
    "破灭套装": "DestructionSet", "破灭套": "DestructionSet", "破灭": "DestructionSet",
    "贯通套装": "PenetrationSet", "贯通套": "PenetrationSet", "贯通": "PenetrationSet",
    "保护套装": "ProtectionSet", "保护套": "ProtectionSet", "保护": "ProtectionSet",
    "抵抗套装": "ResistSet", "抵抗套": "ResistSet", "抵抗": "ResistSet",
    "伤口套装": "InjurySet", "伤口套": "InjurySet", "伤口": "InjurySet",
    "逆袭套装": "ReversalSet", "逆袭套": "ReversalSet", "逆袭": "ReversalSet",
    "回击套装": "RiposteSet", "回击套": "RiposteSet", "回击": "RiposteSet",
    "生命值套装": "HealthSet", "生命套装": "HealthSet",
    "攻击套装": "AttackSet", "防御套装": "DefenseSet",
    "速度套装": "SpeedSet", "暴击套装": "CriticalSet",
    "命中套装": "HitSet", "吸血套装": "LifestealSet",
    "反击套装": "CounterSet", "夹攻套装": "UnitySet",
    "免疫套装": "ImmunitySet", "愤怒套装": "RageSet",
    "复仇套装": "RevengeSet", "激流套装": "TorrentSet",
}

_STAT_ALIASES: dict[str, str] = {
    **{k.lower(): k for k in ge.STAT_ZH},
    **{v: k for k, v in ge.STAT_ZH.items()},
    "速度": "Speed", "速": "Speed", "spd": "Speed",
    "攻击力%": "AttackPercent", "攻击%": "AttackPercent", "攻%": "AttackPercent", "atk%": "AttackPercent",
    "生命值%": "HealthPercent", "生命%": "HealthPercent", "血%": "HealthPercent", "hp%": "HealthPercent",
    "防御力%": "DefensePercent", "防御%": "DefensePercent", "防%": "DefensePercent", "def%": "DefensePercent",
    "暴击率": "CriticalHitChancePercent", "暴击率%": "CriticalHitChancePercent", "cr": "CriticalHitChancePercent",
    "暴击伤害": "CriticalHitDamagePercent", "暴击伤害%": "CriticalHitDamagePercent", "暴伤%": "CriticalHitDamagePercent", "cd": "CriticalHitDamagePercent",
    "效果命中": "EffectivenessPercent", "效果命中%": "EffectivenessPercent", "命中%": "EffectivenessPercent", "eff": "EffectivenessPercent",
    "效果抗性": "EffectResistancePercent", "效果抗性%": "EffectResistancePercent", "抗性%": "EffectResistancePercent", "res": "EffectResistancePercent",
    "固定攻": "Attack", "攻击力": "Attack", "atk": "Attack",
    "固定血": "Health", "生命值": "Health", "hp": "Health",
    "固定防": "Defense", "防御力": "Defense", "def": "Defense",
}

_STAT_UI_ZH: dict[str, str] = {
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

_PCT_STATS: frozenset[str] = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})

_SET_MATCH_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("SpeedSet", ("速度套装", "速度套")),
    ("CriticalSet", ("暴击套装", "暴击套")),
    ("HitSet", ("命中套装", "命中套")),
    ("AttackSet", ("攻击套装", "攻击套")),
    ("HealthSet", ("生命值套装", "生命套装", "生命套")),
    ("DefenseSet", ("防御套装", "防御套")),
    ("DestructionSet", ("破灭套装", "破灭套", "毁灭套装", "毁灭套")),
    ("LifestealSet", ("吸血套装", "吸血套")),
    ("CounterSet", ("反击套装", "反击套")),
    ("ResistSet", ("抵抗套装", "抵抗套", "抗性套装", "抗性套")),
    ("ImmunitySet", ("免疫套装", "免疫套")),
    ("UnitySet", ("夹攻套装", "夹攻套")),
    ("RageSet", ("愤怒套装", "愤怒套")),
    ("PenetrationSet", ("穿透套装", "穿透套", "贯通套装", "贯通套")),
    ("RevengeSet", ("复仇套装", "复仇套")),
    ("InjurySet", ("伤口套装", "伤口套", "伤痕套装", "伤痕套")),
    ("ProtectionSet", ("守护套装", "守护套", "保护套装", "保护套")),
    ("TorrentSet", ("激流套装", "激流套")),
    ("ReversalSet", ("逆转套装", "逆转套", "逆袭套装", "逆袭套")),
    ("RiposteSet", ("反制套装", "反制套", "回击套装", "回击套")),
    ("FervorSet", ("全力套装", "全力套")),
    ("WeakeningSet", ("弱化套装", "弱化套")),
    ("WarfareSet", ("开战套装", "开战套")),
    ("PursuitSet", ("追击套装", "追击套")),
]

_STAT_PAIR_RE = re.compile(
    r"(攻击力|生命值|防御力|速度|暴击率|暴击伤害|效果命中|效果抗性)"
    r"[\s|｜:+：]*(\d[\d,]*)(?:\s*([%％]))?"
)
_THOUSAND_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:,\d{3})*(?!\d))")
_RATIO_RE = re.compile(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)")
_INT_RE = re.compile(r"\d[\d,]*")


class CraftSafetyError(RuntimeError):
    """钢铁工坊敲铁与炼金塔炼制 Fail-Closed 安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_commas(text: str) -> str:
    return _THOUSAND_COMMA_RE.sub("", str(text or ""))


def _atomic_write_json(path: str, payload: dict[str, Any]) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{abs_path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, abs_path)
    return abs_path


def append_progress_jsonl(path: str, event: dict[str, Any]) -> None:
    if not path:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(abs_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def normalize_hunt(raw: str) -> str:
    key = str(raw or "").strip().lower()
    aliases = {
        "wyvern": "wyvern", "龙": "wyvern", "龙讨伐": "wyvern", "双足飞龙": "wyvern",
        "golem": "golem", "木": "golem", "木讨伐": "golem", "魔像": "golem",
        "banshee": "banshee", "水": "banshee", "水讨伐": "banshee", "报丧妖": "banshee",
        "azimanak": "azimanak", "暗": "azimanak", "暗讨伐": "azimanak", "阿吉玛纳克": "azimanak",
        "caides": "caides", "光": "caides", "光讨伐": "caides", "凯戴斯": "caides",
    }
    if key in aliases:
        return aliases[key]
    raise CraftSafetyError(
        "CONFIG_ERROR",
        f"不支持的讨伐类别: {raw!r}（支持: {', '.join(FORGE_HUNTS)}）",
    )


def normalize_slot(raw: str) -> str:
    tok = str(raw or "").strip()
    if tok in _SLOT_ALIASES:
        return _SLOT_ALIASES[tok]
    if tok.lower() in _SLOT_ALIASES:
        return _SLOT_ALIASES[tok.lower()]
    raise CraftSafetyError(
        "CONFIG_ERROR",
        f"不支持的装备部位: {raw!r}（支持: weapon/helmet/armor/necklace/ring/boots）",
    )


def normalize_set_name(raw: str) -> str:
    tok = str(raw or "").strip()
    if not tok:
        raise CraftSafetyError("CONFIG_ERROR", "炼金塔模式必须指定目标套装 (--set)")
    if tok in ge.SET_ZH:
        return tok
    if tok in _SET_ALIASES:
        return _SET_ALIASES[tok]
    low = tok.lower()
    if low in _SET_ALIASES:
        return _SET_ALIASES[low]
    raise CraftSafetyError("CONFIG_ERROR", f"不支持或未知的套装名: {raw!r}")


def normalize_stat_name(raw: str, *, slot: str = "") -> str:
    tok = str(raw or "").strip()
    if not tok:
        raise CraftSafetyError("CONFIG_ERROR", "炼金塔模式必须指定目标主属性 (--main)")
    resolved = _STAT_ALIASES.get(tok) or _STAT_ALIASES.get(tok.lower())
    if not resolved:
        raise CraftSafetyError("CONFIG_ERROR", f"不支持的主属性名: {raw!r}")
    if slot and slot in LEGAL_SLOT_MAINS and resolved not in LEGAL_SLOT_MAINS[slot]:
        raise CraftSafetyError(
            "CONFIG_ERROR",
            f"部位 {ge.GEAR_ZH.get(slot, slot)}({slot}) 不支持主属性 {ge.STAT_ZH.get(resolved, resolved)}({resolved})",
            {"slot": slot, "main": resolved, "legal": list(LEGAL_SLOT_MAINS[slot])},
        )
    return resolved


def _validate_positive_int(val: Any, name: str, *, max_val: int | None = None) -> int:
    if isinstance(val, bool):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 禁止传入布尔值")
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 非法整数: {val!r}") from exc
    if iv <= 0 or (max_val is not None and iv > max_val):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name}={iv} 超出合法范围")
    return iv


def _validate_non_negative_int(val: Any, name: str) -> int:
    if isinstance(val, bool):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 禁止传入布尔值")
    try:
        fv = float(val)
    except (TypeError, ValueError) as exc:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 非法数值: {val!r}") from exc
    if not math.isfinite(fv) or int(fv) < 0:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name}={val!r} 不得为负或非有限值")
    return int(fv)


def parse_resource_amount(text: str, *, prefer_ratio_left: bool = False) -> int | None:
    """从 OCR 文本解析金币/材料/转换石整数余额（支持千分位逗号与 avail/cost 比值）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if prefer_ratio_left:
        m = _RATIO_RE.search(raw)
        if m:
            return int(_strip_commas(m.group(1)))
    m_ratio = _RATIO_RE.search(raw)
    if m_ratio:
        return int(_strip_commas(m_ratio.group(1)))
    nums = [int(_strip_commas(x)) for x in _INT_RE.findall(raw)]
    if not nums:
        return None
    return max(nums)


def verify_forge_page_header(text: str) -> tuple[bool, list[str]]:
    """钢铁工坊在页守卫：顶栏必须同时包含「钢铁工坊」与「制作装备」（防 18:00 跨日重置切大厅盲点）。"""
    compact = _compact(text)
    missing = [kw for kw in FORGE_PAGE_GUARD_KEYWORDS if kw not in compact]
    return len(missing) == 0, missing


def verify_conversion_page_header(text: str) -> tuple[bool, list[str]]:
    """炼金术师之塔在页守卫：顶栏必须同时包含「炼金术师之塔」与「装备炼制/炼制装备」。"""
    compact = _compact(text)
    missing: list[str] = []
    if CONVERSION_PAGE_GUARD_TOWER not in compact:
        missing.append(CONVERSION_PAGE_GUARD_TOWER)
    if not any(kw in compact for kw in CONVERSION_PAGE_GUARD_TITLES):
        missing.append("装备炼制")
    return len(missing) == 0, missing


def verify_conversion_preview(
    preview_text: str,
    *,
    expected_set: str,
    expected_slot: str,
    expected_main: str,
) -> dict[str, Any]:
    """炼金塔制作前 5 项全量 OCR 校验：套装 + 部位 + 主属性 + 品质满格(传说) + 零禁词。"""
    raw = str(preview_text or "")
    compact = _compact(raw)
    reasons: list[str] = []

    # 1. 套装名
    set_tokens = lr._SET_OCR_VARIANTS.get(
        expected_set,
        (ge.SET_ZH.get(expected_set, expected_set), ge.SET_ZH.get(expected_set, expected_set).rstrip("套")),
    )
    ok_set = any(_compact(tok) in compact for tok in set_tokens if tok)
    if not ok_set:
        reasons.append(f"套装不匹配: 预期 {set_tokens}")

    # 2. 部位
    slot_tokens = lr._GEAR_OCR_VARIANTS.get(expected_slot, (ge.GEAR_ZH.get(expected_slot, expected_slot),))
    ok_slot = any(_compact(tok) in compact for tok in slot_tokens if tok)
    if not ok_slot:
        reasons.append(f"部位不匹配: 预期 {slot_tokens}")

    # 3. 主属性（区分百分比与固定值）
    ui_stat = _STAT_UI_ZH.get(expected_main, expected_main)
    is_pct = expected_main in _PCT_STATS
    if expected_main in ("AttackPercent", "HealthPercent", "DefensePercent"):
        ok_main = bool(
            re.search(rf"{re.escape(ui_stat)}[\s|｜:+：]*(?:\d+[\s]*)?[%％]", raw)
            or f"{ge.STAT_ZH.get(expected_main, '')}" in compact
        )
    elif expected_main in ("Attack", "Health", "Defense"):
        # 固定主属性不能把纯百分比主属误当固定值
        has_flat_lbl = ge.STAT_ZH.get(expected_main, "") in compact
        has_plain_no_pct = bool(re.search(rf"{re.escape(ui_stat)}(?![\s|｜:+：]*\d*\s*[%％])", raw))
        ok_main = has_flat_lbl or has_plain_no_pct
    else:
        ok_main = (ui_stat in compact) or (ge.STAT_ZH.get(expected_main, "") in compact)
    if not ok_main:
        reasons.append(f"主属性不匹配: 预期 {ge.STAT_ZH.get(expected_main, expected_main)}({'%' if is_pct else '固定'})")

    # 4. 品质满格（传说）
    has_epic = any(kw.lower() in compact.lower() for kw in EPIC_GRADE_KEYWORDS)
    # 若页面同时出现进度比值如 50/70（未满格）则拦截；满格允许 70/70、100% 或无未满进度
    ratio_unfilled = False
    for m in _RATIO_RE.finditer(raw):
        cur_v = int(_strip_commas(m.group(1)))
        max_v = int(_strip_commas(m.group(2)))
        if max_v > 0 and cur_v < max_v:
            ratio_unfilled = True
            break
    pct_match = re.search(r"(?<!\d)(\d{1,3})\s*[%％]", raw)
    # 仅把紧邻「品质/等级/传说」的百分比视为品质条，避免误把主属性 65% 当品质条
    grade_pct_m = re.search(r"(?:品质|等级|进度|传说)[\s:：]*(\d{1,3})\s*[%％]", raw)
    grade_pct_unfilled = bool(grade_pct_m and int(grade_pct_m.group(1)) < 100)
    has_lower_only = (not has_epic) and any(kw.lower() in compact.lower() for kw in LOWER_GRADE_KEYWORDS)
    ok_epic_grade = has_epic and (not ratio_unfilled) and (not grade_pct_unfilled)
    if not ok_epic_grade:
        if has_lower_only:
            reasons.append("品质未满传说（检出非传说低阶品质）")
        elif ratio_unfilled or grade_pct_unfilled:
            reasons.append("品质条未满格（材料进度未达上限）")
        else:
            reasons.append("未检测到「传说」品质满格标识")

    # 5. 零禁词
    forbidden_hits = [kw for kw in FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0
    if not ok_no_forbidden:
        reasons.append(f"检出危险禁词: {forbidden_hits}")

    _ = pct_match  # explicitly unused outside grade_pct_m
    return {
        "ok": bool(ok_set and ok_slot and ok_main and ok_epic_grade and ok_no_forbidden),
        "ok_set": ok_set,
        "ok_slot": ok_slot,
        "ok_main": ok_main,
        "ok_epic_grade": ok_epic_grade,
        "ok_no_forbidden": ok_no_forbidden,
        "forbidden_hits": forbidden_hits,
        "reasons": reasons,
        "raw_text": raw,
    }


def verify_conversion_confirm_popup(ocr_text: str) -> dict[str, Any]:
    """炼金塔点击制作后的二次确认弹窗全量校验：严禁禁词且必须含确认关键字（Fail-Closed）。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    reasons: list[str] = []
    if not compact:
        reasons.append("确认弹窗 OCR 为空")
    forbidden_hits = [kw for kw in FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0
    if not ok_no_forbidden:
        reasons.append(f"确认弹窗检出危险禁词: {forbidden_hits}")
    confirm_hits = [kw for kw in CONVERSION_CONFIRM_KEYWORDS if kw in compact]
    ok_confirm_kw = len(confirm_hits) > 0
    if compact and not ok_confirm_kw:
        reasons.append(f"确认弹窗缺少预期确认关键字（需含其一: {CONVERSION_CONFIRM_KEYWORDS}）")
    return {
        "ok": bool(compact and ok_no_forbidden and ok_confirm_kw),
        "ok_no_forbidden": ok_no_forbidden,
        "ok_confirm_keyword": ok_confirm_kw,
        "forbidden_hits": forbidden_hits,
        "confirm_hits": confirm_hits,
        "reasons": reasons,
        "raw_text": raw,
    }


def _resolve_parsed_stat(ui_name: str, has_pct: bool) -> str:
    if ui_name == "攻击力":
        return "AttackPercent" if has_pct else "Attack"
    if ui_name == "生命值":
        return "HealthPercent" if has_pct else "Health"
    if ui_name == "防御力":
        return "DefensePercent" if has_pct else "Defense"
    mapping = {
        "速度": "Speed",
        "暴击率": "CriticalHitChancePercent",
        "暴击伤害": "CriticalHitDamagePercent",
        "效果命中": "EffectivenessPercent",
        "效果抗性": "EffectResistancePercent",
    }
    return mapping.get(ui_name, "")


def parse_crafted_gear_card(
    ocr_text: str,
    *,
    default_slot: str = "",
    default_set: str = "",
    default_level: int = 85,
    item_id: str = "",
) -> dict[str, Any]:
    """将敲铁/炼金成品卡 OCR 文本解析为标准 gear_eval 装备字典（Fail-Closed 校验核心字段）。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    if not compact:
        raise CraftSafetyError("CARD_PARSE_FAILED", "成品装备卡 OCR 为空，无法评估。")

    # 1. 品质
    rank = ""
    if "传说" in compact or "epic" in compact.lower():
        rank = "Epic"
    elif "英雄" in compact or "heroic" in compact.lower():
        rank = "Heroic"
    elif "稀有" in compact or "rare" in compact.lower():
        rank = "Rare"
    else:
        raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备品质（传说/英雄/稀有）: {raw!r}")

    # 2. 套装
    set_key = ""
    for sk, variants in _SET_MATCH_PATTERNS:
        if any(_compact(v) in compact for v in variants):
            set_key = sk
            break
    if not set_key:
        m_unk = re.search(r"([A-Za-z][A-Za-z0-9]+Set)", raw)
        if m_unk:
            set_key = m_unk.group(1)
        elif default_set:
            set_key = default_set
        else:
            raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备套装: {raw!r}")

    # 3. 部位
    slot = ""
    for gkey, variants in lr._GEAR_OCR_VARIANTS.items():
        if any(_compact(v) in compact for v in variants):
            slot = gkey
            break
    if not slot:
        slot = default_slot
    if not slot:
        raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备部位: {raw!r}")

    # 4. 等级
    m_lv = re.search(r"(?:Lv\.?|等级)\s*(\d{2})", raw, re.IGNORECASE)
    level = int(m_lv.group(1)) if m_lv else int(default_level)

    # 5. 主属性 + 副属性（首条匹配为主属性，其余为副属性）
    stat_pairs: list[dict[str, Any]] = []
    for m in _STAT_PAIR_RE.finditer(raw):
        ui_name = m.group(1)
        val_int = int(_strip_commas(m.group(2)))
        has_pct = bool(m.group(3))
        st_key = _resolve_parsed_stat(ui_name, has_pct)
        if st_key:
            stat_pairs.append({"type": st_key, "value": val_int})

    min_subs = 4 if rank == "Epic" else (3 if rank == "Heroic" else 2)
    if len(stat_pairs) < 1 + min_subs:
        raise CraftSafetyError(
            "CARD_PARSE_FAILED",
            f"成品词条解析不足（{rank} 需 1 主+{min_subs} 副，实得 {len(stat_pairs)} 条）: {raw!r}",
            {"rank": rank, "parsed_count": len(stat_pairs)},
        )

    main_stat = stat_pairs[0]
    substats = stat_pairs[1:1 + (4 if rank == "Epic" else (3 if rank == "Heroic" else 2))]
    return {
        "id": item_id or f"crafted_{int(time.time() * 1000)}",
        "gear": slot,
        "set": set_key,
        "rank": rank,
        "level": level,
        "enhance": 0,
        "locked": False,
        "main": main_stat,
        "substats": substats,
    }


def classify_crafted_verdict(ev: dict[str, Any]) -> tuple[str, bool]:
    """依据 gear_eval v2.2 判定归类成品：返回 (tier, should_auto_lock)。"""
    verdict = str(ev.get("verdict") or "")
    scarcity = str(ev.get("scarcity") or "")
    if verdict.startswith(("🔥", "✅", "💎")) or scarcity == "unknown":
        return "good", True
    if verdict.startswith("⚠️"):
        return "watchlist", False
    return "junk", False


def estimate_forge_plan(
    *,
    hunt: str,
    slot: str,
    batch_10: bool = True,
    max_crafts: int = DEFAULT_MAX_CRAFTS,
    min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
    min_mat_reserve: int = DEFAULT_MIN_MAT_RESERVE,
) -> dict[str, Any]:
    """计算钢铁工坊敲铁分批计划与保守金币/材料消耗估算（供 dry-run 与前置校验）。"""
    h = normalize_hunt(hunt)
    sl = normalize_slot(slot)
    mc = _validate_positive_int(max_crafts, "max_crafts", max_val=HARD_MAX_CRAFTS_LIMIT)
    gold_res = _validate_non_negative_int(min_gold_reserve, "min_gold_reserve")
    mat_res = _validate_non_negative_int(min_mat_reserve, "min_mat_reserve")

    unit = FORGE_UNIT_COST[sl]
    batches: list[dict[str, Any]] = []
    remaining = mc
    idx = 0
    while remaining > 0:
        idx += 1
        sz = 10 if (batch_10 and remaining >= 10) else 1
        batches.append({
            "batch_index": idx,
            "count": sz,
            "kind": "batch_10" if sz == 10 else "single_1",
            "est_mat_cost": unit["mat"] * sz,
            "est_gold_cost": unit["gold"] * sz,
        })
        remaining -= sz

    total_mat = sum(b["est_mat_cost"] for b in batches)
    total_gold = sum(b["est_gold_cost"] for b in batches)
    return {
        "mode": "forge",
        "hunt": h,
        "hunt_zh": FORGE_HUNT_ZH[h],
        "mat_zh": FORGE_HUNT_MAT_ZH[h],
        "possible_sets": list(FORGE_HUNT_SETS[h]),
        "slot": sl,
        "slot_zh": ge.GEAR_ZH.get(sl, sl),
        "batch_10": bool(batch_10),
        "max_crafts": mc,
        "batches": batches,
        "unit_mat_cost": unit["mat"],
        "unit_gold_cost": unit["gold"],
        "est_total_mat_cost": total_mat,
        "est_total_gold_cost": total_gold,
        "min_gold_reserve": gold_res,
        "min_mat_reserve": mat_res,
        "required_min_gold_for_full_run": gold_res + total_gold,
        "required_min_mat_for_full_run": mat_res + total_mat,
    }


def estimate_conversion_plan(
    *,
    set_name: str,
    slot: str,
    main_stat: str,
    max_count: int = DEFAULT_CONVERSION_MAX_COUNT,
    min_gem_reserve: int = DEFAULT_MIN_GEM_RESERVE,
    min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
) -> dict[str, Any]:
    """计算炼金塔右三件定向炼制消耗估算与参数合法性校验。"""
    sn = normalize_set_name(set_name)
    sl = normalize_slot(slot)
    ms = normalize_stat_name(main_stat, slot=sl)
    mc = _validate_positive_int(max_count, "max_count", max_val=50)
    gem_res = _validate_non_negative_int(min_gem_reserve, "min_gem_reserve")
    gold_res = _validate_non_negative_int(min_gold_reserve, "min_gold_reserve")

    return {
        "mode": "conversion",
        "set": sn,
        "set_zh": ge.set_display_name(sn),
        "slot": sl,
        "slot_zh": ge.GEAR_ZH.get(sl, sl),
        "main": ms,
        "main_zh": ge.STAT_ZH.get(ms, ms),
        "max_count": mc,
        "unit_gem_cost": 1,
        "unit_core_cost": CONVERSION_CORE_COST,
        "unit_gold_cost": CONVERSION_GOLD_COST,
        "est_total_gem_cost": mc,
        "est_total_core_cost": CONVERSION_CORE_COST * mc,
        "est_total_gold_cost": CONVERSION_GOLD_COST * mc,
        "min_gem_reserve": gem_res,
        "min_gold_reserve": gold_res,
        "required_min_gem_for_full_run": gem_res + mc,
        "required_min_gold_for_full_run": gold_res + CONVERSION_GOLD_COST * mc,
    }


class CraftDriver(Protocol):
    """敲铁/炼金底层驱动协议（支持真机 e7_fast_driver 与离线 Mock 注入）。"""

    def verify_environment(self) -> None: ...
    def refresh_frame(self) -> Any: ...
    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None: ...
    def read_header_text(self, mode: str) -> str: ...
    def read_gold_text(self, mode: str) -> str: ...
    def read_forge_mat_text(self) -> str: ...
    def read_forge_result_card_text(self) -> str: ...
    def read_lock_icon_crop(self, mode: str) -> Any: ...
    def read_conversion_gem_text(self) -> str: ...
    def read_conversion_preview_text(self) -> str: ...
    def read_conversion_confirm_popup_text(self) -> str: ...
    def read_conversion_result_text(self) -> str: ...


class AdbCraftDriver:
    """1280x720 实机敲铁/炼金驱动：复用 e7_fast_driver（nemu_ipc + 持久 ADB + FastOcrEngine）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        out_dir: str = "",
        capturer: fd.FastScreenCapture | None = None,
        shell: fd.PersistentAdbShell | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
    ) -> None:
        disc = fd.discover_adb_and_nemu(adb_path=adb, nemu_folder=nemu_folder, serial=serial)
        self.adb = str(disc["adb_path"] or "adb")
        self.serial = str(disc["serial"] or "")
        self.nemu_folder = str(disc["nemu_folder"] or "") or fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="craft_fallback.png",
        )
        self._shell = shell
        self.ocr = ocr_engine or fd.get_shared_fast_ocr()
        self.last_frame: Any = None

    def _get_shell(self) -> fd.PersistentAdbShell:
        if self._shell is None:
            self._shell = fd.PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def verify_environment(self) -> None:
        if not self.serial:
            raise CraftSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise CraftSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise CraftSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> Any:
        frame = self.capturer.snap()
        w, h = fd.frame_size(frame)
        if frame is not None and (w, h) != EXPECTED_RESOLUTION:
            raise CraftSafetyError("ENVIRONMENT_ERROR", f"截屏实际分辨率为 {w}x{h}，非 1280x720，已中止")
        self.last_frame = frame
        return frame

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def _frame(self) -> Any:
        return self.last_frame if self.last_frame is not None else self.refresh_frame()

    def read_header_text(self, mode: str) -> str:
        roi = FORGE_COORDS["header_roi"] if mode == "forge" else CONVERSION_COORDS["header_roi"]
        return self.ocr.ocr_full(self._frame(), roi)

    def read_gold_text(self, mode: str) -> str:
        roi = FORGE_COORDS["gold_roi"] if mode == "forge" else CONVERSION_COORDS["gold_roi"]
        return self.ocr.ocr_line(self._frame(), roi)

    def read_forge_mat_text(self) -> str:
        return self.ocr.ocr_line(self._frame(), FORGE_COORDS["mat_roi"])

    def read_forge_result_card_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), FORGE_COORDS["result_card_roi"])

    def read_lock_icon_crop(self, mode: str) -> Any:
        roi = (
            FORGE_COORDS["result_lock_icon_roi"]
            if mode == "forge"
            else CONVERSION_COORDS["result_lock_icon_roi"]
        )
        return fd.crop_roi(self._frame(), roi)

    def read_conversion_gem_text(self) -> str:
        return self.ocr.ocr_line(self._frame(), CONVERSION_COORDS["gem_roi"])

    def read_conversion_preview_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["preview_roi"])

    def read_conversion_confirm_popup_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["confirm_popup_roi"])

    def read_conversion_result_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["result_card_roi"])

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None


class CraftStateMachine:
    """钢铁工坊敲铁（--mode forge）与炼金塔定向炼制（--mode conversion）统一确定性状态机。"""

    def __init__(
        self,
        *,
        mode: str,
        driver: CraftDriver | None = None,
        dry_run: bool = True,
        # Forge params
        hunt: str = "wyvern",
        slot: str = "weapon",
        batch_10: bool = True,
        max_crafts: int = DEFAULT_MAX_CRAFTS,
        min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
        min_mat_reserve: int = DEFAULT_MIN_MAT_RESERVE,
        auto_lock_good: bool = True,
        # Conversion params
        set_name: str = "",
        main_stat: str = "",
        max_count: int = DEFAULT_CONVERSION_MAX_COUNT,
        min_gem_reserve: int = DEFAULT_MIN_GEM_RESERVE,
        # Shared eval & audit params
        stage: str = "mid_late",
        profile: ge.AccountProfile | None = None,
        rules: dict[str, Any] | None = None,
        out_dir: str = "",
        audit_log: str = "",
        progress_jsonl: str = "",
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        poll_timeout_s: float = 2.0,
        poll_interval_s: float = 0.05,
        max_verify_polls: int | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.mode = str(mode or "").strip().lower()
        if self.mode not in ("forge", "conversion"):
            raise CraftSafetyError("CONFIG_ERROR", f"不支持的制作模式: {mode!r}（仅支持 forge / conversion）")
        self.driver = driver
        self.dry_run = bool(dry_run)
        self.auto_lock_good = bool(auto_lock_good)
        self.rules = rules if rules is not None else ge.load_gear_rules()
        self.profile = profile if profile is not None else ge.AccountProfile.for_stage(stage or "mid_late", rules=self.rules)
        self.out_dir = str(out_dir or "").strip()
        self.audit_log = str(audit_log or "").strip()
        if progress_jsonl:
            self.progress_jsonl = str(progress_jsonl).strip()
        elif self.out_dir:
            self.progress_jsonl = os.path.join(self.out_dir, "craft_progress.jsonl")
        else:
            self.progress_jsonl = ""
        self.on_progress = on_progress
        self.poll_timeout_s = max(0.0, float(poll_timeout_s))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        self.max_verify_polls = max_verify_polls
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

        if self.mode == "forge":
            self.plan = estimate_forge_plan(
                hunt=hunt,
                slot=slot,
                batch_10=batch_10,
                max_crafts=max_crafts,
                min_gold_reserve=min_gold_reserve,
                min_mat_reserve=min_mat_reserve,
            )
        else:
            self.plan = estimate_conversion_plan(
                set_name=set_name,
                slot=slot,
                main_stat=main_stat,
                max_count=max_count,
                min_gem_reserve=min_gem_reserve,
                min_gold_reserve=min_gold_reserve,
            )

        self.crafted_items: list[dict[str, Any]] = []
        self.locked_good_items: list[dict[str, Any]] = []
        self.watchlist_items: list[dict[str, Any]] = []
        self.junk_audit_items: list[dict[str, Any]] = []
        self.batches_executed: int = 0
        self.stop_reason: str = ""
        self.resource_snapshots: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.last_audit_files: tuple[str, str] | None = None
        self._t0 = self._clock_fn()

    def _emit_progress(self, event: dict[str, Any]) -> None:
        if self.progress_jsonl:
            append_progress_jsonl(self.progress_jsonl, event)
        if self.on_progress is not None:
            self.on_progress(event)

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": CRAFT_SCHEMA_VERSION,
            "rule_version": str(self.rules.get("rule_version", ge.RULE_VERSION)),
            "account_stage": self.profile.stage,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": round(max(0.0, self._clock_fn() - self._t0), 3),
            "execution_mode": "dry-run" if self.dry_run else "execute",
            "craft_mode": self.mode,
            "auto_lock_good": self.auto_lock_good,
            "auto_delete_junk": False,  # 硬编码永不自动出售/萃取
            "status": status,
            "stop_reason": self.stop_reason,
            "plan": self.plan,
            "batches_executed": self.batches_executed,
            "crafted_count": len(self.crafted_items),
            "locked_good_count": len(self.locked_good_items),
            "watchlist_count": len(self.watchlist_items),
            "junk_audit_count": len(self.junk_audit_items),
            "resource_snapshots": self.resource_snapshots,
            "crafted_items": self.crafted_items,
            "locked_good_items": self.locked_good_items,
            "watchlist_items": self.watchlist_items,
            "junk_audit_items": self.junk_audit_items,
            "warnings": self.warnings,
            "progress_jsonl": self.progress_jsonl,
            "error": error,
        }

    def _persist_audit(self, report: dict[str, Any]) -> None:
        json_path = self.audit_log
        if not json_path and self.out_dir:
            json_path = os.path.join(self.out_dir, "craft_audit.json")
        if not json_path:
            return
        self.last_audit_files = write_craft_audit_report(report, json_path)

    def _auto_lock_current_card(self, item_id: str) -> dict[str, Any]:
        """对当前展示的优质/赌速成品执行三态像素检测 + 上锁点击 + 像素回读确认。"""
        assert self.driver is not None
        probe_before = lr.detect_lock_icon_state(self.driver.read_lock_icon_crop(self.mode))
        if probe_before["state"] == "unknown":
            raise CraftSafetyError(
                "LOCK_STATE_UNKNOWN",
                f"成品 {item_id} 锁图标状态为 unknown（{probe_before}），Fail-Closed 熔断不盲点。",
                {"item_id": item_id, "probe": probe_before},
            )
        if probe_before["state"] == "locked":
            return {"locked_confirmed": True, "tapped_lock": False, "before": probe_before, "after": probe_before}

        lock_xy = (
            FORGE_COORDS["result_lock_btn"]
            if self.mode == "forge"
            else CONVERSION_COORDS["result_lock_btn"]
        )
        self.driver.tap(lock_xy, wait_s=0.12, label=f"lock_crafted:{item_id}")
        last_probe = dict(probe_before)

        def _is_locked() -> bool:
            nonlocal last_probe
            last_probe = lr.detect_lock_icon_state(self.driver.read_lock_icon_crop(self.mode))
            return last_probe["state"] == "locked"

        ok = fd.wait_until(
            _is_locked,
            timeout=self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if not ok:
            raise CraftSafetyError(
                "LOCK_VERIFY_FAILED",
                f"成品 {item_id} 点击上锁后像素回读未确认 locked（after={last_probe['state']}），Fail-Closed 熔断。",
                {"item_id": item_id, "before": probe_before, "after": last_probe},
            )
        return {"locked_confirmed": True, "tapped_lock": True, "before": probe_before, "after": last_probe}

    def _evaluate_and_record_piece(
        self,
        raw_card_text: str,
        *,
        batch_index: int,
        slot_index: int,
        default_slot: str,
        default_set: str = "",
    ) -> dict[str, Any]:
        piece_id = f"{self.mode}_b{batch_index}_s{slot_index}"
        piece = parse_crafted_gear_card(
            raw_card_text,
            default_slot=default_slot,
            default_set=default_set,
            default_level=85,
            item_id=piece_id,
        )
        ev = ge.evaluate_piece(piece, profile=self.profile, rules=self.rules)
        tier, should_lock = classify_crafted_verdict(ev)

        lock_info: dict[str, Any] = {"locked_confirmed": False, "tapped_lock": False}
        disposition = "audit_only_no_delete"
        if should_lock:
            if self.auto_lock_good:
                lock_info = self._auto_lock_current_card(piece_id)
                disposition = "auto_locked"
            else:
                disposition = "good_lock_disabled"
        elif tier == "watchlist":
            disposition = "watchlist_keep_for_review"

        record = {
            "id": piece_id,
            "batch_index": batch_index,
            "slot_index": slot_index,
            "gear": piece["gear"],
            "gear_zh": ge.GEAR_ZH.get(piece["gear"], piece["gear"]),
            "set": piece["set"],
            "set_zh": ge.set_display_name(piece["set"], rules=self.rules),
            "rank": piece["rank"],
            "rank_zh": ge.RANK_ZH.get(piece["rank"], piece["rank"]),
            "level": piece["level"],
            "enhance": 0,
            "main": piece["main"],
            "main_zh": ge.STAT_ZH.get(piece["main"]["type"], piece["main"]["type"]),
            "substats": piece["substats"],
            "es": ev["es"],
            "gs": ev["gs"],
            "spd": ev["spd"],
            "scarcity": ev["scarcity"],
            "verdict": ev["verdict"],
            "tier": tier,
            "disposition": disposition,
            "locked_confirmed": bool(lock_info["locked_confirmed"]),
            "tapped_lock": bool(lock_info["tapped_lock"]),
        }
        self.crafted_items.append(record)
        if tier == "good":
            self.locked_good_items.append(record)
        elif tier == "watchlist":
            self.watchlist_items.append(record)
        else:
            self.junk_audit_items.append(record)
        return record

    def _check_forge_page_guard(self) -> None:
        assert self.driver is not None
        self.driver.refresh_frame()
        hdr = self.driver.read_header_text("forge")
        ok, missing = verify_forge_page_header(hdr)
        if not ok:
            raise CraftSafetyError(
                "PAGE_GUARD_FAILED",
                f"钢铁工坊在页守卫失败（缺关键词 {missing}，实读={hdr!r}），疑似 18:00 跨日切大厅/弹窗，立即熔断。",
                {"missing": missing, "header_text": hdr},
            )

    def _run_forge_execute(self) -> dict[str, Any]:
        assert self.driver is not None
        self.driver.verify_environment()
        self._check_forge_page_guard()

        # 切换到目标讨伐与部位页签
        self.driver.tap(FORGE_COORDS["hunt_tabs"][self.plan["hunt"]], wait_s=0.25, label=f"hunt:{self.plan['hunt']}")
        self.driver.tap(FORGE_COORDS["slot_tabs"][self.plan["slot"]], wait_s=0.25, label=f"slot:{self.plan['slot']}")

        for batch in self.plan["batches"]:
            self._check_forge_page_guard()
            gold_raw = self.driver.read_gold_text("forge")
            mat_raw = self.driver.read_forge_mat_text()
            gold_val = parse_resource_amount(gold_raw)
            mat_val = parse_resource_amount(mat_raw, prefer_ratio_left=True)
            if gold_val is None or mat_val is None:
                raise CraftSafetyError(
                    "RESOURCE_READ_FAILED",
                    f"无法解析金币或讨伐材料余额（gold={gold_raw!r}, mat={mat_raw!r}），Fail-Closed 熔断。",
                    {"gold_raw": gold_raw, "mat_raw": mat_raw},
                )
            snap = {
                "batch_index": batch["batch_index"],
                "gold": gold_val,
                "mat": mat_val,
                "est_gold_cost": batch["est_gold_cost"],
                "est_mat_cost": batch["est_mat_cost"],
            }
            self.resource_snapshots.append(snap)

            if gold_val < self.plan["min_gold_reserve"] or (gold_val - batch["est_gold_cost"]) < self.plan["min_gold_reserve"]:
                self.stop_reason = "GOLD_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break
            if mat_val < self.plan["min_mat_reserve"] or (mat_val - batch["est_mat_cost"]) < self.plan["min_mat_reserve"]:
                self.stop_reason = "MAT_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break

            craft_xy = FORGE_COORDS["craft_10_btn"] if batch["count"] == 10 else FORGE_COORDS["craft_1_btn"]
            self.driver.tap(craft_xy, wait_s=0.45, label=f"forge_craft_{batch['count']}:b{batch['batch_index']}")
            self.batches_executed += 1

            batch_records: list[dict[str, Any]] = []
            if batch["count"] == 10:
                for slot_idx, cell_xy in enumerate(FORGE_COORDS["result_grid_10"]):
                    self.driver.tap(cell_xy, wait_s=0.12, label=f"forge_res_b{batch['batch_index']}_s{slot_idx}")
                    self.driver.refresh_frame()
                    card_txt = self.driver.read_forge_result_card_text()
                    rec = self._evaluate_and_record_piece(
                        card_txt,
                        batch_index=batch["batch_index"],
                        slot_index=slot_idx,
                        default_slot=self.plan["slot"],
                    )
                    batch_records.append(rec)
            else:
                self.driver.refresh_frame()
                card_txt = self.driver.read_forge_result_card_text()
                rec = self._evaluate_and_record_piece(
                    card_txt,
                    batch_index=batch["batch_index"],
                    slot_index=0,
                    default_slot=self.plan["slot"],
                )
                batch_records.append(rec)

            # 严禁点出售/萃取，只点确认关闭结果页
            self.driver.tap(FORGE_COORDS["result_confirm_btn"], wait_s=0.35, label=f"forge_close_b{batch['batch_index']}")
            self._emit_progress({
                "event": "batch_completed",
                "batch_index": batch["batch_index"],
                "crafted": len(batch_records),
                "good_locked": sum(1 for r in batch_records if r["locked_confirmed"]),
                "watchlist": sum(1 for r in batch_records if r["tier"] == "watchlist"),
                "junk_audit_only": sum(1 for r in batch_records if r["tier"] == "junk"),
            })

        status = "stopped_reserve" if self.stop_reason else "completed"
        return self._build_report(status)

    def _check_conversion_page_guard(self) -> None:
        assert self.driver is not None
        self.driver.refresh_frame()
        hdr = self.driver.read_header_text("conversion")
        ok, missing = verify_conversion_page_header(hdr)
        if not ok:
            raise CraftSafetyError(
                "PAGE_GUARD_FAILED",
                f"炼金术师之塔在页守卫失败（缺关键词 {missing}，实读={hdr!r}），立即熔断。",
                {"missing": missing, "header_text": hdr},
            )

    def _run_conversion_execute(self) -> dict[str, Any]:
        assert self.driver is not None
        self.driver.verify_environment()

        for idx in range(1, self.plan["max_count"] + 1):
            self._check_conversion_page_guard()

            gem_raw = self.driver.read_conversion_gem_text()
            gem_val = parse_resource_amount(gem_raw, prefer_ratio_left=True)
            gold_raw = self.driver.read_gold_text("conversion")
            gold_val = parse_resource_amount(gold_raw)
            if gem_val is None or gold_val is None:
                raise CraftSafetyError(
                    "RESOURCE_READ_FAILED",
                    f"无法解析炼金塔转换石或金币余额（gem={gem_raw!r}, gold={gold_raw!r}），Fail-Closed 熔断。",
                    {"gem_raw": gem_raw, "gold_raw": gold_raw},
                )
            snap = {
                "batch_index": idx,
                "gem": gem_val,
                "gold": gold_val,
                "min_gem_reserve": self.plan["min_gem_reserve"],
            }
            self.resource_snapshots.append(snap)

            if (gem_val - 1) < self.plan["min_gem_reserve"]:
                self.stop_reason = "GEM_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break
            if (gold_val - CONVERSION_GOLD_COST) < self.plan["min_gold_reserve"]:
                self.stop_reason = "GOLD_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break

            # 全量 5 项 OCR 校验（套装 + 部位 + 主属 + 传说品质满格 + 零禁词）
            preview_txt = self.driver.read_conversion_preview_text()
            check = verify_conversion_preview(
                preview_txt,
                expected_set=self.plan["set"],
                expected_slot=self.plan["slot"],
                expected_main=self.plan["main"],
            )
            if not check["ok"]:
                self.driver.tap(CONVERSION_COORDS["cancel_btn"], wait_s=0.25, label="conversion_guard_cancel")
                raise CraftSafetyError(
                    "CONVERSION_GUARD_FAILED",
                    f"炼金塔炼制前 5 项全量校验失败（{'; '.join(check['reasons'])}），已点击取消并熔断。",
                    check,
                )

            self.driver.tap(CONVERSION_COORDS["craft_btn"], wait_s=0.3, label=f"conversion_craft:{idx}")
            self.driver.refresh_frame()
            popup_reader = getattr(self.driver, "read_conversion_confirm_popup_text", None)
            popup_txt = str(popup_reader() or "") if callable(popup_reader) else ""
            popup_chk = verify_conversion_confirm_popup(popup_txt)
            if not popup_chk["ok"]:
                self.driver.tap(CONVERSION_COORDS["cancel_btn"], wait_s=0.25, label=f"conversion_popup_cancel:{idx}")
                raise CraftSafetyError(
                    "CONVERSION_CONFIRM_POPUP_FAILED",
                    f"炼金塔确认弹窗校验失败（{'; '.join(popup_chk['reasons'])}），已点击取消并熔断。",
                    popup_chk,
                )
            self.driver.tap(CONVERSION_COORDS["confirm_btn"], wait_s=0.5, label=f"conversion_confirm:{idx}")
            self.batches_executed += 1

            self.driver.refresh_frame()
            result_txt = self.driver.read_conversion_result_text()
            rec = self._evaluate_and_record_piece(
                result_txt,
                batch_index=idx,
                slot_index=0,
                default_slot=self.plan["slot"],
                default_set=self.plan["set"],
            )
            self.driver.tap(CONVERSION_COORDS["result_confirm_btn"], wait_s=0.3, label=f"conversion_close:{idx}")
            self._emit_progress({
                "event": "conversion_completed",
                "batch_index": idx,
                "item_id": rec["id"],
                "es": rec["es"],
                "spd": rec["spd"],
                "verdict": rec["verdict"],
                "locked_confirmed": rec["locked_confirmed"],
                "disposition": rec["disposition"],
            })

        status = "stopped_reserve" if self.stop_reason else "completed"
        return self._build_report(status)

    def run(self) -> dict[str, Any]:
        if self.dry_run:
            self._emit_progress({"event": "dry_run_plan", "craft_mode": self.mode, "plan": self.plan})
            report = self._build_report("dry_run_ok")
            self._persist_audit(report)
            return report

        if self.driver is None:
            raise CraftSafetyError("DRIVER_MISSING", "执行模式(--execute)缺少可用 CraftDriver 实例。")

        try:
            report = self._run_forge_execute() if self.mode == "forge" else self._run_conversion_execute()
        except CraftSafetyError as exc:
            err_obj = {"code": exc.code, "message": exc.message, "details": exc.details}
            self._emit_progress({"event": "aborted", "craft_mode": self.mode, "error": err_obj})
            report = self._build_report("aborted", error=err_obj)
            self._persist_audit(report)
            raise

        self._persist_audit(report)
        return report


def format_craft_summary(report: dict[str, Any]) -> str:
    """格式化全简体中文敲铁/炼金审计摘要与明细表。"""
    plan = report.get("plan") or {}
    cmode = report.get("craft_mode")
    title = "钢铁工坊敲铁报告" if cmode == "forge" else "炼金术师之塔定向炼制报告"
    lines = [
        f"=== {title} [{str(report.get('execution_mode', '')).upper()}] ===",
        (
            f"状态: {report.get('status')} | 停机原因: {report.get('stop_reason') or '正常完成'} | "
            f"规则: v{report.get('rule_version', ge.RULE_VERSION)} | 账号阶段: {report.get('account_stage')} | "
            f"自动上锁好胚: {report.get('auto_lock_good')} | 废胚自动删装: 禁用(严格仅审计)"
        ),
    ]
    if cmode == "forge":
        lines.append(
            f"计划: {plan.get('hunt_zh')} · {plan.get('slot_zh')} | 上限 {plan.get('max_crafts')} 次"
            f"({'10连优先' if plan.get('batch_10') else '单敲'}) | "
            f"预估消耗: {plan.get('mat_zh')} {plan.get('est_total_mat_cost'):,} / 金币 {plan.get('est_total_gold_cost'):,} | "
            f"预留底线: 金币>={plan.get('min_gold_reserve'):,} & 材料>={plan.get('min_mat_reserve'):,}"
        )
    else:
        lines.append(
            f"计划: {plan.get('set_zh')} · {plan.get('slot_zh')} · 主属性 {plan.get('main_zh')} | "
            f"上限 {plan.get('max_count')} 次 | 预估消耗: 转换石 {plan.get('est_total_gem_cost')} / "
            f"根源 {plan.get('est_total_core_cost')} / 金币 {plan.get('est_total_gold_cost'):,} | "
            f"转换石预留>={plan.get('min_gem_reserve')}"
        )

    lines.append(
        f"产出统计: 执行批次={report.get('batches_executed', 0)} | 成品={report.get('crafted_count', 0)} | "
        f"绿灯/赌速={report.get('locked_good_count', 0)} | 黄灯观望={report.get('watchlist_count', 0)} | "
        f"废胚仅记审计={report.get('junk_audit_count', 0)}"
    )
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code')}] {err.get('message')}")

    if report.get("crafted_items"):
        lines.extend([
            "",
            "| 编号 | 套装·部位 | 品质 | 主属性 | 副属性 | ES/速 | 评估结论 | 处置 |",
            "| :--- | :--- | :---: | :--- | :--- | :---: | :--- | :---: |",
        ])
        for it in report["crafted_items"]:
            subs = " / ".join(f"{ge.STAT_ZH.get(s['type'], s['type'])} {s['value']}" for s in it.get("substats", ()))
            m_obj = it.get("main") or {}
            main_s = f"{it.get('main_zh', m_obj.get('type', ''))} {m_obj.get('value', '')}"
            lines.append(
                f"| {it['id']} | {it['set_zh']}·{it['gear_zh']} | {it['rank_zh']} | {main_s} | "
                f"{subs} | {it['es']}/{it['spd']} | {it['verdict']} | {it['disposition']} |"
            )

    if report.get("execution_mode") == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式（0 点击），已输出完整消耗估算与预留底线校验；加 --execute 才操作实机。")
    return "\n".join(lines)


def write_craft_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    """落盘结构化 craft_audit.json 与同步 Markdown 摘要。"""
    abs_json = _atomic_write_json(json_path, report)
    if not md_path:
        stem, ext = os.path.splitext(abs_json)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{abs_json}.md"
    abs_md = os.path.abspath(md_path)
    mdir = os.path.dirname(abs_md)
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(abs_md, "w", encoding="utf-8") as fh:
        fh.write(format_craft_summary(report) + "\n")
    return abs_json, abs_md


def register_craft_subparser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 craft 子命令解析器（钢铁工坊敲铁 + 炼金塔定向炼制）。"""
    p = sub.add_parser(
        "craft",
        help="钢铁工坊 10 连敲铁(--mode forge) 与 炼金塔定向炼制(--mode conversion) 状态机（默认 --dry-run，禁删废胚）",
    )
    p.add_argument("--mode", choices=["forge", "conversion"], default="forge", help="制作模式：forge(敲铁) / conversion(炼金)")
    # Forge options
    p.add_argument("--hunt", default="wyvern", help="讨伐类别: wyvern|golem|banshee|azimanak|caides")
    p.add_argument("--slot", default="weapon", help="装备部位: weapon|helmet|armor|necklace|ring|boots")
    p.add_argument("--batch-10", dest="batch_10", action="store_true", default=True, help="优先 10 连敲铁（默认开启）")
    p.add_argument("--no-batch-10", dest="batch_10", action="store_false", help="关闭 10 连改为逐次单敲")
    p.add_argument("--max-crafts", dest="max_crafts", type=int, default=DEFAULT_MAX_CRAFTS, help="敲铁硬上限（默认 10）")
    p.add_argument("--min-gold-reserve", dest="min_gold_reserve", type=int, default=DEFAULT_MIN_GOLD_RESERVE, help="金币预留底线（默认 50,000,000）")
    p.add_argument("--min-mat-reserve", dest="min_mat_reserve", type=int, default=DEFAULT_MIN_MAT_RESERVE, help="讨伐材料预留底线（默认 2000）")
    p.add_argument("--auto-lock-good", dest="auto_lock_good", action="store_true", default=True, help="绿灯/赌速胚自动点击上锁并回读确认（默认开启）")
    p.add_argument("--no-auto-lock-good", dest="auto_lock_good", action="store_false", help="关闭优质胚自动上锁")
    # Conversion options
    p.add_argument("--set", dest="set_name", default="", help="炼金目标套装名（中英文均可，如 SpeedSet/速度套）")
    p.add_argument("--main", dest="main_stat", default="", help="炼金目标主属性（如 Speed/速度/暴击伤害%%/生命%%）")
    p.add_argument("--max-count", dest="max_count", type=int, default=DEFAULT_CONVERSION_MAX_COUNT, help="炼金上限次数（默认 1）")
    p.add_argument("--min-gem-reserve", dest="min_gem_reserve", type=int, default=DEFAULT_MIN_GEM_RESERVE, help="转换根源/转换石预留底线（默认 2）")
    # Shared options
    p.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="mid_late", help="gear_eval 账号阶段（默认 mid_late）")
    p.add_argument("--export", default="", help="可选 Fribbels 导出 JSON（用于推导真实账号画像）")
    p.add_argument("--audit-log", dest="audit_log", default="", help="审计 JSON 输出路径（默认 <out-dir>/craft_audit.json）")
    p.add_argument("--progress-jsonl", dest="progress_jsonl", default="", help="逐批实时进度 JSONL 输出路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--rules"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", dest="dry_run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", dest="json_out", action="store_true")
    return p


def run_craft_cli(args: Any) -> int:
    """e7_cli.py craft 子命令主入口（默认 --dry-run 严格 0 点击，显式 --execute 才实机执行）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    progress_jsonl = str(getattr(args, "progress_jsonl", "") or "").strip()
    driver: CraftDriver | None = None

    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        export_path = str(getattr(args, "export", "") or "").strip()
        profile: ge.AccountProfile | None = None
        if export_path and os.path.isfile(export_path):
            with open(export_path, encoding="utf-8") as fh:
                raw_exp = json.load(fh)
            exp_items = raw_exp.get("items", raw_exp) if isinstance(raw_exp, dict) else raw_exp
            if isinstance(exp_items, list) and exp_items:
                profile = ge.AccountProfile.from_items(exp_items, rules=rules)

        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbCraftDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )

        sm = CraftStateMachine(
            mode=str(getattr(args, "mode", "forge") or "forge"),
            driver=driver,
            dry_run=dry_run,
            hunt=str(getattr(args, "hunt", "wyvern") or "wyvern"),
            slot=str(getattr(args, "slot", "weapon") or "weapon"),
            batch_10=bool(getattr(args, "batch_10", True)),
            max_crafts=getattr(args, "max_crafts", DEFAULT_MAX_CRAFTS),
            min_gold_reserve=getattr(args, "min_gold_reserve", DEFAULT_MIN_GOLD_RESERVE),
            min_mat_reserve=getattr(args, "min_mat_reserve", DEFAULT_MIN_MAT_RESERVE),
            auto_lock_good=bool(getattr(args, "auto_lock_good", True)),
            set_name=str(getattr(args, "set_name", "") or ""),
            main_stat=str(getattr(args, "main_stat", "") or ""),
            max_count=getattr(args, "max_count", DEFAULT_CONVERSION_MAX_COUNT),
            min_gem_reserve=getattr(args, "min_gem_reserve", DEFAULT_MIN_GEM_RESERVE),
            stage=str(getattr(args, "stage", "mid_late") or "mid_late"),
            profile=profile,
            rules=rules,
            out_dir=out_dir,
            audit_log=audit_log,
            progress_jsonl=progress_jsonl,
        )
        report = sm.run()
    except (CraftSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_craft_summary(report))
    return 0


def _build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》钢铁工坊敲铁与炼金塔定向炼制独立 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_craft_subparser(sub)
    return parser


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("craft", "-h", "--help"):
        argv = ["craft", *argv]
    sys.exit(run_craft_cli(_build_standalone_parser().parse_args(argv)))
