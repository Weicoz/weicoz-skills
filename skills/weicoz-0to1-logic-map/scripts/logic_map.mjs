#!/usr/bin/env node
/**
 * 0→1 AI 编程防改坏逻辑地图确定性工具（零外部依赖）
 * 子命令：init | validate | impact | render
 */
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

export const NODE_TYPES = ['CAP', 'PAGE', 'UI', 'ACT', 'FLOW', 'API', 'STORE', 'RULE', 'TEST'];
export const CORE_COVERAGE_TYPES = new Set(['CAP', 'ACT', 'FLOW', 'API']);

export const LAYER_GROUPS = [
  { key: 'L1', title: 'L1 能力目标层 (CAP)', types: ['CAP'] },
  { key: 'L2', title: 'L2 页面路由层 (PAGE)', types: ['PAGE'] },
  { key: 'L3', title: 'L3 交互动作层 (UI / ACT)', types: ['UI', 'ACT'] },
  { key: 'L4', title: 'L4 业务流程层 (FLOW)', types: ['FLOW'] },
  { key: 'L5', title: 'L5 接口存储层 (API / STORE)', types: ['API', 'STORE'] },
  { key: 'L6', title: 'L6 约束验钞机层 (RULE / TEST)', types: ['RULE', 'TEST'] },
];

const ID_PATTERN = /^(CAP|PAGE|UI|ACT|FLOW|API|STORE|RULE|TEST)-[0-9]{3,}$/;
const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

export function getMapPaths(projectDir) {
  const dir = path.resolve(projectDir);
  const mapDir = path.join(dir, 'docs', 'logic-map');
  return {
    projectDir: dir,
    mapDir,
    mapJsonPath: path.join(mapDir, 'map.json'),
    indexMdPath: path.join(mapDir, 'INDEX.md'),
  };
}

export function buildStarterMap(projectName = 'my-0to1-app', dateStr = todayIso()) {
  return {
    schema_version: 1,
    project: projectName,
    updated_at: dateStr,
    nodes: [
      {
        id: 'CAP-001',
        type: 'CAP',
        title: '核心任务免费预览与付费解锁',
        summary: '访客通过一键示例或上传文件获得首张结果，付费解锁完整导出',
        files: [],
        depends_on: ['FLOW-001'],
        rules: ['RULE-001', 'RULE-002'],
        tests: ['TEST-001'],
      },
      {
        id: 'PAGE-001',
        type: 'PAGE',
        title: '主落地页与核心工具页',
        summary: '承载 8 秒价值主张、一键脱敏示例卡与结果预览区',
        files: [],
        depends_on: ['UI-001'],
        rules: [],
        tests: [],
      },
      {
        id: 'UI-001',
        type: 'UI',
        title: '脱敏示例卡与付费墙弹窗',
        summary: '提供免上传示例体验并在解锁节点弹出三行极简定价卡',
        files: [],
        depends_on: ['ACT-001'],
        rules: ['RULE-001'],
        tests: [],
      },
      {
        id: 'ACT-001',
        type: 'ACT',
        title: '触发核心处理或发起结账',
        summary: '校验限流后调用核心处理，或在解锁时跳转 MoR 结账页',
        files: [],
        depends_on: ['FLOW-001'],
        rules: ['RULE-001', 'RULE-002'],
        tests: ['TEST-001'],
      },
      {
        id: 'FLOW-001',
        type: 'FLOW',
        title: '输入保留 → 核心处理 → Webhook 验签发货主链',
        summary: '串联输入状态保留、后端校验、支付回调验签与额度入账',
        files: [],
        depends_on: ['API-001', 'API-002', 'STORE-001'],
        rules: ['RULE-001', 'RULE-002'],
        tests: ['TEST-001'],
      },
      {
        id: 'API-001',
        type: 'API',
        title: '核心处理与预扣费接口',
        summary: '先鉴权与四维限流并原子预扣额度，再调用下游引擎',
        files: [],
        depends_on: ['STORE-001'],
        rules: ['RULE-002'],
        tests: ['TEST-001'],
      },
      {
        id: 'API-002',
        type: 'API',
        title: '支付 Webhook 验签发货接口',
        summary: '后端校验 Webhook Secret 与事件类型并按订单号幂等入账',
        files: [],
        depends_on: ['STORE-001'],
        rules: ['RULE-002'],
        tests: ['TEST-001'],
      },
      {
        id: 'STORE-001',
        type: 'STORE',
        title: '用户额度与支付幂等账本',
        summary: '按订单唯一键防重放双扣，并与开发环境物理隔离',
        files: [],
        depends_on: [],
        rules: ['RULE-002'],
        tests: [],
      },
      {
        id: 'RULE-001',
        type: 'RULE',
        title: '登录不丢失已填/已传输入内容',
        summary: '触发 OAuth 或邮箱登录后必须保留用户原有任务输入状态',
        files: [],
        depends_on: [],
        rules: [],
        tests: [],
      },
      {
        id: 'RULE-002',
        type: 'RULE',
        title: '严禁前端 /success 开权与未鉴权调用外部 API',
        summary: '所有付款权益必须走后端 Webhook 验签+查单兜底，推理入口必须先鉴权预扣费',
        files: [],
        depends_on: [],
        rules: [],
        tests: [],
      },
      {
        id: 'TEST-001',
        type: 'TEST',
        title: '核心链路与 Webhook 幂等回归测试',
        summary: '验证核心处理、限流拦截、Webhook 验签及重复回调不双发额度',
        files: [],
        depends_on: [],
        rules: [],
        tests: [],
      },
    ],
  };
}

