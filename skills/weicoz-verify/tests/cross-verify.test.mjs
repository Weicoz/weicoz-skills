import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  DEFAULT_PRIORITY,
  buildEvidenceSpec,
  buildOrcaStartArgs,
  detectCurrentContext,
  inferFamilyFromModel,
  parseReviewVerdict,
  runAcpReview,
  selectCrossVerifier,
} from '../scripts/cross-verify.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const cliPath = join(here, '..', 'scripts', 'cross-verify.mjs')

const allInstalled = () => true
const onlyInstalled = (...bins) => (b) => bins.includes(b)
const orcaUp = () => ({ available: true, bin: 'orca', reason: 'ok' })
const orcaDown = () => ({ available: false, bin: 'orca', reason: '未安装' })

test('默认优先级保持开源约定 agy > codex > claude > kimi > dsh', () => {
  assert.deepEqual(DEFAULT_PRIORITY, ['agy', 'codex', 'claude', 'kimi', 'dsh'])
})

test('当前检验上下文识别：显式参数 > 环境变量 > 宿主特征，并按模型名推断真实家族', () => {
  const fromArg = detectCurrentContext({
    currentProvider: 'antigravity',
    currentModel: 'claude-sonnet-5-5',
    env: {},
  })
  assert.equal(fromArg.provider, 'agy')
  assert.equal(fromArg.family, 'anthropic')
  assert.equal(fromArg.source, 'cli-arg')

  const fromEnv = detectCurrentContext({
    env: { CLAUDECODE: '1', ANTHROPIC_MODEL: 'claude-opus-5-5' },
  })
  assert.equal(fromEnv.provider, 'claude')
  assert.equal(fromEnv.family, 'anthropic')
  assert.equal(fromEnv.source, 'auto-detect')

  assert.equal(inferFamilyFromModel('gemini-4-neon-xhigh'), 'google')
  assert.equal(inferFamilyFromModel('helium-high'), 'google')
  assert.equal(inferFamilyFromModel('gemini-helium-high'), 'google')
  assert.equal(inferFamilyFromModel('deepseek-v4.1-flash'), 'deepseek')
  assert.equal(inferFamilyFromModel('k3.1-pro'), 'moonshot')
})

test('AGY 跨家默认日常走 gemini-helium-medium，--deep 自动升档 gemini-4-neon-medium 且支持环境变量覆盖', () => {
  const routine = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(routine.selected.provider, 'agy')
  assert.equal(routine.selected.model, 'gemini-helium-medium')

  const deep = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    overrides: { deep: true },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(deep.selected.provider, 'agy')
  assert.equal(deep.selected.model, 'gemini-4-neon-medium')

  const overridden = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_AGY_DEEP_MODEL: 'gemini-4-neon-xhigh' },
    overrides: { deep: true },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(overridden.selected.model, 'gemini-4-neon-xhigh')
})

test('Orca 可用时默认走 Orca 通道，并跳过同家族与排除列表', () => {
  const plan = selectCrossVerifier({
    current: { provider: 'agy', model: 'gemini-4-neon-high', family: 'google', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_CROSS_EXCLUDE: 'codex' },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(plan.mode, 'cross_ready')
  assert.equal(plan.selected.provider, 'claude')
  assert.equal(plan.selected.transport, 'orca')
  assert.equal(plan.selected.orcaAgent, 'claude')
  assert.ok(plan.skipped.some((s) => s.provider === 'agy'))
  assert.ok(plan.skipped.some((s) => s.provider === 'codex' && s.reason.includes('排除')))
})

test('模型家族级防撞家：Codex 底层跑 DeepSeek 时与 DSH 视为同家族跳过', () => {
  const plan = selectCrossVerifier({
    current: { provider: 'dsh', model: 'deepseek-v4.1-flash', family: 'deepseek', source: 'cli-arg' },
    env: {
      WEICOZ_VERIFY_CROSS_PRIORITY: 'codex,kimi',
      WEICOZ_VERIFY_CODEX_MODEL: 'auto/deepseek-v4.1-flash',
    },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(plan.mode, 'cross_ready')
  assert.equal(plan.selected.provider, 'kimi')
  assert.ok(plan.skipped.some((s) => s.provider === 'codex' && s.reason.includes('同家族')))
})

test('三层传输层自动降级：Orca 不可用时，原生支持 ACP 选 ACP，无 ACP 选 CLI', () => {
  const acpPlan = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaDown,
    commandExists: onlyInstalled('agy', 'claude'),
  })
  assert.equal(acpPlan.mode, 'cross_ready')
  assert.equal(acpPlan.selected.provider, 'agy')
  assert.equal(acpPlan.selected.transport, 'acp')
  assert.deepEqual(acpPlan.selected.transportDetail.args, ['acp'])

  const cliPlan = selectCrossVerifier({
    current: { provider: 'agy', model: 'gemini-4-neon-high', family: 'google', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_CROSS_EXCLUDE: 'codex' },
    probeOrca: orcaDown,
    commandExists: onlyInstalled('agy', 'claude'),
  })
  assert.equal(cliPlan.mode, 'cross_ready')
  assert.equal(cliPlan.selected.provider, 'claude')
  assert.equal(cliPlan.selected.transport, 'cli')
})

test('单 Harness / 单模型环境：默认静默优雅降级为同家独立子代理；用户显式要求跨家时才阻断', () => {
  const degraded = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaDown,
    commandExists: onlyInstalled('claude'),
  })
  assert.equal(degraded.mode, 'fallback_subagent')
  assert.equal(degraded.fallback, true)
  assert.equal(degraded.selected, null)

  const required = selectCrossVerifier({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_CROSS_REQUIRED: '1' },
    probeOrca: orcaDown,
    commandExists: onlyInstalled('claude'),
  })
  assert.equal(required.mode, 'missing_required')
  assert.equal(required.fallback, false)
})

