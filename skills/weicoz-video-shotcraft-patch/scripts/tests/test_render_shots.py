"""render-shots.py 的离线单元测试（全 mock，不调真实 remotion / ffmpeg）。"""
import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("render_shots", SCRIPTS / "render-shots.py")
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

TIMING = """export const FPS = 30;
export const SHOTS = [
  {id: 's1', frames: 30},
  {id: 's2', frames: 40},
  {id: 's3', frames: 50},
];
"""
TOTAL_FRAMES = 120


def make_project(root: Path):
    (root / "src").mkdir(parents=True)
    (root / "out").mkdir(parents=True)
    (root / "src/timing.ts").write_text(TIMING, encoding="utf-8")
    (root / "src/index.ts").write_text("// entry\n", encoding="utf-8")
    (root / "out/base.mp4").write_bytes(b"fake-base")


class RenderShotsTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        make_project(self.root)

    def tearDown(self):
        self._td.cleanup()

    def _make_fake_frames_of(self):
        def fake_frames_of(video):
            name = Path(video).name
            if name.startswith("part_"):
                _, st, en = name[:-4].split("_")
                return int(en) - int(st) + 1
            return TOTAL_FRAMES

        return fake_frames_of

    def _run(self, argv, *, vrender_path=None, fail_on_call=None):
        calls = []
        observed_bundle_dirs = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            if "bundle" in cmd:
                for arg in cmd:
                    if arg.startswith("--out-dir="):
                        bdir = Path(arg.split("=", 1)[1])
                        observed_bundle_dirs.append(bdir)
                        bdir.mkdir(parents=True, exist_ok=True)
                        (bdir / "index.html").write_text("bundle", encoding="utf-8")
            if fail_on_call and fail_on_call(cmd, len(calls)):
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        out = io.StringIO()
        with mock.patch.object(rs.shutil, "which", return_value=vrender_path), \
             mock.patch.object(rs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(rs, "frames_of", side_effect=self._make_fake_frames_of()), \
             contextlib.redirect_stdout(out):
            code = rs.main(argv)
        return code, out.getvalue(), calls, observed_bundle_dirs

    def test_multi_segment_source_bundles_once_and_cleans_temp_dir(self):
        """源码入口 + 多段不相邻区间：只 bundle 一次，各段复用同一打包目录，结束后清理临时目录。"""
        argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", "s1,s3"]
        code, stdout, calls, bundle_dirs = self._run(argv, vrender_path="/usr/local/bin/vrender")
        self.assertEqual(code, 0, stdout)

        bundle_calls = [c for c, _ in calls if len(c) >= 3 and c[:3] == ["npx", "remotion", "bundle"]]
        render_calls = [c for c, _ in calls if len(c) >= 2 and c[1] == "render"]
        ffmpeg_calls = [c for c, _ in calls if c[0] == "ffmpeg"]

        self.assertEqual(len(bundle_calls), 1)
        self.assertEqual(len(render_calls), 2)
        self.assertEqual(len(ffmpeg_calls), 1)
        self.assertEqual(len(bundle_dirs), 1)

        tmp_bundle = bundle_dirs[0]
        # bundle 走 npx remotion，render 在有 vrender 时走 vrender 并复用该临时打包目录
        self.assertEqual(bundle_calls[0][3], "src/index.ts")
        self.assertEqual(render_calls[0][0], "vrender")
        self.assertEqual(render_calls[0][2], str(tmp_bundle))
        self.assertEqual(render_calls[1][0], "vrender")
        self.assertEqual(render_calls[1][2], str(tmp_bundle))
        self.assertIn("--frames=0-29", render_calls[0])
        self.assertIn("--frames=70-119", render_calls[1])
        # 临时目录已自动清理
        self.assertFalse(tmp_bundle.exists())

    def test_multi_segment_without_vrender_falls_back_to_npx_remotion(self):
        """无 vrender 时 render 退回 npx remotion，仍只 bundle 一次。"""
        argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", "s1,s3"]
        code, stdout, calls, bundle_dirs = self._run(argv, vrender_path=None)
        self.assertEqual(code, 0, stdout)

        bundle_calls = [c for c, _ in calls if "bundle" in c]
        render_calls = [c for c, _ in calls if "render" in c]
        self.assertEqual(len(bundle_calls), 1)
        self.assertEqual(len(render_calls), 2)
        self.assertEqual(render_calls[0][:3], ["npx", "remotion", "render"])
        self.assertEqual(render_calls[0][3], str(bundle_dirs[0]))
        self.assertEqual(render_calls[1][:3], ["npx", "remotion", "render"])
        self.assertEqual(render_calls[1][3], str(bundle_dirs[0]))
        self.assertFalse(bundle_dirs[0].exists())

    def test_prebundled_dir_skips_bundle(self):
        """传入已打包目录（如 build）时直接复用，不重复执行 bundle。"""
        (self.root / "build").mkdir()
        (self.root / "build/index.html").write_text("prebundled", encoding="utf-8")
        argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", "s1,s3", "--entry", "build"]
        code, stdout, calls, bundle_dirs = self._run(argv, vrender_path="/usr/local/bin/vrender")
        self.assertEqual(code, 0, stdout)

        bundle_calls = [c for c, _ in calls if "bundle" in c]
        render_calls = [c for c, _ in calls if "render" in c]
        self.assertEqual(len(bundle_calls), 0)
        self.assertEqual(len(bundle_dirs), 0)
        self.assertEqual(len(render_calls), 2)
        self.assertEqual(render_calls[0][2], "build")
        self.assertEqual(render_calls[1][2], "build")
        self.assertTrue((self.root / "build").is_dir())

    def test_single_segment_and_adjacent_merged_skip_bundle(self):
        """单镜头或相邻合并成单段时，源码入口直接渲染、不额外 bundle。"""
        for ids, expected_range in [("s2", "--frames=30-69"), ("s1,s2", "--frames=0-69")]:
            with self.subTest(ids=ids):
                argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", ids]
                code, stdout, calls, _ = self._run(argv, vrender_path=None)
                self.assertEqual(code, 0, stdout)
                bundle_calls = [c for c, _ in calls if "bundle" in c]
                render_calls = [c for c, _ in calls if "render" in c]
                self.assertEqual(len(bundle_calls), 0)
                self.assertEqual(len(render_calls), 1)
                self.assertEqual(render_calls[0][:4], ["npx", "remotion", "render", "src/index.ts"])
                self.assertIn(expected_range, render_calls[0])

    def test_explicit_bundle_dir_persisted(self):
        """显式指定 --bundle-dir 时打包到该目录并保留不删除。"""
        argv = [
            str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4",
            "--ids", "s1,s3", "--bundle-dir", "out/custom-bundle",
        ]
        code, stdout, calls, bundle_dirs = self._run(argv, vrender_path=None)
        self.assertEqual(code, 0, stdout)
        self.assertEqual(len(bundle_dirs), 1)
        expected = self.root.resolve() / "out/custom-bundle"
        self.assertEqual(bundle_dirs[0], expected)
        self.assertTrue(expected.is_dir())

    def test_temp_dir_cleaned_on_render_exception(self):
        """多段渲染中途抛异常时，临时打包目录依然被清理。"""
        argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", "s1,s3"]
        observed = []

        def fake_run(cmd, **kwargs):
            if "bundle" in cmd:
                for arg in cmd:
                    if arg.startswith("--out-dir="):
                        bdir = Path(arg.split("=", 1)[1])
                        observed.append(bdir)
                        bdir.mkdir(parents=True, exist_ok=True)
                        (bdir / "index.html").write_text("bundle", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "render" in cmd:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(rs.shutil, "which", return_value=None), \
             mock.patch.object(rs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(rs, "frames_of", return_value=TOTAL_FRAMES):
            with self.assertRaises(subprocess.CalledProcessError):
                rs.main(argv)

        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())

    def test_temp_dir_cleaned_on_bundle_exception(self):
        """bundle 本身失败时，临时目录依然被清理。"""
        argv = [str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4", "--ids", "s1,s3"]
        observed = []

        def fake_run(cmd, **kwargs):
            if "bundle" in cmd:
                for arg in cmd:
                    if arg.startswith("--out-dir="):
                        observed.append(Path(arg.split("=", 1)[1]))
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(rs.shutil, "which", return_value=None), \
             mock.patch.object(rs.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(rs, "frames_of", return_value=TOTAL_FRAMES):
            with self.assertRaises(subprocess.CalledProcessError):
                rs.main(argv)

        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())

    def test_props_json_file_supported(self):
        """--props 传 .json 文件路径（如 props-en.json）也能通过校验并原样透传。"""
        (self.root / "props-en.json").write_text('{"lang": "en"}', encoding="utf-8")
        argv = [
            str(self.root), "--base", "out/base.mp4", "--out", "out/new.mp4",
            "--ids", "s1", "--props", "props-en.json",
        ]
        code, stdout, calls, _ = self._run(argv, vrender_path=None)
        self.assertEqual(code, 0, stdout)
        render_calls = [c for c, _ in calls if "render" in c]
        self.assertIn("--props=props-en.json", render_calls[0])


if __name__ == "__main__":
    unittest.main()
