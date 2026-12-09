#!/usr/bin/env python3
"""pstack_sync.py — 无克隆增量同步上游 pstack-claude 技能集。

特性：
- 零 git clone：单次调用 GitHub Git Trees API 按每个 skill 目录的 tree SHA 精确判断增/改/删；
- 冲突保护：默认跳过 tdd、重命名 teach -> pstack-teach；与非 pstack 已装 skill / L1 / 其他 Hub 撞名即阻断；
- 双轨分层：仅安全单兵利器入 L2（默认 blast-radius / statechart / deslop），其余入 weicoz-hub-pstack（L3）并挂 stub_preamble；
- 配置外置：预设名、仓库、跳过与重命名映射均支持配置文件与环境变量，公开代码零私有硬编码；
- 安全幂等：默认 dry-run，显式 --apply 才写盘；写入 manifest 前自动备份并跑 plan 预演，失败回滚；全流程成功后原子写回 pstack-sync.json。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_REPO = "michael-denyer/pstack-claude"
DEFAULT_BRANCH = "main"
DEFAULT_SKILLS_PREFIX = "plugins/pstack/skills/"
DEFAULT_AGENTS_PREFIX = "plugins/pstack/agents/"
DEFAULT_HUB_NAME = "weicoz-hub-pstack"
DEFAULT_PREAMBLE_REL = "preambles/pstack.md"
DEFAULT_SKIP = ["tdd"]
DEFAULT_RENAME = {"teach": "pstack-teach"}

DEFAULT_L2_SKILLS: dict[str, str] = {
    "blast-radius": "改动代码前评估调用链与波及影响面；重构或高风险变更前用（pstack）",
    "statechart": "把复杂状态机、流程分支或并发不变量建模并形式化校验（产物与 Lake 副本放仓库外 scratch 目录，pstack）",
    "deslop": "提交前清理分支 diff 中的 AI 味代码、冗余注释与多余防御（只改工作区、不提交不推送，pstack）",
}

DEFAULT_HUB_DESCRIPTION = (
    "pstack（Poteto）工程技能集索引：仅在用户显式点名 pstack、poteto 或具体 pstack skill 名时使用，"
    "不得拦截常规工程路由。首推入口 poteto-mode，另含 arena、thermos、no-comments、make-pr-easy-to-review、pstack-teach 与 24 条工程原则。"
)

DEFAULT_HUB_INTRO = (
    "本 Hub 收纳 `michael-denyer/pstack-claude`（零 Cursor 残留，原生适配多端）的 L3 手动调用技能。\n"
    "- 整段会话切换 Poteto 全套工程风格：直接调用 `poteto-mode`（`~/.agents/skill-tiers/generated/poteto-mode/SKILL.md`）。\n"
    "- 3 个零依赖单兵利器已放 L2 可直接触发：`blast-radius`、`statechart`、`deslop`（`make-pr-easy-to-review` 已归入本 Hub 受前置护栏约束）。\n"
    "- 本机已跳过 pstack 版 `tdd`（复用常驻 `tdd`）；pstack 源码讲解器已更名为 `pstack-teach`；检查或拉取上游更新请调用 `weicoz-pstack-sync`。"
)

KNOWN_PSTACK_AGENTS = {
    "pstack:poteto-agent",
    "pstack:comment-sicko",
    "pstack:thermo-nuclear-review-subagent",
    "pstack:thermo-nuclear-code-quality-review-subagent",
}


class SyncBlockedError(RuntimeError):
    """同步遇到阻断性安全校验失败。"""


@dataclass
class SyncConfig:
    tiers_home: Path
    skills_manager_home: Path
    skill_tiers_script: Path
    repo: str = DEFAULT_REPO
    branch: str = DEFAULT_BRANCH
    skills_prefix: str = DEFAULT_SKILLS_PREFIX
    agents_prefix: str = DEFAULT_AGENTS_PREFIX
    hub_name: str = DEFAULT_HUB_NAME
    preamble_rel: str = DEFAULT_PREAMBLE_REL
    presets: list[str] = field(default_factory=list)
    skip: set[str] = field(default_factory=lambda: set(DEFAULT_SKIP))
    rename: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_RENAME))
    l2_skills: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_L2_SKILLS))
    hub_description: str = DEFAULT_HUB_DESCRIPTION
    hub_intro: str = DEFAULT_HUB_INTRO

    @property
    def manifest_path(self) -> Path:
        return self.tiers_home / "manifest.json"

    @property
    def state_path(self) -> Path:
        return self.tiers_home / "pstack-sync.json"

    @property
    def agents_dir(self) -> Path:
        return self.tiers_home / "pstack-agents"

    @property
    def library_skills_dir(self) -> Path:
        return self.skills_manager_home / "skills"


@dataclass
class SyncPlan:
    target_up: dict[str, str]
    to_add: list[tuple[str, str]]
    to_update: list[tuple[str, str]]
    to_remove: list[tuple[str, str]]
    collisions: list[str]


def resolve_skill_tiers_script(home: Path, tiers_home: Path, env: dict[str, str]) -> Path:
    explicit = env.get("SKILL_TIERS_SCRIPT", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    candidates = [
        (home / ".agents" / "skills" / "weicoz-skill-tiers").resolve() / "scripts" / "skill_tiers.py",
        (tiers_home / "library" / "weicoz-skill-tiers").resolve() / "scripts" / "skill_tiers.py",
        Path(__file__).resolve().parents[2] / "weicoz-skill-tiers" / "scripts" / "skill_tiers.py",
    ]
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def load_config(
    *,
    env: dict[str, str] | None = None,
    home: Path | None = None,
    config_file: Path | None = None,
    cli_overrides: dict[str, Any] | None = None,
) -> SyncConfig:
    env_map = dict(os.environ if env is None else env)
    home_dir = Path.home() if home is None else home
    overrides = cli_overrides or {}

    tiers_raw = overrides.get("tiers_home") or env_map.get("SKILL_TIERS_HOME") or str(home_dir / ".agents" / "skill-tiers")
    tiers_home = Path(tiers_raw).expanduser()

    sm_raw = overrides.get("skills_manager_home") or env_map.get("SKILLS_MANAGER_HOME") or str(home_dir / ".skills-manager")
    skills_manager_home = Path(sm_raw).expanduser()

    cfg_path = config_file
    if cfg_path is None:
        env_cfg = env_map.get("PSTACK_SYNC_CONFIG", "").strip()
        cfg_path = Path(env_cfg).expanduser() if env_cfg else (tiers_home / "pstack-sync.config.json")

    file_data: dict[str, Any] = {}
    if cfg_path.exists():
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise SyncBlockedError(f"配置文件格式无效（必须为 JSON 对象）：{cfg_path}")
        file_data = loaded

    presets: list[str] = []
    if isinstance(file_data.get("presets"), list):
        presets = [str(p).strip() for p in file_data["presets"] if str(p).strip()]
    if env_map.get("PSTACK_SYNC_PRESETS", "").strip():
        presets = [p.strip() for p in env_map["PSTACK_SYNC_PRESETS"].split(",") if p.strip()]

    repo = (
        overrides.get("repo")
        or env_map.get("PSTACK_SYNC_REPO", "").strip()
        or str(file_data.get("repo", "")).strip()
        or DEFAULT_REPO
    )
    branch = (
        overrides.get("branch")
        or env_map.get("PSTACK_SYNC_BRANCH", "").strip()
        or str(file_data.get("branch", "")).strip()
        or DEFAULT_BRANCH
    )

    skip = set(file_data.get("skip", DEFAULT_SKIP))
    rename = {str(k): str(v) for k, v in dict(file_data.get("rename", DEFAULT_RENAME)).items()}
    l2_skills = {str(k): str(v) for k, v in dict(file_data.get("l2_skills", DEFAULT_L2_SKILLS)).items()}

    return SyncConfig(
        tiers_home=tiers_home,
        skills_manager_home=skills_manager_home,
        skill_tiers_script=resolve_skill_tiers_script(home_dir, tiers_home, env_map),
        repo=repo,
        branch=branch,
        skills_prefix=str(file_data.get("skills_prefix", DEFAULT_SKILLS_PREFIX)),
        agents_prefix=str(file_data.get("agents_prefix", DEFAULT_AGENTS_PREFIX)),
        hub_name=str(file_data.get("hub_name", DEFAULT_HUB_NAME)),
        preamble_rel=str(file_data.get("preamble_rel", DEFAULT_PREAMBLE_REL)),
        presets=presets,
        skip=skip,
        rename=rename,
        l2_skills=l2_skills,
        hub_description=str(file_data.get("hub_description", DEFAULT_HUB_DESCRIPTION)),
        hub_intro=str(file_data.get("hub_intro", DEFAULT_HUB_INTRO)),
    )


def run(cmd: list[str], *, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, capture_output=capture, text=True)


def gh_json(endpoint: str) -> Any:
    r = run(["gh", "api", endpoint])
    return json.loads(r.stdout)


def is_pstack_source(rec: dict[str, Any], repo: str = DEFAULT_REPO) -> bool:
    repo_name = repo.split("/")[-1].lower()
    blob = " ".join(
        [
            str(rec.get("source_ref", "")),
            str(rec.get("source_ref_resolved", "")),
            " ".join(rec.get("tags", []) or []),
        ]
    ).lower()
    return repo_name in blob or "pstack-claude" in blob


def parse_tree_snapshot(
    tree_resp: dict[str, Any],
    *,
    skills_prefix: str = DEFAULT_SKILLS_PREFIX,
    agents_prefix: str = DEFAULT_AGENTS_PREFIX,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """解析 GitHub Git Trees API 响应，返回 (skill_shas, agent_shas, other_shas)。"""
    if tree_resp.get("truncated"):
        raise SyncBlockedError("GitHub Git Trees API 返回 truncated=true，无法保证完整快照，已阻断。")

    root_prefix = skills_prefix.split("skills/")[0] if "skills/" in skills_prefix else ""
    skill_shas: dict[str, str] = {}
    agent_shas: dict[str, str] = {}
    other_shas: dict[str, str] = {}

    for entry in tree_resp.get("tree", []):
        path = str(entry.get("path", ""))
        mode = str(entry.get("mode", ""))
        etype = str(entry.get("type", ""))
        if root_prefix and not path.startswith(root_prefix):
            continue
        if mode in ("120000", "160000"):
            raise SyncBlockedError(f"上游检测到 symlink 或 submodule（{path}, mode={mode}），已阻断。")
        if path.startswith(skills_prefix):
            rest = path[len(skills_prefix) :]
            if "/" not in rest and etype == "tree":
                skill_shas[rest] = str(entry["sha"])
        elif path.startswith(agents_prefix):
            rest = path[len(agents_prefix) :]
            if "/" not in rest and etype == "blob" and rest.endswith(".md"):
                agent_shas[rest] = str(entry["sha"])
        elif etype == "blob":
            other_shas[path] = str(entry["sha"])

    return skill_shas, agent_shas, other_shas


def fetch_upstream_snapshot(cfg: SyncConfig) -> tuple[str, dict[str, str], dict[str, str], dict[str, str]]:
    commit = gh_json(f"repos/{cfg.repo}/commits/{cfg.branch}")
    head_sha = str(commit["sha"])
    tree_resp = gh_json(f"repos/{cfg.repo}/git/trees/{head_sha}?recursive=1")
    skill_shas, agent_shas, other_shas = parse_tree_snapshot(
        tree_resp,
        skills_prefix=cfg.skills_prefix,
        agents_prefix=cfg.agents_prefix,
    )
    return head_sha, skill_shas, agent_shas, other_shas


def get_enabled_agents() -> list[str]:
    r = run(["skills-manager-cli", "agents", "list", "--json"])
    items = json.loads(r.stdout)
    return [a["key"] for a in items if a.get("installed") and a.get("enabled")]


def get_installed_skills() -> dict[str, dict[str, Any]]:
    r = run(["skills-manager-cli", "skills", "list", "--json"])
    data = json.loads(r.stdout)
    items = data if isinstance(data, list) else data.get("skills", data.get("items", []))
    out: dict[str, dict[str, Any]] = {}
    for s in items:
        p = s.get("path") or s.get("central_path") or ""
        key = Path(p).name if p else str(s["name"])
        out[key] = s
    return out


def compute_sync_plan(
    cfg: SyncConfig,
    *,
    up_skills: dict[str, str],
    prev_skills: dict[str, str],
    installed: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    only_set: set[str] | None = None,
    force: bool = False,
) -> SyncPlan:
    target_up: dict[str, str] = {}
    for u_name, sha in sorted(up_skills.items()):
        if u_name in cfg.skip:
            continue
        if only_set is not None and u_name not in only_set:
            continue
        target_up[u_name] = sha

    existing_l1 = set(manifest.get("l1", []))
    existing_l2 = dict(manifest.get("l2", {}))
    existing_hubs = dict(manifest.get("hubs", {}))
    other_hub_skills: set[str] = set()
    for h_name, h_spec in existing_hubs.items():
        if h_name != cfg.hub_name:
            other_hub_skills.update(h_spec.get("skills", {}).keys())

    collisions: list[str] = []
    for u_name in target_up:
        l_name = cfg.rename.get(u_name, u_name)
        is_managed_pstack = l_name in installed and is_pstack_source(installed[l_name], cfg.repo)
        if l_name in existing_l1 or l_name in other_hub_skills or l_name in existing_hubs:
            collisions.append(f"{u_name}->{l_name}（与 manifest 其他层级/Hub 重名）")
        elif l_name in existing_l2 and l_name not in cfg.l2_skills and not is_managed_pstack:
            collisions.append(f"{u_name}->{l_name}（与现有非 pstack L2 重名）")
        elif l_name in installed and not is_managed_pstack:
            collisions.append(f"{u_name}->{l_name}（与现有非 pstack 已装 skill 撞名）")

    to_add: list[tuple[str, str]] = []
    to_update: list[tuple[str, str]] = []
    to_remove: list[tuple[str, str]] = []

    for u_name, sha in target_up.items():
        l_name = cfg.rename.get(u_name, u_name)
        if l_name not in installed:
            to_add.append((u_name, l_name))
        elif prev_skills.get(u_name) != sha or force:
            to_update.append((u_name, l_name))

    if only_set is None:
        for u_name in sorted(prev_skills):
            if u_name not in target_up and u_name not in cfg.skip:
                l_name = cfg.rename.get(u_name, u_name)
                if l_name in installed and is_pstack_source(installed[l_name], cfg.repo):
                    to_remove.append((u_name, l_name))

    return SyncPlan(
        target_up=target_up,
        to_add=to_add,
        to_update=to_update,
        to_remove=to_remove,
        collisions=collisions,
    )


def extract_short_desc_from_markdown(text: str, fallback_name: str) -> str:
    desc = ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            m = re.search(r"^description:\s*(.*?)(?=^\w[\w-]*:|\Z)", parts[1], re.S | re.M)
            if m:
                desc = re.sub(r"\s+", " ", m.group(1)).strip(" >|\"'")
    if not desc:
        desc = f"pstack {fallback_name} 技能"
    return (desc[:88] + "…") if len(desc) > 90 else desc


def fetch_skill_short_desc(cfg: SyncConfig, upstream_name: str, local_name: str) -> str:
    local_file = cfg.library_skills_dir / local_name / "SKILL.md"
    if local_file.exists():
        text = local_file.read_text(encoding="utf-8", errors="ignore")
        return extract_short_desc_from_markdown(text, upstream_name)
    try:
        resp = gh_json(f"repos/{cfg.repo}/contents/{cfg.skills_prefix}{upstream_name}/SKILL.md")
        text = base64.b64decode(resp["content"]).decode("utf-8", "ignore")
        return extract_short_desc_from_markdown(text, upstream_name)
    except Exception:
        return f"pstack {upstream_name} 技能"


def update_manifest_data(
    cfg: SyncConfig,
    manifest: dict[str, Any],
    *,
    target_up: dict[str, str],
    to_remove: list[tuple[str, str]],
    desc_resolver: Any,
) -> dict[str, Any]:
    """返回更新后的 manifest 副本：保持 L2 严格受控、非 L2 的 pstack 项自动归入 Hub L3。"""
    updated = json.loads(json.dumps(manifest))
    existing_l2 = dict(updated.get("l2", {}))
    existing_hubs = dict(updated.get("hubs", {}))
    hub_skills = dict(existing_hubs.get(cfg.hub_name, {}).get("skills", {}))

    for _, l_name in to_remove:
        existing_l2.pop(l_name, None)
        hub_skills.pop(l_name, None)

    for u_name in sorted(target_up):
        l_name = cfg.rename.get(u_name, u_name)
        if l_name in cfg.l2_skills:
            existing_l2[l_name] = cfg.l2_skills[l_name]
            hub_skills.pop(l_name, None)
        else:
            # 若该 pstack skill 曾位于 L2（例如 make-pr-easy-to-review 降级回 L3），自动降回 Hub
            existing_l2.pop(l_name, None)
            if l_name not in hub_skills:
                hub_skills[l_name] = desc_resolver(u_name, l_name)

    updated["l2"] = existing_l2
    updated.setdefault("hubs", {})[cfg.hub_name] = {
        "description": cfg.hub_description,
        "intro": cfg.hub_intro,
        "stub_preamble": cfg.preamble_rel,
        "see_also": sorted(k for k in cfg.l2_skills if k in existing_l2),
        "skills": dict(sorted(hub_skills.items())),
    }
    return updated


def sync_agents(cfg: SyncConfig, agent_shas: dict[str, str], prev_agents: dict[str, str], apply: bool) -> list[str]:
    changed = [
        name
        for name, sha in sorted(agent_shas.items())
        if prev_agents.get(name) != sha or not (cfg.agents_dir / name).exists()
    ]
    removed = [name for name in sorted(prev_agents) if name not in agent_shas]
    if not apply:
        return [f"agent update: {n}" for n in changed] + [f"agent remove: {n}" for n in removed]
    cfg.agents_dir.mkdir(parents=True, exist_ok=True)
    for name in changed:
        resp = gh_json(f"repos/{cfg.repo}/contents/{cfg.agents_prefix}{name}")
        content = base64.b64decode(resp["content"]).decode("utf-8")
        (cfg.agents_dir / name).write_text(content, encoding="utf-8")
    for name in removed:
        p = cfg.agents_dir / name
        if p.exists():
            p.unlink()
    return [f"agent updated: {n}" for n in changed] + [f"agent removed: {n}" for n in removed]


def audit_pstack_refs(cfg: SyncConfig, managed_local_names: list[str]) -> list[str]:
    findings: list[str] = []
    lib_root = cfg.library_skills_dir
    pat = re.compile(r"(\.\./[\w-]+/|pstack:[\w-]+|CLAUDE_PLUGIN_ROOT|plugins/pstack/)")
    known_local = set(managed_local_names) | set(cfg.skip)
    for name in sorted(managed_local_names):
        sf = lib_root / name / "SKILL.md"
        if not sf.exists():
            continue
        text = sf.read_text(encoding="utf-8", errors="ignore")
        for m in pat.finditer(text):
            tok = m.group(1)
            if tok.startswith("../"):
                ref = tok[3:-1]
                mapped = cfg.rename.get(ref, ref)
                if mapped not in known_local:
                    findings.append(f"{name}: 未知相对引用 {tok}")
            elif tok.startswith("pstack:"):
                if tok not in KNOWN_PSTACK_AGENTS:
                    findings.append(f"{name}: 未知子代理引用 {tok}")
            elif tok == "CLAUDE_PLUGIN_ROOT":
                findings.append(f"{name}: 含 CLAUDE_PLUGIN_ROOT")
    return findings


def die(msg: str) -> None:
    print(f"[BLOCKED] {msg}", file=sys.stderr)
    sys.exit(2)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="无克隆增量同步上游 pstack-claude 技能集")
    ap.add_argument("--apply", action="store_true", help="执行实际安装/更新/删除（默认 dry-run）")
    ap.add_argument("--force", action="store_true", help="即使上游 HEAD SHA 未变也强制重新核对")
    ap.add_argument("--only", help="仅同步指定上游 skill 名（逗号分隔，不写入全局 head_sha）")
    ap.add_argument("--allow-non-skill-changes", action="store_true", help="允许 plugins/pstack 非 skills/agents 目录变更")
    ap.add_argument("--config", type=Path, help="私有 JSON 配置文件路径")
    ap.add_argument("--repo", help="覆盖上游仓库 owner/repo")
    ap.add_argument("--branch", help="覆盖上游分支")
    ap.add_argument("--tiers-home", help="覆盖 SKILL_TIERS_HOME")
    ap.add_argument("--skills-manager-home", help="覆盖 SKILLS_MANAGER_HOME")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(
            config_file=args.config,
            cli_overrides={
                "repo": args.repo,
                "branch": args.branch,
                "tiers_home": args.tiers_home,
                "skills_manager_home": args.skills_manager_home,
            },
        )
    except SyncBlockedError as exc:
        die(str(exc))

    if not cfg.manifest_path.exists():
        die(f"未找到分层 manifest：{cfg.manifest_path}，请先初始化 weicoz-skill-tiers。")

    state = json.loads(cfg.state_path.read_text(encoding="utf-8")) if cfg.state_path.exists() else {}
    only_set = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None

    try:
        head_sha, up_skills, up_agents, up_other = fetch_upstream_snapshot(cfg)
    except SyncBlockedError as exc:
        die(str(exc))

    print(f"上游 {cfg.repo}@{cfg.branch} HEAD: {head_sha[:12]}（skills={len(up_skills)}, agents={len(up_agents)}）")

    if not args.force and not only_set and state.get("head_sha") == head_sha:
        print("上游 SHA 未变化，跳过同步（如需强检请加 --force）。")
        return

    prev_other = state.get("other_shas") or {}
    if prev_other and up_other != prev_other and not args.allow_non_skill_changes:
        diff_keys = sorted(
            set(up_other) ^ set(prev_other)
            | {k for k in up_other if prev_other.get(k) != up_other[k]}
        )
        die(
            f"检测到上游非 skills/agents 文件变更（{len(diff_keys)} 项，如 {diff_keys[:5]}），"
            "请人工确认是否影响工具映射后再传 --allow-non-skill-changes。"
        )

    installed = get_installed_skills()
    manifest = json.loads(cfg.manifest_path.read_text(encoding="utf-8"))
    prev_skills: dict[str, str] = dict(state.get("skills", {}))

    plan = compute_sync_plan(
        cfg,
        up_skills=up_skills,
        prev_skills=prev_skills,
        installed=installed,
        manifest=manifest,
        only_set=only_set,
        force=args.force,
    )
    if plan.collisions:
        die("发现撞名风险，已停止：\n  - " + "\n  - ".join(plan.collisions))

    agent_ops = sync_agents(cfg, up_agents, state.get("agents", {}), apply=False)
    print(
        f"同步计划（{'APPLY' if args.apply else 'DRY-RUN'}）："
        f"新增 {len(plan.to_add)}，更新 {len(plan.to_update)}，删除 {len(plan.to_remove)}，代理参考变更 {len(agent_ops)}"
    )
    if plan.to_add:
        print("  新增:", ", ".join(f"{u}->{l}" if u != l else l for u, l in plan.to_add[:20]) + (" ..." if len(plan.to_add) > 20 else ""))
    if plan.to_update:
        print("  更新:", ", ".join(l for _, l in plan.to_update[:20]) + (" ..." if len(plan.to_update) > 20 else ""))
    if plan.to_remove:
        print("  删除:", ", ".join(l for _, l in plan.to_remove))
    if agent_ops:
        print("  代理:", "; ".join(agent_ops))

    if not args.apply:
        print("[DRY-RUN] 未修改任何文件。确认无误后请加 --apply 执行。")
        return

    enabled_agents = get_enabled_agents()
    print(f"目标部署 agents ({len(enabled_agents)}): {', '.join(enabled_agents)}")

    # 1. 同步代理参考文档
    sync_agents(cfg, up_agents, state.get("agents", {}), apply=True)

    # 2. 处理新增并批量加入预设与全端部署
    newly_added_local: list[str] = []
    for idx, (u_name, l_name) in enumerate(plan.to_add, 1):
        url = f"https://github.com/{cfg.repo}/tree/{cfg.branch}/{cfg.skills_prefix}{u_name}"
        cmd = ["skills-manager-cli", "skills", "install", url, "--git"]
        if l_name != u_name:
            cmd.extend(["--name", l_name])
        print(f"  [{idx}/{len(plan.to_add)}] install {l_name} <- {u_name}", flush=True)
        run(cmd)
        newly_added_local.append(l_name)

    agents_skills_dir = Path.home() / ".agents" / "skills"
    all_target_local = [cfg.rename.get(u_name, u_name) for u_name in plan.target_up]
    need_deploy = sorted(
        set(newly_added_local)
        | {
            l_name
            for l_name in all_target_local
            if l_name in installed
            and not (agents_skills_dir / l_name).exists()
            and not (agents_skills_dir / l_name).is_symlink()
        }
    )
    if need_deploy:
        if cfg.presets:
            print(f"批量加入 {len(cfg.presets)} 个预设（共 {len(need_deploy)} 项）...", flush=True)
            for preset in cfg.presets:
                run(["skills-manager-cli", "presets", "add-skill", preset, *need_deploy])
        else:
            print("未配置 PSTACK_SYNC_PRESETS / config.presets，跳过 presets 写入。", flush=True)
        print(f"批量部署至 {len(enabled_agents)} 个 agents（共 {len(need_deploy)} 项）...", flush=True)
        for ag in enabled_agents:
            run(["skills-manager-cli", "skills", "deploy", "--agent", ag, *need_deploy])

    # 3. 增量更新 tree SHA 变动的 skill
    for idx, (_, l_name) in enumerate(plan.to_update, 1):
        print(f"  [{idx}/{len(plan.to_update)}] update {l_name}", flush=True)
        run(["skills-manager-cli", "skills", "update", l_name])

    # 4. 备份 manifest 并更新分层定义
    bak = cfg.tiers_home / f"manifest.json.bak.pstack-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(cfg.manifest_path, bak)
    print(f"已备份 manifest: {bak}")

    updated_manifest = update_manifest_data(
        cfg,
        manifest,
        target_up=plan.target_up,
        to_remove=plan.to_remove,
        desc_resolver=lambda u, l: fetch_skill_short_desc(cfg, u, l),
    )

    tmp_m = cfg.manifest_path.with_suffix(".json.tmp")
    tmp_m.write_text(json.dumps(updated_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_m, cfg.manifest_path)

    plan_res = run(["python3", str(cfg.skill_tiers_script), "plan"], check=False)
    if plan_res.returncode != 0:
        shutil.copy2(bak, cfg.manifest_path)
        die(f"skill_tiers.py plan 失败，已还原 manifest：\n{plan_res.stdout}\n{plan_res.stderr}")

    apply_res = run(["python3", str(cfg.skill_tiers_script), "apply"])
    print(apply_res.stdout.strip())

    # 5. 移除上游已删除条目后再补跑一次 apply 清理悬空 library/generated
    if plan.to_remove:
        for _, l_name in plan.to_remove:
            print(f"  remove {l_name}")
            run(["skills-manager-cli", "skills", "remove", "-y", l_name])
        apply_res2 = run(["python3", str(cfg.skill_tiers_script), "apply"])
        print(apply_res2.stdout.strip())

    # 6. deps 与跨文件引用审计
    deps_res = run(["python3", str(cfg.skill_tiers_script), "deps"], check=False)
    print("=== weicoz-skill-tiers deps ===")
    print(deps_res.stdout.strip())

    hub_skills = updated_manifest.get("hubs", {}).get(cfg.hub_name, {}).get("skills", {})
    existing_l2 = updated_manifest.get("l2", {})
    all_managed_local = sorted(set(hub_skills.keys()) | {k for k in cfg.l2_skills if k in existing_l2})
    ref_findings = audit_pstack_refs(cfg, all_managed_local)
    if ref_findings:
        print("=== 跨文件引用审计提醒 ===")
        for f in ref_findings[:25]:
            print("  -", f)
    else:
        print("跨文件引用审计：0 异常")

    # 7. 原子写回状态文件
    new_skills_state = dict(prev_skills)
    for u_name, sha in plan.target_up.items():
        new_skills_state[u_name] = sha
    for u_name, _ in plan.to_remove:
        new_skills_state.pop(u_name, None)

    new_state = {
        "repo": cfg.repo,
        "branch": cfg.branch,
        "head_sha": head_sha if only_set is None else state.get("head_sha"),
        "synced_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "skip": sorted(cfg.skip),
        "rename": cfg.rename,
        "agents": up_agents,
        "other_shas": up_other if only_set is None else state.get("other_shas", {}),
        "skills": new_skills_state,
    }
    tmp_s = cfg.state_path.with_suffix(".json.tmp")
    tmp_s.write_text(json.dumps(new_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_s, cfg.state_path)
    print(f"同步完成，状态已原子写入 {cfg.state_path}")


if __name__ == "__main__":
    main()
