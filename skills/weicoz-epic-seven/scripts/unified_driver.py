#!/usr/bin/env python3
"""weicoz-epic-seven 统一驱动层（零耦合、环境变量优先）：sync-aes 与 driver-status。"""
from __future__ import annotations
import json, os, shutil, subprocess, sys, urllib.error, urllib.parse, urllib.request
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import e7_fast_driver as fd
import gear_eval as ge

_env = lambda *ns: next((v for n in ns if (v := os.environ.get(n, "").strip())), "")
_tool_ok = lambda p: bool(p and (os.path.isfile(p) or shutil.which(p)))


def _redact_path(path: str | None) -> str:
    if not path or not str(path).strip():
        return ""
    raw, home = str(path).strip(), os.path.normpath(os.path.expanduser("~"))
    nr = os.path.normpath(raw)
    if home not in ("", "/", "\\"):
        if nr.lower() == home.lower():
            return "~"
        if nr.lower().startswith((pref := home + os.sep).lower()):
            return "~/" + nr[len(pref):].replace("\\", "/")
    return raw.replace("\\", "/")


def _resolve_stage(*, stage: str = "", json_path: str = "", rules: dict[str, Any] | None = None) -> tuple[str, str, ge.AccountProfile]:
    active = rules if rules is not None else ge.load_gear_rules()
    stages = active["account_stages"]["stages"]
    if stage and stage.strip():
        if (norm := stage.strip()) not in stages:
            raise ValueError(f"无效的阶段 '{norm}'，仅支持: {', '.join(stages)}")
        return norm, "cli:--stage", ge.AccountProfile.for_stage(norm, rules=active)
    if (cand := (json_path or "").strip() or _env("E7_EXPORT_JSON")) and os.path.isfile(cand):
        with open(cand, encoding="utf-8") as f:
            data = json.load(f)
        prof = ge.AccountProfile.from_items(data.get("items", []) if isinstance(data, dict) else [], rules=active)
        return prof.stage, ("cli:--json" if (json_path and json_path.strip()) else "env:E7_EXPORT_JSON"), prof
    return "mid_late", "default(mid_late)", ge.AccountProfile.for_stage("mid_late", rules=active)


def build_aes_repeat_combat_config(stage: str = "mid_late", rules: dict[str, Any] | None = None) -> dict[str, Any]:
    stages = (rules if rules is not None else ge.load_gear_rules())["account_stages"]["stages"]
    if stage not in stages:
        raise ValueError(f"无效的阶段 '{stage}'，仅支持: {', '.join(stages)}")
    aa = stages[stage]["auto_arrange"]
    return {
        "Combat.Combat.RepeatCombatGearMode": "Extract" if str(aa.get("action", "extract")).lower() == "extract" else "Sell",
        "Combat.Combat.RepeatCombatEquipmentScore": int(aa["max_score"]),
        "Combat.Combat.RepeatCombatHeroSpeedFilter": bool(aa.get("heroic_spd_filter", True)),
        "Combat.Combat.RepeatCombatHeroSpeed": int(aa["heroic_spd"]),
        "Combat.Combat.RepeatCombatLegendarySpeedFilter": bool(aa.get("epic_spd_filter", True)),
        "Combat.Combat.RepeatCombatLegendarySpeed": int(aa["epic_spd"]),
        "Combat.Combat.RepeatCombatFlatMainStatExceptSpeed": bool(aa["flat_right"]),
        "Combat.Combat.RepeatCombatExcludeOtherworldLegendary": bool(aa["skip_otherworld"]),
    }


def _build_ctl_cmd(ctl: str, sub: list[str], api: str = "", cfg: str = "") -> list[str]:
    base = [sys.executable, ctl] if ctl.lower().endswith(".py") else [ctl]
    if api:
        base.extend(["--url", api])
    if cfg:
        base.extend(["--config", cfg])
    return base + sub


