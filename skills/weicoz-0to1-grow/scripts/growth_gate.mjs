#!/usr/bin/env node
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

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

function parseSimpleYaml(text) {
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

function parseIsoDateStrict(value) {
  if (typeof value !== 'string') return null;
  const s = value.trim();
  if (!ISO_DATE_RE.test(s)) return null;
  const [y, m, d] = s.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return dt;
}

function parseOptionalRatio(val, name) {
  if (val === null || val === undefined || val === '') return null;
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0 || n > 1) {
    throw new Error(`Invalid ratio ${name}=${val} (expected [0, 1])`);
  }
  return n;
}

function parseOptionalNonNeg(val, name) {
  if (val === null || val === undefined || val === '') return null;
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) {
    throw new Error(`Invalid numeric parameter ${name}=${val} (expected >= 0)`);
  }
  return n;
}

export function evaluateGrowthGate({ dir = process.cwd(), metrics = {} } = {}) {
  const root = resolve(dir);
  const statePath = join(root, '0to1', 'state.yaml');
  if (!existsSync(statePath)) {
    return {
      eligible: false,
      action: 'BLOCK_RETURN_TO_SHIP',
      next_skill: 'weicoz-0to1-scout',
      state_file: null,
      blockers: ['缺少 0to1/state.yaml，尚未完成选品与首单验证，严禁提前进入放量阶段'],
      risk_flags: [],
      recommended_tracks: [],
    };
  }

  const state = parseSimpleYaml(readFileSync(statePath, 'utf8'));
  const blockers = [];

  if (state.stage === 'N5_ARCHIVED') {
    blockers.push('当前状态为 N5_ARCHIVED（已止损归档），须回 weicoz-0to1-scout 启动新标的');
  }
  const activeId = typeof state.active_id === 'string' && state.active_id.trim() && state.active_id.trim().toLowerCase() !== 'null'
    ? state.active_id.trim()
    : null;
  if (!activeId) blockers.push('active_id 为空，无锁定推进标的');

  const validLaunch = parseIsoDateStrict(state.launched_at);
  if (!validLaunch) blockers.push(`launched_at=${JSON.stringify(state.launched_at ?? null)} 无效或未上线`);

  const orders = typeof state.stranger_paid_orders === 'number' && Number.isInteger(state.stranger_paid_orders) && state.stranger_paid_orders >= 0
    ? state.stranger_paid_orders
    : null;
  const conv = typeof state.visitor_conversion_rate === 'number' && Number.isFinite(state.visitor_conversion_rate) && state.visitor_conversion_rate >= 0 && state.visitor_conversion_rate <= 1
    ? state.visitor_conversion_rate
    : null;
  const refund = typeof state.refund_rate === 'number' && Number.isFinite(state.refund_rate) && state.refund_rate >= 0 && state.refund_rate <= 1
    ? state.refund_rate
    : null;

  if (orders === null || orders < 10) blockers.push(`陌生人实付订单 ${orders ?? '缺失'} < 10（未达放量线）`);
  if (conv === null || conv < 0.01) blockers.push(`整站访客转化率 ${conv === null ? '缺失' : `${(conv * 100).toFixed(2)}%`} < 1.00%`);
  if (refund === null || refund > 0.10) blockers.push(`退款率 ${refund === null ? '缺失' : `${(refund * 100).toFixed(1)}%`} 缺失或 > 10.0%`);

  if (blockers.length > 0) {
    return {
      eligible: false,
      action: 'BLOCK_RETURN_TO_SHIP',
      next_skill: state.stage === 'N5_ARCHIVED' || !activeId ? 'weicoz-0to1-scout' : 'weicoz-0to1-ship',
      state_file: statePath,
      blockers,
      risk_flags: [],
      recommended_tracks: [],
    };
  }

  const topChannelShare = parseOptionalRatio(metrics.top_channel_share, 'top_channel_share');
  const topKeywordShare = parseOptionalRatio(metrics.top_keyword_share, 'top_keyword_share');
  const monthlyChurn = parseOptionalRatio(metrics.monthly_churn, 'monthly_churn');
  const weeklyMaintHours = parseOptionalNonNeg(metrics.weekly_maint_hours, 'weekly_maint_hours');
  const localesPlanned = parseOptionalNonNeg(metrics.locales_planned, 'locales_planned');
  const machineTranslated = metrics.machine_translated === true;

  const riskFlags = [];
  const tracks = [];

  if (monthlyChurn !== null && monthlyChurn > 0.25) {
    riskFlags.push({
      code: 'CHURN_CRITICAL',
      severity: '高',
      message: `月流失率 ${(monthlyChurn * 100).toFixed(1)}% > 25%，暂停大规模拉新，先做触发源测试与 Cancel Flow 止漏`,
      delegate: 'churn-prevention',
    });
    tracks.push('P0 止漏：先跑触发源复检并委派 churn-prevention 上线暂停 1 个月 + 开放退订原因 + Dunning');
  }

  if ((topChannelShare !== null && topChannelShare > 0.70) || (topKeywordShare !== null && topKeywordShare > 0.70)) {
    riskFlags.push({
      code: 'TRAFFIC_CONCENTRATION_HIGH',
      severity: '高',
      message: `单一渠道/关键词占比过高（渠道=${topChannelShare ?? '未填'}，关键词=${topKeywordShare ?? '未填'}，警戒线 > 0.70），须建立邮件/社区自有池与多引擎分散`,
      delegate: 'community-marketing',
    });
    tracks.push('P1 去单点：在核心结果页加邮件订阅与社区入口，同步补 Bing/IndexNow 与多词簇分散');
  }

  if (machineTranslated || (localesPlanned !== null && localesPlanned > 2)) {
    riskFlags.push({
      code: 'MULTILANG_SPAM_RISK',
      severity: '高',
      message: `多语种扩张触发机翻/超量红线（planned=${localesPlanned ?? '未填'}，machine_translated=${machineTranslated}），收敛为 1 语种 Top 5 页母语级重写试点`,
      delegate: 'seo-audit',
    });
    tracks.push('P1 纠偏：停止批量机翻，仅挑 1 个低 KD 语种做 Top 5 转化页重写 + 双向 hreflang 试点 30 天');
  }

  const matrixReady = riskFlags.length === 0 && (weeklyMaintHours === null || weeklyMaintHours <= 2);
  if (weeklyMaintHours !== null && weeklyMaintHours > 2) {
    riskFlags.push({
      code: 'MATRIX_NOT_READY',
      severity: '中',
      message: `当前主力站每周运维 ${weeklyMaintHours} 小时 > 2 小时，先自动化减负，暂缓启动产品 #2`,
      delegate: 'technical-seo-checker',
    });
  }

  if (monthlyChurn === null || monthlyChurn <= 0.25) {
    tracks.push('按 20%–30% 精力上限推进 SEO/GEO：委派 competitors / geo-content-optimizer / directory-submissions / backlink-analyzer');
    tracks.push('用 paywalls / cro / ab-testing 做年付锚点与转化实验，每次改价复跑 unit_economics.mjs');
  }

  return {
    eligible: true,
    action: riskFlags.some((r) => r.code === 'CHURN_CRITICAL') ? 'STABILIZE_RETENTION_FIRST' : 'PROCEED_GROWTH_SCALE',
    next_skill: 'weicoz-0to1-grow',
    state_file: statePath,
    active_id: activeId,
    n4_snapshot: {
      stranger_paid_orders: orders,
      visitor_conversion_rate: conv,
      refund_rate: refund,
    },
    matrix_expansion_ready: matrixReady,
    blockers: [],
    risk_flags: riskFlags,
    recommended_tracks: tracks,
  };
}

