import test from 'node:test';
import assert from 'node:assert/strict';
import { calculateUnitEconomics, classifyApiRatio } from './unit_economics.mjs';

test('classifyApiRatio covers all continuous brackets without gaps', () => {
  assert.equal(classifyApiRatio(0.15).tier, 'SAFE');
  assert.equal(classifyApiRatio(0.20).tier, 'SAFE');
  assert.equal(classifyApiRatio(0.25).tier, 'WARN');
  assert.equal(classifyApiRatio(0.40).tier, 'COMPRESSED');
  assert.equal(classifyApiRatio(0.50).tier, 'COMPRESSED');
  assert.equal(classifyApiRatio(0.51).tier, 'BLOCK');
  assert.equal(classifyApiRatio(0.51).blocking, true);
});

test('subscription model computes net contribution and free call cap cleanly', () => {
  const res = calculateUnitEconomics({
    billing_model: 'subscription',
    price_usd: 15,
    retention_months: 3,
    p95_paid_api_cost_usd: 6,
    cost_per_free_call_usd: 0.05,
    free_to_paid_rate: 0.005,
  });
  // gross=45, fees=45*0.05+1.5=3.75, refund=4.5, net=45-3.75-4.5-6=30.75
  // maxFreeCost=30.75*0.005=0.15375 -> floor(0.15375/0.05)=3
  assert.equal(res.metrics.gross_ltv_usd, 45);
  assert.equal(res.metrics.net_contribution_ltv_usd, 30.75);
  assert.equal(res.metrics.margin_tier, 'SAFE');
  assert.equal(res.metrics.recommended_free_calls_cap, 3);
  assert.equal(res.metrics.blocking, false);
});

test('one_time locks retention_months to 1 and blocks when API > 50%', () => {
  const res = calculateUnitEconomics({
    billing_model: 'one_time',
    price_usd: 9.9,
    retention_months: 6,
    p95_paid_api_cost_usd: 5.5,
    cost_per_free_call_usd: 0.1,
  });
  assert.equal(res.assumptions.retention_months, 1);
  assert.equal(res.metrics.margin_tier, 'BLOCK');
  assert.equal(res.metrics.blocking, true);
  assert.equal(res.metrics.recommended_free_calls_cap, 0);
  assert.ok(res.warnings.length >= 1);
});
