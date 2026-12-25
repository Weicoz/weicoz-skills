#!/usr/bin/env python3
"""Deterministic lint for Feishu salary notice JSON before send_notices.py.

Unified JSON lint contract (docs/lint-contract.md):
  0 -> pass (errors is empty)
  1 -> blocked (one or more lint errors)
  2 -> runtime / input / config error
"""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

CENT = Decimal("0.01")
DEFAULT_CONFIG = Path(
    os.environ.get(
        "WEICOZ_SALARY_CONFIG",
        str(Path.home() / ".config/weicoz-feishu-salary-base/config.yaml"),
    )
)

CARD_NUMBER_RE = re.compile(r"(?<!\d)\d{13,19}(?!\d)")

BUILTIN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("sensitive_channel_leak", re.compile(r"(Key\s*宝|K\s*宝)", re.IGNORECASE)),
    ("placeholder_leftover", re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")),
    ("nested_cn_parens", re.compile(r"（[^）]*（")),
    ("nested_en_parens", re.compile(r"\([^)]*\(")),
    ("double_space", re.compile(r"  +")),
    ("tab_char", re.compile(r"\t")),
]

RE_GROSS_PARTS = re.compile(
    r"基本实发\s*(\d+(?:\.\d{1,2})?)\s*元.*?绩效\s*(\d+(?:\.\d{1,2})?)\s*元"
    r".*?补贴\s*(\d+(?:\.\d{1,2})?)\s*元.*?应发\s*(\d+(?:\.\d{1,2})?)\s*元"
)
RE_DEDUCT = re.compile(
    r"扣除社保\s*(\d+(?:\.\d{1,2})?)\s*元[、,，]\s*个税\s*(-?\d+(?:\.\d{1,2})?)\s*元"
)
RE_NET = re.compile(r"(?<!基本)实发\s*(\d+(?:\.\d{1,2})?)\s*元")
CONFIRM_RE = re.compile(r"(回复确认|确认)")


def mask_card_numbers(text: str) -> str:
    return CARD_NUMBER_RE.sub(lambda m: f"****{m.group(0)[-4:]}", text)


def line_of_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, max(0, offset)) + 1


def to_cent(value: object) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValueError(f"金额不是有效数字: {value!r}") from None
    if not d.is_finite() or d != d.quantize(CENT):
        raise ValueError(f"金额必须精确到分: {value!r}")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def render_item(title: str, template: str, item: dict[str, Any]) -> str:
    return template.format(
        title=title,
        name=item.get("name", ""),
        amount=item.get("amount", ""),
        span=item.get("span", ""),
        detail=item.get("detail", ""),
    )


def _compile_forbid_entry(entry: Any, default_rule: str) -> tuple[str, re.Pattern[str]]:
    if isinstance(entry, str):
        raw = entry.strip()
        if not raw:
            raise ValueError(f"禁词正则不能为空 ({default_rule})")
        if "::" in raw:
            rule_name, pattern = raw.split("::", 1)
            rule = rule_name.strip() or default_rule
            pat = pattern
        else:
            rule, pat = default_rule, raw
        flags = 0
    elif isinstance(entry, dict):
        pat = str(entry.get("pattern") or "")
        if not pat:
            raise ValueError(f"禁词配置缺少 pattern ({default_rule})")
        rule = str(entry.get("rule") or default_rule).strip() or default_rule
        flags = re.IGNORECASE if entry.get("ignore_case") else 0
    else:
        raise ValueError(f"不支持的禁词配置类型: {type(entry).__name__}")

    try:
        return rule, re.compile(pat, flags)
    except re.error as exc:
        raise ValueError(f"禁词正则非法 ({rule}): {exc}") from None


def _load_structured_file(path: Path) -> Any:
    raw_text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".json":
        return json.loads(raw_text)
    if suffix in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError:
            raise RuntimeError("读取 YAML 禁词或私有配置需要 PyYAML；可改用 JSON 或先安装 PyYAML") from None
        return yaml.safe_load(raw_text)
    # Fallback: try JSON first, then YAML.
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        try:
            import yaml
        except ImportError:
            raise ValueError(f"无法按 JSON 解析配置文件，且未安装 PyYAML: {path}") from None
        return yaml.safe_load(raw_text)


def extract_forbid_entries(data: Any) -> list[Any]:
    if data is None:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if "forbid_patterns" in data:
            entries = data["forbid_patterns"]
            if entries is None:
                return []
            if not isinstance(entries, list):
                raise ValueError("forbid_patterns 必须是列表")
            return entries
        notify = data.get("notify")
        if isinstance(notify, dict) and "forbid_patterns" in notify:
            entries = notify["forbid_patterns"]
            if entries is None:
                return []
            if not isinstance(entries, list):
                raise ValueError("notify.forbid_patterns 必须是列表")
            return entries
        return []
    raise ValueError("禁词配置顶层必须是列表或包含 forbid_patterns / notify.forbid_patterns 的对象")


