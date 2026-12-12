from datetime import datetime, timedelta, timezone

from src.free_digest import build_free_digest, classify_section, is_soft
from src.models import Article
from src.newsletter_generator import NewsletterRenderer, build_newsletter
from src.site_publisher import SitePublisher

NOW = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
def art(title, hint="", region="World", tier=1, corr=0, domain="abc.net.au", summary="Summary text.", image=""):
    a = Article(title=title, url=f"https://{domain}/{abs(hash(title))}", source=domain, domain=domain,
                published=NOW - timedelta(hours=2), tier=tier, topic_hint=hint, region_hint=region, summary=summary,
                image=image)
    a.corroborating = [{"source": f"Outlet {i}", "url": f"https://o{i}.com/x", "title": title} for i in range(corr)]
    return a


def test_classify_section(settings):
    def c(*a, **k):
        return classify_section(art(*a, **k), settings)
    assert c("Socceroos win World Cup qualifier", region="Australia") == "australia_sports"
    assert c("Ransomware gang leaks hospital data", region="Australia") == "australia_science"
    assert c("RBA keeps interest rate on hold", region="Australia") == "australia_economy"
    assert c("Liberal candidate wins Sunbury in Victorian election", region="Australia") == "australia_politics"
    assert c("Cyclists honour man killed in Canberra crash", region="Australia") == "australia_society"
    # Topical feeds keep their topic
    assert c("Google patches exploited Chrome bug", hint="science", region="World") == "world_science"
    # A world feed's story about a focus country moves to that country
    assert c("Kathmandu mayor announces new budget", region="World") == "nepal_politics"
    assert c("Trump signs executive order on tariffs", region="World") == "united_states_economy"
    assert c("Leaders meet for talks in Geneva", region="World") == "world_society"
    assert c("Israeli strikes kill 10 in Gaza", region="World") == "world_politics"
    # "us" the pronoun is not the United States
    assert c("Scientists tell us the ocean is warming fast", region="World") == "world_science"


def test_soft_content_skipped():
    assert is_soft(art("Quiz: how well do you know this week's news?"))
    assert is_soft(art("Live updates: election night"))
    assert not is_soft(art("Parliament passes housing bill"))


def test_build_free_digest(settings):
    items = [
        art("Ceasefire agreed between warring parties after talks", region="World", corr=3, domain="bbc.co.uk",
            image="https://ichef.bbci.co.uk/x.jpg"),
        art("Parliament passes Victorian housing bill", region="Australia"),
        art("Nepal government announces new budget", region="Nepal", domain="kathmandupost.com"),
        art("NVIDIA unveils new AI chip for data centres", hint="science", domain="theverge.com", tier=2, corr=1),
        art("Quiz: this week in news", region="Australia"),
        art("Minor blog post nobody else covered", region="World", tier=3, domain="tiny.blog", summary=""),
    ]
    stories, front = build_free_digest(settings, items, now=NOW)
    by_section = {s.section: s for s in stories}
    world = by_section["world_politics"]
    assert world.headline.startswith("Ceasefire") and len(world.sources) == 4
    assert world.verification == "Reported by 4 outlets" and world.image.endswith("x.jpg")
    assert set(by_section) == {"world_politics", "australia_politics", "nepal_politics", "world_science"}
    assert not any("Quiz" in s.headline or "Minor blog" in s.headline for s in stories)   # soft / below min score
    assert front["top_developments"][0]["headline"].startswith("Ceasefire")
    assert any(t["company"] == "NVIDIA" for t in front["technology_watch"])
    assert all(not s.why_it_matters and not s.impact_level for s in stories)
    # Country blocks render in the configured order
    nl = build_newsletter(settings, stories, front, edition=1, period=(NOW, NOW), now=NOW, mode="free")
    assert [c["key"] for c in nl.countries] == ["australia", "nepal", "world"]
    html = NewsletterRenderer(settings).render_html(nl)
    assert 'id="country-nepal"' in html and 'src="https://ichef.bbci.co.uk/x.jpg"' in html


