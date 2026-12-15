#!/usr/bin/env node
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const KNOWN_STAGES = new Set([
  'N0_NO_IDEA',
  'N1_POOL_OPEN',
  'N2_LOCKED_UNSHIPPED',
  'N3_LIVE_14D_DIAG',
  'N4_GROWTH_SCALE',
  'N4_DEGRADED',
  'N5_ARCHIVED',
]);

export function stripInlineComment(rawVal) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < rawVal.length; i++) {
    const ch = rawVal[i];
    if (ch === "'" && !inDouble) {
      inSingle = !inSingle;
    } else if (ch === '"' && !inSingle && rawVal[i - 1] !== '\\') {
      inDouble = !inDouble;
    } else if (ch === '#' && !inSingle && !inDouble) {
      if (i === 0 || /\s/.test(rawVal[i - 1])) {
        return rawVal.slice(0, i).trim();
      }
    }
  }
  return rawVal.trim();
}

export function parseSimpleYaml(text) {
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

export function parseIsoDateStrict(value) {
  if (typeof value !== 'string') return null;
  const s = value.trim();
  if (!ISO_DATE_RE.test(s)) return null;
  const [y, m, d] = s.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) {
    return null;
  }
  return dt;
}

function utcDayStart(dt) {
  return Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth(), dt.getUTCDate());
}

export function parsePastOrTodayDate(value, nowDate, fieldName, warnings) {
  if (value === null || value === undefined) return null;
  const parsed = parseIsoDateStrict(value);
  if (!parsed) {
    warnings.push(`${fieldName}=${JSON.stringify(value)} 不是合法 YYYY-MM-DD 日期，已按未设置处理`);
    return null;
  }
  if (parsed.getTime() > utcDayStart(nowDate)) {
    warnings.push(`${fieldName}=${value.trim()} 晚于今日（未来日期），已按无效处理`);
    return null;
  }
  return value.trim();
}

export function daysSince(isoDate, nowDate = new Date()) {
  const parsed = parseIsoDateStrict(isoDate);
  if (!parsed) return null;
  const diffMs = utcDayStart(nowDate) - parsed.getTime();
  if (diffMs < 0) return null;
  return Math.floor(diffMs / 86400000);
}

export function loadRegistry(registryPath = process.env.WEICOZ_0TO1_REGISTRY || '') {
  if (!registryPath || !existsSync(registryPath)) return [];
  const raw = readFileSync(registryPath, 'utf8').trim();
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return raw.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith('#'));
  }
}

export function parseActiveId(val, warnings = []) {
  if (val === null || val === undefined) return null;
  if (typeof val === 'number' && Number.isFinite(val)) return String(val);
  if (typeof val !== 'string') {
    warnings.push(`active_id 类型非法（${typeof val}），已按未锁定处理`);
    return null;
  }
  const s = val.trim();
  if (!s || s.toLowerCase() === 'null' || s === '~') return null;
  return s;
}

function parseNonNegInt(val, name, warnings) {
  if (val === null || val === undefined) return null;
  if (typeof val !== 'number' || !Number.isInteger(val) || val < 0) {
    warnings.push(`${name}=${JSON.stringify(val)} 须为非负整数`);
    return null;
  }
  return val;
}

function parseRatio(val, name, warnings) {
  if (val === null || val === undefined) return null;
  if (typeof val !== 'number' || !Number.isFinite(val) || val < 0 || val > 1) {
    warnings.push(`${name}=${JSON.stringify(val)} 须为 [0, 1] 小数（例如 0.015 表示 1.5%，勿填百分数）`);
    return null;
  }
  return val;
}

function appendStageDriftWarning(state, derivedNode, warnings) {
  if (state.stage === null || state.stage === undefined) return;
  if (!KNOWN_STAGES.has(state.stage)) {
    warnings.push(`stage 字段值 "${state.stage}" 不在合法枚举内（N0_NO_IDEA..N5_ARCHIVED）`);
    return;
  }
  if (state.stage === 'N5_ARCHIVED' && derivedNode === 'N1_POOL_OPEN') return;
  if (state.stage !== derivedNode) {
    warnings.push(`stage 字段=${state.stage} 与真实指标推导=${derivedNode} 不一致，请由对应执行 Skill 同步更正`);
  }
}

