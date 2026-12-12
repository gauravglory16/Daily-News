import argparse
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src import main as main_mod
from src.config import Secrets
from src.news_collector import CollectionReport
from src.providers.base import AIError
from tests.test_pipeline import FakeAI


def _args(**kw):
    base = dict(dry_run=False, force=False, sample=False, check_feeds=False, lookback_hours=None)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def wired(settings, monkeypatch):
    from src.models import Article
    now = datetime.now(timezone.utc)
    a1 = Article(title="RBA holds cash rate", url="https://www.abc.net.au/news/rba", source="ABC", domain="abc.net.au",
                 published=now - timedelta(hours=2), tier=1, topic_hint="australia")
    a2 = Article(title="Nepal budget passes", url="https://kathmandupost.com/budget", source="KP",
                 domain="kathmandupost.com", published=now - timedelta(hours=3), tier=1, topic_hint="nepal")
    monkeypatch.setattr(main_mod, "collect_all", lambda s, sec, since: ([a1, a2], CollectionReport(ok={"f": 2})))
    settings.raw["fetching"]["enabled"] = False
    settings.raw["layout"]["show_images"] = False
    settings.raw["ai"]["enabled"] = True
    settings.raw["delivery"] = {"publish_site": True, "send_email": True}
    settings.raw["site"] = {"dir": str(settings.path("history.run_history_file").parent / "site"), "keep_days": 0}
    settings.raw["validation"]["check_links"] = False
    fake = FakeAI(settings)
    orig = fake.generate_json

    def patched(**kw):
        return json.loads(json.dumps(orig(**kw)).replace("__A1__", a1.id).replace("__A2__", a2.id))

    fake.generate_json = patched
    monkeypatch.setattr(main_mod, "get_provider", lambda s, k: fake)
    sent = []
    monkeypatch.setattr(main_mod, "send_newsletter", lambda *a: sent.append(a[3]))
    alerts = []
    monkeypatch.setattr(main_mod, "send_failure_alert", lambda *a: alerts.append(a))
    secrets = Secrets("sk-ant-test", None, "a@gmail.com", "pw", ["b@gmail.com"], ["b@gmail.com"])
    return settings, secrets, sent, alerts


def test_full_run_sends_once_and_records_history(wired):
    settings, secrets, sent, _ = wired
    run = {}
    assert main_mod.run_pipeline(settings, secrets, _args(), run) == 0
    assert run["status"] == "published" and run["mode"] == "ai"
    assert len(sent) == 1 and sent[0].story_count == 2
    hist = main_mod.RunHistory(settings.path("history.run_history_file"))
    hist.record(run)
    hist.save()
    # Second run the same day is skipped (no duplicate newsletter)
    run2 = {}
    main_mod.run_pipeline(settings, secrets, _args(), run2)
    assert run2["status"] == "skipped_already_sent" and len(sent) == 1
    # Previously sent articles are not reused
    processed = json.loads(settings.path("history.processed_articles_file").read_text())
    assert len(processed["articles"]) == 2


def test_dry_run_does_not_send(wired):
    settings, secrets, sent, _ = wired
    run = {}
    main_mod.run_pipeline(settings, secrets, _args(dry_run=True), run)
    assert run["status"] == "dry_run" and not sent


def test_ai_outage_sends_labelled_fallback_and_alerts(wired, monkeypatch):
    settings, secrets, sent, alerts = wired

    class Down(FakeAI):
        def generate_json(self, **kw):
            raise AIError("API down")

    monkeypatch.setattr(main_mod, "get_provider", lambda s, k: Down(settings))
    run = {}
    main_mod.run_pipeline(settings, secrets, _args(), run)
    assert run["status"] == "published_fallback" and run["mode"] == "free" and len(sent) == 1
    assert "AI analysis was unavailable" in sent[0].notices[0]
    assert sent[0].mode == "free"
    assert alerts


