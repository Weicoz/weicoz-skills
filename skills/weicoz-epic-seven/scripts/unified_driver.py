#!/usr/bin/env python3
"""
weicoz-epic-seven 统一驱动层（零耦合、环境变量优先）：
  - sync-aes       按 gear_rules.json（及可选实时导出 JSON 自动识别的 AccountProfile 阶段）生成并可选推送
                   AutoEpicSeven 的 Combat.Combat.RepeatCombat* 安全自动整理配置（默认 --dry-run）；
  - driver-status  统一探测本机规则真源、AutoEpicSeven、Fribbels 与 ADB/Pillow 可用性，返回脱敏体检报告。

开源合规约束：严禁硬编码个人路径、账号 ID、私有 IP 或凭据；所有外部工具入口仅通过环境变量或 CLI 参数注入。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gear_eval as ge


def _redact_path(path: str | None) -> str:
    """脱敏展示路径：将宿主机 HOME 前缀替换为 ~，防止用户名泄露。"""
    if not path:
        return ""
    raw = str(path).strip()
    if not raw:
        return ""
    home = os.path.expanduser("~")
    norm_raw = os.path.normpath(raw)
    norm_home = os.path.normpath(home)
    if norm_home and norm_home not in ("/", "\\"):
        if norm_raw.lower() == norm_home.lower():
            return "~"
        prefix = norm_home + os.sep
        if norm_raw.lower().startswith(prefix.lower()):
            rel = norm_raw[len(prefix):].replace("\\", "/")
            return f"~/{rel}"
    return raw.replace("\\", "/")


def _format_aes_cli_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def _resolve_stage(
    *,
    stage: str = "",
    json_path: str = "",
    rules: dict[str, Any] | None = None,
) -> tuple[str, str, ge.AccountProfile]:
    """解析目标账号阶段：显式 --stage > --json 自动识别 > E7_EXPORT_JSON 自动识别 > 默认 mid_late。"""
    active_rules = rules if rules is not None else ge.load_gear_rules()
    stages_cfg = active_rules["account_stages"]["stages"]

    if stage and stage.strip():
        norm = stage.strip()
        if norm not in stages_cfg:
            raise ValueError(f"无效的阶段 '{norm}'，仅支持: {', '.join(stages_cfg.keys())}")
        return norm, "cli:--stage", ge.AccountProfile.for_stage(norm, rules=active_rules)

    candidate_json = (json_path or "").strip() or os.environ.get("E7_EXPORT_JSON", "").strip()
    if candidate_json and os.path.isfile(candidate_json):
        with open(candidate_json, encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("items", []) if isinstance(data, dict) else []
        profile = ge.AccountProfile.from_items(items, rules=active_rules)
        src = "cli:--json" if (json_path and json_path.strip()) else "env:E7_EXPORT_JSON"
        return profile.stage, src, profile

    return "mid_late", "default(mid_late)", ge.AccountProfile.for_stage("mid_late", rules=active_rules)


def build_aes_repeat_combat_config(
    stage: str = "mid_late",
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按 gear_rules.json 单一真源生成 AutoEpicSeven 的 Combat.Combat.RepeatCombat* 安全自动整理参数。"""
    active_rules = rules if rules is not None else ge.load_gear_rules()
    stages_cfg = active_rules["account_stages"]["stages"]
    if stage not in stages_cfg:
        raise ValueError(f"无效的阶段 '{stage}'，仅支持: {', '.join(stages_cfg.keys())}")
    aa = stages_cfg[stage]["auto_arrange"]
    gear_mode = "Extract" if str(aa.get("action", "extract")).lower() == "extract" else "Sell"
    return {
        "Combat.Combat.RepeatCombatGearMode": gear_mode,
        "Combat.Combat.RepeatCombatEquipmentScore": int(aa["max_score"]),
        "Combat.Combat.RepeatCombatHeroSpeedFilter": bool(aa.get("heroic_spd_filter", True)),
        "Combat.Combat.RepeatCombatHeroSpeed": int(aa["heroic_spd"]),
        "Combat.Combat.RepeatCombatLegendarySpeedFilter": bool(aa.get("epic_spd_filter", True)),
        "Combat.Combat.RepeatCombatLegendarySpeed": int(aa["epic_spd"]),
        "Combat.Combat.RepeatCombatFlatMainStatExceptSpeed": bool(aa["flat_right"]),
        "Combat.Combat.RepeatCombatExcludeOtherworldLegendary": bool(aa["skip_otherworld"]),
    }


