#!/usr/bin/env python3
"""agents-md-lint.py — Global AGENTS.md budget, hygiene, and symlink/import gate.

Unified JSON contract:
  stdout: {
    "ok": bool,
    "gate": "agents-md-lint",
    "mode": "warn" | "strict",
    "metrics": {...},
    "errors": [{"rule", "target", "line", "detail"}],
    "warnings": [{"rule", "target", "line", "detail"}]
  }
  exit: 0 = pass, 1 = fail (1+ errors), 2 = runtime/usage error
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

SECRET_RE = re.compile(
    r"-----BEGIN .*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_|xox[baprs]-|AIza|AKIA)[A-Za-z0-9_-]{16,}"
)

DEFAULT_SYMLINK_RELS = (
    ".codex/AGENTS.md",
    ".gemini/AGENTS.md",
    ".grok/AGENTS.md",
    ".kimi-code/AGENTS.md",
)
DEFAULT_OPTIONAL_SYMLINK_RELS = (
    ".config/opencode/AGENTS.md",
)


def _expand(path_str: str) -> Path:
    return Path(os.path.expandvars(path_str)).expanduser()


def _display_path(path: Path, home: Path) -> str:
    try:
        rel = path.relative_to(home)
        return f"~/{rel.as_posix()}"
    except ValueError:
        return str(path)


def _default_symlinks(home: Path) -> list[str]:
    return [f"~/{rel}" for rel in DEFAULT_SYMLINK_RELS]


def _default_optional_symlinks(home: Path) -> list[str]:
    return [f"~/{rel}" for rel in DEFAULT_OPTIONAL_SYMLINK_RELS]


def _default_imports(source_path: Path) -> list[tuple[str, str]]:
    resolved = str(source_path.resolve()) if source_path.exists() else str(source_path)
    return [
        ("~/.claude/CLAUDE.md", f"@{resolved}"),
        ("~/.dsh/AGENTS.md", resolved),
    ]


def parse_import_spec(spec: str) -> tuple[str, str]:
    if "=" in spec:
        path_part, marker = spec.split("=", 1)
    elif "::" in spec:
        path_part, marker = spec.split("::", 1)
    else:
        raise ValueError(f"invalid --import format (expected PATH=MARKER): {spec}")
    path_part = path_part.strip()
    marker = marker.strip()
    if not path_part or not marker:
        raise ValueError(f"invalid --import format (empty path or marker): {spec}")
    return path_part, marker


def lint_agents(
    source_path: Path,
    max_lines: int = 65,
    max_bytes: int = 10240,
    symlinks: list[str] | None = None,
    imports: list[tuple[str, str]] | None = None,
    optional_symlinks: list[str] | None = None,
    check_links: bool = True,
    mode: str = "strict",
) -> dict:
    home = Path.home()
    errors: list[dict] = []
    warnings: list[dict] = []

    def emit(
        rule: str,
        target: str,
        line: int,
        detail: str,
        *,
        always_error: bool = False,
        always_warn: bool = False,
    ) -> None:
        rec = {"rule": rule, "target": target, "line": line, "detail": detail}
        if always_warn:
            warnings.append(rec)
        elif always_error or mode == "strict":
            errors.append(rec)
        else:
            warnings.append(rec)

    src_display = _display_path(source_path, home)

    if not source_path.is_file():
        emit("missing_source", src_display, 0, "file not found", always_error=True)
        return {
            "ok": False,
            "gate": "agents-md-lint",
            "mode": mode,
            "metrics": {
                "source": src_display,
                "lines": 0,
                "max_lines": max_lines,
                "bytes": 0,
                "max_bytes": max_bytes,
                "rtk_import_count": 0,
                "checked_symlinks": 0,
                "checked_imports": 0,
                "errors": len(errors),
                "warnings": len(warnings),
            },
            "errors": errors,
            "warnings": warnings,
        }

    raw = source_path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    n_bytes = len(raw)
    n_lines = len(lines)

    if n_lines > max_lines:
        emit("max_lines_exceeded", src_display, n_lines, f"{n_lines} > {max_lines}")
    if n_bytes > max_bytes:
        emit("max_bytes_exceeded", src_display, 0, f"{n_bytes} > {max_bytes}")

    for i, line in enumerate(lines, 1):
        if SECRET_RE.search(line):
            emit("hardcoded_secret", src_display, i, "redacted", always_error=True)

    rtk_count = sum(1 for line in lines if "RTK.md" in line)
    if rtk_count > 1:
        emit(
            "duplicate_import",
            src_display,
            0,
            f"RTK.md imported {rtk_count} times",
            always_warn=True,
        )

    checked_symlinks = 0
    checked_imports = 0

    if check_links:
        src_real = source_path.resolve()
        sym_list = symlinks if symlinks is not None else _default_symlinks(home)
        imp_list = imports if imports is not None else _default_imports(source_path)
        opt_list = (
            optional_symlinks
            if optional_symlinks is not None
            else _default_optional_symlinks(home)
        )

        for sp in sym_list:
            checked_symlinks += 1
            ep = _expand(sp)
            if not ep.exists() and not ep.is_symlink():
                emit("entry_missing", sp, 0, "expected symlink to AGENTS.md")
            elif not ep.is_symlink():
                emit("entry_not_symlink", sp, 0, "copied file instead of symlink")
            elif ep.resolve() != src_real:
                emit(
                    "entry_wrong_target",
                    sp,
                    0,
                    f"points to {_display_path(ep.resolve(), home)}",
                )

        for ip, marker in imp_list:
            checked_imports += 1
            ep = _expand(ip)
            if not ep.is_file():
                emit("import_entry_missing", ip, 0, "file not found")
                continue
            itxt = ep.read_text(encoding="utf-8", errors="replace")
            ilines = itxt.splitlines()
            if marker not in itxt:
                emit("import_marker_missing", ip, 1, f"missing import marker for {src_display}")
            for i, line in enumerate(ilines, 1):
                if line.strip().startswith("@") and "RTK.md" in line:
                    emit(
                        "duplicate_rtk_import",
                        ip,
                        i,
                        "RTK.md already imported by AGENTS.md",
                        always_warn=True,
                    )
                if SECRET_RE.search(line):
                    emit("hardcoded_secret", ip, i, "redacted", always_error=True)

        for op in opt_list:
            ep = _expand(op)
            if not ep.exists() and not ep.is_symlink():
                emit(
                    "optional_entry_missing",
                    op,
                    0,
                    "optional harness entry absent",
                    always_warn=True,
                )
            elif not ep.is_symlink():
                emit(
                    "optional_entry_not_symlink",
                    op,
                    0,
                    "optional harness entry is not a symlink",
                    always_warn=True,
                )
            elif ep.resolve() != src_real:
                emit(
                    "optional_entry_wrong_target",
                    op,
                    0,
                    f"points to {_display_path(ep.resolve(), home)}",
                    always_warn=True,
                )

    metrics = {
        "source": src_display,
        "lines": n_lines,
        "max_lines": max_lines,
        "bytes": n_bytes,
        "max_bytes": max_bytes,
        "rtk_import_count": rtk_count,
        "checked_symlinks": checked_symlinks,
        "checked_imports": checked_imports,
        "errors": len(errors),
        "warnings": len(warnings),
    }
    return {
        "ok": len(errors) == 0,
        "gate": "agents-md-lint",
        "mode": mode,
        "metrics": metrics,
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lint global AGENTS.md budget, secrets, and harness links.")
    ap.add_argument(
        "--source",
        default=str(Path.home() / ".agents" / "AGENTS.md"),
        help="Path to the canonical AGENTS.md file (default: ~/.agents/AGENTS.md).",
    )
    ap.add_argument(
        "--symlink",
        action="append",
        dest="symlinks",
        help="Required symlink entry pointing to --source (repeatable).",
    )
    ap.add_argument(
        "--import",
        action="append",
        dest="imports",
        help="Required import entry in PATH=MARKER format (repeatable).",
    )
    ap.add_argument(
        "--optional-symlink",
        action="append",
        dest="optional_symlinks",
        help="Optional symlink entry checked with warnings only (repeatable).",
    )
    ap.add_argument("--max-lines", type=int, default=65)
    ap.add_argument("--max-bytes", type=int, default=10240)
    ap.add_argument("--no-links", action="store_true", help="Skip symlink and import entry checks.")
    ap.add_argument("--mode", choices=("strict", "warn"), default="strict")
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON.")
    args = ap.parse_args(argv)

    try:
        parsed_imports = [parse_import_spec(s) for s in args.imports] if args.imports else None
        res = lint_agents(
            _expand(args.source),
            max_lines=args.max_lines,
            max_bytes=args.max_bytes,
            symlinks=args.symlinks,
            imports=parsed_imports,
            optional_symlinks=args.optional_symlinks,
            check_links=not args.no_links,
            mode=args.mode,
        )
    except Exception as exc:
        err_payload = {
            "ok": False,
            "gate": "agents-md-lint",
            "mode": args.mode,
            "metrics": {},
            "errors": [{"rule": "runtime_error", "target": "", "line": 0, "detail": str(exc)}],
            "warnings": [],
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=None if args.compact else 2))
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=None if args.compact else 2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
