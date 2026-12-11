#!/usr/bin/env python3
"""《第七史诗》1280x720 背包按 ID 自动上锁 / 安全解锁确定性状态机（服务 I8 边界保护，Fail-Closed）。

核心能力与安全门禁：
1. 输入来源：支持 --ids、--ids-file 或 --export + --auto-i8（调用 gear_eval.evaluate_batch 自动筛出
   I8 四类必锁未锁边界件：紫+0 绿灯、大后期紫武/头 3 速、稀缺容差边缘、未知新套）。
2. 定位与五元组核验：复用 e7_fast_driver + bag_finder 内置筛选坐标与 order_substats 最小副属性排序，
   并在筛选弹窗内对「隐藏已配戴装备 / 隐藏Max强化装备」复选框做像素幂等检测防多件反选；
   点击卡片后对右侧详情卡执行「部位 + 套装 + 主属性 + 全部副属性(4/4 或紫+0 3/3) + 强化等级」五元组精确核验，
   任一项失配立即跳过，绝不误操作。
3. 三态锁像素守卫与回读确认：通过右侧详情卡锁图标 BGR 像素分布区分 Origin 8.8 locked(实心亮白填充) /
   unlocked(深暗底细灰开锁) / unknown(纯黑/纯灰/过曝/遮挡/歧义)三态；
   unknown 态严格 Fail-Closed 熔断不盲点；点击锁按钮后轮询像素回读确认状态翻转。
4. 默认 --dry-run 严格 0 点击；--unlock 必须额外携带 --confirm-unlock 双重确认；
   支持原子 --checkpoint 断点续跑、实时 on_progress 回调与每件 JSONL 审计日志。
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
from typing import Any, Callable, Iterable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import bag_finder as bf
import batch_selector as bs
import e7_fast_driver as fd
import equip_runner as er
import gear_eval as ge

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

LOCK_SCHEMA_VERSION: str = "1.0"
EXPECTED_RESOLUTION: tuple[int, int] = fd.EXPECTED_RESOLUTION

# I8 四类必锁未锁边界件元数据（对齐 verify_invariants.py 原生 UI 结构限制四类）
I8_BOUNDARY_CATEGORIES: dict[str, dict[str, str]] = {
    "heroic_green_overlap": {
        "label_zh": "紫+0 绿灯边界件",
        "reason": "紫装 +0 绿灯线(21/22/23)低于原生单一分数滑块(24/24/26)，清包前须手动加锁保护",
    },
    "endgame_heroic_wh_3spd": {
        "label_zh": "大后期紫武/头 3 速赌速胚",
        "reason": "Track B 紫武/头 3 速赌速线低于 endgame 原生 heroic_spd=4，清包前须加锁保护",
    },
    "epic_scarce_tol_edge": {
        "label_zh": "稀缺套 +0 容差边缘件",
        "reason": "稀缺套享有 1.0 ES 容差保护但原生 UI 无套装过滤，清包前须加锁保护",
    },
    "unknown_future_set": {
        "label_zh": "未知新套装保护件",
        "reason": "未知新套装绝不误杀但原生 UI 缺乏排除项，清包前须加锁保护",
    },
}

# 1280x720 国际服简体中文 Origin 8.8 实屏校准背包上锁/解锁坐标（复用 bag_finder 筛选与 4x4 详细网格）
LOCK_COORDS: dict[str, Any] = {
    "filter_btn": bf.FILTER_COORDS["filter_btn"],
    "view": dict(bf.FILTER_COORDS["view"]),
    "set_btn": bf.FILTER_COORDS["set_btn"],
    "main_stat_btn": bf.FILTER_COORDS["main_stat_btn"],
    "substat_btn": bf.FILTER_COORDS["substat_btn"],
    "hide_equipped": bf.FILTER_COORDS["hide_equipped"],
    "hide_max": bf.FILTER_COORDS["hide_max"],
    # Origin 8.8 实屏校准复选框方框中心与 16x16 幂等像素检测 ROI
    "hide_equipped_box": (308, 624),
    "hide_equipped_box_roi": (300, 616, 316, 632),
    "hide_max_box": (308, 670),
    "hide_max_box_roi": (300, 662, 316, 678),
    # 筛选弹窗开合幂等 OCR 守卫 ROI（含「显示内容」即表示筛选主弹窗已展开）
    "filter_popup_guard_roi": (250, 140, 680, 260),
    # Origin 8.8 实屏校准背包右侧装备详情卡与锁图标（left_card_roi 保留作兼容别名，均指向右侧详情卡）
    "card_roi": (840, 120, 1270, 680),
    "left_card_roi": (840, 120, 1270, 680),
    "card_tight_roi": fd.RIGHT_CARD_TIGHT_ROI,
    "grid_roi": (120, 140, 820, 680),
    "lock_btn": (1192, 182),
    "lock_icon_roi": (1170, 165, 1215, 200),
    "grid_swipe_down": (445, 580, 445, 220, 350),
    # Origin 8.8 1280x720 背包顶部 7 个部位页签中心（omniparser-v2 实屏标定，约 79px 间距）
    "slot_tabs": {
        "All": (181, 118),
        "Weapon": (260, 116),
        "Helmet": (339, 118),
        "Armor": (421, 116),
        "Necklace": (499, 116),
        "Ring": (577, 120),
        "Boots": (655, 117),
    },
}

_SET_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "SpeedSet": ("速度套装", "速度套"),
    "CriticalSet": ("暴击套装", "暴击套"),
    "HitSet": ("命中套装", "命中套"),
    "AttackSet": ("攻击套装", "攻击套"),
    "HealthSet": ("生命值套装", "生命套装", "生命套"),
    "DefenseSet": ("防御套装", "防御套"),
    "DestructionSet": ("破灭套装", "破灭套", "毁灭套装", "毁灭套"),
    "LifestealSet": ("吸血套装", "吸血套"),
    "CounterSet": ("反击套装", "反击套"),
    "ResistSet": ("抵抗套装", "抵抗套", "抗性套装", "抗性套"),
    "ImmunitySet": ("免疫套装", "免疫套"),
    "UnitySet": ("夹攻套装", "夹攻套"),
    "RageSet": ("愤怒套装", "愤怒套"),
    "PenetrationSet": ("穿透套装", "穿透套", "贯通套装", "贯通套"),
    "RevengeSet": ("复仇套装", "复仇套"),
    "InjurySet": ("伤口套装", "伤口套", "伤痕套装", "伤痕套"),
    "ProtectionSet": ("守护套装", "守护套", "保护套装", "保护套"),
    "TorrentSet": ("激流套装", "激流套"),
    "ReversalSet": ("逆转套装", "逆转套", "逆袭套装", "逆袭套"),
    "RiposteSet": ("反制套装", "反制套", "回击套装", "回击套"),
    "FervorSet": ("全力套装", "全力套"),
    "WeakeningSet": ("弱化套装", "弱化套"),
    "WarfareSet": ("开战套装", "开战套"),
    "PursuitSet": ("追击套装", "追击套"),
}

_GEAR_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "Weapon": ("武器",),
    "Helmet": ("头盔", "头饰"),
    "Armor": ("铠甲", "盔甲", "衣服"),
    "Necklace": ("项链",),
    "Ring": ("戒指",),
    "Boots": ("鞋子", "靴子"),
}

_RANK_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "Epic": ("异界传说", "传说", "Epic"),
    "Heroic": ("英雄", "Heroic"),
    "Rare": ("稀有", "Rare"),
}

FILTER_POPUP_GUARD_KEYWORD: str = "显示内容"
_ALL_GEAR_OCR_TOKENS: tuple[str, ...] = tuple(
    tok for variants in _GEAR_OCR_VARIANTS.values() for tok in variants
)

_STAT_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "AttackPercent": ("攻击力", "攻击%"),
    "Attack": ("攻击力", "固定攻"),
    "HealthPercent": ("生命值", "生命%"),
    "Health": ("生命值", "固定血"),
    "DefensePercent": ("防御力", "防御%"),
    "Defense": ("防御力", "固定防"),
    "Speed": ("速度",),
    "CriticalHitChancePercent": ("暴击率",),
    "CriticalHitDamagePercent": ("暴击伤害",),
    "EffectivenessPercent": ("效果命中",),
    "EffectResistancePercent": ("效果抗性",),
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

_RIGHT_SIDE_SLOTS: frozenset[str] = frozenset({"Necklace", "Ring", "Boots"})
_LEFT_SIDE_SLOTS: frozenset[str] = frozenset({"Weapon", "Helmet", "Armor"})
_UNSET: Any = object()
_THOUSAND_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?:,\d{3})*(?!\d))")
_CARD_STAT_PAIR_RE = re.compile(
    r"(攻击力|攻击%|生命值|生命%|防御力|防御%|速度|暴击率|暴击伤害|效果命中|效果抗性)"
    r"(?:\s*[（(]\s*\d\s*[)）])?[\s|｜:+：]*(?<!\d)(\d+)(?!\d)(\s*[%％])?"
)


class LockSafetyError(RuntimeError):
    """装备批量上锁/解锁状态机 Fail-Closed 安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _strip_thousand_commas(text: str) -> str:
    return _THOUSAND_COMMA_RE.sub("", str(text or ""))


