from datetime import datetime, timedelta, timezone

from src.models import Article
from src.news_deduplicator import Deduplicator, canonical_url, normalise_title

NOW = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
SINCE = NOW - timedelta(hours=24)


def art(title, url, tier=2, hours_ago=1, domain=None, source="Src"):
    return Article(title=title, url=url, source=source, domain=domain or url.split("/")[2],
                   published=NOW - timedelta(hours=hours_ago), tier=tier)


def test_canonical_url_strips_tracking():
    a = canonical_url("http://www.Example.com/news/story/?utm_source=x&id=5&fbclid=abc#frag")
    assert a == "https://example.com/news/story?id=5"


def test_normalise_title_removes_publisher_suffix():
    assert normalise_title("RBA holds rates steady - ABC News") == "rba holds rates steady"


def test_removes_exact_and_near_duplicates_keeping_best_tier():
    items = [
        art("Reserve Bank holds cash rate at 3.6 per cent", "https://smallsite.com/a", tier=3, domain="smallsite.com"),
        art("Reserve Bank holds cash rate at 3.6 per cent - ABC News", "https://abc.net.au/news/1", tier=1),
        art("Reserve Bank holds cash rate at 3.6 per cent", "https://abc.net.au/news/1?utm_source=rss", tier=1),
        art("Nepal parliament passes budget", "https://kathmandupost.com/x", tier=1),
    ]
    out = Deduplicator(86).run(items, SINCE)
    assert len(out) == 2
    rba = next(a for a in out if "Reserve" in a.title)
    assert rba.domain == "abc.net.au"
    assert rba.corroborating and rba.corroborating[0]["url"] == "https://smallsite.com/a"


def test_drops_outdated_and_previously_sent():
    items = [
        art("Old story about something important", "https://bbc.co.uk/old", hours_ago=30),
        art("Already sent story about the budget", "https://bbc.co.uk/sent"),
        art("Same headline as one sent last week exactly", "https://bbc.co.uk/new-url"),
        art("Fresh story about climate summit outcome", "https://bbc.co.uk/fresh"),
    ]
    out = Deduplicator().run(items, SINCE, sent_urls={canonical_url("https://bbc.co.uk/sent")},
                             sent_titles=["Same headline as one sent last week exactly"])
    assert [a.url for a in out] == ["https://bbc.co.uk/fresh"]


def test_undated_kept_unless_required():
    a = Article(title="Undated story from an official feed", url="https://rba.gov.au/x", source="RBA",
                domain="rba.gov.au", published=None)
    assert len(Deduplicator(require_date=False).run([a], SINCE)) == 1
    assert len(Deduplicator(require_date=True).run([a], SINCE)) == 0
