#!/usr/bin/env python3
"""prose-creep-lint.py — Anti-Prose-Creep Meta-Lint for Skill & Reference Markdown.

Detects deterministic, machine-checkable post-execution checklists and assertions
that creep back into natural-language prose instead of delegating to a CLI gate.

Unified JSON contract (docs/lint-contract.md):
  stdout: {
    "ok": bool,
    "gate": "prose-creep-lint",
    "mode": "warn" | "error",
    "metrics": {...},
    "errors": [{"rule", "target", "line", "detail", "excerpt"}],
    "warnings": [{"rule", "target", "line", "detail", "excerpt"}]
  }
  exit: 0 = pass (or warn mode), 1 = blocked (error mode with findings), 2 = usage/runtime error
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

GATE_NAME = "prose-creep-lint"
SKIP_DIRS: frozenset[str] = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})

# ---------------------------------------------------------------------------
# Directive & Structure Patterns
# ---------------------------------------------------------------------------
RULE_INDEX_DIRECTIVE_RE = re.compile(r"<!--\s*rule-index\s*:\s*readonly\s*-->", re.IGNORECASE)
RULE_INDEX_END_RE = re.compile(r"<!--\s*/rule-index\s*-->", re.IGNORECASE)
HUMAN_GATE_TAG_RE = re.compile(r"<!--\s*human-gate(?:\s*:\s*(.*?))?\s*-->", re.IGNORECASE)
HTML_COMMENT_INLINE_RE = re.compile(r"<!--.*?-->")

_INVALID_HUMAN_GATE_REASONS: frozenset[str] = frozenset(
    {"", "-", "--", "...", "none", "null", "n/a", "na", "todo", "tbd", "wip", "skip", "ignore", "空", "无"}
)
MEANINGFUL_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*$")
INLINE_CODE_SPAN_RE = re.compile(r"`[^`]*`")
YAML_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:")
YAML_HEADING_RE = re.compile(r"^#+\s")

TABLE_SEP_RE = re.compile(r"^\|[\s:\-|]+\|$")
LIST_ITEM_RE = re.compile(r"^(?P<indent>[ \t]*)(?:[-*+]|\d+[.)])\s+(?P<body>.+)$")
HEADING_RE = re.compile(r"^#{1,6}\s+")
CHANGELOG_ENTRY_RE = re.compile(r"^(?:[-*+]\s+)?\*\*v\d+\.\d+(?:\.\d+)?\b")

# Navigation / routing / read-only rule-index table signals
NAV_REF_CELL_RE = re.compile(
    r"(?:\[`?(?:references|scripts|skills)/[^\]]+\]\(|`(?:references|scripts)/[A-Za-z0-9._/-]+`|\(\./[A-Za-z0-9._/-]+\.md\))"
)
MANUAL_TABLE_HEADER_RE = re.compile(r"(?:手工|人工|核对|检查|自检|步骤|校验|核验|验收|清单|排查|复核)")
READONLY_TABLE_HEADER_RE = re.compile(
    r"(?:"
    r"(?:rule[\s_-]*id|规则\s*id|规则编号).*(?:门禁命令|触发阶段|级别|命令|gate|command)"
    r"|(?:子命令|环境变量|脚本类别|字段|参数|分类).*(?:职责|用途|说明|备注|退出码)"
    r"|(?:场景\s*/\s*何时读取|何时读取).*(?:文档|核心内容)"
    r"|(?:不变量|冲突类别).*(?:验证方法|说明|结论)"
    r"|(?:版本|skill).*(?:说明|变更)"
    r")",
    re.IGNORECASE,
)

# Short CLI gate pointer whitelist (requires executable invocation form, not isolated keywords)
CLI_GATE_CMD_RE = re.compile(
    r"(?:"
    r"`[^`]*(?:"
    r"\b(?:e7ctl|apctl|spctl|gf2ctl)\s+[a-z][a-z0-9_-]*(?:\s+[^`]+)?"
    r"|\b(?:post-gate|regear-lint|verify-live-apply|regear-report|ledger-audit|dim-explore|sync-aes|batch-enhance|clean-bag|clean-vault|smart-clean)\s+--[a-z0-9-]+"
    r"|\b(?:skill-budget-lint\.py|prose-creep-lint\.py|agents-md-lint\.py|validate-skills\.sh|research_ux_lint\.mjs|pbz_lint_guide\.py)\s+[^\s`]+"
    r"|\bscripts/(?:e7_cli\.py|prose-creep-lint\.py|skill-budget-lint\.py|agents-md-lint\.py|validate-skills\.sh)\s+[^\s`]+"
    r"|\b(?:python3?|bash|sh)\s+(?:[^\s`]*/[^\s`]*(?:lint|verify|audit|gate|check)[^\s`]*|[^\s`]*scripts/[^\s`]+|[^\s`]*(?:lint|verify|audit|gate|check)[^\s`]*\.(?:py|sh|mjs|ps1)\b)"
    r"|\bnode\s+(?:--check|--test|[^\s`]*/[^\s`]*(?:lint|verify|audit|gate|check)[^\s`]*|[^\s`]*(?:lint|verify|audit|gate|check)[^\s`]*\.(?:mjs|cjs|js)\b)"
    r"|(?:(?:\b[a-z][a-z0-9_-]*ctl|(?:^|(?<=[\s`]))[^\s`]*/[a-z0-9_.-]+|\b[a-z0-9_.-]+\.(?:py|sh|mjs|cjs|js|ps1))\s+(?:[a-z0-9_-]+\s+)?--(?:strict-exit|emit-receipt|verify-receipt|list-rules|tracked-only|plan-dir|repo-dir)\b)"
    r")[^`]*`"
    r"|\b(?:e7ctl|apctl|spctl|gf2ctl)\s+[a-z][a-z0-9_-]+\s+--[a-z0-9-]+"
    r"|\b(?:regear-lint|verify-live-apply|regear-report|ledger-audit|post-gate)\s+--[a-z0-9-]+"
    r")",
    re.IGNORECASE,
)
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
MAX_CLI_POINTER_PROSE_CHARS = 120
MAX_CLI_BACKTICK_CJK_CHARS = 12

# Explicit manual-checklist phrasing that disqualifies CLI-pointer exemption
EXPLICIT_MANUAL_PHRASE_RE = re.compile(
    r"(?:手工|人工)(?:逐项|逐条|逐一)?(?:核对|检查|核验|校验|验算|比对|排查|扫描)"
    r"|(?:逐项|逐条|逐一)(?:核对|检查|核验|校验|比对)(?:以下|下列|如下|全部|所有)"
)

# ---------------------------------------------------------------------------
# Detector 1: PROSE-CREEP-001 (Manual Post-Check Ceremony Checklist)
# ---------------------------------------------------------------------------
CREEP_001_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "manual_post_checklist",
        re.compile(
            r"(?:执行后|交付前|提交前|落盘后|完成后|合并前|发送前|换装前|发布前|输出前|收尾前|收尾时|配装完成后)"
            r".{0,12}(?:必须|须|请|务必|应)?(?:逐项|逐条|手工|人工|依次|逐一)"
            r"(?:检查|核对|核验|校验|验证|比对|确认|复核)"
        ),
    ),
    (
        "manual_following_items",
        re.compile(
            r"(?:人工|手工)(?:逐项|逐条|逐一)?(?:核对|检查|核验|校验|验算|比对|排查)(?:以下|下列|如下|全部|所有|每一项|每项)"
            r"|(?:逐项|逐条|逐一)(?:核对|检查|核验|校验|比对)(?:以下|下列|如下|全部|所有)"
        ),
    ),
    (
        "confirm_all_fields_list",
        re.compile(
            r"(?:必须|务必|请|应)?(?:确认|核实|检查|核对)(?:以下|下列|如下)(?:全部|所有|各项|每一项)?(?:字段|项目|清单|检查项|核对项|条件|状态|指标|结果)"
        ),
    ),
    (
        "manual_checklist_title",
        re.compile(
            r"(?:执行后|交付前|落盘后|提交前)(?:必做|必须|强制)?(?:手工|人工)(?:检查清单|核对清单|自检清单|复核清单)"
        ),
    ),
)

# ---------------------------------------------------------------------------
# Detector 2: PROSE-CREEP-002 (Machine-Checkable Deterministic Assertion in Prose)
# ---------------------------------------------------------------------------
IMPERATIVE_VERIFY_RE = re.compile(
    r"(?:必须|严禁|绝不|不得|务必|强制|一律|缺一不可|手工|人工|逐项|逐条|逐一|逐件|逐槽|核对|核验|校验|验算|比对|排查|扫描|检查|确认|确保|拦截)"
)

CREEP_002_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "json_schema_or_exitcode_assertion",
        re.compile(
            r"(?:"
            r"(?:核对|核验|校验|检查|确认|比对|验证|篡改|洗白)[^。；;！!？?]{0,24}"
            r"(?:JSON\s*字段|audit_gate\.ok|REGEAR_AUDIT\.ok|LEDGER_AUDIT|artifacts_plan|plan_summary|"
            r"live_execution_manifest|safe_free_fodders|raw_eq|plan_eq|limitBreak|schema_version|"
            r"runs\.jsonl|</script>|内联\s*JS|HTML\s*内联脚本)"
            r"|(?:手工|人工|逐项|逐条|必须|务必)?(?:核对|核验|校验|检查|比对)[^。；;，,！!？?]{0,12}(?:退出码|exit[_\s]?code|日志字段|JSON\s*字段|sha256)"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "privacy_literal_manual_scan",
        re.compile(
            r"(?:核对|检查|扫描|排查|核验|校验)[^。；;！!？?]{0,28}"
            r"(?:隐私字面量|隐私字符串|敏感字面量|私网\s*IP|私有\s*IP|内网\s*IP|真实用户路径|宿主机路径|用户目录路径|"
            r"Bearer\s*Token|账号\s*UID|游民\s*UID|SteamID|隐私信息|敏感信息)",
            re.IGNORECASE,
        ),
    ),
    (
        "numeric_panel_or_accounting_assertion",
        re.compile(
            r"(?:核对|核验|校验|验算|检查|比对|复核)[^。；;！!？?]{0,28}"
            r"(?:8\s*维面板|面板[^。；;，,]{0,12}非零|面板差值|属性[^。；;，,]{0,8}退化|_eff_base|神器白字|白字[^。；;，,]{0,8}一致|白字[^。；;，,]{0,8}污染|"
            r"双项卸装费|神器卸装费|50k/25k/10k|50k/25k/5k|net_total_gs_delta|min_reserve|"
            r"level\s*==\s*0|0\s*冲突|0\s*错配|0\s*穿戴|15\s*(?:项|条)[^。；;，,]{0,8}(?:规范|配装)|"
            r"旧版本[^。；;，,]{0,8}残留|过期版本号|跨文件(?:数字|数值|字段|统计|内容)?一致|单源(?:派生|一致))",
            re.IGNORECASE,
        ),
    ),
    (
        "file_existence_or_readback_assertion",
        re.compile(
            r"(?:检查|核对|核验|校验|比对|验证|遗漏)[^。；;！!？?]{0,28}"
            r"(?:文件是否齐全|文件是否存在|文件齐全|输出文件非空|文件非空|目录非空|抓包回读|装备槽位|是否漏穿|漏穿或误卸|误卸|"
            r"神器归属|limitBreak[^。；;，,]{0,8}0\s*变|PvE\s*16[^。；;，,]{0,8}锁|PvE\s*保护名单[^。；;，,]{0,8}变动|保管箱[^。；;，,]{0,8}穿戴|跨角色[^。；;，,]{0,8}重复)",
            re.IGNORECASE,
        ),
    ),
    (
        "inline_code_formula_assertion",
        re.compile(
            r"(?:raw_eq\s*(?:is|=)+\s*None|plan_eq\s*(?:is|=)+\s*None|level\s*==\s*0|"
            r"net_total_gs_delta\s*>=\s*0|audit_gate\.ok\s*==\s*true|REGEAR_AUDIT\.ok)",
            re.IGNORECASE,
        ),
    ),
)

DETERMINISTIC_ASSERTION_TARGET_RE = re.compile(
    r"(?:"
    r"JSON\s*字段|audit_gate\.ok|REGEAR_AUDIT\.ok|LEDGER_AUDIT|artifacts_plan|plan_summary|"
    r"live_execution_manifest|safe_free_fodders|raw_eq|plan_eq|limitBreak|schema_version|"
    r"runs\.jsonl|</script>|内联\s*JS|HTML\s*内联脚本|退出码|exit[_\s]?code|日志字段|sha256|"
    r"隐私字面量|隐私字符串|敏感字面量|私网\s*IP|私有\s*IP|内网\s*IP|真实用户路径|宿主机路径|用户目录路径|"
    r"Bearer\s*Token|账号\s*UID|游民\s*UID|SteamID|"
    r"8\s*维面板|面板[^。；;，,]{0,8}非零|面板差值|_eff_base|神器白字|"
    r"双项卸装费|神器卸装费|50k/25k/10k|50k/25k/5k|net_total_gs_delta|min_reserve|level\s*==\s*0|"
    r"文件是否齐全|文件是否存在|文件齐全|输出文件非空|文件非空|目录非空|抓包回读|装备槽位|漏穿或误卸|神器归属|"
    r"PvE\s*16[^。；;，,]{0,6}锁|PvE\s*保护名单"
    r")",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Detector 3: PROSE-CREEP-003 (Consecutive Imperative Post-Check Prose Block)
# ---------------------------------------------------------------------------
BLOCK_CHECK_ITEM_RE = re.compile(
    r"(?:"
    r"(?:必须|务必|应|请)(?:检查|核实|核对|核验|校验|确认|比对|扫描|验算|排查)"
    r"|(?:严禁|不得|绝不|切忌|不可)(?:遗漏|跳过|漏掉|漏算|篡改|洗白|出现|包含|残留|误拆|误删|混入)"
    r"|(?:核对|核验|校验|检查|确认).{0,20}(?:一致|无误|齐全|非空|为\s*0|归零|无残留|无冲突|无泄露|达标|不为空|未变更|未篡改)"
    r")"
)
MIN_CONSECUTIVE_BLOCK_ITEMS = 3


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Finding:
    rule: str
    target: str
    line: int
    detail: str
    excerpt: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "target": self.target,
            "line": self.line,
            "detail": self.detail,
            "excerpt": self.excerpt,
        }


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------
def _ensure_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def _parse_human_gate_directive(text: str) -> tuple[bool, bool, str]:
    """Return (has_tag, is_valid, reason)."""
    m = HUMAN_GATE_TAG_RE.search(text)
    if not m:
        return False, False, ""
    reason = (m.group(1) or "").strip()
    meaningful_chars = MEANINGFUL_CHAR_RE.findall(reason)
    normalized_meaningful = "".join(meaningful_chars).lower()
    is_valid = (
        len(meaningful_chars) >= 2
        and reason.lower() not in _INVALID_HUMAN_GATE_REASONS
        and normalized_meaningful not in _INVALID_HUMAN_GATE_REASONS
    )
    return True, is_valid, reason


def _matches_creep_001(text: str) -> bool:
    return any(pat.search(text) for _sub_name, pat in CREEP_001_PATTERNS)


def _count_creep_002_assertions(text: str) -> int:
    if not (IMPERATIVE_VERIFY_RE.search(text) or "raw_eq" in text or "net_total_gs_delta" in text):
        return 0
    total = 0
    for _sub_name, pat in CREEP_002_PATTERNS:
        total += sum(1 for _ in pat.finditer(text))
    return total


def _count_deterministic_targets(text: str) -> int:
    if not (IMPERATIVE_VERIFY_RE.search(text) or "raw_eq" in text or "net_total_gs_delta" in text):
        return 0
    return sum(1 for _ in DETERMINISTIC_ASSERTION_TARGET_RE.finditer(text))


def _matches_creep_002(text: str) -> bool:
    return _count_creep_002_assertions(text) > 0


def _is_short_cli_pointer(line_without_comments: str) -> bool:
    matches = list(CLI_GATE_CMD_RE.finditer(line_without_comments))
    if not matches:
        return False
    # Reject any inline backtick span smuggling manual phrases, CREEP-001, or long Chinese prose
    for span in INLINE_CODE_SPAN_RE.findall(line_without_comments):
        if (
            EXPLICIT_MANUAL_PHRASE_RE.search(span)
            or _matches_creep_001(span)
            or len(CJK_CHAR_RE.findall(span)) > MAX_CLI_BACKTICK_CJK_CHARS
        ):
            return False
    has_clean_cli_match = False
    for m in matches:
        seg = m.group(0)
        if (
            not EXPLICIT_MANUAL_PHRASE_RE.search(seg)
            and not _matches_creep_001(seg)
            and not _matches_creep_002(seg)
            and len(CJK_CHAR_RE.findall(seg)) <= MAX_CLI_BACKTICK_CJK_CHARS
        ):
            has_clean_cli_match = True
            break
    if not has_clean_cli_match:
        return False
    prose_without_backticks = INLINE_CODE_SPAN_RE.sub("", line_without_comments).strip()
    non_cli_text = CLI_GATE_CMD_RE.sub("", line_without_comments).strip()
    if EXPLICIT_MANUAL_PHRASE_RE.search(line_without_comments) or EXPLICIT_MANUAL_PHRASE_RE.search(non_cli_text):
        return False
    # Guard against bloated multi-assertion prose paragraphs smuggling a CLI command
    if len(prose_without_backticks) > MAX_CLI_POINTER_PROSE_CHARS:
        return False
    if _matches_creep_001(non_cli_text) or _matches_creep_001(prose_without_backticks):
        return False
    if _count_creep_002_assertions(non_cli_text) >= 2 or _count_deterministic_targets(non_cli_text) >= 2:
        return False
    return True


def _is_table_row(stripped: str) -> bool:
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _strip_comments(line: str) -> str:
    return HTML_COMMENT_INLINE_RE.sub("", line).strip()


def _detect_frontmatter_end(lines: list[str]) -> int:
    """Return 0-based closing line index if lines start with valid YAML frontmatter, else -1.

    Requires at least one top-level YAML key (`key:`) between line 0 (`---`) and the first
    closing delimiter (`---` or `...`), and rejects Markdown headings, prose paragraphs,
    or checklist items so a leading horizontal rule (`---`) can never swallow body prose.
    """
    n_lines = len(lines)
    if n_lines < 3 or lines[0].strip() != "---":
        return -1
    close_idx = -1
    for j in range(1, n_lines):
        if lines[j].strip() in ("---", "..."):
            close_idx = j
            break
    if close_idx <= 1:
        return -1

    has_yaml_key = False
    for raw in lines[1:close_idx]:
        s = raw.strip()
        if not s:
            continue
        if YAML_HEADING_RE.match(s):
            return -1
        list_m = LIST_ITEM_RE.match(raw)
        if list_m:
            body = list_m.group("body").strip()
            if BLOCK_CHECK_ITEM_RE.search(body) or _matches_creep_001(body) or _matches_creep_002(body):
                return -1
            continue
        if YAML_KEY_RE.match(raw):
            has_yaml_key = True
            continue
        if raw[0] in (" ", "\t"):
            continue
        # Top-level non-key, non-list prose line inside `--- ... ---` is not valid YAML frontmatter
        return -1

    return close_idx if has_yaml_key else -1


def _parse_fence_line(raw_line: str) -> tuple[str, int, bool] | None:
    """Parse a line as a CommonMark fence delimiter candidate.

    Returns (char, length, is_close_candidate) or None.
    CommonMark: info string of a backtick fence cannot contain backticks (inline code span).
    """
    m = FENCE_OPEN_RE.match(raw_line)
    if not m:
        return None
    seq = m.group(1)
    ch = seq[0]
    info_str = m.group(2)
    if ch == "`" and "`" in info_str:
        return None
    return (ch, len(seq), info_str.strip() == "")


def _compute_fenced_lines(lines: list[str], start_idx: int) -> list[bool]:
    """Identify lines inside genuinely paired fenced code blocks (Fail-Closed on unclosed/crossing fences).

    Enforces CommonMark delimiter-char & length rules, abandons unclosed opening fences
    when a subsequent same-char open-only fence appears, and discards strictly crossing
    ` vs ~ intervals so an inner example fence inside ~~~ never closes an outer unclosed ```.
    """
    n_lines = len(lines)
    in_fence_line = [False] * n_lines
    if start_idx >= n_lines:
        return in_fence_line

    parsed = [_parse_fence_line(line) for line in lines]
    max_close_after: dict[str, list[int]] = {"`": [0] * n_lines, "~": [0] * n_lines}
    max_bt = 0
    max_td = 0
    for j in range(n_lines - 1, -1, -1):
        max_close_after["`"][j] = max_bt
        max_close_after["~"][j] = max_td
        pj = parsed[j]
        if pj is not None and pj[2]:
            if pj[0] == "`" and pj[1] > max_bt:
                max_bt = pj[1]
            elif pj[0] == "~" and pj[1] > max_td:
                max_td = pj[1]

    def _collect_for_char(target_ch: str) -> list[tuple[int, int]]:
        intervals: list[tuple[int, int]] = []
        i = start_idx
        while i < n_lines:
            pi = parsed[i]
            if pi is None or pi[0] != target_ch:
                i += 1
                continue
            seq_len = pi[1]
            if max_close_after[target_ch][i] < seq_len:
                i += 1
                continue
            j = i + 1
            closed_at: int | None = None
            while j < n_lines:
                pj = parsed[j]
                if pj is not None and pj[0] == target_ch and pj[1] >= seq_len:
                    if pj[2]:
                        closed_at = j
                    break
                j += 1
            if closed_at is not None:
                intervals.append((i, closed_at))
                i = closed_at + 1
            else:
                i += 1
        return intervals

    bt_intervals = _collect_for_char("`")
    td_intervals = _collect_for_char("~")

    def _crosses(a: tuple[int, int], b: tuple[int, int]) -> bool:
        return (a[0] < b[0] < a[1] < b[1]) or (b[0] < a[0] < b[1] < a[1])

    valid_bt = [a for a in bt_intervals if not any(_crosses(a, b) for b in td_intervals)]
    valid_td = [b for b in td_intervals if not any(_crosses(a, b) for a in bt_intervals)]

    for start, end in valid_bt + valid_td:
        for k in range(start, end + 1):
            in_fence_line[k] = True
    return in_fence_line


def _is_multiline_comment_close(stripped: str) -> bool:
    """Return True only for a genuine multi-line HTML comment closing line outside code fences.

    Rejects single-line self-closed comments/directives (`<!-- ... -->`) and non-comment
    arrows such as Mermaid `A --> B` (even when followed by an inline comment).
    """
    if "-->" not in stripped:
        return False
    without_inline = HTML_COMMENT_INLINE_RE.sub("", stripped).strip()
    if not without_inline or "<!--" in without_inline:
        return False
    return without_inline.endswith("-->")


def _git_clean_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
    }


def _is_tracked_markdown_file(target_file: Path) -> bool:
    clean_env = _git_clean_env()
    resolved = target_file.resolve()
    top = subprocess.run(
        ["git", "-C", str(resolved.parent), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_env,
        check=False,
    )
    if top.returncode != 0:
        raise RuntimeError(f"--tracked-only requires a git repository: {top.stderr.strip()}")
    repo_root = Path(top.stdout.strip()).resolve()
    try:
        rel_file = resolved.relative_to(repo_root).as_posix()
    except ValueError:
        return False
    ls = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--error-unmatch", "--", rel_file],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_env,
        check=False,
    )
    return ls.returncode == 0


def _collect_tracked_markdown_files(target_dir: Path) -> set[Path]:
    clean_env = _git_clean_env()
    top = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_env,
        check=False,
    )
    if top.returncode != 0:
        raise RuntimeError(f"--tracked-only requires a git repository: {top.stderr.strip()}")
    repo_root = Path(top.stdout.strip()).resolve()
    rel_target = target_dir.resolve().relative_to(repo_root)
    ls = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--cached", "-z", "--", str(rel_target)],
        capture_output=True,
        env=clean_env,
        check=False,
    )
    if ls.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {ls.stderr.decode('utf-8', errors='replace').strip()}")
    tracked: set[Path] = set()
    for raw in ls.stdout.split(b"\0"):
        if not raw:
            continue
        rel_str = raw.decode("utf-8", errors="replace")
        if rel_str.lower().endswith(".md"):
            fp = (repo_root / rel_str).resolve()
            if fp.is_file():
                tracked.add(fp)
    return tracked


def collect_markdown_targets(targets: Sequence[Path], *, tracked_only: bool = False) -> list[tuple[Path, str]]:
    """Resolve target files/dirs into deterministic list of (resolved_path, display_label)."""
    seen: set[Path] = set()
    collected: list[tuple[Path, str]] = []
    cwd = Path.cwd().resolve()

    def _display(fp: Path) -> str:
        try:
            return fp.relative_to(cwd).as_posix()
        except ValueError:
            return fp.as_posix()

    for raw_target in targets:
        expanded = Path(os.path.expandvars(str(raw_target))).expanduser()
        if not expanded.exists():
            raise FileNotFoundError(f"target path not found: {raw_target}")
        resolved = expanded.resolve()
        if resolved.is_file():
            if tracked_only and not _is_tracked_markdown_file(resolved):
                continue
            if resolved.suffix.lower() == ".md" and resolved not in seen:
                seen.add(resolved)
                collected.append((resolved, _display(resolved)))
            continue
        if resolved.is_dir():
            if tracked_only:
                md_files = sorted(_collect_tracked_markdown_files(resolved))
            else:
                md_files = sorted(
                    fp.resolve()
                    for fp in resolved.rglob("*.md")
                    if fp.is_file() and not any(part in SKIP_DIRS for part in fp.relative_to(resolved).parts)
                )
            for fp in md_files:
                if fp not in seen:
                    seen.add(fp)
                    collected.append((fp, _display(fp)))
    return collected


# ---------------------------------------------------------------------------
# Core Markdown Scanner
# ---------------------------------------------------------------------------
def lint_markdown_text(text: str, display_target: str) -> tuple[list[Finding], dict[str, int]]:
    """Scan a single Markdown document and return (findings, stats)."""
    lines = text.splitlines()
    findings: list[Finding] = []
    seen_rule_lines: set[tuple[str, int]] = set()
    stats = {
        "human_gate_exemptions": 0,
        "invalid_human_gate_tags": 0,
        "rule_index_blocks": 0,
        "cli_pointer_exemptions": 0,
    }

    def _emit(rule: str, line_no: int, detail: str, excerpt: str) -> None:
        key = (rule, line_no)
        if key in seen_rule_lines:
            return
        seen_rule_lines.add(key)
        findings.append(
            Finding(
                rule=rule,
                target=display_target,
                line=line_no,
                detail=detail,
                excerpt=excerpt[:160],
            )
        )

    # Precompute context-aware frontmatter, paired fenced code blocks, and comment closing bounds
    n_lines = len(lines)
    frontmatter_end_idx = _detect_frontmatter_end(lines)
    scan_start_idx = frontmatter_end_idx + 1 if frontmatter_end_idx >= 0 else 0
    in_fence_line = _compute_fenced_lines(lines, scan_start_idx)

    last_comment_close_idx = -1
    for j in range(n_lines - 1, scan_start_idx - 1, -1):
        if not in_fence_line[j] and _is_multiline_comment_close(lines[j].strip()):
            last_comment_close_idx = j
            break

    was_in_fence = False
    in_html_comment = False

    # Rule-index table state
    pending_rule_index = False
    in_readonly_table = False
    in_table = False

    # Human-gate single-item / single-paragraph exemption state
    pending_human_gate = False
    active_human_gate_mode: str | None = None  # "list_item" | "paragraph"
    active_human_gate_indent: int = 0

    # Consecutive prose-check block tracker for PROSE-CREEP-003
    block_items: list[tuple[int, str]] = []

    def _flush_block() -> None:
        nonlocal block_items
        if len(block_items) >= MIN_CONSECUTIVE_BLOCK_ITEMS:
            start_line, first_excerpt = block_items[0]
            end_line = block_items[-1][0]
            _emit(
                "PROSE-CREEP-003",
                start_line,
                f"连续 {len(block_items)} 条固定后置文字检查步骤（L{start_line}-L{end_line}），未绑定 CLI 门禁且无 human-gate 豁免",
                first_excerpt,
            )
        block_items = []

    for line_i, raw_line in enumerate(lines):
        idx = line_i + 1
        stripped = raw_line.strip()

        # 1. YAML frontmatter (strictly validated key-value header; never swallows leading HR)
        if line_i <= frontmatter_end_idx:
            continue

        # 2. Fenced code blocks (precomputed paired intervals; unclosed/crossing fences never swallow prose)
        if not in_html_comment:
            if in_fence_line[line_i]:
                if not was_in_fence:
                    was_in_fence = True
                    _flush_block()
                    in_table = False
                    in_readonly_table = False
                    pending_rule_index = False
                    pending_human_gate = False
                    active_human_gate_mode = None
                continue
            was_in_fence = False

        # 3. Multi-line HTML comment handling (ignore code-fenced or single-line directives/arrows)
        if in_html_comment:
            if not in_fence_line[line_i] and _is_multiline_comment_close(stripped):
                in_html_comment = False
            continue
        if stripped.startswith("<!--") and "-->" not in stripped:
            if last_comment_close_idx > line_i:
                in_html_comment = True
                continue
            # Unclosed HTML comment: do NOT swallow the rest of the file; scan line & following prose!

        # 4. Directive checks on standalone or inline comments
        if RULE_INDEX_DIRECTIVE_RE.search(stripped):
            pending_rule_index = True
            if _strip_comments(stripped) == "":
                _flush_block()
                continue
        if RULE_INDEX_END_RE.search(stripped):
            pending_rule_index = False
            in_readonly_table = False
            if _strip_comments(stripped) == "":
                continue

        has_hg, valid_hg, _reason = _parse_human_gate_directive(stripped)
        clean_text = _strip_comments(stripped)

        if has_hg:
            if valid_hg:
                stats["human_gate_exemptions"] += 1
                if clean_text == "":
                    # Standalone directive applies strictly to immediately next non-empty line (no blank-line leak)
                    pending_human_gate = True
                    active_human_gate_mode = None
                    _flush_block()
                    continue
            else:
                stats["invalid_human_gate_tags"] += 1
                if clean_text == "":
                    # Invalid empty/placeholder human-gate tag: refuse exemption!
                    pending_human_gate = False
                    continue

        # 5. Blank line handling (strictly clear pending directives to prevent cross-blank-line leakage)
        if not clean_text:
            _flush_block()
            pending_rule_index = False
            pending_human_gate = False
            if in_table:
                in_table = False
                in_readonly_table = False
            if active_human_gate_mode is not None:
                active_human_gate_mode = None
            continue

        # 6. Headings, horizontal rules & version changelog summaries
        if HEADING_RE.match(clean_text) or re.match(r"^(?:---+|\*\*\*+|___+)$", clean_text):
            _flush_block()
            in_table = False
            in_readonly_table = False
            pending_rule_index = False
            pending_human_gate = False
            active_human_gate_mode = None
            continue
        if CHANGELOG_ENTRY_RE.match(clean_text):
            _flush_block()
            pending_rule_index = False
            continue

        # 7. Markdown table handling (hardened read-only rule-index & nav-table exclusion)
        is_table_line = _is_table_row(clean_text)
        if is_table_line:
            _flush_block()
            if TABLE_SEP_RE.match(clean_text):
                in_table = True
                pending_human_gate = False
                active_human_gate_mode = None
                continue
            if not in_table:
                # Table header row: immediately reset human-gate state & reject manual-check headers
                in_table = True
                pending_human_gate = False
                active_human_gate_mode = None
                header_is_manual = bool(MANUAL_TABLE_HEADER_RE.search(clean_text))
                if pending_rule_index:
                    in_readonly_table = not header_is_manual
                    if in_readonly_table:
                        stats["rule_index_blocks"] += 1
                    pending_rule_index = False
                elif not header_is_manual and READONLY_TABLE_HEADER_RE.search(clean_text):
                    in_readonly_table = True
                    stats["rule_index_blocks"] += 1
                else:
                    in_readonly_table = False
                continue
            is_nav_row = bool(NAV_REF_CELL_RE.search(clean_text))
            row_has_explicit_manual = bool(
                EXPLICIT_MANUAL_PHRASE_RE.search(clean_text) or _matches_creep_001(clean_text)
            )
            # Navigation row pointing to references/ or sibling docs (still block explicit manual checks)
            if is_nav_row and not row_has_explicit_manual:
                continue
            row_has_manual_check = row_has_explicit_manual or (
                _matches_creep_002(clean_text) and not _is_short_cli_pointer(clean_text)
            )
            if in_readonly_table and not row_has_manual_check:
                continue
            # Non-index table row or manual/CREEP-002 check row inside table: fall through to content detectors!
        else:
            if in_table:
                in_table = False
                in_readonly_table = False
            # Blockquotes '>' and any non-table lines immediately clear pending_rule_index
            if pending_rule_index:
                pending_rule_index = False

        # 8. Resolve scoped human-gate exemption (strictly 1 list item or 1 paragraph;
        #    table rows require inline human-gate and never activate multi-row paragraph mode;
        #    indented/paragraph continuations NEVER silently inherit CREEP-001/002 assertions)
        list_m = LIST_ITEM_RE.match(raw_line)
        line_exempt = False
        if has_hg and valid_hg:
            # Inline valid human-gate tag exempts this item/line only
            line_exempt = True
            if list_m and not is_table_line:
                active_human_gate_mode = "list_item"
                active_human_gate_indent = len(list_m.group("indent").expandtabs(2))
            else:
                active_human_gate_mode = None
            pending_human_gate = False
        elif is_table_line:
            # Table rows never inherit preceding pending_human_gate or paragraph continuation
            pending_human_gate = False
            active_human_gate_mode = None
        elif pending_human_gate:
            line_exempt = True
            pending_human_gate = False
            if list_m:
                active_human_gate_mode = "list_item"
                active_human_gate_indent = len(list_m.group("indent").expandtabs(2))
            else:
                active_human_gate_mode = "paragraph"
        elif active_human_gate_mode == "list_item":
            if list_m:
                cur_indent = len(list_m.group("indent").expandtabs(2))
                if cur_indent > active_human_gate_indent:
                    # Nested child list item: refuse silent inheritance if it asserts deterministic checks
                    if not (_matches_creep_001(clean_text) or _matches_creep_002(clean_text)):
                        line_exempt = True
                else:
                    # Sibling list item reached -> exemption DOES NOT leak!
                    active_human_gate_mode = None
            else:
                cur_indent = len((raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]).expandtabs(2))
                if cur_indent > active_human_gate_indent:
                    # Indented non-list continuation: refuse silent inheritance of CREEP-001/002 assertions
                    if not (_matches_creep_001(clean_text) or _matches_creep_002(clean_text)):
                        line_exempt = True
                else:
                    active_human_gate_mode = None
        elif active_human_gate_mode == "paragraph":
            if list_m:
                active_human_gate_mode = None
            elif not (_matches_creep_001(clean_text) or _matches_creep_002(clean_text)):
                line_exempt = True

        if line_exempt:
            _flush_block()
            continue

        # 9. Short CLI gate pointer whitelist
        if _is_short_cli_pointer(clean_text):
            stats["cli_pointer_exemptions"] += 1
            _flush_block()
            continue

        # 10. Detector PROSE-CREEP-001 (Manual checklist lead-in / ceremony)
        for sub_name, pat in CREEP_001_PATTERNS:
            if pat.search(clean_text):
                _emit(
                    "PROSE-CREEP-001",
                    idx,
                    f"疑似手工逐项核对清单（{sub_name}）：应改用单行可执行 CLI 门禁指针替代自然语言核对步骤",
                    clean_text,
                )
                break

        # 11. Detector PROSE-CREEP-002 (Machine-checkable assertion written in prose)
        if IMPERATIVE_VERIFY_RE.search(clean_text) or "raw_eq" in clean_text or "net_total_gs_delta" in clean_text:
            for sub_name, pat in CREEP_002_PATTERNS:
                if pat.search(clean_text):
                    _emit(
                        "PROSE-CREEP-002",
                        idx,
                        f"自然语言写死可代码校验的确定性断言（{sub_name}）：请下沉至代码门禁并仅保留 CLI 调用指针",
                        clean_text,
                    )
                    break

        # 12. Detector PROSE-CREEP-003 (Consecutive imperative post-check prose block)
        item_body = list_m.group("body").strip() if list_m else clean_text
        if list_m and BLOCK_CHECK_ITEM_RE.search(item_body):
            block_items.append((idx, clean_text))
        else:
            _flush_block()

    _flush_block()
    return findings, stats


def lint_targets(
    targets: Sequence[str | Path],
    *,
    mode: str = "warn",
    tracked_only: bool = False,
    max_findings: int | None = None,
) -> dict[str, Any]:
    """Lint one or more files/directories and return unified JSON report."""
    if mode not in ("warn", "error"):
        raise ValueError(f"invalid mode: {mode!r} (expected 'warn' or 'error')")
    if max_findings is not None and max_findings <= 0:
        raise ValueError(f"--max-findings must be a positive integer, got {max_findings}")

    md_entries = collect_markdown_targets([Path(t) for t in targets], tracked_only=tracked_only)
    all_findings: list[Finding] = []
    agg_stats = {
        "human_gate_exemptions": 0,
        "invalid_human_gate_tags": 0,
        "rule_index_blocks": 0,
        "cli_pointer_exemptions": 0,
    }

    for fp, display_label in md_entries:
        text = fp.read_text(encoding="utf-8-sig", errors="replace")
        file_findings, file_stats = lint_markdown_text(text, display_label)
        all_findings.extend(file_findings)
        for k in agg_stats:
            agg_stats[k] += file_stats[k]

    by_rule = {
        "PROSE-CREEP-001": 0,
        "PROSE-CREEP-002": 0,
        "PROSE-CREEP-003": 0,
    }
    for f in all_findings:
        by_rule[f.rule] = by_rule.get(f.rule, 0) + 1

    total_findings = len(all_findings)
    sliced = all_findings[:max_findings] if max_findings is not None else all_findings
    truncated = len(sliced) < total_findings
    records = [f.to_dict() for f in sliced]

    errors = records if mode == "error" else []
    warnings = records if mode == "warn" else []
    ok = (total_findings == 0) if mode == "error" else True

    return {
        "ok": ok,
        "gate": GATE_NAME,
        "mode": mode,
        "metrics": {
            "targets": [str(t) for t in targets],
            "files_scanned": len(md_entries),
            "total_findings": total_findings,
            "returned_findings": len(records),
            "truncated": truncated,
            "by_rule": by_rule,
            "exemptions_used": {
                "human_gate": agg_stats["human_gate_exemptions"],
                "invalid_human_gate_tags": agg_stats["invalid_human_gate_tags"],
                "rule_index_blocks": agg_stats["rule_index_blocks"],
                "cli_pointers": agg_stats["cli_pointer_exemptions"],
            },
            "errors": total_findings if mode == "error" else 0,
            "warnings": total_findings if mode == "warn" else 0,
        },
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdout()
    ap = argparse.ArgumentParser(
        description="Meta-Lint detecting deterministic post-check prose creep in Skill/Reference Markdown."
    )
    ap.add_argument("targets", nargs="+", help="Markdown file(s) or directory(ies) to scan.")
    ap.add_argument(
        "--mode",
        choices=("warn", "error"),
        default="warn",
        help="warn: report findings with exit 0 (default); error: fail with exit 1 if any finding exists.",
    )
    ap.add_argument("--json-out", dest="json_out", default=None, help="Optional path to write full JSON report.")
    ap.add_argument(
        "--tracked-only",
        action="store_true",
        help="When scanning files or directories inside a Git repo, scan only git-tracked/staged Markdown files.",
    )
    ap.add_argument("--compact", action="store_true", help="Emit single-line compact JSON to stdout.")
    ap.add_argument(
        "--max-findings",
        type=int,
        default=None,
        help="Cap number of findings emitted in errors/warnings list (metrics.total_findings keeps full count).",
    )
    args = ap.parse_args(argv)

    try:
        report = lint_targets(
            args.targets,
            mode=args.mode,
            tracked_only=args.tracked_only,
            max_findings=args.max_findings,
        )
        if args.json_out:
            out_path = Path(os.path.expandvars(args.json_out)).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=None if args.compact else 2) + "\n",
                encoding="utf-8",
            )
    except Exception as exc:
        err_payload = {
            "ok": False,
            "gate": GATE_NAME,
            "mode": args.mode,
            "metrics": {"targets": list(args.targets)},
            "errors": [
                {
                    "rule": "runtime_error",
                    "target": str(args.targets[0]) if args.targets else "",
                    "line": 0,
                    "detail": str(exc),
                    "excerpt": "",
                }
            ],
            "warnings": [],
        }
        print(json.dumps(err_payload, ensure_ascii=False, indent=None if args.compact else 2))
        return 2

    print(json.dumps(report, ensure_ascii=False, indent=None if args.compact else 2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
