#!/usr/bin/env node
/**
 * 新产品需求调研、竞品实操与 UX 验收确定性 JSON Lint（零外部依赖）
 * 遵循 docs/lint-contract.md：
 *   - 退出码：0 = 通过（errors 为空），1 = 拦截（存在 errors），2 = 参数或运行错误
 *   - 输出：统一 JSON（ok / gate / mode / metrics / errors / warnings），支持 --compact
 *   - 声明：structural_only = true，结构校验不替代真实验收
 */
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

export const GATE_NAME = 'research-ux-lint';
export const DISCLAIMER = '结构与证据链校验通过仅代表文档与引用结构合规，不替代真实设备实操、真实用户验收或生产验证。';

const VALID_STAGES = new Set(['predev', 'postdev', 'launch']);
const VALID_MODES = new Set(['strict', 'warn']);

const EVIDENCE_LEVELS = ['实操', '页面说明', '推断', '未验证'];
const CHECKLIST_KEYS = [
  { key: '需求证据', aliases: ['需求证据'] },
  { key: '竞品实操', aliases: ['竞品实操'] },
  { key: '产物核验', aliases: ['产物核验'] },
  { key: 'UX', aliases: ['UX', 'ux'] },
  { key: '业务与定价', aliases: ['业务与定价'] },
  { key: '服务与隐私', aliases: ['服务与隐私'] },
  { key: '测试', aliases: ['测试'] },
  { key: '观测', aliases: ['观测'] },
];

const KICKOFF_FIELDS = [
  { key: '目标用户', aliases: ['目标用户'] },
  { key: '触发场景', aliases: ['触发场景', '触发事件'] },
  { key: '已有替代', aliases: ['已有替代', '现行替代'] },
  { key: '失败代价', aliases: ['失败代价'] },
  { key: '付款人', aliases: ['付款人'] },
  { key: '触达路径', aliases: ['触达路径', '获客', '获客路径'] },
  { key: '成功与停止指标', aliases: ['成功与停止指标', '成功指标'] },
  { key: '反证', aliases: ['反证', '推翻立项'] },
  { key: '未知项', aliases: ['未知项', '待确认项'] },
];

const CRITICAL_GATES = [
  { key: '关键交付', aliases: ['关键交付'] },
  { key: '账户隔离', aliases: ['账户隔离'] },
  { key: '隐私清理', aliases: ['隐私清理', '隐私'] },
  { key: '收款链路', aliases: ['收款链路', '收款'] },
];

const SECRET_PATTERNS = [
  new RegExp(['-----BEGIN ', '[A-Z0-9 ]*PRIVATE ', 'KEY-----'].join('')),
  new RegExp(`\\b(?:sk-|ghp_|github_pat_|xox[baprs]-|AIza|AKIA)[A-Za-z0-9_-]{16,}\\b`),
  /\bBearer\s+[A-Za-z0-9._-]{24,}\b/,
  new RegExp(['(?:^|[^A-Za-z0-9_])\\/Users\\/', '(?!<|xxx\\b|developer\\b|user\\b|example\\b)[A-Za-z0-9._-]+\\/'].join('')),
  /\b(?:session_id|session_token|cookie)\s*[:=]\s*[A-Za-z0-9._-]{20,}\b/i,
];

const PLACEHOLDER_RE = /^(?:<[^>]+>|待填|待补|待补充|TBD|TODO|N\/A|无|-|—|…|\.\.\.|\?+)$/i;
const UNVERIFIED_TOKEN_RE = /(?:待验证|待补|待补充|TBD|TODO|未测|未验证|暂未测|暂未验证)/i;
const DOCS_ONLY_HINT_RE = /(?:仅看官网|仅看页面|仅看文档|仅阅读|未实际操作|未动手|未实操|只看了定价页|仅凭官网)/;
const SHALLOW_ONLY_RE = /(?:按钮可点|按钮正常|接口返回\s*200|返回\s*200|200\s*OK|页面截图|截图正常|toast|提示成功|状态码\s*200)/i;
const SUBSTANTIVE_DELIVERY_RE = /(?:内容|页数|行数|字段|错列|边界|复现|刷新|恢复|取消|延续|跨端|样本|导出文件|CSV|Excel|PDF|校验|一致|幂等|账本|删除|退单|真实订单|沙箱|对比|对照|核对)/i;
const CROSS_PROJECT_AUTH_BAD_RE = /(?:(?<!严禁)(?<!禁止)(?<!不得)(?<!不能)(?<!不)(?:继承|沿用|复用).{0,16}(?:其他项目|上个项目|旧项目).{0,12}(?:临时授权|登录态|账号|Cookie|Session))/;

function stripMarkdownDecor(str) {
  return String(str || '')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .trim();
}

function isPlaceholder(val) {
  const s = stripMarkdownDecor(val);
  if (!s) return true;
  if (PLACEHOLDER_RE.test(s)) return true;
  if (/^<[^>]+>$/.test(s)) return true;
  return false;
}

function classifyStatus(rawValue) {
  const text = stripMarkdownDecor(rawValue);
  if (!text) return { state: 'empty', detail: '' };
  const head = text.slice(0, 24);
  if (/^(?:失败|不通过|FAIL|FAILED|阻断)/i.test(head)) {
    return { state: 'failed', detail: text };
  }
  if (/^(?:跳过|不适用|N\/A|SKIP)/i.test(head)) {
    return { state: 'skipped', detail: text };
  }
  if (/^(?:未验证|未测|阻塞|待验证|PENDING|BLOCKED)/i.test(head)) {
    return { state: 'unverified', detail: text };
  }
  if (/^(?:已验证|通过|PASS|PASSED|已完成|完成)/i.test(head)) {
    return { state: 'verified', detail: text };
  }
  return { state: 'unknown', detail: text };
}

