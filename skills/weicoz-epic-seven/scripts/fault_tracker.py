#!/usr/bin/env python3
"""《第七史诗》统一异常反馈单系统（v1.0.0，开源零硬编码）。

为 e7_cli.py、e7_recovery.py、expedition_runner.py 等全部自动化脚本提供统一的
结构化异常采集、指纹去重归并、敏感信息递归脱敏、原子持久化与 CLI 闭环管理：
1. 标准化反馈单 schema（schema_version="1.0.0"），基于 script + error_code +
   page_state + normalized_message 生成 12 位确定性 SHA-256 指纹去重合并计数。
2. 原子持久化（同目录临时文件 + flush/fsync + os.replace）：每个 fingerprint 独立
   JSON 文件 + 统一 index.json + 自动生成的 OPEN_FAULTS.md 人类可读摘要。
3. 深度脱敏（sanitize_text / sanitize_payload）：自动清理 Bearer/token/api_key/sk-
   等凭据、非回环 IPv4 与宿主机用户路径，严禁私有信息落盘。
4. 标准 CLI 挂钩（register_subparser / run_cli / main），提供 faults 子命令
   （list / show / resolve / export --json-out）。
"""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import sys
import tempfile
import time
from typing import Any, Callable, Iterator, Sequence

FAULT_SCHEMA_VERSION: str = "1.0.0"
ENV_FAULT_DIR: str = "E7_FAULT_DIR"
VALID_STATUSES: tuple[str, ...] = ("OPEN", "FIXED", "IGNORED")
VALID_SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2")
SEVERITY_RANK: dict[str, int] = {"P0": 0, "P1": 1, "P2": 2}
MAX_TAP_LOG_TAIL: int = 20
MAX_LOCAL_AI_DIAG_BYTES: int = 4096
INDEX_FILENAME: str = "index.json"
OPEN_MD_FILENAME: str = "OPEN_FAULTS.md"
LOCK_FILENAME: str = ".faults.lock"

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_SENSITIVE_DICT_KEY_RE = re.compile(
    r"(?:^|_)(?:token|api_?key|secret|password|passwd|authorization|auth_?header|"
    r"access_?key|private_?key|cookie|credential|session_?id)(?:$|_)",
    re.IGNORECASE,
)

# 0) PEM 私钥（分段拼接避免触发开源静态扫描规则误报）与 JWT
_PEM_BEGIN = "-----" + "BEGIN "
_PEM_END = "-----" + "END "
_PEM_KEY_TAIL = "PRIVATE " + "KEY" + "-----"
_PEM_PRIVATE_KEY_RE = re.compile(
    re.escape(_PEM_BEGIN)
    + r"[A-Z0-9 ]*"
    + re.escape(_PEM_KEY_TAIL)
    + r"[\s\S]*?"
    + re.escape(_PEM_END)
    + r"[A-Z0-9 ]*"
    + re.escape(_PEM_KEY_TAIL)
)
_PEM_HEADER_ONLY_RE = re.compile(re.escape(_PEM_BEGIN) + r"[A-Z0-9 ]*" + re.escape(_PEM_KEY_TAIL))
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")

# 1) Bearer 凭据
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{6,}")
# 2) 常见前缀凭据（sk-/ghp_/github_pat_/xox*-/AIza/AKIA）
_PREFIX_SECRET_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{12,}|AKIA[A-Z0-9]{12,})"
)
# 3) CLI 参数形式：--token xxx / --api-key=xxx / --password xxx
_CLI_SECRET_RE = re.compile(
    r"(?i)(--?(?:api[-_]?key|access[-_]?token|refresh[-_]?token|auth[-_]?token|client[-_]?secret|token|secret|password|passwd|auth))"
    r"(\s*=\s*|\s+)(?!\[REDACTED)(\"[^\"]+\"|'[^']+'|[^\s,;]+)"
)
# 4) 键值文本与 JSON 字符串形式：token=xxx / api_key: xxx / "password": "xxx" / "X-Api-Key": "xxx"
_KV_SECRET_RE = re.compile(
    r"(?i)(\b(?:x[-_])?(?:api[-_]?key|access[-_]?token|refresh[-_]?token|auth[-_]?token|"
    r"client[-_]?secret|private[-_]?key|access[-_]?key|token|secret|password|passwd|authorization)\b[\"']?)"
    r"(\s*[:=]\s*)(?!Bearer\b|[\"']?\[REDACTED)(\"[^\"]+\"|'[^']+'|[^\s,;}\]]+)"
)
# 5) URL userinfo 凭据（含任意 scheme 与密码含 @ 贪婪匹配至末个 @）与无 scheme 代理凭据兜底
_URL_USERINFO_RE = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)([^/\s]+)@")
_SCHEMELESS_PROXY_CRED_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9._%+-])([^\s/@:'\"<>]+:[^\s/'\"<>]+)@([A-Za-z0-9.\[\]-]+(?::\d+)?)"
)
# 6) 宿主机用户路径（macOS / Linux / Windows，扩展至括号/逗号/JSON 闭合符边界）
_UNIX_USER_PATH_RE = re.compile(
    r"(/(?:Users|home)/)(?!<|\[REDACTED_USER\]|xxx(?:/|$))([A-Za-z0-9._-]+)(?=[\\/]|$|\s|['\"(),\]}])"
)
_WIN_USER_PATH_RE = re.compile(
    r"([A-Za-z]:[\\/]+Users[\\/]+)(?!<|\[REDACTED_USER\]|xxx(?:[\\/]|$))([^\\/\s'\"<>|(),\]}]+)(?=[\\/]|$|\s|['\"(),\]}])",
    re.IGNORECASE,
)
# 6) IPv4（排除 127.0.0.1 与 0.0.0.0，连同非回环私有端口一并脱敏）、IPv6（排除 ::1 与 ::）与私有域名+端口
_IPV4_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?![\d.])")
_BRACKET_IPV6_RE = re.compile(r"\[([0-9a-fA-F:]+(?:%[A-Za-z0-9._-]+)?)\](?::\d{1,5})?")
_BARE_IPV6_RE = re.compile(r"(?<![A-Za-z0-9:])([0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}(?:%[A-Za-z0-9._-]+)?)(?![A-Za-z0-9:])")
_PRIVATE_DOMAIN_RE = re.compile(
    r"(?i)\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:ts\.net|local|lan|internal|home\.arpa|localdomain|intranet|corp|private)\b(?::\d{1,5})?"
)

