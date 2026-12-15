#!/usr/bin/env node
import { realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export function classifyApiRatio(ratio) {
  if (ratio <= 0.20) return { tier: 'SAFE', label: '安全（API <= 20%，>= 5x）', blocking: false };
  if (ratio <= 1 / 3) return { tier: 'WARN', label: '警戒（20% < API <= 33.3%，3x–5x）', blocking: false };
  if (ratio <= 0.50) return { tier: 'COMPRESSED', label: '压缩（33.3% < API <= 50%，2x–3x，仅适合零投流自然获客）', blocking: false };
  return { tier: 'BLOCK', label: '阻断（API > 50%，< 2x，必须提价、降模型成本或改按量计费）', blocking: true };
}

export function calculateUnitEconomics(input) {
  const billingModel = input.billing_model || 'one_time';
  if (!['one_time', 'subscription'].includes(billingModel)) {
    throw new Error(`Invalid billing_model: ${billingModel} (expected one_time | subscription)`);
  }
  const price = Number(input.price_usd);
  const retentionMonths = billingModel === 'one_time' ? 1 : Number(input.retention_months ?? 1);
  const p95ApiCost = Number(input.p95_paid_api_cost_usd);
  const costPerFreeCall = Number(input.cost_per_free_call_usd);
  const freeToPaidRate = Number(input.free_to_paid_rate ?? 0.005);
  const feePct = Number(input.payment_fee_pct ?? 0.05);
  const feeFixed = Number(input.payment_fee_fixed_usd ?? 0.50);
  const refundPct = Number(input.refund_buffer_pct ?? 0.10);

  for (const [k, v] of Object.entries({ price, retentionMonths, p95ApiCost, costPerFreeCall, freeToPaidRate, feePct, feeFixed, refundPct })) {
    if (!Number.isFinite(v) || v < 0) throw new Error(`Invalid numeric parameter ${k}=${v}`);
  }
  if (price <= 0) throw new Error('price_usd must be > 0');
  if (retentionMonths < 1) throw new Error('retention_months must be >= 1');
  if (freeToPaidRate <= 0 || freeToPaidRate > 1) throw new Error('free_to_paid_rate must be in (0, 1]');

  const grossLtv = price * retentionMonths;
  const paymentFees = grossLtv * feePct + feeFixed * retentionMonths;
  const refundBuffer = grossLtv * refundPct;
  const netContribution = grossLtv - paymentFees - refundBuffer - p95ApiCost;
  const apiRatio = p95ApiCost / grossLtv;
  const apiMultiple = p95ApiCost > 0 ? grossLtv / p95ApiCost : Infinity;
  const marginTier = classifyApiRatio(apiRatio);
  const netSingleOrder = price * (1 - feePct - refundPct) - feeFixed;

  const maxFreeCostPerUser = Math.max(0, netContribution * freeToPaidRate);
  const recommendedFreeCalls = costPerFreeCall > 0
    ? Math.floor(maxFreeCostPerUser / costPerFreeCall)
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

  return {
    billing_model: billingModel,
    assumptions: {
      price_usd: price,
      retention_months: retentionMonths,
      p95_paid_api_cost_usd: p95ApiCost,
      cost_per_free_call_usd: costPerFreeCall,
      free_to_paid_rate: freeToPaidRate,
      free_to_paid_rate_note: '免费用户转付费假设（默认 0.5%），区别于 Day 30 整站访客付费率门槛 >= 1%',
      payment_fee_pct: feePct,
      payment_fee_fixed_usd: feeFixed,
      refund_buffer_pct: refundPct,
    },
    metrics: {
      gross_ltv_usd: Number(grossLtv.toFixed(2)),
      payment_fees_usd: Number(paymentFees.toFixed(2)),
      refund_buffer_usd: Number(refundBuffer.toFixed(2)),
      net_single_order_before_api_usd: Number(netSingleOrder.toFixed(2)),
      net_contribution_ltv_usd: Number(netContribution.toFixed(2)),
      p95_api_ratio_pct: Number((apiRatio * 100).toFixed(2)),
      api_multiple: Number.isFinite(apiMultiple) ? Number(apiMultiple.toFixed(2)) : 'Infinity',
      margin_tier: marginTier.tier,
      margin_label: marginTier.label,
      blocking: marginTier.blocking || netContribution <= 0,
      max_free_cost_per_user_usd: Number(maxFreeCostPerUser.toFixed(4)),
      recommended_free_calls_cap: recommendedFreeCalls,
    },
    warnings,
  };
}

function main() {
  const argv = process.argv.slice(2);
  const get = (flag, fallback) => {
    const i = argv.indexOf(flag);
    return i >= 0 && argv[i + 1] !== undefined ? argv[i + 1] : fallback;
  };
  if (argv.includes('--help') || argv.includes('-h')) {
    console.log('Usage: node unit_economics.mjs --price <usd> --p95-api-cost <usd> --free-call-cost <usd> [--billing-model one_time|subscription] [--retention-months 1] [--free-to-paid-rate 0.005] [--fee-pct 0.05] [--fee-fixed 0.5] [--refund-pct 0.1] [--human]');
    process.exit(0);
  }
  const price = get('--price', '');
  const p95Api = get('--p95-api-cost', '');
  const freeCall = get('--free-call-cost', '');
  if (price === '' || p95Api === '' || freeCall === '') {
    console.error('ERROR: --price, --p95-api-cost, and --free-call-cost are required');
    process.exit(2);
  }
  const res = calculateUnitEconomics({
    billing_model: get('--billing-model', 'one_time'),
    price_usd: Number(price),
    retention_months: Number(get('--retention-months', '1')),
    p95_paid_api_cost_usd: Number(p95Api),
    cost_per_free_call_usd: Number(freeCall),
    free_to_paid_rate: Number(get('--free-to-paid-rate', '0.005')),
    payment_fee_pct: Number(get('--fee-pct', '0.05')),
    payment_fee_fixed_usd: Number(get('--fee-fixed', '0.50')),
    refund_buffer_pct: Number(get('--refund-pct', '0.10')),
  });
  if (argv.includes('--human')) {
    const m = res.metrics;
    console.log(`计费模式：${res.billing_model}｜总 LTV：$${m.gross_ltv_usd}｜净贡献 LTV：$${m.net_contribution_ltv_usd}`);
    console.log(`P95 API 占比：${m.p95_api_ratio_pct}%（${m.api_multiple}x）→ [${m.margin_tier}] ${m.margin_label}`);
    console.log(`单免费用户可承受上限：$${m.max_free_cost_per_user_usd}｜建议免费调用上限：${m.recommended_free_calls_cap ?? '无限（零成本）'} 次`);
    for (const w of res.warnings) console.log(`警告：${w}`);
  } else {
    console.log(JSON.stringify(res, null, 2));
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
