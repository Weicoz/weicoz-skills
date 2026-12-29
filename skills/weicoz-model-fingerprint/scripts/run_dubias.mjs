#!/usr/bin/env node
/**
 * weicoz-model-fingerprint — Zero-global-install wrapper around Dubias (lmfpd).
 *
 * Subcommands:
 *   doctor     Check Node/Bun, Codex CLI, cached reasoning levels, and API env vars.
 *   detect     Run a single model fingerprint check via npx/bunx lmfpd@latest.
 *   sweep      Batch-test all (or selected) reasoning efforts for a model and summarize.
 *   summarize  Aggregate saved Dubias JSON reports offline without calling any model.
 */

import { spawn, spawnSync } from 'node:child_process';
import { realpathSync } from 'node:fs';
import { mkdir, readdir, readFile, stat, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import process from 'node:process';
import { pathToFileURL } from 'node:url';

export const DEFAULT_EFFORTS_FALLBACK = ['low', 'medium', 'high', 'xhigh'];
export const LOW_CONFIDENCE_THRESHOLD = 0.75;

const DEFAULT_TIMEOUT_BY_EFFORT = {
  none: 150,
  minimal: 150,
  low: 150,
  medium: 150,
  high: 180,
  xhigh: 240,
  max: 360,
  ultra: 420,
  persistent: 420,
};

export function normalizeProtocol(raw, baseUrl = '') {
  const val = String(raw || '').trim().toLowerCase();
  if (val) {
    if (['responses', 'respond', 'resp', 'r'].includes(val)) return 'responses';
    if (['chatcompletion', 'chatcompletions', 'chat', 'chat_completions', 'cc'].includes(val)) {
      return 'chatcompletion';
    }
    if (['message', 'messages', 'anthropic', 'msg'].includes(val)) return 'message';
    if (['gemini', 'google'].includes(val)) return 'gemini';
    return val;
  }
  const url = String(baseUrl || '').toLowerCase();
  if (url.includes('/chat/completions')) return 'chatcompletion';
  if (url.includes('/messages')) return 'message';
  if (url.includes('generativelanguage.googleapis.com') || url.includes(':generatecontent')) {
    return 'gemini';
  }
  return 'responses';
}

export function normalizeModelSlug(name) {
  return String(name || '')
    .trim()
    .toLowerCase()
    .replace(/^[^/]+\//, '')
    .replace(/[^a-z0-9.]+/g, '-')
    .replace(/^-+|-+$/g, '');
}

export function extractCodexReasoningLevels(cacheData, modelSlug) {
  const models = Array.isArray(cacheData)
    ? cacheData
    : Array.isArray(cacheData?.models)
      ? cacheData.models
      : [];
  const target = normalizeModelSlug(modelSlug);
  const match = models.find((m) => {
    if (!m || typeof m !== 'object') return false;
    const candidates = [m.slug, m.id, m.display_name].filter(Boolean).map(normalizeModelSlug);
    return candidates.includes(target);
  });
  if (!match) return null;
  const levels = Array.isArray(match.supported_reasoning_levels)
    ? match.supported_reasoning_levels
        .map((item) => (typeof item === 'string' ? item : item?.effort))
        .filter((v) => typeof v === 'string' && v.trim())
    : [];
  return {
    slug: match.slug || match.id || modelSlug,
    displayName: match.display_name || match.slug || modelSlug,
    defaultEffort: match.default_reasoning_level || null,
    efforts: levels,
  };
}

export async function readCodexModelInfo(modelSlug, env = process.env) {
  const codexHome = env.CODEX_HOME || env.WEICOZ_CODEX_ROOT || path.join(os.homedir(), '.codex');
  const cachePath = path.join(codexHome, 'models_cache.json');
  try {
    const raw = await readFile(cachePath, 'utf8');
    const parsed = JSON.parse(raw);
    const info = extractCodexReasoningLevels(parsed, modelSlug);
    return { cachePath, found: Boolean(info), info };
  } catch (err) {
    return { cachePath, found: false, info: null, error: err?.message || String(err) };
  }
}

export function defaultTimeoutForEffort(effort) {
  const key = String(effort || '').trim().toLowerCase();
  return DEFAULT_TIMEOUT_BY_EFFORT[key] || 180;
}

export function parseSemverMajor(versionStr) {
  const m = String(versionStr || '').match(/v?(\d+)(?:\.(\d+))?(?:\.(\d+))?/);
  if (!m) return null;
  return { major: Number(m[1]), minor: Number(m[2] || 0), patch: Number(m[3] || 0) };
}

export function resolveRunner(env = process.env) {
  if (env.DUBIAS_CLI_BIN) {
    return { kind: 'custom', cmd: env.DUBIAS_CLI_BIN, prefixArgs: [] };
  }
  const pkg = String(env.DUBIAS_PACKAGE || 'lmfpd@latest').trim() || 'lmfpd@latest';
  const preferred = String(env.DUBIAS_RUNNER || 'auto').trim().toLowerCase();
  const nodeVer = parseSemverMajor(process.versions?.node || '');
  const nodeOk = Boolean(nodeVer && nodeVer.major >= 22);

  if (preferred === 'bunx') {
    return { kind: 'bunx', cmd: 'bunx', prefixArgs: ['--bun', pkg] };
  }
  if (preferred === 'npx' || nodeOk) {
    return { kind: 'npx', cmd: 'npx', prefixArgs: ['-y', pkg] };
  }
  return { kind: 'bunx', cmd: 'bunx', prefixArgs: ['--bun', pkg] };
}

export function extractFirstNumbers(text, limit = 3) {
  const matches = String(text || '').match(/\d+/g);
  if (!matches || matches.length === 0) return '';
  return matches.slice(0, limit).join(', ');
}

function isFiniteNumber(v) {
  return typeof v === 'number' && Number.isFinite(v);
}

function isCalibratedStatus(status) {
  return status === 'reference_calibrated';
}

function getCalibratedProbability(item, isRoundCalibrated) {
  if (!isRoundCalibrated) return null;
  return isFiniteNumber(item?.probability) ? item.probability : null;
}

function buildTop3Notes({ isMultiRound, scoredRoundCount, candidateCount, top3, anyUncalibrated }) {
  const notes = [];
  if (anyUncalibrated) {
    notes.push('包含不可校准结果（probability_status 非 reference_calibrated），不将 score 当作置信度');
  }
  if (candidateCount === 0) {
    notes.push('无有效候选结果');
  } else if (candidateCount < 3) {
    notes.push(`不足三名（仅 ${candidateCount} 名候选）`);
  }
  if (isMultiRound && scoredRoundCount > 1) {
    const incomplete = top3.filter((entry) => entry.missingRounds > 0 || entry.calibratedRounds < entry.totalRounds);
    if (incomplete.length > 0) {
      notes.push('部分综合候选存在缺失轮次或未校准轮次（禁止缺失补零，均值仅在全轮可校准同口径下计算）');
    }
  }
  return notes;
}

export function summarizeDetectionReport(report, overrides = {}) {
  if (!report || typeof report !== 'object') {
    return {
      model: overrides.model || 'unknown',
      effort: overrides.effort || '-',
      reportModel: null,
      reportEffort: null,
      reportTimestamp: null,
      status: 'ERROR',
      flags: ['ERROR'],
      top1Model: null,
      top1ModelId: null,
      top1DisplayName: null,
      top1Probability: null,
      top1MinProbability: null,
      top1MeanProbability: null,
      top2Model: null,
      top2ModelId: null,
      top2DisplayName: null,
      top2Probability: null,
      top2Margin: null,
      top3Model: null,
      top3ModelId: null,
      top3DisplayName: null,
      top3Probability: null,
      top3: [],
      top3Basis: 'unavailable',
      top3Notes: ['报告为空或无效'],
      rankChanges: [],
      requestedModelRank: null,
      requestedModelProbability: null,
      validSamples: 0,
      completeSamples: 0,
      truncatedSamples: 0,
      minRoundValidSamples: 0,
      totalSamples: 0,
      completedRounds: 0,
      requestedRounds: 0,
      top1Votes: 0,
      roundConsensusRatio: null,
      retriesCount: 0,
      roundSummaries: [],
      sampleHeads: [],
      error: overrides.error || 'Empty or invalid Dubias report.',
      sourceFile: overrides.sourceFile || null,
    };
  }

  const req = report.request || {};
  const reportModel = req.model || null;
  const reportEffort = req.effort || null;
  const reportTimestamp =
    report.finished_at || report.completed_at || report.created_at || report.timestamp || null;
  const model = overrides.model || reportModel || 'unknown';
  const effort = overrides.effort || reportEffort || 'default';
  const rounds = Array.isArray(report.rounds) ? report.rounds : [];

  let validSamples = 0;
  let completeSamples = 0;
  let truncatedSamples = 0;
  let totalSamples = 0;
  let retriesCount = 0;
  const sampleHeads = [];
  const sampleErrors = [];
  const scoredRoundValidCounts = [];

  for (const round of rounds) {
    const samples = Array.isArray(round?.samples) ? round.samples : [];
    const roundCalibrated = round?.analysis?.probability_status === 'reference_calibrated';
    const hasRoundAnalysis = Boolean(round?.analysis && Array.isArray(round.analysis.results) && round.analysis.results.length > 0);
    let roundValid = 0;
    for (const s of samples) {
      totalSamples += 1;
      if (s?.state === 'complete') {
        completeSamples += 1;
        validSamples += 1;
        roundValid += 1;
        const head = extractFirstNumbers(s.text, 3);
        if (head) sampleHeads.push(head);
      } else if (s?.state === 'truncated') {
        truncatedSamples += 1;
        if (roundCalibrated || (!hasRoundAnalysis && report.analysis?.probability_status === 'reference_calibrated')) {
          validSamples += 1;
          roundValid += 1;
          const head = extractFirstNumbers(s.text, 3);
          if (head) sampleHeads.push(head);
        }
      } else if (s?.error) {
        sampleErrors.push(s.error);
      }
      if (Array.isArray(s?.previousAttempts)) {
        retriesCount += s.previousAttempts.length;
      }
    }
    if (hasRoundAnalysis) {
      scoredRoundValidCounts.push(roundValid);
    }
  }

  const scoredRounds = rounds.filter(
    (r) => r?.analysis && Array.isArray(r.analysis.results) && r.analysis.results.length > 0,
  );
  const analysis = report.analysis || (scoredRounds.length > 0 ? scoredRounds[scoredRounds.length - 1].analysis : null);
  const minRoundValidSamples =
    scoredRoundValidCounts.length > 0 ? Math.min(...scoredRoundValidCounts) : validSamples;

  let top1Model = null;
  let top1ModelId = null;
  let top1DisplayName = null;
  let top1Probability = null;
  let top1MinProbability = null;
  let top1MeanProbability = null;
  let top2Model = null;
  let top2ModelId = null;
  let top2DisplayName = null;
  let top2Probability = null;
  let top2Margin = null;
  let top3Model = null;
  let top3ModelId = null;
  let top3DisplayName = null;
  let top3Probability = null;
  let top3 = [];
  let top3Basis = 'unavailable';
  let top3Notes = [];
  const rankChanges = [];
  let requestedModelRank = null;
  let requestedModelProbability = null;
  let top1Votes = 0;
  let roundConsensusRatio = null;
  const roundSummaries = [];

  const targetNorm = normalizeModelSlug(model);

  if (scoredRounds.length > 1) {
    const agg = new Map();
    const roundRankMaps = [];
    const roundLabels = [];
    const top3Keys = new Set();
    const nRounds = scoredRounds.length;
    let allRoundsCalibrated = true;

    for (let rIdx = 0; rIdx < nRounds; rIdx += 1) {
      const r = scoredRounds[rIdx];
      const roundIndex = r.index ?? rIdx + 1;
      roundLabels.push(roundIndex);
      const res = r.analysis.results || [];
      const probStatus = r.analysis.probability_status || null;
      const isRoundCalibrated = isCalibratedStatus(probStatus);
      if (!isRoundCalibrated) allRoundsCalibrated = false;

      const rTop = res[0];
      const rTopId = rTop?.model || rTop?.display_name || r.analysis.prediction || null;
      const rTopName = rTop?.display_name || rTop?.model || r.analysis.prediction_name || null;
      const rTopNorm = normalizeModelSlug(rTopId || rTopName);
      const rTopProb = isRoundCalibrated
        ? isFiniteNumber(rTop?.probability)
          ? rTop.probability
          : isFiniteNumber(r.analysis.probability)
            ? r.analysis.probability
            : null
        : null;

      const roundTop3 = res.slice(0, 3).map((item, idx) => {
        const itemId = item.model || item.display_name || null;
        const itemName = item.display_name || item.model || null;
        const itemProb = getCalibratedProbability(item, isRoundCalibrated);
        const key = normalizeModelSlug(itemId || itemName);
        if (key) top3Keys.add(key);
        return {
          rank: idx + 1,
          model: itemId,
          modelId: itemId,
          displayName: itemName,
          probability: itemProb,
          calibrated: itemProb !== null,
          probabilityStatus: probStatus,
        };
      });

      roundSummaries.push({
        index: roundIndex,
        top1: rTopName,
        top1Id: rTopId,
        probability: rTopProb,
        calibrated: rTopProb !== null,
        decision: r.analysis.decision || null,
        probabilityStatus: probStatus,
        candidateCount: res.length,
        top3Complete: res.length >= 3,
        top3: roundTop3,
      });

      const rankMap = new Map();
      for (let i = 0; i < res.length; i += 1) {
        const item = res[i];
        const key = normalizeModelSlug(item.model || item.display_name);
        if (!key) continue;
        const itemProb = getCalibratedProbability(item, isRoundCalibrated);
        rankMap.set(key, {
          rank: i + 1,
          probability: itemProb,
          calibrated: itemProb !== null,
        });
        const prev = agg.get(key) || {
          key,
          model: item.model || item.display_name,
          displayName: item.display_name || item.model,
          presentRounds: 0,
          calibratedRounds: 0,
          calibratedProbSum: 0,
          calibratedProbs: [],
          scoreSum: 0,
          scoreRounds: 0,
          votes: 0,
        };
        prev.presentRounds += 1;
        if (itemProb !== null) {
          prev.calibratedRounds += 1;
          prev.calibratedProbSum += itemProb;
          prev.calibratedProbs.push(itemProb);
        }
        if (isFiniteNumber(item.score)) {
          prev.scoreSum += item.score;
          prev.scoreRounds += 1;
        }
        if (key === rTopNorm) prev.votes += 1;
        agg.set(key, prev);
      }
      roundRankMaps.push(rankMap);
    }

    const ranked = [...agg.values()]
      .map((item) => {
        const allRoundsCalibPresent = item.calibratedRounds === nRounds;
        const missingRounds = nRounds - item.presentRounds;
        const meanProb = allRoundsCalibPresent ? item.calibratedProbSum / nRounds : null;
        const minProb = allRoundsCalibPresent ? Math.min(...item.calibratedProbs) : null;
        const maxProb = allRoundsCalibPresent ? Math.max(...item.calibratedProbs) : null;
        const meanScore = item.scoreRounds > 0 ? item.scoreSum / item.scoreRounds : null;
        return {
          ...item,
          totalRounds: nRounds,
          missingRounds,
          allRoundsCalibPresent,
          meanProb,
          minProb,
          maxProb,
          meanScore,
        };
      })
      .sort(
        (a, b) =>
          b.votes - a.votes ||
          Number(b.allRoundsCalibPresent) - Number(a.allRoundsCalibPresent) ||
          (b.meanProb ?? -Infinity) - (a.meanProb ?? -Infinity) ||
          b.presentRounds - a.presentRounds ||
          (b.meanScore ?? -Infinity) - (a.meanScore ?? -Infinity),
      );

    top3Basis = 'multi_round_same_basis_mean';
    top3 = ranked.slice(0, 3).map((item, idx) => {
      const roundRanks = roundRankMaps.map((m) => (m.has(item.key) ? m.get(item.key).rank : null));
      let probabilityBasis = 'uncalibrated';
      if (item.allRoundsCalibPresent) {
        probabilityBasis = 'all_rounds_mean_calibrated';
      } else if (allRoundsCalibrated && item.calibratedRounds < nRounds) {
        probabilityBasis = 'incomplete_rounds';
      }
      return {
        rank: idx + 1,
        model: item.model,
        modelId: item.model,
        displayName: item.displayName,
        probability: item.meanProb,
        probabilityBasis,
        calibrated: item.allRoundsCalibPresent,
        votes: item.votes,
        presentRounds: item.presentRounds,
        calibratedRounds: item.calibratedRounds,
        totalRounds: nRounds,
        missingRounds: item.missingRounds,
        minProbability: item.minProb,
        maxProbability: item.maxProb,
        roundRanks,
      };
    });

    for (const key of top3Keys) {
      const info = agg.get(key);
      if (!info) continue;
      const ranks = roundRankMaps.map((m) => (m.has(key) ? m.get(key).rank : null));
      const uniqueRanks = new Set(ranks.map((rk) => (rk === null ? 'absent' : rk)));
      if (uniqueRanks.size > 1) {
        const parts = ranks.map((rk, idx) => `R${roundLabels[idx]} ${rk === null ? '未入榜' : `#${rk}`}`);
        rankChanges.push({
          model: info.model,
          displayName: info.displayName,
          ranks,
          summary: parts.join(' → '),
        });
      }
    }

    if (ranked[0]) {
      top1ModelId = ranked[0].model;
      top1DisplayName = ranked[0].displayName;
      top1Model = ranked[0].displayName;
      top1MeanProbability = ranked[0].meanProb;
      top1MinProbability = ranked[0].minProb;
      top1Probability = ranked[0].minProb;
      top1Votes = ranked[0].votes;
      roundConsensusRatio = top1Votes / nRounds;
    }
    if (ranked[1]) {
      top2ModelId = ranked[1].model;
      top2DisplayName = ranked[1].displayName;
      top2Model = ranked[1].displayName;
      top2Probability = ranked[1].meanProb;
      top2Margin =
        top1Probability != null && top2Probability != null ? top1Probability - top2Probability : null;
    }
    if (ranked[2]) {
      top3ModelId = ranked[2].model;
      top3DisplayName = ranked[2].displayName;
      top3Model = ranked[2].displayName;
      top3Probability = ranked[2].meanProb;
    }
    const reqIdx = ranked.findIndex(
      (item) => normalizeModelSlug(item.model) === targetNorm || normalizeModelSlug(item.displayName) === targetNorm,
    );
    if (reqIdx >= 0) {
      requestedModelRank = reqIdx + 1;
      requestedModelProbability = ranked[reqIdx].minProb;
    }
    top3Notes = buildTop3Notes({
      isMultiRound: true,
      scoredRoundCount: nRounds,
      candidateCount: ranked.length,
      top3,
      anyUncalibrated: !allRoundsCalibrated,
    });
  } else if (analysis) {
    const res = Array.isArray(analysis.results) ? analysis.results : [];
    const probStatus = analysis.probability_status || null;
    const isCalibrated = isCalibratedStatus(probStatus);
    top3Basis = 'single_round';

    top3 = res.slice(0, 3).map((item, idx) => {
      const itemId = item.model || item.display_name || null;
      const itemName = item.display_name || item.model || null;
      const itemProb = getCalibratedProbability(item, isCalibrated);
      return {
        rank: idx + 1,
        model: itemId,
        modelId: itemId,
        displayName: itemName,
        probability: itemProb,
        probabilityBasis: itemProb !== null ? 'single_round_calibrated' : 'uncalibrated',
        calibrated: itemProb !== null,
      };
    });

    if (res[0]) {
      top1ModelId = res[0].model || analysis.prediction || res[0].display_name || null;
      top1DisplayName = res[0].display_name || res[0].model || analysis.prediction_name || null;
      top1Model = top1DisplayName;
      top1Probability = isCalibrated
        ? isFiniteNumber(res[0].probability)
          ? res[0].probability
          : isFiniteNumber(analysis.probability)
            ? analysis.probability
            : null
        : null;
      top1MinProbability = top1Probability;
      top1MeanProbability = top1Probability;
      top1Votes = 1;
      roundConsensusRatio = 1;
    } else if (analysis.prediction_name || analysis.prediction) {
      top1ModelId = analysis.prediction || analysis.prediction_name || null;
      top1DisplayName = analysis.prediction_name || analysis.prediction || null;
      top1Model = top1DisplayName;
      top1Probability = isCalibrated && isFiniteNumber(analysis.probability) ? analysis.probability : null;
      top1MinProbability = top1Probability;
      top1MeanProbability = top1Probability;
      top1Votes = 1;
      roundConsensusRatio = 1;
    }
    if (res[1]) {
      top2ModelId = res[1].model || res[1].display_name || null;
      top2DisplayName = res[1].display_name || res[1].model || null;
      top2Model = top2DisplayName;
      top2Probability = getCalibratedProbability(res[1], isCalibrated);
      top2Margin =
        top1Probability != null && top2Probability != null ? top1Probability - top2Probability : null;
    }
    if (res[2]) {
      top3ModelId = res[2].model || res[2].display_name || null;
      top3DisplayName = res[2].display_name || res[2].model || null;
      top3Model = top3DisplayName;
      top3Probability = getCalibratedProbability(res[2], isCalibrated);
    }
    const reqIdx = res.findIndex(
      (item) => normalizeModelSlug(item.model) === targetNorm || normalizeModelSlug(item.display_name) === targetNorm,
    );
    if (reqIdx >= 0) {
      requestedModelRank = reqIdx + 1;
      requestedModelProbability = getCalibratedProbability(res[reqIdx], isCalibrated);
    }
    if (scoredRounds.length === 1) {
      roundSummaries.push({
        index: scoredRounds[0].index ?? 1,
        top1: top1DisplayName,
        top1Id: top1ModelId,
        probability: top1Probability,
        calibrated: top1Probability !== null,
        decision: scoredRounds[0].analysis?.decision || null,
        probabilityStatus: scoredRounds[0].analysis?.probability_status || null,
        candidateCount: res.length,
        top3Complete: res.length >= 3,
        top3,
      });
    }
    top3Notes = buildTop3Notes({
      isMultiRound: false,
      scoredRoundCount: scoredRounds.length,
      candidateCount: res.length,
      top3,
      anyUncalibrated: !isCalibrated,
    });
  }

  const flags = [];
  const allAnalyses = [
    ...(report.analysis ? [report.analysis] : []),
    ...scoredRounds.map((r) => r.analysis).filter(Boolean),
  ];
  const anyNotModel = allAnalyses.some((a) => a?.decision === 'not_model');
  const anyPartial = allAnalyses.some((a) => a?.decision === 'partial' || a?.probability_status === 'unavailable');
  const decision = anyNotModel ? 'not_model' : anyPartial ? 'partial' : (analysis?.decision || null);
  const probStatus = anyPartial ? 'unavailable' : (analysis?.probability_status || null);
  const roundErrors = rounds.map((r) => r?.error).filter(Boolean);
  const completedRounds = report.completed_rounds ?? scoredRounds.length;
  const requestedRounds = report.requested_rounds ?? rounds.length;

  const overrideModelMismatch = Boolean(
    overrides.model && reportModel && normalizeModelSlug(overrides.model) !== normalizeModelSlug(reportModel),
  );
  const overrideEffortMismatch = Boolean(
    overrides.effort &&
      reportEffort &&
      String(overrides.effort).toLowerCase() !== 'default' &&
      String(reportEffort).toLowerCase() !== 'default' &&
      String(overrides.effort).toLowerCase() !== String(reportEffort).toLowerCase(),
  );

  if (overrides.error || (scoredRounds.length === 0 && !analysis?.results?.length)) {
    flags.push('ERROR');
  } else {
    if (overrideModelMismatch || overrideEffortMismatch) {
      flags.push('REQUEST_MISMATCH');
    }
    if (anyNotModel) {
      flags.push('NOT_MODEL');
    }
    if (
      anyPartial ||
      (requestedRounds > 0 && completedRounds < requestedRounds) ||
      (scoredRoundValidCounts.length > 0 && minRoundValidSamples < 3)
    ) {
      flags.push('PARTIAL');
    }
    const idNorm = normalizeModelSlug(top1ModelId);
    const dispNorm = normalizeModelSlug(top1DisplayName);
    if ((idNorm || dispNorm) && targetNorm && idNorm !== targetNorm && dispNorm !== targetNorm) {
      flags.push('MISMATCH');
    }
    if (scoredRounds.length > 1 && top1Votes < Math.ceil((scoredRounds.length * 2) / 3)) {
      flags.push('ROUND_DISAGREEMENT');
    }
    if (typeof top1Probability === 'number' && top1Probability < LOW_CONFIDENCE_THRESHOLD) {
      flags.push('LOW_CONFIDENCE');
    }
  }

  const status = flags.length === 0 ? 'MATCH' : flags.join(',');
  const errorText = overrides.error || roundErrors[0] || sampleErrors[0] || null;

  return {
    model,
    effort,
    reportModel,
    reportEffort,
    reportTimestamp,
    status,
    flags,
    decision,
    probabilityStatus: probStatus,
    top1Model,
    top1ModelId,
    top1DisplayName,
    top1Probability,
    top1MinProbability,
    top1MeanProbability,
    top2Model,
    top2ModelId,
    top2DisplayName,
    top2Probability,
    top2Margin,
    top3Model,
    top3ModelId,
    top3DisplayName,
    top3Probability,
    top3,
    top3Basis,
    top3Notes,
    rankChanges,
    requestedModelRank,
    requestedModelProbability,
    validSamples,
    completeSamples,
    truncatedSamples,
    minRoundValidSamples,
    totalSamples,
    completedRounds,
    requestedRounds,
    top1Votes,
    roundConsensusRatio,
    retriesCount,
    roundSummaries,
    sampleHeads: sampleHeads.slice(0, 6),
    durationSeconds: overrides.durationSeconds ?? null,
    bankModels: report.bank?.models ?? null,
    error: errorText,
    sourceFile: overrides.sourceFile || null,
  };
}

function fmtPct(prob) {
  if (typeof prob !== 'number' || Number.isNaN(prob)) return 'N/A';
  return `${(prob * 100).toFixed(2)}%`;
}

function fmtTopEntry(entry, rankIndex) {
  if (!entry) {
    return rankIndex === 2 ? '不足三名' : rankIndex === 1 ? '不足二名' : '-';
  }
  const name = entry.displayName || entry.model || '-';
  if (entry.probability !== null && typeof entry.probability === 'number' && !Number.isNaN(entry.probability)) {
    return `${name} (${fmtPct(entry.probability)})`;
  }
  if (entry.probabilityBasis === 'incomplete_rounds') {
    return `${name} (缺轮 ${entry.calibratedRounds}/${entry.totalRounds}，不补零)`;
  }
  return `${name} (不可校准)`;
}

export function formatMarkdownTable(rows) {
  const header = [
    '| 推理等级 | Top-1 预测 | Top-1 置信度 | Top-2 | Top-3 | 目标模型排名 | 有效样本 | 重试 | 耗时 | 状态/备注 |',
    '| --- | --- | ---: | --- | --- | --- | :---: | :---: | ---: | --- |',
  ];
  const lines = rows.map((r) => {
    const top1 = r.top1Model || '-';
    const isMulti = Array.isArray(r.roundSummaries) && r.roundSummaries.length > 1;
    let conf = 'N/A';
    if (typeof r.top1Probability === 'number' && !Number.isNaN(r.top1Probability)) {
      conf = isMulti ? `${fmtPct(r.top1Probability)} (最低)` : fmtPct(r.top1Probability);
    } else if (r.probabilityStatus && !isCalibratedStatus(r.probabilityStatus)) {
      conf = '不可校准';
    }
    const top2 = r.top3?.[1]
      ? fmtTopEntry(r.top3[1], 1)
      : r.top2Model
        ? `${r.top2Model} (${fmtPct(r.top2Probability)})`
        : r.top3?.length
          ? '不足二名'
          : '-';
    const top3 = r.top3?.[2]
      ? fmtTopEntry(r.top3[2], 2)
      : r.top3Model
        ? `${r.top3Model} (${fmtPct(r.top3Probability)})`
        : r.top3?.length
          ? '不足三名'
          : '-';
    const reqRank = r.requestedModelRank
      ? `#${r.requestedModelRank} (${fmtPct(r.requestedModelProbability)})`
      : '-';
    const samples = r.totalSamples > 0 ? `${r.validSamples}/${r.totalSamples}` : '-';
    const retries = String(r.retriesCount ?? 0);
    const dur = typeof r.durationSeconds === 'number' ? `${r.durationSeconds.toFixed(1)}s` : '-';
    let note = r.status;
    if (r.error) {
      const compactErr = String(r.error).replace(/\|/g, '/').replace(/\s+/g, ' ').slice(0, 90);
      note = `${r.status}: ${compactErr}`;
    }
    return `| \`${r.effort}\` | \`${top1}\` | ${conf} | ${top2} | ${top3} | ${reqRank} | ${samples} | ${retries} | ${dur} | ${note} |`;
  });
  return [...header, ...lines].join('\n');
}

export function formatTop3Section(rows) {
  const sections = [];
  for (const r of rows) {
    const label = r.sourceFile ? `${r.effort} (${path.basename(r.sourceFile)})` : `${r.effort}`;
    const lines = [`### ${r.model} / ${label} 前三名明细`];
    const rounds = Array.isArray(r.roundSummaries) ? r.roundSummaries : [];

    if (rounds.length > 0) {
      for (const rd of rounds) {
        const items = Array.isArray(rd.top3) ? rd.top3 : [];
        const slots = [0, 1, 2].map((idx) => {
          const entry = items[idx];
          if (!entry) return `#${idx + 1} 不足三名`;
          const name = entry.displayName || entry.model || '-';
          const probText =
            entry.calibrated && typeof entry.probability === 'number' ? fmtPct(entry.probability) : '不可校准';
          return `#${idx + 1} ${name} (${probText})`;
        });
        const calibTag = rd.probabilityStatus && !isCalibratedStatus(rd.probabilityStatus) ? ' [不可校准]' : '';
        lines.push(`- R${rd.index}${calibTag}: ${slots.join(' | ')}`);
      }
    } else if (Array.isArray(r.top3) && r.top3.length > 0) {
      const slots = [0, 1, 2].map((idx) => {
        const entry = r.top3[idx];
        if (!entry) return `#${idx + 1} 不足三名`;
        return `#${idx + 1} ${fmtTopEntry(entry, idx)}`;
      });
      lines.push(`- 单轮: ${slots.join(' | ')}`);
    } else {
      lines.push('- 无有效前三名结果');
    }

    if (rounds.length > 1 && Array.isArray(r.top3) && r.top3.length > 0) {
      const compSlots = [0, 1, 2].map((idx) => {
        const entry = r.top3[idx];
        if (!entry) return `#${idx + 1} 不足三名`;
        return `#${idx + 1} ${fmtTopEntry(entry, idx)}`;
      });
      lines.push(`- 综合前三（按模型 ID 全轮同口径均值）: ${compSlots.join(' | ')}`);
      const minText = typeof r.top1MinProbability === 'number' ? fmtPct(r.top1MinProbability) : '不可校准/缺轮';
      lines.push(`- Top-1 跨轮保守最低值（用于判定）: ${minText}`);
    }

    if (Array.isArray(r.rankChanges) && r.rankChanges.length > 0) {
      lines.push(`- 轮间排名变化: ${r.rankChanges.map((c) => `${c.displayName}: ${c.summary}`).join('；')}`);
    }

    if (Array.isArray(r.top3Notes) && r.top3Notes.length > 0) {
      lines.push(`- 备注: ${r.top3Notes.join('；')}`);
    }

    sections.push(lines.join('\n'));
  }
  return sections.join('\n\n');
}

function buildLmfpdArgs(opts) {
  const args = [];
  if (opts.codexCli) {
    args.push('--codex-cli');
    if (opts.codexCliPath) args.push('--codex-cli-path', opts.codexCliPath);
    if (opts.noCodexStrictConfig) args.push('--no-codex-strict-config');
  } else {
    args.push('-b', opts.baseUrl, '-k', opts.apiKey, '-a', opts.api);
    if (opts.serviceTier) args.push('-t', opts.serviceTier);
    if (opts.noStream) args.push('--no-stream');
    if (opts.image) args.push('--image');
    if (opts.tokenizer) args.push('--tokenizer');
  }

  args.push('-m', opts.model);
  if (opts.effort && opts.effort !== 'default') args.push('-e', opts.effort);
  if (opts.repeat) args.push('-n', String(opts.repeat));
  if (opts.parallel) args.push('-p', String(opts.parallel));
  if (opts.count) args.push('--count', String(opts.count));
  if (opts.retries !== undefined && opts.retries !== null) args.push('-r', String(opts.retries));
  if (opts.timeout) args.push('--timeout', String(opts.timeout));
  if (opts.strict) args.push('--strict');
  if (opts.challenges) args.push('--challenges', opts.challenges);
  if (opts.bank) args.push('--bank', opts.bank);
  args.push('--json');
  if (opts.output) args.push('--output', opts.output);
  return args;
}

function runCommandAsync(cmd, args, { env = process.env, timeoutMs = 600_000 } = {}) {
  return new Promise((resolve) => {
    const started = Date.now();
    const child = spawn(cmd, args, { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let killTimer = null;
    const timer =
      Number.isFinite(timeoutMs) && timeoutMs > 0
        ? setTimeout(() => {
            timedOut = true;
            stderr = `${stderr}\nProcess timed out after ${Math.round(timeoutMs / 1000)}s`.trim();
            try {
              child.kill('SIGTERM');
            } catch {
              /* ignore */
            }
            killTimer = setTimeout(() => {
              try {
                child.kill('SIGKILL');
              } catch {
                /* ignore */
              }
            }, 5000);
          }, timeoutMs)
        : null;
    const clearTimers = () => {
      if (timer) clearTimeout(timer);
      if (killTimer) clearTimeout(killTimer);
    };
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      stdout += chunk;
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
    });
    child.on('error', (err) => {
      clearTimers();
      resolve({
        code: 1,
        stdout,
        stderr: `${stderr}\n${err.message}`.trim(),
        durationSeconds: (Date.now() - started) / 1000,
      });
    });
    child.on('close', (code) => {
      clearTimers();
      resolve({
        code: timedOut ? 124 : (code ?? 1),
        stdout,
        stderr,
        durationSeconds: (Date.now() - started) / 1000,
      });
    });
  });
}

async function executeDubiasOnce(opts, env = process.env) {
  const runner = resolveRunner(env);
  const args = [...runner.prefixArgs, ...buildLmfpdArgs(opts)];
  const perRoundSec = Number(opts.timeout) || defaultTimeoutForEffort(opts.effort);
  const roundsCount = Math.max(1, Number(opts.repeat) || 1);
  const wallTimeoutMs = Math.min(1_800_000, Math.max(300_000, perRoundSec * roundsCount * 2000));
  let res = await runCommandAsync(runner.cmd, args, { env, timeoutMs: wallTimeoutMs });

  // Auto-fallback for Codex strict-config rejections
  if (
    res.code !== 0 &&
    opts.codexCli &&
    !opts.noCodexStrictConfig &&
    /unknown codex config field|--no-codex-strict-config|unknown configuration field/i.test(
      `${res.stdout}\n${res.stderr}`
    )
  ) {
    const retryArgs = [...runner.prefixArgs, ...buildLmfpdArgs({ ...opts, noCodexStrictConfig: true })];
    res = await runCommandAsync(runner.cmd, retryArgs, { env, timeoutMs: wallTimeoutMs });
  }

  let report = null;
  if (opts.output) {
    try {
      const text = await readFile(opts.output, 'utf8');
      report = JSON.parse(text);
    } catch {
      // Fall back to stdout JSON if output file wasn't created
    }
  }
  if (!report && res.stdout.trim()) {
    try {
      const startIdx = res.stdout.indexOf('{');
      if (startIdx >= 0) {
        report = JSON.parse(res.stdout.slice(startIdx));
      }
    } catch {
      report = null;
    }
  }

  const errorMsg =
    res.code !== 0 && !report
      ? (res.stderr.trim() || res.stdout.trim() || `lmfpd exited with code ${res.code}`)
      : null;

  return {
    code: res.code,
    durationSeconds: res.durationSeconds,
    stderr: res.stderr,
    report,
    summary: summarizeDetectionReport(report, {
      model: opts.model,
      effort: opts.effort || 'default',
      durationSeconds: res.durationSeconds,
      error: errorMsg,
      sourceFile: opts.output || null,
    }),
  };
}

export function validateApiConfig(opts, env = process.env) {
  if (opts.codexCli) return { ok: true };
  const baseUrl = opts.baseUrl || env.DUBIAS_BASE_URL || env.BASE_URL || env.OPENAI_BASE_URL || '';
  const apiKey = opts.apiKey || env.DUBIAS_API_KEY || env.API_KEY || env.OPENAI_API_KEY || '';
  const model = opts.model || env.DUBIAS_MODEL || env.MODEL || '';
  const missing = [];
  if (!baseUrl) missing.push('DUBIAS_BASE_URL（或 BASE_URL / --baseurl）');
  if (!apiKey) missing.push('DUBIAS_API_KEY（或 API_KEY / --apikey）');
  if (!model) missing.push('DUBIAS_MODEL（或 MODEL / --model）');
  if (missing.length > 0) {
    return {
      ok: false,
      message: [
        '错误：API 模式缺少必需配置：' + missing.join('、'),
        '请通过环境变量或参数提供（切勿在仓库或命令历史中明文提交密钥）：',
        '  export DUBIAS_BASE_URL="https://api.openai.com/v1"',
        '  export DUBIAS_API_KEY="sk-..."',
        '  export DUBIAS_MODEL="gpt-6.3-astra"',
        '  export DUBIAS_PROTOCOL="responses"   # 可选：responses 或 chatcompletion',
        '若要测试本机 Codex CLI（无需 API Key），请改用 --codex-cli 参数。',
      ].join('\n'),
    };
  }
  return {
    ok: true,
    baseUrl,
    apiKey,
    model,
    api: normalizeProtocol(opts.api || env.DUBIAS_PROTOCOL || env.DUBIAS_API, baseUrl),
  };
}

function parseCliArgs(argv) {
  const args = [...argv];
  const command = args[0] && !args[0].startsWith('-') ? args.shift() : 'help';
  const opts = {
    codexCli: false,
    noCodexStrictConfig: false,
    strict: false,
    noStream: false,
    image: false,
    tokenizer: false,
    json: false,
    efforts: 'auto',
    repeat: 1,
    parallel: 3,
    retries: 1,
    levelParallel: 1,
  };
  const positional = [];

  for (let i = 0; i < args.length; i += 1) {
    const a = args[i];
    const next = () => {
      if (i + 1 >= args.length) throw new Error(`参数 ${a} 缺少值`);
      i += 1;
      return args[i];
    };
    switch (a) {
      case '-h':
      case '--help':
        opts.help = true;
        break;
      case '--codex-cli':
        opts.codexCli = true;
        break;
      case '--codex-cli-path':
        opts.codexCli = true;
        opts.codexCliPath = next();
        break;
      case '--no-codex-strict-config':
        opts.noCodexStrictConfig = true;
        break;
      case '-b':
      case '--baseurl':
      case '--base-url':
        opts.baseUrl = next();
        break;
      case '-k':
      case '--apikey':
      case '--api-key':
        opts.apiKey = next();
        break;
      case '-a':
      case '--api':
      case '--protocol':
        opts.api = next();
        break;
      case '-m':
      case '--model':
        opts.model = next();
        break;
      case '-e':
      case '--effort':
        opts.effort = next();
        break;
      case '--efforts':
        opts.efforts = next();
        break;
      case '-n':
      case '--repeat':
        opts.repeat = Number(next());
        break;
      case '-p':
      case '--parallel':
        opts.parallel = Number(next());
        break;
      case '--count':
        opts.count = Number(next());
        break;
      case '-r':
      case '--retries':
        opts.retries = Number(next());
        break;
      case '--timeout':
        opts.timeout = Number(next());
        break;
      case '--level-parallel':
        opts.levelParallel = Math.max(1, Number(next()));
        break;
      case '-t':
      case '--service-tier':
        opts.serviceTier = next();
        break;
      case '-s':
      case '--strict':
        opts.strict = true;
        break;
      case '-ns':
      case '--no-stream':
        opts.noStream = true;
        break;
      case '--image':
        opts.image = true;
        break;
      case '--tokenizer':
        opts.tokenizer = true;
        break;
      case '--challenges':
        opts.challenges = next();
        break;
      case '--bank':
        opts.bank = next();
        break;
      case '-o':
      case '--output':
        opts.output = next();
        break;
      case '--out-dir':
        opts.outDir = next();
        break;
      case '-i':
      case '--input':
        opts.input = next();
        break;
      case '--json':
        opts.json = true;
        break;
      default:
        if (a.startsWith('-')) throw new Error(`未知参数: ${a}`);
        positional.push(a);
    }
  }
  return { command, opts, positional };
}

function printHelp() {
  console.log(`weicoz-model-fingerprint (Dubias / lmfpd 免全局安装封装)

用法:
  node scripts/run_dubias.mjs doctor [--model gpt-6.3-astra] [--json]
  node scripts/run_dubias.mjs detect --codex-cli -m gpt-6.3-astra -e high [-n 1] [--output report.json] [--json]
  node scripts/run_dubias.mjs detect -b URL -k KEY -m MODEL [-a responses|chatcompletion] [-e high] [--tokenizer]
  node scripts/run_dubias.mjs sweep --codex-cli -m gpt-6.3-astra [--efforts auto|low,medium,...] [--out-dir DIR] [--level-parallel 1] [--json]
  node scripts/run_dubias.mjs summarize --input <file-or-dir> [--model gpt-6.3-astra] [--json]

说明:
  - 始终通过 npx -y lmfpd@latest（或 bunx --bun lmfpd@latest）按需运行，无需全局安装。
  - --efforts auto（配合 --codex-cli）自动从本地 Codex models_cache.json 发现该模型全部 supported_reasoning_levels。
  - API 模式支持 responses 与 chatcompletion（及 message/gemini），可通过 DUBIAS_PROTOCOL 或 URL 自动识别。
`);
}

function probeCommand(cmd, args) {
  const res = spawnSync(cmd, args, { encoding: 'utf8', timeout: 8000 });
  if (res.error) return { ok: false, error: res.error.message };
  return {
    ok: res.status === 0,
    output: (res.stdout || res.stderr || '').trim().split('\n')[0] || '',
  };
}

async function cmdDoctor(opts) {
  const model = opts.model || process.env.DUBIAS_MODEL || process.env.MODEL || 'gpt-6.3-astra';
  const nodeVersion = process.versions.node;
  const nodeParsed = parseSemverMajor(nodeVersion);
  const bunProbe = probeCommand('bun', ['--version']);
  const codexBin = opts.codexCliPath || process.env.DUBIAS_CODEX_CLI || process.env.CODEX_CLI || 'codex';
  const codexProbe = probeCommand(codexBin, ['--version']);
  const codexModel = await readCodexModelInfo(model);
  const runner = resolveRunner();

  const report = {
    ok: Boolean((nodeParsed && nodeParsed.major >= 22) || bunProbe.ok),
    runner: { kind: runner.kind, cmd: runner.cmd, prefixArgs: runner.prefixArgs },
    node: { version: `v${nodeVersion}`, meetsRequirement: Boolean(nodeParsed && nodeParsed.major >= 22) },
    bun: bunProbe.ok ? { version: bunProbe.output, available: true } : { available: false },
    codexCli: { bin: codexBin, available: codexProbe.ok, version: codexProbe.output || null },
    codexModelCache: {
      path: codexModel.cachePath,
      modelQueried: model,
      found: codexModel.found,
      defaultEffort: codexModel.info?.defaultEffort || null,
      supportedReasoningLevels: codexModel.info?.efforts || [],
    },
    apiEnvConfigured: {
      baseUrl: Boolean(process.env.DUBIAS_BASE_URL || process.env.BASE_URL || process.env.OPENAI_BASE_URL),
      apiKey: Boolean(process.env.DUBIAS_API_KEY || process.env.API_KEY || process.env.OPENAI_API_KEY),
      protocol: normalizeProtocol(
        process.env.DUBIAS_PROTOCOL || process.env.DUBIAS_API,
        process.env.DUBIAS_BASE_URL || process.env.BASE_URL || process.env.OPENAI_BASE_URL || ''
      ),
    },
  };

  if (opts.json) {
    console.log(JSON.stringify(report, null, 2));
  } else {
    console.log(`Runner: ${report.runner.cmd} ${report.runner.prefixArgs.join(' ')}`.trim());
    console.log(`Node.js: ${report.node.version} (${report.node.meetsRequirement ? 'OK >= 22' : '需要 >= 22'})`);
    console.log(`Bun: ${report.bun.available ? report.bun.version : '未检测到'}`);
    console.log(`Codex CLI: ${report.codexCli.available ? report.codexCli.version : '未检测到'}`);
    console.log(
      `模型 ${model} 缓存推理等级: ${
        report.codexModelCache.supportedReasoningLevels.length > 0
          ? report.codexModelCache.supportedReasoningLevels.join(', ')
          : '未在 models_cache.json 中命中'
      }`
    );
    console.log(
      `API 环境变量: baseUrl=${report.apiEnvConfigured.baseUrl ? '已配置' : '未配置'}, apiKey=${report.apiEnvConfigured.apiKey ? '已配置' : '未配置'}, protocol=${report.apiEnvConfigured.protocol}`
    );
  }
  process.exitCode = report.ok ? 0 : 1;
}

async function cmdDetect(opts) {
  const apiCheck = validateApiConfig(opts);
  if (!apiCheck.ok) {
    console.error(apiCheck.message);
    process.exitCode = 2;
    return;
  }
  const runOpts = {
    ...opts,
    model: opts.codexCli ? opts.model || process.env.DUBIAS_MODEL || process.env.MODEL || 'gpt-6.3-astra' : apiCheck.model,
    baseUrl: apiCheck.baseUrl,
    apiKey: apiCheck.apiKey,
    api: apiCheck.api,
    codexCliPath: opts.codexCliPath || process.env.DUBIAS_CODEX_CLI || process.env.CODEX_CLI,
    timeout: opts.timeout || defaultTimeoutForEffort(opts.effort),
  };

  if (runOpts.output) {
    await mkdir(path.dirname(path.resolve(runOpts.output)), { recursive: true });
  }

  const result = await executeDubiasOnce(runOpts);
  if (opts.json) {
    console.log(JSON.stringify(result.summary, null, 2));
  } else {
    console.log(formatMarkdownTable([result.summary]));
    const top3Text = formatTop3Section([result.summary]);
    if (top3Text) {
      console.log(`\n${top3Text}`);
    }
    if (result.summary.sampleHeads.length > 0) {
      console.log(`\n样本开头数字: ${result.summary.sampleHeads.map((h, i) => `#${i + 1}[${h}]`).join(' · ')}`);
    }
    if (runOpts.output) {
      console.log(`完整报告: ${path.resolve(runOpts.output)}`);
    }
  }
  if (result.code !== 0 && result.summary.flags.includes('ERROR')) {
    process.exitCode = 1;
  }
}

async function cmdSweep(opts) {
  const apiCheck = validateApiConfig(opts);
  if (!apiCheck.ok) {
    console.error(apiCheck.message);
    process.exitCode = 2;
    return;
  }

  const model = opts.codexCli
    ? opts.model || process.env.DUBIAS_MODEL || process.env.MODEL || 'gpt-6.3-astra'
    : apiCheck.model;

  let efforts = [];
  if (!opts.efforts || opts.efforts === 'auto') {
    if (opts.codexCli) {
      const cached = await readCodexModelInfo(model);
      efforts = cached.info?.efforts?.length ? cached.info.efforts : [...DEFAULT_EFFORTS_FALLBACK];
    } else {
      efforts = [...DEFAULT_EFFORTS_FALLBACK];
    }
  } else {
    efforts = opts.efforts
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
  }

  const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  const baseOut =
    opts.outDir ||
    process.env.DUBIAS_OUTPUT_DIR ||
    (process.env.WEICOZ_OUTPUT_ROOT
      ? path.join(process.env.WEICOZ_OUTPUT_ROOT, 'dubias-reports', `${normalizeModelSlug(model)}-${ts}`)
      : path.resolve(`dubias-${normalizeModelSlug(model)}-${ts}`));
  await mkdir(baseOut, { recursive: true });

  console.error(`[dubias-sweep] model=${model} efforts=[${efforts.join(', ')}] levelParallel=${opts.levelParallel} outDir=${baseOut}`);

  const results = new Array(efforts.length);
  let cursor = 0;

  const worker = async () => {
    while (cursor < efforts.length) {
      const idx = cursor;
      cursor += 1;
      const effort = efforts[idx];
      const outPath = path.join(baseOut, `${effort}.json`);
      const timeoutSec = opts.timeout || defaultTimeoutForEffort(effort);
      console.error(`[dubias-sweep] (${idx + 1}/${efforts.length}) start effort=${effort} timeout=${timeoutSec}s`);
      const res = await executeDubiasOnce({
        ...opts,
        model,
        effort,
        baseUrl: apiCheck.baseUrl,
        apiKey: apiCheck.apiKey,
        api: apiCheck.api,
        codexCliPath: opts.codexCliPath || process.env.DUBIAS_CODEX_CLI || process.env.CODEX_CLI,
        timeout: timeoutSec,
        output: outPath,
      });
      results[idx] = res.summary;
      console.error(
        `[dubias-sweep] (${idx + 1}/${efforts.length}) done effort=${effort} -> ${res.summary.top1Model || 'ERR'} (${fmtPct(res.summary.top1Probability)}) [${res.summary.status}] in ${res.durationSeconds.toFixed(1)}s`
      );
    }
  };

  const concurrency = Math.min(opts.levelParallel, efforts.length);
  await Promise.all(Array.from({ length: concurrency }, worker));

  const mdTable = formatMarkdownTable(results);
  const top3Text = formatTop3Section(results);
  const payload = {
    schema: 'weicoz-dubias-sweep-v1',
    created_at: new Date().toISOString(),
    model,
    transport: opts.codexCli ? 'codex-cli' : 'api',
    efforts,
    outDir: baseOut,
    results,
  };

  await writeFile(path.join(baseOut, 'summary.json'), `${JSON.stringify(payload, null, 2)}\n`, 'utf8');
  await writeFile(
    path.join(baseOut, 'summary.md'),
    `# Dubias 推理等级指纹测试汇总 (${model})\n\n${mdTable}\n\n${top3Text}\n`,
    'utf8'
  );

  if (opts.json) {
    console.log(JSON.stringify(payload, null, 2));
  } else {
    console.log(mdTable);
    if (top3Text) {
      console.log(`\n${top3Text}`);
    }
    console.log(`\n汇总文件: ${path.join(baseOut, 'summary.json')}`);
  }
}

async function cmdSummarize(opts, positional) {
  const target = opts.input || positional[0];
  if (!target) {
    console.error('错误：summarize 需要 --input <文件或目录>');
    process.exitCode = 2;
    return;
  }
  const resolved = path.resolve(target);
  const st = await stat(resolved);
  const files = [];
  if (st.isDirectory()) {
    const entries = await readdir(resolved);
    for (const name of entries.sort()) {
      if (name.endsWith('.json') && name !== 'summary.json') {
        files.push(path.join(resolved, name));
      }
    }
  } else {
    files.push(resolved);
  }

  const summaries = [];
  for (const file of files) {
    try {
      const data = JSON.parse(await readFile(file, 'utf8'));
      if (data.schema === 'fpd-detection-batch-v1' && Array.isArray(data.results)) {
        for (const item of data.results) {
          summaries.push(summarizeDetectionReport(item, { model: opts.model, sourceFile: file }));
        }
      } else if (data.schema === 'fpd-detection-v1' || data.rounds || data.analysis) {
        const inferredEffort = path.basename(file, '.json');
        summaries.push(
          summarizeDetectionReport(data, {
            model: opts.model,
            effort: data.request?.effort || inferredEffort,
            sourceFile: file,
          })
        );
      }
    } catch (err) {
      summaries.push(
        summarizeDetectionReport(null, {
          model: opts.model || 'unknown',
          effort: path.basename(file, '.json'),
          error: err.message,
          sourceFile: file,
        })
      );
    }
  }

  if (opts.json) {
    console.log(JSON.stringify({ count: summaries.length, results: summaries }, null, 2));
  } else {
    console.log(formatMarkdownTable(summaries));
    const top3Text = formatTop3Section(summaries);
    if (top3Text) {
      console.log(`\n${top3Text}`);
    }
  }
}

async function main() {
  try {
    const { command, opts, positional } = parseCliArgs(process.argv.slice(2));
    if (opts.help || command === 'help') {
      printHelp();
      return;
    }
    if (command === 'doctor') {
      await cmdDoctor(opts);
    } else if (command === 'detect') {
      await cmdDetect(opts);
    } else if (command === 'sweep') {
      await cmdSweep(opts);
    } else if (command === 'summarize') {
      await cmdSummarize(opts, positional);
    } else {
      console.error(`未知子命令: ${command}`);
      printHelp();
      process.exitCode = 2;
    }
  } catch (err) {
    console.error(`执行失败: ${err?.message || err}`);
    process.exitCode = 1;
  }
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;
  }
}
if (isMainModule()) {
  await main();
}
