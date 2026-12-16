#!/usr/bin/env node
import { existsSync, readFileSync, realpathSync } from 'node:fs';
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
  lockDays: 30,
};

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function strictFiniteNumber(val) {
  if (typeof val === 'number') return Number.isFinite(val) ? val : null;
  if (typeof val === 'string') {
    const s = val.trim();
    if (!s) return null;
    const n = Number(s);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function parseIsoDateStrict(value) {
  if (typeof value !== 'string') return null;
  const s = value.trim();
  if (!ISO_DATE_RE.test(s)) return null;
  const [y, m, d] = s.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return dt;
}

function utcDayStart(dt) {
  return Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth(), dt.getUTCDate());
}

function stripInlineComment(rawVal) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < rawVal.length; i++) {
    const ch = rawVal[i];
    if (ch === "'" && !inDouble) inSingle = !inSingle;
    else if (ch === '"' && !inSingle && rawVal[i - 1] !== '\\') inDouble = !inDouble;
    else if (ch === '#' && !inSingle && !inDouble && (i === 0 || /\s/.test(rawVal[i - 1]))) {
      return rawVal.slice(0, i).trim();
    }
  }
  return rawVal.trim();
}

function parseStateYaml(text) {
  const out = {};
  for (const rawLine of String(text || '').split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const idx = trimmed.indexOf(':');
    if (idx <= 0) continue;
    const key = trimmed.slice(0, idx).trim();
    let val = stripInlineComment(trimmed.slice(idx + 1));
    if ((val.startsWith('"') && val.endsWith('"') && val.length >= 2) ||
        (val.startsWith("'") && val.endsWith("'") && val.length >= 2)) {
      val = val.slice(1, -1);
    } else if (val === 'null' || val === '~' || val === '') {
      val = null;
    } else if (val === 'true') {
      val = true;
    } else if (val === 'false') {
      val = false;
    } else if (/^-?\d+(?:\.\d+)?$/.test(val)) {
      val = Number(val);
    }
    out[key] = val;
  }
  return out;
}

function normalizeActiveId(val) {
  if (val === null || val === undefined) return null;
  if (typeof val === 'number' && Number.isFinite(val)) return String(val);
  if (typeof val !== 'string') return null;
  const s = val.trim();
  if (!s || s.toLowerCase() === 'null' || s === '~') return null;
  return s;
}

function parsePastOrToday(val, nowUtc) {
  const dt = parseIsoDateStrict(val);
  if (!dt) return null;
  if (dt.getTime() > nowUtc) return null;
  return dt;
}

