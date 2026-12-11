#!/usr/bin/env python3
"""weicoz-epic-seven 兼容转发桩：将旧 e7_cli.py 调用透传至 e7-ops-engine（e7ctl）。

仅使用 Python 标准库（零第三方依赖），保留原退出码与 stdio 透传。
发现顺序：E7_CTL_BIN -> PATH 中 e7ctl -> E7_OPS_ENGINE_DIR/.venv/... -> uv run --project。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Sequence

ENV_CTL_BIN = "E7_CTL_BIN"
ENV_ENGINE_DIR = "E7_OPS_ENGINE_DIR"

_INSTALL_GUIDE = """\
未找到 e7ctl 可执行文件。全部《第七史诗》自动化脚本与规则资产已迁至独立工程仓 e7-ops-engine。

发现顺序（命中即止）：
  1. 环境变量 E7_CTL_BIN（显式指向 e7ctl 可执行文件路径）
  2. 系统 PATH 中的 e7ctl（推荐通过 uv tool 安装）
  3. E7_OPS_ENGINE_DIR/.venv/Scripts/e7ctl.exe（或 .venv/bin/e7ctl）
  4. uv run --project <E7_OPS_ENGINE_DIR> e7ctl

安装与配置指引：
  # 方式 A（推荐）：全局安装 e7ctl 到 PATH
  uv tool install -e /path/to/e7-ops-engine

  # 方式 B：在 e7-ops-engine 目录同步虚拟环境并配置目录变量
  uv --directory /path/to/e7-ops-engine sync --extra all
  export E7_OPS_ENGINE_DIR="/path/to/e7-ops-engine"   # PowerShell: $env:E7_OPS_ENGINE_DIR = ...

  # 方式 C：直接指定可执行文件
  export E7_CTL_BIN="/path/to/e7ctl"                  # PowerShell: $env:E7_CTL_BIN = ...

验证就绪：
  e7ctl paths --redact --json-out
  e7ctl driver-status --json-out
"""


class E7CtlNotFoundError(FileNotFoundError):
    """无法按发现链定位 e7ctl 时抛出。"""


def _same_file(path: str) -> bool:
    try:
        return os.path.realpath(path) == os.path.realpath(__file__)
    except OSError:
        return False


def resolve_e7ctl_command(
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """按固定优先级解析 e7ctl 启动命令前缀。"""
    active_env = os.environ if env is None else env

    explicit_bin = str(active_env.get(ENV_CTL_BIN, "")).strip()
    if explicit_bin:
        candidate = Path(explicit_bin).expanduser()
        if candidate.is_file() and not _same_file(str(candidate)):
            return [str(candidate)]
        resolved = which(str(candidate))
        if resolved and not _same_file(resolved):
            return [resolved]
        raise E7CtlNotFoundError(f"环境变量 {ENV_CTL_BIN} 指向的目标不存在或不可执行：{explicit_bin}")

    in_path = which("e7ctl")
    if in_path and not _same_file(in_path):
        return [in_path]

    engine_raw = str(active_env.get(ENV_ENGINE_DIR, "")).strip()
    if engine_raw:
        engine_dir = Path(engine_raw).expanduser()
        for rel in (Path(".venv", "Scripts", "e7ctl.exe"), Path(".venv", "bin", "e7ctl")):
            venv_bin = engine_dir / rel
            if venv_bin.is_file():
                return [str(venv_bin)]
        uv_bin = which("uv")
        if engine_dir.is_dir() and uv_bin:
            return [uv_bin, "run", "--project", str(engine_dir), "e7ctl"]

    raise E7CtlNotFoundError("未能通过 E7_CTL_BIN、PATH 或 E7_OPS_ENGINE_DIR 定位 e7ctl。")


def _emit_error(detail: str, *, include_guide: bool = False) -> None:
    reconfigure = getattr(sys.stderr, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    sys.stderr.write(f"[e7_cli] {detail}\n")
    if include_guide:
        sys.stderr.write(f"\n{_INSTALL_GUIDE}")
    sys.stderr.flush()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        base_cmd = resolve_e7ctl_command()
    except E7CtlNotFoundError as exc:
        _emit_error(str(exc), include_guide=True)
        return 127

    try:
        completed = subprocess.run([*base_cmd, *args], check=False)
        return int(completed.returncode)
    except KeyboardInterrupt:
        return 130
    except PermissionError as exc:
        _emit_error(f"无权执行 e7ctl（{base_cmd[0]}）：{exc}")
        return 126
    except OSError as exc:
        _emit_error(f"启动 e7ctl 失败（{base_cmd[0]}）：{exc}", include_guide=True)
        return 127


if __name__ == "__main__":
    raise SystemExit(main())
