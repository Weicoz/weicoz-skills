#!/usr/bin/env python3
"""weicoz-epic-seven 可复现性能基准脚本（评估引擎与截屏通道对比，零硬编码路径）。"""
from __future__ import annotations
import argparse, json, os, statistics, sys, tempfile, time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import adb_cleaner as ac, gear_eval as ge


def bench_eval(json_path: str, runs: int = 7, baseline_ms: float = 369.75) -> dict:
    with open(json_path, encoding="utf-8") as f:
        items = json.load(f).get("items", [])
    prof = ge.AccountProfile.from_items(items)
    ge.evaluate_batch(items, profile=prof)
    tb, tf, ts = [], [], []
    for _ in range(runs):
        t0 = time.perf_counter(); ge.evaluate_batch(items, profile=prof, include_mod_potential=False); tf.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter(); ge.evaluate_batch(items, profile=prof, include_mod_potential=True); tb.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter(); [ge.evaluate_piece(it, profile=prof) for it in items]; ts.append((time.perf_counter() - t0) * 1000.0)
    mf, mb, ms = statistics.median(tf), statistics.median(tb), statistics.median(ts)
    return {
        "items": len(items), "stage": prof.stage, "runs": runs, "baseline_ms": baseline_ms,
        "batch_fast_median_ms": round(mf, 2), "batch_fast_us_per_item": round(mf * 1000.0 / max(1, len(items)), 2),
        "batch_fast_speedup": round(baseline_ms / mf, 2) if mf > 0 else 0.0,
        "batch_full_median_ms": round(mb, 2), "batch_full_us_per_item": round(mb * 1000.0 / max(1, len(items)), 2),
        "batch_full_speedup": round(baseline_ms / mb, 2) if mb > 0 else 0.0,
        "single_median_ms": round(ms, 2), "single_us_per_item": round(ms * 1000.0 / max(1, len(items)), 2),
        "single_speedup": round(baseline_ms / ms, 2) if ms > 0 else 0.0,
    }


def bench_capture(frames: int = 5) -> dict:
    out: dict = {}
    with tempfile.TemporaryDirectory(prefix="e7_bench_") as td:
        if ac.resolve_nemu_dll():
            times = []
            with ac.NemuIpcCapture() as cap:
                cap.capture_rgba()
                for _ in range(frames):
                    t0 = time.perf_counter(); cap.capture_rgba(); times.append((time.perf_counter() - t0) * 1000.0)
            out["nemu_ipc_rgba_median_ms"] = round(statistics.median(times), 2)
        if ser := os.environ.get("E7_ADB_SERIAL", "").strip():
            adb = os.environ.get("E7_ADB_PATH", "").strip() or "adb"
            for bk in ("adb_stream", "adb_pull"):
                times = []
                for i in range(frames):
                    t0 = time.perf_counter(); ac.capture_screen(adb, ser, os.path.join(td, f"{bk}_{i}.png"), backend=bk); times.append((time.perf_counter() - t0) * 1000.0)
                out[f"{bk}_median_ms"] = round(statistics.median(times), 2)
    return out


def main() -> int:
    ge._ensure_utf8_stdout()
    ap = argparse.ArgumentParser(description="weicoz-epic-seven 可复现性能基准测试")
    ap.add_argument("--json", default=""); ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--baseline-ms", type=float, default=369.75); ap.add_argument("--bench-capture", action="store_true"); ap.add_argument("--json-out", action="store_true")
    a = ap.parse_args()
    src = a.json or os.environ.get("E7_EXPORT_JSON", "").strip()
    if not src or not os.path.isfile(src):
        print("错误：请通过 --json <导出JSON路径> 或 E7_EXPORT_JSON 指定测试数据集。"); return 2
    rep = {"eval": bench_eval(src, runs=a.runs, baseline_ms=a.baseline_ms), **({"capture": bench_capture()} if a.bench_capture else {})}
    if a.json_out:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        ev = rep["eval"]
        print(f"=== 评估引擎基准 ({ev['items']} 件, stage={ev['stage']}, runs={ev['runs']}) ===\n  参考基线               : {ev['baseline_ms']:.2f} ms\n  evaluate_batch (fast)  : {ev['batch_fast_median_ms']:.2f} ms ({ev['batch_fast_us_per_item']:.2f} us/件) -> 加速 {ev['batch_fast_speedup']:.1f}x\n  evaluate_batch (full)  : {ev['batch_full_median_ms']:.2f} ms ({ev['batch_full_us_per_item']:.2f} us/件) -> 加速 {ev['batch_full_speedup']:.1f}x\n  evaluate_piece (loop)  : {ev['single_median_ms']:.2f} ms ({ev['single_us_per_item']:.2f} us/件) -> 加速 {ev['single_speedup']:.1f}x")
        if "capture" in rep: print(f"  截屏通道实测           : {rep['capture']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