function hasExplanation(rawValue) {
  const text = stripMarkdownDecor(rawValue);
  const rest = text
    .replace(/^(?:未验证|未测|阻塞|待验证|跳过|不适用|失败|不通过|已验证|通过)\s*/i, '')
    .replace(/^[\s(（:：—–-]+/, '')
    .replace(/[)）\s]+$/, '')
    .trim();
  return rest.length >= 4 && !isPlaceholder(rest);
}

function extractEvidenceLevel(rawValue) {
  const text = stripMarkdownDecor(rawValue);
  for (const lvl of EVIDENCE_LEVELS) {
    if (text.startsWith(lvl) || new RegExp(`(?:^|[（(\\[\\s/:：])${lvl}(?:$|[）)\\]\\s,，:：])`).test(text)) {
      return lvl;
    }
  }
  return null;
}

function extractIds(text, prefix) {
  const re = new RegExp(`\\b(${prefix}-?\\d{2,})\\b`, 'g');
  const out = [];
  let m;
  while ((m = re.exec(text)) !== null) {
    out.push(m[1]);
  }
  return [...new Set(out)];
}

function extractRelativeLinks(text) {
  const found = [];
  // Markdown links [label](target)
  const mdLinkRe = /\[[^\]]*\]\(([^)\s]+)\)/g;
  let m;
  while ((m = mdLinkRe.exec(text)) !== null) {
    found.push(m[1]);
  }
  // Backtick or plain relative file paths under common dirs or extensions
  const pathRe = /(?:^|[\s`（(:：,])((?:docs|0to1|evidence|specs|artifacts|tests)\/[A-Za-z0-9._/-]+\.[A-Za-z0-9]{1,8})(?=$|[\s`）),，。;；])/g;
  while ((m = pathRe.exec(text)) !== null) {
    found.push(m[1]);
  }
  return [...new Set(found)].filter((p) => {
    if (/^(?:https?:|mailto:|#)/i.test(p)) return false;
    if (p.includes('<') || p.includes('>') || p.includes('*') || p.startsWith('/')) return false;
    if (/^(?:path\/to\/|example\/)/i.test(p)) return false;
    return true;
  });
}

function parseBulletKV(line) {
  const m = line.match(/^\s*(?:[-*+]\s+|\d+\.\s+)?(?:\*\*)?([^:：\n]{1,30}?)(?:\*\*)?\s*[:：]\s*(.*)$/);
  if (!m) return null;
  return { key: stripMarkdownDecor(m[1]), value: m[2].trim() };
}

export function parseMarkdownRecord(content, targetLabel) {
  const lines = content.split(/\r?\n/);
  const doc = {
    target: targetLabel,
    rawLines: lines,
    project: null,
    projectLine: 0,
    kickoff: {},
    evidence: [],
    requirements: [],
    tests: [],
    comparisonRows: [],
    checklist: {},
    threeState: {},
    criticalGates: {},
    localLinks: [],
    freeVsPaidMentioned: false,
    claimsLaunchable: false,
  };

  let currentSection = '';
  let currentItem = null; // { kind: 'E'|'R'|'T', obj }

  for (let idx = 0; idx < lines.length; idx += 1) {
    const lineNo = idx + 1;
    const line = lines[idx];
    const trimmed = line.trim();

    if (/免费竞品.*(?:解决|付费)|(?:免费替代|免费站).*(?:付费|买单)/.test(trimmed)) {
      doc.freeVsPaidMentioned = true;
    }
    if (/(?<!不得)(?<!禁止)(?<!不可)(?<!不)(?:结论\s*[:：]\s*可上线|判定\s*[:：]\s*可上线|状态\s*[:：]\s*可上线|\*\*可上线\*\*)/.test(trimmed)) {
      doc.claimsLaunchable = true;
    }

    // Track headings
    const headingMatch = trimmed.match(/^(#{1,6})\s+(.+)$/);
    if (headingMatch) {
      const title = stripMarkdownDecor(headingMatch[2]);
      currentItem = null;

      const eMatch = title.match(/^(E-?\d{2,})\b/);
      const rMatch = title.match(/^(R-?\d{2,})\b/);
      const tMatch = title.match(/^(T-?\d{2,})\b/);

      if (eMatch) {
        const obj = { id: eMatch[1], line: lineNo, fields: {}, raw: [line] };
        doc.evidence.push(obj);
        currentItem = { kind: 'E', obj };
        continue;
      }
      if (rMatch) {
        const obj = { id: rMatch[1], line: lineNo, fields: {}, raw: [line] };
        doc.requirements.push(obj);
        currentItem = { kind: 'R', obj };
        continue;
      }
      if (tMatch) {
        const obj = { id: tMatch[1], line: lineNo, fields: {}, raw: [line] };
        doc.tests.push(obj);
        currentItem = { kind: 'T', obj };
        continue;
      }

      if (/交接核对/.test(title)) currentSection = 'checklist';
      else if (/三项分离状态|三态/.test(title)) currentSection = 'three_state';
      else if (/关键上线门禁|上线门禁/.test(title)) currentSection = 'critical_gates';
      else if (/证据对照/.test(title)) currentSection = 'comparison';
      else if (/交接链接/.test(title)) currentSection = 'handoff_links';
      else currentSection = title;
      continue;
    }

    // Parse table rows for comparison matrix
    if (trimmed.startsWith('|') && trimmed.endsWith('|') && !/^\|\s*[-: ]+\|/.test(trimmed)) {
      const cells = trimmed.slice(1, -1).split('|').map((c) => stripMarkdownDecor(c));
      if (cells.length >= 5 && /^E-?\d{2,}/.test(cells[0])) {
        doc.comparisonRows.push({
          line: lineNo,
          evidenceIds: extractIds(cells[0], 'E'),
          userProblem: cells[1],
          rationale: cells[2],
          requirementIds: extractIds(cells[3], 'R'),
          testIds: extractIds(cells[4], 'T'),
        });
        continue;
      }
    }

    // Collect local links from relevant lines
    if (/(?:证据位置|证据|文件或截图|项目总导航|使用与恢复指南|阶段决策卡|交接)/.test(trimmed) || currentSection === 'handoff_links') {
      for (const rel of extractRelativeLinks(trimmed)) {
        doc.localLinks.push({ path: rel, line: lineNo });
      }
    }

    // Inside E/R/T block
    if (currentItem) {
      if (trimmed) currentItem.obj.raw.push(line);
      const kv = parseBulletKV(line);
      if (kv) {
        currentItem.obj.fields[kv.key] = { value: kv.value, line: lineNo };
      }
      continue;
    }

    // Top-level bullet KV
    const kv = parseBulletKV(line);
    if (!kv) continue;

    if (kv.key === '项目' && !doc.project) {
      doc.project = stripMarkdownDecor(kv.value);
      doc.projectLine = lineNo;
    }

    for (const kf of KICKOFF_FIELDS) {
      if (kf.aliases.includes(kv.key) && !doc.kickoff[kf.key]) {
        doc.kickoff[kf.key] = { value: kv.value, line: lineNo };
      }
    }

    if (currentSection === 'checklist' || CHECKLIST_KEYS.some((c) => c.aliases.includes(kv.key))) {
      for (const ck of CHECKLIST_KEYS) {
        if (ck.aliases.includes(kv.key)) {
          doc.checklist[ck.key] = { value: kv.value, line: lineNo };
        }
      }
    }

    if (kv.key === '文档齐备') doc.threeState.docs_ready = { value: kv.value, line: lineNo };
    if (kv.key === '产品实现') doc.threeState.implementation = { value: kv.value, line: lineNo };
    if (kv.key === '生产验证') doc.threeState.production_verified = { value: kv.value, line: lineNo };

    for (const cg of CRITICAL_GATES) {
      if (cg.aliases.includes(kv.key)) {
        doc.criticalGates[cg.key] = { value: kv.value, line: lineNo };
      }
    }
  }

  return doc;
}

export function normalizeJsonRecord(raw, targetLabel) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('JSON 根节点必须为对象');
  }
  const doc = {
    target: targetLabel,
    rawLines: JSON.stringify(raw, null, 2).split('\n'),
    project: typeof raw.project === 'string' ? raw.project.trim() : null,
    projectLine: 1,
    kickoff: {},
    evidence: [],
    requirements: [],
    tests: [],
    comparisonRows: [],
    checklist: {},
    threeState: {},
    criticalGates: {},
    localLinks: [],
    freeVsPaidMentioned: Boolean(raw.free_vs_paid_rationale && !isPlaceholder(raw.free_vs_paid_rationale)),
    claimsLaunchable: Boolean(raw.claims_launchable),
  };

  const kickoffSrc = raw.kickoff || {};
  for (const kf of KICKOFF_FIELDS) {
    const val = kickoffSrc[kf.key] ?? kf.aliases.map((a) => kickoffSrc[a]).find((v) => v !== undefined);
    if (val !== undefined) doc.kickoff[kf.key] = { value: String(val), line: 1 };
  }

  for (const e of raw.evidence || []) {
    const fields = {};
    if (e.level !== undefined) fields['证据来源与级别'] = { value: `${e.level} ${e.source || ''}`.trim(), line: 1 };
    if (e.environment !== undefined) fields['环境'] = { value: String(e.environment), line: 1 };
    if (e.input !== undefined) fields['输入'] = { value: String(e.input), line: 1 };
    if (e.steps !== undefined) fields['复现步骤'] = { value: String(e.steps), line: 1 };
    if (e.output !== undefined) fields['反馈与输出'] = { value: String(e.output), line: 1 };
    if (e.artifact_check !== undefined) fields['产物核验'] = { value: String(e.artifact_check), line: 1 };
    if (e.evidence_path !== undefined) {
      fields['证据位置'] = { value: String(e.evidence_path), line: 1 };
      for (const rel of extractRelativeLinks(String(e.evidence_path))) {
        doc.localLinks.push({ path: rel, line: 1 });
      }
    }
    if (e.untested !== undefined) fields['未测范围'] = { value: String(e.untested), line: 1 };
    doc.evidence.push({ id: String(e.id || ''), line: 1, fields, raw: [JSON.stringify(e)] });
  }

  for (const r of raw.requirements || []) {
    const fields = {};
    if (r.evidence_ids) fields['关联证据'] = { value: Array.isArray(r.evidence_ids) ? r.evidence_ids.join(', ') : String(r.evidence_ids), line: 1 };
    if (r.tradeoff) fields['取舍与影响'] = { value: String(r.tradeoff), line: 1 };
    if (r.story) fields['用户故事'] = { value: String(r.story), line: 1 };
    doc.requirements.push({ id: String(r.id || ''), line: 1, fields, raw: [JSON.stringify(r)] });
  }

  for (const t of raw.tests || []) {
    const fields = {};
    if (t.requirement_ids) fields['关联需求'] = { value: Array.isArray(t.requirement_ids) ? t.requirement_ids.join(', ') : String(t.requirement_ids), line: 1 };
    if (t.expected) fields['预期'] = { value: String(t.expected), line: 1 };
    if (t.actual) fields['实际'] = { value: String(t.actual), line: 1 };
    if (t.evidence_path) {
      fields['证据'] = { value: String(t.evidence_path), line: 1 };
      for (const rel of extractRelativeLinks(String(t.evidence_path))) {
        doc.localLinks.push({ path: rel, line: 1 });
      }
    }
    if (t.gap_and_owner) fields['缺口与补验责任'] = { value: String(t.gap_and_owner), line: 1 };
    doc.tests.push({ id: String(t.id || ''), line: 1, fields, raw: [JSON.stringify(t)] });
  }

  for (const row of raw.comparison || []) {
    doc.comparisonRows.push({
      line: 1,
      evidenceIds: Array.isArray(row.evidence_ids) ? row.evidence_ids : extractIds(String(row.evidence_ids || ''), 'E'),
      userProblem: String(row.user_problem || ''),
      rationale: String(row.rationale || ''),
      requirementIds: Array.isArray(row.requirement_ids) ? row.requirement_ids : extractIds(String(row.requirement_ids || ''), 'R'),
      testIds: Array.isArray(row.test_ids) ? row.test_ids : extractIds(String(row.test_ids || ''), 'T'),
    });
  }

  const cl = raw.checklist || {};
  for (const ck of CHECKLIST_KEYS) {
    if (cl[ck.key] !== undefined) doc.checklist[ck.key] = { value: String(cl[ck.key]), line: 1 };
  }

  const ts = raw.status_report || {};
  if (ts.docs_ready !== undefined) doc.threeState.docs_ready = { value: String(ts.docs_ready), line: 1 };
  if (ts.implementation !== undefined) doc.threeState.implementation = { value: String(ts.implementation), line: 1 };
  if (ts.production_verified !== undefined) doc.threeState.production_verified = { value: String(ts.production_verified), line: 1 };

  const cgSrc = raw.critical_gates || {};
  for (const cg of CRITICAL_GATES) {
    if (cgSrc[cg.key] !== undefined) doc.criticalGates[cg.key] = { value: String(cgSrc[cg.key]), line: 1 };
  }

  return doc;
}

export function lintRecords(docs, options = {}) {
  const stage = options.stage || 'predev';
  const mode = options.mode || 'strict';
  const baseDir = options.baseDir || null;
  const checkLinks = options.checkLinks !== false;
  const expectedProjectId = options.projectId || null;

  if (!VALID_STAGES.has(stage)) throw new Error(`未知 stage: ${stage}`);
  if (!VALID_MODES.has(mode)) throw new Error(`未知 mode: ${mode}`);

  const errors = [];
  const warnings = [];

  const emit = (rule, target, line, detail, { soft = false } = {}) => {
    const item = { rule, target, line, detail };
    if (soft && mode === 'warn') warnings.push(item);
    else errors.push(item);
  };

  // Merge multi-file records into unified view while keeping per-item source target/line
  const merged = {
    target: docs[0]?.target || 'input',
    project: null,
    projectTarget: docs[0]?.target || 'input',
    projectLine: 0,
    kickoff: {},
    evidence: [],
    requirements: [],
    tests: [],
    comparisonRows: [],
    checklist: {},
    threeState: {},
    criticalGates: {},
    localLinks: [],
    freeVsPaidMentioned: false,
    claimsLaunchable: false,
  };

  for (const d of docs) {
    if (d.project && !merged.project) {
      merged.project = d.project;
      merged.projectTarget = d.target;
      merged.projectLine = d.projectLine;
    }
    for (const [k, v] of Object.entries(d.kickoff)) {
      if (!merged.kickoff[k]) merged.kickoff[k] = { ...v, target: d.target };
    }
    for (const e of d.evidence) merged.evidence.push({ ...e, target: d.target });
    for (const r of d.requirements) merged.requirements.push({ ...r, target: d.target });
    for (const t of d.tests) merged.tests.push({ ...t, target: d.target });
    for (const row of d.comparisonRows) merged.comparisonRows.push({ ...row, target: d.target });
    for (const [k, v] of Object.entries(d.checklist)) {
      merged.checklist[k] = { ...v, target: d.target };
    }
    for (const [k, v] of Object.entries(d.threeState)) {
      merged.threeState[k] = { ...v, target: d.target };
    }
    for (const [k, v] of Object.entries(d.criticalGates)) {
      merged.criticalGates[k] = { ...v, target: d.target };
    }
    for (const link of d.localLinks) merged.localLinks.push({ ...link, target: d.target });
    if (d.freeVsPaidMentioned) merged.freeVsPaidMentioned = true;
    if (d.claimsLaunchable) merged.claimsLaunchable = true;

    // Privacy & cross-project contamination scan per line
    for (let i = 0; i < d.rawLines.length; i += 1) {
      const lineText = d.rawLines[i];
      const lineNo = i + 1;
      for (const re of SECRET_PATTERNS) {
        if (re.test(lineText)) {
          emit('sensitive_data_in_evidence', d.target, lineNo, 'redacted');
          break;
        }
      }
      if (CROSS_PROJECT_AUTH_BAD_RE.test(lineText)) {
        emit('cross_project_contamination', d.target, lineNo, '禁止跨项目继承临时授权或遗留会话，须按当次项目独立授权');
      }
    }
  }

  // Cross-project ID check
  if (expectedProjectId) {
    if (!merged.project || isPlaceholder(merged.project)) {
      emit('cross_project_contamination', merged.projectTarget, merged.projectLine, `缺少项目标识，期望 ${expectedProjectId}`);
    } else if (merged.project.toLowerCase() !== expectedProjectId.toLowerCase()) {
      emit('cross_project_contamination', merged.projectTarget, merged.projectLine, `文档项目标识 "${merged.project}" 与目标项目 "${expectedProjectId}" 不一致`);
    }
  }

  // 1. Kickoff fields
  for (const kf of KICKOFF_FIELDS) {
    const entry = merged.kickoff[kf.key];
    if (!entry || isPlaceholder(entry.value)) {
      emit('missing_kickoff_field', merged.target, entry?.line || 0, `缺少立项必填项：${kf.key}`);
    }
  }

  // 2. Evidence, Requirements, Tests presence & integrity
  const evidenceById = new Map();
  let handsOnCount = 0;
  let substantiveEvidenceCount = 0;
  let shallowOnlyEvidenceCount = 0;

  if (merged.evidence.length === 0) {
    emit('missing_evidence_records', merged.target, 0, '缺少竞品/需求证据记录（E__）');
  }

  for (const e of merged.evidence) {
    if (!/^E-?\d{2,}$/.test(e.id)) {
      emit('invalid_record_id', e.target, e.line, `证据编号格式非法: ${e.id}`);
    } else if (evidenceById.has(e.id)) {
      emit('duplicate_record_id', e.target, e.line, `证据编号重复: ${e.id}`);
    } else {
      evidenceById.set(e.id, e);
    }

    const srcField = e.fields['证据来源与级别'] || e.fields['来源与级别'] || e.fields['证据级别'];
    const level = srcField ? extractEvidenceLevel(srcField.value) : null;
    if (!level) {
      emit('missing_evidence_level', e.target, srcField?.line || e.line, `${e.id} 缺少合法证据级别（实操 / 页面说明 / 推断 / 未验证）`);
    }

    const fullText = e.raw.join(' ');
    const inputField = e.fields['输入'];
    const stepsField = e.fields['复现步骤'] || e.fields['操作'];
    const outputField = e.fields['反馈与输出'] || e.fields['输出'] || e.fields['反馈'];
    const artifactField = e.fields['产物核验'] || e.fields['产物'];
    const untestedField = e.fields['未测范围'] || e.fields['局限'];

    if (!outputField || isPlaceholder(outputField.value)) {
      emit('missing_evidence_fields', e.target, e.line, `${e.id} 缺少反馈/输出描述`);
    }
    if (!untestedField || isPlaceholder(untestedField.value)) {
      emit('missing_evidence_fields', e.target, e.line, `${e.id} 缺少局限或未测范围说明`, { soft: true });
    }

    if (level === '实操') {
      const hasStepsOrInput = Boolean((inputField && !isPlaceholder(inputField.value)) && (stepsField && !isPlaceholder(stepsField.value)));
      if (DOCS_ONLY_HINT_RE.test(fullText) || !hasStepsOrInput) {
        emit('docs_masquerading_as_hands_on', e.target, e.line, `${e.id} 标为「实操」但缺少真实输入/复现步骤或实质仅为查看页面说明`);
      } else {
        handsOnCount += 1;
      }
    }

    const checkText = artifactField && !isPlaceholder(artifactField.value)
      ? artifactField.value
      : (outputField?.value || '');
    if (SUBSTANTIVE_DELIVERY_RE.test(checkText)) {
      substantiveEvidenceCount += 1;
    } else if (SHALLOW_ONLY_RE.test(checkText)) {
      shallowOnlyEvidenceCount += 1;
      emit('shallow_delivery_verification', e.target, artifactField?.line || e.line, `${e.id} 仅凭按钮/接口200/页面截图判定交付，缺少实质产物或状态核验`);
    }
  }

  const reqById = new Map();
  if (merged.requirements.length === 0) {
    emit('missing_requirement_records', merged.target, 0, '缺少需求记录（R__）');
  }
  for (const r of merged.requirements) {
    if (!/^R-?\d{2,}$/.test(r.id)) {
      emit('invalid_record_id', r.target, r.line, `需求编号格式非法: ${r.id}`);
    } else if (reqById.has(r.id)) {
      emit('duplicate_record_id', r.target, r.line, `需求编号重复: ${r.id}`);
    } else {
      reqById.set(r.id, r);
    }
    const relE = r.fields['关联证据'] || r.fields['关联 E__'];
    const eIds = relE ? extractIds(relE.value, 'E') : extractIds(r.raw.join(' '), 'E');
    if (eIds.length === 0) {
      emit('dangling_evidence_ref', r.target, r.line, `${r.id} 未关联任何证据编号（E__）`);
    }
    for (const eid of eIds) {
      if (!evidenceById.has(eid)) {
        emit('dangling_evidence_ref', r.target, relE?.line || r.line, `${r.id} 引用了不存在的证据编号 ${eid}`);
      }
    }
  }

  const testById = new Map();
  let verifiedTestCount = 0;
  if (merged.tests.length === 0) {
    emit('missing_test_records', merged.target, 0, '缺少验收用例记录（T__）');
  }
  for (const t of merged.tests) {
    if (!/^T-?\d{2,}$/.test(t.id)) {
      emit('invalid_record_id', t.target, t.line, `验收编号格式非法: ${t.id}`);
    } else if (testById.has(t.id)) {
      emit('duplicate_record_id', t.target, t.line, `验收编号重复: ${t.id}`);
    } else {
      testById.set(t.id, t);
    }

    const relR = t.fields['关联需求'] || t.fields['关联 R__'];
    const rIds = relR ? extractIds(relR.value, 'R') : extractIds(t.raw.join(' '), 'R');
    if (rIds.length === 0) {
      emit('dangling_requirement_ref', t.target, t.line, `${t.id} 未关联任何需求编号（R__）`);
    }
    for (const rid of rIds) {
      if (!reqById.has(rid)) {
        emit('dangling_requirement_ref', t.target, relR?.line || t.line, `${t.id} 引用了不存在的需求编号 ${rid}`);
      }
    }

    const actualField = t.fields['实际'];
    const evidenceField = t.fields['证据'];
    const gapField = t.fields['缺口与补验责任'];
    const actualCls = classifyStatus(actualField?.value || '');

    if (actualCls.state === 'verified') {
      verifiedTestCount += 1;
      if (UNVERIFIED_TOKEN_RE.test(actualField?.value || '') || !evidenceField || isPlaceholder(evidenceField.value) || UNVERIFIED_TOKEN_RE.test(evidenceField.value)) {
        emit('unverified_claimed_passed', t.target, actualField?.line || t.line, `${t.id} 标为已验证但含待验证字样或缺少可复核证据位置`);
      }
      if (SHALLOW_ONLY_RE.test(actualField?.value || '') && !SUBSTANTIVE_DELIVERY_RE.test(actualField?.value || '')) {
        emit('shallow_delivery_verification', t.target, actualField?.line || t.line, `${t.id} 仅凭按钮/接口200/截图判定成功，缺少实质产物或状态核验`);
      }
    } else if (actualCls.state === 'unverified' || actualCls.state === 'skipped') {
      const hasWhy = hasExplanation(actualField?.value || '') || Boolean(gapField && !isPlaceholder(gapField.value));
      if (!hasWhy) {
        emit('missing_reason_for_unverified_or_skip', t.target, actualField?.line || t.line, `${t.id} 标为 ${actualCls.state} 但未写明原因与补验动作/不适用理由`);
      }
    } else if (stage !== 'predev' && (actualCls.state === 'empty' || isPlaceholder(actualField?.value || ''))) {
      emit('missing_test_actual', t.target, t.line, `${t.id} 在 ${stage} 阶段缺少实际复测判定`);
    }
  }

  // 3. Comparison matrix E -> R -> T
  if (merged.comparisonRows.length === 0) {
    emit('missing_comparison_matrix', merged.target, 0, '缺少「证据编号 → 用户问题 → 采用/舍弃/改进理由 → 需求编号 → 验收编号」对照表');
  } else {
    for (const row of merged.comparisonRows) {
      if (!row.rationale || isPlaceholder(row.rationale)) {
        emit('missing_comparison_matrix', row.target, row.line, '证据对照表缺少采用/舍弃/改进理由');
      }
      for (const eid of row.evidenceIds) {
        if (!evidenceById.has(eid)) {
          emit('dangling_evidence_ref', row.target, row.line, `证据对照表引用了不存在的 ${eid}`);
        }
      }
      for (const rid of row.requirementIds) {
        if (!reqById.has(rid)) {
          emit('dangling_requirement_ref', row.target, row.line, `证据对照表引用了不存在的 ${rid}`);
        }
      }
      for (const tid of row.testIds) {
        if (!testById.has(tid)) {
          emit('dangling_test_ref', row.target, row.line, `证据对照表引用了不存在的 ${tid}`);
        }
      }
    }
  }

  if (!merged.freeVsPaidMentioned) {
    const biz = merged.checklist['业务与定价'];
    const bizCls = classifyStatus(biz?.value || '');
    if (bizCls.state !== 'skipped') {
      emit('missing_free_vs_paid_rationale', merged.target, 0, '未写明「免费竞品已经解决什么，用户为何付费」（若为纯免费工具请在业务与定价说明不适用）', { soft: true });
    }
  }

  // 4. 8-item handoff checklist & masquerading checks
  let checklistPresent = 0;
  for (const ck of CHECKLIST_KEYS) {
    const item = merged.checklist[ck.key];
    if (!item || isPlaceholder(item.value)) {
      emit('missing_handoff_checklist', merged.target, item?.line || 0, `交接核对缺少必填项：${ck.key}`);
      continue;
    }
    checklistPresent += 1;
    const cls = classifyStatus(item.value);
    if (cls.state === 'unknown' || cls.state === 'empty') {
      emit('invalid_checklist_status', item.target, item.line, `交接核对「${ck.key}」须标明 已验证 / 未验证 / 跳过`);
    } else if (cls.state === 'verified') {
      // Allow noting partial untested sub-scope (e.g. "未获购买授权停在付款前"), but block blank TBD/待验证 masquerading
      if (/(?:^|[（(\s,，:：])(?:待验证|TBD|TODO|暂未验证)(?:$|[）)\s,，。])/i.test(item.value)) {
        emit('unverified_claimed_passed', item.target, item.line, `交接核对「${ck.key}」标为已验证但正文仍为待验证/TBD`);
      }
    } else if (cls.state === 'unverified' || cls.state === 'skipped') {
      if (!hasExplanation(item.value)) {
        emit('missing_reason_for_unverified_or_skip', item.target, item.line, `交接核对「${ck.key}」标为未验证/跳过时必须写明原因与补验动作或不适用理由`);
      }
    }
  }

  // Hands-on check: checklist claims 竞品实操 = 已验证, must have >=1 real 实操 evidence
  const handsOnItem = merged.checklist['竞品实操'];
  if (handsOnItem && classifyStatus(handsOnItem.value).state === 'verified' && handsOnCount === 0) {
    emit('docs_masquerading_as_hands_on', handsOnItem.target, handsOnItem.line, '交接核对「竞品实操」标为已验证，但不存在任何级别为「实操」的真实操作证据');
  }

  // Substantive artifact check: checklist claims 产物核验 = 已验证, cannot rely solely on shallow UI/200 checks
  const artifactItem = merged.checklist['产物核验'];
  if (artifactItem && classifyStatus(artifactItem.value).state === 'verified') {
    if (substantiveEvidenceCount === 0 && shallowOnlyEvidenceCount > 0) {
      emit('shallow_delivery_verification', artifactItem.target, artifactItem.line, '交接核对「产物核验」标为已验证，但证据仅凭按钮/接口200/截图判定成功，缺少实质结果核验');
    } else if (substantiveEvidenceCount === 0 && merged.evidence.length > 0 && !SUBSTANTIVE_DELIVERY_RE.test(artifactItem.value)) {
      emit('shallow_delivery_verification', artifactItem.target, artifactItem.line, '交接核对「产物核验」标为已验证，但未说明具体文件内容/流程状态/样本核验结果');
    }
  }

  // 5. Three separate statuses (文档齐备 / 产品实现 / 生产验证)
  const threeStateLabels = [
    ['docs_ready', '文档齐备'],
    ['implementation', '产品实现'],
    ['production_verified', '生产验证'],
  ];
  const statusReport = {};
  for (const [field, label] of threeStateLabels) {
    const entry = merged.threeState[field];
    if (!entry || isPlaceholder(entry.value)) {
      statusReport[field] = '缺失';
      emit('missing_three_state_report', merged.target, 0, `缺少三项分离状态汇报：${label}`);
    } else {
      const cls = classifyStatus(entry.value);
      statusReport[field] = cls.state === 'verified' ? '已验证'
        : cls.state === 'unverified' ? '未验证'
          : cls.state === 'skipped' ? '跳过'
            : cls.state === 'failed' ? '失败' : entry.value;
      if (cls.state === 'verified' && UNVERIFIED_TOKEN_RE.test(entry.value)) {
        emit('unverified_claimed_passed', entry.target, entry.line, `三态汇报「${label}」标为已验证但含待验证/未测字样`);
      }
    }
  }

  // Postdev consistency check
  if (stage === 'postdev' || statusReport.implementation === '已验证') {
    if (verifiedTestCount === 0) {
      emit('unverified_claimed_passed', merged.threeState.implementation?.target || merged.target, merged.threeState.implementation?.line || 0, '产品实现标为已验证或进入 postdev 验收，但无任何已验证的 T__ 复测记录');
    }
  }

  // Launch critical gates check
  const checkingLaunch = stage === 'launch' || statusReport.production_verified === '已验证' || merged.claimsLaunchable;
  if (checkingLaunch) {
    for (const cg of CRITICAL_GATES) {
      const entry = merged.criticalGates[cg.key];
      if (!entry || isPlaceholder(entry.value)) {
        emit('launch_blocked_by_critical_gate', merged.target, 0, `宣称可上线/生产验证，但缺少关键上线门禁判定：${cg.key}`);
        continue;
      }
      const cls = classifyStatus(entry.value);
      if (cls.state === 'failed' || cls.state === 'unverified' || cls.state === 'unknown') {
        emit('launch_blocked_by_critical_gate', entry.target, entry.line, `关键门禁「${cg.key}」未通过（${entry.value}），不得宣称可上线`);
      } else if (cls.state === 'skipped' && !hasExplanation(entry.value)) {
        emit('missing_reason_for_unverified_or_skip', entry.target, entry.line, `关键门禁「${cg.key}」标为跳过但缺少合理不适用理由`);
      }
    }
  }

  // 6. Relative local file link check
  if (checkLinks && baseDir) {
    const seen = new Set();
    for (const link of merged.localLinks) {
      const key = `${link.target}:${link.path}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const resolved = path.resolve(baseDir, link.path);
      if (!fs.existsSync(resolved)) {
        emit('dangling_local_link', link.target, link.line, `本地相对链接不存在: ${link.path}`, { soft: true });
      }
    }
  }

  return {
    ok: errors.length === 0,
    gate: GATE_NAME,
    mode,
    stage,
    structural_only: true,
    disclaimer: DISCLAIMER,
    status_report: statusReport,
    metrics: {
      files_scanned: docs.length,
      evidence_count: merged.evidence.length,
      hands_on_evidence_count: handsOnCount,
      requirement_count: merged.requirements.length,
      test_count: merged.tests.length,
      verified_test_count: verifiedTestCount,
      comparison_rows: merged.comparisonRows.length,
      checklist_items: checklistPresent,
      errors: errors.length,
      warnings: warnings.length,
    },
    errors,
    warnings,
  };
}

function discoverRecordFiles(dirPath) {
  const candidates = [];
  const subdirs = ['', 'docs', '0to1'];
  for (const sub of subdirs) {
    const fullDir = sub ? path.join(dirPath, sub) : dirPath;
    if (!fs.existsSync(fullDir) || !fs.statSync(fullDir).isDirectory()) continue;
    for (const name of fs.readdirSync(fullDir).sort()) {
      const fp = path.join(fullDir, name);
      if (!fs.statSync(fp).isFile()) continue;
      if (/\.(md|json)$/i.test(name) && /(?:research|ux|spec|acceptance|handoff|ship-card|project|record)/i.test(name)) {
        candidates.push(fp);
      }
    }
  }
  return [...new Set(candidates)];
}

function parseCliArgs(argv) {
  const opts = {
    files: [],
    dir: '',
    baseDir: '',
    stage: 'predev',
    mode: 'strict',
    projectId: '',
    checkLinks: true,
    compact: false,
    help: false,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--file' && argv[i + 1]) opts.files.push(argv[++i]);
    else if (arg === '--dir' && argv[i + 1]) opts.dir = argv[++i];
    else if (arg === '--base-dir' && argv[i + 1]) opts.baseDir = argv[++i];
    else if (arg === '--stage' && argv[i + 1]) opts.stage = argv[++i];
    else if (arg === '--mode' && argv[i + 1]) opts.mode = argv[++i];
    else if (arg === '--project-id' && argv[i + 1]) opts.projectId = argv[++i];
    else if (arg === '--no-check-links') opts.checkLinks = false;
    else if (arg === '--check-links') opts.checkLinks = true;
    else if (arg === '--compact') opts.compact = true;
    else if (arg === '-h' || arg === '--help') opts.help = true;
    else throw new Error(`未知或缺少参数值的选项: ${arg}`);
  }
  return opts;
}

function printUsage() {
  console.log([
    '用法: node research_ux_lint.mjs (--file <path> [...] | --dir <project-dir>) [选项]',
    '  --file <path>          指定单个或多个项目记录/规格文件（.md 或 .json，支持小项目单文件合写）',
    '  --dir <dir>            扫描项目根目录、docs/ 与 0to1/ 下的调研与 UX 验收文档',
    '  --base-dir <dir>       解析相对证据/交接链接的根目录（默认取 --dir 或首个 --file 所在目录）',
    '  --stage <stage>        predev（默认）| postdev | launch',
    '  --mode <mode>          strict（默认）| warn',
    '  --project-id <slug>    可选，校验文档项目标识一致以防跨项目污染',
    '  --no-check-links       跳过本地相对文件存在性检查',
    '  --compact              单行紧凑 JSON 输出',
  ].join('\n'));
}

export function runCli(argv = process.argv.slice(2)) {
  let opts;
  try {
    opts = parseCliArgs(argv);
  } catch (err) {
    console.log(JSON.stringify({
      ok: false,
      gate: GATE_NAME,
      mode: 'strict',
      metrics: { errors: 1, warnings: 0 },
      errors: [{ rule: 'cli_error', target: 'argv', line: 0, detail: err.message }],
      warnings: [],
    }));
    return 2;
  }

  if (opts.help) {
    printUsage();
    return 0;
  }

  if (!VALID_STAGES.has(opts.stage) || !VALID_MODES.has(opts.mode)) {
    console.log(JSON.stringify({
      ok: false,
      gate: GATE_NAME,
      mode: VALID_MODES.has(opts.mode) ? opts.mode : 'strict',
      metrics: { errors: 1, warnings: 0 },
      errors: [{ rule: 'cli_error', target: 'argv', line: 0, detail: `非法 stage(${opts.stage}) 或 mode(${opts.mode})` }],
      warnings: [],
    }));
    return 2;
  }

  const inputPaths = [...opts.files];
  if (opts.dir) {
    const resolvedDir = path.resolve(opts.dir);
    if (!fs.existsSync(resolvedDir) || !fs.statSync(resolvedDir).isDirectory()) {
      console.log(JSON.stringify({
        ok: false,
        gate: GATE_NAME,
        mode: opts.mode,
        metrics: { errors: 1, warnings: 0 },
        errors: [{ rule: 'path_not_found', target: opts.dir, line: 0, detail: `目录不存在: ${resolvedDir}` }],
        warnings: [],
      }));
      return 2;
    }
    inputPaths.push(...discoverRecordFiles(resolvedDir));
  }

  if (inputPaths.length === 0) {
    console.log(JSON.stringify({
      ok: false,
      gate: GATE_NAME,
      mode: opts.mode,
      metrics: { errors: 1, warnings: 0 },
      errors: [{ rule: 'no_input_files', target: opts.dir || 'argv', line: 0, detail: '未找到任何调研/UX 验收文档，请传入 --file 或检查 --dir' }],
      warnings: [],
    }));
    return 2;
  }

  const docs = [];
  for (const p of inputPaths) {
    const resolved = path.resolve(p);
    if (!fs.existsSync(resolved)) {
      console.log(JSON.stringify({
        ok: false,
        gate: GATE_NAME,
        mode: opts.mode,
        metrics: { errors: 1, warnings: 0 },
        errors: [{ rule: 'path_not_found', target: p, line: 0, detail: `文件不存在: ${resolved}` }],
        warnings: [],
      }));
      return 2;
    }
    const rawText = fs.readFileSync(resolved, 'utf8');
    const label = path.basename(resolved);
    if (resolved.endsWith('.json')) {
      try {
        docs.push(normalizeJsonRecord(JSON.parse(rawText), label));
      } catch (err) {
        console.log(JSON.stringify({
          ok: false,
          gate: GATE_NAME,
          mode: opts.mode,
          metrics: { errors: 1, warnings: 0 },
          errors: [{ rule: 'invalid_json', target: label, line: 0, detail: err.message }],
          warnings: [],
        }));
        return 2;
      }
    } else {
      docs.push(parseMarkdownRecord(rawText, label));
    }
  }

  const resolvedBaseDir = opts.baseDir
    ? path.resolve(opts.baseDir)
    : (opts.dir ? path.resolve(opts.dir) : path.dirname(path.resolve(inputPaths[0])));

  const report = lintRecords(docs, {
    stage: opts.stage,
    mode: opts.mode,
    baseDir: resolvedBaseDir,
    checkLinks: opts.checkLinks,
    projectId: opts.projectId || null,
  });

  console.log(opts.compact ? JSON.stringify(report) : JSON.stringify(report, null, 2));
  return report.ok ? 0 : 1;
}

const isMain = (() => {
  if (!process.argv[1]) return false;
  try {
    return fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
  }
})();
if (isMain) {
  process.exit(runCli());
}
