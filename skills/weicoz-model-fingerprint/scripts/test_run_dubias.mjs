import test from 'node:test';
import assert from 'node:assert/strict';
import {
  extractCodexReasoningLevels,
  formatMarkdownTable,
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
  assert.equal(s.requestedModelRank, 3);
  assert.equal(s.validSamples, 3);
  assert.equal(s.totalSamples, 3);
  assert.equal(s.retriesCount, 1);
  assert.deepEqual(s.flags, ['MISMATCH']);
  assert.equal(s.sampleHeads[0], '247, 18, 331');

  const md = formatMarkdownTable([s]);
  assert.match(md, /gpt-5\.6-luna/);
  assert.match(md, /#3/);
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
  assert.ok(sp.flags.includes('PARTIAL'));
  assert.ok(sp.flags.includes('REQUEST_MISMATCH')); // effort high in report vs medium override
});
