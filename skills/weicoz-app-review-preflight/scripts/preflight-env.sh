#!/usr/bin/env bash
# App Store & 应用宝多仓联合预审环境探测与自动安装脚本
#
# 用法：
#   bash "<SKILL_DIR>/scripts/preflight-env.sh" --check
#   bash "<SKILL_DIR>/scripts/preflight-env.sh" --install core|ui|camille|all [--with-camille]
#   bash "<SKILL_DIR>/scripts/preflight-env.sh" --update
#
# 环境变量：
#   APP_REVIEW_TOOLS_DIR  外部预审仓库存放根目录，默认 $HOME/.local/share/weicoz-app-review-preflight/tools
#   MOBSF_URL             本地 MobSF 地址，默认 http://127.0.0.1:8000

set -euo pipefail

TOOLS_DIR="${APP_REVIEW_TOOLS_DIR:-$HOME/.local/share/weicoz-app-review-preflight/tools}"
MOBSF_ENDPOINT="${MOBSF_URL:-http://127.0.0.1:8000}"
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
  printf '  %-42s [%-9s] %s\n' "$label" "$state" "$detail"
}

check_all() {
  printf '=== 基础环境（工具根目录: %s）===\n' "${TOOLS_DIR}"
  for bin in git python3 node npm npx brew go docker adb xcrun; do
    if have "$bin"; then
      status_line "$bin" "OK" "$(command -v "$bin")"
    else
      status_line "$bin" "MISSING" "未在 PATH 中找到"
    fi
  done

  if have aapt2; then
    status_line "aapt2 / apkanalyzer (Track 2 辅)" "OK" "$(command -v aapt2)"
  elif have apkanalyzer; then
    status_line "aapt2 / apkanalyzer (Track 2 辅)" "OK" "$(command -v apkanalyzer)"
  else
    status_line "aapt2 / apkanalyzer (Track 2 辅)" "OPT" "未找到（devsemih inspect-android-build.sh 需要，缺失则该辅助项标未验证）"
  fi

  if have docker && docker info >/dev/null 2>&1; then
    status_line "Docker Daemon" "OK" "运行中（MobSF 端点: ${MOBSF_ENDPOINT}）"
    if docker image inspect opensecurity/mobile-security-framework-mobsf:latest >/dev/null 2>&1; then
      status_line "MobSF 镜像 (Track 3)" "OK" "opensecurity/mobile-security-framework-mobsf:latest"
    else
      status_line "MobSF 镜像 (Track 3)" "MISSING" "可用 --install core 拉取（约 1~2GB）"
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
    local asc_ver asc_auth
    asc_ver="$(asc --version 2>/dev/null | head -n 1 || command -v asc)"
    if asc auth status >/dev/null 2>&1; then
      asc_auth="已认证"
    else
      asc_auth="未认证（运行 asc auth login 后可用）"
    fi
    status_line "App-Store-Connect-CLI asc (Track 4)" "OK" "${asc_ver} | ${asc_auth}"
  else
    status_line "App-Store-Connect-CLI asc (Track 4)" "MISSING" "可用 --install core 安装 (brew)"
  fi

  if [[ -d "${TOOLS_DIR}/app-store-preflight-skills/.git" ]]; then
    status_line "truongduy2611 苹果+中区AI规则 (Track 4)" "OK" "${TOOLS_DIR}/app-store-preflight-skills"
  else
    status_line "truongduy2611 苹果+中区AI规则 (Track 4)" "MISSING" "可用 --install core 拉取"
  fi

  if [[ -d "${TOOLS_DIR}/appstore-review-skill/.git" ]]; then
    status_line "devsemih 产物检查/申诉仓 (Track 2/4)" "OK" "${TOOLS_DIR}/appstore-review-skill"
  else
    status_line "devsemih 产物检查/申诉仓 (Track 2/4)" "MISSING" "可用 --install core 拉取"
  fi

  if [[ -d "${TOOLS_DIR}/camille/.git" && -x "${TOOLS_DIR}/camille/.venv/bin/python" ]]; then
    local frida_ver has_cv2
    frida_ver="$("${TOOLS_DIR}/camille/.venv/bin/python" -c 'import frida; print(frida.__version__)' 2>/dev/null || printf 'missing')"
    has_cv2="$("${TOOLS_DIR}/camille/.venv/bin/python" -c 'import cv2; print("ok")' 2>/dev/null || printf 'missing')"
    if [[ "${frida_ver}" == 16.* && "${has_cv2}" == "ok" ]]; then
      status_line "zhengjim/camille (Track 5 可选)" "OK" "venv frida==${frida_ver} + opencv-python"
    else
      status_line "zhengjim/camille (Track 5 可选)" "WARN" "frida=${frida_ver}, cv2=${has_cv2}（须锁 frida==16.0.0 并装 opencv-python）"
    fi
  else
    status_line "zhengjim/camille (Track 5 可选)" "MISSING" "有 Root 安卓机时可用 --install camille 安装"
  fi

  local has_mid_and=0 has_mid_ios=0
  [[ -d "${TOOLS_DIR}/midscene-runner/node_modules/@midscene/android" ]] && has_mid_and=1
  [[ -d "${TOOLS_DIR}/midscene-runner/node_modules/@midscene/ios" ]] && has_mid_ios=1
  if (( has_mid_and && has_mid_ios )); then
    status_line "Midscene Android + iOS (Track 6)" "OK" "${TOOLS_DIR}/midscene-runner"
  elif (( has_mid_and || has_mid_ios )); then
    status_line "Midscene Android + iOS (Track 6)" "WARN" "安装不完整（android=${has_mid_and}, ios=${has_mid_ios}），重跑 --install ui"
  else
    status_line "Midscene Android + iOS (Track 6)" "MISSING" "可用 --install ui 安装"
  fi

  # @mobilenext/mobile-mcp 的真实 bin 名为 mcp-server-mobile
  if [[ -x "${TOOLS_DIR}/mobile-mcp-runner/node_modules/.bin/mcp-server-mobile" ]]; then
    status_line "mobile-next/mobile-mcp 二进制 (Track 6)" "INSTALLED" "已下载；使用前须经 npx @mobilenext/mobile-mcp@latest install 注册到当前宿主 MCP"
  else
    status_line "mobile-next/mobile-mcp 二进制 (Track 6)" "MISSING" "无 Pinky 时可用 --install ui 安装并注册到宿主 MCP"
  fi

  local skill_parent
  skill_parent="$(cd "$(dirname "$0")/../.." && pwd -P)"
  local pinky_script=""
  for cand in \
    "${HOME}/.agents/skills/weicoz-pinky-phone/scripts/pinky_call.py" \
    "${SKILL_TIERS_HOME:-$HOME/.agents/skill-tiers}/library/weicoz-pinky-phone/scripts/pinky_call.py" \
    "${skill_parent}/weicoz-pinky-phone/scripts/pinky_call.py"; do
    if [[ -f "${cand}" ]]; then
      pinky_script="${cand}"
      break
    fi
  done
  if [[ -n "${pinky_script}" && -d "/Applications/Pinky.app" ]]; then
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "INSTALLED" "已安装；Android 用 doctor，iPhone 用 doctor --ios（只检 hub，设备状态由 connect --ios 判定）"
  elif [[ -n "${pinky_script}" ]]; then
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "OPT" "Skill 已找到，未检测到 /Applications/Pinky.app"
  else
    status_line "weicoz-pinky-phone 真机通道 (Track 6)" "OPT" "未安装（真机可回退 mobile-mcp）"
  fi

  printf '\n=== 关键环境变量 ===\n'
  if [[ -n "${MIDSCENE_MODEL_API_KEY:-}" ]]; then
    status_line "MIDSCENE_MODEL_API_KEY" "OK" "已设置（脱敏隐藏）"
  else
    status_line "MIDSCENE_MODEL_API_KEY" "MISSING" "Track 6 Midscene 视觉巡检必填"
  fi
  if [[ -n "${MIDSCENE_MODEL_FAMILY:-}" ]]; then
    status_line "MIDSCENE_MODEL_FAMILY" "OK" "${MIDSCENE_MODEL_FAMILY}"
  else
    status_line "MIDSCENE_MODEL_FAMILY" "MISSING" "Track 6 Midscene 必填（如 qwen3-vl / qwen2.5-vl / doubao-vision / gemini / gpt-5）"
  fi
  if [[ -n "${MIDSCENE_MODEL_NAME:-}" ]]; then
    status_line "MIDSCENE_MODEL_NAME" "OK" "${MIDSCENE_MODEL_NAME}"
  else
    status_line "MIDSCENE_MODEL_NAME" "MISSING" "Track 6 Midscene 必填（与 MIDSCENE_MODEL_FAMILY 匹配的具体模型名）"
  fi
  if [[ -n "${MIDSCENE_MODEL_PROTOCOL:-}" ]]; then
    status_line "MIDSCENE_MODEL_PROTOCOL" "OK" "${MIDSCENE_MODEL_PROTOCOL}"
  else
    status_line "MIDSCENE_MODEL_PROTOCOL" "OPT" "可选：openai-chat 或 openai-responses"
  fi
  if [[ -n "${MOBSF_API_KEY:-}" ]]; then
    status_line "MOBSF_API_KEY" "OK" "已设置（脱敏隐藏）"
  else
    status_line "MOBSF_API_KEY" "OPT" "Track 3 启动 MobSF 容器与调用 REST API 时建议显式配置"
  fi
  status_line "MOBSF_URL" "INFO" "${MOBSF_ENDPOINT}"
}