export function validateLogicMap(mapData, options = {}) {
  const errors = [];
  const warnings = [];

  if (!mapData || typeof mapData !== 'object' || Array.isArray(mapData)) {
    return { ok: false, errors: [{ code: 'INVALID_ROOT', message: 'map.json 根节点必须为对象' }], warnings, stats: null };
  }
  if (mapData.schema_version !== 1) {
    errors.push({ code: 'INVALID_SCHEMA_VERSION', message: 'schema_version 必须为整数 1' });
  }
  if (typeof mapData.project !== 'string' || !mapData.project.trim()) {
    errors.push({ code: 'MISSING_PROJECT', message: 'project 字段必须为非空字符串' });
  }
  if (typeof mapData.updated_at !== 'string' || !DATE_PATTERN.test(mapData.updated_at)) {
    errors.push({ code: 'INVALID_UPDATED_AT', message: 'updated_at 必须为 YYYY-MM-DD 格式' });
  }
  if (!Array.isArray(mapData.nodes) || mapData.nodes.length === 0) {
    errors.push({ code: 'EMPTY_NODES', message: 'nodes 必须为非空数组' });
    return { ok: false, errors, warnings, stats: null };
  }

  const byId = new Map();
  const typeCounts = Object.fromEntries(NODE_TYPES.map((t) => [t, 0]));

  for (let i = 0; i < mapData.nodes.length; i += 1) {
    const node = mapData.nodes[i];
    const loc = `nodes[${i}]`;
    if (!node || typeof node !== 'object' || Array.isArray(node)) {
      errors.push({ code: 'INVALID_NODE', message: `${loc} 必须为对象` });
      continue;
    }
    const { id, type, title, summary } = node;
    if (typeof type !== 'string' || !NODE_TYPES.includes(type)) {
      errors.push({ code: 'INVALID_NODE_TYPE', node_id: id ?? null, message: `${loc} type 非法: ${String(type)}` });
    }
    if (typeof id !== 'string' || !ID_PATTERN.test(id)) {
      errors.push({ code: 'INVALID_NODE_ID', node_id: id ?? null, message: `${loc} id 格式非法（须为 TYPE-001）: ${String(id)}` });
    } else {
      const prefix = id.split('-')[0];
      if (typeof type === 'string' && prefix !== type) {
        errors.push({ code: 'ID_TYPE_MISMATCH', node_id: id, message: `${id} 前缀与 type(${type}) 不一致` });
      }
      if (byId.has(id)) {
        errors.push({ code: 'DUPLICATE_NODE_ID', node_id: id, message: `节点 ID 重复: ${id}` });
      } else {
        byId.set(id, node);
      }
    }
    if (typeof title !== 'string' || !title.trim()) {
      errors.push({ code: 'MISSING_TITLE', node_id: id ?? null, message: `${id || loc} 缺少非空 title` });
    }
    if (typeof summary !== 'string' || !summary.trim()) {
      errors.push({ code: 'MISSING_SUMMARY', node_id: id ?? null, message: `${id || loc} 缺少非空 summary` });
    }
    for (const arrField of ['files', 'depends_on', 'rules', 'tests']) {
      if (node[arrField] !== undefined && !Array.isArray(node[arrField])) {
        errors.push({ code: 'INVALID_ARRAY_FIELD', node_id: id ?? null, message: `${id || loc}.${arrField} 必须为数组` });
      }
    }
    if (NODE_TYPES.includes(type)) {
      typeCounts[type] += 1;
    }
  }

  for (const node of byId.values()) {
    const deps = Array.isArray(node.depends_on) ? node.depends_on : [];
    const rules = Array.isArray(node.rules) ? node.rules : [];
    const tests = Array.isArray(node.tests) ? node.tests : [];

    for (const ref of deps) {
      if (ref === node.id) {
        errors.push({ code: 'SELF_DEPENDENCY', node_id: node.id, message: `${node.id} 存在自环依赖` });
      } else if (!byId.has(ref)) {
        errors.push({ code: 'DANGLING_DEPENDENCY', node_id: node.id, message: `${node.id} depends_on 引用了不存在的节点: ${ref}` });
      }
    }
    for (const ref of rules) {
      const target = byId.get(ref);
      if (!target) {
        errors.push({ code: 'DANGLING_RULE', node_id: node.id, message: `${node.id} rules 引用了不存在的节点: ${ref}` });
      } else if (target.type !== 'RULE') {
        errors.push({ code: 'WRONG_RULE_TYPE', node_id: node.id, message: `${node.id} rules 只能指向 RULE 节点，实际为 ${ref}(${target.type})` });
      }
    }
    for (const ref of tests) {
      const target = byId.get(ref);
      if (!target) {
        errors.push({ code: 'DANGLING_TEST', node_id: node.id, message: `${node.id} tests 引用了不存在的节点: ${ref}` });
      } else if (target.type !== 'TEST') {
        errors.push({ code: 'WRONG_TEST_TYPE', node_id: node.id, message: `${node.id} tests 只能指向 TEST 节点，实际为 ${ref}(${target.type})` });
      }
    }

    if (CORE_COVERAGE_TYPES.has(node.type) && rules.length === 0 && tests.length === 0) {
      errors.push({
        code: 'UNCOVERED_CORE_NODE',
        node_id: node.id,
        message: `核心执行节点 ${node.id} 至少须关联 1 条 RULE 或 TEST`,
      });
    }
  }

  if (options.indexMdExists === false) {
    warnings.push({ code: 'MISSING_INDEX_MD', message: '缺少 docs/logic-map/INDEX.md，请运行 render 生成' });
  }

  return {
    ok: errors.length === 0,
    errors,
    warnings,
    stats: {
      total_nodes: byId.size,
      by_type: typeCounts,
    },
  };
}

