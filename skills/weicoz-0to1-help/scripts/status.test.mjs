import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { detectStatus } from './status.mjs';

function makeTempDir() {
  return mkdtempSync(join(tmpdir(), 'weicoz-0to1-status-'));
}

test('empty dir yields N0_NO_IDEA and surfaces registry warning if active items exist', () => {
  const dir = makeTempDir();
  const regPath = join(dir, 'registry.json');
  writeFileSync(regPath, JSON.stringify(['proj-alpha']));
  try {
    const res = detectStatus({ dir, registryPath: regPath });
    assert.equal(res.node, 'N0_NO_IDEA');
    assert.equal(res.next_skill, 'weicoz-0to1-scout');
    assert.equal(res.registry_active.length, 1);
    assert.ok(res.warnings.length >= 1);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('opportunity-pool without state yields N1_POOL_OPEN', () => {
  const dir = makeTempDir();
  mkdirSync(join(dir, '0to1'));
  writeFileSync(join(dir, '0to1', 'opportunity-pool.md'), '# pool');
  try {
    const res = detectStatus({ dir });
    assert.equal(res.node, 'N1_POOL_OPEN');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('locked active_id without launch yields N2_LOCKED_UNSHIPPED', () => {
  const dir = makeTempDir();
  mkdirSync(join(dir, '0to1'));
  writeFileSync(
    join(dir, '0to1', 'state.yaml'),
    'schema_version: 1\nproject_slug: demo\nstage: N2_LOCKED_UNSHIPPED\nactive_id: cand-1\nacquisition_mode: seo\nlaunched_at: null\n'
  );
  try {
    const res = detectStatus({ dir });
    assert.equal(res.node, 'N2_LOCKED_UNSHIPPED');
    assert.equal(res.next_skill, 'weicoz-0to1-ship');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('launched project <10 orders yields N3_LIVE_14D_DIAG with Day 30 warning', () => {
  const dir = makeTempDir();
  mkdirSync(join(dir, '0to1'));
  writeFileSync(
    join(dir, '0to1', 'state.yaml'),
    'schema_version: 1\nactive_id: cand-1\nlaunched_at: 2026-11-01\npaywall_adjustments_used: 2\nstranger_paid_orders: 3\nvisitor_conversion_rate: 0.008\nrefund_rate: 0.0\n'
  );
  try {
    const res = detectStatus({ dir, now: new Date('2026-12-05T00:00:00Z') });
    assert.equal(res.node, 'N3_LIVE_14D_DIAG');
    assert.ok(res.warnings.some((w) => w.includes('Day 30')));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('>=10 orders with >=1% conv and <=10% refund yields N4_GROWTH_SCALE', () => {
  const dir = makeTempDir();
  mkdirSync(join(dir, '0to1'));
  writeFileSync(
    join(dir, '0to1', 'state.yaml'),
    'schema_version: 1\nactive_id: cand-1\nlaunched_at: 2026-11-01\nstranger_paid_orders: 12\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.05\n'
  );
  try {
    const res = detectStatus({ dir, now: new Date('2026-12-05T00:00:00Z') });
    assert.equal(res.node, 'N4_GROWTH_SCALE');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
