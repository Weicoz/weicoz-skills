import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { filterKeywordsCsv, readTextAutoEncoding, toNumber } from './filter_keywords_csv.mjs';
import { VETO_RULES, evaluateCandidate, scoreOpportunityPool } from './score_opportunity.mjs';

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

test('toNumber rejects range strings and supports multi-currency & K/M suffixes', () => {
  assert.equal(toNumber('100 - 1K'), null);
  assert.equal(toNumber('10–100'), null);
  assert.equal(toNumber('€1.50'), 1.5);
  assert.equal(toNumber('£2.40'), 2.4);
  assert.equal(toNumber('¥12.5'), 12.5);
  assert.equal(toNumber('1.2K'), 1200);
  assert.equal(toNumber('14%'), 14);
});

test('filterKeywordsCsv supports BOM, Chinese Semrush headers, TSV, UTF-16LE, near me count, and NaN/kdFloor guards', () => {
  const zhCsv = '\uFEFF关键词,搜索量,关键词难度 %,每次点击费用 (USD)\n' +
    '发票清理工具,1200,12,1.80\n' +
    'invoice tool near me,800,8,2.50\n' +
    '大词,9000,10,2.00\n';
  const resZh = filterKeywordsCsv(zhCsv);
  assert.equal(resZh.matched_rows, 1);
  assert.equal(resZh.skipped_near_me, 1);
  assert.equal(resZh.items[0].keyword, '发票清理工具');

  const tsv = 'Keyword\tVolume\tKeyword Difficulty\tCPC\nfoo converter\t500\t0\t$2.00\n';
  const resTsv = filterKeywordsCsv(tsv);
  assert.equal(resTsv.delimiter, 'tab');
  assert.equal(resTsv.matched_rows, 1);
  assert.equal(resTsv.items[0].kdroi, 1000);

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

test('SEO fail-closed gates catch null kd, uppercase PROXY, omitted SERP, and bounds', () => {
  const cNullKd = baseSeoCandidate({ seo_metrics: { volume: 500, kd: null, cpc: 2, hits_serp_no_go_zone: false } });
  assert.ok(evaluateCandidate(cNullKd).vetoes.some((v) => v.startsWith('SEO_KD:')));

  const cProxy = baseSeoCandidate({ evidence: { pain_mentions: 5, pain_platforms: 2, data_source_type: 'PROXY' } });
  assert.ok(evaluateCandidate(cProxy).vetoes.some((v) => v.startsWith('SEO_PROXY_ONLY:')));

  const cSerpOmit = baseSeoCandidate({ seo_metrics: { volume: 500, kd: 10, cpc: 2 } });
  assert.ok(evaluateCandidate(cSerpOmit).vetoes.some((v) => v.startsWith('SEO_SERP_UNVERIFIED:')));

  const cSerpHit = baseSeoCandidate({ seo_metrics: { volume: 500, kd: 10, cpc: 2, hits_serp_no_go_zone: true } });
  assert.ok(evaluateCandidate(cSerpHit).vetoes.some((v) => v.startsWith('SEO_SERP_NOGO:')));

  const cLowScore = baseSeoCandidate({ scores: { pay_intent: 4, distribution: 4, personal_edge: 4, delivery_ease: 4, compounding: 4 } });
  assert.equal(evaluateCandidate(cLowScore).eligible, false);
});

test('non-SEO modes (social_direct & managed_agent) validate required checks without SEO metrics', () => {
  const socialOk = baseSeoCandidate({
    id: 'c-social',
    acquisition_mode: 'social_direct',
    seo_metrics: undefined,
    social_checks: { reachable_community_verified: true, manual_cost_or_sop_verified: true },
  });
  assert.equal(evaluateCandidate(socialOk).eligible, true);

  const socialFail = baseSeoCandidate({
    id: 'c-social-bad',
    acquisition_mode: 'social_direct',
    seo_metrics: undefined,
    social_checks: { reachable_community_verified: true, manual_cost_or_sop_verified: false },
  });
  assert.ok(evaluateCandidate(socialFail).vetoes.some((v) => v.startsWith('SOCIAL_NO_PAIN_ANCHOR:')));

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

test('pool enforces unique ids, explicit mode, tie-breaking, 0-ACTIVE exit, and 30-day active lock', () => {
  const c1 = baseSeoCandidate({ id: 'dup' });
  const c2 = baseSeoCandidate({ id: 'dup' });
  assert.throws(() => scoreOpportunityPool({ candidates: [c1, c2] }), /Duplicate candidate id/);

  const noMode = baseSeoCandidate({ id: 'no-mode', acquisition_mode: undefined });
  assert.throws(() => scoreOpportunityPool({ candidates: [noMode] }), /acquisition_mode/);

  // Exact tie -> TIE_NEEDS_HUMAN
  const t1 = baseSeoCandidate({ id: 't1' });
  const t2 = baseSeoCandidate({ id: 't2' });
  const tieRes = scoreOpportunityPool({ candidates: [t1, t2] });
  assert.equal(tieRes.action, 'TIE_NEEDS_HUMAN');
  assert.equal(tieRes.active_id, null);
  assert.deepEqual(tieRes.tied_ids, ['t1', 't2']);

  // Tie broken by pay_intent
  const b1 = baseSeoCandidate({ id: 'b1', scores: { pay_intent: 8, distribution: 6, personal_edge: 7, delivery_ease: 8, compounding: 7 } });
  const b2 = baseSeoCandidate({ id: 'b2', scores: { pay_intent: 6, distribution: 8, personal_edge: 7, delivery_ease: 8, compounding: 7 } });
  const brRes = scoreOpportunityPool({ candidates: [b2, b1] });
  assert.equal(brRes.active_id, 'b1');
  assert.equal(brRes.ranked.filter((r) => r.status === 'ACTIVE').length, 1);

  // 0-ACTIVE exit
  const fail = baseSeoCandidate({ id: 'fail' });
  fail.veto_checks.data_ip_clean = false;
  const zeroRes = scoreOpportunityPool({ candidates: [fail] });
  assert.equal(zeroRes.active_id, null);
  assert.equal(zeroRes.action, 'RETURN_TO_COLLECTION');

  // 30-day state lock blocks new ACTIVE; N5_ARCHIVED unlocks
  const lockedState = 'stage: N2_LOCKED_UNSHIPPED\nactive_id: old-one\nlocked_at: 2026-12-01\n';
  const lockRes = scoreOpportunityPool({ candidates: [baseSeoCandidate()] }, {
    stateYamlText: lockedState,
    now: new Date('2026-12-15T00:00:00Z'),
  });
  assert.equal(lockRes.action, 'LOCKED_ACTIVE_PROJECT');
  assert.equal(lockRes.remaining_lock_days, 16);

  const archivedState = 'stage: N5_ARCHIVED\nactive_id: null\n';
  const unlockedRes = scoreOpportunityPool({ candidates: [baseSeoCandidate()] }, {
    stateYamlText: archivedState,
    now: new Date('2026-12-15T00:00:00Z'),
  });
  assert.equal(unlockedRes.action, 'PROCEED_TO_SHIP');
});

test('CLI subprocess smoke tests for filter_keywords_csv and score_opportunity', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weicoz-scout-cli-'));
  try {
    const csvPath = join(dir, 'kw.csv');
    writeFileSync(csvPath, 'Keyword,Volume,KD,CPC\nmy tool,500,10,1.5\n');
    const csvOut = JSON.parse(execFileSync(process.execPath, [CSV_BIN, '--in', csvPath], { encoding: 'utf8' }));
    assert.equal(csvOut.matched_rows, 1);

    assert.throws(() => {
      execFileSync(process.execPath, [CSV_BIN, '--in', csvPath, '--min-volume', 'abc'], { stdio: 'pipe' });
    }, (err) => err.status === 2);

    const candPath = join(dir, 'cands.json');
    const c = baseSeoCandidate({ seo_metrics: { volume: 6500, kd: 10, cpc: 1.5, hits_serp_no_go_zone: false, has_outdated_serp_competitor: true } });
    writeFileSync(candPath, JSON.stringify({ candidates: [c] }));
    const overrideOut = JSON.parse(execFileSync(process.execPath, [SCORE_BIN, '--in', candPath, '--max-volume', '8000'], { encoding: 'utf8' }));
    assert.equal(overrideOut.action, 'PROCEED_TO_SHIP');

    assert.throws(() => {
      execFileSync(process.execPath, [SCORE_BIN, '--in', candPath, '--strict-exit'], { stdio: 'pipe' });
    }, (err) => err.status === 3);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
