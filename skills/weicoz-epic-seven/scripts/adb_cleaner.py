#!/usr/bin/env python3
"""《第七史诗》1280x720 安全清包/清仓库模块 + MuMu 12 nemu_ipc 共享内存极速截屏适配层（零硬编码）。"""
from __future__ import annotations
import ctypes, os, re, struct, subprocess, sys, time, zlib
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import gear_eval as ge

EXPECTED_RESOLUTION, _PNG_SIG = (1280, 720), b"\x89PNG\r\n\x1a\n"
_NEMU_DLL_RELS = (
    os.path.join("shell", "sdk", "external_renderer_ipc.dll"),
    os.path.join("nx_main", "sdk", "external_renderer_ipc.dll"),
    "external_renderer_ipc.dll",
)


def get_clean_defaults(stage: str = "mid_late", rules: dict[str, Any] | None = None) -> dict[str, Any]:
    stages = (rules if rules is not None else ge.load_gear_rules())["account_stages"]["stages"]
    norm = stage if stage in stages else "mid_late"
    aa = stages[norm]["auto_arrange"]
    return {
        "stage": norm,
        "action": str(aa.get("action", "extract")),
        "max_score": int(aa["max_score"]),
        "heroic_spd": int(aa["heroic_spd"]),
        "epic_spd": int(aa["epic_spd"]),
        "flat_right": bool(aa["flat_right"]),
        "skip_otherworld": bool(aa["skip_otherworld"]),
    }


_DEF = get_clean_defaults("mid_late")
DEFAULT_CLEAN_MAX_SCORE, DEFAULT_CLEAN_HEROIC_SPD, DEFAULT_CLEAN_EPIC_SPD = _DEF["max_score"], _DEF["heroic_spd"], _DEF["epic_spd"]
DEFAULT_CLEAN_FLAT_RIGHT, DEFAULT_CLEAN_SKIP_OTHERWORLD = _DEF["flat_right"], _DEF["skip_otherworld"]
COORDS = {
    "lobby_bag_btn": (1065, 36), "bag_equip_tab": (55, 190), "bag_vault_tab": (55, 660), "equip_manage_btn": (1189, 107),
    "equip_arrange_btn": (1172, 170), "arrange_select_btn": (210, 104), "arrange_gear_btn": (310, 108), "arrange_sell_btn": (425, 103),
    "arrange_extract_btn": (576, 103), "arrange_reset_btn": (808, 108), "arrange_cancel_btn": (1188, 108), "vault_manage_btn": (630, 148),
    "vault_arrange_btn": (1192, 108), "vault_select_btn": (118, 108), "vault_gear_btn": (218, 108), "vault_sell_btn": (335, 108),
    "vault_extract_btn": (485, 108), "vault_close_btn": (1236, 36), "tab_quick_select": (860, 175), "back_btn": (40, 32),
    "score_slider": {22: (168, 323), 24: (304, 323), 26: (440, 323), 28: (575, 323), 30: (711, 323), 32: (847, 323)},
    "chk_heroic_spd": (170, 458), "heroic_spd_slider": {2: (292, 458), 3: (370, 458), 4: (448, 458)},
    "chk_epic_spd": (576, 458), "epic_spd_slider": {2: (710, 458), 3: (766, 458), 4: (822, 458), 5: (878, 458)},
    "chk_flat_right": (170, 512), "chk_skip_otherworld": (170, 566),
}


def resolve_nemu_dll(nemu_folder: str = "") -> str:
    folder = (nemu_folder or os.environ.get("E7_NEMU_FOLDER", "")).strip()
    if not folder:
        return ""
    if os.path.isfile(folder) and folder.lower().endswith(".dll"):
        return folder
    return next((p for r in _NEMU_DLL_RELS if os.path.isfile(p := os.path.join(folder, r))), "")


def _write_rgba_png(path: str, w: int, h: int, rgba_bu: bytes) -> None:
    st = w * 4
    rows = b"".join(b"\x00" + rgba_bu[y * st:(y + 1) * st] for y in range(h - 1, -1, -1))

    def chk(tag: bytes, d: bytes) -> bytes:
        return struct.pack("!I", len(d)) + tag + d + struct.pack("!I", zlib.crc32(tag + d) & 0xFFFFFFFF)

    ihdr = chk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0))
    idat = chk(b"IDAT", zlib.compress(rows, 1))
    with open(path, "wb") as f:
        f.write(_PNG_SIG + ihdr + idat + chk(b"IEND", b""))