test('Orca 派单参数拼装与证据包包含当前模型信息', () => {
  const spec = buildEvidenceSpec({
    projectDir: '/Users/developer/demo',
    baseBranch: 'main',
    verifyCommand: 'pnpm verify:web',
    conclusionLine: '结论：通过',
    verifyOutput: '✅ build\n结论：通过',
    diffStat: ' src/a.ts | 4 ++--',
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic' },
    target: { provider: 'agy', model: 'gemini-4-neon-high', family: 'google', transport: 'orca' },
  })
  assert.match(spec, /claude-sonnet-5-5/)
  assert.match(spec, /gemini-4-neon-high/)
  assert.match(spec, /结论：通过/)

  const orca = buildOrcaStartArgs({
    orcaBin: 'orca',
    target: { orcaAgent: 'antigravity', model: 'gemini-4-neon-medium', supportsOrcaModel: true },
    specPath: '/tmp/spec.md',
  })
  assert.ok(orca.args.includes('--spec-file'))
  assert.ok(orca.args.includes('--environment'))
  assert.ok(orca.args.includes('antigravity'))
  assert.ok(orca.args.includes('gemini-4-neon'))
  assert.ok(orca.args.includes('--effort'))
  assert.ok(orca.args.includes('medium'))
})

test('核查结论解析：口头标 pass 但含阻塞/高级缺陷时自动升格为 fail', () => {
  const res = parseReviewVerdict('```json\n{"verdict":"pass","summary":"看起来可以","findings":[{"severity":"阻塞","category":"假测试","summary":"断言被删除","evidence":"test.js:12"}]}\n```')
  assert.equal(res.parsed, true)
  assert.equal(res.verdict, 'fail')
  assert.equal(res.findings.length, 1)
})

test('ACP 客户端只读握手并拒绝写权限请求', async () => {
  const mockServer = `
    let buf = '';
    process.stdin.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      let i;
      while ((i = buf.indexOf('\\n')) !== -1) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        const msg = JSON.parse(line);
        if (msg.method === 'initialize') {
          console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { protocolVersion: 1 } }));
        } else if (msg.method === 'session/new') {
          console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { sessionId: 's-1' } }));
        } else if (msg.method === 'session/prompt') {
          console.log(JSON.stringify({ jsonrpc: '2.0', id: 99, method: 'session/requestPermission', params: { kind: 'write' } }));
          console.log(JSON.stringify({ jsonrpc: '2.0', method: 'session/update', params: { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: '{"verdict":"pass","summary":"核查一致","findings":[]}' } } } }));
          console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { stopReason: 'end_turn' } }));
        }
      }
    });
  `
  const out = await runAcpReview({
    cmd: process.execPath,
    args: ['-e', mockServer],
    prompt: '核查测试',
    timeoutMs: 5000,
  })
  const parsed = parseReviewVerdict(out)
  assert.equal(parsed.verdict, 'pass')
  assert.equal(parsed.summary, '核查一致')
})

test('CLI doctor 与 --require-cross 退出码符合预期', () => {
  const r = spawnSync(process.execPath, [
    cliPath, 'doctor',
    '--current-provider', 'agy',
    '--current-model', 'gemini-4-neon-high',
    '--priority', 'agy',
    '--require-cross',
  ], { encoding: 'utf8' })
  assert.equal(r.status, 3)
  const payload = JSON.parse(r.stdout)
  assert.equal(payload.mode, 'missing_required')
})
