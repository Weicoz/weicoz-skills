"""Offline route contracts. No installed skills or network required."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from route import route


class Flow(unittest.TestCase):
    def test_phases(self):
        for task, stage in [
            ("新项目，设计一个日程后台，后续补操作反馈", "explore"),
            ("设计一个日程后台", "explore"),
            ("帮我做个日程页", "explore"),
            ("设计后台接口", "skip"),
            ("只查四站，给预约页找方向", "reference"),
            ("只改后端索引", "skip"),
            ("仅改按钮文案", "skip"),
            ("整理用户反馈表并更新数据库", "skip"),
            ("已选数据库引擎，调校索引", "skip"),
            ("$weicoz-ui-style-flow 纯后端，无界面变化", "skip"),
        ]:
            with self.subTest(task=task), patch("route.read_skill", side_effect=AssertionError):
                result = route(task)
                self.assertEqual(result["stage"], stage)
                self.assertFalse(result["steps"])

    def test_duties(self):
        for task, stage, expected in [
            ("已选 L1 和 S1，沿用品牌直接出稿", "selected", ["better-motion"]),
            ("沿用之前选好的组合直接出稿", "selected", ["better-motion"]),
            ("登录页看起来很乱，帮我优化一下", "local", ["impeccable polish"]),
            ("修复抽屉动画中断，同时加按钮按压反馈", "local", ["improve-animations interrupt", "better-motion"]),
            ("只用 Emil 做按钮按压反馈", "local", ["emil-design-eng"]),
            ("仅用 Jakub 修按钮命中和整页视觉精修", "local", ["better-accessibility"]),
            ("沿用选稿，静态原型", "selected", []),
            ("已选方案，只调抽屉反向，不改布局", "local", ["improve-animations interrupt"]),
            ("按钮点不中，检查命中", "local", ["better-accessibility"]),
            ("整页视觉审查，含图标", "local", ["impeccable critique"]),
            ("审计整页视觉", "local", ["impeccable audit"]),
            ("只做整页动效", "local", ["impeccable animate"]),
            ("SVG 图内反馈与减弱动态", "local", ["better-accessibility", "better-motion"]),
            ("整页精修、按钮热区和抽屉回跳", "local",
             ["better-accessibility", "improve-animations interrupt", "impeccable polish"]),
            ("只改图标细节", "local", ["better-ui"]),
            ("按钮按压反馈和转场节奏", "local", ["emil-design-eng"]),
            ("拆解这个弹窗动效叫什么", "local", ["animation-vocabulary"]),
            ("已有动画掉帧", "local", ["improve-animations performance"]),
            ("已选稿，只查命中，跳过整页视觉和动效", "local", ["better-accessibility"]),
            ("只修按钮命中，不做整页视觉精修", "local", ["better-accessibility"]),
        ]:
            with self.subTest(task=task):
                result = route(task, roots=[])
                self.assertEqual(result["stage"], stage)
                self.assertEqual([(s["name"]+" "+s["command"]).strip() for s in result["steps"]], expected)
                self.assertTrue(all(s["status"] == "builtin" for s in result["steps"]))

    def test_counterexamples_and_variants(self):
        """Five counterexamples from post-1.1.0 audit plus synonym/scope variants in auto & explicit local."""
        cases = [
            # 5 exact counterexamples
            ("不动前端布局只修按钮命中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("沿用选稿对接后台接口补操作反馈", "selected", ["better-motion"], ["transitions.md"], ["compare"]),
            ("不要做整页视觉精修只修按钮命中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("修复抽屉反向和 SVG 图例切换反馈", "local", ["improve-animations interrupt", "better-motion"],
             ["INTERRUPT.md", "RULES.md", "transitions.md"], ["diagram"]),
            ("只查热区和抽屉反向", "local", ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "INTERRUPT.md", "RULES.md"], []),
            # Synonym & structural variants (guard against hardcoding)
            ("不改界面布局，只查触控热区", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("不动 UI 布局只处理点击区域", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("前端布局不动，只修按钮点不中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("保留现有前端布局，只修按钮命中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("沿用现有方向，联调后台服务并补交互反馈", "selected", ["better-motion"], ["transitions.md"], ["compare"]),
            ("按原稿接入后台任务后补保存反馈，不重新选稿", "selected", ["better-motion"], ["transitions.md"], ["compare"]),
            ("已选 L2 方案，对接后台脚本，补按钮点击反馈", "selected", ["better-motion"], ["transitions.md"], ["compare"]),
            ("别做整页视觉优化只查按钮热区", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("不用进行整页精修，只处理按钮命中区域", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("排除整页视觉精修只修按钮命中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("整页视觉精修不用做，只修按钮命中", "local", ["better-accessibility"], ["hit-areas.md"], []),
            ("排班页视觉优化里，只查热区和抽屉反向", "local",
             ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "INTERRUPT.md", "RULES.md"], []),
            ("修弹窗打断并补 SVG 图内状态变化反馈", "local",
             ["improve-animations interrupt", "better-motion"],
             ["INTERRUPT.md", "RULES.md", "transitions.md"], ["diagram"]),
            ("解决抽屉回跳与图例内部状态切换", "local",
             ["improve-animations interrupt", "better-motion"],
             ["INTERRUPT.md", "RULES.md", "transitions.md"], ["diagram"]),
            ("已有过渡卡顿，同时修 SVG 示意图联动反馈", "local",
             ["improve-animations performance", "better-motion"],
             ["PERFORMANCE.md", "RULES.md", "transitions.md"], ["diagram"]),
            ("只修按钮命中与抽屉回跳", "local",
             ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "INTERRUPT.md", "RULES.md"], []),
            ("仅查触控热区、键盘焦点和抽屉中断", "local",
             ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "focus-and-keyboard.md", "INTERRUPT.md", "RULES.md"], []),
            ("只修热区和按钮保存反馈", "local",
             ["better-accessibility", "better-motion"],
             ["hit-areas.md", "transitions.md"], []),
            ("只修按钮命中和整页视觉精修", "local",
             ["better-accessibility", "impeccable polish"],
             ["hit-areas.md", "reference/polish.md", "reference/craft-floor.md"], []),
            ("沿用已选排班页，只修按钮命中与抽屉反向，保留品牌、业务和布局，交付双视口反向、焦点及减弱动态实测。", "local",
             ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "focus-and-keyboard.md", "motion-and-zoom.md", "INTERRUPT.md", "RULES.md"], []),
            ("不要做整页视觉精修，也不改布局，只修按钮命中", "local",
             ["better-accessibility"], ["hit-areas.md"], []),
            ("仅处理按钮命中，排除整页视觉精修", "local",
             ["better-accessibility"], ["hit-areas.md"], []),
            ("不动前端界面布局，只查按钮热区和抽屉反向", "local",
             ["better-accessibility", "improve-animations interrupt"],
             ["hit-areas.md", "INTERRUPT.md", "RULES.md"], []),
            ("沿用选稿，不要重新选稿，对接后台接口，修抽屉反向和 SVG 图例切换反馈", "selected",
             ["improve-animations interrupt", "better-motion"],
             ["INTERRUPT.md", "RULES.md", "transitions.md"], ["compare", "diagram"]),
        ]
        for task, auto_stage, expected_steps, expected_files, required_checks in cases:
            for mode, want_stage in [("auto", auto_stage), ("local", "local")]:
                with self.subTest(task=task, mode=mode):
                    result = route(task, roots=[], stage=mode)
                    self.assertEqual(result["stage"], want_stage)
                    self.assertEqual([(s["name"] + " " + s["command"]).strip() for s in result["steps"]], expected_steps)
                    actual_files = [f for s in result["steps"] for f in s["files"] if f != "SKILL.md"]
                    self.assertEqual(actual_files, expected_files)
                    for chk in required_checks:
                        if mode == "local" and chk == "compare":
                            continue
                        self.assertIn(chk, result["checks"])
                    if "后台接口" in task or "后台服务" in task or "后台任务" in task or "后台脚本" in task:
                        self.assertNotIn("onboarding", result["checks"])

    def test_original_supplement(self):
        """Replay the nine original probes with their punctuation and stage overrides."""
        for task, mode, stage, steps in [
            ("不动前端布局，只修按钮命中", "auto", "local", ["better-accessibility"]),
            ("沿用选稿，对接后台接口，补核心操作反馈", "auto", "selected", ["better-motion"]),
            ("不要做整页视觉精修，只修按钮命中", "auto", "local", ["better-accessibility"]),
            ("修复抽屉反向和 SVG 图例切换反馈", "local", "local", ["improve-animations interrupt", "better-motion"]),
            ("只查热区和抽屉反向", "local", "local", ["better-accessibility", "improve-animations interrupt"]),
            ("仅抽屉反向", "local", "local", ["improve-animations interrupt"]),
            ("补 SVG 图例切换反馈", "local", "local", ["better-motion"]),
            ("只修按钮命中", "local", "local", ["better-accessibility"]),
            ("只改后端索引", "auto", "skip", []),
        ]:
            with self.subTest(task=task, mode=mode):
                result = route(task, roots=[], stage=mode)
                self.assertEqual(result["stage"], stage)
                self.assertEqual([(s["name"] + " " + s["command"]).strip() for s in result["steps"]], steps)
                self.assertNotIn("onboarding", result["checks"])

    def test_clause_scope(self):
        hit = ["better-accessibility"]
        interrupt = ["improve-animations interrupt"]
        performance = ["improve-animations performance"]
        motion = ["better-motion"]
        polish = ["impeccable polish"]
        for task, stage, steps, extra in [
            ("只查热区，不要修抽屉反向", "local", hit, []),
            ("抽屉反向已修好，这次只查热区", "local", hit, []),
            ("修复抽屉反向，不用做 SVG 图例切换反馈", "local", interrupt, []),
            ("抽屉交互反馈卡顿，请修复", "local", performance, []),
            ("只修两项：按钮命中，整页视觉精修", "local", hit + polish, []),
            ("沿用数据库设计，优化后台接口", "skip", [], []),
            ("沿用选稿，对接后台接口，操作反馈不用做", "selected", [], []),
            ("不动前端的布局，只修按钮命中", "local", hit, []),
            ("仅查点击区域，弹窗回跳不必处理", "local", hit, []),
            ("弹窗中断已经解决了；本次仅检查触控热区", "local", hit, []),
            ("抽屉反向和整页精修是背景，本次只查热区", "local", hit, []),
            ("修弹窗回跳，跳过示意图内部状态变化", "local", interrupt, []),
            ("修抽屉打断，SVG 图内联动反馈无需处理", "local", interrupt, []),
            ("按钮点击反馈掉帧，请帮忙优化", "local", performance, []),
            ("请修复，弹窗操作反馈卡顿", "local", performance, []),
            ("仅处理以下两点: 触控热区, 整页美化", "local", hit + polish, []),
            ("仅查三项：按钮命中、抽屉中断，整页视觉精修", "local", hit + interrupt + polish, []),
            ("沿用原数据库方案，优化后端索引", "skip", [], []),
            ("沿用接口设计，调整后台服务", "skip", [], []),
            ("按原稿联调后台服务，交互反馈无需处理", "selected", [], []),
            ("沿用选稿，暂时不做操作反馈", "selected", [], []),
            ("不改现有界面的布局，仅查点击区域", "local", hit, []),
            ("保留 UI 的布局，只查按钮热区", "local", hit, []),
            ("只查触控热区不修弹窗中断", "local", hit, []),
            ("修复弹窗回跳不用做 SVG 图例切换反馈", "local", interrupt, []),
            ("沿用选稿不做操作反馈", "selected", [], []),
            ("沿用原稿，无操作反馈", "selected", [], []),
            ("抽屉回跳修复完毕，这次查按钮热区", "local", hit, []),
            ("不改界面的布局修复按钮命中", "local", hit, []),
            ("按钮命中和抽屉反向分别修复", "local", hit + interrupt, []),
            ("沿用选稿不重新选稿对接后台接口补操作反馈", "selected", motion, []),
            ("沿用选稿，操作反馈不用再做", "selected", [], []),
            ("沿用选稿，交互反馈不必补了", "selected", [], []),
            ("只查热区，抽屉反向不需要再修了", "local", hit, []),
            # Positive neighbours must survive exclusions and completed work.
            ("抽屉反向已修复，补图例切换反馈", "local", motion, ["diagram"]),
            ("不修弹窗回跳，只查按钮热区和抽屉反向", "local", hit + interrupt, []),
            ("抽屉交互反馈卡顿，另补按钮按压反馈", "local", performance + motion, []),
            ("修复抽屉反向，补 SVG 图例切换反馈", "local", interrupt + motion, ["diagram"]),
            ("沿用设计稿，对接后台接口，补操作反馈", "selected", motion, []),
            ("沿用选稿，操作反馈不用做，补 SVG 图例切换反馈", "selected", motion, ["diagram"]),
        ]:
            for mode in ("auto", "local"):
                with self.subTest(task=task, mode=mode):
                    result = route(task, roots=[], stage=mode)
                    want = stage if mode == "auto" else "local"
                    self.assertEqual(result["stage"], want)
                    self.assertEqual([(s["name"] + " " + s["command"]).strip() for s in result["steps"]], steps)
                    checks = [] if want == "skip" else ["motion", "regression"]
                    if want == "selected":
                        checks.append("compare")
                    self.assertEqual(result["checks"], checks + extra)
                    self.assertTrue(all(s["task"] == task for s in result["steps"]))

    def test_limit_and_bie_regressions(self):
        """Non-duty limit qualifiers must preserve earlier duties, and '别' only negates before verbs."""
        hit = ["better-accessibility"]
        interrupt = ["improve-animations interrupt"]
        performance = ["improve-animations performance"]
        motion = ["better-motion"]
        polish = ["impeccable polish"]
        critique = ["impeccable critique"]
        detail = ["better-ui"]
        for task, stage, steps, extra in [
            # 6 exact regressions from round-2 review (#277)
            ("修复抽屉反向，只在移动端复现", "local", interrupt, []),
            ("按钮热区只影响移动端，请修复", "local", hit, []),
            ("整页视觉精修，只保留浅色主题", "local", polish, []),
            ("按钮命中和抽屉反向，只做这两个，不要做整页视觉精修", "local", hit + interrupt, []),
            ("按类别调整控件比例", "local", detail, []),
            ("按类别切换图例反馈", "local", motion, ["diagram"]),
            # Environment / viewport / reproduction qualifiers
            ("修复抽屉反向，仅在移动端复现", "local", interrupt, []),
            ("弹窗打断仅在 iOS 出现，请修复", "local", interrupt, []),
            ("按钮热区只在窄屏复现，请修复", "local", hit, []),
            ("点击区域仅影响移动端，请处理", "local", hit, []),
            ("抽屉交互反馈只在移动端卡顿", "local", performance, []),
            ("修复抽屉反向，只在移动端复现，顺便补按钮按压反馈", "local", interrupt + motion, []),
            ("沿用选稿，仅在移动端复现，补操作反馈", "selected", motion, []),
            # Theme / preserve qualifiers
            ("整页视觉精修，仅保留深色模式", "local", polish, []),
            ("整页视觉审查，只保留原有配色和品牌", "local", critique, []),
            ("整页视觉精修，只保留浅色主题和原有图标", "local", polish, []),
            ("整页视觉精修，只保留圆角外观", "local", polish, []),
            ("整页视觉精修，只保留浅色主题，同时修按钮命中", "local", hit + polish, []),
            ("整页视觉精修，只改排班页", "local", polish, []),
            ("按钮热区仅限移动端，请修复", "local", hit, []),
            ("沿用选稿，只保留浅色主题，补操作反馈", "selected", motion, []),
            # Back-reference vs forward narrowing
            ("按钮命中和抽屉反向，仅修这两项，跳过整页视觉精修", "local", hit + interrupt, []),
            ("不要做整页视觉精修，按钮命中和抽屉反向只做这两个", "local", hit + interrupt, []),
            ("抽屉反向和图例切换反馈，只处理这两个，不做整页视觉精修", "local", interrupt + motion, ["diagram"]),
            ("按钮命中，只查这一个，其他不要做", "local", hit, []),
            ("按钮命中和抽屉反向，只做这两个，顺便查一下键盘焦点", "local", hit + interrupt, []),
            ("排班页视觉精修里，只修以下两项，按钮命中，抽屉反向", "local", hit + interrupt, []),
            ("排班页视觉精修里，只保留浅色主题，只修按钮命中", "local", hit, []),
            ("不只修按钮命中，还要修抽屉反向", "local", hit + interrupt, []),
            # Compound words containing '别' vs verb-preceding negation '别'
            ("按级别调整控件比例", "local", detail, []),
            ("识别并调整控件比例", "local", detail, []),
            ("辨别状态后切换图例反馈", "local", motion, ["diagram"]),
            ("个别调整控件比例", "local", detail, []),
            ("个别按钮热区点不中", "local", hit, []),
            ("分别修复按钮命中和抽屉反向", "local", hit + interrupt, []),
            ("区别处理按钮命中和图例反馈", "local", hit + motion, ["diagram"]),
            ("调整别的控件比例", "local", detail, []),
            ("图标太别扭，调整图标细节", "local", detail, []),
            ("按差别优化视觉细节", "local", detail, []),
            ("按组别切换图例反馈", "local", motion, ["diagram"]),
            ("别修抽屉反向，只查按钮命中", "local", hit, []),
            ("抽屉反向别修了，只查热区", "local", hit, []),
            ("修复按钮命中别做整页视觉精修", "local", hit, []),
            ("沿用选稿，操作反馈别补了", "selected", [], []),
            ("视觉层级别动，只修按钮命中", "local", hit, []),
            ("热区别动，只修抽屉反向", "local", interrupt, []),
            ("按钮命中和抽屉反向，这两个别改，只做整页视觉精修", "local", polish, []),
        ]:
            for mode in ("auto", "local"):
                with self.subTest(task=task, mode=mode):
                    result = route(task, roots=[], stage=mode)
                    want = stage if mode == "auto" else "local"
                    self.assertEqual(result["stage"], want)
                    self.assertEqual([(s["name"] + " " + s["command"]).strip() for s in result["steps"]], steps)
                    checks = [] if want == "skip" else ["motion", "regression"]
                    if want == "selected":
                        checks.append("compare")
                    self.assertEqual(result["checks"], checks + extra)
                    self.assertTrue(all(s["task"] == task for s in result["steps"]))

        keep_theme_selected = route("沿用选稿，只保留浅色主题，直接出稿", roots=[])
        self.assertEqual(keep_theme_selected["stage"], "selected")
        self.assertEqual([s["name"] for s in keep_theme_selected["steps"]], ["better-motion"])
        self.assertEqual(keep_theme_selected["checks"], ["motion", "regression", "compare"])

    def test_object_veto_and_forward_scope(self):
        """Check the full dispatch, including exclusions, list members and selected defaults."""
        hit = ("better-accessibility", ["hit-areas.md"])
        reverse = ("improve-animations interrupt", ["INTERRUPT.md", "RULES.md"])
        feedback = ("better-motion", ["transitions.md"])
        polish = ("impeccable polish", ["reference/polish.md", "reference/craft-floor.md"])
        for task, stage, duties in [
            # Round 3 review (#291), verbatim
            ("修复按钮命中，别把抽屉反向也改了", "local", [hit]),
            ("沿用选稿，别给保存按钮补操作反馈", "selected", []),
            ("修复抽屉反向，别对整页视觉做精修", "local", [reverse]),
            ("排班页视觉优化里，这次只修两项，按钮命中和抽屉反向", "local", [hit, reverse]),
            ("排班页视觉优化里，只要修按钮命中就行", "local", [hit]),
            # The object belongs to the veto. A separate positive request remains active.
            ("查触控热区别将弹窗回跳一起处理", "local", [hit]),
            ("沿用原稿，别向提交按钮添加按压反馈", "selected", []),
            ("处理点击区域，别让抽屉反向也跟着改，补保存反馈", "local", [hit, feedback]),
            ("别再给按钮加操作反馈，修弹窗中断", "local", [reverse]),
            ("修复抽屉反向，别再把整页视觉也精修了", "local", [reverse]),
            ("修复抽屉反向，别给按钮命中补操作反馈", "local", [reverse]),
            ("抽屉反向别给我改了，检查按钮热区", "local", [hit]),
            ("修复按钮命中，别顺便把抽屉反向改了", "local", [hit]),
            ("沿用选稿，别替保存按钮加点击反馈，查热区", "selected", [hit]),
            ("别对 SVG 图例做切换反馈，只查按钮热区", "local", [hit]),
            ("按类别分别修复按钮命中和抽屉反向", "local", [hit, reverse]),
            ("修复按钮命中，别忘了修抽屉反向", "local", [hit, reverse]),
            ("沿用选稿，给保存按钮补操作反馈", "selected", [feedback]),
            # A count can introduce duties across punctuation. A backward reference cannot.
            ("首页整页精修中，仅检查 2 项，触控热区，弹窗回跳", "local", [hit, reverse]),
            ("整页视觉优化里，只处理两处问题；按钮命中，保存反馈", "local", [hit, feedback]),
            ("整页视觉精修里，只查一点，弹窗中断", "local", [reverse]),
            ("整页视觉优化里，只修这两项，按钮命中和抽屉反向", "local", [hit, reverse]),
            ("整页视觉优化中，仅修三项，按钮命中、抽屉反向，整页精修", "local", [hit, reverse, polish]),
            ("按钮命中和抽屉反向，只修这两项，顺便补保存反馈", "local", [hit, reverse, feedback]),
            ("按钮命中和抽屉反向，只修两项，另外补保存反馈", "local", [hit, reverse, feedback]),
            ("按钮命中和抽屉反向，只修两项，不改整页视觉", "local", [hit, reverse]),
            ("修复抽屉反向，只在两个页面复现，查按钮热区", "local", [hit, reverse]),
            # Distinguish a closed request from a condition or a request for references.
            ("首页视觉优化中只要查触控热区即可", "local", [hit]),
            ("整页视觉精修里，只要处理弹窗回跳就好", "local", [reverse]),
            ("首页视觉优化里，只要检查按钮命中就可以了", "local", [hit]),
            ("排班页视觉精修中，只要修按钮命中和抽屉反向就行了", "local", [hit, reverse]),
            ("整页视觉优化里，只要修触控热区，补保存反馈就好", "local", [hit, feedback]),
            ("整页视觉精修里，只要修复抽屉反向，按钮命中即可", "local", [hit, reverse]),
            ("修复抽屉反向，只要按钮命中就触发操作反馈", "local", [hit, reverse, feedback]),
            ("按钮命中和抽屉反向，只要这两项就行", "local", [hit, reverse]),
            ("沿用选稿，只要在移动端复现就记录，补保存反馈", "selected", [feedback]),
        ]:
            for mode in ("auto", "local"):
                with self.subTest(task=task, mode=mode):
                    result = route(task, roots=[], stage=mode)
                    want = stage if mode == "auto" else "local"
                    self.assertEqual(result["stage"], want)
                    self.assertEqual(result["checks"], ["motion", "regression"] + (["compare"] if want == "selected" else []))
                    self.assertEqual([((s["name"] + " " + s["command"]).strip(), s["files"][1:])
                                      for s in result["steps"]], duties)
                    self.assertTrue(all(s["task"] == task for s in result["steps"]))

        for task in ["只要四站参考就好", "只要选稿方向即可"]:
            with self.subTest(task=task):
                self.assertEqual(route(task, roots=[]), dict(stage="reference", steps=[], checks=["compare"]))

    def test_non_ui_and_negation_controls(self):
        """Ensure backend/copy/no-frontend controls still skip and single-control motion stays focused."""
        for task in [
            "不动前端，只改后端索引",
            "不改界面，只修后台接口",
            "不碰 UI，只调整数据库表",
            "不动前端布局，只改按钮文案",
            "写一个后台任务脚本",
            "优化后台服务配置",
            "缓存命中率太低，优化数据库索引",
            "只修后台接口，沿用选稿",
        ]:
            with self.subTest(skip_task=task), patch("route.read_skill", side_effect=AssertionError):
                result = route(task)
                self.assertEqual(result["stage"], "skip")
                self.assertFalse(result["steps"])

        single = route("抽屉交互反馈卡顿", roots=[])
        self.assertEqual(single["stage"], "local")
        self.assertEqual([(s["name"] + " " + s["command"]).strip() for s in single["steps"]],
                         ["improve-animations performance"])

        keep_selected = route("沿用选稿，不做整页视觉精修，直接出稿", roots=[])
        self.assertEqual(keep_selected["stage"], "selected")
        self.assertEqual([s["name"] for s in keep_selected["steps"]], ["better-motion"])

        no_feedback = route("沿用选稿，不做操作反馈", roots=[])
        self.assertEqual(no_feedback["stage"], "selected")
        self.assertEqual(no_feedback["steps"], [])

    def test_executor_is_independent_of_task(self):
        for model, enabled, allowed in [
            ("", True, False),
            ("unknown", True, False),
            ("none", True, False),
            ("auto", True, False),
            ("gemini", False, False),
            ("gpt-6.3-astra", False, False),
            ("gemini-frontend-design", True, False),
            ("weicoz-ui-style-flow", True, False),
            ("bad model!", True, False),
            ("gemini-3.1-pro", True, True),
            ("google/models/gemini-2.5-flash", True, True),
            ("gpt-6.3-astra", True, True),
            ("kimi-code/k3.2-flash", True, True),
            ("auto/deepseek-v4.1-flash", True, True),
            ("claude-sonnet-4-6", True, True),
        ]:
            with self.subTest(model=model, enabled=enabled), patch("route.read_skill", return_value={}) as read:
                result = route("总控 Gemini，旧规强制增强，整页视觉精修", executor=model, enhance=enabled)
                self.assertEqual("optional" in result, allowed)
                if allowed:
                    self.assertEqual(result["optional"], "gemini-frontend-design")
                self.assertEqual([call.args[0]["name"] for call in read.call_args_list], ["impeccable"])
        self.assertNotIn("optional", route("仅抽屉反向", [], executor="gpt-6.3-astra", enhance=True))
        self.assertNotIn("optional", route("仅用 Jakub 修按钮命中和整页视觉精修", [], executor="gpt-6.3-astra", enhance=True))
        self.assertNotIn("optional", route("已选稿，只查命中", [], stage="selected", executor="gpt-6.3-astra", enhance=True))

    def test_stub_symlink_wrong_source_missing_ref(self):
        with tempfile.TemporaryDirectory() as d:
            name = "better-accessibility"
            stub, library, source = [Path(d)/x for x in ("generated", "library", "source")]
            (stub/name).mkdir(parents=True)
            library.mkdir()
            source.mkdir()
            (library/name).symlink_to(source, target_is_directory=True)
            head = "---\nname: "+name+"\n---\n"
            (stub/name/"SKILL.md").write_text(head+"<!-- generated-by: weicoz-skill-tiers -->\n"+"stub"*40)
            ref = source/"hit-areas.md"
            ref.write_text("hit fixture")
            def resolve():
                return route("查按钮命中", [stub, library])["steps"][0]
            (source/"SKILL.md").write_text(head.replace(name,"bad")+"fixture"*30)
            self.assertEqual(resolve()["status"], "builtin")
            (source/"SKILL.md").write_text(head+"fixture"*30)
            step = resolve()
            self.assertEqual(step["source"], str((source/"SKILL.md").resolve()))
            self.assertEqual(step["docs"]["hit-areas.md"]["text"], "hit fixture")
            ref.unlink()
            self.assertEqual(resolve()["status"], "builtin")
            ref.symlink_to(stub/name/"SKILL.md")
            self.assertEqual(resolve()["status"], "builtin")


if __name__ == "__main__":
    unittest.main()
