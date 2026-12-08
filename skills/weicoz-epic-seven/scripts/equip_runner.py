#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中高性能全自动换装确定性状态机（v1.6.0）。

核心架构：
1. 截屏与触控：优先 MuMu 12/15 nemu_ipc 共享内存零落盘截屏（~11ms，失败自动降级 adb）+ 持久 adb shell 管道（~36ms/tap）。
2. 极速 OCR：固定单行区 ocr_single_line（~10ms）+ 左卡 0.2ms NumPy 亮带切行批量 ocr_lines（~150ms）+ 2x 重扫/full OCR 兜底。
3. 零惯性选人：固定 8 行批量 ocr_lines + Tap-to-Advance 底部点卡居中翻 5 行 + <=3 字短名未识别槽位探针。
4. 状态化六重筛选：套装不变直接跳过、主/副属性单选自动关闭+视觉关闭等待、最长公共前缀 k + 3->k 逆序清 All 防左移 + best_minimal_subs。
5. 三重零风险硬门禁：默认 --dry-run、确认按钮 OCR+金币像素双锁、确认前后 0 金币实耗核对、单槽失败整人重置退出、双格式断点续跑。
"""
from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import batch_enhancer as be
import gear_eval as ge
import reforge_runner as rf
import regear_report as rr

try:
    import cv2  # type: ignore
except ImportError:
    cv2 = None  # type: ignore

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

EQUIP_SCHEMA_VERSION: str = "1.6.1"
CHECKPOINT_SCHEMA_VERSION: str = "1.6"
CONFIRM_BUTTON_REQUIRED_KEYWORD: str = "更换装备"
CONFIRM_BUTTON_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
MAX_HERO_LIST_PAGES: int = 10
MAX_BUCKET_WALK_STEPS: int = 24
HERO_WHEEL_STEP_NEXT_XY: tuple[int, int] = (1100, 335)
MAX_GRID_PAGES: int = 3
MAX_GRID_CELLS: int = 30
RIGHT_SIDE_SLOTS: frozenset[str] = frozenset({"Necklace", "Ring", "Boots"})
HERO_LIST_SLOT_YS: tuple[int, ...] = (145, 204, 263, 325, 387, 447, 507, 567)
HERO_LIST_PROBE_YS: tuple[int, ...] = (263, 325, 387, 447, 507, 567, 145, 204)
HERO_LIST_ADVANCE_YS: tuple[int, ...] = (567, 507, 447, 387, 325)
HERO_LIST_PROBE_X: int = 1100
HERO_LIST_PROBE_Y_OFFSET: int = 10
HERO_LIST_PROBE_TOLERANCE_PX: int = 22
GOLD_COIN_MIN_PIXELS: int = 45
GOLD_RE = re.compile(r"(\d[\d,]{4,})")
_VALUE_TOKEN_RE = re.compile(r"\d+(?:,\d+)*(?:[%％])?")
_NONZERO_DIGIT_RE = re.compile(r"[1-9]\d*,?\d*")
_BAND_MIN_BRIGHT: int = 125
_BAND_MIN_COLS: int = 4
_BAND_MIN_HEIGHT: int = 8
_BAND_Y_START: int = 242
_BAND_Y_END: int = 545
_BAND_X_START: int = 45
_BAND_X_END: int = 350

# 1280x720 国际服简中英雄页内置筛选抽屉与轮盘固定槽位标定坐标
HERO_FILTER_COORDS: dict[str, Any] = {
    "drawer_btn": (1148, 92),
    "attribute_y": 201,
    "attributes": {
        "all": (472, 201),
        "fire": (542, 201),
        "ice": (609, 201),
        "wind": (676, 201),
        "light": (743, 201),
        "dark": (811, 201),
    },
    "class_y": 296,
    "classes": {
        "all": (471, 296),
        "warrior": (542, 296),
        "knight": (609, 296),
        "assassin": (676, 296),
        "ranger": (743, 296),
        "mage": (811, 296),
        "manauser": (878, 296),
    },
    "grade_y": 390,
    "grades": {
        "all": (472, 390),
        "6": (542, 390),
        "5": (609, 390),
        "4": (676, 390),
        "3": (743, 390),
    },
    "hero_list_roi": (970, 120, 1265, 635),
    "hero_list_slot_ys": HERO_LIST_SLOT_YS,
    "hero_list_strip_x": (1005, 1260),
    "hero_list_strip_half_h": 18,
    "hero_list_probe_ys": HERO_LIST_PROBE_YS,
    "hero_list_advance_ys": HERO_LIST_ADVANCE_YS,
    "hero_list_probe_x": HERO_LIST_PROBE_X,
    "hero_list_probe_y_offset": HERO_LIST_PROBE_Y_OFFSET,
    "hero_list_probe_tolerance_px": HERO_LIST_PROBE_TOLERANCE_PX,
    "hero_title_roi": (60, 14, 290, 54),
    "manage_equip_btn_text_roi": (520, 662, 635, 702),
    "equipment_tab": (42, 172),
    "manage_equip_btn": (575, 665),
}

# 1280x720 管理装备页套装多选弹层坐标（多选不自动关闭：All -> 目标套装 -> (450, 100) 关闭）
EQUIP_SET_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (179, 166),
    "AttackSet": (227, 218),
    "DefenseSet": (527, 218),
    "HealthSet": (238, 272),
    "SpeedSet": (528, 272),
    "CriticalSet": (228, 325),
    "DestructionSet": (526, 323),
    "HitSet": (227, 377),
    "ResistSet": (527, 377),
    "LifestealSet": (227, 430),
    "CounterSet": (527, 430),
    "UnitySet": (227, 484),
    "ImmunitySet": (528, 484),
    "RageSet": (228, 536),
    "PenetrationSet": (527, 536),
    "RevengeSet": (227, 590),
    "InjurySet": (528, 590),
    "ProtectionSet": (208, 640),
    "TorrentSet": (528, 640),
}

# 1280x720 管理装备页主/副属性单选弹层坐标（点中后自动关闭；配合视觉关闭等待防重排竞态）
EQUIP_STAT_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (697, 269),
    "HealthPercent": (1042, 269),
    "Attack": (710, 318),
    "Speed": (1005, 316),
    "Defense": (711, 366),
    "CriticalHitChancePercent": (1018, 365),
    "Health": (711, 413),
    "CriticalHitDamagePercent": (1029, 414),
    "AttackPercent": (734, 462),
    "EffectivenessPercent": (1010, 460),
    "DefensePercent": (735, 509),
    "EffectResistancePercent": (1028, 509),
}

# 1280x720 管理装备页六重筛选、5x3 网格、单行极速 OCR 区与三重门禁实机标定坐标
EQUIP_COORDS: dict[str, Any] = {
    "slot_tabs": {
        "Weapon": (762, 104),
        "Helmet": (822, 104),
        "Armor": (882, 104),
        "Necklace": (942, 104),
        "Ring": (1002, 104),
        "Boots": (1062, 104),
    },
    "page_title_roi": (60, 14, 290, 54),
    "gold_roi": (718, 14, 875, 52),
    "gold_roi_fallback": (728, 14, 875, 52),
    "sort_text_roi": (1142, 88, 1238, 120),
    "sort_dropdown": (1160, 104),
    "sort_by_score": (1017, 392),
    "filter_btns": {
        "set": (795, 166),
        "main": (795, 213),
        "sub1": (995, 166),
        "sub2": (995, 213),
        "sub3": (1165, 166),
        "sub4": (1165, 213),
    },
    "set_popup_close_safe": (450, 100),
    "filter_popup_close_safe": (450, 100),
    "stat_popup_check_roi": (620, 248, 1160, 290),
    "grid_xs": (780, 882, 984, 1086, 1188),
    "grid_ys": (310, 445, 580),
    "grid_swipe_down": (984, 570, 984, 290, 300),
    "gear_card_roi": (20, 215, 365, 560),
    "substat_rescan_roi": (220, 295, 360, 445),
    "reset_btn": (415, 670),
    "change_gear_btn": (1136, 670),
    "confirm_btn_roi": (670, 500, 870, 560),
    "cancel_btn": (532, 528),
    "confirm_btn": (769, 529),
    "exit_manage_btn": (28, 35),
}

# 官方简中游戏内左侧装备详情卡可能出现的套装全称与简称别名
SET_CARD_ZH_ALIASES: dict[str, tuple[str, ...]] = {
    "AttackSet": ("攻击套装", "攻击套"),
    "DefenseSet": ("防御套装", "防御套"),
    "HealthSet": ("生命值套装", "生命套装", "生命套"),
    "SpeedSet": ("速度套装", "速度套"),
    "CriticalSet": ("暴击套装", "暴击套"),
    "DestructionSet": ("破灭套装", "毁灭套装", "毁灭套"),
    "HitSet": ("命中套装", "命中套"),
    "ResistSet": ("抵抗套装", "抗性套装", "抗性套"),
    "LifestealSet": ("吸血套装", "吸血套"),
    "CounterSet": ("反击套装", "反击套"),
    "UnitySet": ("夹攻套装", "夹攻套"),
    "ImmunitySet": ("免疫套装", "免疫套"),
    "RageSet": ("愤怒套装", "愤怒套"),
    "PenetrationSet": ("穿透套装", "穿透套"),
    "RevengeSet": ("复仇套装", "复仇套"),
    "InjurySet": ("伤口套装", "伤痕套装", "伤痕套"),
    "ProtectionSet": ("守护套装", "守护套"),
    "TorrentSet": ("激流套装", "激流套"),
    "ReversalSet": ("逆转套装", "逆转套", "反转套装"),
    "RiposteSet": ("反制套装", "反制套", "回击套装"),
    "FervorSet": ("全力套装", "全力套", "狂热套装", "狂热套"),
    "WeakeningSet": ("弱化套装", "弱化套"),
    "WarfareSet": ("交战套装", "交战套"),
    "PursuitSet": ("追击套装", "追击套"),
}

_ATTRIBUTE_ALIASES: dict[str, str] = {
    "fire": "fire",
    "flame": "fire",
    "火": "fire",
    "火系": "fire",
    "ice": "ice",
    "water": "ice",
    "frost": "ice",
    "水": "ice",
    "水系": "ice",
    "冰": "ice",
    "wind": "wind",
    "earth": "wind",
    "nature": "wind",
    "木": "wind",
    "木系": "wind",
    "自然": "wind",
    "light": "light",
    "光": "light",
    "光系": "light",
    "光明": "light",
    "dark": "dark",
    "暗": "dark",
    "暗系": "dark",
    "黑暗": "dark",
}

_CLASS_ALIASES: dict[str, str] = {
    "warrior": "warrior",
    "战士": "warrior",
    "knight": "knight",
    "骑士": "knight",
    "assassin": "assassin",
    "thief": "assassin",
    "盗贼": "assassin",
    "刺客": "assassin",
    "ranger": "ranger",
    "射手": "ranger",
    "mage": "mage",
    "魔导师": "mage",
    "法师": "mage",
    "manauser": "manauser",
    "soulweaver": "manauser",
    "soul_weaver": "manauser",
    "soul-weaver": "manauser",
    "精灵师": "manauser",
}

_EXTRA_HERO_ZH: dict[str, str] = {
    "Savior Adin": "救援者艾庭",
    "Adin": "艾庭",
    "Mediator Kawerik": "协调者卡威利",
    "Belian": "伯里安",
    "Commander Pavel": "司令官帕贝尔",
    "Yulha": "律荷",
    "Charles": "查尔斯",
    "Violet": "菲奥雷托",
    "Emilia": "爱蜜莉雅",
    "Ray": "雷伊",
    "Apocalypse Ravi": "末日萝菲",
    "General Purrgis": "大将法济斯",
    "Sharun": "莎伦",
    "Choux": "小泡芙",
    "Lethe": "丽希",
    "Lua": "路雅",
    "Byblis": "维波里丝",
}

# 游戏内官方简中显示名与 Fribbels 译名通用别名兜底映射（支持单向/多别名匹配）
HERO_ZH_ALIASES: dict[str, tuple[str, ...]] = {
    "伯里安": ("伯里安", "贝莉安"),
    "菲奥雷托": ("菲奥雷托", "维奥莱特"),
    "维波里丝": ("维波里丝", "比布丽丝"),
    "路雅": ("路雅", "露亚"),
    "大将法济斯": ("大将法济斯", "大将法尔吉斯"),
    "司令官帕贝尔": ("司令官帕贝尔", "指挥官帕贝尔"),
}


class EquipSafetyError(RuntimeError):
    """自动换装硬门禁 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _atomic_write_json(path: str, payload: Any) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".equip_tmp_", suffix=".json", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return abs_path


def _norm_key(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip()).lower()


def _norm_tok(s: str) -> str:
    return re.sub(r"[\s,，　]+", "", str(s or ""))


def _clean_ocr_text(text: str) -> str:
    return re.sub(r"[\s·•・\-_|:：,，.。/\\()（）\[\]【】]+", "", str(text or "")).strip()


def _safe_num(val: Any) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _normalize_attribute(raw: Any) -> str | None:
    tok = _norm_key(raw)
    return _ATTRIBUTE_ALIASES.get(tok) if tok else None


def _normalize_class(raw: Any) -> str | None:
    tok = _norm_key(raw).replace(" ", "")
    return _CLASS_ALIASES.get(tok) if tok else None


def _normalize_grade(raw: Any) -> str | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        n = int(str(raw).strip().rstrip("★*星"))
    except (TypeError, ValueError):
        return None
    return str(n) if n in (3, 4, 5, 6) else None


