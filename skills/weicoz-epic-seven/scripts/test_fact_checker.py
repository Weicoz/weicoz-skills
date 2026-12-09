#!/usr/bin/env python3
"""fact_checker.py 完整离线单元测试（零外网依赖，全部 mock 网络响应）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import fact_checker as fc


class _MockHTTPResponse:
    def __init__(self, body: str, content_type: str = "text/html; charset=utf-8") -> None:
        self._data = body.encode("utf-8")
        self.headers = _MockHeaders(content_type)

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_MockHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _MockHeaders:
    def __init__(self, content_type: str) -> None:
        self._ct = content_type

    def get(self, key: str, default: str | None = None) -> str | None:
        if key.lower() == "content-type":
            return self._ct
        return default

    def get_content_charset(self) -> str:
        return "utf-8"


class _MockOpener:
    def __init__(self, routes: dict[str, tuple[str, str] | Exception]) -> None:
        self.routes = routes
        self.requested_urls: list[str] = []

    def open(self, req, timeout: float = 15.0) -> _MockHTTPResponse:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.requested_urls.append(url)
        if url not in self.routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=None)
        target = self.routes[url]
        if isinstance(target, Exception):
            raise target
        body, ctype = target
        return _MockHTTPResponse(body, content_type=ctype)


class TestSourceClassification(unittest.TestCase):
    def test_primary_official_domains(self) -> None:
        urls = [
            "https://page.onstove.com/epicseven/global/view/10773265",
            "https://page.onstove.com/epicseven/cn/view/10773265",
            "https://epic7.onstove.com/en/notice",
            "https://stove.onstove.com/epicseven",
        ]
        for u in urls:
            cls = fc.classify_source(u)
            self.assertEqual(cls.tier, fc.SourceTier.PRIMARY_OFFICIAL, u)
            self.assertTrue(cls.allowed)
            self.assertFalse(cls.cannot_satisfy_primary_gate)
            self.assertIsNone(cls.rejected_reason)

    def test_active_community_domains(self) -> None:
        urls = [
            "https://forum.gamer.com.tw/C.php?bsn=34880&snA=12345",
            "https://www.taptap.cn/moment/123456",
            "https://fribbels.github.io/e7/hero-library.html",
            "https://ceciliabot.github.io/timeline/",
            "https://e7calc.xyz/",
            "https://www.reddit.com/r/EpicSeven/comments/abc123/constellation_guide/",
        ]
        for u in urls:
            cls = fc.classify_source(u)
            self.assertEqual(cls.tier, fc.SourceTier.ACTIVE_COMMUNITY, u)
            self.assertTrue(cls.allowed)
            self.assertTrue(cls.cannot_satisfy_primary_gate)
            self.assertIsNone(cls.rejected_reason)

        # 非 E7 子版块的 reddit 不应误判为二级权威社区
        non_e7_reddit = fc.classify_source("https://www.reddit.com/r/gaming/comments/xyz/")
        self.assertEqual(non_e7_reddit.tier, fc.SourceTier.UNTRUSTED_SUMMARY)

        # P2-13: 路径前缀必须带 `/` 边界，防止 /r/EpicSeven_fake 或 /epicseven_fake 旁路
        fake_reddit = fc.classify_source("https://www.reddit.com/r/EpicSeven_fake/comments/123/")
        self.assertEqual(fake_reddit.tier, fc.SourceTier.UNTRUSTED_SUMMARY)
        fake_stove = fc.classify_source("https://page.onstove.com/epicseven_fake/global/view/12345")
        self.assertEqual(fake_stove.tier, fc.SourceTier.UNTRUSTED_SUMMARY)

    def test_blacklisted_stale_source_hard_reject(self) -> None:
        for u in ("https://epic7x.com/character/zio/", "www.epic7x.com/tier-list", "https://stale.example.org/guide"):
            cls = fc.classify_source(u, extra_blacklist=["stale.example.org"])
            self.assertEqual(cls.tier, fc.SourceTier.BLOCKED_STALE, u)
            self.assertFalse(cls.allowed)
            self.assertTrue(cls.cannot_satisfy_primary_gate)
            self.assertEqual(cls.rejected_reason, "stale_blacklisted_source")

        # fetch_stove_notice 命中黑名单时必须在发网前直接拦截
        opener = _MockOpener({})
        doc = fc.fetch_stove_notice("https://epic7x.com/character/zio/", opener=opener)
        self.assertEqual(doc.classification.tier, fc.SourceTier.BLOCKED_STALE)
        self.assertEqual(doc.fetch_method, "blocked")
        self.assertEqual(opener.requested_urls, [])

    def test_untrusted_summary_cannot_satisfy_primary_gate(self) -> None:
        for raw, kwargs in (
            ("summary://ai-search/1", {}),
            ("https://perplexity.ai/search/e7-blessing", {}),
            ("https://page.onstove.com/epicseven/global/view/10773265", {"is_summary": True}),
            ("", {"source_type": "ai_summary"}),
            ("https://random-blog.example.com/e7-post", {}),
        ):
            cls = fc.classify_source(raw, **kwargs)
            self.assertEqual(cls.tier, fc.SourceTier.UNTRUSTED_SUMMARY)
            self.assertTrue(cls.cannot_satisfy_primary_gate)


class TestStoveFetchAndParse(unittest.TestCase):
    def test_fetch_stove_api_json_success(self) -> None:
        payload = {
            "code": 0,
            "value": {
                "article_id": "10773265",
                "title": "6/5 (Thu) Update Content - STOVE",
                "create_datetime": "2025-06-04T09:00:00Z",
                "content": (
                    "<div><h2>Constellation of Blessing</h2>"
                    "<p>There are 6 Constellations with 5 slots each (30 slots total).</p>"
                    "<p>Reset cooldown is 7 days.</p></div>"
                ),
            },
        }
        opener = _MockOpener(
            {
                "https://api-page.onstove.com/api/v1/article/10773265": (
                    json.dumps(payload),
                    "application/json; charset=utf-8",
                )
            }
        )
        doc = fc.fetch_stove_notice("10773265", opener=opener)
        self.assertIsNone(doc.error)
        self.assertEqual(doc.fetch_method, "stove_api")
        self.assertEqual(doc.classification.tier, fc.SourceTier.PRIMARY_OFFICIAL)
        self.assertEqual(doc.url, "https://page.onstove.com/epicseven/global/view/10773265")
        self.assertEqual(doc.title, "6/5 (Thu) Update Content")
        self.assertEqual(doc.published_at, "2025-06-04T09:00:00+00:00")
        self.assertIn("6 Constellations with 5 slots each (30 slots total).", doc.raw_text)

    def test_fetch_stove_api_fail_fallback_to_html(self) -> None:
        html_doc = """
        <!doctype html>
        <html>
          <head>
            <title>Limited Drop Rate Up: Amid - STOVE</title>
            <link rel="canonical" href="https://page.onstove.com/epicseven/global/view/9990001" />
            <meta property="article:published_time" content="2025-02-12T03:00:00Z" />
            <style>.hidden { display: none; }</style>
            <script>var ignored = "should not appear";</script>
          </head>
          <body>
            <h1>Limited Drop Rate Up: Amid &amp; Sword of Autumn Eclipse</h1>
            <p>Schedule: 2025/02/13 (Thu) 03:00 ~ 2025/02/27 (Thu) 02:59 UTC</p>
            <p>This Hero is only available during the Limited Drop Rate Up event and will not be added to Covenant Summon.</p>
          </body>
        </html>
        """
        opener = _MockOpener(
            {
                "https://api-page.onstove.com/api/v1/article/9990001": urllib.error.URLError("api down"),
                "https://api.onstove.com/cwms/v3.0/article/9990001": urllib.error.URLError("cwms down"),
                "https://page.onstove.com/epicseven/global/view/9990001": (html_doc, "text/html; charset=utf-8"),
            }
        )
        doc = fc.fetch_stove_notice("9990001", opener=opener)
        self.assertIsNone(doc.error)
        self.assertEqual(doc.fetch_method, "http_html")
        self.assertEqual(doc.classification.tier, fc.SourceTier.PRIMARY_OFFICIAL)
        self.assertIn("Limited Drop Rate Up: Amid", doc.title)
        self.assertNotIn("should not appear", doc.raw_text)
        self.assertEqual(doc.published_at, "2025-02-12T03:00:00+00:00")

    def test_parse_next_data_spa_html_and_local_file_consistency(self) -> None:
        next_payload = {
            "props": {
                "pageProps": {
                    "article": {
                        "article_id": "10773265",
                        "title": "星座的祝福更新公告",
                        "create_datetime": 1749081600000,
                        "content": "<p>共包含 6 座星座，每座 5 个槽位，合计 30 槽。</p>",
                    }
                }
            }
        }
        spa_html = (
            "<html><head><link rel='canonical' href='https://page.onstove.com/epicseven/cn/view/10773265'/></head>"
            f"<body><script id='__NEXT_DATA__' type='application/json'>{json.dumps(next_payload)}</script></body></html>"
        )
        doc_inline = fc.parse_stove_html(spa_html)
        self.assertEqual(doc_inline.classification.tier, fc.SourceTier.PRIMARY_OFFICIAL)
        self.assertEqual(doc_inline.title, "星座的祝福更新公告")
        self.assertIn("30 槽", doc_inline.raw_text)

        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "notice.html")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(spa_html)
            doc_local = fc.load_local_document(p)
            self.assertEqual(doc_local.title, doc_inline.title)
            self.assertEqual(doc_local.paragraphs, doc_inline.paragraphs)
            self.assertEqual(doc_local.url, doc_inline.url)

    def test_fetch_network_error_graceful(self) -> None:
        opener = _MockOpener(
            {
                "https://api-page.onstove.com/api/v1/article/10999999": TimeoutError("timed out"),
                "https://api.onstove.com/cwms/v3.0/article/10999999": urllib.error.URLError("unreachable"),
                "https://page.onstove.com/epicseven/global/view/10999999": urllib.error.URLError("unreachable"),
            }
        )
        doc = fc.fetch_stove_notice("10999999", opener=opener)
        self.assertEqual(doc.fetch_method, "error")
        self.assertIsNotNone(doc.error)
        self.assertEqual(doc.paragraphs, [])
        card = fc.build_evidence_card(topic="网络超时测试", mode="schedule", documents=[doc], schedule_windows=[])
        self.assertEqual(card["gate_verdict"], "FAIL")
        self.assertEqual(card["summary_counts"]["fetch_errors"], 1)


class TestBannerVerification(unittest.TestCase):
    def test_limited_official_en_and_zh(self) -> None:
        en_doc = fc.document_from_text(
            "Schedule: 6/5 (Thu) 03:00 ~ 6/19 (Thu) 02:59 UTC\n"
            "The 5-Star Hero is only available during the Limited Drop Rate Up event and will not be added to Covenant Summon.",
            title="Limited Drop Rate Up: Afternoon Soak Flan & Unseen Observer",
            url="https://page.onstove.com/epicseven/global/view/10450001",
            published_at="2025-06-04T09:00:00Z",
        )
        res_en = fc.verify_banner_limited(en_doc, hero_name="午后浸泡芙兰")
        self.assertEqual(res_en["verdict"], "LIMITED")
        self.assertTrue(res_en["title_has_limited"])
        self.assertFalse(res_en["conflict"])
        self.assertGreaterEqual(len(res_en["limited_quotes"]), 2)

        zh_doc = fc.document_from_text(
            "本次召唤角色为限定英雄，活动结束后不会加入圣约召唤。",
            title="限定召唤概率UP：午后浸泡芙兰",
            url="https://page.onstove.com/epicseven/cn/view/10450002",
            published_at="2025-06-04T09:00:00Z",
        )
        res_zh = fc.verify_banner_limited(zh_doc)
        self.assertEqual(res_zh["verdict"], "LIMITED")

        card = fc.build_evidence_card(
            topic="午后浸泡芙兰限定核验",
            mode="banner",
            documents=[en_doc],
            banner_result=res_en,
        )
        self.assertEqual(card["gate_verdict"], "PASS")

    def test_covenant_non_limited_official(self) -> None:
        doc = fc.document_from_text(
            "After the Drop Rate Up ends, this Hero will be added to Covenant Summon.",
            title="Drop Rate Up: Fenris & Guardian Ice Crystals",
            url="https://page.onstove.com/epicseven/global/view/10550001",
            published_at="2025-05-01T03:00:00Z",
        )
        res = fc.verify_banner_limited(doc, hero_name="芬里斯")
        self.assertEqual(res["verdict"], "COVENANT_NON_LIMITED")
        self.assertFalse(res["title_has_limited"])
        self.assertFalse(res["conflict"])
        self.assertEqual(len(res["covenant_quotes"]), 1)

        zh_doc = fc.document_from_text(
            "该 5★ 英雄在召唤概率 UP 结束后将加入圣约召唤。",
            title="召唤概率UP：芬里斯",
            url="https://page.onstove.com/epicseven/cn/view/10550002",
        )
        res_zh = fc.verify_banner_limited(zh_doc)
        self.assertEqual(res_zh["verdict"], "COVENANT_NON_LIMITED")

    def test_contradictory_banner_signals_unconfirmed_and_fail(self) -> None:
        doc = fc.document_from_text(
            "After the event ends, this Hero will be added to Covenant Summon.",
            title="Limited Drop Rate Up: Mystery Hero",
            url="https://page.onstove.com/epicseven/global/view/10660001",
        )
        res = fc.verify_banner_limited(doc)
        self.assertEqual(res["verdict"], "UNCONFIRMED")
        self.assertTrue(res["conflict"])
        self.assertEqual(res["reason"], "contradictory_official_signals")

        card = fc.build_evidence_card(
            topic="矛盾卡池公告测试",
            mode="banner",
            documents=[doc],
            banner_result=res,
        )
        self.assertEqual(card["gate_verdict"], "FAIL")

    def test_secondhand_summary_or_blacklisted_banner_rejected(self) -> None:
        ai_summary = fc.document_from_text(
            "AI summary: Limited Drop Rate Up! Will not be added to Covenant Summon.",
            title="Limited Drop Rate Up: AI Guess",
            url="summary://ai-search/banner",
            is_summary=True,
        )
        res = fc.verify_banner_limited([ai_summary])
        self.assertEqual(res["verdict"], "UNCONFIRMED")
        self.assertEqual(res["reason"], "missing_primary_official_source")

        card = fc.build_evidence_card(
            topic="仅二手摘要卡池测试",
            mode="banner",
            documents=[ai_summary],
            banner_result=res,
        )
        self.assertEqual(card["gate_verdict"], "FAIL")
        self.assertIn("untrusted_summary_only_cannot_satisfy_primary_gate", card["gate_reasons"])

        # 即便混入官方主源，只要包含 epic7x.com 黑名单污染，门禁必须判 FAIL
        official = fc.document_from_text(
            "This Hero will be added to Covenant Summon.",
            title="Drop Rate Up: Krau",
            url="https://page.onstove.com/epicseven/global/view/10660002",
        )
        stale = fc.document_from_text(
            "Old epic7x page",
            title="Krau",
            url="https://epic7x.com/character/krau/",
        )
        res_mixed = fc.verify_banner_limited([official, stale])
        card_mixed = fc.build_evidence_card(
            topic="黑名单污染测试",
            mode="banner",
            documents=[official, stale],
            banner_result=res_mixed,
        )
        self.assertEqual(card_mixed["gate_verdict"], "FAIL")
        self.assertIn("stale_blacklisted_source_detected", card_mixed["gate_reasons"])
        self.assertEqual(len(card_mixed["rejected_sources"]), 1)
        self.assertEqual(card_mixed["rejected_sources"][0]["rejected_reason"], "stale_blacklisted_source")

    def test_p1_3_banner_hero_name_mismatch_returns_unconfirmed(self) -> None:
        doc = fc.document_from_text(
            "This Hero is only available during the Limited Drop Rate Up event and will not be added to Covenant Summon.",
            title="Limited Drop Rate Up: Amid & Sword of Autumn Eclipse",
            url="https://page.onstove.com/epicseven/global/view/10900001",
        )
        # 公告讲的是 Amid，传入无关英雄名必须严格返回 UNCONFIRMED
        res_miss = fc.verify_banner_limited(doc, hero_name="Krau")
        self.assertEqual(res_miss["verdict"], "UNCONFIRMED")
        self.assertFalse(res_miss["hero_matched"])
        self.assertEqual(res_miss["reason"], "hero_name_not_mentioned_in_official_notice")

        card_miss = fc.build_evidence_card(
            topic="英雄名不匹配拦截测试",
            mode="banner",
            documents=[doc],
            banner_result=res_miss,
        )
        self.assertEqual(card_miss["gate_verdict"], "FAIL")

        # 传入匹配英文名或别名可正常判定 LIMITED
        res_hit = fc.verify_banner_limited(doc, hero_name="雅蜜德")
        self.assertEqual(res_hit["verdict"], "LIMITED")
        self.assertTrue(res_hit["hero_matched"])

        # 多篇公告混传时仅按命中目标英雄的公告判定，不串公告
        cov_doc = fc.document_from_text(
            "After the Drop Rate Up ends, this Hero will be added to Covenant Summon.",
            title="Drop Rate Up: Krau",
            url="https://page.onstove.com/epicseven/global/view/10900002",
        )
        res_krau = fc.verify_banner_limited([doc, cov_doc], hero_name="Krau")
        self.assertEqual(res_krau["verdict"], "COVENANT_NON_LIMITED")
        self.assertTrue(res_krau["hero_matched"])


class TestScheduleWindowExtraction(unittest.TestCase):
    def test_utc_kst_zh_and_same_day_conversion_and_statuses(self) -> None:
        doc = fc.document_from_text(
            "\n".join(
                [
                    "Advent Side Story Schedule: 6/5 (Thu) 03:00 – 6/19 (Thu) 02:59 UTC",
                    "Maintenance Notice: 6/5 (Thu) 03:00 ~ 07:00 UTC",
                    "KST Event: 2025.06.05 12:00 ~ 2025.06.12 11:59 KST",
                    "中文活动时间：2025年6月20日 11:00 ~ 2025年6月27日 10:59 (北京时间)",
                    "New Year Event: 12/26 (Fri) 03:00 ~ 1/9 (Fri) 02:59 UTC",
                ]
            ),
            title="June 2025 Update Schedule",
            url="https://page.onstove.com/epicseven/global/view/10773265",
            published_at="2025-06-04T09:00:00Z",
        )

        # 参考时间设为 2025-06-18T00:00:00Z：
        # - Advent (6/5 03:00 ~ 6/19 02:59 UTC): 剩余 26.98h -> expiring_soon (<=48h)
        # - Maintenance (6/5 03:00 ~ 07:00 UTC): ended
        # - KST Event (6/5 03:00 ~ 6/12 02:59 UTC): ended
        # - 中文活动 (6/20 03:00 ~ 6/27 02:59 UTC): upcoming
        # - New Year Event (2025-12-26 ~ 2026-01-09 UTC): upcoming
        windows = fc.extract_schedule_windows(doc, reference_time="2025-06-18T00:00:00Z")
        self.assertEqual(len(windows), 5)

        advent = windows[0]
        self.assertEqual(advent["start_utc"], "2025-06-05T03:00:00+00:00")
        self.assertEqual(advent["end_utc"], "2025-06-19T02:59:00+00:00")
        self.assertEqual(advent["start_shanghai"], "2025-06-05T11:00:00+08:00")
        self.assertEqual(advent["end_shanghai"], "2025-06-19T10:59:00+08:00")
        self.assertEqual(advent["status"], "expiring_soon")
        self.assertAlmostEqual(advent["remaining_hours"], 26.98, places=2)

        maint = windows[1]
        self.assertEqual(maint["start_shanghai"], "2025-06-05T11:00:00+08:00")
        self.assertEqual(maint["end_shanghai"], "2025-06-05T15:00:00+08:00")
        self.assertEqual(maint["status"], "ended")

        kst_ev = windows[2]
        self.assertEqual(kst_ev["start_utc"], "2025-06-05T03:00:00+00:00")
        self.assertEqual(kst_ev["end_utc"], "2025-06-12T02:59:00+00:00")
        self.assertEqual(kst_ev["status"], "ended")

        zh_ev = windows[3]
        self.assertEqual(zh_ev["start_utc"], "2025-06-20T03:00:00+00:00")
        self.assertEqual(zh_ev["start_shanghai"], "2025-06-20T11:00:00+08:00")
        self.assertEqual(zh_ev["status"], "upcoming")

        ny_ev = windows[4]
        self.assertEqual(ny_ev["start_utc"], "2025-12-26T03:00:00+00:00")
        self.assertEqual(ny_ev["end_utc"], "2026-01-09T02:59:00+00:00")

        # 改参考时间为 2025-06-06T00:00:00Z，验证 active (>48h)
        windows_mid = fc.extract_schedule_windows(doc, reference_time="2025-06-06T00:00:00Z")
        self.assertEqual(windows_mid[0]["status"], "active")
        self.assertGreater(windows_mid[0]["remaining_hours"], 48.0)

    def test_p1_2_schedule_excludes_untrusted_summary_and_requires_official_window(self) -> None:
        # 1. 二手摘要含时间窗 -> extract_schedule_windows 必须跳过
        summary_doc = fc.document_from_text(
            "Advent Schedule: 6/5 (Thu) 03:00 ~ 6/19 (Thu) 02:59 UTC",
            title="AI Summary Schedule",
            url="summary://ai/schedule",
            is_summary=True,
        )
        empty_official = fc.document_from_text(
            "Welcome to Epic Seven news.",
            title="General Notice",
            url="https://page.onstove.com/epicseven/global/view/10910001",
            published_at="2025-06-04T09:00:00Z",
        )
        ws = fc.extract_schedule_windows([empty_official, summary_doc], reference_time="2025-06-06T00:00:00Z")
        self.assertEqual(ws, [])
        card_sum = fc.build_evidence_card(
            topic="二手摘要时间窗拦截测试",
            mode="schedule",
            documents=[empty_official, summary_doc],
            schedule_windows=ws,
        )
        self.assertEqual(card_sum["gate_verdict"], "FAIL")

        # 2. 仅有活跃社区时间窗而无官方主源时间窗 -> 门禁必须 FAIL
        comm_doc = fc.document_from_text(
            "Community Event: 6/5 (Thu) 03:00 ~ 6/19 (Thu) 02:59 UTC",
            title="Bahamut Schedule",
            url="https://forum.gamer.com.tw/C.php?bsn=34880&snA=77777",
            published_at="2025-06-04T09:00:00Z",
        )
        ws_comm = fc.extract_schedule_windows([empty_official, comm_doc], reference_time="2025-06-06T00:00:00Z")
        self.assertEqual(len(ws_comm), 1)
        card_comm = fc.build_evidence_card(
            topic="缺官方时间窗拦截测试",
            mode="schedule",
            documents=[empty_official, comm_doc],
            schedule_windows=ws_comm,
        )
        self.assertEqual(card_comm["gate_verdict"], "FAIL")
        self.assertIn("no_primary_official_schedule_window", card_comm["gate_reasons"])

    def test_p2_13_cross_midnight_and_same_window_distinct_labels_and_optional_regex_group(self) -> None:
        # 1. 跨午夜同日维护 (22:00 ~ 02:00 UTC) 自动 +1 天；同起止不同 label 均保留
        doc = fc.document_from_text(
            "\n".join(
                [
                    "Overnight Maintenance: 6/5 (Thu) 22:00 ~ 02:00 UTC",
                    "Drop Rate Up A: 6/5 (Thu) 03:00 ~ 6/19 (Thu) 02:59 UTC",
                    "Hunt Buff Event: 6/5 (Thu) 03:00 ~ 6/19 (Thu) 02:59 UTC",
                ]
            ),
            title="June Schedule",
            url="https://page.onstove.com/epicseven/global/view/10920001",
            published_at="2025-06-04T09:00:00Z",
        )
        ws = fc.extract_schedule_windows(doc, reference_time="2025-06-06T00:00:00Z")
        self.assertEqual(len(ws), 3)
        self.assertEqual(ws[0]["start_utc"], "2025-06-05T22:00:00+00:00")
        self.assertEqual(ws[0]["end_utc"], "2025-06-06T02:00:00+00:00")
        self.assertTrue(ws[0]["crossed_midnight"])
        labels = [w["label"] for w in ws[1:]]
        self.assertEqual(len(set(labels)), 2)

        # 2. numeric_expectation 多可选捕获组（group(1) 为 None）安全提取不抛 TypeError
        num_doc = fc.document_from_text(
            "该系统合计开放 30 个槽位。",
            title="Slot Notice",
            url="https://page.onstove.com/epicseven/cn/view/10920002",
        )
        claims = [
            {
                "claim_id": "opt_group_num",
                "description": "可选捕获组安全测试",
                "numeric_expectation": {"pattern": r"(?:(\d+)\s*座|(\d+)\s*个槽位)", "expected": 30},
            }
        ]
        res = fc.verify_premise_claims([num_doc], claims)
        self.assertEqual(res["claims"][0]["status"], "VERIFIED")


class TestPremiseVerificationConstellationBlessing(unittest.TestCase):
    def setUp(self) -> None:
        self.official_doc = fc.document_from_text(
            "\n".join(
                [
                    "星座的祝福（Constellation of Blessing）系统正式上线。",
                    "共开放 6 座祝福星座（5 个属性 Boss 星座 + 1 座通用星座），每座星座包含 5 个槽位，合计 30 槽。",
                    "每个槽位均要求编入符合指定属性与职业（Element and Class）条件的英雄。",
                    "解除或重置星座槽位后存在 7 天重置冷却时间，槽位倍率加成最高按阶梯生效。",
                ]
            ),
            title="6/5 更新内容：星座的祝福系统说明",
            url="https://page.onstove.com/epicseven/cn/view/10773265",
            published_at="2025-06-05T03:00:00Z",
        )
        self.community_doc = fc.document_from_text(
            "\n".join(
                [
                    "巴哈实测整理：星座的祝福共 6 座星座、合计 30 槽（跳过通用座为 25 槽）。",
                    "每个槽位固定限制属性与职业，替换后冷却 7 天。",
                ]
            ),
            title="【攻略】星座的祝福 6 座 30 槽机制实测",
            url="https://forum.gamer.com.tw/C.php?bsn=34880&snA=54321",
            published_at="2025-06-06T08:00:00Z",
        )

    def test_constellation_6_30_slots_verified_and_pass(self) -> None:
        claims = [
            {
                "claim_id": "blessing_constellation_count",
                "description": "星座的祝福共有 6 座星座",
                "numeric_expectation": {"pattern": r"(\d+)\s*座(?:祝福)?星座", "expected": 6},
            },
            {
                "claim_id": "blessing_total_slots",
                "description": "星座的祝福合计 30 槽",
                "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 30},
            },
            {
                "claim_id": "blessing_element_class_req",
                "description": "每槽位要求属性+职业匹配",
                "expected_keywords": ["属性", "职业"],
            },
            {
                "claim_id": "blessing_reset_cooldown",
                "description": "重置冷却时间为 7 天",
                "numeric_expectation": {"pattern": r"(\d+)\s*天", "expected": 7},
            },
        ]
        res = fc.verify_premise_claims([self.official_doc, self.community_doc], claims)
        self.assertEqual(len(res["live_screen_todo"]), 0)
        for c in res["claims"]:
            self.assertEqual(c["status"], "VERIFIED", c)
            self.assertGreaterEqual(c["official_hits"], 1)
            self.assertTrue(c["corroborated_by_community"])

        card = fc.build_evidence_card(
            topic="星座的祝福规则前提核验",
            mode="premise",
            documents=[self.official_doc, self.community_doc],
            premise_result=res,
        )
        self.assertEqual(card["gate_verdict"], "PASS")
        self.assertEqual(card["summary_counts"]["claims_verified"], 4)
        self.assertEqual(card["summary_counts"]["claims_conflict"], 0)

    def test_wrong_12_constellations_60_slots_premise_intercepted_as_conflict(self) -> None:
        bad_claims = [
            {
                "claim_id": "wrong_12_constellations",
                "description": "误传：星座的祝福共有 12 座星座",
                "numeric_expectation": {"pattern": r"(\d+)\s*座(?:祝福)?星座", "expected": 12},
            },
            {
                "claim_id": "wrong_60_slots",
                "description": "误传：星座的祝福共 60 槽",
                "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 60},
            },
        ]
        res = fc.verify_premise_claims([self.official_doc, self.community_doc], bad_claims)
        for c in res["claims"]:
            self.assertEqual(c["status"], "CONFLICT", c)
            self.assertGreaterEqual(c["conflict_hits"], 1)
            self.assertGreaterEqual(len(c["conflict_quotes"]), 1)

        card = fc.build_evidence_card(
            topic="拦截 12 星座 60 槽误传",
            mode="premise",
            documents=[self.official_doc, self.community_doc],
            premise_result=res,
        )
        self.assertEqual(card["gate_verdict"], "FAIL")
        self.assertEqual(card["summary_counts"]["claims_conflict"], 2)

    def test_auto_live_screen_todo_and_needs_live_screen_verdict(self) -> None:
        claims = [
            {
                "claim_id": "blessing_total_slots",
                "description": "星座的祝福合计 30 槽",
                "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 30},
            },
            {
                "claim_id": "current_slot_icons",
                "description": "当期具体槽位图标与属性职业排布",
                "field": "slot_icons",
            },
            {
                "claim_id": "account_mod_gem_stock",
                "description": "当前账号变换石库存与金币库存",
            },
        ]
        res = fc.verify_premise_claims([self.official_doc, self.community_doc], claims)
        by_id = {c["claim_id"]: c for c in res["claims"]}
        self.assertEqual(by_id["blessing_total_slots"]["status"], "VERIFIED")
        self.assertEqual(by_id["current_slot_icons"]["status"], "UNCONFIRMED")
        self.assertTrue(by_id["current_slot_icons"]["live_screen_only"])
        self.assertEqual(by_id["account_mod_gem_stock"]["status"], "UNCONFIRMED")
        self.assertTrue(by_id["account_mod_gem_stock"]["live_screen_only"])
        self.assertEqual(len(res["live_screen_todo"]), 2)

        card = fc.build_evidence_card(
            topic="星座祝福含实屏项核验",
            mode="premise",
            documents=[self.official_doc, self.community_doc],
            premise_result=res,
        )
        self.assertEqual(card["gate_verdict"], "NEEDS_LIVE_SCREEN")
        self.assertEqual(card["summary_counts"]["live_screen_todo"], 2)

        md = fc.render_evidence_markdown(card)
        self.assertIn("NEEDS_LIVE_SCREEN", md)
        self.assertIn("实屏待确认清单", md)
        self.assertIn("current_slot_icons", md)
        self.assertIn("account_mod_gem_stock", md)

    def test_summary_only_cannot_verify_premise(self) -> None:
        summary_doc = fc.document_from_text(
            "AI 摘要称：共 6 座星座合计 30 槽，属性与职业匹配。",
            title="AI Search Summary",
            url="summary://ai/constellation",
            is_summary=True,
        )
        claims = [
            {
                "claim_id": "blessing_total_slots",
                "description": "合计 30 槽",
                "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 30},
            }
        ]
        res = fc.verify_premise_claims([summary_doc], claims)
        self.assertEqual(res["claims"][0]["status"], "UNCONFIRMED")
        card = fc.build_evidence_card(
            topic="仅二手摘要前提测试",
            mode="premise",
            documents=[summary_doc],
            premise_result=res,
        )
        self.assertEqual(card["gate_verdict"], "FAIL")

    def test_premise_requires_community_unless_single_official_enabled(self) -> None:
        claims = [
            {
                "claim_id": "blessing_total_slots",
                "description": "合计 30 槽",
                "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 30},
            }
        ]
        res = fc.verify_premise_claims([self.official_doc], claims)
        card_default = fc.build_evidence_card(
            topic="缺少社区交叉核实",
            mode="premise",
            documents=[self.official_doc],
            premise_result=res,
        )
        self.assertEqual(card_default["gate_verdict"], "FAIL")
        self.assertIn("missing_active_community_corroboration", card_default["gate_reasons"])

        card_single = fc.build_evidence_card(
            topic="单官方硬公告模式",
            mode="premise",
            documents=[self.official_doc],
            premise_result=res,
            allow_single_official=True,
        )
        self.assertEqual(card_single["gate_verdict"], "PASS")


class TestCLIContract(unittest.TestCase):
    def test_register_subparser_and_end_to_end_cli_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            official_file = os.path.join(td, "stove_10773265.json")
            community_file = os.path.join(td, "bahamut.html")
            claims_file = os.path.join(td, "claims.json")
            out_json = os.path.join(td, "out", "card.json")
            out_md = os.path.join(td, "out", "card.md")

            with open(official_file, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "article_id": "10773265",
                        "url": "https://page.onstove.com/epicseven/cn/view/10773265",
                        "title": "星座的祝福官方公告",
                        "published_at": "2025-06-05T03:00:00Z",
                        "paragraphs": [
                            "星座的祝福共 6 座星座，每座 5 槽合计 30 槽。",
                            "每个槽位要求匹配属性与职业，冷却 7 天。",
                        ],
                    },
                    fh,
                    ensure_ascii=False,
                )

            with open(community_file, "w", encoding="utf-8") as fh:
                fh.write(
                    "<html><head>"
                    "<link rel='canonical' href='https://forum.gamer.com.tw/C.php?bsn=34880&snA=999'/>"
                    "<title>巴哈实测</title></head>"
                    "<body><p>实测确认为 6 座星座 30 槽，需匹配属性与职业。</p></body></html>"
                )

            claims_pass = [
                {
                    "claim_id": "slots_30",
                    "description": "合计 30 槽",
                    "numeric_expectation": {"pattern": r"(\d+)\s*槽", "expected": 30},
                },
                {
                    "claim_id": "elem_class",
                    "description": "属性+职业限制",
                    "expected_keywords": ["属性", "职业"],
                },
            ]
            with open(claims_file, "w", encoding="utf-8") as fh:
                json.dump(claims_pass, fh, ensure_ascii=False)

            # 1) 验证标准 register_subparser 接入父 parser
            parent = argparse.ArgumentParser()
            sub = parent.add_subparsers(dest="cmd", required=True)
            fc.register_subparser(sub)
            parsed = parent.parse_args(
                [
                    "fact-check",
                    "--topic",
                    "星座祝福离线核验",
                    "--mode",
                    "premise",
                    "--local-file",
                    official_file,
                    "--local-file",
                    community_file,
                    "--claims-json",
                    claims_file,
                    "--out-json",
                    out_json,
                    "--out-md",
                    out_md,
                    "--strict-exit",
                ]
            )
            buf = io.StringIO()
            old_stdout = sys.stdout
            try:
                sys.stdout = buf
                rc = fc.run_cli(parsed)
            finally:
                sys.stdout = old_stdout

            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(out_json))
            self.assertTrue(os.path.isfile(out_md))
            with open(out_json, "r", encoding="utf-8") as fh:
                card = json.load(fh)
            self.assertEqual(card["gate_verdict"], "PASS")

            # 2) 加入实屏项 -> strict-exit 返回 2 (NEEDS_LIVE_SCREEN)
            claims_live = claims_pass + [
                {"claim_id": "live_icons", "description": "当期具体槽位图标确认"}
            ]
            with open(claims_file, "w", encoding="utf-8") as fh:
                json.dump(claims_live, fh, ensure_ascii=False)

            buf2 = io.StringIO()
            try:
                sys.stdout = buf2
                rc2 = fc.main(
                    [
                        "--topic",
                        "含实屏项测试",
                        "--mode",
                        "premise",
                        "--local-file",
                        official_file,
                        "--local-file",
                        community_file,
                        "--claims-json",
                        claims_file,
                        "--json-out",
                        "--strict-exit",
                    ]
                )
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc2, 2)
            parsed_out = json.loads(buf2.getvalue())
            self.assertEqual(parsed_out["gate_verdict"], "NEEDS_LIVE_SCREEN")

            # 3) 仅二手摘要 -> strict-exit 返回 1 (FAIL)
            buf3 = io.StringIO()
            try:
                sys.stdout = buf3
                rc3 = fc.main(
                    [
                        "fact-check",
                        "--topic",
                        "仅摘要失败测试",
                        "--mode",
                        "premise",
                        "--summary-text",
                        "AI 说有 12 座星座 60 槽",
                        "--claims-json",
                        claims_file,
                        "--strict-exit",
                    ]
                )
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc3, 1)

    def test_cli_banner_and_schedule_modes_with_path_url_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            txt_file = os.path.join(td, "banner_notice.txt")
            with open(txt_file, "w", encoding="utf-8") as fh:
                fh.write(
                    "Limited Drop Rate Up: Sea Phantom Politis\n"
                    "Schedule: 2025/06/05 (Thu) 03:00 ~ 2025/06/19 (Thu) 02:59 UTC\n"
                    "This Hero is only available during the Limited Drop Rate Up event and will not be added to Covenant Summon.\n"
                )
            spec = f"{txt_file}|https://page.onstove.com/epicseven/global/view/10880001"
            old_stdout = sys.stdout

            # banner mode
            buf_b = io.StringIO()
            try:
                sys.stdout = buf_b
                rc_b = fc.main(
                    [
                        "fact-check",
                        "--topic",
                        "卡池离线核验",
                        "--mode",
                        "banner",
                        "--local-file",
                        spec,
                        "--json-out",
                        "--strict-exit",
                    ]
                )
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc_b, 0)
            card_b = json.loads(buf_b.getvalue())
            self.assertEqual(card_b["gate_verdict"], "PASS")
            self.assertEqual(card_b["banner_result"]["verdict"], "LIMITED")

            # schedule mode
            buf_s = io.StringIO()
            try:
                sys.stdout = buf_s
                rc_s = fc.main(
                    [
                        "fact-check",
                        "--topic",
                        "活动时间窗离线核验",
                        "--mode",
                        "schedule",
                        "--local-file",
                        spec,
                        "--reference-time",
                        "2025-06-18T00:00:00Z",
                        "--json-out",
                        "--strict-exit",
                    ]
                )
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc_s, 0)
            card_s = json.loads(buf_s.getvalue())
            self.assertEqual(card_s["gate_verdict"], "PASS")
            self.assertEqual(len(card_s["schedule_windows"]), 1)
            self.assertEqual(card_s["schedule_windows"][0]["status"], "expiring_soon")
            self.assertEqual(card_s["schedule_windows"][0]["start_shanghai"], "2025-06-05T11:00:00+08:00")


if __name__ == "__main__":
    unittest.main()