function parseCliArgs(argv) {
  const opts = {
    dir: process.cwd(),
    metricsPath: '',
    metrics: {},
    human: false,
    strictExit: false,
    help: false,
  };
  const take = (i, flag) => {
    if (i + 1 >= argv.length) throw new Error(`${flag} requires a value`);
    return argv[i + 1];
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') opts.help = true;
    else if (arg === '--human') opts.human = true;
    else if (arg === '--strict-exit') opts.strictExit = true;
    else if (arg === '--machine-translated') opts.metrics.machine_translated = true;
    else if (arg === '--dir') opts.dir = take(i++, arg);
    else if (arg === '--metrics') opts.metricsPath = take(i++, arg);
    else if (arg === '--top-channel-share') opts.metrics.top_channel_share = take(i++, arg);
    else if (arg === '--top-keyword-share') opts.metrics.top_keyword_share = take(i++, arg);
    else if (arg === '--monthly-churn') opts.metrics.monthly_churn = take(i++, arg);
    else if (arg === '--weekly-maint-hours') opts.metrics.weekly_maint_hours = take(i++, arg);
    else if (arg === '--locales-planned') opts.metrics.locales_planned = take(i++, arg);
    else throw new Error(`Unknown option: ${arg}`);
  }
  return opts;
}

function printUsage() {
  console.log(
    'Usage: node growth_gate.mjs [--dir <project-dir>] [--metrics <growth-metrics.json>] ' +
    '[--top-channel-share 0..1] [--top-keyword-share 0..1] [--monthly-churn 0..1] ' +
    '[--weekly-maint-hours <n>] [--locales-planned <n>] [--machine-translated] [--strict-exit] [--human]'
  );
}

function main() {
  try {
    const opts = parseCliArgs(process.argv.slice(2));
    if (opts.help) {
      printUsage();
      process.exit(0);
    }
    if (!existsSync(resolve(opts.dir))) {
      throw new Error(`directory not found: ${opts.dir}`);
    }
    let fileMetrics = {};
    if (opts.metricsPath) {
      fileMetrics = JSON.parse(readFileSync(resolve(opts.metricsPath), 'utf8'));
    }
    const res = evaluateGrowthGate({
      dir: opts.dir,
      metrics: { ...fileMetrics, ...opts.metrics },
    });
    if (opts.human) {
      console.log(`准入判定：${res.eligible ? '通过（N4 放量已解锁）' : '阻断（未达 N4 放量线）'}｜动作：${res.action}`);
      console.log(`主执行 Skill：${res.next_skill}`);
      for (const b of res.blockers) console.log(`阻断：${b}`);
      for (const f of res.risk_flags) console.log(`红灯 [${f.code}/${f.severity}]：${f.message}（委派：${f.delegate}）`);
      for (const t of res.recommended_tracks) console.log(`建议：${t}`);
      if (res.eligible) {
        console.log(`矩阵复制（产品 #2）就绪：${res.matrix_expansion_ready ? '是' : '否（先解除红灯或降运维耗时）'}`);
      }
    } else {
      console.log(JSON.stringify(res, null, 2));
    }
    if (opts.strictExit && !res.eligible) {
      process.exit(3);
    }
  } catch (err) {
    console.error(`ERROR: ${err.message}`);
    printUsage();
    process.exit(2);
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
