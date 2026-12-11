#!/usr/bin/env python3
"""Zero-dependency CLI client for a LAN-hosted Local AI Suite gateway.

Endpoints supported:
  - GET  /health
  - POST /v1/ocr
  - POST /v1/omniparser
  - POST /v1/vlm/locate
  - POST /v1/vlm/chat
  - POST /v1/systemone
  - POST /v1/unload

Exit codes:
  0 - Success (JSON printed to stdout)
  2 - Missing configuration or invalid CLI usage
  3 - Graceful fallback required (unreachable, timeout, or 503 host_memory_guard)
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_CONFIG_OR_USAGE = 2
EXIT_FALLBACK = 3


class ConfigError(RuntimeError):
    pass


class FallbackError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def get_base_url(cli_url: str | None = None) -> str:
    raw = (cli_url or os.getenv("LOCAL_AI_SUITE_URL") or "").strip().rstrip("/")
    if not raw:
        raise ConfigError(
            "错误：未检测到本地模型网关地址。\n"
            "请先配置环境变量（例如写入 ~/.zsh_secrets）：\n"
            '  export LOCAL_AI_SUITE_URL="http://127.0.0.1:8100"\n'
            '  export LOCAL_AI_SUITE_TOKEN=""  # 可选'
        )
    if not (raw.startswith("http://") or raw.startswith("https://")):
        raise ConfigError(f"错误：LOCAL_AI_SUITE_URL 必须以 http:// 或 https:// 开头，当前值无效。")
    return raw


def get_token(cli_token: str | None = None) -> str:
    return (cli_token if cli_token is not None else os.getenv("LOCAL_AI_SUITE_TOKEN", "")).strip()


def get_timeout(cli_timeout: float | None = None, default_val: float = 60.0) -> float:
    if cli_timeout is not None:
        return float(cli_timeout)
    env_val = os.getenv("LOCAL_AI_SUITE_TIMEOUT", "").strip()
    if env_val:
        try:
            return float(env_val)
        except ValueError:
            pass
    return default_val


def encode_image_b64(path_str: str) -> str:
    p = Path(path_str).expanduser()
    if not p.is_file():
        raise ConfigError(f"错误：图片文件不存在：{p}")
    return base64.b64encode(p.read_bytes()).decode("ascii")


def http_json(
    base_url: str,
    path: str,
    payload: dict[str, Any] | None = None,
    token: str = "",
    timeout: float = 60.0,
) -> dict[str, Any]:
    url = f"{base_url}{path}"
    headers: dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    # Bypass system HTTP proxies for LAN/loopback calls
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        if exc.code in (502, 503, 504):
            raise FallbackError(
                f"网关返回 HTTP {exc.code}（触发内存护栏或暂不可用），建议优雅回退云端：{body[:300]}",
                status_code=exc.code,
            ) from exc
        raise RuntimeError(f"HTTP {exc.code} 请求 {path} 失败：{body[:400]}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FallbackError(f"网关不可达或超时（{timeout}s），建议优雅回退云端：{exc}") from exc


def parse_kv_pairs(pairs: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs or []:
        if "=" not in item:
            raise ConfigError(f"错误：选项格式须为 key=描述，收到：{item}")
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k or not v:
            raise ConfigError(f"错误：选项 key 与描述均不能为空：{item}")
        out[k] = v
    return out


def cmd_health(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=2.5)
    return http_json(base, "/health", payload=None, token=token, timeout=timeout)


def cmd_unload(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=15.0)
    payload: dict[str, Any] = {"model": args.model} if args.model else {}
    return http_json(base, "/v1/unload", payload=payload, token=token, timeout=timeout)


def cmd_ocr(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=30.0)
    res = http_json(base, "/v1/ocr", payload={"image": encode_image_b64(args.image)}, token=token, timeout=timeout)
    if isinstance(res, dict) and "items" in res:
        res["full_text"] = "\n".join(str(x.get("text", "")) for x in res.get("items", []) if x.get("text"))
    return res


def cmd_parse(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=90.0)
    payload = {
        "image": encode_image_b64(args.image),
        "conf": args.conf,
        "caption": bool(args.caption),
        "draw": False,
    }
    return http_json(base, "/v1/omniparser", payload=payload, token=token, timeout=timeout)


def cmd_locate(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=90.0)
    payload = {"image": encode_image_b64(args.image), "target": args.target}
    return http_json(base, "/v1/vlm/locate", payload=payload, token=token, timeout=timeout)


def cmd_chat(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=90.0)
    payload: dict[str, Any] = {"prompt": args.prompt}
    if args.image:
        payload["image"] = encode_image_b64(args.image)
    return http_json(base, "/v1/vlm/chat", payload=payload, token=token, timeout=timeout)


def cmd_decide(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=60.0)

    if args.json_file:
        payload = json.loads(Path(args.json_file).expanduser().read_text(encoding="utf-8"))
        if args.model and "model" not in payload:
            payload["model"] = args.model
        return http_json(base, "/v1/systemone", payload=payload, token=token, timeout=timeout)

    if not args.state and not args.image:
        raise ConfigError("错误：decide 必须提供 --state、--image 或 --json-file 之一。")

    if args.image:
        b64 = encode_image_b64(args.image)
        state: Any = [
            {"type": "text", "text": args.state or "Inspect the image and answer the decision questions."},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]
    else:
        state = args.state

    questions: dict[str, Any] = {}
    choice_map = parse_kv_pairs(args.choice)
    if choice_map:
        questions[args.question_name] = {"type": "choice", "criteria": choice_map}
    noul_map = parse_kv_pairs(args.noul)
    if noul_map:
        qkey = f"{args.question_name}_noul" if args.question_name in questions else args.question_name
        questions[qkey] = {"type": "noul", "criteria": noul_map}
    score_map = parse_kv_pairs(args.score)
    if score_map:
        qkey = f"{args.question_name}_score" if args.question_name in questions else args.question_name
        questions[qkey] = {"type": "score", "criteria": score_map}

    if not questions:
        raise ConfigError("错误：decide 至少需要提供一组 --choice、--noul 或 --score（格式：key=描述）。")

    payload = {"state": state, "questions": questions}
    if args.model:
        payload["model"] = args.model
    return http_json(base, "/v1/systemone", payload=payload, token=token, timeout=timeout)


def _format_recall_candidate(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "").strip()
    proj = str(item.get("projectLabel") or item.get("project") or "").strip()
    summary = str(item.get("summary") or "").strip()
    status = str(item.get("status") or "").strip()
    rel_time = str(item.get("relativeTime") or item.get("lastTimeFormatted") or "").strip()
    keywords = ", ".join(str(k) for k in (item.get("keywords") or [])[:8])
    artifacts = ", ".join(str(a) for a in (item.get("artifacts") or [])[:5])
    user_texts = item.get("userTexts") or []
    first_user = str(user_texts[0])[:240] if user_texts else ""
    parts = [
        f"Project: {proj}",
        f"Title: {title}",
        f"Status: {status} ({rel_time})",
        f"Summary: {summary[:400]}",
    ]
    if keywords:
        parts.append(f"Keywords: {keywords}")
    if artifacts:
        parts.append(f"Artifacts: {artifacts}")
    if first_user:
        parts.append(f"FirstUserMessage: {first_user}")
    return "\n".join(parts)


def cmd_rerank_recall(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    timeout = get_timeout(args.timeout, default_val=60.0)

    if args.input:
        raw_text = Path(args.input).expanduser().read_text(encoding="utf-8")
    else:
        raw_text = sys.stdin.read()

    if not raw_text.strip():
        return {"query": args.query, "model": args.model or "d3-mini", "count": 0, "items": []}

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"错误：无法解析 recall JSON 输入：{exc}") from exc

    candidates = parsed.get("items", []) if isinstance(parsed, dict) else parsed
    if not isinstance(candidates, list):
        raise ConfigError("错误：recall 输入必须是 JSON 数组或含 items 数组的对象。")

    if not candidates:
        return {"query": args.query, "model": args.model or "d3-mini", "count": 0, "items": []}

    # Fast pre-flight health check (2.5s) so unreachable host falls back immediately instead of hanging
    health = http_json(base, "/health", payload=None, token=token, timeout=2.5)
    guard = health.get("mem_guard") or {}
    target_model = args.model or str(health.get("default_decision_model") or "d3-mini")
    is_solo = target_model in ("d3-flash", "d3-flash-gguf", "flash")
    if is_solo and guard.get("solo_ok") is False:
        raise FallbackError("网关 solo_ok=false（宿主机内存偏紧），回退主模型重排。", status_code=503)
    if not is_solo and guard.get("pool_ok") is False:
        raise FallbackError("网关 pool_ok=false（宿主机内存偏紧），回退主模型重排。", status_code=503)

    ranked: list[dict[str, Any]] = []
    for item in candidates[: args.max_candidates]:
        if not isinstance(item, dict):
            continue
        state = (
            f"User search query:\n{args.query}\n\n"
            f"Candidate historical session:\n{_format_recall_candidate(item)}"
        )
        payload = {
            "model": target_model,
            "state": state,
            "questions": {
                "relevance": {
                    "type": "choice",
                    "criteria": {
                        "high": "Directly matches the exact task, project, or question the user is looking for",
                        "medium": "Partially related to the same project or adjacent topic, but not the primary match",
                        "low": "Unrelated session that only shares generic words",
                    },
                }
            },
        }
        resp = http_json(base, "/v1/systemone", payload=payload, token=token, timeout=timeout)
        ans = (resp.get("answers") or {}).get("relevance") or {}
        probs = ans.get("probabilities") or {}
        p_high = float(probs.get("high", 0.0))
        p_med = float(probs.get("medium", 0.0))
        rel_score = round(100.0 * (p_high + 0.45 * p_med), 1)
        enriched = dict(item)
        enriched["relevance_score"] = rel_score
        enriched["relevance_label"] = ans.get("choice")
        enriched["relevance_probs"] = {k: round(float(v), 4) for k, v in probs.items()}
        enriched["reranked_by"] = resp.get("routed_worker", target_model)
        ranked.append(enriched)

    ranked.sort(key=lambda x: (x["relevance_score"], float(x.get("lastTime") or 0)), reverse=True)
    top_items = ranked[: args.top] if args.top > 0 else ranked
    routed_models = sorted({str(x.get("reranked_by") or target_model) for x in ranked})
    return {
        "query": args.query,
        "model": target_model,
        "routed_models": routed_models,
        "evaluated": len(ranked),
        "count": len(top_items),
        "items": top_items,
    }


def cmd_ego_bridge(args: argparse.Namespace) -> dict[str, Any]:
    base = get_base_url(args.url)
    token = get_token(args.token)
    template_path = Path(__file__).resolve().parent.parent / "references" / "ego-browser-loop.mjs"
    if not template_path.is_file():
        raise ConfigError(f"错误：模板文件缺失：{template_path}")
    src = template_path.read_text(encoding="utf-8")
    rendered = (
        src.replace("__LOCAL_AI_SUITE_URL__", json.dumps(base))
        .replace("__LOCAL_AI_SUITE_TOKEN__", json.dumps(token))
    )
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
        return {"ok": True, "out": str(out_path.resolve()), "note": "已生成带本机端点的临时 ESM 助手（权限 600，请勿提交入库）"}
    sys.stdout.write(rendered)
    return {"_raw_printed": True}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Local AI Suite zero-dependency CLI")
    p.add_argument("--url", default=None, help="覆盖 LOCAL_AI_SUITE_URL")
    p.add_argument("--token", default=None, help="覆盖 LOCAL_AI_SUITE_TOKEN")
    p.add_argument("--timeout", type=float, default=None, help="覆盖单次请求超时秒数")

    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("health", help="检查网关健康与宿主机内存护栏")
    sp.set_defaults(func=cmd_health)

    sp = sub.add_parser("unload", help="主动卸载重模型")
    sp.add_argument("--model", default=None, help="只卸载指定模型，留空卸载全部")
    sp.set_defaults(func=cmd_unload)

    sp = sub.add_parser("ocr", help="RapidOCR 中文识别")
    sp.add_argument("image", help="本地图片路径")
    sp.set_defaults(func=cmd_ocr)

    sp = sub.add_parser("parse", help="OmniParser v2 控件表提取")
    sp.add_argument("image", help="本地图片路径")
    sp.add_argument("--conf", type=float, default=0.05, help="YOLO 置信度阈值（默认 0.05）")
    sp.add_argument("--caption", action="store_true", help="开启 Florence-2 图标语义描述（内存升至 2.5G）")
    sp.set_defaults(func=cmd_parse)

    sp = sub.add_parser("locate", help="Qwen3-VL-4B 目标坐标定位")
    sp.add_argument("image", help="本地图片路径")
    sp.add_argument("--target", required=True, help="目标元素自然语言描述")
    sp.set_defaults(func=cmd_locate)

    sp = sub.add_parser("chat", help="Qwen3-VL-4B 问答")
    sp.add_argument("--prompt", required=True, help="提问正文")
    sp.add_argument("--image", default=None, help="可选图片路径")
    sp.set_defaults(func=cmd_chat)

    sp = sub.add_parser("decide", help="/v1/systemone 结构化决策（默认 d3-mini）")
    sp.add_argument("--model", default=None, help="d3-mini（默认）/ d3-flash / vlx-2b")
    sp.add_argument("--state", default=None, help="待决策文本上下文")
    sp.add_argument("--image", default=None, help="可选图片路径")
    sp.add_argument("--question-name", default="decision", help="问题键名（默认 decision）")
    sp.add_argument("--choice", action="append", help="单选选项（可重复）：key=描述")
    sp.add_argument("--noul", action="append", help="二值/相关性判定（可重复）：key=描述")
    sp.add_argument("--score", action="append", help="打分项（可重复）：key=描述")
    sp.add_argument("--json-file", default=None, help="直接提交原始 SystemOne JSON 文件")
    sp.set_defaults(func=cmd_decide)

    sp = sub.add_parser("rerank-recall", help="weicoz-session-recall 阶段 3 本地重排")
    sp.add_argument("--query", required=True, help="用户原始查询句")
    sp.add_argument("--input", default=None, help="recall --json 文件路径；省略则从 stdin 读取")
    sp.add_argument("--top", type=int, default=5, help="返回前 N 条（默认 5，0 表示全返）")
    sp.add_argument("--max-candidates", type=int, default=12, help="最多评估前 N 条候选（默认 12）")
    sp.add_argument("--model", default=None, help="决策模型，留空走网关默认（d3-mini）")
    sp.set_defaults(func=cmd_rerank_recall)

    sp = sub.add_parser("ego-bridge", help="生成带本机端点的 ego-browser nodejs ESM 助手")
    sp.add_argument("--out", default=None, help="输出临时文件路径（留空直接打印到 stdout）")
    sp.set_defaults(func=cmd_ego_bridge)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        t0 = time.perf_counter()
        result = args.func(args)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not (isinstance(result, dict) and result.get("_raw_printed")):
            if isinstance(result, dict):
                result.setdefault("client_elapsed_ms", elapsed_ms)
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return EXIT_OK
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CONFIG_OR_USAGE
    except FallbackError as exc:
        print(json.dumps({"ok": False, "fallback": True, "status_code": exc.status_code, "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return EXIT_FALLBACK
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
