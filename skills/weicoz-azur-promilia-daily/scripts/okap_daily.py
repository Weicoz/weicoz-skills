#!/usr/bin/env python3
"""《蓝色星原：旅谣》ok-ap 日常与星赐缺口智能选关 CLI。

零第三方依赖（仅 Python 3.10+ 标准库），面向 Windows 本地 ok-ap MCP 服务。
所有本机路径均通过环境变量或命令行参数注入，严禁硬编码私有路径或凭据。
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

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

MAX_BIG_MONTH_CARD_RETRIES = 1

_BEARER_PATTERN = re.compile(r"(Bearer\s+)([^\s\"',;}\]]+)", re.IGNORECASE)
_SECRET_KEY_NAMES = frozenset({
    "token",
    "bearer_token",
    "access_token",
    "authorization",
    "api_key",
    "secret",
})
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


def redact_secrets(obj: Any, secrets: Iterable[str] = ()) -> Any:
    """递归脱敏 MCP Bearer Token 与敏感凭据，确保绝不回显或落盘。"""
    secret_list = [s for s in secrets if isinstance(s, str) and len(s) >= 4]

    def _scrub_str(text: str) -> str:
        out = _BEARER_PATTERN.sub(r"\1[REDACTED]", text)
        for secret in secret_list:
            if secret in out:
                out = out.replace(secret, "[REDACTED]")
        return out

    def _walk(value: Any) -> Any:
        if isinstance(value, str):
            return _scrub_str(value)
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                if str(k).strip().lower() in _SECRET_KEY_NAMES:
                    cleaned[k] = "[REDACTED]"
                else:
                    cleaned[k] = _walk(v)
            return cleaned
        if isinstance(value, list):
            return [_walk(item) for item in value]
        if isinstance(value, tuple):
            return [_walk(item) for item in value]
        return value

    return _walk(obj)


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
            "错误：未配置 ok-ap 安装目录。\n"
            "请先配置环境变量或传入 --ok-ap-dir：\n"
            '  $env:OK_AP_DIR = "<path-to-ok-ap>"'
        )
    path = Path(raw)
    if not path.exists():
        raise SystemExit(f"错误：OK_AP_DIR 目录不存在：{path}")
    return path


def resolve_working_dir(ok_ap_dir: Path) -> Path:
    return ok_ap_dir / "data" / "apps" / "ok-ap" / "working"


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


class McpClient:
    """单会话 Streamable HTTP MCP 客户端，复用 mcp-session-id 避免 HTTP 500。"""

    def __init__(self, conn_dir: Path):
        files = sorted(
            glob.glob(str(conn_dir / "*.json")),
            key=os.path.getmtime,
            reverse=True,
        )
        if not files:
            raise RuntimeError(
                f"未检测到运行中的 ok-ap MCP 连接文件（目录：{conn_dir}）。"
                "请先运行 okap_daily.py launch 或确认 Basic Options 中已开启 Enable MCP Server。"
            )
        conn = json.loads(Path(files[0]).read_text(encoding="utf-8"))
        self.url: str = conn["url"]
        self.pid: int | None = conn.get("pid")
        self._token: str = str(conn["token"])
        # 令牌仅保留于内存请求头，不打印也不序列化输出
        self._headers: dict[str, str] = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._id = 1
        self._initialize()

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
            with urllib.request.urlopen(req, timeout=timeout) as resp:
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
                "clientInfo": {"name": "weicoz-azur-promilia-daily", "version": "1.1.0"},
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


def _launch_via_interactive_task(task_name: str, exe: str, args: str, workdir: str) -> None:
    """使用一次性高权限交互计划任务，将 GUI 进程启动到真实互动桌面 WinSta0\\Default。"""
    ps_script = (
        "$user = \"$env:USERDOMAIN\\$env:USERNAME\"; "
        "$p = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
        f"$a = New-ScheduledTaskAction -Execute '{exe}' -Argument '{args}' -WorkingDirectory '{workdir}'; "
        f"Register-ScheduledTask -TaskName '{task_name}' -Action $a -Principal $p -Settings $s -Force | Out-Null; "
        f"Start-ScheduledTask -TaskName '{task_name}'; "
        "Start-Sleep -Seconds 2; "
        f"Unregister-ScheduledTask -TaskName '{task_name}' -Confirm:$false -ErrorAction SilentlyContinue"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True)


def cmd_launch(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir)
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    game_exe = resolve_game_exe(ok_ap_dir, args.game_exe)

    check_ps = (
        "$ap = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Name -like 'AzurPromilia*' }).Count; "
        "$ok = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like '*ok-ap*' }).Count; "
        "Write-Output \"$ap,$ok\""
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", check_ps],
        capture_output=True,
        text=True,
        check=True,
    )
    ap_cnt, ok_cnt = [int(x) for x in proc.stdout.strip().split(",")]

    launched: list[str] = []
    if ok_cnt == 0:
        cmd_file = ok_ap_dir / "ok-ap.cmd"
        if not cmd_file.exists():
            raise SystemExit(f"错误：未找到 {cmd_file}")
        _launch_via_interactive_task(
            "Weicoz_Launch_OkAp_Tmp",
            "cmd.exe",
            f'/c "{cmd_file}"',
            str(ok_ap_dir),
        )
        launched.append("ok-ap")

    if ap_cnt == 0 and not args.no_game:
        if game_exe is None or not game_exe.exists():
            print(
                "警告：未找到 AzurPromilia.exe（请设 AZUR_PROMILIA_EXE 或在 ok-ap 中绑定游戏路径），仅拉起 ok-ap。",
                file=sys.stderr,
            )
        else:
            _launch_via_interactive_task(
                "Weicoz_Launch_Azur_Tmp",
                str(game_exe),
                "-start=azurpromilia_launcher",
                str(game_exe.parent),
            )
            launched.append("AzurPromilia")

    deadline = time.time() + args.wait_mcp
    mcp_ready = False
    while time.time() < deadline:
        if glob.glob(str(conn_dir / "*.json")):
            mcp_ready = True
            break
        time.sleep(2.0)

    out = {
        "launched": launched,
        "already_running": {
            "AzurPromilia": ap_cnt > 0,
            "ok_ap": ok_cnt > 0,
        },
        "mcp_ready": mcp_ready,
        "mcp_conn_dir": str(conn_dir),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if mcp_ready else 2


def _is_game_running() -> bool:
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'AzurPromilia*' }).Count",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return int(proc.stdout.strip() or "0") > 0
    except ValueError:
        return False


def cmd_status(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if args.ok_ap_dir or os.environ.get("OK_AP_DIR") else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    if args.run_id:
        st = cli.call_tool("get_run_status", {"run_id": args.run_id})
        print(json.dumps(redact_secrets(st, cli._secrets), ensure_ascii=False, indent=2))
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
    print(json.dumps(redact_secrets(st, cli._secrets), ensure_ascii=False, indent=2))
    return 0 if st.get("state") == "succeeded" else 1


def cmd_scan_xingci(args: argparse.Namespace) -> int:
    conn_dir = resolve_mcp_conn_dir(
        resolve_ok_ap_dir(args.ok_ap_dir) if args.ok_ap_dir or os.environ.get("OK_AP_DIR") else None,
        args.mcp_conn_dir,
    )
    cli = McpClient(conn_dir)
    slots = list(SLOT_Y_POSITIONS[: max(1, min(args.slots, len(SLOT_Y_POSITIONS)))])
    snippet = f"""
