#!/usr/bin/env python3
"""《第七史诗》1280x720 钢铁工坊 10 连敲铁 & 炼金塔定向炼制确定性状态机（Fail-Closed）。

核心模式与不可违背硬红线：
1. 模式一 --mode forge（钢铁工坊敲铁）：
   - 在页守卫：顶栏(y<=80)命中「钢铁工坊」，右侧面板标题区(x>=880, y=75..140)命中「制作装备」与当前讨伐名（如【双足飞龙】），并拦截 18:00 跨日签到/断线弹窗；
   - 资源预留硬拦：金币低于 --min-gold-reserve（默认 50,000,000）或讨伐材料低于 --min-mat-reserve（默认 2000）立即熔断停机，支持按实屏 OCR 成本覆盖；
   - 10 连结果逐格读取并调用 gear_eval.evaluate_piece（v2.2）评估：凡 OCR 解析失败/属性数不足/置信度低/套装未知/黄灯/绿灯/紫或红>=3速/I8边界件/稀缺套/含速副词条，一律 Fail-Closed 强锁保留并像素回读确认；仅 100% 明确低分无速非稀缺废胚记入 junk_audit_items；
   - 零未授权删装铁律：模块内严禁包含任何出售/萃取坐标或操作，废胚仅记入 craft_audit.json 与汇总表。
2. 模式二 --mode conversion（炼金术师之塔定向炼制）：
   - 在页守卫：顶栏同时命中「炼金术师之塔」与「装备炼制」；
   - 转换根源预留硬拦：余额不足 --min-gem-reserve + 1 立即停机；
   - 炼制前 5 项全量 OCR 校验：「套装名 + 部位 + 主属性 + 品质满格（传说）+ 零禁词（出售/萃取/删除/天空石）」，
     任一不符立即点取消熔断；
   - 落定后读取成品属性并用 v2.2 gear_eval 评估、绿灯可选自动上锁并落盘结构化审计 JSON + Markdown + JSONL。
3. 默认 --dry-run（严格 0 点击）：输出完整材料/金币消耗估算、预留底线校验与执行计划；显式 --execute 才实机执行。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Callable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import e7_fast_driver as fd
import gear_eval as ge
import lock_runner as lr

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

CRAFT_SCHEMA_VERSION: str = "1.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION

DEFAULT_MAX_CRAFTS: int = 10
HARD_MAX_CRAFTS_LIMIT: int = 500
DEFAULT_MIN_GOLD_RESERVE: int = 50_000_000
DEFAULT_MIN_MAT_RESERVE: int = 2000
DEFAULT_CONVERSION_MAX_COUNT: int = 1
DEFAULT_MIN_GEM_RESERVE: int = 2
CONVERSION_GOLD_COST: int = 100_000
CONVERSION_CORE_COST: int = 70

FORGE_PAGE_GUARD_HEADER: str = "钢铁工坊"
FORGE_PAGE_GUARD_RIGHT_TITLE: str = "制作装备"
FORGE_PAGE_GUARD_KEYWORDS: tuple[str, ...] = (FORGE_PAGE_GUARD_HEADER, FORGE_PAGE_GUARD_RIGHT_TITLE)
CONVERSION_PAGE_GUARD_TOWER: str = "炼金术师之塔"
CONVERSION_PAGE_GUARD_TITLES: tuple[str, ...] = ("装备炼制", "炼制装备")
CROSS_DAY_POPUP_KEYWORDS: tuple[str, ...] = (
    "每日签到",
    "签到奖励",
    "签到",
    "出席",
    "登录奖励",
    "今日不再显示",
    "日期已变更",
    "已重置",
    "装备背包已满",
    "背包已满",
    "持有上限",
    "空间不足",
    "大厅",
    "圣域",
    "活动公告",
    "更新公告",
    "维护公告",
    "重新连接",
    "网络异常",
    "网络不稳定",
    "连接已断开",
    "超时",
    "账号登录",
)
FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
FORGE_CONFIRM_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石", "整理", "重新制作")
RESULT_CLOSE_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("重新制作", "整理", "出售", "萃取", "删除", "天空石", "取消")
FORGE_RESULT_TITLE_KEYWORDS: tuple[str, ...] = ("制作完毕", "制作完成")
FORGE_FOLLOWUP_WORKFLOW: str = "capture -> lock --auto-i8 -> clean-bag"
CONVERSION_CONFIRM_KEYWORDS: tuple[str, ...] = ("装备炼制", "炼制装备", "炼制", "制作", "确认", "确定")
EPIC_GRADE_KEYWORDS: tuple[str, ...] = ("传说", "Epic")
LOWER_GRADE_KEYWORDS: tuple[str, ...] = ("英雄", "稀有", "高级", "一般", "Heroic", "Rare")
MIN_CARD_OCR_CONFIDENCE: float = 0.85

FORGE_HUNTS: tuple[str, ...] = ("wyvern", "golem", "banshee", "azimanak", "caides")
FORGE_HUNT_TITLE_ALIASES: dict[str, tuple[str, ...]] = {
    "wyvern": ("双足飞龙",),
    "golem": ("魔像",),
    "banshee": ("报丧妖",),
    "azimanak": ("阿吉玛纳克",),
    "caides": ("卡戴斯", "凯戴斯"),
}
FORGE_HUNT_ZH: dict[str, str] = {
    "wyvern": "双足飞龙（龙讨伐）",
    "golem": "魔像（木讨伐）",
    "banshee": "报丧妖（水讨伐）",
    "azimanak": "阿吉玛纳克（暗讨伐）",
    "caides": "卡戴斯（光讨伐）",
}
FORGE_HUNT_MAT_ZH: dict[str, str] = {
    "wyvern": "深渊之爪",
    "golem": "血红钢铁",
    "banshee": "报丧妖精髓",
    "azimanak": "女王卫队之爪",
    "caides": "扭曲之核",
}
FORGE_HUNT_SETS: dict[str, tuple[str, ...]] = {
    "wyvern": ("SpeedSet", "CriticalSet", "HitSet"),
    "golem": ("AttackSet", "HealthSet", "DefenseSet", "ProtectionSet"),
    "banshee": ("DestructionSet", "LifestealSet", "CounterSet", "ResistSet"),
    "azimanak": ("ImmunitySet", "UnitySet", "RageSet"),
    "caides": ("PenetrationSet", "RevengeSet", "InjurySet", "TorrentSet"),
}

# Lv85 钢铁工坊单次默认成本参考（2026-12-11 Origin 8.8 实屏校准：左三与鞋子 40 材料/21,000 金币，项链/戒指 55 材料/27,000 金币；实机支持按实屏 OCR 覆盖）
FORGE_UNIT_COST: dict[str, dict[str, int]] = {
    "Weapon": {"mat": 40, "gold": 21_000},
    "Helmet": {"mat": 40, "gold": 21_000},
    "Armor": {"mat": 40, "gold": 21_000},
    "Necklace": {"mat": 55, "gold": 27_000},
    "Ring": {"mat": 55, "gold": 27_000},
    "Boots": {"mat": 40, "gold": 21_000},
}

# Lv85+0 副词条物理合理值域（下限收紧防漏 `%` 误判：固定攻/血/防 >= 25/120/20，百分比 >= 3，暴击率 >= 2）
_LV85_PLUS0_SUB_BOUNDS: dict[str, tuple[int, int]] = {
    "Speed": (1, 5),
    "CriticalHitChancePercent": (2, 6),
    "CriticalHitDamagePercent": (3, 8),
    "AttackPercent": (3, 9),
    "HealthPercent": (3, 9),
    "DefensePercent": (3, 9),
    "EffectivenessPercent": (3, 9),
    "EffectResistancePercent": (3, 9),
    "Attack": (25, 80),
    "Health": (120, 350),
    "Defense": (20, 70),
}

# 各部位合法主属性（供炼金塔定向炼制前置参数守卫）
LEGAL_SLOT_MAINS: dict[str, tuple[str, ...]] = {
    "Weapon": ("Attack",),
    "Helmet": ("Health",),
    "Armor": ("Defense",),
    "Necklace": (
        "CriticalHitDamagePercent",
        "CriticalHitChancePercent",
        "HealthPercent",
        "DefensePercent",
        "AttackPercent",
        "Health",
        "Defense",
        "Attack",
    ),
    "Ring": (
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "EffectivenessPercent",
        "EffectResistancePercent",
        "Attack",
        "Health",
        "Defense",
    ),
    "Boots": (
        "Speed",
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "Attack",
        "Health",
        "Defense",
    ),
}

# 1280x720 钢铁工坊敲铁坐标（Origin 8.8 实屏全链路校准；永久严禁包含出售/萃取/整理/重新制作/旧猜测锁按钮坐标）
FORGE_COORDS: dict[str, Any] = {
    "header_roi": (0, 0, 560, 80),                    # 顶栏 y<=80：「钢铁工坊」
    "right_title_roi": (880, 75, 1275, 140),          # 右侧面板标题区 x>=880, y=75..140：「制作装备 【双足飞龙】」
    "popup_guard_roi": (340, 130, 880, 590),          # 居中弹窗守卫区（右界 <=900 防切入右侧面板文案）
    "gold_roi": (722, 15, 850, 48),                   # 顶栏金币纯数字区（避开左侧金币图标与右侧天空石）
    "mat_anchor": (1093, 602),                        # 右侧材料余额中心（实屏形如 143,390/40 或 143,390/400）
    "mat_roi": (990, 586, 1196, 622),                 # 右侧材料余额 OCR 区（覆盖 1093,602，避开上方图标）
    "hunt_tabs": {
        "wyvern": (200, 105),
        "golem": (300, 105),
        "banshee": (400, 105),
        "azimanak": (500, 105),
        "caides": (600, 105),
    },
    "slot_tabs": {
        "Weapon": (506, 215),
        "Helmet": (354, 305),
        "Armor": (354, 478),
        "Boots": (506, 565),
        "Ring": (660, 478),
        "Necklace": (660, 305),
    },
    "craft_count_toggle": (962, 496),                 # 右侧「制作次数(1/10)」切换区锚点
    "craft_count_roi": (910, 472, 1272, 520),         # 右侧「制作次数(1/10)」切换区 ROI
    "craft_count_1_btn": (1187, 496),                 # 右侧制作次数「1」按钮
    "craft_count_10_btn": (1239, 496),                # 右侧制作次数「10」按钮
    "craft_count_1_roi": (1170, 484, 1204, 508),      # 「1」白底亮像素幂等检测 ROI
    "craft_count_10_roi": (1220, 484, 1258, 508),     # 「10」白底亮像素幂等检测 ROI
    "craft_gold_cost_roi": (992, 650, 1110, 690),     # 底部绿色按钮内金币纯数字区（x1>=990 避开金币图标）
    "craft_btn": (1167, 670),                         # 底部绿色「制作」按钮
    "craft_1_btn": (1167, 670),                       # 兼容别名 -> 统一绿色「制作」按钮
    "craft_10_btn": (1167, 670),                      # 兼容别名 -> 统一绿色「制作」按钮
    # Origin 8.8 二次确认弹窗「制作装备10次」（实屏 04_result_10x_raw.png 校准）
    "confirm_popup_roi": (340, 140, 940, 580),
    "confirm_popup_cancel_btn": (484, 532),
    "confirm_popup_craft_btn": (780, 532),
    # Origin 8.8「制作完毕」4+4+2 结果页（实屏 06_actual_10x_result.png 校准；严禁包含重新制作/整理/锁按钮）
    "result_title_anchor": (640, 114),
    "result_title_roi": (500, 85, 780, 145),
    "result_grid_10_rects": (
        (130, 210, 364, 298), (391, 210, 625, 298), (652, 210, 886, 298), (913, 210, 1147, 298),
        (130, 326, 364, 414), (391, 326, 625, 414), (652, 326, 886, 414), (913, 326, 1147, 414),
        (391, 442, 625, 530), (652, 442, 886, 530),
    ),
    "result_grid_10": (
        (247, 254), (508, 254), (769, 254), (1030, 254),
        (247, 370), (508, 370), (769, 370), (1030, 370),
        (508, 486), (769, 486),
    ),
    "result_card_roi": (130, 210, 1147, 530),
    "result_confirm_btn": (484, 654),                 # 唯一安全关闭键「确认 (484,654)」
    "result_confirm_btn_roi": (370, 625, 610, 692),   # 关闭前白名单 OCR 校验区（必含「确认」且零禁词）
}

# 1280x720 炼金术师之塔定向炼制坐标（Origin 8.8 实屏校准；永久严禁包含任何出售/萃取按钮坐标）
CONVERSION_COORDS: dict[str, Any] = {
    "header_roi": (0, 0, 560, 80),
    "right_title_roi": (880, 75, 1275, 140),
    "popup_guard_roi": (340, 130, 880, 590),
    "gold_roi": (722, 15, 850, 48),
    "gem_roi": (740, 520, 1060, 590),
    "preview_roi": (220, 110, 1060, 620),
    "confirm_popup_roi": (340, 180, 940, 640),
    "craft_btn": (1110, 655),
    "confirm_btn": (795, 610),
    "cancel_btn": (485, 610),
    "result_card_roi": (380, 120, 900, 620),
    "result_lock_btn": (845, 172),
    "result_lock_icon_roi": (827, 154, 863, 190),
    "result_confirm_btn": (640, 665),
}

_SLOT_ALIASES: dict[str, str] = {
    "weapon": "Weapon", "武器": "Weapon",
    "helmet": "Helmet", "头盔": "Helmet", "头饰": "Helmet",
    "armor": "Armor", "铠甲": "Armor", "盔甲": "Armor", "衣服": "Armor",
    "necklace": "Necklace", "项链": "Necklace",
    "ring": "Ring", "戒指": "Ring",
    "boots": "Boots", "鞋子": "Boots", "靴子": "Boots",
}

_SET_ALIASES: dict[str, str] = {
    **{k.lower(): k for k in ge.SET_ZH},
    **{v: k for k, v in ge.SET_ZH.items()},
    **{v.rstrip("套"): k for k, v in ge.SET_ZH.items()},
    "破灭套装": "DestructionSet", "破灭套": "DestructionSet", "破灭": "DestructionSet",
    "贯通套装": "PenetrationSet", "贯通套": "PenetrationSet", "贯通": "PenetrationSet",
    "保护套装": "ProtectionSet", "保护套": "ProtectionSet", "保护": "ProtectionSet",
    "抵抗套装": "ResistSet", "抵抗套": "ResistSet", "抵抗": "ResistSet",
    "伤口套装": "InjurySet", "伤口套": "InjurySet", "伤口": "InjurySet",
    "逆袭套装": "ReversalSet", "逆袭套": "ReversalSet", "逆袭": "ReversalSet",
    "回击套装": "RiposteSet", "回击套": "RiposteSet", "回击": "RiposteSet",
    "生命值套装": "HealthSet", "生命套装": "HealthSet",
    "攻击套装": "AttackSet", "防御套装": "DefenseSet",
    "速度套装": "SpeedSet", "暴击套装": "CriticalSet",
    "命中套装": "HitSet", "吸血套装": "LifestealSet",
    "反击套装": "CounterSet", "夹攻套装": "UnitySet",
    "免疫套装": "ImmunitySet", "愤怒套装": "RageSet",
    "复仇套装": "RevengeSet", "激流套装": "TorrentSet",
}

_STAT_ALIASES: dict[str, str] = {
    **{k.lower(): k for k in ge.STAT_ZH},
    **{v: k for k, v in ge.STAT_ZH.items()},
    "速度": "Speed", "速": "Speed", "spd": "Speed",
    "攻击力%": "AttackPercent", "攻击%": "AttackPercent", "攻%": "AttackPercent", "atk%": "AttackPercent",
    "生命值%": "HealthPercent", "生命%": "HealthPercent", "血%": "HealthPercent", "hp%": "HealthPercent",
    "防御力%": "DefensePercent", "防御%": "DefensePercent", "防%": "DefensePercent", "def%": "DefensePercent",
    "暴击率": "CriticalHitChancePercent", "暴击率%": "CriticalHitChancePercent", "cr": "CriticalHitChancePercent",
    "暴击伤害": "CriticalHitDamagePercent", "暴击伤害%": "CriticalHitDamagePercent", "暴伤%": "CriticalHitDamagePercent", "cd": "CriticalHitDamagePercent",
    "效果命中": "EffectivenessPercent", "效果命中%": "EffectivenessPercent", "命中%": "EffectivenessPercent", "eff": "EffectivenessPercent",
    "效果抗性": "EffectResistancePercent", "效果抗性%": "EffectResistancePercent", "抗性%": "EffectResistancePercent", "res": "EffectResistancePercent",
    "固定攻": "Attack", "攻击力": "Attack", "atk": "Attack",
    "固定血": "Health", "生命值": "Health", "hp": "Health",
    "固定防": "Defense", "防御力": "Defense", "def": "Defense",
}

_STAT_UI_ZH: dict[str, str] = {
    "Attack": "攻击力",
    "AttackPercent": "攻击力",
    "Health": "生命值",
    "HealthPercent": "生命值",
    "Defense": "防御力",
    "DefensePercent": "防御力",
    "Speed": "速度",
    "CriticalHitChancePercent": "暴击率",
    "CriticalHitDamagePercent": "暴击伤害",
    "EffectivenessPercent": "效果命中",
    "EffectResistancePercent": "效果抗性",
}

_PCT_STATS: frozenset[str] = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})

_SET_MATCH_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("SpeedSet", ("速度套装", "速度套")),
    ("CriticalSet", ("暴击套装", "暴击套")),
    ("HitSet", ("命中套装", "命中套")),
    ("AttackSet", ("攻击套装", "攻击套")),
    ("HealthSet", ("生命值套装", "生命套装", "生命套")),
    ("DefenseSet", ("防御套装", "防御套")),
    ("DestructionSet", ("破灭套装", "破灭套", "毁灭套装", "毁灭套")),
    ("LifestealSet", ("吸血套装", "吸血套")),
    ("CounterSet", ("反击套装", "反击套")),
    ("ResistSet", ("抵抗套装", "抵抗套", "抗性套装", "抗性套")),
    ("ImmunitySet", ("免疫套装", "免疫套")),
    ("UnitySet", ("夹攻套装", "夹攻套")),
    ("RageSet", ("愤怒套装", "愤怒套")),
    ("PenetrationSet", ("穿透套装", "穿透套", "贯通套装", "贯通套")),
    ("RevengeSet", ("复仇套装", "复仇套")),
    ("InjurySet", ("伤口套装", "伤口套", "伤痕套装", "伤痕套")),
    ("ProtectionSet", ("守护套装", "守护套", "保护套装", "保护套")),
    ("TorrentSet", ("激流套装", "激流套")),
    ("ReversalSet", ("逆转套装", "逆转套", "逆袭套装", "逆袭套")),
    ("RiposteSet", ("反制套装", "反制套", "回击套装", "回击套")),
    ("FervorSet", ("全力套装", "全力套")),
    ("WeakeningSet", ("弱化套装", "弱化套")),
    ("WarfareSet", ("开战套装", "开战套")),
    ("PursuitSet", ("追击套装", "追击套")),
]

_STAT_PAIR_RE = re.compile(
    r"(攻击力|生命值|防御力|速度|暴击率|暴击伤害|效果命中|效果抗性)"
    r"[\s|｜:+：]*(\d[\d,]*)(?:\s*([%％]))?"
)
_THOUSAND_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:,\d{3})*(?!\d))")
_RATIO_RE = re.compile(r"(\d[\d,]*)\s*[/／]\s*(\d[\d,]*)")
_INT_RE = re.compile(r"\d[\d,]*")


class CraftSafetyError(RuntimeError):
    """钢铁工坊敲铁与炼金塔炼制 Fail-Closed 安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_commas(text: str) -> str:
    return _THOUSAND_COMMA_RE.sub("", str(text or ""))


