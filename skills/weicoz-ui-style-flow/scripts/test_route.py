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