from src.tasks.onetime.daily_task import DailyTask
from src.data.page import page_main

t = self.get_task_by_class(DailyTask)
t.executor.interaction.activate()
t.sleep(0.4)

def ocr_items():
    f = t.next_frame()
    return [(round(b.x / 1920, 3), round(b.y / 1080, 3), b.name) for b in t.ocr(frame=f) if b.name.strip()]

if t.ui_page_appear(page_main):
    t.send_key("c")
    t.sleep(5.5)

# 切星赐页签
t.click(int(0.165 * 1920), int(0.955 * 1080))
t.sleep(1.8)

slots = {slots!r}
report = []
for idx, sy in enumerate(slots, start=1):
    if idx > 1:
        t.click(int(0.042 * 1920), int(sy * 1080))
        t.sleep(1.0)
    items = ocr_items()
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
        t.click(int((mb[0] - 0.02) * 1920), int((mb[1] + 0.05) * 1080))
        t.sleep(0.9)
        info = ocr_items()
        info_texts = [x[2] for x in info]
        src_texts = []
        src_btn = [x for x in info if "前往获取" in x[2]]
        if src_btn:
            t.click(int((src_btn[0][0] + 0.02) * 1920), int((src_btn[0][1] + 0.01) * 1080))
            t.sleep(0.9)
            src_texts = [x[2] for x in ocr_items()]
            t.send_key("esc")
            t.sleep(0.5)
        t.click(int(0.973 * 1920), int(0.037 * 1080))
        t.sleep(0.9)
        entry["missing_details"].append({{"info": info_texts, "sources": src_texts}})
    report.append(entry)