class NemuIpcCapture:
    """MuMu 12 external_renderer_ipc.dll 共享内存极速截屏句柄（~5ms/帧，零第三方依赖）。"""

    def __init__(self, nemu_folder: str = "", instance_id: int | None = None, display_id: int = 0):
        self.folder = (nemu_folder or os.environ.get("E7_NEMU_FOLDER", "")).strip()
        self.dll_path = resolve_nemu_dll(self.folder)
        if not self.dll_path:
            raise FileNotFoundError("未找到 external_renderer_ipc.dll（请设 E7_NEMU_FOLDER）")
        self.instance_id = int((os.environ.get("E7_NEMU_INSTANCE_ID", "0").strip() if instance_id is None else str(instance_id)) or 0)
        self.display_id, self._buf, self._w, self._h = int(display_id), None, ctypes.c_int(0), ctypes.c_int(0)
        self._lib = ctypes.CDLL(self.dll_path)
        self._lib.nemu_connect.argtypes, self._lib.nemu_connect.restype = [ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int
        self._lib.nemu_disconnect.argtypes = [ctypes.c_int]
        self._lib.nemu_capture_display.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.c_void_p,
        ]
        self._lib.nemu_capture_display.restype = ctypes.c_int
        self._cid = self._lib.nemu_connect(self.folder, self.instance_id)
        if self._cid <= 0:
            raise RuntimeError(f"nemu_connect 失败 (instance_id={self.instance_id})")

    def capture_rgba(self) -> tuple[int, int, bytes]:
        if self._w.value <= 0 or self._h.value <= 0:
            rc = self._lib.nemu_capture_display(
                self._cid, self.display_id, 0, ctypes.byref(self._w), ctypes.byref(self._h), None
            )
            if rc != 0 or self._w.value <= 0 or self._h.value <= 0:
                raise RuntimeError(f"nemu_capture_display 探测失败 (rc={rc})")
            self._buf = (ctypes.c_ubyte * (self._w.value * self._h.value * 4))()
        rc = self._lib.nemu_capture_display(
            self._cid, self.display_id, len(self._buf),
            ctypes.byref(self._w), ctypes.byref(self._h), self._buf,
        )
        if rc != 0:
            raise RuntimeError(f"nemu_capture_display 抓帧失败 (rc={rc})")
        return self._w.value, self._h.value, bytes(self._buf)

    def save_png(self, local_path: str) -> str:
        w, h, raw = self.capture_rgba()
        os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
        _write_rgba_png(local_path, w, h, raw)
        return local_path

    def close(self) -> None:
        if getattr(self, "_cid", 0) > 0:
            try:
                self._lib.nemu_disconnect(self._cid)
            finally:
                self._cid = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


_NEMU_CAP: NemuIpcCapture | None = None


def _get_nemu_capture(nemu_folder: str = "", instance_id: int | None = None) -> NemuIpcCapture:
    global _NEMU_CAP
    if _NEMU_CAP is None or _NEMU_CAP._cid <= 0:
        _NEMU_CAP = NemuIpcCapture(nemu_folder=nemu_folder, instance_id=instance_id)
    return _NEMU_CAP


def _resolve_adb(args) -> tuple[str, str]:
    adb = getattr(args, "adb", None) or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
    serial = getattr(args, "serial", None) or os.environ.get("E7_ADB_SERIAL", "").strip()
    if not serial:
        print("错误：未指定 ADB 设备序列号（传 --serial 或设 E7_ADB_SERIAL）。")
        raise SystemExit(2)
    return adb, serial


def _run_adb(adb: str, serial: str, *cmd_args: str) -> str:
    cmd = [adb, "-s", serial, *cmd_args]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if res.returncode != 0:
        raise RuntimeError(f"ADB 命令失败 ({res.returncode}): {' '.join(cmd)}\n{res.stderr}")
    return res.stdout.strip()


def _tap(adb: str, serial: str, xy: tuple[int, int], wait_s: float = 0.6) -> None:
    _run_adb(adb, serial, "shell", "input", "tap", str(xy[0]), str(xy[1]))
    time.sleep(wait_s)