def _extract_current_combat_values(raw_payload: Any, keys: list[str]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    if not isinstance(raw_payload, dict):
        return found
    cands: list[dict[str, Any]] = []
    if isinstance(tn := raw_payload.get("task"), str) and tn.strip() and isinstance(idata := raw_payload.get("data"), dict):
        cands.append({tn.strip(): idata})
    cands.append(raw_payload)
    cands.extend(raw_payload[k] for k in ("config", "data", "values") if isinstance(raw_payload.get(k), dict))
    for root in cands:
        for fk in keys:
            if fk in found:
                continue
            if fk in root:
                found[fk] = root[fk]
                continue
            cur: Any = root
            for part in fk.split("."):
                cur = cur.get(part) if isinstance(cur, dict) and part in cur else None
                if cur is None:
                    break
            if cur is not None:
                found[fk] = cur
    return found


def _http_aes(method: str, url: str, *, token: str = "", body: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any]:
    headers = {"Accept": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, data=data, headers=headers, method=method.upper()), timeout=timeout) as resp:
        return json.loads(raw) if (raw := resp.read().decode("utf-8")) else {}


def _fetch_current_aes(targets: dict[str, str], keys: list[str]) -> tuple[dict[str, Any], str]:
    ctl, api, cfg, tok = targets["aes_ctl"], targets["aes_api_url"], targets["aes_config"], targets["aes_api_token"]
    env = {**os.environ, "AES_LOCAL_API_TOKEN": tok} if tok else dict(os.environ)
    if _tool_ok(ctl):
        try:
            p = subprocess.run(
                _build_ctl_cmd(ctl, ["config", "get", "--task", "Combat"], api, cfg),
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=8,
            )
            if p.returncode == 0 and p.stdout.strip():
                return _extract_current_combat_values(json.loads(p.stdout), keys), "aes_ctl"
        except Exception:
            pass
    if api:
        try:
            qs = urllib.parse.urlencode({"task": "Combat", **({"config": cfg} if cfg else {})})
            resp = _http_aes("GET", f"{api}/api/v1/config?{qs}", token=tok, timeout=5.0)
            return _extract_current_combat_values(resp, keys), "aes_api"
        except Exception:
            pass
    return {}, "unavailable"


def compute_aes_diff(target_config: dict[str, Any], current_config: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "current": current_config.get(k, "<unknown>"),
            "target": v,
            "changed": (k not in current_config) or (current_config[k] != v),
        }
        for k, v in target_config.items()
    ]


def apply_aes_config(target_config: dict[str, Any], targets: dict[str, str]) -> tuple[bool, str, Any]:
    ctl, api, cfg, tok = targets["aes_ctl"], targets["aes_api_url"], targets["aes_config"], targets["aes_api_token"]
    if ctl:
        if not _tool_ok(ctl):
            return False, f"错误：E7_AES_CTL 不可执行：{_redact_path(ctl)}", None
        pairs = [f"{k}={'true' if v is True else 'false' if v is False else v}" for k, v in target_config.items()]
        env = {**os.environ, "AES_LOCAL_API_TOKEN": tok} if tok else dict(os.environ)
        try:
            p = subprocess.run(
                _build_ctl_cmd(ctl, ["config", "set", *pairs], api, cfg),
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=20,
            )
        except Exception as exc:
            return False, f"错误：调用 E7_AES_CTL 失败：{exc}", None
        if p.returncode != 0:
            return False, f"错误：E7_AES_CTL 返回 ({p.returncode})：{(p.stderr or p.stdout or '').strip()}", None
        try:
            parsed = json.loads(p.stdout) if p.stdout.strip() else {"ok": True}
        except json.JSONDecodeError:
            parsed = {"raw_stdout": p.stdout.strip()}
        return True, "已通过 E7_AES_CTL 成功同步 AutoEpicSeven 自动整理配置。", parsed
    if api:
        try:
            body = {"updates": target_config, **({"config": cfg} if cfg else {})}
            resp = _http_aes("PATCH", f"{api}/api/v1/config", token=tok, body=body, timeout=10.0)
            return True, "已通过 E7_AES_API_URL 成功同步 AutoEpicSeven 自动整理配置。", resp
        except urllib.error.HTTPError as exc:
            return False, f"错误：AutoEpicSeven API 返回 HTTP {exc.code}：{exc.read().decode('utf-8', errors='replace').strip()}", None
        except Exception as exc:
            return False, f"错误：无法连接 AutoEpicSeven 本地 API ({api})：{exc}", None
    return False, "错误：未检测到 AutoEpicSeven 推送入口（请配置 E7_AES_CTL 或 E7_AES_API_URL）。", None


