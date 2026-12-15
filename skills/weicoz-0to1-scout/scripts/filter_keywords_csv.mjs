#!/usr/bin/env node
import { existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function normHeader(text) {
  return String(text || '').toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '');
}

export function readTextAutoEncoding(filePath) {
  const buf = readFileSync(filePath);
  if (buf.length >= 2 && buf[0] === 0xff && buf[1] === 0xfe) {
    return buf.subarray(2).toString('utf16le');
  }
  if (buf.length >= 3 && buf[0] === 0xef && buf[1] === 0xbb && buf[2] === 0xbf) {
    return buf.subarray(3).toString('utf8');
  }
  return buf.toString('utf8');
}

export function toNumber(raw, { decimalComma = false } = {}) {
  if (raw === null || raw === undefined) return null;
  let s = String(raw).trim();
  if (!s) return null;
  // Reject range strings such as "100 - 1K" or "10–100"
  if (/\d\s*[-–—~]\s*\d/.test(s)) return null;
  s = s.replace(/^(?:usd|eur|gbp|cny|rmb)\s*/i, '');
  s = s.replace(/[$€£¥]/g, '');
  s = s.replace(/%$/g, '').trim();

  const suffixMatch = /([kmb])$/i.exec(s);
  const suffix = suffixMatch ? suffixMatch[1].toLowerCase() : '';
  let numPart = suffix ? s.slice(0, -1).trim() : s;

  if (decimalComma) {
    // European semicolon-CSV conventions: "1.200,50" -> 1200.5, "0,40" -> 0.4, "1.200" -> 1200
    if (/^[+-]?\d{1,3}(?:\.\d{3})+(?:,\d+)?$/.test(numPart)) {
      numPart = numPart.replace(/\./g, '').replace(',', '.');
    } else if (/^[+-]?\d+,\d+$/.test(numPart)) {
      numPart = numPart.replace(',', '.');
    } else if (!/^[+-]?\d+(?:\.\d+)?$/.test(numPart)) {
      return null;
    }
  } else {
    // Standard dot-decimal conventions: commas are ONLY allowed as valid 3-digit thousands separators
    if (numPart.includes(',')) {
      if (!/^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(numPart)) return null;
      numPart = numPart.replace(/,/g, '');
    } else if (!/^[+-]?\d+(?:\.\d+)?$/.test(numPart)) {
      return null;
    }
  }

  const base = Number(numPart);
  if (!Number.isFinite(base)) return null;
  const mult = suffix === 'k' ? 1e3 : suffix === 'm' ? 1e6 : suffix === 'b' ? 1e9 : 1;
  return base * mult;
}

export function detectDelimiter(content) {
  const firstLine = String(content || '').replace(/^\uFEFF/, '').split(/\r?\n/, 1)[0] || '';
  const counts = { '\t': 0, ',': 0, ';': 0 };
  let inQuotes = false;
  for (let i = 0; i < firstLine.length; i++) {
    const ch = firstLine[i];
    if (ch === '"') inQuotes = !inQuotes;
    else if (!inQuotes && ch in counts) counts[ch]++;
  }
  if (counts['\t'] > 0 && counts['\t'] >= counts[','] && counts['\t'] >= counts[';']) return '\t';
  if (counts[';'] > counts[',']) return ';';
  return ',';
}

export function parseCsv(content, delimiter = detectDelimiter(content)) {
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
    } else if (ch === delimiter) {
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
  if (rows.length === 0) return { delimiter, headers: [], records: [] };
  const headers = rows[0].map((h) => h.trim());
  const records = rows.slice(1).map((vals) => {
    const obj = {};
    headers.forEach((h, idx) => { obj[h] = vals[idx] ?? ''; });
    return obj;
  });
  return { delimiter, headers, records };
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
    keyword: pick(['keyword', 'keywords', 'searchterm', 'term', 'query', '关键词', '关键字']),
    volume: pick(['volume', 'searchvolume', 'avgmonthlysearches', 'monthlysearches', '搜索量', '月搜索量']),
    kd: pick(['kd', 'keyworddifficulty', 'difficulty', 'seodifficulty', '关键词难度', '难度', '竞争难度']),
    cpc: pick(['cpc', 'cpcusd', 'avgcpc', 'costperclick', '每次点击费用', '每次点击费用usd', '点击费用', '单次点击费用', 'cpc美元']),
    cpc_low: pick(['topofpagebidlowrange', '页首出价低位区间']),
    cpc_high: pick(['topofpagebidhighrange', '页首出价高位区间']),
  };
}

