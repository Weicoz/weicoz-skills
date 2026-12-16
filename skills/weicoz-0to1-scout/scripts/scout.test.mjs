import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { filterKeywordsCsv, readTextAutoEncoding, toNumber } from './filter_keywords_csv.mjs';
import { VETO_RULES, checkActiveLock, evaluateCandidate, scoreOpportunityPool } from './score_opportunity.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const CSV_BIN = join(HERE, 'filter_keywords_csv.mjs');
const SCORE_BIN = join(HERE, 'score_opportunity.mjs');

function baseSeoCandidate(overrides = {}) {
  return {
    id: 'c-seo',
    name: 'Niche Invoice Tool',
    acquisition_mode: 'seo',
    veto_checks: {
      four_box_complete: true,
      has_distribution_path: true,
      data_ip_clean: true,
      payment_compliant: true,
      model_upgrade_friend: true,
      delivery_within_budget: true,
      real_pay_testable: true,
    },
    evidence: {
      pain_mentions: 4,
      pain_platforms: 2,
      verified_paid_behavior: true,
      data_source_type: 'real',
    },
    seo_metrics: {
      volume: 1200,
      kd: 10,
      cpc: 1.5,
      has_outdated_serp_competitor: true,
      hits_serp_no_go_zone: false,
    },
    scores: {
      pay_intent: 8,
      distribution: 7,
      personal_edge: 7,
      delivery_ease: 8,
      compounding: 7,
    },
    ...overrides,
  };
}

test('toNumber rejects range strings, supports EU decimal-comma, and rejects ambiguous commas in dot mode', () => {
  assert.equal(toNumber('100 - 1K'), null);
  assert.equal(toNumber('10–100'), null);
  assert.equal(toNumber('€1.50'), 1.5);
  assert.equal(toNumber('£2.40'), 2.4);
  assert.equal(toNumber('¥12.5'), 12.5);
  assert.equal(toNumber('1.2K'), 1200);
  assert.equal(toNumber('14%'), 14);
  assert.equal(toNumber('1,200.50'), 1200.5);
  assert.equal(toNumber('0,40'), null); // ambiguous comma in non-EU mode -> never becomes 40!
  assert.equal(toNumber('0,40', { decimalComma: true }), 0.4);
  assert.equal(toNumber('1.200', { decimalComma: true }), 1200);
  assert.equal(toNumber('1.200,50', { decimalComma: true }), 1200.5);
});

test('filterKeywordsCsv handles Chinese headers, TSV, UTF-16LE, EU semicolon CSV, near me count, and invalid opt guards', () => {
  const zhCsv = '\uFEFF关键词,搜索量,关键词难度 %,每次点击费用 (USD)\n' +
    '发票清理工具,1200,12,1.80\n' +
    'invoice tool near me,800,8,2.50\n' +
    '大词,9000,10,2.00\n';
  const resZh = filterKeywordsCsv(zhCsv);
  assert.equal(resZh.matched_rows, 1);
  assert.equal(resZh.skipped_near_me, 1);
  assert.equal(resZh.items[0].keyword, '发票清理工具');

  // European semicolon CSV: CPC 0,40 must be 0.4 (rejected by minCpc=1.0), NOT 40!
  const euCsv = 'Keyword;Volume;KD;CPC\nfoo tool;1.200;10;1,85\nbar app;900;5;0,40\n';
  const resEu = filterKeywordsCsv(euCsv);
  assert.equal(resEu.delimiter, ';');
  assert.equal(resEu.decimal_comma_mode, true);
  assert.equal(resEu.matched_rows, 1);
  assert.equal(resEu.items[0].keyword, 'foo tool');
  assert.equal(resEu.items[0].volume, 1200);
  assert.equal(resEu.items[0].cpc, 1.85);

  const tsv = 'Keyword\tVolume\tKeyword Difficulty\tCPC\nfoo converter\t500\t0\t$2.00\n';
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-csv-'));
  try {
    const u16Path = join(dir, 'u16.tsv');
    const bom = Buffer.from([0xff, 0xfe]);
    const body = Buffer.from(tsv, 'utf16le');
    writeFileSync(u16Path, Buffer.concat([bom, body]));
    const loaded = readTextAutoEncoding(u16Path);
    assert.equal(filterKeywordsCsv(loaded).matched_rows, 1);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }

  assert.throws(() => filterKeywordsCsv(tsv, { maxKd: Number.NaN }), /Invalid numeric option/);
  assert.throws(() => filterKeywordsCsv(tsv, { kdFloor: 0 }), /kdFloor must be > 0/);
});

