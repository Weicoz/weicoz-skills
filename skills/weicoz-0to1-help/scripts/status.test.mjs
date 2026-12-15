import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { detectStatus, parseSimpleYaml, stripInlineComment } from './status.mjs';
import { checkActiveLock } from '../../weicoz-0to1-scout/scripts/score_opportunity.mjs';
import { evaluateGrowthGate } from '../../weicoz-0to1-grow/scripts/growth_gate.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const STATUS_BIN = join(HERE, 'status.mjs');

function makeTempDir() {
  return mkdtempSync(join(tmpdir(), 'weicoz-0to1-status-'));
}

test('parseSimpleYaml strips inline comments outside quotes only', () => {
  assert.equal(stripInlineComment('null # all rejected'), 'null');
  assert.equal(stripInlineComment('"keep # inside" # trailing'), '"keep # inside"');
  const parsed = parseSimpleYaml([
    'active_id: null # all rejected',
    'launched_at: null # not yet',
    'stranger_paid_orders: 12 # stripe verified',
    'notes: "foo # bar" # inline',
  ].join('\n'));
  assert.equal(parsed.active_id, null);
  assert.equal(parsed.launched_at, null);
  assert.equal(parsed.stranger_paid_orders, 12);
  assert.equal(parsed.notes, 'foo # bar');
});

