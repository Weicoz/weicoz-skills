#!/usr/bin/env python3
"""uniapp-static-audit.py 单元测试（严格基于 DCloud 官方 schema，覆盖 uni-app x、offline 与块注释）。"""

from __future__ import annotations

import importlib.util
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPT_PATH = Path(__file__).resolve().parent / "uniapp-static-audit.py"
SPEC = importlib.util.spec_from_file_location("uniapp_static_audit", SCRIPT_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def make_minimal_png(width: int, height: int, color_type: int, with_trns: bool = False) -> bytes:
    """构造仅含合法 PNG 签名、IHDR、可选 tRNS 与 IEND 的最小测试字节流。"""
    def chunk(ctype: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + ctype + body + b"\x00\x00\x00\x00"

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    parts = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", ihdr)]
    if with_trns:
        parts.append(chunk(b"tRNS", b"\x00"))
    parts.append(chunk(b"IEND", b""))
    return b"".join(parts)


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
            (root / "icons").mkdir()
            (root / "icons" / "1024.png").write_bytes(make_minimal_png(1024, 1024, color_type=2))
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "CleanApp",
                        "app-plus": {
                            "modules": {"OAuth": {}, "Payment": {}},
                            "distribute": {
                                "icons": {"ios": {"appstore": "icons/1024.png"}},
                                "android": {
                                    "abiFilters": ["arm64-v8a"],
                                    "targetSdkVersion": 34,
                                    "permissions": [],
                                },
                                "ios": {
                                    "idfa": False,
                                    "capabilities": {
                                        "plists": {"ITSAppUsesNonExemptEncryption": False}
                                    },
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
                const hasWx = plus.runtime.isApplicationExist({ action: 'weixin://' })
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

    def test_conditional_compilation_isolates_dual_platform_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "DualApp",
                        "app-plus": {
                            "distribute": {
                                "android": {"abiFilters": ["arm64-v8a"], "targetSdkVersion": 34},
                                "ios": {"capabilities": {"plists": {"ITSAppUsesNonExemptEncryption": False}}},
                            }
                        },
                    }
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
                        "buttonRefuse": "拒绝",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            # 1) 正确隔离在 APP-ANDROID / !APP-IOS / MP-WEIXIN 内的代码不应触发 iOS 误报
            (root / "pages" / "isolated.vue").write_text(
                """
                <template>
                  <!-- #ifdef APP-ANDROID -->
                  <view>输入兑换码</view>
                  <!-- #endif -->
                  <!-- #ifdef MP-WEIXIN -->
                  <view>敬请期待</view>
                  <!-- #endif -->
                </template>
                <script>
                // #ifdef APP-ANDROID
                plus.runtime.quit()
                plus.runtime.install('/tmp/a.apk')
                // #endif
                // #ifndef APP-IOS
                const x = 'itms-services://?action=download-manifest'
                // #endif
                </script>
                """,
                encoding="utf-8",
            )
            report_ok = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles_ok = "\n".join(f["title"] for f in report_ok["findings"])
            self.assertNotIn("plus.runtime.quit", titles_ok)
            self.assertNotIn("plus.runtime.install", titles_ok)
            self.assertNotIn("itms-services://", titles_ok)
            self.assertNotIn("兑换码", titles_ok)
            self.assertNotIn("未完成提示文案", titles_ok)

            # 2) 未做平台隔离（含中性 #ifdef VUE3 标签内）的互杀代码必须被检出
            (root / "pages" / "leaky.vue").write_text(
                """
                <template><view>输入兑换码解锁VIP</view></template>
                <script>
                // #ifdef VUE3
                plus.runtime.quit()
                plus.runtime.install('/tmp/patch.wgt')
                const badUrl = 'itms-services://?action=download-manifest&url=https://example.com/a.plist'
                // #endif
                </script>
                """,
                encoding="utf-8",
            )
            report_bad = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles_bad = "\n".join(f["title"] for f in report_bad["findings"])
            self.assertIn("plus.runtime.quit", titles_bad)
            self.assertIn("plus.runtime.install", titles_bad)
            self.assertIn("itms-services://", titles_bad)
            self.assertIn("兑换码", titles_bad)
            self.assertEqual(report_bad["summary"]["verdict"], "BLOCKED")

    def test_community_pitfalls_icon_alpha_bg_disagree_clipboard_sensor_and_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "icons").mkdir()
            # 512x512 带 tRNS 透明块的索引 PNG：应同时命中 Alpha blocker 与非 1024x1024 likely
            (root / "icons" / "bad.png").write_bytes(make_minimal_png(512, 512, color_type=3, with_trns=True))
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "PitfallApp",
                        "app-plus": {
                            "modules": {"OAuth": {}},
                            "distribute": {
                                "icons": {"ios": {"appstore": "icons/bad.png"}},
                                "android": {
                                    "abiFilters": ["arm64-v8a"],
                                    "targetSdkVersion": 34,
                                    "permissions": [
                                        '<uses-permission android:name="android.permission.RECEIVE_BOOT_COMPLETED"/>'
                                    ],
                                },
                                "ios": {
                                    "UIBackgroundModes": "audio,location",
                                    "privacyDescription": {},
                                },
                                "sdkConfigs": {
                                    "oauth": {"weixin": {}, "apple": {}},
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
                        "message": '请阅读<a href="http://example.com/privacy.html">《隐私政策》</a>',
                        "buttonAccept": "同意",
                        "buttonRefuse": "仅浏览",
                        "disagreeMode": {
                            "support": True,
                            "loadNativePlugins": True,
                            "showAlways": True,
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "App.vue").write_text(
                """
                <script>
                export default {
                  onShow() { uni.getClipboardData({ success() {} }) }
                }
                </script>
                """,
                encoding="utf-8",
            )
            (root / "pages").mkdir()
            (root / "pages" / "tool.vue").write_text(
                """
                <script>
                export default {
                  methods: {
                    rec() { uni.getRecorderManager().start() },
                    shake() { uni.onAccelerometerChange(() => {}) }
                  }
                }
                </script>
                """,
                encoding="utf-8",
            )

            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles = "\n".join(f["title"] for f in report["findings"])
            self.assertIn("Alpha 透明通道", titles)
            self.assertIn("非 1024x1024", titles)
            self.assertIn("后台运行能力", titles)
            self.assertIn("ITSAppUsesNonExemptEncryption", titles)
            self.assertIn("isApplicationExist", titles)
            self.assertIn("loadNativePlugins=true", titles)
            self.assertIn("showAlways=true", titles)
            self.assertIn("明文 HTTP", titles)
            self.assertIn("RECEIVE_BOOT_COMPLETED", titles)
            self.assertIn("App.vue 入口检测到 uni.getClipboardData", titles)
            self.assertIn("加速度计/陀螺仪", titles)
            self.assertIn("NSMicrophoneUsageDescription", titles)

    def test_privacy_policy_url_content_audit_and_spa_fallback(self) -> None:
        full_privacy_html = (
            "<html><body><h1>测试App隐私政策</h1><p>发布日期与生效日期：2026年12月1日。</p>"
            "<p>本产品基于 DCloud uni-app(5+ App) 开发，运行期间需收集必要设备信息。我们高度重视用户隐私保护，"
            "并在本政策中详述收集目的、存储期限及用户权利。您可以随时通过设置页申请注销账号，我们承诺在15个工作日内完成处理。</p>"
            "<p>第三方SDK目录：本应用接入微信SDK与高德定位SDK。</p>"
            "<p>未成年人保护：若您是不满14周岁的儿童，请在监护人陪同下阅读。</p>"
            "<p>联系我们与投诉举报渠道：privacy@example.com，我们将在15个工作日内答复。</p></body></html>"
        )
        partial_privacy_html = (
            "<html><body><h1>测试App隐私政策</h1><p>我们致力于保护您的个人信息安全，请仔细阅读本隐私保护条款。"
            + "本应用仅收集实现业务功能所必需的数据，不会向无关第三方出售您的任何信息。" * 6
            + "</p></body></html>"
        )
        user_terms_html = (
            "<html><body><h1>用户服务协议</h1><p>"
            + "欢迎使用本软件服务，请遵守相关法律法规与平台社区公约，不得发布违法违规内容。" * 6
            + "</p></body></html>"
        )
        spa_html = "<html><body><div id='app'></div><script src='/app.js'></script></body></html>"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manifest.json").write_text(
                json.dumps({"name": "UrlApp", "app-plus": {"distribute": {"android": {"abiFilters": ["arm64-v8a"]}}}}),
                encoding="utf-8",
            )
            (root / "androidPrivacy.json").write_text(
                json.dumps(
                    {
                        "version": "1",
                        "prompt": "template",
                        "message": (
                            '请阅读<a href="https://example.com/terms.html">《用户协议》</a>与'
                            '<a href="https://example.com/privacy.html">《隐私政策》</a>'
                        ),
                        "buttonAccept": "同意",
                        "buttonRefuse": "拒绝",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            # 1) 完整正文：隐私政策与用户协议均无缺项误报
            def fake_full(url: str, timeout: float = 8.0) -> tuple[bool, str, str]:
                return (True, "HTTP 200", full_privacy_html if "privacy" in url else user_terms_html)

            with mock.patch.object(MOD, "fetch_url_check", side_effect=fake_full):
                r_full = MOD.audit_project(root, {"yingyongbao"}, check_urls=True)
            self.assertFalse(any("隐私政策正文疑似缺少" in f["title"] for f in r_full["findings"]))
            self.assertFalse(any("正文不足 200 字" in f["title"] for f in r_full["findings"]))

            # 2) 残缺正文：仅对隐私政策报缺失要素，不对用户协议误报
            def fake_partial(url: str, timeout: float = 8.0) -> tuple[bool, str, str]:
                return (True, "HTTP 200", partial_privacy_html if "privacy" in url else user_terms_html)

            with mock.patch.object(MOD, "fetch_url_check", side_effect=fake_partial):
                r_part = MOD.audit_project(root, {"yingyongbao"}, check_urls=True)
            missing_items = [f for f in r_part["findings"] if "隐私政策正文疑似缺少" in f["title"]]
            self.assertEqual(len(missing_items), 1)
            self.assertIn("DCloud / uni-app", missing_items[0]["title"])
            self.assertIn("未成年人", missing_items[0]["title"])

            # 3) SPA 空壳：降级为 unconfirmed（watch），不误报 likely
            def fake_spa(url: str, timeout: float = 8.0) -> tuple[bool, str, str]:
                return (True, "HTTP 200", spa_html)

            with mock.patch.object(MOD, "fetch_url_check", side_effect=fake_spa):
                r_spa = MOD.audit_project(root, {"yingyongbao"}, check_urls=True)
            spa_items = [f for f in r_spa["findings"] if "正文不足 200 字" in f["title"]]
            self.assertEqual(len(spa_items), 1)
            self.assertEqual(spa_items[0]["status"], "unconfirmed")
            self.assertIn("SPA", spa_items[0]["reason"])

    def test_corrupt_truncated_png_and_ios_only_scope_does_not_flag_android(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "icons").mkdir()
            # 截断的 IHDR（不到 13 字节）：不得抛 struct.error，必须优雅返回格式异常
            (root / "icons" / "trunc.png").write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4s", 13, b"IHDR") + b"\x00\x00")
            (root / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "EdgeApp",
                        "app-plus": {
                            "distribute": {
                                "icons": {"ios": {"appstore": "icons/trunc.png"}},
                                "android": {"abiFilters": ["arm64-v8a"], "targetSdkVersion": 34},
                                "ios": {"capabilities": {"plists": {"ITSAppUsesNonExemptEncryption": False}}},
                            }
                        },
                    }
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
                        "buttonRefuse": "拒绝",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (root / "App.vue").write_text(
                """<script>
                // #ifdef APP-IOS
                uni.getClipboardData({ success() {} })
                uni.onAccelerometerChange(() => {})
                // #endif
                </script>""",
                encoding="utf-8",
            )
            report = MOD.audit_project(root, {"app_store", "yingyongbao"}, check_urls=False)
            titles = "\n".join(f["title"] for f in report["findings"])
            self.assertIn("图标解析异常", titles)
            self.assertNotIn("uni.getClipboardData", titles)
            self.assertNotIn("加速度计/陀螺仪", titles)


if __name__ == "__main__":
    unittest.main()
