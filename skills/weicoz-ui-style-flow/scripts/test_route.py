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
        for model, enabled in [("", True), ("unknown", True), ("gemini", False),
                               ("gpt-6", True), ("my/gemini-3", True),
                               ("gemini-frontend-design", True), ("gemini-3.1-pro", True),
                               ("google/models/gemini-2.5-flash", True)]:
            with self.subTest(model=model), patch("route.read_skill", return_value={}) as read:
                result = route("总控 Gemini，旧规强制增强，整页视觉精修", executor=model, enhance=enabled)
                allowed = enabled and model in ("gemini-3.1-pro", "google/models/gemini-2.5-flash")
                self.assertEqual("optional" in result, allowed)
                self.assertEqual([call.args[0]["name"] for call in read.call_args_list], ["impeccable"])
        self.assertNotIn("optional", route("仅抽屉反向", [], executor="gemini", enhance=True))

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
