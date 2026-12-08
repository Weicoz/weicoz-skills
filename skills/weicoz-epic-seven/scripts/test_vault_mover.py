#!/usr/bin/env python3
"""vault_mover.py 单元测试：保管箱规划、20件上限、弹窗件数校验取消熔断与审计落盘。"""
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
import vault_mover as vm


class FakeVaultMoverDriver:
    """确定性装备保管箱批量取出模拟驱动。"""

    def __init__(
        self,
        *,
        selected_count_override: int | None = None,
        popup_text_override: str | None = None,
    ) -> None:
        self.selected_count_override = selected_count_override
        self.popup_text_override = popup_text_override
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.selected_clicks = 0

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_vault.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if label.startswith("select_vault_item:"):
            self.selected_clicks += 1

    def read_selected_count_text(self) -> str:
        cnt = self.selected_count_override if self.selected_count_override is not None else self.selected_clicks
        return f"选择装备数量 {cnt} / 20"

    def read_popup_text(self) -> str:
        if self.popup_text_override is not None:
            return self.popup_text_override
        return f"已选择 {self.selected_clicks} 个装备 确定要 移动吗？"


class TestVaultMover(unittest.TestCase):
    def _build_export(self, path: str) -> None:
        items = [
            {
                "id": f"v-{i}",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": True,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            }
            for i in range(3)
        ]
        items.append({
            "id": "bag-only",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 88,
            "enhance": 0,
            "storage": False,
            "main": {"type": "Attack", "value": 100},
            "substats": [
                {"type": "Speed", "value": 5, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
            ],
        })
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heroes": [], "items": items}, f, ensure_ascii=False)

    def test_parsers_and_batch_limit_guard(self) -> None:
        self.assertEqual(vm.parse_vault_selected_count("选择装备数量 3 / 20"), (3, 20))
        self.assertEqual(vm.parse_vault_confirm_popup("已选择 3 个装备\n确定要 移动吗"), (True, 3))
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            plan = vm.plan_vault_moves_from_export(exp, limit=20)
            self.assertEqual(plan["selected_count"], 3)
            self.assertTrue(all(r["location"] == "vault" for r in plan["plan_rows"]))
            with self.assertRaises(vm.VaultMoveSafetyError) as ctx:
                vm.plan_vault_moves_from_export(exp, limit=21)
            self.assertEqual(ctx.exception.code, "BATCH_LIMIT_VIOLATION")

    def test_execute_success_popup_mismatch_cancel_and_dry_run_zero_taps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            plan = vm.plan_vault_moves_from_export(exp, limit=20)
            coords = [(186, 220), (377, 220), (567, 220)]

            # 1) dry_run 严格 0 点击
            drv_dry = FakeVaultMoverDriver()
            rep_dry = vm.VaultMoverStateMachine(plan, drv_dry, tap_coords=coords, dry_run=True).run()
            self.assertEqual(rep_dry["status"], "dry_run_planned")
            self.assertEqual(drv_dry.taps, [])

            # 2) execute 正常完成 + 审计落盘
            ok_audit = os.path.join(td, "vault_ok.json")
            drv_ok = FakeVaultMoverDriver()
            rep_ok = vm.VaultMoverStateMachine(
                plan, drv_ok, tap_coords=coords, dry_run=False, wave_label="vm-w1", audit_log=ok_audit,
            ).run()
            self.assertEqual(rep_ok["status"], "completed")
            self.assertEqual(rep_ok["moved_count"], 3)
            self.assertIn(vm.VAULT_MOVE_COORDS["confirm_btn"], [xy for xy, _ in drv_ok.taps])
            self.assertTrue(os.path.isfile(ok_audit))
            self.assertTrue(os.path.isfile(os.path.join(td, "vault_ok.md")))

            # 3) 确认弹窗件数不一致 -> 立即点取消并保底落盘 aborted 审计，绝不点确认
            ab_audit = os.path.join(td, "vault_abort.json")
            drv_bad = FakeVaultMoverDriver(popup_text_override="已选择2个装备 确定要移动吗")
            with self.assertRaises(vm.VaultMoveSafetyError) as ctx:
                vm.VaultMoverStateMachine(
                    plan, drv_bad, tap_coords=coords, dry_run=False, audit_log=ab_audit,
                ).run()
            self.assertEqual(ctx.exception.code, "POPUP_COUNT_MISMATCH")
            tap_xys = [xy for xy, _ in drv_bad.taps]
            self.assertIn(vm.VAULT_MOVE_COORDS["cancel_btn"], tap_xys)
            self.assertNotIn(vm.VAULT_MOVE_COORDS["confirm_btn"], tap_xys)
            with open(ab_audit, encoding="utf-8") as f:
                ab_saved = json.load(f)
            self.assertEqual(ab_saved["status"], "aborted")
            self.assertEqual(ab_saved["error"]["code"], "POPUP_COUNT_MISMATCH")

            # 4) 选中计数区不符 -> 点重置中止
            drv_cnt = FakeVaultMoverDriver(selected_count_override=2)
            with self.assertRaises(vm.VaultMoveSafetyError) as ctx2:
                vm.VaultMoverStateMachine(plan, drv_cnt, tap_coords=coords, dry_run=False).run()
            self.assertEqual(ctx2.exception.code, "SELECTION_COUNT_MISMATCH")
            self.assertIn(vm.VAULT_MOVE_COORDS["reset_btn"], [xy for xy, _ in drv_cnt.taps])

            # 5) CLI dry-run 烟测
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "vault-move", "--export", exp, "--limit", "10", "--dry-run", "--json-out"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["planned_count"], 3)

        ns = e7_cli.build_parser().parse_args(["vault-move", "--export", "x.json", "--limit", "15", "--dry-run"])
        self.assertEqual(ns.cmd, "vault-move")
        self.assertEqual(ns.limit, 15)

    def test_audit_regressions_p1_3_p1_4_p2_1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # P1-3: heroes 为空但保管箱装备含 ingameEquippedId -> 严格排除
            exp_p = os.path.join(td, "vault_eq.json")
            item_eq = {
                "id": "veq-1",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": True,
                "ingameEquippedId": "hero-999",
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                ],
            }
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [item_eq]}, f)
            plan = vm.plan_vault_moves_from_export(exp_p, limit=20)
            self.assertEqual(plan["selected_count"], 0)

            # P2-1: 列表形式 tap_coords 越界或重复坐标均必抛 CONFIG_ERROR
            for bad_coords in ([(1280, 220)], [(-1, 220)], [(186, 720)], [(186, 220), (186, 220)]):
                with self.assertRaises(vm.VaultMoveSafetyError) as ctx_c:
                    vm.VaultMoverStateMachine(plan, tap_coords=bad_coords, dry_run=True)
                self.assertEqual(ctx_c.exception.code, "CONFIG_ERROR")

            # P1-4: CLI 前置熔断保底落盘 aborted 审计报告
            ab_log = os.path.join(td, "vault_pre_abort.json")
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "vault-move", "--export", exp_p, "--limit", "25", "--audit-log", ab_log, "--dry-run"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(os.path.isfile(ab_log))
            self.assertTrue(os.path.isfile(os.path.join(td, "vault_pre_abort.md")))
            with open(ab_log, encoding="utf-8") as f:
                ab_data = json.load(f)
            self.assertEqual(ab_data["status"], "aborted")
            self.assertEqual(ab_data["error"]["code"], "BATCH_LIMIT_VIOLATION")

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("vault_mover.py", "test_vault_mover.py"):
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    self.assertNotEqual(node.body[0].lineno, node.lineno, f"{fname}:{node.lineno} 单行 def")
            for lineno, line in enumerate(src.splitlines(), 1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符")
            if not fname.startswith("test_"):
                self.assertIsNone(re.search(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/", src))


if __name__ == "__main__":
    unittest.main()
