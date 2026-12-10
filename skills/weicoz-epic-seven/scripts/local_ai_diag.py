#!/usr/bin/env python3
"""《第七史诗》可选本地多模态异常诊断适配器（v1.0.0，零第三方依赖、零硬编码）。

仅在显式开启（enabled=True / --local-ai-diag）且已配置环境变量 LOCAL_AI_SUITE_URL、
并存在现场异常截图时，向本机/内网已部署的 weicoz-local-ai-suite 发起只读视觉诊断：
1. 调用 parse（OmniParser v2）提取界面 Top-N 控件摘要；
2. 可选调用 locate（Qwen3-VL-4B）获取目标坐标候选（仅作故障单附注参考）；
3. 调用 decide（d3-mini，基于结构化控件表与上下文文本，严禁让 d3-mini 盲看裸图）
   执行 5 类故障归因分类：network_disconnect / maintenance / ui_drift / popup_overlay / script_bug。

核心安全与降级护栏：
- 严禁硬编码任何私有 IP、端口、Token 或宿主机用户路径；
- 默认严格 opt-in（enabled=False 时 0 环境变量访问、0 进程/网络调用、立即返回 skipped）；
- 环境变量未配置、截图不存在、CLI 退出码 2/3、HTTP 502/503/504 内存护栏、超时或连接失败时
  绝对优雅降级，永不抛未捕获异常、永不阻塞主流程、永不重跑热循环；
- 全部输出经 fault_tracker.sanitize_text / sanitize_payload 递归脱敏并严格截断字节体积；
- 所有输出均标记 advisory_only=True，严禁直接用于实机点击或消费决策。
"""
from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import math
import os
import re
import subprocess
import sys
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import fault_tracker as ft  # noqa: E402

DIAG_SCHEMA_VERSION: str = "1.0.0"
ENV_LOCAL_AI_URL: str = "LOCAL_AI_SUITE_URL"
ENV_LOCAL_AI_TOKEN: str = "LOCAL_AI_SUITE_TOKEN"
ENV_LOCAL_AI_TIMEOUT: str = "LOCAL_AI_SUITE_TIMEOUT"

DEFAULT_DIAG_TIMEOUT_S: float = 8.0
MIN_STEP_BUDGET_S: float = 0.4
DEFAULT_MAX_ELEMENTS: int = 12
MAX_ELEMENTS_HARD_CAP: int = 20
MAX_DIAG_JSON_BYTES: int = 4096
MAX_CONTEXT_HINT_CHARS: int = 320
MAX_ELEMENT_CONTENT_CHARS: int = 80
MAX_ELEMENT_TYPE_CHARS: int = 32
MAX_TARGET_CHARS: int = 80
MAX_REASON_CHARS: int = 240
MAX_DECIDE_STATE_CHARS: int = 1400
MAX_IMAGE_FILE_BYTES: int = 16 * 1024 * 1024
MAX_HTTP_RESPONSE_BYTES: int = 16 * 1024 * 1024
DEFAULT_PARSE_CONF: float = 0.05

EXIT_OK: int = 0
EXIT_CONFIG_OR_USAGE: int = 2
EXIT_FALLBACK: int = 3

_ALLOWED_URL_SCHEMES: tuple[str, ...] = ("http", "https")

FAULT_ATTRIBUTION_CATEGORIES: dict[str, str] = {
    "network_disconnect": "Network disconnection, connection interrupted, retry popup, or error code 301/302",
    "maintenance": "Game server maintenance notice, version server unavailable, or forced client update",
    "ui_drift": "Expected UI layout changed, button moved/missing, resolution mismatch, or unrecognized screen",
    "popup_overlay": "Unexpected announcement, promotional banner, login reward, or modal overlay blocking UI",
    "script_bug": "Automation loop stuck, max steps exceeded, navigation timeout, or state transition bug",
}


class _EmptyResponseError(RuntimeError):
    """HTTP 响应正文为空。"""


class _ResponseTooLargeError(RuntimeError):
    """HTTP 响应正文超过硬体积上限。"""


def _has_control_or_whitespace(val: str) -> bool:
    return any(ord(c) <= 0x20 or ord(c) == 0x7F for c in val)


def _extract_runtime_secrets(raw_url: str = "", token: str = "") -> dict[str, list[str]]:
    """从本次运行的 URL 与 Token 提取待递归擦除清单（含 url / netloc / hostname / 裸 token）。"""
    url_exact: list[str] = []
    host_exact: list[str] = []
    clean_url = str(raw_url or "").strip()
    if clean_url:
        for cand in (clean_url, clean_url.rstrip("/")):
            if cand and cand not in url_exact:
                url_exact.append(cand)
        try:
            parsed = urllib.parse.urlsplit(clean_url)
            if parsed.netloc and parsed.netloc not in url_exact:
                url_exact.append(parsed.netloc)
            if parsed.hostname:
                host = parsed.hostname
                if ":" in host:
                    bracketed = f"[{host}]"
                    if bracketed not in url_exact:
                        url_exact.append(bracketed)
                if host not in host_exact:
                    host_exact.append(host)
        except ValueError:
            pass
    url_exact.sort(key=len, reverse=True)
    host_exact.sort(key=len, reverse=True)
    clean_tok = str(token or "").strip()
    tokens = [clean_tok] if clean_tok else []
    return {"urls": url_exact, "hosts": host_exact, "tokens": tokens}


