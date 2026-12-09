#!/usr/bin/env python3
"""《第七史诗》暗影商会 / 降临交易所 / 支线活动商店逐项清点与确认式购买器（C2，开源零硬编码）。

核心能力：
1. 只读扫描模式（默认 --dry-run）：滚屏扫描商品卡片，OCR 提取商品名、单价、货币类型、剩余限购次数（如 1/1、3/3、已售罄）与顶栏持有货币余额；
2. 内置优先级权重表（魔罗戈拉/人参 > 银河/神秘/圣约书签 > 传说/上级强化石 > 稀有/传说催化剂 > 限定装备/头像框 > 企鹅/金币），自动输出推荐购买清单、总需货币、当前余额、缺口与优先级排序表；
3. 确认式购买模式（--execute --approved-items <json>）：
   - 严禁未经明确批准列表擅自购买（未传或为空直接报错拒绝，0 点击）；
   - 天空石购买硬禁（除非同时显式传入 --allow-skystone-purchase 与 --confirm-skystone）；
   - 每买 1 项前强校验品名/单价/余额匹配且确认弹窗零禁词，买后回读顶栏余额与限购扣减，任一异常立即取消/中止 Fail-Closed；
   - 每项实时输出进度并原子落盘审计 JSON。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_fast_driver as fd

SHOP_AUDITOR_SCHEMA_VERSION: str = "1.0.0"

SUPPORTED_SHOPS: dict[str, dict[str, str]] = {
    "shadow_merchant": {"label_zh": "暗影商会", "default_currency": "暗影硬币"},
    "advent_exchange": {"label_zh": "降临交易所", "default_currency": "降临徽章"},
    "sidestory_shop": {"label_zh": "支线活动商店", "default_currency": "活动货币"},
    "custom": {"label_zh": "自定义商店", "default_currency": "商店货币"},
}

# 优先级权重表：魔罗戈拉/人参 > 银河/神秘/圣约书签 > 传说/上级强化石 > 稀有/传说催化剂 > 限定装备/头像框 > 企鹅/金币
PRIORITY_RULES: tuple[dict[str, Any], ...] = (
    {
        "tier": "P0",
        "weight": 100,
        "category": "molagora",
        "label_zh": "魔罗戈拉/人参",
        "keywords": ("魔罗戈拉戈", "魔罗戈拉", "魔羅戈拉", "人参", "人蔘", "molagora"),
    },
    {
        "tier": "P1",
        "weight": 90,
        "category": "bookmarks",
        "label_zh": "银河/神秘/圣约书签",
        "keywords": (
            "银河书签",
            "銀河書籤",
            "神秘奖牌",
            "神秘书签",
            "神秘獎牌",
            "圣约书签",
            "誓约书签",
            "聖約書籤",
            "galaxy bookmark",
            "mystic medal",
            "covenant bookmark",
        ),
    },
    {
        "tier": "P2",
        "weight": 75,
        "category": "charms",
        "label_zh": "传说/上级强化石",
        "keywords": (
            "传说强化石",
            "传说装备强化石",
            "传说饰品强化石",
            "传说神器强化石",
            "上级强化石",
            "上级装备强化石",
            "上级饰品强化石",
            "上级神器强化石",
            "强化石",
            "epic charm",
            "greater charm",
            "charm",
        ),
    },
    {
        "tier": "P3",
        "weight": 65,
        "category": "catalysts",
        "label_zh": "稀有/传说催化剂",
        "keywords": (
            "传说催化剂",
            "稀有催化剂",
            "催化剂选择箱",
            "催化剂箱",
            "催化剂",
            "催化劑",
            "epic catalyst",
            "rare catalyst",
            "catalyst",
        ),
    },
    {
        "tier": "P4",
        "weight": 50,
        "category": "limited_gear_or_cosmetic",
        "label_zh": "限定装备/头像框",
        "keywords": (
            "限定装备",
            "活动装备",
            "lv88",
            "lv85",
            "头像框",
            "頭像框",
            "专属背景",
            "背景包",
            "活动神器",
            "神器",
            "frame",
            "artifact",
            "equipment",
        ),
    },
    {
        "tier": "P5",
        "weight": 20,
        "category": "penguin_or_gold",
        "label_zh": "企鹅/金币",
        "keywords": (
            "企鹅",
            "企鵝",
            "金币",
            "金幣",
            "精灵之花",
            "精靈之花",
            "符文",
            "penguin",
            "gold",
            "bloom",
        ),
    },
)

SKYSTONE_KEYWORDS: tuple[str, ...] = (
    "天空石",
    "skystone",
    "skystones",
)

# 确认购买弹窗严禁出现的越界词条（不含天空石，天空石单独按双确认门禁判定）
SHOP_POPUP_FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "重置",
    "召唤",
    "出售",
    "萃取",
    "解除装备",
    "删除",
    "丢弃",
    "使用生命之叶",
    "恢复行动力",
    "传送英雄",
    "reset",
    "summon",
    "sell",
    "extract",
    "delete",
)

# 1280x720 商店通用坐标与 ROI（支持通过 coord_overrides 覆写）
SHOP_COORDS: dict[str, Any] = {
    "balance_roi": (720, 12, 1060, 56),
    "card_rois": (
        (460, 120, 1220, 235),
        (460, 240, 1220, 355),
        (460, 360, 1220, 475),
        (460, 480, 1220, 595),
    ),
    "card_buy_btn_x": 1120,
    "card_buy_btn_ys": (178, 298, 418, 538),
    "list_scroll_start": (840, 580),
    "list_scroll_end": (840, 180),
    "popup_panel_roi": (340, 140, 940, 580),
    "popup_confirm_tap": (755, 520),
    "popup_cancel_tap": (525, 520),
    "popup_qty_plus_tap": (742, 395),
    "popup_close_result_tap": (640, 660),
}

_SOLD_OUT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:已售罄|售罄|已售完|售完|已购完|已兑完|不可购买|sold\s*out)", re.IGNORECASE),
)

_LIMIT_RATIO_PATTERN: re.Pattern[str] = re.compile(
    r"(?:剩余|限购|可购|每日|每周|活动期间|次数|remaining|limit)?\s*[:：]?\s*(\d+)\s*/\s*(\d+)",
    re.IGNORECASE,
)

_PRICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:单价|价格|需要|消耗|售价|price|cost)\s*[:：]?\s*([0-9][0-9,]*)", re.IGNORECASE),
    re.compile(r"([0-9][0-9,]*)\s*(?:暗影硬币|降临徽章|活动货币|天空石|金币|硬币|徽章|代币|银币|点数|skystone|gold)", re.IGNORECASE),
)

_CARD_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:已售罄|售罄|购买|兑换|限购|剩余|单价|价格|sold\s*out)", re.IGNORECASE),
    re.compile(r"^\d+\s*/\s*\d+$"),
    re.compile(r"^[0-9,，\s]+$"),
)


class ShopAuditorError(RuntimeError):
    """商店清点与确认购买基础异常。"""

    def __init__(self, message: str, *, code: str = "SHOP_AUDITOR_ERROR", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ShopSafetyError(ShopAuditorError):
    """商店安全门禁拦截异常（未授权购买、天空石硬禁、价格不符、禁词或回读异常）。"""

    def __init__(self, message: str, *, code: str = "SHOP_SAFETY_BLOCKED", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, details=details)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "").strip()).lower()


def _detect_currency(text: str, default_currency: str = "") -> str:
    raw = str(text or "")
    low = raw.lower()
    if any(kw in low for kw in SKYSTONE_KEYWORDS):
        return "skystone"
    if "金币" in raw or "金幣" in raw or re.search(r"\bgold\b", low):
        return "gold"
    if "暗影硬币" in raw or "暗影" in raw:
        return "shadow_coin"
    if "降临徽章" in raw or "降临" in raw:
        return "advent_token"
    if default_currency:
        return default_currency
    return "event_token"


def is_skystone_currency(currency: str, raw_text: str = "") -> bool:
    """判断是否涉及天空石货币。"""
    combined = f"{currency} {raw_text}".lower()
    return any(kw in combined for kw in SKYSTONE_KEYWORDS)


def classify_item_priority(name: str) -> dict[str, Any]:
    """按内置优先级权重表给商店物品评级。"""
    raw = str(name or "").strip()
    low = raw.lower()
    nospace = _norm_text(raw)
    for rule in PRIORITY_RULES:
        for kw in rule["keywords"]:
            kw_low = kw.lower()
            if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
                if kw_low in nospace:
                    return {
                        "tier": rule["tier"],
                        "weight": int(rule["weight"]),
                        "category": rule["category"],
                        "category_zh": rule["label_zh"],
                    }
            else:
                if kw_low in low:
                    return {
                        "tier": rule["tier"],
                        "weight": int(rule["weight"]),
                        "category": rule["category"],
                        "category_zh": rule["label_zh"],
                    }
    return {
        "tier": "P6",
        "weight": 10,
        "category": "other",
        "category_zh": "其他/人工确认",
    }


def parse_shop_balance_ocr(text: str) -> int | None:
    """解析商店顶栏持有货币余额；失败严格返回 None（绝不伪装成 0）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    m = re.search(r"([0-9][0-9,，]*)", raw)
    if not m:
        return None
    digits = re.sub(r"[,，]", "", m.group(1))
    return int(digits) if digits.isdigit() else None


