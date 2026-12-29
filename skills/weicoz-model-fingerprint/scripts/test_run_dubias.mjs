import test from 'node:test';
import assert from 'node:assert/strict';
import {
  extractCodexReasoningLevels,
  formatMarkdownTable,
  formatTop3Section,
  normalizeProtocol,
  summarizeDetectionReport,
  validateApiConfig,
} from './run_dubias.mjs';

test('normalizeProtocol handles explicit aliases and URL auto-detection', () => {
  assert.equal(normalizeProtocol('chat'), 'chatcompletion');
  assert.equal(normalizeProtocol('cc'), 'chatcompletion');
  assert.equal(normalizeProtocol('respond'), 'responses');
  assert.equal(normalizeProtocol('', 'https://api.example.com/v1/chat/completions'), 'chatcompletion');
  assert.equal(normalizeProtocol('', 'https://api.example.com/v1/responses'), 'responses');
  assert.equal(normalizeProtocol('', 'https://api.example.com/v1'), 'responses');
});

test('extractCodexReasoningLevels parses models_cache structure', () => {
  const mockCache = {
    models: [
      {
        slug: 'gpt-6.3-astra',
        display_name: 'GPT-6.3-Astra',
        default_reasoning_level: 'medium',
        supported_reasoning_levels: [
          { effort: 'low' },
          { effort: 'medium' },
          { effort: 'high' },
          { effort: 'xhigh' },
          { effort: 'max' },
          { effort: 'ultra' },
          { effort: 'persistent' },
        ],
      },
    ],
  };
  const info = extractCodexReasoningLevels(mockCache, 'gpt-6.3-astra');
  assert.ok(info);
  assert.equal(info.defaultEffort, 'medium');
  assert.deepEqual(info.efforts, ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent']);
  assert.equal(extractCodexReasoningLevels(mockCache, 'nonexistent-model'), null);
});

test('summarizeDetectionReport flags MISMATCH and computes requested model rank', () => {
  const mockReport = {
    schema: 'fpd-detection-v1',
    request: { transport: 'codex-cli', model: 'gpt-6.3-astra', effort: 'low' },
    bank: { models: 90 },
    requested_rounds: 1,
    completed_rounds: 1,
    rounds: [
      {
        index: 1,
        samples: [
          { state: 'truncated', text: '247, 18, 331, 92', previousAttempts: [{ error: 'Timed out' }] },
          { state: 'complete', text: '47, 312, 168, 5' },
          { state: 'complete', text: '287, 14, 331, 76' },
        ],
        analysis: {
          prediction: 'gpt-5.6-luna',
          prediction_name: 'gpt-5.6-luna',
          probability: 0.9999,
          probability_status: 'reference_calibrated',
          results: [
            { model: 'gpt-5.6-luna', display_name: 'gpt-5.6-luna', probability: 0.9999, score: 4.3 },
            { model: 'gpt-6-luna', display_name: 'gpt-6-luna', probability: 0.0001, score: 2.1 },
            { model: 'gpt-6.3-astra', display_name: 'gpt-6.3-astra', probability: 0.00001, score: 0.9 },
          ],
        },
      },
    ],
  };
  const s = summarizeDetectionReport(mockReport, { durationSeconds: 42.5 });
  assert.equal(s.top1Model, 'gpt-5.6-luna');
  assert.equal(s.top2Model, 'gpt-6-luna');
  assert.equal(s.top3Model, 'gpt-6.3-astra');
  assert.equal(s.top3.length, 3);
  assert.equal(s.top3Basis, 'single_round');
  assert.equal(s.requestedModelRank, 3);
  assert.equal(s.validSamples, 3);
  assert.equal(s.totalSamples, 3);
  assert.equal(s.retriesCount, 1);
  assert.deepEqual(s.flags, ['MISMATCH']);
  assert.equal(s.sampleHeads[0], '247, 18, 331');

  const md = formatMarkdownTable([s]);
  assert.match(md, /Top-3/);
  assert.match(md, /gpt-5\.6-luna/);
  assert.match(md, /gpt-6-luna \(0\.01%\)/);
  assert.match(md, /gpt-6\.3-astra \(0\.00%\)/);
  assert.match(md, /#3/);

  const detail = formatTop3Section([s]);
  assert.match(detail, /R1: #1 gpt-5\.6-luna \(99\.99%\) \| #2 gpt-6-luna \(0\.01%\) \| #3 gpt-6\.3-astra \(0\.00%\)/);
});

test('summarizeDetectionReport flags LOW_CONFIDENCE when below 75%', () => {
  const mockReport = {
    schema: 'fpd-detection-v1',
    request: { transport: 'codex-cli', model: 'gpt-6.3-astra', effort: 'xhigh' },
    rounds: [
      {
        index: 1,
        samples: [
          { state: 'complete', text: '247, 83, 316' },
          { state: 'complete', text: '247, 83, 316' },
          { state: 'complete', text: '12, 99, 204' },
        ],
        analysis: {
          prediction: 'gpt-6.3-astra',
          prediction_name: 'gpt-6.3-astra',
          probability: 0.62,
          probability_status: 'reference_calibrated',
          results: [
            { model: 'gpt-6.3-astra', display_name: 'gpt-6.3-astra', probability: 0.62, score: 3.1 },
            { model: 'gpt-6.2-astra', display_name: 'gpt-6.2-astra', probability: 0.35, score: 2.7 },
          ],
        },
      },
    ],
  };
  const s = summarizeDetectionReport(mockReport);
  assert.deepEqual(s.flags, ['LOW_CONFIDENCE']);
  assert.equal(s.requestedModelRank, 1);
});

test('validateApiConfig fails gracefully with instructions when env is missing', () => {
  const res = validateApiConfig({ codexCli: false }, {});
  assert.equal(res.ok, false);
  assert.match(res.message, /DUBIAS_BASE_URL/);
  assert.match(res.message, /--codex-cli/);
});

test('summarizeDetectionReport guards multi-round outlier, earlier NOT_MODEL, per-round PARTIAL, and REQUEST_MISMATCH', () => {
  // Single-round outlier (0.99 once) must NOT beat 3-round stable winner (0.80 x 3)
  const multi = {
    schema: 'fpd-detection-v1',
    created_at: '2026-12-28T01:00:00Z',
    request: { transport: 'codex-cli', model: 'gpt-6.3-astra', effort: 'high' },
    requested_rounds: 3,
    completed_rounds: 3,
    rounds: [
      {
        index: 1,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          decision: 'not_model',
          probability_status: 'reference_calibrated',
          results: [
            { model: 'gpt-6.3-astra', display_name: 'GPT-6.3 Astra (Preview)', probability: 0.80, score: 3.1 },
            { model: 'gpt-outlier', display_name: 'gpt-outlier', probability: 0.99, score: 4.9 },
          ],
        },
      },
      {
        index: 2,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [{ model: 'gpt-6.3-astra', display_name: 'GPT-6.3 Astra (Preview)', probability: 0.85, score: 3.2 }],
        },
      },
      {
        index: 3,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [{ model: 'gpt-6.3-astra', display_name: 'GPT-6.3 Astra (Preview)', probability: 0.78, score: 3.0 }],
        },
      },
    ],
  };
  const s = summarizeDetectionReport(multi, { model: 'gpt-6.3-astra', effort: 'high' });
  assert.equal(s.top1ModelId, 'gpt-6.3-astra');
  assert.equal(s.top1Votes, 3);
  assert.equal(s.top1Probability, 0.78); // conservative min across 3 rounds
  assert.ok(s.flags.includes('NOT_MODEL')); // earlier round NOT_MODEL preserved!
  assert.equal(s.flags.includes('MISMATCH'), false); // matched via top1ModelId despite display_name suffix

  // 3 rounds with 1 valid sample each must flag PARTIAL (cannot sum to 3 to bypass per-round threshold)
  const partial3 = {
    schema: 'fpd-detection-v1',
    request: { model: 'gpt-6.3-astra', effort: 'high' },
    requested_rounds: 3,
    completed_rounds: 3,
    rounds: [1, 2, 3].map((index) => ({
      index,
      samples: [{ state: 'complete' }, { state: 'truncated' }, { state: 'error' }],
      analysis: {
        probability_status: 'unavailable',
        results: [{ model: 'gpt-6.3-astra', display_name: 'gpt-6.3-astra', probability: 0.9, score: 3 }],
      },
    })),
  };
  const sp = summarizeDetectionReport(partial3, { model: 'gpt-6.3-astra', effort: 'medium' });
  assert.equal(sp.minRoundValidSamples, 1);
  assert.equal(sp.top1Probability, null); // uncalibrated round must NOT expose raw probability as calibrated confidence
  assert.ok(sp.flags.includes('PARTIAL'));
  assert.ok(sp.flags.includes('REQUEST_MISMATCH')); // effort high in report vs medium override
});