def capture_screen(
    adb: str,
    serial: str,
    local_path: str,
    *,
    backend: str = "",
    nemu_folder: str = "",
    instance_id: int | None = None,
) -> tuple[str, str]:
    """统一截屏通道：按 nemu_ipc -> adb_stream -> adb_pull 自动降级，返回 (local_path, backend_used)。"""
    mode = (backend or os.environ.get("E7_CAPTURE_BACKEND", "auto")).strip().lower()
    os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
    if mode in ("auto", "nemu_ipc"):
        if resolve_nemu_dll(nemu_folder):
            try:
                return _get_nemu_capture(nemu_folder=nemu_folder, instance_id=instance_id).save_png(local_path), "nemu_ipc"
            except Exception:
                if mode == "nemu_ipc":
                    raise
        elif mode == "nemu_ipc":
            raise RuntimeError("E7_CAPTURE_BACKEND=nemu_ipc 但未找到 external_renderer_ipc.dll（请设 E7_NEMU_FOLDER）")
    if mode in ("auto", "adb_stream"):
        try:
            proc = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, timeout=10)
            if proc.returncode == 0 and proc.stdout.startswith(_PNG_SIG):
                with open(local_path, "wb") as f:
                    f.write(proc.stdout)
                return local_path, "adb_stream"
        except Exception:
            if mode == "adb_stream":
                raise
        if mode == "adb_stream":
            raise RuntimeError("adb exec-out screencap 内存流截屏失败")
    remote = "/sdcard/e7_cleaner_tmp.png"
    _run_adb(adb, serial, "shell", "screencap", "-p", remote)
    _run_adb(adb, serial, "pull", remote, local_path)
    _run_adb(adb, serial, "shell", "rm", "-f", remote)
    return local_path, "adb_pull"


def _screencap(adb: str, serial: str, local_path: str) -> str:
    return capture_screen(adb, serial, local_path)[0]


def _import_pil_image():
    from PIL import Image
    return Image


def _check_pillow(args, reason: str) -> bool:
    try:
        _import_pil_image()
        return True
    except ImportError:
        if bool(getattr(args, "dry_run", False)) and not bool(getattr(args, "execute", False)):
            print(f"警告：缺失 Pillow，--dry-run 跳过「{reason}」；严禁 --execute！")
            return False
        print(f"错误（fail-closed 安全熔断）：当前 Python 缺失 Pillow，无法执行「{reason}」，已中止。")
        raise RuntimeError(f"Pillow missing: cannot run {reason}")


def _parse_wm_size(output: str) -> tuple[int, int] | None:
    for pat in (r"Override\s+size:\s*(\d+)\s*x\s*(\d+)", r"Physical\s+size:\s*(\d+)\s*x\s*(\d+)"):
        if m := re.search(pat, output, re.IGNORECASE):
            return int(m.group(1)), int(m.group(2))
    return None


def _is_landscape_1280x720_display(dumpsys_display: str, dumpsys_input: str = "") -> bool:
    text = dumpsys_display or ""
    for ln in text.splitlines():
        has_dim = bool(re.search(r"\b(?:real|app)\s+1280\s*x\s*720\b", ln, re.IGNORECASE))
        has_rot = bool(re.search(r"\brotation\s+[13]\b", ln, re.IGNORECASE))
        if has_dim and has_rot:
            return True
    has_dim_all = bool(re.search(r"\b(?:real|app)\s+1280\s*x\s*720\b", text, re.IGNORECASE))
    has_rot_all = bool(re.search(r"\brotation\s+[13]\b", text, re.IGNORECASE))
    if has_dim_all and has_rot_all:
        return True
    for src in (text, dumpsys_input or ""):
        if re.search(r"\bSurfaceOrientation\s*:\s*[13]\b", src, re.IGNORECASE):
            return True
    return False


def _verify_resolution_1280x720(adb: str, serial: str) -> tuple[bool, str]:
    out = _run_adb(adb, serial, "shell", "wm", "size")
    sz = _parse_wm_size(out)
    if sz == EXPECTED_RESOLUTION:
        return True, "1280x720"
    if sz == (EXPECTED_RESOLUTION[1], EXPECTED_RESOLUTION[0]):
        disp = _run_adb(adb, serial, "shell", "dumpsys", "display")
        if _is_landscape_1280x720_display(disp):
            return True, "1280x720 (rotated from 720x1280)"
        if not disp.strip() or not re.search(r"\brotation\s+[02]\b", disp, re.IGNORECASE):
            inp = _run_adb(adb, serial, "shell", "dumpsys", "input")
            if _is_landscape_1280x720_display(disp, inp):
                return True, "1280x720 (rotated from 720x1280)"
        return False, "720x1280 (portrait)"
    return False, f"{sz[0]}x{sz[1]}" if sz else f"未知({out or '空'})"


def _is_game_in_foreground(dumpsys_output: str, package_prefix: str = "") -> bool:
    pkg = (package_prefix or os.environ.get("E7_PACKAGE_NAME", "").strip() or "com.stove.epic7").lower()
    lines = [ln.strip() for ln in (dumpsys_output or "").splitlines() if re.search(r"\b(mCurrentFocus|mFocusedApp)\b", ln)]
    return bool(lines) and any(pkg in ln.lower() for ln in lines)


