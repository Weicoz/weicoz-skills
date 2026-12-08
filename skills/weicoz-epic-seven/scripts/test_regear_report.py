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
            self.assertEqual(audit_loaded["summary"]["changed_heroes"], 1)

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
