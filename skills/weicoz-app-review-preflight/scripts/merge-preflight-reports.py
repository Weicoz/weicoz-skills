#!/usr/bin/env python3
"""
将多轨预审产物聚合为统一的 preflight-report.json 与 preflight-report.md（纯 Python 标准库）。

支持输入：
- --track1 <track1-uniapp-static.json>（uniapp-static-audit.py 产物，可选）
- --greenlight <track2-greenlight.json>（RevylAI/greenlight --format json 产物，按上游真实 schema 解析，可重复）
- --extra-findings <extra.json>（其他轨道整理的 findings JSON 数组或含 findings/tracks 的对象，可重复）
- --skeptic <skeptic.json>（阶段 3 Skeptic 反证裁决文件：剔除 false_positive 入 suppressed_fp_log，并将 confirmed 置 skeptic_verified=true）
- --out-dir <输出目录>（写出 preflight-report.json 与 preflight-report.md）
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any


SEVERITY_ORDER = {"blocker": 0, "likely": 1, "watch": 2}
VALID_STATUSES = {"confirmed", "unconfirmed"}
REQUIRED_FINDING_FIELDS = ("finding_id", "platform", "status", "severity", "title")

CANONICAL_TRACKS: list[tuple[str, list[str]]] = [
    ("track1_uniapp_static", ["uniapp-static-audit.py"]),
    ("track2_binary_preflight", ["RevylAI/greenlight", "devsemih inspect-build"]),
    ("track3_mobsf_static", ["MobSF"]),
    ("track4_asc_metadata", ["asc", "truongduy2611"]),
    ("track5_privacy_dynamic", ["DCloud/优测", "camille"]),
    ("track6_ui_visual_audit", ["Midscene.js", "weicoz-pinky-phone / mobile-mcp"]),
]

TRACK_ID_ALIASES = {
    "track2_binary_greenlight": "track2_binary_preflight",
}


def map_greenlight_severity(raw: str) -> str:
    val = (raw or "").strip().lower()
    if val in {"critical", "error", "blocker"}:
        return "blocker"
    if val in {"high", "likely"}:
        return "likely"
    return "watch"


def parse_greenlight_file(path: Path, file_index: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按 RevylAI/greenlight 上游真实 JSON schema 解析（internal/preflight/runner.go & cli/preflight.go）。"""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    is_android = False
    incomplete = False
    raw_items: list[Any] = []

    if isinstance(data, dict):
        is_android = bool(data.get("is_android") or data.get("android_artifact"))
        summary = data.get("summary")
        if isinstance(summary, dict):
            incomplete = bool(summary.get("incomplete"))
        found_list = False
        for key in ("findings", "results", "issues"):
            if isinstance(data.get(key), list):
                raw_items = data[key]
                found_list = True
                break
        if not found_list:
            incomplete = True
            print(
                f"警告：{path.name} 未包含 findings/results/issues 数组字段，已标记轨道 2 为未验证。",
                file=sys.stderr,
            )
    elif isinstance(data, list):
        raw_items = data
    else:
        incomplete = True
        print(
            f"警告：{path.name} 根节点不是 JSON 对象或数组（类型 {type(data).__name__}），已标记轨道 2 为未验证。",
            file=sys.stderr,
        )

    default_platform = "yingyongbao" if is_android else "app_store"
    id_tag = "apk" if is_android else "ipa"
    if file_index > 1:
        id_tag = f"{id_tag}{file_index}"

    out: list[dict[str, Any]] = []
    skipped_non_dict = 0
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            skipped_non_dict += 1
            continue
        sev = map_greenlight_severity(str(item.get("severity", "warn")))
        guideline = str(item.get("guideline") or item.get("rule") or item.get("id") or "App Store / Android 规范")
        file_loc = str(item.get("file") or item.get("location") or path.name)
        line_no = item.get("line")
        location = f"{file_loc}:{line_no}" if line_no else file_loc
        title = str(item.get("title") or item.get("detail") or item.get("message") or "greenlight 命中告警")
        reason = str(item.get("detail") or item.get("message") or item.get("description") or title)
        snippet = str(item.get("code") or item.get("snippet") or item.get("match") or "") or None
        raw_plat = str(item.get("platform") or "").strip().lower()
        if raw_plat in {"android", "play", "yingyongbao"}:
            platform = "yingyongbao"
        elif raw_plat in {"ios", "app_store", "appstore"}:
            platform = "app_store"
        else:
            platform = default_platform

        source_tag = str(item.get("source") or "greenlight")
        out.append(
            {
                "finding_id": f"GL-{id_tag}-{idx:03d}",
                "platform": platform,
                "guideline_ref": guideline,
                "status": "confirmed",
                "severity": sev,
                "source_tracks": ["track2_binary_preflight"],
                "title": title,
                "location": location,
                "reason": reason,
                "evidence": {
                    "snippet_or_field": snippet,
                    "screenshot": None,
                    "stack_or_log": None,
                    "repro_steps": [f"复核 {location} 与 greenlight 原始输出 {path.name}（source={source_tag}）"],
                },
                "skeptic_verified": False,
                "remediation": str(item.get("fix") or item.get("remediation") or "核对源码/成品包对应项并按对应平台条款修复。"),
                "manual_check_if_unconfirmed": None,
            }
        )

    if skipped_non_dict:
        print(
            f"警告：{path.name} 中有 {skipped_non_dict} 条非 JSON 对象条目已跳过，请检查原始 greenlight 输出格式。",
            file=sys.stderr,
        )

    track_record = {
        "track_id": "track2_binary_preflight",
        "tools": ["RevylAI/greenlight"],
        "work_status": "已完成",
        "verify_status": "未验证" if incomplete else "已验证",
        "note": (
            f"导入 {path.name}（原始命中 {len(out)} 条；summary.incomplete=true，扫描不完整，需补查）"
            if incomplete
            else f"导入 {path.name}（原始命中 {len(out)} 条，均标待 Skeptic 核验）"
        ),
    }
    return out, track_record


