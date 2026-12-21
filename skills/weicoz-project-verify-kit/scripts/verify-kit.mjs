#!/usr/bin/env node
// Cross-project helper for weicoz-project-verify-kit:
//   inspect     --repo <dir>
//   validate    --repo <dir>
//   check-drift --skill <path/to/SKILL.md> [--repo <dir>]
// Pure Node.js standard library (>=20), zero external dependencies, zero hardcoded user paths.
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { basename, dirname, join, relative, resolve } from 'node:path'

const SKIP_DIRS = new Set([
  '.git',
  'node_modules',
  'dist',
  'build',
  '.next',
  '.nuxt',
  '.svelte-kit',
  '.cloudflare',
  '.tanstack',
  '.worktrees',
  'coverage',
  'test-results',
  'playwright-report',
  '__pycache__',
  '.venv',
  'venv',
  'target',
])

const HIGH_RISK_RE =
  /(unlock|billing|ledger|credit|quota|payment|checkout|refund|webhook|wallet|balance|reconcil|lock|lease|queue|worker|state[-_]?machine|migrations?\/.*\.sql$)/i
const NOISE_FILE_RE =
  /(?:^|\/)(?:pnpm-lock\.yaml|package-lock\.json|yarn\.lock|bun\.lockb?|Cargo\.lock|poetry\.lock|uv\.lock|Gemfile\.lock|composer\.lock)$|\.min\.(?:m?js|css)$/i

const PLACEHOLDER_RE = /<TODO>|<TBD>|\bTODO:\b|\bPLACEHOLDER\b/
const PERSONAL_HOME_RE = /(?:\/Users\/|\/home\/)([A-Za-z0-9._-]+)\//g
const ALLOWED_EXAMPLE_USERS = new Set(['user', 'developer', 'example', 'username', 'runner'])

function usage() {
  console.log(`Usage:
  node scripts/verify-kit.mjs inspect --repo <dir>
  node scripts/verify-kit.mjs validate --repo <dir>
  node scripts/verify-kit.mjs check-drift --skill <path/to/SKILL.md> [--repo <dir>]`)
}

function parseArgs(argv) {
  const [cmd, ...rest] = argv
  const flags = {}
  for (let i = 0; i < rest.length; i++) {
    const arg = rest[i]
    if (arg === '--help' || arg === '-h') {
      flags.help = true
    } else if (arg.startsWith('--')) {
      const key = arg.slice(2)
      const val = rest[i + 1]
      if (!val || val.startsWith('--')) throw new Error(`Missing value for --${key}`)
      flags[key] = val
      i++
    }
  }
  return { cmd, flags }
}

