#!/usr/bin/env node
// 成果与方案双路/多端盲审调度器（weicoz-artifact-review）
// 面向设计方案、PRD、架构文档、调研报告或阶段交付成果：
// - dual 模式（默认）：同家独立子代理 + 1 家异厂模型盲审
// - panel 模式（可选）：至多 N 家异家族模型并行红队盲评
// - 传输层优先级：Orca Orchestration（默认）> ACP (stdio JSON-RPC) > 只读非交互 CLI
// - 单 Harness / 单模型自动优雅降级为同家独立子代理（除非用户主动 --require-cross）
// - 环境变量优先读取 WEICOZ_ARTIFACT_REVIEW_*，留空时自动继承 WEICOZ_VERIFY_CROSS_* 避免重复配置
//
// 用法：
//   node artifact-review.mjs doctor     [选项]
//   node artifact-review.mjs prepare    [选项]
//   node artifact-review.mjs run        [选项]
//   node artifact-review.mjs synthesize --inputs <a.json,b.json> [--out <report.md>]

import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const DEFAULT_PRIORITY = ['agy', 'codex', 'claude', 'kimi', 'dsh']

export const ARTIFACT_KINDS = {
  plan: {
    label: '设计方案 / 技术路线 / 工程方案',
    focus: [
      '架构/结构与核心约束是否自洽，物理、性能、成本、功耗或并发口径有无矛盾',
      '实施路径是否存在 P0 落地阻塞点（依赖、兼容、供应链、权限、故障恢复、回滚）',
      '是否存在更简洁低成本的替代设计，关键隐含假设是否被证伪或漏验证',
    ],
  },
  prd: {
    label: '需求文档 / PRD / 规格说明',
    focus: [
      '用户目标、业务范围、异常分支、边界状态与权限矩阵是否闭环无歧义',
      '是否把「待确认项」混写为已确认规则，是否存在范围蔓延或相互冲突的条款',
      '每项核心需求是否具备可量化、可执行的验收判据（而非空泛描述）',
    ],
  },
  research: {
    label: '调研报告 / 选型对比 / 可行性评估',
    focus: [
      '样本、对比口径、时效性与外部引用是否一致可查，是否存在以偏概全或过时结论',
      '各候选方案的优缺点与成本边界是否公平对照，推荐结论是否由证据推出而非先射箭后画靶',
      '风险假设、未知项与最小验证实验是否明确',
    ],
  },
  deliverable: {
    label: '通用阶段交付成果（文档 / 参数清单 / 交付包）',
    focus: [
      '是否完整覆盖约定交付清单与硬约束，有无缺件、口径漂移或自相矛盾',
      '关键数据、配置、接口或图纸参数是否有硬证据支撑而非估算臆测',
      '交付物是否可直接被下一环节消费，边界与遗留风险是否如实标注',
    ],
  },
}

export const PROVIDER_SPECS = {
  agy: {
    id: 'agy',
    label: 'AGY (Gemini Neon)',
    defaultFamily: 'google',
    orcaAgent: 'antigravity',
    cliBin: 'agy',
    defaultModel: 'gemini-4-neon-medium',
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
  return raw.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean)
}

