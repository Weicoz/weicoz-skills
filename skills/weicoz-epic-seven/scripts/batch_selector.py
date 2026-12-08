#!/usr/bin/env python3
"""《第七史诗》批量强化智能选装计划 + 实机五元组核验选装 + registry.json 一键生成器。"""
from __future__ import annotations

import json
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
import batch_enhancer as be
import gear_eval as ge

AUDIT_SCHEMA_VERSION: str = "1.0"
MAX_BATCH_SLOTS: int = 16

# 1280x720 国际服简体中文背包批量强化选装实机标定坐标
BATCH_SELECT_COORDS: dict[str, Any] = {
    "manage_btn": (1189, 107),
    "batch_enhance_entry": (1172, 228),
    "clear_btn": (941, 672),
    "enter_batch_btn": (1114, 674),
    "detail_card_roi": (860, 110, 1265, 640),
}

_SET_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "DestructionSet": ("破灭套", "毁灭套", "破灭", "毁灭"),
    "PenetrationSet": ("贯通套", "穿透套", "贯通", "穿透"),
    "ProtectionSet": ("保护套", "守护套", "保护", "守护"),
    "HitSet": ("命中套", "命中"),
    "ResistSet": ("抵抗套", "抗性套", "抵抗", "抗性"),
    "InjurySet": ("伤口套", "伤痕套", "伤口", "伤痕"),
    "ReversalSet": ("逆袭套", "逆转套", "逆袭", "逆转"),
    "RiposteSet": ("回击套", "反制套", "回击", "反制"),
}
_GEAR_OCR_VARIANTS: dict[str, tuple[str, ...]] = {
    "Armor": ("铠甲", "盔甲"),
    "Boots": ("靴子", "鞋子"),
    "Helmet": ("头盔", "头饰"),
}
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
_PCT_STATS = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})