def _atomic_write_json(path: str, payload: dict[str, Any]) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{abs_path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, abs_path)
    return abs_path


def append_progress_jsonl(path: str, event: dict[str, Any]) -> None:
    if not path:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(abs_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def normalize_hunt(raw: str) -> str:
    key = str(raw or "").strip().lower()
    aliases = {
        "wyvern": "wyvern", "龙": "wyvern", "龙讨伐": "wyvern", "双足飞龙": "wyvern",
        "golem": "golem", "木": "golem", "木讨伐": "golem", "魔像": "golem",
        "banshee": "banshee", "水": "banshee", "水讨伐": "banshee", "报丧妖": "banshee",
        "azimanak": "azimanak", "暗": "azimanak", "暗讨伐": "azimanak", "阿吉玛纳克": "azimanak",
        "caides": "caides", "光": "caides", "光讨伐": "caides", "卡戴斯": "caides", "凯戴斯": "caides",
    }
    if key in aliases:
        return aliases[key]
    raise CraftSafetyError(
        "CONFIG_ERROR",
        f"不支持的讨伐类别: {raw!r}（支持: {', '.join(FORGE_HUNTS)}）",
    )


def normalize_slot(raw: str) -> str:
    tok = str(raw or "").strip()
    if tok in _SLOT_ALIASES:
        return _SLOT_ALIASES[tok]
    if tok.lower() in _SLOT_ALIASES:
        return _SLOT_ALIASES[tok.lower()]
    raise CraftSafetyError(
        "CONFIG_ERROR",
        f"不支持的装备部位: {raw!r}（支持: weapon/helmet/armor/necklace/ring/boots）",
    )


def normalize_set_name(raw: str) -> str:
    tok = str(raw or "").strip()
    if not tok:
        raise CraftSafetyError("CONFIG_ERROR", "炼金塔模式必须指定目标套装 (--set)")
    if tok in ge.SET_ZH:
        return tok
    if tok in _SET_ALIASES:
        return _SET_ALIASES[tok]
    low = tok.lower()
    if low in _SET_ALIASES:
        return _SET_ALIASES[low]
    raise CraftSafetyError("CONFIG_ERROR", f"不支持或未知的套装名: {raw!r}")


def normalize_stat_name(raw: str, *, slot: str = "") -> str:
    tok = str(raw or "").strip()
    if not tok:
        raise CraftSafetyError("CONFIG_ERROR", "炼金塔模式必须指定目标主属性 (--main)")
    resolved = _STAT_ALIASES.get(tok) or _STAT_ALIASES.get(tok.lower())
    if not resolved:
        raise CraftSafetyError("CONFIG_ERROR", f"不支持的主属性名: {raw!r}")
    if slot and slot in LEGAL_SLOT_MAINS and resolved not in LEGAL_SLOT_MAINS[slot]:
        raise CraftSafetyError(
            "CONFIG_ERROR",
            f"部位 {ge.GEAR_ZH.get(slot, slot)}({slot}) 不支持主属性 {ge.STAT_ZH.get(resolved, resolved)}({resolved})",
            {"slot": slot, "main": resolved, "legal": list(LEGAL_SLOT_MAINS[slot])},
        )
    return resolved


def _validate_positive_int(val: Any, name: str, *, max_val: int | None = None) -> int:
    if isinstance(val, bool):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 禁止传入布尔值")
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 非法整数: {val!r}") from exc
    if iv <= 0 or (max_val is not None and iv > max_val):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name}={iv} 超出合法范围")
    return iv


def _validate_non_negative_int(val: Any, name: str) -> int:
    if isinstance(val, bool):
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 禁止传入布尔值")
    try:
        fv = float(val)
    except (TypeError, ValueError) as exc:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name} 非法数值: {val!r}") from exc
    if not math.isfinite(fv) or int(fv) < 0:
        raise CraftSafetyError("CONFIG_ERROR", f"参数 {name}={val!r} 不得为负或非有限值")
    return int(fv)


def parse_resource_amount(text: str, *, prefer_ratio_left: bool = False) -> int | None:
    """从 OCR 文本解析金币/材料/转换石整数余额（支持千分位逗号与 avail/cost 比值）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if prefer_ratio_left:
        m = _RATIO_RE.search(raw)
        if m:
            return int(_strip_commas(m.group(1)))
    m_ratio = _RATIO_RE.search(raw)
    if m_ratio:
        return int(_strip_commas(m_ratio.group(1)))
    nums = [int(_strip_commas(x)) for x in _INT_RE.findall(raw)]
    if not nums:
        return None
    return max(nums)


def parse_resource_ratio(text: str) -> tuple[int | None, int | None]:
    """解析实屏资源余额与消耗比值（如 '143,390/40' -> (143390, 40)，无斜杠 -> (余额, None)）。"""
    raw = str(text or "").strip()
    if not raw:
        return None, None
    m_ratio = _RATIO_RE.search(raw)
    if m_ratio:
        return int(_strip_commas(m_ratio.group(1))), int(_strip_commas(m_ratio.group(2)))
    nums = [int(_strip_commas(x)) for x in _INT_RE.findall(raw)]
    if not nums:
        return None, None
    return max(nums), None


def _mean_bgr_crop(crop: Any) -> tuple[float, float, float] | None:
    """计算裁剪图均值 (B, G, R)，同时兼容 numpy ndarray 与纯 Python 二维像素列表。"""
    if crop is None:
        return None
    if np is not None and isinstance(crop, np.ndarray):
        if crop.size == 0 or crop.ndim < 3 or crop.shape[2] < 3:
            return None
        b = float(crop[:, :, 0].mean())
        g = float(crop[:, :, 1].mean())
        r = float(crop[:, :, 2].mean())
        return b, g, r
    if isinstance(crop, (list, tuple)) and crop:
        sb = sg = sr = 0.0
        n = 0
        for row in crop:
            if not isinstance(row, (list, tuple)):
                continue
            for px in row:
                if isinstance(px, (list, tuple)) and len(px) >= 3:
                    sb += float(px[0])
                    sg += float(px[1])
                    sr += float(px[2])
                    n += 1
        if n > 0:
            return sb / n, sg / n, sr / n
    return None


def detect_craft_count_toggle_state(crop_1: Any, crop_10: Any) -> dict[str, Any]:
    """对右侧 [ 1 (1187,496) | 10 (1239,496) ] 做白底亮像素幂等检测：返回 '1' / '10' / 'unknown'。"""
    bgr_1 = _mean_bgr_crop(crop_1)
    bgr_10 = _mean_bgr_crop(crop_10)
    if bgr_1 is None or bgr_10 is None:
        return {"state": "unknown", "luma_1": None, "luma_10": None}
    luma_1 = round((bgr_1[0] + bgr_1[1] + bgr_1[2]) / 3.0, 2)
    luma_10 = round((bgr_10[0] + bgr_10[1] + bgr_10[2]) / 3.0, 2)
    if luma_1 >= 150.0 and luma_10 <= 95.0 and (luma_1 - luma_10) >= 80.0:
        state = "1"
    elif luma_10 >= 150.0 and luma_1 <= 95.0 and (luma_10 - luma_1) >= 80.0:
        state = "10"
    else:
        state = "unknown"
    return {"state": state, "luma_1": luma_1, "luma_10": luma_10}


def detect_card_rank_from_border_crop(border_crop: Any) -> str:
    """依据 8.8「制作完毕」4+4+2 卡片左边框颜色识别品质（蓝 Rare / 紫 Heroic / 红 Epic / Unknown）。"""
    bgr = _mean_bgr_crop(border_crop)
    if bgr is None:
        return "Unknown"
    b, g, r = bgr
    # 实屏 06_actual_10x_result.png 标定（须先判 Heroic 紫再判 Epic 红，避免高 R 紫框落入红框）：
    # - Heroic(紫): RGB(99..118, 38..57, 77..86) -> R 与 B 均显著高于 G（B - G >= 12）
    # - Epic(红):   RGB(88..101, 50..59, 40..46) -> R 远高于 G/B 且 B <= G + 5
    # - Rare(蓝):   RGB(29..64, 57..81, 90..101) -> B 最高且显著高于 R
    if r >= 75.0 and b >= 60.0 and (r - g) >= 20.0 and (b - g) >= 12.0:
        return "Heroic"
    if r >= 70.0 and (r - b) >= 20.0 and (r - g) >= 18.0 and b <= (g + 5.0):
        return "Epic"
    if b >= 75.0 and (b - r) >= 15.0:
        return "Rare"
    return "Unknown"


def validate_and_resolve_batch_cost(
    *,
    batch_count: int,
    default_unit_mat: int,
    default_unit_gold: int,
    ocr_mat_cost: int | None = None,
    ocr_gold_cost: int | None = None,
    require_mat_denominator: bool = True,
) -> tuple[int, int]:
    """严格校核实屏材料分母与金币成本是否匹配当前批次数（彻底废除静默 x10 放缩，不符即 Fail-Closed 熔断）。"""
    cnt = max(1, int(batch_count))
    u_mat = max(1, int(default_unit_mat))
    u_gold = max(1, int(default_unit_gold))
    est_mat = u_mat * cnt
    est_gold = u_gold * cnt

    # 1. 材料分母严格校核：1x 允许 [0.5x, 1.5x] 单次参考（如 20..60 / 28..83），10x 允许 [0.5x, 1.5x] 10连参考（如 200..600 / 275..825）
    mat_min = max(1, int(math.floor(est_mat * 0.5)))
    mat_max = int(math.ceil(est_mat * 1.5))
    if ocr_mat_cost is None:
        if require_mat_denominator:
            raise CraftSafetyError(
                "COST_SCALE_MISMATCH",
                f"实屏材料区缺少 '/消耗' 分母（预期 batch={cnt} 约 {est_mat}），Fail-Closed 熔断不盲点。",
                {"batch_count": cnt, "expected_mat_range": [mat_min, mat_max], "ocr_mat_cost": None},
            )
        eff_mat = est_mat
    else:
        mc = int(ocr_mat_cost)
        if not (mat_min <= mc <= mat_max):
            raise CraftSafetyError(
                "COST_SCALE_MISMATCH",
                f"实屏材料分母 {mc} 与当前批次数 batch={cnt} 不匹配（合法范围 {mat_min}..{mat_max}，禁止静默 x10 放缩），立即熔断。",
                {"batch_count": cnt, "expected_mat_range": [mat_min, mat_max], "ocr_mat_cost": mc},
            )
        eff_mat = mc

    # 2. 金币成本严格校核（覆盖工坊/活动折扣与无折扣区间，但严禁 1x/10x 错位）
    if ocr_gold_cost is None:
        eff_gold = est_gold
    else:
        gc = int(ocr_gold_cost)
        if cnt == 1:
            gold_min, gold_max = 10_000, 150_000
        else:
            gold_min = max(100_000, int(u_gold * 2.2))
            gold_max = max(840_000, int(u_gold * cnt * 4))
        if not (gold_min <= gc <= gold_max):
            raise CraftSafetyError(
                "COST_SCALE_MISMATCH",
                f"实屏金币消耗 {gc:,} 与当前批次数 batch={cnt} 不匹配（合法范围 {gold_min:,}..{gold_max:,}，禁止静默 x10 放缩），立即熔断。",
                {"batch_count": cnt, "expected_gold_range": [gold_min, gold_max], "ocr_gold_cost": gc},
            )
        eff_gold = gc

    return eff_mat, eff_gold


def resolve_live_batch_cost(
    *,
    batch_count: int,
    default_unit_mat: int,
    default_unit_gold: int,
    ocr_mat_cost: int | None = None,
    ocr_gold_cost: int | None = None,
) -> tuple[int, int]:
    """兼容入口：转调严格校核函数 validate_and_resolve_batch_cost（已彻底废除静默 x10 放缩）。"""
    return validate_and_resolve_batch_cost(
        batch_count=batch_count,
        default_unit_mat=default_unit_mat,
        default_unit_gold=default_unit_gold,
        ocr_mat_cost=ocr_mat_cost,
        ocr_gold_cost=ocr_gold_cost,
        require_mat_denominator=(ocr_mat_cost is not None),
    )


def verify_forge_confirm_popup(
    ocr_text: str,
    *,
    batch_count: int,
    expected_mat_cost: int | None = None,
    expected_gold_cost: int | None = None,
) -> dict[str, Any]:
    """校验 8.8 敲铁二次确认弹窗「制作装备10次」/「制作装备」：必含制作关键词+次数一致+材料/金币校核+零禁词。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    reasons: list[str] = []

    if not compact:
        reasons.append("二次确认弹窗 OCR 为空")

    forbidden_hits = [kw for kw in FORGE_CONFIRM_FORBIDDEN_KEYWORDS if kw in compact]
    popup_hits = detect_cross_day_popup_keywords(raw)
    all_forbidden = list(dict.fromkeys([*forbidden_hits, *popup_hits]))
    ok_no_forbidden = len(all_forbidden) == 0
    if not ok_no_forbidden:
        reasons.append(f"二次确认弹窗检出危险/跨日禁词: {all_forbidden}")

    ok_title = "制作装备" in compact
    if compact and not ok_title:
        reasons.append("二次确认弹窗缺少「制作装备」标题")

    has_10x = ("10次" in compact) or ("制作10" in compact)
    if batch_count == 10:
        ok_count = has_10x
        if compact and not ok_count:
            reasons.append("10 连确认弹窗缺少「10次」标识")
    else:
        ok_count = not has_10x
        if compact and not ok_count:
            reasons.append("单敲确认弹窗误出现「10次」标识")

    ok_btn = any(kw in compact for kw in ("制作", "确认", "确定"))
    if compact and not ok_btn:
        reasons.append("二次确认弹窗缺少「制作/确认」按钮字样")

    nums = {int(_strip_commas(x)) for x in _INT_RE.findall(raw)}
    ok_mat = True
    if expected_mat_cost is not None and expected_mat_cost > 0:
        ok_mat = int(expected_mat_cost) in nums
        if compact and not ok_mat:
            reasons.append(f"二次确认弹窗未核对到预期材料消耗 {expected_mat_cost}（实读数值={sorted(nums)}）")

    ok_gold = True
    if expected_gold_cost is not None and expected_gold_cost > 0:
        ok_gold = int(expected_gold_cost) in nums
        if compact and not ok_gold:
            reasons.append(f"二次确认弹窗未核对到预期金币消耗 {expected_gold_cost:,}（实读数值={sorted(nums)}）")

    return {
        "ok": bool(compact and ok_no_forbidden and ok_title and ok_count and ok_btn and ok_mat and ok_gold),
        "ok_no_forbidden": ok_no_forbidden,
        "ok_title": ok_title,
        "ok_count": ok_count,
        "ok_btn": ok_btn,
        "ok_mat": ok_mat,
        "ok_gold": ok_gold,
        "forbidden_hits": all_forbidden,
        "reasons": reasons,
        "raw_text": raw,
    }


