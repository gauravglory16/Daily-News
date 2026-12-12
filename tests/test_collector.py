from datetime import datetime, timezone
from pathlib import Path

import feedparser

from src.config import Secrets
from src.news_collector import GDELTSource, RSSSource, clean_text

FIXTURE = Path(__file__).parent / "fixtures" / "sample_feed.xml"
SINCE = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)


def secrets():
    return Secrets(None, None, None, None, [], [])


def test_clean_text():
    assert clean_text("<p>A &amp; B</p>  <br> C") == "A & B C"


def test_rss_parsing_and_filtering(settings, monkeypatch):
    src = RSSSource(settings, secrets())
    monkeypatch.setattr(src, "_fetch", lambda url: FIXTURE.read_bytes())
    feed = {"name": "ABC Test", "url": "https://x", "region": "Australia", "section": "australia"}
    items, error = src._collect_feed(feed, SINCE)
    assert error is None
    assert len(items) == 1
    a = items[0]
    assert a.title == "Test: Parliament passes budget bill"
    assert a.summary == "The bill passed 80-60."
    assert a.domain == "abc.net.au" and a.tier == 1
    assert a.published == datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)


def test_failing_feed_is_reported_not_raised(settings, monkeypatch):
    src = RSSSource(settings, secrets())

    def boom(url):
        raise ConnectionError("network down")

    monkeypatch.setattr(src, "_fetch", boom)
    items, error = src._collect_feed({"name": "Bad", "url": "https://bad"}, SINCE)
    assert items == [] and "network down" in error


def test_gdelt_item_parsing(settings):
    src = GDELTSource(settings, secrets())
    a = src.item_to_article({"url": "https://www.reuters.com/world/x", "title": "World leaders meet",
                             "seendate": "20261211T101500Z", "domain": "reuters.com", "language": "English"}, "World")
    assert a.published == datetime(2026, 12, 11, 10, 15, tzinfo=timezone.utc)
    assert a.tier == 1 and a.language == "en"
