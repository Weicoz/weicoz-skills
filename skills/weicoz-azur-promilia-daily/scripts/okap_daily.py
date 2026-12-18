#!/usr/bin/env python3
"""《蓝色星原：旅谣》ok-ap 日常与星赐缺口智能选关 CLI。

零第三方依赖（仅 Python 3.10+ 标准库），面向 Windows 本地 ok-ap MCP 服务。
所有本机路径均通过环境变量或命令行参数注入，严禁硬编码私有路径或凭据。
"""

from __future__ import annotations

import argparse
import ast
import base64
import ctypes
import datetime as dt
import fnmatch
import glob
import json
import math
import os
import re
import secrets as secrets_mod
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

COMMISSION_GROUPS: dict[str, tuple[str, ...]] = {
    "daily_material": (
        "银光闪闪",
        "结晶萃取",
        "千锤百炼",
    ),
    "daily_boss": (
        "无惧之战砧",
        "凋零的挽歌",
        "温和的雷鸣",
        "深巢梦魇",
        "林间幻梦",
        "吞噬之渊",
        "焚灼之域",
    ),
    "daily_equipment": (
        "苍雷之卫",
        "烈炎之佑",
        "常青之庇",
        "湍流之守",
        "丘薮之陲",
        "长风之护",
        "厚岩之盾",
        "严寒之屏",
        "日月之捍",
        "急炽之御",
    ),
}

STAGE_TO_GROUP: dict[str, str] = {
    stage: group for group, stages in COMMISSION_GROUPS.items() for stage in stages
}

GROUP_COSTS: dict[str, int] = {
    "daily_material": 30,
    "daily_boss": 30,
    "daily_equipment": 40,
}

# 1920x1080 归一化左侧角色槽位 Y 坐标
SLOT_Y_POSITIONS: tuple[float, ...] = (0.140, 0.228, 0.318, 0.408)

SKILL_VERSION = "1.3.0"
DEFAULT_WAIT_MCP_SEC = 180
MCP_PROBE_TIMEOUT_SEC = 5.0
DEFAULT_ENSURE_MAIN_TIMEOUT_SEC = 150.0
DEFAULT_ENSURE_MAIN_RETRY_TIMEOUT_SEC = 45.0
MAX_ENSURE_MAIN_RETRIES = 1
DEFAULT_COMMISSION_FADE_GRACE_SEC = 5.0
DEFAULT_COMMISSION_FADE_POLL_SEC = 0.5
DEFAULT_MAX_ORDERS = 10
MAX_ORDER_SCAN_ROUNDS = 3
MAX_COPYRIGHT_MODAL_RESTARTS = 1
COPYRIGHT_MODAL_LOG_MARKER = "update success, show copyright"

# 常见安卓模拟器进程名（不含 .exe，大小写不敏感；可经 OK_AP_EMULATOR_PROCESSES 或 --emulator-process 扩展）
DEFAULT_EMULATOR_PROCESSES: tuple[str, ...] = (
    "MuMuNxDevice",
    "MuMuVMMHeadless",
    "MuMuPlayer",
    "MuMuManager",
    "NemuHeadless",
    "NemuPlayer",
    "ldvboxheadless",
    "Ld9BoxHeadless",
    "dnplayer",
    "HD-Player",
    "Bluestacks",
    "Nox",
    "NoxVMHandle",
    "MEmu",
    "MEmuHeadless",
)

# scan-xingci 弱加载 OCR 到达守卫常量
CHAR_PAGE_ARRIVAL_MARKERS: tuple[str, ...] = ("星赐", "DETAILS", "临阶度")
XINGCI_TAB_READY_MARKERS: tuple[str, ...] = ("临阶度", "未赐予", "可赐予", "已赐予", "前往升级", "全部赐予")
XINGCI_TAB_FALLBACK_POS: tuple[float, float] = (0.165, 0.955)
DEFAULT_CHAR_PAGE_TIMEOUT_SEC = 15.0
DEFAULT_XINGCI_TAB_TIMEOUT_SEC = 8.0

MAX_BIG_MONTH_CARD_RETRIES = 1

LOCAL_AI_EXIT_OK = 0
LOCAL_AI_EXIT_UNCONFIGURED = 2
LOCAL_AI_EXIT_FALLBACK = 3
DEFAULT_LOCAL_AI_TIMEOUT_SEC = 30.0
PROCESS_QUERY_TIMEOUT_SEC = 15
INTERACTIVE_TASK_TIMEOUT_SEC = 30
COPYRIGHT_RECENT_WINDOW_SEC = 300.0
MIN_LOCATE_CLICK_CONFIDENCE = 0.65

# 允许用于一次性自动点击的安全白名单 ROI (x_min, y_min, x_max, y_max)
SAFE_CLICK_ROIS: dict[str, tuple[float, float, float, float]] = {
    "xingci_tab": (0.05, 0.85, 0.45, 0.99),
    "source_btn": (0.50, 0.55, 0.95, 0.92),
}

_STARTUP_BOUNDARY_RE = re.compile(
    r"(?:ok-script\s+init|ok_script\s+init|init\s+ok-script|starting\s+ok-ap|starting\s+app|main\s+window\s+init|init_ok_script)",
    re.IGNORECASE,
)

_BEARER_PATTERN = re.compile(r"(Bearer\s+)([^\s\"',;}\]]+)", re.IGNORECASE)
_UID_LABEL_PATTERN = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:uid|u\.?i\.?d|账号(?:id)?|玩家id)\s*[:：#\-_]?\s*\d{5,14}(?!\d)"
)
_STANDALONE_UID_PATTERN = re.compile(r"(?<!\d)\d{8,14}(?!\d)")
_EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CN_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_CONN_FILENAME_PID_PATTERN = re.compile(r"^(\d+)(?:-\d+)?$")
_RATIO_PATTERN = re.compile(r"(\d+)\s*[/／]\s*(\d+)")
_SEED_SHOP_KNOWN_KEYS: tuple[str, ...] = (
    "金麦种子",
    "新月薯种子",
    "丰盈玉米种子",
    "脆心红萝种子",
    "红茄种子",
    "糖心包菜种子",
    "狼椒种子",
    "水灵瓜种子",
    "金沙南瓜种子",
    "派派种子",
    "月麻种子",
    "云棉种子",
)
_NON_LOOPBACK_IP_PATTERN = re.compile(
    r"\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?::\d{1,5})?\b"
)
_NON_LOOPBACK_IPV6_PATTERN = re.compile(
    r"\[?(?:(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F:]{1,30})\]?(?::\d{1,5})?"
)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "::"})
_SECRET_KEY_NAMES = frozenset({
    "token",
    "bearer_token",
    "access_token",
    "authorization",
    "api_key",
    "secret",
})
_LOCAL_AI_DIAG_TRIGGERS = (
    "big_month_card_timeout",
    "page_big_month_card",
    "unknown page",
    "pagenotfounderror",
    "timeouterror",
    "timed out",
    "timeout_waiting",
    "timeout",
    "超时",
    "第九小队",
    "空编队",
    "combatteamerror",
)
_BIG_MONTH_CARD_MARKERS = (
    "page_big_month_card",
    "big_month_card",
    "大月卡",
)
_TIMEOUT_OR_JUMP_FAILURE_MARKERS = (
    "timeout",
    "timed out",
    "waitfailed",
    "wait_failed",
    "超时",
    "跳转失败",
    "unknown page",
    "failed",
    "exception",
    "error",
    "30s",
    "30.0s",
    "30秒",
)


def make_big_month_card_timeout_warning() -> dict[str, Any]:
    return {
        "code": "BIG_MONTH_CARD_TIMEOUT",
        "unclaimed": True,
        "action_required": "手动核对大月卡页",
    }


def _extract_url_secrets(raw_url: str) -> tuple[str, ...]:
    """用 urlparse 提取非回环 URL、netloc、hostname（兼容私有域名与 IPv6）及内嵌凭据。"""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return ()
    items: list[str] = []
    try:
        parsed = urlparse(cleaned)
    except Exception:
        return (cleaned,) if len(cleaned) >= 4 else ()

    host = (parsed.hostname or "").strip()
    host_low = host.lower()
    is_loopback = host_low in _LOOPBACK_HOSTS
    if not is_loopback:
        for candidate in (cleaned, parsed.netloc, host):
            if candidate and candidate not in items and len(candidate) >= 4:
                items.append(candidate)
    for cred in (parsed.password, parsed.username):
        if cred and cred not in items and len(cred) >= 4:
            items.append(cred)
    return tuple(items)


def _scrub_ipv6_match(match: re.Match[str]) -> str:
    token = match.group(0)
    bare = token.strip("[]")
    if bare in ("::1", "::"):
        return token
    return "[REDACTED_IP]"


def redact_secrets(
    obj: Any,
    secrets: Iterable[str] = (),
    *,
    redact_ips: bool = False,
) -> Any:
    """递归脱敏 MCP Bearer Token、敏感凭据及（可选）非回环 IPv4/IPv6/私有主机名。"""
    secret_list = sorted(
        {s for s in secrets if isinstance(s, str) and len(s) >= 4},
        key=len,
        reverse=True,
    )

    def _scrub_str(text: str) -> str:
        out = _BEARER_PATTERN.sub(r"\1[REDACTED]", text)
        for secret in secret_list:
            if secret in out:
                out = out.replace(secret, "[REDACTED]")
        if redact_ips:
            out = _NON_LOOPBACK_IP_PATTERN.sub("[REDACTED_IP]", out)
            out = _NON_LOOPBACK_IPV6_PATTERN.sub(_scrub_ipv6_match, out)
        return out

    def _walk(value: Any) -> Any:
        if isinstance(value, str):
            return _scrub_str(value)
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                key_low = str(k).strip().lower()
                if key_low in _SECRET_KEY_NAMES:
                    cleaned[k] = "[REDACTED]"
                elif redact_ips and key_low in ("local_ai_url", "gateway_url", "base_url", "endpoint"):
                    cleaned[k] = "[REDACTED_ENDPOINT]"
                else:
                    cleaned[k] = _walk(v)
            return cleaned
        if isinstance(value, list):
            return [_walk(item) for item in value]
        if isinstance(value, tuple):
            return [_walk(item) for item in value]
        return value

    return _walk(obj)


def redact_pii_text(text: str) -> str:
    """脱敏 OCR 或诊断文本中的账号 UID、邮箱、手机号等隐私标识。"""
    out = _UID_LABEL_PATTERN.sub("UID:[REDACTED_UID]", str(text or ""))
    out = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", out)
    out = _CN_PHONE_PATTERN.sub("[REDACTED_PHONE]", out)
    out = _STANDALONE_UID_PATTERN.sub("[REDACTED_UID]", out)
    return out


_WEEKLY_AUDIT_UI_NOISE = frozenset({
    "日常",
    "周常",
    "活跃",
    "活跃度",
    "日常活跃",
    "周常活跃",
    "每日",
    "每周",
    "前往",
    "领取",
    "一键领取",
    "全部领取",
    "已完成",
    "未完成",
    "奖励",
    "刷新",
    "关闭",
    "返回",
})


def _extract_ratio_from_texts(
    texts: Iterable[str],
    *,
    min_max: int = 1,
    max_max: int | None = None,
    prefer_max_ge: int | None = None,
) -> dict[str, Any]:
    candidates: list[tuple[int, int, str]] = []
    for raw in texts:
        cleaned = redact_pii_text(raw)
        for m in _RATIO_PATTERN.finditer(cleaned):
            cur = int(m.group(1))
            tot = int(m.group(2))
            if tot < min_max:
                continue
            if max_max is not None and tot > max_max:
                continue
            candidates.append((cur, tot, f"{cur}/{tot}"))
    if not candidates:
        return {"current": None, "max": None, "raw": None}
    if prefer_max_ge is not None:
        preferred = [c for c in candidates if c[1] >= prefer_max_ge]
        if preferred:
            cur, tot, raw = preferred[0]
            return {"current": cur, "max": tot, "raw": raw}
    cur, tot, raw = candidates[0]
    return {"current": cur, "max": tot, "raw": raw}


def parse_weekly_audit_ocr(
    daily_texts: Iterable[str],
    weekly_texts: Iterable[str],
    commission_texts: Iterable[str],
    *,
    returned_to_main: bool = True,
) -> dict[str, Any]:
    """从 page_active（日常/周常）与 page_commission 只读 OCR 解析脱敏结构化周常审计。"""
    def _clean_list(items: Iterable[str]) -> list[str]:
        cleaned_out: list[str] = []
        for item in items:
            s = redact_pii_text(str(item or "")).strip()
            if not s or s in ("[REDACTED_UID]", "UID:[REDACTED_UID]"):
                continue
            cleaned_out.append(s)
        return cleaned_out

    daily_clean = _clean_list(daily_texts)
    weekly_clean = _clean_list(weekly_texts)
    comm_clean = _clean_list(commission_texts)

    daily_active = _extract_ratio_from_texts(daily_clean, min_max=50, max_max=1000, prefer_max_ge=100)
    weekly_active = _extract_ratio_from_texts(weekly_clean, min_max=100, max_max=5000, prefer_max_ge=300)

    weekly_tasks: list[dict[str, Any]] = []
    seen_tasks: set[str] = set()
    for idx, line in enumerate(weekly_clean):
        if line in _WEEKLY_AUDIT_UI_NOISE:
            continue
        if _RATIO_PATTERN.fullmatch(line) or line.isdigit():
            continue
        if "[REDACTED_UID]" in line and len(line.replace("[REDACTED_UID]", "").strip(" :：")) == 0:
            continue
        # 过滤过短噪声，保留任务描述文本
        if len(line) < 3:
            continue
        if line in seen_tasks:
            continue
        seen_tasks.add(line)
        progress = None
        status = "unknown"
        m = _RATIO_PATTERN.search(line)
        if m:
            cur, tot = int(m.group(1)), int(m.group(2))
            progress = f"{cur}/{tot}"
            status = "completed" if cur >= tot else "in_progress"
        else:
            # 向后看 1-2 条邻近 OCR 是否为进度或完成态
            for look in weekly_clean[idx + 1 : idx + 3]:
                if look in ("已完成", "已领取"):
                    status = "completed"
                    break
                if look in ("前往", "未完成"):
                    status = "in_progress"
                    break
                lm = _RATIO_PATTERN.fullmatch(look)
                if lm:
                    cur, tot = int(lm.group(1)), int(lm.group(2))
                    if tot < 100:
                        progress = f"{cur}/{tot}"
                        status = "completed" if cur >= tot else "in_progress"
                        break
        weekly_tasks.append({
            "text": line,
            "progress": progress,
            "status": status,
        })
        if len(weekly_tasks) >= 20:
            break

    # 解析 page_commission「往厄残影」剩余次数（排除 300 体力分母）
    wang_e_idx = next((i for i, t in enumerate(comm_clean) if "往厄残影" in t or "往厄" in t), None)
    wang_e: dict[str, Any] = {
        "found": wang_e_idx is not None,
        "remaining": None,
        "max": None,
        "raw": None,
    }
    if wang_e_idx is not None:
        window = comm_clean[max(0, wang_e_idx - 1) : min(len(comm_clean), wang_e_idx + 5)]
        ratio_info = _extract_ratio_from_texts(window, min_max=1, max_max=20)
        wang_e["remaining"] = ratio_info["current"]
        wang_e["max"] = ratio_info["max"]
        wang_e["raw"] = ratio_info["raw"]

    return {
        "read_only": True,
        "daily_active": daily_active,
        "weekly_active": weekly_active,
        "weekly_tasks": weekly_tasks,
        "wang_e_can_ying": wang_e,
        "returned_to_main": bool(returned_to_main),
    }


