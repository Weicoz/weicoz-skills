#!/usr/bin/env python3
"""regear_report.py 单元测试：7 项确定性预审、变换石定位过滤、HTML 安全与 Orca 主题合规、CLI 端到端。"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_cli
import regear_report as rr


def _make_item(
    item_id: str,
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    level: int = 90,
    enhance: int = 15,
    rank: str = "Epic",
    main_type: str = "Attack",
    main_val: int = 525,
    substats: list[dict] | None = None,
    equipped_by_id: str | None = None,
    storage: bool = False,
    code: str = "",
) -> dict:
    subs = substats or [
        {"type": "Speed", "value": 12, "rolls": 3},
        {"type": "AttackPercent", "value": 18, "rolls": 2},
        {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
        {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2},
    ]
    item = {
        "id": item_id,
        "gear": gear,
        "set": set_name,
        "level": level,
        "enhance": enhance,
        "rank": rank,
        "main": {"type": main_type, "value": main_val},
        "substats": subs,
        "storage": storage,
    }
    if equipped_by_id is not None:
        item["equippedById"] = equipped_by_id
    if code:
        item["code"] = code
    return item


def _make_hero(
    hero_id: str,
    name: str,
    equipment: dict[str, dict],
    *,
    atk: int = 3200,
    hp: int = 11000,
    df: int = 1000,
    spd: int = 230,
    cr: int = 100,
    cd: int = 270,
    eff: int = 0,
    res: int = 0,
    stars: int = 5,
) -> dict:
    return {
        "id": hero_id,
        "name": name,
        "stars": stars,
        "atk": atk,
        "hp": hp,
        "def": df,
        "spd": spd,
        "cr": cr,
        "cd": cd,
        "eff": eff,
        "res": res,
        "equipment": equipment,
    }


class TestRegearReportAudit(unittest.TestCase):
    def test_global_conflict_and_owner_mismatch_p0(self) -> None:
        shared = _make_item("item-dup", gear="Weapon", equipped_by_id="h1")
        h1 = _make_hero("h1", "Cermia", {"Weapon": shared})
        h2 = _make_hero("h2", "Vivian", {"Weapon": shared})
        base = {"heroes": [_make_hero("h1", "Cermia", {"Weapon": shared}), _make_hero("h2", "Vivian", {})], "items": [shared]}
        plan = {"heroes": [h1, h2], "items": [shared]}

        res = rr.audit_regear_plan(base, plan, pve_protected=[])
        self.assertFalse(res["ok"])
        codes = {f["code"] for f in res["p0"]}
        self.assertIn("GLOBAL_ITEM_CONFLICT", codes)
        self.assertGreaterEqual(res["stats"]["global_conflict_count"], 1)

        # equippedById 指向 h1 但实际穿在 h2 -> ITEM_OWNER_MISMATCH
        mismatch_item = _make_item("item-mis", gear="Helmet", equipped_by_id="h1")
        base_m = {"heroes": [_make_hero("h1", "HeroA", {}), _make_hero("h2", "HeroB", {})], "items": [mismatch_item]}
        plan_m = {
            "heroes": [_make_hero("h1", "HeroA", {}), _make_hero("h2", "HeroB", {"Helmet": mismatch_item})],
            "items": [mismatch_item],
        }
        res_m = rr.audit_regear_plan(base_m, plan_m, pve_protected=[])
        self.assertFalse(res_m["ok"])
        self.assertIn("ITEM_OWNER_MISMATCH", {f["code"] for f in res_m["p0"]})

    def test_pve_protected_modification_and_raw_3star_stolen(self) -> None:
        old_wp = _make_item("wp-sigret", gear="Weapon")
        new_wp = _make_item("wp-new", gear="Weapon")
        base = {
            "heroes": [_make_hero("h-sig", "Sigret", {"Weapon": old_wp})],
            "items": [old_wp, new_wp],
        }
        plan = {
            "heroes": [_make_hero("h-sig", "Sigret", {"Weapon": new_wp})],
            "items": [old_wp, new_wp],
        }
        res = rr.audit_regear_plan(base, plan)
        self.assertFalse(res["ok"])
        self.assertIn("PVE_PROTECTED_MODIFIED", {f["code"] for f in res["p0"]})

        # raw_data 中 3★ 角色未导入，但方案中主力误抢其已穿戴装
        raw_ring = _make_item("ring-3star", gear="Ring")
        raw_data = {
            "heroes": [_make_hero("h-3s", "Alexa", {"Ring": raw_ring}, stars=3)],
            "items": [raw_ring],
        }
        base_f = {"heroes": [_make_hero("h-main", "Landy", {})], "items": [raw_ring]}
        plan_f = {"heroes": [_make_hero("h-main", "Landy", {"Ring": raw_ring})], "items": [raw_ring]}
        res_f = rr.audit_regear_plan(base_f, plan_f, raw_data=raw_data, pve_protected=[])
        self.assertFalse(res_f["ok"])
        self.assertIn("UNIMPORTED_HERO_GEAR_STOLEN", {f["code"] for f in res_f["p1"]})

    def test_cross_wave_borrowing_warning(self) -> None:
        w2_armor = _make_item("w2-arm", gear="Armor")
        w2_new = _make_item("w2-arm-new", gear="Armor")
        # Wave 4 PvE（布里克）借用 Wave 2 角色尚未退役装备
        base = {
            "heroes": [
                _make_hero("h-w2", "Landy", {"Armor": w2_armor}),
                _make_hero("h-w4", "Brieg", {}),
            ],
            "items": [w2_armor, w2_new],
        }
        plan = {
            "heroes": [
                _make_hero("h-w2", "Landy", {"Armor": w2_new}),
                _make_hero("h-w4", "Brieg", {"Armor": w2_armor}),
            ],
            "items": [w2_armor, w2_new],
        }
        res = rr.audit_regear_plan(
            base,
            plan,
            pve_protected=[],
            hero_waves={"Landy": 2, "Brieg": 4},
        )
        self.assertFalse(res["ok"])
        p1_codes = {f["code"] for f in res["p1"]}
        self.assertIn("CROSS_WAVE_BORROW", p1_codes)

        # 同波次内互换不触发跨波次借装告警
        res_same = rr.audit_regear_plan(
            base,
            plan,
            pve_protected=[],
            hero_waves={"Landy": 2, "Brieg": 2},
        )
        self.assertNotIn("CROSS_WAVE_BORROW", {f["code"] for f in res_same["p1"]})

    def test_crit_overflow_shortfall_and_hero_mechanic_exemptions(self) -> None:
        wp = _make_item("wp-1", gear="Weapon")
        wp2 = _make_item("wp-2", gear="Weapon")
        wp3 = _make_item("wp-3", gear="Weapon")
        wp4 = _make_item("wp-4", gear="Weapon")
        wp5 = _make_item("wp-5", gear="Weapon")
        wp6 = _make_item("wp-6", gear="Weapon")
        plan = {
            "heroes": [
                # 普通输出暴击 115% -> CRIT_OVERFLOW
                _make_hero("h1", "Landy", {"Weapon": wp}, cr=115),
                # 非必暴输出暴击 92% -> CRIT_SHORTFALL
                _make_hero("h2", "Specter Tenebria", {"Weapon": wp2}, cr=92),
                # 必暴角色豁免断暴
                _make_hero("h3", "Afternoon Soak Flan", {"Weapon": wp3}, cr=90),
                _make_hero("h4", "Midnight Gala Lilias", {"Weapon": wp4}, cr=88),
                # 智武 55%（+50%=105%）豁免断暴与溢出
                _make_hero("h5", "Zio", {"Weapon": wp5}, cr=55, cd=260),
                # 深渊优芬妮防御 1850 < 2000 红线
                _make_hero("h6", "Abyssal Yufine", {"Weapon": wp6}, df=1850, cr=100),
            ],
            "items": [wp, wp2, wp3, wp4, wp5, wp6],
        }
        res = rr.audit_regear_plan(plan, plan, pve_protected=[])
        p1_pairs = {(f["hero"], f["code"]) for f in res["p1"]}
        self.assertIn(("Landy", "CRIT_OVERFLOW"), p1_pairs)
        self.assertIn(("Specter Tenebria", "CRIT_SHORTFALL"), p1_pairs)
        self.assertIn(("Abyssal Yufine", "HERO_MECHANIC_THRESHOLD"), p1_pairs)
        self.assertNotIn(("Afternoon Soak Flan", "CRIT_SHORTFALL"), p1_pairs)
        self.assertNotIn(("Midnight Gala Lilias", "CRIT_SHORTFALL"), p1_pairs)
        self.assertNotIn(("Zio", "CRIT_SHORTFALL"), p1_pairs)
        self.assertNotIn(("Zio", "CRIT_OVERFLOW"), p1_pairs)

        # 智武 68%（叠加 S2 +50% = 118% >= 112%）-> 必报 CRIT_OVERFLOW
        zio_over = {"heroes": [_make_hero("h-z", "Zio", {"Weapon": wp}, cr=68)], "items": [wp]}
        res_z = rr.audit_regear_plan(zio_over, zio_over, pve_protected=[])
        self.assertIn(("Zio", "CRIT_OVERFLOW"), {(f["hero"], f["code"]) for f in res_z["p1"]})

    def test_low_level_core_and_unused_godrolls(self) -> None:
        low_item = _make_item("low-70", gear="Ring", level=70, main_type="AttackPercent", main_val=50)
        esh_item = _make_item(
            "esh-56",
            gear="Ring",
            level=56,
            main_type="AttackPercent",
            main_val=60,
            code="esh1_ring_01",
        )
        godroll_unused = _make_item(
            "god-90",
            gear="Helmet",
            set_name="SpeedSet",
            level=90,
            enhance=15,
            main_type="Health",
            main_val=2835,
            substats=[
                {"type": "Speed", "value": 18, "rolls": 4},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 15, "rolls": 2},
                {"type": "AttackPercent", "value": 12, "rolls": 1},
            ],
        )
        plan = {
            "heroes": [
                _make_hero("h-t0", "Landy", {"Ring": low_item}, cr=100),
                _make_hero("h-esh", "Cerise", {"Ring": esh_item}, cr=100),
            ],
            "items": [low_item, esh_item, godroll_unused],
        }
        rationales = {
            "Landy": {"tier": "T0"},
            "Cerise": {"tier": "T1"},
        }
        res = rr.audit_regear_plan(plan, plan, rationales=rationales, pve_protected=[])
        p1_pairs = {(f["hero"], f["code"]) for f in res["p1"]}
        self.assertIn(("Landy", "LOW_LEVEL_GEAR_ON_CORE"), p1_pairs)
        # Origin esh1_* 实际等效 Lv78，不应误报
        self.assertNotIn(("Cerise", "LOW_LEVEL_GEAR_ON_CORE"), p1_pairs)
        self.assertEqual(res["stats"]["unused_godroll_count"], 1)
        self.assertEqual(res["stats"]["unused_godrolls"][0]["id"], "god-90")
        self.assertIn("UNUSED_HIGH_GS_GEAR", {f["code"] for f in res["p2"]})

    def test_mod_gem_role_fit_and_redline_filter(self) -> None:
        proposals = [
            # 1) 纯肉/奶妈洗爆伤 -> 拦截
            {
                "hero": "Destina",
                "hero_zh": "戴丝蒂娜",
                "role_tags": ["tank_support"],
                "item_id": "m1",
                "gear": "Armor",
                "set": "SpeedSet",
                "source_stat": "EffectivenessPercent",
                "target_stat": "CriticalHitDamagePercent",
                "effective_gs_gain": 6.5,
                "net_total_gs_delta": 1.2,
            },
            # 2) 纯肉洗暴击率 -> 拦截
            {
                "hero": "Ruele of Light",
                "hero_zh": "光之瑞儿",
                "role_tags": ["tank_support"],
                "item_id": "m2",
                "gear": "Helmet",
                "set": "ResistSet",
                "source_stat": "Attack",
                "target_stat": "CriticalHitChancePercent",
                "effective_gs_gain": 6.0,
                "net_total_gs_delta": 1.0,
            },
            # 3) 高抗手洗掉抗性 -> 拦截
            {
                "hero": "Destina",
                "hero_zh": "戴丝蒂娜",
                "role_tags": ["high_res"],
                "item_id": "m3",
                "gear": "Weapon",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "HealthPercent",
                "effective_gs_gain": 5.5,
                "net_total_gs_delta": 0.5,
            },
            # 4) 负总 GS -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "role_tags": [],
                "item_id": "m4",
                "gear": "Weapon",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "AttackPercent",
                "effective_gs_gain": 5.0,
                "net_total_gs_delta": -1.5,
            },
            # 5) 洗速度 -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "role_tags": [],
                "item_id": "m5",
                "gear": "Helmet",
                "set": "SpeedSet",
                "source_stat": "Defense",
                "target_stat": "Speed",
                "effective_gs_gain": 7.0,
                "net_total_gs_delta": 2.0,
            },
            # 6) 合法高收益零负 GS 且角色契合 -> 放行
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "role_tags": [],
                "item_id": "m6",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "CriticalHitDamagePercent",
                "effective_gs_gain": 8.2,
                "net_total_gs_delta": 1.8,
            },
            # 7) 库存触及 min_reserve=2 底线 -> 拦截
            {
                "hero": "Cerise",
                "hero_zh": "赛瑞丝",
                "role_tags": [],
                "item_id": "m7",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "Attack",
                "target_stat": "HealthPercent",
                "effective_gs_gain": 7.0,
                "net_total_gs_delta": 2.0,
            },
        ]
        inventory = {
            "SpeedSet:CriticalHitDamagePercent": 5,
            "SpeedSet:HealthPercent": 2,
        }
        filtered = rr.filter_mod_gem_recommendations(proposals, gem_inventory=inventory)
        self.assertEqual([x["item_id"] for x in filtered["approved"]], ["m6"])
        blocked_by_id = {x["item_id"]: x["reason_code"] for x in filtered["blocked"]}
        self.assertEqual(blocked_by_id["m1"], "MOD_ROLE_MISMATCH_OFFENSE_ON_SUPPORT")
        self.assertEqual(blocked_by_id["m2"], "MOD_ROLE_MISMATCH_OFFENSE_ON_SUPPORT")
        self.assertEqual(blocked_by_id["m3"], "MOD_ROLE_MISMATCH_DROP_RES_ON_HIGH_RES")
        self.assertEqual(blocked_by_id["m4"], "MOD_NEGATIVE_TOTAL_GS")
        self.assertEqual(blocked_by_id["m5"], "MOD_FORBIDDEN_SPEED")
        self.assertEqual(blocked_by_id["m7"], "MOD_BELOW_MIN_RESERVE")

    def test_html_security_orca_compliance_and_cli_e2e(self) -> None:
        wp_old = _make_item("wp-old", gear="Weapon")
        wp_new = _make_item("wp-new", gear="Weapon")
        base = {
            "heroes": [_make_hero("h-1", "Landy", {"Weapon": wp_old}, atk=3100, spd=220, cr=100)],
            "items": [wp_old, wp_new],
        }
        plan = {
            "heroes": [_make_hero("h-1", "Landy", {"Weapon": wp_new}, atk=3500, spd=235, cr=100)],
            "items": [wp_old, wp_new],
        }
        # 注入 </script> 与 HTML 标签测试严格转义
        xss_text = "</script><img src=x onerror=alert(1)>"
        rationales = {
            "Landy": {
                "wave": 1,
                "tier": "T0",
                "role": "dps",
                "rationale": f"高速高攻 {xss_text}",
                "tradeoffs": "牺牲少量抗性换取 15 速",
                "verify_notes": "核对速度线 >= 235",
            }
        }
        report = rr.build_regear_report_data(base, plan, rationales=rationales, pve_protected=[])
        html_doc = rr.render_regear_html(report, title=f"审核测试 {xss_text}")

        # 体积与无外网请求
        self.assertLess(len(html_doc.encode("utf-8")), rr.MAX_HTML_BYTES)
        self.assertNotIn("http://", html_doc)
        self.assertNotIn("https://", html_doc)

        # 安全转义：原始 </script><img 不得直接出现在文档中
        self.assertNotIn(xss_text, html_doc)
        self.assertIn("\\u003c/script\\u003e", html_doc)
        self.assertIn("&lt;/script&gt;", html_doc)

        # Orca 主题合规：不覆写 :root，不用 100vh，使用带回退的主题变量
        self.assertNotIn(":root", html_doc)
        self.assertNotIn("100vh", html_doc)
        for token in ("var(--background,", "var(--foreground,", "var(--card,", "var(--border,"):
            self.assertIn(token, html_doc)

        # 交互审批控件存在
        self.assertIn("✓ 批准换装", html_doc)
        self.assertIn("🔒 留原装", html_doc)
        self.assertIn("✎ 需微调", html_doc)
        self.assertIn("rg-copy-receipt", html_doc)

        # CLI 参数绑定校验
        ns = e7_cli.build_parser().parse_args(
            [
                "regear-report",
                "--base",
                "b.json",
                "--plan",
                "p.json",
                "--raw",
                "r.json",
                "--rationales",
                "rat.json",
                "--pve-protected",
                "Sigret,Brieg",
                "--out-html",
                "out.html",
                "--out-audit-json",
                "audit.json",
                "--title",
                "Test Title",
                "--json-out",
            ]
        )
        self.assertEqual(ns.cmd, "regear-report")
        self.assertEqual(ns.base, "b.json")
        self.assertEqual(ns.plan, "p.json")
        self.assertEqual(ns.raw, "r.json")
        self.assertEqual(ns.pve_protected, "Sigret,Brieg")
        self.assertTrue(ns.json_out)

        # 端到端 CLI 子进程导出测试（纯临时目录）
        with tempfile.TemporaryDirectory() as td:
            base_p = os.path.join(td, "base.json")
            plan_p = os.path.join(td, "plan.json")
            rat_p = os.path.join(td, "rat.json")
            html_p = os.path.join(td, "review.html")
            audit_p = os.path.join(td, "audit.json")
            with open(base_p, "w", encoding="utf-8") as f:
                json.dump(base, f, ensure_ascii=False)
            with open(plan_p, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False)
            with open(rat_p, "w", encoding="utf-8") as f:
                json.dump(rationales, f, ensure_ascii=False)

            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "regear-report",
                    "--base",
                    base_p,
                    "--plan",
                    plan_p,
                    "--rationales",
                    rat_p,
                    "--pve-protected",
                    "Sigret",
                    "--out-html",
                    html_p,
                    "--out-audit-json",
                    audit_p,
                    "--title",
                    "端到端测试报告",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out_payload = json.loads(proc.stdout)
            self.assertTrue(out_payload["ok"])
            self.assertTrue(os.path.isfile(html_p))
            self.assertTrue(os.path.isfile(audit_p))
            self.assertGreater(out_payload["html_bytes"], 1000)
            with open(audit_p, encoding="utf-8") as f:
                audit_loaded = json.load(f)
            self.assertTrue(audit_loaded["ok"])
            self.assertEqual(audit_loaded["verdict"], "PASS")
            self.assertEqual(audit_loaded["p0_count"], 0)
            self.assertEqual(audit_loaded["p1_count"], 0)
            self.assertEqual(audit_loaded["summary"]["changed_heroes"], 1)

    def test_check8_mod_gem_truth_kit_protected_and_item_integrity(self) -> None:
        item_ok = _make_item(
            "it-mod-ok",
            gear="Ring",
            set_name="SpeedSet",
            main_type="AttackPercent",
            main_val=65,
            substats=[
                {"type": "Speed", "value": 14, "rolls": 3},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 15, "rolls": 2},
                {"type": "EffectResistancePercent", "value": 8, "rolls": 1, "modified": False},
            ],
        )
        item_already_mod = _make_item(
            "it-mod-used",
            gear="Weapon",
            substats=[
                {"type": "Speed", "value": 12, "rolls": 3},
                {"type": "AttackPercent", "value": 16, "rolls": 2, "modified": True},
                {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                {"type": "EffectResistancePercent", "value": 8, "rolls": 1},
            ],
        )
        items_idx = {"it-mod-ok": item_ok, "it-mod-used": item_already_mod}
        proposals = [
            # 1) 文本中解析出负 totGS (-1.8) -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "item_id": "it-mod-ok",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "HealthPercent",
                "note": "估算 totGS=-1.8 亏总分",
            },
            # 2) atk_bruiser 保护 AttackPercent -> 拦截
            {
                "hero": "Abyssal Yufine",
                "hero_zh": "深渊优芬妮",
                "role": "atk_bruiser",
                "item_id": "it-mod-ok",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "AttackPercent",
                "target_stat": "DefensePercent",
                "total_gs_delta": 1.2,
            },
            # 3) 源词条不存在于装备 -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "item_id": "it-mod-ok",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "EffectivenessPercent",
                "target_stat": "HealthPercent",
                "total_gs_delta": 1.0,
            },
            # 4) 装备已有其他词条 modified=True -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "item_id": "it-mod-used",
                "gear": "Weapon",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "CriticalHitDamagePercent",
                "total_gs_delta": 1.5,
            },
            # 5) 目标词条与主属/已有副属重复 -> 拦截
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "item_id": "it-mod-ok",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "AttackPercent",
                "total_gs_delta": 1.5,
            },
            # 6) 合法零负总 GS + 源词条存在未改 + 目标不重复 -> 放行
            {
                "hero": "Landy",
                "hero_zh": "兰蒂",
                "item_id": "it-mod-ok",
                "gear": "Ring",
                "set": "SpeedSet",
                "source_stat": "EffectResistancePercent",
                "target_stat": "HealthPercent",
                "note": "预期 totGS=+1.4 稳赚",
            },
        ]
        res = rr.filter_mod_gem_recommendations(proposals, items_by_id=items_idx)
        self.assertEqual(len(res["approved"]), 1)
        self.assertEqual(res["approved"][0]["target_stat"], "HealthPercent")
        self.assertAlmostEqual(res["approved"][0]["total_gs_delta"], 1.4, places=1)
        reasons = [b["reason_code"] for b in res["blocked"]]
        self.assertIn("MOD_NEGATIVE_TOTAL_GS", reasons)
        self.assertIn("MOD_KIT_PROTECTED_SOURCE", reasons)
        self.assertIn("MOD_SOURCE_STAT_MISSING", reasons)
        self.assertIn("MOD_ITEM_ALREADY_MODIFIED_OTHER_SLOT", reasons)
        self.assertIn("MOD_TARGET_STAT_DUPLICATE", reasons)

    def test_check9_storage_shield_and_pure_bag_isolation(self) -> None:
        vault_wp = _make_item("vault-wp", gear="Weapon", storage=True)
        shield_arm = _make_item("shield-arm", gear="Armor")
        prot_ring = _make_item("prot-ring", gear="Ring")
        high_gs_helm = _make_item(
            "high-gs-helm",
            gear="Helmet",
            substats=[
                {"type": "Speed", "value": 18, "rolls": 4},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 15, "rolls": 2},
                {"type": "AttackPercent", "value": 12, "rolls": 1},
            ],
        )
        base = {
            "heroes": [
                _make_hero("h-shield", "Roana", {"Armor": shield_arm}),
                _make_hero("h-a", "Landy", {"Ring": prot_ring}),
                _make_hero("h-bag", "Cerise", {}),
            ],
            "items": [vault_wp, shield_arm, prot_ring, high_gs_helm],
        }
        plan = {
            "heroes": [
                _make_hero("h-shield", "Roana", {}),
                _make_hero("h-a", "Landy", {"Weapon": vault_wp}),
                _make_hero("h-bag", "Cerise", {"Armor": shield_arm, "Ring": prot_ring, "Helmet": high_gs_helm}),
            ],
            "items": [vault_wp, shield_arm, prot_ring, high_gs_helm],
        }
        res = rr.audit_regear_plan(
            base,
            plan,
            raw_data=base,
            pve_protected=[],
            protected_heroes=["Roana"],
            protected_item_ids=["prot-ring"],
            pure_bag_heroes=["Cerise"],
            pure_bag_max_gs=68.0,
        )
        self.assertEqual(res["verdict"], "NEEDS_FIX")
        p0_codes = {f["code"] for f in res["p0"]}
        p1_codes = {f["code"] for f in res["p1"]}
        self.assertIn("STORAGE_ITEM_EQUIPPED", p0_codes)
        self.assertIn("PROTECTED_HERO_ITEM_BORROWED", p0_codes)
        self.assertIn("PROTECTED_ITEM_BORROWED", p0_codes)
        self.assertIn("PURE_BAG_BORROWED_EQUIPPED", p1_codes)
        self.assertIn("PURE_BAG_GS_EXCEEDED", p1_codes)

    def test_check10_mechanic_set_conflicts(self) -> None:
        pen1 = _make_item("pen-1", gear="Weapon", set_name="PenetrationSet")
        pen2 = _make_item("pen-2", gear="Helmet", set_name="PenetrationSet")
        cri1 = _make_item("cri-1", gear="Weapon", set_name="CriticalSet")
        cri2 = _make_item("cri-2", gear="Helmet", set_name="CriticalSet")
        plan = {
            "heroes": [
                _make_hero("h-str", "Straze", {"Weapon": pen1, "Helmet": pen2}, cr=100),
                _make_hero("h-hy", "Holiday Yufine", {"Weapon": cri1, "Helmet": cri2}, cr=52),
            ],
            "items": [pen1, pen2, cri1, cri2],
        }
        res = rr.audit_regear_plan(plan, plan, pve_protected=[])
        p1_pairs = {(f["hero"], f["code"]) for f in res["p1"]}
        self.assertIn(("Straze", "AOE_PENETRATION_CONFLICT"), p1_pairs)
        self.assertIn(("Holiday Yufine", "ZERO_CRIT_SET_CONFLICT"), p1_pairs)
        self.assertIn(("Holiday Yufine", "ZERO_CRIT_CR_OVERFLOW"), p1_pairs)

    def test_check11_constellations_check12_blessing_check13_regression_and_strict_exit(self) -> None:
        def _full_6(prefix: str, *, level: int = 90, gs_high: bool = False) -> dict[str, dict]:
            subs = (
                [
                    {"type": "Speed", "value": 18, "rolls": 4},
                    {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                    {"type": "CriticalHitDamagePercent", "value": 16, "rolls": 2},
                    {"type": "AttackPercent", "value": 12, "rolls": 1},
                ]
                if gs_high
                else [
                    {"type": "HealthPercent", "value": 12, "rolls": 2},
                    {"type": "DefensePercent", "value": 10, "rolls": 2},
                    {"type": "Speed", "value": 6, "rolls": 1},
                    {"type": "EffectivenessPercent", "value": 8, "rolls": 1},
                ]
            )
            return {
                slot: _make_item(f"{prefix}-{slot}", gear=slot, level=level, enhance=15, substats=subs)
                for slot in ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
            }

        eq_adin = _full_6("adin")
        eq_fire_dps = _full_6("cermia")
        eq_bless_1 = _full_6("b1", gs_high=True)
        eq_core_old = _full_6("core-old", level=90)
        eq_core_new = _full_6("core-new", level=85)
        eq_harsetti = _full_6("harsetti", level=90)
        eq_harsetti["Boots"] = _make_item("harsetti-lv56-boots", gear="Boots", level=56, enhance=15)

        all_items = (
            list(eq_adin.values())
            + list(eq_fire_dps.values())
            + list(eq_bless_1.values())
            + list(eq_core_old.values())
            + list(eq_core_new.values())
            + list(eq_harsetti.values())
        )
        base = {
            "heroes": [
                _make_hero("h-adin", "New Kid Adin", eq_adin, cr=90),
                _make_hero("h-cermia", "Cermia", eq_fire_dps, cr=75, cd=280),
                _make_hero("h-b1", "BenchHero", eq_bless_1, cr=100),
                _make_hero("h-core", "Landy", eq_core_old, atk=3600, hp=15000, df=1200, spd=230, cr=100, cd=280),
                _make_hero("h-har", "Harsetti", eq_harsetti, cr=100),
            ],
            "items": all_items,
        }
        plan = {
            "heroes": [
                _make_hero("h-adin", "New Kid Adin", eq_adin, cr=90),
                _make_hero("h-cermia", "Cermia", eq_fire_dps, cr=75, cd=280),
                _make_hero("h-b1", "BenchHero", eq_bless_1, cr=100),
                # EHP 大幅倒退且残留 Lv85 可重铸件
                _make_hero("h-core", "Landy", eq_core_new, atk=3000, hp=10000, df=900, spd=232, cr=100, cd=250),
                _make_hero("h-har", "Harsetti", eq_harsetti, cr=100),
            ],
            "items": all_items,
        }
        herodata = {
            "New Kid Adin": {"attribute": "dark"},
            "Cermia": {"attribute": "fire"},
        }
        constellations = {
            "light": [{"hero": "New Kid Adin", "role": "dps"}],
            "fire": [{"hero": "Cermia", "role": "dps"}],
        }
        blessing = {
            "expected_slots": 2,
            "total_es": 999.0,
            "slots": [
                {"constellation": "Aries", "hero": "BenchHero", "expected_es": 100.0},
                {"constellation": "Taurus", "hero": "New Kid Adin", "expected_es": 100.0},
            ],
        }
        rationales = {
            "Landy": {"wave": 1, "tier": "T0"},
            "Harsetti": {"wave": 1, "tier": "T0"},
            "BenchHero": {"tier": "BENCH"},
        }
        res = rr.audit_regear_plan(
            base,
            plan,
            rationales=rationales,
            pve_protected=[],
            constellations_data=constellations,
            herodata=herodata,
            blessing_data=blessing,
            exempt_heroes={"Harsetti": ["Boots"]},
        )
        self.assertEqual(res["verdict"], "NEEDS_FIX")
        p0_codes = {f["code"] for f in res["p0"]}
        p1_codes = {f["code"] for f in res["p1"]}
        self.assertIn("CONSTELLATION_ELEMENT_MISMATCH", p0_codes)
        self.assertIn("BLESSING_CONSTELLATION_CONFLICT", p0_codes)
        self.assertIn("CONSTELLATION_DPS_CR_SHORTFALL", p1_codes)
        self.assertIn("BLESSING_ES_DRIFT", p1_codes)
        self.assertIn("GODROLL_ON_BENCH_OR_BLESSING", p1_codes)
        self.assertIn("CORE_STAT_REGRESSION", p1_codes)
        self.assertIn("CORE_UNREFORGED_LV85", p1_codes)
        # Harsetti Lv56 鞋已豁免，不得触发 LOW_LEVEL_GEAR_ON_CORE
        self.assertNotIn(("Harsetti", "LOW_LEVEL_GEAR_ON_CORE"), {(f["hero"], f["code"]) for f in res["p1"]})

        # CLI --strict-exit 存在 P0/P1 时返回非零退出码 1
        with tempfile.TemporaryDirectory() as td:
            bp = os.path.join(td, "b.json")
            pp = os.path.join(td, "p.json")
            cp = os.path.join(td, "c.json")
            hp = os.path.join(td, "hd.json")
            for path_i, obj in ((bp, base), (pp, plan), (cp, constellations), (hp, herodata)):
                with open(path_i, "w", encoding="utf-8") as fh:
                    json.dump(obj, fh, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "regear-report",
                    "--base",
                    bp,
                    "--plan",
                    pp,
                    "--constellations-json",
                    cp,
                    "--herodata",
                    hp,
                    "--strict-exit",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], "NEEDS_FIX")
            self.assertGreater(payload["p0_count"], 0)

    def test_check12_blessing_30_slot_default_hard_constraints_and_warn(self) -> None:
        self.assertEqual(rr.DEFAULT_BLESSING_SLOTS, 30)
        self.assertEqual(rr.DEFAULT_BLESSING_CONSTELLATION_COUNT, 6)
        self.assertEqual(rr.SKIP_UNIVERSAL_BLESSING_SLOTS, 25)
        self.assertEqual(rr.BLESSING_NIGHTMARE_MIN_ES, 1600.0)

        def _full_6(prefix: str) -> dict[str, dict]:
            subs = [
                {"type": "HealthPercent", "value": 12, "rolls": 2},
                {"type": "DefensePercent", "value": 10, "rolls": 2},
                {"type": "Speed", "value": 6, "rolls": 1},
                {"type": "EffectivenessPercent", "value": 8, "rolls": 1},
            ]
            return {
                slot: _make_item(f"{prefix}-{slot}", gear=slot, level=90, enhance=15, substats=subs)
                for slot in ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
            }

        eq_ok = _full_6("abigail")
        eq_sw = _full_6("amid")
        eq_bad_z = _full_6("aramintha")
        eq_bad_a = _full_6("amiki")
        eq_bad_r = _full_6("arunka")
        all_items = (
            list(eq_ok.values())
            + list(eq_sw.values())
            + list(eq_bad_z.values())
            + list(eq_bad_a.values())
            + list(eq_bad_r.values())
        )
        plan = {
            "heroes": [
                _make_hero("h-abi", "Abigail", eq_ok),
                _make_hero("h-amid", "Amid", eq_sw),
                _make_hero("h-ara", "Aramintha", eq_bad_z),
                _make_hero("h-ami", "Amiki", eq_bad_a),
                _make_hero("h-aru", "Arunka", eq_bad_r),
            ],
            "items": all_items,
        }
        # Fribbels 真实字段格式：zodiac=ram/bull/twins/scorpion, role=warrior/manauser/mage
        herodata = {
            "Abigail": {"attribute": "fire", "role": "warrior", "zodiac": "ram"},
            "Amid": {"attribute": "ice", "role": "manauser", "zodiac": "bull"},
            "Aramintha": {"attribute": "fire", "role": "mage", "zodiac": "twins"},
            "Amiki": {"attribute": "ice", "role": "warrior", "zodiac": "scorpion"},
            "Arunka": {"attribute": "wind", "role": "warrior", "zodiac": "scorpion"},
        }

        # 1) 默认 expected_slots=30（未传 expected_slots 时按 30 槽校验），skip_universal=True 默认 25 槽
        res_def = rr.audit_regear_plan(
            plan,
            plan,
            pve_protected=[],
            herodata=herodata,
            blessing_data={
                "slots": [
                    {
                        "constellation": "Aries",
                        "required_attribute": "fire",
                        "required_role": "warrior",
                        "hero": "Abigail",
                    }
                ]
            },
        )
        self.assertEqual(res_def["stats"]["blessing_audit"]["expected_slots"], 30)
        self.assertIn("BLESSING_SLOT_COUNT_MISMATCH", {f["code"] for f in res_def["p0"]})

        res_skip_u = rr.audit_regear_plan(
            plan,
            plan,
            pve_protected=[],
            herodata=herodata,
            blessing_data={
                "skip_universal": True,
                "constellations": [
                    {
                        "constellation": "Aries",
                        "slots": [
                            {
                                "required_attribute": "fire",
                                "required_role": "warrior",
                                "hero": "Abigail",
                            }
                        ],
                    },
                    {
                        "constellation": "Taurus",
                        "universal": True,
                        "slots": [
                            {
                                "required_attribute": "ice",
                                "required_role": "soulweaver",
                                "hero": "Amid",
                            }
                        ],
                    },
                ],
            },
        )
        self.assertEqual(res_skip_u["stats"]["blessing_audit"]["expected_slots"], 25)
        self.assertEqual(res_skip_u["stats"]["blessing_audit"]["slot_count"], 1)

        # 2) 全量声明且匹配（含中文/别名 + 2× 倍率）：0 P0、0 P1、0 未声明 WARN，倍率 ES 精确重算
        raw_es_ok = round(sum(rr.ge.est_ingame_es(it) for it in eq_ok.values()), 1)
        raw_es_sw = round(sum(rr.ge.est_ingame_es(it) for it in eq_sw.values()), 1)
        expected_total = round(raw_es_ok * 2.0 + raw_es_sw * 1.0, 1)
        res_pass = rr.audit_regear_plan(
            plan,
            plan,
            pve_protected=[],
            herodata=herodata,
            blessing_data={
                "expected_slots": 2,
                "total_es": expected_total,
                "slots": [
                    {
                        "constellation": "白羊座",
                        "required_attribute": "火",
                        "required_role": "战士",
                        "multiplier": 2,
                        "hero": "Abigail",
                        "expected_es": round(raw_es_ok * 2.0, 1),
                    },
                    {
                        "constellation": "Taurus",
                        "element": "ice",
                        "class": "SoulWeaver",
                        "multiplier": 1,
                        "hero": "Amid",
                        "expected_es": raw_es_sw,
                    },
                ],
            },
        )
        self.assertEqual(res_pass["verdict"], "PASS", (res_pass["p0"], res_pass["p1"]))
        self.assertEqual(res_pass["stats"]["blessing_audit"]["recalculated_total_es"], expected_total)
        self.assertEqual(res_pass["stats"]["blessing_audit"]["unverified_constraint_count"], 0)
        self.assertNotIn("BLESSING_SLOT_CONSTRAINT_UNDECLARED", {f["code"] for f in res_pass["p2"]})

        # 3) 星座 / 属性 / 职业任一不符均报 P0 阻断；未声明属性或职业给显式 WARN (P2)
        res_fail = rr.audit_regear_plan(
            plan,
            plan,
            pve_protected=[],
            herodata=herodata,
            blessing_data={
                "expected_slots": 4,
                "slots": [
                    {
                        "constellation": "Aries",
                        "required_attribute": "fire",
                        "required_role": "mage",
                        "hero": "Aramintha",
                    },
                    {
                        "constellation": "Scorpio",
                        "required_attribute": "fire",
                        "required_role": "warrior",
                        "hero": "Amiki",
                    },
                    {
                        "constellation": "Scorpio",
                        "required_attribute": "wind",
                        "required_role": "mage",
                        "hero": "Arunka",
                    },
                    {
                        "constellation": "Aries",
                        "hero": "Abigail",
                    },
                ],
            },
        )
        self.assertEqual(res_fail["verdict"], "NEEDS_FIX")
        p0_pairs = {(f["hero"], f["code"]) for f in res_fail["p0"]}
        self.assertIn(("Aramintha", "BLESSING_ZODIAC_MISMATCH"), p0_pairs)
        self.assertIn(("Amiki", "BLESSING_ATTRIBUTE_MISMATCH"), p0_pairs)
        self.assertIn(("Arunka", "BLESSING_ROLE_MISMATCH"), p0_pairs)
        warn_findings = [f for f in res_fail["p2"] if f["code"] == "BLESSING_SLOT_CONSTRAINT_UNDECLARED"]
        self.assertEqual(len(warn_findings), 1)
        self.assertEqual(warn_findings[0]["hero"], "Abigail")
        self.assertIn("WARN", warn_findings[0]["message"])
        self.assertIn("实屏核验", warn_findings[0]["message"])
        self.assertEqual(res_fail["stats"]["blessing_audit"]["unverified_constraint_count"], 1)

    def test_check15_usable_hero_broken_set_role_inversion_and_pure_mule_whitelist(self) -> None:
        def _build_6(
            prefix: str,
            sets_by_slot: dict[str, str],
            *,
            mains_by_slot: dict[str, tuple[str, int]] | None = None,
            subs: list[dict] | None = None,
        ) -> dict[str, dict]:
            default_mains = {
                "Weapon": ("Attack", 525),
                "Helmet": ("Health", 2835),
                "Armor": ("Defense", 310),
                "Necklace": ("HealthPercent", 65),
                "Ring": ("HealthPercent", 65),
                "Boots": ("Speed", 45),
            }
            mains = {**default_mains, **(mains_by_slot or {})}
            use_subs = subs or [
                {"type": "HealthPercent", "value": 12, "rolls": 2},
                {"type": "DefensePercent", "value": 10, "rolls": 2},
                {"type": "Speed", "value": 8, "rolls": 2},
                {"type": "EffectResistancePercent", "value": 8, "rolls": 1},
            ]
            return {
                slot: _make_item(
                    f"{prefix}-{slot}",
                    gear=slot,
                    set_name=sets_by_slot[slot],
                    main_type=mains[slot][0],
                    main_val=mains[slot][1],
                    substats=use_subs,
                )
                for slot in ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
            }

        sets_42 = {
            "Weapon": "SpeedSet",
            "Helmet": "SpeedSet",
            "Armor": "SpeedSet",
            "Necklace": "HealthSet",
            "Ring": "HealthSet",
            "Boots": "SpeedSet",
        }
        sets_0 = {
            "Weapon": "SpeedSet",
            "Helmet": "CounterSet",
            "Armor": "DestructionSet",
            "Necklace": "HealthSet",
            "Ring": "ResistSet",
            "Boots": "HitSet",
        }
        sets_scattered_2 = {
            "Weapon": "HealthSet",
            "Helmet": "HealthSet",
            "Armor": "CounterSet",
            "Necklace": "DestructionSet",
            "Ring": "ResistSet",
            "Boots": "HitSet",
        }
        sets_222 = {
            "Weapon": "HealthSet",
            "Helmet": "HealthSet",
            "Armor": "DefenseSet",
            "Necklace": "DefenseSet",
            "Ring": "ResistSet",
            "Boots": "ResistSet",
        }

        # 1) 0 套装散件 + 零散 2 件套 + HP 坦克高攻低血倒挂（复现克劳乌 +157% 攻 / +61% 血反例）
        eq_broken_0 = _build_6("choux-0set", sets_0)
        eq_broken_2 = _build_6("destina-2only", sets_scattered_2)
        eq_krau_inverted = _build_6(
            "krau-bad",
            sets_42,
            mains_by_slot={
                "Necklace": ("AttackPercent", 65),
                "Ring": ("AttackPercent", 65),
                "Boots": ("Speed", 45),
            },
            subs=[
                {"type": "AttackPercent", "value": 5, "rolls": 1},
                {"type": "HealthPercent", "value": 10, "rolls": 2},
                {"type": "Speed", "value": 8, "rolls": 2},
                {"type": "DefensePercent", "value": 8, "rolls": 1},
            ],
        )
        eq_mule_scrap = _build_6("mule-scrap", sets_0)
        eq_valid_bruiser = _build_6(
            "alencia-ok",
            sets_42,
            mains_by_slot={
                "Necklace": ("CriticalHitDamagePercent", 70),
                "Ring": ("HealthPercent", 65),
                "Boots": ("Speed", 45),
            },
            subs=[
                {"type": "HealthPercent", "value": 14, "rolls": 2},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "Speed", "value": 8, "rolls": 2},
                {"type": "DefensePercent", "value": 10, "rolls": 2},
            ],
        )
        all_bad_items = (
            list(eq_broken_0.values())
            + list(eq_broken_2.values())
            + list(eq_krau_inverted.values())
            + list(eq_mule_scrap.values())
            + list(eq_valid_bruiser.values())
        )
        plan_bad = {
            "heroes": [
                _make_hero("h-choux", "Choux", eq_broken_0, cr=100),
                _make_hero("h-dest", "Destina", eq_broken_2, cr=15, res=140),
                _make_hero("h-krau", "Krau", eq_krau_inverted, cr=15, atk=3200, hp=15000),
                _make_hero("h-mule", "ToolMule3Star", eq_mule_scrap, cr=15),
                _make_hero("h-alen", "Alencia", eq_valid_bruiser, cr=100, hp=21000),
            ],
            "items": all_bad_items,
        }
        rationales = {
            "Krau": {"role": "hp_tank"},
            "Alencia": {"role": "hp_bruiser"},
        }
        res_bad = rr.audit_regear_plan(
            plan_bad,
            plan_bad,
            rationales=rationales,
            pve_protected=[],
            pure_mule_heroes=["ToolMule3Star"],
        )
        self.assertEqual(res_bad["checks_executed"], 15)
        self.assertEqual(res_bad["verdict"], "NEEDS_FIX")
        p0_pairs = {(f["hero"], f["code"]) for f in res_bad["p0"]}
        p1_pairs = {(f["hero"], f["code"]) for f in res_bad["p1"]}
        # 无 4 件套散件实用角色一律报 P0；显式 pure_mule_heroes 放行；合法 4+2 HP 斗士放行
        self.assertIn(("Choux", "USABLE_HERO_BROKEN_SET"), p0_pairs)
        self.assertIn(("Destina", "USABLE_HERO_BROKEN_SET"), p0_pairs)
        self.assertNotIn(("ToolMule3Star", "USABLE_HERO_BROKEN_SET"), p0_pairs)
        self.assertNotIn(("Krau", "USABLE_HERO_BROKEN_SET"), p0_pairs)
        self.assertNotIn(("Alencia", "USABLE_HERO_BROKEN_SET"), p0_pairs)
        # Krau 虽有 4+2 套装，但 +160% 攻 / +60% 血且右三穿攻击%主属 -> 报 P1 ROLE_STAT_INVERSION
        self.assertIn(("Krau", "ROLE_STAT_INVERSION"), p1_pairs)
        self.assertNotIn(("Alencia", "ROLE_STAT_INVERSION"), p1_pairs)
        krau_inv = [f for f in res_bad["p1"] if f["hero"] == "Krau" and f["code"] == "ROLE_STAT_INVERSION"][0]
        self.assertTrue(krau_inv["details"]["atk_hp_inverted"])
        self.assertGreaterEqual(krau_inv["details"]["atk_pct"], 150.0)
        self.assertLessEqual(krau_inv["details"]["hp_pct"], 65.0)
        self.assertEqual(res_bad["stats"]["combat_set_audit"]["pure_mule_exempt_count"], 1)

        # 2) 合法 4+2 实战装 + 显式 pure_mule_heroes 全 PASS；2+2+2 默认拦 P0、allow_222=True 放行
        eq_krau_ok = _build_6("krau-ok", sets_42)
        eq_222 = _build_6("roana-222", sets_222)
        plan_222 = {
            "heroes": [
                _make_hero("h-krau", "Krau", eq_krau_ok, cr=15, hp=25000),
                _make_hero("h-roana", "Roana", eq_222, cr=15, hp=22000),
                _make_hero("h-mule", "ToolMule3Star", eq_mule_scrap, cr=15),
            ],
            "items": list(eq_krau_ok.values()) + list(eq_222.values()) + list(eq_mule_scrap.values()),
        }
        res_222_block = rr.audit_regear_plan(
            plan_222,
            plan_222,
            pve_protected=[],
            pure_mule_heroes=["ToolMule3Star"],
            allow_222=False,
        )
        self.assertIn(("Roana", "USABLE_HERO_BROKEN_SET"), {(f["hero"], f["code"]) for f in res_222_block["p0"]})
        res_222_pass = rr.audit_regear_plan(
            plan_222,
            plan_222,
            pve_protected=[],
            pure_mule_heroes=["ToolMule3Star"],
            allow_222=True,
        )
        self.assertEqual(res_222_pass["verdict"], "PASS", (res_222_pass["p0"], res_222_pass["p1"]))

        # 3) HTML 报告与 CLI 文本输出清晰展示 Check #15 明细与新 CLI 参数
        report_bad = rr.build_regear_report_data(
            plan_bad,
            plan_bad,
            rationales=rationales,
            pve_protected=[],
            pure_mule_heroes=["ToolMule3Star"],
        )
        html_doc = rr.render_regear_html(report_bad, title="Check #15 审核报告")
        self.assertIn("Check #15", html_doc)
        self.assertIn("USABLE_HERO_BROKEN_SET", html_doc)
        self.assertIn("ROLE_STAT_INVERSION", html_doc)
        self.assertIn("克劳乌", html_doc)
        self.assertIn("小泡芙", html_doc)
        self.assertNotIn(":root", html_doc)
        self.assertNotIn("100vh", html_doc)

        ns = e7_cli.build_parser().parse_args(
            [
                "regear-report",
                "--base",
                "b.json",
                "--plan",
                "p.json",
                "--pure-mule-heroes",
                "ToolMule3Star",
                "--allow-222",
                "--require-4-plus-2",
            ]
        )
        self.assertEqual(ns.pure_mule_heroes, "ToolMule3Star")
        self.assertTrue(ns.allow_222)
        self.assertTrue(ns.require_4_plus_2)

        with tempfile.TemporaryDirectory() as td:
            bp = os.path.join(td, "b.json")
            pp = os.path.join(td, "p.json")
            rp_file = os.path.join(td, "r.json")
            with open(bp, "w", encoding="utf-8") as fh:
                json.dump(plan_bad, fh, ensure_ascii=False)
            with open(pp, "w", encoding="utf-8") as fh:
                json.dump(plan_bad, fh, ensure_ascii=False)
            with open(rp_file, "w", encoding="utf-8") as fh:
                json.dump(rationales, fh, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "regear-report",
                    "--base",
                    bp,
                    "--plan",
                    pp,
                    "--rationales",
                    rp_file,
                    "--pve-protected",
                    "Sigret",
                    "--pure-mule-heroes",
                    "ToolMule3Star",
                    "--strict-exit",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("15项机械预审=NEEDS_FIX", proc.stdout)
            self.assertIn("Check#15", proc.stdout)
            self.assertIn("克劳乌", proc.stdout)

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("regear_report.py", "test_regear_report.py"):
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在 Python 分号语句: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    self.assertNotEqual(node.body[0].lineno, node.lineno, f"{fname}:{node.lineno} 单行 def")
            if not fname.startswith("test_"):
                self.assertIsNone(re.search(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/", src))


if __name__ == "__main__":
    unittest.main()
