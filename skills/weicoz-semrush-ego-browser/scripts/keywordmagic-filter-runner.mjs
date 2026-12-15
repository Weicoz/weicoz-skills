#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export function option(argv, ...names) {
  for (const name of names) {
    const index = argv.indexOf(`--${name}`);
    if (index >= 0) return argv[index + 1] ?? '';
  }
  return '';
}

export function hasFlag(argv, ...names) {
  return names.some((name) => argv.includes(`--${name}`));
}

export function redact(value) {
  if (Array.isArray(value)) return value.map(redact);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, redact(item)]));
  }
  if (typeof value !== 'string') return value;
  try {
    const url = new URL(value);
    if (url.searchParams.has('__gmitm')) url.searchParams.set('__gmitm', '[redacted]');
    return url.toString();
  } catch {
    return value.replace(/([?&]__gmitm=)[^&\s"']+/g, '$1[redacted]');
  }
}

export function metric(value) {
  let text = String(value ?? '').replace(/[$,%\s,]/g, '');
  if (!text) return null;
  let multiplier = 1;
  if (/k$/i.test(text)) { multiplier = 1e3; text = text.slice(0, -1); }
  else if (/m$/i.test(text)) { multiplier = 1e6; text = text.slice(0, -1); }
  else if (/b$/i.test(text)) { multiplier = 1e9; text = text.slice(0, -1); }
  const num = Number.parseFloat(text);
  return Number.isFinite(num) ? num * multiplier : null;
}

export function range(label) {
  return String(label || '').replaceAll(',', '').match(/\d+(?:\.\d+)?/g)?.map(Number) || [];
}

export function pickField(raw, candidates) {
  for (const key of candidates) {
    if (raw[key] !== undefined && raw[key] !== '') return raw[key];
  }
  const entries = Object.entries(raw);
  for (const cand of candidates) {
    const lc = cand.toLowerCase();
    const hit = entries.find(([k]) => k.toLowerCase() === lc || k.toLowerCase().startsWith(lc));
    if (hit && hit[1] !== '') return hit[1];
  }
  return null;
}

export function rowViolatesThresholds(row, { minVolume = null, maxVolume = null, maxKd = null, minCpc = null, inclusive = false } = {}) {
  const vol = metric(row.volume);
  const kd = metric(row.kd);
  const cpc = metric(row.cpc_usd);
  if (minVolume !== null) {
    if (vol === null) return true;
    if (inclusive ? vol < minVolume : vol <= minVolume) return true;
  }
  if (maxVolume !== null) {
    if (vol === null) return true;
    if (inclusive ? vol > maxVolume : vol >= maxVolume) return true;
  }
  if (maxKd !== null) {
    if (kd === null) return true;
    if (inclusive ? kd > maxKd : kd >= maxKd) return true;
  }
  if (minCpc !== null) {
    if (cpc === null) return true;
    if (inclusive ? cpc < minCpc : cpc <= minCpc) return true;
  }
  return false;
}

export function buildEgoFetchScript(taskName, targetUrl, limit) {
  return `
const spaces = await listTaskSpaces();
const existing = spaces.find((s) => s.name === ${JSON.stringify(taskName)});
let task;
if (existing && existing.state === 'ready') {
  task = await useTaskSpace(${JSON.stringify(taskName)});
} else if (existing && existing.state === 'finished') {
  task = await claimTaskSpace(${JSON.stringify(taskName)});
} else if (existing && existing.state === 'user_control') {
  console.log(JSON.stringify({ authBlocked: true, reason: 'task space is under user_control' }));
  process.exit(0);
} else {
  task = await createTaskSpace(${JSON.stringify(taskName)});
}
const page = task.page('p1');
await page.goto(${JSON.stringify(targetUrl)}, { waitUntil: 'domcontentloaded' });
let state = null;
for (let attempt = 0; attempt < 25; attempt++) {
  state = await page.evaluate((maxRows) => {
    const clean = (v) => String(v || '').replace(/\\s+/g, ' ').trim();
    const pick = (raw, keys) => {
      for (const k of keys) {
        if (raw[k] !== undefined && raw[k] !== '') return raw[k];
      }
      const entries = Object.entries(raw);
      for (const k of keys) {
        const lc = k.toLowerCase();
        const hit = entries.find(([ek]) => ek.toLowerCase() === lc || ek.toLowerCase().startsWith(lc));
        if (hit && hit[1] !== '') return hit[1];
      }
      return null;
    };
    const root = document.querySelector('.sm-kmt-table__table') || document.querySelector('table');
    const headers = root
      ? [...root.querySelectorAll('.sm-table-layout__header-row .sm-table-cell-head[role="columnheader"], thead th')]
          .map((el) => clean(el.innerText))
          .filter(Boolean)
      : [];
    const rowNodes = root
      ? [...root.querySelectorAll('.sm-table-layout__row.sm-table-row-layout, tbody tr')].slice(0, maxRows)
      : [];
    const rows = rowNodes.map((row) => {
      const cells = [...row.querySelectorAll('.sm-table-layout__cell, td')].map((el) => clean(el.innerText));
      const raw = Object.fromEntries(cells.map((v, i) => [headers[i] || 'col_' + (i + 1), v]));
      return {
        keyword: clean(row.querySelector('.sm-cell-phrase__link, a')?.textContent || cells[1] || cells[0]),
        intent: pick(raw, ['Intent', '意图']),
        volume: pick(raw, ['Volume', '搜索量']),
        kd: pick(raw, ['KD %', 'KD', 'Keyword Difficulty']),
        cpc_usd: pick(raw, ['CPC (USD)', 'CPC', 'CPC ($)']),
        sf: pick(raw, ['SF', 'SERP Features']),
        updated: pick(raw, ['Updated', '已更新']),
        _raw: raw,
      };
    }).filter((r) => r.keyword && !['取消全选', '复制', 'Select all', 'Copy'].includes(r.keyword));
    const label = (testId) => {
      const wrapper = document.querySelector('[data-testid="' + testId + '"]');
      const trigger = wrapper?.querySelector('button[role="combobox"]');
      return clean(trigger?.getAttribute('aria-label') || wrapper?.innerText || '');
    };
    return {
      href: location.href,
      title: document.title,
      heading: clean(document.querySelector('h1')?.innerText),
      filters: { volume: label('volume'), kd: label('kd'), cpc: label('cpc') },
      headers,
      rowCount: rows.length,
      rows,
    };
  }, ${limit});
  if (state.title && state.title.includes('Keyword Magic Tool') && state.rowCount > 0) break;
  await page.waitForTimeout(1000);
}
console.log(JSON.stringify({ state }));
`;
}

function fail(message, details = {}) {
  // Per ego-browser v2.3.1 rules: NEVER call task.finish() on errors or user_control handoffs.
  console.error(JSON.stringify(redact({ success: false, error: message, ...details })));
  process.exit(1);
}

function runEgo(source) {
  const result = spawnSync('ego-browser', ['nodejs'], {
    input: source,
    encoding: 'utf8',
    maxBuffer: 10 * 1024 * 1024,
  });
  if (result.error) fail('ego-browser unavailable', { detail: result.error.message });
  if (result.status !== 0) fail('ego-browser failed', { detail: (result.stderr || result.stdout).trim() });
  return result.stdout.trim();
}

function finishTask(taskName) {
  const source = `
const task = await useTaskSpace(${JSON.stringify(taskName)});
await task.finish({ keep: [] });
console.log(JSON.stringify({ finished: true }));
`;
  return spawnSync('ego-browser', ['nodejs'], { input: source, encoding: 'utf8' });
}

function lastJson(output) {
  const lines = output.split('\n').map((line) => line.trim()).filter(Boolean).reverse();
  for (const line of lines) {
    try { return JSON.parse(line); } catch {}
  }
  fail('ego-browser returned no JSON result', { output });
}

function main() {
  const argv = process.argv.slice(2);
  const query = option(argv, 'query');
  const db = option(argv, 'db') || 'us';
  const fid = option(argv, 'fid') || process.env.WEICOZ_SEMRUSH_FID || '';
  const seedUrlValue = option(argv, 'seed-url', 'seedUrl');
  const minVolumeRaw = option(argv, 'minVolume');
  const maxVolumeRaw = option(argv, 'maxVolume');
  const maxKdRaw = option(argv, 'maxKd');
  const minCpcRaw = option(argv, 'minCpc');
  const inclusive = hasFlag(argv, 'inclusive');
  const keepOpen = hasFlag(argv, 'keep-open', 'keepOpen');
  const limit = Math.min(Math.max(Number(option(argv, 'limit') || 20), 1), 100);
  const taskName = option(argv, 'task') || 'semrush keyword research';
  const proxyHost = process.env.WEICOZ_SEMRUSH_PROXY_HOST;

  if (!query || !seedUrlValue || !maxKdRaw || !minCpcRaw) {
    fail('Usage: --query --seed-url --maxKd --minCpc are required (optional: --minVolume --maxVolume --inclusive --keep-open)');
  }
  if (!proxyHost) fail('WEICOZ_SEMRUSH_PROXY_HOST is required');

  const minVolume = minVolumeRaw !== '' ? Number(minVolumeRaw) : null;
  const maxVolume = maxVolumeRaw !== '' ? Number(maxVolumeRaw) : null;
  const maxKd = Number(maxKdRaw);
  const minCpc = Number(minCpcRaw);

  let seedUrl;
  try { seedUrl = new URL(seedUrlValue); } catch { fail('--seed-url must be an absolute URL'); }
  const filter = seedUrl.searchParams.get('filter');
  if (!filter) fail('The verified seed URL has no Semrush filter state');

  const target = new URL(`https://${proxyHost}/analytics/keywordmagic/`);
  target.searchParams.set('q', query);
  target.searchParams.set('db', db);
  if (fid) target.searchParams.set('fid', fid);
  target.searchParams.set('filter', filter);
  const gmitm = seedUrl.searchParams.get('__gmitm');
  if (gmitm) target.searchParams.set('__gmitm', gmitm);

  const payload = lastJson(runEgo(buildEgoFetchScript(taskName, target.toString(), limit)));
  if (payload.authBlocked) fail('Auth or user_control block', { auth_blocked: true, detail: payload.reason });
  const state = payload.state || {};

  let current;
  try { current = new URL(state.href); } catch { fail('Semrush returned an invalid page URL', { state }); }
  if (!state.title?.includes('Keyword Magic Tool')) {
    fail('Semrush did not render Keyword Magic Tool (possible auth/login wall)', { auth_blocked: true, state });
  }
  if (current.searchParams.get('q') !== query || current.searchParams.get('db') !== db) {
    fail('Semrush rendered a stale query', { state });
  }
  if (fid && current.searchParams.get('fid') !== fid) {
    fail('Semrush rendered the wrong fid', { state });
  }
  if (!state.rowCount) fail('Semrush rendered no keyword rows', { state });

  const violations = state.rows.filter((row) =>
    rowViolatesThresholds(row, { minVolume, maxVolume, maxKd, minCpc, inclusive })
  );
  if (violations.length) {
    fail('Rendered rows violate requested thresholds', { violations: violations.slice(0, 3) });
  }

  const result = {
    success: true,
    source: 'ego-browser-live-dom',
    url: redact(state.href),
    query,
    db,
    fid: fid || null,
    filters: { minVolume, maxVolume, maxKd, minCpc, inclusive },
    row_count: state.rowCount,
    rows: state.rows,
  };

  if (!keepOpen) {
    const cleanup = finishTask(taskName);
    if (cleanup && cleanup.status !== 0) result.cleanup_error = (cleanup.stderr || cleanup.stdout).trim();
  }

  process.stdout.write(`${JSON.stringify(result)}\n`);
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
