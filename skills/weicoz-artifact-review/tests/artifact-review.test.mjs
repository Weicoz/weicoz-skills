import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  DEFAULT_PRIORITY,
  buildOrcaStartArgs,
  buildReviewSpec,
  detectCurrentContext,
  inferFamilyFromModel,
  parseArtifactVerdict,
  runAcpReview,
  selectReviewers,
  synthesizeReviews,
} from '../scripts/artifact-review.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const cliPath = join(here, '..', 'scripts', 'artifact-review.mjs')

const allInstalled = () => true
const onlyInstalled = (...bins) => (b) => bins.includes(b)
const orcaUp = () => ({ available: true, bin: 'orca', reason: 'ok' })
const orcaDown = () => ({ available: false, bin: 'orca', reason: '未安装' })

test('开源默认优先级为 agy > codex > claude > kimi > dsh，且自动继承 WEICOZ_VERIFY_CROSS_EXCLUDE', () => {
  assert.deepEqual(DEFAULT_PRIORITY, ['agy', 'codex', 'claude', 'kimi', 'dsh'])
  const agyPlan = selectReviewers({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(agyPlan.selected[0].provider, 'agy')
  assert.equal(agyPlan.selected[0].model, 'gemini-4-neon-medium')
  const orcaArgs = buildOrcaStartArgs({
    orcaBin: 'orca',
    target: agyPlan.selected[0],
    specPath: '/tmp/ar.md',
  })
  assert.ok(orcaArgs.args.includes('gemini-4-neon'))
  assert.ok(orcaArgs.args.includes('--effort'))
  assert.ok(orcaArgs.args.includes('medium'))

  const plan = selectReviewers({
    current: { provider: 'agy', model: 'gemini-4-neon-medium', family: 'google', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_CROSS_EXCLUDE: 'codex' },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(plan.status, 'cross_ready')
  assert.equal(plan.selected.length, 1)
  assert.equal(plan.selected[0].provider, 'claude')
  assert.equal(plan.selected[0].transport, 'orca')
})

test('panel 模式选出多位互不相同模型家族的审查者，避免同家族撞家', () => {
  const plan = selectReviewers({
    current: { provider: 'agy', model: 'gemini-4-neon-high', family: 'google', source: 'cli-arg' },
    env: { WEICOZ_VERIFY_CROSS_EXCLUDE: 'codex' },
    overrides: { mode: 'panel', reviewers: 3 },
    probeOrca: orcaUp,
    commandExists: allInstalled,
  })
  assert.equal(plan.status, 'cross_ready')
  assert.deepEqual(plan.selected.map((s) => s.provider), ['claude', 'kimi', 'dsh'])
  assert.deepEqual(plan.selected.map((s) => s.family), ['anthropic', 'moonshot', 'deepseek'])
})

test('无 Orca 时自动按 ACP > CLI 降级；单 Harness 自动降级同家子代理，--require-cross 才阻断', () => {
  const acpPlan = selectReviewers({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaDown,
    commandExists: onlyInstalled('claude', 'kimi'),
  })
  assert.equal(acpPlan.selected[0].provider, 'kimi')
  assert.equal(acpPlan.selected[0].transport, 'acp')

  const degraded = selectReviewers({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: {},
    probeOrca: orcaDown,
    commandExists: onlyInstalled('claude'),
  })
  assert.equal(degraded.status, 'fallback_subagent')
  assert.equal(degraded.fallback, true)

  const required = selectReviewers({
    current: { provider: 'claude', model: 'claude-sonnet-5-5', family: 'anthropic', source: 'cli-arg' },
    env: { WEICOZ_ARTIFACT_REVIEW_REQUIRED: '1' },
    probeOrca: orcaDown,
    commandExists: onlyInstalled('claude'),
  })
  assert.equal(required.status, 'missing_required')
  assert.equal(required.fallback, false)
})

test('detectCurrentContext 支持专用环境变量优先于 WEICOZ_VERIFY 兜底', () => {
  const ctx = detectCurrentContext({
    env: {
      WEICOZ_VERIFY_CURRENT_PROVIDER: 'claude',
      WEICOZ_ARTIFACT_REVIEW_CURRENT_PROVIDER: 'kimi',
      WEICOZ_ARTIFACT_REVIEW_CURRENT_MODEL: 'k3.1-pro',
    },
  })
  assert.equal(ctx.provider, 'kimi')
  assert.equal(ctx.family, 'moonshot')
  assert.equal(inferFamilyFromModel('helium-high'), 'google')
  assert.equal(inferFamilyFromModel('gemini-helium-high'), 'google')
})

test('盲审 spec 打包成果内容与发起模型，parseArtifactVerdict 防止口头 pass 漏阻塞项', () => {
  const spec = buildReviewSpec({
    title: '架构重构方案',
    kind: 'plan',
    round: 1,
    goal: '降低 50% 延迟',
    constraints: '零停机切换',
    artifacts: [{ path: '/tmp/plan.md', name: 'plan.md', missing: false, content: '# 方案正文\n延迟预算 20ms', truncated: false }],
    current: { provider: 'agy', model: 'gemini-4-neon-high', family: 'google' },
    target: { provider: 'claude', model: '', family: 'anthropic', transport: 'orca' },
  })
  assert.match(spec, /架构重构方案/)
  assert.match(spec, /延迟预算 20ms/)
  assert.match(spec, /gemini-4-neon-high/)

  const parsed = parseArtifactVerdict('```json\n{"verdict":"pass","summary":"总体不错","findings":[{"severity":"阻塞","dimension":"可行性","title":"缺少回滚","issue":"迁移不可逆","evidence":"第3节"}]}\n```', 'claude', 'anthropic')
  assert.equal(parsed.verdict, 'revise')
  assert.equal(parsed.findings.length, 1)
})

test('synthesizeReviews 合并多路共识缺陷、保留独见风险并标注分歧', () => {
  const r1 = {
    reviewer: 'subagent-agy',
    family: 'google',
    verdict: 'revise',
    summary: '电源冗余不足',
    findings: [
      { severity: '高', dimension: '可行性', title: '电池续航估算偏乐观', issue: '未计入待机漏电', evidence: '第2.1节' },
      { severity: '中', dimension: '可验收性', title: '缺少压测指标', issue: '无温升阈值', evidence: '第5节' },
    ],
    openQuestions: ['是否接受整机增重 15g？'],
  }
  const r2 = {
    reviewer: 'claude',
    family: 'anthropic',
    verdict: 'pass',
    summary: '主架构可行但需补续航校验',
    findings: [
      { severity: '阻塞', dimension: '可行性', title: '电池续航估算偏乐观', issue: '24h 录音功耗超 30%', evidence: '第2.1节表格' },
    ],
    openQuestions: ['是否接受整机增重 15g？'],
  }
  const agg = synthesizeReviews([r1, r2])
  assert.equal(agg.overallVerdict, 'revise')
  assert.equal(agg.hasConflict, true)
  assert.equal(agg.consensusFindings.length, 1)
  assert.equal(agg.consensusFindings[0].severity, '阻塞')
  assert.deepEqual(agg.consensusFindings[0].reviewers, ['subagent-agy', 'claude'])
  assert.equal(agg.uniqueFindings.length, 1)
  assert.equal(agg.openQuestions.length, 1)
  assert.match(agg.markdown, /强共识缺陷/)
  assert.match(agg.markdown, /电池续航估算偏乐观/)
})

test('ACP 只读握手与权限拦截正常完成', async () => {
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
        if (msg.method === 'initialize') console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { protocolVersion: 1 } }));
        else if (msg.method === 'session/new') console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { sessionId: 'ar-1' } }));
        else if (msg.method === 'session/prompt') {
          console.log(JSON.stringify({ jsonrpc: '2.0', method: 'session/update', params: { update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: '{"verdict":"pass","summary":"方案闭环","findings":[]}' } } } }));
          console.log(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { stopReason: 'end_turn' } }));
        }
      }
    });
  `
  const out = await runAcpReview({ cmd: process.execPath, args: ['-e', mockServer], prompt: '审查测试', timeoutMs: 5000 })
  assert.equal(parseArtifactVerdict(out, 'kimi', 'moonshot').verdict, 'pass')
})

test('CLI synthesize 端到端聚合两份结果并落盘 Markdown 报告', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-ar-test-'))
  try {
    const f1 = join(dir, 'a.json')
    const f2 = join(dir, 'b.json')
    const md = join(dir, 'summary.md')
    writeFileSync(f1, JSON.stringify({ reviewer: 'subagent', family: 'google', verdict: 'revise', summary: 'A路', findings: [{ severity: '高', dimension: '逻辑自洽', title: '接口口径冲突', issue: '字段名不一致', evidence: '3.2' }] }))
    writeFileSync(f2, JSON.stringify({ reviewer: 'claude', family: 'anthropic', verdict: 'revise', summary: 'B路', findings: [{ severity: '高', dimension: '逻辑自洽', title: '接口口径冲突', issue: 'A与B定义不同', evidence: '3.2' }] }))
    const r = spawnSync(process.execPath, [cliPath, 'synthesize', '--inputs', `${f1},${f2}`, '--out', md], { encoding: 'utf8' })
    assert.equal(r.status, 0)
    const reportText = readFileSync(md, 'utf8')
    assert.match(reportText, /接口口径冲突/)
    assert.match(reportText, /subagent、claude/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('CLI 通过符号链接入口调用 doctor 仍能正常执行', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-ar-link-'))
  try {
    const linkPath = join(dir, 'artifact-review-link.mjs')
    symlinkSync(cliPath, linkPath)
    const r = spawnSync(process.execPath, [linkPath, 'doctor', '--current-provider', 'agy', '--current-model', 'gemini-4-neon-medium'], { encoding: 'utf8' })
    assert.equal(r.status, 0)
    const payload = JSON.parse(r.stdout)
    assert.equal(payload.current.provider, 'agy')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
