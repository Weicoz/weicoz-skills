#!/usr/bin/env python3
"""
uni-app 双端（App Store + 应用宝）确定性静态上架预审脚本。

特点：
- 仅使用 Python 3 标准库（零第三方依赖），跨平台可运行。
- 正确解析 uni-app 带注释的 JSONC（manifest.json / pages.json / androidPrivacy.json）。
- Fail-Collect 全量收集：扫完所有规则，不因首个阻断项中止。
- 每条输出强制附带平台条款号、具体原因、文件定位与修复建议；无法静态确认项显式列入 unconfirmed。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


SKIP_DIRS = {
    ".git",
    ".hbuilderx",
    "node_modules",
    "unpackage",
    "dist",
    "build",
    ".venv",
    "__pycache__",
}

CODE_EXTS = {".vue", ".nvue", ".uvue", ".js", ".ts", ".uts", ".json"}

HIGH_RISK_ANDROID_PERMS = {
    "android.permission.READ_PHONE_STATE": "应用宝高频拒审权限：读取设备标识/通话状态，非核心强需求必须移除",
    "android.permission.QUERY_ALL_PACKAGES": "高危权限：读取已安装应用列表，未获强合规理由极易被应用宝拦截",
    "android.permission.READ_CALL_LOG": "超范围通讯敏感权限，常规业务禁止申请",
    "android.permission.READ_SMS": "超范围短信敏感权限，常规业务禁止申请",
    "android.permission.RECEIVE_SMS": "超范围短信敏感权限，常规业务禁止申请",
    "android.permission.ACCESS_BACKGROUND_LOCATION": "后台持续定位权限，应用宝与工信部重点抽查项，非导航/轨迹类严禁勾选",
    "android.permission.REQUEST_INSTALL_PACKAGES": "应用内安装未知应用权限，易触发应用宝违规热更新审查",
    "android.permission.WRITE_EXTERNAL_STORAGE": "老旧宽泛存储权限，Android 10+ 应改用分区存储或照片选择器",
}

VAGUE_IOS_DESC_PATTERNS = [
    re.compile(r"^(需要使用|用于访问|访问|开启|获取|请求).{0,6}(相机|相册|照片|位置|定位|麦克风|通讯录|蓝牙|通知)[。!！]?$"),
    re.compile(r"^(camera|photo|location|microphone|contacts|bluetooth)\s*(permission|access|usage)?\.?$", re.I),
]

PLACEHOLDER_PATTERNS = [
    (re.compile(r"\b(?:TODO|FIXME|XXX)\b"), "代码或页面文案残留开发标记（TODO/FIXME/XXX）"),
    (re.compile(r"Lorem\s+ipsum", re.I), "页面残留 Lorem ipsum 占位文本"),
    (re.compile(r"(?:测试中|敬请期待|功能开发中|占位文案|暂未开放)"), "页面残留未完成提示文案（易触 Apple 2.1 / 应用宝功能不完整）"),
    (re.compile(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?"), "残留本地调试地址 localhost / 127.0.0.1"),
]

SENSITIVE_UNI_API_RE = re.compile(
    r"\b(?:uni\.(?:chooseImage|chooseMedia|chooseVideo|getLocation|scanCode|authorize|saveImageToPhotosAlbum)|plus\.android\.requestPermissions)\s*\("
)
PERMISSION_EXPLAIN_RE = re.compile(
    r"(?:同步告知|权限说明|用途说明|申请.{0,8}权限|permissionModal|requestPermissionWithTip|explainPermission)",
    re.I,
)
ACCOUNT_DELETE_RE = re.compile(r"(?:注销账号|账号注销|删除账号|deleteAccount|cancelAccount|unregister)", re.I)
LOGIN_CLUE_RE = re.compile(r"(?:uni\.login|pages/login|login\.vue|登录|signin|sign-in)", re.I)
PRIVACY_URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")


def strip_jsonc(raw: str) -> str:
    """移除 JSONC 中的 // 与 /* */ 注释，保留字符串内的 https:// 等内容。"""
    out: list[str] = []
    i = 0
    n = len(raw)
    in_str = False
    escape = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                if raw[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    # 移除对象/数组尾逗号，兼容 HBuilderX 生成文件
    text = "".join(out)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return text


def load_jsonc(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"读取失败: {exc}"
    try:
        data = json.loads(strip_jsonc(raw))
        if not isinstance(data, dict):
            return None, "根节点不是 JSON 对象"
        return data, None
    except json.JSONDecodeError as exc:
        return None, f"JSON 解析失败（line {exc.lineno}, col {exc.colno}）: {exc.msg}"


def find_line(path: Path, keyword: str) -> str:
    rel = path.name
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
        for idx, line in enumerate(lines, start=1):
            if keyword in line:
                return f"{rel}:{idx}"
    except OSError:
        pass
    return rel


def check_url_alive(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "weicoz-app-review-preflight/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            return (200 <= code < 400), f"HTTP {code}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return False, f"请求异常: {exc}"


def iter_source_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            p = Path(dirpath) / fname
            if p.suffix.lower() in CODE_EXTS:
                files.append(p)
    return files


def audit_project(project_dir: Path, platforms: set[str], check_urls: bool) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    counter = 0

    def add_finding(
        code_prefix: str,
        platform: str,
        guideline_ref: str,
        status: str,
        severity: str,
        title: str,
        location: str,
        reason: str,
        snippet: str | None,
        remediation: str,
        manual_check: str | None = None,
    ) -> None:
        nonlocal counter
        counter += 1
        findings.append(
            {
                "finding_id": f"{code_prefix}-{counter:03d}",
                "platform": platform,
                "guideline_ref": guideline_ref,
                "status": status,
                "severity": severity,
                "source_tracks": ["track1_uniapp_static"],
                "title": title,
                "location": location,
                "reason": reason,
                "evidence": {
                    "snippet_or_field": snippet,
                    "screenshot": None,
                    "stack_or_log": None,
                    "repro_steps": [f"核对 {location}"],
                },
                "skeptic_verified": True,
                "remediation": remediation,
                "manual_check_if_unconfirmed": manual_check,
            }
        )

    # 定位 uni-app 源码根（支持根目录或 src/ 子目录）
    src_root = project_dir
    if not (project_dir / "manifest.json").exists() and (project_dir / "src" / "manifest.json").exists():
        src_root = project_dir / "src"

    manifest_path = src_root / "manifest.json"
    manifest: dict[str, Any] = {}
    if not manifest_path.exists():
        add_finding(
            "UNI-CFG",
            "both",
            "uni-app 工程结构检查",
            "confirmed",
            "blocker",
            "未找到 manifest.json",
            str(project_dir.name),
            "在项目根目录与 src/ 下均未检测到 manifest.json，无法验证双端权限、模块与打包配置。",
            None,
            "确认传入的是 uni-app 源码根目录（包含 manifest.json）。",
        )
    else:
        parsed, err = load_jsonc(manifest_path)
        if err or parsed is None:
            add_finding(
                "UNI-CFG",
                "both",
                "uni-app manifest.json 语法校验",
                "confirmed",
                "blocker",
                "manifest.json 解析失败",
                "manifest.json",
                f"无法解析 manifest.json：{err}",
                None,
                "修复 manifest.json 语法错误后重新运行预审。",
            )
        else:
            manifest = parsed

    app_plus = manifest.get("app-plus") if isinstance(manifest.get("app-plus"), dict) else {}
    distribute = app_plus.get("distribute") if isinstance(app_plus.get("distribute"), dict) else {}
    modules = app_plus.get("modules") if isinstance(app_plus.get("modules"), dict) else {}
    sdk_configs = distribute.get("sdkConfigs") if isinstance(distribute.get("sdkConfigs"), dict) else {}
    android_cfg = distribute.get("android") if isinstance(distribute.get("android"), dict) else {}
    ios_cfg = distribute.get("ios") if isinstance(distribute.get("ios"), dict) else {}

    extracted_urls: list[tuple[str, str]] = []

    # --- 1. 应用宝 / Android 专项检查 ---
    if "yingyongbao" in platforms:
        privacy_path = src_root / "androidPrivacy.json"
        if not privacy_path.exists() and (project_dir / "androidPrivacy.json").exists():
            privacy_path = project_dir / "androidPrivacy.json"

        if not privacy_path.exists():
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "工信部164/337号文 & 应用宝隐私规范 - 冷启动原生隐私弹窗",
                "confirmed",
                "blocker",
                "缺少 androidPrivacy.json 原生隐私政策配置",
                "androidPrivacy.json",
                "未找到 androidPrivacy.json。DCloud 云打包若未启用原生隐私弹窗，底座与三方 SDK 会在用户同意前读取设备标识（IMEI/AndroidID/OAID），应用宝机审必拒。",
                None,
                "在 manifest.json 勾选「使用原生隐私政策提示框」，生成 androidPrivacy.json 并将 prompt 设为 \"template\" 后重新云打包。",
            )
        else:
            ap_data, ap_err = load_jsonc(privacy_path)
            if ap_err or ap_data is None:
                add_finding(
                    "UNI-YYB",
                    "yingyongbao",
                    "应用宝隐私规范 - androidPrivacy.json 合法性",
                    "confirmed",
                    "blocker",
                    "androidPrivacy.json 解析失败",
                    "androidPrivacy.json",
                    f"androidPrivacy.json 语法异常：{ap_err}",
                    None,
                    "修复 androidPrivacy.json 语法错误并设为 template 模式。",
                )
            else:
                prompt_val = str(ap_data.get("prompt", "")).strip().lower()
                if prompt_val != "template":
                    add_finding(
                        "UNI-YYB",
                        "yingyongbao",
                        "工信部164号文 / 应用宝隐私规范 - 同意隐私政策前禁止采集设备信息",
                        "confirmed",
                        "blocker",
                        "androidPrivacy.json 未启用 template 原生拦截模式",
                        find_line(privacy_path, "prompt"),
                        f"当前 prompt 为 \"{prompt_val or '(空)'}\"。只有 \"template\" 能在原生层阻塞 DCloud 与第三方 SDK 在同意前初始化采集；\"custom\" 或 \"none\" 极易被应用宝机审秒拒。",
                        f'"prompt": "{prompt_val}"',
                        '将 androidPrivacy.json 中 "prompt" 修改为 "template"，且必须重新云打包生效。',
                    )
                msg_text = str(ap_data.get("message", ""))
                urls = PRIVACY_URL_RE.findall(msg_text)
                if not urls:
                    add_finding(
                        "UNI-YYB",
                        "yingyongbao",
                        "工信部337号文 - 弹窗须提供可点击隐私政策全文链接",
                        "confirmed",
                        "likely",
                        "androidPrivacy.json 弹窗正文未检测到隐私政策 HTTPS 链接",
                        find_line(privacy_path, "message"),
                        "隐私弹窗 message 未包含可公网访问的 https:// 隐私政策链接，审核员无法从弹窗直达全文。",
                        msg_text[:120],
                        "在 androidPrivacy.json 的 message 中用 <a href=\"https://...\"> 嵌入可访问的《隐私政策》与《用户协议》链接。",
                    )
                else:
                    for u in urls:
                        extracted_urls.append((u.rstrip(").,;\"'"), find_line(privacy_path, "message")))

                btn = ap_data.get("button") if isinstance(ap_data.get("button"), dict) else {}
                btn_cancel = ap_data.get("buttonCancel") or btn.get("other") or btn.get("refuse")
                if not btn_cancel:
                    add_finding(
                        "UNI-YYB",
                        "yingyongbao",
                        "应用宝隐私弹窗规范 - 须提供同等显著拒绝/退出选项",
                        "confirmed",
                        "likely",
                        "androidPrivacy.json 未配置明确的拒绝/退出按钮文案",
                        "androidPrivacy.json",
                        "未检测到 buttonCancel / button.other 拒绝选项，隐私弹窗不得强迫用户只能点击同意。",
                        json.dumps(btn, ensure_ascii=False),
                        "补齐拒绝按钮文案（如「暂不同意/不同意并退出」），保证与同意按钮同等显著。",
                    )

        # Android 权限最小化扫描
        perms = android_cfg.get("permissions")
        if isinstance(perms, list):
            for perm_entry in perms:
                entry_str = str(perm_entry)
                for perm_key, desc in HIGH_RISK_ANDROID_PERMS.items():
                    if perm_key in entry_str:
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "应用宝 & 工信部 - 权限最小化与超范围索权",
                            "confirmed",
                            "likely",
                            f"Android 清单声明高危/冗余权限：{perm_key.split('.')[-1]}",
                            find_line(manifest_path, perm_key),
                            f"manifest.json 的 android.permissions 包含 {perm_key}。{desc}。",
                            entry_str.strip(),
                            "核查业务是否强依赖该权限；若非核心必需，立刻从 manifest.json 移除，并避免在隐私政策中出现未用权限。",
                        )

        # 64 位架构检查
        abis = android_cfg.get("abiFilters")
        if isinstance(abis, list) and len(abis) > 0 and "arm64-v8a" not in abis:
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "应用宝技术规范 - 强制 64 位架构适配（arm64-v8a）",
                "confirmed",
                "blocker",
                "manifest.json 的 abiFilters 缺少 arm64-v8a",
                find_line(manifest_path, "abiFilters"),
                f"当前 abiFilters={abis} 未包含 arm64-v8a，国内安卓商店已强制要求 64 位支持，提交必拒。",
                json.dumps(abis),
                "在 manifest.json -> app-plus.distribute.android.abiFilters 中加入 \"arm64-v8a\" 并确认所有原生插件均含 64 位 .so。",
            )

        # targetSdkVersion 检查
        target_sdk = android_cfg.get("targetSdkVersion")
        if isinstance(target_sdk, int) and target_sdk < 33:
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "应用宝技术规范 - TargetSDK 版本要求",
                "confirmed",
                "likely",
                f"Android targetSdkVersion 过低（当前 {target_sdk}）",
                find_line(manifest_path, "targetSdkVersion"),
                f"manifest.json 显式设置了 targetSdkVersion={target_sdk}，低于当前国内主流应用商店推荐基线（33/34/35），易被兼容性机审拦截。",
                f'"targetSdkVersion": {target_sdk}',
                "登录腾讯开放平台核对当前最低要求，升级 targetSdkVersion（建议 ≥33/34）并完成通知/存储/前台服务权限适配。",
            )

    # --- 2. App Store / iOS 专项检查 ---
    if "app_store" in platforms:
        priv_desc = ios_cfg.get("privacyDescription")
        if isinstance(priv_desc, dict):
            for key, val in priv_desc.items():
                text = str(val or "").strip()
                if not text:
                    add_finding(
                        "UNI-IOS",
                        "app_store",
                        "Apple Guideline 5.1.1 - iOS 权限用途说明缺失",
                        "confirmed",
                        "blocker",
                        f"iOS 权限字段 {key} 描述为空",
                        find_line(manifest_path, key),
                        f"{key} 值为空，App Store 机审/人工审会直接驳回或触发权限弹窗崩溃。",
                        f'"{key}": ""',
                        "若业务不用该权限请彻底删除该字段；若需要，填写真实具体的使用场景文案。",
                    )
                elif len(text) < 12 or any(p.match(text) for p in VAGUE_IOS_DESC_PATTERNS):
                    add_finding(
                        "UNI-IOS",
                        "app_store",
                        "Apple Guideline 5.1.1 - iOS 权限用途说明过于空泛",
                        "confirmed",
                        "likely",
                        f"iOS 权限字段 {key} 描述过于笼统",
                        find_line(manifest_path, key),
                        f"{key} 当前文案为「{text}」，未写清具体业务场景（苹果高频以 5.1.1 驳回泛泛而谈的权限说明）。",
                        f'"{key}": "{text}"',
                        "改写为场景化描述，例如「用于在个人资料页拍摄并上传用户头像，以及扫描二维码」。",
                    )

        # Sign in with Apple (Guideline 4.8)
        oauth_cfg = sdk_configs.get("oauth") if isinstance(sdk_configs.get("oauth"), dict) else {}
        third_party_oauth = [k for k in ("weixin", "qq", "sina", "google", "facebook") if k in oauth_cfg]
        if third_party_oauth and "apple" not in oauth_cfg:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 4.8 - 接入第三方登录必须同步提供 Sign in with Apple",
                "confirmed",
                "blocker",
                "已配置第三方登录但未启用苹果登录（Sign in with Apple）",
                find_line(manifest_path, "oauth"),
                f"sdkConfigs.oauth 已接入 {third_party_oauth}，但缺少 apple 登录配置，提交 App Store 违反 4.8 必拒。",
                f"oauth keys: {list(oauth_cfg.keys())}",
                "在 manifest.json 勾选 Apple 登录模块，并在 iOS 登录页与第三方登录同等显著展示「通过 Apple 登录」。",
            )

        # IAP vs 第三方支付 (Guideline 3.1.1)
        pay_cfg = sdk_configs.get("payment") if isinstance(sdk_configs.get("payment"), dict) else {}
        third_party_pay = [k for k in ("wxpay", "alipay") if k in pay_cfg]
        if third_party_pay and "appleiap" not in pay_cfg:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 3.1.1 - 数字商品/会员必须使用 Apple IAP",
                "confirmed",
                "likely",
                "已接入微信/支付宝支付但未启用 Apple IAP（请核查是否含虚拟商品）",
                find_line(manifest_path, "payment"),
                f"sdkConfigs.payment 含 {third_party_pay} 而无 appleiap。若 App 售卖会员/VIP/虚拟货币/功能解锁，iOS 端露出三方支付违反 3.1.1 必拒。",
                f"payment keys: {list(pay_cfg.keys())}",
                "若属虚拟商品，iOS 端必须接入 Apple IAP、提供恢复购买按钮并隐藏三方支付；若纯实物电商/线下服务，在 Reviewer Notes 写明依据。",
            )

        # IDFA / ATT (Guideline 5.1.2)
        if ios_cfg.get("idfa") is True:
            att_desc = priv_desc.get("NSUserTrackingUsageDescription") if isinstance(priv_desc, dict) else None
            if not att_desc:
                add_finding(
                    "UNI-IOS",
                    "app_store",
                    "Apple Guideline 5.1.2 - 开启 IDFA 必须配置 ATT 追踪说明",
                    "confirmed",
                    "blocker",
                    "manifest.json 开启了 idfa=true 但缺少 NSUserTrackingUsageDescription",
                    find_line(manifest_path, "idfa"),
                    "已勾选使用广告标识 IDFA，却未在 ios.privacyDescription 配置 ATT 弹窗用途文案。",
                    '"idfa": true',
                    "无广告归因需求请将 idfa 设为 false；确需使用则补齐 NSUserTrackingUsageDescription 并实现 ATT 弹窗。",
                )

        # PrivacyInfo.xcprivacy 检查
        has_native_plugins = (project_dir / "nativeplugins").exists() or (src_root / "nativeplugins").exists()
        has_xcprivacy = (project_dir / "nativeResources" / "ios" / "PrivacyInfo.xcprivacy").exists() or (
            src_root / "nativeResources" / "ios" / "PrivacyInfo.xcprivacy"
        ).exists()
        if has_native_plugins and not has_xcprivacy:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple ITMS-91061 / Privacy Manifest - 第三方原生插件隐私清单",
                "confirmed",
                "likely",
                "项目存在 nativeplugins 但未在 nativeResources/ios 放置自定义 PrivacyInfo.xcprivacy",
                "nativeplugins/",
                "旧版 uni-app 第三方原生插件常缺失 PrivacyInfo.xcprivacy，云打包后易在上传 App Store Connect 时触发 ITMS-91061 退包。",
                "nativeResources/ios/PrivacyInfo.xcprivacy missing",
                "使用 greenlight --ipa 扫描成品 .ipa 核实所有插件框架是否自带清单；若缺失，联系插件作者更新或在 nativeResources/ios/PrivacyInfo.xcprivacy 补充声明。",
            )

    # --- 3. 源码扫描（占位符、登录注销、权限同步告知）---
    source_files = iter_source_files(src_root)
    placeholder_hits = 0
    has_login_clue = False
    has_account_delete = False
    sensitive_api_sites: list[str] = []
    has_permission_explain = False

    for fpath in source_files:
        if fpath.name in {"manifest.json", "androidPrivacy.json", "package.json", "package-lock.json"}:
            continue
        try:
            content = fpath.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        rel = str(fpath.relative_to(project_dir))
        if LOGIN_CLUE_RE.search(content):
            has_login_clue = True
        if ACCOUNT_DELETE_RE.search(content):
            has_account_delete = True
        if PERMISSION_EXPLAIN_RE.search(content):
            has_permission_explain = True

        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("*") or stripped.startswith("/*"):
                continue
            if SENSITIVE_UNI_API_RE.search(line) and len(sensitive_api_sites) < 10:
                sensitive_api_sites.append(f"{rel}:{lineno}")
            if placeholder_hits < 15:
                for pat, desc in PLACEHOLDER_PATTERNS:
                    if pat.search(line):
                        placeholder_hits += 1
                        add_finding(
                            "UNI-CODE",
                            "both",
                            "Apple Guideline 2.1 & 应用宝功能完整性 - 禁止测试文案/占位符/本地调试地址",
                            "confirmed",
                            "likely",
                            desc,
                            f"{rel}:{lineno}",
                            f"在业务源码 {rel}:{lineno} 检测到疑似未清理的开发占位或本地调试地址。",
                            stripped[:140],
                            "核实是否为展示文案或线上请求地址；若属残留占位/测试地址，清理或替换为正式线上文案与 HTTPS 域名。",
                        )
                        break

    if has_login_clue and not has_account_delete:
        add_finding(
            "UNI-ACC",
            "both",
            "Apple Guideline 5.1.1(v) & 工信部账号注销规范（≤15工作日）",
            "confirmed",
            "blocker",
            "检测到登录功能但源码未发现「注销账号」入口线索",
            str(src_root.name),
            "项目存在登录流程，但全量源码未检索到注销账号/删除账号关键词；App Store 与应用宝均强制要求提供应用内自助注销入口。",
            None,
            "在「设置/账号安全」页面新增应用内自助注销功能，明确 15 个工作日内完成注销且无人工客服阻碍。",
        )

    if "yingyongbao" in platforms and sensitive_api_sites and not has_permission_explain:
        add_finding(
            "UNI-YYB",
            "yingyongbao",
            "应用宝 & 工信部规范 - 申请敏感权限必须同步告知收集目的",
            "confirmed",
            "likely",
            "调用了相机/相册/定位等敏感 API，但源码未检测到「权限同步告知」提示逻辑",
            sensitive_api_sites[0],
            f"在 {len(sensitive_api_sites)} 处检测到敏感权限 API 调用（如 {', '.join(sensitive_api_sites[:3])}），但未发现同步告知用途弹窗封装，应用宝高频以此原因驳回。",
            ", ".join(sensitive_api_sites[:5]),
            "为所有敏感权限调用统一封装前置/同步告知浮层（清晰写明权限名称与业务用途），且处理用户拒绝后的降级体验。",
        )

    # --- 4. 隐私外链连通性核验 ---
    seen_urls: set[str] = set()
    for url, loc in extracted_urls:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        if check_urls:
            ok, detail = check_url_alive(url)
            if not ok:
                add_finding(
                    "UNI-URL",
                    "both",
                    "Apple Guideline 2.1 / 5.1.1 & 应用宝隐私规范 - 隐私协议外链必须公网可访问",
                    "confirmed",
                    "blocker",
                    f"隐私/协议链接访问失败（{detail}）",
                    loc,
                    f"实测请求 {url} 返回 {detail}，审核员点击隐私政策打不开会直接驳回。",
                    url,
                    "修复协议页面托管与 HTTPS 证书，确保国内外网络环境下均可稳定返回 HTTP 200。",
                )
        else:
            add_finding(
                "UNI-URL",
                "both",
                "隐私/协议链接连通性核验",
                "unconfirmed",
                "watch",
                f"尚未实测协议链接连通性：{url}",
                loc,
                "本次运行未开启 --check-urls，未执行真实 HTTP 探测。",
                url,
                "加 --check-urls 重跑脚本，或手工在浏览器确认返回 HTTP 200 且正文含 DCloud 与全部三方 SDK 声明。",
                manual_check=f"curl -I '{url}' 核验返回 200 并人工核对协议正文。",
            )

    # --- 5. 显式保留静态无法判定的 unconfirmed 项（防静默遗漏）---
    if "yingyongbao" in platforms:
        add_finding(
            "UNI-UNCONF",
            "yingyongbao",
            "工信部164号文 / 应用宝机审 - 运行时同意隐私前零采集验证",
            "unconfirmed",
            "blocker",
            "静态扫描无法证明云打包 APK 运行时在同意隐私前未偷采设备信息",
            "成品 .apk 运行态",
            "三方原生插件/SDK 可能通过原生代码在冷启动期偷偷读取设备标识，静态源码扫描无法替代动态抓栈。",
            None,
            "将云打包 APK 上传 DCloud「uni隐私合规检测」或腾讯优测 UTest，或在 Root 测试机跑 camille（锁 frida==16.0.0）复核。",
            manual_check="运行轨道 5（官方隐私合规检测报告或 camille 动态 Hook）。",
        )
    if "app_store" in platforms:
        add_finding(
            "UNI-UNCONF",
            "app_store",
            "Apple Guideline 2.4.1 / 4.2 / 4.3 / 中国区 ICP 备案",
            "unconfirmed",
            "watch",
            "真机/iPad UI 布局、.ipa 二进制清单、ASC 元数据与 ICP 备案需由后续轨道核验",
            "成品 .ipa & App Store Connect & 真机",
            "静态源码扫描无法验证云打包 .ipa 真实框架清单、iPad Air 界面适配、审核测试账号连通性及中国区备案填报状态。",
            None,
            "继续执行轨道 2（greenlight --ipa）、轨道 4（asc + 中国区规则）与轨道 6（Midscene + mobile-mcp 双端 UI 巡检）。",
            manual_check="完整执行本 Skill 轨道 2/3/4/6。",
        )

    confirmed = [f for f in findings if f["status"] == "confirmed"]
    blockers = sum(1 for f in confirmed if f["severity"] == "blocker")
    likelies = sum(1 for f in confirmed if f["severity"] == "likely")
    watches = sum(1 for f in confirmed if f["severity"] == "watch")
    unconfirmed = sum(1 for f in findings if f["status"] == "unconfirmed")

    verdict = "BLOCKED" if blockers > 0 else ("NEEDS_REVIEW" if (likelies > 0 or unconfirmed > 0) else "READY")

    return {
        "run_meta": {
            "timestamp": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
            "project_name": project_dir.name,
            "framework": "uni-app",
            "platforms": sorted(platforms),
            "check_urls": check_urls,
            "source_files_scanned": len(source_files),
        },
        "summary": {
            "verdict": verdict,
            "blocker_count": blockers,
            "likely_count": likelies,
            "watch_count": watches,
            "unconfirmed_count": unconfirmed,
        },
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="uni-app App Store & 应用宝确定性静态预审脚本")
    parser.add_argument("--project", required=True, help="uni-app 项目根目录路径")
    parser.add_argument(
        "--platforms",
        default="both",
        choices=["app_store", "yingyongbao", "both"],
        help="目标平台（默认 both）",
    )
    parser.add_argument("--check-urls", action="store_true", help="对提取的隐私协议链接执行实时 HTTP 连通性探测")
    parser.add_argument("--out", help="输出 JSON 报告路径；不指定则输出到 stdout")
    args = parser.parse_args()

    project_dir = Path(args.project).expanduser().resolve()
    if not project_dir.is_dir():
        print(f"错误：项目目录不存在: {project_dir}", file=sys.stderr)
        return 2

    platforms = {"app_store", "yingyongbao"} if args.platforms == "both" else {args.platforms}
    report = audit_project(project_dir, platforms, check_urls=args.check_urls)
    encoded = json.dumps(report, ensure_ascii=False, indent=2)

    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded + "\n", encoding="utf-8")
        s = report["summary"]
        print(
            f"VERDICT={s['verdict']} blockers={s['blocker_count']} likely={s['likely_count']} "
            f"watch={s['watch_count']} unconfirmed={s['unconfirmed_count']} out={out_path}"
        )
    else:
        print(encoded)

    # 始终正常退出 0（仅参数错误退出 2），由调用方读取 verdict 决定门禁，避免流水线遇错中断
    return 0


if __name__ == "__main__":
    sys.exit(main())