def _resolve_aes_targets(
    aes_ctl: str = "",
    aes_api_url: str = "",
    aes_config: str = "",
) -> dict[str, str]:
    ctl = (aes_ctl or os.environ.get("E7_AES_CTL", "")).strip() or (shutil.which("aesctl") or "")
    api_url = (
        aes_api_url
        or os.environ.get("E7_AES_API_URL", "")
        or os.environ.get("AES_LOCAL_API_URL", "")
    ).strip().rstrip("/")
    cfg_name = (aes_config or os.environ.get("E7_AES_CONFIG", "")).strip()
    token = (
        os.environ.get("E7_AES_API_TOKEN", "")
        or os.environ.get("AES_LOCAL_API_TOKEN", "")
    ).strip()
    return {
        "aes_ctl": ctl,
        "aes_api_url": api_url,
        "aes_config": cfg_name,
        "aes_api_token": token,
    }


def _build_ctl_cmd(ctl_path: str, sub_args: list[str], *, api_url: str = "", cfg_name: str = "") -> list[str]:
    base = [sys.executable, ctl_path] if ctl_path.lower().endswith(".py") else [ctl_path]
    if api_url:
        base.extend(["--url", api_url])
    if cfg_name:
        base.extend(["--config", cfg_name])
    return base + sub_args


def _build_ctl_env(token: str) -> dict[str, str]:
    """构造调用 E7_AES_CTL 子进程的环境变量：若设置了 E7_AES_API_TOKEN 则透传为 AES_LOCAL_API_TOKEN。"""
    env = dict(os.environ)
    if token:
        env["AES_LOCAL_API_TOKEN"] = token
    return env


def _extract_current_combat_values(raw_payload: Any, keys: list[str]) -> dict[str, Any]:
    """从 AES config get 返回结构中提取 Combat.Combat.RepeatCombat* 当前值。"""
    found: dict[str, Any] = {}
    if not isinstance(raw_payload, dict):
        return found
    # 兼容真实 AES API 两段结构 {"config": ..., "task": "Combat", "data": {"Combat": {...}}}、
    # 直接嵌套 {"Combat": {"Combat": {...}}}、{"data": {"Combat": {"Combat": ...}}} 或平铺键
    candidates: list[dict[str, Any]] = []
    task_name = raw_payload.get("task")
    inner_data = raw_payload.get("data")
    if isinstance(task_name, str) and task_name.strip() and isinstance(inner_data, dict):
        candidates.append({task_name.strip(): inner_data})
    candidates.append(raw_payload)
    for wrap_key in ("config", "data", "values"):
        inner = raw_payload.get(wrap_key)
        if isinstance(inner, dict):
            candidates.append(inner)
    for root in candidates:
        for full_key in keys:
            if full_key in found:
                continue
            if full_key in root:
                found[full_key] = root[full_key]
                continue
            parts = full_key.split(".")
            cur: Any = root
            for part in parts:
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    cur = None
                    break
            if cur is not None:
                found[full_key] = cur
    return found


