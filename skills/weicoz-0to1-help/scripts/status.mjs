#!/usr/bin/env node
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export function parseSimpleYaml(text) {
  const out = {};
  for (const rawLine of String(text || '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const idx = line.indexOf(':');
    if (idx <= 0) continue;
    const key = line.slice(0, idx).trim();
    let val = line.slice(idx + 1).trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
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

export function loadRegistry(registryPath = process.env.WEICOZ_0TO1_REGISTRY || '') {
  if (!registryPath || !existsSync(registryPath)) return [];
  const raw = readFileSync(registryPath, 'utf8').trim();
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return raw.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith('#'));
  }
}

export function daysSince(isoDate, nowDate = new Date()) {
  if (!isoDate || typeof isoDate !== 'string') return null;
  const parsed = Date.parse(isoDate);
  if (!Number.isFinite(parsed)) return null;
  const diffMs = nowDate.getTime() - parsed;
  return Math.max(0, Math.floor(diffMs / 86400000));
}

export function detectStatus({ dir = process.cwd(), registryPath = process.env.WEICOZ_0TO1_REGISTRY || '', now = new Date() } = {}) {
  const root = resolve(dir);
  const statePath = join(root, '0to1', 'state.yaml');
  const poolPath = join(root, '0to1', 'opportunity-pool.md');
  const shipPath = join(root, '0to1', 'ship-card.md');

  if (!existsSync(statePath)) {
    if (existsSync(poolPath)) {
      return {
        node: 'N1_POOL_OPEN',
        state_file: null,
        evidence: '检测到 0to1/opportunity-pool.md，但缺少 0to1/state.yaml，尚未锁定唯一推进项',
        next_skill: 'weicoz-0to1-scout',
        warnings: ['建议运行 weicoz-0to1-scout 补齐 0to1/state.yaml 并完成舍九取一'],
        registry_active: loadRegistry(registryPath),
      };
    }
    const reg = loadRegistry(registryPath);
    return {
      node: 'N0_NO_IDEA',
      state_file: null,
      evidence: '当前目录未检测到 0to1/state.yaml 与 0to1/opportunity-pool.md',
      next_skill: 'weicoz-0to1-scout',
      warnings: reg.length
        ? [`全局索引检测到 ${reg.length} 个已有活跃项目，开新坑前请先确认是否违反“验证串行”纪律`]
        : [],
      registry_active: reg,
    };
  }

  const state = parseSimpleYaml(readFileSync(statePath, 'utf8'));
  const paidOrders = Number(state.stranger_paid_orders ?? 0);
  const convRate = Number(state.visitor_conversion_rate ?? 0);
  const refundRate = Number(state.refund_rate ?? 0);
  const adjustments = Number(state.paywall_adjustments_used ?? 0);
  const daysLive = daysSince(state.launched_at, now);
  const warnings = [];

  if (paidOrders >= 10 && convRate >= 0.01 && refundRate <= 0.10) {
    return {
      node: 'N4_GROWTH_SCALE',
      state_file: statePath,
      state,
      days_live: daysLive,
      evidence: `已达放量线：陌生人实付 ${paidOrders} 笔，访客转化率 ${(convRate * 100).toFixed(2)}%，退款率 ${(refundRate * 100).toFixed(1)}%`,
      next_skill: 'seo-audit / geo-content-optimizer / churn-prevention',
      warnings,
    };
  }

  if (state.launched_at) {
    if (daysLive !== null && daysLive >= 30) {
      warnings.push(`已上线 ${daysLive} 天（达到 Day 30 硬判决线），须立即按 weicoz-0to1-ship 执行留/弃结算`);
    } else if (daysLive !== null && daysLive >= 14) {
      warnings.push(`已上线 ${daysLive} 天（已过 Day 14 诊断线，已调付费墙 ${adjustments}/2 轮），后半程仅验证明确假设`);
    }
    if (adjustments > 2) {
      warnings.push(`paywall_adjustments_used=${adjustments} 超出 2 轮上限，禁止继续微调付费墙`);
    }
    return {
      node: 'N3_LIVE_14D_DIAG',
      state_file: statePath,
      state,
      days_live: daysLive,
      has_ship_card: existsSync(shipPath),
      evidence: `已上线于 ${state.launched_at}（第 ${daysLive ?? '?'} 天），陌生人实付 ${paidOrders} 笔`,
      next_skill: 'weicoz-0to1-ship',
      warnings,
    };
  }

  if (state.active_id) {
    return {
      node: 'N2_LOCKED_UNSHIPPED',
      state_file: statePath,
      state,
      has_ship_card: existsSync(shipPath),
      evidence: `已锁定唯一推进项 active_id=${state.active_id}（模式：${state.acquisition_mode || '未标注'}），尚未上线`,
      next_skill: 'weicoz-0to1-ship',
      warnings,
    };
  }

  return {
    node: 'N1_POOL_OPEN',
    state_file: statePath,
    state,
    evidence: '存在 0to1/state.yaml 但 active_id 为空，候选池尚未锁定唯一推进项',
    next_skill: 'weicoz-0to1-scout',
    warnings,
  };
}

function main() {
  const argv = process.argv.slice(2);
  let dir = process.cwd();
  let jsonMode = false;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--dir' && argv[i + 1]) dir = argv[++i];
    else if (argv[i] === '--json') jsonMode = true;
    else if (argv[i] === '--help' || argv[i] === '-h') {
      console.log('Usage: node status.mjs [--dir <project-dir>] [--json]');
      process.exit(0);
    }
  }
  if (!existsSync(resolve(dir))) {
    console.error(`ERROR: directory not found: ${dir}`);
    process.exit(2);
  }
  const res = detectStatus({ dir });
  if (jsonMode) {
    console.log(JSON.stringify(res, null, 2));
  } else {
    console.log(`节点：${res.node}`);
    console.log(`依据：${res.evidence}`);
    console.log(`下一步：${res.next_skill}`);
    for (const w of res.warnings || []) console.log(`提醒：${w}`);
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