function safeExec(bin, args, cwd) {
  try {
    return {
      ok: true,
      out: execFileSync(bin, args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim(),
    }
  } catch (err) {
    return {
      ok: false,
      out: err?.stdout ? String(err.stdout).trim() : '',
      err: err?.stderr ? String(err.stderr).trim() : String(err?.message ?? err),
    }
  }
}

function probeTool(bin, versionArgs = ['--version']) {
  const res = safeExec(bin, versionArgs, process.cwd())
  if (!res.ok) return { available: false, version: null }
  const firstLine = (res.out || '').split('\n')[0]?.trim() || 'ok'
  return { available: true, version: firstLine }
}

function walkFiles(root, maxFiles = 3000) {
  const files = []
  const stack = [root]
  while (stack.length > 0 && files.length < maxFiles) {
    const dir = stack.pop()
    let entries
    try {
      entries = readdirSync(dir, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      if (SKIP_DIRS.has(entry.name)) continue
      const full = join(dir, entry.name)
      if (entry.isDirectory()) {
        stack.push(full)
      } else if (entry.isFile()) {
        files.push(full)
        if (files.length >= maxFiles) break
      }
    }
  }
  return files
}

function listSkillDirs(baseDir) {
  if (!existsSync(baseDir)) return []
  return readdirSync(baseDir, { withFileTypes: true })
    .filter((e) => e.isDirectory() && existsSync(join(baseDir, e.name, 'SKILL.md')))
    .map((e) => e.name)
    .sort()
}

function cmdInspect(flags) {
  const repo = resolve(flags.repo || process.cwd())
  if (!existsSync(repo)) throw new Error(`Repo directory does not exist: ${repo}`)

  const gitHead = safeExec('git', ['rev-parse', '--short', 'HEAD'], repo)
  const gitBranch = safeExec('git', ['rev-parse', '--abbrev-ref', 'HEAD'], repo)

  const pkgPath = join(repo, 'package.json')
  let pkg = null
  if (existsSync(pkgPath)) {
    try {
      pkg = JSON.parse(readFileSync(pkgPath, 'utf8'))
    } catch {
      pkg = null
    }
  }

  const stacks = []
  if (pkg) stacks.push('node')
  if (existsSync(join(repo, 'pyproject.toml')) || existsSync(join(repo, 'requirements.txt'))) stacks.push('python')
  if (existsSync(join(repo, 'go.mod'))) stacks.push('go')
  if (existsSync(join(repo, 'Cargo.toml'))) stacks.push('rust')

  const allDeps = { ...(pkg?.dependencies ?? {}), ...(pkg?.devDependencies ?? {}) }
  const testRunners = []
  if ('@playwright/test' in allDeps || 'playwright' in allDeps) testRunners.push('playwright')
  if ('vitest' in allDeps) testRunners.push('vitest')
  if ('jest' in allDeps) testRunners.push('jest')
  if ('cypress' in allDeps) testRunners.push('cypress')
  if (pkg?.scripts && Object.values(pkg.scripts).some((s) => /\bnode\b.*--test/.test(String(s)))) {
    testRunners.push('node:test')
  }

  const allFiles = walkFiles(repo)
  const relFiles = allFiles.map((f) => relative(repo, f))
  const highRiskCandidates = relFiles
    .filter(
      (f) =>
        HIGH_RISK_RE.test(f) &&
        !NOISE_FILE_RE.test(f) &&
        !f.startsWith('.agents/') &&
        !f.startsWith('.claude/') &&
        !f.startsWith('docs/'),
    )
    .sort()
    .slice(0, 25)

  const formalTools = {
    node: probeTool('node', ['-v']),
    python3: probeTool('python3', ['--version']),
    java: probeTool('java', ['-version']),
    tlc: probeTool('tlc', ['-h']),
    z3: probeTool('z3', ['--version']),
    lean: probeTool('lean', ['--version']),
    lake: probeTool('lake', ['--version']),
  }

  const report = {
    ok: true,
    action: 'inspect',
    repo,
    git: {
      isRepo: gitHead.ok,
      branch: gitBranch.ok ? gitBranch.out : null,
      headSha: gitHead.ok ? gitHead.out : null,
    },
    stacks,
    packageManager: pkg?.packageManager ?? null,
    nodeEngines: pkg?.engines?.node ?? null,
    scripts: pkg?.scripts ?? {},
    testRunners,
    governanceFiles: {
      agentsMd: existsSync(join(repo, 'AGENTS.md')),
      claudeMd: existsSync(join(repo, 'CLAUDE.md')),
    },
    existingProjectSkills: {
      agentsDir: listSkillDirs(join(repo, '.agents/skills')),
      claudeDir: listSkillDirs(join(repo, '.claude/skills')),
    },
    highRiskCandidates,
    formalTools,
  }
  console.log(JSON.stringify(report, null, 2))
}

function parseFrontmatter(text) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---/.exec(text)
  if (!m) return null
  const block = m[1]
  const name = /^name:\s*["']?([^"'\r\n]+?)["']?\s*$/m.exec(block)?.[1]?.trim() ?? null
  const hasDescription = /^description:\s*\S/m.test(block)
  const disableModel = /^disable-model-invocation:\s*true\s*$/m.test(block)
  return { name, hasDescription, disableModel }
}

function extractH2s(text) {
  const out = []
  let inFence = false
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*```/.test(line)) {
      inFence = !inFence
      continue
    }
    if (!inFence && /^##\s+/.test(line)) {
      out.push(line.replace(/^##\s+/, '').trim())
    }
  }
  return out
}

function scanCommonHygiene(filePath, relPath, issues) {
  const text = readFileSync(filePath, 'utf8')
  if (PLACEHOLDER_RE.test(text)) {
    issues.push({ file: relPath, code: 'placeholder_left', detail: 'Unresolved placeholder token found (<TODO>/<TBD>/TODO:/PLACEHOLDER).' })
  }
  for (const m of text.matchAll(PERSONAL_HOME_RE)) {
    const user = m[1]
    if (!ALLOWED_EXAMPLE_USERS.has(user)) {
      issues.push({ file: relPath, code: 'hardcoded_user_path', detail: `Hardcoded personal home path segment "${m[0]}" found.` })
      break
    }
  }
}

function checkExecutableScripts(skillDir, repo, issues) {
  const scriptsDir = join(skillDir, 'scripts')
  if (!existsSync(scriptsDir)) return
  for (const entry of readdirSync(scriptsDir, { withFileTypes: true })) {
    if (!entry.isFile()) continue
    if (!/\.(mjs|js|ts|sh|py)$/.test(entry.name)) continue
    const full = join(scriptsDir, entry.name)
    const mode = statSync(full).mode
    if ((mode & 0o111) === 0) {
      issues.push({ file: relative(repo, full), code: 'script_not_executable', detail: 'Helper script is missing +x executable permission.' })
    }
  }
}

function cmdValidate(flags) {
  const repo = resolve(flags.repo || process.cwd())
  if (!existsSync(repo)) throw new Error(`Repo directory does not exist: ${repo}`)

  const roots = [join(repo, '.agents/skills'), join(repo, '.claude/skills')].filter((d) => existsSync(d))
  const issues = []
  const checkedSkills = []

  if (roots.length === 0) {
    issues.push({ file: '.agents/skills', code: 'no_project_skills', detail: 'No .agents/skills or .claude/skills directory found.' })
  }

  for (const skillsRoot of roots) {
    for (const dirName of listSkillDirs(skillsRoot)) {
      const skillDir = join(skillsRoot, dirName)
      const skillMd = join(skillDir, 'SKILL.md')
      const relMd = relative(repo, skillMd)
      const text = readFileSync(skillMd, 'utf8')
      const fm = parseFrontmatter(text)
      checkedSkills.push(relative(repo, skillDir))

      if (!fm) {
        issues.push({ file: relMd, code: 'missing_frontmatter', detail: 'SKILL.md must begin with YAML frontmatter.' })
      } else {
        if (fm.name !== dirName) {
          issues.push({ file: relMd, code: 'name_mismatch', detail: `Frontmatter name "${fm.name}" does not match directory "${dirName}".` })
        }
        if (!fm.hasDescription) {
          issues.push({ file: relMd, code: 'missing_description', detail: 'Frontmatter must include a non-empty description.' })
        }
        if (fm.disableModel) {
          issues.push({ file: relMd, code: 'model_invocation_disabled', detail: 'disable-model-invocation: true blocks agent invocation.' })
        }
      }

      const h2s = extractH2s(text)
      checkExecutableScripts(skillDir, repo, issues)

      for (const f of walkFiles(skillDir)) {
        if (/\.(md|mjs|js|ts|sh|py|json)$/i.test(f)) {
          scanCommonHygiene(f, relative(repo, f), issues)
        }
      }

      if (dirName === 'verify') {
        const required = ['Launch', 'Doctor', 'Drive', 'Evidence', 'Cleanup', 'Helpers']
        for (const req of required) {
          if (!h2s.some((h) => h.toLowerCase() === req.toLowerCase())) {
            issues.push({ file: relMd, code: 'missing_verify_section', detail: `Missing required H2 section "## ${req}".` })
          }
        }
        const featuresDir = join(skillDir, 'features')
        if (!existsSync(join(featuresDir, 'README.md'))) {
          issues.push({ file: relative(repo, join(featuresDir, 'README.md')), code: 'missing_feature_index', detail: 'verify skill must include features/README.md.' })
        }
        if (existsSync(featuresDir)) {
          const featureFiles = readdirSync(featuresDir)
            .filter((f) => f.endsWith('.md') && f !== 'README.md')
            .sort()
          if (featureFiles.length === 0) {
            issues.push({ file: relative(repo, featuresDir), code: 'empty_feature_map', detail: 'features/ must contain at least one feature file.' })
          }
          for (const ff of featureFiles) {
            const fullFf = join(featuresDir, ff)
            const fh2 = extractH2s(readFileSync(fullFf, 'utf8'))
            const okShape =
              fh2.length === 4 &&
              fh2[0] === 'Sub-features' &&
              fh2[1] === 'How to get to it (user POV)' &&
              /^Driving it with \S+/.test(fh2[2]) &&
              fh2[3] === 'Gotchas'
            if (!okShape) {
              issues.push({
                file: relative(repo, fullFf),
                code: 'invalid_feature_contract',
                detail: `Expected exact 4 H2s [Sub-features, How to get to it (user POV), Driving it with <harness>, Gotchas], got ${JSON.stringify(fh2)}`,
              })
            }
          }
        }
      } else {
        if (dirName.startsWith('verify-')) {
          issues.push({
            file: relMd,
            code: 'reserved_verify_prefix',
            detail: 'Non-driver formal skills must be named after the domain area, never with a "verify-" prefix.',
          })
        }
        const syncMatch = /\*\*Sync commit\*\*:\s*`?([0-9a-f]{7,40})`?/i.exec(text)
        if (!syncMatch) {
          issues.push({
            file: relMd,
            code: 'missing_sync_commit',
            detail: 'Formal verification SKILL.md must record "**Sync commit**: `<sha>`".',
          })
        }
        const hasCoverage = h2s.some((h) => /coverage/i.test(h))
        if (!hasCoverage) {
          issues.push({
            file: relMd,
            code: 'missing_coverage_record',
            detail: 'Formal verification SKILL.md must include a Coverage record H2 section.',
          })
        }
      }
    }
  }

  const ok = issues.length === 0
  console.log(JSON.stringify({ ok, action: 'validate', repo, checkedSkills, issues }, null, 2))
  if (!ok) process.exit(1)
}

function parseSyncAndCoverage(text) {
  const syncMatch = /\*\*Sync commit\*\*:\s*`?([0-9a-f]{7,40})`?/i.exec(text)
  const syncCommit = syncMatch?.[1] ?? null

  const lines = text.split(/\r?\n/)
  let inCoverage = false
  let inFence = false
  const covered = new Set()

  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      inFence = !inFence
      continue
    }
    if (inFence) continue
    if (/^##\s+/.test(line)) {
      inCoverage = /^##\s+.*coverage/i.test(line)
      continue
    }
    if (!inCoverage) continue
    if (/^\s*-\s+/.test(line)) {
      for (const m of line.matchAll(/`([^`]+)`/g)) {
        const token = m[1].trim()
        // Treat tokens with a slash or known file extension as repo paths, skipping bare function names.
        if (token.includes('/') || /\.(ts|tsx|js|mjs|cjs|py|go|rs|sql|json|yaml|yml|toml|tla|lean)$/i.test(token)) {
          covered.add(token)
        }
      }
    }
  }
  return { syncCommit, coveredFiles: [...covered] }
}

