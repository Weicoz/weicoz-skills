#!/usr/bin/env node
/**
 * 0→1 前 100 付费漏斗诊断、广告探针护栏、测卡预警与飞书日报脚本（零外部依赖）
 * 子命令：diagnose | digest
 */
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

function toNonNegNumber(val, fallback = 0) {
  if (val === undefined || val === null || val === '') return fallback;
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) {
    throw new Error(`数值必须为非负有限数，实际收到: ${String(val)}`);
  }
  return n;
}

function safeRate(num, den) {
  if (!den || den <= 0) return null;
  return Number((num / den).toFixed(4));
}

function formatPct(rate) {
  if (rate === null || rate === undefined) return 'N/A';
  return `${(rate * 100).toFixed(2)}%`;
}

export function diagnoseFunnel(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('输入 JSON 根节点必须为对象');
  }

  const project = typeof raw.project === 'string' && raw.project.trim() ? raw.project.trim() : 'unnamed-project';
  const windowLabel = typeof raw.window === 'string' && raw.window.trim() ? raw.window.trim() : 'unspecified';

  const impressions = toNonNegNumber(raw.impressions, 0);
  const clicks = toNonNegNumber(raw.clicks, 0);
  const visits = toNonNegNumber(raw.visits, 0);
  const signups = toNonNegNumber(raw.signups, 0);
  const coreActions = toNonNegNumber(raw.core_actions, 0);
  const paywallViews = toNonNegNumber(raw.paywall_views, 0);
  const paidOrders = toNonNegNumber(raw.paid_orders, 0);
  const refundedOrders = toNonNegNumber(raw.refunded_orders, 0);
  const revenueUsd = toNonNegNumber(raw.revenue_usd, 0);
  const adSpendUsd = toNonNegNumber(raw.ad_spend_usd, 0);

  const rates = {
    ad_ctr: safeRate(clicks, impressions),
    visit_to_signup: safeRate(signups, visits),
    visit_to_core_action: safeRate(coreActions, visits),
    visit_to_paywall: safeRate(paywallViews, visits),
    paywall_to_paid: safeRate(paidOrders, paywallViews),
    visitor_to_paid: safeRate(paidOrders, visits),
    refund_rate: safeRate(refundedOrders, paidOrders),
  };

  const alerts = [];

  // 1. 测卡盗刷异常巡检
  const suspiciousOrders = [];
  if (Array.isArray(raw.orders)) {
    for (const ord of raw.orders) {
      if (!ord || typeof ord !== 'object') continue;
      const ordCore = toNonNegNumber(ord.core_actions, 0);
      const ordAttempts = toNonNegNumber(ord.card_attempts, 1);
      const reasons = [];
      if (ordCore === 0) reasons.push('ZERO_CORE_USAGE');
      if (ordAttempts >= 3) reasons.push('HIGH_CARD_ATTEMPTS');
      if (reasons.length > 0) {
        suspiciousOrders.push({
          order_id: String(ord.order_id || 'unknown'),
          amount_usd: toNonNegNumber(ord.amount_usd, 0),
          core_actions: ordCore,
          card_attempts: ordAttempts,
          reasons,
        });
      }
    }
  } else if (paidOrders > 0 && coreActions === 0) {
    suspiciousOrders.push({
      order_id: 'aggregate_zero_usage',
      amount_usd: revenueUsd,
      core_actions: 0,
      card_attempts: null,
      reasons: ['ZERO_CORE_USAGE'],
    });
  }

  if (suspiciousOrders.length > 0) {
    alerts.push({
      code: 'CARD_TESTING_ALERT',
      severity: 'critical',
      message: `发现 ${suspiciousOrders.length} 笔疑似测卡盗刷异常单（0 核心使用或高频换卡），请立即核查并主动全额退款防拒付率突破 0.5%`,
      orders: suspiciousOrders,
    });
  }

  // 2. Google Ads 探针护栏检查
  if (raw.ads_config && typeof raw.ads_config === 'object') {
    const cfg = raw.ads_config;
    if (cfg.pmax_enabled === true || String(cfg.campaign_type || '').toLowerCase() === 'pmax') {
      alerts.push({
        code: 'ADS_PMAX_FORBIDDEN',
        severity: 'high',
        message: '冷启动探针严禁开启 Performance Max（PMax），请切回 Search 精准/词组匹配',
      });
    }
    if (cfg.daily_budget_usd !== undefined && toNonNegNumber(cfg.daily_budget_usd, 0) > 10) {
      alerts.push({
        code: 'ADS_BUDGET_TOO_HIGH_FOR_PROBE',
        severity: 'high',
        message: `探针日预算 $${cfg.daily_budget_usd} 高于 $5–$10 建议上限，请先锁低预算配录屏排障`,
      });
    }
    if (cfg.bid_increase_pct !== undefined && toNonNegNumber(cfg.bid_increase_pct, 0) > 20) {
      alerts.push({
        code: 'ADS_BID_STEP_TOO_LARGE',
        severity: 'medium',
        message: `单次调价幅度 +${cfg.bid_increase_pct}% 超过 +20% 护栏，容易打乱广告学习期`,
      });
    }
    if (cfg.exclude_low_intent_geos === false) {
      alerts.push({
        code: 'ADS_MISSING_GEO_EXCLUSION',
        severity: 'high',
        message: '未排除低付费地区，容易引入虚高 UV 污染欧美首单转化率判断',
      });
    }
  }

  // 3. 200 欧美精准访客样本检查
  const sampleSufficient = visits >= 200;
  if (!sampleSufficient) {
    alerts.push({
      code: 'SAMPLE_BELOW_200',
      severity: 'info',
      message: `当前精准访客 ${visits} < 200 最小统计样本，暂不得轻率判需求证伪；先补齐 200 欧美精准样本`,
    });
  }

  // 4. 确定唯一主瓶颈与下一步 1 项动作
  let primaryBottleneck = {
    code: 'EARLY_SIGNAL_ITERATE',
    summary: '已有初步漏斗信号，继续按 14/30 天节奏每次只改 1 处假设推进',
    next_action: '回看近 20 条 Clarity 录屏并回访实付用户，围绕最高频卡点做 1 项改版',
  };

  if (paidOrders >= 3 && rates.refund_rate !== null && rates.refund_rate > 0.1) {
    primaryBottleneck = {
      code: 'HIGH_REFUND_RISK',
      summary: `退款率 ${formatPct(rates.refund_rate)} 超过 10% 红线，暂停拉新先修交付落差与防测卡`,
      next_action: '逐笔核实退款原因与异常测卡单，修补核心交付结果后再恢复流量投入',
    };
  } else if (paidOrders >= 10 && rates.visitor_to_paid !== null && rates.visitor_to_paid >= 0.01 && (rates.refund_rate ?? 0) <= 0.1) {
    primaryBottleneck = {
      code: 'HEALTHY_READY_TO_SCALE',
      summary: `已达标（实付 ${paidOrders} 单、访客付费率 ${formatPct(rates.visitor_to_paid)}、退款率 ${formatPct(rates.refund_rate)}），可转交 weicoz-0to1-grow 放量`,
      next_action: '在 0to1/state.yaml 升级 N4_GROWTH_SCALE 并转交 weicoz-0to1-grow 启动 SEO/GEO 与留存飞轮',
    };
  } else if (visits < 50) {
    primaryBottleneck = {
      code: 'ZERO_TRAFFIC',
      summary: `访客仅 ${visits} 人，尚未形成可诊断漏斗`,
      next_action: '启动 $5/天 Search 精准词探针（禁 PMax、锁欧美 Tier-1）或去 2 个垂直社区无链真答先拿到 200 精准访客',
    };
  } else if (impressions >= 500 && rates.ad_ctr !== null && rates.ad_ctr < 0.02) {
    primaryBottleneck = {
      code: 'LOW_AD_CTR',
      summary: `广告展示 ${impressions} 次但点击率仅 ${formatPct(rates.ad_ctr)}（< 2%），意图词或广告文案不匹配`,
      next_action: '只改广告标题与精准意图关键词，暂不动落地页与功能代码',
    };
  } else if (visits >= 100 && rates.visit_to_core_action !== null && rates.visit_to_core_action < 0.2) {
    primaryBottleneck = {
      code: 'FIRST_SCREEN_DROP',
      summary: `访客核心激活率仅 ${formatPct(rates.visit_to_core_action)}（< 20%），首屏 4 道人性阻力未破冰`,
      next_action: '补齐一键脱敏示例 Demo 卡并确认登录不清空已填/已传输入状态，用 Clarity 录屏核验卡点',
    };
  } else if (paywallViews >= 20 && rates.paywall_to_paid !== null && rates.paywall_to_paid < 0.03) {
    primaryBottleneck = {
      code: 'PAYWALL_OR_PRICING_DROP',
      summary: `付费墙触达 ${paywallViews} 次但成交率仅 ${formatPct(rates.paywall_to_paid)}（< 3%），定价或结账链路受阻`,
      next_action: '改用三行极简定价卡并检查结账拒付/报错；按需测试节假日倒计时或二次点击挽留券',
    };
  }

  const hasBlockingAlert = alerts.some((a) => a.severity === 'critical' || a.severity === 'high');

  return {
    project,
    window: windowLabel,
    counts: {
      impressions,
      clicks,
      visits,
      signups,
      core_actions: coreActions,
      paywall_views: paywallViews,
      paid_orders: paidOrders,
      refunded_orders: refundedOrders,
      revenue_usd: revenueUsd,
      ad_spend_usd: adSpendUsd,
    },
    rates,
    sample_sufficient_200: sampleSufficient,
    primary_bottleneck: primaryBottleneck,
    alerts,
    has_blocking_alert: hasBlockingAlert,
  };
}