def _http_aes_request(
    method: str,
    url: str,
    *,
    token: str = "",
    body: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _fetch_current_aes_config(
    targets: dict[str, str],
    keys: list[str],
) -> tuple[dict[str, Any], str]:
    """只读探测当前 AES Combat 配置用于生成 diff；不可达时静默降级返回空字典与说明。"""
    ctl = targets["aes_ctl"]
    api_url = targets["aes_api_url"]
    cfg_name = targets["aes_config"]
    token = targets["aes_api_token"]

    if ctl and (os.path.isfile(ctl) or shutil.which(ctl)):
        cmd = _build_ctl_cmd(ctl, ["config", "get", "--task", "Combat"], api_url=api_url, cfg_name=cfg_name)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_build_ctl_env(token),
                timeout=8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                payload = json.loads(proc.stdout)
                return _extract_current_combat_values(payload, keys), "aes_ctl"
        except Exception:
            pass

    if api_url:
        qs = {"task": "Combat"}
        if cfg_name:
            qs["config"] = cfg_name
        url = f"{api_url}/api/v1/config?{urllib.parse.urlencode(qs)}"
        try:
            payload = _http_aes_request("GET", url, token=token, timeout=5.0)
            return _extract_current_combat_values(payload, keys), "aes_api"
        except Exception:
            pass

    return {}, "unavailable"


def compute_aes_diff(target_config: dict[str, Any], current_config: dict[str, Any]) -> list[dict[str, Any]]:
    diff: list[dict[str, Any]] = []
    for key, target_val in target_config.items():
        has_cur = key in current_config
        cur_val = current_config.get(key, None)
        diff.append(
            {
                "key": key,
                "current": cur_val if has_cur else "<unknown>",
                "target": target_val,
                "changed": (not has_cur) or (cur_val != target_val),
            }
        )
    return diff


def apply_aes_config(
    target_config: dict[str, Any],
    targets: dict[str, str],
) -> tuple[bool, str, Any]:
    """通过 E7_AES_CTL 或 E7_AES_API_URL 将目标参数推送至 AutoEpicSeven。"""
    ctl = targets["aes_ctl"]
    api_url = targets["aes_api_url"]
    cfg_name = targets["aes_config"]
    token = targets["aes_api_token"]

    if ctl:
        if not (os.path.isfile(ctl) or shutil.which(ctl)):
            return (
                False,
                f"错误：E7_AES_CTL 指向的目标不存在或不可执行：{_redact_path(ctl)}\n"
                "请检查环境变量 E7_AES_CTL 或改用 E7_AES_API_URL。",
                None,
            )
        pairs = [f"{k}={_format_aes_cli_scalar(v)}" for k, v in target_config.items()]
        cmd = _build_ctl_cmd(ctl, ["config", "set", *pairs], api_url=api_url, cfg_name=cfg_name)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_build_ctl_env(token),
                timeout=20,
            )
        except Exception as exc:
            return False, f"错误：调用 E7_AES_CTL 失败：{exc}", None
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()
            return False, f"错误：E7_AES_CTL 返回非零退出码 ({proc.returncode})：{err_msg}", None
        try:
            parsed = json.loads(proc.stdout) if proc.stdout.strip() else {"ok": True}
        except json.JSONDecodeError:
            parsed = {"raw_stdout": proc.stdout.strip()}
        return True, "已通过 E7_AES_CTL 成功同步 AutoEpicSeven 自动整理配置。", parsed

    if api_url:
        body: dict[str, Any] = {"updates": target_config}
        if cfg_name:
            body["config"] = cfg_name
        url = f"{api_url}/api/v1/config"
        try:
            resp = _http_aes_request("PATCH", url, token=token, body=body, timeout=10.0)
            return True, "已通过 E7_AES_API_URL 成功同步 AutoEpicSeven 自动整理配置。", resp
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace").strip()
            return False, f"错误：AutoEpicSeven API 返回 HTTP {exc.code}：{detail}", None
        except Exception as exc:
            return False, f"错误：无法连接 AutoEpicSeven 本地 API ({api_url})：{exc}", None

    guide = (
        "错误：未检测到 AutoEpicSeven 推送入口（E7_AES_CTL 或 E7_AES_API_URL）。\n"
        "请先配置环境变量（任选其一）后再执行 --apply：\n"
        '  export E7_AES_CTL="<path-to-AutoEpicSeven>/aesctl.py"\n'
        '  export E7_AES_API_URL="http://127.0.0.1:22670"  # 若直连本机控制 API，同时配置 E7_AES_API_TOKEN\n'
        '  export E7_AES_CONFIG="<你的配置实例名>"         # 可选\n'
        "若仅需预览推荐配置与 diff，请使用默认 --dry-run 模式。"
    )
    return False, guide, None


