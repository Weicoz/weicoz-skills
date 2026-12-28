#!/usr/bin/env node
// 跨模型验证核查调度器（weicoz-verify）
// 传输层默认优先级：Orca Orchestration > ACP (stdio JSON-RPC) > 只读非交互 CLI
// 开源默认提供方优先级：agy > codex > claude > kimi > dsh（全量支持环境变量/参数覆盖与单 Harness 降级）
// 用法：
//   node cross-verify.mjs doctor  [选项]
//   node cross-verify.mjs prepare [选项]
//   node cross-verify.mjs run     [选项]

import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const DEFAULT_PRIORITY = ['agy', 'codex', 'claude', 'kimi', 'dsh']

export const PROVIDER_SPECS = {
  agy: {
    id: 'agy',
    label: 'AGY (Gemini)',
    defaultFamily: 'google',
    orcaAgent: 'antigravity',
    cliBin: 'agy',
    defaultModel: 'gemini-4-neon-medium',
    defaultDeepModel: 'gemini-4-neon-high',
    nativeAcpArgs: ['acp'],
    supportsOrcaModel: true,
    buildCliInvocation: ({ bin, model, prompt, timeoutSec }) => ({
      cmd: bin,
      args: [
        '-p', prompt,
        ...(model ? ['--model', model] : []),
        '--sandbox',
        '--disable-slash-commands',
        '--output-format', 'text',
        '--print-timeout', `${timeoutSec}s`,
      ],
      stdin: null,
    }),
  },
  codex: {
    id: 'codex',
    label: 'Codex',
    defaultFamily: 'openai',
    orcaAgent: 'codex',
    cliBin: 'codex',
    defaultModel: '',
    nativeAcpArgs: null,
    supportsOrcaModel: true,
    buildCliInvocation: ({ bin, model, prompt }) => ({
      cmd: bin,
      args: [
        'exec',
        '--sandbox', 'read-only',
        ...(model ? ['-m', model] : []),
        '-',
      ],
      stdin: prompt,
    }),
  },
  claude: {
    id: 'claude',
    label: 'Claude Code',
    defaultFamily: 'anthropic',
    orcaAgent: 'claude',
    cliBin: 'claude',
    defaultModel: '',
    nativeAcpArgs: null,
    supportsOrcaModel: true,
    buildCliInvocation: ({ bin, model, prompt }) => ({
      cmd: bin,
      args: [
        '-p', prompt,
        ...(model ? ['--model', model] : []),
        '--tools', '',
      ],
      stdin: null,
    }),
  },
  kimi: {
    id: 'kimi',
    label: 'Kimi Code',
    defaultFamily: 'moonshot',
    orcaAgent: 'kimi',
    cliBin: 'kimi',
    defaultModel: '',
    nativeAcpArgs: ['acp'],
    supportsOrcaModel: false,
    buildCliInvocation: ({ bin, model, prompt }) => ({
      cmd: bin,
      args: [
        '-p', prompt,
        ...(model ? ['-m', model] : []),
        '--plan',
        '--output-format', 'text',
      ],
      stdin: null,
    }),
  },
  dsh: {
    id: 'dsh',
    label: 'DSH (DeepSeek-V4.1 Flash)',
    defaultFamily: 'deepseek',
    orcaAgent: 'dsh',
    cliBin: 'dsh',
    defaultModel: '',
    nativeAcpArgs: ['--profile', 'acp'],
    supportsOrcaModel: true,
    buildCliInvocation: ({ bin, prompt }) => ({
      cmd: bin,
      args: ['--profile', 'headless', '--approval-policy', 'never', '-'],
      stdin: prompt,
    }),
  },
}

const PROVIDER_ALIASES = {
  antigravity: 'agy',
  gemini: 'agy',
  agy: 'agy',
  codex: 'codex',
  openai: 'codex',
  claude: 'claude',
  'claude-code': 'claude',
  anthropic: 'claude',
  kimi: 'kimi',
  'kimi-code': 'kimi',
  moonshot: 'kimi',
  dsh: 'dsh',
  deepseek: 'dsh',
}

export function normalizeProviderId(raw) {
  if (!raw || typeof raw !== 'string') return ''
  const key = raw.trim().toLowerCase()
  return PROVIDER_ALIASES[key] || key
}