def load_forbid_patterns(
    *,
    regexes: list[str] | None = None,
    forbid_files: list[Path] | None = None,
    config_path: Path | None = None,
    require_config: bool = False,
) -> list[tuple[str, re.Pattern[str]]]:
    entries: list[Any] = []
    if config_path is not None:
        if config_path.is_file():
            cfg_data = _load_structured_file(config_path)
            entries.extend(extract_forbid_entries(cfg_data))
        elif require_config:
            raise FileNotFoundError(f"私有配置不存在: {config_path}")

    for fpath in forbid_files or []:
        if not fpath.is_file():
            raise FileNotFoundError(f"禁词文件不存在: {fpath}")
        fdata = _load_structured_file(fpath)
        extracted = extract_forbid_entries(fdata)
        entries.extend(extracted)

    for rx in regexes or []:
        entries.append(rx)

    compiled: list[tuple[str, re.Pattern[str]]] = []
    for idx, entry in enumerate(entries, 1):
        compiled.append(_compile_forbid_entry(entry, f"custom_forbid_{idx}"))
    return compiled


def lint_document(
    doc: dict[str, Any],
    *,
    source_amounts: dict[str, Any] | None = None,
    payroll_names: set[str] | None = None,
    forbid_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
    require_confirm: bool = True,
) -> tuple[int, dict[str, Any]]:
    if not isinstance(doc, dict):
        return 2, _error_payload("通知 JSON 顶层必须是对象")
    title = doc.get("title")
    template = doc.get("template")
    items = doc.get("items")
    if not isinstance(title, str) or not title or not isinstance(template, str) or not template:
        return 2, _error_payload("通知 JSON 缺少有效的 title / template")
    if not isinstance(items, list) or not items:
        return 2, _error_payload("通知 JSON 缺少非空 items 列表")

    names = [
        str(it.get("name", "")).strip()
        for it in items
        if isinstance(it, dict) and str(it.get("name", "")).strip()
    ]
    known_names = set(names) | {str(n).strip() for n in (payroll_names or set()) if str(n).strip()}
    custom_rules = list(forbid_patterns or [])
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = Decimal("0.00")

    def add_error(rule: str, target: str, line: int, detail: str) -> None:
        errors.append({
            "rule": rule,
            "target": target,
            "line": line,
            "detail": mask_card_numbers(detail),
        })

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            add_error("invalid_item", f"items[{idx}]", 0, "条目必须是对象")
            continue
        name = str(item.get("name", "")).strip()
        target = name or f"items[{idx}]"
        if not name:
            add_error("missing_name", target, 0, "缺少姓名")
            continue
        if name in seen:
            add_error("duplicate_name", target, 0, "重复收件人")
            continue
        seen.add(name)

        try:
            amt = to_cent(item.get("amount"))
        except ValueError as exc:
            add_error("invalid_amount", target, 0, str(exc))
            continue
        total += amt

        if source_amounts is not None:
            if name not in source_amounts:
                add_error("missing_source", target, 0, "源金额表无此人")
            else:
                try:
                    src_amt = to_cent(source_amounts[name])
                except ValueError as exc:
                    add_error("invalid_source", target, 0, str(exc))
                else:
                    if src_amt != amt:
                        add_error("source_mismatch", target, 0, f"通知 {amt} != 源金额 {src_amt}")

        try:
            text = render_item(title, template, item)
        except (KeyError, IndexError, ValueError) as exc:
            add_error("template_error", target, 0, f"模板渲染失败: {exc}")
            continue

        card_match = CARD_NUMBER_RE.search(text)
        if card_match:
            add_error(
                "card_number_leak",
                target,
                line_of_offset(text, card_match.start()),
                f"命中疑似银行卡号: ****{card_match.group(0)[-4:]}",
            )

        for rule, rx in BUILTIN_PATTERNS:
            m = rx.search(text)
            if m:
                add_error(rule, target, line_of_offset(text, m.start()), f"命中禁词/格式: {m.group(0)!r}")

        for rule, rx in custom_rules:
            m = rx.search(text)
            if m:
                add_error(rule, target, line_of_offset(text, m.start()), f"命中自定义禁词: {m.group(0)!r}")

        if text != text.rstrip():
            add_error(
                "trailing_whitespace",
                target,
                max(1, len(text.splitlines())),
                "正文末尾有多余空行或空格",
            )
        for ln, line in enumerate(text.splitlines(), 1):
            if line and line != line.strip():
                add_error("line_edge_space", target, ln, f"第 {ln} 行首尾含空格")

        if require_confirm and not CONFIRM_RE.search(text):
            add_error("missing_confirm_cta", target, 0, "正文缺少回复确认提示")

        scrubbed = text.replace(name, "")
        for other in sorted(known_names):
            if other != name and other in scrubbed:
                pos = scrubbed.find(other)
                add_error(
                    "other_employee_leak",
                    target,
                    line_of_offset(scrubbed, pos),
                    f"正文包含其他收件人姓名: {other}",
                )

        mg = RE_GROSS_PARTS.search(text)
        md = RE_DEDUCT.search(text)
        mn = RE_NET.findall(text)
        if mg:
            ba, pf, al, gr = (to_cent(x) for x in mg.groups())
            if ba + pf + al != gr:
                add_error(
                    "gross_math_error",
                    target,
                    line_of_offset(text, mg.start()),
                    f"基本实发 {ba} + 绩效 {pf} + 补贴 {al} != 应发 {gr}",
                )
            if md:
                ss, tx = (to_cent(x) for x in md.groups())
                if gr - ss - tx != amt:
                    add_error(
                        "net_math_error",
                        target,
                        line_of_offset(text, md.start()),
                        f"应发 {gr} - 社保 {ss} - 个税 {tx} = {gr - ss - tx} != 实发 {amt}",
                    )
        if mn and to_cent(mn[-1]) != amt:
            add_error("net_text_mismatch", target, 0, f"正文实发 {mn[-1]} != item.amount {amt}")

    payload = {
        "ok": len(errors) == 0,
        "gate": "salary-notice-lint",
        "mode": "strict",
        "metrics": {
            "count": len(items),
            "total_amount": f"{total:.2f}",
            "forbid_rules": len(custom_rules),
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
    }
    return (0 if not errors else 1), payload


def _error_payload(detail: str, target: str = "") -> dict[str, Any]:
    return {
        "ok": False,
        "gate": "salary-notice-lint",
        "mode": "strict",
        "metrics": {"count": 0, "total_amount": "0.00", "forbid_rules": 0, "errors": 1, "warnings": 0},
        "errors": [{"rule": "runtime_error", "target": target, "line": 0, "detail": mask_card_numbers(detail)}],
        "warnings": [],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("notices", type=Path, help="notice-YYYYMM.json 路径")
    ap.add_argument("--source-amounts", type=Path, help="可选：姓名->实发金额 JSON")
    ap.add_argument("--extra-names", nargs="*", default=[], help="可选：额外排查防泄漏的收件人姓名")
    ap.add_argument(
        "--forbid-regex",
        action="append",
        default=[],
        help="可选（可重复）：自定义禁词正则，支持 'rule_name::REGEX' 或纯 REGEX",
    )
    ap.add_argument(
        "--forbid-file",
        action="append",
        type=Path,
        default=[],
        help="可选（可重复）：自定义禁词列表文件（JSON/YAML）",
    )
    ap.add_argument(
        "--config",
        type=Path,
        default=None,
        help="可选：私有 config.yaml 路径（读取 notify.forbid_patterns；默认读 WEICOZ_SALARY_CONFIG 或 ~/.config/...）",
    )
    ap.add_argument("--no-config", action="store_true", help="不自动读取默认私有 config.yaml")
    ap.add_argument("--no-require-confirm", action="store_true", help="关闭回复确认 CTA 检查")
    ap.add_argument("--compact", action="store_true", help="输出单行紧凑 JSON")
    args = ap.parse_args(argv)

    try:
        doc = json.loads(args.notices.read_text(encoding="utf-8"))
        src = json.loads(args.source_amounts.read_text(encoding="utf-8")) if args.source_amounts else None
        if src is not None and not isinstance(src, dict):
            raise ValueError("--source-amounts 顶层必须是 JSON 对象")

        if args.no_config:
            cfg_path, require_cfg = None, False
        elif args.config is not None:
            cfg_path, require_cfg = args.config, True
        else:
            cfg_path, require_cfg = DEFAULT_CONFIG, False

        forbid_rules = load_forbid_patterns(
            regexes=args.forbid_regex,
            forbid_files=args.forbid_file,
            config_path=cfg_path,
            require_config=require_cfg,
        )
        code, payload = lint_document(
            doc,
            source_amounts=src,
            payroll_names=set(args.extra_names),
            forbid_patterns=forbid_rules,
            require_confirm=not args.no_require_confirm,
        )
    except Exception as exc:
        print(
            json.dumps(
                _error_payload(str(exc), str(args.notices)),
                ensure_ascii=False,
                indent=None if args.compact else 2,
            )
        )
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=None if args.compact else 2))
    return code


if __name__ == "__main__":
    sys.exit(main())