def run_sync_aes(args) -> int:
    ge._ensure_utf8_stdout()
    rules_path_arg = getattr(args, "rules", "") or ""
    try:
        resolved_rules_path = ge.resolve_gear_rules_path(rules_path_arg or None)
        rules = ge.load_gear_rules(resolved_rules_path)
        stage, stage_source, profile = _resolve_stage(
            stage=getattr(args, "stage", "") or "",
            json_path=getattr(args, "json", "") or "",
            rules=rules,
        )
        target_config = build_aes_repeat_combat_config(stage, rules=rules)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    targets = _resolve_aes_targets(
        aes_ctl=getattr(args, "aes_ctl", "") or "",
        aes_api_url=getattr(args, "aes_api_url", "") or "",
        aes_config=getattr(args, "aes_config", "") or "",
    )
    is_apply = bool(getattr(args, "apply", False)) and not bool(getattr(args, "dry_run", False))
    current_config, current_source = _fetch_current_aes_config(targets, list(target_config.keys()))
    diff = compute_aes_diff(target_config, current_config)

    report: dict[str, Any] = {
        "mode": "apply" if is_apply else "dry-run",
        "rule_version": rules["rule_version"],
        "game_baseline": rules["game_baseline"],
        "rules_path": _redact_path(resolved_rules_path),
        "stage": stage,
        "stage_zh": rules["account_stages"]["stages"][stage]["label_zh"],
        "stage_source": stage_source,
        "account_summary": {
            "lv90_count": profile.lv90_count,
            "lv85_plus_p15_count": profile.lv85_plus_p15_count,
            "median_gs_85plus_p15": profile.median_gs_85plus_p15,
            "reforge_cull_es": profile.reforge_cull_es,
        },
        "target_config": target_config,
        "current_source": current_source,
        "diff": diff,
        "applied": False,
    }

    exit_code = 0
    if is_apply:
        ok, msg, resp = apply_aes_config(target_config, targets)
        report["applied"] = ok
        report["message"] = msg
        if resp is not None:
            report["response"] = resp
        if not ok:
            exit_code = 2

    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return exit_code

    print(
        f"=== AutoEpicSeven 自动整理参数同步 [{'APPLY' if is_apply else 'DRY-RUN'}] ==="
    )
    print(
        f"规则真源: v{report['rule_version']} ({report['game_baseline']}) | "
        f"账号阶段: {report['stage_zh']}({stage}) [来源: {stage_source}]"
    )
    print("\n--- 目标配置 JSON (Combat.Combat.RepeatCombat*) ---")
    print(json.dumps(target_config, ensure_ascii=False, indent=2))

    print(f"\n--- 差异对比 (当前值来源: {current_source}) ---")
    for row in diff:
        mark = "*" if row["changed"] else "="
        print(f"  [{mark}] {row['key']}: {row['current']} -> {row['target']}")

    if is_apply:
        print(f"\n结果: {report['message']}")
    else:
        print("\n提示: 当前为 --dry-run 预览模式，未修改任何 AutoEpicSeven 配置；确认无误后加 --apply 推送。")
    return exit_code


