#!/usr/bin/env python3
"""《第七史诗》星座的祝福 6 座 30 槽实机塞槽器（C3，开源零硬编码）。

核心能力：
1. 前置强门禁（validate_blessing_plan）：
   - 接收经 Check #12 / Check #15 核验通过的 blessing_plan.json（6 座 × 5 槽及每槽 constellation / required_zodiac / required_attribute / required_role / multiplier / 目标英雄名）；
   - 任何操作前先做内存硬自检：总槽位 <= 30（跳过通用座 <= 25）、每座 <= 5 槽、零重复英雄、符合星座/属性/职业硬限制、若附带 audit_report 必须通过 Check #12 / Check #15；任一违规直接报错退出，严格 0 点击；
2. 实机塞槽状态机：
   - 默认 --dry-run：0 点击输出逐星座逐槽变动清单、属性+职业筛选计划与预期加权总分；
   - --execute：逐座逐槽按「属性+职业双筛选」精准选人塞槽；
   - **永久硬禁点击任何「重置 / 天空石重置」按钮与弹窗**：禁词（重置 / 天空石 / 7天 / reset / skystone / 7 days）在任意点击或弹窗出现时立即点击取消并熔断中止（不提供任何绕过开关）；
   - 每座塞完后回读当前星座祝福等级与总分，核验噩梦 2 级祝福 >= 1,600 分；
   - 逐座实时汇报进度，并原子落盘 checkpoint（支持断点续跑）与审计报告 JSON/Markdown。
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
import screen_inspector as si

BLESSING_RUNNER_SCHEMA_VERSION: str = "1.0.0"
MAX_CONSTELLATIONS: int = 6
MAX_SLOTS_PER_CONSTELLATION: int = 5
MAX_TOTAL_SLOTS: int = 30
SKIP_UNIVERSAL_MAX_SLOTS: int = 25
NIGHTMARE_TIER2_MIN_SCORE: int = 1600
NIGHTMARE_TIER2_MIN_LEVEL: int = 2

# 永久硬禁词：命中任一词条立即取消并熔断（无任何绕过参数）
FORBIDDEN_RESET_KEYWORDS: tuple[str, ...] = (
    "重置",
    "重置祝福",
    "重置星座",
    "星座重置",
    "天空石重置",
    "天空石",
    "7天",
    "7日",
    "冷却7天",
    "消耗天空石",
    "确认重置",
    "reset",
    "skystone",
    "7 days",
    "7d",
)

# 1280x720 星座的祝福实机塞槽与属性+职业双筛选坐标（同步对齐 screen_inspector 实屏标定星盘纹章坐标）
BLESSING_RUNNER_COORDS: dict[str, Any] = {
    "lobby_battle_tap": si.INSPECT_COORDS["lobby_battle_tap"],
    "battle_season_tap": si.INSPECT_COORDS["battle_season_tap"],
    "season_constellation_trial_tap": si.INSPECT_COORDS["season_constellation_trial_tap"],
    "trial_hub_blessing_tap": si.INSPECT_COORDS["trial_hub_blessing_tap"],
    "constellation_tabs": si.INSPECT_COORDS["blessing_constellation_tabs"],
    "constellation_emblems": si.INSPECT_COORDS["blessing_constellation_emblems"],
    "header_roi": si.BLESSING_ROIS["header"],
    "score_and_tier_roi": si.BLESSING_ROIS["score_and_tier"],
    "total_score_roi": si.BLESSING_ROIS["total_score"],
    "active_level_roi": si.BLESSING_ROIS["active_level"],
    "slot_cards": si.BLESSING_ROIS["slot_cards"],
    # 选人弹窗与双筛选（复刻 1280x720 管理队伍/英雄列表校准几何）
    "filter_toggle_tap": (1070, 92),
    "filter_attribute": {
        "all": (459, 202),
        "fire": (530, 202),
        "ice": (600, 202),
        "wind": (668, 202),
        "light": (735, 202),
        "dark": (801, 202),
    },
    "filter_role": {
        "all": (459, 295),
        "warrior": (530, 295),
        "knight": (600, 295),
        "assassin": (668, 295),
        "ranger": (735, 295),
        "mage": (801, 295),
        "manauser": (867, 295),
    },
    "hero_list_rows": (
        (1000, 140, 1265, 205),
        (1000, 206, 1265, 270),
        (1000, 271, 1265, 335),
        (1000, 336, 1265, 400),
        (1000, 401, 1265, 465),
        (1000, 466, 1265, 530),
        (1000, 531, 1265, 595),
        (1000, 596, 1265, 660),
    ),
    "hero_list_scroll_start": (1130, 590),
    "hero_list_scroll_end": (1130, 210),
    "popup_panel_roi": (320, 130, 960, 590),
    "popup_confirm_tap": (755, 520),
    "popup_cancel_tap": (525, 520),
    "slot_apply_confirm_tap": (1135, 665),
    "back_top_left": si.INSPECT_COORDS["back_top_left"],
}

_CANONICAL_ATTRIBUTES: frozenset[str] = frozenset({"fire", "ice", "wind", "light", "dark", "any"})
_CANONICAL_ROLES: frozenset[str] = frozenset({"warrior", "knight", "assassin", "ranger", "mage", "manauser", "any"})
_CANONICAL_ZODIACS: frozenset[str] = frozenset(
    {
        "aries",
        "taurus",
        "gemini",
        "cancer",
        "leo",
        "virgo",
        "libra",
        "scorpio",
        "sagittarius",
        "capricorn",
        "aquarius",
        "pisces",
        "any",
    }
)

_ATTR_ALIASES: dict[str, str] = {
    "fire": "fire",
    "火": "fire",
    "火焰": "fire",
    "火焰属性": "fire",
    "ice": "ice",
    "water": "ice",
    "冰": "ice",
    "水": "ice",
    "寒气": "ice",
    "寒气属性": "ice",
    "wind": "wind",
    "earth": "wind",
    "木": "wind",
    "自然": "wind",
    "自然属性": "wind",
    "light": "light",
    "光": "light",
    "光明": "light",
    "光明属性": "light",
    "dark": "dark",
    "暗": "dark",
    "黑暗": "dark",
    "黑暗属性": "dark",
    "any": "any",
    "all": "any",
    "通用": "any",
    "不限": "any",
    "无限制": "any",
    "": "any",
}

_ROLE_ALIASES: dict[str, str] = {
    "warrior": "warrior",
    "战士": "warrior",
    "knight": "knight",
    "骑士": "knight",
    "assassin": "assassin",
    "thief": "assassin",
    "盗贼": "assassin",
    "ranger": "ranger",
    "射手": "ranger",
    "mage": "mage",
    "魔导士": "mage",
    "法师": "mage",
    "manauser": "manauser",
    "soul_weaver": "manauser",
    "soulweaver": "manauser",
    "精灵师": "manauser",
    "any": "any",
    "all": "any",
    "通用": "any",
    "不限": "any",
    "无限制": "any",
    "": "any",
}

# 复用 screen_inspector._ZODIAC_ALIASES（含 Fribbels herodata.json 12 个星座键：
# ram/bull/twins/crab/lion/maiden/scales/scorpion/archer/goat/waterbearer/fish）并补齐通用星座别名
_ZODIAC_ALIASES: dict[str, str] = {
    **si._ZODIAC_ALIASES,
    "魔羯": "capricorn",
    "universal": "any",
    "通用": "any",
    "通用星座": "any",
    "any": "any",
    "all": "any",
    "": "any",
}


class BlessingRunnerError(RuntimeError):
    """星座的祝福塞槽器基础异常。"""

    def __init__(self, message: str, *, code: str = "BLESSING_RUNNER_ERROR", details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class BlessingValidationError(BlessingRunnerError):
    """前置强门禁自检异常（30 槽上限/重复英雄/星座属性职业不符/前置 Check 失败，严格 0 点击）。"""

    def __init__(self, message: str, *, violations: list[dict[str, Any]], code: str = "BLESSING_VALIDATION_FAILED") -> None:
        super().__init__(message, code=code, details={"violations": violations})
        self.violations = violations


class BlessingSafetyError(BlessingRunnerError):
    """实机执行安全熔断异常（如命中重置/天空石/7天高危弹窗）。"""

    def __init__(self, message: str, *, code: str = "RESET_HAZARD_BLOCKED", details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code=code, details=details)


def _norm_key(text: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(text or "").strip()).lower()


def normalize_attribute(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in _ATTR_ALIASES:
        return _ATTR_ALIASES[s]
    ns = _norm_key(s)
    if ns in _ATTR_ALIASES:
        return _ATTR_ALIASES[ns]
    return s or "any"


def normalize_role(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in _ROLE_ALIASES:
        return _ROLE_ALIASES[s]
    ns = _norm_key(s)
    if ns in _ROLE_ALIASES:
        return _ROLE_ALIASES[ns]
    return s or "any"


def normalize_zodiac(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in _ZODIAC_ALIASES:
        return _ZODIAC_ALIASES[s]
    ns = _norm_key(s)
    if ns in _ZODIAC_ALIASES:
        return _ZODIAC_ALIASES[ns]
    return s or "any"


# ---------------------------------------------------------------------------
# 1. 永久硬禁重置 / 天空石弹窗守卫
# ---------------------------------------------------------------------------


def find_reset_hazard_keywords(text: str) -> list[str]:
    """检测文本是否命中「重置 / 天空石 / 7天」永久硬禁词。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    compact = re.sub(r"\s+", " ", raw).lower()
    nospace = re.sub(r"\s+", "", raw).lower()
    hits: list[str] = []
    for kw in FORBIDDEN_RESET_KEYWORDS:
        kw_low = kw.lower()
        if any("\u4e00" <= ch <= "\u9fff" for ch in kw_low) or kw_low in ("7天", "7日"):
            if kw_low in nospace:
                hits.append(kw)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", compact):
                hits.append(kw)
    return hits


