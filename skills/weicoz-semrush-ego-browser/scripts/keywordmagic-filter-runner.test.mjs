import test from 'node:test';
import assert from 'node:assert/strict';
import {
  metric,
  redact,
  pickField,
  rowViolatesThresholds,
  buildEgoFetchScript,
  detectDashboardLoginWall,
} from './keywordmagic-filter-runner.mjs';

test('metric parses K/M/B, currency, percent, and commas', () => {
  assert.equal(metric('1.5K'), 1500);
  assert.equal(metric('$2.45'), 2.45);
  assert.equal(metric('14%'), 14);
  assert.equal(metric('1,200'), 1200);
  assert.equal(metric(''), null);
});

test('redact masks __gmitm query parameter', () => {
  const out = redact('https://example.com/analytics/keywordmagic/?q=test&__gmitm=secret123&db=us');
  assert.ok(!out.includes('secret123'));
  assert.ok(out.includes('__gmitm=%5Bredacted%5D') || out.includes('__gmitm=[redacted]'));
});

test('pickField supports both English and Chinese Semrush headers', () => {
  assert.equal(pickField({ Volume: '1,200', 'KD %': '12' }, ['Volume', '搜索量']), '1,200');
  assert.equal(pickField({ 搜索量: '800', KD: '10' }, ['Volume', '搜索量']), '800');
});

test('rowViolatesThresholds supports inclusive closed interval and maxVolume', () => {
  const row = { volume: '100', kd: '14', cpc_usd: '1.00' };
  assert.equal(
    rowViolatesThresholds(row, { minVolume: 100, maxVolume: 5000, maxKd: 14, minCpc: 1, inclusive: true }),
    false
  );
  assert.equal(
    rowViolatesThresholds(row, { minVolume: 100, maxVolume: 5000, maxKd: 14, minCpc: 1, inclusive: false }),
    true
  );
  assert.equal(
    rowViolatesThresholds({ volume: '5001', kd: '10', cpc_usd: '1.5' }, { minVolume: 100, maxVolume: 5000, maxKd: 14, minCpc: 1, inclusive: true }),
    true
  );
});

test('buildEgoFetchScript uses ego-browser v2.3.1 APIs only', () => {
  const src = buildEgoFetchScript('semrush test', 'https://example.com/analytics/keywordmagic/?q=a', 20, 45);
  assert.ok(src.includes('listTaskSpaces'));
  assert.ok(src.includes('createTaskSpace'));
  assert.ok(src.includes('page.goto'));
  assert.ok(src.includes('page.evaluate'));
  assert.ok(src.includes('timeout: 45000'));
  assert.ok(src.includes('hasPasswordInput'));
  assert.ok(!/useOrCreateTaskSpace|openOrReuseTab|completeTaskSpace|snapshotText/.test(src));
});

test('redact scrubs extra env secrets alongside __gmitm', () => {
  const out = redact(
    { msg: 'login failed for demo_user using demo_pass at https://proxy.example/x?__gmitm=tok99' },
    ['demo_user', 'demo_pass', 'proxy.example']
  );
  assert.ok(!out.msg.includes('demo_user'));
  assert.ok(!out.msg.includes('demo_pass'));
  assert.ok(!out.msg.includes('proxy.example'));
  assert.ok(!out.msg.includes('tok99'));
});

test('detectDashboardLoginWall identifies login and expired-session states', () => {
  assert.equal(detectDashboardLoginWall({ hasPasswordInput: true, title: 'Tools Share' }), 'dashboard_login_required');
  assert.equal(detectDashboardLoginWall({ href: 'https://dash.example/zh/?msg=登录过期或无效' }), 'dashboard_login_expired');
  assert.equal(detectDashboardLoginWall({ title: 'Tools Share', href: 'https://dash.example/zh/' }), 'dashboard_login_required');
  assert.equal(detectDashboardLoginWall({ title: 'Keyword Magic Tool — Semrush', href: 'https://proxy.example/analytics/keywordmagic/' }), null);
});