def sanitize_weekly_audit(raw_audit: Any, *, secrets: Iterable[str] = ()) -> dict[str, Any]:
    """对 weekly_audit 执行递归 PII（UID/邮箱/手机）与凭据/非回环 IP 脱敏。"""
    def _walk_pii(val: Any) -> Any:
        if isinstance(val, str):
            return redact_pii_text(val)
        if isinstance(val, dict):
            return {k: _walk_pii(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_walk_pii(x) for x in val]
        if isinstance(val, tuple):
            return [_walk_pii(x) for x in val]
        return val

    if not isinstance(raw_audit, dict):
        return {
            "read_only": True,
            "daily_active": {"current": None, "max": None, "raw": None},
            "weekly_active": {"current": None, "max": None, "raw": None},
            "weekly_tasks": [],
            "wang_e_can_ying": {"found": False, "remaining": None, "max": None, "raw": None},
            "returned_to_main": False,
        }

    # 若包含原始 OCR 列表，用统一解析器重新规范化并丢弃未脱敏原串
    if any(k in raw_audit for k in ("daily_ocr", "weekly_ocr", "commission_ocr")):
        parsed = parse_weekly_audit_ocr(
            raw_audit.get("daily_ocr") or [],
            raw_audit.get("weekly_ocr") or [],
            raw_audit.get("commission_ocr") or [],
            returned_to_main=bool(raw_audit.get("returned_to_main", True)),
        )
        if raw_audit.get("error"):
            parsed["error"] = redact_pii_text(str(raw_audit["error"]))
        return redact_secrets(_walk_pii(parsed), secrets=secrets, redact_ips=True)

    cleaned = _walk_pii(raw_audit)
    cleaned["read_only"] = True
    return redact_secrets(cleaned, secrets=secrets, redact_ips=True)


def read_png_dimensions(image_path: Path) -> tuple[int, int] | None:
    """纯标准库读取 PNG IHDR 宽高，非 PNG 或读取失败返回 None。"""
    try:
        with image_path.open("rb") as fh:
            header = fh.read(24)
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
            w, h = struct.unpack(">II", header[16:24])
            if w > 0 and h > 0:
                return int(w), int(h)
    except OSError:
        return None
    return None


def validate_locate_click_candidate(
    candidate: dict[str, Any],
    *,
    roi_name: str,
    min_confidence: float = MIN_LOCATE_CLICK_CONFIDENCE,
) -> tuple[bool, str]:
    """强制校验用于自动点击的 locate 坐标是否满足安全白名单 ROI 与置信度下限。"""
    roi = SAFE_CLICK_ROIS.get(roi_name)
    if roi is None:
        return False, f"未知安全 ROI 名称：{roi_name}（Fail-Closed 拒绝自动点击）"
    norm = candidate.get("normalized")
    if not isinstance(norm, (list, tuple)) or len(norm) != 2:
        return False, "候选缺少合法归一化坐标"
    try:
        nx, ny = float(norm[0]), float(norm[1])
    except (TypeError, ValueError):
        return False, "候选归一化坐标非数值"
    if not (math.isfinite(nx) and math.isfinite(ny)):
        return False, "候选归一化坐标包含非法浮点值"

    x_min, y_min, x_max, y_max = roi
    if not (x_min <= nx <= x_max and y_min <= ny <= y_max):
        return False, f"定位坐标 ({nx:.3f}, {ny:.3f}) 超出 {roi_name} 安全白名单 ROI {roi}"

    raw_score = candidate.get("score")
    if raw_score is None:
        return False, f"定位候选缺少置信度字段（自动点击门槛 {min_confidence}）"
    try:
        score_val = float(raw_score)
    except (TypeError, ValueError):
        return False, f"定位置信度非数值：{raw_score!r}"
    if not math.isfinite(score_val) or score_val < float(min_confidence):
        return False, f"定位置信度 {score_val:.3f} 低于自动点击下限 {min_confidence:.2f}"
    return True, "ok"


def resolve_local_ai_suite_cli(cli_override: str | None = None) -> Path | None:
    """动态探测本机 weicoz-local-ai-suite CLI 脚本路径（零硬编码宿主机用户名）。"""
    env_cli = (cli_override or os.environ.get("LOCAL_AI_SUITE_CLI") or "").strip()
    candidates: list[Path] = []
    if env_cli:
        candidates.append(Path(env_cli).expanduser())
    here = Path(__file__).resolve()
    candidates.extend([
        here.parent.parent.parent / "weicoz-local-ai-suite" / "scripts" / "local_ai_suite.py",
        Path.home() / ".agents" / "skills" / "weicoz-local-ai-suite" / "scripts" / "local_ai_suite.py",
        Path.home() / ".agents" / "skill-tiers" / "library" / "weicoz-local-ai-suite" / "scripts" / "local_ai_suite.py",
    ])
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _coerce_coord_pair(
    raw_x: Any,
    raw_y: Any,
    *,
    frame_width: int = 1920,
    frame_height: int = 1080,
) -> dict[str, Any] | None:
    try:
        fx = float(raw_x)
        fy = float(raw_y)
    except (TypeError, ValueError):
        return None
    if fx < 0 or fy < 0:
        return None
    if fx <= 1.0 and fy <= 1.0:
        nx, ny = fx, fy
        px, py = int(round(nx * frame_width)), int(round(ny * frame_height))
    else:
        px, py = int(round(fx)), int(round(fy))
        nx = min(1.0, max(0.0, px / float(frame_width)))
        ny = min(1.0, max(0.0, py / float(frame_height)))
    return {
        "pixel": [px, py],
        "normalized": [round(nx, 4), round(ny, 4)],
    }


def extract_coordinate_candidates(
    locate_data: Any,
    *,
    frame_width: int = 1920,
    frame_height: int = 1080,
) -> list[dict[str, Any]]:
    """从 local_ai_suite.py locate 输出中提取统一的像素/归一化坐标候选。"""
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    def _add(pair: dict[str, Any] | None, *, source: str, label: str | None = None, score: Any = None) -> None:
        if not pair:
            return
        key = (int(pair["pixel"][0]), int(pair["pixel"][1]))
        if key in seen:
            return
        seen.add(key)
        entry = dict(pair)
        entry["source"] = source
        if label:
            entry["label"] = str(label)
        if score is not None:
            entry["score"] = score
        candidates.append(entry)

    def _inspect(node: Any, prefix: str = "locate") -> None:
        if not isinstance(node, dict):
            return
        label = node.get("label") or node.get("target") or node.get("name")
        score = node.get("score") if "score" in node else node.get("confidence")
        if "x" in node and "y" in node:
            _add(
                _coerce_coord_pair(node["x"], node["y"], frame_width=frame_width, frame_height=frame_height),
                source=prefix,
                label=label,
                score=score,
            )
        for pt_key in ("point", "center", "coordinates", "coord"):
            pt = node.get(pt_key)
            if isinstance(pt, (list, tuple)) and len(pt) == 2:
                _add(
                    _coerce_coord_pair(pt[0], pt[1], frame_width=frame_width, frame_height=frame_height),
                    source=f"{prefix}.{pt_key}",
                    label=label,
                    score=score,
                )
        for box_key in ("bbox", "box"):
            bx = node.get(box_key)
            if isinstance(bx, (list, tuple)) and len(bx) == 4:
                try:
                    cx = (float(bx[0]) + float(bx[2])) / 2.0
                    cy = (float(bx[1]) + float(bx[3])) / 2.0
                except (TypeError, ValueError):
                    cx = cy = -1.0
                _add(
                    _coerce_coord_pair(cx, cy, frame_width=frame_width, frame_height=frame_height),
                    source=f"{prefix}.{box_key}",
                    label=label,
                    score=score,
                )
        for list_key in ("candidates", "points", "matches", "results"):
            arr = node.get(list_key)
            if isinstance(arr, list):
                for item in arr:
                    _inspect(item, prefix=f"{prefix}.{list_key}")
        for nested_key in ("result", "data", "location"):
            nested = node.get(nested_key)
            if isinstance(nested, dict):
                _inspect(nested, prefix=f"{prefix}.{nested_key}")

    _inspect(locate_data)
    return candidates


def should_trigger_local_ai_diag(payload: Any) -> bool:
    """判断 run 结果是否命中需要触发只读视觉诊断的异常/超时特征。"""
    if payload is None:
        return False
    if is_big_month_card_timeout(payload):
        return True
    if isinstance(payload, dict):
        state = str(payload.get("state") or "").lower()
        for w in payload.get("warnings") or []:
            if isinstance(w, dict) and str(w.get("code") or "").upper() == "BIG_MONTH_CARD_TIMEOUT":
                return True
        if state in ("failed", "partial_failure", "timeout_waiting", "error"):
            return True
        summary = payload.get("summary")
        if isinstance(summary, dict):
            for val in summary.values():
                if isinstance(val, str) and (
                    val.startswith("failed:")
                    or val.startswith("timeout")
                    or _contains_any(val, _LOCAL_AI_DIAG_TRIGGERS)
                ):
                    return True
        text_pool = "\n".join(_flatten_strings([
            payload.get("error"),
            payload.get("message"),
            payload.get("logs"),
            payload.get("result") if state != "succeeded" else None,
        ]))
        if text_pool and _contains_any(text_pool, _LOCAL_AI_DIAG_TRIGGERS):
            return True
        return False
    return _contains_any("\n".join(_flatten_strings(payload)), _LOCAL_AI_DIAG_TRIGGERS)


class LocalAiSuiteClient:
    """weicoz-local-ai-suite 可选只读客户端（纯标准库，未配置/退出码 2/3/503/超时一律优雅降级）。"""

    def __init__(
        self,
        *,
        cli_path: Path | None = None,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        runner: Any = None,
        auto_discover_cli: bool = True,
    ) -> None:
        self._cli_path = cli_path if cli_path is not None else (resolve_local_ai_suite_cli() if auto_discover_cli else None)
        self._base_url = (
            os.environ.get("LOCAL_AI_SUITE_URL", "") if base_url is None else base_url
        ).strip().rstrip("/")
        self._token = (
            os.environ.get("LOCAL_AI_SUITE_TOKEN", "") if token is None else token
        ).strip()
        if timeout is not None:
            self._timeout = float(timeout)
        else:
            raw_t = os.environ.get("LOCAL_AI_SUITE_TIMEOUT", "").strip()
            try:
                self._timeout = float(raw_t) if raw_t else DEFAULT_LOCAL_AI_TIMEOUT_SEC
            except ValueError:
                self._timeout = DEFAULT_LOCAL_AI_TIMEOUT_SEC
        self._runner = runner

    @property
    def is_configured(self) -> bool:
        return bool(self._base_url)

    @property
    def _secrets(self) -> tuple[str, ...]:
        items: list[str] = []
        if self._token:
            items.append(self._token)
        for part in _extract_url_secrets(self._base_url):
            if part not in items:
                items.append(part)
        return tuple(items)

    def _redact(self, obj: Any) -> Any:
        return redact_secrets(obj, self._secrets, redact_ips=True)

    def _unconfigured_response(self, action: str) -> dict[str, Any]:
        return {
            "ok": False,
            "status": "skipped",
            "action": action,
            "skipped": True,
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
            "reason": "LOCAL_AI_SUITE_URL 未配置，已优雅跳过本地视觉定位/诊断",
        }

    def _degraded_response(self, action: str, reason: str, exit_code: int = LOCAL_AI_EXIT_FALLBACK) -> dict[str, Any]:
        return self._redact({
            "ok": False,
            "status": "degraded",
            "action": action,
            "skipped": False,
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": exit_code,
            "reason": reason,
        })

    def _invoke_cli(self, subargs: list[str], *, action: str, timeout: float | None = None) -> dict[str, Any]:
        if not self.is_configured:
            return self._unconfigured_response(action)
        req_timeout = float(timeout if timeout is not None else self._timeout)
        cmd = [sys.executable, str(self._cli_path), "--timeout", str(req_timeout), *subargs]
        env = dict(os.environ)
        env["LOCAL_AI_SUITE_URL"] = self._base_url
        if self._token:
            env["LOCAL_AI_SUITE_TOKEN"] = self._token
        else:
            env.pop("LOCAL_AI_SUITE_TOKEN", None)

        try:
            if self._runner is not None:
                proc = self._runner(cmd, env, req_timeout + 5.0)
            else:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=req_timeout + 5.0,
                    check=False,
                )
        except subprocess.TimeoutExpired:
            return self._degraded_response(action, f"local-ai-suite {action} 调用超时（>{req_timeout}s），已优雅降级")
        except OSError as exc:
            return self._degraded_response(action, f"local-ai-suite {action} 执行失败：{exc}")

        rc = int(getattr(proc, "returncode", 1))
        stdout = str(getattr(proc, "stdout", "") or "").strip()
        stderr = str(getattr(proc, "stderr", "") or "").strip()

        if rc == LOCAL_AI_EXIT_OK:
            try:
                data = json.loads(stdout) if stdout else {}
            except (json.JSONDecodeError, ValueError) as exc:
                return self._degraded_response(action, f"local-ai-suite {action} 返回非 JSON 输出：{exc}")
            if not isinstance(data, dict):
                return self._degraded_response(
                    action,
                    f"local-ai-suite {action} 返回非对象 JSON（{type(data).__name__}），已优雅降级",
                )
            return self._redact({
                "ok": True,
                "status": "ok",
                "action": action,
                "skipped": False,
                "degraded": False,
                "fallback": False,
                "upstream_exit_code": LOCAL_AI_EXIT_OK,
                "data": data,
            })
        if rc == LOCAL_AI_EXIT_UNCONFIGURED:
            return self._redact({
                "ok": False,
                "status": "skipped",
                "action": action,
                "skipped": True,
                "degraded": True,
                "fallback": True,
                "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
                "reason": stderr or "local-ai-suite 未配置或参数缺失，已跳过",
            })
        if rc == LOCAL_AI_EXIT_FALLBACK:
            return self._degraded_response(
                action,
                stderr or "local-ai-suite 触发 503 内存护栏或网关不可达（退出码 3），已优雅降级",
                exit_code=LOCAL_AI_EXIT_FALLBACK,
            )
        return self._degraded_response(
            action,
            stderr or f"local-ai-suite {action} 返回异常退出码 {rc}，已优雅降级",
            exit_code=rc,
        )

    def _invoke_http(self, path: str, payload: dict[str, Any], *, action: str, timeout: float | None = None) -> dict[str, Any]:
        if not self.is_configured:
            return self._unconfigured_response(action)
        if not (self._base_url.startswith("http://") or self._base_url.startswith("https://")):
            return self._unconfigured_response(action)
        req_timeout = float(timeout if timeout is not None else self._timeout)
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"{self._base_url}{path}", data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=req_timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw) if raw.strip() else {}
                except (json.JSONDecodeError, ValueError) as exc:
                    return self._degraded_response(
                        action,
                        f"local-ai-suite HTTP {action} 返回损坏 JSON：{exc}",
                        exit_code=LOCAL_AI_EXIT_FALLBACK,
                    )
                if not isinstance(data, dict):
                    return self._degraded_response(
                        action,
                        f"local-ai-suite HTTP {action} 返回非对象 JSON（{type(data).__name__}），已优雅降级",
                        exit_code=LOCAL_AI_EXIT_FALLBACK,
                    )
                return self._redact({
                    "ok": True,
                    "status": "ok",
                    "action": action,
                    "skipped": False,
                    "degraded": False,
                    "fallback": False,
                    "upstream_exit_code": LOCAL_AI_EXIT_OK,
                    "data": data,
                })
        except urllib.error.HTTPError as exc:
            if exc.code in (502, 503, 504):
                return self._degraded_response(
                    action,
                    f"local-ai-suite 网关返回 HTTP {exc.code}（内存护栏或暂不可用），已优雅降级",
                    exit_code=LOCAL_AI_EXIT_FALLBACK,
                )
            return self._degraded_response(action, f"local-ai-suite HTTP {exc.code} 请求失败，已优雅降级")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return self._degraded_response(action, f"local-ai-suite 网关不可达或超时：{exc}")

    def parse(self, image_path: Path, *, conf: float = 0.05, caption: bool = False) -> dict[str, Any]:
        if not self.is_configured:
            return self._unconfigured_response("parse")
        if self._cli_path is not None or self._runner is not None:
            args = ["parse", str(image_path), "--conf", str(conf)]
            if caption:
                args.append("--caption")
            return self._invoke_cli(args, action="parse")
        try:
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        except OSError as exc:
            return self._degraded_response("parse", f"读取截图文件失败：{exc}", exit_code=LOCAL_AI_EXIT_FALLBACK)
        return self._invoke_http(
            "/v1/omniparser",
            {"image": b64, "conf": conf, "caption": bool(caption), "draw": False},
            action="parse",
        )

    def locate(self, image_path: Path, *, target: str) -> dict[str, Any]:
        if not self.is_configured:
            return self._unconfigured_response("locate")
        if self._cli_path is not None or self._runner is not None:
            return self._invoke_cli(["locate", str(image_path), "--target", target], action="locate")
        try:
            b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        except OSError as exc:
            return self._degraded_response("locate", f"读取截图文件失败：{exc}", exit_code=LOCAL_AI_EXIT_FALLBACK)
        return self._invoke_http("/v1/vlm/locate", {"image": b64, "target": target}, action="locate")

    def decide(
        self,
        *,
        state: str,
        choices: dict[str, str],
        question_name: str = "diagnosis",
        model: str | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured:
            return self._unconfigured_response("decide")
        if self._cli_path is not None or self._runner is not None:
            args = ["decide", "--state", state, "--question-name", question_name]
            if model:
                args.extend(["--model", model])
            for k, desc in choices.items():
                args.extend(["--choice", f"{k}={desc}"])
            return self._invoke_cli(args, action="decide")
        payload: dict[str, Any] = {
            "state": state,
            "questions": {question_name: {"type": "choice", "criteria": dict(choices)}},
        }
        if model:
            payload["model"] = model
        return self._invoke_http("/v1/systemone", payload, action="decide")

    def diagnose_failure(self, image_path: Path, *, error_context: str) -> dict[str, Any]:
        """只读视觉异常诊断（OmniParser parse + D3-mini decide），绝不点击任何游戏按钮。"""
        if not self.is_configured:
            return {
                "enabled": True,
                "status": "skipped",
                "degraded": True,
                "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
                "reason": "LOCAL_AI_SUITE_URL 未配置，已跳过视觉诊断",
                "read_only": True,
                "auto_clicked": False,
            }
        try:
            parse_res = self.parse(image_path, conf=0.05, caption=False)
            if not isinstance(parse_res, dict) or not parse_res.get("ok"):
                return self._redact({
                    "enabled": True,
                    "status": (parse_res.get("status", "degraded") if isinstance(parse_res, dict) else "degraded"),
                    "degraded": True,
                    "fallback": True,
                    "upstream_exit_code": (
                        parse_res.get("upstream_exit_code", LOCAL_AI_EXIT_FALLBACK)
                        if isinstance(parse_res, dict)
                        else LOCAL_AI_EXIT_FALLBACK
                    ),
                    "reason": (parse_res.get("reason") if isinstance(parse_res, dict) else "parse 响应格式异常"),
                    "read_only": True,
                    "auto_clicked": False,
                })

            raw_parse_data = parse_res.get("data")
            parse_data = raw_parse_data if isinstance(raw_parse_data, dict) else {}
            raw_elements = (
                parse_data.get("elements")
                or parse_data.get("controls")
                or parse_data.get("items")
                or parse_data.get("parsed_content_list")
                or []
            )
            controls_list = raw_elements if isinstance(raw_elements, list) else []
            controls_preview: list[Any] = controls_list[:20]
            controls_text = json.dumps(controls_preview, ensure_ascii=False)[:1500]
            state_text = (
                f"AzurPromilia ok-ap 异常上下文：\n{error_context[:1200]}\n\n"
                f"OmniParser 检测到的界面控件摘要（共 {len(controls_list)} 个）：\n"
                f"{controls_text}"
            )
            choices = {
                "empty_team": "画面停留在空编队或未选满角色的编队界面（如09/第九小队或队伍为空）",
                "ui_drift": "界面按钮位置或文案发生版本漂移导致常规识别未命中",
                "modal_or_popup": "存在未关闭的全屏弹窗、收获结算、家园升级或活动遮罩",
                "page_loading_or_transition": "界面仍在加载、黑屏或切页过渡动画未完成",
                "big_month_card_stuck": "大月卡入口或大月卡页面跳转超时/未弹出",
                "other_unknown": "其他未归类界面状态，需要人工核对截图",
            }
            decide_res = self.decide(state=state_text, choices=choices, question_name="anomaly_type")
            diagnosis_summary: dict[str, Any] = {}
            if isinstance(decide_res, dict) and decide_res.get("ok"):
                raw_ddata = decide_res.get("data")
                ddata = raw_ddata if isinstance(raw_ddata, dict) else {}
                raw_answers = ddata.get("answers")
                answers = raw_answers if isinstance(raw_answers, dict) else {}
                raw_ans = answers.get("anomaly_type")
                ans = raw_ans if isinstance(raw_ans, dict) else {}
                diagnosis_summary = {
                    "category": ans.get("choice"),
                    "probabilities": ans.get("probabilities"),
                    "model": ddata.get("routed_worker") or ddata.get("model") or "d3-mini",
                }
            else:
                diagnosis_summary = {
                    "category": None,
                    "degraded": True,
                    "upstream_exit_code": (
                        decide_res.get("upstream_exit_code", LOCAL_AI_EXIT_FALLBACK)
                        if isinstance(decide_res, dict)
                        else LOCAL_AI_EXIT_FALLBACK
                    ),
                    "reason": (decide_res.get("reason") if isinstance(decide_res, dict) else "decide 响应格式异常"),
                }

            decide_ok = isinstance(decide_res, dict) and bool(decide_res.get("ok"))
            return self._redact({
                "enabled": True,
                "status": "ok" if decide_ok else "partial_parse_only",
                "degraded": not decide_ok,
                "controls_count": len(controls_list),
                "controls_preview": controls_preview,
                "diagnosis": diagnosis_summary,
                "read_only": True,
                "auto_clicked": False,
            })
        except Exception as exc:
            return self._redact({
                "enabled": True,
                "status": "degraded",
                "degraded": True,
                "fallback": True,
                "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
                "reason": f"只读视觉诊断内部异常，已优雅降级：{exc}",
                "read_only": True,
                "auto_clicked": False,
            })


def capture_single_frame_via_mcp(cli: Any, out_path: Path) -> Path | None:
    """从 ok-ap MCP 安全抓取单帧截图保存至本地路径（仅 1 帧，不修改游戏状态）。"""
    snippet = f"""
import os
from src.tasks.onetime.daily_task import DailyTask

t = self.get_task_by_class(DailyTask)
frame = t.next_frame()
saved = False
target_path = {str(out_path)!r}
os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
if frame is not None:
    try:
        import cv2
        saved = bool(cv2.imwrite(target_path, frame))
    except Exception:
        try:
            from PIL import Image
            Image.fromarray(frame[:, :, ::-1]).save(target_path)
            saved = True
        except Exception:
            saved = False
{{"saved": saved, "path": target_path}}
"""
    try:
        st = cli.run_code_wait(snippet, timeout_sec=20, poll_interval=1.0)
    except Exception:
        return None
    if st.get("state") == "succeeded" and out_path.is_file() and out_path.stat().st_size > 0:
        return out_path
    return None


def parse_run_summary(raw_result: Any) -> dict[str, Any] | None:
    """安全解析 MCP run_code 返回的 summary 字典或字符串表示。"""
    if isinstance(raw_result, dict):
        return dict(raw_result)
    if not isinstance(raw_result, str):
        return None
    stripped = raw_result.strip()
    if not stripped:
        return None
    for loader in (json.loads, ast.literal_eval):
        try:
            parsed = loader(stripped)
            if isinstance(parsed, dict):
                return dict(parsed)
        except Exception:
            continue
    return None


def _contains_any(text: str, markers: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(m in lowered for m in markers)


def _flatten_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_flatten_strings(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_flatten_strings(item))
    return out


def is_big_month_card_timeout(payload: Any) -> bool:
    """识别 page_big_month_card 跳转/等待 30s 超时特征日志或异常状态。"""
    if payload is None:
        return False
    if isinstance(payload, str):
        return _contains_any(payload, _BIG_MONTH_CARD_MARKERS) and _contains_any(
            payload, _TIMEOUT_OR_JUMP_FAILURE_MARKERS
        )
    if isinstance(payload, dict):
        summary = parse_run_summary(payload.get("result"))
        if summary is None and any(k in payload for k in ("claim", "big_month_card", "homestead", "commission")):
            summary = payload

        if summary is not None:
            bmc_status = str(summary.get("big_month_card") or "")
            claim_status = str(summary.get("claim") or "")
            if bmc_status and _contains_any(bmc_status, _TIMEOUT_OR_JUMP_FAILURE_MARKERS):
                return True
            if claim_status and is_big_month_card_timeout(claim_status):
                return True
            for w in summary.get("warnings") or []:
                if isinstance(w, dict) and w.get("code") == "BIG_MONTH_CARD_TIMEOUT":
                    return True

        # 检查顶层错误/日志/回溯字段
        candidate_texts: list[str] = []
        for field in ("error", "message", "traceback", "logs", "stderr"):
            if field in payload and payload[field] is not None:
                candidate_texts.extend(_flatten_strings(payload[field]))

        # 若整体状态本身是失败/超时，也检查 result 原文
        state = str(payload.get("state") or "").lower()
        if state in ("failed", "timeout_waiting", "partial_failure", "error"):
            if payload.get("result") is not None:
                candidate_texts.extend(_flatten_strings(payload["result"]))

        joined = "\n".join(candidate_texts)
        if joined and is_big_month_card_timeout(joined):
            return True
        return False

    return is_big_month_card_timeout("\n".join(_flatten_strings(payload)))


def resolve_ok_ap_dir(cli_value: str | None = None) -> Path:
    raw = (cli_value or os.environ.get("OK_AP_DIR") or "").strip()
    if not raw:
        raise SystemExit(
            "错误：未配置 ok-ap 根目录（安装包目录或源码/Fork 目录）。\n"
            "请先配置环境变量或传入 --ok-ap-dir：\n"
            '  $env:OK_AP_DIR = "<path-to-ok-ap>"'
        )
    path = Path(raw)
    if not path.exists():
        raise SystemExit(f"错误：OK_AP_DIR 目录不存在：{path}")
    return path


def resolve_working_dir(ok_ap_dir: Path) -> Path:
    """解析 ok-ap 工作目录：同时兼容传统 PyAppify 安装包布局与源码/Fork 根目录布局。"""
    pyappify_working = ok_ap_dir / "data" / "apps" / "ok-ap" / "working"
    if pyappify_working.is_dir():
        return pyappify_working
    if (ok_ap_dir / "main.py").is_file():
        return ok_ap_dir
    return pyappify_working


def resolve_mcp_conn_dir(ok_ap_dir: Path | None = None, cli_conn_dir: str | None = None) -> Path:
    override = (cli_conn_dir or os.environ.get("OK_AP_MCP_CONN_DIR") or "").strip()
    if override:
        return Path(override)
    base = resolve_ok_ap_dir() if ok_ap_dir is None else ok_ap_dir
    return resolve_working_dir(base) / "logs" / "mcp" / "connections"


def resolve_game_exe(ok_ap_dir: Path, cli_value: str | None = None) -> Path | None:
    raw = (cli_value or os.environ.get("AZUR_PROMILIA_EXE") or "").strip()
    if raw:
        return Path(raw)
    devices_json = resolve_working_dir(ok_ap_dir) / "configs" / "devices.json"
    if devices_json.exists():
        try:
            data = json.loads(devices_json.read_text(encoding="utf-8"))
            full_path = str(data.get("pc_full_path") or "").strip()
            if full_path:
                return Path(full_path)
        except Exception:
            return None
    return None


def resolve_ok_ap_launch_spec(ok_ap_dir: Path) -> tuple[str, str, str] | None:
    """解析 ok-ap 启动命令 (exe, args, workdir)，同时兼容 PyAppify 安装包与源码/Fork 布局。

    优先级：
    1) <ok_ap_dir>/ok-ap.cmd（传统 PyAppify 布局或自定义启动脚本）
    2) 源码/Fork 布局（<ok_ap_dir>/main.py 存在）：
       - 优先 <ok_ap_dir>/.venv/Scripts/pythonw.exe "<ok_ap_dir>/main.py"
       - 回退 <ok_ap_dir>/.venv/Scripts/python.exe "<ok_ap_dir>/main.py"
    """
    cmd_file = ok_ap_dir / "ok-ap.cmd"
    if cmd_file.is_file():
        return ("cmd.exe", f'/c "{cmd_file}"', str(ok_ap_dir))
    main_py = ok_ap_dir / "main.py"
    if main_py.is_file():
        for rel in (
            Path(".venv") / "Scripts" / "pythonw.exe",
            Path(".venv") / "Scripts" / "python.exe",
        ):
            py_exe = ok_ap_dir / rel
            if py_exe.is_file():
                return (str(py_exe), f'"{main_py}"', str(ok_ap_dir))
    return None


def _format_missing_launcher_error(ok_ap_dir: Path) -> str:
    cmd_file = ok_ap_dir / "ok-ap.cmd"
    if (ok_ap_dir / "main.py").is_file():
        venv_pyw = ok_ap_dir / ".venv" / "Scripts" / "pythonw.exe"
        return f"未找到 {cmd_file} 或源码虚拟环境解释器（{venv_pyw} / python.exe）"
    return f"未找到 {cmd_file}"


def is_stage_allowed(stage: str, exclude_basic_training: bool = True) -> bool:
    group = STAGE_TO_GROUP.get(stage)
    if group is None:
        return False
    if exclude_basic_training and group == "daily_material":
        return False
    return True


def match_stages_in_texts(
    texts: list[str],
    exclude_basic_training: bool = True,
) -> list[dict[str, Any]]:
    """从 OCR 文本列表中匹配已知委托关卡名，保留首次出现顺序。"""
    joined = "\n".join(texts)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in ("daily_boss", "daily_equipment", "daily_material"):
        if exclude_basic_training and group == "daily_material":
            continue
        for stage in COMMISSION_GROUPS[group]:
            if stage in joined and stage not in seen:
                seen.add(stage)
                found.append({
                    "stage": stage,
                    "group": group,
                    "cost": GROUP_COSTS[group],
                })
    return found


def configure_commission_file(
    config_path: Path,
    stage: str,
    in_game_auto: bool | None = None,
    backup_dir: Path | None = None,
    exclude_basic_training: bool = True,
) -> dict[str, Any]:
    """备份并更新 CommissionDailyTask.json。"""
    if stage not in STAGE_TO_GROUP:
        raise ValueError(f"未知委托关卡：{stage}。合法选项：{list(STAGE_TO_GROUP.keys())}")
    if exclude_basic_training and STAGE_TO_GROUP[stage] == "daily_material":
        raise ValueError(
            f"关卡「{stage}」属于基础训练（daily_material），默认已排除；"
            "若确需配置基础训练，请显式传入 --allow-basic-training。"
        )
    if not config_path.exists():
        raise FileNotFoundError(f"未找到配置文件：{config_path}")

    current = json.loads(config_path.read_text(encoding="utf-8"))
    backup_path: Path | None = None
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = backup_dir / f"CommissionDailyTask-{stamp}.json"
        shutil.copy2(config_path, backup_path)

    updated = dict(current)
    updated["选择委托"] = stage
    if in_game_auto is not None:
        updated["使用游戏内自动战斗"] = bool(in_game_auto)

    config_path.write_text(
        json.dumps(updated, ensure_ascii=False, indent=4),
        encoding="utf-8",
    )
    return {
        "config_path": str(config_path),
        "backup_path": str(backup_path) if backup_path else None,
        "before": current,
        "after": updated,
        "group": STAGE_TO_GROUP[stage],
        "cost": GROUP_COSTS[STAGE_TO_GROUP[stage]],
    }


def is_pid_alive(pid: int) -> bool:
    """检查本机 PID 是否仍存活（64 位 Windows 显式声明 kernel32 argtypes/restype，POSIX 用 os.kill(pid, 0)）。"""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        process_query_limited_info = 0x1000
        still_active = 259
        error_access_denied = 5
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(process_query_limited_info, 0, pid_int)
        except Exception:
            return False
        if not handle:
            return ctypes.get_last_error() == error_access_denied
        try:
            exit_code = ctypes.c_uint32(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok and exit_code.value == still_active)
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def extract_conn_pid(conn_path: Path, conn_data: dict[str, Any] | None = None) -> int | None:
    """从连接 JSON 的 pid 字段或 <pid>-<port>.json 文件名提取正整数 PID。"""
    if isinstance(conn_data, dict) and conn_data.get("pid") is not None:
        try:
            val = int(conn_data["pid"])
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    match = _CONN_FILENAME_PID_PATTERN.match(conn_path.stem)
    if match:
        val = int(match.group(1))
        if val > 0:
            return val
    return None


def discover_mcp_connections(
    conn_dir: Path,
    *,
    pid_alive_checker: Any = None,
    prune_stale: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """扫描 MCP 连接目录，过滤已退出 PID 的陈旧连接文件（按 mtime 降序返回存活列表与陈旧列表）。"""
    check_pid = pid_alive_checker or is_pid_alive
    live: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []

    raw_files = sorted(
        glob.glob(str(conn_dir / "*.json")),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0.0,
        reverse=True,
    )
    for raw_path in raw_files:
        path = Path(raw_path)
        try:
            mtime = path.stat().st_mtime
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            stale.append({"path": str(path), "pid": None, "reason": "invalid_json", "pruned": False})
            continue
        if not isinstance(data, dict) or not data.get("url") or not data.get("token"):
            stale.append({"path": str(path), "pid": None, "reason": "incomplete_conn", "pruned": False})
            continue
        pid = extract_conn_pid(path, data)
        if pid is not None:
            try:
                alive = bool(check_pid(pid))
            except Exception:
                alive = False
            if not alive:
                pruned = False
                if prune_stale:
                    try:
                        path.unlink(missing_ok=True)
                        pruned = True
                    except OSError:
                        pruned = False
                stale.append({"path": str(path), "pid": pid, "reason": "dead_pid", "pruned": pruned})
                continue
        live.append({
            "path": path,
            "url": str(data["url"]),
            "pid": pid,
            "token": str(data["token"]),
            "mtime": mtime,
        })
    return live, stale


def probe_mcp_connection(
    url: str,
    token: str,
    *,
    timeout: float = MCP_PROBE_TIMEOUT_SEC,
) -> tuple[bool, str | None]:
    """实际探活 MCP Streamable HTTP 端点（发送 initialize 握手验证服务真正响应）。"""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "weicoz-azur-promilia-daily-probe", "version": SKILL_VERSION},
        },
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    secrets = (token,) if token else ()
    try:
        parsed_url = urlparse(url)
        host = (parsed_url.hostname or "").strip().lower()
        if host in _LOOPBACK_HOSTS:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            resp_ctx = opener.open(req, timeout=timeout)
        else:
            resp_ctx = urllib.request.urlopen(req, timeout=timeout)
        with resp_ctx as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace")
        if status and int(status) >= 400:
            return False, redact_secrets(f"HTTP {status}", secrets)
        parsed: Any = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    parsed = json.loads(chunk)
                    break
        if parsed is None:
            parsed = json.loads(raw) if raw.strip() else {}
        if not isinstance(parsed, dict):
            return False, "MCP 探活返回非 JSON 对象"
        if "error" in parsed and parsed["error"]:
            return False, redact_secrets(f"MCP initialize 错误：{parsed['error']}", secrets)
        if "result" not in parsed:
            return False, "MCP 探活响应缺少 result 字段"
        return True, None
    except urllib.error.HTTPError as exc:
        return False, redact_secrets(f"HTTP {exc.code}: {exc.reason}", secrets)
    except urllib.error.URLError as exc:
        return False, redact_secrets(str(exc.reason), secrets)
    except Exception as exc:
        return False, redact_secrets(f"{type(exc).__name__}: {exc}", secrets)


def wait_for_live_mcp_connection(
    conn_dir: Path,
    *,
    wait_sec: int,
    poll_interval: float = 2.0,
    prune_stale: bool = False,
    pid_alive_checker: Any = None,
    mcp_prober: Any = None,
    sleep_fn: Any = None,
    monotonic_fn: Any = None,
) -> dict[str, Any]:
    """轮询等待存活 PID 的 MCP 连接文件并完成 initialize 探活就绪。"""
    check_pid = pid_alive_checker or is_pid_alive
    probe_mcp = mcp_prober or probe_mcp_connection
    do_sleep = sleep_fn or time.sleep
    now_mono = monotonic_fn or time.monotonic

    wait_budget = max(0, int(wait_sec))
    deadline = now_mono() + wait_budget
    seen_stale: dict[str, dict[str, Any]] = {}
    last_probe_error: str | None = None

    while True:
        live_conns, stale_conns = discover_mcp_connections(
            conn_dir,
            pid_alive_checker=check_pid,
            prune_stale=prune_stale,
        )
        for st_entry in stale_conns:
            seen_stale[st_entry["path"]] = st_entry

        for conn in live_conns:
            try:
                probe_res = probe_mcp(conn["url"], conn["token"])
                if isinstance(probe_res, tuple):
                    probe_ok, probe_err = bool(probe_res[0]), probe_res[1]
                else:
                    probe_ok, probe_err = bool(probe_res), None
            except Exception as exc:
                probe_ok, probe_err = False, redact_secrets(f"{type(exc).__name__}: {exc}", (conn["token"],))
            if probe_ok:
                return redact_secrets({
                    "ready": True,
                    "connection": {
                        "url": conn["url"],
                        "pid": conn["pid"],
                        "file": str(conn["path"]),
                    },
                    "stale_mcp_files": list(seen_stale.values()),
                    "last_probe_error": None,
                })
            if probe_err:
                last_probe_error = str(probe_err)

        if now_mono() >= deadline:
            break
        do_sleep(poll_interval)

    return redact_secrets({
        "ready": False,
        "connection": None,
        "stale_mcp_files": list(seen_stale.values()),
        "last_probe_error": last_probe_error,
    })


def read_seed_shop_requested_from_config(ok_ap_dir: Path | None) -> list[str] | None:
    """只读读取 configs/SeedShopTask.json，返回已勾选种子列表；无法判断时返回 None。"""
    if ok_ap_dir is None:
        return None
    working_dir = resolve_working_dir(ok_ap_dir)
    configs_dir = working_dir / "configs"
    cfg_path = configs_dir / "SeedShopTask.json"
    if not cfg_path.is_file():
        return [] if configs_dir.is_dir() else None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    requested: list[str] = []
    seen: set[str] = set()
    for name in _SEED_SHOP_KNOWN_KEYS:
        if data.get(name) is True:
            requested.append(name)
            seen.add(name)
    for key, val in data.items():
        if isinstance(key, str) and key.endswith("种子") and val is True and key not in seen:
            requested.append(key)
            seen.add(key)
    return requested


class McpClient:
    """单会话 Streamable HTTP MCP 客户端，复用 mcp-session-id 避免 HTTP 500（优先选存活 PID 最新连接）。"""

    def __init__(
        self,
        conn_dir: Path,
        *,
        pid_alive_checker: Any = None,
        prune_stale: bool = False,
    ):
        live, stale = discover_mcp_connections(
            conn_dir,
            pid_alive_checker=pid_alive_checker,
            prune_stale=prune_stale,
        )
        self.skipped_stale_connections: list[dict[str, Any]] = stale
        if not live:
            stale_note = f"（已跳过 {len(stale)} 个已退出或无效的陈旧连接文件）" if stale else ""
            raise RuntimeError(
                f"未检测到存活的 ok-ap MCP 连接文件（目录：{conn_dir}）{stale_note}。"
                "请先运行 okap_daily.py launch 或确认 Basic Options 中已开启 Enable MCP Server。"
            )
        last_exc: Exception | None = None
        for candidate in live:
            self.conn_file: Path = candidate["path"]
            self.url: str = candidate["url"]
            self.pid: int | None = candidate["pid"]
            self._token: str = candidate["token"]
            # 令牌仅保留于内存请求头，不打印也不序列化输出
            self._headers: dict[str, str] = {
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            self._id = 1
            try:
                self._initialize()
                return
            except Exception as exc:
                last_exc = exc
                continue
        raise RuntimeError(f"所有存活 PID 的 MCP 连接均初始化失败：{last_exc}") from None

    def __repr__(self) -> str:
        return f"McpClient(url={self.url!r}, pid={self.pid!r})"

    @property
    def _secrets(self) -> tuple[str, ...]:
        return (self._token,) if self._token else ()

    def _post(self, payload: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers,
            method="POST",
        )
        try:
            host = (urlparse(self.url).hostname or "").strip().lower()
            if host in _LOOPBACK_HOSTS:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                resp_ctx = opener.open(req, timeout=timeout)
            else:
                resp_ctx = urllib.request.urlopen(req, timeout=timeout)
            with resp_ctx as resp:
                sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
                if sid:
                    self._headers["mcp-session-id"] = sid
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            safe_msg = redact_secrets(f"HTTP {exc.code}: {exc.reason}", self._secrets)
            raise RuntimeError(f"MCP 请求失败：{safe_msg}") from None
        except urllib.error.URLError as exc:
            safe_msg = redact_secrets(str(exc.reason), self._secrets)
            raise RuntimeError(f"MCP 连接失败：{safe_msg}") from None
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    return json.loads(chunk)
        return json.loads(raw) if raw.strip() else {}

    def _initialize(self) -> None:
        self._post({
            "jsonrpc": "2.0",
            "id": self._id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "weicoz-azur-promilia-daily", "version": SKILL_VERSION},
            },
        })
        self._id += 1
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout=10)
        except Exception:
            pass

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        res = self._post({
            "jsonrpc": "2.0",
            "id": self._id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        })
        return res.get("result", {}).get("structuredContent", res)

    def run_code_async(self, source: str) -> dict[str, Any]:
        return self.call_tool("run_code", {"source": source})

    def run_code_wait(self, source: str, timeout_sec: int = 60, poll_interval: float = 1.0) -> dict[str, Any]:
        started = self.run_code_async(source)
        run_id = started.get("run_id")
        if not run_id:
            return started
        return self.watch(run_id, timeout_sec=timeout_sec, poll_interval=poll_interval)

    def watch(self, run_id: str, timeout_sec: int = 900, poll_interval: float = 5.0) -> dict[str, Any]:
        t0 = time.time()
        last_state: str | None = None
        while time.time() - t0 < timeout_sec:
            st = self.call_tool("get_run_status", {"run_id": run_id})
            state = st.get("state")
            if state != last_state:
                print(
                    f"[{int(time.time() - t0)}s] run_id={run_id} state={state} phase={st.get('phase')}",
                    file=sys.stderr,
                    flush=True,
                )
                last_state = state
            if state in ("succeeded", "failed", "cancelled"):
                return st
            time.sleep(poll_interval)
        return {"state": "timeout_waiting", "run_id": run_id}


