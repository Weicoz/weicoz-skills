import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import {
  buildStarterMap,
  validateLogicMap,
  analyzeImpact,
  renderIndexMarkdown,
} from './logic_map.mjs';

const SCRIPT_PATH = path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'logic_map.mjs');

function makeTempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'weicoz-logic-map-'));
}

test('starter map passes validation cleanly and renders all 6 layers', () => {
  const starter = buildStarterMap('demo-product', '2026-12-19');
  const res = validateLogicMap(starter, { indexMdExists: true });
  assert.equal(res.ok, true);
  assert.equal(res.errors.length, 0);
  assert.equal(res.warnings.length, 0);
  assert.equal(res.stats.total_nodes, 11);

  const md = renderIndexMarkdown(starter);
  assert.match(md, /# Logic Map Index — demo-product/);
  assert.match(md, /L1 能力目标层/);
  assert.match(md, /L6 约束验钞机层/);
  assert.match(md, /`RULE-002`/);
});

test('validator catches duplicate IDs, dangling refs, wrong rule types, self-loops, and uncovered core nodes', () => {
  const broken = {
    schema_version: 1,
    project: 'broken-app',
    updated_at: '2026-12-19',
    nodes: [
      { id: 'API-001', type: 'API', title: 'A', summary: 'S', depends_on: ['API-001', 'STORE-999'], rules: ['PAGE-001'], tests: [] },
      { id: 'API-001', type: 'API', title: 'Dup', summary: 'S', depends_on: [], rules: [], tests: [] },
      { id: 'PAGE-001', type: 'PAGE', title: 'Home', summary: 'Home', depends_on: [], rules: [], tests: [] },
      { id: 'ACT-001', type: 'ACT', title: 'Uncovered', summary: 'No rule/test', depends_on: [], rules: [], tests: [] },
    ],
  };

  const res = validateLogicMap(broken, { indexMdExists: false });
  assert.equal(res.ok, false);
  const codes = new Set(res.errors.map((e) => e.code));
  assert.ok(codes.has('DUPLICATE_NODE_ID'));
  assert.ok(codes.has('SELF_DEPENDENCY'));
  assert.ok(codes.has('DANGLING_DEPENDENCY'));
  assert.ok(codes.has('WRONG_RULE_TYPE'));
  assert.ok(codes.has('UNCOVERED_CORE_NODE'));
  assert.equal(res.warnings[0]?.code, 'MISSING_INDEX_MD');
});

test('impact analysis computes transitive upstream callers, downstream dependencies, rules, and tests', () => {
  const starter = buildStarterMap('demo-product', '2026-12-19');
  const impact = analyzeImpact(starter, ['API-002']);
  assert.equal(impact.ok, true);

  const upstreamIds = impact.upstream_callers.map((n) => n.id);
  const downstreamIds = impact.downstream_dependencies.map((n) => n.id);
  const ruleIds = impact.must_preserve_rules.map((n) => n.id);
  const testIds = impact.must_run_tests.map((n) => n.id);

  assert.ok(upstreamIds.includes('FLOW-001'));
  assert.ok(upstreamIds.includes('CAP-001'));
  assert.ok(upstreamIds.includes('PAGE-001'));
  assert.ok(downstreamIds.includes('STORE-001'));
  assert.ok(ruleIds.includes('RULE-002'));
  assert.ok(testIds.includes('TEST-001'));
});

test('CLI end-to-end: init -> validate -> impact -> render', () => {
  const dir = makeTempDir();
  try {
    const initOut = JSON.parse(execFileSync(process.execPath, [SCRIPT_PATH, 'init', '--dir', dir, '--project', 'cli-demo'], { encoding: 'utf8' }));
    assert.equal(initOut.status, 'INITIALIZED');
    assert.ok(fs.existsSync(path.join(dir, 'docs', 'logic-map', 'map.json')));
    assert.ok(fs.existsSync(path.join(dir, 'docs', 'logic-map', 'INDEX.md')));

    const valOut = JSON.parse(execFileSync(process.execPath, [SCRIPT_PATH, 'validate', '--dir', dir, '--strict-exit'], { encoding: 'utf8' }));
    assert.equal(valOut.ok, true);

    const impactHuman = execFileSync(process.execPath, [SCRIPT_PATH, 'impact', '--dir', dir, '--node', 'FLOW-001', '--human'], { encoding: 'utf8' });
    assert.match(impactHuman, /改前 4 问影响面门禁/);
    assert.match(impactHuman, /RULE-002/);
    assert.match(impactHuman, /TEST-001/);

    const renderOut = JSON.parse(execFileSync(process.execPath, [SCRIPT_PATH, 'render', '--dir', dir], { encoding: 'utf8' }));
    assert.equal(renderOut.status, 'RENDERED');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