export function analyzeImpact(mapData, targetIds) {
  const byId = new Map();
  const reverseDeps = new Map();

  for (const node of mapData.nodes || []) {
    byId.set(node.id, node);
    if (!reverseDeps.has(node.id)) reverseDeps.set(node.id, new Set());
  }
  for (const node of mapData.nodes || []) {
    for (const dep of node.depends_on || []) {
      if (!reverseDeps.has(dep)) reverseDeps.set(dep, new Set());
      reverseDeps.get(dep).add(node.id);
    }
  }

  const missing = targetIds.filter((id) => !byId.has(id));
  if (missing.length > 0) {
    return { ok: false, missing_nodes: missing };
  }

  const targetSet = new Set(targetIds);
  const downstream = new Set();
  const upstream = new Set();

  const downQueue = [...targetIds];
  while (downQueue.length > 0) {
    const cur = downQueue.shift();
    const node = byId.get(cur);
    for (const dep of node?.depends_on || []) {
      if (!targetSet.has(dep) && !downstream.has(dep) && byId.has(dep)) {
        downstream.add(dep);
        downQueue.push(dep);
      }
    }
  }

  const upQueue = [...targetIds];
  while (upQueue.length > 0) {
    const cur = upQueue.shift();
    for (const caller of reverseDeps.get(cur) || []) {
      if (!targetSet.has(caller) && !upstream.has(caller) && byId.has(caller)) {
        upstream.add(caller);
        upQueue.push(caller);
      }
    }
  }

  const affectedIds = new Set([...targetIds, ...upstream, ...downstream]);
  const ruleIds = new Set();
  const testIds = new Set();
  const files = new Set();

  for (const id of affectedIds) {
    const node = byId.get(id);
    if (!node) continue;
    if (node.type === 'RULE') ruleIds.add(id);
    if (node.type === 'TEST') testIds.add(id);
    for (const r of node.rules || []) ruleIds.add(r);
    for (const t of node.tests || []) testIds.add(t);
    for (const f of node.files || []) files.add(f);
  }

  const pickSummaries = (ids) =>
    [...ids].sort().map((id) => {
      const n = byId.get(id);
      return n ? { id: n.id, type: n.type, title: n.title, summary: n.summary } : { id, missing: true };
    });

  return {
    ok: true,
    targets: pickSummaries(targetSet),
    upstream_callers: pickSummaries(upstream),
    downstream_dependencies: pickSummaries(downstream),
    must_preserve_rules: pickSummaries(ruleIds),
    must_run_tests: pickSummaries(testIds),
    touched_files: [...files].sort(),
  };
}