def collect_driver_status(
    *,
    rules_path: str = "",
    probe_live: bool = False,
) -> dict[str, Any]:
    """统一探测本机规则真源、AutoEpicSeven、Fribbels 与 ADB/Pillow 可用性，返回脱敏体检报告。"""
    # 1) 规则真源
    env_rules = os.environ.get("E7_GEAR_RULES_PATH", "").strip()
    resolved_rules = ge.resolve_gear_rules_path(rules_path or None)
    rules_info: dict[str, Any] = {
        "env_var": "E7_GEAR_RULES_PATH",
        "source": "cli" if rules_path else ("env" if env_rules else "builtin"),
        "path": _redact_path(resolved_rules),
        "ready": False,
    }
    try:
        loaded = ge.load_gear_rules(resolved_rules)
        rules_info.update(
            {
                "ready": True,
                "rule_version": loaded["rule_version"],
                "game_baseline": loaded["game_baseline"],
                "last_verified": loaded["last_verified"],
                "sets_count": len(loaded["sets"]["zh"]),
                "clusters_count": len(loaded["cohesive_clusters"]),
            }
        )
    except Exception as exc:
        rules_info["error"] = str(exc)

    # 2) AutoEpicSeven 驱动通道
    aes_ctl_env = os.environ.get("E7_AES_CTL", "").strip()
    aes_ctl_which = shutil.which("aesctl") or ""
    aes_ctl_resolved = aes_ctl_env or aes_ctl_which
    aes_ctl_exists = bool(aes_ctl_resolved and (os.path.isfile(aes_ctl_resolved) or shutil.which(aes_ctl_resolved)))
    aes_api_url = (os.environ.get("E7_AES_API_URL", "") or os.environ.get("AES_LOCAL_API_URL", "")).strip()
    aes_token_set = bool((os.environ.get("E7_AES_API_TOKEN", "") or os.environ.get("AES_LOCAL_API_TOKEN", "")).strip())
    aes_cfg = os.environ.get("E7_AES_CONFIG", "").strip()
    aes_info: dict[str, Any] = {
        "env_vars": ["E7_AES_CTL", "E7_AES_API_URL", "E7_AES_CONFIG", "E7_AES_API_TOKEN"],
        "ctl_configured": bool(aes_ctl_resolved),
        "ctl_ready": aes_ctl_exists,
        "ctl_path": _redact_path(aes_ctl_resolved) if aes_ctl_resolved else "",
        "api_url_configured": bool(aes_api_url),
        "api_url": aes_api_url if aes_api_url.startswith(("http://127.0.0.1", "http://localhost")) else ("configured(redacted)" if aes_api_url else ""),
        "api_token_configured": aes_token_set,
        "config_name_configured": bool(aes_cfg),
        "mcp_server_hint": "autoepicseven",
        "ready": aes_ctl_exists or bool(aes_api_url),
    }
    if probe_live and aes_api_url:
        try:
            _http_aes_request("GET", f"{aes_api_url.rstrip('/')}/api/v1/status", token=(os.environ.get("E7_AES_API_TOKEN", "") or os.environ.get("AES_LOCAL_API_TOKEN", "")).strip(), timeout=3.0)
            aes_info["live_reachable"] = True
        except Exception:
            aes_info["live_reachable"] = False

    # 3) Fribbels 驱动通道
    frib_ctl_env = os.environ.get("E7_FRIBBELS_CTL", "").strip()
    frib_ctl_which = shutil.which("fribbelsctl") or ""
    frib_ctl_resolved = frib_ctl_env or frib_ctl_which
    frib_ctl_exists = bool(frib_ctl_resolved and (os.path.isfile(frib_ctl_resolved) or shutil.which(frib_ctl_resolved)))
    frib_dir = os.environ.get("E7_FRIBBELS_DIR", "").strip()
    frib_dir_exists = bool(frib_dir and os.path.isdir(frib_dir))
    export_json = os.environ.get("E7_EXPORT_JSON", "").strip()
    export_json_exists = bool(export_json and os.path.isfile(export_json))
    hd = ge.check_herodata_freshness(frib_dir or None) if frib_dir_exists else {"found": False, "is_stale": False, "age_days": None}
    fribbels_info: dict[str, Any] = {
        "env_vars": ["E7_FRIBBELS_CTL", "E7_FRIBBELS_DIR", "E7_EXPORT_JSON", "E7_FRIBBELS_API_URL"],
        "ctl_configured": bool(frib_ctl_resolved),
        "ctl_ready": frib_ctl_exists,
        "ctl_path": _redact_path(frib_ctl_resolved) if frib_ctl_resolved else "",
        "dir_configured": bool(frib_dir),
        "dir_ready": frib_dir_exists,
        "dir_path": _redact_path(frib_dir) if frib_dir else "",
        "export_json_configured": bool(export_json),
        "export_json_ready": export_json_exists,
        "herodata_found": bool(hd.get("found", False)),
        "herodata_age_days": hd.get("age_days"),
        "herodata_stale": bool(hd.get("is_stale", False)),
        "mcp_server_hint": "fribbels",
        "ready": frib_ctl_exists or frib_dir_exists,
    }

    # 4) ADB 与 Pillow（清包安全熔断）
    adb_env = os.environ.get("E7_ADB_PATH", "").strip()
    adb_which = shutil.which("adb") or ""
    adb_resolved = adb_env or adb_which
    adb_exists = bool(adb_resolved and (os.path.isfile(adb_resolved) or shutil.which(adb_resolved)))
    adb_serial = os.environ.get("E7_ADB_SERIAL", "").strip()
    try:
        from PIL import Image as _PILImage  # noqa: F401
        pillow_ready = True
    except ImportError:
        pillow_ready = False
    adb_info: dict[str, Any] = {
        "env_vars": ["E7_ADB_PATH", "E7_ADB_SERIAL"],
        "adb_ready": adb_exists,
        "adb_path": _redact_path(adb_resolved) if adb_resolved else "",
        "serial_configured": bool(adb_serial),
        "serial": adb_serial if adb_serial.startswith("127.0.0.1:") else ("configured(redacted)" if adb_serial else ""),
        "pillow_ready": pillow_ready,
        "ready": adb_exists and bool(adb_serial),
    }

    return {
        "overall_ready": bool(rules_info["ready"]),
        "components": {
            "gear_rules": rules_info,
            "autoepicseven": aes_info,
            "fribbels": fribbels_info,
            "adb": adb_info,
        },
    }