def _normalize_proc_name(name: str) -> str:
    cleaned = str(name or "").strip().lower()
    if cleaned.endswith(".exe"):
        cleaned = cleaned[:-4]
    return cleaned


def parse_emulator_process_patterns(
    extra_cli: Iterable[str] | None = None,
    env_value: str | None = None,
) -> tuple[str, ...]:
    """合并默认安卓模拟器进程名与环境变量/CLI 扩展项（去重保序）。"""
    raw_items: list[str] = list(DEFAULT_EMULATOR_PROCESSES)
    env_raw = os.environ.get("OK_AP_EMULATOR_PROCESSES", "") if env_value is None else env_value
    if env_raw:
        raw_items.extend(re.split(r"[,;\s]+", env_raw))
    if extra_cli:
        for entry in extra_cli:
            if entry:
                raw_items.extend(re.split(r"[,;\s]+", str(entry)))
    seen: set[str] = set()
    patterns: list[str] = []
    for item in raw_items:
        norm = _normalize_proc_name(item)
        if norm and norm not in seen:
            seen.add(norm)
            patterns.append(norm)
    return tuple(patterns)


def match_emulator_processes(
    processes: Iterable[Any],
    patterns: Iterable[str],
) -> list[dict[str, Any]]:
    """从本机运行进程列表中匹配常见安卓模拟器进程。"""
    norm_patterns = [_normalize_proc_name(p) for p in patterns if str(p).strip()]
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None]] = set()
    for proc in processes:
        if isinstance(proc, str):
            raw_name = proc
            pid: int | None = None
        elif isinstance(proc, dict):
            raw_name = str(proc.get("name") or proc.get("Name") or "")
            raw_pid = proc.get("pid") if "pid" in proc else proc.get("ProcessId")
            try:
                pid = int(raw_pid) if raw_pid is not None else None
            except (TypeError, ValueError):
                pid = None
        else:
            continue
        norm_name = _normalize_proc_name(raw_name)
        if not norm_name:
            continue
        matched_pattern: str | None = None
        for pat in norm_patterns:
            if any(ch in pat for ch in ("*", "?")):
                if fnmatch.fnmatchcase(norm_name, pat):
                    matched_pattern = pat
                    break
            elif norm_name == pat:
                matched_pattern = pat
                break
        if matched_pattern is not None:
            key = (norm_name, pid)
            if key not in seen:
                seen.add(key)
                hits.append({
                    "name": raw_name,
                    "pid": pid,
                    "matched_pattern": matched_pattern,
                })
    return hits


def _query_running_processes() -> list[dict[str, Any]]:
    """查询本机运行中的进程名与 PID，异常/超时/空输出/0 进程一律抛出异常走 Fail-Closed。"""
    ps_cmd = (
        "@(Get-CimInstance Win32_Process -ErrorAction Stop | "
        "Select-Object Name, ProcessId) | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=PROCESS_QUERY_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"查询本机运行进程超时（>{PROCESS_QUERY_TIMEOUT_SEC}s）") from None
    except OSError as exc:
        raise RuntimeError(f"无法执行本机进程查询：{exc}") from None

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit_code={proc.returncode}").strip()
        raise RuntimeError(f"查询本机运行进程失败：{err}")
    raw = (proc.stdout or "").strip()
    if not raw:
        raise RuntimeError("本机进程查询返回空输出，按 Fail-Closed 策略拒绝放行")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"解析本机进程列表失败：{exc}") from None

    if isinstance(data, dict):
        items = [data]
    elif isinstance(data, list):
        items = [item for item in data if isinstance(item, dict)]
    else:
        raise RuntimeError("本机进程列表返回格式异常")

    valid_items = [item for item in items if str(item.get("Name") or item.get("name") or "").strip()]
    if not valid_items:
        raise RuntimeError("本机进程查询结果为空（0 个有效进程），按 Fail-Closed 策略拒绝放行")
    return valid_items


def _build_query_ap_and_ok_ap_ps_script() -> str:
    """构造查询 AzurPromilia 与 ok-ap（pythonw.exe/python.exe）进程的 PowerShell 脚本。"""
    return (
        "$ap = @(Get-CimInstance Win32_Process -ErrorAction Stop | "
        "Where-Object { $_.Name -like 'AzurPromilia*' } | ForEach-Object { [int]$_.ProcessId }); "
        "$ok = @(Get-CimInstance Win32_Process -ErrorAction Stop | "
        "Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') "
        "-and $_.Name -notlike 'AzurPromilia*' "
        "-and $_.CommandLine -like '*ok-ap*' "
        "-and $_.CommandLine -notlike '*okap_daily.py*' } | "
        "ForEach-Object { [int]$_.ProcessId }); "
        "[pscustomobject]@{ ap_pids = $ap; ok_ap_pids = $ok } | ConvertTo-Json -Compress"
    )


def _query_ap_and_ok_ap_processes() -> tuple[list[int], list[int]]:
    """返回 (AzurPromilia PIDs, ok-ap pythonw/python PIDs)，异常或超时抛出 RuntimeError。"""
    ps_cmd = _build_query_ap_and_ok_ap_ps_script()
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=PROCESS_QUERY_TIMEOUT_SEC,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"查询 AzurPromilia/ok-ap 进程超时（>{PROCESS_QUERY_TIMEOUT_SEC}s）") from None
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or exc.stdout or f"exit_code={exc.returncode}").strip()
        raise RuntimeError(f"查询 AzurPromilia/ok-ap 进程失败：{err}") from None
    except OSError as exc:
        raise RuntimeError(f"无法执行 AzurPromilia/ok-ap 进程查询：{exc}") from None

    raw = (proc.stdout or "").strip()
    if not raw:
        raise RuntimeError("查询 AzurPromilia/ok-ap 进程返回空输出")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"解析 AzurPromilia/ok-ap 进程结果失败：{exc}") from None
    if not isinstance(data, dict):
        raise RuntimeError("AzurPromilia/ok-ap 进程查询返回非对象 JSON")

    raw_ap = data.get("ap_pids") or []
    raw_ok = data.get("ok_ap_pids") or []
    if isinstance(raw_ap, int):
        raw_ap = [raw_ap]
    if isinstance(raw_ok, int):
        raw_ok = [raw_ok]
    if not isinstance(raw_ap, list) or not isinstance(raw_ok, list):
        raise RuntimeError("AzurPromilia/ok-ap 进程 PID 字段格式异常")
    self_pid = os.getpid()
    ap_pids = [int(p) for p in raw_ap if int(p) != self_pid]
    ok_pids = [int(p) for p in raw_ok if int(p) != self_pid and int(p) not in ap_pids]
    return ap_pids, ok_pids


def _build_stop_ok_ap_ps_script(target_pids: list[int]) -> str:
    """构造仅安全停止 ok-ap 进程的 PowerShell 脚本（严禁使用只读自动变量 $pid）。"""
    clean_pids = [int(p) for p in target_pids if int(p) > 0]
    pid_csv = ",".join(str(p) for p in clean_pids)
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$targets = @({pid_csv}); "
        "$stopped = @(); "
        "foreach ($targetPid in $targets) { "
        "  $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$targetPid\" -ErrorAction SilentlyContinue; "
        "  if ($null -ne $p -and ($p.Name -eq 'pythonw.exe' -or $p.Name -eq 'python.exe') "
        "-and $p.Name -notlike 'AzurPromilia*' "
        "-and $p.CommandLine -like '*ok-ap*' -and $p.CommandLine -notlike '*okap_daily.py*') { "
        "    $children = @(Get-CimInstance Win32_Process -Filter \"ParentProcessId=$targetPid\" -ErrorAction SilentlyContinue | "
        "      Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') "
        "-and $_.Name -notlike 'AzurPromilia*' -and $_.CommandLine -notlike '*okap_daily.py*' } | "
        "      ForEach-Object { [int]$_.ProcessId }); "
        "    Stop-Process -Id $targetPid -Force -ErrorAction Stop; "
        "    if ($stopped -notcontains [int]$targetPid) { $stopped += [int]$targetPid }; "
        "    foreach ($childPid in $children) { "
        "      if ($childPid -gt 0 -and $childPid -ne $targetPid) { "
        "        Stop-Process -Id $childPid -Force -ErrorAction SilentlyContinue; "
        "        if ($stopped -notcontains $childPid) { $stopped += $childPid } "
        "      } "
        "    } "
        "  } "
        "}; "
        "[pscustomobject]@{ stopped = $stopped } | ConvertTo-Json -Compress"
    )


def _stop_ok_ap_processes() -> list[int]:
    """仅安全停止 ok-ap 进程（pythonw.exe/python.exe 且命令行含 ok-ap），绝不触碰 AzurPromilia，失败抛异常。"""
    ap_pids, ok_pids = _query_ap_and_ok_ap_processes()
    safe_targets = [p for p in ok_pids if p not in ap_pids and p != os.getpid() and p > 0]
    if not safe_targets:
        return []
    ps_cmd = _build_stop_ok_ap_ps_script(safe_targets)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=PROCESS_QUERY_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"安全停止 ok-ap 进程超时（>{PROCESS_QUERY_TIMEOUT_SEC}s）") from None
    except OSError as exc:
        raise RuntimeError(f"无法执行安全停止 ok-ap 进程命令：{exc}") from None

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit_code={proc.returncode}").strip()
        raise RuntimeError(f"安全停止 ok-ap 进程失败（rc={proc.returncode}）：{err}")

    raw = (proc.stdout or "").strip()
    if not raw:
        return safe_targets
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return safe_targets
    if isinstance(parsed, dict):
        stopped = parsed.get("stopped")
        if isinstance(stopped, int):
            return [stopped]
        if isinstance(stopped, list):
            return [int(x) for x in stopped]
    return safe_targets


def resolve_ok_script_log_path(ok_ap_dir: Path) -> Path:
    working_log = resolve_working_dir(ok_ap_dir) / "logs" / "ok-script.log"
    if working_log.exists():
        return working_log
    alt_log = ok_ap_dir / "logs" / "ok-script.log"
    if alt_log.exists():
        return alt_log
    return working_log


def resolve_main_window_config_path(ok_ap_dir: Path) -> Path:
    working = resolve_working_dir(ok_ap_dir)
    for candidate in (
        working / "configs" / "main_window.json",
        working / "main_window.json",
        ok_ap_dir / "configs" / "main_window.json",
    ):
        if candidate.exists():
            return candidate
    return working / "configs" / "main_window.json"


def extract_main_window_version(main_window_path: Path) -> str | None:
    """从 main_window.json 提取已写入的版本号（兼容 last_version / version 等键）。"""
    if not main_window_path.exists():
        return None
    try:
        data = json.loads(main_window_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    for key in (
        "last_version",
        "version",
        "app_version",
        "current_version",
        "copyright_version",
        "shown_version",
    ):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for key, val in data.items():
        if "version" in str(key).lower() and isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _read_log_since_offset(log_path: Path, start_offset: int = 0, tail_bytes: int = 65536) -> str:
    if not log_path.exists():
        return ""
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            if start_offset > 0 and size >= start_offset:
                fh.seek(start_offset)
                raw = fh.read()
            elif size > tail_bytes:
                fh.seek(size - tail_bytes)
                raw = fh.read()
            else:
                raw = fh.read()
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _slice_latest_startup_segment(log_text: str) -> str:
    """只截取日志中最后一个启动边界（如 ok-script init）之后的片段，避免命中历史旧日志。"""
    matches = list(_STARTUP_BOUNDARY_RE.finditer(log_text))
    if not matches:
        return log_text
    return log_text[matches[-1].start():]


def detect_copyright_modal_block(
    *,
    log_path: Path,
    main_window_path: Path,
    mcp_ready: bool,
    log_start_offset: int = 0,
    previous_version: str | None = None,
    previous_main_window_mtime: float | None = None,
    ok_ap_already_running: bool = False,
    now_wall_time: float | None = None,
    recent_window_sec: float = COPYRIGHT_RECENT_WINDOW_SEC,
) -> dict[str, Any]:
    """检测 ok-ap 升级后首次版权模态框阻塞 MCP 启动的特征。

    仅当同时满足：
    1) MCP 仍未就绪；
    2) logs/ok-script.log 最近一次启动段（或本次新增日志）含 `update success, show copyright`；
    3) main_window.json 已写入有效版本，且满足版本变更/mtime 更新（或已运行态下 mtime 在近期窗口内）；
    时判定为命中，杜绝历史旧日志误杀正常加载中的 ok-ap。
    """
    result: dict[str, Any] = {
        "blocked": False,
        "log_matched": False,
        "version": None,
        "version_updated": False,
        "log_path": str(log_path),
        "main_window_path": str(main_window_path),
    }
    if mcp_ready:
        return result

    effective_offset = 0 if ok_ap_already_running else log_start_offset
    raw_log_text = _read_log_since_offset(log_path, start_offset=effective_offset)
    scoped_log_text = _slice_latest_startup_segment(raw_log_text)
    log_matched = COPYRIGHT_MODAL_LOG_MARKER in scoped_log_text.lower()
    result["log_matched"] = log_matched
    if not log_matched:
        return result

    current_version = extract_main_window_version(main_window_path)
    result["version"] = current_version
    if not current_version:
        return result

    mw_mtime: float | None = None
    if main_window_path.exists():
        try:
            mw_mtime = main_window_path.stat().st_mtime
        except OSError:
            mw_mtime = None

    mtime_updated = (
        previous_main_window_mtime is not None
        and mw_mtime is not None
        and mw_mtime > previous_main_window_mtime
    )
    version_changed = previous_version is None or current_version != previous_version

    if ok_ap_already_running:
        # 已运行态下绝不无条件短路：必须版本/mtime 变更，或 main_window.json 确在近期窗口内写入
        wall_now = time.time() if now_wall_time is None else float(now_wall_time)
        mw_recently_written = (
            mw_mtime is not None
            and 0.0 <= (wall_now - mw_mtime) <= float(recent_window_sec)
        )
        version_updated = bool(
            (previous_version is not None and current_version != previous_version)
            or mtime_updated
            or mw_recently_written
        )
    else:
        version_updated = bool(version_changed or mtime_updated)

    result["version_updated"] = version_updated
    result["blocked"] = bool(log_matched and version_updated)
    return result


def _make_unique_task_name(prefix: str) -> str:
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", str(prefix or "Weicoz_Launch_Tmp")).strip("_") or "Weicoz_Launch_Tmp"
    return f"{safe_prefix}_{os.getpid()}_{secrets_mod.token_hex(4)}"


def _build_interactive_task_ps_script() -> str:
    """构造零字符串插值、带 try/finally 自动清理的高权限交互计划任务脚本。"""
    return (
        "$ErrorActionPreference = 'Stop'; "
        "$taskName = $env:WEICOZ_TASK_NAME; "
        "$exe = $env:WEICOZ_TASK_EXE; "
        "$taskArgs = $env:WEICOZ_TASK_ARGS; "
        "$workdir = $env:WEICOZ_TASK_WORKDIR; "
        "$user = \"$env:USERDOMAIN\\$env:USERNAME\"; "
        "$p = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
        "$a = New-ScheduledTaskAction -Execute $exe -Argument $taskArgs -WorkingDirectory $workdir; "
        "try { "
        "  Register-ScheduledTask -TaskName $taskName -Action $a -Principal $p -Settings $s -Force | Out-Null; "
        "  Start-ScheduledTask -TaskName $taskName; "
        "  Start-Sleep -Seconds 2; "
        "} finally { "
        "  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue | Out-Null; "
        "}"
    )


def _launch_via_interactive_task(task_name: str, exe: str, args: str, workdir: str) -> None:
    """使用一次性高权限交互计划任务，经环境变量传参防注入并在 finally 中确保清理任务。"""
    unique_name = _make_unique_task_name(task_name)
    ps_script = _build_interactive_task_ps_script()
    env = dict(os.environ)
    env["WEICOZ_TASK_NAME"] = unique_name
    env["WEICOZ_TASK_EXE"] = str(exe)
    env["WEICOZ_TASK_ARGS"] = str(args)
    env["WEICOZ_TASK_WORKDIR"] = str(workdir)
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        env=env,
        timeout=INTERACTIVE_TASK_TIMEOUT_SEC,
        check=True,
    )


