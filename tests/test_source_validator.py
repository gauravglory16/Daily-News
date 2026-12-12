from src.models import SourceLink, Story
from src.source_validator import SourceValidator, classify_status, is_valid_url


def test_is_valid_url():
    assert is_valid_url("https://www.abc.net.au/news/x")
    assert not is_valid_url("javascript:alert(1)")
    assert not is_valid_url("ftp://example.com/x")
    assert not is_valid_url("http://localhost/x")
    assert not is_valid_url("http://10.0.0.1/x")
    assert not is_valid_url("https://user:pw@example.com/")
    assert not is_valid_url("https://t.co/abc", blocked_domains=["t.co"])


def test_classify_status():
    assert classify_status(200) == "ok"
    assert classify_status(301) == "ok"
    assert classify_status(403) == "restricted"   # paywall / bot block - keep
    assert classify_status(404) == "broken"
    assert classify_status(503) == "unchecked"


def _story(urls):
    return Story(id="S01", section="australia", headline="h", country_region="", category="", event_date="",
                 event_time="", published_date="", date_note="", what_happened="", background="",
                 why_it_matters="", impacts=[], country_impact=[], what_next="", impact_level="Low",
                 impact_reason="", verification="", sources=[SourceLink(title=u, url=u) for u in urls])


def test_drops_broken_links_and_stories_without_links(settings, monkeypatch):
    v = SourceValidator(settings)
    status = {"https://good.com/a": "ok", "https://dead.com/b": "broken", "https://pay.com/c": "restricted"}
    monkeypatch.setattr(v, "check_url", lambda url: status[url])
    kept, notes = v.validate_stories([_story(["https://good.com/a", "https://dead.com/b"]),
                                      _story(["https://dead.com/b"]),
                                      _story(["https://pay.com/c"])])
    assert len(kept) == 2
    assert [l.url for l in kept[0].sources] == ["https://good.com/a"]
    assert kept[1].sources[0].status == "restricted"
    assert len(notes) == 1