export function checkActiveLock(stateYamlText, { now = new Date(), lockDays = 30 } = {}) {
  if (!stateYamlText) return { locked: false };
  const state = parseStateYaml(stateYamlText);
  const nowUtc = utcDayStart(now);
  const activeId = normalizeActiveId(state.active_id);
  const launchedDt = parsePastOrToday(state.launched_at, nowUtc);
  const lockedDt = parsePastOrToday(state.locked_at, nowUtc);
  const graduatedDt = parsePastOrToday(state.graduated_at, nowUtc);

  // Only unlocked when active_id, launched_at, and locked_at are all cleared (including clean N5_ARCHIVED)
  if (activeId === null && launchedDt === null && lockedDt === null) {
    return { locked: false, archived: state.stage === 'N5_ARCHIVED' };
  }

  const labelId = activeId || '(未命名标的)';

  // Graduated N4 product: Product #2 must use a new project directory, never overwrite Product #1!
  const orders = typeof state.stranger_paid_orders === 'number' ? state.stranger_paid_orders : null;
  const conv = typeof state.visitor_conversion_rate === 'number' ? state.visitor_conversion_rate : null;
  const refund = typeof state.refund_rate === 'number' ? state.refund_rate : null;
  const meetsN4 = activeId !== null && launchedDt !== null &&
    orders !== null && orders >= 10 && conv !== null && conv >= 0.01 && refund !== null && refund <= 0.10;
  if (graduatedDt !== null || meetsN4) {
    return {
      locked: true,
      lock_type: 'GRADUATED_USE_NEW_DIR',
      active_id: labelId,
      remaining_days: null,
      reason: `当前目录为已毕业产品 #1（${labelId}），若矩阵门禁就绪需开产品 #2，必须在新项目目录建独立 0to1/state.yaml，严禁原地覆盖`,
    };
  }

  // Live N3 validation period: ALWAYS locked until cleanly archived as N5_ARCHIVED (never unlock mid-launch because locked_at > 30d!)
  if (launchedDt !== null) {
    const daysLive = Math.floor((nowUtc - launchedDt.getTime()) / 86400000);
    const remaining = Math.max(0, lockDays - daysLive);
    return {
      locked: true,
      lock_type: daysLive >= lockDays ? 'LIVE_OVERDUE_UNARCHIVED' : 'LIVE_VALIDATION',
      active_id: labelId,
      elapsed_days: daysLive,
      remaining_days: remaining,
      reason: daysLive >= lockDays
        ? `当前标的 ${labelId} 已上线 ${daysLive} 天（达到 Day 30 判决线）但尚未归档为 N5_ARCHIVED，请先按协议归档重置再回 scout`
        : `当前标的 ${labelId} 处于上线验证期第 ${daysLive} 天（距 Day 30 剩 ${remaining} 天），验证必须串行，严禁中途覆盖选新标的`,
    };
  }

  // N2 locked unlaunched: stay locked until archived (distinguish within 30d vs overdue unarchived)
  if (!lockedDt) {
    return {
      locked: true,
      lock_type: 'LOCKED_MISSING_DATE',
      active_id: labelId,
      remaining_days: lockDays,
      reason: `现有 state.yaml 存在活跃标的 ${labelId}（缺少合法过往 locked_at 且未归档），暂停开新选品`,
    };
  }
  const elapsedLocked = Math.floor((nowUtc - lockedDt.getTime()) / 86400000);
  if (elapsedLocked < lockDays) {
    const remaining = lockDays - elapsedLocked;
    return {
      locked: true,
      lock_type: 'LOCKED_30D',
      active_id: labelId,
      elapsed_days: elapsedLocked,
      remaining_days: remaining,
      reason: `当前标的 ${labelId} 处于 30 天单标的锁定期（已过 ${elapsedLocked} 天，剩余 ${remaining} 天），完成首单或归档止损前禁止锁新标的`,
    };
  }
  return {
    locked: true,
    lock_type: 'OVERDUE_UNARCHIVED',
    active_id: labelId,
    elapsed_days: elapsedLocked,
    remaining_days: 0,
    reason: `当前标的 ${labelId} 已锁定 ${elapsedLocked} 天仍未上线（超 30 天锁定期），须先归档快照至 0to1/archive/ 并重置为 N5_ARCHIVED 再回 scout，禁止无快照覆盖`,
  };
}

function validateConfig(cfg) {
  for (const k of ['minPassScore', 'painMinMentions', 'painMinPlatforms', 'seoMinVolume', 'seoMaxVolume', 'seoMinKd', 'seoMaxKd', 'seoMinCpc', 'lockDays']) {
    if (typeof cfg[k] !== 'number' || !Number.isFinite(cfg[k])) {
      throw new Error(`Invalid numeric config ${k}=${cfg[k]}`);
    }
  }
  if (cfg.minPassScore < 0 || cfg.minPassScore > 100) throw new Error(`minPassScore must be in [0, 100] (got ${cfg.minPassScore})`);
  if (cfg.seoMinVolume < 0 || cfg.seoMaxVolume < cfg.seoMinVolume) {
    throw new Error(`Invalid SEO volume range [${cfg.seoMinVolume}, ${cfg.seoMaxVolume}]`);
  }
  if (cfg.seoMinKd < 0 || cfg.seoMaxKd < cfg.seoMinKd) {
    throw new Error(`Invalid SEO KD range [${cfg.seoMinKd}, ${cfg.seoMaxKd}]`);
  }
  if (cfg.seoMinCpc < 0) throw new Error(`seoMinCpc must be >= 0 (got ${cfg.seoMinCpc})`);
  if (cfg.lockDays < 1) throw new Error(`lockDays must be >= 1 (got ${cfg.lockDays})`);
}