class BatchSelectorSafetyError(RuntimeError):
    """批量选装规划与实机五元组核验安全熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _parse_sets_filter(sets_raw: str | list[str] | None) -> set[str]:
    if not sets_raw:
        return set()
    tokens = sets_raw if isinstance(sets_raw, list) else re.split(r"[,，\s]+", str(sets_raw))
    out: set[str] = set()
    for tok in tokens:
        t = str(tok or "").strip()
        if not t:
            continue
        out.add(be._normalize_set(t))
    return out


def _priority_key(it: dict[str, Any], ev: dict[str, Any]) -> tuple[Any, ...]:
    lv = int(ev.get("effective_level", it.get("level", 85)))
    enh = int(it.get("enhance", 0))
    spd = int(ev.get("spd", 0))
    es = float(ev.get("es", 0.0))
    verdict = str(ev.get("verdict", ""))
    is_lv88_5spd = 1 if (lv >= 88 and spd >= 5) else 0
    is_lv88_high = 1 if (lv >= 88 and es >= 32.0) else 0
    is_semi_fast = 1 if (enh > 0 and (spd >= 8 or es >= 52.0)) else 0
    is_lv85_fast = 1 if (spd >= 4 or verdict.startswith("🔥")) else 0
    verdict_tier = 3 if verdict.startswith("🔥") else (2 if verdict.startswith("✅") else (1 if verdict.startswith("💎") else 0))
    return (is_lv88_5spd, is_lv88_high, is_semi_fast, is_lv85_fast, lv, verdict_tier, spd, es, -enh)


def _matches_mode(mode: str, it: dict[str, Any], ev: dict[str, Any]) -> bool:
    enh = int(it.get("enhance", 0))
    lv = int(ev.get("effective_level", it.get("level", 85)))
    spd = int(ev.get("spd", 0))
    es = float(ev.get("es", 0.0))
    verdict = str(ev.get("verdict", ""))
    if mode == "all":
        return True
    if mode == "godroll":
        return enh == 0 and (lv >= 88 or es >= 29.0 or spd >= 4 or verdict.startswith("🔥"))
    if mode == "speedcheck":
        return verdict.startswith("🔥") or (enh == 0 and spd >= 3)
    if mode == "semi":
        return enh > 0
    raise BatchSelectorSafetyError("CONFIG_ERROR", f"不支持的选装模式: {mode}")


def select_batch_candidates(
    export_path: str,
    *,
    location: str = "bag",
    sets: str | list[str] | None = None,
    min_level: int = 85,
    max_enhance: int = 14,
    mode: str = "all",
    limit: int = MAX_BATCH_SLOTS,
    include_yellow: bool = False,
    stage: str = "",
    rules: dict[str, Any] | None = None,
    max_limit: int = MAX_BATCH_SLOTS,
) -> dict[str, Any]:
    """从 Fribbels 导数 JSON 离线筛出高价值待强化清单并生成标准 batch_enhancer 兼容登记表。"""
    if location not in ("bag", "vault", "all"):
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"非法位置参数: {location}")
    if mode not in ("godroll", "speedcheck", "semi", "all"):
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"非法筛选模式: {mode}")
    lim = int(limit)
    if lim < 1 or lim > max_limit:
        raise BatchSelectorSafetyError("CONFIG_ERROR", f"limit={lim} 超出合法区间 1..{max_limit}")

    with open(export_path, encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("items", data) if isinstance(data, dict) else data
    heroes = data.get("heroes", []) if isinstance(data, dict) else []
    if not isinstance(items, list):
        raise BatchSelectorSafetyError("CONFIG_ERROR", "导出 JSON 缺少合法 items 列表")

    equipped_ids: set[str] = set()
    for h in heroes:
        if not isinstance(h, dict):
            continue
        eq = h.get("equipment")
        if isinstance(eq, dict):
            for gear_item in eq.values():
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped_ids.add(str(gear_item["id"]))
        elif isinstance(eq, list):
            for gear_item in eq:
                if isinstance(gear_item, dict) and gear_item.get("id") is not None:
                    equipped_ids.add(str(gear_item["id"]))
    rules_obj = rules if rules is not None else ge.load_gear_rules()
    prof = (
        ge.AccountProfile.for_stage(stage, rules=rules_obj)
        if stage
        else ge.AccountProfile.from_items(items, rules=rules_obj)
    )
    set_filter = _parse_sets_filter(sets)

    pool: list[dict[str, Any]] = []
    for it in items:
        if (
            bool(str(it.get("equippedByName") or "").strip())
            or bool(str(it.get("ingameEquippedId") or "").strip())
            or (str(it.get("id") or "") in equipped_ids)
        ):
            continue
        rank = str(it.get("rank", "") or "")
        if rank not in ("Epic", "Heroic"):
            continue
        enh = int(it.get("enhance", 0))
        if enh < 0 or enh > int(max_enhance):
            continue
        eff_lv = ge.effective_level(it)
        if eff_lv < int(min_level):
            continue
        in_vault = ge.is_in_storage(it)
        if location == "bag" and in_vault:
            continue
        if location == "vault" and not in_vault:
            continue
        if set_filter and str(it.get("set", "")) not in set_filter:
            continue
        pool.append(it)

    evals = ge.evaluate_batch(pool, profile=prof, rules=rules_obj, include_mod_potential=False) if pool else []
    eligible: list[tuple[tuple[Any, ...], dict[str, Any], dict[str, Any]]] = []
    for it, ev in zip(pool, evals):
        verdict = str(ev.get("verdict", ""))
        if verdict.startswith("❌"):
            continue
        if verdict.startswith("⚠️") and not include_yellow:
            continue
        if not _matches_mode(mode, it, ev):
            continue
        eligible.append((_priority_key(it, ev), it, ev))

    eligible.sort(key=lambda row: row[0], reverse=True)
    chosen = eligible[:lim]
    cards: list[dict[str, Any]] = []
    plan_rows: list[dict[str, Any]] = []
    for idx, (_, it, ev) in enumerate(chosen):
        sn = str(it.get("set", ""))
        gear = str(it.get("gear", ""))
        mt = str((it.get("main") or {}).get("type", ""))
        mv = float((it.get("main") or {}).get("value", 0) or 0)
        subs = [
            {
                "type": s["type"],
                "value": float(s["value"]),
                "rolls": int(s.get("rolls", 1) or 1),
            }
            for s in it.get("substats", ())
        ]
        card_entry = {
            "slot": idx,
            "id": str(it.get("id", f"cand-{idx}")),
            "name": str(it.get("name") or f"{ge.SET_ZH.get(sn, sn)}·{ge.GEAR_ZH.get(gear, gear)}"),
            "set": sn,
            "gear": gear,
            "level": int(ev.get("effective_level", it.get("level", 85))),
            "rank": str(it.get("rank", "Epic")),
            "enhance": int(it.get("enhance", 0)),
            "main": {"type": mt, "value": mv},
            "locked": ge.is_locked(it),
            "substats": subs,
        }
        if idx < MAX_BATCH_SLOTS:
            card_entry = be.normalize_registry_entry(card_entry)
        cards.append(card_entry)
        plan_rows.append({
            **card_entry,
            "location": "vault" if ge.is_in_storage(it) else "bag",
            "set_zh": ge.SET_ZH.get(sn, sn),
            "gear_zh": ge.GEAR_ZH.get(gear, gear),
            "main_zh": ge.STAT_ZH.get(mt, mt),
            "es": ev["es"],
            "gs": ev["gs"],
            "spd": ev["spd"],
            "verdict": ev["verdict"],
        })

    return {
        "account_stage": prof.stage,
        "location": location,
        "mode": mode,
        "min_level": int(min_level),
        "max_enhance": int(max_enhance),
        "include_yellow": bool(include_yellow),
        "pool_scanned": len(pool),
        "eligible_total": len(eligible),
        "selected_count": len(cards),
        "cards": cards,
        "plan_rows": plan_rows,
    }


def _find_adjacent_stat_span(
    text: str,
    stat_type: str,
    value: float | None,
    used_spans: list[tuple[int, int]],
) -> tuple[int, int] | None:
    """按「属性中文名 + 紧邻精确数字边界（严格区分有无 %）」匹配单条属性并防重复消费。"""
    variants = _STAT_OCR_VARIANTS.get(stat_type, (ge.STAT_ZH.get(stat_type, stat_type),))
    names_pat = "|".join(re.escape(v) for v in variants if v)
    if not names_pat:
        return None
    is_pct = stat_type in _PCT_STATS
    if value is not None and value > 0:
        ival = int(round(float(value)))
        pct_tail = r"\s*[%％]" if is_pct else r"(?!\s*[%％])"
        pat = re.compile(rf"(?:{names_pat})[\s:+：]*(?<!\d){ival}(?!\d){pct_tail}")
    else:
        pct_tail = r"\s*[%％]" if is_pct else r"(?!\s*[%％])"
        pat = re.compile(rf"(?:{names_pat})(?:[\s:+：]*\d+(?:\.\d+)?{pct_tail})?")
    for m in pat.finditer(text):
        s, e = m.span()
        if any(not (e <= us or s >= ue) for us, ue in used_spans):
            continue
        return s, e
    return None


def verify_quintuple_match(target: dict[str, Any], detail_ocr_text: str) -> tuple[bool, list[str]]:
    """五元组严格核验（套装 + 部位 + 精确等级/强化 + 主属与副词条邻近精确数值），消除假阳性。"""
    raw_text = str(detail_ocr_text or "")
    compact = _compact(raw_text)
    if not compact:
        return False, ["右侧详情卡 OCR 为空"]
    reasons: list[str] = []

    sn = str(target.get("set", ""))
    set_tokens = _SET_OCR_VARIANTS.get(sn, (ge.SET_ZH.get(sn, sn), ge.SET_ZH.get(sn, sn).rstrip("套")))
    if not any(_compact(tok) in compact for tok in set_tokens if tok):
        reasons.append(f"套装不匹配: 预期 {set_tokens}")

    gear = str(target.get("gear", ""))
    gear_tokens = _GEAR_OCR_VARIANTS.get(gear, (ge.GEAR_ZH.get(gear, gear),))
    if not any(_compact(tok) in compact for tok in gear_tokens if tok):
        reasons.append(f"部位不匹配: 预期 {gear_tokens}")

    lv = int(target.get("level", 85))
    if not re.search(rf"(?:Lv\.?\s*|(?<!\d)){lv}(?!\d)", raw_text, re.IGNORECASE):
        reasons.append(f"等级不匹配: 未见精确 Lv{lv}")

    enh = int(target.get("enhance", 0))
    has_max_flag = ("最大强化" in compact) or bool(re.search(r"\bMAX\b", raw_text, re.IGNORECASE))
    if enh == 0:
        if re.search(r"\+\s*[1-9]\d?", raw_text) or has_max_flag:
            reasons.append("强化等级冲突: 目标为 +0 但详情卡含已强化标记")
    else:
        has_exact_enh = bool(re.search(rf"(?<!\d)\+\s*{enh}(?!\d)", raw_text))
        if not (has_exact_enh or (enh == 15 and has_max_flag)):
            reasons.append(f"强化等级不匹配: 未见精确 +{enh}")

    used_spans: list[tuple[int, int]] = []
    main_obj = target.get("main") or {}
    if isinstance(main_obj, dict):
        mt = str(main_obj.get("type", ""))
        mv = float(main_obj.get("value", 0) or 0)
    else:
        mt = str(main_obj)
        mv = 0.0
    main_span = _find_adjacent_stat_span(raw_text, mt, mv if mv > 0 else None, used_spans)
    if main_span is None:
        reasons.append(f"主属性不匹配: 预期 {ge.STAT_ZH.get(mt, mt)}" + (f" {int(round(mv))}" if mv > 0 else ""))
    else:
        used_spans.append(main_span)

    subs = list(target.get("substats") or [])
    matched_subs = 0
    for s in subs:
        st_type = str(s.get("type", ""))
        val = float(s.get("value", 0) or 0)
        sub_span = _find_adjacent_stat_span(raw_text, st_type, val, used_spans)
        if sub_span is not None:
            used_spans.append(sub_span)
            matched_subs += 1
    if subs and matched_subs < len(subs):
        reasons.append(f"副词条不完全匹配: 命中 {matched_subs}/{len(subs)}")

    return len(reasons) == 0, reasons


class BatchSelectorDriver(Protocol):
    """实机批量选装驱动协议（支持离线 FakeDriver 测试）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ...

    def read_detail_card_text(self) -> str:
        ...


