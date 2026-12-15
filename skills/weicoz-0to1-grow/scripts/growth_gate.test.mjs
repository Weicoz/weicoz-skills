import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateGrowthGate } from './growth_gate.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const GROW_BIN = join(HERE, 'growth_gate.mjs');

function makeProject(yaml) {
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-0to1-grow-'));
  if (yaml !== null) {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(join(dir, '0to1', 'state.yaml'), yaml);
  }
  return dir;
}

const VALID_N4_YAML = [
  'stage: N4_GROWTH_SCALE',
  'active_id: cand-01',
  'launched_at: 2026-11-15',
  'stranger_paid_orders: 14 # verified',
  'visitor_conversion_rate: 0.018',
  'refund_rate: 0.03',
].join('\n');

test('blocks projects without state.yaml or below N4 threshold (including missing refund_rate)', () => {
  const emptyDir = makeProject(null);
  const lowDir = makeProject([
    'stage: N3_LIVE_14D_DIAG',
    'active_id: cand-01',
    'launched_at: 2026-12-01',
    'stranger_paid_orders: 12',
    'visitor_conversion_rate: 0.02',
    'refund_rate: null # missing',
  ].join('\n'));
  try {
    const rEmpty = evaluateGrowthGate({ dir: emptyDir });
    assert.equal(rEmpty.eligible, false);
    assert.equal(rEmpty.action, 'BLOCK_RETURN_TO_SHIP');

    const rLow = evaluateGrowthGate({ dir: lowDir });
    assert.equal(rLow.eligible, false);
    assert.equal(rLow.next_skill, 'weicoz-0to1-ship');
    assert.ok(rLow.blockers.some((b) => b.includes('退款率')));
  } finally {
    rmSync(emptyDir, { recursive: true, force: true });
    rmSync(lowDir, { recursive: true, force: true });
  }
});

test('passes healthy N4 project and unlocks matrix expansion when maint <= 2h and no risk flags', () => {
  const dir = makeProject(VALID_N4_YAML);
  try {
    const res = evaluateGrowthGate({
      dir,
      metrics: { top_channel_share: 0.5, top_keyword_share: 0.3, monthly_churn: 0.1, weekly_maint_hours: 1.5, locales_planned: 1 },
    });
    assert.equal(res.eligible, true);
    assert.equal(res.action, 'PROCEED_GROWTH_SCALE');
    assert.equal(res.risk_flags.length, 0);
    assert.equal(res.matrix_expansion_ready, true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('flags all 4 growth red lights (churn, concentration, multilang spam, high maint)', () => {
  const dir = makeProject(VALID_N4_YAML);
  try {
    const res = evaluateGrowthGate({
      dir,
      metrics: {
        top_channel_share: 0.85,
        monthly_churn: 0.35,
        weekly_maint_hours: 5,
        locales_planned: 6,
        machine_translated: true,
      },
    });
    assert.equal(res.eligible, true);
    assert.equal(res.action, 'STABILIZE_RETENTION_FIRST');
    assert.equal(res.matrix_expansion_ready, false);
    const codes = new Set(res.risk_flags.map((f) => f.code));
    assert.ok(codes.has('CHURN_CRITICAL'));
    assert.ok(codes.has('TRAFFIC_CONCENTRATION_HIGH'));
    assert.ok(codes.has('MULTILANG_SPAM_RISK'));
    assert.ok(codes.has('MATRIX_NOT_READY'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('CLI supports --human, --strict-exit, and rejects invalid ratios or unknown flags', () => {
  const n4Dir = makeProject(VALID_N4_YAML);
  const n2Dir = makeProject('stage: N2_LOCKED_UNSHIPPED\nactive_id: cand-01\nlocked_at: 2026-12-10\n');
  try {
    const out = execFileSync(process.execPath, [GROW_BIN, '--dir', n4Dir, '--locales-planned', '1', '--human'], { encoding: 'utf8' });
    assert.ok(out.includes('准入判定：通过'));

    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--dir', n2Dir, '--strict-exit'], { stdio: 'pipe' });
    }, (err) => err.status === 3);

    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--dir', n4Dir, '--monthly-churn', '25'], { stdio: 'pipe' });
    }, (err) => err.status === 2);

    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--bogus'], { stdio: 'pipe' });
    }, (err) => err.status === 2);
  } finally {
    rmSync(n4Dir, { recursive: true, force: true });
    rmSync(n2Dir, { recursive: true, force: true });
  }
});