def assert_no_reset_hazard(
    text: str,
    *,
    context: str = "",
    driver: Any = None,
    coords: Mapping[str, Any] | None = None,
) -> None:
    """命中「重置 / 天空石 / 7天」立即点取消并抛 BlessingSafetyError 熔断（永久不可绕过）。"""
    hits = find_reset_hazard_keywords(text)
    if not hits:
        return
    cfg = {**BLESSING_RUNNER_COORDS, **(coords or {})}
    if driver is not None and hasattr(driver, "tap"):
        try:
            driver.tap(cfg["popup_cancel_tap"], wait_s=0.15)
        except Exception:
            pass
    raise BlessingSafetyError(
        f"永久硬禁熔断：检测到重置/天空石高危词条 {hits}（上下文: {context or 'unknown'}，原文: {text!r}），已触发取消并中止执行",
        code="RESET_HAZARD_BLOCKED",
        details={"context": context, "matched_keywords": hits, "raw_text": text},
    )


# ---------------------------------------------------------------------------
# 2. 计划解析与内存前置强门禁（Check #12 / Check #15 + 30 槽/0 重复/硬约束）
# ---------------------------------------------------------------------------


def _load_json_or_dict(source: str | Mapping[str, Any] | None) -> dict[str, Any]:
    if source is None or source == "":
        return {}
    if isinstance(source, Mapping):
        return dict(source)
    path = str(source).strip()
    if not os.path.isfile(path):
        raise FileNotFoundError(f"JSON 文件不存在: {path!r}")
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"JSON 根节点必须为对象: {path!r}")
    return data


def _extract_hero_profiles(
    herodata: Mapping[str, Any] | None = None,
    extra_profiles: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, str]]:
    """构建规范化的英雄档案索引（支持英文名、简体中文名与 id 查询属性/职业/星座）。"""
    profiles: dict[str, dict[str, str]] = {}

    def _register(key_raw: str, meta: Mapping[str, Any]) -> None:
        if not isinstance(meta, Mapping):
            return
        attr = normalize_attribute(
            meta.get("attribute") or meta.get("element") or meta.get("hero_attribute") or ""
        )
        role = normalize_role(
            meta.get("role") or meta.get("class") or meta.get("hero_class") or meta.get("hero_role") or ""
        )
        zodiac = normalize_zodiac(
            meta.get("zodiac") or meta.get("constellation") or meta.get("sign") or meta.get("hero_zodiac") or ""
        )
        rec = {
            "name": str(meta.get("name") or key_raw or "").strip(),
            "name_zh": str(meta.get("name_zh") or "").strip(),
            "attribute": attr,
            "role": role,
            "zodiac": zodiac,
        }
        for tok in (key_raw, rec["name"], rec["name_zh"], str(meta.get("id") or "")):
            nk = _norm_key(tok)
            if nk:
                profiles[nk] = rec

    for src in (herodata, extra_profiles):
        if not isinstance(src, Mapping):
            continue
        for k, v in src.items():
            if isinstance(v, Mapping):
                _register(str(k), v)
    return profiles


