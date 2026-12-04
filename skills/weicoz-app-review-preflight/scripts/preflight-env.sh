#!/usr/bin/env bash
# App Store & 应用宝多仓联合预审环境探测与自动安装脚本
#
# 用法：
#   bash scripts/preflight-env.sh --check
#   bash scripts/preflight-env.sh --install core|ui|camille|all [--with-camille]
#   bash scripts/preflight-env.sh --update
#
# 环境变量：
#   APP_REVIEW_TOOLS_DIR  外部预审仓库存放根目录，默认 $HOME/.local/share/weicoz-app-review-preflight/tools

set -euo pipefail

TOOLS_DIR="${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}"
MODE="check"
TARGET="core"
WITH_CAMILLE=0

while (( $# > 0 )); do
  case "$1" in
    --check) MODE="check" ;;
    --install)
      MODE="install"
      shift
      [[ $# -gt 0 ]] || { printf '错误：--install 需要指定 core | ui | camille | all\n' >&2; exit 2; }
      TARGET="$1"
      ;;
    --with-camille) WITH_CAMILLE=1 ;;
    --update) MODE="update" ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      printf '未知参数: %s\n' "$1" >&2
      exit 2
      ;;
  esac
  shift
done

have() { command -v "$1" >/dev/null 2>&1; }

status_line() {
  local label="$1" state="$2" detail="$3"
  printf '  %-38s [%-7s] %s\n' "$label" "$state" "$detail"
}