def validate_extra_finding(item: Any, source_name: str, idx: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"{source_name} 第 {idx} 条 finding 不是 JSON 对象")
    missing = [k for k in REQUIRED_FINDING_FIELDS if not item.get(k)]
    if missing:
        raise ValueError(f"{source_name} 第 {idx} 条 finding 缺少必填字段: {', '.join(missing)}")
    status = str(item["status"]).strip()
    if status not in VALID_STATUSES:
        raise ValueError(
            f"{source_name} 第 {idx} 条 finding 的 status 非法（{item['status']!r}），仅允许 confirmed 或 unconfirmed"
        )
    severity = str(item["severity"]).strip()
    if severity not in SEVERITY_ORDER:
        raise ValueError(
            f"{source_name} 第 {idx} 条 finding 的 severity 非法（{item['severity']!r}），仅允许 blocker、likely 或 watch"
        )
    cleaned = dict(item)
    cleaned["status"] = status
    cleaned["severity"] = severity
    return cleaned


def merge_findings(all_findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    order: list[tuple[str, str, str]] = []
    for f in all_findings:
        key = (
            str(f.get("platform", "both")),
            str(f.get("location", "")).strip().lower(),
            str(f.get("title", "")).strip().lower(),
        )
        if key not in merged:
            merged[key] = dict(f)
            merged[key]["source_tracks"] = list(dict.fromkeys(f.get("source_tracks") or []))
            order.append(key)
        else:
            existing = merged[key]
            existing["source_tracks"] = list(
                dict.fromkeys((existing.get("source_tracks") or []) + (f.get("source_tracks") or []))
            )
            # confirmed 优先于 unconfirmed，避免合并结果依赖输入顺序
            if existing.get("status") != "confirmed" and f.get("status") == "confirmed":
                existing["status"] = "confirmed"
            if SEVERITY_ORDER.get(str(f.get("severity", "watch")), 2) < SEVERITY_ORDER.get(
                str(existing.get("severity", "watch")), 2
            ):
                existing["severity"] = f["severity"]
            if not f.get("skeptic_verified", False):
                existing["skeptic_verified"] = False
    result = [merged[k] for k in order]
    result.sort(
        key=lambda x: (
            0 if x.get("status") == "confirmed" else 1,
            SEVERITY_ORDER.get(str(x.get("severity", "watch")), 2),
            str(x.get("finding_id", "")),
        )
    )
    return result


VALID_SKEPTIC_VERDICTS = {"false_positive", "confirmed"}


def parse_skeptic_rules(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    rules: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, entry in enumerate(raw, start=1):
            if not isinstance(entry, dict) or not entry.get("verdict"):
                raise ValueError(f"{path.name} 第 {idx} 条 Skeptic 裁决缺少 verdict")
            verdict = str(entry["verdict"]).strip().lower()
            if verdict not in VALID_SKEPTIC_VERDICTS:
                raise ValueError(
                    f"{path.name} 第 {idx} 条 Skeptic 裁决 verdict 非法（{entry['verdict']!r}），仅允许 false_positive 或 confirmed"
                )
            rules.append(entry)
    elif isinstance(raw, dict):
        for key, val in raw.items():
            if not isinstance(val, dict) or not val.get("verdict"):
                raise ValueError(f"{path.name} 键 {key} 缺少 verdict")
            verdict = str(val["verdict"]).strip().lower()
            if verdict not in VALID_SKEPTIC_VERDICTS:
                raise ValueError(
                    f"{path.name} 键 {key} 的 verdict 非法（{val['verdict']!r}），仅允许 false_positive 或 confirmed"
                )
            entry = dict(val)
            if isinstance(entry.get("match"), dict):
                match_copy = dict(entry["match"])
                existing_fid = match_copy.get("finding_id")
                if existing_fid and str(existing_fid).strip() != str(key).strip():
                    raise ValueError(
                        f"{path.name} 键 {key} 与 match.finding_id={existing_fid!r} 冲突"
                    )
                match_copy["finding_id"] = key
                entry["match"] = match_copy
            else:
                entry.setdefault("finding_id", key)
            rules.append(entry)
    else:
        raise ValueError(f"{path.name} 必须为 JSON 数组或对象")
    return rules


def matches_skeptic_rule(finding: dict[str, Any], rule: dict[str, Any]) -> bool:
    match_obj = rule.get("match") if isinstance(rule.get("match"), dict) else rule
    fid = match_obj.get("finding_id")
    loc = match_obj.get("location")
    title = match_obj.get("title")
    if not any((fid, loc, title)):
        return False
    if fid and str(finding.get("finding_id", "")).strip() != str(fid).strip():
        return False
    if loc and str(finding.get("location", "")).strip().lower() != str(loc).strip().lower():
        return False
    if title and str(finding.get("title", "")).strip().lower() != str(title).strip().lower():
        return False
    return True


def apply_skeptic(
    findings: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    suppressed_fp: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not rules:
        return findings, suppressed_fp
    rule_hit_counts = [0] * len(rules)
    kept: list[dict[str, Any]] = []
    out_fp = list(suppressed_fp)
    for finding in findings:
        matched_idx = next((idx for idx, r in enumerate(rules) if matches_skeptic_rule(finding, r)), None)
        if matched_idx is None:
            kept.append(finding)
            continue
        rule_hit_counts[matched_idx] += 1
        matched_rule = rules[matched_idx]
        verdict = str(matched_rule.get("verdict", "")).strip().lower()
        reason = str(matched_rule.get("reason") or "经 Skeptic 反证裁决")
        if verdict == "false_positive":
            out_fp.append(
                {
                    "tool": ", ".join(finding.get("source_tracks") or ["unknown"]),
                    "raw_rule": f"{finding.get('finding_id', '')} {finding.get('guideline_ref', '')}".strip(),
                    "location": str(finding.get("location", "")),
                    "dismiss_reason": reason,
                }
            )
            continue
        updated = dict(finding)
        if verdict == "confirmed":
            updated["skeptic_verified"] = True
            if matched_rule.get("severity") in SEVERITY_ORDER:
                updated["severity"] = matched_rule["severity"]
        kept.append(updated)
    for idx, count in enumerate(rule_hit_counts, start=1):
        verdict = str(rules[idx - 1].get("verdict", "")).strip().lower()
        if count == 0:
            print(f"警告：第 {idx} 条 Skeptic 规则未匹配任何 finding，请检查 finding_id/location 是否拼写有误或已被去重。", file=sys.stderr)
        elif count > 1:
            if verdict == "false_positive":
                raise ValueError(
                    f"拒绝批量抑制：第 {idx} 条 false_positive Skeptic 规则同时命中了 {count} 条 finding，请补充 finding_id 或 location 精确限定单条。"
                )
            print(f"警告：第 {idx} 条 Skeptic 规则匹配了 {count} 条 finding，建议补充 finding_id 或 location 精确收窄。", file=sys.stderr)
    return kept, out_fp


def build_complete_tracks(raw_tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    extra_order: list[str] = []
    for t in raw_tracks:
        if not isinstance(t, dict):
            continue
        tid = TRACK_ID_ALIASES.get(str(t.get("track_id", "")), str(t.get("track_id", "")))
        if not tid:
            continue
        rec = dict(t)
        rec["track_id"] = tid
        if tid in by_id:
            prev = by_id[tid]
            prev["tools"] = list(dict.fromkeys((prev.get("tools") or []) + (rec.get("tools") or [])))
            if prev.get("verify_status") == "未验证" or rec.get("verify_status") == "未验证":
                prev["verify_status"] = "未验证"
            prev["note"] = f"{prev.get('note', '')}; {rec.get('note', '')}".strip("; ")
        else:
            by_id[tid] = rec
            if tid not in {ct[0] for ct in CANONICAL_TRACKS}:
                extra_order.append(tid)

    final_tracks: list[dict[str, Any]] = []
    for tid, default_tools in CANONICAL_TRACKS:
        if tid in by_id:
            final_tracks.append(by_id[tid])
        else:
            final_tracks.append(
                {
                    "track_id": tid,
                    "tools": list(default_tools),
                    "work_status": "跳过",
                    "verify_status": "未验证",
                    "note": "未提供该轨道产物",
                }
            )
    for tid in extra_order:
        final_tracks.append(by_id[tid])
    return final_tracks


def render_markdown(report: dict[str, Any]) -> str:
    meta = report.get("run_meta") or {}
    summary = report.get("summary") or {}
    lines = [
        f"# 上架预审全量报告（{meta.get('project_name', 'app')}）",
        "",
        f"- **总判定**：`{summary.get('verdict', 'NEEDS_REVIEW')}`（`blocker={summary.get('blocker_count', 0)}`，`likely={summary.get('likely_count', 0)}`，`watch={summary.get('watch_count', 0)}`，`unconfirmed={summary.get('unconfirmed_count', 0)}`，`已过滤误报={summary.get('suppressed_false_positives', 0)}`）",
        f"- **框架与平台**：`{meta.get('framework', 'uni-app')}` / `{', '.join(meta.get('platforms') or [])}` / 打包方式：`{meta.get('build_mode', 'cloud')}`",
        f"- **生成时间**：{meta.get('timestamp', '')}",
        "",
        "## 轨道执行与验证矩阵",
        "",
        "| 轨道 | 工具 | 工作状态 | 验证状态 | 说明 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for t in report.get("tracks") or []:
        tools = ", ".join(t.get("tools") or [])
        lines.append(
            f"| {t.get('track_id', '')} | {tools} | {t.get('work_status', '')} | {t.get('verify_status', '')} | {t.get('note', '')} |"
        )

    def emit_group(heading: str, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        lines.extend(["", f"## {heading}（{len(items)}）", ""])
        for item in items:
            sv = "已反证" if item.get("skeptic_verified") else "待 Skeptic 核验"
            lines.append(
                f"### [{item.get('finding_id', 'N/A')}] {item.get('title', '')}（`{item.get('platform', 'both')}` / `{sv}`）"
            )
            lines.append(f"- **条款依据**：{item.get('guideline_ref', '')}")
            lines.append(f"- **定位**：`{item.get('location', '')}`（来源：`{', '.join(item.get('source_tracks') or [])}`）")
            lines.append(f"- **具体原因**：{item.get('reason', '')}")
            ev = item.get("evidence") or {}
            if ev.get("snippet_or_field"):
                lines.append(f"- **硬证据**：`{ev['snippet_or_field']}`")
            if ev.get("screenshot"):
                lines.append(f"- **截图证据**：`{ev['screenshot']}`")
            if ev.get("stack_or_log"):
                lines.append(f"- **调用栈/日志**：`{ev['stack_or_log']}`")
            lines.append(f"- **修复动作**：{item.get('remediation', '')}")
            if item.get("manual_check_if_unconfirmed"):
                lines.append(f"- **人工确认方法**：{item['manual_check_if_unconfirmed']}")
            lines.append("")

    findings = report.get("findings") or []
    emit_group("阻断项（blocker）", [f for f in findings if f.get("status") == "confirmed" and f.get("severity") == "blocker"])
    emit_group("高风险项（likely）", [f for f in findings if f.get("status") == "confirmed" and f.get("severity") == "likely"])
    emit_group("观察项（watch）", [f for f in findings if f.get("status") == "confirmed" and f.get("severity") == "watch"])
    emit_group("未确认项（unconfirmed）", [f for f in findings if f.get("status") == "unconfirmed"])

    fps = report.get("suppressed_fp_log") or []
    if fps:
        lines.extend(["## Skeptic 已过滤误报记录", ""])
        for fp in fps:
            lines.append(
                f"- **{fp.get('tool', '')}** `{fp.get('location', '')}`（{fp.get('raw_rule', '')}）：{fp.get('dismiss_reason', '')}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="聚合多轨上架预审结果并输出统一 JSON 与 Markdown 报告")
    parser.add_argument("--track1", help="轨道 1 uniapp-static-audit.py 输出 JSON")
    parser.add_argument("--greenlight", action="append", default=[], help="轨道 2 greenlight JSON（可重复，如 ipa + apk）")
    parser.add_argument("--extra-findings", action="append", default=[], help="其他轨道整理的 findings JSON（可重复）")
    parser.add_argument("--skeptic", action="append", default=[], help="阶段 3 Skeptic 反证裁决 JSON（可重复）")
    parser.add_argument("--out-dir", required=True, help="最终 preflight-report.json / .md 输出目录")
    args = parser.parse_args()

    base_meta: dict[str, Any] = {
        "timestamp": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "project_name": "app",
        "framework": "uni-app",
        "build_mode": "cloud",
        "platforms": ["app_store", "yingyongbao"],
        "artifacts_scanned": {},
    }
    raw_tracks: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []
    suppressed_fp: list[dict[str, Any]] = []
    skeptic_rules: list[dict[str, Any]] = []

    try:
        if args.track1:
            t1_path = Path(args.track1).expanduser()
            t1 = json.loads(t1_path.read_text(encoding="utf-8-sig"))
            if not isinstance(t1, dict):
                raise ValueError(f"{t1_path.name} 根节点必须是 JSON 对象")
            if isinstance(t1.get("run_meta"), dict):
                base_meta.update(t1["run_meta"])
            for list_field in ("tracks", "findings", "suppressed_fp_log"):
                val = t1.get(list_field)
                if val is not None:
                    if not isinstance(val, list):
                        raise ValueError(f"{t1_path.name} 字段 {list_field} 必须是 JSON 数组")
                    for idx, elem in enumerate(val, start=1):
                        if not isinstance(elem, dict):
                            raise ValueError(f"{t1_path.name} 字段 {list_field} 第 {idx} 条元素必须是 JSON 对象")
            raw_tracks.extend(t1.get("tracks") or [])
            all_findings.extend(t1.get("findings") or [])
            suppressed_fp.extend(t1.get("suppressed_fp_log") or [])

        for file_idx, gl_path_str in enumerate(args.greenlight, start=1):
            gl_path = Path(gl_path_str).expanduser()
            gl_items, gl_track = parse_greenlight_file(gl_path, file_index=file_idx)
            all_findings.extend(gl_items)
            raw_tracks.append(gl_track)

        for extra_str in args.extra_findings:
            ep = Path(extra_str).expanduser()
            extra = json.loads(ep.read_text(encoding="utf-8-sig"))
            if isinstance(extra, list):
                for idx, item in enumerate(extra, start=1):
                    all_findings.append(validate_extra_finding(item, ep.name, idx))
            elif isinstance(extra, dict):
                for list_field in ("findings", "tracks", "suppressed_fp_log"):
                    val = extra.get(list_field)
                    if val is not None and not isinstance(val, list):
                        raise ValueError(f"{ep.name} 字段 {list_field} 必须是 JSON 数组")
                for idx, item in enumerate(extra.get("findings") or [], start=1):
                    all_findings.append(validate_extra_finding(item, ep.name, idx))
                for list_field in ("tracks", "suppressed_fp_log"):
                    for idx, elem in enumerate(extra.get(list_field) or [], start=1):
                        if not isinstance(elem, dict):
                            raise ValueError(f"{ep.name} 字段 {list_field} 第 {idx} 条元素必须是 JSON 对象")
                raw_tracks.extend(extra.get("tracks") or [])
                suppressed_fp.extend(extra.get("suppressed_fp_log") or [])
            else:
                raise ValueError(f"{ep.name} 根节点必须是 JSON 数组或对象")

        for sk_str in args.skeptic:
            skeptic_rules.extend(parse_skeptic_rules(Path(sk_str).expanduser()))

        merged = merge_findings(all_findings)
        merged, suppressed_fp = apply_skeptic(merged, skeptic_rules, suppressed_fp)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    tracks = build_complete_tracks(raw_tracks)
    has_unverified_or_skipped_track = any(
        t.get("work_status") == "跳过" or t.get("verify_status") != "已验证" for t in tracks
    )

    confirmed = [f for f in merged if f.get("status") == "confirmed"]
    blockers = sum(1 for f in confirmed if f.get("severity") == "blocker")
    likelies = sum(1 for f in confirmed if f.get("severity") == "likely")
    watches = sum(1 for f in confirmed if f.get("severity") == "watch")
    unconfirmed = sum(1 for f in merged if f.get("status") == "unconfirmed")
    verdict = (
        "BLOCKED"
        if blockers > 0
        else ("NEEDS_REVIEW" if (likelies > 0 or unconfirmed > 0 or has_unverified_or_skipped_track) else "READY")
    )

    report = {
        "run_meta": base_meta,
        "tracks": tracks,
        "summary": {
            "verdict": verdict,
            "blocker_count": blockers,
            "likely_count": likelies,
            "watch_count": watches,
            "unconfirmed_count": unconfirmed,
            "suppressed_false_positives": len(suppressed_fp),
        },
        "findings": merged,
        "suppressed_fp_log": suppressed_fp,
    }

    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "preflight-report.json"
    md_path = out_dir / "preflight-report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    print(f"MERGED VERDICT={verdict} findings={len(merged)} suppressed={len(suppressed_fp)} json={json_path} md={md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