clone_or_pull() {
  local repo_url="$1" dest="$2"
  mkdir -p "${TOOLS_DIR}"
  if [[ -d "${dest}/.git" ]]; then
    printf '更新仓库: %s\n' "${dest}"
    git -C "${dest}" pull --ff-only
  else
    printf '拉取仓库: %s -> %s\n' "${repo_url}" "${dest}"
    git clone --depth 1 "${repo_url}" "${dest}"
  fi
}

install_core() {
  mkdir -p "${TOOLS_DIR}"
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
    clone_or_pull "https://github.com/truongduy2611/app-store-preflight-skills.git" "${TOOLS_DIR}/app-store-preflight-skills"
    clone_or_pull "https://github.com/devsemih/appstore-review-skill.git" "${TOOLS_DIR}/appstore-review-skill"
  else
    printf '错误：未找到 git，无法拉取规则仓库。\n' >&2
    exit 1
  fi

  if have docker && docker info >/dev/null 2>&1; then
    printf '拉取 MobSF Docker 镜像（约 1~2GB）...\n'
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
  mkdir -p "${TOOLS_DIR}/midscene-runner" "${TOOLS_DIR}/mobile-mcp-runner"

  if [[ ! -f "${TOOLS_DIR}/midscene-runner/package.json" ]]; then
    (cd "${TOOLS_DIR}/midscene-runner" && npm init -y >/dev/null 2>&1)
  fi
  printf '安装 @midscene/android、@midscene/ios 与 @midscene/cli...\n'
  (cd "${TOOLS_DIR}/midscene-runner" && npm install @midscene/android @midscene/ios @midscene/cli)

  if [[ ! -f "${TOOLS_DIR}/mobile-mcp-runner/package.json" ]]; then
    (cd "${TOOLS_DIR}/mobile-mcp-runner" && npm init -y >/dev/null 2>&1)
  fi
  printf '安装 @mobilenext/mobile-mcp...\n'
  (cd "${TOOLS_DIR}/mobile-mcp-runner" && npm install @mobilenext/mobile-mcp)
  printf '提示：mobile-mcp 为 MCP Server，需运行 npx @mobilenext/mobile-mcp@latest install 注册并重启宿主后工具才会暴露。\n'
}

