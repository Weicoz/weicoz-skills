#!/usr/bin/env node
import { existsSync, realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const EPS = 1e-9;

export function classifyApiRatio(ratio) {
  if (ratio <= 0.20 + EPS) return { tier: 'SAFE', label: '安全（API <= 20%，>= 5x）', blocking: false };
  if (ratio <= (1 / 3) + EPS) return { tier: 'WARN', label: '警戒（20% < API <= 33.3%，3x–5x）', blocking: false };
  if (ratio <= 0.50 + EPS) return { tier: 'COMPRESSED', label: '压缩（33.3% < API <= 50%，2x–3x，仅适合零投流自然获客）', blocking: false };
  return { tier: 'BLOCK', label: '阻断（API > 50%，< 2x，必须提价、降模型成本或改按量计费）', blocking: true };
}

function strictNonNegNum(raw, name) {
  if (raw === null || raw === undefined || raw === '' || typeof raw === 'boolean') {
    throw new Error(`Invalid numeric parameter ${name}=${JSON.stringify(raw)}`);
  }
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 0) {
    throw new Error(`Invalid numeric parameter ${name}=${raw}`);
  }
  return n;
}

export function calculateUnitEconomics(input) {
  const billingModel = input.billing_model || 'one_time';
  if (!['one_time', 'subscription'].includes(billingModel)) {
    throw new Error(`Invalid billing_model: ${billingModel} (expected one_time | subscription)`);
  }
  const price = strictNonNegNum(input.price_usd, 'price_usd');
  const retentionMonths = billingModel === 'one_time'
    ? 1
    : strictNonNegNum(input.retention_months ?? 1, 'retention_months');
  const p95ApiCostPerPeriod = strictNonNegNum(input.p95_paid_api_cost_usd, 'p95_paid_api_cost_usd');
  const costPerFreeCall = strictNonNegNum(input.cost_per_free_call_usd, 'cost_per_free_call_usd');
  const freeToPaidRate = strictNonNegNum(input.free_to_paid_rate ?? 0.005, 'free_to_paid_rate');
  const feePct = strictNonNegNum(input.payment_fee_pct ?? 0.05, 'payment_fee_pct');
  const feeFixed = strictNonNegNum(input.payment_fee_fixed_usd ?? 0.50, 'payment_fee_fixed_usd');
  const refundPct = strictNonNegNum(input.refund_buffer_pct ?? 0.10, 'refund_buffer_pct');

  if (price <= 0) throw new Error('price_usd must be > 0');
  if (retentionMonths < 1) throw new Error('retention_months must be >= 1');
  if (freeToPaidRate <= 0 || freeToPaidRate > 1) throw new Error('free_to_paid_rate must be in (0, 1]');
  if (feePct >= 1) throw new Error(`payment_fee_pct must be in [0, 1) (got ${feePct}; use 0.05 for 5%)`);
  if (refundPct >= 1) throw new Error(`refund_buffer_pct must be in [0, 1) (got ${refundPct}; use 0.10 for 10%)`);
  if (feePct + refundPct >= 1) {
    throw new Error(`payment_fee_pct + refund_buffer_pct must be < 1 (got ${(feePct + refundPct).toFixed(4)})`);
  }

  const grossLtv = price * retentionMonths;
  const p95ApiCostLtv = p95ApiCostPerPeriod * retentionMonths;
  const paymentFees = grossLtv * feePct + feeFixed * retentionMonths;
  const refundBuffer = grossLtv * refundPct;
  const netContribution = grossLtv - paymentFees - refundBuffer - p95ApiCostLtv;
  const apiRatio = p95ApiCostLtv / grossLtv;
  const apiMultiple = p95ApiCostLtv > 0 ? grossLtv / p95ApiCostLtv : Infinity;
  const marginTier = classifyApiRatio(apiRatio);
  const netSingleOrder = price * (1 - feePct - refundPct) - feeFixed;

  const maxFreeCostPerUser = Math.max(0, netContribution * freeToPaidRate);
  const recommendedFreeCalls = costPerFreeCall > 0
    ? (maxFreeCostPerUser > 0 ? Math.floor((maxFreeCostPerUser / costPerFreeCall) + EPS) : 0)
    : null;

  const warnings = [];
  if (netContribution <= 0) {
    warnings.push('净边际贡献 <= 0，当前定价在 P95 消耗下必然亏损');
  }
  if (recommendedFreeCalls === 0 && costPerFreeCall > 0) {
    warnings.push('按净边际贡献反推可承受免费调用为 0 次，须降低单次免费成本、改用预设静态结果预览或提高客单价');
  }
  if (billingModel === 'subscription' && retentionMonths < 2) {
    warnings.push('预估留存 < 2 个月，建议改用一次性买断/赛季包而非强推月订阅');
  }

  const blocking = marginTier.blocking || netContribution <= 0;
  return {
    billing_model: billingModel,
    assumptions: {
      price_usd: price,
      retention_months: retentionMonths,
      p95_paid_api_cost_usd: p95ApiCostPerPeriod,
      p95_api_cost_scope: billingModel === 'subscription' ? 'per_month_x_retention_months' : 'per_order',
      cost_per_free_call_usd: costPerFreeCall,
      free_to_paid_rate: freeToPaidRate,
      free_to_paid_rate_note: '免费试玩池保守转付费假设（默认 0.5%，防止免费羊毛池摊薄毛利），刻意严于 Day 30 整站访客付费率硬线 >= 1%',
      payment_fee_pct: feePct,
      payment_fee_fixed_usd: feeFixed,
      refund_buffer_pct: refundPct,
    },
    metrics: {
      gross_ltv_usd: Number(grossLtv.toFixed(2)),
      p95_api_cost_per_period_usd: Number(p95ApiCostPerPeriod.toFixed(4)),
      p95_api_cost_ltv_usd: Number(p95ApiCostLtv.toFixed(2)),
      payment_fees_usd: Number(paymentFees.toFixed(2)),
      refund_buffer_usd: Number(refundBuffer.toFixed(2)),
      net_single_order_before_api_usd: Number(netSingleOrder.toFixed(2)),
      net_contribution_ltv_usd: Number(netContribution.toFixed(2)),
      p95_api_ratio_pct: Number((apiRatio * 100).toFixed(2)),
      api_multiple: Number.isFinite(apiMultiple) ? Number(apiMultiple.toFixed(2)) : 'Infinity',
      margin_tier: marginTier.tier,
      margin_label: marginTier.label,
      blocking,
      verdict: blocking ? 'BLOCK' : 'PASS',
      max_free_cost_per_user_usd: Number(maxFreeCostPerUser.toFixed(4)),
      recommended_free_calls_cap: recommendedFreeCalls,
    },
    warnings,
  };
}

