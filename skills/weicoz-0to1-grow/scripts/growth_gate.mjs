#!/usr/bin/env node
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const ALLOWED_METRIC_KEYS = new Set([
  'top_channel_share',
  'top_keyword_share',
  'monthly_churn',
  'weekly_maint_hours',
  'locales_planned',
  'machine_translated',
]);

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

function utcDayStart(dt) {
  return Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth(), dt.getUTCDate());
}

function parsePastOrToday(val, nowUtc) {
  const dt = parseIsoDateStrict(val);
  if (!dt) return null;
  if (dt.getTime() > nowUtc) return null;
  return dt;
}

function normalizeActiveId(val) {
  if (val === null || val === undefined) return null;
  if (typeof val === 'number' && Number.isFinite(val)) return String(val);
  if (typeof val !== 'string') return null;
  const s = val.trim();
  if (!s || s.toLowerCase() === 'null' || s === '~') return null;
  return s;
}

function parseOptionalRatio(val, name) {
  if (val === null || val === undefined || val === '') return null;
  if (typeof val === 'boolean') throw new Error(`Invalid ratio ${name}=${val} (expected number in [0, 1])`);
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0 || n > 1) {
    throw new Error(`Invalid ratio ${name}=${val} (expected [0, 1])`);
  }
  return n;
}

function parseOptionalNonNeg(val, name, { integer = false } = {}) {
  if (val === null || val === undefined || val === '') return null;
  if (typeof val === 'boolean') throw new Error(`Invalid numeric parameter ${name}=${val}`);
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) {
    throw new Error(`Invalid numeric parameter ${name}=${val} (expected >= 0)`);
  }
  if (integer && !Number.isInteger(n)) {
    throw new Error(`Invalid integer parameter ${name}=${val} (expected non-negative integer)`);
  }
  return n;
}

function validateAndNormalizeMetrics(metrics) {
  if (metrics === null || metrics === undefined) return {};
  if (typeof metrics !== 'object' || Array.isArray(metrics)) {
    throw new Error('metrics must be a plain JSON object');
  }
  for (const key of Object.keys(metrics)) {
    if (!ALLOWED_METRIC_KEYS.has(key)) {
      throw new Error(`Unknown metric key: "${key}" (allowed: ${Array.from(ALLOWED_METRIC_KEYS).join(', ')})`);
    }
  }
  if (metrics.machine_translated !== undefined && typeof metrics.machine_translated !== 'boolean') {
    throw new Error(`Invalid boolean parameter machine_translated=${JSON.stringify(metrics.machine_translated)} (expected true | false)`);
  }
  return {
    topChannelShare: parseOptionalRatio(metrics.top_channel_share, 'top_channel_share'),
    topKeywordShare: parseOptionalRatio(metrics.top_keyword_share, 'top_keyword_share'),
    monthlyChurn: parseOptionalRatio(metrics.monthly_churn, 'monthly_churn'),
    weeklyMaintHours: parseOptionalNonNeg(metrics.weekly_maint_hours, 'weekly_maint_hours'),
    localesPlanned: parseOptionalNonNeg(metrics.locales_planned, 'locales_planned', { integer: true }),
    machineTranslated: metrics.machine_translated === true,
  };
}