def verify_forge_result_page_title(text: str) -> tuple[bool, list[str]]:
    """校验 8.8 敲铁结果页顶栏标题「制作完毕 (640,114)」，并拦截跨日/异常弹窗。"""
    compact = _compact(text)
    missing: list[str] = []
    popup_hits = detect_cross_day_popup_keywords(text)
    if popup_hits:
        missing.extend(f"跨日/异常弹窗:{kw}" for kw in popup_hits)
    if not any(kw in compact for kw in FORGE_RESULT_TITLE_KEYWORDS):
        missing.append("制作完毕")
    return len(missing) == 0, missing


def verify_forge_result_confirm_btn(ocr_text: str) -> dict[str, Any]:
    """结果页关闭按钮「确认 (484,654)」白名单校验：必含「确认」且严禁出现重新制作/整理/出售/萃取/删除/天空石。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    reasons: list[str] = []
    if not compact:
        reasons.append("关闭按钮 ROI OCR 为空")
    forbidden_hits = [kw for kw in RESULT_CLOSE_FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0
    if not ok_no_forbidden:
        reasons.append(f"关闭按钮区检出禁词: {forbidden_hits}")
    ok_confirm = "确认" in compact
    if compact and not ok_confirm:
        reasons.append("关闭按钮区缺少白名单词「确认」")
    return {
        "ok": bool(compact and ok_no_forbidden and ok_confirm),
        "ok_confirm": ok_confirm,
        "ok_no_forbidden": ok_no_forbidden,
        "forbidden_hits": forbidden_hits,
        "reasons": reasons,
        "raw_text": raw,
    }


def detect_cross_day_popup_keywords(*texts: str) -> list[str]:
    """检测顶栏/右侧标题/居中区域是否出现 18:00 跨日签到/大厅/断线弹窗关键词。"""
    hits: list[str] = []
    combined = _compact(" ".join(str(t or "") for t in texts))
    if not combined:
        return hits
    for kw in CROSS_DAY_POPUP_KEYWORDS:
        if kw in combined and kw not in hits:
            hits.append(kw)
    return hits


def verify_forge_page_header(
    header_text: str,
    right_title_text: str | None = None,
    *,
    expected_hunt: str = "",
    popup_text: str = "",
) -> tuple[bool, list[str]]:
    """钢铁工坊在页守卫（Origin 8.8 双区校准 + 跨日弹窗拦截）：
    - 顶栏 (y<=80) 识别「钢铁工坊」；
    - 右侧面板标题区 (x>=880, y=75..140) 识别「制作装备」与当前讨伐名（如【双足飞龙】）；
    - 任一区域命中跨日签到/大厅/断线弹窗关键词立即拦截；
    - 当 right_title_text 为 None 时兼容旧版单字符串调用。
    """
    missing: list[str] = []
    popup_hits = detect_cross_day_popup_keywords(header_text, right_title_text or "", popup_text)
    if popup_hits:
        missing.extend(f"跨日/异常弹窗:{kw}" for kw in popup_hits)

    norm_hunt = normalize_hunt(expected_hunt) if str(expected_hunt or "").strip() else ""
    if right_title_text is not None:
        hdr_compact = _compact(header_text)
        right_compact = _compact(right_title_text)
        if FORGE_PAGE_GUARD_HEADER not in hdr_compact:
            missing.append(FORGE_PAGE_GUARD_HEADER)
        if FORGE_PAGE_GUARD_RIGHT_TITLE not in right_compact:
            missing.append(FORGE_PAGE_GUARD_RIGHT_TITLE)
        if norm_hunt:
            aliases = FORGE_HUNT_TITLE_ALIASES[norm_hunt]
            if not any(alias in right_compact for alias in aliases):
                missing.append(f"讨伐名:{aliases[0]}")
        else:
            all_aliases = tuple(a for vals in FORGE_HUNT_TITLE_ALIASES.values() for a in vals)
            if not any(alias in right_compact for alias in all_aliases):
                missing.append("当前讨伐名")
    else:
        compact = _compact(header_text)
        for kw in FORGE_PAGE_GUARD_KEYWORDS:
            if kw not in compact:
                missing.append(kw)
        if norm_hunt:
            aliases = FORGE_HUNT_TITLE_ALIASES[norm_hunt]
            if not any(alias in compact for alias in aliases):
                missing.append(f"讨伐名:{aliases[0]}")

    return len(missing) == 0, missing


def verify_conversion_page_header(
    header_text: str,
    right_title_text: str | None = None,
    *,
    popup_text: str = "",
) -> tuple[bool, list[str]]:
    """炼金术师之塔在页守卫：顶栏命中「炼金术师之塔」且右侧标题区命中「装备炼制/炼制装备」，兼顾跨日弹窗拦截。"""
    missing: list[str] = []
    popup_hits = detect_cross_day_popup_keywords(header_text, right_title_text or "", popup_text)
    if popup_hits:
        missing.extend(f"跨日/异常弹窗:{kw}" for kw in popup_hits)

    if right_title_text is not None:
        hdr_compact = _compact(header_text)
        right_compact = _compact(right_title_text)
        if CONVERSION_PAGE_GUARD_TOWER not in hdr_compact:
            missing.append(CONVERSION_PAGE_GUARD_TOWER)
        if not any(kw in right_compact for kw in CONVERSION_PAGE_GUARD_TITLES):
            missing.append("装备炼制")
    else:
        compact = _compact(header_text)
        if CONVERSION_PAGE_GUARD_TOWER not in compact:
            missing.append(CONVERSION_PAGE_GUARD_TOWER)
        if not any(kw in compact for kw in CONVERSION_PAGE_GUARD_TITLES):
            missing.append("装备炼制")
    return len(missing) == 0, missing


def verify_conversion_preview(
    preview_text: str,
    *,
    expected_set: str,
    expected_slot: str,
    expected_main: str,
) -> dict[str, Any]:
    """炼金塔制作前 5 项全量 OCR 校验：套装 + 部位 + 主属性 + 品质满格(传说) + 零禁词。"""
    raw = str(preview_text or "")
    compact = _compact(raw)
    reasons: list[str] = []

    # 1. 套装名
    set_tokens = lr._SET_OCR_VARIANTS.get(
        expected_set,
        (ge.SET_ZH.get(expected_set, expected_set), ge.SET_ZH.get(expected_set, expected_set).rstrip("套")),
    )
    ok_set = any(_compact(tok) in compact for tok in set_tokens if tok)
    if not ok_set:
        reasons.append(f"套装不匹配: 预期 {set_tokens}")

    # 2. 部位
    slot_tokens = lr._GEAR_OCR_VARIANTS.get(expected_slot, (ge.GEAR_ZH.get(expected_slot, expected_slot),))
    ok_slot = any(_compact(tok) in compact for tok in slot_tokens if tok)
    if not ok_slot:
        reasons.append(f"部位不匹配: 预期 {slot_tokens}")

    # 3. 主属性（区分百分比与固定值）
    ui_stat = _STAT_UI_ZH.get(expected_main, expected_main)
    is_pct = expected_main in _PCT_STATS
    if expected_main in ("AttackPercent", "HealthPercent", "DefensePercent"):
        ok_main = bool(
            re.search(rf"{re.escape(ui_stat)}[\s|｜:+：]*(?:\d+[\s]*)?[%％]", raw)
            or f"{ge.STAT_ZH.get(expected_main, '')}" in compact
        )
    elif expected_main in ("Attack", "Health", "Defense"):
        # 固定主属性不能把纯百分比主属误当固定值
        has_flat_lbl = ge.STAT_ZH.get(expected_main, "") in compact
        has_plain_no_pct = bool(re.search(rf"{re.escape(ui_stat)}(?![\s|｜:+：]*\d*\s*[%％])", raw))
        ok_main = has_flat_lbl or has_plain_no_pct
    else:
        ok_main = (ui_stat in compact) or (ge.STAT_ZH.get(expected_main, "") in compact)
    if not ok_main:
        reasons.append(f"主属性不匹配: 预期 {ge.STAT_ZH.get(expected_main, expected_main)}({'%' if is_pct else '固定'})")

    # 4. 品质满格（传说）
    has_epic = any(kw.lower() in compact.lower() for kw in EPIC_GRADE_KEYWORDS)
    # 若页面同时出现进度比值如 50/70（未满格）则拦截；满格允许 70/70、100% 或无未满进度
    ratio_unfilled = False
    for m in _RATIO_RE.finditer(raw):
        cur_v = int(_strip_commas(m.group(1)))
        max_v = int(_strip_commas(m.group(2)))
        if max_v > 0 and cur_v < max_v:
            ratio_unfilled = True
            break
    pct_match = re.search(r"(?<!\d)(\d{1,3})\s*[%％]", raw)
    # 仅把紧邻「品质/等级/传说」的百分比视为品质条，避免误把主属性 65% 当品质条
    grade_pct_m = re.search(r"(?:品质|等级|进度|传说)[\s:：]*(\d{1,3})\s*[%％]", raw)
    grade_pct_unfilled = bool(grade_pct_m and int(grade_pct_m.group(1)) < 100)
    has_lower_only = (not has_epic) and any(kw.lower() in compact.lower() for kw in LOWER_GRADE_KEYWORDS)
    ok_epic_grade = has_epic and (not ratio_unfilled) and (not grade_pct_unfilled)
    if not ok_epic_grade:
        if has_lower_only:
            reasons.append("品质未满传说（检出非传说低阶品质）")
        elif ratio_unfilled or grade_pct_unfilled:
            reasons.append("品质条未满格（材料进度未达上限）")
        else:
            reasons.append("未检测到「传说」品质满格标识")

    # 5. 零禁词
    forbidden_hits = [kw for kw in FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0
    if not ok_no_forbidden:
        reasons.append(f"检出危险禁词: {forbidden_hits}")

    _ = pct_match  # explicitly unused outside grade_pct_m
    return {
        "ok": bool(ok_set and ok_slot and ok_main and ok_epic_grade and ok_no_forbidden),
        "ok_set": ok_set,
        "ok_slot": ok_slot,
        "ok_main": ok_main,
        "ok_epic_grade": ok_epic_grade,
        "ok_no_forbidden": ok_no_forbidden,
        "forbidden_hits": forbidden_hits,
        "reasons": reasons,
        "raw_text": raw,
    }


def verify_conversion_confirm_popup(ocr_text: str) -> dict[str, Any]:
    """炼金塔点击制作后的二次确认弹窗全量校验：严禁禁词且必须含确认关键字（Fail-Closed）。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    reasons: list[str] = []
    if not compact:
        reasons.append("确认弹窗 OCR 为空")
    forbidden_hits = [kw for kw in FORBIDDEN_KEYWORDS if kw in compact]
    ok_no_forbidden = len(forbidden_hits) == 0
    if not ok_no_forbidden:
        reasons.append(f"确认弹窗检出危险禁词: {forbidden_hits}")
    confirm_hits = [kw for kw in CONVERSION_CONFIRM_KEYWORDS if kw in compact]
    ok_confirm_kw = len(confirm_hits) > 0
    if compact and not ok_confirm_kw:
        reasons.append(f"确认弹窗缺少预期确认关键字（需含其一: {CONVERSION_CONFIRM_KEYWORDS}）")
    return {
        "ok": bool(compact and ok_no_forbidden and ok_confirm_kw),
        "ok_no_forbidden": ok_no_forbidden,
        "ok_confirm_keyword": ok_confirm_kw,
        "forbidden_hits": forbidden_hits,
        "confirm_hits": confirm_hits,
        "reasons": reasons,
        "raw_text": raw,
    }


def _resolve_parsed_stat(ui_name: str, has_pct: bool) -> str:
    if ui_name == "攻击力":
        return "AttackPercent" if has_pct else "Attack"
    if ui_name == "生命值":
        return "HealthPercent" if has_pct else "Health"
    if ui_name == "防御力":
        return "DefensePercent" if has_pct else "Defense"
    mapping = {
        "速度": "Speed",
        "暴击率": "CriticalHitChancePercent",
        "暴击伤害": "CriticalHitDamagePercent",
        "效果命中": "EffectivenessPercent",
        "效果抗性": "EffectResistancePercent",
    }
    return mapping.get(ui_name, "")


