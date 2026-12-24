# Log-Driven Scenarios, Diagnostic Tables, Naming & Templates

Read this reference on demand when you need the business-path template, the stalled-diagnosis if-then table, concrete event/field naming examples, scenario playbooks (New Feature / Bug Fix / API & Data / AI Query), long-term log cleanup criteria, or the final response format.

## 1. Business Path Template (Step 1)

```text
Business path:
- Entry:
- Key inputs:
- Important branches:
- Key checkpoints to log:
- External calls:
- State changes:
- Expected final result:
```

## 2. Stalled-Diagnosis If-Then Table (Step 2)

| Trigger | First action | If still unclear |
|---|---|---|
| The workflow result is wrong but no error appears | Add logs around branch selection and intermediate business values | Add logs before and after the suspected state change |
| The workflow exits early | Log the early-return condition and the input fields that caused it | Log the previous decision point that led to that condition |
| External API output looks wrong | Log sanitized request keys and response status/summary | Add a redacted sample payload only if safe |
| Database result is empty or unexpected | Log query filters, lookup keys, and matched row count | Log the upstream value used to build the query |
| AI cannot decide between two causes | Add one log that distinguishes the two causes | Rerun before modifying code |

## 3. Stable Event & Field Naming Examples (Step 3)

Prefer event names that stay stable across reruns:

```text
order.reward.calculate.entry
order.reward.calculate.branch_selected
order.reward.calculate.external_result
order.reward.calculate.state_changed
order.reward.calculate.failed
order.reward.calculate.success
```

Prefer stable field names:

```text
event
request_id
order_id
user_id
branch
result
reason
duration_ms
```

## 4. Scenario Playbooks

### 4.1 New Feature
Include logs while building the path, not only after it fails. Minimum useful checkpoints:
- Feature entry & validated key inputs.
- Major branch decision.
- External dependency result summary.
- Database write or state transition summary.
- Final success or controlled failure.
- Final business result queryable later by correlation id without replaying the full path.

Before finishing, state which checkpoints prove the feature works.

### 4.2 Bug Fix
Avoid rewriting code until the failing point is proven or strongly narrowed:
1. Reproduce the bug or identify the closest available reproduction.
2. Check whether logs already show the failure point.
3. Add targeted logs if the failure point is invisible.
4. Run again.
5. Fix the smallest proven cause.
6. Run again and confirm logs show the corrected behavior.

If not reproducible, leave an appropriate diagnostic log or test hook and state what evidence is still missing. If the user provides only a symptom, request:

```text
Need one of:
- exact reproduction steps
- relevant log excerpt
- affected order/user/job/request id
- expected result vs actual result
```

### 4.3 API Or Data Investigation
Connect request, parameters, query, and result:
- API endpoint or job name.
- Sanitized request parameters.
- Query filters or business lookup keys, and matched record count.
- Important external response fields.
- Reason for empty or unexpected results.
- Final response status and business result.

For sensitive systems, log identifiers and counts first; raw payload logging only when explicitly safe or redacted.

### 4.4 AI Query And Analysis
Design logs as a reusable evidence surface (stable event name per step, one correlation id across the path, explicit `result` field, enough business fields to answer future questions without reopening code). Verify that queries like these can be answered from logs alone:

```text
- Did order X enter the reward path?
- Which branch was selected for request Y?
- Why did task Z stop early?
- What final result was produced for user A?
```

## 5. Long-Term Log Cleanup Classification

At task end, classify new logs:
- `keep`: entry/exit for critical jobs, controlled failure reasons, state transitions, external API failure summaries, final `result` logs queryable by id.
- `downgrade`: debugging-only context moved to debug level.
- `remove`: temporary noise, high-frequency loop logs, full payload dumps, repeated intermediate values.

## 6. Response Format

```text
Goal:
[What path or bug is being verified]

Logs:
[What evidence exists or what logs were added]

Result:
[What the logs proved and what code changed]

Verify:
[Command/workflow run and final evidence]

Next:
[Logs to keep/downgrade/remove, or remaining blocker]
```
