#!/usr/bin/env python3
"""dispose_runner.py 全量 Fail-Closed 门禁与精准出售/萃取管线离线单元测试（零触碰模拟器）。"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import sys
import tempfile
import tokenize
import unittest
from contextlib import redirect_stderr, redirect_stdout
from typing import Any
from unittest import mock as _mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dispose_runner as dr
import e7_cli
import gear_eval as ge
import lock_runner as lr


def _make_item(
    item_id: str,
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    rank: str = "Epic",
    level: int = 85,
    enhance: int = 0,
    locked: bool = False,
    storage: bool = False,
    equipped: bool = False,
    main_type: str = "Attack",
    main_val: int = 500,
    subs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    it: dict[str, Any] = {
        "id": item_id,
        "ingameId": f"ig_{item_id}",
        "gear": gear,
        "set": set_name,
        "rank": rank,
        "level": level,
        "enhance": enhance,
        "locked": locked,
        "storage": storage,
        "main": {"type": main_type, "value": main_val},
        "substats": subs
        if subs is not None
        else [
            {"type": "Speed", "value": 2},
            {"type": "AttackPercent", "value": 4},
            {"type": "CriticalHitChancePercent", "value": 3},
            {"type": "EffectResistancePercent", "value": 4},
        ],
    }
    if equipped:
        it["equippedByName"] = "Vildred"
    return it


def _card_text_for(it: dict[str, Any]) -> str:
    gear_zh = ge.GEAR_ZH.get(it["gear"], it["gear"])
    set_zh = ge.SET_ZH.get(it["set"], it["set"])
    rank_zh = ge.RANK_ZH.get(it["rank"], it["rank"])
    enh = int(it.get("enhance", 0))
    enh_part = f"+{enh} | " if enh > 0 else ""
    ui_map = {
        "Attack": ("攻击力", ""),
        "AttackPercent": ("攻击力", "%"),
        "Health": ("生命值", ""),
        "HealthPercent": ("生命值", "%"),
        "Defense": ("防御力", ""),
        "DefensePercent": ("防御力", "%"),
        "Speed": ("速度", ""),
        "CriticalHitChancePercent": ("暴击率", "%"),
        "CriticalHitDamagePercent": ("暴击伤害", "%"),
        "EffectivenessPercent": ("效果命中", "%"),
        "EffectResistancePercent": ("效果抗性", "%"),
    }
    m_lbl, m_suf = ui_map[it["main"]["type"]]
    m_val = it["main"]["value"]
    if enh == 0 and m_val >= 100:
        m_val = int(round(m_val / 5.0))
    parts = [f"{enh_part}{it['level']}", f"{rank_zh}{gear_zh}", f"{m_lbl} | {m_val}{m_suf}"]
    for s in it["substats"]:
        sl, ss = ui_map[s["type"]]
        parts.append(f"{sl} | {s['value']}{ss}")
    parts.append(f"装备分数 | {int(round(ge.est_ingame_es(it)))}")
    parts.append(f"{set_zh}(0/4)")
    return " | ".join(parts)


def _make_lock_crop(
    *, locked: bool, unknown: bool = False, arrange_dark: bool = False
) -> list[list[tuple[int, int, int]]]:
    if arrange_dark:
        # Origin 8.8 整理模式实测无锁按钮纯暗底背景（mean_bgr ≈ [35.6, 18.1, 42.7]）
        return [[(36, 18, 43) for _ in range(45)] for _ in range(35)]
    if unknown:
        # 弹窗遮挡/高亮异色异常区域（other_bright_pixels 满屏 -> unknown）
        return [[(210, 175, 45) for _ in range(45)] for _ in range(35)]
    total = 45 * 35
    if locked:
        bright_n = int(round(total * 0.71))
        fg, bg = (235, 235, 238), (36, 36, 42)
    else:
        bright_n = int(round(total * 0.10))
        fg, bg = (160, 160, 165), (15, 15, 28)
    flat = [fg if i < bright_n else bg for i in range(total)]
    return [flat[r * 45 : (r + 1) * 45] for r in range(35)]


class FakeDisposeDriver:
    """可控离线整理模式驱动（完整满足 DisposeDriver 必填安全契约 + 页面/结算态仿真）。"""

    def __init__(
        self,
        *,
        cell_cards: dict[int, tuple[dict[str, str], str]],
        modal_text: str,
        post_confirm_modal_text: str = "已获得装备根源。",
        confirm_btn_text: str = "确认",
        in_arrange: bool = True,
        initial_residual_count: int = 0,
        reset_btn_works: bool = True,
        reenter_clears: bool = True,
        confirm_settles: bool = True,
        prescan_cells: list[dict[str, Any]] | None = None,
        live_lock_state: str = "unlocked",
        swallow_deselect: int = 0,
        cropped_tight_card: bool = False,
        top_bar_override: str | None = None,
    ) -> None:
        self.cell_cards = dict(cell_cards)
        self.modal_text = modal_text
        self.post_confirm_modal_text = post_confirm_modal_text
        self.confirm_btn_text = confirm_btn_text
        self.in_arrange = in_arrange
        self.residual_count = initial_residual_count
        self.reset_btn_works = reset_btn_works
        self.reenter_clears = reenter_clears
        self.confirm_settles = confirm_settles
        self._prescan = prescan_cells
        self.live_lock_state = live_lock_state
        self.swallow_deselect = swallow_deselect
        self.cropped_tight_card = cropped_tight_card
        self.top_bar_override = top_bar_override
        self.selected_cells: set[int] = set()
        self.last_cell: int | None = None
        self.confirmed_tapped: bool = False
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.env_verified = False
        self.full_ocr_calls = 0

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> Any:
        return None

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self.taps.append((xy, label))
        if label in ("enter_arrange_mode", "pre_clear_reenter_arrange"):
            self.in_arrange = True
            if label == "pre_clear_reenter_arrange" and self.reenter_clears:
                self.residual_count = 0
                self.selected_cells.clear()
        elif label in ("pre_clear_cancel_arrange",):
            self.in_arrange = False
        elif label in ("pre_clear_reset_btn", "abort_cleanup_reset"):
            if self.reset_btn_works:
                self.residual_count = 0
                self.selected_cells.clear()
        elif label.startswith("dispose_cell_"):
            idx = int(label.split("_i")[-1])
            self.last_cell = idx
            if idx in self.selected_cells:
                self.selected_cells.remove(idx)
            else:
                self.selected_cells.add(idx)
        elif label.startswith(("deselect_mismatch:", "deselect_live_locked:")):
            idx = int(label.split(":")[1].split("_")[0])
            if idx in self.selected_cells:
                if self.swallow_deselect > 0:
                    self.swallow_deselect -= 1
                else:
                    self.selected_cells.remove(idx)
        elif label.startswith("restore_already_picked:"):
            idx = int(label.split(":")[1])
            self.selected_cells.add(idx)
        elif label.startswith("confirm_"):
            self.confirmed_tapped = True
            if self.confirm_settles:
                self.selected_cells.clear()
                self.in_arrange = False

    def swipe(self, s_xy, e_xy, duration_ms=350, wait_s=0.25, label="") -> None:
        self.swipes.append((s_xy, e_xy, label))

    def read_top_bar_text(self) -> str:
        if self.top_bar_override is not None:
            return self.top_bar_override
        if self.in_arrange:
            return "快速选择 出售 萃取 筛选 取消"
        return "装备 背包 管理 筛选"

    def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
        if self._prescan is not None:
            return list(self._prescan)
        out = [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
        for idx, (probe, _) in self.cell_cards.items():
            sc = float(probe["score"]) if probe.get("score", "").isdigit() else None
            out[idx] = {"cell_index": idx, "empty": False, "rank_color": "Epic", "score": sc}
        return out

    def read_selected_count_text(self) -> str:
        cnt = self.residual_count + len(self.selected_cells)
        return "[0]" if cnt == 0 else f"[{cnt}]"

    def read_empty_selection_text(self) -> str:
        cnt = self.residual_count + len(self.selected_cells)
        return "未选择道具。" if cnt == 0 else self.read_card_text()

    def read_card_quick_probe(self) -> dict[str, str]:
        if self.last_cell is None or self.last_cell not in self.cell_cards:
            return {"header": "", "score": ""}
        return dict(self.cell_cards[self.last_cell][0])

    def read_card_tight_text(self) -> str:
        if self.last_cell is None or self.last_cell not in self.cell_cards:
            return ""
        txt = self.cell_cards[self.last_cell][1]
        return txt.replace("效果抗性 | 4%", "") if self.cropped_tight_card else txt

    def read_card_text(self) -> str:
        self.full_ocr_calls += 1
        if self.last_cell is None or self.last_cell not in self.cell_cards:
            return ""
        return self.cell_cards[self.last_cell][1]

    def read_lock_icon_crop(self) -> Any:
        if self.live_lock_state == "arrange_dark":
            return _make_lock_crop(locked=False, arrange_dark=True)
        if self.live_lock_state == "locked":
            return _make_lock_crop(locked=True)
        if self.live_lock_state == "unknown":
            return _make_lock_crop(locked=False, unknown=True)
        return _make_lock_crop(locked=False)

    def read_confirm_modal_text(self) -> str:
        if self.confirmed_tapped and self.confirm_settles:
            return self.post_confirm_modal_text
        return self.modal_text

    def read_confirm_button_text(self) -> str:
        return self.confirm_btn_text


class TestDisposeRunner(unittest.TestCase):
    def test_01_all_fail_closed_hard_redlines_and_p0_4_bypass_prevention(self) -> None:
        # 1) 已锁装备（含 locked 与规范化后的 locked_in_export）一律拦截 LOCKED_ITEM_FORBIDDEN
        for bad_lk in (_make_item("lk_1", locked=True), {**_make_item("lk_2"), "locked_in_export": True}):
            for act in ("sell", "extract"):
                with self.assertRaises(dr.DisposeSafetyError) as ctx:
                    dr.validate_dispose_targets([bad_lk], action=act, allow_max15=True)
                self.assertEqual(ctx.exception.code, "LOCKED_ITEM_FORBIDDEN")

        # 2) 保管箱（含 storage=True 与 location="vault"）一律拦截 VAULT_ITEM_FORBIDDEN
        for bad_v in (_make_item("v_1", storage=True), {**_make_item("v_2"), "location": "vault"}):
            with self.assertRaises(dr.DisposeSafetyError) as ctx_v:
                dr.validate_dispose_targets([bad_v], action="extract")
            self.assertEqual(ctx_v.exception.code, "VAULT_ITEM_FORBIDDEN")

        # 3) P0-4: 缺失/负值/非法 enhance 与缺失/<=0 level 直接 TARGET_INCOMPLETE，严禁静默降级为 0/85
        for bad_enh in (None, -1, 16, "abc", True):
            it_bad = _make_item("bad_enh")
            it_bad["enhance"] = bad_enh
            with self.assertRaises(dr.DisposeSafetyError) as ctx_be:
                dr.validate_dispose_targets([it_bad], action="extract")
            self.assertEqual(ctx_be.exception.code, "TARGET_INCOMPLETE")
        for bad_lv in (None, 0, -85, "xx", False):
            it_bad = _make_item("bad_lv")
            it_bad["level"] = bad_lv
            with self.assertRaises(dr.DisposeSafetyError) as ctx_bl:
                dr.validate_dispose_targets([it_bad], action="sell")
            self.assertEqual(ctx_bl.exception.code, "TARGET_INCOMPLETE")

        # 4) extract 严禁 enhance > 0 或 level >= 88（--allow-max15 不可放宽）
        with self.assertRaises(dr.DisposeSafetyError) as ctx_e:
            dr.validate_dispose_targets([_make_item("enh_3", enhance=3)], action="extract", allow_max15=True)
        self.assertEqual(ctx_e.exception.code, "EXTRACT_ENHANCED_FORBIDDEN")
        with self.assertRaises(dr.DisposeSafetyError) as ctx_88:
            dr.validate_dispose_targets([_make_item("lv_88", level=88)], action="extract", allow_max15=True)
        self.assertEqual(ctx_88.exception.code, "EXTRACT_LV88_FORBIDDEN")

        # 5) sell 默认严禁 +15，显式 --allow-max15 才放行
        p15 = _make_item("sell_p15", enhance=15)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_15:
            dr.validate_dispose_targets([p15], action="sell", allow_max15=False)
        self.assertEqual(ctx_15.exception.code, "SELL_MAX15_FORBIDDEN")
        self.assertEqual(dr.validate_dispose_targets([p15], action="sell", allow_max15=True)[0]["id"], "sell_p15")

        # 6) 已穿戴拦截
        with self.assertRaises(dr.DisposeSafetyError) as ctx_eq:
            dr.validate_dispose_targets([_make_item("eq_1", equipped=True)], action="sell")
        self.assertEqual(ctx_eq.exception.code, "EQUIPPED_ITEM_FORBIDDEN")

    def test_02_p0_1_no_slot_tabs_in_arrange_and_page_guard(self) -> None:
        # 多部位含 Armor(421,116 紧邻出售 424,104) 与 Ring(577,120 紧邻萃取 576,103)
        t_armor = _make_item("arm_1", gear="Armor", set_name="SpeedSet", main_type="Defense", main_val=300)
        t_ring = _make_item("rng_1", gear="Ring", set_name="SpeedSet", main_type="AttackPercent", main_val=60)
        targets = dr.validate_dispose_targets([t_armor, t_ring], action="sell")
        es_a = int(round(targets[0]["es"]))
        es_r = int(round(targets[1]["es"]))
        cards = {
            0: ({"header": "85 传说铠甲", "score": str(es_a)}, _card_text_for(t_armor)),
            1: ({"header": "85 传说戒指", "score": str(es_r)}, _card_text_for(t_ring)),
        }
        drv = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="出售 确定要出售选中的2件道具？",
            post_confirm_modal_text="已出售，获得 48,000 金币。",
            in_arrange=True,
        )
        rep = dr.DisposeStateMachine(
            targets,
            action="sell",
            driver=drv,
            dry_run=False,
            already_in_arrange=True,
            max_grid_pages=1,
        ).run()
        self.assertEqual(rep["status"], "completed")
        self.assertTrue(rep["confirmed"])
        # 整理态内绝不允许点击任何 bag_slot_tabs 坐标（尤其 Armor(421,116) / Ring(577,120)）！
        forbidden_slot_xys = set(dr.DISPOSE_COORDS["bag_slot_tabs"].values())
        tapped_xys = [xy for xy, _ in drv.taps]
        self.assertEqual(forbidden_slot_xys.intersection(tapped_xys), set())
        self.assertIn(dr.DISPOSE_COORDS["sell_btn"], tapped_xys)
        self.assertIn(dr.DISPOSE_COORDS["modal_confirm_btn_sell"], tapped_xys)

        # 顶栏既非普通背包也非整理页 -> 页面守卫 Fail-Closed ARRANGE_PAGE_GUARD_FAILED
        drv_bad_page = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="",
            in_arrange=False,
            top_bar_override="秘密商店 召唤 购买",
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_pg:
            dr.DisposeStateMachine(targets, action="sell", driver=drv_bad_page, dry_run=False).run()
        self.assertEqual(ctx_pg.exception.code, "ARRANGE_PAGE_GUARD_FAILED")
        self.assertEqual(drv_bad_page.taps, [])

    def test_03_p0_2_modal_strict_sell_extract_confirm_btn_and_post_verify(self) -> None:
        # 1) parse_dispose_selected_count 剥离 | 并屏蔽 1017/1200 与 (0/4)
        self.assertEqual(dr.parse_dispose_selected_count("[0]"), 0)
        self.assertEqual(dr.parse_dispose_selected_count("| [3] |"), 3)
        self.assertEqual(dr.parse_dispose_selected_count("已选 (2)"), 2)
        self.assertIsNone(dr.parse_dispose_selected_count("1017/1200"))
        self.assertIsNone(dr.parse_dispose_selected_count("速度套装(0/4)"))
        self.assertIsNone(dr.parse_dispose_selected_count(""))

        # 2) 出售弹窗严格正则：含奖励数「获得 2 个金币」但无「确定要出售选中的N件道具」必须拒绝！
        ok_reward, reasons_r, _ = dr.verify_dispose_confirm_modal(
            "出售 可获得 2 个金币奖励", action="sell", expected_count=2
        )
        self.assertFalse(ok_reward)
        self.assertTrue(any("确定要出售选中的2件道具" in r for r in reasons_r))

        ok_sell_exact, _, cnt_s = dr.verify_dispose_confirm_modal(
            "出售 | 确定要出售选中的 2 件道具？", action="sell", expected_count=2
        )
        self.assertTrue(ok_sell_exact)
        self.assertEqual(cnt_s, 2)

        # 3) 萃取弹窗实测原文（无件数）通过，且拦截 +1..+15 / 全角 ＋15 / 最大强化
        ok_ext, _, cnt_e = dr.verify_dispose_confirm_modal(
            "萃取装备：要萃取装备以获得装备根源吗？", action="extract", expected_count=3
        )
        self.assertTrue(ok_ext)
        self.assertEqual(cnt_e, 3)
        for bad_ext in (
            "萃取装备：含 +3 装备以获得装备根源",
            "萃取装备：含 ＋15 装备以获得装备根源",
            "萃取装备：含最大强化装备以获得装备根源",
        ):
            self.assertFalse(dr.verify_dispose_confirm_modal(bad_ext, action="extract", expected_count=1)[0], bad_ext)

        # 4) 端到端萃取：校准 (747,527)/(533,528)，确认按钮 OCR 校验 + 确认后结算校验
        t1 = _make_item("ext_1", enhance=0, level=85)
        norm = dr.validate_dispose_targets([t1], action="extract")
        es1 = int(round(norm[0]["es"]))
        cards = {0: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1))}

        # 按钮区误读为「取消」 -> CONFIRM_BTN_MISMATCH 且绝不点确认按钮
        drv_bad_btn = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="萃取装备：要萃取装备以获得装备根源吗？",
            confirm_btn_text="取消",
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_btn:
            dr.DisposeStateMachine(norm, action="extract", driver=drv_bad_btn, dry_run=False, already_in_arrange=True).run()
        self.assertEqual(ctx_btn.exception.code, "CONFIRM_BTN_MISMATCH")
        self.assertNotIn(dr.DISPOSE_COORDS["modal_confirm_btn_extract"], [xy for xy, _ in drv_bad_btn.taps])

        # 点击确认后弹窗未关闭（confirm_settles=False）-> CONFIRM_POST_VERIFY_FAILED 且 confirmed=False
        drv_stuck = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="萃取装备：要萃取装备以获得装备根源吗？",
            confirm_settles=False,
        )
        t_stuck = [0.0]
        sm_stuck = dr.DisposeStateMachine(
            norm,
            action="extract",
            driver=drv_stuck,
            dry_run=False,
            already_in_arrange=True,
            clock_fn=lambda: t_stuck[0],
            sleep_fn=lambda s: t_stuck.__setitem__(0, t_stuck[0] + s),
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_post:
            sm_stuck.run()
        self.assertEqual(ctx_post.exception.code, "CONFIRM_POST_VERIFY_FAILED")
        self.assertFalse(sm_stuck.confirmed)
        self.assertGreaterEqual(t_stuck[0], 3.5)

        # 正常萃取确认后提示「已获得装备根源。」 -> completed & confirmed=True
        drv_ok = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="萃取装备：要萃取装备以获得装备根源吗？",
            post_confirm_modal_text="已获得装备根源。",
            confirm_btn_text="萃取",
            cropped_tight_card=True,
        )
        rep_ok = dr.DisposeStateMachine(
            norm, action="extract", driver=drv_ok, dry_run=False, already_in_arrange=True, max_grid_pages=1
        ).run()
        self.assertEqual(rep_ok["status"], "completed")
        self.assertTrue(rep_ok["confirmed"])
        self.assertGreaterEqual(drv_ok.full_ocr_calls, 1)

    def test_04_p0_3_driver_contract_pre_clear_abort_cleanup_and_lock_unknown(self) -> None:
        t1 = _make_item("pc_1", enhance=0, level=85)
        norm = dr.validate_dispose_targets([t1], action="sell")
        es1 = int(round(norm[0]["es"]))
        cards = {0: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1))}

        # 1) 缺少必填安全契约方法 -> Fail-Closed DRIVER_CONTRACT_ERROR（绝不 Fail-Open）
        class _IncompleteDriver:
            def verify_environment(self) -> None:
                return None

        with self.assertRaises(dr.DisposeSafetyError) as ctx_c:
            dr.DisposeStateMachine(norm, action="sell", driver=_IncompleteDriver(), dry_run=False).run()  # type: ignore[arg-type]
        self.assertEqual(ctx_c.exception.code, "DRIVER_CONTRACT_ERROR")

        # 2) pre_clear_check：启动前残留 2 件，点重置按钮失效后自动走取消重进归 0
        drv_pc = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="出售 确定要出售选中的1件道具？",
            initial_residual_count=2,
            reset_btn_works=False,
            reenter_clears=True,
        )
        rep_pc = dr.DisposeStateMachine(
            norm,
            action="sell",
            driver=drv_pc,
            dry_run=False,
            stop_at_confirm=True,
            already_in_arrange=True,
            max_grid_pages=1,
        ).run()
        self.assertEqual(rep_pc["status"], "stopped_at_confirm")
        self.assertEqual(rep_pc["pre_cleared_count"], 2)
        self.assertIn("pre_clear_reenter_arrange", [lbl for _, lbl in drv_pc.taps])

        # 3) 实屏锁态为 unknown 也必须 Fail-Closed LIVE_LOCKED_ITEM_ABORT
        drv_unk = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="出售 确定要出售选中的1件道具？",
            live_lock_state="unknown",
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_u:
            dr.DisposeStateMachine(norm, action="sell", driver=drv_unk, dry_run=False, already_in_arrange=True).run()
        self.assertEqual(ctx_u.exception.code, "LIVE_LOCKED_ITEM_ABORT")

        # 4) Stage-2 等级校验：卡面为 Lv88 而目标为 Lv85 -> 绝不误选（NO_ITEMS_SELECTED）
        lv88_txt = _card_text_for(t1).replace("85 | ", "88 | ", 1)
        self.assertNotIn("85", lv88_txt)
        lv88_card = {0: ({"header": "", "score": str(es1)}, lv88_txt)}
        drv_lv = FakeDisposeDriver(cell_cards=lv88_card, modal_text="出售 确定要出售选中的1件道具？")
        with self.assertRaises(dr.DisposeSafetyError) as ctx_lv:
            dr.DisposeStateMachine(
                norm, action="sell", driver=drv_lv, dry_run=False, already_in_arrange=True, max_grid_pages=1
            ).run()
        self.assertEqual(ctx_lv.exception.code, "NO_ITEMS_SELECTED")

    def test_05_p2_canonical_id_dedup_rules_cli_and_code_quality(self) -> None:
        it1 = _make_item("dedup_1", enhance=0, level=85)
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [it1], "heroes": []}, fh)
            # 同时传 id 与 ingameId 指向同一件装备 -> 按规范主 id 去重为 1 件
            loaded = dr.load_dispose_targets(action="extract", ids="dedup_1, ig_dedup_1", export_path=exp)
            self.assertEqual([t["id"] for t in loaded["targets"]], ["dedup_1"])

            parser = e7_cli.build_parser()
            args_dry = parser.parse_args([
                "dispose", "--action", "extract", "--ids", "dedup_1,ig_dedup_1", "--export", exp, "--json-out",
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = dr.run_dispose_cli(args_dry)
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["planned_count"], 1)
            self.assertEqual(rep["mode"], "dry-run")

        for fname in ("dispose_runner.py", "test_dispose_runner.py"):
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

    def test_06_round2_review_p1_p2_regression(self) -> None:
        # 1) P1-1a: 多部位混跑从普通背包进整理前必点 bag_slot_tabs["All"]，且右三->左三切换必 reset_main_all 防残留
        t_ring = _make_item("mg_ring", gear="Ring", set_name="SpeedSet", main_type="AttackPercent", main_val=60)
        t_armor = _make_item("mg_armor", gear="Armor", set_name="SpeedSet", main_type="Defense", main_val=300)
        norm_mg = dr.validate_dispose_targets([t_ring, t_armor], action="sell")
        es_r = int(round(norm_mg[0]["es"]))
        es_a = int(round(norm_mg[1]["es"]))
        mg_cards = {
            0: ({"header": "85 传说戒指", "score": str(es_r)}, _card_text_for(t_ring)),
            1: ({"header": "85 传说铠甲", "score": str(es_a)}, _card_text_for(t_armor)),
        }
        drv_mg = FakeDisposeDriver(
            cell_cards=mg_cards,
            modal_text="出售 确定要出售选中的2件道具？",
            post_confirm_modal_text="已出售，已获得 48,000 金币。",
            in_arrange=False,
        )
        sm_mg = dr.DisposeStateMachine(
            norm_mg, action="sell", driver=drv_mg, dry_run=False, already_in_arrange=False, max_grid_pages=1
        )
        rep_mg = sm_mg.run()
        self.assertEqual(rep_mg["status"], "completed")
        self.assertEqual(sm_mg._arrange_slot_tab, "All")
        mg_labels = [lbl for _, lbl in drv_mg.taps]
        self.assertIn("bag_slot_tab:All", mg_labels)
        idx_all = mg_labels.index("bag_slot_tab:All")
        idx_enter = mg_labels.index("enter_arrange_mode")
        self.assertLess(idx_all, idx_enter)
        # 进入整理后绝不允许再出现任何 slot_tab 点击
        self.assertFalse(any("slot_tab" in lbl for lbl in mg_labels[idx_enter:]))
        # Ring(AttackPercent) 与 Armor(use_main=None) 混跑时，reset_main_all 至少执行 2 次（首件设主属 + 次件清残留）
        self.assertGreaterEqual(mg_labels.count("reset_main_all"), 2)

        # 2) P1-1b: 单一左三部位（Weapon）从普通背包进整理，记录 _arrange_slot_tab="Weapon" 且禁用 main_stat_btn
        t_wep = _make_item("sg_wep", gear="Weapon", set_name="SpeedSet", main_type="Attack", main_val=500)
        norm_wep = dr.validate_dispose_targets([t_wep], action="sell")
        es_w = int(round(norm_wep[0]["es"]))
        drv_wep = FakeDisposeDriver(
            cell_cards={0: ({"header": "85 传说武器", "score": str(es_w)}, _card_text_for(t_wep))},
            modal_text="出售 确定要出售选中的1件道具？",
            post_confirm_modal_text="已出售。",
            in_arrange=False,
        )
        sm_wep = dr.DisposeStateMachine(
            norm_wep, action="sell", driver=drv_wep, dry_run=False, already_in_arrange=False, max_grid_pages=1
        )
        rep_wep = sm_wep.run()
        self.assertEqual(rep_wep["status"], "completed")
        self.assertEqual(sm_wep._arrange_slot_tab, "Weapon")
        wep_labels = [lbl for _, lbl in drv_wep.taps]
        self.assertIn("bag_slot_tab:Weapon", wep_labels)
        self.assertNotIn("open_main_panel", wep_labels)

        # 3) P1-2: AdbDisposeDriver 具备 read_lock_icon_crop() 且按 lock_icon_roi 裁剪
        self.assertTrue(hasattr(dr.AdbDisposeDriver, "read_lock_icon_crop"))
        with _mock.patch.object(dr.fd, "discover_adb_and_nemu", return_value={
            "adb_path": "/mock/adb", "nemu_folder": "", "nemu_dll": "", "serial": "127.0.0.1:16384",
            "aes_config_json": "", "sources": {},
        }):
            adb_drv = dr.AdbDisposeDriver(capturer=_mock.MagicMock(), ocr_engine=_mock.MagicMock())
        if dr.fd.np is not None:
            adb_drv.last_frame = dr.fd.np.zeros((720, 1280, 3), dtype=dr.fd.np.uint8)
            crop = adb_drv.read_lock_icon_crop()
            x1, y1, x2, y2 = dr.DISPOSE_COORDS["lock_icon_roi"]
            self.assertEqual(crop.shape, (y2 - y1, x2 - x1, 3))

        # 4) P2-1: _ensure_clean_arrange_start 尝试 2 取消未回普通背包 -> PRE_CLEAR_FAILED 且绝不盲点管理/整理
        class _CancelStuckDriver(FakeDisposeDriver):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                self.taps.append((xy, label))
                # 故意让 cancel_btn 不生效，仍滞留整理态

        drv_cs = _CancelStuckDriver(
            cell_cards={0: ({"header": "85 传说武器", "score": str(es_w)}, _card_text_for(t_wep))},
            modal_text="出售 确定要出售选中的1件道具？",
            initial_residual_count=2,
            reset_btn_works=False,
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_cs:
            dr.DisposeStateMachine(norm_wep, action="sell", driver=drv_cs, dry_run=False, already_in_arrange=True).run()
        self.assertEqual(ctx_cs.exception.code, "PRE_CLEAR_FAILED")
        cs_labels = [lbl for _, lbl in drv_cs.taps]
        self.assertNotIn("pre_clear_reopen_manage", cs_labels)
        self.assertNotIn("pre_clear_reenter_arrange", cs_labels)

        # 尝试 2 重进整理后未出现整理顶栏 -> PRE_CLEAR_FAILED 且 _in_arrange_mode 保持 False
        class _ReenterFailDriver(FakeDisposeDriver):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                if label == "pre_clear_reenter_arrange":
                    self.taps.append((xy, label))
                    self.in_arrange = False
                    return
                super().tap(xy, wait_s=wait_s, label=label)

        drv_rf = _ReenterFailDriver(
            cell_cards={0: ({"header": "85 传说武器", "score": str(es_w)}, _card_text_for(t_wep))},
            modal_text="出售 确定要出售选中的1件道具？",
            initial_residual_count=2,
            reset_btn_works=False,
        )
        sm_rf = dr.DisposeStateMachine(norm_wep, action="sell", driver=drv_rf, dry_run=False, already_in_arrange=True)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_rf:
            sm_rf.run()
        self.assertEqual(ctx_rf.exception.code, "PRE_CLEAR_FAILED")
        self.assertFalse(sm_rf._in_arrange_mode)

        # 5) P2-2: sell 确认后弹窗残留「预计获得」/「出售选中的1件道具」必须判失败（绝不误判已成交）
        class _SellFakePositiveDriver(FakeDisposeDriver):
            def __init__(self, stuck_text: str) -> None:
                super().__init__(
                    cell_cards={0: ({"header": "85 传说武器", "score": str(es_w)}, _card_text_for(t_wep))},
                    modal_text="出售 确定要出售选中的1件道具？",
                    confirm_settles=False,
                )
                self._stuck_text = stuck_text

            def read_confirm_modal_text(self) -> str:
                return self._stuck_text if self.confirmed_tapped else self.modal_text

        for bad_post in ("预计获得 48,000 金币", "出售选中的 1 件道具"):
            drv_fp = _SellFakePositiveDriver(bad_post)
            t_fp = [0.0]
            sm_fp = dr.DisposeStateMachine(
                norm_wep,
                action="sell",
                driver=drv_fp,
                dry_run=False,
                already_in_arrange=True,
                max_grid_pages=1,
                clock_fn=lambda: t_fp[0],
                sleep_fn=lambda s: t_fp.__setitem__(0, t_fp[0] + s),
            )
            with self.assertRaises(dr.DisposeSafetyError) as ctx_fp:
                sm_fp.run()
            self.assertEqual(ctx_fp.exception.code, "CONFIRM_POST_VERIFY_FAILED", bad_post)
            self.assertFalse(sm_fp.confirmed)

        # 6) P2-3: _safe_tap 拦截 bag_slot_tab:* 且 run() 将 validate_dispose_targets 规范化结果写回 self.targets
        sm_guard = dr.DisposeStateMachine(norm_wep, action="sell", driver=drv_wep, dry_run=False)
        sm_guard._in_arrange_mode = True
        with self.assertRaises(dr.DisposeSafetyError) as ctx_st:
            sm_guard._safe_tap(dr.DISPOSE_COORDS["bag_slot_tabs"]["Armor"], label="bag_slot_tab:Armor")
        self.assertEqual(ctx_st.exception.code, "ARRANGE_SLOT_TAB_FORBIDDEN")

        raw_item = _make_item("raw_norm_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        self.assertNotIn("set_zh", raw_item)
        sm_raw = dr.DisposeStateMachine([raw_item], action="sell", dry_run=True)
        rep_raw = sm_raw.run()
        self.assertEqual(rep_raw["status"], "dry_run_ok")
        self.assertIn("set_zh", sm_raw.targets[0])
        self.assertIn("gear_zh", sm_raw.targets[0])
        self.assertIn("es", sm_raw.targets[0])

    def test_07_real_device_zero_count_ocr_calibration(self) -> None:
        # 1) parse_dispose_selected_count 优先匹配方括号 [N] 并兼容 [O]/[o] 归 0
        self.assertEqual(dr.parse_dispose_selected_count("[O]"), 0)
        self.assertEqual(dr.parse_dispose_selected_count("[o]"), 0)
        self.assertEqual(dr.parse_dispose_selected_count("| [O] |"), 0)
        self.assertEqual(dr.parse_dispose_selected_count("噪点 [2]"), 2)
        self.assertIsNone(dr.parse_dispose_selected_count("[0/4]"))
        self.assertIsNone(dr.parse_dispose_selected_count("O"))

        # 2) 实机反例：[0] 误读为 "[O]" 或 "10" 且右侧为「未选择道具。」-> 直接判 0，绝不误触发清空/熔断
        t1 = _make_item("ocr_zero_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        norm = dr.validate_dispose_targets([t1], action="sell")
        es1 = int(round(norm[0]["es"]))
        cards = {0: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1))}

        class _ZeroMisreadDriver(FakeDisposeDriver):
            def __init__(self, zero_bar_text: str) -> None:
                super().__init__(
                    cell_cards=cards,
                    modal_text="出售 确定要出售选中的1件道具？",
                    in_arrange=True,
                )
                self._zero_bar_text = zero_bar_text

            def read_selected_count_text(self) -> str:
                cnt = self.residual_count + len(self.selected_cells)
                return self._zero_bar_text if cnt == 0 else f"[{cnt}]"

        for misread_txt in ("[O]", "10"):
            drv_m = _ZeroMisreadDriver(misread_txt)
            rep = dr.DisposeStateMachine(
                norm,
                action="sell",
                driver=drv_m,
                dry_run=False,
                stop_at_confirm=True,
                already_in_arrange=True,
                max_grid_pages=1,
            ).run()
            self.assertEqual(rep["status"], "stopped_at_confirm", misread_txt)
            self.assertEqual(rep["pre_cleared_count"], 0, misread_txt)
            labels = [lbl for _, lbl in drv_m.taps]
            self.assertNotIn("pre_clear_reset_btn", labels, misread_txt)
            self.assertNotIn("pre_clear_cancel_arrange", labels, misread_txt)

        # 3) 双空真异常（右侧非「未选择道具。」且计数区为空）仍必须 Fail-Closed 熔断
        class _BothEmptyDriver(FakeDisposeDriver):
            def read_empty_selection_text(self) -> str:
                return ""

            def read_selected_count_text(self) -> str:
                return ""

        drv_err = _BothEmptyDriver(cell_cards=cards, modal_text="", in_arrange=True)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_err:
            dr.DisposeStateMachine(norm, action="sell", driver=drv_err, dry_run=False, already_in_arrange=True).run()
        self.assertEqual(ctx_err.exception.code, "SELECTION_COUNT_UNREADABLE")

    def test_08_arrange_dark_no_lock_icon_and_fail_closed_guards(self) -> None:
        t1 = _make_item("dark_ok_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        norm = dr.validate_dispose_targets([t1], action="sell")
        es1 = int(round(norm[0]["es"]))
        cards = {0: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1))}

        # 1) 整理模式纯暗底无锁按钮（bright=0, gold=0, other_bright=0, dark_ratio=1.0）安全放行
        dark_probe = lr.detect_lock_icon_state(_make_lock_crop(locked=False, arrange_dark=True))
        self.assertEqual(dark_probe["state"], "unknown")
        self.assertEqual(dark_probe["bright_pixels"], 0)
        self.assertEqual(dark_probe["dark_ratio"], 1.0)
        drv_dark = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="出售 确定要出售选中的1件道具？",
            live_lock_state="arrange_dark",
            in_arrange=True,
        )
        rep_dark = dr.DisposeStateMachine(
            norm,
            action="sell",
            driver=drv_dark,
            dry_run=False,
            stop_at_confirm=True,
            already_in_arrange=True,
            max_grid_pages=1,
        ).run()
        self.assertEqual(rep_dark["status"], "stopped_at_confirm")
        self.assertEqual(rep_dark["selected_count"], 1)

        # 2) 实屏亮白锁图标（locked）与弹窗遮挡（unknown）仍严格 LIVE_LOCKED_ITEM_ABORT 且安全反选
        for bad_state in ("locked", "unknown"):
            drv_bad = FakeDisposeDriver(
                cell_cards=cards,
                modal_text="出售 确定要出售选中的1件道具？",
                live_lock_state=bad_state,
                in_arrange=True,
            )
            with self.assertRaises(dr.DisposeSafetyError) as ctx_bad:
                dr.DisposeStateMachine(
                    norm, action="sell", driver=drv_bad, dry_run=False, already_in_arrange=True, max_grid_pages=1
                ).run()
            self.assertEqual(ctx_bad.exception.code, "LIVE_LOCKED_ITEM_ABORT", bad_state)
            self.assertEqual(drv_bad.selected_cells, set(), bad_state)

        # 3) 中灰模糊/过渡态（dark_ratio=0.0，非纯暗底）绝不误放行，仍 LIVE_LOCKED_ITEM_ABORT
        class _MidGrayLockDriver(FakeDisposeDriver):
            def read_lock_icon_crop(self) -> Any:
                return [[(110, 110, 110) for _ in range(45)] for _ in range(35)]

        drv_gray = _MidGrayLockDriver(
            cell_cards=cards, modal_text="出售 确定要出售选中的1件道具？", in_arrange=True
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_g:
            dr.DisposeStateMachine(
                norm, action="sell", driver=drv_gray, dry_run=False, already_in_arrange=True, max_grid_pages=1
            ).run()
        self.assertEqual(ctx_g.exception.code, "LIVE_LOCKED_ITEM_ABORT")
        self.assertEqual(drv_gray.selected_cells, set())

    def test_09_page_outer_loop_end_of_list_post_confirm_poll_and_abort_guard(self) -> None:
        # 1) Page-Outer-Loop: 同 (Helm, SpeedSet) 3 件位于同页 -> 仅开 1 次筛选、0 次翻页一次全中！
        h1 = _make_item(
            "pol_h1", gear="Helm", set_name="SpeedSet", main_type="Health", main_val=2700,
            subs=[
                {"type": "Speed", "value": 2}, {"type": "AttackPercent", "value": 4},
                {"type": "DefensePercent", "value": 4}, {"type": "HealthPercent", "value": 4},
            ],
        )
        h2 = _make_item(
            "pol_h2", gear="Helm", set_name="SpeedSet", main_type="Health", main_val=2700,
            subs=[
                {"type": "Speed", "value": 3}, {"type": "CriticalHitChancePercent", "value": 4},
                {"type": "CriticalHitDamagePercent", "value": 5}, {"type": "EffectivenessPercent", "value": 6},
            ],
        )
        h3 = _make_item(
            "pol_h3", gear="Helm", set_name="SpeedSet", main_type="Health", main_val=2700,
            subs=[
                {"type": "Attack", "value": 35}, {"type": "Defense", "value": 30},
                {"type": "Health", "value": 160}, {"type": "EffectResistancePercent", "value": 5},
            ],
        )
        norm_pol = dr.validate_dispose_targets([h1, h2, h3], action="sell")
        pol_cards = {
            0: ({"header": "85 传说头盔", "score": str(int(round(norm_pol[0]["es"])))}, _card_text_for(h1)),
            2: ({"header": "85 传说头盔", "score": str(int(round(norm_pol[1]["es"])))}, _card_text_for(h2)),
            5: ({"header": "85 传说头盔", "score": str(int(round(norm_pol[2]["es"])))}, _card_text_for(h3)),
        }
        drv_pol = FakeDisposeDriver(
            cell_cards=pol_cards,
            modal_text="出售 确定要出售选中的3件道具？",
            post_confirm_modal_text="已出售，已获得 120,000 金币。",
            in_arrange=True,
        )
        rep_pol = dr.DisposeStateMachine(
            norm_pol,
            action="sell",
            driver=drv_pol,
            dry_run=False,
            already_in_arrange=True,
            max_grid_pages=3,
        ).run()
        self.assertEqual(rep_pol["status"], "completed")
        self.assertEqual(rep_pol["selected_count"], 3)
        self.assertEqual(len(drv_pol.swipes), 0)
        pol_labels = [lbl for _, lbl in drv_pol.taps]
        self.assertEqual(pol_labels.count("open_filter"), 1)
        self.assertGreaterEqual(rep_pol["filter_reused_count"], 2)

        # 2) 触底翻页停滑（End-of-List Swipe Stop）：翻页前后网格区 diff < 2.0 立刻停滑，不重扫 3 遍
        class _StaticFrameDriver(FakeDisposeDriver):
            def __init__(self) -> None:
                super().__init__(cell_cards={}, modal_text="", in_arrange=True)
                self.last_frame = (
                    dr.fd.np.full((720, 1280, 3), 40, dtype=dr.fd.np.uint8)
                    if dr.fd.np is not None
                    else [[(40, 40, 40)] * 1280 for _ in range(720)]
                )

            def refresh_frame(self) -> Any:
                return self.last_frame

        drv_eol = _StaticFrameDriver()
        with self.assertRaises(dr.DisposeSafetyError) as ctx_eol:
            dr.DisposeStateMachine(
                [norm_pol[0]],
                action="sell",
                driver=drv_eol,
                dry_run=False,
                already_in_arrange=True,
                max_grid_pages=3,
            ).run()
        self.assertEqual(ctx_eol.exception.code, "NO_ITEMS_SELECTED")
        self.assertEqual(len(drv_eol.swipes), 1)

        # 3) 确认后结算轮询（默认 4.0s >= 3.5s, 步长 0.25s）：模拟 1.8s（第 8 次轮询）才结算 -> 成功不误报
        class _DelayedSettleDriver(FakeDisposeDriver):
            def __init__(self) -> None:
                super().__init__(
                    cell_cards={0: pol_cards[0]},
                    modal_text="萃取装备：要萃取装备以获得装备根源吗？",
                    post_confirm_modal_text="已获得装备根源。",
                    confirm_btn_text="萃取",
                    confirm_settles=False,
                    in_arrange=True,
                )
                self.post_polls = 0

            def read_confirm_modal_text(self) -> str:
                if self.confirmed_tapped:
                    self.post_polls += 1
                    if self.post_polls >= 8:
                        self.in_arrange = False
                        return self.post_confirm_modal_text
                return self.modal_text

        drv_delay = _DelayedSettleDriver()
        t_now = [0.0]
        sm_delay = dr.DisposeStateMachine(
            [norm_pol[0]],
            action="extract",
            driver=drv_delay,
            dry_run=False,
            already_in_arrange=True,
            max_grid_pages=1,
            clock_fn=lambda: t_now[0],
            sleep_fn=lambda s: t_now.__setitem__(0, t_now[0] + s),
        )
        self.assertGreaterEqual(sm_delay.post_confirm_timeout_s, 3.5)
        self.assertAlmostEqual(sm_delay.post_confirm_poll_s, 0.25, places=3)
        rep_delay = sm_delay.run()
        self.assertEqual(rep_delay["status"], "completed")
        self.assertTrue(rep_delay["confirmed"])
        self.assertGreaterEqual(drv_delay.post_polls, 8)
        self.assertAlmostEqual(t_now[0], 1.75, places=2)

        # 4) abort_cleanup_reset 顶栏守卫：已退回普通背包页时严禁再点 reset_selection_btn (808,108) 防误开「推荐整理」
        drv_exited = FakeDisposeDriver(cell_cards={0: pol_cards[0]}, modal_text="", in_arrange=False)
        sm_exited = dr.DisposeStateMachine([norm_pol[0]], action="extract", driver=drv_exited, dry_run=False)
        sm_exited._in_arrange_mode = True
        sm_exited._has_any_selection = True
        sm_exited._best_effort_abort_cleanup()
        self.assertNotIn("abort_cleanup_reset", [lbl for _, lbl in drv_exited.taps])
        self.assertFalse(sm_exited._in_arrange_mode)

        # 仍在整理模式时才允许点击 abort_cleanup_reset
        drv_still = FakeDisposeDriver(cell_cards={0: pol_cards[0]}, modal_text="", in_arrange=True)
        sm_still = dr.DisposeStateMachine([norm_pol[0]], action="extract", driver=drv_still, dry_run=False)
        sm_still._in_arrange_mode = True
        sm_still._has_any_selection = True
        sm_still._best_effort_abort_cleanup()
        self.assertIn("abort_cleanup_reset", [lbl for _, lbl in drv_still.taps])

        # 5) P1-2: tight_fn 抛异常自动回退 read_card_text 全卡复核，且非 DisposeSafetyError 意外异常触发中止清理
        class _TightCrashFallbackDriver(FakeDisposeDriver):
            def read_card_tight_text(self) -> str:
                raise RuntimeError("structured ocr runtime error")

        drv_tc = _TightCrashFallbackDriver(
            cell_cards={0: pol_cards[0]},
            modal_text="出售 确定要出售选中的1件道具？",
            in_arrange=True,
        )
        rep_tc = dr.DisposeStateMachine(
            [norm_pol[0]],
            action="sell",
            driver=drv_tc,
            dry_run=False,
            stop_at_confirm=True,
            already_in_arrange=True,
            max_grid_pages=1,
        ).run()
        self.assertEqual(rep_tc["status"], "stopped_at_confirm")
        self.assertGreaterEqual(drv_tc.full_ocr_calls, 1)

        class _UnexpectedCrashDriver(FakeDisposeDriver):
            def read_card_text(self) -> str:
                if self.selected_cells:
                    raise ZeroDivisionError("unexpected internal crash")
                return super().read_card_text()

            def read_card_tight_text(self) -> str:
                return ""

        drv_uc = _UnexpectedCrashDriver(
            cell_cards={0: pol_cards[0]},
            modal_text="出售 确定要出售选中的1件道具？",
            in_arrange=True,
        )
        with self.assertRaises(ZeroDivisionError):
            dr.DisposeStateMachine(
                [norm_pol[0]],
                action="sell",
                driver=drv_uc,
                dry_run=False,
                already_in_arrange=True,
                max_grid_pages=1,
            ).run()
        self.assertIn("abort_cleanup_reset", [lbl for _, lbl in drv_uc.taps])

    def test_10_hot_loop_zero_dbnet_coords_and_enh_patch(self) -> None:
        # 1) 实机校准新坐标校验
        self.assertEqual(dr.DISPOSE_COORDS["reset_selection_btn"], (808, 108))
        self.assertEqual(dr.DISPOSE_COORDS["selected_count_roi"], (734, 90, 794, 122))
        self.assertEqual(dr.DISPOSE_COORDS["empty_selection_roi"], (970, 425, 1135, 465))
        self.assertEqual(dr.DISPOSE_COORDS["empty_card_std_roi"], (840, 140, 1265, 360))

        def _make_drv(ocr_mock: Any, frame: Any) -> dr.AdbDisposeDriver:
            with _mock.patch.object(dr.fd, "discover_adb_and_nemu", return_value={
                "adb_path": "/mock/adb", "nemu_folder": "", "nemu_dll": "", "serial": "127.0.0.1:16384",
                "aes_config_json": "", "sources": {},
            }):
                drv = dr.AdbDisposeDriver(capturer=_mock.MagicMock(), ocr_engine=ocr_mock)
            drv.last_frame = frame
            return drv

        # 2) read_empty_selection_text 热路径严格 0 次 ocr_full（含低 std 空页 2x CRNN 重读与高 std 卡面不重读）
        py_frame = [[(24, 24, 24)] * 16 for _ in range(16)]
        ocr_e1 = _mock.MagicMock()
        ocr_e1.ocr_line.return_value = "未选择道具。"
        drv_e1 = _make_drv(ocr_e1, py_frame)
        self.assertEqual(drv_e1.read_empty_selection_text(), "未选择道具。")
        ocr_e1.ocr_full.assert_not_called()

        ocr_list = _mock.MagicMock()
        ocr_list.ocr_line.return_value = "。"
        drv_list = _make_drv(ocr_list, [[(20, 20, 20)] * 8 for _ in range(8)])
        self.assertEqual(drv_list.read_empty_selection_text(), "。")
        ocr_list.ocr_full.assert_not_called()

        # 用轻量 _FakeArr 覆盖无 numpy 环境下的 std<18.0 2x 自愈、高 std 不重读与小帧不崩
        class _FakeArr:
            def __init__(self, h: int, w: int, std_val: float) -> None:
                self.shape = (h, w, 3)
                self.ndim = 3
                self.size = h * w * 3
                self._std = std_val

            def std(self) -> float:
                return self._std

            def __getitem__(self, key: Any) -> "_FakeArr":
                y_sl, x_sl = key
                h0, w0, _ = self.shape
                ys = max(0, min(h0, y_sl.stop or h0) - max(0, y_sl.start or 0))
                xs = max(0, min(w0, x_sl.stop or w0) - max(0, x_sl.start or 0))
                return _FakeArr(ys, xs, self._std)

        fake_np = _mock.MagicMock()
        fake_np.ndarray = _FakeArr
        flat_arr = _FakeArr(720, 1280, 5.0)
        busy_arr = _FakeArr(720, 1280, 45.0)
        small_arr = _FakeArr(16, 16, 0.0)
        with _mock.patch.object(dr.fd, "np", fake_np):
            for partial in ("", "未选择道", "。"):
                ocr_part = _mock.MagicMock()
                ocr_part.ocr_line.side_effect = [partial, "未选择道具。"]
                drv_part = _make_drv(ocr_part, flat_arr)
                self.assertEqual(drv_part.read_empty_selection_text(), "未选择道具。", partial)
                self.assertEqual(ocr_part.ocr_line.call_count, 2, partial)
                ocr_part.ocr_full.assert_not_called()

            ocr_e3 = _mock.MagicMock()
            ocr_e3.ocr_line.return_value = ""
            drv_e3 = _make_drv(ocr_e3, busy_arr)
            self.assertEqual(drv_e3.read_empty_selection_text(), "")
            self.assertEqual(ocr_e3.ocr_line.call_count, 1)
            ocr_e3.ocr_full.assert_not_called()

            ocr_small = _mock.MagicMock()
            ocr_small.ocr_line.return_value = "。"
            drv_small = _make_drv(ocr_small, small_arr)
            self.assertEqual(drv_small.read_empty_selection_text(), "。")
            ocr_small.ocr_full.assert_not_called()

        # 3) read_selected_count_text：1x 仅完整成对 [N]/[O] 短路，无成对括号 ("10"/"10]"/"11]") 必升级 2x CRNN（0 DBNet）
        ocr_c1 = _mock.MagicMock()
        ocr_c1.ocr_line.return_value = "[2]"
        drv_c1 = _make_drv(ocr_c1, py_frame)
        self.assertEqual(drv_c1.read_selected_count_text(), "[2]")
        ocr_c1.ocr_full.assert_not_called()

        for bad_1x in ("", "10", "10]", "11]"):
            ocr_u = _mock.MagicMock()
            ocr_u.ocr_line.side_effect = [bad_1x, "[1]"]
            drv_u = _make_drv(ocr_u, py_frame)
            self.assertEqual(drv_u.read_selected_count_text(), "[1]", bad_1x)
            self.assertEqual(ocr_u.ocr_line.call_count, 2, bad_1x)
            ocr_u.ocr_full.assert_not_called()

        ocr_c3 = _mock.MagicMock()
        ocr_c3.ocr_line.side_effect = ["", ""]
        ocr_c3.ocr_full.return_value = "[4]"
        drv_c3 = _make_drv(ocr_c3, py_frame)
        self.assertEqual(drv_c3.read_selected_count_text(), "[4]")
        self.assertEqual(ocr_c3.ocr_full.call_count, 1)

        # 两位数 [10] 被 1x/2x CRNN 误读为无括号 '101' 时，绝不短路采信 '101'，必须升级回退 ocr_full(scale=2) -> '[10]'
        for mis_10 in ("101", "10]", "10"):
            ocr_10 = _mock.MagicMock()
            ocr_10.ocr_line.side_effect = [mis_10, mis_10]
            ocr_10.ocr_full.return_value = "[10]"
            drv_10 = _make_drv(ocr_10, py_frame)
            self.assertEqual(drv_10.read_selected_count_text(), "[10]", mis_10)
            self.assertEqual(ocr_10.ocr_line.call_count, 2, mis_10)
            self.assertEqual(ocr_10.ocr_full.call_count, 1, mis_10)

        # 4) read_card_text 全卡回退缺 +N/MAX/最大强化 时由 3x CRNN enh 安全补齐；+0 背景噪点绝不误补；忽略 +20 噪点
        ocr_f1 = _mock.MagicMock()
        ocr_f1.ocr_full.return_value = "85 | 传说头盔 | 生命值 | 1400"
        ocr_f1.ocr_line.return_value = "＋７"
        drv_f1 = _make_drv(ocr_f1, py_frame)
        self.assertEqual(drv_f1.read_card_text(), "+7 | 85 | 传说头盔 | 生命值 | 1400")

        ocr_f0 = _mock.MagicMock()
        ocr_f0.ocr_full.return_value = "85 | 传说头盔 | 生命值 | 540"
        ocr_f0.ocr_line.return_value = "背景噪点 +8.5%"
        drv_f0 = _make_drv(ocr_f0, py_frame)
        self.assertEqual(drv_f0.read_card_text(), "85 | 传说头盔 | 生命值 | 540")

        ocr_f_has = _mock.MagicMock()
        ocr_f_has.ocr_full.return_value = "+9 | 85 | 传说头盔 | 生命值 | 1600"
        drv_f_has = _make_drv(ocr_f_has, py_frame)
        self.assertEqual(drv_f_has.read_card_text(), "+9 | 85 | 传说头盔 | 生命值 | 1600")
        ocr_f_has.ocr_line.assert_not_called()

        for enh_val in ("装MAX", "最大强化"):
            ocr_mx = _mock.MagicMock()
            ocr_mx.ocr_full.return_value = "+20 85 | 传说头盔 | 生命值 | 2700"
            ocr_mx.ocr_line.return_value = enh_val
            drv_mx = _make_drv(ocr_mx, py_frame)
            exp_tok = "MAX" if "MAX" in enh_val else "最大强化"
            self.assertTrue(drv_mx.read_card_text().startswith(f"{exp_tok} | "))

        # 5) P1-1: pre_clear_reset_btn 与 _deselect_cell_verified 的等待 ROI 为 card_roi（非缩窄 empty_selection_roi）
        waited_rois: list[Any] = []
        t1 = _make_item("roi_chk_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        norm_r = dr.validate_dispose_targets([t1], action="sell")

        class _WaitRoiDriver(FakeDisposeDriver):
            def __init__(self) -> None:
                super().__init__(
                    cell_cards={0: ({"header": "85 传说武器", "score": "99"}, "85 | 传说武器 | 攻击力 | 100")},
                    modal_text="",
                    initial_residual_count=1,
                    in_arrange=True,
                )
                self.last_frame = py_frame

            def wait_for_ui_change(self, roi: Any, _base: Any, *, timeout_s: float = 1.2) -> bool:
                waited_rois.append(roi)
                return True

        drv_roi = _WaitRoiDriver()
        with self.assertRaises(dr.DisposeSafetyError):
            dr.DisposeStateMachine(
                norm_r, action="sell", driver=drv_roi, dry_run=False, already_in_arrange=True, max_grid_pages=1
            ).run()
        self.assertIn(dr.DISPOSE_COORDS["card_roi"], waited_rois)
        self.assertNotIn(dr.DISPOSE_COORDS["empty_selection_roi"], waited_rois)

        # 6) 原子落盘遇到 Windows PermissionError (WinError 5) 最多重试 5 次后成功，持续失败清理残余 tmp 并抛出
        real_replace = os.replace
        with tempfile.TemporaryDirectory() as td_w:
            out_json = os.path.join(td_w, "audit.json")
            calls = [0]
            slept: list[float] = []

            def _flaky_replace(src: str, dst: str) -> None:
                calls[0] += 1
                if calls[0] <= 3:
                    raise PermissionError(5, "Access is denied", dst)
                real_replace(src, dst)

            with _mock.patch.object(lr.os, "replace", side_effect=_flaky_replace), \
                 _mock.patch.object(lr.time, "sleep", side_effect=slept.append):
                written_json, _ = dr.write_dispose_audit_report({"status": "ok", "targets": []}, out_json)
            self.assertEqual(calls[0], 4)
            self.assertEqual(slept, [0.05, 0.05, 0.05])
            self.assertTrue(os.path.isfile(written_json))

            out_fail = os.path.join(td_w, "audit_fail.json")
            slept_fail: list[float] = []
            with _mock.patch.object(lr.os, "replace", side_effect=PermissionError(5, "locked")), \
                 _mock.patch.object(lr.time, "sleep", side_effect=slept_fail.append):
                with self.assertRaises(PermissionError):
                    lr._atomic_write_json(out_fail, {"status": "fail"})
            self.assertEqual(len(slept_fail), 5)
            leftover_tmps = [n for n in os.listdir(td_w) if ".tmp." in n]
            self.assertEqual(leftover_tmps, [])


if __name__ == "__main__":
    unittest.main()
