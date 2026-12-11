#!/usr/bin/env python3
"""《第七史诗》1280x720 原生「批量强化」确定性逐阶段状态机（5 重硬代码安全门禁，Fail-Closed）。"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import struct
import sys
import tempfile
import time
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Protocol

logger = logging.getLogger(__name__)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import e7_fast_driver as fd
import gear_eval as ge

try:
    import cv2  # type: ignore
except ImportError:
    cv2 = None  # type: ignore

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

STAGES: tuple[int, ...] = (3, 6, 9, 12, 15)
MIN_ICON_SCORE_FLOOR: float = 0.85
MIN_ICON_MARGIN_FLOOR: float = 0.15
MAX_GREAT_SUCCESS_OVERFLOW: int = 3
DEFAULT_POST_SETTLE_WAIT_S: float = 1.5
AUDIT_SCHEMA_VERSION: str = "1.0"

# 1280x720 国际服简体中文原生「批量强化」实机标定坐标（严禁包含出售/萃取坐标）
BATCH_COORDS: dict[str, Any] = {
    "stage_buttons": {
        3: (106, 673),
        6: (302, 673),
        9: (500, 673),
        12: (696, 673),
        15: (893, 673),
    },
    "enhance_btn": (1208, 665),
    "refund_popup_close": (641, 529),
    "select_all_toggle": (735, 96),
    "arrange_btn": (922, 96),
}

# 1280x720 批量强化页 4x4 卡片网格几何（实机帧精确标定：dx=244, dy=129, 卡片 238x123）
BATCH_GRID: dict[str, Any] = {
    "cols": 4,
    "rows": 4,
    "max_slots": 16,
    "col_left": (15, 259, 503, 747),
    "col_right": (253, 497, 741, 985),
    "dx": 244,
    "card_width": 238,
    "row_top": (128, 257, 386, 515),
    "row_bottom": (251, 380, 509, 638),
    "dy": 129,
    "card_height": 123,
    "score_x": (61, 305, 549, 793),
    "sub_y_rel": (44, 66, 87, 109),
    "icon_x_offset_from_score": (50, 90),
    "icon_y_half_height": 10,
    # 实机 16/16 行标定：图标右缘恒 <= col_left+115，数字左缘恒 >= col_left+119；
    # col_left+117 起裁剪彻底避开 17x17 图标，杜绝 OCR 粘连出 '>12'/'深8%' 等噪声前缀
    "value_x_rel": (117, 237),
    "enhance_badge_rel": (58, 3, 95, 26),
    "score_roi_rel": (20, 90, 74, 120),
    "main_roi_rel": (95, 7, 196, 34),
    # 卡片勾选/取消勾选安全热区（装备缩略图中心，距右上角锁按钮 >165px，绝不误触加锁）
    "toggle_rel": (46, 60),
    # 右上角白色锁按钮禁触区域（相对卡片左上角）
    "lock_btn_rel": (197, 6, 235, 35),
    # 经验溢出返还弹窗标题/关闭区域
    "refund_popup_roi": (440, 180, 840, 560),
}

_SUBSTAT_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*([%％])?"
    r"(?:"
    r"\s*[（(]\s*\+\s*(\d+(?:\.\d+)?)\s*([%％])?\s*[）)]"
    r"\s*[（(]\s*(\d+)\s*[）)]"
    r"|\s*[（(]\s*(new)\s*[）)]"
    r")?\s*$",
    re.IGNORECASE,
)
_ENHANCE_RE = re.compile(r"^\s*[+＋tT十]?\s*(\d{1,2})\s*$")
_BADGE_HINT_RE = re.compile(r"[+＋tT十\d]")
_SCORE_RE = re.compile(r"(\d+(?:\.\d+)?)")

_RANK_ALIASES = {
    "红": "Epic",
    "传说": "Epic",
    "epic": "Epic",
    "紫": "Heroic",
    "英雄": "Heroic",
    "heroic": "Heroic",
}
_REJECTED_RARE_TOKENS = frozenset({"rare", "蓝", "蓝装", "稀有"})
_GEAR_ALIASES = {
    **{v: k for k, v in ge.GEAR_ZH.items()},
    "铠甲": "Armor",
}
_SET_ALIASES = {
    **{v: k for k, v in ge.SET_ZH.items()},
    "破灭套": "DestructionSet",
    "破灭套装": "DestructionSet",
    "贯通套": "PenetrationSet",
    "保护套": "ProtectionSet",
    "逆袭套": "ReversalSet",
    "回击套": "RiposteSet",
    "速度套装": "SpeedSet",
    "暴击套装": "CriticalSet",
    "攻击套装": "AttackSet",
    "生命值套装": "HealthSet",
    "防御套装": "DefenseSet",
    "命中套装": "HitSet",
    "抵抗套装": "ResistSet",
    "吸血套装": "LifestealSet",
    "反击套装": "CounterSet",
    "免疫套装": "ImmunitySet",
    "愤怒套装": "RageSet",
    "穿透套装": "PenetrationSet",
    "复仇套装": "RevengeSet",
    "伤口套装": "InjurySet",
    "守护套装": "ProtectionSet",
    "激流套装": "TorrentSet",
}
_STAT_ALIASES = {
    "攻击%": "AttackPercent",
    "攻%": "AttackPercent",
    "生命%": "HealthPercent",
    "血%": "HealthPercent",
    "防御%": "DefensePercent",
    "防%": "DefensePercent",
    "固定攻": "Attack",
    "固攻": "Attack",
    "攻击力": "Attack",
    "固定血": "Health",
    "固血": "Health",
    "生命值": "Health",
    "固定防": "Defense",
    "固防": "Defense",
    "防御力": "Defense",
    "速度": "Speed",
    "速": "Speed",
    "暴击率%": "CriticalHitChancePercent",
    "暴击率": "CriticalHitChancePercent",
    "暴击%": "CriticalHitChancePercent",
    "暴击伤害%": "CriticalHitDamagePercent",
    "暴击伤害": "CriticalHitDamagePercent",
    "爆伤%": "CriticalHitDamagePercent",
    "效果命中%": "EffectivenessPercent",
    "效果命中": "EffectivenessPercent",
    "命中%": "EffectivenessPercent",
    "效果抗性%": "EffectResistancePercent",
    "效果抗性": "EffectResistancePercent",
    "抗性%": "EffectResistancePercent",
}


class BatchEnhanceSafetyError(RuntimeError):
    """批量强化安全门禁 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def get_slot_geometry(slot: int) -> dict[str, Any]:
    """返回批量强化页第 slot (0..15) 张卡的 1280x720 精确坐标与 ROI。"""
    if not isinstance(slot, int) or isinstance(slot, bool) or not (0 <= slot < BATCH_GRID["max_slots"]):
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"槽位索引越界: {slot}（仅支持 0..15）")
    row = slot // BATCH_GRID["cols"]
    col = slot % BATCH_GRID["cols"]
    xl = BATCH_GRID["col_left"][col]
    xr = BATCH_GRID["col_right"][col]
    yt = BATCH_GRID["row_top"][row]
    yb = BATCH_GRID["row_bottom"][row]
    sx = BATCH_GRID["score_x"][col]
    ix0, ix1 = BATCH_GRID["icon_x_offset_from_score"]
    iy_half = BATCH_GRID["icon_y_half_height"]
    vx0, vx1 = BATCH_GRID["value_x_rel"]
    tx, ty = BATCH_GRID["toggle_rel"]
    lx0, ly0, lx1, ly1 = BATCH_GRID["lock_btn_rel"]
    ex0, ey0, ex1, ey1 = BATCH_GRID["enhance_badge_rel"]
    scx0, scy0, scx1, scy1 = BATCH_GRID["score_roi_rel"]
    mx0, my0, mx1, my1 = BATCH_GRID["main_roi_rel"]
    sub_ys = tuple(yt + dy for dy in BATCH_GRID["sub_y_rel"])
    sub_icon_rois = tuple((sx + ix0, sy - iy_half, sx + ix1, sy + iy_half + 1) for sy in sub_ys)
    sub_text_rois = tuple((xl + vx0, sy - iy_half, xl + vx1, sy + iy_half + 1) for sy in sub_ys)
    return {
        "slot": slot,
        "row": row,
        "col": col,
        "bbox": (xl, yt, xr, yb),
        "score_x": sx,
        "sub_ys": sub_ys,
        "toggle_xy": (xl + tx, yt + ty),
        "lock_btn_bbox": (xl + lx0, yt + ly0, xl + lx1, yt + ly1),
        "enhance_badge_roi": (xl + ex0, yt + ey0, xl + ex1, yt + ey1),
        "score_roi": (xl + scx0, yt + scy0, xl + scx1, yt + scy1),
        "main_roi": (xl + mx0, yt + my0, xl + mx1, yt + my1),
        "sub_icon_rois": sub_icon_rois,
        "sub_text_rois": sub_text_rois,
    }


