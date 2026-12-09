#!/usr/bin/env python3
"""《第七史诗》全员配装 15 项确定性机械硬门禁预审与交互式 HTML 审核报告生成器（零硬编码，Orca/浏览器双兼容）。"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
from typing import Any, Iterable

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gear_eval as ge

REPORT_SCHEMA_VERSION: str = "1.10"
DEFAULT_REPORT_TITLE: str = "《第七史诗》全员配装透明审核报告"
MAX_HTML_BYTES: int = 512 * 1024

CRIT_OVERFLOW_THRESHOLD: float = 112.0
CRIT_SHORTFALL_MIN: float = 85.0
CRIT_SHORTFALL_MAX: float = 99.0
CORE_MIN_EFFECTIVE_LEVEL: int = 78
UNUSED_GODROLL_MIN_GS: float = 74.0
BENCH_GODROLL_MIN_GS: float = 72.0
BENCH_GODROLL_MIN_SPD: float = 16.0
DEFAULT_PURE_BAG_MAX_GS: float = 68.0
DEFAULT_ZERO_CRIT_MAX_CR: float = 35.0
DEFAULT_AUTO_CRIT_MAX_CR: float = 40.0
ZIO_TARGET_CR_MAX: float = 58.0
CONSTELLATION_DPS_MIN_CR: float = 85.0
# STOVE 公告 10773265 (2025-06-05) 与最新实证：6 个祝福星座（5 属性 Boss 各 1 座 + 1 通用星座，每座 5 槽共 30 槽；通用星座可选跳过即 25 槽）
DEFAULT_BLESSING_CONSTELLATION_COUNT: int = 6
DEFAULT_BLESSING_SLOTS_PER_CONSTELLATION: int = 5
DEFAULT_BLESSING_SLOTS: int = 30
SKIP_UNIVERSAL_BLESSING_SLOTS: int = 25
BLESSING_NIGHTMARE_MIN_ES: float = 1600.0
BLESSING_RESET_COOLDOWN_DAYS: int = 7
ABYSSAL_YUFINE_MIN_DEF: float = 2000.0
ZIO_BONUS_CRIT: float = 50.0
CORE_EHP_REGRESSION_RATIO: float = 0.15
CORE_DMG_REGRESSION_RATIO: float = 0.12

CORE_STAT_KEYS: tuple[str, ...] = ("atk", "hp", "def", "spd", "cr", "cd", "eff", "res")
STAT_LABELS_ZH: dict[str, str] = {
    "atk": "攻击",
    "hp": "生命",
    "def": "防御",
    "spd": "速度",
    "cr": "暴击率",
    "cd": "暴击伤害",
    "eff": "效果命中",
    "res": "效果抗性",
    "ehp": "有效血量",
    "cp": "战斗力",
    "gs": "装分GS",
}
PCT_STAT_KEYS: frozenset[str] = frozenset({"cr", "cd", "eff", "res"})

AUTO_CRIT_HEROES: frozenset[str] = frozenset(
    {
        "afternoon soak flan",
        "midnight gala lilias",
        "charlotte",
        "lone crescent bellona",
        "martial artist ken",
        "hwayoung",
        "senya",
        "beehoo",
        "gunther",
        "inferno khawazu",
    }
)
ZIO_NAMES: frozenset[str] = frozenset({"zio", "智武"})
ABYSSAL_YUFINE_NAMES: frozenset[str] = frozenset({"abyssal yufine", "深渊优芬妮"})

_TANK_SUPPORT_ROLES: frozenset[str] = frozenset(
    {
        "tank",
        "healer",
        "soulweaver",
        "support",
        "mitigation",
        "纯肉",
        "奶妈",
        "辅助",
        "坦克",
        "精灵师",
    }
)
_HIGH_RES_ROLES: frozenset[str] = frozenset(
    {"high_res", "resist", "cleanser", "er_tank", "er_healer", "高抗", "高抗手", "解控"}
)
_HIGH_EFF_ROLES: frozenset[str] = frozenset(
    {"debuffer", "control", "high_eff", "opener", "控制", "高命中", "先手"}
)
_AUTO_CRIT_ROLES: frozenset[str] = frozenset(
    {"auto_crit", "no_crit", "cannot_crit", "必暴", "不可暴击"}
)
_CORE_TIERS: frozenset[str] = frozenset({"T0", "T0.5", "T1", "CORE", "主力"})
_NON_CORE_TIERS: frozenset[str] = frozenset({"T2", "T3", "PVE", "BENCH", "仓管", "工具人"})
_OFFENSE_MOD_TARGETS: frozenset[str] = frozenset(
    {"CriticalHitChancePercent", "CriticalHitDamagePercent", "AttackPercent", "Attack"}
)
_OFFENSE_RIGHT_MAINS: frozenset[str] = frozenset(
    {"AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent"}
)
_BENCH_TIERS: frozenset[str] = frozenset({"T3", "BENCH", "BLESSING", "仓管", "衣架", "祝福"})
_BENCH_ROLES: frozenset[str] = frozenset({"bench", "hanger", "blessing", "仓管", "衣架", "祝福"})

# Check #15: 实用角色套装完整性与定位自洽守卫常数
_HP_BRUISER_ROLES: frozenset[str] = frozenset({"hp_bruiser", "bruiser_hp", "生命斗士"})
_HP_TANK_ROLES: frozenset[str] = frozenset(
    {"hp_tank", "tank", "er_tank", "mitigation", "hp_knight", "纯肉", "坦克", "生命坦克"}
)
_SOUL_WEAVER_ROLES: frozenset[str] = frozenset(
    {"soul_weaver", "soulweaver", "manauser", "er_healer", "healer", "奶妈", "精灵师"}
)
_OPENER_ROLES: frozenset[str] = frozenset({"opener", "speed_opener", "高速启动手", "启动手"})
_EXPLICIT_OFFENSE_ROLES: frozenset[str] = frozenset(
    {"dps", "atk_dps", "cleaver", "atk_bruiser", "atk_healer", "debuff_dps", "crit_dps"}
)
_HP_SCALING_ROLES: frozenset[str] = _HP_BRUISER_ROLES | _HP_TANK_ROLES | _SOUL_WEAVER_ROLES
_DEFAULT_HP_SCALING_HERO_ROLE: dict[str, str] = {
    "krau": "hp_tank",
    "克劳乌": "hp_tank",
    "yulha": "hp_tank",
    "优尔哈": "hp_tank",
    "eaton": "hp_tank",
    "伊顿": "hp_tank",
    "crimson armin": "hp_tank",
    "红焰亚敏": "hp_tank",
    "fallen cecilia": "hp_tank",
    "堕落的赛西莉亚": "hp_tank",
    "adventurer ras": "hp_tank",
    "冒险家拉斯": "hp_tank",
    "brieg": "hp_tank",
    "布里克": "hp_tank",
    "choux": "hp_bruiser",
    "小泡芙": "hp_bruiser",
    "alencia": "hp_bruiser",
    "艾莲西雅": "hp_bruiser",
    "belian": "hp_bruiser",
    "伯里安": "hp_bruiser",
    "destina": "soul_weaver",
    "戴丝蒂娜": "soul_weaver",
    "roana": "soul_weaver",
    "罗安纳": "soul_weaver",
    "ruele of light": "soul_weaver",
    "光之瑞儿": "soul_weaver",
    "tamarinne": "soul_weaver",
    "塔玛林尔": "soul_weaver",
    "elena": "soul_weaver",
    "艾蕾娜": "soul_weaver",
    "diene": "soul_weaver",
    "迪埃妮": "soul_weaver",
    "angelic montmorancy": "soul_weaver",
    "守护天使蒙茉朗西": "soul_weaver",
}
_HP_TANK_FORBIDDEN_RIGHT_MAINS: frozenset[str] = frozenset(
    {"AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent"}
)
_HP_BRUISER_FORBIDDEN_RIGHT_MAINS: frozenset[str] = frozenset({"AttackPercent"})
_OPENER_BAD_BOOTS_MAINS: frozenset[str] = frozenset({"AttackPercent", "HealthPercent", "DefensePercent"})
_RIGHT_SLOTS: tuple[str, ...] = ("Necklace", "Ring", "Boots")
HP_INVERSION_ATK_MIN: float = 80.0
HP_INVERSION_ATK_GAP: float = 25.0
HP_INVERSION_LOW_HP_ATK_MIN: float = 65.0
HP_INVERSION_LOW_HP_MAX: float = 50.0

# Check #8: 定位保护源词条表（防止变换石洗掉角色核心词条）
KIT_PROTECTED_SOURCES: dict[str, frozenset[str]] = {
    "atk_bruiser": frozenset({"AttackPercent", "Speed"}),
    "atk_dps": frozenset({"AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"}),
    "debuff_dps": frozenset({"EffectivenessPercent", "Speed"}),
    "er_tank": frozenset({"EffectResistancePercent", "HealthPercent", "DefensePercent", "Speed"}),
    "er_healer": frozenset({"EffectResistancePercent", "HealthPercent", "DefensePercent", "Speed"}),
    "er_support": frozenset({"EffectResistancePercent", "Speed"}),
    "high_res": frozenset({"EffectResistancePercent", "Speed"}),
    "high_eff": frozenset({"EffectivenessPercent", "Speed"}),
}

# Check #10: 机制套装硬冲突默认表（可通过策略 JSON 外置覆盖/扩展）
DEFAULT_AOE_NO_PENETRATION_HEROES: frozenset[str] = frozenset(
    {
        "straze",
        "arbiter vildred",
        "vivian",
        "seaside bellona",
        "blood blade karin",
        "celestial mercedes",
    }
)
DEFAULT_ZERO_CRIT_HEROES: frozenset[str] = frozenset(
    {
        "holiday yufine",
        "achates",
        "destina",
        "roana",
        "tamarinne",
        "ruele of light",
        "hwayoung",
        "senya",
        "beehoo",
        "gunther",
        "inferno khawazu",
    }
)
_ELEMENT_ALIASES: dict[str, str] = {
    "fire": "fire",
    "火": "fire",
    "火系": "fire",
    "ice": "ice",
    "water": "ice",
    "水": "ice",
    "水系": "ice",
    "wind": "wind",
    "earth": "wind",
    "木": "wind",
    "木系": "wind",
    "自然": "wind",
    "light": "light",
    "光": "light",
    "光系": "light",
    "dark": "dark",
    "暗": "dark",
    "暗系": "dark",
}
_ANY_CONSTRAINT_TOKENS: frozenset[str] = frozenset({"any", "all", "*", "不限", "任意", "无限制"})
_HERO_CLASS_ALIASES: dict[str, str] = {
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
    "mana_user": "manauser",
    "mana-user": "manauser",
    "soulweaver": "manauser",
    "soul_weaver": "manauser",
    "soul-weaver": "manauser",
    "soul weaver": "manauser",
    "sw": "manauser",
    "精灵师": "manauser",
}
_ZODIAC_ALIASES: dict[str, str] = {
    "aries": "aries",
    "ram": "aries",
    "白羊座": "aries",
    "白羊": "aries",
    "牡羊座": "aries",
    "牡羊": "aries",
    "taurus": "taurus",
    "bull": "taurus",
    "金牛座": "taurus",
    "金牛": "taurus",
    "gemini": "gemini",
    "twins": "gemini",
    "双子座": "gemini",
    "双子": "gemini",
    "cancer": "cancer",
    "crab": "cancer",
    "巨蟹座": "cancer",
    "巨蟹": "cancer",
    "leo": "leo",
    "lion": "leo",
    "狮子座": "leo",
    "狮子": "leo",
    "virgo": "virgo",
    "maiden": "virgo",
    "处女座": "virgo",
    "处女": "virgo",
    "室女座": "virgo",
    "室女": "virgo",
    "libra": "libra",
    "scales": "libra",
    "天秤座": "libra",
    "天秤": "libra",
    "天平座": "libra",
    "天平": "libra",
    "scorpio": "scorpio",
    "scorpion": "scorpio",
    "scorpius": "scorpio",
    "天蝎座": "scorpio",
    "天蝎": "scorpio",
    "sagittarius": "sagittarius",
    "archer": "sagittarius",
    "射手座": "sagittarius",
    "射手": "sagittarius",
    "人马座": "sagittarius",
    "人马": "sagittarius",
    "capricorn": "capricorn",
    "capricornus": "capricorn",
    "goat": "capricorn",
    "摩羯座": "capricorn",
    "摩羯": "capricorn",
    "魔羯座": "capricorn",
    "魔羯": "capricorn",
    "山羊座": "capricorn",
    "山羊": "capricorn",
    "aquarius": "aquarius",
    "waterbearer": "aquarius",
    "water_bearer": "aquarius",
    "water-bearer": "aquarius",
    "water bearer": "aquarius",
    "水瓶座": "aquarius",
    "水瓶": "aquarius",
    "宝瓶座": "aquarius",
    "宝瓶": "aquarius",
    "pisces": "pisces",
    "fish": "pisces",
    "fishes": "pisces",
    "双鱼座": "pisces",
    "双鱼": "pisces",
}
_CANONICAL_ZODIACS: frozenset[str] = frozenset(_ZODIAC_ALIASES.values())
_TOT_GS_TEXT_RE = re.compile(
    r"(?:tot(?:al)?_?gs(?:_?delta)?|净总\s*GS|总\s*GS\s*差?)\s*[:=：]?\s*([+-]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

_BUILTIN_HERO_ZH: dict[str, str] = {
    "Sigret": "赛珂兰特",
    "Furious": "尤贝乌斯",
    "Muwi": "武蔚",
    "Brieg": "布里克",
    "Seaside Bellona": "海边的维尔萝娜",
    "Bellona": "维尔萝娜",
    "Straze": "史瑞杰思",
    "Vivian": "薇薇安",
    "Cermia": "洁若米亚",
    "Immortal Wukong": "不灭神机悟空",
    "Cecilia": "赛西莉亚",
    "Watcher Schuri": "注视者修里",
    "Mascot Hazel": "吉祥物海兹",
    "Tamarinne": "塔玛林尔",
    "Iseria": "伊赛丽亚",
    "Roana": "罗安纳",
    "Adventurer Ras": "冒险家拉斯",
    "Sinful Angelica": "罪戾的安洁莉卡",
    "Commander Lorina": "指挥官萝里娜",
    "Angelic Montmorancy": "守护天使蒙茉朗西",
    "Zio": "智武",
    "Abyssal Yufine": "深渊优芬妮",
    "Afternoon Soak Flan": "午后浸泡芙兰",
    "Midnight Gala Lilias": "午夜盛宴莉莉亚斯",
    "Charlotte": "夏绿蒂",
    "Lone Crescent Bellona": "孤挺花维尔萝娜",
    "Martial Artist Ken": "武斗家肯恩",
    "Hwayoung": "和英",
    "Senya": "赛娜",
    "Beehoo": "琵沪",
    "Destina": "戴丝蒂娜",
    "Ruele of Light": "光之瑞儿",
    "Elena": "艾蕾娜",
    "Diene": "迪埃妮",
    "Landy": "兰蒂",
    "Cerise": "赛瑞丝",
    "Krau": "克劳乌",
    "Choux": "小泡芙",
}

_SET_PIECE_REQ: dict[str, int] = {
    "SpeedSet": 4,
    "AttackSet": 4,
    "DestructionSet": 4,
    "LifestealSet": 4,
    "CounterSet": 4,
    "RageSet": 4,
    "RevengeSet": 4,
    "InjurySet": 4,
    "ProtectionSet": 4,
    "ReversalSet": 4,
    "RiposteSet": 4,
    "FervorSet": 4,
    "WeakeningSet": 4,
    "HealthSet": 2,
    "DefenseSet": 2,
    "CriticalSet": 2,
    "HitSet": 2,
    "ResistSet": 2,
    "UnitySet": 2,
    "ImmunitySet": 2,
    "PenetrationSet": 2,
    "TorrentSet": 2,
}
FOUR_PIECE_SETS: frozenset[str] = frozenset(k for k, v in _SET_PIECE_REQ.items() if v == 4)
TWO_PIECE_SETS: frozenset[str] = frozenset(k for k, v in _SET_PIECE_REQ.items() if v == 2)

_WAVE_NUM_RE = re.compile(r"(\d+)")


def _norm_token(value: Any) -> str:
    return str(value or "").strip().lower()


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    return int(round(_safe_float(value, float(default))))


def _parse_wave(raw_wave: Any) -> tuple[int | None, str]:
    if raw_wave is None or raw_wave == "":
        return None, "未分波"
    if isinstance(raw_wave, int) and not isinstance(raw_wave, bool):
        return raw_wave, f"Wave {raw_wave}"
    text = str(raw_wave).strip()
    if not text:
        return None, "未分波"
    match = _WAVE_NUM_RE.search(text)
    if match:
        num = int(match.group(1))
        label = text if ("wave" in text.lower() or "波" in text) else f"Wave {num}"
        return num, label
    return None, text


def _normalize_rationales(
    rationales: dict[str, Any] | list[dict[str, Any]] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[str]]:
    """标准化 rationales 输入，返回 (hero_map_by_lower_key, waves_map, explicit_mod_gems, extra_pve)."""
    hero_map: dict[str, dict[str, Any]] = {}
    waves_map: dict[str, Any] = {}
    explicit_mods: list[dict[str, Any]] = []
    extra_pve: list[str] = []
    if not rationales:
        return hero_map, waves_map, explicit_mods, extra_pve

    if isinstance(rationales, list):
        for entry in rationales:
            if not isinstance(entry, dict):
                continue
            for key_name in ("id", "name", "hero", "name_zh"):
                val = entry.get(key_name)
                if val:
                    hero_map[_norm_token(val)] = entry
        return hero_map, waves_map, explicit_mods, extra_pve

    if not isinstance(rationales, dict):
        return hero_map, waves_map, explicit_mods, extra_pve

    if isinstance(rationales.get("waves"), dict):
        waves_map.update(rationales["waves"])
    if isinstance(rationales.get("mod_gems"), list):
        explicit_mods.extend(m for m in rationales["mod_gems"] if isinstance(m, dict))
    if isinstance(rationales.get("mod_recommendations"), list):
        explicit_mods.extend(m for m in rationales["mod_recommendations"] if isinstance(m, dict))
    if isinstance(rationales.get("pve_protected"), list):
        extra_pve.extend(str(x) for x in rationales["pve_protected"] if str(x).strip())

    meta_keys = {"heroes", "waves", "mod_gems", "mod_recommendations", "pve_protected", "summary", "title"}
    heroes_src = rationales.get("heroes")
    if isinstance(heroes_src, dict):
        for k, v in heroes_src.items():
            if isinstance(v, dict):
                hero_map[_norm_token(k)] = v
                for alt in (v.get("id"), v.get("name"), v.get("name_zh")):
                    if alt:
                        hero_map[_norm_token(alt)] = v
    elif isinstance(heroes_src, list):
        for entry in heroes_src:
            if isinstance(entry, dict):
                for alt in (entry.get("id"), entry.get("name"), entry.get("hero"), entry.get("name_zh")):
                    if alt:
                        hero_map[_norm_token(alt)] = entry

    for k, v in rationales.items():
        if k in meta_keys:
            continue
        if isinstance(v, dict):
            hero_map[_norm_token(k)] = v
            for alt in (v.get("id"), v.get("name"), v.get("name_zh")):
                if alt:
                    hero_map[_norm_token(alt)] = v
    return hero_map, waves_map, explicit_mods, extra_pve


def _lookup_hero_entry(hero: dict[str, Any], mapping: dict[str, Any]) -> Any:
    if not mapping:
        return None
    for candidate in (hero.get("id"), hero.get("name"), hero.get("name_zh"), hero.get("zh_name")):
        tok = _norm_token(candidate)
        if tok and tok in mapping:
            return mapping[tok]
    return None


def _resolve_hero_zh(
    hero: dict[str, Any],
    rationale: dict[str, Any] | None = None,
    zh_map: dict[str, str] | None = None,
) -> str:
    if rationale:
        for k in ("name_zh", "zh_name", "display_name"):
            val = str(rationale.get(k) or "").strip()
            if val:
                return val
    for k in ("name_zh", "zh_name", "display_name"):
        val = str(hero.get(k) or "").strip()
        if val:
            return val
    name = str(hero.get("name") or hero.get("id") or "未知角色").strip()
    if zh_map and name in zh_map:
        return str(zh_map[name])
    if name in _BUILTIN_HERO_ZH:
        return _BUILTIN_HERO_ZH[name]
    return name


def _index_items(data: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    if not isinstance(data, dict):
        return idx
    for it in data.get("items") or ():
        if isinstance(it, dict) and it.get("id") is not None:
            idx[str(it["id"])] = it
    for hero in data.get("heroes") or ():
        if not isinstance(hero, dict):
            continue
        eq = hero.get("equipment")
        if isinstance(eq, dict):
            for it in eq.values():
                if isinstance(it, dict) and it.get("id") is not None:
                    idx.setdefault(str(it["id"]), it)
    return idx


def _extract_hero_equipment(
    hero: dict[str, Any],
    item_by_id: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    eq = hero.get("equipment")
    if isinstance(eq, dict):
        for slot in ge.ALL_SLOTS:
            raw = eq.get(slot)
            if isinstance(raw, dict) and raw.get("id") is not None:
                result[slot] = raw
            elif isinstance(raw, str) and raw in item_by_id:
                result[slot] = item_by_id[raw]
        return result
    if eq is None:
        hid = str(hero.get("id") or "")
        hname = str(hero.get("name") or "")
        for it in item_by_id.values():
            eq_id = str(it.get("equippedById") or "")
            eq_name = str(it.get("equippedByName") or "")
            if (hid and eq_id == hid) or (not hid and hname and eq_name == hname):
                slot = str(it.get("gear") or "")
                if slot in ge.ALL_SLOTS:
                    result[slot] = it
    return result


def _extract_hero_stats(
    hero: dict[str, Any],
    equipment: dict[str, dict[str, Any]],
    rules: dict[str, Any] | None = None,
) -> dict[str, float]:
    src_nested = hero.get("stats") if isinstance(hero.get("stats"), dict) else {}
    if not src_nested and isinstance(hero.get("finalStats"), dict):
        src_nested = hero["finalStats"]

    aliases: dict[str, tuple[str, ...]] = {
        "atk": ("atk", "attack", "Attack"),
        "hp": ("hp", "health", "Health"),
        "def": ("def", "defense", "Defense"),
        "spd": ("spd", "speed", "Speed"),
        "cr": ("cr", "crit", "critChance", "CriticalHitChancePercent"),
        "cd": ("cd", "critDamage", "CriticalHitDamagePercent"),
        "eff": ("eff", "effectiveness", "EffectivenessPercent"),
        "res": ("res", "effectResistance", "EffectResistancePercent"),
        "ehp": ("ehp", "effectiveHp"),
        "cp": ("cp", "combatPower"),
        "score": ("score", "gs", "gearScore"),
    }
    stats: dict[str, float] = {}
    for canonical, keys in aliases.items():
        found = None
        for k in keys:
            if k in hero and hero[k] is not None:
                found = hero[k]
                break
        if found is None:
            for k in keys:
                if k in src_nested and src_nested[k] is not None:
                    found = src_nested[k]
                    break
        stats[canonical] = round(_safe_float(found, 0.0), 1)

    gear_gs = round(sum(ge.calc_gs(it, rules=rules) for it in equipment.values()), 1)
    stats["gs"] = stats["score"] if stats["score"] > 0 else gear_gs
    if stats["ehp"] <= 0 and stats["hp"] > 0:
        stats["ehp"] = round(stats["hp"] * (stats["def"] / 300.0 + 1.0), 0)
    return stats


def _compute_active_sets(equipment: dict[str, dict[str, Any]], rules: dict[str, Any] | None = None) -> list[str]:
    counts: dict[str, int] = {}
    for it in equipment.values():
        sn = str(it.get("set") or "")
        if sn:
            counts[sn] = counts.get(sn, 0) + 1
    active: list[str] = []
    for sn, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        req = _SET_PIECE_REQ.get(sn, 2)
        times = cnt // req
        for _ in range(times):
            active.append(ge.set_display_name(sn, rules=rules))
    return active


def _build_protected_tokens(
    pve_protected: Iterable[str] | None,
    extra_pve: list[str],
    zh_map: dict[str, str] | None = None,
) -> set[str]:
    base_list = list(ge.DEFAULT_PVE_PROTECTED) if pve_protected is None else [str(x) for x in pve_protected]
    tokens: set[str] = set()
    for raw in (*base_list, *extra_pve):
        tok = _norm_token(raw)
        if not tok:
            continue
        tokens.add(tok)
        if raw in _BUILTIN_HERO_ZH:
            tokens.add(_norm_token(_BUILTIN_HERO_ZH[raw]))
        if zh_map and raw in zh_map:
            tokens.add(_norm_token(zh_map[raw]))
    for en, zh in _BUILTIN_HERO_ZH.items():
        if _norm_token(zh) in tokens:
            tokens.add(_norm_token(en))
    return tokens


def _is_hero_in_tokens(hero: dict[str, Any], hero_zh: str, tokens: set[str]) -> bool:
    for candidate in (hero.get("id"), hero.get("name"), hero.get("name_zh"), hero_zh):
        tok = _norm_token(candidate)
        if tok and tok in tokens:
            return True
    return False


def _infer_hero_roles(
    hero: dict[str, Any],
    hero_zh: str,
    stats: dict[str, float],
    rationale: dict[str, Any] | None = None,
) -> set[str]:
    tags: set[str] = set()
    raw_role = str((rationale or {}).get("role") or hero.get("role") or "").strip().lower()
    role_parts = [p for p in re.split(r"[\s,/|+]+", raw_role) if p]
    for part in role_parts:
        if part in _TANK_SUPPORT_ROLES:
            tags.add("tank_support")
        if part in _HIGH_RES_ROLES or part.startswith("er_"):
            tags.add("high_res")
        if part in _HIGH_EFF_ROLES:
            tags.add("high_eff")
        if part in _AUTO_CRIT_ROLES:
            tags.add("auto_crit")
        if part in ("zio", "智武"):
            tags.add("zio")
        if part in KIT_PROTECTED_SOURCES or part.startswith("er_"):
            tags.add(part)
        if part in _BENCH_ROLES:
            tags.add("bench")

    name_l = _norm_token(hero.get("name"))
    zh_l = _norm_token(hero_zh)
    if name_l in AUTO_CRIT_HEROES or zh_l in {
        "午后浸泡芙兰",
        "午夜盛宴莉莉亚斯",
        "夏绿蒂",
        "孤挺花维尔萝娜",
        "和英",
        "赛娜",
        "琵沪",
    }:
        tags.add("auto_crit")
    if name_l in ZIO_NAMES or zh_l in ZIO_NAMES:
        tags.add("zio")
    if name_l in ABYSSAL_YUFINE_NAMES or zh_l in ABYSSAL_YUFINE_NAMES:
        tags.add("abyssal_yufine")

    cr = stats.get("cr", 0.0)
    cd = stats.get("cd", 0.0)
    hp = stats.get("hp", 0.0)
    df = stats.get("def", 0.0)
    atk = stats.get("atk", 0.0)
    res = stats.get("res", 0.0)
    eff = stats.get("eff", 0.0)

    if res >= 120.0:
        tags.add("high_res")
    if eff >= 120.0:
        tags.add("high_eff")
    if (
        "auto_crit" not in tags
        and "zio" not in tags
        and cr <= 35.0
        and cd <= 170.0
        and (hp >= 16000.0 or df >= 1300.0 or res >= 100.0)
        and (atk <= 2400.0 or atk == 0.0)
    ):
        tags.add("tank_support")
    return tags


def _check_stock_reserve(
    set_name: str,
    target_stat: str,
    gem_inventory: dict[str, int] | None,
    rules: dict[str, Any] | None = None,
) -> tuple[bool, int | None, int]:
    min_res = ge.get_mod_gem_min_reserve(target_stat, rules=rules)
    if gem_inventory is None:
        return True, None, min_res
    for key in ((set_name, target_stat), f"{set_name}:{target_stat}", target_stat):
        if key in gem_inventory:
            stock = int(gem_inventory[key])
            return stock > min_res, stock, min_res
    return True, None, min_res


def parse_total_gs_delta(prop: dict[str, Any]) -> float:
    """读取或从文本描述解析变换石真实 total_gs_delta（缺省为 0.0）。"""
    for key in ("total_gs_delta", "net_total_gs_delta", "totGS", "tot_gs_delta"):
        if key in prop and prop[key] is not None and not isinstance(prop[key], bool):
            raw_v = prop[key]
            if isinstance(raw_v, (int, float)):
                return float(raw_v)
            txt_v = str(raw_v).strip()
            try:
                return float(txt_v)
            except ValueError:
                m = _TOT_GS_TEXT_RE.search(txt_v)
                if m:
                    return float(m.group(1))
    for text_key in ("note", "reason", "summary", "description", "text", "suggestion"):
        val = str(prop.get(text_key) or "").strip()
        if not val:
            continue
        m = _TOT_GS_TEXT_RE.search(val)
        if m:
            return float(m.group(1))
    return 0.0


def _protected_sources_for_roles(roles: set[str], hero_stats: dict[str, float] | None = None) -> set[str]:
    protected: set[str] = {"Speed"}
    for tag in roles:
        tl = tag.lower()
        if tl in KIT_PROTECTED_SOURCES:
            protected.update(KIT_PROTECTED_SOURCES[tl])
        if tl.startswith("er_"):
            protected.add("EffectResistancePercent")
    if hero_stats:
        if _safe_float(hero_stats.get("res"), 0.0) >= 120.0:
            protected.add("EffectResistancePercent")
        if _safe_float(hero_stats.get("eff"), 0.0) >= 120.0 and "debuff_dps" in roles:
            protected.add("EffectivenessPercent")
    return protected


def _check_mod_item_integrity(
    item: dict[str, Any],
    source_stat: str,
    target_stat: str,
) -> tuple[str, str]:
    """Check #8 装备级变换石机械完整性：源词条存在、未 modified、目标不重复主/副词条。"""
    main_type = str((item.get("main") or {}).get("type") or "")
    subs = [s for s in (item.get("substats") or ()) if isinstance(s, dict)]
    if not subs:
        return "", ""
    src_sub = next((s for s in subs if str(s.get("type") or "") == source_stat), None)
    if src_sub is None:
        src_zh = ge.STAT_ZH.get(source_stat, source_stat)
        return "MOD_SOURCE_STAT_MISSING", f"源词条 {src_zh} 不存在于该装备副词条中"
    if ge._as_bool(src_sub.get("modified", False)):
        src_zh = ge.STAT_ZH.get(source_stat, source_stat)
        return "MOD_SOURCE_ALREADY_MODIFIED", f"源词条 {src_zh} 已 modified，严禁重复盲洗"
    other_modified = next(
        (s for s in subs if str(s.get("type") or "") != source_stat and ge._as_bool(s.get("modified", False))),
        None,
    )
    if other_modified is not None:
        om_zh = ge.STAT_ZH.get(str(other_modified.get("type") or ""), str(other_modified.get("type") or ""))
        return "MOD_ITEM_ALREADY_MODIFIED_OTHER_SLOT", f"该装备已改装其他词条（{om_zh}），无法再洗当前源词条"
    other_types = {str(s.get("type") or "") for s in subs if str(s.get("type") or "") != source_stat}
    if target_stat == main_type or target_stat in other_types:
        tgt_zh = ge.STAT_ZH.get(target_stat, target_stat)
        return "MOD_TARGET_STAT_DUPLICATE", f"目标词条 {tgt_zh} 与装备主属性或已有副词条重复"
    return "", ""