def run_sync_aes(args) -> int:
    ge._ensure_utf8_stdout()
    try:
        rpath = ge.resolve_gear_rules_path(getattr(args, "rules", "") or None)
        rules = ge.load_gear_rules(rpath)
        stage, src, prof = _resolve_stage(stage=getattr(args, "stage", "") or "", json_path=getattr(args, "json", "") or "", rules=rules)
        target_cfg = build_aes_repeat_combat_config(stage, rules=rules)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    targets = {
        "aes_ctl": (getattr(args, "aes_ctl", "") or _env("E7_AES_CTL")) or (shutil.which("aesctl") or ""),
        "aes_api_url": (getattr(args, "aes_api_url", "") or _env("E7_AES_API_URL", "AES_LOCAL_API_URL")).rstrip("/"),
        "aes_config": getattr(args, "aes_config", "") or _env("E7_AES_CONFIG"),
        "aes_api_token": _env("E7_AES_API_TOKEN", "AES_LOCAL_API_TOKEN"),
    }
    is_apply = bool(getattr(args, "apply", False)) and not bool(getattr(args, "dry_run", False))
    cur_cfg, cur_src = _fetch_current_aes(targets, list(target_cfg))
    diff = compute_aes_diff(target_cfg, cur_cfg)
    rep: dict[str, Any] = {
        "mode": "apply" if is_apply else "dry-run", "rule_version": rules["rule_version"], "game_baseline": rules["game_baseline"],
        "rules_path": _redact_path(rpath), "stage": stage, "stage_zh": rules["account_stages"]["stages"][stage]["label_zh"],
        "stage_source": src, "target_config": target_cfg, "current_source": cur_src, "diff": diff, "applied": False,
        "account_summary": {
            "lv90_count": prof.lv90_count,
            "lv85_plus_p15_count": prof.lv85_plus_p15_count,
            "median_gs_85plus_p15": prof.median_gs_85plus_p15,
            "reforge_cull_es": prof.reforge_cull_es,
        },
    }
    code = 0
    if is_apply:
        ok, msg, resp = apply_aes_config(target_cfg, targets)
        rep["applied"], rep["message"], code = ok, msg, (0 if ok else 2)
        if resp is not None:
            rep["response"] = resp
    if getattr(args, "json_out", False):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return code
    print(f"=== AutoEpicSeven 自动整理参数同步 [{'APPLY' if is_apply else 'DRY-RUN'}] ===")
    print(f"规则真源: v{rep['rule_version']} ({rep['game_baseline']}) | 账号阶段: {rep['stage_zh']}({stage}) [{src}]")
    print(json.dumps(target_cfg, ensure_ascii=False, indent=2))
    print(f"--- 差异对比 (来源: {cur_src}) ---")
    for row in diff:
        print(f"  [{'*' if row['changed'] else '='}] {row['key']}: {row['current']} -> {row['target']}")
    print(f"\n结果: {rep['message']}" if is_apply else "\n提示: 当前为 --dry-run 预览模式，加 --apply 推送。")
    return code