def parse_crafted_gear_card(
    ocr_text: str,
    *,
    default_slot: str = "",
    default_set: str = "",
    default_level: int = 85,
    item_id: str = "",
) -> dict[str, Any]:
    """将敲铁/炼金成品卡 OCR 文本解析为标准 gear_eval 装备字典（Fail-Closed 校验核心字段）。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    if not compact:
        raise CraftSafetyError("CARD_PARSE_FAILED", "成品装备卡 OCR 为空，无法评估。")

    # 1. 品质
    rank = ""
    if "传说" in compact or "epic" in compact.lower():
        rank = "Epic"
    elif "英雄" in compact or "heroic" in compact.lower():
        rank = "Heroic"
    elif "稀有" in compact or "rare" in compact.lower():
        rank = "Rare"
    else:
        raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备品质（传说/英雄/稀有）: {raw!r}")

    # 2. 套装
    set_key = ""
    for sk, variants in _SET_MATCH_PATTERNS:
        if any(_compact(v) in compact for v in variants):
            set_key = sk
            break
    if not set_key:
        m_unk = re.search(r"([A-Za-z][A-Za-z0-9]+Set)", raw)
        if m_unk:
            set_key = m_unk.group(1)
        elif default_set:
            set_key = default_set
        else:
            raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备套装: {raw!r}")

    # 3. 部位
    slot = ""
    for gkey, variants in lr._GEAR_OCR_VARIANTS.items():
        if any(_compact(v) in compact for v in variants):
            slot = gkey
            break
    if not slot:
        slot = default_slot
    if not slot:
        raise CraftSafetyError("CARD_PARSE_FAILED", f"无法识别成品装备部位: {raw!r}")

    # 4. 等级
    m_lv = re.search(r"(?:Lv\.?|等级)\s*(\d{2})", raw, re.IGNORECASE)
    level = int(m_lv.group(1)) if m_lv else int(default_level)

    # 5. 主属性 + 副属性（首条匹配为主属性，其余为副属性）
    stat_pairs: list[dict[str, Any]] = []
    for m in _STAT_PAIR_RE.finditer(raw):
        ui_name = m.group(1)
        val_int = int(_strip_commas(m.group(2)))
        has_pct = bool(m.group(3))
        st_key = _resolve_parsed_stat(ui_name, has_pct)
        if st_key:
            stat_pairs.append({"type": st_key, "value": val_int})

    min_subs = 4 if rank == "Epic" else (3 if rank == "Heroic" else 2)
    if len(stat_pairs) < 1 + min_subs:
        raise CraftSafetyError(
            "CARD_PARSE_FAILED",
            f"成品词条解析不足（{rank} 需 1 主+{min_subs} 副，实得 {len(stat_pairs)} 条）: {raw!r}",
            {"rank": rank, "parsed_count": len(stat_pairs)},
        )

    main_stat = stat_pairs[0]
    substats = stat_pairs[1:1 + (4 if rank == "Epic" else (3 if rank == "Heroic" else 2))]
    return {
        "id": item_id or f"crafted_{int(time.time() * 1000)}",
        "gear": slot,
        "set": set_key,
        "rank": rank,
        "level": level,
        "enhance": 0,
        "locked": False,
        "main": main_stat,
        "substats": substats,
    }


def parse_crafted_gear_card_safe(
    ocr_text: str,
    *,
    default_slot: str = "",
    default_set: str = "",
    default_level: int = 85,
    item_id: str = "",
    ocr_confidence: float | None = None,
    min_ocr_confidence: float = MIN_CARD_OCR_CONFIDENCE,
) -> dict[str, Any]:
    """Fail-Closed 安全解析敲铁/炼金成品卡：绝不静默丢弃异常件，逐项归因供零误萃门禁强锁保留。"""
    raw = str(ocr_text or "").strip()
    compact = _compact(raw)
    fail_reasons: list[str] = []
    details: list[str] = []

    def _add_fail(reason: str, msg: str) -> None:
        if reason not in fail_reasons:
            fail_reasons.append(reason)
        if msg:
            details.append(msg)

    if ocr_confidence is not None:
        try:
            conf_f = float(ocr_confidence)
        except (TypeError, ValueError):
            _add_fail("low_ocr_confidence", f"OCR 置信度非法: {ocr_confidence!r}")
        else:
            if (not math.isfinite(conf_f)) or conf_f < float(min_ocr_confidence):
                _add_fail(
                    "low_ocr_confidence",
                    f"OCR 置信度过低 ({conf_f:.3f} < {min_ocr_confidence:.2f})",
                )

    if not compact:
        _add_fail("ocr_parse_failed", "成品装备卡 OCR 为空")
        return {
            "ok": False,
            "piece": None,
            "fail_reasons": fail_reasons,
            "detail": "; ".join(details),
            "ocr_confidence": ocr_confidence,
        }

    if "\ufffd" in raw or "???" in raw or "？？" in raw:
        _add_fail("low_ocr_confidence", "OCR 文本含乱码/替换字符")

    # 1. 品质
    rank = ""
    if "传说" in compact or "epic" in compact.lower():
        rank = "Epic"
    elif "英雄" in compact or "heroic" in compact.lower():
        rank = "Heroic"
    elif "稀有" in compact or "rare" in compact.lower():
        rank = "Rare"
    else:
        _add_fail("ocr_parse_failed", "无法识别成品装备品质（传说/英雄/稀有）")

    # 2. 套装
    set_key = ""
    for sk, variants in _SET_MATCH_PATTERNS:
        if any(_compact(v) in compact for v in variants):
            set_key = sk
            break
    if not set_key:
        m_unk_en = re.search(r"([A-Za-z][A-Za-z0-9]+Set)", raw)
        m_unk_zh = re.search(r"([\u4e00-\u9fff]{2,6}套装)", compact)
        if m_unk_en:
            set_key = m_unk_en.group(1)
        elif m_unk_zh:
            set_key = m_unk_zh.group(1)
        elif default_set:
            set_key = default_set
        else:
            _add_fail("unknown_set", "无法识别成品装备套装")

    if set_key and set_key not in ge.SET_ZH:
        _add_fail("unknown_set", f"检出未知套装: {set_key}")

    # 3. 部位
    slot = ""
    for gkey, variants in lr._GEAR_OCR_VARIANTS.items():
        if any(_compact(v) in compact for v in variants):
            slot = gkey
            break
    if not slot:
        slot = default_slot
    if not slot:
        _add_fail("ocr_parse_failed", "无法识别成品装备部位")

    # 4. 等级
    m_lv = re.search(r"(?:Lv\.?|等级)\s*(\d{2})", raw, re.IGNORECASE)
    level = int(m_lv.group(1)) if m_lv else int(default_level)

    # 5. 主属性 + 副属性
    stat_pairs: list[dict[str, Any]] = []
    for m in _STAT_PAIR_RE.finditer(raw):
        ui_name = m.group(1)
        val_int = int(_strip_commas(m.group(2)))
        has_pct = bool(m.group(3))
        st_key = _resolve_parsed_stat(ui_name, has_pct)
        if st_key:
            stat_pairs.append({"type": st_key, "value": val_int})

    min_subs = 4 if rank == "Epic" else (3 if rank == "Heroic" else (2 if rank == "Rare" else 4))
    expected_total_stats = 1 + min_subs
    if len(stat_pairs) < expected_total_stats:
        _add_fail(
            "insufficient_stats",
            f"成品词条解析不足（{rank or 'Unknown'} 需 1 主+{min_subs} 副，实得 {len(stat_pairs)} 条）",
        )
    elif len(stat_pairs) > expected_total_stats:
        _add_fail(
            "low_ocr_confidence",
            f"检出多余词条（{rank or 'Unknown'} 预期 1 主+{min_subs} 副共 {expected_total_stats} 条，实得 {len(stat_pairs)} 条，禁止静默截断）",
        )

    main_stat = stat_pairs[0] if stat_pairs else None
    # 严禁静默截断多余词条，完整保留供人工审计与 Fail-Closed 强锁
    substats = stat_pairs[1:] if len(stat_pairs) > 1 else []

    if main_stat is not None and int(main_stat.get("value", 0)) <= 0:
        _add_fail("low_ocr_confidence", f"主属性数值异常: {main_stat}")

    sub_types = [s["type"] for s in substats]
    if len(sub_types) != len(set(sub_types)):
        _add_fail("low_ocr_confidence", f"检出重复副词条类型（疑似 OCR 误读）: {sub_types}")

    if level <= 85:
        for s in substats:
            bounds = _LV85_PLUS0_SUB_BOUNDS.get(s["type"])
            val_i = int(s["value"])
            if bounds is not None and not (bounds[0] <= val_i <= bounds[1]):
                _add_fail(
                    "low_ocr_confidence",
                    f"Lv{level}+0 副词条 {s['type']}={val_i} 超出物理值域 {bounds}（疑似 OCR 误读）",
                )

    piece: dict[str, Any] | None = None
    if main_stat is not None or substats or rank or slot or set_key:
        piece = {
            "id": item_id or f"crafted_{int(time.time() * 1000)}",
            "gear": slot or default_slot or "Unknown",
            "set": set_key or "UnknownSet",
            "rank": rank or "Unknown",
            "level": level,
            "enhance": 0,
            "locked": False,
            "main": main_stat or {"type": "Unknown", "value": 0},
            "substats": substats,
        }

    return {
        "ok": len(fail_reasons) == 0 and piece is not None,
        "piece": piece,
        "fail_reasons": fail_reasons,
        "detail": "; ".join(details),
        "ocr_confidence": ocr_confidence,
    }


def classify_crafted_verdict_detailed(
    ev: dict[str, Any],
    *,
    piece: dict[str, Any] | None = None,
    profile: ge.AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """绝对零误萃门禁归类：
    - 凡绿灯/赌速/极值、黄灯、紫或红>=3速、I8边界件、未知套装、稀缺套装、含速副词条或非明确红灯，
      一律 Fail-Closed 强锁保留（should_lock=True）；
    - 仅 100% 明确低分(❌) + 无速(spd==0) + 非稀缺已知套装才归入 junk（且仍只审计不删装）。
    """
    verdict = str(ev.get("verdict") or "")
    scarcity = str(ev.get("scarcity") or "")
    spd = float(ev.get("spd") or 0.0)
    rank = str((piece or {}).get("rank") or ev.get("rank") or "")
    set_key = str((piece or {}).get("set") or ev.get("set") or "")

    i8_category = ""
    if piece is not None and profile is not None and rules is not None:
        stages_cfg = (rules.get("account_stages") or {}).get("stages") or {}
        stage_cfg = stages_cfg.get(profile.stage) or {}
        auto_arrange = stage_cfg.get("auto_arrange")
        if isinstance(auto_arrange, dict):
            i8_category = lr._classify_i8_boundary(
                piece,
                ev,
                stage=profile.stage,
                profile=profile,
                rules_obj=rules,
                auto_arrange=auto_arrange,
            )

    lock_reasons: list[str] = []
    if verdict.startswith(("🔥", "✅", "💎")):
        lock_reasons.append("green_or_keep_verdict")
    if verdict.startswith("⚠️"):
        lock_reasons.append("yellow_watchlist")
    if scarcity == "unknown" or (set_key and set_key not in ge.SET_ZH):
        lock_reasons.append("unknown_set")
    if rank in ("Epic", "Heroic") and spd >= 3:
        lock_reasons.append("epic_or_heroic_speed_ge_3")
    if i8_category:
        lock_reasons.append(f"i8_boundary:{i8_category}")
    if scarcity == "scarce":
        lock_reasons.append("scarce_set_protect")
    if spd > 0 and "epic_or_heroic_speed_ge_3" not in lock_reasons:
        lock_reasons.append("has_speed_substat")
    if not lock_reasons and not verdict.startswith("❌"):
        lock_reasons.append("non_clear_junk_verdict")

    if any(
        r in ("green_or_keep_verdict", "epic_or_heroic_speed_ge_3") or r.startswith("i8_boundary:")
        for r in lock_reasons
    ):
        tier = "good"
        should_lock = True
    elif any(r in ("unknown_set", "non_clear_junk_verdict") for r in lock_reasons):
        tier = "fail_closed_locked"
        should_lock = True
    elif lock_reasons:
        tier = "watchlist"
        should_lock = True
    else:
        tier = "junk"
        should_lock = False

    return {
        "tier": tier,
        "should_lock": should_lock,
        "lock_reasons": lock_reasons,
        "i8_category": i8_category,
    }


def classify_crafted_verdict(
    ev: dict[str, Any],
    *,
    piece: dict[str, Any] | None = None,
    profile: ge.AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    """依据 gear_eval v2.2 与绝对零误萃门禁归类成品：返回 (tier, should_auto_lock)。"""
    res = classify_crafted_verdict_detailed(ev, piece=piece, profile=profile, rules=rules)
    return str(res["tier"]), bool(res["should_lock"])


def estimate_forge_plan(
    *,
    hunt: str,
    slot: str,
    batch_10: bool = True,
    max_crafts: int = DEFAULT_MAX_CRAFTS,
    min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
    min_mat_reserve: int = DEFAULT_MIN_MAT_RESERVE,
) -> dict[str, Any]:
    """计算钢铁工坊敲铁分批计划与保守金币/材料消耗估算（供 dry-run 与前置校验）。"""
    h = normalize_hunt(hunt)
    sl = normalize_slot(slot)
    mc = _validate_positive_int(max_crafts, "max_crafts", max_val=HARD_MAX_CRAFTS_LIMIT)
    gold_res = _validate_non_negative_int(min_gold_reserve, "min_gold_reserve")
    mat_res = _validate_non_negative_int(min_mat_reserve, "min_mat_reserve")

    unit = FORGE_UNIT_COST[sl]
    batches: list[dict[str, Any]] = []
    remaining = mc
    idx = 0
    while remaining > 0:
        idx += 1
        sz = 10 if (batch_10 and remaining >= 10) else 1
        batches.append({
            "batch_index": idx,
            "count": sz,
            "kind": "batch_10" if sz == 10 else "single_1",
            "est_mat_cost": unit["mat"] * sz,
            "est_gold_cost": unit["gold"] * sz,
        })
        remaining -= sz

    total_mat = sum(b["est_mat_cost"] for b in batches)
    total_gold = sum(b["est_gold_cost"] for b in batches)
    return {
        "mode": "forge",
        "hunt": h,
        "hunt_zh": FORGE_HUNT_ZH[h],
        "mat_zh": FORGE_HUNT_MAT_ZH[h],
        "possible_sets": list(FORGE_HUNT_SETS[h]),
        "slot": sl,
        "slot_zh": ge.GEAR_ZH.get(sl, sl),
        "batch_10": bool(batch_10),
        "max_crafts": mc,
        "batches": batches,
        "unit_mat_cost": unit["mat"],
        "unit_gold_cost": unit["gold"],
        "est_total_mat_cost": total_mat,
        "est_total_gold_cost": total_gold,
        "min_gold_reserve": gold_res,
        "min_mat_reserve": mat_res,
        "required_min_gold_for_full_run": gold_res + total_gold,
        "required_min_mat_for_full_run": mat_res + total_mat,
    }


def estimate_conversion_plan(
    *,
    set_name: str,
    slot: str,
    main_stat: str,
    max_count: int = DEFAULT_CONVERSION_MAX_COUNT,
    min_gem_reserve: int = DEFAULT_MIN_GEM_RESERVE,
    min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
) -> dict[str, Any]:
    """计算炼金塔右三件定向炼制消耗估算与参数合法性校验。"""
    sn = normalize_set_name(set_name)
    sl = normalize_slot(slot)
    ms = normalize_stat_name(main_stat, slot=sl)
    mc = _validate_positive_int(max_count, "max_count", max_val=50)
    gem_res = _validate_non_negative_int(min_gem_reserve, "min_gem_reserve")
    gold_res = _validate_non_negative_int(min_gold_reserve, "min_gold_reserve")

    return {
        "mode": "conversion",
        "set": sn,
        "set_zh": ge.set_display_name(sn),
        "slot": sl,
        "slot_zh": ge.GEAR_ZH.get(sl, sl),
        "main": ms,
        "main_zh": ge.STAT_ZH.get(ms, ms),
        "max_count": mc,
        "unit_gem_cost": 1,
        "unit_core_cost": CONVERSION_CORE_COST,
        "unit_gold_cost": CONVERSION_GOLD_COST,
        "est_total_gem_cost": mc,
        "est_total_core_cost": CONVERSION_CORE_COST * mc,
        "est_total_gold_cost": CONVERSION_GOLD_COST * mc,
        "min_gem_reserve": gem_res,
        "min_gold_reserve": gold_res,
        "required_min_gem_for_full_run": gem_res + mc,
        "required_min_gold_for_full_run": gold_res + CONVERSION_GOLD_COST * mc,
    }


class CraftDriver(Protocol):
    """敲铁/炼金底层驱动协议（支持真机 e7_fast_driver 与离线 Mock 注入）。"""

    def verify_environment(self) -> None: ...
    def refresh_frame(self) -> Any: ...
    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None: ...
    def read_header_text(self, mode: str) -> str: ...
    def read_gold_text(self, mode: str) -> str: ...
    def read_forge_mat_text(self) -> str: ...
    def read_forge_result_card_text(self) -> str: ...
    def read_lock_icon_crop(self, mode: str) -> Any: ...
    def read_conversion_gem_text(self) -> str: ...
    def read_conversion_preview_text(self) -> str: ...
    def read_conversion_confirm_popup_text(self) -> str: ...
    def read_conversion_result_text(self) -> str: ...


class AdbCraftDriver:
    """1280x720 实机敲铁/炼金驱动：复用 e7_fast_driver（nemu_ipc + 持久 ADB + FastOcrEngine）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        out_dir: str = "",
        capturer: fd.FastScreenCapture | None = None,
        shell: fd.PersistentAdbShell | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
    ) -> None:
        disc = fd.discover_adb_and_nemu(adb_path=adb, nemu_folder=nemu_folder, serial=serial)
        self.adb = str(disc["adb_path"] or "adb")
        self.serial = str(disc["serial"] or "")
        self.nemu_folder = str(disc["nemu_folder"] or "") or fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="craft_fallback.png",
        )
        self._shell = shell
        self.ocr = ocr_engine or fd.get_shared_fast_ocr()
        self.last_frame: Any = None

    def _get_shell(self) -> fd.PersistentAdbShell:
        if self._shell is None:
            self._shell = fd.PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def verify_environment(self) -> None:
        if not self.serial:
            raise CraftSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise CraftSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise CraftSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> Any:
        frame = self.capturer.snap()
        w, h = fd.frame_size(frame)
        if frame is not None and (w, h) != EXPECTED_RESOLUTION:
            raise CraftSafetyError("ENVIRONMENT_ERROR", f"截屏实际分辨率为 {w}x{h}，非 1280x720，已中止")
        self.last_frame = frame
        return frame

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def _frame(self) -> Any:
        return self.last_frame if self.last_frame is not None else self.refresh_frame()

    def read_header_text(self, mode: str) -> str:
        roi = FORGE_COORDS["header_roi"] if mode == "forge" else CONVERSION_COORDS["header_roi"]
        return self.ocr.ocr_full(self._frame(), roi)

    def read_right_title_text(self, mode: str) -> str:
        roi = FORGE_COORDS["right_title_roi"] if mode == "forge" else CONVERSION_COORDS["right_title_roi"]
        return self.ocr.ocr_full(self._frame(), roi)

    def read_popup_guard_text(self, mode: str) -> str:
        roi = FORGE_COORDS["popup_guard_roi"] if mode == "forge" else CONVERSION_COORDS["popup_guard_roi"]
        return self.ocr.ocr_full(self._frame(), roi)

    def read_gold_text(self, mode: str) -> str:
        roi = FORGE_COORDS["gold_roi"] if mode == "forge" else CONVERSION_COORDS["gold_roi"]
        return self.ocr.ocr_line(self._frame(), roi)

    def read_forge_mat_text(self) -> str:
        return self.ocr.ocr_line(self._frame(), FORGE_COORDS["mat_roi"])

    def read_forge_gold_cost_text(self) -> str:
        return self.ocr.ocr_line(self._frame(), FORGE_COORDS["craft_gold_cost_roi"])

    def read_forge_count_toggle_crops(self) -> tuple[Any, Any]:
        frame = self._frame()
        return (
            fd.crop_roi(frame, FORGE_COORDS["craft_count_1_roi"]),
            fd.crop_roi(frame, FORGE_COORDS["craft_count_10_roi"]),
        )

    def read_forge_confirm_popup_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), FORGE_COORDS["confirm_popup_roi"])

    def read_forge_result_title_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), FORGE_COORDS["result_title_roi"])

    def read_forge_result_confirm_btn_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), FORGE_COORDS["result_confirm_btn_roi"])

    def _get_stat_icons(self) -> dict[str, Any]:
        icons = getattr(self, "_stat_icons_cache", None)
        if icons is None:
            try:
                icons = bf.load_stat_icons()
            except Exception:
                icons = {}
            self._stat_icons_cache = icons
        return icons

    def read_forge_grid_cards(self, count: int, *, slot: str = "") -> list[dict[str, Any]]:
        """直接从 8.8「制作完毕」4+4+2 结果页单帧解析 N 张卡片（零点击、品质边框 + 官分 + 8 属性图标模板 + 数值 OCR）。"""
        frame = self._frame()
        rects = FORGE_COORDS["result_grid_10_rects"][: max(1, min(int(count), 10))]
        icons = self._get_stat_icons()
        is_left_fixed_slot = slot in ("Weapon", "Helmet", "Armor")
        min_icon_score = 0.55
        min_icon_margin = 0.08
        cards: list[dict[str, Any]] = []
        sub_offsets = (
            ((96, 31, 124, 56), (120, 31, 168, 56)),
            ((170, 31, 198, 56), (194, 31, 240, 56)),
            ((96, 56, 124, 82), (120, 56, 168, 82)),
            ((170, 56, 198, 82), (194, 56, 240, 82)),
        )
        for idx, (cx, cy, cx2, cy2) in enumerate(rects):
            border_crop = fd.crop_roi(frame, (cx + 2, cy + 6, cx + 10, cy + 76))
            rank = detect_card_rank_from_border_crop(border_crop)
            score_raw = self.ocr.ocr_line(frame, (cx + 195, cy + 4, cx2, cy + 28))
            official_es = parse_resource_amount(score_raw)
            main_val_raw = self.ocr.ocr_line(frame, (cx + 116, cy + 4, cx + 188, cy + 28))
            main_val = parse_resource_amount(main_val_raw) or 0
            main_icon_name = ""
            icon_scores: list[float] = []
            anomalies: list[str] = []

            if icons:
                main_icon_crop = fd.crop_roi(frame, (cx + 96, cy + 4, cx + 122, cy + 28))
                m_base, m_score, m_margin = bf.match_stat_icon(
                    main_icon_crop,
                    icons,
                    min_score=min_icon_score,
                    min_margin=min_icon_margin,
                )
                if m_base in ("", "UNKNOWN") or float(m_score) < min_icon_score or float(m_margin) < min_icon_margin:
                    m_eff_score = 0.0
                    if not is_left_fixed_slot:
                        anomalies.append(f"main_icon_unmatched:{m_base}(score={m_score},margin={m_margin})")
                else:
                    resolved_main = bf.resolve_stat_type(m_base, main_val_raw)
                    if resolved_main in ("", "UNKNOWN"):
                        m_eff_score = 0.0
                        if not is_left_fixed_slot:
                            anomalies.append(f"main_stat_unresolved:{m_base}")
                    else:
                        main_icon_name = resolved_main
                        m_eff_score = float(m_score)
                if not is_left_fixed_slot:
                    icon_scores.append(m_eff_score)
            else:
                anomalies.append("stat_icons_missing")
                icon_scores.append(0.0)

            substats: list[dict[str, Any]] = []
            expected_subs = 4 if rank == "Epic" else (3 if rank == "Heroic" else (2 if rank == "Rare" else 4))
            for s_idx in range(expected_subs):
                ioff, voff = sub_offsets[s_idx]
                icon_crop = fd.crop_roi(frame, (cx + ioff[0], cy + ioff[1], cx + ioff[2], cy + ioff[3]))
                val_txt = self.ocr.ocr_line(frame, (cx + voff[0], cy + voff[1], cx + voff[2], cy + voff[3]))
                val_num = parse_resource_amount(val_txt)
                if not str(val_txt or "").strip() or val_num is None:
                    anomalies.append(f"sub_{s_idx}_value_unreadable:{val_txt!r}")
                    icon_scores.append(0.0)
                    continue
                st_type = ""
                if icons:
                    s_base, s_score, s_margin = bf.match_stat_icon(
                        icon_crop,
                        icons,
                        min_score=min_icon_score,
                        min_margin=min_icon_margin,
                    )
                    if s_base in ("", "UNKNOWN") or float(s_score) < min_icon_score or float(s_margin) < min_icon_margin:
                        anomalies.append(f"sub_{s_idx}_icon_unmatched:{s_base}(score={s_score},margin={s_margin})")
                        icon_scores.append(0.0)
                    else:
                        resolved_sub = bf.resolve_stat_type(s_base, val_txt)
                        if resolved_sub in ("", "UNKNOWN"):
                            anomalies.append(f"sub_{s_idx}_stat_unresolved:{s_base}")
                            icon_scores.append(0.0)
                        else:
                            st_type = resolved_sub
                            icon_scores.append(float(s_score))
                else:
                    icon_scores.append(0.0)
                if st_type and st_type != "UNKNOWN":
                    substats.append({"type": st_type, "value": int(val_num)})

            conf = 0.0 if (not icon_scores or anomalies) else min(icon_scores)
            cards.append({
                "source": "grid_88",
                "slot_index": idx,
                "rank": rank,
                "official_es": official_es,
                "main": {"type": main_icon_name or "Unknown", "value": int(main_val)},
                "substats": substats,
                "set": "",
                "ocr_confidence": round(float(conf), 4),
                "icon_anomalies": anomalies,
                "raw_text": f"grid_88[{idx}] rank={rank} es={official_es} main={main_val_raw!r}",
            })
        return cards

    def _ocr_full_with_confidence(self, roi: tuple[int, int, int, int]) -> tuple[str, float | None]:
        frame = self._frame()
        get_ts = getattr(self.ocr, "_get_ts", None)
        if callable(get_ts):
            try:
                ts = get_ts()
                detect_fn = getattr(ts, "detect_and_ocr", None)
                if callable(detect_fn):
                    crop = fd.crop_roi(frame, roi)
                    res = detect_fn(crop) or []

                    def _sort_key(item: Any) -> tuple[int, float]:
                        bx = getattr(item, "box", None)
                        if bx is not None:
                            return (round(float(bx[0][1]) / 16.0), float(bx[0][0]))
                        if isinstance(item, dict) and item.get("box") is not None:
                            b0 = item["box"][0]
                            return (round(float(b0[1]) / 16.0), float(b0[0]))
                        return (0, 0.0)

                    res_sorted = sorted(res, key=_sort_key)
                    parts: list[str] = []
                    scores: list[float] = []
                    unwrap = getattr(self.ocr, "_unwrap_text", None)
                    for item in res_sorted:
                        txt = unwrap(item) if callable(unwrap) else str(item or "").strip()
                        if txt:
                            parts.append(txt)
                        sc = getattr(item, "score", None)
                        if sc is None and isinstance(item, dict):
                            sc = item.get("score")
                        if sc is None and isinstance(item, (tuple, list)):
                            if len(item) >= 3 and isinstance(item[2], (int, float)):
                                sc = item[2]
                            elif len(item) == 2 and isinstance(item[1], (int, float)):
                                sc = item[1]
                        if isinstance(sc, (int, float)) and not isinstance(sc, bool) and math.isfinite(float(sc)):
                            scores.append(float(sc))
                    if not parts:
                        return "", 0.0
                    min_score = min(scores) if scores else None
                    return " | ".join(parts), min_score
            except Exception:
                # P1-4 Fail-Closed：OCR 底层异常时严禁返回 None 绕过置信度门禁，显式返回 0.0 触发强锁/强保留
                try:
                    fallback_txt = str(self.ocr.ocr_full(frame, roi) or "")
                except Exception:
                    fallback_txt = ""
                return fallback_txt, 0.0
        return self.ocr.ocr_full(frame, roi), None

    def read_forge_result_card_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), FORGE_COORDS["result_card_roi"])

    def read_forge_result_card_with_confidence(self) -> tuple[str, float | None]:
        return self._ocr_full_with_confidence(FORGE_COORDS["result_card_roi"])

    def read_lock_icon_crop(self, mode: str) -> Any:
        if mode != "conversion":
            raise CraftSafetyError(
                "UNSUPPORTED_FORGE_RESULT_LOCK",
                "Origin 8.8 敲铁「制作完毕」结果页不支持单格上锁，严禁读取/点击旧猜测锁坐标。",
            )
        return fd.crop_roi(self._frame(), CONVERSION_COORDS["result_lock_icon_roi"])

    def read_conversion_gem_text(self) -> str:
        return self.ocr.ocr_line(self._frame(), CONVERSION_COORDS["gem_roi"])

    def read_conversion_preview_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["preview_roi"])

    def read_conversion_confirm_popup_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["confirm_popup_roi"])

    def read_conversion_result_text(self) -> str:
        return self.ocr.ocr_full(self._frame(), CONVERSION_COORDS["result_card_roi"])

    def read_conversion_result_with_confidence(self) -> tuple[str, float | None]:
        return self._ocr_full_with_confidence(CONVERSION_COORDS["result_card_roi"])

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None