def _parse_wave_filter(raw: str | Iterable[Any] | None) -> tuple[set[str], set[int]]:
    """同时支持精确波次名（如 Wave1-T0,Blessing）与数字波次（如 1,2）。"""
    if raw is None:
        return set(), set()
    if isinstance(raw, str):
        if not raw.strip():
            return set(), set()
        tokens = [t.strip() for t in re.split(r"[,;，；]+", raw) if t.strip()]
    else:
        tokens = [str(x).strip() for x in raw if str(x).strip()]
    exact_names: set[str] = set()
    wave_nums: set[int] = set()
    for tok in tokens:
        exact_names.add(_norm_key(tok))
        if re.fullmatch(r"(?:wave\s*)?\d+", tok, re.IGNORECASE):
            m = re.search(r"\d+", tok)
            if m:
                wave_nums.add(int(m.group(0)))
    return exact_names, wave_nums


def _wave_matches(hero_wave: Any, exact_names: set[str], wave_nums: set[int]) -> bool:
    if not exact_names and not wave_nums:
        return True
    if hero_wave is None:
        return False
    wnorm = _norm_key(hero_wave)
    if wnorm in exact_names:
        return True
    if wave_nums:
        m = re.search(r"\d+", str(hero_wave))
        if m and int(m.group(0)) in wave_nums:
            return True
    return False


def _parse_only_filter(raw: str | Iterable[Any] | None) -> set[str]:
    if raw is None:
        return set()
    if isinstance(raw, str):
        if not raw.strip():
            return set()
        tokens = [t.strip() for t in re.split(r"[,;，；]+", raw) if t.strip()]
    else:
        tokens = [str(x).strip() for x in raw if str(x).strip()]
    return {_norm_key(t) for t in tokens if t}


def _probe_fribbels_resource(fribbels_dir: str, rel_candidates: tuple[str, ...]) -> str:
    base = str(fribbels_dir or "").strip()
    if not base:
        return ""
    for rel in rel_candidates:
        cand = os.path.join(base, rel)
        if os.path.isfile(cand):
            return cand
    return ""


def _resolve_nemu_folder(nemu_folder: str = "", adb_path: str = "") -> str:
    explicit = (nemu_folder or os.environ.get("E7_NEMU_FOLDER", "")).strip()
    if explicit and ac.resolve_nemu_dll(explicit):
        return explicit
    adb_str = (adb_path or os.environ.get("E7_ADB_PATH", "")).strip()
    if adb_str and os.path.sep in adb_str or ("/" in adb_str):
        cur = os.path.dirname(os.path.abspath(adb_str))
        for _ in range(3):
            if cur and ac.resolve_nemu_dll(cur):
                return cur
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
    return explicit


def load_herodata_index(herodata: dict[str, Any] | list[Any] | str | None) -> dict[str, dict[str, Any]]:
    """加载并索引 Fribbels herodata.json（支持路径、字典或列表格式）。"""
    data: Any = herodata
    if isinstance(herodata, str):
        path = herodata.strip()
        if not path:
            return {}
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    idx: dict[str, dict[str, Any]] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if not isinstance(v, dict):
                continue
            entry = dict(v)
            entry.setdefault("name", k)
            for key_cand in (k, entry.get("name"), entry.get("code"), entry.get("id")):
                nk = _norm_key(key_cand)
                if nk:
                    idx[nk] = entry
    elif isinstance(data, list):
        for v in data:
            if not isinstance(v, dict):
                continue
            for key_cand in (v.get("name"), v.get("code"), v.get("id")):
                nk = _norm_key(key_cand)
                if nk:
                    idx[nk] = v
    return idx


def load_locale_zh_map(
    locale_zh: dict[str, Any] | str | None = None,
    fribbels_dir: str = "",
) -> dict[str, str]:
    """加载官方简体中文英雄译名表，合并 Fribbels 元数据与内置兜底译名。"""
    merged: dict[str, str] = {}
    merged.update(rr._BUILTIN_HERO_ZH)
    merged.update(_EXTRA_HERO_ZH)
    if fribbels_dir:
        try:
            _, meta_zh = ge.load_fribbels_meta(fribbels_dir)
            if isinstance(meta_zh, dict):
                for k, v in meta_zh.items():
                    if k and v:
                        merged[str(k)] = str(v)
        except Exception:
            pass
    raw_map: Any = locale_zh
    if isinstance(locale_zh, str):
        path = locale_zh.strip()
        if path:
            with open(path, "r", encoding="utf-8") as f:
                raw_map = json.load(f)
        else:
            raw_map = None
    if isinstance(raw_map, dict):
        src = raw_map.get("heroes") if isinstance(raw_map.get("heroes"), dict) else raw_map
        for k, v in src.items():
            if isinstance(v, str) and v.strip():
                merged[str(k)] = v.strip()
            elif isinstance(v, dict):
                zh = str(v.get("name") or v.get("zh") or v.get("zh_name") or "").strip()
                if zh:
                    merged[str(k)] = zh
    return merged


def _resolve_hero_zh_name(hero: dict[str, Any], zh_map: dict[str, str]) -> str:
    for field in ("name_zh", "zh_name", "display_name"):
        val = str(hero.get(field) or "").strip()
        if val:
            return val
    name = str(hero.get("name") or "").strip()
    if name in zh_map:
        return zh_map[name]
    low = _norm_key(name)
    for k, v in zh_map.items():
        if _norm_key(k) == low:
            return v
    return rr._resolve_hero_zh(hero, zh_map=zh_map)


def _extract_hero_wave_map(
    plan_data: dict[str, Any],
    summary_data: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """提取英雄 -> 波次映射及优先执行顺序（兼容 plan.hero_waves / plan.waves / summary.json）。"""
    out: dict[str, Any] = {}
    order: list[str] = []
    if isinstance(summary_data, dict):
        for r in summary_data.get("optimized_heroes") or ():
            if not isinstance(r, dict):
                continue
            nm = str(r.get("hero") or r.get("name") or "").strip()
            nk = _norm_key(nm)
            if nk:
                out[nk] = r.get("wave")
                order.append(nk)
        for nm_raw in summary_data.get("blessing_filled_mules") or ():
            nk = _norm_key(nm_raw)
            if nk and nk not in out:
                out[nk] = "Blessing"
                order.append(nk)
    hw = plan_data.get("hero_waves")
    if isinstance(hw, dict):
        for k, v in hw.items():
            nk = _norm_key(k)
            if nk and nk not in out:
                out[nk] = v
    waves = plan_data.get("waves")
    if isinstance(waves, list):
        for w_cfg in waves:
            if not isinstance(w_cfg, dict):
                continue
            wv = w_cfg.get("wave")
            for h in w_cfg.get("heroes") or ():
                hname = h.get("name") if isinstance(h, dict) else str(h)
                nk = _norm_key(hname)
                if nk and nk not in out:
                    out[nk] = wv
    return out, order


def _infer_hero_grade(
    plan_hero: dict[str, Any],
    base_hero: dict[str, Any] | None,
    raw_hero: dict[str, Any] | None,
    raw_max_stars: int | None = None,
) -> str | None:
    if raw_max_stars is not None:
        g0 = _normalize_grade(raw_max_stars)
        if g0 is not None:
            return g0
    for src in (plan_hero, base_hero, raw_hero):
        if not isinstance(src, dict):
            continue
        for key in ("grade", "stars", "star"):
            g = _normalize_grade(src.get(key))
            if g is not None:
                return g
        lv = src.get("level")
        if isinstance(lv, (int, float)) and not isinstance(lv, bool) and lv > 50:
            return "6"
    return None


def build_non_vault_buckets(
    inventory_items: Iterable[dict[str, Any]] | None,
) -> dict[tuple[str, str, str], list[tuple[str, dict[str, float]]]]:
    """按全账非保管箱装备构建 (gear, set, main_or_star) 倒排桶，供 best_minimal_subs 秒级反算。"""
    buckets: dict[tuple[str, str, str], list[tuple[str, dict[str, float]]]] = {}
    seen_ids: set[str] = set()
    for it in inventory_items or ():
        if not isinstance(it, dict) or ge.is_in_storage(it):
            continue
        oid = str(it.get("ingameId") or it.get("id") or "")
        if oid and oid in seen_ids:
            continue
        if oid:
            seen_ids.add(oid)
        gear = str(it.get("gear") or it.get("slot") or "").strip()
        set_name = str(it.get("set") or "").strip()
        main_obj = it.get("main") if isinstance(it.get("main"), dict) else {}
        main_type = str(main_obj.get("type") or it.get("main_type") or "").strip()
        key = (gear, set_name, main_type if gear in RIGHT_SIDE_SLOTS else "*")
        osubs: dict[str, float] = {}
        for s in it.get("substats") or ():
            if isinstance(s, dict):
                st = str(s.get("type") or "").strip()
                if st:
                    osubs[st] = _safe_num(s.get("value"))
        buckets.setdefault(key, []).append((oid, osubs))
    return buckets


def best_minimal_subs(
    item: dict[str, Any],
    non_vault_items: dict[tuple[str, str, str], list[tuple[str, dict[str, float]]]]
    | Iterable[dict[str, Any]]
    | None = None,
) -> list[str]:
    """按全账非保管箱装备反算最小副属性过滤子集（1..4 项，约 89% 槽位仅需 1 项 sub1 即落第 1 行）。"""
    valid_subs = [
        s for s in (item.get("substats") or ())
        if isinstance(s, dict) and str(s.get("type") or "").strip()
    ]
    types = [str(s["type"]).strip() for s in valid_subs]
    if not types:
        return []
    val_map = {str(s["type"]).strip(): _safe_num(s.get("value")) for s in valid_subs}
    my_id = str(item.get("ingameId") or item.get("id") or "")
    gear = str(item.get("gear") or item.get("slot") or "").strip()
    set_name = str(item.get("set") or "").strip()
    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or item.get("main_type") or "").strip()
    key = (gear, set_name, main_type if gear in RIGHT_SIDE_SLOTS else "*")

    if isinstance(non_vault_items, dict):
        pool = non_vault_items.get(key, [])
    else:
        pool = build_non_vault_buckets(non_vault_items).get(key, [])

    best: tuple[float, int, int, list[str]] | None = None
    max_k = min(4, len(types))
    for k in range(1, max_k + 1):
        for comb in itertools.combinations(types, k):
            req = set(comb)
            for s1 in comb:
                v1 = val_map[s1]
                better_or_tie = 0
                for oid, osubs in pool:
                    if my_id and oid == my_id:
                        continue
                    if req.issubset(osubs.keys()) and osubs.get(s1, float("-inf")) >= v1:
                        better_or_tie += 1
                pen = 0.0 if better_or_tie <= 4 else (better_or_tie * 2.0)
                cost = 1.6 * k + 0.35 * (better_or_tie + 1) + pen
                ordered = [s1] + [x for x in comb if x != s1]
                cand = (cost, better_or_tie, k, ordered)
                if best is None or cand < best:
                    best = cand
    return best[3] if best is not None else types[:4]