function parseCliArgs(argv) {
  const opts = {
    billing_model: 'one_time',
    price_usd: '',
    retention_months: '1',
    p95_paid_api_cost_usd: '',
    cost_per_free_call_usd: '',
    free_to_paid_rate: '0.005',
    payment_fee_pct: '0.05',
    payment_fee_fixed_usd: '0.50',
    refund_buffer_pct: '0.10',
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
    else if (arg === '--billing-model') opts.billing_model = take(i++, arg);
    else if (arg === '--price') opts.price_usd = take(i++, arg);
    else if (arg === '--retention-months') opts.retention_months = take(i++, arg);
    else if (arg === '--p95-api-cost') opts.p95_paid_api_cost_usd = take(i++, arg);
    else if (arg === '--free-call-cost') opts.cost_per_free_call_usd = take(i++, arg);
    else if (arg === '--free-to-paid-rate') opts.free_to_paid_rate = take(i++, arg);
    else if (arg === '--fee-pct') opts.payment_fee_pct = take(i++, arg);
    else if (arg === '--fee-fixed') opts.payment_fee_fixed_usd = take(i++, arg);
    else if (arg === '--refund-pct') opts.refund_buffer_pct = take(i++, arg);
    else throw new Error(`Unknown option: ${arg}`);
  }
  return opts;
}

function printUsage() {
  console.log(
    'Usage: node unit_economics.mjs --price <usd> --p95-api-cost <usd-per-period> --free-call-cost <usd> ' +
    '[--billing-model one_time|subscription] [--retention-months 1] [--free-to-paid-rate 0.005] ' +
    '[--fee-pct 0.05] [--fee-fixed 0.5] [--refund-pct 0.1] [--strict-exit] [--human]\n' +
    'Notes: --p95-api-cost is per-order for one_time and per-month for subscription (multiplied by --retention-months).'
  );
}

function main() {
  try {
    const opts = parseCliArgs(process.argv.slice(2));
    if (opts.help) {
      printUsage();
      process.exit(0);
    }
    if (opts.price_usd === '' || opts.p95_paid_api_cost_usd === '' || opts.cost_per_free_call_usd === '') {
      throw new Error('--price, --p95-api-cost, and --free-call-cost are required');
    }
    const res = calculateUnitEconomics(opts);
    if (opts.human) {
      const m = res.metrics;
      const apiScopeLabel = res.billing_model === 'subscription'
        ? `$${m.p95_api_cost_per_period_usd}/月 × ${res.assumptions.retention_months}月 = $${m.p95_api_cost_ltv_usd}`
        : `$${m.p95_api_cost_ltv_usd}/单`;
      console.log(`计费模式：${res.billing_model}｜总 LTV：$${m.gross_ltv_usd}｜P95 API 成本：${apiScopeLabel}｜净贡献 LTV：$${m.net_contribution_ltv_usd}`);
      console.log(`P95 API 占比：${m.p95_api_ratio_pct}%（${m.api_multiple}x）→ [${m.margin_tier}] ${m.margin_label}`);
      console.log(`单免费用户可承受上限：$${m.max_free_cost_per_user_usd}｜建议免费调用上限：${m.recommended_free_calls_cap ?? '无限（零成本）'} 次`);
      console.log(`最终判定：${m.blocking ? '阻断（须重定价、降模型成本或改计费模式）' : '通过'}`);
      for (const w of res.warnings) console.log(`警告：${w}`);
    } else {
      console.log(JSON.stringify(res, null, 2));
    }
    if (opts.strictExit && res.metrics.blocking) {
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