def normalize_blessing_plan(plan_source: str | Mapping[str, Any]) -> dict[str, Any]:
    """将 blessing_plan.json 归一化为统一的 6 座 × 5 槽结构（兼容 constellations 与平铺 slots）。"""
    raw = _load_json_or_dict(plan_source)
    if not raw:
        raise BlessingValidationError(
            "blessing_plan 为空或未提供",
            violations=[{"code": "EMPTY_PLAN", "message": "blessing_plan 不能为空"}],
        )

    skip_universal = bool(raw.get("skip_universal", False))
    constellations_out: list[dict[str, Any]] = []

    if isinstance(raw.get("constellations"), list):
        for c_idx, c in enumerate(raw["constellations"]):
            if not isinstance(c, Mapping):
                continue
            cname = str(c.get("name") or c.get("constellation") or f"Constellation_{c_idx + 1}").strip()
            is_univ = bool(c.get("is_universal") or c.get("universal") or normalize_zodiac(cname) == "any")
            if c.get("skip") or (skip_universal and is_univ):
                continue
            raw_tab = c.get("tab_index", c_idx)
            try:
                tab_index = int(raw_tab)
            except (TypeError, ValueError):
                tab_index = c_idx
            czodiac = "any" if is_univ else normalize_zodiac(c.get("zodiac") or c.get("required_zodiac") or cname)
            g_attr = normalize_attribute(c.get("required_attribute") or c.get("attribute") or "")
            g_role = normalize_role(c.get("required_role") or c.get("role") or "")
            raw_slots = c.get("slots") if isinstance(c.get("slots"), list) else (c.get("heroes") or [])
            norm_slots: list[dict[str, Any]] = []
            for s_idx, s in enumerate(raw_slots):
                if not isinstance(s, Mapping):
                    continue
                slot_no = int(s.get("slot_no", s_idx + 1) or (s_idx + 1))
                hero = str(s.get("hero") or s.get("target_hero") or s.get("name") or "").strip()
                hero_zh = str(s.get("hero_zh") or "").strip()
                cur_hero = str(s.get("current_hero") or "").strip()
                req_zodiac_raw = s.get("required_zodiac") if s.get("required_zodiac") is not None else czodiac
                req_zodiac = "any" if is_univ else normalize_zodiac(req_zodiac_raw)
                req_attr = normalize_attribute(
                    s.get("required_attribute") or s.get("attribute") or s.get("element") or g_attr
                )
                req_role = normalize_role(
                    s.get("required_role") or s.get("role") or s.get("class") or g_role
                )
                mult_raw = s.get("multiplier", s.get("score_multiplier", 1.0))
                try:
                    mult = float(mult_raw)
                except (TypeError, ValueError):
                    mult = 0.0
                exp_es_raw = s.get("expected_es", s.get("es", s.get("score")))
                exp_es = float(exp_es_raw) if (exp_es_raw is not None and not isinstance(exp_es_raw, bool)) else None
                norm_slots.append(
                    {
                        "constellation": cname,
                        "constellation_index": len(constellations_out),
                        "slot_no": slot_no,
                        "slot_index": s_idx,
                        "hero": hero,
                        "hero_zh": hero_zh,
                        "current_hero": cur_hero,
                        "required_zodiac": req_zodiac,
                        "required_attribute": req_attr,
                        "required_role": req_role,
                        "multiplier": mult,
                        "expected_es": exp_es,
                        "hero_attribute": normalize_attribute(s.get("hero_attribute") or "") if s.get("hero_attribute") else "",
                        "hero_role": normalize_role(s.get("hero_role") or "") if s.get("hero_role") else "",
                        "hero_zodiac": normalize_zodiac(s.get("hero_zodiac") or "") if s.get("hero_zodiac") else "",
                        "mode": str(s.get("mode") or "").strip().lower(),
                    }
                )
            constellations_out.append(
                {
                    "index": len(constellations_out),
                    "tab_index": tab_index,
                    "name": cname,
                    "zodiac": czodiac,
                    "is_universal": is_univ,
                    "expected_total_score": c.get("expected_total_score", c.get("total_score")),
                    "slots": norm_slots,
                }
            )
    elif isinstance(raw.get("slots"), list):
        grouped: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for s_idx, s in enumerate(raw["slots"]):
            if not isinstance(s, Mapping):
                continue
            cname = str(s.get("constellation") or "Constellation_1").strip()
            if cname not in grouped:
                grouped[cname] = []
                order.append(cname)
            grouped[cname].append(dict(s))
        for c_idx, cname in enumerate(order):
            group_slots = grouped[cname]
            is_univ = bool(
                any(s.get("is_universal") or s.get("universal") for s in group_slots)
                or normalize_zodiac(cname) == "any"
            )
            if skip_universal and is_univ:
                continue
            raw_tab = next((s.get("tab_index") for s in group_slots if s.get("tab_index") is not None), c_idx)
            try:
                tab_index = int(raw_tab)
            except (TypeError, ValueError):
                tab_index = c_idx
            czodiac = "any" if is_univ else normalize_zodiac(cname)
            out_idx = len(constellations_out)
            norm_slots = []
            for s_idx, s in enumerate(group_slots):
                mult_raw = s.get("multiplier", s.get("score_multiplier", 1.0))
                try:
                    mult = float(mult_raw)
                except (TypeError, ValueError):
                    mult = 0.0
                exp_es_raw = s.get("expected_es", s.get("es", s.get("score")))
                exp_es = float(exp_es_raw) if (exp_es_raw is not None and not isinstance(exp_es_raw, bool)) else None
                norm_slots.append(
                    {
                        "constellation": cname,
                        "constellation_index": out_idx,
                        "slot_no": int(s.get("slot_no", s_idx + 1) or (s_idx + 1)),
                        "slot_index": s_idx,
                        "hero": str(s.get("hero") or s.get("target_hero") or s.get("name") or "").strip(),
                        "hero_zh": str(s.get("hero_zh") or "").strip(),
                        "current_hero": str(s.get("current_hero") or "").strip(),
                        "required_zodiac": "any" if is_univ else normalize_zodiac(s.get("required_zodiac") or czodiac),
                        "required_attribute": normalize_attribute(s.get("required_attribute") or s.get("attribute") or ""),
                        "required_role": normalize_role(s.get("required_role") or s.get("role") or ""),
                        "multiplier": mult,
                        "expected_es": exp_es,
                        "hero_attribute": normalize_attribute(s.get("hero_attribute") or "") if s.get("hero_attribute") else "",
                        "hero_role": normalize_role(s.get("hero_role") or "") if s.get("hero_role") else "",
                        "hero_zodiac": normalize_zodiac(s.get("hero_zodiac") or "") if s.get("hero_zodiac") else "",
                        "mode": str(s.get("mode") or "").strip().lower(),
                    }
                )
            constellations_out.append(
                {
                    "index": out_idx,
                    "tab_index": tab_index,
                    "name": cname,
                    "zodiac": czodiac,
                    "is_universal": is_univ,
                    "expected_total_score": None,
                    "slots": norm_slots,
                }
            )
    else:
        raise BlessingValidationError(
            "blessing_plan 缺少 constellations 或 slots 字段",
            violations=[{"code": "MISSING_SLOTS", "message": "需要 constellations 或 slots 列表"}],
        )

    return {
        "skip_universal": skip_universal,
        "check_12_passed": raw.get("check_12_passed"),
        "check_15_passed": raw.get("check_15_passed"),
        "audit_passed": raw.get("audit_passed"),
        "hero_profiles": raw.get("hero_profiles") if isinstance(raw.get("hero_profiles"), Mapping) else {},
        "constellations": constellations_out,
    }


