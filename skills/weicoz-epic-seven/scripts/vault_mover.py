#!/usr/bin/env python3
"""《第七史诗》1280x720 装备保管箱批量取出规划与安全转移状态机（默认 --dry-run，Fail-Closed）。"""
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
import batch_enhancer as be
import batch_selector as bs
import gear_eval as ge

AUDIT_SCHEMA_VERSION: str = "1.0"
MAX_VAULT_MOVE_BATCH: int = 20

# 1280x720 国际服简体中文装备保管箱批量取出实机标定坐标
VAULT_MOVE_COORDS: dict[str, Any] = {
    "bag_vault_tab": (55, 660),
    "col_x": (186, 377, 567),
    "row_y": (220, 355, 490),
    "selected_count_roi": (130, 655, 340, 700),
    "reset_btn": (648, 676),
    "move_arrow_btn": (772, 430),
    "popup_roi": (350, 220, 930, 560),
    "confirm_btn": (748, 495),
    "cancel_btn": (533, 496),
}

_COUNT_RE = re.compile(r"(\d+)\s*/\s*(\d+)")
_POPUP_COUNT_RE = re.compile(r"已选择(\d+)个装备")


class VaultMoveSafetyError(RuntimeError):
    """装备保管箱批量取出安全门禁 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def parse_vault_selected_count(text: str) -> tuple[int, int]:
    """解析保管箱底部 '选择装备数量 N/20' 计数区，返回 (selected, capacity)。"""
    raw = str(text or "").strip()
    m = _COUNT_RE.search(_compact(raw))
    if not m:
        raise VaultMoveSafetyError("PARSE_ERROR", f"无法解析保管箱已选数量: '{raw}'")
    return int(m.group(1)), int(m.group(2))


def parse_vault_confirm_popup(text: str) -> tuple[bool, int | None]:
    """解析保管箱取出二次确认弹窗：核验 '确定要移动吗' 并提取 '已选择N个装备'。"""
    compact = _compact(text)
    has_prompt = "确定要移动吗" in compact
    m = _POPUP_COUNT_RE.search(compact)
    count = int(m.group(1)) if m else None
    return has_prompt, count


def plan_vault_moves_from_export(
    export_path: str,
    *,
    sets: str | list[str] | None = None,
    min_level: int = 85,
    max_enhance: int = 14,
    mode: str = "all",
    limit: int = MAX_VAULT_MOVE_BATCH,
    include_yellow: bool = False,
    stage: str = "",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从 Fribbels 导数 JSON 筛出保管箱（storage=True）内高价值待取出清单（硬上限 <= 20 件）。"""
    lim = int(limit)
    if lim < 1 or lim > MAX_VAULT_MOVE_BATCH:
        raise VaultMoveSafetyError(
            "BATCH_LIMIT_VIOLATION",
            f"保管箱单批取出件数上限为 1..{MAX_VAULT_MOVE_BATCH}，实际 limit={lim}",
            {"limit": lim, "max_batch": MAX_VAULT_MOVE_BATCH},
        )
    return bs.select_batch_candidates(
        export_path,
        location="vault",
        sets=sets,
        min_level=min_level,
        max_enhance=max_enhance,
        mode=mode,
        limit=lim,
        include_yellow=include_yellow,
        stage=stage,
        rules=rules,
        max_limit=MAX_VAULT_MOVE_BATCH,
    )


