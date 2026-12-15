import test from 'node:test';
import assert from 'node:assert/strict';
import {
  metric,
  redact,
  pickField,
  rowViolatesThresholds,
  buildEgoFetchScript,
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
  const src = buildEgoFetchScript('semrush test', 'https://example.com/analytics/keywordmagic/?q=a', 20);
  assert.ok(src.includes('listTaskSpaces'));
  assert.ok(src.includes('createTaskSpace'));
  assert.ok(src.includes('page.goto'));
  assert.ok(src.includes('page.evaluate'));
  assert.ok(!/useOrCreateTaskSpace|openOrReuseTab|completeTaskSpace|snapshotText/.test(src));
});