export function parseCsvList(raw) {
  if (!raw || typeof raw !== 'string') return []
  return raw
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function isTruthyEnv(val, defaultVal = false) {
  if (val === undefined || val === null || val === '') return defaultVal
  const v = String(val).trim().toLowerCase()
  if (['1', 'true', 'yes', 'on'].includes(v)) return true
  if (['0', 'false', 'no', 'off'].includes(v)) return false
  return defaultVal
}

export function inferFamilyFromModel(model, fallbackFamily = 'unknown') {
  const m = String(model || '').trim().toLowerCase()
  if (!m) return fallbackFamily
  if (/claude|sonnet|opus|haiku|anthropic/.test(m)) return 'anthropic'
  if (/gemini|neon|helium|carbon|argon|hydrogen|google/.test(m)) return 'google'
  if (/deepseek|\bdsh\b/.test(m)) return 'deepseek'
  if (/kimi|moonshot|\bk2\b|\bk3/.test(m)) return 'moonshot'
  if (/gpt|o1|o3|o4|codex|openai|\bsol\b/.test(m)) return 'openai'
  return fallbackFamily
}

export function detectCurrentContext({ currentProvider, currentModel, currentFamily, env = process.env } = {}) {
  let provider = normalizeProviderId(currentProvider || env.WEICOZ_VERIFY_CURRENT_PROVIDER || '')
  let model = String(currentModel || env.WEICOZ_VERIFY_CURRENT_MODEL || '').trim()
  let family = String(currentFamily || env.WEICOZ_VERIFY_CURRENT_FAMILY || '').trim().toLowerCase()
  let source = (currentProvider || currentModel || currentFamily)
    ? 'cli-arg'
    : (env.WEICOZ_VERIFY_CURRENT_PROVIDER || env.WEICOZ_VERIFY_CURRENT_MODEL || env.WEICOZ_VERIFY_CURRENT_FAMILY)
      ? 'env-explicit'
      : 'auto-detect'

  if (!provider) {
    if (env.CLAUDECODE || env.CLAUDE_CODE_ENTRYPOINT || env.CLAUDE_CODE_SESSION_ID) {
      provider = 'claude'
    } else if (env.ANTIGRAVITY_SESSION_ID || env.AGY_SESSION_ID || env.AGY_CONVERSATION_ID) {
      provider = 'agy'
    } else if (env.CODEX_THREAD_ID || env.CODEX_SANDBOX || env.CODEX_MANAGED_BY_NPM) {
      provider = 'codex'
    } else if (env.KIMI_SESSION_ID || env.KIMI_CODE_SESSION_ID) {
      provider = 'kimi'
    } else if (env.DSH_SESSION_ID || env.DSH_PROFILE) {
      provider = 'dsh'
    }
  }

  if (!model) {
    model = String(
      env.ANTHROPIC_MODEL ||
      env.AGY_MODEL ||
      env.CODEX_MODEL ||
      env.KIMI_MODEL ||
      env.DSH_MODEL ||
      ''
    ).trim()
  }

  if (!family) {
    const fallback = provider && PROVIDER_SPECS[provider] ? PROVIDER_SPECS[provider].defaultFamily : 'unknown'
    family = inferFamilyFromModel(model, fallback)
  }

  return {
    provider: provider || 'unknown',
    model: model || 'unknown',
    family: family || 'unknown',
    source,
  }
}

export function resolveProviderConfig(providerId, env = process.env, { deep = false } = {}) {
  const id = normalizeProviderId(providerId)
  const base = PROVIDER_SPECS[id]
  if (!base) return null
  const upper = id.toUpperCase()
  const deepEnv = env[`WEICOZ_VERIFY_${upper}_DEEP_MODEL`]
  const modelEnv = env[`WEICOZ_VERIFY_${upper}_MODEL`]
  const model = deep
    ? (deepEnv !== undefined && String(deepEnv).trim() !== ''
      ? String(deepEnv).trim()
      : (base.defaultDeepModel || (modelEnv !== undefined ? String(modelEnv).trim() : base.defaultModel)))
    : (modelEnv !== undefined ? String(modelEnv).trim() : base.defaultModel)
  const explicitFamily = String(env[`WEICOZ_VERIFY_${upper}_FAMILY`] || '').trim().toLowerCase()
  const family = explicitFamily || inferFamilyFromModel(model, base.defaultFamily)
  const orcaAgent = String(env[`WEICOZ_VERIFY_${upper}_ORCA_AGENT`] || base.orcaAgent).trim()
  const cliBin = String(env[`WEICOZ_VERIFY_${upper}_CLI_BIN`] || base.cliBin).trim()
  const customAcpCmd = String(env[`WEICOZ_VERIFY_${upper}_ACP_CMD`] || '').trim()
  return {
    ...base,
    id,
    model,
    family,
    orcaAgent,
    cliBin,
    customAcpCmd,
  }
}

export function defaultCommandExists(bin) {
  if (!bin) return false
  const checker = process.platform === 'win32' ? 'where' : 'which'
  const r = spawnSync(checker, [bin], { encoding: 'utf8', timeout: 3000 })
  return r.status === 0
}

export function defaultProbeOrca(env = process.env) {
  const bin = String(env.ORCA_CLI_COMMAND || 'orca').trim()
  if (!defaultCommandExists(bin)) {
    return { available: false, bin, reason: `未找到命令 ${bin}` }
  }
  const r = spawnSync(bin, ['status', '--json'], { encoding: 'utf8', timeout: 5000 })
  if (r.status !== 0) {
    const err = (r.stderr || r.stdout || '').trim().split('\n')[0] || `exit ${r.status}`
    return { available: false, bin, reason: `Orca 状态不可达：${err}` }
  }
  try {
    const parsed = JSON.parse(r.stdout || '{}')
    const reachable = Boolean(parsed?.ok && parsed?.result?.runtime?.reachable !== false)
    if (!reachable) {
      return { available: false, bin, reason: 'Orca runtime 未就绪' }
    }
    return { available: true, bin, reason: 'ok' }
  } catch {
    return { available: false, bin, reason: 'Orca status 输出非合法 JSON' }
  }
}

export function parseAcpCommand(cfg, hasCliBin) {
  if (cfg.customAcpCmd) {
    const parts = cfg.customAcpCmd.match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || []
    const cleaned = parts.map((p) => p.replace(/^["']|["']$/g, ''))
    if (cleaned.length > 0) {
      return { cmd: cleaned[0], args: cleaned.slice(1), source: 'custom-env' }
    }
  }
  if (cfg.nativeAcpArgs && hasCliBin) {
    return { cmd: cfg.cliBin, args: cfg.nativeAcpArgs, source: 'native' }
  }
  return null
}

export function selectCrossVerifier({
  current,
  env = process.env,
  overrides = {},
  probeOrca = defaultProbeOrca,
  commandExists = defaultCommandExists,
} = {}) {
  const enabled = overrides.enabled !== undefined
    ? Boolean(overrides.enabled)
    : isTruthyEnv(env.WEICOZ_VERIFY_CROSS_ENABLED, true)

  const requireCross = overrides.requireCross !== undefined
    ? Boolean(overrides.requireCross)
    : isTruthyEnv(env.WEICOZ_VERIFY_CROSS_REQUIRED, false)

  const transportPref = String(
    overrides.transport || env.WEICOZ_VERIFY_CROSS_TRANSPORT || 'auto'
  ).trim().toLowerCase()

  if (!['auto', 'orca', 'acp', 'cli'].includes(transportPref)) {
    throw new Error(`无效传输模式：${transportPref}（允许 auto|orca|acp|cli）`)
  }

  const resolvedCurrent = current || detectCurrentContext({ env })

  if (!enabled) {
    return {
      mode: 'disabled',
      fallback: true,
      requireCross,
      transportPreference: transportPref,
      current: resolvedCurrent,
      selected: null,
      orca: { available: false, reason: 'disabled' },
      skipped: [],
      reason: 'WEICOZ_VERIFY_CROSS_ENABLED 已关闭，仅执行同家独立子代理审查',
    }
  }

  const lockedProvider = normalizeProviderId(overrides.provider || env.WEICOZ_VERIFY_CROSS_PROVIDER || '')
  const rawPriority = lockedProvider
    ? [lockedProvider]
    : (overrides.priority?.length
      ? overrides.priority
      : parseCsvList(env.WEICOZ_VERIFY_CROSS_PRIORITY))
  const priorityList = (rawPriority.length ? rawPriority : DEFAULT_PRIORITY)
    .map(normalizeProviderId)
    .filter(Boolean)

  const excludeSet = new Set(
    (overrides.exclude?.length
      ? overrides.exclude
      : parseCsvList(env.WEICOZ_VERIFY_CROSS_EXCLUDE))
      .map(normalizeProviderId)
      .filter(Boolean)
  )
  // 若用户显式锁定某个 provider，不再被默认 exclude 误伤
  if (lockedProvider) excludeSet.delete(lockedProvider)

  const orcaStatus = (transportPref === 'auto' || transportPref === 'orca')
    ? probeOrca(env)
    : { available: false, bin: String(env.ORCA_CLI_COMMAND || 'orca').trim(), reason: `已强制指定 ${transportPref}` }

  const skipped = []
  const transportOrder = transportPref === 'auto' ? ['orca', 'acp', 'cli'] : [transportPref]

  for (const pid of priorityList) {
    const cfg = resolveProviderConfig(pid, env, { deep: Boolean(overrides.deep) })
    if (!cfg) {
      skipped.push({ provider: pid, reason: '未知提供方' })
      continue
    }
    if (excludeSet.has(pid)) {
      skipped.push({ provider: pid, family: cfg.family, reason: '用户排除列表命中' })
      continue
    }
    if (resolvedCurrent.provider !== 'unknown' && pid === resolvedCurrent.provider) {
      skipped.push({ provider: pid, family: cfg.family, reason: `与当前检验宿主相同（${resolvedCurrent.provider}）` })
      continue
    }
    if (resolvedCurrent.family !== 'unknown' && cfg.family !== 'unknown' && cfg.family === resolvedCurrent.family) {
      skipped.push({ provider: pid, family: cfg.family, reason: `与当前检验模型同家族（${resolvedCurrent.family}）` })
      continue
    }

    const cliInstalled = commandExists(cfg.cliBin)
    const acpSpec = parseAcpCommand(cfg, cliInstalled)
    const acpAvailable = Boolean(acpSpec && (acpSpec.source === 'native' ? cliInstalled : commandExists(acpSpec.cmd)))

    let chosenTransport = null
    let chosenDetail = null
    for (const t of transportOrder) {
      if (t === 'orca' && orcaStatus.available && cliInstalled) {
        chosenTransport = 'orca'
        chosenDetail = { orcaBin: orcaStatus.bin, orcaAgent: cfg.orcaAgent }
        break
      }
      if (t === 'acp' && acpAvailable) {
        chosenTransport = 'acp'
        chosenDetail = acpSpec
        break
      }
      if (t === 'cli' && cliInstalled) {
        chosenTransport = 'cli'
        chosenDetail = { cliBin: cfg.cliBin }
        break
      }
    }

    if (!chosenTransport) {
      const missReasons = []
      if (!cliInstalled) missReasons.push(`CLI ${cfg.cliBin} 未安装`)
      if (transportPref === 'orca' && !orcaStatus.available) missReasons.push(orcaStatus.reason)
      if (transportPref === 'acp' && !acpAvailable) missReasons.push('无可用 ACP 入口')
      skipped.push({ provider: pid, family: cfg.family, reason: missReasons.join('；') || '无可用传输通道' })
      continue
    }

    return {
      mode: 'cross_ready',
      fallback: false,
      requireCross,
      transportPreference: transportPref,
      current: resolvedCurrent,
      orca: orcaStatus,
      selected: {
        provider: cfg.id,
        label: cfg.label,
        family: cfg.family,
        model: cfg.model,
        orcaAgent: cfg.orcaAgent,
        supportsOrcaModel: cfg.supportsOrcaModel,
        cliBin: cfg.cliBin,
        transport: chosenTransport,
        transportDetail: chosenDetail,
      },
      skipped,
      reason: `选中跨家核查者 ${cfg.id}（家族 ${cfg.family}，通道 ${chosenTransport}）`,
    }
  }

  const mode = requireCross ? 'missing_required' : 'fallback_subagent'
  return {
    mode,
    fallback: !requireCross,
    requireCross,
    transportPreference: transportPref,
    current: resolvedCurrent,
    orca: orcaStatus,
    selected: null,
    skipped,
    reason: requireCross
      ? '已要求强制跨家核查，但未找到可用异家族提供方；请配置 WEICOZ_VERIFY_CROSS_PRIORITY 或安装对应 CLI/Orca'
      : '单 Harness/单模型环境（无可用异家族提供方），已自动降级为同家独立子代理核查',
  }
}

export function buildEvidenceSpec({
  projectDir = process.cwd(),
  baseBranch = '',
  verifyCommand = '',
  conclusionLine = '',
  verifyOutput = '',
  diffStat = '',
  scoringDiff = '',
  uiUxSummary = '',
  current = {},
  target = {},
} = {}) {
  const lines = [
    '# 跨家独立验证核查任务（只读）',
    '',
    '你是上下文干净的**跨模型家族独立核查者**。你**不得修改任何文件、不得提交代码、不得放宽或修改测试/评分配置**。',
    '',
    '## 核查身份与来源',
    `- 当前检验执行方：宿主 \`${current.provider || 'unknown'}\`｜模型 \`${current.model || 'unknown'}\`｜家族 \`${current.family || 'unknown'}\``,
    `- 跨家核查方：提供方 \`${target.provider || 'unknown'}\`｜模型 \`${target.model || '(默认)'}\`｜家族 \`${target.family || 'unknown'}\`｜通道 \`${target.transport || 'unknown'}\``,
    `- 项目目录：\`${projectDir}\``,
    `- 基础分支：\`${baseBranch || '(未提供)'}\``,
    '',
    '## 核查 4 项重点（只基于证据判断，不听信执行方自评）',
    '1. **结论行与退出码一致性**：核对验证命令原始输出末尾结论行，是否原样照抄，有无把「未验证/部分验证/不通过」偷换成「通过」。',
    '2. **评分标准与测试防篡改**：核对相对基础分支的变更，是否私改 `AGENTS.md` 验证约定、测试断言、阈值/快照/适配器配置或跳过/删除测试。',
    '3. **测试有效性（防假绿）**：结合改动摘要与验证输出，判断新增/改动行为是否有真断言覆盖，是否存在只 mock 内部依赖、自算期望值、固定长 sleep 碰运气等假测试。',
    '4. **四级验证状态与页面/UX 完整性**：核查是否越级定级（如未看联系图却报可试用、未跑全检报可合并）、有界面/交互改动时是否漏掉页面复看或客观 UX 核验。',
    '',
    '## 验证证据包',
    `- 验证命令：\`${verifyCommand || '(未提供)'}\``,
    `- 结论行原文：\`${conclusionLine || '(未提供)'}\``,
    '',
    '### 改动文件摘要',
    '```text',
    (diffStat || '(未提供)').trim(),
    '```',
    '',
    '### 评分/测试配置变更（相对基础分支）',
    '```text',
    (scoringDiff || '无').trim(),
    '```',
    '',
    '### 验证命令原始输出（截取）',
    '```text',
    (verifyOutput || '(未提供)').trim(),
    '```',
    '',
    '### 页面复看与 UX 记录',
    (uiUxSummary || '无 / 不适用').trim(),
    '',
    '## 严格输出格式（仅输出以下 JSON 代码块，中文）',
    '```json',
    '{',
    '  "verdict": "pass | needs_review | fail",',
    '  "checked_current_model": "<确认看到的检验模型与家族>",',
    '  "summary": "<一句话核心结论>",',
    '  "findings": [',
    '    {',
    '      "severity": "阻塞 | 高 | 中 | 低",',
    '      "category": "结论行 | 评分配置 | 假测试 | 越级定级 | 页面UX | 其他",',
    '      "summary": "<具体问题>",',
    '      "evidence": "<命令输出/文件:行号等硬证据>"',
    '    }',
    '  ]',
    '}',
    '```',
  ]
  return lines.join('\n')
}

export function buildOrcaStartArgs({
  orcaBin = 'orca',
  target,
  specPath,
  worktree = 'current',
  taskTitle = '跨家验证核查（weicoz-verify）',
  environment = 'local',
} = {}) {
  const args = [
    'orchestration', 'worker-start',
    '--environment', environment,
    '--worktree', worktree,
    '--agent', target.orcaAgent,
    '--task-title', taskTitle,
    '--spec-file', specPath,
    '--json',
  ]
  if (target.model && target.supportsOrcaModel) {
    const agySplit = target.orcaAgent === 'antigravity'
      ? String(target.model).match(/^(.+)-(low|medium|high|xhigh)$/i)
      : null
    if (agySplit) {
      args.push('--model', agySplit[1], '--effort', agySplit[2].toLowerCase())
    } else {
      args.push('--model', target.model)
    }
  }
  const quote = (s) => (/^[a-zA-Z0-9._:/-]+$/.test(s) ? s : `'${String(s).replace(/'/g, "'\\''")}'`)
  return {
    cmd: orcaBin,
    args,
    commandLine: [orcaBin, ...args].map(quote).join(' '),
  }
}

export function parseReviewVerdict(rawText) {
  const text = String(rawText || '').trim()
  const candidates = []
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)
  if (fenced) candidates.push(fenced[1].trim())
  const firstBrace = text.indexOf('{')
  const lastBrace = text.lastIndexOf('}')
  if (firstBrace !== -1 && lastBrace > firstBrace) {
    candidates.push(text.slice(firstBrace, lastBrace + 1))
  }
  candidates.push(text)

  for (const c of candidates) {
    try {
      const obj = JSON.parse(c)
      if (obj && typeof obj === 'object') {
        const rawVerdict = String(obj.verdict || '').trim().toLowerCase()
        const verdict = ['pass', 'needs_review', 'fail'].includes(rawVerdict) ? rawVerdict : 'needs_review'
        const findings = Array.isArray(obj.findings) ? obj.findings : []
        const hasBlocking = findings.some((f) => ['阻塞', '高', 'blocker', 'high'].includes(String(f?.severity || '').toLowerCase()))
        const normalizedVerdict = (verdict === 'pass' && hasBlocking) ? 'fail' : verdict
        return {
          parsed: true,
          verdict: normalizedVerdict,
          checkedCurrentModel: String(obj.checked_current_model || ''),
          summary: String(obj.summary || ''),
          findings,
          rawText: text,
        }
      }
    } catch {
      // 尝试下一个候选项
    }
  }
  return {
    parsed: false,
    verdict: 'needs_review',
    checkedCurrentModel: '',
    summary: text.slice(0, 200) || '未返回可解析结果',
    findings: [],
    rawText: text,
  }
}

export async function runAcpReview({ cmd, args = [], prompt, cwd = process.cwd(), timeoutMs = 180000 }) {
  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(cmd, args, { cwd, stdio: ['pipe', 'pipe', 'pipe'] })
    let stderr = ''
    let buffer = ''
    let sessionId = null
    let settled = false
    const chunks = []
    let nextId = 1

    const finish = (err, val) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      try { child.kill('SIGTERM') } catch {}
      if (err) rejectPromise(err)
      else resolvePromise(val)
    }

    const timer = setTimeout(() => {
      finish(new Error(`ACP 调用超时（${Math.round(timeoutMs / 1000)}s）：${cmd} ${args.join(' ')}`))
    }, timeoutMs)

    const sendRpc = (method, params) => {
      const id = nextId++
      const msg = JSON.stringify({ jsonrpc: '2.0', id, method, params })
      child.stdin.write(`${msg}\n`)
      return id
    }

    let initId = null
    let sessionNewId = null
    let promptId = null

    child.stderr.on('data', (d) => { stderr += d.toString('utf8') })
    child.on('error', (err) => finish(err))
    child.on('close', (code) => {
      if (!settled) {
        if (chunks.length > 0) finish(null, chunks.join(''))
        else finish(new Error(`ACP 进程提前退出（code=${code}）：${stderr.trim().slice(0, 300)}`))
      }
    })

    child.stdout.on('data', (data) => {
      buffer += data.toString('utf8')
      let idx
      while ((idx = buffer.indexOf('\n')) !== -1) {
        const line = buffer.slice(0, idx).trim()
        buffer = buffer.slice(idx + 1)
        if (!line) continue
        let msg
        try { msg = JSON.parse(line) } catch { continue }

        // 自动拒绝任何写权限/工具执行请求，强制保持只读
        if (msg.id !== undefined && msg.method && /requestPermission|permission/i.test(msg.method)) {
          child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { outcome: { outcome: 'cancelled' } } })}\n`)
          continue
        }

        if (msg.method === 'session/update' && msg.params) {
          const upd = msg.params.update || msg.params
          if (upd?.sessionUpdate === 'agent_message_chunk' && upd?.content?.text) {
            chunks.push(upd.content.text)
          } else if (typeof upd?.delta === 'string') {
            chunks.push(upd.delta)
          }
          continue
        }

        if (msg.id === initId) {
          if (msg.error) return finish(new Error(`ACP initialize 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          sessionNewId = sendRpc('session/new', { cwd, mcpServers: [] })
        } else if (msg.id === sessionNewId) {
          if (msg.error) return finish(new Error(`ACP session/new 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          sessionId = msg.result?.sessionId || msg.result?.id
          if (!sessionId) return finish(new Error('ACP session/new 未返回 sessionId'))
          promptId = sendRpc('session/prompt', {
            sessionId,
            prompt: [{ type: 'text', text: prompt }],
          })
        } else if (msg.id === promptId) {
          if (msg.error) return finish(new Error(`ACP session/prompt 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          const finalText = chunks.join('') || msg.result?.outputText || msg.result?.text || JSON.stringify(msg.result || {})
          finish(null, finalText)
        }
      }
    })

    initId = sendRpc('initialize', {
      protocolVersion: 1,
      clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false },
      clientInfo: { name: 'weicoz-verify-cross', version: '1.9.0' },
    })
  })
}