def decode_png_rgb(path: str) -> list[list[tuple[int, int, int]]]:
    """纯标准库 PNG RGB 解码（支持 8-bit 灰度/RGB/LA/RGBA 及全部 5 种行滤波）。"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"非有效 PNG 文件: {path}")
    pos, w, h, bit_d, ctype, idat = 8, 0, 0, 0, 0, bytearray()
    while pos + 8 <= len(raw):
        clen = struct.unpack("!I", raw[pos:pos + 4])[0]
        tag = raw[pos + 4:pos + 8]
        chunk = raw[pos + 8:pos + 8 + clen]
        pos += 12 + clen
        if tag == b"IHDR":
            w, h, bit_d, ctype = struct.unpack("!IIBB", chunk[:10])
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if bit_d != 8 or ctype not in (0, 2, 4, 6) or w <= 0 or h <= 0:
        raise ValueError(f"不支持的 PNG 格式 ({w}x{h}, depth={bit_d}, type={ctype}): {path}")
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    data = zlib.decompress(bytes(idat))
    stride = w * bpp
    prev = bytearray(stride)
    rows: list[list[tuple[int, int, int]]] = []
    idx = 0
    for _ in range(h):
        ftype = data[idx]
        cur = bytearray(data[idx + 1:idx + 1 + stride])
        idx += 1 + stride
        if ftype == 1:
            for x in range(bpp, stride):
                cur[x] = (cur[x] + cur[x - bpp]) & 0xFF
        elif ftype == 2:
            for x in range(stride):
                cur[x] = (cur[x] + prev[x]) & 0xFF
        elif ftype == 3:
            for x in range(stride):
                left = cur[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + ((left + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            for x in range(stride):
                a = cur[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + bf._paeth(a, prev[x], c)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"未知 PNG 行滤波类型 {ftype}: {path}")
        if ctype == 0:
            rows.append([(v, v, v) for v in cur])
        elif ctype == 4:
            rows.append([(cur[x], cur[x], cur[x]) for x in range(0, stride, 2)])
        else:
            rows.append([(cur[x], cur[x + 1], cur[x + 2]) for x in range(0, stride, bpp)])
        prev = cur
    return rows


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", crc)


def write_gray_png(path: str, gray_2d: list[list[int]]) -> str:
    """纯标准库写入 8-bit 灰度 PNG（供 2x 放大重扫 ROI 投喂本地 OCR）。"""
    h = len(gray_2d)
    w = len(gray_2d[0]) if h else 0
    if h <= 0 or w <= 0:
        raise ValueError("空灰度图无法写入 PNG")
    raw = bytearray()
    for row in gray_2d:
        raw.append(0)
        raw.extend(max(0, min(255, int(v))) for v in row)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 0, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png_bytes)
    return path


def preprocess_numeric_roi_2x(
    gray_roi: list[list[int]],
    *,
    scale: int = 2,
    pad: int = 12,
    bg_value: int = 0,
) -> list[list[int]]:
    """纯数字 ROI 的 2x 放大 + 灰阶对比度增强 + 四周留白预处理（专防个位数 OCR 漏读）。"""
    h = len(gray_roi)
    w = len(gray_roi[0]) if h else 0
    if h <= 0 or w <= 0:
        raise BatchEnhanceSafetyError("PARSE_ERROR", "待重扫纯数字 ROI 为空")
    if scale < 1 or pad < 0:
        raise ValueError(f"非法预处理参数: scale={scale}, pad={pad}")

    # 1) 灰阶对比度拉伸（压暗深色底噪、拉亮白/橙数字笔画）
    flat = [max(0, min(255, int(v))) for row in gray_roi for v in row]
    lo = min(flat)
    hi = max(flat)
    floor = max(lo, 28)
    span = max(1, hi - floor)
    if hi <= floor + 15:
        enhanced = [[max(0, min(255, int(v))) for v in row] for row in gray_roi]
    else:
        enhanced = [
            [
                0 if int(v) <= floor else min(255, int(round((int(v) - floor) * 255.0 / span)))
                for v in row
            ]
            for row in gray_roi
        ]

    # 2) scale x 双线性插值放大
    nh = h * scale
    nw = w * scale
    scaled: list[list[int]] = []
    for ny in range(nh):
        sy = (ny + 0.5) / scale - 0.5
        y0 = max(0, min(h - 1, int(sy)))
        y1 = min(h - 1, y0 + 1)
        wy = max(0.0, sy - y0)
        row_out: list[int] = []
        for nx in range(nw):
            sx = (nx + 0.5) / scale - 0.5
            x0 = max(0, min(w - 1, int(sx)))
            x1 = min(w - 1, x0 + 1)
            wx = max(0.0, sx - x0)
            v00 = enhanced[y0][x0]
            v01 = enhanced[y0][x1]
            v10 = enhanced[y1][x0]
            v11 = enhanced[y1][x1]
            top = v00 * (1.0 - wx) + v01 * wx
            bot = v10 * (1.0 - wx) + v11 * wx
            val = int(round(top * (1.0 - wy) + bot * wy))
            row_out.append(max(0, min(255, val)))
        scaled.append(row_out)

    # 3) 四周均匀留白（避免 OCR 检测框裁切首尾个位数字）
    if pad == 0:
        return scaled
    fill = max(0, min(255, int(bg_value)))
    full_w = nw + 2 * pad
    top_bot = [[fill] * full_w for _ in range(pad)]
    mid = [([fill] * pad) + row + ([fill] * pad) for row in scaled]
    return top_bot + mid + [list(r) for r in top_bot]


class CpuOcrEngine:
    """单进程惰性单例 CPU OCR 引擎包装器（绝不每阶段起子进程，绝不抢占 GPU 显存）。"""

    def __init__(self, backend_name: str, runner: Callable[[str], str]) -> None:
        self.backend_name = backend_name
        self._runner = runner
        self.call_count = 0

    def recognize_path(self, image_path: str) -> str:
        self.call_count += 1
        return str(self._runner(image_path) or "").strip()

    def recognize_gray_roi(self, gray_2d: list[list[int]], work_dir: str = "") -> str:
        base_dir = work_dir or tempfile.gettempdir()
        os.makedirs(base_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix="e7_roi_", suffix=".png", dir=base_dir)
        os.close(fd)
        try:
            write_gray_png(tmp_path, gray_2d)
            return self.recognize_path(tmp_path)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


_SHARED_CPU_OCR: CpuOcrEngine | None = None
_SHARED_CPU_OCR_INIT_COUNT: int = 0


def _extract_pponnxcr_text(raw: Any, *, min_score: float = 0.5) -> str:
    """统一解析 pponnxcr detect_and_ocr / ocr_single_line 各类返回格式（对象、字典、二元组）。"""
    if raw is None:
        return ""
    if (
        isinstance(raw, (tuple, list))
        and len(raw) == 2
        and isinstance(raw[0], str)
        and isinstance(raw[1], (int, float))
    ):
        txt = raw[0].strip()
        return txt if txt and float(raw[1]) >= min_score else ""
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    parts: list[str] = []
    for item in items:
        txt = ""
        score = 1.0
        if isinstance(item, dict):
            raw_txt = item.get("text") if "text" in item else item.get("ocr_text", "")
            txt = str(raw_txt or "").strip()
            score = float(item.get("score", 1.0))
        elif isinstance(item, (tuple, list)) and len(item) >= 2 and isinstance(item[0], str):
            txt = item[0].strip()
            if isinstance(item[1], (int, float)):
                score = float(item[1])
        elif hasattr(item, "ocr_text") or hasattr(item, "text"):
            raw_txt = getattr(item, "ocr_text", None)
            if raw_txt is None:
                raw_txt = getattr(item, "text", "")
            txt = str(raw_txt or "").strip()
            score = float(getattr(item, "score", 1.0))
        elif isinstance(item, str):
            txt = item.strip()
        if txt and score >= min_score:
            parts.append(txt)
    return " ".join(parts)


def _ensure_pponnxcr_cpu_only(engine: Any) -> None:
    """确保 pponnxcr 子推理会话仅使用 CPUExecutionProvider，绝不占用 GPU 显存。"""
    for attr in ("text_detector", "text_recognizer", "text_classifier"):
        comp = getattr(engine, attr, None)
        if comp is None:
            continue
        pred = getattr(comp, "predictor", None) or getattr(comp, "session", None)
        if pred is None or not hasattr(pred, "get_providers"):
            continue
        providers = list(pred.get_providers())
        if providers != ["CPUExecutionProvider"] and hasattr(pred, "set_providers"):
            pred.set_providers(["CPUExecutionProvider"])


def _load_bgr_array(path: str) -> Any:
    """将本地 PNG 读入为 3 通道 BGR numpy 数组（兼容 Windows Unicode 路径与灰度 PNG）。"""
    import numpy as np  # type: ignore

    try:
        import cv2  # type: ignore

        buf = np.fromfile(path, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is not None:
            return img
    except ImportError:
        pass
    rgb_rows = decode_png_rgb(path)
    arr = np.array(rgb_rows, dtype=np.uint8)
    return arr[:, :, ::-1].copy()


def _build_default_cpu_ocr() -> CpuOcrEngine:
    """惰性构建纯 CPU 本地 OCR（优先 pponnxcr CPU，其次 RapidOCR CPU / PaddleOCR CPU）。"""
    try:
        import pponnxcr  # type: ignore

        engine = pponnxcr.TextSystem("zhs")
        _ensure_pponnxcr_cpu_only(engine)

        def _run_pponnxcr(path: str) -> str:
            img = _load_bgr_array(path)
            if hasattr(engine, "detect_and_ocr"):
                text = _extract_pponnxcr_text(engine.detect_and_ocr(img))
                if text:
                    return text
            if hasattr(engine, "ocr_single_line"):
                return _extract_pponnxcr_text(engine.ocr_single_line(img))
            return ""

        return CpuOcrEngine("pponnxcr-cpu", _run_pponnxcr)
    except ImportError:
        pass

    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        try:
            engine = RapidOCR(det_use_cuda=False, cls_use_cuda=False, rec_use_cuda=False)
        except TypeError:
            engine = RapidOCR()

        def _run_rapid(path: str) -> str:
            res, _ = engine(path)
            if not res:
                return ""
            return " ".join(str(item[1]).strip() for item in res if len(item) >= 2 and str(item[1]).strip())

        return CpuOcrEngine("rapidocr-cpu", _run_rapid)
    except ImportError:
        pass

    try:
        from paddleocr import PaddleOCR  # type: ignore

        engine = PaddleOCR(use_angle_cls=False, lang="ch", use_gpu=False, show_log=False)

        def _run_paddle(path: str) -> str:
            res = engine.ocr(path, cls=False)
            parts: list[str] = []
            for block in res or ():
                for line in block or ():
                    if len(line) >= 2 and line[1] and str(line[1][0]).strip():
                        parts.append(str(line[1][0]).strip())
            return " ".join(parts)

        return CpuOcrEngine("paddleocr-cpu", _run_paddle)
    except ImportError:
        pass

    raise BatchEnhanceSafetyError(
        "ENVIRONMENT_ERROR",
        "未检测到可用本地 CPU OCR 后端（pponnxcr / rapidocr_onnxruntime / paddleocr），请安装或注入 ocr_fn",
    )


def get_shared_cpu_ocr(factory: Callable[[], CpuOcrEngine] | None = None) -> CpuOcrEngine:
    """获取单进程全局复用的惰性 CPU OCR 单例（全会话仅初始化一次）。"""
    global _SHARED_CPU_OCR, _SHARED_CPU_OCR_INIT_COUNT
    if _SHARED_CPU_OCR is None:
        _SHARED_CPU_OCR = factory() if factory is not None else _build_default_cpu_ocr()
        _SHARED_CPU_OCR_INIT_COUNT += 1
    return _SHARED_CPU_OCR


def get_shared_cpu_ocr_init_count() -> int:
    """返回本进程 CPU OCR 单例累计初始化次数（供单测校验零重复冷启动）。"""
    return _SHARED_CPU_OCR_INIT_COUNT


def reset_shared_cpu_ocr() -> None:
    """重置进程内 CPU OCR 单例（仅用于单元测试隔离）。"""
    global _SHARED_CPU_OCR, _SHARED_CPU_OCR_INIT_COUNT
    _SHARED_CPU_OCR = None
    _SHARED_CPU_OCR_INIT_COUNT = 0


def _pixel_at(rgb_img: Any, x: int, y: int) -> tuple[int, int, int]:
    px = rgb_img[y][x]
    return int(px[0]), int(px[1]), int(px[2])


def _is_cyan_border_pixel(r: int, g: int, b: int) -> bool:
    """判定批量强化选中态的青蓝发光外框像素（高 B/G 且 G > R，严格排除紫白光效与绿/金/白/灰）。"""
    is_bright_core = b >= 180 and g >= 165 and b >= g and (b - r) >= 20 and (g - r) >= 15
    is_cyan_glow = b >= 80 and g >= 55 and b > g and (b - r) >= 45 and (g - r) >= 25
    return is_bright_core or is_cyan_glow


def _is_great_success_glow_pixel(r: int, g: int, b: int) -> bool:
    """判定强化大成功瞬间闪烁的亮紫白光效外框像素（高蓝高红高绿且非青蓝，显著区别于暗灰未选中）。"""
    return b >= 160 and r >= 90 and g >= 90 and (g - r) < 20


def _sample_card_border_bands(rgb_img: Any, slot: int) -> tuple[list[tuple[int, int, int]], ...]:
    """仅采卡片四条外边框 3px 窄带像素，严禁扫描卡片内部与左侧装备缩略图区。"""
    geo = get_slot_geometry(slot)
    xl, yt, xr, yb = geo["bbox"]
    h = len(rgb_img)
    w = len(rgb_img[0]) if h else 0
    if h <= yb or w <= xr:
        raise BatchEnhanceSafetyError(
            "ENVIRONMENT_ERROR",
            f"图像尺寸 {w}x{h} 小于槽位 {slot} 边界 ({xr},{yb})",
        )
    top_ys = tuple(y for y in (yt - 1, yt, yt + 1) if 0 <= y < h)
    bot_ys = tuple(y for y in (yb - 1, yb, yb + 1) if 0 <= y < h)
    lft_xs = tuple(x for x in (xl, xl + 1, xl + 2) if 0 <= x < w)
    rgt_xs = tuple(x for x in (xr, xr + 1, xr + 2) if 0 <= x < w)
    return (
        [_pixel_at(rgb_img, x, y) for y in top_ys for x in range(xl + 16, xr - 15, 2)],
        [_pixel_at(rgb_img, x, y) for y in bot_ys for x in range(xl + 16, xr - 15, 2)],
        [_pixel_at(rgb_img, x, y) for x in lft_xs for y in range(yt + 16, yb - 15, 2)],
        [_pixel_at(rgb_img, x, y) for x in rgt_xs for y in range(yt + 16, yb - 15, 2)],
    )


def get_card_border_state(rgb_img: Any, slot: int) -> str:
    """识别批量强化卡片外框三态：'selected'（青蓝选中）、'great_success_glow'（大成功紫白闪光）、
    'unselected'（真暗灰未选中）或 'ambiguous'（瞬态不确定，绝不误判为未选中）。"""
    edge_bands = _sample_card_border_bands(rgb_img, slot)
    cyan_edges = 0
    glow_edges = 0
    dark_edges = 0
    valid_edges = 0
    for samples in edge_bands:
        if not samples:
            continue
        valid_edges += 1
        n = len(samples)
        mean_r = sum(r for r, _, _ in samples) / n
        mean_g = sum(g for _, g, _ in samples) / n
        mean_b = sum(b for _, _, b in samples) / n
        cyan_ratio = sum(1 for r, g, b in samples if _is_cyan_border_pixel(r, g, b)) / n
        glow_ratio = sum(1 for r, g, b in samples if _is_great_success_glow_pixel(r, g, b)) / n
        if cyan_ratio >= 0.25 and (mean_b - mean_r) >= 12.0 and (mean_g - mean_r) >= 10.0:
            cyan_edges += 1
        if (mean_b >= 160.0 and mean_r >= 90.0 and (mean_g - mean_r) < 20.0) or glow_ratio >= 0.30:
            glow_edges += 1
        if max(mean_r, mean_g, mean_b) <= 75.0 and cyan_ratio < 0.10 and glow_ratio < 0.10:
            dark_edges += 1
    if cyan_edges >= 3:
        return "selected"
    if glow_edges >= 2:
        return "great_success_glow"
    if valid_edges == 4 and dark_edges == 4:
        return "unselected"
    return "ambiguous"


def is_card_selected(rgb_img: Any, slot: int) -> bool:
    """基于 1280x720 实机四条外边框窄带青蓝发光特征，判断卡片是否处于选中态。"""
    return get_card_border_state(rgb_img, slot) == "selected"


def is_card_unselected(rgb_img: Any, slot: int) -> bool:
    """仅当卡片四条外边框全部处于真暗灰中性区间（无青蓝框亦无大成功紫白光效）时返回 True。"""
    return get_card_border_state(rgb_img, slot) == "unselected"


def parse_substat_line(text: str) -> dict[str, Any]:
    """解析批量强化页单行副词条文本，如 '16 (+11) (3)'、'23% (+16%) (2)'、'8% (new)'、'7%'。"""
    raw = str(text or "").strip()
    m = _SUBSTAT_RE.match(raw)
    if not m:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"副词条数值文本格式无法解析: '{raw}'")
    val = float(m.group(1))
    pct_main = bool(m.group(2))
    delta_s = m.group(3)
    pct_delta = bool(m.group(4))
    extra_s = m.group(5)
    is_new_tag = bool(m.group(6))
    if val <= 0:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"副词条数值必须为正数: '{raw}'")
    if is_new_tag:
        return {
            "value": val,
            "is_percent": pct_main,
            "delta": None,
            "extra_rolls": 0,
            "rolls": 1,
        }
    if delta_s is None:
        return {
            "value": val,
            "is_percent": pct_main,
            "delta": 0.0,
            "extra_rolls": 0,
            "rolls": 1,
        }
    delta = float(delta_s)
    extra_rolls = int(extra_s)
    if pct_main != pct_delta:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"副词条数值与增量百分号不一致: '{raw}'")
    if delta < 0 or delta >= val:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"副词条增量异常 (delta={delta}, value={val}): '{raw}'")
    if extra_rolls < 1 or extra_rolls > 5:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"副词条跳数越界 ({extra_rolls}): '{raw}'")
    if delta <= 0:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"跳数>0但增量为0: '{raw}'")
    return {
        "value": val,
        "is_percent": pct_main,
        "delta": delta,
        "extra_rolls": extra_rolls,
        "rolls": 1 + extra_rolls,
    }


def parse_enhance_level(text: str) -> int:
    """解析卡片强化等级徽章文本（'+0'..'+15'，兼容 [+＋tT十] 形近前缀或 'MAX'/'最大强化'）。"""
    raw = str(text or "").strip()
    if raw.upper() in ("MAX", "最大强化"):
        return 15
    m = _ENHANCE_RE.match(raw)
    if not m:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"无法解析卡片强化等级: '{raw}'")
    lv = int(m.group(1))
    if not (0 <= lv <= 15):
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"卡片强化等级越界: +{lv}")
    return lv


def parse_official_score(text: str) -> float:
    """解析卡片左下官方装备分数（ES）。"""
    raw = str(text or "").strip()
    m = _SCORE_RE.search(raw)
    if not m:
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"无法解析官方 ES 分数: '{raw}'")
    sc = float(m.group(1))
    if not (0.0 < sc <= 200.0):
        raise BatchEnhanceSafetyError("PARSE_ERROR", f"官方 ES 分数越界: {sc}")
    return sc


def _normalize_rank(raw: str) -> str:
    s = str(raw or "").strip()
    if s in ("Epic", "Heroic"):
        return s
    if s.lower() in _REJECTED_RARE_TOKENS:
        raise BatchEnhanceSafetyError(
            "REGISTRY_CONFLICT",
            f"批量强化明确拒收蓝装 (Rare): '{raw}'（仅支持红装 Epic / 紫装 Heroic）",
        )
    out = _RANK_ALIASES.get(s) or _RANK_ALIASES.get(s.lower())
    if not out:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"不支持的装备品质: '{raw}'")
    return out


def _validate_icon_thresholds(min_icon_score: float, min_icon_margin: float) -> tuple[float, float]:
    """硬锁图标模板匹配安全阈值下限，严禁任何调用方静默放宽。"""
    if isinstance(min_icon_score, bool) or isinstance(min_icon_margin, bool):
        raise BatchEnhanceSafetyError("ICON_THRESHOLD_VIOLATION", "图标匹配阈值必须为数值，禁止布尔值")
    try:
        score = float(min_icon_score)
        margin = float(min_icon_margin)
    except (TypeError, ValueError) as exc:
        raise BatchEnhanceSafetyError("ICON_THRESHOLD_VIOLATION", f"非法图标匹配阈值: {exc}") from exc
    if not math.isfinite(score) or score < MIN_ICON_SCORE_FLOOR:
        raise BatchEnhanceSafetyError(
            "ICON_THRESHOLD_VIOLATION",
            f"禁止放宽图标匹配分数下限: min_icon_score={score} < {MIN_ICON_SCORE_FLOOR}",
            {"min_icon_score": score, "floor": MIN_ICON_SCORE_FLOOR},
        )
    if not math.isfinite(margin) or margin < MIN_ICON_MARGIN_FLOOR:
        raise BatchEnhanceSafetyError(
            "ICON_THRESHOLD_VIOLATION",
            f"禁止放宽图标匹配间隔下限: min_icon_margin={margin} < {MIN_ICON_MARGIN_FLOOR}",
            {"min_icon_margin": margin, "floor": MIN_ICON_MARGIN_FLOOR},
        )
    return score, margin


def _normalize_gear(raw: str) -> str:
    s = str(raw or "").strip()
    if s in ge.GEAR_ZH:
        return s
    out = _GEAR_ALIASES.get(s)
    if not out:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"不支持的装备部位: '{raw}'")
    return out


def _normalize_set(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", "登记项缺少套装名 set")
    return _SET_ALIASES.get(s, s)


def _normalize_stat_type(raw: str) -> str:
    s = str(raw or "").strip()
    if s in ge.STAT_ZH:
        return s
    out = _STAT_ALIASES.get(s)
    if not out:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"不支持的属性类型: '{raw}'")
    return out


def normalize_registry_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """标准化单张入池装备登记元数据并严格校验必填字段。"""
    if not isinstance(entry, dict):
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", "登记项必须为对象")
    slot = entry.get("slot")
    get_slot_geometry(slot)
    level = int(entry.get("level", 85))
    if level <= 0 or level > 95:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"槽位 {slot} 等级越界: {level}")
    rank = _normalize_rank(str(entry.get("rank", "")))
    gear = _normalize_gear(str(entry.get("gear", "")))
    set_name = _normalize_set(str(entry.get("set", "")))
    main_raw = entry.get("main")
    if isinstance(main_raw, dict):
        main_type = _normalize_stat_type(str(main_raw.get("type", "")))
        main_val = float(main_raw.get("value", 0) or 0)
    else:
        main_type = _normalize_stat_type(str(main_raw or ""))
        main_val = 0.0
    enhance = int(entry.get("enhance", 0))
    if not (0 <= enhance <= 15):
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"槽位 {slot} 初始强化等级越界: +{enhance}")
    norm_subs: list[dict[str, Any]] | None = None
    if "substats" in entry and entry["substats"] is not None:
        norm_subs = []
        for s in entry["substats"]:
            st = _normalize_stat_type(str(s.get("type", "")))
            sv = float(s.get("value", 0) or 0)
            sr = int(s.get("rolls", 1) or 1)
            if sv <= 0 or sr < 1 or sr > 6:
                raise BatchEnhanceSafetyError(
                    "REGISTRY_CONFLICT",
                    f"槽位 {slot} 初始副词条非法: {s}",
                )
            norm_subs.append({"type": st, "value": sv, "rolls": sr})
        if rank == "Epic" and len(norm_subs) != 4:
            raise BatchEnhanceSafetyError(
                "REGISTRY_CONFLICT",
                f"槽位 {slot} 红装初始副词条数必须为 4，实际 {len(norm_subs)}",
            )
    return {
        "slot": slot,
        "id": str(entry.get("id", f"slot-{slot}")),
        "name": str(entry.get("name", f"槽位{slot}")),
        "set": set_name,
        "gear": gear,
        "level": level,
        "rank": rank,
        "enhance": enhance,
        "main": {"type": main_type, "value": main_val},
        "locked": bool(entry.get("locked", False)),
        "substats": norm_subs,
    }


def load_registry(path: str) -> list[dict[str, Any]]:
    """加载并校验批量强化入池登记表 JSON（支持数组或 {'cards': [...]}）。"""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    cards = raw.get("cards") if isinstance(raw, dict) else raw
    if not isinstance(cards, list) or not cards:
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", "登记表不能为空，须提供至少 1 张卡片元数据")
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for item in cards:
        norm = normalize_registry_entry(item)
        if norm["slot"] in seen:
            raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"登记表存在重复槽位: {norm['slot']}")
        seen.add(norm["slot"])
        out.append(norm)
    out.sort(key=lambda c: c["slot"])
    return out


class BatchEnhanceDriver(Protocol):
    """批量强化屏幕交互与读屏驱动协议（实机 ADB 与单测 Fake 共用同一契约）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ...

    def has_refund_popup(self) -> bool:
        ...

    def read_card_selected(self, slot: int, *, refresh: bool = True) -> bool:
        ...

    def read_card(self, slot: int) -> dict[str, Any]:
        ...

    def rescan_substat_row_2x(self, slot: int, row_index: int) -> str:
        ...