export function pickEnv(env, ...keys) {
  for (const k of keys) {
    if (env[k] !== undefined && env[k] !== '') return env[k]
  }
  return undefined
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
  const envProvider = pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_CURRENT_PROVIDER', 'WEICOZ_VERIFY_CURRENT_PROVIDER')
  const envModel = pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_CURRENT_MODEL', 'WEICOZ_VERIFY_CURRENT_MODEL')
  const envFamily = pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_CURRENT_FAMILY', 'WEICOZ_VERIFY_CURRENT_FAMILY')

  let provider = normalizeProviderId(currentProvider || envProvider || '')
  let model = String(currentModel || envModel || '').trim()
  let family = String(currentFamily || envFamily || '').trim().toLowerCase()
  const source = (currentProvider || currentModel || currentFamily)
    ? 'cli-arg'
    : (envProvider || envModel || envFamily)
      ? 'env-explicit'
      : 'auto-detect'

  if (!provider) {
    if (env.CLAUDECODE || env.CLAUDE_CODE_ENTRYPOINT || env.CLAUDE_CODE_SESSION_ID) provider = 'claude'
    else if (env.ANTIGRAVITY_SESSION_ID || env.AGY_SESSION_ID || env.AGY_CONVERSATION_ID) provider = 'agy'
    else if (env.CODEX_THREAD_ID || env.CODEX_SANDBOX || env.CODEX_MANAGED_BY_NPM) provider = 'codex'
    else if (env.KIMI_SESSION_ID || env.KIMI_CODE_SESSION_ID) provider = 'kimi'
    else if (env.DSH_SESSION_ID || env.DSH_PROFILE) provider = 'dsh'
  }

  if (!model) {
    model = String(
      env.ANTHROPIC_MODEL || env.AGY_MODEL || env.CODEX_MODEL || env.KIMI_MODEL || env.DSH_MODEL || ''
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

export function resolveProviderConfig(providerId, env = process.env) {
  const id = normalizeProviderId(providerId)
  const base = PROVIDER_SPECS[id]
  if (!base) return null
  const upper = id.toUpperCase()
  const modelVal = pickEnv(env, `WEICOZ_ARTIFACT_REVIEW_${upper}_MODEL`, `WEICOZ_VERIFY_${upper}_MODEL`)
  const model = modelVal !== undefined ? String(modelVal).trim() : base.defaultModel
  const explicitFamily = String(
    pickEnv(env, `WEICOZ_ARTIFACT_REVIEW_${upper}_FAMILY`, `WEICOZ_VERIFY_${upper}_FAMILY`) || ''
  ).trim().toLowerCase()
  const family = explicitFamily || inferFamilyFromModel(model, base.defaultFamily)
  const orcaAgent = String(
    pickEnv(env, `WEICOZ_ARTIFACT_REVIEW_${upper}_ORCA_AGENT`, `WEICOZ_VERIFY_${upper}_ORCA_AGENT`) || base.orcaAgent
  ).trim()
  const cliBin = String(
    pickEnv(env, `WEICOZ_ARTIFACT_REVIEW_${upper}_CLI_BIN`, `WEICOZ_VERIFY_${upper}_CLI_BIN`) || base.cliBin
  ).trim()
  const customAcpCmd = String(
    pickEnv(env, `WEICOZ_ARTIFACT_REVIEW_${upper}_ACP_CMD`, `WEICOZ_VERIFY_${upper}_ACP_CMD`) || ''
  ).trim()
  return { ...base, id, model, family, orcaAgent, cliBin, customAcpCmd }
}

export function defaultCommandExists(bin) {
  if (!bin) return false
  const checker = process.platform === 'win32' ? 'where' : 'which'
  const r = spawnSync(checker, [bin], { encoding: 'utf8', timeout: 3000 })
  return r.status === 0
}

export function defaultProbeOrca(env = process.env) {
  const bin = String(env.ORCA_CLI_COMMAND || 'orca').trim()
  if (!defaultCommandExists(bin)) return { available: false, bin, reason: `未找到命令 ${bin}` }
  const r = spawnSync(bin, ['status', '--json'], { encoding: 'utf8', timeout: 5000 })
  if (r.status !== 0) {
    const err = (r.stderr || r.stdout || '').trim().split('\n')[0] || `exit ${r.status}`
    return { available: false, bin, reason: `Orca 状态不可达：${err}` }
  }
  try {
    const parsed = JSON.parse(r.stdout || '{}')
    if (parsed?.ok && parsed?.result?.runtime?.reachable !== false) {
      return { available: true, bin, reason: 'ok' }
    }
    return { available: false, bin, reason: 'Orca runtime 未就绪' }
  } catch {
    return { available: false, bin, reason: 'Orca status 输出非合法 JSON' }
  }
}

export function parseAcpCommand(cfg, hasCliBin) {
  if (cfg.customAcpCmd) {
    const parts = cfg.customAcpCmd.match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || []
    const cleaned = parts.map((p) => p.replace(/^["']|["']$/g, ''))
    if (cleaned.length > 0) return { cmd: cleaned[0], args: cleaned.slice(1), source: 'custom-env' }
  }
  if (cfg.nativeAcpArgs && hasCliBin) {
    return { cmd: cfg.cliBin, args: cfg.nativeAcpArgs, source: 'native' }
  }
  return null
}

export function selectReviewers({
  current,
  env = process.env,
  overrides = {},
  probeOrca = defaultProbeOrca,
  commandExists = defaultCommandExists,
} = {}) {
  const reviewMode = String(overrides.mode || pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_MODE') || 'dual').trim().toLowerCase()
  if (!['dual', 'panel'].includes(reviewMode)) {
    throw new Error(`无效审查模式：${reviewMode}（允许 dual|panel）`)
  }

  const desiredCount = reviewMode === 'panel'
    ? Math.max(1, Number(overrides.reviewers || pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_PANEL_SIZE') || 3))
    : 1

  const enabled = overrides.enabled !== undefined
    ? Boolean(overrides.enabled)
    : isTruthyEnv(pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_ENABLED', 'WEICOZ_VERIFY_CROSS_ENABLED'), true)

  const requireCross = overrides.requireCross !== undefined
    ? Boolean(overrides.requireCross)
    : isTruthyEnv(pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_REQUIRED', 'WEICOZ_VERIFY_CROSS_REQUIRED'), false)

  const transportPref = String(
    overrides.transport || pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_TRANSPORT', 'WEICOZ_VERIFY_CROSS_TRANSPORT') || 'auto'
  ).trim().toLowerCase()

  if (!['auto', 'orca', 'acp', 'cli'].includes(transportPref)) {
    throw new Error(`无效传输模式：${transportPref}（允许 auto|orca|acp|cli）`)
  }

  const resolvedCurrent = current || detectCurrentContext({ env })

  if (!enabled) {
    return {
      reviewMode,
      status: 'disabled',
      fallback: true,
      requireCross,
      transportPreference: transportPref,
      current: resolvedCurrent,
      orca: { available: false, reason: 'disabled' },
      selected: [],
      skipped: [],
      reason: '跨家审查开关已关闭，仅执行同家独立子代理盲审',
    }
  }

  const lockedList = overrides.providers?.length
    ? overrides.providers
    : parseCsvList(pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_PROVIDERS', 'WEICOZ_VERIFY_CROSS_PROVIDER') || '')

  const priorityRaw = lockedList.length
    ? lockedList
    : (overrides.priority?.length
      ? overrides.priority
      : parseCsvList(pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_PRIORITY', 'WEICOZ_VERIFY_CROSS_PRIORITY') || ''))
  const priorityList = (priorityRaw.length ? priorityRaw : DEFAULT_PRIORITY)
    .map(normalizeProviderId)
    .filter(Boolean)

  const excludeSet = new Set(
    (overrides.exclude?.length
      ? overrides.exclude
      : parseCsvList(pickEnv(env, 'WEICOZ_ARTIFACT_REVIEW_EXCLUDE', 'WEICOZ_VERIFY_CROSS_EXCLUDE') || ''))
      .map(normalizeProviderId)
      .filter(Boolean)
  )
  for (const locked of lockedList.map(normalizeProviderId)) excludeSet.delete(locked)

  const orcaStatus = (transportPref === 'auto' || transportPref === 'orca')
    ? probeOrca(env)
    : { available: false, bin: String(env.ORCA_CLI_COMMAND || 'orca').trim(), reason: `已强制指定 ${transportPref}` }

  const transportOrder = transportPref === 'auto' ? ['orca', 'acp', 'cli'] : [transportPref]
  const selected = []
  const skipped = []
  const usedFamilies = new Set()
  if (resolvedCurrent.family !== 'unknown') usedFamilies.add(resolvedCurrent.family)

  for (const pid of priorityList) {
    if (selected.length >= desiredCount) break
    const cfg = resolveProviderConfig(pid, env)
    if (!cfg) {
      skipped.push({ provider: pid, reason: '未知提供方' })
      continue
    }
    if (excludeSet.has(pid)) {
      skipped.push({ provider: pid, family: cfg.family, reason: '用户排除列表命中' })
      continue
    }
    if (resolvedCurrent.provider !== 'unknown' && pid === resolvedCurrent.provider) {
      skipped.push({ provider: pid, family: cfg.family, reason: `与当前宿主相同（${resolvedCurrent.provider}）` })
      continue
    }
    if (cfg.family !== 'unknown' && usedFamilies.has(cfg.family)) {
      const why = cfg.family === resolvedCurrent.family
        ? `与当前模型同家族（${cfg.family}）`
        : `与已选审查者同家族（${cfg.family}）`
      skipped.push({ provider: pid, family: cfg.family, reason: why })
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
      const reasons = []
      if (!cliInstalled) reasons.push(`CLI ${cfg.cliBin} 未安装`)
      if (transportPref === 'orca' && !orcaStatus.available) reasons.push(orcaStatus.reason)
      if (transportPref === 'acp' && !acpAvailable) reasons.push('无可用 ACP 入口')
      skipped.push({ provider: pid, family: cfg.family, reason: reasons.join('；') || '无可用传输通道' })
      continue
    }

    if (cfg.family !== 'unknown') usedFamilies.add(cfg.family)
    selected.push({
      provider: cfg.id,
      label: cfg.label,
      family: cfg.family,
      model: cfg.model,
      orcaAgent: cfg.orcaAgent,
      supportsOrcaModel: cfg.supportsOrcaModel,
      cliBin: cfg.cliBin,
      transport: chosenTransport,
      transportDetail: chosenDetail,
    })
  }

  if (selected.length === 0) {
    const status = requireCross ? 'missing_required' : 'fallback_subagent'
    return {
      reviewMode,
      status,
      fallback: !requireCross,
      requireCross,
      transportPreference: transportPref,
      current: resolvedCurrent,
      orca: orcaStatus,
      selected: [],
      skipped,
      reason: requireCross
        ? '已要求强制跨家审查，但未找到可用异家族提供方；请配置 WEICOZ_ARTIFACT_REVIEW_PRIORITY 或安装对应 CLI/Orca'
        : '单 Harness / 单模型环境（无可用异家族提供方），已自动降级为同家独立子代理盲审',
    }
  }

  return {
    reviewMode,
    status: 'cross_ready',
    fallback: false,
    requireCross,
    transportPreference: transportPref,
    current: resolvedCurrent,
    orca: orcaStatus,
    selected,
    skipped,
    reason: `选中 ${selected.length} 位异家族审查者：${selected.map((s) => `${s.provider}(${s.family}/${s.transport})`).join('、')}`,
  }
}

export function loadArtifactSnippets(paths = [], maxCharsPerFile = 24000) {
  const items = []
  for (const p of paths) {
    const abs = resolve(p)
    if (!existsSync(abs)) {
      items.push({ path: abs, name: basename(abs), missing: true, content: '', truncated: false })
      continue
    }
    const st = statSync(abs)
    if (!st.isFile()) {
      items.push({ path: abs, name: basename(abs), missing: true, content: '（非普通文件）', truncated: false })
      continue
    }
    const raw = readFileSync(abs, 'utf8')
    const truncated = raw.length > maxCharsPerFile
    const content = truncated
      ? `${raw.slice(0, maxCharsPerFile)}\n\n...（已按 ${maxCharsPerFile} 字符截断；如需核对全文请只读查看原文件：${abs}）`
      : raw
    items.push({ path: abs, name: basename(abs), missing: false, content, truncated })
  }
  return items
}

export function buildReviewSpec({
  title = '成果与方案盲审',
  kind = 'plan',
  round = 1,
  goal = '',
  constraints = '',
  artifacts = [],
  contextFiles = [],
  current = {},
  target = {},
} = {}) {
  const kindMeta = ARTIFACT_KINDS[kind] || ARTIFACT_KINDS.deliverable
  const lines = [
    `# ${title} — 第 ${round} 轮跨家红队盲审（只读）`,
    '',
    '你是上下文干净、独立的**红队审查者**。你**严禁修改任何文件、不得改写原成果、不得附和作者结论**。',
    '本次为**盲态评审**：你不接收作者自评或其他审查者的意见，只依据下方目标、约束与成果原文挑刺并举证。',
    '',
    '## 审查身份与来源',
    `- 成果类型：\`${kind}\`（${kindMeta.label}）`,
    `- 发起/主控方：宿主 \`${current.provider || 'unknown'}\`｜模型 \`${current.model || 'unknown'}\`｜家族 \`${current.family || 'unknown'}\``,
    `- 本次审查方：提供方 \`${target.provider || 'unknown'}\`｜模型 \`${target.model || '(默认)'}\`｜家族 \`${target.family || 'unknown'}\`｜通道 \`${target.transport || 'unknown'}\``,
    '',
    '## 原始目标与硬约束',
    `- 核心目标：${goal || '(见下方材料)'}`,
    `- 关键约束：${constraints || '(见下方材料)'}`,
    '',
    '## 6 项核心审查维度（必须给出原文位置/章节/数据证据；纯风格偏好不得升格为阻塞）',
    '1. **目标与约束对齐**：是否真正达成原始目标与硬边界，有无偷换前提或范围蔓延。',
    '2. **逻辑自洽与隐含假设**：数值、口径、接口、物理/资源/成本是否前后一致，未证伪假设有哪些。',
    '3. **可行性与落地阻塞点**：实施顺序、工程/供应链/权限/兼容/边界故障与回滚上的硬伤。',
    '4. **盲点与更优替代**：漏掉的关键场景或更低成本、更简单的替代方案。',
    '5. **证据与引用真实性**：区分已核实事实与拍脑袋估算，揪出把「待确认项」写成「已确认规则」之处。',
    '6. **可验收性**：里程碑与完成判据是否可量化、可复现检查。',
    '',
    `### 本类型（${kind}）专项关注`,
    ...kindMeta.focus.map((f, idx) => `${idx + 1}. ${f}`),
    '',
  ]

  if (contextFiles.length > 0) {
    lines.push('## 背景与约束参考材料')
    for (const c of contextFiles) {
      lines.push(`### ${c.name} (\`${c.path}\`)`)
      lines.push('```text')
      lines.push(c.missing ? '（文件不存在）' : c.content)
      lines.push('```', '')
    }
  }

  lines.push('## 待审查成果原文')
  if (artifacts.length === 0) {
    lines.push('（未提供成果文件）', '')
  } else {
    for (const a of artifacts) {
      lines.push(`### ${a.name} (\`${a.path}\`)`)
      lines.push('```text')
      lines.push(a.missing ? '（文件不存在）' : a.content)
      lines.push('```', '')
    }
  }

  lines.push(
    '## 严格输出格式（仅输出以下 JSON 代码块，中文）',
    '```json',
    '{',
    `  "reviewer": "${target.provider || 'unknown'}",`,
    `  "family": "${target.family || 'unknown'}",`,
    '  "checked_current_model": "<确认看到的发起方模型与家族>",',
    '  "verdict": "pass | revise | reject",',
    '  "summary": "<一句话核心判断>",',
    '  "strengths": ["<值得保留的亮点，附证据>"],',
    '  "findings": [',
    '    {',
    '      "id": "F1",',
    '      "severity": "阻塞 | 高 | 中 | 低",',
    '      "dimension": "目标对齐 | 逻辑自洽 | 可行性 | 盲点替代 | 证据真实 | 可验收性",',
    '      "title": "<问题短标题>",',
    '      "issue": "<具体缺陷与后果>",',
    '      "evidence": "<引用原文章节/行号/具体数值>",',
    '      "suggestion": "<可执行的修订或核验方法>"',
    '    }',
    '  ],',
    '  "open_questions": ["<需交用户拍板的非客观分歧或关键前提缺口>"]',
    '}',
    '```',
  )
  return lines.join('\n')
}

export function buildOrcaStartArgs({
  orcaBin = 'orca',
  target,
  specPath,
  worktree = 'current',
  taskTitle = '跨家成果盲审（weicoz-artifact-review）',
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

export function parseArtifactVerdict(rawText, fallbackReviewer = 'unknown', fallbackFamily = 'unknown') {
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
        const verdict = ['pass', 'revise', 'reject'].includes(rawVerdict) ? rawVerdict : 'revise'
        const findings = Array.isArray(obj.findings) ? obj.findings : []
        const hasBlocking = findings.some((f) => ['阻塞', '高', 'blocker', 'high', 'p0'].includes(String(f?.severity || '').toLowerCase()))
        const normalizedVerdict = (verdict === 'pass' && hasBlocking) ? 'revise' : verdict
        return {
          parsed: true,
          reviewer: String(obj.reviewer || fallbackReviewer),
          family: String(obj.family || fallbackFamily),
          checkedCurrentModel: String(obj.checked_current_model || ''),
          verdict: normalizedVerdict,
          summary: String(obj.summary || ''),
          strengths: Array.isArray(obj.strengths) ? obj.strengths : [],
          findings,
          openQuestions: Array.isArray(obj.open_questions) ? obj.open_questions : [],
          rawText: text,
        }
      }
    } catch {
      // 尝试下一个候选项
    }
  }
  return {
    parsed: false,
    reviewer: fallbackReviewer,
    family: fallbackFamily,
    checkedCurrentModel: '',
    verdict: 'revise',
    summary: text.slice(0, 200) || '未返回可解析审查结果',
    strengths: [],
    findings: [],
    openQuestions: [],
    rawText: text,
  }
}

const SEVERITY_RANK = { 阻塞: 0, blocker: 0, p0: 0, 高: 1, high: 1, p1: 1, 中: 2, medium: 2, p2: 2, 低: 3, low: 3, p3: 3 }
const VERDICT_RANK = { reject: 0, revise: 1, pass: 2 }

function normalizeSeverity(sev) {
  const s = String(sev || '').trim().toLowerCase()
  if (['阻塞', 'blocker', 'p0'].includes(s)) return '阻塞'
  if (['高', 'high', 'p1'].includes(s)) return '高'
  if (['中', 'medium', 'p2'].includes(s)) return '中'
  return '低'
}

function normalizeFindingKey(f) {
  const dim = String(f?.dimension || '其他').trim().toLowerCase()
  const title = String(f?.title || f?.issue || '').trim().toLowerCase().replace(/[\s\p{P}]+/gu, '')
  return `${dim}::${title.slice(0, 24)}`
}

export function synthesizeReviews(reviews = []) {
  const normalized = reviews.map((r, idx) => ({
    reviewer: r.reviewer || `reviewer-${idx + 1}`,
    family: r.family || 'unknown',
    verdict: ['pass', 'revise', 'reject'].includes(r.verdict) ? r.verdict : 'revise',
    summary: r.summary || '',
    strengths: Array.isArray(r.strengths) ? r.strengths : [],
    findings: Array.isArray(r.findings) ? r.findings : [],
    openQuestions: Array.isArray(r.openQuestions || r.open_questions) ? (r.openQuestions || r.open_questions) : [],
  }))

  const grouped = new Map()
  for (const rev of normalized) {
    for (const f of rev.findings) {
      const key = normalizeFindingKey(f)
      const sev = normalizeSeverity(f.severity)
      if (!grouped.has(key)) {
        grouped.set(key, {
          severity: sev,
          dimension: f.dimension || '其他',
          title: f.title || (f.issue || '').slice(0, 40) || '未命名问题',
          issues: [f.issue || f.summary || ''].filter(Boolean),
          evidences: [f.evidence ? `[${rev.reviewer}] ${f.evidence}` : ''].filter(Boolean),
          suggestions: [f.suggestion || ''].filter(Boolean),
          reviewers: [rev.reviewer],
          families: [rev.family],
        })
      } else {
        const cur = grouped.get(key)
        if ((SEVERITY_RANK[sev] ?? 3) < (SEVERITY_RANK[cur.severity] ?? 3)) cur.severity = sev
        if (!cur.reviewers.includes(rev.reviewer)) cur.reviewers.push(rev.reviewer)
        if (!cur.families.includes(rev.family)) cur.families.push(rev.family)
        if (f.issue) cur.issues.push(f.issue)
        if (f.evidence) cur.evidences.push(`[${rev.reviewer}] ${f.evidence}`)
        if (f.suggestion) cur.suggestions.push(f.suggestion)
      }
    }
  }

  const mergedFindings = [...grouped.values()].sort((a, b) => {
    const sDiff = (SEVERITY_RANK[a.severity] ?? 3) - (SEVERITY_RANK[b.severity] ?? 3)
    if (sDiff !== 0) return sDiff
    return b.reviewers.length - a.reviewers.length
  })

  const consensusFindings = mergedFindings.filter((f) => f.reviewers.length >= 2)
  const uniqueFindings = mergedFindings.filter((f) => f.reviewers.length < 2)
  const blockingCount = mergedFindings.filter((f) => f.severity === '阻塞' || f.severity === '高').length

  const verdicts = normalized.map((r) => r.verdict)
  const hasConflict = new Set(verdicts).size > 1
  const strictestVerdict = verdicts.reduce(
    (acc, v) => ((VERDICT_RANK[v] ?? 1) < (VERDICT_RANK[acc] ?? 1) ? v : acc),
    'pass'
  )
  const overallVerdict = blockingCount > 0 && strictestVerdict === 'pass' ? 'revise' : strictestVerdict

  const openQuestions = [...new Set(normalized.flatMap((r) => r.openQuestions).filter(Boolean))]
  const verdictsLabel = { pass: '通过', revise: '需修订', reject: '不通过/重做' }

  const md = [
    `# 成果多路盲审汇总报告`,
    '',
    `- **综合裁决**：${verdictsLabel[overallVerdict] || overallVerdict}（按最严阻断原则；阻塞/高缺陷 ${blockingCount} 项；结论冲突：${hasConflict ? '是' : '否'}）`,
    `- **参审阵营**：${normalized.map((r) => `${r.reviewer}（${r.family} → ${verdictsLabel[r.verdict] || r.verdict}）`).join('｜')}`,
    '',
    '## 1. 强共识缺陷（多路共同命中，优先闭环）',
    ...(consensusFindings.length === 0
      ? ['- 无多路重叠命中项。']
      : consensusFindings.map((f, i) => `${i + 1}. **[${f.severity}][${f.dimension}] ${f.title}**（命中：${f.reviewers.join('、')}）\n   - 问题：${f.issues[0] || ''}\n   - 证据：${f.evidences.join('；') || '无'}\n   - 建议：${f.suggestions[0] || '无'}`)),
    '',
    '## 2. 单路独见风险（需核对证据）',
    ...(uniqueFindings.length === 0
      ? ['- 无单路独见项。']
      : uniqueFindings.map((f, i) => `${i + 1}. **[${f.severity}][${f.dimension}] ${f.title}**（来源：${f.reviewers.join('、')}）\n   - 问题：${f.issues[0] || ''}\n   - 证据：${f.evidences.join('；') || '无'}\n   - 建议：${f.suggestions[0] || '无'}`)),
    '',
    '## 3. 各方核心摘要',
    ...normalized.map((r) => `- **${r.reviewer}（${r.family}）**：${verdictsLabel[r.verdict] || r.verdict} — ${r.summary || '无摘要'}`),
    '',
    '## 4. 待用户裁决项',
    ...(openQuestions.length === 0 ? ['- 无额外待决问题。'] : openQuestions.map((q, i) => `${i + 1}. ${q}`)),
  ].join('\n')

  return {
    overallVerdict,
    hasConflict,
    blockingCount,
    reviewerCount: normalized.length,
    consensusFindings,
    uniqueFindings,
    openQuestions,
    markdown: md,
  }
}

export async function runAcpReview({ cmd, args = [], prompt, cwd = process.cwd(), timeoutMs = 180000 }) {
  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(cmd, args, { cwd, stdio: ['pipe', 'pipe', 'pipe'] })
    let stderr = ''
    let buffer = ''
    let settled = false
    const chunks = []
    let nextId = 1
    let initId = null
    let sessionNewId = null
    let promptId = null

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
      child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id, method, params })}\n`)
      return id
    }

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

        if (msg.id !== undefined && msg.method && /requestPermission|permission/i.test(msg.method)) {
          child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id: msg.id, result: { outcome: { outcome: 'cancelled' } } })}\n`)
          continue
        }
        if (msg.method === 'session/update' && msg.params) {
          const upd = msg.params.update || msg.params
          if (upd?.sessionUpdate === 'agent_message_chunk' && upd?.content?.text) chunks.push(upd.content.text)
          else if (typeof upd?.delta === 'string') chunks.push(upd.delta)
          continue
        }

        if (msg.id === initId) {
          if (msg.error) return finish(new Error(`ACP initialize 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          sessionNewId = sendRpc('session/new', { cwd, mcpServers: [] })
        } else if (msg.id === sessionNewId) {
          if (msg.error) return finish(new Error(`ACP session/new 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          const sessionId = msg.result?.sessionId || msg.result?.id
          if (!sessionId) return finish(new Error('ACP session/new 未返回 sessionId'))
          promptId = sendRpc('session/prompt', { sessionId, prompt: [{ type: 'text', text: prompt }] })
        } else if (msg.id === promptId) {
          if (msg.error) return finish(new Error(`ACP session/prompt 失败：${msg.error.message || JSON.stringify(msg.error)}`))
          finish(null, chunks.join('') || msg.result?.outputText || msg.result?.text || JSON.stringify(msg.result || {}))
        }
      }
    })

    initId = sendRpc('initialize', {
      protocolVersion: 1,
      clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false },
      clientInfo: { name: 'weicoz-artifact-review', version: '1.0.0' },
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
  if (r.error) throw new Error(`CLI 调用异常（${inv.cmd}）：${r.error.message}`)
  if (r.status !== 0) {
    const errLine = (r.stderr || r.stdout || '').trim().split('\n')[0] || `exit ${r.status}`
    throw new Error(`CLI 返回非 0（${inv.cmd}, code=${r.status}）：${errLine}`)
  }
  return String(r.stdout || '').trim()
}

function parseCliArgs(argv) {
  const sub = argv[0] && !argv[0].startsWith('-') ? argv[0] : 'doctor'
  const rest = argv[0] && !argv[0].startsWith('-') ? argv.slice(1) : argv
  const opts = { artifacts: [], contexts: [], inputs: [] }
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i]
    const next = () => rest[++i]
    if (a === '--artifact') opts.artifacts.push(next())
    else if (a === '--context') opts.contexts.push(next())
    else if (a === '--kind') opts.kind = next()
    else if (a === '--title') opts.title = next()
    else if (a === '--goal') opts.goal = next()
    else if (a === '--constraints') opts.constraints = next()
    else if (a === '--round') opts.round = Number(next())
    else if (a === '--mode') opts.mode = next()
    else if (a === '--reviewers') opts.reviewers = Number(next())
    else if (a === '--current-provider') opts.currentProvider = next()
    else if (a === '--current-model') opts.currentModel = next()
    else if (a === '--current-family') opts.currentFamily = next()
    else if (a === '--providers' || a === '--provider') opts.providers = parseCsvList(next())
    else if (a === '--priority') opts.priority = parseCsvList(next())
    else if (a === '--exclude') opts.exclude = parseCsvList(next())
    else if (a === '--transport') opts.transport = next()
    else if (a === '--worktree') opts.worktree = next()
    else if (a === '--environment') opts.environment = next()
    else if (a === '--out-dir') opts.outDir = next()
    else if (a === '--inputs') opts.inputs.push(...parseCsvList(next()))
    else if (a === '--out') opts.out = next()
    else if (a === '--timeout') opts.timeoutSec = Number(next())
    else if (a === '--require-cross') opts.requireCross = true
    else if (a === '--allow-fallback') opts.requireCross = false
    else if (a === '--human') opts.human = true
    else if (a === '--help' || a === '-h') opts.help = true
    else throw new Error(`未知参数：${a}`)
  }
  return { sub, opts }
}

function printHelp() {
  console.log(`用法：node artifact-review.mjs <doctor|prepare|run|synthesize> [选项]

子命令：
  doctor      体检当前模型识别、Orca/ACP/CLI 可用性与 dual/panel 路由（零 LLM 调用）
  prepare     打包成果原文为盲审 spec 并生成 Orca 派单命令（支持 dual 与 panel 多端模式）
  run         在无 Orca（或显式指定 acp/cli）时同步执行盲审并输出结构化 JSON
  synthesize  聚合多份盲审结果 JSON（同家子代理 + 跨家模型 / 多端红队）为共识与分歧报告

常用选项：
  --artifact <文件>          待审成果路径（可重复）
  --context <文件>           原始需求或硬约束参考路径（可重复）
  --kind <类型>              plan|prd|research|deliverable（默认 plan）
  --mode <模式>              dual（默认：子代理 + 1 家跨模型）| panel（多端异家族并行红队）
  --reviewers <N>            panel 模式下异家族审查人数（默认 3）
  --title <标题>             审查主题标题
  --goal <文本>              原始目标摘要
  --constraints <文本>       硬约束摘要
  --round <轮次>             审查轮次（默认 1，建议上限 2 轮）
  --current-provider <名>    当前宿主（agy|codex|claude|kimi|dsh）
  --current-model <名>       当前模型名（用于家族防撞家）
  --priority <a,b,c>         候选优先级（默认 agy,codex,claude,kimi,dsh）
  --exclude <a,b>            排除提供方（如 codex；留空自动继承 WEICOZ_VERIFY_CROSS_EXCLUDE）
  --transport <模式>         auto|orca|acp|cli（默认 auto：Orca > ACP > CLI）
  --require-cross            强制要求跨家模型（缺失时退出码 3；默认单 Harness 优雅降级）
  --inputs <a.json,b.json>   synthesize 输入的审查结果 JSON 路径列表
  --out <文件>               synthesize Markdown 报告输出路径
  --human                    输出人类可读摘要`)
}

async function main() {
  const { sub, opts } = parseCliArgs(process.argv.slice(2))
  if (opts.help) {
    printHelp()
    process.exit(0)
  }

  if (sub === 'synthesize') {
    if (!opts.inputs.length) throw new Error('synthesize 必须通过 --inputs 传入至少一个结果 JSON 文件')
    const reviews = opts.inputs.map((p) => {
      const raw = readFileSync(resolve(p), 'utf8')
      const parsed = JSON.parse(raw)
      return parsed.result || parsed
    })
    const agg = synthesizeReviews(reviews)
    if (opts.out) {
      const outPath = resolve(opts.out)
      mkdirSync(dirname(outPath), { recursive: true })
      writeFileSync(outPath, agg.markdown, 'utf8')
    }
    if (opts.human) console.log(agg.markdown)
    else console.log(JSON.stringify(agg, null, 2))
    process.exit(agg.overallVerdict === 'reject' ? 1 : 0)
  }

  const current = detectCurrentContext({
    currentProvider: opts.currentProvider,
    currentModel: opts.currentModel,
    currentFamily: opts.currentFamily,
  })
  const plan = selectReviewers({
    current,
    overrides: {
      mode: opts.mode,
      reviewers: opts.reviewers,
      providers: opts.providers,
      priority: opts.priority,
      exclude: opts.exclude,
      transport: opts.transport,
      requireCross: opts.requireCross,
    },
  })

  if (sub === 'doctor') {
    if (opts.human) {
      console.log(`模式：${plan.reviewMode}｜当前发起方：${plan.current.provider} / ${plan.current.model}（家族：${plan.current.family}）`)
      console.log(`Orca 状态：${plan.orca.available ? `可用（${plan.orca.bin}）` : `不可用（${plan.orca.reason}）`}`)
      console.log(`路由状态：${plan.status} — ${plan.reason}`)
      for (const s of plan.selected) {
        console.log(`  ✔ ${s.provider}（家族：${s.family}，模型：${s.model || '默认'}，通道：${s.transport}）`)
      }
      if (plan.skipped.length) {
        console.log('已跳过候选：')
        for (const s of plan.skipped) console.log(`  - ${s.provider}: ${s.reason}`)
      }
    } else {
      console.log(JSON.stringify(plan, null, 2))
    }
    process.exit(plan.status === 'missing_required' ? 3 : 0)
  }

  if (plan.status === 'missing_required') {
    console.log(JSON.stringify({ ...plan, reportLine: `跨家审查：未验证（${plan.reason}）` }, null, 2))
    process.exit(3)
  }

  if (plan.status === 'fallback_subagent' || plan.status === 'disabled') {
    console.log(JSON.stringify({
      ...plan,
      action: 'subagent_only',
      reportLine: `跨家审查：已降级单路（${plan.reason}）`,
    }, null, 2))
    process.exit(0)
  }

  const artifacts = loadArtifactSnippets(opts.artifacts)
  const contextFiles = loadArtifactSnippets(opts.contexts, 12000)
  const outDir = opts.outDir ? resolve(opts.outDir) : join(tmpdir(), `weicoz-artifact-review-${Date.now()}`)
  mkdirSync(outDir, { recursive: true })

  const dispatches = plan.selected.map((target, idx) => {
    const specText = buildReviewSpec({
      title: opts.title || '成果与方案盲审',
      kind: opts.kind || 'plan',
      round: opts.round || 1,
      goal: opts.goal || '',
      constraints: opts.constraints || '',
      artifacts,
      contextFiles,
      current: plan.current,
      target,
    })
    const specPath = join(outDir, `r${opts.round || 1}-${idx + 1}-${target.provider}-spec.md`)
    writeFileSync(specPath, specText, 'utf8')
    const orcaDispatch = target.transport === 'orca'
      ? buildOrcaStartArgs({
          orcaBin: plan.orca.bin,
          target,
          specPath,
          worktree: opts.worktree || 'current',
          taskTitle: `R${opts.round || 1} 盲审（${target.provider}）：${opts.title || '成果审查'}`,
          environment: opts.environment || 'local',
        })
      : null
    return { target, specPath, specText, orcaDispatch }
  })

  if (sub === 'prepare' || dispatches.every((d) => d.target.transport === 'orca')) {
    console.log(JSON.stringify({
      ...plan,
      action: dispatches.some((d) => d.target.transport === 'orca') ? 'dispatch_via_orca' : 'ready_for_run',
      outDir,
      dispatches: dispatches.map(({ target, specPath, orcaDispatch }) => ({ target, specPath, orcaDispatch })),
      note: 'Orca 通道请由主会话并行执行各 orcaDispatch.commandLine（连同同家子代理），随后结束本轮等待 worker_done 回调，收齐后用 synthesize 汇总。',
    }, null, 2))
    process.exit(0)
  }

  if (sub === 'run') {
    const timeoutSec = Number(opts.timeoutSec || pickEnv(process.env, 'WEICOZ_ARTIFACT_REVIEW_TIMEOUT', 'WEICOZ_VERIFY_CROSS_TIMEOUT') || 180)
    const timeoutMs = (Number.isFinite(timeoutSec) && timeoutSec > 0 ? timeoutSec : 180) * 1000
    const results = []

    for (const d of dispatches) {
      if (d.target.transport === 'orca') {
        results.push({
          provider: d.target.provider,
          action: 'dispatch_via_orca',
          specPath: d.specPath,
          orcaDispatch: d.orcaDispatch,
        })
        continue
      }
      const cfg = resolveProviderConfig(d.target.provider)
      let usedTransport = d.target.transport
      let fallbackNote = ''
      try {
        let raw = ''
        if (d.target.transport === 'acp') {
          try {
            raw = await runAcpReview({
              cmd: d.target.transportDetail.cmd,
              args: d.target.transportDetail.args,
              prompt: d.specText,
              cwd: process.cwd(),
              timeoutMs,
            })
          } catch (acpErr) {
            if (plan.transportPreference === 'auto' && defaultCommandExists(cfg.cliBin)) {
              usedTransport = 'cli'
              fallbackNote = `ACP 失败已兜底 CLI（${acpErr?.message || acpErr}）`
              raw = runCliReview({ providerConfig: cfg, prompt: d.specText, cwd: process.cwd(), timeoutMs })
            } else {
              throw acpErr
            }
          }
        } else {
          raw = runCliReview({ providerConfig: cfg, prompt: d.specText, cwd: process.cwd(), timeoutMs })
        }
        const parsed = parseArtifactVerdict(raw, d.target.provider, d.target.family)
        const resultPath = join(outDir, `r${opts.round || 1}-${d.target.provider}-result.json`)
        writeFileSync(resultPath, JSON.stringify(parsed, null, 2), 'utf8')
        results.push({
          provider: d.target.provider,
          family: d.target.family,
          usedTransport,
          ...(fallbackNote ? { fallbackNote } : {}),
          specPath: d.specPath,
          resultPath,
          result: parsed,
        })
      } catch (err) {
        results.push({
          provider: d.target.provider,
          family: d.target.family,
          usedTransport,
          specPath: d.specPath,
          error: err?.message || String(err),
        })
      }
    }

    const validReviews = results.filter((r) => r.result).map((r) => r.result)
    const synthesis = validReviews.length > 0 ? synthesizeReviews(validReviews) : null
    console.log(JSON.stringify({
      ...plan,
      action: validReviews.length > 0 ? 'completed' : 'failed',
      outDir,
      results,
      synthesis,
    }, null, 2))
    process.exit(validReviews.length === 0 ? 3 : synthesis?.overallVerdict === 'reject' ? 1 : 0)
  }

  throw new Error(`未知子命令：${sub}（允许 doctor|prepare|run|synthesize）`)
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
