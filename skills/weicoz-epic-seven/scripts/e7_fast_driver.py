#!/usr/bin/env python3
"""《第七史诗》公共高速实机驱动模块（v1.7.0，开源零硬编码）。

统一为 equip_runner / reforge_runner / batch_enhancer / adb_cleaner 提供：
1. 高速截屏：优先 MuMu 12/15 nemu_ipc 共享内存直读（~11ms，OpenGL bottom-up 自动翻转 + RGBA2BGR），
   不可用或异常时自动平滑降级 adb_stream / adb_pull；snap() 默认零落盘返回内存 BGR ndarray。
2. 高速触控：持久 adb shell 管道（PersistentAdbShell，~36ms/tap，断线自动重连，0% 漏点；
   严禁默认使用 MuMu 15 nemu_ipc 触控）。
3. 分级快速 OCR（FastOcrEngine）：懒加载 pponnxcr / OCR_MODEL.zhs（强制 CPUExecutionProvider），
   提供 ocr_line / ocr_lines / find_bright_bands / ocr_full / wait_until。
4. 视觉金币守卫：has_gold_coin_pixels(crop)。
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib
from typing import Any, Callable, Iterator

try:
    import cv2  # type: ignore
except ImportError:
    cv2 = None  # type: ignore

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

EXPECTED_RESOLUTION: tuple[int, int] = (1280, 720)
PNG_SIG: bytes = b"\x89PNG\r\n\x1a\n"
GOLD_COIN_MIN_PIXELS: int = 45
_SENTINEL: str = "__E7DONE__"
_NEMU_DLL_RELS: tuple[str, ...] = (
    os.path.join("shell", "sdk", "external_renderer_ipc.dll"),
    os.path.join("nx_main", "sdk", "external_renderer_ipc.dll"),
    "external_renderer_ipc.dll",
)
_MUMU_STD_REL_DIRS: tuple[str, ...] = (
    os.path.join("Program Files", "Netease", "MuMuPlayer-12.0"),
    os.path.join("Program Files", "Netease", "MuMuPlayerGlobal-12.0"),
    os.path.join("Program Files", "Netease", "MuMuPlayer"),
    os.path.join("Program Files", "Netease", "MuMu Player 12"),
    os.path.join("Program Files", "Netease", "MuMu"),
    os.path.join("Program Files (x86)", "Netease", "MuMuPlayer-12.0"),
    os.path.join("Program Files (x86)", "Netease", "MuMuPlayerGlobal-12.0"),
    os.path.join("Program Files (x86)", "Netease", "MuMuPlayer"),
    os.path.join("Netease", "MuMuPlayer-12.0"),
    os.path.join("Netease", "MuMuPlayerGlobal-12.0"),
    os.path.join("Netease", "MuMuPlayer"),
    "MuMuPlayer-12.0",
    "MuMuPlayerGlobal-12.0",
    "MuMuPlayer",
    "MuMu",
)


def resolve_nemu_dll(nemu_folder: str = "") -> str:
    """动态解析 MuMu 12/15 external_renderer_ipc.dll 路径（优先入参，其次 E7_NEMU_FOLDER）。"""
    folder = (nemu_folder or os.environ.get("E7_NEMU_FOLDER", "")).strip()
    if not folder:
        return ""
    if os.path.isfile(folder) and folder.lower().endswith(".dll"):
        return folder
    for rel in _NEMU_DLL_RELS:
        cand = os.path.join(folder, rel)
        if os.path.isfile(cand):
            return cand
    nx_device = os.path.join(folder, "nx_device")
    if os.path.isdir(nx_device):
        try:
            entries = sorted(os.listdir(nx_device), reverse=True)
        except OSError:
            entries = []
        for entry in entries:
            cand = os.path.join(nx_device, entry, "shell", "sdk", "external_renderer_ipc.dll")
            if os.path.isfile(cand):
                return cand
    return ""


def _find_adb_in_mumu_root(root: str) -> str:
    """在候选 MuMu 根目录下探测自带 adb 可执行文件（兼容 nx_device/*/shell/adb.exe 与 shell/adb.exe）。"""
    base = (root or "").strip()
    if not base or not os.path.isdir(base):
        return ""
    nx_device = os.path.join(base, "nx_device")
    if os.path.isdir(nx_device):
        try:
            entries = sorted(os.listdir(nx_device), reverse=True)
        except OSError:
            entries = []
        for entry in entries:
            for exe_name in ("adb.exe", "adb"):
                cand = os.path.join(nx_device, entry, "shell", exe_name)
                if os.path.isfile(cand):
                    return cand
    for rel in (
        os.path.join("shell", "adb.exe"),
        os.path.join("shell", "adb"),
        os.path.join("nx_main", "adb.exe"),
        os.path.join("nx_main", "adb"),
        "adb.exe",
        "adb",
    ):
        cand = os.path.join(base, rel)
        if os.path.isfile(cand):
            return cand
    return ""


def _infer_mumu_root_from_path(path_str: str, *, require_dll: bool = False) -> str:
    """从可执行文件或子目录路径逐级向上反推 MuMu 根目录（最多 5 层，优先命中 nemu DLL）。"""
    raw = (path_str or "").strip().strip('"').strip("'")
    if not raw or (os.path.sep not in raw and "/" not in raw):
        return ""
    cur = os.path.abspath(raw)
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    ancestors: list[str] = []
    node = cur
    for _ in range(5):
        if not node:
            break
        ancestors.append(node)
        parent = os.path.dirname(node)
        if parent == node:
            break
        node = parent
    for cand in ancestors:
        if resolve_nemu_dll(cand):
            return cand
    if require_dll:
        return ""
    for cand in ancestors:
        if _find_adb_in_mumu_root(cand):
            return cand
    return ""


def _parse_aes_config_json(aes_config_json: str) -> dict[str, str]:
    """安全解析 AutoEpicSeven 配置文件（如 e7_global.json）中的 Serial 与 EmulatorInfo.path。"""
    out = {"serial": "", "nemu_folder": "", "adb_path": ""}
    cfg_path = (aes_config_json or "").strip()
    if not cfg_path or not os.path.isfile(cfg_path):
        return out
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return out
    if not isinstance(data, dict):
        return out
    alas = data.get("Alas")
    if not isinstance(alas, dict):
        return out

    emu = alas.get("Emulator")
    if isinstance(emu, dict):
        raw_serial = str(emu.get("Serial") or "").strip()
        if raw_serial and raw_serial.lower() != "auto":
            out["serial"] = raw_serial

    emu_info = alas.get("EmulatorInfo")
    if isinstance(emu_info, dict):
        raw_path = str(emu_info.get("path") or "").strip()
        if raw_path:
            root = _infer_mumu_root_from_path(raw_path, require_dll=False)
            if root:
                if resolve_nemu_dll(root):
                    out["nemu_folder"] = root
                found_adb = _find_adb_in_mumu_root(root)
                if found_adb:
                    out["adb_path"] = found_adb
    return out


def _clean_winreg_path_value(raw: str) -> str:
    """清理 Windows 注册表中的路径字段（去除引号、图标索引 `,0` 与命令行参数）。"""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if txt.startswith('"'):
        end = txt.find('"', 1)
        if end > 1:
            txt = txt[1:end]
        else:
            txt = txt.strip('"')
    else:
        for ext in (".exe", ".dll", ".ico"):
            idx = txt.lower().find(ext)
            if idx != -1:
                txt = txt[: idx + len(ext)]
                break
    if "," in txt:
        head, tail = txt.rsplit(",", 1)
        if tail.strip().lstrip("-").isdigit():
            txt = head
    return txt.strip().strip('"')


def _probe_windows_registry_nemu() -> list[str]:
    """仅读探测 Windows 注册表卸载项与 MuMu 安装路径，任意异常静默跳过。"""
    if sys.platform != "win32":
        return []
    try:
        import winreg  # type: ignore
    except Exception:
        return []

    raw_paths: list[str] = []
    uninstall_subkeys = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    direct_subkeys = (
        r"SOFTWARE\Netease\MuMuPlayer-12.0",
        r"SOFTWARE\Netease\MuMuPlayerGlobal-12.0",
        r"SOFTWARE\Netease\MuMuPlayer",
        r"SOFTWARE\Netease\MuMu",
        r"SOFTWARE\WOW6432Node\Netease\MuMuPlayer-12.0",
        r"SOFTWARE\WOW6432Node\Netease\MuMuPlayerGlobal-12.0",
    )
    hives = (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)

    for hive in hives:
        for subkey in direct_subkeys:
            try:
                with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
                    for val_name in ("InstallLocation", "InstallPath", "Path", "RootDir"):
                        try:
                            val, _ = winreg.QueryValueEx(key, val_name)
                            if isinstance(val, str) and val.strip():
                                raw_paths.append(val.strip())
                        except OSError:
                            pass
            except OSError:
                pass

        for ukey in uninstall_subkeys:
            try:
                with winreg.OpenKey(hive, ukey, 0, winreg.KEY_READ) as parent:
                    count = winreg.QueryInfoKey(parent)[0]
                    for idx in range(count):
                        try:
                            name = winreg.EnumKey(parent, idx)
                        except OSError:
                            continue
                        try:
                            with winreg.OpenKey(parent, name, 0, winreg.KEY_READ) as item:
                                disp = ""
                                try:
                                    dval, _ = winreg.QueryValueEx(item, "DisplayName")
                                    disp = str(dval or "")
                                except OSError:
                                    pass
                                if "mumu" not in name.lower() and "mumu" not in disp.lower():
                                    continue
                                for val_name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                    try:
                                        val, _ = winreg.QueryValueEx(item, val_name)
                                        if isinstance(val, str) and val.strip():
                                            raw_paths.append(val.strip())
                                    except OSError:
                                        pass
                        except OSError:
                            continue
            except OSError:
                pass

    roots: list[str] = []
    seen: set[str] = set()
    for rp in raw_paths:
        cleaned = _clean_winreg_path_value(rp)
        if not cleaned:
            continue
        root = _infer_mumu_root_from_path(cleaned, require_dll=False)
        if root:
            norm = os.path.normcase(os.path.abspath(root))
            if norm not in seen:
                seen.add(norm)
                roots.append(root)
    return roots


def _list_windows_fixed_drives() -> list[str]:
    """列出 Windows 本地固定盘符（跳过离线网络盘与光驱）。"""
    if sys.platform != "win32":
        return []
    drives: list[str] = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = f"{chr(ord('A') + i)}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                    drives.append(root)
        if drives:
            return drives
    except Exception:
        pass
    for letter in "CDEFGH":
        root = f"{letter}:\\"
        if os.path.isdir(root):
            drives.append(root)
    return drives


def _probe_standard_drive_nemu(drive_roots: list[str] | None = None) -> list[str]:
    """按通用相对盘符标准子目录动态探测 MuMu 目录（绝不硬编码特定宿主机用户名）。"""
    roots_to_scan = list(drive_roots) if drive_roots is not None else _list_windows_fixed_drives()
    found: list[str] = []
    seen: set[str] = set()
    for drv in roots_to_scan:
        if not drv:
            continue
        for rel in _MUMU_STD_REL_DIRS:
            cand = os.path.join(drv, rel)
            if not os.path.isdir(cand):
                continue
            if resolve_nemu_dll(cand) or _find_adb_in_mumu_root(cand):
                norm = os.path.normcase(os.path.abspath(cand))
                if norm not in seen:
                    seen.add(norm)
                    found.append(cand)
    return found


def discover_adb_and_nemu(
    adb_path: str = "",
    nemu_folder: str = "",
    serial: str = "",
    aes_config_json: str = "",
) -> dict[str, Any]:
    """零硬编码自适应探测 ADB、MuMu 目录与设备序列号。

    优先级：显式入参 > 环境变量（E7_ADB_PATH / E7_NEMU_FOLDER / E7_ADB_SERIAL / E7_AES_CONFIG_JSON）
    > AES 配置文件（Alas.Emulator.Serial 与 Alas.EmulatorInfo.path）> 系统 PATH 中的 adb
    > Windows 注册表（仅读）> 通用相对盘符标准子目录 > 回退默认值 `"adb"`。
    """
    res_adb = (adb_path or "").strip()
    src_adb = "explicit" if res_adb else ""
    res_nemu = (nemu_folder or "").strip()
    src_nemu = "explicit" if res_nemu else ""
    res_serial = (serial or "").strip()
    src_serial = "explicit" if res_serial else ""
    res_aes = (aes_config_json or "").strip()

    if not res_adb:
        env_adb = os.environ.get("E7_ADB_PATH", "").strip()
        if env_adb:
            res_adb = env_adb
            src_adb = "env:E7_ADB_PATH"
    if not res_nemu:
        env_nemu = os.environ.get("E7_NEMU_FOLDER", "").strip()
        if env_nemu:
            res_nemu = env_nemu
            src_nemu = "env:E7_NEMU_FOLDER"
    if not res_serial:
        env_serial = os.environ.get("E7_ADB_SERIAL", "").strip()
        if env_serial:
            res_serial = env_serial
            src_serial = "env:E7_ADB_SERIAL"
    if not res_aes:
        res_aes = os.environ.get("E7_AES_CONFIG_JSON", "").strip()

    # 从已明确的 adb_path 向上反推 MuMu 目录
    if not res_nemu and res_adb:
        inferred = _infer_mumu_root_from_path(res_adb, require_dll=True)
        if inferred:
            res_nemu = inferred
            src_nemu = "adb_parent"

    # 从已明确的 nemu_folder 查找自带 adb
    if not res_adb and res_nemu:
        bundled = _find_adb_in_mumu_root(res_nemu)
        if bundled:
            res_adb = bundled
            src_adb = "nemu_folder"

    # 从 E7_AES_CONFIG_JSON（如 e7_global.json）解析 Serial 与 EmulatorInfo.path
    if res_aes and (not res_serial or not res_nemu or not res_adb):
        aes_info = _parse_aes_config_json(res_aes)
        if not res_serial and aes_info["serial"]:
            res_serial = aes_info["serial"]
            src_serial = "aes_config"
        if not res_nemu and aes_info["nemu_folder"]:
            res_nemu = aes_info["nemu_folder"]
            src_nemu = "aes_config"
        if not res_adb and aes_info["adb_path"]:
            res_adb = aes_info["adb_path"]
            src_adb = "aes_config"

    # 从系统 PATH 探测 adb，并尝试向上反推 MuMu 根目录
    if not res_adb:
        which_adb = shutil.which("adb")
        if which_adb:
            res_adb = which_adb
            src_adb = "path"
            if not res_nemu:
                inferred = _infer_mumu_root_from_path(which_adb, require_dll=True)
                if inferred:
                    res_nemu = inferred
                    src_nemu = "adb_parent"

    # Windows 注册表只读探测
    if not res_nemu or not res_adb:
        for reg_root in _probe_windows_registry_nemu():
            if not res_nemu and resolve_nemu_dll(reg_root):
                res_nemu = reg_root
                src_nemu = "winreg"
            if not res_adb:
                found_adb = _find_adb_in_mumu_root(reg_root)
                if found_adb:
                    res_adb = found_adb
                    src_adb = "winreg"
            if res_nemu and res_adb:
                break

    # 通用相对盘符标准子目录探测（零用户名硬编码）
    if not res_nemu or not res_adb:
        for std_root in _probe_standard_drive_nemu():
            if not res_nemu and resolve_nemu_dll(std_root):
                res_nemu = std_root
                src_nemu = "standard_dir"
            if not res_adb:
                found_adb = _find_adb_in_mumu_root(std_root)
                if found_adb:
                    res_adb = found_adb
                    src_adb = "standard_dir"
            if res_nemu and res_adb:
                break

    if not res_adb:
        res_adb = "adb"
        src_adb = "fallback"

    return {
        "adb_path": res_adb,
        "nemu_folder": res_nemu,
        "nemu_dll": resolve_nemu_dll(res_nemu) if res_nemu else "",
        "serial": res_serial,
        "aes_config_json": res_aes,
        "sources": {
            "adb_path": src_adb,
            "nemu_folder": src_nemu or "none",
            "serial": src_serial or "none",
        },
    }


def resolve_adb_path(adb_path: str = "", nemu_folder: str = "", aes_config_json: str = "") -> str:
    """动态解析 adb 可执行文件路径（接入 discover_adb_and_nemu 全链路探测，最终回退 `"adb"`）。"""
    return str(
        discover_adb_and_nemu(
            adb_path=adb_path,
            nemu_folder=nemu_folder,
            aes_config_json=aes_config_json,
        )["adb_path"]
    )


def resolve_nemu_folder(nemu_folder: str = "", adb_path: str = "", aes_config_json: str = "") -> str:
    """动态探测 MuMu 12/15 安装目录：支持显式参数、环境变量、AES 配置、adb 路径反推与注册表/标准目录探测。"""
    return str(
        discover_adb_and_nemu(
            adb_path=adb_path,
            nemu_folder=nemu_folder,
            aes_config_json=aes_config_json,
        )["nemu_folder"]
    )


def write_rgba_png(path: str, w: int, h: int, rgba_bu: bytes) -> None:
    """纯标准库将 OpenGL bottom-up RGBA 原始帧垂直翻转并编码写入 PNG（零第三方依赖）。"""
    stride = w * 4
    rows = b"".join(b"\x00" + rgba_bu[y * stride:(y + 1) * stride] for y in range(h - 1, -1, -1))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = _chunk(b"IHDR", struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(rows, 1))
    with open(path, "wb") as fh:
        fh.write(PNG_SIG + ihdr + idat + _chunk(b"IEND", b""))


def frame_size(img: Any) -> tuple[int, int]:
    """返回帧图像 (width, height)，兼容 NumPy ndarray 与纯 Python 2D 像素列表。"""
    if img is None:
        return 0, 0
    if np is not None and isinstance(img, np.ndarray):
        if img.ndim < 2:
            return 0, 0
        return int(img.shape[1]), int(img.shape[0])
    h = len(img)
    w = len(img[0]) if h else 0
    return w, h


def rgba_bottom_up_to_bgr(w: int, h: int, raw: bytes) -> Any:
    """将 MuMu nemu_ipc 返回的 OpenGL bottom-up RGBA 字节转为正向 BGR（优先 ndarray，无 numpy 降级 2D 列表）。"""
    if np is not None:
        rgba = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))
        if cv2 is not None:
            return cv2.flip(cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR), 0)
        return rgba[::-1, :, 2::-1].copy()
    stride = w * 4
    rows: list[list[tuple[int, int, int]]] = []
    for y in range(h - 1, -1, -1):
        base = y * stride
        row = [(raw[base + x * 4 + 2], raw[base + x * 4 + 1], raw[base + x * 4]) for x in range(w)]
        rows.append(row)
    return rows


def decode_png_bytes_to_bgr(png_bytes: bytes) -> Any:
    """将内存 PNG 字节解码为 BGR ndarray（优先 cv2.imdecode，零磁盘写入）。"""
    if np is not None and cv2 is not None:
        buf = np.frombuffer(png_bytes, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is not None:
            return img
    return None


def load_bgr_from_file(path: str) -> Any:
    """从磁盘 PNG 加载 BGR ndarray（兼容 Windows Unicode 路径）。"""
    if np is not None and cv2 is not None:
        buf = np.fromfile(path, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        if img is not None:
            return img
    return None


def run_adb(adb: str, serial: str, *cmd_args: str, timeout: float | None = None) -> str:
    """执行单次非交互 ADB 命令（用于环境检查、拉文件等非高频操作）。"""
    cmd = [adb, "-s", serial, *cmd_args] if serial else [adb, *cmd_args]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=timeout,
    )
    if res.returncode != 0:
        raise RuntimeError(f"ADB 命令失败 ({res.returncode}): {' '.join(cmd)}\n{res.stderr}")
    return res.stdout.strip()


_C_STDOUT_LOCK = threading.RLock()
_C_FFLUSH_FUNCS: tuple[Callable[[Any], Any], ...] | None = None


def _load_c_fflush_funcs() -> tuple[Callable[[Any], Any], ...]:
    """懒加载 C 运行时 fflush 函数（用于释放 DLL 缓冲到 NUL，防止恢复 fd 1 后延迟刷出）。"""
    funcs: list[Callable[[Any], Any]] = []
    if sys.platform == "win32":
        for dll_name in ("ucrtbase", "msvcrt"):
            try:
                fn = ctypes.CDLL(dll_name).fflush
                fn.argtypes = [ctypes.c_void_p]
                fn.restype = ctypes.c_int
                funcs.append(fn)
            except Exception:
                pass
    else:
        try:
            fn = ctypes.CDLL(None).fflush
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int
            funcs.append(fn)
        except Exception:
            pass
    return tuple(funcs)


def _flush_c_stdouts() -> None:
    global _C_FFLUSH_FUNCS
    if _C_FFLUSH_FUNCS is None:
        _C_FFLUSH_FUNCS = _load_c_fflush_funcs()
    for fn in _C_FFLUSH_FUNCS:
        try:
            fn(None)
        except Exception:
            pass


@contextlib.contextmanager
def _suppress_c_stdout() -> Iterator[None]:
    """静默原生 DLL 向 OS fd 1（stdout）打印的 C 层噪点，异常安全且无有效 fd 1 时自动跳过。"""
    with _C_STDOUT_LOCK:
        try:
            if sys.stdout is not None:
                sys.stdout.flush()
        except Exception:
            pass
        _flush_c_stdouts()

        saved_fd: int | None = None
        devnull_fd: int | None = None
        redirected = False
        try:
            saved_fd = os.dup(1)
            devnull_fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull_fd, 1)
            redirected = True
        except (OSError, ValueError):
            if devnull_fd is not None:
                try:
                    os.close(devnull_fd)
                except OSError:
                    pass
                devnull_fd = None
            if saved_fd is not None:
                try:
                    os.close(saved_fd)
                except OSError:
                    pass
                saved_fd = None

        try:
            yield
        finally:
            if redirected and saved_fd is not None:
                try:
                    if sys.stdout is not None:
                        sys.stdout.flush()
                except Exception:
                    pass
                _flush_c_stdouts()
                try:
                    os.dup2(saved_fd, 1)
                except OSError:
                    pass
            if devnull_fd is not None:
                try:
                    os.close(devnull_fd)
                except OSError:
                    pass
            if saved_fd is not None:
                try:
                    os.close(saved_fd)
                except OSError:
                    pass


class NemuIpcCapture:
    """MuMu 12/15 external_renderer_ipc.dll 共享内存极速截屏句柄（~5-11ms/帧，只读抓帧不发触控）。"""

    def __init__(self, nemu_folder: str = "", instance_id: int | None = None, display_id: int = 0) -> None:
        self.folder = (nemu_folder or os.environ.get("E7_NEMU_FOLDER", "")).strip()
        self.dll_path = resolve_nemu_dll(self.folder)
        if not self.dll_path:
            raise FileNotFoundError("未找到 external_renderer_ipc.dll（请设 E7_NEMU_FOLDER 或 --nemu-folder）")
        inst_raw = (
            os.environ.get("E7_NEMU_INSTANCE_ID", "0").strip()
            if instance_id is None
            else str(instance_id)
        )
        self.instance_id = int(inst_raw or 0)
        self.display_id = int(display_id)
        self._buf: Any = None
        self._w = ctypes.c_int(0)
        self._h = ctypes.c_int(0)
        with _suppress_c_stdout():
            self._lib = ctypes.CDLL(self.dll_path)
        self._lib.nemu_connect.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
        self._lib.nemu_connect.restype = ctypes.c_int
        self._lib.nemu_disconnect.argtypes = [ctypes.c_int]
        self._lib.nemu_capture_display.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_void_p,
        ]
        self._lib.nemu_capture_display.restype = ctypes.c_int
        with _suppress_c_stdout():
            self._cid = self._lib.nemu_connect(self.folder, self.instance_id)
        if self._cid <= 0:
            raise RuntimeError(f"nemu_connect 失败 (instance_id={self.instance_id})")

    def capture_rgba(self) -> tuple[int, int, bytes]:
        if self._w.value <= 0 or self._h.value <= 0:
            with _suppress_c_stdout():
                rc = self._lib.nemu_capture_display(
                    self._cid,
                    self.display_id,
                    0,
                    ctypes.byref(self._w),
                    ctypes.byref(self._h),
                    None,
                )
            if rc != 0 or self._w.value <= 0 or self._h.value <= 0:
                raise RuntimeError(f"nemu_capture_display 探测失败 (rc={rc})")
            self._buf = (ctypes.c_ubyte * (self._w.value * self._h.value * 4))()
        with _suppress_c_stdout():
            rc = self._lib.nemu_capture_display(
                self._cid,
                self.display_id,
                len(self._buf),
                ctypes.byref(self._w),
                ctypes.byref(self._h),
                self._buf,
            )
        if rc != 0:
            raise RuntimeError(f"nemu_capture_display 抓帧失败 (rc={rc})")
        return self._w.value, self._h.value, bytes(self._buf)

    def capture_bgr(self) -> Any:
        w, h, raw = self.capture_rgba()
        return rgba_bottom_up_to_bgr(w, h, raw)

    def save_png(self, local_path: str) -> str:
        w, h, raw = self.capture_rgba()
        os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
        write_rgba_png(local_path, w, h, raw)
        return local_path

    def close(self) -> None:
        if getattr(self, "_cid", 0) > 0:
            try:
                with _suppress_c_stdout():
                    self._lib.nemu_disconnect(self._cid)
            finally:
                self._cid = 0

    def __enter__(self) -> NemuIpcCapture:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


_SHARED_NEMU_CAP: NemuIpcCapture | None = None


def get_shared_nemu_capture(nemu_folder: str = "", instance_id: int | None = None) -> NemuIpcCapture:
    """获取进程内复用的 nemu_ipc 截屏句柄。"""
    global _SHARED_NEMU_CAP
    if _SHARED_NEMU_CAP is None or _SHARED_NEMU_CAP._cid <= 0:
        _SHARED_NEMU_CAP = NemuIpcCapture(nemu_folder=nemu_folder, instance_id=instance_id)
    return _SHARED_NEMU_CAP


def reset_shared_nemu_capture() -> None:
    """关闭并重置进程内 nemu_ipc 句柄（主要用于测试隔离或异常重连）。"""
    global _SHARED_NEMU_CAP
    if _SHARED_NEMU_CAP is not None:
        try:
            _SHARED_NEMU_CAP.close()
        finally:
            _SHARED_NEMU_CAP = None


def capture_screen_to_file(
    adb: str,
    serial: str,
    local_path: str,
    *,
    backend: str = "",
    nemu_folder: str = "",
    instance_id: int | None = None,
    get_nemu_fn: Callable[..., Any] | None = None,
    run_subproc_fn: Callable[..., Any] | None = None,
    run_adb_fn: Callable[..., str] | None = None,
) -> tuple[str, str]:
    """统一落盘截屏通道：按 nemu_ipc -> adb_stream -> adb_pull 自动降级，返回 (local_path, backend_used)。"""
    mode = (backend or os.environ.get("E7_CAPTURE_BACKEND", "auto")).strip().lower()
    os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
    nemu_getter = get_nemu_fn or get_shared_nemu_capture
    subproc_runner = run_subproc_fn or subprocess.run
    adb_runner = run_adb_fn or run_adb

    if mode in ("auto", "nemu_ipc"):
        if resolve_nemu_dll(nemu_folder):
            try:
                cap = nemu_getter(nemu_folder=nemu_folder, instance_id=instance_id)
                return cap.save_png(local_path), "nemu_ipc"
            except Exception:
                if mode == "nemu_ipc":
                    raise
        elif mode == "nemu_ipc":
            raise RuntimeError("E7_CAPTURE_BACKEND=nemu_ipc 但未找到 external_renderer_ipc.dll（请设 E7_NEMU_FOLDER）")

    if mode in ("auto", "adb_stream"):
        try:
            cmd = [adb, "-s", serial, "exec-out", "screencap", "-p"] if serial else [adb, "exec-out", "screencap", "-p"]
            proc = subproc_runner(cmd, capture_output=True, timeout=10)
            if proc.returncode == 0 and proc.stdout.startswith(PNG_SIG):
                with open(local_path, "wb") as fh:
                    fh.write(proc.stdout)
                return local_path, "adb_stream"
        except Exception:
            if mode == "adb_stream":
                raise
        if mode == "adb_stream":
            raise RuntimeError("adb exec-out screencap 内存流截屏失败")

    remote = "/sdcard/e7_cleaner_tmp.png"
    adb_runner(adb, serial, "shell", "screencap", "-p", remote)
    adb_runner(adb, serial, "pull", remote, local_path)
    adb_runner(adb, serial, "shell", "rm", "-f", remote)
    return local_path, "adb_pull"


class FastScreenCapture:
    """统一高速截屏器：优先 nemu_ipc 11ms 内存 BGR 直读，自动平滑降级 adb_stream -> adb_pull。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        aes_config_json: str = "",
        backend: str = "",
        out_dir: str = "",
        fallback_name: str = "e7_fallback.png",
        get_nemu_fn: Callable[..., Any] | None = None,
        run_subproc_fn: Callable[..., Any] | None = None,
        run_adb_fn: Callable[..., str] | None = None,
    ) -> None:
        disc = discover_adb_and_nemu(
            adb_path=adb,
            nemu_folder=nemu_folder,
            serial=serial,
            aes_config_json=aes_config_json,
        )
        self.adb = disc["adb_path"]
        self.serial = disc["serial"]
        self.nemu_folder = disc["nemu_folder"]
        self.discovery = disc
        self.nemu_instance_id = nemu_instance_id
        self.backend = backend
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.fallback_name = fallback_name
        self._get_nemu_fn = get_nemu_fn or get_shared_nemu_capture
        self._run_subproc_fn = run_subproc_fn or subprocess.run
        self._run_adb_fn = run_adb_fn or run_adb
        self._nemu_failed = False
        self.last_backend = ""
        self.last_path = ""
        self.frame_seq = 0

    def reset_nemu_state(self) -> None:
        self._nemu_failed = False

    def snap(self, *, save_fallback_path: str = "") -> Any:
        """抓取一帧正向 BGR ndarray（默认零 PNG 落盘）；无 cv2/numpy 时返回 None 并写入 last_path。"""
        self.frame_seq += 1
        mode = (self.backend or os.environ.get("E7_CAPTURE_BACKEND", "auto")).strip().lower()

        if mode in ("auto", "nemu_ipc") and not self._nemu_failed:
            dll = resolve_nemu_dll(self.nemu_folder)
            if dll:
                try:
                    cap = self._get_nemu_fn(nemu_folder=self.nemu_folder, instance_id=self.nemu_instance_id)
                    if np is not None:
                        if hasattr(cap, "capture_bgr"):
                            bgr = cap.capture_bgr()
                        else:
                            w, h, raw = cap.capture_rgba()
                            bgr = rgba_bottom_up_to_bgr(w, h, raw)
                        self.last_backend = "nemu_ipc"
                        self.last_path = ""
                        return bgr
                    target = save_fallback_path or os.path.join(self.out_dir, self.fallback_name)
                    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
                    saved = cap.save_png(target)
                    self.last_backend = "nemu_ipc"
                    self.last_path = saved
                    return None
                except Exception:
                    self._nemu_failed = True
                    if mode == "nemu_ipc":
                        raise
            elif mode == "nemu_ipc":
                raise RuntimeError("E7_CAPTURE_BACKEND=nemu_ipc 但未找到 external_renderer_ipc.dll（请设 E7_NEMU_FOLDER）")

        if mode in ("auto", "adb_stream"):
            try:
                cmd = (
                    [self.adb, "-s", self.serial, "exec-out", "screencap", "-p"]
                    if self.serial
                    else [self.adb, "exec-out", "screencap", "-p"]
                )
                proc = self._run_subproc_fn(cmd, capture_output=True, timeout=10)
                if proc.returncode == 0 and proc.stdout.startswith(PNG_SIG):
                    bgr = decode_png_bytes_to_bgr(proc.stdout)
                    if bgr is not None:
                        self.last_backend = "adb_stream"
                        self.last_path = ""
                        return bgr
                    target = save_fallback_path or os.path.join(self.out_dir, self.fallback_name)
                    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
                    with open(target, "wb") as fh:
                        fh.write(proc.stdout)
                    self.last_backend = "adb_stream"
                    self.last_path = target
                    return None
            except Exception:
                if mode == "adb_stream":
                    raise
            if mode == "adb_stream":
                raise RuntimeError("adb exec-out screencap 内存流截屏失败")

        target = save_fallback_path or os.path.join(self.out_dir, self.fallback_name)
        shot_path, used = capture_screen_to_file(
            self.adb,
            self.serial,
            target,
            backend="adb_pull" if mode == "auto" else mode,
            nemu_folder=self.nemu_folder,
            instance_id=self.nemu_instance_id,
            get_nemu_fn=self._get_nemu_fn,
            run_subproc_fn=self._run_subproc_fn,
            run_adb_fn=self._run_adb_fn,
        )
        self.last_backend = used
        self.last_path = shot_path
        return load_bgr_from_file(shot_path)

    def snap_to_file(self, local_path: str) -> tuple[str, str]:
        """落盘抓帧（用于需要保留截图审计的场景），同步记录 last_backend / last_path。"""
        self.frame_seq += 1
        path, used = capture_screen_to_file(
            self.adb,
            self.serial,
            local_path,
            backend=self.backend,
            nemu_folder=self.nemu_folder,
            instance_id=self.nemu_instance_id,
            get_nemu_fn=self._get_nemu_fn,
            run_subproc_fn=self._run_subproc_fn,
            run_adb_fn=self._run_adb_fn,
        )
        self.last_backend = used
        self.last_path = path
        return path, used


class PersistentAdbShell:
    """持久 adb shell 管道（~36ms/tap，断线自动重连，0% 漏点；严禁默认走 MuMu 15 nemu_ipc 触控）。"""

    def __init__(
        self,
        adb: str,
        serial: str,
        *,
        aes_config_json: str = "",
        auto_reconnect: bool = True,
        popen_fn: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if adb and serial:
            self.adb = adb.strip()
            self.serial = serial.strip()
        else:
            disc = discover_adb_and_nemu(adb_path=adb, serial=serial, aes_config_json=aes_config_json)
            self.adb = disc["adb_path"]
            self.serial = disc["serial"]
        self.auto_reconnect = bool(auto_reconnect)
        self._popen_fn = popen_fn or subprocess.Popen
        self._sleep_fn = sleep_fn
        self._proc: Any = None
        self.reconnect_count: int = 0

    def _spawn(self) -> Any:
        cmd = [self.adb, "-s", self.serial, "shell"] if self.serial else [self.adb, "shell"]
        self._proc = self._popen_fn(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        return self._proc

    def _ensure_proc(self) -> Any:
        if self._proc is None or self._proc.poll() is not None:
            if self._proc is not None:
                self.reconnect_count += 1
            return self._spawn()
        return self._proc

    def _exec_once(self, cmd: str) -> str:
        proc = self._ensure_proc()
        if proc.stdin is None or proc.stdout is None:
            raise OSError("持久 adb shell 管道未就绪（stdin/stdout 为空）")
        proc.stdin.write(f"{cmd}; echo {_SENTINEL}\n")
        proc.stdin.flush()
        lines: list[str] = []
        saw_sentinel = False
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            if _SENTINEL in line:
                before = line.split(_SENTINEL, 1)[0].rstrip("\r\n")
                if before:
                    lines.append(before)
                saw_sentinel = True
                break
            lines.append(line.rstrip("\r\n"))
        if not saw_sentinel:
            raise BrokenPipeError(f"持久 adb shell 提前断开（命令: {cmd}）")
        return "\n".join(lines).strip()

    def exec(self, cmd: str) -> str:
        """在持久 shell 管道中执行命令并等待完成哨兵；若管道异常则自动重连并重试 1 次。"""
        try:
            return self._exec_once(cmd)
        except (BrokenPipeError, OSError, ValueError):
            if not self.auto_reconnect:
                raise
            self.close()
            self.reconnect_count += 1
            self._spawn()
            return self._exec_once(cmd)

    def exec_cmd(self, cmd: str) -> str:
        """向后兼容别名，等价于 exec(cmd)。"""
        return self.exec(cmd)

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        self.exec(f"input tap {int(xy[0])} {int(xy[1])}")
        if wait_s > 0:
            self._sleep_fn(wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        dur = max(100, int(duration_ms))
        self.exec(
            f"input swipe {int(start_xy[0])} {int(start_xy[1])} "
            f"{int(end_xy[0])} {int(end_xy[1])} {dur}"
        )
        if wait_s > 0:
            self._sleep_fn(wait_s)

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
            except OSError:
                pass
            self._proc = None

    def __enter__(self) -> PersistentAdbShell:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


_SHARED_ADB_SHELLS: dict[tuple[str, str], PersistentAdbShell] = {}


def get_shared_adb_shell(adb: str, serial: str) -> PersistentAdbShell:
    """获取按 (adb, serial) 复用的持久 adb shell 实例（供无状态调用方复用）。"""
    key = (adb or "adb", serial or "")
    shell = _SHARED_ADB_SHELLS.get(key)
    if shell is None:
        shell = PersistentAdbShell(key[0], key[1])
        _SHARED_ADB_SHELLS[key] = shell
    return shell


def close_shared_adb_shells() -> None:
    """关闭并清空全部共享持久 adb shell 管道。"""
    for shell in list(_SHARED_ADB_SHELLS.values()):
        shell.close()
    _SHARED_ADB_SHELLS.clear()


def crop_roi(img: Any, box: tuple[int, int, int, int]) -> Any:
    """按 (x1, y1, x2, y2) 安全裁剪 BGR/RGB ndarray 或 2D 像素列表。"""
    x1, y1, x2, y2 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
    if np is not None and isinstance(img, np.ndarray):
        h, w = int(img.shape[0]), int(img.shape[1])
        cx1, cy1 = max(0, min(w, x1)), max(0, min(h, y1))
        cx2, cy2 = max(cx1, min(w, x2)), max(cy1, min(h, y2))
        return img[cy1:cy2, cx1:cx2]
    if not img:
        return []
    h = len(img)
    w = len(img[0]) if h else 0
    cx1, cy1 = max(0, min(w, x1)), max(0, min(h, y1))
    cx2, cy2 = max(cx1, min(w, x2)), max(cy1, min(h, y2))
    return [row[cx1:cx2] for row in img[cy1:cy2]]


def find_bright_bands(
    img: Any,
    x1: int = 45,
    y1: int = 242,
    x2: int = 350,
    y2: int = 545,
    *,
    min_bright: int = 125,
    min_cols: int = 4,
    min_height: int = 8,
    pad_y: int = 4,
) -> list[tuple[int, int]]:
    """0.2ms NumPy 亮带行切分器：在 (x1, y1, x2, y2) 内检测连续亮文字行纵坐标带。"""
    if img is None:
        return []
    if np is not None and isinstance(img, np.ndarray):
        if img.ndim < 2 or img.size == 0:
            return []
        img_h, img_w = int(img.shape[0]), int(img.shape[1])
        cx1, cy1 = max(0, int(x1)), max(0, int(y1))
        cx2, cy2 = min(img_w, int(x2)), min(img_h, int(y2))
        if cx2 <= cx1 or cy2 <= cy1:
            return []
        roi = img[cy1:cy2, cx1:cx2]
        bright = roi.max(axis=2) if roi.ndim >= 3 else roi
        row_cnt = (bright > min_bright).sum(axis=1)
        counts = [int(c) for c in row_cnt]
    else:
        if not img or not img[0]:
            return []
        img_h, img_w = len(img), len(img[0])
        cx1, cy1 = max(0, int(x1)), max(0, int(y1))
        cx2, cy2 = min(img_w, int(x2)), min(img_h, int(y2))
        if cx2 <= cx1 or cy2 <= cy1:
            return []
        counts = []
        for y in range(cy1, cy2):
            row = img[y]
            cnt = 0
            for x in range(cx1, cx2):
                px = row[x]
                val = max(px[0], px[1], px[2]) if isinstance(px, (tuple, list)) else int(px)
                if val > min_bright:
                    cnt += 1
            counts.append(cnt)

    height = cy2 - cy1
    bands: list[tuple[int, int]] = []
    in_band = False
    start = 0
    for idx, cnt in enumerate(counts):
        if cnt >= min_cols and not in_band:
            in_band = True
            start = idx
        elif cnt < min_cols and in_band:
            in_band = False
            if idx - start >= min_height:
                bands.append((cy1 + max(0, start - pad_y), cy1 + min(height, idx + pad_y)))
    if in_band and height - start >= min_height:
        bands.append((cy1 + max(0, start - pad_y), cy2))
    return bands


def _ensure_cpu_only(ts: Any) -> None:
    """确保 pponnxcr 子推理会话仅使用 CPUExecutionProvider，避免争抢 GPU 显存。"""
    for attr in ("text_detector", "text_recognizer", "text_classifier"):
        comp = getattr(ts, attr, None)
        if comp is None:
            continue
        pred = getattr(comp, "predictor", None) or getattr(comp, "session", None)
        if pred is None or not hasattr(pred, "get_providers"):
            continue
        try:
            providers = list(pred.get_providers())
            if providers != ["CPUExecutionProvider"] and hasattr(pred, "set_providers"):
                pred.set_providers(["CPUExecutionProvider"])
        except Exception:
            pass


class FastOcrEngine:
    """统一分级快速 OCR 引擎（懒加载 pponnxcr / OCR_MODEL.zhs，默认强制 CPU）。"""

    def __init__(self, text_system: Any | None = None) -> None:
        self._ts = text_system

    def _get_ts(self) -> Any:
        if self._ts is not None:
            return self._ts
        try:
            from pponnxcr import TextSystem  # type: ignore

            ts = TextSystem("zhs")
            _ensure_cpu_only(ts)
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
        if aes_root and os.path.isdir(aes_root):
            if aes_root not in sys.path:
                sys.path.insert(0, aes_root)
            try:
                from module.ocr.models import OCR_MODEL  # type: ignore

                ts = OCR_MODEL.zhs
                _ensure_cpu_only(ts)
                self._ts = ts
                return self._ts
            except Exception:
                pass
        raise RuntimeError(
            "OCR_UNAVAILABLE: 未检测到 pponnxcr（建议在含 pponnxcr 的 Python 环境运行，或配置 E7_AES_DIR / E7_AES_CTL）"
        )

    @staticmethod
    def _unwrap_text(res: Any) -> str:
        if res is None:
            return ""
        if isinstance(res, (tuple, list)) and res:
            return str(res[0]).strip()
        if isinstance(res, dict):
            return str(res.get("ocr_text") or res.get("text") or "").strip()
        if hasattr(res, "ocr_text"):
            return str(getattr(res, "ocr_text") or "").strip()
        return str(res).strip()

    def ocr_single_line(self, crop: Any) -> str:
        """~10ms 单行识别（直接传入已裁剪图）。"""
        ts = self._get_ts()
        return self._unwrap_text(ts.ocr_single_line(crop))

    def ocr_line(self, img: Any, box: tuple[int, int, int, int] | None = None) -> str:
        """~10ms 单行识别（按 box=(x1,y1,x2,y2) 裁剪后调用 ocr_single_line）。"""
        crop = crop_roi(img, box) if box is not None else img
        return self.ocr_single_line(crop)

    def ocr_lines(self, crops: list[Any]) -> list[str]:
        """单次批量行识别（供固定行列表与亮带切行复用）。"""
        if not crops:
            return []
        ts = self._get_ts()
        if hasattr(ts, "ocr_lines"):
            return [self._unwrap_text(r) for r in ts.ocr_lines(crops)]
        return [self._unwrap_text(ts.ocr_single_line(c)) for c in crops]

    @staticmethod
    def find_bright_bands(
        img: Any,
        x1: int = 45,
        y1: int = 242,
        x2: int = 350,
        y2: int = 545,
        *,
        min_bright: int = 125,
        min_cols: int = 4,
        min_height: int = 8,
        pad_y: int = 4,
    ) -> list[tuple[int, int]]:
        return find_bright_bands(
            img,
            x1,
            y1,
            x2,
            y2,
            min_bright=min_bright,
            min_cols=min_cols,
            min_height=min_height,
            pad_y=pad_y,
        )

    def ocr_bands_lines(
        self,
        img: Any,
        box: tuple[int, int, int, int],
        *,
        min_bright: int = 125,
        min_cols: int = 4,
        min_height: int = 8,
        pad_y: int = 4,
    ) -> tuple[list[tuple[int, int]], list[str]]:
        """在指定 ROI 内亮带切行后单次批量 ocr_lines，返回 (bands, texts)。"""
        x1, y1, x2, y2 = box
        bands = find_bright_bands(
            img,
            x1,
            y1,
            x2,
            y2,
            min_bright=min_bright,
            min_cols=min_cols,
            min_height=min_height,
            pad_y=pad_y,
        )
        if not bands:
            return [], []
        crops = [crop_roi(img, (x1, by1, x2, by2)) for by1, by2 in bands]
        return bands, self.ocr_lines(crops)

    def ocr_full(self, img: Any, box: tuple[int, int, int, int] | None = None, scale: int = 1) -> str:
        """全检 + 识别（detect_and_ocr），仅作为低置信/多行复杂区/歧义兜底。"""
        ts = self._get_ts()
        crop = crop_roi(img, box) if box is not None else img
        if scale > 1 and cv2 is not None and np is not None and isinstance(crop, np.ndarray):
            crop = cv2.resize(
                crop,
                (crop.shape[1] * scale, crop.shape[0] * scale),
                interpolation=cv2.INTER_CUBIC,
            )
            crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(20, 20, 20))
        res = ts.detect_and_ocr(crop) or []

        def _sort_key(item: Any) -> tuple[int, float]:
            bx = getattr(item, "box", None)
            if bx is not None:
                return (round(float(bx[0][1]) / (16 * max(1, scale))), float(bx[0][0]))
            if isinstance(item, dict) and item.get("box") is not None:
                b0 = item["box"][0]
                return (round(float(b0[1]) / (16 * max(1, scale))), float(b0[0]))
            return (0, 0.0)

        res_sorted = sorted(res, key=_sort_key)
        parts = [self._unwrap_text(b) for b in res_sorted]
        return " | ".join(p for p in parts if p)


_SHARED_FAST_OCR: FastOcrEngine | None = None


def get_shared_fast_ocr() -> FastOcrEngine:
    """获取进程内复用的惰性 FastOcrEngine 单例。"""
    global _SHARED_FAST_OCR
    if _SHARED_FAST_OCR is None:
        _SHARED_FAST_OCR = FastOcrEngine()
    return _SHARED_FAST_OCR


def reset_shared_fast_ocr() -> None:
    """重置进程内 FastOcrEngine 单例（仅用于测试隔离）。"""
    global _SHARED_FAST_OCR
    _SHARED_FAST_OCR = None


def wait_until(
    pred: Callable[[], bool],
    timeout: float = 2.5,
    interval: float = 0.045,
    *,
    on_poll: Callable[[], Any] | None = None,
    max_polls: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> bool:
    """基于 11ms 内存截屏的轻量状态轮询（支持 on_poll 刷新帧与 0 间隔确定性测试）。"""
    deadline = clock_fn() + max(0.0, float(timeout))
    if max_polls is not None:
        eff_polls = max(1, int(max_polls))
    elif interval > 0:
        eff_polls = max(3, int(timeout / max(interval, 0.02)) + 10)
    else:
        eff_polls = 3

    for attempt in range(eff_polls):
        if on_poll is not None:
            on_poll()
        if pred():
            return True
        if interval <= 0 or clock_fn() >= deadline:
            if attempt >= 2 or interval > 0:
                return False
        else:
            sleep_fn(interval)
    return False


def has_gold_coin_pixels(crop: Any, *, min_pixels: int = GOLD_COIN_MIN_PIXELS) -> bool:
    """非 OCR 视觉金币守卫：检测 BGR 裁剪区内黄橙色金币图标像素（R>190, G>135, B<85）。"""
    if crop is None:
        return False
    if np is not None and isinstance(crop, np.ndarray):
        if crop.ndim < 3 or crop.size == 0:
            return False
        b = crop[:, :, 0]
        g = crop[:, :, 1]
        r = crop[:, :, 2]
        gold_px = int(((r > 190) & (g > 135) & (b < 85)).sum())
        return gold_px >= min_pixels
    gold_px = 0
    for row in crop:
        for px in row:
            if px[2] > 190 and px[1] > 135 and px[0] < 85:
                gold_px += 1
                if gold_px >= min_pixels:
                    return True
    return False


class E7FastDriver:
    """面向实机自动化脚本的组合门面：统一封装截屏、持久触控、分级 OCR、轮询与金币守卫。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        nemu_folder: str = "",
        nemu_instance_id: int | None = None,
        aes_config_json: str = "",
        backend: str = "",
        out_dir: str = "",
        ocr_engine: FastOcrEngine | None = None,
        capturer: FastScreenCapture | None = None,
        shell: PersistentAdbShell | None = None,
    ) -> None:
        disc = discover_adb_and_nemu(
            adb_path=adb,
            nemu_folder=nemu_folder,
            serial=serial,
            aes_config_json=aes_config_json,
        )
        self.adb = disc["adb_path"]
        self.serial = disc["serial"]
        self.nemu_folder = disc["nemu_folder"]
        self.discovery = disc
        self.nemu_instance_id = nemu_instance_id
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self.capturer = capturer or FastScreenCapture(
            adb=self.adb,
            serial=self.serial,
            nemu_folder=self.nemu_folder,
            nemu_instance_id=self.nemu_instance_id,
            aes_config_json=aes_config_json,
            backend=backend,
            out_dir=self.out_dir,
        )
        self._shell = shell
        self.ocr = ocr_engine or get_shared_fast_ocr()
        self.last_frame: Any = None

    def get_shell(self) -> PersistentAdbShell:
        if self._shell is None:
            self._shell = PersistentAdbShell(self.adb, self.serial)
        return self._shell

    def snap(self, *, save_fallback_path: str = "") -> Any:
        self.last_frame = self.capturer.snap(save_fallback_path=save_fallback_path)
        return self.last_frame

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        self.get_shell().tap(xy, wait_s=wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        self.get_shell().swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s)

    def exec(self, cmd: str) -> str:
        return self.get_shell().exec(cmd)

    def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
        frame = self.last_frame if img is None else img
        if frame is None:
            frame = self.snap()
        return self.ocr.ocr_line(frame, box)

    def ocr_lines(self, crops: list[Any]) -> list[str]:
        return self.ocr.ocr_lines(crops)

    def ocr_full(self, box: tuple[int, int, int, int] | None = None, scale: int = 1, img: Any = None) -> str:
        frame = self.last_frame if img is None else img
        if frame is None:
            frame = self.snap()
        return self.ocr.ocr_full(frame, box, scale=scale)

    def find_bright_bands(
        self,
        x1: int = 45,
        y1: int = 242,
        x2: int = 350,
        y2: int = 545,
        img: Any = None,
        **kwargs: Any,
    ) -> list[tuple[int, int]]:
        frame = self.last_frame if img is None else img
        if frame is None:
            frame = self.snap()
        return find_bright_bands(frame, x1, y1, x2, y2, **kwargs)

    def wait_until(
        self,
        pred: Callable[[], bool],
        timeout: float = 2.5,
        interval: float = 0.045,
        *,
        refresh: bool = True,
        max_polls: int | None = None,
    ) -> bool:
        return wait_until(
            pred,
            timeout=timeout,
            interval=interval,
            on_poll=self.snap if refresh else None,
            max_polls=max_polls,
        )

    def has_gold_coin_pixels(
        self,
        box: tuple[int, int, int, int] | None = None,
        img: Any = None,
        *,
        min_pixels: int = GOLD_COIN_MIN_PIXELS,
    ) -> bool:
        frame = self.last_frame if img is None else img
        if frame is None:
            frame = self.snap()
        crop = crop_roi(frame, box) if box is not None else frame
        return has_gold_coin_pixels(crop, min_pixels=min_pixels)

    def close(self) -> None:
        if self._shell is not None:
            self._shell.close()
            self._shell = None

    def __enter__(self) -> E7FastDriver:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
