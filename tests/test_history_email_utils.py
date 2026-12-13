import logging
import smtplib

import pytest

from src.config import Secrets
from src.email_sender import EmailError, SMTPSender, build_message
from src.history import RunHistory, StoryTracker
from src.models import SourceLink, Story
from src.utils import Redactor, RedactingFormatter


def test_run_history_dedup_and_edition(tmp_path):
    h = RunHistory(tmp_path / "runs.json")
    assert h.next_edition() == 1 and not h.already_sent("2026-12-12")
    h.record({"local_date": "2026-12-12", "status": "sent", "edition": 1})
    h.record({"local_date": "2026-12-12", "status": "sample_sent", "edition": 0, "sample": True})
    h.save()
    h2 = RunHistory(tmp_path / "runs.json")
    assert h2.already_sent("2026-12-12") and not h2.already_sent("2026-12-13")
    assert h2.next_edition() == 2


def _story(sid, follow="", impact="High", status="new"):
    return Story(id=sid, section="australia", headline=f"Story {sid}", country_region="", category="",
                 event_date="", event_time="", published_date="", date_note="", what_happened="What happened.",
                 background="", why_it_matters="", impacts=[], country_impact=[], what_next="", impact_level=impact,
                 impact_reason="", verification="", sources=[SourceLink("t", "https://a.com")], follow_up_of=follow,
                 what_changed="New figures released" if follow else "", story_status=status)


def test_story_tracker_follow_up_flow(tmp_path):
    t = StoryTracker(tmp_path / "tracker.json")
    t.update([_story("S01"), _story("S02", impact="Low")], "2026-12-11")
    assert len(t.open_stories) == 1                     # low impact not tracked
    tid = t.open_stories[0]["id"]
    t.update([_story("S05", follow=tid)], "2026-12-12")
    entry = t.get(tid)
    assert entry["updates"][-1]["what_changed"] == "New figures released"
    t.update([_story("S03", follow=tid, status="concluded")], "2026-12-13")
    assert t.get(tid)["status"] == "concluded" and not t.open_stories


def test_secrets_are_redacted_in_logs(monkeypatch, caplog):
    monkeypatch.setenv("SENDER_EMAIL_PASSWORD", "supersecretpw1234")
    r = Redactor()
    fmt = RedactingFormatter(r, "%(message)s")
    rec = logging.LogRecord("x", logging.INFO, "", 0, "login with %s and key sk-ant-api03-abcdefghijkl", ("supersecretpw1234",), None)
    out = fmt.format(rec)
    assert "supersecretpw1234" not in out and "sk-ant-api03" not in out


def test_build_message_has_html_text_and_attachment():
    msg = build_message(sender="a@example.com", sender_name="GDI", recipients=["b@example.com", "c@example.com"],
                        subject="S", text="plain", html="<p>html</p>", attachment=("n.html", "<p>html</p>"))
    assert msg["To"] == "b@example.com, c@example.com"
    types = [p.get_content_type() for p in msg.walk()]
    assert "text/plain" in types and "text/html" in types


def test_smtp_auth_error_is_clear_and_not_retried(settings, monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, *a, **k):
            calls.append(1)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    sender = SMTPSender(settings, Secrets(None, None, "a@gmail.com", "pw", ["b@gmail.com"], ["b@gmail.com"]))
    msg = build_message(sender="a@gmail.com", sender_name="x", recipients=["b@gmail.com"], subject="s", text="t")
    with pytest.raises(EmailError, match="App Password"):
        sender.send(msg)
    assert len(calls) == 1


def test_missing_secrets_reported(settings):
    s = Secrets(None, None, None, None, [], [])
    assert "ANTHROPIC_API_KEY" in s.missing_for_run(send_email=True)
    assert "RECIPIENT_EMAIL" in s.missing_for_email()


def test_manual_run_does_not_block_scheduled_edition(tmp_path):
    h = RunHistory(tmp_path / "runs.json")
    h.record({"local_date": "2026-12-13", "status": "published", "edition": 1, "trigger": "workflow_dispatch"})
    assert h.already_sent("2026-12-13")                          # a second manual run is skipped
    assert not h.already_sent("2026-12-13", scheduled_only=True)  # but the morning schedule still runs
    h.record({"local_date": "2026-12-13", "status": "published", "edition": 1, "trigger": "schedule"})
    assert h.already_sent("2026-12-13", scheduled_only=True)
