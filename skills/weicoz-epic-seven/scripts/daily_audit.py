#!/usr/bin/env python3
"""《第七史诗》每日 07:00 日清只读全链路 + 增量对比 + STATUS.md 变更草案（C1，开源零硬编码）。

核心能力：
1. 严格只读零消耗守卫（ReadOnlyGuard）：白名单动作 + 禁词熔断（严禁点击「使用/购买/兑换/召唤/出售/萃取/确认消耗」等写操作词条）+ dry_run 0 点击硬锁；
2. 背包 y=435 全 4 子页签（货币/成长/强化/制作）逐格单击只读解析右侧详情区品名与「目前持有 X 个」，Fail-Closed（未翻页或未读到返回 null / UNCONFIRMED，绝不估数或填 0）；
3. 联动 screen_inspector 只读巡检大厅核心资产、Buff 与活动中心（临期活动置顶告警 + 溢出行动力告警）；
4. 抓包增量对比引擎 diff_exports(prev_json, curr_json)：对比两次 Fribbels 实时导数，统计总英雄/6★/满 6/6、新增/新升 6★、新增/减少装备、结合 gear_eval.evaluate_batch 标出今日新增高潜神胚（Lv85/88 绿灯与赌速胚）、+15 / Lv90 / 15+速 件数变化；
5. 输出结构化 daily_snapshot.json 与脱敏 Markdown 日清简报 / STATUS.md 变更草案；默认 --dry-run，支持 --mock-frames-dir 离线回放与 --prev-export / --curr-export 纯离线增量对比模式。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_fast_driver as fd
import gear_eval as ge
import screen_inspector as si

DAILY_AUDIT_SCHEMA_VERSION: str = "1.0.0"
DEFAULT_URGENT_DAYS: float = si.DEFAULT_URGENT_DAYS
DEFAULT_ENERGY_OVERFLOW_THRESHOLD: int = 160

# ---------------------------------------------------------------------------
# 1. 严格只读零消耗守卫（动作白名单 & 写操作/消耗禁词黑名单）
# ---------------------------------------------------------------------------

SAFE_DAILY_READONLY_ACTIONS: frozenset[str] = frozenset(
    {
        *si.SAFE_READONLY_ACTIONS,
        "open_bag_other",
        "select_bag_subtab",
        "tap_bag_item_cell",
        "scroll_bag_subtab",
        "read_bag_detail",
        "open_lobby",
    }
)

# 严禁在日清只读流程中触碰的写操作/消耗禁词（含「使用/购买/兑换/召唤/出售/萃取/确认消耗」）
DAILY_FORBIDDEN_WRITE_KEYWORDS: tuple[str, ...] = (
    "使用",
    "购买",
    "購買",
    "兑换",
    "兌換",
    "召唤",
    "召喚",
    "出售",
    "萃取",
    "确认消耗",
    "確認消耗",
    "确认使用",
    "确认购买",
    "确认兑换",
    "全部领取",
    "一键领取",
    "领取奖励",
    "领取",
    "領取",
    "支付",
    "消耗",
    "恢复行动力",
    "使用生命之叶",
    "天空石购买",
    "解除装备",
    "更换装备",
    "强化",
    "重铸",
    "重置",
    "删除",
    "丢弃",
    "传送英雄",
    "use",
    "buy",
    "purchase",
    "exchange",
    "redeem",
    "summon",
    "sell",
    "extract",
    "confirm consume",
    "consume",
    "claim",
    "receive",
    "enhance",
    "reforge",
    "reset",
    "delete",
)

DAILY_HAZARD_POPUP_KEYWORDS: tuple[str, ...] = (
    *si.HAZARD_POPUP_KEYWORDS,
    "是否使用",
    "确认使用",
    "是否兑换",
    "确认兑换",
    "确认消耗",
    "使用道具",
    "消耗道具",
    "confirm use",
    "confirm exchange",
    "confirm consume",
)

SAFE_BAG_SUBTAB_LABELS: frozenset[str] = frozenset({"货币", "成长", "强化", "制作"})

# 1280x720 国际服简体中文背包「其他/消耗品」y=435 全 4 子页签标定坐标与右侧详情 ROI
BAG_SUBTAB_SPECS: tuple[dict[str, Any], ...] = (
    {"key": "currency", "label_zh": "货币", "tap_xy": (172, 435)},
    {"key": "growth", "label_zh": "成长", "tap_xy": (322, 435)},
    {"key": "enhance", "label_zh": "强化", "tap_xy": (472, 435)},
    {"key": "craft", "label_zh": "制作", "tap_xy": (622, 435)},
)

BAG_SUBTAB_BY_KEY: dict[str, dict[str, Any]] = {spec["key"]: spec for spec in BAG_SUBTAB_SPECS}

DAILY_BAG_COORDS: dict[str, Any] = {
    "lobby_bag_icon_tap": (1118, 36),
    "bag_items_main_tab_tap": (55, 435),
    "back_top_left": (48, 34),
    "grid_col_xs": (150, 265, 380, 495, 610),
    "grid_row_ys": (520, 625),
    "grid_scroll_start": (380, 640),
    "grid_scroll_end": (380, 470),
    # 右侧详情面板 ROI（品名区、持有数量区、整块详情区与防误点底部按钮检查区）
    "detail_panel_roi": (740, 120, 1245, 685),
    "detail_name_roi": (770, 130, 1220, 210),
    "detail_owned_roi": (770, 210, 1220, 310),
    "detail_action_btn_roi": (920, 610, 1220, 685),
}

# 匹配「目前持有 1,234 个」「持有 56 个」「持有数量: 88」「Owned: 12」等格式
_OWNED_COUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"目前持有\s*[:：]?\s*([0-9][0-9,，\s]*)\s*(?:个|個|张|張|枚|把|颗|顆|瓶|件|份)?"),
    re.compile(r"当前持有\s*[:：]?\s*([0-9][0-9,，\s]*)\s*(?:个|個|张|張|枚|把|颗|顆|瓶|件|份)?"),
    re.compile(r"持有数量\s*[:：]?\s*([0-9][0-9,，\s]*)\s*(?:个|個|张|張|枚|把|颗|顆|瓶|件|份)?"),
    re.compile(r"持有\s*[:：]?\s*([0-9][0-9,，\s]*)\s*(?:个|個|张|張|枚|把|颗|顆|瓶|件|份)"),
    re.compile(r"(?:owned|in\s+inventory)\s*[:：]?\s*([0-9][0-9,]*)", re.IGNORECASE),
)

_DETAIL_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:目前持有|当前持有|持有数量|持有|owned)", re.IGNORECASE),
    re.compile(r"^(?:使用|购买|兑换|出售|萃取|关闭|取消|详情)$"),
    re.compile(r"^[0-9,，/\s]+$"),
)


class DailyAuditError(RuntimeError):
    """每日日清流水线基础异常。"""

    def __init__(self, message: str, *, code: str = "DAILY_AUDIT_ERROR", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class ReadOnlyViolationError(DailyAuditError):
    """只读守卫熔断异常：非法动作、写操作禁词或高危消耗弹窗触发。"""

    def __init__(self, message: str, *, code: str = "READONLY_VIOLATION", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, details=details)


def _compact_lower(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).lower()


def _nospace_lower(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "").strip()).lower()


def find_forbidden_write_keywords(text: str) -> list[str]:
    """检测目标文本是否命中任何写操作/消耗禁词。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    compact = _compact_lower(raw)
    nospace = _nospace_lower(raw)
    hits: list[str] = []
    for kw in DAILY_FORBIDDEN_WRITE_KEYWORDS:
        kw_low = kw.lower()
        if kw == "强化":
            # 排除「强化石」道具名，仅拦截真正的强化操作词
            if re.search(r"强化(?!石)", nospace):
                hits.append(kw)
        elif any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
            if kw_low in nospace:
                hits.append(kw)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", compact):
                hits.append(kw)
    return hits


