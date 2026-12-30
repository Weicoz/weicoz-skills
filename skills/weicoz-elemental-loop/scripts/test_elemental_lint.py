#!/usr/bin/env python3
import datetime
import pathlib
import tempfile
import unittest

import elemental_lint as el


VALID_PRINCIPLES = """# 设计原则

## P1 — 确定性脚本优先于提示词约束

- **规则**：当同类规则可以通过脚本拦截与通过自然语言提醒冲突时，优先选择脚本拦截。
- **依据**：长上下文下纯文字规范易漂移，脚本退出码提供客观事实。
- **裁决样例**：拒绝把新发现的 SQL 安全禁令仅写入 AGENTS.md，改为新增 lint 规则。

## P2 — 先核验基线再做优化

- **规则**：当直觉优化与实测基线冲突时，优先先测出可复现基线。
- **依据**：无基线优化无法证明收益，易引入隐性回退。
- **裁决样例**：拒绝未测 P95 耗时直接引入缓存层的提案。

## P3 — 单一真源禁止双写

- **规则**：当单源引用与多处复制便利冲突时，优先选择单一真源。
- **依据**：多处副本必然漂移并放大维护成本。
- **裁决样例**：拒绝在业务仓复制工厂规范全文，改为引用链接。
"""

VALID_GOALS = """# 项目目标

## 项目总目标

### G1 — 离线门禁全量通过率

- **指标**：核心离线回归用例通过率（%）
- **基线**：100%（实测日期：2026-12-20）
- **目标**：持续保持 100%（2027-03-31 前每次提交必过）
- **护栏**：全量离线回归耗时不得超过 120s
- **测法**：`python3 -I tools/triage/verify_all.py`

## 子系统目标

### 静态检查子系统 -> G1

- **指标**：关键安全红线漏检数（条）
- **基线**：0 条（实测日期：2026-12-20）
- **目标**：保持 0 条（持续）
- **护栏**：在样本业务仓实扫误报数必须为 0
- **测法**：`python3 -I scripts/lint.py --self-test`
"""

VALID_RESEARCH = """# 实证研究：评估增量检查缓存

- **日期**：2026-12-29
- **裁决**：reject
- **提出方**：工程复盘

## 可证伪声明

引入文件哈希缓存将使 `G1` 回归耗时下降 30%，且不违反 `P1` 与 `P2`。

## 证据

实测全量回归仅 18s（P95 21s），远低于护栏 120s，无需引入缓存复杂度。
"""


class TestElementalLint(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "docs" / "research").mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_valid(self) -> None:
        (self.root / "docs" / "PRINCIPLES.md").write_text(VALID_PRINCIPLES, encoding="utf-8")
        (self.root / "docs" / "GOALS.md").write_text(VALID_GOALS, encoding="utf-8")
        (self.root / "docs" / "research" / "2026-12-29-cache.md").write_text(
            VALID_RESEARCH, encoding="utf-8"
        )

    def test_valid_passes_strict(self) -> None:
        self._write_valid()
        res = el.check_project(self.root, as_of=datetime.date(2026, 12, 30), strict=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["metrics"]["principles_count"], 3)
        self.assertEqual(res["metrics"]["goals_count"], 1)
        self.assertEqual(res["metrics"]["subsystem_goals_count"], 1)
        self.assertEqual(res["metrics"]["verdicts"]["reject"], 1)

    def test_empty_guardrail_and_unknown_ref_blocked(self) -> None:
        self._write_valid()
        bad_goals = VALID_GOALS.replace("全量离线回归耗时不得超过 120s", "无")
        (self.root / "docs" / "GOALS.md").write_text(bad_goals, encoding="utf-8")
        bad_research = VALID_RESEARCH.replace("`P2`", "`P9`")
        (self.root / "docs" / "research" / "2026-12-29-cache.md").write_text(
            bad_research, encoding="utf-8"
        )
        res = el.check_project(self.root, as_of=datetime.date(2026, 12, 30))
        rules = {e["rule"] for e in res["errors"]}
        self.assertFalse(res["ok"])
        self.assertIn("empty_goal_field", rules)
        self.assertIn("unknown_principle_ref", rules)

    def test_invalid_verdict_and_stale_baseline(self) -> None:
        self._write_valid()
        bad_research = VALID_RESEARCH.replace("reject", "reject but adapt")
        (self.root / "docs" / "research" / "2026-12-29-cache.md").write_text(
            bad_research, encoding="utf-8"
        )
        res = el.check_project(self.root, as_of=datetime.date(2027, 6, 1))
        self.assertIn("invalid_verdict", {e["rule"] for e in res["errors"]})
        self.assertIn("stale_baseline", {w["rule"] for w in res["warnings"]})

    def test_init_scaffolds_and_blocks_until_filled(self) -> None:
        fresh = self.root / "fresh"
        fresh.mkdir()
        rc = el.cmd_init(fresh)
        self.assertEqual(rc, 0)
        res = el.check_project(fresh, as_of=datetime.date(2026, 12, 30))
        self.assertFalse(res["ok"])
        self.assertIn("unfilled_placeholder", {e["rule"] for e in res["errors"]})


if __name__ == "__main__":
    unittest.main()