export function buildFeishuDigestPayload(diagnosis) {
  const alertLines = diagnosis.alerts.length > 0
    ? diagnosis.alerts.map((a) => `- [${a.severity.toUpperCase()}] ${a.code}: ${a.message}`)
    : ['- 无高危风控或广告护栏告警'];

  const text = [
    `【0→1 漏斗日报】${diagnosis.project}（${diagnosis.window}）`,
    `流量与收入：访客 ${diagnosis.counts.visits} | 核心使用 ${diagnosis.counts.core_actions} | 付费墙 ${diagnosis.counts.paywall_views} | 实付 ${diagnosis.counts.paid_orders} 单（$${diagnosis.counts.revenue_usd}）| 退款 ${diagnosis.counts.refunded_orders} 单 | 广告花费 $${diagnosis.counts.ad_spend_usd}`,
    `转化率：CTR ${formatPct(diagnosis.rates.ad_ctr)} | 激活 ${formatPct(diagnosis.rates.visit_to_core_action)} | 付费墙→实付 ${formatPct(diagnosis.rates.paywall_to_paid)} | 整站付费 ${formatPct(diagnosis.rates.visitor_to_paid)}`,
    `200 样本达标：${diagnosis.sample_sufficient_200 ? '是' : '否（样本不足，暂不判伪）'}`,
    `唯一主瓶颈：${diagnosis.primary_bottleneck.code} — ${diagnosis.primary_bottleneck.summary}`,
    `下一步 1 项动作：${diagnosis.primary_bottleneck.next_action}`,
    '风控与护栏提示：',
    ...alertLines,
  ].join('\n');

  return {
    msg_type: 'text',
    content: { text },
  };
}

