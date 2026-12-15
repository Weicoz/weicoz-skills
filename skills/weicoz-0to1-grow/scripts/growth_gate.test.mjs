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
const NOW = new Date('2026-12-15T00:00:00Z');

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
  'graduated_at: 2026-12-01',
  'stranger_paid_orders: 14 # verified',
  'visitor_conversion_rate: 0.018',
  'refund_rate: 0.03',
].join('\n');

test('table-driven N4 entry blockers route cleanly to BLOCK_RETURN_TO_SCOUT or BLOCK_RETURN_TO_SHIP', () => {
  const cases = [
    { name: 'missing state.yaml', yaml: null, action: 'BLOCK_RETURN_TO_SCOUT', next: 'weicoz-0to1-scout' },
    { name: 'clean N5_ARCHIVED', yaml: 'stage: N5_ARCHIVED\nactive_id: null\nlocked_at: null\nlaunched_at: null\n', action: 'BLOCK_RETURN_TO_SCOUT', next: 'weicoz-0to1-scout' },
    { name: 'missing active_id', yaml: 'stage: N3_LIVE_14D_DIAG\nactive_id: null\nlaunched_at: 2026-11-15\nstranger_paid_orders: 12\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.03\n', action: 'BLOCK_RETURN_TO_SCOUT', next: 'weicoz-0to1-scout' },
    { name: 'unlaunched N2', yaml: 'stage: N2_LOCKED_UNSHIPPED\nactive_id: c1\nlocked_at: 2026-12-01\n', action: 'BLOCK_RETURN_TO_SHIP', next: 'weicoz-0to1-ship' },
    { name: 'orders < 10', yaml: 'stage: N3_LIVE_14D_DIAG\nactive_id: c1\nlaunched_at: 2026-12-01\nstranger_paid_orders: 9\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.02\n', action: 'BLOCK_RETURN_TO_SHIP', next: 'weicoz-0to1-ship' },
    { name: 'conv < 1%', yaml: 'stage: N3_LIVE_14D_DIAG\nactive_id: c1\nlaunched_at: 2026-12-01\nstranger_paid_orders: 12\nvisitor_conversion_rate: 0.009\nrefund_rate: 0.02\n', action: 'BLOCK_RETURN_TO_SHIP', next: 'weicoz-0to1-ship' },
    { name: 'missing refund_rate', yaml: 'stage: N3_LIVE_14D_DIAG\nactive_id: c1\nlaunched_at: 2026-12-01\nstranger_paid_orders: 12\nvisitor_conversion_rate: 0.02\nrefund_rate: null\n', action: 'BLOCK_RETURN_TO_SHIP', next: 'weicoz-0to1-ship' },
  ];
  for (const tc of cases) {
    const dir = makeProject(tc.yaml);
    try {
      const res = evaluateGrowthGate({ dir, now: NOW });
      assert.equal(res.eligible, false, tc.name);
      assert.equal(res.action, tc.action, tc.name);
      assert.equal(res.next_skill, tc.next, tc.name);
      assert.equal(res.matrix_expansion_ready, false, tc.name);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test('wrong .0to1/state.json warns and stage drift on N4 warns', () => {
  const dir1 = makeProject(null);
  const dir2 = makeProject(VALID_N4_YAML.replace('N4_GROWTH_SCALE', 'N3_LIVE_14D_DIAG'));
  try {
    mkdirSync(join(dir1, '.0to1'), { recursive: true });
    writeFileSync(join(dir1, '.0to1', 'state.json'), '{}');
    const r1 = evaluateGrowthGate({ dir: dir1, now: NOW });
    assert.ok(r1.warnings.some((w) => w.includes('.0to1/state.json')));

    const r2 = evaluateGrowthGate({ dir: dir2, now: NOW });
    assert.equal(r2.eligible, true);
    assert.ok(r2.warnings.some((w) => w.includes('stage 字段=N3_LIVE_14D_DIAG')));
  } finally {
    rmSync(dir1, { recursive: true, force: true });
    rmSync(dir2, { recursive: true, force: true });
  }
});

test('matrix_expansion_ready is fail-closed when metrics omitted or weekly_maint_hours >= 2', () => {
  const dir = makeProject(VALID_N4_YAML);
  try {
    // Omitting metrics -> matrix_expansion_ready MUST be false!
    const bare = evaluateGrowthGate({ dir, now: NOW });
    assert.equal(bare.eligible, true);
    assert.equal(bare.matrix_expansion_ready, false);
    assert.deepEqual(bare.missing_matrix_metrics, ['monthly_churn', 'top_channel_share', 'weekly_maint_hours']);

    // weekly_maint_hours == 2 -> fails strict < 2 boundary, delegate is null (not technical-seo-checker)
    const boundary = evaluateGrowthGate({
      dir,
      now: NOW,
      metrics: { top_channel_share: 0.5, monthly_churn: 0.1, weekly_maint_hours: 2 },
    });
    assert.equal(boundary.matrix_expansion_ready, false);
    const maintFlag = boundary.risk_flags.find((f) => f.code === 'MATRIX_NOT_READY');
    assert.ok(maintFlag);
    assert.equal(maintFlag.delegate, null);

    // Explicit healthy metrics with weekly_maint_hours < 2 -> ready!
    const ok = evaluateGrowthGate({
      dir,
      now: NOW,
      metrics: { top_channel_share: 0.5, top_keyword_share: 0.3, monthly_churn: 0.1, weekly_maint_hours: 1.5, locales_planned: 1 },
    });
    assert.equal(ok.matrix_expansion_ready, true);
    assert.equal(ok.risk_flags.length, 0);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('flags keyword concentration, locales_planned > 1, degraded graduated N4, and validates unknown keys / types', () => {
  const dir = makeProject(VALID_N4_YAML);
  const degradedDir = makeProject(VALID_N4_YAML.replace('refund_rate: 0.03', 'refund_rate: 0.14'));
  try {
    const r = evaluateGrowthGate({
      dir,
      now: NOW,
      metrics: { top_keyword_share: 0.75, locales_planned: 2 },
    });
    const codes = new Set(r.risk_flags.map((f) => f.code));
    assert.ok(codes.has('TRAFFIC_CONCENTRATION_HIGH'));
    assert.ok(codes.has('MULTILANG_SPAM_RISK'));

    const d = evaluateGrowthGate({ dir: degradedDir, now: NOW });
    assert.equal(d.eligible, true);
    assert.equal(d.action, 'STABILIZE_DEGRADED_N4');
    assert.equal(d.matrix_expansion_ready, false);
    assert.ok(d.risk_flags.some((f) => f.code === 'N4_METRICS_DEGRADED'));

    // Unknown keys, non-boolean machine_translated, non-integer locales_planned, and array metrics MUST throw even on non-N4!
    assert.throws(() => evaluateGrowthGate({ dir, metrics: { monthlyChurn: 0.8 } }), /Unknown metric key/);
    assert.throws(() => evaluateGrowthGate({ dir, metrics: { machine_translated: 'true' } }), /boolean/);
    assert.throws(() => evaluateGrowthGate({ dir, metrics: { locales_planned: 1.5 } }), /integer/);
    assert.throws(() => evaluateGrowthGate({ dir, metrics: [] }), /plain JSON object/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
    rmSync(degradedDir, { recursive: true, force: true });
  }
});

test('CLI supports --metrics JSON merge + CLI override, validates metrics even on N2, and --strict-exit', () => {
  const n4Dir = makeProject(VALID_N4_YAML);
  const n2Dir = makeProject('stage: N2_LOCKED_UNSHIPPED\nactive_id: cand-01\nlocked_at: 2026-12-10\n');
  try {
    const mPath = join(n4Dir, 'metrics.json');
    writeFileSync(mPath, JSON.stringify({ top_channel_share: 0.45, monthly_churn: 0.08, weekly_maint_hours: 1.0 }));
    const out = execFileSync(process.execPath, [
      GROW_BIN, '--dir', n4Dir, '--today', '2026-12-15', '--metrics', mPath, '--locales-planned', '1', '--human',
    ], { encoding: 'utf8' });
    assert.ok(out.includes('准入判定：通过'));
    assert.ok(out.includes('矩阵复制（产品 #2）就绪：是'));

    // Invalid metric fails with exit 2 EVEN on N2 project (not silently skipped)!
    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--dir', n2Dir, '--monthly-churn', '25'], { stdio: 'pipe' });
    }, (err) => err.status === 2);

    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--dir', n2Dir, '--strict-exit'], { stdio: 'pipe' });
    }, (err) => err.status === 3);

    // Array JSON in --metrics exits 2
    const badPath = join(n4Dir, 'bad.json');
    writeFileSync(badPath, '[]');
    assert.throws(() => {
      execFileSync(process.execPath, [GROW_BIN, '--dir', n4Dir, '--metrics', badPath], { stdio: 'pipe' });
    }, (err) => err.status === 2);
  } finally {
    rmSync(n4Dir, { recursive: true, force: true });
    rmSync(n2Dir, { recursive: true, force: true });
  }
});
