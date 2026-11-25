#!/usr/bin/env bash
# 用法：t3-start.sh <worktree> <标题> <任务文件> [--provider <id>] [--model '<模型串>']
#        [--effort <等级，默认 max>] [--project-title <项目名，默认 worktree 目录名>] [--dry-run]
# 环境变量：T3_PROVIDER、T3_MODEL、T3_EFFORT。provider 与 model 必填，取值见本目录 t3-models.sh 与 SKILL.md。
# 步骤：拼分支守卫 → 登记项目（已登记则跳过）→ 按模型查推理选项 → thread start（带 --option，首轮就按该等级跑）→ 打印 threadId。
# 推理等级：各 provider 选项不同（DSH/Codex reasoning_effort，Antigravity thought_level），由 t3-resolve.py 按模型查；
#           写 max 而模型没有 max 时取最高一档。旧版 t3 的 thread start 没有 --option 时，退回起会话后用 t3-effort.sh 设（首轮按默认等级）。
# 并行：多个 t3-start.sh 可以同时跑；查项目与签令牌的一段用 t3-lib.sh 的目录锁串行化。
# 分支守卫：把 `git -C <worktree> branch --show-current` 的结果拼成固定开头，与任务文件合并到临时文件再派，不改原任务文件。
# --dry-run：只打印拼接后的任务内容，不登记项目、不起会话。
# stdout：倒数第二行是 threadId，末行是收尾提示（下一步要挂的 t3-wait.sh 命令）。
# 退出码：0 成功；1 起会话或设 effort 失败；3 参数或环境错误。
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=t3-lib.sh
. "$here/t3-lib.sh"

