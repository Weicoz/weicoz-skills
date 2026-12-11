#!/usr/bin/env bash
# 一站式 Skill 管理巡检脚本（只读，不自动提交或覆盖）：
# 每次执行 Skill 管理流程时运行，统一核查：
#   1. 个人主仓（weicoz-skills）：未提交改动、三远端（origin/github/codeberg）同步差、软链漂移；
#   2. 跨设备同步仓（可选 WEICOZ_SKILL_EXTRA_HOSTS）：远端设备未提交改动或领先 origin/main 的提交；
#   3. skills-manager 备份仓：未提交/未推送改动及敏感文件（.env / *.pem / *.key）拦截；
#   4. 上游外部 Skill 更新：按 GitHub 子目录精准比对实际文件变更 + pstack 上游检查；
#   5. weicoz-skill-tiers 分层状态：漂移与未分层清单。
#
# 用法：
#   ./scripts/skill-sync-audit.sh                # 完整只读巡检
#   ./scripts/skill-sync-audit.sh --no-upstream  # 跳过联网检查外部上游更新（离线快速巡检）
#
# 环境变量：
#   WEICOZ_SKILL_EXTRA_HOSTS   可选，分号分隔的跨设备仓列表，格式 "<ssh_host>|<remote_repo_path>|<os>"
#                              例如 "my-win-pc|C:\\Users\\user\\File\\git\\weicoz-skills|win"
#   SKILL_TIERS_HOME           分层数据目录（默认 $HOME/.agents/skill-tiers）
#   SKILLS_MANAGER_HOME        skills-manager 数据目录（默认 $HOME/.skills-manager）

set -uo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd -P)"
tiers_home="${SKILL_TIERS_HOME:-$HOME/.agents/skill-tiers}"
sm_home="${SKILLS_MANAGER_HOME:-$HOME/.skills-manager}"
check_upstream=1
issues=0

while (( $# > 0 )); do
  case "$1" in
    --no-upstream) check_upstream=0 ;;
    -h|--help)
      sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      printf '未知参数: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

section() { printf '\n=== %s ===\n' "$1"; }

# 1. 个人主仓状态与远端对齐
section "1. 个人主仓 (weicoz-skills)"
dirty="$(git -C "$repo" status --short)"
if [[ -n "$dirty" ]]; then
  printf '[待提交] 主仓工作区有未提交改动：\n%s\n' "$dirty"
  issues=$((issues + 1))
else
  printf '[干净] 主仓工作区无未提交改动\n'
fi

if (( check_upstream )); then
  git -C "$repo" fetch --all --prune --quiet 2>/dev/null || printf '[警告] 主仓 git fetch 存在失败，请检查网络\n'
fi

local_head="$(git -C "$repo" rev-parse --short HEAD)"
printf '本地 main: %s\n' "$local_head"
for remote in $(git -C "$repo" remote); do
  if git -C "$repo" rev-parse --verify "refs/remotes/$remote/main" >/dev/null 2>&1; then
    ahead="$(git -C "$repo" rev-list --count "refs/remotes/$remote/main..HEAD")"
    behind="$(git -C "$repo" rev-list --count "HEAD..refs/remotes/$remote/main")"
    if (( ahead > 0 || behind > 0 )); then
      printf '[待同步] 远端 %s/main: 本地领先 %s、落后 %s\n' "$remote" "$ahead" "$behind"
      issues=$((issues + 1))
    else
      printf '[已对齐] 远端 %s/main (%s)\n' "$remote" "$local_head"
    fi
  fi
done

if [[ -x "$repo/scripts/sync-skills.sh" ]]; then
  if ! "$repo/scripts/sync-skills.sh" --check --quiet; then
    printf '[漂移] harness 软链检查未通过，请运行 ./scripts/sync-skills.sh --apply\n'
    issues=$((issues + 1))
  else
    printf '[正常] harness 软链指向主仓\n'
  fi
fi