export function evaluateGrowthGate({ dir = process.cwd(), metrics = {}, now = new Date() } = {}) {
  // Always validate metrics BEFORE checking N4 gate so invalid CLI/JSON fails consistently across all stages
  const norm = validateAndNormalizeMetrics(metrics);

  const root = resolve(dir);
  const statePath = join(root, '0to1', 'state.yaml');
  const wrongJsonPath = join(root, '.0to1', 'state.json');
  const nowUtc = utcDayStart(now);
  const warnings = [];

  if (!existsSync(statePath)) {
    if (existsSync(wrongJsonPath)) {
      warnings.push('检测到非标准路径 .0to1/state.json，本套件唯一状态契约为 0to1/state.yaml，请迁移/重命名');
    }
    return {
      eligible: false,
      action: 'BLOCK_RETURN_TO_SCOUT',
      next_skill: 'weicoz-0to1-scout',
      state_file: null,
      blockers: ['缺少 0to1/state.yaml，尚未完成选品与首单验证，严禁提前进入放量阶段'],
      warnings,
      risk_flags: [],
      matrix_expansion_ready: false,
      recommended_tracks: [],
    };
  }

  const state = parseSimpleYaml(readFileSync(statePath, 'utf8'));
  const activeId = normalizeActiveId(state.active_id);
  const launchedDt = parsePastOrToday(state.launched_at, nowUtc);
  const lockedDt = parsePastOrToday(state.locked_at, nowUtc);
  const graduatedDt = parsePastOrToday(state.graduated_at, nowUtc);
  const isCleanArchived = state.stage === 'N5_ARCHIVED' && activeId === null && launchedDt === null && lockedDt === null;

  const orders = typeof state.stranger_paid_orders === 'number' && Number.isInteger(state.stranger_paid_orders) && state.stranger_paid_orders >= 0
    ? state.stranger_paid_orders
    : null;
  const conv = typeof state.visitor_conversion_rate === 'number' && Number.isFinite(state.visitor_conversion_rate) && state.visitor_conversion_rate >= 0 && state.visitor_conversion_rate <= 1
    ? state.visitor_conversion_rate
    : null;
  const refund = typeof state.refund_rate === 'number' && Number.isFinite(state.refund_rate) && state.refund_rate >= 0 && state.refund_rate <= 1
    ? state.refund_rate
    : null;

  const blockers = [];
  if (isCleanArchived) {
    blockers.push('当前状态为 N5_ARCHIVED（已止损归档），须回 weicoz-0to1-scout 启动新标的');
  }
  if (!activeId) blockers.push('active_id 为空，无锁定推进标的');
  if (!launchedDt) blockers.push(`launched_at=${JSON.stringify(state.launched_at ?? null)} 无效、未来日期或未上线`);

  const metricDeficits = [];
  if (orders === null || orders < 10) metricDeficits.push(`陌生人实付订单 ${orders ?? '缺失'} < 10`);
  if (conv === null || conv < 0.01) metricDeficits.push(`整站访客转化率 ${conv === null ? '缺失' : `${(conv * 100).toFixed(2)}%`} < 1.00%`);
  if (refund === null || refund > 0.10) metricDeficits.push(`退款率 ${refund === null ? '缺失' : `${(refund * 100).toFixed(1)}%`} 缺失或 > 10.0%`);

  const degradedN4 = activeId !== null && launchedDt !== null && graduatedDt !== null && metricDeficits.length > 0;

  if (!degradedN4) {
    blockers.push(...metricDeficits);
  }

  if (blockers.length > 0) {
    const nextSkill = isCleanArchived || !activeId ? 'weicoz-0to1-scout' : 'weicoz-0to1-ship';
    return {
      eligible: false,
      action: nextSkill === 'weicoz-0to1-scout' ? 'BLOCK_RETURN_TO_SCOUT' : 'BLOCK_RETURN_TO_SHIP',
      next_skill: nextSkill,
      state_file: statePath,
      blockers,
      warnings,
      risk_flags: [],
      matrix_expansion_ready: false,
      recommended_tracks: [],
    };
  }

  const expectedStage = degradedN4 ? 'N4_DEGRADED' : 'N4_GROWTH_SCALE';
  if (state.stage && state.stage !== expectedStage) {
    warnings.push(`stage 字段=${state.stage} 与当前指标推导=${expectedStage} 不一致，请同步更新 0to1/state.yaml`);
  }

  const riskFlags = [];
  const tracks = [];

  if (degradedN4) {
    riskFlags.push({
      code: 'N4_METRICS_DEGRADED',
      severity: '高',
      message: `已毕业产品（graduated_at=${state.graduated_at}）指标回落（${metricDeficits.join('；')}），禁止走 Day 30 归档止损，须立即暂停扩张并止血`,
      delegate: 'churn-prevention',
    });
    tracks.push('P0 止血：针对回落指标排查退款/拒付、流量质量或核心转化漏斗，禁止提前开产品 #2');
  }

  if (norm.monthlyChurn !== null && norm.monthlyChurn > 0.25) {
    riskFlags.push({
      code: 'CHURN_CRITICAL',
      severity: '高',
      message: `月流失率 ${(norm.monthlyChurn * 100).toFixed(1)}% > 25%，暂停大规模拉新，先做触发源测试与 Cancel Flow 止漏`,
      delegate: 'churn-prevention',
    });
    tracks.push('P0 止漏：先跑触发源复检并委派 churn-prevention 上线暂停 1 个月 + 开放退订原因 + Dunning');
  }

  if ((norm.topChannelShare !== null && norm.topChannelShare > 0.70) || (norm.topKeywordShare !== null && norm.topKeywordShare > 0.70)) {
    riskFlags.push({
      code: 'TRAFFIC_CONCENTRATION_HIGH',
      severity: '高',
      message: `单一渠道/关键词占比过高（渠道=${norm.topChannelShare ?? '未填'}，关键词=${norm.topKeywordShare ?? '未填'}，警戒线 > 0.70），须建立邮件/社区自有池与多引擎分散`,
      delegate: 'community-marketing',
    });
    tracks.push('P1 去单点：在核心结果页加邮件订阅与社区入口，同步补 Bing/IndexNow 与多词簇分散');
  }

  if (norm.machineTranslated || (norm.localesPlanned !== null && norm.localesPlanned > 1)) {
    riskFlags.push({
      code: 'MULTILANG_SPAM_RISK',
      severity: '高',
      message: `多语种扩张触发机翻/超量红线（planned=${norm.localesPlanned ?? '未填'}，machine_translated=${norm.machineTranslated}），收敛为 1 语种 Top 5 页母语级重写试点`,
      delegate: 'seo-audit',
    });
    tracks.push('P1 纠偏：停止批量机翻与多语并铺，仅挑 1 个低 KD 语种做 Top 5 转化页重写 + 双向 hreflang 试点 30 天');
  }

  if (norm.weeklyMaintHours !== null && norm.weeklyMaintHours >= 2) {
    riskFlags.push({
      code: 'MATRIX_NOT_READY',
      severity: '中',
      message: `当前主力站每周运维 ${norm.weeklyMaintHours} 小时（须 < 2 小时），先自动化减负再考虑启动产品 #2`,
      delegate: null,
    });
  }

  // Fail-closed matrix expansion check: requires explicit churn, channel share, and weekly maint < 2h with zero red flags
  const missingMatrixMetrics = [];
  if (norm.monthlyChurn === null) missingMatrixMetrics.push('monthly_churn');
  if (norm.topChannelShare === null) missingMatrixMetrics.push('top_channel_share');
  if (norm.weeklyMaintHours === null) missingMatrixMetrics.push('weekly_maint_hours');
  const matrixReady = riskFlags.length === 0 && missingMatrixMetrics.length === 0 && norm.weeklyMaintHours < 2;

  if (!degradedN4 && (norm.monthlyChurn === null || norm.monthlyChurn <= 0.25)) {
    tracks.push('按 20%–30% 精力上限推进 SEO/GEO：委派 competitors / geo-content-optimizer / directory-submissions / backlink-analyzer');
    tracks.push('用 paywalls / cro / ab-testing 做年付锚点与转化实验，每次改价复跑 unit_economics.mjs');
  }

  let action = 'PROCEED_GROWTH_SCALE';
  if (degradedN4) action = 'STABILIZE_DEGRADED_N4';
  else if (riskFlags.some((r) => r.code === 'CHURN_CRITICAL')) action = 'STABILIZE_RETENTION_FIRST';

  return {
    eligible: true,
    action,
    next_skill: 'weicoz-0to1-grow',
    state_file: statePath,
    active_id: activeId,
    n4_snapshot: {
      stranger_paid_orders: orders,
      visitor_conversion_rate: conv,
      refund_rate: refund,
      graduated_at: state.graduated_at ?? null,
    },
    matrix_expansion_ready: matrixReady,
    missing_matrix_metrics: missingMatrixMetrics,
    blockers: [],
    warnings,
    risk_flags: riskFlags,
    recommended_tracks: tracks,
  };
}