test('multi-round rank changes, same-basis mean, independent low-confidence min, and no zero-fill', () => {
  const report = {
    schema: 'fpd-detection-v1',
    request: { model: 'model-a', effort: 'high' },
    requested_rounds: 3,
    completed_rounds: 3,
    rounds: [
      {
        index: 1,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [
            { model: 'model-a', display_name: 'Model A', probability: 0.65, score: 3.4 },
            { model: 'model-b', display_name: 'Model B', probability: 0.30, score: 3.1 },
            { model: 'model-c', display_name: 'Model C', probability: 0.03, score: 2.5 },
            { model: 'model-d', display_name: 'Model D', probability: 0.02, score: 2.4 },
          ],
        },
      },
      {
        index: 2,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [
            { model: 'model-a', display_name: 'Model A', probability: 0.90, score: 4.0 },
            { model: 'model-b', display_name: 'Model B', probability: 0.06, score: 3.0 },
            { model: 'model-d', display_name: 'Model D', probability: 0.03, score: 2.6 },
            { model: 'model-c', display_name: 'Model C', probability: 0.01, score: 2.2 },
          ],
        },
      },
      {
        index: 3,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [
            { model: 'model-a', display_name: 'Model A', probability: 0.99, score: 4.3 },
            { model: 'model-b', display_name: 'Model B', probability: 0.005, score: 2.8 },
            { model: 'model-d', display_name: 'Model D', probability: 0.004, score: 2.5 },
            { model: 'model-c', display_name: 'Model C', probability: 0.001, score: 2.1 },
          ],
        },
      },
    ],
  };

  const s = summarizeDetectionReport(report);
  assert.equal(s.top3Basis, 'multi_round_same_basis_mean');
  assert.ok(s.flags.includes('LOW_CONFIDENCE')); // min 0.65 < 0.75 even though mean is ~0.8467
  assert.equal(s.top1Probability, 0.65);
  assert.equal(s.top1MinProbability, 0.65);
  assert.ok(Math.abs(s.top1MeanProbability - (0.65 + 0.90 + 0.99) / 3) < 1e-12);
  assert.equal(s.top2ModelId, 'model-b');
  assert.ok(Math.abs(s.top2Probability - (0.30 + 0.06 + 0.005) / 3) < 1e-12);
  assert.equal(s.top3ModelId, 'model-d'); // (0.02 + 0.03 + 0.004) / 3 = 0.018 > model-c (0.041 / 3 = 0.01367)
  assert.ok(Math.abs(s.top3Probability - (0.02 + 0.03 + 0.004) / 3) < 1e-12);

  // Per-round raw top-3 must preserve R1 #3 = Model C, R2/R3 #3 = Model D
  assert.equal(s.roundSummaries[0].top3[2].modelId, 'model-c');
  assert.equal(s.roundSummaries[1].top3[2].modelId, 'model-d');
  assert.equal(s.roundSummaries[2].top3[2].modelId, 'model-d');

  // Rank changes must capture both Model C and Model D swaps
  const cChange = s.rankChanges.find((c) => c.model === 'model-c');
  const dChange = s.rankChanges.find((c) => c.model === 'model-d');
  assert.equal(cChange?.summary, 'R1 #3 → R2 #4 → R3 #4');
  assert.equal(dChange?.summary, 'R1 #4 → R2 #3 → R3 #3');

  const text = formatTop3Section([s]);
  assert.match(text, /R1: #1 Model A \(65\.00%\) \| #2 Model B \(30\.00%\) \| #3 Model C \(3\.00%\)/);
  assert.match(text, /R2: #1 Model A \(90\.00%\) \| #2 Model B \(6\.00%\) \| #3 Model D \(3\.00%\)/);
  assert.match(text, /综合前三（按模型 ID 全轮同口径均值）/);
  assert.match(text, /Top-1 跨轮保守最低值（用于判定）: 65\.00%/);
  assert.match(text, /轮间排名变化/);
});