def parse_shop_card_ocr(
    ocr_lines: Sequence[str] | str,
    *,
    default_currency: str = "event_token",
    slot_index: int = 0,
    page: int = 0,
    explicit_currency: str = "",
) -> dict[str, Any]:
    """解析单张商店卡片 OCR：提取商品名、单价、剩余限购次数（如 1/1、3/3、已售罄）与货币类型。"""
    if isinstance(ocr_lines, str):
        lines = [ln.strip() for ln in re.split(r"[\r\n|]+", ocr_lines) if ln.strip()]
    else:
        lines = [str(ln or "").strip() for ln in ocr_lines if str(ln or "").strip()]

    joined = " | ".join(lines)
    sold_out = any(pat.search(joined) for pat in _SOLD_OUT_PATTERNS)

    remaining: int | None = None
    limit_max: int | None = None
    m_lim = _LIMIT_RATIO_PATTERN.search(joined)
    if m_lim:
        remaining = int(m_lim.group(1))
        limit_max = int(m_lim.group(2))
        if remaining == 0:
            sold_out = True
    elif sold_out:
        remaining = 0

    unit_price: int | None = None
    for pat in _PRICE_PATTERNS:
        m_p = pat.search(joined)
        if m_p:
            digits = re.sub(r"[,，]", "", m_p.group(1))
            if digits.isdigit():
                unit_price = int(digits)
                break
    if unit_price is None:
        # 兜底：找单独一行纯数字作为价格（避开 x/y 行）
        for ln in reversed(lines):
            if "/" in ln:
                continue
            cleaned = re.sub(r"[,，\s]", "", ln)
            if cleaned.isdigit():
                unit_price = int(cleaned)
                break

    item_name = ""
    for ln in lines:
        if any(pat.search(ln) for pat in _CARD_NOISE_PATTERNS):
            continue
        if _LIMIT_RATIO_PATTERN.search(ln) and not re.search(r"[\u4e00-\u9fff]{2,}", re.sub(_LIMIT_RATIO_PATTERN, "", ln)):
            continue
        # 剔除同行尾随的限购/价格说明保留纯净品名
        candidate = re.sub(r"(?:单价|价格|剩余|限购).*$", "", ln).strip()
        if len(candidate) >= 2:
            item_name = candidate
            break

    currency = explicit_currency.strip() or _detect_currency(joined, default_currency=default_currency)
    is_skystone = is_skystone_currency(currency, joined)
    prio = classify_item_priority(item_name)

    verified = bool(item_name) and (sold_out or (unit_price is not None and remaining is not None))
    status = "SOLD_OUT" if sold_out else ("CONFIRMED" if verified else "UNCONFIRMED")

    return {
        "name": item_name or None,
        "unit_price": unit_price,
        "currency": currency,
        "is_skystone": is_skystone,
        "remaining": remaining,
        "limit_max": limit_max,
        "sold_out": sold_out,
        "total_cost": (unit_price * remaining) if (unit_price is not None and remaining is not None and not sold_out) else 0,
        "priority_tier": prio["tier"],
        "priority_weight": prio["weight"],
        "category": prio["category"],
        "category_zh": prio["category_zh"],
        "status": status,
        "verified": verified,
        "page": page,
        "slot_index": slot_index,
        "raw_lines": lines,
    }


