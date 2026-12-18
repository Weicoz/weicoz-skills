#!/usr/bin/env python3
"""weicoz-azur-promilia-homestead 薄转发桩：将 homestead.py 调用透传至 ap-ops-engine（apctl homestead）。

仅使用 Python 标准库（零第三方依赖），原样透传参数、stdio 与退出码。
发现顺序：AP_OPS_ENGINE_BIN -> PATH 中 apctl -> AP_OPS_ENGINE_DIR/.venv/... -> uv run --directory。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Sequence

ENV_ENGINE_BIN = "AP_OPS_ENGINE_BIN"
ENV_ENGINE_DIR = "AP_OPS_ENGINE_DIR"
SUBCOMMAND = "homestead"
STUB_NAME = "homestead"

_INSTALL_GUIDE = """\
未找到 apctl 可执行文件。全部《蓝色星原：旅谣》家园扫描、100x 视觉解析、配队求解与实机驱动已迁至独立工程仓 ap-ops-engine。

发现顺序（命中即止）：
  1. 环境变量 AP_OPS_ENGINE_BIN（显式指向 apctl 可执行文件路径）
  2. 系统 PATH 中的 apctl（推荐通过 uv tool 安装）
  3. AP_OPS_ENGINE_DIR/.venv/Scripts/apctl.exe（或 .venv/bin/apctl）
  4. uv run --directory <AP_OPS_ENGINE_DIR> apctl

安装与配置指引：
  # 方式 A（推荐）：全局安装 apctl 到 PATH（含视觉 OCR 后端）
  uv tool install -e "/path/to/ap-ops-engine[vision]"

  # 方式 B：在 ap-ops-engine 目录同步虚拟环境并配置目录变量
  uv --directory /path/to/ap-ops-engine sync --extra vision
  export AP_OPS_ENGINE_DIR="/path/to/ap-ops-engine"   # PowerShell: $env:AP_OPS_ENGINE_DIR = ...

  # 方式 C：直接指定可执行文件
  export AP_OPS_ENGINE_BIN="/path/to/apctl"           # PowerShell: $env:AP_OPS_ENGINE_BIN = ...

验证就绪：
  apctl paths --redact --json-out
  apctl homestead --help
"""


class ApCtlNotFoundError(FileNotFoundError):
    """无法按发现链定位 apctl 时抛出。"""


def _same_file(path: str) -> bool:
    try:
        return os.path.realpath(path) == os.path.realpath(__file__)
    except OSError:
        return False


def resolve_apctl_command(
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """按固定优先级解析 apctl 启动命令前缀。"""
    active_env = os.environ if env is None else env

    explicit_bin = str(active_env.get(ENV_ENGINE_BIN, "")).strip()
    if explicit_bin:
        candidate = Path(explicit_bin).expanduser()
        if candidate.is_file() and not _same_file(str(candidate)):
            return [str(candidate)]
        resolved = which(str(candidate))
        if resolved and not _same_file(resolved):
            return [resolved]
        raise ApCtlNotFoundError(f"环境变量 {ENV_ENGINE_BIN} 指向的目标不存在或不可执行：{explicit_bin}")

    in_path = which("apctl")
    if in_path and not _same_file(in_path):
        return [in_path]

    engine_raw = str(active_env.get(ENV_ENGINE_DIR, "")).strip()
    if engine_raw:
        engine_dir = Path(engine_raw).expanduser()
        for rel in (Path(".venv", "Scripts", "apctl.exe"), Path(".venv", "bin", "apctl")):
            venv_bin = engine_dir / rel
            if venv_bin.is_file() and not _same_file(str(venv_bin)):
                return [str(venv_bin)]
        if not engine_dir.is_dir():
            raise ApCtlNotFoundError(f"环境变量 {ENV_ENGINE_DIR} 指向的目录不存在：{engine_raw}")
        uv_bin = which("uv")
        if uv_bin:
            return [uv_bin, "run", "--directory", str(engine_dir), "apctl"]
        raise ApCtlNotFoundError(
            f"环境变量 {ENV_ENGINE_DIR} 目录内未找到 .venv 中的 apctl，且系统 PATH 未找到 uv：{engine_raw}"
        )

    raise ApCtlNotFoundError(f"未能通过 {ENV_ENGINE_BIN}、PATH 或 {ENV_ENGINE_DIR} 定位 apctl。")


def build_forward_command(
    argv: Sequence[str],
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """构建转发至 apctl homestead 的完整子进程命令。"""
    base_cmd = resolve_apctl_command(env=env, which=which)
    return [*base_cmd, SUBCOMMAND, *argv]


def _emit_error(detail: str, *, include_guide: bool = False) -> None:
    reconfigure = getattr(sys.stderr, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    sys.stderr.write(f"[{STUB_NAME}] {detail}\n")
    if include_guide:
        sys.stderr.write(f"\n{_INSTALL_GUIDE}")
    sys.stderr.flush()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        cmd = build_forward_command(args)
    except ApCtlNotFoundError as exc:
        _emit_error(str(exc), include_guide=True)
        return 127

    try:
        completed = subprocess.run(cmd, check=False)
        return int(completed.returncode)
    except KeyboardInterrupt:
        return 130
    except PermissionError as exc:
        _emit_error(f"无权执行 apctl（{cmd[0]}）：{exc}")
        return 126
    except OSError as exc:
        _emit_error(f"启动 apctl 失败（{cmd[0]}）：{exc}", include_guide=True)
        return 127


if __name__ == "__main__":
    raise SystemExit(main())