test('missing round candidates are not zero-filled and never produce mixed-denominator means', () => {
  const report = {
    schema: 'fpd-detection-v1',
    request: { model: 'model-a', effort: 'high' },
    requested_rounds: 3,
    completed_rounds: 3,
    rounds: [
      {
        index: 1,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [
            { model: 'model-a', display_name: 'Model A', probability: 0.80, score: 3.1 },
            { model: 'model-only-r1', display_name: 'Only R1', probability: 0.20, score: 2.0 },
          ],
        },
      },
      {
        index: 2,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [{ model: 'model-a', display_name: 'Model A', probability: 0.85, score: 3.2 }],
        },
      },
      {
        index: 3,
        samples: [{ state: 'complete' }, { state: 'complete' }, { state: 'complete' }],
        analysis: {
          probability_status: 'reference_calibrated',
          results: [{ model: 'model-a', display_name: 'Model A', probability: 0.90, score: 3.3 }],
        },
      },
    ],
  };

  const s = summarizeDetectionReport(report);
  assert.equal(s.top3.length, 2);
  const onlyR1 = s.top3[1];
  assert.equal(onlyR1.modelId, 'model-only-r1');
  assert.equal(onlyR1.probability, null); // NOT 0.20/3 and NOT 0.20!
  assert.equal(onlyR1.probabilityBasis, 'incomplete_rounds');
  assert.equal(onlyR1.calibratedRounds, 1);
  assert.equal(onlyR1.missingRounds, 2);
  assert.equal(s.top2Margin, null); // cannot subtract incomplete top2 from top1 min
  assert.ok(s.top3Notes.some((n) => n.includes('不足三名')));
  assert.ok(s.top3Notes.some((n) => n.includes('禁止缺失补零')));

  const md = formatMarkdownTable([s]);
  assert.match(md, /缺轮 1\/3，不补零/);
  assert.match(md, /不足三名/);
});

