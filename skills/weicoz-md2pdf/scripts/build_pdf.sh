#!/usr/bin/env bash
# Markdown → PDF，固定 A4 排版。一条命令出成品，不做交互。
#
# 用法：
#   build_pdf.sh <input.md> [output.pdf] [--keep-html] [--css PATH]
#
# - output.pdf 省略时与 markdown 同目录同名。
# - --keep-html 把中间 HTML 留在 PDF 旁边，便于排查排版。
# - --css 换一套样式（默认 references/style.css）。
# - Chrome 路径可用 CHROME_BIN 指定。

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

usage() {
  cat <<'EOF'
用法: build_pdf.sh <input.md> [output.pdf] [--keep-html] [--css PATH]

把 Markdown 转成固定 A4 排版的 PDF。
  output.pdf   省略时输出到 markdown 同目录同名文件
  --keep-html  保留中间 HTML
  --css PATH   指定样式文件，默认 references/style.css
  CHROME_BIN   指定 Chrome/Chromium 可执行文件
EOF
}

md=""; out=""; keep_html=0; css=""
while (( $# > 0 )); do
  case "$1" in
    --keep-html) keep_html=1; shift ;;
    --css) css="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *)
      if [[ -z "$md" ]]; then md="$1"
      elif [[ -z "$out" ]]; then out="$1"
      else printf '多余参数: %s\n' "$1" >&2; exit 2
      fi
      shift ;;
  esac
done

[[ -n "$md" ]] || { usage; exit 2; }
[[ -f "$md" ]] || { printf '找不到文件: %s\n' "$md" >&2; exit 1; }
md_abs="$(cd "$(dirname "$md")" && pwd -P)/$(basename "$md")"
[[ -n "$out" ]] || out="${md_abs%.*}.pdf"
case "$out" in /*) ;; *) out="$(pwd)/$out" ;; esac

find_chrome() {
  local candidates=() c name
  [[ -n "${CHROME_BIN:-}" ]] && candidates+=("$CHROME_BIN")
  candidates+=(
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    "/Applications/Chromium.app/Contents/MacOS/Chromium"
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
  )
  for name in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge; do
    if command -v "$name" >/dev/null 2>&1; then candidates+=("$(command -v "$name")"); fi
  done
  for c in "${candidates[@]}"; do
    if [[ -x "$c" ]]; then printf '%s' "$c"; return 0; fi
  done
  return 1
}

chrome="$(find_chrome)" || {
  printf '找不到 Chrome / Chromium。装一个，或用 CHROME_BIN=/path/to/chrome 指定。\n' >&2
  exit 3
}

work="$(mktemp -d "${TMPDIR:-/tmp}/md2pdf.XXXXXX")"
trap 'rm -rf "$work"' EXIT
html="$work/doc.html"

py_args=("$md_abs" "$html")
[[ -n "$css" ]] && py_args+=(--css "$css")
python3 "$script_dir/md2html.py" "${py_args[@]}"

if ! "$chrome" --headless=new --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="$out" "file://$html" 2>"$work/chrome.log"; then
  printf 'Chrome 打印失败：\n' >&2
  tail -20 "$work/chrome.log" >&2
  exit 4
fi
[[ -s "$out" ]] || { printf 'PDF 没有生成: %s\n' "$out" >&2; exit 4; }

(( keep_html )) && cp "$html" "${out%.*}.html"

pages="$(pdfinfo "$out" 2>/dev/null | awk '/^Pages:/{print $2}' || true)"
size="$(wc -c < "$out" | tr -d ' ')"
printf 'PDF: %s\n页数: %s   大小: %s 字节\n' "$out" "${pages:-?}" "$size"

if command -v pdffonts >/dev/null 2>&1; then
  fonts="$(pdffonts "$out" 2>/dev/null || true)"
  if [[ -n "$fonts" ]]; then
    printf '%s\n' "$fonts" | sed -n '1,6p'
    if ! printf '%s' "$fonts" | grep -qE 'yes[[:space:]]+yes[[:space:]]+yes'; then
      printf '警告：字体疑似未嵌入，中文可能是方块。确认 style.css 里是 Heiti SC / Songti SC。\n' >&2
      exit 5
    fi
  fi
fi

printf '校验建议：pdftoppm -f 1 -l 1 -r 100 -png "%s" /tmp/chk 后看首页\n' "$out"