check_all() {
  printf '=== 基础环境（工具根目录: %s）===\n' "$TOOLS_DIR"
  for bin in git python3 node npm npx brew go docker adb xcrun; do
    if have "$bin"; then
      status_line "$bin" "OK" "$(command -v "$bin")"
    else
      status_line "$bin" "MISSING" "未在 PATH 中找到"
    fi
  done

  if have docker && docker info >/dev/null 2>&1; then
    status_line "Docker Daemon" "OK" "运行中"
    if docker image inspect opensecurity/mobile-security-framework-mobsf:latest >/dev/null 2>&1; then
      status_line "MobSF 镜像 (Track 3)" "OK" "opensecurity/mobile-security-framework-mobsf:latest"
    else
      status_line "MobSF 镜像 (Track 3)" "MISSING" "可用 --install core 拉取"
    fi
  else
    status_line "Docker Daemon" "MISSING" "未安装或未启动（Track 3 MobSF 需要）"
  fi

  printf '\n=== 预审工具与规则仓库 ===\n'
  if have greenlight; then
    status_line "RevylAI/greenlight (Track 2)" "OK" "$(greenlight version 2>/dev/null | head -n 1 || command -v greenlight)"
  else
    status_line "RevylAI/greenlight (Track 2)" "MISSING" "可用 --install core 安装 (brew/go)"
  fi

  if have asc; then
    status_line "App-Store-Connect-CLI asc (Track 4)" "OK" "$(asc --version 2>/dev/null | head -n 1 || command -v asc)"
  else
    status_line "App-Store-Connect-CLI asc (Track 4)" "MISSING" "可用 --install core 安装 (brew)"
  fi

  if [[ -d "$TOOLS_DIR/app-store-preflight-skills/.git" ]]; then
    status_line "truongduy2611 苹果+中国区规则 (Track 4)" "OK" "$TOOLS_DIR/app-store-preflight-skills"
  else
    status_line "truongduy2611 苹果+中国区规则 (Track 4)" "MISSING" "可用 --install core 拉取"
  fi

  if [[ -d "$TOOLS_DIR/appstore-review-skill/.git" ]]; then
    status_line "devsemih ITMS/申诉仓 (Track 2/4)" "OK" "$TOOLS_DIR/appstore-review-skill"
  else
    status_line "devsemih ITMS/申诉仓 (Track 2/4)" "MISSING" "可用 --install core 拉取"
  fi

  if [[ -d "$TOOLS_DIR/camille/.git" && -x "$TOOLS_DIR/camille/.venv/bin/python" ]]; then
    local frida_ver
    frida_ver="$("$TOOLS_DIR/camille/.venv/bin/python" -c 'import frida; print(frida.__version__)' 2>/dev/null || printf 'unknown')"
    if [[ "$frida_ver" == 16.* ]]; then
      status_line "zhengjim/camille (Track 5 可选)" "OK" "venv frida==$frida_ver"
    else
      status_line "zhengjim/camille (Track 5 可选)" "WARN" "frida=$frida_ver（须锁 16.0.0 防 #55 崩溃）"
    fi
  else
    status_line "zhengjim/camille (Track 5 可选)" "MISSING" "有 Root 安卓机时可用 --install camille 安装"
  fi

  if [[ -d "$TOOLS_DIR/midscene-runner/node_modules/@midscene/android" ]]; then
    status_line "Midscene Android/iOS (Track 6)" "OK" "$TOOLS_DIR/midscene-runner"
  else
    status_line "Midscene Android/iOS (Track 6)" "MISSING" "可用 --install ui 安装"
  fi

  if [[ -x "$TOOLS_DIR/mobile-mcp-runner/node_modules/.bin/mobile-mcp" ]]; then
    status_line "mobile-next/mobile-mcp (Track 6)" "OK" "$TOOLS_DIR/mobile-mcp-runner"
  else
    status_line "mobile-next/mobile-mcp (Track 6)" "MISSING" "无 Pinky 时可用 --install ui 安装"
  fi

  local skill_parent
  skill_parent="$(cd "$(dirname "$0")/../.." && pwd -P)"
  local pinky_script=""
  for cand in \
    "${HOME}/.agents/skills/weicoz-pinky-phone/scripts/pinky_call.py" \
    "${SKILL_TIERS_HOME:-$HOME/.agents/skill-tiers}/library/weicoz-pinky-phone/scripts/pinky_call.py" \
    "${skill_parent}/weicoz-pinky-phone/scripts/pinky_call.py"; do
    if [[ -f "$cand" ]]; then
      pinky_script="$cand"
      break
    fi
  done
  if [[ -n "$pinky_script" && -d "/Applications/Pinky.app" ]]; then
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "OK" "已就绪（真机实测优先委派）"
  elif [[ -n "$pinky_script" ]]; then
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "OPT" "Skill 已找到，未检测到 /Applications/Pinky.app"
  else
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "OPT" "未安装（真机可回退 mobile-mcp）"
  fi

  printf '\n=== 关键环境变量 ===\n'
  if [[ -n "${MIDSCENE_MODEL_API_KEY:-}" ]]; then
    status_line "MIDSCENE_MODEL_API_KEY" "OK" "已设置（脱敏隐藏）"
  else
    status_line "MIDSCENE_MODEL_API_KEY" "MISSING" "Track 6 纯视觉巡检需要"
  fi
  if [[ -n "${MOBSF_API_KEY:-}" ]]; then
    status_line "MOBSF_API_KEY" "OK" "已设置（脱敏隐藏）"
  else
    status_line "MOBSF_API_KEY" "OPT" "Track 3 调用 MobSF REST API 时配置"
  fi
}

clone_or_pull() {
  local repo_url="$1" dest="$2"
  mkdir -p "$TOOLS_DIR"
  if [[ -d "$dest/.git" ]]; then
    printf '更新仓库: %s\n' "$dest"
    git -C "$dest" pull --ff-only
  else
    printf '拉取仓库: %s -> %s\n' "$repo_url" "$dest"
    git clone --depth 1 "$repo_url" "$dest"
  fi
}