def _crop_2d(img: Any, roi: tuple[int, int, int, int]) -> list[list[Any]]:
    x0, y0, x1, y1 = roi
    if np is not None and isinstance(img, np.ndarray):
        return img[y0:y1, x0:x1].tolist()
    return [row[x0:x1] for row in img[y0:y1]]


class AdbBatchEnhanceDriver:
    """基于公共高速驱动 e7_fast_driver 的真实批量强化驱动（11ms 内存抓帧 + 持久 adb + 统一 OCR）。

    特性：
    1) 单帧多卡批读：refresh_frame() 抓 1 帧并缓存 BGR/RGB/灰度，同帧内完成全批卡片读数与图标匹配；
    2) 持久 adb shell 管道替代单次 adb 进程启动；
    3) 复用 e7_fast_driver 分级 CPU OCR 句柄，纯数字 ROI（避开左侧 17x17 图标）2x 留白单行重扫兜底。
    """

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
        ocr_roi_fn: Callable[[list[list[int]]], str] | None = None,
        popup_ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
        ocr_factory: Callable[[], CpuOcrEngine] | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
        capturer: fd.FastScreenCapture | None = None,
        shell: fd.PersistentAdbShell | None = None,
    ) -> None:
        self.adb = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
        self.serial = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
        self.nemu_folder = fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self._ocr_fn = ocr_fn
        self._ocr_roi_fn = ocr_roi_fn
        self._popup_ocr_fn = popup_ocr_fn or ocr_fn
        self._ocr_factory = ocr_factory
        self._fast_ocr = ocr_engine
        self._capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="batch_enh_fallback.png",
        )
        self._shell: fd.PersistentAdbShell | None = shell
        self._frame_path = ""
        self._bgr_cache: Any = None
        self._rgb_cache: Any = None
        self._gray_cache: Any = None
        self._frame_seq = 0
        self.capture_count = 0

    def _get_shell(self) -> fd.PersistentAdbShell:
        if self._shell is None:
            self._shell = fd.PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def _get_fast_ocr(self) -> fd.FastOcrEngine:
        if self._fast_ocr is None:
            self._fast_ocr = fd.get_shared_fast_ocr()
        return self._fast_ocr

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None

    def __enter__(self) -> AdbBatchEnhanceDriver:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def verify_environment(self) -> None:
        if not self.serial:
            raise BatchEnhanceSafetyError(
                "ENVIRONMENT_ERROR",
                "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）",
            )
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise BatchEnhanceSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise BatchEnhanceSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        self._frame_seq += 1
        self.capture_count += 1
        shot = os.path.join(self.out_dir, f"batch_enh_{self._frame_seq:04d}.png")
        use_legacy_hook = ac.capture_screen is not ac._ORIG_CAPTURE_SCREEN
        if not use_legacy_hook:
            bgr = self._capturer.snap(save_fallback_path=shot)
            if bgr is not None:
                w, h = fd.frame_size(bgr)
                if (w, h) != ac.EXPECTED_RESOLUTION:
                    raise BatchEnhanceSafetyError(
                        "ENVIRONMENT_ERROR",
                        f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止",
                        {"width": w, "height": h, "path": self._capturer.last_path},
                    )
                self._bgr_cache = bgr
                if np is not None and isinstance(bgr, np.ndarray):
                    self._rgb_cache = bgr[:, :, ::-1]
                    if cv2 is not None:
                        self._gray_cache = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    else:
                        self._gray_cache = (
                            0.114 * bgr[:, :, 0] + 0.587 * bgr[:, :, 1] + 0.299 * bgr[:, :, 2]
                        ).round().astype(np.uint8)
                else:
                    self._rgb_cache = [[(px[2], px[1], px[0]) for px in row] for row in bgr]
                    self._gray_cache = [
                        [int(round(0.299 * px[2] + 0.587 * px[1] + 0.114 * px[0])) for px in row]
                        for row in bgr
                    ]
                self._frame_path = self._capturer.last_path or f"nemu_ram_{self._frame_seq:04d}"
                return self._frame_path
            shot_path = self._capturer.last_path
        else:
            os.makedirs(self.out_dir, exist_ok=True)
            shot_path, _ = ac.capture_screen(self.adb, self.serial, shot)

        rgb = decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise BatchEnhanceSafetyError(
                "ENVIRONMENT_ERROR",
                f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止",
                {"width": w, "height": h, "path": shot_path},
            )
        self._frame_path = shot_path
        self._bgr_cache = fd.load_bgr_from_file(shot_path)
        self._rgb_cache = rgb
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def _get_bgr_frame(self) -> Any:
        if self._bgr_cache is not None:
            return self._bgr_cache
        if self._frame_path and os.path.isfile(self._frame_path):
            loaded = fd.load_bgr_from_file(self._frame_path)
            if loaded is not None:
                self._bgr_cache = loaded
                return loaded
        return None

    def _ocr_badge_full(self, roi: tuple[int, int, int, int], *, scale: int = 2) -> str | None:
        """优先用带文本检测器的彩色 ocr_full(scale=2/3) 识别徽章剥离圆角外框；自定义 OCR 钩子或无环境时返回 None 回退。"""
        if self._ocr_fn is not None or self._ocr_roi_fn is not None or self._ocr_factory is not None:
            return None
        bgr = self._get_bgr_frame()
        if bgr is None:
            return None
        try:
            ocr = self._get_fast_ocr()
            ocr_full_fn = getattr(ocr, "ocr_full", None)
            if not callable(ocr_full_fn):
                return None
            return str(ocr_full_fn(bgr, roi, scale=scale) or "").strip()
        except (ImportError, RuntimeError):
            return None

    def _ocr_roi(self, roi: tuple[int, int, int, int]) -> str:
        assert self._gray_cache is not None
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._ocr_roi_fn is not None:
            return str(self._ocr_roi_fn(_crop_2d(self._gray_cache, roi)) or "").strip()
        if self._ocr_factory is not None:
            engine = get_shared_cpu_ocr(factory=self._ocr_factory)
            return engine.recognize_gray_roi(_crop_2d(self._gray_cache, roi), work_dir=self.out_dir)
        if self._bgr_cache is not None:
            try:
                ocr = self._get_fast_ocr()
                txt = ocr.ocr_line(self._bgr_cache, roi)
                if txt:
                    return txt
                return ocr.ocr_full(self._bgr_cache, roi)
            except (ImportError, RuntimeError):
                pass
        engine = get_shared_cpu_ocr()
        return engine.recognize_gray_roi(_crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def _ocr_gray_2d(self, gray_2d: list[list[int]]) -> str:
        if self._ocr_roi_fn is not None:
            return str(self._ocr_roi_fn(gray_2d) or "").strip()
        if self._ocr_fn is not None:
            os.makedirs(self.out_dir, exist_ok=True)
            fd_num, tmp_path = tempfile.mkstemp(prefix="e7_rescan2x_", suffix=".png", dir=self.out_dir)
            os.close(fd_num)
            try:
                write_gray_png(tmp_path, gray_2d)
                h = len(gray_2d)
                w = len(gray_2d[0]) if h else 0
                return str(self._ocr_fn(tmp_path, (0, 0, w, h)) or "").strip()
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        if self._ocr_factory is not None:
            engine = get_shared_cpu_ocr(factory=self._ocr_factory)
            return engine.recognize_gray_roi(gray_2d, work_dir=self.out_dir)
        if np is not None and (self._bgr_cache is not None or self._fast_ocr is not None):
            try:
                arr = np.asarray(gray_2d, dtype=np.uint8)
                bgr_crop = np.stack([arr, arr, arr], axis=-1)
                ocr = self._get_fast_ocr()
                txt = ocr.ocr_line(bgr_crop)
                if txt:
                    return txt
                return ocr.ocr_full(bgr_crop)
            except (ImportError, RuntimeError):
                pass
        engine = get_shared_cpu_ocr()
        return engine.recognize_gray_roi(gray_2d, work_dir=self.out_dir)

    def has_refund_popup(self) -> bool:
        if not self._frame_path or self._gray_cache is None:
            return False
        if self._popup_ocr_fn is not None:
            text = str(self._popup_ocr_fn(self._frame_path, BATCH_GRID["refund_popup_roi"]) or "")
        else:
            text = self._ocr_roi(BATCH_GRID["refund_popup_roi"])
        compact = re.sub(r"\s+", "", text)
        return ("获得奖励" in compact) or ("点击关闭" in compact)

    def read_card_selected(self, slot: int, *, refresh: bool = True) -> bool:
        if refresh or self._rgb_cache is None:
            self.refresh_frame()
        assert self._rgb_cache is not None
        return is_card_selected(self._rgb_cache, slot)

    def read_card_border_state(self, slot: int, *, refresh: bool = True) -> str:
        if refresh or self._rgb_cache is None:
            self.refresh_frame()
        assert self._rgb_cache is not None
        return get_card_border_state(self._rgb_cache, slot)

    def read_card_enhance_text(self, slot: int) -> str:
        """从当前已缓存单帧仅读取槽位强化等级徽章文本（优先彩色 ocr_full scale=2 剥离圆角外框）。"""
        if not self._frame_path or self._gray_cache is None:
            self.refresh_frame()
        geo = get_slot_geometry(slot)
        roi = geo["enhance_badge_roi"]
        full_txt = self._ocr_badge_full(roi, scale=2)
        if full_txt is not None:
            return full_txt
        return self._ocr_roi(roi)

    def read_card(self, slot: int) -> dict[str, Any]:
        """从当前已缓存单帧读取指定槽位卡片（不重复抓帧），并保留纯数字 ROI 避开 17x17 图标。"""
        if not self._frame_path or self._rgb_cache is None or self._gray_cache is None:
            self.refresh_frame()
        assert self._rgb_cache is not None and self._gray_cache is not None
        geo = get_slot_geometry(slot)
        badge_roi = geo["enhance_badge_roi"]
        full_enh = self._ocr_badge_full(badge_roi, scale=2)
        enh_text = full_enh if full_enh is not None else self._ocr_roi(badge_roi)
        score_text = self._ocr_roi(geo["score_roi"])
        sub_rows = []
        for idx, (icon_roi, text_roi) in enumerate(zip(geo["sub_icon_rois"], geo["sub_text_rois"])):
            txt = self._ocr_roi(text_roi)
            sub_rows.append({
                "row_index": idx,
                "icon_roi": _crop_2d(self._gray_cache, icon_roi),
                "text": txt,
            })
        return {
            "slot": slot,
            "selected": is_card_selected(self._rgb_cache, slot),
            "enhance_text": enh_text,
            "score_text": score_text,
            "sub_rows": sub_rows,
        }

    def rescan_enhance_badge_2x(self, slot: int) -> str:
        """从当前缓存帧重扫强化等级徽章（优先彩色 ocr_full scale=3 兜底，无环境或自定义 OCR 回退 2x 灰度留白）。"""
        if self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        geo = get_slot_geometry(slot)
        roi = geo["enhance_badge_roi"]
        full_txt = self._ocr_badge_full(roi, scale=3)
        if full_txt is not None:
            return full_txt
        raw_roi = _crop_2d(self._gray_cache, roi)
        upscaled = preprocess_numeric_roi_2x(raw_roi, scale=2, pad=12, bg_value=0)
        return self._ocr_gray_2d(upscaled)

    def rescan_substat_row_2x(self, slot: int, row_index: int) -> str:
        """从当前缓存帧裁剪单行纯数字 ROI，做 2x 放大 + 灰阶增强 + 四周留白后复用 CPU OCR 重扫 1 次。"""
        if self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        geo = get_slot_geometry(slot)
        if not (0 <= row_index < len(geo["sub_text_rois"])):
            raise BatchEnhanceSafetyError("PARSE_ERROR", f"重扫行索引越界: slot={slot}, row={row_index}")
        raw_roi = _crop_2d(self._gray_cache, geo["sub_text_rois"][row_index])
        upscaled = preprocess_numeric_roi_2x(raw_roi, scale=2, pad=12, bg_value=0)
        return self._ocr_gray_2d(upscaled)


@dataclass
class CardRuntimeState:
    meta: dict[str, Any]
    enhance: int
    substats: list[dict[str, Any]] = field(default_factory=list)
    official_score: float | None = None
    active: bool = True
    stopped_at_stage: int | None = None
    last_verdict: str = ""
    last_reason: str = ""
    evaluated_stage: int = -1
    history: list[dict[str, Any]] = field(default_factory=list)


class BatchEnhanceStateMachine:
    """完全确定性「批量强化」逐阶段状态机（强制 +3→+6→+9→+12→+15 单步推进与 5 重安全门禁）。"""

    def __init__(
        self,
        registry: list[dict[str, Any]],
        driver: BatchEnhanceDriver | None = None,
        *,
        stage: str = "mid_late",
        max_stage: int = 15,
        stop_on_yellow: bool = True,
        dry_run: bool = True,
        min_icon_score: float = MIN_ICON_SCORE_FLOOR,
        min_icon_margin: float = MIN_ICON_MARGIN_FLOOR,
        max_settle_polls: int = 20,
        poll_interval_s: float = 0.25,
        post_settle_wait_s: float | None = None,
        wave_label: str = "",
        audit_log: str = "",
        out_dir: str = "",
        templates: dict[str, Any] | None = None,
        rules: dict[str, Any] | None = None,
        profile: ge.AccountProfile | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_stage not in STAGES:
            raise BatchEnhanceSafetyError(
                "STAGE_TRANSITION_ERROR",
                f"非法目标阶段 max_stage={max_stage}（仅允许 {STAGES}）",
            )
        valid_score, valid_margin = _validate_icon_thresholds(min_icon_score, min_icon_margin)
        if not registry:
            raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", "入池登记表不能为空")
        seen: set[int] = set()
        self.states: dict[int, CardRuntimeState] = {}
        for entry in registry:
            norm = normalize_registry_entry(entry)
            slot = norm["slot"]
            if slot in seen:
                raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"登记表存在重复槽位: {slot}")
            seen.add(slot)
            self.states[slot] = CardRuntimeState(
                meta=norm,
                enhance=norm["enhance"],
                substats=list(norm["substats"] or []),
            )
        self.driver = driver
        self.stage = stage
        self.max_stage = max_stage
        self.stop_on_yellow = stop_on_yellow
        self.dry_run = dry_run
        self.min_icon_score = valid_score
        self.min_icon_margin = valid_margin
        self.max_settle_polls = max(1, int(max_settle_polls))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        if post_settle_wait_s is None:
            self.post_settle_wait_s = (
                0.0 if self.poll_interval_s == 0.0 else max(DEFAULT_POST_SETTLE_WAIT_S, self.poll_interval_s)
            )
        else:
            self.post_settle_wait_s = max(0.0, float(post_settle_wait_s))
        self.rules = rules if rules is not None else ge.load_gear_rules()
        self.profile = profile if profile is not None else ge.AccountProfile.for_stage(stage, rules=self.rules)
        self.templates = templates if templates is not None else bf.load_stat_icons()
        self.sleep_fn = sleep_fn
        self.audit_steps: list[dict[str, Any]] = []
        self.refund_popups_closed: int = 0
        self.rescans: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.wave_label: str = str(wave_label or "").strip()
        self.audit_log: str = str(audit_log or "").strip()
        self.out_dir: str = str(out_dir or "").strip()
        self.last_audit_files: tuple[str, str] | None = None
        self._run_started_mono: float | None = None
        self._last_executed_stage: int | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.5, label: str = "") -> None:
        """所有触控的唯一出口：dry_run=True 下硬熔断禁止任何点击泄漏。"""
        if self.dry_run:
            raise BatchEnhanceSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下禁止发送任何点击: xy={xy}, label={label}",
                {"xy": xy, "label": label},
            )
        assert self.driver is not None
        self.driver.tap(xy, wait_s=wait_s, label=label)

    def _is_stop_verdict(self, verdict: str) -> bool:
        if verdict.startswith("❌"):
            return True
        return self.stop_on_yellow and verdict.startswith("⚠️")

    def _expected_substat_count(self, rank: str, enh: int) -> int:
        if rank == "Epic":
            return 4
        if rank == "Heroic":
            return 4 if enh >= 12 else 3
        raise BatchEnhanceSafetyError("REGISTRY_CONFLICT", f"不支持的装备品质: '{rank}'")

    def _try_rescan_badge(
        self,
        slot: int,
        reason: str,
        *,
        record_on_empty: bool = True,
    ) -> str | None:
        """触发强化等级徽章 ROI 2x 放大留白重扫（单卡单次），无能力时返回 None。"""
        if self.driver is None:
            return None
        rescan_fn = getattr(self.driver, "rescan_enhance_badge_2x", None)
        if not callable(rescan_fn):
            return None
        rescanned = str(rescan_fn(slot) or "").strip()
        if rescanned or record_on_empty:
            self.rescans.append({
                "slot": slot,
                "row_index": -1,
                "target": "enhance_badge",
                "reason": reason,
                "result": rescanned,
            })
        return rescanned

    def _try_rescan_row(self, slot: int, row_index: int, reason: str) -> str | None:
        """触发单行纯数字 ROI 2x 放大留白重扫（单行至多 1 次），无能力时返回 None。"""
        if self.driver is None:
            return None
        rescan_fn = getattr(self.driver, "rescan_substat_row_2x", None)
        if not callable(rescan_fn):
            return None
        rescanned = str(rescan_fn(slot, row_index) or "").strip()
        self.rescans.append({
            "slot": slot,
            "row_index": row_index,
            "reason": reason,
            "result": rescanned,
        })
        return rescanned

    def _match_row_icon(self, slot: int, row_index: int, row: dict[str, Any]) -> tuple[str, float, float]:
        min_score, min_margin = _validate_icon_thresholds(self.min_icon_score, self.min_icon_margin)
        if "icon_roi" in row and row["icon_roi"] is not None:
            icon_base, sc, mg = bf.match_stat_icon(
                row["icon_roi"],
                self.templates,
                min_score=min_score,
                min_margin=min_margin,
            )
            return icon_base, sc, mg
        if "icon_base" in row:
            icon_base = str(row["icon_base"] or "UNKNOWN").strip()
            sc = float(row.get("icon_score", 1.0))
            mg = float(row.get("icon_margin", 1.0))
            if icon_base == "UNKNOWN" or sc < min_score or mg < min_margin:
                return "UNKNOWN", sc, mg
            return icon_base, sc, mg
        raise BatchEnhanceSafetyError(
            "ICON_RECOGNITION_FAILED",
            f"槽位 {slot} 第 {row_index + 1} 行缺少图标 ROI 或 icon_base",
            {"slot": slot, "row": row_index},
        )

    def _parse_observed_card(
        self,
        slot: int,
        obs: dict[str, Any],
        *,
        allow_rescan: bool = True,
        allow_empty_plus0: bool = False,
    ) -> dict[str, Any]:
        """门禁 2：图标模板匹配 + 数值/增量/跳数解析 + 空行/解析失败 2x 单行重扫兜底（失败 Fail-Closed）。"""
        st = self.states[slot]
        inferred_empty_plus0 = False
        if "enhance" in obs and obs["enhance"] is not None:
            enh = int(obs["enhance"])
            if not (0 <= enh <= 15):
                raise BatchEnhanceSafetyError("PARSE_ERROR", f"槽位 {slot} 强化等级越界: +{enh}")
        elif "enhance_text" in obs:
            raw_enh_text = str(obs["enhance_text"] or "").strip()
            is_badge_absent = (
                raw_enh_text.upper() not in ("MAX", "最大强化")
                and not _BADGE_HINT_RE.search(raw_enh_text)
            )
            if is_badge_absent:
                if allow_empty_plus0 and self._last_executed_stage is None and st.meta["enhance"] == 0:
                    enh = 0
                    inferred_empty_plus0 = True
                else:
                    retry_badge = self._try_rescan_badge(slot, "badge_absent") if allow_rescan else None
                    if retry_badge:
                        obs["enhance_text"] = retry_badge
                        enh = parse_enhance_level(retry_badge)
                    else:
                        raise BatchEnhanceSafetyError(
                            "PARSE_ERROR",
                            f"槽位 {slot} 强化等级徽章缺失/无效 ('{raw_enh_text}') 且不满足阶段 0 +0 豁免条件"
                            f"（allow_empty_plus0={allow_empty_plus0}, meta_enhance=+{st.meta['enhance']}）",
                            {
                                "slot": slot,
                                "raw_enhance_text": raw_enh_text,
                                "meta_enhance": st.meta["enhance"],
                            },
                        )
            else:
                try:
                    enh = parse_enhance_level(raw_enh_text)
                except BatchEnhanceSafetyError:
                    if allow_rescan:
                        retry_badge = self._try_rescan_badge(slot, "badge_parse_error")
                        if retry_badge:
                            obs["enhance_text"] = retry_badge
                            enh = parse_enhance_level(retry_badge)
                        else:
                            raise
                    else:
                        raise
        else:
            raise BatchEnhanceSafetyError("PARSE_ERROR", f"槽位 {slot} 缺少强化等级读数")

        official_score: float | None = None
        if obs.get("official_score") is not None:
            official_score = float(obs["official_score"])
        elif str(obs.get("score_text", "")).strip():
            official_score = parse_official_score(str(obs["score_text"]))

        sub_rows = obs.get("sub_rows")
        if not isinstance(sub_rows, list) or not sub_rows:
            raise BatchEnhanceSafetyError("PARSE_ERROR", f"槽位 {slot} 副词条读数为空")

        expected_min = self._expected_substat_count(st.meta["rank"], enh)
        parsed_subs: list[dict[str, Any]] = []
        seen_types: set[str] = set()
        rescanned_rows: set[int] = set()

        for idx, row in enumerate(sub_rows):
            row_index = int(row.get("row_index", idx))
            text = str(row.get("text", "")).strip()

            # 对预期必存在行（如红装 0..3、紫装 <+12 为 0..2 / >=+12 为 0..3），空文本先触发 2x 重扫
            if not text:
                if row_index >= expected_min:
                    continue
                if allow_rescan and row_index not in rescanned_rows:
                    rescanned_rows.add(row_index)
                    retry_txt = self._try_rescan_row(slot, row_index, "empty_text")
                    if retry_txt:
                        text = retry_txt
                        row["text"] = text
                if not text:
                    raise BatchEnhanceSafetyError(
                        "PARSE_ERROR",
                        f"槽位 {slot} 第 {row_index + 1} 行右侧数字区为空（2x 重扫后仍为空）",
                        {"slot": slot, "row": row_index},
                    )

            icon_base, sc, mg = self._match_row_icon(slot, row_index, row)
            if icon_base == "UNKNOWN":
                raise BatchEnhanceSafetyError(
                    "ICON_RECOGNITION_FAILED",
                    f"槽位 {slot} 第 {row_index + 1} 行属性图标识别为 UNKNOWN（score={sc}, margin={mg}）",
                    {"slot": slot, "row": row_index, "score": sc, "margin": mg},
                )

            try:
                parsed = parse_substat_line(text)
            except BatchEnhanceSafetyError:
                if allow_rescan and row_index not in rescanned_rows:
                    rescanned_rows.add(row_index)
                    retry_txt = self._try_rescan_row(slot, row_index, "parse_error")
                    if retry_txt:
                        text = retry_txt
                        row["text"] = text
                        parsed = parse_substat_line(text)
                    else:
                        raise
                else:
                    raise

            stat_type = bf.resolve_stat_type(icon_base, text)
            if stat_type == "UNKNOWN":
                raise BatchEnhanceSafetyError(
                    "ICON_RECOGNITION_FAILED",
                    f"槽位 {slot} 第 {row_index + 1} 行图标 '{icon_base}' 与文本 '{text}' 无法映射为合法属性",
                    {"slot": slot, "row": row_index, "icon_base": icon_base, "text": text},
                )
            if stat_type in seen_types:
                raise BatchEnhanceSafetyError(
                    "OCR_INVARIANT_VIOLATION",
                    f"槽位 {slot} 出现重复副词条类型: {stat_type}",
                    {"slot": slot, "stat_type": stat_type},
                )
            seen_types.add(stat_type)
            parsed_subs.append({
                "row_index": row_index,
                "type": stat_type,
                "value": parsed["value"],
                "rolls": parsed["rolls"],
                "delta": parsed["delta"],
                "extra_rolls": parsed["extra_rolls"],
                "icon_score": sc,
                "icon_margin": mg,
            })

        rank = st.meta["rank"]
        if rank == "Epic" and len(parsed_subs) != 4:
            raise BatchEnhanceSafetyError(
                "PARSE_ERROR",
                f"槽位 {slot} 红装识别到 {len(parsed_subs)} 条副词条（必须为 4 条）",
                {"slot": slot, "count": len(parsed_subs)},
            )
        if rank == "Heroic":
            if not (expected_min <= len(parsed_subs) <= 4):
                raise BatchEnhanceSafetyError(
                    "PARSE_ERROR",
                    f"槽位 {slot} 紫装 +{enh} 识别到 {len(parsed_subs)} 条副词条（异常）",
                    {"slot": slot, "enhance": enh, "count": len(parsed_subs)},
                )
        if inferred_empty_plus0:
            expected_plus0 = self._expected_substat_count(rank, 0)
            if len(parsed_subs) != expected_plus0:
                raise BatchEnhanceSafetyError(
                    "PARSE_ERROR",
                    f"槽位 {slot} 阶段 0 空徽章判定 +0 失败：{rank} 需 {expected_plus0} 条副词条，"
                    f"实读 {len(parsed_subs)} 条",
                    {"slot": slot, "rank": rank, "count": len(parsed_subs)},
                )
            for sub in parsed_subs:
                delta_val = sub.get("delta")
                if sub.get("extra_rolls", 0) != 0 or (delta_val is not None and float(delta_val) != 0.0):
                    raise BatchEnhanceSafetyError(
                        "PARSE_ERROR",
                        f"槽位 {slot} 徽章为空但副词条 {sub['type']} 含强化跳数/增量"
                        f"（extra_rolls={sub.get('extra_rolls')}, delta={delta_val}），与 +0 矛盾",
                        {
                            "slot": slot,
                            "stat_type": sub["type"],
                            "extra_rolls": sub.get("extra_rolls"),
                            "delta": delta_val,
                        },
                    )
        if st.meta["main"]["type"] in seen_types:
            raise BatchEnhanceSafetyError(
                "REGISTRY_CONFLICT",
                f"槽位 {slot} 副词条包含与登记主属性相同的词条 {st.meta['main']['type']}（与初始元数据冲突）",
                {"slot": slot, "main_type": st.meta["main"]["type"]},
            )
        if st.meta.get("substats") and enh == st.meta["enhance"] and not st.history:
            reg_types = {s["type"] for s in st.meta["substats"]}
            if reg_types != seen_types:
                raise BatchEnhanceSafetyError(
                    "REGISTRY_CONFLICT",
                    f"槽位 {slot} 初始实屏词条 {sorted(seen_types)} 与登记元数据 {sorted(reg_types)} 冲突",
                    {"slot": slot},
                )
        return {
            "slot": slot,
            "selected": bool(obs.get("selected", False)),
            "enhance": enh,
            "official_score": official_score,
            "substats": parsed_subs,
            "_raw_obs": obs,
        }

    def _check_transition_errors(
        self,
        st: CardRuntimeState,
        cur_enh: int,
        cur_subs: list[dict[str, Any]],
    ) -> list[str]:
        if not st.substats:
            return []
        ok, errs = ge.validate_enhance_ocr_transition(
            st.substats,
            cur_subs,
            rank=st.meta["rank"],
            before_enhance=st.enhance,
            after_enhance=cur_enh,
        )
        all_errs = list(errs) if not ok else []
        cur_rolls = {s["type"]: int(s.get("rolls", 1)) for s in cur_subs}
        for prev in st.substats:
            ptype = prev["type"]
            prolls = int(prev.get("rolls", 1))
            if cur_rolls.get(ptype, 0) < prolls:
                all_errs.append(f"词条跳数倒退: {ptype} ({prolls} -> {cur_rolls.get(ptype, 0)})")
        expected_roll_gain = (cur_enh // 3) - (st.enhance // 3)
        if cur_enh > st.enhance and expected_roll_gain >= 0:
            prev_total = sum(int(s.get("rolls", 1)) for s in st.substats)
            cur_total = sum(int(s.get("rolls", 1)) for s in cur_subs)
            if cur_total - prev_total != expected_roll_gain:
                all_errs.append(
                    f"里程碑跳数增量不匹配: +{st.enhance}->+{cur_enh} "
                    f"预期 +{expected_roll_gain} 跳，实读 +{cur_total - prev_total} 跳"
                )
        return all_errs

    def _validate_transition_with_rescan(
        self,
        st: CardRuntimeState,
        parsed: dict[str, Any],
        *,
        allow_empty_plus0: bool = False,
    ) -> dict[str, Any]:
        """门禁 3：跨阶段词条守恒/单调不减校验；违例时对异常行做 1 次 2x 放大留白重扫，仍违例 Fail-Closed。"""
        errs = self._check_transition_errors(st, parsed["enhance"], parsed["substats"])
        if not errs:
            return parsed

        raw_obs = parsed.get("_raw_obs")
        slot = st.meta["slot"]
        if isinstance(raw_obs, dict) and isinstance(raw_obs.get("sub_rows"), list):
            prev_map = {s["type"]: float(s.get("value", 0) or 0) for s in st.substats}
            prev_rolls = {s["type"]: int(s.get("rolls", 1)) for s in st.substats}
            cur_by_row = {int(s.get("row_index", i)): s for i, s in enumerate(parsed["substats"])}
            suspect_rows: list[int] = []
            for idx, row in enumerate(raw_obs["sub_rows"]):
                ridx = int(row.get("row_index", idx))
                cur_s = cur_by_row.get(ridx)
                if cur_s is None:
                    suspect_rows.append(ridx)
                    continue
                st_type = cur_s["type"]
                if st_type in prev_map and (
                    cur_s["value"] < prev_map[st_type] or cur_s["rolls"] < prev_rolls[st_type]
                ):
                    suspect_rows.append(ridx)
            if not suspect_rows:
                suspect_rows = [int(r.get("row_index", i)) for i, r in enumerate(raw_obs["sub_rows"])]

            changed = False
            for ridx in suspect_rows:
                retry_txt = self._try_rescan_row(slot, ridx, "transition_violation")
                if retry_txt:
                    for idx, row in enumerate(raw_obs["sub_rows"]):
                        if int(row.get("row_index", idx)) == ridx:
                            if row.get("text") != retry_txt:
                                row["text"] = retry_txt
                                changed = True
                            break
            if changed:
                reparsed = self._parse_observed_card(
                    slot,
                    raw_obs,
                    allow_rescan=False,
                    allow_empty_plus0=allow_empty_plus0,
                )
                retry_errs = self._check_transition_errors(st, reparsed["enhance"], reparsed["substats"])
                if not retry_errs:
                    return reparsed
                errs = retry_errs

        raise BatchEnhanceSafetyError(
            "OCR_INVARIANT_VIOLATION",
            f"槽位 {slot} 词条跃迁校验失败（2x 重扫后仍不通过）: {'; '.join(errs)}",
            {"slot": slot, "errors": errs},
        )

    def _evaluate_card(self, st: CardRuntimeState) -> dict[str, Any]:
        """调用 v2.2 gear_eval.evaluate_piece 评估当前卡片去留。"""
        piece = {
            "id": st.meta["id"],
            "name": st.meta["name"],
            "set": st.meta["set"],
            "gear": st.meta["gear"],
            "level": st.meta["level"],
            "rank": st.meta["rank"],
            "enhance": st.enhance,
            "main": dict(st.meta["main"]),
            "locked": st.meta["locked"],
            "substats": [
                {"type": s["type"], "value": s["value"], "rolls": s["rolls"]}
                for s in st.substats
            ],
        }
        return ge.evaluate_piece(piece, profile=self.profile, rules=self.rules)

    def _read_selected_compat(self, slot: int, *, refresh: bool) -> bool:
        assert self.driver is not None
        try:
            return self.driver.read_card_selected(slot, refresh=refresh)
        except TypeError:
            return self.driver.read_card_selected(slot)

    def _read_border_state_compat(self, slot: int, *, refresh: bool) -> str:
        assert self.driver is not None
        border_fn = getattr(self.driver, "read_card_border_state", None)
        if callable(border_fn):
            try:
                return str(border_fn(slot, refresh=refresh))
            except TypeError:
                return str(border_fn(slot))
        return "selected" if self._read_selected_compat(slot, refresh=refresh) else "unselected"

    def _wait_for_stable_border_state(self, slot: int, *, refresh: bool = True) -> str:
        """等待大成功紫白闪光等瞬态光效消散，仅当明确稳定为 selected/unselected 才返回该终态。"""
        need_refresh = refresh
        state = "ambiguous"
        for attempt in range(6):
            state = self._read_border_state_compat(slot, refresh=need_refresh)
            if state in ("selected", "unselected"):
                return state
            if attempt < 5 and self.poll_interval_s > 0:
                self.sleep_fn(max(0.35, self.poll_interval_s))
            need_refresh = True
        return state

    def _deselect_and_verify(self, slot: int, stage_label: int) -> None:
        """门禁 4：止损自动取消勾选 + 重新抓帧像素回读确认（防大成功光效误判，最多重试 1 次，仍失败 Fail-Closed）。"""
        assert self.driver is not None
        init_state = self._wait_for_stable_border_state(slot, refresh=True)
        if init_state == "unselected":
            return
        if init_state != "selected":
            raise BatchEnhanceSafetyError(
                "DESELECT_VERIFY_FAILED",
                f"槽位 {slot} 在 +{stage_label} 外框持续处于光效/不确定态 ({init_state})，拒绝误判为已取消勾选",
                {"slot": slot, "stage": stage_label, "border_state": init_state},
            )
        geo = get_slot_geometry(slot)
        for attempt in (1, 2):
            self._safe_tap(geo["toggle_xy"], wait_s=0.45, label=f"deselect:slot={slot}:try={attempt}")
            after_state = self._wait_for_stable_border_state(slot, refresh=True)
            if after_state == "unselected":
                return
        raise BatchEnhanceSafetyError(
            "DESELECT_VERIFY_FAILED",
            f"槽位 {slot} 在 +{stage_label} 止损取消勾选后二次回读未确认真未选中（已重试 1 次），安全熔断中止",
            {"slot": slot, "stage": stage_label, "toggle_xy": geo["toggle_xy"]},
        )

    def _verify_selection_before_enhance(self, to_enhance: list[int], target_stage: int) -> None:
        """单帧硬校验：任何已止损卡必须确认真暗灰未选中，且所有待强化激活卡均确认选中态。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        for slot, st in sorted(self.states.items()):
            if not st.active:
                bstate = self._wait_for_stable_border_state(slot, refresh=False)
                if bstate != "unselected":
                    raise BatchEnhanceSafetyError(
                        "DESELECT_VERIFY_FAILED",
                        f"强化 +{target_stage} 前检测到已止损槽位 {slot} 外框状态为 {bstate}（非真未选中），禁止点击强化",
                        {"slot": slot, "target_stage": target_stage, "border_state": bstate},
                    )
        for slot in to_enhance:
            bstate = self._wait_for_stable_border_state(slot, refresh=False)
            if bstate != "selected":
                raise BatchEnhanceSafetyError(
                    "DESELECT_VERIFY_FAILED",
                    f"强化 +{target_stage} 前发现激活槽位 {slot} 外框状态为 {bstate}（非选中态），拒绝盲点强化",
                    {"slot": slot, "target_stage": target_stage, "border_state": bstate},
                )

    def _dismiss_refund_popup_if_present(self) -> bool:
        assert self.driver is not None
        if self.driver.has_refund_popup():
            if self.dry_run:
                msg = "dry_run 模式下检测到经验溢出返还弹窗，已记录告警并严禁点击关闭"
                self.warnings.append(msg)
                logger.warning(msg)
                return False
            self._safe_tap(BATCH_COORDS["refund_popup_close"], wait_s=0.4, label="close_refund_popup")
            self.refund_popups_closed += 1
            self.driver.refresh_frame()
            return True
        return False

    def _read_card_enhance_for_poll(self, slot: int) -> int | None:
        """轮询动画期仅读取等级徽章（空串或残缺均走 2x 重扫兜底，容忍瞬态遮挡返回 None）。"""
        assert self.driver is not None
        badge_fn = getattr(self.driver, "read_card_enhance_text", None)
        if callable(badge_fn):
            raw_txt = str(badge_fn(slot) or "").strip()
            try:
                return parse_enhance_level(raw_txt)
            except BatchEnhanceSafetyError:
                reason = "poll_badge_absent" if not raw_txt else "poll_badge_parse_error"
                retry_txt = self._try_rescan_badge(slot, reason, record_on_empty=False)
                if retry_txt:
                    try:
                        return parse_enhance_level(retry_txt)
                    except BatchEnhanceSafetyError:
                        return None
                return None
        raw_obs = self.driver.read_card(slot)
        if "enhance" in raw_obs and raw_obs["enhance"] is not None:
            try:
                lv = int(raw_obs["enhance"])
            except (TypeError, ValueError):
                return None
            return lv if 0 <= lv <= 15 else None
        if "enhance_text" in raw_obs:
            raw_txt = str(raw_obs["enhance_text"] or "").strip()
            try:
                return parse_enhance_level(raw_txt)
            except BatchEnhanceSafetyError:
                reason = "poll_badge_absent" if not raw_txt else "poll_badge_parse_error"
                retry_txt = self._try_rescan_badge(slot, reason, record_on_empty=False)
                if retry_txt:
                    try:
                        return parse_enhance_level(retry_txt)
                    except BatchEnhanceSafetyError:
                        return None
                return None
        return None

    def _wait_for_stage_settle(self, active_slots: list[int], target_stage: int) -> dict[int, dict[str, Any]]:
        """门禁 2：轮询期仅校验等级徽章（兼容成功/大成功自然跨级 <=min(15, target+3)），全批落定静置后单帧严格全解析。"""
        assert self.driver is not None
        max_allowed = min(15, target_stage + MAX_GREAT_SUCCESS_OVERFLOW)
        last_seen: dict[int, int | None] = {}
        settled_ok = False
        for poll in range(1, self.max_settle_polls + 1):
            self.driver.refresh_frame()
            self._dismiss_refund_popup_if_present()
            all_settled = True
            for slot in active_slots:
                prev_lv = self.states[slot].enhance
                lv = self._read_card_enhance_for_poll(slot)
                if lv is None:
                    last_seen.setdefault(slot, None)
                    all_settled = False
                    continue
                last_seen[slot] = lv
                if lv < prev_lv:
                    raise BatchEnhanceSafetyError(
                        "STAGE_TRANSITION_ERROR",
                        f"槽位 {slot} 强化等级倒退（原 +{prev_lv} -> 实读 +{lv}），中止",
                        {"slot": slot, "prev": prev_lv, "actual": lv},
                    )
                if lv < target_stage:
                    all_settled = False
                elif lv > max_allowed:
                    raise BatchEnhanceSafetyError(
                        "STAGE_TRANSITION_ERROR",
                        f"槽位 {slot} 强化等级越过大成功上限 +{max_allowed}（目标 +{target_stage}，实读 +{lv}），中止",
                        {"slot": slot, "expected": target_stage, "max_allowed": max_allowed, "actual": lv},
                    )
            if all_settled:
                settled_ok = True
                break
            if poll < self.max_settle_polls and self.poll_interval_s > 0:
                self.sleep_fn(self.poll_interval_s)
        if not settled_ok:
            raise BatchEnhanceSafetyError(
                "STAGE_SETTLE_TIMEOUT",
                f"轮询 {self.max_settle_polls} 次后仍有激活卡未落定到 +{target_stage}: {last_seen}",
                {"target_stage": target_stage, "last_seen": last_seen},
            )

        if self.post_settle_wait_s > 0:
            self.sleep_fn(self.post_settle_wait_s)
        self.driver.refresh_frame()
        self._dismiss_refund_popup_if_present()
        parsed_map: dict[int, dict[str, Any]] = {}
        for slot in active_slots:
            prev_lv = self.states[slot].enhance
            raw_obs = self.driver.read_card(slot)
            parsed = self._parse_observed_card(slot, raw_obs, allow_rescan=True)
            actual_lv = parsed["enhance"]
            if actual_lv < prev_lv:
                raise BatchEnhanceSafetyError(
                    "STAGE_TRANSITION_ERROR",
                    f"槽位 {slot} 落定后强化等级倒退（原 +{prev_lv} -> 实读 +{actual_lv}），中止",
                    {"slot": slot, "prev": prev_lv, "actual": actual_lv},
                )
            if actual_lv > max_allowed:
                raise BatchEnhanceSafetyError(
                    "STAGE_TRANSITION_ERROR",
                    f"槽位 {slot} 强化等级越过大成功上限 +{max_allowed}（目标 +{target_stage}，实读 +{actual_lv}），中止",
                    {"slot": slot, "expected": target_stage, "max_allowed": max_allowed, "actual": actual_lv},
                )
            if actual_lv < target_stage:
                raise BatchEnhanceSafetyError(
                    "STAGE_SETTLE_TIMEOUT",
                    f"槽位 {slot} 落定后单帧复读未达 +{target_stage}（实读 +{actual_lv}）",
                    {"slot": slot, "expected": target_stage, "actual": actual_lv},
                )
            parsed_map[slot] = parsed
        return parsed_map

    def _assert_single_step_transition(self, target_stage: int) -> None:
        """门禁 1：硬性单步状态机守卫；允许混合初始等级推进至最小下一需求阶段，严禁任意激活卡跳级或倒退。"""
        if target_stage not in STAGES or target_stage > self.max_stage:
            raise BatchEnhanceSafetyError(
                "STAGE_TRANSITION_ERROR",
                f"禁止跳转到阶段 +{target_stage}（max_stage=+{self.max_stage}）",
            )
        if self._last_executed_stage is not None and target_stage <= self._last_executed_stage:
            raise BatchEnhanceSafetyError(
                "STAGE_TRANSITION_ERROR",
                f"禁止倒退或重复推进：上次 +{self._last_executed_stage} -> 本次 +{target_stage}",
            )
        pending_next: list[int] = []
        for slot, st in self.states.items():
            if not st.active:
                continue
            next_valid = next((s for s in STAGES if s > st.enhance), None)
            if next_valid is not None and next_valid <= self.max_stage:
                pending_next.append(next_valid)
            if st.enhance < target_stage:
                if next_valid != target_stage:
                    raise BatchEnhanceSafetyError(
                        "STAGE_TRANSITION_ERROR",
                        f"槽位 {slot} 当前 +{st.enhance}，下一步必须为 +{next_valid}，严禁直跳 +{target_stage}",
                    )
        if not pending_next:
            raise BatchEnhanceSafetyError(
                "STAGE_TRANSITION_ERROR",
                f"当前无待强化激活卡，禁止推进至 +{target_stage}",
            )
        min_required_stage = min(pending_next)
        if target_stage != min_required_stage:
            raise BatchEnhanceSafetyError(
                "STAGE_TRANSITION_ERROR",
                f"禁止跳段推进：当前激活卡最小下一阶段为 +{min_required_stage}，严禁直跳 +{target_stage}",
            )

    def _record_card_eval(
        self,
        slot: int,
        stage_tag: int,
        ev: dict[str, Any],
        action: str,
    ) -> dict[str, Any]:
        st = self.states[slot]
        verdict = str(ev.get("verdict", ""))
        reason = str(ev.get("reason") or verdict)
        st.last_verdict = verdict
        st.last_reason = reason
        st.evaluated_stage = stage_tag
        entry = {
            "slot": slot,
            "id": st.meta["id"],
            "name": st.meta["name"],
            "set": st.meta["set"],
            "set_zh": ge.SET_ZH.get(st.meta["set"], st.meta["set"]),
            "gear": st.meta["gear"],
            "gear_zh": ge.GEAR_ZH.get(st.meta["gear"], st.meta["gear"]),
            "rank": st.meta["rank"],
            "level": st.meta["level"],
            "enhance": st.enhance,
            "es": ev["es"],
            "gs": ev["gs"],
            "spd": ev.get("spd", 0),
            "official_score": st.official_score,
            "verdict": verdict,
            "reason": reason,
            "action": action,
            "substats": [
                {"type": s["type"], "value": s["value"], "rolls": s["rolls"]}
                for s in st.substats
            ],
        }
        st.history.append(entry)
        return entry

    def _sync_initial_state(self) -> None:
        if self.driver is None:
            for slot, st in self.states.items():
                if not st.substats:
                    raise BatchEnhanceSafetyError(
                        "PARSE_ERROR",
                        f"离线模式槽位 {slot} 缺少初始 substats（无驱动可读屏）",
                    )
            return
        self.driver.refresh_frame()
        self._dismiss_refund_popup_if_present()
        for slot in sorted(self.states):
            raw_obs = self.driver.read_card(slot)
            parsed = self._parse_observed_card(slot, raw_obs, allow_rescan=True, allow_empty_plus0=True)
            st = self.states[slot]
            if st.substats:
                parsed = self._validate_transition_with_rescan(st, parsed, allow_empty_plus0=True)
            st.enhance = parsed["enhance"]
            st.substats = parsed["substats"]
            st.official_score = parsed["official_score"]

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        cards_summary = []
        for slot in sorted(self.states):
            st = self.states[slot]
            cards_summary.append({
                "slot": slot,
                "id": st.meta["id"],
                "name": st.meta["name"],
                "set": st.meta["set"],
                "set_zh": ge.SET_ZH.get(st.meta["set"], st.meta["set"]),
                "gear": st.meta["gear"],
                "gear_zh": ge.GEAR_ZH.get(st.meta["gear"], st.meta["gear"]),
                "level": st.meta["level"],
                "rank": st.meta["rank"],
                "final_enhance": st.enhance,
                "active": st.active,
                "stopped_at_stage": st.stopped_at_stage,
                "last_verdict": st.last_verdict,
                "last_reason": st.last_reason,
                "official_score": st.official_score,
                "substats": [
                    {"type": s["type"], "value": s["value"], "rolls": s["rolls"]}
                    for s in st.substats
                ],
            })
        elapsed = (
            round(max(0.0, time.monotonic() - self._run_started_mono), 2)
            if self._run_started_mono is not None
            else 0.0
        )
        rule_ver = str(self.rules.get("rule_version") or ge.RULE_VERSION)
        report: dict[str, Any] = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "rule_version": rule_ver,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": elapsed,
            "wave_label": self.wave_label,
            "mode": "dry-run" if self.dry_run else "execute",
            "status": status,
            "account_stage": self.profile.stage,
            "max_stage": self.max_stage,
            "stop_on_yellow": self.stop_on_yellow,
            "refund_popups_closed": self.refund_popups_closed,
            "rescans": list(self.rescans),
            "warnings": list(self.warnings),
            "active_remaining": sum(1 for st in self.states.values() if st.active),
            "stopped_count": sum(1 for st in self.states.values() if not st.active),
            "steps": self.audit_steps,
            "cards": cards_summary,
        }
        if error is not None:
            report["error"] = dict(error)
        return report

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        """将完整审计报告落盘至 --audit-log 或 --out-dir（未指定时不写任何目录）。"""
        paths = resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def _finish_report(self, status: str) -> dict[str, Any]:
        report = self._build_report(status)
        self.persist_audit(report)
        return report

    def run(self) -> dict[str, Any]:
        """执行完整逐阶段批量强化状态机；dry_run=True 时严格 0 点击，任何熔断均保底落盘审计。"""
        self._run_started_mono = time.monotonic()
        self.last_audit_files = None
        try:
            return self._run_inner()
        except BatchEnhanceSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self.persist_audit(aborted)
            raise

    def _run_inner(self) -> dict[str, Any]:
        if not self.dry_run:
            if self.driver is None:
                raise BatchEnhanceSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 BatchEnhanceDriver")
            self.driver.verify_environment()

        self._sync_initial_state()

        # 阶段 0：入池初审（检查是否已有应止损卡）
        init_records = []
        for slot in sorted(self.states):
            st = self.states[slot]
            ev = self._evaluate_card(st)
            stop_now = self._is_stop_verdict(ev["verdict"])
            if stop_now:
                action = "would_deselect" if self.dry_run else "deselected"
                st.active = False
                st.stopped_at_stage = st.enhance
                if not self.dry_run and st.enhance < 15:
                    self._deselect_and_verify(slot, st.enhance)
            else:
                action = "would_keep" if self.dry_run else "keep"
            init_records.append(self._record_card_eval(slot, st.enhance, ev, action))

        planned_stages = [
            s for s in STAGES
            if s <= self.max_stage and any(st.active and st.enhance < s for st in self.states.values())
        ]
        self.audit_steps.append({
            "phase": "initial_eval",
            "stage": min(st.enhance for st in self.states.values()),
            "planned_stages": planned_stages,
            "cards": init_records,
        })

        if self.dry_run:
            return self._finish_report("dry_run_planned")

        if not any(st.active for st in self.states.values()):
            return self._finish_report("completed_all_stopped")

        # 单步严格推进 +3 -> +6 -> +9 -> +12 -> +15
        for target_stage in STAGES:
            if target_stage > self.max_stage:
                break
            to_enhance = [
                slot for slot, st in sorted(self.states.items())
                if st.active and st.enhance < target_stage
            ]
            if not to_enhance:
                continue

            self._assert_single_step_transition(target_stage)
            self._verify_selection_before_enhance(to_enhance, target_stage)

            self._safe_tap(
                BATCH_COORDS["stage_buttons"][target_stage],
                wait_s=0.4,
                label=f"select_stage:+{target_stage}",
            )
            self._safe_tap(
                BATCH_COORDS["enhance_btn"],
                wait_s=0.8,
                label=f"confirm_enhance:+{target_stage}",
            )
            self._last_executed_stage = target_stage

            # 单帧批读轮询等待所有激活卡落定 +target_stage
            settled = self._wait_for_stage_settle(to_enhance, target_stage)

            step_records: list[dict[str, Any]] = []
            try:
                for slot in to_enhance:
                    st = self.states[slot]
                    # 门禁 3：词条守恒与单调不减校验（异常时 2x 单行重扫兜底，仍失败 Fail-Closed）
                    cur = self._validate_transition_with_rescan(st, settled[slot])
                    st.enhance = cur["enhance"]
                    st.substats = cur["substats"]
                    st.official_score = cur["official_score"]

                    # 门禁 4：v2.2 强制止损评估（按实读等级评估，兼容大成功提前满 +15）
                    ev = self._evaluate_card(st)
                    if self._is_stop_verdict(ev["verdict"]):
                        st.active = False
                        st.stopped_at_stage = st.enhance
                        if st.enhance < 15:
                            self._deselect_and_verify(slot, st.enhance)
                        action = "deselected" if st.enhance < 15 else "stopped_at_15"
                    elif st.enhance >= 15:
                        action = "completed_15"
                    else:
                        action = "keep"
                    step_records.append(self._record_card_eval(slot, st.enhance, ev, action))
            except BatchEnhanceSafetyError:
                if step_records:
                    self.audit_steps.append({
                        "phase": "enhance_stage_partial",
                        "stage": target_stage,
                        "enhanced_slots": to_enhance,
                        "active_after": sum(1 for st in self.states.values() if st.active),
                        "cards": step_records,
                    })
                raise

            self.audit_steps.append({
                "phase": "enhance_stage",
                "stage": target_stage,
                "enhanced_slots": to_enhance,
                "active_after": sum(1 for st in self.states.values() if st.active),
                "cards": step_records,
            })

            if not any(st.active for st in self.states.values()):
                return self._finish_report("completed_all_stopped")

        return self._finish_report("completed")


def resolve_audit_paths(
    *,
    audit_log: str = "",
    out_dir: str = "",
    now: datetime | None = None,
) -> tuple[str, str] | None:
    """解析审计落盘路径（优先 --audit-log，其次 --out-dir 自动命名；均未提供返回 None）。"""
    explicit = str(audit_log or "").strip()
    if explicit:
        stem, ext = os.path.splitext(explicit)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{explicit}.md"
        return explicit, md_path
    base_dir = str(out_dir or "").strip()
    if base_dir:
        ts_tag = (now or datetime.now().astimezone()).strftime("%Y%m%d-%H%M%S")
        stem = os.path.join(base_dir, f"batch_audit_{ts_tag}")
        return f"{stem}.json", f"{stem}.md"
    return None


def write_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    """将审计报告写入指定 JSON 与同名 Markdown 汇总文件（仅写授权目标路径）。"""
    jdir = os.path.dirname(os.path.abspath(json_path))
    if jdir:
        os.makedirs(jdir, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    if not md_path:
        stem, ext = os.path.splitext(json_path)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{json_path}.md"
    mdir = os.path.dirname(os.path.abspath(md_path))
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(format_audit_summary(report) + "\n")
    return json_path, md_path


def format_audit_summary(report: dict[str, Any]) -> str:
    """将状态机审计报告格式化为简明中文汇总表。"""
    yellow_note = (
        "开启（默认停手，需显式 --allow-yellow 才放行黄灯）"
        if report["stop_on_yellow"]
        else "关闭（已通过 --allow-yellow 放行黄灯）"
    )
    wave_lbl = str(report.get("wave_label") or "").strip()
    wave_seg = f" | 波次: {wave_lbl}" if wave_lbl else ""
    lines = [
        f"=== 原生「批量强化」逐阶段状态机报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 规则: {report.get('rule_version', ge.RULE_VERSION)} | "
            f"账号阶段: {report['account_stage']} | 目标上限: +{report['max_stage']}{wave_seg}"
        ),
        (
            f"时间: {report.get('timestamp_iso', '')} | 耗时: {report.get('duration_s', 0.0)}s | "
            f"关闭返还弹窗: {report['refund_popups_closed']} 次 | 2x重扫: {len(report.get('rescans', []))} 次"
        ),
        f"黄灯停手: {yellow_note}",
        f"剩余激活: {report['active_remaining']} 件 | 已止损剔除: {report['stopped_count']} 件",
    ]
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")
    lines.extend([
        "",
        "| 槽位 | 装备 | 等级/品质 | 终态 | 状态 | 末次判定 |",
        "| :---: | :--- | :---: | :---: | :---: | :--- |",
    ])
    for card in report.get("cards", []):
        st_txt = "保留" if card["active"] else f"止损@+{card['stopped_at_stage']}"
        gear_label = f"{card['set_zh']}·{card['gear_zh']}"
        lines.append(
            f"| {card['slot']} | {gear_label} | Lv{card['level']} {card['rank']} | "
            f"+{card['final_enhance']} | {st_txt} | {card['last_verdict']} |"
        )
    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式，未向模拟器发送任何点击；加 --execute 才会执行实机强化。")
    return "\n".join(lines)


def run_batch_enhance(args: Any) -> int:
    """e7_cli.py batch-enhance 子命令入口（默认 --dry-run，显式 --execute 才实际操作）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    registry_path = str(getattr(args, "registry", "") or "").strip()
    if not registry_path:
        print("错误：必须通过 --registry <json> 提供批量强化入池登记表。", file=sys.stderr)
        return 2
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    allow_yellow = bool(getattr(args, "allow_yellow", False))
    explicit_stop_yellow = bool(getattr(args, "stop_on_yellow", False))
    stop_on_yellow = True if explicit_stop_yellow else (not allow_yellow)
    sm: BatchEnhanceStateMachine | None = None
    driver: BatchEnhanceDriver | None = None
    t0 = time.monotonic()
    try:
        registry = load_registry(registry_path)
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        serial = str(getattr(args, "serial", "") or "").strip() or os.environ.get("E7_ADB_SERIAL", "").strip()
        inst_raw = getattr(args, "nemu_instance_id", None)
        inst_id = int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None
        if not dry_run:
            driver = AdbBatchEnhanceDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=serial,
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=inst_id,
                out_dir=out_dir,
            )
        elif serial and any(not c.get("substats") for c in registry):
            driver = AdbBatchEnhanceDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=serial,
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=inst_id,
                out_dir=out_dir,
            )
        sm = BatchEnhanceStateMachine(
            registry,
            driver=driver,
            stage=str(getattr(args, "stage", "mid_late") or "mid_late"),
            max_stage=int(getattr(args, "max_stage", 15)),
            stop_on_yellow=stop_on_yellow,
            dry_run=dry_run,
            wave_label=wave_label,
            audit_log=audit_log,
            out_dir=out_dir,
            rules=rules,
        )
        report = sm.run()
    except BatchEnhanceSafetyError as exc:
        if sm is None or sm.last_audit_files is None:
            paths = resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
            if paths is not None:
                fallback = (
                    sm._build_report(
                        "aborted",
                        error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
                    )
                    if sm is not None
                    else {
                        "schema_version": AUDIT_SCHEMA_VERSION,
                        "rule_version": ge.RULE_VERSION,
                        "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "duration_s": round(max(0.0, time.monotonic() - t0), 2),
                        "wave_label": wave_label,
                        "mode": "dry-run" if dry_run else "execute",
                        "status": "aborted",
                        "account_stage": str(getattr(args, "stage", "mid_late") or "mid_late"),
                        "max_stage": int(getattr(args, "max_stage", 15)),
                        "stop_on_yellow": stop_on_yellow,
                        "refund_popups_closed": 0,
                        "rescans": [],
                        "warnings": [],
                        "active_remaining": 0,
                        "stopped_count": 0,
                        "steps": [],
                        "cards": [],
                        "error": {"code": exc.code, "message": str(exc), "details": dict(exc.details)},
                    }
                )
                write_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except (ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_audit_summary(report))
    return 0
