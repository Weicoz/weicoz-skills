#!/usr/bin/env python3
"""《第七史诗》官方主源攻略核验与反二手摘要门禁模块（纯标准库，离线可测）。

核心职责：
1. 来源分级与黑名单硬拦截（PRIMARY_OFFICIAL / ACTIVE_COMMUNITY / BLOCKED_STALE / UNTRUSTED_SUMMARY）；
2. STOVE 官方公告正文拉取与 HTML/JSON/本地文本统一解析；
3. 三类高频游戏事实确定性提取器：
   - 卡池限定核验器（verify_banner_limited）
   - 周期活动 / 降临本 / 维护时间窗提取器（extract_schedule_windows）
   - 规则前提断言核验器（verify_premise_claims，对接对抗审查第 0 项并自动生成 live_screen_todo）
4. 结构化 JSON + Markdown 证据卡与门禁汇总（build_evidence_card / render_evidence_markdown）；
5. 标准 CLI 子命令注册契约（register_subparser / run_cli / main）。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import datetime as dt
from enum import Enum
import html
from html.parser import HTMLParser
import json
import os
import re
import sys
from typing import Any, Iterable, Sequence
import urllib.error
import urllib.parse
import urllib.request

SCHEMA_VERSION: str = "1.0"
DEFAULT_STOVE_LANG: str = "global"
DEFAULT_TIMEOUT_S: float = 15.0
DEFAULT_EXPIRING_SOON_HOURS: float = 48.0
DEFAULT_USER_AGENT: str = "Mozilla/5.0 (compatible; E7FactChecker/1.0)"

UTC_TZ = dt.timezone.utc
SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8))
KST_TZ = dt.timezone(dt.timedelta(hours=9))

# ---------------------------------------------------------------------------
# 1. 来源分级与黑名单硬拦截
# ---------------------------------------------------------------------------


class SourceTier(str, Enum):
    PRIMARY_OFFICIAL = "PRIMARY_OFFICIAL"
    ACTIVE_COMMUNITY = "ACTIVE_COMMUNITY"
    BLOCKED_STALE = "BLOCKED_STALE"
    UNTRUSTED_SUMMARY = "UNTRUSTED_SUMMARY"


# 一级官方主源规则：(域名后缀, 路径前缀或空字符串)
DEFAULT_OFFICIAL_SOURCE_RULES: tuple[tuple[str, str], ...] = (
    ("page.onstove.com", "/epicseven"),
    ("api-page.onstove.com", ""),
    ("epic7.onstove.com", ""),
    ("epic7.game.onstove.com", ""),
    ("stove.onstove.com", ""),
)

# 二级活跃权威社区规则：(域名后缀, 路径前缀或空字符串)
DEFAULT_ACTIVE_COMMUNITY_RULES: tuple[tuple[str, str], ...] = (
    ("forum.gamer.com.tw", ""),
    ("taptap.cn", ""),
    ("taptap.io", ""),
    ("fribbels.github.io", ""),
    ("ceciliabot.github.io", ""),
    ("e7calc.xyz", ""),
    ("reddit.com", "/r/epicseven"),
    ("bbs.nga.cn", ""),
    ("nga.178.com", ""),
)

# 禁用停更 / 内容农场黑名单域名
DEFAULT_BLOCKED_STALE_DOMAINS: tuple[str, ...] = (
    "epic7x.com",
)

# 显式二手/AI 摘要域名或来源类型标识
_UNTRUSTED_SUMMARY_DOMAINS: tuple[str, ...] = (
    "perplexity.ai",
    "chatgpt.com",
    "chat.openai.com",
    "gemini.google.com",
    "claude.ai",
    "kimi.moonshot.cn",
)
_SUMMARY_SOURCE_TYPES: frozenset[str] = frozenset(
    {
        "ai_summary",
        "search_summary",
        "secondhand",
        "summary",
        "untrusted_summary",
        "snippet",
    }
)


@dataclass(frozen=True)
class SourceClassification:
    url: str
    domain: str
    tier: SourceTier
    allowed: bool
    cannot_satisfy_primary_gate: bool
    rejected_reason: str | None = None
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "domain": self.domain,
            "tier": self.tier.value,
            "allowed": self.allowed,
            "cannot_satisfy_primary_gate": self.cannot_satisfy_primary_gate,
            "rejected_reason": self.rejected_reason,
            "label": self.label,
        }


def _normalize_domain(host: str) -> str:
    h = (host or "").strip().lower()
    if ":" in h:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def _domain_matches(host: str, target_domain: str) -> bool:
    h = _normalize_domain(host)
    t = _normalize_domain(target_domain)
    if not h or not t:
        return False
    return h == t or h.endswith("." + t)


def _extract_host_and_path(raw_url: str) -> tuple[str, str, str]:
    text = (raw_url or "").strip()
    if not text:
        return "", "", ""
    # 明确的非 HTTP 摘要伪协议
    lowered = text.lower()
    if lowered.startswith(("summary://", "ai://", "snippet://", "secondhand://")):
        return "", "", text
    candidate = text
    if "://" not in candidate:
        # 仅当形似 domain/path（不含空白且含点号）时补全 https://
        if " " not in candidate and "." in candidate.split("/", 1)[0]:
            candidate = "https://" + candidate
        else:
            return "", "", text
    parsed = urllib.parse.urlparse(candidate)
    host = _normalize_domain(parsed.hostname or "")
    path = (parsed.path or "").lower()
    return host, path, candidate


def _path_matches_prefix(path: str, prefix: str) -> bool:
    """路径前缀边界匹配：防止 /r/epicseven 误匹配 /r/epicseven_fake。"""
    if not prefix:
        return True
    p = (path or "").lower()
    pref = prefix.lower().rstrip("/")
    if not pref:
        return True
    return p == pref or p.startswith(pref + "/")


def _parse_extra_rules(entries: Iterable[str] | None) -> list[tuple[str, str]]:
    rules: list[tuple[str, str]] = []
    if not entries:
        return rules
    for raw in entries:
        item = (raw or "").strip()
        if not item:
            continue
        host, path, _ = _extract_host_and_path(item)
        if host:
            rules.append((host, path.rstrip("/")))
    return rules


def classify_source(
    url_or_source: str,
    *,
    is_summary: bool = False,
    source_type: str = "",
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
) -> SourceClassification:
    """对输入来源进行确定性分级与黑名单硬拦截。"""
    raw = (url_or_source or "").strip()
    st_norm = (source_type or "").strip().lower()
    host, path, normalized_url = _extract_host_and_path(raw)

    # 1. 黑名单最高优先级硬拦截（即使同时被标记为摘要或社区，也先按黑名单拦截）
    blacklist_domains = list(DEFAULT_BLOCKED_STALE_DOMAINS)
    for item in extra_blacklist or ():
        dom, _, _ = _extract_host_and_path(item)
        if dom:
            blacklist_domains.append(dom)
        elif (item or "").strip():
            blacklist_domains.append(_normalize_domain(item))

    if host and any(_domain_matches(host, bad) for bad in blacklist_domains):
        return SourceClassification(
            url=normalized_url or raw,
            domain=host,
            tier=SourceTier.BLOCKED_STALE,
            allowed=False,
            cannot_satisfy_primary_gate=True,
            rejected_reason="stale_blacklisted_source",
            label="禁用停更/黑名单站点",
        )

    # 2. 明确标记二手/AI 摘要，或缺少有效 URL / 命中已知 AI 摘要域
    if is_summary or st_norm in _SUMMARY_SOURCE_TYPES or not host:
        return SourceClassification(
            url=normalized_url or raw,
            domain=host,
            tier=SourceTier.UNTRUSTED_SUMMARY,
            allowed=True,
            cannot_satisfy_primary_gate=True,
            rejected_reason="untrusted_secondhand_summary",
            label="二手摘要/未附原链转述",
        )

    if any(_domain_matches(host, d) for d in _UNTRUSTED_SUMMARY_DOMAINS):
        return SourceClassification(
            url=normalized_url,
            domain=host,
            tier=SourceTier.UNTRUSTED_SUMMARY,
            allowed=True,
            cannot_satisfy_primary_gate=True,
            rejected_reason="untrusted_secondhand_summary",
            label="AI 摘要域",
        )

    # 3. 一级官方主源
    official_rules = list(DEFAULT_OFFICIAL_SOURCE_RULES) + _parse_extra_rules(extra_official)
    for dom, path_prefix in official_rules:
        if _domain_matches(host, dom) and _path_matches_prefix(path, path_prefix):
            return SourceClassification(
                url=normalized_url,
                domain=host,
                tier=SourceTier.PRIMARY_OFFICIAL,
                allowed=True,
                cannot_satisfy_primary_gate=False,
                rejected_reason=None,
                label="一级官方主源",
            )

    # 4. 二级活跃权威社区
    community_rules = list(DEFAULT_ACTIVE_COMMUNITY_RULES) + _parse_extra_rules(extra_community)
    for dom, path_prefix in community_rules:
        if _domain_matches(host, dom) and _path_matches_prefix(path, path_prefix):
            return SourceClassification(
                url=normalized_url,
                domain=host,
                tier=SourceTier.ACTIVE_COMMUNITY,
                allowed=True,
                cannot_satisfy_primary_gate=True,
                rejected_reason=None,
                label="二级活跃权威社区",
            )

    # 5. 其他未列入可信表的来源一律降级为 UNTRUSTED_SUMMARY（不得满足一级官方门禁）
    return SourceClassification(
        url=normalized_url,
        domain=host,
        tier=SourceTier.UNTRUSTED_SUMMARY,
        allowed=True,
        cannot_satisfy_primary_gate=True,
        rejected_reason="unclassified_untrusted_source",
        label="未认证第三方来源",
    )


# ---------------------------------------------------------------------------
# 2. STOVE 官方公告正文拉取与解析
# ---------------------------------------------------------------------------

_STOVE_URL_RE = re.compile(
    r"https?://page\.onstove\.com/epicseven/(?P<lang>[a-zA-Z0-9_-]+)/(?:board/list/[^/]+/)?view/(?P<id>\d+)",
    re.IGNORECASE,
)
_PURE_ID_RE = re.compile(r"^\d{5,12}$")


@dataclass
class NoticeDocument:
    source_id: str
    title: str
    published_at: str
    url: str
    paragraphs: list[str]
    classification: SourceClassification
    fetch_method: str = "inline_text"
    lang: str = ""
    error: str | None = None

    @property
    def raw_text(self) -> str:
        return "\n".join(self.paragraphs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "published_at": self.published_at,
            "url": self.url,
            "tier": self.classification.tier.value,
            "domain": self.classification.domain,
            "allowed": self.classification.allowed,
            "cannot_satisfy_primary_gate": self.classification.cannot_satisfy_primary_gate,
            "rejected_reason": self.classification.rejected_reason,
            "fetch_method": self.fetch_method,
            "lang": self.lang,
            "paragraph_count": len(self.paragraphs),
            "error": self.error,
        }


def build_stove_canonical_url(article_id: str | int, lang: str = DEFAULT_STOVE_LANG) -> str:
    aid = str(article_id).strip()
    lg = (lang or DEFAULT_STOVE_LANG).strip().lower()
    return f"https://page.onstove.com/epicseven/{lg}/view/{aid}"


def extract_stove_article_info(url_or_id: str, default_lang: str = DEFAULT_STOVE_LANG) -> tuple[str, str, str]:
    """返回 (article_id, lang, canonical_url)。非 STOVE URL 时 article_id 为空。"""
    raw = (url_or_id or "").strip()
    if _PURE_ID_RE.match(raw):
        lg = (default_lang or DEFAULT_STOVE_LANG).strip().lower()
        return raw, lg, build_stove_canonical_url(raw, lg)
    m = _STOVE_URL_RE.search(raw)
    if m:
        aid = m.group("id")
        lg = m.group("lang").lower()
        return aid, lg, build_stove_canonical_url(aid, lg)
    return "", (default_lang or DEFAULT_STOVE_LANG).strip().lower(), raw


def _normalize_whitespace(text: str) -> str:
    cleaned = html.unescape(text or "").replace("\u00a0", " ").replace("\u200b", "")
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    return cleaned.strip()


def _format_timestamp_iso(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e11:
            ts /= 1000.0
        if ts > 1e8:
            return dt.datetime.fromtimestamp(ts, tz=UTC_TZ).isoformat()
        return ""
    text = str(val).strip()
    if not text:
        return ""
    if text.isdigit():
        return _format_timestamp_iso(int(text))
    # ISO 8601
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = dt.datetime.fromisoformat(iso_candidate)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC_TZ)
        return parsed.astimezone(UTC_TZ).isoformat()
    except ValueError:
        pass
    # Common STOVE visible date formats: 2025.06.05 03:00 / 2025-06-05 03:00:00 / 2025/06/05
    m = re.search(
        r"(?P<y>\d{4})[./-](?P<m>\d{1,2})[./-](?P<d>\d{1,2})"
        r"(?:[ T]+(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?)?"
        r"(?:\s*\(?(?P<tz>UTC|GMT|KST|CST|UTC[+-]\d{1,2}(?::\d{2})?|北京时间|台湾时间)\)?)?",
        text,
        re.IGNORECASE,
    )
    if m:
        tz = _parse_tz_token(m.group("tz") or "UTC")
        parsed = dt.datetime(
            int(m.group("y")),
            int(m.group("m")),
            int(m.group("d")),
            int(m.group("H") or 0),
            int(m.group("M") or 0),
            int(m.group("S") or 0),
            tzinfo=tz,
        )
        return parsed.astimezone(UTC_TZ).isoformat()
    return text


class _StoveHTMLParser(HTMLParser):
    """基于标准库 HTMLParser 的公告正文与元数据提取器。"""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
    _BLOCK_TAGS = frozenset(
        {
            "p",
            "div",
            "section",
            "article",
            "li",
            "tr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "blockquote",
            "dd",
            "dt",
            "hr",
            "header",
            "footer",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta_title: str = ""
        self.meta_published: str = ""
        self.canonical_url: str = ""
        self.page_title: str = ""
        self.h1_title: str = ""
        self.time_datetime: str = ""
        self.ld_json_blocks: list[str] = []
        self.next_data_blocks: list[str] = []

        self._skip_depth: int = 0
        self._in_title: bool = False
        self._in_h1: bool = False
        self._in_ld_json: bool = False
        self._in_next_data: bool = False
        self._title_buf: list[str] = []
        self._h1_buf: list[str] = []
        self._script_buf: list[str] = []

        self._cur_para: list[str] = []
        self.paragraphs: list[str] = []

    def _flush_paragraph(self) -> None:
        if not self._cur_para:
            return
        joined = _normalize_whitespace("".join(self._cur_para))
        self._cur_para.clear()
        if joined:
            self.paragraphs.append(joined)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "").strip()
            if content:
                if prop in ("og:title", "twitter:title") and not self.meta_title:
                    self.meta_title = content
                elif prop in ("article:published_time", "og:published_time", "pubdate", "publish_date") and not self.meta_published:
                    self.meta_published = content
                elif prop == "og:url" and not self.canonical_url:
                    self.canonical_url = content
            return

        if t == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "").strip()
            if "canonical" in rel and href:
                self.canonical_url = href
            return

        if t == "time":
            dt_val = attr_map.get("datetime", "").strip()
            if dt_val and not self.time_datetime:
                self.time_datetime = dt_val

        if t == "script":
            script_type = attr_map.get("type", "").lower()
            script_id = attr_map.get("id", "")
            if "ld+json" in script_type:
                self._in_ld_json = True
                self._script_buf.clear()
            elif script_id == "__NEXT_DATA__":
                self._in_next_data = True
                self._script_buf.clear()
            self._skip_depth += 1
            return

        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return

        if self._skip_depth > 0:
            return

        if t == "title":
            self._in_title = True
            self._title_buf.clear()
            return

        if t == "h1":
            self._flush_paragraph()
            self._in_h1 = True
            self._h1_buf.clear()
            return

        if t == "br":
            self._flush_paragraph()
            return

        if t in self._BLOCK_TAGS:
            self._flush_paragraph()
            return

        if t in ("td", "th") and self._cur_para:
            self._cur_para.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script":
            if self._in_ld_json:
                self.ld_json_blocks.append("".join(self._script_buf).strip())
                self._in_ld_json = False
                self._script_buf.clear()
            elif self._in_next_data:
                self.next_data_blocks.append("".join(self._script_buf).strip())
                self._in_next_data = False
                self._script_buf.clear()
            self._skip_depth = max(0, self._skip_depth - 1)
            return

        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return

        if self._skip_depth > 0:
            return

        if t == "title":
            self._in_title = False
            if not self.page_title:
                self.page_title = _normalize_whitespace("".join(self._title_buf))
            return

        if t == "h1":
            self._in_h1 = False
            h1_text = _normalize_whitespace("".join(self._h1_buf))
            if h1_text and not self.h1_title:
                self.h1_title = h1_text
            if h1_text:
                self.paragraphs.append(h1_text)
            return

        if t in self._BLOCK_TAGS:
            self._flush_paragraph()

    def handle_data(self, data: str) -> None:
        if self._in_ld_json or self._in_next_data:
            self._script_buf.append(data)
            return
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_buf.append(data)
            return
        if self._in_h1:
            self._h1_buf.append(data)
            return
        if data:
            self._cur_para.append(data)

    def close(self) -> None:
        super().close()
        self._flush_paragraph()


def _clean_title(raw_title: str) -> str:
    t = _normalize_whitespace(raw_title)
    t = re.sub(r"\s*[-|–]\s*(?:STOVE|Epic Seven|第七史诗)\s*$", "", t, flags=re.IGNORECASE)
    return t.strip()


def _extract_paragraphs_from_html_fragment(fragment: str) -> list[str]:
    if not fragment:
        return []
    if "<" not in fragment or ">" not in fragment:
        return [
            _normalize_whitespace(line)
            for line in fragment.splitlines()
            if _normalize_whitespace(line)
        ]
    parser = _StoveHTMLParser()
    parser.feed(fragment)
    parser.close()
    return parser.paragraphs


def _extract_ld_json_meta(blocks: Sequence[str]) -> tuple[str, str, str]:
    """从 JSON-LD 提取 (title, published_at, url)。"""
    title, pub, url = "", "", ""
    for blk in blocks:
        if not blk:
            continue
        try:
            obj = json.loads(blk)
        except json.JSONDecodeError:
            continue
        items = obj if isinstance(obj, list) else [obj]
        for item in items:
            if not isinstance(item, dict):
                continue
            if not title:
                title = str(item.get("headline") or item.get("name") or "").strip()
            if not pub:
                pub = str(item.get("datePublished") or item.get("dateCreated") or "").strip()
            if not url:
                u = item.get("url")
                if isinstance(u, str):
                    url = u.strip()
    return title, pub, url


def parse_stove_html(
    html_text: str,
    *,
    url: str = "",
    article_id: str = "",
    lang: str = DEFAULT_STOVE_LANG,
    is_summary: bool = False,
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
    fetch_method: str = "html",
) -> NoticeDocument:
    """解析 STOVE 或社区 HTML 页面为统一 NoticeDocument。"""
    parser = _StoveHTMLParser()
    parser.feed(html_text or "")
    parser.close()

    ld_title, ld_pub, ld_url = _extract_ld_json_meta(parser.ld_json_blocks)

    resolved_url = (url or "").strip() or parser.canonical_url or ld_url
    aid, resolved_lang, canonical = extract_stove_article_info(resolved_url or article_id, default_lang=lang)
    if canonical and (not resolved_url or aid):
        resolved_url = canonical

    title = _clean_title(parser.h1_title or parser.meta_title or ld_title or parser.page_title)
    published_raw = parser.meta_published or parser.time_datetime or ld_pub
    paragraphs = list(parser.paragraphs)

    # SPA 回退：若 HTML 正文为空且存在 __NEXT_DATA__，尝试从中提取标题与正文
    if not paragraphs and parser.next_data_blocks:
        for blk in parser.next_data_blocks:
            try:
                nd = json.loads(blk)
            except json.JSONDecodeError:
                continue
            nested = _find_article_dict_in_json(nd)
            if nested:
                if not title:
                    title = _clean_title(str(nested.get("title") or ""))
                if not published_raw:
                    published_raw = str(
                        nested.get("create_datetime")
                        or nested.get("published_at")
                        or nested.get("created_at")
                        or ""
                    )
                content = nested.get("content") or nested.get("body") or ""
                if isinstance(content, str) and content.strip():
                    paragraphs = _extract_paragraphs_from_html_fragment(content)
                    break

    # 若页面头几段含日期但元数据未提供发布时间，尝试从首 3 段提取
    if not published_raw and paragraphs:
        for p in paragraphs[:3]:
            m = re.search(
                r"\b\d{4}[./-]\d{1,2}[./-]\d{1,2}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?(?:\s*(?:UTC|KST|GMT))?",
                p,
                re.IGNORECASE,
            )
            if m:
                published_raw = m.group(0)
                break

    published_at = _format_timestamp_iso(published_raw)
    classification = classify_source(
        resolved_url,
        is_summary=is_summary,
        extra_blacklist=extra_blacklist,
        extra_official=extra_official,
        extra_community=extra_community,
    )
    source_id = f"stove:{aid}" if aid else (classification.domain or "inline")
    return NoticeDocument(
        source_id=source_id,
        title=title,
        published_at=published_at,
        url=resolved_url,
        paragraphs=paragraphs,
        classification=classification,
        fetch_method=fetch_method,
        lang=resolved_lang if aid else "",
    )


def _find_article_dict_in_json(obj: Any, depth: int = 0) -> dict[str, Any] | None:
    if depth > 6:
        return None
    if isinstance(obj, dict):
        keys = set(obj.keys())
        if ("title" in keys) and bool(keys & {"content", "body", "html", "paragraphs", "text"}):
            return obj
        for k in ("value", "data", "article", "props", "pageProps", "notice"):
            if k in obj:
                found = _find_article_dict_in_json(obj[k], depth + 1)
                if found:
                    return found
        for v in obj.values():
            if isinstance(v, (dict, list)):
                found = _find_article_dict_in_json(v, depth + 1)
                if found:
                    return found
    elif isinstance(obj, list):
        for item in obj[:10]:
            found = _find_article_dict_in_json(item, depth + 1)
            if found:
                return found
    return None


def parse_stove_json(
    payload: str | dict[str, Any],
    *,
    url: str = "",
    article_id: str = "",
    lang: str = DEFAULT_STOVE_LANG,
    is_summary: bool = False,
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
    fetch_method: str = "stove_api",
) -> NoticeDocument:
    """解析 STOVE 公开 JSON 接口或离线 JSON 公告为统一 NoticeDocument。"""
    data = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(data, dict):
        raise ValueError("STOVE JSON payload must be a JSON object")

    article = _find_article_dict_in_json(data) or data
    aid_val = str(article.get("article_id") or article.get("id") or article_id or "").strip()
    lg = str(article.get("lang") or article.get("language") or lang or DEFAULT_STOVE_LANG).strip().lower()
    raw_url = str(url or article.get("url") or article.get("canonical_url") or "").strip()
    parsed_aid, parsed_lang, canonical = extract_stove_article_info(raw_url or aid_val, default_lang=lg)
    final_aid = parsed_aid or aid_val
    final_url = canonical if (parsed_aid or (not raw_url and final_aid)) else raw_url

    title = _clean_title(str(article.get("title") or article.get("subject") or ""))
    pub_raw = (
        article.get("published_at")
        or article.get("create_datetime")
        or article.get("created_at")
        or article.get("reg_datetime")
        or article.get("date")
        or ""
    )
    published_at = _format_timestamp_iso(pub_raw)

    paragraphs: list[str] = []
    if isinstance(article.get("paragraphs"), list):
        paragraphs = [_normalize_whitespace(str(p)) for p in article["paragraphs"] if _normalize_whitespace(str(p))]
    else:
        body = (
            article.get("content")
            or article.get("body")
            or article.get("html")
            or article.get("text")
            or ""
        )
        if isinstance(body, str) and body.strip():
            paragraphs = _extract_paragraphs_from_html_fragment(body)

    classification = classify_source(
        final_url,
        is_summary=is_summary or bool(article.get("is_summary")),
        source_type=str(article.get("source_type") or ""),
        extra_blacklist=extra_blacklist,
        extra_official=extra_official,
        extra_community=extra_community,
    )
    source_id = f"stove:{final_aid}" if final_aid else (classification.domain or "json")
    return NoticeDocument(
        source_id=source_id,
        title=title,
        published_at=published_at,
        url=final_url,
        paragraphs=paragraphs,
        classification=classification,
        fetch_method=fetch_method,
        lang=parsed_lang if final_aid else "",
    )


def document_from_text(
    text: str,
    *,
    title: str = "",
    url: str = "",
    published_at: str = "",
    is_summary: bool = False,
    source_type: str = "",
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
    fetch_method: str = "inline_text",
) -> NoticeDocument:
    """将纯文本（或二级摘要文本）封装为统一 NoticeDocument。"""
    paragraphs = [_normalize_whitespace(line) for line in (text or "").splitlines() if _normalize_whitespace(line)]
    aid, lg, canonical = extract_stove_article_info(url)
    final_url = canonical if aid else (url or "").strip()
    classification = classify_source(
        final_url,
        is_summary=is_summary,
        source_type=source_type,
        extra_blacklist=extra_blacklist,
        extra_official=extra_official,
        extra_community=extra_community,
    )
    source_id = f"stove:{aid}" if aid else (classification.domain or "text")
    return NoticeDocument(
        source_id=source_id,
        title=_clean_title(title),
        published_at=_format_timestamp_iso(published_at),
        url=final_url,
        paragraphs=paragraphs,
        classification=classification,
        fetch_method=fetch_method,
        lang=lg if aid else "",
    )


def load_local_document(
    file_path: str,
    *,
    url: str = "",
    stove_id: str = "",
    lang: str = DEFAULT_STOVE_LANG,
    is_summary: bool = False,
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
) -> NoticeDocument:
    """从本地离线 HTML / JSON / TXT 文件加载并执行与在线完全一致的解析。"""
    with open(file_path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    stripped = raw.lstrip()
    ext = os.path.splitext(file_path)[1].lower()
    effective_url = url or (build_stove_canonical_url(stove_id, lang) if stove_id else "")

    if ext == ".json" or stripped.startswith("{"):
        try:
            return parse_stove_json(
                raw,
                url=effective_url,
                article_id=stove_id,
                lang=lang,
                is_summary=is_summary,
                extra_blacklist=extra_blacklist,
                extra_official=extra_official,
                extra_community=extra_community,
                fetch_method="local_json",
            )
        except json.JSONDecodeError:
            pass

    if ext in (".html", ".htm") or re.search(r"<(?:html|body|p|div|article|meta)\b", stripped[:1024], re.IGNORECASE):
        return parse_stove_html(
            raw,
            url=effective_url,
            article_id=stove_id,
            lang=lang,
            is_summary=is_summary,
            extra_blacklist=extra_blacklist,
            extra_official=extra_official,
            extra_community=extra_community,
            fetch_method="local_html",
        )

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    inferred_title = lines[0] if lines else os.path.basename(file_path)
    return document_from_text(
        raw,
        title=inferred_title,
        url=effective_url,
        is_summary=is_summary,
        extra_blacklist=extra_blacklist,
        extra_official=extra_official,
        extra_community=extra_community,
        fetch_method="local_text",
    )


def _build_url_opener(proxy: str = "") -> urllib.request.OpenerDirector:
    effective_proxy = (proxy or os.environ.get("E7_HTTP_PROXY") or "").strip()
    if effective_proxy:
        handler = urllib.request.ProxyHandler({"http": effective_proxy, "https": effective_proxy})
        return urllib.request.build_opener(handler)
    return urllib.request.build_opener()


def _http_get_text(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    proxy: str = "",
    opener: urllib.request.OpenerDirector | None = None,
    accept: str = "text/html,application/json;q=0.9,*/*;q=0.8",
) -> tuple[str, str]:
    """返回 (body_text, content_type)。"""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        },
        method="GET",
    )
    active_opener = opener or _build_url_opener(proxy=proxy)
    with active_opener.open(req, timeout=timeout) as resp:
        charset = "utf-8"
        ctype = ""
        headers = getattr(resp, "headers", None)
        if headers is not None:
            ctype = str(headers.get("Content-Type") or "")
            if hasattr(headers, "get_content_charset"):
                charset = headers.get_content_charset() or "utf-8"
        raw_bytes = resp.read()
        return raw_bytes.decode(charset, errors="replace"), ctype


def fetch_stove_notice(
    url_or_id: str | int,
    *,
    lang: str = DEFAULT_STOVE_LANG,
    timeout: float = DEFAULT_TIMEOUT_S,
    proxy: str = "",
    opener: urllib.request.OpenerDirector | None = None,
    fallback_html: bool = True,
    extra_blacklist: Iterable[str] | None = None,
    extra_official: Iterable[str] | None = None,
    extra_community: Iterable[str] | None = None,
) -> NoticeDocument:
    """拉取并解析 STOVE 官方公告或指定来源页面。

    优先尝试 STOVE 公开 JSON 接口，失败或正文为空时自动回退至 HTML 页面解析；
    若命中禁用黑名单站点（如 epic7x.com），直接拦截返回，不发起任何网络请求。
    """
    raw_input = str(url_or_id).strip()
    aid, resolved_lang, canonical_url = extract_stove_article_info(raw_input, default_lang=lang)
    target_url = canonical_url or raw_input

    pre_cls = classify_source(
        target_url,
        extra_blacklist=extra_blacklist,
        extra_official=extra_official,
        extra_community=extra_community,
    )
    if pre_cls.tier == SourceTier.BLOCKED_STALE:
        return NoticeDocument(
            source_id=pre_cls.domain or "blocked",
            title="",
            published_at="",
            url=pre_cls.url,
            paragraphs=[],
            classification=pre_cls,
            fetch_method="blocked",
            error=f"Source rejected before fetch: {pre_cls.rejected_reason}",
        )

    errors: list[str] = []

    # 1. 若为 STOVE 公告，优先尝试公开 JSON 接口
    if aid:
        api_endpoints = (
            f"https://api-page.onstove.com/api/v1/article/{aid}",
            f"https://api.onstove.com/cwms/v3.0/article/{aid}",
        )
        for api_url in api_endpoints:
            try:
                body, _ = _http_get_text(
                    api_url,
                    timeout=timeout,
                    proxy=proxy,
                    opener=opener,
                    accept="application/json,text/plain;q=0.8,*/*;q=0.5",
                )
                doc = parse_stove_json(
                    body,
                    url=target_url,
                    article_id=aid,
                    lang=resolved_lang,
                    extra_blacklist=extra_blacklist,
                    extra_official=extra_official,
                    extra_community=extra_community,
                    fetch_method="stove_api",
                )
                if doc.title or doc.paragraphs:
                    return doc
                errors.append(f"API returned empty content: {api_url}")
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
                errors.append(f"API fetch failed ({api_url}): {exc}")

        if not fallback_html:
            return NoticeDocument(
                source_id=f"stove:{aid}",
                title="",
                published_at="",
                url=target_url,
                paragraphs=[],
                classification=pre_cls,
                fetch_method="error",
                lang=resolved_lang,
                error="; ".join(errors) or "STOVE API fetch failed",
            )

    # 2. HTML（或通用 JSON）页面拉取与解析
    try:
        body, ctype = _http_get_text(
            target_url,
            timeout=timeout,
            proxy=proxy,
            opener=opener,
        )
        if "json" in ctype.lower() or body.lstrip().startswith("{"):
            try:
                return parse_stove_json(
                    body,
                    url=target_url,
                    article_id=aid,
                    lang=resolved_lang,
                    extra_blacklist=extra_blacklist,
                    extra_official=extra_official,
                    extra_community=extra_community,
                    fetch_method="http_json",
                )
            except (json.JSONDecodeError, ValueError):
                pass
        return parse_stove_html(
            body,
            url=target_url,
            article_id=aid,
            lang=resolved_lang,
            extra_blacklist=extra_blacklist,
            extra_official=extra_official,
            extra_community=extra_community,
            fetch_method="http_html",
        )
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        errors.append(f"HTML fetch failed ({target_url}): {exc}")
        return NoticeDocument(
            source_id=f"stove:{aid}" if aid else (pre_cls.domain or "fetch_error"),
            title="",
            published_at="",
            url=target_url,
            paragraphs=[],
            classification=pre_cls,
            fetch_method="error",
            lang=resolved_lang if aid else "",
            error="; ".join(errors),
        )


# ---------------------------------------------------------------------------
# 3. 三类高频游戏事实确定性提取器
# ---------------------------------------------------------------------------

def _split_sentences(paragraphs: Sequence[str]) -> list[str]:
    sentences: list[str] = []
    for para in paragraphs:
        if not para:
            continue
        parts = re.split(r"(?<=[。！？!?\n])|(?<=\.)\s+", para)
        for part in parts:
            s = part.strip()
            if s:
                sentences.append(s)
    return sentences


def _trim_quote(text: str, max_len: int = 220) -> str:
    s = _normalize_whitespace(text)
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


# ---- 3.1 卡池限定核验器 ----

_LIMITED_TITLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!non-)(?<!non\s)\blimited\s+drop\s+rate\s+up\b", re.IGNORECASE),
    re.compile(r"(?<!non-)(?<!non\s)\blimited\s+(?:hero\s+)?summon\b", re.IGNORECASE),
    re.compile(r"(?<!非)限定(?:召唤|角色|英雄)?概率\s*UP", re.IGNORECASE),
    re.compile(r"(?<!非)(?:期间|期間)?限定(?:召唤|召喚|英雄|角色)", re.IGNORECASE),
)

_LIMITED_BODY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"only\s+(?:be\s+)?available\s+during\s+(?:the\s+|this\s+)?(?:limited\s+)?drop\s+rate\s+up",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:will|can)\s+not\s+be\s+(?:added|included)\s+(?:to|in)\s+(?:the\s+)?covenant\s+summon",
        re.IGNORECASE,
    ),
    re.compile(
        r"cannot\s+be\s+(?:acquired|obtained|summoned)\s+from\s+(?:the\s+)?covenant\s+summon",
        re.IGNORECASE,
    ),
    re.compile(
        r"is\s+a\s+limited\s+(?:5-?star\s+|5★\s*)?(?:hero|artifact)",
        re.IGNORECASE,
    ),
    re.compile(r"(?:不会|不會|不|无法|無法)(?:加入|追加至|进入|進入)(?:常驻)?(?:圣约|聖約)(?:召唤|召喚|卡池)"),
    re.compile(r"仅(?:在|限)(?:本次|该|該)?(?:限定)?(?:召唤|召喚|概率\s*UP).*?(?:获得|获取|獲得|獲取)", re.IGNORECASE),
    re.compile(r"限定(?:英雄|角色).*?(?:不会|不會|不)(?:进入|加入|追加).*?(?:常驻|圣约|聖約)"),
)

_COVENANT_BODY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<!not\s)(?<!never\s)\b(?:will|can)\s+be\s+(?:added|included)\s+(?:to|in)\s+(?:the\s+)?covenant\s+summon\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!not\s)\bavailable\s+in\s+(?:the\s+)?covenant\s+summon\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?<!不)(?<!不会)(?<!不會)(?<!未)(?:将|將|可|会|會)?(?:加入|追加至|进入|進入)(?:常驻)?(?:圣约|聖約)(?:召唤|召喚|卡池)"),
    re.compile(r"(?<!不)(?<!不会)(?<!不會)(?<!非)(?:将|將|会|會)?(?:加入|进入|進入)常驻(?:卡池|池|召唤)"),
)


_BANNER_HERO_ALIASES: dict[str, tuple[str, ...]] = {
    "afternoon soak flan": ("午后浸泡芙兰", "水芙兰"),
    "fenris": ("芬里斯",),
    "sea phantom politis": ("海幽灵波利蒂丝", "暗波利蒂丝"),
    "amid": ("雅蜜德", "阿米德"),
}


def _expand_hero_name_candidates(hero_name: str, extra_aliases: Sequence[str] = ()) -> list[str]:
    """展开英雄名及中英文别名集合，用于校验公告是否确实提及该英雄。"""
    raw_terms: list[str] = []
    for piece in re.split(r"[/|、,，]+", str(hero_name or "")):
        p = piece.strip()
        if p:
            raw_terms.append(p)
    for a in extra_aliases or ():
        s = str(a or "").strip()
        if s:
            raw_terms.append(s)
    if not raw_terms:
        return []

    alias_pairs: list[tuple[str, str]] = []
    for en_name, zh_list in _BANNER_HERO_ALIASES.items():
        for zh in zh_list:
            alias_pairs.append((en_name, zh))
    try:
        import regear_report as _rr  # type: ignore

        builtin_map = getattr(_rr, "_BUILTIN_HERO_ZH", None)
        if isinstance(builtin_map, dict):
            for en_name, zh in builtin_map.items():
                if en_name and zh:
                    alias_pairs.append((str(en_name), str(zh)))
    except Exception:
        pass

    norm_terms = {re.sub(r"\s+", " ", t).strip().lower() for t in raw_terms}
    expanded: list[str] = list(raw_terms)
    seen_norm = set(norm_terms)

    for en_name, zh in alias_pairs:
        en_norm = re.sub(r"\s+", " ", en_name).strip().lower()
        zh_norm = re.sub(r"\s+", " ", zh).strip().lower()
        if en_norm in seen_norm and zh_norm not in seen_norm:
            expanded.append(zh)
            seen_norm.add(zh_norm)
        elif zh_norm in seen_norm and en_norm not in seen_norm:
            expanded.append(en_name)
            seen_norm.add(en_norm)
    return expanded


def _match_hero_in_doc(doc: NoticeDocument, candidates: Sequence[str]) -> list[str]:
    """返回文档标题或正文中命中的英雄名/别名列表。"""
    if not candidates:
        return []
    haystack = re.sub(r"\s+", " ", " ".join([doc.title or "", *doc.paragraphs])).lower()
    haystack_nospace = re.sub(r"\s+", "", haystack)
    matched: list[str] = []
    for term in candidates:
        t_clean = re.sub(r"\s+", " ", term).strip().lower()
        if not t_clean:
            continue
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in t_clean)
        if has_cjk:
            if re.sub(r"\s+", "", t_clean) in haystack_nospace:
                matched.append(term)
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(t_clean)}(?![a-z0-9])", haystack):
                matched.append(term)
    return matched


def verify_banner_limited(
    documents: NoticeDocument | Sequence[NoticeDocument],
    *,
    hero_name: str = "",
    hero_aliases: Sequence[str] = (),
) -> dict[str, Any]:
    """严格核验卡池是否真限定：仅依据一级官方主源原文证据判定。

    返回值 verdict 仅可能为：
      - "LIMITED"
      - "COVENANT_NON_LIMITED"
      - "UNCONFIRMED"（缺官方主源、仅二手摘要、英雄未在公告提及、正反证据矛盾或无明确原文条款）
    """
    docs = [documents] if isinstance(documents, NoticeDocument) else list(documents)

    rejected_sources: list[dict[str, Any]] = []
    ignored_non_official: list[str] = []
    official_docs: list[NoticeDocument] = []

    for doc in docs:
        if doc.classification.tier == SourceTier.BLOCKED_STALE:
            rejected_sources.append(doc.classification.to_dict())
            continue
        if doc.classification.tier != SourceTier.PRIMARY_OFFICIAL:
            ignored_non_official.append(doc.url or doc.source_id)
            continue
        if not doc.error:
            official_docs.append(doc)

    if not official_docs:
        return {
            "verdict": "UNCONFIRMED",
            "hero_name": hero_name,
            "hero_matched": False if hero_name.strip() else None,
            "hero_matched_terms": [],
            "title_has_limited": False,
            "limited_quotes": [],
            "covenant_quotes": [],
            "conflict": False,
            "reason": "missing_primary_official_source",
            "official_sources_checked": [],
            "ignored_non_official_sources": ignored_non_official,
            "rejected_sources": rejected_sources,
        }

    hero_candidates = _expand_hero_name_candidates(hero_name, hero_aliases)
    hero_matched: bool | None = None
    hero_matched_terms: list[str] = []
    docs_to_check = official_docs
    if hero_candidates:
        matched_docs: list[NoticeDocument] = []
        seen_terms: set[str] = set()
        for doc in official_docs:
            hits = _match_hero_in_doc(doc, hero_candidates)
            if hits:
                matched_docs.append(doc)
                for h in hits:
                    if h not in seen_terms:
                        seen_terms.add(h)
                        hero_matched_terms.append(h)
        hero_matched = len(matched_docs) > 0
        if not hero_matched:
            return {
                "verdict": "UNCONFIRMED",
                "hero_name": hero_name,
                "hero_matched": False,
                "hero_matched_terms": [],
                "title_has_limited": False,
                "limited_quotes": [],
                "covenant_quotes": [],
                "conflict": False,
                "reason": "hero_name_not_mentioned_in_official_notice",
                "official_sources_checked": [d.url or d.source_id for d in official_docs],
                "ignored_non_official_sources": ignored_non_official,
                "rejected_sources": rejected_sources,
            }
        docs_to_check = matched_docs

    title_has_limited = False
    limited_quotes: list[dict[str, Any]] = []
    covenant_quotes: list[dict[str, Any]] = []

    for doc in docs_to_check:
        if doc.title and any(pat.search(doc.title) for pat in _LIMITED_TITLE_PATTERNS):
            title_has_limited = True
            limited_quotes.append(
                {
                    "match_type": "official_title_limited",
                    "quote": _trim_quote(doc.title),
                    "url": doc.url,
                    "published_at": doc.published_at,
                    "tier": doc.classification.tier.value,
                }
            )

        for sentence in _split_sentences(doc.paragraphs):
            matched_lim = any(pat.search(sentence) for pat in _LIMITED_BODY_PATTERNS)
            matched_cov = any(pat.search(sentence) for pat in _COVENANT_BODY_PATTERNS)
            if matched_lim:
                limited_quotes.append(
                    {
                        "match_type": "official_body_limited",
                        "quote": _trim_quote(sentence),
                        "url": doc.url,
                        "published_at": doc.published_at,
                        "tier": doc.classification.tier.value,
                    }
                )
            # 同一句若已明确匹配否定限定（如 "will not be added to Covenant Summon" / "不会加入圣约召唤"），不重复计入常驻
            if matched_cov and not matched_lim:
                covenant_quotes.append(
                    {
                        "match_type": "official_body_covenant",
                        "quote": _trim_quote(sentence),
                        "url": doc.url,
                        "published_at": doc.published_at,
                        "tier": doc.classification.tier.value,
                    }
                )

    has_limited = bool(title_has_limited or limited_quotes)
    has_covenant = bool(covenant_quotes)

    if has_limited and has_covenant:
        verdict = "UNCONFIRMED"
        conflict = True
        reason = "contradictory_official_signals"
    elif has_limited:
        verdict = "LIMITED"
        conflict = False
        reason = "official_limited_confirmed"
    elif has_covenant:
        verdict = "COVENANT_NON_LIMITED"
        conflict = False
        reason = "official_covenant_confirmed"
    else:
        verdict = "UNCONFIRMED"
        conflict = False
        reason = "insufficient_official_evidence"

    return {
        "verdict": verdict,
        "hero_name": hero_name,
        "hero_matched": hero_matched,
        "hero_matched_terms": hero_matched_terms,
        "title_has_limited": title_has_limited,
        "limited_quotes": limited_quotes,
        "covenant_quotes": covenant_quotes,
        "conflict": conflict,
        "reason": reason,
        "official_sources_checked": [d.url or d.source_id for d in docs_to_check],
        "ignored_non_official_sources": ignored_non_official,
        "rejected_sources": rejected_sources,
    }


# ---- 3.2 周期活动 / 降临本 / 维护时间窗提取器 ----

def _parse_tz_token(token: str) -> dt.timezone:
    t = (token or "").strip().upper()
    if not t or t in ("UTC", "GMT"):
        return UTC_TZ
    if t in ("KST", "韩国时间", "韓國時間", "JST"):
        return KST_TZ
    if t in ("CST", "北京时间", "北京時間", "台湾时间", "台灣時間", "ASIA/SHANGHAI", "UTC+8", "GMT+8"):
        return SHANGHAI_TZ
    m = re.match(r"^(?:UTC|GMT)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", t)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hrs = int(m.group(2))
        mins = int(m.group(3) or 0)
        return dt.timezone(dt.timedelta(hours=sign * hrs, minutes=sign * mins))
    return UTC_TZ


def _normalize_tz_label(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return "UTC"
    up = t.upper()
    if up in ("北京时间", "北京時間", "台湾时间", "台灣時間", "CST", "ASIA/SHANGHAI"):
        return "UTC+8"
    if up in ("韩国时间", "韓國時間"):
        return "KST"
    return up


def _parse_reference_time(reference_time: dt.datetime | str | None) -> dt.datetime:
    if reference_time is None or reference_time == "":
        return dt.datetime.now(tz=UTC_TZ)
    if isinstance(reference_time, dt.datetime):
        if reference_time.tzinfo is None:
            return reference_time.replace(tzinfo=UTC_TZ)
        return reference_time.astimezone(UTC_TZ)
    text = str(reference_time).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC_TZ)
    return parsed.astimezone(UTC_TZ)


_TZ_GROUP = (
    r"(?:UTC\s*[+-]\s*\d{1,2}(?::\d{2})?|GMT\s*[+-]\s*\d{1,2}(?::\d{2})?"
    r"|UTC|GMT|KST|JST|CST|北京时间|北京時間|台湾时间|台灣時間|韩国时间|韓國時間|Asia/Shanghai)"
)
_DOW_OPT = r"(?:\s*[\(（][^\)）]{1,10}[\)）])?"
_SEP = r"(?:\s*(?:~|～|–|—|至)\s*|\s+-\s+|\s+\bto\b\s+)"

# 模式 A: 跨日数值日期 YYYY/MM/DD 或 MM/DD（兼容 - / . 分隔）
_NUMERIC_RANGE_RE = re.compile(
    rf"(?:(?P<sy>\d{{4}})[./-])?(?P<sm>\d{{1,2}})[./-](?P<sd>\d{{1,2}}){_DOW_OPT}"
    rf"\s+(?P<sH>\d{{1,2}}):(?P<sM>\d{{2}})(?:\s*[\(（]?(?P<stz>{_TZ_GROUP})[\)）]?)?"
    rf"{_SEP}"
    rf"(?:(?P<ey>\d{{4}})[./-])?(?P<em>\d{{1,2}})[./-](?P<ed>\d{{1,2}}){_DOW_OPT}"
    rf"\s+(?P<eH>\d{{1,2}}):(?P<eM>\d{{2}})"
    rf"(?:\s*[\(（]?(?P<etz>{_TZ_GROUP})[\)）]?)?",
    re.IGNORECASE,
)

# 模式 B: 跨日中文年月日（2025年6月5日 11:00 ~ 6月19日 10:59 (北京时间)）
_ZH_RANGE_RE = re.compile(
    rf"(?:(?P<sy>\d{{4}})\s*年\s*)?(?P<sm>\d{{1,2}})\s*月\s*(?P<sd>\d{{1,2}})\s*日{_DOW_OPT}"
    rf"\s*(?P<sH>\d{{1,2}}):(?P<sM>\d{{2}})(?:\s*[\(（]?(?P<stz>{_TZ_GROUP})[\)）]?)?"
    rf"{_SEP}"
    rf"(?:(?P<ey>\d{{4}})\s*年\s*)?(?P<em>\d{{1,2}})\s*月\s*(?P<ed>\d{{1,2}})\s*日{_DOW_OPT}"
    rf"\s*(?P<eH>\d{{1,2}}):(?P<eM>\d{{2}})"
    rf"(?:\s*[\(（]?(?P<etz>{_TZ_GROUP})[\)）]?)?",
    re.IGNORECASE,
)

# 模式 C: 同日维护/活动时间窗（6/5 (Thu) 03:00 ~ 07:00 UTC 或 2025年6月5日 11:00 ~ 15:00 (北京时间)）
_NUMERIC_SAME_DAY_RE = re.compile(
    rf"(?:(?P<sy>\d{{4}})[./-])?(?P<sm>\d{{1,2}})[./-](?P<sd>\d{{1,2}}){_DOW_OPT}"
    rf"\s+(?P<sH>\d{{1,2}}):(?P<sM>\d{{2}})(?:\s*[\(（]?(?P<stz>{_TZ_GROUP})[\)）]?)?"
    rf"{_SEP}"
    rf"(?P<eH>\d{{1,2}}):(?P<eM>\d{{2}})"
    rf"(?:\s*[\(（]?(?P<etz>{_TZ_GROUP})[\)）]?)?",
    re.IGNORECASE,
)

_ZH_SAME_DAY_RE = re.compile(
    rf"(?:(?P<sy>\d{{4}})\s*年\s*)?(?P<sm>\d{{1,2}})\s*月\s*(?P<sd>\d{{1,2}})\s*日{_DOW_OPT}"
    rf"\s*(?P<sH>\d{{1,2}}):(?P<sM>\d{{2}})(?:\s*[\(（]?(?P<stz>{_TZ_GROUP})[\)）]?)?"
    rf"{_SEP}"
    rf"(?P<eH>\d{{1,2}}):(?P<eM>\d{{2}})"
    rf"(?:\s*[\(（]?(?P<etz>{_TZ_GROUP})[\)）]?)?",
    re.IGNORECASE,
)


def _infer_base_year(doc: NoticeDocument, ref_utc: dt.datetime) -> int:
    if doc.published_at:
        m = re.match(r"^(\d{4})-", doc.published_at)
        if m:
            return int(m.group(1))
    return ref_utc.year


def _extract_label_for_match(para: str, prev_para: str, match_start: int) -> str:
    prefix = _normalize_whitespace(para[:match_start]).rstrip(":：-–—| ")
    if len(prefix) >= 2:
        return _trim_quote(prefix, max_len=80)
    if prev_para:
        return _trim_quote(prev_para, max_len=80)
    return "Schedule Window"


def _classify_window_status(
    start_utc: dt.datetime,
    end_utc: dt.datetime,
    ref_utc: dt.datetime,
    expiring_soon_hours: float,
) -> tuple[str, float | None, float | None]:
    if ref_utc < start_utc:
        starts_in = round((start_utc - ref_utc).total_seconds() / 3600.0, 2)
        return "upcoming", None, starts_in
    if ref_utc >= end_utc:
        return "ended", 0.0, None
    rem_hours = round((end_utc - ref_utc).total_seconds() / 3600.0, 2)
    if rem_hours <= expiring_soon_hours:
        return "expiring_soon", rem_hours, None
    return "active", rem_hours, None


def extract_schedule_windows(
    documents: NoticeDocument | Sequence[NoticeDocument],
    *,
    reference_time: dt.datetime | str | None = None,
    expiring_soon_hours: float = DEFAULT_EXPIRING_SOON_HOURS,
) -> list[dict[str, Any]]:
    """解析公告中的 UTC / KST / 简中时间区间，输出 UTC 与 Asia/Shanghai (+08:00) 双口径及活动状态。"""
    docs = [documents] if isinstance(documents, NoticeDocument) else list(documents)
    ref_utc = _parse_reference_time(reference_time)
    windows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str, str]] = set()

    for doc in docs:
        if doc.classification.tier in (SourceTier.BLOCKED_STALE, SourceTier.UNTRUSTED_SUMMARY) or doc.error:
            continue
        base_year = _infer_base_year(doc, ref_utc)
        paras = doc.paragraphs
        for idx, para in enumerate(paras):
            prev_para = paras[idx - 1] if idx > 0 else doc.title
            matched_spans: list[tuple[int, int]] = []
            patterns = (
                (_NUMERIC_RANGE_RE, "UTC", False),
                (_ZH_RANGE_RE, "UTC+8", False),
                (_NUMERIC_SAME_DAY_RE, "UTC", True),
                (_ZH_SAME_DAY_RE, "UTC+8", True),
            )
            for pattern, default_tz, same_day in patterns:
                for m in pattern.finditer(para):
                    if any(not (m.end() <= s or m.start() >= e) for s, e in matched_spans):
                        continue
                    sy = int(m.group("sy")) if m.group("sy") else base_year
                    sm = int(m.group("sm"))
                    sd = int(m.group("sd"))
                    sH = int(m.group("sH"))
                    sM = int(m.group("sM"))

                    eH = int(m.group("eH"))
                    eM = int(m.group("eM"))
                    if same_day:
                        ey, em, ed = sy, sm, sd
                    else:
                        em = int(m.group("em"))
                        ed = int(m.group("ed"))
                        if m.group("ey"):
                            ey = int(m.group("ey"))
                        else:
                            ey = sy + 1 if (em, ed) < (sm, sd) else sy

                    tz_token = m.group("etz") or m.group("stz") or default_tz
                    tz = _parse_tz_token(tz_token)
                    try:
                        start_local = dt.datetime(sy, sm, sd, sH, sM, tzinfo=tz)
                        end_local = dt.datetime(ey, em, ed, eH, eM, tzinfo=tz)
                    except ValueError:
                        continue

                    crossed_midnight = False
                    if same_day and end_local <= start_local:
                        end_local = end_local + dt.timedelta(days=1)
                        crossed_midnight = True
                    if end_local <= start_local:
                        continue

                    matched_spans.append((m.start(), m.end()))
                    start_utc = start_local.astimezone(UTC_TZ)
                    end_utc = end_local.astimezone(UTC_TZ)
                    label = _extract_label_for_match(para, prev_para, m.start())
                    dedup_key = (start_utc.isoformat(), end_utc.isoformat(), doc.url or doc.source_id, label)
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    status, rem_h, starts_in_h = _classify_window_status(
                        start_utc, end_utc, ref_utc, expiring_soon_hours
                    )
                    windows.append(
                        {
                            "label": label,
                            "raw_match": m.group(0).strip(),
                            "source_url": doc.url,
                            "source_tier": doc.classification.tier.value,
                            "source_timezone": _normalize_tz_label(tz_token),
                            "start_utc": start_utc.isoformat(),
                            "end_utc": end_utc.isoformat(),
                            "start_shanghai": start_utc.astimezone(SHANGHAI_TZ).isoformat(),
                            "end_shanghai": end_utc.astimezone(SHANGHAI_TZ).isoformat(),
                            "crossed_midnight": crossed_midnight,
                            "status": status,
                            "remaining_hours": rem_h,
                            "starts_in_hours": starts_in_h,
                            "reference_time_utc": ref_utc.isoformat(),
                        }
                    )
    return windows


# ---- 3.3 规则前提断言核验器（对接对抗审查第 0 项）----

_LIVE_SCREEN_INDICATOR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?:当期|当前|具体).{0,6}(?:槽位|图标|圖標)|slot[_\s-]?icon|current[_\s-]?slot", re.IGNORECASE),
        "在游戏内实屏查看当期各星座具体槽位的属性与职业图标",
    ),
    (
        re.compile(r"(?:当期|当前|本期).{0,6}(?:轮换|輪換|活动|活動|降临|降臨)|(?:active|current)[_\s-]?rotation", re.IGNORECASE),
        "在游戏内实屏确认当前活动/副本轮换开放状态",
    ),
    (
        re.compile(
            r"(?:账号|帳號|背包|仓库|倉庫|当前|目前).{0,8}(?:库存|庫存|余量|餘量|数量|數量)"
            r"|(?:金币|金幣|天空石|书签|書籤|神秘奖牌|变换石|變換石|强化石|魔罗戈拉).{0,6}(?:库存|庫存|数量|數量)"
            r"|account[_\s-]?inventory|live[_\s-]?inventory|mod[_\s-]?gem[_\s-]?stock",
            re.IGNORECASE,
        ),
        "在游戏内实屏逐格核验账号货币、变换石或背包库存（严禁估数）",
    ),
    (
        re.compile(r"live[_\s-]?screen|实屏|實屏|实机截图|實機截圖|pity[_\s-]?count|保底计数", re.IGNORECASE),
        "在游戏内实屏核对实时状态并留存截图/OCR 证据",
    ),
)


def _detect_live_screen_requirement(claim: dict[str, Any]) -> tuple[bool, str]:
    if bool(claim.get("requires_live_screen")) or str(claim.get("kind", "")).lower() == "live_state":
        suggested = str(claim.get("suggested_live_check") or "在游戏内实屏核对该实时字段并留证")
        return True, suggested

    haystack = " ".join(
        str(claim.get(k) or "")
        for k in ("claim_id", "field", "category", "description")
    )
    for pat, suggestion in _LIVE_SCREEN_INDICATOR_PATTERNS:
        if pat.search(haystack):
            return True, str(claim.get("suggested_live_check") or suggestion)
    return False, ""


def _evaluate_doc_against_claim(
    doc: NoticeDocument,
    claim: dict[str, Any],
) -> tuple[bool, bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (matched_expected, matched_conflict, support_quotes, conflict_quotes)。"""
    sentences = _split_sentences([doc.title] + doc.paragraphs if doc.title else doc.paragraphs)
    full_text = "\n".join(sentences)

    expected_patterns: list[str] = list(claim.get("expected_patterns") or [])
    expected_keywords: list[str] = list(claim.get("expected_keywords") or [])
    conflict_patterns: list[str] = list(claim.get("conflict_patterns") or [])
    conflict_keywords: list[str] = list(claim.get("conflict_keywords") or [])
    numeric_spec: dict[str, Any] | None = claim.get("numeric_expectation")
    match_mode = str(claim.get("match_mode") or "all").lower()

    support_quotes: list[dict[str, Any]] = []
    conflict_quotes: list[dict[str, Any]] = []
    seen_support: set[str] = set()
    seen_conflict: set[str] = set()

    def _add_quote(bucket: list[dict[str, Any]], seen: set[str], quote_text: str, kind: str) -> None:
        q = _trim_quote(quote_text)
        if q and q not in seen:
            seen.add(q)
            bucket.append(
                {
                    "quote": q,
                    "url": doc.url,
                    "published_at": doc.published_at,
                    "tier": doc.classification.tier.value,
                    "match_kind": kind,
                }
            )

    # 1. 冲突规则检查（优先拦截）
    for pat_str in conflict_patterns:
        pat = re.compile(pat_str, re.IGNORECASE)
        for s in sentences:
            if pat.search(s):
                _add_quote(conflict_quotes, seen_conflict, s, "conflict_pattern")

    for kw in conflict_keywords:
        kw_low = kw.lower()
        for s in sentences:
            if kw_low in s.lower():
                _add_quote(conflict_quotes, seen_conflict, s, "conflict_keyword")

    # 2. 数值期望检查
    numeric_matched_expected = False
    numeric_conflict = False
    if isinstance(numeric_spec, dict) and numeric_spec.get("pattern") is not None:
        num_pat = re.compile(str(numeric_spec["pattern"]), re.IGNORECASE)
        expected_val = float(numeric_spec["expected"])
        tolerance = float(numeric_spec.get("tolerance", 0.0))
        observed_vals: list[tuple[float, str]] = []
        for s in sentences:
            for m in num_pat.finditer(s):
                grp = next((g for g in m.groups() if g is not None), m.group(0)) if m.lastindex else m.group(0)
                if grp is None:
                    continue
                try:
                    val = float(grp)
                except (TypeError, ValueError):
                    continue
                observed_vals.append((val, s))
        if observed_vals:
            for val, s in observed_vals:
                if abs(val - expected_val) <= tolerance:
                    numeric_matched_expected = True
                    _add_quote(support_quotes, seen_support, s, "numeric_match")
                else:
                    numeric_conflict = True
                    _add_quote(
                        conflict_quotes,
                        seen_conflict,
                        f"[observed={val:g}, expected={expected_val:g}] {s}",
                        "numeric_mismatch",
                    )
            # 若同一文档明确出现期望值且未要求严格排他，仅当全为不一致值或显式 exclusive=True 时判冲突
            if numeric_matched_expected and not bool(numeric_spec.get("exclusive", False)):
                numeric_conflict = False
                conflict_quotes = [q for q in conflict_quotes if q["match_kind"] != "numeric_mismatch"]

    # 3. 正向关键词与正则检查
    cond_results: list[bool] = []
    for pat_str in expected_patterns:
        pat = re.compile(pat_str, re.IGNORECASE)
        hit = False
        for s in sentences:
            if pat.search(s):
                hit = True
                _add_quote(support_quotes, seen_support, s, "expected_pattern")
                break
        if not hit and pat.search(full_text):
            hit = True
            _add_quote(support_quotes, seen_support, full_text, "expected_pattern")
        cond_results.append(hit)

    for kw in expected_keywords:
        kw_low = kw.lower()
        hit = False
        for s in sentences:
            if kw_low in s.lower():
                hit = True
                _add_quote(support_quotes, seen_support, s, "expected_keyword")
                break
        cond_results.append(hit)

    if isinstance(numeric_spec, dict) and numeric_spec.get("pattern") is not None:
        cond_results.append(numeric_matched_expected)

    if not cond_results:
        matched_expected = False
    elif match_mode == "any":
        matched_expected = any(cond_results)
    else:
        matched_expected = all(cond_results)

    matched_conflict = bool(conflict_quotes) or numeric_conflict
    return matched_expected, matched_conflict, support_quotes, conflict_quotes


