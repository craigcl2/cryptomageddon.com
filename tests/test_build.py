"""Tests for build.py. Run with: python3 -m unittest discover -s tests -v"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402

UTC = dt.timezone.utc
FEED = {"id": "t", "name": "Test"}
NOW = dt.datetime(2026, 12, 2, 23, 30, tzinfo=UTC)


class ParseTests(unittest.TestCase):
    def test_rss_item(self):
        xml = b"""<rss version="2.0"><channel><item>
          <title>ML-KEM &amp; friends</title><link>https://example.com/a?utm_source=x&amp;id=3</link>
          <pubDate>Tue, 01 Dec 2026 01:04:14 GMT</pubDate></item></channel></rss>"""
        [item] = build.parse_feed(xml, FEED)
        self.assertEqual(item["title"], "ML-KEM & friends")
        self.assertEqual(item["link"], "https://example.com/a?id=3")  # tracking param removed
        self.assertEqual(item["date"], dt.datetime(2026, 12, 1, 1, 4, 14, tzinfo=UTC))

    def test_atom_entry_prefers_alternate_link(self):
        xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Q-Day</title>
          <link rel="self" href="https://example.com/self"/>
          <link rel="alternate" href="https://example.com/post"/>
          <published>2026-12-02T10:00:00Z</published></entry></feed>"""
        [item] = build.parse_feed(xml, FEED)
        self.assertEqual(item["link"], "https://example.com/post")

    def test_unsafe_links_and_missing_dates_are_dropped(self):
        xml = b"""<rss><channel>
          <item><title>x</title><link>javascript:alert(1)</link><pubDate>Tue, 01 Dec 2026 01:00:00 GMT</pubDate></item>
          <item><title>y</title><link>https://example.com/y</link></item>
        </channel></rss>"""
        self.assertEqual(build.parse_feed(xml, FEED), [])


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.m = build.make_matcher(["quantum", "Q-Day", "ML-KEM", "HQC"])

    def test_matches_whole_terms(self):
        self.assertTrue(self.m.search("Post-quantum migration"))
        self.assertTrue(self.m.search("When is q-day?"))
        self.assertTrue(self.m.search("ML-KEM rollout"))

    def test_ignores_partial_words(self):
        self.assertFalse(self.m.search("HQCX token launches"))
        self.assertFalse(self.m.search("Ransomware hits a printer company"))


class SelectTests(unittest.TestCase):
    def item(self, title, link, days_ago, feed="a"):
        return {"title": title, "link": link, "date": NOW - dt.timedelta(days=days_ago),
                "summary": "", "source": feed, "feed_id": feed}

    def test_dedupe_keeps_earliest_copy(self):
        items = [self.item("Big news", "https://a.com/1", 1, "late"),
                 self.item("Big news!", "https://b.com/2", 2, "early")]
        [kept] = build.dedupe(items)
        self.assertEqual(kept["feed_id"], "early")

    def test_age_and_per_feed_caps(self):
        items = [self.item(f"t{i}", f"https://a.com/{i}", i) for i in range(10)]
        items.append(self.item("old", "https://a.com/old", 90))
        out = build.select(items, NOW, max_age_days=45, max_items=60, max_per_feed=3)
        self.assertEqual([i["title"] for i in out], ["t0", "t1", "t2"])


class RenderTests(unittest.TestCase):
    def test_headline_text_is_escaped(self):
        it = {"title": '<script>alert("x")</script>', "link": "https://e.com/?a=1&b=2",
              "date": NOW, "summary": "", "source": "<b>S</b>", "feed_id": "x"}
        out = build.render_headlines([it], NOW)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("a=1&amp;b=2", out)
        self.assertNotIn("<b>S</b>", out)

    def test_offline_build_writes_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "site"
            result = build.build(out, NOW, offline=True, max_age_days=400)
            self.assertGreater(result["items"], 0)
            page = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("NSA urges faster post-quantum shift", page)
            self.assertNotIn("about ransomware", page)  # dropped by the keyword filter
            self.assertNotIn("${", page)               # every placeholder filled
            for name in ("feed.xml", "sitemap.xml", "robots.txt", "_headers", "favicon.svg"):
                self.assertTrue((out / name).exists(), name)


if __name__ == "__main__":
    unittest.main()