test('empty dir yields N0_NO_IDEA, warns on .0to1/state.json and plain-text registry', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '.0to1'), { recursive: true });
    writeFileSync(join(dir, '.0to1', 'state.json'), '{"stage":"N2"}');
    const reg = join(dir, 'registry.txt');
    writeFileSync(reg, '# comment\n/tmp/active-proj-a\n');
    const res = detectStatus({ dir, registryPath: reg });
    assert.equal(res.node, 'N0_NO_IDEA');
    assert.equal(res.next_skill, 'weicoz-0to1-scout');
    assert.equal(res.registry_active.length, 1);
    assert.ok(res.warnings.some((w) => w.includes('.0to1/state.json')));
    assert.ok(res.warnings.some((w) => w.includes('/tmp/active-proj-a')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('opportunity-pool without state yields N1_POOL_OPEN and checks registry', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(join(dir, '0to1', 'opportunity-pool.md'), '# pool\n');
    const reg = join(dir, 'registry.json');
    writeFileSync(reg, JSON.stringify(['proj-x']));
    const res = detectStatus({ dir, registryPath: reg });
    assert.equal(res.node, 'N1_POOL_OPEN');
    assert.equal(res.next_skill, 'weicoz-0to1-scout');
    assert.ok(res.warnings.some((w) => w.includes('proj-x')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('state.yaml with null active_id + inline comment stays N1_POOL_OPEN (or N0 without pool)', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(join(dir, '0to1', 'state.yaml'), 'stage: N0_NO_IDEA\nactive_id: null # none\n');
    assert.equal(detectStatus({ dir }).node, 'N0_NO_IDEA');

    writeFileSync(join(dir, '0to1', 'state.yaml'), 'stage: N1_POOL_OPEN\nactive_id: null # all vetoed\n');
    assert.equal(detectStatus({ dir }).node, 'N1_POOL_OPEN');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('N2 handles numeric active_id, overdue >30d unlaunched warning, and rejects future dates', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      'stage: N2_LOCKED_UNSHIPPED\nactive_id: 1\nacquisition_mode: seo\nlocked_at: 2026-10-31\nlaunched_at: 2027-06-01\n',
    );
    const res = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(res.node, 'N2_LOCKED_UNSHIPPED');
    assert.equal(res.days_locked, 45);
    assert.ok(res.warnings.some((w) => w.includes('未来日期')));
    assert.ok(res.warnings.some((w) => w.includes('超 30 天锁定期')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('N3 detects Day 14, Day 30, paywall_adjustments>2, stage drift, and missing refund_rate blocks N4', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      [
        'stage: N1_POOL_OPEN',
        'active_id: cand-01',
        'launched_at: 2026-12-01',
        'paywall_adjustments_used: 3',
        'stranger_paid_orders: 12',
        'visitor_conversion_rate: 0.02',
        'refund_rate: null',
      ].join('\n'),
    );
    const res14 = detectStatus({ dir, now: new Date('2026-12-16T00:00:00Z') });
    assert.equal(res14.node, 'N3_LIVE_14D_DIAG');
    assert.equal(res14.days_live, 15);
    assert.ok(res14.warnings.some((w) => w.includes('Day 14')));
    assert.ok(res14.warnings.some((w) => w.includes('paywall_adjustments_used=3')));
    assert.ok(res14.warnings.some((w) => w.includes('refund_rate')));
    assert.ok(res14.warnings.some((w) => w.includes('stage 字段=N1_POOL_OPEN')));

    const res30 = detectStatus({ dir, now: new Date('2027-01-05T00:00:00Z') });
    assert.ok(res30.warnings.some((w) => w.includes('Day 30')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('N5_ARCHIVED only unlocks when cleared; non-empty active_id overrides stale N5_ARCHIVED', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      'stage: N5_ARCHIVED\nactive_id: null\nlocked_at: null\nlaunched_at: null\nlast_archived_id: cand-old\n',
    );
    const clean = detectStatus({ dir });
    assert.equal(clean.node, 'N1_POOL_OPEN');
    assert.equal(clean.archived_previous, true);

    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      'stage: N5_ARCHIVED\nactive_id: cand-02\nlocked_at: 2026-12-14\n',
    );
    const stale = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(stale.node, 'N2_LOCKED_UNSHIPPED');
    assert.ok(stale.warnings.some((w) => w.includes('stage 字段=N5_ARCHIVED')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('N4_GROWTH_SCALE and graduated_at N4_DEGRADED never misroute graduated products to Day 30 stop-loss', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      [
        'stage: N4_GROWTH_SCALE',
        'active_id: cand-01',
        'launched_at: 2026-09-01',
        'graduated_at: 2026-09-25',
        'stranger_paid_orders: 60',
        'visitor_conversion_rate: 0.018',
        'refund_rate: 0.04',
      ].join('\n'),
    );
    const healthy = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(healthy.node, 'N4_GROWTH_SCALE');
    assert.equal(healthy.next_skill, 'weicoz-0to1-grow');
    assert.equal(healthy.warnings.length, 0);

    // Refund spikes to 12% on day 105 -> N4_DEGRADED, NOT Day 30 archive!
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      [
        'stage: N4_GROWTH_SCALE',
        'active_id: cand-01',
        'launched_at: 2026-09-01',
        'graduated_at: 2026-09-25',
        'stranger_paid_orders: 60',
        'visitor_conversion_rate: 0.018',
        'refund_rate: 0.12',
      ].join('\n'),
    );
    const degraded = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(degraded.node, 'N4_DEGRADED');
    assert.equal(degraded.next_skill, 'weicoz-0to1-grow');
    assert.ok(degraded.warnings.some((w) => w.includes('禁止走 Day 30 归档止损')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('cross-script consistency: status, score_opportunity lock, and growth_gate never contradict each other', () => {
  const now = new Date('2026-12-15T00:00:00Z');
  const cases = [
    {
      name: 'numeric active_id N2',
      yaml: 'stage: N2_LOCKED_UNSHIPPED\nactive_id: 1\nlocked_at: 2026-12-14\n',
      node: 'N2_LOCKED_UNSHIPPED',
      locked: true,
      growEligible: false,
    },
    {
      name: 'N3 day 10 with locked_at 40d ago stays locked',
      yaml: 'stage: N3_LIVE_14D_DIAG\nactive_id: cand-01\nlocked_at: 2026-11-05\nlaunched_at: 2026-12-05\n',
      node: 'N3_LIVE_14D_DIAG',
      locked: true,
      growEligible: false,
    },
    {
      name: 'N2 locked 45d unarchived stays locked until N5_ARCHIVED',
      yaml: 'stage: N2_LOCKED_UNSHIPPED\nactive_id: cand-01\nlocked_at: 2026-10-31\n',
      node: 'N2_LOCKED_UNSHIPPED',
      locked: true,
      growEligible: false,
    },
    {
      name: 'stale N5_ARCHIVED with active_id stays locked',
      yaml: 'stage: N5_ARCHIVED\nactive_id: cand-02\nlocked_at: 2026-12-14\n',
      node: 'N2_LOCKED_UNSHIPPED',
      locked: true,
      growEligible: false,
    },
    {
      name: 'clean N5_ARCHIVED unlocks scout and blocks grow',
      yaml: 'stage: N5_ARCHIVED\nactive_id: null\nlocked_at: null\nlaunched_at: null\n',
      node: 'N1_POOL_OPEN',
      locked: false,
      growEligible: false,
    },
    {
      name: 'graduated N4 stays locked in-place (Product #2 uses new dir) and unlocks grow',
      yaml: 'stage: N4_GROWTH_SCALE\nactive_id: cand-01\nlocked_at: 2026-09-01\nlaunched_at: 2026-09-05\ngraduated_at: 2026-09-25\nstranger_paid_orders: 25\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.03\n',
      node: 'N4_GROWTH_SCALE',
      locked: true,
      growEligible: true,
    },
    {
      name: 'graduated N4 degraded keeps grow eligible (STABILIZE_DEGRADED_N4) and stays locked',
      yaml: 'stage: N4_GROWTH_SCALE\nactive_id: cand-01\nlocked_at: 2026-09-01\nlaunched_at: 2026-09-05\ngraduated_at: 2026-09-25\nstranger_paid_orders: 25\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.14\n',
      node: 'N4_DEGRADED',
      locked: true,
      growEligible: true,
    },
    {
      name: 'future launched_at cannot unlock N4 in either status or growth_gate',
      yaml: 'stage: N4_GROWTH_SCALE\nactive_id: cand-01\nlaunched_at: 2027-06-01\nstranger_paid_orders: 20\nvisitor_conversion_rate: 0.03\nrefund_rate: 0.02\n',
      node: 'N2_LOCKED_UNSHIPPED',
      locked: true,
      growEligible: false,
    },
  ];

  for (const tc of cases) {
    const dir = makeTempDir();
    try {
      mkdirSync(join(dir, '0to1'), { recursive: true });
      writeFileSync(join(dir, '0to1', 'state.yaml'), tc.yaml);
      const st = detectStatus({ dir, now });
      const lk = checkActiveLock(tc.yaml, { now });
      const gr = evaluateGrowthGate({ dir, now });
      assert.equal(st.node, tc.node, `[${tc.name}] status.node mismatch`);
      assert.equal(lk.locked, tc.locked, `[${tc.name}] checkActiveLock.locked mismatch`);
      assert.equal(gr.eligible, tc.growEligible, `[${tc.name}] growth_gate.eligible mismatch`);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test('CLI subprocess runs cleanly and rejects unknown flags with exit code 2', () => {
  const dir = makeTempDir();
  try {
    const out = execFileSync(process.execPath, [STATUS_BIN, '--dir', dir, '--today', '2026-12-15', '--json'], { encoding: 'utf8' });
    const parsed = JSON.parse(out);
    assert.equal(parsed.node, 'N0_NO_IDEA');
    assert.throws(() => {
      execFileSync(process.execPath, [STATUS_BIN, '--bogus-flag'], { stdio: 'pipe' });
    }, (err) => err.status === 2);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
