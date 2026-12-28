#!/usr/bin/env bash
# weicoz-getcard 极薄可执行转发器：定位 wearable-voice-logger 中的 tools/getseed/getcard 并原样透传参数与退出码。
set -euo pipefail

if [[ -n "${WEARABLE_VOICE_LOGGER_DIR:-}" ]]; then
  target="${WEARABLE_VOICE_LOGGER_DIR%/}/tools/getseed/getcard"
  if [[ ! -x "$target" ]]; then
    cat >&2 <<EOF
错误：环境变量 WEARABLE_VOICE_LOGGER_DIR 已设置，但未找到可执行文件：
  $target
请确认目录正确且 tools/getseed/getcard 具备可执行权限：
  export WEARABLE_VOICE_LOGGER_DIR="/path/to/wearable-voice-logger"
EOF
    exit 127
  fi
  exec "$target" "$@"
fi

default_target="${HOME}/File/git/wearable-voice-logger/tools/getseed/getcard"
if [[ -x "$default_target" ]]; then
  exec "$default_target" "$@"
fi

cat >&2 <<'EOF'
错误：未找到 GetSeed CLI（tools/getseed/getcard）。
请配置环境变量指向 wearable-voice-logger 仓库根目录后重试：
  export WEARABLE_VOICE_LOGGER_DIR="/path/to/wearable-voice-logger"
（未配置时默认查找 $HOME/File/git/wearable-voice-logger/tools/getseed/getcard）
EOF
exit 127