def order_substats_for_sub1(
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按账号全量非保管箱同桶统计优化副属性顺序，选严格落后数最少的词条作 sub1（并列优先 Speed，再按数值降序）。"""
    valid_subs: list[dict[str, Any]] = []
    for sub in item.get("substats") or ():
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type") or "").strip()
        if not st:
            continue
        valid_subs.append({"type": st, "value": sub.get("value"), "modified": bool(sub.get("modified", False))})
    if len(valid_subs) <= 1:
        return valid_subs

    gear = str(item.get("gear") or item.get("slot") or "").strip()
    set_name = str(item.get("set") or "").strip()
    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or item.get("main_type") or "").strip()
    sub_types = frozenset(s["type"] for s in valid_subs)

    bucket_peers: list[dict[str, float]] = []
    for it in inventory_items or ():
        if not isinstance(it, dict) or ge.is_in_storage(it):
            continue
        it_gear = str(it.get("gear") or it.get("slot") or "").strip()
        if it_gear != gear or str(it.get("set") or "").strip() != set_name:
            continue
        it_main = it.get("main") if isinstance(it.get("main"), dict) else {}
        it_main_type = str(it_main.get("type") or it.get("main_type") or "").strip()
        if it_main_type != main_type:
            continue
        peer_map: dict[str, float] = {}
        for ps in it.get("substats") or ():
            if isinstance(ps, dict):
                pst = str(ps.get("type") or "").strip()
                if pst:
                    peer_map[pst] = _safe_num(ps.get("value"))
        if frozenset(peer_map.keys()) != sub_types:
            continue
        bucket_peers.append(peer_map)

    ranked: list[tuple[tuple[int, int, float, int], dict[str, Any]]] = []
    for idx, sub in enumerate(valid_subs):
        st = sub["type"]
        val = _safe_num(sub.get("value"))
        strictly_ahead = sum(1 for pm in bucket_peers if pm.get(st, float("-inf")) > val)
        key = (strictly_ahead, 0 if st == "Speed" else 1, -val, idx)
        ranked.append((key, sub))
    ranked.sort(key=lambda pair: pair[0])
    return [sub for _, sub in ranked]


def _normalize_target_item(
    slot: str,
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
    buckets: dict[tuple[str, str, str], list[tuple[str, dict[str, float]]]] | None = None,
) -> dict[str, Any]:
    main = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main.get("type") or item.get("main_type") or "").strip()
    main_val = main.get("value", item.get("main_value"))
    item_with_slot = dict(item)
    item_with_slot.setdefault("gear", slot)
    subs_out = order_substats_for_sub1(item_with_slot, inventory_items=inventory_items)
    norm_it = {
        "slot": slot,
        "gear": slot,
        "id": str(item.get("id") or ""),
        "ingameId": str(item.get("ingameId") or item.get("id") or ""),
        "set": str(item.get("set") or "").strip(),
        "level": int(item.get("level") or 0),
        "enhance": int(item.get("enhance") or 0),
        "main": {"type": main_type, "value": main_val},
        "substats": subs_out,
    }
    norm_it["minimal_subs"] = best_minimal_subs(norm_it, buckets if buckets is not None else inventory_items)
    return norm_it


def build_equip_plan(
    base_data: dict[str, Any],
    plan_data: dict[str, Any],
    *,
    raw_data: dict[str, Any] | None = None,
    summary_data: dict[str, Any] | None = None,
    herodata: dict[str, Any] | list[Any] | str | None = None,
    locale_zh: dict[str, Any] | str | None = None,
    fribbels_dir: str = "",
    waves: str | Iterable[Any] | None = None,
    only: str | Iterable[Any] | None = None,
) -> list[dict[str, Any]]:
    """计算基准与目标配装方案的逐英雄、逐部位差异换装任务（含最优最小副属性集）。"""
    base_items = rr._index_items(base_data)
    plan_items = rr._index_items(plan_data)
    raw_items = rr._index_items(raw_data) if raw_data else {}
    merged_items: dict[str, dict[str, Any]] = {}
    merged_items.update(raw_items)
    merged_items.update(base_items)
    merged_items.update(plan_items)
    non_storage_items = [it for it in merged_items.values() if not ge.is_in_storage(it)]
    buckets = build_non_vault_buckets(non_storage_items)

    _, base_heroes = rr._collect_hero_map(base_data)
    raw_hero_list, raw_heroes = rr._collect_hero_map(raw_data) if raw_data else ([], {})
    raw_max_stars: dict[str, int] = {}
    for rh in raw_hero_list:
        rnk = _norm_key(rh.get("name"))
        st = int(rh.get("stars") or rh.get("grade") or 0)
        if rnk and st > raw_max_stars.get(rnk, 0):
            raw_max_stars[rnk] = st

    plan_hero_list, _ = rr._collect_hero_map(plan_data)
    hd_idx = load_herodata_index(herodata)
    zh_map = load_locale_zh_map(locale_zh, fribbels_dir=fribbels_dir)
    wave_exact, wave_nums = _parse_wave_filter(waves)
    only_set = _parse_only_filter(only)
    plan_wave_map, summary_order = _extract_hero_wave_map(plan_data, summary_data=summary_data)
    order_rank = {nk: idx for idx, nk in enumerate(summary_order)}

    tasks: list[dict[str, Any]] = []
    for ph in plan_hero_list:
        hid = str(ph.get("id") or "")
        hname = str(ph.get("name") or hid).strip()
        if not hname:
            continue
        hnk = _norm_key(hname)
        name_zh = _resolve_hero_zh_name(ph, zh_map)
        if only_set and (hnk not in only_set) and (_norm_key(name_zh) not in only_set):
            continue

        bh = base_heroes.get(_norm_key(hid)) or base_heroes.get(hnk)
        rh = raw_heroes.get(_norm_key(hid)) or raw_heroes.get(hnk)

        hero_wave: Any = ph.get("wave")
        if hero_wave is None:
            hero_wave = plan_wave_map.get(hnk)
            if hero_wave is None:
                hero_wave = plan_wave_map.get(_norm_key(hid))
        if not _wave_matches(hero_wave, wave_exact, wave_nums):
            continue

        base_eq = rr._extract_hero_equipment(bh, base_items) if bh else {}
        plan_eq = rr._extract_hero_equipment(ph, merged_items)
        changes: list[dict[str, Any]] = []
        for slot in ge.ALL_SLOTS:
            target_it = plan_eq.get(slot)
            if not target_it:
                continue
            cur_it = base_eq.get(slot)
            cur_id = str(cur_it.get("id") or "") if isinstance(cur_it, dict) else ""
            tgt_id = str(target_it.get("id") or "")
            if cur_id and tgt_id and cur_id == tgt_id:
                continue
            changes.append(
                _normalize_target_item(slot, target_it, inventory_items=non_storage_items, buckets=buckets)
            )
        if not changes:
            continue

        hd_entry = hd_idx.get(hnk) or hd_idx.get(_norm_key(ph.get("code"))) or {}
        attr = _normalize_attribute(
            ph.get("attribute") or (bh or {}).get("attribute") or hd_entry.get("attribute")
        )
        role = _normalize_class(
            ph.get("role")
            or ph.get("class")
            or (bh or {}).get("role")
            or hd_entry.get("role")
            or hd_entry.get("class")
        )
        grade = _infer_hero_grade(ph, bh, rh, raw_max_stars=raw_max_stars.get(hnk))
        tasks.append(
            {
                "hero_id": hid or hname,
                "hero_name": hname,
                "name_zh": name_zh,
                "wave": hero_wave,
                "attribute": attr,
                "role": role,
                "grade": grade,
                "changes": changes,
                "_order": order_rank.get(hnk, 10**9),
            }
        )
    if summary_order:
        tasks.sort(key=lambda t: t["_order"])
    for t in tasks:
        t.pop("_order", None)
    return tasks


def name_sim(ocr_txt: str, target_zh: str) -> float:
    """计算 OCR 文本与目标简中名的归一化相似度（0..1，兼容字形杂音与包含命中）。"""
    clean_o = re.sub(r"[^\u4e00-\u9fffA-Za-z]", "", str(ocr_txt or ""))
    clean_t = re.sub(r"[^\u4e00-\u9fffA-Za-z]", "", str(target_zh or ""))
    if not clean_o or not clean_t:
        return 0.0
    if clean_t in clean_o:
        return 1.0
    overlap = sum(1 for ch in set(clean_t) if ch in clean_o) / max(1, len(set(clean_t)))
    seq = difflib.SequenceMatcher(None, clean_o, clean_t).ratio()
    return max(seq, overlap * 0.92)


def fuzzy_match_hero_name(ocr_text: str, target_zh: str) -> tuple[bool, float]:
    """对英雄列表/标题 OCR 文本与官方简中名执行模糊匹配，返回 (是否命中, 置信度 0..1)。"""
    clean_ocr = _clean_ocr_text(ocr_text)
    clean_tgt = _clean_ocr_text(target_zh)
    if not clean_ocr or not clean_tgt:
        return False, 0.0
    if clean_tgt in clean_ocr:
        return True, 1.0
    best = name_sim(clean_ocr, clean_tgt)
    tlen = len(clean_tgt)
    if len(clean_ocr) > tlen:
        for i in range(0, len(clean_ocr) - tlen + 1):
            w_ratio = difflib.SequenceMatcher(None, clean_tgt, clean_ocr[i:i + tlen]).ratio()
            if w_ratio > best:
                best = w_ratio
    common_chars = sum(1 for ch in set(clean_tgt) if ch in clean_ocr)
    if tlen == 1:
        return False, best
    if tlen == 2:
        return (best >= 0.75 and common_chars >= 1), best
    if tlen == 3:
        return (best >= 0.66 and common_chars >= 2), best
    return (best >= 0.58 and common_chars >= max(2, tlen - 2)), best


def verify_hero_title(title_text: str, target_zh: str) -> tuple[bool, float]:
    """严格校验清晰左上角英雄标题 ROI (60,14,290,54)，兼容官方简中别名与同音/形近单字误读。"""
    clean_ocr = _clean_ocr_text(title_text)
    raw_tgt = _clean_ocr_text(target_zh)
    if not clean_ocr or not raw_tgt:
        return False, 0.0
    candidates = HERO_ZH_ALIASES.get(raw_tgt, (raw_tgt,))
    best_sim = 0.0
    for cand in candidates:
        clean_tgt = _clean_ocr_text(cand)
        if not clean_tgt:
            continue
        if clean_tgt in clean_ocr:
            return True, 1.0
        sim = name_sim(clean_ocr, clean_tgt)
        if sim > best_sim:
            best_sim = sim
        tlen = len(clean_tgt)
        common_chars = sum(1 for ch in set(clean_tgt) if ch in clean_ocr)
        if tlen >= 4 and sim >= 0.65 and common_chars >= tlen - 1:
            return True, sim
        if tlen == 3 and sim >= 0.65 and common_chars >= 2:
            return True, sim
    return False, best_sim


def _set_name_candidates(set_key: str) -> tuple[str, ...]:
    cands: list[str] = list(SET_CARD_ZH_ALIASES.get(set_key, ()))
    zh_short = ge.SET_ZH.get(set_key, "")
    if zh_short and zh_short not in cands:
        cands.append(zh_short)
    if set_key and set_key not in cands:
        cands.append(set_key)
    return tuple(cands)


def _extract_value_tokens(text: str) -> list[str]:
    norm = rf._strip_thousand_commas(str(text or ""))
    return [tok.replace("％", "%") for tok in _VALUE_TOKEN_RE.findall(norm)]


def find_card_rows(img: Any) -> list[tuple[int, int]]:
    """0.2ms NumPy 亮带行切分器：在左卡 (x=45..350, y=242..545) 检测文字行纵坐标带。"""
    if np is not None and isinstance(img, np.ndarray):
        if img.ndim < 3 or img.shape[0] < _BAND_Y_END or img.shape[1] < _BAND_X_END:
            return []
        roi = img[_BAND_Y_START:_BAND_Y_END, _BAND_X_START:_BAND_X_END]
        row_cnt = (roi.max(axis=2) > _BAND_MIN_BRIGHT).sum(axis=1)
        counts = [int(c) for c in row_cnt]
    else:
        if not img or len(img) < _BAND_Y_END or len(img[0]) < _BAND_X_END:
            return []
        counts = []
        for y in range(_BAND_Y_START, _BAND_Y_END):
            row = img[y]
            cnt = 0
            for x in range(_BAND_X_START, _BAND_X_END):
                px = row[x]
                if max(px[0], px[1], px[2]) > _BAND_MIN_BRIGHT:
                    cnt += 1
            counts.append(cnt)

    height = _BAND_Y_END - _BAND_Y_START
    bands: list[tuple[int, int]] = []
    in_b = False
    start = 0
    for y, c in enumerate(counts):
        if c >= _BAND_MIN_COLS and not in_b:
            in_b = True
            start = y
        elif c < _BAND_MIN_COLS and in_b:
            in_b = False
            if y - start >= _BAND_MIN_HEIGHT:
                bands.append((_BAND_Y_START + max(0, start - 4), _BAND_Y_START + min(height, y + 4)))
    if in_b and height - start >= _BAND_MIN_HEIGHT:
        bands.append((_BAND_Y_START + max(0, start - 4), _BAND_Y_END))
    return bands


def _parse_band_kv_pairs(
    kv_pairs: list[tuple[str, str]],
    set_txt: str,
    item: dict[str, Any],
    *,
    extra_set_txt: str = "",
) -> tuple[bool, list[str]]:
    """按严格 (属性名, 数值) 成对校验左卡主属性 + 4/4 副属性 + 套装，识别英雄面板立判 no_item_card。"""
    all_joined = " ".join(f"{k} {v}" for k, v in kv_pairs) + f" {set_txt} {extra_set_txt}"
    if (
        "战斗力" in all_joined
        or "夹攻率" in all_joined
        or ("装备" not in all_joined and "分数" not in all_joined and "套装" not in all_joined)
    ):
        return False, ["no_item_card"]

    miss: list[str] = []
    set_key = str(item.get("set") or "").strip()
    set_cands = _set_name_candidates(set_key)
    set_pool = f"{set_txt} {extra_set_txt}"
    if set_cands:
        ok_set = any(rf._compact_text(c)[:2] in set_pool or rf._compact_text(c) in all_joined for c in set_cands)
        if not ok_set:
            miss.append(f"set:{set_cands[0]}")

    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or "").strip()
    m_zh = rf.STAT_UI_ZH.get(main_type, main_type)
    m_tok = rf._format_ui_stat_value(main_type, main_obj.get("value"))
    if not (m_zh and m_tok and any((m_zh in k and _norm_tok(v) == m_tok) for k, v in kv_pairs[:2])):
        miss.append(f"main:{m_zh}={m_tok}")

    sub_pairs = kv_pairs[1:]
    for sub in item.get("substats") or ():
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type") or "").strip()
        if not st:
            continue
        s_zh = rf.STAT_UI_ZH.get(st, st)
        s_tok = rf._format_ui_stat_value(st, sub.get("value"))
        if not (s_zh and s_tok and any((s_zh in k and _norm_tok(v) == s_tok) for k, v in sub_pairs)):
            miss.append(f"sub:{st}={s_tok}")

    return len(miss) == 0, miss


def _crop_rect(img: Any, y1: int, y2: int, x1: int, x2: int) -> Any:
    if np is not None and isinstance(img, np.ndarray):
        return img[y1:y2, x1:x2]
    return [row[x1:x2] for row in img[y1:y2]]


def verify_left_card_fast(
    img: Any,
    item: dict[str, Any],
    *,
    ocr_lines_fn: Callable[[list[Any]], list[str]],
    ocr_single_line_fn: Callable[[Any], str] | None = None,
    ocr_full_fn: Callable[[Any, tuple[int, int, int, int]], str] | None = None,
) -> tuple[bool, list[str], int]:
    """~150ms 极速左卡校验：亮带切行 + 单次批量 ocr_lines -> <=2 漏值 2x 放大批量重扫 -> <=1 歧义 full OCR。"""
    bands = find_card_rows(img)
    if len(bands) < 5:
        return False, ["no_item_card"], 0

    n_kv = min(6, len(bands))
    crops: list[Any] = []
    for i in range(n_kv):
        y1, y2 = bands[i]
        crops.append(_crop_rect(img, y1, y2, 42, 215))
        crops.append(_crop_rect(img, y1, y2, 230, 352))
    has_set_band = len(bands) >= 7
    if has_set_band:
        y1, y2 = bands[6]
        crops.append(_crop_rect(img, y1, y2, 42, 352))

    texts = [_norm_tok(t) for t in ocr_lines_fn(crops)]
    if len(texts) < 2 * n_kv:
        return False, ["no_item_card"], 0
    kv_pairs = [(texts[2 * i], texts[2 * i + 1]) for i in range(n_kv)]
    set_txt = texts[2 * n_kv] if (has_set_band and len(texts) > 2 * n_kv) else ""

    extra_set = ""
    if len(bands) >= 8 and ocr_single_line_fn is not None:
        set_cands = _set_name_candidates(str(item.get("set") or "").strip())
        if set_cands and not any(rf._compact_text(c)[:2] in set_txt for c in set_cands):
            y1, y2 = bands[7]
            extra_set = _norm_tok(ocr_single_line_fn(_crop_rect(img, y1, y2, 42, 352)))

    ok, miss = _parse_band_kv_pairs(kv_pairs, set_txt, item, extra_set_txt=extra_set)
    if ok or "no_item_card" in miss:
        return ok, miss, 0

    rescans = 0
    if len(miss) <= 2 and all(m.startswith(("sub:", "main:")) for m in miss):
        rescans += 1
        z_crops: list[Any] = []
        for i in range(n_kv):
            y1, y2 = bands[i]
            vc = _crop_rect(img, y1, y2, 230, 352)
            if cv2 is not None and np is not None and isinstance(vc, np.ndarray):
                vc2 = cv2.resize(vc, (vc.shape[1] * 2, vc.shape[0] * 2), interpolation=cv2.INTER_CUBIC)
                vc2 = cv2.copyMakeBorder(vc2, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=(20, 20, 20))
                z_crops.append(vc2)
            else:
                z_crops.append(vc)
        z_vals = [_norm_tok(t) for t in ocr_lines_fn(z_crops)]
        merged_pairs = [
            (kv_pairs[i][0], z_vals[i] if i < len(z_vals) and z_vals[i] else kv_pairs[i][1])
            for i in range(n_kv)
        ]
        # 保留首扫已匹配值，合并 2x 新识别值再逐条校验
        z_miss: list[str] = []
        main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
        main_type = str(main_obj.get("type") or "").strip()
        m_zh = rf.STAT_UI_ZH.get(main_type, main_type)
        m_tok = rf._format_ui_stat_value(main_type, main_obj.get("value"))
        if not any(
            m_zh in k and (v == m_tok or kv_pairs[idx][1] == m_tok)
            for idx, (k, v) in enumerate(merged_pairs[:2])
        ):
            z_miss.append(f"main:{m_zh}={m_tok}")
        for sub in item.get("substats") or ():
            if not isinstance(sub, dict):
                continue
            st = str(sub.get("type") or "").strip()
            s_zh = rf.STAT_UI_ZH.get(st, st)
            s_tok = rf._format_ui_stat_value(st, sub.get("value"))
            if not any(
                s_zh in k and (v == s_tok or kv_pairs[idx][1] == s_tok)
                for idx, (k, v) in enumerate(merged_pairs[1:], start=1)
            ):
                z_miss.append(f"sub:{st}={s_tok}")
        if not z_miss:
            return True, [], rescans
        if len(z_miss) <= 1 and ocr_full_fn is not None:
            full_txt = ocr_full_fn(img, EQUIP_COORDS["gear_card_roi"])
            full_v = verify_gear_card(full_txt, item)
            if full_v["matched"]:
                return True, [], rescans
        return False, z_miss, rescans

    return False, miss, rescans


def verify_gear_card(
    card_text: str,
    item: dict[str, Any],
    *,
    rescan_text: str = "",
) -> dict[str, Any]:
    """严格校验左侧装备详情卡 ROI (20,215,365,560) 的套装 + 主属性 + 全部副属性（支持 2x 重扫补全单位数）。"""
    raw_card = str(card_text or "")
    compact_card = rf._compact_text(raw_card)
    raw_rescan = str(rescan_text or "")
    combined_raw = f"{raw_card}\n{raw_rescan}" if raw_rescan else raw_card
    combined_compact = rf._compact_text(combined_raw)

    set_key = str(item.get("set") or "").strip()
    set_cands = _set_name_candidates(set_key)
    ok_set = bool(set_cands) and any(rf._compact_text(c) in compact_card for c in set_cands)

    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or "").strip()
    main_ui = rf.STAT_UI_ZH.get(main_type, main_type)
    main_val_tok = rf._format_ui_stat_value(main_type, main_obj.get("value"))
    ok_main = bool(main_ui and main_val_tok) and rf._stat_pair_in_text(
        main_ui, main_val_tok, raw_card, compact_card
    )

    valid_subs = [
        s for s in (item.get("substats") or ())
        if isinstance(s, dict) and str(s.get("type") or "").strip()
    ]
    matched_subs: list[str] = []
    matched_val_tokens: list[str] = []
    pending_subs: list[tuple[str, str, str]] = []

    for sub in valid_subs:
        st = str(sub.get("type") or "").strip()
        sub_ui = rf.STAT_UI_ZH.get(st, st)
        sub_val_tok = rf._format_ui_stat_value(st, sub.get("value"))
        label = f"{sub_ui}:{sub_val_tok}"
        if sub_ui and sub_val_tok and rf._stat_pair_in_text(sub_ui, sub_val_tok, raw_card, compact_card):
            matched_subs.append(label)
            matched_val_tokens.append(sub_val_tok)
        else:
            pending_subs.append((sub_ui, sub_val_tok, label))

    rescanned_matched: list[str] = []
    missing_subs: list[str] = []
    if pending_subs and raw_rescan:
        rescan_pool = _extract_value_tokens(raw_rescan)
        for mtok in matched_val_tokens:
            if mtok in rescan_pool:
                rescan_pool.remove(mtok)
        for sub_ui, sub_val_tok, label in pending_subs:
            if sub_ui and sub_val_tok and rf._stat_pair_in_text(
                sub_ui, sub_val_tok, combined_raw, combined_compact
            ):
                matched_subs.append(label)
                rescanned_matched.append(label)
                if sub_val_tok in rescan_pool:
                    rescan_pool.remove(sub_val_tok)
            elif (
                sub_ui
                and sub_val_tok
                and (rf._compact_text(sub_ui) in compact_card)
                and (sub_val_tok in rescan_pool)
            ):
                matched_subs.append(label)
                rescanned_matched.append(label)
                rescan_pool.remove(sub_val_tok)
            else:
                missing_subs.append(label)
    else:
        missing_subs = [label for _, _, label in pending_subs]

    expected_subs = len(valid_subs)
    ok_subs = expected_subs > 0 and len(matched_subs) == expected_subs and not missing_subs
    has_single_digit_missing = any(
        bool(re.fullmatch(r"\d%?", val_tok)) for _, val_tok, _ in pending_subs
    )
    needs_rescan = bool(ok_set and ok_main and pending_subs and not raw_rescan)
    return {
        "matched": bool(ok_set and ok_main and ok_subs),
        "ok_set": ok_set,
        "ok_main": ok_main,
        "ok_substats": ok_subs,
        "expected_substats": expected_subs,
        "matched_substats": matched_subs,
        "missing_substats": missing_subs,
        "rescanned_matched": rescanned_matched,
        "needs_rescan": needs_rescan,
        "has_single_digit_missing": has_single_digit_missing,
        "set": set_key,
        "main": f"{main_ui}:{main_val_tok}",
    }


def has_gold_coin_pixels(btn_crop: Any, *, min_pixels: int = GOLD_COIN_MIN_PIXELS) -> bool:
    """非 OCR 视觉金币守卫：检测确认按钮 BGR 裁剪区内黄橙色金币图标像素（R>190, G>135, B<85）。"""
    if btn_crop is None:
        return False
    if np is not None and isinstance(btn_crop, np.ndarray):
        if btn_crop.ndim < 3 or btn_crop.size == 0:
            return False
        b = btn_crop[:, :, 0]
        g = btn_crop[:, :, 1]
        r = btn_crop[:, :, 2]
        gold_px = int(((r > 190) & (g > 135) & (b < 85)).sum())
        return gold_px >= min_pixels
    gold_px = 0
    for row in btn_crop:
        for px in row:
            if px[2] > 190 and px[1] > 135 and px[0] < 85:
                gold_px += 1
                if gold_px >= min_pixels:
                    return True
    return False


def verify_confirm_equip_button(
    btn_text: str,
    *,
    allow_paid_gold: bool = False,
    coin_alert: bool = False,
) -> dict[str, Any]:
    """免费换装 0 金币双保险硬锁：确认按钮 OCR 含「更换装备」且无非零数字 + 按钮区域无金币图标像素。"""
    raw = str(btn_text or "")
    compact = rf._compact_text(raw)
    has_keyword = CONFIRM_BUTTON_REQUIRED_KEYWORD in compact
    hit_forbidden = [kw for kw in CONFIRM_BUTTON_FORBIDDEN_KEYWORDS if kw in compact]
    stripped = compact.replace(CONFIRM_BUTTON_REQUIRED_KEYWORD, "")
    nonzero_amounts: list[int] = []
    for tok in _NONZERO_DIGIT_RE.findall(stripped):
        try:
            val = int(tok.replace(",", ""))
        except ValueError:
            continue
        if val > 0:
            nonzero_amounts.append(val)
    paid_ocr_blocked = (not allow_paid_gold) and len(nonzero_amounts) > 0
    paid_pixel_blocked = (not allow_paid_gold) and bool(coin_alert)
    ok = has_keyword and (not hit_forbidden) and (not paid_ocr_blocked) and (not paid_pixel_blocked)
    code = "OK"
    reason = ""
    if hit_forbidden:
        code = "FORBIDDEN_KEYWORD"
        reason = f"确认按钮出现危险禁词: {hit_forbidden}"
    elif not has_keyword:
        code = "CONFIRM_BUTTON_MISMATCH"
        reason = f"确认按钮缺少关键词「{CONFIRM_BUTTON_REQUIRED_KEYWORD}」: {raw!r}"
    elif paid_ocr_blocked or paid_pixel_blocked:
        code = "PAID_GOLD_BLOCKED"
        reason = f"检测到换装金币消耗（OCR={nonzero_amounts}, coin_pixels={coin_alert}，免费 0 金币双锁拦截）"
    return {
        "ok": ok,
        "code": code,
        "reason": reason,
        "has_keyword": has_keyword,
        "hit_forbidden": hit_forbidden,
        "nonzero_amounts": nonzero_amounts,
        "coin_alert": bool(coin_alert),
        "raw_text": raw,
    }


def load_checkpoint(path: str) -> dict[str, Any]:
    """加载持久化断点续跑 checkpoint JSON（兼容 v31 dict completed/failed 与 v1.5 list 格式）。"""
    empty = {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "completed": {},
        "failed": {},
        "completed_heroes": [],
        "completed_names": [],
        "skipped_heroes": [],
        "records": [],
        "updated_at": "",
    }
    if not path or not os.path.exists(path):
        return empty
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise EquipSafetyError("CHECKPOINT_INVALID", f"checkpoint 文件格式非法: {path}")
    data.setdefault("schema_version", CHECKPOINT_SCHEMA_VERSION)
    if not isinstance(data.get("completed"), dict):
        data["completed"] = {}
    if not isinstance(data.get("failed"), dict):
        data["failed"] = {}
    data.setdefault("completed_heroes", [])
    data.setdefault("completed_names", [])
    data.setdefault("skipped_heroes", [])
    data.setdefault("records", [])
    # 双向同步 completed dict 与 completed_names 列表，保证两种格式无缝互操作
    existing_names = {_norm_key(x) for x in data["completed_names"]}
    for hname in data["completed"].keys():
        if _norm_key(hname) not in existing_names:
            data["completed_names"].append(str(hname))
            existing_names.add(_norm_key(hname))
    return data


def save_checkpoint(path: str, checkpoint: dict[str, Any]) -> str:
    """原子持久化断点续跑 checkpoint JSON（保留既有字段，兼容 v31 与 v1.5 格式）。"""
    payload = dict(checkpoint)
    payload["schema_version"] = CHECKPOINT_SCHEMA_VERSION
    payload["updated_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    return _atomic_write_json(path, payload)


class PersistentAdbShell:
    """持久 adb shell 管道（~36ms/tap，零 Windows 进程启动开销，0% 漏点）。"""

    def __init__(self, adb: str, serial: str) -> None:
        self.adb = adb
        self.serial = serial
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_proc(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [self.adb, "-s", self.serial, "shell"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        return self._proc

    def exec_cmd(self, cmd: str) -> None:
        proc = self._ensure_proc()
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(f"{cmd}; echo __E7DONE__\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line or "__E7DONE__" in line:
                break

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        self.exec_cmd(f"input tap {int(xy[0])} {int(xy[1])}")
        if wait_s > 0:
            time.sleep(wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        self.exec_cmd(
            f"input swipe {int(start_xy[0])} {int(start_xy[1])} "
            f"{int(end_xy[0])} {int(end_xy[1])} {max(100, int(duration_ms))}"
        )
        if wait_s > 0:
            time.sleep(wait_s)

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
            except OSError:
                pass
            self._proc = None


class FastOcrAdapter:
    """极速 CRNN 单行/批量 OCR 适配层（优先 pponnxcr TextSystem，自动降级 AES OCR 或 CPU 单例）。"""

    def __init__(self, text_system: Any | None = None) -> None:
        self._ts = text_system

    def _get_ts(self) -> Any:
        if self._ts is not None:
            return self._ts
        try:
            from pponnxcr import TextSystem  # type: ignore

            ts = TextSystem("zhs")
            if hasattr(ts, "text_recognizer"):
                ts.text_recognizer.rec_batch_num = 1
            self._ts = ts
            return self._ts
        except ImportError:
            pass
        aes_root = os.environ.get("E7_AES_DIR", "").strip()
        if not aes_root:
            aes_ctl = os.environ.get("E7_AES_CTL", "").strip()
            if aes_ctl:
                aes_root = os.path.dirname(os.path.abspath(aes_ctl))
        if aes_root and os.path.isdir(aes_root) and aes_root not in sys.path:
            sys.path.insert(0, aes_root)
            try:
                from module.ocr.models import OCR_MODEL  # type: ignore

                self._ts = OCR_MODEL.zhs
                return self._ts
            except Exception:
                pass
        raise EquipSafetyError(
            "OCR_UNAVAILABLE",
            "未检测到 pponnxcr（建议在含 pponnxcr 的 Python 环境运行，或配置 E7_AES_DIR / E7_AES_CTL）",
        )

    @staticmethod
    def _unwrap_text(res: Any) -> str:
        return (res[0] if isinstance(res, tuple) else str(res)).strip()

    def ocr_single_line(self, crop: Any) -> str:
        ts = self._get_ts()
        return self._unwrap_text(ts.ocr_single_line(crop))

    def ocr_lines(self, crops: list[Any]) -> list[str]:
        if not crops:
            return []
        ts = self._get_ts()
        return [self._unwrap_text(r) for r in ts.ocr_lines(crops)]

    def ocr_full(self, img: Any, box: tuple[int, int, int, int] | None = None, scale: int = 1) -> str:
        ts = self._get_ts()
        crop = img[box[1]:box[3], box[0]:box[2]] if box else img
        if scale > 1 and cv2 is not None and np is not None and isinstance(crop, np.ndarray):
            crop = cv2.resize(crop, (crop.shape[1] * scale, crop.shape[0] * scale), interpolation=cv2.INTER_CUBIC)
            crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(20, 20, 20))
        res = ts.detect_and_ocr(crop)
        res_sorted = sorted(res, key=lambda z: (round(z.box[0][1] / (16 * scale)), z.box[0][0]))
        return " | ".join(b.ocr_text for b in res_sorted)


class EquipDriver(Protocol):
    """自动换装底层驱动协议（兼容真机极速 nemu_ipc+持久 adb 与离线单测 Mock）。"""

    def verify_environment(self) -> None: ...
    def refresh_frame(self) -> str: ...
    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None: ...
    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None: ...
    def read_hero_list_entries(self) -> list[dict[str, Any]]: ...
    def read_hero_title_text(self) -> str: ...
    def read_gear_card_text(self) -> str: ...
    def rescan_substats_2x(self) -> str: ...
    def read_confirm_button_text(self) -> str: ...
    def read_gold_text(self) -> str: ...


class AdbEquipDriver:
    """高性能 1280x720 真实换装驱动：nemu_ipc 内存直读 (~11ms) + 持久 adb shell (~36ms) + 极速 CRNN OCR。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
        ocr_adapter: FastOcrAdapter | None = None,
    ) -> None:
        self.adb = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
        self.serial = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
        self.nemu_folder = _resolve_nemu_folder(nemu_folder, self.adb)
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self._ocr_fn = ocr_fn
        self._ocr = ocr_adapter or FastOcrAdapter()
        self._shell: PersistentAdbShell | None = None
        self._nemu_failed = False
        self._frame_path = ""
        self._bgr_cache: Any = None
        self._gray_cache: list[list[int]] | None = None
        self._frame_seq = 0

    def _get_shell(self) -> PersistentAdbShell:
        if self._shell is None:
            self._shell = PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None

    def verify_environment(self) -> None:
        if not self.serial:
            raise EquipSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise EquipSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise EquipSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def _capture_bgr_fast(self) -> Any:
        if not self._nemu_failed and self.nemu_folder and cv2 is not None and np is not None:
            try:
                cap = ac._get_nemu_capture(nemu_folder=self.nemu_folder, instance_id=self.nemu_instance_id)
                w, h, raw = cap.capture_rgba()
                rgba = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))
                bgr = cv2.flip(cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR), 0)
                return bgr
            except Exception:
                self._nemu_failed = True
        os.makedirs(self.out_dir, exist_ok=True)
        shot = os.path.join(self.out_dir, "equip_fallback.png")
        shot_path, _ = ac.capture_screen(
            self.adb,
            self.serial,
            shot,
            nemu_folder=self.nemu_folder,
            instance_id=self.nemu_instance_id,
        )
        self._frame_path = shot_path
        if cv2 is not None:
            img = cv2.imread(shot_path)
            if img is not None:
                return img
        rgb = be.decode_png_rgb(shot_path)
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return None

    def refresh_frame(self) -> str:
        self._frame_seq += 1
        bgr = self._capture_bgr_fast()
        if bgr is not None:
            h, w = int(bgr.shape[0]), int(bgr.shape[1])
            if (w, h) != ac.EXPECTED_RESOLUTION:
                raise EquipSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
            self._bgr_cache = bgr
            self._gray_cache = None
            return self._frame_path or f"nemu_ram_{self._frame_seq:04d}"
        assert self._gray_cache is not None
        h = len(self._gray_cache)
        w = len(self._gray_cache[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise EquipSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._bgr_cache = None
        return self._frame_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self._get_shell().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self._get_shell().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def _ensure_frame(self) -> None:
        if self._bgr_cache is None and self._gray_cache is None:
            self.refresh_frame()

    def _ocr_single_roi(self, roi: tuple[int, int, int, int]) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        if self._bgr_cache is not None:
            x1, y1, x2, y2 = roi
            return self._ocr.ocr_single_line(self._bgr_cache[y1:y2, x1:x2])
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def read_page_title_text(self) -> str:
        return self._ocr_single_roi(EQUIP_COORDS["page_title_roi"])

    def read_hero_title_text(self) -> str:
        return self._ocr_single_roi(HERO_FILTER_COORDS["hero_title_roi"])

    def read_manage_btn_text(self) -> str:
        return self._ocr_single_roi(HERO_FILTER_COORDS["manage_equip_btn_text_roi"])

    def read_sort_text(self) -> str:
        return self._ocr_single_roi(EQUIP_COORDS["sort_text_roi"])

    def read_stat_popup_check_text(self) -> str:
        return self._ocr_single_roi(EQUIP_COORDS["stat_popup_check_roi"])

    def read_hero_list_entries(self) -> list[dict[str, Any]]:
        """批量一次 ocr_lines 读取固定 8 行英雄卡（~85ms）并附带行亮度供 Tap-to-Advance 与短名探针使用。"""
        self._ensure_frame()
        sx1, sx2 = HERO_FILTER_COORDS["hero_list_strip_x"]
        half_h = int(HERO_FILTER_COORDS["hero_list_strip_half_h"])
        slot_ys = HERO_FILTER_COORDS["hero_list_slot_ys"]
        if self._bgr_cache is not None and self._ocr_fn is None:
            strips = [self._bgr_cache[max(0, y - half_h):min(720, y + half_h), sx1:sx2] for y in slot_ys]
            texts = self._ocr.ocr_lines(strips)
            entries: list[dict[str, Any]] = []
            for y, txt in zip(slot_ys, texts):
                mean_luma = float(self._bgr_cache[max(0, y - 15):min(720, y + 25), 1000:1240].mean())
                entries.append(
                    {
                        "text": txt,
                        "y": y,
                        "xy": (HERO_LIST_PROBE_X, y + HERO_LIST_PROBE_Y_OFFSET),
                        "mean": mean_luma,
                        "populated": mean_luma > 30.0,
                    }
                )
            return entries
        entries = []
        for y in slot_ys:
            roi = (sx1, max(0, y - half_h), sx2, min(720, y + half_h))
            txt = self._ocr_single_roi(roi)
            entries.append(
                {
                    "text": txt,
                    "y": y,
                    "xy": (HERO_LIST_PROBE_X, y + HERO_LIST_PROBE_Y_OFFSET),
                    "mean": 100.0 if txt else 0.0,
                    "populated": bool(txt),
                }
            )
        return entries

    def verify_left_card_fast_current(self, item: dict[str, Any]) -> tuple[bool, list[str], int] | None:
        self._ensure_frame()
        if self._bgr_cache is None or self._ocr_fn is not None:
            return None
        return verify_left_card_fast(
            self._bgr_cache,
            item,
            ocr_lines_fn=self._ocr.ocr_lines,
            ocr_single_line_fn=self._ocr.ocr_single_line,
            ocr_full_fn=self._ocr.ocr_full,
        )

    def read_gear_card_text(self) -> str:
        self._ensure_frame()
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, EQUIP_COORDS["gear_card_roi"]) or "").strip()
        if self._bgr_cache is not None:
            return self._ocr.ocr_full(self._bgr_cache, EQUIP_COORDS["gear_card_roi"])
        assert self._gray_cache is not None
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, EQUIP_COORDS["gear_card_roi"]), work_dir=self.out_dir)

    def rescan_substats_2x(self) -> str:
        self._ensure_frame()
        if self._gray_cache is None and self._bgr_cache is not None and np is not None:
            x1, y1, x2, y2 = EQUIP_COORDS["substat_rescan_roi"]
            crop_bgr = self._bgr_cache[y1:y2, x1:x2]
            if self._ocr_fn is None:
                return self._ocr.ocr_full(self._bgr_cache, EQUIP_COORDS["substat_rescan_roi"], scale=2)
            gray_crop = [
                [int(round(0.299 * int(px[2]) + 0.587 * int(px[1]) + 0.114 * int(px[0]))) for px in row]
                for row in crop_bgr
            ]
        else:
            assert self._gray_cache is not None
            gray_crop = be._crop_2d(self._gray_cache, EQUIP_COORDS["substat_rescan_roi"])
        upscaled = be.preprocess_numeric_roi_2x(gray_crop, scale=2, pad=12, bg_value=0)
        if self._ocr_fn is not None:
            os.makedirs(self.out_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix="e7_equip_2x_", suffix=".png", dir=self.out_dir)
            os.close(fd)
            try:
                be.write_gray_png(tmp_path, upscaled)
                h = len(upscaled)
                w = len(upscaled[0]) if h else 0
                return str(self._ocr_fn(tmp_path, (0, 0, w, h)) or "").strip()
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(upscaled, work_dir=self.out_dir)

    def read_confirm_button_text(self) -> str:
        return self._ocr_single_roi(EQUIP_COORDS["confirm_btn_roi"])

    def has_confirm_gold_coin(self) -> bool:
        self._ensure_frame()
        if self._bgr_cache is None:
            return False
        x1, y1, x2, y2 = EQUIP_COORDS["confirm_btn_roi"]
        return has_gold_coin_pixels(self._bgr_cache[y1:y2, x1:x2])

    def read_gold_text(self) -> str:
        txt = self._ocr_single_roi(EQUIP_COORDS["gold_roi"])
        if GOLD_RE.search(txt):
            return txt
        return self._ocr_single_roi(EQUIP_COORDS["gold_roi_fallback"])