def filter_mod_gem_recommendations(
    proposals: list[dict[str, Any]],
    *,
    rules: dict[str, Any] | None = None,
    gem_inventory: dict[str, int] | None = None,
    items_by_id: dict[str, dict[str, Any]] | None = None,
    hero_stats_by_name: dict[str, dict[str, float]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """按角色定位、KIT_PROTECTED_SOURCES、源/改/重复校验、零负总 GS、禁洗速与 min_reserve 过滤 Step 6 变换石建议。"""
    approved: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    rem_stock = dict(gem_inventory) if gem_inventory is not None else None

    for prop in proposals:
        rec = dict(prop)
        src = str(rec.get("source_stat") or "")
        tgt = str(rec.get("target_stat") or "")
        set_name = str(rec.get("set") or "")
        net_delta = parse_total_gs_delta(rec)
        rec["net_total_gs_delta"] = round(net_delta, 2)
        rec["total_gs_delta"] = round(net_delta, 2)
        roles = {str(r).strip().lower() for r in (rec.get("role_tags") or ()) if str(r).strip()}
        if rec.get("role"):
            for part in re.split(r"[\s,/|+]+", str(rec["role"]).strip().lower()):
                if part:
                    roles.add(part)
                    if part.startswith("er_"):
                        roles.add("high_res")

        hero_ref = _norm_token(rec.get("hero"))
        h_stats = (hero_stats_by_name or {}).get(hero_ref)
        protected_sources = _protected_sources_for_roles(roles, h_stats)

        item_obj = rec.get("item") if isinstance(rec.get("item"), dict) else None
        if item_obj is None and items_by_id is not None and rec.get("item_id"):
            item_obj = items_by_id.get(str(rec["item_id"]))

        reason_code = ""
        reason_zh = ""

        if src == "Speed" or tgt == "Speed":
            reason_code = "MOD_FORBIDDEN_SPEED"
            reason_zh = "严禁洗掉或洗入速度副词条"
        elif net_delta < 0.0:
            reason_code = "MOD_NEGATIVE_TOTAL_GS"
            reason_zh = f"净总 GS 变化 {net_delta:+.1f} < 0，违反 Step 6 零负总 GS 底线"
        elif "tank_support" in roles and tgt in _OFFENSE_MOD_TARGETS:
            reason_code = "MOD_ROLE_MISMATCH_OFFENSE_ON_SUPPORT"
            tgt_zh = ge.STAT_ZH.get(tgt, tgt)
            reason_zh = f"纯肉/奶妈/辅助定位禁止洗入输出词条（{tgt_zh}）"
        elif "high_res" in roles and src == "EffectResistancePercent":
            reason_code = "MOD_ROLE_MISMATCH_DROP_RES_ON_HIGH_RES"
            reason_zh = "高抗定位禁止洗掉效果抗性%"
        elif "high_eff" in roles and src == "EffectivenessPercent":
            reason_code = "MOD_ROLE_MISMATCH_DROP_EFF_ON_HIGH_EFF"
            reason_zh = "高命中/先手控制定位禁止洗掉效果命中%"
        elif src in protected_sources:
            reason_code = "MOD_KIT_PROTECTED_SOURCE"
            src_zh = ge.STAT_ZH.get(src, src)
            reason_zh = f"角色定位受保护词条禁止洗掉（{src_zh}）"
        elif "auto_crit" in roles and tgt == "CriticalHitChancePercent":
            reason_code = "MOD_ROLE_MISMATCH_CR_ON_AUTOCRIT"
            reason_zh = "必暴/不可暴击角色禁止洗入暴击率%"
        else:
            if item_obj is not None:
                reason_code, reason_zh = _check_mod_item_integrity(item_obj, src, tgt)
            if not reason_code:
                ok_stock, stock_val, min_res = _check_stock_reserve(set_name, tgt, rem_stock, rules=rules)
                rec["stock_before"] = stock_val
                rec["min_reserve"] = min_res
                if not ok_stock:
                    reason_code = "MOD_BELOW_MIN_RESERVE"
                    reason_zh = f"变换石库存 {stock_val} 已触及预留底线 min_reserve={min_res}，禁止消耗"

        rec["source_stat_zh"] = ge.STAT_ZH.get(src, src)
        rec["target_stat_zh"] = ge.STAT_ZH.get(tgt, tgt)
        rec["set_zh"] = ge.set_display_name(set_name, rules=rules) if set_name else ""
        rec["slot_zh"] = ge.GEAR_ZH.get(str(rec.get("gear") or ""), str(rec.get("gear") or ""))
        rec["role_tags"] = sorted(roles)
        rec.pop("item", None)

        if reason_code:
            rec["blocked"] = True
            rec["reason_code"] = reason_code
            rec["reason_zh"] = reason_zh
            blocked.append(rec)
        else:
            rec["blocked"] = False
            rec["reason_code"] = ""
            rec["reason_zh"] = ""
            if rem_stock is not None:
                for key in ((set_name, tgt), f"{set_name}:{tgt}", tgt):
                    if key in rem_stock:
                        rem_stock[key] = int(rem_stock[key]) - 1
                        break
            approved.append(rec)

    return {"approved": approved, "blocked": blocked}


def _make_finding(
    severity: str,
    code: str,
    message: str,
    *,
    hero: str = "",
    hero_zh: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "hero": hero,
        "hero_zh": hero_zh,
        "message": message,
        "details": dict(details or {}),
    }


def _collect_hero_map(data: dict[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    heroes = [h for h in (data.get("heroes") or ()) if isinstance(h, dict)] if isinstance(data, dict) else []
    by_key: dict[str, dict[str, Any]] = {}
    for h in heroes:
        hid = _norm_token(h.get("id"))
        hname = _norm_token(h.get("name"))
        if hid:
            by_key[hid] = h
        if hname and hname not in by_key:
            by_key[hname] = h
    return heroes, by_key


def _format_item_summary(it: dict[str, Any] | None, rules: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not isinstance(it, dict):
        return None
    main = it.get("main") or {}
    main_type = str(main.get("type") or "")
    main_val = _safe_float(main.get("value"), 0.0)
    main_zh = ge.STAT_ZH.get(main_type, main_type)
    main_val_str = f"{int(round(main_val))}%" if main_type.endswith("Percent") else f"{int(round(main_val))}"
    subs_out: list[str] = []
    modified = False
    for sub in it.get("substats") or ():
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type") or "")
        sv = _safe_float(sub.get("value"), 0.0)
        st_zh = ge.STAT_ZH.get(st, st)
        val_txt = f"{int(round(sv))}%" if st.endswith("Percent") else f"{int(round(sv))}"
        mod_mark = "*" if ge._as_bool(sub.get("modified", False)) else ""
        if mod_mark:
            modified = True
        subs_out.append(f"{st_zh}{val_txt}{mod_mark}")
    gs = ge.calc_gs(it, rules=rules)
    es = ge.est_ingame_es(it, rules=rules)
    lv = _safe_int(it.get("level"), 85)
    eff_lv = ge.effective_level(it)
    enh = _safe_int(it.get("enhance"), 0)
    sn = str(it.get("set") or "")
    rank = str(it.get("rank") or "")
    return {
        "id": str(it.get("id") or ""),
        "set": sn,
        "set_zh": ge.set_display_name(sn, rules=rules),
        "gear": str(it.get("gear") or ""),
        "gear_zh": ge.GEAR_ZH.get(str(it.get("gear") or ""), str(it.get("gear") or "")),
        "rank": rank,
        "rank_zh": ge.RANK_ZH.get(rank, rank),
        "level": lv,
        "effective_level": eff_lv,
        "enhance": enh,
        "main_type": main_type,
        "main_zh": f"{main_zh} {main_val_str}".strip(),
        "substats_zh": subs_out,
        "gs": gs,
        "es": es,
        "spd": int(round(ge.spd_sub(it))),
        "storage": ge.is_in_storage(it),
        "locked": ge.is_locked(it),
        "modified": modified,
    }


def _normalize_element(raw: Any) -> str:
    tok = _norm_token(raw)
    return _ELEMENT_ALIASES.get(tok, tok)


def _normalize_element_constraint(raw: Any) -> str:
    tok = _norm_token(raw)
    if not tok:
        return ""
    if tok in _ANY_CONSTRAINT_TOKENS:
        return "any"
    return _ELEMENT_ALIASES.get(tok, tok)


def _normalize_hero_class(raw: Any) -> str:
    tok = _norm_token(raw)
    if not tok:
        return ""
    if tok in _ANY_CONSTRAINT_TOKENS:
        return "any"
    return _HERO_CLASS_ALIASES.get(tok, tok)


def _normalize_zodiac(raw: Any) -> str:
    tok = _norm_token(raw)
    if not tok:
        return ""
    if tok in _ANY_CONSTRAINT_TOKENS:
        return "any"
    return _ZODIAC_ALIASES.get(tok, tok)


def _extract_herodata_profiles(herodata: Any) -> dict[str, dict[str, str]]:
    """从 Fribbels herodata 提取英雄的规范化属性/职业/星座档案（同时支持 dict 与 list 结构）。"""
    out: dict[str, dict[str, str]] = {}

    def _register(keys: Iterable[Any], meta: dict[str, Any]) -> None:
        elem = _normalize_element(meta.get("attribute") or meta.get("element") or "")
        role = _normalize_hero_class(meta.get("role") or meta.get("class") or meta.get("hero_class") or "")
        zodiac = _normalize_zodiac(meta.get("zodiac") or meta.get("constellation") or meta.get("sign") or "")
        if not (elem or role or zodiac):
            return
        prof = {"attribute": elem, "role": role, "zodiac": zodiac}
        for key in keys:
            kt = _norm_token(key)
            if kt:
                out[kt] = prof

    if isinstance(herodata, dict):
        for name, meta in herodata.items():
            if not isinstance(meta, dict):
                continue
            _register((name, meta.get("name"), meta.get("code"), meta.get("id"), meta.get("_id")), meta)
    elif isinstance(herodata, list):
        for meta in herodata:
            if not isinstance(meta, dict):
                continue
            _register((meta.get("name"), meta.get("code"), meta.get("id"), meta.get("_id")), meta)
    return out


def _extract_herodata_elements(herodata: Any) -> dict[str, str]:
    profiles = _extract_herodata_profiles(herodata)
    return {k: v["attribute"] for k, v in profiles.items() if v.get("attribute")}


def _parse_exemptions(
    exempt_heroes: Iterable[str] | dict[str, Any] | None,
    rat_map: dict[str, dict[str, Any]],
) -> tuple[set[str], dict[str, set[str]], set[str]]:
    all_heroes: set[str] = set()
    hero_slots: dict[str, set[str]] = {}
    item_ids: set[str] = set()
    if isinstance(exempt_heroes, dict):
        for k, v in exempt_heroes.items():
            hk = _norm_token(k)
            if not hk:
                continue
            if isinstance(v, (list, tuple, set)):
                hero_slots.setdefault(hk, set()).update(str(s) for s in v if str(s).strip())
            elif v is True or v == "*":
                all_heroes.add(hk)
    elif exempt_heroes is not None:
        for entry in exempt_heroes:
            txt = str(entry or "").strip()
            if not txt:
                continue
            if ":" in txt:
                h_part, s_part = txt.split(":", 1)
                hk = _norm_token(h_part)
                if hk and s_part.strip():
                    hero_slots.setdefault(hk, set()).add(s_part.strip())
            else:
                all_heroes.add(_norm_token(txt))
    for hk, meta in rat_map.items():
        if not isinstance(meta, dict):
            continue
        if meta.get("exempt_low_lv") or meta.get("exempt_lv85"):
            all_heroes.add(hk)
        if isinstance(meta.get("exempt_slots"), (list, tuple)):
            hero_slots.setdefault(hk, set()).update(str(s) for s in meta["exempt_slots"] if str(s).strip())
        if isinstance(meta.get("exempt_item_ids"), (list, tuple)):
            item_ids.update(str(i) for i in meta["exempt_item_ids"] if str(i).strip())
    return all_heroes, hero_slots, item_ids


def _is_slot_exempt(
    hero: dict[str, Any],
    hero_zh: str,
    slot: str,
    item_id: str,
    exempt_all: set[str],
    exempt_slots: dict[str, set[str]],
    exempt_item_ids: set[str],
) -> bool:
    if item_id and item_id in exempt_item_ids:
        return True
    for cand in (hero.get("id"), hero.get("name"), hero_zh):
        tok = _norm_token(cand)
        if not tok:
            continue
        if tok in exempt_all:
            return True
        if tok in exempt_slots and slot in exempt_slots[tok]:
            return True
    return False


def _hero_active_set_keys(equipment: dict[str, dict[str, Any]]) -> set[str]:
    counts: dict[str, int] = {}
    for it in equipment.values():
        sn = str(it.get("set") or "")
        if sn:
            counts[sn] = counts.get(sn, 0) + 1
    return {sn for sn, cnt in counts.items() if cnt >= _SET_PIECE_REQ.get(sn, 2)}


def analyze_equipment_sets(equipment: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """解析 6 件装备的套装激活形态（4+2 / 4+broken / 2+2+2 / 2+2+broken / 2+broken / 0-set）。"""
    counts: dict[str, int] = {}
    for it in equipment.values():
        sn = str(it.get("set") or "").strip()
        if sn:
            counts[sn] = counts.get(sn, 0) + 1
    four_piece_sets: list[str] = []
    two_piece_sets: list[str] = []
    for sn, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        req = _SET_PIECE_REQ.get(sn, 2)
        times = cnt // req
        if req == 4:
            for _ in range(times):
                four_piece_sets.append(sn)
        else:
            for _ in range(times):
                two_piece_sets.append(sn)
    four_pc_count = len(four_piece_sets)
    two_pc_count = len(two_piece_sets)
    is_4_plus_2 = four_pc_count >= 1 and two_pc_count >= 1
    is_4_only = four_pc_count >= 1 and two_pc_count == 0
    is_222 = four_pc_count == 0 and two_pc_count >= 3
    if is_4_plus_2:
        pattern = "4+2"
    elif is_4_only:
        pattern = "4+broken"
    elif is_222:
        pattern = "2+2+2"
    elif two_pc_count == 2:
        pattern = "2+2+broken"
    elif two_pc_count == 1:
        pattern = "2+broken"
    else:
        pattern = "0-set"
    return {
        "counts": counts,
        "four_piece_sets": four_piece_sets,
        "two_piece_sets": two_piece_sets,
        "four_pc_count": four_pc_count,
        "two_pc_count": two_pc_count,
        "has_any_4pc": four_pc_count >= 1,
        "is_4_plus_2": is_4_plus_2,
        "is_4_only": is_4_only,
        "is_222": is_222,
        "set_pattern": pattern,
    }


def is_valid_combat_set(
    set_info: dict[str, Any],
    *,
    require_4_plus_2: bool = False,
    allow_222: bool = False,
) -> bool:
    """判定套装形态是否为合法实战套装。"""
    if allow_222 and set_info.get("is_222"):
        return True
    if require_4_plus_2:
        return bool(set_info.get("is_4_plus_2"))
    return bool(set_info.get("has_any_4pc"))


def compute_gear_stat_totals(equipment: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """汇总装备主属性与副词条的百分比/速度总和与右三主属性，供定位自洽守卫使用。"""
    totals: dict[str, float] = {
        "atk_pct": 0.0,
        "hp_pct": 0.0,
        "def_pct": 0.0,
        "cr_pct": 0.0,
        "cd_pct": 0.0,
        "eff_pct": 0.0,
        "res_pct": 0.0,
        "spd_total": 0.0,
    }
    stat_key = {
        "AttackPercent": "atk_pct",
        "HealthPercent": "hp_pct",
        "DefensePercent": "def_pct",
        "CriticalHitChancePercent": "cr_pct",
        "CriticalHitDamagePercent": "cd_pct",
        "EffectivenessPercent": "eff_pct",
        "EffectResistancePercent": "res_pct",
        "Speed": "spd_total",
    }
    right_mains: dict[str, str] = {}
    for slot, it in equipment.items():
        if not isinstance(it, dict):
            continue
        m = it.get("main") or {}
        mt = str(m.get("type") or "")
        mv = _safe_float(m.get("value"), 0.0)
        if slot in _RIGHT_SLOTS:
            right_mains[slot] = mt
        if mt in stat_key:
            totals[stat_key[mt]] += mv
        for sub in it.get("substats") or ():
            if not isinstance(sub, dict):
                continue
            st = str(sub.get("type") or "")
            sv = _safe_float(sub.get("value"), 0.0)
            if st in stat_key:
                totals[stat_key[st]] += sv
    return {**{k: round(v, 1) for k, v in totals.items()}, "right_mains": right_mains}


def _resolve_combat_role(
    hero: dict[str, Any],
    hero_zh: str,
    rationale: dict[str, Any] | None,
    hd_profiles: dict[str, dict[str, str]],
    extra_role: str = "",
) -> str:
    """解析角色实战定位（优先显式 combat_role/role，再参考默认生命收益表与 herodata 精灵师职业）。"""
    candidates = [
        str(extra_role or "").strip(),
        str((rationale or {}).get("combat_role") or "").strip(),
        str((rationale or {}).get("role") or "").strip(),
        str(hero.get("combat_role") or "").strip(),
        str(hero.get("role") or "").strip(),
    ]
    explicit_tokens: list[str] = []
    for raw in candidates:
        if not raw:
            continue
        for part in re.split(r"[\s,/|+]+", raw.lower()):
            if part:
                explicit_tokens.append(part)
    for tok in explicit_tokens:
        if tok in _HP_BRUISER_ROLES:
            return "hp_bruiser"
        if tok in _HP_TANK_ROLES:
            return "hp_tank"
        if tok in _SOUL_WEAVER_ROLES:
            return "soul_weaver"
        if tok in _OPENER_ROLES:
            return "opener"
        if tok in _EXPLICIT_OFFENSE_ROLES:
            return tok

    for name_cand in (hero.get("name"), hero_zh):
        nt = _norm_token(name_cand)
        if nt and nt in _DEFAULT_HP_SCALING_HERO_ROLE:
            return _DEFAULT_HP_SCALING_HERO_ROLE[nt]

    if hd_profiles:
        for k in (hero.get("name"), hero.get("code"), hero.get("id")):
            kt = _norm_token(k)
            if kt and kt in hd_profiles:
                if hd_profiles[kt].get("role") == "manauser":
                    return "soul_weaver"
                break
    return explicit_tokens[0] if explicit_tokens else ""


def check_role_stat_coherence(
    equipment: dict[str, dict[str, Any]],
    combat_role: str,
    *,
    boots_exempt: bool = False,
) -> dict[str, Any]:
    """核验 6 件装与角色实战定位是否自洽，拦截 HP 坦克/斗士/精灵师高攻低血歪装或启动手非速鞋。"""
    totals = compute_gear_stat_totals(equipment)
    right_mains = totals["right_mains"]
    role_l = str(combat_role or "").strip().lower()
    offending_right_mains: list[dict[str, str]] = []
    atk_hp_inverted = False
    reasons: list[str] = []

    if role_l in _HP_SCALING_ROLES:
        forbidden = _HP_BRUISER_FORBIDDEN_RIGHT_MAINS if role_l in _HP_BRUISER_ROLES else _HP_TANK_FORBIDDEN_RIGHT_MAINS
        for slot in _RIGHT_SLOTS:
            mt = right_mains.get(slot, "")
            if mt in forbidden:
                offending_right_mains.append(
                    {
                        "slot": slot,
                        "slot_zh": ge.GEAR_ZH.get(slot, slot),
                        "main_type": mt,
                        "main_zh": ge.STAT_ZH.get(mt, mt),
                    }
                )
        if offending_right_mains:
            desc = "、".join(f"{x['slot_zh']}({x['main_zh']})" for x in offending_right_mains)
            reasons.append(f"右三误穿输出主属：{desc}")

        atk_pct = float(totals["atk_pct"])
        hp_pct = float(totals["hp_pct"])
        if (atk_pct >= HP_INVERSION_ATK_MIN and atk_pct > hp_pct + HP_INVERSION_ATK_GAP) or (
            atk_pct >= HP_INVERSION_LOW_HP_ATK_MIN
            and hp_pct < HP_INVERSION_LOW_HP_MAX
            and atk_pct > hp_pct * 1.5
        ):
            atk_hp_inverted = True
            reasons.append(f"攻击%畸高而生命%过低（+{atk_pct:.0f}% 攻 / +{hp_pct:.0f}% 血）")

    elif role_l in _OPENER_ROLES and not boots_exempt:
        boots_mt = right_mains.get("Boots", "")
        if boots_mt in _OPENER_BAD_BOOTS_MAINS:
            offending_right_mains.append(
                {
                    "slot": "Boots",
                    "slot_zh": ge.GEAR_ZH.get("Boots", "Boots"),
                    "main_type": boots_mt,
                    "main_zh": ge.STAT_ZH.get(boots_mt, boots_mt),
                }
            )
            reasons.append(f"高速启动手鞋子主属性为 {ge.STAT_ZH.get(boots_mt, boots_mt)} 而非速度")

    return {
        "ok": len(reasons) == 0,
        "combat_role": role_l,
        "atk_pct": totals["atk_pct"],
        "hp_pct": totals["hp_pct"],
        "def_pct": totals["def_pct"],
        "spd_total": totals["spd_total"],
        "offending_right_mains": offending_right_mains,
        "atk_hp_inverted": atk_hp_inverted,
        "reasons": reasons,
    }


def _extract_constellation_teams(constellations_data: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(constellations_data, dict):
        return {}
    raw_teams = constellations_data.get("teams") if isinstance(constellations_data.get("teams"), dict) else constellations_data
    teams: dict[str, list[dict[str, Any]]] = {}
    for elem_key, members in raw_teams.items():
        norm_e = _normalize_element(elem_key)
        if norm_e not in ("fire", "ice", "wind", "light", "dark") or not isinstance(members, list):
            continue
        parsed_members: list[dict[str, Any]] = []
        for entry in members:
            if isinstance(entry, str) and entry.strip():
                parsed_members.append({"hero": entry.strip(), "role": "", "min_cr": None})
            elif isinstance(entry, dict):
                hname = str(entry.get("hero") or entry.get("name") or "").strip()
                if hname:
                    parsed_members.append(
                        {
                            "hero": hname,
                            "role": str(entry.get("role") or "").strip().lower(),
                            "is_dps": bool(entry.get("is_dps", False)),
                            "min_cr": entry.get("min_cr"),
                        }
                    )
        teams[norm_e] = parsed_members
    return teams


def _parse_blessing_slot_entry(
    entry: Any,
    *,
    group_constellation: str = "",
    group_zodiac: str = "",
    group_attribute: str = "",
    group_role: str = "",
) -> dict[str, Any] | None:
    if isinstance(entry, str):
        h = entry.strip()
        if not h:
            return None
        cname = group_constellation
        zodiac_explicit = bool(group_zodiac)
        req_zodiac = _normalize_zodiac(group_zodiac) if group_zodiac else ""
        if not req_zodiac and cname:
            norm_c = _normalize_zodiac(cname)
            if norm_c in _CANONICAL_ZODIACS:
                req_zodiac = norm_c
        return {
            "constellation": cname,
            "hero": h,
            "expected_es": None,
            "multiplier": 1.0,
            "required_zodiac": req_zodiac,
            "zodiac_explicit": zodiac_explicit,
            "required_attribute": _normalize_element_constraint(group_attribute),
            "required_role": _normalize_hero_class(group_role),
        }
    if not isinstance(entry, dict):
        return None
    h = str(entry.get("hero") or entry.get("name") or "").strip()
    if not h:
        return None
    cname = str(entry.get("constellation") or group_constellation or "").strip()
    raw_zodiac = entry.get("required_zodiac")
    if raw_zodiac is None or str(raw_zodiac).strip() == "":
        raw_zodiac = entry.get("zodiac")
    if (raw_zodiac is None or str(raw_zodiac).strip() == "") and group_zodiac:
        raw_zodiac = group_zodiac
    zodiac_explicit = bool(raw_zodiac is not None and str(raw_zodiac).strip() != "")
    if zodiac_explicit:
        req_zodiac = _normalize_zodiac(raw_zodiac)
    else:
        norm_c = _normalize_zodiac(cname) if cname else ""
        req_zodiac = norm_c if norm_c in _CANONICAL_ZODIACS else ""
    raw_attr = entry.get("required_attribute")
    for k in ("attribute", "element", "required_element"):
        if raw_attr is None or str(raw_attr).strip() == "":
            raw_attr = entry.get(k)
    if (raw_attr is None or str(raw_attr).strip() == "") and group_attribute:
        raw_attr = group_attribute
    raw_role = entry.get("required_role")
    for k in ("role", "class", "required_class", "hero_class"):
        if raw_role is None or str(raw_role).strip() == "":
            raw_role = entry.get(k)
    if (raw_role is None or str(raw_role).strip() == "") and group_role:
        raw_role = group_role
    exp_es = entry.get("expected_es")
    if exp_es is None:
        exp_es = entry.get("es")
    raw_mult = entry.get("multiplier")
    if raw_mult is None:
        raw_mult = entry.get("score_multiplier")
    mult = _safe_float(raw_mult, 1.0) if raw_mult is not None else 1.0
    if mult <= 0.0:
        mult = 1.0
    return {
        "constellation": cname,
        "hero": h,
        "expected_es": _safe_float(exp_es) if exp_es is not None else None,
        "multiplier": mult,
        "required_zodiac": req_zodiac,
        "zodiac_explicit": zodiac_explicit,
        "required_attribute": _normalize_element_constraint(raw_attr),
        "required_role": _normalize_hero_class(raw_role),
        "mode": str(entry.get("mode") or "").strip().lower(),
        "allow_offset_scrap": bool(entry.get("allow_offset_scrap", False)),
        "allow_222": entry.get("allow_222"),
        "combat_role": str(entry.get("combat_role") or entry.get("build_role") or entry.get("archetype") or "").strip(),
    }


def _extract_blessing_slots(blessing_data: Any) -> tuple[list[dict[str, Any]], int, float | None]:
    if not isinstance(blessing_data, dict):
        return [], 0, None
    skip_universal = bool(blessing_data.get("skip_universal", False))
    default_slots = SKIP_UNIVERSAL_BLESSING_SLOTS if skip_universal else DEFAULT_BLESSING_SLOTS
    raw_expected = blessing_data.get("expected_slots")
    expected_slots = _safe_int(raw_expected, default_slots) if raw_expected is not None else default_slots
    expected_total_es: float | None = None
    for tk in ("expected_total_es", "total_es"):
        if blessing_data.get(tk) is not None and not isinstance(blessing_data.get(tk), bool):
            expected_total_es = _safe_float(blessing_data[tk], 0.0)
            break
    slots: list[dict[str, Any]] = []
    if isinstance(blessing_data.get("slots"), list):
        for entry in blessing_data["slots"]:
            parsed = _parse_blessing_slot_entry(entry)
            if parsed is not None:
                slots.append(parsed)
    elif isinstance(blessing_data.get("constellations"), list):
        for c_entry in blessing_data["constellations"]:
            if not isinstance(c_entry, dict):
                continue
            if c_entry.get("skip") or (skip_universal and c_entry.get("universal")):
                continue
            cname = str(c_entry.get("name") or c_entry.get("constellation") or "").strip()
            g_zodiac = str(c_entry.get("required_zodiac") or c_entry.get("zodiac") or "").strip()
            g_attr = str(
                c_entry.get("required_attribute")
                or c_entry.get("attribute")
                or c_entry.get("element")
                or c_entry.get("required_element")
                or ""
            ).strip()
            g_role = str(
                c_entry.get("required_role")
                or c_entry.get("role")
                or c_entry.get("class")
                or c_entry.get("required_class")
                or ""
            ).strip()
            group_entries = c_entry.get("slots") if isinstance(c_entry.get("slots"), list) else (c_entry.get("heroes") or ())
            for h_entry in group_entries:
                parsed = _parse_blessing_slot_entry(
                    h_entry,
                    group_constellation=cname,
                    group_zodiac=g_zodiac,
                    group_attribute=g_attr,
                    group_role=g_role,
                )
                if parsed is not None:
                    slots.append(parsed)
    elif isinstance(blessing_data.get("heroes"), list):
        for h_entry in blessing_data["heroes"]:
            parsed = _parse_blessing_slot_entry(h_entry)
            if parsed is not None:
                slots.append(parsed)
    return slots, expected_slots, expected_total_es


def audit_regear_plan(
    base_data: dict[str, Any],
    plan_data: dict[str, Any],
    *,
    raw_data: dict[str, Any] | None = None,
    rationales: dict[str, Any] | list[dict[str, Any]] | None = None,
    pve_protected: Iterable[str] | None = None,
    hero_waves: dict[str, int | str] | None = None,
    rules: dict[str, Any] | None = None,
    gem_inventory: dict[str, int] | None = None,
    fribbels_dir: str | None = None,
    protected_heroes: Iterable[str] | None = None,
    protected_item_ids: Iterable[str] | None = None,
    pure_bag_heroes: Iterable[str] | None = None,
    pure_bag_max_gs: float = DEFAULT_PURE_BAG_MAX_GS,
    constellations_data: dict[str, Any] | None = None,
    herodata: dict[str, Any] | list[dict[str, Any]] | None = None,
    blessing_data: dict[str, Any] | None = None,
    exempt_heroes: Iterable[str] | dict[str, Any] | None = None,
    mechanic_rules: dict[str, Any] | None = None,
    pure_mule_heroes: Iterable[str] | None = None,
    allow_222: bool = False,
    allow_222_heroes: Iterable[str] | None = None,
    require_4_plus_2: bool = False,
) -> dict[str, Any]:
    """执行配装方案 15 项确定性机械硬门禁预审，返回 {ok, verdict, p0_count, p1_count, p2_count, p0, p1, p2, stats}。"""
    p0: list[dict[str, Any]] = []
    p1: list[dict[str, Any]] = []
    p2: list[dict[str, Any]] = []

    meta_hd, zh_map = ge.load_fribbels_meta(fribbels_dir)
    effective_herodata = herodata if herodata is not None else (meta_hd if meta_hd else None)
    rat_map, rat_waves, explicit_mods, extra_pve = _normalize_rationales(rationales)
    protected_tokens = _build_protected_tokens(pve_protected, extra_pve, zh_map=zh_map)
    extra_prot_hero_tokens = _build_protected_tokens(protected_heroes or (), [], zh_map=zh_map)
    prot_item_id_set = {str(i).strip() for i in (protected_item_ids or ()) if str(i).strip()}
    pure_bag_tokens = _build_protected_tokens(pure_bag_heroes or (), [], zh_map=zh_map)
    exempt_all, exempt_slots, exempt_item_ids = _parse_exemptions(exempt_heroes, rat_map)

    mech_cfg = dict(mechanic_rules or {})
    if isinstance(rationales, dict) and isinstance(rationales.get("mechanic_rules"), dict):
        mech_cfg = {**rationales["mechanic_rules"], **mech_cfg}
    aoe_no_pen_tokens = {
        _norm_token(x)
        for x in (mech_cfg.get("aoe_no_penetration") or DEFAULT_AOE_NO_PENETRATION_HEROES)
        if str(x).strip()
    }
    zero_crit_tokens = {
        _norm_token(x)
        for x in (mech_cfg.get("zero_crit_heroes") or DEFAULT_ZERO_CRIT_HEROES)
        if str(x).strip()
    }
    zero_crit_max_cr = _safe_float(mech_cfg.get("zero_crit_max_cr"), DEFAULT_ZERO_CRIT_MAX_CR)
    auto_crit_max_cr = _safe_float(mech_cfg.get("auto_crit_max_cr"), DEFAULT_AUTO_CRIT_MAX_CR)

    merged_waves: dict[str, Any] = {_norm_token(k): v for k, v in rat_waves.items()}
    if hero_waves:
        for k, v in hero_waves.items():
            merged_waves[_norm_token(k)] = v

    base_items_idx = _index_items(base_data)
    plan_items_idx = _index_items(plan_data)
    base_heroes, base_hero_by_key = _collect_hero_map(base_data)
    plan_heroes, plan_hero_by_key = _collect_hero_map(plan_data)

    # 1. 建立 base 与 plan 的装备归属映射
    base_owner_by_item: dict[str, dict[str, Any]] = {}
    base_eq_by_hero: dict[str, dict[str, dict[str, Any]]] = {}
    for bh in base_heroes:
        bkey = _norm_token(bh.get("id") or bh.get("name"))
        beq = _extract_hero_equipment(bh, base_items_idx)
        base_eq_by_hero[bkey] = beq
        brat = _lookup_hero_entry(bh, rat_map)
        bzh = _resolve_hero_zh(bh, brat, zh_map)
        for slot, it in beq.items():
            iid = str(it.get("id") or "")
            if iid:
                base_owner_by_item[iid] = {
                    "hero_key": bkey,
                    "hero_id": str(bh.get("id") or ""),
                    "hero_name": str(bh.get("name") or ""),
                    "hero_zh": bzh,
                    "slot": slot,
                    "hero_obj": bh,
                }

    plan_owners_by_item: dict[str, list[dict[str, Any]]] = {}
    plan_eq_by_hero: dict[str, dict[str, dict[str, Any]]] = {}
    plan_stats_by_hero: dict[str, dict[str, float]] = {}
    for ph in plan_heroes:
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        peq = _extract_hero_equipment(ph, plan_items_idx)
        plan_eq_by_hero[pkey] = peq
        plan_stats_by_hero[pkey] = _extract_hero_stats(ph, peq, rules=rules)
        prat = _lookup_hero_entry(ph, rat_map)
        pzh = _resolve_hero_zh(ph, prat, zh_map)
        for slot, it in peq.items():
            iid = str(it.get("id") or "")
            if iid:
                plan_owners_by_item.setdefault(iid, []).append(
                    {
                        "hero_key": pkey,
                        "hero_id": str(ph.get("id") or ""),
                        "hero_name": str(ph.get("name") or ""),
                        "hero_zh": pzh,
                        "slot": slot,
                    }
                )

    # Check 1: 全局 0 装备冲突
    conflict_count = 0
    for iid, owners in plan_owners_by_item.items():
        if len(owners) > 1:
            conflict_count += 1
            owner_desc = "、".join(f"{o['hero_zh']}({o['slot']})" for o in owners)
            p0.append(
                _make_finding(
                    "P0",
                    "GLOBAL_ITEM_CONFLICT",
                    f"装备 {iid} 同时被 {len(owners)} 名角色穿戴：{owner_desc}",
                    hero=owners[0]["hero_name"],
                    hero_zh=owners[0]["hero_zh"],
                    details={"item_id": iid, "owners": owners},
                )
            )

    for it in plan_data.get("items") or ():
        if not isinstance(it, dict) or it.get("id") is None:
            continue
        iid = str(it["id"])
        eq_by_id = str(it.get("equippedById") or "")
        if not eq_by_id:
            continue
        owners = plan_owners_by_item.get(iid, [])
        if owners and not any(o["hero_id"] == eq_by_id for o in owners):
            conflict_count += 1
            p0.append(
                _make_finding(
                    "P0",
                    "ITEM_OWNER_MISMATCH",
                    f"装备 {iid} 的 equippedById={eq_by_id} 与角色槽位归属不一致",
                    hero=owners[0]["hero_name"],
                    hero_zh=owners[0]["hero_zh"],
                    details={"item_id": iid, "equippedById": eq_by_id, "owners": owners},
                )
            )
        elif not owners and _norm_token(eq_by_id) in plan_hero_by_key:
            conflict_count += 1
            p0.append(
                _make_finding(
                    "P0",
                    "ITEM_OWNER_MISMATCH",
                    f"装备 {iid} 标记 equippedById={eq_by_id}，但目标角色槽位未穿戴该件装备",
                    details={"item_id": iid, "equippedById": eq_by_id},
                )
            )

    # Check 2: PvE 保护 0 改动 + raw_data 3★/4★ 已穿戴装防误抢
    pve_protected_found = 0
    checked_pve_keys: set[str] = set()
    for bh in base_heroes:
        brat = _lookup_hero_entry(bh, rat_map)
        bzh = _resolve_hero_zh(bh, brat, zh_map)
        if not _is_hero_in_tokens(bh, bzh, protected_tokens):
            continue
        pve_protected_found += 1
        bkey = _norm_token(bh.get("id") or bh.get("name"))
        checked_pve_keys.add(bkey)
        beq = base_eq_by_hero.get(bkey, {})
        ph = plan_hero_by_key.get(_norm_token(bh.get("id"))) or plan_hero_by_key.get(_norm_token(bh.get("name")))
        if ph is None:
            if beq:
                p0.append(
                    _make_finding(
                        "P0",
                        "PVE_PROTECTED_MODIFIED",
                        f"PvE 保护角色 {bzh} 在方案中缺失（原穿戴 {len(beq)} 件装备）",
                        hero=str(bh.get("name") or ""),
                        hero_zh=bzh,
                        details={"changed_slots": sorted(beq.keys())},
                    )
                )
            continue
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        peq = plan_eq_by_hero.get(pkey, {})
        diff_slots: list[dict[str, Any]] = []
        for slot in ge.ALL_SLOTS:
            bid = str((beq.get(slot) or {}).get("id") or "")
            pid = str((peq.get(slot) or {}).get("id") or "")
            if bid != pid:
                diff_slots.append({"slot": slot, "before_id": bid, "after_id": pid})
        if diff_slots:
            slot_names = "、".join(ge.GEAR_ZH.get(d["slot"], d["slot"]) for d in diff_slots)
            p0.append(
                _make_finding(
                    "P0",
                    "PVE_PROTECTED_MODIFIED",
                    f"PvE 保护角色 {bzh} 发生拆改（涉及部位：{slot_names}），违反 PvE 0 改动铁律",
                    hero=str(bh.get("name") or ""),
                    hero_zh=bzh,
                    details={"changed_slots": diff_slots},
                )
            )

    if isinstance(raw_data, dict):
        raw_items_idx = _index_items(raw_data)
        raw_heroes, _ = _collect_hero_map(raw_data)
        raw_owner_by_item: dict[str, dict[str, Any]] = {}
        for rh in raw_heroes:
            rrat = _lookup_hero_entry(rh, rat_map)
            rzh = _resolve_hero_zh(rh, rrat, zh_map)
            req = _extract_hero_equipment(rh, raw_items_idx)
            r_stars = _safe_int(rh.get("stars") or rh.get("rarity") or rh.get("grade"), 0)
            in_plan = bool(
                plan_hero_by_key.get(_norm_token(rh.get("id")))
                or plan_hero_by_key.get(_norm_token(rh.get("name")))
            )
            for slot, it in req.items():
                iid = str(it.get("id") or "")
                if iid:
                    raw_owner_by_item[iid] = {
                        "hero_id": str(rh.get("id") or ""),
                        "hero_name": str(rh.get("name") or ""),
                        "hero_zh": rzh,
                        "stars": r_stars,
                        "in_plan": in_plan,
                        "protected": _is_hero_in_tokens(rh, rzh, protected_tokens),
                        "slot": slot,
                    }
        for iid, owners in plan_owners_by_item.items():
            raw_own = raw_owner_by_item.get(iid)
            if not raw_own:
                continue
            for new_own in owners:
                same_hero = (
                    (raw_own["hero_id"] and raw_own["hero_id"] == new_own["hero_id"])
                    or (_norm_token(raw_own["hero_name"]) == _norm_token(new_own["hero_name"]))
                )
                if same_hero:
                    continue
                if raw_own["protected"]:
                    p0.append(
                        _make_finding(
                            "P0",
                            "PVE_PROTECTED_MODIFIED",
                            f"{new_own['hero_zh']} 误抢原始导出中 PvE 保护角色 {raw_own['hero_zh']} 的装备 {iid}",
                            hero=new_own["hero_name"],
                            hero_zh=new_own["hero_zh"],
                            details={"item_id": iid, "raw_owner": raw_own},
                        )
                    )
                elif not raw_own["in_plan"] or (0 < raw_own["stars"] <= 4):
                    star_tag = f"{raw_own['stars']}★ " if raw_own["stars"] > 0 else "未导入 "
                    p1.append(
                        _make_finding(
                            "P1",
                            "UNIMPORTED_HERO_GEAR_STOLEN",
                            f"{new_own['hero_zh']} 疑似误抢 {star_tag}角色 {raw_own['hero_zh']} 已穿戴装备 {iid}",
                            hero=new_own["hero_name"],
                            hero_zh=new_own["hero_zh"],
                            details={"item_id": iid, "raw_owner": raw_own},
                        )
                    )

    # 预判是否有显式 tier / wave 配置
    any_explicit_tier = any(
        bool(str(v.get("tier") or "").strip()) for v in rat_map.values() if isinstance(v, dict)
    )

    def _hero_wave_num(hero_obj: dict[str, Any]) -> tuple[int | None, str]:
        w_val = _lookup_hero_entry(hero_obj, merged_waves)
        if w_val is None:
            entry = _lookup_hero_entry(hero_obj, rat_map)
            if isinstance(entry, dict):
                w_val = entry.get("wave")
        if w_val is None:
            w_val = hero_obj.get("wave")
        return _parse_wave(w_val)

    changed_hero_count = 0
    total_slot_changes = 0
    mod_proposals: list[dict[str, Any]] = []
    hero_roles_by_key: dict[str, set[str]] = {}
    hero_zh_by_key: dict[str, str] = {}

    # Checks 3, 4, 5, 6(ROI) 遍历方案角色
    for ph in plan_heroes:
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        prat = _lookup_hero_entry(ph, rat_map)
        pzh = _resolve_hero_zh(ph, prat, zh_map)
        hero_zh_by_key[pkey] = pzh
        hname = str(ph.get("name") or "")
        peq = plan_eq_by_hero.get(pkey, {})
        pstats = plan_stats_by_hero.get(pkey, {})
        roles = _infer_hero_roles(ph, pzh, pstats, prat)
        hero_roles_by_key[pkey] = roles

        bh = base_hero_by_key.get(_norm_token(ph.get("id"))) or base_hero_by_key.get(_norm_token(ph.get("name")))
        beq = base_eq_by_hero.get(_norm_token(bh.get("id") or bh.get("name")), {}) if bh else {}
        bstats = _extract_hero_stats(bh, beq, rules=rules) if bh else {k: 0.0 for k in (*CORE_STAT_KEYS, "ehp", "cp", "gs")}

        slot_changes = 0
        for slot in ge.ALL_SLOTS:
            bid = str((beq.get(slot) or {}).get("id") or "")
            pid = str((peq.get(slot) or {}).get("id") or "")
            if bid != pid:
                slot_changes += 1
        if slot_changes > 0:
            changed_hero_count += 1
            total_slot_changes += slot_changes

        w_num, w_label = _hero_wave_num(ph)

        # Check 3: 跨波次借装隔离
        if w_num is not None:
            for slot, it in peq.items():
                iid = str(it.get("id") or "")
                if not iid:
                    continue
                b_own = base_owner_by_item.get(iid)
                if not b_own:
                    continue
                same_owner = (
                    (b_own["hero_id"] and b_own["hero_id"] == str(ph.get("id") or ""))
                    or (_norm_token(b_own["hero_name"]) == _norm_token(hname))
                )
                if same_owner:
                    continue
                src_w_num, src_w_label = _hero_wave_num(b_own["hero_obj"])
                if src_w_num is not None and src_w_num != w_num:
                    slot_zh = ge.GEAR_ZH.get(slot, slot)
                    direction = (
                        f"{w_label} 提前借用 {src_w_label} 尚未换装角色"
                        if w_num < src_w_num
                        else f"{w_label} 跨波次借用 {src_w_label} 尚未退役角色"
                    )
                    p1.append(
                        _make_finding(
                            "P1",
                            "CROSS_WAVE_BORROW",
                            f"{pzh}（{slot_zh}）{direction} {b_own['hero_zh']} 的原装 {iid}，破坏波次独立性",
                            hero=hname,
                            hero_zh=pzh,
                            details={
                                "item_id": iid,
                                "slot": slot,
                                "target_wave": w_num,
                                "source_wave": src_w_num,
                                "source_hero": b_own["hero_name"],
                                "source_hero_zh": b_own["hero_zh"],
                            },
                        )
                    )

        # Check 4: 英雄技能机制阈值、暴击过溢 (>=112%) 与非必暴断暴 (85<=CR<99)
        if peq:
            cr = pstats.get("cr", 0.0)
            cd = pstats.get("cd", 0.0)
            df = pstats.get("def", 0.0)
            crit_exempt = bool((prat or {}).get("crit_exempt") or (prat or {}).get("ignore_crit_rule"))

            if "zio" in roles:
                eff_cr = cr + ZIO_BONUS_CRIT if cr > 0 else 0.0
                if eff_cr >= CRIT_OVERFLOW_THRESHOLD:
                    p1.append(
                        _make_finding(
                            "P1",
                            "CRIT_OVERFLOW",
                            f"{pzh} 面板暴击 {cr:.0f}% 叠加 S2 +50% 后达 {eff_cr:.0f}%（>={CRIT_OVERFLOW_THRESHOLD:.0f}%），严重溢出",
                            hero=hname,
                            hero_zh=pzh,
                            details={"cr": cr, "effective_cr": eff_cr},
                        )
                    )
                elif cd >= 200.0 and 0.0 < cr < 50.0 and not crit_exempt:
                    p1.append(
                        _make_finding(
                            "P1",
                            "CRIT_SHORTFALL",
                            f"{pzh} 走暴伤输出路线但面板暴击仅 {cr:.0f}%（<50% 满暴线）",
                            hero=hname,
                            hero_zh=pzh,
                            details={"cr": cr, "required_min_cr": 50.0},
                        )
                    )
            elif "auto_crit" in roles or crit_exempt:
                if cr >= CRIT_OVERFLOW_THRESHOLD:
                    p1.append(
                        _make_finding(
                            "P1",
                            "CRIT_OVERFLOW",
                            f"{pzh} 暴击率 {cr:.0f}% >= {CRIT_OVERFLOW_THRESHOLD:.0f}% 严重溢出",
                            hero=hname,
                            hero_zh=pzh,
                            details={"cr": cr},
                        )
                    )
            else:
                if cr >= CRIT_OVERFLOW_THRESHOLD:
                    p1.append(
                        _make_finding(
                            "P1",
                            "CRIT_OVERFLOW",
                            f"{pzh} 暴击率 {cr:.0f}% >= {CRIT_OVERFLOW_THRESHOLD:.0f}% 严重溢出，建议释放词条",
                            hero=hname,
                            hero_zh=pzh,
                            details={"cr": cr},
                        )
                    )
                elif CRIT_SHORTFALL_MIN <= cr < CRIT_SHORTFALL_MAX:
                    p1.append(
                        _make_finding(
                            "P1",
                            "CRIT_SHORTFALL",
                            f"{pzh} 为非必暴角色但暴击率仅 {cr:.0f}%（85–98% 断暴隐患区）",
                            hero=hname,
                            hero_zh=pzh,
                            details={"cr": cr},
                        )
                    )

            req_def = _safe_float((prat or {}).get("required_min_def"), 0.0)
            if req_def <= 0.0 and "abyssal_yufine" in roles:
                req_def = ABYSSAL_YUFINE_MIN_DEF
            if req_def > 0.0 and 0.0 < df < req_def:
                p1.append(
                    _make_finding(
                        "P1",
                        "HERO_MECHANIC_THRESHOLD",
                        f"{pzh} 防御 {df:.0f} 低于机制红线 {req_def:.0f}",
                        hero=hname,
                        hero_zh=pzh,
                        details={"def": df, "required_min_def": req_def},
                    )
                )

            if "tank_support" in roles:
                for slot in ("Necklace", "Ring"):
                    it = peq.get(slot)
                    if not it:
                        continue
                    mt = str((it.get("main") or {}).get("type") or "")
                    if mt in _OFFENSE_RIGHT_MAINS:
                        p2.append(
                            _make_finding(
                                "P2",
                                "ROLE_MAIN_STAT_MISMATCH",
                                f"纯肉/辅助角色 {pzh} 的{ge.GEAR_ZH.get(slot, slot)}主属性为 {ge.STAT_ZH.get(mt, mt)}，建议核对定位",
                                hero=hname,
                                hero_zh=pzh,
                                details={"slot": slot, "main_type": mt, "item_id": str(it.get("id") or "")},
                            )
                        )

        # Check 5: T0/T1 穿戴 Lv<78 低级装备告警
        tier_raw = str((prat or {}).get("tier") or ph.get("tier") or "").strip().upper()
        is_pve = _is_hero_in_tokens(ph, pzh, protected_tokens)
        if tier_raw in _CORE_TIERS:
            is_core = True
        elif tier_raw in _NON_CORE_TIERS:
            is_core = False
        elif w_num in (1, 2):
            is_core = not is_pve
        elif not any_explicit_tier and not merged_waves:
            is_core = not is_pve
        else:
            is_core = False

        if is_core:
            for slot, it in peq.items():
                iid = str(it.get("id") or "")
                if _is_slot_exempt(ph, pzh, slot, iid, exempt_all, exempt_slots, exempt_item_ids):
                    continue
                eff_lv = ge.effective_level(it)
                if eff_lv < CORE_MIN_EFFECTIVE_LEVEL:
                    p1.append(
                        _make_finding(
                            "P1",
                            "LOW_LEVEL_GEAR_ON_CORE",
                            f"主力角色 {pzh} 的{ge.GEAR_ZH.get(slot, slot)}有效等级仅 Lv{eff_lv}（<Lv{CORE_MIN_EFFECTIVE_LEVEL}）",
                            hero=hname,
                            hero_zh=pzh,
                            details={
                                "slot": slot,
                                "item_id": iid,
                                "level": _safe_int(it.get("level"), 0),
                                "effective_level": eff_lv,
                            },
                        )
                    )

        # Check 6-ROI: 换 5–6 件低性价比伪升级提示 (P2)
        if bh and slot_changes >= 5 and beq:
            gs_delta = pstats.get("gs", 0.0) - bstats.get("gs", 0.0)
            spd_delta = pstats.get("spd", 0.0) - bstats.get("spd", 0.0)
            ehp_delta = pstats.get("ehp", 0.0) - bstats.get("ehp", 0.0)
            atk_delta = pstats.get("atk", 0.0) - bstats.get("atk", 0.0)
            if gs_delta <= 1.5 and spd_delta <= 0 and ehp_delta <= 0 and atk_delta <= 0:
                p2.append(
                    _make_finding(
                        "P2",
                        "LOW_ROI_REGEAR",
                        f"{pzh} 更换 {slot_changes} 件装备但装分差 {gs_delta:+.1f}、关键面板无正向提升，建议锁定原装省金币",
                        hero=hname,
                        hero_zh=pzh,
                        details={"changed_slots": slot_changes, "gs_delta": round(gs_delta, 1)},
                    )
                )

        # 收集自动生成的 Step 6 变换石候选
        for slot, it in peq.items():
            if ge.effective_level(it) < 85 or _safe_int(it.get("enhance"), 0) < 15:
                continue
            mp = ge.recommend_mod_gem(it, rules=rules)
            if mp.get("recommended"):
                mod_proposals.append(
                    {
                        "origin": "auto",
                        "hero": hname,
                        "hero_zh": pzh,
                        "role_tags": sorted(roles),
                        "item_id": str(it.get("id") or ""),
                        "gear": slot,
                        "set": str(it.get("set") or ""),
                        "level": ge.effective_level(it),
                        "source_stat": str(mp.get("source_stat") or ""),
                        "source_value": _safe_float(mp.get("source_value"), 0.0),
                        "source_rolls": _safe_int(mp.get("source_rolls"), 1),
                        "target_stat": str(mp.get("target_stat") or ""),
                        "expected_value": _safe_float(mp.get("expected_value"), 0.0),
                        "expected_range": mp.get("expected_range"),
                        "effective_gs_gain": _safe_float(mp.get("effective_gs_gain"), 0.0),
                        "net_total_gs_delta": _safe_float(mp.get("net_total_gs_delta"), 0.0),
                    }
                )

    # Check 6: 高分闲置极品 (GS >= 74) 未使用清单
    all_plan_items = list(plan_data.get("items") or ())
    if not all_plan_items and isinstance(base_data, dict):
        all_plan_items = list(base_data.get("items") or ())
    unused_godrolls: list[dict[str, Any]] = []
    seen_unused_ids: set[str] = set()
    for it in all_plan_items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "")
        if not iid or iid in seen_unused_ids or iid in plan_owners_by_item:
            continue
        gs = ge.calc_gs(it, rules=rules)
        if gs >= UNUSED_GODROLL_MIN_GS:
            seen_unused_ids.add(iid)
            summary = _format_item_summary(it, rules=rules)
            if summary:
                unused_godrolls.append(summary)
    unused_godrolls.sort(key=lambda x: (x["gs"], x["es"], x["spd"]), reverse=True)
    if unused_godrolls:
        top_desc = "；".join(
            f"{g['set_zh']}{g['gear_zh']}(Lv{g['effective_level']} GS {g['gs']}/ES {g['es']})"
            for g in unused_godrolls[:3]
        )
        p2.append(
            _make_finding(
                "P2",
                "UNUSED_HIGH_GS_GEAR",
                f"检测到 {len(unused_godrolls)} 件 GS>={UNUSED_GODROLL_MIN_GS:.0f} 高分极品闲置未穿戴：{top_desc}",
                details={"count": len(unused_godrolls), "top_items": unused_godrolls[:5]},
            )
        )

    # Check 7: Step 6 变换石定位契合过滤（合并显式方案建议与自动建议）
    plan_explicit_mods = [
        m for m in (plan_data.get("mod_recommendations") or ()) if isinstance(m, dict)
    ]
    combined_explicit = [*explicit_mods, *plan_explicit_mods]
    normalized_explicit: list[dict[str, Any]] = []
    for raw_m in combined_explicit:
        h_ref = str(raw_m.get("hero") or raw_m.get("hero_name") or raw_m.get("hero_id") or "")
        h_tok = _norm_token(h_ref)
        h_obj = plan_hero_by_key.get(h_tok)
        h_key = _norm_token(h_obj.get("id") or h_obj.get("name")) if h_obj else h_tok
        roles = set(hero_roles_by_key.get(h_key, set()))
        if raw_m.get("role_tags"):
            roles.update(str(t) for t in raw_m["role_tags"])
        if raw_m.get("role"):
            extra_roles = _infer_hero_roles(
                h_obj or {"name": h_ref},
                hero_zh_by_key.get(h_key, h_ref),
                plan_stats_by_hero.get(h_key, {}),
                {"role": raw_m["role"]},
            )
            roles.update(extra_roles)
        it_obj = plan_items_idx.get(str(raw_m.get("item_id") or ""))
        normalized_explicit.append(
            {
                "origin": "explicit",
                "hero": str((h_obj or {}).get("name") or h_ref),
                "hero_zh": hero_zh_by_key.get(h_key) or str(raw_m.get("hero_zh") or h_ref),
                "role_tags": sorted(roles),
                "item_id": str(raw_m.get("item_id") or ""),
                "gear": str(raw_m.get("gear") or raw_m.get("slot") or (it_obj or {}).get("gear") or ""),
                "set": str(raw_m.get("set") or (it_obj or {}).get("set") or ""),
                "level": _safe_int(raw_m.get("level") or (it_obj or {}).get("level"), 90),
                "source_stat": str(raw_m.get("source_stat") or ""),
                "source_value": _safe_float(raw_m.get("source_value"), 0.0),
                "source_rolls": _safe_int(raw_m.get("source_rolls"), 1),
                "target_stat": str(raw_m.get("target_stat") or ""),
                "expected_value": _safe_float(raw_m.get("expected_value"), 0.0),
                "expected_range": raw_m.get("expected_range"),
                "effective_gs_gain": _safe_float(raw_m.get("effective_gs_gain"), 0.0),
                "net_total_gs_delta": parse_total_gs_delta(raw_m),
                "total_gs_delta": parse_total_gs_delta(raw_m),
                "note": str(raw_m.get("note") or raw_m.get("reason") or ""),
            }
        )

    all_mod_proposals = [*normalized_explicit, *mod_proposals]
    plan_stats_by_name = {
        _norm_token(ph.get("name")): plan_stats_by_hero.get(_norm_token(ph.get("id") or ph.get("name")), {})
        for ph in plan_heroes
    }
    mod_filtered = filter_mod_gem_recommendations(
        all_mod_proposals,
        rules=rules,
        gem_inventory=gem_inventory,
        items_by_id=plan_items_idx,
        hero_stats_by_name=plan_stats_by_name,
    )
    for blk in mod_filtered["blocked"]:
        sev = "P1" if blk.get("origin") == "explicit" else "P2"
        code = "MOD_GEM_POLICY_VIOLATION" if sev == "P1" else "MOD_GEM_AUTO_FILTERED"
        msg = (
            f"Step 6 变换石拦截：{blk['hero_zh']} {blk['set_zh']}{blk['slot_zh']} "
            f"({blk['source_stat_zh']}→{blk['target_stat_zh']}) — {blk['reason_zh']}"
        )
        finding = _make_finding(
            sev,
            code,
            msg,
            hero=str(blk.get("hero") or ""),
            hero_zh=str(blk.get("hero_zh") or ""),
            details={
                "item_id": blk.get("item_id"),
                "reason_code": blk.get("reason_code"),
                "source_stat": blk.get("source_stat"),
                "target_stat": blk.get("target_stat"),
                "net_total_gs_delta": blk.get("net_total_gs_delta"),
            },
        )
        if sev == "P1":
            p1.append(finding)
        else:
            p2.append(finding)

    # Check 9: 保管箱 0 取出 / 护盾角色与受保护装备 0 借用 / 纯背包隔离校验
    raw_items_all = _index_items(raw_data) if isinstance(raw_data, dict) else {}
    raw_storage_ids = {
        iid for iid, it in raw_items_all.items() if ge.is_in_storage(it)
    }
    raw_equipped_ids: set[str] = set()
    if isinstance(raw_data, dict):
        for rh in raw_data.get("heroes") or ():
            if isinstance(rh, dict):
                for it in _extract_hero_equipment(rh, raw_items_all).values():
                    if it.get("id"):
                        raw_equipped_ids.add(str(it["id"]))
        for iid, it in raw_items_all.items():
            if it.get("equippedById") or it.get("ingameEquippedId"):
                raw_equipped_ids.add(iid)

    storage_violation_count = 0
    for iid, owners in plan_owners_by_item.items():
        plan_it = plan_items_idx.get(iid)
        in_storage = iid in raw_storage_ids or (plan_it is not None and ge.is_in_storage(plan_it))
        if in_storage:
            storage_violation_count += 1
            for ow in owners:
                p0.append(
                    _make_finding(
                        "P0",
                        "STORAGE_ITEM_EQUIPPED",
                        f"{ow['hero_zh']}({ge.GEAR_ZH.get(ow['slot'], ow['slot'])}) 穿戴了保管箱内装备 {iid}（storage=True），违反 0 保管箱取出红线",
                        hero=ow["hero_name"],
                        hero_zh=ow["hero_zh"],
                        details={"item_id": iid, "slot": ow["slot"]},
                    )
                )

    if extra_prot_hero_tokens:
        for bh in base_heroes:
            brat = _lookup_hero_entry(bh, rat_map)
            bzh = _resolve_hero_zh(bh, brat, zh_map)
            if not _is_hero_in_tokens(bh, bzh, extra_prot_hero_tokens):
                continue
            bkey = _norm_token(bh.get("id") or bh.get("name"))
            beq = base_eq_by_hero.get(bkey, {})
            for slot, it in beq.items():
                iid = str(it.get("id") or "")
                if not iid:
                    continue
                for ow in plan_owners_by_item.get(iid, []):
                    same_h = (
                        (str(bh.get("id") or "") and str(bh.get("id")) == ow["hero_id"])
                        or (_norm_token(bh.get("name")) == _norm_token(ow["hero_name"]))
                    )
                    if not same_h:
                        p0.append(
                            _make_finding(
                                "P0",
                                "PROTECTED_HERO_ITEM_BORROWED",
                                f"{ow['hero_zh']} 违规借用了受保护护盾角色 {bzh} 的装备 {iid}",
                                hero=ow["hero_name"],
                                hero_zh=ow["hero_zh"],
                                details={"item_id": iid, "protected_hero": str(bh.get("name") or "")},
                            )
                        )

    if prot_item_id_set:
        for iid in sorted(prot_item_id_set):
            b_own = base_owner_by_item.get(iid)
            for ow in plan_owners_by_item.get(iid, []):
                same_as_base = bool(
                    b_own
                    and (
                        (b_own["hero_id"] and b_own["hero_id"] == ow["hero_id"])
                        or (_norm_token(b_own["hero_name"]) == _norm_token(ow["hero_name"]))
                    )
                )
                if not same_as_base:
                    p0.append(
                        _make_finding(
                            "P0",
                            "PROTECTED_ITEM_BORROWED",
                            f"{ow['hero_zh']} 违规借用了受保护装备 ID {iid}",
                            hero=ow["hero_name"],
                            hero_zh=ow["hero_zh"],
                            details={"item_id": iid},
                        )
                    )

    if pure_bag_tokens:
        for ph in plan_heroes:
            pkey = _norm_token(ph.get("id") or ph.get("name"))
            pzh = hero_zh_by_key.get(pkey, str(ph.get("name") or ""))
            hname = str(ph.get("name") or "")
            if not _is_hero_in_tokens(ph, pzh, pure_bag_tokens):
                continue
            peq = plan_eq_by_hero.get(pkey, {})
            for slot, it in peq.items():
                iid = str(it.get("id") or "")
                b_own = base_owner_by_item.get(iid)
                was_equipped_elsewhere = bool(
                    b_own
                    and _norm_token(b_own["hero_name"]) != _norm_token(hname)
                ) or (iid in raw_equipped_ids and (not b_own or _norm_token(b_own["hero_name"]) != _norm_token(hname)))
                if was_equipped_elsewhere:
                    p1.append(
                        _make_finding(
                            "P1",
                            "PURE_BAG_BORROWED_EQUIPPED",
                            f"纯背包角色 {pzh}({ge.GEAR_ZH.get(slot, slot)}) 违规穿戴了原已穿戴装备 {iid}",
                            hero=hname,
                            hero_zh=pzh,
                            details={"item_id": iid, "slot": slot},
                        )
                    )
                gs_val = ge.calc_gs(it, rules=rules)
                if gs_val > float(pure_bag_max_gs):
                    p1.append(
                        _make_finding(
                            "P1",
                            "PURE_BAG_GS_EXCEEDED",
                            f"纯背包角色 {pzh}({ge.GEAR_ZH.get(slot, slot)}) 穿戴 GS={gs_val} 超过上限 {pure_bag_max_gs:.1f}",
                            hero=hname,
                            hero_zh=pzh,
                            details={"item_id": iid, "slot": slot, "gs": gs_val, "max_gs": pure_bag_max_gs},
                        )
                    )

    # Check 10: 机制套装硬冲突（AoE 禁穿透 / 零暴禁暴击套与 CR 上限 / 必暴与半暴废暴红线）
    for ph in plan_heroes:
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        pzh = hero_zh_by_key.get(pkey, str(ph.get("name") or ""))
        hname = str(ph.get("name") or "")
        peq = plan_eq_by_hero.get(pkey, {})
        if not peq:
            continue
        pstats = plan_stats_by_hero.get(pkey, {})
        roles = hero_roles_by_key.get(pkey, set())
        active_sets = _hero_active_set_keys(peq)
        prat = _lookup_hero_entry(ph, rat_map) or {}
        cr = pstats.get("cr", 0.0)

        if (_norm_token(hname) in aoe_no_pen_tokens or bool(prat.get("aoe_no_penetration"))) and "PenetrationSet" in active_sets:
            p1.append(
                _make_finding(
                    "P1",
                    "AOE_PENETRATION_CONFLICT",
                    f"AoE 主技英雄 {pzh} 违规触发穿透套（PenetrationSet 对群体技无效）",
                    hero=hname,
                    hero_zh=pzh,
                    details={"active_sets": sorted(active_sets)},
                )
            )

        is_zero_crit = (
            _norm_token(hname) in zero_crit_tokens
            or bool(prat.get("zero_crit"))
            or "zero_crit" in roles
        )
        if is_zero_crit:
            hero_max_cr = _safe_float(prat.get("max_cr"), zero_crit_max_cr)
            if "CriticalSet" in active_sets:
                p1.append(
                    _make_finding(
                        "P1",
                        "ZERO_CRIT_SET_CONFLICT",
                        f"零暴英雄 {pzh} 违规触发暴击套（CriticalSet）",
                        hero=hname,
                        hero_zh=pzh,
                        details={"active_sets": sorted(active_sets)},
                    )
                )
            if cr > hero_max_cr:
                p1.append(
                    _make_finding(
                        "P1",
                        "ZERO_CRIT_CR_OVERFLOW",
                        f"零暴英雄 {pzh} 暴击率 {cr:.0f}% 超过红线 {hero_max_cr:.0f}%",
                        hero=hname,
                        hero_zh=pzh,
                        details={"cr": cr, "max_cr": hero_max_cr},
                    )
                )

        if "zio" in roles and ZIO_TARGET_CR_MAX < cr < (CRIT_OVERFLOW_THRESHOLD - ZIO_BONUS_CRIT):
            p2.append(
                _make_finding(
                    "P2",
                    "ZIO_CRIT_EXCESS",
                    f"{pzh} 面板暴击 {cr:.0f}% 高于建议区间 50–{ZIO_TARGET_CR_MAX:.0f}%，存在轻度废暴",
                    hero=hname,
                    hero_zh=pzh,
                    details={"cr": cr},
                )
            )

        if _norm_token(hname) in {"afternoon soak flan", "midnight gala lilias"}:
            if "CriticalSet" in active_sets:
                p1.append(
                    _make_finding(
                        "P1",
                        "AUTO_CRIT_SET_CONFLICT",
                        f"必暴英雄 {pzh} 违规触发暴击套（CriticalSet）",
                        hero=hname,
                        hero_zh=pzh,
                        details={"active_sets": sorted(active_sets)},
                    )
                )
            elif cr > auto_crit_max_cr and not bool(prat.get("ignore_auto_crit_waste")):
                p2.append(
                    _make_finding(
                        "P2",
                        "AUTO_CRIT_WASTED_CR",
                        f"必暴英雄 {pzh} 面板暴击 {cr:.0f}% 偏高（建议 <= {auto_crit_max_cr:.0f}%），存在废暴词条",
                        hero=hname,
                        hero_zh=pzh,
                        details={"cr": cr, "max_cr": auto_crit_max_cr},
                    )
                )

    # Check 11: 5 系星座考验属性 0 错配、全员 6/6 实穿、克制输出位 CR>=85%
    constellation_teams = _extract_constellation_teams(constellations_data)
    constellation_hero_tokens: set[str] = set()
    constellation_audit: dict[str, Any] = {"enabled": bool(constellation_teams), "teams_checked": len(constellation_teams)}
    if constellation_teams:
        elem_by_hero = _extract_herodata_elements(effective_herodata)
        for elem_req, members in constellation_teams.items():
            for mem in members:
                h_ref = mem["hero"]
                h_tok = _norm_token(h_ref)
                constellation_hero_tokens.add(h_tok)
                ph_obj = plan_hero_by_key.get(h_tok)
                h_zh = _resolve_hero_zh(ph_obj or {"name": h_ref}, _lookup_hero_entry({"name": h_ref}, rat_map), zh_map)
                if ph_obj:
                    constellation_hero_tokens.add(_norm_token(ph_obj.get("id")))
                    constellation_hero_tokens.add(_norm_token(ph_obj.get("name")))
                if elem_by_hero:
                    actual_elem = elem_by_hero.get(h_tok)
                    if not actual_elem:
                        p1.append(
                            _make_finding(
                                "P1",
                                "CONSTELLATION_HERO_UNKNOWN_ELEMENT",
                                f"星座 {elem_req} 队成员 {h_zh}({h_ref}) 未在 herodata 中查到属性，无法确认属性合法性",
                                hero=h_ref,
                                hero_zh=h_zh,
                                details={"required_element": elem_req},
                            )
                        )
                    elif actual_elem != elem_req:
                        p0.append(
                            _make_finding(
                                "P0",
                                "CONSTELLATION_ELEMENT_MISMATCH",
                                f"星座 {elem_req} 队混入非同系英雄 {h_zh}({h_ref})：实际属性为 {actual_elem}",
                                hero=h_ref,
                                hero_zh=h_zh,
                                details={"required_element": elem_req, "actual_element": actual_elem},
                            )
                        )
                if ph_obj is None:
                    p0.append(
                        _make_finding(
                            "P0",
                            "CONSTELLATION_INCOMPLETE_GEAR",
                            f"星座 {elem_req} 队作战英雄 {h_zh}({h_ref}) 缺失于方案中（未穿 6/6 装备）",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={"required_element": elem_req, "equipped_count": 0},
                        )
                    )
                    continue
                pkey = _norm_token(ph_obj.get("id") or ph_obj.get("name"))
                peq = plan_eq_by_hero.get(pkey, {})
                if len(peq) < 6:
                    p0.append(
                        _make_finding(
                            "P0",
                            "CONSTELLATION_INCOMPLETE_GEAR",
                            f"星座 {elem_req} 队作战英雄 {h_zh} 仅穿戴 {len(peq)}/6 件装备（须 6/6 实穿）",
                            hero=str(ph_obj.get("name") or h_ref),
                            hero_zh=h_zh,
                            details={"required_element": elem_req, "equipped_count": len(peq)},
                        )
                    )
                pstats = plan_stats_by_hero.get(pkey, {})
                h_roles = hero_roles_by_key.get(pkey, set())
                is_dps = (
                    mem.get("is_dps")
                    or mem.get("role") in ("dps", "carry", "atk_dps", "debuff_dps", "bruiser", "输出")
                    or (
                        not mem.get("role")
                        and pstats.get("cd", 0.0) >= 220.0
                        and "tank_support" not in h_roles
                    )
                )
                if is_dps and "auto_crit" not in h_roles and "zio" not in h_roles:
                    min_cr = _safe_float(mem.get("min_cr"), CONSTELLATION_DPS_MIN_CR)
                    if pstats.get("cr", 0.0) < min_cr:
                        p1.append(
                            _make_finding(
                                "P1",
                                "CONSTELLATION_DPS_CR_SHORTFALL",
                                f"星座 {elem_req} 队克制输出位 {h_zh} 暴击率 {pstats.get('cr', 0.0):.0f}% < {min_cr:.0f}% 满暴线",
                                hero=str(ph_obj.get("name") or h_ref),
                                hero_zh=h_zh,
                                details={"element": elem_req, "cr": pstats.get("cr", 0.0), "min_cr": min_cr},
                            )
                        )

    # Check 12: 星座的祝福（STOVE 10773265：6 座×5 槽=30 槽，通用星座可选跳过；逐槽星座/属性/职业硬校验 + 6/6 实穿 + 0 重复 + 0 冲突 + 倍率加权 ES 重算）
    blessing_slots, expected_blessing_slots, expected_blessing_total_es = _extract_blessing_slots(blessing_data)
    blessing_hero_tokens: set[str] = set()
    blessing_audit: dict[str, Any] = {
        "enabled": bool(blessing_data),
        "slot_count": len(blessing_slots),
        "expected_slots": expected_blessing_slots if blessing_data else 0,
        "nightmare_min_es": BLESSING_NIGHTMARE_MIN_ES,
        "recalculated_total_es": 0.0,
        "recalculated_raw_total_es": 0.0,
        "per_constellation_es": {},
        "unverified_constraint_count": 0,
        "per_slot": [],
    }
    if isinstance(blessing_data, dict):
        hd_profiles = _extract_herodata_profiles(effective_herodata)
        if len(blessing_slots) != expected_blessing_slots:
            p0.append(
                _make_finding(
                    "P0",
                    "BLESSING_SLOT_COUNT_MISMATCH",
                    f"星座祝福（6 座 30 槽制）槽位数为 {len(blessing_slots)}/{expected_blessing_slots}，未满编",
                    details={"slot_count": len(blessing_slots), "expected_slots": expected_blessing_slots},
                )
            )
        seen_blessing_heroes: set[str] = set()
        recalc_total = 0.0
        recalc_raw_total = 0.0
        per_const_es: dict[str, float] = {}
        unverified_count = 0
        warned_missing_herodata = False
        for bslot in blessing_slots:
            h_ref = bslot["hero"]
            h_tok = _norm_token(h_ref)
            cname = bslot["constellation"]
            req_zodiac = bslot["required_zodiac"]
            zodiac_explicit = bool(bslot.get("zodiac_explicit", False))
            req_attr = bslot["required_attribute"]
            req_role = bslot["required_role"]
            mult = _safe_float(bslot.get("multiplier"), 1.0)
            ph_obj = plan_hero_by_key.get(h_tok)
            h_zh = _resolve_hero_zh(ph_obj or {"name": h_ref}, _lookup_hero_entry({"name": h_ref}, rat_map), zh_map)
            canon_tok = _norm_token(ph_obj.get("id") or ph_obj.get("name")) if ph_obj else h_tok
            blessing_hero_tokens.add(h_tok)
            blessing_hero_tokens.add(canon_tok)

            if canon_tok in seen_blessing_heroes:
                p0.append(
                    _make_finding(
                        "P0",
                        "BLESSING_DUPLICATE_HERO",
                        f"星座祝福槽出现重复英雄 {h_zh}({h_ref})",
                        hero=h_ref,
                        hero_zh=h_zh,
                        details={"constellation": cname},
                    )
                )
            seen_blessing_heroes.add(canon_tok)

            if constellation_hero_tokens and (h_tok in constellation_hero_tokens or canon_tok in constellation_hero_tokens):
                p0.append(
                    _make_finding(
                        "P0",
                        "BLESSING_CONSTELLATION_CONFLICT",
                        f"星座祝福英雄 {h_zh}({h_ref}) 与 5 系星座作战队冲突",
                        hero=h_ref,
                        hero_zh=h_zh,
                        details={"constellation": cname},
                    )
                )

            # 逐槽属性/职业声明完整度提醒：未声明属性或职业限制时显式 WARN
            missing_dims: list[str] = []
            missing_keys: list[str] = []
            if not req_attr:
                missing_dims.append("属性(required_attribute)")
                missing_keys.append("required_attribute")
            if not req_role:
                missing_dims.append("职业(required_role)")
                missing_keys.append("required_role")
            if missing_dims:
                unverified_count += 1
                p2.append(
                    _make_finding(
                        "P2",
                        "BLESSING_SLOT_CONSTRAINT_UNDECLARED",
                        f"WARN：星座祝福槽 {cname or '#'}/{h_zh}({h_ref}) 未声明{'/'.join(missing_dims)}限制，"
                        "须先实屏核验当季 6 座 30 槽属性与职业图标再填槽",
                        hero=h_ref,
                        hero_zh=h_zh,
                        details={
                            "constellation": cname,
                            "missing_constraints": missing_keys,
                            "requires_screen_verification": True,
                        },
                    )
                )

            # 结合 herodata 严格校验英雄真实星座 / 属性 / 职业（任一不符报 P0 阻断）
            hero_prof: dict[str, str] = {}
            if hd_profiles:
                lookup_keys = [h_tok, canon_tok]
                if ph_obj:
                    lookup_keys.extend(
                        [
                            _norm_token(ph_obj.get("name")),
                            _norm_token(ph_obj.get("code")),
                            _norm_token(ph_obj.get("id")),
                        ]
                    )
                for lk in lookup_keys:
                    if lk and lk in hd_profiles:
                        hero_prof = hd_profiles[lk]
                        break
            elif ph_obj:
                inline_attr = _normalize_element(ph_obj.get("attribute") or ph_obj.get("element") or "")
                inline_role = _normalize_hero_class(ph_obj.get("role") or ph_obj.get("class") or ph_obj.get("hero_class") or "")
                inline_zodiac = _normalize_zodiac(ph_obj.get("zodiac") or ph_obj.get("constellation") or "")
                if inline_attr or inline_role or inline_zodiac:
                    hero_prof = {"attribute": inline_attr, "role": inline_role, "zodiac": inline_zodiac}

            has_any_declared_constraint = (
                (bool(req_zodiac) and req_zodiac != "any")
                or (bool(req_attr) and req_attr != "any")
                or (bool(req_role) and req_role != "any")
            )
            if has_any_declared_constraint and not hd_profiles and not hero_prof and not warned_missing_herodata:
                warned_missing_herodata = True
                p2.append(
                    _make_finding(
                        "P2",
                        "BLESSING_HERODATA_MISSING",
                        "WARN：未提供 herodata.json，无法对星座祝福槽声明的星座/属性/职业限制执行英雄元数据硬校验，请传入 --herodata",
                        details={"slot_count": len(blessing_slots)},
                    )
                )

            if req_zodiac and req_zodiac != "any" and (hd_profiles or hero_prof):
                actual_zodiac = hero_prof.get("zodiac", "")
                if actual_zodiac and actual_zodiac != req_zodiac:
                    p0.append(
                        _make_finding(
                            "P0",
                            "BLESSING_ZODIAC_MISMATCH",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 星座不符："
                            f"槽位要求 {req_zodiac}，实际为 {actual_zodiac}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={
                                "constellation": cname,
                                "required_zodiac": req_zodiac,
                                "actual_zodiac": actual_zodiac,
                            },
                        )
                    )
                elif not actual_zodiac:
                    sev_z = "P1" if zodiac_explicit else "P2"
                    target_list = p1 if zodiac_explicit else p2
                    target_list.append(
                        _make_finding(
                            sev_z,
                            "BLESSING_HERO_UNKNOWN_CONSTRAINT",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 在 herodata 中缺少星座(zodiac)元数据，无法确认是否满足 {req_zodiac}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={"constellation": cname, "constraint": "zodiac", "required_zodiac": req_zodiac},
                        )
                    )

            if req_attr and req_attr != "any" and (hd_profiles or hero_prof):
                actual_attr = hero_prof.get("attribute", "")
                if actual_attr and actual_attr != req_attr:
                    p0.append(
                        _make_finding(
                            "P0",
                            "BLESSING_ATTRIBUTE_MISMATCH",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 属性不符："
                            f"槽位要求 {req_attr}，实际为 {actual_attr}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={
                                "constellation": cname,
                                "required_attribute": req_attr,
                                "actual_attribute": actual_attr,
                            },
                        )
                    )
                elif not actual_attr:
                    p1.append(
                        _make_finding(
                            "P1",
                            "BLESSING_HERO_UNKNOWN_CONSTRAINT",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 在 herodata 中缺少属性(attribute)元数据，无法确认是否满足 {req_attr}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={"constellation": cname, "constraint": "attribute", "required_attribute": req_attr},
                        )
                    )

            if req_role and req_role != "any" and (hd_profiles or hero_prof):
                actual_role = hero_prof.get("role", "")
                if actual_role and actual_role != req_role:
                    p0.append(
                        _make_finding(
                            "P0",
                            "BLESSING_ROLE_MISMATCH",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 职业不符："
                            f"槽位要求 {req_role}，实际为 {actual_role}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={
                                "constellation": cname,
                                "required_role": req_role,
                                "actual_role": actual_role,
                            },
                        )
                    )
                elif not actual_role:
                    p1.append(
                        _make_finding(
                            "P1",
                            "BLESSING_HERO_UNKNOWN_CONSTRAINT",
                            f"星座祝福槽 {cname or req_zodiac} 英雄 {h_zh}({h_ref}) 在 herodata 中缺少职业(role)元数据，无法确认是否满足 {req_role}",
                            hero=h_ref,
                            hero_zh=h_zh,
                            details={"constellation": cname, "constraint": "role", "required_role": req_role},
                        )
                    )

            if ph_obj is None:
                p0.append(
                    _make_finding(
                        "P0",
                        "BLESSING_HERO_INCOMPLETE_GEAR",
                        f"星座祝福英雄 {h_zh}({h_ref}) 缺失于方案中（未穿 6/6）",
                        hero=h_ref,
                        hero_zh=h_zh,
                        details={"constellation": cname, "equipped_count": 0},
                    )
                )
                continue
            pkey = _norm_token(ph_obj.get("id") or ph_obj.get("name"))
            peq = plan_eq_by_hero.get(pkey, {})
            if len(peq) < 6:
                p0.append(
                    _make_finding(
                        "P0",
                        "BLESSING_HERO_INCOMPLETE_GEAR",
                        f"星座祝福英雄 {h_zh} 仅穿戴 {len(peq)}/6 件装备（须 6/6 实穿）",
                        hero=str(ph_obj.get("name") or h_ref),
                        hero_zh=h_zh,
                        details={"constellation": cname, "equipped_count": len(peq)},
                    )
                )
            raw_es = round(sum(ge.est_ingame_es(it, rules=rules) for it in peq.values()), 1)
            slot_es = round(raw_es * mult, 1)
            recalc_raw_total = round(recalc_raw_total + raw_es, 1)
            recalc_total = round(recalc_total + slot_es, 1)
            c_key = cname or req_zodiac or "unknown"
            per_const_es[c_key] = round(per_const_es.get(c_key, 0.0) + slot_es, 1)
            blessing_audit["per_slot"].append(
                {
                    "constellation": cname,
                    "required_zodiac": req_zodiac,
                    "required_attribute": req_attr,
                    "required_role": req_role,
                    "multiplier": mult,
                    "hero": str(ph_obj.get("name") or h_ref),
                    "hero_zh": h_zh,
                    "raw_es": raw_es,
                    "es": slot_es,
                }
            )
            if bslot["expected_es"] is not None and abs(slot_es - bslot["expected_es"]) > 0.5:
                p1.append(
                    _make_finding(
                        "P1",
                        "BLESSING_ES_DRIFT",
                        f"祝福槽 {cname}/{h_zh} 实算 ES={slot_es:.1f}（倍率×{mult:g}）与声明 ES={bslot['expected_es']:.1f} 存在偏差",
                        hero=str(ph_obj.get("name") or h_ref),
                        hero_zh=h_zh,
                        details={
                            "actual_es": slot_es,
                            "raw_es": raw_es,
                            "multiplier": mult,
                            "expected_es": bslot["expected_es"],
                        },
                    )
                )
        blessing_audit["recalculated_total_es"] = recalc_total
        blessing_audit["recalculated_raw_total_es"] = recalc_raw_total
        blessing_audit["per_constellation_es"] = per_const_es
        blessing_audit["unverified_constraint_count"] = unverified_count
        if expected_blessing_total_es is not None and abs(recalc_total - expected_blessing_total_es) > 0.5:
            p1.append(
                _make_finding(
                    "P1",
                    "BLESSING_ES_DRIFT",
                    f"星座祝福总分实算 {recalc_total:.1f} 与声明总分 {expected_blessing_total_es:.1f} 存在偏差",
                    details={"actual_total_es": recalc_total, "expected_total_es": expected_blessing_total_es},
                )
            )

    # Check 13: 高分极品流向仓管/祝福告警、核心主力反降级检测、Wave 1-3 主力残留 Lv85 可重铸件告警
    for ph in plan_heroes:
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        pzh = hero_zh_by_key.get(pkey, str(ph.get("name") or ""))
        hname = str(ph.get("name") or "")
        peq = plan_eq_by_hero.get(pkey, {})
        if not peq:
            continue
        prat = _lookup_hero_entry(ph, rat_map) or {}
        tier_raw = str(prat.get("tier") or ph.get("tier") or "").strip().upper()
        roles = hero_roles_by_key.get(pkey, set())
        w_num, _ = _hero_wave_num(ph)
        pstats = plan_stats_by_hero.get(pkey, {})

        is_bench_or_blessing = (
            tier_raw in _BENCH_TIERS
            or "bench" in roles
            or pkey in blessing_hero_tokens
            or _norm_token(hname) in blessing_hero_tokens
            or (w_num is not None and w_num >= 5)
        )
        if is_bench_or_blessing:
            for slot, it in peq.items():
                gs_v = ge.calc_gs(it, rules=rules)
                spd_v = ge.spd_sub(it)
                if gs_v >= BENCH_GODROLL_MIN_GS or spd_v >= BENCH_GODROLL_MIN_SPD:
                    p1.append(
                        _make_finding(
                            "P1",
                            "GODROLL_ON_BENCH_OR_BLESSING",
                            f"非核心/祝福仓管 {pzh}({ge.GEAR_ZH.get(slot, slot)}) 占用了高分/高速极品 {it.get('id')}（GS={gs_v}, 速={int(round(spd_v))}）",
                            hero=hname,
                            hero_zh=pzh,
                            details={"item_id": str(it.get("id") or ""), "slot": slot, "gs": gs_v, "spd": spd_v},
                        )
                    )

        is_wave_core = (w_num in (1, 2, 3)) or (tier_raw in _CORE_TIERS)
        bh = base_hero_by_key.get(_norm_token(ph.get("id"))) or base_hero_by_key.get(_norm_token(hname))
        if is_wave_core and bh is not None:
            beq = base_eq_by_hero.get(_norm_token(bh.get("id") or bh.get("name")), {})
            changed = any(
                str((beq.get(s) or {}).get("id") or "") != str((peq.get(s) or {}).get("id") or "")
                for s in ge.ALL_SLOTS
            )
            if changed and beq:
                bstats = _extract_hero_stats(bh, beq, rules=rules)
                b_ehp, p_ehp = bstats.get("ehp", 0.0), pstats.get("ehp", 0.0)
                spd_gain = pstats.get("spd", 0.0) - bstats.get("spd", 0.0)
                if b_ehp > 0 and (b_ehp - p_ehp) / b_ehp >= CORE_EHP_REGRESSION_RATIO and spd_gain < 12.0:
                    drop_pct = round((b_ehp - p_ehp) / b_ehp * 100.0, 1)
                    p1.append(
                        _make_finding(
                            "P1",
                            "CORE_STAT_REGRESSION",
                            f"核心主力 {pzh} EHP 显著倒退 -{drop_pct}%（{b_ehp:.0f}→{p_ehp:.0f}，且速度仅 {spd_gain:+.0f}）",
                            hero=hname,
                            hero_zh=pzh,
                            details={"metric": "ehp", "before": b_ehp, "after": p_ehp, "drop_pct": drop_pct},
                        )
                    )
                if bstats.get("atk", 0.0) >= 2600.0 and bstats.get("cd", 0.0) >= 200.0:
                    b_dmg = bstats["atk"] * (1.0 + (min(bstats.get("cr", 100.0), 100.0) / 100.0) * max(bstats["cd"] - 100.0, 0.0) / 100.0)
                    p_dmg = pstats.get("atk", 0.0) * (1.0 + (min(pstats.get("cr", 100.0), 100.0) / 100.0) * max(pstats.get("cd", 150.0) - 100.0, 0.0) / 100.0)
                    ehp_gain_ratio = ((p_ehp - b_ehp) / b_ehp) if b_ehp > 0 else 0.0
                    if b_dmg > 0 and (b_dmg - p_dmg) / b_dmg >= CORE_DMG_REGRESSION_RATIO and spd_gain < 12.0 and ehp_gain_ratio < 0.20:
                        drop_pct = round((b_dmg - p_dmg) / b_dmg * 100.0, 1)
                        p1.append(
                            _make_finding(
                                "P1",
                                "CORE_STAT_REGRESSION",
                                f"核心主力 {pzh} 综合输出显著倒退 -{drop_pct}%（速度 {spd_gain:+.0f}）",
                                hero=hname,
                                hero_zh=pzh,
                                details={"metric": "dmg_proxy", "drop_pct": drop_pct},
                            )
                        )

        if is_wave_core:
            for slot, it in peq.items():
                iid = str(it.get("id") or "")
                if _is_slot_exempt(ph, pzh, slot, iid, exempt_all, exempt_slots, exempt_item_ids):
                    continue
                code_str = str(it.get("code") or "").strip().lower()
                if code_str.startswith("eus"):
                    continue
                lv_eff = ge.effective_level(it)
                enh = _safe_int(it.get("enhance"), 0)
                if ge.is_reforgeable_now(it, lv_eff, enh):
                    p1.append(
                        _make_finding(
                            "P1",
                            "CORE_UNREFORGED_LV85",
                            f"核心主力 {pzh}({ge.GEAR_ZH.get(slot, slot)}) 仍残留未重铸 Lv85+15 装备 {iid}",
                            hero=hname,
                            hero_zh=pzh,
                            details={"item_id": iid, "slot": slot, "level": lv_eff},
                        )
                    )

    # Check 15: 实用角色禁无套装散件与定位自洽检查（覆盖 Phase A 与 Phase B 全部 6 件角色；仅显式 pure_mule_heroes 豁免）
    mule_raw_list: list[str] = [str(x) for x in (pure_mule_heroes or ()) if str(x).strip()]
    allow_222_raw_list: list[str] = [str(x) for x in (allow_222_heroes or ()) if str(x).strip()]
    eff_allow_222 = bool(allow_222)
    eff_require_42 = bool(require_4_plus_2)
    blessing_require_42 = False
    blessing_slot_combat_roles: dict[str, str] = {}

    if isinstance(rationales, dict):
        for mh in rationales.get("pure_mule_heroes") or ():
            if str(mh).strip():
                mule_raw_list.append(str(mh).strip())
        if rationales.get("allow_222") is True:
            eff_allow_222 = True
        if rationales.get("require_4_plus_2") is True:
            eff_require_42 = True
    for r_key, r_entry in rat_map.items():
        if not isinstance(r_entry, dict):
            continue
        rmode = str(r_entry.get("mode") or "").strip().lower()
        if r_entry.get("pure_mule") or r_entry.get("allow_offset_scrap") or rmode in ("mule", "pure_mule", "scrap"):
            mule_raw_list.append(str(r_entry.get("name") or r_key))
        if r_entry.get("allow_222") is True:
            allow_222_raw_list.append(str(r_entry.get("name") or r_key))

    usable_blessing_unfilled: list[dict[str, Any]] = []
    if isinstance(blessing_data, dict):
        for mh in blessing_data.get("pure_mule_heroes") or ():
            if str(mh).strip():
                mule_raw_list.append(str(mh).strip())
        if blessing_data.get("allow_222") is True:
            eff_allow_222 = True
        if blessing_data.get("require_4_plus_2") is True:
            blessing_require_42 = True
        for bslot in blessing_slots:
            bh_ref = str(bslot.get("hero") or "").strip()
            if not bh_ref:
                continue
            bmode = str(bslot.get("mode") or "").strip().lower()
            if bslot.get("allow_offset_scrap") or bmode in ("mule", "pure_mule", "scrap", "hanger"):
                mule_raw_list.append(bh_ref)
            if bslot.get("allow_222") is True:
                allow_222_raw_list.append(bh_ref)
            crole = str(bslot.get("combat_role") or "").strip()
            if crole:
                blessing_slot_combat_roles[_norm_token(bh_ref)] = crole
        raw_unfilled = blessing_data.get("usable_blessing_unfilled") or ()
        for uf in raw_unfilled:
            if not isinstance(uf, dict):
                continue
            uf_hero = str(uf.get("hero") or "").strip()
            uf_obj = plan_hero_by_key.get(_norm_token(uf_hero)) if uf_hero else None
            uf_zh = _resolve_hero_zh(uf_obj or {"name": uf_hero}, _lookup_hero_entry({"name": uf_hero}, rat_map), zh_map)
            uf_msg = str(
                uf.get("message")
                or f"实用祝福角色 {uf_zh}({uf_hero}) 因二档剩余池无法凑出合法 4+2 实战套装而未填充（已禁止静默降级为散件）"
            )
            usable_blessing_unfilled.append(
                {
                    "hero": uf_hero,
                    "hero_zh": uf_zh,
                    "constellation": str(uf.get("constellation") or ""),
                    "combat_role": str(uf.get("combat_role") or ""),
                    "reason": str(uf.get("reason") or "NO_VALID_COMBAT_SET"),
                    "message": uf_msg,
                }
            )
            p1.append(
                _make_finding(
                    "P1",
                    "USABLE_BLESSING_UNFILLED",
                    uf_msg,
                    hero=uf_hero,
                    hero_zh=uf_zh,
                    details={
                        "constellation": str(uf.get("constellation") or ""),
                        "combat_role": str(uf.get("combat_role") or ""),
                        "reason": str(uf.get("reason") or "NO_VALID_COMBAT_SET"),
                    },
                )
            )

    pure_mule_tokens = _build_protected_tokens(mule_raw_list, [], zh_map=zh_map)
    allow_222_tokens = _build_protected_tokens(allow_222_raw_list, [], zh_map=zh_map)
    hd_profiles_c15 = _extract_herodata_profiles(effective_herodata)
    combat_set_audit: dict[str, Any] = {
        "checked_heroes": 0,
        "pure_mule_exempt_count": 0,
        "set_violations": [],
        "role_inversions": [],
        "usable_blessing_unfilled": usable_blessing_unfilled,
    }

    for ph in plan_heroes:
        pkey = _norm_token(ph.get("id") or ph.get("name"))
        peq = plan_eq_by_hero.get(pkey, {})
        if len(peq) < 6:
            continue
        hname = str(ph.get("name") or "")
        pzh = hero_zh_by_key.get(pkey, hname)
        if _is_hero_in_tokens(ph, pzh, pure_mule_tokens):
            combat_set_audit["pure_mule_exempt_count"] += 1
            continue
        combat_set_audit["checked_heroes"] += 1
        prat = _lookup_hero_entry(ph, rat_map) or {}

        # (a) 套装完整性检查（P0）
        set_info = analyze_equipment_sets(peq)
        hero_allow_222 = eff_allow_222 or _is_hero_in_tokens(ph, pzh, allow_222_tokens)
        in_blessing = pkey in blessing_hero_tokens or _norm_token(hname) in blessing_hero_tokens
        hero_req_42 = eff_require_42 or bool(prat.get("require_4_plus_2")) or (blessing_require_42 and in_blessing)
        if not is_valid_combat_set(set_info, require_4_plus_2=hero_req_42, allow_222=hero_allow_222):
            active_zh = _compute_active_sets(peq, rules=rules)
            active_desc = " + ".join(active_zh) if active_zh else "无激活套装（纯散件）"
            req_desc = "完整 4+2 套装" if hero_req_42 else "至少 1 套 4 件套"
            if hero_allow_222:
                req_desc += " 或 2+2+2"
            msg = (
                f"实用角色 {pzh}({hname}) 穿戴 6 件但未激活合法实战套装"
                f"（当前：{set_info['set_pattern']} / {active_desc}；要求：{req_desc}；"
                "纯仓管挂件须显式列入 pure_mule_heroes）"
            )
            p0.append(
                _make_finding(
                    "P0",
                    "USABLE_HERO_BROKEN_SET",
                    msg,
                    hero=hname,
                    hero_zh=pzh,
                    details={
                        "set_pattern": set_info["set_pattern"],
                        "active_sets": active_zh,
                        "set_counts": set_info["counts"],
                        "require_4_plus_2": hero_req_42,
                        "allow_222": hero_allow_222,
                    },
                )
            )
            combat_set_audit["set_violations"].append(
                {
                    "hero": hname,
                    "hero_zh": pzh,
                    "set_pattern": set_info["set_pattern"],
                    "active_sets": active_zh,
                    "message": msg,
                }
            )

        # (b) 基础定位自洽守卫（P1）
        extra_role = blessing_slot_combat_roles.get(_norm_token(hname), "")
        combat_role = _resolve_combat_role(ph, pzh, prat, hd_profiles_c15, extra_role=extra_role)
        if combat_role:
            boots_it = peq.get("Boots") or {}
            boots_exempt = _is_slot_exempt(
                ph, pzh, "Boots", str(boots_it.get("id") or ""), exempt_all, exempt_slots, exempt_item_ids
            )
            coherence = check_role_stat_coherence(peq, combat_role, boots_exempt=boots_exempt)
            if not coherence["ok"]:
                reason_txt = "；".join(coherence["reasons"])
                msg = (
                    f"实用角色定位倒挂（{combat_role}）：{pzh}({hname}) {reason_txt}"
                    f"（装备总计：+{coherence['atk_pct']:.0f}% 攻 / +{coherence['hp_pct']:.0f}% 血 / +{coherence['def_pct']:.0f}% 防）"
                )
                p1.append(
                    _make_finding(
                        "P1",
                        "ROLE_STAT_INVERSION",
                        msg,
                        hero=hname,
                        hero_zh=pzh,
                        details={
                            "combat_role": combat_role,
                            "atk_pct": coherence["atk_pct"],
                            "hp_pct": coherence["hp_pct"],
                            "def_pct": coherence["def_pct"],
                            "offending_right_mains": coherence["offending_right_mains"],
                            "atk_hp_inverted": coherence["atk_hp_inverted"],
                        },
                    )
                )
                combat_set_audit["role_inversions"].append(
                    {
                        "hero": hname,
                        "hero_zh": pzh,
                        "combat_role": combat_role,
                        "atk_pct": coherence["atk_pct"],
                        "hp_pct": coherence["hp_pct"],
                        "offending_right_mains": coherence["offending_right_mains"],
                        "message": msg,
                    }
                )

    is_ok = len(p0) == 0 and len(p1) == 0
    return {
        "ok": is_ok,
        "verdict": "PASS" if is_ok else "NEEDS_FIX",
        "p0_count": len(p0),
        "p1_count": len(p1),
        "p2_count": len(p2),
        "checks_executed": 15,
        "p0": p0,
        "p1": p1,
        "p2": p2,
        "stats": {
            "hero_count": len(plan_heroes),
            "changed_hero_count": changed_hero_count,
            "total_slot_changes": total_slot_changes,
            "pve_protected_count": pve_protected_found,
            "global_conflict_count": conflict_count,
            "storage_violation_count": storage_violation_count,
            "unused_godroll_count": len(unused_godrolls),
            "unused_godrolls": unused_godrolls,
            "mod_gem_approved": mod_filtered["approved"],
            "mod_gem_blocked": mod_filtered["blocked"],
            "constellation_audit": constellation_audit,
            "blessing_audit": blessing_audit,
            "combat_set_audit": combat_set_audit,
        },
    }


def build_regear_report_data(
    base_data: dict[str, Any],
    plan_data: dict[str, Any],
    *,
    raw_data: dict[str, Any] | None = None,
    rationales: dict[str, Any] | list[dict[str, Any]] | None = None,
    pve_protected: Iterable[str] | None = None,
    hero_waves: dict[str, int | str] | None = None,
    rules: dict[str, Any] | None = None,
    gem_inventory: dict[str, int] | None = None,
    fribbels_dir: str | None = None,
    title: str = "",
    protected_heroes: Iterable[str] | None = None,
    protected_item_ids: Iterable[str] | None = None,
    pure_bag_heroes: Iterable[str] | None = None,
    pure_bag_max_gs: float = DEFAULT_PURE_BAG_MAX_GS,
    constellations_data: dict[str, Any] | None = None,
    herodata: dict[str, Any] | list[dict[str, Any]] | None = None,
    blessing_data: dict[str, Any] | None = None,
    exempt_heroes: Iterable[str] | dict[str, Any] | None = None,
    mechanic_rules: dict[str, Any] | None = None,
    pure_mule_heroes: Iterable[str] | None = None,
    allow_222: bool = False,
    allow_222_heroes: Iterable[str] | None = None,
    require_4_plus_2: bool = False,
) -> dict[str, Any]:
    """构建全员配装审核报告结构化数据（供 HTML 渲染与 JSON 归档复用）。"""
    audit = audit_regear_plan(
        base_data,
        plan_data,
        raw_data=raw_data,
        rationales=rationales,
        pve_protected=pve_protected,
        hero_waves=hero_waves,
        rules=rules,
        gem_inventory=gem_inventory,
        fribbels_dir=fribbels_dir,
        protected_heroes=protected_heroes,
        protected_item_ids=protected_item_ids,
        pure_bag_heroes=pure_bag_heroes,
        pure_bag_max_gs=pure_bag_max_gs,
        constellations_data=constellations_data,
        herodata=herodata,
        blessing_data=blessing_data,
        exempt_heroes=exempt_heroes,
        mechanic_rules=mechanic_rules,
        pure_mule_heroes=pure_mule_heroes,
        allow_222=allow_222,
        allow_222_heroes=allow_222_heroes,
        require_4_plus_2=require_4_plus_2,
    )
    _, zh_map = ge.load_fribbels_meta(fribbels_dir)
    rat_map, rat_waves, _, extra_pve = _normalize_rationales(rationales)
    protected_tokens = _build_protected_tokens(pve_protected, extra_pve, zh_map=zh_map)
    merged_waves: dict[str, Any] = {_norm_token(k): v for k, v in rat_waves.items()}
    if hero_waves:
        for k, v in hero_waves.items():
            merged_waves[_norm_token(k)] = v

    base_items_idx = _index_items(base_data)
    plan_items_idx = _index_items(plan_data)
    base_heroes, base_hero_by_key = _collect_hero_map(base_data)
    plan_heroes, _ = _collect_hero_map(plan_data)

    base_owner_zh_by_item: dict[str, tuple[str, str]] = {}
    for bh in base_heroes:
        brat = _lookup_hero_entry(bh, rat_map)
        bzh = _resolve_hero_zh(bh, brat, zh_map)
        beq = _extract_hero_equipment(bh, base_items_idx)
        for it in beq.values():
            iid = str(it.get("id") or "")
            if iid:
                base_owner_zh_by_item[iid] = (str(bh.get("id") or ""), bzh)

    findings_by_hero: dict[str, list[dict[str, Any]]] = {}
    for sev_list in (audit["p0"], audit["p1"], audit["p2"]):
        for fd in sev_list:
            h_tok = _norm_token(fd.get("hero") or fd.get("hero_zh"))
            if h_tok:
                findings_by_hero.setdefault(h_tok, []).append(fd)

    hero_cards: list[dict[str, Any]] = []
    wave_counter: dict[str, tuple[int, str, int]] = {}

    for ph in plan_heroes:
        prat = _lookup_hero_entry(ph, rat_map) or {}
        pzh = _resolve_hero_zh(ph, prat, zh_map)
        hname = str(ph.get("name") or "")
        hid = str(ph.get("id") or "")
        peq = _extract_hero_equipment(ph, plan_items_idx)
        pstats = _extract_hero_stats(ph, peq, rules=rules)

        bh = base_hero_by_key.get(_norm_token(hid)) or base_hero_by_key.get(_norm_token(hname))
        beq = _extract_hero_equipment(bh, base_items_idx) if bh else {}
        bstats = (
            _extract_hero_stats(bh, beq, rules=rules)
            if bh
            else {k: 0.0 for k in (*CORE_STAT_KEYS, "ehp", "cp", "gs")}
        )

        w_raw = _lookup_hero_entry(ph, merged_waves)
        if w_raw is None:
            w_raw = prat.get("wave", ph.get("wave"))
        w_num, w_label = _parse_wave(w_raw)
        wave_key = f"wave_{w_num}" if w_num is not None else "wave_unassigned"
        sort_order = w_num if w_num is not None else 999
        prev_w = wave_counter.get(wave_key)
        wave_counter[wave_key] = (sort_order, w_label, (prev_w[2] if prev_w else 0) + 1)

        slots_detail: list[dict[str, Any]] = []
        changed_slots = 0
        for slot in ge.ALL_SLOTS:
            b_it = beq.get(slot)
            p_it = peq.get(slot)
            bid = str((b_it or {}).get("id") or "")
            pid = str((p_it or {}).get("id") or "")
            changed = bid != pid
            if changed:
                changed_slots += 1
            if not pid:
                src_type, src_label = "empty", "空槽"
            elif not changed:
                src_type, src_label = "kept", "原装留用"
            else:
                prev_owner = base_owner_zh_by_item.get(pid)
                if prev_owner and prev_owner[0] != hid and prev_owner[1] != pzh:
                    src_type = "transferred"
                    src_label = f"来自 {prev_owner[1]}"
                elif ge.is_in_storage(p_it or {}):
                    src_type = "vault"
                    src_label = "保管箱闲置"
                else:
                    src_type = "bag"
                    src_label = "背包闲置"

            slots_detail.append(
                {
                    "slot": slot,
                    "slot_zh": ge.GEAR_ZH.get(slot, slot),
                    "changed": changed,
                    "source_type": src_type,
                    "source_label": src_label,
                    "after": _format_item_summary(p_it, rules=rules),
                    "before": _format_item_summary(b_it, rules=rules),
                }
            )

        delta_stats = {
            k: round(pstats.get(k, 0.0) - bstats.get(k, 0.0), 1)
            for k in (*CORE_STAT_KEYS, "ehp", "cp", "gs")
        }
        hero_findings = findings_by_hero.get(_norm_token(hname), [])
        if not hero_findings:
            hero_findings = findings_by_hero.get(_norm_token(pzh), [])

        rationale_text = str(
            prat.get("rationale") or prat.get("build_idea") or prat.get("思路") or ""
        ).strip()
        tradeoffs_text = str(prat.get("tradeoffs") or prat.get("取舍") or "").strip()
        verify_text = str(
            prat.get("verify_notes") or prat.get("check_note") or prat.get("核对提示") or ""
        ).strip()
        rec_action = str(prat.get("recommended_action") or ("regear" if changed_slots > 0 else "keep"))

        hero_cards.append(
            {
                "id": hid or hname,
                "name": hname,
                "name_zh": pzh,
                "wave": w_num,
                "wave_key": wave_key,
                "wave_label": w_label,
                "tier": str(prat.get("tier") or ph.get("tier") or ""),
                "role": str(prat.get("role") or ph.get("role") or ""),
                "is_pve_protected": _is_hero_in_tokens(ph, pzh, protected_tokens),
                "changed_slots": changed_slots,
                "rationale": rationale_text,
                "tradeoffs": tradeoffs_text,
                "verify_notes": verify_text,
                "recommended_action": rec_action,
                "stats_before": bstats,
                "stats_after": pstats,
                "stats_delta": delta_stats,
                "sets_before": _compute_active_sets(beq, rules=rules),
                "sets_after": _compute_active_sets(peq, rules=rules),
                "slots": slots_detail,
                "findings": hero_findings,
            }
        )

    hero_cards.sort(
        key=lambda c: (
            c["wave"] if c["wave"] is not None else 999,
            0 if c["changed_slots"] > 0 else 1,
            c["name_zh"],
        )
    )

    waves_list = [{"key": "all", "label": "全部角色", "count": len(hero_cards)}]
    for wkey, (_, wlabel, wcnt) in sorted(wave_counter.items(), key=lambda kv: (kv[1][0], kv[0])):
        waves_list.append({"key": wkey, "label": wlabel, "count": wcnt})

    stats = audit["stats"]
    pve_intact = not any(f["code"] == "PVE_PROTECTED_MODIFIED" for f in audit["p0"])
    resolved_title = title.strip() if title and title.strip() else DEFAULT_REPORT_TITLE
    if isinstance(rationales, dict) and not title.strip() and str(rationales.get("title") or "").strip():
        resolved_title = str(rationales["title"]).strip()

    combat_set_audit = stats.get("combat_set_audit") or {
        "checked_heroes": 0,
        "pure_mule_exempt_count": 0,
        "set_violations": [],
        "role_inversions": [],
        "usable_blessing_unfilled": [],
    }
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "title": resolved_title,
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rule_version": ge.RULE_VERSION,
        "summary": {
            "total_heroes": len(hero_cards),
            "changed_heroes": stats["changed_hero_count"],
            "unchanged_heroes": len(hero_cards) - stats["changed_hero_count"],
            "total_slot_changes": stats["total_slot_changes"],
            "p0_count": len(audit["p0"]),
            "p1_count": len(audit["p1"]),
            "p2_count": len(audit["p2"]),
            "audit_ok": audit["ok"],
            "verdict": audit["verdict"],
            "checks_executed": audit.get("checks_executed", 15),
            "pve_protected_count": stats["pve_protected_count"],
            "pve_protected_intact": pve_intact,
            "global_zero_conflicts": stats["global_conflict_count"] == 0,
            "storage_zero_violations": stats.get("storage_violation_count", 0) == 0,
            "unused_godroll_count": stats["unused_godroll_count"],
            "mod_gem_approved_count": len(stats["mod_gem_approved"]),
            "mod_gem_blocked_count": len(stats["mod_gem_blocked"]),
            "check15_checked_heroes": combat_set_audit.get("checked_heroes", 0),
            "check15_pure_mule_exempt_count": combat_set_audit.get("pure_mule_exempt_count", 0),
            "check15_set_violation_count": len(combat_set_audit.get("set_violations") or ()),
            "check15_role_inversion_count": len(combat_set_audit.get("role_inversions") or ()),
            "check15_usable_unfilled_count": len(combat_set_audit.get("usable_blessing_unfilled") or ()),
        },
        "audit": {
            "ok": audit["ok"],
            "verdict": audit["verdict"],
            "p0_count": len(audit["p0"]),
            "p1_count": len(audit["p1"]),
            "p2_count": len(audit["p2"]),
            "checks_executed": audit.get("checks_executed", 15),
            "p0": audit["p0"],
            "p1": audit["p1"],
            "p2": audit["p2"],
        },
        "combat_set_audit": combat_set_audit,
        "waves": waves_list,
        "heroes": hero_cards,
        "unused_godrolls": stats["unused_godrolls"],
        "mod_gems": {
            "approved": stats["mod_gem_approved"],
            "blocked": stats["mod_gem_blocked"],
        },
    }


def _safe_json_for_script(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


_HTML_CSS = """
*{box-sizing:border-box}
html,body{
  margin:0;padding:0;
  background:var(--background,#ffffff);
  color:var(--foreground,#171717);
  font-family:var(--font-sans,system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif);
  font-size:14px;line-height:1.5;
}
.rg-root{display:flex;flex-direction:column;gap:14px}
.rg-header{
  display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:12px;
  padding:16px;background:var(--card,#f8fafc);color:var(--card-foreground,#171717);
  border:1px solid var(--border,#e2e8f0);border-radius:var(--radius,8px);
}
.rg-title{margin:0;font-size:18px;font-weight:700}
.rg-sub{margin:4px 0 0;font-size:12px;color:var(--muted-foreground,#64748b)}
.rg-badges{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.rg-badge{
  display:inline-flex;align-items:center;gap:4px;padding:3px 8px;font-size:12px;font-weight:600;
  border-radius:999px;border:1px solid var(--border,#e2e8f0);
  background:var(--secondary,#f1f5f9);color:var(--secondary-foreground,#0f172a);
}
.rg-ok{border-color:#16a34a;color:#15803d;background:color-mix(in srgb,#16a34a 12%,transparent)}
.rg-warn{border-color:#d97706;color:#b45309;background:color-mix(in srgb,#d97706 12%,transparent)}
.rg-err{border-color:var(--destructive,#dc2626);color:var(--destructive,#dc2626);
  background:color-mix(in srgb,#dc2626 12%,transparent)}
.rg-receipt-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.rg-btn{
  cursor:pointer;padding:6px 11px;font-size:12px;font-weight:600;
  border-radius:var(--radius,8px);border:1px solid var(--border,#e2e8f0);
  background:var(--secondary,#f1f5f9);color:var(--secondary-foreground,#0f172a);
}
.rg-btn:hover{background:var(--accent,#eff6ff);color:var(--accent-foreground,#1d4ed8)}
.rg-btn-primary{
  background:var(--primary,#2563eb);color:var(--primary-foreground,#ffffff);
  border-color:var(--primary,#2563eb);
}
.rg-btn-primary:hover{opacity:0.92}
.rg-kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px}
.rg-kpi{
  padding:12px 14px;background:var(--card,#f8fafc);color:var(--card-foreground,#171717);
  border:1px solid var(--border,#e2e8f0);border-radius:var(--radius,8px);
}
.rg-kpi-label{font-size:12px;color:var(--muted-foreground,#64748b)}
.rg-kpi-val{font-size:20px;font-weight:700;font-family:var(--font-mono,ui-monospace,monospace);margin-top:2px}
.rg-panel{
  padding:16px;background:var(--card,#f8fafc);color:var(--card-foreground,#171717);
  border:1px solid var(--border,#e2e8f0);border-radius:var(--radius,8px);
}
.rg-panel h2{margin:0 0 10px;font-size:15px}
.rg-finding{
  padding:8px 10px;margin-bottom:6px;border-radius:var(--radius,6px);font-size:13px;
  border-left:4px solid var(--border,#cbd5e1);background:var(--background,#ffffff);
}
.rg-finding-p0{border-left-color:var(--destructive,#dc2626)}
.rg-finding-p1{border-left-color:#d97706}
.rg-finding-p2{border-left-color:var(--chart-1,#2563eb)}
.rg-controls{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px}
.rg-tabs{display:flex;flex-wrap:wrap;gap:6px}
.rg-tab{
  cursor:pointer;padding:6px 12px;font-size:13px;font-weight:600;
  border-radius:var(--radius,8px);border:1px solid var(--border,#e2e8f0);
  background:var(--card,#f8fafc);color:var(--foreground,#171717);
}
.rg-tab:hover{background:var(--accent,#eff6ff);color:var(--accent-foreground,#1d4ed8)}
.rg-tab.active{
  background:var(--primary,#2563eb);color:var(--primary-foreground,#ffffff);
  border-color:var(--primary,#2563eb);
}
.rg-search-wrap{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.rg-input{
  padding:6px 10px;font-size:13px;min-width:210px;
  border-radius:var(--radius,8px);border:1px solid var(--input,#cbd5e1);
  background:var(--background,#ffffff);color:var(--foreground,#171717);
}
.rg-hero-list{display:flex;flex-direction:column;gap:14px}
.rg-card{
  padding:16px;background:var(--card,#f8fafc);color:var(--card-foreground,#171717);
  border:1px solid var(--border,#e2e8f0);border-radius:var(--radius,8px);
}
.rg-card-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}
.rg-hero-name{font-size:16px;font-weight:700}
.rg-hero-en{font-size:12px;color:var(--muted-foreground,#64748b);margin-left:6px}
.rg-actions{display:flex;flex-wrap:wrap;gap:6px}
.rg-act-btn{
  cursor:pointer;padding:5px 10px;font-size:12px;font-weight:600;
  border-radius:var(--radius,6px);border:1px solid var(--border,#cbd5e1);
  background:var(--background,#ffffff);color:var(--foreground,#171717);
}
.rg-act-btn:hover{background:var(--accent,#eff6ff);color:var(--accent-foreground,#1d4ed8)}
.rg-act-btn.sel-approve{background:#16a34a;color:#ffffff;border-color:#16a34a}
.rg-act-btn.sel-keep{background:#475569;color:#ffffff;border-color:#475569}
.rg-act-btn.sel-tweak{background:#d97706;color:#ffffff;border-color:#d97706}
.rg-note-box{margin-top:8px;display:none}
.rg-note-box.show{display:block}
.rg-rationale{
  padding:10px 12px;margin-bottom:12px;border-radius:var(--radius,6px);
  background:var(--background,#ffffff);border:1px solid var(--border,#e2e8f0);font-size:13px;
}
.rg-rationale div{margin:2px 0}
.rg-stat-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(108px,1fr));gap:8px;margin-bottom:12px}
.rg-stat{
  padding:8px;border-radius:var(--radius,6px);
  background:var(--background,#ffffff);border:1px solid var(--border,#e2e8f0);
}
.rg-stat-k{font-size:11px;color:var(--muted-foreground,#64748b)}
.rg-stat-v{font-size:14px;font-weight:700;font-family:var(--font-mono,ui-monospace,monospace)}
.rg-stat-d{font-size:11px;font-family:var(--font-mono,ui-monospace,monospace)}
.rg-pos{color:#15803d}
.rg-neg{color:var(--destructive,#dc2626)}
.rg-zero{color:var(--muted-foreground,#64748b)}
.rg-table-wrap{overflow-x:auto}
table.rg-tbl{width:100%;border-collapse:collapse;font-size:12px}
table.rg-tbl th,table.rg-tbl td{
  text-align:left;padding:7px 8px;border-bottom:1px solid var(--border,#e2e8f0);vertical-align:top;
}
table.rg-tbl th{
  font-weight:600;color:var(--muted-foreground,#64748b);background:var(--secondary,#f1f5f9);
}
.rg-row-chg td{background:color-mix(in srgb,var(--chart-1,#2563eb) 6%,transparent)}
.rg-mono{font-family:var(--font-mono,ui-monospace,monospace)}
.rg-receipt-area{
  width:100%;min-height:110px;margin-top:8px;padding:8px;font-size:12px;
  font-family:var(--font-mono,ui-monospace,monospace);
  border:1px solid var(--input,#cbd5e1);border-radius:var(--radius,6px);
  background:var(--background,#ffffff);color:var(--foreground,#171717);
}
.rg-hidden{display:none}
"""

_HTML_JS = """
(function(){
  const rawEl = document.getElementById("regear-data");
  const DATA = rawEl ? JSON.parse(rawEl.textContent || "{}") : {};
  const heroes = DATA.heroes || [];
  const state = {
    tab: "all",
    query: "",
    changedOnly: false,
    decisions: {},
    notes: {}
  };
  heroes.forEach(function(h){
    const rec = h.recommended_action === "keep" ? "keep" : (h.recommended_action === "tweak" ? "tweak" : "approve");
    state.decisions[h.id] = h.changed_slots > 0 ? rec : "keep";
    state.notes[h.id] = "";
  });

  function esc(v){
    return String(v == null ? "" : v)
      .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
      .replace(/"/g,"&quot;").replace(/'/g,"&#39;");
  }
  function fmtStat(k, v){
    const n = Number(v || 0);
    const pct = (k === "cr" || k === "cd" || k === "eff" || k === "res") ? "%" : "";
    return Math.round(n) + pct;
  }
  function fmtDelta(k, d){
    const n = Math.round(Number(d || 0));
    const pct = (k === "cr" || k === "cd" || k === "eff" || k === "res") ? "%" : "";
    if(n > 0) return '<span class="rg-stat-d rg-pos">+' + n + pct + '</span>';
    if(n < 0) return '<span class="rg-stat-d rg-neg">' + n + pct + '</span>';
    return '<span class="rg-stat-d rg-zero">±0' + pct + '</span>';
  }
  function fmtGear(g){
    if(!g) return '<span class="rg-zero">空</span>';
    const subs = (g.substats_zh || []).map(esc).join(" / ");
    return '<div><strong>' + esc(g.set_zh) + '</strong> Lv' + esc(g.effective_level) + ' +' + esc(g.enhance)
      + ' · ' + esc(g.main_zh) + ' <span class="rg-mono">(GS ' + esc(g.gs) + ' / ES ' + esc(g.es) + ')</span></div>'
      + '<div class="rg-sub">' + subs + '</div>';
  }
  function updateReceiptCounts(){
    let a = 0, k = 0, t = 0;
    heroes.forEach(function(h){
      const d = state.decisions[h.id] || "approve";
      if(d === "approve") a += 1;
      else if(d === "keep") k += 1;
      else t += 1;
    });
    const el = document.getElementById("rg-receipt-counts");
    if(el){
      el.textContent = "✓ 批准 " + a + " · 🔒 留原装 " + k + " · ✎ 微调 " + t;
    }
  }
  function buildReceiptText(){
    const lines = ["【配装审核回执】" + (DATA.title || "")];
    const groups = {approve: [], keep: [], tweak: []};
    heroes.forEach(function(h){
      const d = state.decisions[h.id] || "approve";
      const note = (state.notes[h.id] || "").trim();
      const label = h.name_zh + "（" + h.wave_label + "，换" + h.changed_slots + "件）" + (note ? "：" + note : "");
      (groups[d] || groups.approve).push(label);
    });
    lines.push("✓ 批准换装(" + groups.approve.length + ")：" + (groups.approve.join("、") || "无"));
    lines.push("🔒 留原装(" + groups.keep.length + ")：" + (groups.keep.join("、") || "无"));
    lines.push("✎ 需微调(" + groups.tweak.length + ")：" + (groups.tweak.join("；") || "无"));
    return lines.join("\\n");
  }
  function renderHeroes(){
    const box = document.getElementById("rg-hero-list");
    if(!box) return;
    const q = state.query.trim().toLowerCase();
    const list = heroes.filter(function(h){
      if(state.tab !== "all" && h.wave_key !== state.tab) return false;
      if(state.changedOnly && h.changed_slots === 0) return false;
      if(!q) return true;
      const hay = [
        h.name_zh, h.name, h.wave_label, h.tier, h.role, h.rationale, h.tradeoffs,
        (h.sets_after || []).join(" ")
      ].join(" ").toLowerCase();
      return hay.indexOf(q) !== -1;
    });
    if(!list.length){
      box.innerHTML = '<div class="rg-panel">当前筛选条件下无匹配角色。</div>';
      return;
    }
    const statOrder = [
      ["atk","攻击"],["hp","生命"],["def","防御"],["spd","速度"],
      ["cr","暴击率"],["cd","暴击伤害"],["eff","效果命中"],["res","效果抗性"],
      ["ehp","EHP"],["gs","装分GS"]
    ];
    box.innerHTML = list.map(function(h){
      const dec = state.decisions[h.id] || "approve";
      const badges = [
        '<span class="rg-badge">' + esc(h.wave_label) + '</span>',
        h.tier ? '<span class="rg-badge">' + esc(h.tier) + '</span>' : '',
        h.role ? '<span class="rg-badge">' + esc(h.role) + '</span>' : '',
        h.is_pve_protected ? '<span class="rg-badge rg-ok">PvE 保护</span>' : '',
        '<span class="rg-badge ' + (h.changed_slots > 0 ? 'rg-warn' : 'rg-ok') + '">'
          + (h.changed_slots > 0 ? ('换 ' + h.changed_slots + '/6 件') : '原装不动') + '</span>'
      ].filter(Boolean).join("");
      const heroFindings = (h.findings || []).map(function(f){
        const cls = f.severity === "P0" ? "rg-finding-p0" : (f.severity === "P1" ? "rg-finding-p1" : "rg-finding-p2");
        return '<div class="rg-finding ' + cls + '"><strong>[' + esc(f.severity) + ']</strong> ' + esc(f.message) + '</div>';
      }).join("");
      const statsHtml = statOrder.map(function(pair){
        const k = pair[0], lbl = pair[1];
        const bv = (h.stats_before || {})[k] || 0;
        const av = (h.stats_after || {})[k] || 0;
        const dv = (h.stats_delta || {})[k] || 0;
        return '<div class="rg-stat"><div class="rg-stat-k">' + esc(lbl) + '</div>'
          + '<div class="rg-stat-v">' + esc(fmtStat(k, av)) + '</div>'
          + '<div class="rg-sub">' + esc(fmtStat(k, bv)) + ' → ' + fmtDelta(k, dv) + '</div></div>';
      }).join("");
      const rowsHtml = (h.slots || []).map(function(s){
        return '<tr class="' + (s.changed ? 'rg-row-chg' : '') + '">'
          + '<td><strong>' + esc(s.slot_zh) + '</strong></td>'
          + '<td><span class="rg-badge">' + esc(s.source_label) + '</span></td>'
          + '<td>' + fmtGear(s.after) + '</td>'
          + '<td>' + fmtGear(s.before) + '</td></tr>';
      }).join("");
      const noteVal = state.notes[h.id] || "";
      return '<section class="rg-card" data-hid="' + esc(h.id) + '">'
        + '<div class="rg-card-head">'
        + '<div><span class="rg-hero-name">' + esc(h.name_zh) + '</span>'
        + '<span class="rg-hero-en">' + esc(h.name) + '</span>'
        + '<div class="rg-badges">' + badges
        + ((h.sets_after || []).length ? '<span class="rg-badge">套装：' + esc(h.sets_after.join(" + ")) + '</span>' : '')
        + '</div></div>'
        + '<div class="rg-actions">'
        + '<button type="button" class="rg-act-btn ' + (dec === "approve" ? "sel-approve" : "") + '" data-act="approve" data-hid="' + esc(h.id) + '">✓ 批准换装</button>'
        + '<button type="button" class="rg-act-btn ' + (dec === "keep" ? "sel-keep" : "") + '" data-act="keep" data-hid="' + esc(h.id) + '">🔒 留原装</button>'
        + '<button type="button" class="rg-act-btn ' + (dec === "tweak" ? "sel-tweak" : "") + '" data-act="tweak" data-hid="' + esc(h.id) + '">✎ 需微调</button>'
        + '</div></div>'
        + '<div class="rg-note-box ' + (dec === "tweak" ? "show" : "") + '">'
        + '<input class="rg-input" style="width:100%" placeholder="填写微调要求（写入审批回执）" data-note-hid="' + esc(h.id) + '" value="' + esc(noteVal) + '" />'
        + '</div>'
        + heroFindings
        + '<div class="rg-rationale">'
        + '<div><strong>配装思路：</strong>' + esc(h.rationale || "未填写专项说明（按默认定位对比面板）") + '</div>'
        + (h.tradeoffs ? '<div><strong>属性取舍：</strong>' + esc(h.tradeoffs) + '</div>' : '')
        + (h.verify_notes ? '<div><strong>核对提示：</strong>' + esc(h.verify_notes) + '</div>' : '')
        + '</div>'
        + '<div class="rg-stat-grid">' + statsHtml + '</div>'
        + '<div class="rg-table-wrap"><table class="rg-tbl"><thead><tr>'
        + '<th>部位</th><th>来源</th><th>改后新装（套装/Lv/主属/四词条/GS·ES）</th><th>改前原装对照</th>'
        + '</tr></thead><tbody>' + rowsHtml + '</tbody></table></div></section>';
    }).join("");
  }

  function switchView(tabKey){
    state.tab = tabKey;
    document.querySelectorAll(".rg-tab").forEach(function(btn){
      btn.classList.toggle("active", btn.getAttribute("data-tab") === tabKey);
    });
    const heroWrap = document.getElementById("rg-heroes-section");
    const modWrap = document.getElementById("rg-mod-section");
    const unusedWrap = document.getElementById("rg-unused-section");
    if(tabKey === "__mod__"){
      heroWrap.classList.add("rg-hidden");
      modWrap.classList.remove("rg-hidden");
      unusedWrap.classList.add("rg-hidden");
    } else if(tabKey === "__unused__"){
      heroWrap.classList.add("rg-hidden");
      modWrap.classList.add("rg-hidden");
      unusedWrap.classList.remove("rg-hidden");
    } else {
      heroWrap.classList.remove("rg-hidden");
      modWrap.classList.add("rg-hidden");
      unusedWrap.classList.add("rg-hidden");
      renderHeroes();
    }
  }

  document.addEventListener("click", function(ev){
    const tabBtn = ev.target.closest(".rg-tab");
    if(tabBtn){
      switchView(tabBtn.getAttribute("data-tab") || "all");
      return;
    }
    const actBtn = ev.target.closest(".rg-act-btn");
    if(actBtn){
      const hid = actBtn.getAttribute("data-hid");
      const act = actBtn.getAttribute("data-act");
      if(hid && act){
        state.decisions[hid] = act;
        updateReceiptCounts();
        renderHeroes();
      }
      return;
    }
    if(ev.target && ev.target.id === "rg-copy-receipt"){
      const txt = buildReceiptText();
      const box = document.getElementById("rg-receipt-panel");
      const area = document.getElementById("rg-receipt-area");
      if(area) area.value = txt;
      if(box) box.classList.remove("rg-hidden");
      if(navigator.clipboard && navigator.clipboard.writeText){
        navigator.clipboard.writeText(txt).then(function(){
          ev.target.textContent = "已复制回执 ✓";
          setTimeout(function(){ ev.target.textContent = "复制审批回执"; }, 1800);
        }).catch(function(){});
      }
    }
  });

  document.addEventListener("input", function(ev){
    if(ev.target && ev.target.id === "rg-search"){
      state.query = ev.target.value || "";
      renderHeroes();
      return;
    }
    const hid = ev.target && ev.target.getAttribute && ev.target.getAttribute("data-note-hid");
    if(hid){
      state.notes[hid] = ev.target.value || "";
    }
  });
  document.addEventListener("change", function(ev){
    if(ev.target && ev.target.id === "rg-changed-only"){
      state.changedOnly = Boolean(ev.target.checked);
      renderHeroes();
    }
  });

  updateReceiptCounts();
  renderHeroes();
})();
"""


def _render_findings_html(audit: dict[str, Any]) -> str:
    items: list[str] = []
    for sev, cls in (("p0", "rg-finding-p0"), ("p1", "rg-finding-p1"), ("p2", "rg-finding-p2")):
        for fd in audit.get(sev) or ():
            label = html.escape(str(fd.get("severity") or sev.upper()), quote=True)
            code = html.escape(str(fd.get("code") or ""), quote=True)
            msg = html.escape(str(fd.get("message") or ""), quote=True)
            items.append(f'<div class="rg-finding {cls}"><strong>[{label} · {code}]</strong> {msg}</div>')
    if not items:
        return '<div class="rg-finding">全部 15 项确定性机械硬门禁均零告警（verdict=PASS，P0=0 / P1=0 / P2=0）。</div>'
    return "\n".join(items)


def _render_check15_html(combat_set_audit: dict[str, Any] | None) -> str:
    ca = combat_set_audit or {}
    checked = int(ca.get("checked_heroes") or 0)
    exempt = int(ca.get("pure_mule_exempt_count") or 0)
    set_viols = list(ca.get("set_violations") or ())
    role_invs = list(ca.get("role_inversions") or ())
    unfilled = list(ca.get("usable_blessing_unfilled") or ())
    header = (
        f'<p class="rg-sub">Check #15 实用角色禁无套装散件与定位自洽守卫：'
        f'已核验 <strong>{checked}</strong> 名 6 件实用角色，纯仓管白名单豁免 <strong>{exempt}</strong> 名，'
        f'散件违例 <strong>{len(set_viols)}</strong>，定位倒挂 <strong>{len(role_invs)}</strong>，'
        f'实用祝福未凑出 4+2 <strong>{len(unfilled)}</strong>。</p>'
    )
    rows: list[str] = []
    for item in set_viols:
        sets_txt = " + ".join(item.get("active_sets") or ()) or "无激活套装"
        rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(item.get('hero_zh') or item.get('hero') or ''), quote=True)}</strong></td>"
            '<td><span class="rg-badge rg-err">P0 套装不完整</span></td>'
            f"<td class=\"rg-mono\">{html.escape(str(item.get('set_pattern') or ''), quote=True)} ({html.escape(sets_txt, quote=True)})</td>"
            f"<td>{html.escape(str(item.get('message') or ''), quote=True)}</td>"
            "</tr>"
        )
    for item in role_invs:
        stat_txt = f"角色={item.get('combat_role', '')} | +{item.get('atk_pct', 0):.0f}%攻 / +{item.get('hp_pct', 0):.0f}%血"
        rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(item.get('hero_zh') or item.get('hero') or ''), quote=True)}</strong></td>"
            '<td><span class="rg-badge rg-warn">P1 定位倒挂</span></td>'
            f"<td class=\"rg-mono\">{html.escape(stat_txt, quote=True)}</td>"
            f"<td>{html.escape(str(item.get('message') or ''), quote=True)}</td>"
            "</tr>"
        )
    for item in unfilled:
        rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(item.get('hero_zh') or item.get('hero') or ''), quote=True)}</strong></td>"
            '<td><span class="rg-badge rg-warn">P1 未静默降级</span></td>'
            f"<td class=\"rg-mono\">{html.escape(str(item.get('constellation') or '-'), quote=True)}</td>"
            f"<td>{html.escape(str(item.get('message') or ''), quote=True)}</td>"
            "</tr>"
        )
    if not rows:
        return header
    return (
        header
        + '<div class="rg-table-wrap"><table class="rg-tbl"><thead><tr>'
        + "<th>受影响角色</th><th>门禁分类</th><th>现状指标</th><th>明细说明</th>"
        + f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _render_mod_gems_html(mod_gems: dict[str, list[dict[str, Any]]]) -> str:
    approved = mod_gems.get("approved") or []
    blocked = mod_gems.get("blocked") or []
    app_rows = []
    for m in approved:
        rng = m.get("expected_range")
        rng_txt = f"{rng[0]}–{rng[1]}" if isinstance(rng, (list, tuple)) and len(rng) == 2 else "-"
        app_rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(m.get('hero_zh') or ''), quote=True)}</strong></td>"
            f"<td>{html.escape(str(m.get('set_zh') or ''), quote=True)} {html.escape(str(m.get('slot_zh') or ''), quote=True)}</td>"
            f"<td>{html.escape(str(m.get('source_stat_zh') or ''), quote=True)} → "
            f"<strong>{html.escape(str(m.get('target_stat_zh') or ''), quote=True)}</strong></td>"
            f"<td class=\"rg-mono\">{html.escape(rng_txt, quote=True)}</td>"
            f"<td class=\"rg-mono\">+{_safe_float(m.get('effective_gs_gain')):0.1f}</td>"
            f"<td class=\"rg-mono\">{_safe_float(m.get('net_total_gs_delta')):+0.1f}</td>"
            "</tr>"
        )
    blk_rows = []
    for b in blocked:
        blk_rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(b.get('hero_zh') or ''), quote=True)}</strong></td>"
            f"<td>{html.escape(','.join(b.get('role_tags') or ()), quote=True) or '-'}</td>"
            f"<td>{html.escape(str(b.get('set_zh') or ''), quote=True)} {html.escape(str(b.get('slot_zh') or ''), quote=True)}</td>"
            f"<td>{html.escape(str(b.get('source_stat_zh') or ''), quote=True)} → "
            f"{html.escape(str(b.get('target_stat_zh') or ''), quote=True)}</td>"
            f"<td><span class=\"rg-badge rg-err\">{html.escape(str(b.get('reason_zh') or ''), quote=True)}</span></td>"
            "</tr>"
        )
    app_body = "\n".join(app_rows) or '<tr><td colspan="6">当前无通过定位过滤的 Step 6 变换石候选。</td></tr>'
    blk_body = "\n".join(blk_rows) or '<tr><td colspan="5">当前无被拦截的变换石错配项。</td></tr>'
    return (
        '<div class="rg-panel"><h2>Step 6 变换石精修候选（经定位契合 + 零负 GS + 禁洗速过滤）</h2>'
        '<p class="rg-sub">实机消耗前必须实屏核对库存并严守 min_reserve 底线（默认留 2 颗、速度留 3 颗）。</p>'
        '<div class="rg-table-wrap"><table class="rg-tbl"><thead><tr>'
        "<th>角色</th><th>套装/部位</th><th>词条替换</th><th>预期区间</th><th>有效GS增益</th><th>净总GS变化</th>"
        f"</tr></thead><tbody>{app_body}</tbody></table></div></div>"
        '<div class="rg-panel" style="margin-top:12px"><h2>已拦截的变换石错配建议</h2>'
        '<div class="rg-table-wrap"><table class="rg-tbl"><thead><tr>'
        "<th>角色</th><th>识别定位</th><th>套装/部位</th><th>被拦截提案</th><th>拦截原因</th>"
        f"</tr></thead><tbody>{blk_body}</tbody></table></div></div>"
    )