def validate_blessing_plan(
    plan_source: str | Mapping[str, Any],
    *,
    herodata: str | Mapping[str, Any] | None = None,
    audit_report: str | Mapping[str, Any] | None = None,
    require_herodata: bool = False,
) -> dict[str, Any]:
    """前置内存强门禁校验：槽位 <= 30、零重复英雄、星座/属性/职业硬限制与 Check #12/#15 校验。"""
    plan = normalize_blessing_plan(plan_source)
    hd_dict = _load_json_or_dict(herodata) if herodata else {}
    profiles = _extract_hero_profiles(hd_dict, plan.get("hero_profiles"))
    violations: list[dict[str, Any]] = []

    # 1) Check #12 / Check #15 预审门禁校验
    if plan.get("check_12_passed") is False:
        violations.append({"code": "CHECK_12_NOT_PASSED", "message": "blessing_plan 显式标记 Check #12 未通过"})
    if plan.get("check_15_passed") is False:
        violations.append({"code": "CHECK_15_NOT_PASSED", "message": "blessing_plan 显式标记 Check #15 未通过"})
    if plan.get("audit_passed") is False:
        violations.append({"code": "AUDIT_NOT_PASSED", "message": "blessing_plan 显式标记预审未通过"})

    if audit_report:
        aud = _load_json_or_dict(audit_report)
        if aud.get("ok") is False or str(aud.get("verdict") or "").upper() == "NEEDS_FIX":
            violations.append(
                {
                    "code": "PRECHECK_AUDIT_FAILED",
                    "message": "关联 regear-report 预审报告未通过（ok=False / NEEDS_FIX），禁止塞槽",
                }
            )
        for sev_key in ("p0", "p1"):
            for f in aud.get(sev_key) or []:
                if isinstance(f, Mapping):
                    fcode = str(f.get("code") or "")
                    if "BLESSING" in fcode or "USABLE_HERO" in fcode or "ROLE_STAT_INVERSION" in fcode:
                        violations.append(
                            {
                                "code": "PRECHECK_AUDIT_FINDING",
                                "message": f"预审报告存在未清零 {sev_key.upper()} 缺陷: {fcode} ({f.get('message')})",
                            }
                        )

    # 2) 座数与总槽位上限校验（6 座 × 5 槽 = 30 槽，跳过通用座 <= 25）
    constellations = plan["constellations"]
    max_total = SKIP_UNIVERSAL_MAX_SLOTS if plan["skip_universal"] else MAX_TOTAL_SLOTS
    max_const = MAX_CONSTELLATIONS - 1 if plan["skip_universal"] else MAX_CONSTELLATIONS
    if len(constellations) == 0:
        violations.append({"code": "EMPTY_CONSTELLATIONS", "message": "无任何星座配置"})
    if len(constellations) > max_const:
        violations.append(
            {
                "code": "CONSTELLATION_COUNT_EXCEEDED",
                "message": f"星座数量 {len(constellations)} 超出硬上限 {max_const}",
            }
        )

    total_slots = 0
    seen_heroes: dict[str, str] = {}
    resolved_constellations: list[dict[str, Any]] = []

    for c in constellations:
        cname = c["name"]
        c_slots = c["slots"]
        if len(c_slots) > MAX_SLOTS_PER_CONSTELLATION:
            violations.append(
                {
                    "code": "SLOTS_PER_CONSTELLATION_EXCEEDED",
                    "constellation": cname,
                    "message": f"星座 {cname} 槽位数 {len(c_slots)} 超出上限 {MAX_SLOTS_PER_CONSTELLATION}",
                }
            )
        resolved_slots: list[dict[str, Any]] = []
        expected_c_score = 0.0
        for s in c_slots:
            total_slots += 1
            slot_tag = f"{cname}#槽{s['slot_no']}"
            hero = s["hero"]
            if not hero:
                violations.append({"code": "EMPTY_HERO_NAME", "slot": slot_tag, "message": f"{slot_tag} 缺少目标英雄名"})
                continue

            if s["multiplier"] <= 0:
                violations.append(
                    {
                        "code": "INVALID_MULTIPLIER",
                        "slot": slot_tag,
                        "hero": hero,
                        "message": f"{slot_tag} ({hero}) 倍率非法: {s['multiplier']}",
                    }
                )

            # 零重复英雄校验
            h_norm = _norm_key(hero)
            if h_norm in seen_heroes:
                violations.append(
                    {
                        "code": "DUPLICATE_HERO",
                        "slot": slot_tag,
                        "hero": hero,
                        "message": f"重复英雄硬拦截：{hero} 同时出现在 {seen_heroes[h_norm]} 与 {slot_tag}",
                    }
                )
            else:
                seen_heroes[h_norm] = slot_tag

            # 查找英雄档案（支持内嵌字段 + herodata/hero_profiles）
            prof = profiles.get(h_norm) or (profiles.get(_norm_key(s["hero_zh"])) if s["hero_zh"] else None) or {}
            h_attr = s["hero_attribute"] or prof.get("attribute") or ""
            h_role = s["hero_role"] or prof.get("role") or ""
            h_zodiac = s["hero_zodiac"] or prof.get("zodiac") or ""
            h_zh = s["hero_zh"] or prof.get("name_zh") or hero

            req_z = s["required_zodiac"]
            req_a = s["required_attribute"]
            req_r = s["required_role"]

            # 校验约束本身合法性
            if req_a not in _CANONICAL_ATTRIBUTES:
                violations.append(
                    {"code": "INVALID_ATTRIBUTE_CONSTRAINT", "slot": slot_tag, "message": f"{slot_tag} 非法属性限制: {req_a!r}"}
                )
            if req_r not in _CANONICAL_ROLES:
                violations.append(
                    {"code": "INVALID_ROLE_CONSTRAINT", "slot": slot_tag, "message": f"{slot_tag} 非法职业限制: {req_r!r}"}
                )
            if req_z not in _CANONICAL_ZODIACS:
                violations.append(
                    {"code": "INVALID_ZODIAC_CONSTRAINT", "slot": slot_tag, "message": f"{slot_tag} 非法星座限制: {req_z!r}"}
                )

            # 硬限制核验：星座 + 属性 + 职业
            if req_z != "any":
                if h_zodiac and h_zodiac != "any":
                    if h_zodiac != req_z:
                        violations.append(
                            {
                                "code": "ZODIAC_MISMATCH",
                                "slot": slot_tag,
                                "hero": hero,
                                "message": f"{slot_tag} 星座不符：{hero} 为 {h_zodiac}，槽位要求 {req_z}",
                            }
                        )
                elif require_herodata:
                    violations.append(
                        {
                            "code": "HERO_METADATA_MISSING",
                            "slot": slot_tag,
                            "hero": hero,
                            "message": f"{slot_tag} 缺少英雄 {hero} 的星座元数据，无法核验 {req_z}",
                        }
                    )

            if req_a != "any":
                if h_attr and h_attr != "any":
                    if h_attr != req_a:
                        violations.append(
                            {
                                "code": "ATTRIBUTE_MISMATCH",
                                "slot": slot_tag,
                                "hero": hero,
                                "message": f"{slot_tag} 属性不符：{hero} 为 {h_attr}，槽位要求 {req_a}",
                            }
                        )
                elif require_herodata:
                    violations.append(
                        {
                            "code": "HERO_METADATA_MISSING",
                            "slot": slot_tag,
                            "hero": hero,
                            "message": f"{slot_tag} 缺少英雄 {hero} 的属性元数据，无法核验 {req_a}",
                        }
                    )

            if req_r != "any":
                if h_role and h_role != "any":
                    if h_role != req_r:
                        violations.append(
                            {
                                "code": "ROLE_MISMATCH",
                                "slot": slot_tag,
                                "hero": hero,
                                "message": f"{slot_tag} 职业不符：{hero} 为 {h_role}，槽位要求 {req_r}",
                            }
                        )
                elif require_herodata:
                    violations.append(
                        {
                            "code": "HERO_METADATA_MISSING",
                            "slot": slot_tag,
                            "hero": hero,
                            "message": f"{slot_tag} 缺少英雄 {hero} 的职业元数据，无法核验 {req_r}",
                        }
                    )

            weighted_es = round(float(s["expected_es"]) * float(s["multiplier"]), 1) if s["expected_es"] is not None else None
            if weighted_es is not None:
                expected_c_score += weighted_es

            action = "keep" if (s["current_hero"] and _norm_key(s["current_hero"]) == h_norm) else (
                "replace" if s["current_hero"] else "assign"
            )
            resolved_slots.append(
                {
                    **s,
                    "hero_zh": h_zh,
                    "resolved_attribute": h_attr or req_a,
                    "resolved_role": h_role or req_r,
                    "resolved_zodiac": h_zodiac or req_z,
                    "weighted_expected_es": weighted_es,
                    "action": action,
                }
            )

        c_exp_total = c.get("expected_total_score")
        if c_exp_total is None and any(rs["weighted_expected_es"] is not None for rs in resolved_slots):
            c_exp_total = round(expected_c_score, 1)

        resolved_constellations.append(
            {
                **c,
                "slots": resolved_slots,
                "expected_total_score": float(c_exp_total) if c_exp_total is not None else None,
            }
        )

    if total_slots == 0:
        violations.append({"code": "NO_SLOTS", "message": "总槽位数为 0"})
    elif total_slots > max_total:
        violations.append(
            {
                "code": "SLOT_COUNT_EXCEEDED",
                "message": f"总槽位数 {total_slots} 超出硬上限 {max_total}（官方 6 座×5 槽=30 槽）",
            }
        )

    if violations:
        summary_msg = "; ".join(v["message"] for v in violations[:5])
        raise BlessingValidationError(
            f"星座的祝福前置硬门禁拦截（共 {len(violations)} 项违规，0 点击）: {summary_msg}",
            violations=violations,
        )

    return {
        "valid": True,
        "skip_universal": plan["skip_universal"],
        "constellation_count": len(resolved_constellations),
        "total_slots": total_slots,
        "constellations": resolved_constellations,
    }


