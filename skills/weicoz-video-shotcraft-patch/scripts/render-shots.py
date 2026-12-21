#!/usr/bin/env python3
"""只重渲改动过的镜头，再拼回整片。修复轮次不必全片重渲。

用法：render-shots.py <工程目录> --base out/video-silent-cap.mp4 --out out/video-new.mp4
        --ids s7,s8 [--props '{"captions":true,...}'] [--comp Main] [--crf 18]
        [--entry src/index.ts] [--bundle-dir build] [--parts-dir out/parts]
前提：镜头总帧数没变（改了帧数必须全片重渲）。--base 必须用同样的 props 渲出（同画幅、同帧率）。
做法：对每个 id 按 src/timing.ts 的帧区间执行 remotion render --frames=a-b，
再用 ffmpeg 把 base 里未改动的区间与新片段首尾相接，重新编码一次。
预打包复用：
- --entry 已是预打包目录（如 build）时直接复用，不重复打包；
- --entry 是源码入口且重渲多段不相邻区间（len(merged) > 1）时，先单次执行 npx remotion bundle
  到临时目录（结束后自动清理）或 --bundle-dir 指定目录，再传给各段 remotion render。
"""
import argparse
import contextlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def get_render_cmd():
    """PATH 有 vrender（全局渲染排队）就用它，否则退回直接调用 remotion。"""
    return ["vrender"] if shutil.which("vrender") else ["npx", "remotion"]


# 保留模块级常量兼容外部引用；实际调用走 get_render_cmd() 以便动态探测 PATH
RENDER_CMD = get_render_cmd()
# bundle 属轻量打包，不走 vrender（vrender 仅代理 render/still/benchmark/compositions 且含冷却排队）
BUNDLE_CMD = ["npx", "remotion"]


def frames_of(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", video], capture_output=True, text=True, check=True)
    return int(r.stdout.strip().strip(",").split(",")[0])


def validate_props(props_arg, root):
    p = Path(props_arg)
    candidate = p if p.is_absolute() else root / p
    if candidate.is_file():
        json.loads(candidate.read_text(encoding="utf-8"))
        return
    json.loads(props_arg)


def is_prebundled_entry(entry, root):
    if entry.startswith(("http://", "https://")):
        return True
    p = Path(entry)
    entry_path = p if p.is_absolute() else root / p
    return entry_path.is_dir()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ids", required=True)
    ap.add_argument("--props", default="{}")
    ap.add_argument("--comp", default="Main")
    ap.add_argument("--entry", default="src/index.ts")
    ap.add_argument("--bundle-dir", default=None)
    ap.add_argument("--crf", default="18")
    ap.add_argument("--parts-dir", default="out/parts")
    a = ap.parse_args(argv)
    root = Path(a.project).resolve()
    validate_props(a.props, root)  # 提前校验（兼容内联 JSON 与 .json 文件路径）

    ranges, s = {}, 0
    for m in re.finditer(r"id:\s*['\"](\w+)['\"].*?frames:\s*(\d+)", (root / "src/timing.ts").read_text(encoding="utf-8")):
        ranges[m.group(1)] = (s, s + int(m.group(2)) - 1)
        s += int(m.group(2))
    total = s
    want = [i.strip() for i in a.ids.split(",") if i.strip()]
    unknown = [i for i in want if i not in ranges]
    if unknown:
        print(f"错误：timing.ts 里没有镜头 {unknown}，可选：{list(ranges)}")
        return 2
    base = Path(a.base) if Path(a.base).is_absolute() else root / a.base
    nb = frames_of(str(base))
    if nb != total:
        print(f"错误：base 有 {nb} 帧，timing.ts 合计 {total} 帧。镜头帧数变了就必须全片重渲。")
        return 2

    # 合并相邻区间，按起点排序
    spans = sorted(ranges[i] for i in want)
    merged = []
    for st, en in spans:
        if merged and st <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(en, merged[-1][1]))
        else:
            merged.append((st, en))

    prebundled = is_prebundled_entry(a.entry, root)
    need_bundle = (not prebundled) and (len(merged) > 1 or a.bundle_dir is not None)
    render_cmd = get_render_cmd()

    parts = root / a.parts_dir
    parts.mkdir(parents=True, exist_ok=True)
    part_files = []
    with contextlib.ExitStack() as stack:
        render_entry = a.entry
        if need_bundle:
            if a.bundle_dir:
                bdir = Path(a.bundle_dir) if Path(a.bundle_dir).is_absolute() else root / a.bundle_dir
                bdir.parent.mkdir(parents=True, exist_ok=True)
                render_entry = str(bdir)
            else:
                render_entry = stack.enter_context(tempfile.TemporaryDirectory(prefix="render-shots-bundle-"))
            subprocess.run(
                BUNDLE_CMD + ["bundle", a.entry, f"--out-dir={render_entry}"],
                cwd=root,
                stdin=subprocess.DEVNULL,
                check=True,
            )

        for st, en in merged:
            pf = parts / f"part_{st}_{en}.mp4"
            subprocess.run(
                render_cmd + ["render", render_entry, a.comp, str(pf), "--muted", f"--crf={a.crf}", f"--frames={st}-{en}", f"--props={a.props}"],
                cwd=root,
                check=True,
            )
            if frames_of(str(pf)) != en - st + 1:
                print(f"错误：{pf} 帧数不对。")
                return 2
            part_files.append(pf)

    inputs, chains, labels, cur = ["-i", str(base)], [], [], 0
    for k, ((st, en), pf) in enumerate(zip(merged, part_files), 1):
        if st > cur:
            chains.append(f"[0:v]trim=start_frame={cur}:end_frame={st},setpts=PTS-STARTPTS[b{k}]")
            labels.append(f"[b{k}]")
        inputs += ["-i", str(pf)]
        chains.append(f"[{k}:v]setpts=PTS-STARTPTS[p{k}]")
        labels.append(f"[p{k}]")
        cur = en + 1
    if cur < total:
        chains.append(f"[0:v]trim=start_frame={cur}:end_frame={total},setpts=PTS-STARTPTS[bz]")
        labels.append("[bz]")
    chains.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[v]")
    out = Path(a.out) if Path(a.out).is_absolute() else root / a.out
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(chains), "-map", "[v]", "-c:v", "libx264", "-crf", a.crf, "-pix_fmt", "yuv420p", str(out)], check=True)
    n2 = frames_of(str(out))
    print(f"完成：重渲 {merged}，输出 {out}（{n2} 帧，应为 {total}）")
    return 0 if n2 == total else 1


if __name__ == "__main__":
    sys.exit(main())
