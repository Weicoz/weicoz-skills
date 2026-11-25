#!/usr/bin/env python3
"""t3-start.sh / t3-effort.sh 共用的两个查询（需要环境变量 T3_MCP_TOKEN，只读权限即可）。

  t3-resolve.py project <worktree 绝对路径>            # 打印该根路径对应的项目 id；查不到退出 1
  t3-resolve.py effort <provider 实例 id> '<模型串>' <等级>  # 打印「选项id=值」；该模型没有推理选项时打印空行

project：t3_project_list 分页返回（每页 20 个，nextCursor 是下一页游标），必须翻完所有页；只看第一页会把
        已登记的项目判成「查不到」。
effort：各 provider 的推理选项 id 不同（DSH、Codex 是 reasoning_effort，Antigravity 是 thought_level）。
        从 orchestrator_capabilities 取该模型的选项；等级写 max 而模型没有 max 时，取它支持的最高一档
        （values 的最后一个）。等级不在支持范围内时退出 1 并列出可选值。
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def call(tool, args):
    r = subprocess.run([sys.executable, os.path.join(HERE, 't3-mcp.py'), 'call', tool, json.dumps(args)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit('错误：%s 调用失败：%s' % (tool, (r.stderr or r.stdout).strip()[:200]))
    return json.loads(r.stdout)


def project(root):
    cursor = None
    for _ in range(200):  # 上限 4000 个项目，防游标不前进时死循环
        d = call('t3_project_list', {'cursor': cursor} if cursor else {})
        for p in d.get('projects', []):
            if p.get('workspaceRoot') == root:
                print(p.get('projectId') or p.get('id'))
                return 0
        nxt = d.get('nextCursor')
        if not nxt or nxt == cursor:
            break
        cursor = nxt
    return 1


def effort(provider, model, level):
    d = call('orchestrator_capabilities', {})
    for p in d.get('providers', []):
        if p.get('providerInstanceId') != provider:
            continue
        for m in p.get('models', []):
            if m.get('id') != model:
                continue
            opts = [o for o in m.get('options', []) if any(k in o.get('id', '') for k in ('effort', 'thought', 'reasoning'))]
            if not opts:
                print('')
                return 0
            o = opts[0]
            vals = [v for v in o.get('values', []) if not str(v).startswith('_t3/')]
            if level in vals:
                val = level
            elif level == 'max' and vals:
                val = vals[-1]
            else:
                sys.exit('错误：%s / %s 的 %s 不支持「%s」，可选：%s' % (provider, model, o['id'], level, '、'.join(vals)))
            print('%s=%s' % (o['id'], val))
            return 0
    sys.exit('错误：orchestrator_capabilities 里找不到 %s / %s（模型串要与 t3-models.sh 输出一致）' % (provider, model))


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == 'project':
        sys.exit(project(a[1]))
    if len(a) == 4 and a[0] == 'effort':
        sys.exit(effort(a[1], a[2], a[3]))
    sys.exit(__doc__)