_FIXED_SCHEMA_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "ok",
        "status",
        "called",
        "advisory_only",
        "transport",
        "reason",
        "exit_code",
        "fallback",
        "status_code",
        "context_hint",
        "elements_total",
        "elements",
        "locate",
        "attribution",
        "degraded_steps",
        "elapsed_s",
        "detail",
        "truncated",
        "id",
        "type",
        "content",
        "center",
        "box",
        "score",
        "target",
        "confidence",
        "category",
        "probabilities",
        "model",
        "step",
        *FAULT_ATTRIBUTION_CATEGORIES.keys(),
    }
)

_PROTECTED_ENUM_VALUES: dict[str, frozenset[str]] = {
    "status": frozenset({"ok", "partial", "skipped", "degraded"}),
    "category": frozenset({*FAULT_ATTRIBUTION_CATEGORIES.keys(), "unknown"}),
    "transport": frozenset({"cli", "http", "none"}),
    "step": frozenset({"parse", "locate", "decide"}),
}


def _scrub_runtime_str(text: str, runtime_secrets: dict[str, list[str]] | None) -> str:
    """对单条文本递归擦除运行时 Token、URL、netloc 与带词边界的 hostname，并与 fault_tracker.sanitize_text 组合脱敏。"""
    s = str(text or "")
    if not s:
        return ""
    secrets = runtime_secrets or {}
    for tok in secrets.get("tokens") or ():
        if tok and tok in s:
            s = s.replace(tok, "[REDACTED_TOKEN]")
    for u in secrets.get("urls") or ():
        if u:
            s = re.sub(re.escape(u), "[REDACTED_URL]", s, flags=re.IGNORECASE)
    s = ft.sanitize_text(s)
    for h in secrets.get("hosts") or ():
        if not h:
            continue
        escaped = re.escape(h)
        if "." in h or ":" in h:
            s = re.sub(rf"(?<![A-Za-z0-9._:-]){escaped}(?![A-Za-z0-9._:-])", "[REDACTED_URL]", s, flags=re.IGNORECASE)
        elif len(h) <= 3:
            # 短单标签主机名（如 ok / ai / box）仅在明确 URL/netloc/host 上下文出现时擦除，绝不误伤普通词或枚举
            s = re.sub(
                rf"((?://|@|\b(?:host|server|dial|connect)\s*[:=]?\s*)){escaped}(?![A-Za-z0-9_-])",
                r"\1[REDACTED_URL]",
                s,
                flags=re.IGNORECASE,
            )
            s = re.sub(
                rf"(?<![A-Za-z0-9_-]){escaped}(?=:\d{{1,5}}\b|/)",
                "[REDACTED_URL]",
                s,
                flags=re.IGNORECASE,
            )
        else:
            s = re.sub(rf"(?<![A-Za-z0-9_-]){escaped}(?![A-Za-z0-9_-])", "[REDACTED_URL]", s, flags=re.IGNORECASE)
    for tok in secrets.get("tokens") or ():
        if tok and tok in s:
            s = s.replace(tok, "[REDACTED_TOKEN]")
    return s


def _scrub_runtime_payload(obj: Any, runtime_secrets: dict[str, list[str]] | None, *, depth: int = 0) -> Any:
    if depth >= 8:
        return _scrub_runtime_str(str(obj), runtime_secrets)[:160]
    if obj is None or isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, str):
        return _scrub_runtime_str(obj, runtime_secrets)
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            raw_key = str(k)
            key_str = raw_key if raw_key in _FIXED_SCHEMA_KEYS else _scrub_runtime_str(raw_key, runtime_secrets)
            if ft._is_sensitive_dict_key(key_str) and not isinstance(v, (dict, list, tuple, set, frozenset)):
                cleaned[key_str] = "" if (v is None or v == "") else "[REDACTED]"
            elif (
                key_str in _PROTECTED_ENUM_VALUES
                and isinstance(v, str)
                and v in _PROTECTED_ENUM_VALUES[key_str]
            ):
                cleaned[key_str] = v
            else:
                cleaned[key_str] = _scrub_runtime_payload(v, runtime_secrets, depth=depth + 1)
        return cleaned
    if isinstance(obj, (list, tuple)):
        return [_scrub_runtime_payload(item, runtime_secrets, depth=depth + 1) for item in obj]
    if isinstance(obj, (set, frozenset)):
        return [_scrub_runtime_payload(item, runtime_secrets, depth=depth + 1) for item in sorted(obj, key=lambda x: str(x))]
    return _scrub_runtime_str(str(obj), runtime_secrets)


def _truncate_utf8(text: str, max_utf8_bytes: int) -> str:
    if max_utf8_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_utf8_bytes:
        return text
    if max_utf8_bytes <= 3:
        return raw[:max_utf8_bytes].decode("utf-8", errors="ignore")
    return raw[: max_utf8_bytes - 3].decode("utf-8", errors="ignore") + "..."