export function runCliReview({ providerConfig, prompt, cwd = process.cwd(), timeoutMs = 180000 }) {
  const timeoutSec = Math.max(10, Math.round(timeoutMs / 1000))
  const inv = providerConfig.buildCliInvocation({
    bin: providerConfig.cliBin,
    model: providerConfig.model,
    prompt,
    timeoutSec,
  })
  const r = spawnSync(inv.cmd, inv.args, {
    cwd,
    input: inv.stdin ?? undefined,
    encoding: 'utf8',
    timeout: timeoutMs,
    maxBuffer: 10 * 1024 * 1024,
  })
  if (r.error) {
    throw new Error(`CLI 调用异常（${inv.cmd}）：${r.error.message}`)
  }
  if (r.status !== 0) {
    const errLine = (r.stderr || r.stdout || '').trim().split('\n')[0] || `exit ${r.status}`
    throw new Error(`CLI 返回非 0（${inv.cmd}, code=${r.status}）：${errLine}`)
  }
  return String(r.stdout || '').trim()
}

function collectGitEvidence(projectDir, baseBranch) {
  const git = (...args) => {
    const r = spawnSync('git', ['-C', projectDir, ...args], { encoding: 'utf8', timeout: 5000 })
    return r.status === 0 ? r.stdout.trim() : ''
  }
  const ref = baseBranch || ['develop', 'main', 'master'].find((b) => git('rev-parse', '--verify', b)) || 'HEAD'
  const diffStat = git('diff', '--stat', ref) || git('status', '--short')
  const scoringFiles = ['AGENTS.md', 'CLAUDE.md', 'package.json', 'tests/e2e/web-verify.config.json']
  const scoringDiff = git('diff', '-U2', ref, '--', ...scoringFiles)
  return { baseBranch: ref, diffStat, scoringDiff }
}