class AdbBatchSelectorDriver:
    """复用 adb_cleaner 与 batch_enhancer CPU OCR 单例的实机批量选装驱动。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
    ) -> None:
        self.adb = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
        self.serial = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self._ocr_fn = ocr_fn
        self._frame_path = ""
        self._gray_cache: list[list[int]] | None = None
        self._frame_seq = 0

    def verify_environment(self) -> None:
        if not self.serial:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        os.makedirs(self.out_dir, exist_ok=True)
        self._frame_seq += 1
        shot = os.path.join(self.out_dir, f"select_batch_{self._frame_seq:04d}.png")
        shot_path, _ = ac.capture_screen(self.adb, self.serial, shot)
        rgb = be.decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ac._tap(self.adb, self.serial, xy, wait_s)

    def read_detail_card_text(self) -> str:
        if not self._frame_path or self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        roi = BATCH_SELECT_COORDS["detail_card_roi"]
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)


def _default_detail_grid_cells() -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for row in bf.DETAIL_GRID["row_y"]:
        cy = int(row["main"]) + 28
        for cx in bf.DETAIL_GRID["card_x"]:
            cells.append((int(cx), cy))
    return cells


class BatchSelectorStateMachine:
    """实机五元组核验选装状态机（不匹配立即反选，绝不将错装带入批量强化池）。"""

    def __init__(
        self,
        plan: dict[str, Any],
        driver: BatchSelectorDriver | None = None,
        *,
        dry_run: bool = True,
        enter_batch: bool = False,
        out_registry: str = "",
        wave_label: str = "",
        audit_log: str = "",
        out_dir: str = "",
        grid_cells: list[tuple[int, int]] | None = None,
    ) -> None:
        self.plan = plan
        self.driver = driver
        self.dry_run = bool(dry_run)
        self.enter_batch = bool(enter_batch)
        self.out_registry = str(out_registry or "").strip()
        self.wave_label = str(wave_label or "").strip()
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.grid_cells = list(grid_cells) if grid_cells is not None else _default_detail_grid_cells()
        self.selected_cards: list[dict[str, Any]] = []
        self.rejected_cells: list[dict[str, Any]] = []
        self.last_audit_files: tuple[str, str] | None = None
        self._started_mono: float | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.4, label: str = "") -> None:
        if self.dry_run:
            raise BatchSelectorSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下严禁发送点击: xy={xy}, label={label}",
                {"xy": xy, "label": label},
            )
        assert self.driver is not None
        self.driver.tap(xy, wait_s=wait_s, label=label)

    def _write_registry_if_requested(self, cards: list[dict[str, Any]]) -> str:
        if not self.out_registry:
            return ""
        rdir = os.path.dirname(os.path.abspath(self.out_registry))
        if rdir:
            os.makedirs(rdir, exist_ok=True)
        payload = {"cards": cards}
        with open(self.out_registry, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return self.out_registry

    def _build_report(
        self,
        status: str,
        final_cards: list[dict[str, Any]],
        *,
        error: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        elapsed = (
            round(max(0.0, time.monotonic() - self._started_mono), 2)
            if self._started_mono is not None
            else 0.0
        )
        rep: dict[str, Any] = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "rule_version": ge.RULE_VERSION,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": elapsed,
            "wave_label": self.wave_label,
            "mode": "dry-run" if self.dry_run else "execute",
            "status": status,
            "account_stage": self.plan.get("account_stage", "mid_late"),
            "location": self.plan.get("location", "bag"),
            "filter_mode": self.plan.get("mode", "all"),
            "pool_scanned": self.plan.get("pool_scanned", 0),
            "eligible_total": self.plan.get("eligible_total", 0),
            "selected_count": len(final_cards),
            "rejected_count": len(self.rejected_cells),
            "out_registry": self.out_registry,
            "cards": final_cards,
            "plan_rows": self.plan.get("plan_rows", []),
            "rejected_cells": list(self.rejected_cells),
        }
        if error is not None:
            rep["error"] = dict(error)
        return rep

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        paths = be.resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_selector_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def run(self) -> dict[str, Any]:
        self._started_mono = time.monotonic()
        self.last_audit_files = None
        try:
            return self._run_inner()
        except BatchSelectorSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                list(self.selected_cards),
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self.persist_audit(aborted)
            raise

    def _run_inner(self) -> dict[str, Any]:
        planned_cards = list(self.plan.get("cards") or [])
        if self.dry_run:
            self._write_registry_if_requested(planned_cards)
            rep = self._build_report("dry_run_planned", planned_cards)
            self.persist_audit(rep)
            return rep

        if self.driver is None:
            raise BatchSelectorSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 BatchSelectorDriver")
        self.driver.verify_environment()

        remaining = list(planned_cards)
        prev_detail_compact: str | None = None
        for cell_idx, xy in enumerate(self.grid_cells):
            if not remaining or len(self.selected_cards) >= MAX_BATCH_SLOTS:
                break
            self._safe_tap(xy, wait_s=0.35, label=f"probe_cell:{cell_idx}")
            self.driver.refresh_frame()
            detail_text = self.driver.read_detail_card_text()
            cur_compact = _compact(detail_text)
            if not cur_compact or (prev_detail_compact is not None and cur_compact == prev_detail_compact):
                self.rejected_cells.append({
                    "cell_index": cell_idx,
                    "xy": list(xy),
                    "reasons": ["空槽位或详情卡未变化（残留详情保护）"],
                })
                continue
            prev_detail_compact = cur_compact
            matched_idx: int | None = None
            last_reasons: list[str] = []
            for idx, cand in enumerate(remaining):
                ok, reasons = verify_quintuple_match(cand, detail_text)
                if ok:
                    matched_idx = idx
                    break
                last_reasons = reasons
            if matched_idx is not None:
                picked = dict(remaining.pop(matched_idx))
                picked["slot"] = len(self.selected_cards)
                self.selected_cards.append(be.normalize_registry_entry(picked))
            else:
                # 严格五元组不匹配：立刻再点一次取消勾选，绝不把错装带入批量强化池
                self._safe_tap(xy, wait_s=0.35, label=f"deselect_mismatch:{cell_idx}")
                self.rejected_cells.append({
                    "cell_index": cell_idx,
                    "xy": list(xy),
                    "reasons": last_reasons,
                })

        self._write_registry_if_requested(self.selected_cards)
        if self.enter_batch and self.selected_cards:
            self._safe_tap(BATCH_SELECT_COORDS["enter_batch_btn"], wait_s=0.8, label="enter_batch_enhance")

        rep = self._build_report("completed", self.selected_cards)
        self.persist_audit(rep)
        return rep


def format_selector_summary(report: dict[str, Any]) -> str:
    """将批量选装规划/核验结果格式化为简明中文表格。"""
    wave_seg = f" | 波次: {report['wave_label']}" if report.get("wave_label") else ""
    lines = [
        f"=== 批量强化智能选装报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 账号阶段: {report['account_stage']} | "
            f"位置: {report['location']} | 模式: {report['filter_mode']}{wave_seg}"
        ),
        (
            f"扫描池: {report['pool_scanned']} 件 | 合规候选: {report['eligible_total']} 件 | "
            f"入选: {report['selected_count']} 件 | 误触反选: {report['rejected_count']} 件"
        ),
    ]
    if report.get("out_registry"):
        lines.append(f"输出登记表: {report['out_registry']}")
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")
    lines.extend([
        "",
        "| 槽位 | 位置 | 套装·部位 | 等级/品质 | 强化 | 主属性 | 速 | 估ES | 判定 |",
        "| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ])
    rows = report.get("plan_rows") or []
    row_by_id = {str(r.get("id", "")): r for r in rows}
    for card in report.get("cards", []):
        r = row_by_id.get(str(card.get("id", "")), {})
        loc_zh = "保管箱" if r.get("location") == "vault" else "背包"
        sn = card.get("set", "")
        gr = card.get("gear", "")
        mt = (card.get("main") or {}).get("type", "")
        lines.append(
            f"| {card['slot']} | {loc_zh} | {ge.SET_ZH.get(sn, sn)}·{ge.GEAR_ZH.get(gr, gr)} | "
            f"Lv{card['level']} {card['rank']} | +{card['enhance']} | {ge.STAT_ZH.get(mt, mt)} | "
            f"{r.get('spd', 0)} | {r.get('es', 0)} | {r.get('verdict', '')} |"
        )
    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 离线规划模式，未向模拟器发送任何点击；加 --execute 才实机点选核验。")
    return "\n".join(lines)


def write_selector_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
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
        f.write(format_selector_summary(report) + "\n")
    return json_path, md_path


def run_select_batch(args: Any) -> int:
    """e7_cli.py select-batch 子命令入口（默认 --dry-run 离线规划生成 registry.json）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    export_path = str(getattr(args, "export", "") or getattr(args, "json", "") or "").strip()
    if not export_path:
        export_path = os.environ.get("E7_EXPORT_JSON", "").strip()
    if not export_path:
        print("错误：必须通过 --export <fribbels.json>（或 E7_EXPORT_JSON）提供装备导出文件。", file=sys.stderr)
        return 2
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    out_registry = str(getattr(args, "out_registry", "") or "").strip()
    sm: BatchSelectorStateMachine | None = None
    t0 = time.monotonic()
    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        plan = select_batch_candidates(
            export_path,
            location=str(getattr(args, "location", "bag") or "bag"),
            sets=str(getattr(args, "sets", "") or ""),
            min_level=int(getattr(args, "min_level", 85)),
            max_enhance=int(getattr(args, "max_enhance", 14)),
            mode=str(getattr(args, "mode", "all") or "all"),
            limit=int(getattr(args, "limit", MAX_BATCH_SLOTS)),
            include_yellow=bool(getattr(args, "include_yellow", False)),
            stage=str(getattr(args, "stage", "") or ""),
            rules=rules,
        )
        driver: BatchSelectorDriver | None = None
        if not dry_run:
            driver = AdbBatchSelectorDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                out_dir=out_dir,
            )
        sm = BatchSelectorStateMachine(
            plan,
            driver=driver,
            dry_run=dry_run,
            enter_batch=bool(getattr(args, "enter_batch", False)),
            out_registry=out_registry,
            wave_label=wave_label,
            audit_log=audit_log,
            out_dir=out_dir,
        )
        report = sm.run()
    except (
        BatchSelectorSafetyError,
        be.BatchEnhanceSafetyError,
        ValueError,
        FileNotFoundError,
        json.JSONDecodeError,
        RuntimeError,
    ) as exc:
        if sm is None or sm.last_audit_files is None:
            paths = be.resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
            if paths is not None:
                err_obj = {
                    "code": getattr(exc, "code", type(exc).__name__),
                    "message": str(exc),
                    "details": dict(getattr(exc, "details", {}) or {}),
                }
                fallback = (
                    sm._build_report("aborted", list(sm.selected_cards), error=err_obj)
                    if sm is not None
                    else {
                        "schema_version": AUDIT_SCHEMA_VERSION,
                        "rule_version": ge.RULE_VERSION,
                        "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "duration_s": round(max(0.0, time.monotonic() - t0), 2),
                        "wave_label": wave_label,
                        "mode": "dry-run" if dry_run else "execute",
                        "status": "aborted",
                        "account_stage": str(getattr(args, "stage", "") or "mid_late"),
                        "location": str(getattr(args, "location", "bag") or "bag"),
                        "filter_mode": str(getattr(args, "mode", "all") or "all"),
                        "pool_scanned": 0,
                        "eligible_total": 0,
                        "selected_count": 0,
                        "rejected_count": 0,
                        "out_registry": out_registry,
                        "cards": [],
                        "plan_rows": [],
                        "rejected_cells": [],
                        "error": err_obj,
                    }
                )
                write_selector_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_selector_summary(report))
    return 0