def _parse_confirm_xy(raw: str | None) -> tuple[int, int] | None:
    if not raw or not str(raw).strip():
        return None
    parts = [p.strip() for p in str(raw).split(",")]
    if len(parts) != 2:
        raise ValueError(f"非法的 --confirm-xy 坐标 '{raw}'：须为 'x,y'")
    try:
        cx, cy = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"非法的 --confirm-xy 坐标 '{raw}'：须为整数") from exc
    if not (0 <= cx <= 1280 and 0 <= cy <= 720):
        raise ValueError(f"非法的 --confirm-xy 坐标 ({cx}, {cy})：超出 0..1280 / 0..720")
    return cx, cy


def _resolve_clean_params(args) -> tuple[int, int, int, bool, bool]:
    rp = getattr(args, "rules", None) or ""
    defs = get_clean_defaults(getattr(args, "stage", None) or "mid_late", rules=ge.load_gear_rules(rp) if rp else None)
    exp = getattr(args, "_explicit_clean_args", None)

    def pk(k: str) -> Any:
        if exp is not None:
            return getattr(args, k) if k in exp else defs[k]
        val = getattr(args, k, None)
        return defs[k] if val is None else val

    return int(pk("max_score")), int(pk("heroic_spd")), int(pk("epic_spd")), bool(pk("flat_right")), bool(pk("skip_otherworld"))


def _is_tab_highlighted_blue(img_path: str, cx: int, cy: int) -> bool:
    im = _import_pil_image().open(img_path).convert("RGB")
    hits = sum(
        1 for dx in range(-25, 26, 5) for dy in range(-18, 19, 6)
        if (px := im.getpixel((cx + dx, cy + dy)))[2] > 140 and px[2] > px[0] + 50
    )
    return hits >= 5


def _is_vault_screen_open(img_path: str) -> bool:
    im = _import_pil_image().open(img_path).convert("RGB")
    if im.size != EXPECTED_RESOLUTION or _is_tab_highlighted_blue(img_path, *COORDS["bag_equip_tab"]):
        return False
    pts = [
        im.getpixel((max(0, min(1279, COORDS[k][0] + dx)), max(0, min(719, COORDS[k][1] + dy))))
        for k in ("vault_manage_btn", "vault_close_btn")
        for dx in (-15, 0, 15)
        for dy in (-10, 0, 10)
    ]
    return sum(1 for r, g, b in pts if max(r, g, b) > 35) >= 3 and len(set(pts)) >= 2


def _is_checkbox_checked(img_path: str, cx: int, cy: int) -> bool:
    im = _import_pil_image().open(img_path).convert("RGB")
    hits = sum(
        1 for dx in range(-10, 11, 2) for dy in range(-10, 11, 2)
        if (px := im.getpixel((cx + dx, cy + dy)))[1] > 140
        and px[1] > px[0] + 35
        and px[1] > px[2] + 40
    )
    return hits >= 6


def _ensure_checkbox(adb: str, serial: str, tmp_img: str, key: str, want: bool) -> None:
    xy = COORDS[key]
    _screencap(adb, serial, tmp_img)
    if _is_checkbox_checked(tmp_img, *xy) != want:
        _tap(adb, serial, xy, 0.4)
        _screencap(adb, serial, tmp_img)
        if (actual := _is_checkbox_checked(tmp_img, *xy)) != want:
            raise RuntimeError(f"安全熔断：复选框「{key}」点击后二次回读校验失败（期望={want}，实际={actual}），已中止。")


def _apply_quick_select_params(adb: str, serial: str, tmp_img: str, args, has_pil: bool) -> tuple[int, int, int, bool, bool]:
    ms, hspd, espd, fr, so = _resolve_clean_params(args)
    _tap(adb, serial, COORDS["score_slider"][ms], 0.4)
    if has_pil:
        for k, w in (("chk_heroic_spd", True), ("chk_epic_spd", True), ("chk_flat_right", fr), ("chk_skip_otherworld", so)):
            _ensure_checkbox(adb, serial, tmp_img, k, w)
    _tap(adb, serial, COORDS["heroic_spd_slider"][hspd], 0.4)
    _tap(adb, serial, COORDS["epic_spd_slider"][espd], 0.4)
    return ms, hspd, espd, fr, so


