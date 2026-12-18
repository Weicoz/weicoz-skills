import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import {
  diagnoseFunnel,
  buildFeishuDigestPayload,
  runCli,
} from './funnel_probe.mjs';

const SCRIPT_PATH = path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'funnel_probe.mjs');

function makeTempJson(obj) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'weicoz-funnel-probe-'));
  const file = path.join(dir, 'metrics.json');
  fs.writeFileSync(file, JSON.stringify(obj, null, 2), 'utf8');
  return { dir, file };
}

test('flags FIRST_SCREEN_DROP when visits >= 100 and core activation < 20%', () => {
  const res = diagnoseFunnel({
    project: 'demo-tool',
    window: '2026-12-12..2026-12-19',
    impressions: 1000,
    clicks: 45,
    visits: 220,
    signups: 30,
    core_actions: 22,
    paywall_views: 15,
    paid_orders: 0,
    refunded_orders: 0,
  });

  assert.equal(res.sample_sufficient_200, true);
  assert.equal(res.primary_bottleneck.code, 'FIRST_SCREEN_DROP');
  assert.equal(res.rates.visit_to_core_action, 0.1);
  assert.equal(res.has_blocking_alert, false);
});

test('flags card-testing anomaly orders and Google Ads guardrail violations', () => {
  const res = diagnoseFunnel({
    project: 'pdf-tool',
    visits: 150,
    core_actions: 80,
    paywall_views: 35,
    paid_orders: 2,
    refunded_orders: 0,
    revenue_usd: 19.8,
    ads_config: {
      campaign_type: 'pmax',
      pmax_enabled: true,
      daily_budget_usd: 25,
      bid_increase_pct: 50,
      exclude_low_intent_geos: false,
    },
    orders: [
      { order_id: 'ord_ok', amount_usd: 9.9, core_actions: 5, card_attempts: 1 },
      { order_id: 'ord_fraud', amount_usd: 9.9, core_actions: 0, card_attempts: 4 },
    ],
  });

  assert.equal(res.sample_sufficient_200, false);
  assert.equal(res.has_blocking_alert, true);
  const codes = new Set(res.alerts.map((a) => a.code));
  assert.ok(codes.has('CARD_TESTING_ALERT'));
  assert.ok(codes.has('ADS_PMAX_FORBIDDEN'));
  assert.ok(codes.has('ADS_BUDGET_TOO_HIGH_FOR_PROBE'));
  assert.ok(codes.has('ADS_BID_STEP_TOO_LARGE'));
  assert.ok(codes.has('ADS_MISSING_GEO_EXCLUSION'));
  assert.ok(codes.has('SAMPLE_BELOW_200'));
});

test('detects HEALTHY_READY_TO_SCALE and builds concise Feishu digest payload', () => {
  const res = diagnoseFunnel({
    project: 'scaled-tool',
    window: '2026-12-01..2026-12-19',
    visits: 600,
    core_actions: 300,
    paywall_views: 150,
    paid_orders: 12,
    refunded_orders: 1,
    revenue_usd: 118.8,
    ad_spend_usd: 35,
  });

  assert.equal(res.primary_bottleneck.code, 'HEALTHY_READY_TO_SCALE');
  const payload = buildFeishuDigestPayload(res);
  assert.equal(payload.msg_type, 'text');
  assert.match(payload.content.text, /scaled-tool/);
  assert.match(payload.content.text, /HEALTHY_READY_TO_SCALE/);
});

test('CLI diagnose & dry-run digest work end-to-end and --send fails cleanly without env var', async () => {
  const { dir, file } = makeTempJson({
    project: 'cli-probe',
    visits: 250,
    core_actions: 120,
    paywall_views: 60,
    paid_orders: 1,
    refunded_orders: 0,
    revenue_usd: 9.9,
  });

  try {
    const diagOut = JSON.parse(execFileSync(process.execPath, [SCRIPT_PATH, 'diagnose', '--in', file], { encoding: 'utf8' }));
    assert.equal(diagOut.primary_bottleneck.code, 'PAYWALL_OR_PRICING_DROP');

    const digestOut = JSON.parse(execFileSync(process.execPath, [SCRIPT_PATH, 'digest', '--in', file], { encoding: 'utf8' }));
    assert.equal(digestOut.mode, 'dry_run');
    assert.equal(digestOut.payload.msg_type, 'text');

    const missingEnvCode = await runCli(['digest', '--in', file, '--send'], {});
    assert.equal(missingEnvCode, 2);

    let capturedUrl = '';
    const mockFetch = async (url) => {
      capturedUrl = url;
      return { ok: true, status: 200, text: async () => '{"code":0}' };
    };
    const sentCode = await runCli(
      ['digest', '--in', file, '--send'],
      { WEICOZ_0TO1_FEISHU_WEBHOOK_URL: 'https://example.invalid/hook/test' },
      mockFetch,
    );
    assert.equal(sentCode, 0);
    assert.equal(capturedUrl, 'https://example.invalid/hook/test');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
