#!/usr/bin/env python3
"""uniapp-static-audit.py 单元测试（严格基于 DCloud 官方 schema，覆盖 uni-app x、offline 与块注释）。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parent / "uniapp-static-audit.py"
SPEC = importlib.util.spec_from_file_location("uniapp_static_audit", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class UniappStaticAuditTests(unittest.TestCase):
    def test_strip_jsonc_preserves_urls_and_string_commas(self) -> None:
        raw = """
        {
          // 行注释
          "url": "https://example.com/privacy.html", /* 块注释 */
          "trick": "keep ,} and ,] inside string",
          "list": [1, 2,],
        }
        """
        data = json.loads(MOD.strip_jsonc(raw))
        self.assertEqual(data["url"], "https://example.com/privacy.html")
        self.assertEqual(data["trick"], "keep ,} and ,] inside string")
        self.assertEqual(data["list"], [1, 2])

    def test_android_privacy_illegal_comments_flagged_as_blocker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(json.dumps({"name": "Demo", "app-plus": {}}), encoding="utf-8")
            (root / "androidPrivacy.json").write_text(
                """
                {
                  // DCloud 官方禁止在 androidPrivacy.json 中写注释
                  "version": "1",
                  "prompt": "template",
                  "message": "请阅读<a href=\\"https://example.com/p\\">隐私政策</a>",
                  "buttonAccept": "同意并继续",
                  "buttonRefuse": "暂不同意"
                }
                """,
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"yingyongbao"}, check_urls=False)
            titles = [f["title"] for f in report["findings"]]
            self.assertTrue(any("非法注释" in t for t in titles))
            self.assertEqual(report["summary"]["verdict"], "BLOCKED")

    def test_detects_real_dcloud_schema_rejections_without_fail_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "manifest.json").write_text(
                """
                {
                  /* HBuilderX 注释 */
                  "name": "DemoApp",
                  "app-plus": {
                    "modules": {
                      "OAuth": {},
                      "Payment": {},
                      "UIWebview": {}
                    },
                    "distribute": {
                      "android": {
                        "abiFilters": ["armeabi-v7a"],
                        "targetSdkVersion": "30",
                        "permissionPhoneState": {"request": "once"},
                        "permissions": [
                          "<uses-permission android:name=\\"android.permission.READ_PHONE_STATE\\"/>"
                        ]
                      },
                      "ios": {
                        "idfa": true,
                        "privacyDescription": {
                          "NSCameraUsageDescription": "需要使用相机",
                          "NSPhotoLibraryUsageDescription": ""
                        }
                      },
                      "sdkConfigs": {
                        "oauth": {"weixin": {"appid": "placeholder"}},
                        "payment": {"weixin": {"appid": "placeholder"}}
                      }
                    }
                  }
                }
                """,
                encoding="utf-8",
            )
            (src / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "custom",
                        "hrefLoader": "default",
                        "message": "请同意协议",
                        "buttonAccept": "同意",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "uni_modules" / "demo-plugin" / "utssdk" / "app-ios").mkdir(parents=True)
            (root / "uni_modules" / "third-ui").mkdir(parents=True)
            (root / "uni_modules" / "third-ui" / "index.js").write_text("// TODO vendor\nconst x = 'TODO';\n", encoding="utf-8")

            (src / "pages").mkdir()
            (src / "pages" / "login.vue").write_text(
                """
                <template>
                  <!-- TODO HTML 注释不误报 -->
                  <view>功能开发中</view>
                </template>
                <script>
                /*
                多行块注释不以星号开头：TODO localhost:3000 不得误报
                */
                export default {
                  methods: {
                    doLogin() { uni.login({ provider: 'weixin' }) },
                    pick() { uni.getLocation({ type: 'wgs84' }) }
                  }
                }
                </script>
                """,
                encoding="utf-8",
            )

            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            self.assertEqual(report["summary"]["verdict"], "BLOCKED")

            findings = report["findings"]
            joined = "\n".join(f["title"] for f in findings)
            self.assertIn("androidPrivacy.json 未启用 template", joined)
            self.assertIn("buttonRefuse", joined)
            self.assertIn('hrefLoader 为 "default"', joined)
            self.assertIn("permissionPhoneState.request=once", joined)
            self.assertIn("缺少 arm64-v8a", joined)
            self.assertIn("targetSdkVersion 过低", joined)
            self.assertIn("READ_PHONE_STATE", joined)
            self.assertIn("UIWebview", joined)
            self.assertIn("NSPhotoLibraryUsageDescription 描述为空", joined)
            self.assertIn("NSCameraUsageDescription 描述过于笼统", joined)
            self.assertIn("Sign in with Apple", joined)
            self.assertIn("weixin", joined)
            self.assertIn("缺少 NSUserTrackingUsageDescription", joined)
            self.assertIn("PrivacyInfo.xcprivacy", joined)
            self.assertIn("NSLocationWhenInUseUsageDescription", joined)
            self.assertIn("注销账号", joined)
            self.assertIn("权限同步告知", joined)
            # 多行块注释里的 TODO 与 localhost 不得误报
            self.assertNotIn("TODO/FIXME/XXX", joined)
            self.assertNotIn("localhost", joined)

            heuristic = [f for f in findings if f["finding_id"].startswith(("UNI-CODE", "UNI-ACC"))]
            self.assertTrue(heuristic)
            self.assertTrue(all(f["skeptic_verified"] is False for f in heuristic))
            manifest_locs = [f["location"] for f in findings if "manifest.json" in f["location"]]
            self.assertTrue(all(loc.startswith("src/manifest.json") for loc in manifest_locs))

    def test_compliant_dcloud_official_project_zero_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "CleanApp",
                        "app-plus": {
                            "modules": {"OAuth": {}, "Payment": {}},
                            "distribute": {
                                "android": {
                                    "abiFilters": ["arm64-v8a"],
                                    "targetSdkVersion": 34,
                                    "permissions": [],
                                },
                                "ios": {
                                    "idfa": False,
                                    "privacyDescription": {
                                        "NSCameraUsageDescription": "用于修改个人资料时拍摄并上传用户头像以及扫描商品二维码。",
                                        "NSPhotoLibraryUsageDescription": "用于从相册选取图片上传头像以及反馈问题截图。",
                                    },
                                },
                                "sdkConfigs": {
                                    "oauth": {"weixin": {}, "apple": {}},
                                    "payment": {
                                        "weixin": {"__platform__": ["android"]},
                                        "appleiap": {},
                                    },
                                },
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "template",
                        "hrefLoader": "system",
                        "message": '请阅读<a href="https://example.com/privacy">《隐私政策》</a>',
                        "buttonAccept": "同意并继续",
                        "buttonRefuse": "暂不同意",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            (root / "pages" / "settings.vue").write_text(
                """
                <template><button @click="deleteAccount">注销账号</button></template>
                <script>
                function requestPermissionWithTip() {
                  return uni.chooseImage({ count: 1 })
                }
                export default { methods: { requestPermissionWithTip, deleteAccount() {} } }
                </script>
                """,
                encoding="utf-8",
            )

            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            self.assertEqual(report["summary"]["blocker_count"], 0)
            self.assertEqual(report["summary"]["likely_count"], 0)
            self.assertGreaterEqual(report["summary"]["unconfirmed_count"], 3)

    def test_no_false_positive_on_no_login_text_and_comment_only_permission_tip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "GuestApp",
                        "app-plus": {
                            "distribute": {
                                "android": {"abiFilters": ["arm64-v8a"], "targetSdkVersion": 34},
                                "ios": {"privacyDescription": {"NSPhotoLibraryUsageDescription": "用于选取相册图片反馈问题截图。"}},
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "template",
                        "message": '请阅读<a href="https://example.com/privacy">《隐私政策》</a>',
                        "buttonAccept": "同意",
                        "buttonRefuse": "不同意",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            (root / "pages" / "home.vue").write_text(
                """
                <template><view>游客浏览，无需登录即可使用</view></template>
                <script>
                // 权限说明：仅注释不算真实同步告知封装
                export default { methods: { pick() { uni.chooseImage({ count: 1 }) } } }
                </script>
                """,
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles = "\n".join(f["title"] for f in report["findings"])
            self.assertNotIn("注销账号", titles)
            self.assertIn("权限同步告知", titles)

    def test_uniapp_x_skips_android_privacy_json_blocker(self) -> None:
        # 同时覆盖 HBuilderX 默认空对象 "uni-app-x": {}
        for payload in (
            {"name": "XApp", "uni-app-x": {"compilerVersion": "4.0"}, "app-android": {}},
            {"name": "XEmpty", "uni-app-x": {}},
        ):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
                self.assertEqual(report["run_meta"]["framework"], "uni-app-x")
                self.assertEqual(report["summary"]["blocker_count"], 0)
                titles = "\n".join(f["title"] for f in report["findings"])
                self.assertNotIn("缺少 androidPrivacy.json", titles)
                self.assertIn("agreePrivacyAuthorization", titles)

    def test_line_comment_apostrophe_with_mime_wildcard_does_not_swallow_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "MimeApp",
                        "app-plus": {"distribute": {"android": {"abiFilters": ["arm64-v8a"]}, "ios": {"privacyDescription": {}}}},
                    }
                ),
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "template",
                        "message": '请阅读<a href="https://example.com/p">隐私政策</a>',
                        "buttonAccept": "同意",
                        "buttonRefuse": "不同意",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            (root / "pages" / "req.js").write_text(
                """// don't touch: legacy helper