function cmdCheckDrift(flags) {
  if (!flags.skill) throw new Error('check-drift requires --skill <path/to/SKILL.md>')
  const skillFile = resolve(flags.skill)
  if (!existsSync(skillFile)) throw new Error(`Skill file not found: ${skillFile}`)

  const repo = resolve(
    flags.repo ||
      safeExec('git', ['rev-parse', '--show-toplevel'], dirname(skillFile)).out ||
      process.cwd()
  )
  const text = readFileSync(skillFile, 'utf8')
  const { syncCommit, coveredFiles } = parseSyncAndCoverage(text)
  if (!syncCommit) {
    throw new Error(`No "**Sync commit**: \`<sha>\`" line found in ${skillFile}`)
  }
  if (coveredFiles.length === 0) {
    throw new Error(`No covered file paths found under Coverage record in ${skillFile}`)
  }

  const headRes = safeExec('git', ['rev-parse', '--short', 'HEAD'], repo)
  if (!headRes.ok) throw new Error(`Not a git repository: ${repo}`)

  // Expand any shorthand filenames (e.g. "0007_integrity.sql" listed alongside "commerce/migrations/0002_billing.sql")
  const resolvedPaths = []
  let lastDir = ''
  for (const p of coveredFiles) {
    if (p.includes('/')) {
      lastDir = dirname(p)
      resolvedPaths.push(p)
    } else if (lastDir && existsSync(join(repo, lastDir, p))) {
      resolvedPaths.push(join(lastDir, p))
    } else {
      resolvedPaths.push(p)
    }
  }

  const verifyCommit = safeExec('git', ['rev-parse', '--verify', `${syncCommit}^{commit}`], repo)
  if (!verifyCommit.ok) {
    throw new Error(`Sync commit "${syncCommit}" does not exist in git history of ${repo}`)
  }

  const namesRes = safeExec('git', ['diff', '--name-only', `${syncCommit}..HEAD`, '--', ...resolvedPaths], repo)
  const statRes = safeExec('git', ['diff', '--stat', `${syncCommit}..HEAD`, '--', ...resolvedPaths], repo)
  const driftedFiles = namesRes.out ? namesRes.out.split('\n').filter(Boolean) : []
  const ok = driftedFiles.length === 0

  console.log(
    JSON.stringify(
      {
        ok,
        action: 'check-drift',
        repo,
        skill: relative(repo, skillFile),
        syncCommit,
        headSha: headRes.out,
        coveredFiles: resolvedPaths,
        driftedFiles,
        diffStat: statRes.out || null,
      },
      null,
      2
    )
  )
  if (!ok) process.exit(1)
}

function main() {
  const { cmd, flags } = parseArgs(process.argv.slice(2))
  if (flags.help || !cmd) {
    usage()
    process.exit(0)
  }
  if (cmd === 'inspect') cmdInspect(flags)
  else if (cmd === 'validate') cmdValidate(flags)
  else if (cmd === 'check-drift') cmdCheckDrift(flags)
  else {
    usage()
    process.exit(2)
  }
}

try {
  main()
} catch (err) {
  console.error(err instanceof Error ? err.message : String(err))
  process.exit(2)
}
