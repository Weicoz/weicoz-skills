#!/usr/bin/env python3
"""
《第七史诗》全简体中文账号体检、强化止损（+0/+3/+6/+9/+12）与 K1–K8 跨界角色保底引擎。
（红队 v2.1 通用自适应版：支持 AccountProfile 随账号成长动态校准、Lv90 重铸预估、锁字段保护与未知新套装兜底）
"""

from dataclasses import dataclass, field
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict

RULE_VERSION = "2.1"
GAME_BASELINE = "Origin-2026.12"
HERODATA_STALE_DAYS = 30

STAGE_ZH = {
    "early": "前中期",
    "mid_late": "中后期",
    "endgame": "大后期",
}

SET_ZH = {
    "SpeedSet": "速度套",
    "HealthSet": "生命套",
    "CriticalSet": "暴击套",
    "HitSet": "命中套",
    "DestructionSet": "毁灭套",
    "PenetrationSet": "穿透套",
    "CounterSet": "反击套",
    "AttackSet": "攻击套",
    "LifestealSet": "吸血套",
    "ResistSet": "抗性套",
    "InjurySet": "伤痕套",
    "TorrentSet": "激流套",
    "ImmunitySet": "免疫套",
    "DefenseSet": "防御套",
    "RageSet": "愤怒套",
    "ProtectionSet": "守护套",
    "RevengeSet": "复仇套",
    "UnitySet": "夹攻套",
    "ReversalSet": "逆转套",
    "RiposteSet": "反制套",
    "FervorSet": "全力套",
    "WeakeningSet": "弱化套",
    "WarfareSet": "开战套",
    "PursuitSet": "追击套",
}
GEAR_ZH = {
    "Weapon": "武器",
    "Helmet": "头盔",
    "Armor": "衣服",
    "Necklace": "项链",
    "Ring": "戒指",
    "Boots": "鞋子",
}
RANK_ZH = {"Epic": "红", "Heroic": "紫", "Rare": "蓝", "Good": "绿", "Normal": "白"}
STAT_ZH = {
    "AttackPercent": "攻击%",
    "HealthPercent": "生命%",
    "DefensePercent": "防御%",
    "Attack": "固定攻",
    "Health": "固定血",
    "Defense": "固定防",
    "Speed": "速度",
    "EffectResistancePercent": "效果抗性%",
    "CriticalHitChancePercent": "暴击率%",
    "CriticalHitDamagePercent": "暴击伤害%",
    "EffectivenessPercent": "效果命中%",
    "DualAttackChancePercent": "夹攻率%",
}

# 6 套扩展/新套装白名单（纳入规则识别与协同评估）
EXTENDED_SET_WHITELIST = {
    "FervorSet",      # 全力套
    "WeakeningSet",   # 弱化套
    "ReversalSet",    # 逆转套
    "RiposteSet",     # 反制套
    "RevengeSet",     # 复仇套
    "UnitySet",       # 夹攻套
}

# 强攻击向套装（配抗性%/命中%主属构成强冲突）
PURE_OFFENSE_SETS = {"AttackSet", "DestructionSet", "PenetrationSet", "FervorSet"}
# +0 放宽至 25 分的稀缺高价值套装（无全号统计时默认生效；若该套已成长为富余套 >=100 件则自动收紧）
RELAXED_PLUS0_SETS = {"ImmunitySet", "TorrentSet", "PenetrationSet"}
# --single 无全号库存统计时的默认稀缺套回退白名单
DEFAULT_SCARCE_SETS = (
    RELAXED_PLUS0_SETS
    | {"RageSet", "InjurySet", "ProtectionSet", "DefenseSet", "WarfareSet", "PursuitSet"}
    | EXTENDED_SET_WHITELIST
)
# 动态稀缺度分档阈值（按账号实盘总件数与套装×部位件数自适应切换）
SCARCE_SET_TOTAL_CUT = 30
SCARCE_SLOT_SET_CUT = 2
ABUNDANT_SET_TOTAL_CUT = 100

# 固定值副词条集合（速度不属于固定值废条）
FLAT_SUBS = {"Attack", "Health", "Defense"}
# 百分比主属集合
PERCENT_MAIN_STATS = {
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
}