export const h = { 'Accept': '*/*' }
export function pick() { uni.chooseImage({ count: 1 }) }
const t = '敬请期待'
""",
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles = "\n".join(f["title"] for f in report["findings"])
            self.assertIn("NSPhotoLibraryUsageDescription", titles)
            self.assertIn("权限同步告知", titles)
            self.assertIn("未完成提示文案", titles)

    def test_regex_literals_with_slash_star_and_vue_style_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "RegexApp",
                        "app-plus": {"distribute": {"android": {"abiFilters": ["arm64-v8a"]}, "ios": {"privacyDescription": {}}}},
                    }
                ),
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "template",
                        "message": '请阅读<a href="https://example.com/p">隐私政策</a>',
                        "buttonAccept": "同意",
                        "buttonRefuse": "不同意",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            # 覆盖 Claude 第 3 轮对抗探针：/\/*$/ 与 /[/*]/ 后接 JSDoc */ 不得吞码
            (root / "pages" / "u.js").write_text(
                """export const trim = s => s.replace(/\\/*$/, '')
export const cls = /[/*]/
export function pick() { uni.chooseImage({ count: 1 }) }
const t = '敬请期待'
/** helper */
export const z = 1
""",
                encoding="utf-8",
            )
            # .vue 中 <style> 块的 CSS 注释 /* TODO */ 不应误报
            (root / "pages" / "styled.vue").write_text(
                """<template><view>Hello</view></template>
<style scoped>
/* TODO: dark mode */
.box { color: red; }
</style>
""",
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles = "\n".join(f["title"] for f in report["findings"])
            self.assertIn("NSPhotoLibraryUsageDescription", titles)
            self.assertIn("权限同步告知", titles)
            self.assertIn("未完成提示文案", titles)
            self.assertNotIn("TODO/FIXME/XXX", titles)

    def test_offline_build_mode_downgrades_manifest_native_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "OfflineApp",
                        "app-plus": {
                            "distribute": {
                                "android": {"abiFilters": ["armeabi-v7a"], "targetSdkVersion": 30}
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"yingyongbao"}, check_urls=False, build_mode="offline")
            self.assertEqual(report["summary"]["blocker_count"], 0)
            abi_item = [f for f in report["findings"] if "arm64-v8a" in f["title"]][0]
            self.assertEqual(abi_item["status"], "unconfirmed")
            self.assertEqual(abi_item["severity"], "watch")
            self.assertNotIn("重新云打包", abi_item["remediation"])


if __name__ == "__main__":
    unittest.main()