def test_section_limits_keep_only_most_important(settings):
    items = [art(f"Parliament debates bill number {i} on housing policy reform {chr(65 + i) * 3}",
                 region="Australia", corr=i % 3) for i in range(8)]
    for i, a in enumerate(items):
        a.title = f"{['Senate','Premier','Treasurer','Opposition','Minister','Council','Greens','Labor'][i]} " \
                  f"{['housing','budget','visa','energy','schools','hospitals','transport','water'][i]} plan announced"
    stories, _ = build_free_digest(settings, items, now=NOW)
    au = [s for s in stories if s.section == "australia_politics"]
    assert len(au) == settings.section("australia_politics")["target_max"] == 3
    assert all(len(s.sources) >= 2 for s in au[:2])           # the widely-reported ones win


def test_site_publisher_archive_and_pruning(settings, tmp_path):
    settings.raw["site"] = {"dir": str(tmp_path / "site"), "keep_days": 2}
    stories, front = build_free_digest(settings, [art("Parliament passes Victorian housing bill", region="Australia")],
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
        art("Senate passes funding bill to avert US government shutdown", region="United States", corr=1,
            domain="npr.org"),
        art("Senate passes stopgap bill, narrowly averting government shutdown", region="United States",
            domain="nytimes.com"),
        art("US Senate averts shutdown by passing short-term funding bill", domain="bbc.co.uk"),
        art("Chelsea v London City Lionesses: Women's Super League – live", hint="sports", domain="theguardian.com"),
    ]
    stories, _ = build_free_digest(settings, items, now=NOW)
    senate = [s for s in stories if "Senate" in s.headline]
    assert len(senate) == 1 and len(senate[0].sources) == 4
    assert not any("– live" in s.headline for s in stories)


def test_feed_image_extraction():
    import feedparser
    from src.news_collector import entry_image, safe_image
    xml = """<rss xmlns:media="http://search.yahoo.com/mrss/" version="2.0"><channel>
      <item><title>a</title><link>https://x.com/a</link><media:content url="https://img.x.com/a.jpg" medium="image"/></item>
      <item><title>b</title><link>https://x.com/b</link><description>&lt;img src="https://img.x.com/b.png"&gt; text</description></item>
      <item><title>c</title><link>https://x.com/c</link><enclosure url="http://insecure.com/c.jpg" type="image/jpeg"/></item>
    </channel></rss>"""
    entries = feedparser.parse(xml).entries
    assert entry_image(entries[0]) == "https://img.x.com/a.jpg"
    assert entry_image(entries[1]) == "https://img.x.com/b.png"
    assert entry_image(entries[2]) == ""                      # http images are not used on an https site
    assert safe_image("https://x.com/pixel.gif") == ""


def test_og_image():
    from src.article_fetcher import find_og_image
    head = '<head><meta property="og:image" content="/img/hero.jpg"></head>'
    assert find_og_image(head, "https://news.example.com/story") == "https://news.example.com/img/hero.jpg"


def test_national_outlets_foreign_news_goes_to_world(settings):
    def c(*a, **k):
        return classify_section(art(*a, **k), settings)
    assert c("Kyiv car bomb kills general, 25 people dead", region="Nepal") == "world_politics"
    assert c("Around 700 injured, others killed in Serbian defence facility blast", region="Nepal").startswith("world_")
    assert c("Nepal defeat Jersey by three wickets", region="Nepal") == "nepal_sports"
    assert c("Election Commission for May local polls, says March deadline not feasible", region="Nepal") == "nepal_politics"
    assert c("Trump, Putin and Zelenskyy agree to Ukraine holiday ceasefire", hint="economy", region="United States") \
        == "united_states_politics"


def test_opinion_columns_skipped():
    assert is_soft(art("The RBA was once required to ensure jobs for all – what happened? | Owen Bennett"))


def test_serbian_blast_variants_merge():
    from src.free_digest import keywords, same_story
    a = keywords("Seven dead and 1,300 injured after huge blasts at Serbian explosives factory")
    assert same_story(a, keywords("Hundreds injured as Serbian arms factory rocked by explosions"))
    assert same_story(a, keywords("Around 700 injured, others killed in Serbian defence facility blast"))
    assert not same_story(keywords("Senate passes funding bill"), keywords("Serbian factory blast injures hundreds"))
