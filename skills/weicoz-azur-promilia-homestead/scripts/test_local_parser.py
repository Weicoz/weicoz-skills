"""Offline unit & end-to-end tests for local_parser.py and homestead.py parse/auto-parse."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from coords import BASE_HEIGHT, BASE_WIDTH  # noqa: E402
from local_parser import (  # noqa: E402
    CARD_SUBREGIONS,
    MissingOcrDependencyError,
    OcrItem,
    card_box_1080,
    classify_crown,
    classify_work_icon,
    crop_card_regions,
    parse_manifest,
    parse_stats_region,
    parse_status,
    scale_box,
)
from optimize import optimize, render_markdown  # noqa: E402

CROWN_COLORS: dict[str, tuple[int, int, int]] = {
    "gold": (245, 200, 45),
    "silver": (215, 226, 238),
    "bronze": (196, 118, 62),
}

WORK_ICON_COLORS: dict[str, tuple[int, int, int]] = {
    "fire": (245, 72, 32),
    "handcraft": (242, 202, 48),
    "lumber": (148, 98, 52),
    "element": (228, 232, 236),
    "farming": (70, 198, 72),
    "watering": (46, 208, 224),
    "mining": (42, 108, 235),
    "care": (176, 86, 228),
    "forging": (108, 114, 122),
}


def _subrect(box: tuple[int, int, int, int], norm: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    w = x2 - x1
    h = y2 - y1
    return (
        x1 + int(round(norm[0] * w)),
        y1 + int(round(norm[1] * h)),
        x1 + int(round(norm[2] * w)),
        y1 + int(round(norm[3] * h)),
    )


def _draw_synthetic_card(
    img: Image.Image,
    *,
    row: int,
    col: int,
    view: str = "top",
    crown: str = "none",
    status_pill_color: tuple[int, int, int] | None = None,
    work_types: list[str] | None = None,
    pos_trait_indices: set[int] | None = None,
    neg_trait_indices: set[int] | None = None,
    card_tag_rgb: tuple[int, int, int] = (44, 52, 68),
) -> tuple[int, int, int, int]:
    """在任意分辨率的合成小屋截图中按 coords.py 网格绘制一张完整奇波卡片。"""
    draw = ImageDraw.Draw(img)
    w, h = img.size
    box = scale_box(card_box_1080(row, col, view=view), w, h)
    x1, y1, x2, y2 = box

    # 卡片底框与头像块（确保非空槽检测与相邻行差异特征明显）
    draw.rectangle([x1 + 2, y1 + 2, x2 - 2, y2 - 2], fill=(28, 32, 42), outline=(120, 130, 148), width=2)
    pr = _subrect(box, CARD_SUBREGIONS["portrait"])
    draw.rectangle(pr, fill=card_tag_rgb, outline=(185, 192, 204), width=1)

    # 皇冠顶部像素簇
    if crown in CROWN_COLORS:
        cr = _subrect(box, CARD_SUBREGIONS["crown"])
        cw = max(4, cr[2] - cr[0])
        ch = max(4, cr[3] - cr[1])
        draw.rectangle(
            [cr[0] + cw // 4, cr[1] + ch // 5, cr[2] - cw // 4, cr[3] - ch // 5],
            fill=CROWN_COLORS[crown],
        )

    # 状态徽章彩条
    if status_pill_color is not None:
        sr = _subrect(box, CARD_SUBREGIONS["status"])
        sw = max(4, sr[2] - sr[0])
        sh = max(4, sr[3] - sr[1])
        draw.rectangle(
            [sr[0] + sw // 8, sr[1] + sh // 5, sr[2] - sw // 8, sr[3] - sh // 5],
            fill=status_pill_color,
        )

    # 工种图标 + 正负词条标志
    wts = work_types or []
    pos_idx = pos_trait_indices or set()
    neg_idx = neg_trait_indices or set()
    if wts:
        st_rect = _subrect(box, CARD_SUBREGIONS["stats"])
        st_x1, st_y1, st_x2, st_y2 = st_rect
        st_w = max(1, st_x2 - st_x1)
        st_h = max(1, st_y2 - st_y1)
        n = len(wts)
        for i, wt in enumerate(wts):
            sx1 = st_x1 + int(round(i * st_w / float(n)))
            sx2 = st_x1 + int(round((i + 1) * st_w / float(n)))
            sw = max(6, sx2 - sx1)
            # 左侧工种图标
            icon_color = WORK_ICON_COLORS[wt]
            draw.rectangle(
                [sx1 + 2, st_y1 + max(2, st_h // 5), sx1 + max(4, int(sw * 0.28)), st_y2 - max(2, st_h // 5)],
                fill=icon_color,
            )
            # 右侧正/负词条标志（位于单格右侧 68%..96%）
            bx1 = sx1 + int(sw * 0.72)
            bx2 = max(bx1 + 3, sx2 - 2)
            by1 = st_y1 + max(2, st_h // 5)
            by2 = max(by1 + 3, st_y2 - max(2, st_h // 5))
            if i in pos_idx:
                # 绿色上升柱
                draw.rectangle([bx1, by1, bx2, by2], fill=(48, 224, 118))
            if i in neg_idx:
                # 红色交叉标记
                draw.rectangle([bx1, by1, bx2, by2], fill=(236, 46, 52))

    return box


def _encode_marker_rgb(img: Image.Image, box: tuple[int, int, int, int], norm: tuple[float, float, float, float], rgb: tuple[int, int, int]) -> None:
    """在子区域左上角写入 2x2 定位像素标签，供离线单测 ocr_fn 精确定位对应卡片区域。"""
    sr = _subrect(box, norm)
    draw = ImageDraw.Draw(img)
    draw.rectangle([sr[0], sr[1], sr[0] + 1, sr[1] + 1], fill=rgb)


class TestLocalParser(unittest.TestCase):
    def test_adaptive_resolution_grid_cropping(self) -> None:
        for width, height in ((1920, 1080), (1280, 720), (2560, 1440)):
            img = Image.new("RGB", (width, height), (14, 16, 22))
            _draw_synthetic_card(img, row=2, col=4, view="top", crown="gold", work_types=["mining"])
            regions = crop_card_regions(img, row=2, col=4, view="top")

            expected_box = scale_box(card_box_1080(2, 4, view="top"), width, height)
            self.assertEqual(regions.box, expected_box)
            expected_w = expected_box[2] - expected_box[0]
            expected_h = expected_box[3] - expected_box[1]
            self.assertEqual(regions.card.size, (expected_w, expected_h))
            # 验证所有子区域非空且按比例缩放
            for sub in (regions.crown, regions.status, regions.portrait, regions.name, regions.stats):
                self.assertGreater(sub.size[0], 4)
                self.assertGreater(sub.size[1], 4)
            crown_label, crown_conf = classify_crown(regions.crown)
            self.assertEqual(crown_label, "gold")
            self.assertGreaterEqual(crown_conf, 0.80)

    def test_crown_hsv_classification_gold_silver_bronze_none_and_ambiguous(self) -> None:
        for expected in ("gold", "silver", "bronze", "none"):
            patch = Image.new("RGB", (64, 24), (24, 28, 36))
            if expected != "none":
                draw = ImageDraw.Draw(patch)
                draw.rectangle([18, 4, 46, 20], fill=CROWN_COLORS[expected])
            label, conf = classify_crown(patch)
            self.assertEqual(label, expected, f"crown mismatch for {expected}")
            self.assertGreaterEqual(conf, 0.80)

        # 模糊混合金+铜冲突色簇 -> 触发低置信度
        ambiguous = Image.new("RGB", (64, 24), (24, 28, 36))
        draw = ImageDraw.Draw(ambiguous)
        draw.rectangle([10, 4, 30, 20], fill=CROWN_COLORS["gold"])
        draw.rectangle([32, 4, 52, 20], fill=CROWN_COLORS["bronze"])
        _label, conf = classify_crown(ambiguous)
        self.assertLess(conf, 0.80)

    def test_work_icons_traits_and_status_parsing(self) -> None:
        # 1) 验证全部 9 工种图标独立色域分类
        for wt, color in WORK_ICON_COLORS.items():
            icon = Image.new("RGB", (28, 28), (22, 26, 34))
            ImageDraw.Draw(icon).rectangle([5, 5, 22, 22], fill=color)
            detected, conf = classify_work_icon(icon)
            self.assertEqual(detected, wt, f"work icon mismatch for {wt}")
            self.assertGreaterEqual(conf, 0.80)

        # 2) 验证 farming 绿芽不会误判为正面词条，fire 红焰不会误判为负面词条；右侧标志能准确关联
        canvas = Image.new("RGB", (1920, 1080), (14, 16, 22))
        _draw_synthetic_card(canvas, row=1, col=1, work_types=["mining"], pos_trait_indices={0})
        _draw_synthetic_card(canvas, row=1, col=2, work_types=["farming"])
        _draw_synthetic_card(canvas, row=1, col=3, work_types=["fire"], neg_trait_indices={0})
        _draw_synthetic_card(canvas, row=1, col=4, work_types=["fire"])

        r1 = crop_card_regions(canvas, 1, 1)
        stats1, pos1, neg1, conf1, reasons1 = parse_stats_region(r1.stats, [OcrItem("49", 0.95)])
        self.assertEqual(stats1, {"mining": 49})
        self.assertEqual(pos1, ["mining"])
        self.assertEqual(neg1, [])
        self.assertEqual(reasons1, [])
        self.assertGreaterEqual(conf1, 0.80)

        r2 = crop_card_regions(canvas, 1, 2)
        stats2, pos2, neg2, conf2, _ = parse_stats_region(r2.stats, [OcrItem("37", 0.94)])
        self.assertEqual(stats2, {"farming": 37})
        self.assertEqual(pos2, [])
        self.assertEqual(neg2, [])
        self.assertGreaterEqual(conf2, 0.80)

        r3 = crop_card_regions(canvas, 1, 3)
        stats3, pos3, neg3, conf3, _ = parse_stats_region(r3.stats, [OcrItem("43", 0.93)])
        self.assertEqual(stats3, {"fire": 43})
        self.assertEqual(pos3, [])
        self.assertEqual(neg3, ["fire"])
        self.assertGreaterEqual(conf3, 0.80)

        r4 = crop_card_regions(canvas, 1, 4)
        stats4, pos4, neg4, conf4, _ = parse_stats_region(r4.stats, [OcrItem("41", 0.93)])
        self.assertEqual(stats4, {"fire": 41})
        self.assertEqual(pos4, [])
        self.assertEqual(neg4, [])
        self.assertGreaterEqual(conf4, 0.80)

        # 3) 验证 6 种规范状态 + 有彩色徽章但 OCR 漏读触发 Fail-Closed
        blank_status = Image.new("RGB", (120, 28), (28, 32, 42))
        for raw_text, expected_status in (
            ("已派驻", "已派驻"),
            ("己派驻", "已派驻"),
            ("放牧中", "放牧中"),
            ("战斗小队", "战斗小队"),
            ("解谜小队", "解谜小队"),
            ("骑乘小队", "骑乘小队"),
            ("空闲", "空闲"),
        ):
            st, conf = parse_status(blank_status, [OcrItem(raw_text, 0.92)])
            self.assertEqual(st, expected_status)
            self.assertGreaterEqual(conf, 0.80)

        idle_st, idle_conf = parse_status(blank_status, [])
        self.assertEqual(idle_st, "空闲")
        self.assertGreaterEqual(idle_conf, 0.80)

        colored_pill = Image.new("RGB", (120, 28), (28, 32, 42))
        ImageDraw.Draw(colored_pill).rectangle([16, 4, 104, 24], fill=(230, 120, 35))
        _st, pill_conf = parse_status(colored_pill, [])
        self.assertLess(pill_conf, 0.80)

    def test_fail_closed_low_confidence_and_unparseable_stats_export_review_crops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 采用 1280x720 模拟 homestead.py scan 默认 --max-edge 1280 产物
            img = Image.new("RGB", (1280, 720), (16, 18, 24))
            ocr_table: dict[tuple[int, int, int], list[OcrItem]] = {}

            def add_card(
                col: int,
                *,
                crown: str,
                name_items: list[OcrItem],
                status_items: list[OcrItem],
                stats_items: list[OcrItem],
                work_types: list[str],
                status_pill: tuple[int, int, int] | None = None,
            ) -> None:
                box = _draw_synthetic_card(
                    img,
                    row=1,
                    col=col,
                    crown=crown,
                    work_types=work_types,
                    status_pill_color=status_pill,
                )
                name_tag = (col * 20, 10, 10)
                status_tag = (col * 20, 20, 10)
                stats_tag = (col * 20, 30, 10)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["name"], name_tag)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["status"], status_tag)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["stats"], stats_tag)
                ocr_table[name_tag] = name_items
                ocr_table[status_tag] = status_items
                ocr_table[stats_tag] = stats_items

            # C1-R1C1: 全高置信度自动通过
            add_card(
                1,
                crown="bronze",
                name_items=[OcrItem("铜冠穿甲蜥", 0.95)],
                status_items=[OcrItem("已派驻", 0.94)],
                stats_items=[OcrItem("49", 0.96)],
                work_types=["mining"],
            )
            # C1-R1C2: 名称置信度 0.62 < 0.80 -> Fail-Closed
            add_card(
                2,
                crown="silver",
                name_items=[OcrItem("银冠加杜", 0.62)],
                status_items=[],
                stats_items=[OcrItem("20", 0.92)],
                work_types=["lumber"],
            )
            # C1-R1C3: 工种数值无法解析 -> 绝不猜值，标 unparseable_stats 并导小图
            add_card(
                3,
                crown="none",
                name_items=[OcrItem("迷糊怪", 0.93)],
                status_items=[],
                stats_items=[OcrItem("???", 0.91)],
                work_types=["mining"],
            )
            # C1-R1C4: 有彩色状态徽章但 OCR 未读出 -> Fail-Closed low_confidence_status
            add_card(
                4,
                crown="gold",
                name_items=[OcrItem("金冠绿龙", 0.96)],
                status_items=[],
                stats_items=[OcrItem("15", 0.95)],
                work_types=["farming"],
                status_pill=(235, 85, 65),
            )

            top_path = root / "cabin_01_top.png"
            img.save(top_path)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                json.dumps({"cabins": [{"cabin": 1, "top": str(top_path), "bot": str(top_path)}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            def mock_ocr(crop_img: Image.Image) -> list[OcrItem]:
                rgb = crop_img.convert("RGB").getpixel((0, 0))
                return ocr_table.get(rgb, [])

            out_roster = root / "roster.json"
            out_report = root / "parse_report.json"
            review_dir = root / "review_crops"
            roster, report = parse_manifest(
                manifest_path,
                out_roster=out_roster,
                out_report=out_report,
                review_dir=review_dir,
                ocr_fn=mock_ocr,
                confidence_threshold=0.80,
            )

            self.assertEqual(report["occupied_cards"], 4)
            self.assertEqual(report["auto_parsed_count"], 1)
            self.assertEqual(report["needs_review_count"], 3)
            self.assertAlmostEqual(report["auto_parse_rate"], 0.25)
            self.assertTrue(out_roster.exists())
            self.assertTrue(out_report.exists())

            by_id = {q["id"]: q for q in roster["qibos"]}
            self.assertFalse(by_id["C1-R1C1"]["needs_review"])
            self.assertEqual(by_id["C1-R1C1"]["stats"], {"mining": 49})

            self.assertTrue(by_id["C1-R1C2"]["needs_review"])
            self.assertIn("low_confidence_name", by_id["C1-R1C2"]["review_reasons"])

            self.assertTrue(by_id["C1-R1C3"]["needs_review"])
            self.assertIn("unparseable_stats", by_id["C1-R1C3"]["review_reasons"])
            self.assertEqual(by_id["C1-R1C3"]["stats"], {})

            self.assertTrue(by_id["C1-R1C4"]["needs_review"])
            self.assertIn("low_confidence_status", by_id["C1-R1C4"]["review_reasons"])

            # 3 张待复核卡片必须各自导出紧凑单格小图
            for qid, fname in (
                ("C1-R1C2", "C1_R1C2.png"),
                ("C1-R1C3", "C1_R1C3.png"),
                ("C1-R1C4", "C1_R1C4.png"),
            ):
                crop_file = review_dir / fname
                self.assertTrue(crop_file.exists(), f"missing review crop {crop_file}")
                with Image.open(crop_file) as cimg:
                    self.assertLess(cimg.size[0], 160)
                    self.assertLess(cimg.size[1], 180)
                self.assertEqual(Path(by_id[qid]["review_crop"]), crop_file)
            self.assertFalse((review_dir / "C1_R1C1.png").exists())

    def test_missing_ocr_dependency_guidance_and_fallback_needs_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = Image.new("RGB", (1280, 720), (16, 18, 24))
            _draw_synthetic_card(img, row=1, col=1, crown="gold", work_types=["mining"])
            top_path = root / "cabin_01_top.png"
            img.save(top_path)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                json.dumps({"cabins": [{"cabin": 1, "top": str(top_path)}]}, ensure_ascii=False),
                encoding="utf-8",
            )

            with mock.patch(
                "local_parser.create_default_ocr_fn",
                side_effect=MissingOcrDependencyError("错误：未检测到本地 OCR 依赖 pponnxcr。\n请安装：pip install pponnxcr"),
            ):
                with self.assertRaises(MissingOcrDependencyError) as ctx:
                    parse_manifest(manifest_path, fallback_needs_review=False)
                self.assertIn("pponnxcr", str(ctx.exception))

                roster, report = parse_manifest(
                    manifest_path,
                    out_roster=root / "roster.json",
                    out_report=root / "parse_report.json",
                    review_dir=root / "review_crops",
                    fallback_needs_review=True,
                )
                self.assertEqual(report["ocr_backend"], "fallback_none")
                self.assertEqual(report["occupied_cards"], 1)
                self.assertEqual(report["needs_review_count"], 1)
                self.assertEqual(roster["qibos"][0]["crown"], "gold")
                self.assertTrue(roster["qibos"][0]["needs_review"])
                self.assertIn("ocr_unavailable_fallback", roster["qibos"][0]["review_reasons"])
                self.assertTrue((root / "review_crops" / "C1_R1C1.png").exists())

    def test_end_to_end_local_parse_to_optimize_and_homestead_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 构造 1280x720 的 1 号小屋（含 top 1..5 行 + bot 6..7 行）与 2 号小屋（仅 5 行未滚动）
            c1_top = Image.new("RGB", (1280, 720), (16, 18, 24))
            c1_bot = Image.new("RGB", (1280, 720), (16, 18, 24))
            c2_top = Image.new("RGB", (1280, 720), (16, 18, 24))

            ocr_map: dict[tuple[int, int, int], list[OcrItem]] = {}
            tag_counter = [1]

            def place(
                img: Image.Image,
                row: int,
                col: int,
                view: str,
                *,
                name: str,
                crown: str,
                status: str,
                stats: dict[str, int],
                pos_traits: list[str] | None = None,
                neg_traits: list[str] | None = None,
            ) -> None:
                wts = list(stats.keys())
                pos_set = {wts.index(t) for t in (pos_traits or []) if t in wts}
                neg_set = {wts.index(t) for t in (neg_traits or []) if t in wts}
                idx = tag_counter[0]
                tag_counter[0] += 1
                box = _draw_synthetic_card(
                    img,
                    row=row,
                    col=col,
                    view=view,
                    crown=crown,
                    work_types=wts,
                    pos_trait_indices=pos_set,
                    neg_trait_indices=neg_set,
                    card_tag_rgb=(35 + (idx * 7) % 180, 45 + (idx * 11) % 160, 60 + (idx * 13) % 150),
                )
                # 3 个唯一 RGB 像素标签分别标记 name / status / stats 裁剪区
                name_rgb = (idx, 1, 200)
                status_rgb = (idx, 2, 200)
                stats_rgb = (idx, 3, 200)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["name"], name_rgb)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["status"], status_rgb)
                _encode_marker_rgb(img, box, CARD_SUBREGIONS["stats"], stats_rgb)
                ocr_map[name_rgb] = [OcrItem(name, 0.96)]
                ocr_map[status_rgb] = [] if status == "空闲" else [OcrItem(status, 0.95)]
                # 使用纯数字 OCR，验证图标色域 + 数字联合解析
                ocr_map[stats_rgb] = [OcrItem(str(v), 0.95) for v in stats.values()]

            # Cabin 1 top (rows 1..5): 完整覆盖 13 劳作岗 + 锁队 + 牧场精英 + 幼年体
            place(c1_top, 1, 1, "top", name="战斗白球", crown="gold", status="战斗小队", stats={"care": 99})
            place(c1_top, 1, 2, "top", name="金冠绿龙", crown="gold", status="空闲", stats={"farming": 15})
            place(c1_top, 1, 3, "top", name="银冠加杜A", crown="silver", status="空闲", stats={"lumber": 20})
            place(c1_top, 1, 4, "top", name="银冠大黄鸡", crown="silver", status="空闲", stats={"element": 35})
            place(c1_top, 2, 1, "top", name="铜冠穿山甲", crown="bronze", status="已派驻", stats={"mining": 49}, pos_traits=["mining"])
            place(c1_top, 2, 2, "top", name="铜冠穿甲蜥49", crown="bronze", status="已派驻", stats={"mining": 49}, pos_traits=["mining"])
            place(c1_top, 2, 3, "top", name="穿甲蜥44", crown="none", status="已派驻", stats={"mining": 44}, pos_traits=["mining"])
            place(c1_top, 2, 4, "top", name="伐木狼31", crown="none", status="已派驻", stats={"lumber": 31}, pos_traits=["lumber"])
            place(c1_top, 3, 1, "top", name="黑球50", crown="none", status="已派驻", stats={"element": 50})
            place(c1_top, 3, 2, "top", name="黑球49", crown="bronze", status="已派驻", stats={"watering": 49})
            place(c1_top, 3, 3, "top", name="草木灵37", crown="none", status="空闲", stats={"farming": 37}, pos_traits=["farming"])
            place(c1_top, 3, 4, "top", name="白蒜头36", crown="none", status="空闲", stats={"farming": 36}, pos_traits=["farming"])
            place(c1_top, 4, 1, "top", name="照料鸟40A", crown="none", status="已派驻", stats={"care": 40}, pos_traits=["care"])
            place(c1_top, 4, 2, "top", name="照料鸟40B", crown="none", status="空闲", stats={"care": 40}, pos_traits=["care"])
            place(c1_top, 4, 3, "top", name="铜冠翼鸟37", crown="bronze", status="空闲", stats={"care": 37}, pos_traits=["care"])
            place(c1_top, 4, 4, "top", name="火灵43", crown="none", status="空闲", stats={"fire": 43})
            place(c1_top, 5, 1, "top", name="水灵31", crown="none", status="已派驻", stats={"handcraft": 31}, pos_traits=["handcraft"])
            place(c1_top, 5, 2, "top", name="幼年加杜A", crown="none", status="放牧中", stats={"mining": 14})
            place(c1_top, 5, 3, "top", name="铜冠狼", crown="bronze", status="空闲", stats={"lumber": 27})

            # Cabin 1 bot (rows 6..7)
            place(c1_bot, 6, 1, "bot", name="银冠加杜B", crown="silver", status="空闲", stats={"lumber": 20})
            place(c1_bot, 7, 1, "bot", name="铜冠加杜C", crown="bronze", status="空闲", stats={"mining": 20})

            # Cabin 2 (only 1 row, bot == top)
            place(c2_top, 1, 1, "top", name="负面火灵44", crown="none", status="空闲", stats={"fire": 44}, neg_traits=["fire"])

            p_c1_top = root / "cabin_01_top.png"
            p_c1_bot = root / "cabin_01_bot.png"
            p_c2_top = root / "cabin_02_top.png"
            c1_top.save(p_c1_top)
            c1_bot.save(p_c1_bot)
            c2_top.save(p_c2_top)

            manifest_path = root / "manifest.json"
            manifest_path.write_text(
                json.dumps({
                    "window": {"width": BASE_WIDTH, "height": BASE_HEIGHT},
                    "cabins": [
                        {"cabin": 1, "top": str(p_c1_top), "bot": str(p_c1_bot)},
                        {"cabin": 2, "top": str(p_c2_top), "bot": str(p_c2_top)},
                    ],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            def mock_ocr(crop_img: Image.Image) -> list[OcrItem]:
                rgb = crop_img.convert("RGB").getpixel((0, 0))
                return ocr_map.get(rgb, [])

            out_roster = root / "roster.json"
            out_report = root / "parse_report.json"
            roster, report = parse_manifest(
                manifest_path,
                out_roster=out_roster,
                out_report=out_report,
                ocr_fn=mock_ocr,
            )

            self.assertEqual(report["occupied_cards"], 22)
            self.assertEqual(report["needs_review_count"], 0)
            self.assertEqual(report["auto_parse_rate"], 1.0)
            self.assertEqual(roster["cabin_rows"], {"1": 7, "2": 1})

            # 直接喂给 optimize.py 端到端求解！
            cfg = json.loads((SCRIPTS_DIR / "config.default.json").read_text(encoding="utf-8"))
            cfg["ranch_slots"] = 5
            plan = optimize(roster, cfg)

            self.assertEqual(plan["meta"]["labor_after"], 13)
            self.assertEqual(plan["meta"]["ranch_after"], 5)
            self.assertEqual(plan["meta"]["unfilled_slots"], [])

            all_names = {q["name"] for q in plan["final_labor"]} | {q["name"] for q in plan["final_ranch"]}
            self.assertNotIn("战斗白球", all_names)
            # 负面词条火灵44（44 - 4 = 40）应被无负面火灵43（43）击败！
            fire_chosen = [q["name"] for q in plan["final_labor"] if q["assigned_role"] == "fire"]
            self.assertEqual(fire_chosen, ["火灵43"])
            # 牧场拒绝童工，用高冠成年体替代幼年加杜A
            ranch_names = {q["name"] for q in plan["final_ranch"]}
            self.assertNotIn("幼年加杜A", ranch_names)
            self.assertIn("金冠绿龙", ranch_names)
            self.assertIn("银冠大黄鸡", ranch_names)

            md = render_markdown(plan)
            self.assertIn("劳作管理", md)

            # 验证 homestead.py CLI 子命令（parse 与 scan --auto-parse 参数兼容）
            help_scan = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "homestead.py"), "scan", "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("--auto-parse", help_scan.stdout)

            cli_single_manifest = root / "single_manifest.json"
            cli_single_manifest.write_text(
                json.dumps({"cabins": [{"cabin": 1, "top": str(p_c2_top), "bot": str(p_c2_top)}]}, ensure_ascii=False),
                encoding="utf-8",
            )
            cli_out = root / "cli_roster.json"
            cli_report = root / "cli_parse_report.json"
            cli_parse = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "homestead.py"),
                    "parse",
                    "--manifest",
                    str(cli_single_manifest),
                    "--out-roster",
                    str(cli_out),
                    "--out-report",
                    str(cli_report),
                    "--fallback-needs-review",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            parsed_stdout = json.loads(cli_parse.stdout)
            self.assertTrue(parsed_stdout["ok"])
            self.assertEqual(parsed_stdout["occupied_cards"], 1)
            self.assertTrue(cli_out.exists())
            self.assertTrue(cli_report.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