# 消息归一化用正则（剥离易变噪声但保留错误码，避免 OCR 噪点/节点后缀/动态参数导致同根因指纹分裂）
_ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_COORD_PAIR_RE = re.compile(r"\(\s*\d+\s*,\s*\d+\s*\)")
_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|sec|s)\b", re.IGNORECASE)
_HEX_ADDR_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
_APP_VERSION_FOOTER_RE = re.compile(
    r"(?i)\bapp\s*[:：]\s*\d+(?:\.\d+){1,4}(?:\s*['\"]?\s*[rtms]\s*[:：']?\s*\d+['\"]?)*"
    r"(?:\s+(?:hk|sg|kr|jp|eu|gl|tw|cn|us|asia|global))?\b"
)
_FULLWIDTH_OCR_SNIPPET_RE = re.compile(r"（[^（）]*\|[^（）]*）")
_HALFWIDTH_OCR_SNIPPET_RE = re.compile(
    r"\([^()|]*(?:\([^()]*\)[^()|]*)*\|[^()]*(?:\([^()]*\)[^()]*)*\)"
)
_CLI_TARGET_ARG_RE = re.compile(r"(?i)(--target(?:\s*=\s*|\s+))[A-Za-z0-9_-]+")
_DYNAMIC_METRIC_RE = re.compile(
    r"(?i)\b(cycle_steps|total_steps|steps_taken|probes|tap_retries|cold_restarts|"
    r"app_launches|max_cold_restarts|max_tap_retries|max_steps|attempt|count)"
    r"\s*=\s*\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)?"
)
_RATIO_COUNTER_RE = re.compile(r"\b\d+\s*/\s*\d+\b")
_ZH_STEP_STREAK_RE = re.compile(r"连续\s*\d+\s*([步次])")
_ZH_PROBE_COUNT_RE = re.compile(r"累计探针\s*\d+\s*次")
_ZH_LIMIT_RE = re.compile(r"上限\s*\d+")
_REGION_SUFFIX_RE = re.compile(
    r"(?:^|(?<=[\s|（(\.,，。·/_-]))(?:HK|SG|KR|JP|EU|GL|ASIA|GLOBAL)(?=[\s|）)\.,，。/_-]|$)"
)
_WHITESPACE_RE = re.compile(r"\s+")

# 以下错误码在携带 page_state（加可选数字错误码 code:<N> 或守候原因码）时已完整表征稳定根因；
# 剥离 message 中易变 OCR 片段、节点后缀与动态目标/步数参数，防止同根因故障单指纹分裂。
_STABLE_ROOT_CAUSE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "NETWORK_UNREACHABLE_AFTER_RESTART",
        "COLD_RESTART_BUDGET_EXHAUSTED",
        "NETWORK_RETRY_EXHAUSTED",
        "RECONNECT_WATCH_TIMEOUT",
        "APP_UPDATE_REQUIRED",
        "APP_LAUNCH_LIMIT_EXCEEDED",
        "POPUP_DISMISS_STALLED",
        "UNKNOWN_SCREEN_TIMEOUT",
        "MAX_STEPS_EXCEEDED",
    }
)
_CANONICAL_ERROR_SUBCODE_RE = re.compile(r"(?i)\bcode\s*[:：]\s*(\d+)\b")
_RECONNECT_REASON_RE = re.compile(
    r"\b(MAX_ONLINE_RELOGIN_CYCLES_EXCEEDED|MAX_RECONNECT_PROBES_EXCEEDED|MAX_RECONNECT_WAIT_EXCEEDED)\b"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_fault_dir(fault_dir: str | None = None) -> str:
    """动态解析故障单目录：入参 > E7_FAULT_DIR > ~/.weicoz-e7/faults。"""
    raw = str(fault_dir).strip() if fault_dir is not None else ""
    if not raw:
        raw = os.environ.get(ENV_FAULT_DIR, "").strip()
    if not raw:
        raw = os.path.join(os.path.expanduser("~"), ".weicoz-e7", "faults")
    return os.path.abspath(os.path.expanduser(raw))


def _redact_ipv4(match: re.Match[str]) -> str:
    ip = match.group(1)
    if ip in ("127.0.0.1", "0.0.0.0"):
        return match.group(0)
    parts = ip.split(".")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return match.group(0)
    if all(0 <= n <= 255 for n in nums):
        return "[REDACTED_IP]"
    return match.group(0)


def _is_non_loopback_ipv6(raw_addr: str) -> bool:
    addr = raw_addr.split("%", 1)[0]
    if ":" not in addr:
        return False
    try:
        parsed = ipaddress.IPv6Address(addr)
    except ValueError:
        return False
    return not (parsed.is_loopback or parsed.is_unspecified)


def _redact_bracket_ipv6(match: re.Match[str]) -> str:
    if _is_non_loopback_ipv6(match.group(1)):
        return "[REDACTED_IP]"
    return match.group(0)


def _redact_bare_ipv6(match: re.Match[str]) -> str:
    cand = match.group(1)
    if _is_non_loopback_ipv6(cand):
        return "[REDACTED_IP]"
    return match.group(0)


def _is_sensitive_dict_key(key: str) -> bool:
    """识别下划线、连字符（X-Api-Key / access-token）与驼峰（apiKey / accessToken / clientSecret）敏感键。"""
    normalized = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", str(key or "")).replace("-", "_")
    return bool(_SENSITIVE_DICT_KEY_RE.search(normalized))


def _redact_kv_value(match: re.Match[str]) -> str:
    val = match.group(3)
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return f"{match.group(1)}{match.group(2)}{val[0]}[REDACTED]{val[0]}"
    return f"{match.group(1)}{match.group(2)}[REDACTED]"


def sanitize_text(text: Any) -> str:
    """对任意文本执行敏感信息脱敏（PEM 私钥/JWT/凭据/Token/API Key/非回环 IP/宿主机用户路径）。"""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""

    s = _PEM_PRIVATE_KEY_RE.sub("[REDACTED_PEM_KEY]", s)
    s = _PEM_HEADER_ONLY_RE.sub("[REDACTED_PEM_KEY]", s)
    s = _JWT_RE.sub("[REDACTED_JWT]", s)
    s = _BEARER_RE.sub(lambda m: f"{m.group(1)} [REDACTED]", s)
    s = _PREFIX_SECRET_RE.sub("[REDACTED_KEY]", s)
    s = _CLI_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", s)
    s = _KV_SECRET_RE.sub(_redact_kv_value, s)
    s = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", s)
    s = _SCHEMELESS_PROXY_CRED_RE.sub(r"[REDACTED]@\2", s)
    s = _UNIX_USER_PATH_RE.sub(lambda m: f"{m.group(1)}[REDACTED_USER]", s)
    s = _WIN_USER_PATH_RE.sub(lambda m: f"{m.group(1)}[REDACTED_USER]", s)
    s = _PRIVATE_DOMAIN_RE.sub("[REDACTED_HOST]", s)
    s = _BRACKET_IPV6_RE.sub(_redact_bracket_ipv6, s)
    s = _IPV4_RE.sub(_redact_ipv4, s)
    s = _BARE_IPV6_RE.sub(_redact_bare_ipv6, s)
    return s


def sanitize_payload(obj: Any) -> Any:
    """递归脱敏任意 JSON 兼容结构（dict/list/tuple/str）。"""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if _is_sensitive_dict_key(key_str) and not isinstance(v, (dict, list, tuple)):
                if v is None or v == "":
                    cleaned[key_str] = ""
                else:
                    cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = sanitize_payload(v)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_payload(item) for item in obj]
    if isinstance(obj, tuple):
        return [sanitize_payload(item) for item in obj]
    if isinstance(obj, str):
        return sanitize_text(obj)
    return obj