def _validate_tap_coords(raw_coords: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """校验目标坐标在 1280x720 合法像素范围内且无重复坐标。"""
    validated: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for pair in raw_coords:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise VaultMoveSafetyError("CONFIG_ERROR", f"非法坐标项 '{pair}'，须为二元组 (x, y)")
        rx, ry = pair
        if isinstance(rx, bool) or isinstance(ry, bool):
            raise VaultMoveSafetyError("CONFIG_ERROR", f"坐标禁止布尔值: {pair}")
        cx, cy = int(rx), int(ry)
        if not (0 <= cx < 1280 and 0 <= cy < 720):
            raise VaultMoveSafetyError("CONFIG_ERROR", f"坐标 ({cx},{cy}) 超出 0..1279 x 0..719 范围")
        if (cx, cy) in seen:
            raise VaultMoveSafetyError("CONFIG_ERROR", f"存在重复目标坐标: ({cx},{cy})")
        seen.add((cx, cy))
        validated.append((cx, cy))
    return validated


def _parse_tap_coords(raw: str | list[tuple[int, int]] | None) -> list[tuple[int, int]]:
    if not raw:
        return []
    if isinstance(raw, list):
        return _validate_tap_coords(raw)
    coords: list[tuple[int, int]] = []
    for seg in str(raw).split(";"):
        s = seg.strip()
        if not s:
            continue
        parts = [p.strip() for p in s.split(",")]
        if len(parts) != 2:
            raise VaultMoveSafetyError("CONFIG_ERROR", f"非法坐标项 '{s}'，须为 'x,y'")
        coords.append((int(parts[0]), int(parts[1])))
    return _validate_tap_coords(coords)


class VaultMoverDriver(Protocol):
    """装备保管箱批量取出驱动协议（实机 ADB 与离线 FakeDriver 共用同一契约）。"""

    def verify_environment(self) -> None:
        ...

    def refresh_frame(self) -> str:
        ...

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ...

    def read_selected_count_text(self) -> str:
        ...

    def read_popup_text(self) -> str:
        ...


class AdbVaultMoverDriver:
    """复用 adb_cleaner 与 batch_enhancer CPU OCR 单例的装备保管箱实机转移驱动。"""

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
            raise VaultMoveSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise VaultMoveSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise VaultMoveSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        os.makedirs(self.out_dir, exist_ok=True)
        self._frame_seq += 1
        shot = os.path.join(self.out_dir, f"vault_move_{self._frame_seq:04d}.png")
        shot_path, _ = ac.capture_screen(self.adb, self.serial, shot)
        rgb = be.decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise VaultMoveSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ac._tap(self.adb, self.serial, xy, wait_s)

    def _ocr_roi(self, roi: tuple[int, int, int, int]) -> str:
        if not self._frame_path or self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def read_selected_count_text(self) -> str:
        return self._ocr_roi(VAULT_MOVE_COORDS["selected_count_roi"])

    def read_popup_text(self) -> str:
        return self._ocr_roi(VAULT_MOVE_COORDS["popup_roi"])


class VaultMoverStateMachine:
    """装备保管箱批量取出状态机（默认 --dry-run 零点击，二次确认弹窗件数一致才放行）。"""

    def __init__(
        self,
        plan: dict[str, Any],
        driver: VaultMoverDriver | None = None,
        *,
        tap_coords: list[tuple[int, int]] | None = None,
        dry_run: bool = True,
        wave_label: str = "",
        audit_log: str = "",
        out_dir: str = "",
    ) -> None:
        self.plan = plan
        self.driver = driver
        self.tap_coords = _validate_tap_coords(list(tap_coords or []))
        self.dry_run = bool(dry_run)
        self.wave_label = str(wave_label or "").strip()
        self.audit_log = str(audit_log or "").strip()
        self.out_dir = str(out_dir or "").strip()
        self.moved_count: int = 0
        self.last_audit_files: tuple[str, str] | None = None
        self._started_mono: float | None = None

    def _safe_tap(self, xy: tuple[int, int], *, wait_s: float = 0.4, label: str = "") -> None:
        if self.dry_run:
            raise VaultMoveSafetyError(
                "DRY_RUN_VIOLATION",
                f"dry_run 模式下严禁发送点击: xy={xy}, label={label}",
                {"xy": xy, "label": label},
            )
        assert self.driver is not None
        self.driver.tap(xy, wait_s=wait_s, label=label)

    def _build_report(self, status: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        elapsed = (
            round(max(0.0, time.monotonic() - self._started_mono), 2)
            if self._started_mono is not None
            else 0.0
        )
        rows = list(self.plan.get("plan_rows") or [])
        rep: dict[str, Any] = {
            "schema_version": AUDIT_SCHEMA_VERSION,
            "rule_version": ge.RULE_VERSION,
            "timestamp_iso": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_s": elapsed,
            "wave_label": self.wave_label,
            "mode": "dry-run" if self.dry_run else "execute",
            "status": status,
            "account_stage": self.plan.get("account_stage", "mid_late"),
            "vault_scanned": self.plan.get("pool_scanned", 0),
            "eligible_total": self.plan.get("eligible_total", 0),
            "planned_count": len(rows),
            "moved_count": self.moved_count,
            "tap_coords": [list(xy) for xy in self.tap_coords],
            "items": rows,
        }
        if error is not None:
            rep["error"] = dict(error)
        return rep

    def persist_audit(self, report: dict[str, Any]) -> tuple[str, str] | None:
        paths = be.resolve_audit_paths(audit_log=self.audit_log, out_dir=self.out_dir)
        if paths is None:
            return None
        written = write_vault_audit_report(report, paths[0], paths[1])
        self.last_audit_files = written
        return written

    def run(self) -> dict[str, Any]:
        self._started_mono = time.monotonic()
        self.last_audit_files = None
        try:
            return self._run_inner()
        except VaultMoveSafetyError as exc:
            aborted = self._build_report(
                "aborted",
                error={"code": exc.code, "message": str(exc), "details": dict(exc.details)},
            )
            self.persist_audit(aborted)
            raise

    def _run_inner(self) -> dict[str, Any]:
        if self.dry_run:
            rep = self._build_report("dry_run_planned")
            self.persist_audit(rep)
            return rep

        if self.driver is None:
            raise VaultMoveSafetyError("ENVIRONMENT_ERROR", "execute 模式必须提供 VaultMoverDriver")
        expected_n = len(self.tap_coords)
        if expected_n < 1 or expected_n > MAX_VAULT_MOVE_BATCH:
            raise VaultMoveSafetyError(
                "BATCH_LIMIT_VIOLATION",
                f"实机取出须提供 1..{MAX_VAULT_MOVE_BATCH} 个已标定目标坐标，当前 {expected_n} 个",
                {"expected_n": expected_n},
            )
        self.driver.verify_environment()

        for idx, xy in enumerate(self.tap_coords):
            self._safe_tap(xy, wait_s=0.35, label=f"select_vault_item:{idx}")
        self.driver.refresh_frame()
        sel_n, cap_n = parse_vault_selected_count(self.driver.read_selected_count_text())
        if sel_n != expected_n or cap_n > MAX_VAULT_MOVE_BATCH:
            self._safe_tap(VAULT_MOVE_COORDS["reset_btn"], wait_s=0.4, label="reset_selection_mismatch")
            raise VaultMoveSafetyError(
                "SELECTION_COUNT_MISMATCH",
                f"保管箱选中数量异常: 实读 {sel_n}/{cap_n}，预期 {expected_n}，已点击重置中止",
                {"expected_n": expected_n, "actual_n": sel_n, "capacity": cap_n},
            )

        self._safe_tap(VAULT_MOVE_COORDS["move_arrow_btn"], wait_s=0.6, label="click_move_arrow")
        self.driver.refresh_frame()
        popup_raw = self.driver.read_popup_text()
        has_prompt, popup_n = parse_vault_confirm_popup(popup_raw)
        if not has_prompt or popup_n != expected_n:
            self._safe_tap(VAULT_MOVE_COORDS["cancel_btn"], wait_s=0.4, label="cancel_popup_mismatch")
            raise VaultMoveSafetyError(
                "POPUP_COUNT_MISMATCH",
                f"保管箱转移确认弹窗核验失败（has_prompt={has_prompt}, popup_n={popup_n}, expected={expected_n}），已点击取消",
                {"has_prompt": has_prompt, "popup_n": popup_n, "expected_n": expected_n, "popup_text": popup_raw},
            )

        self._safe_tap(VAULT_MOVE_COORDS["confirm_btn"], wait_s=0.8, label="confirm_vault_move")
        self.moved_count = expected_n
        rep = self._build_report("completed")
        self.persist_audit(rep)
        return rep


def format_vault_summary(report: dict[str, Any]) -> str:
    """将装备保管箱取出规划/执行报告格式化为简明中文汇总表。"""
    wave_seg = f" | 波次: {report['wave_label']}" if report.get("wave_label") else ""
    lines = [
        f"=== 装备保管箱批量取出报告 [{report['mode'].upper()}] ===",
        (
            f"状态: {report['status']} | 账号阶段: {report['account_stage']} | "
            f"保管箱扫描: {report['vault_scanned']} 件 | 符合条件: {report['eligible_total']} 件{wave_seg}"
        ),
        f"计划取出: {report['planned_count']} 件（上限 {MAX_VAULT_MOVE_BATCH}） | 已转移: {report['moved_count']} 件",
    ]
    if report.get("error"):
        err = report["error"]
        lines.append(f"熔断异常: [{err.get('code', 'ERROR')}] {err.get('message', '')}")
    lines.extend([
        "",
        "| 序号 | 套装·部位 | 等级/品质 | 强化 | 主属性 | 速 | 估ES | 判定 |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ])
    for idx, item in enumerate(report.get("items", []), 1):
        lines.append(
            f"| {idx} | {item['set_zh']}·{item['gear_zh']} | Lv{item['level']} {item['rank']} | "
            f"+{item['enhance']} | {item['main_zh']} | {item['spd']} | {item['es']} | {item['verdict']} |"
        )
    if report["mode"] == "dry-run":
        lines.append("")
        lines.append("提示：当前为 --dry-run 预演模式，未向模拟器发送任何点击；加 --execute 与 --coords 才执行实机取出。")
    return "\n".join(lines)


def write_vault_audit_report(report: dict[str, Any], json_path: str, md_path: str = "") -> tuple[str, str]:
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
        f.write(format_vault_summary(report) + "\n")
    return json_path, md_path


def run_vault_move(args: Any) -> int:
    """e7_cli.py vault-move 子命令入口（默认 --dry-run 仅生成保管箱高优取出清单）。"""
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
    sm: VaultMoverStateMachine | None = None
    t0 = time.monotonic()
    try:
        rules_path = str(getattr(args, "rules", "") or "").strip() or None
        rules = ge.load_gear_rules(rules_path) if rules_path else ge.load_gear_rules()
        plan = plan_vault_moves_from_export(
            export_path,
            sets=str(getattr(args, "sets", "") or ""),
            min_level=int(getattr(args, "min_level", 85)),
            max_enhance=int(getattr(args, "max_enhance", 14)),
            mode=str(getattr(args, "mode", "all") or "all"),
            limit=int(getattr(args, "limit", MAX_VAULT_MOVE_BATCH)),
            include_yellow=bool(getattr(args, "include_yellow", False)),
            stage=str(getattr(args, "stage", "") or ""),
            rules=rules,
        )
        tap_coords = _parse_tap_coords(str(getattr(args, "coords", "") or ""))
        driver: VaultMoverDriver | None = None
        if not dry_run:
            driver = AdbVaultMoverDriver(
                adb=str(getattr(args, "adb", "") or ""),
                serial=str(getattr(args, "serial", "") or ""),
                out_dir=out_dir,
            )
        sm = VaultMoverStateMachine(
            plan,
            driver=driver,
            tap_coords=tap_coords,
            dry_run=dry_run,
            wave_label=wave_label,
            audit_log=audit_log,
            out_dir=out_dir,
        )
        report = sm.run()
    except (
        VaultMoveSafetyError,
        bs.BatchSelectorSafetyError,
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
                    sm._build_report("aborted", error=err_obj)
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
                        "vault_scanned": 0,
                        "eligible_total": 0,
                        "planned_count": 0,
                        "moved_count": 0,
                        "tap_coords": [],
                        "items": [],
                        "error": err_obj,
                    }
                )
                write_vault_audit_report(fallback, paths[0], paths[1])
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(format_vault_summary(report))
    return 0