install_core() {
  mkdir -p "$TOOLS_DIR"
  if ! have greenlight; then
    if have brew; then
      printf '安装 RevylAI/greenlight (brew)...\n'
      brew install revylai/tap/greenlight
    elif have go; then
      printf '安装 RevylAI/greenlight (go install)...\n'
      go install github.com/RevylAI/greenlight/cmd/greenlight@latest
    else
      printf '跳过 greenlight：未找到 brew 或 go，请先安装 Homebrew 或 Go。\n' >&2
    fi
  fi

  if ! have asc; then
    if have brew; then
      printf '安装 rorkai/App-Store-Connect-CLI (asc)...\n'
      brew install asc
    else
      printf '跳过 asc：未找到 brew，可手动执行官方安装脚本 https://asccli.sh/install。\n' >&2
    fi
  fi

  if have git; then
    clone_or_pull "https://github.com/truongduy2611/app-store-preflight-skills.git" "$TOOLS_DIR/app-store-preflight-skills"
    clone_or_pull "https://github.com/devsemih/appstore-review-skill.git" "$TOOLS_DIR/appstore-review-skill"
  else
    printf '错误：未找到 git，无法拉取规则仓库。\n' >&2
    exit 1
  fi

  if have docker && docker info >/dev/null 2>&1; then
    printf '拉取 MobSF Docker 镜像...\n'
    docker pull opensecurity/mobile-security-framework-mobsf:latest
  else
    printf '提示：Docker 未运行，已跳过 MobSF 镜像拉取；启动 Docker 后重跑 --install core 即可。\n'
  fi
}

install_ui() {
  if ! have npm; then
    printf '错误：未找到 npm，请先安装 Node.js 20+。\n' >&2
    exit 1
  fi
  mkdir -p "$TOOLS_DIR/midscene-runner" "$TOOLS_DIR/mobile-mcp-runner"

  if [[ ! -f "$TOOLS_DIR/midscene-runner/package.json" ]]; then
    (cd "$TOOLS_DIR/midscene-runner" && npm init -y >/dev/null 2>&1)
  fi
  printf '安装 @midscene/android 与 @midscene/ios...\n'
  (cd "$TOOLS_DIR/midscene-runner" && npm install @midscene/android @midscene/ios)

  if [[ ! -f "$TOOLS_DIR/mobile-mcp-runner/package.json" ]]; then
    (cd "$TOOLS_DIR/mobile-mcp-runner" && npm init -y >/dev/null 2>&1)
  fi
  printf '安装 @mobilenext/mobile-mcp...\n'
  (cd "$TOOLS_DIR/mobile-mcp-runner" && npm install @mobilenext/mobile-mcp)
  printf '提示：如需注册到本机 AI 客户端，可运行 npx @mobilenext/mobile-mcp@latest install\n'
}

install_camille() {
  if ! have git || ! have python3; then
    printf '错误：安装 camille 需要 git 与 python3。\n' >&2
    exit 1
  fi
  clone_or_pull "https://github.com/zhengjim/camille.git" "$TOOLS_DIR/camille"
  if [[ ! -d "$TOOLS_DIR/camille/.venv" ]]; then
    python3 -m venv "$TOOLS_DIR/camille/.venv"
  fi
  printf '在隔离 venv 安装锁定版本 frida==16.0.0 frida-tools==12.0.0（避免 Frida 17 #55 崩溃）...\n'
  "$TOOLS_DIR/camille/.venv/bin/pip" install --upgrade pip >/dev/null
  "$TOOLS_DIR/camille/.venv/bin/pip" install "frida==16.0.0" "frida-tools==12.0.0" xlwt click colorama
  printf '提醒：手机端须推送同版本 frida-server 16.0.0（需要 Root 安卓测试机或模拟器）。\n'
}

update_repos() {
  for dir in "$TOOLS_DIR/app-store-preflight-skills" "$TOOLS_DIR/appstore-review-skill" "$TOOLS_DIR/camille"; do
    if [[ -d "$dir/.git" ]]; then
      printf '更新 %s...\n' "$dir"
      git -C "$dir" pull --ff-only || printf '警告：%s 更新失败，请手工检查。\n' "$dir" >&2
    fi
  done
  printf '提示：CLI 可通过 brew upgrade asc greenlight 升级。\n'
}

case "$MODE" in
  check) check_all ;;
  update) update_repos ;;
  install)
    case "$TARGET" in
      core) install_core ;;
      ui) install_ui ;;
      camille) install_camille ;;
      all)
        install_core
        install_ui
        if (( WITH_CAMILLE )); then
          install_camille
        fi
        ;;
      *)
        printf '错误：未知安装组 %s（可选：core | ui | camille | all）\n' "$TARGET" >&2
        exit 2
        ;;
    esac
    printf '\n=== 安装后状态复查 ===\n'
    check_all
    ;;
esac