def test_missing_api_key_fails(wired):
    settings, _, _, _ = wired
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        main_mod.run_pipeline(settings, Secrets(None, None, "a", "b", ["c"], ["c"]), _args(), {})


def test_free_mode_needs_no_secrets_and_publishes_dated_page(wired, monkeypatch):
    settings, _, sent, _ = wired
    settings.raw["ai"]["enabled"] = False
    settings.raw["delivery"]["send_email"] = False
    monkeypatch.setattr(main_mod, "get_provider", lambda s, k: pytest.fail("AI must not be called in free mode"))
    run = {}
    assert main_mod.run_pipeline(settings, Secrets(None, None, None, None, [], []), _args(), run) == 0
    assert run["status"] == "published" and run["mode"] == "free" and not sent
    site = settings.root / settings.get("site.dir")
    page = site / run["local_date"] / "index.html"
    html = page.read_text()
    assert "assembled automatically without AI" in html and 'href="../"' in html
    index = (site / "index.html").read_text()
    assert f'href="{run["local_date"]}/"' in index


def test_anthropic_provider_request_shape(settings, monkeypatch):
    from src.providers import anthropic_provider as ap

    captured = {}
    message = SimpleNamespace(
        model="claude-opus-5-5", stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"stories": []}')],
        usage=SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0))

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return message

    settings.raw["ai"]["fallbacks"] = "default"
    settings.raw["ai"]["stages"]["selection"]["model"] = "claude-opus-5-5"
    provider = ap.AnthropicProvider(settings, "sk-ant-test")
    monkeypatch.setattr(provider.client.beta.messages, "stream", lambda **kw: captured.update(kw) or Stream())
    out = provider.generate_json(stage="selection", system="sys", user="u", schema={"type": "object"})
    assert out == {"stories": []}
    assert captured["model"] == "claude-opus-5-5"
    assert captured["thinking"] == {"type": "adaptive"}
    assert captured["output_config"]["format"]["type"] == "json_schema"
    assert captured["fallbacks"] == "default" and captured["betas"] == [ap.FALLBACK_BETA]
    assert "temperature" not in captured
    assert provider.usage.calls == 1


def test_haiku_default_sends_no_fallbacks(settings, monkeypatch):
    from src.providers import anthropic_provider as ap
    captured = {}
    message = SimpleNamespace(model="claude-haiku-5-5", stop_reason="end_turn",
                              content=[SimpleNamespace(type="text", text="{}")],
                              usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return message

    provider = ap.AnthropicProvider(settings, "k")
    monkeypatch.setattr(provider.client.beta.messages, "stream", lambda **kw: captured.update(kw) or Stream())
    provider.generate_json(stage="writing", system="s", user="u", schema={})
    assert captured["model"] == "claude-haiku-5-5" and "fallbacks" not in captured and "betas" not in captured


def test_refusal_raises(settings, monkeypatch):
    from src.providers import anthropic_provider as ap
    from src.providers.base import AIRefusal
    msg = SimpleNamespace(model="m", stop_reason="refusal", content=[], stop_details=SimpleNamespace(category=None),
                          usage=SimpleNamespace(input_tokens=1, output_tokens=0))

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return msg

    provider = ap.AnthropicProvider(settings, "k")
    monkeypatch.setattr(provider.client.beta.messages, "stream", lambda **kw: Stream())
    with pytest.raises(AIRefusal):
        provider.generate_json(stage="selection", system="s", user="u", schema={})


def test_forced_redo_reuses_articles_and_edition_number(wired):
    settings, secrets, sent, _ = wired
    settings.raw["delivery"]["send_email"] = False
    settings.raw["ai"]["enabled"] = False
    first = {}
    main_mod.run_pipeline(settings, secrets, _args(), first)
    hist = main_mod.RunHistory(settings.path("history.run_history_file"))
    hist.record(first)
    hist.save()
    redo = {}
    main_mod.run_pipeline(settings, secrets, _args(force=True), redo)
    assert redo["status"] == "published" and redo["edition"] == first["edition"]
    assert redo["stories"] == first["stories"]