def launch_stack(
    *,
    ok_ap_dir: Path,
    conn_dir: Path,
    game_exe: Path | None,
    no_game: bool = False,
    wait_mcp: int = DEFAULT_WAIT_MCP_SEC,
    allow_emulator_coexist: bool = False,
    extra_emulator_processes: Iterable[str] | None = None,
    prune_stale_mcp: bool = False,
    poll_interval: float = 2.0,
    restart_settle_sec: float = 1.5,
    process_lister: Any = None,
    ap_ok_inspector: Any = None,
    task_launcher: Any = None,
    ok_ap_stopper: Any = None,
    pid_alive_checker: Any = None,
    mcp_prober: Any = None,
    sleep_fn: Any = None,
    monotonic_fn: Any = None,
) -> tuple[dict[str, Any], int]:
    """拉起 ok-ap 与游戏，内置模拟器互斥防卡死守卫、陈旧 MCP 连接过滤探活与版权模态框 1 次自愈。"""
    list_procs = process_lister or _query_running_processes
    inspect_ap_ok = ap_ok_inspector or _query_ap_and_ok_ap_processes
    launch_task = task_launcher or _launch_via_interactive_task
    stop_ok_ap = ok_ap_stopper or _stop_ok_ap_processes
    check_pid_alive = pid_alive_checker or is_pid_alive
    probe_mcp = mcp_prober or probe_mcp_connection
    do_sleep = sleep_fn or time.sleep
    now_mono = monotonic_fn or time.monotonic

    try:
        ap_pids, ok_pids = inspect_ap_ok()
    except Exception as exc:
        if not no_game and not allow_emulator_coexist:
            return {
                "ok": False,
                "blocked": True,
                "error_code": "EMULATOR_CHECK_FAILED",
                "error": f"查询 AzurPromilia/ok-ap 运行态失败，按 Fail-Closed 策略拒绝启动：{exc}",
                "detected_emulators": [],
                "emulator_guard": {
                    "checked": True,
                    "blocked": True,
                    "override": False,
                    "check_error": str(exc),
                },
                "launched": [],
                "already_running": {"AzurPromilia": False, "ok_ap": False},
                "mcp_ready": False,
                "mcp_conn_dir": str(conn_dir),
                "action_required": "排查本机进程查询权限后重试，或确认无模拟器运行后显式传入 --allow-emulator-coexist",
            }, 3
        raise
    ap_cnt, ok_cnt = len(ap_pids), len(ok_pids)

    detected_emulators: list[dict[str, Any]] = []
    emulator_guard: dict[str, Any] = {
        "checked": False,
        "blocked": False,
        "override": bool(allow_emulator_coexist),
    }

    # 1. 启动 AzurPromilia 前执行严格 Fail-Closed 安卓模拟器互斥守卫
    if ap_cnt == 0 and not no_game:
        patterns = parse_emulator_process_patterns(extra_cli=extra_emulator_processes)
        emulator_guard["checked"] = True
        emulator_guard["patterns_count"] = len(patterns)
        try:
            running_procs = list_procs()
        except Exception as exc:
            emulator_guard["check_error"] = str(exc)
            if not allow_emulator_coexist:
                emulator_guard["blocked"] = True
                return {
                    "ok": False,
                    "blocked": True,
                    "error_code": "EMULATOR_CHECK_FAILED",
                    "error": f"模拟器互斥守卫无法核验本机进程，按 Fail-Closed 策略拒绝启动 AzurPromilia：{exc}",
                    "detected_emulators": [],
                    "emulator_guard": emulator_guard,
                    "launched": [],
                    "already_running": {
                        "AzurPromilia": False,
                        "ok_ap": ok_cnt > 0,
                    },
                    "mcp_ready": False,
                    "mcp_conn_dir": str(conn_dir),
                    "action_required": "排查本机进程查询权限后重试，或确认无模拟器运行后显式传入 --allow-emulator-coexist",
                }, 3
            print(
                f"警告：进程检测失败（{exc}），因已显式指定 --allow-emulator-coexist 继续启动。",
                file=sys.stderr,
            )
        else:
            detected_emulators = match_emulator_processes(running_procs, patterns)
            if detected_emulators and not allow_emulator_coexist:
                emulator_guard["blocked"] = True
                emu_summary = ", ".join(
                    f"{e['name']}(pid={e['pid']})" if e.get("pid") is not None else str(e["name"])
                    for e in detected_emulators
                )
                return {
                    "ok": False,
                    "blocked": True,
                    "error_code": "EMULATOR_COEXIST_BLOCKED",
                    "error": (
                        f"检测到运行中的安卓模拟器进程（{emu_summary}），默认严格拒绝启动 AzurPromilia "
                        "以防止 16GB 内存机器卡死；请先关闭模拟器，或显式传入 --allow-emulator-coexist 覆写。"
                    ),
                    "detected_emulators": detected_emulators,
                    "emulator_guard": emulator_guard,
                    "launched": [],
                    "already_running": {
                        "AzurPromilia": False,
                        "ok_ap": ok_cnt > 0,
                    },
                    "mcp_ready": False,
                    "mcp_conn_dir": str(conn_dir),
                    "action_required": "先关闭运行中的安卓模拟器进程后重试，或显式传入 --allow-emulator-coexist 覆写",
                }, 3
            if detected_emulators and allow_emulator_coexist:
                print(
                    f"警告：检测到安卓模拟器进程（{[e['name'] for e in detected_emulators]}），"
                    "因已显式指定 --allow-emulator-coexist 继续启动。",
                    file=sys.stderr,
                )
    else:
        emulator_guard["reason"] = "no_game" if no_game else "game_already_running"

    # 记录启动前日志偏移与 main_window.json 基线，供升级版权弹窗检测使用
    log_path_before = resolve_ok_script_log_path(ok_ap_dir)
    mw_path_before = resolve_main_window_config_path(ok_ap_dir)
    log_start_offset = log_path_before.stat().st_size if log_path_before.exists() else 0
    prev_version = extract_main_window_version(mw_path_before)
    prev_mw_mtime = mw_path_before.stat().st_mtime if mw_path_before.exists() else None

    launched: list[str] = []
    if ok_cnt == 0:
        launch_spec = resolve_ok_ap_launch_spec(ok_ap_dir)
        if launch_spec is None:
            raise SystemExit(f"错误：{_format_missing_launcher_error(ok_ap_dir)}")
        launch_exe, launch_args, launch_workdir = launch_spec
        launch_task(
            "Weicoz_Launch_OkAp_Tmp",
            launch_exe,
            launch_args,
            launch_workdir,
        )
        launched.append("ok-ap")

    if ap_cnt == 0 and not no_game:
        if game_exe is None or not game_exe.exists():
            print(
                "警告：未找到 AzurPromilia.exe（请设 AZUR_PROMILIA_EXE 或在 ok-ap 中绑定游戏路径），仅拉起 ok-ap。",
                file=sys.stderr,
            )
        else:
            launch_task(
                "Weicoz_Launch_Azur_Tmp",
                str(game_exe),
                "-start=azurpromilia_launcher",
                str(game_exe.parent),
            )
            launched.append("AzurPromilia")

    # 2. 等待 MCP 就绪（默认 180s，过滤死 PID 陈旧文件并实际探活）+ 升级版权模态框 1 次安全重启自愈
    copyright_recovery: dict[str, Any] = {
        "triggered": False,
        "restarted_ok_ap": False,
        "killed_game": False,
        "attempts": 0,
        "max_attempts": MAX_COPYRIGHT_MODAL_RESTARTS,
        "detected_version": None,
        "recovered": False,
    }

    mcp_ready = False
    ready_conn: dict[str, Any] | None = None
    seen_stale: dict[str, dict[str, Any]] = {}
    last_probe_error: str | None = None
    wait_budget = max(0, int(wait_mcp))
    deadline = now_mono() + wait_budget
    while True:
        live_conns, stale_conns = discover_mcp_connections(
            conn_dir,
            pid_alive_checker=check_pid_alive,
            prune_stale=prune_stale_mcp,
        )
        for st_entry in stale_conns:
            seen_stale[st_entry["path"]] = st_entry

        for conn in live_conns:
            try:
                probe_res = probe_mcp(conn["url"], conn["token"])
                if isinstance(probe_res, tuple):
                    probe_ok, probe_err = bool(probe_res[0]), probe_res[1]
                else:
                    probe_ok, probe_err = bool(probe_res), None
            except Exception as exc:
                probe_ok, probe_err = False, redact_secrets(f"{type(exc).__name__}: {exc}", (conn["token"],))
            if probe_ok:
                mcp_ready = True
                ready_conn = {
                    "url": conn["url"],
                    "pid": conn["pid"],
                    "file": str(conn["path"]),
                }
                last_probe_error = None
                break
            if probe_err:
                last_probe_error = str(probe_err)

        if mcp_ready:
            break

        if copyright_recovery["attempts"] < MAX_COPYRIGHT_MODAL_RESTARTS:
            modal_check = detect_copyright_modal_block(
                log_path=resolve_ok_script_log_path(ok_ap_dir),
                main_window_path=resolve_main_window_config_path(ok_ap_dir),
                mcp_ready=False,
                log_start_offset=log_start_offset,
                previous_version=prev_version,
                previous_main_window_mtime=prev_mw_mtime,
                ok_ap_already_running=(ok_cnt > 0),
            )
            if modal_check["blocked"]:
                launch_spec = resolve_ok_ap_launch_spec(ok_ap_dir)
                copyright_recovery["triggered"] = True
                copyright_recovery["detected_version"] = modal_check["version"]
                copyright_recovery["attempts"] += 1
                if launch_spec is not None:
                    try:
                        stopped_pids = stop_ok_ap()
                    except Exception as exc:
                        copyright_recovery["restarted_ok_ap"] = False
                        copyright_recovery["killed_game"] = False
                        copyright_recovery["error"] = f"安全停止 ok-ap 进程失败，中止自动重启：{exc}"
                    else:
                        copyright_recovery["restarted_ok_ap"] = True
                        copyright_recovery["stopped_ok_ap_pids"] = list(stopped_pids)
                        copyright_recovery["killed_game"] = False
                        if restart_settle_sec > 0:
                            do_sleep(restart_settle_sec)
                        launch_exe, launch_args, launch_workdir = launch_spec
                        launch_task(
                            "Weicoz_Launch_OkAp_Tmp",
                            launch_exe,
                            launch_args,
                            launch_workdir,
                        )
                        launched.append("ok-ap(restarted)")
                        deadline = now_mono() + wait_budget
                        continue
                else:
                    copyright_recovery["restarted_ok_ap"] = False
                    copyright_recovery["error"] = f"{_format_missing_launcher_error(ok_ap_dir)}，无法安全重启 ok-ap"

        if now_mono() >= deadline:
            break
        do_sleep(poll_interval)

    if mcp_ready and copyright_recovery["triggered"]:
        copyright_recovery["recovered"] = True

    out = {
        "ok": mcp_ready,
        "blocked": False,
        "launched": launched,
        "already_running": {
            "AzurPromilia": ap_cnt > 0,
            "ok_ap": ok_cnt > 0,
        },
        "emulator_guard": emulator_guard,
        "detected_emulators": detected_emulators,
        "wait_mcp_sec": wait_budget,
        "copyright_modal_recovery": copyright_recovery,
        "mcp_ready": mcp_ready,
        "mcp_connection": ready_conn,
        "stale_mcp_files": list(seen_stale.values()),
        "last_mcp_probe_error": last_probe_error,
        "mcp_conn_dir": str(conn_dir),
    }
    return redact_secrets(out), (0 if mcp_ready else 2)


def cmd_launch(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir)
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    game_exe = resolve_game_exe(ok_ap_dir, args.game_exe)
    out, exit_code = launch_stack(
        ok_ap_dir=ok_ap_dir,
        conn_dir=conn_dir,
        game_exe=game_exe,
        no_game=bool(args.no_game),
        wait_mcp=args.wait_mcp,
        allow_emulator_coexist=bool(args.allow_emulator_coexist),
        extra_emulator_processes=args.emulator_process,
        prune_stale_mcp=bool(args.prune_stale_mcp),
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return exit_code


def _is_game_running() -> bool:
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'AzurPromilia*' }).Count",
            ],
            capture_output=True,
            text=True,
            timeout=PROCESS_QUERY_TIMEOUT_SEC,
            check=False,
        )
        return int((proc.stdout or "").strip() or "0") > 0
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return False


