import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { calculateUnitEconomics, classifyApiRatio } from './unit_economics.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ECON_BIN = join(HERE, 'unit_economics.mjs');

test('classifyApiRatio covers all continuous brackets with float epsilon', () => {
  assert.equal(classifyApiRatio(0.20).tier, 'SAFE');
  assert.equal(classifyApiRatio(1.4 / 7).tier, 'SAFE'); // 0.20000000000000004
  assert.equal(classifyApiRatio(0.2001).tier, 'WARN');
  assert.equal(classifyApiRatio(1 / 3).tier, 'WARN');
  assert.equal(classifyApiRatio(0.3334).tier, 'COMPRESSED');
  assert.equal(classifyApiRatio(0.50).tier, 'COMPRESSED');
  assert.equal(classifyApiRatio(0.5001).tier, 'BLOCK');
  assert.equal(classifyApiRatio(0.5001).blocking, true);
});

test('subscription model scales per-month p95 API cost by retention_months', () => {
  const safe = calculateUnitEconomics({
    billing_model: 'subscription',
    price_usd: 15,
    retention_months: 3,
    p95_paid_api_cost_usd: 2,
    cost_per_free_call_usd: 0.02,
    free_to_paid_rate: 0.005,
    payment_fee_pct: 0.05,
    payment_fee_fixed_usd: 0.50,
    refund_buffer_pct: 0.10,
  });
  assert.equal(safe.assumptions.p95_api_cost_scope, 'per_month_x_retention_months');
  assert.equal(safe.metrics.gross_ltv_usd, 45);
  assert.equal(safe.metrics.p95_api_cost_ltv_usd, 6);
  assert.equal(safe.metrics.margin_tier, 'SAFE');
  assert.equal(safe.metrics.blocking, false);
  assert.equal(safe.metrics.recommended_free_calls_cap, 7);

  const compressed = calculateUnitEconomics({
    billing_model: 'subscription',
    price_usd: 15,
    retention_months: 3,
    p95_paid_api_cost_usd: 6,
    cost_per_free_call_usd: 0.02,
  });
  assert.equal(compressed.metrics.p95_api_cost_ltv_usd, 18);
  assert.equal(compressed.metrics.p95_api_ratio_pct, 40);
  assert.equal(compressed.metrics.margin_tier, 'COMPRESSED');

  const shortSub = calculateUnitEconomics({
    billing_model: 'subscription',
    price_usd: 19,
    retention_months: 1,
    p95_paid_api_cost_usd: 1.5,
    cost_per_free_call_usd: 0,
  });
  assert.equal(shortSub.metrics.recommended_free_calls_cap, null);
  assert.ok(shortSub.warnings.some((w) => w.includes('留存 < 2 个月')));
});

test('one_time blocks negative net contribution without EPS pollution and guards feePct bounds', () => {
  const blocked = calculateUnitEconomics({
    billing_model: 'one_time',
    price_usd: 10,
    retention_months: 6,
    p95_paid_api_cost_usd: 6,
    cost_per_free_call_usd: 0.05,
  });
  assert.equal(blocked.assumptions.retention_months, 1);
  assert.equal(blocked.metrics.margin_tier, 'BLOCK');
  assert.equal(blocked.metrics.blocking, true);

  // Negative net contribution with tiny cost_per_free_call_usd=1e-10 MUST return 0, never EPS-polluted 10!
  const negNet = calculateUnitEconomics({
    billing_model: 'one_time',
    price_usd: 10,
    p95_paid_api_cost_usd: 4.5,
    cost_per_free_call_usd: 1e-10,
    payment_fee_pct: 0.30,
    payment_fee_fixed_usd: 0.5,
    refund_buffer_pct: 0.25,
  });
  assert.equal(negNet.metrics.blocking, true);
  assert.equal(negNet.metrics.recommended_free_calls_cap, 0);

  assert.throws(() => calculateUnitEconomics({
    price_usd: 10,
    p95_paid_api_cost_usd: 1,
    cost_per_free_call_usd: 0.01,
    payment_fee_pct: 5,
  }), /payment_fee_pct/);

  assert.throws(() => calculateUnitEconomics({
    price_usd: 10,
    p95_paid_api_cost_usd: 1,
    cost_per_free_call_usd: 0.01,
    payment_fee_pct: 0.6,
    refund_buffer_pct: 0.5,
  }), /< 1/);
});

test('CLI prints explicit human verdict, supports --strict-exit, and rejects unknown flags', () => {
  const passOut = execFileSync(process.execPath, [
    ECON_BIN, '--price', '19', '--p95-api-cost', '1.5', '--free-call-cost', '0.02', '--human',
  ], { encoding: 'utf8' });
  assert.ok(passOut.includes('最终判定：通过'));
  assert.ok(passOut.includes('建议免费调用上限：3 次'));

  const blockOut = execFileSync(process.execPath, [
    ECON_BIN, '--price', '10', '--p95-api-cost', '6', '--free-call-cost', '0.02', '--human',
  ], { encoding: 'utf8' });
  assert.ok(blockOut.includes('最终判定：阻断'));

  assert.throws(() => {
    execFileSync(process.execPath, [
      ECON_BIN, '--price', '10', '--p95-api-cost', '6', '--free-call-cost', '0.02', '--strict-exit',
    ], { stdio: 'pipe' });
  }, (err) => err.status === 3);

  assert.throws(() => {
    execFileSync(process.execPath, [ECON_BIN, '--unknown', '1'], { stdio: 'pipe' });
  }, (err) => err.status === 2);
});