function assertFiniteOpt(name, val) {
  if (typeof val !== 'number' || !Number.isFinite(val)) {
    throw new Error(`Invalid numeric option ${name}=${val}`);
  }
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

  for (const [k, v] of Object.entries({ minVolume, maxVolume, minKd, maxKd, minCpc, kdFloor, top })) {
    assertFiniteOpt(k, v);
  }
  if (minVolume < 0 || maxVolume < minVolume) throw new Error(`Invalid volume range [${minVolume}, ${maxVolume}]`);
  if (minKd < 0 || maxKd < minKd) throw new Error(`Invalid KD range [${minKd}, ${maxKd}]`);
  if (minCpc < 0) throw new Error(`minCpc must be >= 0 (got ${minCpc})`);
  if (kdFloor <= 0) throw new Error(`kdFloor must be > 0 (got ${kdFloor})`);
  if (top < 0 || !Number.isInteger(top)) throw new Error(`top must be a non-negative integer (got ${top})`);

  const { delimiter, headers, records } = parseCsv(csvContent);
  if (!headers.length) throw new Error('CSV/TSV has no header row');
  const cols = detectColumns(headers);
  const missing = ['keyword', 'volume', 'kd'].filter((k) => !cols[k]);
  if (missing.length) {
    throw new Error(`Missing required columns: ${missing.join(', ')} (headers: ${headers.join(', ')})`);
  }
  if (!cols.cpc && !cols.cpc_low && !cols.cpc_high) {
    throw new Error('Missing CPC columns (cpc / cpc (usd) / 每次点击费用 / top of page bid range)');
  }

  const numOpts = { decimalComma: delimiter === ';' };
  const kept = [];
  let skippedIncomplete = 0;
  let skippedNearMe = 0;

  for (const r of records) {
    const keyword = String(r[cols.keyword] || '').trim();
    const volume = toNumber(r[cols.volume], numOpts);
    const kd = toNumber(r[cols.kd], numOpts);
    let cpc = cols.cpc ? toNumber(r[cols.cpc], numOpts) : null;
    if (cpc === null) {
      const low = cols.cpc_low ? toNumber(r[cols.cpc_low], numOpts) : null;
      const high = cols.cpc_high ? toNumber(r[cols.cpc_high], numOpts) : null;
      cpc = low !== null && high !== null ? (low + high) / 2 : (low ?? high);
    }
    if (!keyword || volume === null || kd === null || cpc === null) {
      skippedIncomplete++;
      continue;
    }
    if (keyword.toLowerCase().includes('near me')) {
      skippedNearMe++;
      continue;
    }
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
    delimiter: delimiter === '\t' ? 'tab' : delimiter,
    decimal_comma_mode: numOpts.decimalComma,
    thresholds: { minVolume, maxVolume, minKd, maxKd, minCpc, kdFloor, top },
    input_rows: records.length,
    matched_rows: kept.length,
    returned_rows: items.length,
    skipped_incomplete: skippedIncomplete,
    skipped_near_me: skippedNearMe,
    items,
  };
}

function parseStrictNum(raw, flag) {
  if (raw === '' || raw === null || raw === undefined) throw new Error(`${flag} requires a number`);
  const n = Number(raw);
  if (!Number.isFinite(n)) throw new Error(`Invalid numeric value for ${flag}: ${raw}`);
  return n;
}

function parseCliArgs(argv) {
  const opts = {
    inPath: '',
    outPath: '',
    minVolume: 100,
    maxVolume: 5000,
    minKd: 0,
    maxKd: 14,
    minCpc: 1.0,
    kdFloor: 1.0,
    top: 20,
    help: false,
  };
  const take = (i, flag) => {
    if (i + 1 >= argv.length) throw new Error(`${flag} requires a value`);
    return argv[i + 1];
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') opts.help = true;
    else if (arg === '--in') opts.inPath = take(i++, arg);
    else if (arg === '--out') opts.outPath = take(i++, arg);
    else if (arg === '--min-volume') opts.minVolume = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--max-volume') opts.maxVolume = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--min-kd') opts.minKd = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--max-kd') opts.maxKd = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--min-cpc') opts.minCpc = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--kd-floor') opts.kdFloor = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--top') opts.top = parseStrictNum(take(i++, arg), arg);
    else throw new Error(`Unknown option: ${arg}`);
  }
  return opts;
}

function printUsage() {
  console.log(
    'Usage: node filter_keywords_csv.mjs --in <file.csv|tsv> [--out <out.json>] ' +
    '[--min-volume 100] [--max-volume 5000] [--min-kd 0] [--max-kd 14] [--min-cpc 1.0] [--kd-floor 1.0] [--top 20]\n' +
    'Notes: supports UTF-8/UTF-16LE, comma/tab/semicolon delimiters (EU decimal-comma for ;), EN & ZH Semrush/Ahrefs headers; automatically excludes local "near me" queries; outputs JSON.'
  );
}

function main() {
  try {
    const opts = parseCliArgs(process.argv.slice(2));
    if (opts.help) {
      printUsage();
      process.exit(0);
    }
    if (!opts.inPath) throw new Error('--in <file.csv|tsv> is required');
    const content = readTextAutoEncoding(resolve(opts.inPath));
    const result = filterKeywordsCsv(content, opts);
    const json = `${JSON.stringify(result, null, 2)}\n`;
    if (opts.outPath) {
      const abs = resolve(opts.outPath);
      mkdirSync(dirname(abs), { recursive: true });
      writeFileSync(abs, json, 'utf8');
    }
    process.stdout.write(json);
  } catch (err) {
    console.error(`ERROR: ${err.message}`);
    printUsage();
    process.exit(2);
  }
}

function isMainModule(metaUrl) {
  try {
    return Boolean(process.argv[1] && existsSync(process.argv[1]) && realpathSync(process.argv[1]) === fileURLToPath(metaUrl));
  } catch {
    return false;
  }
}

if (isMainModule(import.meta.url)) {
  main();
}
