#!/usr/bin/env node
import { readFileSync, realpathSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const VETO_RULES = [
  ['V1', 'four_box_complete', '四格填空不完整（缺具体人群/场景/替代代价/问题）'],
  ['V3', 'has_distribution_path', '无清晰首周分发触达路径（答不出“为什么是我”）'],
  ['V4', 'data_ip_clean', '数据源无许可证/未授权爬虫商用或存在商标侵权风险'],
  ['V5', 'payment_compliant', '触碰支付通道禁区或灰产红线'],
  ['V6', 'model_upgrade_friend', '基础模型变强 10 倍会清零产品核心价值'],
  ['V7', 'delivery_within_budget', '交付过重超出启动预算或低成本验证周期'],
  ['V8', 'real_pay_testable', '无法在 7–14 天内设计真金白银首单验证'],
];

export const WEIGHTS = {
  pay_intent: 3,
  distribution: 3,
  personal_edge: 2,
  delivery_ease: 1,
  compounding: 1,
};

export const DEFAULT_CONFIG = {
  minPassScore: 60,
  painMinMentions: 3,
  painMinPlatforms: 2,
  seoMinVolume: 100,
  seoMaxVolume: 5000,
  seoMinKd: 0,
  seoMaxKd: 14,
  seoMinCpc: 1.0,
};

export function evaluateCandidate(candidate, cfg = DEFAULT_CONFIG) {
  const mode = candidate.acquisition_mode || 'seo';
  if (!['seo', 'social_direct', 'managed_agent'].includes(mode)) {
    throw new Error(`Invalid acquisition_mode for ${candidate.id}: ${mode}`);
  }
  const vetoes = [];
  const warnings = [];
  const checks = candidate.veto_checks || {};

  for (const [code, key, desc] of VETO_RULES) {
    if (checks[key] !== true) vetoes.push(`${code}:${desc}`);
  }

  // V2: Cross-platform pain evidence gate OR verified paid behavior
  const ev = candidate.evidence || {};
  const mentions = Number(ev.pain_mentions ?? 0);
  const platforms = Number(ev.pain_platforms ?? 0);
  const hasPaidBehavior = ev.verified_paid_behavior === true;
  const painGatePass = mentions >= cfg.painMinMentions && platforms >= cfg.painMinPlatforms;
  if (!painGatePass && !hasPaidBehavior) {
    vetoes.push(`V2:证据门槛未过（痛点提及 ${mentions}/${cfg.painMinMentions}、跨平台 ${platforms}/${cfg.painMinPlatforms}，且无已核实付费行为）`);
  }

  // Mode-specific gate (prevents false killing of managed_agent / social_direct by SEO metrics)
  if (mode === 'seo') {
    if (ev.data_source_type === 'proxy') {
      vetoes.push('SEO_PROXY_ONLY:仅凭免费 proxy 数据不得直接判通过，须补真实 KD 或 SERP 首页核验');
    }
    const seo = candidate.seo_metrics || {};
    if (seo.hits_serp_no_go_zone === true) {
      vetoes.push('SEO_SERP_NOGO:命中 4 类 SERP 禁区（视频/AI直答/官方工具/强品牌霸屏）');
    }
    const vol = Number(seo.volume);
    const kd = Number(seo.kd);
    const cpc = Number(seo.cpc);
    if (!Number.isFinite(vol) || vol < cfg.seoMinVolume || vol > cfg.seoMaxVolume) {
      vetoes.push(`SEO_VOLUME:月搜 ${seo.volume} 超出新手闭区间 [${cfg.seoMinVolume}, ${cfg.seoMaxVolume}]`);
    }
    if (!Number.isFinite(kd) || kd < cfg.seoMinKd || kd > cfg.seoMaxKd) {
      vetoes.push(`SEO_KD:KD ${seo.kd} 超出新手闭区间 [${cfg.seoMinKd}, ${cfg.seoMaxKd}]`);
    }
    if (!Number.isFinite(cpc) || cpc < cfg.seoMinCpc) {
      vetoes.push(`SEO_CPC:CPC ${seo.cpc} 低于商业意图线 >= $${cfg.seoMinCpc}`);
    }
    if (seo.has_outdated_serp_competitor !== true) {
      warnings.push('首页未确认存在“老旧简陋站点”，切入难度可能高于预期');
    }
  } else if (mode === 'managed_agent') {
    const ma = candidate.managed_agent_checks || {};
    if (ma.has_existing_sop !== true) {
      vetoes.push('AGENT_NO_SOP:托管 Agent 必须建立在已有重复 SOP 之上，无 SOP 不可自动化');
    }
    if (ma.read_only_or_human_approval_v1 !== true) {
      vetoes.push('AGENT_WRITE_RISK:托管 Agent 首版必须只读或保留发送前人工审批');
    }
  } else if (mode === 'social_direct') {
    const sd = candidate.social_checks || {};
    if (sd.reachable_community_verified !== true) {
      vetoes.push('SOCIAL_UNREACHABLE:未核实可合规触达的垂直社区或目标人群池');
    }
  }

  const s = candidate.scores || {};
  let total = 0;
  for (const [k, w] of Object.entries(WEIGHTS)) {
    const v = Number(s[k]);
    if (!Number.isFinite(v) || v < 0 || v > 10) {
      throw new Error(`Invalid score ${k}=${s[k]} for ${candidate.id} (expected 0..10)`);
    }
    total += v * w;
  }
  total = Number(total.toFixed(1));

  const eligible = vetoes.length === 0 && total >= cfg.minPassScore;
  return {
    id: candidate.id,
    name: candidate.name || candidate.id,
    acquisition_mode: mode,
    score: total,
    eligible,
    vetoes,
    warnings,
    status: eligible ? 'ELIGIBLE' : 'REJECTED',
  };
}

export function scoreOpportunityPool(input, cfg = DEFAULT_CONFIG) {
  const list = Array.isArray(input) ? input : input?.candidates;
  if (!Array.isArray(list) || list.length === 0) {
    throw new Error('candidates array must be non-empty');
  }
  if (list.length > 10) {
    throw new Error(`Pool limit exceeded: got ${list.length} candidates, max allowed is 10`);
  }

  const evaluated = list.map((c) => evaluateCandidate(c, cfg));
  evaluated.sort((a, b) => {
    if (a.eligible !== b.eligible) return a.eligible ? -1 : 1;
    return b.score - a.score;
  });

  const winner = evaluated.find((e) => e.eligible) || null;
  for (const item of evaluated) {
    if (winner && item.id === winner.id) item.status = 'ACTIVE';
    else if (item.eligible) item.status = 'WATCH';
    else item.status = 'REJECTED';
  }

  return {
    formula: '3*pay_intent + 3*distribution + 2*personal_edge + 1*delivery_ease + 1*compounding',
    min_pass_score: cfg.minPassScore,
    active_id: winner ? winner.id : null,
    action: winner ? 'PROCEED_TO_SHIP' : 'RETURN_TO_COLLECTION',
    ranked: evaluated,
  };
}

function main() {
  const argv = process.argv.slice(2);
  let inPath = '';
  let human = false;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--in' && argv[i + 1]) inPath = argv[++i];
    else if (argv[i] === '--human') human = true;
    else if (argv[i] === '--help' || argv[i] === '-h') {
      console.log('Usage: node score_opportunity.mjs --in <candidates.json> [--human]');
      process.exit(0);
    }
  }
  if (!inPath) {
    console.error('ERROR: --in <candidates.json> is required');
    process.exit(2);
  }
  const data = JSON.parse(readFileSync(resolve(inPath), 'utf8'));
  const res = scoreOpportunityPool(data);
  if (human) {
    console.log(`决策动作：${res.action}｜唯一推进项：${res.active_id || '无（全部否决，回到采集）'}`);
    console.log(`透明公式：${res.formula}（及格线 >= ${res.min_pass_score}）`);
    for (const r of res.ranked) {
      console.log(`- [${r.status}] ${r.id} (${r.name}, mode=${r.acquisition_mode}) => ${r.score} 分`);
      for (const v of r.vetoes) console.log(`    否决：${v}`);
      for (const w of r.warnings) console.log(`    提示：${w}`);
    }
  } else {
    console.log(JSON.stringify(res, null, 2));
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