install_camille() {
  if ! have git || ! have python3; then
    printf '错误：安装 camille 需要 git 与 python3。\n' >&2
    exit 1
  fi
  clone_or_pull "https://github.com/zhengjim/camille.git" "${TOOLS_DIR}/camille"
  if [[ ! -d "${TOOLS_DIR}/camille/.venv" ]]; then
    python3 -m venv "${TOOLS_DIR}/camille/.venv"
  fi
  printf '在隔离 venv 安装 frida==16.0.0 frida-tools==12.0.0 opencv-python xlwt==1.3.0 click==7.1.2...\n'
  "${TOOLS_DIR}/camille/.venv/bin/pip" install --upgrade pip >/dev/null
  "${TOOLS_DIR}/camille/.venv/bin/pip" install "frida==16.0.0" "frida-tools==12.0.0" opencv-python "xlwt==1.3.0" "click==7.1.2"
  printf '提醒：手机端须推送同版本 frida-server 16.0.0（需要 Root 安卓测试机或模拟器）。\n'
}

update_repos() {
  for dir in "${TOOLS_DIR}/app-store-preflight-skills" "${TOOLS_DIR}/appstore-review-skill" "${TOOLS_DIR}/camille"; do
    if [[ -d "${dir}/.git" ]]; then
      printf '更新 %s...\n' "${dir}"
      git -C "${dir}" pull --ff-only || printf '警告：%s 更新失败，请手工检查。\n' "${dir}" >&2
    fi
  done
  printf '提示：CLI 可通过 brew upgrade asc greenlight 升级。\n'
}

case "${MODE}" in
  check) check_all ;;
  update) update_repos ;;
  install)
    case "${TARGET}" in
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
        printf '错误：未知安装组 %s（可选：core | ui | camille | all）\n' "${TARGET}" >&2
        exit 2
        ;;
    esac
    printf '\n=== 安装后状态复查 ===\n'
    check_all
    ;;
esac