class CraftStateMachine:
    """钢铁工坊敲铁（--mode forge）与炼金塔定向炼制（--mode conversion）统一确定性状态机。"""

    def __init__(
        self,
        *,
        mode: str,
        driver: CraftDriver | None = None,
        dry_run: bool = True,
        # Forge params
        hunt: str = "wyvern",
        slot: str = "weapon",
        batch_10: bool = True,
        max_crafts: int = DEFAULT_MAX_CRAFTS,
        min_gold_reserve: int = DEFAULT_MIN_GOLD_RESERVE,
        min_mat_reserve: int = DEFAULT_MIN_MAT_RESERVE,
        auto_lock_good: bool = True,
        # Conversion params
        set_name: str = "",
        main_stat: str = "",
        max_count: int = DEFAULT_CONVERSION_MAX_COUNT,
        min_gem_reserve: int = DEFAULT_MIN_GEM_RESERVE,
        # Shared eval & audit params
        stage: str = "mid_late",
        profile: ge.AccountProfile | None = None,
        rules: dict[str, Any] | None = None,
        out_dir: str = "",
        audit_log: str = "",
        progress_jsonl: str = "",
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        poll_timeout_s: float = 2.0,
        poll_interval_s: float = 0.05,
        max_verify_polls: int | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.mode = str(mode or "").strip().lower()
        if self.mode not in ("forge", "conversion"):
            raise CraftSafetyError("CONFIG_ERROR", f"不支持的制作模式: {mode!r}（仅支持 forge / conversion）")
        self.driver = driver
        self.dry_run = bool(dry_run)
        self.auto_lock_good = bool(auto_lock_good)
        self.rules = rules if rules is not None else ge.load_gear_rules()
        self.profile = profile if profile is not None else ge.AccountProfile.for_stage(stage or "mid_late", rules=self.rules)
        self.out_dir = str(out_dir or "").strip()
        self.audit_log = str(audit_log or "").strip()
        if progress_jsonl:
            self.progress_jsonl = str(progress_jsonl).strip()
        elif self.out_dir:
            self.progress_jsonl = os.path.join(self.out_dir, "craft_progress.jsonl")
        else:
            self.progress_jsonl = ""
        self.on_progress = on_progress
        self.poll_timeout_s = max(0.0, float(poll_timeout_s))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        self.max_verify_polls = max_verify_polls
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

        if self.mode == "forge":
            self.plan = estimate_forge_plan(
                hunt=hunt,
                slot=slot,
                batch_10=batch_10,
                max_crafts=max_crafts,
                min_gold_reserve=min_gold_reserve,
                min_mat_reserve=min_mat_reserve,
            )
        else:
            self.plan = estimate_conversion_plan(
                set_name=set_name,
                slot=slot,
                main_stat=main_stat,
                max_count=max_count,
                min_gem_reserve=min_gem_reserve,
                min_gold_reserve=min_gold_reserve,
            )

        self.crafted_items: list[dict[str, Any]] = []
        self.locked_good_items: list[dict[str, Any]] = []
        self.watchlist_items: list[dict[str, Any]] = []
        self.fail_closed_locked_items: list[dict[str, Any]] = []
        self.needs_lock_items: list[dict[str, Any]] = []
        self.junk_audit_items: list[dict[str, Any]] = []
        self.batches_executed: int = 0
        self.stop_reason: str = ""
        self.resource_snapshots: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.last_audit_files: tuple[str, str] | None = None
        self._t0 = self._clock_fn()

    def _emit_progress(self, event: dict[str, Any]) -> None:
        if self.progress_jsonl:
            append_progress_jsonl(self.progress_jsonl, event)
        if self.on_progress is not None:
            self.on_progress(event)

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": CRAFT_SCHEMA_VERSION,
            "rule_version": str(self.rules.get("rule_version", ge.RULE_VERSION)),
            "account_stage": self.profile.stage,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": round(max(0.0, self._clock_fn() - self._t0), 3),
            "execution_mode": "dry-run" if self.dry_run else "execute",
            "craft_mode": self.mode,
            "auto_lock_good": self.auto_lock_good,
            "auto_delete_junk": False,  # 硬编码永不自动出售/萃取
            "followup_workflow": FORGE_FOLLOWUP_WORKFLOW if self.mode == "forge" else "",
            "status": status,
            "stop_reason": self.stop_reason,
            "plan": self.plan,
            "batches_executed": self.batches_executed,
            "crafted_count": len(self.crafted_items),
            "locked_good_count": len(self.locked_good_items),
            "watchlist_count": len(self.watchlist_items),
            "fail_closed_locked_count": len(self.fail_closed_locked_items),
            "needs_lock_count": len(self.needs_lock_items),
            "total_locked_count": sum(1 for r in self.crafted_items if r.get("locked_confirmed")),
            "junk_audit_count": len(self.junk_audit_items),
            "resource_snapshots": self.resource_snapshots,
            "crafted_items": self.crafted_items,
            "locked_good_items": self.locked_good_items,
            "watchlist_items": self.watchlist_items,
            "fail_closed_locked_items": self.fail_closed_locked_items,
            "needs_lock_items": self.needs_lock_items,
            "junk_audit_items": self.junk_audit_items,
            "warnings": self.warnings,
            "progress_jsonl": self.progress_jsonl,
            "error": error,
        }

    def _persist_audit(self, report: dict[str, Any]) -> None:
        json_path = self.audit_log
        if not json_path and self.out_dir:
            json_path = os.path.join(self.out_dir, "craft_audit.json")
        if not json_path:
            return
        self.last_audit_files = write_craft_audit_report(report, json_path)

    def _auto_lock_current_card(self, item_id: str) -> dict[str, Any]:
        """对炼金塔单件成品执行三态像素检测 + 上锁点击 + 像素回读确认（8.8 敲铁结果页严禁盲点锁按钮）。"""
        assert self.driver is not None
        if self.mode == "forge":
            raise CraftSafetyError(
                "UNSUPPORTED_FORGE_RESULT_LOCK",
                f"8.8 钢铁工坊「制作完毕」结果页不支持单格弹窗上锁（{item_id}），严禁盲点旧猜测锁坐标；请走 {FORGE_FOLLOWUP_WORKFLOW}。",
                {"item_id": item_id},
            )
        probe_before = lr.detect_lock_icon_state(
            self.driver.read_lock_icon_crop(self.mode),
            allow_uniform_silver_unlocked=True,
        )
        if probe_before["state"] == "unknown":
            raise CraftSafetyError(
                "LOCK_STATE_UNKNOWN",
                f"成品 {item_id} 锁图标状态为 unknown（{probe_before}），Fail-Closed 熔断不盲点。",
                {"item_id": item_id, "probe": probe_before},
            )
        if probe_before["state"] == "locked":
            return {"locked_confirmed": True, "tapped_lock": False, "before": probe_before, "after": probe_before}

        lock_xy = CONVERSION_COORDS["result_lock_btn"]
        self.driver.tap(lock_xy, wait_s=0.12, label=f"lock_crafted:{item_id}")
        last_probe = dict(probe_before)

        def _is_locked() -> bool:
            nonlocal last_probe
            last_probe = lr.detect_lock_icon_state(
                self.driver.read_lock_icon_crop(self.mode),
                allow_uniform_silver_unlocked=True,
            )
            return last_probe["state"] == "locked"

        ok = fd.wait_until(
            _is_locked,
            timeout=self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if not ok:
            raise CraftSafetyError(
                "LOCK_VERIFY_FAILED",
                f"成品 {item_id} 点击上锁后像素回读未确认 locked（after={last_probe['state']}），Fail-Closed 熔断。",
                {"item_id": item_id, "before": probe_before, "after": last_probe},
            )
        return {"locked_confirmed": True, "tapped_lock": True, "before": probe_before, "after": last_probe}

    def _finalize_recorded_piece(
        self,
        *,
        piece_id: str,
        batch_index: int,
        slot_index: int,
        piece: dict[str, Any],
        ev: dict[str, Any],
        tier: str,
        should_lock: bool,
        lock_reasons: list[str],
        i8_category: str,
        ocr_confidence: float | None,
    ) -> dict[str, Any]:
        """先写入审计清单，再按模式决定是否实机上锁（P1-4：异常前必保留当格完整审计记录）。"""
        if should_lock:
            if self.mode == "forge":
                initial_disp = "needs_lock_followup" if self.auto_lock_good else (
                    "good_lock_disabled" if tier == "good" else (
                        "watchlist_keep_for_review" if tier == "watchlist" else "fail_closed_lock_disabled"
                    )
                )
            elif self.auto_lock_good:
                initial_disp = "pending_auto_lock"
            else:
                initial_disp = (
                    "good_lock_disabled" if tier == "good" else (
                        "watchlist_keep_for_review" if tier == "watchlist" else "fail_closed_lock_disabled"
                    )
                )
        else:
            initial_disp = "audit_only_no_delete"

        record: dict[str, Any] = {
            "id": piece_id,
            "batch_index": batch_index,
            "slot_index": slot_index,
            "gear": piece["gear"],
            "gear_zh": ge.GEAR_ZH.get(piece["gear"], piece["gear"]),
            "set": piece["set"],
            "set_zh": ge.set_display_name(piece["set"], rules=self.rules),
            "rank": piece["rank"],
            "rank_zh": ge.RANK_ZH.get(piece["rank"], piece["rank"]),
            "level": piece["level"],
            "enhance": 0,
            "main": piece["main"],
            "main_zh": ge.STAT_ZH.get(piece["main"]["type"], piece["main"]["type"]),
            "substats": piece["substats"],
            "es": ev["es"],
            "gs": ev["gs"],
            "spd": ev["spd"],
            "scarcity": ev["scarcity"],
            "verdict": ev["verdict"],
            "tier": tier,
            "lock_reasons": list(lock_reasons),
            "i8_category": i8_category,
            "ocr_confidence": ocr_confidence,
            "needs_lock": bool(should_lock),
            "disposition": initial_disp,
            "locked_confirmed": False,
            "tapped_lock": False,
        }
        # 先落入内存审计列表与各桶，确保后续即便上锁抛异常也不会丢失当格审计记录
        self.crafted_items.append(record)
        if tier == "good":
            self.locked_good_items.append(record)
        elif tier == "watchlist":
            self.watchlist_items.append(record)
        elif tier == "fail_closed_locked":
            self.fail_closed_locked_items.append(record)
        else:
            self.junk_audit_items.append(record)

        if should_lock:
            self.needs_lock_items.append(record)

        # 8.8 钢铁工坊结果页严禁盲点锁按钮，全部交由 needs_lock_items + capture -> lock --auto-i8 -> clean-bag
        if should_lock and self.auto_lock_good and self.mode == "conversion":
            try:
                lock_info = self._auto_lock_current_card(piece_id)
            except CraftSafetyError:
                record["disposition"] = "lock_failed_needs_manual_lock"
                self._persist_audit(self._build_report("aborted"))
                raise
            record["locked_confirmed"] = bool(lock_info["locked_confirmed"])
            record["tapped_lock"] = bool(lock_info["tapped_lock"])
            if tier == "good":
                record["disposition"] = "auto_locked"
            elif tier == "watchlist":
                record["disposition"] = "auto_locked_watchlist"
            else:
                record["disposition"] = "auto_locked_fail_closed"
            if record["locked_confirmed"] and record in self.needs_lock_items:
                self.needs_lock_items.remove(record)
                record["needs_lock"] = False

        return record

    def _evaluate_and_record_piece(
        self,
        raw_card_text: str,
        *,
        batch_index: int,
        slot_index: int,
        default_slot: str,
        default_set: str = "",
        ocr_confidence: float | None = None,
    ) -> dict[str, Any]:
        piece_id = f"{self.mode}_b{batch_index}_s{slot_index}"
        parsed = parse_crafted_gear_card_safe(
            raw_card_text,
            default_slot=default_slot,
            default_set=default_set,
            default_level=85,
            item_id=piece_id,
            ocr_confidence=ocr_confidence,
        )

        i8_category = ""
        lock_reasons: list[str] = []
        if not parsed["ok"]:
            tier = "fail_closed_locked"
            should_lock = True
            lock_reasons = list(parsed["fail_reasons"])
            piece = parsed["piece"] or {
                "id": piece_id,
                "gear": default_slot or "Unknown",
                "set": default_set or "UnknownSet",
                "rank": "Unknown",
                "level": 85,
                "enhance": 0,
                "locked": False,
                "main": {"type": "Unknown", "value": 0},
                "substats": [],
            }
            ev = {
                "es": 0.0,
                "gs": 0.0,
                "spd": 0,
                "scarcity": "unknown",
                "verdict": f"🔒Fail-Closed强保留({'; '.join(lock_reasons)}: {parsed['detail']})",
            }
            self.warnings.append(f"{piece_id}: Fail-Closed 强锁保留（{parsed['detail']}）")
        else:
            piece = parsed["piece"]
            assert piece is not None
            ev = ge.evaluate_piece(piece, profile=self.profile, rules=self.rules)
            cls = classify_crafted_verdict_detailed(
                ev,
                piece=piece,
                profile=self.profile,
                rules=self.rules,
            )
            tier = str(cls["tier"])
            should_lock = bool(cls["should_lock"])
            lock_reasons = list(cls["lock_reasons"])
            i8_category = str(cls["i8_category"])

        return self._finalize_recorded_piece(
            piece_id=piece_id,
            batch_index=batch_index,
            slot_index=slot_index,
            piece=piece,
            ev=ev,
            tier=tier,
            should_lock=should_lock,
            lock_reasons=lock_reasons,
            i8_category=i8_category,
            ocr_confidence=ocr_confidence,
        )

    def _evaluate_and_record_grid_card(
        self,
        card: dict[str, Any],
        *,
        batch_index: int,
        slot_index: int,
        default_slot: str,
        hunt: str,
    ) -> dict[str, Any]:
        """评估 8.8「制作完毕」4+4+2 网格结构化卡片：未知套装时按讨伐全候选套装并集做最保守 Fail-Closed 判定。"""
        piece_id = f"{self.mode}_b{batch_index}_s{slot_index}"
        rank = str(card.get("rank") or "Unknown")
        conf = card.get("ocr_confidence")
        substats = list(card.get("substats") or [])
        main_obj = dict(card.get("main") or {"type": "Unknown", "value": 0})
        raw_main_type = str(main_obj.get("type") or "").strip()
        if raw_main_type in ("", "Unknown", "UNKNOWN") and default_slot in LEGAL_SLOT_MAINS and len(LEGAL_SLOT_MAINS[default_slot]) == 1:
            main_obj["type"] = LEGAL_SLOT_MAINS[default_slot][0]
        official_es = card.get("official_es")
        set_key = str(card.get("set") or "").strip()
        icon_anomalies = list(card.get("icon_anomalies") or [])

        fail_reasons: list[str] = []
        details: list[str] = []

        def _add_fail(r: str, d: str) -> None:
            if r not in fail_reasons:
                fail_reasons.append(r)
            if d:
                details.append(d)

        # P0-NEW-2(1)：网格卡缺失官分或官分 <= 0 -> 强制 Fail-Closed 强保留
        parsed_es: int | None = None
        if official_es is None or isinstance(official_es, bool):
            _add_fail("ocr_parse_failed", f"网格卡官分缺失或非法: {official_es!r}")
        else:
            try:
                parsed_es = int(official_es)
            except (TypeError, ValueError):
                _add_fail("ocr_parse_failed", f"网格卡官分无法解析为整数: {official_es!r}")
            else:
                if parsed_es <= 0:
                    _add_fail("ocr_parse_failed", f"网格卡官分非法 (<=0): {parsed_es}")

        # P0-NEW-2(2)：conf is None 严禁绕过置信度门禁
        if conf is None or isinstance(conf, bool):
            _add_fail("low_ocr_confidence", f"网格卡缺失置信度: {conf!r}")
        else:
            try:
                cf = float(conf)
            except (TypeError, ValueError):
                _add_fail("low_ocr_confidence", f"网格卡置信度非法: {conf!r}")
            else:
                if (not math.isfinite(cf)) or cf < MIN_CARD_OCR_CONFIDENCE:
                    _add_fail("low_ocr_confidence", f"网格卡置信度过低 ({cf:.3f} < {MIN_CARD_OCR_CONFIDENCE:.2f})")

        if icon_anomalies:
            _add_fail("low_ocr_confidence", f"网格卡图标匹配异常: {icon_anomalies}")

        # P0-NEW-2(4)：主属性类型/合法性/数值强制校验（右三未知主属绝不放行进 junk）
        final_main_type = str(main_obj.get("type") or "").strip()
        if final_main_type in ("", "Unknown", "UNKNOWN"):
            _add_fail("ocr_parse_failed", f"网格卡主属性类型未知: {final_main_type!r}")
        elif default_slot in LEGAL_SLOT_MAINS and final_main_type not in LEGAL_SLOT_MAINS[default_slot]:
            _add_fail("ocr_parse_failed", f"网格卡主属性 {final_main_type} 与部位 {default_slot} 不匹配")
        try:
            main_val_i = int(main_obj.get("value") or 0)
        except (TypeError, ValueError):
            main_val_i = 0
        if main_val_i <= 0:
            _add_fail("ocr_parse_failed", f"网格卡主属性数值异常 (<=0): {main_obj.get('value')!r}")

        if rank not in ("Epic", "Heroic", "Rare"):
            _add_fail("ocr_parse_failed", f"无法识别网格卡品质边框: {rank!r}")

        min_subs = 4 if rank == "Epic" else (3 if rank == "Heroic" else (2 if rank == "Rare" else 4))
        if len(substats) < min_subs:
            _add_fail("insufficient_stats", f"网格卡副词条不足（{rank} 需 {min_subs} 条，实得 {len(substats)} 条）")
        elif len(substats) > min_subs:
            _add_fail("low_ocr_confidence", f"网格卡检出多余副词条（{rank} 预期 {min_subs} 条，实得 {len(substats)} 条）")

        sub_types = [str(s.get("type") or "").strip() for s in substats]
        if len(sub_types) != len(set(sub_types)):
            _add_fail("low_ocr_confidence", f"网格卡检出重复副词条: {sub_types}")

        # P0-NEW-2(3)：任一副词条类型不在 _LV85_PLUS0_SUB_BOUNDS（如 UNKNOWN/空串）一律 Fail-Closed
        for s in substats:
            st = str(s.get("type") or "").strip()
            val_i = int(s.get("value") or 0)
            bounds = _LV85_PLUS0_SUB_BOUNDS.get(st)
            if bounds is None:
                _add_fail("ocr_parse_failed", f"网格卡副词条类型未知/非法: {st!r}")
            elif not (bounds[0] <= val_i <= bounds[1]):
                _add_fail("low_ocr_confidence", f"网格卡 Lv85+0 副词条 {st}={val_i} 超物理值域 {bounds}（疑似漏%或误读）")

        if set_key and set_key not in ge.SET_ZH:
            _add_fail("unknown_set", f"网格卡检出未知套装: {set_key}")

        candidate_sets = (set_key,) if set_key else FORGE_HUNT_SETS.get(hunt, ())
        if not candidate_sets:
            _add_fail("unknown_set", "无法确定讨伐候选套装")

        piece_base = {
            "id": piece_id,
            "gear": default_slot or "Unknown",
            "set": set_key or (candidate_sets[0] if candidate_sets else "UnknownSet"),
            "rank": rank,
            "level": 85,
            "enhance": 0,
            "locked": False,
            "main": main_obj,
            "substats": substats,
        }

        if fail_reasons:
            ev = {
                "es": float(parsed_es) if (parsed_es is not None and parsed_es > 0) else 0.0,
                "gs": 0.0,
                "spd": max((int(s["value"]) for s in substats if s.get("type") == "Speed"), default=0),
                "scarcity": "unknown",
                "verdict": f"🔒Fail-Closed强保留({'; '.join(fail_reasons)}: {'; '.join(details)})",
            }
            self.warnings.append(f"{piece_id}: 8.8 网格卡 Fail-Closed 强保留（{'; '.join(details)}）")
            return self._finalize_recorded_piece(
                piece_id=piece_id,
                batch_index=batch_index,
                slot_index=slot_index,
                piece=piece_base,
                ev=ev,
                tier="fail_closed_locked",
                should_lock=True,
                lock_reasons=fail_reasons,
                i8_category="",
                ocr_confidence=conf,
            )

        # 按候选套装并集最保守评估：任一可能套装触发强锁即强保留
        union_reasons: list[str] = []
        chosen_ev: dict[str, Any] | None = None
        chosen_cls: dict[str, Any] | None = None
        chosen_set = piece_base["set"]
        for cand_set in candidate_sets:
            p_try = dict(piece_base, set=cand_set)
            ev_try = ge.evaluate_piece(p_try, profile=self.profile, rules=self.rules)
            cls_try = classify_crafted_verdict_detailed(ev_try, piece=p_try, profile=self.profile, rules=self.rules)
            for r in cls_try["lock_reasons"]:
                if r not in union_reasons:
                    union_reasons.append(r)
            if chosen_cls is None or (cls_try["should_lock"] and not chosen_cls["should_lock"]):
                chosen_ev = ev_try
                chosen_cls = cls_try
                chosen_set = cand_set

        assert chosen_ev is not None and chosen_cls is not None
        # 8.8 网格官分额外兜底：紫/红官分 >= 21 即使尚未识别套装图标也绝不落入废胚
        if rank in ("Epic", "Heroic") and official_es is not None and int(official_es) >= 21:
            if "official_es_ge_21_protect" not in union_reasons:
                union_reasons.append("official_es_ge_21_protect")

        should_lock = bool(union_reasons)
        if any(
            r in ("green_or_keep_verdict", "epic_or_heroic_speed_ge_3", "official_es_ge_21_protect") or r.startswith("i8_boundary:")
            for r in union_reasons
        ):
            tier = "good"
        elif any(r in ("unknown_set", "non_clear_junk_verdict") for r in union_reasons):
            tier = "fail_closed_locked"
        elif union_reasons:
            tier = "watchlist"
        else:
            tier = "junk"

        piece_final = dict(piece_base, set=chosen_set)
        return self._finalize_recorded_piece(
            piece_id=piece_id,
            batch_index=batch_index,
            slot_index=slot_index,
            piece=piece_final,
            ev=chosen_ev,
            tier=tier,
            should_lock=should_lock,
            lock_reasons=union_reasons,
            i8_category=str(chosen_cls.get("i8_category") or ""),
            ocr_confidence=conf,
        )

    def _check_forge_page_guard(self, *, expected_hunt: str = "") -> None:
        assert self.driver is not None
        self.driver.refresh_frame()
        hdr = self.driver.read_header_text("forge")
        right_reader = getattr(self.driver, "read_right_title_text", None)
        right_title = str(right_reader("forge") or "") if callable(right_reader) else None
        popup_reader = getattr(self.driver, "read_popup_guard_text", None)
        popup_txt = str(popup_reader("forge") or "") if callable(popup_reader) else ""
        ok, missing = verify_forge_page_header(
            hdr,
            right_title,
            expected_hunt=expected_hunt,
            popup_text=popup_txt,
        )
        if not ok:
            raise CraftSafetyError(
                "PAGE_GUARD_FAILED",
                (
                    f"钢铁工坊在页守卫失败（缺关键词/命中拦截 {missing}，"
                    f"顶栏={hdr!r}, 右侧标题={right_title!r}），疑似 18:00 跨日切大厅/弹窗或错页，立即熔断。"
                ),
                {
                    "missing": missing,
                    "header_text": hdr,
                    "right_title_text": right_title,
                    "popup_text": popup_txt,
                    "expected_hunt": expected_hunt,
                },
            )

    def _read_card_with_confidence(self, mode: str) -> tuple[str, float | None]:
        assert self.driver is not None
        if mode == "forge":
            fn = getattr(self.driver, "read_forge_result_card_with_confidence", None)
            if callable(fn):
                txt, conf = fn()
                return str(txt or ""), conf
            return str(self.driver.read_forge_result_card_text() or ""), None
        fn = getattr(self.driver, "read_conversion_result_with_confidence", None)
        if callable(fn):
            txt, conf = fn()
            return str(txt or ""), conf
        return str(self.driver.read_conversion_result_text() or ""), None

    def _ensure_forge_slot_and_count(self, *, batch_count: int, batch_index: int) -> dict[str, Any]:
        """Origin 8.8 部位选中幂等修复 + [ 1 (1187,496) | 10 (1239,496) ] 白底亮像素幂等切换与回读校验。"""
        assert self.driver is not None
        target_state = "10" if int(batch_count) == 10 else "1"
        toggle_reader = getattr(self.driver, "read_forge_count_toggle_crops", None)
        if not callable(toggle_reader):
            count_xy = FORGE_COORDS["craft_count_10_btn"] if target_state == "10" else FORGE_COORDS["craft_count_1_btn"]
            self.driver.tap(count_xy, wait_s=0.15, label=f"forge_count_{target_state}:b{batch_index}")
            self.driver.refresh_frame()
            return {"state": target_state, "idempotent_skip": False, "slot_reselected": False}

        slot_reselected = False
        c1, c10 = toggle_reader()
        probe = detect_craft_count_toggle_state(c1, c10)
        if probe["state"] == "unknown":
            # P1-3：部位未选中时右侧制作次数切换区与材料区均不显示 -> 幂等重选目标部位
            self.driver.tap(
                FORGE_COORDS["slot_tabs"][self.plan["slot"]],
                wait_s=0.25,
                label=f"slot_reselect:{self.plan['slot']}:b{batch_index}",
            )
            self.driver.refresh_frame()
            slot_reselected = True
            c1, c10 = toggle_reader()
            probe = detect_craft_count_toggle_state(c1, c10)

        if probe["state"] == target_state:
            return {**probe, "idempotent_skip": True, "slot_reselected": slot_reselected}

        count_xy = FORGE_COORDS["craft_count_10_btn"] if target_state == "10" else FORGE_COORDS["craft_count_1_btn"]
        self.driver.tap(count_xy, wait_s=0.15, label=f"forge_count_{target_state}:b{batch_index}")
        last_probe = dict(probe)

        def _is_target_count() -> bool:
            nonlocal last_probe
            rc1, rc10 = toggle_reader()
            last_probe = detect_craft_count_toggle_state(rc1, rc10)
            return last_probe["state"] == target_state

        ok = fd.wait_until(
            _is_target_count,
            timeout=self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if not ok:
            raise CraftSafetyError(
                "COUNT_TOGGLE_FAILED",
                f"制作次数切换至 {target_state} 失败（实测状态={last_probe['state']}, probe={last_probe}），Fail-Closed 熔断不盲点。",
                {"target_state": target_state, "probe": last_probe, "batch_index": batch_index},
            )
        return {**last_probe, "idempotent_skip": False, "slot_reselected": slot_reselected}

    def _confirm_forge_popup_and_submit(
        self,
        *,
        batch_count: int,
        batch_index: int,
        eff_mat_cost: int,
        eff_gold_cost: int,
    ) -> None:
        """点击底部绿色「制作 (1167,670)」后轮询校验 8.8 二次确认弹窗，通过才点「制作 (780,532)」。"""
        assert self.driver is not None
        self.driver.tap(
            FORGE_COORDS["craft_btn"],
            wait_s=0.25,
            label=f"forge_craft_{batch_count}:b{batch_index}",
        )
        popup_reader = getattr(self.driver, "read_forge_confirm_popup_text", None)
        title_reader = getattr(self.driver, "read_forge_result_title_text", None)
        if not callable(popup_reader):
            return

        last_chk: dict[str, Any] = {"ok": False, "reasons": ["尚未读到二次确认弹窗"], "forbidden_hits": [], "raw_text": ""}
        aborted_forbidden = False
        direct_to_result = False

        def _poll_confirm_popup() -> bool:
            nonlocal last_chk, aborted_forbidden, direct_to_result
            txt = str(popup_reader() or "")
            chk = verify_forge_confirm_popup(
                txt,
                batch_count=batch_count,
                expected_mat_cost=eff_mat_cost,
                expected_gold_cost=eff_gold_cost,
            )
            last_chk = chk
            if chk["forbidden_hits"]:
                aborted_forbidden = True
                return True
            if chk["ok"]:
                return True
            # 单敲(1x)如客户端未弹二次确认而直接进入「制作完毕」，允许直接进入结果页校验
            if batch_count == 1 and callable(title_reader):
                t_ok, _ = verify_forge_result_page_title(str(title_reader() or ""))
                if t_ok:
                    direct_to_result = True
                    return True
            return False

        fd.wait_until(
            _poll_confirm_popup,
            timeout=self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if direct_to_result and not aborted_forbidden:
            return
        if aborted_forbidden or not last_chk["ok"]:
            self.driver.tap(
                FORGE_COORDS["confirm_popup_cancel_btn"],
                wait_s=0.25,
                label=f"forge_popup_cancel:b{batch_index}",
            )
            raise CraftSafetyError(
                "FORGE_CONFIRM_POPUP_FAILED",
                f"钢铁工坊二次确认弹窗校验失败（{'; '.join(last_chk.get('reasons') or ['超时未匹配'])}），已点击取消并熔断。",
                last_chk,
            )

        self.driver.tap(
            FORGE_COORDS["confirm_popup_craft_btn"],
            wait_s=0.25,
            label=f"forge_confirm_{batch_count}:b{batch_index}",
        )

    def _wait_for_forge_result_page(self, *, batch_index: int) -> None:
        """轮询等待 8.8「制作完毕 (640,114)」结果页到达（替代固定 sleep 盲等）。"""
        assert self.driver is not None
        title_reader = getattr(self.driver, "read_forge_result_title_text", None)
        if not callable(title_reader):
            self.driver.refresh_frame()
            return

        last_title = ""
        last_missing: list[str] = ["制作完毕"]

        def _is_result_ready() -> bool:
            nonlocal last_title, last_missing
            last_title = str(title_reader() or "")
            ok, missing = verify_forge_result_page_title(last_title)
            last_missing = missing
            return ok

        ok = fd.wait_until(
            _is_result_ready,
            timeout=max(self.poll_timeout_s, 12.0) if self.max_verify_polls is None else self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if not ok:
            raise CraftSafetyError(
                "RESULT_PAGE_TIMEOUT",
                f"等待 8.8「制作完毕」结果页超时（缺关键词 {last_missing}，实读={last_title!r}），Fail-Closed 熔断不盲点。",
                {"batch_index": batch_index, "missing": last_missing, "title_text": last_title},
            )

    def _safe_close_forge_result_page(self, *, batch_index: int) -> None:
        """关闭「制作完毕」结果页前对「确认 (484,654)」区做白名单 OCR 校验（必含「确认」且零禁词）。"""
        assert self.driver is not None
        btn_reader = getattr(self.driver, "read_forge_result_confirm_btn_text", None)
        if callable(btn_reader):
            btn_txt = str(btn_reader() or "")
            chk = verify_forge_result_confirm_btn(btn_txt)
            if not chk["ok"]:
                raise CraftSafetyError(
                    "RESULT_CONFIRM_GUARD_FAILED",
                    f"结果页关闭按钮白名单校验失败（{'; '.join(chk['reasons'])}），严禁盲点，立即熔断。",
                    {**chk, "batch_index": batch_index},
                )
        self.driver.tap(
            FORGE_COORDS["result_confirm_btn"],
            wait_s=0.35,
            label=f"forge_close_b{batch_index}",
        )

    def _run_forge_execute(self) -> dict[str, Any]:
        assert self.driver is not None
        self.driver.verify_environment()
        self._check_forge_page_guard()

        # 切换到目标讨伐与正六边形目标部位
        self.driver.tap(FORGE_COORDS["hunt_tabs"][self.plan["hunt"]], wait_s=0.25, label=f"hunt:{self.plan['hunt']}")
        self.driver.tap(FORGE_COORDS["slot_tabs"][self.plan["slot"]], wait_s=0.25, label=f"slot:{self.plan['slot']}")

        unit_mat_default = int(self.plan["unit_mat_cost"])
        unit_gold_default = int(self.plan["unit_gold_cost"])

        for batch in self.plan["batches"]:
            self._check_forge_page_guard(expected_hunt=self.plan["hunt"])

            # Origin 8.8：部位幂等检测 + [ 1 | 10 ] 白底亮像素幂等切换与回读校验
            toggle_info = self._ensure_forge_slot_and_count(
                batch_count=batch["count"],
                batch_index=batch["batch_index"],
            )

            gold_raw = self.driver.read_gold_text("forge")
            mat_raw = self.driver.read_forge_mat_text()
            gold_val = parse_resource_amount(gold_raw)
            mat_val, mat_cost_ocr = parse_resource_ratio(mat_raw)
            if gold_val is None or mat_val is None:
                raise CraftSafetyError(
                    "RESOURCE_READ_FAILED",
                    f"无法解析金币或讨伐材料余额（gold={gold_raw!r}, mat={mat_raw!r}），Fail-Closed 熔断。",
                    {"gold_raw": gold_raw, "mat_raw": mat_raw},
                )

            gold_cost_reader = getattr(self.driver, "read_forge_gold_cost_text", None)
            gold_cost_raw = str(gold_cost_reader() or "") if callable(gold_cost_reader) else ""
            gold_cost_ocr = parse_resource_amount(gold_cost_raw) if gold_cost_raw else None

            # P0-1：严格校核实屏材料分母与金币量级，彻底废除静默 x10 放缩
            eff_mat_cost, eff_gold_cost = validate_and_resolve_batch_cost(
                batch_count=batch["count"],
                default_unit_mat=unit_mat_default,
                default_unit_gold=unit_gold_default,
                ocr_mat_cost=mat_cost_ocr,
                ocr_gold_cost=gold_cost_ocr,
                require_mat_denominator=True,
            )

            snap = {
                "batch_index": batch["batch_index"],
                "gold": gold_val,
                "mat": mat_val,
                "est_gold_cost": batch["est_gold_cost"],
                "est_mat_cost": batch["est_mat_cost"],
                "effective_gold_cost": eff_gold_cost,
                "effective_mat_cost": eff_mat_cost,
                "ocr_gold_cost": gold_cost_ocr,
                "ocr_mat_cost": mat_cost_ocr,
                "toggle_state": toggle_info.get("state"),
                "toggle_idempotent_skip": bool(toggle_info.get("idempotent_skip")),
                "slot_reselected": bool(toggle_info.get("slot_reselected")),
            }
            self.resource_snapshots.append(snap)

            if gold_val < self.plan["min_gold_reserve"] or (gold_val - eff_gold_cost) < self.plan["min_gold_reserve"]:
                self.stop_reason = "GOLD_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break
            if mat_val < self.plan["min_mat_reserve"] or (mat_val - eff_mat_cost) < self.plan["min_mat_reserve"]:
                self.stop_reason = "MAT_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break

            # P0-2：点底部绿色「制作 (1167,670)」-> 校验二次确认弹窗 -> 点「制作 (780,532)」-> 轮询等待「制作完毕 (640,114)」
            self._confirm_forge_popup_and_submit(
                batch_count=batch["count"],
                batch_index=batch["batch_index"],
                eff_mat_cost=eff_mat_cost,
                eff_gold_cost=eff_gold_cost,
            )
            self.batches_executed += 1
            self._wait_for_forge_result_page(batch_index=batch["batch_index"])

            # P0-2：按 8.8「制作完毕」4+4+2 网格解析全部成品（绝不盲点旧猜测锁坐标）
            batch_records: list[dict[str, Any]] = []
            grid_reader = getattr(self.driver, "read_forge_grid_cards", None)
            if callable(grid_reader):
                try:
                    grid_cards = list(grid_reader(batch["count"], slot=self.plan["slot"]) or [])
                except TypeError:
                    grid_cards = list(grid_reader(batch["count"]) or [])
                for slot_idx, item in enumerate(grid_cards[: batch["count"]]):
                    if isinstance(item, dict):
                        rec = self._evaluate_and_record_grid_card(
                            item,
                            batch_index=batch["batch_index"],
                            slot_index=slot_idx,
                            default_slot=self.plan["slot"],
                            hunt=self.plan["hunt"],
                        )
                    else:
                        rec = self._evaluate_and_record_piece(
                            str(item or ""),
                            batch_index=batch["batch_index"],
                            slot_index=slot_idx,
                            default_slot=self.plan["slot"],
                        )
                    batch_records.append(rec)
                # P1-NEW-1：若网格返回卡片数不足 batch["count"]，对缺失槽位补写 Fail-Closed 强保留占位并告警
                if len(grid_cards) < batch["count"]:
                    self.warnings.append(
                        f"forge_b{batch['batch_index']}: 8.8 网格卡返回数量不足（预期 {batch['count']}，实得 {len(grid_cards)}），"
                        f"已对缺失槽位 {len(grid_cards)}..{batch['count'] - 1} 补写 Fail-Closed 强保留占位记录。"
                    )
                    for missing_idx in range(len(grid_cards), batch["count"]):
                        rec_missing = self._evaluate_and_record_grid_card(
                            {
                                "source": "grid_88",
                                "slot_index": missing_idx,
                                "rank": "Unknown",
                                "official_es": None,
                                "main": {"type": "Unknown", "value": 0},
                                "substats": [],
                                "set": "",
                                "ocr_confidence": 0.0,
                                "icon_anomalies": [f"missing_grid_card:slot_{missing_idx}"],
                            },
                            batch_index=batch["batch_index"],
                            slot_index=missing_idx,
                            default_slot=self.plan["slot"],
                            hunt=self.plan["hunt"],
                        )
                        batch_records.append(rec_missing)
            else:
                for slot_idx in range(batch["count"]):
                    card_txt, card_conf = self._read_card_with_confidence("forge")
                    rec = self._evaluate_and_record_piece(
                        card_txt,
                        batch_index=batch["batch_index"],
                        slot_index=slot_idx,
                        default_slot=self.plan["slot"],
                        ocr_confidence=card_conf,
                    )
                    batch_records.append(rec)

            # P0-2：永久严禁点整理/重新制作/出售/萃取，仅白名单校验「确认 (484,654)」后关闭结果页
            self._safe_close_forge_result_page(batch_index=batch["batch_index"])
            self._emit_progress({
                "event": "batch_completed",
                "batch_index": batch["batch_index"],
                "crafted": len(batch_records),
                "needs_lock": sum(1 for r in batch_records if r.get("needs_lock")),
                "good_locked": sum(1 for r in batch_records if r["locked_confirmed"]),
                "watchlist": sum(1 for r in batch_records if r["tier"] == "watchlist"),
                "fail_closed_locked": sum(1 for r in batch_records if r["tier"] == "fail_closed_locked"),
                "junk_audit_only": sum(1 for r in batch_records if r["tier"] == "junk"),
            })

        status = "stopped_reserve" if self.stop_reason else "completed"
        return self._build_report(status)

    def _check_conversion_page_guard(self) -> None:
        assert self.driver is not None
        self.driver.refresh_frame()
        hdr = self.driver.read_header_text("conversion")
        right_reader = getattr(self.driver, "read_right_title_text", None)
        right_title = str(right_reader("conversion") or "") if callable(right_reader) else None
        popup_reader = getattr(self.driver, "read_popup_guard_text", None)
        popup_txt = str(popup_reader("conversion") or "") if callable(popup_reader) else ""
        ok, missing = verify_conversion_page_header(hdr, right_title, popup_text=popup_txt)
        if not ok:
            raise CraftSafetyError(
                "PAGE_GUARD_FAILED",
                f"炼金术师之塔在页守卫失败（缺关键词/命中拦截 {missing}，顶栏={hdr!r}, 右侧标题={right_title!r}），立即熔断。",
                {"missing": missing, "header_text": hdr, "right_title_text": right_title, "popup_text": popup_txt},
            )

    def _run_conversion_execute(self) -> dict[str, Any]:
        assert self.driver is not None
        self.driver.verify_environment()

        for idx in range(1, self.plan["max_count"] + 1):
            self._check_conversion_page_guard()

            gem_raw = self.driver.read_conversion_gem_text()
            gem_val = parse_resource_amount(gem_raw, prefer_ratio_left=True)
            gold_raw = self.driver.read_gold_text("conversion")
            gold_val = parse_resource_amount(gold_raw)
            if gem_val is None or gold_val is None:
                raise CraftSafetyError(
                    "RESOURCE_READ_FAILED",
                    f"无法解析炼金塔转换石或金币余额（gem={gem_raw!r}, gold={gold_raw!r}），Fail-Closed 熔断。",
                    {"gem_raw": gem_raw, "gold_raw": gold_raw},
                )
            snap = {
                "batch_index": idx,
                "gem": gem_val,
                "gold": gold_val,
                "min_gem_reserve": self.plan["min_gem_reserve"],
            }
            self.resource_snapshots.append(snap)

            if (gem_val - 1) < self.plan["min_gem_reserve"]:
                self.stop_reason = "GEM_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break
            if (gold_val - CONVERSION_GOLD_COST) < self.plan["min_gold_reserve"]:
                self.stop_reason = "GOLD_RESERVE_REACHED"
                self._emit_progress({"event": "stopped_reserve", "reason": self.stop_reason, **snap})
                break

            # 全量 5 项 OCR 校验（套装 + 部位 + 主属 + 传说品质满格 + 零禁词）
            preview_txt = self.driver.read_conversion_preview_text()
            check = verify_conversion_preview(
                preview_txt,
                expected_set=self.plan["set"],
                expected_slot=self.plan["slot"],
                expected_main=self.plan["main"],
            )
            if not check["ok"]:
                self.driver.tap(CONVERSION_COORDS["cancel_btn"], wait_s=0.25, label="conversion_guard_cancel")
                raise CraftSafetyError(
                    "CONVERSION_GUARD_FAILED",
                    f"炼金塔炼制前 5 项全量校验失败（{'; '.join(check['reasons'])}），已点击取消并熔断。",
                    check,
                )

            self.driver.tap(CONVERSION_COORDS["craft_btn"], wait_s=0.3, label=f"conversion_craft:{idx}")
            self.driver.refresh_frame()
            popup_reader = getattr(self.driver, "read_conversion_confirm_popup_text", None)
            popup_txt = str(popup_reader() or "") if callable(popup_reader) else ""
            popup_chk = verify_conversion_confirm_popup(popup_txt)
            if not popup_chk["ok"]:
                self.driver.tap(CONVERSION_COORDS["cancel_btn"], wait_s=0.25, label=f"conversion_popup_cancel:{idx}")
                raise CraftSafetyError(
                    "CONVERSION_CONFIRM_POPUP_FAILED",
                    f"炼金塔确认弹窗校验失败（{'; '.join(popup_chk['reasons'])}），已点击取消并熔断。",
                    popup_chk,
                )
            self.driver.tap(CONVERSION_COORDS["confirm_btn"], wait_s=0.5, label=f"conversion_confirm:{idx}")
            self.batches_executed += 1

            self.driver.refresh_frame()
            result_txt, result_conf = self._read_card_with_confidence("conversion")
            rec = self._evaluate_and_record_piece(
                result_txt,
                batch_index=idx,
                slot_index=0,
                default_slot=self.plan["slot"],
                default_set=self.plan["set"],
                ocr_confidence=result_conf,
            )
            self.driver.tap(CONVERSION_COORDS["result_confirm_btn"], wait_s=0.3, label=f"conversion_close:{idx}")
            self._emit_progress({
                "event": "conversion_completed",
                "batch_index": idx,
                "item_id": rec["id"],
                "es": rec["es"],
                "spd": rec["spd"],
                "verdict": rec["verdict"],
                "locked_confirmed": rec["locked_confirmed"],
                "disposition": rec["disposition"],
            })

        status = "stopped_reserve" if self.stop_reason else "completed"
        return self._build_report(status)

    def run(self) -> dict[str, Any]:
        if self.dry_run:
            self._emit_progress({"event": "dry_run_plan", "craft_mode": self.mode, "plan": self.plan})
            report = self._build_report("dry_run_ok")
            self._persist_audit(report)
            return report

        if self.driver is None:
            raise CraftSafetyError("DRIVER_MISSING", "执行模式(--execute)缺少可用 CraftDriver 实例。")

        try:
            report = self._run_forge_execute() if self.mode == "forge" else self._run_conversion_execute()
        except CraftSafetyError as exc:
            err_obj = {"code": exc.code, "message": exc.message, "details": exc.details}
            self._emit_progress({"event": "aborted", "craft_mode": self.mode, "error": err_obj})
            report = self._build_report("aborted", error=err_obj)
            self._persist_audit(report)
            raise

        self._persist_audit(report)
        return report


def format_craft_summary(report: dict[str, Any]) -> str:
    """格式化全简体中文敲铁/炼金审计摘要与明细表。"""
    plan = report.get("plan") or {}
    cmode = report.get("craft_mode")
    title = "钢铁工坊敲铁报告" if cmode == "forge" else "炼金术师之塔定向炼制报告"
    lines = [
        f"=== {title} [{str(report.get('execution_mode', '')).upper()}] ===",
        (
            f"状态: {report.get('status')} | 停机原因: {report.get('stop_reason') or '正常完成'} | "
            f"规则: v{report.get('rule_version', ge.RULE_VERSION)} | 账号阶段: {report.get('account_stage')} | "
            f"自动上锁好胚: {report.get('auto_lock_good')} | 废胚自动删装: 禁用(严格仅审计)"
        ),
    ]
    if cmode == "forge":
        lines.append(
            f"计划: {plan.get('hunt_zh')} · {plan.get('slot_zh')} | 上限 {plan.get('max_crafts')} 次"
            f"({'10连优先' if plan.get('batch_10') else '单敲'}) | "
            f"预估消耗: {plan.get('mat_zh')} {plan.get('est_total_mat_cost'):,} / 金币 {plan.get('est_total_gold_cost'):,} | "
            f"预留底线: 金币>={plan.get('min_gold_reserve'):,} & 材料>={plan.get('min_mat_reserve'):,}"
        )
    else:
        lines.append(
            f"计划: {plan.get('set_zh')} · {plan.get('slot_zh')} · 主属性 {plan.get('main_zh')} | "
            f"上限 {plan.get('max_count')} 次 | 预估消耗: 转换石 {plan.get('est_total_gem_cost')} / "
            f"根源 {plan.get('est_total_core_cost')} / 金币 {plan.get('est_total_gold_cost'):,} | "
            f"转换石预留>={plan.get('min_gem_reserve')}"
        )

    lines.append(
        f"产出统计: 执行批次={report.get('batches_executed', 0)} | 成品={report.get('crafted_count', 0)} | "
        f"绿灯/赌速/I8={report.get('locked_good_count', 0)} | 黄灯/稀缺强保留={report.get('watchlist_count', 0)} | "
        f"OCR异常强保留={report.get('fail_closed_locked_count', 0)} | "
        f"待上锁清单={report.get('needs_lock_count', 0)} | "
        f"已确认上锁={report.get('total_locked_count', 0)} | "
        f"明确低分无速废胚(仅审计)={report.get('junk_audit_count', 0)}"
    )
    if cmode == "forge":
        lines.append(
            f"后续上锁与清包指引：Origin 8.8 10 连「制作完毕」结果页不支持单格弹窗上锁，严禁盲点；"
            f"请按顺序执行 `{report.get('followup_workflow') or FORGE_FOLLOWUP_WORKFLOW}` 完成好胚/I8边界件加锁后再清包。"
        )
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code')}] {err.get('message')}")

    if report.get("crafted_items"):
        lines.extend([
            "",
            "| 编号 | 套装·部位 | 品质 | 主属性 | 副属性 | ES/速 | 评估结论 | 处置 |",
            "| :--- | :--- | :---: | :--- | :--- | :---: | :--- | :---: |",
        ])
        for it in report["crafted_items"]:
            subs = " / ".join(f"{ge.STAT_ZH.get(s['type'], s['type'])} {s['value']}" for s in it.get("substats", ()))
            m_obj = it.get("main") or {}
            main_s = f"{it.get('main_zh', m_obj.get('type', ''))} {m_obj.get('value', '')}"
            lines.append(
                f"| {it['id']} | {it['set_zh']}·{it['gear_zh']} | {it['rank_zh']} | {main_s} | "
                f"{subs} | {it['es']}/{it['spd']} | {it['verdict']} | {it['disposition']} |"
            )

    if report.get("execution_mode") == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式（0 点击），已输出完整消耗估算与预留底线校验；加 --execute 才操作实机。")
    return "\n".join(lines)


def write_craft_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    """落盘结构化 craft_audit.json 与同步 Markdown 摘要。"""
    abs_json = _atomic_write_json(json_path, report)
    if not md_path:
        stem, ext = os.path.splitext(abs_json)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{abs_json}.md"
    abs_md = os.path.abspath(md_path)
    mdir = os.path.dirname(abs_md)
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(abs_md, "w", encoding="utf-8") as fh:
        fh.write(format_craft_summary(report) + "\n")
    return abs_json, abs_md


def register_craft_subparser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 craft 子命令解析器（钢铁工坊敲铁 + 炼金塔定向炼制）。"""
    p = sub.add_parser(
        "craft",
        help="钢铁工坊 10 连敲铁(--mode forge) 与 炼金塔定向炼制(--mode conversion) 状态机（默认 --dry-run，禁删废胚）",
    )
    p.add_argument("--mode", choices=["forge", "conversion"], default="forge", help="制作模式：forge(敲铁) / conversion(炼金)")
    # Forge options
    p.add_argument("--hunt", default="wyvern", help="讨伐类别: wyvern|golem|banshee|azimanak|caides")
    p.add_argument("--slot", default="weapon", help="装备部位: weapon|helmet|armor|necklace|ring|boots")
    p.add_argument("--batch-10", dest="batch_10", action="store_true", default=True, help="优先 10 连敲铁（默认开启）")
    p.add_argument("--no-batch-10", dest="batch_10", action="store_false", help="关闭 10 连改为逐次单敲")
    p.add_argument("--max-crafts", dest="max_crafts", type=int, default=DEFAULT_MAX_CRAFTS, help="敲铁硬上限（默认 10）")
    p.add_argument("--min-gold-reserve", dest="min_gold_reserve", type=int, default=DEFAULT_MIN_GOLD_RESERVE, help="金币预留底线（默认 50,000,000）")
    p.add_argument("--min-mat-reserve", dest="min_mat_reserve", type=int, default=DEFAULT_MIN_MAT_RESERVE, help="讨伐材料预留底线（默认 2000）")
    p.add_argument("--auto-lock-good", dest="auto_lock_good", action="store_true", default=True, help="绿灯/赌速胚自动点击上锁并回读确认（默认开启）")
    p.add_argument("--no-auto-lock-good", dest="auto_lock_good", action="store_false", help="关闭优质胚自动上锁")
    # Conversion options
    p.add_argument("--set", dest="set_name", default="", help="炼金目标套装名（中英文均可，如 SpeedSet/速度套）")
    p.add_argument("--main", dest="main_stat", default="", help="炼金目标主属性（如 Speed/速度/暴击伤害%%/生命%%）")
    p.add_argument("--max-count", dest="max_count", type=int, default=DEFAULT_CONVERSION_MAX_COUNT, help="炼金上限次数（默认 1）")
    p.add_argument("--min-gem-reserve", dest="min_gem_reserve", type=int, default=DEFAULT_MIN_GEM_RESERVE, help="转换根源/转换石预留底线（默认 2）")
    # Shared options
    p.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="mid_late", help="gear_eval 账号阶段（默认 mid_late）")
    p.add_argument("--export", default="", help="可选 Fribbels 导出 JSON（用于推导真实账号画像）")
    p.add_argument("--audit-log", dest="audit_log", default="", help="审计 JSON 输出路径（默认 <out-dir>/craft_audit.json）")
    p.add_argument("--progress-jsonl", dest="progress_jsonl", default="", help="逐批实时进度 JSONL 输出路径")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--rules"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", dest="dry_run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", dest="json_out", action="store_true")
    return p


def run_craft_cli(args: Any) -> int:
    """e7_cli.py craft 子命令主入口（默认 --dry-run 严格 0 点击，显式 --execute 才实机执行）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    progress_jsonl = str(getattr(args, "progress_jsonl", "") or "").strip()
    driver: CraftDriver | None = None

    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        export_path = str(getattr(args, "export", "") or "").strip()
        profile: ge.AccountProfile | None = None
        if export_path and os.path.isfile(export_path):
            with open(export_path, encoding="utf-8") as fh:
                raw_exp = json.load(fh)
            exp_items = raw_exp.get("items", raw_exp) if isinstance(raw_exp, dict) else raw_exp
            if isinstance(exp_items, list) and exp_items:
                profile = ge.AccountProfile.from_items(exp_items, rules=rules)

        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbCraftDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )

        sm = CraftStateMachine(
            mode=str(getattr(args, "mode", "forge") or "forge"),
            driver=driver,
            dry_run=dry_run,
            hunt=str(getattr(args, "hunt", "wyvern") or "wyvern"),
            slot=str(getattr(args, "slot", "weapon") or "weapon"),
            batch_10=bool(getattr(args, "batch_10", True)),
            max_crafts=getattr(args, "max_crafts", DEFAULT_MAX_CRAFTS),
            min_gold_reserve=getattr(args, "min_gold_reserve", DEFAULT_MIN_GOLD_RESERVE),
            min_mat_reserve=getattr(args, "min_mat_reserve", DEFAULT_MIN_MAT_RESERVE),
            auto_lock_good=bool(getattr(args, "auto_lock_good", True)),
            set_name=str(getattr(args, "set_name", "") or ""),
            main_stat=str(getattr(args, "main_stat", "") or ""),
            max_count=getattr(args, "max_count", DEFAULT_CONVERSION_MAX_COUNT),
            min_gem_reserve=getattr(args, "min_gem_reserve", DEFAULT_MIN_GEM_RESERVE),
            stage=str(getattr(args, "stage", "mid_late") or "mid_late"),
            profile=profile,
            rules=rules,
            out_dir=out_dir,
            audit_log=audit_log,
            progress_jsonl=progress_jsonl,
        )
        report = sm.run()
    except (CraftSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_craft_summary(report))
    return 0


def _build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》钢铁工坊敲铁与炼金塔定向炼制独立 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_craft_subparser(sub)
    return parser


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("craft", "-h", "--help"):
        argv = ["craft", *argv]
    sys.exit(run_craft_cli(_build_standalone_parser().parse_args(argv)))