# ---------------------------------------------------------------------------
# 3. 星座祝福等级与总分 OCR 回读解析
# ---------------------------------------------------------------------------


def parse_blessing_score_and_tier(ocr_text: str) -> dict[str, Any]:
    """从星座顶部积分/等级 ROI OCR 文本解析祝福等级（Lv/档位/阶段）与总分（>=1,600 噩梦 2 级校验）。"""
    raw = str(ocr_text or "").strip()
    if not raw:
        return {
            "level": None,
            "total_score": None,
            "verified": False,
            "nightmare_tier2_met": False,
            "raw_text": raw,
        }

    level: int | None = None
    m_lv = re.search(r"(?:激活\s*lv\.?|祝福等级|等级|档位|阶段|lv\.?|tier)\s*[:：]?\s*(\d+)", raw, re.IGNORECASE)
    if m_lv:
        level = int(m_lv.group(1))
    else:
        m_lv2 = re.search(r"(\d+)\s*(?:级祝福|级|档|阶)", raw)
        if m_lv2:
            level = int(m_lv2.group(1))

    total_score: int | None = None
    m_sc = re.search(r"(?:合计分数|总分|积分|装备分数|分数|score)\s*(?:[:：|]\s*)*([0-9][0-9,，]*)", raw, re.IGNORECASE)
    if m_sc:
        digits = re.sub(r"[,，]", "", m_sc.group(1))
        if digits.isdigit():
            total_score = int(digits)
    else:
        # 兜底匹配 >= 100 的较大数字（排除等级小数字）
        nums = [int(re.sub(r"[,，]", "", d)) for d in re.findall(r"[0-9][0-9,，]*", raw) if re.sub(r"[,，]", "", d).isdigit()]
        big_nums = [n for n in nums if n >= 100]
        if big_nums:
            total_score = max(big_nums)

    verified = total_score is not None
    tier2_met = bool(
        total_score is not None
        and total_score >= NIGHTMARE_TIER2_MIN_SCORE
        and (level is None or level >= NIGHTMARE_TIER2_MIN_LEVEL)
    )
    return {
        "level": level,
        "total_score": total_score,
        "verified": verified,
        "nightmare_tier2_met": tier2_met,
        "raw_text": raw,
    }


# ---------------------------------------------------------------------------
# 4. 实机塞槽状态机 + Checkpoint + 实时进度汇报
# ---------------------------------------------------------------------------