test('all 8 veto rules (V1-V8) individually reject candidate', () => {
  for (const [code, key] of VETO_RULES) {
    const c = baseSeoCandidate();
    c.veto_checks[key] = false;
    const ev = evaluateCandidate(c);
    assert.equal(ev.eligible, false, `expected ${code} (${key}) to veto`);
    assert.ok(ev.vetoes.some((v) => v.startsWith(`${code}:`)), `expected ${code} prefix`);
  }
  const cV2 = baseSeoCandidate({
    evidence: { pain_mentions: 2, pain_platforms: 1, verified_paid_behavior: false, data_source_type: 'real' },
  });
  const evV2 = evaluateCandidate(cV2);
  assert.equal(evV2.eligible, false);
  assert.ok(evV2.vetoes.some((v) => v.startsWith('V2:')));
});

test('SEO fail-closed gates catch null kd, uppercase PROXY, omitted SERP, bounds, and invalid config ranges', () => {
  const cNullKd = baseSeoCandidate({ seo_metrics: { volume: 500, kd: null, cpc: 2, hits_serp_no_go_zone: false } });
  assert.ok(evaluateCandidate(cNullKd).vetoes.some((v) => v.startsWith('SEO_KD:')));

  const cProxy = baseSeoCandidate({ evidence: { pain_mentions: 5, pain_platforms: 2, data_source_type: 'PROXY' } });
  assert.ok(evaluateCandidate(cProxy).vetoes.some((v) => v.startsWith('SEO_PROXY_ONLY:')));

  const cSerpOmit = baseSeoCandidate({ seo_metrics: { volume: 500, kd: 10, cpc: 2 } });
  assert.ok(evaluateCandidate(cSerpOmit).vetoes.some((v) => v.startsWith('SEO_SERP_UNVERIFIED:')));

  const cSerpHit = baseSeoCandidate({ seo_metrics: { volume: 500, kd: 10, cpc: 2, hits_serp_no_go_zone: true } });
  assert.ok(evaluateCandidate(cSerpHit).vetoes.some((v) => v.startsWith('SEO_SERP_NOGO:')));

  assert.throws(() => scoreOpportunityPool({ candidates: [baseSeoCandidate()] }, { seoMinVolume: 5000, seoMaxVolume: 100 }), /Invalid SEO volume range/);
  assert.throws(() => scoreOpportunityPool({ candidates: [baseSeoCandidate()] }, { minPassScore: -10 }), /minPassScore/);
});

test('non-SEO modes (social_direct & managed_agent) validate required checks without SEO metrics', () => {
  const socialOk = baseSeoCandidate({
    id: 'c-social',
    acquisition_mode: 'social_direct',
    seo_metrics: undefined,
    social_checks: { reachable_community_verified: true, manual_cost_or_sop_verified: true },
  });
  assert.equal(evaluateCandidate(socialOk).eligible, true);

  const agentOk = baseSeoCandidate({
    id: 'c-agent',
    acquisition_mode: 'managed_agent',
    seo_metrics: undefined,
    managed_agent_checks: {
      has_existing_sop: true,
      read_only_or_human_approval_v1: true,
      reachable_community_verified: true,
      high_manual_replacement_value: true,
    },
  });
  assert.equal(evaluateCandidate(agentOk).eligible, true);

  const agentFail = baseSeoCandidate({
    id: 'c-agent-bad',
    acquisition_mode: 'managed_agent',
    seo_metrics: undefined,
    managed_agent_checks: { has_existing_sop: true, read_only_or_human_approval_v1: false },
  });
  const evAgent = evaluateCandidate(agentFail);
  assert.ok(evAgent.vetoes.some((v) => v.startsWith('AGENT_WRITE_RISK:')));
  assert.ok(evAgent.vetoes.some((v) => v.startsWith('AGENT_NO_BUYER_POOL:')));
  assert.ok(evAgent.vetoes.some((v) => v.startsWith('AGENT_LOW_VALUE:')));
});

