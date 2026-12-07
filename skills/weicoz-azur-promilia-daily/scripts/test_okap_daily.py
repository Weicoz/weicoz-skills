import json
import tempfile
import unittest
from pathlib import Path

from okap_daily import (
    configure_commission_file,
    is_stage_allowed,
    match_stages_in_texts,
)


class TestOkapDaily(unittest.TestCase):
    def test_stage_filter_excludes_basic_training_by_default(self):
        self.assertFalse(is_stage_allowed("银光闪闪", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("结晶萃取", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("千锤百炼", exclude_basic_training=True))
        self.assertTrue(is_stage_allowed("银光闪闪", exclude_basic_training=False))
        self.assertTrue(is_stage_allowed("焚灼之域", exclude_basic_training=True))
        self.assertTrue(is_stage_allowed("苍雷之卫", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("不存在的关卡", exclude_basic_training=False))

    def test_match_stages_in_ocr_texts(self):
        ocr = [
            "炎鬃燃魂·辉",
            "当前拥有0",
            "+ 副本来源",
            "焚灼之域",
            "推荐LV.40",
            "银光闪闪",
        ]
        hits = match_stages_in_texts(ocr, exclude_basic_training=True)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["stage"], "焚灼之域")
        self.assertEqual(hits[0]["group"], "daily_boss")
        self.assertEqual(hits[0]["cost"], 30)

        hits_all = match_stages_in_texts(ocr, exclude_basic_training=False)
        self.assertEqual([h["stage"] for h in hits_all], ["焚灼之域", "银光闪闪"])

    def test_configure_commission_file_with_backup_and_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "CommissionDailyTask.json"
            bak = root / "backup"
            cfg.write_text(
                json.dumps({"选择委托": "银光闪闪", "使用游戏内自动战斗": False}, ensure_ascii=False),
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                configure_commission_file(cfg, stage="银光闪闪", backup_dir=bak, exclude_basic_training=True)

            res = configure_commission_file(
                cfg,
                stage="焚灼之域",
                in_game_auto=True,
                backup_dir=bak,
                exclude_basic_training=True,
            )
            self.assertEqual(res["after"]["选择委托"], "焚灼之域")
            self.assertTrue(res["after"]["使用游戏内自动战斗"])
            self.assertIsNotNone(res["backup_path"])
            self.assertTrue(Path(res["backup_path"]).exists())

            backup_content = json.loads(Path(res["backup_path"]).read_text(encoding="utf-8"))
            self.assertEqual(backup_content["选择委托"], "银光闪闪")
            self.assertFalse(backup_content["使用游戏内自动战斗"])


if __name__ == "__main__":
    unittest.main()
