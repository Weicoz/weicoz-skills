#!/usr/bin/env python3
"""
uni-app / uni-app x 双端（App Store + 应用宝）确定性静态上架预审脚本。

特点：
- 仅使用 Python 3 标准库（零第三方依赖），跨平台可运行。
- 对 manifest.json 使用字符串感知的 JSONC 状态机解析（保留字符串内 // 与 ,}）；pages.json 随业务源码做文本扫描。
- 对 androidPrivacy.json 执行严格 JSON 校验（DCloud 官方明确禁止添加注释，否则原生弹窗失效）。
- 严格对齐 DCloud 官方 schema（buttonAccept / buttonRefuse、sdkConfigs.payment.weixin、__platform__、modules）。
- 区分 uni-app x 隐私协议机制（agreePrivacyAuthorization / uni.getPrivacySetting）与 --build-mode offline。
- 识别 uni-app 条件编译（#ifdef/#ifndef APP-ANDROID / APP-IOS 等）以精准检出双端对立红线，剥离注释；启发式告警默认 skeptic_verified=false 待阶段 3 反证。
"""

from __future__ import annotations

import argparse
import datetime as dt
import html as html_lib
import json
import os
import re
import struct
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


BASE_SKIP_DIRS = {
    ".git",
    ".hbuilderx",
    "node_modules",
    "unpackage",
    "dist",
    "build",
    ".venv",
    "__pycache__",
    "__tests__",
}

CODE_EXTS = {".vue", ".nvue", ".uvue", ".js", ".ts", ".uts", ".json"}
TEST_FILE_RE = re.compile(r"(?:\.spec|\.test)\.[^.]+$", re.I)

HIGH_RISK_ANDROID_PERMS = {
    "android.permission.READ_PHONE_STATE": "应用宝高频拒审权限：读取设备标识/通话状态，非核心强需求必须移除",
    "android.permission.QUERY_ALL_PACKAGES": "高危权限：读取已安装应用列表，未获强合规理由极易被应用宝拦截",
    "android.permission.READ_CALL_LOG": "超范围通讯敏感权限，常规业务禁止申请",
    "android.permission.READ_SMS": "超范围短信敏感权限，常规业务禁止申请",
    "android.permission.RECEIVE_SMS": "超范围短信敏感权限，常规业务禁止申请",
    "android.permission.ACCESS_BACKGROUND_LOCATION": "后台持续定位权限，应用宝与工信部重点抽查项，非导航/轨迹类严禁勾选",
    "android.permission.REQUEST_INSTALL_PACKAGES": "应用内安装未知应用权限，易触发应用宝违规热更新审查",
    "android.permission.WRITE_EXTERNAL_STORAGE": "老旧宽泛存储权限，Android 10+ 应改用分区存储或照片选择器",
    "android.permission.RECEIVE_BOOT_COMPLETED": "开机自启动权限，应用宝高频排查项，非核心强需求须移除，保留须在隐私政策明示【自启动/关联启动】",
    "android.permission.READ_CONTACTS": "通讯录高危敏感权限，非社交/通讯录核心业务严禁申请",
    "android.permission.SYSTEM_ALERT_WINDOW": "悬浮窗权限，应用宝重点核查项，非强需求应移除",
    "android.permission.PACKAGE_USAGE_STATS": "应用使用情况统计高危权限，常规业务严禁申请",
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

SENSITIVE_UNI_API_MAP: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\buni\.(?:chooseImage|chooseMedia|chooseVideo)\s*\("), "NSPhotoLibraryUsageDescription", "相册/媒体选取"),
    (re.compile(r"\buni\.(?:saveImageToPhotosAlbum|saveVideoToPhotosAlbum)\s*\("), "NSPhotoLibraryAddUsageDescription", "保存媒体到相册"),
    (re.compile(r"\buni\.scanCode\s*\("), "NSCameraUsageDescription", "扫码/相机"),
    (re.compile(r"\buni\.(?:getLocation|chooseLocation)\s*\("), "NSLocationWhenInUseUsageDescription", "获取地理位置"),
    (re.compile(r"\buni\.getRecorderManager\s*\("), "NSMicrophoneUsageDescription", "录音/麦克风"),
    (re.compile(r"\buni\.openBluetoothAdapter\s*\("), "NSBluetoothAlwaysUsageDescription", "蓝牙设备访问"),
    (re.compile(r"\b(?:uni\.addPhoneContact|plus\.contacts\.\w+)\s*\("), "NSContactsUsageDescription", "通讯录读写"),
    (re.compile(r"\b(?:uni\.authorize|plus\.android\.requestPermissions)\s*\("), "", "主动权限申请"),
]

PERMISSION_EXPLAIN_RE = re.compile(
    r"(?:同步告知|权限说明|用途说明|申请.{0,8}权限|permissionModal|requestPermissionWithTip|explainPermission|showPermissionTip)",
    re.I,
)
ACCOUNT_DELETE_RE = re.compile(r"(?:注销账号|账号注销|删除账号|deleteAccount|cancelAccount|unregister)", re.I)
STRONG_LOGIN_CLUE_RE = re.compile(
    r"(?:\buni\.login\s*\(|\bplus\.oauth\b|pages/login|['\"][^'\"]*login\.vue['\"]|\bsignIn\s*\(|\bloginBy[A-Z])",
    re.I,
)
APP_EXIST_CHECK_RE = re.compile(
    r"(?:\bisApplicationExist\b|\bcheckApplicationExist\b|\bcanOpenURL\b|\bisAppExist\b|\bnativeClient\b)"
)
APP_QUIT_RE = re.compile(r"\bplus\.runtime\.quit\s*\(")
ITMS_SERVICES_RE = re.compile(r"itms-services://", re.I)
IOS_WGT_INSTALL_RE = re.compile(r"\bplus\.runtime\.install\s*\(")
IOS_INAPP_UPDATE_RE = re.compile(
    r"(?:检查更新|发现新版本|下载最新版本|版本更新).{0,24}(?:downloadFile|openURL|\.apk|\.wgt)",
    re.I,
)
IOS_REDEEM_CODE_RE = re.compile(r"(?:兑换码|激活码|卡密|redeemCode|activationCode)", re.I)
CLIPBOARD_READ_RE = re.compile(r"\buni\.getClipboardData\s*\(")
SENSOR_API_RE = re.compile(r"\buni\.(?:onAccelerometerChange|startAccelerometer|onGyroscopeChange|startGyroscope)\s*\(")
UNIAPP_X_PRIVACY_RE = re.compile(r"(?:agreePrivacyAuthorization|\buni\.getPrivacySetting\s*\()")
PRIVACY_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.I)
ANCHOR_TAG_RE = re.compile(r'<a\b[^>]*href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
LOCAL_HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']+)["\']', re.I)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