test('active lock guards N2, N3 mid-launch (locked_at >30d + launched_at day 10), overdue unarchived, N4, and traces --force-override', () => {
  const now = new Date('2026-12-15T00:00:00Z');

  // N3 day 10 with locked_at 40d ago -> MUST STAY LOCKED!
  const n3Mid = 'stage: N3_LIVE_14D_DIAG\nactive_id: cand-01\nlocked_at: 2026-11-05\nlaunched_at: 2026-12-05\n';
  const lkN3 = checkActiveLock(n3Mid, { now });
  assert.equal(lkN3.locked, true);
  assert.equal(lkN3.lock_type, 'LIVE_VALIDATION');

  // N3 overdue day 35 unarchived -> MUST STAY LOCKED!
  const n3Over = 'stage: N3_LIVE_14D_DIAG\nactive_id: cand-01\nlocked_at: 2026-10-01\nlaunched_at: 2026-11-10\n';
  assert.equal(checkActiveLock(n3Over, { now }).lock_type, 'LIVE_OVERDUE_UNARCHIVED');

  // N4 graduated -> MUST STAY LOCKED (Product #2 uses new directory)!
  const n4State = 'stage: N4_GROWTH_SCALE\nactive_id: cand-01\nlocked_at: 2026-09-01\nlaunched_at: 2026-09-05\ngraduated_at: 2026-09-25\nstranger_paid_orders: 25\nvisitor_conversion_rate: 0.02\nrefund_rate: 0.03\n';
  assert.equal(checkActiveLock(n4State, { now }).lock_type, 'GRADUATED_USE_NEW_DIR');

  // --force-override leaves explicit trace fields
  const forced = scoreOpportunityPool({ candidates: [baseSeoCandidate()] }, {
    stateYamlText: n3Mid,
    now,
    forceOverride: true,
  });
  assert.equal(forced.action, 'PROCEED_TO_SHIP');
  assert.equal(forced.lock_overridden, true);
  assert.equal(forced.overridden_active_id, 'cand-01');

  // Clean N5_ARCHIVED unlocks
  const archived = 'stage: N5_ARCHIVED\nactive_id: null\nlocked_at: null\nlaunched_at: null\n';
  assert.equal(checkActiveLock(archived, { now }).locked, false);
});

test('pool enforces unique ids, explicit mode, tie-breaking, and 0-ACTIVE exit', () => {
  assert.throws(() => scoreOpportunityPool({ candidates: [baseSeoCandidate({ id: 'dup' }), baseSeoCandidate({ id: 'dup' })] }), /Duplicate candidate id/);
  assert.throws(() => scoreOpportunityPool({ candidates: [baseSeoCandidate({ acquisition_mode: undefined })] }), /acquisition_mode/);

  const tieRes = scoreOpportunityPool({ candidates: [baseSeoCandidate({ id: 't1' }), baseSeoCandidate({ id: 't2' })] });
  assert.equal(tieRes.action, 'TIE_NEEDS_HUMAN');
  assert.deepEqual(tieRes.tied_ids, ['t1', 't2']);

  const fail = baseSeoCandidate({ id: 'fail' });
  fail.veto_checks.data_ip_clean = false;
  assert.equal(scoreOpportunityPool({ candidates: [fail] }).action, 'RETURN_TO_COLLECTION');
});