def _box_center(box: Sequence[int]) -> tuple[int, int]:
    return (int((box[0] + box[2]) // 2), int((box[1] + box[3]) // 2))


def _load_checkpoint(path: str) -> dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {"completed_slots": [], "completed_constellations": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {
                "completed_slots": list(data.get("completed_slots") or []),
                "completed_constellations": list(data.get("completed_constellations") or []),
            }
    except Exception:
        pass
    return {"completed_slots": [], "completed_constellations": []}


def _save_checkpoint(path: str, state: Mapping[str, Any]) -> None:
    if not path:
        return
    _atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2))


def _select_hero_with_dual_filter(
    driver: Any,
    slot: Mapping[str, Any],
    *,
    cfg: Mapping[str, Any],
    max_scrolls: int = 4,
) -> dict[str, Any]:
    """在星座槽位选人面板使用「属性+职业双筛选」定位并选中目标英雄，每步校验重置/天空石硬禁。"""
    target_attr = str(slot.get("resolved_attribute") or slot.get("required_attribute") or "any")
    target_role = str(slot.get("resolved_role") or slot.get("required_role") or "any")
    hero_candidates = {
        _norm_key(tok)
        for tok in (slot.get("hero"), slot.get("hero_zh"))
        if str(tok or "").strip()
    }

    # 打开筛选面板 -> 先点「全部」防反选 -> 点目标属性与职业 -> 关闭筛选面板
    driver.tap(cfg["filter_toggle_tap"], wait_s=0.18)
    driver.snap()
    popup_check = str(driver.ocr_full(cfg["popup_panel_roi"]) or "") if hasattr(driver, "ocr_full") else ""
    assert_no_reset_hazard(popup_check, context=f"filter_open:{slot['constellation']}#{slot['slot_no']}", driver=driver, coords=cfg)

    attr_map = cfg["filter_attribute"]
    role_map = cfg["filter_role"]
    driver.tap(attr_map["all"], wait_s=0.10)
    if target_attr in attr_map and target_attr != "any":
        driver.tap(attr_map[target_attr], wait_s=0.12)
    driver.tap(role_map["all"], wait_s=0.10)
    if target_role in role_map and target_role != "any":
        driver.tap(role_map[target_role], wait_s=0.12)
    driver.tap(cfg["filter_toggle_tap"], wait_s=0.18)

    # 在右侧筛选后列表查找目标英雄（支持最多 max_scrolls 次安全翻页）
    matched_row_xy: tuple[int, int] | None = None
    matched_text = ""
    for page in range(max(1, int(max_scrolls))):
        driver.snap()
        popup_txt = str(driver.ocr_full(cfg["popup_panel_roi"]) or "") if hasattr(driver, "ocr_full") else ""
        assert_no_reset_hazard(popup_txt, context=f"hero_scan:{slot['constellation']}#{slot['slot_no']}:p{page}", driver=driver, coords=cfg)

        for row_box in cfg["hero_list_rows"]:
            row_txt = str(driver.ocr_line(row_box) or "") if hasattr(driver, "ocr_line") else ""
            if not row_txt.strip():
                continue
            assert_no_reset_hazard(row_txt, context=f"hero_row:{slot['constellation']}#{slot['slot_no']}", driver=driver, coords=cfg)
            rn = _norm_key(row_txt)
            if any(cand and cand in rn for cand in hero_candidates):
                matched_row_xy = _box_center(row_box)
                matched_text = row_txt
                break
        if matched_row_xy is not None:
            break
        if page + 1 < max(1, int(max_scrolls)):
            driver.swipe(cfg["hero_list_scroll_start"], cfg["hero_list_scroll_end"], duration_ms=300, wait_s=0.25)

    if matched_row_xy is None:
        raise BlessingRunnerError(
            f"在双筛选列表({target_attr}/{target_role})未找到目标英雄: {slot['hero']} ({slot['hero_zh']})",
            code="HERO_NOT_FOUND",
        )

    # 点选英雄并确认塞槽（确认前再次校验弹窗无重置/天空石禁词）
    driver.tap(matched_row_xy, wait_s=0.20)
    driver.snap()
    confirm_popup = str(driver.ocr_full(cfg["popup_panel_roi"]) or "") if hasattr(driver, "ocr_full") else ""
    assert_no_reset_hazard(confirm_popup, context=f"slot_confirm:{slot['constellation']}#{slot['slot_no']}", driver=driver, coords=cfg)

    driver.tap(cfg["slot_apply_confirm_tap"], wait_s=0.25)
    return {
        "filter_attribute": target_attr,
        "filter_role": target_role,
        "matched_text": matched_text,
        "tapped_xy": list(matched_row_xy),
    }


def resolve_constellation_emblem_xy(
    constellation: Mapping[str, Any],
    cfg: Mapping[str, Any],
    *,
    prefer_zodiac_emblem: bool = False,
) -> tuple[int, int]:
    """解析目标星座在 6 座星盘主页的纹章中心坐标（默认保持 tab_index 顺序兼容，显式开启或提供 emblem_xy 时按星盘星座定位）。"""
    explicit = constellation.get("emblem_xy")
    if isinstance(explicit, (list, tuple)) and len(explicit) == 2:
        return (int(explicit[0]), int(explicit[1]))
    if prefer_zodiac_emblem:
        z_key = str(constellation.get("zodiac") or "").strip().lower()
        emblems = cfg.get("constellation_emblems")
        if isinstance(emblems, Mapping) and z_key in emblems:
            pt = emblems[z_key]
            return (int(pt[0]), int(pt[1]))
    tabs = cfg["constellation_tabs"]
    c_idx = int(constellation.get("tab_index", constellation.get("index", 0)))
    pt = tabs[min(max(0, c_idx), len(tabs) - 1)]
    return (int(pt[0]), int(pt[1]))


def run_blessing_assignment(
    *,
    plan_source: str | Mapping[str, Any],
    herodata: str | Mapping[str, Any] | None = None,
    audit_report: str | Mapping[str, Any] | None = None,
    require_herodata: bool = False,
    driver: Any = None,
    dry_run: bool = True,
    coords: Mapping[str, Any] | None = None,
    checkpoint_path: str = "",
    audit_log_path: str = "",
    progress_callback: Callable[[str], None] | None = None,
    prefer_zodiac_emblem: bool = False,
    return_to_starmap: bool = True,
) -> dict[str, Any]:
    """星座的祝福 6 座 30 槽塞槽主控（前置强门禁 -> 默认 dry-run 0 点击 -> execute 实机星盘进出、星座名校验与 >=1600 分回读）。"""
    # Step 1: 前置内存强门禁（任何违规直接报错，0 点击）
    validated = validate_blessing_plan(
        plan_source,
        herodata=herodata,
        audit_report=audit_report,
        require_herodata=require_herodata,
    )
    cfg = {**BLESSING_RUNNER_COORDS, **(coords or {})}

    # 计算预期总分与改动计划
    constellation_plans: list[dict[str, Any]] = []
    total_expected_score = 0.0
    total_changes = 0
    for c in validated["constellations"]:
        c_changes = sum(1 for s in c["slots"] if s["action"] != "keep")
        total_changes += c_changes
        exp_sc = c["expected_total_score"]
        if exp_sc is not None:
            total_expected_score += exp_sc
        emblem_xy = resolve_constellation_emblem_xy(c, cfg, prefer_zodiac_emblem=prefer_zodiac_emblem)
        constellation_plans.append(
            {
                "index": c["index"],
                "tab_index": c.get("tab_index", c["index"]),
                "name": c["name"],
                "zodiac": c["zodiac"],
                "is_universal": c["is_universal"],
                "emblem_xy": list(emblem_xy),
                "slot_count": len(c["slots"]),
                "changes_needed": c_changes,
                "expected_total_score": exp_sc,
                "expected_nightmare_tier2_met": (exp_sc >= NIGHTMARE_TIER2_MIN_SCORE) if exp_sc is not None else None,
                "slots": [
                    {
                        "slot_no": s["slot_no"],
                        "current_hero": s["current_hero"] or None,
                        "target_hero": s["hero"],
                        "target_hero_zh": s["hero_zh"],
                        "action": s["action"],
                        "required_zodiac": s["required_zodiac"],
                        "required_attribute": s["required_attribute"],
                        "required_role": s["required_role"],
                        "multiplier": s["multiplier"],
                        "weighted_expected_es": s["weighted_expected_es"],
                    }
                    for s in c["slots"]
                ],
            }
        )

    # Step 2: Dry-run 模式（严格 0 点击）
    if dry_run:
        result = {
            "schema_version": BLESSING_RUNNER_SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "dry_run",
            "ok": True,
            "reset_hard_banned": True,
            "constellation_count": validated["constellation_count"],
            "total_slots": validated["total_slots"],
            "total_changes_planned": total_changes,
            "expected_overall_score": round(total_expected_score, 1),
            "nightmare_min_score": NIGHTMARE_TIER2_MIN_SCORE,
            "constellations": constellation_plans,
            "executed_slots": [],
            "readback_by_constellation": [],
            "aborted": False,
            "abort_code": "",
            "abort_reason": "",
        }
        if audit_log_path:
            _atomic_write_text(audit_log_path, json.dumps(result, ensure_ascii=False, indent=2))
        return result

    # Step 3: Execute 实机塞槽状态机
    if driver is None:
        raise BlessingRunnerError("执行塞槽模式缺少 driver 实例", code="DRIVER_UNAVAILABLE")

    ckpt = _load_checkpoint(checkpoint_path)
    done_slot_keys: set[str] = set(ckpt["completed_slots"])
    done_constellations: set[str] = set(ckpt["completed_constellations"])

    executed_slots: list[dict[str, Any]] = []
    readback_results: list[dict[str, Any]] = []
    all_tier2_met = True
    aborted = False
    abort_code = ""
    abort_reason = ""

    def _emit(msg: str) -> None:
        if progress_callback is not None:
            progress_callback(msg)

    try:
        for c in validated["constellations"]:
            c_idx = int(c.get("tab_index", c["index"]))
            cname = c["name"]
            tab_xy = resolve_constellation_emblem_xy(c, cfg, prefer_zodiac_emblem=prefer_zodiac_emblem)

            # 从 6 座星盘点入目标星座纹章 -> 校验左上星座名与高危重置词
            driver.tap(tab_xy, wait_s=0.30)
            driver.snap()
            hdr_txt = str(driver.ocr_full(cfg["header_roi"]) or "") if hasattr(driver, "ocr_full") else ""
            assert_no_reset_hazard(hdr_txt, context=f"constellation_tab:{cname}", driver=driver, coords=cfg)
            obs_zodiac = si.parse_constraint_zodiac(hdr_txt, allow_short_cn=False)
            target_zodiac = str(c.get("zodiac") or "any")
            if obs_zodiac is not None and target_zodiac not in ("", "any") and obs_zodiac != target_zodiac:
                raise BlessingRunnerError(
                    f"进入星座星盘纹章 {tab_xy} 后左上星座名不匹配：预期 {target_zodiac} ({cname})，实读 {obs_zodiac} ({hdr_txt!r})",
                    code="CONSTELLATION_HEADER_MISMATCH",
                    details={"expected_zodiac": target_zodiac, "observed_zodiac": obs_zodiac, "header_ocr": hdr_txt},
                )
            popup_txt = str(driver.ocr_full(cfg["popup_panel_roi"]) or "") if hasattr(driver, "ocr_full") else ""
            assert_no_reset_hazard(popup_txt, context=f"constellation_popup:{cname}", driver=driver, coords=cfg)

            c_slot_changes_done = 0
            for s in c["slots"]:
                slot_key = f"{cname}#{s['slot_no']}"
                if slot_key in done_slot_keys or s["action"] == "keep":
                    executed_slots.append(
                        {
                            "constellation": cname,
                            "slot_no": s["slot_no"],
                            "hero": s["hero"],
                            "status": "SKIPPED_ALREADY_DONE" if slot_key in done_slot_keys else "KEPT",
                        }
                    )
                    continue

                card_boxes = cfg["slot_cards"]
                card_box = card_boxes[min(int(s["slot_index"]), len(card_boxes) - 1)]
                # 点槽卡前检验槽卡 OCR 不含重置/天空石词条
                card_txt = str(driver.ocr_full(card_box) or "") if hasattr(driver, "ocr_full") else ""
                assert_no_reset_hazard(card_txt, context=f"slot_card:{slot_key}", driver=driver, coords=cfg)

                driver.tap(_box_center(card_box), wait_s=0.22)
                pick_info = _select_hero_with_dual_filter(driver, s, cfg=cfg)
                done_slot_keys.add(slot_key)
                c_slot_changes_done += 1
                executed_slots.append(
                    {
                        "constellation": cname,
                        "slot_no": s["slot_no"],
                        "hero": s["hero"],
                        "hero_zh": s["hero_zh"],
                        "status": "PLACED",
                        **pick_info,
                    }
                )
                _save_checkpoint(
                    checkpoint_path,
                    {
                        "completed_slots": sorted(done_slot_keys),
                        "completed_constellations": sorted(done_constellations),
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                )

            # 整座塞完后回读当前星座祝福等级与总分（核验噩梦 2 级 >= 1,600 分）
            driver.snap()
            score_txt = str(driver.ocr_full(cfg["score_and_tier_roi"]) or "") if hasattr(driver, "ocr_full") else ""
            assert_no_reset_hazard(score_txt, context=f"readback:{cname}", driver=driver, coords=cfg)
            rb = parse_blessing_score_and_tier(score_txt)
            if not rb["nightmare_tier2_met"]:
                all_tier2_met = False

            rb_rec = {
                "constellation": cname,
                "is_universal": c["is_universal"],
                "slots_placed": c_slot_changes_done,
                "actual_level": rb["level"],
                "actual_score": rb["total_score"],
                "expected_score": c["expected_total_score"],
                "nightmare_tier2_met": rb["nightmare_tier2_met"],
                "verified": rb["verified"],
                "raw_score_ocr": rb["raw_text"],
            }
            readback_results.append(rb_rec)
            done_constellations.add(cname)
            _save_checkpoint(
                checkpoint_path,
                {
                    "completed_slots": sorted(done_slot_keys),
                    "completed_constellations": sorted(done_constellations),
                    "readback_by_constellation": readback_results,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            _emit(
                f"[blessing {c_idx + 1}/{validated['constellation_count']}] {cname} 完成"
                f"（写入 {c_slot_changes_done} 槽 | 实读等级={rb['level']} | 总分={rb['total_score']} | "
                f"噩梦2级>=1600={'达标' if rb['nightmare_tier2_met'] else '未达标'}）"
            )
            # 退回 6 座星盘主页准备切换下一座纹章（大厅锚点护卫防误点左上头像）
            if return_to_starmap and not si.is_lobby_screen(driver):
                driver.tap(cfg["back_top_left"], wait_s=0.30)
    except BlessingSafetyError as exc:
        aborted = True
        abort_code = exc.code
        abort_reason = str(exc)
        _save_checkpoint(
            checkpoint_path,
            {
                "completed_slots": sorted(done_slot_keys),
                "completed_constellations": sorted(done_constellations),
                "aborted": True,
                "abort_code": abort_code,
                "abort_reason": abort_reason,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        abort_report = {
            "schema_version": BLESSING_RUNNER_SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "execute",
            "ok": False,
            "reset_hard_banned": True,
            "constellation_count": validated["constellation_count"],
            "total_slots": validated["total_slots"],
            "constellations": constellation_plans,
            "executed_slots": executed_slots,
            "readback_by_constellation": readback_results,
            "all_nightmare_tier2_met": False,
            "aborted": True,
            "abort_code": abort_code,
            "abort_reason": abort_reason,
        }
        if audit_log_path:
            _atomic_write_text(audit_log_path, json.dumps(abort_report, ensure_ascii=False, indent=2))
        raise

    overall_actual = sum(int(r["actual_score"]) for r in readback_results if r["actual_score"] is not None)
    result = {
        "schema_version": BLESSING_RUNNER_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "execute",
        "ok": True,
        "reset_hard_banned": True,
        "constellation_count": validated["constellation_count"],
        "total_slots": validated["total_slots"],
        "total_changes_planned": total_changes,
        "expected_overall_score": round(total_expected_score, 1),
        "actual_overall_score": overall_actual,
        "nightmare_min_score": NIGHTMARE_TIER2_MIN_SCORE,
        "all_nightmare_tier2_met": all_tier2_met,
        "constellations": constellation_plans,
        "executed_slots": executed_slots,
        "readback_by_constellation": readback_results,
        "aborted": aborted,
        "abort_code": abort_code,
        "abort_reason": abort_reason,
    }
    if audit_log_path:
        _atomic_write_text(audit_log_path, json.dumps(result, ensure_ascii=False, indent=2))
    return result


def format_blessing_markdown(report: Mapping[str, Any]) -> str:
    """输出星座的祝福 6 座 30 槽规划与回读 Markdown 报告。"""
    lines: list[str] = [
        f"# 《第七史诗》星座的祝福 6 座 30 槽塞槽报告（mode={report.get('mode', 'dry_run')}）",
        "",
        f"- **总星座数**：{report.get('constellation_count', 0)} 座 | **总槽位**：{report.get('total_slots', 0)} 槽 | "
        f"**需变更槽位**：{report.get('total_changes_planned', 0)} 槽 | "
        f"**重置/天空石护栏**：永久硬禁",
        f"- **预期加权总分**：{report.get('expected_overall_score', 0)} | **噩梦 2 级底线**：>= {NIGHTMARE_TIER2_MIN_SCORE:,}",
        "",
        "## 逐星座变动与预期分数",
        "",
        "| 星座 | 槽位数 | 变更槽数 | 预期分数 | 噩梦 2 级(>=1600) |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ]
    for c in report.get("constellations") or []:
        exp = c.get("expected_total_score")
        exp_str = f"{exp:.1f}" if exp is not None else "待计算"
        t2 = c.get("expected_nightmare_tier2_met")
        t2_str = "达标" if t2 is True else ("未达标" if t2 is False else "待实读")
        lines.append(f"| {c['name']} | {c['slot_count']} | {c['changes_needed']} | {exp_str} | {t2_str} |")
    lines.append("")

    rb_list = report.get("readback_by_constellation") or []
    if rb_list:
        lines.extend(
            [
                "## 实机塞槽回读核验",
                "",
                "| 星座 | 写入槽数 | 实读等级 | 实读总分 | >=1600 达标 |",
                "| :--- | ---: | ---: | ---: | :--- |",
            ]
        )
        for r in rb_list:
            lv_s = str(r["actual_level"]) if r["actual_level"] is not None else "UNCONFIRMED"
            sc_s = f"{r['actual_score']:,}" if r["actual_score"] is not None else "UNCONFIRMED"
            lines.append(
                f"| {r['constellation']} | {r['slots_placed']} | {lv_s} | {sc_s} | "
                f"{'PASS' if r['nightmare_tier2_met'] else 'FAIL'} |"
            )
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
    fd_num, tmp_path = tempfile.mkstemp(prefix=".blessing_runner_", suffix=".tmp", dir=parent or ".")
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


def register_blessing_runner_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `blessing-assign` 子命令。"""
    p = subparsers.add_parser(
        "blessing-assign",
        help="星座的祝福 6 座 30 槽实机塞槽器（前置 Check #12/#15 强门禁 + 永久硬禁重置/天空石，默认 --dry-run）",
    )
    p.add_argument("--plan", required=True, help="经 Check #12 / Check #15 核验通过的 blessing_plan.json 路径")
    p.add_argument("--herodata", default="", help="可选 Fribbels herodata.json 路径（用于硬核验星座/属性/职业）")
    p.add_argument("--audit-report", default="", help="可选 regear-report 预审 JSON 路径（核验 Check #12/#15 通过）")
    p.add_argument("--require-herodata", action="store_true", help="开启严格模式：缺少英雄属性/职业/星座元数据时直接拦截")
    p.add_argument("--checkpoint", default="", help="断点续跑 checkpoint JSON 路径")
    p.add_argument("--out-json", default="", help="输出塞槽审计报告 JSON 路径")
    p.add_argument("--audit-log", default="", help="--out-json 别名")
    p.add_argument("--out-md", default="", help="输出 Markdown 塞槽简报路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", action="store_true", help="仅做前置强门禁自检并输出变动清单与预期总分，严格 0 点击（默认）")
    p.add_argument("--execute", action="store_true", help="显式启用实机逐座逐槽塞槽与 >=1600 分回读")
    p.add_argument("--json-out", action="store_true", help="标准输出打印完整 JSON")
    return p


def run_blessing_runner_cli(args: Any) -> int:
    """`blessing-assign` 子命令标准执行入口。"""
    plan_path = str(getattr(args, "plan", "") or "").strip()
    herodata_path = str(getattr(args, "herodata", "") or "").strip() or None
    audit_report_path = str(getattr(args, "audit_report", "") or "").strip() or None
    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    checkpoint_path = str(getattr(args, "checkpoint", "") or "").strip()
    out_json = str(getattr(args, "out_json", "") or getattr(args, "audit_log", "") or "").strip()
    out_md = str(getattr(args, "out_md", "") or "").strip()

    driver: fd.E7FastDriver | None = None
    try:
        # 执行前先做纯内存强门禁校验，违规直接 0 启动驱动退出
        validate_blessing_plan(
            plan_path,
            herodata=herodata_path,
            audit_report=audit_report_path,
            require_herodata=bool(getattr(args, "require_herodata", False)),
        )
        if is_execute:
            inst_raw = str(getattr(args, "nemu_instance_id", "") or "").strip()
            driver = fd.E7FastDriver(
                adb=str(getattr(args, "adb", "") or "").strip(),
                serial=str(getattr(args, "serial", "") or "").strip(),
                nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
                nemu_instance_id=int(inst_raw) if inst_raw else None,
                out_dir=str(getattr(args, "out_dir", "") or "").strip(),
            )

        result = run_blessing_assignment(
            plan_source=plan_path,
            herodata=herodata_path,
            audit_report=audit_report_path,
            require_herodata=bool(getattr(args, "require_herodata", False)),
            driver=driver,
            dry_run=not is_execute,
            checkpoint_path=checkpoint_path,
            audit_log_path=out_json,
            progress_callback=(None if getattr(args, "json_out", False) else print),
        )
        md_text = format_blessing_markdown(result)
        if out_md:
            _atomic_write_text(out_md, md_text)
        if getattr(args, "json_out", False):
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(md_text, end="")
        return 0 if result.get("ok") else 1
    except (BlessingRunnerError, FileNotFoundError, ValueError) as exc:
        err_payload: dict[str, Any] = {
            "schema_version": BLESSING_RUNNER_SCHEMA_VERSION,
            "ok": False,
            "code": getattr(exc, "code", "BLESSING_RUNNER_ERROR"),
            "error": str(exc),
        }
        if isinstance(exc, BlessingValidationError):
            err_payload["violations"] = exc.violations
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[blessing-assign] 中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()


register_subparser = register_blessing_runner_subparser
run_cli = run_blessing_runner_cli


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="《第七史诗》星座的祝福 6 座 30 槽实机塞槽器 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_blessing_runner_subparser(sub)

    if raw_argv and raw_argv[0] not in ("blessing-assign", "-h", "--help"):
        raw_argv = ["blessing-assign", *raw_argv]
    args = parser.parse_args(raw_argv)
    return run_blessing_runner_cli(args)


if __name__ == "__main__":
    sys.exit(main())
