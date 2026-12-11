#!/usr/bin/env python3
"""公共高速驱动 e7_fast_driver.py 及四大实机脚本/抓包升级（v1.7.0）完整离线单元测试。"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest
from types import SimpleNamespace
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import batch_enhancer as be
import capture_pktmon as cp
import e7_cli
import e7_fast_driver as fd
import equip_runner as er
import reforge_runner as rf
import unified_driver as ud

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


class _FakePipeWriter:
    def __init__(self, on_write) -> None:
        self._on_write = on_write
        self.commands: list[str] = []

    def write(self, data: str) -> int:
        self.commands.append(data)
        self._on_write(data)
        return len(data)

    def flush(self) -> None:
        return None


class _FakePipeReader:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _FakePopenProc:
    def __init__(self, *, fail_on_write: bool = False, eof_once: bool = False, payload: str = "ok") -> None:
        self._fail_on_write = fail_on_write
        self._eof_once = eof_once
        self._payload = payload
        self._alive = True
        self._out_lines: list[str] = []
        self.terminated = False
        self.stdin = _FakePipeWriter(self._handle_write)
        self.stdout = _FakePipeReader(self._out_lines)

    def _handle_write(self, data: str) -> None:
        if self._fail_on_write:
            self._alive = False
            raise BrokenPipeError("simulated broken pipe")
        if self._eof_once:
            self._alive = False
            self._out_lines.clear()
            return
        if self._payload:
            self._out_lines.append(f"{self._payload}\n")
        self._out_lines.append("__E7DONE__\n")

    def poll(self) -> int | None:
        return None if self._alive else 1

    def terminate(self) -> None:
        self.terminated = True
        self._alive = False


class _FakeOcrBackend:
    def __init__(
        self,
        *,
        single_fn=None,
        lines_fn=None,
        detect_fn=None,
        has_ocr_lines: bool = True,
    ) -> None:
        self._single_fn = single_fn or (lambda _crop: ("", 0.99))
        self._lines_fn = lines_fn or (lambda crops: [(f"line{i}", 0.99) for i in range(len(crops))])
        self._detect_fn = detect_fn or (lambda _crop: [])
        self.single_calls = 0
        self.lines_calls = 0
        self.detect_calls = 0
        if not has_ocr_lines:
            self.ocr_lines = None  # type: ignore

    def ocr_single_line(self, crop):
        self.single_calls += 1
        return self._single_fn(crop)

    def ocr_lines(self, crops):
        self.lines_calls += 1
        return self._lines_fn(crops)

    def detect_and_ocr(self, crop):
        self.detect_calls += 1
        return self._detect_fn(crop)


def _make_1280x720_bgr_with_bands(band_ys: list[tuple[int, int]], x_range: tuple[int, int] = (260, 760)):
    if np is not None:
        img = np.zeros((720, 1280, 3), dtype=np.uint8)
        for y1, y2 in band_ys:
            img[y1:y2, x_range[0]:x_range[1], :] = 220
        return img
    black_row = [(0, 0, 0)] * 1280
    bright_row = (
        [(0, 0, 0)] * x_range[0]
        + [(220, 220, 220)] * (x_range[1] - x_range[0])
        + [(0, 0, 0)] * (1280 - x_range[1])
    )
    rows = [black_row for _ in range(720)]
    for y1, y2 in band_ys:
        for y in range(y1, y2):
            rows[y] = list(bright_row)
    return rows


def _make_reforge_target() -> dict:
    return {
        "id": "rf-fast-1",
        "hunt": "wyvern",
        "fallback_hunt": "manifest",
        "set": "SpeedSet",
        "set_zh": "速度套",
        "gear": "Weapon",
        "gear_zh": "武器",
        "main": "Attack",
        "main_value": 500,
        "es_before": 88.0,
        "reforged_es": 97.0,
        "spd_before": 14,
        "reforged_spd": 17,
        "must_tokens": ["攻击力", "500", "速度", "14", "17", "暴击率", "12%", "攻击力", "8%", "暴击伤害", "7%"],
        "substats": [
            {"type": "Speed", "value": 14},
            {"type": "CriticalHitChancePercent", "value": 12},
            {"type": "AttackPercent", "value": 8},
            {"type": "CriticalHitDamagePercent", "value": 7},
        ],
    }


_FULL_PREVIEW_TEXT = (
    "道具等级 85 -> 90 | 装备分数 88 -> 97 | 攻击力 500 525 | "
    "速度 14 -> 17 | 暴击率 12% 14% | 攻击力 8% 9% | 暴击伤害 7% 8%"
)
_FULL_POPUP_TEXT = (
    f"只能重铸1次 | 古龙心脏 200 | {_FULL_PREVIEW_TEXT}"
)


class TestFastDriverCore(unittest.TestCase):
    def test_persistent_adb_shell_framing_and_auto_reconnect(self) -> None:
        procs = [
            _FakePopenProc(fail_on_write=True),
            _FakePopenProc(payload="tap_ok"),
        ]
        spawned: list[list[str]] = []
        sleeps: list[float] = []

        def _fake_popen(cmd, **_kw):
            spawned.append(list(cmd))
            return procs.pop(0)

        with fd.PersistentAdbShell(
            "adb",
            "127.0.0.1:16384",
            popen_fn=_fake_popen,
            sleep_fn=sleeps.append,
        ) as sh:
            out = sh.exec("input tap 100 200")
            self.assertEqual(out, "tap_ok")
            self.assertEqual(sh.reconnect_count, 1)
            self.assertEqual(len(spawned), 2)
            self.assertEqual(spawned[0], ["adb", "-s", "127.0.0.1:16384", "shell"])

            sh.tap((300, 400), wait_s=0.05)
            sh.swipe((10, 20), (30, 40), duration_ms=50, wait_s=0.1)
            self.assertEqual(len(spawned), 2)
            self.assertEqual(sleeps, [0.05, 0.1])
            sent = sh._proc.stdin.commands
            self.assertIn("input tap 300 400; echo __E7DONE__\n", sent)
            self.assertIn("input swipe 10 20 30 40 100; echo __E7DONE__\n", sent)

        # EOF 断开时也自动重连 1 次并成功
        procs_eof = [_FakePopenProc(eof_once=True), _FakePopenProc(payload="recovered")]
        sh2 = fd.PersistentAdbShell("adb", "127.0.0.1:16384", popen_fn=lambda *_a, **_k: procs_eof.pop(0))
        self.assertEqual(sh2.exec("echo hi"), "recovered")
        self.assertEqual(sh2.reconnect_count, 1)
        sh2.close()

    def test_nemu_ipc_rgba_flip_and_smooth_degradation_to_adb(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dll_dir = os.path.join(td, "MuMu")
            dll_path = os.path.join(dll_dir, "nx_main", "sdk", "external_renderer_ipc.dll")
            os.makedirs(os.path.dirname(dll_path), exist_ok=True)
            with open(dll_path, "wb") as fh:
                fh.write(b"MZ")

            # 动态探测：adb 路径向上探测 MuMu 目录
            fake_adb = os.path.join(dll_dir, "nx_main", "adb.exe")
            self.assertEqual(fd.resolve_nemu_folder("", fake_adb), dll_dir)

            # 1) OpenGL bottom-up RGBA -> 正向 BGR（验证垂直翻转与 R/B 通道交换，兼容 NumPy 与纯标准库）
            # 2x2: bottom row (y=0 in bottom-up) = red (255,0,0,255); top row (y=1 in bottom-up) = blue (0,0,255,255)
            raw = bytes([255, 0, 0, 255] * 2 + [0, 0, 255, 255] * 2)
            bgr = fd.rgba_bottom_up_to_bgr(2, 2, raw)
            self.assertEqual(fd.frame_size(bgr), (2, 2))
            if np is not None:
                self.assertEqual(tuple(int(v) for v in bgr[0, 0]), (255, 0, 0))
                self.assertEqual(tuple(int(v) for v in bgr[1, 0]), (0, 0, 255))
            else:
                self.assertEqual(bgr[0][0], (255, 0, 0))
                self.assertEqual(bgr[1][0], (0, 0, 255))

            # 2) nemu_ipc 抛异常 -> auto 平滑降级 adb_stream -> 零磁盘 PNG 返回 BGR
            png_path = os.path.join(td, "sample.png")
            be.write_gray_png(png_path, [[40] * 16 for _ in range(12)])
            with open(png_path, "rb") as fh:
                valid_png = fh.read()

            nemu_calls = 0

            def _failing_nemu(**_kw):
                nonlocal nemu_calls
                nemu_calls += 1
                raise RuntimeError("nemu ipc crashed")

            ok_stream = subprocess.CompletedProcess(["adb"], 0, stdout=valid_png, stderr=b"")
            cap = fd.FastScreenCapture(
                adb="adb",
                serial="127.0.0.1:16384",
                nemu_folder=dll_dir,
                out_dir=td,
                get_nemu_fn=_failing_nemu,
                run_subproc_fn=lambda *_a, **_kw: ok_stream,
            )
            frame1 = cap.snap()
            self.assertEqual(cap.last_backend, "adb_stream")
            self.assertEqual(nemu_calls, 1)
            if np is not None and fd.cv2 is not None:
                self.assertIsNotNone(frame1)
                self.assertEqual(frame1.shape[:2], (12, 16))
            # 第二帧跳过已失败的 nemu_ipc
            cap.snap()
            self.assertEqual(nemu_calls, 1)

            # 3) adb_stream 也失败 -> 平滑降级 adb_pull
            bad_stream = subprocess.CompletedProcess(["adb"], 1, stdout=b"", stderr=b"fail")
            adb_cmds: list[tuple[str, ...]] = []

            def _fake_pull(_adb, _ser, *cmd_args):
                adb_cmds.append(cmd_args)
                if cmd_args and cmd_args[0] == "pull":
                    with open(cmd_args[2], "wb") as out_fh:
                        out_fh.write(valid_png)
                return ""

            with mock.patch.dict(
                os.environ,
                {"E7_NEMU_FOLDER": "", "E7_ADB_PATH": "", "E7_AES_CONFIG_JSON": ""},
                clear=False,
            ), mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), mock.patch.object(
                fd, "_probe_standard_drive_nemu", return_value=[]
            ):
                cap2 = fd.FastScreenCapture(
                    adb="adb",
                    serial="127.0.0.1:16384",
                    nemu_folder="",
                    out_dir=td,
                    run_subproc_fn=lambda *_a, **_kw: bad_stream,
                    run_adb_fn=_fake_pull,
                )
                frame_pull = cap2.snap()
                self.assertEqual(cap2.last_backend, "adb_pull")
                self.assertEqual(len(adb_cmds), 3)
                if np is not None and fd.cv2 is not None:
                    self.assertIsNotNone(frame_pull)

                # 4) 显式 backend=nemu_ipc 且缺失 DLL -> Fail-Closed 抛异常
                cap_strict = fd.FastScreenCapture(
                    adb="adb",
                    serial="127.0.0.1:16384",
                    nemu_folder="",
                    backend="nemu_ipc",
                    out_dir=td,
                )
                with self.assertRaises(RuntimeError):
                    cap_strict.snap()

    def test_find_bright_bands_ocr_tiers_wait_until_and_gold_pixels(self) -> None:
        # 1) find_bright_bands 兼容 NumPy 与纯 Python 2D 列表
        py_img = [[(10, 10, 10)] * 120 for _ in range(100)]
        for y in range(20, 32):
            for x in range(15, 60):
                py_img[y][x] = (200, 200, 200)
        for y in range(55, 68):
            for x in range(15, 60):
                py_img[y][x] = (210, 210, 210)
        # 短噪点（高 3px < min_height=8）应被过滤
        for y in range(80, 83):
            for x in range(15, 60):
                py_img[y][x] = (220, 220, 220)

        bands_py = fd.find_bright_bands(py_img, 10, 10, 100, 95)
        self.assertEqual(len(bands_py), 2)
        self.assertLessEqual(bands_py[0][0], 20)
        self.assertGreaterEqual(bands_py[0][1], 32)
        if np is not None:
            np_img = np.asarray(py_img, dtype=np.uint8)
            bands_np = fd.find_bright_bands(np_img, 10, 10, 100, 95)
            self.assertEqual(bands_np, bands_py)

        # 2) FastOcrEngine 分级调用与降级
        box_a = SimpleNamespace(box=[[10, 30], [50, 30]], ocr_text="第二行")
        box_b = SimpleNamespace(box=[[10, 5], [50, 5]], ocr_text="第一行")
        ts = _FakeOcrBackend(
            single_fn=lambda _c: ("123,456", 0.99),
            lines_fn=lambda crops: [(f"行{i}", 0.98) for i in range(len(crops))],
            detect_fn=lambda _c: [box_a, box_b],
        )
        ocr = fd.FastOcrEngine(text_system=ts)
        self.assertEqual(ocr.ocr_line(py_img, (10, 10, 80, 40)), "123,456")
        self.assertEqual(ts.single_calls, 1)
        bands_o, texts_o = ocr.ocr_bands_lines(py_img, (10, 10, 100, 95))
        self.assertEqual(len(bands_o), 2)
        self.assertEqual(texts_o, ["行0", "行1"])
        self.assertEqual(ts.lines_calls, 1)
        self.assertEqual(ocr.ocr_full(py_img, (10, 10, 100, 95)), "第一行 | 第二行")
        self.assertEqual(ts.detect_calls, 1)

        # 后端无 ocr_lines 时自动降级逐行 ocr_single_line
        class _SingleOnlyTs:
            def __init__(self) -> None:
                self.n = 0

            def ocr_single_line(self, _crop):
                self.n += 1
                return (f"s{self.n}", 0.95)

        ts_single = _SingleOnlyTs()
        ocr_s = fd.FastOcrEngine(text_system=ts_single)
        self.assertEqual(ocr_s.ocr_lines(["a", "b", "c"]), ["s1", "s2", "s3"])

        # 3) wait_until 轻量轮询
        polls = [0]

        def _on_poll() -> None:
            polls[0] += 1

        self.assertTrue(
            fd.wait_until(
                lambda: polls[0] >= 3,
                timeout=1.0,
                interval=0.0,
                on_poll=_on_poll,
                max_polls=5,
            )
        )
        self.assertEqual(polls[0], 3)
        self.assertFalse(fd.wait_until(lambda: False, timeout=0.0, interval=0.0, max_polls=3))

        # 4) has_gold_coin_pixels 视觉金币守卫
        gold_crop = [[(30, 175, 235) for _ in range(10)] for _ in range(6)]
        clean_crop = [[(120, 120, 120) for _ in range(10)] for _ in range(6)]
        self.assertTrue(fd.has_gold_coin_pixels(gold_crop))
        self.assertFalse(fd.has_gold_coin_pixels(clean_crop))
        if np is not None:
            self.assertTrue(fd.has_gold_coin_pixels(np.asarray(gold_crop, dtype=np.uint8)))
            self.assertFalse(fd.has_gold_coin_pixels(np.asarray(clean_crop, dtype=np.uint8)))

    def test_discover_adb_and_nemu_aes_config_nx_device_and_priority(self) -> None:
        clean_env = {
            "E7_ADB_PATH": "",
            "E7_NEMU_FOLDER": "",
            "E7_ADB_SERIAL": "",
            "E7_AES_CONFIG_JSON": "",
        }
        with tempfile.TemporaryDirectory() as td:
            mumu_root = os.path.join(td, "MuMuPlayer-12.0")
            dll_path = os.path.join(mumu_root, "nx_main", "sdk", "external_renderer_ipc.dll")
            nx_adb = os.path.join(mumu_root, "nx_device", "12.0", "shell", "adb.exe")
            exe_path = os.path.join(mumu_root, "nx_main", "MuMuNxMain.exe")
            for p in (dll_path, nx_adb, exe_path):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(b"MZ")

            aes_cfg = os.path.join(td, "e7_global.json")
            with open(aes_cfg, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "Alas": {
                            "Emulator": {"Serial": "127.0.0.1:16384"},
                            "EmulatorInfo": {"path": exe_path},
                        }
                    },
                    fh,
                )

            with mock.patch.dict(os.environ, {**clean_env, "E7_AES_CONFIG_JSON": aes_cfg}, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                # 1) E7_AES_CONFIG_JSON 解析 Serial + 反推 MuMu 根目录与 nx_device/*/shell/adb.exe
                disc = fd.discover_adb_and_nemu()
                self.assertEqual(disc["serial"], "127.0.0.1:16384")
                self.assertEqual(disc["nemu_folder"], mumu_root)
                self.assertEqual(disc["nemu_dll"], dll_path)
                self.assertEqual(disc["adb_path"], nx_adb)
                self.assertEqual(disc["sources"]["adb_path"], "aes_config")
                self.assertEqual(disc["sources"]["nemu_folder"], "aes_config")
                self.assertEqual(disc["sources"]["serial"], "aes_config")

                # FastScreenCapture 与 resolve_* 同步接入
                self.assertEqual(fd.resolve_adb_path(), nx_adb)
                self.assertEqual(fd.resolve_nemu_folder(), mumu_root)
                cap = fd.FastScreenCapture(out_dir=td)
                self.assertEqual(cap.adb, nx_adb)
                self.assertEqual(cap.nemu_folder, mumu_root)
                self.assertEqual(cap.serial, "127.0.0.1:16384")

                # 2) 显式入参 > 环境变量 > AES JSON
                disc_exp = fd.discover_adb_and_nemu(
                    adb_path="custom_adb",
                    nemu_folder=td,
                    serial="127.0.0.1:5555",
                )
                self.assertEqual(disc_exp["adb_path"], "custom_adb")
                self.assertEqual(disc_exp["nemu_folder"], td)
                self.assertEqual(disc_exp["serial"], "127.0.0.1:5555")
                self.assertEqual(disc_exp["sources"]["adb_path"], "explicit")
                self.assertEqual(disc_exp["sources"]["nemu_folder"], "explicit")
                self.assertEqual(disc_exp["sources"]["serial"], "explicit")

            # 3) 4 层深度 nx_device/12.0/shell/adb.exe 向上反推 MuMu 根目录
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                self.assertEqual(fd.resolve_nemu_folder("", nx_adb), mumu_root)

            # 4) shell/adb.exe 传统结构 + Serial="auto" 不误当真实序列号
            legacy_root = os.path.join(td, "Netease", "MuMuPlayerGlobal-12.0")
            legacy_dll = os.path.join(legacy_root, "shell", "sdk", "external_renderer_ipc.dll")
            legacy_adb = os.path.join(legacy_root, "shell", "adb.exe")
            for p in (legacy_dll, legacy_adb):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(b"MZ")
            aes_auto = os.path.join(td, "e7_auto.json")
            with open(aes_auto, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "Alas": {
                            "Emulator": {"Serial": "auto"},
                            "EmulatorInfo": {"path": legacy_root},
                        }
                    },
                    fh,
                )
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                disc_leg = fd.discover_adb_and_nemu(aes_config_json=aes_auto)
                self.assertEqual(disc_leg["serial"], "")
                self.assertEqual(disc_leg["nemu_folder"], legacy_root)
                self.assertEqual(disc_leg["adb_path"], legacy_adb)

            # 5) 通用相对盘符标准子目录动态探测
            std_hits = fd._probe_standard_drive_nemu(drive_roots=[td])
            self.assertIn(mumu_root, std_hits)
            self.assertIn(legacy_root, std_hits)

    def test_discover_adb_and_nemu_path_winreg_and_missing_fallback(self) -> None:
        clean_env = {
            "E7_ADB_PATH": "",
            "E7_NEMU_FOLDER": "",
            "E7_ADB_SERIAL": "",
            "E7_AES_CONFIG_JSON": "",
        }
        with tempfile.TemporaryDirectory() as td:
            # 1) 全缺失（含损坏 JSON 路径）-> 安全回退 adb="adb", nemu_folder="", serial=""
            bad_json = os.path.join(td, "corrupt.json")
            with open(bad_json, "w", encoding="utf-8") as fh:
                fh.write("{not valid json")
            with mock.patch.dict(os.environ, {**clean_env, "E7_AES_CONFIG_JSON": bad_json}, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                disc_empty = fd.discover_adb_and_nemu()
                self.assertEqual(disc_empty["adb_path"], "adb")
                self.assertEqual(disc_empty["nemu_folder"], "")
                self.assertEqual(disc_empty["nemu_dll"], "")
                self.assertEqual(disc_empty["serial"], "")
                self.assertEqual(disc_empty["sources"]["adb_path"], "fallback")
                self.assertEqual(disc_empty["sources"]["nemu_folder"], "none")

            # 2) PATH 中的 adb 优先于 winreg / standard_dir，并可反推 MuMu 目录
            mumu_reg = os.path.join(td, "RegMuMu")
            reg_dll = os.path.join(mumu_reg, "shell", "sdk", "external_renderer_ipc.dll")
            reg_adb = os.path.join(mumu_reg, "shell", "adb.exe")
            for p in (reg_dll, reg_adb):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(b"MZ")
            path_adb = os.path.join(td, "android_sdk", "adb.exe")
            os.makedirs(os.path.dirname(path_adb), exist_ok=True)
            with open(path_adb, "wb") as fh:
                fh.write(b"MZ")

            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=path_adb), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[mumu_reg]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                disc_mix = fd.discover_adb_and_nemu()
                self.assertEqual(disc_mix["adb_path"], path_adb)
                self.assertEqual(disc_mix["sources"]["adb_path"], "path")
                self.assertEqual(disc_mix["nemu_folder"], mumu_reg)
                self.assertEqual(disc_mix["sources"]["nemu_folder"], "winreg")

            # 3) PATH 无 adb 时，由 winreg 同时补齐 nemu_folder 与 adb_path
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[mumu_reg]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                disc_reg = fd.discover_adb_and_nemu()
                self.assertEqual(disc_reg["adb_path"], reg_adb)
                self.assertEqual(disc_reg["nemu_folder"], mumu_reg)
                self.assertEqual(disc_reg["sources"]["adb_path"], "winreg")
                self.assertEqual(disc_reg["sources"]["nemu_folder"], "winreg")

    def test_suppress_c_stdout_real_fd_restore_exception_and_fallback(self) -> None:
        # 1) 真实子进程管道验证：C 层 / OS fd 1 输出被完全吞掉，恢复后 JSON 管道零污染且异常安全
        probe_script = "\n".join(
            [
                "import ctypes, os, sys",
                f"sys.path.insert(0, {SCRIPT_DIR!r})",
                "import e7_fast_driver as fd",
                "print('BEFORE_SUPPRESS')",
                "with fd._suppress_c_stdout():",
                "    os.write(1, b'product: MuMuPlayer-15.0-0\\n')",
                "    os.write(1, b'nemu_connect instance_name: MuMuPlayer-15.0-0\\n')",
                "    if sys.platform == 'win32':",
                "        try:",
                "            ctypes.CDLL('msvcrt').puts(b'connect not same day')",
                "        except Exception:",
                "            pass",
                "print('{\"ok\": true}')",
                "try:",
                "    with fd._suppress_c_stdout():",
                "        os.write(1, b'NOISE_BEFORE_EXC\\n')",
                "        raise RuntimeError('boom')",
                "except RuntimeError as exc:",
                "    print(f'CAUGHT:{exc}')",
            ]
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("MuMuPlayer-15.0-0", proc.stdout)
        self.assertNotIn("nemu_connect", proc.stdout)
        self.assertNotIn("connect not same day", proc.stdout)
        self.assertNotIn("NOISE_BEFORE_EXC", proc.stdout)
        self.assertEqual(proc.stdout.splitlines(), ["BEFORE_SUPPRESS", '{"ok": true}', "CAUGHT:boom"])

        # 2) 无有效标准 fd 1（如 pythonw / 关闭 fd 1）时安全降级跳过，不崩溃且正常传播内部异常
        ran: list[str] = []
        with mock.patch.object(fd.os, "dup", side_effect=OSError("bad fd")):
            with fd._suppress_c_stdout():
                ran.append("ok")
        self.assertEqual(ran, ["ok"])

        with mock.patch.object(fd.os, "dup", side_effect=ValueError("invalid fd")):
            with self.assertRaises(KeyError):
                with fd._suppress_c_stdout():
                    raise KeyError("inner")

        # 3) dup 成功但 dup2 失败时自动释放临时 fd，零句柄泄漏
        closed_fds: list[int] = []
        with mock.patch.object(fd.os, "dup", return_value=101), \
             mock.patch.object(fd.os, "open", return_value=102), \
             mock.patch.object(fd.os, "dup2", side_effect=OSError("dup2 failed")), \
             mock.patch.object(fd.os, "close", side_effect=closed_fds.append):
            with fd._suppress_c_stdout():
                ran.append("dup2_fallback")
        self.assertIn("dup2_fallback", ran)
        self.assertEqual(sorted(closed_fds), [101, 102])

        # 4) NemuIpcCapture 的 CDLL/connect/capture/disconnect 全链路包裹 _suppress_c_stdout
        with tempfile.TemporaryDirectory() as td:
            dll_dir = os.path.join(td, "MuMu")
            dll_path = os.path.join(dll_dir, "nx_main", "sdk", "external_renderer_ipc.dll")
            os.makedirs(os.path.dirname(dll_path), exist_ok=True)
            with open(dll_path, "wb") as fh:
                fh.write(b"MZ")

            nemu_probe = "\n".join(
                [
                    "import ctypes, json, os, sys",
                    "from unittest import mock",
                    f"sys.path.insert(0, {SCRIPT_DIR!r})",
                    "import e7_fast_driver as fd",
                    "class _NoisyFn:",
                    "    def __init__(self, fn):",
                    "        self._fn = fn",
                    "        self.argtypes = None",
                    "        self.restype = None",
                    "    def __call__(self, *args):",
                    "        return self._fn(*args)",
                    "class _NoisyDll:",
                    "    def __init__(self):",
                    "        self.nemu_connect = _NoisyFn(self._connect)",
                    "        self.nemu_capture_display = _NoisyFn(self._capture)",
                    "        self.nemu_disconnect = _NoisyFn(self._disconnect)",
                    "    def _connect(self, folder, inst):",
                    "        os.write(1, b'nemu_connect noisy stdout\\n')",
                    "        return 7",
                    "    def _capture(self, cid, did, size, w_ptr, h_ptr, buf):",
                    "        os.write(1, b'nemu_capture noisy stdout\\n')",
                    "        w_ptr._obj.value = 2",
                    "        h_ptr._obj.value = 2",
                    "        if buf is not None:",
                    "            for i in range(len(buf)):",
                    "                buf[i] = 255 if i % 4 == 3 else 12",
                    "        return 0",
                    "    def _disconnect(self, cid):",
                    "        os.write(1, b'nemu_disconnect noisy stdout\\n')",
                    "        return 0",
                    "with mock.patch.object(fd.ctypes, 'CDLL', return_value=_NoisyDll()):",
                    f"    with fd.NemuIpcCapture(nemu_folder={dll_dir!r}, instance_id=0) as cap:",
                    "        w, h, raw = cap.capture_rgba()",
                    "print(json.dumps({'w': w, 'h': h, 'nbytes': len(raw)}))",
                ]
            )
            proc2 = subprocess.run(
                [sys.executable, "-c", nemu_probe],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            self.assertNotIn("noisy stdout", proc2.stdout)
            payload = json.loads(proc2.stdout.strip())
            self.assertEqual(payload, {"w": 2, "h": 2, "nbytes": 16})

    def test_unified_driver_status_auto_discovery_and_redaction(self) -> None:
        clean_env = {
            "E7_ADB_PATH": "",
            "E7_ADB_SERIAL": "",
            "E7_NEMU_FOLDER": "",
            "E7_AES_CONFIG_JSON": "",
            "E7_AES_CTL": "",
            "E7_AES_API_URL": "",
            "AES_LOCAL_API_URL": "",
            "E7_AES_API_TOKEN": "",
            "AES_LOCAL_API_TOKEN": "",
            "E7_FRIBBELS_CTL": "",
            "E7_FRIBBELS_DIR": "",
            "E7_EXPORT_JSON": "",
        }
        with tempfile.TemporaryDirectory() as td:
            mumu_root = os.path.join(td, "Emulators", "MuMuPlayer-12.0")
            dll_path = os.path.join(mumu_root, "nx_main", "sdk", "external_renderer_ipc.dll")
            nx_adb = os.path.join(mumu_root, "nx_device", "12.0", "shell", "adb.exe")
            for p in (dll_path, nx_adb):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(b"MZ")

            # 1) 零环境变量下经 winreg 自动发现 MuMu 与 adb.exe，并脱敏宿主机目录
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(ud.shutil, "which", return_value=None), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[mumu_root]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]), \
                 mock.patch.object(ud.os.path, "expanduser", return_value=td):
                rep = ud.collect_driver_status()
                adb = rep["components"]["adb"]
                self.assertTrue(adb["adb_ready"])
                self.assertEqual(adb["adb_source"], "winreg")
                self.assertTrue(adb["nemu_configured"])
                self.assertTrue(adb["nemu_ready"])
                self.assertEqual(adb["nemu_source"], "winreg")
                self.assertTrue(adb["ready"])
                self.assertEqual(adb["adb_path"], "~/Emulators/MuMuPlayer-12.0/nx_device/12.0/shell/adb.exe")
                self.assertEqual(adb["nemu_folder"], "~/Emulators/MuMuPlayer-12.0")
                self.assertEqual(adb["nemu_dll"], "~/Emulators/MuMuPlayer-12.0/nx_main/sdk/external_renderer_ipc.dll")
                dumped = json.dumps(rep, ensure_ascii=False)
                self.assertNotIn(td, dumped)

                buf = io.StringIO()
                with mock.patch.object(sys, "stdout", buf):
                    rc = ud.run_driver_status(SimpleNamespace(rules="", probe_live=False, json_out=False))
                self.assertEqual(rc, 0)
                self.assertIn("[OK] ADB/nemu_ipc : adb=True | serial=False | nemu=True", buf.getvalue())

            # 2) 全缺失时保持 adb=False | nemu=False 且不泄露回退占位路径
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(ud.shutil, "which", return_value=None), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]):
                rep_empty = ud.collect_driver_status()
                adb_e = rep_empty["components"]["adb"]
                self.assertFalse(adb_e["adb_ready"])
                self.assertEqual(adb_e["adb_path"], "")
                self.assertEqual(adb_e["adb_source"], "fallback")
                self.assertFalse(adb_e["nemu_configured"])
                self.assertFalse(adb_e["nemu_ready"])
                self.assertFalse(adb_e["ready"])

            # 3) 非本机序列号与 API Token 脱敏 + 空目录 E7_NEMU_FOLDER 报 nemu_ready=False
            empty_dir = os.path.join(td, "empty_nemu")
            os.makedirs(empty_dir, exist_ok=True)
            secret_tok = "tok_never_leak_driver_status_777"
            with mock.patch.dict(
                os.environ,
                {
                    **clean_env,
                    "E7_NEMU_FOLDER": empty_dir,
                    "E7_ADB_SERIAL": "USB-SERIAL-998877",
                    "E7_AES_API_TOKEN": secret_tok,
                },
                clear=False,
            ), mock.patch.object(ud.shutil, "which", return_value=None), \
                 mock.patch.object(fd.shutil, "which", return_value=None), \
                 mock.patch.object(fd, "_probe_windows_registry_nemu", return_value=[]), \
                 mock.patch.object(fd, "_probe_standard_drive_nemu", return_value=[]), \
                 mock.patch.object(ud.os.path, "expanduser", return_value=td):
                rep_sec = ud.collect_driver_status()
                adb_s = rep_sec["components"]["adb"]
                self.assertTrue(adb_s["nemu_configured"])
                self.assertFalse(adb_s["nemu_ready"])
                self.assertEqual(adb_s["serial"], "configured(redacted)")
                dumped_sec = json.dumps(rep_sec, ensure_ascii=False)
                self.assertNotIn(secret_tok, dumped_sec)
                self.assertNotIn("USB-SERIAL-998877", dumped_sec)
                self.assertNotIn(td, dumped_sec)


class TestRunnersFastDriverIntegration(unittest.TestCase):
    def test_reforge_driver_fast_ocr_and_popup_4of4_redline_never_relaxed(self) -> None:
        # 构造带 6 条亮带（覆盖 preview_roi 与 popup_roi）以及 Weapon 部位蓝光条的 1280x720 BGR 帧
        img = _make_1280x720_bgr_with_bands(
            [(200, 214), (260, 274), (320, 334), (440, 454), (490, 504), (540, 554)],
            x_range=(260, 900),
        )
        # 点亮 Weapon 部位蓝光条（x=950±20, y=172..180, BGR 通道 0 = 230）
        if np is not None:
            img[172:181, 930:971, 0] = 230
        else:
            blue_row = [(0, 0, 0)] * 930 + [(230, 0, 0)] * 41 + [(0, 0, 0)] * (1280 - 971)
            for y in range(172, 181):
                img[y] = list(blue_row)

        class _StubCap:
            last_path = ""
            last_backend = "nemu_ipc"

            def snap(self, **_kw):
                return img

        taps: list[tuple[int, int]] = []

        class _StubShell:
            def tap(self, xy, wait_s=0.08):
                taps.append(xy)

            def swipe(self, *_a, **_kw):
                return None

            def close(self):
                return None

        # 场景 A：ocr_line 命中顶栏/精髓/金币；ocr_lines 命中预览卡；弹窗首次漏读 1 条副属 -> 自动回退 ocr_full 100% 通过
        single_responses = iter(["钢铁工坊 重铸装备", "1200 / 200", "5,000,000"])
        ts_a = _FakeOcrBackend(
            single_fn=lambda _c: (next(single_responses, ""), 0.99),
            lines_fn=lambda crops: [(_FULL_PREVIEW_TEXT, 0.98)] + [("", 0.9) for _ in range(len(crops) - 1)],
            detect_fn=lambda _c: [SimpleNamespace(box=[[0, 0]], ocr_text=_FULL_POPUP_TEXT)],
        )
        drv = rf.AdbReforgeDriver(
            serial="127.0.0.1:16384",
            ocr_engine=fd.FastOcrEngine(ts_a),
            capturer=_StubCap(),
            shell=_StubShell(),
        )
        frame_tag = drv.refresh_frame()
        self.assertTrue(frame_tag.startswith("nemu_ram_"))
        self.assertEqual(drv.get_active_slot_tab(), "Weapon")
        self.assertIn("钢铁工坊", drv.read_header_text())
        self.assertEqual(drv.read_essence_text(), "1200 / 200")
        self.assertEqual(drv.read_gold_text(), "5,000,000")
        self.assertEqual(ts_a.detect_calls, 0)
        # 预览区通过亮带 ocr_lines 一次通过，不触发 ocr_full
        prev_txt = drv.read_preview_text()
        self.assertIn("85 -> 90", prev_txt)
        self.assertEqual(ts_a.detect_calls, 0)
        # 弹窗区若亮带未读出「只能重铸1次」则自动回退 ocr_full 兜底
        pop_txt = drv.read_popup_text()
        self.assertIn("只能重铸1次", pop_txt)
        self.assertEqual(ts_a.detect_calls, 1)
        drv.tap((100, 200), wait_s=0.0)
        self.assertEqual(taps, [(100, 200)])

        # 场景 B：状态机弹窗核验红线验证 —— fast 缺 1 副属时自动回退 read_popup_text_full，仍缺则必须取消并抛错
        target = _make_reforge_target()
        incomplete_popup = _FULL_POPUP_TEXT.replace("暴击伤害 7% 8%", "")

        class _PopupFallbackDriver:
            def __init__(self, fast_popup: str, full_popup: str) -> None:
                self.fast_popup = fast_popup
                self.full_popup = full_popup
                self.full_calls = 0
                self.taps: list[tuple[tuple[int, int], str]] = []
                self.gold_seq = [5000000, 4650000]
                self.ess_seq = ["1200/200", "1000/200"]
                self.after_confirm = False

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "nemu_ram_0001"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy == rf.REFORGE_COORDS["confirm_btn"]:
                    self.after_confirm = True

            def swipe(self, *_a, **_kw) -> None:
                return None

            def read_header_text(self) -> str:
                return "钢铁工坊 重铸装备"

            def read_preview_text(self) -> str:
                return _FULL_PREVIEW_TEXT

            def read_essence_text(self) -> str:
                return self.ess_seq[1] if self.after_confirm else self.ess_seq[0]

            def read_gold_text(self) -> str:
                return str(self.gold_seq[1] if self.after_confirm else self.gold_seq[0])

            def read_popup_text(self) -> str:
                return "完成重铸" if self.after_confirm else self.fast_popup

            def read_popup_text_full(self) -> str:
                self.full_calls += 1
                return self.full_popup

            def get_active_slot_tab(self) -> str:
                return "Weapon"

        # B1: fast 漏 1 条副属，但 full 完整 -> 经 full 兜底通过
        drv_ok = _PopupFallbackDriver(incomplete_popup, _FULL_POPUP_TEXT)
        rep_ok = rf.ReforgeStateMachine([target], drv_ok, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep_ok["executed_count"], 1)
        self.assertEqual(drv_ok.full_calls, 1)

        # B2: fast 与 full 均缺 1 条副属（仅 3/4）-> 绝不放宽，点取消并抛 CONFIRM_POPUP_MISMATCH
        drv_bad = _PopupFallbackDriver(incomplete_popup, incomplete_popup)
        with self.assertRaises(rf.ReforgeSafetyError) as ctx_bad:
            rf.ReforgeStateMachine([target], drv_bad, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_bad.exception.code, "CONFIRM_POPUP_MISMATCH")
        self.assertIn(rf.REFORGE_COORDS["cancel_btn"], [xy for xy, _ in drv_bad.taps])
        self.assertNotIn(rf.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_bad.taps])

        # B3: 弹窗出现禁词「天空石」 -> 必须取消拦截
        drv_forbid = _PopupFallbackDriver(f"{_FULL_POPUP_TEXT} 天空石", f"{_FULL_POPUP_TEXT} 天空石")
        with self.assertRaises(rf.ReforgeSafetyError) as ctx_fb:
            rf.ReforgeStateMachine([target], drv_forbid, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_fb.exception.code, "CONFIRM_POPUP_MISMATCH")
        self.assertNotIn(rf.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_forbid.taps])

    def test_adb_cleaner_batch_enhancer_and_equip_runner_use_fast_driver(self) -> None:
        # 1) equip_runner 公共符号复用自 e7_fast_driver
        self.assertIs(er.PersistentAdbShell, fd.PersistentAdbShell)
        self.assertIs(er.FastOcrAdapter, fd.FastOcrEngine)
        self.assertIs(er.has_gold_coin_pixels, fd.has_gold_coin_pixels)
        self.assertIs(er._resolve_nemu_folder, fd.resolve_nemu_folder)
        self.assertIs(ac.NemuIpcCapture, fd.NemuIpcCapture)
        self.assertIs(ac.resolve_nemu_dll, fd.resolve_nemu_dll)

        # 2) adb_cleaner._tap 走共享 PersistentAdbShell
        tapped: list[tuple[tuple[int, int], float]] = []

        class _StubSharedShell:
            def tap(self, xy, wait_s=0.6):
                tapped.append((xy, wait_s))

        with mock.patch.object(fd, "get_shared_adb_shell", return_value=_StubSharedShell()):
            ac._tap("adb", "127.0.0.1:16384", (640, 360), 0.1)
        self.assertEqual(tapped, [((640, 360), 0.1)])

        # 3) batch_enhancer.AdbBatchEnhanceDriver 走 FastScreenCapture + PersistentAdbShell + FastOcrEngine
        img = _make_1280x720_bgr_with_bands([])

        class _StubCap:
            last_path = ""
            last_backend = "nemu_ipc"

            def snap(self, **_kw):
                return img

        be_taps: list[tuple[int, int]] = []

        class _StubShell:
            def tap(self, xy, wait_s=0.5):
                be_taps.append(xy)

            def close(self):
                return None

        ts_be = _FakeOcrBackend(
            single_fn=lambda _c: ("8%", 0.99),
            detect_fn=lambda _c: [SimpleNamespace(box=[[0, 0]], ocr_text="+3")],
        )
        drv_be = be.AdbBatchEnhanceDriver(
            serial="127.0.0.1:16384",
            capturer=_StubCap(),
            shell=_StubShell(),
            ocr_engine=fd.FastOcrEngine(ts_be),
        )
        frame = drv_be.refresh_frame()
        self.assertTrue(frame.startswith("nemu_ram_"))
        self.assertEqual(drv_be.read_card_enhance_text(0), "+3")
        self.assertEqual(ts_be.detect_calls, 1)
        self.assertEqual(ts_be.single_calls, 0)
        drv_be.tap((106, 673), wait_s=0.0)
        self.assertEqual(be_taps, [(106, 673)])
        drv_be.close()


class TestCapturePktmonDefaultsAndCodeQuality(unittest.TestCase):
    def test_capture_pktmon_default_waits_and_force_stop_3s(self) -> None:
        self.assertEqual(cp.DEFAULT_BOOT_WAIT_S, 18)
        self.assertEqual(cp.DEFAULT_LOBBY_WAIT_S, 22)
        self.assertEqual(cp.FORCE_STOP_WAIT_S, 3)

        parser = e7_cli.build_parser()
        ns_def = parser.parse_args(["capture", "--out", "out.json"])
        self.assertEqual(ns_def.boot_wait, 18)
        self.assertEqual(ns_def.lobby_wait, 22)

        ns_ovr = parser.parse_args(["capture", "--out", "out.json", "--boot-wait", "20", "--lobby-wait", "25"])
        self.assertEqual(ns_ovr.boot_wait, 20)
        self.assertEqual(ns_ovr.lobby_wait, 25)

        sleeps: list[float] = []
        cmds: list[list[str]] = []

        def _fake_run(cmd, **_kw):
            cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        args = argparse.Namespace(
            list_nics=False,
            out="out.json",
            pcap="",
            comp_id="7",
            relaunch_adb=True,
            adb="adb",
            serial="127.0.0.1:16384",
            package="com.stove.epic7.google",
            boot_wait=18,
            lobby_wait=22,
            manual_wait=30,
            fribbels_dir="",
            api_url="",
            min_heroes=1,
            expect_lv90_ids="",
        )
        with mock.patch.object(cp.subprocess, "run", side_effect=_fake_run), \
             mock.patch.object(cp.time, "sleep", side_effect=sleeps.append), \
             mock.patch.object(cp, "decode_pcap_to_json", return_value=0):
            rc = cp.run_capture(args)
        self.assertEqual(rc, 0)
        self.assertEqual(sleeps, [3, 18, 22])
        self.assertTrue(any("force-stop" in c for c in cmds))

    def test_code_quality_and_hygiene_v170(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        for fname in (
            "e7_fast_driver.py",
            "test_fast_driver.py",
            "adb_cleaner.py",
            "capture_pktmon.py",
            "e7_cli.py",
            "dispose_runner.py",
        ):
            fpath = os.path.join(SCRIPT_DIR, fname)
            with open(fpath, "r", encoding="utf-8") as fh:
                src = fh.read()
            for lineno, line in enumerate(src.splitlines(), start=1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符 ({len(line)})")
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号拼句: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    if node.body[0].lineno == node.lineno:
                        self.fail(f"{fname}:{node.lineno} 存在单行 def: {node.name}")
            if not fname.startswith("test_"):
                self.assertIsNone(forbidden_path_re.search(src), f"{fname} 含硬编码个人路径")


class TestFastDriverV180(unittest.TestCase):
    def test_nemu_ipc_input_mumu15_mumu12_coords_hold_and_swipe(self) -> None:
        class _FakeNemuLib:
            def __init__(self, *, fail_on_down: bool = False) -> None:
                self.events: list[tuple[str, tuple[int, ...]]] = []
                self.disconnected: list[int] = []
                self.fail_on_down = fail_on_down

            def nemu_connect(self, _folder: str, _inst: int) -> int:
                return 7

            def nemu_disconnect(self, cid: int) -> int:
                self.disconnected.append(cid)
                return 0

            def nemu_input_event_touch_down(self, cid: int, disp: int, x: int, y: int) -> int:
                self.events.append(("down", (cid, disp, x, y)))
                return -1 if self.fail_on_down else 0

            def nemu_input_event_touch_up(self, cid: int, disp: int) -> int:
                self.events.append(("up", (cid, disp)))
                return 0

        # 1) MuMu 15 (nx_main) auto -> 直传横屏 (1188, 108)，按压停留 18-30ms
        lib15 = _FakeNemuLib()
        sleeps15: list[float] = []
        inp15 = fd.NemuIpcInput(
            adb="adb",
            serial="127.0.0.1:16384",
            nemu_folder="/mock/MuMu",
            dll_path="/mock/MuMu/nx_main/sdk/external_renderer_ipc.dll",
            rotate_touch="auto",
            jitter_px=0,
            lib=lib15,
            sleep_fn=sleeps15.append,
        )
        self.assertEqual(inp15.active_backend, "nemu_ipc")
        self.assertFalse(inp15.rotate_touch)
        inp15.tap((1188, 108), wait_s=0.05)
        self.assertEqual(lib15.events, [("down", (7, 0, 1188, 108)), ("up", (7, 0))])
        self.assertEqual(len(sleeps15), 2)
        self.assertGreaterEqual(sleeps15[0], 0.018)
        self.assertLessEqual(sleeps15[0], 0.030)
        self.assertEqual(sleeps15[1], 0.05)

        # 平滑多点 swipe
        lib15.events.clear()
        inp15.swipe((445, 580), (445, 220), duration_ms=160, wait_s=0.04, steps=6)
        downs = [ev for ev in lib15.events if ev[0] == "down"]
        ups = [ev for ev in lib15.events if ev[0] == "up"]
        self.assertEqual(len(downs), 7)
        self.assertEqual(len(ups), 1)
        self.assertEqual(downs[0][1][2:], (445, 580))
        self.assertEqual(downs[-1][1][2:], (445, 220))
        inp15.close()
        self.assertEqual(lib15.disconnected, [7])

        # 2) 旧版 MuMu 12 (shell/sdk，非 nx_main) auto -> 旋转 (h-y, x) = (720-108, 1188) = (612, 1188)
        lib12 = _FakeNemuLib()
        inp12 = fd.NemuIpcInput(
            adb="adb",
            serial="127.0.0.1:16384",
            nemu_folder="/mock/MuMu12",
            dll_path="/mock/MuMu12/shell/sdk/external_renderer_ipc.dll",
            rotate_touch="auto",
            jitter_px=0,
            lib=lib12,
            sleep_fn=lambda _s: None,
        )
        self.assertTrue(inp12.rotate_touch)
        inp12.tap((1188, 108), wait_s=0.0)
        self.assertEqual(lib12.events[0], ("down", (7, 0, 612, 1188)))
        inp12.close()

        # 3) 显式 rotate_touch=true/false 覆盖自动检测
        self.assertTrue(fd.resolve_nemu_rotate_touch("/mock/nx_main/sdk/external_renderer_ipc.dll", "true"))
        self.assertFalse(fd.resolve_nemu_rotate_touch("/mock/shell/sdk/external_renderer_ipc.dll", "false"))

    def test_nemu_ipc_input_seamless_adb_fallback_and_driver_preference(self) -> None:
        class _StubFallbackShell:
            def __init__(self) -> None:
                self.taps: list[tuple[tuple[int, int], float]] = []
                self.swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
                self.taps.append((xy, wait_s))

            def swipe(
                self,
                s_xy: tuple[int, int],
                e_xy: tuple[int, int],
                duration_ms: int = 300,
                wait_s: float = 0.25,
            ) -> None:
                self.swipes.append((s_xy, e_xy, duration_ms))

            def close(self) -> None:
                return None

        # 1) 缺 DLL 时初始化自动无缝回退 PersistentAdbShell
        fb1 = _StubFallbackShell()
        with mock.patch.dict(os.environ, {"E7_NEMU_FOLDER": "", "E7_TOUCH_BACKEND": "auto"}, clear=False), \
             mock.patch.object(fd, "discover_adb_and_nemu", return_value={
                 "adb_path": "adb", "nemu_folder": "", "nemu_dll": "", "serial": "127.0.0.1:16384",
                 "aes_config_json": "", "sources": {},
             }):
            inp = fd.NemuIpcInput(fallback_shell=fb1, auto_fallback=True)
        self.assertEqual(inp.active_backend, "adb_shell")
        inp.tap((100, 200), wait_s=0.04)
        self.assertEqual(fb1.taps, [((100, 200), 0.04)])

        # 2) 运行时 touch_down 报错 -> 即时降级 ADB 并补发点击，不漏点
        class _BrokenRuntimeLib:
            def nemu_connect(self, _f: str, _i: int) -> int:
                return 9

            def nemu_disconnect(self, _c: int) -> int:
                return 0

            def nemu_input_event_touch_down(self, *_a: int) -> int:
                return -2

            def nemu_input_event_touch_up(self, *_a: int) -> int:
                return 0

        fb2 = _StubFallbackShell()
        inp_rt = fd.NemuIpcInput(
            adb="adb",
            serial="127.0.0.1:16384",
            nemu_folder="/mock/MuMu",
            dll_path="/mock/MuMu/nx_main/sdk/external_renderer_ipc.dll",
            lib=_BrokenRuntimeLib(),
            fallback_shell=fb2,
            auto_fallback=True,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(inp_rt.active_backend, "nemu_ipc")
        inp_rt.tap((300, 400), wait_s=0.05)
        self.assertEqual(inp_rt.active_backend, "adb_shell")
        self.assertEqual(fb2.taps, [((300, 400), 0.05)])

        # 3) 显式 backend=nemu_ipc 且缺失 DLL -> Fail-Closed 抛出异常（完全离线 mock，绝不触碰宿主机 DLL）
        with mock.patch.dict(os.environ, {"E7_NEMU_FOLDER": ""}, clear=False), mock.patch.object(
            fd,
            "discover_adb_and_nemu",
            return_value={
                "adb_path": "adb",
                "nemu_folder": "",
                "nemu_dll": "",
                "serial": "127.0.0.1:16384",
                "aes_config_json": "",
                "sources": {},
            },
        ):
            with self.assertRaises(FileNotFoundError):
                fd.NemuIpcInput(
                    adb="adb",
                    serial="127.0.0.1:16384",
                    nemu_folder="",
                    dll_path="",
                    backend="nemu_ipc",
                    auto_fallback=True,
                )

        # 4) E7FastDriver 优先使用 NemuIpcInput，unified_driver.create_fast_driver 透传
        with mock.patch.object(fd, "discover_adb_and_nemu", return_value={
            "adb_path": "adb", "nemu_folder": "", "nemu_dll": "", "serial": "127.0.0.1:16384",
            "aes_config_json": "", "sources": {},
        }):
            drv = ud.create_fast_driver(serial="127.0.0.1:16384", touch_backend="adb_shell")
        self.assertIsInstance(drv.get_touch_input(), fd.NemuIpcInput)
        drv.close()

    def test_wait_for_frame_change_two_phase_and_quick_card_probe(self) -> None:
        # 1) 双阶段帧差等待：先等 ROI 相对 baseline 变化，再跳过动画过渡半帧等到连续稳定帧
        def _mk_frame(val: int):
            return [[(val, val, val) for _ in range(10)] for _ in range(10)]

        base = _mk_frame(20)
        # 帧序：旧帧(20) -> 动画半帧(60) -> 动画半帧(100) -> 稳定帧(150) -> 稳定帧(150)
        seq = [_mk_frame(20), _mk_frame(60), _mk_frame(100), _mk_frame(150), _mk_frame(150)]
        now = [0.0]
        sleeps: list[float] = []

        def _sleep(s: float) -> None:
            sleeps.append(s)
            now[0] += s

        changed, final_frame = fd.wait_for_frame_change(
            lambda: seq.pop(0) if seq else _mk_frame(150),
            (0, 0, 10, 10),
            base,
            timeout_s=1.2,
            poll_s=0.025,
            diff_threshold=6.0,
            min_wait_s=0.04,
            settle_threshold=1.5,
            settle_poll_s=0.03,
            settle_frames=1,
            sleep_fn=_sleep,
            clock_fn=lambda: now[0],
        )
        self.assertTrue(changed)
        # 绝不在动画半帧(60/100)提前返回，必须等到稳定帧(150)
        self.assertEqual(final_frame[0][0], (150, 150, 150))
        self.assertEqual(sleeps[0], 0.04)

        # 超时无变化返回 False
        now_t = [0.0]
        ok_to, _ = fd.wait_for_frame_change(
            lambda: _mk_frame(20),
            (0, 0, 10, 10),
            base,
            timeout_s=0.1,
            poll_s=0.03,
            diff_threshold=6.0,
            min_wait_s=0.04,
            sleep_fn=lambda s: now_t.__setitem__(0, now_t[0] + s),
            clock_fn=lambda: now_t[0],
        )
        self.assertFalse(ok_to)

        # 2) Stage-1 两段式快检：±4 容差防误漏（27.8 vs 26 放行；27.8 vs 65 快拒；空读/模糊 Fail-Safe 放行）
        target = {
            "gear": "Helmet",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "es": 27.8,
        }
        self.assertTrue(fd.quick_check_card_header_score(target, "85 传说头盔 不屈的蜘蛛英雄", "26")[0])
        ok_far, reason_far = fd.quick_check_card_header_score(target, "85 传说头盔", "65")
        self.assertFalse(ok_far)
        self.assertIn("官分不符", reason_far)
        # OCR 读不到数字时必须 Fail-Safe 放行进入 Stage-2
        self.assertTrue(fd.quick_check_card_header_score(target, "", "")[0])
        self.assertTrue(fd.quick_check_card_header_score(target, "", "???")[0])
        # 强化/品质/部位/等级明确不符时快拒
        self.assertFalse(fd.quick_check_card_header_score(target, "+9 85 传说头盔", "27")[0])
        self.assertFalse(fd.quick_check_card_header_score(target, "85 英雄头盔", "27")[0])
        self.assertFalse(fd.quick_check_card_header_score(target, "85 传说武器", "27")[0])
        self.assertFalse(fd.quick_check_card_header_score(target, "Lv.88 传说头盔", "27")[0])

        # 3) FastOcrEngine.read_card_quick_probe（默认 4 框 2x enh/lv/rank + score 与自定义 2 框）& read_card_tight
        probe_batches: list[int] = []

        def _probe_lines(crops: list[Any]) -> list[tuple[str, float]]:
            probe_batches.append(len(crops))
            if len(crops) == 4:
                return [("＋３", 0.99), ("８５", 0.99), ("传说头盔", 0.99), ("２６", 0.99)]
            return [("85 传说头盔", 0.99), ("26", 0.99)]

        ts = _FakeOcrBackend(
            single_fn=lambda _c: ("速度套装(0/4)", 0.99),
            lines_fn=_probe_lines,
            detect_fn=lambda _c: [SimpleNamespace(box=[[0, 0]], ocr_text="85 传说头盔 生命值 540")],
        )
        ocr = fd.FastOcrEngine(text_system=ts)
        img = _make_1280x720_bgr_with_bands([])
        probe_def = ocr.read_card_quick_probe(img)
        self.assertEqual(probe_def, {"header": "+3 85 传说头盔", "score": "26"})
        probe_custom = ocr.read_card_quick_probe(img, header_roi=(870, 150, 1090, 210))
        self.assertEqual(probe_custom, {"header": "85 传说头盔", "score": "26"})
        self.assertEqual(probe_batches, [4, 2])
        # 默认快检含 lv 框：+0 背景噪点不污染 header，且 Lv88 仍触发 Stage-1 等级快拒
        ts_noise = _FakeOcrBackend(
            lines_fn=lambda _crops: [("背景杂字", 0.8), ("88", 0.99), ("传说头盔", 0.99), ("26", 0.99)],
        )
        p_lv88 = fd.FastOcrEngine(text_system=ts_noise).read_card_quick_probe(img)
        self.assertEqual(p_lv88, {"header": "88 传说头盔", "score": "26"})
        self.assertFalse(fd.quick_check_card_header_score(target, p_lv88["header"], p_lv88["score"])[0])
        tight = ocr.read_card_tight(img, scale=2)
        self.assertIn("85 传说头盔", tight)
        self.assertIn("速度套装(0/4)", tight)

    def test_redteam_p1_4_anti_double_tap_nx_device_wait_strict_and_exec_isolation(self) -> None:
        # 1) P1-4a: tap 在 r1==0 (down已送达) 且 r2!=0 (up失败) 时，尽力补发 touch_up 并抛错，严禁 ADB 重发造成双击！
        class _FailUpLib:
            def __init__(self) -> None:
                self.up_calls = 0

            def nemu_connect(self, _f: str, _i: int) -> int:
                return 5

            def nemu_disconnect(self, _c: int) -> int:
                return 0

            def nemu_input_event_touch_down(self, *_a: int) -> int:
                return 0

            def nemu_input_event_touch_up(self, *_a: int) -> int:
                self.up_calls += 1
                return -1 if self.up_calls == 1 else 0

        class _CountShell:
            def __init__(self) -> None:
                self.taps: list[tuple[int, int]] = []
                self.swipes: int = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.05) -> None:
                self.taps.append(xy)

            def swipe(self, *_a: Any, **_kw: Any) -> None:
                self.swipes += 1

            def close(self) -> None:
                return None

        lib_up = _FailUpLib()
        fb_up = _CountShell()
        inp_up = fd.NemuIpcInput(
            adb="adb",
            serial="127.0.0.1:16384",
            nemu_folder="/mock/MuMu",
            dll_path="/mock/MuMu/nx_main/sdk/external_renderer_ipc.dll",
            lib=lib_up,
            fallback_shell=fb_up,
            auto_fallback=True,
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(RuntimeError):
            inp_up.tap((500, 300), wait_s=0.0)
        self.assertEqual(fb_up.taps, [], "down 已送达后严禁 ADB 重发造成双击")
        self.assertGreaterEqual(lib_up.up_calls, 2, "应尽力补发 touch_up 防粘连")
        self.assertEqual(inp_up.active_backend, "adb_shell")

        # swipe 中途 step>0 失败 -> 尽力补发 touch_up 并抛错，严禁 ADB 重发整段 swipe
        class _MidSwipeFailLib:
            def __init__(self) -> None:
                self.downs = 0
                self.ups = 0

            def nemu_connect(self, _f: str, _i: int) -> int:
                return 6

            def nemu_disconnect(self, _c: int) -> int:
                return 0

            def nemu_input_event_touch_down(self, *_a: int) -> int:
                self.downs += 1
                return 0 if self.downs <= 2 else -3

            def nemu_input_event_touch_up(self, *_a: int) -> int:
                self.ups += 1
                return 0

        lib_sw = _MidSwipeFailLib()
        fb_sw = _CountShell()
        inp_sw = fd.NemuIpcInput(
            adb="adb",
            serial="127.0.0.1:16384",
            nemu_folder="/mock/MuMu",
            dll_path="/mock/MuMu/nx_main/sdk/external_renderer_ipc.dll",
            lib=lib_sw,
            fallback_shell=fb_sw,
            auto_fallback=True,
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(RuntimeError):
            inp_sw.swipe((445, 580), (445, 220), duration_ms=160, steps=5)
        self.assertEqual(fb_sw.swipes, 0)
        self.assertEqual(lib_sw.ups, 1)

        # 2) P1-4b: resolve_nemu_rotate_touch 同时识别 nx_main 与 nx_device 为 MuMu 15 直传横屏
        self.assertFalse(fd.resolve_nemu_rotate_touch("/mock/MuMu/nx_device/12.0/shell/sdk/external_renderer_ipc.dll", "auto"))
        self.assertFalse(fd.resolve_nemu_rotate_touch("/mock/MuMu/nx_main/sdk/external_renderer_ipc.dll", "auto"))
        self.assertTrue(fd.resolve_nemu_rotate_touch("/mock/MuMu12/shell/sdk/external_renderer_ipc.dll", "auto"))

        # 3) P1-4c: wait_for_frame_change timeout_s<=0 零 sleep；空帧不计入稳定；超时未稳返回 False；混合类型 diff
        slp_zero: list[float] = []
        ok_z, fr_z = fd.wait_for_frame_change(
            lambda: [[(1, 1, 1)]],
            None,
            [[(0, 0, 0)]],
            timeout_s=0.0,
            min_wait_s=0.04,
            sleep_fn=slp_zero.append,
        )
        self.assertFalse(ok_z)
        self.assertIsNone(fr_z)
        self.assertEqual(slp_zero, [])

        # 持续抖动无法在 timeout 内稳定 -> Stage-2 超时必须返回 False
        vals = iter([50, 90, 140, 200, 250, 10, 80, 160, 230, 30])
        t_cur = [0.0]

        def _jitter_frame():
            v = next(vals, 255)
            return [[(v, 0, 0)] * 4 for _ in range(4)]

        ok_unst, _ = fd.wait_for_frame_change(
            _jitter_frame,
            (0, 0, 4, 4),
            [[(0, 0, 0)] * 4 for _ in range(4)],
            timeout_s=0.12,
            poll_s=0.02,
            min_wait_s=0.02,
            settle_poll_s=0.03,
            settle_frames=1,
            sleep_fn=lambda s: t_cur.__setitem__(0, t_cur[0] + s),
            clock_fn=lambda: t_cur[0],
        )
        self.assertFalse(ok_unst)

        if np is not None:
            a_np = np.full((4, 4, 3), 10, dtype=np.uint8)
            b_py = [[(30, 30, 30)] * 4 for _ in range(4)]
            self.assertAlmostEqual(fd.frame_mean_abs_diff(a_np, b_py), 20.0, places=3)

        # 4) P1-4d: E7FastDriver.exec() 懒创建 _shell 不得屏蔽 NemuIpcInput
        with mock.patch.object(fd, "discover_adb_and_nemu", return_value={
            "adb_path": "adb", "nemu_folder": "", "nemu_dll": "", "serial": "127.0.0.1:16384",
            "aes_config_json": "", "sources": {},
        }), mock.patch.object(fd, "PersistentAdbShell") as mock_sh_cls:
            mock_sh_cls.return_value.exec.return_value = "ok"
            drv = fd.E7FastDriver(serial="127.0.0.1:16384", touch_backend="adb_shell")
            self.assertEqual(drv.exec("echo hi"), "ok")
            self.assertIsInstance(drv.get_touch_input(), fd.NemuIpcInput)
            drv.close()

    def test_structured_right_card_nfkc_and_end_of_list_swipe(self) -> None:
        # 1) 15 框标定坐标完整性与纯 CRNN 3x enh / 2x lv+rank 微裁 NFKC 零丢字（0 次 ocr_full）
        self.assertEqual(len(fd.RIGHT_CARD_STRUCTURED_ROIS), 15)
        self.assertEqual(fd.RIGHT_CARD_STRUCTURED_ROIS["lv"], (883, 177, 916, 199))
        self.assertEqual(fd.RIGHT_CARD_STRUCTURED_ROIS["enh"], (943, 170, 965, 188))
        self.assertEqual(fd.RIGHT_CARD_STRUCTURED_ROIS["rank"], (970, 180, 1085, 208))
        self.assertEqual(fd.END_OF_LIST_GRID_ROI, (105, 135, 785, 660))
        self.assertEqual(fd.normalize_ocr_nfkc("＋７　速度７ ５％"), "+7 速度7 5%")

        ocr = fd.FastOcrEngine()
        batch_sizes: list[int] = []
        crop_shapes: list[tuple[int, int]] = []
        full_calls: list[Any] = []

        def _fake_lines(crops: list[Any]) -> list[str]:
            batch_sizes.append(len(crops))
            if np is not None:
                for c in crops[:3]:
                    if isinstance(c, np.ndarray):
                        crop_shapes.append((int(c.shape[0]), int(c.shape[1])))
            return [
                "８５",
                "＋７",
                "传说头盔",
                "生命值",
                "１４００",
                "速度",
                "７",
                "攻击力",
                "７７",
                "防御力",
                "５％",
                "暴击伤害",
                "４％",
                "４３",
                "速度套装（０／４）",
            ]

        frame = np.zeros((720, 1280, 3), dtype=np.uint8) if np is not None else [[(0, 0, 0)] * 1280 for _ in range(720)]
        with mock.patch.object(ocr, "ocr_lines", side_effect=_fake_lines), \
             mock.patch.object(ocr, "ocr_full", side_effect=lambda *a, **kw: full_calls.append((a, kw)) or ""):
            text = ocr.read_right_card_structured(frame)

        self.assertEqual(batch_sizes, [15])
        self.assertEqual(full_calls, [])
        if fd.cv2 is not None and np is not None:
            # lv(22x33)*2 -> (44,66), enh(18x22)*3 -> (54,66), rank(28x115)*2 -> (56,230)
            self.assertEqual(crop_shapes, [(44, 66), (54, 66), (56, 230)])
        self.assertIn("+7 | 85 | 传说头盔", text)
        self.assertIn("生命值 | 1400", text)
        self.assertIn("速度 | 7 | 攻击力 | 77 | 防御力 | 5% | 暴击伤害 | 4%", text)
        self.assertIn("装备分数 | 43 | 速度套装(0/4)", text)

        # +0 无徽章区噪点过滤（背景杂字 / +99 / +5% / 裸数字绝不污染 +0 校验）& 不含 enh 键兼容
        for noise_enh in ("背景噪点", "+99", "+5%", "2", "I"):
            def _fake_noise(_crops: list[Any], _n: str = noise_enh) -> list[str]:
                return [
                    "85", _n, "传说头盔", "生命值", "540",
                    "速度", "4", "攻击力", "7%", "", "", "", "", "26", "速度套",
                ]

            with mock.patch.object(ocr, "ocr_lines", side_effect=_fake_noise), \
                 mock.patch.object(ocr, "ocr_full", side_effect=AssertionError("禁止调用 ocr_full")):
                n_text = ocr.read_right_card_structured(frame)
            self.assertTrue(n_text.startswith("85 | 传说头盔"), f"噪点 {noise_enh!r} 污染了卡头: {n_text}")

        rois_no_enh = {k: v for k, v in fd.RIGHT_CARD_STRUCTURED_ROIS.items() if k != "enh"}
        no_enh_sizes: list[int] = []
        with mock.patch.object(
            ocr,
            "ocr_lines",
            side_effect=lambda crops: (
                no_enh_sizes.append(len(crops))
                or ["85", "传说头盔", "生命值", "540", "速度", "4", "", "", "", "", "", "", "26", "速度套"]
            ),
        ):
            ne_text = ocr.read_right_card_structured(frame, rois=rois_no_enh)
        self.assertEqual(no_enh_sizes, [14])
        self.assertIn("85 | 传说头盔 | 生命值 | 540", ne_text)

        # P2-3: 单侧空读不得跨行错配（仅 lbl 与 val 同时非空才成对输出）
        def _fake_partial(_crops: list[Any]) -> list[str]:
            return ["85", "", "传说头盔", "生命值", "1400", "速度", "", "", "77", "", "", "", "", "43", "速度套"]

        with mock.patch.object(ocr, "ocr_lines", side_effect=_fake_partial):
            p_text = ocr.read_right_card_structured(frame)
        self.assertNotIn("速度 | 77", p_text)
        self.assertIn("生命值 | 1400", p_text)

        # P2-2: extract_valid_enh_token 全边界 / _upscale_crop_2x 异常兜底 / read_right_card_structured 短长与 None 返回
        self.assertEqual(fd.extract_valid_enh_token("+8.5%"), "")
        self.assertEqual(fd.extract_valid_enh_token("+99 +7"), "+7")
        self.assertEqual(fd.extract_valid_enh_token("装MAX"), "MAX")
        self.assertEqual(fd.extract_valid_enh_token("MAXED"), "")
        self.assertEqual(fd.extract_valid_enh_token("最大强化"), "最大强化")
        self.assertEqual(fd.extract_valid_enh_token("＋１５"), "+15")
        self.assertEqual(fd.extract_valid_enh_token("+0"), "")

        with mock.patch.object(ocr, "ocr_lines", return_value=None):
            self.assertEqual(ocr.read_right_card_structured(frame), "")
        with mock.patch.object(ocr, "ocr_lines", return_value=["85"]):
            self.assertEqual(ocr.read_right_card_structured(frame), "85")
        with mock.patch.object(ocr, "ocr_lines", return_value=["85", "+6", "传说头盔"] + [""] * 20):
            self.assertEqual(ocr.read_right_card_structured(frame), "+6 | 85 | 传说头盔")

        # 无论宿主机是否装有 numpy/cv2，均真实执行 _upscale_crop(3x/2x/1x) 与空数组/4D/异常兜底校验
        class _FakeNpArr:
            def __init__(self, shape: tuple[int, ...]) -> None:
                self.shape = shape
                self.ndim = len(shape)
                tot = 1
                for d in shape:
                    tot *= d
                self.size = tot

        fake_np = mock.MagicMock()
        fake_np.ndarray = _FakeNpArr
        resize_args: list[tuple[int, int]] = []
        fake_cv2 = mock.MagicMock()
        fake_cv2.INTER_CUBIC = 2
        fake_cv2.resize.side_effect = lambda _c, dsize, interpolation=2: (
            resize_args.append(dsize) or _FakeNpArr((dsize[1], dsize[0], 3))
        )
        ok_arr = _FakeNpArr((18, 22, 3))
        empty_arr = _FakeNpArr((0, 0, 3))
        dim4_arr = _FakeNpArr((1, 4, 4, 3))
        with mock.patch.object(fd, "np", fake_np), mock.patch.object(fd, "cv2", fake_cv2):
            self.assertIs(fd._upscale_crop_2x(empty_arr), empty_arr)
            self.assertIs(fd._upscale_crop_2x(dim4_arr), dim4_arr)
            self.assertIs(fd._upscale_crop(ok_arr, 1), ok_arr)
            up3 = fd._upscale_crop(ok_arr, 3)
            self.assertEqual(up3.shape, (54, 66, 3))
            self.assertEqual(resize_args, [(66, 54)])
            fake_cv2.resize.side_effect = RuntimeError("cv2 resize boom")
            self.assertIs(fd._upscale_crop(ok_arr, 3), ok_arr)
        with mock.patch.object(fd, "np", fake_np), mock.patch.object(fd, "cv2", None):
            self.assertIs(fd._upscale_crop(ok_arr, 3), ok_arr)

        # 2) is_grid_swipe_at_end 触底停滑判定（空数组、小尺寸占位帧与非二维 str/bytes 均返回 False）
        self.assertFalse(fd.is_grid_swipe_at_end(None, frame))
        self.assertFalse(fd.is_grid_swipe_at_end(frame, None))
        self.assertFalse(fd.is_grid_swipe_at_end("fake_frame", "fake_frame"))
        self.assertFalse(fd.is_grid_swipe_at_end(b"bytes", b"bytes"))
        self.assertFalse(fd.is_grid_swipe_at_end([], []))
        small_py = [[(10, 10, 10)] * 16 for _ in range(16)]
        self.assertFalse(fd.is_grid_swipe_at_end(small_py, small_py))
        if np is not None:
            empty_np = np.zeros((0, 0, 3), dtype=np.uint8)
            small_np = np.zeros((16, 16, 3), dtype=np.uint8)
            self.assertFalse(fd.is_grid_swipe_at_end(empty_np, empty_np))
            self.assertFalse(fd.is_grid_swipe_at_end(small_np, small_np))
            same_fr = np.full((720, 1280, 3), 25, dtype=np.uint8)
            near_fr = np.full((720, 1280, 3), 26, dtype=np.uint8)
            diff_fr = np.full((720, 1280, 3), 50, dtype=np.uint8)
            self.assertTrue(fd.is_grid_swipe_at_end(same_fr, near_fr))
            self.assertFalse(fd.is_grid_swipe_at_end(same_fr, diff_fr))


if __name__ == "__main__":
    unittest.main()
