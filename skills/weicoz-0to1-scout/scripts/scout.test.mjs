import test from 'node:test';
import assert from 'node:assert/strict';
import { filterKeywordsCsv } from './filter_keywords_csv.mjs';
import { scoreOpportunityPool } from './score_opportunity.mjs';

const validChecks = {
  four_box_complete: true,
  has_distribution_path: true,
  data_ip_clean: true,
  payment_compliant: true,
  model_upgrade_friend: true,
  delivery_within_budget: true,
  real_pay_testable: true,
};

test('filterKeywordsCsv handles BOM, inclusive novice bounds, near me, and KDRoi sort', () => {
  const csv = [
    '\uFEFFKeyword,Volume,KD,CPC (USD)',
    '"invoice to csv tool",100,14,$1.00',
    '"plumber near me",1200,5,$3.00',
    '"huge keyword",9000,10,$2.50',
    '"best ocr invoice",2000,5,$2.00',
    '"cheap cpc word",1000,5,$0.40',
  ].join('\n');
  const res = filterKeywordsCsv(csv);
  assert.equal(res.matched_rows, 2);
  assert.equal(res.items[0].keyword, 'best ocr invoice');
  assert.equal(res.items[1].keyword, 'invoice to csv tool');
});

test('scoreOpportunityPool selects single ACTIVE and demotes runner-up to WATCH', () => {
  const res = scoreOpportunityPool([
    {
      id: 'c1',
      name: 'SEO Micro Tool',
      acquisition_mode: 'seo',
      veto_checks: validChecks,
      evidence: { pain_mentions: 4, pain_platforms: 2, data_source_type: 'real' },
      seo_metrics: { volume: 1200, kd: 10, cpc: 1.5, has_outdated_serp_competitor: true, hits_serp_no_go_zone: false },
      scores: { pay_intent: 7, distribution: 7, personal_edge: 6, delivery_ease: 8, compounding: 7 },
    },
    {
      id: 'c2',
      name: 'Managed Compliance Agent',
      acquisition_mode: 'managed_agent',
      veto_checks: validChecks,
      evidence: { verified_paid_behavior: true },
      managed_agent_checks: { has_existing_sop: true, read_only_or_human_approval_v1: true },
      scores: { pay_intent: 8, distribution: 7, personal_edge: 8, delivery_ease: 7, compounding: 8 },
    },
  ]);
  assert.equal(res.action, 'PROCEED_TO_SHIP');
  assert.equal(res.active_id, 'c2');
  assert.equal(res.ranked[0].score, 76);
  assert.equal(res.ranked[0].status, 'ACTIVE');
  assert.equal(res.ranked[1].status, 'WATCH');
});

test('scoreOpportunityPool returns 0 ACTIVE (RETURN_TO_COLLECTION) when all fail vetoes', () => {
  const res = scoreOpportunityPool([
    {
      id: 'bad-ip',
      name: 'Scraped Data SaaS',
      acquisition_mode: 'social_direct',
      veto_checks: { ...validChecks, data_ip_clean: false },
      evidence: { pain_mentions: 5, pain_platforms: 2 },
      social_checks: { reachable_community_verified: true },
      scores: { pay_intent: 9, distribution: 9, personal_edge: 9, delivery_ease: 9, compounding: 9 },
    },
    {
      id: 'proxy-only',
      name: 'Proxy SEO Tool',
      acquisition_mode: 'seo',
      veto_checks: validChecks,
      evidence: { pain_mentions: 4, pain_platforms: 2, data_source_type: 'proxy' },
      seo_metrics: { volume: 1000, kd: 8, cpc: 1.2, has_outdated_serp_competitor: true },
      scores: { pay_intent: 8, distribution: 8, personal_edge: 8, delivery_ease: 8, compounding: 8 },
    },
  ]);
  assert.equal(res.active_id, null);
  assert.equal(res.action, 'RETURN_TO_COLLECTION');
  assert.ok(res.ranked.every((r) => r.status === 'REJECTED'));
});

test('managed_agent without SOP or human approval is vetoed; >10 candidates throws', () => {
  const res = scoreOpportunityPool([
    {
      id: 'unsafe-agent',
      acquisition_mode: 'managed_agent',
      veto_checks: validChecks,
      evidence: { verified_paid_behavior: true },
      managed_agent_checks: { has_existing_sop: false, read_only_or_human_approval_v1: false },
      scores: { pay_intent: 9, distribution: 8, personal_edge: 8, delivery_ease: 7, compounding: 8 },
    },
  ]);
  assert.equal(res.active_id, null);
  assert.ok(res.ranked[0].vetoes.some((v) => v.startsWith('AGENT_NO_SOP')));
  assert.ok(res.ranked[0].vetoes.some((v) => v.startsWith('AGENT_WRITE_RISK')));

  const eleven = Array.from({ length: 11 }, (_, i) => ({ id: `c${i}`, acquisition_mode: 'social_direct' }));
  assert.throws(() => scoreOpportunityPool(eleven), /Pool limit exceeded/);
});