export function detectStatus({ dir = process.cwd(), registryPath = process.env.WEICOZ_0TO1_REGISTRY || '', now = new Date() } = {}) {
  const root = resolve(dir);
  const statePath = join(root, '0to1', 'state.yaml');
  const wrongJsonPath = join(root, '.0to1', 'state.json');
  const poolPath = join(root, '0to1', 'opportunity-pool.md');
  const shipPath = join(root, '0to1', 'ship-card.md');
  const reg = loadRegistry(registryPath);

  if (!existsSync(statePath)) {
    const warnings = [];
    if (existsSync(wrongJsonPath)) {
      warnings.push('检测到非标准路径 .0to1/state.json，本套件唯一状态契约路径为 0to1/state.yaml，请迁移/重命名后再探测');
    }
    if (reg.length) {
      warnings.push(`全局索引检测到 ${reg.length} 个已有活跃项目（${reg.join(', ')}），开新坑前请先确认是否违反“验证串行”纪律`);
    }
    if (existsSync(poolPath)) {
      warnings.push('建议运行 weicoz-0to1-scout 补齐 0to1/state.yaml 并完成舍九取一');
      return {
        node: 'N1_POOL_OPEN',
        state_file: null,
        evidence: '检测到 0to1/opportunity-pool.md，但缺少 0to1/state.yaml，尚未锁定唯一推进项',
        next_skill: 'weicoz-0to1-scout',
        warnings,
        registry_active: reg,
      };
    }
    return {
      node: 'N0_NO_IDEA',
      state_file: null,
      evidence: '当前目录未检测到 0to1/state.yaml 与 0to1/opportunity-pool.md',
      next_skill: 'weicoz-0to1-scout',
      warnings,
      registry_active: reg,
    };
  }

  const state = parseSimpleYaml(readFileSync(statePath, 'utf8'));
  const warnings = [];
  const activeId = parseActiveId(state.active_id, warnings);
  const launchedAt = parsePastOrTodayDate(state.launched_at, now, 'launched_at', warnings);
  const lockedAt = parsePastOrTodayDate(state.locked_at, now, 'locked_at', warnings);
  const graduatedAt = parsePastOrTodayDate(state.graduated_at, now, 'graduated_at', warnings);

  const paidOrders = parseNonNegInt(state.stranger_paid_orders, 'stranger_paid_orders', warnings);
  const convRate = parseRatio(state.visitor_conversion_rate, 'visitor_conversion_rate', warnings);
  const refundRate = parseRatio(state.refund_rate, 'refund_rate', warnings);
  const adjustments = parseNonNegInt(state.paywall_adjustments_used, 'paywall_adjustments_used', warnings) ?? 0;
  const daysLive = launchedAt ? daysSince(launchedAt, now) : null;
  const daysLocked = lockedAt ? daysSince(lockedAt, now) : null;

  // N5_ARCHIVED only takes effect when active_id / locked_at / launched_at are all cleared!
  if (state.stage === 'N5_ARCHIVED' && activeId === null && launchedAt === null && lockedAt === null) {
    return {
      node: 'N1_POOL_OPEN',
      archived_previous: true,
      state_file: statePath,
      state,
      evidence: `上一标的（${state.last_archived_id || '未标注'}）已按止损协议归档并清空字段，可回到候选池启动下一轮筛选`,
      next_skill: 'weicoz-0to1-scout',
      warnings,
      registry_active: reg,
    };
  }

  const hasAllN4Metrics = activeId !== null && launchedAt !== null &&
    paidOrders !== null && convRate !== null && refundRate !== null;
  const meetsN4 = hasAllN4Metrics && paidOrders >= 10 && convRate >= 0.01 && refundRate <= 0.10;

  if (meetsN4) {
    const node = 'N4_GROWTH_SCALE';
    appendStageDriftWarning(state, node, warnings);
    if (!graduatedAt) {
      warnings.push('建议在 0to1/state.yaml 补充 graduated_at（首次达标日期 YYYY-MM-DD），防止后续指标短暂波动误触发 Day 30 归档');
    }
    return {
      node,
      state_file: statePath,
      state,
      days_live: daysLive,
      evidence: `已达放量线：陌生人实付 ${paidOrders} 笔，访客转化率 ${(convRate * 100).toFixed(2)}%，退款率 ${(refundRate * 100).toFixed(1)}%`,
      next_skill: 'weicoz-0to1-grow',
      delegated_skills: ['seo-audit', 'geo-content-optimizer', 'churn-prevention'],
      warnings,
      registry_active: reg,
    };
  }

  // Already-graduated product whose metrics dipped -> N4_DEGRADED (NEVER misroute to Day 30 stop-loss!)
  if (activeId !== null && launchedAt !== null && graduatedAt !== null) {
    const node = 'N4_DEGRADED';
    warnings.push(`已毕业产品（graduated_at=${graduatedAt}）当前指标回落，禁止走 Day 30 归档止损，请立即由 weicoz-0to1-grow 执行退订/退款/流量止血`);
    appendStageDriftWarning(state, node, warnings);
    return {
      node,
      state_file: statePath,
      state,
      days_live: daysLive,
      evidence: `已毕业产品指标回落（上线第 ${daysLive ?? '?'} 天，实付 ${paidOrders ?? '缺失'} 笔，转化 ${convRate === null ? '缺失' : `${(convRate * 100).toFixed(2)}%`}，退款 ${refundRate === null ? '缺失' : `${(refundRate * 100).toFixed(1)}%`}）`,
      next_skill: 'weicoz-0to1-grow',
      delegated_skills: ['churn-prevention', 'technical-seo-checker'],
      warnings,
      registry_active: reg,
    };
  }

  if (launchedAt) {
    const node = 'N3_LIVE_14D_DIAG';
    if (!activeId) {
      warnings.push('已填写 launched_at 但 active_id 为空，请补齐 active_id 保持契约完整');
    }
    if (paidOrders !== null && paidOrders >= 10 && (convRate === null || refundRate === null)) {
      warnings.push('stranger_paid_orders 已达 10 笔，但缺少合法 visitor_conversion_rate 或 refund_rate，暂留 N3 补齐后再升级 N4');
    }
    if (daysLive !== null && daysLive >= 30) {
      warnings.push(`已上线 ${daysLive} 天（达到 Day 30 硬判决线），须立即按 weicoz-0to1-ship 执行留/弃结算`);
    } else if (daysLive !== null && daysLive >= 14) {
      warnings.push(`已上线 ${daysLive} 天（已过 Day 14 诊断线，已调付费墙 ${adjustments}/2 轮），后半程仅验证明确假设`);
    }
    if (adjustments > 2) {
      warnings.push(`paywall_adjustments_used=${adjustments} 超出 2 轮上限，禁止继续微调付费墙`);
    }
    appendStageDriftWarning(state, node, warnings);
    return {
      node,
      state_file: statePath,
      state,
      days_live: daysLive,
      has_ship_card: existsSync(shipPath),
      evidence: `已上线于 ${launchedAt}（第 ${daysLive ?? '?'} 天），陌生人实付 ${paidOrders ?? 0} 笔`,
      next_skill: 'weicoz-0to1-ship',
      warnings,
      registry_active: reg,
    };
  }

  if (activeId) {
    const node = 'N2_LOCKED_UNSHIPPED';
    const remainingLockDays = daysLocked !== null ? Math.max(0, 30 - daysLocked) : null;
    if (lockedAt) {
      if (daysLocked >= 30) {
        warnings.push(`已锁定 ${daysLocked} 天仍未上线（超 30 天锁定期），须先归档快照至 0to1/archive/ 并重置为 N5_ARCHIVED 止损后再回 weicoz-0to1-scout，禁止无快照覆盖`);
      } else {
        warnings.push(`单标的 30 天锁定期：已锁定 ${daysLocked} 天（剩余 ${remainingLockDays} 天），未完成首单上线或止损前暂停开新选品`);
      }
    } else {
      warnings.push('未填写合法 locked_at（YYYY-MM-DD），建议由 weicoz-0to1-scout 补齐锁定日期以启用 30 天锁死计时');
    }
    appendStageDriftWarning(state, node, warnings);
    return {
      node,
      state_file: statePath,
      state,
      days_locked: daysLocked,
      remaining_lock_days: remainingLockDays,
      has_ship_card: existsSync(shipPath),
      evidence: `已锁定唯一推进项 active_id=${activeId}（模式：${state.acquisition_mode || '未标注'}），尚未上线`,
      next_skill: 'weicoz-0to1-ship',
      warnings,
      registry_active: reg,
    };
  }

  if (existsSync(poolPath) || state.stage === 'N1_POOL_OPEN') {
    const node = 'N1_POOL_OPEN';
    appendStageDriftWarning(state, node, warnings);
    return {
      node,
      state_file: statePath,
      state,
      evidence: '存在 0to1/state.yaml 或机会池文件，但 active_id 为空，尚未锁定唯一推进项',
      next_skill: 'weicoz-0to1-scout',
      warnings,
      registry_active: reg,
    };
  }

  const node = 'N0_NO_IDEA';
  appendStageDriftWarning(state, node, warnings);
  return {
    node,
    state_file: statePath,
    state,
    evidence: '存在 0to1/state.yaml 但无机会池文件且 active_id 为空，处于未起步状态',
    next_skill: 'weicoz-0to1-scout',
    warnings,
    registry_active: reg,
  };
}

