#!/usr/bin/env bash
# 给已派出的 T3 会话设推理等级，并读回校验。新会话用 t3-start.sh 即可（它在起会话时就带上，首轮生效）；
# 本脚本用于中途改等级，或旧版 t3（thread start 没有 --option）起的会话。
# 用法：t3-effort.sh <threadId> <providerInstanceId> '<模型串>' [等级，默认 max]
# 等级：各 provider 的选项 id 与取值不同（DSH/Codex：reasoning_effort=high|max；Antigravity：thought_level=low|medium|high|xhigh）。
#       由 t3-resolve.py 按模型查；写 max 而模型没有 max 时取它的最高一档。
# 会话默认 full-access，改配置需同等权限：内部签 5 分钟 full-access MCP 令牌，设置并读回校验后立即吊销。
set -euo pipefail
tid="$1"; provider="$2"; model="$3"; effort="${4:-max}"
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=t3-lib.sh
. "$here/t3-lib.sh"
t3_lock
trap t3_revoke_tokens EXIT
export T3_MCP_TOKEN="$(T3_MCP_ACCESS=full-access "$here/t3-mcp.py" login)"
opt=$("$here/t3-resolve.py" effort "$provider" "$model" "$effort")
if [ -z "$opt" ]; then echo "该模型没有推理等级选项，未设置"; exit 0; fi
oid="${opt%%=*}"; oval="${opt#*=}"
sel=$(python3 -c 'import json,sys; print(json.dumps({"threadId":sys.argv[1],"modelSelection":{"instanceId":sys.argv[2],"model":sys.argv[3],"options":[{"id":sys.argv[4],"value":sys.argv[5]}]}}))' "$tid" "$provider" "$model" "$oid" "$oval")
"$here/t3-mcp.py" call t3_thread_configure "$sel" >/dev/null
got=$("$here/t3-mcp.py" call t3_thread_configure "{\"threadId\":\"$tid\"}" | OID="$oid" python3 -c 'import json,os,sys; d=json.load(sys.stdin); print(next((o["value"] for o in d["modelSelection"].get("options",[]) if o["id"]==os.environ["OID"]),"未设置"))')
echo "$oid=$got"
[ "$got" = "$oval" ]
