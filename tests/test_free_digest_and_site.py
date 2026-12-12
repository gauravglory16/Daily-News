from datetime import datetime, timedelta, timezone

from src.free_digest import build_free_digest, classify_section, is_soft
from src.models import Article
from src.newsletter_generator import NewsletterRenderer, build_newsletter
from src.site_publisher import SitePublisher

NOW = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
KEYS = ["top_global", "australia", "nepal", "united_states", "world_politics", "science", "technology",
        "cybersecurity", "business", "sports", "society", "environment", "other"]


def art(title, hint="", region="World", tier=1, corr=0, domain="abc.net.au", summary="Summary text."):
    a = Article(title=title, url=f"https://{domain}/{abs(hash(title))}", source=domain, domain=domain,
                published=NOW - timedelta(hours=2), tier=tier, section_hint=hint, region_hint=region, summary=summary)
    a.corroborating = [{"source": f"Outlet {i}", "url": f"https://o{i}.com/x", "title": title} for i in range(corr)]
    return a


def test_classify_section():
    assert classify_section(art("Socceroos win World Cup qualifier", hint="australia"), KEYS) == "sports"
    assert classify_section(art("Ransomware gang leaks hospital data", hint="australia"), KEYS) == "cybersecurity"
    assert classify_section(art("RBA keeps interest rate on hold", hint="australia"), KEYS) == "australia"
    # Topical feeds keep their section
    assert classify_section(art("Google patches exploited Chrome bug", hint="cybersecurity"), KEYS) == "cybersecurity"
    # GDELT item without a hint uses its region
    assert classify_section(art("Kathmandu mayor announces new budget", region="Nepal"), KEYS) == "nepal"
    assert classify_section(art("Leaders meet for talks in Geneva", region="World"), KEYS) == "world_politics"


def test_soft_content_skipped():
    assert is_soft(art("Quiz: how well do you know this week's news?"))
    assert is_soft(art("Live updates: election night"))
    assert not is_soft(art("Parliament passes housing bill"))


def test_build_free_digest(settings):
    items = [
        art("Ceasefire agreed between warring parties after talks", region="World", corr=3, domain="bbc.co.uk"),
        art("Parliament passes Victorian housing bill", hint="australia", region="Australia"),
        art("Nepal government announces new budget", hint="nepal", region="Nepal", domain="kathmandupost.com"),
        art("NVIDIA unveils new AI chip for data centres", hint="technology", domain="theverge.com", tier=2),
        art("Quiz: this week in news", hint="australia"),
    ]
    stories, front = build_free_digest(settings, items, now=NOW)
    by_section = {s.section: s for s in stories}
    assert by_section["top_global"].headline.startswith("Ceasefire")
    assert len(by_section["top_global"].sources) == 4          # lead + 3 corroborating
    assert by_section["top_global"].verification == "Reported by 4 outlets"
    assert "australia" in by_section and "nepal" in by_section and "technology" in by_section
    assert not any("Quiz" in s.headline for s in stories)
    assert front["top_developments"][0]["headline"].startswith("Ceasefire")
    assert any(t["company"] == "NVIDIA" for t in front["technology_watch"])
    # No AI-only fields are invented
    assert all(not s.why_it_matters and not s.impact_level for s in stories)


def test_site_publisher_archive_and_pruning(settings, tmp_path):
    settings.raw["site"] = {"dir": str(tmp_path / "site"), "keep_days": 2}
    stories, front = build_free_digest(settings, [art("Parliament passes Victorian housing bill", hint="australia")],
                                       now=NOW)
    pub = SitePublisher(settings)
    renderer = NewsletterRenderer(settings)
    for day in (10, 11, 12):
        when = datetime(2026, 12, day, 7, 0, tzinfo=timezone.utc)
        nl = build_newsletter(settings, stories, front, edition=day, period=(when, when), now=when, mode="free")
        nl.archive_url = "../"
        pub.publish(nl, renderer.render_html(nl))
    site = tmp_path / "site"
    assert (site / "2026-12-12" / "index.html").exists() and (site / "2026-12-11" / "index.html").exists()
    assert not (site / "2026-12-10").exists()                   # pruned by keep_days
    index = (site / "index.html").read_text()
    assert index.index("2026-12-12/") < index.index("2026-12-11/")   # newest first
    assert (site / ".nojekyll").exists()


def test_same_event_with_different_headlines_is_merged(settings):
    items = [
        art("Senate passes funding bill to avert US government shutdown", hint="united_states",
            region="United States", corr=1, domain="npr.org"),
        art("Senate passes stopgap bill, narrowly averting government shutdown", hint="united_states",
            region="United States", domain="nytimes.com"),
        art("US Senate averts shutdown by passing short-term funding bill", hint="world_politics", domain="bbc.co.uk"),
        art("Chelsea v London City Lionesses: Women's Super League – live", hint="sports", domain="theguardian.com"),
        art("Heatwave warnings issued across every part of Australia", hint="australia", region="Australia"),
    ]
    stories, _ = build_free_digest(settings, items, now=NOW)
    senate = [s for s in stories if "Senate" in s.headline]
    assert len(senate) == 1 and len(senate[0].sources) == 4   # lead + original corroboration + 2 merged
    assert not any("– live" in s.headline for s in stories)