def _clean_str(
    value: Any,
    max_chars: int,
    *,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> str:
    """经运行时凭据擦除与 fault_tracker.sanitize_text 脱敏、折叠换行并截断至 max_chars。"""
    if value is None:
        return ""
    cleaned = _scrub_runtime_str(str(value), runtime_secrets)
    cleaned = " ".join(cleaned.splitlines()).strip()
    if max_chars > 3 and len(cleaned) > max_chars:
        return cleaned[: max_chars - 3] + "..."
    return cleaned[:max_chars] if max_chars > 0 else ""


def _parse_positive_timeout(value: Any, fallback: float) -> float:
    if isinstance(value, bool) or value is None:
        return fallback
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return fallback
    if math.isnan(fval) or math.isinf(fval) or fval <= 0.0:
        return fallback
    return fval


def discover_local_ai_cli(search_roots: Sequence[str] | None = None) -> str | None:
    """动态发现本机已安装的 weicoz-local-ai-suite CLI（零硬编码宿主机用户名）。

    默认按优先级查找：
      1. ~/.agents/skill-tiers/library/weicoz-local-ai-suite/scripts/local_ai_suite.py
      2. ~/.agents/skills/weicoz-local-ai-suite/scripts/local_ai_suite.py
    """
    if search_roots is not None:
        candidates = [
            os.path.join(os.path.expanduser(str(root)), "scripts", "local_ai_suite.py")
            for root in search_roots
            if str(root).strip()
        ]
    else:
        home = os.path.expanduser("~")
        candidates = [
            os.path.join(
                home,
                ".agents",
                "skill-tiers",
                "library",
                "weicoz-local-ai-suite",
                "scripts",
                "local_ai_suite.py",
            ),
            os.path.join(
                home,
                ".agents",
                "skills",
                "weicoz-local-ai-suite",
                "scripts",
                "local_ai_suite.py",
            ),
        ]

    for cand in candidates:
        try:
            resolved = os.path.realpath(cand)
            if os.path.isfile(resolved):
                return resolved
        except OSError:
            continue
    return None


def resolve_local_ai_config(
    timeout_s: float | None = DEFAULT_DIAG_TIMEOUT_S,
    *,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """解析并校验 LOCAL_AI_SUITE_* 环境变量（绝不回显或落盘明文 URL/Token）。"""
    env_map = os.environ if env is None else env
    raw_url = str(env_map.get(ENV_LOCAL_AI_URL, "") or "").strip().rstrip("/")
    token = str(env_map.get(ENV_LOCAL_AI_TOKEN, "") or "").strip()

    req_timeout = _parse_positive_timeout(timeout_s, DEFAULT_DIAG_TIMEOUT_S)
    env_timeout_raw = str(env_map.get(ENV_LOCAL_AI_TIMEOUT, "") or "").strip()
    env_timeout = _parse_positive_timeout(env_timeout_raw, 0.0) if env_timeout_raw else 0.0
    if timeout_s is None and env_timeout > 0.0:
        eff_timeout = env_timeout
    elif env_timeout > 0.0:
        eff_timeout = min(req_timeout, env_timeout)
    else:
        eff_timeout = req_timeout

    if not raw_url:
        return {
            "configured": False,
            "reason": "env_not_configured",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }

    if _has_control_or_whitespace(raw_url):
        return {
            "configured": False,
            "reason": "invalid_url",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }

    try:
        parsed = urllib.parse.urlsplit(raw_url)
    except ValueError:
        return {
            "configured": False,
            "reason": "invalid_url",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc or not parsed.hostname:
        return {
            "configured": False,
            "reason": "invalid_url",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }
    hostport = parsed.netloc.rsplit("@", 1)[-1]
    if "[" in hostport or "]" in hostport:
        m_v6 = re.fullmatch(r"\[([^\]]+)\](?::(\d{1,5}))?", hostport)
        if not m_v6:
            return {
                "configured": False,
                "reason": "invalid_url",
                "url": "",
                "token": "",
                "timeout_s": eff_timeout,
            }
        try:
            ipaddress.IPv6Address(m_v6.group(1).split("%", 1)[0])
        except ValueError:
            return {
                "configured": False,
                "reason": "invalid_url",
                "url": "",
                "token": "",
                "timeout_s": eff_timeout,
            }
    try:
        port = parsed.port
    except ValueError:
        return {
            "configured": False,
            "reason": "invalid_url",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }
    if port is not None and not (1 <= port <= 65535):
        return {
            "configured": False,
            "reason": "invalid_url",
            "url": "",
            "token": "",
            "timeout_s": eff_timeout,
        }

    return {
        "configured": True,
        "reason": "",
        "url": raw_url,
        "netloc": parsed.netloc,
        "hostname": parsed.hostname,
        "token": token,
        "timeout_s": eff_timeout,
    }


def _extract_xy(val: Any) -> list[int] | None:
    if isinstance(val, (list, tuple)) and len(val) == 2:
        try:
            x, y = float(val[0]), float(val[1])
            if not (math.isnan(x) or math.isinf(x) or math.isnan(y) or math.isinf(y)):
                return [int(round(x)), int(round(y))]
        except (TypeError, ValueError):
            return None
    return None


def _extract_box(val: Any) -> list[int] | None:
    if isinstance(val, (list, tuple)) and len(val) == 4:
        try:
            nums = [float(v) for v in val]
            if all(not (math.isnan(n) or math.isinf(n)) for n in nums):
                return [int(round(n)) for n in nums]
        except (TypeError, ValueError):
            return None
    return None


def _summarize_elements(raw_parse: Any, *, max_elements: int = DEFAULT_MAX_ELEMENTS) -> tuple[list[dict[str, Any]], int]:
    """提取并脱敏 OmniParser Top-N 控件摘要。"""
    cap = max(1, min(int(max_elements), MAX_ELEMENTS_HARD_CAP))
    if not isinstance(raw_parse, dict):
        return [], 0
    raw_list = raw_parse.get("elements")
    if not isinstance(raw_list, list):
        raw_list = raw_parse.get("items")
    if not isinstance(raw_list, list):
        return [], 0

    total = raw_parse.get("count")
    if isinstance(total, bool) or not isinstance(total, int) or total < len(raw_list):
        total = len(raw_list)

    indexed: list[tuple[float, int, dict[str, Any]]] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            continue
        score_raw = item.get("score")
        if score_raw is None:
            score_raw = item.get("conf")
        if score_raw is None:
            score_raw = item.get("confidence")
        score_val: float | None = None
        if score_raw is not None and not isinstance(score_raw, bool):
            try:
                sf = float(score_raw)
                if not (math.isnan(sf) or math.isinf(sf)):
                    score_val = round(sf, 3)
            except (TypeError, ValueError):
                score_val = None

        box = _extract_box(item.get("box") or item.get("bbox"))
        center = _extract_xy(item.get("center"))
        if center is None and box is not None:
            center = [int(round((box[0] + box[2]) / 2.0)), int(round((box[1] + box[3]) / 2.0))]

        raw_id = item.get("id")
        el_id = int(raw_id) if isinstance(raw_id, int) and not isinstance(raw_id, bool) else idx
        el_type = _clean_str(item.get("type") or item.get("kind") or "control", MAX_ELEMENT_TYPE_CHARS) or "control"
        content = _clean_str(
            item.get("content") or item.get("text") or item.get("label") or "",
            MAX_ELEMENT_CONTENT_CHARS,
        )

        entry: dict[str, Any] = {
            "id": el_id,
            "type": el_type,
            "content": content,
            "center": center,
        }
        if box is not None:
            entry["box"] = box
        if score_val is not None:
            entry["score"] = score_val

        sort_score = score_val if score_val is not None else -1.0
        indexed.append((sort_score, idx, entry))

    has_any_score = any(s >= 0.0 for s, _, _ in indexed)
    if has_any_score:
        indexed.sort(key=lambda t: (-t[0], t[1]))
    top = [entry for _, _, entry in indexed[:cap]]
    return top, int(total)


def _summarize_locate(raw_locate: Any, target: str) -> dict[str, Any] | None:
    if not isinstance(raw_locate, dict):
        return None
    box = _extract_box(raw_locate.get("box") or raw_locate.get("bbox"))
    center = _extract_xy(raw_locate.get("center"))
    if center is None and box is not None:
        center = [int(round((box[0] + box[2]) / 2.0)), int(round((box[1] + box[3]) / 2.0))]
    out: dict[str, Any] = {
        "target": _clean_str(target, MAX_TARGET_CHARS),
        "center": center,
    }
    if box is not None:
        out["box"] = box
    score_raw = raw_locate.get("confidence") if raw_locate.get("confidence") is not None else raw_locate.get("score")
    if score_raw is not None and not isinstance(score_raw, bool):
        try:
            sf = float(score_raw)
            if not (math.isnan(sf) or math.isinf(sf)):
                out["confidence"] = round(sf, 3)
        except (TypeError, ValueError):
            pass
    return out


def _summarize_attribution(raw_decide: Any, *, question_name: str = "fault_category") -> dict[str, Any] | None:
    if not isinstance(raw_decide, dict):
        return None
    answers = raw_decide.get("answers")
    ans = answers.get(question_name) if isinstance(answers, dict) else None
    if not isinstance(ans, dict):
        return None
    raw_choice = str(ans.get("choice") or "").strip().lower()
    category = raw_choice if raw_choice in FAULT_ATTRIBUTION_CATEGORIES else "unknown"

    probs_clean: dict[str, float] = {}
    raw_probs = ans.get("probabilities")
    if isinstance(raw_probs, dict):
        for k, v in raw_probs.items():
            key = str(k).strip().lower()
            if key in FAULT_ATTRIBUTION_CATEGORIES and not isinstance(v, bool):
                try:
                    fv = float(v)
                    if not (math.isnan(fv) or math.isinf(fv)):
                        probs_clean[key] = round(fv, 4)
                except (TypeError, ValueError):
                    continue

    conf_val: float | None = None
    raw_conf = ans.get("confidence")
    if raw_conf is not None and not isinstance(raw_conf, bool):
        try:
            cf = float(raw_conf)
            if not (math.isnan(cf) or math.isinf(cf)):
                conf_val = round(cf, 4)
        except (TypeError, ValueError):
            conf_val = None
    if conf_val is None and category in probs_clean:
        conf_val = probs_clean[category]

    model_name = _clean_str(raw_decide.get("routed_worker") or raw_decide.get("model") or "d3-mini", 48)
    return {
        "category": category,
        "confidence": conf_val,
        "probabilities": probs_clean,
        "model": model_name or "d3-mini",
    }


def _build_decide_state_text(context_hint: str, elements: list[dict[str, Any]]) -> str:
    lines: list[str] = ["Epic Seven automation failure diagnostic context:"]
    if context_hint:
        lines.append(f"Context: {context_hint}")
    if elements:
        lines.append("Detected UI elements (OmniParser Top-N):")
        for el in elements[:12]:
            xy = el.get("center")
            xy_txt = f"({xy[0]},{xy[1]})" if isinstance(xy, list) and len(xy) == 2 else "(?,?)"
            content = el.get("content") or ""
            lines.append(f"- [{el.get('id', 0)}] {el.get('type', 'control')} \"{content}\" @{xy_txt}")
    else:
        lines.append("Detected UI elements: none")
    joined = "\n".join(lines)
    if len(joined) > MAX_DECIDE_STATE_CHARS:
        return joined[: MAX_DECIDE_STATE_CHARS - 3] + "..."
    return joined


def truncate_diag_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = MAX_DIAG_JSON_BYTES,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """递归脱敏、擦除运行时凭据/端点并强制收敛 UTF-8 序列化字节体积，绝不超限。"""
    cap = max(128, int(max_bytes))
    cleaned: dict[str, Any] = _scrub_runtime_payload(dict(payload), runtime_secrets)
    cleaned["advisory_only"] = True

    def _size_bytes(obj: dict[str, Any]) -> int:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if _size_bytes(cleaned) <= cap:
        return cleaned

    cleaned["truncated"] = True
    elements = cleaned.get("elements")
    if isinstance(elements, list):
        while elements and _size_bytes(cleaned) > cap:
            elements.pop()

    for key, byte_limit in (("context_hint", 160), ("detail", 140), ("reason", 120)):
        if _size_bytes(cleaned) <= cap:
            break
        val = cleaned.get(key)
        if isinstance(val, str) and len(val.encode("utf-8")) > byte_limit:
            cleaned[key] = _truncate_utf8(val, byte_limit)

    for drop_key in ("locate", "degraded_steps", "attribution", "detail", "context_hint"):
        if _size_bytes(cleaned) <= cap:
            break
        cleaned.pop(drop_key, None)

    if _size_bytes(cleaned) > cap:
        cleaned["elements"] = []

    if _size_bytes(cleaned) > cap:
        minimal: dict[str, Any] = {
            "schema_version": _truncate_utf8(str(cleaned.get("schema_version") or DIAG_SCHEMA_VERSION), 24),
            "ok": bool(cleaned.get("ok", False)),
            "status": _truncate_utf8(str(cleaned.get("status") or "degraded"), 24),
            "advisory_only": True,
            "truncated": True,
            "reason": _truncate_utf8(str(cleaned.get("reason") or "truncated"), 80),
        }
        budget_reason = 80
        while _size_bytes(minimal) > cap and budget_reason > 0:
            budget_reason = max(0, budget_reason - 16)
            minimal["reason"] = _truncate_utf8(minimal["reason"], budget_reason)
        if _size_bytes(minimal) > cap:
            minimal.pop("reason", None)
        if _size_bytes(minimal) > cap:
            minimal = {"ok": bool(cleaned.get("ok", False)), "advisory_only": True, "truncated": True}
        return minimal
    return cleaned


def _parse_fallback_stderr(
    stderr_text: str,
    *,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> tuple[int | None, str]:
    raw = (stderr_text or "").strip()
    if not raw:
        return None, ""
    for line in reversed(raw.splitlines()):
        cand = line.strip()
        if cand.startswith("{") and cand.endswith("}"):
            try:
                obj = json.loads(cand)
                if isinstance(obj, dict):
                    code = obj.get("status_code")
                    sc = int(code) if isinstance(code, int) and not isinstance(code, bool) else None
                    rsn = _clean_str(
                        obj.get("reason") or obj.get("detail") or "",
                        MAX_REASON_CHARS,
                        runtime_secrets=runtime_secrets,
                    )
                    return sc, rsn
            except (json.JSONDecodeError, ValueError):
                pass
    return None, _clean_str(raw, MAX_REASON_CHARS, runtime_secrets=runtime_secrets)


def _invoke_cli(
    cli_path: str,
    subcmd_args: list[str],
    *,
    timeout_s: float,
    env: dict[str, str],
    subproc_run_fn: Callable[..., Any] | None = None,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> tuple[str, dict[str, Any] | None, dict[str, Any]]:
    runner = subproc_run_fn or subprocess.run
    utf8_env = dict(env)
    utf8_env["PYTHONIOENCODING"] = "utf-8"
    utf8_env["PYTHONUTF8"] = "1"
    cmd = [sys.executable, "-X", "utf8", cli_path, "--timeout", f"{max(0.5, timeout_s):.2f}", *subcmd_args]
    try:
        proc = runner(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0.5, timeout_s) + 0.5,
            env=utf8_env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "timeout",
                "detail": _clean_str(f"CLI timeout ({timeout_s:.1f}s): {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except OSError as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "cli_os_error",
                "detail": _clean_str(f"{type(exc).__name__}: {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )

    rc = int(getattr(proc, "returncode", 1))
    stdout_txt = str(getattr(proc, "stdout", "") or "")
    stderr_txt = str(getattr(proc, "stderr", "") or "")

    if rc == EXIT_OK:
        if not stdout_txt.strip():
            return (
                "degraded",
                None,
                {
                    "exit_code": EXIT_FALLBACK,
                    "fallback": True,
                    "status_code": None,
                    "reason": "empty_response",
                    "detail": "CLI stdout is empty",
                },
            )
        try:
            parsed = json.loads(stdout_txt)
            if not isinstance(parsed, dict):
                return (
                    "degraded",
                    None,
                    {
                        "exit_code": rc,
                        "fallback": True,
                        "status_code": None,
                        "reason": "invalid_json_type",
                        "detail": "CLI stdout JSON root is not an object",
                    },
                )
            return "ok", parsed, {"exit_code": EXIT_OK}
        except json.JSONDecodeError as exc:
            return (
                "degraded",
                None,
                {
                    "exit_code": rc,
                    "fallback": True,
                    "status_code": None,
                    "reason": "invalid_json",
                    "detail": _clean_str(f"JSONDecodeError: {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
                },
            )

    if rc == EXIT_CONFIG_OR_USAGE:
        _, detail = _parse_fallback_stderr(stderr_txt, runtime_secrets=runtime_secrets)
        return (
            "skipped",
            None,
            {
                "exit_code": EXIT_CONFIG_OR_USAGE,
                "fallback": False,
                "status_code": None,
                "reason": "cli_config_error",
                "detail": detail,
            },
        )

    if rc == EXIT_FALLBACK:
        sc, detail = _parse_fallback_stderr(stderr_txt, runtime_secrets=runtime_secrets)
        reason = "host_memory_guard" if sc == 503 else "gateway_fallback"
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": sc,
                "reason": reason,
                "detail": detail,
            },
        )

    _, detail = _parse_fallback_stderr(stderr_txt, runtime_secrets=runtime_secrets)
    return (
        "degraded",
        None,
        {
            "exit_code": rc,
            "fallback": True,
            "status_code": None,
            "reason": f"cli_exit_{rc}",
            "detail": detail,
        },
    )


def _http_json_request(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    *,
    token: str,
    timeout_s: float,
    max_response_bytes: int = MAX_HTTP_RESPONSE_BYTES,
) -> Any:
    url = f"{base_url}{path}"
    headers: dict[str, str] = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    # 局域网/回环调用显式绕过系统代理，与 weicoz-local-ai-suite 一致
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    limit = max(1024, int(max_response_bytes))
    with opener.open(req, timeout=max(0.5, timeout_s)) as resp:
        raw_bytes = resp.read(limit + 1)
        if len(raw_bytes) > limit:
            raise _ResponseTooLargeError(f"HTTP response exceeds {limit} bytes")
        raw = raw_bytes.decode("utf-8", errors="replace")
        if not raw.strip():
            raise _EmptyResponseError("HTTP response body is empty")
        return json.loads(raw)


def _invoke_http(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    *,
    token: str,
    timeout_s: float,
    http_call_fn: Callable[..., Any] | None = None,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> tuple[str, dict[str, Any] | None, dict[str, Any]]:
    caller = http_call_fn or _http_json_request
    try:
        data = caller(base_url, path, payload, token=token, timeout_s=timeout_s)
        if isinstance(data, str) and not data.strip():
            return (
                "degraded",
                None,
                {
                    "exit_code": EXIT_FALLBACK,
                    "fallback": True,
                    "status_code": None,
                    "reason": "empty_response",
                    "detail": "HTTP response body is empty",
                },
            )
        if not isinstance(data, dict):
            return (
                "degraded",
                None,
                {
                    "exit_code": EXIT_FALLBACK,
                    "fallback": True,
                    "status_code": None,
                    "reason": "invalid_json_type",
                    "detail": "HTTP JSON root is not an object",
                },
            )
        return "ok", data, {"exit_code": EXIT_OK}
    except _EmptyResponseError as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "empty_response",
                "detail": _clean_str(str(exc), MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except _ResponseTooLargeError as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "response_too_large",
                "detail": _clean_str(str(exc), MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except urllib.error.HTTPError as exc:
        body_txt = ""
        try:
            body_txt = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        finally:
            if hasattr(exc, "close"):
                try:
                    exc.close()
                except Exception:
                    pass
        code = int(getattr(exc, "code", 0) or 0)
        is_guard = code in (502, 503, 504)
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK if is_guard else 1,
                "fallback": True,
                "status_code": code,
                "reason": "host_memory_guard" if code == 503 else (f"http_{code}_fallback" if is_guard else f"http_{code}"),
                "detail": _clean_str(f"HTTP {code}: {body_txt}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except http.client.HTTPException as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "http_protocol_error",
                "detail": _clean_str(f"{type(exc).__name__}: {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except TimeoutError as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "timeout",
                "detail": _clean_str(f"Timeout ({timeout_s:.1f}s): {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except urllib.error.URLError as exc:
        rsn_obj = getattr(exc, "reason", None)
        is_timeout = isinstance(rsn_obj, TimeoutError) or "timed out" in str(exc).lower()
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": "timeout" if is_timeout else "connection_error",
                "detail": _clean_str(f"URLError: {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return (
            "degraded",
            None,
            {
                "exit_code": EXIT_FALLBACK,
                "fallback": True,
                "status_code": None,
                "reason": f"{type(exc).__name__}",
                "detail": _clean_str(f"{type(exc).__name__}: {exc}", MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            },
        )


def _base_result(
    *,
    status: str,
    ok: bool,
    called: bool,
    reason: str = "",
    exit_code: int | None = None,
    fallback: bool = False,
    status_code: int | None = None,
    transport: str = "none",
    context_hint: str = "",
    detail: str = "",
    elapsed_s: float = 0.0,
    runtime_secrets: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schema_version": DIAG_SCHEMA_VERSION,
        "ok": ok,
        "status": status,
        "called": called,
        "advisory_only": True,
        "transport": transport,
        "reason": _clean_str(reason, MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
        "exit_code": exit_code,
        "fallback": fallback,
        "status_code": status_code,
        "context_hint": _clean_str(context_hint, MAX_CONTEXT_HINT_CHARS, runtime_secrets=runtime_secrets),
        "elements_total": 0,
        "elements": [],
        "locate": None,
        "attribution": None,
        "elapsed_s": round(max(0.0, float(elapsed_s)), 3),
    }
    if detail:
        out["detail"] = _clean_str(detail, MAX_REASON_CHARS, runtime_secrets=runtime_secrets)
    return truncate_diag_payload(out, runtime_secrets=runtime_secrets)


def diagnose_unknown_screen(
    image_path: str | None,
    context_hint: str = "",
    enabled: bool = False,
    timeout_s: float = DEFAULT_DIAG_TIMEOUT_S,
    *,
    locate_target: str = "",
    enable_decide: bool = True,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
    transport: str = "auto",
    cli_path: str | None = None,
    subproc_run_fn: Callable[..., Any] | None = None,
    http_call_fn: Callable[..., dict[str, Any]] | None = None,
    env: dict[str, str] | None = None,
    clock_fn: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """可选调用 weicoz-local-ai-suite 对异常现场截图执行只读视觉诊断与故障归因。

    - enabled=False：立即静默返回 skipped（0 进程/0 网络/0 文件读取）；
    - 无现场截图或未配置 LOCAL_AI_SUITE_URL：立即静默返回 skipped；
    - 退出码 2/3、HTTP 503 内存护栏、超时、连接失败或任意异常：优雅降级永不抛出。
    """
    clean_hint = _clean_str(context_hint, MAX_CONTEXT_HINT_CHARS)
    if not enabled:
        return _base_result(status="skipped", ok=False, called=False, reason="disabled", context_hint=clean_hint)

    env_map = os.environ if env is None else env
    runtime_secrets = _extract_runtime_secrets(
        str(env_map.get(ENV_LOCAL_AI_URL, "") or ""),
        str(env_map.get(ENV_LOCAL_AI_TOKEN, "") or ""),
    )
    clean_hint = _clean_str(context_hint, MAX_CONTEXT_HINT_CHARS, runtime_secrets=runtime_secrets)

    t0 = clock_fn()
    try:
        raw_path = str(image_path or "").strip()
        if not raw_path:
            return _base_result(
                status="skipped",
                ok=False,
                called=False,
                reason="missing_screenshot",
                context_hint=clean_hint,
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )
        expanded_path = os.path.abspath(os.path.expanduser(raw_path))
        if not os.path.isfile(expanded_path):
            return _base_result(
                status="skipped",
                ok=False,
                called=False,
                reason="missing_screenshot",
                context_hint=clean_hint,
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )

        if os.path.getsize(expanded_path) > MAX_IMAGE_FILE_BYTES:
            return _base_result(
                status="degraded",
                ok=False,
                called=False,
                reason="image_too_large",
                exit_code=EXIT_FALLBACK,
                fallback=True,
                context_hint=clean_hint,
                detail=f"Screenshot exceeds {MAX_IMAGE_FILE_BYTES} bytes",
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )

        cfg = resolve_local_ai_config(timeout_s, env=env)
        if not cfg["configured"]:
            return _base_result(
                status="skipped",
                ok=False,
                called=False,
                reason=str(cfg["reason"] or "env_not_configured"),
                context_hint=clean_hint,
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )
        runtime_secrets = _extract_runtime_secrets(cfg["url"], cfg["token"])

        eff_timeout = float(cfg["timeout_s"])
        deadline = t0 + eff_timeout
        mode = str(transport or "auto").strip().lower()
        resolved_cli: str | None = None

        if mode == "http" or http_call_fn is not None:
            use_transport = "http"
        elif mode == "cli" or cli_path is not None or subproc_run_fn is not None:
            resolved_cli = cli_path if cli_path else discover_local_ai_cli()
            if not resolved_cli and subproc_run_fn is None:
                return _base_result(
                    status="skipped",
                    ok=False,
                    called=False,
                    reason="cli_not_found",
                    transport="cli",
                    context_hint=clean_hint,
                    elapsed_s=clock_fn() - t0,
                    runtime_secrets=runtime_secrets,
                )
            resolved_cli = resolved_cli or "local_ai_suite.py"
            use_transport = "cli"
        else:
            resolved_cli = discover_local_ai_cli()
            use_transport = "cli" if resolved_cli else "http"

        sub_env: dict[str, str] = dict(env_map)
        sub_env[ENV_LOCAL_AI_URL] = cfg["url"]
        if cfg["token"]:
            sub_env[ENV_LOCAL_AI_TOKEN] = cfg["token"]
        sub_env["PYTHONIOENCODING"] = "utf-8"
        sub_env["PYTHONUTF8"] = "1"

        def _remaining() -> float:
            return max(0.0, deadline - clock_fn())

        b64_cache: str | None = None

        def _get_b64() -> str:
            nonlocal b64_cache
            if b64_cache is None:
                with open(expanded_path, "rb") as fh:
                    raw_img = fh.read(MAX_IMAGE_FILE_BYTES + 1)
                if len(raw_img) > MAX_IMAGE_FILE_BYTES:
                    raise ValueError(f"image exceeds {MAX_IMAGE_FILE_BYTES} bytes")
                b64_cache = base64.b64encode(raw_img).decode("ascii")
            return b64_cache

        # ---- Step 1: OmniParser 控件表提取（必选主步骤） ----
        rem_parse = _remaining()
        if rem_parse < MIN_STEP_BUDGET_S:
            return _base_result(
                status="degraded",
                ok=False,
                called=False,
                reason="timeout",
                exit_code=EXIT_FALLBACK,
                fallback=True,
                transport=use_transport,
                context_hint=clean_hint,
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )

        if use_transport == "cli":
            assert resolved_cli is not None
            outcome, parse_data, meta = _invoke_cli(
                resolved_cli,
                ["parse", expanded_path, "--conf", str(DEFAULT_PARSE_CONF)],
                timeout_s=rem_parse,
                env=sub_env,
                subproc_run_fn=subproc_run_fn,
                runtime_secrets=runtime_secrets,
            )
        else:
            outcome, parse_data, meta = _invoke_http(
                cfg["url"],
                "/v1/omniparser",
                {"image": _get_b64(), "conf": DEFAULT_PARSE_CONF, "caption": False, "draw": False},
                token=cfg["token"],
                timeout_s=rem_parse,
                http_call_fn=http_call_fn,
                runtime_secrets=runtime_secrets,
            )

        if outcome != "ok" or parse_data is None:
            return _base_result(
                status=outcome,
                ok=False,
                called=True,
                reason=str(meta.get("reason") or "parse_failed"),
                exit_code=meta.get("exit_code"),
                fallback=bool(meta.get("fallback", False)),
                status_code=meta.get("status_code"),
                transport=use_transport,
                context_hint=clean_hint,
                detail=str(meta.get("detail") or ""),
                elapsed_s=clock_fn() - t0,
                runtime_secrets=runtime_secrets,
            )

        elements, elements_total = _summarize_elements(parse_data, max_elements=max_elements)
        degraded_steps: list[dict[str, Any]] = []
        gateway_fallback_hit = False

        # ---- Step 2: 可选 Qwen3-VL-4B 目标坐标候选（仅作故障单参考） ----
        locate_summary: dict[str, Any] | None = None
        clean_target = _clean_str(locate_target, MAX_TARGET_CHARS, runtime_secrets=runtime_secrets)
        if clean_target:
            rem_loc = _remaining()
            if rem_loc >= MIN_STEP_BUDGET_S:
                if use_transport == "cli":
                    assert resolved_cli is not None
                    loc_outcome, loc_data, loc_meta = _invoke_cli(
                        resolved_cli,
                        ["locate", expanded_path, f"--target={clean_target}"],
                        timeout_s=rem_loc,
                        env=sub_env,
                        subproc_run_fn=subproc_run_fn,
                        runtime_secrets=runtime_secrets,
                    )
                else:
                    loc_outcome, loc_data, loc_meta = _invoke_http(
                        cfg["url"],
                        "/v1/vlm/locate",
                        {"image": _get_b64(), "target": clean_target},
                        token=cfg["token"],
                        timeout_s=rem_loc,
                        http_call_fn=http_call_fn,
                        runtime_secrets=runtime_secrets,
                    )
                if loc_outcome == "ok" and loc_data is not None:
                    locate_summary = _summarize_locate(loc_data, clean_target)
                else:
                    degraded_steps.append(
                        {
                            "step": "locate",
                            "reason": str(loc_meta.get("reason") or "locate_failed"),
                            "exit_code": loc_meta.get("exit_code"),
                            "status_code": loc_meta.get("status_code"),
                        }
                    )
                    if loc_meta.get("fallback"):
                        gateway_fallback_hit = True
            else:
                degraded_steps.append({"step": "locate", "reason": "budget_exhausted", "exit_code": EXIT_FALLBACK})
                gateway_fallback_hit = True

        # ---- Step 3: 可选 d3-mini 故障归因分类（基于结构化控件表与上下文文本） ----
        attribution: dict[str, Any] | None = None
        if enable_decide and not gateway_fallback_hit:
            rem_dec = _remaining()
            if rem_dec >= MIN_STEP_BUDGET_S:
                state_text = _build_decide_state_text(clean_hint, elements)
                if use_transport == "cli":
                    assert resolved_cli is not None
                    cli_args = [
                        "decide",
                        "--model",
                        "d3-mini",
                        "--question-name",
                        "fault_category",
                        f"--state={state_text}",
                    ]
                    for cat_k, cat_desc in FAULT_ATTRIBUTION_CATEGORIES.items():
                        cli_args.extend(["--choice", f"{cat_k}={cat_desc}"])
                    dec_outcome, dec_data, dec_meta = _invoke_cli(
                        resolved_cli,
                        cli_args,
                        timeout_s=rem_dec,
                        env=sub_env,
                        subproc_run_fn=subproc_run_fn,
                        runtime_secrets=runtime_secrets,
                    )
                else:
                    dec_payload = {
                        "model": "d3-mini",
                        "state": state_text,
                        "questions": {
                            "fault_category": {
                                "type": "choice",
                                "criteria": dict(FAULT_ATTRIBUTION_CATEGORIES),
                            }
                        },
                    }
                    dec_outcome, dec_data, dec_meta = _invoke_http(
                        cfg["url"],
                        "/v1/systemone",
                        dec_payload,
                        token=cfg["token"],
                        timeout_s=rem_dec,
                        http_call_fn=http_call_fn,
                        runtime_secrets=runtime_secrets,
                    )
                if dec_outcome == "ok" and dec_data is not None:
                    attribution = _summarize_attribution(dec_data, question_name="fault_category")
                else:
                    degraded_steps.append(
                        {
                            "step": "decide",
                            "reason": str(dec_meta.get("reason") or "decide_failed"),
                            "exit_code": dec_meta.get("exit_code"),
                            "status_code": dec_meta.get("status_code"),
                        }
                    )
            else:
                degraded_steps.append({"step": "decide", "reason": "budget_exhausted", "exit_code": EXIT_FALLBACK})

        final_status = "partial" if degraded_steps else "ok"
        result: dict[str, Any] = {
            "schema_version": DIAG_SCHEMA_VERSION,
            "ok": True,
            "status": final_status,
            "called": True,
            "advisory_only": True,
            "transport": use_transport,
            "reason": "",
            "exit_code": EXIT_OK,
            "fallback": False,
            "status_code": None,
            "context_hint": clean_hint,
            "elements_total": elements_total,
            "elements": elements,
            "locate": locate_summary,
            "attribution": attribution,
            "elapsed_s": round(max(0.0, clock_fn() - t0), 3),
        }
        if degraded_steps:
            result["degraded_steps"] = degraded_steps
        return truncate_diag_payload(result, runtime_secrets=runtime_secrets)
    except Exception as exc:
        return _base_result(
            status="degraded",
            ok=False,
            called=False,
            reason=f"unexpected_error:{type(exc).__name__}",
            exit_code=EXIT_FALLBACK,
            fallback=True,
            context_hint=clean_hint,
            detail=_clean_str(str(exc), MAX_REASON_CHARS, runtime_secrets=runtime_secrets),
            elapsed_s=max(0.0, clock_fn() - t0),
            runtime_secrets=runtime_secrets,
        )