def normalize_message(message: str) -> str:
    """归一化错误消息用于去重指纹：先脱敏，再折叠时间戳/坐标/耗时/OCR 噪点/版本与节点后缀/动态参数。"""
    s = sanitize_text(message)
    s = _ISO_TS_RE.sub("<TS>", s)
    s = _COORD_PAIR_RE.sub("(<X>,<Y>)", s)
    s = _DURATION_RE.sub("<DUR>", s)
    s = _HEX_ADDR_RE.sub("<HEX>", s)
    s = _APP_VERSION_FOOTER_RE.sub("<APP_VER>", s)
    s = _FULLWIDTH_OCR_SNIPPET_RE.sub("(<OCR>)", s)
    s = _HALFWIDTH_OCR_SNIPPET_RE.sub("(<OCR>)", s)
    s = _CLI_TARGET_ARG_RE.sub(r"\1<TARGET>", s)
    s = _DYNAMIC_METRIC_RE.sub(r"\1=<N>", s)
    s = _RATIO_COUNTER_RE.sub("<N>/<M>", s)
    s = _ZH_STEP_STREAK_RE.sub(r"连续 <N> \1", s)
    s = _ZH_PROBE_COUNT_RE.sub("累计探针 <N> 次", s)
    s = _ZH_LIMIT_RE.sub("上限 <N>", s)
    s = _REGION_SUFFIX_RE.sub("<REGION>", s)
    s = _WHITESPACE_RE.sub(" ", s).strip().lower()
    return s


def _canonical_fingerprint_message(error_code: str, page_state: str, message: str) -> str:
    """为稳定根因错误码生成抗 OCR 噪点/节点后缀/动态参数分裂的规范消息键，保留真实子错误码区分度。"""
    code_upper = str(error_code or "").strip().upper()
    page_upper = str(page_state or "").strip().upper()
    raw_msg = str(message or "")
    if code_upper in _STABLE_ROOT_CAUSE_ERROR_CODES and (
        page_upper or code_upper in {"APP_UPDATE_REQUIRED", "APP_LAUNCH_LIMIT_EXCEEDED"}
    ):
        tags: list[str] = []
        m_code = _CANONICAL_ERROR_SUBCODE_RE.search(raw_msg)
        if m_code:
            tags.append(f"code:{m_code.group(1)}")
        if code_upper == "RECONNECT_WATCH_TIMEOUT":
            m_reason = _RECONNECT_REASON_RE.search(raw_msg)
            if m_reason:
                tags.append(m_reason.group(1).lower())
            elif "重登上线连续失败" in raw_msg:
                tags.append("max_online_relogin_cycles_exceeded")
        return ",".join(tags)
    return normalize_message(raw_msg)


def compute_fingerprint(
    script: str,
    error_code: str,
    page_state: str = "",
    message: str = "",
) -> str:
    """基于 script + error_code + page_state + canonical_message 计算 12 位确定性指纹。"""
    code_upper = str(error_code or "").strip().upper()
    page_upper = str(page_state or "").strip().upper()
    parts = (
        str(script or "").strip().lower(),
        code_upper,
        page_upper,
        _canonical_fingerprint_message(code_upper, page_upper, str(message or "")),
    )
    raw = "|".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _normalize_severity(severity: str) -> str:
    sev = str(severity or "P1").strip().upper()
    if sev not in VALID_SEVERITIES:
        raise ValueError(f"无效 severity: {severity!r}，必须为 {VALID_SEVERITIES} 之一")
    return sev


def _normalize_status(status: str) -> str:
    st = str(status or "OPEN").strip().upper()
    if st not in VALID_STATUSES:
        raise ValueError(f"无效 status: {status!r}，必须为 {VALID_STATUSES} 之一")
    return st


def _higher_severity(a: str, b: str) -> str:
    ra = SEVERITY_RANK.get(a, 1)
    rb = SEVERITY_RANK.get(b, 1)
    return a if ra <= rb else b