export function renderIndexMarkdown(mapData) {
  const lines = [
    `# Logic Map Index — ${mapData.project}`,
    '',
    `> Updated: \`${mapData.updated_at}\` | Nodes: \`${(mapData.nodes || []).length}\` | Source: \`docs/logic-map/map.json\``,
    '> 改核心代码前必过 4 问：① 改哪些节点 ② 波及哪些上下游 ③ 哪些 `RULE` 不可破坏 ④ 必跑哪些 `TEST`。',
    '',
  ];

  for (const group of LAYER_GROUPS) {
    const groupNodes = (mapData.nodes || [])
      .filter((n) => group.types.includes(n.type))
      .sort((a, b) => a.id.localeCompare(b.id));
    if (groupNodes.length === 0) continue;

    lines.push(`## ${group.title}`);
    lines.push('');
    lines.push('| ID | 名称 | 核心契约 | 依赖 / 约束 / 测试 |');
    lines.push('| :--- | :--- | :--- | :--- |');
    for (const n of groupNodes) {
      const refs = [
        ...(n.depends_on?.length ? [`dep:${n.depends_on.join(',')}`] : []),
        ...(n.rules?.length ? [`rule:${n.rules.join(',')}`] : []),
        ...(n.tests?.length ? [`test:${n.tests.join(',')}`] : []),
      ].join(' ; ') || '-';
      lines.push(`| \`${n.id}\` | ${n.title} | ${n.summary} | ${refs} |`);
    }
    lines.push('');
  }

  return `${lines.join('\n').trimEnd()}\n`;
}

function parseCliArgs(argv) {
  const [command, ...rest] = argv;
  const opts = { command: command || '', dir: process.cwd(), project: '', node: '', force: false, human: false, strictExit: false };
  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (arg === '--dir' && rest[i + 1]) {
      opts.dir = rest[++i];
    } else if (arg === '--project' && rest[i + 1]) {
      opts.project = rest[++i];
    } else if (arg === '--node' && rest[i + 1]) {
      opts.node = rest[++i];
    } else if (arg === '--force') {
      opts.force = true;
    } else if (arg === '--human') {
      opts.human = true;
    } else if (arg === '--strict-exit') {
      opts.strictExit = true;
    } else if (arg === '-h' || arg === '--help') {
      opts.command = 'help';
    } else {
      throw new Error(`未知参数: ${arg}`);
    }
  }
  return opts;
}

function readMapFile(mapJsonPath) {
  if (!fs.existsSync(mapJsonPath)) {
    throw new Error(`未找到逻辑地图文件: ${mapJsonPath}（先运行 init 初始化）`);
  }
  return JSON.parse(fs.readFileSync(mapJsonPath, 'utf8'));
}

function printUsage() {
  console.log([
    '用法: node logic_map.mjs <init|validate|impact|render> [选项]',
    '  init      --dir <dir> [--project <name>] [--force]',
    '  validate  --dir <dir> [--strict-exit] [--human]',
    '  impact    --dir <dir> --node <ID[,ID2]> [--human]',
    '  render    --dir <dir>',
  ].join('\n'));
}