class EquipStateMachine:
    """《第七史诗》高性能全自动换装确定性状态机（默认 dry_run=True 严格 0 点击，三重硬门禁 Fail-Closed）。"""

    def __init__(
        self,
        driver: EquipDriver | None,
        hero_tasks: list[dict[str, Any]],
        *,
        dry_run: bool = True,
        allow_paid_gold: bool = False,
        checkpoint_path: str = "",
        tap_wait_s: float = 0.08,
        poll_interval_s: float = 0.045,
        non_vault_buckets: dict[tuple[str, str, str], list[tuple[str, dict[str, float]]]] | None = None,
    ) -> None:
        self.driver = driver
        self.hero_tasks = list(hero_tasks)
        self.dry_run = bool(dry_run)
        self.allow_paid_gold = bool(allow_paid_gold)
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self.tap_wait_s = float(tap_wait_s)
        self.poll_interval_s = float(poll_interval_s)
        self.non_vault_buckets = non_vault_buckets
        self.tap_log: list[dict[str, Any]] = []
        self.checkpoint = load_checkpoint(self.checkpoint_path) if self.checkpoint_path else load_checkpoint("")

    def _safe_tap(self, xy: tuple[int, int], label: str, wait_s: float | None = None) -> None:
        if self.dry_run:
            raise EquipSafetyError("DRY_RUN_VIOLATION", f"--dry-run 模式下严禁任何点击: {label} {xy}")
        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法点击 {label}")
        w = self.tap_wait_s if wait_s is None else float(wait_s)
        self.tap_log.append({"xy": list(xy), "label": label, "wait_s": w})
        self.driver.tap(xy, wait_s=w, label=label)

    def _safe_swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int,
        label: str,
        wait_s: float = 0.25,
    ) -> None:
        if self.dry_run:
            raise EquipSafetyError("DRY_RUN_VIOLATION", f"--dry-run 模式下严禁任何滑动: {label}")
        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法滑动 {label}")
        self.tap_log.append({"swipe": [list(start_xy), list(end_xy)], "label": label, "duration_ms": duration_ms})
        self.driver.swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s, label=label)

    def _wait_until(self, pred: Callable[[], bool], *, timeout_s: float = 2.5, max_polls: int = 90) -> bool:
        assert self.driver is not None
        deadline = time.time() + timeout_s
        eff_polls = max_polls
        if self.poll_interval_s > 0:
            eff_polls = max(max_polls, int(timeout_s / max(self.poll_interval_s, 0.02)) + 10)
        for attempt in range(eff_polls):
            self.driver.refresh_frame()
            if pred():
                return True
            if self.poll_interval_s <= 0 or time.time() >= deadline:
                if attempt >= 2 or self.poll_interval_s > 0:
                    return False
            else:
                time.sleep(self.poll_interval_s)
        return False

    def _is_hero_completed(self, task: dict[str, Any]) -> bool:
        completed_dict = self.checkpoint.get("completed") or {}
        completed_dict_keys = {_norm_key(k) for k in completed_dict.keys()}
        completed_ids = {_norm_key(x) for x in self.checkpoint.get("completed_heroes") or ()}
        completed_names = {_norm_key(x) for x in self.checkpoint.get("completed_names") or ()}
        hid_k = _norm_key(task.get("hero_id"))
        hname_k = _norm_key(task.get("hero_name"))
        return (hid_k in completed_ids) or (hname_k in completed_names) or (hname_k in completed_dict_keys)

    def _persist_checkpoint(self) -> None:
        if self.checkpoint_path:
            save_checkpoint(self.checkpoint_path, self.checkpoint)

    def _read_page_title(self) -> str:
        assert self.driver is not None
        fn = getattr(self.driver, "read_page_title_text", None)
        if callable(fn):
            return str(fn() or "")
        return str(self.driver.read_hero_title_text() or "")

    def _ensure_on_hero_equip_tab(self) -> bool:
        assert self.driver is not None
        btn_fn = getattr(self.driver, "read_manage_btn_text", None)
        if not callable(btn_fn):
            return True
        for _ in range(3):
            self.driver.refresh_frame()
            title = self._read_page_title()
            if "管理装备" in title:
                self._safe_tap(EQUIP_COORDS["exit_manage_btn"], "exit_stuck_manage", wait_s=0.15)
                self._wait_until(lambda: "管理装备" not in self._read_page_title(), timeout_s=3.5)
                continue
            if "管理装备" in str(btn_fn() or ""):
                return True
            self._safe_tap(HERO_FILTER_COORDS["equipment_tab"], "hero_equipment_tab", wait_s=0.25)
            if self._wait_until(lambda: "管理装备" in str(btn_fn() or ""), timeout_s=1.5):
                return True
            self._safe_tap(HERO_FILTER_COORDS["drawer_btn"], "hero_filter_toggle_close", wait_s=0.25)
        return False

    def _ensure_sort_by_score(self) -> None:
        assert self.driver is not None
        sort_fn = getattr(self.driver, "read_sort_text", None)
        if not callable(sort_fn):
            return
        # 等待管理装备右侧排序纯文字框渐显稳定（防刚入页时读到空串/残字误点排序下拉浪费 ~0.85s）
        sort_txt = str(sort_fn() or "").strip()
        if ("分数" not in sort_txt) and ("装备" not in sort_txt):
            settled_txt = sort_txt

            def _sort_settled() -> bool:
                nonlocal settled_txt
                settled_txt = str(sort_fn() or "").strip()
                if "分数" in settled_txt or "装备" in settled_txt:
                    return True
                clean_cn = re.sub(r"[^\u4e00-\u9fff]", "", settled_txt)
                return len(clean_cn) >= 2

            self._wait_until(_sort_settled, timeout_s=0.45, max_polls=12)
            sort_txt = settled_txt
        if "分数" not in sort_txt and "装备" not in sort_txt:
            self._safe_tap(EQUIP_COORDS["sort_dropdown"], "sort_dropdown_open", wait_s=0.28)
            self._safe_tap(EQUIP_COORDS["sort_by_score"], "sort_by_score", wait_s=0.24)
            self._safe_tap(EQUIP_COORDS["filter_popup_close_safe"], "sort_popup_close", wait_s=0.24)

    def _enter_equip_manager(self) -> bool:
        assert self.driver is not None
        btn_fn = getattr(self.driver, "read_manage_btn_text", None)
        if not callable(btn_fn):
            # 兼容轻量 Mock 驱动（无页面状态栏时沿用确定性直进）
            self._safe_tap(HERO_FILTER_COORDS["equipment_tab"], "hero_equipment_tab", wait_s=self.tap_wait_s)
            self._safe_tap(HERO_FILTER_COORDS["manage_equip_btn"], "hero_manage_equip", wait_s=self.tap_wait_s)
            self._ensure_sort_by_score()
            return True

        # 切人后轮盘居中动画约 0.25s 期间会吞掉「管理装备」首次点击，短等稳定再点避免 7.5s 重试
        if self.tap_wait_s > 0:
            time.sleep(0.25)
        w_tap = 0.15 if self.tap_wait_s > 0 else 0.0
        for attempt_idx in range(2):
            self._safe_tap(HERO_FILTER_COORDS["manage_equip_btn"], "hero_manage_equip", wait_s=w_tap)
            # 加载 1,500+ 装备管理页需 ~1.5-3.1s，严禁在加载中途补点（管理装备页同坐标为「推荐装备」按钮）
            ok = self._wait_until(
                lambda: "管理装备" in self._read_page_title(),
                timeout_s=3.8,
                max_polls=100,
            )
            if ok:
                # 标题刚出现时管理装备页仍处于 ~0.35s 淡入输入锁期，短等解锁后再查排序与点筛选栏
                if self.tap_wait_s > 0:
                    time.sleep(0.35)
                    self.driver.refresh_frame()
                self._ensure_sort_by_score()
                return True
            if attempt_idx == 0:
                self._safe_tap(HERO_FILTER_COORDS["equipment_tab"], "hero_equipment_tab_retry", wait_s=0.25)
        return False

    def _apply_hero_filter_drawer(self, attr: str | None, role: str | None, grade: str | None) -> None:
        self._safe_tap(HERO_FILTER_COORDS["drawer_btn"], "hero_filter_open", wait_s=min(0.20, self.tap_wait_s + 0.12))
        self._safe_tap(HERO_FILTER_COORDS["attributes"]["all"], "hero_attr_all", wait_s=self.tap_wait_s)
        if attr and attr in HERO_FILTER_COORDS["attributes"]:
            self._safe_tap(HERO_FILTER_COORDS["attributes"][attr], f"hero_attr:{attr}", wait_s=self.tap_wait_s)

        self._safe_tap(HERO_FILTER_COORDS["classes"]["all"], "hero_class_all", wait_s=self.tap_wait_s)
        if role and role in HERO_FILTER_COORDS["classes"]:
            self._safe_tap(HERO_FILTER_COORDS["classes"][role], f"hero_class:{role}", wait_s=self.tap_wait_s)

        self._safe_tap(HERO_FILTER_COORDS["grades"]["all"], "hero_grade_all", wait_s=self.tap_wait_s)
        if grade and grade in HERO_FILTER_COORDS["grades"]:
            self._safe_tap(HERO_FILTER_COORDS["grades"][grade], f"hero_grade:{grade}", wait_s=self.tap_wait_s)

        self._safe_tap(HERO_FILTER_COORDS["drawer_btn"], "hero_filter_close", wait_s=min(0.30, self.tap_wait_s + 0.22))

    def _walk_small_bucket_by_title(
        self,
        name_zh: str,
        *,
        max_steps: int = MAX_BUCKET_WALK_STEPS,
    ) -> tuple[bool, dict[str, Any]]:
        """小桶 100% 召回兜底：单步点 (1100,335) 逐一居中并读 10ms 清晰左上角标题，零跳人零立绘干扰。"""
        assert self.driver is not None
        self.driver.refresh_frame()
        prev_title = self._read_page_title()
        ok0, sc0 = verify_hero_title(prev_title, name_zh)
        if ok0:
            return True, {"bucket_walk": True, "step": 0, "title_text": prev_title, "title_score": round(sc0, 3)}
        seen_titles: set[str] = {prev_title} if prev_title else set()
        same_streak = 0
        w_step = 0.18 if self.tap_wait_s > 0 else 0.0

        for step in range(1, max_steps + 1):
            self._safe_tap(HERO_WHEEL_STEP_NEXT_XY, f"hero_bucket_walk:{name_zh}:s{step}", wait_s=w_step)
            self.driver.refresh_frame()
            ttl = self._read_page_title()
            ok_t, sc_t = verify_hero_title(ttl, name_zh)
            if ok_t:
                return True, {
                    "bucket_walk": True,
                    "step": step,
                    "title_text": ttl,
                    "title_score": round(sc_t, 3),
                }
            if not ttl or ttl == prev_title:
                same_streak += 1
                if same_streak >= 2:
                    break
            else:
                same_streak = 0
                seen_titles.add(ttl)
                prev_title = ttl
        return False, {"bucket_walk_exhausted": True, "visited_count": len(seen_titles)}

    def _select_hero_with_filter(self, task: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        """零惯性 100% 召回选人：当前已选 -> 内置筛选+8行批量OCR -> 小桶逐行标题栏单步兜底 -> 全星级安全网。"""
        assert self.driver is not None
        attr = task.get("attribute")
        role = task.get("role")
        grade = task.get("grade")
        name_zh = str(task.get("name_zh") or task.get("hero_name") or "")

        if not self._ensure_on_hero_equip_tab():
            return False, {"reason": "无法返回英雄装备页签"}

        has_live_ui = callable(getattr(self.driver, "read_manage_btn_text", None))
        if has_live_ui:
            self.driver.refresh_frame()
            cur_hdr0 = self._read_page_title()
            ok0, sc0 = verify_hero_title(cur_hdr0, name_zh)
            if ok0:
                return True, {"page": 0, "already_selected": True, "title_text": cur_hdr0, "title_score": round(sc0, 3)}

        # 1) 打开英雄页内置筛选抽屉并按 属性 + 职业 + 级别 精准过滤
        self._apply_hero_filter_drawer(attr, role, grade)

        # 2) 快速路径：Tap-to-Advance 固定 8 行批量 OCR（严禁滑动英雄列表）
        prev_sig: tuple[str, tuple[str, ...]] | None = None
        tol = int(HERO_FILTER_COORDS["hero_list_probe_tolerance_px"])
        probe_x = int(HERO_FILTER_COORDS["hero_list_probe_x"])
        probe_dy = int(HERO_FILTER_COORDS["hero_list_probe_y_offset"])
        advanced_pages = 0

        for page in range(MAX_HERO_LIST_PAGES):
            self.driver.refresh_frame()
            cur_hdr = self._read_page_title() if has_live_ui else ""
            if has_live_ui:
                ok_h, sc_h = verify_hero_title(cur_hdr, name_zh)
                if ok_h:
                    return True, {"page": page, "title_text": cur_hdr, "matched_in_header": True, "title_score": round(sc_h, 3)}

            entries = self.driver.read_hero_list_entries()
            row_texts = tuple(str(e.get("text") or "").strip() for e in entries)
            sig = (cur_hdr, row_texts)

            scored: list[tuple[float, dict[str, Any]]] = []
            recognized_ys: list[int] = []
            populated_by_y: dict[int, float] = {}
            for ent in entries:
                txt = str(ent.get("text") or "").strip()
                xy = ent.get("xy")
                y_val = int(ent["y"]) if "y" in ent else (int(xy[1]) if isinstance(xy, (list, tuple)) else 0)
                mean_val = float(ent.get("mean", 100.0 if ent.get("populated", bool(txt)) else 0.0))
                if y_val:
                    populated_by_y[y_val] = mean_val
                clean = re.sub(r"[^\u4e00-\u9fffA-Za-z]", "", txt)
                if len(clean) >= 2 and y_val:
                    recognized_ys.append(y_val)
                ok_m, score = fuzzy_match_hero_name(txt, name_zh)
                if ok_m:
                    scored.append((score, ent))

            scored.sort(key=lambda pair: pair[0], reverse=True)
            for score, ent in scored:
                xy = tuple(ent["xy"])
                self._safe_tap((int(xy[0]), int(xy[1])), f"hero_list_select:{name_zh}", wait_s=min(0.25, self.tap_wait_s + 0.17))
                ok_title = False
                title_text = ""
                title_score = 0.0
                if has_live_ui:
                    def _check_title() -> bool:
                        nonlocal title_text, title_score
                        title_text = self.driver.read_hero_title_text()
                        ok_t, title_score = verify_hero_title(title_text, name_zh)
                        return ok_t

                    ok_title = self._wait_until(_check_title, timeout_s=1.2, max_polls=20)
                else:
                    self.driver.refresh_frame()
                    title_text = self.driver.read_hero_title_text()
                    ok_title, title_score = verify_hero_title(title_text, name_zh)
                if ok_title:
                    return True, {
                        "page": page,
                        "list_score": round(score, 3),
                        "title_text": title_text,
                        "title_score": round(title_score, 3),
                    }

            # <=3 字短名盲区探针（优先探测未识别行）
            if len(_clean_ocr_text(name_zh)) <= 3:
                for ry in HERO_FILTER_COORDS["hero_list_probe_ys"]:
                    if any(abs(ry - iy) <= tol for iy in recognized_ys):
                        continue
                    if populated_by_y and (ry in populated_by_y) and populated_by_y[ry] <= 30.0:
                        continue
                    self._safe_tap(
                        (probe_x, ry + probe_dy),
                        f"hero_list_probe:{name_zh}:y{ry}",
                        wait_s=min(0.20, self.tap_wait_s + 0.12),
                    )
                    self.driver.refresh_frame()
                    title_text = self.driver.read_hero_title_text()
                    ok_title, title_score = verify_hero_title(title_text, name_zh)
                    if ok_title:
                        return True, {
                            "page": page,
                            "probe_fallback": True,
                            "probe_y": ry,
                            "title_text": title_text,
                            "title_score": round(title_score, 3),
                        }

            if prev_sig is not None and sig == prev_sig:
                break
            prev_sig = sig

            # Tap-to-Advance：点击最底部已填充角色卡居中，精确下翻 5 行零惯性
            adv_y: int | None = None
            for cy in HERO_FILTER_COORDS["hero_list_advance_ys"]:
                if populated_by_y:
                    if populated_by_y.get(cy, 0.0) > 35.0:
                        adv_y = cy
                        break
                elif entries:
                    adv_y = cy
                    break
            if adv_y is None:
                break
            advanced_pages += 1
            self._safe_tap(
                (probe_x, adv_y),
                f"hero_wheel_advance:p{page}:y{adv_y}",
                wait_s=0.52 if self.tap_wait_s > 0 else 0.0,
            )

        # 3) 100% 召回兜底：小桶内单步逐行点击 + 读清晰 10ms 左上角标题栏（先重套筛选回顶，绝不漏人）
        if attr or role:
            if advanced_pages > 0 or has_live_ui:
                self._apply_hero_filter_drawer(attr, role, grade)
            ok_walk, walk_meta = self._walk_small_bucket_by_title(name_zh)
            if ok_walk:
                return True, walk_meta
            # 若带星级筛选未找到（如 5★/4★ 未升满或星级边际差异），放宽星级为 All 再单步兜底 1 次
            if grade is not None:
                self._apply_hero_filter_drawer(attr, role, None)
                ok_walk2, walk_meta2 = self._walk_small_bucket_by_title(name_zh, max_steps=MAX_BUCKET_WALK_STEPS + 6)
                if ok_walk2:
                    walk_meta2["grade_relaxed"] = True
                    return True, walk_meta2

        return False, {"reason": f"未在筛选列表找到并确认英雄「{name_zh}」"}

    def _wait_stat_popup_closed(self, label: str) -> None:
        """视觉等待主/副属性单选弹窗自动关闭（消除大桶重排竞态；超时才安全补点 (450, 100)）。"""
        assert self.driver is not None
        chk_fn = getattr(self.driver, "read_stat_popup_check_text", None)
        if not callable(chk_fn):
            return
        closed = self._wait_until(
            lambda: ("全部" not in str(chk_fn() or "")) and ("生命值" not in str(chk_fn() or "")),
            timeout_s=0.75,
            max_polls=16,
        )
        if not closed:
            self._safe_tap(EQUIP_COORDS["filter_popup_close_safe"], f"{label}_fallback_close", wait_s=0.22)

    def _apply_slot_filters(
        self,
        item: dict[str, Any],
        filter_state: dict[str, Any],
        *,
        force_tab_reset: bool = False,
    ) -> None:
        """状态化、无左移冲突六重筛选：套装不变跳过、主/副属性自动关闭+视觉确认、逆序清槽防左移。"""
        slot = str(item["slot"])
        w_btn = 0.28 if self.tap_wait_s > 0 else 0.0
        w_opt = 0.22 if self.tap_wait_s > 0 else 0.0

        if force_tab_reset:
            if slot != "Weapon":
                self._safe_tap(EQUIP_COORDS["slot_tabs"][slot], f"slot_tab:{slot}", wait_s=w_btn)
        else:
            self._safe_tap(EQUIP_COORDS["slot_tabs"][slot], f"slot_tab:{slot}", wait_s=w_btn)
        # 切换部位页签会自动重置主能力值
        filter_state["main"] = None

        # 1) 套装（多选不自动关闭：All -> 目标套装 -> (450, 100)；同英雄连续槽位套装不变直接跳过）
        target_set = str(item.get("set") or "").strip()
        if filter_state.get("set") != target_set:
            self._safe_tap(EQUIP_COORDS["filter_btns"]["set"], "filter_set_open", wait_s=w_btn)
            self._safe_tap(EQUIP_SET_FILTER_COORDS["All"], "filter_set_all", wait_s=w_opt)
            if target_set in EQUIP_SET_FILTER_COORDS:
                self._safe_tap(EQUIP_SET_FILTER_COORDS[target_set], f"filter_set:{target_set}", wait_s=w_opt)
            self._safe_tap(EQUIP_COORDS["set_popup_close_safe"], "filter_set_close", wait_s=w_btn)
            filter_state["set"] = target_set

        # 2) 主能力值（仅右三部位需要；单选点中自动关闭，无需 450,100）
        if slot in RIGHT_SIDE_SLOTS:
            main_type = str((item.get("main") or {}).get("type") or "").strip()
            if main_type and filter_state.get("main") != main_type:
                self._safe_tap(EQUIP_COORDS["filter_btns"]["main"], "filter_main_open", wait_s=w_btn)
                main_xy = EQUIP_STAT_FILTER_COORDS.get(main_type, EQUIP_STAT_FILTER_COORDS["All"])
                self._safe_tap(main_xy, f"filter_main:{main_type}", wait_s=w_opt)
                self._wait_stat_popup_closed("filter_main")
                filter_state["main"] = main_type

        # 3) 最优最小副属性集 + 最长公共前缀 k + 3->k 逆序清 All + k->3 正序设置（彻底消除左移错位）
        cur_subs: list[str | None] = filter_state.setdefault("subs", [None, None, None, None])
        min_subs = item.get("minimal_subs")
        if not isinstance(min_subs, list) or not min_subs:
            min_subs = best_minimal_subs(item, self.non_vault_buckets)
        new_subs: list[str | None] = [str(x) for x in min_subs[:4] if str(x) in EQUIP_STAT_FILTER_COORDS]
        while len(new_subs) < 4:
            new_subs.append(None)

        k = 0
        while k < 4 and cur_subs[k] == new_subs[k]:
            k += 1

        # 3a: 严格 3 -> k 逆序清空，杜绝左移污染
        for i in range(3, k - 1, -1):
            if cur_subs[i] is not None:
                self._safe_tap(EQUIP_COORDS["filter_btns"][f"sub{i + 1}"], f"filter_sub{i + 1}_clear_open", wait_s=w_btn)
                self._safe_tap(EQUIP_STAT_FILTER_COORDS["All"], f"filter_sub{i + 1}_clear_all", wait_s=w_opt)
                self._wait_stat_popup_closed(f"filter_sub{i + 1}_clear")
                cur_subs[i] = None

        # 3b: k -> 3 正序设值（单选自动关闭 + 视觉关闭等待）
        for i in range(k, 4):
            st = new_subs[i]
            if st is not None:
                self._safe_tap(EQUIP_COORDS["filter_btns"][f"sub{i + 1}"], f"filter_sub{i + 1}_open", wait_s=w_btn)
                self._safe_tap(EQUIP_STAT_FILTER_COORDS[st], f"filter_sub{i + 1}:{st}", wait_s=w_opt)
                self._wait_stat_popup_closed(f"filter_sub{i + 1}")
                cur_subs[i] = st

        if self.tap_wait_s > 0:
            time.sleep(0.14)

    def _verify_current_card(self, item: dict[str, Any]) -> tuple[bool, bool, int, Any]:
        """校验当前已点击格子的左卡，返回 (matched, is_no_item_card, rescans_added, detail)。"""
        assert self.driver is not None
        fast_fn = getattr(self.driver, "verify_left_card_fast_current", None)
        if callable(fast_fn):
            fast_res = fast_fn(item)
            if fast_res is not None:
                ok, miss, r_cnt = fast_res
                return ok, ("no_item_card" in miss), r_cnt, {"miss": miss, "fast": True}

        card_text = self.driver.read_gear_card_text()
        compact_cur = rf._compact_text(card_text)
        if (not compact_cur) or ("战斗力" in compact_cur) or ("夹攻率" in compact_cur):
            return False, True, 0, {"miss": ["no_item_card"], "raw": card_text}
        verdict = verify_gear_card(card_text, item)
        rescans = 0
        if not verdict["matched"] and verdict["needs_rescan"]:
            rescans += 1
            rescan_text = self.driver.rescan_substats_2x()
            verdict = verify_gear_card(card_text, item, rescan_text=rescan_text)
        verdict["raw_compact"] = compact_cur
        return verdict["matched"], False, rescans, verdict

    def _find_and_select_slot_item(
        self,
        item: dict[str, Any],
        filter_state: dict[str, Any],
        *,
        force_tab_reset: bool,
    ) -> dict[str, Any]:
        assert self.driver is not None
        self._apply_slot_filters(item, filter_state, force_tab_reset=force_tab_reset)
        prev_sig = ""
        same_count = 0
        last_detail: Any = {}
        rescans_used = 0
        scanned = 0
        swipe_sx, swipe_sy, swipe_ex, swipe_ey, swipe_ms = EQUIP_COORDS["grid_swipe_down"]
        grid_xs = EQUIP_COORDS["grid_xs"]
        grid_ys = EQUIP_COORDS["grid_ys"]
        w_tile = 0.22 if self.tap_wait_s > 0 else 0.0

        for page_idx in range(MAX_GRID_PAGES):
            if scanned >= MAX_GRID_CELLS:
                break
            hit_empty = False
            for gi in range(10):
                if scanned >= MAX_GRID_CELLS:
                    hit_empty = True
                    break
                row_idx = gi // 5
                col_idx = gi % 5
                x = grid_xs[col_idx]
                y = grid_ys[row_idx]
                scanned += 1
                self._safe_tap((x, y), f"grid_cell:{item['slot']}:p{page_idx}#{gi}", wait_s=w_tile)
                self.driver.refresh_frame()
                matched, no_card, r_add, detail = self._verify_current_card(item)
                rescans_used += r_add
                # g0 瞬态防抖：若首格恰好遇到筛选弹层刚关完未弹左卡，安全补等 1 次重击 g0，绝不误判空网格
                if no_card and page_idx == 0 and gi == 0:
                    chk_fn = getattr(self.driver, "read_stat_popup_check_text", None)
                    if callable(chk_fn) and ("全部" in str(chk_fn() or "")):
                        self._safe_tap(EQUIP_COORDS["filter_popup_close_safe"], "g0_popup_dismiss", wait_s=0.22)
                    elif self.tap_wait_s > 0:
                        time.sleep(0.25)
                    self._safe_tap((x, y), f"grid_cell_retry:{item['slot']}:p0#0", wait_s=w_tile)
                    self.driver.refresh_frame()
                    matched, no_card, r_add2, detail = self._verify_current_card(item)
                    rescans_used += r_add2
                last_detail = detail
                if matched:
                    return {
                        "matched": True,
                        "slot": item["slot"],
                        "item_id": item.get("id", ""),
                        "page": page_idx,
                        "tile_tag": f"p{page_idx}#{gi}",
                        "cell": [x, y],
                        "row": row_idx,
                        "col": col_idx,
                        "scanned": scanned,
                        "rescans": rescans_used,
                        "detail": detail,
                    }
                if no_card:
                    hit_empty = True
                    break
                cur_sig = json.dumps(detail, ensure_ascii=False, sort_keys=True) if isinstance(detail, dict) else str(detail)
                if prev_sig and cur_sig == prev_sig and not getattr(detail, "get", lambda *_: False)("fast"):
                    same_count += 1
                    if same_count >= 2:
                        hit_empty = True
                        break
                else:
                    same_count = 0
                prev_sig = cur_sig
            if hit_empty or scanned >= MAX_GRID_CELLS:
                break
            if page_idx + 1 < MAX_GRID_PAGES:
                self._safe_swipe(
                    (swipe_sx, swipe_sy),
                    (swipe_ex, swipe_ey),
                    swipe_ms,
                    f"grid_swipe:{item['slot']}:p{page_idx + 1}",
                    wait_s=0.30 if self.tap_wait_s > 0 else 0.0,
                )

        return {
            "matched": False,
            "slot": item["slot"],
            "item_id": item.get("id", ""),
            "scanned": scanned,
            "rescans": rescans_used,
            "detail": last_detail,
        }

    def run(self) -> dict[str, Any]:
        """执行自动换装（默认 dry_run=True 严格 0 点击；execute 受三重门禁与双锁金币保护）。"""
        if self.dry_run:
            preview_heroes: list[dict[str, Any]] = []
            skipped_resume = 0
            for task in self.hero_tasks:
                resumed = self._is_hero_completed(task)
                if resumed:
                    skipped_resume += 1
                preview_heroes.append(
                    {
                        "hero_id": task["hero_id"],
                        "hero_name": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "wave": task["wave"],
                        "attribute": task["attribute"],
                        "role": task["role"],
                        "grade": task["grade"],
                        "changed_slots": [c["slot"] for c in task["changes"]],
                        "minimal_subs": {c["slot"]: c.get("minimal_subs", []) for c in task["changes"]},
                        "already_completed": resumed,
                    }
                )
            return {
                "schema_version": EQUIP_SCHEMA_VERSION,
                "mode": "dry_run",
                "status": "DRY_RUN_READY",
                "allow_paid_gold": self.allow_paid_gold,
                "total_heroes": len(self.hero_tasks),
                "pending_heroes": len(self.hero_tasks) - skipped_resume,
                "skipped_from_checkpoint": skipped_resume,
                "total_taps": 0,
                "heroes": preview_heroes,
            }

        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", "执行模式必须提供有效 EquipDriver")
        self.driver.verify_environment()

        completed: list[dict[str, Any]] = []
        skipped_resume: list[str] = []
        skipped_incomplete: list[dict[str, Any]] = []
        has_live_ui = callable(getattr(self.driver, "read_manage_btn_text", None))

        for task in self.hero_tasks:
            if self._is_hero_completed(task):
                skipped_resume.append(task["hero_name"])
                continue

            t0 = time.time()
            found, hero_meta = self._select_hero_with_filter(task)
            t_sel = time.time()
            if not found:
                rec = {
                    "hero": task["hero_name"],
                    "hero_id": task["hero_id"],
                    "hero_name": task["hero_name"],
                    "zh": task["name_zh"],
                    "name_zh": task["name_zh"],
                    "wave": task["wave"],
                    "status": "skipped_hero_not_found",
                    "elapsed_s": round(time.time() - t0, 2),
                    "details": hero_meta,
                }
                skipped_incomplete.append(rec)
                self.checkpoint["skipped_heroes"].append(rec)
                self.checkpoint["failed"][task["hero_name"]] = rec
                self._persist_checkpoint()
                continue

            if not self._enter_equip_manager():
                rec = {
                    "hero": task["hero_name"],
                    "hero_id": task["hero_id"],
                    "hero_name": task["hero_name"],
                    "zh": task["name_zh"],
                    "name_zh": task["name_zh"],
                    "wave": task["wave"],
                    "status": "eqm_enter_failed",
                    "elapsed_s": round(time.time() - t0, 2),
                }
                skipped_incomplete.append(rec)
                self.checkpoint["skipped_heroes"].append(rec)
                self.checkpoint["failed"][task["hero_name"]] = rec
                self._persist_checkpoint()
                continue
            t_enter = time.time()

            self.driver.refresh_frame()
            gold_before = rf.parse_gold_amount(self.driver.read_gold_text())

            filter_state: dict[str, Any] = {"set": None, "main": None, "subs": [None, None, None, None]}
            slot_results: list[dict[str, Any]] = []
            matched_map: dict[str, str] = {}
            failed_slot: dict[str, Any] | None = None
            filter_s = 0.0
            scan_s = 0.0
            tiles_checked = 0

            for idx, item in enumerate(task["changes"]):
                tf0 = time.time()
                # 将筛选与扫描耗时分开统计
                orig_apply = self._apply_slot_filters
                apply_elapsed = 0.0

                def _timed_apply(it_arg: dict[str, Any], st_arg: dict[str, Any], *, force_tab_reset: bool = False) -> None:
                    nonlocal apply_elapsed
                    t_a0 = time.time()
                    orig_apply(it_arg, st_arg, force_tab_reset=force_tab_reset)
                    apply_elapsed = time.time() - t_a0

                self._apply_slot_filters = _timed_apply  # type: ignore[method-assign]
                try:
                    sres = self._find_and_select_slot_item(item, filter_state, force_tab_reset=(idx == 0))
                finally:
                    self._apply_slot_filters = orig_apply  # type: ignore[method-assign]
                total_slot_s = time.time() - tf0
                filter_s += apply_elapsed
                scan_s += max(0.0, total_slot_s - apply_elapsed)
                tiles_checked += int(sres.get("scanned", 0))
                slot_results.append(sres)
                if not sres["matched"]:
                    failed_slot = sres
                    break
                matched_map[item["slot"]] = str(sres.get("tile_tag") or f"p{sres.get('page', 0)}#0")

            # 门禁 1：按英雄原子应用——任一部位未 100% 匹配立即点重置 (415,670) 并退出管理装备 (28,35)
            w_reset = 0.20 if self.tap_wait_s > 0 else 0.0
            w_exit = 0.15 if self.tap_wait_s > 0 else 0.0
            if failed_slot is not None:
                self._safe_tap(EQUIP_COORDS["reset_btn"], f"hero_atomic_reset:{task['name_zh']}", wait_s=w_reset)
                self._safe_tap(
                    EQUIP_COORDS["exit_manage_btn"],
                    f"exit_manage_after_reset:{task['name_zh']}",
                    wait_s=w_exit,
                )
                if has_live_ui:
                    self._wait_until(lambda: "管理装备" not in self._read_page_title(), timeout_s=3.5)
                rec = {
                    "hero": task["hero_name"],
                    "hero_id": task["hero_id"],
                    "hero_name": task["hero_name"],
                    "zh": task["name_zh"],
                    "name_zh": task["name_zh"],
                    "wave": task["wave"],
                    "status": "skipped_incomplete",
                    "rolled_back": True,
                    "failed_slot": failed_slot["slot"],
                    "matched": matched_map,
                    "elapsed_s": round(time.time() - t0, 2),
                    "slot_results": slot_results,
                }
                skipped_incomplete.append(rec)
                self.checkpoint["skipped_heroes"].append(rec)
                self.checkpoint["failed"][task["hero_name"]] = rec
                self._persist_checkpoint()
                continue

            # 门禁 2：免费换装 0 金币双保险硬锁（OCR + 金币图标像素双校验）
            ta0 = time.time()
            w_close = 0.12 if self.tap_wait_s > 0 else 0.0
            self._safe_tap(
                EQUIP_COORDS["filter_popup_close_safe"],
                f"close_card_before_apply:{task['name_zh']}",
                wait_s=w_close,
            )
            self._safe_tap(EQUIP_COORDS["change_gear_btn"], f"change_gear:{task['name_zh']}", wait_s=w_reset)

            btn_text = ""
            if has_live_ui:
                def _wait_confirm_pop() -> bool:
                    nonlocal btn_text
                    btn_text = self.driver.read_confirm_button_text()
                    return CONFIRM_BUTTON_REQUIRED_KEYWORD in rf._compact_text(btn_text)

                self._wait_until(_wait_confirm_pop, timeout_s=2.5, max_polls=30)
                btn_text = self.driver.read_confirm_button_text()
            else:
                self.driver.refresh_frame()
                btn_text = self.driver.read_confirm_button_text()

            coin_fn = getattr(self.driver, "has_confirm_gold_coin", None)
            coin_alert = bool(coin_fn()) if callable(coin_fn) else False
            btn_check = verify_confirm_equip_button(
                btn_text,
                allow_paid_gold=self.allow_paid_gold,
                coin_alert=coin_alert,
            )
            if not btn_check["ok"]:
                w_cancel = 0.25 if self.tap_wait_s > 0 else 0.0
                self._safe_tap(EQUIP_COORDS["cancel_btn"], f"cancel_blocked_equip:{task['name_zh']}", wait_s=w_cancel)
                self._safe_tap(
                    EQUIP_COORDS["reset_btn"],
                    f"reset_after_blocked_equip:{task['name_zh']}",
                    wait_s=w_reset,
                )
                self._safe_tap(
                    EQUIP_COORDS["exit_manage_btn"],
                    f"exit_after_blocked_equip:{task['name_zh']}",
                    wait_s=w_exit,
                )
                if has_live_ui:
                    self._wait_until(lambda: "管理装备" not in self._read_page_title(), timeout_s=3.5)
                raise EquipSafetyError(
                    btn_check["code"],
                    f"英雄「{task['name_zh']}」换装确认熔断: {btn_check['reason']}",
                    {
                        "hero": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "confirm_check": btn_check,
                        "total_taps": len(self.tap_log),
                    },
                )

            self._safe_tap(EQUIP_COORDS["confirm_btn"], f"confirm_equip:{task['name_zh']}", wait_s=0.35 if self.tap_wait_s > 0 else 0.0)
            if has_live_ui:
                self._wait_until(
                    lambda: CONFIRM_BUTTON_REQUIRED_KEYWORD not in rf._compact_text(self.driver.read_confirm_button_text()),
                    timeout_s=2.5,
                    max_polls=30,
                )
                if self.tap_wait_s > 0:
                    time.sleep(0.15)
            self.driver.refresh_frame()
            gold_after = rf.parse_gold_amount(self.driver.read_gold_text())
            gold_spent = (gold_before - gold_after) if (gold_before is not None and gold_after is not None) else None

            self._safe_tap(EQUIP_COORDS["exit_manage_btn"], f"exit_manage:{task['name_zh']}", wait_s=0.15 if self.tap_wait_s > 0 else 0.0)
            if has_live_ui:
                self._wait_until(lambda: "管理装备" not in self._read_page_title(), timeout_s=3.5)
            apply_s = time.time() - ta0

            if (not self.allow_paid_gold) and (gold_spent is not None) and gold_spent != 0:
                raise EquipSafetyError(
                    "GOLD_SPENT_DETECTED",
                    f"英雄「{task['name_zh']}」确认换装后检测到金币变化: {gold_before} -> {gold_after} (差额 {gold_spent})",
                    {
                        "hero": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "gold_before": gold_before,
                        "gold_after": gold_after,
                        "gold_spent": gold_spent,
                    },
                )

            # 门禁 3：每完成 1 名英雄持久化双兼容 checkpoint 并记录分阶段耗时
            now_iso = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
            timing = {
                "select_s": round(t_sel - t0, 2),
                "enter_s": round(t_enter - t_sel, 2),
                "filter_s": round(filter_s, 2),
                "scan_s": round(scan_s, 2),
                "apply_s": round(apply_s, 2),
                "tiles_checked": tiles_checked,
            }
            hero_rec = {
                "hero": task["hero_name"],
                "hero_id": task["hero_id"],
                "hero_name": task["hero_name"],
                "zh": task["name_zh"],
                "name_zh": task["name_zh"],
                "wave": task["wave"],
                "status": "applied",
                "slots_swapped": len(task["changes"]),
                "matched": matched_map,
                "gold_before": gold_before,
                "gold_after": gold_after,
                "gold_spent": gold_spent,
                "elapsed_s": round(time.time() - t0, 2),
                "timing": timing,
                "timestamp": now_iso,
                "hero_match": hero_meta,
                "slot_results": slot_results,
            }
            completed.append(hero_rec)
            self.checkpoint["completed"][task["hero_name"]] = hero_rec
            self.checkpoint["failed"].pop(task["hero_name"], None)
            if task["hero_id"] not in self.checkpoint["completed_heroes"]:
                self.checkpoint["completed_heroes"].append(task["hero_id"])
            if task["hero_name"] not in self.checkpoint["completed_names"]:
                self.checkpoint["completed_names"].append(task["hero_name"])
            self.checkpoint["records"].append(hero_rec)
            self._persist_checkpoint()

        return {
            "schema_version": EQUIP_SCHEMA_VERSION,
            "mode": "execute",
            "status": "COMPLETED",
            "allow_paid_gold": self.allow_paid_gold,
            "completed_count": len(completed),
            "skipped_from_checkpoint": len(skipped_resume),
            "skipped_incomplete_count": len(skipped_incomplete),
            "total_taps": len(self.tap_log),
            "completed": completed,
            "skipped_resume": skipped_resume,
            "skipped_incomplete": skipped_incomplete,
        }


def _write_equip_audit(
    audit_json_path: str,
    audit_md_path: str,
    summary: dict[str, Any],
) -> None:
    if not audit_json_path:
        return
    _atomic_write_json(audit_json_path, summary)
    if audit_md_path:
        lines = [
            "# 《第七史诗》高性能全自动换装审计报告",
            "",
            f"- 模式：`{summary.get('mode')}` | 状态：`{summary.get('status')}` | 允许付金币：`{summary.get('allow_paid_gold')}`",
            f"- 完成英雄数：`{summary.get('completed_count', 0)}` | 断点跳过：`{summary.get('skipped_from_checkpoint', 0)}` "
            f"| 回滚跳过：`{summary.get('skipped_incomplete_count', 0)}` | 总点击：`{summary.get('total_taps', 0)}`",
        ]
        if summary.get("error"):
            lines.append(f"- 熔断错误：`{summary['error']}`")
        os.makedirs(os.path.dirname(os.path.abspath(audit_md_path)) or ".", exist_ok=True)
        with open(audit_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def run_equip_cli(args: Any) -> int:
    """e7_cli.py equip 子命令入口（默认 --dry-run，显式 --execute 才实机换装）。"""
    ge._ensure_utf8_stdout()
    base_path = str(getattr(args, "base", "") or os.environ.get("E7_EXPORT_JSON", "")).strip()
    plan_path = str(getattr(args, "plan", "") or "").strip()
    if not base_path or not plan_path:
        print("错误：必须提供 --base（或 E7_EXPORT_JSON）与 --plan 参数。", file=sys.stderr)
        return 2
    with open(base_path, "r", encoding="utf-8") as f:
        base_data = json.load(f)
    with open(plan_path, "r", encoding="utf-8") as f:
        plan_data = json.load(f)

    raw_path = str(getattr(args, "raw_export", "") or getattr(args, "raw", "") or "").strip()
    raw_data = None
    if raw_path:
        with open(raw_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)

    summary_path = str(getattr(args, "summary", "") or "").strip()
    summary_data = None
    if summary_path:
        with open(summary_path, "r", encoding="utf-8") as f:
            summary_data = json.load(f)

    fribbels_dir = str(getattr(args, "fribbels_dir", "") or os.environ.get("E7_FRIBBELS_DIR", "")).strip()
    herodata_path = str(getattr(args, "herodata", "") or "").strip() or _probe_fribbels_resource(
        fribbels_dir, ("data/cache/herodata.json", "herodata.json")
    )
    locale_zh_path = str(getattr(args, "locale_zh", "") or "").strip() or _probe_fribbels_resource(
        fribbels_dir, ("data/locales/zh/translation.json", "locales/zh/translation.json")
    )

    tasks = build_equip_plan(
        base_data,
        plan_data,
        raw_data=raw_data,
        summary_data=summary_data,
        herodata=herodata_path or None,
        locale_zh=locale_zh_path or None,
        fribbels_dir=fribbels_dir,
        waves=str(getattr(args, "waves", "") or "").strip() or None,
        only=str(getattr(args, "only", "") or "").strip() or None,
    )

    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    allow_paid_gold = bool(getattr(args, "allow_paid_gold", False))
    checkpoint_path = str(getattr(args, "checkpoint", "") or "").strip()
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    resolved = be.resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
    if resolved is not None:
        audit_json_path, audit_md_path = resolved
        if not audit_log and out_dir:
            ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
            slug = re.sub(r"[^A-Za-z0-9_-]+", "_", wave_label).strip("_")
            stem = os.path.join(out_dir, f"equip_audit_{slug}_{ts_tag}" if slug else f"equip_audit_{ts_tag}")
            audit_json_path, audit_md_path = f"{stem}.json", f"{stem}.md"
    else:
        audit_json_path, audit_md_path = "", ""

    driver: AdbEquipDriver | None = None
    if is_execute:
        inst_raw = getattr(args, "nemu_instance_id", None)
        driver = AdbEquipDriver(
            adb=str(getattr(args, "adb", "") or "").strip(),
            serial=str(getattr(args, "serial", "") or "").strip(),
            nemu_folder=str(getattr(args, "nemu_folder", "") or "").strip(),
            nemu_instance_id=int(inst_raw) if inst_raw is not None and str(inst_raw).strip() != "" else None,
            out_dir=out_dir,
        )

    sm = EquipStateMachine(
        driver,
        tasks,
        dry_run=not is_execute,
        allow_paid_gold=allow_paid_gold,
        checkpoint_path=checkpoint_path,
    )
    try:
        res = sm.run()
        _write_equip_audit(audit_json_path, audit_md_path, res)
        if getattr(args, "json_out", False):
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[equip] mode={res['mode']} status={res['status']} "
                f"heroes={len(tasks)} taps={res.get('total_taps', 0)} "
                f"allow_paid_gold={allow_paid_gold}"
            )
            for h in res.get("heroes") or res.get("completed") or ():
                slots_txt = ",".join(h.get("changed_slots") or list((h.get("matched") or {}).keys()))
                tm = h.get("timing") or {}
                t_info = f" | {h.get('elapsed_s')}s {tm}" if tm else ""
                print(f"  - {h.get('name_zh') or h.get('hero_name')} ({h.get('hero_name')}): {slots_txt}{t_info}")
        return 0
    except EquipSafetyError as exc:
        err_payload = {
            "schema_version": EQUIP_SCHEMA_VERSION,
            "mode": "execute" if is_execute else "dry_run",
            "status": "ABORTED",
            "allow_paid_gold": allow_paid_gold,
            "total_taps": len(sm.tap_log),
            "error": str(exc),
            "code": exc.code,
            "details": exc.details,
        }
        _write_equip_audit(audit_json_path, audit_md_path, err_payload)
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[equip] 熔断中止: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()