def _run_clean_flow(args, is_vault: bool) -> int:
    try:
        confirm_xy = _parse_confirm_xy(getattr(args, "confirm_xy", ""))
    except ValueError as exc:
        print(f"错误：{exc}")
        return 2
    adb, serial = _resolve_adb(args)
    out_dir = args.out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(out_dir, exist_ok=True)
    ts, pfx = time.strftime("%Y%m%d-%H%M%S"), ("vault" if is_vault else "bag")
    tmp_img = os.path.join(out_dir, f"{pfx}_tmp_{ts}.png")
    try:
        has_pil = _check_pillow(args, "装备保管箱视觉与复选框像素校验" if is_vault else "左侧蓝光页签熔断与复选框像素校验")
    except RuntimeError:
        return 4
    cleanup = lambda: os.remove(tmp_img) if os.path.exists(tmp_img) else None
    if not _is_game_in_foreground(_run_adb(adb, serial, "shell", "dumpsys", "window")):
        print("错误：前台焦点非《第七史诗》，已中止。")
        return 2
    ok, res_str = _verify_resolution_1280x720(adb, serial)
    if not ok:
        print(f"错误（安全熔断）：分辨率为 {res_str}，非 1280x720，已中止。")
        return 5
    if is_vault:
        _tap(adb, serial, COORDS["lobby_bag_btn"], 1.5)
        _tap(adb, serial, COORDS["bag_vault_tab"], 1.3)
        if has_pil and not _is_vault_screen_open(_screencap(adb, serial, tmp_img)):
            print("安全熔断：保管箱视觉校验未通过，已中止。")
            cleanup()
            return 3
        _tap(adb, serial, COORDS["vault_manage_btn"], 1.0)
        _tap(adb, serial, COORDS["vault_arrange_btn"], 1.0)
    elif not getattr(args, "already_in_arrange", False):
        _tap(adb, serial, COORDS["lobby_bag_btn"], 1.8)
        _tap(adb, serial, COORDS["bag_equip_tab"], 1.5)
        if has_pil and not _is_tab_highlighted_blue(_screencap(adb, serial, tmp_img), *COORDS["bag_equip_tab"]):
            print("安全熔断：未命中左侧装备蓝光页签，已中止。")
            cleanup()
            return 3
        _tap(adb, serial, COORDS["equip_manage_btn"], 1.0)
        _tap(adb, serial, COORDS["equip_arrange_btn"], 1.2)
    else:
        _tap(adb, serial, COORDS["arrange_reset_btn"], 0.6)
    ms, hspd, espd, fr, so = _resolve_clean_params(args)
    print(f"[快速选择] 分数<{ms}, 紫>={hspd}速, 红>={espd}速, 固值右三={fr}, 护异界={so}")
    gk, sk = ("vault_gear_btn", "vault_select_btn") if is_vault else ("arrange_gear_btn", "arrange_select_btn")
    _tap(adb, serial, COORDS[gk], 0.8)
    _tap(adb, serial, COORDS["tab_quick_select"], 0.6)
    try:
        _apply_quick_select_params(adb, serial, tmp_img, args, has_pil)
    except RuntimeError as exc:
        print(f"错误：{exc}")
        cleanup()
        return 6
    cfg_s = _screencap(adb, serial, os.path.join(out_dir, f"{pfx}_clean_cfg_{ts}.png"))
    _tap(adb, serial, COORDS[gk], 0.7)
    _tap(adb, serial, COORDS[sk], 1.2)
    preview_s = _screencap(adb, serial, os.path.join(out_dir, f"{pfx}_clean_preview_{ts}.png"))
    print(f"  规则图: {cfg_s} | 预选图: {preview_s}")
    if not args.execute:
        _tap(adb, serial, COORDS["arrange_cancel_btn"], 0.7)
        if is_vault:
            _tap(adb, serial, COORDS["vault_close_btn"], 0.8)
        _tap(adb, serial, COORDS["back_btn"], 0.9)
        cleanup()
        return 0
    action_key = f"{'vault' if is_vault else 'arrange'}_{'extract' if args.action == 'extract' else 'sell'}_btn"
    _tap(adb, serial, COORDS[action_key], 1.2)
    print(f"  二次确认弹窗: {_screencap(adb, serial, os.path.join(out_dir, f'{pfx}_clean_modal_{ts}.png'))}")
    if confirm_xy is not None:
        _tap(adb, serial, confirm_xy, 1.6)
        _tap(adb, serial, (640, 650), 0.7)
        print(f"  已完成: {_screencap(adb, serial, os.path.join(out_dir, f'{pfx}_clean_after_{ts}.png'))}")
    else:
        print("  未传 --confirm-xy，安全停在二次确认弹窗。")
    cleanup()
    return 0


run_clean_bag = lambda args: _run_clean_flow(args, False)
run_clean_vault = lambda args: _run_clean_flow(args, True)
