#!/usr/bin/env node
import { mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function normHeader(text) {
  return String(text || '').toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '');
}

export function toNumber(raw) {
  if (raw === null || raw === undefined) return null;
  let s = String(raw).trim();
  if (!s) return null;
  s = s.replace(/[$,%\s,]/g, '');
  let mult = 1;
  if (/k$/i.test(s)) { mult = 1e3; s = s.slice(0, -1); }
  else if (/m$/i.test(s)) { mult = 1e6; s = s.slice(0, -1); }
  const n = Number.parseFloat(s);
  return Number.isFinite(n) ? n * mult : null;
}

export function parseCsv(content) {
  const clean = String(content || '').replace(/^\uFEFF/, '');
  const rows = [];
  let row = [];
  let cell = '';
  let inQuotes = false;

  for (let i = 0; i < clean.length; i++) {
    const ch = clean[i];
    if (inQuotes) {
      if (ch === '"' && clean[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      row.push(cell);
      cell = '';
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && clean[i + 1] === '\n') i++;
      row.push(cell);
      if (row.some((v) => v.trim() !== '')) rows.push(row);
      row = [];
      cell = '';
    } else {
      cell += ch;
    }
  }
  if (cell !== '' || row.length > 0) {
    row.push(cell);
    if (row.some((v) => v.trim() !== '')) rows.push(row);
  }
  if (rows.length === 0) return { headers: [], records: [] };
  const headers = rows[0].map((h) => h.trim());
  const records = rows.slice(1).map((vals) => {
    const obj = {};
    headers.forEach((h, idx) => { obj[h] = vals[idx] ?? ''; });
    return obj;
  });
  return { headers, records };
}

export function detectColumns(headers) {
  const normMap = new Map(headers.map((h) => [normHeader(h), h]));
  const pick = (cands) => {
    for (const c of cands) {
      if (normMap.has(c)) return normMap.get(c);
    }
    return null;
  };
  return {
    keyword: pick(['keyword', 'keywords', 'searchterm', 'term', 'query', '关键词']),
    volume: pick(['volume', 'searchvolume', 'avgmonthlysearches', 'monthlysearches', '搜索量']),
    kd: pick(['kd', 'keyworddifficulty', 'difficulty', 'seodifficulty']),
    cpc: pick(['cpc', 'cpcusd', 'avgcpc', 'costperclick']),
    cpc_low: pick(['topofpagebidlowrange']),
    cpc_high: pick(['topofpagebidhighrange']),
  };
}

export function filterKeywordsCsv(csvContent, opts = {}) {
  const {
    minVolume = 100,
    maxVolume = 5000,
    minKd = 0,
    maxKd = 14,
    minCpc = 1.0,
    kdFloor = 1.0,
    top = 20,
  } = opts;

  const { headers, records } = parseCsv(csvContent);
  if (!headers.length) throw new Error('CSV has no header row');
  const cols = detectColumns(headers);
  const missing = ['keyword', 'volume', 'kd'].filter((k) => !cols[k]);
  if (missing.length) throw new Error(`Missing required columns: ${missing.join(', ')} (headers: ${headers.join(', ')})`);
  if (!cols.cpc && !cols.cpc_low && !cols.cpc_high) {
    throw new Error('Missing CPC columns (cpc / cpc (usd) / avg cpc / top of page bid range)');
  }

  const kept = [];
  let skippedIncomplete = 0;

  for (const r of records) {
    const keyword = String(r[cols.keyword] || '').trim();
    const volume = toNumber(r[cols.volume]);
    const kd = toNumber(r[cols.kd]);
    let cpc = cols.cpc ? toNumber(r[cols.cpc]) : null;
    if (cpc === null) {
      const low = cols.cpc_low ? toNumber(r[cols.cpc_low]) : null;
      const high = cols.cpc_high ? toNumber(r[cols.cpc_high]) : null;
      cpc = low !== null && high !== null ? (low + high) / 2 : (low ?? high);
    }
    if (!keyword || volume === null || kd === null || cpc === null) {
      skippedIncomplete++;
      continue;
    }
    if (keyword.toLowerCase().includes('near me')) continue;
    if (volume < minVolume || volume > maxVolume) continue;
    if (kd < minKd || kd > maxKd) continue;
    if (cpc < minCpc) continue;

    const kdroi = (volume * cpc) / Math.max(kd, kdFloor);
    kept.push({
      keyword,
      volume: Number.isInteger(volume) ? volume : Number(volume.toFixed(2)),
      kd: Number(kd.toFixed(2)),
      cpc: Number(cpc.toFixed(4)),
      kdroi: Number(kdroi.toFixed(4)),
    });
  }

  kept.sort((a, b) => b.kdroi - a.kdroi);
  const items = top > 0 ? kept.slice(0, top) : kept;
  return {
    thresholds: { minVolume, maxVolume, minKd, maxKd, minCpc, kdFloor, top },
    input_rows: records.length,
    matched_rows: kept.length,
    returned_rows: items.length,
    skipped_incomplete: skippedIncomplete,
    items,
  };
}

function main() {
  const argv = process.argv.slice(2);
  const get = (flag, fallback) => {
    const i = argv.indexOf(flag);
    return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : fallback;
  };
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log('Usage: node filter_keywords_csv.mjs --in <file.csv> [--out <out.json>] [--min-volume 100] [--max-volume 5000] [--min-kd 0] [--max-kd 14] [--min-cpc 1.0] [--top 20]');
    process.exit(0);
  }
  const inPath = get('--in', '');
  if (!inPath) {
    console.error('ERROR: --in <file.csv> is required');
    process.exit(2);
  }
  const outPath = get('--out', '');
  const result = filterKeywordsCsv(readFileSync(resolve(inPath), 'utf8'), {
    minVolume: Number(get('--min-volume', '100')),
    maxVolume: Number(get('--max-volume', '5000')),
    minKd: Number(get('--min-kd', '0')),
    maxKd: Number(get('--max-kd', '14')),
    minCpc: Number(get('--min-cpc', '1.0')),
    kdFloor: Number(get('--kd-floor', '1.0')),
    top: Number(get('--top', '20')),
  });
  const json = `${JSON.stringify(result, null, 2)}\n`;
  if (outPath) {
    const abs = resolve(outPath);
    mkdirSync(dirname(abs), { recursive: true });
    writeFileSync(abs, json, 'utf8');
  }
  process.stdout.write(json);
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