def collect_driver_status(*, rules_path: str = "", probe_live: bool = False) -> dict[str, Any]:
    rr = ge.resolve_gear_rules_path(rules_path or None)
    r_info: dict[str, Any] = {
        "env_var": "E7_GEAR_RULES_PATH",
        "source": "cli" if rules_path else ("env" if _env("E7_GEAR_RULES_PATH") else "builtin"),
        "path": _redact_path(rr),
        "ready": False,
    }
    try:
        ld = ge.load_gear_rules(rr)
        r_info.update({
            "ready": True,
            "rule_version": ld["rule_version"],
            "game_baseline": ld["game_baseline"],
            "last_verified": ld["last_verified"],
            "sets_count": len(ld["sets"]["zh"]),
            "clusters_count": len(ld["cohesive_clusters"]),
        })
    except Exception as exc:
        r_info["error"] = str(exc)
    aes_ctl = _env("E7_AES_CTL") or (shutil.which("aesctl") or "")
    aes_api = _env("E7_AES_API_URL", "AES_LOCAL_API_URL")
    aes_tok = _env("E7_AES_API_TOKEN", "AES_LOCAL_API_TOKEN")
    aes_url_safe = aes_api if aes_api.startswith(("http://127.0.0.1", "http://localhost")) else (
        "configured(redacted)" if aes_api else ""
    )
    aes_info: dict[str, Any] = {
        "env_vars": ["E7_AES_CTL", "E7_AES_API_URL", "E7_AES_CONFIG", "E7_AES_API_TOKEN"],
        "ctl_configured": bool(aes_ctl),
        "ctl_ready": _tool_ok(aes_ctl),
        "ctl_path": _redact_path(aes_ctl),
        "api_url_configured": bool(aes_api),
        "api_url": aes_url_safe,
        "api_token_configured": bool(aes_tok),
        "config_name_configured": bool(_env("E7_AES_CONFIG")),
        "mcp_server_hint": "autoepicseven",
        "ready": _tool_ok(aes_ctl) or bool(aes_api),
    }
    if probe_live and aes_api:
        try:
            _http_aes("GET", f"{aes_api.rstrip('/')}/api/v1/status", token=aes_tok, timeout=3.0)
            aes_info["live_reachable"] = True
        except Exception:
            aes_info["live_reachable"] = False
    f_ctl = _env("E7_FRIBBELS_CTL") or (shutil.which("fribbelsctl") or "")
    f_dir = _env("E7_FRIBBELS_DIR")
    exp = _env("E7_EXPORT_JSON")
    f_dir_ok = bool(f_dir and os.path.isdir(f_dir))
    hd = ge.check_herodata_freshness(f_dir) if f_dir_ok else {"found": False, "is_stale": False, "age_days": None}
    f_info: dict[str, Any] = {
        "env_vars": ["E7_FRIBBELS_CTL", "E7_FRIBBELS_DIR", "E7_EXPORT_JSON", "E7_FRIBBELS_API_URL"],
        "ctl_configured": bool(f_ctl),
        "ctl_ready": _tool_ok(f_ctl),
        "ctl_path": _redact_path(f_ctl),
        "dir_configured": bool(f_dir),
        "dir_ready": f_dir_ok,
        "dir_path": _redact_path(f_dir),
        "export_json_configured": bool(exp),
        "export_json_ready": bool(exp and os.path.isfile(exp)),
        "herodata_found": bool(hd.get("found")),
        "herodata_age_days": hd.get("age_days"),
        "herodata_stale": bool(hd.get("is_stale")),
        "mcp_server_hint": "fribbels",
        "ready": _tool_ok(f_ctl) or f_dir_ok,
    }
    disc = fd.discover_adb_and_nemu()
    disc_sources = disc.get("sources") if isinstance(disc.get("sources"), dict) else {}
    adb_src = str(disc_sources.get("adb_path") or "none")
    raw_adb = str(disc.get("adb_path") or "").strip()
    adb_ready = _tool_ok(raw_adb)
    adb_bin = "" if (adb_src == "fallback" and not adb_ready) else raw_adb
    adb_ser = str(disc.get("serial") or "").strip()
    nemu_folder = str(disc.get("nemu_folder") or "").strip()
    nemu_dll = str(disc.get("nemu_dll") or "").strip()
    nemu_ready = bool(nemu_dll and os.path.isfile(nemu_dll))
    touch_backend_cfg = _env("E7_TOUCH_BACKEND") or "auto"
    nemu_touch_rotate_auto = fd.resolve_nemu_rotate_touch(nemu_dll, "auto") if nemu_dll else True
    try:
        from PIL import Image as _P  # noqa: F401
        pil_ok = True
    except ImportError:
        pil_ok = False
    ser_safe = adb_ser if adb_ser.startswith("127.0.0.1:") else ("configured(redacted)" if adb_ser else "")
    adb_info: dict[str, Any] = {
        "env_vars": [
            "E7_ADB_PATH", "E7_ADB_SERIAL", "E7_NEMU_FOLDER",
            "E7_NEMU_INSTANCE_ID", "E7_CAPTURE_BACKEND", "E7_TOUCH_BACKEND",
            "E7_NEMU_ROTATE_TOUCH", "E7_AES_CONFIG_JSON",
        ],
        "adb_ready": adb_ready,
        "adb_path": _redact_path(adb_bin),
        "adb_source": adb_src,
        "serial_configured": bool(adb_ser),
        "serial": ser_safe,
        "serial_source": str(disc_sources.get("serial") or "none"),
        "pillow_ready": pil_ok,
        "nemu_configured": bool(nemu_folder),
        "nemu_ready": nemu_ready,
        "nemu_touch_preferred": nemu_ready and touch_backend_cfg.lower() != "adb_shell",
        "nemu_touch_rotate_auto": nemu_touch_rotate_auto,
        "touch_backend": touch_backend_cfg,
        "nemu_folder": _redact_path(nemu_folder),
        "nemu_dll": _redact_path(nemu_dll),
        "nemu_source": str(disc_sources.get("nemu_folder") or "none"),
        "ready": adb_ready and (bool(adb_ser) or nemu_ready),
    }
    return {
        "overall_ready": bool(r_info["ready"]),
        "components": {
            "gear_rules": r_info,
            "autoepicseven": aes_info,
            "fribbels": f_info,
            "adb": adb_info,
        },
    }