function parseCliArgs(argv) {
  const opts = { dir: process.cwd(), jsonMode: false, today: null, help: false };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--help' || arg === '-h') {
      opts.help = true;
    } else if (arg === '--json') {
      opts.jsonMode = true;
    } else if (arg === '--dir') {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('--dir requires a directory path');
      opts.dir = argv[++i];
    } else if (arg === '--today') {
      if (i + 1 >= argv.length || argv[i + 1].startsWith('--')) throw new Error('--today requires YYYY-MM-DD');
      opts.today = argv[++i];
    } else {
      throw new Error(`Unknown option: ${arg}`);
    }
  }
  return opts;
}

function printUsage() {
  console.log('Usage: node status.mjs [--dir <project-dir>] [--today YYYY-MM-DD] [--json]');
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
      const parsed = parseIsoDateStrict(opts.today);
      if (!parsed) throw new Error(`invalid --today date (expected YYYY-MM-DD): ${opts.today}`);
      now = parsed;
    }
    const res = detectStatus({ dir: opts.dir, now });
    if (opts.jsonMode) {
      console.log(JSON.stringify(res, null, 2));
    } else {
      console.log(`节点：${res.node}`);
      console.log(`依据：${res.evidence}`);
      console.log(`下一步：${res.next_skill}`);
      if (res.registry_active?.length) {
        console.log(`全局活跃项目：${res.registry_active.join(' | ')}`);
      }
      for (const w of res.warnings || []) console.log(`提醒：${w}`);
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