# 关闭角色页回主界面
t.click(int(0.973 * 1920), int(0.037 * 1080))
t.sleep(2.5)
{{"on_main": t.ui_page_appear(page_main), "slots": report}}
"""
    st = cli.run_code_wait(snippet, timeout_sec=90, poll_interval=1.5)
    raw_res = st.get("result")
    parsed_sources: list[dict[str, Any]] = []
    if isinstance(raw_res, str):
        parsed_sources = match_stages_in_texts(
            [raw_res],
            exclude_basic_training=not args.allow_basic_training,
        )
    output = {
        "mcp_state": st.get("state"),
        "error": st.get("error"),
        "recommended_stages": parsed_sources,
        "raw_result": raw_res,
    }
    print(json.dumps(redact_secrets(output, cli._secrets), ensure_ascii=False, indent=2))
    return 0 if st.get("state") == "succeeded" else 1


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
    stage_override: str | None = None,
    in_game_auto: bool | None = None,
) -> str:
    """构造日常主流程 MCP 代码片段（家园每日 -> 委托每日 -> 每日收菜）。"""
    return f"""
from src.tasks.onetime.daily_task import DailyTask
from src.tasks.onetime.home_daily_task import HomeDailyTask
from src.tasks.onetime.commission_daily_task import CommissionDailyTask, COMMISSION_COSTS
from src.tasks.onetime.claim_daily_task import ClaimDailyTask
from src.data.page import page_main, page_home, page_menu, page_commission

d = self.get_task_by_class(DailyTask)
h = self.get_task_by_class(HomeDailyTask)
c = self.get_task_by_class(CommissionDailyTask)
cl = self.get_task_by_class(ClaimDailyTask)

c.executor.interaction.activate()
c.sleep(0.5)

stage_override = {stage_override!r}
if stage_override:
    c.config["选择委托"] = stage_override
in_game_auto = {in_game_auto!r}
if in_game_auto is not None:
    c.config["使用游戏内自动战斗"] = in_game_auto

