import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

import {
  GATE_NAME,
  lintRecords,
  normalizeJsonRecord,
  parseMarkdownRecord,
} from './research_ux_lint.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SCRIPT_PATH = path.join(__dirname, 'research_ux_lint.mjs');

function makeTempProject() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'research-ux-lint-'));
  fs.mkdirSync(path.join(dir, 'evidence'), { recursive: true });
  fs.mkdirSync(path.join(dir, 'docs'), { recursive: true });
  fs.mkdirSync(path.join(dir, '0to1'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'evidence', 'e01.md'), '# E01 notes\n', 'utf8');
  fs.writeFileSync(path.join(dir, 'evidence', 'e02.md'), '# E02 notes\n', 'utf8');
  fs.writeFileSync(path.join(dir, 'evidence', 't01-retest.md'), '# T01 retest\n', 'utf8');
  fs.writeFileSync(path.join(dir, 'docs', 'project.md'), '# Project\n', 'utf8');
  fs.writeFileSync(path.join(dir, 'docs', 'guide.md'), '# Guide\n', 'utf8');
  fs.writeFileSync(path.join(dir, '0to1', 'ship-card.md'), '# Ship Card\n', 'utf8');
  return dir;
}

const VALID_PREDEV_MD = `# 示例项目调研与 UX 验收记录

## 1. 立项基本信息
- 项目：example-table-tool
- 日期：2026-12-24
- 负责人：调研负责方 / 执行负责方
- 市场：US
- 目标用户：跨境独立卖家财务对账人员
- 触发场景：每月对账把多页账单 PDF 转成可汇总 CSV
- 已有替代：人工复制粘贴与免费在线 PDF 转表格工具
- 失败代价：每月手工修错列耗时 3 小时且易漏行对不上账
- 付款人：财务本人或小微店铺负责人
- 触达路径：垂直跨境卖家社区干货贴与长尾搜索词
- 成功与停止指标：30 天内 >=10 笔陌生人实付且转化率 >=1%，未达则归档止损
- 反证：若现有免费工具对复杂跨页表格准确率已达 98% 且免注册导出，则推翻立项
- 未知项：付费墙卡在第 1 份完整导出还是第 2 份（建议第 1 份预览后卡导出；由调研负责方在首周 20 访客验证）

## 2. 竞品实操证据
### E01
- 证据来源与级别：实操（https://competitor-a.example/tool ，2026-12-24）
- 环境：Desktop Chrome 1440x900
- 输入：正常样本（2 页脱敏 24 行表格 PDF）
- 复现步骤：进入首页 → 点示例 → 上传正常样本 → 预览表格 → 点导出 CSV
- 反馈与输出：3 秒出预览，导出需登录并弹月订阅墙；未获购买授权停在付款前
- 产物核验：逐行核对预览 24 行字段对齐，跨页合并不丢行
- 证据位置：evidence/e01.md
- 未测范围：未测真实扣款后的最终下载文件与移动端

### E02
- 证据来源与级别：实操（https://competitor-b.example/free ，2026-12-24）
- 环境：Mobile 390x844
- 输入：异常样本（含合并单元格与乱码页）
- 复现步骤：移动端上传异常样本 → 转换 → 刷新页面
- 反馈与输出：无错误引导；刷新后已传文件清空
- 产物核验：下载 CSV 仅 12/24 行且错列，复现两次结果一致
- 证据位置：evidence/e02.md
- 未测范围：未测超过 50 页大文件

## 3. 证据对照表与 UX/业务规格
| 证据编号 | 用户问题 | 采用/舍弃/改进理由 | 需求编号 | 验收编号 |
| :--- | :--- | :--- | :--- | :--- |
| E01 | 一次性用户抗拒强登与月订阅 | 改进：免登录先预览，一次性点数包解锁导出 | R01 | T01 |
| E02 | 异常表错列且刷新丢文件 | 改进：异常行高亮并在刷新后恢复草稿 | R02 | T02 |

- 免费竞品已解决与付费理由：免费竞品已解决简单单页转换；用户为复杂跨页 24 行零错列校验与免订阅一次性买断付费

### R01
- 关联证据：E01
- 取舍与影响：采用免登录预览 + 一次性解锁；降低首屏阻力
- 用户故事：访客无需注册即可预览校验摘要，再付费导出全量 CSV

### R02
- 关联证据：E02
- 取舍与影响：改进异常行提示与刷新恢复
- 用户故事：移动端上传异常表后可见报错行号且刷新不丢失任务

## 4. 验收追踪
### T01
- 关联需求：R01
- 给定：2 页脱敏 24 行正常样本
- 操作：Desktop 与 Mobile 免登录预览并沙箱解锁导出
- 预期：导出 CSV 24 行零错列，刷新不丢状态
- 实际：未验证（处于开工前阶段，尚未编写代码）
- 证据：待补
- 缺口与补验责任：实现完成后由项目执行方用同一样本复测并填报

### T02
- 关联需求：R02
- 给定：异常样本（合并单元格）
- 操作：Mobile 390px 上传并刷新
- 预期：高亮异常行且刷新保留状态
- 实际：未验证（处于开工前阶段，尚未编写代码）
- 证据：待补
- 缺口与补验责任：实现完成后由项目执行方在真机与小屏补测

## 5. 交接核对
- 需求证据：已验证（已分栏记录搜索、评价与竞品标价并附原始日期）
- 竞品实操：已验证（E01/E02 已完成桌面与移动同输入实操；付款后流程未获购买授权停在付款前）
- 产物核验：已验证（已逐行核验 E01 预览 24 行与 E02 导出 CSV 错列缺陷）
- UX：已验证（已产出桌面/移动主链、空态/异常态/刷新恢复与竞品体验分列）
- 业务与定价：已验证（已明示免费边界、P95 成本假设与待证假设责任人）
- 服务与隐私：已验证（已明示临时文件 24h 自动删除与零 PII 入证据包）
- 测试：未验证（开工前尚未实现，待开发后按 T01/T02 同样本复测）
- 观测：未验证（尚未上线，待部署后核查 48h/7d/14d 漏斗复盘）

## 6. 三项分离状态
- 文档齐备：已验证（调研、实操证据、UX 规格与交接文档齐全）
- 产品实现：未验证（尚未开始编码）
- 生产验证：未验证（尚未上线部署）

## 7. 交接链接
- 项目总导航：docs/project.md
- 使用与恢复指南：docs/guide.md
- 阶段决策卡：0to1/ship-card.md
`;

