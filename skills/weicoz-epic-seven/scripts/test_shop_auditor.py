#!/usr/bin/env python3
"""《第七史诗》暗影商会/降临交易所/活动商店逐项清点与确认式购买离线单元测试（零真机/零 ADB）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import shop_auditor as sa


class _FakeShopDriver:
    """离线模拟商店驱动：支持动态余额更新、卡片状态更新、弹窗返回与触控轨迹记录。"""

    def __init__(
        self,
        *,
        balance: int = 1000,
        card_texts: list[str] | None = None,
        popup_text: str = "",
        after_balance: int | None = None,
        after_card_texts: list[str] | None = None,
        tamper_after_balance: int | None = None,
    ) -> None:
        self.balance = balance
        self.card_texts = list(card_texts or [])
        self.popup_text = popup_text
        self.after_balance = after_balance
        self.after_card_texts = list(after_card_texts) if after_card_texts is not None else None
        self.tamper_after_balance = tamper_after_balance
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.confirmed_count: int = 0
        self.cancelled_count: int = 0
        self.closed: bool = False

    def snap(self) -> Any:
        return [[(0, 0, 0)]]

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        pt = (int(xy[0]), int(xy[1]))
        self.taps.append(pt)
        if pt == sa.SHOP_COORDS["popup_confirm_tap"]:
            self.confirmed_count += 1
            if self.tamper_after_balance is not None:
                self.balance = self.tamper_after_balance
            elif self.after_balance is not None:
                self.balance = self.after_balance
            if self.after_card_texts is not None:
                self.card_texts = list(self.after_card_texts)
        elif pt == sa.SHOP_COORDS["popup_cancel_tap"]:
            self.cancelled_count += 1

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        self.swipes.append(((int(start_xy[0]), int(start_xy[1])), (int(end_xy[0]), int(end_xy[1]))))

    def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
        if box == sa.SHOP_COORDS["balance_roi"]:
            return f"{self.balance:,}"
        return ""

    def ocr_full(self, box: tuple[int, int, int, int] | None = None, scale: int = 1, img: Any = None) -> str:
        if box == sa.SHOP_COORDS["popup_panel_roi"]:
            return self.popup_text
        if box in sa.SHOP_COORDS["card_rois"]:
            idx = sa.SHOP_COORDS["card_rois"].index(box)
            return self.card_texts[idx] if idx < len(self.card_texts) else ""
        return ""

    def close(self) -> None:
        self.closed = True


class TestShopParsingAndPriority(unittest.TestCase):
    """商店卡片 OCR 解析、已售罄跳过、优先级权重排序与缺口计算测试。"""

    def test_parse_shop_card_with_limit_and_sold_out(self) -> None:
        c1 = sa.parse_shop_card_ocr(["魔罗戈拉", "限购 1/1", "150 暗影硬币"], default_currency="暗影硬币")
        self.assertTrue(c1["verified"])
        self.assertEqual(c1["name"], "魔罗戈拉")
        self.assertEqual(c1["unit_price"], 150)
        self.assertEqual(c1["remaining"], 1)
        self.assertEqual(c1["limit_max"], 1)
        self.assertFalse(c1["sold_out"])
        self.assertEqual(c1["priority_tier"], "P0")

        c2 = sa.parse_shop_card_ocr(["银河书签", "0/1", "已售罄", "300 暗影硬币"], default_currency="暗影硬币")
        self.assertTrue(c2["sold_out"])
        self.assertEqual(c2["status"], "SOLD_OUT")
        self.assertEqual(c2["remaining"], 0)

    def test_parse_unconfirmed_card_fail_closed(self) -> None:
        c = sa.parse_shop_card_ocr(["神秘催化剂箱", "限购 2/2"])  # 缺少单价
        self.assertFalse(c["verified"])
        self.assertEqual(c["status"], "UNCONFIRMED")
        self.assertIsNone(c["unit_price"])

    def test_priority_order_matches_spec(self) -> None:
        names = [
            "企鹅成长礼盒",
            "活动限定装备 Lv88 武器",
            "传说催化剂选择箱",
            "上级装备强化石",
            "圣约书签×5",
            "魔罗戈拉",
        ]
        weights = [sa.classify_item_priority(n)["weight"] for n in names]
        # 必须严格递增：企鹅 < 限定装备 < 催化剂 < 强化石 < 书签 < 魔罗戈拉
        self.assertEqual(weights, sorted(weights))
        self.assertGreater(sa.classify_item_priority("魔罗戈拉")["weight"], sa.classify_item_priority("银河书签")["weight"])
        self.assertGreater(sa.classify_item_priority("神秘奖牌")["weight"], sa.classify_item_priority("传说强化石")["weight"])
        self.assertGreater(sa.classify_item_priority("上级强化石")["weight"], sa.classify_item_priority("稀有催化剂")["weight"])
        self.assertGreater(sa.classify_item_priority("传说催化剂")["weight"], sa.classify_item_priority("限定头像框")["weight"])
        self.assertGreater(sa.classify_item_priority("限定装备")["weight"], sa.classify_item_priority("金币")["weight"])

    def test_scan_and_shortfall_calculation_skips_sold_out_and_skystone(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mock = {
                "currency": "暗影硬币",
                "balance": 500,
                "items": [
                    {"raw_ocr": ["企鹅", "剩余 3/3", "50 暗影硬币"]},
                    {"raw_ocr": ["魔罗戈拉", "1/1", "200 暗影硬币"]},
                    {"raw_ocr": ["银河书签", "2/2", "180 暗影硬币"]},
                    {"raw_ocr": ["传说强化石", "已售罄", "0/3", "100 暗影硬币"]},
                    {"raw_ocr": ["神秘礼盒", "1/1", "900 天空石"]},
                ],
            }
            with open(os.path.join(tmpdir, "shop_shadow_merchant.json"), "w", encoding="utf-8") as fh:
                json.dump(mock, fh, ensure_ascii=False)

            scan = sa.scan_shop_inventory(shop_type="shadow_merchant", mock_frames_dir=tmpdir)
            report = sa.build_shop_audit_report(scan)
            # 推荐顺序：魔罗戈拉(200) -> 银河书签(360) -> 企鹅(150) = 710
            rec_names = [x["name"] for x in report["recommended_items"]]
            self.assertEqual(rec_names, ["魔罗戈拉", "银河书签", "企鹅"])
            self.assertEqual(len(report["skipped_sold_out"]), 1)
            self.assertEqual(len(report["blocked_skystone"]), 1)
            self.assertEqual(report["total_required_currency"], 710)
            self.assertEqual(report["current_balance"], 500)
            self.assertEqual(report["shortfall"], 210)
            # 当前余额 500：买完魔罗戈拉 1(剩300)，银河书签可买 1(剩120)，企鹅可买 2(剩20)
            aff_map = {r["name"]: r["affordable_qty_now"] for r in report["affordable_plan"]}
            self.assertEqual(aff_map, {"魔罗戈拉": 1, "银河书签": 1, "企鹅": 2})

    def test_missing_balance_returns_unconfirmed_shortfall(self) -> None:
        scan = {
            "shop_type": "advent_exchange",
            "shop_label_zh": "降临交易所",
            "currency_name": "降临徽章",
            "current_balance": None,
            "items": [sa.parse_shop_card_ocr(["魔罗戈拉", "1/1", "100 降临徽章"])],
        }
        report = sa.build_shop_audit_report(scan)
        self.assertIsNone(report["current_balance"])
        self.assertIsNone(report["shortfall"])
        self.assertFalse(report["balance_verified"])


class TestConfirmedPurchaseSafetyGates(unittest.TestCase):
    """确认式购买模式安全门禁、天空石硬拦截、回读核验与审计落盘测试。"""

    def _base_scan(self) -> dict[str, Any]:
        return {
            "shop_type": "shadow_merchant",
            "shop_label_zh": "暗影商会",
            "currency_name": "暗影硬币",
            "current_balance": 600,
            "items": [
                sa.parse_shop_card_ocr(["魔罗戈拉", "1/1", "200 暗影硬币"], default_currency="暗影硬币", slot_index=0),
                sa.parse_shop_card_ocr(["上级装备强化石", "3/3", "100 暗影硬币"], default_currency="暗影硬币", slot_index=1),
                sa.parse_shop_card_ocr(["天空石特惠包", "1/1", "500 天空石"], default_currency="暗影硬币", slot_index=2),
            ],
        }

    def test_default_dry_run_performs_zero_purchases(self) -> None:
        driver = _FakeShopDriver(balance=600)
        res = sa.execute_approved_purchases(
            driver=driver,
            scan_result=self._base_scan(),
            approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
            dry_run=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["executed_purchases"], [])
        self.assertEqual(len(driver.taps), 0)

    def test_execute_without_approved_items_rejected_zero_taps(self) -> None:
        driver = _FakeShopDriver(balance=600)
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=None,
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "APPROVAL_REQUIRED")
        self.assertEqual(len(driver.taps), 0)

    def test_execute_with_empty_approved_list_rejected(self) -> None:
        driver = _FakeShopDriver(balance=600)
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=[],
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "APPROVAL_REQUIRED")
        self.assertEqual(len(driver.taps), 0)

    def test_skystone_purchase_hard_blocked_even_with_single_flag(self) -> None:
        driver = _FakeShopDriver(balance=600)
        approved = [{"name": "天空石特惠包", "quantity": 1, "expected_unit_price": 500}]
        # 默认禁止
        with self.assertRaises(sa.ShopSafetyError) as ctx1:
            sa.execute_approved_purchases(driver=driver, scan_result=self._base_scan(), approved_items=approved, dry_run=False)
        self.assertEqual(ctx1.exception.code, "SKYSTONE_PURCHASE_BLOCKED")
        # 仅传单个 --allow-skystone-purchase 仍必须硬拦截
        with self.assertRaises(sa.ShopSafetyError) as ctx2:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=approved,
                dry_run=False,
                allow_skystone_purchase=True,
                confirm_skystone=False,
            )
        self.assertEqual(ctx2.exception.code, "SKYSTONE_PURCHASE_BLOCKED")
        self.assertEqual(len(driver.taps), 0)

    def test_skystone_popup_detection_cancels_and_aborts(self) -> None:
        driver = _FakeShopDriver(
            balance=600,
            card_texts=["魔罗戈拉\n1/1\n200 暗影硬币"],
            popup_text="确认购买 魔罗戈拉 消耗 200 天空石",
        )
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "SKYSTONE_PURCHASE_BLOCKED")
        self.assertEqual(driver.cancelled_count, 1)
        self.assertEqual(driver.confirmed_count, 0)

    def test_unit_price_mismatch_aborts_before_tap(self) -> None:
        driver = _FakeShopDriver(balance=600)
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 150}],
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "UNIT_PRICE_MISMATCH")
        self.assertEqual(len(driver.taps), 0)

    def test_popup_forbidden_keyword_triggers_cancel(self) -> None:
        driver = _FakeShopDriver(
            balance=600,
            card_texts=["魔罗戈拉\n1/1\n200 暗影硬币"],
            popup_text="确认重置 魔罗戈拉 200",
        )
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "POPUP_FORBIDDEN_KEYWORD")
        self.assertEqual(driver.cancelled_count, 1)
        self.assertEqual(driver.confirmed_count, 0)

    def test_execute_purchase_success_with_balance_and_limit_readback_and_audit_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_path = os.path.join(tmpdir, "shop_audit.json")
            driver = _FakeShopDriver(
                balance=600,
                card_texts=["魔罗戈拉\n1/1\n200 暗影硬币"],
                popup_text="确认购买 魔罗戈拉 消耗 200 暗影硬币",
                after_balance=400,
                after_card_texts=["魔罗戈拉\n0/1\n已售罄\n200 暗影硬币"],
            )
            progress_logs: list[str] = []
            res = sa.execute_approved_purchases(
                driver=driver,
                scan_result=self._base_scan(),
                approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
                dry_run=False,
                progress_callback=progress_logs.append,
                audit_log_path=audit_path,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["final_balance"], 400)
            self.assertEqual(len(res["executed_purchases"]), 1)
            ex = res["executed_purchases"][0]
            self.assertTrue(ex["readback_verified"])
            self.assertEqual(ex["before_balance"], 600)
            self.assertEqual(ex["after_balance"], 400)
            self.assertEqual(ex["before_remaining"], 1)
            self.assertEqual(ex["after_remaining"], 0)
            self.assertEqual(len(progress_logs), 1)
            self.assertTrue(os.path.isfile(audit_path))
            with open(audit_path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["final_balance"], 400)

    def test_readback_balance_mismatch_aborts_and_persists_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_path = os.path.join(tmpdir, "shop_abort.json")
            driver = _FakeShopDriver(
                balance=600,
                card_texts=["魔罗戈拉\n1/1\n200 暗影硬币"],
                popup_text="确认购买 魔罗戈拉 200 暗影硬币",
                tamper_after_balance=350,  # 异常多扣 50
                after_card_texts=["魔罗戈拉\n0/1\n已售罄"],
            )
            with self.assertRaises(sa.ShopSafetyError) as ctx:
                sa.execute_approved_purchases(
                    driver=driver,
                    scan_result=self._base_scan(),
                    approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
                    dry_run=False,
                    audit_log_path=audit_path,
                )
            self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")
            self.assertTrue(os.path.isfile(audit_path))
            with open(audit_path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertTrue(saved["aborted"])
            self.assertEqual(saved["abort_code"], "READBACK_MISMATCH")

    def test_cli_registration_dry_run_and_execute_without_approval_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mock = {
                "currency": "降临徽章",
                "balance": 300,
                "items": [{"raw_ocr": ["魔罗戈拉", "1/1", "150 降临徽章"]}],
            }
            with open(os.path.join(tmpdir, "shop_advent_exchange.json"), "w", encoding="utf-8") as fh:
                json.dump(mock, fh, ensure_ascii=False)

            parser = argparse.ArgumentParser()
            sub = parser.add_subparsers(dest="cmd", required=True)
            sa.register_shop_auditor_subparser(sub)

            # 1) 默认 dry-run 成功
            args_dry = parser.parse_args(
                ["shop-audit", "--shop", "advent_exchange", "--mock-frames-dir", tmpdir, "--json-out"]
            )
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                rc1 = sa.run_shop_auditor_cli(args_dry)
            self.assertEqual(rc1, 0)
            p1 = json.loads(buf1.getvalue())
            self.assertTrue(p1["ok"])
            self.assertEqual(p1["mode"], "dry_run")
            self.assertEqual(p1["shortfall"], 0)

            # 2) --execute 不传 --approved-items 必须拒绝并返回 1
            args_exec = parser.parse_args(
                ["shop-audit", "--shop", "advent_exchange", "--mock-frames-dir", tmpdir, "--execute", "--json-out"]
            )
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = sa.run_shop_auditor_cli(args_exec)
            self.assertEqual(rc2, 1)
            p2 = json.loads(buf2.getvalue())
            self.assertFalse(p2["ok"])
            self.assertEqual(p2["code"], "APPROVAL_REQUIRED")

    def test_p1_3_multipage_scan_resets_scroll_and_purchase_navigates_and_verifies_slot(self) -> None:
        class _MultiPageShopDriver:
            def __init__(self) -> None:
                self.balance = 1000
                self.page = 0
                self.pages: list[list[str]] = [
                    ["魔罗戈拉\n1/1\n200 暗影硬币", "银河书签\n1/1\n180 暗影硬币"],
                    ["传说强化石\n2/2\n100 暗影硬币", "企鹅\n3/3\n50 暗影硬币"],
                    ["上级变换石选择箱\n1/1\n250 暗影硬币", "催化剂选择箱\n1/1\n120 暗影硬币"],
                ]
                self.taps: list[tuple[int, int]] = []
                self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
                self._active_slot = 0
                self._qty = 1

            def snap(self) -> Any:
                return [[(0, 0, 0)]]

            def swipe(
                self,
                start_xy: tuple[int, int],
                end_xy: tuple[int, int],
                duration_ms: int = 300,
                wait_s: float = 0.25,
            ) -> None:
                s = (int(start_xy[0]), int(start_xy[1]))
                e = (int(end_xy[0]), int(end_xy[1]))
                self.swipes.append((s, e))
                if s[1] > e[1]:
                    self.page = min(len(self.pages) - 1, self.page + 1)
                elif s[1] < e[1]:
                    self.page = max(0, self.page - 1)

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
                pt = (int(xy[0]), int(xy[1]))
                self.taps.append(pt)
                if pt[0] == sa.SHOP_COORDS["card_buy_btn_x"]:
                    self._active_slot = sa.SHOP_COORDS["card_buy_btn_ys"].index(pt[1])
                    self._qty = 1
                elif pt == sa.SHOP_COORDS["popup_qty_plus_tap"]:
                    self._qty += 1
                elif pt == sa.SHOP_COORDS["popup_confirm_tap"]:
                    raw = self.pages[self.page][self._active_slot]
                    rec = sa.parse_shop_card_ocr(raw, default_currency="暗影硬币")
                    cost = int(rec["unit_price"]) * self._qty
                    self.balance -= cost
                    new_rem = int(rec["remaining"]) - self._qty
                    sold = "\n已售罄" if new_rem == 0 else ""
                    self.pages[self.page][self._active_slot] = (
                        f"{rec['name']}\n{new_rem}/{rec['limit_max']}{sold}\n{rec['unit_price']} 暗影硬币"
                    )

            def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
                if box == sa.SHOP_COORDS["balance_roi"]:
                    return f"{self.balance:,}"
                return ""

            def ocr_full(self, box: tuple[int, int, int, int] | None = None, scale: int = 1, img: Any = None) -> str:
                if box == sa.SHOP_COORDS["popup_panel_roi"]:
                    raw = self.pages[self.page][self._active_slot]
                    rec = sa.parse_shop_card_ocr(raw, default_currency="暗影硬币")
                    total = int(rec["unit_price"]) * self._qty
                    return f"确认购买 {rec['name']} 消耗 {total} 暗影硬币"
                if box in sa.SHOP_COORDS["card_rois"]:
                    idx = sa.SHOP_COORDS["card_rois"].index(box)
                    cur = self.pages[self.page]
                    return cur[idx] if idx < len(cur) else ""
                return ""

        drv = _MultiPageShopDriver()
        scan = sa.scan_shop_inventory(shop_type="shadow_merchant", driver=drv, dry_run=False, max_pages=3)
        self.assertEqual(scan["pages_scanned"], 3)
        # 扫描完成后必须滚回第 0 页顶部
        self.assertEqual(drv.page, 0)
        self.assertEqual(len(scan["items"]), 6)

        # 跨页乱序购买：先买第 2 页槽 0，再回买第 1 页槽 0（需滚回顶再翻至第 1 页）
        res = sa.execute_approved_purchases(
            driver=drv,
            scan_result=scan,
            approved_items=[
                {"name": "上级变换石选择箱", "quantity": 1, "expected_unit_price": 250},
                {"name": "传说强化石", "quantity": 1, "expected_unit_price": 100},
            ],
            dry_run=False,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_balance"], 650)
        self.assertEqual([x["name"] for x in res["executed_purchases"]], ["上级变换石选择箱", "传说强化石"])
        self.assertTrue(all(x["readback_verified"] for x in res["executed_purchases"]))

        # 卡片品名错位时必须在点击购买前直接 Fail-Closed 拦截（0 点击）
        bad_drv = _FakeShopDriver(
            balance=600,
            card_texts=["企鹅\n3/3\n50 暗影硬币"],
            popup_text="确认购买 魔罗戈拉 200 暗影硬币",
        )
        with self.assertRaises(sa.ShopSafetyError) as ctx:
            sa.execute_approved_purchases(
                driver=bad_drv,
                scan_result=self._base_scan(),
                approved_items=[{"name": "魔罗戈拉", "quantity": 1, "expected_unit_price": 200}],
                dry_run=False,
            )
        self.assertEqual(ctx.exception.code, "CARD_SLOT_MISMATCH")
        self.assertEqual(len(bad_drv.taps), 0)


if __name__ == "__main__":
    unittest.main()