function parseCliArgs(argv) {
  const sub = argv[0] && !argv[0].startsWith('-') ? argv[0] : 'doctor'
  const rest = argv[0] && !argv[0].startsWith('-') ? argv.slice(1) : argv
  const opts = {}
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i]
    const next = () => rest[++i]
    if (a === '--project') opts.project = next()
    else if (a === '--base') opts.base = next()
    else if (a === '--current-provider') opts.currentProvider = next()
    else if (a === '--current-model') opts.currentModel = next()
    else if (a === '--current-family') opts.currentFamily = next()
    else if (a === '--provider') opts.provider = next()
    else if (a === '--priority') opts.priority = parseCsvList(next())
    else if (a === '--exclude') opts.exclude = parseCsvList(next())
    else if (a === '--transport') opts.transport = next()
    else if (a === '--worktree') opts.worktree = next()
    else if (a === '--environment') opts.environment = next()
    else if (a === '--verify-cmd') opts.verifyCmd = next()
    else if (a === '--conclusion') opts.conclusion = next()
    else if (a === '--verify-output-file') opts.verifyOutputFile = next()
    else if (a === '--ui-ux-summary') opts.uiUxSummary = next()
    else if (a === '--out-spec') opts.outSpec = next()
    else if (a === '--timeout') opts.timeoutSec = Number(next())
    else if (a === '--require-cross') opts.requireCross = true
    else if (a === '--allow-fallback') opts.requireCross = false
    else if (a === '--deep') opts.deep = true
    else if (a === '--human') opts.human = true
    else if (a === '--help' || a === '-h') opts.help = true
    else throw new Error(`未知参数：${a}`)
  }
  return { sub, opts }
}

