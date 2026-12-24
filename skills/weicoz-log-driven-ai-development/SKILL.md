---
name: weicoz-log-driven-ai-development
version: 1.0.1
description: >
  Enforce a log-driven development and verification loop so key flows, decisions, and final business
  outcomes remain queryable in runtime logs for AI debugging and verification. Trigger on: 开发日志,
  关键流程记录, 日志驱动开发, 用日志排查, 修 bug 先加日志, AI 查日志/看日志验证, 留日志给 AI 分析,
  证据链不足/无法判断先补日志, 接口联调, 查订单/奖励/结算/状态流转问题.
---

# Log-Driven AI Development

Make AI-assisted development observable, queryable, and verifiable. The goal is not noisy logging everywhere, but capturing a small, durable set of runtime events (`entry`, `decision`, `result`) so AI can analyze, debug, repair, and verify behavior from evidence instead of guessing from static code.

## On-Demand Reference

| When to read | File | Contents |
| :--- | :--- | :--- |
| Planning logs for a specific scenario (new feature / bug fix / API & data / AI query), diagnosing a stalled issue, picking event/field names, classifying log cleanup, or formatting the final report | [`references/scenarios-and-templates.md`](./references/scenarios-and-templates.md) | Business path template, stalled-diagnosis if-then table, event/field naming examples, 4 scenario playbooks, cleanup rules, response template |

## Core Principle & Decision Rules

Do not treat code changes as complete until runtime evidence supports them and the key flow can be reconstructed from logs. When a problem is hard to diagnose, assume the evidence chain is incomplete first and add targeted logs before editing behavior.

- If a path crosses >1 boundary (request, job, queue, API, DB write, UI action), require `entry`, `decision`, and `result` logs.
- If AI cannot answer a future path question from logs alone, add or upgrade logs before changing more code.
- If the final business outcome cannot be queried back by correlation id, add a stable `result` event before closing.
- If existing logs are noisy but not queryable, add one stable summary event instead of scattering ad-hoc debug lines.
- For sensitive data, log ids, counts, statuses, branch names, and reasons first; never dump secrets or raw payloads by default.

🔴 CHECKPOINT: If there is no stable `result` event for the path, treat the task as not fully verified.

## When To Use / Avoid

- **Use for**: triggers in `description`; multi-boundary features; unproven bug causes; API/third-party callbacks; order/reward/settlement/permission/payment/status-flow/import-export/cron logic; any task asking AI to verify via runtime logs or keep queryable evidence.
- **Avoid heavy use for**: pure copy changes, static formatting, obvious one-line fixes with a direct failing test, or docs-only edits.

## Default 11-Step Loop

1. Identify the business path and expected result.
2. Decide which key steps and outcomes must be queryable later.
3. Check whether current logs can explain and reconstruct the path.
4. If diagnosis stalls, treat it as an evidence gap first.
5. Add the minimum useful logs at key points, error points, and uncertain points.
6. Reproduce or run the relevant workflow.
7. Read logs and locate the real failure point.
8. Change code (smallest proven fix).
9. Run again and read logs again.
10. Finish only when logs prove expected behavior.
11. Classify new logs to `keep`, `downgrade`, or `remove`.

## Step-by-Step Execution

### Step 1: Define The Business Path
Write entry, key inputs, branches, checkpoints, external calls, state changes, and expected final result in plain language (template in `references/scenarios-and-templates.md` §1). Inspect code first if unclear; ask a focused question only if ambiguity affects behavior.

🔴 CHECKPOINT: Do not edit behavior until entry, key inputs, expected result, and at least one verification path are known.

### Step 2: Check Current Observability
Inspect existing logs, traces, test outputs, job/DB audit rows, and error reports. Classify as:
- `enough`: proves the path and final result is queryable by id/event/trace.
- `partial`: key decisions are invisible — add only disambiguating logs.
- `missing`: cannot diagnose from runtime evidence — add targeted logs at state-change points, error/early-exit points, and uncertain branch points before fixing code.

When diagnosis stalls, follow the if-then table in `references/scenarios-and-templates.md` §2.

🔴 CHECKPOINT: If observability is `missing`, add evidence logs before fixing code; if `partial`, add only logs needed to disambiguate the next decision.

### Step 3: Add Minimum Useful Logs (Query Contract)

| Event type | Must answer | Minimum fields |
|---|---|---|
| `entry` | Did the path start, and with which key inputs? | `event`, one correlation id, key input fields |
| `decision` | Which branch, lookup, or dependency changed the path? | `event`, one correlation id, `branch` (or equivalent), decision summary |
| `result` | What business outcome was finally produced? | `event`, one correlation id, `result`, `reason` when not success |

- Include stable event name, correlation id (`order_id`/`user_id`/`request_id`/`job_id`/`trace_id`/`task_id`), key business fields, failure `reason`, and clear `result`. Naming examples in `references/scenarios-and-templates.md` §3.
- **Avoid**: secrets/tokens/passwords/cookies/private keys/auth headers, full request/response dumps by default, vague probes (`here`/`debug`/`step1`), or leaving high-volume logs at `info` level.

### Step 4: Run Or Reproduce
Use the cheapest reliable path: automated test → targeted script → local API → job runner → UI workflow → user reproduction steps. If you cannot run locally, give the user the exact command, expected event, and correlation id to return.

🔴 CHECKPOINT: A run without inspected output is not verification. Always inspect command/test output, logs, trace rows, or responses.

### Step 5–6: Read Logs, Fix Smallest Proven Cause, Re-verify
Identify last confirmed step and first missing/wrong/failed step; do not edit against log evidence or rewrite broadly. Make the smallest code change explaining the failure, rerun, and verify expected `entry`, `decision`, intermediate values, final `result`, and absence of unexpected errors. Finish with cleanup classification (`keep`/`downgrade`/`remove`) and the concise report structure in `references/scenarios-and-templates.md` §5–6.

## Failure Branches

- 本地无法运行时，继续检查现有日志、实现、调用方和可用测试；有充分证据时完成范围内修复与可执行验证。仍缺关键证据时只暂停依赖它的修改，给出一条可执行命令、预期事件和关联标识。不得把未执行的目标流程报告为已验证。
- Cannot safely add logs in target env: add smallest safe summary event locally/staging and state what evidence remains missing.
- No structured logging helper: standardize one stable event name + one correlation id first.
- High log volume risk: log only boundary summaries (`entry`/`decision`/`result`), no per-loop chatter.
- 只有症状描述时先自行收集可用证据；工具无法取得的关键证据再向用户请求，不凭症状猜改。

## Anti-Patterns

- Patching business logic repeatedly without new runtime evidence, or rewriting a module because it is "hard to debug".
- Logging full payloads before trying ids/counts/statuses/branches, or logging secrets/tokens/cookies/private keys/auth headers.
- Leaving temporary high-volume debug logs at info level, or calling one-off `print`/`console.log` probes "observable".
- Saying "should work" without inspected run/log evidence, or replacing direct automated tests with logs.
- Drifting event/field names across runs, or logging branch details while omitting the final queryable `result` event.