def run_driver_status(args) -> int:
    ge._ensure_utf8_stdout()
    rep = collect_driver_status(
        rules_path=getattr(args, "rules", "") or "",
        probe_live=bool(getattr(args, "probe_live", False)),
    )
    if getattr(args, "json_out", False):
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["overall_ready"] else 1
    c = rep["components"]
    gr, aes, frib, adb = c["gear_rules"], c["autoepicseven"], c["fribbels"], c["adb"]
    print("=== weicoz-epic-seven 统一驱动就绪体检报告（脱敏） ===")
    if gr["ready"]:
        print(f"[OK] gear_rules.json : v{gr['rule_version']} ({gr['game_baseline']}, {gr['source']}, {gr['path']})")
    else:
        print(f"[FAIL] gear_rules.json : {gr.get('error')}")
    print(
        f"[{'OK' if aes['ready'] else 'WARN'}] AutoEpicSeven : "
        f"ctl={aes['ctl_ready']} | api={aes['api_url_configured']} | token={aes['api_token_configured']}"
    )
    print(
        f"[{'OK' if frib['ready'] else 'WARN'}] Fribbels : "
        f"ctl={frib['ctl_ready']} | dir={frib['dir_ready']} | export_json={frib['export_json_ready']}"
    )
    print(
        f"[{'OK' if adb['ready'] else 'WARN'}] ADB/nemu_ipc : "
        f"adb={adb['adb_ready']} | serial={adb['serial_configured']} | "
        f"nemu={adb['nemu_ready']} | nemu_touch={adb['nemu_touch_preferred']} | Pillow={adb['pillow_ready']}"
    )
    return 0 if rep["overall_ready"] else 1


def create_fast_driver(
    *,
    adb: str = "",
    serial: str = "",
    nemu_folder: str = "",
    nemu_instance_id: int | None = None,
    aes_config_json: str = "",
    capture_backend: str = "",
    touch_backend: str = "",
    rotate_touch: str | bool = "auto",
    out_dir: str = "",
) -> fd.E7FastDriver:
    """统一创建优先启用 nemu_ipc 截屏与 NemuIpcInput 原生触控（自动回退 ADB）的高速驱动。"""
    return fd.E7FastDriver(
        adb=adb,
        serial=serial,
        nemu_folder=nemu_folder,
        nemu_instance_id=nemu_instance_id,
        aes_config_json=aes_config_json,
        backend=capture_backend,
        touch_backend=touch_backend,
        rotate_touch=rotate_touch,
        out_dir=out_dir,
    )
