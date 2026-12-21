import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { describe, it } from 'node:test'

const SCRIPT = resolve(import.meta.dirname, '../verify-kit.mjs')

function runKit(args) {
  try {
    const stdout = execFileSync(process.execPath, [SCRIPT, ...args], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    return { status: 0, stdout, stderr: '' }
  } catch (err) {
    return {
      status: err.status ?? 1,
      stdout: err.stdout ? String(err.stdout) : '',
      stderr: err.stderr ? String(err.stderr) : '',
    }
  }
}

function makeTempRepo() {
  const dir = mkdtempSync(join(tmpdir(), 'verify-kit-test-'))
  execFileSync('git', ['init', '-b', 'main'], { cwd: dir, stdio: 'ignore' })
  execFileSync('git', ['config', 'user.email', 'test@example.com'], { cwd: dir, stdio: 'ignore' })
  execFileSync('git', ['config', 'user.name', 'Test User'], { cwd: dir, stdio: 'ignore' })
  return dir
}

describe('verify-kit.mjs', () => {
  it('inspect detects Node stack, test runners, existing project skills, and high-risk candidates', () => {
    const dir = makeTempRepo()
    try {
      mkdirSync(join(dir, 'src/billing'), { recursive: true })
      mkdirSync(join(dir, 'migrations'), { recursive: true })
      mkdirSync(join(dir, '.agents/skills/verify'), { recursive: true })
      writeFileSync(
        join(dir, 'package.json'),
        JSON.stringify({
          name: 'demo-app',
          packageManager: 'pnpm@10.0.0',
          devDependencies: { '@playwright/test': '^1.50.0', vitest: '^3.0.0' },
          scripts: { test: 'vitest run' },
        })
      )
      writeFileSync(join(dir, 'src/billing/unlock.ts'), 'export function unlock() {}\n')
      writeFileSync(join(dir, 'migrations/0001_ledger.sql'), 'CREATE TABLE ledger (id TEXT);\n')
      writeFileSync(join(dir, '.agents/skills/verify/SKILL.md'), '---\nname: verify\ndescription: test\n---\n')

      const res = runKit(['inspect', '--repo', dir])
      assert.equal(res.status, 0)
      const data = JSON.parse(res.stdout)
      assert.equal(data.ok, true)
      assert.deepEqual(data.stacks, ['node'])
      assert.ok(data.testRunners.includes('playwright'))
      assert.ok(data.testRunners.includes('vitest'))
      assert.deepEqual(data.existingProjectSkills.agentsDir, ['verify'])
      assert.ok(data.highRiskCandidates.includes('src/billing/unlock.ts'))
      assert.ok(data.highRiskCandidates.includes('migrations/0001_ledger.sql'))
      assert.equal(data.formalTools.node.available, true)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })

  it('validate passes a compliant dual-skill layout and rejects broken contracts or personal paths', () => {
    const dir = makeTempRepo()
    try {
      mkdirSync(join(dir, '.agents/skills/verify/features'), { recursive: true })
      mkdirSync(join(dir, '.agents/skills/verify/scripts'), { recursive: true })
      mkdirSync(join(dir, '.agents/skills/ledger-protocol/scripts'), { recursive: true })

      writeFileSync(
        join(dir, '.agents/skills/verify/SKILL.md'),
        [
          '---',
          'name: verify',
          'description: Verify demo app.',
          '---',
          '# Verify',
          '## Launch',
          '## Doctor',
          '## Drive',
          '## Evidence',
          '## Cleanup',
          '## Helpers',
        ].join('\n')
      )
      writeFileSync(join(dir, '.agents/skills/verify/features/README.md'), '# Features\n')
      writeFileSync(
        join(dir, '.agents/skills/verify/features/checkout.md'),
        [
          '# Checkout',
          'Summary.',
          '## Sub-features',
          '- pay',
          '## How to get to it (user POV)',
          '- open /checkout',
          '## Driving it with verify-app.mjs',
          '- run it',
          '## Gotchas',
          '- wait for hydration',
        ].join('\n')
      )
      const driver = join(dir, '.agents/skills/verify/scripts/verify-app.mjs')
      writeFileSync(driver, '#!/usr/bin/env node\nconsole.log("ok")\n')
      chmodSync(driver, 0o755)

      writeFileSync(
        join(dir, '.agents/skills/ledger-protocol/SKILL.md'),
        [
          '---',
          'name: ledger-protocol',
          'description: Formally verify ledger.',
          '---',
          '# Ledger Protocol',
          '## Coverage record & sync commit',
          '- `src/billing/unlock.ts`',
          '**Sync commit**: `abcdef1`',
        ].join('\n')
      )
      const checker = join(dir, '.agents/skills/ledger-protocol/scripts/check.mjs')
      writeFileSync(checker, '#!/usr/bin/env node\nconsole.log("ok")\n')
      chmodSync(checker, 0o755)

      const okRes = runKit(['validate', '--repo', dir])
      assert.equal(okRes.status, 0, okRes.stdout + okRes.stderr)
      assert.equal(JSON.parse(okRes.stdout).ok, true)

      // Introduce two real defects: hardcoded personal home path and non-executable script.
      writeFileSync(
        join(dir, '.agents/skills/ledger-protocol/SKILL.md'),
        [
          '---',
          'name: ledger-protocol',
          'description: Formally verify ledger.',
          '---',
          `Bad path: ${['', 'Users', 'alice', 'secret', 'repo'].join('/')}`,
          '## Coverage record',
          '- `src/billing/unlock.ts`',
        ].join('\n')
      )
      chmodSync(checker, 0o644)

      const badRes = runKit(['validate', '--repo', dir])
      assert.equal(badRes.status, 1)
      const badData = JSON.parse(badRes.stdout)
      assert.equal(badData.ok, false)
      const codes = badData.issues.map((i) => i.code)
      assert.ok(codes.includes('hardcoded_user_path'))
      assert.ok(codes.includes('missing_sync_commit'))
      assert.ok(codes.includes('script_not_executable'))
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })

  it('check-drift exits 0 when covered files are unchanged and exits 1 when a covered file changes', () => {
    const dir = makeTempRepo()
    try {
      mkdirSync(join(dir, 'src/server'), { recursive: true })
      mkdirSync(join(dir, '.agents/skills/credit-protocol'), { recursive: true })
      writeFileSync(join(dir, 'src/server/unlock.ts'), 'export const v = 1\n')
      writeFileSync(join(dir, 'src/server/other.ts'), 'export const o = 1\n')
      execFileSync('git', ['add', '.'], { cwd: dir })
      execFileSync('git', ['commit', '-m', 'init'], { cwd: dir, stdio: 'ignore' })
      const baseSha = execFileSync('git', ['rev-parse', '--short', 'HEAD'], { cwd: dir, encoding: 'utf8' }).trim()

      const skillPath = join(dir, '.agents/skills/credit-protocol/SKILL.md')
      writeFileSync(
        skillPath,
        [
          '---',
          'name: credit-protocol',
          'description: Check unlock.',
          '---',
          '## Coverage record & sync commit',
          '- `src/server/unlock.ts` — handleUnlock',
          `**Sync commit**: \`${baseSha}\``,
        ].join('\n')
      )

      // Unrelated file change should NOT count as drift.
      writeFileSync(join(dir, 'src/server/other.ts'), 'export const o = 2\n')
      execFileSync('git', ['add', 'src/server/other.ts'], { cwd: dir })
      execFileSync('git', ['commit', '-m', 'touch unrelated'], { cwd: dir, stdio: 'ignore' })

      const cleanRes = runKit(['check-drift', '--skill', skillPath, '--repo', dir])
      assert.equal(cleanRes.status, 0, cleanRes.stdout + cleanRes.stderr)
      assert.deepEqual(JSON.parse(cleanRes.stdout).driftedFiles, [])

      // Touching the covered file MUST trigger drift (exit 1).
      writeFileSync(join(dir, 'src/server/unlock.ts'), 'export const v = 2\n')
      execFileSync('git', ['add', 'src/server/unlock.ts'], { cwd: dir })
      execFileSync('git', ['commit', '-m', 'change unlock'], { cwd: dir, stdio: 'ignore' })

      const driftRes = runKit(['check-drift', '--skill', skillPath, '--repo', dir])
      assert.equal(driftRes.status, 1)
      const driftData = JSON.parse(driftRes.stdout)
      assert.equal(driftData.ok, false)
      assert.deepEqual(driftData.driftedFiles, ['src/server/unlock.ts'])
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
})