function parseCliArgs(argv) {
  const opts = {
    dir: process.cwd(),
    metricsPath: '',
    today: null,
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
    else if (arg === '--today') opts.today = take(i++, arg);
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
    'Usage: node growth_gate.mjs [--dir <project-dir>] [--metrics <growth-metrics.json>] [--today YYYY-MM-DD] ' +
    '[--top-channel-share 0..1] [--top-keyword-share 0..1] [--monthly-churn 0..1] ' +
    '[--weekly-maint-hours <n>] [--locales-planned <int>] [--machine-translated] [--strict-exit] [--human]\n' +
    'Notes: matrix_expansion_ready is fail-closed and requires explicit --monthly-churn, --top-channel-share, and --weekly-maint-hours (< 2).'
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
    let now = new Date();
    if (opts.today !== null) {
      const dt = parseIsoDateStrict(opts.today);
      if (!dt) throw new Error(`Invalid --today date (expected YYYY-MM-DD): ${opts.today}`);
      now = dt;
    }
    let fileMetrics = {};
    if (opts.metricsPath) {
      const parsed = JSON.parse(readFileSync(resolve(opts.metricsPath), 'utf8'));
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('--metrics JSON file must contain a plain object');
      }
      fileMetrics = parsed;
    }
    const res = evaluateGrowthGate({
      dir: opts.dir,
      metrics: { ...fileMetrics, ...opts.metrics },
      now,
    });
    if (opts.human) {
      console.log(`准入判定：${res.eligible ? '通过（N4 放量已解锁）' : '阻断（未达 N4 放量线）'}｜动作：${res.action}`);
      console.log(`主执行 Skill：${res.next_skill}`);
      for (const b of res.blockers) console.log(`阻断：${b}`);
      for (const w of res.warnings || []) console.log(`提醒：${w}`);
      for (const f of res.risk_flags) {
        const delNote = f.delegate ? `（委派：${f.delegate}）` : '';
        console.log(`红灯 [${f.code}/${f.severity}]：${f.message}${delNote}`);
      }
      for (const t of res.recommended_tracks) console.log(`建议：${t}`);
      if (res.eligible) {
        const missNote = res.missing_matrix_metrics.length
          ? `（缺少核验项：${res.missing_matrix_metrics.join(', ')}）`
          : '';
        console.log(`矩阵复制（产品 #2）就绪：${res.matrix_expansion_ready ? '是（请在新项目目录建独立 0to1/state.yaml）' : `否${missNote}`}`);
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