test('passes valid predev single-file small-project spec and marks structural_only', () => {
  const dir = makeTempProject();
  try {
    const doc = parseMarkdownRecord(VALID_PREDEV_MD, 'spec.md');
    const res = lintRecords([doc], { stage: 'predev', mode: 'strict', baseDir: dir, projectId: 'example-table-tool' });
    assert.equal(res.ok, true, JSON.stringify(res.errors));
    assert.equal(res.gate, GATE_NAME);
    assert.equal(res.structural_only, true);
    assert.match(res.disclaimer, /不替代/);
    assert.equal(res.metrics.hands_on_evidence_count, 2);
    assert.equal(res.status_report.docs_ready, '已验证');
    assert.equal(res.status_report.implementation, '未验证');
    assert.equal(res.status_report.production_verified, '未验证');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('allows legitimate skipped/blocked items for free local tool at launch stage without forcing payment', () => {
  const dir = makeTempProject();
  try {
    const freeToolJson = normalizeJsonRecord({
      project: 'local-csv-formatter',
      kickoff: {
        目标用户: '需要离线清理导出表格的运营人员',
        触发场景: '拿到乱码 CSV 需要立刻本地转 UTF-8',
        已有替代: '手动用 Excel 另存编码',
        失败代价: '导入系统报错浪费 30 分钟',
        付款人: '免费工具无付款人（作为引流微工具）',
        触达路径: '开源社区与技术博客',
        成功与停止指标: '14 天 200 次有效本地转换，未达则归档',
        反证: '用户更偏好直接用系统自带文本工具',
        未知项: '超大 50MB 文件浏览器内存上限（建议 20MB 提示；执行方压测）',
      },
      evidence: [
        {
          id: 'E01',
          level: '实操',
          source: 'https://free-competitor.example/csv',
          environment: 'Desktop Chrome',
          input: '正常样本 100 行 GBK CSV',
          steps: '上传样本并点转换下载',
          output: '成功导出但强制上传服务器',
          artifact_check: '逐行核验下载文件 100 行字符完整无乱码',
          evidence_path: 'evidence/e01.md',
          untested: '未测 Safari 移动端',
        },
      ],
      requirements: [
        { id: 'R01', evidence_ids: ['E01'], tradeoff: '采用纯浏览器本地转换不上传', story: '本地离线转 UTF-8 CSV' },
      ],
      tests: [
        {
          id: 'T01',
          requirement_ids: ['R01'],
          expected: '100 行 CSV 内容完整零乱码且断网可用',
          actual: '已验证：断网实测导出 100 行 CSV 内容完整与原样本行数一致',
          evidence_path: 'evidence/t01-retest.md',
          gap_and_owner: '移动端 Safari 待后续补测',
        },
      ],
      comparison: [
        { evidence_ids: ['E01'], user_problem: '不愿上传敏感 CSV', rationale: '采用纯本地离线处理', requirement_ids: ['R01'], test_ids: ['T01'] },
      ],
      checklist: {
        需求证据: '已验证（已记录社区吐槽与日期）',
        竞品实操: '已验证（已完成 E01 同输入实操）',
        产物核验: '已验证（已核对 100 行 CSV 导出内容）',
        UX: '已验证（单页拖拽与空态/异常态齐备）',
        业务与定价: '跳过（纯本地免费微工具，无定价与付费墙）',
        服务与隐私: '已验证（零后端上传，全部浏览器本地完成）',
        测试: '已验证（T01 同样本断网复测通过）',
        观测: '未验证（上线后 48h 补采前端匿名事件统计）',
      },
      status_report: {
        docs_ready: '已验证',
        implementation: '已验证',
        production_verified: '已验证',
      },
      critical_gates: {
        关键交付: '已验证（100 行 CSV 内容完整一致）',
        账户隔离: '跳过（无登录与账户体系，纯本地工具）',
        隐私清理: '已验证（零服务端存储，关闭页面即释放内存）',
        收款链路: '跳过（纯免费工具，无任何收款模块）',
      },
    }, 'free-tool.json');

    const res = lintRecords([freeToolJson], { stage: 'launch', mode: 'strict', baseDir: dir, projectId: 'local-csv-formatter' });
    assert.equal(res.ok, true, JSON.stringify(res.errors));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('blocks docs masquerading as hands-on and shallow delivery verification', () => {
  const dir = makeTempProject();
  try {
    const badMd = VALID_PREDEV_MD
      .replace('证据来源与级别：实操（https://competitor-a.example/tool', '证据来源与级别：页面说明（https://competitor-a.example/tool')
      .replace('证据来源与级别：实操（https://competitor-b.example/free', '证据来源与级别：实操（仅看官网定价页未实际操作')
      .replace('产物核验：逐行核对预览 24 行字段对齐，跨页合并不丢行', '产物核验：按钮可点，页面截图正常')
      .replace('产物核验：下载 CSV 仅 12/24 行且错列，复现两次结果一致', '产物核验：接口返回 200 OK，toast 提示成功')
      .replace('产物核验：已验证（已逐行核验 E01 预览 24 行与 E02 导出 CSV 错列缺陷）', '产物核验：已验证（点击按钮和截图正常）');

    const doc = parseMarkdownRecord(badMd, 'bad-hands-on.md');
    const res = lintRecords([doc], { stage: 'predev', mode: 'strict', baseDir: dir });
    assert.equal(res.ok, false);
    const rules = new Set(res.errors.map((e) => e.rule));
    assert.ok(rules.has('docs_masquerading_as_hands_on'), `missing docs_masquerading_as_hands_on in ${[...rules]}`);
    assert.ok(rules.has('shallow_delivery_verification'), `missing shallow_delivery_verification in ${[...rules]}`);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('blocks dangling E/R/T refs, broken local file links, and unverified masquerading as passed', () => {
  const dir = makeTempProject();
  try {
    const brokenMd = VALID_PREDEV_MD
      .replace('| E01 | 一次性用户抗拒强登与月订阅 | 改进：免登录先预览，一次性点数包解锁导出 | R01 | T01 |', '| E99 | 一次性用户抗拒强登与月订阅 | 改进：免登录先预览 | R99 | T99 |')
      .replace('证据位置：evidence/e01.md', '证据位置：evidence/missing-file.md')
      .replace('实际：未验证（处于开工前阶段，尚未编写代码）', '实际：已验证（待验证真机）')
      .replace('测试：未验证（开工前尚未实现，待开发后按 T01/T02 同样本复测）', '测试：未验证');

    const doc = parseMarkdownRecord(brokenMd, 'broken.md');
    const res = lintRecords([doc], { stage: 'predev', mode: 'strict', baseDir: dir });
    assert.equal(res.ok, false);
    const rules = new Set(res.errors.map((e) => e.rule));
    assert.ok(rules.has('dangling_evidence_ref'));
    assert.ok(rules.has('dangling_requirement_ref'));
    assert.ok(rules.has('dangling_test_ref'));
    assert.ok(rules.has('dangling_local_link'));
    assert.ok(rules.has('unverified_claimed_passed'));
    assert.ok(rules.has('missing_reason_for_unverified_or_skip'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('blocks launch claim when critical gates fail or three-state report is missing', () => {
  const dir = makeTempProject();
  try {
    const badLaunchMd = VALID_PREDEV_MD
      .replace('产品实现：未验证（尚未开始编码）', '产品实现：已验证')
      .replace('生产验证：未验证（尚未上线部署）', '生产验证：已验证')
      + '\n## 关键上线门禁\n- 关键交付：已验证（24 行一致）\n- 账户隔离：已验证（隔离通过）\n- 隐私清理：未验证（定时任务尚未配置）\n- 收款链路：失败（Webhook 验签 400）\n';

    const doc = parseMarkdownRecord(badLaunchMd, 'bad-launch.md');
    const res = lintRecords([doc], { stage: 'launch', mode: 'strict', baseDir: dir });
    assert.equal(res.ok, false);
    const rules = new Set(res.errors.map((e) => e.rule));
    assert.ok(rules.has('unverified_claimed_passed'));
    assert.ok(rules.has('launch_blocked_by_critical_gate'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('blocks sensitive secrets (redacted), private paths, and cross-project contamination', () => {
  const dir = makeTempProject();
  try {
    const fakeKey = 'sk-' + 'AbCdEfGhIjKlMnOpQrStUvWx';
    const fakeUserPath = ['', 'Users', 'alice', 'private', 'secret.txt'].join('/');
    const leakyMd = VALID_PREDEV_MD
      .replace('复现步骤：进入首页', `复现步骤：沿用上个项目的临时授权进入首页，并用 ${fakeKey} 请求`)
      .replace('未测范围：未测超过 50 页大文件', `未测范围：参考 ${fakeUserPath}`);

    const doc = parseMarkdownRecord(leakyMd, 'leaky.md');
    const res = lintRecords([doc], { stage: 'predev', mode: 'strict', baseDir: dir, projectId: 'another-project' });
    assert.equal(res.ok, false);
    const secretErrs = res.errors.filter((e) => e.rule === 'sensitive_data_in_evidence');
    assert.ok(secretErrs.length >= 2);
    for (const se of secretErrs) assert.equal(se.detail, 'redacted');
    assert.ok(!JSON.stringify(res).includes(fakeKey), 'secret must never leak in JSON output');
    assert.ok(res.errors.some((e) => e.rule === 'cross_project_contamination'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('CLI supports --dir multi-file mode, --compact JSON, and dual exit codes 0/1/2', () => {
  const dir = makeTempProject();
  try {
    const recordPath = path.join(dir, 'docs', 'research-ux-record.md');
    fs.writeFileSync(recordPath, VALID_PREDEV_MD, 'utf8');

    // Exit 0 + --compact
    const okOut = execFileSync(process.execPath, [SCRIPT_PATH, '--dir', dir, '--stage', 'predev', '--compact'], { encoding: 'utf8' });
    assert.equal(okOut.trim().split('\n').length, 1);
    const okJson = JSON.parse(okOut);
    assert.equal(okJson.ok, true);
    assert.equal(okJson.gate, GATE_NAME);

    // Exit 1 on missing evidence
    const emptySpec = path.join(dir, 'docs', 'empty-spec.md');
    fs.writeFileSync(emptySpec, '# 空规格\n- 项目：demo\n', 'utf8');
    let failExit = 0;
    let failOut = '';
    try {
      execFileSync(process.execPath, [SCRIPT_PATH, '--file', emptySpec, '--compact'], { encoding: 'utf8' });
    } catch (err) {
      failExit = err.status;
      failOut = err.stdout;
    }
    assert.equal(failExit, 1);
    assert.equal(JSON.parse(failOut).ok, false);

    // Exit 2 on nonexistent path
    let errExit = 0;
    let errOut = '';
    try {
      execFileSync(process.execPath, [SCRIPT_PATH, '--file', path.join(dir, 'nope.md')], { encoding: 'utf8' });
    } catch (err) {
      errExit = err.status;
      errOut = err.stdout;
    }
    assert.equal(errExit, 2);
    assert.equal(JSON.parse(errOut).ok, false);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('allows legitimate blocked hands-on when competitor requires purchase without forcing payment', () => {
  const dir = makeTempProject();
  try {
    const blockedMd = VALID_PREDEV_MD
      .replace('证据来源与级别：实操（https://competitor-a.example/tool', '证据来源与级别：页面说明（https://competitor-a.example/tool')
      .replace('证据来源与级别：实操（https://competitor-b.example/free', '证据来源与级别：未验证（https://competitor-b.example/free')
      .replace('竞品实操：已验证（E01/E02 已完成桌面与移动同输入实操；付款后流程未获购买授权停在付款前）', '竞品实操：未验证（全部对标竞品须先绑卡付费且未获购买授权，停在付款前；待立项获批后按单次授权补测）')
      .replace('产物核验：已验证（已逐行核验 E01 预览 24 行与 E02 导出 CSV 错列缺陷）', '产物核验：未验证（未获购买授权无法导出付费文件；待沙箱或立项批准后补测）');

    const doc = parseMarkdownRecord(blockedMd, 'blocked-predev.md');
    const res = lintRecords([doc], { stage: 'predev', mode: 'strict', baseDir: dir });
    assert.equal(res.ok, true, JSON.stringify(res.errors));
    assert.equal(res.metrics.hands_on_evidence_count, 0);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('aggregates multi-file split across docs/ and 0to1/ in --dir mode cleanly', () => {
  const dir = makeTempProject();
  try {
    const splitIdx = VALID_PREDEV_MD.indexOf('## 4. 验收追踪');
    const part1 = VALID_PREDEV_MD.slice(0, splitIdx);
    const part2 = VALID_PREDEV_MD.slice(splitIdx);
    fs.writeFileSync(path.join(dir, 'docs', 'research-spec.md'), part1, 'utf8');
    fs.writeFileSync(path.join(dir, '0to1', 'ship-card.md'), part2, 'utf8');

    const out = execFileSync(process.execPath, [SCRIPT_PATH, '--dir', dir, '--stage', 'predev', '--project-id', 'example-table-tool', '--compact'], { encoding: 'utf8' });
    const payload = JSON.parse(out);
    assert.equal(payload.ok, true, JSON.stringify(payload.errors));
    assert.ok(payload.metrics.files_scanned >= 2);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('CLI executes cleanly when invoked through a symlinked skill directory', () => {
  const dir = makeTempProject();
  try {
    const symlinkScript = path.join(dir, 'linked_lint.mjs');
    fs.symlinkSync(SCRIPT_PATH, symlinkScript);
    const helpOut = execFileSync(process.execPath, [symlinkScript, '--help'], { encoding: 'utf8' });
    assert.match(helpOut, /用法: node research_ux_lint\.mjs/);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