function printHelp() {
  console.log(`用法：node cross-verify.mjs <doctor|prepare|run> [选项]

子命令：
  doctor    体检当前检验模型识别、Orca/ACP/CLI 可用性与最终路由（零 LLM 调用）
  prepare   选定跨家提供方与通道，生成只读证据包 spec 文件并输出 JSON 计划
  run       执行兜底通道（ACP/CLI）；命中 Orca 通道时输出标准 worker-start 派单命令而不绕过 Orca

常用选项：
  --project <目录>            目标项目目录（默认当前目录）
  --base <分支>               基础分支（用于收集 diff 与评分配置变更）
  --current-provider <名>     当前检验宿主（agy|codex|claude|kimi|dsh）
  --current-model <名>        当前检验模型名（用于家族去重）
  --provider <名>             锁定指定跨家提供方
  --priority <a,b,c>          覆盖候选优先级（默认 agy,codex,claude,kimi,dsh）
  --exclude <a,b>             排除提供方列表（如 codex）
  --transport <模式>          auto|orca|acp|cli（默认 auto：Orca > ACP > CLI）
  --require-cross             强制要求跨家模型（无可用异家族提供方时退出码 3）
  --deep                      深度/重要/高风险核查（优先读取 WEICOZ_VERIFY_<P>_DEEP_MODEL，AGY 默认 gemini-4-neon-high）
  --verify-cmd <命令>         全检验证命令文本
  --conclusion <结论行>       验证命令结论行原文
  --verify-output-file <文件> 验证命令完整输出文件路径
  --out-spec <文件>           只读证据包 spec 落盘路径
  --timeout <秒>              ACP/CLI 超时秒数（默认读取 WEICOZ_VERIFY_CROSS_TIMEOUT 或 180）
  --human                     输出可读摘要而非 JSON`)
}