def _atomic_write_json(
    path: str,
    payload: dict[str, Any],
    *,
    max_retries: int = 5,
    retry_delay_s: float = 0.05,
    sleep_fn: Callable[[float], None] | None = None,
) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{abs_path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    retries = max(0, int(max_retries))
    _sleep = time.sleep if sleep_fn is None else sleep_fn
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            os.replace(tmp_path, abs_path)
            return abs_path
        except PermissionError as exc:
            last_err = exc
            if attempt < retries:
                _sleep(max(0.0, float(retry_delay_s)))
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise
    try:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    except OSError:
        pass
    assert last_err is not None
    raise last_err


def append_jsonl_record(path: str, record: dict[str, Any]) -> None:
    """实时追加单件装备审计记录至 JSONL 文件。"""
    if not path:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(abs_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def validate_unlock_confirmation(action: str, confirm_unlock: bool, dry_run: bool) -> None:
    """解锁双重确认硬拦截：执行 --unlock 时必须额外提供 --confirm-unlock。"""
    act = str(action or "lock").strip().lower()
    if act not in ("lock", "unlock"):
        raise LockSafetyError("CONFIG_ERROR", f"不支持的操作类型: {action!r}（仅支持 lock / unlock）")
    if act == "unlock" and (not dry_run) and (not confirm_unlock):
        raise LockSafetyError(
            "UNLOCK_CONFIRM_REQUIRED",
            "执行安全解锁(--unlock --execute)必须额外传 --confirm-unlock 双重确认，防误解锁极品装备。",
            {"action": act, "confirm_unlock": False, "dry_run": False},
        )


def order_substats(
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """复用 equip_runner.order_substats_for_sub1 计算最具区分度的最小副属性排序。"""
    return er.order_substats_for_sub1(item, inventory_items=inventory_items)


def select_minimal_substat(
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> str:
    """选出适合背包内置筛选器单选副能力值的最具区分度副属性键。"""
    ordered = order_substats(item, inventory_items=inventory_items)
    for sub in ordered:
        st = str(sub.get("type") or "").strip()
        if st in bf.STAT_FILTER_COORDS:
            return st
    return ""


def should_hide_max_for_target(target: dict[str, Any]) -> bool:
    """对 +0 目标（含全部 I8 边界件）启用隐藏Max强化装备(+15)，减少候选格数；非 +0 目标关闭以免误隐藏。"""
    try:
        enh = int(target.get("enhance") or 0)
    except (TypeError, ValueError):
        enh = 0
    return enh == 0


def group_lock_targets(
    targets: list[dict[str, Any]],
    *,
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按首次出现的 (gear, set) 保序分组，组内再按 (hide_max, main, minimal_substat) 聚合以最大化复用筛选态。"""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    order: list[tuple[str, str]] = []
    for item in targets:
        gear = str(item.get("gear") or item.get("slot") or "").strip()
        sn = str(item.get("set") or "").strip()
        key = (gear, sn)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(item)

    inv_list = list(inventory_items) if inventory_items is not None else None
    out: list[dict[str, Any]] = []
    for key in order:
        grp = groups[key]
        if len(grp) <= 1:
            out.extend(grp)
            continue
        sub_groups: dict[tuple[bool, str, str], list[dict[str, Any]]] = {}
        sub_order: list[tuple[bool, str, str]] = []
        for item in grp:
            gear = str(item.get("gear") or item.get("slot") or "").strip()
            main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
            main_t = str(main_obj.get("type") or item.get("main_type") or "").strip()
            use_main = main_t if (gear in _RIGHT_SIDE_SLOTS and main_t in bf.STAT_FILTER_COORDS) else ""
            use_sub = select_minimal_substat(item, inventory_items=inv_list)
            skey = (should_hide_max_for_target(item), use_main, use_sub)
            if skey not in sub_groups:
                sub_groups[skey] = []
                sub_order.append(skey)
            sub_groups[skey].append(item)
        for skey in sub_order:
            out.extend(sub_groups[skey])
    return out


def build_bag_lock_filter_plan(
    target: dict[str, Any],
    *,
    inventory_items: Iterable[dict[str, Any]] | None = None,
    hide_equipped: bool = True,
    hide_max: bool | None = None,
    reset_all: bool = True,
) -> list[dict[str, Any]]:
    """基于 bag_finder 内置筛选坐标与 order_substats 生成最小副属性定位点击计划。

    当 reset_all=True（默认）时，无论套装/主属性/副属性是否需要筛选，均先将 3 个子面板
    重置为 All，彻底避免多目标连续执行时的筛选残留或同项反选关闭。
    """
    set_key = str(target.get("set") or "").strip()
    gear = str(target.get("gear") or target.get("slot") or "").strip()
    main_obj = target.get("main") if isinstance(target.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or target.get("main_type") or "").strip()

    use_set = set_key if set_key in bf.SET_FILTER_COORDS else None
    use_main = (
        main_type
        if (gear in _RIGHT_SIDE_SLOTS and main_type in bf.STAT_FILTER_COORDS)
        else None
    )
    use_sub = select_minimal_substat(target, inventory_items=inventory_items) or None
    eff_hide_max = should_hide_max_for_target(target) if hide_max is None else bool(hide_max)

    plan: list[dict[str, Any]] = []
    if gear in LOCK_COORDS["slot_tabs"]:
        plan.append({"step": f"slot_tab:{gear}", "xy": LOCK_COORDS["slot_tabs"][gear], "wait_s": 0.35})

    if not reset_all:
        plan.extend(
            bf.build_filter_tap_plan(
                set_name=use_set,
                main_stat=use_main,
                substat=use_sub,
                view="detail",
                hide_equipped=hide_equipped,
                hide_max=eff_hide_max,
            )
        )
        return plan

    plan.append({"step": "open_filter", "xy": LOCK_COORDS["filter_btn"], "wait_s": 0.5})
    plan.append({"step": "view:detail", "xy": LOCK_COORDS["view"]["detail"], "wait_s": 0.35})

    # 先操作左侧复选框（此时右侧套装/主属/副属子面板均未展开，绝不被子面板模态层吞掉点击）
    if hide_equipped:
        plan.append({"step": "toggle_hide_equipped", "xy": LOCK_COORDS["hide_equipped_box"], "wait_s": 0.75})
    if eff_hide_max:
        plan.append({"step": "toggle_hide_max", "xy": LOCK_COORDS["hide_max_box"], "wait_s": 0.75})

    # 1. 套装子面板：打开 -> 先点 All 清空残留 -> 按需选目标套装 -> 显式再点一次按钮收起子面板（防吞下个面板点击）
    plan.append({"step": "open_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.4})
    plan.append({"step": "reset_set_all", "xy": bf.SET_FILTER_COORDS["All"], "wait_s": 0.3})
    if use_set:
        plan.append({"step": f"set:{use_set}", "xy": bf.SET_FILTER_COORDS[use_set], "wait_s": 0.35})
    plan.append({"step": "close_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.35})

    # 2. 主属性子面板：仅右三（项链/戒指/鞋子）或 All 页签可用；左三（武器/头盔/铠甲）主能力值灰态禁用，
    #    严禁点击 open_main_panel / reset_main_all，防止 (720, 384) 误点右侧排序栏「套装 (747, 399)」！
    if (gear in _RIGHT_SIDE_SLOTS) or (gear in ("", "All")):
        plan.append({"step": "open_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.4})
        plan.append({"step": "reset_main_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.3})
        if use_main:
            plan.append({"step": f"main:{use_main}", "xy": bf.STAT_FILTER_COORDS[use_main], "wait_s": 0.35})
        plan.append({"step": "close_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.35})

    # 3. 副属性子面板：打开 -> 先点 All 清空残留 -> 按需选最具区分度副属性 -> 显式收起子面板
    plan.append({"step": "open_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.4})
    plan.append({"step": "reset_sub_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.3})
    if use_sub:
        plan.append({"step": f"sub:{use_sub}", "xy": bf.STAT_FILTER_COORDS[use_sub], "wait_s": 0.35})
    plan.append({"step": "close_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.35})

    plan.append({"step": "close_filter", "xy": LOCK_COORDS["filter_btn"], "wait_s": 0.5})
    return plan


def build_bag_filter_reset_plan() -> list[dict[str, Any]]:
    """生成全批次结束收尾重置背包筛选器回 All 的点击计划（子面板配对收起，避免后续 clean-bag 残留筛选）。"""
    return [
        {"step": "reset_slot_all", "xy": LOCK_COORDS["slot_tabs"]["All"], "wait_s": 0.35},
        {"step": "reset_open_filter", "xy": LOCK_COORDS["filter_btn"], "wait_s": 0.5},
        {"step": "reset_open_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.4},
        {"step": "reset_set_all", "xy": bf.SET_FILTER_COORDS["All"], "wait_s": 0.3},
        {"step": "reset_close_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.35},
        {"step": "reset_open_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.4},
        {"step": "reset_main_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.3},
        {"step": "reset_close_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.35},
        {"step": "reset_open_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.4},
        {"step": "reset_sub_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.3},
        {"step": "reset_close_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.35},
        {"step": "reset_close_filter", "xy": LOCK_COORDS["filter_btn"], "wait_s": 0.5},
    ]


def _default_grid_cells() -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for row in bf.DETAIL_GRID["row_y"]:
        cy = int(row["main"]) + 28
        for cx in bf.DETAIL_GRID["card_x"]:
            cells.append((int(cx), cy))
    return cells


def _collect_equipped_ids(heroes: Iterable[dict[str, Any]] | None) -> set[str]:
    equipped: set[str] = set()
    for h in heroes or ():
        if not isinstance(h, dict):
            continue
        eq = h.get("equipment")
        if isinstance(eq, dict):
            for gear_item in eq.values():
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped.add(str(gear_item["id"]))
        elif isinstance(eq, list):
            for gear_item in eq:
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped.add(str(gear_item["id"]))
    return equipped


def _is_item_equipped(it: dict[str, Any], equipped_ids: set[str]) -> bool:
    if str(it.get("equippedByName") or "").strip():
        return True
    if str(it.get("ingameEquippedId") or "").strip():
        return True
    iid = str(it.get("id") or "").strip()
    return bool(iid and iid in equipped_ids)


def _classify_i8_boundary(
    it: dict[str, Any],
    ev: dict[str, Any],
    *,
    stage: str,
    profile: ge.AccountProfile,
    rules_obj: dict[str, Any],
    auto_arrange: dict[str, Any],
) -> str:
    """判定单件 Lv85+0 装备是否命中 I8 四类原生 UI 边界必锁件，未命中返回空串。"""
    if ge.is_locked(it):
        return ""
    if int(it.get("enhance", 0)) != 0:
        return ""
    if ge.effective_level(it) != 85:
        return ""
    rank = str(it.get("rank") or "").strip()
    if rank not in ("Epic", "Heroic"):
        return ""

    max_score = int(auto_arrange["max_score"])
    spd_cut = int(auto_arrange["heroic_spd"] if rank == "Heroic" else auto_arrange["epic_spd"])
    es = float(ev["es"])
    spd = int(round(float(ev["spd"])))
    if not (es < max_score and spd < spd_cut):
        return ""

    verdict = str(ev.get("verdict") or "")
    if not verdict.startswith(("🔥", "✅", "⚠️")):
        return ""

    scarcity = str(ev.get("scarcity") or "")
    if scarcity == "unknown":
        return "unknown_future_set"

    if rank == "Heroic":
        if stage == "endgame" and verdict.startswith("🔥") and it.get("gear") in ("Weapon", "Helmet") and spd == 3:
            return "endgame_heroic_wh_3spd"
        if verdict.startswith(("✅", "⚠️")):
            return "heroic_green_overlap"
        return ""

    if scarcity == "scarce":
        _, yellow = ge._track_a_thresholds(it, 85, scarcity="scarce", profile=profile, rules=rules_obj)
        scarce_tol = float(rules_obj["sets"]["scarcity_cuts"].get("scarce_yellow_tolerance", 1.0))
        low_cut = round(yellow[0] - scarce_tol, 1)
        if es >= low_cut:
            return "epic_scarce_tol_edge"

    return ""


def _normalize_target_item(
    it: dict[str, Any],
    *,
    ev: dict[str, Any] | None = None,
    i8_category: str = "",
    action: str = "lock",
) -> dict[str, Any]:
    iid = str(it.get("id") or it.get("ingameId") or "").strip()
    sn = str(it.get("set") or "").strip()
    gear = str(it.get("gear") or it.get("slot") or "").strip()
    rank = str(it.get("rank") or "").strip()
    lv = int(it.get("level") or 85)
    enh = int(it.get("enhance") or 0)
    main_raw = it.get("main") if isinstance(it.get("main"), dict) else {}
    main_type = str(main_raw.get("type") or it.get("main_type") or "").strip()
    main_val = main_raw.get("value", it.get("main_value", 0))
    subs_clean: list[dict[str, Any]] = []
    for s in it.get("substats") or ():
        if isinstance(s, dict) and str(s.get("type") or "").strip():
            subs_clean.append({
                "type": str(s["type"]).strip(),
                "value": s.get("value", 0),
                "modified": bool(s.get("modified", False)),
            })
    meta = I8_BOUNDARY_CATEGORIES.get(i8_category, {})
    return {
        "id": iid,
        "ingameId": str(it.get("ingameId") or iid),
        "gear": gear,
        "gear_zh": ge.GEAR_ZH.get(gear, gear),
        "set": sn,
        "set_zh": ge.set_display_name(sn),
        "rank": rank,
        "rank_zh": ge.RANK_ZH.get(rank, rank),
        "level": lv,
        "enhance": enh,
        "main": {"type": main_type, "value": main_val},
        "main_zh": ge.STAT_ZH.get(main_type, main_type),
        "substats": subs_clean,
        "locked_in_export": ge.is_locked(it),
        "location": "vault" if ge.is_in_storage(it) else "bag",
        "es": float(ev["es"]) if ev else ge.est_ingame_es(it),
        "gs": float(ev["gs"]) if ev else ge.calc_gs(it),
        "spd": int(ev["spd"]) if ev else int(round(ge.spd_sub(it))),
        "verdict": str(ev["verdict"]) if ev else "",
        "scarcity": str(ev["scarcity"]) if ev else "",
        "i8_category": i8_category,
        "i8_label_zh": meta.get("label_zh", ""),
        "i8_reason": meta.get("reason", ""),
        "planned_action": action,
    }


def select_i8_boundary_items(
    items: list[dict[str, Any]],
    heroes: list[dict[str, Any]] | None = None,
    *,
    stage: str = "",
    location: str = "bag",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调用 gear_eval.evaluate_batch 自动筛出 I8 四类必锁未锁边界件。"""
    if location not in ("bag", "vault", "all"):
        raise LockSafetyError("CONFIG_ERROR", f"非法位置参数: {location!r}（仅支持 bag / vault / all）")
    rules_obj = rules if rules is not None else ge.load_gear_rules()
    if stage:
        prof = ge.AccountProfile.for_stage(stage, rules=rules_obj)
        sc, sp15, ssc = ge.compute_inventory_stats(items)
        if items:
            prof.set_counts = sc
            prof.set_p15_counts = sp15
            prof.slot_set_counts = ssc
            prof.has_inventory_stats = True
    else:
        prof = ge.AccountProfile.from_items(items, rules=rules_obj)

    eff_stage = prof.stage
    auto_arrange = dict(rules_obj["account_stages"]["stages"][eff_stage]["auto_arrange"])
    equipped_ids = _collect_equipped_ids(heroes)
    evals = ge.evaluate_batch(items, profile=prof, rules=rules_obj, include_mod_potential=False)

    counts_by_cat: dict[str, int] = {k: 0 for k in I8_BOUNDARY_CATEGORIES}
    targets: list[dict[str, Any]] = []
    already_locked_count = 0

    for it, ev in zip(items, evals):
        if _is_item_equipped(it, equipped_ids):
            continue
        in_vault = ge.is_in_storage(it)
        if location == "bag" and in_vault:
            continue
        if location == "vault" and not in_vault:
            continue
        if ge.is_locked(it):
            # 统计已锁定的同边界候选项，便于汇报透明度
            clone_unlocked = dict(it)
            clone_unlocked["locked"] = False
            clone_unlocked["l"] = False
            if _classify_i8_boundary(
                clone_unlocked, ev, stage=eff_stage, profile=prof, rules_obj=rules_obj, auto_arrange=auto_arrange
            ):
                already_locked_count += 1
            continue

        cat = _classify_i8_boundary(
            it, ev, stage=eff_stage, profile=prof, rules_obj=rules_obj, auto_arrange=auto_arrange
        )
        if not cat:
            continue
        counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
        targets.append(_normalize_target_item(it, ev=ev, i8_category=cat, action="lock"))

    targets.sort(key=lambda t: (t["i8_category"], -t["spd"], -t["es"], t["id"]))
    return {
        "account_stage": eff_stage,
        "location": location,
        "auto_arrange": auto_arrange,
        "scanned_count": len(items),
        "already_locked_i8_count": already_locked_count,
        "counts_by_category": counts_by_cat,
        "targets": targets,
    }


def _load_export_json(export_path: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not os.path.isfile(export_path):
        raise FileNotFoundError(f"未找到 Fribbels 导出 JSON: {export_path}")
    with open(export_path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, list):
        return data, []
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"], data.get("heroes") if isinstance(data.get("heroes"), list) else []
    raise LockSafetyError("CONFIG_ERROR", f"导出 JSON 缺少合法 items 列表: {export_path}")


def _parse_ids_arg(ids_raw: str | Iterable[Any] | None) -> list[str]:
    if not ids_raw:
        return []
    if isinstance(ids_raw, str):
        tokens = re.split(r"[,，;\s]+", ids_raw.strip())
    else:
        tokens = [str(x).strip() for x in ids_raw]
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        t = tok.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _validate_target_quintuple_fields(target: dict[str, Any]) -> None:
    missing: list[str] = []
    if not target.get("id"):
        missing.append("id")
    if not target.get("gear"):
        missing.append("gear")
    if not target.get("set"):
        missing.append("set")
    main_obj = target.get("main") if isinstance(target.get("main"), dict) else {}
    if not main_obj.get("type"):
        missing.append("main.type")
    subs = target.get("substats") or []
    rank = str(target.get("rank") or "").strip()
    try:
        enh = int(target.get("enhance") or 0)
    except (TypeError, ValueError):
        enh = 0
    min_subs = 2 if (rank == "Rare" and enh < 6) else 3
    if len(subs) < min_subs:
        missing.append(f"substats(>={min_subs})")
    if missing:
        raise LockSafetyError(
            "TARGET_INCOMPLETE",
            f"目标装备 {target.get('id') or '<unknown>'} 缺少五元组核验必需字段: {missing}（请同时提供 --export 补全元数据）",
            {"id": target.get("id"), "missing": missing},
        )


def load_lock_targets(
    *,
    ids: str | Iterable[Any] | None = None,
    ids_file: str = "",
    export_path: str = "",
    auto_i8: bool = False,
    stage: str = "",
    location: str = "bag",
    action: str = "lock",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """统一解析 --ids / --ids-file / --export --auto-i8 目标装备清单与库存参考。"""
    exp_items: list[dict[str, Any]] = []
    exp_heroes: list[dict[str, Any]] = []
    exp_index: dict[str, dict[str, Any]] = {}
    if export_path and str(export_path).strip():
        exp_items, exp_heroes = _load_export_json(str(export_path).strip())
        for it in exp_items:
            if not isinstance(it, dict):
                continue
            for key_name in ("id", "ingameId"):
                val = str(it.get(key_name) or "").strip()
                if val:
                    exp_index[val] = it

    targets_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    missing_ids: list[str] = []
    i8_summary: dict[str, Any] | None = None

    def _add_target(norm: dict[str, Any]) -> None:
        tid = str(norm["id"])
        if tid not in targets_by_id:
            ordered_ids.append(tid)
            targets_by_id[tid] = norm

    # 1. --auto-i8
    if auto_i8:
        if not exp_items:
            raise LockSafetyError("CONFIG_ERROR", "使用 --auto-i8 时必须提供有效的 --export <export.json>。")
        i8_summary = select_i8_boundary_items(
            exp_items, exp_heroes, stage=stage, location=location, rules=rules
        )
        for t in i8_summary["targets"]:
            t_copy = dict(t)
            t_copy["planned_action"] = action
            _add_target(t_copy)

    # 2. --ids-file
    file_raw_ids: list[str] = []
    if ids_file and str(ids_file).strip():
        fp = str(ids_file).strip()
        if not os.path.isfile(fp):
            raise FileNotFoundError(f"未找到 --ids-file 文件: {fp}")
        with open(fp, encoding="utf-8") as fh:
            raw_obj = json.load(fh)
        entries: Any = raw_obj
        if isinstance(raw_obj, dict):
            for k in ("targets", "items", "ids"):
                if isinstance(raw_obj.get(k), list):
                    entries = raw_obj[k]
                    break
        if not isinstance(entries, list):
            raise LockSafetyError("CONFIG_ERROR", f"--ids-file 必须为 JSON 列表或含 ids/items/targets 的对象: {fp}")
        for entry in entries:
            if isinstance(entry, (str, int)):
                file_raw_ids.append(str(entry).strip())
            elif isinstance(entry, dict):
                eid = str(entry.get("id") or entry.get("ingameId") or "").strip()
                if not eid:
                    raise LockSafetyError("CONFIG_ERROR", f"--ids-file 中存在缺少 id 的条目: {entry}")
                base_it = exp_index.get(eid)
                merged = dict(base_it) if base_it else {}
                merged.update(entry)
                norm = _normalize_target_item(merged, action=action)
                _validate_target_quintuple_fields(norm)
                _add_target(norm)

    # 3. --ids + string IDs from --ids-file
    all_plain_ids = _parse_ids_arg(ids)
    for fid in file_raw_ids:
        if fid and fid not in all_plain_ids:
            all_plain_ids.append(fid)

    for pid in all_plain_ids:
        if pid in targets_by_id:
            continue
        found = exp_index.get(pid)
        if found is None:
            missing_ids.append(pid)
            continue
        norm = _normalize_target_item(found, action=action)
        _validate_target_quintuple_fields(norm)
        _add_target(norm)

    if missing_ids:
        raise LockSafetyError(
            "IDS_NOT_FOUND_IN_EXPORT",
            f"以下目标 ID 未在 --export 中找到（缺少五元组元数据，禁止盲点）: {missing_ids}",
            {"missing_ids": missing_ids},
        )

    targets = [targets_by_id[tid] for tid in ordered_ids]
    if not targets and not auto_i8:
        raise LockSafetyError(
            "NO_TARGETS",
            "未解析到任何目标装备，请提供 --ids、--ids-file 或 --export --auto-i8。",
        )

    return {
        "targets": targets,
        "inventory_items": exp_items,
        "i8_summary": i8_summary,
    }


def _find_adjacent_stat_span(
    text: str,
    stat_type: str,
    value: float | int | None,
    used_spans: list[tuple[int, int]],
) -> tuple[int, int] | None:
    """精确匹配「官方中文属性名 + 紧邻数值（含百分号与数字边界保护）」，防止重复消费同一区段。"""
    variants = _STAT_OCR_VARIANTS.get(stat_type, (ge.STAT_ZH.get(stat_type, stat_type),))
    names_pat = "|".join(re.escape(v) for v in variants if v)
    if not names_pat:
        return None
    norm_text = _strip_thousand_commas(text)
    is_pct = stat_type in _PCT_STATS
    pct_tail = r"\s*[%％]" if is_pct else r"(?!\s*[%％])"
    if value is not None and float(value) > 0:
        ival = int(round(float(value)))
        pat = re.compile(rf"(?:{names_pat})(?:\s*[（(]\s*\d\s*[)）])?[\s|｜:+：]*(?<!\d){ival}(?!\d){pct_tail}")
    else:
        pat = re.compile(rf"(?:{names_pat})(?:\s*[（(]\s*\d\s*[)）])?(?:[\s|｜:+：]*\d+(?:\.\d+)?{pct_tail})?")
    for m in pat.finditer(norm_text):
        s, e = m.span()
        if any(not (e <= us or s >= ue) for us, ue in used_spans):
            continue
        return s, e
    return None


def _slice_card_stats_section(raw_text: str) -> str:
    """将详情卡 OCR 截断到「装备分数 / 套装」之前，杜绝下方套装效果说明串入主副属性或强化匹配。"""
    text = str(raw_text or "")
    if not text:
        return ""
    markers: list[str] = ["装备分数", "套装"]
    for variants in _SET_OCR_VARIANTS.values():
        markers.extend(v for v in variants if v)
    earliest = len(text)
    for mk in markers:
        pos = text.find(mk)
        if 0 < pos < earliest:
            earliest = pos
    return text[:earliest] if earliest < len(text) else text


def _extract_card_stat_pairs(stats_text: str) -> list[dict[str, Any]]:
    """按出现顺序提取详情卡属性区内的 (属性名, 数值, 是否百分比, 起止位置) 列表；第 0 项即主属性行。"""
    norm_text = _strip_thousand_commas(stats_text)
    pairs: list[dict[str, Any]] = []
    for m in _CARD_STAT_PAIR_RE.finditer(norm_text):
        label = m.group(1)
        val = int(m.group(2))
        is_pct = bool(m.group(3)) or label.endswith("%")
        pairs.append({
            "label": label,
            "value": val,
            "is_pct": is_pct,
            "span": m.span(),
        })
    return pairs


def _main_stat_value_matches(*, enhance: int, target_val: float | None, actual_val: int) -> bool:
    """校验主属性数值：+15 严格精确匹配；+0..+14 兼容 Fribbels +15 满级投影值与游戏实屏当前强化值。"""
    if target_val is None or target_val <= 0:
        return True
    t_int = int(round(target_val))
    if enhance >= 15:
        return actual_val == t_int
    if actual_val == t_int:
        return True
    base_est = target_val / 5.0
    if base_est < 5.0:
        return False
    if enhance == 0:
        tol = max(2, int(round(base_est * 0.10)))
        return (base_est - tol) <= actual_val <= (base_est + tol)
    low = max(1, int(math.floor(base_est * 0.90)))
    high = int(math.ceil(target_val))
    return low <= actual_val <= high


def _match_card_main_stat(
    stats_text: str,
    *,
    main_type: str,
    main_val: float | None,
    enhance: int,
) -> tuple[bool, tuple[int, int] | None, str]:
    """核验详情卡主属性（属性段第 1 行）：严格校验属性类型与固定/百分比边界，+0..+14 兼容 Fribbels +15 投影值。"""
    if not main_type:
        return False, None, "目标缺少主属性类型"
    variants = _STAT_OCR_VARIANTS.get(main_type, (ge.STAT_ZH.get(main_type, main_type),))
    expected_is_pct = main_type in _PCT_STATS
    pairs = _extract_card_stat_pairs(stats_text)
    if not pairs:
        return False, None, f"主属性不匹配: 详情卡属性区未识别到主属性行（预期 {ge.STAT_ZH.get(main_type, main_type)} {main_val}）"

    first = pairs[0]
    if (first["label"] not in variants) or (bool(first["is_pct"]) != expected_is_pct):
        got_suf = "%" if first["is_pct"] else ""
        return (
            False,
            None,
            f"主属性类型不匹配: 预期 {ge.STAT_ZH.get(main_type, main_type)}({main_type})，首行实读 {first['label']} {first['value']}{got_suf}",
        )
    if not _main_stat_value_matches(enhance=enhance, target_val=main_val, actual_val=int(first["value"])):
        got_suf = "%" if first["is_pct"] else ""
        return (
            False,
            None,
            f"主属性不匹配: 预期 {ge.STAT_ZH.get(main_type, main_type)} {main_val}（+{enhance}），首行实读 {first['label']} {first['value']}{got_suf}",
        )
    return True, first["span"], ""


def is_filter_popup_open(popup_ocr_text: str) -> bool:
    """依据筛选弹窗守卫 ROI (250,140,680,260) OCR 是否含「显示内容」判断主筛选弹窗是否已展开。"""
    return FILTER_POPUP_GUARD_KEYWORD in _compact(popup_ocr_text)


def _detect_card_ranks(stats_text: str) -> list[str]:
    """精准识别详情卡品质，防止装备品名含「英雄」（如「不屈的蜘蛛英雄」）误判品质。

    优先匹配「品质+部位」组合词（如 传说头盔/异界传说铠甲/英雄铠甲/稀有武器）；
    仅在未出现组合词时，才回退扫描卡头前段（截断到品名/首个属性之前）。
    """
    text = str(stats_text or "")
    compact = _compact(text)
    if not compact:
        return []

    # 1. 优先匹配「品质 + 部位」组合词
    combo_ranks: list[str] = []
    for rk, toks in _RANK_OCR_VARIANTS.items():
        if any(
            f"{_compact(tok)}{_compact(g)}" in compact
            for tok in toks
            for g in _ALL_GEAR_OCR_TOKENS
        ):
            combo_ranks.append(rk)
    if combo_ranks:
        return combo_ranks

    # 2. 无组合词时回退卡头前段（截断到首次部位词或首段非等级字段，严禁扫描后续装备品名）
    pairs = _extract_card_stat_pairs(text)
    head_raw = text[: pairs[0]["span"][0]] if pairs else text
    tokens = [seg.strip() for seg in re.split(r"[|｜\r\n]+", head_raw) if seg.strip()]
    header_parts: list[str] = []
    for seg in tokens:
        seg_c = _compact(seg)
        # 跳过纯等级/强化数字（如 +15 / 85 / Lv.85）
        if re.fullmatch(r"(?:Lv\.?)?\+?\d+", seg_c, re.IGNORECASE):
            continue
        header_parts.append(seg_c)
        if any(g in seg_c for g in _ALL_GEAR_OCR_TOKENS) or len(header_parts) >= 1:
            break
    head_compact = "".join(header_parts)
    if not head_compact:
        return []
    return [
        rk
        for rk, toks in _RANK_OCR_VARIANTS.items()
        if any(_compact(tok) in head_compact for tok in toks)
    ]


_STANDARD_EQUIP_LEVELS: tuple[int, ...] = (70, 71, 75, 78, 80, 85, 88, 90)


def _check_card_header_level(stats_text: str, pairs: list[dict[str, Any]], target_lv: int) -> tuple[bool, str]:
    """仅在首个属性行之前的卡头区核验目标等级，排除 +N 强化数字并拒绝冲突标准装备等级。"""
    if target_lv <= 0:
        return True, ""
    head_raw = stats_text[: pairs[0]["span"][0]] if pairs else stats_text
    head_no_enh = re.sub(r"[+＋]\s*\d{1,2}(?!\d)", " ", head_raw)
    has_target = bool(re.search(rf"(?:Lv\.?\s*|(?<!\d)){target_lv}(?!\d)", head_no_enh, re.IGNORECASE))
    if not has_target:
        return False, f"等级不匹配: 卡头未见精确 Lv{target_lv}"
    conflicts = [
        lv for lv in _STANDARD_EQUIP_LEVELS
        if lv != target_lv
        and re.search(rf"(?:Lv\.?\s*|(?<!\d)){lv}(?!\d)", head_no_enh, re.IGNORECASE)
    ]
    if conflicts:
        return False, f"等级冲突: 目标 Lv{target_lv} 但卡头同时出现 Lv{conflicts}"
    return True, ""


def verify_left_card_quintuple(target: dict[str, Any], card_ocr_text: str) -> dict[str, Any]:
    """装备详情卡五元组精确核验（Origin 8.8 右侧详情卡）：部位 + 套装 + 等级 + 品质(如有) + 主属性 + 全部副属性 + 强化等级。"""
    raw_text = str(card_ocr_text or "")
    compact = _compact(raw_text)
    if not compact:
        return {
            "matched": False,
            "ok_gear": False,
            "ok_set": False,
            "ok_level": False,
            "ok_rank": False,
            "ok_main": False,
            "ok_substats": False,
            "ok_enhance": False,
            "matched_substats": [],
            "missing_substats": [],
            "reasons": ["装备详情卡 OCR 为空"],
        }

    stats_text = _slice_card_stats_section(raw_text)
    stats_compact = _compact(stats_text)
    reasons: list[str] = []

    # 1. 部位
    gear = str(target.get("gear") or target.get("slot") or "").strip()
    gear_tokens = _GEAR_OCR_VARIANTS.get(gear, (ge.GEAR_ZH.get(gear, gear),))
    ok_gear = bool(gear) and any(_compact(tok) in stats_compact or _compact(tok) in compact for tok in gear_tokens if tok)
    if not ok_gear:
        reasons.append(f"部位不匹配: 预期 {gear_tokens}")

    # 2. 套装（须在完整卡面文本中查找，因套装位于装备分数之后）
    sn = str(target.get("set") or "").strip()
    zh_name = ge.SET_ZH.get(sn, sn)
    set_tokens = _SET_OCR_VARIANTS.get(sn, (zh_name, zh_name.rstrip("套"), sn))
    ok_set = bool(sn) and any(_compact(tok) in compact for tok in set_tokens if tok)
    if not ok_set:
        reasons.append(f"套装不匹配: 预期 {set_tokens}")

    # 2.5 装备等级 Lv{level} 强制核验（仅查首个属性行之前的卡头区，杜绝固定属性/官分 85 绕过 Lv88 校验）
    norm_stats_text = _strip_thousand_commas(stats_text)
    stat_pairs = _extract_card_stat_pairs(norm_stats_text)
    raw_lv = target.get("level")
    try:
        target_lv = int(raw_lv) if raw_lv is not None else 0
    except (TypeError, ValueError):
        target_lv = 0
    ok_level, level_err = _check_card_header_level(norm_stats_text, stat_pairs, target_lv)
    if not ok_level:
        reasons.append(level_err)

    # 3. 品质校验（优先「品质+部位」组合词，防装备名含「不屈的蜘蛛英雄」误判）
    rank = str(target.get("rank") or "").strip()
    detected_ranks = _detect_card_ranks(stats_text)
    if rank in _RANK_OCR_VARIANTS and detected_ranks:
        ok_rank = (rank in detected_ranks) and (len(detected_ranks) == 1)
        if not ok_rank:
            reasons.append(f"品质不匹配: 预期 {ge.RANK_ZH.get(rank, rank)}({rank}) 实读={detected_ranks}")
    else:
        ok_rank = True

    # 4. 强化等级（仅匹配属性区文本，隔离下方套装效果中的 +12% 等文案）
    enh = int(target.get("enhance") or 0)
    has_max_flag = ("最大强化" in stats_compact) or bool(re.search(r"\bMAX\b", stats_text, re.IGNORECASE))
    if enh == 0:
        has_nonzero_enh = bool(re.search(r"(?<!\d)\+\s*[1-9]\d?(?!\d)(?!\s*[%％])", stats_text)) or has_max_flag
        ok_enhance = not has_nonzero_enh
        if not ok_enhance:
            reasons.append("强化等级冲突: 预期 +0 但卡面出现已强化标记")
    else:
        has_exact = bool(re.search(rf"(?<!\d)\+\s*{enh}(?!\d)(?!\s*[%％])", stats_text))
        ok_enhance = has_exact or (enh == 15 and has_max_flag)
        if not ok_enhance:
            reasons.append(f"强化等级不匹配: 预期 +{enh}")

    # 5. 主属性（属性段第 1 行：类型 + 固定/百分比严格匹配；+15 精确值，+0..+14 兼容 Fribbels +15 投影值与当前强化基础值）
    main_obj = target.get("main") if isinstance(target.get("main"), dict) else {}
    mt = str(main_obj.get("type") or target.get("main_type") or "").strip()
    mv_raw = main_obj.get("value", target.get("main_value"))
    mv = float(mv_raw) if mv_raw is not None else None
    ok_main, main_span, main_err = _match_card_main_stat(
        norm_stats_text,
        main_type=mt,
        main_val=mv if (mv is not None and mv > 0) else None,
        enhance=enh,
    )
    if not ok_main:
        reasons.append(main_err or f"主属性不匹配: 预期 {ge.STAT_ZH.get(mt, mt)} {mv_raw}")

    # 6. 副属性（仅在主属性第 1 行之后匹配，彻底避免与主属性混淆；红 4/4，紫 <+12 3/3，稀有 <+6 2/2、<+12 3/3）
    substats_text = norm_stats_text[main_span[1]:] if main_span is not None else norm_stats_text
    used_spans: list[tuple[int, int]] = []
    valid_subs = [
        s for s in (target.get("substats") or ())
        if isinstance(s, dict) and str(s.get("type") or "").strip()
    ]
    if rank == "Rare":
        min_required = 2 if enh < 6 else (3 if enh < 12 else 4)
    elif rank == "Heroic":
        min_required = 3 if enh < 12 else 4
    else:
        min_required = 4
    matched_subs: list[str] = []
    missing_subs: list[str] = []
    for sub in valid_subs:
        st = str(sub["type"]).strip()
        val = float(sub.get("value", 0) or 0)
        label = f"{ge.STAT_ZH.get(st, st)}:{int(round(val))}"
        span = _find_adjacent_stat_span(substats_text, st, val, used_spans)
        if span is not None:
            used_spans.append(span)
            matched_subs.append(label)
        else:
            missing_subs.append(label)

    ok_substats = (
        len(valid_subs) >= min_required
        and len(matched_subs) == len(valid_subs)
        and len(missing_subs) == 0
    )
    if not ok_substats:
        reasons.append(
            f"副属性不匹配: 命中 {len(matched_subs)}/{len(valid_subs)} (最低需 {min_required}) 缺失={missing_subs}"
        )

    return {
        "matched": bool(ok_gear and ok_set and ok_level and ok_rank and ok_main and ok_substats and ok_enhance),
        "ok_gear": ok_gear,
        "ok_set": ok_set,
        "ok_level": ok_level,
        "ok_rank": ok_rank,
        "ok_main": ok_main,
        "ok_substats": ok_substats,
        "ok_enhance": ok_enhance,
        "matched_substats": matched_subs,
        "missing_substats": missing_subs,
        "reasons": reasons,
    }


verify_card_quintuple = verify_left_card_quintuple


def detect_checkbox_state(crop: Any) -> dict[str, Any]:
    """Origin 8.8 筛选器复选框 16x16 BGR 像素三态检测：checked / unchecked / unknown。

    实屏真源（复选框方框中心 (308,624) 与 (308,670)，16x16=256px）：
    - unchecked：深蓝黑底，mean_bgr ≈ [40.7, 26.2, 9.7]（max R <= 31, max G <= 53）；
    - checked：内部出现高亮勾选像素（亮白/亮绿对勾）；
    - unknown：空帧、纯黑、纯白过曝或异常高饱和遮挡，调用方严禁盲点。
    """
    empty: dict[str, Any] = {
        "state": "unknown",
        "checked_pixels": 0,
        "checked_ratio": 0.0,
        "other_bright_pixels": 0,
        "total_pixels": 0,
        "mean_bgr": [0.0, 0.0, 0.0],
    }
    if crop is None:
        return empty

    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0 or crop.shape[2] < 3:
            return empty
        b = crop[:, :, 0].astype(np.int32)
        g = crop[:, :, 1].astype(np.int32)
        r = crop[:, :, 2].astype(np.int32)
        total_px = int(b.size)
        if total_px == 0:
            return empty
        mean_b = float(b.mean())
        mean_g = float(g.mean())
        mean_r = float(r.mean())
        max_g = int(g.max())
        max_r = int(r.max())
        max_ch = np.maximum(np.maximum(r, g), b)
        white_mask = (b >= 140) & (g >= 140) & (r >= 140)
        green_mask = (
            ((g > 110) & ((g - b) > 20) & ((g - r) > 20))
            | ((g >= 95) & ((g - b) >= 35) & ((g - r) >= 35))
            | ((g >= 145) & ((g - b) >= 20) & (g >= r))
        )
        check_mask = white_mask | green_mask
        other_mask = (max_ch >= 140) & (~check_mask)
        white_px = int(white_mask.sum())
        checked_px = int(check_mask.sum())
        other_px = int(other_mask.sum())
    else:
        if not crop or not crop[0]:
            return empty
        total_px = 0
        sum_b = sum_g = sum_r = 0
        max_g = max_r = 0
        white_px = checked_px = other_px = 0
        for row in crop:
            if not isinstance(row, (list, tuple)):
                continue
            for px in row:
                if not isinstance(px, (tuple, list)) or len(px) < 3:
                    continue
                bv, gv, rv = int(px[0]), int(px[1]), int(px[2])
                total_px += 1
                sum_b += bv
                sum_g += gv
                sum_r += rv
                if gv > max_g:
                    max_g = gv
                if rv > max_r:
                    max_r = rv
                is_white = bv >= 140 and gv >= 140 and rv >= 140
                is_green = (
                    (gv > 110 and (gv - bv) > 20 and (gv - rv) > 20)
                    or (gv >= 95 and (gv - bv) >= 35 and (gv - rv) >= 35)
                    or (gv >= 145 and (gv - bv) >= 20 and gv >= rv)
                )
                if is_white:
                    white_px += 1
                    checked_px += 1
                elif is_green:
                    checked_px += 1
                elif max(bv, gv, rv) >= 140:
                    other_px += 1
        if total_px == 0:
            return empty
        mean_b = sum_b / total_px
        mean_g = sum_g / total_px
        mean_r = sum_r / total_px

    checked_ratio = checked_px / total_px
    white_ratio = white_px / total_px
    other_ratio = other_px / total_px

    if other_ratio >= 0.15:
        state = "unknown"
    elif checked_ratio >= 0.04:
        if white_ratio >= 0.95 and mean_b >= 220.0 and mean_g >= 220.0 and mean_r >= 220.0:
            state = "unknown"
        else:
            state = "checked"
    elif checked_ratio < 0.02:
        if (
            12.0 <= mean_b <= 95.0
            and mean_g <= 70.0
            and mean_r <= 48.0
            and max_r <= 80
            and max_g <= 100
            and mean_b >= mean_r
        ):
            state = "unchecked"
        else:
            state = "unknown"
    else:
        state = "unknown"

    return {
        "state": state,
        "checked_pixels": checked_px,
        "checked_ratio": round(checked_ratio, 4),
        "other_bright_pixels": other_px,
        "total_pixels": total_px,
        "mean_bgr": [round(mean_b, 1), round(mean_g, 1), round(mean_r, 1)],
    }


def detect_lock_icon_state(
    crop: Any,
    *,
    min_pixels: int = 20,
    max_noise: int = 8,
    allow_uniform_silver_unlocked: bool = False,
) -> dict[str, Any]:
    """三态锁图标 BGR 像素守卫（Origin 8.8 实屏校准 + 暖金兼容，严格 Fail-Closed）。

    Origin 8.8 背包右侧详情卡锁图标真源（ROI (1170,165,1215,200), 45x35=1575px）：
    - locked：实心亮白填充按钮，mean_bgr ≈ [177.6, 177.6, 181.0]，bright_px (B/G/R>120) ≈ 1120（占比 > 55%）且含深色锁轮廓/边距；
    - unlocked：深暗底 + 细灰开锁图标，mean_bgr ≈ [29.7, 29.6, 42.1]，bright_px ≈ 155（占比 ~10%）；
    - unknown：纯黑屏、纯灰屏、纯白过曝、过渡模糊态、高饱和遮挡弹窗或空帧，调用方必须 Fail-Closed 熔断严禁盲点。

    兼容 NumPy BGR ndarray 与纯 Python 2D BGR 像素列表 [(b,g,r), ...]。
    """
    empty: dict[str, Any] = {
        "state": "unknown",
        "locked_pixels": 0,
        "unlocked_pixels": 0,
        "other_bright_pixels": 0,
        "total_pixels": 0,
        "bright_pixels": 0,
        "bright_ratio": 0.0,
        "dark_pixels": 0,
        "dark_ratio": 0.0,
        "gold_pixels": 0,
        "mean_bgr": [0.0, 0.0, 0.0],
        "detector_branch": "empty",
    }
    if crop is None:
        return empty

    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0 or crop.shape[2] < 3:
            return empty
        b = crop[:, :, 0].astype(np.int32)
        g = crop[:, :, 1].astype(np.int32)
        r = crop[:, :, 2].astype(np.int32)
        total_px = int(b.size)
        if total_px == 0:
            return empty
        max_ch = np.maximum(np.maximum(r, g), b)
        min_ch = np.minimum(np.minimum(r, g), b)
        chroma = max_ch - min_ch
        luma = (b + g + r) / 3.0
        mean_b = float(b.mean())
        mean_g = float(g.mean())
        mean_r = float(r.mean())
        mean_luma = (mean_b + mean_g + mean_r) / 3.0
        luma_span = float(luma.max() - luma.min())

        gold_mask = (r >= 185) & (g >= 135) & (b <= 95) & ((r - b) >= 95)
        bright_white_mask = (b > 120) & (g > 120) & (r > 120) & (chroma <= 45)
        dark_mask = max_ch <= 95
        legacy_silver_mask = (
            (r >= 115) & (r <= 235)
            & (g >= 115) & (g <= 235)
            & (b >= 115) & (b <= 245)
            & (np.abs(r - g) <= 22)
            & (np.abs(g - b) <= 22)
            & (np.abs(r - b) <= 25)
        )
        other_mask = (max_ch >= 160) & (~gold_mask) & (~bright_white_mask)

        gold_px = int(gold_mask.sum())
        bright_px = int(bright_white_mask.sum())
        dark_px = int(dark_mask.sum())
        legacy_silver_px = int(legacy_silver_mask.sum())
        other_px = int(other_mask.sum())
    else:
        if not crop or not crop[0]:
            return empty
        gold_px = 0
        bright_px = 0
        dark_px = 0
        legacy_silver_px = 0
        other_px = 0
        total_px = 0
        sum_b = sum_g = sum_r = 0
        min_luma = 999.0
        max_luma = -1.0
        for row in crop:
            if not isinstance(row, (list, tuple)):
                continue
            for px in row:
                if not isinstance(px, (tuple, list)) or len(px) < 3:
                    continue
                total_px += 1
                bv, gv, rv = int(px[0]), int(px[1]), int(px[2])
                sum_b += bv
                sum_g += gv
                sum_r += rv
                lv = (bv + gv + rv) / 3.0
                if lv < min_luma:
                    min_luma = lv
                if lv > max_luma:
                    max_luma = lv
                max_c = max(bv, gv, rv)
                min_c = min(bv, gv, rv)
                is_gold = rv >= 185 and gv >= 135 and bv <= 95 and (rv - bv) >= 95
                is_bright_white = bv > 120 and gv > 120 and rv > 120 and (max_c - min_c) <= 45
                is_dark = max_c <= 95
                is_legacy_silver = (
                    115 <= rv <= 235
                    and 115 <= gv <= 235
                    and 115 <= bv <= 245
                    and abs(rv - gv) <= 22
                    and abs(gv - bv) <= 22
                    and abs(rv - bv) <= 25
                )
                if is_gold:
                    gold_px += 1
                if is_bright_white:
                    bright_px += 1
                if is_dark:
                    dark_px += 1
                if is_legacy_silver:
                    legacy_silver_px += 1
                if max_c >= 160 and (not is_gold) and (not is_bright_white):
                    other_px += 1
        if total_px == 0:
            return empty
        mean_b = sum_b / total_px
        mean_g = sum_g / total_px
        mean_r = sum_r / total_px
        mean_luma = (mean_b + mean_g + mean_r) / 3.0
        luma_span = max(0.0, max_luma - min_luma)

    bright_ratio = bright_px / total_px
    dark_ratio = dark_px / total_px
    other_ratio = other_px / total_px
    eff_min_locked = min(min_pixels, max(1, int(total_px * 0.50)))

    locked_px_out = gold_px
    unlocked_px_out = legacy_silver_px if allow_uniform_silver_unlocked else 0
    branch = "unknown_fail_closed"

    other_limit = max(min_pixels, int(total_px * 0.08))
    if total_px == 0 or other_px >= other_limit or other_ratio >= 0.10:
        state = "unknown"
        branch = "occluded_or_empty"
    elif gold_px >= min_pixels and bright_px <= max_noise:
        state = "locked"
        locked_px_out = gold_px
        branch = "gold_locked"
    elif (
        0.50 <= bright_ratio <= 0.96
        and dark_ratio >= 0.03
        and luma_span >= 50.0
        and mean_luma >= 120.0
        and bright_px >= eff_min_locked
    ):
        state = "locked"
        locked_px_out = bright_px
        branch = "origin88_white_locked"
    elif (
        0.03 <= bright_ratio <= 0.30
        and dark_ratio >= 0.50
        and luma_span >= 50.0
        and 10.0 <= mean_luma <= 95.0
        and bright_px >= 3
    ):
        state = "unlocked"
        unlocked_px_out = bright_px
        branch = "origin88_dark_unlocked"
    elif allow_uniform_silver_unlocked and legacy_silver_px >= min_pixels and gold_px <= max_noise:
        state = "unlocked"
        unlocked_px_out = legacy_silver_px
        branch = "legacy_silver_unlocked"
    else:
        state = "unknown"
        branch = "unknown_fail_closed"

    return {
        "state": state,
        "locked_pixels": locked_px_out,
        "unlocked_pixels": unlocked_px_out,
        "other_bright_pixels": other_px,
        "total_pixels": total_px,
        "bright_pixels": bright_px,
        "bright_ratio": round(bright_ratio, 4),
        "dark_pixels": dark_px,
        "dark_ratio": round(dark_ratio, 4),
        "gold_pixels": gold_px,
        "mean_bgr": [round(mean_b, 1), round(mean_g, 1), round(mean_r, 1)],
        "detector_branch": branch,
    }


def load_lock_checkpoint(path: str) -> dict[str, Any]:
    """加载上锁/解锁断点续跑 checkpoint JSON。"""
    empty: dict[str, Any] = {
        "schema_version": LOCK_SCHEMA_VERSION,
        "action": "",
        "completed_ids": [],
        "skipped_not_found_ids": [],
        "records": {},
        "updated_at": "",
    }
    if not path or not os.path.exists(path):
        return empty
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise LockSafetyError("CHECKPOINT_INVALID", f"checkpoint 格式非法: {path}")
    data.setdefault("schema_version", LOCK_SCHEMA_VERSION)
    data.setdefault("action", "")
    data.setdefault("completed_ids", [])
    data.setdefault("skipped_not_found_ids", [])
    data.setdefault("records", {})
    data.setdefault("updated_at", "")
    return data


def save_lock_checkpoint(path: str, checkpoint: dict[str, Any]) -> str:
    """原子持久化断点续跑 checkpoint JSON。"""
    payload = dict(checkpoint)
    payload["schema_version"] = LOCK_SCHEMA_VERSION
    payload["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return _atomic_write_json(path, payload)


class LockDriver(Protocol):
    """背包按 ID 上锁/解锁底层驱动协议（兼容真机 e7_fast_driver 与离线 Mock）。"""

    def verify_environment(self) -> None: ...
    def refresh_frame(self) -> Any: ...
    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None: ...
    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None: ...
    def read_left_card_text(self) -> str: ...
    def read_lock_icon_crop(self) -> Any: ...


class AdbLockDriver:
    """1280x720 实机上锁/解锁驱动：复用 e7_fast_driver（nemu_ipc 截屏 + NemuIpcInput 原生触控 + 双阶段帧差 + 分级 OCR）。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        rotate_touch: str | bool = "auto",
        out_dir: str = "",
        capturer: fd.FastScreenCapture | None = None,
        shell: fd.PersistentAdbShell | None = None,
        touch_input: Any | None = None,
        ocr_engine: fd.FastOcrEngine | None = None,
    ) -> None:
        disc = fd.discover_adb_and_nemu(adb_path=adb, nemu_folder=nemu_folder, serial=serial)
        self.adb = str(disc["adb_path"] or "adb")
        self.serial = str(disc["serial"] or "")
        self.nemu_folder = str(disc["nemu_folder"] or "") or fd.resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.rotate_touch = rotate_touch
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.capturer = capturer or fd.FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            out_dir=self.out_dir,
            fallback_name="lock_fallback.png",
        )
        self._shell = shell
        self._touch_input = touch_input
        self.ocr = ocr_engine or fd.get_shared_fast_ocr()
        self.last_frame: Any = None

    def _get_touch_input(self) -> Any:
        if self._touch_input is not None:
            return self._touch_input
        if self._shell is not None:
            return self._shell
        self._touch_input = fd.NemuIpcInput(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            instance_id=self.nemu_instance_id,
            rotate_touch=self.rotate_touch,
            auto_fallback=True,
        )
        return self._touch_input

    def _get_shell(self) -> fd.PersistentAdbShell:
        if self._shell is None:
            self._shell = fd.PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def verify_environment(self) -> None:
        if not self.serial:
            raise LockSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise LockSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise LockSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> Any:
        frame = self.capturer.snap()
        w, h = fd.frame_size(frame)
        if frame is not None and (w, h) != EXPECTED_RESOLUTION:
            raise LockSafetyError(
                "ENVIRONMENT_ERROR",
                f"截屏实际分辨率为 {w}x{h}，非 1280x720，已中止",
            )
        self.last_frame = frame
        return frame

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_touch_input().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self._get_touch_input().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def wait_for_ui_change(
        self,
        roi: tuple[int, int, int, int] | None,
        baseline: Any,
        *,
        timeout_s: float = 1.2,
        diff_threshold: float = 6.0,
        min_wait_s: float = 0.04,
    ) -> bool:
        """双阶段动态帧差等待（变化确认 + 稳定帧确认），防止动画过渡半帧或旧帧误读。"""
        if baseline is None:
            self.refresh_frame()
            return True
        changed, latest = fd.wait_for_frame_change(
            self.refresh_frame,
            roi,
            baseline,
            timeout_s=timeout_s,
            poll_s=0.025,
            diff_threshold=diff_threshold,
            min_wait_s=min_wait_s,
            settle_threshold=1.5,
            settle_poll_s=0.03,
            settle_frames=1,
        )
        if latest is None:
            self.refresh_frame()
        return changed

    def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
        """零点击单帧 4x4 详细视图预筛：std<22 跳过空格 + 品质左边框色 + 非空格单次 ocr_lines 批读官分。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return bs.prescan_detail_grid_from_frame(frame, include_score_ocr=True, ocr_engine=self.ocr)

    def read_card_quick_probe(self) -> dict[str, str]:
        """两段式核验第一段（~14-27ms）：单行快检右侧详情卡头栏与官分。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.read_card_quick_probe(frame)

    def read_card_tight_text(self) -> str:
        """两段式核验第二段固定行微裁 15 框批读（热态 ~150ms、NFKC 零丢字，异常或空读回退全卡）。"""
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        try:
            text = str(self.ocr.read_right_card_structured(frame) or "").strip()
            if text:
                return text
        except (ImportError, RuntimeError, ValueError, KeyError, OSError):
            pass
        return self.read_card_text()

    def read_card_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.ocr_full(frame, LOCK_COORDS["card_roi"], scale=2)

    def read_left_card_text(self) -> str:
        return self.read_card_text()

    def read_filter_popup_text(self) -> str:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return self.ocr.ocr_full(frame, LOCK_COORDS["filter_popup_guard_roi"])

    def read_lock_icon_crop(self) -> Any:
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return fd.crop_roi(frame, LOCK_COORDS["lock_icon_roi"])

    def read_checkbox_crop(self, name: str) -> Any:
        roi_key = f"{name}_box_roi"
        if roi_key not in LOCK_COORDS:
            raise LockSafetyError("CONFIG_ERROR", f"未知筛选复选框标识: {name!r}")
        frame = self.last_frame if self.last_frame is not None else self.refresh_frame()
        return fd.crop_roi(frame, LOCK_COORDS[roi_key])

    def close(self) -> None:
        if self._touch_input is not None:
            self._touch_input.close()
            self._touch_input = None
        if self._shell is not None:
            self._shell.close()
            self._shell = None


class LockStateMachine:
    """按 ID 批量上锁 / 安全解锁确定性状态机。"""

    def __init__(
        self,
        targets: list[dict[str, Any]],
        *,
        driver: LockDriver | None = None,
        action: str = "lock",
        confirm_unlock: bool = False,
        dry_run: bool = True,
        inventory_items: Iterable[dict[str, Any]] | None = None,
        checkpoint_path: str = "",
        audit_jsonl: str = "",
        out_dir: str = "",
        audit_log: str = "",
        max_grid_pages: int = 3,
        poll_timeout_s: float = 2.0,
        poll_interval_s: float = 0.05,
        checkbox_wait_s: float = 0.75,
        max_verify_polls: int | None = None,
        group_by_gear_set: bool = True,
        reuse_filter_state: bool = True,
        enable_grid_prescan: bool = True,
        quick_score_tolerance: float = 4.0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        i8_summary: dict[str, Any] | None = None,
    ) -> None:
        self.targets = list(targets)
        self.driver = driver
        self.action = str(action or "lock").strip().lower()
        self.confirm_unlock = bool(confirm_unlock)
        self.dry_run = bool(dry_run)
        self.inventory_items = list(inventory_items or ())
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.audit_log = str(audit_log or "").strip()
        if audit_jsonl:
            self.audit_jsonl = str(audit_jsonl).strip()
        elif self.out_dir:
            self.audit_jsonl = os.path.join(self.out_dir, "lock_audit.jsonl")
        else:
            self.audit_jsonl = ""
        self.max_grid_pages = max(1, int(max_grid_pages))
        self.poll_timeout_s = max(0.0, float(poll_timeout_s))
        self.poll_interval_s = max(0.0, float(poll_interval_s))
        self.checkbox_wait_s = max(0.0, float(checkbox_wait_s))
        self.max_verify_polls = max_verify_polls
        self.group_by_gear_set = bool(group_by_gear_set)
        self.reuse_filter_state = bool(reuse_filter_state)
        self.enable_grid_prescan = bool(enable_grid_prescan)
        self.quick_score_tolerance = max(0.0, float(quick_score_tolerance))
        self.on_progress = on_progress
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self.i8_summary = i8_summary

        self.completed: list[dict[str, Any]] = []
        self.already_in_state: list[dict[str, Any]] = []
        self.skipped_checkpoint: list[str] = []
        self.skipped_not_found: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self._filter_checkbox_state: dict[str, bool] = {"hide_equipped": False, "hide_max": False}
        self._filter_dirty: bool = False
        self._active_filter: dict[str, Any] | None = None
        self._last_right_main: Any = _UNSET
        self._scrolled_down: bool = False
        self.filter_reused_count: int = 0
        self.prescan_skipped_cells: int = 0
        self.quick_rejected_cells: int = 0
        self.full_ocr_calls: int = 0
        self.last_audit_files: tuple[str, str] | None = None
        self._t0 = self._clock_fn()

    @property
    def desired_state(self) -> str:
        return "locked" if self.action == "lock" else "unlocked"

    def _emit_progress(self, event: dict[str, Any]) -> None:
        if self.audit_jsonl:
            append_jsonl_record(self.audit_jsonl, event)
        if self.on_progress is not None:
            self.on_progress(event)

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "schema_version": LOCK_SCHEMA_VERSION,
            "rule_version": ge.RULE_VERSION,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": round(max(0.0, self._clock_fn() - self._t0), 3),
            "mode": "dry-run" if self.dry_run else "execute",
            "action": self.action,
            "desired_state": self.desired_state,
            "confirm_unlock": self.confirm_unlock,
            "status": status,
            "planned_count": len(self.targets),
            "completed_count": len(self.completed),
            "already_in_state_count": len(self.already_in_state),
            "skipped_checkpoint_count": len(self.skipped_checkpoint),
            "skipped_not_found_count": len(self.skipped_not_found),
            "filter_reused_count": self.filter_reused_count,
            "prescan_skipped_cells": self.prescan_skipped_cells,
            "quick_rejected_cells": self.quick_rejected_cells,
            "full_ocr_calls": self.full_ocr_calls,
            "i8_summary": self.i8_summary,
            "targets": self.targets,
            "completed": self.completed,
            "already_in_state": self.already_in_state,
            "skipped_checkpoint": self.skipped_checkpoint,
            "skipped_not_found": self.skipped_not_found,
            "warnings": self.warnings,
            "audit_jsonl": self.audit_jsonl,
            "checkpoint_path": self.checkpoint_path,
            "error": error,
        }

    def _persist_summary(self, report: dict[str, Any]) -> None:
        json_path = self.audit_log
        if not json_path and self.out_dir:
            json_path = os.path.join(self.out_dir, "lock_audit.json")
        if not json_path:
            return
        self.last_audit_files = write_lock_audit_report(report, json_path)

    def _apply_filter_checkboxes_idempotent(
        self,
        *,
        want_hide_equipped: bool,
        want_hide_max: bool,
    ) -> dict[str, str]:
        """在筛选弹窗打开期间对 hide_equipped / hide_max 复选框做像素幂等检测、按需点击与回读确认。"""
        assert self.driver is not None
        read_cb = getattr(self.driver, "read_checkbox_crop", None)
        has_live_probe = callable(read_cb)
        if has_live_probe:
            self.driver.refresh_frame()

        desired = (
            ("hide_equipped", bool(want_hide_equipped)),
            ("hide_max", bool(want_hide_max)),
        )
        results: dict[str, str] = {}
        for name, want in desired:
            box_xy = LOCK_COORDS[f"{name}_box"]
            probe_crop = read_cb(name) if has_live_probe else None
            if probe_crop is not None:
                probe = detect_checkbox_state(probe_crop)
                cur_state = probe["state"]
                expected_state = "checked" if want else "unchecked"
                if cur_state == "checked":
                    self._filter_checkbox_state[name] = True
                    if not want:
                        self.driver.tap(box_xy, wait_s=self.checkbox_wait_s, label=f"uncheck_{name}")
                        self.driver.refresh_frame()
                        after_crop = read_cb(name)
                        if after_crop is not None:
                            after_probe = detect_checkbox_state(after_crop)
                            if after_probe["state"] == expected_state:
                                self._filter_checkbox_state[name] = False
                                results[name] = "unchecked_by_tap_confirmed"
                            else:
                                if after_probe["state"] in ("checked", "unchecked"):
                                    self._filter_checkbox_state[name] = (after_probe["state"] == "checked")
                                self.warnings.append(
                                    f"筛选复选框 {name} 点击取消勾选后回读未确认翻转（after={after_probe}）。"
                                )
                                results[name] = "uncheck_unconfirmed"
                        else:
                            self._filter_checkbox_state[name] = False
                            results[name] = "unchecked_by_tap"
                    else:
                        results[name] = "already_checked_skipped"
                elif cur_state == "unchecked":
                    self._filter_checkbox_state[name] = False
                    if want:
                        self.driver.tap(box_xy, wait_s=self.checkbox_wait_s, label=f"check_{name}")
                        self.driver.refresh_frame()
                        after_crop = read_cb(name)
                        if after_crop is not None:
                            after_probe = detect_checkbox_state(after_crop)
                            if after_probe["state"] == expected_state:
                                self._filter_checkbox_state[name] = True
                                results[name] = "checked_by_tap_confirmed"
                            else:
                                if after_probe["state"] in ("checked", "unchecked"):
                                    self._filter_checkbox_state[name] = (after_probe["state"] == "checked")
                                self.warnings.append(
                                    f"筛选复选框 {name} 点击勾选后回读未确认翻转（after={after_probe}）。"
                                )
                                results[name] = "check_unconfirmed"
                        else:
                            self._filter_checkbox_state[name] = True
                            results[name] = "checked_by_tap"
                    else:
                        results[name] = "already_unchecked_skipped"
                else:
                    self.warnings.append(
                        f"筛选复选框 {name} 像素状态为 unknown（{probe}），已跳过点击防止反复开关。"
                    )
                    results[name] = "unknown_skipped"
            else:
                assumed = self._filter_checkbox_state.get(name, False)
                if assumed != want:
                    self.driver.tap(
                        box_xy,
                        wait_s=self.checkbox_wait_s,
                        label=f"check_{name}" if want else f"uncheck_{name}",
                    )
                    self._filter_checkbox_state[name] = want
                    results[name] = "checked_by_fallback" if want else "unchecked_by_fallback"
                else:
                    results[name] = "assumed_in_state_skipped"
        return results

    def _tap_and_wait_roi(
        self,
        xy: tuple[int, int],
        *,
        roi: tuple[int, int, int, int] | None,
        fallback_wait_s: float,
        label: str,
        timeout_s: float = 1.2,
    ) -> None:
        """点击后优先走双阶段变化+稳定帧确认（防止半帧残影与盲短 sleep 抢跑），无实屏帧时安全回退。"""
        assert self.driver is not None
        wait_fn = getattr(self.driver, "wait_for_ui_change", None)
        baseline = getattr(self.driver, "last_frame", None)
        if callable(wait_fn) and baseline is not None:
            self.driver.tap(xy, wait_s=0.0, label=label)
            wait_fn(roi, baseline, timeout_s=timeout_s)
            return
        self.driver.tap(xy, wait_s=fallback_wait_s, label=label)
        self.driver.refresh_frame()

    def _ensure_filter_popup(self, want_open: bool, *, label: str, wait_s: float = 0.5) -> str:
        """主筛选弹窗开合幂等 OCR 守卫（检查 (250,140,680,260) 是否含「显示内容」；无 OCR 能力时安全回退直点）。"""
        assert self.driver is not None
        read_popup = getattr(self.driver, "read_filter_popup_text", None)
        if callable(read_popup):
            self.driver.refresh_frame()
            popup_txt = read_popup()
            if popup_txt is not None:
                currently_open = is_filter_popup_open(str(popup_txt))
                if want_open and currently_open:
                    return "already_open_skipped"
                if (not want_open) and (not currently_open):
                    return "already_closed_skipped"
                self._tap_and_wait_roi(
                    LOCK_COORDS["filter_btn"],
                    roi=LOCK_COORDS["filter_popup_guard_roi"],
                    fallback_wait_s=wait_s,
                    label=label,
                    timeout_s=1.2,
                )
                return "opened_by_tap" if want_open else "closed_by_tap"
        self.driver.tap(LOCK_COORDS["filter_btn"], wait_s=wait_s, label=label)
        return "tapped_fallback"

    def _run_filter_step(self, step: dict[str, Any], *, default_wait: float = 0.25) -> None:
        assert self.driver is not None
        st = str(step["step"])
        ws = float(step.get("wait_s", default_wait))
        if st in ("open_filter", "reset_open_filter"):
            self._ensure_filter_popup(True, label=st, wait_s=ws)
        elif st in ("close_filter", "reset_close_filter"):
            self._ensure_filter_popup(False, label=st, wait_s=ws)
        else:
            self.driver.tap(step["xy"], wait_s=ws, label=st)

    def _reset_bag_filter(self) -> None:
        """全批次结束收尾重置背包筛选器回 All，防止残留筛选干扰后续 clean-bag。"""
        if not self._filter_dirty or self.dry_run or self.driver is None:
            return
        for step in build_bag_filter_reset_plan():
            self._run_filter_step(step, default_wait=0.3)
        self._filter_dirty = False
        self._active_filter = None
        self._last_right_main = _UNSET
        self._scrolled_down = False

    def _target_filter_signature(self, target: dict[str, Any]) -> dict[str, Any]:
        gear = str(target.get("gear") or target.get("slot") or "").strip()
        set_key = str(target.get("set") or "").strip()
        main_obj = target.get("main") if isinstance(target.get("main"), dict) else {}
        main_type = str(main_obj.get("type") or target.get("main_type") or "").strip()
        use_set = set_key if set_key in bf.SET_FILTER_COORDS else None
        use_main = (
            main_type
            if (gear in _RIGHT_SIDE_SLOTS and main_type in bf.STAT_FILTER_COORDS)
            else None
        )
        use_sub = select_minimal_substat(target, inventory_items=self.inventory_items) or None
        want_hide_max = should_hide_max_for_target(target)
        return {
            "gear": gear,
            "set": use_set,
            "main": use_main,
            "sub": use_sub,
            "hide_max": want_hide_max,
        }

    def _apply_filter_for_target(self, target: dict[str, Any]) -> None:
        """同 (gear, set) 增量复用筛选态，不重复开关 15 步筛选面板；仅在翻页后同组回顶。"""
        assert self.driver is not None
        sig = self._target_filter_signature(target)
        gear = sig["gear"]
        use_set = sig["set"]
        use_main = sig["main"]
        use_sub = sig["sub"]
        want_hide_max = bool(sig["hide_max"])

        prev = self._active_filter
        if self.reuse_filter_state and prev is not None:
            same_gear = gear == prev["gear"]
            prev_hide_max = prev.get("hide_max")
            need_cb = (prev_hide_max is None) or (want_hide_max != bool(prev_hide_max))
            need_set = use_set != prev["set"]
            supports_main = (gear in _RIGHT_SIDE_SLOTS) or (gear in ("", "All"))
            need_main = supports_main and (use_main != self._last_right_main)
            need_sub = use_sub != prev["sub"]

            if same_gear and not (need_cb or need_set or need_main or need_sub):
                self.filter_reused_count += 1
                if self._scrolled_down:
                    reset_xy = LOCK_COORDS["slot_tabs"].get(gear, LOCK_COORDS["slot_tabs"]["All"])
                    self._tap_and_wait_roi(
                        reset_xy,
                        roi=LOCK_COORDS["grid_roi"],
                        fallback_wait_s=0.35,
                        label=f"slot_tab_top:{gear or 'All'}",
                        timeout_s=1.2,
                    )
                    self._scrolled_down = False
                return

            if not same_gear and gear in LOCK_COORDS["slot_tabs"]:
                self._tap_and_wait_roi(
                    LOCK_COORDS["slot_tabs"][gear],
                    roi=LOCK_COORDS["grid_roi"],
                    fallback_wait_s=0.35,
                    label=f"slot_tab:{gear}",
                    timeout_s=1.2,
                )
                self._scrolled_down = False

            if not (need_cb or need_set or need_main or need_sub):
                self.filter_reused_count += 1
                self._active_filter = {**sig, "hide_max": prev_hide_max}
                if supports_main:
                    self._last_right_main = use_main
                return

            self._ensure_filter_popup(True, label="open_filter", wait_s=0.45)
            synced_hide_max: bool | None = prev_hide_max
            if need_cb:
                cb_res = self._apply_filter_checkboxes_idempotent(
                    want_hide_equipped=True,
                    want_hide_max=want_hide_max,
                )
                if cb_res.get("hide_max") in ("check_unconfirmed", "uncheck_unconfirmed", "unknown_skipped"):
                    synced_hide_max = None
                else:
                    synced_hide_max = bool(self._filter_checkbox_state.get("hide_max", False))
            inc_steps: list[dict[str, Any]] = []
            if need_set:
                inc_steps.append({"step": "open_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.35})
                inc_steps.append({"step": "reset_set_all", "xy": bf.SET_FILTER_COORDS["All"], "wait_s": 0.25})
                if use_set:
                    inc_steps.append({"step": f"set:{use_set}", "xy": bf.SET_FILTER_COORDS[use_set], "wait_s": 0.3})
                inc_steps.append({"step": "close_set_panel", "xy": LOCK_COORDS["set_btn"], "wait_s": 0.3})
            if need_main:
                inc_steps.append({"step": "open_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.35})
                inc_steps.append({"step": "reset_main_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.25})
                if use_main:
                    inc_steps.append({"step": f"main:{use_main}", "xy": bf.STAT_FILTER_COORDS[use_main], "wait_s": 0.3})
                inc_steps.append({"step": "close_main_panel", "xy": LOCK_COORDS["main_stat_btn"], "wait_s": 0.3})
            if need_sub:
                inc_steps.append({"step": "open_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.35})
                inc_steps.append({"step": "reset_sub_all", "xy": bf.STAT_FILTER_COORDS["All"], "wait_s": 0.25})
                if use_sub:
                    inc_steps.append({"step": f"sub:{use_sub}", "xy": bf.STAT_FILTER_COORDS[use_sub], "wait_s": 0.3})
                inc_steps.append({"step": "close_sub_panel", "xy": LOCK_COORDS["substat_btn"], "wait_s": 0.3})
            for step in inc_steps:
                self._run_filter_step(step, default_wait=0.25)
            self._ensure_filter_popup(False, label="close_filter", wait_s=0.45)
            self._filter_dirty = True
            self._active_filter = {**sig, "hide_max": synced_hide_max}
            if supports_main:
                self._last_right_main = use_main
            self._scrolled_down = False
            return

        # 首次初始化（或显式关闭复用）：执行完整筛选计划，复选框严格置于子面板展开之前
        base_plan = build_bag_lock_filter_plan(
            target,
            inventory_items=self.inventory_items,
            hide_equipped=False,
            hide_max=False,
            reset_all=True,
        )
        panel_starts = {"open_set_panel", "open_main_panel", "open_sub_panel", "close_filter"}
        split_idx = next(
            (i for i, s in enumerate(base_plan) if s["step"] in panel_starts),
            len(base_plan),
        )
        pre_panel_steps = base_plan[:split_idx]
        panel_steps = [s for s in base_plan[split_idx:] if s["step"] != "close_filter"]
        close_steps = [s for s in base_plan[split_idx:] if s["step"] == "close_filter"]

        for step in pre_panel_steps:
            self._run_filter_step(step, default_wait=0.25)

        cb_init_res = self._apply_filter_checkboxes_idempotent(
            want_hide_equipped=True,
            want_hide_max=want_hide_max,
        )
        init_hide_max: bool | None = (
            None
            if cb_init_res.get("hide_max") in ("check_unconfirmed", "uncheck_unconfirmed", "unknown_skipped")
            else bool(self._filter_checkbox_state.get("hide_max", False))
        )

        for step in panel_steps:
            self._run_filter_step(step, default_wait=0.25)

        if close_steps:
            for step in close_steps:
                self._run_filter_step(step, default_wait=0.45)
        else:
            self._ensure_filter_popup(False, label="close_filter", wait_s=0.45)
        self._filter_dirty = True
        self._active_filter = {**sig, "hide_max": init_hide_max}
        if (gear in _RIGHT_SIDE_SLOTS) or (gear in ("", "All")):
            self._last_right_main = use_main
        self._scrolled_down = False

    def _resolve_page_cell_groups(
        self,
        target: dict[str, Any],
        grid_cells: list[tuple[int, int]],
    ) -> tuple[list[int], list[int]]:
        """单帧 4x4 预筛（0 漏检）：返回 (priority_idx, fallback_idx)，命中即停、未命中顺延扫回退格不丢弃。"""
        all_indices = list(range(len(grid_cells)))
        if not self.enable_grid_prescan or self.driver is None:
            return all_indices, []
        prescan_fn = getattr(self.driver, "prescan_detail_grid_cells", None)
        if not callable(prescan_fn):
            return all_indices, []
        self.driver.refresh_frame()
        summaries = [
            s for s in prescan_fn()
            if isinstance(s, dict) and 0 <= int(s.get("cell_index", -1)) < len(grid_cells)
        ]
        if not summaries:
            return all_indices, []
        non_empty = [
            s for s in summaries
            if not bool(s.get("empty", False)) and str(s.get("rank_color") or "") != "empty"
        ]
        # 全格判空时安全回退全页扫描防暗帧/主题色差异导致漏检
        if not non_empty:
            return all_indices, []
        empty_skipped = max(0, len(grid_cells) - len(non_empty))
        target_rank = str(target.get("rank") or "").strip()
        rank_matched = [
            s for s in non_empty
            if (not target_rank) or str(s.get("rank_color") or "unknown").strip() in (target_rank, "unknown", "")
        ]
        # 若同品格为空（防品质左边框误判），安全回退全部非空格，绝不返回空列表导致 0 探测漏检
        if not rank_matched:
            self.prescan_skipped_cells += empty_skipped
            return [int(s["cell_index"]) for s in non_empty], []
        wrong_rank_skipped = max(0, len(non_empty) - len(rank_matched))
        self.prescan_skipped_cells += empty_skipped + wrong_rank_skipped

        raw_es = target.get("es") if target.get("es") is not None else target.get("official_score")
        target_es = float(raw_es) if raw_es is not None else None
        tol = max(0.0, float(self.quick_score_tolerance))
        priority_scored: list[tuple[float, int]] = []
        fallback_non_empty: list[int] = []
        for s in rank_matched:
            idx = int(s["cell_index"])
            sc_raw = s.get("score")
            if target_es is not None and sc_raw is not None:
                diff = abs(float(sc_raw) - target_es)
                if diff <= tol:
                    priority_scored.append((diff, idx))
                else:
                    fallback_non_empty.append(idx)
            else:
                priority_scored.append((tol * 0.5, idx))
        priority_scored.sort(key=lambda pair: (pair[0], pair[1]))
        priority_idx = [idx for _, idx in priority_scored]
        if not priority_idx:
            return fallback_non_empty, []
        return priority_idx, fallback_non_empty

    def _verify_current_card_two_stage(self, target: dict[str, Any]) -> dict[str, Any]:
        """两段式详情卡核验：14ms 头栏+官分(±4容差)快拒 -> 收紧区 scale=2，任意失配均回退全卡 scale=2 复核防裁切漏检。"""
        assert self.driver is not None
        quick_fn = getattr(self.driver, "read_card_quick_probe", None)
        if callable(quick_fn):
            probe = quick_fn()
            if isinstance(probe, dict):
                q_ok, q_reason = fd.quick_check_card_header_score(
                    target,
                    str(probe.get("header") or ""),
                    str(probe.get("score") or ""),
                    score_tolerance=self.quick_score_tolerance,
                )
                if not q_ok:
                    self.quick_rejected_cells += 1
                    return {
                        "matched": False,
                        "quick_rejected": True,
                        "reasons": [q_reason],
                    }

        self.full_ocr_calls += 1
        tight_fn = getattr(self.driver, "read_card_tight_text", None)
        read_card_fn = getattr(self.driver, "read_card_text", None)
        if callable(tight_fn):
            try:
                tight_text = str(tight_fn() or "")
            except (ImportError, RuntimeError, ValueError, KeyError, OSError):
                tight_text = ""
            if tight_text:
                check = verify_left_card_quintuple(target, tight_text)
                if check["matched"]:
                    return check
            # Stage-1 已通过但固定行微裁失配或异常：统一回退完整详情卡复核一次再判拒
            full_text = str(
                (read_card_fn() if callable(read_card_fn) else self.driver.read_left_card_text()) or ""
            )
            return verify_left_card_quintuple(target, full_text)

        card_text = read_card_fn() if callable(read_card_fn) else self.driver.read_left_card_text()
        return verify_left_card_quintuple(target, card_text)

    def _locate_target_in_bag(self, target: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
        assert self.driver is not None
        self._apply_filter_for_target(target)

        grid_cells = _default_grid_cells()
        mismatch_log: list[dict[str, Any]] = []
        sw = LOCK_COORDS["grid_swipe_down"]

        for page in range(self.max_grid_pages):
            priority_idx, fallback_idx = self._resolve_page_cell_groups(target, grid_cells)
            for scan_group in (priority_idx, fallback_idx):
                for idx in scan_group:
                    xy = grid_cells[idx]
                    self._tap_and_wait_roi(
                        xy,
                        roi=LOCK_COORDS["card_roi"],
                        fallback_wait_s=0.12,
                        label=f"bag_cell_p{page}_i{idx}",
                        timeout_s=1.2,
                    )
                    check = self._verify_current_card_two_stage(target)
                    if check["matched"]:
                        if scan_group is priority_idx and fallback_idx:
                            self.prescan_skipped_cells += len(fallback_idx)
                        return True, mismatch_log
                    mismatch_log.append({
                        "page": page,
                        "cell_index": idx,
                        "quick_rejected": bool(check.get("quick_rejected", False)),
                        "reasons": check["reasons"],
                    })
            if page + 1 < self.max_grid_pages:
                wait_fn = getattr(self.driver, "wait_for_ui_change", None)
                baseline = getattr(self.driver, "last_frame", None)
                if callable(wait_fn) and baseline is not None:
                    self.driver.swipe(
                        (sw[0], sw[1]),
                        (sw[2], sw[3]),
                        duration_ms=sw[4],
                        wait_s=0.0,
                        label="bag_next_page",
                    )
                    wait_fn(fd.END_OF_LIST_GRID_ROI, baseline, timeout_s=1.4)
                else:
                    self.driver.swipe(
                        (sw[0], sw[1]),
                        (sw[2], sw[3]),
                        duration_ms=sw[4],
                        wait_s=0.25,
                        label="bag_next_page",
                    )
                    if baseline is not None:
                        self.driver.refresh_frame()
                after_frame = getattr(self.driver, "last_frame", None)
                if fd.is_grid_swipe_at_end(baseline, after_frame):
                    break
                self._scrolled_down = True
        return False, mismatch_log

    def _verify_and_toggle_lock(self, target: dict[str, Any]) -> dict[str, Any]:
        assert self.driver is not None
        before = detect_lock_icon_state(self.driver.read_lock_icon_crop())
        if before["state"] == "unknown":
            raise LockSafetyError(
                "LOCK_STATE_UNKNOWN",
                f"装备 {target['id']} 锁图标状态为 unknown（像素={before}），Fail-Closed 熔断禁止盲点。",
                {"id": target["id"], "pixel_probe": before},
            )
        if before["state"] == self.desired_state:
            return {
                "id": target["id"],
                "set_zh": target["set_zh"],
                "gear_zh": target["gear_zh"],
                "status": "already_in_target_state",
                "state_before": before["state"],
                "state_after": before["state"],
                "tapped_lock": False,
                "pixel_before": before,
                "pixel_after": before,
            }

        self.driver.tap(LOCK_COORDS["lock_btn"], wait_s=0.12, label=f"toggle_{self.action}:{target['id']}")
        last_probe: dict[str, Any] = dict(before)

        def _flipped() -> bool:
            nonlocal last_probe
            last_probe = detect_lock_icon_state(self.driver.read_lock_icon_crop())
            return last_probe["state"] == self.desired_state

        ok = fd.wait_until(
            _flipped,
            timeout=self.poll_timeout_s,
            interval=self.poll_interval_s,
            on_poll=self.driver.refresh_frame,
            max_polls=self.max_verify_polls,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        )
        if not ok:
            raise LockSafetyError(
                "LOCK_VERIFY_FAILED",
                (
                    f"装备 {target['id']} 点击锁按钮后回读未翻转为 {self.desired_state} "
                    f"(before={before['state']}, after={last_probe['state']})，Fail-Closed 熔断。"
                ),
                {"id": target["id"], "before": before, "after": last_probe},
            )
        return {
            "id": target["id"],
            "set_zh": target["set_zh"],
            "gear_zh": target["gear_zh"],
            "status": "toggled_confirmed",
            "state_before": before["state"],
            "state_after": last_probe["state"],
            "tapped_lock": True,
            "pixel_before": before,
            "pixel_after": last_probe,
        }

    def run(self) -> dict[str, Any]:
        validate_unlock_confirmation(self.action, self.confirm_unlock, self.dry_run)
        if self.action == "unlock" and self.dry_run and not self.confirm_unlock:
            self.warnings.append("当前为 --unlock 预演模式；实机执行时必须额外传 --confirm-unlock 双重确认。")

        if self.dry_run:
            for idx, target in enumerate(self.targets, 1):
                self._emit_progress({
                    "event": "dry_run_plan",
                    "index": idx,
                    "total": len(self.targets),
                    "id": target["id"],
                    "action": self.action,
                    "set_zh": target["set_zh"],
                    "gear_zh": target["gear_zh"],
                    "i8_category": target.get("i8_category", ""),
                    "minimal_substat": select_minimal_substat(target, inventory_items=self.inventory_items),
                })
            report = self._build_report("dry_run_ok")
            self._persist_summary(report)
            return report

        if self.driver is None:
            raise LockSafetyError("DRIVER_MISSING", "执行模式(--execute)缺少可用 LockDriver 实例。")

        checkpoint = load_lock_checkpoint(self.checkpoint_path) if self.checkpoint_path else {
            "schema_version": LOCK_SCHEMA_VERSION,
            "action": self.action,
            "completed_ids": [],
            "skipped_not_found_ids": [],
            "records": {},
        }
        checkpoint["action"] = self.action
        done_ids = set(str(x) for x in checkpoint.get("completed_ids", []))

        try:
            self.driver.verify_environment()
            ordered_targets = (
                group_lock_targets(self.targets, inventory_items=self.inventory_items)
                if self.group_by_gear_set
                else list(self.targets)
            )
            total = len(ordered_targets)
            for idx, target in enumerate(ordered_targets, 1):
                tid = str(target["id"])
                if tid in done_ids:
                    self.skipped_checkpoint.append(tid)
                    self._emit_progress({
                        "event": "skipped_checkpoint",
                        "index": idx,
                        "total": total,
                        "id": tid,
                        "action": self.action,
                    })
                    continue

                found, mismatches = self._locate_target_in_bag(target)
                if not found:
                    rec = {
                        "id": tid,
                        "set_zh": target["set_zh"],
                        "gear_zh": target["gear_zh"],
                        "status": "not_found_quintuple_mismatch",
                        "tiles_checked": len(mismatches),
                        "last_reasons": mismatches[-1]["reasons"] if mismatches else [],
                    }
                    self.skipped_not_found.append(rec)
                    if tid not in checkpoint["skipped_not_found_ids"]:
                        checkpoint["skipped_not_found_ids"].append(tid)
                    checkpoint["records"][tid] = rec
                    if self.checkpoint_path:
                        save_lock_checkpoint(self.checkpoint_path, checkpoint)
                    self._emit_progress({
                        "event": "skipped_not_found",
                        "index": idx,
                        "total": total,
                        **rec,
                    })
                    continue

                res = self._verify_and_toggle_lock(target)
                if res["status"] == "already_in_target_state":
                    self.already_in_state.append(res)
                else:
                    self.completed.append(res)
                done_ids.add(tid)
                if tid not in checkpoint["completed_ids"]:
                    checkpoint["completed_ids"].append(tid)
                checkpoint["records"][tid] = res
                if self.checkpoint_path:
                    save_lock_checkpoint(self.checkpoint_path, checkpoint)
                self._emit_progress({
                    "event": res["status"],
                    "index": idx,
                    "total": total,
                    **res,
                })
            self._reset_bag_filter()
        except LockSafetyError as exc:
            err_obj = {"code": exc.code, "message": exc.message, "details": exc.details}
            if self.checkpoint_path:
                save_lock_checkpoint(self.checkpoint_path, checkpoint)
            self._emit_progress({"event": "aborted", "error": err_obj})
            report = self._build_report("aborted", error=err_obj)
            self._persist_summary(report)
            raise

        report = self._build_report("completed")
        self._persist_summary(report)
        return report


def format_lock_summary(report: dict[str, Any]) -> str:
    """格式化全简体中文上锁/解锁预演或执行明细表。"""
    action_zh = "批量上锁" if report.get("action") == "lock" else "安全解锁"
    lines = [
        f"=== 装备按 ID {action_zh}报告 [{str(report.get('mode', '')).upper()}] ===",
        (
            f"状态: {report.get('status')} | 规则: v{report.get('rule_version', ge.RULE_VERSION)} | "
            f"目标态: {report.get('desired_state')} | 计划: {report.get('planned_count', 0)} 件 | "
            f"已完成: {report.get('completed_count', 0)} 件 | 已在目标态: {report.get('already_in_state_count', 0)} 件 | "
            f"断点跳过: {report.get('skipped_checkpoint_count', 0)} 件 | 未命中跳过: {report.get('skipped_not_found_count', 0)} 件"
        ),
    ]
    if report.get("i8_summary"):
        i8 = report["i8_summary"]
        cats = i8.get("counts_by_category") or {}
        cat_desc = ", ".join(
            f"{I8_BOUNDARY_CATEGORIES[k]['label_zh']}={cats.get(k, 0)}"
            for k in I8_BOUNDARY_CATEGORIES
        )
        lines.append(
            f"I8 边界筛查 (阶段={i8.get('account_stage')}, 已锁跳过={i8.get('already_locked_i8_count', 0)}): {cat_desc}"
        )
    for w in report.get("warnings") or ():
        lines.append(f"⚠️ 警告: {w}")
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code')}] {err.get('message')}")

    lines.extend([
        "",
        "| ID | 套装·部位 | 品质/等级/强化 | 主属性 | 副属性 | ES/速 | 分类/原因 | 拟动作 |",
        "| :--- | :--- | :---: | :--- | :--- | :---: | :--- | :---: |",
    ])
    for t in report.get("targets") or ():
        subs_str = " / ".join(
            f"{ge.STAT_ZH.get(s['type'], s['type'])} {s['value']}"
            for s in (t.get("substats") or ())
        )
        main_obj = t.get("main") or {}
        main_str = f"{t.get('main_zh', main_obj.get('type', ''))} {main_obj.get('value', '')}"
        reason_str = t.get("i8_label_zh") or t.get("verdict") or "显式 ID 指定"
        lines.append(
            f"| {t['id']} | {t['set_zh']}·{t['gear_zh']} | "
            f"{t.get('rank_zh', '')} Lv{t.get('level', 85)} +{t.get('enhance', 0)} | "
            f"{main_str} | {subs_str} | {t.get('es', 0)}/{t.get('spd', 0)} | {reason_str} | {action_zh} |"
        )
    if report.get("mode") == "dry-run":
        lines.append("")
        if report.get("action") == "unlock":
            lines.append("提示：当前为 --dry-run 预演模式（0 点击）；实机解锁须同时加 --unlock --confirm-unlock --execute。")
        else:
            lines.append("提示：当前为 --dry-run 预演模式（0 点击）；确认无误后加 --execute 执行实机上锁。")
    return "\n".join(lines)


def write_lock_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
    """落盘结构化审计 JSON 与同步 Markdown 明细表。"""
    abs_json = _atomic_write_json(json_path, report)
    if not md_path:
        stem, ext = os.path.splitext(abs_json)
        md_path = f"{stem}.md" if ext.lower() == ".json" else f"{abs_json}.md"
    abs_md = os.path.abspath(md_path)
    mdir = os.path.dirname(abs_md)
    if mdir:
        os.makedirs(mdir, exist_ok=True)
    with open(abs_md, "w", encoding="utf-8") as fh:
        fh.write(format_lock_summary(report) + "\n")
    return abs_json, abs_md


def register_lock_subparser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 lock 子命令解析器。"""
    p = sub.add_parser(
        "lock",
        help="清包前按 ID 自动上锁 / 安全解锁状态机（支持 --auto-i8 边界保护、五元组核验与三态锁像素守卫，默认 --dry-run）",
    )
    p.add_argument("--ids", default="", help="逗号分隔装备 ID 列表（配合 --export 补全五元组元数据）")
    p.add_argument("--ids-file", dest="ids_file", default="", help="目标装备 ID 列表或明细对象 JSON 文件路径")
    p.add_argument("--export", default="", help="Fribbels 导出 JSON 路径（留空读 E7_EXPORT_JSON）")
    p.add_argument("--json", default="", help="--export 别名")
    p.add_argument("--auto-i8", dest="auto_i8", action="store_true", help="自动调用 gear_eval.evaluate_batch 筛出 I8 四类必锁未锁边界件")
    p.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="", help="可选显式账号阶段（留空自动推导）")
    p.add_argument("--location", choices=["bag", "vault", "all"], default="bag", help="--auto-i8 筛查位置（默认 bag）")
    p.add_argument("--unlock", action="store_true", help="切换为安全解锁模式（实机执行必须额外带 --confirm-unlock）")
    p.add_argument("--confirm-unlock", dest="confirm_unlock", action="store_true", help="解锁双重确认开关（防误解锁极品装备）")
    p.add_argument("--checkpoint", default="", help="断点续跑 checkpoint JSON 路径")
    p.add_argument("--audit-jsonl", dest="audit_jsonl", default="", help="每件实时追加审计 JSONL 路径")
    p.add_argument("--audit-log", dest="audit_log", default="", help="汇总审计报告 JSON 路径（同步写 .md）")
    p.add_argument("--max-pages", dest="max_pages", type=int, default=3, help="背包网格最大翻页数（默认 3）")
    for flag in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--rules"):
        p.add_argument(flag, default="")
    p.add_argument("--dry-run", dest="dry_run", action="store_true")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--json-out", dest="json_out", action="store_true")
    return p


def run_lock_cli(args: Any) -> int:
    """e7_cli.py lock 子命令主入口（默认 --dry-run 严格 0 点击，显式 --execute 才实机执行）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    action = "unlock" if bool(getattr(args, "unlock", False)) else "lock"
    confirm_unlock = bool(getattr(args, "confirm_unlock", False))
    export_path = str(getattr(args, "export", "") or getattr(args, "json", "") or "").strip()
    if not export_path:
        export_path = os.environ.get("E7_EXPORT_JSON", "").strip()
    ids_raw = str(getattr(args, "ids", "") or "").strip()
    ids_file = str(getattr(args, "ids_file", "") or "").strip()
    auto_i8 = bool(getattr(args, "auto_i8", False))
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    audit_jsonl = str(getattr(args, "audit_jsonl", "") or "").strip()
    checkpoint = str(getattr(args, "checkpoint", "") or "").strip()

    driver: LockDriver | None = None
    try:
        validate_unlock_confirmation(action, confirm_unlock, dry_run)
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        loaded = load_lock_targets(
            ids=ids_raw,
            ids_file=ids_file,
            export_path=export_path,
            auto_i8=auto_i8,
            stage=str(getattr(args, "stage", "") or ""),
            location=str(getattr(args, "location", "bag") or "bag"),
            action=action,
            rules=rules,
        )
        if not dry_run:
            inst_raw = getattr(args, "nemu_instance_id", None)
            driver = AdbLockDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                nemu_folder=str(getattr(args, "nemu_folder", "") or ""),
                nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
                out_dir=out_dir,
            )
        sm = LockStateMachine(
            loaded["targets"],
            driver=driver,
            action=action,
            confirm_unlock=confirm_unlock,
            dry_run=dry_run,
            inventory_items=loaded["inventory_items"],
            checkpoint_path=checkpoint,
            audit_jsonl=audit_jsonl,
            out_dir=out_dir,
            audit_log=audit_log,
            max_grid_pages=int(getattr(args, "max_pages", 3) or 3),
            i8_summary=loaded["i8_summary"],
        )
        report = sm.run()
    except (LockSafetyError, ValueError, FileNotFoundError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        close_fn = getattr(driver, "close", None)
        if callable(close_fn):
            close_fn()

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_lock_summary(report))
    return 0


def _build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》按 ID 自动上锁 / 安全解锁独立 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_lock_subparser(sub)
    return parser


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("lock", "-h", "--help"):
        argv = ["lock", *argv]
    sys.exit(run_lock_cli(_build_standalone_parser().parse_args(argv)))