def _atomic_write_text(
    path: str,
    content: str,
    *,
    max_retries: int = 5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """同目录临时文件 + flush/fsync + os.replace 原子写入（含 Windows 瞬态 PermissionError 有界退避重试）。"""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd_num, tmp_path = tempfile.mkstemp(prefix=".tmp_fault_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd_num, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        attempts = max(1, int(max_retries))
        for attempt in range(attempts):
            try:
                os.replace(tmp_path, abs_path)
                break
            except PermissionError:
                if attempt + 1 >= attempts:
                    raise
                delay_s = min(0.05, 0.02 + attempt * 0.0075)
                sleep_fn(delay_s)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def _fault_dir_lock(
    base_dir: str,
    *,
    timeout_s: float = 5.0,
    stale_after_s: float = 30.0,
    poll_s: float = 0.02,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Iterator[str]:
    """轻量目录排他锁（os.open O_CREAT|O_EXCL + 过期僵死锁清理），避免并发读改写覆盖。"""
    os.makedirs(base_dir, exist_ok=True)
    lock_path = os.path.join(base_dir, LOCK_FILENAME)
    deadline = clock_fn() + max(0.0, float(timeout_s))
    acquired = False
    while True:
        try:
            fd_num = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd_num, f"pid={os.getpid()} ts={_utc_now_iso()}\n".encode("utf-8"))
            finally:
                os.close(fd_num)
            acquired = True
            break
        except FileExistsError:
            try:
                age_s = time.time() - os.path.getmtime(lock_path)
                if age_s >= float(stale_after_s):
                    os.unlink(lock_path)
                    continue
            except OSError:
                continue
            if clock_fn() >= deadline:
                raise TimeoutError(f"等待故障单目录锁超时: {lock_path}")
            sleep_fn(poll_s)
    try:
        yield lock_path
    finally:
        if acquired:
            try:
                os.unlink(lock_path)
            except OSError:
                pass


def _atomic_write_json(path: str, payload: Any) -> None:
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(path, content)


def _fault_file_path(base_dir: str, fingerprint: str) -> str:
    return os.path.join(base_dir, f"{fingerprint}.json")


def _is_fault_record_file(filename: str) -> bool:
    if not filename.endswith(".json"):
        return False
    if filename == INDEX_FILENAME or filename.startswith(".tmp_"):
        return False
    stem = filename[:-5]
    return bool(re.fullmatch(r"[0-9a-f]{12}", stem))


def _load_all_faults(base_dir: str) -> list[dict[str, Any]]:
    if not os.path.isdir(base_dir):
        return []
    records: list[dict[str, Any]] = []
    for entry in sorted(os.listdir(base_dir)):
        if not _is_fault_record_file(entry):
            continue
        full_path = os.path.join(base_dir, entry)
        try:
            with open(full_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("fingerprint"):
                records.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    return records


def _sort_faults(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        records,
        key=lambda r: (
            0 if r.get("status") == "OPEN" else (1 if r.get("status") == "FIXED" else 2),
            SEVERITY_RANK.get(str(r.get("severity", "P1")), 1),
            -int(r.get("count", 0)),
            str(r.get("last_seen", "")),
        ),
    )


def _render_open_faults_markdown(records: list[dict[str, Any]], *, updated_at: str) -> str:
    open_faults = _sort_faults([r for r in records if r.get("status") == "OPEN"])
    fixed_count = sum(1 for r in records if r.get("status") == "FIXED")
    ignored_count = sum(1 for r in records if r.get("status") == "IGNORED")

    lines: list[str] = [
        "# Epic Seven Open Faults Summary",
        "",
        f"- Schema Version: `{FAULT_SCHEMA_VERSION}`",
        f"- Updated At: `{updated_at}`",
        f"- Counts: **OPEN={len(open_faults)}** | FIXED={fixed_count} | IGNORED={ignored_count} | TOTAL={len(records)}",
        "",
    ]
    if not open_faults:
        lines.append("> 当前无未关闭（OPEN）的异常反馈单。")
        lines.append("")
        return "\n".join(lines)

    lines.extend(
        [
            "## 未关闭异常列表（按严重度与复现次数排序）",
            "",
            "| Fault ID | Severity | Script | Error Code | Page State | Count | Last Seen | Message |",
            "| :--- | :---: | :--- | :--- | :--- | ---: | :--- | :--- |",
        ]
    )
    for rec in open_faults:
        msg = str(rec.get("message", "")).replace("|", "\\|").replace("\n", " ").strip()
        if len(msg) > 120:
            msg = msg[:117] + "..."
        lines.append(
            f"| `{rec.get('fault_id', '')}` | `{rec.get('severity', 'P1')}` | `{rec.get('script', '')}` "
            f"| `{rec.get('error_code', '')}` | `{rec.get('page_state', '')}` | {int(rec.get('count', 1))} "
            f"| `{rec.get('last_seen', '')}` | {msg} |"
        )
    lines.append("")
    lines.append("## 详细信息")
    lines.append("")
    for rec in open_faults:
        lines.append(f"### {rec.get('fault_id', '')} (`{rec.get('error_code', '')}`)")
        lines.append(f"- Script: `{rec.get('script', '')}` | Severity: `{rec.get('severity', 'P1')}` | Count: `{rec.get('count', 1)}`")
        lines.append(f"- Page State: `{rec.get('page_state', '')}` | First Seen: `{rec.get('first_seen', '')}` | Last Seen: `{rec.get('last_seen', '')}`")
        lines.append(f"- Message: {rec.get('message', '')}")
        if rec.get("repro_cmd"):
            lines.append(f"- Repro: `{rec['repro_cmd']}`")
        if rec.get("ocr_snippet"):
            lines.append(f"- OCR: `{rec['ocr_snippet']}`")
        if rec.get("snapshot_path"):
            lines.append(f"- Snapshot: `{rec['snapshot_path']}`")
        diag = rec.get("local_ai_diag")
        if isinstance(diag, dict):
            def _md_inline(val: Any, limit: int = 80) -> str:
                txt = str(val or "").replace("\r", " ").replace("\n", " ").replace("`", "'").replace("|", "\\|").strip()
                return txt[:limit]

            d_status = _md_inline(diag.get("status", ""), 32)
            attr = diag.get("attribution") if isinstance(diag.get("attribution"), dict) else {}
            d_cat = _md_inline(attr.get("category", ""), 32)
            d_elems = len(diag.get("elements")) if isinstance(diag.get("elements"), list) else 0
            d_parts = [f"status={d_status or 'unknown'}"]
            if d_cat:
                d_parts.append(f"category={d_cat}")
            d_parts.append(f"elements={d_elems}")
            if diag.get("reason"):
                d_reason = _md_inline(diag.get("reason", ""), 80)
                d_parts.append(f"reason={d_reason}")
            lines.append(f"- Local AI Diag (advisory): `{' | '.join(d_parts)}`")
        lines.append("")
    return "\n".join(lines)


def _rebuild_index_and_markdown(base_dir: str, records: list[dict[str, Any]] | None = None) -> tuple[str, str]:
    os.makedirs(base_dir, exist_ok=True)
    all_records = _sort_faults(_load_all_faults(base_dir) if records is None else list(records))
    updated_at = _utc_now_iso()
    open_count = sum(1 for r in all_records if r.get("status") == "OPEN")
    fixed_count = sum(1 for r in all_records if r.get("status") == "FIXED")
    ignored_count = sum(1 for r in all_records if r.get("status") == "IGNORED")

    index_payload = {
        "schema_version": FAULT_SCHEMA_VERSION,
        "updated_at": updated_at,
        "counts": {
            "total": len(all_records),
            "open": open_count,
            "fixed": fixed_count,
            "ignored": ignored_count,
        },
        "faults": [
            {
                "fault_id": r.get("fault_id", ""),
                "fingerprint": r.get("fingerprint", ""),
                "status": r.get("status", "OPEN"),
                "severity": r.get("severity", "P1"),
                "script": r.get("script", ""),
                "error_code": r.get("error_code", ""),
                "page_state": r.get("page_state", ""),
                "count": int(r.get("count", 1)),
                "first_seen": r.get("first_seen", ""),
                "last_seen": r.get("last_seen", ""),
                "message": r.get("message", ""),
            }
            for r in all_records
        ],
    }
    index_path = os.path.join(base_dir, INDEX_FILENAME)
    md_path = os.path.join(base_dir, OPEN_MD_FILENAME)
    _atomic_write_json(index_path, index_payload)
    _atomic_write_text(md_path, _render_open_faults_markdown(all_records, updated_at=updated_at))
    return index_path, md_path


def _clean_tap_log_tail(tap_log: Any) -> list[Any]:
    if not tap_log:
        return []
    items = list(tap_log) if isinstance(tap_log, (list, tuple)) else [tap_log]
    tail = items[-MAX_TAP_LOG_TAIL:]
    return sanitize_payload(tail)


def _truncate_utf8_text(text: str, max_utf8_bytes: int) -> str:
    if max_utf8_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_utf8_bytes:
        return text
    if max_utf8_bytes <= 3:
        return raw[:max_utf8_bytes].decode("utf-8", errors="ignore")
    cut = raw[: max_utf8_bytes - 3].decode("utf-8", errors="ignore")
    return cut + "..."


def _coerce_json_primitive(obj: Any, *, depth: int = 0) -> Any:
    """将任意 Python 对象（含 Path/set/bytes/NaN 等）递归收敛为纯 JSON 兼容原语并脱敏。"""
    if depth >= 8:
        return sanitize_text(obj)[:160]
    if obj is None or isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = sanitize_text(k)
            if _is_sensitive_dict_key(key_str) and not isinstance(v, (dict, list, tuple, set, frozenset)):
                out[key_str] = "" if (v is None or v == "") else "[REDACTED]"
            else:
                out[key_str] = _coerce_json_primitive(v, depth=depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [_coerce_json_primitive(item, depth=depth + 1) for item in obj]
    if isinstance(obj, (set, frozenset)):
        return [_coerce_json_primitive(item, depth=depth + 1) for item in sorted(obj, key=lambda x: str(x))]
    return sanitize_text(obj)


def _clean_local_ai_diag(local_ai_diag: Any) -> dict[str, Any] | None:
    """清洗、递归脱敏、JSON 原语归一化并严格限制 local_ai_diag UTF-8 字节体积。"""
    if local_ai_diag is None:
        return None
    raw_obj: dict[str, Any]
    if isinstance(local_ai_diag, dict):
        raw_obj = dict(local_ai_diag)
    else:
        raw_obj = {"raw": sanitize_text(local_ai_diag)[:300]}

    cleaned: dict[str, Any] = _coerce_json_primitive(raw_obj)
    # 强制 advisory_only=True，严禁上游伪造 False 绕过只读红线
    cleaned["advisory_only"] = True

    def _size_bytes(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if _size_bytes(cleaned) <= MAX_LOCAL_AI_DIAG_BYTES:
        return cleaned

    cleaned["truncated"] = True
    elements = cleaned.get("elements")
    if isinstance(elements, list):
        while elements and _size_bytes(cleaned) > MAX_LOCAL_AI_DIAG_BYTES:
            elements.pop()
    for key in list(cleaned.keys()):
        if _size_bytes(cleaned) <= MAX_LOCAL_AI_DIAG_BYTES:
            break
        val = cleaned.get(key)
        if isinstance(val, str) and len(val.encode("utf-8")) > 160:
            cleaned[key] = _truncate_utf8_text(val, 160)
    if _size_bytes(cleaned) <= MAX_LOCAL_AI_DIAG_BYTES:
        return cleaned

    raw_sv = cleaned.get("schema_version")
    sv_str = _truncate_utf8_text(sanitize_text(raw_sv if isinstance(raw_sv, (str, int, float)) else "1.0.0"), 32) or "1.0.0"
    raw_st = cleaned.get("status")
    st_str = _truncate_utf8_text(sanitize_text(raw_st if isinstance(raw_st, str) else "degraded"), 32) or "degraded"
    raw_rsn = cleaned.get("reason")
    rsn_str = _truncate_utf8_text(sanitize_text(raw_rsn if isinstance(raw_rsn, str) else "size_truncated"), 160)

    summary: dict[str, Any] = {
        "schema_version": sv_str,
        "ok": bool(cleaned.get("ok", False)),
        "status": st_str,
        "advisory_only": True,
        "truncated": True,
        "reason": rsn_str,
    }
    raw_attr = cleaned.get("attribution")
    if isinstance(raw_attr, dict):
        raw_cat = raw_attr.get("category")
        cat_str = _truncate_utf8_text(sanitize_text(raw_cat if isinstance(raw_cat, str) else "unknown"), 32) or "unknown"
        raw_conf = raw_attr.get("confidence")
        conf_val: float | None = None
        if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
            cf = float(raw_conf)
            if not (math.isnan(cf) or math.isinf(cf)):
                conf_val = round(cf, 4)
        summary["attribution"] = {"category": cat_str, "confidence": conf_val}

    if _size_bytes(summary) > MAX_LOCAL_AI_DIAG_BYTES:
        summary.pop("attribution", None)
    if _size_bytes(summary) > MAX_LOCAL_AI_DIAG_BYTES:
        summary["reason"] = _truncate_utf8_text(summary["reason"], 64)
    return summary


def record_fault(
    script: str,
    error_code: str,
    message: str,
    *,
    page_state: str = "",
    ocr_snippet: str = "",
    tap_log: Any = None,
    repro_cmd: str = "",
    snapshot_path: str = "",
    severity: str = "P1",
    fault_dir: str | None = None,
    local_ai_diag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """记录或去重合并一条异常反馈单，并原子更新单文件、index.json 与 OPEN_FAULTS.md。"""
    clean_script = str(script or "").strip()
    clean_code = str(error_code or "").strip().upper()
    if not clean_script:
        raise ValueError("script 不能为空")
    if not clean_code:
        raise ValueError("error_code 不能为空")

    sev = _normalize_severity(severity)
    clean_page = str(page_state or "").strip().upper()
    clean_msg = sanitize_text(message).strip()
    clean_ocr = sanitize_text(ocr_snippet).strip()
    clean_repro = sanitize_text(repro_cmd).strip()
    clean_snap = sanitize_text(snapshot_path).strip()
    clean_tail = _clean_tap_log_tail(tap_log)
    clean_diag = _clean_local_ai_diag(local_ai_diag)

    fp = compute_fingerprint(clean_script, clean_code, clean_page, clean_msg)
    fault_id = f"FLT-{fp}"
    now = _utc_now_iso()

    base_dir = resolve_fault_dir(fault_dir)
    os.makedirs(base_dir, exist_ok=True)
    rec_path = _fault_file_path(base_dir, fp)

    with _fault_dir_lock(base_dir):
        existing: dict[str, Any] | None = None
        if os.path.isfile(rec_path):
            try:
                with open(rec_path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, json.JSONDecodeError):
                existing = None

        if existing is not None:
            prev_status = str(existing.get("status", "OPEN")).upper()
            # 已修复（FIXED）的故障若再次复现，自动重开为 OPEN；IGNORED 维持 IGNORED
            new_status = "OPEN" if prev_status == "FIXED" else prev_status
            prev_tail = existing.get("tap_log_tail") if isinstance(existing.get("tap_log_tail"), list) else []
            merged_tail = (prev_tail + clean_tail)[-MAX_TAP_LOG_TAIL:] if clean_tail else prev_tail[-MAX_TAP_LOG_TAIL:]
            prev_diag = existing.get("local_ai_diag") if isinstance(existing.get("local_ai_diag"), dict) else None
            merged_diag = clean_diag if clean_diag is not None else prev_diag

            record: dict[str, Any] = {
                "schema_version": FAULT_SCHEMA_VERSION,
                "fault_id": str(existing.get("fault_id") or fault_id),
                "fingerprint": fp,
                "status": new_status,
                "count": int(existing.get("count", 1)) + 1,
                "first_seen": str(existing.get("first_seen") or now),
                "last_seen": now,
                "script": clean_script,
                "error_code": clean_code,
                "severity": _higher_severity(str(existing.get("severity", "P1")), sev),
                "message": clean_msg or str(existing.get("message", "")),
                "page_state": clean_page or str(existing.get("page_state", "")),
                "ocr_snippet": clean_ocr or str(existing.get("ocr_snippet", "")),
                "tap_log_tail": merged_tail,
                "repro_cmd": clean_repro or str(existing.get("repro_cmd", "")),
                "snapshot_path": clean_snap or str(existing.get("snapshot_path", "")),
                "resolution_note": "" if new_status == "OPEN" else str(existing.get("resolution_note", "")),
                "resolved_commit": "" if new_status == "OPEN" else str(existing.get("resolved_commit", "")),
            }
            if merged_diag is not None:
                record["local_ai_diag"] = merged_diag
        else:
            record = {
                "schema_version": FAULT_SCHEMA_VERSION,
                "fault_id": fault_id,
                "fingerprint": fp,
                "status": "OPEN",
                "count": 1,
                "first_seen": now,
                "last_seen": now,
                "script": clean_script,
                "error_code": clean_code,
                "severity": sev,
                "message": clean_msg,
                "page_state": clean_page,
                "ocr_snippet": clean_ocr,
                "tap_log_tail": clean_tail,
                "repro_cmd": clean_repro,
                "snapshot_path": clean_snap,
                "resolution_note": "",
                "resolved_commit": "",
            }
            if clean_diag is not None:
                record["local_ai_diag"] = clean_diag

        _atomic_write_json(rec_path, record)
        _rebuild_index_and_markdown(base_dir)
    return record


def get_fault(fault_id_or_fp: str, *, fault_dir: str | None = None) -> dict[str, Any] | None:
    """按 fault_id（如 FLT-xxxxxxxxxxxx）或 12 位 fingerprint（也支持前缀匹配）查找故障单。"""
    key = str(fault_id_or_fp or "").strip()
    if not key:
        return None
    base_dir = resolve_fault_dir(fault_dir)
    fp_cand = key[4:] if key.upper().startswith("FLT-") else key
    fp_lower = fp_cand.lower()
    if re.fullmatch(r"[0-9a-f]{12}", fp_lower):
        direct = _fault_file_path(base_dir, fp_lower)
        if os.path.isfile(direct):
            try:
                with open(direct, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                pass

    all_records = _load_all_faults(base_dir)
    key_lower = key.lower()
    matches = [
        r
        for r in all_records
        if str(r.get("fault_id", "")).lower() == key_lower
        or str(r.get("fingerprint", "")).lower() == fp_lower
        or (re.fullmatch(r"[0-9a-f]+", fp_lower) and str(r.get("fingerprint", "")).lower().startswith(fp_lower))
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def list_faults(
    *,
    status: str | None = "OPEN",
    script: str | None = None,
    fault_dir: str | None = None,
) -> list[dict[str, Any]]:
    """列出符合条件的异常反馈单（status='ALL' 或 None 时返回全部状态）。"""
    base_dir = resolve_fault_dir(fault_dir)
    all_records = _load_all_faults(base_dir)

    want_status = ""
    if status is not None:
        st = str(status).strip().upper()
        if st and st != "ALL":
            want_status = _normalize_status(st)

    want_script = str(script or "").strip().lower()
    filtered: list[dict[str, Any]] = []
    for rec in all_records:
        if want_status and str(rec.get("status", "")).upper() != want_status:
            continue
        if want_script and str(rec.get("script", "")).strip().lower() != want_script:
            continue
        filtered.append(rec)
    return _sort_faults(filtered)


def resolve_fault(
    fault_id_or_fp: str,
    *,
    note: str = "",
    commit: str = "",
    status: str = "FIXED",
    fault_dir: str | None = None,
) -> dict[str, Any]:
    """关闭或更新异常反馈单状态（FIXED / IGNORED / OPEN），并同步刷新 index.json 与 OPEN_FAULTS.md。"""
    new_status = _normalize_status(status)
    base_dir = resolve_fault_dir(fault_dir)
    with _fault_dir_lock(base_dir):
        rec = get_fault(fault_id_or_fp, fault_dir=base_dir)
        if rec is None:
            raise FileNotFoundError(f"未找到故障单: {fault_id_or_fp}")

        updated = dict(rec)
        updated["status"] = new_status
        updated["resolution_note"] = sanitize_text(note).strip()
        updated["resolved_commit"] = sanitize_text(commit).strip()
        updated["last_seen"] = str(updated.get("last_seen") or _utc_now_iso())

        fp = str(updated["fingerprint"])
        _atomic_write_json(_fault_file_path(base_dir, fp), updated)
        _rebuild_index_and_markdown(base_dir)
    return updated


def summarize_faults(*, fault_dir: str | None = None, top_n: int = 5) -> dict[str, Any]:
    """汇总当前故障单统计（含 open_count / fixed_count / ignored_count / top_recurring / md_path）。"""
    base_dir = resolve_fault_dir(fault_dir)
    all_records = _load_all_faults(base_dir)
    index_path, md_path = _rebuild_index_and_markdown(base_dir, all_records)

    open_records = [r for r in all_records if r.get("status") == "OPEN"]
    fixed_records = [r for r in all_records if r.get("status") == "FIXED"]
    ignored_records = [r for r in all_records if r.get("status") == "IGNORED"]

    top_recurring = sorted(
        open_records,
        key=lambda r: (-int(r.get("count", 0)), SEVERITY_RANK.get(str(r.get("severity", "P1")), 1)),
    )[: max(1, int(top_n))]

    return {
        "schema_version": FAULT_SCHEMA_VERSION,
        "fault_dir": base_dir,
        "total_count": len(all_records),
        "open_count": len(open_records),
        "fixed_count": len(fixed_records),
        "ignored_count": len(ignored_records),
        "top_recurring": [
            {
                "fault_id": r.get("fault_id", ""),
                "fingerprint": r.get("fingerprint", ""),
                "script": r.get("script", ""),
                "error_code": r.get("error_code", ""),
                "severity": r.get("severity", "P1"),
                "count": int(r.get("count", 1)),
                "message": r.get("message", ""),
            }
            for r in top_recurring
        ],
        "index_path": index_path,
        "md_path": md_path,
    }


# ============================================================================
# CLI 挂钩契约（register_subparser / run_cli / main）
# ============================================================================


def _add_common_fault_flags(p: argparse.ArgumentParser, *, is_parent: bool = False) -> None:
    if is_parent:
        p.add_argument("--fault-dir", default=None, help="覆盖故障单存储目录（默认 E7_FAULT_DIR 或 ~/.weicoz-e7/faults）")
        p.add_argument("--json-out", action="store_true", default=False, help="输出标准 JSON 格式")
    else:
        p.add_argument("--fault-dir", default=argparse.SUPPRESS, help="覆盖故障单存储目录（默认 E7_FAULT_DIR 或 ~/.weicoz-e7/faults）")
        p.add_argument("--json-out", action="store_true", default=argparse.SUPPRESS, help="输出标准 JSON 格式")


def register_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """向 e7_cli.py 注册 `faults` 子命令（list / show / resolve / export）。"""
    p = subparsers.add_parser(
        "faults",
        help="《第七史诗》统一异常反馈单查询、详情、关闭与导出管理",
    )
    _add_common_fault_flags(p, is_parent=True)
    action_sub = p.add_subparsers(dest="faults_action", required=True)

    p_list = action_sub.add_parser("list", help="列出异常反馈单")
    p_list.add_argument("--status", default="OPEN", choices=["OPEN", "FIXED", "IGNORED", "ALL"], help="按状态筛选（默认 OPEN）")
    p_list.add_argument("--script", default=None, help="按脚本名筛选")
    _add_common_fault_flags(p_list)

    p_show = action_sub.add_parser("show", help="查看单条异常反馈单详情")
    p_show.add_argument("fault_id", help="故障单 fault_id（FLT-xxxxxxxxxxxx）或 fingerprint")
    _add_common_fault_flags(p_show)

    p_resolve = action_sub.add_parser("resolve", help="标记异常反馈单为已修复/忽略")
    p_resolve.add_argument("fault_id", help="故障单 fault_id 或 fingerprint")
    p_resolve.add_argument("--note", default="", help="修复说明或忽略原因")
    p_resolve.add_argument("--commit", default="", help="关联修复提交 SHA")
    p_resolve.add_argument("--status", default="FIXED", choices=list(VALID_STATUSES), help="目标状态（默认 FIXED）")
    _add_common_fault_flags(p_resolve)

    p_export = action_sub.add_parser("export", help="导出异常反馈单汇总报告（JSON/Markdown）")
    p_export.add_argument("--status", default="ALL", choices=["OPEN", "FIXED", "IGNORED", "ALL"], help="导出范围（默认 ALL）")
    p_export.add_argument("--script", default=None, help="按脚本名筛选")
    p_export.add_argument("--out", default="", help="可选导出 JSON 文件路径")
    _add_common_fault_flags(p_export)

    return p


def configure_utf8_stdio() -> None:
    """尽量将 stdout/stderr 重配置为 UTF-8（errors='replace'），避免 Windows GBK 控制台编码崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError, TypeError, NotImplementedError):
                pass


def _resolve_stream_encoding(target: Any) -> str | None:
    enc = getattr(target, "encoding", None)
    if enc:
        return str(enc)
    for attr in ("stream", "_stream"):
        inner = getattr(target, attr, None)
        if inner is not None:
            inner_enc = getattr(inner, "encoding", None)
            if inner_enc:
                return str(inner_enc)
    return None


def _can_encode_for_stream(text: str, target: Any) -> bool:
    enc = _resolve_stream_encoding(target)
    if not enc:
        return isinstance(target, io.StringIO)
    try:
        text.encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def safe_print_text(text: Any, *, stream: Any = None, flush: bool = False) -> None:
    """向任意编码流安全输出文本：先内存预检编码，避免窄编码器（GBK/cp936）或虚报编码流二次抛错。"""
    target = sys.stdout if stream is None else stream
    s = str(text)
    if not _can_encode_for_stream(s, target):
        enc = _resolve_stream_encoding(target) or "ascii"
        try:
            s = s.encode(enc, errors="replace").decode(enc, errors="replace")
        except LookupError:
            s = s.encode("ascii", errors="replace").decode("ascii")
    try:
        print(s, file=target, flush=flush)
    except UnicodeEncodeError:
        safe_s = s.encode("ascii", errors="replace").decode("ascii")
        print(safe_s, file=target, flush=flush)


def safe_print_json(payload: Any, *, stream: Any = None, indent: int = 2, flush: bool = False) -> None:
    """向任意编码流原子输出单份合法 JSON：优先 ensure_ascii=False，不可编码时降级 ensure_ascii=True 且绝不拼接双 JSON。"""
    target = sys.stdout if stream is None else stream
    rendered = json.dumps(payload, ensure_ascii=False, indent=indent)
    used_ascii = False
    if not _can_encode_for_stream(rendered, target):
        rendered = json.dumps(payload, ensure_ascii=True, indent=indent)
        used_ascii = True

    start_pos: int | None = None
    try:
        if hasattr(target, "flush"):
            target.flush()
        if hasattr(target, "tell") and hasattr(target, "seek") and hasattr(target, "truncate"):
            start_pos = target.tell()
    except (AttributeError, OSError, TypeError, ValueError, io.UnsupportedOperation):
        start_pos = None

    try:
        target.write(rendered + "\n")
        if flush and hasattr(target, "flush"):
            target.flush()
    except UnicodeEncodeError:
        if used_ascii:
            raise
        if start_pos is not None:
            try:
                target.seek(start_pos)
                target.truncate(start_pos)
            except (AttributeError, OSError, TypeError, ValueError, io.UnsupportedOperation):
                pass
        ascii_rendered = json.dumps(payload, ensure_ascii=True, indent=indent)
        target.write(ascii_rendered + "\n")
        if flush and hasattr(target, "flush"):
            target.flush()


def run_cli(args: Any) -> int:
    """`faults` 子命令统一执行入口（兼容 e7_cli.py 与独立脚本运行）。"""
    action = str(getattr(args, "faults_action", "") or "").strip().lower()
    fault_dir = getattr(args, "fault_dir", None)
    json_out = bool(getattr(args, "json_out", False))

    try:
        if action == "list":
            items = list_faults(
                status=getattr(args, "status", "OPEN"),
                script=getattr(args, "script", None),
                fault_dir=fault_dir,
            )
            payload: dict[str, Any] = {
                "schema_version": FAULT_SCHEMA_VERSION,
                "ok": True,
                "action": "list",
                "count": len(items),
                "faults": items,
            }
            if json_out:
                safe_print_json(payload)
            else:
                if not items:
                    safe_print_text("[faults] 无匹配的异常反馈单")
                else:
                    for r in items:
                        safe_print_text(
                            f"[{r['severity']}] {r['fault_id']} status={r['status']} count={r['count']} "
                            f"script={r['script']} code={r['error_code']} page={r['page_state']} msg={r['message']}"
                        )
            return 0

        if action == "show":
            fid = str(getattr(args, "fault_id", "") or "").strip()
            rec = get_fault(fid, fault_dir=fault_dir)
            if rec is None:
                err = {"ok": False, "action": "show", "error": f"未找到故障单: {fid}"}
                if json_out:
                    safe_print_json(err)
                else:
                    safe_print_text(f"[faults] 未找到故障单: {fid}", stream=sys.stderr)
                return 1
            if json_out:
                safe_print_json({"ok": True, "action": "show", "fault": rec})
            else:
                safe_print_json(rec)
            return 0

        if action == "resolve":
            fid = str(getattr(args, "fault_id", "") or "").strip()
            rec = resolve_fault(
                fid,
                note=str(getattr(args, "note", "") or ""),
                commit=str(getattr(args, "commit", "") or ""),
                status=str(getattr(args, "status", "FIXED") or "FIXED"),
                fault_dir=fault_dir,
            )
            if json_out:
                safe_print_json({"ok": True, "action": "resolve", "fault": rec})
            else:
                safe_print_text(f"[faults] 已更新 {rec['fault_id']} -> status={rec['status']} commit={rec['resolved_commit']}")
            return 0

        if action == "export":
            summary = summarize_faults(fault_dir=fault_dir)
            sanitized_summary = dict(summary)
            for path_key in ("fault_dir", "index_path", "md_path"):
                if path_key in sanitized_summary:
                    sanitized_summary[path_key] = sanitize_text(sanitized_summary[path_key])
            items = list_faults(
                status=getattr(args, "status", "ALL"),
                script=getattr(args, "script", None),
                fault_dir=fault_dir,
            )
            export_payload = {
                "schema_version": FAULT_SCHEMA_VERSION,
                "ok": True,
                "action": "export",
                "summary": sanitized_summary,
                "faults": items,
            }
            out_file = str(getattr(args, "out", "") or "").strip()
            if out_file:
                _atomic_write_json(out_file, export_payload)
                export_payload["exported_path"] = sanitize_text(os.path.abspath(out_file))
            if json_out or not out_file:
                safe_print_json(export_payload)
            else:
                safe_print_text(f"[faults] 已导出 {len(items)} 条故障单至 {export_payload['exported_path']}")
            return 0

        raise ValueError(f"不支持的 faults 子命令: {action!r}")
    except (ValueError, FileNotFoundError, OSError) as exc:
        err_payload = {"ok": False, "action": action, "error": str(exc)}
        if json_out:
            safe_print_json(err_payload)
        else:
            safe_print_text(f"[faults] 错误: {exc}", stream=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="《第七史诗》统一异常反馈单 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    configure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv or (raw_argv[0] != "faults" and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["faults", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    return run_cli(args)


if __name__ == "__main__":
    sys.exit(main())