def _render_unused_godrolls_html(godrolls: list[dict[str, Any]]) -> str:
    rows = []
    for g in godrolls:
        subs = html.escape(" / ".join(g.get("substats_zh") or ()), quote=True)
        loc = "保管箱" if g.get("storage") else "背包"
        rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(g.get('set_zh') or ''), quote=True)}</strong></td>"
            f"<td>{html.escape(str(g.get('gear_zh') or ''), quote=True)}</td>"
            f"<td class=\"rg-mono\">Lv{g.get('effective_level')} +{g.get('enhance')}</td>"
            f"<td>{html.escape(str(g.get('main_zh') or ''), quote=True)}</td>"
            f"<td>{subs}</td>"
            f"<td class=\"rg-mono\"><strong>{g.get('gs')}</strong> / {g.get('es')}</td>"
            f"<td>{loc}</td>"
            "</tr>"
        )
    body = "\n".join(rows) or '<tr><td colspan="7">当前无 GS≥74 高分闲置极品。</td></tr>'
    return (
        '<div class="rg-panel"><h2>高分闲置极品未使用清单（GS ≥ 74）</h2>'
        '<div class="rg-table-wrap"><table class="rg-tbl"><thead><tr>'
        "<th>套装</th><th>部位</th><th>等级/强化</th><th>主属性</th><th>四副词条</th><th>GS / ES</th><th>位置</th>"
        f"</tr></thead><tbody>{body}</tbody></table></div></div>"
    )