# 给要打印的命令串加安全引号：含空白或 shell 特殊字符时加引号，路径带空格也粘得回来。
# 不用 set -- 拆词，避免 zsh/bash 把含空格的路径拆成多个参数。
shq() {
  local s=$1
  case "$s" in
    *[!A-Za-z0-9/._,+@%:=-]*) : ;;
    *) printf '%s' "$s"; return ;;
  esac
  if [ "${s#*\'}" = "$s" ]; then printf "'%s'" "$s"; return; fi
  printf '"%s"' "$(printf '%s' "$s" | sed 's/[\\"$`]/\\&/g')"
}
wt="" title="" task="" ptitle="" dry=0
provider="${T3_PROVIDER:-}" model="${T3_MODEL:-}" effort="${T3_EFFORT:-max}"
while (( $# )); do
  case "$1" in
    --provider) [ $# -ge 2 ] || { echo "错误：--provider 需要 provider 实例 id。" >&2; exit 3; }; provider="$2"; shift 2 ;;
    --model) [ $# -ge 2 ] || { echo "错误：--model 需要模型串。" >&2; exit 3; }; model="$2"; shift 2 ;;
    --effort) [ $# -ge 2 ] || { echo "错误：--effort 需要等级。" >&2; exit 3; }; effort="$2"; shift 2 ;;
    --project-title) [ $# -ge 2 ] || { echo "错误：--project-title 需要项目名。" >&2; exit 3; }; ptitle="$2"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "错误：未知参数 $1" >&2; exit 3 ;;
    *) if [ -z "$wt" ]; then wt="$1"; elif [ -z "$title" ]; then title="$1"; elif [ -z "$task" ]; then task="$1"; else echo "错误：多余参数 $1" >&2; exit 3; fi; shift ;;
  esac
done
if [ -z "$wt" ] || [ -z "$title" ] || [ -z "$task" ]; then
  echo "用法：t3-start.sh <worktree> <标题> <任务文件> [--provider <id>] [--model '<模型串>'] [--dry-run]" >&2; exit 3
fi
[ -d "$wt" ] || { echo "错误：worktree 目录不存在：$wt" >&2; exit 3; }
[ -f "$task" ] || { echo "错误：找不到任务文件 ${task}。" >&2; exit 3; }
wt="$(cd "$wt" && pwd)"

# 0. 取当前分支拼分支守卫：分支必须在场，否则守卫无从校验，直接拒派
branch=$(git -C "$wt" branch --show-current 2>/dev/null) \
  || { echo "错误：$wt 不是 git worktree，无法取分支名。" >&2; exit 3; }
if [ -z "$branch" ]; then
  echo "错误：$wt 处于 detached HEAD，取不到分支名。先切到任务分支再派单。" >&2; exit 3
fi

tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/t3-start.XXXXXX") || { echo "错误：建临时目录失败。" >&2; exit 3; }
trap 'rm -rf "$tmpdir"; [ -n "${T3_LOCK_DIR:-}" ] && t3_revoke_tokens' EXIT
guard="$tmpdir/guard.md"
merged="$tmpdir/task.md"
cat > "$guard" <<EOF
## 分支守卫（派单脚本自动附加，勿删）

开工先 \`git branch --show-current\`，必须等于 \`$branch\`，不等就停下报告。
所有提交只落在该分支。
\`git add\` 只加具体文件，不用 \`-A\`。

---

EOF
cat "$guard" "$task" > "$merged" || { echo "错误：拼接任务文件失败。" >&2; exit 3; }

if [ "$dry" = 1 ]; then
  echo "分支：$branch" >&2
  echo "合并后任务文件（临时）：$merged" >&2
  echo "--- 以下为将派出的完整提示词 ---" >&2
  cat "$merged"
  exit 0
fi

if [ -z "$provider" ] || [ -z "$model" ]; then
  cat >&2 <<'EOF'
错误：未指定 provider 与 model。
配置方式（任选其一）：
  export T3_PROVIDER=<provider 实例 id>
  export T3_MODEL='<模型串>'
  t3-start.sh <worktree> <标题> <任务文件> --provider <id> --model '<模型串>'
取值：scripts/t3-models.sh 列出本机 provider 实例与用过的模型串；DSH 默认值见 SKILL.md「派单流程」。
EOF
  exit 3
fi
command -v t3 >/dev/null || { echo "错误：找不到 t3 命令，请先安装 T3 Code CLI。" >&2; exit 3; }

# 1. 取该 worktree 自己的项目 id：thread start / list 按“路径”解析时，会落到同仓库里已登记的别的 worktree，
#    所以后面一律传项目 id。add 成功就从输出取 id；已登记（add 报 AlreadyExists）就按根路径精确匹配查 id。
#    临界区：登记、查项目、查推理选项共用一个只读令牌，出临界区即吊销。
t3_lock
pid=""
if added=$(t3_call project add --title "${ptitle:-$(basename "$wt")}" "$wt" 2>/dev/null); then
  pid=$(printf '%s' "$added" | sed -n 's/^Added project \([^ ]*\) .*/\1/p' | head -1)
  echo "已登记项目：$(printf '%s' "$added" | head -1)" >&2
fi
export T3_MCP_TOKEN="$(T3_MCP_ACCESS=read-only "$here/t3-mcp.py" login 2>/dev/null)"
if [ -z "$pid" ]; then  # 已登记（add 报 AlreadyExists）：翻完所有分页按根路径找
  pid=$("$here/t3-resolve.py" project "$wt" 2>/dev/null) || pid=""
fi
eopt=""
if [ -n "$pid" ]; then
  eopt=$("$here/t3-resolve.py" effort "$provider" "$model" "$effort") || { t3_revoke_tokens; exit 3; }
fi
t3_revoke_tokens
[ -n "$pid" ] || { echo "错误：取不到 $wt 的项目 id（登记失败，或已登记但按根路径查不到）。" >&2; exit 1; }
echo "项目 id：${pid}（分支 ${branch}）" >&2

# 2. 起会话：提示词经 stdin 传入（用拼好守卫的临时文件）
at_start=0
if [ -n "$eopt" ] && command t3 --log-level none thread start --help 2>&1 | grep -q -- '--option'; then at_start=1; fi
if [ "$at_start" = 1 ]; then
  out=$(t3_call thread start --provider "$provider" --model "$model" --option "$eopt" --title "$title" --json "$pid" - < "$merged")
else
  out=$(t3_call thread start --provider "$provider" --model "$model" --title "$title" --json "$pid" - < "$merged")
fi
if [ $? -ne 0 ]; then
  echo "错误：thread start 失败。" >&2; exit 1
fi
tid=$(printf '%s\n' "$out" | python3 -I "$here/t3-json.py" thread-id) || {
  echo "错误：解析 threadId 失败。" >&2; printf '%s\n' "$out" | tail -5 >&2; exit 1; }
echo "已派 ${tid}（分支守卫：${branch}）" >&2

# 3. 推理等级：起会话时已带上就只报告；旧版 t3 传不了 --option 时，起会话后再设（首轮按默认等级）
if [ "$at_start" = 1 ]; then
  echo "${eopt}（起会话时已设，首轮生效）" >&2
elif [ -z "$eopt" ]; then
  echo "该模型没有推理等级选项，未设置" >&2
elif ! "$here/t3-effort.sh" "$tid" "$provider" "$model" "$effort" >&2; then
  echo "错误：线程已建（${tid}），但设置 ${eopt} 失败。" >&2
  echo "$tid"
  exit 1
fi
echo "$tid"
# 收尾提示：末行给可直接照抄的下一步命令，threadId 在上一行
printf '下一步马上执行：%s %s --project %s（后台运行；完成后用 t3-last.sh 读结果并验收，不得只发任务不监测）\n' \
  "$(shq "$here/t3-wait.sh")" "$tid" "$(shq "$pid")"