# 2. 跨设备个人 Skill 仓库（按环境变量配置检查）
section "2. 跨设备个人 Skill 仓"
if [[ -n "${WEICOZ_SKILL_EXTRA_HOSTS:-}" ]]; then
  IFS=';' read -r -a host_specs <<< "$WEICOZ_SKILL_EXTRA_HOSTS"
  for spec in "${host_specs[@]}"; do
    [[ -n "$spec" ]] || continue
    IFS='|' read -r h rpath os_type <<< "$spec"
    printf '检查 %s (%s)...\n' "$h" "$rpath"
    if [[ "${os_type:-unix}" == "win" ]]; then
      out="$(ssh -o ConnectTimeout=6 -o BatchMode=yes "$h" "pwsh -NoProfile -Command \"git -C '$rpath' status --short --branch\"" 2>&1)"
      rc=$?
    else
      out="$(ssh -o ConnectTimeout=6 -o BatchMode=yes "$h" "git -C '$rpath' status --short --branch" 2>&1)"
      rc=$?
    fi
    if (( rc != 0 )); then
      printf '[不可达] %s: %s\n' "$h" "$(printf '%s' "$out" | head -n 1)"
    else
      printf '%s\n' "$out"
      if printf '%s' "$out" | grep -qE 'ahead |behind |^[^#]'; then
        printf '[待合并] %s 存在未提交改动或领先/落后分支，请拉取合并\n' "$h"
        issues=$((issues + 1))
      fi
    fi
  done
else
  printf '[跳过] 未设置 WEICOZ_SKILL_EXTRA_HOSTS（可在私有环境变量中配置跨设备检查）\n'
fi

# 3. skills-manager 备份仓与敏感文件检查
section "3. skills-manager 备份仓"
if command -v skills-manager-cli >/dev/null 2>&1 && [[ -d "$sm_home/skills/.git" ]]; then
  sm_secrets="$(find "$sm_home/skills" -maxdepth 3 \( -name '.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' \) ! -name '*.example' ! -name '*.sample' ! -path '*/.git/*' 2>/dev/null || true)"
  if [[ -n "$sm_secrets" ]]; then
    tracked_secrets=""
    while IFS= read -r sf; do
      [[ -n "$sf" ]] || continue
      rel="${sf#"$sm_home/skills/"}"
      if git -C "$sm_home/skills" ls-files --error-unmatch "$rel" >/dev/null 2>&1; then
        tracked_secrets+="$rel"$'\n'
      fi
    done <<< "$sm_secrets"
    if [[ -n "$tracked_secrets" ]]; then
      printf '[高危拦截] 备份仓已追踪敏感文件（提交前必须 git rm --cached）：\n%s' "$tracked_secrets"
      issues=$((issues + 1))
    fi
  fi
  sm_json="$(skills-manager-cli git status 2>/dev/null || true)"
  python3 - "$sm_json" <<'PYEOF'
import sys, json
raw = sys.argv[1]
try:
    d = json.loads(raw)
except Exception:
    print("[警告] 无法解析 skills-manager-cli git status")
    sys.exit(0)
has_changes = d.get("has_changes")
ahead = d.get("ahead", 0)
behind = d.get("behind", 0)
cnt = d.get("changed_skill_count", 0)
if has_changes or ahead or behind:
    print(f"[待同步] skills-manager 备份仓: 未提交={has_changes}({cnt}项), ahead={ahead}, behind={behind}")
    sys.exit(10)
print(f"[已对齐] skills-manager 备份仓 ({d.get('remote_url', 'local')})")
PYEOF
  if [[ $? -eq 10 ]]; then
    issues=$((issues + 1))
  fi
else
  printf '[跳过] 未检测到 skills-manager-cli 或备份仓库\n'
fi

# 4. 上游外部 Skill 更新检查
section "4. 上游外部 Skill 更新"
if (( check_upstream )); then
  pstack_script="$repo/skills/weicoz-pstack-sync/scripts/pstack_sync.py"
  if [[ -f "$pstack_script" && -f "$tiers_home/pstack-sync.json" ]]; then
    pstack_out="$(python3 "$pstack_script" 2>&1 || true)"
    printf '[pstack] %s\n' "$(printf '%s' "$pstack_out" | head -n 4 | tr '\n' ' ')"
    if printf '%s' "$pstack_out" | grep -qE '新增 [1-9]|更新 [1-9]|删除 [1-9]|\[BLOCKED\]'; then
      issues=$((issues + 1))
    fi
  fi

  if [[ -f "$sm_home/skills-manager.db" ]] && command -v gh >/dev/null 2>&1; then
    python3 - "$sm_home/skills-manager.db" <<'PYEOF'