export function runCli(argv = process.argv.slice(2)) {
  const opts = parseCliArgs(argv);
  if (!opts.command || opts.command === 'help') {
    printUsage();
    return 0;
  }

  const paths = getMapPaths(opts.dir);

  if (opts.command === 'init') {
    if (fs.existsSync(paths.mapJsonPath) && !opts.force) {
      console.error(`已存在 ${paths.mapJsonPath}，如需覆盖请显式传入 --force`);
      return 2;
    }
    const projectName = opts.project || path.basename(paths.projectDir) || 'my-0to1-app';
    const starter = buildStarterMap(projectName);
    fs.mkdirSync(paths.mapDir, { recursive: true });
    fs.writeFileSync(paths.mapJsonPath, `${JSON.stringify(starter, null, 2)}\n`, 'utf8');
    fs.writeFileSync(paths.indexMdPath, renderIndexMarkdown(starter), 'utf8');
    console.log(JSON.stringify({
      status: 'INITIALIZED',
      map_json: paths.mapJsonPath,
      index_md: paths.indexMdPath,
      nodes: starter.nodes.length,
    }, null, 2));
    return 0;
  }

  if (opts.command === 'validate') {
    const mapData = readMapFile(paths.mapJsonPath);
    const result = validateLogicMap(mapData, { indexMdExists: fs.existsSync(paths.indexMdPath) });
    if (opts.human) {
      console.log(`状态: ${result.ok ? 'PASS' : 'FAIL'} | 节点总数: ${result.stats?.total_nodes ?? 0}`);
      for (const err of result.errors) console.log(`  [ERROR] ${err.code}: ${err.message}`);
      for (const warn of result.warnings) console.log(`  [WARN]  ${warn.code}: ${warn.message}`);
    } else {
      console.log(JSON.stringify(result, null, 2));
    }
    if (!result.ok && opts.strictExit) return 3;
    return result.ok ? 0 : 1;
  }

  if (opts.command === 'render') {
    const mapData = readMapFile(paths.mapJsonPath);
    const check = validateLogicMap(mapData);
    if (!check.ok) {
      console.error(`渲染终止：map.json 存在 ${check.errors.length} 项校验错误，请先运行 validate 修复`);
      return 3;
    }
    const md = renderIndexMarkdown(mapData);
    fs.writeFileSync(paths.indexMdPath, md, 'utf8');
    console.log(JSON.stringify({ status: 'RENDERED', index_md: paths.indexMdPath, nodes: mapData.nodes.length }, null, 2));
    return 0;
  }

  if (opts.command === 'impact') {
    if (!opts.node) {
      console.error('impact 子命令必须传入 --node <ID[,ID2]>');
      return 2;
    }
    const targetIds = opts.node.split(',').map((s) => s.trim()).filter(Boolean);
    const mapData = readMapFile(paths.mapJsonPath);
    const report = analyzeImpact(mapData, targetIds);
    if (!report.ok) {
      console.error(`未找到目标节点: ${report.missing_nodes.join(', ')}`);
      return 2;
    }
    if (opts.human) {
      console.log('=== 改前 4 问影响面门禁 ===');
      console.log(`1) 拟改节点: ${report.targets.map((n) => `${n.id}(${n.title})`).join(', ')}`);
      console.log(`2) 上游调用方: ${report.upstream_callers.map((n) => n.id).join(', ') || '无'}`);
      console.log(`   下游依赖:   ${report.downstream_dependencies.map((n) => n.id).join(', ') || '无'}`);
      console.log(`3) 不可破坏 RULE (${report.must_preserve_rules.length}):`);
      for (const r of report.must_preserve_rules) console.log(`   - ${r.id}: ${r.title}`);
      console.log(`4) 必跑 TEST (${report.must_run_tests.length}):`);
      for (const t of report.must_run_tests) console.log(`   - ${t.id}: ${t.title}`);
    } else {
      console.log(JSON.stringify(report, null, 2));
    }
    return 0;
  }

  console.error(`未知子命令: ${opts.command}`);
  printUsage();
  return 2;
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  try {
    process.exit(runCli());
  } catch (err) {
    console.error(`错误: ${err.message}`);
    process.exit(2);
  }
}
