"""End-to-end test of analysis -> render with a fake AI provider (no network)."""

from datetime import datetime, timedelta, timezone

from src.models import Article
from src.news_analyser import NewsAnalyser
from src.newsletter_generator import NewsletterRenderer, build_newsletter
from src.providers.base import AIProvider

NOW = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)


class FakeAI(AIProvider):
    name = "fake"

    def __init__(self, settings):
        super().__init__(settings, "x")
        self.calls = []

    def generate_json(self, *, stage, system, user, schema):
        self.calls.append(stage)
        if stage == "selection":
            return {"stories": [
                {"section": "australia_economy", "article_ids": ["__A1__", "NOT_REAL"], "working_headline": "RBA holds",
                 "importance": 8, "follow_up_of": "bogus", "reason": "rates"},
                {"section": "nepal_politics", "article_ids": ["__A2__"], "working_headline": "Nepal budget",
                 "importance": 6, "follow_up_of": "", "reason": "budget"},
                # duplicate lead article in another section -> must be dropped
                {"section": "world_politics", "article_ids": ["__A1__"], "working_headline": "dup",
                 "importance": 9, "follow_up_of": "", "reason": "dup"},
                {"section": "world_sports", "article_ids": ["INVENTED"], "working_headline": "fake",
                 "importance": 5, "follow_up_of": "", "reason": "x"},
            ]}
        if stage == "writing":
            sid = "S01" if "RBA holds" in user else "S02"
            ref = "__A1__" if sid == "S01" else "__A2__"
            return {"stories": [{
                "story_id": sid, "include": True, "exclusion_reason": "", "headline": f"Headline {sid}",
                "country_region": "Australia", "event_date": "2026-12-11", "event_time": "", "published_date": "2026-12-11",
                "date_note": "", "what_happened": "Something happened. It was big. Very big. More detail here.",
                "background": "bg", "why_it_matters": "matters", "impacts": [{"area": "Economy & markets", "text": "x"}],
                "country_impact": [], "what_next": "next", "impact_level": "High", "impact_reason": "r",
                "verification": "Official announcement", "story_status": "new", "what_changed": "",
                "key_figures": [{"label": "Cash rate", "value": "3.60%", "as_of": "2026-12-11", "source_ref": ref},
                                {"label": "Invented", "value": "99%", "as_of": "", "source_ref": "https://evil.example"}],
                "source_refs": [ref, "https://made-up-url.com/fake"],
            }]}
        if stage == "editorial":
            return {"executive_summary": "Summary.", "top_developments": [{"story_id": "S01", "why_it_matters": "x"},
                                                                       {"story_id": "S99", "why_it_matters": "bad"}],
                    "biggest_issue": {"title": "Rates", "explanation": "e", "story_id": "S01"},
                    "what_to_watch": [], "upcoming_events": [{"date": "Feb 2027", "event": "Meeting", "story_id": "S01"}],
                    "technology_watch": [], "key_statistics": [{"figure_id": "S01-F1", "context": "held"},
                                                               {"figure_id": "S01-F9", "context": "fake"}]}
        raise AssertionError(stage)


def make_articles():
    a1 = Article(title="RBA holds cash rate", url="https://www.abc.net.au/news/rba", source="ABC", domain="abc.net.au",
                 published=NOW - timedelta(hours=2), tier=1, summary="The RBA held.")
    a2 = Article(title="Nepal budget passes", url="https://kathmandupost.com/budget", source="Kathmandu Post",
                 domain="kathmandupost.com", published=NOW - timedelta(hours=3), tier=1)
    return a1, a2


def test_pipeline_never_uses_invented_ids_or_urls(settings):
    a1, a2 = make_articles()
    ai = FakeAI(settings)
    # Patch the fake to use the real article ids
    original = ai.generate_json

    def patched(**kw):
        out = original(**kw)
        import json
        text = json.dumps(out).replace("__A1__", a1.id).replace("__A2__", a2.id)
        return json.loads(text)

    ai.generate_json = patched
    analyser = NewsAnalyser(settings, ai)
    selected = analyser.select([a1, a2], (NOW - timedelta(hours=24), NOW), [])
    assert [s.section for s in selected] == ["australia_economy", "nepal_politics"]  # dup + invented dropped
    assert selected[0].article_ids == [a1.id] and selected[0].follow_up_of == ""

    stories = analyser.write(selected, {a1.id: a1, a2.id: a2}, {}, "2026-12-12")
    assert len(stories) == 2
    urls = [l.url for s in stories for l in s.sources]
    assert urls == [a1.url, a2.url]                     # made-up URL ignored
    assert [f["label"] for f in stories[0].key_figures] == ["Cash rate"]

    editorial = analyser.editorial(stories)
    assert [t["story_id"] for t in editorial["top_developments"]] == ["S01"]
    assert len(editorial["key_statistics"]) == 1
    assert editorial["upcoming_events"][0]["anchor"] == "story-S01"

    nl = build_newsletter(settings, stories, editorial, edition=7, period=(NOW - timedelta(hours=24), NOW), now=NOW)
    renderer = NewsletterRenderer(settings)
    html = renderer.render_html(nl)
    assert "GLOBAL DAILY INTELLIGENCE" in html and "Edition <b>#7</b>" in html
    assert a1.url in html and "made-up-url" not in html and "evil.example" not in html
    assert 'href="#sec-australia_economy"' in html and 'id="story-S01"' in html
    text = renderer.render_text(nl)
    assert "Headline S01" in text and a2.url in text
    assert renderer.subject(nl).endswith("Edition #7")


def test_writer_can_exclude_story(settings):
    a1, _ = make_articles()

    class Excluder(FakeAI):
        def generate_json(self, *, stage, system, user, schema):
            return {"stories": [{**{k: "" for k in ("headline", "country_region", "event_date", "event_time",
                                                     "published_date", "date_note", "what_happened", "background",
                                                     "why_it_matters", "what_next", "impact_reason", "what_changed")},
                                 "story_id": "S01", "include": False, "exclusion_reason": "thin",
                                 "impacts": [], "country_impact": [], "impact_level": "Low",
                                 "verification": "Single-source report", "story_status": "new",
                                 "key_figures": [], "source_refs": []}]}

    from src.news_analyser import SelectedStory
    sel = [SelectedStory(id="S01", section="australia_economy", article_ids=[a1.id], working_headline="x", importance=5)]
    assert NewsAnalyser(settings, Excluder(settings)).write(sel, {a1.id: a1}, {}, "2026-12-12") == []


def test_html_escapes_untrusted_text(settings):
    a1, _ = make_articles()
    from src.models import SourceLink, Story
    s = Story(id="S01", section="australia_politics", headline="<script>alert(1)</script>", country_region="", category="Australia",
              event_date="", event_time="", published_date="", date_note="", what_happened="", background="",
              why_it_matters="", impacts=[], country_impact=[], what_next="", impact_level="Low", impact_reason="",
              verification="", sources=[SourceLink(title="t", url=a1.url)])
    nl = build_newsletter(settings, [s], {}, edition=1, period=(NOW, NOW), now=NOW)
    html = NewsletterRenderer(settings).render_html(nl)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_sample_newsletter_renders(settings):
    from src.main import load_sample_newsletter
    nl = load_sample_newsletter(settings, edition=0)
    html = NewsletterRenderer(settings).render_html(nl)
    assert "SAMPLE EDITION - FICTIONAL CONTENT" in html
    assert nl.story_count >= 10
    assert all(l.url.startswith("https://example.com/") for s in nl.all_stories() for l in s.sources)