export function evaluateCandidate(candidate, cfgInput = {}) {
  const cfg = { ...DEFAULT_CONFIG, ...cfgInput };
  validateConfig(cfg);
  if (!candidate || typeof candidate !== 'object') {
    throw new Error('Each candidate must be an object');
  }
  if (typeof candidate.id !== 'string' || !candidate.id.trim()) {
    throw new Error('Each candidate must provide a non-empty string id');
  }
  const id = candidate.id.trim();
  const mode = candidate.acquisition_mode;
  if (!['seo', 'social_direct', 'managed_agent'].includes(mode)) {
    throw new Error(`Missing or invalid acquisition_mode for ${id}: ${JSON.stringify(mode)} (expected seo | social_direct | managed_agent)`);
  }

  const vetoes = [];
  const warnings = [];
  const checks = candidate.veto_checks || {};

  // Gate 0 (V4.3 People Market Fit): optional for 100% backward compatibility with legacy schemas.
  let pmfWhyMe = null;
  if (candidate.pmf_why_me !== undefined && candidate.pmf_why_me !== null) {
    if (typeof candidate.pmf_why_me !== 'string') {
      throw new Error(`Invalid pmf_why_me for ${id} (expected string)`);
    }
    const trimmedPmf = candidate.pmf_why_me.trim();
    if (trimmedPmf) {
      pmfWhyMe = trimmedPmf;
    } else {
      warnings.push('第 0 问 pmf_why_me 为空，立项前须写清具体触达通道与不可复制的长期信任依据');
    }
  }
  if (checks.people_market_fit === false) {
    vetoes.push('V0:未过第 0 立项闸门 People Market Fit（无法证明为什么是我能持续触达并建立长期信任）');
  } else if (!pmfWhyMe && checks.people_market_fit !== true && candidate.pmf_why_me === undefined) {
    warnings.push('未填写第 0 问 pmf_why_me（People Market Fit：为什么是我能持续触达并赢得长期信任），立项前建议补齐');
  }

  // Optional V4.3 product_class ("A" = info-arbitrage hit, "B" = brand compounding)
  let productClass = null;
  if (candidate.product_class !== undefined && candidate.product_class !== null) {
    if (typeof candidate.product_class !== 'string') {
      throw new Error(`Invalid product_class for ${id} (expected "A" | "B")`);
    }
    const cls = candidate.product_class.trim().toUpperCase();
    if (cls !== 'A' && cls !== 'B') {
      throw new Error(`Invalid product_class=${JSON.stringify(candidate.product_class)} for ${id} (expected "A" | "B")`);
    }
    productClass = cls;
    if (cls === 'A') {
      warnings.push('A 类爆品信息差：见效快但易被 AI 复刻，须严控 48h 交付与低成本分母，勿误当 B 类品牌复利');
    }
  }

  for (const [code, key, desc] of VETO_RULES) {
    if (checks[key] !== true) vetoes.push(`${code}:${desc}`);
  }

  const ev = candidate.evidence || {};
  const mentions = strictFiniteNumber(ev.pain_mentions) ?? 0;
  const platforms = strictFiniteNumber(ev.pain_platforms) ?? 0;
  const hasPaidBehavior = ev.verified_paid_behavior === true;
  const painGatePass = mentions >= cfg.painMinMentions && platforms >= cfg.painMinPlatforms;
  if (!painGatePass && !hasPaidBehavior) {
    vetoes.push(`V2:证据门槛未过（痛点提及 ${mentions}/${cfg.painMinMentions}、跨平台 ${platforms}/${cfg.painMinPlatforms}，且无已核实付费行为）`);
  }

  if (mode === 'seo') {
    const srcType = typeof ev.data_source_type === 'string' ? ev.data_source_type.trim().toLowerCase() : '';
    if (srcType !== 'real') {
      vetoes.push(`SEO_PROXY_ONLY:data_source_type=${JSON.stringify(ev.data_source_type ?? null)} 必须显式为 "real"，禁止凭免费 proxy 或未标注数据判通过`);
    }
    const seo = candidate.seo_metrics || {};
    if (seo.hits_serp_no_go_zone === true) {
      vetoes.push('SEO_SERP_NOGO:命中 4 类 SERP 禁区（视频/AI直答/官方工具/强品牌霸屏）');
    } else if (seo.hits_serp_no_go_zone !== false) {
      vetoes.push('SEO_SERP_UNVERIFIED:未完成 SERP 禁区核验（hits_serp_no_go_zone 必须显式为 false）');
    }
    const vol = strictFiniteNumber(seo.volume);
    const kd = strictFiniteNumber(seo.kd);
    const cpc = strictFiniteNumber(seo.cpc);
    if (vol === null || vol < cfg.seoMinVolume || vol > cfg.seoMaxVolume) {
      vetoes.push(`SEO_VOLUME:月搜 ${JSON.stringify(seo.volume ?? null)} 缺失或超出闭区间 [${cfg.seoMinVolume}, ${cfg.seoMaxVolume}]`);
    }
    if (kd === null || kd < cfg.seoMinKd || kd > cfg.seoMaxKd) {
      vetoes.push(`SEO_KD:KD ${JSON.stringify(seo.kd ?? null)} 缺失或超出闭区间 [${cfg.seoMinKd}, ${cfg.seoMaxKd}]`);
    }
    if (cpc === null || cpc < cfg.seoMinCpc) {
      vetoes.push(`SEO_CPC:CPC ${JSON.stringify(seo.cpc ?? null)} 缺失或低于商业意图线 >= $${cfg.seoMinCpc}`);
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
    const hasBuyerPool = ma.reachable_community_verified === true || ma.target_buyer_pool_verified === true;
    if (!hasBuyerPool) {
      vetoes.push('AGENT_NO_BUYER_POOL:未核实可直达的具体目标客户人群池（reachable_community_verified / target_buyer_pool_verified）');
    }
    if (ma.high_manual_replacement_value !== true) {
      vetoes.push('AGENT_LOW_VALUE:未核实“高替代人工成本或做错有实际损失”（high_manual_replacement_value）');
    }
  } else if (mode === 'social_direct') {
    const sd = candidate.social_checks || {};
    if (sd.reachable_community_verified !== true) {
      vetoes.push('SOCIAL_UNREACHABLE:未核实可合规触达的垂直社区或目标人群池');
    }
    if (sd.manual_cost_or_sop_verified !== true) {
      vetoes.push('SOCIAL_NO_PAIN_ANCHOR:未核实现存重复人工成本/替代代价锚点（manual_cost_or_sop_verified）');
    }
  }

  const s = candidate.scores || {};
  let total = 0;
  const breakdown = {};
  for (const [k, w] of Object.entries(WEIGHTS)) {
    const v = strictFiniteNumber(s[k]);
    if (v === null || v < 0 || v > 10) {
      throw new Error(`Invalid score ${k}=${JSON.stringify(s[k] ?? null)} for ${id} (expected finite 0..10)`);
    }
    breakdown[k] = v;
    total += v * w;
  }
  total = Number(total.toFixed(1));

  const eligible = vetoes.length === 0 && total >= cfg.minPassScore;
  return {
    id,
    name: candidate.name || id,
    acquisition_mode: mode,
    ...(productClass ? { product_class: productClass } : {}),
    ...(pmfWhyMe ? { pmf_why_me: pmfWhyMe } : {}),
    score: total,
    score_breakdown: breakdown,
    eligible,
    vetoes,
    warnings,
    status: eligible ? 'ELIGIBLE' : 'REJECTED',
  };
}

function compareEligible(a, b) {
  if (b.score !== a.score) return b.score - a.score;
  if (b.score_breakdown.pay_intent !== a.score_breakdown.pay_intent) {
    return b.score_breakdown.pay_intent - a.score_breakdown.pay_intent;
  }
  if (b.score_breakdown.distribution !== a.score_breakdown.distribution) {
    return b.score_breakdown.distribution - a.score_breakdown.distribution;
  }
  return b.score_breakdown.personal_edge - a.score_breakdown.personal_edge;
}

export function scoreOpportunityPool(input, cfgInput = {}) {
  const cfg = { ...DEFAULT_CONFIG, ...cfgInput };
  validateConfig(cfg);
  const list = Array.isArray(input) ? input : input?.candidates;
  if (!Array.isArray(list) || list.length === 0) {
    throw new Error('candidates array must be non-empty');
  }
  if (list.length > 10) {
    throw new Error(`Pool limit exceeded: got ${list.length} candidates, max allowed is 10`);
  }

  let lockOverrideMeta = null;
  if (cfg.stateYamlText) {
    const lock = checkActiveLock(cfg.stateYamlText, { now: cfg.now || new Date(), lockDays: cfg.lockDays });
    if (lock.locked && !cfg.forceOverride) {
      return {
        formula: '3*pay_intent + 3*distribution + 2*personal_edge + 1*delivery_ease + 1*compounding',
        min_pass_score: cfg.minPassScore,
        active_id: null,
        locked_active_id: lock.active_id,
        lock_type: lock.lock_type,
        remaining_lock_days: lock.remaining_days,
        action: 'LOCKED_ACTIVE_PROJECT',
        reason: lock.reason,
        ranked: [],
      };
    }
    if (lock.locked && cfg.forceOverride) {
      lockOverrideMeta = {
        lock_overridden: true,
        overridden_active_id: lock.active_id,
        overridden_reason: lock.reason,
      };
    }
  }

  const seenIds = new Set();
  for (const c of list) {
    if (!c || typeof c.id !== 'string' || !c.id.trim()) {
      throw new Error('Each candidate must have a non-empty string id');
    }
    const cid = c.id.trim();
    if (seenIds.has(cid)) {
      throw new Error(`Duplicate candidate id detected: ${cid}`);
    }
    seenIds.add(cid);
  }

  const evaluated = list.map((c) => evaluateCandidate(c, cfg));
  evaluated.sort((a, b) => {
    if (a.eligible !== b.eligible) return a.eligible ? -1 : 1;
    if (a.eligible) return compareEligible(a, b);
    return b.score - a.score;
  });

  const eligibleList = evaluated.filter((e) => e.eligible);
  let winner = null;
  let tiedIds = [];

  if (eligibleList.length === 1) {
    winner = eligibleList[0];
  } else if (eligibleList.length > 1) {
    const topItem = eligibleList[0];
    const tied = eligibleList.filter((item) => compareEligible(topItem, item) === 0);
    if (tied.length > 1) {
      tiedIds = tied.map((t) => t.id);
    } else {
      winner = topItem;
    }
  }

  for (const item of evaluated) {
    if (tiedIds.length > 1 && tiedIds.includes(item.id)) item.status = 'TIE_CANDIDATE';
    else if (winner && item === winner) item.status = 'ACTIVE';
    else if (item.eligible) item.status = 'WATCH';
    else item.status = 'REJECTED';
  }

  const action = tiedIds.length > 1
    ? 'TIE_NEEDS_HUMAN'
    : (winner ? 'PROCEED_TO_SHIP' : 'RETURN_TO_COLLECTION');

  return {
    formula: '3*pay_intent + 3*distribution + 2*personal_edge + 1*delivery_ease + 1*compounding',
    tie_breaker: 'score -> pay_intent -> distribution -> personal_edge',
    min_pass_score: cfg.minPassScore,
    active_id: winner ? winner.id : null,
    tied_ids: tiedIds,
    action,
    ...(lockOverrideMeta || {}),
    ranked: evaluated,
  };
}

function parseStrictNum(raw, flag) {
  const n = strictFiniteNumber(raw);
  if (n === null) throw new Error(`Invalid numeric value for ${flag}: ${raw}`);
  return n;
}

function parseCliArgs(argv) {
  const opts = {
    inPath: '',
    statePath: '',
    today: null,
    human: false,
    forceOverride: false,
    strictExit: false,
    help: false,
    cfg: {},
  };
  const take = (i, flag) => {
    if (i + 1 >= argv.length) throw new Error(`${flag} requires a value`);
    return argv[i + 1];
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') opts.help = true;
    else if (arg === '--human') opts.human = true;
    else if (arg === '--force-override') opts.forceOverride = true;
    else if (arg === '--strict-exit') opts.strictExit = true;
    else if (arg === '--in') opts.inPath = take(i++, arg);
    else if (arg === '--state') opts.statePath = take(i++, arg);
    else if (arg === '--today') opts.today = take(i++, arg);
    else if (arg === '--min-volume') opts.cfg.seoMinVolume = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--max-volume') opts.cfg.seoMaxVolume = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--min-kd') opts.cfg.seoMinKd = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--max-kd') opts.cfg.seoMaxKd = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--min-cpc') opts.cfg.seoMinCpc = parseStrictNum(take(i++, arg), arg);
    else if (arg === '--min-score') opts.cfg.minPassScore = parseStrictNum(take(i++, arg), arg);
    else throw new Error(`Unknown option: ${arg}`);
  }
  return opts;
}