def find_hazard_popup_keywords(ocr_lines: Sequence[str]) -> list[str]:
    """检测整屏 OCR 是否出现消耗/写操作确认弹窗。"""
    joined = " | ".join(str(x or "") for x in ocr_lines)
    compact = _compact_lower(joined)
    nospace = _nospace_lower(joined)
    hits: list[str] = []
    for kw in DAILY_HAZARD_POPUP_KEYWORDS:
        kw_low = kw.lower()
        if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low):
            if kw_low in nospace:
                hits.append(kw)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", compact):
                hits.append(kw)
    return hits


class ReadOnlyGuard:
    """日清严格只读零消耗守卫：动作白名单 + 禁词熔断 + 弹窗防护 + dry_run 零点击硬锁。"""

    def __init__(self, *, dry_run: bool = True) -> None:
        self.dry_run = bool(dry_run)
        self.planned_actions: list[dict[str, Any]] = []
        self.executed_actions: list[dict[str, Any]] = []
        self.blocked_events: list[dict[str, Any]] = []

    def assert_action_allowed(self, action: str) -> None:
        if action not in SAFE_DAILY_READONLY_ACTIONS:
            evt = {"action": action, "code": "DISALLOWED_ACTION"}
            self.blocked_events.append(evt)
            raise ReadOnlyViolationError(
                f"只读守卫熔断：动作 '{action}' 不在日清只读白名单中，禁止执行",
                code="DISALLOWED_ACTION",
                details=evt,
            )

    def assert_text_safe_to_tap(self, action: str, text: str) -> None:
        if action == "select_bag_subtab" and _nospace_lower(text) in SAFE_BAG_SUBTAB_LABELS:
            return
        hits = find_forbidden_write_keywords(text)
        if not hits:
            return
        evt = {
            "action": action,
            "text": text,
            "matched_keywords": hits,
            "code": "FORBIDDEN_WRITE_KEYWORD",
        }
        self.blocked_events.append(evt)
        raise ReadOnlyViolationError(
            f"只读守卫熔断：动作 '{action}' 目标文本命中写操作禁词 {hits}（原文: {text!r}）",
            code="FORBIDDEN_WRITE_KEYWORD",
            details=evt,
        )

    def assert_popup_safe(self, ocr_lines: Sequence[str], *, context: str = "") -> None:
        hits = find_hazard_popup_keywords(ocr_lines)
        if hits:
            evt = {
                "context": context,
                "matched_keywords": hits,
                "code": "HAZARD_POPUP_DETECTED",
            }
            self.blocked_events.append(evt)
            raise ReadOnlyViolationError(
                f"只读守卫熔断：检测到高危消耗/写操作确认弹窗 {hits}（上下文: {context or 'unknown'}）",
                code="HAZARD_POPUP_DETECTED",
                details=evt,
            )

    def safe_tap(
        self,
        driver: Any,
        action: str,
        xy: tuple[int, int],
        *,
        label_text: str = "",
        check_box: tuple[int, int, int, int] | None = None,
        wait_s: float = 0.15,
        desc: str = "",
    ) -> dict[str, Any]:
        """受只读白名单与禁词双重保护的安全点击；严禁触碰「使用/购买/兑换/召唤/出售/萃取/确认消耗」。"""
        self.assert_action_allowed(action)
        observed = str(label_text or "").strip()
        if observed:
            self.assert_text_safe_to_tap(action, observed)

        rec: dict[str, Any] = {
            "type": "tap",
            "action": action,
            "xy": [int(xy[0]), int(xy[1])],
            "desc": desc,
            "dry_run": self.dry_run,
        }
        if self.dry_run:
            self.planned_actions.append(rec)
            return rec

        if driver is None:
            raise DailyAuditError("实时执行模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

        if check_box is not None and not observed and hasattr(driver, "ocr_line"):
            try:
                observed = str(driver.ocr_line(check_box) or "").strip()
            except Exception:
                observed = ""
            if observed:
                rec["observed_text"] = observed
                self.assert_text_safe_to_tap(action, observed)

        driver.tap((int(xy[0]), int(xy[1])), wait_s=wait_s)
        self.executed_actions.append(rec)
        return rec

    def safe_swipe(
        self,
        driver: Any,
        action: str,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        *,
        duration_ms: int = 320,
        wait_s: float = 0.30,
        desc: str = "",
    ) -> dict[str, Any]:
        """受只读白名单保护的安全翻页滑动。"""
        self.assert_action_allowed(action)
        rec: dict[str, Any] = {
            "type": "swipe",
            "action": action,
            "start_xy": [int(start_xy[0]), int(start_xy[1])],
            "end_xy": [int(end_xy[0]), int(end_xy[1])],
            "duration_ms": int(duration_ms),
            "desc": desc,
            "dry_run": self.dry_run,
        }
        if self.dry_run:
            self.planned_actions.append(rec)
            return rec

        if driver is None:
            raise DailyAuditError("实时执行模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

        driver.swipe(
            (int(start_xy[0]), int(start_xy[1])),
            (int(end_xy[0]), int(end_xy[1])),
            duration_ms=int(duration_ms),
            wait_s=wait_s,
        )
        self.executed_actions.append(rec)
        return rec

    def summary(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "readonly_enforced": True,
            "planned_count": len(self.planned_actions),
            "executed_count": len(self.executed_actions),
            "blocked_count": len(self.blocked_events),
            "planned_actions": list(self.planned_actions),
            "executed_actions": list(self.executed_actions),
            "blocked_events": list(self.blocked_events),
        }


# ---------------------------------------------------------------------------
# 2. 背包 y=435 全 4 子页签（货币/成长/强化/制作）右侧详情解析与巡检
# ---------------------------------------------------------------------------


def parse_owned_count(text: str) -> int | None:
    """从右侧详情区 OCR 文本中提取「目前持有 X 个」；解析失败严格返回 None（绝不填 0）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    for pat in _OWNED_COUNT_PATTERNS:
        m = pat.search(raw)
        if m:
            digits = re.sub(r"[,，\s]", "", m.group(1))
            if digits.isdigit():
                return int(digits)
    return None


def parse_bag_detail_ocr(
    ocr_lines: Sequence[str] | str,
    *,
    tab_key: str = "",
    cell_index: int | None = None,
) -> dict[str, Any]:
    """解析背包右侧详情面板 OCR：提取品名与「目前持有 X 个」，缺项严格 Fail-Closed 返回 null/UNCONFIRMED。"""
    if isinstance(ocr_lines, str):
        lines = [ln.strip() for ln in re.split(r"[\r\n|]+", ocr_lines) if ln.strip()]
    else:
        lines = [str(ln or "").strip() for ln in ocr_lines if str(ln or "").strip()]

    joined = "\n".join(lines)
    owned = parse_owned_count(joined)

    item_name: str | None = None
    for ln in lines:
        if any(pat.search(ln) for pat in _DETAIL_NOISE_PATTERNS):
            continue
        if len(ln) >= 2:
            item_name = ln
            break

    confirmed = bool(item_name) and owned is not None
    reason = ""
    if not item_name and owned is None:
        reason = "empty_detail_ocr"
    elif not item_name:
        reason = "missing_item_name"
    elif owned is None:
        reason = "missing_owned_count"

    return {
        "tab": tab_key,
        "cell_index": cell_index,
        "name": item_name,
        "count": owned,
        "status": "CONFIRMED" if confirmed else "UNCONFIRMED",
        "verified": confirmed,
        "reason": reason,
        "raw_lines": lines,
    }


def _load_json_file(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_mock_bag_tabs(mock_frames_dir: str) -> dict[str, Any] | None:
    """从 mock 目录加载背包 4 子页签模拟数据（支持 bag_tabs.json / daily_mock.json / 分页签文件）。"""
    if not mock_frames_dir or not os.path.isdir(mock_frames_dir):
        return None
    for fname in ("bag_tabs.json", "daily_mock.json"):
        fpath = os.path.join(mock_frames_dir, fname)
        if os.path.isfile(fpath):
            data = _load_json_file(fpath)
            if isinstance(data, dict):
                if isinstance(data.get("bag_tabs"), dict):
                    return data["bag_tabs"]
                if any(k in data for k in BAG_SUBTAB_BY_KEY):
                    return data
    collected: dict[str, Any] = {}
    for spec in BAG_SUBTAB_SPECS:
        k = spec["key"]
        fpath = os.path.join(mock_frames_dir, f"bag_{k}.json")
        if os.path.isfile(fpath):
            collected[k] = _load_json_file(fpath)
    return collected or None


def inspect_bag_subtabs(
    *,
    driver: Any = None,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    tabs: Sequence[str] | None = None,
    max_pages_per_tab: int = 3,
    guard: ReadOnlyGuard | None = None,
) -> dict[str, Any]:
    """只读巡检背包 y=435 全 4 子页签（货币/成长/强化/制作）逐格右侧详情。

    Fail-Closed：未翻页或未读到返回 status='UNCONFIRMED' 且 count=None，绝不估数或填 0。
    """
    active_guard = guard or ReadOnlyGuard(dry_run=(True if mock_frames_dir else dry_run))
    selected_keys = list(tabs) if tabs else [spec["key"] for spec in BAG_SUBTAB_SPECS]
    for k in selected_keys:
        if k not in BAG_SUBTAB_BY_KEY:
            raise DailyAuditError(f"未知背包子页签: {k!r}", code="INVALID_BAG_SUBTAB")

    # 1) 离线 Mock 回放模式
    if mock_frames_dir:
        mock_tabs = _load_mock_bag_tabs(mock_frames_dir) or {}
        tab_results: dict[str, Any] = {}
        unconfirmed_tabs: list[str] = []
        total_confirmed = 0
        total_unconfirmed = 0

        for key in selected_keys:
            spec = BAG_SUBTAB_BY_KEY[key]
            raw_tab = mock_tabs.get(key)
            if not isinstance(raw_tab, Mapping) or not raw_tab.get("scanned", True):
                tab_results[key] = {
                    "key": key,
                    "label_zh": spec["label_zh"],
                    "tap_xy": list(spec["tap_xy"]),
                    "scanned": False,
                    "pages_scanned": 0,
                    "reached_end": False,
                    "status": "UNCONFIRMED",
                    "reason": "tab_not_scrolled_or_missing",
                    "items": [],
                    "confirmed_count": 0,
                    "unconfirmed_count": 0,
                }
                unconfirmed_tabs.append(key)
                continue

            pages_scanned = int(raw_tab.get("pages_scanned", 0) or 0)
            reached_end = bool(raw_tab.get("reached_end", False))
            raw_cells = raw_tab.get("items") or raw_tab.get("cells") or []
            parsed_items: list[dict[str, Any]] = []
            seen_names: set[str] = set()
            c_ok = 0
            c_unc = 0
            for idx, cell in enumerate(raw_cells):
                if isinstance(cell, Mapping):
                    if "raw_ocr" in cell or "ocr_lines" in cell:
                        rec = parse_bag_detail_ocr(
                            cell.get("raw_ocr") or cell.get("ocr_lines") or [],
                            tab_key=key,
                            cell_index=idx,
                        )
                    else:
                        name = str(cell.get("name") or "").strip() or None
                        raw_cnt = cell.get("count")
                        cnt = int(raw_cnt) if (raw_cnt is not None and not isinstance(raw_cnt, bool)) else None
                        verified = bool(name) and cnt is not None
                        rec = {
                            "tab": key,
                            "cell_index": idx,
                            "name": name,
                            "count": cnt,
                            "status": "CONFIRMED" if verified else "UNCONFIRMED",
                            "verified": verified,
                            "reason": "" if verified else ("missing_owned_count" if name else "missing_item_name"),
                            "raw_lines": [],
                        }
                elif isinstance(cell, str):
                    rec = parse_bag_detail_ocr(cell, tab_key=key, cell_index=idx)
                else:
                    rec = parse_bag_detail_ocr([], tab_key=key, cell_index=idx)

                # 去重同名已确认道具，未确认项保留告警
                if rec["name"] and rec["verified"]:
                    if rec["name"] in seen_names:
                        continue
                    seen_names.add(rec["name"])
                if rec["verified"]:
                    c_ok += 1
                else:
                    c_unc += 1
                parsed_items.append(rec)

            # Fail-Closed：如果 pages_scanned <= 0 或未翻到底（reached_end=False），页签整体标 UNCONFIRMED
            tab_confirmed = pages_scanned > 0 and reached_end and c_unc == 0
            tab_reason = ""
            if pages_scanned <= 0:
                tab_reason = "not_scanned"
            elif not reached_end:
                tab_reason = "pagination_incomplete"
            elif c_unc > 0:
                tab_reason = "partial_item_unconfirmed"

            if not tab_confirmed:
                unconfirmed_tabs.append(key)

            total_confirmed += c_ok
            total_unconfirmed += c_unc
            tab_results[key] = {
                "key": key,
                "label_zh": spec["label_zh"],
                "tap_xy": list(spec["tap_xy"]),
                "scanned": pages_scanned > 0,
                "pages_scanned": pages_scanned,
                "reached_end": reached_end,
                "status": "CONFIRMED" if tab_confirmed else "UNCONFIRMED",
                "reason": tab_reason,
                "items": parsed_items,
                "confirmed_count": c_ok,
                "unconfirmed_count": c_unc,
            }

        return {
            "mode": "mock_offline",
            "readonly_enforced": True,
            "tabs": tab_results,
            "total_confirmed_items": total_confirmed,
            "total_unconfirmed_items": total_unconfirmed,
            "unconfirmed_tabs": unconfirmed_tabs,
            "all_confirmed": len(unconfirmed_tabs) == 0 and total_unconfirmed == 0,
        }

    # 2) Dry-run 规划模式（严格 0 实机点击，所有项 Fail-Closed 标 UNCONFIRMED）
    if dry_run or active_guard.dry_run:
        active_guard.safe_tap(
            driver,
            "open_bag_other",
            DAILY_BAG_COORDS["lobby_bag_icon_tap"],
            desc="规划：打开背包",
        )
        tab_results = {}
        for key in selected_keys:
            spec = BAG_SUBTAB_BY_KEY[key]
            active_guard.safe_tap(
                driver,
                "select_bag_subtab",
                spec["tap_xy"],
                label_text=spec["label_zh"],
                desc=f"规划：切换背包 y=435 子页签[{spec['label_zh']}]",
            )
            for r_idx, y in enumerate(DAILY_BAG_COORDS["grid_row_ys"]):
                for c_idx, x in enumerate(DAILY_BAG_COORDS["grid_col_xs"]):
                    active_guard.safe_tap(
                        driver,
                        "tap_bag_item_cell",
                        (x, y),
                        desc=f"规划：单击[{spec['label_zh']}]第{r_idx+1}行第{c_idx+1}格读取右侧详情",
                    )
            tab_results[key] = {
                "key": key,
                "label_zh": spec["label_zh"],
                "tap_xy": list(spec["tap_xy"]),
                "scanned": False,
                "pages_scanned": 0,
                "reached_end": False,
                "status": "UNCONFIRMED",
                "reason": "dry_run_not_executed",
                "items": [],
                "confirmed_count": 0,
                "unconfirmed_count": 0,
            }
        active_guard.safe_tap(
            driver,
            "navigate_back",
            DAILY_BAG_COORDS["back_top_left"],
            desc="规划：只读返回大厅",
        )
        return {
            "mode": "dry_run",
            "readonly_enforced": True,
            "tabs": tab_results,
            "total_confirmed_items": 0,
            "total_unconfirmed_items": 0,
            "unconfirmed_tabs": list(selected_keys),
            "all_confirmed": False,
        }

    # 3) 实时只读执行模式（全程受 ReadOnlyGuard 保护）
    if driver is None:
        raise DailyAuditError("背包实机只读巡检缺少 driver 实例", code="DRIVER_UNAVAILABLE")

    active_guard.safe_tap(
        driver,
        "open_bag_other",
        DAILY_BAG_COORDS["lobby_bag_icon_tap"],
        wait_s=0.35,
        desc="打开背包（只读）",
    )
    active_guard.safe_tap(
        driver,
        "open_bag_other",
        DAILY_BAG_COORDS["bag_items_main_tab_tap"],
        wait_s=0.25,
        desc="切至背包 y=435 消耗品/道具主栏",
    )

    tab_results = {}
    unconfirmed_tabs = []
    total_confirmed = 0
    total_unconfirmed = 0

    for key in selected_keys:
        spec = BAG_SUBTAB_BY_KEY[key]
        active_guard.safe_tap(
            driver,
            "select_bag_subtab",
            spec["tap_xy"],
            label_text=spec["label_zh"],
            wait_s=0.25,
            desc=f"切换背包 y=435 子页签[{spec['label_zh']}]",
        )
        items_found: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        pages_scanned = 0
        reached_end = False
        c_ok = 0
        c_unc = 0

        for page in range(max(1, int(max_pages_per_tab))):
            pages_scanned += 1
            page_new_names: list[str] = []
            page_empty_cells = 0

            cell_idx = 0
            for y in DAILY_BAG_COORDS["grid_row_ys"]:
                for x in DAILY_BAG_COORDS["grid_col_xs"]:
                    # 点击单元格前检查当前屏幕是否存在高危弹窗
                    active_guard.safe_tap(
                        driver,
                        "tap_bag_item_cell",
                        (x, y),
                        check_box=(max(0, x - 40), max(0, y - 20), min(1280, x + 40), min(720, y + 20)),
                        wait_s=0.15,
                        desc=f"单击[{spec['label_zh']}]P{page+1}单元格#{cell_idx}",
                    )
                    driver.snap()
                    raw_detail = ""
                    if hasattr(driver, "ocr_full"):
                        raw_detail = str(driver.ocr_full(DAILY_BAG_COORDS["detail_panel_roi"]) or "")
                    elif hasattr(driver, "ocr_line"):
                        n_txt = str(driver.ocr_line(DAILY_BAG_COORDS["detail_name_roi"]) or "")
                        o_txt = str(driver.ocr_line(DAILY_BAG_COORDS["detail_owned_roi"]) or "")
                        raw_detail = f"{n_txt}\n{o_txt}"

                    detail_lines = [ln.strip() for ln in re.split(r"[\r\n|]+", raw_detail) if ln.strip()]
                    active_guard.assert_popup_safe(detail_lines, context=f"bag_tab:{key}:p{page+1}:c{cell_idx}")

                    rec = parse_bag_detail_ocr(detail_lines, tab_key=key, cell_index=cell_idx)
                    cell_idx += 1

                    if not rec["raw_lines"]:
                        page_empty_cells += 1
                        continue
                    if rec["name"] and rec["verified"]:
                        if rec["name"] in seen_names:
                            continue
                        seen_names.add(rec["name"])
                        page_new_names.append(rec["name"])
                        c_ok += 1
                        items_found.append(rec)
                    else:
                        c_unc += 1
                        items_found.append(rec)

            if page_empty_cells > 0 or (page > 0 and not page_new_names):
                reached_end = True
                break
            if page + 1 < max(1, int(max_pages_per_tab)):
                active_guard.safe_swipe(
                    driver,
                    "scroll_bag_subtab",
                    DAILY_BAG_COORDS["grid_scroll_start"],
                    DAILY_BAG_COORDS["grid_scroll_end"],
                    wait_s=0.25,
                    desc=f"向下翻页[{spec['label_zh']}]至 P{page+2}",
                )

        tab_confirmed = pages_scanned > 0 and reached_end and c_unc == 0
        tab_reason = ""
        if not reached_end:
            tab_reason = "pagination_incomplete"
        elif c_unc > 0:
            tab_reason = "partial_item_unconfirmed"
        if not tab_confirmed:
            unconfirmed_tabs.append(key)

        total_confirmed += c_ok
        total_unconfirmed += c_unc
        tab_results[key] = {
            "key": key,
            "label_zh": spec["label_zh"],
            "tap_xy": list(spec["tap_xy"]),
            "scanned": True,
            "pages_scanned": pages_scanned,
            "reached_end": reached_end,
            "status": "CONFIRMED" if tab_confirmed else "UNCONFIRMED",
            "reason": tab_reason,
            "items": items_found,
            "confirmed_count": c_ok,
            "unconfirmed_count": c_unc,
        }

    active_guard.safe_tap(
        driver,
        "navigate_back",
        DAILY_BAG_COORDS["back_top_left"],
        wait_s=0.25,
        desc="背包 4 子页签只读巡检完毕，返回大厅",
    )

    return {
        "mode": "execute",
        "readonly_enforced": True,
        "tabs": tab_results,
        "total_confirmed_items": total_confirmed,
        "total_unconfirmed_items": total_unconfirmed,
        "unconfirmed_tabs": unconfirmed_tabs,
        "all_confirmed": len(unconfirmed_tabs) == 0 and total_unconfirmed == 0,
    }


# ---------------------------------------------------------------------------
# 3. 抓包增量对比引擎 diff_exports(prev_json, curr_json)
# ---------------------------------------------------------------------------


def _resolve_export_data(source: str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(source, Mapping):
        return dict(source)
    path = str(source or "").strip()
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(f"Fribbels 导出文件不存在: {path!r}")
    data = _load_json_file(path)
    if not isinstance(data, dict):
        raise ValueError(f"Fribbels 导出 JSON 根节点必须为对象: {path!r}")
    return data


def _hero_key(hero: Mapping[str, Any]) -> str:
    hid = str(hero.get("id") or "").strip()
    if hid:
        return hid
    return str(hero.get("name") or "").strip().lower()


def _hero_stars(hero: Mapping[str, Any]) -> int:
    for field in ("stars", "grade", "rarity", "promotion"):
        val = hero.get(field)
        if val is not None and not isinstance(val, bool):
            try:
                num = int(val)
                if num > 0:
                    return num
            except (TypeError, ValueError):
                pass
    # Fribbels 某些导出仅保留 level=60 且无 stars 字段时，level>=60 等价 6★
    lvl = hero.get("level")
    if lvl is not None and not isinstance(lvl, bool):
        try:
            if int(lvl) >= 60:
                return 6
        except (TypeError, ValueError):
            pass
    return 0


def _count_equipped_slots_by_hero(
    heroes: Sequence[Mapping[str, Any]],
    items: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    """统计每名英雄当前已穿戴部位数（兼容 ingameEquippedId 与 hero.equipment 双口径）。"""
    slots_by_hero: dict[str, set[str]] = defaultdict(set)
    hero_id_to_key: dict[str, str] = {}
    for h in heroes:
        hk = _hero_key(h)
        hid = str(h.get("id") or "").strip()
        if hid:
            hero_id_to_key[hid] = hk
        eq = h.get("equipment")
        if isinstance(eq, Mapping):
            for slot_name, eq_item in eq.items():
                if isinstance(eq_item, Mapping) and (eq_item.get("id") or eq_item.get("gear")):
                    slots_by_hero[hk].add(str(eq_item.get("gear") or slot_name))
        elif isinstance(eq, list):
            for idx, eq_item in enumerate(eq):
                if isinstance(eq_item, Mapping):
                    slots_by_hero[hk].add(str(eq_item.get("gear") or idx))

    for it in items:
        eid = str(it.get("ingameEquippedId") or it.get("equippedById") or "").strip()
        if eid and eid in hero_id_to_key:
            hk = hero_id_to_key[eid]
            gear_slot = str(it.get("gear") or it.get("id") or "")
            if gear_slot:
                slots_by_hero[hk].add(gear_slot)

    return {hk: len(s) for hk, s in slots_by_hero.items()}


def _summarize_item(
    item: Mapping[str, Any],
    ev: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sn = str(item.get("set") or "")
    gr = str(item.get("gear") or "")
    rk = str(item.get("rank") or "")
    enh = int(item.get("enhance", 0) or 0)
    main = item.get("main") if isinstance(item.get("main"), Mapping) else {}
    mtype = str(main.get("type") or "")
    mval = main.get("value")
    subs_raw = item.get("substats") if isinstance(item.get("substats"), list) else []
    subs_zh: list[str] = []
    for sub in subs_raw:
        if isinstance(sub, Mapping):
            st = str(sub.get("type") or "")
            sv = sub.get("value")
            subs_zh.append(f"{ge.STAT_ZH.get(st, st)}+{sv}")

    lv = int(ev.get("effective_level", ge.effective_level(dict(item)))) if ev else ge.effective_level(dict(item))
    spd = int(ev.get("spd", round(ge.spd_sub(dict(item))))) if ev else int(round(ge.spd_sub(dict(item))))
    es = float(ev.get("es", ge.est_ingame_es(dict(item)))) if ev else float(ge.est_ingame_es(dict(item)))
    gs = float(ev.get("gs", ge.calc_gs(dict(item)))) if ev else float(ge.calc_gs(dict(item)))
    verdict = str(ev.get("verdict") or "") if ev else ""

    return {
        "id": str(item.get("id") or ""),
        "set": sn,
        "set_zh": ge.set_display_name(sn),
        "gear": gr,
        "gear_zh": ge.GEAR_ZH.get(gr, gr),
        "rank": rk,
        "rank_zh": ge.RANK_ZH.get(rk, rk),
        "level": lv,
        "enhance": enh,
        "main_type": mtype,
        "main_zh": f"{ge.STAT_ZH.get(mtype, mtype)} {mval}" if mtype else "",
        "substats_zh": subs_zh,
        "es": round(es, 1),
        "gs": round(gs, 1),
        "spd": spd,
        "verdict": verdict,
        "in_storage": ge.is_in_storage(dict(item)),
    }


def _classify_high_potential(item: Mapping[str, Any], ev: Mapping[str, Any]) -> list[str]:
    """结合 gear_eval.evaluate_batch 判定结果标出新增 Lv85/88 高潜神胚（绿灯/赌速/K8）。"""
    lv = int(ev.get("effective_level", ge.effective_level(dict(item))))
    enh = int(item.get("enhance", 0) or 0)
    verdict = str(ev.get("verdict") or "")
    tags: list[str] = []

    if lv in (85, 88) and enh < 15:
        if "绿灯继续强" in verdict or verdict.startswith("✅绿灯"):
            tags.append("lv85_88_green_light")
        if "赌速达标" in verdict or verdict.startswith("🔥赌速"):
            tags.append("speed_gamble")
        if verdict.startswith("💎") or any("K8" in str(a) for a in (ev.get("archetypes") or [])):
            tags.append("k8_or_cross_keep")
    elif lv >= 85 and enh == 15:
        if "高速保护" in verdict or int(ev.get("spd", 0)) >= 15:
            tags.append("p15_high_speed")
        elif "成品保留" in verdict and float(ev.get("reforged_es", ev.get("es", 0))) >= 95.0:
            tags.append("p15_godroll")
    return tags


def diff_exports(
    prev_json: str | Mapping[str, Any],
    curr_json: str | Mapping[str, Any],
    *,
    fribbels_dir: str = "",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对比两次 Fribbels 实时导数，输出英雄/6★/满6/6、新增/减少装备、神胚与 +15/Lv90/15+速变化。"""
    prev_data = _resolve_export_data(prev_json)
    curr_data = _resolve_export_data(curr_json)

    _, zh_map = ge.load_fribbels_meta(fribbels_dir or None)

    def _hero_zh(hero: Mapping[str, Any]) -> str:
        name = str(hero.get("name") or "")
        return str(hero.get("name_zh") or zh_map.get(name, name))

    prev_heroes = [h for h in (prev_data.get("heroes") or []) if isinstance(h, Mapping)]
    curr_heroes = [h for h in (curr_data.get("heroes") or []) if isinstance(h, Mapping)]
    prev_items = [dict(i) for i in (prev_data.get("items") or []) if isinstance(i, Mapping)]
    curr_items = [dict(i) for i in (curr_data.get("items") or []) if isinstance(i, Mapping)]

    prev_h_map = {_hero_key(h): h for h in prev_heroes}
    curr_h_map = {_hero_key(h): h for h in curr_heroes}

    prev_eq_cnt = _count_equipped_slots_by_hero(prev_heroes, prev_items)
    curr_eq_cnt = _count_equipped_slots_by_hero(curr_heroes, curr_items)

    prev_6star = {k for k, h in prev_h_map.items() if _hero_stars(h) >= 6}
    curr_6star = {k for k, h in curr_h_map.items() if _hero_stars(h) >= 6}

    prev_full6 = {k for k in prev_h_map if prev_eq_cnt.get(k, 0) >= 6}
    curr_full6 = {k for k in curr_h_map if curr_eq_cnt.get(k, 0) >= 6}

    new_heroes: list[dict[str, Any]] = []
    newly_6star_heroes: list[dict[str, Any]] = []
    removed_heroes: list[dict[str, Any]] = []

    for k, h in curr_h_map.items():
        stars = _hero_stars(h)
        h_rec = {
            "id": str(h.get("id") or ""),
            "name": str(h.get("name") or ""),
            "name_zh": _hero_zh(h),
            "stars": stars,
            "equipped_slots": curr_eq_cnt.get(k, 0),
        }
        if k not in prev_h_map:
            new_heroes.append(h_rec)
            if stars >= 6:
                newly_6star_heroes.append({**h_rec, "reason": "new_hero_6star"})
        elif stars >= 6 and k not in prev_6star:
            newly_6star_heroes.append({**h_rec, "prev_stars": _hero_stars(prev_h_map[k]), "reason": "promoted_to_6star"})

    for k, h in prev_h_map.items():
        if k not in curr_h_map:
            removed_heroes.append(
                {
                    "id": str(h.get("id") or ""),
                    "name": str(h.get("name") or ""),
                    "name_zh": _hero_zh(h),
                    "stars": _hero_stars(h),
                }
            )

    prev_i_map = {str(i.get("id") or f"idx_{idx}"): i for idx, i in enumerate(prev_items)}
    curr_i_map = {str(i.get("id") or f"idx_{idx}"): i for idx, i in enumerate(curr_items)}

    added_raw = [curr_i_map[iid] for iid in curr_i_map if iid not in prev_i_map]
    removed_raw = [prev_i_map[iid] for iid in prev_i_map if iid not in curr_i_map]

    # 使用 curr_items 建立 AccountProfile，对新增装备批量跑 gear_eval.evaluate_batch
    profile = ge.AccountProfile.from_items(curr_items, rules=rules) if curr_items else ge.AccountProfile.for_stage("mid_late", rules=rules)
    added_evals = ge.evaluate_batch(added_raw, profile=profile, rules=rules) if added_raw else []

    added_items_summary: list[dict[str, Any]] = []
    new_high_potential_items: list[dict[str, Any]] = []
    for it, ev in zip(added_raw, added_evals):
        summary = _summarize_item(it, ev)
        tags = _classify_high_potential(it, ev)
        summary["potential_tags"] = tags
        added_items_summary.append(summary)
        if tags:
            new_high_potential_items.append(summary)

    removed_items_summary = [_summarize_item(it) for it in removed_raw]

    def _gear_counts(items: Sequence[dict[str, Any]]) -> dict[str, int]:
        p15 = sum(1 for i in items if int(i.get("enhance", 0) or 0) == 15)
        lv90 = sum(1 for i in items if ge.effective_level(i) >= 90)
        spd15 = sum(1 for i in items if int(round(ge.spd_sub(i))) >= 15)
        return {"total": len(items), "plus15": p15, "lv90": lv90, "spd15_plus": spd15}

    prev_gc = _gear_counts(prev_items)
    curr_gc = _gear_counts(curr_items)

    def _delta_box(prev_val: int, curr_val: int) -> dict[str, int]:
        return {"prev": prev_val, "curr": curr_val, "delta": curr_val - prev_val}

    # 按高潜优先级排序：赌速 / 绿灯 / ES 降序
    new_high_potential_items.sort(
        key=lambda x: (
            1 if "speed_gamble" in x["potential_tags"] else 0,
            1 if "lv85_88_green_light" in x["potential_tags"] else 0,
            x["spd"],
            x["es"],
        ),
        reverse=True,
    )

    return {
        "schema_version": DAILY_AUDIT_SCHEMA_VERSION,
        "account_stage": profile.stage,
        "heroes": {
            "total": _delta_box(len(prev_heroes), len(curr_heroes)),
            "six_star": _delta_box(len(prev_6star), len(curr_6star)),
            "full_6_equipped": _delta_box(len(prev_full6), len(curr_full6)),
            "new_heroes": new_heroes,
            "newly_6star_heroes": newly_6star_heroes,
            "removed_heroes": removed_heroes,
        },
        "items": {
            "total": _delta_box(prev_gc["total"], curr_gc["total"]),
            "plus15": _delta_box(prev_gc["plus15"], curr_gc["plus15"]),
            "lv90": _delta_box(prev_gc["lv90"], curr_gc["lv90"]),
            "spd15_plus": _delta_box(prev_gc["spd15_plus"], curr_gc["spd15_plus"]),
            "added_count": len(added_items_summary),
            "removed_count": len(removed_items_summary),
            "added_items": added_items_summary,
            "removed_items": removed_items_summary,
            "new_high_potential_items": new_high_potential_items,
        },
    }


# ---------------------------------------------------------------------------
# 4. 告警聚合、日清全链路编排、Markdown 简报与 STATUS.md 变更草案
# ---------------------------------------------------------------------------


def build_daily_alerts(
    *,
    resources: Mapping[str, Any] | None = None,
    events: Mapping[str, Any] | None = None,
    bag_tabs: Mapping[str, Any] | None = None,
    energy_overflow_threshold: int = DEFAULT_ENERGY_OVERFLOW_THRESHOLD,
) -> list[dict[str, Any]]:
    """生成置顶告警列表：临期活动置顶告警、溢出行动力告警、未核验项告警。"""
    alerts: list[dict[str, Any]] = []

    # 1) 临期活动 / 可领活动置顶告警
    if isinstance(events, Mapping):
        for ev_al in events.get("alerts") or []:
            if not isinstance(ev_al, Mapping):
                continue
            alerts.append(
                {
                    "category": "urgent_event",
                    "priority": 100 if str(ev_al.get("alert_level") or "").lower() == "critical" else 90,
                    "level": str(ev_al.get("alert_level") or "warn").upper(),
                    "title": f"临期/待领活动：{ev_al.get('title') or '未命名活动'}",
                    "detail": str(ev_al.get("reason") or "存在未领奖励或即将到期"),
                    "pending_rewards": list(ev_al.get("pending_rewards") or []),
                }
            )

    # 2) 溢出行动力告警
    if isinstance(resources, Mapping):
        metrics = resources.get("metrics") if isinstance(resources.get("metrics"), Mapping) else {}
        energy = metrics.get("energy") if isinstance(metrics.get("energy"), Mapping) else {}
        if energy.get("verified") and energy.get("value") is not None:
            cur_val = int(energy["value"])
            max_val = int(energy["max_value"]) if energy.get("max_value") is not None else None
            overflow_by_cap = max_val is not None and cur_val > max_val
            overflow_by_thresh = cur_val >= int(energy_overflow_threshold)
            if overflow_by_cap or overflow_by_thresh:
                cap_txt = f"{cur_val}/{max_val}" if max_val is not None else str(cur_val)
                alerts.append(
                    {
                        "category": "energy_overflow",
                        "priority": 85,
                        "level": "HIGH",
                        "title": f"行动力溢出告警（当前 {cap_txt}）",
                        "detail": (
                            f"当前行动力 {cap_txt} 已超出自然恢复上限或告警阈值({energy_overflow_threshold})，"
                            "请优先消耗行动力避免自然回复损失。"
                        ),
                    }
                )
        elif energy:
            alerts.append(
                {
                    "category": "unconfirmed_resource",
                    "priority": 50,
                    "level": "INFO",
                    "title": "行动力读数待确认（UNCONFIRMED）",
                    "detail": f"原因：{energy.get('reason') or '未实屏核验'}，绝不估数。",
                }
            )

    # 3) 背包子页签未翻页/未确认告警
    if isinstance(bag_tabs, Mapping):
        unc_tabs = bag_tabs.get("unconfirmed_tabs") or []
        if unc_tabs:
            labels = "、".join(BAG_SUBTAB_BY_KEY.get(k, {}).get("label_zh", k) for k in unc_tabs)
            alerts.append(
                {
                    "category": "unconfirmed_bag_tabs",
                    "priority": 60,
                    "level": "WARN",
                    "title": f"背包 4 子页签存在未完整翻页/未确认项（{labels}）",
                    "detail": "按 Fail-Closed 原则已全部标为 UNCONFIRMED / null，绝不估数或填 0。",
                }
            )

    alerts.sort(key=lambda a: -int(a.get("priority", 0)))
    return alerts


def run_daily_audit(
    *,
    driver: Any = None,
    dry_run: bool = True,
    mock_frames_dir: str = "",
    prev_export: str | Mapping[str, Any] | None = None,
    curr_export: str | Mapping[str, Any] | None = None,
    fribbels_dir: str = "",
    rules: dict[str, Any] | None = None,
    urgent_days: float = DEFAULT_URGENT_DAYS,
    energy_overflow_threshold: int = DEFAULT_ENERGY_OVERFLOW_THRESHOLD,
    max_pages_per_tab: int = 3,
    skip_screen: bool = False,
) -> dict[str, Any]:
    """执行每日 07:00 日清全链路（支持纯离线增量对比、Mock 帧回放、Dry-Run 与只读实机）。"""
    has_diff_inputs = prev_export is not None and curr_export is not None
    diff_only = bool(skip_screen) or (has_diff_inputs and not mock_frames_dir and dry_run and driver is None)

    if diff_only:
        mode = "diff_only"
    elif mock_frames_dir:
        mode = "mock_offline"
    elif dry_run:
        mode = "dry_run"
    else:
        mode = "execute"

    guard = ReadOnlyGuard(dry_run=(True if mode != "execute" else False))
    si_guard = si.ReadOnlyGuard(dry_run=(True if mode != "execute" else False))

    lobby_resources: dict[str, Any] | None = None
    buffs: dict[str, Any] | None = None
    events: dict[str, Any] | None = None
    bag_tabs: dict[str, Any] | None = None

    if not diff_only:
        lobby_resources = si.inspect_resources(
            driver=driver,
            dry_run=(mode != "execute"),
            mock_frames_dir=mock_frames_dir,
            guard=si_guard,
        )
        buffs = si.inspect_buffs(
            driver=driver,
            dry_run=(mode != "execute"),
            mock_frames_dir=mock_frames_dir,
            guard=si_guard,
        )
        events = si.inspect_events(
            driver=driver,
            dry_run=(mode != "execute"),
            mock_frames_dir=mock_frames_dir,
            urgent_days=urgent_days,
            guard=si_guard,
        )
        bag_tabs = inspect_bag_subtabs(
            driver=driver,
            dry_run=(mode != "execute"),
            mock_frames_dir=mock_frames_dir,
            max_pages_per_tab=max_pages_per_tab,
            guard=guard,
        )

    export_diff: dict[str, Any] | None = None
    if has_diff_inputs:
        export_diff = diff_exports(
            prev_export,  # type: ignore[arg-type]
            curr_export,  # type: ignore[arg-type]
            fribbels_dir=fribbels_dir,
            rules=rules,
        )

    alerts = build_daily_alerts(
        resources=lobby_resources,
        events=events,
        bag_tabs=bag_tabs,
        energy_overflow_threshold=energy_overflow_threshold,
    )

    return {
        "schema_version": DAILY_AUDIT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "readonly_enforced": True,
        "ok": True,
        "alerts": alerts,
        "lobby_resources": lobby_resources,
        "buffs": buffs,
        "events": events,
        "bag_tabs": bag_tabs,
        "export_diff": export_diff,
        "guard": guard.summary(),
        "screen_inspector_guard": si_guard.summary(),
    }


def _fmt_delta(box: Mapping[str, Any]) -> str:
    prev_v = int(box.get("prev", 0))
    curr_v = int(box.get("curr", 0))
    delta = int(box.get("delta", curr_v - prev_v))
    sign = f"+{delta}" if delta > 0 else str(delta)
    return f"{prev_v} → {curr_v} ({sign})"


def format_status_draft(snapshot: Mapping[str, Any]) -> str:
    """生成可直接粘贴至 STATUS.md 的脱敏变更草案。"""
    ts = str(snapshot.get("generated_at") or "")[:10] or "YYYY-MM-DD"
    lines: list[str] = [
        f"## STATUS.md 日清变更草案（{ts}）",
        "",
        "### 1. 待办与置顶告警",
    ]
    alerts = snapshot.get("alerts") or []
    if alerts:
        for al in alerts:
            lines.append(f"- `[{al.get('level', 'WARN')}]` {al.get('title')} — {al.get('detail')}")
    else:
        lines.append("- 今日无临期活动或行动力溢出告警。")
    lines.append("")

    res = snapshot.get("lobby_resources")
    if isinstance(res, Mapping):
        metrics = res.get("metrics") or {}
        lines.append("### 2. 核心资产基线更新（零估数，未确认标 UNCONFIRMED）")
        for key in ("gold", "skystone", "leif", "energy", "covenant_bookmarks", "mystic_medals", "equipment_bag", "equipment_vault"):
            m = metrics.get(key) if isinstance(metrics, Mapping) else None
            spec = si.RESOURCE_ROIS.get(key, {"label_zh": key, "kind": "int"})
            if not isinstance(m, Mapping) or not m.get("verified"):
                val_str = "待确认（UNCONFIRMED）"
            elif spec["kind"] == "capacity":
                val_str = f"{m.get('used')}/{m.get('max')}"
            elif spec["kind"] == "energy":
                val_str = f"{m.get('value')}/{m.get('max_value')}" if m.get("max_value") is not None else str(m.get("value"))
            else:
                val_str = f"{int(m['value']):,}"
            lines.append(f"- {spec['label_zh']}：{val_str}")
        lines.append("")

    bag = snapshot.get("bag_tabs")
    if isinstance(bag, Mapping):
        lines.append("### 3. 背包 4 子页签道具变更（货币/成长/强化/制作）")
        tabs_map = bag.get("tabs") or {}
        for spec in BAG_SUBTAB_SPECS:
            k = spec["key"]
            t = tabs_map.get(k) or {}
            status = t.get("status", "UNCONFIRMED")
            items = t.get("items") or []
            if not items:
                lines.append(f"- **{spec['label_zh']}**（{status}）：待确认 / 暂无记录")
            else:
                parts = []
                for it in items:
                    nm = it.get("name") or "未识别道具"
                    cnt = f"{int(it['count']):,}" if it.get("count") is not None else "UNCONFIRMED"
                    parts.append(f"{nm}×{cnt}")
                lines.append(f"- **{spec['label_zh']}**（{status}）：{'、'.join(parts)}")
        lines.append("")

    diff = snapshot.get("export_diff")
    if isinstance(diff, Mapping):
        h = diff.get("heroes") or {}
        it = diff.get("items") or {}
        lines.append("### 4. 实时导出增量摘要")
        lines.append(
            f"- 英雄总数：{_fmt_delta(h.get('total', {}))} | "
            f"6★ 英雄：{_fmt_delta(h.get('six_star', {}))} | "
            f"满 6/6 穿戴：{_fmt_delta(h.get('full_6_equipped', {}))}"
        )
        lines.append(
            f"- 装备总数：{_fmt_delta(it.get('total', {}))} | "
            f"+15：{_fmt_delta(it.get('plus15', {}))} | "
            f"Lv90：{_fmt_delta(it.get('lv90', {}))} | "
            f"15+速：{_fmt_delta(it.get('spd15_plus', {}))}"
        )
        new6 = h.get("newly_6star_heroes") or []
        if new6:
            lines.append("- 新增/新升 6★：" + "、".join(str(x.get("name_zh") or x.get("name")) for x in new6))
        hp = it.get("new_high_potential_items") or []
        if hp:
            lines.append(f"- 今日新增高潜胚（共 {len(hp)} 件）：")
            for p in hp[:10]:
                lines.append(
                    f"  - Lv{p['level']}+{p['enhance']} {p['set_zh']}{p['gear_zh']}"
                    f"（{p['main_zh']} | 速{p['spd']} | ES={p['es']} | {p['verdict']}）"
                )
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def format_daily_markdown(snapshot: Mapping[str, Any]) -> str:
    """生成完整脱敏日清简报（含置顶告警、大厅资产、背包 4 子页签、导数增量与 STATUS 草案）。"""
    lines: list[str] = [
        f"# 《第七史诗》每日 07:00 日清简报（mode={snapshot.get('mode', 'unknown')}）",
        "",
        f"- **只读零消耗守卫**：`readonly_enforced={snapshot.get('readonly_enforced', True)}`",
        "",
    ]

    alerts = snapshot.get("alerts") or []
    lines.append("## 置顶告警")
    lines.append("")
    if alerts:
        for al in alerts:
            lines.append(f"- `[{al.get('level', 'WARN')}]` **{al.get('title')}**：{al.get('detail')}")
    else:
        lines.append("- 无置顶告警。")
    lines.append("")

    res = snapshot.get("lobby_resources")
    if isinstance(res, Mapping):
        lines.append(si.format_resources_markdown(res))
        lines.append("")

    bag = snapshot.get("bag_tabs")
    if isinstance(bag, Mapping):
        lines.extend(
            [
                "## 背包 y=435 全 4 子页签只读清点",
                "",
                "| 子页签 | 核验状态 | 翻页数 | 道具明细（未确认绝不填 0） |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        tabs_map = bag.get("tabs") or {}
        for spec in BAG_SUBTAB_SPECS:
            k = spec["key"]
            t = tabs_map.get(k) or {}
            st = str(t.get("status") or "UNCONFIRMED")
            pg = int(t.get("pages_scanned", 0) or 0)
            items = t.get("items") or []
            if not items:
                detail = f"待确认（{t.get('reason') or 'UNCONFIRMED'}）"
            else:
                detail = "；".join(
                    f"{it.get('name') or '未知'}: {it['count']:,}" if it.get("count") is not None else f"{it.get('name') or '未知'}: UNCONFIRMED"
                    for it in items
                )
            lines.append(f"| {spec['label_zh']} | {st} | {pg} | {detail} |")
        lines.append("")

    diff = snapshot.get("export_diff")
    if isinstance(diff, Mapping):
        h = diff.get("heroes") or {}
        it = diff.get("items") or {}
        lines.extend(
            [
                "## 抓包增量对比（Fribbels 导出）",
                "",
                "| 指标 | 变化 |",
                "| :--- | :--- |",
                f"| 英雄总数 | {_fmt_delta(h.get('total', {}))} |",
                f"| 6★ 英雄数 | {_fmt_delta(h.get('six_star', {}))} |",
                f"| 满 6/6 穿戴英雄 | {_fmt_delta(h.get('full_6_equipped', {}))} |",
                f"| 装备总数 | {_fmt_delta(it.get('total', {}))} |",
                f"| +15 装备数 | {_fmt_delta(it.get('plus15', {}))} |",
                f"| Lv90 装备数 | {_fmt_delta(it.get('lv90', {}))} |",
                f"| 15+速 装备数 | {_fmt_delta(it.get('spd15_plus', {}))} |",
                "",
            ]
        )
        new6 = h.get("newly_6star_heroes") or []
        if new6:
            lines.append("**新增/新升 6★ 英雄**：" + "、".join(str(x.get("name_zh") or x.get("name")) for x in new6))
            lines.append("")
        hp = it.get("new_high_potential_items") or []
        if hp:
            lines.append(f"**今日新增高潜神胚 / 赌速胚（{len(hp)} 件）**：")
            for p in hp:
                lines.append(
                    f"- Lv{p['level']}+{p['enhance']} {p['set_zh']}{p['gear_zh']} "
                    f"[{p['main_zh']}] ({', '.join(p['substats_zh'])}) "
                    f"ES={p['es']} 速={p['spd']} → {p['verdict']}"
                )
            lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(format_status_draft(snapshot).rstrip())
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 5. 原子落盘与统一 CLI 契约（供 e7_cli.py 集成挂接）
# ---------------------------------------------------------------------------


def _atomic_write_text(path: str, content: str) -> None:
    if not path:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd_num, tmp_path = tempfile.mkstemp(prefix=".daily_audit_", suffix=".tmp", dir=parent or ".")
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


def register_daily_audit_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `daily-audit` 子命令。"""
    p = subparsers.add_parser(
        "daily-audit",
        help="每日 07:00 日清只读全链路 + 背包 4 子页签逐格清点 + 抓包增量对比与 STATUS 草案",
    )
    p.add_argument("--prev-export", default="", help="上一次 Fribbels 实时导出 JSON 路径（用于增量对比）")
    p.add_argument("--curr-export", default="", help="本次 Fribbels 实时导出 JSON 路径（用于增量对比）")
    p.add_argument("--fribbels-dir", default="", help="可选 Fribbels 安装目录（用于自动简体中文译名）")
    p.add_argument("--mock-frames-dir", default="", help="离线 mock 帧目录（支持大厅/活动/背包 4 子页签回放）")
    p.add_argument("--urgent-days", type=float, default=DEFAULT_URGENT_DAYS, help="临期活动置顶告警天数阈值（默认 3 天）")
    p.add_argument(
        "--energy-overflow-threshold",
        type=int,
        default=DEFAULT_ENERGY_OVERFLOW_THRESHOLD,
        help="溢出行动力告警阈值（默认 160）",
    )
    p.add_argument("--max-pages-per-tab", type=int, default=3, help="背包每个子页签最大翻页数（默认 3）")
    p.add_argument("--skip-screen", action="store_true", help="跳过屏幕扫描，仅运行导数增量对比")
    p.add_argument("--out-json", default="", help="输出结构化 daily_snapshot.json 路径")
    p.add_argument("--out-md", default="", help="输出脱敏 Markdown 日清简报路径")
    p.add_argument("--out-status-draft", default="", help="单独输出 STATUS.md 变更草案路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true", help="仅规划只读扫描步骤，严格 0 点击（默认）")
    p.add_argument("--execute", action="store_true", help="显式启用实时只读日清采数（全程受 ReadOnlyGuard 保护）")
    p.add_argument("--json-out", action="store_true", help="标准输出打印完整 JSON")
    return p


def run_daily_audit_cli(args: Any) -> int:
    """`daily-audit` 子命令标准执行入口。"""
    prev_export = str(getattr(args, "prev_export", "") or "").strip() or None
    curr_export = str(getattr(args, "curr_export", "") or "").strip() or None
    mock_frames_dir = str(getattr(args, "mock_frames_dir", "") or "").strip()
    skip_screen = bool(getattr(args, "skip_screen", False))
    is_execute = (
        bool(getattr(args, "execute", False))
        and not bool(getattr(args, "dry_run", False))
        and not bool(mock_frames_dir)
        and not skip_screen
    )

    if bool(prev_export) != bool(curr_export):
        err = {
            "schema_version": DAILY_AUDIT_SCHEMA_VERSION,
            "ok": False,
            "code": "INCOMPLETE_DIFF_ARGS",
            "error": "--prev-export 与 --curr-export 必须成对传入",
        }
        if getattr(args, "json_out", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            print(f"[daily-audit] 参数错误: {err['error']}", file=sys.stderr)
        return 1

    driver: fd.E7FastDriver | None = None
    if is_execute:
        inst_raw = str(getattr(args, "nemu_instance_id", "") or "").strip()
        driver = fd.E7FastDriver(
            adb=str(getattr(args, "adb", "") or "").strip(),
            serial=str(getattr(args, "serial", "") or "").strip(),
            nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
            nemu_instance_id=int(inst_raw) if inst_raw else None,
            out_dir=str(getattr(args, "out_dir", "") or "").strip(),
        )

    try:
        snapshot = run_daily_audit(
            driver=driver,
            dry_run=not is_execute,
            mock_frames_dir=mock_frames_dir,
            prev_export=prev_export,
            curr_export=curr_export,
            fribbels_dir=str(getattr(args, "fribbels_dir", "") or "").strip(),
            urgent_days=float(getattr(args, "urgent_days", DEFAULT_URGENT_DAYS)),
            energy_overflow_threshold=int(getattr(args, "energy_overflow_threshold", DEFAULT_ENERGY_OVERFLOW_THRESHOLD)),
            max_pages_per_tab=int(getattr(args, "max_pages_per_tab", 3)),
            skip_screen=skip_screen,
        )
        out_json = str(getattr(args, "out_json", "") or "").strip()
        out_md = str(getattr(args, "out_md", "") or "").strip()
        out_status = str(getattr(args, "out_status_draft", "") or "").strip()

        if out_json:
            _atomic_write_text(out_json, json.dumps(snapshot, ensure_ascii=False, indent=2))
        md_text = format_daily_markdown(snapshot)
        if out_md:
            _atomic_write_text(out_md, md_text)
        if out_status:
            _atomic_write_text(out_status, format_status_draft(snapshot))

        if getattr(args, "json_out", False):
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        else:
            print(md_text, end="")
        return 0 if snapshot.get("ok") else 1
    except (DailyAuditError, si.ScreenInspectorError, FileNotFoundError, ValueError) as exc:
        err_payload = {
            "schema_version": DAILY_AUDIT_SCHEMA_VERSION,
            "ok": False,
            "code": getattr(exc, "code", "DAILY_AUDIT_ERROR"),
            "error": str(exc),
        }
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[daily-audit] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


register_subparser = register_daily_audit_subparser
run_cli = run_daily_audit_cli


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="《第七史诗》每日 07:00 日清只读与增量对比 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_daily_audit_subparser(sub)

    if not raw_argv:
        raw_argv = ["daily-audit", "--dry-run"]
    elif raw_argv[0] not in ("daily-audit", "-h", "--help"):
        raw_argv = ["daily-audit", *raw_argv]

    args = parser.parse_args(raw_argv)
    return run_daily_audit_cli(args)


if __name__ == "__main__":
    sys.exit(main())