def render_regear_html(report_data: dict[str, Any], *, title: str = "") -> str:
    """渲染单文件自包含、Orca 内联与浏览器双兼容的交互式配装审核 HTML 报告。"""
    doc_title = title.strip() if title and title.strip() else str(report_data.get("title") or DEFAULT_REPORT_TITLE)
    esc_title = html.escape(doc_title, quote=True)
    summary = report_data.get("summary") or {}
    audit = report_data.get("audit") or {}

    gate_ok = bool(summary.get("audit_ok", False))
    gate_badge = (
        '<span class="rg-badge rg-ok">预审门禁 PASS（P0=0 / P1=0）</span>'
        if gate_ok
        else f'<span class="rg-badge rg-err">预审阻断（P0={summary.get("p0_count", 0)} / P1={summary.get("p1_count", 0)}）</span>'
    )
    conflict_badge = (
        '<span class="rg-badge rg-ok">全局 0 装备冲突</span>'
        if summary.get("global_zero_conflicts", False)
        else '<span class="rg-badge rg-err">存在装备冲突</span>'
    )
    pve_badge = (
        f'<span class="rg-badge rg-ok">PvE 保护 {summary.get("pve_protected_count", 0)} 人 0 改动</span>'
        if summary.get("pve_protected_intact", False)
        else '<span class="rg-badge rg-err">PvE 保护被触碰</span>'
    )
    c15_total_issues = (
        int(summary.get("check15_set_violation_count") or 0)
        + int(summary.get("check15_role_inversion_count") or 0)
        + int(summary.get("check15_usable_unfilled_count") or 0)
    )
    c15_badge = (
        '<span class="rg-badge rg-ok">Check #15 实用套装/定位 PASS</span>'
        if c15_total_issues == 0
        else f'<span class="rg-badge rg-err">Check #15 实用套装/定位告警 {c15_total_issues} 项</span>'
    )

    tabs_html_parts: list[str] = []
    for idx, w in enumerate(report_data.get("waves") or ()):
        active_cls = " active" if idx == 0 else ""
        wkey = html.escape(str(w.get("key") or "all"), quote=True)
        wlbl = html.escape(str(w.get("label") or ""), quote=True)
        wcnt = int(w.get("count") or 0)
        tabs_html_parts.append(
            f'<button type="button" class="rg-tab{active_cls}" data-tab="{wkey}">{wlbl} ({wcnt})</button>'
        )
    mod_cnt = int(summary.get("mod_gem_approved_count") or 0)
    blk_cnt = int(summary.get("mod_gem_blocked_count") or 0)
    unused_cnt = int(summary.get("unused_godroll_count") or 0)
    tabs_html_parts.append(
        f'<button type="button" class="rg-tab" data-tab="__mod__">Step 6 变换石精修 ({mod_cnt}合格/{blk_cnt}拦截)</button>'
    )
    tabs_html_parts.append(
        f'<button type="button" class="rg-tab" data-tab="__unused__">高分闲置极品 ({unused_cnt})</button>'
    )

    data_for_client = {
        "title": doc_title,
        "heroes": report_data.get("heroes") or [],
    }
    embedded_json = _safe_json_for_script(data_for_client)

    meta_line = (
        f"生成时间：{html.escape(str(report_data.get('generated_at') or ''), quote=True)} · "
        f"规则版本：{html.escape(str(report_data.get('rule_version') or ge.RULE_VERSION), quote=True)} · "
        "严禁未经逐角色确认先在游戏内拆穿装或消耗变换石"
    )

    html_doc = (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8" />\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1" />\n'
        f"<title>{esc_title}</title>\n"
        f"<style>{_HTML_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div class="rg-root">\n'
        '  <header class="rg-header">\n'
        "    <div>\n"
        f'      <h1 class="rg-title">{esc_title}</h1>\n'
        f'      <p class="rg-sub">{meta_line}</p>\n'
        '      <div class="rg-badges">\n'
        f"        {gate_badge}\n"
        f"        {conflict_badge}\n"
        f"        {pve_badge}\n"
        f"        {c15_badge}\n"
        '        <span class="rg-badge">Step 6 变换石后置</span>\n'
        "      </div>\n"
        "    </div>\n"
        '    <div class="rg-receipt-bar">\n'
        '      <span id="rg-receipt-counts" class="rg-badge">✓ 批准 0 · 🔒 留原装 0 · ✎ 微调 0</span>\n'
        '      <button type="button" id="rg-copy-receipt" class="rg-btn rg-btn-primary">复制审批回执</button>\n'
        "    </div>\n"
        "  </header>\n"
        '  <section id="rg-receipt-panel" class="rg-panel rg-hidden">\n'
        "    <h2>审批回执文本（可直接回复确认）</h2>\n"
        '    <textarea id="rg-receipt-area" class="rg-receipt-area" readonly></textarea>\n'
        "  </section>\n"
        '  <section class="rg-kpi-grid">\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">涉及换装角色</div><div class="rg-kpi-val">{summary.get("changed_heroes", 0)} / {summary.get("total_heroes", 0)}</div></div>\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">总更换装备件数</div><div class="rg-kpi-val">{summary.get("total_slot_changes", 0)}</div></div>\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">P0 / P1 / P2 发现</div><div class="rg-kpi-val">{summary.get("p0_count", 0)} / {summary.get("p1_count", 0)} / {summary.get("p2_count", 0)}</div></div>\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">GS≥74 闲置极品</div><div class="rg-kpi-val">{unused_cnt}</div></div>\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">Step 6 合格变换石</div><div class="rg-kpi-val">{mod_cnt}</div></div>\n'
        f'    <div class="rg-kpi"><div class="rg-kpi-label">拦截错配变换石</div><div class="rg-kpi-val">{blk_cnt}</div></div>\n'
        "  </section>\n"
        '  <section class="rg-panel">\n'
        "    <h2>15 项确定性机械预审摘要（P0/P1 必收敛并经独立只读子代理复审通过）</h2>\n"
        f"    {_render_check15_html(report_data.get('combat_set_audit'))}\n"
        f"    {_render_findings_html(audit)}\n"
        "  </section>\n"
        '  <section class="rg-controls">\n'
        f'    <div class="rg-tabs">{"".join(tabs_html_parts)}</div>\n'
        '    <div class="rg-search-wrap">\n'
        '      <input id="rg-search" class="rg-input" type="search" placeholder="搜索角色名 / 套装 / 思路..." />\n'
        '      <label><input id="rg-changed-only" type="checkbox" /> 仅看有改动角色</label>\n'
        "    </div>\n"
        "  </section>\n"
        '  <main id="rg-heroes-section"><div id="rg-hero-list" class="rg-hero-list"></div></main>\n'
        f'  <section id="rg-mod-section" class="rg-hidden">{_render_mod_gems_html(report_data.get("mod_gems") or {})}</section>\n'
        f'  <section id="rg-unused-section" class="rg-hidden">{_render_unused_godrolls_html(report_data.get("unused_godrolls") or [])}</section>\n'
        "</div>\n"
        f'<script id="regear-data" type="application/json">{embedded_json}</script>\n'
        f"<script>{_HTML_JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )
    return html_doc


def _load_json_file(path: str, label: str) -> Any:
    resolved = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(resolved):
        raise FileNotFoundError(f"未找到 {label} JSON 文件：{resolved}")
    with open(resolved, encoding="utf-8") as fh:
        return json.load(fh)


def _parse_list_or_json_arg(raw_arg: str, label: str = "list") -> list[str] | None:
    text = str(raw_arg or "").strip()
    if not text:
        return None
    if os.path.isfile(text):
        loaded = _load_json_file(text, label)
        if isinstance(loaded, list):
            return [str(x).strip() for x in loaded if str(x).strip()]
    return [part.strip() for part in text.split(",") if part.strip()]


def _parse_pve_protected_arg(raw_arg: str) -> list[str] | None:
    return _parse_list_or_json_arg(raw_arg, "pve-protected")


def _parse_exempt_arg(raw_arg: str) -> list[str] | dict[str, Any] | None:
    text = str(raw_arg or "").strip()
    if not text:
        return None
    if os.path.isfile(text):
        loaded = _load_json_file(text, "exempt-heroes")
        if isinstance(loaded, (list, dict)):
            return loaded
    return [part.strip() for part in text.split(",") if part.strip()]


def _write_text_file(path: str, content: str) -> str:
    resolved = os.path.abspath(os.path.expanduser(path))
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(resolved, "w", encoding="utf-8") as fh:
        fh.write(content)
    return resolved


def run_regear_report(args: Any) -> int:
    """e7_cli.py regear-report CLI 入口（支持 15 项确定性硬门禁与 --strict-exit）。"""
    ge._ensure_utf8_stdout()
    base_path = str(getattr(args, "base", "") or os.environ.get("E7_EXPORT_JSON", "")).strip()
    plan_path = str(getattr(args, "plan", "") or "").strip()
    if not base_path or not plan_path:
        print("错误：必须提供 --base 与 --plan 两个配装 JSON 路径。", file=sys.stderr)
        return 2

    try:
        base_data = _load_json_file(base_path, "base")
        plan_data = _load_json_file(plan_path, "plan")
        raw_path = str(getattr(args, "raw", "") or "").strip()
        raw_data = _load_json_file(raw_path, "raw") if raw_path else None
        rat_path = str(getattr(args, "rationales", "") or "").strip()
        rationales = _load_json_file(rat_path, "rationales") if rat_path else None
        pve_protected = _parse_pve_protected_arg(getattr(args, "pve_protected", ""))
        protected_heroes = _parse_list_or_json_arg(getattr(args, "protected_heroes", ""), "protected-heroes")
        protected_item_ids = _parse_list_or_json_arg(getattr(args, "protected_item_ids", ""), "protected-item-ids")
        pure_bag_heroes = _parse_list_or_json_arg(getattr(args, "pure_bag_heroes", ""), "pure-bag-heroes")
        pure_bag_max_gs = _safe_float(getattr(args, "pure_bag_max_gs", DEFAULT_PURE_BAG_MAX_GS), DEFAULT_PURE_BAG_MAX_GS)
        pure_mule_heroes = _parse_list_or_json_arg(getattr(args, "pure_mule_heroes", ""), "pure-mule-heroes")
        allow_222 = bool(getattr(args, "allow_222", False))
        require_4_plus_2 = bool(getattr(args, "require_4_plus_2", False))
        const_path = str(getattr(args, "constellations_json", "") or "").strip()
        constellations_data = _load_json_file(const_path, "constellations") if const_path else None
        hd_path = str(getattr(args, "herodata", "") or "").strip()
        herodata = _load_json_file(hd_path, "herodata") if hd_path else None
        bless_path = str(getattr(args, "blessing_json", "") or "").strip()
        blessing_data = _load_json_file(bless_path, "blessing") if bless_path else None
        exempt_heroes = _parse_exempt_arg(getattr(args, "exempt_heroes", ""))
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    title = str(getattr(args, "title", "") or "").strip()
    fribbels_dir = str(getattr(args, "fribbels_dir", "") or "").strip() or None

    report_data = build_regear_report_data(
        base_data,
        plan_data,
        raw_data=raw_data,
        rationales=rationales,
        pve_protected=pve_protected,
        fribbels_dir=fribbels_dir,
        title=title,
        protected_heroes=protected_heroes,
        protected_item_ids=protected_item_ids,
        pure_bag_heroes=pure_bag_heroes,
        pure_bag_max_gs=pure_bag_max_gs,
        constellations_data=constellations_data,
        herodata=herodata,
        blessing_data=blessing_data,
        exempt_heroes=exempt_heroes,
        pure_mule_heroes=pure_mule_heroes,
        allow_222=allow_222,
        require_4_plus_2=require_4_plus_2,
    )

    out_audit_path = str(getattr(args, "out_audit_json", "") or "").strip()
    written_audit = ""
    if out_audit_path:
        written_audit = _write_text_file(
            out_audit_path,
            json.dumps(
                report_data["audit"]
                | {
                    "summary": report_data["summary"],
                    "combat_set_audit": report_data.get("combat_set_audit"),
                },
                ensure_ascii=False,
                indent=2,
            ),
        )

    out_html_path = str(getattr(args, "out_html", "") or "").strip()
    written_html = ""
    html_bytes = 0
    if out_html_path:
        html_doc = render_regear_html(report_data, title=title)
        html_bytes = len(html_doc.encode("utf-8"))
        written_html = _write_text_file(out_html_path, html_doc)

    summary_out = {
        "ok": report_data["audit"]["ok"],
        "verdict": report_data["audit"]["verdict"],
        "p0_count": report_data["audit"]["p0_count"],
        "p1_count": report_data["audit"]["p1_count"],
        "p2_count": report_data["audit"]["p2_count"],
        "summary": report_data["summary"],
        "combat_set_audit": report_data.get("combat_set_audit"),
        "out_html": written_html,
        "html_bytes": html_bytes,
        "out_audit_json": written_audit,
    }
    if getattr(args, "json_out", False):
        print(json.dumps(summary_out, ensure_ascii=False, indent=2))
    else:
        s = report_data["summary"]
        print(
            f"[regear-report] 15项机械预审={s['verdict']} | "
            f"换装角色={s['changed_heroes']}/{s['total_heroes']} | "
            f"换件={s['total_slot_changes']} | "
            f"P0={s['p0_count']} P1={s['p1_count']} P2={s['p2_count']} | "
            f"Check#15(散件/倒挂/未填)={s['check15_set_violation_count']}/"
            f"{s['check15_role_inversion_count']}/{s['check15_usable_unfilled_count']} | "
            f"闲置极品={s['unused_godroll_count']} | "
            f"变换石={s['mod_gem_approved_count']}合格/{s['mod_gem_blocked_count']}拦截"
        )
        ca = report_data.get("combat_set_audit") or {}
        for item in ca.get("set_violations") or ():
            print(f"  [Check#15 P0 散件] {item.get('message', '')}")
        for item in ca.get("role_inversions") or ():
            print(f"  [Check#15 P1 倒挂] {item.get('message', '')}")
        for item in ca.get("usable_blessing_unfilled") or ():
            print(f"  [Check#15 P1 未填] {item.get('message', '')}")
        if written_audit:
            print(f"审计 JSON：{written_audit}")
        if written_html:
            print(f"审核 HTML：{written_html} ({html_bytes} bytes)")
    if getattr(args, "strict_exit", False) and not report_data["audit"]["ok"]:
        return 1
    return 0