summary = {{
    "homestead": "skipped",
    "commission": "skipped",
    "claim": "skipped",
    "big_month_card": "skipped",
    "stage": c.commission_name,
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

# 1. 若已在委托战斗副本内，先收尾当前本轮
f0 = c.next_frame()
in_combat = c._game_auto_combat_enabled(f0)
if in_combat is not None and {bool(commission)!r}:
    cost = COMMISSION_COSTS[c.commission_type]
    c._finish_commission(bool(in_combat), cost)

# 2. 家园每日（带升级弹窗自愈）
if {bool(homestead)!r}:
    clear_popups_to_known()
    try:
        h.run_home_daily()
        summary["homestead"] = "ok"
    except Exception as exc:
        # 收获/家园升级弹窗延迟弹出时清空弹窗并二次确认
        clear_popups_to_known()
        if d.ui_page_appear(page_home) or d.ui_page_appear(page_menu):
            d.ui_ensure(page_main)
            summary["homestead"] = f"recovered_after_popup: {{type(exc).__name__}}"
        else:
            raise

# 3. 委托每日（支持 F4 超时但已入 page_commission 的自动续跑）
if {bool(commission)!r}:
    for attempt in range(2):
        try:
            c.run()
            summary["commission"] = "ok"
            break
        except Exception as exc:
            if attempt == 0 and (c.ui_page_appear(page_commission) or c.ui_page_appear(page_main)):
                c.sleep(1.5)
                continue
            raise

# 4. 每日收菜（大月卡超时由宿主层有界自愈处理，绝不重跑前置家园/委托）
if {bool(claim)!r}:
    try:
        cl.run()
        summary["claim"] = "ok"
        summary["big_month_card"] = "ok"
    except Exception as exc:
        err_msg = f"{{type(exc).__name__}}: {{exc}}"
        summary["claim"] = f"failed: {{err_msg}}"
        if "page_big_month_card" in err_msg.lower() or "big_month_card" in err_msg.lower() or "大月卡" in err_msg:
            summary["big_month_card"] = f"timeout: {{err_msg}}"
        try:
            cl.ui_ensure(page_main)
        except Exception:
            pass

summary
"""


def build_big_month_card_recovery_snippet() -> str:
    """构造大月卡超时后的有界自愈 MCP 代码片段。

    严格只执行：清弹窗 / Esc 回 page_main -> 核验主界面就绪 -> 单独补领大月卡，
    严禁导入或重复运行 HomeDailyTask 与 CommissionDailyTask。
    """
    return """
from src.tasks.onetime.daily_task import DailyTask
from src.tasks.onetime.claim_daily_task import ClaimDailyTask
import src.data.page as page_mod
from src.data.page import page_main

d = self.get_task_by_class(DailyTask)
cl = self.get_task_by_class(ClaimDailyTask)

d.executor.interaction.activate()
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
        recovery_result["big_month_card"] = f"timeout: {type(exc).__name__}: {exc}"
        try:
            d.send_key("esc")
            d.sleep(0.6)
            d.ui_ensure(page_main)
        except Exception:
            pass

recovery_result
"""


def _extract_completed_summary(
    initial_st: dict[str, Any],
    *,
    homestead: bool,
    commission: bool,
    claim: bool,
) -> dict[str, Any]:
    """从初始 MCP 状态中提取已完成的任务状态，绝不抹掉前置已完成日常记录。"""
    parsed = parse_run_summary(initial_st.get("result"))
    if parsed is not None:
        summary = dict(parsed)
        summary.setdefault("homestead", "ok" if homestead else "skipped")
        summary.setdefault("commission", "ok" if commission else "skipped")
        summary.setdefault("claim", "skipped")
        summary.setdefault("big_month_card", "skipped")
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
    comm_done = (
        "CommissionDailyTask" in completed
        or "commission" in completed
        or "CommissionDailyTask" in log_text
    )
    return {
        "homestead": "ok" if (homestead and home_done) else ("unknown" if homestead else "skipped"),
        "commission": "ok" if (commission and comm_done) else ("unknown" if commission else "skipped"),
        "claim": f"failed: {initial_st.get('error') or 'unknown'}" if claim else "skipped",
        "big_month_card": "timeout" if is_big_month_card_timeout(initial_st) else ("unknown" if claim else "skipped"),
        "warnings": [],
    }


def run_daily_with_recovery(
    cli: Any,
    *,
    homestead: bool,
    commission: bool,
    claim: bool,
    stage_override: str | None = None,
    in_game_auto: bool | None = None,
    watch: bool = True,
    timeout_sec: int = 900,
    poll_interval: float = 10.0,
    max_bmc_retries: int = MAX_BIG_MONTH_CARD_RETRIES,
) -> tuple[dict[str, Any], int]:
    """执行日常流水线并在命中 page_big_month_card 超时时触发有界（最多 1 次）自愈。"""
    secrets = getattr(cli, "_secrets", ())
    snippet = build_daily_run_snippet(
        homestead=homestead,
        commission=commission,
        claim=claim,
        stage_override=stage_override,
        in_game_auto=in_game_auto,
    )
    started = cli.run_code_async(snippet)
    run_id = started.get("run_id")
    if not watch or not run_id:
        return redact_secrets(started, secrets), 0

    final_st = cli.watch(run_id, timeout_sec=timeout_sec, poll_interval=poll_interval)
    summary = _extract_completed_summary(
        final_st,
        homestead=homestead,
        commission=commission,
        claim=claim,
    )

    if not (claim and is_big_month_card_timeout(final_st)):
        output = dict(final_st)
        output["summary"] = summary
        output.setdefault("warnings", list(summary.get("warnings") or []))
        cleaned = redact_secrets(output, secrets)
        claim_failed = isinstance(summary.get("claim"), str) and summary["claim"].startswith("failed:")
        ok = cleaned.get("state") == "succeeded" and not claim_failed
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
            and rec_parsed.get("recovered", True) is True
            and str(rec_parsed.get("big_month_card") or "ok") in ("ok", "recovered")
        )
        if rec_ok:
            summary["claim"] = "ok"
            summary["big_month_card"] = "recovered"
            summary["warnings"] = []
            recovery_info["recovered"] = True
            recovery_info["main_ready"] = bool(rec_parsed.get("main_ready", True))
            out = {
                "state": "succeeded",
                "run_id": run_id,
                "summary": summary,
                "warnings": [],
                "big_month_card_recovery": recovery_info,
            }
            return redact_secrets(out, secrets), 0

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
    return redact_secrets(out, secrets), 1


def cmd_run(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)

    stage_override = args.stage
    if stage_override and not is_stage_allowed(stage_override, exclude_basic_training=not args.allow_basic_training):
        raise SystemExit(
            f"错误：关卡「{stage_override}」无效或属于被排除的基础训练；"
            "如需允许基础训练请加 --allow-basic-training。"
        )
    in_game_auto_val = args.in_game_auto.lower() in ("1", "true", "yes", "on") if args.in_game_auto else None

    result, exit_code = run_daily_with_recovery(
        cli,
        homestead=bool(args.homestead),
        commission=bool(args.commission),
        claim=bool(args.claim),
        stage_override=stage_override,
        in_game_auto=in_game_auto_val,
        watch=bool(args.watch),
        timeout_sec=args.timeout,
        poll_interval=args.poll_interval,
        max_bmc_retries=args.max_bmc_retries,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


def cmd_watch(args: argparse.Namespace) -> int:
    ok_ap_dir = resolve_ok_ap_dir(args.ok_ap_dir) if (args.ok_ap_dir or os.environ.get("OK_AP_DIR")) else None
    conn_dir = resolve_mcp_conn_dir(ok_ap_dir, args.mcp_conn_dir)
    cli = McpClient(conn_dir)
    st = cli.watch(args.run_id, timeout_sec=args.timeout, poll_interval=args.poll_interval)
    print(json.dumps(redact_secrets(st, cli._secrets), ensure_ascii=False, indent=2))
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
    p.add_argument("--ok-ap-dir", help="ok-ap 安装根目录（默认读 OK_AP_DIR）")
    p.add_argument("--mcp-conn-dir", help="MCP 连接目录（默认读 OK_AP_MCP_CONN_DIR）")

    sub = p.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="在真实互动桌面拉起 ok-ap 与游戏并等待 MCP 就绪")
    p_launch.add_argument("--game-exe", help="AzurPromilia.exe 路径（默认读 AZUR_PROMILIA_EXE 或 devices.json）")
    p_launch.add_argument("--no-game", action="store_true", help="仅拉起 ok-ap，不启动游戏")
    p_launch.add_argument("--wait-mcp", type=int, default=45, help="等待 MCP 就绪秒数（默认 45）")
    p_launch.set_defaults(func=cmd_launch)

    p_st = sub.add_parser("status", help="查看当前游戏页面/配置或指定 run_id 状态")
    p_st.add_argument("--run-id", help="查询指定 MCP run_id 的运行状态")
    p_st.set_defaults(func=cmd_status)

    p_scan = sub.add_parser("scan-xingci", help="纯 OCR 巡检主力角色星赐缺口并映射副本")
    p_scan.add_argument("--slots", type=int, default=4, help="巡检左侧角色槽位数（1-4，默认 4）")
    p_scan.add_argument("--exclude-basic-training", action="store_true", default=True, help="默认排除基础训练")
    p_scan.add_argument("--allow-basic-training", action="store_true", help="允许返回基础训练关卡")
    p_scan.set_defaults(func=cmd_scan_xingci)

    p_cfg = sub.add_parser("configure", help="备份并修改 CommissionDailyTask.json")
    p_cfg.add_argument("--stage", required=True, help="目标委托名称（如 焚灼之域）")
    p_cfg.add_argument("--in-game-auto", choices=["true", "false"], help="是否启用游戏内自动战斗")
    p_cfg.add_argument("--backup-dir", help="备份目录（默认读 OK_AP_BACKUP_DIR 或 ./backup）")
    p_cfg.add_argument("--allow-basic-training", action="store_true", help="允许配置基础训练关卡")
    p_cfg.set_defaults(func=cmd_configure)

    p_run = sub.add_parser("run", help="执行家园每日 / 委托每日 / 每日收菜（内置弹窗与切页自愈）")
    p_run.add_argument("--homestead", action="store_true", help="执行家园每日")
    p_run.add_argument("--commission", action="store_true", help="执行委托每日")
    p_run.add_argument("--claim", action="store_true", help="执行每日收菜")
    p_run.add_argument("--stage", help="可选，覆盖本次运行的委托关卡名")
    p_run.add_argument("--in-game-auto", choices=["true", "false"], help="可选，覆盖游戏内自动战斗开关")
    p_run.add_argument("--allow-basic-training", action="store_true", help="允许运行基础训练关卡")
    p_run.add_argument("--watch", action="store_true", help="阻塞监听直至任务结束")
    p_run.add_argument("--timeout", type=int, default=900, help="watch 最长等待秒数（默认 900）")
    p_run.add_argument("--poll-interval", type=float, default=10.0, help="watch 轮询间隔秒数（默认 10）")
    p_run.add_argument(
        "--max-bmc-retries",
        type=int,
        default=MAX_BIG_MONTH_CARD_RETRIES,
        help="page_big_month_card 超时后的有界自愈重试次数（上限 1，默认 1）",
    )
    p_run.set_defaults(func=cmd_run)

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