def cmd_status(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if args.ok_ap_dir or os.environ.get("OK_AP_DIR") else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    if args.run_id:
        st = cli.call_tool("get_run_status", {"run_id": args.run_id})
        cleaned_st = redact_secrets(_redact_pii_recursive(st), cli._secrets)
        print(json.dumps(cleaned_st, ensure_ascii=False, indent=2))
        return 0
    if not _is_game_running():
        # 游戏未运行时不调用 run_code，防止 ok-ap prepare() 自动拉起游戏
        cfg_snapshot = None
        if ok_ap_dir is not None:
            cfg_file = resolve_working_dir(ok_ap_dir) / "configs" / "CommissionDailyTask.json"
            if cfg_file.exists():
                cfg_snapshot = json.loads(cfg_file.read_text(encoding="utf-8"))
        print(json.dumps({
            "game_running": False,
            "mcp_url": cli.url,
            "mcp_pid": cli.pid,
            "commission_config": cfg_snapshot,
        }, ensure_ascii=False, indent=2))
        return 0
    snippet = """
import win32gui
from src.tasks.onetime.daily_task import DailyTask
from src.tasks.onetime.commission_daily_task import CommissionDailyTask
from src.data.page import Page
t = self.get_task_by_class(DailyTask)
c = self.get_task_by_class(CommissionDailyTask)
f = t.next_frame()
boxes = t.ocr(frame=f)
{
    "foreground_window": win32gui.GetWindowText(win32gui.GetForegroundWindow()),
    "matched_pages": [n for n, p in Page.all_pages.items() if t.ui_page_appear(p)],
    "commission_stage": c.commission_name,
    "in_game_auto": c._sub_task_cfg("使用游戏内自动战斗"),
    "ocr_preview": [b.name for b in boxes if b.name.strip()][:35],
}
"""
    st = cli.run_code_wait(snippet, timeout_sec=25, poll_interval=1.0)
    cleaned_st = redact_secrets(_redact_pii_recursive(st), cli._secrets)
    print(json.dumps(cleaned_st, ensure_ascii=False, indent=2))
    return 0 if st.get("state") == "succeeded" else 1


_FOREGROUND_HELPER_SNIPPET = """
def _is_valid_hwnd(val):
    return isinstance(val, int) and not isinstance(val, bool) and val > 0

def _resolve_task_hwnd(task):
    getter = getattr(task, "get_game_hwnd", None)
    if callable(getter):
        try:
            h = getter()
            if _is_valid_hwnd(h):
                return h
        except Exception as exc:
            if type(exc).__name__ == "TaskDisabledException":
                raise
    exec_obj = getattr(task, "executor", None)
    dm = getattr(exec_obj, "device_manager", None)
    hw = getattr(dm, "hwnd_window", None)
    for obj in (hw, getattr(exec_obj, "interaction", None), task):
        h = getattr(obj, "hwnd", None)
        if _is_valid_hwnd(h):
            return h
    return 0

def _ensure_game_foreground(task):
    hwnd = _resolve_task_hwnd(task)
    try:
        from src.interaction.mouse import ensure_foreground
        if hwnd and ensure_foreground(hwnd, activate=True):
            return True
    except ImportError:
        pass
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            raise
    interaction = getattr(getattr(task, "executor", None), "interaction", None)
    act = getattr(interaction, "activate", None)
    if callable(act):
        try:
            act()
            return True
        except Exception as exc:
            if type(exc).__name__ == "TaskDisabledException":
                raise
    return False
"""

_ENSURE_MAIN_HELPER_SNIPPET = """
def _ensure_main_with_wgc_fallback(task, timeout_sec=150.0, retry_timeout_sec=45.0):
    _ensure_game_foreground(task)
    ensure_fn = getattr(task, "ensure_main", None)
    if not callable(ensure_fn):
        task.ui_ensure(page_main, time_out=timeout_sec)
        return {"ok": True, "attempts": 1, "recovered": False, "via": "ui_ensure"}
    try:
        ensure_fn(time_out=timeout_sec)
        return {"ok": True, "attempts": 1, "recovered": False, "via": "ensure_main"}
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            raise
        # 冷进大世界或 WGC->BitBlt 回退超时后，先二次核验窗口是否已在主界面
        _ensure_game_foreground(task)
        try:
            task.next_frame()
        except Exception as nf_exc:
            if type(nf_exc).__name__ == "TaskDisabledException":
                raise
        if task.ui_page_appear(page_main):
            return {"ok": True, "attempts": 1, "recovered": True, "via": "ui_page_appear_check"}
        # 允许最多 1 次有界重试
        task.sleep(1.5)
        _ensure_game_foreground(task)
        try:
            ensure_fn(time_out=retry_timeout_sec)
            return {"ok": True, "attempts": 2, "recovered": True, "via": "retry"}
        except Exception as retry_exc:
            if type(retry_exc).__name__ == "TaskDisabledException":
                raise
            try:
                task.next_frame()
            except Exception as nf_exc2:
                if type(nf_exc2).__name__ == "TaskDisabledException":
                    raise
            if task.ui_page_appear(page_main):
                return {"ok": True, "attempts": 2, "recovered": True, "via": "post_retry_check"}
            raise
"""

_WEEKLY_AUDIT_HELPER_SNIPPET = """
def _is_page_not_found_exc(exc):
    return type(exc).__name__ == "PageNotFoundError" or "Unknown page" in str(exc)

def _wait_page_fade_grace(task, pages, max_wait=5.0, poll_interval=0.5):
    t_start = time.monotonic()
    while True:
        try:
            task.next_frame()
        except Exception as exc:
            if type(exc).__name__ == "TaskDisabledException":
                raise
        for pg in pages:
            try:
                if task.ui_page_appear(pg):
                    return True
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
        if time.monotonic() - t_start >= max_wait:
            return False
        task.sleep(poll_interval)

def _scrub_ocr_uid(text):
    import re as _re
    out = _re.sub(
        r"(?i)(?<![A-Za-z0-9_])(?:uid|u\\.?i\\.?d|账号(?:id)?|玩家id)\\s*[:：#\\-_]?\\s*\\d{5,14}(?!\\d)",
        "UID:[REDACTED_UID]",
        str(text or ""),
    )
    out = _re.sub(r"\\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}\\b", "[REDACTED_EMAIL]", out)
    out = _re.sub(r"(?<!\\d)1[3-9]\\d{9}(?!\\d)", "[REDACTED_PHONE]", out)
    out = _re.sub(r"(?<!\\d)\\d{8,14}(?!\\d)", "[REDACTED_UID]", out)
    return out.strip()

def _safe_ocr_texts(task):
    frame = task.next_frame()
    out = []
    for box in (task.ocr(frame=frame) or []):
        raw = str(getattr(box, "name", "") or "").strip()
        if not raw:
            continue
        cleaned = _scrub_ocr_uid(raw)
        if not cleaned or cleaned in ("[REDACTED_UID]", "UID:[REDACTED_UID]"):
            continue
        out.append(cleaned)
    return out

def _parse_compact_weekly_audit_remote(daily_clean, weekly_clean, comm_clean, returned_to_main):
    import re as _re
    ratio_re = _re.compile(r"(\\d+)\\s*[/／]\\s*(\\d+)")
    ui_noise = {
        "日常", "周常", "活跃", "活跃度", "日常活跃", "周常活跃",
        "每日", "每周", "前往", "领取", "一键领取", "全部领取",
        "已完成", "未完成", "奖励", "刷新", "关闭", "返回",
    }

    def _pick_ratio(texts, min_max=1, max_max=None, prefer_max_ge=None):
        cands = []
        for s in texts:
            for m in ratio_re.finditer(s):
                cur, tot = int(m.group(1)), int(m.group(2))
                if tot < min_max:
                    continue
                if max_max is not None and tot > max_max:
                    continue
                cands.append((cur, tot, f"{cur}/{tot}"))
        if not cands:
            return {"current": None, "max": None, "raw": None}
        if prefer_max_ge is not None:
            pref = [c for c in cands if c[1] >= prefer_max_ge]
            if pref:
                c = pref[0]
                return {"current": c[0], "max": c[1], "raw": c[2]}
        c = cands[0]
        return {"current": c[0], "max": c[1], "raw": c[2]}

    daily_active = _pick_ratio(daily_clean, min_max=50, max_max=1000, prefer_max_ge=100)
    weekly_active = _pick_ratio(weekly_clean, min_max=100, max_max=5000, prefer_max_ge=300)

    weekly_tasks = []
    seen = set()
    for idx, line in enumerate(weekly_clean):
        if line in ui_noise or ratio_re.fullmatch(line) or line.isdigit():
            continue
        if "[REDACTED_UID]" in line and len(line.replace("[REDACTED_UID]", "").strip(" :：")) == 0:
            continue
        if len(line) < 3:
            continue
        short_line = line[:16]
        if short_line in seen:
            continue
        seen.add(short_line)
        progress = None
        status = "unknown"
        m = ratio_re.search(line)
        if m:
            cur, tot = int(m.group(1)), int(m.group(2))
            progress = f"{cur}/{tot}"
            status = "completed" if cur >= tot else "in_progress"
        else:
            for look in weekly_clean[idx + 1 : idx + 3]:
                if look in ("已完成", "已领取"):
                    status = "completed"
                    break
                if look in ("前往", "未完成"):
                    status = "in_progress"
                    break
                lm = ratio_re.fullmatch(look)
                if lm:
                    cur, tot = int(lm.group(1)), int(lm.group(2))
                    if tot < 100:
                        progress = f"{cur}/{tot}"
                        status = "completed" if cur >= tot else "in_progress"
                        break
        entry = {"text": short_line, "progress": progress, "status": status}
        if len(repr(weekly_tasks)) + len(repr(entry)) > 480:
            break
        weekly_tasks.append(entry)
        if len(weekly_tasks) >= 12:
            break

    wang_e_idx = next((i for i, t in enumerate(comm_clean) if "往厄残影" in t or "往厄" in t), None)
    wang_e = {"found": wang_e_idx is not None, "remaining": None, "max": None, "raw": None}
    if wang_e_idx is not None:
        win = comm_clean[max(0, wang_e_idx - 1) : min(len(comm_clean), wang_e_idx + 5)]
        ri = _pick_ratio(win, min_max=1, max_max=20)
        wang_e["remaining"] = ri["current"]
        wang_e["max"] = ri["max"]
        wang_e["raw"] = ri["raw"]

    return {
        "read_only": True,
        "daily_active": daily_active,
        "weekly_active": weekly_active,
        "weekly_tasks": weekly_tasks,
        "wang_e_can_ying": wang_e,
        "returned_to_main": bool(returned_to_main),
    }

def _click_norm_box(task, x1, y1, x2, y2):
    box_fn = getattr(task, "box_of_screen", None)
    if callable(box_fn):
        task.click(box_fn(x1, y1, x2, y2))
    else:
        task.click((x1 + x2) / 2.0, (y1 + y2) / 2.0)

def _run_readonly_weekly_audit(task, page_active_obj, page_commission_obj, page_main_obj, fade_grace=5.0, fade_poll=0.5):
    daily_ocr = []
    weekly_ocr = []
    commission_ocr = []
    audit_error = None
    _disabled = False
    try:
        _ensure_game_foreground(task)
        task.ui_ensure(page_active_obj)
        task.sleep(0.5)
        _click_norm_box(task, 0.4104, 0.0296, 0.4500, 0.0537)
        task.sleep(0.6)
        daily_ocr = _safe_ocr_texts(task)
        _click_norm_box(task, 0.5500, 0.0315, 0.5891, 0.0537)
        task.sleep(0.8)
        weekly_ocr = _safe_ocr_texts(task)
        for _att in range(2):
            try:
                _ensure_game_foreground(task)
                task.ui_ensure(page_commission_obj)
                break
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                if _att == 0 and _is_page_not_found_exc(exc):
                    if _wait_page_fade_grace(task, (page_commission_obj, page_main_obj), max_wait=fade_grace, poll_interval=fade_poll):
                        if task.ui_page_appear(page_commission_obj):
                            break
                        continue
                raise
        task.sleep(0.6)
        commission_ocr = _safe_ocr_texts(task)
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            _disabled = True
            raise
        audit_error = f"{type(exc).__name__}: {str(exc)[:120]}"
    finally:
        if not _disabled:
            try:
                _ensure_game_foreground(task)
                task.ui_ensure(page_main_obj)
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
    returned_to_main = False
    try:
        returned_to_main = bool(task.ui_page_appear(page_main_obj))
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            raise
        returned_to_main = False
    res = _parse_compact_weekly_audit_remote(daily_ocr, weekly_ocr, commission_ocr, returned_to_main)
    if audit_error:
        res["error"] = audit_error
    return res
"""


def build_scan_xingci_snippet(
    slots: list[float],
    *,
    char_page_timeout_sec: float = DEFAULT_CHAR_PAGE_TIMEOUT_SEC,
    xingci_tab_timeout_sec: float = DEFAULT_XINGCI_TAB_TIMEOUT_SEC,
    poll_interval_sec: float = 0.8,
    xingci_tab_override: tuple[float, float] | None = None,
    source_btn_override: tuple[float, float] | None = None,
    save_tab_fail_frame_path: str | None = None,
    save_missing_src_frame_path: str | None = None,
) -> str:
    """构造带前台置前守卫、弱加载 OCR 到达守卫、动态分辨率缩放与 try/finally 归位的星赐巡检代码片段。"""
    return (
        """
import os
import time
from src.tasks.onetime.daily_task import DailyTask
from src.data.page import page_main
"""
        + _FOREGROUND_HELPER_SNIPPET
        + f"""
t = self.get_task_by_class(DailyTask)
_ensure_game_foreground(t)
t.sleep(0.4)

CHAR_PAGE_MARKERS = {CHAR_PAGE_ARRIVAL_MARKERS!r}
XINGCI_TAB_MARKERS = {XINGCI_TAB_READY_MARKERS!r}
XINGCI_BADGE_MARKERS = ("未赐予", "可赐予", "已赐予", "前往升级")
FALLBACK_TAB_POS = {XINGCI_TAB_FALLBACK_POS!r}
XINGCI_TAB_OVERRIDE = {xingci_tab_override!r}
SOURCE_BTN_OVERRIDE = {source_btn_override!r}
SAVE_TAB_FAIL_FRAME_PATH = {save_tab_fail_frame_path!r}
SAVE_MISSING_SRC_FRAME_PATH = {save_missing_src_frame_path!r}
CHAR_PAGE_TIMEOUT = {float(char_page_timeout_sec)!r}
XINGCI_TAB_TIMEOUT = {float(xingci_tab_timeout_sec)!r}
POLL_INTERVAL = {float(poll_interval_sec)!r}

frame_dims = [1920.0, 1080.0]
last_frame_holder = [None]
saved_tab_fail_frame = [False]
saved_missing_src_frame = [False]

def _update_dims(frame):
    shape = getattr(frame, "shape", None)
    if shape is not None and len(shape) >= 2:
        try:
            fh = float(shape[0])
            fw = float(shape[1])
            if fw > 0 and fh > 0:
                frame_dims[0] = fw
                frame_dims[1] = fh
                return
        except Exception:
            pass
    tw = getattr(t, "width", 0) or 0
    th = getattr(t, "height", 0) or 0
    if tw > 0 and th > 0:
        frame_dims[0] = float(tw)
        frame_dims[1] = float(th)

def _save_frame_file(frame, path_str):
    if not path_str or frame is None:
        return False
    try:
        os.makedirs(os.path.dirname(path_str) or ".", exist_ok=True)
        try:
            import cv2
            return bool(cv2.imwrite(path_str, frame))
        except Exception:
            from PIL import Image
            Image.fromarray(frame[:, :, ::-1]).save(path_str)
            return True
    except Exception:
        return False

def click_norm(rx, ry):
    t.click(int(round(rx * frame_dims[0])), int(round(ry * frame_dims[1])))

def ocr_boxes():
    f = t.next_frame()
    last_frame_holder[0] = f
    _update_dims(f)
    fw, fh = frame_dims[0], frame_dims[1]
    out = []
    for b in t.ocr(frame=f):
        name = str(getattr(b, "name", "") or "").strip()
        if not name:
            continue
        bx = float(getattr(b, "x", 0))
        by = float(getattr(b, "y", 0))
        bw = float(getattr(b, "width", 0) or 0)
        bh = float(getattr(b, "height", 0) or 0)
        cx = (bx + bw / 2.0) / fw
        cy = (by + bh / 2.0) / fh
        out.append((round(bx / fw, 3), round(by / fh, 3), name, round(cx, 3), round(cy, 3)))
    return out

def match_any_marker(boxes, markers):
    for item in boxes:
        txt = item[2]
        low = txt.lower()
        for m in markers:
            if m.isascii():
                if m.lower() in low:
                    return m
            elif m in txt:
                return m
    return None

def find_xingci_tab_pos(boxes):
    if XINGCI_TAB_OVERRIDE is not None:
        return tuple(XINGCI_TAB_OVERRIDE), "local_ai_locate"
    bottom_hits = [item for item in boxes if "星赐" in item[2] and item[4] >= 0.80]
    if bottom_hits:
        return (bottom_hits[0][3], bottom_hits[0][4]), "ocr"
    exact_hits = [item for item in boxes if item[2].strip() == "星赐"]
    if exact_hits:
        return (exact_hits[0][3], exact_hits[0][4]), "ocr"
    return FALLBACK_TAB_POS, "fallback"

def ensure_back_to_main():
    if t.ui_page_appear(page_main):
        return True
    for _ in range(3):
        try:
            click_norm(0.973, 0.037)
            t.sleep(0.8)
        except Exception as exc:
            if type(exc).__name__ == "TaskDisabledException":
                raise
        if t.ui_page_appear(page_main):
            return True
        try:
            t.send_key("esc")
            t.sleep(0.8)
        except Exception as exc:
            if type(exc).__name__ == "TaskDisabledException":
                raise
        if t.ui_page_appear(page_main):
            return True
    return bool(t.ui_page_appear(page_main))

result_payload = None
_aborted_by_disable = False
try:
    if t.ui_page_appear(page_main):
        t.send_key("c")
        t.sleep(0.5)

    # 1. 最长 15s 轮询等待角色页加载完成（直到 OCR 命中 星赐 / DETAILS / 临阶度）
    t_char_start = time.monotonic()
    char_page_ready = False
    char_matched_marker = None
    last_boxes = []
    while True:
        last_boxes = ocr_boxes()
        char_matched_marker = match_any_marker(last_boxes, CHAR_PAGE_MARKERS)
        if char_matched_marker is not None:
            char_page_ready = True
            break
        if time.monotonic() - t_char_start >= CHAR_PAGE_TIMEOUT:
            break
        t.sleep(POLL_INTERVAL)

    if not char_page_ready:
        result_payload = {{
            "ok": False,
            "error_code": "CHAR_PAGE_LOAD_TIMEOUT",
            "error": "按 c 后超时未检测到角色页（未命中 星赐 / DETAILS / 临阶度），已中止扫描以防误报全 0",
            "char_page_ready": False,
            "xingci_tab_ready": False,
            "char_wait_sec": round(time.monotonic() - t_char_start, 2),
            "frame_size": [int(frame_dims[0]), int(frame_dims[1])],
            "on_main": False,
            "last_ocr": [x[2] for x in last_boxes[:25]],
            "slots": [],
        }}
    else:
        # 2. 点击「星赐」页签：优先 OCR 定位坐标，否则回退 (0.165, 0.955)（或经过 ROI 校验的 local-ai 坐标）
        tab_pos, tab_source = find_xingci_tab_pos(last_boxes)
        click_norm(tab_pos[0], tab_pos[1])
        t.sleep(0.8)

        # 3. 验证已真实进入星赐页签后再扫描 4 个槽位（中途允许按最新 OCR 补点 1 次）
        t_tab_start = time.monotonic()
        xingci_tab_ready = False
        xingci_matched_marker = None
        retried_tab_click = False
        while True:
            last_boxes = ocr_boxes()
            xingci_matched_marker = match_any_marker(last_boxes, XINGCI_TAB_MARKERS)
            if xingci_matched_marker is not None:
                xingci_tab_ready = True
                break
            elapsed_tab = time.monotonic() - t_tab_start
            if elapsed_tab >= XINGCI_TAB_TIMEOUT:
                break
            if not retried_tab_click and elapsed_tab >= max(POLL_INTERVAL * 2.0, XINGCI_TAB_TIMEOUT / 2.0):
                retried_tab_click = True
                retry_pos, retry_src = find_xingci_tab_pos(last_boxes)
                if retry_src in ("ocr", "local_ai_locate"):
                    tab_pos, tab_source = retry_pos, retry_src
                click_norm(tab_pos[0], tab_pos[1])
            t.sleep(POLL_INTERVAL)

        if not xingci_tab_ready:
            if SAVE_TAB_FAIL_FRAME_PATH:
                saved_tab_fail_frame[0] = _save_frame_file(last_frame_holder[0], SAVE_TAB_FAIL_FRAME_PATH)
            result_payload = {{
                "ok": False,
                "error_code": "XINGCI_TAB_NOT_READY",
                "error": "点击星赐页签后未验证进入星赐界面，已中止槽位扫描以防误报全 0",
                "char_page_ready": True,
                "char_matched_marker": char_matched_marker,
                "xingci_tab_ready": False,
                "tab_click_source": tab_source,
                "tab_click_pos": [round(tab_pos[0], 3), round(tab_pos[1], 3)],
                "frame_size": [int(frame_dims[0]), int(frame_dims[1])],
                "saved_tab_fail_frame": bool(saved_tab_fail_frame[0]),
                "on_main": False,
                "last_ocr": [x[2] for x in last_boxes[:25]],
                "slots": [],
            }}
        else:
            slots = {slots!r}
            report = []
            for idx, sy in enumerate(slots, start=1):
                if idx > 1:
                    click_norm(0.042, sy)
                    t.sleep(1.0)
                    items = ocr_boxes()
                else:
                    if match_any_marker(last_boxes, XINGCI_BADGE_MARKERS) is None:
                        t.sleep(0.5)
                        items = ocr_boxes()
                    else:
                        items = last_boxes
                missing_badges = [x for x in items if "未赐予" in x[2]]
                grantable = [x for x in items if "可赐予" in x[2]]
                entry = {{
                    "slot": idx,
                    "missing_count": len(missing_badges),
                    "grantable_count": len(grantable),
                    "texts": [x[2] for x in items if x[0] > 0.45 and x[1] < 0.92],
                    "missing_details": [],
                }}
                for mb in missing_badges[:3]:
                    click_norm(mb[0] - 0.02, mb[1] + 0.05)
                    t.sleep(0.9)
                    info = ocr_boxes()
                    info_texts = [x[2] for x in info]
                    src_texts = []
                    src_btn = [x for x in info if "前往获取" in x[2]]
                    source_btn_source = "ocr" if src_btn else "missing"
                    if src_btn:
                        click_norm(src_btn[0][0] + 0.02, src_btn[0][1] + 0.01)
                        t.sleep(0.9)
                        src_texts = [x[2] for x in ocr_boxes()]
                        t.send_key("esc")
                        t.sleep(0.5)
                    elif SOURCE_BTN_OVERRIDE is not None:
                        source_btn_source = "local_ai_locate"
                        click_norm(SOURCE_BTN_OVERRIDE[0], SOURCE_BTN_OVERRIDE[1])
                        t.sleep(0.9)
                        src_texts = [x[2] for x in ocr_boxes()]
                        t.send_key("esc")
                        t.sleep(0.5)
                    else:
                        # 仅在弹窗仍打开时抓取当前弹窗帧供宿主机只读诊断（绝不在关页后错位盲点）
                        if SAVE_MISSING_SRC_FRAME_PATH and not saved_missing_src_frame[0]:
                            saved_missing_src_frame[0] = _save_frame_file(
                                last_frame_holder[0], SAVE_MISSING_SRC_FRAME_PATH
                            )
                    click_norm(0.973, 0.037)
                    t.sleep(0.9)
                    entry["missing_details"].append({{
                        "info": info_texts,
                        "sources": src_texts,
                        "missing_source_btn": source_btn_source == "missing",
                        "source_btn_source": source_btn_source,
                    }})
                report.append(entry)

            result_payload = {{
                "ok": True,
                "char_page_ready": True,
                "char_matched_marker": char_matched_marker,
                "xingci_tab_ready": True,
                "xingci_matched_marker": xingci_matched_marker,
                "tab_click_source": tab_source,
                "tab_click_pos": [round(tab_pos[0], 3), round(tab_pos[1], 3)],
                "frame_size": [int(frame_dims[0]), int(frame_dims[1])],
                "saved_missing_src_frame": bool(saved_missing_src_frame[0]),
                "on_main": False,
                "slots": report,
            }}
except Exception as exc:
    if type(exc).__name__ == "TaskDisabledException":
        _aborted_by_disable = True
        raise
    result_payload = {{
        "ok": False,
        "error_code": "SCAN_XINGCI_EXCEPTION",
        "error": f"星赐巡检执行异常：{{type(exc).__name__}}: {{exc}}",
        "char_page_ready": False,
        "xingci_tab_ready": False,
        "frame_size": [int(frame_dims[0]), int(frame_dims[1])],
        "on_main": False,
        "slots": [],
    }}
finally:
    if not _aborted_by_disable:
        on_main_after = ensure_back_to_main()
        if isinstance(result_payload, dict):
            result_payload["on_main"] = bool(on_main_after)

result_payload
"""
    )


def _has_missing_source_btn(parsed: dict[str, Any] | None) -> bool:
    if not isinstance(parsed, dict):
        return False
    for slot in parsed.get("slots") or []:
        if not isinstance(slot, dict):
            continue
        for detail in slot.get("missing_details") or []:
            if isinstance(detail, dict) and detail.get("missing_source_btn"):
                return True
    return False


def _try_one_shot_local_ai_locate(
    cli: Any,
    *,
    local_ai_client: LocalAiSuiteClient,
    target: str,
    roi_name: str,
    allow_auto_click: bool = True,
    min_confidence: float = MIN_LOCATE_CLICK_CONFIDENCE,
    image_path: Path | None = None,
    frame_capturer: Any = None,
    frame_size: tuple[int, int] | None = None,
) -> tuple[tuple[float, float] | None, dict[str, Any]]:
    """一次性低频 local-ai-suite locate 坐标兜底/只读诊断（严格 ROI + 置信度门禁，绝不抛异常）。"""
    if not local_ai_client.is_configured:
        return None, {
            "enabled": True,
            "target": target,
            "status": "skipped",
            "degraded": True,
            "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
            "reason": "LOCAL_AI_SUITE_URL 未配置，已跳过视觉定位兜底",
            "read_only": not allow_auto_click,
            "auto_clicked": False,
        }

    tmp_file: Path | None = None
    try:
        img_path: Path | None = None
        if image_path is not None and Path(image_path).is_file() and Path(image_path).stat().st_size > 0:
            img_path = Path(image_path)
        elif frame_capturer is not None:
            img_path = frame_capturer(cli)
        elif allow_auto_click:
            fd, raw_tmp = tempfile.mkstemp(prefix="okap_locate_", suffix=".png")
            os.close(fd)
            tmp_file = Path(raw_tmp)
            img_path = capture_single_frame_via_mcp(cli, tmp_file)

        if img_path is None or not Path(img_path).is_file():
            return None, {
                "enabled": True,
                "target": target,
                "status": "skipped",
                "degraded": True,
                "reason": "无可用目标界面截图，已跳过视觉定位（绝不对已关闭弹窗盲抓盲点）",
                "read_only": not allow_auto_click,
                "auto_clicked": False,
            }

        loc_res = local_ai_client.locate(Path(img_path), target=target)
        if not isinstance(loc_res, dict) or not loc_res.get("ok"):
            return None, local_ai_client._redact({
                "enabled": True,
                "target": target,
                "status": (loc_res.get("status", "degraded") if isinstance(loc_res, dict) else "degraded"),
                "degraded": True,
                "fallback": True,
                "upstream_exit_code": (
                    loc_res.get("upstream_exit_code", LOCAL_AI_EXIT_FALLBACK)
                    if isinstance(loc_res, dict)
                    else LOCAL_AI_EXIT_FALLBACK
                ),
                "reason": (loc_res.get("reason") if isinstance(loc_res, dict) else "locate 响应异常"),
                "read_only": not allow_auto_click,
                "auto_clicked": False,
            })

        dims = frame_size or read_png_dimensions(Path(img_path)) or (1920, 1080)
        candidates = extract_coordinate_candidates(
            loc_res.get("data"),
            frame_width=int(dims[0]),
            frame_height=int(dims[1]),
        )
        if not candidates:
            return None, local_ai_client._redact({
                "enabled": True,
                "target": target,
                "status": "no_candidate",
                "degraded": True,
                "reason": "local-ai-suite locate 未返回有效坐标候选",
                "read_only": not allow_auto_click,
                "auto_clicked": False,
            })

        top = candidates[0]
        nx, ny = float(top["normalized"][0]), float(top["normalized"][1])
        gate_ok, gate_reason = validate_locate_click_candidate(
            top,
            roi_name=roi_name,
            min_confidence=min_confidence,
        )

        if not allow_auto_click:
            return None, local_ai_client._redact({
                "enabled": True,
                "target": target,
                "status": "ok",
                "degraded": False,
                "read_only": True,
                "auto_clicked": False,
                "roi_name": roi_name,
                "roi_gate_passed": gate_ok,
                "roi_gate_reason": gate_reason,
                "suggested_normalized": [round(nx, 4), round(ny, 4)],
                "suggested_pixel": top["pixel"],
                "candidates": candidates[:3],
            })

        if not gate_ok:
            return None, local_ai_client._redact({
                "enabled": True,
                "target": target,
                "status": "rejected_by_safety_gate",
                "degraded": True,
                "auto_click_rejected": True,
                "auto_clicked": False,
                "roi_name": roi_name,
                "reason": gate_reason,
                "rejected_normalized": [round(nx, 4), round(ny, 4)],
                "rejected_pixel": top["pixel"],
                "candidates": candidates[:3],
            })

        return (nx, ny), local_ai_client._redact({
            "enabled": True,
            "target": target,
            "status": "ok",
            "degraded": False,
            "read_only": False,
            "roi_name": roi_name,
            "used_normalized": [round(nx, 4), round(ny, 4)],
            "used_pixel": top["pixel"],
            "candidates": candidates[:3],
        })
    except Exception as exc:
        return None, local_ai_client._redact({
            "enabled": True,
            "target": target,
            "status": "degraded",
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
            "reason": f"视觉定位兜底异常，已静默降级：{exc}",
            "read_only": not allow_auto_click,
            "auto_clicked": False,
        })
    finally:
        if tmp_file is not None:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass


def run_scan_xingci(
    cli: Any,
    *,
    slots_count: int = 4,
    allow_basic_training: bool = False,
    char_page_timeout_sec: float = DEFAULT_CHAR_PAGE_TIMEOUT_SEC,
    xingci_tab_timeout_sec: float = DEFAULT_XINGCI_TAB_TIMEOUT_SEC,
    timeout_sec: int = 110,
    local_ai_diag: bool = False,
    local_ai_client: LocalAiSuiteClient | None = None,
    frame_capturer: Any = None,
) -> tuple[dict[str, Any], int]:
    """执行带到达守卫的星赐巡检；可选开启 --local-ai-diag 作安全 ROI 门禁坐标兜底或弹窗只读诊断。"""
    secrets = getattr(cli, "_secrets", ())
    slots = list(SLOT_Y_POSITIONS[: max(1, min(slots_count, len(SLOT_Y_POSITIONS)))])
    active_ai_cli = local_ai_client or (LocalAiSuiteClient() if local_ai_diag else None)

    tab_fail_tmp: Path | None = None
    missing_src_tmp: Path | None = None
    if local_ai_diag:
        fd1, p1 = tempfile.mkstemp(prefix="okap_xingci_tab_", suffix=".png")
        os.close(fd1)
        tab_fail_tmp = Path(p1)
        try:
            tab_fail_tmp.unlink(missing_ok=True)
        except OSError:
            pass
        fd2, p2 = tempfile.mkstemp(prefix="okap_xingci_src_", suffix=".png")
        os.close(fd2)
        missing_src_tmp = Path(p2)
        try:
            missing_src_tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def _execute_once(
        *,
        tab_override: tuple[float, float] | None = None,
        src_override: tuple[float, float] | None = None,
        capture_diag_frames: bool = False,
    ) -> tuple[dict[str, Any], Any, dict[str, Any] | None]:
        snippet = build_scan_xingci_snippet(
            slots,
            char_page_timeout_sec=char_page_timeout_sec,
            xingci_tab_timeout_sec=xingci_tab_timeout_sec,
            xingci_tab_override=tab_override,
            source_btn_override=src_override,
            save_tab_fail_frame_path=(str(tab_fail_tmp) if (capture_diag_frames and tab_fail_tmp) else None),
            save_missing_src_frame_path=(str(missing_src_tmp) if (capture_diag_frames and missing_src_tmp) else None),
        )
        st = cli.run_code_wait(snippet, timeout_sec=timeout_sec, poll_interval=1.5)
        raw_res = st.get("result")
        return st, raw_res, parse_run_summary(raw_res)

    local_ai_info: dict[str, Any] | None = None
    try:
        st, raw_res, parsed = _execute_once(capture_diag_frames=bool(local_ai_diag))

        if local_ai_diag and active_ai_cli is not None:
            raw_fs = parsed.get("frame_size") if isinstance(parsed, dict) else None
            parsed_frame_size = (
                (int(raw_fs[0]), int(raw_fs[1]))
                if isinstance(raw_fs, (list, tuple)) and len(raw_fs) == 2
                else None
            )
            if isinstance(parsed, dict) and parsed.get("error_code") == "XINGCI_TAB_NOT_READY":
                saved_img = (
                    tab_fail_tmp
                    if (tab_fail_tmp is not None and tab_fail_tmp.is_file() and tab_fail_tmp.stat().st_size > 0)
                    else None
                )
                coords, diag_rec = _try_one_shot_local_ai_locate(
                    cli,
                    local_ai_client=active_ai_cli,
                    target="角色界面底部星赐页签按钮",
                    roi_name="xingci_tab",
                    allow_auto_click=True,
                    image_path=saved_img,
                    frame_capturer=frame_capturer,
                    frame_size=parsed_frame_size,
                )
                local_ai_info = diag_rec
                if coords is not None:
                    st, raw_res, parsed = _execute_once(tab_override=coords, capture_diag_frames=False)
                    local_ai_info["retried"] = True
            elif st.get("state") == "succeeded" and isinstance(parsed, dict) and _has_missing_source_btn(parsed):
                # 仅对弹窗打开态预先捕获的截图执行纯只读定位附注，绝不对已关闭弹窗盲点
                saved_src_img = (
                    missing_src_tmp
                    if (missing_src_tmp is not None and missing_src_tmp.is_file() and missing_src_tmp.stat().st_size > 0)
                    else None
                )
                _, diag_rec = _try_one_shot_local_ai_locate(
                    cli,
                    local_ai_client=active_ai_cli,
                    target="星赐信息弹窗中的前往获取按钮",
                    roi_name="source_btn",
                    allow_auto_click=False,
                    image_path=saved_src_img,
                    frame_capturer=frame_capturer,
                    frame_size=parsed_frame_size,
                )
                local_ai_info = diag_rec
    finally:
        for fpath in (tab_fail_tmp, missing_src_tmp):
            if fpath is not None:
                try:
                    fpath.unlink(missing_ok=True)
                except OSError:
                    pass

    mcp_succeeded = st.get("state") == "succeeded"
    parsed_is_dict = isinstance(parsed, dict)
    parsed_ok = parsed_is_dict and parsed.get("ok") is True
    ok = mcp_succeeded and parsed_ok

    parsed_sources: list[dict[str, Any]] = []
    if ok:
        if isinstance(raw_res, str):
            parsed_sources = match_stages_in_texts(
                [raw_res],
                exclude_basic_training=not allow_basic_training,
            )
        elif raw_res is not None:
            parsed_sources = match_stages_in_texts(
                _flatten_strings(raw_res),
                exclude_basic_training=not allow_basic_training,
            )

    if parsed_is_dict:
        error_code = parsed.get("error_code") if not ok else None
        if not ok and not error_code:
            error_code = "SCAN_GUARD_FAILED"
        error_msg = st.get("error") or (parsed.get("error") if not ok else None)
    else:
        error_code = None if ok else ("SCAN_RESULT_UNPARSEABLE" if mcp_succeeded else "MCP_RUN_FAILED")
        error_msg = st.get("error") or (
            None if ok else "scan-xingci 返回结果不可解析或非结构化字典，按 Fail-Closed 判定失败"
        )

    output: dict[str, Any] = {
        "ok": ok,
        "mcp_state": st.get("state"),
        "error_code": error_code,
        "error": error_msg,
        "char_page_ready": parsed.get("char_page_ready") if parsed_is_dict else None,
        "xingci_tab_ready": parsed.get("xingci_tab_ready") if parsed_is_dict else None,
        "on_main": parsed.get("on_main") if parsed_is_dict else None,
        "recommended_stages": parsed_sources,
        "raw_result": raw_res,
    }
    if local_ai_info is not None:
        output["local_ai_diag"] = local_ai_info
    extra_secrets = tuple(secrets) + (active_ai_cli._secrets if active_ai_cli is not None else ())
    return redact_secrets(_redact_pii_recursive(output), extra_secrets, redact_ips=bool(local_ai_diag)), (0 if ok else 1)


def cmd_scan_xingci(args: argparse.Namespace) -> int:
    conn_dir = resolve_mcp_conn_dir(
        resolve_ok_ap_dir(args.ok_ap_dir) if args.ok_ap_dir or os.environ.get("OK_AP_DIR") else None,
        args.mcp_conn_dir,
    )
    cli = McpClient(conn_dir)
    ai_cli = (
        LocalAiSuiteClient(cli_path=resolve_local_ai_suite_cli(args.local_ai_cli))
        if args.local_ai_diag
        else None
    )
    output, exit_code = run_scan_xingci(
        cli,
        slots_count=args.slots,
        allow_basic_training=bool(args.allow_basic_training),
        char_page_timeout_sec=args.char_page_timeout,
        xingci_tab_timeout_sec=args.xingci_tab_timeout,
        local_ai_diag=bool(args.local_ai_diag),
        local_ai_client=ai_cli,
    )
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return exit_code


def _parse_kv_choices(items: Iterable[str] | None) -> dict[str, str]:
    choices: dict[str, str] = {}
    for raw in items or []:
        if "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        k, v = k.strip(), v.strip()
        if k and v:
            choices[k] = v
    return choices


def run_locate(
    *,
    target: str,
    screenshot: Path | None = None,
    conf: float = 0.05,
    skip_parse: bool = False,
    decide_choices: dict[str, str] | None = None,
    local_ai_client: LocalAiSuiteClient | None = None,
    mcp_client_factory: Any = None,
    game_running_checker: Any = None,
    frame_capturer: Any = None,
) -> tuple[dict[str, Any], int]:
    """只读视觉定位与控件解析（支持本地截图或从 ok-ap MCP 单帧抓图，全程脱敏不回显 Token/IP）。"""
    ai_cli = local_ai_client or LocalAiSuiteClient()
    if not ai_cli.is_configured:
        out = ai_cli._redact({
            "ok": False,
            "status": "skipped",
            "skipped": True,
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
            "target": target,
            "controls": [],
            "candidates": [],
            "reason": "LOCAL_AI_SUITE_URL 未配置，已优雅跳过本地视觉定位",
            "read_only": True,
        })
        return out, LOCAL_AI_EXIT_UNCONFIGURED

    tmp_file: Path | None = None
    image_source = "screenshot"
    try:
        if screenshot is not None:
            img_path = Path(screenshot)
            if not img_path.is_file():
                out = ai_cli._redact({
                    "ok": False,
                    "status": "error",
                    "error_code": "SCREENSHOT_NOT_FOUND",
                    "error": f"截图文件不存在：{img_path}",
                    "target": target,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                })
                return out, LOCAL_AI_EXIT_UNCONFIGURED
        else:
            image_source = "mcp_single_frame"
            check_game = game_running_checker or _is_game_running
            if not check_game():
                out = ai_cli._redact({
                    "ok": False,
                    "status": "skipped",
                    "error_code": "GAME_NOT_RUNNING",
                    "error": "未传 --screenshot 且游戏未运行；为防止 ok-ap prepare() 误拉起游戏，已拒绝抓帧",
                    "target": target,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                })
                return out, LOCAL_AI_EXIT_UNCONFIGURED
            mcp_cli = None
            if mcp_client_factory is not None:
                try:
                    mcp_cli = mcp_client_factory()
                except Exception as exc:
                    return ai_cli._redact({
                        "ok": False,
                        "status": "degraded",
                        "degraded": True,
                        "fallback": True,
                        "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
                        "reason": f"初始化 ok-ap MCP 客户端失败，已优雅降级：{exc}",
                        "target": target,
                        "image_source": image_source,
                        "controls": [],
                        "candidates": [],
                        "read_only": True,
                    }), LOCAL_AI_EXIT_FALLBACK
            if mcp_cli is None:
                return ai_cli._redact({
                    "ok": False,
                    "status": "degraded",
                    "degraded": True,
                    "fallback": True,
                    "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
                    "reason": "未提供 MCP 客户端且未指定 --screenshot，已优雅降级",
                    "target": target,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                }), LOCAL_AI_EXIT_FALLBACK
            try:
                if frame_capturer is not None:
                    captured = frame_capturer(mcp_cli)
                else:
                    fd, raw_tmp = tempfile.mkstemp(prefix="okap_locate_cmd_", suffix=".png")
                    os.close(fd)
                    tmp_file = Path(raw_tmp)
                    captured = capture_single_frame_via_mcp(mcp_cli, tmp_file)
            except Exception as exc:
                return ai_cli._redact({
                    "ok": False,
                    "status": "degraded",
                    "degraded": True,
                    "fallback": True,
                    "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
                    "reason": f"从 ok-ap MCP 抓取单帧异常，已优雅降级：{exc}",
                    "target": target,
                    "image_source": image_source,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                }), LOCAL_AI_EXIT_FALLBACK
            if captured is None or not Path(captured).is_file():
                return ai_cli._redact({
                    "ok": False,
                    "status": "degraded",
                    "degraded": True,
                    "fallback": True,
                    "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
                    "reason": "从 ok-ap MCP 抓取单帧截图失败，已优雅降级",
                    "target": target,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                }), LOCAL_AI_EXIT_FALLBACK
            img_path = Path(captured)

        parse_res: dict[str, Any] | None = None
        controls: list[Any] = []
        if not skip_parse:
            parse_res = ai_cli.parse(img_path, conf=conf, caption=False)
            if isinstance(parse_res, dict) and parse_res.get("ok"):
                raw_pdata = parse_res.get("data")
                pdata = raw_pdata if isinstance(raw_pdata, dict) else {}
                raw_els = (
                    pdata.get("elements")
                    or pdata.get("controls")
                    or pdata.get("items")
                    or pdata.get("parsed_content_list")
                    or []
                )
                if isinstance(raw_els, list):
                    controls = raw_els
            elif isinstance(parse_res, dict) and parse_res.get("upstream_exit_code") in (
                LOCAL_AI_EXIT_UNCONFIGURED,
                LOCAL_AI_EXIT_FALLBACK,
            ):
                rc = int(parse_res["upstream_exit_code"])
                out = ai_cli._redact({
                    "ok": False,
                    "status": parse_res.get("status", "degraded"),
                    "skipped": bool(parse_res.get("skipped")),
                    "degraded": True,
                    "fallback": True,
                    "upstream_exit_code": rc,
                    "reason": parse_res.get("reason"),
                    "target": target,
                    "image_source": image_source,
                    "controls": [],
                    "candidates": [],
                    "read_only": True,
                })
                return out, rc

        loc_res = ai_cli.locate(img_path, target=target)
        if not isinstance(loc_res, dict) or not loc_res.get("ok"):
            rc = int((loc_res.get("upstream_exit_code") if isinstance(loc_res, dict) else None) or LOCAL_AI_EXIT_FALLBACK)
            out = ai_cli._redact({
                "ok": False,
                "status": (loc_res.get("status", "degraded") if isinstance(loc_res, dict) else "degraded"),
                "skipped": bool(loc_res.get("skipped")) if isinstance(loc_res, dict) else False,
                "degraded": True,
                "fallback": True,
                "upstream_exit_code": rc,
                "reason": (loc_res.get("reason") if isinstance(loc_res, dict) else "locate 响应异常"),
                "target": target,
                "image_source": image_source,
                "controls": controls,
                "candidates": [],
                "read_only": True,
            })
            return out, rc

        dims = read_png_dimensions(img_path) or (1920, 1080)
        candidates = extract_coordinate_candidates(
            loc_res.get("data"),
            frame_width=dims[0],
            frame_height=dims[1],
        )
        decide_out: dict[str, Any] | None = None
        if decide_choices:
            state_str = (
                f"定位目标：{target}\n"
                f"坐标候选：{json.dumps(candidates[:5], ensure_ascii=False)}\n"
                f"控件摘要：{json.dumps(controls[:15], ensure_ascii=False)[:1200]}"
            )
            dec_res = ai_cli.decide(state=state_str, choices=decide_choices, question_name="locate_decision")
            decide_out = (
                dec_res.get("data")
                if (isinstance(dec_res, dict) and dec_res.get("ok"))
                else {
                    "degraded": True,
                    "upstream_exit_code": (
                        dec_res.get("upstream_exit_code", LOCAL_AI_EXIT_FALLBACK)
                        if isinstance(dec_res, dict)
                        else LOCAL_AI_EXIT_FALLBACK
                    ),
                    "reason": (dec_res.get("reason") if isinstance(dec_res, dict) else "decide 响应异常"),
                }
            )

        out = ai_cli._redact({
            "ok": True,
            "status": "ok",
            "skipped": False,
            "degraded": False,
            "fallback": False,
            "upstream_exit_code": LOCAL_AI_EXIT_OK,
            "target": target,
            "image_source": image_source,
            "controls_count": len(controls),
            "controls": controls,
            "candidates": candidates,
            "locate": loc_res.get("data"),
            "decide": decide_out,
            "read_only": True,
        })
        return out, LOCAL_AI_EXIT_OK
    except Exception as exc:
        return ai_cli._redact({
            "ok": False,
            "status": "degraded",
            "skipped": False,
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
            "reason": f"只读视觉定位发生未预期异常，已优雅降级：{exc}",
            "target": target,
            "image_source": image_source,
            "controls": [],
            "candidates": [],
            "read_only": True,
        }), LOCAL_AI_EXIT_FALLBACK
    finally:
        if tmp_file is not None:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass


def cmd_locate(args: argparse.Namespace) -> int:
    ai_cli = LocalAiSuiteClient(cli_path=resolve_local_ai_suite_cli(args.local_ai_cli))

    def _mcp_factory() -> McpClient:
        ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
        conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
        return McpClient(conn_dir)

    out, code = run_locate(
        target=args.target,
        screenshot=Path(args.screenshot) if args.screenshot else None,
        conf=args.conf,
        skip_parse=bool(args.skip_parse),
        decide_choices=_parse_kv_choices(args.decide_choice),
        local_ai_client=ai_cli,
        mcp_client_factory=_mcp_factory,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


def cmd_configure(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir)
    cfg_path = resolve_working_dir(ok_ap_dir) / "configs" / "CommissionDailyTask.json"
    backup_root = Path(args.backup_dir or os.environ.get("OK_AP_BACKUP_DIR") or "backup")
    in_game_auto = None
    if args.in_game_auto is not None:
        in_game_auto = args.in_game_auto.lower() in ("1", "true", "yes", "on")

    res = configure_commission_file(
        cfg_path,
        stage=args.stage,
        in_game_auto=in_game_auto,
        backup_dir=backup_root,
        exclude_basic_training=not args.allow_basic_training,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def build_daily_run_snippet(
    *,
    homestead: bool,
    commission: bool,
    claim: bool,
    mill: bool = False,
    orders: bool = False,
    include_normal_orders: bool = False,
    max_orders: int = DEFAULT_MAX_ORDERS,
    seed_shop: bool = False,
    audit_weekly: bool = False,
    stage_override: str | None = None,
    in_game_auto: bool | None = None,
    ensure_main_timeout_sec: float = DEFAULT_ENSURE_MAIN_TIMEOUT_SEC,
    commission_fade_grace_sec: float = DEFAULT_COMMISSION_FADE_GRACE_SEC,
    commission_fade_poll_sec: float = DEFAULT_COMMISSION_FADE_POLL_SEC,
) -> str:
    """构造日常主流程 MCP 代码片段（前台置前 + ensure_main -> 家园 -> 磨坊 -> 现成订单 -> 种子店 -> 委托 -> 收菜 -> 周常审计）。"""
    bounded_max_orders = max(0, int(max_orders))
    seed_shop_only = bool(
        seed_shop and not (homestead or mill or orders or commission or claim or audit_weekly)
    )
    return (
        """
import time
from src.tasks.onetime.daily_task import DailyTask
from src.tasks.onetime.home_daily_task import HomeDailyTask
from src.tasks.onetime.commission_daily_task import CommissionDailyTask, COMMISSION_COSTS
from src.tasks.onetime.claim_daily_task import ClaimDailyTask
import src.data.page as page_mod
from src.data.page import page_main, page_home, page_menu, page_commission
"""
        + _FOREGROUND_HELPER_SNIPPET
        + _ENSURE_MAIN_HELPER_SNIPPET
        + _WEEKLY_AUDIT_HELPER_SNIPPET
        + f"""
def _mem_cfg_set(cfg, key, val):
    if isinstance(cfg, dict):
        dict.__setitem__(cfg, key, val)
    else:
        cfg[key] = val

def _mem_cfg_pop(cfg, key):
    if isinstance(cfg, dict):
        dict.pop(cfg, key, None)
    elif hasattr(cfg, "pop"):
        cfg.pop(key, None)

d = self.get_task_by_class(DailyTask)
h = self.get_task_by_class(HomeDailyTask)
c = self.get_task_by_class(CommissionDailyTask)
cl = self.get_task_by_class(ClaimDailyTask)

stage_override = {stage_override!r}
in_game_auto = {in_game_auto!r}
ENSURE_MAIN_TIMEOUT = {float(ensure_main_timeout_sec)!r}
ENSURE_MAIN_RETRY_TIMEOUT = {float(DEFAULT_ENSURE_MAIN_RETRY_TIMEOUT_SEC)!r}
COMMISSION_FADE_GRACE = {float(commission_fade_grace_sec)!r}
COMMISSION_FADE_POLL = {float(commission_fade_poll_sec)!r}
MAX_ORDERS = {bounded_max_orders!r}
INCLUDE_NORMAL_ORDERS = {bool(include_normal_orders)!r}
MAX_ORDER_ROUNDS = {int(MAX_ORDER_SCAN_ROUNDS)!r}
SEED_SHOP_ONLY = {seed_shop_only!r}

summary = {{
    "ensure_main": "pending",
    "ensure_main_attempts": 0,
    "homestead": "skipped",
    "mill": "skipped",
    "mill_started": 0,
    "orders": "skipped",
    "orders_delivered": [],
    "orders_delivered_count": 0,
    "orders_rounds": 0,
    "seed_shop": "skipped",
    "seed_shop_requested": [],
    "commission": "skipped",
    "commission_fade_retried": False,
    "claim": "skipped",
    "big_month_card": "skipped",
    "audit_weekly": "skipped",
    "weekly_audit": None,
    "stage": stage_override or c.commission_name,
    "homestead_leveled_up": False,
    "warnings": [],
}}

def clear_popups_to_known():
    for _ in range(10):
        if d.ui_page_appear(page_main) or d.ui_page_appear(page_home) or d.ui_page_appear(page_menu) or d.ui_page_appear(page_commission):
            return True
        f = d.next_frame()
        txts = "".join(b.name for b in d.ocr(frame=f))
        if "家园等级提升" in txts:
            summary["homestead_leveled_up"] = True
        d.click(d.safe_box)
        d.sleep(1.0)
    return False

# 单独 --seed-shop 快速跳过路径：0 勾选种子时不置前、不进 ensure_main、零点击零消费
_skip_all_steps = False
if SEED_SHOP_ONLY:
    try:
        from src.tasks.onetime.seed_shop_task import SeedShopTask as _EarlySeedShopTask
        _early_ss = self.get_task_by_class(_EarlySeedShopTask)
        if _early_ss is not None:
            _early_req = list(_early_ss._requested() or [])
            summary["seed_shop_requested"] = _early_req
            if not _early_req:
                summary["ensure_main"] = "skipped"
                summary["seed_shop"] = "skipped_no_seeds_configured"
                _skip_all_steps = True
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            raise

if not _skip_all_steps:
    c_cfg = c.config
    _c_had_stage = "选择委托" in c_cfg
    _c_orig_stage = c_cfg.get("选择委托")
    _c_had_auto = "使用游戏内自动战斗" in c_cfg
    _c_orig_auto = c_cfg.get("使用游戏内自动战斗")
    try:
        if stage_override:
            _mem_cfg_set(c_cfg, "选择委托", stage_override)
        if in_game_auto is not None:
            _mem_cfg_set(c_cfg, "使用游戏内自动战斗", in_game_auto)
        summary["stage"] = c.commission_name

        _ensure_game_foreground(d)
        d.sleep(0.4)

        # 1. 冷启动自动登录与 WGC 回退容错：在 clear_popups_to_known 之前先 ensure_main(time_out=150)
        em_res = _ensure_main_with_wgc_fallback(
            d,
            timeout_sec=ENSURE_MAIN_TIMEOUT,
            retry_timeout_sec=ENSURE_MAIN_RETRY_TIMEOUT,
        )
        summary["ensure_main"] = "ok" if not em_res.get("recovered") else f"recovered:{{em_res.get('via')}}"
        summary["ensure_main_attempts"] = int(em_res.get("attempts", 1))

        # 2. 家园每日（带升级弹窗自愈）
        homestead_ran = False
        if {bool(homestead)!r}:
            _ensure_game_foreground(h)
            clear_popups_to_known()
            try:
                h.run_home_daily()
                summary["homestead"] = "ok"
                homestead_ran = True
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                # 收获/家园升级弹窗延迟弹出时清空弹窗并二次确认
                clear_popups_to_known()
                if d.ui_page_appear(page_home) or d.ui_page_appear(page_menu):
                    d.ui_ensure(page_main)
                    summary["homestead"] = f"recovered_after_popup: {{type(exc).__name__}}"
                    homestead_ran = True
                else:
                    raise

        # 3. 磨坊单轮排产（旧版 HomeMillTask 内存覆写 循环执行=False 零落盘；v0.11.3+ 已由新版家园终端 src.home 替代时安全跳过且不改排产）
        if {bool(mill)!r}:
            try:
                try:
                    from src.tasks.onetime.home_mill_task import HomeMillTask
                except ImportError:
                    HomeMillTask = None
                if HomeMillTask is None:
                    summary["mill"] = "skipped: replaced_by_upstream_home_terminal"
                    summary["mill_started"] = 0
                else:
                    hm = self.get_task_by_class(HomeMillTask)
                    if hm is None:
                        summary["mill"] = "failed: HomeMillTask unavailable"
                    else:
                        _ensure_game_foreground(hm)
                        hm_cfg = hm.config
                        had_loop = "循环执行" in hm_cfg
                        orig_loop = hm_cfg.get("循环执行")
                        had_claim = "先执行家园每日收菜" in hm_cfg
                        orig_claim = hm_cfg.get("先执行家园每日收菜")
                        _mem_cfg_set(hm_cfg, "循环执行", False)
                        if homestead_ran or {bool(homestead)!r}:
                            _mem_cfg_set(hm_cfg, "先执行家园每日收菜", False)
                        _mill_disabled = False
                        try:
                            hm.run()
                            summary["mill"] = "ok"
                            summary["mill_started"] = int(getattr(hm, "total_started", 0) or 0)
                        except Exception as exc:
                            if type(exc).__name__ == "TaskDisabledException":
                                _mill_disabled = True
                            raise
                        finally:
                            if had_loop:
                                _mem_cfg_set(hm_cfg, "循环执行", orig_loop)
                            else:
                                _mem_cfg_pop(hm_cfg, "循环执行")
                            if had_claim:
                                _mem_cfg_set(hm_cfg, "先执行家园每日收菜", orig_claim)
                            else:
                                _mem_cfg_pop(hm_cfg, "先执行家园每日收菜")
                            if not _mill_disabled:
                                try:
                                    _ensure_game_foreground(d)
                                    d.ui_ensure(page_main)
                                except Exception as exc:
                                    if type(exc).__name__ == "TaskDisabledException":
                                        raise
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                summary["mill"] = f"failed: {{type(exc).__name__}}: {{str(exc)[:120]}}"
                try:
                    d.ui_ensure(page_main)
                except Exception as back_exc:
                    if type(back_exc).__name__ == "TaskDisabledException":
                        raise

        # 4. 现成家园订单（优先适配 v0.11.3+ OrderBoard，回退旧版 HomeOrderTask._board/_scan_board/_submit；
        #    仅提交库存已满的现成订单，默认排除 normal/tier=1，绝不触发新生产或等待，finally 持久化已交订单）
        if {bool(orders)!r}:
            try:
                from src.tasks.onetime.home_order_task import HomeOrderTask
                ho = self.get_task_by_class(HomeOrderTask)
                if ho is None:
                    summary["orders"] = "failed: HomeOrderTask unavailable"
                else:
                    delivered_orders = []
                    delivered_count = 0
                    rounds_scanned = 0
                    _orders_disabled = False
                    _tier_names = {{1: "normal", 2: "intermediate", 3: "advanced"}}
                    try:
                        if MAX_ORDERS > 0:
                            try:
                                from src.home.orders.board import OrderBoard as _OrderBoard
                            except ImportError:
                                _OrderBoard = None

                            if _OrderBoard is not None:
                                _board = _OrderBoard(ho)
                                _page_home_order = getattr(page_mod, "page_home_order", None)
                                _has_row_api = (
                                    _page_home_order is not None
                                    and callable(getattr(_board, "_read_count", None))
                                    and callable(getattr(_board, "_row", None))
                                    and callable(getattr(_board, "_submit", None))
                                )
                                if _has_row_api:
                                    for _round_idx in range(MAX_ORDER_ROUNDS):
                                        if delivered_count >= MAX_ORDERS:
                                            break
                                        _ensure_game_foreground(ho)
                                        if not ho.ui_ensure(_page_home_order):
                                            raise RuntimeError("Could not open the order board")
                                        _initial = _remaining = int(_board._read_count())
                                        rounds_scanned += 1
                                        if _initial <= 0:
                                            break
                                        round_submitted = 0
                                        _need_rescan = False
                                        _previous_y = None
                                        for _offset in range(0, _initial, 4):
                                            if delivered_count >= MAX_ORDERS:
                                                break
                                            _ensure_game_foreground(ho)
                                            try:
                                                _row_res = _board._row(
                                                    _offset // 4,
                                                    min(4, _initial - _offset),
                                                    _previous_y,
                                                )
                                            except Exception as _row_exc:
                                                if type(_row_exc).__name__ == "TaskDisabledException":
                                                    _orders_disabled = True
                                                    raise
                                                if type(_row_exc).__name__ in ("HomeReadError", "OrderReadError") and round_submitted > 0:
                                                    _need_rescan = True
                                                    break
                                                raise
                                            _cards = list(_row_res[1] if isinstance(_row_res, tuple) and len(_row_res) >= 2 else (_row_res or []))
                                            if not _cards:
                                                break
                                            _previous_y = getattr(_cards[0], "y", None)
                                            for card in _cards:
                                                if delivered_count >= MAX_ORDERS:
                                                    break
                                                if not bool(getattr(card, "ready", False)):
                                                    continue
                                                _raw_tier = getattr(card, "tier", "")
                                                if not INCLUDE_NORMAL_ORDERS and (_raw_tier == 1 or str(_raw_tier) == "normal"):
                                                    continue
                                                _ensure_game_foreground(ho)
                                                try:
                                                    _sub_res = _board._submit(card, _remaining, None)
                                                except Exception as sub_exc:
                                                    if type(sub_exc).__name__ == "TaskDisabledException":
                                                        _orders_disabled = True
                                                        raise
                                                    if type(sub_exc).__name__ in ("HomeReadError", "OrderReadError") and round_submitted > 0:
                                                        _need_rescan = True
                                                        break
                                                    raise
                                                _delivered = bool(_sub_res[0]) if isinstance(_sub_res, tuple) else bool(_sub_res)
                                                if _delivered:
                                                    _remaining = max(0, _remaining - 1)
                                                    delivered_count += 1
                                                    round_submitted += 1
                                                    _tier_str = _tier_names.get(_raw_tier, str(_raw_tier))
                                                    _title_raw = getattr(card, "title", "")
                                                    if not _title_raw:
                                                        _title_raw = f"tier{{_raw_tier}}" if _raw_tier != "" else "order"
                                                    order_item = {{
                                                        "title": str(_title_raw)[:16],
                                                        "tier": _tier_str,
                                                        "total": int(getattr(card, "total", 0) or 0),
                                                    }}
                                                    if len(repr(delivered_orders)) + len(repr(order_item)) <= 280:
                                                        delivered_orders.append(order_item)
                                            if _need_rescan:
                                                break
                                        if _need_rescan and delivered_count < MAX_ORDERS and (_round_idx + 1) < MAX_ORDER_ROUNDS:
                                            try:
                                                _ensure_game_foreground(ho)
                                                ho.ui_ensure(page_home)
                                            except Exception as _reopen_exc:
                                                if type(_reopen_exc).__name__ == "TaskDisabledException":
                                                    _orders_disabled = True
                                                    raise
                                            continue
                                        break
                                elif callable(getattr(_board, "scan", None)):
                                    _ensure_game_foreground(ho)
                                    rounds_scanned = 1
                                    _cb_submitted = [0]
                                    def _on_board_submit(_n):
                                        _cb_submitted[0] = max(_cb_submitted[0], int(_n or 0))
                                    try:
                                        _scan_res = _board.scan(
                                            ordinary=INCLUDE_NORMAL_ORDERS,
                                            on_submit=_on_board_submit,
                                        )
                                        delivered_count = max(
                                            _cb_submitted[0],
                                            int(getattr(_scan_res, "submitted", 0) or 0),
                                        )
                                    finally:
                                        delivered_count = max(delivered_count, _cb_submitted[0])
                                else:
                                    raise RuntimeError("OrderBoard API unavailable")
                            elif (
                                callable(getattr(ho, "_board", None))
                                and callable(getattr(ho, "_scan_board", None))
                                and callable(getattr(ho, "_submit", None))
                            ):
                                for _round_idx in range(MAX_ORDER_ROUNDS):
                                    if delivered_count >= MAX_ORDERS:
                                        break
                                    _ensure_game_foreground(ho)
                                    ho._board()
                                    cards = ho._scan_board() or []
                                    rounds_scanned += 1
                                    ready_cards = [
                                        card for card in cards
                                        if bool(getattr(card, "ready", False))
                                        and (
                                            INCLUDE_NORMAL_ORDERS
                                            or (getattr(card, "tier", "") != "normal" and getattr(card, "tier", "") != 1)
                                        )
                                    ]
                                    if not ready_cards:
                                        break
                                    round_submitted = 0
                                    for card in ready_cards:
                                        if delivered_count >= MAX_ORDERS:
                                            break
                                        _ensure_game_foreground(ho)
                                        try:
                                            if ho._submit(card):
                                                delivered_count += 1
                                                _raw_tier = getattr(card, "tier", "")
                                                order_item = {{
                                                    "title": str(getattr(card, "title", ""))[:16],
                                                    "tier": _tier_names.get(_raw_tier, str(_raw_tier)),
                                                    "total": int(getattr(card, "total", 0) or 0),
                                                }}
                                                if len(repr(delivered_orders)) + len(repr(order_item)) <= 280:
                                                    delivered_orders.append(order_item)
                                                round_submitted += 1
                                        except Exception as sub_exc:
                                            if type(sub_exc).__name__ == "TaskDisabledException":
                                                _orders_disabled = True
                                                raise
                                            if type(sub_exc).__name__ == "OrderReadError" and round_submitted > 0:
                                                break
                                            raise
                                    if round_submitted == 0:
                                        break
                            else:
                                raise RuntimeError("HomeOrderTask board API unavailable")
                        summary["orders"] = "ok"
                    except Exception as exc:
                        if type(exc).__name__ == "TaskDisabledException":
                            _orders_disabled = True
                        raise
                    finally:
                        summary["orders_delivered"] = delivered_orders
                        summary["orders_delivered_count"] = delivered_count
                        summary["orders_rounds"] = rounds_scanned
                        if not _orders_disabled:
                            try:
                                _ensure_game_foreground(d)
                                d.ui_ensure(page_main)
                            except Exception as exc:
                                if type(exc).__name__ == "TaskDisabledException":
                                    raise
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                summary["orders"] = f"failed: {{type(exc).__name__}}: {{str(exc)[:120]}}"
                try:
                    d.ui_ensure(page_main)
                except Exception as back_exc:
                    if type(back_exc).__name__ == "TaskDisabledException":
                        raise

        # 5. 已配置种子购买（0 勾选零点击零消费直接跳过）
        if {bool(seed_shop)!r}:
            try:
                from src.tasks.onetime.seed_shop_task import SeedShopTask
                ss = self.get_task_by_class(SeedShopTask)
                if ss is None:
                    summary["seed_shop"] = "failed: SeedShopTask unavailable"
                else:
                    requested_seeds = list(ss._requested() or [])
                    summary["seed_shop_requested"] = requested_seeds
                    if not requested_seeds:
                        summary["seed_shop"] = "skipped_no_seeds_configured"
                    else:
                        _seed_disabled = False
                        try:
                            _ensure_game_foreground(ss)
                            ss.run()
                            summary["seed_shop"] = "ok"
                        except Exception as exc:
                            if type(exc).__name__ == "TaskDisabledException":
                                _seed_disabled = True
                            raise
                        finally:
                            if not _seed_disabled:
                                try:
                                    _ensure_game_foreground(d)
                                    d.ui_ensure(page_main)
                                except Exception as exc:
                                    if type(exc).__name__ == "TaskDisabledException":
                                        raise
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                summary["seed_shop"] = f"failed: {{type(exc).__name__}}: {{str(exc)[:120]}}"
                try:
                    d.ui_ensure(page_main)
                except Exception as back_exc:
                    if type(back_exc).__name__ == "TaskDisabledException":
                        raise

        # 6. 委托每日（ensure_main 之后检测副本残局 + F4 -> page_commission 5s PageNotFoundError 淡入宽限与确定性续跑）
        if {bool(commission)!r}:
            _ensure_game_foreground(c)
            try:
                f0 = c.next_frame()
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                f0 = None
            if f0 is not None:
                in_combat = c._game_auto_combat_enabled(f0)
                if in_combat is not None:
                    try:
                        _comm_type = c.commission_type
                    except KeyError:
                        _comm_type = None
                    cost = COMMISSION_COSTS.get(_comm_type)
                    if cost is not None:
                        c._finish_commission(bool(in_combat), cost)
                    else:
                        _log_fn = getattr(c, "log_warning", None) or getattr(c, "log_info", None)
                        if callable(_log_fn):
                            _log_fn(
                                f"Skip combat resume before c.run(): commission_type={{_comm_type!r}} not in COMMISSION_COSTS (dynamic cost, e.g. event 20/30)"
                            )
                        summary["commission_resume_skipped"] = f"unknown_cost:{{_comm_type}}"
            comm_watch_pages = [page_commission, page_main]
            for _pname in ("page_commission_daily_material", "page_commission_daily_boss", "page_commission_daily_equipment"):
                _pobj = getattr(page_mod, _pname, None)
                if _pobj is not None:
                    comm_watch_pages.append(_pobj)
            for attempt in range(2):
                try:
                    c.run()
                    summary["commission"] = "ok"
                    break
                except Exception as exc:
                    if type(exc).__name__ == "TaskDisabledException":
                        raise
                    if attempt == 0 and _is_page_not_found_exc(exc):
                        if _wait_page_fade_grace(
                            c,
                            tuple(comm_watch_pages),
                            max_wait=COMMISSION_FADE_GRACE,
                            poll_interval=COMMISSION_FADE_POLL,
                        ):
                            summary["commission_fade_retried"] = True
                            _ensure_game_foreground(c)
                            continue
                    if (
                        attempt == 0
                        and type(exc).__name__ not in ("CombatTeamError", "TaskDisabledException")
                        and (c.ui_page_appear(page_commission) or c.ui_page_appear(page_main))
                    ):
                        c.sleep(1.5)
                        _ensure_game_foreground(c)
                        continue
                    raise

        # 7. 每日收菜（大月卡超时由宿主层有界自愈处理，绝不重跑前置家园/委托）
        if {bool(claim)!r}:
            _ensure_game_foreground(cl)
            try:
                cl.run()
                summary["claim"] = "ok"
                summary["big_month_card"] = "ok"
            except Exception as exc:
                if type(exc).__name__ == "TaskDisabledException":
                    raise
                raw_err = f"{{type(exc).__name__}}: {{exc}}"
                err_msg = f"{{type(exc).__name__}}: {{str(exc)[:100]}}"
                summary["claim"] = f"failed: {{err_msg}}"
                if "page_big_month_card" in raw_err.lower() or "big_month_card" in raw_err.lower() or "大月卡" in raw_err:
                    summary["big_month_card"] = "timeout: page_big_month_card"
                try:
                    cl.ui_ensure(page_main)
                except Exception as back_exc:
                    if type(back_exc).__name__ == "TaskDisabledException":
                        raise

        # 8. 只读周常审计（远端精简解析，不回传全屏原始 OCR，确保 repr(summary) < 1500 防 2000 截断）
        if {bool(audit_weekly)!r}:
            page_active_obj = getattr(page_mod, "page_active", None)
            if page_active_obj is None:
                summary["audit_weekly"] = "failed: page_active unavailable"
            else:
                wa_res = _run_readonly_weekly_audit(
                    d,
                    page_active_obj,
                    page_commission,
                    page_main,
                    fade_grace=COMMISSION_FADE_GRACE,
                    fade_poll=COMMISSION_FADE_POLL,
                )
                summary["weekly_audit"] = wa_res
                summary["audit_weekly"] = "ok" if not wa_res.get("error") else f"failed: {{wa_res.get('error')}}"
    finally:
        if stage_override:
            if _c_had_stage:
                _mem_cfg_set(c_cfg, "选择委托", _c_orig_stage)
            else:
                _mem_cfg_pop(c_cfg, "选择委托")
        if in_game_auto is not None:
            if _c_had_auto:
                _mem_cfg_set(c_cfg, "使用游戏内自动战斗", _c_orig_auto)
            else:
                _mem_cfg_pop(c_cfg, "使用游戏内自动战斗")

# 硬兜底不变量：确保任意满载+超时组合均满足 len(repr(summary)) < 1800，防 mcp_runner[:2000] 截断
while len(repr(summary)) > 1750:
    _wa_obj = summary.get("weekly_audit")
    if isinstance(_wa_obj, dict) and isinstance(_wa_obj.get("weekly_tasks"), list) and _wa_obj["weekly_tasks"]:
        _wa_obj["weekly_tasks"].pop()
        _wa_obj["weekly_tasks_truncated"] = True
        continue
    if isinstance(summary.get("orders_delivered"), list) and summary["orders_delivered"]:
        summary["orders_delivered"].pop()
        summary["orders_delivered_truncated"] = True
        continue
    if isinstance(summary.get("seed_shop_requested"), list) and len(summary["seed_shop_requested"]) > 3:
        summary["seed_shop_requested"].pop()
        summary["seed_shop_truncated"] = True
        continue
    _claim_val = summary.get("claim")
    if isinstance(_claim_val, str) and len(_claim_val) > 64:
        summary["claim"] = _claim_val[:64]
        continue
    break

summary
"""
    )


def build_weekly_audit_snippet(
    *,
    ensure_main_timeout_sec: float = DEFAULT_ENSURE_MAIN_TIMEOUT_SEC,
    commission_fade_grace_sec: float = DEFAULT_COMMISSION_FADE_GRACE_SEC,
    commission_fade_poll_sec: float = DEFAULT_COMMISSION_FADE_POLL_SEC,
) -> str:
    """构造独立只读周常审计 MCP 代码片段（巡检 page_active 与 page_commission 往厄残影并回 page_main）。"""
    return (
        """
import time
from src.tasks.onetime.daily_task import DailyTask
from src.data.page import page_active, page_commission, page_main
"""
        + _FOREGROUND_HELPER_SNIPPET
        + _ENSURE_MAIN_HELPER_SNIPPET
        + _WEEKLY_AUDIT_HELPER_SNIPPET
        + f"""
d = self.get_task_by_class(DailyTask)
_ensure_main_with_wgc_fallback(
    d,
    timeout_sec={float(ensure_main_timeout_sec)!r},
    retry_timeout_sec={float(DEFAULT_ENSURE_MAIN_RETRY_TIMEOUT_SEC)!r},
)
_run_readonly_weekly_audit(
    d,
    page_active,
    page_commission,
    page_main,
    fade_grace={float(commission_fade_grace_sec)!r},
    fade_poll={float(commission_fade_poll_sec)!r},
)
"""
    )


def build_big_month_card_recovery_snippet() -> str:
    """构造大月卡超时后的有界自愈 MCP 代码片段。

    严格只执行：前台置前 -> 清弹窗 / Esc 回 page_main -> 核验主界面就绪 -> 单独补领大月卡，
    严禁导入或重复运行 HomeDailyTask 与 CommissionDailyTask。
    """
    return (
        """
from src.tasks.onetime.daily_task import DailyTask
from src.tasks.onetime.claim_daily_task import ClaimDailyTask
import src.data.page as page_mod
from src.data.page import page_main
"""
        + _FOREGROUND_HELPER_SNIPPET
        + """
d = self.get_task_by_class(DailyTask)
cl = self.get_task_by_class(ClaimDailyTask)

_ensure_game_foreground(d)
d.sleep(0.4)

# 1. 清弹窗 + Esc 返回 page_main
for _ in range(6):
    if d.ui_page_appear(page_main):
        break
    d.click(d.safe_box)
    d.sleep(0.6)
    if d.ui_page_appear(page_main):
        break
    d.send_key("esc")
    d.sleep(0.8)

if not d.ui_page_appear(page_main):
    d.ui_ensure(page_main)
    d.sleep(0.8)

main_ready = bool(d.ui_page_appear(page_main))
recovery_result = {
    "main_ready": main_ready,
    "big_month_card": "pending",
    "recovered": False,
}

if not main_ready:
    recovery_result["big_month_card"] = "timeout: page_main not ready before page_big_month_card retry"
else:
    try:
        dedicated = None
        for attr in (
            "claim_big_month_card",
            "_claim_big_month_card",
            "run_big_month_card",
            "big_month_card",
        ):
            fn = getattr(cl, attr, None)
            if callable(fn):
                dedicated = fn
                break

        if dedicated is not None:
            dedicated()
        else:
            page_bmc = getattr(page_mod, "page_big_month_card", None)
            if page_bmc is not None:
                cl.ui_ensure(page_bmc)
                cl.sleep(1.0)
                f = cl.next_frame()
                for b in cl.ocr(frame=f):
                    if any(kw in b.name for kw in ("一键领取", "全部领取", "领取")):
                        cl.click(b)
                        cl.sleep(0.8)
                        cl.click(d.safe_box)
                        cl.sleep(0.6)
                cl.ui_ensure(page_main)
            else:
                # 兜底仅重跑收菜任务，绝不触碰家园与委托
                cl.run()

        recovery_result["big_month_card"] = "ok"
        recovery_result["recovered"] = True
    except Exception as exc:
        if type(exc).__name__ == "TaskDisabledException":
            raise
        recovery_result["big_month_card"] = f"timeout: {type(exc).__name__}: {exc}"
        try:
            d.send_key("esc")
            d.sleep(0.6)
            d.ui_ensure(page_main)
        except Exception as back_exc:
            if type(back_exc).__name__ == "TaskDisabledException":
                raise

recovery_result
"""
    )


def _extract_completed_summary(
    initial_st: dict[str, Any],
    *,
    homestead: bool,
    commission: bool,
    claim: bool,
    mill: bool = False,
    orders: bool = False,
    seed_shop: bool = False,
    audit_weekly: bool = False,
) -> dict[str, Any]:
    """从初始 MCP 状态中提取已完成的任务状态，绝不抹掉前置已完成日常记录。"""
    parsed = parse_run_summary(initial_st.get("result"))
    if parsed is not None:
        summary = dict(parsed)
        summary.setdefault("homestead", "ok" if homestead else "skipped")
        summary.setdefault("mill", "ok" if mill else "skipped")
        summary.setdefault("orders", "ok" if orders else "skipped")
        summary.setdefault("seed_shop", "ok" if seed_shop else "skipped")
        summary.setdefault("commission", "ok" if commission else "skipped")
        summary.setdefault("claim", "skipped")
        summary.setdefault("big_month_card", "skipped")
        summary.setdefault("audit_weekly", "ok" if audit_weekly else "skipped")
        summary.setdefault("warnings", [])
        return summary

    # 若异常直接冒泡导致 result 为空，从 completed_tasks / logs 推断前置完成态
    completed = {str(x) for x in (initial_st.get("completed_tasks") or [])}
    log_text = "\n".join(_flatten_strings(initial_st.get("logs") or []))
    home_done = (
        "HomeDailyTask" in completed
        or "homestead" in completed
        or "HomeDailyTask" in log_text
    )
    mill_done = "HomeMillTask" in completed or "mill" in completed or "HomeMillTask" in log_text
    orders_done = (
        "HomeOrderTask" in completed
        or "OrderBoard" in completed
        or "orders" in completed
        or "HomeOrderTask" in log_text
        or "OrderBoard" in log_text
    )
    seed_done = "SeedShopTask" in completed or "seed_shop" in completed or "SeedShopTask" in log_text
    comm_done = (
        "CommissionDailyTask" in completed
        or "commission" in completed
        or "CommissionDailyTask" in log_text
    )
    return {
        "homestead": "ok" if (homestead and home_done) else ("unknown" if homestead else "skipped"),
        "mill": "ok" if (mill and mill_done) else ("unknown" if mill else "skipped"),
        "orders": "ok" if (orders and orders_done) else ("unknown" if orders else "skipped"),
        "seed_shop": "ok" if (seed_shop and seed_done) else ("unknown" if seed_shop else "skipped"),
        "commission": "ok" if (commission and comm_done) else ("unknown" if commission else "skipped"),
        "claim": f"failed: {initial_st.get('error') or 'unknown'}" if claim else "skipped",
        "big_month_card": "timeout" if is_big_month_card_timeout(initial_st) else ("unknown" if claim else "skipped"),
        "audit_weekly": "unknown" if audit_weekly else "skipped",
        "warnings": [],
    }


def _attach_local_ai_failure_diag(
    out: dict[str, Any],
    *,
    cli: Any,
    local_ai_diag: bool,
    local_ai_client: LocalAiSuiteClient | None,
    diag_screenshot: Path | None,
    frame_capturer: Any,
) -> dict[str, Any]:
    """在 run 遇到超时/Unknown page/大月卡超时时按需附加只读 local_ai_diag 附注。"""
    if not local_ai_diag or not should_trigger_local_ai_diag(out):
        return out
    ai_cli = local_ai_client or LocalAiSuiteClient()
    if not ai_cli.is_configured:
        out["local_ai_diag"] = {
            "enabled": True,
            "status": "skipped",
            "degraded": True,
            "upstream_exit_code": LOCAL_AI_EXIT_UNCONFIGURED,
            "reason": "LOCAL_AI_SUITE_URL 未配置，已优雅跳过只读视觉诊断",
            "read_only": True,
            "auto_clicked": False,
        }
        return out

    tmp_file: Path | None = None
    try:
        img_path: Path | None = None
        if diag_screenshot is not None and Path(diag_screenshot).is_file():
            img_path = Path(diag_screenshot)
        elif frame_capturer is not None:
            img_path = frame_capturer(cli)
        else:
            fd, raw_tmp = tempfile.mkstemp(prefix="okap_diag_", suffix=".png")
            os.close(fd)
            tmp_file = Path(raw_tmp)
            img_path = capture_single_frame_via_mcp(cli, tmp_file)

        if img_path is None or not Path(img_path).is_file():
            out["local_ai_diag"] = {
                "enabled": True,
                "status": "skipped",
                "degraded": True,
                "reason": "无可用最新截图，已跳过只读视觉诊断",
                "read_only": True,
                "auto_clicked": False,
            }
            return out

        error_ctx = json.dumps(
            redact_secrets(
                {
                    "state": out.get("state"),
                    "error": out.get("error"),
                    "summary": out.get("summary"),
                    "warnings": out.get("warnings"),
                },
                tuple(getattr(cli, "_secrets", ())) + tuple(ai_cli._secrets),
                redact_ips=True,
            ),
            ensure_ascii=False,
        )
        out["local_ai_diag"] = ai_cli.diagnose_failure(Path(img_path), error_context=error_ctx)
        return out
    except Exception as exc:
        out["local_ai_diag"] = ai_cli._redact({
            "enabled": True,
            "status": "degraded",
            "degraded": True,
            "fallback": True,
            "upstream_exit_code": LOCAL_AI_EXIT_FALLBACK,
            "reason": f"只读视觉诊断异常，已静默降级：{exc}",
            "read_only": True,
            "auto_clicked": False,
        })
        return out
    finally:
        if tmp_file is not None:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass


_PII_REDACT_PRESERVE_KEYS = frozenset({"run_id", "recovery_run_id"})


def _redact_pii_recursive(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_pii_text(obj)
    if isinstance(obj, dict):
        return {
            k: (v if str(k).strip().lower() in _PII_REDACT_PRESERVE_KEYS else _redact_pii_recursive(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_pii_recursive(x) for x in obj]
    if isinstance(obj, tuple):
        return [_redact_pii_recursive(x) for x in obj]
    return obj


def run_weekly_audit(
    cli: Any,
    *,
    timeout_sec: int = 120,
    poll_interval: float = 2.0,
    ensure_main_timeout_sec: float = DEFAULT_ENSURE_MAIN_TIMEOUT_SEC,
) -> tuple[dict[str, Any], int]:
    """独立执行只读周常审计（page_active 日/周常 + page_commission 往厄残影），返回脱敏结构化结果。"""
    secrets = getattr(cli, "_secrets", ())
    snippet = build_weekly_audit_snippet(ensure_main_timeout_sec=ensure_main_timeout_sec)
    st = cli.run_code_wait(snippet, timeout_sec=timeout_sec, poll_interval=poll_interval)
    parsed = parse_run_summary(st.get("result"))
    ok = st.get("state") == "succeeded" and isinstance(parsed, dict) and not parsed.get("error")
    weekly_audit = sanitize_weekly_audit(parsed, secrets=secrets)
    out: dict[str, Any] = {
        "ok": ok,
        "state": st.get("state"),
        "run_id": st.get("run_id"),
        "weekly_audit": weekly_audit,
    }
    if not ok:
        out["error"] = redact_pii_text(str(st.get("error") or (parsed.get("error") if isinstance(parsed, dict) else "周常审计返回不可解析")))
    return redact_secrets(out, secrets, redact_ips=True), (0 if ok else 1)


def run_daily_with_recovery(
    cli: Any,
    *,
    homestead: bool,
    commission: bool,
    claim: bool,
    mill: bool = False,
    orders: bool = False,
    include_normal_orders: bool = False,
    max_orders: int = DEFAULT_MAX_ORDERS,
    seed_shop: bool = False,
    audit_weekly: bool = False,
    stage_override: str | None = None,
    in_game_auto: bool | None = None,
    watch: bool = True,
    timeout_sec: int = 900,
    poll_interval: float = 10.0,
    max_bmc_retries: int = MAX_BIG_MONTH_CARD_RETRIES,
    ensure_main_timeout_sec: float = DEFAULT_ENSURE_MAIN_TIMEOUT_SEC,
    commission_fade_grace_sec: float = DEFAULT_COMMISSION_FADE_GRACE_SEC,
    commission_fade_poll_sec: float = DEFAULT_COMMISSION_FADE_POLL_SEC,
    local_ai_diag: bool = False,
    local_ai_client: LocalAiSuiteClient | None = None,
    diag_screenshot: Path | None = None,
    frame_capturer: Any = None,
) -> tuple[dict[str, Any], int]:
    """执行日常与有界家园流水线，并在命中 page_big_month_card 超时时触发有界（最多 1 次）自愈。"""
    secrets = getattr(cli, "_secrets", ())
    active_ai_cli = local_ai_client or (LocalAiSuiteClient() if local_ai_diag else None)
    extra_secrets = tuple(secrets) + (active_ai_cli._secrets if active_ai_cli is not None else ())
    snippet = build_daily_run_snippet(
        homestead=homestead,
        commission=commission,
        claim=claim,
        mill=mill,
        orders=orders,
        include_normal_orders=include_normal_orders,
        max_orders=max_orders,
        seed_shop=seed_shop,
        audit_weekly=audit_weekly,
        stage_override=stage_override,
        in_game_auto=in_game_auto,
        ensure_main_timeout_sec=ensure_main_timeout_sec,
        commission_fade_grace_sec=commission_fade_grace_sec,
        commission_fade_poll_sec=commission_fade_poll_sec,
    )
    started = cli.run_code_async(snippet)
    run_id = started.get("run_id")
    if not watch or not run_id:
        return redact_secrets(started, extra_secrets), 0

    final_st = cli.watch(run_id, timeout_sec=timeout_sec, poll_interval=poll_interval)
    summary = _extract_completed_summary(
        final_st,
        homestead=homestead,
        commission=commission,
        claim=claim,
        mill=mill,
        orders=orders,
        seed_shop=seed_shop,
        audit_weekly=audit_weekly,
    )

    if summary.get("weekly_audit") is not None:
        summary["weekly_audit"] = sanitize_weekly_audit(summary["weekly_audit"], secrets=extra_secrets)

    def _has_failed_step(sm: dict[str, Any]) -> bool:
        for step_key in ("homestead", "mill", "orders", "seed_shop", "commission", "claim", "audit_weekly"):
            val = sm.get(step_key)
            if isinstance(val, str) and val.startswith("failed:"):
                return True
        return False

    if not (claim and is_big_month_card_timeout(final_st)):
        output = dict(final_st)
        output["summary"] = summary
        if summary.get("weekly_audit") is not None:
            output["weekly_audit"] = summary["weekly_audit"]
        output.setdefault("warnings", list(summary.get("warnings") or []))
        ok = output.get("state") == "succeeded" and not _has_failed_step(summary)
        if not ok:
            _attach_local_ai_failure_diag(
                output,
                cli=cli,
                local_ai_diag=local_ai_diag,
                local_ai_client=active_ai_cli,
                diag_screenshot=diag_screenshot,
                frame_capturer=frame_capturer,
            )
        if audit_weekly or summary.get("weekly_audit") is not None:
            output = _redact_pii_recursive(output)
        cleaned = redact_secrets(
            output,
            extra_secrets,
            redact_ips=bool(local_ai_diag or audit_weekly or summary.get("weekly_audit") is not None),
        )
        return cleaned, (0 if ok else 1)

    # 命中 page_big_month_card 超时：触发有界自愈（硬上限 1 次），绝不重跑家园/委托
    bounded_retries = max(0, min(int(max_bmc_retries), MAX_BIG_MONTH_CARD_RETRIES))
    recovery_info: dict[str, Any] = {
        "triggered": True,
        "attempts": 0,
        "max_retries": bounded_retries,
        "recovered": False,
        "re_ran_homestead": False,
        "re_ran_commission": False,
    }
    recovery_snippet = build_big_month_card_recovery_snippet()

    for attempt in range(1, bounded_retries + 1):
        recovery_info["attempts"] = attempt
        rec_started = cli.run_code_async(recovery_snippet)
        rec_run_id = rec_started.get("run_id")
        if rec_run_id:
            rec_st = cli.watch(
                rec_run_id,
                timeout_sec=min(timeout_sec, 120),
                poll_interval=min(poll_interval, 2.0),
            )
            recovery_info["recovery_run_id"] = rec_run_id
        else:
            rec_st = rec_started

        rec_parsed = parse_run_summary(rec_st.get("result")) or {}
        rec_timed_out = is_big_month_card_timeout(rec_st)
        rec_ok = (
            rec_st.get("state") == "succeeded"
            and not rec_timed_out
            and rec_parsed.get("recovered") is True
            and str(rec_parsed.get("big_month_card") or "") in ("ok", "recovered")
        )
        if rec_ok:
            summary["claim"] = "ok"
            summary["big_month_card"] = "recovered"
            summary["warnings"] = []
            recovery_info["recovered"] = True
            recovery_info["main_ready"] = bool(rec_parsed.get("main_ready", True))
            out: dict[str, Any] = {
                "state": "succeeded",
                "run_id": run_id,
                "summary": summary,
                "warnings": [],
                "big_month_card_recovery": recovery_info,
            }
            if summary.get("weekly_audit") is not None:
                out["weekly_audit"] = summary["weekly_audit"]
            if audit_weekly or summary.get("weekly_audit") is not None:
                out = _redact_pii_recursive(out)
            step_ok = not _has_failed_step(summary)
            if not step_ok:
                out["state"] = "partial_failure"
                out["all_succeeded"] = False
            return redact_secrets(
                out,
                extra_secrets,
                redact_ips=bool(local_ai_diag or audit_weekly or summary.get("weekly_audit") is not None),
            ), (0 if step_ok else 1)

        recovery_info["last_error"] = (
            rec_st.get("error")
            or rec_parsed.get("big_month_card")
            or f"recovery_state={rec_st.get('state')}"
        )

    # 重试后仍超时：保留前置已完成日常状态，不伪装全通，输出结构化告警
    warning = make_big_month_card_timeout_warning()
    existing_warnings = [
        w for w in (summary.get("warnings") or [])
        if not (isinstance(w, dict) and w.get("code") == "BIG_MONTH_CARD_TIMEOUT")
    ]
    warnings = [*existing_warnings, warning]
    summary["claim"] = "partial_big_month_card_timeout"
    summary["big_month_card"] = "timeout"
    summary["warnings"] = warnings

    out = {
        "state": "partial_failure",
        "all_succeeded": False,
        "run_id": run_id,
        "summary": summary,
        "warnings": warnings,
        "big_month_card_recovery": recovery_info,
    }
    if summary.get("weekly_audit") is not None:
        out["weekly_audit"] = summary["weekly_audit"]
    _attach_local_ai_failure_diag(
        out,
        cli=cli,
        local_ai_diag=local_ai_diag,
        local_ai_client=active_ai_cli,
        diag_screenshot=diag_screenshot,
        frame_capturer=frame_capturer,
    )
    if audit_weekly or summary.get("weekly_audit") is not None:
        out = _redact_pii_recursive(out)
    return redact_secrets(
        out,
        extra_secrets,
        redact_ips=bool(local_ai_diag or audit_weekly or summary.get("weekly_audit") is not None),
    ), 1


def cmd_run(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    all_home = bool(args.all_homestead)
    homestead_flag = bool(args.homestead or all_home)
    mill_flag = bool(args.mill or all_home)
    orders_flag = bool(args.orders or all_home)
    seed_shop_flag = bool(args.seed_shop or all_home)
    commission_flag = bool(args.commission)
    claim_flag = bool(args.claim)
    audit_weekly_flag = bool(args.audit_weekly)

    stage_override = args.stage
    if stage_override and not is_stage_allowed(stage_override, exclude_basic_training=not args.allow_basic_training):
        raise SystemExit(
            f"错误：关卡「{stage_override}」无效或属于被排除的基础训练；"
            "如需允许基础训练请加 --allow-basic-training。"
        )

    # [P1-3] 单独 run --seed-shop 时若宿主可只读核实 SeedShopTask.json 0 勾选，直接零 MCP 跳过
    seed_shop_only = seed_shop_flag and not (
        homestead_flag or mill_flag or orders_flag or commission_flag or claim_flag or audit_weekly_flag
    )
    if seed_shop_only and ok_ap_dir is not None:
        cfg_seeds = read_seed_shop_requested_from_config(ok_ap_dir)
        if cfg_seeds == []:
            out_skip = {
                "state": "succeeded",
                "skipped_mcp": True,
                "summary": {
                    "ensure_main": "skipped",
                    "ensure_main_attempts": 0,
                    "homestead": "skipped",
                    "mill": "skipped",
                    "orders": "skipped",
                    "seed_shop": "skipped_no_seeds_configured",
                    "seed_shop_requested": [],
                    "commission": "skipped",
                    "claim": "skipped",
                    "big_month_card": "skipped",
                    "audit_weekly": "skipped",
                    "warnings": [],
                },
                "warnings": [],
            }
            print(json.dumps(out_skip, ensure_ascii=False, indent=2))
            return 0

    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    wait_mcp_sec = int(getattr(args, "wait_mcp", 0) or 0)
    if wait_mcp_sec > 0:
        wait_res = wait_for_live_mcp_connection(conn_dir, wait_sec=wait_mcp_sec)
        if not wait_res.get("ready"):
            print(json.dumps({
                "ok": False,
                "state": "mcp_not_ready",
                "mcp_ready": False,
                "wait_mcp_sec": wait_mcp_sec,
                "mcp_conn_dir": str(conn_dir),
                "stale_mcp_files": wait_res.get("stale_mcp_files", []),
                "last_mcp_probe_error": wait_res.get("last_probe_error"),
                "error": f"等待存活 MCP 就绪超时（{wait_mcp_sec}s），未建立连接",
            }, ensure_ascii=False, indent=2))
            return 2

    cli = McpClient(conn_dir)

    in_game_auto_val = args.in_game_auto.lower() in ("1", "true", "yes", "on") if args.in_game_auto else None
    ai_cli = (
        LocalAiSuiteClient(cli_path=resolve_local_ai_suite_cli(args.local_ai_cli))
        if args.local_ai_diag
        else None
    )

    result, exit_code = run_daily_with_recovery(
        cli,
        homestead=homestead_flag,
        mill=mill_flag,
        orders=orders_flag,
        include_normal_orders=bool(args.include_normal_orders),
        max_orders=args.max_orders,
        seed_shop=seed_shop_flag,
        commission=commission_flag,
        claim=claim_flag,
        audit_weekly=audit_weekly_flag,
        stage_override=stage_override,
        in_game_auto=in_game_auto_val,
        watch=bool(args.watch),
        timeout_sec=args.timeout,
        poll_interval=args.poll_interval,
        max_bmc_retries=args.max_bmc_retries,
        local_ai_diag=bool(args.local_ai_diag),
        local_ai_client=ai_cli,
        diag_screenshot=Path(args.diag_screenshot) if args.diag_screenshot else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


def cmd_audit_weekly(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    out, code = run_weekly_audit(
        cli,
        timeout_sec=args.timeout,
        poll_interval=args.poll_interval,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


def cmd_watch(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    st = cli.watch(args.run_id, timeout_sec=args.timeout, poll_interval=args.poll_interval)
    cleaned_st = redact_secrets(_redact_pii_recursive(st), cli._secrets)
    print(json.dumps(cleaned_st, ensure_ascii=False, indent=2))
    return 0 if st.get("state") == "succeeded" else 1


def cmd_stop(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    st = cli.call_tool("stop_task", {"run_id": args.run_id})
    print(json.dumps(redact_secrets(st, cli._secrets), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="《蓝色星原：旅谣》ok-ap MCP 日常编排与星赐选关 CLI",
    )
    p.add_argument("--ok-ap-dir", help="ok-ap 根目录，同时兼容安装包目录与源码/Fork 目录（默认读 OK_AP_DIR）")
    p.add_argument("--mcp-conn-dir", help="MCP 连接目录（默认读 OK_AP_MCP_CONN_DIR）")

    sub = p.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="在真实互动桌面拉起 ok-ap 与游戏并等待 MCP 就绪")
    p_launch.add_argument("--game-exe", help="AzurPromilia.exe 路径（默认读 AZUR_PROMILIA_EXE 或 devices.json）")
    p_launch.add_argument("--no-game", action="store_true", help="仅拉起 ok-ap，不启动游戏")
    p_launch.add_argument(
        "--wait-mcp",
        type=int,
        default=DEFAULT_WAIT_MCP_SEC,
        help=f"等待 MCP 就绪秒数（默认 {DEFAULT_WAIT_MCP_SEC}，兼容高负载 OpenVINO 初始化）",
    )
    p_launch.add_argument(
        "--allow-emulator-coexist",
        action="store_true",
        help="显式允许在检测到安卓模拟器运行时仍启动 AzurPromilia（默认严格 Fail-Closed 拒启防卡死）",
    )
    p_launch.add_argument(
        "--emulator-process",
        action="append",
        default=[],
        help="追加检测的安卓模拟器进程名（可重复或逗号分隔，亦可经 OK_AP_EMULATOR_PROCESSES 扩展）",
    )
    p_launch.add_argument(
        "--prune-stale-mcp",
        action="store_true",
        default=False,
        help="可选，等待就绪时顺带清理已退出 PID 残留的陈旧 MCP 连接 JSON（默认仅跳过忽略）",
    )
    p_launch.set_defaults(func=cmd_launch)

    p_st = sub.add_parser("status", help="查看当前游戏页面/配置或指定 run_id 状态")
    p_st.add_argument("--run-id", help="查询指定 MCP run_id 的运行状态")
    p_st.set_defaults(func=cmd_status)

    p_scan = sub.add_parser("scan-xingci", help="纯 OCR 巡检主力角色星赐缺口并映射副本")
    p_scan.add_argument("--slots", type=int, default=4, help="巡检左侧角色槽位数（1-4，默认 4）")
    p_scan.add_argument("--exclude-basic-training", action="store_true", default=True, help="默认排除基础训练")
    p_scan.add_argument("--allow-basic-training", action="store_true", help="允许返回基础训练关卡")
    p_scan.add_argument(
        "--char-page-timeout",
        type=float,
        default=DEFAULT_CHAR_PAGE_TIMEOUT_SEC,
        help="按 c 后等待角色页 OCR 到达的最长秒数（默认 15）",
    )
    p_scan.add_argument(
        "--xingci-tab-timeout",
        type=float,
        default=DEFAULT_XINGCI_TAB_TIMEOUT_SEC,
        help="点击星赐页签后验证进入星赐界面的最长秒数（默认 8）",
    )
    p_scan.add_argument(
        "--local-ai-diag",
        action="store_true",
        default=False,
        help="可选，常规 OCR 未命中星赐页签或前往获取按钮时启用 weicoz-local-ai-suite locate 一次性坐标定位兜底（默认关闭）",
    )
    p_scan.add_argument("--local-ai-cli", default=None, help="可选，覆盖 local_ai_suite.py 脚本路径")
    p_scan.set_defaults(func=cmd_scan_xingci)

    p_loc = sub.add_parser("locate", help="可选只读调用 weicoz-local-ai-suite 解析控件表并定位目标像素坐标")
    p_loc.add_argument("--target", required=True, help="目标 UI 元素的自然语言描述（如 底部星赐页签 / 前往获取按钮）")
    p_loc.add_argument("--screenshot", default=None, help="可选，本地截图路径；省略时在游戏运行中从 ok-ap MCP 仅抓 1 帧诊断")
    p_loc.add_argument("--conf", type=float, default=0.05, help="OmniParser 控件解析置信度阈值（默认 0.05）")
    p_loc.add_argument("--skip-parse", action="store_true", help="跳过 OmniParser 控件表解析，仅调用 locate")
    p_loc.add_argument("--decide-choice", action="append", default=[], help="可选，附加 decide 决策选项（key=描述，可重复）")
    p_loc.add_argument("--local-ai-cli", default=None, help="可选，覆盖 local_ai_suite.py 脚本路径")
    p_loc.set_defaults(func=cmd_locate)

    p_cfg = sub.add_parser("configure", help="备份并修改 CommissionDailyTask.json")
    p_cfg.add_argument("--stage", required=True, help="目标委托名称（如 焚灼之域）")
    p_cfg.add_argument("--in-game-auto", choices=["true", "false"], help="是否启用游戏内自动战斗")
    p_cfg.add_argument("--backup-dir", help="备份目录（默认读 OK_AP_BACKUP_DIR 或 ./backup）")
    p_cfg.add_argument("--allow-basic-training", action="store_true", help="允许配置基础训练关卡")
    p_cfg.set_defaults(func=cmd_configure)

    p_run = sub.add_parser("run", help="执行家园每日 / 磨坊 / 现成订单 / 买种子 / 委托每日 / 每日收菜 / 周常审计")
    p_run.add_argument("--homestead", action="store_true", help="执行家园每日")
    p_run.add_argument("--mill", action="store_true", default=False, help="单轮运行 HomeMillTask（旧版强制循环执行=False；v0.11.3+ 由新版家园终端替代时安全跳过）")
    p_run.add_argument("--orders", action="store_true", default=False, help="仅提交库存已满的现成家园订单（默认排除 normal，严禁等待制作）")
    p_run.add_argument("--include-normal-orders", action="store_true", default=False, help="配合 --orders 允许提交 normal 普通订单（默认关闭）")
    p_run.add_argument("--max-orders", type=int, default=DEFAULT_MAX_ORDERS, help=f"配合 --orders 单次最多提交的订单数（默认 {DEFAULT_MAX_ORDERS}）")
    p_run.add_argument("--seed-shop", action="store_true", default=False, help="仅在 SeedShopTask 已勾选种子时购买，0 勾选零点击跳过")
    p_run.add_argument("--all-homestead", action="store_true", default=False, help="快捷预设：等价于 --homestead --mill --orders --seed-shop")
    p_run.add_argument("--commission", action="store_true", help="执行委托每日")
    p_run.add_argument("--claim", action="store_true", help="执行每日收菜")
    p_run.add_argument("--audit-weekly", action="store_true", default=False, help="收菜后只读 OCR 巡检 page_active 日/周常与 page_commission 往厄残影并脱敏输出")
    p_run.add_argument("--stage", help="可选，覆盖本次运行的委托关卡名")
    p_run.add_argument("--in-game-auto", choices=["true", "false"], help="可选，覆盖游戏内自动战斗开关")
    p_run.add_argument("--allow-basic-training", action="store_true", help="允许运行基础训练关卡")
    p_run.add_argument("--watch", action="store_true", help="阻塞监听直至任务结束")
    p_run.add_argument(
        "--wait-mcp",
        type=int,
        default=0,
        help="可选，执行前等待存活 MCP 探活就绪的最长秒数（默认 0 不额外等待，兼容外部编排脚本调用）",
    )
    p_run.add_argument("--timeout", type=int, default=900, help="watch 最长等待秒数（默认 900）")
    p_run.add_argument("--poll-interval", type=float, default=10.0, help="watch 轮询间隔秒数（默认 10）")
    p_run.add_argument(
        "--max-bmc-retries",
        type=int,
        default=MAX_BIG_MONTH_CARD_RETRIES,
        help="page_big_month_card 超时后的有界自愈重试次数（上限 1，默认 1）",
    )
    p_run.add_argument(
        "--local-ai-diag",
        action="store_true",
        default=False,
        help="可选，遇到 BIG_MONTH_CARD_TIMEOUT / Unknown page / TimeoutError 时附注只读视觉诊断 local_ai_diag（默认关闭）",
    )
    p_run.add_argument("--diag-screenshot", default=None, help="可选，配合 --local-ai-diag 使用的本地最新截图路径")
    p_run.add_argument("--local-ai-cli", default=None, help="可选，覆盖 local_ai_suite.py 脚本路径")
    p_run.set_defaults(func=cmd_run)

    p_audit = sub.add_parser("audit-weekly", help="独立只读 OCR 巡检 page_active 日/周常活跃与 page_commission 往厄残影剩余次数")
    p_audit.add_argument("--timeout", type=int, default=120, help="审计超时秒数（默认 120）")
    p_audit.add_argument("--poll-interval", type=float, default=2.0, help="轮询间隔秒数（默认 2）")
    p_audit.set_defaults(func=cmd_audit_weekly)

    p_watch = sub.add_parser("watch", help="监听已有 run_id 至结束")
    p_watch.add_argument("--run-id", required=True)
    p_watch.add_argument("--timeout", type=int, default=900)
    p_watch.add_argument("--poll-interval", type=float, default=10.0)
    p_watch.set_defaults(func=cmd_watch)

    p_stop = sub.add_parser("stop", help="立即请求停止指定 MCP run_id")
    p_stop.add_argument("--run-id", required=True)
    p_stop.set_defaults(func=cmd_stop)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
