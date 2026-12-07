#!/usr/bin/env python3
"""
《第七史诗》全简体中文账号体检、强化止损（+0/+3/+6/+9/+12）与 K1–K8 跨界角色保底引擎。
（已按 1,354 件实盘回测红队修订版规则校准）
"""

import json
import os
import sys
from collections import Counter, defaultdict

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
# +0 放宽至 25 分的稀缺高价值套装
RELAXED_PLUS0_SETS = {"ImmunitySet", "TorrentSet", "PenetrationSet"}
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

# 同向协同词条簇（用于单固定值 85 红 3 条同向校验与 +0 协同判定）
COHESIVE_STAT_CLUSTERS = (
    {"AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 纯输出
    {"HealthPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 血核双暴
    {"DefensePercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed"},  # 防核双暴
    {"AttackPercent", "HealthPercent", "DefensePercent", "Speed"},  # 无暴攻肉
    {"HealthPercent", "DefensePercent", "Speed", "EffectivenessPercent"},  # 控场/命中辅助
    {"HealthPercent", "DefensePercent", "Speed", "EffectResistancePercent"},  # 抗性奶/坦克
    {"AttackPercent", "EffectivenessPercent", "Speed"},  # 命中引爆/Debuff输出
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

# 默认 PvE 讨伐/远征/裂痕保护名单（未逐一核对现役编队前默认不动）
DEFAULT_PVE_PROTECTED = {
    "Sigret", "Furious", "Muwi", "Brieg", "Seaside Bellona", "Bellona",
    "Straze", "Vivian", "Cermia", "Immortal Wukong", "Cecilia",
    "Watcher Schuri", "Mascot Hazel", "Tamarinne", "Iseria", "Roana",
    "Adventurer Ras", "Sinful Angelica", "Commander Lorina", "Angelic Montmorancy",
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


def is_in_storage(it: dict) -> bool:
    """准确判断装备是否位于装备保管箱（以布尔字段 storage 为准，避免字符串误判）。"""
    val = it.get("storage", False)
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return False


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
    return 1


def _explicit_stat_rolls(it: dict, stat_type: str) -> int | None:
    """若导出数据显式携带指定词条 rolls，则返回整数跳数，否则返回 None。"""
    for s in it.get("substats", []):
        if s.get("type") == stat_type and s.get("rolls") is not None:
            return int(s["rolls"])
    return None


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
    """校验右三件百分比主属性是否与目标词条方向兼容。"""
    if gear not in ("Necklace", "Ring", "Boots"):
        return True
    if main_type == "Speed":
        return True
    if main_type in PERCENT_MAIN_STATS:
        return main_type in cluster
    return False


def has_three_cohesive_non_flat(it: dict) -> bool:
    """单固定值 85 红校验：其余 3 条非固定副词条必须同向协同（且与右三件主属兼容）。"""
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


def _track_a_thresholds(it: dict, eff_lv: int) -> tuple[dict[int, int], dict[int, int]]:
    """计算轨道 A 绿灯 / 黄灯阈值（严格遵循品质判断优先于等级判断）。"""
    rank = it.get("rank", "Epic")
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")

    if rank == "Heroic":
        green = {0: 22, 3: 32, 6: 43, 9: 54, 12: 66, 15: 80}
        yellow = {0: 22, 3: 32, 6: 43, 9: 54, 12: 66, 15: 78}
        return green, yellow

    if eff_lv >= 88:
        green = {0: 29, 3: 40, 6: 52, 9: 64, 12: 76, 15: 90}
        yellow = {0: 27, 3: 37, 6: 48, 9: 60, 12: 72, 15: 84}
        return green, yellow

    # 85 级传说红装（含 <=85 红装）：+0 区分稀缺套/速度鞋(25)、有协同(26)、无协同普通套(28)
    if set_name in RELAXED_PLUS0_SETS or (gear == "Boots" and main_type == "Speed"):
        cut0 = 25
    elif has_plus0_synergy(it):
        cut0 = 26
    else:
        cut0 = 28

    green = {0: cut0, 3: 38, 6: 49, 9: 60, 12: 71, 15: 85}
    yellow = {0: cut0, 3: 35, 6: 45, 9: 56, 12: 67, 15: 80}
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

    # K1–K7 双门槛：阶段 >= +6 + 达黄灯分 + 无强冲突/固值右三/命抗分叉 + 套装/主属兼容 + 核心单条阈值
    if stage >= 6 and es >= yellow_cut and not flat_right and not strong_conflict and not has_eff_res_fork(it, eff_lv):
        if stage >= 12:
            core_cut = 20.0
        elif stage >= 9:
            core_cut = 16.0
        else:
            core_cut = 12.0

        # K1 必暴核（高攻 + 爆伤 + 血/防，零暴击）：排除暴击套及暴击/抗性/命中主属
        if (
            cr == 0
            and max(atk, cd) >= core_cut
            and (atk + cd) >= max(22.0, core_cut + 6.0)
            and set_name != "CriticalSet"
            and (not is_right or main_type not in ("CriticalHitChancePercent", "EffectResistancePercent", "EffectivenessPercent"))
        ):
            hits.append("K1必暴核(午时戏水芙兰/暗扇/暗肯)")

        # K2 无暴攻核/引爆（高攻 + 血/防 + 速/命/抗，零双暴）：排除双暴套与双暴主属
        if (
            cr == 0
            and cd == 0
            and atk >= core_cut
            and (hp + df + spd * 2 + eff + res) >= 18.0
            and set_name not in ("CriticalSet", "DestructionSet")
            and (not is_right or main_type not in ("CriticalHitChancePercent", "CriticalHitDamagePercent"))
        ):
            hits.append("K2无暴攻核/引爆(镇魂萝安纳/南国伊赛丽亚/烈焰卡瓦朱)")

        # K3 血核双暴（高生命% + 双暴，零攻击）：排除攻击套/激流套及攻/命/抗主属
        if (
            atk == 0
            and hp >= core_cut
            and (cr * 1.6 + cd * 1.14) >= 16.0
            and set_name not in ("AttackSet", "TorrentSet")
            and (not is_right or main_type not in ("AttackPercent", "EffectResistancePercent", "EffectivenessPercent"))
        ):
            hits.append("K3血核双暴(赫尔赛蒂/小泡芙/魔勒/末日萝菲)")

        # K4 防核体系（高防御% + 双暴，或高防 + 血 + 抗无双暴）：排除攻击套/激流套及攻/命中主属
        k4_crit = (cr * 1.6 + cd * 1.14) >= 16.0
        k4_tank = (hp + res) >= 18.0
        k4_main_ok = not is_right or (
            main_type not in ("AttackPercent", "EffectivenessPercent")
            and (k4_crit or main_type not in ("CriticalHitChancePercent", "CriticalHitDamagePercent"))
        )
        if df >= core_cut and (k4_crit or k4_tank) and set_name not in ("AttackSet", "TorrentSet") and k4_main_ok:
            hits.append("K4防核体系(深渊优芬妮/狮心王/艾莉雅)")

        # K5 命中输出（攻/双暴/速跳出高命中）：排除抗性套与抗性主属
        if (
            eff >= core_cut
            and (spd >= 6.0 or atk >= 12.0 or (cr * 1.6 + cd * 1.14) >= 14.0)
            and set_name != "ResistSet"
            and (not is_right or main_type != "EffectResistancePercent")
        ):
            hits.append("K5命中输出(智武/佛里蒂丝/水扇/暗飞剑)")

        # K6 抗性反手（攻/双暴/防/血跳出高抗性）：排除命中套/弱化套/激流套与命中主属
        if (
            res >= core_cut
            and (atk >= 12.0 or df >= 12.0 or hp >= 12.0 or cd >= 12.0)
            and set_name not in ("HitSet", "WeakeningSet", "TorrentSet")
            and (not is_right or main_type != "EffectivenessPercent")
        ):
            hits.append("K6抗性反手(暗肯/艾莉雅/不灭悟空/光瑞儿/海香璐璐卡)")

        # K7 输出套全肉散件（毁灭/暴击/穿透/攻击/激流/全力套跳高血防速抗）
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


def _evaluate_track_b(it: dict, eff_lv: int, stage: int, spd: float) -> tuple[str | None, bool]:
    """
    轨道 B（赌一速防误杀修订）：
    - 所有鞋子（Boots）均不进轨道 B；
    - <=Lv84 的 +0 胚子仅 4 速红/紫允许进入；
    - 右三件固定主属仅 4 速起、+3 不跳速即止，一旦 +9 >= 11 或 +12 >= 13 绝不止损；
    - 85 速度套红：+0>=3 / +3>=6 / +6>=8 / +9>=10 / +12>=12；
    - 85 非速度红：+0>=4（武/头放宽至3）/ +3>=7 / +6>=10 / +9>=12 / +12>=14；
    - 85 紫装：武/头放开 3 速起赌（+3>=6 / +6>=9 / +9>=12），其他非鞋部位仅 4 速起（+3>=7 / +6>=11 / +9>=14）。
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

    if rank == "Epic":
        if is_speed_set:
            spd_cuts = {0: 3, 3: 6, 6: 8, 9: 10, 12: 12, 15: 15}
        else:
            spd_cuts = {0: 3 if is_wh else 4, 3: 7, 6: 10, 9: 12, 12: 14, 15: 16}
    else:
        # 英雄紫装：武/头放开 3 速起赌，其余非鞋部位仅 4 速起
        if is_wh:
            spd_cuts = {0: 3, 3: 6, 6: 9, 9: 12, 12: 12, 15: 14}
        else:
            spd_cuts = {0: 4, 3: 7, 6: 11, 9: 14, 12: 14, 15: 15}

    cut = 4 if (eff_lv <= 84 and stage == 0) else spd_cuts[stage]
    if spd >= cut:
        return f"🔥赌速达标(当前{int(spd)}速 >= +{stage}红线{cut}速)", False
    return None, False


def _disposal_hint(enh: int, eff_lv: int) -> str:
    """Origin 真实废胚处理建议：+0 Lv85 垃圾萃取，+3~+12 失败废胚出售换金币+强化粉。"""
    if enh == 0:
        return "萃取" if eff_lv >= 85 else "出售或萃取"
    return "出售换金币+强化粉"


def evaluate_piece(it: dict) -> dict:
    """按双轨止损红线（轨道 A 常规高分 / 轨道 B 赌一速）+ 协同校验 + K1–K8 跨界保底评估单件装备。"""
    eff_lv = effective_level(it)
    rank = it.get("rank", "Epic")
    enh = int(it.get("enhance", 0))
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    gs = calc_gs(it)
    es = est_ingame_es(it)
    spd = spd_sub(it)
    stage = 15 if enh >= 15 else (enh // 3) * 3
    disposal = _disposal_hint(enh, eff_lv)

    # 1. 品质判断优先于等级判断：蓝/绿/白装直接止损
    if rank not in ("Epic", "Heroic"):
        return {
            "verdict": f"❌止损(品质为{RANK_ZH.get(rank, rank)}装，直接淘汰，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    # 2. 轨道 B 赌速判定（所有鞋子不进轨道 B）
    spd_verdict, hard_protected_flat = _evaluate_track_b(it, eff_lv, stage, spd)

    # 3. <=Lv84 的 +0 胚子除 4 速赌速红/紫（非鞋）外直接止损
    if eff_lv <= 84 and enh == 0:
        if spd_verdict:
            return {
                "verdict": f"{spd_verdict}，优先继续强化",
                "es": es,
                "gs": gs,
                "spd": int(spd),
                "effective_level": eff_lv,
                "archetypes": [],
            }
        return {
            "verdict": f"❌止损(Lv{eff_lv}<=84的+0胚子且无4速赌速，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    # 4. 右三件固定主属性拦截（+9>=11 / +12>=13 绝不止损）
    flat_right = gear in ("Necklace", "Ring", "Boots") and main_type in FLAT_SUBS
    if flat_right:
        if spd_verdict:
            suffix = "，必须锁定继续强化" if hard_protected_flat else "，优先继续强化"
            return {
                "verdict": f"{spd_verdict}{suffix}",
                "es": es,
                "gs": gs,
                "spd": int(spd),
                "effective_level": eff_lv,
                "archetypes": [],
            }
        return {
            "verdict": f"❌止损(右三件固值主属且未达赌速线，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    # 5. 套装 × 主属性强冲突拦截（无 4 速赌速直接止损）
    if is_strong_set_main_conflict(set_name, main_type):
        has_4spd_gamble = bool(spd_verdict) and (spd >= 4 if stage == 0 else True)
        if has_4spd_gamble:
            return {
                "verdict": f"{spd_verdict}，优先继续强化",
                "es": es,
                "gs": gs,
                "spd": int(spd),
                "effective_level": eff_lv,
                "archetypes": [],
            }
        set_cn = SET_ZH.get(set_name, set_name)
        main_cn = STAT_ZH.get(main_type, main_type)
        return {
            "verdict": f"❌止损(套装与主属强冲突：{set_cn}配{main_cn}且无4速赌速，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    green, yellow = _track_a_thresholds(it, eff_lv)
    archetypes = detect_cross_archetypes(it, yellow_cut=yellow[stage])
    has_k8 = any("K8" in a for a in archetypes)

    # 6. 轨道 B 达标直接优先继续强化
    if spd_verdict:
        return {
            "verdict": f"{spd_verdict}，优先继续强化",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": archetypes,
        }

    # 7. 双固定值副词条无赌速直接止损
    flat_sub_count = sum(1 for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)
    if flat_sub_count >= 2:
        return {
            "verdict": f"❌止损(双固定值副词条且无赌速，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    # 8. +6 及以上命中与抗性双向跳点分叉止损（禁止 +0 一票否决）
    if has_eff_res_fork(it, eff_lv) and not has_k8:
        return {
            "verdict": f"❌止损(命中与抗性双向分叉：+{stage}命/抗均有跳点 rolls>=2，建议{disposal})",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": [],
        }

    # 9. 单固定值 85 红：须其余 3 条同向协同且达 ES 绿线（除非命中 K8 极值）
    if flat_sub_count == 1 and rank == "Epic" and eff_lv <= 85 and not has_k8:
        if not has_three_cohesive_non_flat(it):
            return {
                "verdict": f"❌止损(单固定值85红其余3条未同向协同，建议{disposal})",
                "es": es,
                "gs": gs,
                "spd": int(spd),
                "effective_level": eff_lv,
                "archetypes": [],
            }
        if es < green[stage]:
            return {
                "verdict": f"❌止损(单固定值85红估ES={es} < +{stage}绿线{green[stage]}，建议{disposal})",
                "es": es,
                "gs": gs,
                "spd": int(spd),
                "effective_level": eff_lv,
                "archetypes": [],
            }

    # 10. 轨道 A 绿/黄/红灯 + K1–K8 跨界保底裁决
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
        else:
            verdict = f"❌红灯止损(估ES={es} < +{stage}黄线{yellow[stage]}，建议{disposal})"

    return {
        "verdict": verdict,
        "es": es,
        "gs": gs,
        "spd": int(spd),
        "effective_level": eff_lv,
        "archetypes": archetypes,
    }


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


def run_eval(json_path: str | None, single: str = "") -> int:
    _ensure_utf8_stdout()
    if single:
        it = parse_single_spec(single)
        res = evaluate_piece(it)
        lv_label = (
            f"Lv{res['effective_level']}(原Lv{it['level']})"
            if res["effective_level"] != it["level"]
            else f"Lv{it['level']}"
        )
        print(
            f"单件评估 | {lv_label}+{it['enhance']} "
            f"{RANK_ZH.get(it['rank'], it['rank'])} "
            f"{SET_ZH.get(it['set'], it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}"
        )
        print(f"  估算游戏ES={res['es']} | 副词条GS={res['gs']} | 副速={res['spd']}")
        print(f"  决策: {res['verdict']}")
        if res["archetypes"]:
            print(f"  跨界保底命中: {'；'.join(res['archetypes'])}")
        return 0

    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    hids = {str(h["id"]) for h in d.get("heroes", [])}
    wip = [i for i in d.get("items", []) if 0 < int(i.get("enhance", 0)) < 15]
    f0 = [i for i in d.get("items", []) if int(i.get("enhance", 0)) == 0 and str(i.get("ingameEquippedId", "")) not in hids]

    print(f"=== 1. 强化半成品（+1 ~ +12）逐件止损评估：共 {len(wip)} 件 ===")
    for it in sorted(wip, key=lambda x: (-int(x.get("enhance", 0)), -est_ingame_es(x))):
        r = evaluate_piece(it)
        arch = f" | 跨界:{'/'.join(r['archetypes'])}" if r["archetypes"] else ""
        r_cn = RANK_ZH.get(it.get("rank", ""), it.get("rank", ""))
        s_cn = SET_ZH.get(it.get("set", ""), it.get("set", ""))
        g_cn = GEAR_ZH.get(it.get("gear", ""), it.get("gear", ""))
        lv_show = r["effective_level"]
        print(f"  +{it['enhance']:2d} Lv{lv_show} {r_cn} {s_cn}{g_cn:4s} ES≈{r['es']:4.1f} 速={r['spd']:2d} -> {r['verdict']}{arch}")

    c = Counter()
    for it in f0:
        r = evaluate_piece(it)
        c[r["verdict"].split("(")[0]] += 1
    print(f"\n=== 2. 导出背包 +0 胚子分类统计：共 {len(f0)} 件 ===")
    for k, v in c.most_common():
        print(f"  {k}: {v} 件")
    return 0


def run_audit(json_path: str | None) -> int:
    _ensure_utf8_stdout()
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    hids = {str(h["id"]) for h in d.get("heroes", [])}
    free = [i for i in d.get("items", []) if str(i.get("ingameEquippedId", "")) not in hids]
    f15 = [i for i in free if int(i.get("enhance", 0)) == 15]

    old_trash = [i for i in f15 if effective_level(i) <= 80 and spd_sub(i) < 13 and calc_gs(i) < 60]
    old_keep = [i for i in f15 if effective_level(i) <= 80 and (spd_sub(i) >= 13 or calc_gs(i) >= 60)]
    lv85_low = [i for i in f15 if effective_level(i) >= 85 and calc_gs(i) < 50 and spd_sub(i) < 13]
    lv85_mid = [i for i in f15 if effective_level(i) >= 85 and 50 <= calc_gs(i) < 55 and spd_sub(i) < 13]

    f0_free = [i for i in free if int(i.get("enhance", 0)) == 0]
    f0_spd = [i for i in f0_free if evaluate_piece(i)["verdict"].startswith("🔥")]
    f0_hi = [
        i for i in f0_free
        if evaluate_piece(i)["verdict"].startswith("✅") and i.get("rank") == "Epic"
    ]

    print(f"=== 背包科学审计报告 ({os.path.basename(src)}) ===")
    print(f"导出未穿戴总数: {len(free)} (其中 +15: {len(f15)})")
    print(f"1. 旧等级(<=80级)低分无高速 +15 可淘汰: {len(old_trash)} 件（高分/高速旧装需保留 {len(old_keep)} 件）")
    print(f"2. 85+级极低分 +15 (GS<50 且速<13)   : {len(lv85_low)} 件")
    print(f"3. 85+级偏低分 +15 (GS 50-54.9)       : {len(lv85_mid)} 件")
    print(f"4. 必留 +0 赌速金矿 (符合轨道B起赌线) : {len(f0_spd)} 件")
    print(f"5. 必留 +0 高分红胚 (符合轨道A绿线)   : {len(f0_hi)} 件")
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
        print(f"  {SET_ZH.get(k, k):8s}: {v:4d} (+15: {sc15[k]:4d})")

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
            print(f"  {GEAR_ZH[sl]}: {int(top['_spd'])}速 Lv{top['_eff_lv']} {SET_ZH.get(top['set'], top['set'])} <- {owner_cn}{pve_tag}")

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
            f"  [{loc}] Lv{i['_eff_lv']}+{i['enhance']:2d} {SET_ZH.get(i['set'], i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])}"
            f"({STAT_ZH.get(i['main']['type'], i['main']['type'])}) GS={i['_gs']:4.1f} 速={int(i['_spd']):2d}"
        )

    unref = recommend_reforge(items)
    print(f"\n--- 优先重铸 Lv85 +15 优质胚 (过滤 GS<55 且 速<13): 共 {len(unref)} 件，展示前 {min(10, len(unref))} 件 ---")
    for i in unref[:10]:
        owner = hero_by_id.get(str(i.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(i) else "背包闲置")
        print(f"  {SET_ZH.get(i['set'], i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} GS={i['_gs']:4.1f} 速={int(i['_spd']):2d} <- {owner_cn}")

    if herodata:
        unbuilt_ml5 = []
        for h in heroes:
            m = herodata.get(h.get("name", ""))
            if m and m.get("rarity") == 5 and m.get("attribute") in ("light", "dark") and len(hero_items[str(h.get("id"))]) == 0:
                unbuilt_ml5.append(cn(h["name"]))
        if unbuilt_ml5:
            print(f"\n--- 未穿装光暗 5★ ({len(unbuilt_ml5)}): {'、'.join(sorted(set(unbuilt_ml5)))} ---")
    return 0
