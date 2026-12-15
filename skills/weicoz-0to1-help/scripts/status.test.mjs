import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { detectStatus, parseSimpleYaml, stripInlineComment } from './status.mjs';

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
    const resN0 = detectStatus({ dir });
    assert.equal(resN0.node, 'N0_NO_IDEA');

    writeFileSync(join(dir, '0to1', 'state.yaml'), 'stage: N1_POOL_OPEN\nactive_id: null # all vetoed\n');
    const resN1 = detectStatus({ dir });
    assert.equal(resN1.node, 'N1_POOL_OPEN');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('locked active_id with valid locked_at yields N2_LOCKED_UNSHIPPED with remaining lock days', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      'stage: N2_LOCKED_UNSHIPPED\nactive_id: cand-01\nacquisition_mode: seo\nlocked_at: 2026-12-05\nlaunched_at: TBD\n',
    );
    const res = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(res.node, 'N2_LOCKED_UNSHIPPED');
    assert.equal(res.days_locked, 10);
    assert.equal(res.remaining_lock_days, 20);
    assert.ok(res.warnings.some((w) => w.includes('launched_at')));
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

test('N5_ARCHIVED exits Day 30 loop cleanly into N1_POOL_OPEN', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      'stage: N5_ARCHIVED\nactive_id: null\nlaunched_at: null\nlast_archived_id: cand-old\nlast_archived_at: 2026-12-15\n',
    );
    const res = detectStatus({ dir });
    assert.equal(res.node, 'N1_POOL_OPEN');
    assert.equal(res.archived_previous, true);
    assert.equal(res.next_skill, 'weicoz-0to1-scout');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('N4 requires active_id, valid launched_at, and explicit 3 metrics -> routes to weicoz-0to1-grow', () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, '0to1'), { recursive: true });
    writeFileSync(
      join(dir, '0to1', 'state.yaml'),
      [
        'stage: N4_GROWTH_SCALE',
        'active_id: cand-01',
        'launched_at: 2026-11-20',
        'stranger_paid_orders: 12',
        'visitor_conversion_rate: 0.015',
        'refund_rate: 0.04',
      ].join('\n'),
    );
    const res = detectStatus({ dir, now: new Date('2026-12-15T00:00:00Z') });
    assert.equal(res.node, 'N4_GROWTH_SCALE');
    assert.equal(res.next_skill, 'weicoz-0to1-grow');
    assert.equal(res.warnings.length, 0);
  } finally {
    rmSync(dir, { recursive: true, force: true });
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