function parseCliArgs(argv) {
  const [command, ...rest] = argv;
  const opts = { command: command || '', input: '', human: false, strictExit: false, send: false };
  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (arg === '--in' && rest[i + 1]) {
      opts.input = rest[++i];
    } else if (arg === '--human') {
      opts.human = true;
    } else if (arg === '--strict-exit') {
      opts.strictExit = true;
    } else if (arg === '--send') {
      opts.send = true;
    } else if (arg === '-h' || arg === '--help') {
      opts.command = 'help';
    } else {
      throw new Error(`未知参数: ${arg}`);
    }
  }
  return opts;
}

function printUsage() {
  console.log([
    '用法: node funnel_probe.mjs <diagnose|digest> --in <metrics.json> [选项]',
    '  diagnose  --in <file> [--human] [--strict-exit]',
    '  digest    --in <file> [--send]   # --send 需配置环境变量 WEICOZ_0TO1_FEISHU_WEBHOOK_URL',
  ].join('\n'));
}

export async function runCli(argv = process.argv.slice(2), env = process.env, fetchImpl = globalThis.fetch) {
  const opts = parseCliArgs(argv);
  if (!opts.command || opts.command === 'help') {
    printUsage();
    return 0;
  }
  if (!opts.input) {
    console.error('必须传入 --in <metrics.json>');
    return 2;
  }
  const resolved = path.resolve(opts.input);
  if (!fs.existsSync(resolved)) {
    console.error(`找不到输入文件: ${resolved}`);
    return 2;
  }

  const raw = JSON.parse(fs.readFileSync(resolved, 'utf8'));
  const diagnosis = diagnoseFunnel(raw);

  if (opts.command === 'diagnose') {
    if (opts.human) {
      console.log(`项目: ${diagnosis.project} (${diagnosis.window})`);
      console.log(`漏斗: 访客=${diagnosis.counts.visits} | 核心激活=${diagnosis.counts.core_actions} (${formatPct(diagnosis.rates.visit_to_core_action)}) | 付费墙=${diagnosis.counts.paywall_views} | 实付=${diagnosis.counts.paid_orders} (${formatPct(diagnosis.rates.visitor_to_paid)})`);
      console.log(`主瓶颈: ${diagnosis.primary_bottleneck.code} — ${diagnosis.primary_bottleneck.summary}`);
      console.log(`下一步: ${diagnosis.primary_bottleneck.next_action}`);
      if (diagnosis.alerts.length > 0) {
        console.log('告警:');
        for (const a of diagnosis.alerts) console.log(`  - [${a.severity.toUpperCase()}] ${a.code}: ${a.message}`);
      }
    } else {
      console.log(JSON.stringify(diagnosis, null, 2));
    }
    if (opts.strictExit && diagnosis.has_blocking_alert) return 3;
    return 0;
  }

  if (opts.command === 'digest') {
    const payload = buildFeishuDigestPayload(diagnosis);
    if (!opts.send) {
      console.log(JSON.stringify({ mode: 'dry_run', payload }, null, 2));
      return 0;
    }
    const webhookUrl = env.WEICOZ_0TO1_FEISHU_WEBHOOK_URL?.trim();
    if (!webhookUrl) {
      console.error('发送失败：未配置环境变量 WEICOZ_0TO1_FEISHU_WEBHOOK_URL。请在 ~/.zsh_secrets 或运行环境中设置飞书自定义机器人 Webhook URL 后重试（默认不加 --send 为演练模式）。');
      return 2;
    }
    const resp = await fetchImpl(webhookUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const bodyText = await resp.text();
    if (!resp.ok) {
      console.error(`飞书 Webhook 发送失败: HTTP ${resp.status} ${bodyText}`);
      return 1;
    }
    console.log(JSON.stringify({ mode: 'sent', status: resp.status, response: bodyText }, null, 2));
    return 0;
  }

  console.error(`未知子命令: ${opts.command}`);
  printUsage();
  return 2;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  runCli().then(
    (code) => process.exit(code),
    (err) => {
      console.error(`错误: ${err.message}`);
      process.exit(2);
    },
  );
}