test('CLI subprocess smoke tests including missing --state fail-closed exit 2', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-scout-cli-'));
  try {
    const csvPath = join(dir, 'kw.csv');
    writeFileSync(csvPath, 'Keyword,Volume,KD,CPC\nmy tool,500,10,1.5\n');
    const csvOut = JSON.parse(execFileSync(process.execPath, [CSV_BIN, '--in', csvPath], { encoding: 'utf8' }));
    assert.equal(csvOut.matched_rows, 1);

    const candPath = join(dir, 'cands.json');
    const c = baseSeoCandidate({ seo_metrics: { volume: 6500, kd: 10, cpc: 1.5, hits_serp_no_go_zone: false, has_outdated_serp_competitor: true } });
    writeFileSync(candPath, JSON.stringify({ candidates: [c] }));

    // Missing --state file MUST exit 2 instead of silently skipping lock!
    assert.throws(() => {
      execFileSync(process.execPath, [SCORE_BIN, '--in', candPath, '--state', join(dir, 'nope.yaml')], { stdio: 'pipe' });
    }, (err) => err.status === 2);

    const overrideOut = JSON.parse(execFileSync(process.execPath, [SCORE_BIN, '--in', candPath, '--max-volume', '8000'], { encoding: 'utf8' }));
    assert.equal(overrideOut.action, 'PROCEED_TO_SHIP');

    assert.throws(() => {
      execFileSync(process.execPath, [SCORE_BIN, '--in', candPath, '--strict-exit'], { stdio: 'pipe' });
    }, (err) => err.status === 3);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('V4.3 People Market Fit (pmf_why_me / people_market_fit) and product_class stay 100% backward compatible', () => {
  // Legacy input without pmf_why_me or product_class remains eligible with a non-blocking PMF reminder
  const legacy = evaluateCandidate(baseSeoCandidate());
  assert.equal(legacy.eligible, true);
  assert.equal(legacy.pmf_why_me, undefined);
  assert.equal(legacy.product_class, undefined);
  assert.ok(legacy.warnings.some((w) => w.includes('People Market Fit')));

  // Providing pmf_why_me clears the PMF warning and echoes the rationale
  const withPmf = evaluateCandidate(baseSeoCandidate({
    pmf_why_me: '深耕跨境财税圈层3年，手握200+活跃卖家社群与真实账务痛点',
    product_class: 'b',
  }));
  assert.equal(withPmf.eligible, true);
  assert.equal(withPmf.product_class, 'B');
  assert.equal(withPmf.pmf_why_me, '深耕跨境财税圈层3年，手握200+活跃卖家社群与真实账务痛点');
  assert.equal(withPmf.warnings.some((w) => w.includes('People Market Fit')), false);

  // Explicit blank pmf_why_me warns without breaking compatibility
  const blankPmf = evaluateCandidate(baseSeoCandidate({ pmf_why_me: '   ' }));
  assert.equal(blankPmf.eligible, true);
  assert.ok(blankPmf.warnings.some((w) => w.includes('pmf_why_me 为空')));

  // Explicit veto_checks.people_market_fit=false deterministically vetoes with V0
  const cNoPmf = baseSeoCandidate();
  cNoPmf.veto_checks.people_market_fit = false;
  const vetoed = evaluateCandidate(cNoPmf);
  assert.equal(vetoed.eligible, false);
  assert.ok(vetoed.vetoes.some((v) => v.startsWith('V0:')));

  // Product class A warns about copy risk; invalid class/type throws
  const classA = evaluateCandidate(baseSeoCandidate({
    pmf_why_me: '已有垂直流量入口',
    product_class: 'A',
  }));
  assert.equal(classA.product_class, 'A');
  assert.ok(classA.warnings.some((w) => w.includes('A 类爆品信息差')));

  assert.throws(() => evaluateCandidate(baseSeoCandidate({ product_class: 'C' })), /Invalid product_class/);
  assert.throws(() => evaluateCandidate(baseSeoCandidate({ pmf_why_me: 123 })), /Invalid pmf_why_me/);
});