COND_LINE_PREFIX_RE = re.compile(r"^(?://|/\*|<!--)\s*#(ifdef|ifndef|endif)\b(.*)$")
VALID_COND_EXPR_RE = re.compile(r"^[A-Za-z0-9_\-]+(?:\s*\|\|\s*[A-Za-z0-9_\-]+)*$")
INLINE_HTML_COND_RE = re.compile(r"<!--\s*#(ifdef|ifndef|endif)\b(.*?)-->")
SINGLE_LINE_HTML_WRAP_RE = re.compile(
    r"^\s*(?:<(?!!--)[^>]+>\s*)*<!--\s*#(ifdef|ifndef)\b(.*?)-->(?:(?!<!--\s*#(?:ifdef|ifndef|endif)\b).)*<!--\s*#endif\s*-->(?:\s*</[^>]+>)*\s*$"
)
IOS_PLATFORM_TAGS = {"APP-IOS", "APP-PLUS", "APP", "APP-VUE", "APP-NVUE", "APP-PLUS-NVUE"}
ANDROID_PLATFORM_TAGS = {"APP-ANDROID", "APP-PLUS", "APP", "APP-VUE", "APP-NVUE", "APP-PLUS-NVUE"}
KNOWN_PLATFORM_PREFIXES = ("APP", "MP", "H5", "WEB", "QUICKAPP", "HARMONY")
SENSITIVE_IOS_BG_MODES = {
    "location",
    "audio",
    "voip",
    "fetch",
    "processing",
    "bluetooth-central",
    "bluetooth-peripheral",
}
PRIVACY_POLICY_REQUIRED_CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("DCloud / uni-app 底座说明", re.compile(r"dcloud|uni-?app|5\+\s*app|wap2app|数字天堂", re.I)),
    ("第三方 SDK 清单", re.compile(r"第三方\s*sdk|sdk\s*(?:目录|清单|列表|说明)|接入的第三方|第三方共享|合作方", re.I)),
    (
        "联系方式 / 投诉举报渠道",
        re.compile(r"联系我们|联系方式|投诉|举报|个人信息保护负责人|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
    ("发布 / 生效 / 更新日期", re.compile(r"(?:生效|更新|发布)日期|(?:生效|更新)时间|(?:更新|生效|发布)于|版本日期")),
    ("账号注销与处理时限", re.compile(r"注销|删除账号|15\s*个?工作日")),
    ("未成年人 / 儿童隐私条款", re.compile(r"未成年人|儿童|14\s*周岁|十四周岁")),
    (
        "申请权限及用途清单",
        re.compile(r"权限清单|权限列表|系统权限|申请.{0,6}权限|权限说明|调用.{0,6}权限|权限及用途|\bpermissions?\b", re.I),
    ),
]
ANDROID_PERM_NAME_RE = re.compile(r"android\.permission\.([A-Z0-9_]+)")
ANDROID_PERM_POLICY_KEYWORDS: dict[str, tuple[str, re.Pattern[str]]] = {
    "CAMERA": ("相机", re.compile(r"相机|摄像头|拍照|\bcamera\b", re.I)),
    "ACCESS_FINE_LOCATION": ("定位/位置", re.compile(r"位置|定位|地理|\bgps\b|\blocation\b", re.I)),
    "ACCESS_COARSE_LOCATION": ("定位/位置", re.compile(r"位置|定位|地理|\bgps\b|\blocation\b", re.I)),
    "ACCESS_BACKGROUND_LOCATION": ("后台定位", re.compile(r"后台.{0,4}(?:位置|定位)|持续定位|background.{0,8}location", re.I)),
    "READ_PHONE_STATE": ("设备信息/电话状态", re.compile(r"设备信息|设备标识|设备识别|电话状态|\bimei\b|\boaid\b|android\s*id|read_phone_state", re.I)),
    "WRITE_EXTERNAL_STORAGE": ("存储/相册", re.compile(r"存储|相册|照片|读写.{0,4}文件|外部存储|\bstorage\b", re.I)),
    "READ_EXTERNAL_STORAGE": ("存储/相册", re.compile(r"存储|相册|照片|读取.{0,4}文件|外部存储|\bstorage\b", re.I)),
    "READ_MEDIA_IMAGES": ("相册/图片", re.compile(r"相册|照片|图片|媒体文件|read_media_images", re.I)),
    "READ_MEDIA_VIDEO": ("相册/视频", re.compile(r"相册|视频|媒体文件|read_media_video", re.I)),
    "RECORD_AUDIO": ("麦克风/录音", re.compile(r"麦克风|录音|语音|\bmicrophone\b|record_audio", re.I)),
    "READ_CONTACTS": ("通讯录", re.compile(r"通讯录|联系人|\bcontacts\b", re.I)),
    "QUERY_ALL_PACKAGES": ("应用安装列表", re.compile(r"应用列表|已安装应用|软件安装列表|query_all_packages", re.I)),
    "RECEIVE_BOOT_COMPLETED": ("自启动/关联启动", re.compile(r"自启动|关联启动|开机启动", re.I)),
    "SYSTEM_ALERT_WINDOW": ("悬浮窗", re.compile(r"悬浮窗|浮窗|system_alert_window", re.I)),
}


def strip_jsonc(raw: str) -> str:
    """状态机移除 JSONC 中的 // 与 /* */ 注释及对象/数组尾逗号，严密保护字符串字面量。"""
    no_comments: list[str] = []
    i = 0
    n = len(raw)
    in_str = False
    escape = False
    while i < n:
        ch = raw[i]
        if in_str:
            no_comments.append(ch)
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
            no_comments.append(ch)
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
                    no_comments.append("\n")
                i += 1
            i += 2
            continue
        no_comments.append(ch)
        i += 1

    cleaned = "".join(no_comments)
    out: list[str] = []
    i = 0
    n = len(cleaned)
    in_str = False
    escape = False
    while i < n:
        ch = cleaned[i]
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
        if ch == ",":
            j = i + 1
            while j < n and cleaned[j] in " \t\r\n":
                j += 1
            if j < n and cleaned[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


SCRIPT_BLOCK_RE = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.I | re.S)
STYLE_BLOCK_RE = re.compile(r"(<style\b[^>]*>)(.*?)(</style>)", re.I | re.S)
REGEX_PRECEDING_CHARS = set("(,=:[!&|?{};~+-*%<>^")
REGEX_PRECEDING_WORDS = {
    "return",
    "case",
    "throw",
    "in",
    "of",
    "typeof",
    "void",
    "delete",
    "yield",
    "await",
    "new",
    "else",
    "do",
}


def strip_css_block_comments_preserve_lines(text: str) -> str:
    """移除 CSS 中的 /* ... */ 注释并保留换行数，未闭合时原样保留。"""
    out: list[str] = []
    i = 0
    n = len(text)
    quote: str | None = None
    escape = False
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote or ch == "\n":
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            close_idx = text.find("*/", i + 2)
            if close_idx == -1:
                out.append(text[i:])
                break
            out.append("\n" * text[i : close_idx + 2].count("\n"))
            i = close_idx + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _try_consume_regex_literal(text: str, start: int) -> int | None:
    """从 text[start]=='/' 尝试消费一个 JS 正则字面量（含转义与 [...] 字符类）；失败返回 None。"""
    n = len(text)
    i = start + 1
    in_class = False
    escape = False
    while i < n:
        ch = text[i]
        if ch in ("\n", "\r"):
            return None
        if escape:
            escape = False
            i += 1
            continue
        if ch == "\\":
            escape = True
            i += 1
            continue
        if in_class:
            if ch == "]":
                in_class = False
            i += 1
            continue
        if ch == "[":
            in_class = True
            i += 1
            continue
        if ch == "/":
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            return i
        i += 1
    return None


def strip_c_block_comments_preserve_lines(text: str) -> str:
    """移除 JS/TS/UTS 中的多行 /* ... */ 注释并保留换行数；识别 // 行注释与正则字面量，未闭合时不吞尾。"""
    out: list[str] = []
    i = 0
    n = len(text)
    quote: str | None = None
    escape = False
    prev_char: str | None = None
    prev_word = ""
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
                prev_char = ch
                prev_word = ""
            elif ch == "\n" and quote in ("'", '"'):
                quote = None
                prev_char = None
                prev_word = ""
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            start = i
            while i < n and text[i] != "\n":
                i += 1
            out.append(text[start:i])
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            close_idx = text.find("*/", i + 2)
            if close_idx == -1:
                out.append(text[i:])
                break
            out.append("\n" * text[i : close_idx + 2].count("\n"))
            i = close_idx + 2
            continue
        if ch == "/":
            can_start_regex = (
                prev_char is None
                or prev_char in REGEX_PRECEDING_CHARS
                or prev_word in REGEX_PRECEDING_WORDS
            )
            if can_start_regex:
                regex_end = _try_consume_regex_literal(text, i)
                if regex_end is not None:
                    out.append(text[i:regex_end])
                    prev_char = "/"
                    prev_word = ""
                    i = regex_end
                    continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch.isalnum() or ch in ("_", "$"):
            start = i
            while i < n and (text[i].isalnum() or text[i] in ("_", "$")):
                i += 1
            word = text[start:i]
            out.append(word)
            prev_word = word
            prev_char = word[-1]
            continue
        out.append(ch)
        if not ch.isspace():
            prev_char = ch
            prev_word = ""
        i += 1
    return "".join(out)


def strip_vue_script_and_style_block_comments(text: str) -> str:
    """仅对 .vue/.nvue/.uvue 的 <script> 与 <style> 块剥离块注释，避免模板英文撇号触发引号状态。"""
    text = SCRIPT_BLOCK_RE.sub(
        lambda m: f"{m.group(1)}{strip_c_block_comments_preserve_lines(m.group(2))}{m.group(3)}",
        text,
    )
    return STYLE_BLOCK_RE.sub(
        lambda m: f"{m.group(1)}{strip_css_block_comments_preserve_lines(m.group(2))}{m.group(3)}",
        text,
    )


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


def load_strict_json_with_jsonc_fallback(path: Path) -> tuple[dict[str, Any] | None, bool, str | None]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, False, f"读取失败: {exc}"
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None, False, "根节点不是 JSON 对象"
        return data, False, None
    except json.JSONDecodeError as strict_exc:
        try:
            fallback = json.loads(strip_jsonc(raw))
            if isinstance(fallback, dict):
                return fallback, True, f"line {strict_exc.lineno}, col {strict_exc.colno}: {strict_exc.msg}"
        except json.JSONDecodeError:
            pass
        return None, False, f"JSON 解析失败（line {strict_exc.lineno}, col {strict_exc.colno}）: {strict_exc.msg}"


def find_line(project_dir: Path, path: Path, keyword: str, is_json_key: bool = False) -> str:
    try:
        rel = str(path.relative_to(project_dir))
    except ValueError:
        rel = path.name
    key_pat = re.compile(rf'^\s*"{re.escape(keyword)}"\s*:') if is_json_key else None
    fallback_line: int | None = None
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                continue
            if key_pat and key_pat.search(line):
                return f"{rel}:{idx}"
            if fallback_line is None and keyword in line:
                fallback_line = idx
    except OSError:
        return rel
    return f"{rel}:{fallback_line}" if fallback_line else rel


def _eval_cond_scope(kind: str, raw_expr: str, parent_ios: bool, parent_and: bool) -> tuple[bool, bool]:
    """解析 #ifdef/#ifndef 表达式；遇无法识别表达式继承父作用域以保证嵌套栈平衡。"""
    expr = re.sub(r"(?:\*/|-->)\s*$", "", raw_expr).strip()
    if not expr or not VALID_COND_EXPR_RE.match(expr):
        return (parent_ios, parent_and)
    tags = {t.strip().upper() for t in expr.split("||") if t.strip()}
    if not tags or not any(t.startswith(KNOWN_PLATFORM_PREFIXES) for t in tags):
        return (parent_ios, parent_and)
    if kind == "ifdef":
        tag_ios = bool(tags & IOS_PLATFORM_TAGS)
        tag_and = bool(tags & ANDROID_PLATFORM_TAGS)
    else:
        tag_ios = not bool(tags & IOS_PLATFORM_TAGS)
        tag_and = not bool(tags & ANDROID_PLATFORM_TAGS)
    return (parent_ios and tag_ios, parent_and and tag_and)


def _find_multiline_comment_lines(raw_text: str, ext: str) -> set[int]:
    """返回严格位于多行 /* ... */ 或 <!-- ... --> 块注释内的 1-based 行号集合（单行注释除外）。"""
    masked: set[int] = set()

    def mark_c_multiline(segment: str, base_line: int) -> None:
        i = 0
        n = len(segment)
        quote: str | None = None
        escape = False
        prev_char: str | None = None
        prev_word = ""
        cur_line = base_line
        while i < n:
            ch = segment[i]
            if quote is not None:
                if ch == "\n":
                    cur_line += 1
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == quote:
                    quote = None
                    prev_char = ch
                    prev_word = ""
                elif ch == "\n" and quote in ("'", '"'):
                    quote = None
                    prev_char = None
                    prev_word = ""
                i += 1
                continue
            if ch == "/" and i + 1 < n and segment[i + 1] == "/":
                while i < n and segment[i] != "\n":
                    i += 1
                continue
            if ch == "/" and i + 1 < n and segment[i + 1] == "*":
                close_idx = segment.find("*/", i + 2)
                if close_idx == -1:
                    break
                block = segment[i : close_idx + 2]
                nl_cnt = block.count("\n")
                if nl_cnt > 0:
                    for ln in range(cur_line, cur_line + nl_cnt + 1):
                        masked.add(ln)
                    cur_line += nl_cnt
                i = close_idx + 2
                continue
            if ch == "/":
                can_start_regex = (
                    prev_char is None
                    or prev_char in REGEX_PRECEDING_CHARS
                    or prev_word in REGEX_PRECEDING_WORDS
                )
                if can_start_regex:
                    regex_end = _try_consume_regex_literal(segment, i)
                    if regex_end is not None:
                        prev_char = "/"
                        prev_word = ""
                        i = regex_end
                        continue
            if ch in ("'", '"', "`"):
                quote = ch
                i += 1
                continue
            if ch.isalnum() or ch in ("_", "$"):
                start = i
                while i < n and (segment[i].isalnum() or segment[i] in ("_", "$")):
                    i += 1
                word = segment[start:i]
                prev_word = word
                prev_char = word[-1]
                continue
            if ch == "\n":
                cur_line += 1
            elif not ch.isspace():
                prev_char = ch
                prev_word = ""
            i += 1

    if ext in {".vue", ".nvue", ".uvue"}:
        for m in HTML_COMMENT_RE.finditer(raw_text):
            if "\n" in m.group(0):
                start_ln = raw_text.count("\n", 0, m.start()) + 1
                end_ln = start_ln + m.group(0).count("\n")
                for ln in range(start_ln, end_ln + 1):
                    masked.add(ln)
        for m in SCRIPT_BLOCK_RE.finditer(raw_text):
            base_ln = raw_text.count("\n", 0, m.start(2)) + 1
            mark_c_multiline(m.group(2), base_ln)
        for m in STYLE_BLOCK_RE.finditer(raw_text):
            base_ln = raw_text.count("\n", 0, m.start(2)) + 1
            mark_c_multiline(m.group(2), base_ln)
    elif ext in {".js", ".ts", ".uts"}:
        mark_c_multiline(raw_text, 1)
    return masked


def compute_line_platforms(
    raw_lines: list[str],
    masked_lines: set[int] | None = None,
    allow_inline_html: bool = True,
) -> list[tuple[bool, bool]]:
    """逐行跟踪 uni-app 条件编译（#ifdef / #ifndef / #endif），返回每行 (applies_ios, applies_android)。"""
    stack: list[tuple[bool, bool]] = [(True, True)]
    scopes: list[tuple[bool, bool]] = []
    skip_set = masked_lines or set()
    for idx, line in enumerate(raw_lines, start=1):
        if idx in skip_set:
            scopes.append(stack[-1])
            continue
        stripped = line.strip()
        if allow_inline_html:
            single_wrap = SINGLE_LINE_HTML_WRAP_RE.match(stripped)
            if single_wrap:
                kind = single_wrap.group(1).lower()
                parent_ios, parent_and = stack[-1]
                scopes.append(_eval_cond_scope(kind, single_wrap.group(2), parent_ios, parent_and))
                continue
        m = COND_LINE_PREFIX_RE.match(stripped)
        if m:
            kind = m.group(1).lower()
            raw_expr = m.group(2) or ""
            if stripped.startswith("<!--") and "-->" in raw_expr:
                raw_expr = raw_expr.split("-->", 1)[0]
            elif stripped.startswith("/*") and "*/" in raw_expr:
                raw_expr = raw_expr.split("*/", 1)[0]
            if kind == "endif":
                if len(stack) > 1:
                    stack.pop()
            else:
                parent_ios, parent_and = stack[-1]
                stack.append(_eval_cond_scope(kind, raw_expr, parent_ios, parent_and))
            scopes.append(stack[-1])
            continue
        inline_hits = list(INLINE_HTML_COND_RE.finditer(line)) if allow_inline_html else []
        if inline_hits:
            line_scope = stack[-1]
            for hit in inline_hits:
                kind = hit.group(1).lower()
                if kind == "endif":
                    if len(stack) > 1:
                        stack.pop()
                else:
                    parent_ios, parent_and = stack[-1]
                    stack.append(_eval_cond_scope(kind, hit.group(2) or "", parent_ios, parent_and))
            scopes.append(line_scope)
        else:
            scopes.append(stack[-1])
    return scopes


def inspect_png_header(path: Path) -> tuple[int | None, int | None, bool, str | None]:
    """纯标准库检查 PNG 尺寸与是否含 Alpha/透明通道（覆盖 ColorType 4/6 与 tRNS 块）。"""
    try:
        with path.open("rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                return None, None, False, "不是标准 PNG 文件"
            ihdr_hdr = fh.read(8)
            if len(ihdr_hdr) < 8:
                return None, None, False, "PNG IHDR 块不完整"
            ihdr_len, ihdr_type = struct.unpack(">I4s", ihdr_hdr)
            if ihdr_type != b"IHDR" or ihdr_len < 13 or ihdr_len > 1024:
                return None, None, False, "PNG 缺少合法 IHDR 头"
            ihdr_body = fh.read(ihdr_len)
            if len(ihdr_body) < 13:
                return None, None, False, "PNG IHDR 内容被截断"
            fh.read(4)
            width, height, _bit_depth, color_type = struct.unpack(">IIBB", ihdr_body[:10])
            has_alpha = color_type in (4, 6)
            if not has_alpha:
                for _ in range(1024):
                    hdr = fh.read(8)
                    if len(hdr) < 8:
                        break
                    chunk_len, chunk_type = struct.unpack(">I4s", hdr)
                    if chunk_type == b"tRNS":
                        has_alpha = True
                        break
                    if chunk_type in (b"IDAT", b"IEND"):
                        break
                    fh.seek(chunk_len + 4, os.SEEK_CUR)
            return width, height, has_alpha, None
    except OSError as exc:
        return None, None, False, f"读取失败: {exc}"


def extract_visible_text(raw_html: str) -> str:
    cleaned = SCRIPT_BLOCK_RE.sub(" ", raw_html)
    cleaned = STYLE_BLOCK_RE.sub(" ", cleaned)
    cleaned = HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def audit_privacy_policy_text(plain_text: str) -> list[str]:
    return [label for label, pat in PRIVACY_POLICY_REQUIRED_CHECKS if not pat.search(plain_text)]


def audit_privacy_policy_permissions(plain_text: str, declared_perms: set[str]) -> list[str]:
    """比对 manifest.json 声明的敏感 Android 权限是否在隐私政策正文中说明。"""
    missing: list[str] = []
    seen_labels: set[str] = set()
    for perm_name in sorted(declared_perms):
        spec = ANDROID_PERM_POLICY_KEYWORDS.get(perm_name)
        if not spec:
            continue
        label, pat = spec
        if label in seen_labels:
            continue
        if not pat.search(plain_text):
            seen_labels.add(label)
            missing.append(f"{label}（{perm_name}）")
    return missing


def fetch_url_check(url: str, timeout: float = 8.0) -> tuple[bool, str, str]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "weicoz-app-review-preflight/1.3"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", 200)
            raw_bytes = resp.read(262144)
            charset = resp.headers.get_content_charset() if getattr(resp, "headers", None) else None
            body = ""
            if raw_bytes:
                for enc in ([charset] if charset else []) + ["utf-8", "gb18030"]:
                    try:
                        body = raw_bytes.decode(enc)
                        break
                    except (LookupError, UnicodeDecodeError):
                        continue
                else:
                    body = raw_bytes.decode("utf-8", errors="ignore")
            return (200 <= code < 400), f"HTTP {code}", body
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"请求异常: {exc}", ""


def check_url_alive(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    ok, detail, _ = fetch_url_check(url, timeout=timeout)
    return ok, detail


def iter_source_files(root: Path, include_uni_modules: bool = False) -> list[Path]:
    skip = set(BASE_SKIP_DIRS)
    if not include_uni_modules:
        skip.add("uni_modules")
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fname in filenames:
            if TEST_FILE_RE.search(fname):
                continue
            p = Path(dirpath) / fname
            if p.suffix.lower() in CODE_EXTS:
                files.append(p)
    return files


def strip_html_comments_preserve_lines(text: str) -> str:
    return HTML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def parse_int_or_none(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def platform_includes_ios(cfg: Any) -> bool:
    if not isinstance(cfg, dict):
        return True
    plat = cfg.get("__platform__")
    if isinstance(plat, list) and len(plat) > 0:
        return any(str(p).lower() == "ios" for p in plat)
    return True


def audit_project(
    project_dir: Path,
    platforms: set[str],
    check_urls: bool,
    build_mode: str = "cloud",
    include_uni_modules: bool = False,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    counter = 0
    is_offline = build_mode == "offline"
    rebuild_phrase = "重新云打包" if build_mode == "cloud" else "同步更新本地原生工程（AndroidManifest/Gradle/Info.plist/assets）后重新打包"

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
        skeptic_verified: bool = False,
        manual_check: str | None = None,
        native_manifest_bound: bool = False,
    ) -> None:
        nonlocal counter
        counter += 1
        eff_status = status
        eff_severity = severity
        eff_reason = reason
        eff_manual = manual_check
        if is_offline and native_manifest_bound and status == "confirmed":
            eff_status = "unconfirmed"
            eff_severity = "watch"
            eff_reason = (
                f"当前为 offline（本地离线打包）模式，manifest.json/androidPrivacy.json 原生打包配置不一定生效，实际以本地原生工程与成品包为准。原检测信息：{reason}"
            )
            eff_manual = eff_manual or "核对本地 Android/iOS 原生工程配置（AndroidManifest.xml / build.gradle / Info.plist / assets）并运行轨道 2/3 成品包扫描。"

        findings.append(
            {
                "finding_id": f"{code_prefix}-{counter:03d}",
                "platform": platform,
                "guideline_ref": guideline_ref,
                "status": eff_status,
                "severity": eff_severity,
                "source_tracks": ["track1_uniapp_static"],
                "title": title,
                "location": location,
                "reason": eff_reason,
                "evidence": {
                    "snippet_or_field": snippet,
                    "screenshot": None,
                    "stack_or_log": None,
                    "repro_steps": [f"核对 {location}"],
                },
                "skeptic_verified": skeptic_verified,
                "remediation": remediation,
                "manual_check_if_unconfirmed": eff_manual,
            }
        )

    src_root = project_dir
    if not (project_dir / "manifest.json").exists() and (project_dir / "src" / "manifest.json").exists():
        src_root = project_dir / "src"

    manifest_path = src_root / "manifest.json"
    manifest: dict[str, Any] = {}
    framework_label = "uni-app"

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
            "确认传入的是 uni-app 源码根目录（包含 manifest.json 或 src/manifest.json）。",
            skeptic_verified=True,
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
                str(manifest_path.relative_to(project_dir)),
                f"无法解析 manifest.json：{err}",
                None,
                "修复 manifest.json 语法错误后重新运行预审。",
                skeptic_verified=True,
            )
        else:
            manifest = parsed

    is_uniapp_x = ("uni-app-x" in manifest) or (
        "app-plus" not in manifest and any(k in manifest for k in ("app-android", "app-ios"))
    )
    if is_uniapp_x:
        framework_label = "uni-app-x"
        add_finding(
            "UNI-CFG",
            "both",
            "uni-app x 原生配置 Schema 提示",
            "unconfirmed",
            "watch",
            "检测到 uni-app x 工程结构（原生配置位于 app-android / app-ios / nativeResources）",
            str(manifest_path.relative_to(project_dir)) if manifest_path.exists() else "manifest.json",
            "uni-app x 原生打包配置与传统 app-plus 节点存在差异，且隐私弹窗不强制依赖 androidPrivacy.json。",
            None,
            "结合成品 .ipa/.apk 运行轨道 2（greenlight）与轨道 3（MobSF）获取准确二进制配置，并人工核对 app-android/app-ios 清单。",
            skeptic_verified=True,
            manual_check="核对 uni-app x 的 manifest.json（app-android / app-ios）及成品包扫描报告。",
        )

    app_plus = manifest.get("app-plus") if isinstance(manifest.get("app-plus"), dict) else {}
    distribute = app_plus.get("distribute") if isinstance(app_plus.get("distribute"), dict) else {}
    modules = app_plus.get("modules") if isinstance(app_plus.get("modules"), dict) else {}
    sdk_configs = distribute.get("sdkConfigs") if isinstance(distribute.get("sdkConfigs"), dict) else {}
    android_cfg = distribute.get("android") if isinstance(distribute.get("android"), dict) else {}
    ios_cfg = distribute.get("ios") if isinstance(distribute.get("ios"), dict) else {}

    if not android_cfg and isinstance(manifest.get("app-android"), dict):
        android_cfg = manifest["app-android"]
    if not ios_cfg and isinstance(manifest.get("app-ios"), dict):
        ios_cfg = manifest["app-ios"]

    has_modules_section = isinstance(app_plus.get("modules"), dict) and len(modules) > 0
    extracted_urls: list[tuple[str, str, bool | None]] = []
    declared_android_perm_names: set[str] = set()

    # --- 1. 应用宝 / Android 专项检查 ---
    if "yingyongbao" in platforms:
        if not is_uniapp_x:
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
                    "未找到 androidPrivacy.json。uni-app 云打包未启用原生隐私弹窗时，底座与三方 SDK 会在用户同意前读取设备标识（IMEI/AndroidID/OAID），应用宝机审必拒。",
                    None,
                    f'在 manifest.json 勾选「使用原生隐私政策提示框」，生成不含任何注释的 androidPrivacy.json，将 prompt 设为 "template" 后{rebuild_phrase}。',
                    skeptic_verified=True,
                    native_manifest_bound=True,
                )
            else:
                ap_data, has_illegal_comments, ap_err = load_strict_json_with_jsonc_fallback(privacy_path)
                ap_rel = str(privacy_path.relative_to(project_dir))
                if has_illegal_comments:
                    add_finding(
                        "UNI-YYB",
                        "yingyongbao",
                        "DCloud 官方硬性规范 - androidPrivacy.json 严禁包含注释或尾逗号",
                        "confirmed",
                        "blocker",
                        "androidPrivacy.json 含非法注释或尾逗号，会导致原生隐私弹窗失效",
                        ap_rel,
                        f"严格 JSON 解析失败（{ap_err}），但剥离注释/尾逗号后可解析。DCloud 官方文档明确警告 androidPrivacy.json 添加注释会影响隐私政策提示框显示。",
                        ap_err,
                        f"彻底删除 androidPrivacy.json 中的 //、/* */ 注释及尾逗号，确保其为标准严格 JSON 后{rebuild_phrase}。",
                        skeptic_verified=True,
                        native_manifest_bound=True,
                    )
                if ap_data is None:
                    add_finding(
                        "UNI-YYB",
                        "yingyongbao",
                        "应用宝隐私规范 - androidPrivacy.json 合法性",
                        "confirmed",
                        "blocker",
                        "androidPrivacy.json 无法解析",
                        ap_rel,
                        f"androidPrivacy.json 语法异常：{ap_err}",
                        None,
                        f'修复 androidPrivacy.json 为合法严格 JSON 并设 "prompt": "template" 后{rebuild_phrase}。',
                        skeptic_verified=True,
                        native_manifest_bound=True,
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
                            find_line(project_dir, privacy_path, "prompt", is_json_key=True),
                            f'当前 prompt 为 "{prompt_val or "(空)"}"。只有 "template" 能在原生层阻塞 DCloud 与第三方 SDK 在同意前初始化采集；"custom" 或 "none" 极易被应用宝机审秒拒。',
                            f'"prompt": "{prompt_val}"',
                            f'将 androidPrivacy.json 中 "prompt" 修改为 "template" 后{rebuild_phrase}。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )

                    msg_text = str(ap_data.get("message", ""))
                    anchor_hits = ANCHOR_TAG_RE.findall(msg_text)
                    urls = PRIVACY_URL_RE.findall(msg_text)
                    local_hrefs = [
                        h for h in LOCAL_HREF_RE.findall(msg_text) if not h.strip().lower().startswith(("http://", "https://"))
                    ]
                    if not urls and not local_hrefs:
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "工信部337号文 - 弹窗须提供可点击隐私政策全文链接",
                            "confirmed",
                            "likely",
                            "androidPrivacy.json 弹窗正文未检测到隐私政策链接",
                            find_line(project_dir, privacy_path, "message", is_json_key=True),
                            "隐私弹窗 message 未包含 https:// 公网链接或本地 HTML 协议链接，审核员无法从弹窗直达全文。",
                            msg_text[:120],
                            '在 androidPrivacy.json 的 message 中用 <a href="https://..."> 嵌入可访问的《隐私政策》与《用户协议》链接。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )
                    else:
                        msg_loc = find_line(project_dir, privacy_path, "message", is_json_key=True)
                        tagged_urls: dict[str, bool | None] = {}
                        for href, label_html in anchor_hits:
                            clean_u = href.strip().rstrip(").,;\"'。》）")
                            if clean_u.lower().startswith(("http://", "https://")):
                                label_txt = extract_visible_text(label_html)
                                low_u = clean_u.lower()
                                is_priv = ("隐私" in label_txt) or ("privacy" in low_u) or ("yinsi" in low_u)
                                if clean_u in tagged_urls:
                                    if is_priv:
                                        tagged_urls[clean_u] = True
                                else:
                                    tagged_urls[clean_u] = True if is_priv else False
                        for raw_u in urls:
                            clean_u = raw_u.rstrip(").,;\"'")
                            if clean_u not in tagged_urls:
                                low_u = clean_u.lower()
                                if ("privacy" in low_u) or ("yinsi" in low_u):
                                    tagged_urls[clean_u] = True
                                elif any(tok in low_u for tok in ("terms", "agreement", "service", "user-protocol")):
                                    tagged_urls[clean_u] = False
                                else:
                                    tagged_urls[clean_u] = None
                        for clean_u, is_priv in tagged_urls.items():
                            extracted_urls.append((clean_u, msg_loc, is_priv))
                        if local_hrefs and not urls:
                            add_finding(
                                "UNI-YYB",
                                "yingyongbao",
                                "应用宝隐私规范 - 本地 HTML 协议链接核验",
                                "unconfirmed",
                                "watch",
                                f"androidPrivacy.json 使用本地协议路径：{local_hrefs[0]}",
                                msg_loc,
                                "已使用本地 HTML 路径（HBuilderX 3.2.5+ 支持），需确认打包产物中包含该文件且正文含 DCloud 与全部三方 SDK 声明，同时在应用商店后台填写对应公网隐私 URL。",
                                ", ".join(local_hrefs[:3]),
                                "核实本地 HTML 文件存在且与线上《隐私政策》内容一致。",
                                skeptic_verified=True,
                                manual_check="在真机点击弹窗内协议链接确认正常打开，并核对商店后台公网隐私 URL。",
                            )

                    btn_accept = str(ap_data.get("buttonAccept", "")).strip()
                    btn_refuse = str(ap_data.get("buttonRefuse", "")).strip()
                    second_cfg = ap_data.get("second") if isinstance(ap_data.get("second"), dict) else {}
                    second_refuse = str(second_cfg.get("buttonRefuse", "")).strip()
                    disagree_mode = ap_data.get("disagreeMode") if isinstance(ap_data.get("disagreeMode"), dict) else {}
                    if disagree_mode.get("support") is True and disagree_mode.get("loadNativePlugins", True) is not False:
                        explicit_lnp = "loadNativePlugins" in disagree_mode
                        lnp_val = disagree_mode.get("loadNativePlugins")
                        lnp_loc = (
                            find_line(project_dir, privacy_path, "loadNativePlugins", is_json_key=True)
                            if explicit_lnp
                            else find_line(project_dir, privacy_path, "disagreeMode", is_json_key=True)
                        )
                        lnp_snippet = (
                            f'"loadNativePlugins": {json.dumps(lnp_val, ensure_ascii=False)}'
                            if explicit_lnp
                            else '"loadNativePlugins": (省略，DCloud 默认 true)'
                        )
                        lnp_reason = (
                            "用户拒绝隐私政策进入基本功能/仅浏览模式后，loadNativePlugins 未显式设为 false，仍会初始化原生插件并触发同意前设备信息采集，应用宝机审必拒。"
                            if explicit_lnp
                            else "DCloud 官方将 disagreeMode.loadNativePlugins 默认值设为 true。当前开启了 support=true 却省略 loadNativePlugins，用户拒绝隐私进入仅浏览模式时仍会加载原生插件触发同意前偷采，应用宝机审必拒。"
                        )
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "工信部164号文 / DCloud disagreeMode 规范 - 仅浏览模式禁止加载原生插件",
                            "confirmed",
                            "blocker",
                            "androidPrivacy.json 的 disagreeMode 未显式关闭 loadNativePlugins（默认 true）",
                            lnp_loc,
                            lnp_reason,
                            lnp_snippet,
                            f'在 disagreeMode 中显式配置 "loadNativePlugins": false，确保仅浏览模式下零原生插件采集后{rebuild_phrase}。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )
                    if disagree_mode.get("showAlways") is True:
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "应用宝隐私弹窗规范 - 避免拒绝后每次启动重复弹窗骚扰",
                            "confirmed",
                            "watch",
                            "androidPrivacy.json 开启了 disagreeMode.showAlways=true",
                            find_line(project_dir, privacy_path, "showAlways", is_json_key=True),
                            "showAlways=true 会导致用户在选择仅浏览模式后每次冷启动仍强制弹出隐私框，易触发应用宝频繁弹窗提醒。",
                            '"showAlways": true',
                            "确认业务确实需要每次提示；否则将 showAlways 设为 false，仅在用户主动触发需授权功能时再引导同意。",
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )
                    if not btn_accept:
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "DCloud androidPrivacy.json 规范 - 缺少同意按钮文案（buttonAccept）",
                            "confirmed",
                            "likely",
                            "androidPrivacy.json 未配置 buttonAccept",
                            ap_rel,
                            "DCloud 官方 schema 要求顶层字段 buttonAccept 声明同意按钮文案，缺失可能导致弹窗按钮异常。",
                            None,
                            '在 androidPrivacy.json 顶层补充 "buttonAccept": "同意并继续"。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )
                    if not btn_refuse and not second_refuse and not disagree_mode.get("visitorEntry"):
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "应用宝隐私弹窗规范 - 须提供同等显著拒绝/退出选项（buttonRefuse）",
                            "confirmed",
                            "likely",
                            "androidPrivacy.json 未配置明确的拒绝按钮文案（buttonRefuse）",
                            ap_rel,
                            "未检测到 DCloud 官方顶层字段 buttonRefuse（或 second.buttonRefuse / disagreeMode.visitorEntry），隐私弹窗不得强迫用户只能同意。",
                            None,
                            '在 androidPrivacy.json 顶层补充 "buttonRefuse": "暂不同意"（或配置 disagreeMode 游客模式）。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )

                    href_loader = str(ap_data.get("hrefLoader", "")).strip().lower()
                    if href_loader == "default":
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "DCloud 隐私合规建议 - hrefLoader 使用内置 WebView 可能触发同意前采集告警",
                            "confirmed",
                            "watch",
                            'androidPrivacy.json 中 hrefLoader 为 "default"',
                            find_line(project_dir, privacy_path, "hrefLoader", is_json_key=True),
                            'DCloud 官方提示 hrefLoader="default" 使用内置 WebView 打开协议链接，部分检测机构会将其计入同意前采集行为。',
                            '"hrefLoader": "default"',
                            '建议将 hrefLoader 设为 "system"（调用系统浏览器打开隐私政策链接），降低应用宝机审误杀概率。',
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )

        # Android 启动索权策略检查
        for perm_policy_key, label in (
            ("permissionExternalStorage", "存储权限启动索权"),
            ("permissionPhoneState", "设备状态(READ_PHONE_STATE)启动索权"),
        ):
            pol = android_cfg.get(perm_policy_key)
            if isinstance(pol, dict) and str(pol.get("request", "")).strip().lower() in {"once", "always"}:
                add_finding(
                    "UNI-YYB",
                    "yingyongbao",
                    "工信部164号文 / 应用宝规范 - 禁止冷启动一揽子索取敏感权限",
                    "confirmed",
                    "blocker",
                    f"manifest.json 开启了 {label}（{perm_policy_key}.request={pol.get('request')}）",
                    find_line(project_dir, manifest_path, perm_policy_key, is_json_key=True),
                    f"{perm_policy_key}.request 设为 \"{pol.get('request')}\" 会在应用启动时立即弹窗索取敏感权限，违反应用宝「按业务场景按需索权」红线。",
                    json.dumps(pol, ensure_ascii=False),
                    f'将 {perm_policy_key}.request 改为 "none"，在具体业务触发前同步告知并按需申请，随后{rebuild_phrase}。',
                    skeptic_verified=True,
                    native_manifest_bound=True,
                )

        # Android 权限最小化扫描（同步收集已声明权限名供隐私政策正文交叉比对）
        perms = android_cfg.get("permissions")
        if isinstance(perms, list):
            for perm_entry in perms:
                entry_str = str(perm_entry)
                for pname in ANDROID_PERM_NAME_RE.findall(entry_str):
                    declared_android_perm_names.add(pname)
                for perm_key, desc in HIGH_RISK_ANDROID_PERMS.items():
                    if perm_key in entry_str:
                        add_finding(
                            "UNI-YYB",
                            "yingyongbao",
                            "应用宝 & 工信部 - 权限最小化与超范围索权",
                            "confirmed",
                            "likely",
                            f"Android 清单声明高危/冗余权限：{perm_key.split('.')[-1]}",
                            find_line(project_dir, manifest_path, perm_key),
                            f"manifest.json 的 android.permissions 包含 {perm_key}。{desc}。",
                            entry_str.strip(),
                            f"核查业务是否强依赖该权限；若非核心必需，立刻移除并{rebuild_phrase}。",
                            skeptic_verified=False,
                            native_manifest_bound=True,
                        )

        # 64 位架构检查
        abis = android_cfg.get("abiFilters")
        if isinstance(abis, list) and len(abis) > 0:
            if "arm64-v8a" not in abis:
                add_finding(
                    "UNI-YYB",
                    "yingyongbao",
                    "应用宝技术规范 - 强制 64 位架构适配（arm64-v8a）",
                    "confirmed",
                    "blocker",
                    "manifest.json 的 abiFilters 缺少 arm64-v8a",
                    find_line(project_dir, manifest_path, "abiFilters", is_json_key=True),
                    f"当前 abiFilters={abis} 未包含 arm64-v8a，国内安卓商店已强制要求 64 位支持，提交必拒。",
                    json.dumps(abis),
                    f'加入 "arm64-v8a" 架构并确认所有插件含 64 位 .so 后{rebuild_phrase}。',
                    skeptic_verified=True,
                    native_manifest_bound=True,
                )
        elif manifest:
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "应用宝技术规范 - 64 位架构适配核验",
                "unconfirmed",
                "watch",
                "manifest.json 未显式声明 android.abiFilters",
                str(manifest_path.relative_to(project_dir)) if manifest_path.exists() else "manifest.json",
                "未显式配置 abiFilters 时由打包模板或原生 Gradle 决定，需通过轨道 3（MobSF）核验成品 APK 的 lib/arm64-v8a/ 完整性。",
                None,
                '建议显式确认 "arm64-v8a" 并用 MobSF 核查成品 APK。',
                skeptic_verified=True,
                manual_check="运行 MobSF 或 unzip -l app.apk | grep lib/arm64-v8a 确认 64 位 .so 完整。",
            )

        # targetSdkVersion 检查
        raw_target_sdk = android_cfg.get("targetSdkVersion")
        target_sdk = parse_int_or_none(raw_target_sdk)
        if target_sdk is not None and target_sdk < 33:
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "应用宝技术规范 - TargetSDK 版本要求",
                "confirmed",
                "likely",
                f"Android targetSdkVersion 过低（当前 {target_sdk}）",
                find_line(project_dir, manifest_path, "targetSdkVersion", is_json_key=True),
                f"manifest.json 显式设置了 targetSdkVersion={raw_target_sdk!r}，低于当前国内主流应用商店推荐基线（33/34/35），易被兼容性机审拦截。",
                f'"targetSdkVersion": {json.dumps(raw_target_sdk)}',
                f"登录腾讯开放平台核对当前最低要求，升级 targetSdkVersion（建议 ≥33/34）并完成权限适配后{rebuild_phrase}。",
                skeptic_verified=True,
                native_manifest_bound=True,
            )

    # --- 2. App Store / iOS 专项检查 ---
    ios_needs_app_exist_check: list[str] = []
    if "app_store" in platforms:
        if "UIWebview" in modules:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 2.5.1 / ITMS-90809 - 禁止使用已废弃的 UIWebView",
                "confirmed",
                "blocker",
                "manifest.json 模块列表仍包含 UIWebview",
                find_line(project_dir, manifest_path, "UIWebview", is_json_key=True),
                "app-plus.modules 中勾选了 UIWebview，苹果 App Store 上传即退包（ITMS-90809）。",
                '"UIWebview": ...',
                f"移除 UIWebview 模块，全面使用 WKWebView 后{rebuild_phrase}。",
                skeptic_verified=True,
                native_manifest_bound=True,
            )

        # iOS 1024x1024 App Store 图标 Alpha 透明通道检查（ITMS-90717）
        dist_icons = distribute.get("icons") if isinstance(distribute.get("icons"), dict) else {}
        ios_icons = dist_icons.get("ios") if isinstance(dist_icons.get("ios"), dict) else {}
        if not ios_icons and isinstance(ios_cfg.get("icons"), dict):
            ios_icons = ios_cfg["icons"]
        appstore_icon_rel = ios_icons.get("appstore") if isinstance(ios_icons, dict) else None
        if isinstance(appstore_icon_rel, str) and appstore_icon_rel.strip():
            icon_cand = src_root / appstore_icon_rel.strip()
            if not icon_cand.exists():
                icon_cand = project_dir / appstore_icon_rel.strip()
            if icon_cand.is_file():
                w, h, has_alpha, png_err = inspect_png_header(icon_cand)
                try:
                    icon_loc = str(icon_cand.relative_to(project_dir))
                except ValueError:
                    icon_loc = str(icon_cand)
                if png_err:
                    add_finding(
                        "UNI-IOS",
                        "app_store",
                        "Apple ITMS-90717 - App Store 1024x1024 图标格式校验",
                        "confirmed",
                        "likely",
                        f"iOS App Store 图标解析异常：{png_err}",
                        icon_loc,
                        f"manifest.json 指定的 icons.ios.appstore（{appstore_icon_rel}）无法按标准 PNG 解析（{png_err}）。",
                        appstore_icon_rel,
                        "替换为标准不透明 1024x1024 直角 PNG 图标后重新打包。",
                        skeptic_verified=True,
                        native_manifest_bound=True,
                    )
                else:
                    if has_alpha:
                        add_finding(
                            "UNI-IOS",
                            "app_store",
                            "Apple ITMS-90717 - App Store 图标严禁包含 Alpha 透明通道",
                            "confirmed",
                            "blocker",
                            "iOS 1024x1024 App Store 图标包含 Alpha 透明通道",
                            icon_loc,
                            f"{icon_loc}（{w}x{h}）为带 Alpha/透明通道的 PNG。即便肉眼不透明，上传 App Store Connect 也会触发 ITMS-90717 退包。",
                            f"{icon_loc} ({w}x{h}, hasAlpha=true)",
                            "使用 macOS 预览导出取消勾选 Alpha（或 ImageMagick -alpha remove -alpha off）转为纯 RGB PNG 后重新打包。",
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )
                    if (w, h) != (1024, 1024):
                        add_finding(
                            "UNI-IOS",
                            "app_store",
                            "Apple ITMS-90717 - App Store 图标尺寸必须为 1024x1024",
                            "confirmed",
                            "likely",
                            f"iOS App Store 图标尺寸非 1024x1024（当前 {w}x{h}）",
                            icon_loc,
                            f"{icon_loc} 当前分辨率为 {w}x{h}，App Store 要求大图标严格为 1024x1024 像素直角 PNG。",
                            f"{w}x{h}",
                            "替换为 1024x1024 像素、无圆角且无 Alpha 通道的 PNG 图标。",
                            skeptic_verified=True,
                            native_manifest_bound=True,
                        )

        # iOS 后台运行模式检查（Apple Guideline 2.5.4）
        raw_bg = ios_cfg.get("UIBackgroundModes")
        bg_modes: list[str] = []
        if isinstance(raw_bg, str) and raw_bg.strip():
            bg_modes = [m.strip().lower() for m in raw_bg.split(",") if m.strip()]
        elif isinstance(raw_bg, list):
            bg_modes = [str(m).strip().lower() for m in raw_bg if str(m).strip()]
        risky_bg = [m for m in bg_modes if m in SENSITIVE_IOS_BG_MODES]
        if risky_bg:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 2.5.4 - 后台运行模式（UIBackgroundModes）必要性核查",
                "confirmed",
                "watch",
                f"manifest.json 声明了 iOS 后台运行能力：{', '.join(risky_bg)}",
                find_line(project_dir, manifest_path, "UIBackgroundModes", is_json_key=True),
                f"ios.UIBackgroundModes 包含 {risky_bg}。若 App 无导航、持续轨迹或后台音频等核心持续后台场景，极易被按 Guideline 2.5.4 拒审。",
                json.dumps(raw_bg, ensure_ascii=False),
                "移除未使用的后台能力；若业务确需使用，必须在 App Store Reviewer Notes 解释持续后台必要性并附操作演示视频。",
                skeptic_verified=False,
                native_manifest_bound=True,
            )

        # iOS 出口加密合规声明检查（ITSAppUsesNonExemptEncryption，同时核查 nativeResources/ios/Info.plist 与 uni-app x）
        ios_caps = ios_cfg.get("capabilities") if isinstance(ios_cfg.get("capabilities"), dict) else {}
        ios_plists = ios_caps.get("plists") if isinstance(ios_caps.get("plists"), dict) else {}
        plistcmds_text = json.dumps(ios_cfg.get("plistcmds") or [], ensure_ascii=False)
        native_plist_has_export = False
        for plist_cand in (
            project_dir / "nativeResources" / "ios" / "Info.plist",
            src_root / "nativeResources" / "ios" / "Info.plist",
        ):
            if plist_cand.is_file():
                try:
                    if "ITSAppUsesNonExemptEncryption" in plist_cand.read_text(encoding="utf-8-sig", errors="ignore"):
                        native_plist_has_export = True
                        break
                except OSError:
                    pass
        has_export_compliance = (
            "ITSAppUsesNonExemptEncryption" in ios_plists
            or "ITSAppUsesNonExemptEncryption" in plistcmds_text
            or native_plist_has_export
        )
        if manifest and not has_export_compliance:
            add_finding(
                "UNI-IOS",
                "app_store",
                "App Store Connect 出口加密合规 - ITSAppUsesNonExemptEncryption",
                "confirmed",
                "watch",
                "manifest.json 与 nativeResources/ios/Info.plist 均未显式声明 ITSAppUsesNonExemptEncryption",
                str(manifest_path.relative_to(project_dir)) if manifest_path.exists() else "manifest.json",
                "未在 ios.capabilities.plists、plistcmds 或 nativeResources/ios/Info.plist 声明 ITSAppUsesNonExemptEncryption 时，每次上传均会在 App Store Connect 触发「缺少出口合规信息」人工确认阻断。",
                None,
                '若仅使用常规 HTTPS/系统自带加密，建议在 ios.capabilities.plists（或 nativeResources/ios/Info.plist）中补充 "ITSAppUsesNonExemptEncryption": false。',
                skeptic_verified=True,
                native_manifest_bound=True,
            )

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
                        find_line(project_dir, manifest_path, key, is_json_key=True),
                        f"{key} 值为空，App Store 机审/人工审会直接驳回或触发权限弹窗崩溃。",
                        f'"{key}": ""',
                        "若业务不用该权限请彻底删除该字段；若需要，填写真实具体的使用场景文案。",
                        skeptic_verified=True,
                        native_manifest_bound=True,
                    )
                elif len(text) < 12 or any(p.match(text) for p in VAGUE_IOS_DESC_PATTERNS):
                    add_finding(
                        "UNI-IOS",
                        "app_store",
                        "Apple Guideline 5.1.1 - iOS 权限用途说明过于空泛",
                        "confirmed",
                        "likely",
                        f"iOS 权限字段 {key} 描述过于笼统",
                        find_line(project_dir, manifest_path, key, is_json_key=True),
                        f"{key} 当前文案为「{text}」，未写清具体业务场景（苹果高频以 5.1.1 驳回泛泛而谈的权限说明）。",
                        f'"{key}": "{text}"',
                        "改写为场景化描述，例如「用于在个人资料页拍摄并上传用户头像，以及扫描二维码」。",
                        skeptic_verified=False,
                        native_manifest_bound=True,
                    )

        # Apple Guideline 4.8 等效隐私登录选项（含自有账号/企业等豁免，待 Skeptic 核实）
        oauth_enabled = (not has_modules_section) or ("OAuth" in modules)
        oauth_cfg = sdk_configs.get("oauth") if isinstance(sdk_configs.get("oauth"), dict) else {}
        third_party_oauth = [
            k
            for k in ("weixin", "qq", "sina", "google", "facebook")
            if k in oauth_cfg and platform_includes_ios(oauth_cfg.get(k))
        ]
        if oauth_enabled and third_party_oauth:
            ios_needs_app_exist_check = [k for k in third_party_oauth if k in {"weixin", "qq"}]
        if oauth_enabled and third_party_oauth and "apple" not in oauth_cfg:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 4.8 - 接入第三方登录须提供符合 4.8 隐私条件的等效登录选项（推荐 Sign in with Apple）",
                "confirmed",
                "likely",
                "iOS 端已配置第三方登录但未配置 Sign in with Apple（请核实是否适用 4.8 豁免）",
                find_line(project_dir, manifest_path, "oauth", is_json_key=True),
                f"sdkConfigs.oauth 在 iOS 端启用了 {third_party_oauth} 而无 apple 配置。按现行 Guideline 4.8，使用第三方/社交登录且无专属账号体系豁免时，须同等提供满足 4.8 隐私条件的等效登录（通常为 Sign in with Apple）。",
                f"oauth keys: {list(oauth_cfg.keys())}",
                "若不满足 4.8 豁免条件（企业内部/纯自有登录等），在 manifest.json 勾选 Apple 登录并在 iOS 登录页同等显著展示；若符合豁免，由 Skeptic 确认并在 Reviewer Notes 写明。",
                skeptic_verified=False,
                native_manifest_bound=True,
            )

        # IAP vs 第三方支付 (Guideline 3.1.1)
        pay_enabled = (not has_modules_section) or ("Payment" in modules)
        pay_cfg = sdk_configs.get("payment") if isinstance(sdk_configs.get("payment"), dict) else {}
        third_party_pay = [
            k
            for k in ("weixin", "alipay", "paypal", "stripe", "wxpay")
            if k in pay_cfg and platform_includes_ios(pay_cfg.get(k))
        ]
        if pay_enabled and third_party_pay and "appleiap" not in pay_cfg:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple Guideline 3.1.1 - 数字商品/会员必须使用 Apple IAP",
                "confirmed",
                "likely",
                f"iOS 端已配置第三方支付（{', '.join(third_party_pay)}）但未启用 Apple IAP",
                find_line(project_dir, manifest_path, "payment", is_json_key=True),
                f"sdkConfigs.payment 在 iOS 端启用了 {third_party_pay} 而无 appleiap。若售卖会员/VIP/虚拟货币/功能解锁，iOS 露出三方支付违反 3.1.1 必拒。",
                f"payment keys: {list(pay_cfg.keys())}",
                '若属虚拟商品，iOS 必须接入 appleiap + 恢复购买，并将微信/支付宝限定为 "__platform__": ["android"]；若纯实物电商/线下服务，在 Reviewer Notes 写明依据。',
                skeptic_verified=False,
                native_manifest_bound=True,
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
                    find_line(project_dir, manifest_path, "idfa", is_json_key=True),
                    "已勾选使用广告标识 IDFA，却未在 ios.privacyDescription 配置 ATT 弹窗用途文案。",
                    '"idfa": true',
                    "无广告归因需求请将 idfa 设为 false；确需使用则补齐 NSUserTrackingUsageDescription 并实现 ATT 弹窗。",
                    skeptic_verified=True,
                    native_manifest_bound=True,
                )

        # PrivacyInfo.xcprivacy 检查（同时覆盖 nativeplugins 与 uni_modules/*/utssdk/app-ios）
        native_plugin_dirs: list[Path] = []
        for cand in (project_dir / "nativeplugins", src_root / "nativeplugins"):
            if cand.is_dir():
                native_plugin_dirs.extend([p for p in cand.iterdir() if p.is_dir()])
        for um_root in (project_dir / "uni_modules", src_root / "uni_modules"):
            if um_root.is_dir():
                native_plugin_dirs.extend(list(um_root.glob("*/utssdk/app-ios")))

        has_root_xcprivacy = (project_dir / "nativeResources" / "ios" / "PrivacyInfo.xcprivacy").exists() or (
            src_root / "nativeResources" / "ios" / "PrivacyInfo.xcprivacy"
        ).exists()
        missing_plugin_manifests = [
            str(d.relative_to(project_dir))
            for d in native_plugin_dirs
            if not list(d.rglob("PrivacyInfo.xcprivacy"))
        ]
        if missing_plugin_manifests and not has_root_xcprivacy:
            add_finding(
                "UNI-IOS",
                "app_store",
                "Apple ITMS-91061 / Privacy Manifest - 第三方原生/UTS 插件缺少隐私清单",
                "confirmed",
                "likely",
                "原生/UTS 插件目录未发现 PrivacyInfo.xcprivacy 且未配置项目级兜底清单",
                missing_plugin_manifests[0],
                f"以下插件目录未检测到 PrivacyInfo.xcprivacy：{', '.join(missing_plugin_manifests[:5])}。云打包后上传 App Store Connect 易触发 ITMS-91061 退包。",
                ", ".join(missing_plugin_manifests[:5]),
                "用轨道 2（greenlight --ipa）扫描成品 .ipa 核实所有插件框架清单；若缺失，更新插件或在 nativeResources/ios/PrivacyInfo.xcprivacy 补充声明。",
                skeptic_verified=False,
            )

    # --- 3. 源码扫描（支持条件编译作用域识别，剥离 HTML 注释与 JS/TS/UTS/CSS 块注释）---
    source_files = iter_source_files(src_root, include_uni_modules=include_uni_modules)
    placeholder_hits = 0
    placeholder_overflow = 0
    itms_hits = 0
    has_login_clue = bool(sdk_configs.get("oauth")) if isinstance(sdk_configs.get("oauth"), dict) else False
    has_account_delete = False
    has_app_exist_check = False
    has_uniapp_x_privacy_api = False
    unexplained_perm_sites: list[str] = []
    ios_quit_sites: list[str] = []
    ios_wgt_install_sites: list[str] = []
    ios_update_sites: list[str] = []
    ios_redeem_sites: list[str] = []
    clipboard_app_entry_sites: list[str] = []
    clipboard_other_sites: list[str] = []
    sensor_sites: list[str] = []
    missing_ios_keys: dict[str, tuple[str, str]] = {}
    declared_ios_keys = set(ios_cfg.get("privacyDescription", {}).keys()) if isinstance(ios_cfg.get("privacyDescription"), dict) else set()

    for fpath in source_files:
        if fpath.name in {"manifest.json", "androidPrivacy.json", "package.json", "package-lock.json"}:
            continue
        try:
            raw_content = fpath.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        ext = fpath.suffix.lower()
        masked_lines = _find_multiline_comment_lines(raw_content, ext)
        line_scopes = compute_line_platforms(
            raw_content.splitlines(),
            masked_lines=masked_lines,
            allow_inline_html=(ext in {".vue", ".nvue", ".uvue"}),
        )
        content = raw_content
        if ext in {".vue", ".nvue", ".uvue"}:
            content = strip_html_comments_preserve_lines(content)
            content = strip_vue_script_and_style_block_comments(content)
        elif ext in {".js", ".ts", ".uts"}:
            content = strip_c_block_comments_preserve_lines(content)
        rel = str(fpath.relative_to(project_dir))
        is_app_entry = fpath.name.lower() in {"app.vue", "app.uvue", "app.nvue"}

        non_comment_lines: list[tuple[int, str]] = []
        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            non_comment_lines.append((lineno, line))

        code_only = "\n".join(line for _, line in non_comment_lines)
        if STRONG_LOGIN_CLUE_RE.search(code_only):
            has_login_clue = True
        if ACCOUNT_DELETE_RE.search(code_only):
            has_account_delete = True
        if UNIAPP_X_PRIVACY_RE.search(code_only):
            has_uniapp_x_privacy_api = True

        file_has_perm_explain = bool(PERMISSION_EXPLAIN_RE.search(code_only))

        for lineno, line in non_comment_lines:
            stripped = line.strip()
            applies_ios, applies_android = (
                line_scopes[lineno - 1] if lineno - 1 < len(line_scopes) else (True, True)
            )
            loc = f"{rel}:{lineno}"
            if applies_ios and APP_EXIST_CHECK_RE.search(line):
                has_app_exist_check = True

            for api_pat, req_ios_key, api_label in SENSITIVE_UNI_API_MAP:
                if api_pat.search(line):
                    if applies_android and not file_has_perm_explain and len(unexplained_perm_sites) < 15:
                        unexplained_perm_sites.append(loc)
                    if (
                        "app_store" in platforms
                        and applies_ios
                        and req_ios_key
                        and manifest
                        and not is_uniapp_x
                        and not is_offline
                        and req_ios_key not in declared_ios_keys
                        and req_ios_key not in missing_ios_keys
                    ):
                        missing_ios_keys[req_ios_key] = (loc, api_label)

            if "app_store" in platforms and applies_ios:
                if APP_QUIT_RE.search(line) and len(ios_quit_sites) < 10:
                    ios_quit_sites.append(loc)
                if ITMS_SERVICES_RE.search(line) and itms_hits < 5:
                    itms_hits += 1
                    add_finding(
                        "UNI-IOS",
                        "app_store",
                        "Apple Guideline 2.5.2 - 禁止包含 itms-services:// 外部安装链接",
                        "confirmed",
                        "blocker",
                        "源码包含 itms-services:// 外部企业分发安装链接",
                        loc,
                        f"在 {loc} 检测到 itms-services:// 链接。App Store 严禁引导用户通过企业证书或外部链接安装更新，机审/人工审必拒。",
                        stripped[:140],
                        "彻底移除 iOS 端的 itms-services:// 链接；版本更新仅走 App Store 官方渠道。",
                        skeptic_verified=False,
                    )
                if IOS_WGT_INSTALL_RE.search(line) and len(ios_wgt_install_sites) < 10:
                    ios_wgt_install_sites.append(loc)
                if IOS_INAPP_UPDATE_RE.search(line) and len(ios_update_sites) < 10:
                    ios_update_sites.append(loc)
                if IOS_REDEEM_CODE_RE.search(line) and len(ios_redeem_sites) < 10:
                    ios_redeem_sites.append(loc)

            if "yingyongbao" in platforms and applies_android:
                if CLIPBOARD_READ_RE.search(line):
                    if is_app_entry:
                        if len(clipboard_app_entry_sites) < 10:
                            clipboard_app_entry_sites.append(loc)
                    elif len(clipboard_other_sites) < 10:
                        clipboard_other_sites.append(loc)
                if SENSOR_API_RE.search(line) and len(sensor_sites) < 10:
                    sensor_sites.append(loc)

            if applies_ios or applies_android:
                for pat, desc in PLACEHOLDER_PATTERNS:
                    if pat.search(line):
                        if placeholder_hits < 15:
                            placeholder_hits += 1
                            add_finding(
                                "UNI-CODE",
                                "both",
                                "Apple Guideline 2.1 & 应用宝功能完整性 - 禁止测试文案/占位符/本地调试地址",
                                "confirmed",
                                "likely",
                                desc,
                                loc,
                                f"在业务源码 {loc} 检测到疑似未清理的开发占位或本地调试地址。",
                                stripped[:140],
                                "核实是否为展示文案或线上请求地址；若属残留占位/测试地址，清理或替换为正式线上文案与 HTTPS 域名。",
                                skeptic_verified=False,
                            )
                        else:
                            placeholder_overflow += 1
                        break

    if is_uniapp_x and "yingyongbao" in platforms:
        if not has_uniapp_x_privacy_api:
            add_finding(
                "UNI-YYB",
                "yingyongbao",
                "工信部164/337号文 & DCloud uni-app x 隐私合规 API",
                "unconfirmed",
                "watch",
                "uni-app x 源码未检测到 agreePrivacyAuthorization 或 uni.getPrivacySetting 调用",
                str(src_root.relative_to(project_dir)) if src_root != project_dir else ".",
                "uni-app x 不依赖传统 androidPrivacy.json，但须配合 <button open-type=\"agreePrivacyAuthorization\"> 与 uni.getPrivacySetting 拦截同意前采集；当前静态扫描未发现对应调用。",
                None,
                "核对 uni-app x 首屏隐私弹窗实现，并通过轨道 5（DCloud/优测或 camille）动态验证冷启动同意前零采集。",
                skeptic_verified=True,
                manual_check="核对 uni-app x 隐私弹窗组件代码并运行轨道 5 动态隐私检测。",
            )

    if placeholder_overflow > 0:
        add_finding(
            "UNI-CODE",
            "both",
            "Apple Guideline 2.1 & 应用宝功能完整性 - 占位符命中溢出提醒",
            "confirmed",
            "watch",
            f"另有 {placeholder_overflow} 处占位符/本地调试地址命中未逐条展开",
            str(src_root.relative_to(project_dir)) if src_root != project_dir else ".",
            f"占位符与调试地址总命中 {placeholder_hits + placeholder_overflow} 处，超过单次明细展示上限 15 条。",
            None,
            "使用 rg 全仓清理剩余 TODO / 占位文案 / localhost 地址后重跑本脚本。",
            skeptic_verified=False,
        )

    for req_key, (call_loc, api_label) in missing_ios_keys.items():
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple Guideline 5.1.1 - 调用敏感 API 必须在 Info.plist 声明用途描述",
            "confirmed",
            "likely",
            f"源码调用了{api_label} API，但 manifest.json 缺少 {req_key}",
            call_loc,
            f"在 {call_loc} 检测到{api_label}调用，而 manifest.json -> ios.privacyDescription 未声明 {req_key}，iOS 真机触发可能闪退或被拒。",
            f"missing key: {req_key}",
            f"在 manifest.json -> app-plus.distribute.ios.privacyDescription 中补充场景化的 {req_key} 说明。",
            skeptic_verified=False,
        )

    if has_login_clue and not has_account_delete:
        add_finding(
            "UNI-ACC",
            "both",
            "Apple Guideline 5.1.1(v) & 工信部账号注销规范（≤15工作日）",
            "confirmed",
            "likely",
            "检测到登录/注册调用但源码未发现「注销账号」入口线索",
            str(src_root.relative_to(project_dir)) if src_root != project_dir else ".",
            "项目存在登录流程代码（如 uni.login / OAuth / 登录页），但全量源码未检索到注销/删除账号关键词；App Store 与应用宝均强制要求提供应用内自助注销入口。",
            None,
            "若 App 支持账号注册，必须在「设置/账号安全」新增应用内自助注销功能（承诺 ≤15 个工作日）；若属免注册或外部企业分发账号，经 Skeptic 复核并在审核备注写明。",
            skeptic_verified=False,
        )

    if "yingyongbao" in platforms and unexplained_perm_sites:
        add_finding(
            "UNI-YYB",
            "yingyongbao",
            "应用宝 & 工信部规范 - 申请敏感权限必须同步告知收集目的",
            "confirmed",
            "likely",
            f"{len(unexplained_perm_sites)} 处敏感权限 API 调用所在文件未检测到「权限同步告知」逻辑",
            unexplained_perm_sites[0],
            f"在 {', '.join(unexplained_perm_sites[:3])} 等处检测到相机/相册/定位/麦克风/蓝牙/通讯录等敏感 API 调用，所在文件未见同步告知用途提示封装，应用宝高频以此驳回。",
            ", ".join(unexplained_perm_sites[:5]),
            "核查是否已通过统一全局权限封装弹窗告知用途；若未封装，为敏感权限调用统一补上同步告知浮层并处理用户拒绝后的降级与防重复弹窗冷却。",
            skeptic_verified=False,
        )

    if "app_store" in platforms and ios_needs_app_exist_check and not has_app_exist_check:
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple Guideline 4.2.3 - 苹果审核机常未装微信/QQ，未安装时须动态隐藏三方登录按钮",
            "confirmed",
            "likely",
            f"iOS 端配置了 {', '.join(ios_needs_app_exist_check)} 登录但全仓未检出客户端安装检测（isApplicationExist）",
            find_line(project_dir, manifest_path, "oauth", is_json_key=True),
            f"manifest.json 在 iOS 端启用了 {ios_needs_app_exist_check} 登录，但源码未检索到 plus.runtime.isApplicationExist 等客户端检测逻辑。苹果审核机通常未装微信/QQ，点击无反应或引导下载易触 §4.2.3 被拒。",
            f"oauth: {ios_needs_app_exist_check}",
            "在登录页用 plus.runtime.isApplicationExist({ action: 'weixin://' })（或 mqq://）判断，未安装对应客户端时隐藏该登录按钮。",
            skeptic_verified=False,
        )

    if ios_quit_sites:
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple HIG / Guideline 2.1 - iOS 严禁主动退出应用（plus.runtime.quit）",
            "confirmed",
            "likely",
            f"iOS 可达代码中存在 {len(ios_quit_sites)} 处未做条件编译隔离的 plus.runtime.quit() 调用",
            ios_quit_sites[0],
            f"在 {', '.join(ios_quit_sites[:3])} 等处检测到 plus.runtime.quit() 且不在 #ifdef APP-ANDROID 块内。苹果严禁 App 主动强退（易被判崩溃/违规），双端复用安卓退出逻辑必踩坑。",
            ", ".join(ios_quit_sites[:5]),
            "将 plus.runtime.quit() 包裹在 // #ifdef APP-ANDROID ... // #endif 内（或核实外层已有运行时 platform === 'android' 分支），iOS 端改为清缓存跳首页/登录页。",
            skeptic_verified=False,
        )

    if ios_update_sites:
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple Guideline 2.5.2 / 2.4.5 - iOS 禁止应用内整包下载与检查更新弹窗",
            "confirmed",
            "likely",
            f"iOS 可达代码中检测到 {len(ios_update_sites)} 处应用内下载更新逻辑",
            ios_update_sites[0],
            f"在 {', '.join(ios_update_sites[:3])} 等处检测到未按 #ifdef APP-ANDROID 隔离的应用内更新下载逻辑。iOS 端由 App Store 负责整包更新，弹出外部下载更新入口易触 §2.5.2 拒审。",
            ", ".join(ios_update_sites[:5]),
            "将应用内检查更新与 APK/外部安装包下载逻辑限定在 #ifdef APP-ANDROID 内；iOS 端默认隐藏该入口（仅确需引导更新时可跳转官方 App Store 详情页 itms-apps://）。",
            skeptic_verified=False,
        )

    if ios_wgt_install_sites:
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple Guideline 2.5.2 / 2.5.19 - iOS 端 plus.runtime.install（wgt 热更新）合规复核",
            "confirmed",
            "watch",
            f"iOS 可达代码中检测到 {len(ios_wgt_install_sites)} 处 plus.runtime.install() 调用",
            ios_wgt_install_sites[0],
            f"在 {', '.join(ios_wgt_install_sites[:3])} 等处检测到 plus.runtime.install()。DCloud 轻量 wgt 资源热更新在不改变核心/审核功能时普遍可过审，但严禁安装 APK/外部安装包或用 wgt 动态更改已审核心功能（§2.5.2 / §2.5.19）。",
            ", ".join(ios_wgt_install_sites[:5]),
            "经 Skeptic 复核参数：若用于 APK 整包安装须加 #ifdef APP-ANDROID 隔离；若用于 iOS 轻量 wgt 修复，确保不修改审核核心功能且审核期无隐藏开关。",
            skeptic_verified=False,
        )

    if ios_redeem_sites:
        add_finding(
            "UNI-IOS",
            "app_store",
            "Apple Guideline 3.1.1 / 2.5.19 - iOS 严禁通过兑换码/激活码绕过 Apple IAP",
            "confirmed",
            "watch",
            f"iOS 可达代码中检测到 {len(ios_redeem_sites)} 处兑换码/激活码/卡密线索",
            ios_redeem_sites[0],
            f"在 {', '.join(ios_redeem_sites[:3])} 等处检测到兑换码/激活码文案或标识。若用于兑换外部购买的 VIP/会员/虚拟币，iOS 端违反 §3.1.1 必拒（且严禁用云端审核开关隐藏，防触 §2.5.19）。",
            ", ".join(ios_redeem_sites[:5]),
            "经 Skeptic 核实用途：若涉及数字商品/会员，iOS 端须永久移除该入口并改走 Apple IAP；若纯实物优惠券，在 Reviewer Notes 写明。",
            skeptic_verified=False,
        )

    if clipboard_app_entry_sites:
        add_finding(
            "UNI-YYB",
            "yingyongbao",
            "工信部164号文 / 应用宝隐私规范 - 禁止冷启动/切前台静默读取剪贴板",
            "confirmed",
            "likely",
            "App.vue 入口检测到 uni.getClipboardData()，存在静默/同意前读取剪贴板高危风险",
            clipboard_app_entry_sites[0],
            f"在 {', '.join(clipboard_app_entry_sites[:3])} 检测到 uni.getClipboardData()。应用宝对 App 启动/切前台自动读剪贴板（如口令/邀请码归因）高频秒拒。",
            ", ".join(clipboard_app_entry_sites[:5]),
            "移除 App.vue 生命周期内的自动读剪贴板逻辑，改为用户主动点击「粘贴」按钮后再调用，并在《隐私政策》披露剪贴板使用场景。",
            skeptic_verified=False,
        )

    if clipboard_other_sites:
        add_finding(
            "UNI-YYB",
            "yingyongbao",
            "应用宝隐私规范 - 剪贴板读取须由明确用户交互触发并写入隐私政策",
            "confirmed",
            "watch",
            f"业务源码检测到 {len(clipboard_other_sites)} 处 uni.getClipboardData() 调用",
            clipboard_other_sites[0],
            f"在 {', '.join(clipboard_other_sites[:3])} 等处调用了剪贴板读取，须核实均由用户明确点击触发（非页面 onShow 自动执行）且已在隐私政策披露。",
            ", ".join(clipboard_other_sites[:5]),
            "逐处复核触发时机，确保无页面加载/切前台静默读取，并在《隐私政策》写明剪贴板使用目的。",
            skeptic_verified=False,
        )

    if sensor_sites:
        add_finding(
            "UNI-YYB",
            "yingyongbao",
            "应用宝隐私规范 - 传感器（加速度计/陀螺仪）按需采集与隐私披露",
            "confirmed",
            "watch",
            f"业务源码检测到 {len(sensor_sites)} 处加速度计/陀螺仪传感器 API 调用",
            sensor_sites[0],
            f"在 {', '.join(sensor_sites[:3])} 等处调用了传感器监听接口。应用宝严查无明显场景高频收集传感器数据及未在隐私政策披露行为。",
            ", ".join(sensor_sites[:5]),
            "确认仅在明确交互场景按需监听并及时停止，同步在《隐私政策》列明传感器收集目的；并排查三方广告/统计 SDK 摇一摇采集配置。",
            skeptic_verified=False,
        )

    # --- 4. 隐私外链 HTTPS、连通性与正文自动核验（自动核验 7 项 + manifest 权限交叉比对 / 人工补核完整 9 项）---
    seen_urls: set[str] = set()
    for url, loc, is_privacy in extracted_urls:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        if url.lower().startswith("http://"):
            add_finding(
                "UNI-URL",
                "both",
                "Apple ATS & 应用宝安全合规 - 隐私协议链接应使用 HTTPS",
                "confirmed",
                "likely",
                f"隐私/协议链接使用明文 HTTP：{url}",
                loc,
                f"链接 {url} 使用未加密的 http://，iOS ATS 易拦截无法打开且不符合国内应用商店安全传输要求。",
                url,
                "为协议页面启用有效 HTTPS 证书并将配置中的链接替换为 https://。",
                skeptic_verified=True,
            )
        if check_urls:
            ok, detail, body = fetch_url_check(url)
            if not ok:
                if detail in {"HTTP 401", "HTTP 403", "HTTP 429"}:
                    add_finding(
                        "UNI-URL",
                        "both",
                        "Apple Guideline 2.1 / 5.1.1 & 应用宝隐私规范 - 隐私协议外链返回拦截状态码（需浏览器复核是否 WAF 反爬）",
                        "confirmed",
                        "likely",
                        f"隐私/协议链接返回 {detail}（疑似鉴权/WAF 拦截，待人工复核）",
                        loc,
                        f"脚本探测 {url} 返回 {detail}。可能是 CDN/WAF 拦截非浏览器 UA，也可能是真实鉴权限制（审核员在无登录态浏览器打不开仍会被拒）。",
                        url,
                        "在真实浏览器（无痕模式）打开该链接核验是否返回正常页面；若确有鉴权或地区拦截，立即放行公网访问。",
                        skeptic_verified=False,
                    )
                elif detail.startswith("HTTP "):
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
                        skeptic_verified=True,
                    )
                else:
                    add_finding(
                        "UNI-URL",
                        "both",
                        "Apple Guideline 2.1 / 5.1.1 & 应用宝隐私规范 - 隐私协议外链探测遇工具/网络异常",
                        "unconfirmed",
                        "watch",
                        f"隐私/协议链接探测异常（{detail}）",
                        loc,
                        f"探测 {url} 时发生网络/工具异常（{detail}），无法据此判定线上页面不可用，已降级为未确认项。",
                        url,
                        "在联网环境或浏览器手工核验该 URL 可稳定返回 HTTP 200 并检查协议正文。",
                        skeptic_verified=True,
                        manual_check=f"在浏览器打开或执行 curl -I '{url}' 核验返回 HTTP 200。",
                    )
            elif "yingyongbao" in platforms:
                plain = extract_visible_text(body)
                head = plain[:120]
                should_audit_privacy = (is_privacy is True) or (
                    is_privacy is None
                    and any(w in head for w in ("隐私政策", "隐私协议", "隐私保护"))
                    and not any(w in head for w in ("用户协议", "服务协议", "使用条款"))
                )
                if should_audit_privacy:
                    if len(plain) < 200:
                        add_finding(
                            "UNI-URL",
                            "yingyongbao",
                            "应用宝隐私规范 - 隐私政策正文要素核验（疑似前端 SPA 动态渲染）",
                            "unconfirmed",
                            "watch",
                            f"隐私政策页静态抓取正文不足 200 字，无法自动核查正文 7 项（完整 9 项须人工补核）：{url}",
                            loc,
                            f"请求 {url} 返回 HTTP 200，但去 HTML 标签后正文仅 {len(plain)} 字，疑似前端 SPA 动态渲染或跳转页。",
                            url,
                            "用浏览器（或轨道 6 真机点击）人工核对《隐私政策》正文完整 9 项必查要素（含系统权限清单与设置页双清单入口）。",
                            skeptic_verified=True,
                            manual_check=f"在浏览器打开 {url} 对照 references/checklist-yingyongbao.md 逐项核对正文 9 要素。",
                        )
                    else:
                        missing_elems = audit_privacy_policy_text(plain)
                        if missing_elems:
                            add_finding(
                                "UNI-URL",
                                "yingyongbao",
                                "工信部337号文 / 应用宝隐私规范 - 《隐私政策》正文必备要素核查（自动核验 7 项 / 人工补核 9 项）",
                                "confirmed",
                                "likely",
                                f"隐私政策正文疑似缺少 {len(missing_elems)} 项应用宝必查要素：{', '.join(missing_elems)}",
                                loc,
                                f"抓取 {url} 可见正文（{len(plain)} 字）未检索到以下关键要素：{', '.join(missing_elems)}。应用宝高频在 URL 可打开时仍因正文缺权限清单/DCloud 声明/三方 SDK 目录/联系方式/生效日期/注销/未成年人条款驳回。",
                                f"{url} | 缺失: {', '.join(missing_elems)}",
                                "核实缺失项是否放在二级链接或图片中；若确有缺漏，按 references/checklist-yingyongbao.md 补齐《隐私政策》正文 9 要素（含设置页双清单）并更新生效日期。",
                                skeptic_verified=False,
                            )
                        undisclosed_perms = audit_privacy_policy_permissions(plain, declared_android_perm_names)
                        if undisclosed_perms:
                            add_finding(
                                "UNI-URL",
                                "yingyongbao",
                                "工信部164/337号文 / 应用宝隐私规范 - 已声明系统权限须在《隐私政策》逐项说明",
                                "confirmed",
                                "likely",
                                f"隐私政策正文未说明 manifest.json 已声明的 {len(undisclosed_perms)} 项 Android 权限：{', '.join(undisclosed_perms)}",
                                loc,
                                f"manifest.json 声明了 {len(undisclosed_perms)} 项敏感权限，但抓取 {url} 正文未检测到对应用途说明：{', '.join(undisclosed_perms)}。应用宝与工信部高频以「申请的 XX 权限未在隐私政策中说明」驳回。",
                                f"{url} | 未说明权限: {', '.join(undisclosed_perms)}",
                                "在《隐私政策》「系统权限及用途清单」逐项补写对应权限的业务场景与调用时机，或从 manifest.json 移除业务未使用的权限。",
                                skeptic_verified=False,
                            )
        else:
            add_finding(
                "UNI-URL",
                "both",
                "隐私/协议链接连通性与正文要素核验",
                "unconfirmed",
                "watch",
                f"尚未实测协议链接连通性与正文要素：{url}",
                loc,
                "本次运行未开启 --check-urls，未执行真实 HTTP 探测与隐私政策正文自动核验（自动 7 项 + 权限交叉比对 / 人工补核 9 项）。",
                url,
                "加 --check-urls 重跑脚本，或手工在浏览器确认返回 HTTP 200 且正文满足 references/checklist-yingyongbao.md 全部 9 要素。",
                skeptic_verified=True,
                manual_check=f"curl -I '{url}' 核验返回 200 并人工核对协议正文 9 要素（含系统权限清单与双清单）。",
            )

    # --- 5. 显式保留静态无法判定的 unconfirmed 项 ---
    if "yingyongbao" in platforms:
        add_finding(
            "UNI-UNCONF",
            "yingyongbao",
            "工信部164号文 / 应用宝机审 - 运行时同意隐私前零采集验证",
            "unconfirmed",
            "blocker",
            "静态扫描无法证明成品 APK 运行时在同意隐私前未偷采设备信息",
            "成品 .apk 运行态",
            "三方原生插件/SDK 可能通过原生代码在冷启动期偷偷读取设备标识，静态源码扫描无法替代动态抓栈。",
            None,
            "将成品 APK 上传 DCloud「uni隐私合规检测」或腾讯优测 UTest，或在 Root 测试机跑 camille（按未同意时间窗判定）复核。",
            skeptic_verified=True,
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
            "静态源码扫描无法验证成品 .ipa 真实框架清单、iPad Air 界面适配、审核测试账号连通性及中国区 ICP 备案填报状态。",
            None,
            "继续执行轨道 2（greenlight --ipa）、轨道 4（asc + 中国区规则）与轨道 6（Midscene + Pinky/mobile-mcp 双端 UI 巡检）。",
            skeptic_verified=True,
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
            "framework": framework_label,
            "build_mode": build_mode,
            "platforms": sorted(platforms),
            "check_urls": check_urls,
            "include_uni_modules": include_uni_modules,
            "source_files_scanned": len(source_files),
            "artifacts_scanned": {
                "source_dir": project_dir.name,
                "ipa": None,
                "apk": None,
                "official_privacy_report": None,
            },
        },
        "tracks": [
            {
                "track_id": "track1_uniapp_static",
                "tools": ["uniapp-static-audit.py"],
                "work_status": "已完成",
                "verify_status": "已验证",
                "note": f"扫描 {len(source_files)} 个源码/配置文件（build_mode={build_mode}, check_urls={check_urls}）",
            }
        ],
        "summary": {
            "verdict": verdict,
            "blocker_count": blockers,
            "likely_count": likelies,
            "watch_count": watches,
            "unconfirmed_count": unconfirmed,
            "suppressed_false_positives": 0,
        },
        "findings": findings,
        "suppressed_fp_log": [],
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
    parser.add_argument(
        "--build-mode",
        default="cloud",
        choices=["cloud", "offline", "native"],
        help="打包方式（默认 cloud；offline 时 manifest 原生打包项降级为 unconfirmed）",
    )
    parser.add_argument("--include-uni-modules", action="store_true", help="将 uni_modules 目录纳入业务源码扫描（排查自研 UTS 插件时开启）")
    parser.add_argument("--check-urls", action="store_true", help="对提取的隐私协议链接执行实时 HTTP 连通性探测")
    parser.add_argument("--out", help="输出 JSON 报告路径；不指定则输出到 stdout")
    args = parser.parse_args()

    project_dir = Path(args.project).expanduser().resolve()
    if not project_dir.is_dir():
        print(f"错误：项目目录不存在: {project_dir}", file=sys.stderr)
        return 2

    platforms = {"app_store", "yingyongbao"} if args.platforms == "both" else {args.platforms}
    report = audit_project(
        project_dir,
        platforms,
        check_urls=args.check_urls,
        build_mode=args.build_mode,
        include_uni_modules=args.include_uni_modules,
    )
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

    return 0


if __name__ == "__main__":
    sys.exit(main())