function printUsage() {
  console.log(
    'Usage: node score_opportunity.mjs --in <candidates.json> [--state <0to1/state.yaml>] [--today YYYY-MM-DD] ' +
    '[--min-volume 100] [--max-volume 5000] [--min-kd 0] [--max-kd 14] [--min-cpc 1.0] [--min-score 60] ' +
    '[--force-override] [--strict-exit] [--human]\n' +
    'Notes: --state file must exist when passed (omit --state only for brand-new directories); --force-override requires explicit owner approval and leaves trace fields in output.'
  );
}

function main() {
  try {
    const opts = parseCliArgs(process.argv.slice(2));
    if (opts.help) {
      printUsage();
      process.exit(0);
    }
    if (!opts.inPath) throw new Error('--in <candidates.json> is required');
    const cfg = { ...opts.cfg, forceOverride: opts.forceOverride };
    if (opts.today !== null) {
      const dt = parseIsoDateStrict(opts.today);
      if (!dt) throw new Error(`Invalid --today date (expected YYYY-MM-DD): ${opts.today}`);
      cfg.now = dt;
    }
    if (opts.statePath) {
      const absState = resolve(opts.statePath);
      if (!existsSync(absState)) {
        throw new Error(`--state file not found: ${opts.statePath} (omit --state for brand-new project init)`);
      }
      cfg.stateYamlText = readFileSync(absState, 'utf8');
    }
    const data = JSON.parse(readFileSync(resolve(opts.inPath), 'utf8'));
    const res = scoreOpportunityPool(data, cfg);
    if (opts.human) {
      if (res.action === 'LOCKED_ACTIVE_PROJECT') {
        console.log(`决策动作：LOCKED_ACTIVE_PROJECT [${res.lock_type}]｜当前锁定标的：${res.locked_active_id}`);
        console.log(`原因：${res.reason}`);
      } else {
        if (res.lock_overridden) {
          console.log(`注意：已人工覆写锁定状态（原锁定标的：${res.overridden_active_id}）`);
        }
        console.log(`决策动作：${res.action}｜唯一推进项：${res.active_id || (res.tied_ids?.length ? `平局待裁决(${res.tied_ids.join(', ')})` : '无（全部否决，回到采集）')}`);
        console.log(`透明公式：${res.formula}（及格线 >= ${res.min_pass_score}）`);
        for (const r of res.ranked) {
          const clsTag = r.product_class ? `, class=${r.product_class}` : '';
          console.log(`- [${r.status}] ${r.id} (${r.name}, mode=${r.acquisition_mode}${clsTag}) => ${r.score} 分`);
          for (const v of r.vetoes) console.log(`    否决：${v}`);
          for (const w of r.warnings) console.log(`    提示：${w}`);
        }
      }
    } else {
      console.log(JSON.stringify(res, null, 2));
    }
    if (opts.strictExit && res.action !== 'PROCEED_TO_SHIP') {
      process.exit(3);
    }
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
