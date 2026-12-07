#!/usr/bin/env python3
"""
《第七史诗》全简体中文账号体检、强化止损（+0/+3/+6/+9/+12）与 K1–K8 跨界角色保底引擎。
"""

import json
import os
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


def est_ingame_es(it: dict) -> float:
    """估算游戏内显示装备分数（ES）：副词条分(GS) + 强化奖励分（实机校准）。"""
    gs = calc_gs(it)
    enh = int(it.get("enhance", 0))
    bonus = 25.0 if enh >= 15 else 4.0 + enh * (16.0 / 12.0)
    return round(gs + bonus, 1)


def detect_cross_archetypes(it: dict) -> list[str]:
    """检测 K1–K8 跨界与未来角色保底原型。"""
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

    if cr == 0 and (atk >= 12 or cd >= 12) and (atk + cd >= 20):
        hits.append("K1必暴核(午时戏水芙兰/暗扇/暗肯)")
    if cr == 0 and cd == 0 and atk >= 14 and (hp + df + spd * 2 + eff + res >= 18):
        hits.append("K2无暴攻核/引爆(镇魂萝安纳/南国伊赛丽亚/烈焰卡瓦朱)")
    if hp >= 14 and (cr * 1.6 + cd * 1.14 >= 16) and atk == 0:
        hits.append("K3血核双暴(赫尔赛蒂/小泡芙/魔勒/末日萝菲)")
    if df >= 14 and ((cr * 1.6 + cd * 1.14 >= 16) or (hp + res >= 18)):
        hits.append("K4防核体系(深渊优芬妮/狮心王/艾莉雅)")
    if eff >= 14 and (spd >= 6 or atk >= 12 or cr * 1.6 + cd * 1.14 >= 14):
        hits.append("K5命中输出(智武/佛里蒂丝/水扇/暗飞剑)")
    if res >= 14 and (atk >= 12 or df >= 12 or hp >= 12 or cd >= 12):
        hits.append("K6抗性反手(暗肯/艾莉雅/不灭悟空/光瑞儿/海香璐璐卡)")
    if it.get("set") in ("DestructionSet", "CriticalSet", "PenetrationSet", "AttackSet", "TorrentSet"):
        if (hp + df + res + eff) >= 26 and (hp >= 12 or df >= 12):
            hits.append("K7输出套全肉散件(赫尔赛蒂/小小赛娜/龙伴赛娜)")
    max_pct = max([atk, hp, df, eff, res], default=0.0)
    if max_pct >= 28 or cd >= 24 or cr >= 18 or spd >= 16:
        hits.append("K8单条极值怪(未来特化神散件)")
    return hits