import sys, sqlite3, subprocess, json, re, concurrent.futures

db_path = sys.argv[1]
conn = sqlite3.connect(db_path)
rows = conn.execute("""
  SELECT name, source_ref, source_ref_resolved, source_subpath, source_branch, source_revision
  FROM skills WHERE source_type IN ('git', 'skillssh')
""").fetchall()

gh_re = re.compile(r'github\.com[:/]([^/]+)/([^/.]+?)(?:\.git)?(?:/|$)')
groups = {}
for name, ref, resolved, sub, br, rev in rows:
    url = resolved or ref or ''
    if 'weicoz-skills' in url or 'pstack-claude' in url:
        continue
    m = gh_re.search(url)
    if not m or not rev:
        continue
    groups.setdefault((f"{m.group(1)}/{m.group(2)}", br or 'HEAD'), []).append((name, (sub or '').strip('/'), rev))

def check_group(item):
    (slug, br), sks = item
    p = subprocess.run(['gh', 'api', f'repos/{slug}/commits/{br}', '--jq', '.sha'], capture_output=True, text=True, timeout=15)
    if p.returncode != 0 or not p.stdout.strip():
        return []
    head_sha = p.stdout.strip()
    by_rev = {}
    for name, sub, rev in sks:
        if rev != head_sha and not head_sha.startswith(rev):
            by_rev.setdefault(rev, []).append((name, sub))
    changed = []
    for old_rev, sub_list in by_rev.items():
        cp = subprocess.run(['gh', 'api', f'repos/{slug}/compare/{old_rev}...{head_sha}', '--jq', '[.files[].filename]'], capture_output=True, text=True, timeout=15)
        if cp.returncode != 0:
            for n, s in sub_list:
                changed.append((slug, n, 'compare_err'))
            continue
        try:
            files = json.loads(cp.stdout)
        except Exception:
            files = []
        for n, s in sub_list:
            hits = files if not s else [f for f in files if f == s or f.startswith(s + '/')]
            if hits:
                changed.append((slug, n, f"{len(hits)} files"))
    return changed

found = []
with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
    for res in ex.map(check_group, groups.items()):
        found.extend(res)

if found:
    print(f"[有更新] 外部 GitHub Skill 实际子目录变更共 {len(found)} 项：")
    for slug, n, detail in sorted(found):
        print(f"  - {n} ({slug}, {detail})")
    sys.exit(10)
else:
    print("[最新] 全部已追踪外部 GitHub Skill 子目录无新增变更")
PYEOF
    if [[ $? -eq 10 ]]; then
      issues=$((issues + 1))
    fi
  fi
else
  printf '[跳过] 已传入 --no-upstream\n'
fi

# 5. 分层健康检查
section "5. weicoz-skill-tiers 分层状态"
tiers_script="$repo/skills/weicoz-skill-tiers/scripts/skill_tiers.py"
if [[ -f "$tiers_script" ]]; then
  tiers_out="$(python3 "$tiers_script" status 2>&1 || true)"
  printf '%s\n' "$tiers_out" | grep -E 'manifest：|漂移：|L3 引用缺口：|未分层'
  if printf '%s' "$tiers_out" | grep -qE '漂移：[1-9]'; then
    issues=$((issues + 1))
  fi
fi

printf '\n'
if (( issues == 0 )); then
  printf 'SKILL AUDIT OK — 无未提交改动、远端已对齐、无待拉取上游更新\n'
  exit 0
else
  printf 'SKILL AUDIT PENDING — 发现 %s 处待提交/待同步项，请按上方提示处理\n' "$issues"
  exit 1
fi
