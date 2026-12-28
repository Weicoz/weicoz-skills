#!/usr/bin/env bash
# 跨家审查：ocr delegate 选文件与规则（不调用 LLM），agy（Gemini）只读材料出发现。
# 用法：agy-cross-review.sh <仓库> [--from A [--to B] | --commit SHA] [--background-file 路径] [--deep]
# 输出：stdout 为 agy 的 JSON 结果（含 structured_output.findings）；失败时非 0 退出并在 stderr 给原因。
set -euo pipefail
repo=${1:?缺少仓库路径}; shift
from="" to="" commit="" bg="" deep=0
while [ $# -gt 0 ]; do
  case "$1" in
    --from) from=$2; shift 2 ;;
    --to) to=$2; shift 2 ;;
    --commit) commit=$2; shift 2 ;;
    --background-file) bg=$2; shift 2 ;;
    --deep) deep=1; shift ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done
for c in ocr agy git; do command -v "$c" >/dev/null || { echo "缺少命令：$c" >&2; exit 3; }; done
if [ "$deep" -eq 1 ]; then
  model=${WEICOZ_CR_AGY_DEEP_MODEL:-gemini-4-neon-medium}
else
  model=${WEICOZ_CR_AGY_MODEL:-gemini-helium-medium}
fi
timeout=${WEICOZ_CR_AGY_TIMEOUT:-600s}
here=$(cd "$(dirname "$0")" && pwd)
cd "$repo"
if [ -n "$commit" ]; then rng=(--commit "$commit"); diffr="$commit~1..$commit"
elif [ -n "$from" ]; then rng=(--from "$from"); [ -n "$to" ] && rng+=(--to "$to"); diffr="$from..${to:-HEAD}"
else rng=(); diffr="HEAD"; fi
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
ocr delegate preview --repo . ${rng[@]+"${rng[@]}"} > "$tmp/preview.md" 2>/dev/null
# 只取可审查文件（预览里被删除线划掉的是 ocr 排除项）
files=()
while IFS= read -r f; do files+=("$f"); done < <(sed -nE 's/^  - `([^`]+)`.*/\1/p' "$tmp/preview.md")
[ ${#files[@]} -gt 0 ] || { echo '{"status":"SUCCESS","structured_output":{"findings":[]},"note":"ocr 无可审查文件"}'; exit 0; }
ocr delegate rule --repo . ${rng[@]+"${rng[@]}"} "${files[@]}" > "$tmp/rules.md" 2>/dev/null || : > "$tmp/rules.md"
git diff -U3 $diffr -- "${files[@]}" > "$tmp/diff.patch"
{
  echo "你是只读代码审查者。只依据下面的范围、规则、需求与 diff 找问题，不运行命令、不改文件。"
  echo "只报本次改动引入、写得出触发条件的问题；不报风格偏好和改动之外的旧问题。用中文。"
  if [ -n "$bg" ] && [ -f "$bg" ]; then echo; echo "## 需求"; cat "$bg"; fi
  echo; echo "## 范围"; cat "$tmp/preview.md"
  echo; echo "## 规则"; cat "$tmp/rules.md"
  echo; echo "## Diff"; cat "$tmp/diff.patch"
} > "$tmp/prompt.md"
# --sandbox 限制终端；材料已全部内联，agy 不需要工具
agy -p "$(cat "$tmp/prompt.md")" --model "$model" --sandbox --disable-slash-commands \
  --output-format json --json-schema "$here/agy-findings.schema.json" --print-timeout "$timeout"
