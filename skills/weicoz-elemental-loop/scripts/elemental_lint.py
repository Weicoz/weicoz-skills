#!/usr/bin/env python3
"""elemental_lint.py — Deterministic checker & scaffolder for weicoz-elemental-loop.

Exit codes (unified lint contract):
  0 = pass
  1 = blocked (validation errors, or warnings under --strict)
  2 = runtime/usage error
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import sys

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES_DIR = SKILL_DIR / "references"

VERDICTS = {"adopt", "adapt", "reject", "ask"}
PERCENTILES = {"P50", "P75", "P90", "P95", "P99", "P999", "P9999"}
EMPTY_VALUES = {
    "", "...", "…", "none", "n/a", "na", "tbd", "todo", "-", "?",
    "yyyy-mm-dd", "无", "暂无", "待定", "空", "略",
}
VAGUE_TERMS = [
    "极致体验", "世界一流", "用户友好", "高质量", "更好体验",
    "delightful", "world-class", "best-in-class", "high quality",
    "user-friendly", "robust and scalable", "seamless",
]
HTML_TAGS = {
    "a", "b", "i", "u", "p", "br", "hr", "em", "strong", "code", "pre",
    "kbd", "sub", "sup", "div", "span", "img", "details", "summary",
    "table", "thead", "tbody", "tr", "td", "th", "ul", "ol", "li",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "del", "ins",
}

PRINCIPLE_FIELD_GROUPS = [
    ("规则", ("规则", "Rule")),
    ("依据", ("依据", "Because")),
    ("裁决样例", ("裁决样例", "样例", "Example")),
]
GOAL_FIELD_GROUPS = [
    ("指标", ("指标", "Metric")),
    ("基线", ("基线", "Baseline")),
    ("目标", ("目标", "Target")),
    ("护栏", ("护栏", "Guardrail")),
    ("测法", ("测法", "Method")),
]
VERDICT_KEYS = ("裁决", "Verdict")
DATE_KEYS = ("日期", "Date")

FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
CODE_RE = re.compile(r"```.*?```|~~~.*?~~~|`[^`\n]*`", re.DOTALL)
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
PLACEHOLDER_RE = re.compile(r"(?<![\w`])<([^\s<>][^<>\n]*)>")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
FIELD_RE = re.compile(
    r"^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?\*\*([^*：:\n]+)[：:]?\*\*[：:]?(.*)$",
    re.MULTILINE,
)
P_HEAD_RE = re.compile(r"^(P\d+)\b")
G_HEAD_RE = re.compile(r"^(G\d+)\b")
CITATION_RE = re.compile(r"(?<![A-Za-z0-9_])([PG]\d+)(?![A-Za-z0-9_])")
SUBSYSTEM_TRACE_RE = re.compile(r"(?:->|→)\s*(?:serves\s+)?(G\d+)\b", re.IGNORECASE)
STALE_DAYS = 90


def _strip_fences_and_comments(text: str) -> str:
    return FENCE_RE.sub("", COMMENT_RE.sub("", text))


def _strip_code_and_comments(text: str) -> str:
    return CODE_RE.sub("", COMMENT_RE.sub("", text))


def _read_masking_fences(path: pathlib.Path) -> str:
    out: list[str] = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        elif in_fence and line.startswith("#"):
            line = " " + line
        out.append(line)
    return "\n".join(out) + "\n"


def _sections(text: str, level: int) -> list[tuple[str, str]]:
    pat = re.compile(rf"^{'#' * level} +(.*)$", re.MULTILINE)
    parts = pat.split(text)
    return [
        (parts[i].strip(), parts[i + 1] if i + 1 < len(parts) else "")
        for i in range(1, len(parts), 2)
    ]


def _extract_fields(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for key, val in FIELD_RE.findall(body):
        k = key.strip()
        if k not in fields:
            fields[k] = val.strip()
    return fields


def _lookup_field(fields: dict[str, str], aliases: tuple[str, ...]) -> str | None:
    lower_map = {k.lower(): v for k, v in fields.items()}
    for alias in aliases:
        if alias in fields:
            return fields[alias]
        if alias.lower() in lower_map:
            return lower_map[alias.lower()]
    return None


def _is_empty_val(val: str) -> bool:
    norm = val.strip().strip("*_`").strip().rstrip(".。").strip().lower()
    return norm in EMPTY_VALUES


def _find_placeholder(text: str) -> str | None:
    prose = _strip_code_and_comments(text)
    for m in PLACEHOLDER_RE.finditer(prose):
        inner = m.group(1).strip()
        if "://" in inner or "@" in inner:
            continue
        head = re.match(r"/?([A-Za-z0-9]+)", inner)
        if head and head.group(1).lower() in HTML_TAGS:
            continue
        return m.group(0)
    m = re.search(r"\bTODO\b", prose)
    return m.group(0) if m else None


def _find_canonical(root: pathlib.Path, filename: str) -> tuple[pathlib.Path | None, list[pathlib.Path]]:
    found = [p for p in (root / "docs" / filename, root / filename) if p.is_file()]
    return (found[0] if found else None), found


def _find_research_notes(root: pathlib.Path) -> list[pathlib.Path]:
    notes: list[pathlib.Path] = []
    for d in (root / "docs" / "research", root / "research"):
        if d.is_dir():
            for f in sorted(d.glob("*.md")):
                if f.name.lower() != "readme.md":
                    notes.append(f)
    return notes


def _add_issue(bucket: list[dict], rule: str, target: str, detail: str) -> None:
    bucket.append({"rule": rule, "target": target, "detail": detail})


def check_project(root: pathlib.Path, as_of: datetime.date, strict: bool = False) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []

    p_path, p_all = _find_canonical(root, "PRINCIPLES.md")
    g_path, g_all = _find_canonical(root, "GOALS.md")
    notes = _find_research_notes(root)

    if len(p_all) > 1:
        _add_issue(errors, "duplicate_principles_file", "PRINCIPLES.md", f"存在多份真源: {[str(x.relative_to(root)) for x in p_all]}")
    if len(g_all) > 1:
        _add_issue(errors, "duplicate_goals_file", "GOALS.md", f"存在多份真源: {[str(x.relative_to(root)) for x in g_all]}")

    principle_ids: set[str] = set()
    goal_ids: set[str] = set()
    subsystem_count = 0
    stale_baselines = 0
    verdict_counts = {v: 0 for v in sorted(VERDICTS)}

    # 1. PRINCIPLES.md
    if p_path is None:
        _add_issue(errors, "missing_principles", "docs/PRINCIPLES.md", "未找到 docs/PRINCIPLES.md 或根目录 PRINCIPLES.md")
    else:
        rel = str(p_path.relative_to(root))
        text = _read_masking_fences(p_path)
        ph = _find_placeholder(text)
        if ph:
            _add_issue(errors, "unfilled_placeholder", rel, f"存在未填占位符: {ph}")
        p_secs = []
        for head, body in _sections(text, 2):
            m = P_HEAD_RE.match(head)
            fields = _extract_fields(body)
            has_p_field = any(_lookup_field(fields, aliases) is not None for _, aliases in PRINCIPLE_FIELD_GROUPS)
            if m or has_p_field:
                p_secs.append((head, body, m.group(1) if m else None, fields))
        if not p_secs:
            _add_issue(errors, "no_principles", rel, "未解析到任何 `## P<n> — <名称>` 原则条目")
        elif len(p_secs) < 3:
            _add_issue(warnings, "few_principles", rel, f"仅 {len(p_secs)} 条原则（建议 5–9 条）")
        elif len(p_secs) > 9:
            _add_issue(warnings, "too_many_principles", rel, f"共 {len(p_secs)} 条原则，超过建议上限 9 条")

        for head, body, pid, fields in p_secs:
            if not pid:
                _add_issue(errors, "missing_principle_id", rel, f"章节 [{head}] 缺少稳定编号 P<n>")
            elif pid in principle_ids:
                _add_issue(errors, "duplicate_principle_id", rel, f"编号重复: {pid}")
            else:
                principle_ids.add(pid)
            for label, aliases in PRINCIPLE_FIELD_GROUPS:
                val = _lookup_field(fields, aliases)
                if val is None:
                    _add_issue(errors, "missing_principle_field", rel, f"[{head}] 缺少必填字段 **{label}**")
                elif _is_empty_val(val):
                    _add_issue(errors, "empty_principle_field", rel, f"[{head}] 字段 **{label}** 为空或占位词: {val!r}")
            low_body = _strip_code_and_comments(body).lower()
            for term in VAGUE_TERMS:
                if term in low_body:
                    _add_issue(warnings, "vague_principle", rel, f"[{head}] 含空泛表述 {term!r}，建议改为可否决的取舍规则")
                    break

    # 2. GOALS.md
    if g_path is None:
        _add_issue(errors, "missing_goals", "docs/GOALS.md", "未找到 docs/GOALS.md 或根目录 GOALS.md")
    else:
        rel = str(g_path.relative_to(root))
        text = _read_masking_fences(g_path)
        ph = _find_placeholder(text)
        if ph:
            _add_issue(errors, "unfilled_placeholder", rel, f"存在未填占位符: {ph}")

        top_sections = _sections(text, 2)
        project_goal_entries: list[tuple[str, str]] = []
        subsystem_entries: list[tuple[str, str]] = []
        if top_sections:
            for h2, b2 in top_sections:
                low = h2.lower()
                if "已达成" in h2 or "met" in low:
                    continue
                if "子系统" in h2 or "subsystem" in low:
                    subsystem_entries.extend(_sections(b2, 3))
                else:
                    project_goal_entries.extend(_sections(b2, 3))
        else:
            project_goal_entries = _sections(text, 3)

        if not project_goal_entries:
            _add_issue(errors, "no_goals", rel, "未解析到任何 `### G<n> — <名称>` 项目总目标")
        elif len(project_goal_entries) > 5:
            _add_issue(warnings, "too_many_goals", rel, f"项目总目标 {len(project_goal_entries)} 条，超过建议上限 5 条")

        def _validate_goal_fields(head: str, body: str) -> None:
            nonlocal stale_baselines
            fields = _extract_fields(body)
            for label, aliases in GOAL_FIELD_GROUPS:
                val = _lookup_field(fields, aliases)
                if val is None:
                    _add_issue(errors, "missing_goal_field", rel, f"[{head}] 缺少必填字段 **{label}**")
                elif _is_empty_val(val):
                    _add_issue(errors, "empty_goal_field", rel, f"[{head}] 字段 **{label}** 为空或非法占位词: {val!r}")
                elif label == "基线":
                    dm = DATE_RE.search(val)
                    if not dm:
                        _add_issue(warnings, "baseline_missing_date", rel, f"[{head}] 基线缺少实测日期 YYYY-MM-DD")
                    else:
                        try:
                            d = datetime.date.fromisoformat(dm.group(1))
                            age = (as_of - d).days
                            if age > STALE_DAYS:
                                stale_baselines += 1
                                _add_issue(warnings, "stale_baseline", rel, f"[{head}] 基线已超 {age} 天未复测（{dm.group(1)}）")
                        except ValueError:
                            _add_issue(errors, "invalid_baseline_date", rel, f"[{head}] 基线日期非法: {dm.group(1)}")

        for head, body in project_goal_entries:
            m = G_HEAD_RE.match(head)
            if not m:
                _add_issue(errors, "missing_goal_id", rel, f"项目总目标 [{head}] 缺少稳定编号 G<n>")
            else:
                gid = m.group(1)
                if gid in goal_ids:
                    _add_issue(errors, "duplicate_goal_id", rel, f"编号重复: {gid}")
                else:
                    goal_ids.add(gid)
            _validate_goal_fields(head, body)

        subsystem_count = len(subsystem_entries)
        for head, body in subsystem_entries:
            tm = SUBSYSTEM_TRACE_RE.search(head)
            if not tm:
                _add_issue(errors, "untraced_subsystem_goal", rel, f"子系统目标 [{head}] 未用 `-> G<n>` 追溯到项目总目标")
            else:
                ref_gid = tm.group(1)
                if goal_ids and ref_gid not in goal_ids:
                    _add_issue(errors, "unknown_goal_ref", rel, f"子系统目标 [{head}] 引用了不存在的 {ref_gid}")
            _validate_goal_fields(head, body)

    # 3. Research notes
    for note in notes:
        rel = str(note.relative_to(root))
        text = _read_masking_fences(note)
        ph = _find_placeholder(text)
        if ph:
            _add_issue(errors, "unfilled_placeholder", rel, f"存在未填占位符: {ph}")
        fields = _extract_fields(text)
        verdict_raw = _lookup_field(fields, VERDICT_KEYS)
        if verdict_raw is None:
            _add_issue(errors, "missing_verdict", rel, "缺少 **裁决** / **Verdict** 字段")
        else:
            tokens = [t.lower() for t in re.findall(r"[A-Za-z]+", verdict_raw)]
            matched = [t for t in tokens if t in VERDICTS]
            if len(matched) != 1 or len(tokens) != 1:
                _add_issue(errors, "invalid_verdict", rel, f"裁决必须为单个合法词（adopt/adapt/reject/ask），当前: {verdict_raw!r}")
            else:
                verdict_counts[matched[0]] += 1

        prose = _strip_fences_and_comments(text)
        cites = {c for c in CITATION_RE.findall(prose) if c not in PERCENTILES}
        if not cites:
            _add_issue(warnings, "uncited_research", rel, "研究记录未引用任何 P<n> 或 G<n> 编号")
        for c in sorted(cites):
            if c.startswith("P") and principle_ids and c not in principle_ids:
                _add_issue(errors, "unknown_principle_ref", rel, f"引用了不存在的原则编号: {c}")
            if c.startswith("G") and goal_ids and c not in goal_ids:
                _add_issue(errors, "unknown_goal_ref", rel, f"引用了不存在的目标编号: {c}")

    ok = len(errors) == 0 and (not strict or len(warnings) == 0)
    return {
        "ok": ok,
        "gate": "weicoz-elemental-loop",
        "mode": "strict" if strict else "standard",
        "metrics": {
            "root": str(root),
            "principles_file": str(p_path.relative_to(root)) if p_path else None,
            "goals_file": str(g_path.relative_to(root)) if g_path else None,
            "principles_count": len(principle_ids),
            "goals_count": len(goal_ids),
            "subsystem_goals_count": subsystem_count,
            "research_notes_count": len(notes),
            "verdicts": verdict_counts,
            "stale_baselines": stale_baselines,
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
    }


def _slugify(title: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", title.strip()).strip("-").lower()
    return s[:48] or "research-note"


def cmd_init(root: pathlib.Path) -> int:
    docs_dir = root / "docs"
    research_dir = docs_dir / "research"
    docs_dir.mkdir(parents=True, exist_ok=True)
    research_dir.mkdir(parents=True, exist_ok=True)

    created: list[str] = []
    skipped: list[str] = []
    for filename, tpl in (
        ("PRINCIPLES.md", TEMPLATES_DIR / "PRINCIPLES.template.md"),
        ("GOALS.md", TEMPLATES_DIR / "GOALS.template.md"),
    ):
        existing, _ = _find_canonical(root, filename)
        if existing is not None:
            skipped.append(str(existing.relative_to(root)))
            continue
        dest = docs_dir / filename
        dest.write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
        created.append(str(dest.relative_to(root)))

    print(json.dumps({"ok": True, "created": created, "skipped": skipped, "research_dir": "docs/research"}, ensure_ascii=False, indent=2))
    return 0


def cmd_new_note(root: pathlib.Path, title: str, as_of: datetime.date) -> int:
    research_dir = root / "docs" / "research"
    research_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{as_of.isoformat()}-{_slugify(title)}.md"
    dest = research_dir / fname
    if dest.exists():
        print(json.dumps({"ok": False, "error": f"文件已存在，未覆盖: {dest.relative_to(root)}"}, ensure_ascii=False), file=sys.stderr)
        return 1
    tpl = (TEMPLATES_DIR / "research-note.template.md").read_text(encoding="utf-8")
    body = tpl.replace("<一句话需求或提案>", title).replace("YYYY-MM-DD", as_of.isoformat())
    dest.write_text(body, encoding="utf-8")
    print(json.dumps({"ok": True, "created": str(dest.relative_to(root))}, ensure_ascii=False, indent=2))
    return 0


def _print_human(res: dict, audit_only: bool = False) -> None:
    m = res["metrics"]
    status = "PASS" if res["ok"] else "BLOCKED"
    print(
        f"[{status}] weicoz-elemental-loop | principles={m['principles_count']} "
        f"goals={m['goals_count']} (+{m['subsystem_goals_count']} subsystem) "
        f"research={m['research_notes_count']} verdicts={m['verdicts']} "
        f"errors={m['errors']} warnings={m['warnings']}"
    )
    if not audit_only:
        for e in res["errors"]:
            print(f"  ERROR [{e['rule']}] {e['target']}: {e['detail']}")
        for w in res["warnings"]:
            print(f"  WARN  [{w['rule']}] {w['target']}: {w['detail']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic checker for weicoz-elemental-loop.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Scaffold docs/PRINCIPLES.md, docs/GOALS.md, docs/research/")
    p_init.add_argument("dir", nargs="?", default=".")

    p_note = sub.add_parser("new-note", help="Create a dated research note in docs/research/")
    p_note.add_argument("dir")
    p_note.add_argument("title")
    p_note.add_argument("--as-of", default=None)

    for name in ("check", "audit"):
        sp = sub.add_parser(name, help=f"{name} elemental loop artifacts")
        sp.add_argument("dir", nargs="?", default=".")
        sp.add_argument("--strict", action="store_true")
        sp.add_argument("--as-of", default=None)
        sp.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    try:
        root = pathlib.Path(args.dir).expanduser().resolve()
        if not root.is_dir():
            raise RuntimeError(f"目标目录不存在: {root}")
        as_of = (
            datetime.date.fromisoformat(args.as_of)
            if getattr(args, "as_of", None)
            else datetime.date.today()
        )
        if args.cmd == "init":
            return cmd_init(root)
        if args.cmd == "new-note":
            return cmd_new_note(root, args.title, as_of)
        res = check_project(root, as_of=as_of, strict=args.strict)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_human(res, audit_only=(args.cmd == "audit"))
        return 0 if res["ok"] else 1
    except Exception as exc:
        err = {"ok": False, "gate": "weicoz-elemental-loop", "error": str(exc)}
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
