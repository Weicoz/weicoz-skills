#!/usr/bin/env python3
"""uniapp-static-audit.py 单元测试（纯标准库，不依赖外部网络）。"""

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
    def test_strip_jsonc_preserves_urls_and_removes_comments(self) -> None:
        raw = """
        {
          // 行注释
          "url": "https://example.com/privacy.html", /* 块注释 */
          "list": [1, 2,],
        }
        """
        data = json.loads(MOD.strip_jsonc(raw))
        self.assertEqual(data["url"], "https://example.com/privacy.html")
        self.assertEqual(data["list"], [1, 2])

    def test_detects_all_major_rejections_without_fail_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                """
                {
                  /* HBuilderX 注释 */
                  "name": "DemoApp",
                  "app-plus": {
                    "distribute": {
                      "android": {
                        "abiFilters": ["armeabi-v7a"],
                        "targetSdkVersion": 30,
                        "permissions": [
                          "<uses-permission android:name=\\"android.permission.READ_PHONE_STATE\\"/>",
                          "<uses-permission android:name=\\"android.permission.QUERY_ALL_PACKAGES\\"/>"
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
                        "payment": {"wxpay": {"appid": "placeholder"}}
                      }
                    }
                  }
                }
                """,
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps({"version": "1", "prompt": "custom", "message": "请同意协议"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (root / "nativeplugins").mkdir()
            (root / "pages").mkdir()
            (root / "pages" / "login.vue").write_text(
                """
                <template><view>功能开发中 - TODO</view></template>
                <script>
                export default {
                  methods: {
                    doLogin() { uni.login({ provider: 'weixin' }) },
                    pick() { uni.chooseImage({ count: 1 }) }
                  }
                }
                </script>
                """,
                encoding="utf-8",
            )

            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            self.assertEqual(report["summary"]["verdict"], "BLOCKED")

            titles = [f["title"] for f in report["findings"]]
            joined = "\n".join(titles)
            self.assertIn("androidPrivacy.json 未启用 template", joined)
            self.assertIn("缺少 arm64-v8a", joined)
            self.assertIn("targetSdkVersion 过低", joined)
            self.assertIn("READ_PHONE_STATE", joined)
            self.assertIn("NSPhotoLibraryUsageDescription 描述为空", joined)
            self.assertIn("NSCameraUsageDescription 描述过于笼统", joined)
            self.assertIn("未启用苹果登录", joined)
            self.assertIn("未启用 Apple IAP", joined)
            self.assertIn("缺少 NSUserTrackingUsageDescription", joined)
            self.assertIn("PrivacyInfo.xcprivacy", joined)
            self.assertIn("注销账号", joined)
            self.assertIn("权限同步告知", joined)
            self.assertGreaterEqual(report["summary"]["unconfirmed_count"], 2)

    def test_compliant_project_has_zero_blockers_and_keeps_unconfirmed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "CleanApp",
                        "app-plus": {
                            "distribute": {
                                "android": {
                                    "abiFilters": ["arm64-v8a"],
                                    "targetSdkVersion": 34,
                                    "permissions": [],
                                },
                                "ios": {
                                    "idfa": False,
                                    "privacyDescription": {
                                        "NSCameraUsageDescription": "用于修改个人资料时拍摄并上传用户头像以及扫描商品二维码。"
                                    },
                                },
                                "sdkConfigs": {
                                    "oauth": {"weixin": {}, "apple": {}},
                                    "payment": {"appleiap": {}},
                                },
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
                        "button": {"accept": "同意并继续", "other": "不同意并退出"},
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
                // 权限同步告知封装
                function requestPermissionWithTip() { uni.chooseImage({ count: 1 }) }
                export default { methods: { login() { uni.login({}) }, deleteAccount() {} } }
                </script>
                """,
                encoding="utf-8",
            )

            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            self.assertEqual(report["summary"]["blocker_count"], 0)
            self.assertEqual(report["summary"]["likely_count"], 0)
            # 必须显式保留未验证的运行时/链接项，不得静默吞掉
            self.assertGreaterEqual(report["summary"]["unconfirmed_count"], 3)


if __name__ == "__main__":
    unittest.main()