def run_driver_status(args) -> int:
    ge._ensure_utf8_stdout()
    report = collect_driver_status(
        rules_path=getattr(args, "rules", "") or "",
        probe_live=bool(getattr(args, "probe_live", False)),
    )
    if getattr(args, "json_out", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["overall_ready"] else 1

    comps = report["components"]
    gr = comps["gear_rules"]
    aes = comps["autoepicseven"]
    frib = comps["fribbels"]
    adb = comps["adb"]

    print("=== weicoz-epic-seven 统一驱动就绪体检报告（脱敏） ===")
    if gr["ready"]:
        print(
            f"[OK] 规则真源 gear_rules.json : v{gr['rule_version']} ({gr['game_baseline']}, "
            f"核验 {gr['last_verified']}, 来源={gr['source']}, 路径={gr['path']})"
        )
    else:
        print(f"[FAIL] 规则真源 gear_rules.json : {gr.get('error', '未就绪')}")

    aes_tag = "OK" if aes["ready"] else "WARN"
    print(
        f"[{aes_tag}] AutoEpicSeven (MCP: {aes['mcp_server_hint']}) : "
        f"ctl={'已就绪' if aes['ctl_ready'] else '未配置'} | "
        f"api={'已配置' if aes['api_url_configured'] else '未配置'} | "
        f"token={'已配置' if aes['api_token_configured'] else '未配置'}"
    )
    frib_tag = "OK" if frib["ready"] else "WARN"
    print(
        f"[{frib_tag}] Fribbels (MCP: {frib['mcp_server_hint']}) : "
        f"ctl={'已就绪' if frib['ctl_ready'] else '未配置'} | "
        f"dir={'已就绪' if frib['dir_ready'] else '未配置'} | "
        f"export_json={'已就绪' if frib['export_json_ready'] else '未配置'}"
    )
    adb_tag = "OK" if adb["ready"] else "WARN"
    print(
        f"[{adb_tag}] ADB & 清包熔断 : "
        f"adb={'已就绪' if adb['adb_ready'] else '未配置'} | "
        f"serial={'已配置' if adb['serial_configured'] else '未配置'} | "
        f"Pillow={'已安装' if adb['pillow_ready'] else '缺失(执行清包将fail-closed)'}"
    )
    return 0 if report["overall_ready"] else 1