def evaluate_piece(it: dict) -> dict:
    """按双轨止损红线（轨道 A 常规高分 / 轨道 B 赌一速）+ K1–K8 跨界保底评估单件装备。"""
    lv = int(it.get("level", 85))
    rank = it.get("rank", "Epic")
    enh = int(it.get("enhance", 0))
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    is_speed_set = it.get("set") == "SpeedSet"
    gs = calc_gs(it)
    es = est_ingame_es(it)
    spd = spd_sub(it)
    archetypes = detect_cross_archetypes(it)
    stage = 15 if enh >= 15 else (enh // 3) * 3

    spd_verdict = None
    if gear != "Boots" or main_type != "Speed":
        if rank == "Epic":
            spd_cuts = {
                0: 3 if is_speed_set else 4,
                3: 6 if is_speed_set else 7,
                6: 9 if is_speed_set else 10,
                9: 12 if is_speed_set else 14,
                12: 15 if is_speed_set else 16,
                15: 17,
            }
        else:
            spd_cuts = {0: 4, 3: 7, 6: 11, 9: 14, 12: 14, 15: 15}
        if spd >= spd_cuts[stage]:
            spd_verdict = f"🔥赌速达标(当前{int(spd)}速 >= +{stage}红线{spd_cuts[stage]}速)"

    flat_right = gear in ("Necklace", "Ring", "Boots") and main_type in ("Attack", "Health", "Defense")
    if flat_right and not spd_verdict:
        return {
            "verdict": "❌止损(右三件固值主属且未达赌速线)",
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "archetypes": [],
        }

    if lv >= 88:
        green = {0: 29, 3: 40, 6: 52, 9: 64, 12: 76, 15: 90}
        yellow = {0: 27, 3: 37, 6: 48, 9: 60, 12: 72, 15: 84}
    elif rank == "Epic":
        green = {0: 28, 3: 38, 6: 49, 9: 60, 12: 71, 15: 85}
        yellow = {0: 26, 3: 35, 6: 45, 9: 56, 12: 67, 15: 80}
    else:
        green = {0: 22, 3: 32, 6: 43, 9: 54, 12: 66, 15: 80}
        yellow = {0: 21, 3: 31, 6: 42, 9: 53, 12: 65, 15: 78}

    if spd_verdict:
        verdict = f"{spd_verdict}，优先继续强化"
    elif es >= green[stage]:
        verdict = f"✅绿灯继续强(估ES={es} >= +{stage}绿线{green[stage]})"
    elif es >= yellow[stage]:
        if archetypes:
            verdict = f"💎黄灯+跨界保留(估ES={es}，可留给跨界/后续角色)"
        else:
            verdict = f"⚠️黄灯观望(估ES={es}，仅当词条高度协同或稀缺套才继续)"
    else:
        if any("K8" in a for a in archetypes):
            verdict = f"💎单条极值保底(估ES={es}，命中K8极值，建议锁定留作特化散件)"
        elif archetypes and stage >= 9 and es >= yellow[stage] - 3:
            verdict = f"⚠️低分但有跨界价值(估ES={es}，先停手观望勿砸+15)"
        else:
            verdict = f"❌红灯止损(估ES={es} < +{stage}黄线{yellow[stage]}，建议萃取/出售)"

    return {"verdict": verdict, "es": es, "gs": gs, "spd": int(spd), "archetypes": archetypes}


def parse_single_spec(spec: str) -> dict:
    rank_alias = {"红": "Epic", "传说": "Epic", "epic": "Epic", "紫": "Heroic", "英雄": "Heroic", "heroic": "Heroic"}
    set_alias = {v: k for k, v in SET_ZH.items()}
    set_alias.update({"破灭套": "DestructionSet", "贯通套": "PenetrationSet", "保护套": "ProtectionSet"})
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
            sk, sv = pair.split(":", 1)
            subs.append({"type": stat_alias.get(sk.strip(), sk.strip()), "value": float(sv.strip().rstrip("%"))})
    return {
        "level": int(kv.get("lv", 85)),
        "rank": rank_alias.get(kv.get("rank", "红").lower(), "Epic"),
        "enhance": int(kv.get("enh", 0)),
        "set": set_alias.get(kv.get("set", "速度套"), kv.get("set", "SpeedSet")),
        "gear": gear_alias.get(kv.get("gear", "武器"), kv.get("gear", "Weapon")),
        "main": {"type": stat_alias.get(kv.get("main", "固定攻"), kv.get("main", "Attack")), "value": 0},
        "substats": subs,
    }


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


def run_eval(json_path: str | None, single: str = "") -> int:
    if single:
        it = parse_single_spec(single)
        res = evaluate_piece(it)
        print(
            f"单件评估 | Lv{it['level']}+{it['enhance']} "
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
        print(f"  +{it['enhance']:2d} Lv{it['level']} {r_cn} {s_cn}{g_cn:4s} ES≈{r['es']:4.1f} 速={r['spd']:2d} -> {r['verdict']}{arch}")

    c = Counter()
    for it in f0:
        r = evaluate_piece(it)
        c[r["verdict"].split("(")[0]] += 1
    print(f"\n=== 2. 导出背包 +0 胚子分类统计：共 {len(f0)} 件 ===")
    for k, v in c.most_common():
        print(f"  {k}: {v} 件")
    return 0


def run_audit(json_path: str | None) -> int:
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    hids = {str(h["id"]) for h in d.get("heroes", [])}
    free = [i for i in d.get("items", []) if str(i.get("ingameEquippedId", "")) not in hids]
    f15 = [i for i in free if int(i.get("enhance", 0)) == 15]

    old_trash = [i for i in f15 if int(i.get("level", 0)) <= 80 and spd_sub(i) < 13 and calc_gs(i) < 60]
    old_keep = [i for i in f15 if int(i.get("level", 0)) <= 80 and (spd_sub(i) >= 13 or calc_gs(i) >= 60)]
    lv85_low = [i for i in f15 if int(i.get("level", 0)) >= 85 and calc_gs(i) < 50 and spd_sub(i) < 13]
    lv85_mid = [i for i in f15 if int(i.get("level", 0)) >= 85 and 50 <= calc_gs(i) < 55 and spd_sub(i) < 13]
    f0_spd = [
        i for i in free
        if int(i.get("enhance", 0)) == 0
        and ((i.get("rank") == "Epic" and spd_sub(i) >= 3) or (i.get("rank") == "Heroic" and spd_sub(i) >= 4))
    ]
    f0_hi = [
        i for i in free
        if int(i.get("enhance", 0)) == 0 and i.get("rank") == "Epic" and spd_sub(i) < 3 and calc_gs(i) >= 28
    ]

    print(f"=== 背包科学审计报告 ({os.path.basename(src)}) ===")
    print(f"导出未穿戴总数: {len(free)} (其中 +15: {len(f15)})")
    print(f"1. 旧等级(<=80级)低分无高速 +15 可淘汰: {len(old_trash)} 件（高分/高速旧装需保留 {len(old_keep)} 件）")
    print(f"2. 85+级极低分 +15 (GS<50 且速<13)   : {len(lv85_low)} 件")
    print(f"3. 85+级偏低分 +15 (GS 50-54.9)       : {len(lv85_mid)} 件")
    print(f"4. 必留 +0 赌速金矿 (红>=3速/紫>=4速) : {len(f0_spd)} 件")
    print(f"5. 必留 +0 高分红胚 (>=28分)          : {len(f0_hi)} 件")
    return 0


def run_analyze(json_path: str | None, fribbels_dir: str | None = None, top_n: int = 15) -> int:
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
            owner_cn = cn(owner["name"]) if owner else "背包闲置"
            pve_tag = " [🔒PvE保护]" if owner and owner.get("name") in DEFAULT_PVE_PROTECTED else ""
            print(f"  {GEAR_ZH[sl]}: {int(top['_spd'])}速 Lv{top['level']} {SET_ZH.get(top['set'], top['set'])} <- {owner_cn}{pve_tag}")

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
        print(
            f"  Lv{i['level']}+{i['enhance']:2d} {SET_ZH.get(i['set'], i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])}"
            f"({STAT_ZH.get(i['main']['type'], i['main']['type'])}) GS={i['_gs']:4.1f} 速={int(i['_spd']):2d}"
        )

    unref = sorted(
        [i for i in items if int(i.get("level", 0)) == 85 and int(i.get("enhance", 0)) == 15 and (i["_gs"] >= 58 or i["_spd"] >= 15)],
        key=lambda x: -(x["_spd"] * 2.5 + x["_gs"]),
    )
    print(f"\n--- 优先重铸 Lv85 +15 优质胚: 共 {len(unref)} 件，展示前 {min(10, len(unref))} 件 ---")
    for i in unref[:10]:
        owner = hero_by_id.get(str(i.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else "背包闲置"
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