# 同向协同词条簇（用于单固定值 85 红 3 条同向校验、85 紫装 +0 协同校验与无固值四不像拦截）
COHESIVE_STAT_CLUSTERS = (
    {"AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 纯输出
    {"HealthPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 血核双暴
    {"DefensePercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 防核双暴
    {"CriticalHitDamagePercent", "AttackPercent", "HealthPercent", "Speed"},  # 穿透爆伤满跳链（攻%/血%/速）
    {"DefensePercent", "HealthPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 血防双暴战士（防%穿透戒等）
    {"AttackPercent", "HealthPercent", "DefensePercent", "Speed"},  # 无暴攻肉
    {"AttackPercent", "HealthPercent", "DefensePercent", "EffectResistancePercent", "Speed"},  # 无暴高抗攻肉
    {"HealthPercent", "DefensePercent", "Speed", "EffectivenessPercent"},  # 控场/命中辅助
    {"HealthPercent", "DefensePercent", "Speed", "EffectResistancePercent"},  # 抗性奶/坦克
    {"AttackPercent", "EffectivenessPercent", "Speed"},  # 命中引爆/Debuff输出
    {"AttackPercent", "HealthPercent", "EffectivenessPercent", "Speed"},  # 控场/引爆速度鞋（命中+攻%+血%）
)
# 纯辅助 4 件套（+0 禁止因命中+抗性一票否决，单独识别）
PURE_SUPPORT_QUARTET = {
    "HealthPercent",
    "DefensePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
}

# 按装备等级校准的主属性强化加分表（锚点：+0/+3/+6/+9/+12/+15）
LEVEL_ES_BONUS_ANCHORS = {
    70: (3.0, 6.0, 9.0, 12.5, 16.0, 20.0),
    78: (3.5, 7.0, 10.5, 14.0, 18.0, 22.5),
    85: (4.0, 8.0, 12.0, 16.0, 20.0, 25.0),
    88: (4.5, 8.5, 13.0, 17.5, 21.5, 26.5),
    90: (4.5, 9.0, 13.5, 18.0, 22.5, 27.5),
}

# Lv85 -> Lv90 重铸副词条增量表（按 Fribbels rolls=1..6，即 0..5 次强化跳点）
REFORGE_LV90_GAINS = {
    "AttackPercent":            {1: 1, 2: 3, 3: 4, 4: 5, 5: 7, 6: 8},
    "HealthPercent":            {1: 1, 2: 3, 3: 4, 4: 5, 5: 7, 6: 8},
    "DefensePercent":           {1: 1, 2: 3, 3: 4, 4: 5, 5: 7, 6: 8},
    "EffectivenessPercent":     {1: 1, 2: 3, 3: 4, 4: 5, 5: 7, 6: 8},
    "EffectResistancePercent":  {1: 1, 2: 3, 3: 4, 4: 5, 5: 7, 6: 8},
    "CriticalHitChancePercent": {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6},
    "CriticalHitDamagePercent": {1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 7},
    "Speed":                    {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 4},
    "Attack":                   {1: 11, 2: 22, 3: 33, 4: 44, 5: 55, 6: 66},
    "Health":                   {1: 56, 2: 112, 3: 168, 4: 224, 5: 280, 6: 336},
    "Defense":                  {1: 9, 2: 18, 3: 27, 4: 36, 5: 45, 6: 54},
}

# 默认 PvE 讨伐/远征/裂痕保护名单（未逐一核对现役编队前默认不动）
DEFAULT_PVE_PROTECTED = {
    "Sigret", "Furious", "Muwi", "Brieg", "Seaside Bellona", "Bellona",
    "Straze", "Vivian", "Cermia", "Immortal Wukong", "Cecilia",
    "Watcher Schuri", "Mascot Hazel", "Tamarinne", "Iseria", "Roana",
    "Adventurer Ras", "Sinful Angelica", "Commander Lorina", "Angelic Montmorancy",
}

NON_BOOTS_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring")
ALL_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")


def _as_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return False


def is_unknown_set(set_name: str) -> bool:
    """判断是否为官方新版本新增的未知套装 ID（不在 SET_ZH 字典中）。"""
    return bool(set_name) and set_name not in SET_ZH


def set_display_name(set_name: str) -> str:
    """返回套装简体中文名；未知新套装自动标注提示防误杀。"""
    if is_unknown_set(set_name):
        return f"未知新套装:{set_name}(请核对版本更新)"
    return SET_ZH.get(set_name, set_name)


def is_in_storage(it: dict) -> bool:
    """准确判断装备是否位于装备保管箱（以布尔字段 storage 为准，避免字符串误判）。"""
    return _as_bool(it.get("storage", False))


def is_locked(it: dict) -> bool:
    """准确判断装备是否已锁定（同时兼容 locked 字段与 Fribbels 原始实时导出键 l）。"""
    return _as_bool(it.get("locked", False)) or _as_bool(it.get("l", False))


def check_herodata_freshness(
    fribbels_dir: str | None = None,
    stale_days: int = HERODATA_STALE_DAYS,
    now_ts: float | None = None,
) -> dict:
    """检查 Fribbels herodata.json 缓存是否过期，方便紧跟官方版本迭代。"""
    fdir = (fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "")).strip()
    if not fdir:
        return {
            "found": False,
            "path": "",
            "age_days": None,
            "is_stale": False,
            "message": "herodata.json: 未配置 E7_FRIBBELS_DIR（跳过缓存时效检测）",
        }
    hd_path = os.path.join(fdir, "data", "cache", "herodata.json")
    if not os.path.isfile(hd_path):
        return {
            "found": False,
            "path": hd_path,
            "age_days": None,
            "is_stale": False,
            "message": "herodata.json: 未在 Fribbels 目录找到缓存文件",
        }
    ref_now = time.time() if now_ts is None else now_ts
    age_days = max(0.0, (ref_now - os.path.getmtime(hd_path)) / 86400.0)
    is_stale = age_days > float(stale_days)
    if is_stale:
        msg = f"⚠️ herodata.json 已过期 {age_days:.1f} 天（>{stale_days}天阈值），建议启动 Fribbels 更新英雄与新套装元数据"
    else:
        msg = f"herodata.json 缓存距今 {age_days:.1f} 天（有效期内 <= {stale_days} 天）"
    return {
        "found": True,
        "path": hd_path,
        "age_days": round(age_days, 1),
        "is_stale": is_stale,
        "message": msg,
    }


def load_fribbels_meta(fribbels_dir: str | None = None) -> tuple[dict, dict]:
    """从 E7_FRIBBELS_DIR 加载 herodata.json 与简体中文译名表（缺失时降级为空字典）。"""
    fdir = fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "").strip()
    herodata: dict = {}
    zh_map: dict[str, str] = {}
    if not fdir:
        return herodata, zh_map

    hd_path = os.path.join(fdir, "data", "cache", "herodata.json")
    if os.path.isfile(hd_path):
        with open(hd_path, encoding="utf-8") as f:
            herodata = json.load(f)

    zh_path = os.path.join(fdir, "data", "locales", "zh", "translation.json")
    if os.path.isfile(zh_path):
        with open(zh_path, encoding="utf-8") as f:
            raw = json.load(f)

        def walk(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, str):
                        zh_map[k] = v
                    else:
                        walk(v)

        walk(raw)
    return herodata, zh_map


def effective_level(it: dict) -> int:
    """解析装备真实评估等级：识别 Origin 赠装 esh1_*（标称 Lv56、实为 Lv78 主属档）。"""
    lv = int(it.get("level", 85) or 0)
    code = str(it.get("code", "") or "")
    if code.startswith("esh1_") and lv == 56:
        main = it.get("main") or {}
        mtype = main.get("type", "")
        mval = float(main.get("value", 0) or 0)
        is_lv78_main = (
            (mtype == "Speed" and mval >= 40)
            or (mtype in ("AttackPercent", "HealthPercent", "DefensePercent", "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent") and mval >= 60)
            or (mtype == "CriticalHitChancePercent" and mval >= 50)
            or (mtype == "Attack" and mval >= 475)
            or (mtype == "Defense" and mval >= 285)
            or (mtype == "Health" and mval >= 2450)
        )
        if is_lv78_main:
            return 78
    return lv


def calc_gs(it: dict) -> float:
    """经典副词条 Gear Score 计算。"""
    gs = 0.0
    for s in it.get("substats", []):
        t, v = s["type"], float(s["value"])
        if t in (
            "AttackPercent",
            "HealthPercent",
            "DefensePercent",
            "EffectivenessPercent",
            "EffectResistancePercent",
        ):
            gs += v
        elif t == "CriticalHitChancePercent":
            gs += v * 1.6
        elif t == "CriticalHitDamagePercent":
            gs += v * 1.14
        elif t == "Speed":
            gs += v * 2.0
        elif t == "Attack":
            gs += v / 11.0
        elif t == "Health":
            gs += v / 56.0
        elif t == "Defense":
            gs += v / 6.0
    return round(gs, 1)


def spd_sub(it: dict) -> float:
    return sum(float(s["value"]) for s in it.get("substats", []) if s["type"] == "Speed")


def _level_bonus_curve(lv: int) -> tuple[float, float, float, float, float, float]:
    """按装备等级（70/78/85/88/90）返回主属性强化加分锚点。"""
    if lv >= 90:
        return LEVEL_ES_BONUS_ANCHORS[90]
    if lv >= 88:
        return LEVEL_ES_BONUS_ANCHORS[88]
    if lv >= 85:
        return LEVEL_ES_BONUS_ANCHORS[85]
    if lv >= 78:
        return LEVEL_ES_BONUS_ANCHORS[78]
    if lv >= 70:
        return LEVEL_ES_BONUS_ANCHORS[70]
    scale = max(0.45, lv / 70.0)
    return tuple(round(x * scale, 2) for x in LEVEL_ES_BONUS_ANCHORS[70])


def _main_enhance_bonus(lv: int, enh: int) -> float:
    """按装备等级与强化等级插值计算主属性加分。"""
    clamped = max(0, min(15, int(enh)))
    anchors = _level_bonus_curve(lv)
    idx = clamped // 3
    rem = clamped % 3
    if idx >= 5 or rem == 0:
        return float(anchors[min(idx, 5)])
    lo = anchors[idx]
    hi = anchors[idx + 1]
    return lo + (hi - lo) * (rem / 3.0)


def est_ingame_es(it: dict) -> float:
    """估算游戏内显示装备分数（ES）：副词条分(GS) + 按装备等级(70/78/85/88/90)与强化等级校准的主属加分。"""
    gs = calc_gs(it)
    eff_lv = effective_level(it)
    enh = int(it.get("enhance", 0))
    bonus = _main_enhance_bonus(eff_lv, enh)
    return round(gs + bonus, 1)


def _sub_rolls(sub: dict, eff_lv: int) -> int:
    """获取单条副词条跳数（优先读取导出 JSON 的 rolls 字段，缺省时按单跳上限反推下界）。"""
    raw_rolls = sub.get("rolls")
    if raw_rolls is not None:
        return max(1, int(raw_rolls))
    stype = sub.get("type", "")
    val = float(sub.get("value", 0) or 0)
    if stype in ("AttackPercent", "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent"):
        max_single = 9.0 if eff_lv >= 88 else 8.0
        return 2 if val > max_single else 1
    if stype == "Speed":
        max_single = 5.0
        return 2 if val > max_single else 1
    if stype == "CriticalHitChancePercent":
        max_single = 6.0 if eff_lv >= 88 else 5.0
        return 2 if val > max_single else 1
    if stype == "CriticalHitDamagePercent":
        max_single = 8.0 if eff_lv >= 88 else 7.0
        return 2 if val > max_single else 1
    if stype == "Attack":
        max_single = 50.0 if eff_lv >= 88 else 47.0
        return 2 if val > max_single else 1
    if stype == "Health":
        max_single = 230.0 if eff_lv >= 88 else 210.0
        return 2 if val > max_single else 1
    if stype == "Defense":
        max_single = 38.0 if eff_lv >= 88 else 35.0
        return 2 if val > max_single else 1
    return 1


def _estimate_rolls_for_reforge(sub: dict) -> int:
    """为 Lv85 -> Lv90 重铸预估副词条 rolls（优先读取显式 rolls，缺省时按常见单跳均值估算 1..6）。"""
    raw_rolls = sub.get("rolls")
    if raw_rolls is not None:
        return max(1, min(6, int(raw_rolls)))
    stype = sub.get("type", "")
    val = float(sub.get("value", 0) or 0)
    if stype == "Speed":
        if val <= 4:
            return 1
        if val <= 7:
            return 2
        if val <= 11:
            return 3
        if val <= 14:
            return 4
        return 5
    if stype in ("AttackPercent", "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent"):
        thresholds = (8, 14, 20, 26, 32)
    elif stype == "CriticalHitChancePercent":
        thresholds = (5, 9, 13, 17, 21)
    elif stype == "CriticalHitDamagePercent":
        thresholds = (7, 13, 19, 25, 31)
    elif stype == "Attack":
        thresholds = (47, 90, 135, 180, 225)
    elif stype == "Health":
        thresholds = (210, 410, 610, 810, 1010)
    elif stype == "Defense":
        thresholds = (35, 68, 102, 135, 168)
    else:
        return 1
    for idx, bound in enumerate(thresholds, start=1):
        if val <= bound:
            return idx
    return 6


def estimate_reforged_lv90(it: dict) -> tuple[float, float, int]:
    """
    计算装备重铸至 Lv90 后的预期 (reforged_gs, reforged_es, reforged_spd)：
    - 仅 Lv85 且 +15 装备可重铸：按各词条 rolls 查官方 Lv90 增量表（速度 rolls 1->0, 2->1, 3->2, 4->3, 5+->4），
      主属性加分取 Lv90 标准 +27.5；
    - Lv88/Lv90/<=Lv84 或未满 +15 装备不可重铸，原样返回当前 (gs, es, spd)。
    """
    eff_lv = effective_level(it)
    enh = int(it.get("enhance", 0))
    gs = calc_gs(it)
    es = est_ingame_es(it)
    spd = int(round(spd_sub(it)))
    if eff_lv != 85 or enh < 15:
        return gs, es, spd

    reforged_subs = []
    reforged_spd = 0.0
    for s in it.get("substats", []):
        stype = s.get("type", "")
        val = float(s.get("value", 0) or 0)
        rolls = _estimate_rolls_for_reforge(s)
        gain = REFORGE_LV90_GAINS.get(stype, {}).get(rolls, 0)
        new_val = val + gain
        reforged_subs.append({"type": stype, "value": new_val})
        if stype == "Speed":
            reforged_spd += new_val

    reforged_gs = calc_gs({"substats": reforged_subs})
    reforged_es = round(reforged_gs + LEVEL_ES_BONUS_ANCHORS[90][5], 1)
    return reforged_gs, reforged_es, int(round(reforged_spd))


def _explicit_stat_rolls(it: dict, stat_type: str) -> int | None:
    """若导出数据显式携带指定词条 rolls，则返回整数跳数，否则返回 None。"""
    for s in it.get("substats", []):
        if s.get("type") == stat_type and s.get("rolls") is not None:
            return int(s["rolls"])
    return None


def _extract_set_total(val) -> int:
    if isinstance(val, dict):
        return int(val.get("total", 0))
    if isinstance(val, (tuple, list)) and val:
        return int(val[0])
    return int(val or 0)


def compute_inventory_stats(items: list[dict]) -> tuple[dict[str, int], dict[str, int], dict[tuple[str, str], int]]:
    """实时统计全账号套装总件数、套装 +15 件数与套装×部位件数（覆盖背包+保管箱+已穿戴）。"""
    set_counts: Counter[str] = Counter()
    set_p15_counts: Counter[str] = Counter()
    slot_set_counts: Counter[tuple[str, str]] = Counter()
    for it in items:
        sname = it.get("set", "")
        gear = it.get("gear", "")
        if not sname:
            continue
        set_counts[sname] += 1
        if int(it.get("enhance", 0)) >= 15:
            set_p15_counts[sname] += 1
        if gear:
            slot_set_counts[(sname, gear)] += 1
    return dict(set_counts), dict(set_p15_counts), dict(slot_set_counts)


@dataclass
class AccountProfile:
    """
    通用账号动态校准画像（随账号成长自动收紧阈值，零硬编码个人静态数字）：
    - stage: early / mid_late / endgame（按全号 Lv85+15 GS 中位与 Lv90 件数自动判定）；
    - reforge_cull_es: +15 重铸淘汰 ES 线（early 74.0 / mid_late 80.0 / endgame 84.0）；
    - plus0_strictness_delta: +0 严格度动态微调（early -1.0 / mid_late 0.0 / endgame +1.0）；
    - slot_spd_protect: 各部位动态速度保护线（按全号各部位 Top-5 副速分布动态校准，短板自动留 >=12，成熟部位自动上浮）；
    - set_counts / set_p15_counts / slot_set_counts: 实时套装与部位稀缺度统计。
    """

    stage: str = "mid_late"
    lv85_plus_p15_count: int = 0
    lv90_count: int = 0
    median_gs_85plus_p15: float = 0.0
    reforge_cull_es: float = 80.0
    plus0_strictness_delta: float = 0.0
    slot_spd_protect: dict[str, int] = field(default_factory=dict)
    slot_top5_spd: dict[str, list[int]] = field(default_factory=dict)
    set_counts: dict[str, int] = field(default_factory=dict)
    set_p15_counts: dict[str, int] = field(default_factory=dict)
    slot_set_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    has_inventory_stats: bool = False

    @classmethod
    def for_stage(cls, stage: str = "mid_late") -> "AccountProfile":
        norm = stage if stage in ("early", "mid_late", "endgame") else "mid_late"
        if norm == "early":
            return cls(
                stage="early",
                reforge_cull_es=74.0,
                plus0_strictness_delta=-1.0,
                slot_spd_protect={sl: 12 for sl in ALL_SLOTS},
                has_inventory_stats=False,
            )
        if norm == "endgame":
            return cls(
                stage="endgame",
                reforge_cull_es=84.0,
                plus0_strictness_delta=1.0,
                slot_spd_protect={
                    "Weapon": 13,
                    "Helmet": 13,
                    "Armor": 14,
                    "Necklace": 14,
                    "Ring": 14,
                    "Boots": 13,
                },
                has_inventory_stats=False,
            )
        return cls(
            stage="mid_late",
            reforge_cull_es=80.0,
            plus0_strictness_delta=0.0,
            slot_spd_protect={
                "Weapon": 12,
                "Helmet": 12,
                "Armor": 13,
                "Necklace": 13,
                "Ring": 13,
                "Boots": 13,
            },
            has_inventory_stats=False,
        )

    @classmethod
    def from_items(cls, items: list[dict]) -> "AccountProfile":
        """根据账号完整导出装备列表动态计算练度分档、部位速度保护线与套装稀缺度。"""
        set_counts, set_p15_counts, slot_set_counts = compute_inventory_stats(items)

        p15_85plus = [
            it for it in items
            if int(it.get("enhance", 0)) >= 15 and effective_level(it) >= 85
        ]
        lv90_count = sum(1 for it in items if effective_level(it) >= 90)
        gs_values = [calc_gs(it) for it in p15_85plus]
        median_gs = round(float(statistics.median(gs_values)), 1) if gs_values else 0.0

        # 1) 动态账号练度分档
        if lv90_count < 50 or len(p15_85plus) < 80 or (median_gs < 56.0 and lv90_count < 100):
            stage = "early"
            reforge_cull_es = 74.0
            plus0_delta = -1.0
        elif (lv90_count >= 500 and median_gs >= 66.0) or (lv90_count >= 700 and median_gs >= 64.0):
            stage = "endgame"
            reforge_cull_es = 84.0
            plus0_delta = 1.0
        else:
            stage = "mid_late"
            reforge_cull_es = 80.0
            plus0_delta = 0.0

        # 2) 动态部位速度保护线（按全号各部位 Top-5 副速分布动态校准）
        slot_top5_spd: dict[str, list[int]] = {}
        slot_spd_protect: dict[str, int] = {}
        for sl in NON_BOOTS_SLOTS:
            spds = sorted(
                (int(round(spd_sub(it))) for it in items if it.get("gear") == sl),
                reverse=True,
            )
            top5 = spds[:5]
            slot_top5_spd[sl] = top5
            fifth = top5[4] if len(top5) >= 5 else (top5[-1] if top5 else 0)
            if stage == "early" or fifth <= 15:
                protect = 12
            elif fifth <= 18:
                protect = 13
            elif fifth <= 20:
                protect = 14
            else:
                protect = 15
            slot_spd_protect[sl] = protect
        slot_spd_protect["Boots"] = 12 if stage == "early" else 13
        slot_top5_spd["Boots"] = sorted(
            (int(round(spd_sub(it))) for it in items if it.get("gear") == "Boots"),
            reverse=True,
        )[:5]

        return cls(
            stage=stage,
            lv85_plus_p15_count=len(p15_85plus),
            lv90_count=lv90_count,
            median_gs_85plus_p15=median_gs,
            reforge_cull_es=reforge_cull_es,
            plus0_strictness_delta=plus0_delta,
            slot_spd_protect=slot_spd_protect,
            slot_top5_spd=slot_top5_spd,
            set_counts=set_counts,
            set_p15_counts=set_p15_counts,
            slot_set_counts=slot_set_counts,
            has_inventory_stats=bool(items),
        )

    def slot_speed_protect(self, gear: str) -> int:
        default_cut = 12 if gear in ("Weapon", "Helmet") else 13
        return int(self.slot_spd_protect.get(gear, default_cut))


def classify_scarcity(
    set_name: str,
    gear: str,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
) -> str:
    """
    判定当前套装×部位的动态稀缺等级：
    - unknown: 官方新版本未知套装 ID（不在 SET_ZH），最高优先级保护绝不误杀；
    - scarce: 套装总件数 < 30 或 套装×部位件数 <= 2（无实盘统计时回退 DEFAULT_SCARCE_SETS）；
    - abundant: 套装总件数 >= 100（严格执行止损线）；
    - normal: 常规套装。
    """
    if is_unknown_set(set_name):
        return "unknown"

    eff_sc = set_counts if set_counts is not None else (
        profile.set_counts if (profile is not None and profile.has_inventory_stats) else None
    )
    eff_ssc = slot_set_counts if slot_set_counts is not None else (
        profile.slot_set_counts if (profile is not None and profile.has_inventory_stats) else None
    )

    if eff_sc is not None or eff_ssc is not None:
        total_cnt = _extract_set_total(eff_sc.get(set_name, 0)) if eff_sc is not None else None
        slot_cnt = int(eff_ssc.get((set_name, gear), 0)) if eff_ssc is not None else None
        if (total_cnt is not None and total_cnt < SCARCE_SET_TOTAL_CUT) or (
            slot_cnt is not None and slot_cnt <= SCARCE_SLOT_SET_CUT
        ):
            return "scarce"
        if total_cnt is not None and total_cnt >= ABUNDANT_SET_TOTAL_CUT:
            return "abundant"
        return "normal"

    if set_name in DEFAULT_SCARCE_SETS:
        return "scarce"
    return "normal"


def is_strong_set_main_conflict(set_name: str, main_type: str) -> bool:
    """检测套装 × 主属性强冲突胚。"""
    if set_name == "TorrentSet" and main_type in ("HealthPercent", "DefensePercent"):
        return True
    if set_name in PURE_OFFENSE_SETS and main_type in ("EffectResistancePercent", "EffectivenessPercent"):
        return True
    return False


def has_eff_res_fork(it: dict, eff_lv: int | None = None) -> bool:
    """仅在 +6 及以上且命中与抗性双向均有跳点（rolls >= 2）时判定分叉止损。"""
    enh = int(it.get("enhance", 0))
    if enh < 6:
        return False
    lv = effective_level(it) if eff_lv is None else eff_lv
    eff_sub = next((s for s in it.get("substats", []) if s.get("type") == "EffectivenessPercent"), None)
    res_sub = next((s for s in it.get("substats", []) if s.get("type") == "EffectResistancePercent"), None)
    if not eff_sub or not res_sub:
        return False
    return _sub_rolls(eff_sub, lv) >= 2 and _sub_rolls(res_sub, lv) >= 2


def _main_compatible_with_cluster(gear: str, main_type: str, cluster: set[str]) -> bool:
    """校验右三件主属性（速度鞋或百分比主属）是否与目标词条方向兼容。"""
    if gear not in ("Necklace", "Ring", "Boots"):
        return True
    if main_type == "Speed":
        return "Speed" in cluster or True
    if main_type in PERCENT_MAIN_STATS:
        return main_type in cluster
    return False


def has_three_cohesive_non_flat(it: dict) -> bool:
    """校验装备的 3 条非固定副词条是否同向协同（且与右三件主属兼容）。"""
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    non_flat = {s["type"] for s in it.get("substats", []) if s.get("type") not in FLAT_SUBS}
    if len(non_flat) < 3:
        return False
    for cluster in COHESIVE_STAT_CLUSTERS:
        if non_flat.issubset(cluster) and _main_compatible_with_cluster(gear, main_type, cluster):
            return True
    return False


def has_plus0_synergy(it: dict) -> bool:
    """判定 +0 85 红胚是否具备有效词条协同（纯辅助 血%+防%+命%+抗% 显式保留）。"""
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    non_flat = {s["type"] for s in it.get("substats", []) if s.get("type") not in FLAT_SUBS}

    # 纯辅助 血%+防%+命%+抗% 在 +0 明确保留（不按命中+抗性冲突否决）
    if PURE_SUPPORT_QUARTET.issubset(non_flat) and _main_compatible_with_cluster(
        gear, main_type, PURE_SUPPORT_QUARTET | {"Speed"}
    ):
        return True

    for cluster in COHESIVE_STAT_CLUSTERS:
        if len(non_flat & cluster) >= 3 and _main_compatible_with_cluster(gear, main_type, cluster):
            return True
    return False


def _track_a_thresholds(
    it: dict,
    eff_lv: int,
    scarcity: str = "normal",
    profile: AccountProfile | None = None,
) -> tuple[dict[int, float], dict[int, float]]:
    """计算轨道 A 绿灯 / 黄灯阈值（严格遵循品质判断优先于等级判断，并叠加账号练度 +0 严格度）。"""
    rank = it.get("rank", "Epic")
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    delta0 = profile.plus0_strictness_delta if profile is not None else 0.0

    if rank == "Heroic":
        c0 = round(22.0 + delta0, 1)
        green = {0: c0, 3: 32.0, 6: 43.0, 9: 54.0, 12: 66.0, 15: 80.0}
        yellow = {0: c0, 3: 32.0, 6: 43.0, 9: 54.0, 12: 66.0, 15: 78.0}
        return green, yellow

    if eff_lv >= 88:
        green = {0: round(29.0 + delta0, 1), 3: 40.0, 6: 52.0, 9: 64.0, 12: 76.0, 15: 90.0}
        yellow = {0: round(27.0 + delta0, 1), 3: 37.0, 6: 48.0, 9: 60.0, 12: 72.0, 15: 84.0}
        return green, yellow

    # 85 级传说红装：+0 区分稀缺高价值套/速度鞋(25)、有协同(26)、无协同普通套(28)
    relaxed_set = (set_name in RELAXED_PLUS0_SETS and scarcity != "abundant") or scarcity in ("scarce", "unknown")
    if (relaxed_set and (set_name in RELAXED_PLUS0_SETS or has_plus0_synergy(it))) or (
        gear == "Boots" and main_type == "Speed"
    ):
        base0 = 25.0
    elif has_plus0_synergy(it):
        base0 = 26.0
    else:
        base0 = 28.0
    cut0 = round(base0 + delta0, 1)

    green = {0: cut0, 3: 38.0, 6: 49.0, 9: 60.0, 12: 71.0, 15: 85.0}
    yellow = {0: cut0, 3: 35.0, 6: 45.0, 9: 56.0, 12: 67.0, 15: 80.0}
    return green, yellow


def detect_cross_archetypes(it: dict, yellow_cut: float | None = None) -> list[str]:
    """
    检测 K1–K8 跨界与未来角色保底原型（双门槛收紧版）：
    - K1–K7 必须同时满足：阶段 >= +6、达到该阶段轨道 A 黄灯分、套装/主属兼容、无命抗双向分叉、
      且核心单条达到 +6 >= 12% / +9 >= 16% / +12 >= 20%；
    - 仅 K8 单条极值怪允许无视黄灯分直接保底。
    """
    eff_lv = effective_level(it)
    enh = int(it.get("enhance", 0))
    stage = 15 if enh >= 15 else (enh // 3) * 3
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    es = est_ingame_es(it)

    subs = {s["type"]: float(s["value"]) for s in it.get("substats", [])}
    atk = subs.get("AttackPercent", 0.0)
    hp = subs.get("HealthPercent", 0.0)
    df = subs.get("DefensePercent", 0.0)
    cr = subs.get("CriticalHitChancePercent", 0.0)
    cd = subs.get("CriticalHitDamagePercent", 0.0)
    spd = subs.get("Speed", 0.0)
    eff = subs.get("EffectivenessPercent", 0.0)
    res = subs.get("EffectResistancePercent", 0.0)
    hits: list[str] = []

    if yellow_cut is None:
        _, y_map = _track_a_thresholds(it, eff_lv)
        yellow_cut = y_map[stage]

    is_right = gear in ("Necklace", "Ring", "Boots")
    flat_right = is_right and main_type in FLAT_SUBS
    strong_conflict = is_strong_set_main_conflict(set_name, main_type)

    if stage >= 6 and es >= yellow_cut and not flat_right and not strong_conflict and not has_eff_res_fork(it, eff_lv):
        if stage >= 12:
            core_cut = 20.0
        elif stage >= 9:
            core_cut = 16.0
        else:
            core_cut = 12.0

        # K1 必暴核
        if (
            cr == 0
            and max(atk, cd) >= core_cut
            and (atk + cd) >= max(22.0, core_cut + 6.0)
            and set_name != "CriticalSet"
            and (not is_right or main_type not in ("CriticalHitChancePercent", "EffectResistancePercent", "EffectivenessPercent"))
        ):
            hits.append("K1必暴核(午时戏水芙兰/暗扇/暗肯)")

        # K2 无暴攻核/引爆
        if (
            cr == 0
            and cd == 0
            and atk >= core_cut
            and (hp + df + spd * 2 + eff + res) >= 18.0
            and set_name not in ("CriticalSet", "DestructionSet")
            and (not is_right or main_type not in ("CriticalHitChancePercent", "CriticalHitDamagePercent"))
        ):
            hits.append("K2无暴攻核/引爆(镇魂萝安纳/南国伊赛丽亚/烈焰卡瓦朱)")

        # K3 血核双暴
        if (
            atk == 0
            and hp >= core_cut
            and (cr * 1.6 + cd * 1.14) >= 16.0
            and set_name not in ("AttackSet", "TorrentSet")
            and (not is_right or main_type not in ("AttackPercent", "EffectResistancePercent", "EffectivenessPercent"))
        ):
            hits.append("K3血核双暴(赫尔赛蒂/小泡芙/魔勒/末日萝菲)")

        # K4 防核体系
        k4_crit = (cr * 1.6 + cd * 1.14) >= 16.0
        k4_tank = (hp + res) >= 18.0
        k4_main_ok = not is_right or (
            main_type not in ("AttackPercent", "EffectivenessPercent")
            and (k4_crit or main_type not in ("CriticalHitChancePercent", "CriticalHitDamagePercent"))
        )
        if df >= core_cut and (k4_crit or k4_tank) and set_name not in ("AttackSet", "TorrentSet") and k4_main_ok:
            hits.append("K4防核体系(深渊优芬妮/狮心王/艾莉雅)")

        # K5 命中输出
        if (
            eff >= core_cut
            and (spd >= 6.0 or atk >= 12.0 or (cr * 1.6 + cd * 1.14) >= 14.0)
            and set_name != "ResistSet"
            and (not is_right or main_type != "EffectResistancePercent")
        ):
            hits.append("K5命中输出(智武/佛里蒂丝/水扇/暗飞剑)")

        # K6 抗性反手
        if (
            res >= core_cut
            and (atk >= 12.0 or df >= 12.0 or hp >= 12.0 or cd >= 12.0)
            and set_name not in ("HitSet", "WeakeningSet", "TorrentSet")
            and (not is_right or main_type != "EffectivenessPercent")
        ):
            hits.append("K6抗性反手(暗肯/艾莉雅/不灭悟空/光瑞儿/海香璐璐卡)")

        # K7 输出套全肉散件
        if (
            set_name in ("DestructionSet", "CriticalSet", "PenetrationSet", "AttackSet", "TorrentSet", "FervorSet")
            and max(hp, df) >= core_cut
            and (hp + df + res + eff) >= 26.0
            and (not is_right or main_type in ("HealthPercent", "DefensePercent", "Speed", "CriticalHitDamagePercent", "CriticalHitChancePercent"))
        ):
            hits.append("K7输出套全肉散件(赫尔赛蒂/小小赛娜/龙伴赛娜)")

    # K8 单条极值怪：唯一允许无视黄灯分直接保底的原型
    max_pct = max([atk, hp, df, eff, res], default=0.0)
    k8_pct = 28.0 if stage <= 9 else 32.0
    k8_cd = 24.0 if stage <= 9 else 28.0
    k8_cr = 18.0 if stage <= 9 else 22.0
    k8_spd = 16.0 if stage <= 9 else 17.0
    if max_pct >= k8_pct or cd >= k8_cd or cr >= k8_cr or spd >= k8_spd:
        hits.append("K8单条极值怪(未来特化神散件)")

    return hits


def _evaluate_track_b(
    it: dict,
    eff_lv: int,
    stage: int,
    spd: float,
    es: float | None = None,
    flat_sub_count: int | None = None,
    plus0_delta: float = 0.0,
) -> tuple[str | None, bool]:
    """
    轨道 B（赌一速防误杀 + 消除 3 速倒挂 v2.1）：
    - 所有鞋子（Boots）均不进轨道 B；
    - <=Lv84 的 +0 胚子仅 4 速红/紫允许进入；
    - 右三件固定主属仅 4 速起、+3 不跳速即止，一旦 +9 >= 11 或 +12 >= 13 绝不止损；
    - +0 武器/头盔全套装：85 红 >=3 速（若含双固定值则要求 >=4 速），85 紫 >=3 速（试 +3）；
    - +0 衣服/项链/戒指全套装：>=4 速直接进；3 速仅在「<=1 固定值且 估ES >= 28.0(+delta)」时允许进赌速观察（速度套与稀缺套统一口径，消除倒挂）；
    - +3/+6/+9/+12：速度套红 6/8/10/12；非速红 7/10/12/14；紫武/头 6/9/12/12；紫其他 7/11/14/14。
    返回: (spd_verdict, is_hard_protected_flat_right)
    """
    gear = it.get("gear", "Weapon")
    if gear == "Boots":
        return None, False

    rank = it.get("rank", "Epic")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    is_speed_set = set_name == "SpeedSet"
    is_wh = gear in ("Weapon", "Helmet")
    flat_right = gear in ("Necklace", "Ring") and main_type in FLAT_SUBS

    if es is None:
        es = est_ingame_es(it)
    if flat_sub_count is None:
        flat_sub_count = sum(1 for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)

    if flat_right:
        if stage == 0:
            if spd >= 4:
                return f"🔥赌速达标(右三固值4速起赌，当前{int(spd)}速 >= +0红线4速)", False
            return None, False
        if stage == 3:
            explicit_rolls = _explicit_stat_rolls(it, "Speed")
            jumped = (explicit_rolls >= 2 and spd >= 6) if explicit_rolls is not None else (spd >= 6)
            if jumped:
                return f"🔥赌速达标(右三固值+3已跳速，当前{int(spd)}速)", False
            return None, False
        if stage == 6:
            cut6 = 8 if is_speed_set else 9
            if spd >= cut6:
                return f"🔥赌速达标(右三固值当前{int(spd)}速 >= +6红线{cut6}速)", False
            return None, False
        if stage == 9:
            if spd >= 11:
                return f"🔥赌速达标(右三固值+9达{int(spd)}速 >= 11速绝不止损线)", True
            return None, False
        if stage >= 12:
            cut = 13 if stage == 12 else 15
            if spd >= cut:
                return f"🔥赌速达标(右三固值+{stage}达{int(spd)}速 >= {cut}速绝不止损线)", True
            return None, False

    # +0 赌速解倒挂规则
    if stage == 0:
        if eff_lv <= 84:
            if spd >= 4:
                return f"🔥赌速达标(Lv{eff_lv}<=84 4速起赌，当前{int(spd)}速 >= +0红线4速)", False
            return None, False

        if is_wh:
            if rank == "Epic":
                req = 4 if flat_sub_count >= 2 else 3
                if spd >= req:
                    extra = "（含双固值要求>=4速）" if flat_sub_count >= 2 else ""
                    return f"🔥赌速达标(武/头当前{int(spd)}速 >= +0红线{req}速{extra})", False
                return None, False
            # 85 紫武/头放开 3 速起赌（试 +3）
            if spd >= 3:
                return f"🔥赌速达标(紫装武/头当前{int(spd)}速 >= +0红线3速，试+3)", False
            return None, False

        # 衣服 / 项链 / 戒指（非固值主属）：全套装统一口径
        if rank == "Epic":
            if spd >= 4:
                return f"🔥赌速达标(当前{int(spd)}速 >= +0红线4速)", False
            spd3_es_cut = round(28.0 + plus0_delta, 1)
            if spd >= 3 and flat_sub_count <= 1 and es >= spd3_es_cut:
                return f"🔥赌速达标(3速高分观察：<=1固值且估ES={es} >= {spd3_es_cut})", False
            return None, False

        # 85 紫装衣服/项链/戒指仅 4 速起
        if spd >= 4:
            return f"🔥赌速达标(紫装当前{int(spd)}速 >= +0红线4速)", False
        return None, False

    # +3 / +6 / +9 / +12 / +15 阶段赌速线
    if rank == "Epic":
        if is_speed_set:
            spd_cuts = {3: 6, 6: 8, 9: 10, 12: 12, 15: 15}
        else:
            spd_cuts = {3: 7, 6: 10, 9: 12, 12: 14, 15: 16}
    else:
        if is_wh:
            spd_cuts = {3: 6, 6: 9, 9: 12, 12: 12, 15: 14}
        else:
            spd_cuts = {3: 7, 6: 11, 9: 14, 12: 14, 15: 15}

    cut = spd_cuts[stage]
    if spd >= cut:
        return f"🔥赌速达标(当前{int(spd)}速 >= +{stage}红线{cut}速)", False
    return None, False


def _disposal_hint(enh: int, eff_lv: int) -> str:
    """Origin 真实废胚处理建议：+0 Lv85 垃圾萃取，+3~+12 失败废胚出售换金币+强化粉。"""
    if enh == 0:
        return "萃取" if eff_lv >= 85 else "出售或萃取"
    return "出售换金币+强化粉"


def evaluate_piece(
    it: dict,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
) -> dict:
    """
    按双轨止损红线（轨道 A 常规高分 / 轨道 B 赌一速）+ 协同校验 + K1–K8 跨界保底 + 动态稀缺保护评估单件装备。
    - set_counts / slot_set_counts：可选传入本账号实盘套装统计（batch eval/audit 自动计算传入）；
    - profile：可选传入 AccountProfile（含动态练度分档与部位保护线；缺省回退 mid_late）。
    """
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late")
    eff_lv = effective_level(it)
    rank = it.get("rank", "Epic")
    enh = int(it.get("enhance", 0))
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    gs = calc_gs(it)
    es = est_ingame_es(it)
    spd = spd_sub(it)
    ref_gs, ref_es, ref_spd = estimate_reforged_lv90(it)
    stage = 15 if enh >= 15 else (enh // 3) * 3
    disposal = _disposal_hint(enh, eff_lv)
    locked = is_locked(it)
    scarcity = classify_scarcity(
        set_name,
        gear,
        set_counts=set_counts,
        slot_set_counts=slot_set_counts,
        profile=prof,
    )
    flat_sub_count = sum(1 for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)

    def _result(verdict: str, archetypes: list[str] | None = None) -> dict:
        return {
            "verdict": verdict,
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": archetypes if archetypes is not None else [],
            "locked": locked,
            "scarcity": scarcity,
            "account_stage": prof.stage,
            "reforged_gs": ref_gs,
            "reforged_es": ref_es,
            "reforged_spd": ref_spd,
        }

    def _protect_unknown(verdict: str) -> str:
        if scarcity == "unknown" and verdict.startswith("❌"):
            return f"⚠️未知新套装保护({set_display_name(set_name)}，绝不误杀，请人工复核；原判:{verdict})"
        return verdict

    # 1. 品质判断优先于等级判断：蓝/绿/白装直接止损
    if rank not in ("Epic", "Heroic"):
        return _result(f"❌止损(品质为{RANK_ZH.get(rank, rank)}装，直接淘汰，建议{disposal})")

    # 2. 轨道 B 赌速判定（所有鞋子不进轨道 B；消除 3 速倒挂）
    spd_verdict, hard_protected_flat = _evaluate_track_b(
        it,
        eff_lv,
        stage,
        spd,
        es=es,
        flat_sub_count=flat_sub_count,
        plus0_delta=prof.plus0_strictness_delta,
    )

    # 3. <=Lv84 拦截扩大至 0 <= enh < 15（除非已进高跳赌速轨 B）
    if eff_lv <= 84 and 0 <= enh < 15:
        if spd_verdict:
            return _result(f"{spd_verdict}，优先继续强化")
        return _result(_protect_unknown(f"❌止损(Lv{eff_lv}<=84的+{enh}未满级胚且未达赌速线，建议{disposal})"))

    # 4. 右三件固定主属性拦截（+9>=11 / +12>=13 绝不止损）
    flat_right = gear in ("Necklace", "Ring", "Boots") and main_type in FLAT_SUBS
    if flat_right:
        if spd_verdict:
            suffix = "，必须锁定继续强化" if hard_protected_flat else "，优先继续强化"
            return _result(f"{spd_verdict}{suffix}")
        return _result(_protect_unknown(f"❌止损(右三件固值主属且未达赌速线，建议{disposal})"))

    # 5. 套装 × 主属性强冲突拦截（无 4 速赌速直接止损）
    if is_strong_set_main_conflict(set_name, main_type):
        has_4spd_gamble = bool(spd_verdict) and (spd >= 4 if stage == 0 else True)
        if has_4spd_gamble:
            return _result(f"{spd_verdict}，优先继续强化")
        set_cn = set_display_name(set_name)
        main_cn = STAT_ZH.get(main_type, main_type)
        return _result(_protect_unknown(f"❌止损(套装与主属强冲突：{set_cn}配{main_cn}且无4速赌速，建议{disposal})"))

    green, yellow = _track_a_thresholds(it, eff_lv, scarcity=scarcity, profile=prof)
    archetypes = detect_cross_archetypes(it, yellow_cut=yellow[stage])
    has_k8 = any("K8" in a for a in archetypes)

    # 6. 轨道 B 达标直接优先继续强化
    if spd_verdict:
        return _result(f"{spd_verdict}，优先继续强化", archetypes)

    # 7. 双固定值副词条无赌速直接止损
    if flat_sub_count >= 2:
        return _result(_protect_unknown(f"❌止损(双固定值副词条且无赌速，建议{disposal})"))

    # 8. +6 及以上命中与抗性双向跳点分叉止损（禁止 +0 一票否决）
    if has_eff_res_fork(it, eff_lv) and not has_k8:
        return _result(_protect_unknown(f"❌止损(命中与抗性双向分叉：+{stage}命/抗均有跳点 rolls>=2，建议{disposal})"))

    # 9. 紫装 +0 非赌速严格拦截：含固定值副词条或 3 条副词条不同向协同直接止损
    if rank == "Heroic" and stage == 0:
        if flat_sub_count >= 1:
            return _result(_protect_unknown(f"❌止损(紫装+0非赌速含固定值副词条，建议{disposal})"))
        if not has_three_cohesive_non_flat(it):
            return _result(_protect_unknown(f"❌止损(紫装+0非赌速3条副词条未同向协同，建议{disposal})"))

    # 10. 单固定值 85 红校验：
    #     - stage == 0: 严格要求 est_ingame_es >= 28.0(+delta) 且其余 3 条同向协同；
    #     - stage in (3, 6, 9, 12): 不再套用 +0 一刀切，仅当固定值吸收跳数(rolls>=2)或未达绿/黄+K1-K8保底时止损。
    if flat_sub_count == 1 and rank == "Epic" and eff_lv <= 85 and not has_k8:
        if stage == 0:
            single_flat_cut0 = round(28.0 + prof.plus0_strictness_delta, 1)
            if not has_three_cohesive_non_flat(it):
                return _result(_protect_unknown(f"❌止损(单固定值85红其余3条未同向协同，建议{disposal})"))
            if es < single_flat_cut0:
                return _result(_protect_unknown(f"❌止损(单固定值85红+0估ES={es} < 单固门槛{single_flat_cut0}，建议{disposal})"))
        elif stage in (3, 6, 9, 12):
            flat_sub = next(s for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)
            flat_rolls = _sub_rolls(flat_sub, eff_lv)
            if flat_rolls >= 2:
                return _result(_protect_unknown(f"❌止损(单固定值85红+{stage}固定值已吸收跳数 rolls={flat_rolls}>=2，建议{disposal})"))
            # 0 跳固定值优质半成品：过绿线或黄线+K1-K8 放行，否则按稀缺度裁决
            if es < green[stage] and not (es >= yellow[stage] and archetypes):
                if scarcity in ("scarce", "unknown") and es >= round(yellow[stage] - 1.0, 1):
                    label = set_display_name(set_name) if scarcity == "unknown" else "稀缺套"
                    return _result(f"⚠️稀缺套人工确认({label}单固定值0跳+{stage}估ES={es}，接近绿/黄线，人工复核)", archetypes)
                return _result(_protect_unknown(f"❌止损(单固定值85红+{stage}估ES={es}未达绿线{green[stage]}且无跨界保底，建议{disposal})"))

    # 11. 无固定值四不像拦截（stage == 0 红装，非赌速、非纯辅助四件套、任意 3 条副词条无协同簇）
    if rank == "Epic" and stage == 0 and flat_sub_count == 0 and not has_plus0_synergy(it):
        if scarcity == "unknown":
            return _result(f"⚠️稀缺套观察({set_display_name(set_name)}词条偏散，人工复核)")
        if scarcity == "scarce":
            return _result("⚠️稀缺套观察(词条偏散，人工复核)")
        return _result(f"❌止损(无固值词条分裂四不像，建议{disposal})")

    # 12. 轨道 A 绿/黄/红灯 + K1–K8 跨界保底 + 稀缺套 1.0 ES 黄线宽容裁决
    if es >= green[stage]:
        verdict = f"✅绿灯继续强(估ES={es} >= +{stage}绿线{green[stage]})"
    elif es >= yellow[stage]:
        if archetypes:
            verdict = f"💎黄灯+跨界保留(估ES={es}，可留给跨界/后续角色)"
        else:
            verdict = f"⚠️黄灯观望(估ES={es}，仅当词条高度协同或稀缺套才继续)"
    else:
        if has_k8:
            verdict = f"💎单条极值保底(估ES={es}，命中K8极值，建议锁定留作特化散件)"
        elif scarcity in ("scarce", "unknown") and es >= round(yellow[stage] - 1.0, 1):
            tag = f"{set_display_name(set_name)}，" if scarcity == "unknown" else ""
            verdict = f"⚠️稀缺套人工确认({tag}估ES={es}，距+{stage}黄线{yellow[stage]}差<=1.0分，稀缺保护)"
        else:
            verdict = _protect_unknown(f"❌红灯止损(估ES={es} < +{stage}黄线{yellow[stage]}，建议{disposal})")

    return _result(verdict, archetypes)


def recommend_reforge(items: list[dict]) -> list[dict]:
    """筛选优先重铸 Lv85 +15 优质胚，过滤 GS < 55 且 速 < 13 的低分装。"""
    cands = []
    for it in items:
        if effective_level(it) != 85:
            continue
        if int(it.get("enhance", 0)) != 15:
            continue
        if it.get("rank") not in ("Epic", "Heroic"):
            continue
        gs = it["_gs"] if "_gs" in it else calc_gs(it)
        spd = it["_spd"] if "_spd" in it else spd_sub(it)
        if gs < 55.0 and spd < 13.0:
            continue
        cands.append(it)
    return sorted(
        cands,
        key=lambda x: -((x["_spd"] if "_spd" in x else spd_sub(x)) * 2.5 + (x["_gs"] if "_gs" in x else calc_gs(x))),
    )


def _ui_signature(it: dict) -> tuple[str, str, str, int, str]:
    """游戏内背包图标外观签名：(套装, 部位, 品质, 强化等级, 主属性)。"""
    return (
        it.get("set", ""),
        it.get("gear", ""),
        it.get("rank", ""),
        int(it.get("enhance", 0)),
        (it.get("main") or {}).get("type", ""),
    )


def find_ui_collisions(candidates: list[dict], pool: list[dict]) -> list[tuple[tuple[str, str, str, int, str], int, int]]:
    """检测淘汰候选与未穿戴池中是否存在同外观签名（同套装+部位+品质+强化+主属）的 UI 碰撞风险。"""
    pool_counter = Counter(_ui_signature(it) for it in pool)
    cand_counter = Counter(_ui_signature(it) for it in candidates)
    collisions = []
    for sig, c_cnt in cand_counter.items():
        p_cnt = pool_counter[sig]
        if p_cnt >= 2:
            collisions.append((sig, c_cnt, p_cnt))
    return sorted(collisions, key=lambda x: (-x[1], -x[2], x[0]))


def is_p15_high_speed_protected(it: dict, profile: AccountProfile | None = None) -> bool:
    """判定 +15 装备是否命中高速保护线（当前速 >= 12 或重铸 Lv90 后达该部位动态保护速线）。"""
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late")
    spd = int(round(spd_sub(it)))
    _, _, ref_spd = estimate_reforged_lv90(it)
    slot_cut = prof.slot_speed_protect(it.get("gear", "Weapon"))
    return spd >= 12 or ref_spd >= slot_cut


def is_p15_scarce_slot_protected(it: dict, profile: AccountProfile | None = None) -> bool:
    """判定 +15 低分装是否属于稀缺套、未知新套装或稀缺缺位保底（如穿透速鞋、全号<=2件部位）。"""
    set_name = it.get("set", "")
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    scarcity = classify_scarcity(set_name, gear, profile=profile)
    if scarcity in ("unknown", "scarce"):
        return True
    if set_name in RELAXED_PLUS0_SETS and gear == "Boots" and main_type == "Speed":
        return True
    return False


def audit_inventory(items: list[dict], heroes: list[dict] | None = None) -> dict:
    """
    对完整导出装备列表执行结构审计（返回结构化结果，便于 CLI 打印与单元测试核验）：
    - 严禁把已锁定装（locked / l）归入任何可淘汰清单；
    - Lv85+15 按重铸 Lv90 后预期 ES 与速度判定淘汰线（随 AccountProfile 动态调整）；
    - 自动统计已锁定跳过件数、未知新套装与同外观 UI 碰撞提醒。
    """
    profile = AccountProfile.from_items(items)
    hids = {str(h.get("id", "")) for h in (heroes or [])}
    free = [i for i in items if str(i.get("ingameEquippedId", "")) not in hids]
    f15 = [i for i in free if int(i.get("enhance", 0)) == 15]
    locked_free = [i for i in free if is_locked(i)]
    unknown_sets = sorted({i.get("set", "") for i in items if is_unknown_set(i.get("set", ""))})

    old_trash: list[dict] = []
    old_keep: list[dict] = []
    old_locked_skipped: list[dict] = []

    lv85_low_cull: list[dict] = []
    lv85_mid_watch: list[dict] = []
    lv85_spd_protected: list[dict] = []
    lv85_scarce_protected: list[dict] = []
    lv85_locked_skipped: list[dict] = []
    lv85_mid_locked_skipped: list[dict] = []

    cull_es = profile.reforge_cull_es

    for it in f15:
        eff_lv = effective_level(it)
        gs = calc_gs(it)
        _, ref_es, ref_spd = estimate_reforged_lv90(it)
        locked = is_locked(it)
        high_spd = is_p15_high_speed_protected(it, profile)

        if eff_lv <= 80:
            is_low_old = (not high_spd) and gs < 60.0
            if is_low_old:
                if locked:
                    old_locked_skipped.append(it)
                elif is_unknown_set(it.get("set", "")):
                    old_keep.append(it)
                else:
                    old_trash.append(it)
            else:
                old_keep.append(it)
            continue

        if eff_lv >= 85:
            if high_spd:
                lv85_spd_protected.append(it)
                continue
            if ref_es < cull_es and ref_spd < 12:
                if locked:
                    lv85_locked_skipped.append(it)
                elif is_p15_scarce_slot_protected(it, profile):
                    lv85_scarce_protected.append(it)
                else:
                    lv85_low_cull.append(it)
            elif cull_es <= ref_es < (cull_es + 5.0) and ref_spd < 12:
                if locked:
                    lv85_mid_locked_skipped.append(it)
                else:
                    lv85_mid_watch.append(it)

    f0_free = [i for i in free if int(i.get("enhance", 0)) == 0]
    f0_spd: list[dict] = []
    f0_hi: list[dict] = []
    for it in f0_free:
        res = evaluate_piece(it, profile=profile)
        if res["verdict"].startswith("🔥"):
            f0_spd.append(it)
        elif res["verdict"].startswith("✅") and it.get("rank") == "Epic":
            f0_hi.append(it)

    all_cull_candidates = old_trash + lv85_low_cull
    collisions = find_ui_collisions(all_cull_candidates, free)

    return {
        "profile": profile,
        "free": free,
        "f15": f15,
        "locked_free": locked_free,
        "old_trash": old_trash,
        "old_keep": old_keep,
        "old_locked_skipped": old_locked_skipped,
        "lv85_low_cull": lv85_low_cull,
        "lv85_mid_watch": lv85_mid_watch,
        "lv85_spd_protected": lv85_spd_protected,
        "lv85_scarce_protected": lv85_scarce_protected,
        "lv85_locked_skipped": lv85_locked_skipped,
        "lv85_mid_locked_skipped": lv85_mid_locked_skipped,
        "f0_spd": f0_spd,
        "f0_hi": f0_hi,
        "collisions": collisions,
        "unknown_sets": unknown_sets,
    }


def parse_single_spec(spec: str) -> dict:
    rank_alias = {
        "红": "Epic", "传说": "Epic", "epic": "Epic",
        "紫": "Heroic", "英雄": "Heroic", "heroic": "Heroic",
        "蓝": "Rare", "稀有": "Rare", "rare": "Rare",
        "绿": "Good", "优秀": "Good", "good": "Good",
        "白": "Normal", "普通": "Normal", "normal": "Normal",
    }
    set_alias = {v: k for k, v in SET_ZH.items()}
    set_alias.update({
        "破灭套": "DestructionSet",
        "贯通套": "PenetrationSet",
        "保护套": "ProtectionSet",
        "逆袭套": "ReversalSet",
        "回击套": "RiposteSet",
    })
    gear_alias = {v: k for k, v in GEAR_ZH.items()}
    gear_alias["铠甲"] = "Armor"
    stat_alias = {
        "攻击%": "AttackPercent", "攻%": "AttackPercent",
        "生命%": "HealthPercent", "血%": "HealthPercent",
        "防御%": "DefensePercent", "防%": "DefensePercent",
        "固定攻": "Attack", "固攻": "Attack",
        "固定血": "Health", "固血": "Health",
        "固定防": "Defense", "固防": "Defense",
        "速度": "Speed", "速": "Speed",
        "暴击率%": "CriticalHitChancePercent", "暴击%": "CriticalHitChancePercent", "暴%": "CriticalHitChancePercent",
        "暴击伤害%": "CriticalHitDamagePercent", "爆伤%": "CriticalHitDamagePercent",
        "效果命中%": "EffectivenessPercent", "命中%": "EffectivenessPercent", "命%": "EffectivenessPercent",
        "效果抗性%": "EffectResistancePercent", "抗性%": "EffectResistancePercent", "抗%": "EffectResistancePercent",
    }
    kv = {}
    for token in spec.split():
        if "=" in token:
            k, v = token.split("=", 1)
            kv[k.strip().lower()] = v.strip()
    subs = []
    for pair in kv.get("subs", "").split(","):
        if ":" in pair:
            parts = pair.split(":")
            sk, sv = parts[0].strip(), parts[1].strip()
            entry = {"type": stat_alias.get(sk, sk), "value": float(sv.rstrip("%"))}
            if len(parts) >= 3 and parts[2].strip().isdigit():
                entry["rolls"] = int(parts[2].strip())
            subs.append(entry)

    raw_main = kv.get("main", "固定攻")
    if ":" in raw_main:
        mk, mv = raw_main.split(":", 1)
        main_type = stat_alias.get(mk.strip(), mk.strip())
        main_val = float(mv.strip().rstrip("%"))
    else:
        main_type = stat_alias.get(raw_main, raw_main)
        main_val = float(kv.get("main_val", 0) or 0)

    item = {
        "level": int(kv.get("lv", 85)),
        "rank": rank_alias.get(kv.get("rank", "红").lower(), kv.get("rank", "Epic")),
        "enhance": int(kv.get("enh", 0)),
        "set": set_alias.get(kv.get("set", "速度套"), kv.get("set", "SpeedSet")),
        "gear": gear_alias.get(kv.get("gear", "武器"), kv.get("gear", "Weapon")),
        "main": {"type": main_type, "value": main_val},
        "substats": subs,
    }
    if "code" in kv:
        item["code"] = kv["code"]
    if "locked" in kv or "l" in kv:
        item["locked"] = _as_bool(kv.get("locked", kv.get("l", False)))
    return item


def _require_export_json(path: str | None) -> str:
    target = (path or os.environ.get("E7_EXPORT_JSON", "")).strip()
    if not target or not os.path.isfile(target):
        print(
            "错误：未找到配装导出 JSON 文件。\n"
            "请通过 --json <路径> 指定，或先设置环境变量：\n"
            "  set E7_EXPORT_JSON=<你的导出JSON路径>\n"
            "若尚无最新快照，请先运行 e7_cli.py capture 实时抓包导出。"
        )
        raise SystemExit(2)
    return target


def _ensure_utf8_stdout() -> None:
    """避免 Windows GBK 控制台输出中文与状态图标时触发 UnicodeEncodeError。"""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _print_profile_header(profile: AccountProfile, fribbels_dir: str | None = None) -> None:
    stage_cn = STAGE_ZH.get(profile.stage, profile.stage)
    print(
        f"规则基线: v{RULE_VERSION} ({GAME_BASELINE}) | 账号练度: {stage_cn}({profile.stage}) | "
        f"Lv85+15中位GS={profile.median_gs_85plus_p15} | Lv90={profile.lv90_count}件"
    )
    print(
        f"动态阈值: +15重铸淘汰ES<{profile.reforge_cull_es} | +0严格度={profile.plus0_strictness_delta:+.1f} | "
        f"部位保护速线: 武{profile.slot_speed_protect('Weapon')}/头{profile.slot_speed_protect('Helmet')}/"
        f"衣{profile.slot_speed_protect('Armor')}/链{profile.slot_speed_protect('Necklace')}/"
        f"戒{profile.slot_speed_protect('Ring')}"
    )
    hd = check_herodata_freshness(fribbels_dir)
    if hd["found"] or hd["is_stale"]:
        print(f"元数据核验: {hd['message']}")


def run_eval(json_path: str | None, single: str = "", stage: str = "mid_late") -> int:
    _ensure_utf8_stdout()
    if single:
        prof = AccountProfile.for_stage(stage)
        it = parse_single_spec(single)
        res = evaluate_piece(it, profile=prof)
        lv_label = (
            f"Lv{res['effective_level']}(原Lv{it['level']})"
            if res["effective_level"] != it["level"]
            else f"Lv{it['level']}"
        )
        lock_tag = " [🔒已锁]" if res["locked"] else ""
        print(
            f"单件评估 [v{RULE_VERSION}/{GAME_BASELINE}/{STAGE_ZH.get(prof.stage, prof.stage)}] | "
            f"{lv_label}+{it['enhance']} {RANK_ZH.get(it['rank'], it['rank'])} "
            f"{set_display_name(it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}{lock_tag}"
        )
        print(f"  估算游戏ES={res['es']} | 副词条GS={res['gs']} | 副速={res['spd']} | 稀缺度={res['scarcity']}")
        if res["locked"] and res["verdict"].startswith("❌"):
            print(f"  决策: 🔒已锁定保护（严禁淘汰；原评估: {res['verdict']}）")
        else:
            print(f"  决策: {res['verdict']}")
        if res["archetypes"]:
            print(f"  跨界保底命中: {'；'.join(res['archetypes'])}")
        return 0

    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    items = d.get("items", [])
    profile = AccountProfile.from_items(items)
    hids = {str(h["id"]) for h in d.get("heroes", [])}
    wip = [i for i in items if 0 < int(i.get("enhance", 0)) < 15]
    f0 = [i for i in items if int(i.get("enhance", 0)) == 0 and str(i.get("ingameEquippedId", "")) not in hids]

    _print_profile_header(profile)
    print(f"=== 1. 强化半成品（+1 ~ +12）逐件止损评估：共 {len(wip)} 件 ===")
    for it in sorted(wip, key=lambda x: (-int(x.get("enhance", 0)), -est_ingame_es(x))):
        r = evaluate_piece(it, profile=profile)
        arch = f" | 跨界:{'/'.join(r['archetypes'])}" if r["archetypes"] else ""
        r_cn = RANK_ZH.get(it.get("rank", ""), it.get("rank", ""))
        s_cn = set_display_name(it.get("set", ""))
        g_cn = GEAR_ZH.get(it.get("gear", ""), it.get("gear", ""))
        lv_show = r["effective_level"]
        verdict_show = (
            f"🔒已锁定保护(跳过淘汰; 原判:{r['verdict']})"
            if (r["locked"] and r["verdict"].startswith("❌"))
            else r["verdict"]
        )
        print(f"  +{it['enhance']:2d} Lv{lv_show} {r_cn} {s_cn}{g_cn:4s} ES≈{r['es']:4.1f} 速={r['spd']:2d} -> {verdict_show}{arch}")

    c: Counter[str] = Counter()
    locked_f0_skipped = 0
    for it in f0:
        r = evaluate_piece(it, profile=profile)
        if r["locked"] and r["verdict"].startswith("❌"):
            locked_f0_skipped += 1
            c["🔒已锁定跳过淘汰"] += 1
        else:
            c[r["verdict"].split("(")[0]] += 1
    print(f"\n=== 2. 导出背包 +0 胚子分类统计：共 {len(f0)} 件（已锁保护跳过淘汰 {locked_f0_skipped} 件） ===")
    for k, v in c.most_common():
        print(f"  {k}: {v} 件")
    return 0


def run_audit(json_path: str | None, fribbels_dir: str | None = None) -> int:
    _ensure_utf8_stdout()
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)

    report = audit_inventory(d.get("items", []), d.get("heroes", []))
    profile: AccountProfile = report["profile"]
    free = report["free"]
    f15 = report["f15"]
    locked_free = report["locked_free"]
    old_trash = report["old_trash"]
    old_keep = report["old_keep"]
    old_locked_skipped = report["old_locked_skipped"]
    lv85_low_cull = report["lv85_low_cull"]
    lv85_mid_watch = report["lv85_mid_watch"]
    lv85_spd_protected = report["lv85_spd_protected"]
    lv85_scarce_protected = report["lv85_scarce_protected"]
    lv85_locked_skipped = report["lv85_locked_skipped"]
    f0_spd = report["f0_spd"]
    f0_hi = report["f0_hi"]
    collisions = report["collisions"]
    unknown_sets = report["unknown_sets"]

    cull_es = profile.reforge_cull_es
    total_locked_cull_skipped = len(old_locked_skipped) + len(lv85_locked_skipped)

    print(f"=== 背包科学审计报告 ({os.path.basename(src)}) ===")
    _print_profile_header(profile, fribbels_dir=fribbels_dir)
    if unknown_sets:
        print(f"⚠️ 发现未知新套装 ID（已自动归入稀缺保护，请核对官方版本更新）: {', '.join(unknown_sets)}")
    print(f"导出未穿戴总数: {len(free)} (其中 +15: {len(f15)}，已锁定保护: {len(locked_free)})")
    print(
        f"1. 旧等级(<=80级)未锁低分无高速 +15 可淘汰: {len(old_trash)} 件"
        f"（高速/高分旧装保留 {len(old_keep)} 件；已锁定跳过 {len(old_locked_skipped)} 件）"
    )
    print(
        f"2. 85+级未锁终生低分 +15 (重铸后ES<{cull_es} 且无高速/稀缺保底): {len(lv85_low_cull)} 件"
        f"（高速保护 {len(lv85_spd_protected)} 件；稀缺/缺位保护 {len(lv85_scarce_protected)} 件；已锁定跳过 {len(lv85_locked_skipped)} 件）"
    )
    print(f"3. 85+级未锁重铸边缘 +15 (重铸后ES {cull_es}-{cull_es + 4.9:.1f} 且无高速): {len(lv85_mid_watch)} 件")
    print(f"4. 必留 +0 赌速金矿 (符合轨道B起赌线) : {len(f0_spd)} 件")
    print(f"5. 必留 +0 高分红胚 (符合轨道A绿线)   : {len(f0_hi)} 件")
    print(f"6. 已锁定跳过件数汇总: 未穿戴已锁 {len(locked_free)} 件（其中直接拦截免淘汰 +15 共 {total_locked_cull_skipped} 件）")

    if collisions:
        total_col_cands = sum(c_cnt for _, c_cnt, _ in collisions)
        print(
            f"7. UI 碰撞风险提醒 (同套装+部位+品质+强化+主属): 共 {len(collisions)} 组"
            f"（涉及 {total_col_cands} 件淘汰候选），人工定位时务必核对副词条防误删："
        )
        for (sname, gear, rank, enh, mtype), c_cnt, p_cnt in collisions[:10]:
            print(
                f"   - {set_display_name(sname)}{GEAR_ZH.get(gear, gear)}"
                f"({RANK_ZH.get(rank, rank)}+{enh}/{STAT_ZH.get(mtype, mtype)}): "
                f"淘汰候选 {c_cnt} 件 / 未穿戴同类共 {p_cnt} 件"
            )
    else:
        print("7. UI 碰撞风险提醒 (同套装+部位+品质+强化+主属): 无碰撞风险")
    return 0


def run_analyze(json_path: str | None, fribbels_dir: str | None = None, top_n: int = 15) -> int:
    _ensure_utf8_stdout()
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    herodata, zh_map = load_fribbels_meta(fribbels_dir)
    cn = lambda name: zh_map.get(name, name)

    heroes = d.get("heroes", [])
    items = d.get("items", [])
    profile = AccountProfile.from_items(items)
    hero_by_id = {str(h.get("id")): h for h in heroes}
    hero_items = defaultdict(list)
    for it in items:
        it["_gs"] = calc_gs(it)
        it["_spd"] = spd_sub(it)
        it["_eff_lv"] = effective_level(it)
        eid = str(it.get("ingameEquippedId", ""))
        if eid in hero_by_id:
            hero_items[eid].append(it)

    full_eq = [h for h in heroes if len(hero_items[str(h.get("id"))]) == 6]
    p15 = [i for i in items if int(i.get("enhance", 0)) == 15]
    print(f"=== 《第七史诗》全中文账号体检 ({os.path.basename(src)}) ===")
    _print_profile_header(profile, fribbels_dir=fribbels_dir)
    print(f"英雄总数: {len(heroes)} | 满6件穿戴: {len(full_eq)} | 装备总数: {len(items)} (+15: {len(p15)})")
    print(
        f"+15 装分分布: GS>=75({sum(1 for i in p15 if i['_gs'] >= 75)}) / "
        f"70-74.9({sum(1 for i in p15 if 70 <= i['_gs'] < 75)}) / "
        f"65-69.9({sum(1 for i in p15 if 65 <= i['_gs'] < 70)}) / "
        f"60-64.9({sum(1 for i in p15 if 60 <= i['_gs'] < 65)})"
    )

    print("\n--- 套装分布 Top12 (总 / +15) ---")
    sc = Counter(i.get("set", "Unknown") for i in items)
    sc15 = Counter(i.get("set", "Unknown") for i in p15)
    for k, v in sc.most_common(12):
        print(f"  {set_display_name(k):8s}: {v:4d} (+15: {sc15[k]:4d})")

    print("\n--- 理论最高一速潜力（各非鞋部位 Top1 速度件） ---")
    slots = ["Weapon", "Helmet", "Armor", "Necklace", "Ring"]
    best_all, best_sp = {}, {}
    for sl in slots:
        cands = sorted([i for i in items if i.get("gear") == sl], key=lambda x: -x["_spd"])
        cands_sp = sorted([i for i in items if i.get("gear") == sl and i.get("set") == "SpeedSet"], key=lambda x: -x["_spd"])
        best_all[sl] = cands[0]["_spd"] if cands else 0
        best_sp[sl] = cands_sp[0]["_spd"] if cands_sp else 0
        if cands:
            top = cands[0]
            owner = hero_by_id.get(str(top.get("ingameEquippedId", "")))
            owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(top) else "背包闲置")
            pve_tag = " [🔒PvE保护]" if owner and owner.get("name") in DEFAULT_PVE_PROTECTED else ""
            print(f"  {GEAR_ZH[sl]}: {int(top['_spd'])}速 Lv{top['_eff_lv']} {set_display_name(top['set'])} <- {owner_cn}{pve_tag}")

    max_gear_spd = 0
    for off in slots + ["Boots"]:
        tot = 45 + sum(best_all[sl] if sl == off else best_sp[sl] for sl in slots)
        max_gear_spd = max(max_gear_spd, tot)
    print(f"  -> 速度套+45速鞋理论上限: 岚(129基)={int(129*1.25+max_gear_spd)} | 新月露娜(124基)={int(124*1.25+max_gear_spd)} | 支配者莉莉亚斯(121基)={int(121*1.25+max_gear_spd)}")

    free_gems = sorted(
        [i for i in items if str(i.get("ingameEquippedId", "")) not in hero_by_id and (i["_gs"] >= 65 or i["_spd"] >= 15)],
        key=lambda x: (-x["_spd"], -x["_gs"]),
    )
    print(f"\n--- 背包闲置极品 (GS>=65 或 速>=15): 共 {len(free_gems)} 件，展示前 {min(top_n, len(free_gems))} 件 ---")
    for i in free_gems[:top_n]:
        loc = "保管箱" if is_in_storage(i) else "背包"
        print(
            f"  [{loc}] Lv{i['_eff_lv']}+{i['enhance']:2d} {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])}"
            f"({STAT_ZH.get(i['main']['type'], i['main']['type'])}) GS={i['_gs']:4.1f} 速={int(i['_spd']):2d}"
        )

    unref = recommend_reforge(items)
    print(f"\n--- 优先重铸 Lv85 +15 优质胚 (过滤 GS<55 且 速<13): 共 {len(unref)} 件，展示前 {min(10, len(unref))} 件 ---")
    for i in unref[:10]:
        owner = hero_by_id.get(str(i.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(i) else "背包闲置")
        print(f"  {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} GS={i['_gs']:4.1f} 速={int(i['_spd']):2d} <- {owner_cn}")

    if herodata:
        unbuilt_ml5 = []
        for h in heroes:
            m = herodata.get(h.get("name", ""))
            if m and m.get("rarity") == 5 and m.get("attribute") in ("light", "dark") and len(hero_items[str(h.get("id"))]) == 0:
                unbuilt_ml5.append(cn(h["name"]))
        if unbuilt_ml5:
            print(f"\n--- 未穿装光暗 5★ ({len(unbuilt_ml5)}): {'、'.join(sorted(set(unbuilt_ml5)))} ---")
    return 0
