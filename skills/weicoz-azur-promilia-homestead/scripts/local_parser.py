"""Pure-local OCR + pixel/HSV template parser for AzurPromilia Homestead cabins.

Parses cabin screenshots listed in `manifest.json` (produced by `homestead.py scan`)
without LLM vision calls:
- Adaptive resolution scaling derived from `coords.py` (1920x1080 base geometry)
- Auto-detected local `pponnxcr` OCR with injectable `ocr_fn` for offline unit tests
- HSV/RGB + shape classifiers for crown (`gold`/`silver`/`bronze`/`none`),
  stage (`adult`/`baby`/`unknown`), status, work-type icons, and pos/neg trait markers
- Fail-Closed confidence guard (default `< 0.80` or unparseable stats): never guesses,
  marks `needs_review: true`, exports compact single-card crop to `review_crops/`,
  and writes both `roster.json` (directly consumable by `optimize.py`) and `parse_report.json`.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from coords import (
    BASE_HEIGHT,
    BASE_WIDTH,
    CABIN_BOT_ROW_CENTER_Y,
    CABIN_COL_CENTER_X,
    CABIN_TOP_ROW_CENTER_Y,
    WORK_LABELS_ZH,
    WORK_TYPES,
)

try:
    from PIL import Image
except ImportError:  # pragma: no cover - handled cleanly at runtime
    Image = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional acceleration
    np = None  # type: ignore[assignment]


# 1920x1080 单张奇波卡片半宽与半高（对应 136x160 卡片尺寸）
CARD_HALF_W_1080 = 68
CARD_HALF_H_1080 = 80

# 卡片内部子区域归一化坐标 (x1, y1, x2, y2) in [0.0, 1.0]（各语义带垂直互不重叠）
CARD_SUBREGIONS: dict[str, tuple[float, float, float, float]] = {
    "crown": (0.24, 0.02, 0.76, 0.17),
    "status": (0.04, 0.17, 0.96, 0.31),
    "portrait": (0.14, 0.32, 0.86, 0.57),
    "name": (0.04, 0.58, 0.96, 0.74),
    "stats": (0.04, 0.75, 0.96, 0.98),
}

DEFAULT_CONFIDENCE_THRESHOLD = 0.80

VALID_STATUSES: tuple[str, ...] = (
    "已派驻",
    "放牧中",
    "战斗小队",
    "解谜小队",
    "骑乘小队",
    "空闲",
)

STATUS_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("已派驻", ("已派驻", "己派驻", "派驻", "劳作中")),
    ("放牧中", ("放牧中", "放牧", "牧场")),
    ("战斗小队", ("战斗小队", "战斗")),
    ("解谜小队", ("解谜小队", "解谜")),
    ("骑乘小队", ("骑乘小队", "骑乘")),
    ("空闲", ("空闲",)),
)

LABEL_TO_WORK_TYPE: dict[str, str] = {
    **{zh: key for key, zh in WORK_LABELS_ZH.items()},
    **{key: key for key in WORK_TYPES},
    "挖矿": "mining",
    "矿": "mining",
    "木": "lumber",
    "火": "fire",
    "烧火": "fire",
    "水": "watering",
    "浇": "watering",
    "农": "farming",
    "耕": "farming",
    "照": "care",
    "锻": "forging",
}

_SPECIES_PREFIXES = ("金冠", "银冠", "铜冠", "无冠", "幼年", "成年", "战斗", "旧")
_STAT_LABELED_RE = re.compile(
    r"(燃火|手工|伐木|元素|耕作|浇水|采矿|照料|锻造|"
    r"fire|handcraft|lumber|element|farming|watering|mining|care|forging)"
    r"\s*[:：]?\s*(\d{1,3})\s*([+↑\-×xX])?",
    re.IGNORECASE,
)
_BARE_INT_RE = re.compile(r"(?<!\d)(\d{1,3})(?!\d)")


class MissingOcrDependencyError(RuntimeError):
    """Raised when local OCR backend (`pponnxcr`) is missing and fallback is disabled."""


@dataclass(frozen=True)
class OcrItem:
    text: str
    confidence: float
    box: tuple[int, int, int, int] | None = None


@dataclass
class CardRegions:
    card: Any
    crown: Any
    status: Any
    portrait: Any
    name: Any
    stats: Any
    box: tuple[int, int, int, int]


OcrFn = Callable[[Any], list[Any]]


def _require_pil() -> None:
    if Image is None:
        raise MissingOcrDependencyError(
            "错误：缺少图像处理依赖 Pillow。\n"
            "请安装后重试：\n"
            "  pip install pillow numpy pponnxcr"
        )


def scale_box(
    box_1080: tuple[int, int, int, int],
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    """将 1920x1080 基准矩形按实际截图尺寸等比例缩放并安全裁剪到画面边界内。"""
    sx = img_w / float(BASE_WIDTH)
    sy = img_h / float(BASE_HEIGHT)
    x1 = max(0, min(img_w - 1, round(box_1080[0] * sx)))
    y1 = max(0, min(img_h - 1, round(box_1080[1] * sy)))
    x2 = max(x1 + 1, min(img_w, round(box_1080[2] * sx)))
    y2 = max(y1 + 1, min(img_h, round(box_1080[3] * sy)))
    return (x1, y1, x2, y2)


def card_box_1080(row: int, col: int, view: str = "top") -> tuple[int, int, int, int]:
    """返回指定 (row, col, view) 在 1920x1080 下的卡片外接框。"""
    if col not in CABIN_COL_CENTER_X:
        raise ValueError(f"Invalid cabin col: {col} (expected 1..4)")
    cx = CABIN_COL_CENTER_X[col]
    if view == "top":
        if row not in CABIN_TOP_ROW_CENTER_Y:
            raise ValueError(f"Invalid top-view row: {row} (expected 1..5)")
        cy = CABIN_TOP_ROW_CENTER_Y[row]
    elif view == "bot":
        if row not in CABIN_BOT_ROW_CENTER_Y:
            raise ValueError(f"Invalid bot-view row: {row} (expected 6..7)")
        cy = CABIN_BOT_ROW_CENTER_Y[row]
    else:
        raise ValueError(f"Invalid view: {view!r} (expected 'top' or 'bot')")
    return (
        cx - CARD_HALF_W_1080,
        cy - CARD_HALF_H_1080,
        cx + CARD_HALF_W_1080,
        cy + CARD_HALF_H_1080,
    )


def crop_relative(img: Any, norm_box: tuple[float, float, float, float]) -> Any:
    """按归一化坐标 (x1, y1, x2, y2) 裁剪子图。"""
    w, h = img.size
    x1 = max(0, min(w - 1, int(round(norm_box[0] * w))))
    y1 = max(0, min(h - 1, int(round(norm_box[1] * h))))
    x2 = max(x1 + 1, min(w, int(round(norm_box[2] * w))))
    y2 = max(y1 + 1, min(h, int(round(norm_box[3] * h))))
    return img.crop((x1, y1, x2, y2))


def crop_card_regions(img: Any, row: int, col: int, view: str = "top") -> CardRegions:
    """按自适应分辨率裁剪单张奇波卡片及其各语义子区域。"""
    w, h = img.size
    box = scale_box(card_box_1080(row, col, view=view), w, h)
    card = img.crop(box)
    return CardRegions(
        card=card,
        crown=crop_relative(card, CARD_SUBREGIONS["crown"]),
        status=crop_relative(card, CARD_SUBREGIONS["status"]),
        portrait=crop_relative(card, CARD_SUBREGIONS["portrait"]),
        name=crop_relative(card, CARD_SUBREGIONS["name"]),
        stats=crop_relative(card, CARD_SUBREGIONS["stats"]),
        box=box,
    )


def _rgb_pixels(img: Any) -> list[tuple[int, int, int]]:
    rgb = img.convert("RGB")
    return list(rgb.getdata())


def _rgb_to_hsv_deg(r: int, g: int, b: int) -> tuple[float, float, float]:
    h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    return (h * 360.0, s, v)


def _image_mad(img_a: Any, img_b: Any) -> float:
    """计算两张同尺寸（或缩放后同尺寸）图像的平均绝对像素差。"""
    a = img_a.convert("RGB")
    b = img_b.convert("RGB")
    if a.size != b.size:
        b = b.resize(a.size)
    if np is not None:
        arr_a = np.asarray(a, dtype=np.float32)
        arr_b = np.asarray(b, dtype=np.float32)
        return float(np.mean(np.abs(arr_a - arr_b)))
    pa = list(a.getdata())
    pb = list(b.getdata())
    if not pa:
        return 0.0
    total = sum(abs(x[0] - y[0]) + abs(x[1] - y[1]) + abs(x[2] - y[2]) for x, y in zip(pa, pb))
    return total / (len(pa) * 3.0)


def is_slot_occupied(card_img: Any) -> bool:
    """判断网格槽位是否包含奇波卡片（过滤空白暗底或纯色槽位）。"""
    rgb = card_img.convert("RGB")
    if np is not None:
        arr = np.asarray(rgb, dtype=np.float32)
        std = float(np.std(arr))
        # 通道范围或局部明暗对比
        spread = float(np.percentile(arr, 95) - np.percentile(arr, 5))
        return std >= 9.0 or spread >= 35.0
    pixels = list(rgb.getdata())
    if not pixels:
        return False
    lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels]
    mean = sum(lums) / len(lums)
    var = sum((x - mean) ** 2 for x in lums) / len(lums)
    return math.sqrt(var) >= 9.0


def _cluster_shape_score(coords: list[tuple[int, int]], w: int, h: int) -> float:
    """检查目标像素簇是否呈紧凑徽章形态，避免全图纯色背景误判。"""
    if not coords or w <= 0 or h <= 0:
        return 0.0
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    bw = max(xs) - min(xs) + 1
    bh = max(ys) - min(ys) + 1
    area_ratio = len(coords) / float(w * h)
    if area_ratio > 0.80:
        return 0.35  # 几乎铺满整个 ROI，可能是纯色背景而非独立徽章
    aspect = bw / float(max(1, bh))
    fill = len(coords) / float(max(1, bw * bh))
    if 0.35 <= aspect <= 5.5 and fill >= 0.18:
        return 1.0
    return 0.72


def classify_crown(crown_img: Any) -> tuple[str, float]:
    """通过 HSV/RGB 色域与像素簇形态判定奇波皇冠（gold / silver / bronze / none）。"""
    rgb = crown_img.convert("RGB")
    w, h = rgb.size
    total = max(1, w * h)
    px = rgb.load()

    gold_pts: list[tuple[int, int]] = []
    bronze_pts: list[tuple[int, int]] = []
    silver_pts: list[tuple[int, int]] = []

    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            hue, sat, val = _rgb_to_hsv_deg(r, g, b)
            if 36.0 <= hue <= 58.0 and sat >= 0.45 and val >= 0.62:
                gold_pts.append((x, y))
            elif 12.0 <= hue <= 35.0 and sat >= 0.38 and 0.30 <= val <= 0.85:
                bronze_pts.append((x, y))
            elif (sat <= 0.22 and val >= 0.72) or (185.0 <= hue <= 245.0 and sat <= 0.34 and val >= 0.68):
                silver_pts.append((x, y))

    ratios = {
        "gold": len(gold_pts) / float(total),
        "bronze": len(bronze_pts) / float(total),
        "silver": len(silver_pts) / float(total),
    }
    pts_map = {"gold": gold_pts, "bronze": bronze_pts, "silver": silver_pts}

    ranked = sorted(ratios.items(), key=lambda kv: kv[1], reverse=True)
    best_label, best_ratio = ranked[0]
    second_ratio = ranked[1][1]

    if best_ratio < 0.015:
        return ("none", 0.93)
    if best_ratio < 0.032:
        # 边缘弱像素簇：不猜值，交由 Fail-Closed 触发复核
        return (best_label, 0.58)

    dominance = best_ratio / max(1e-6, best_ratio + second_ratio)
    shape = _cluster_shape_score(pts_map[best_label], w, h)
    if dominance < 0.65:
        return (best_label, round(0.55 * shape, 3))

    conf = min(0.97, (0.80 + min(0.16, best_ratio * 0.9)) * shape)
    return (best_label, round(conf, 3))


def classify_work_icon(icon_img: Any) -> tuple[str | None, float]:
    """按 9 工种固定视觉色域判定工种图标（对应 SKILL.md 第 2 节 9 工种真值表）。"""
    rgb = icon_img.convert("RGB")
    w, h = rgb.size
    total = max(1, w * h)
    px = rgb.load()

    votes: dict[str, int] = {wt: 0 for wt in WORK_TYPES}
    fg_count = 0

    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            hue, sat, val = _rgb_to_hsv_deg(r, g, b)
            # 忽略暗背景
            if val < 0.24:
                continue
            fg_count += 1
            if (hue <= 20.0 or hue >= 348.0) and sat >= 0.58 and val >= 0.65:
                votes["fire"] += 1
            elif 40.0 <= hue <= 58.0 and sat >= 0.48 and val >= 0.62:
                votes["handcraft"] += 1
            elif 21.0 <= hue <= 39.0 and sat >= 0.35 and 0.28 <= val <= 0.68:
                votes["lumber"] += 1
            elif sat <= 0.16 and val >= 0.72:
                votes["element"] += 1
            elif 85.0 <= hue <= 148.0 and sat >= 0.42 and val >= 0.40:
                votes["farming"] += 1
            elif 172.0 <= hue <= 204.0 and sat >= 0.42 and val >= 0.55:
                votes["watering"] += 1
            elif 208.0 <= hue <= 248.0 and sat >= 0.45 and val >= 0.45:
                votes["mining"] += 1
            elif 260.0 <= hue <= 322.0 and sat >= 0.38 and val >= 0.40:
                votes["care"] += 1
            elif sat <= 0.22 and 0.28 <= val <= 0.56:
                votes["forging"] += 1

    if fg_count / float(total) < 0.04:
        return (None, 0.30)

    ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)
    best_wt, best_cnt = ranked[0]
    second_cnt = ranked[1][1]
    if best_cnt / float(total) < 0.035:
        return (None, 0.42)

    dominance = best_cnt / float(max(1, best_cnt + second_cnt))
    if dominance < 0.62:
        return (best_wt, round(0.55 * dominance, 3))

    conf = min(0.95, 0.78 + 0.18 * dominance)
    return (best_wt, round(conf, 3))


def _detect_trait_in_badge_patch(patch_img: Any) -> tuple[bool, bool, float]:
    """在单格右侧词条徽章区检测正面（绿色上升柱）与负面（红色交叉）标志。"""
    rgb = patch_img.convert("RGB")
    w, h = rgb.size
    total = max(1, w * h)
    px = rgb.load()

    pos_pts: list[tuple[int, int]] = []
    neg_pts: list[tuple[int, int]] = []

    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            hue, sat, val = _rgb_to_hsv_deg(r, g, b)
            if 85.0 <= hue <= 168.0 and sat >= 0.42 and val >= 0.42:
                pos_pts.append((x, y))
            elif (hue <= 12.0 or hue >= 345.0) and sat >= 0.48 and val >= 0.45:
                neg_pts.append((x, y))

    pos_ratio = len(pos_pts) / float(total)
    neg_ratio = len(neg_pts) / float(total)

    has_pos = pos_ratio >= 0.045
    has_neg = neg_ratio >= 0.045

    # 边缘微弱像素簇视作低置信度
    if (0.018 <= pos_ratio < 0.045) or (0.018 <= neg_ratio < 0.045):
        return (has_pos, has_neg, 0.60)
    if not has_pos and not has_neg:
        return (False, False, 0.94)

    score = 0.92
    if has_pos:
        score = min(score, 0.94 * _cluster_shape_score(pos_pts, w, h))
    if has_neg:
        score = min(score, 0.94 * _cluster_shape_score(neg_pts, w, h))
    return (has_pos, has_neg, round(score, 3))


def detect_trait_markers(
    stats_img: Any,
    ordered_work_types: list[str],
    explicit_pos: Iterable[str] = (),
    explicit_neg: Iterable[str] = (),
) -> tuple[list[str], list[str], float]:
    """按工种分格检测数值右侧正负生产词条标志像素（绿柱上升=正面，红叉=负面）。"""
    pos_set: list[str] = []
    neg_set: list[str] = []
    for wt in explicit_pos:
        if wt in WORK_TYPES and wt not in pos_set:
            pos_set.append(wt)
    for wt in explicit_neg:
        if wt in WORK_TYPES and wt not in neg_set:
            neg_set.append(wt)

    if not ordered_work_types:
        # 仍检查整个右侧区域是否有未知词条图标
        patch = crop_relative(stats_img, (0.68, 0.05, 0.99, 0.95))
        has_pos, has_neg, conf = _detect_trait_in_badge_patch(patch)
        if has_pos and "any" not in pos_set:
            pos_set.append("any")
        if has_neg and "any" not in neg_set:
            neg_set.append("any")
        return (pos_set, neg_set, conf)

    w, h = stats_img.size
    n = len(ordered_work_types)
    min_conf = 0.95
    for idx, wt in enumerate(ordered_work_types):
        seg_x1 = int(round(idx * w / float(n)))
        seg_x2 = int(round((idx + 1) * w / float(n)))
        seg_w = max(1, seg_x2 - seg_x1)
        # 仅取每格右侧 34% 词条标志区，避免误判左侧工种图标（如绿芽 farming / 红焰 fire）
        badge_x1 = min(seg_x2 - 1, seg_x1 + int(round(seg_w * 0.66)))
        patch = stats_img.crop((badge_x1, 0, max(badge_x1 + 1, seg_x2), h))
        has_pos, has_neg, conf = _detect_trait_in_badge_patch(patch)
        min_conf = min(min_conf, conf)
        if has_pos and wt not in pos_set:
            pos_set.append(wt)
        if has_neg and wt not in neg_set:
            neg_set.append(wt)

    return (pos_set, neg_set, round(min_conf, 3))


def normalize_ocr_items(raw_items: Iterable[Any] | None) -> list[OcrItem]:
    """统一标准化不同 OCR 后端或测试桩返回结果。"""
    if not raw_items:
        return []
    out: list[OcrItem] = []
    for item in raw_items:
        if isinstance(item, OcrItem):
            text = item.text.strip()
            if text:
                out.append(OcrItem(text=text, confidence=float(item.confidence), box=item.box))
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            conf = float(item.get("confidence", item.get("score", 0.0)))
            box_raw = item.get("box")
            box = tuple(int(v) for v in box_raw) if box_raw and len(box_raw) == 4 else None
            out.append(OcrItem(text=text, confidence=conf, box=box))  # type: ignore[arg-type]
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            text = str(item[0] or "").strip()
            if not text:
                continue
            conf = float(item[1])
            box = None
            if len(item) >= 3 and item[2] is not None and len(item[2]) == 4:
                box = tuple(int(v) for v in item[2])  # type: ignore[assignment]
            out.append(OcrItem(text=text, confidence=conf, box=box))
        elif isinstance(item, str) and item.strip():
            out.append(OcrItem(text=item.strip(), confidence=0.50, box=None))
    return out


def create_default_ocr_fn(lang: str = "zhs") -> tuple[OcrFn, str]:
    """自动探测本机可用 pponnxcr（零硬编码路径）；缺失时抛出友好安装指引。"""
    _require_pil()
    try:
        import pponnxcr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MissingOcrDependencyError(
            "错误：未检测到本地 OCR 依赖 pponnxcr。\n"
            "请安装后重试：\n"
            "  pip install pponnxcr pillow numpy\n"
            "或在无 OCR 环境下附加 --fallback-needs-review，将非空奇波格标为 needs_review 并导出单格小图。"
        ) from exc

    if np is None:
        raise MissingOcrDependencyError(
            "错误：pponnxcr 需要 numpy 支持。\n"
            "请安装后重试：\n"
            "  pip install numpy"
        )

    engine = pponnxcr.TextSystem(lang)

    def _ocr(pil_img: Any) -> list[OcrItem]:
        rgb = np.asarray(pil_img.convert("RGB"), dtype=np.uint8)
        # 纯色空白子区域无任何字形笔画，跳过 ONNX 推理以大幅提速
        if float(np.std(rgb)) < 4.5:
            return []
        # pponnxcr 底层遵循 OpenCV BGR 通道顺序
        bgr = rgb[:, :, ::-1].copy()
        results = engine.detect_and_ocr(bgr, drop_score=0.0)
        items: list[OcrItem] = []
        for r in results or []:
            text = str(getattr(r, "ocr_text", "") or "").strip()
            score = float(getattr(r, "score", 0.0) or 0.0)
            box_arr = getattr(r, "box", None)
            bbox: tuple[int, int, int, int] | None = None
            if box_arr is not None:
                try:
                    xs = [int(pt[0]) for pt in box_arr]
                    ys = [int(pt[1]) for pt in box_arr]
                    bbox = (min(xs), min(ys), max(xs), max(ys))
                except Exception:
                    bbox = None
            if text:
                items.append(OcrItem(text=text, confidence=score, box=bbox))
        if not items and bgr.shape[0] >= 8 and bgr.shape[1] >= 8:
            # 极小单行裁剪图（如纯数字或 2-3 字名字）兜底走单行识别
            try:
                text, score = engine.ocr_single_line(bgr)
                text = str(text or "").strip()
                if text:
                    items.append(OcrItem(text=text, confidence=float(score), box=None))
            except Exception:
                pass
        return items

    return (_ocr, f"pponnxcr:{lang}")


def _has_colored_status_pill(status_img: Any) -> bool:
    """检测状态区是否存在高饱和彩色徽章（区分无徽章空闲 vs 有徽章但 OCR 漏检）。"""
    rgb = status_img.convert("RGB")
    w, h = rgb.size
    total = max(1, w * h)
    px = rgb.load()
    sat_cnt = 0
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            _hue, sat, val = _rgb_to_hsv_deg(r, g, b)
            if sat >= 0.42 and val >= 0.45:
                sat_cnt += 1
    return (sat_cnt / float(total)) >= 0.08


def parse_status(status_img: Any, ocr_items: list[OcrItem]) -> tuple[str, float]:
    """解析奇波当前状态（已派驻 / 放牧中 / 战斗小队 / 解谜小队 / 骑乘小队 / 空闲）。"""
    if ocr_items:
        joined = "".join(it.text for it in ocr_items)
        min_conf = min(it.confidence for it in ocr_items)
        for canonical, keywords in STATUS_KEYWORDS:
            if any(kw in joined for kw in keywords):
                return (canonical, round(min_conf, 3))
        # 有文本但无法匹配合法状态 -> 低置信度交 Fail-Closed
        return ("空闲", round(min(0.45, min_conf), 3))

    if _has_colored_status_pill(status_img):
        # 画面明显存在状态徽章但 OCR 未读出 -> 绝不猜空闲，打低置信度待复核
        return ("空闲", 0.40)

    return ("空闲", 0.92)


def parse_stats_region(
    stats_img: Any,
    ocr_items: list[OcrItem],
) -> tuple[dict[str, int], list[str], list[str], float, list[str]]:
    """解析工种数值与正负词条；支持「标签+数值」与「图标色域+纯数值」双路径。"""
    stats: dict[str, int] = {}
    ordered_types: list[str] = []
    explicit_pos: list[str] = []
    explicit_neg: list[str] = []
    reasons: list[str] = []
    confidences: list[float] = []

    w, h = stats_img.size

    # 路径 1：OCR 直接带工种中文名或英文键（如 "采矿 49+"、"fire:43"）
    remaining_items: list[OcrItem] = []
    for it in ocr_items:
        matches = list(_STAT_LABELED_RE.finditer(it.text))
        if matches:
            for m in matches:
                raw_label = m.group(1).lower()
                wt = LABEL_TO_WORK_TYPE.get(m.group(1)) or LABEL_TO_WORK_TYPE.get(raw_label)
                val = int(m.group(2))
                sign = m.group(3) or ""
                if wt and 1 <= val <= 999:
                    stats[wt] = val
                    if wt not in ordered_types:
                        ordered_types.append(wt)
                    confidences.append(it.confidence)
                    if sign in ("+", "↑"):
                        explicit_pos.append(wt)
                    elif sign in ("-", "×", "x", "X"):
                        explicit_neg.append(wt)
        else:
            remaining_items.append(it)

    # 路径 2：OCR 仅输出纯数字，裁剪数字左侧图标区域并用 9 工种色域判定
    bare_entries: list[tuple[int, float, tuple[int, int, int, int] | None]] = []
    for it in remaining_items:
        nums = _BARE_INT_RE.findall(it.text)
        if not nums:
            continue
        for num_str in nums:
            val = int(num_str)
            if 1 <= val <= 999:
                bare_entries.append((val, it.confidence, it.box))

    if bare_entries:
        n_cells = len(bare_entries)
        for idx, (val, num_conf, bbox) in enumerate(bare_entries):
            if bbox is not None:
                # 裁剪数字框左侧的工种图标区域
                icon_x2 = max(1, bbox[0])
                icon_x1 = max(0, icon_x2 - max(12, int(round(h * 0.95))))
                if icon_x2 - icon_x1 < 4:
                    icon_x1 = int(round(idx * w / float(n_cells)))
                    icon_x2 = min(w, icon_x1 + max(8, int(round((w / float(n_cells)) * 0.36))))
            else:
                seg_x1 = int(round(idx * w / float(n_cells)))
                seg_w = max(1, int(round(w / float(n_cells))))
                icon_x1 = seg_x1
                icon_x2 = min(w, seg_x1 + max(6, int(round(seg_w * 0.36))))

            icon_crop = stats_img.crop((icon_x1, 0, max(icon_x1 + 1, icon_x2), h))
            wt, icon_conf = classify_work_icon(icon_crop)
            if wt is None:
                reasons.append("unparseable_stats")
                confidences.append(min(num_conf, icon_conf))
                continue
            stats[wt] = val
            if wt not in ordered_types:
                ordered_types.append(wt)
            confidences.append(min(num_conf, icon_conf))

    pos_traits, neg_traits, trait_conf = detect_trait_markers(
        stats_img,
        ordered_types,
        explicit_pos=explicit_pos,
        explicit_neg=explicit_neg,
    )

    if not stats:
        reasons.append("unparseable_stats")
        return ({}, pos_traits, neg_traits, 0.0, sorted(set(reasons)))

    stats_conf = min(confidences) if confidences else 0.0
    combined_conf = min(stats_conf, trait_conf)
    return (stats, pos_traits, neg_traits, round(combined_conf, 3), sorted(set(reasons)))


def infer_stage_and_species(
    name: str,
    crown: str,
    stats: dict[str, int],
) -> tuple[str, str, float]:
    """从名称、皇冠与数值推断成长阶段（adult / baby / unknown）及规范物种名。"""
    clean_name = name.strip()
    lower = clean_name.lower()

    if any(k in lower for k in ("幼年", "幼体", "宝宝", "baby")):
        stage, stage_conf = "baby", 0.95
    elif any(k in lower for k in ("成年", "成体", "adult")):
        stage, stage_conf = "adult", 0.95
    elif crown in ("gold", "silver", "bronze"):
        stage, stage_conf = "adult", 0.90
    elif stats and max(stats.values()) >= 25:
        stage, stage_conf = "adult", 0.86
    else:
        stage, stage_conf = "unknown", 0.85

    species = clean_name
    changed = True
    while changed and species:
        changed = False
        for prefix in _SPECIES_PREFIXES:
            if species.startswith(prefix) and len(species) > len(prefix):
                species = species[len(prefix):]
                changed = True
    species = re.sub(r"[\d]+$", "", species)
    species = re.sub(r"[A-Za-z]$", "", species).strip()
    if not species:
        species = clean_name or "unknown"

    return (stage, species, stage_conf)


def parse_card(
    regions: CardRegions,
    *,
    cabin: int,
    row: int,
    col: int,
    ocr_fn: OcrFn | None,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    review_dir: Path | None = None,
    ocr_unavailable: bool = False,
) -> dict[str, Any]:
    """解析单张奇波卡片并应用 Fail-Closed 置信度守卫。"""
    qid = f"C{cabin}-R{row}C{col}"
    crown, crown_conf = classify_crown(regions.crown)
    review_reasons: list[str] = []

    if ocr_unavailable or ocr_fn is None:
        pos_traits, neg_traits, _ = detect_trait_markers(regions.stats, [])
        review_reasons.append("ocr_unavailable_fallback")
        crop_path = _save_review_crop(regions.card, review_dir, cabin, row, col)
        entry: dict[str, Any] = {
            "id": qid,
            "cabin": cabin,
            "row": row,
            "col": col,
            "name": "",
            "species": "unknown",
            "crown": crown,
            "stage": "unknown",
            "status": "空闲",
            "stats": {},
            "pos_traits": [t for t in pos_traits if t != "any"],
            "neg_traits": [t for t in neg_traits if t != "any"],
            "confidence": 0.0,
            "needs_review": True,
            "review_reasons": review_reasons,
        }
        if crop_path is not None:
            entry["review_crop"] = str(crop_path)
        return entry

    name_items = normalize_ocr_items(ocr_fn(regions.name))
    status_items = normalize_ocr_items(ocr_fn(regions.status))
    stats_items = normalize_ocr_items(ocr_fn(regions.stats))

    if name_items:
        name = "".join(it.text for it in name_items).strip()
        name_conf = round(min(it.confidence for it in name_items), 3)
    else:
        name = ""
        name_conf = 0.0

    status, status_conf = parse_status(regions.status, status_items)
    stats, pos_traits, neg_traits, stats_conf, stat_reasons = parse_stats_region(regions.stats, stats_items)
    stage, species, stage_conf = infer_stage_and_species(name, crown, stats)

    if not name or name_conf < confidence_threshold:
        review_reasons.append("low_confidence_name")
    if crown_conf < confidence_threshold:
        review_reasons.append("low_confidence_crown")
    if status_conf < confidence_threshold:
        review_reasons.append("low_confidence_status")
    if stat_reasons:
        review_reasons.extend(stat_reasons)
    if stats_conf < confidence_threshold:
        review_reasons.append("low_confidence_stats")
    if stage_conf < confidence_threshold:
        review_reasons.append("low_confidence_stage")

    review_reasons = sorted(set(review_reasons))
    overall_conf = round(min(name_conf, crown_conf, status_conf, stats_conf, stage_conf), 3)
    needs_review = bool(review_reasons) or (overall_conf < confidence_threshold)

    entry = {
        "id": qid,
        "cabin": cabin,
        "row": row,
        "col": col,
        "name": name or qid,
        "species": species,
        "crown": crown,
        "stage": stage,
        "status": status,
        "stats": stats,
        "pos_traits": pos_traits,
        "neg_traits": neg_traits,
        "confidence": overall_conf,
        "needs_review": needs_review,
    }
    if needs_review:
        entry["review_reasons"] = review_reasons
        crop_path = _save_review_crop(regions.card, review_dir, cabin, row, col)
        if crop_path is not None:
            entry["review_crop"] = str(crop_path)
    return entry


def _save_review_crop(card_img: Any, review_dir: Path | None, cabin: int, row: int, col: int) -> Path | None:
    if review_dir is None:
        return None
    review_dir.mkdir(parents=True, exist_ok=True)
    dst = review_dir / f"C{cabin}_R{row}C{col}.png"
    card_img.save(dst, format="PNG")
    return dst


def _detect_bot_row_mapping(top_img: Any, bot_img: Any, explicit_rows: int | None = None) -> list[tuple[int, int]]:
    """决定 bot 截图中的 (view_row_slot, logical_row) 映射。

    返回列表元素为 `(bot_slot_key, logical_row)`，其中 `bot_slot_key` 为 `6` (y=693) 或 `7` (y=860)。
    """
    if explicit_rows is not None:
        if explicit_rows <= 5:
            return []
        if explicit_rows == 6:
            return [(7, 6)]
        return [(6, 6), (7, 7)]

    # 判断整片网格区域是否发生滚动
    grid_box_top = scale_box((40, 120, 602, 950), *top_img.size)
    grid_box_bot = scale_box((40, 120, 602, 950), *bot_img.size)
    if _image_mad(top_img.crop(grid_box_top), bot_img.crop(grid_box_bot)) < 5.0:
        return []

    # 对比 bot 的 y=693 行与 top 的第 5 行 (y=869)：若高度重合则说明只有 6 行
    top_r5_box = scale_box((40, CABIN_TOP_ROW_CENTER_Y[5] - CARD_HALF_H_1080, 602, CABIN_TOP_ROW_CENTER_Y[5] + CARD_HALF_H_1080), *top_img.size)
    bot_r6_box = scale_box((40, CABIN_BOT_ROW_CENTER_Y[6] - CARD_HALF_H_1080, 602, CABIN_BOT_ROW_CENTER_Y[6] + CARD_HALF_H_1080), *bot_img.size)
    if _image_mad(top_img.crop(top_r5_box), bot_img.crop(bot_r6_box)) < 8.0:
        return [(7, 6)]

    return [(6, 6), (7, 7)]


def _resolve_shot_path(raw_path: str | None, manifest_dir: Path) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.exists():
        return p
    rel = manifest_dir / raw_path
    if rel.exists():
        return rel
    return p


def parse_manifest(
    manifest_path: Path,
    *,
    out_roster: Path | None = None,
    out_report: Path | None = None,
    review_dir: Path | None = None,
    ocr_fn: OcrFn | None = None,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    fallback_needs_review: bool = False,
    ocr_lang: str = "zhs",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """解析 `homestead.py scan` 产出的 `manifest.json`，生成 `roster.json` 与 `parse_report.json`。"""
    _require_pil()
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_dir = manifest_path.parent

    ocr_unavailable = False
    ocr_backend = "custom"
    active_ocr_fn = ocr_fn
    if active_ocr_fn is None:
        try:
            active_ocr_fn, ocr_backend = create_default_ocr_fn(lang=ocr_lang)
        except MissingOcrDependencyError:
            if not fallback_needs_review:
                raise
            ocr_unavailable = True
            ocr_backend = "fallback_none"

    if review_dir is None and out_roster is not None:
        review_dir = out_roster.parent / "review_crops"
    elif review_dir is None:
        review_dir = manifest_dir / "review_crops"

    qibos: list[dict[str, Any]] = []
    cabin_rows: dict[str, int] = {}
    cabin_reports: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []
    total_slots_scanned = 0

    hinted_cabin_rows = manifest.get("cabin_rows") or {}

    for cab in manifest.get("cabins") or []:
        cabin_no = int(cab["cabin"])
        top_path = _resolve_shot_path(cab.get("top"), manifest_dir)
        bot_path = _resolve_shot_path(cab.get("bot"), manifest_dir)
        if top_path is None or not top_path.exists():
            raise FileNotFoundError(f"未找到 {cabin_no} 号小屋 top 截图：{cab.get('top')}")

        explicit_rows_raw = cab.get("rows", hinted_cabin_rows.get(str(cabin_no)))
        explicit_rows = int(explicit_rows_raw) if explicit_rows_raw is not None else None

        cabin_occupied = 0
        cabin_auto = 0
        cabin_review = 0
        max_row_seen = 0

        with Image.open(top_path) as top_img:
            top_img.load()
            # 1) 扫描上半视图 1..5 行
            for row in range(1, 6):
                for col in range(1, 5):
                    total_slots_scanned += 1
                    regions = crop_card_regions(top_img, row, col, view="top")
                    if not is_slot_occupied(regions.card):
                        continue
                    max_row_seen = max(max_row_seen, row)
                    cabin_occupied += 1
                    entry = parse_card(
                        regions,
                        cabin=cabin_no,
                        row=row,
                        col=col,
                        ocr_fn=active_ocr_fn,
                        confidence_threshold=confidence_threshold,
                        review_dir=review_dir,
                        ocr_unavailable=ocr_unavailable,
                    )
                    qibos.append(entry)
                    if entry["needs_review"]:
                        cabin_review += 1
                        review_items.append({
                            "id": entry["id"],
                            "cabin": cabin_no,
                            "row": row,
                            "col": col,
                            "confidence": entry["confidence"],
                            "reasons": entry.get("review_reasons", []),
                            "crop_path": entry.get("review_crop"),
                        })
                    else:
                        cabin_auto += 1

            # 2) 扫描下半视图 6..7 行（若存在且已滚动）
            if bot_path is not None and bot_path.exists():
                with Image.open(bot_path) as bot_img:
                    bot_img.load()
                    row_mapping = _detect_bot_row_mapping(top_img, bot_img, explicit_rows=explicit_rows)
                    for bot_slot_key, logical_row in row_mapping:
                        for col in range(1, 5):
                            total_slots_scanned += 1
                            regions = crop_card_regions(bot_img, bot_slot_key, col, view="bot")
                            if not is_slot_occupied(regions.card):
                                continue
                            max_row_seen = max(max_row_seen, logical_row)
                            cabin_occupied += 1
                            entry = parse_card(
                                regions,
                                cabin=cabin_no,
                                row=logical_row,
                                col=col,
                                ocr_fn=active_ocr_fn,
                                confidence_threshold=confidence_threshold,
                                review_dir=review_dir,
                                ocr_unavailable=ocr_unavailable,
                            )
                            qibos.append(entry)
                            if entry["needs_review"]:
                                cabin_review += 1
                                review_items.append({
                                    "id": entry["id"],
                                    "cabin": cabin_no,
                                    "row": logical_row,
                                    "col": col,
                                    "confidence": entry["confidence"],
                                    "reasons": entry.get("review_reasons", []),
                                    "crop_path": entry.get("review_crop"),
                                })
                            else:
                                cabin_auto += 1

        final_rows = explicit_rows if explicit_rows is not None else max(1, max_row_seen)
        cabin_rows[str(cabin_no)] = final_rows
        cabin_reports.append({
            "cabin": cabin_no,
            "rows": final_rows,
            "occupied_cards": cabin_occupied,
            "auto_parsed_count": cabin_auto,
            "needs_review_count": cabin_review,
        })

    occupied_total = len(qibos)
    needs_review_total = len(review_items)
    auto_parsed_total = occupied_total - needs_review_total
    auto_parse_rate = round(auto_parsed_total / float(occupied_total), 4) if occupied_total > 0 else 1.0

    roster: dict[str, Any] = {
        "cabin_rows": cabin_rows,
        "qibos": qibos,
    }
    report: dict[str, Any] = {
        "ok": True,
        "manifest": str(manifest_path),
        "out_roster": str(out_roster) if out_roster else None,
        "review_crops_dir": str(review_dir) if review_dir else None,
        "ocr_backend": ocr_backend,
        "confidence_threshold": confidence_threshold,
        "total_slots_scanned": total_slots_scanned,
        "occupied_cards": occupied_total,
        "auto_parsed_count": auto_parsed_total,
        "needs_review_count": needs_review_total,
        "auto_parse_rate": auto_parse_rate,
        "cabins": cabin_reports,
        "review_items": review_items,
    }

    if out_roster is not None:
        out_roster.parent.mkdir(parents=True, exist_ok=True)
        out_roster.write_text(json.dumps(roster, ensure_ascii=False, indent=2), encoding="utf-8")
    if out_report is not None:
        out_report.parent.mkdir(parents=True, exist_ok=True)
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    return (roster, report)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="AzurPromilia Homestead 纯本地小屋截图 OCR + 像素模板解析器",
    )
    ap.add_argument("--manifest", required=True, type=Path, help="homestead.py scan 产出的 manifest.json 路径")
    ap.add_argument("--out-roster", required=True, type=Path, help="输出 roster.json 路径")
    ap.add_argument("--out-report", type=Path, help="输出 parse_report.json 路径（默认与 roster.json 同目录）")
    ap.add_argument("--review-dir", type=Path, help="低置信度单格小图导出目录（默认 <out-roster同目录>/review_crops）")
    ap.add_argument(
        "--confidence-threshold",
        type=float,
        default=DEFAULT_CONFIDENCE_THRESHOLD,
        help="Fail-Closed 置信度阈值（低于该值标 needs_review，默认 0.80）",
    )
    ap.add_argument(
        "--fallback-needs-review",
        action="store_true",
        help="本机缺失 OCR 依赖时不报错，全部非空奇波格标 needs_review 并导出单格裁剪图",
    )
    ap.add_argument("--ocr-lang", default="zhs", help="pponnxcr 语言包（默认 zhs）")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out_report = args.out_report or (args.out_roster.parent / "parse_report.json")
    review_dir = args.review_dir or (args.out_roster.parent / "review_crops")
    try:
        _roster, report = parse_manifest(
            args.manifest,
            out_roster=args.out_roster,
            out_report=out_report,
            review_dir=review_dir,
            confidence_threshold=args.confidence_threshold,
            fallback_needs_review=args.fallback_needs_review,
            ocr_lang=args.ocr_lang,
        )
    except MissingOcrDependencyError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(json.dumps({
        "ok": True,
        "out_roster": str(args.out_roster),
        "out_report": str(out_report),
        "occupied_cards": report["occupied_cards"],
        "auto_parsed_count": report["auto_parsed_count"],
        "needs_review_count": report["needs_review_count"],
        "auto_parse_rate": report["auto_parse_rate"],
        "ocr_backend": report["ocr_backend"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