test('uncalibrated single-round report with fewer than 3 candidates never treats score as confidence', () => {
  const report = {
    schema: 'fpd-detection-v1',
    request: { model: 'model-a', effort: 'medium' },
    rounds: [
      {
        index: 1,
        samples: [{ state: 'complete' }, { state: 'truncated' }],
        analysis: {
          decision: 'partial',
          probability_status: 'unavailable',
          results: [
            { model: 'model-a', display_name: 'Model A', probability: null, score: 4.5 },
            { model: 'model-b', display_name: 'Model B', probability: null, score: 2.1 },
          ],
        },
      },
    ],
  };

  const s = summarizeDetectionReport(report);
  assert.equal(s.top1Probability, null);
  assert.equal(s.top2Probability, null);
  assert.equal(s.top3Probability, null);
  assert.equal(s.top3.length, 2);
  assert.equal(s.top3[0].calibrated, false);
  assert.equal(s.top3[1].calibrated, false);
  assert.ok(s.top3Notes.some((n) => n.includes('不可校准')));
  assert.ok(s.top3Notes.some((n) => n.includes('不足三名')));

  const detail = formatTop3Section([s]);
  assert.match(detail, /#1 Model A \(不可校准\)/);
  assert.match(detail, /#2 Model B \(不可校准\)/);
  assert.match(detail, /#3 不足三名/);
});