def _load_mock_shop_data(mock_frames_dir: str, shop_type: str) -> dict[str, Any]:
    """从 mock 目录读取商店模拟数据。"""
    if not mock_frames_dir or not os.path.isdir(mock_frames_dir):
        raise FileNotFoundError(f"商店 mock 目录不存在: {mock_frames_dir!r}")
    for fname in (f"shop_{shop_type}.json", "shop.json", "shop_mock.json"):
        fpath = os.path.join(mock_frames_dir, fname)
        if os.path.isfile(fpath):
            with open(fpath, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
    raise FileNotFoundError(f"mock 目录缺少商店数据文件（shop_{shop_type}.json / shop.json）: {mock_frames_dir!r}")


def scan_shop_inventory(
    *,
    shop_type: str = "shadow_merchant",
    driver: Any = None,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    max_pages: int = 5,
    coords: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """只读扫描商店顶栏货币余额与全量商品卡片。"""
    if shop_type not in SUPPORTED_SHOPS:
        raise ShopAuditorError(f"不支持的商店类型: {shop_type!r}", code="INVALID_SHOP_TYPE")
    shop_meta = SUPPORTED_SHOPS[shop_type]
    cfg = {**SHOP_COORDS, **(coords or {})}

    # 1) Mock 离线回放
    if mock_frames_dir:
        raw = _load_mock_shop_data(mock_frames_dir, shop_type)
        bal_raw = raw.get("balance")
        if isinstance(bal_raw, int) and not isinstance(bal_raw, bool):
            balance = bal_raw
        elif isinstance(bal_raw, str):
            balance = parse_shop_balance_ocr(bal_raw)
        elif isinstance(raw.get("balance_ocr"), str):
            balance = parse_shop_balance_ocr(raw["balance_ocr"])
        else:
            balance = None

        currency_name = str(raw.get("currency") or shop_meta["default_currency"])
        parsed_items: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        raw_cards = raw.get("items") or raw.get("cards") or []
        for idx, card in enumerate(raw_cards):
            if isinstance(card, Mapping):
                if "raw_ocr" in card or "ocr_lines" in card:
                    rec = parse_shop_card_ocr(
                        card.get("raw_ocr") or card.get("ocr_lines") or [],
                        default_currency=currency_name,
                        slot_index=int(card.get("slot_index", idx)),
                        page=int(card.get("page", 0)),
                        explicit_currency=str(card.get("currency") or ""),
                    )
                else:
                    nm = str(card.get("name") or "").strip() or None
                    price = card.get("unit_price")
                    price_i = int(price) if (price is not None and not isinstance(price, bool)) else None
                    rem = card.get("remaining")
                    rem_i = int(rem) if (rem is not None and not isinstance(rem, bool)) else None
                    lmax = card.get("limit_max")
                    lmax_i = int(lmax) if (lmax is not None and not isinstance(lmax, bool)) else rem_i
                    sold_out = bool(card.get("sold_out", False)) or (rem_i == 0)
                    curr = str(card.get("currency") or currency_name)
                    prio = classify_item_priority(nm or "")
                    verified = bool(nm) and (sold_out or (price_i is not None and rem_i is not None))
                    rec = {
                        "name": nm,
                        "unit_price": price_i,
                        "currency": curr,
                        "is_skystone": is_skystone_currency(curr, nm or ""),
                        "remaining": 0 if sold_out else rem_i,
                        "limit_max": lmax_i,
                        "sold_out": sold_out,
                        "total_cost": (price_i * rem_i) if (price_i is not None and rem_i is not None and not sold_out) else 0,
                        "priority_tier": prio["tier"],
                        "priority_weight": prio["weight"],
                        "category": prio["category"],
                        "category_zh": prio["category_zh"],
                        "status": "SOLD_OUT" if sold_out else ("CONFIRMED" if verified else "UNCONFIRMED"),
                        "verified": verified,
                        "page": int(card.get("page", 0)),
                        "slot_index": int(card.get("slot_index", idx)),
                        "raw_lines": [],
                    }
            else:
                rec = parse_shop_card_ocr(str(card), default_currency=currency_name, slot_index=idx)

            dedup_key = f"{_norm_text(rec.get('name') or '')}|{rec.get('unit_price')}|{rec.get('currency')}"
            if rec.get("name") and dedup_key in seen_keys:
                continue
            if rec.get("name"):
                seen_keys.add(dedup_key)
            parsed_items.append(rec)

        return {
            "mode": "mock_offline",
            "shop_type": shop_type,
            "shop_label_zh": shop_meta["label_zh"],
            "currency_name": currency_name,
            "current_balance": balance,
            "balance_verified": balance is not None,
            "pages_scanned": int(raw.get("pages_scanned", 1)),
            "items": parsed_items,
        }

    # 2) Dry-run 且无 driver（纯规划，0 点击）
    if driver is None:
        return {
            "mode": "dry_run",
            "shop_type": shop_type,
            "shop_label_zh": shop_meta["label_zh"],
            "currency_name": shop_meta["default_currency"],
            "current_balance": None,
            "balance_verified": False,
            "pages_scanned": 0,
            "items": [],
        }

    # 3) 基于 driver 实屏只读滚屏扫描（dry_run 下同样禁止点击任何购买按钮，仅只读 snap/OCR/可选翻页）
    driver.snap()
    bal_txt = str(driver.ocr_line(cfg["balance_roi"]) or "") if hasattr(driver, "ocr_line") else ""
    balance = parse_shop_balance_ocr(bal_txt)
    items: list[dict[str, Any]] = []
    seen_keys = set()
    pages_scanned = 0

    page_limit = 1 if dry_run else max(1, int(max_pages))
    swipes_down = 0
    for page in range(page_limit):
        pages_scanned += 1
        new_in_page = 0
        for s_idx, box in enumerate(cfg["card_rois"]):
            raw_txt = str(driver.ocr_full(box) or "") if hasattr(driver, "ocr_full") else ""
            if not raw_txt.strip():
                continue
            rec = parse_shop_card_ocr(
                raw_txt,
                default_currency=shop_meta["default_currency"],
                slot_index=s_idx,
                page=page,
            )
            dedup_key = f"{_norm_text(rec.get('name') or '')}|{rec.get('unit_price')}|{rec.get('currency')}"
            if rec.get("name") and dedup_key in seen_keys:
                continue
            if rec.get("name"):
                seen_keys.add(dedup_key)
                new_in_page += 1
            items.append(rec)
        if page + 1 < page_limit:
            if new_in_page == 0:
                break
            driver.swipe(cfg["list_scroll_start"], cfg["list_scroll_end"], duration_ms=320, wait_s=0.30)
            swipes_down += 1
            driver.snap()

    # 多页扫描结束后复位滚屏回顶部，防止后续购买按页/槽错位
    if swipes_down > 0:
        for _ in range(swipes_down):
            driver.swipe(cfg["list_scroll_end"], cfg["list_scroll_start"], duration_ms=320, wait_s=0.30)
        driver.snap()

    return {
        "mode": "dry_run" if dry_run else "execute_scan",
        "shop_type": shop_type,
        "shop_label_zh": shop_meta["label_zh"],
        "currency_name": shop_meta["default_currency"],
        "current_balance": balance,
        "balance_verified": balance is not None,
        "pages_scanned": pages_scanned,
        "items": items,
    }


def build_shop_audit_report(
    scan_result: Mapping[str, Any],
    *,
    allow_skystone_purchase: bool = False,
    confirm_skystone: bool = False,
) -> dict[str, Any]:
    """基于只读扫描结果生成优先级排序表、推荐购买清单、总需货币、当前余额与缺口计算。"""
    skystone_unlocked = bool(allow_skystone_purchase and confirm_skystone)
    all_items = [dict(x) for x in (scan_result.get("items") or []) if isinstance(x, Mapping)]
    balance = scan_result.get("current_balance")
    balance_int = int(balance) if (balance is not None and not isinstance(balance, bool)) else None

    recommended: list[dict[str, Any]] = []
    skipped_sold_out: list[dict[str, Any]] = []
    blocked_skystone: list[dict[str, Any]] = []
    unconfirmed_items: list[dict[str, Any]] = []

    for it in all_items:
        if it.get("sold_out"):
            skipped_sold_out.append(it)
            continue
        if not it.get("verified") or it.get("unit_price") is None or it.get("remaining") is None:
            unconfirmed_items.append(it)
            continue
        if it.get("is_skystone") and not skystone_unlocked:
            blocked_skystone.append({**it, "block_reason": "SKYSTONE_PURCHASE_BLOCKED"})
            continue
        recommended.append(it)

    recommended.sort(
        key=lambda x: (
            -int(x.get("priority_weight", 0)),
            int(x.get("unit_price") or 0),
            str(x.get("name") or ""),
        )
    )

    total_required = sum(int(it["unit_price"]) * int(it["remaining"]) for it in recommended)
    shortfall: int | None = None
    if balance_int is not None:
        shortfall = max(0, total_required - balance_int)

    # 按优先级在当前余额内规划可立即购买数量
    affordable_plan: list[dict[str, Any]] = []
    rem_bal = balance_int
    for it in recommended:
        uprice = int(it["unit_price"])
        qty_avail = int(it["remaining"])
        if rem_bal is None:
            buy_now = 0
        elif uprice <= 0:
            buy_now = qty_avail
        else:
            buy_now = min(qty_avail, rem_bal // uprice)
            rem_bal -= buy_now * uprice
        affordable_plan.append(
            {
                "name": it["name"],
                "priority_tier": it["priority_tier"],
                "priority_weight": it["priority_weight"],
                "category_zh": it["category_zh"],
                "unit_price": uprice,
                "remaining": qty_avail,
                "total_cost": uprice * qty_avail,
                "affordable_qty_now": buy_now if balance_int is not None else None,
                "currency": it["currency"],
            }
        )

    return {
        "schema_version": SHOP_AUDITOR_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "shop_type": scan_result.get("shop_type", "custom"),
        "shop_label_zh": scan_result.get("shop_label_zh", "商店"),
        "currency_name": scan_result.get("currency_name", "商店货币"),
        "current_balance": balance_int,
        "balance_verified": balance_int is not None,
        "total_scanned_items": len(all_items),
        "recommended_items": recommended,
        "skipped_sold_out": skipped_sold_out,
        "blocked_skystone": blocked_skystone,
        "unconfirmed_items": unconfirmed_items,
        "total_required_currency": total_required,
        "shortfall": shortfall,
        "affordable_plan": affordable_plan,
        "skystone_purchase_allowed": skystone_unlocked,
    }


# ---------------------------------------------------------------------------
# 2. 确认式购买执行引擎（--execute --approved-items <json>）
# ---------------------------------------------------------------------------


def load_approved_items(source: str | Sequence[Mapping[str, Any]] | Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """加载并校验用户明确批准的购买清单；缺省或空列表一律抛 ShopSafetyError(APPROVAL_REQUIRED)。"""
    if source is None or source == "":
        raise ShopSafetyError(
            "安全门禁拦截：--execute 购买模式必须显式提供 --approved-items <json>，严禁未经批准擅自购买",
            code="APPROVAL_REQUIRED",
        )
    raw: Any = source
    if isinstance(source, str):
        path = source.strip()
        if not os.path.isfile(path):
            raise ShopSafetyError(f"批准购买清单文件不存在: {path!r}", code="APPROVAL_FILE_MISSING")
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)

    if isinstance(raw, Mapping):
        entries = raw.get("approved_items") if isinstance(raw.get("approved_items"), list) else raw.get("items")
    elif isinstance(raw, list):
        entries = raw
    else:
        entries = None

    if not isinstance(entries, list) or len(entries) == 0:
        raise ShopSafetyError(
            "安全门禁拦截：approved_items 列表为空，严禁执行任何购买点击",
            code="APPROVAL_REQUIRED",
        )

    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise ShopSafetyError(f"approved_items[{idx}] 格式非法，必须为对象", code="INVALID_APPROVAL_ENTRY")
        name = str(entry.get("name") or "").strip()
        if not name:
            raise ShopSafetyError(f"approved_items[{idx}] 缺少商品名 name", code="INVALID_APPROVAL_ENTRY")
        qty = int(entry.get("quantity", entry.get("qty", 1)) or 0)
        if qty <= 0:
            raise ShopSafetyError(f"approved_items[{idx}]({name}) 购买数量必须 >= 1", code="INVALID_APPROVAL_ENTRY")
        exp_price = entry.get("expected_unit_price", entry.get("unit_price"))
        max_price = entry.get("max_unit_price")
        normalized.append(
            {
                "name": name,
                "quantity": qty,
                "expected_unit_price": int(exp_price) if (exp_price is not None and not isinstance(exp_price, bool)) else None,
                "max_unit_price": int(max_price) if (max_price is not None and not isinstance(max_price, bool)) else None,
                "currency": str(entry.get("currency") or "").strip(),
            }
        )
    return normalized


def _assert_popup_safe_for_purchase(
    popup_text: str,
    *,
    expected_name: str,
    expected_total_cost: int,
    skystone_unlocked: bool,
) -> None:
    """确认购买弹窗前强校验：零天空石（除非双确认）、零越界禁词、品名与总价匹配。"""
    nospace = _norm_text(popup_text)
    if not nospace:
        raise ShopSafetyError("确认购买弹窗 OCR 为空，Fail-Closed 拒绝确认", code="POPUP_OCR_EMPTY")

    if not skystone_unlocked and is_skystone_currency("", popup_text):
        raise ShopSafetyError(
            f"天空石硬拦截：确认弹窗命中天空石关键词（原文: {popup_text!r}），必须显式双传 --allow-skystone-purchase --confirm-skystone",
            code="SKYSTONE_PURCHASE_BLOCKED",
        )

    for kw in SHOP_POPUP_FORBIDDEN_KEYWORDS:
        kw_low = kw.lower()
        if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
            if kw_low in nospace:
                raise ShopSafetyError(
                    f"确认弹窗命中禁词 {kw!r}（原文: {popup_text!r}），立即取消",
                    code="POPUP_FORBIDDEN_KEYWORD",
                )
        elif re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", popup_text.lower()):
            raise ShopSafetyError(
                f"确认弹窗命中禁词 {kw!r}（原文: {popup_text!r}），立即取消",
                code="POPUP_FORBIDDEN_KEYWORD",
            )

    if _norm_text(expected_name) not in nospace:
        raise ShopSafetyError(
            f"确认弹窗商品名不匹配：期望包含 {expected_name!r}，实读 {popup_text!r}",
            code="POPUP_NAME_MISMATCH",
        )

    cost_digits = re.findall(r"[0-9][0-9,]*", popup_text)
    parsed_nums = {int(re.sub(r",", "", d)) for d in cost_digits if re.sub(r",", "", d).isdigit()}
    if expected_total_cost not in parsed_nums:
        raise ShopSafetyError(
            f"确认弹窗价格不匹配：期望总价 {expected_total_cost}，实读数字 {sorted(parsed_nums)}",
            code="POPUP_PRICE_MISMATCH",
        )


def execute_approved_purchases(
    *,
    driver: Any,
    scan_result: Mapping[str, Any],
    approved_items: str | Sequence[Mapping[str, Any]] | Mapping[str, Any] | None,
    dry_run: bool = True,
    allow_skystone_purchase: bool = False,
    confirm_skystone: bool = False,
    coords: Mapping[str, Any] | None = None,
    progress_callback: Callable[[str], None] | None = None,
    audit_log_path: str = "",
) -> dict[str, Any]:
    """执行确认式购买流水线（默认 dry_run 0 点击；execute 强制批准清单+天空石硬禁+弹窗核验+余额/限购回读）。"""
    skystone_unlocked = bool(allow_skystone_purchase and confirm_skystone)
    cfg = {**SHOP_COORDS, **(coords or {})}

    report = build_shop_audit_report(
        scan_result,
        allow_skystone_purchase=allow_skystone_purchase,
        confirm_skystone=confirm_skystone,
    )

    # Dry-run 模式严格 0 购买点击
    if dry_run:
        result = {
            **report,
            "mode": "dry_run",
            "executed_purchases": [],
            "skipped_items": [],
            "aborted": False,
            "abort_reason": "",
            "ok": True,
        }
        if audit_log_path:
            _atomic_write_text(audit_log_path, json.dumps(result, ensure_ascii=False, indent=2))
        return result

    # --execute 模式下先做强审批校验（未传批准列表直接报错，0 点击）
    approved = load_approved_items(approved_items)
    if driver is None:
        raise ShopAuditorError("执行购买模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

    items_by_norm: dict[str, dict[str, Any]] = {}
    for it in scan_result.get("items") or []:
        if isinstance(it, Mapping) and it.get("name"):
            items_by_norm[_norm_text(str(it["name"]))] = dict(it)

    cur_balance = report.get("current_balance")
    current_page = 0
    executed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    aborted = False
    abort_reason = ""
    abort_code = ""

    def _emit(msg: str) -> None:
        if progress_callback is not None:
            progress_callback(msg)

    try:
        for idx, req in enumerate(approved, start=1):
            req_name = req["name"]
            req_qty = int(req["quantity"])

            # 天空石硬拦截（清单层面）
            if not skystone_unlocked and is_skystone_currency(req.get("currency", ""), req_name):
                raise ShopSafetyError(
                    f"天空石硬拦截：批准项 {req_name!r} 涉及天空石消费，需显式双传 --allow-skystone-purchase --confirm-skystone",
                    code="SKYSTONE_PURCHASE_BLOCKED",
                )

            card = items_by_norm.get(_norm_text(req_name))
            if card is None:
                skipped.append({"name": req_name, "reason": "ITEM_NOT_FOUND_IN_SCAN"})
                _emit(f"[shop {idx}/{len(approved)}] 跳过 {req_name}：商店扫描未找到")
                continue
            if card.get("sold_out"):
                skipped.append({"name": req_name, "reason": "ALREADY_SOLD_OUT"})
                _emit(f"[shop {idx}/{len(approved)}] 跳过 {req_name}：已售罄")
                continue
            if not card.get("verified") or card.get("unit_price") is None or card.get("remaining") is None:
                skipped.append({"name": req_name, "reason": "UNCONFIRMED_CARD_DATA"})
                _emit(f"[shop {idx}/{len(approved)}] 跳过 {req_name}：卡片价格或限购未确认")
                continue

            # 天空石硬拦截（扫描卡片层面）
            if not skystone_unlocked and (
                card.get("is_skystone") or is_skystone_currency(str(card.get("currency") or ""), " ".join(card.get("raw_lines") or []))
            ):
                raise ShopSafetyError(
                    f"天空石硬拦截：商品 {req_name!r} 使用天空石计价，默认永久禁止购买",
                    code="SKYSTONE_PURCHASE_BLOCKED",
                )

            uprice = int(card["unit_price"])
            before_rem = int(card["remaining"])
            if req.get("expected_unit_price") is not None and uprice != int(req["expected_unit_price"]):
                raise ShopSafetyError(
                    f"单价不匹配：{req_name!r} 批准单价 {req['expected_unit_price']}，实读 {uprice}",
                    code="UNIT_PRICE_MISMATCH",
                )
            if req.get("max_unit_price") is not None and uprice > int(req["max_unit_price"]):
                raise ShopSafetyError(
                    f"单价超上限：{req_name!r} 上限 {req['max_unit_price']}，实读 {uprice}",
                    code="UNIT_PRICE_EXCEEDED",
                )
            buy_qty = min(req_qty, before_rem)
            if buy_qty <= 0:
                skipped.append({"name": req_name, "reason": "ZERO_REMAINING"})
                continue

            expected_cost = uprice * buy_qty
            if cur_balance is None:
                raise ShopSafetyError(
                    f"余额未确认（UNCONFIRMED），拒绝购买 {req_name!r}",
                    code="BALANCE_UNCONFIRMED",
                )
            if cur_balance < expected_cost:
                skipped.append(
                    {
                        "name": req_name,
                        "reason": "INSUFFICIENT_BALANCE",
                        "required": expected_cost,
                        "balance": cur_balance,
                    }
                )
                _emit(f"[shop {idx}/{len(approved)}] 跳过 {req_name}：余额不足（需 {expected_cost}，余 {cur_balance}）")
                continue

            # 翻至目标页并校验当前卡片品名一致后再点击购买（防多页错位误买）
            target_page = max(0, int(card.get("page", 0) or 0))
            if target_page != current_page:
                if target_page < current_page:
                    for _ in range(current_page):
                        driver.swipe(cfg["list_scroll_end"], cfg["list_scroll_start"], duration_ms=320, wait_s=0.30)
                    current_page = 0
                while current_page < target_page:
                    driver.swipe(cfg["list_scroll_start"], cfg["list_scroll_end"], duration_ms=320, wait_s=0.30)
                    current_page += 1
            driver.snap()

            slot_idx = int(card.get("slot_index", 0))
            card_box = cfg["card_rois"][min(slot_idx, len(cfg["card_rois"]) - 1)]
            pre_card_txt = str(driver.ocr_full(card_box) or "") if hasattr(driver, "ocr_full") else ""
            pre_card_parsed = parse_shop_card_ocr(
                pre_card_txt,
                default_currency=str(card.get("currency") or "event_token"),
                slot_index=slot_idx,
                page=target_page,
            )
            req_norm = _norm_text(req_name)
            pre_norm_full = _norm_text(pre_card_txt)
            pre_norm_name = _norm_text(str(pre_card_parsed.get("name") or ""))
            if not pre_norm_full or (req_norm not in pre_norm_full and pre_norm_name != req_norm):
                raise ShopSafetyError(
                    f"点击购买前卡片品名校验失败：期望 {req_name!r}（页 {target_page} 槽 {slot_idx}），实读 {pre_card_txt!r}",
                    code="CARD_SLOT_MISMATCH",
                    details={
                        "expected_name": req_name,
                        "target_page": target_page,
                        "slot_index": slot_idx,
                        "observed_text": pre_card_txt,
                    },
                )

            # 点击商品卡片购买按钮，唤出确认弹窗
            ys = cfg["card_buy_btn_ys"]
            btn_y = ys[min(slot_idx, len(ys) - 1)]
            driver.tap((int(cfg["card_buy_btn_x"]), int(btn_y)), wait_s=0.25)

            # 数量 > 1 时递增数量
            for _ in range(max(0, buy_qty - 1)):
                driver.tap(cfg["popup_qty_plus_tap"], wait_s=0.10)

            driver.snap()
            popup_txt = str(driver.ocr_full(cfg["popup_panel_roi"]) or "") if hasattr(driver, "ocr_full") else ""
            try:
                _assert_popup_safe_for_purchase(
                    popup_txt,
                    expected_name=req_name,
                    expected_total_cost=expected_cost,
                    skystone_unlocked=skystone_unlocked,
                )
            except ShopSafetyError:
                # 弹窗校验未通过：立即点取消熔断
                driver.tap(cfg["popup_cancel_tap"], wait_s=0.20)
                raise

            # 通过全部硬门禁：点击确认购买并关闭结算
            before_bal = cur_balance
            driver.tap(cfg["popup_confirm_tap"], wait_s=0.35)
            driver.tap(cfg["popup_close_result_tap"], wait_s=0.25)

            # 买后回读顶栏余额与卡片剩余限购次数
            driver.snap()
            after_bal_txt = str(driver.ocr_line(cfg["balance_roi"]) or "") if hasattr(driver, "ocr_line") else ""
            after_bal = parse_shop_balance_ocr(after_bal_txt)
            card_box = cfg["card_rois"][min(slot_idx, len(cfg["card_rois"]) - 1)]
            after_card_txt = str(driver.ocr_full(card_box) or "") if hasattr(driver, "ocr_full") else ""
            after_card = parse_shop_card_ocr(
                after_card_txt,
                default_currency=str(card.get("currency") or "event_token"),
                slot_index=slot_idx,
            )

            expected_after_bal = before_bal - expected_cost
            expected_after_rem = before_rem - buy_qty
            bal_ok = after_bal == expected_after_bal
            rem_ok = (after_card.get("remaining") == expected_after_rem) or (
                expected_after_rem == 0 and bool(after_card.get("sold_out"))
            )

            rec = {
                "name": req_name,
                "quantity": buy_qty,
                "unit_price": uprice,
                "total_cost": expected_cost,
                "currency": card["currency"],
                "before_balance": before_bal,
                "after_balance": after_bal,
                "expected_after_balance": expected_after_bal,
                "before_remaining": before_rem,
                "after_remaining": after_card.get("remaining"),
                "expected_after_remaining": expected_after_rem,
                "readback_verified": bool(bal_ok and rem_ok),
            }
            executed.append(rec)

            if not (bal_ok and rem_ok):
                raise ShopSafetyError(
                    f"买后回读核验失败（{req_name}）：余额 {before_bal}->{after_bal}(期望 {expected_after_bal})，"
                    f"限购 {before_rem}->{after_card.get('remaining')}(期望 {expected_after_rem})，已中止后续购买",
                    code="READBACK_MISMATCH",
                    details=rec,
                )

            cur_balance = after_bal
            _emit(
                f"[shop {idx}/{len(approved)}] 已购 {req_name} ×{buy_qty}（-{expected_cost}，"
                f"余额 {before_bal}→{after_bal}，限购 {before_rem}→{expected_after_rem}）"
            )
    except ShopSafetyError as exc:
        aborted = True
        abort_reason = str(exc)
        abort_code = exc.code
        result = {
            **report,
            "mode": "execute",
            "final_balance": cur_balance,
            "executed_purchases": executed,
            "skipped_items": skipped,
            "aborted": True,
            "abort_code": abort_code,
            "abort_reason": abort_reason,
            "ok": False,
        }
        if audit_log_path:
            _atomic_write_text(audit_log_path, json.dumps(result, ensure_ascii=False, indent=2))
        raise

    result = {
        **report,
        "mode": "execute",
        "final_balance": cur_balance,
        "executed_purchases": executed,
        "skipped_items": skipped,
        "aborted": aborted,
        "abort_code": abort_code,
        "abort_reason": abort_reason,
        "ok": True,
    }
    if audit_log_path:
        _atomic_write_text(audit_log_path, json.dumps(result, ensure_ascii=False, indent=2))
    return result


def format_shop_markdown(report: Mapping[str, Any]) -> str:
    """输出商店清点与购买优先级 Markdown 简报。"""
    bal = report.get("current_balance")
    bal_str = f"{bal:,}" if bal is not None else "待确认（UNCONFIRMED）"
    req_total = int(report.get("total_required_currency", 0))
    shortfall = report.get("shortfall")
    sf_str = f"{shortfall:,}" if shortfall is not None else "待确认（UNCONFIRMED）"

    lines: list[str] = [
        f"# 《第七史诗》{report.get('shop_label_zh', '商店')}清点与采购评估（mode={report.get('mode', 'dry_run')}）",
        "",
        f"- **货币**：{report.get('currency_name', '商店货币')} | **当前余额**：{bal_str} | "
        f"**推荐总需**：{req_total:,} | **缺口**：{sf_str}",
        f"- **天空石购买门禁**：{'已双确认解锁' if report.get('skystone_purchase_allowed') else '永久硬拦截（默认禁止）'}",
        "",
        "## 推荐购买优先级排序表",
        "",
        "| 优先级 | 分类 | 商品名 | 单价 | 剩余限购 | 买空总价 | 当前余额可买 |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: |",
    ]
    plan = report.get("affordable_plan") or []
    if plan:
        for row in plan:
            aff = row.get("affordable_qty_now")
            aff_str = str(aff) if aff is not None else "待确认"
            lines.append(
                f"| {row['priority_tier']} ({row['priority_weight']}) | {row['category_zh']} | "
                f"{row['name']} | {row['unit_price']:,} | {row['remaining']} | {row['total_cost']:,} | {aff_str} |"
            )
    else:
        lines.append("| — | — | 无可推荐购买项 | — | — | — | — |")
    lines.append("")

    blocked = report.get("blocked_skystone") or []
    if blocked:
        lines.append(f"- **已硬拦截天空石商品（{len(blocked)} 项）**：" + "、".join(str(x.get("name")) for x in blocked))
    sold = report.get("skipped_sold_out") or []
    if sold:
        lines.append(f"- **已售罄跳过（{len(sold)} 项）**：" + "、".join(str(x.get("name")) for x in sold))
    executed = report.get("executed_purchases") or []
    if executed:
        lines.append("")
        lines.append("## 实机确认式购买回读记录")
        for ex in executed:
            lines.append(
                f"- {ex['name']} ×{ex['quantity']}（-{ex['total_cost']:,}，"
                f"余额 {ex['before_balance']}→{ex['after_balance']}，"
                f"限购 {ex['before_remaining']}→{ex['after_remaining']}，"
                f"回读={'通过' if ex['readback_verified'] else '异常'}）"
            )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 3. 原子落盘与统一 CLI 契约（供 e7_cli.py 集成挂接）
# ---------------------------------------------------------------------------


def _atomic_write_text(path: str, content: str) -> None:
    if not path:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd_num, tmp_path = tempfile.mkstemp(prefix=".shop_auditor_", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd_num, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, abs_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def register_shop_auditor_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `shop-audit` 子命令。"""
    p = subparsers.add_parser(
        "shop-audit",
        help="暗影商会 / 降临交易所 / 支线活动商店逐项只读清点与确认式购买（默认 --dry-run）",
    )
    p.add_argument(
        "--shop",
        choices=list(SUPPORTED_SHOPS.keys()),
        default="shadow_merchant",
        help="商店类型（默认 shadow_merchant 暗影商会）",
    )
    p.add_argument("--mock-frames-dir", default="", help="离线 mock 帧目录（无需真机走通扫描与缺口计算）")
    p.add_argument("--approved-items", default="", help="--execute 必填：经用户明确批准的购买清单 JSON 路径")
    p.add_argument("--max-pages", type=int, default=5, help="最大滚屏扫描页数（默认 5）")
    p.add_argument(
        "--allow-skystone-purchase",
        action="store_true",
        default=False,
        help="允许购买天空石商品（须同时传 --confirm-skystone 才生效）",
    )
    p.add_argument(
        "--confirm-skystone",
        action="store_true",
        default=False,
        help="二次确认天空石购买解锁标志",
    )
    p.add_argument("--out-json", default="", help="输出商店清点/购买审计 JSON 路径")
    p.add_argument("--audit-log", default="", help="--out-json 别名（审计落盘路径）")
    p.add_argument("--out-md", default="", help="输出 Markdown 清点报告路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true", help="只读扫描与采购优先级评估，严格 0 购买点击（默认）")
    p.add_argument("--execute", action="store_true", help="按 --approved-items 逐项执行确认式购买")
    p.add_argument("--json-out", action="store_true", help="标准输出打印完整 JSON")
    return p


def run_shop_auditor_cli(args: Any) -> int:
    """`shop-audit` 子命令标准执行入口。"""
    shop_type = str(getattr(args, "shop", "shadow_merchant") or "shadow_merchant")
    mock_frames_dir = str(getattr(args, "mock_frames_dir", "") or "").strip()
    approved_path = str(getattr(args, "approved_items", "") or "").strip()
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    allow_sky = bool(getattr(args, "allow_skystone_purchase", False))
    confirm_sky = bool(getattr(args, "confirm_skystone", False))
    out_json = str(getattr(args, "out_json", "") or getattr(args, "audit_log", "") or "").strip()
    out_md = str(getattr(args, "out_md", "") or "").strip()

    driver: fd.E7FastDriver | None = None
    try:
        # --execute 前先校批准清单，缺批准清单直接 Fail-Closed 0 启动驱动
        if is_execute:
            load_approved_items(approved_path)
            if not mock_frames_dir:
                inst_raw = str(getattr(args, "nemu_instance_id", "") or "").strip()
                driver = fd.E7FastDriver(
                    adb=str(getattr(args, "adb", "") or "").strip(),
                    serial=str(getattr(args, "serial", "") or "").strip(),
                    nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                    nemu_instance_id=int(inst_raw) if inst_raw else None,
                    out_dir=str(getattr(args, "out_dir", "") or "").strip(),
                )

        scan = scan_shop_inventory(
            shop_type=shop_type,
            driver=driver,
            dry_run=not is_execute,
            mock_frames_dir=mock_frames_dir,
            max_pages=int(getattr(args, "max_pages", 5)),
        )
        result = execute_approved_purchases(
            driver=driver,
            scan_result=scan,
            approved_items=approved_path if is_execute else None,
            dry_run=not is_execute,
            allow_skystone_purchase=allow_sky,
            confirm_skystone=confirm_sky,
            progress_callback=(None if getattr(args, "json_out", False) else print),
            audit_log_path=out_json,
        )
        md_text = format_shop_markdown(result)
        if out_md:
            _atomic_write_text(out_md, md_text)
        if getattr(args, "json_out", False):
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(md_text, end="")
        return 0 if result.get("ok") else 1
    except (ShopAuditorError, FileNotFoundError, ValueError) as exc:
        err_payload = {
            "schema_version": SHOP_AUDITOR_SCHEMA_VERSION,
            "ok": False,
            "code": getattr(exc, "code", "SHOP_AUDITOR_ERROR"),
            "error": str(exc),
        }
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[shop-audit] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


register_subparser = register_shop_auditor_subparser
run_cli = run_shop_auditor_cli


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="《第七史诗》商店只读清点与确认式购买 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_shop_auditor_subparser(sub)

    if not raw_argv:
        raw_argv = ["shop-audit", "--dry-run"]
    elif raw_argv[0] not in ("shop-audit", "-h", "--help"):
        raw_argv = ["shop-audit", *raw_argv]

    args = parser.parse_args(raw_argv)
    return run_shop_auditor_cli(args)


if __name__ == "__main__":
    sys.exit(main())