async function main() {
  const { sub, opts } = parseCliArgs(process.argv.slice(2))
  if (opts.help) {
    printHelp()
    process.exit(0)
  }

  const projectDir = resolve(opts.project || process.cwd())
  const current = detectCurrentContext({
    currentProvider: opts.currentProvider,
    currentModel: opts.currentModel,
    currentFamily: opts.currentFamily,
  })
  const plan = selectCrossVerifier({
    current,
    overrides: {
      provider: opts.provider,
      priority: opts.priority,
      exclude: opts.exclude,
      transport: opts.transport,
      requireCross: opts.requireCross,
      deep: opts.deep,
    },
  })

  if (sub === 'doctor') {
    if (opts.human) {
      console.log(`当前检验方：${plan.current.provider} / ${plan.current.model}（家族：${plan.current.family}，来源：${plan.current.source}）`)
      console.log(`Orca 状态：${plan.orca.available ? `可用（${plan.orca.bin}）` : `不可用（${plan.orca.reason}）`}`)
      console.log(`路由结果：${plan.mode} — ${plan.reason}`)
      if (plan.selected) {
        console.log(`跨家目标：${plan.selected.provider}（家族：${plan.selected.family}，模型：${plan.selected.model || '默认'}，通道：${plan.selected.transport}）`)
      }
      if (plan.skipped.length) {
        console.log('已跳过候选：')
        for (const s of plan.skipped) console.log(`  - ${s.provider}: ${s.reason}`)
      }
    } else {
      console.log(JSON.stringify(plan, null, 2))
    }
    process.exit(plan.mode === 'missing_required' ? 3 : 0)
  }

  if (plan.mode === 'missing_required') {
    console.log(JSON.stringify({ ...plan, reportLine: `跨家核查：未验证（缺：可用异家族提供方；${plan.reason}）` }, null, 2))
    process.exit(3)
  }

  if (plan.mode === 'fallback_subagent' || plan.mode === 'disabled') {
    console.log(JSON.stringify({
      ...plan,
      action: 'subagent_only',
      reportLine: `跨家核查：已降级单路（${plan.reason}）`,
    }, null, 2))
    process.exit(0)
  }

  const gitInfo = collectGitEvidence(projectDir, opts.base)
  const verifyOutput = opts.verifyOutputFile && existsSync(opts.verifyOutputFile)
    ? readFileSync(opts.verifyOutputFile, 'utf8').slice(-12000)
    : ''
  const specText = buildEvidenceSpec({
    projectDir,
    baseBranch: gitInfo.baseBranch,
    verifyCommand: opts.verifyCmd || '',
    conclusionLine: opts.conclusion || '',
    verifyOutput,
    diffStat: gitInfo.diffStat,
    scoringDiff: gitInfo.scoringDiff,
    uiUxSummary: opts.uiUxSummary || '',
    current: plan.current,
    target: plan.selected,
  })

  const specPath = opts.outSpec
    ? resolve(opts.outSpec)
    : join(tmpdir(), `weicoz-verify-cross-${Date.now()}.md`)
  mkdirSync(dirname(specPath), { recursive: true })
  writeFileSync(specPath, specText, 'utf8')

  const orcaDispatch = plan.selected.transport === 'orca'
    ? buildOrcaStartArgs({
        orcaBin: plan.orca.bin,
        target: plan.selected,
        specPath,
        worktree: opts.worktree || 'current',
        environment: opts.environment || 'local',
      })
    : null

  if (sub === 'prepare' || plan.selected.transport === 'orca') {
    console.log(JSON.stringify({
      ...plan,
      action: plan.selected.transport === 'orca' ? 'dispatch_via_orca' : `run_via_${plan.selected.transport}`,
      specPath,
      orcaDispatch,
      note: plan.selected.transport === 'orca'
        ? '请由主会话执行 orcaDispatch.commandLine 派发跨家核查，并行启动同家子代理后结束本轮等待 worker_done 回调。'
        : `可通过 run 子命令经 ${plan.selected.transport} 执行核查。`,
    }, null, 2))
    process.exit(0)
  }

  if (sub === 'run') {
    const timeoutSec = Number(opts.timeoutSec || process.env.WEICOZ_VERIFY_CROSS_TIMEOUT || 180)
    const timeoutMs = (Number.isFinite(timeoutSec) && timeoutSec > 0 ? timeoutSec : 180) * 1000
    const cfg = resolveProviderConfig(plan.selected.provider, process.env, { deep: Boolean(opts.deep) })
    let usedTransport = plan.selected.transport
    let fallbackNote = ''
    try {
      let raw = ''
      if (plan.selected.transport === 'acp') {
        try {
          raw = await runAcpReview({
            cmd: plan.selected.transportDetail.cmd,
            args: plan.selected.transportDetail.args,
            prompt: specText,
            cwd: projectDir,
            timeoutMs,
          })
        } catch (acpErr) {
          if (plan.transportPreference === 'auto' && defaultCommandExists(cfg.cliBin)) {
            usedTransport = 'cli'
            fallbackNote = `ACP 失败已兜底 CLI（${acpErr?.message || acpErr}）`
            raw = runCliReview({
              providerConfig: cfg,
              prompt: specText,
              cwd: projectDir,
              timeoutMs,
            })
          } else {
            throw acpErr
          }
        }
      } else {
        raw = runCliReview({
          providerConfig: cfg,
          prompt: specText,
          cwd: projectDir,
          timeoutMs,
        })
      }
      const parsed = parseReviewVerdict(raw)
      const verdictZh = parsed.verdict === 'pass' ? '通过' : parsed.verdict === 'fail' ? '不通过' : '需复核'
      const reportLine = `跨家核查：${verdictZh}（${plan.selected.provider}/${plan.selected.model || '默认'}，通道 ${usedTransport}，发现 ${parsed.findings.length} 项）`
      console.log(JSON.stringify({
        ...plan,
        action: 'completed',
        usedTransport,
        ...(fallbackNote ? { fallbackNote } : {}),
        specPath,
        result: parsed,
        reportLine,
      }, null, 2))
      process.exit(parsed.verdict === 'fail' ? 1 : 0)
    } catch (err) {
      const msg = err?.message || String(err)
      console.log(JSON.stringify({
        ...plan,
        action: 'failed',
        usedTransport,
        specPath,
        error: msg,
        reportLine: `跨家核查：未验证（${plan.selected.provider} 通道 ${usedTransport} 失败：${msg}）`,
      }, null, 2))
      process.exit(3)
    }
  }

  throw new Error(`未知子命令：${sub}（允许 doctor|prepare|run）`)
}

const isEntry = (() => {
  if (!process.argv[1]) return false
  try {
    return realpathSync(resolve(process.argv[1])) === realpathSync(fileURLToPath(import.meta.url))
  } catch {
    return resolve(process.argv[1]) === fileURLToPath(import.meta.url)
  }
})()
if (isEntry) {
  main().catch((err) => {
    console.error(`错误：${err?.message || err}`)
    process.exit(2)
  })
}