def verify_premise_claims(
    documents: NoticeDocument | Sequence[NoticeDocument],
    claims: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """对照一级官方主源与活跃社区文本逐条校验游戏规则前提，并自动产出 live_screen_todo。"""
    docs = [documents] if isinstance(documents, NoticeDocument) else list(documents)

    official_docs = [
        d for d in docs if d.classification.tier == SourceTier.PRIMARY_OFFICIAL and not d.error
    ]
    community_docs = [
        d for d in docs if d.classification.tier == SourceTier.ACTIVE_COMMUNITY and not d.error
    ]
    # UNTRUSTED_SUMMARY 与 BLOCKED_STALE 绝不参与正向验证
    results: list[dict[str, Any]] = []
    live_screen_todo: list[dict[str, Any]] = []

    for idx, raw_claim in enumerate(claims, start=1):
        claim = dict(raw_claim)
        claim_id = str(claim.get("claim_id") or f"claim_{idx}")
        description = str(claim.get("description") or claim_id)
        require_official = bool(claim.get("require_official", True))

        needs_live, suggested_check = _detect_live_screen_requirement(claim)
        has_static_predicates = bool(
            claim.get("expected_patterns")
            or claim.get("expected_keywords")
            or claim.get("numeric_expectation")
            or claim.get("conflict_patterns")
            or claim.get("conflict_keywords")
        )
        live_screen_only = needs_live and (
            str(claim.get("kind", "")).lower() == "live_state" or not has_static_predicates
        )

        if needs_live:
            live_screen_todo.append(
                {
                    "claim_id": claim_id,
                    "description": description,
                    "reason": "static_notice_cannot_verify_live_state",
                    "suggested_check": suggested_check,
                }
            )

        official_hits = 0
        community_hits = 0
        conflict_hits = 0
        quotes: list[dict[str, Any]] = []
        conflict_quotes: list[dict[str, Any]] = []

        if has_static_predicates:
            for doc in official_docs:
                ok, bad, sup_q, con_q = _evaluate_doc_against_claim(doc, claim)
                if bad:
                    conflict_hits += 1
                    conflict_quotes.extend(con_q)
                elif ok:
                    official_hits += 1
                    quotes.extend(sup_q)

            for doc in community_docs:
                ok, bad, sup_q, con_q = _evaluate_doc_against_claim(doc, claim)
                if bad:
                    conflict_hits += 1
                    conflict_quotes.extend(con_q)
                elif ok:
                    community_hits += 1
                    quotes.extend(sup_q)

        if conflict_hits > 0:
            status = "CONFLICT"
        elif live_screen_only:
            # 静态公告不得越权把纯实屏实时状态标为 VERIFIED
            status = "UNCONFIRMED"
        elif official_hits > 0:
            status = "VERIFIED"
        elif not require_official and community_hits > 0:
            status = "VERIFIED"
        else:
            status = "UNCONFIRMED"

        results.append(
            {
                "claim_id": claim_id,
                "description": description,
                "status": status,
                "official_hits": official_hits,
                "community_hits": community_hits,
                "conflict_hits": conflict_hits,
                "corroborated_by_community": community_hits > 0,
                "requires_live_screen": needs_live,
                "live_screen_only": live_screen_only,
                "quotes": quotes,
                "conflict_quotes": conflict_quotes,
            }
        )

    return {
        "claims": results,
        "live_screen_todo": live_screen_todo,
    }


# ---------------------------------------------------------------------------
# 4. 结构化证据卡与门禁汇总
# ---------------------------------------------------------------------------


def build_evidence_card(
    *,
    topic: str,
    mode: str,
    documents: Sequence[NoticeDocument],
    banner_result: dict[str, Any] | None = None,
    schedule_windows: Sequence[dict[str, Any]] | None = None,
    premise_result: dict[str, Any] | None = None,
    allow_single_official: bool | None = None,
    checked_at: dt.datetime | str | None = None,
) -> dict[str, Any]:
    """汇总来源、原文短摘、逐条断言与实屏待办，输出标准门禁证据卡。"""
    docs = list(documents)
    now_iso = _parse_reference_time(checked_at).isoformat()

    if allow_single_official is None:
        allow_single_official = mode in ("banner", "schedule")

    source_gate_mode = "single_official_notice" if allow_single_official else "official_plus_community"

    sources: list[dict[str, Any]] = []
    rejected_sources: list[dict[str, Any]] = []
    fetch_errors: list[dict[str, Any]] = []

    primary_official_count = 0
    active_community_count = 0
    untrusted_summary_count = 0
    blocked_stale_count = 0

    for doc in docs:
        cls = doc.classification
        if cls.tier == SourceTier.BLOCKED_STALE:
            blocked_stale_count += 1
            rejected_sources.append(cls.to_dict())
            continue

        entry = {
            "url": doc.url,
            "domain": cls.domain,
            "tier": cls.tier.value,
            "title": doc.title,
            "published_at": doc.published_at,
            "fetch_method": doc.fetch_method,
            "cannot_satisfy_primary_gate": cls.cannot_satisfy_primary_gate,
            "rejected_reason": cls.rejected_reason,
            "error": doc.error,
        }
        sources.append(entry)

        if doc.error:
            fetch_errors.append({"url": doc.url, "error": doc.error})
            continue

        if cls.tier == SourceTier.PRIMARY_OFFICIAL:
            primary_official_count += 1
        elif cls.tier == SourceTier.ACTIVE_COMMUNITY:
            active_community_count += 1
        else:
            untrusted_summary_count += 1

    claims: list[dict[str, Any]] = list((premise_result or {}).get("claims") or [])
    live_screen_todo: list[dict[str, Any]] = list((premise_result or {}).get("live_screen_todo") or [])

    # 汇总关键原文短摘
    quotes: list[dict[str, Any]] = []
    if banner_result:
        for q in banner_result.get("limited_quotes") or []:
            quotes.append({"context": "banner_limited", **q})
        for q in banner_result.get("covenant_quotes") or []:
            quotes.append({"context": "banner_covenant", **q})
    for c in claims:
        for q in c.get("quotes") or []:
            quotes.append({"context": c["claim_id"], **q})
        for q in c.get("conflict_quotes") or []:
            quotes.append({"context": f"{c['claim_id']}:conflict", **q})

    claims_verified = sum(1 for c in claims if c["status"] == "VERIFIED")
    claims_conflict = sum(1 for c in claims if c["status"] == "CONFLICT")
    claims_unconfirmed = sum(1 for c in claims if c["status"] == "UNCONFIRMED")
    static_unconfirmed = sum(
        1 for c in claims if c["status"] == "UNCONFIRMED" and not c.get("live_screen_only", False)
    )

    gate_reasons: list[str] = []
    hard_fail = False

    if blocked_stale_count > 0:
        hard_fail = True
        gate_reasons.append("stale_blacklisted_source_detected")

    if primary_official_count == 0:
        hard_fail = True
        if untrusted_summary_count > 0 and active_community_count == 0:
            gate_reasons.append("untrusted_summary_only_cannot_satisfy_primary_gate")
        else:
            gate_reasons.append("missing_primary_official_source")

    if not allow_single_official and active_community_count == 0:
        hard_fail = True
        gate_reasons.append("missing_active_community_corroboration")

    if mode == "banner":
        if not banner_result:
            hard_fail = True
            gate_reasons.append("missing_banner_verification_result")
        elif banner_result.get("conflict"):
            hard_fail = True
            gate_reasons.append("banner_official_conflict")
        elif banner_result.get("verdict") == "UNCONFIRMED":
            hard_fail = True
            gate_reasons.append(f"banner_unconfirmed:{banner_result.get('reason', 'unknown')}")

    elif mode == "schedule":
        if not schedule_windows:
            hard_fail = True
            gate_reasons.append("no_schedule_windows_extracted")
        elif not any(w.get("source_tier") == SourceTier.PRIMARY_OFFICIAL.value for w in schedule_windows):
            hard_fail = True
            gate_reasons.append("no_primary_official_schedule_window")

    if claims_conflict > 0:
        hard_fail = True
        gate_reasons.append(f"premise_conflict_count:{claims_conflict}")

    if static_unconfirmed > 0:
        hard_fail = True
        gate_reasons.append(f"premise_unconfirmed_count:{static_unconfirmed}")

    if hard_fail:
        gate_verdict = "FAIL"
    elif live_screen_todo:
        gate_verdict = "NEEDS_LIVE_SCREEN"
        gate_reasons.append(f"pending_live_screen_checks:{len(live_screen_todo)}")
    else:
        gate_verdict = "PASS"
        gate_reasons.append("all_gates_passed")

    return {
        "schema_version": SCHEMA_VERSION,
        "topic": topic or f"E7 Fact Check ({mode})",
        "mode": mode,
        "checked_at": now_iso,
        "gate_verdict": gate_verdict,
        "source_gate_mode": source_gate_mode,
        "gate_reasons": gate_reasons,
        "summary_counts": {
            "primary_official": primary_official_count,
            "active_community": active_community_count,
            "untrusted_summary": untrusted_summary_count,
            "blocked_stale": blocked_stale_count,
            "fetch_errors": len(fetch_errors),
            "claims_total": len(claims),
            "claims_verified": claims_verified,
            "claims_conflict": claims_conflict,
            "claims_unconfirmed": claims_unconfirmed,
            "live_screen_todo": len(live_screen_todo),
        },
        "sources": sources,
        "rejected_sources": rejected_sources,
        "quotes": quotes,
        "claims": claims,
        "banner_result": banner_result,
        "schedule_windows": list(schedule_windows or []),
        "live_screen_todo": live_screen_todo,
    }


def render_evidence_markdown(card: dict[str, Any]) -> str:
    """将结构化证据卡渲染为易读的简体中文 Markdown 报告。"""
    lines: list[str] = []
    verdict = card.get("gate_verdict", "FAIL")
    lines.append(f"# 证据核验卡：{card.get('topic', '')}")
    lines.append("")
    lines.append(f"- **门禁结论**：`{verdict}`")
    lines.append(f"- **核验模式**：`{card.get('mode', '')}`（来源门禁：`{card.get('source_gate_mode', '')}`）")
    lines.append(f"- **核验时间（UTC）**：`{card.get('checked_at', '')}`")
    lines.append(f"- **判定依据**：`{', '.join(card.get('gate_reasons') or [])}`")
    lines.append("")

    # 来源清单
    lines.append("## 1. 来源分级清单")
    lines.append("")
    sources = card.get("sources") or []
    if sources:
        lines.append("| 分级 | 标题 | 发布日期 | URL |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for s in sources:
            title = (s.get("title") or "-").replace("|", "\\|")
            pub = s.get("published_at") or "-"
            url = s.get("url") or "-"
            lines.append(f"| `{s.get('tier', '')}` | {title} | {pub} | {url} |")
    else:
        lines.append("无已纳入来源。")
    lines.append("")

    # 拒收来源
    rejected = card.get("rejected_sources") or []
    if rejected:
        lines.append("## 2. 黑名单硬拦截来源")
        lines.append("")
        for r in rejected:
            lines.append(
                f"- `{r.get('tier', '')}` `{r.get('domain', '')}` — 原因：`{r.get('rejected_reason', '')}`（{r.get('url', '')}）"
            )
        lines.append("")

    # 卡池结论
    banner = card.get("banner_result")
    if banner:
        lines.append("## 3. 卡池限定核验结论")
        lines.append("")
        lines.append(f"- **结论**：`{banner.get('verdict', 'UNCONFIRMED')}`（原因：`{banner.get('reason', '')}`）")
        if banner.get("hero_name"):
            lines.append(f"- **目标英雄**：{banner['hero_name']}")
        lines.append(f"- **官方标题含限定字样**：`{banner.get('title_has_limited', False)}`")
        lines.append(f"- **正反条款冲突**：`{banner.get('conflict', False)}`")
        lines.append("")

    # 时间窗
    windows = card.get("schedule_windows") or []
    if windows:
        lines.append("## 4. 活动 / 维护时间窗（UTC & Asia/Shanghai）")
        lines.append("")
        lines.append("| 项目 | UTC 时间窗 | 北京时间 (+08:00) | 状态 | 剩余(h) |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for w in windows:
            lbl = (w.get("label") or "-").replace("|", "\\|")
            utc_span = f"{w['start_utc']} ~ {w['end_utc']}"
            sh_span = f"{w['start_shanghai']} ~ {w['end_shanghai']}"
            rem = "-" if w.get("remaining_hours") is None else str(w["remaining_hours"])
            lines.append(f"| {lbl} | {utc_span} | {sh_span} | `{w['status']}` | {rem} |")
        lines.append("")

    # 规则前提断言
    claims = card.get("claims") or []
    if claims:
        lines.append("## 5. 规则前提断言逐条核验")
        lines.append("")
        lines.append("| 断言 ID | 描述 | 结论 | 官方命中 | 社区命中 | 冲突 | 需实屏 |")
        lines.append("| :--- | :--- | :--- | :---: | :---: | :---: | :---: |")
        for c in claims:
            desc = (c.get("description") or "").replace("|", "\\|")
            lines.append(
                f"| `{c['claim_id']}` | {desc} | `{c['status']}` | "
                f"{c['official_hits']} | {c['community_hits']} | {c['conflict_hits']} | "
                f"{'是' if c.get('requires_live_screen') else '否'} |"
            )
        lines.append("")

    # 原文短摘
    quotes = card.get("quotes") or []
    if quotes:
        lines.append("## 6. 原文短摘证据")
        lines.append("")
        for q in quotes:
            lines.append(f"- **[{q.get('context', '')}]** (`{q.get('tier', '')}`, {q.get('url', '')}): 「{q.get('quote', '')}」")
        lines.append("")

    # 实屏待确认清单
    todos = card.get("live_screen_todo") or []
    if todos:
        lines.append("## 7. 实屏待确认清单（live_screen_todo）")
        lines.append("")
        lines.append("> 静态公告无法替代游戏内实屏状态检查，以下字段必须通过实屏/OCR 补齐：")
        lines.append("")
        for t in todos:
            lines.append(f"- [ ] `{t['claim_id']}` — {t['description']}（建议：{t['suggested_check']}）")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# 5. CLI 接入契约（register_subparser / run_cli / main）
# ---------------------------------------------------------------------------


def _split_multi_arg(values: Sequence[str] | None) -> list[str]:
    items: list[str] = []
    for raw in values or ():
        for part in str(raw).split(","):
            p = part.strip()
            if p:
                items.append(p)
    return items


def _load_claims_arg(claims_json: str) -> list[dict[str, Any]]:
    raw = (claims_json or "").strip()
    if not raw:
        return []
    if os.path.isfile(raw):
        with open(raw, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("claims"), list):
        return data["claims"]
    if isinstance(data, list):
        return data
    raise ValueError("--claims-json must be a JSON list of claim objects or {'claims': [...]}")


def register_subparser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """向主 CLI（e7_cli.py）注册 `fact-check` 子命令。"""
    p = subparsers.add_parser(
        "fact-check",
        help="官方主源攻略核验与反二手摘要门禁（STOVE 公告 / 卡池限定 / 活动时间窗 / 规则前提断言）",
    )
    p.add_argument("--topic", default="", help="核验主题描述")
    p.add_argument("--stove-id", action="append", default=None, help="STOVE 官方公告 ID（可重复或逗号分隔）")
    p.add_argument("--stove-lang", default=DEFAULT_STOVE_LANG, help="STOVE 语言区（默认 global）")
    p.add_argument("--url", action="append", default=None, help="待拉取/核验的来源 URL（可重复）")
    p.add_argument(
        "--local-file",
        action="append",
        default=None,
        help="离线 HTML/JSON/TXT 文件路径（支持 path|url 附带来源 URL，可重复）",
    )
    p.add_argument(
        "--summary-text",
        action="append",
        default=None,
        help="二手/AI 摘要文本（固定标记 UNTRUSTED_SUMMARY，用于验证反二手门禁）",
    )
    p.add_argument(
        "--mode",
        choices=["banner", "schedule", "premise"],
        default="premise",
        help="核验模式：banner（卡池限定）| schedule（活动时间窗）| premise（规则前提断言）",
    )
    p.add_argument("--hero", default="", help="banner 模式可选英雄名")
    p.add_argument("--claims-json", default="", help="premise 模式断言列表 JSON 文件路径或内联 JSON")
    p.add_argument("--reference-time", default="", help="可选 ISO 8601 参考时间（用于时间窗离线回放）")
    p.add_argument("--single-official", action="store_true", help="显式允许单官方硬公告模式")
    p.add_argument("--require-community", action="store_true", help="强制要求至少 1 个活跃社区交叉核实")
    p.add_argument("--blacklist", default="", help="额外黑名单域名（逗号分隔）")
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="网络超时秒数（默认 15）")
    p.add_argument("--proxy", default="", help="可选 HTTP/HTTPS 代理地址")
    p.add_argument("--out-json", default="", help="输出结构化证据卡 JSON 路径")
    p.add_argument("--out-md", default="", help="输出 Markdown 证据卡路径")
    p.add_argument("--json-out", action="store_true", help="在标准输出打印 JSON 格式结果")
    p.add_argument(
        "--strict-exit",
        action="store_true",
        help="非 PASS 时返回非零退出码（FAIL=1, NEEDS_LIVE_SCREEN=2）",
    )
    p.set_defaults(func=run_cli)
    return p


def _write_text_file(path: str, content: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


def run_cli(args: argparse.Namespace) -> int:
    """执行 `fact-check` CLI 入口并返回进程退出码。"""
    extra_blacklist = _split_multi_arg([args.blacklist] if getattr(args, "blacklist", "") else [])
    stove_lang = getattr(args, "stove_lang", DEFAULT_STOVE_LANG) or DEFAULT_STOVE_LANG
    timeout = float(getattr(args, "timeout", DEFAULT_TIMEOUT_S))
    proxy = getattr(args, "proxy", "") or ""

    documents: list[NoticeDocument] = []

    for sid in _split_multi_arg(getattr(args, "stove_id", None)):
        documents.append(
            fetch_stove_notice(
                sid,
                lang=stove_lang,
                timeout=timeout,
                proxy=proxy,
                extra_blacklist=extra_blacklist,
            )
        )

    for url in getattr(args, "url", None) or ():
        cleaned_url = str(url).strip()
        if not cleaned_url:
            continue
        documents.append(
            fetch_stove_notice(
                cleaned_url,
                lang=stove_lang,
                timeout=timeout,
                proxy=proxy,
                extra_blacklist=extra_blacklist,
            )
        )

    for lf in getattr(args, "local_file", None) or ():
        spec = str(lf).strip()
        if not spec:
            continue
        file_url = ""
        file_path = spec
        if "|" in spec and not os.path.exists(spec):
            file_path, file_url = spec.split("|", 1)
            file_path = file_path.strip()
            file_url = file_url.strip()
        documents.append(
            load_local_document(
                file_path,
                url=file_url,
                lang=stove_lang,
                extra_blacklist=extra_blacklist,
            )
        )

    for idx, summary_txt in enumerate(getattr(args, "summary_text", None) or (), start=1):
        documents.append(
            document_from_text(
                str(summary_txt),
                title=f"Secondhand Summary #{idx}",
                url=f"summary://inline/{idx}",
                is_summary=True,
                extra_blacklist=extra_blacklist,
            )
        )

    mode = getattr(args, "mode", "premise")
    banner_result: dict[str, Any] | None = None
    schedule_windows: list[dict[str, Any]] = []
    premise_result: dict[str, Any] | None = None

    if mode == "banner":
        banner_result = verify_banner_limited(documents, hero_name=getattr(args, "hero", "") or "")
    elif mode == "schedule":
        schedule_windows = extract_schedule_windows(
            documents,
            reference_time=getattr(args, "reference_time", "") or None,
        )
    elif mode == "premise":
        claims = _load_claims_arg(getattr(args, "claims_json", "") or "")
        premise_result = verify_premise_claims(documents, claims)
        # 若公告中同时包含时间窗，也顺手提取供参考（不阻断 premise 模式）
        schedule_windows = extract_schedule_windows(
            documents,
            reference_time=getattr(args, "reference_time", "") or None,
        )

    allow_single: bool | None = None
    if getattr(args, "require_community", False):
        allow_single = False
    elif getattr(args, "single_official", False):
        allow_single = True

    card = build_evidence_card(
        topic=getattr(args, "topic", "") or "",
        mode=mode,
        documents=documents,
        banner_result=banner_result,
        schedule_windows=schedule_windows,
        premise_result=premise_result,
        allow_single_official=allow_single,
        checked_at=getattr(args, "reference_time", "") or None,
    )
    md_text = render_evidence_markdown(card)

    out_json = getattr(args, "out_json", "") or ""
    out_md = getattr(args, "out_md", "") or ""
    if out_json:
        _write_text_file(out_json, json.dumps(card, ensure_ascii=False, indent=2) + "\n")
    if out_md:
        _write_text_file(out_md, md_text)

    if getattr(args, "json_out", False):
        print(json.dumps(card, ensure_ascii=False, indent=2))
    else:
        print(md_text, end="")

    if getattr(args, "strict_exit", False):
        if card["gate_verdict"] == "PASS":
            return 0
        if card["gate_verdict"] == "NEEDS_LIVE_SCREEN":
            return 2
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """独立脚本入口：兼容 `fact_checker.py fact-check ...` 与 `fact_checker.py --mode ...`。"""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    raw_args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="《第七史诗》官方主源攻略核验与反二手摘要门禁 CLI")
    subparsers = parser.add_subparsers(dest="cmd", required=True)
    register_subparser(subparsers)

    if raw_args and raw_args[0] not in ("fact-check", "-h", "--help"):
        raw_args = ["fact-check", *raw_args]
    args = parser.parse_args(raw_args)
    return run_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
