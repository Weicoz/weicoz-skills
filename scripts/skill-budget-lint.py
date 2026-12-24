#!/usr/bin/env python3
"""skill-budget-lint.py — SKILL.md frontmatter, budget, and relative reference gate.

Unified JSON contract matching agents-md-lint.py:
  stdout: {
    "ok": bool,
    "gate": "skill-budget-lint",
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
import subprocess
from pathlib import Path

REF_PATH_RE = re.compile(r"`((?:references|scripts|templates|assets|playbooks)/[A-Za-z0-9._/-]+)`")
DUP_NAME_SKIP = {"node_modules", ".git", "__pycache__"}
ENV_VAR_PATH_RE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*/")
ILLUSTRATIVE_NAME_RE = re.compile(r"/(?:foo|bar|xxx|example|sample|your_)\b", re.I)
EXTERNAL_SKILL_HINT_RE = re.compile(
    r"(?:orca\s+orchestration|app-store-preflight-skills)",
    re.I,
)
BACKTICK_SKILL_CONTEXT_RE = re.compile(
    r"`([a-z][a-z0-9]*(?:-[a-z0-9]+)+|orchestration)`\s*(?:Skill|skill|技能|的|「|中|里|下|目录)"
)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str, bool, int]:
    """Return (meta, body, has_frontmatter, body_line_offset).

    body_line_offset is the 0-based count of lines preceding `body`, so body line `i`
    (1-indexed) maps to `body_line_offset + i` in the original SKILL.md file.
    """
    if not text.startswith("---"):
        return {}, text, False, 0
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.S)
    if not m:
        return {}, text, False, 0
    fm, body = m.group(1), m.group(2)
    body_offset = text[: m.start(2)].count("\n")
    meta: dict[str, str] = {}
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if km:
            k, v = km.group(1), km.group(2).strip()
            if v in (">", "|", ">-", "|-", ""):
                parts = []
                i += 1
                while i < len(lines) and (
                    lines[i].startswith("  ")
                    or lines[i].startswith("\t")
                    or lines[i].strip() == ""
                ):
                    if lines[i].strip():
                        parts.append(lines[i].strip())
                    i += 1
                meta[k] = " ".join(parts)
                continue
            meta[k] = v.strip("'\"")
        i += 1
    return meta, body, True, body_offset


def _tracked_skill_dirs(root: Path) -> set[str]:
    top = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if top.returncode != 0:
        raise RuntimeError(f"--tracked-only requires a git repository: {top.stderr.strip()}")
    repo_root = Path(top.stdout.strip()).resolve()
    rel_root = root.resolve().relative_to(repo_root)
    rel_prefix = "" if str(rel_root) == "." else rel_root.as_posix().rstrip("/") + "/"
    ls = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--cached", "-z", "--", str(rel_root)],
        capture_output=True,
        check=False,
    )
    if ls.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {ls.stderr.decode('utf-8', errors='replace').strip()}")
    names: set[str] = set()
    for raw_entry in ls.stdout.split(b"\0"):
        if not raw_entry:
            continue
        entry = raw_entry.decode("utf-8", errors="replace")
        if rel_prefix and entry.startswith(rel_prefix):
            rest = entry[len(rel_prefix) :]
        elif not rel_prefix:
            rest = entry
        else:
            continue
        if "/" in rest:
            names.add(rest.split("/", 1)[0])
    return names


def _collect_local_template_names(base_dir: Path) -> set[str]:
    names: set[str] = set()
    for sub in (base_dir / "assets" / "templates", base_dir / "references"):
        if sub.is_dir():
            for f in sub.rglob("*"):
                if f.is_file():
                    names.add(f.name)
    return names


def _line_references_external_skill(line: str, current_skill: str) -> bool:
    if ENV_VAR_PATH_RE.search(line):
        return True
    if EXTERNAL_SKILL_HINT_RE.search(line):
        return True
    for m in BACKTICK_SKILL_CONTEXT_RE.finditer(line):
        ref_skill = m.group(1)
        if ref_skill != current_skill:
            return True
    return False


def lint_skills(
    root: Path,
    max_desc_chars: int = 400,
    max_body_bytes: int = 16384,
    max_codeblocks_no_ref: int = 8,
    mode: str = "warn",
    auto_only: bool = False,
    tracked_only: bool = False,
    prefix: str = "",
    sibling_root: Path | None = None,
) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    seen_names: dict[str, str] = {}
    scanned = 0
    total_desc_chars = 0
    total_bytes = 0
    dangling_links = 0
    desc_hits = 0
    body_hits = 0
    noref_hits = 0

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

    if not root.is_dir():
        emit("root_missing", str(root), 0, "directory not found", always_error=True)
        return {
            "ok": False,
            "gate": "skill-budget-lint",
            "mode": mode,
            "metrics": {
                "root": str(root),
                "scanned": 0,
                "total_bytes": 0,
                "total_desc_chars": 0,
                "desc_over_budget": 0,
                "body_over_budget": 0,
                "noref_candidates": 0,
                "dangling_refs": 0,
                "errors": len(errors),
                "warnings": len(warnings),
            },
            "errors": errors,
            "warnings": warnings,
        }

    tracked_dirs = _tracked_skill_dirs(root) if tracked_only else None
    sib_root = sibling_root if sibling_root is not None else root
    sibling_dirs = (
        [d.resolve() for d in sorted(sib_root.iterdir()) if d.is_dir() and d.name not in DUP_NAME_SKIP]
        if sib_root.is_dir()
        else []
    )

    for sd in sorted(root.iterdir()):
        if not sd.is_dir() or sd.name in DUP_NAME_SKIP:
            continue
        if prefix and not sd.name.startswith(prefix):
            continue
        if tracked_dirs is not None and sd.name not in tracked_dirs:
            continue
        sm = sd / "SKILL.md"
        if not sm.is_file():
            continue

        raw = sm.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        fm, body, has_fm, body_offset = parse_frontmatter(text)
        if auto_only and fm.get("disable-model-invocation", "").lower() == "true":
            continue

        scanned += 1
        b_len = len(raw)
        total_bytes += b_len
        desc = fm.get("description", "")
        d_len = len(desc)
        total_desc_chars += d_len

        if not has_fm:
            emit("missing_frontmatter", sd.name, 1, "no YAML frontmatter", always_error=True)
            continue

        name = fm.get("name", "")
        if not name:
            emit("missing_name", sd.name, 1, "frontmatter missing name", always_error=True)
        elif name != sd.name:
            emit("name_mismatch", sd.name, 1, f"{name} != {sd.name}", always_error=True)
        elif name in seen_names:
            emit("duplicate_name", sd.name, 1, f"duplicates {seen_names[name]}", always_error=True)
        else:
            seen_names[name] = sd.name

        if not desc:
            emit("missing_description", sd.name, 1, "frontmatter missing description", always_error=True)
        elif d_len > max_desc_chars:
            desc_hits += 1
            emit("desc_over_budget", sd.name, 1, f"{d_len}c > {max_desc_chars}c")

        if b_len > max_body_bytes:
            body_hits += 1
            emit("skill_md_over_budget", sd.name, 0, f"{b_len}B > {max_body_bytes}B")

        has_refs = (sd / "references").is_dir() and any((sd / "references").iterdir())
        n_cb = len(re.findall(r"(?m)^```", body)) // 2
        if not has_refs and (b_len > 12288 or n_cb >= max_codeblocks_no_ref):
            noref_hits += 1
            emit(
                "extract_references_candidate",
                sd.name,
                0,
                f"{b_len}B, codeblocks={n_cb}, references/=empty",
            )

        real_sd = sd.resolve()
        stub_m = re.search(r"以 `([^`]+)` 为基准", text)
        base_dir = Path(os.path.expanduser(stub_m.group(1))) if stub_m else real_sd
        local_template_names: set[str] | None = None

        for i, line in enumerate(body.splitlines(), 1):
            for m in REF_PATH_RE.finditer(line):
                rel = m.group(1)
                if any(ch in rel for ch in ("<", ">", "*", "{", "}", "$")) or "..." in rel or rel.endswith("/"):
                    continue
                if ILLUSTRATIVE_NAME_RE.search(rel):
                    continue
                if (base_dir / rel).exists():
                    continue
                if any((sib / rel).exists() for sib in sibling_dirs):
                    continue
                if (base_dir / "assets" / "templates" / rel).exists():
                    continue
                if local_template_names is None:
                    local_template_names = _collect_local_template_names(base_dir)
                if Path(rel).name in local_template_names:
                    continue
                if _line_references_external_skill(line, sd.name):
                    continue

                dangling_links += 1
                real_line = body_offset + i
                emit(
                    "dangling_relative_ref",
                    sd.name,
                    real_line,
                    f"{rel} not found under {base_dir.name}",
                    always_warn=True,
                )

    return {
        "ok": len(errors) == 0,
        "gate": "skill-budget-lint",
        "mode": mode,
        "metrics": {
            "root": str(root),
            "scanned": scanned,
            "total_bytes": total_bytes,
            "total_desc_chars": total_desc_chars,
            "desc_over_budget": desc_hits,
            "body_over_budget": body_hits,
            "noref_candidates": noref_hits,
            "dangling_refs": dangling_links,
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lint SKILL.md frontmatter, context budgets, and relative refs.")
    ap.add_argument("root", nargs="?", default="skills", help="Root directory containing skill folders.")
    ap.add_argument("--max-desc-chars", type=int, default=400)
    ap.add_argument("--max-body-bytes", type=int, default=16384)
    ap.add_argument("--max-codeblocks-no-ref", type=int, default=8)
    ap.add_argument("--mode", choices=("warn", "strict"), default="warn")
    ap.add_argument("--auto-only", action="store_true", help="Skip skills with disable-model-invocation: true.")
    ap.add_argument("--tracked-only", action="store_true", help="Scan only git-tracked or staged skill folders.")
    ap.add_argument("--prefix", default="", help="Only scan skill directories starting with PREFIX.")
    ap.add_argument(
        "--sibling-root",
        default=None,
        help="Root directory used to resolve cross-skill relative refs (default: same as root).",
    )
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON.")
    args = ap.parse_args(argv)

    try:
        root_path = Path(os.path.expandvars(args.root)).expanduser()
        sib_path = (
            Path(os.path.expandvars(args.sibling_root)).expanduser()
            if args.sibling_root
            else None
        )
        res = lint_skills(
            root_path,
            max_desc_chars=args.max_desc_chars,
            max_body_bytes=args.max_body_bytes,
            max_codeblocks_no_ref=args.max_codeblocks_no_ref,
            mode=args.mode,
            auto_only=args.auto_only,
            tracked_only=args.tracked_only,
            prefix=args.prefix,
            sibling_root=sib_path,
        )
    except Exception as exc:
        err_payload = {
            "ok": False,
            "gate": "skill-budget-lint",
            "mode": args.mode,
            "metrics": {},
            "errors": [{"rule": "runtime_error", "target": args.root, "line": 0, "detail": str(exc)}],
            "warnings": [],
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=None if args.compact else 2))
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=None if args.compact else 2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
