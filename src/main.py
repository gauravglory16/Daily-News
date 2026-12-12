"""Global Daily Intelligence - pipeline entry point.

    python -m src.main                 # full run: collect, analyse, email
    python -m src.main --dry-run       # everything except sending; HTML saved to output/
    python -m src.main --force         # send even if today's edition was already sent
    python -m src.main --sample        # render (and send, unless --dry-run) the fictional sample
    python -m src.main --check-feeds   # report which RSS feeds work

The workflow passes options as environment variables (DRY_RUN, FORCE_SEND,
SAMPLE, LOOKBACK_HOURS) so user input is never interpolated into shell code.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .article_fetcher import ArticleFetcher
from .config import Secrets, Settings, load_settings
from .email_sender import build_message, get_sender
from .history import ProcessedArticles, RunHistory, StoryTracker
from .models import Newsletter, SourceLink, Story
from .news_analyser import NewsAnalyser, build_fallback_digest
from .news_collector import check_feeds, collect_all
from .news_deduplicator import Deduplicator
from .newsletter_generator import NewsletterRenderer, build_newsletter
from .notify_failure import send_failure_alert
from .providers import AIError, get_provider
from .source_validator import SourceValidator
from .utils import setup_logging

log = logging.getLogger("gdi")


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Global Daily Intelligence newsletter")
    p.add_argument("--dry-run", action="store_true", default=env_flag("DRY_RUN"), help="do not send email or update history")
    p.add_argument("--force", action="store_true", default=env_flag("FORCE_SEND"), help="send even if already sent today")
    p.add_argument("--sample", action="store_true", default=env_flag("SAMPLE"), help="use the fictional sample newsletter")
    p.add_argument("--check-feeds", action="store_true", help="test every RSS feed and exit")
    p.add_argument("--lookback-hours", type=float, help="override the news window (1-168)")
    p.add_argument("--settings", help="path to settings.yaml")
    p.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "INFO"))
    return p.parse_args(argv)


# --------------------------------------------------------------------------- sample
def load_sample_newsletter(settings: Settings, edition: int) -> Newsletter:
    data = json.loads((settings.root / "examples" / "sample_newsletter.json").read_text(encoding="utf-8"))
    stories = []
    for s in data["stories"]:
        s = dict(s)
        s["sources"] = [SourceLink(**l) for l in s["sources"]]
        stories.append(Story(**s))
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    period = (now - timedelta(hours=24), now)
    return build_newsletter(settings, stories, data["editorial"], edition=edition, period=period,
                            notices=data.get("notices", []), now=now, is_sample=True,
                            stats={"candidates": data.get("stats", {}).get("candidates", 0),
                                   "sources": data.get("stats", {}).get("sources", 0)})


# --------------------------------------------------------------------------- helpers
def write_step_summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def send_newsletter(settings: Settings, secrets: Secrets, renderer: NewsletterRenderer, nl: Newsletter, html: str) -> None:
    text = renderer.render_text(nl)
    attachment = None
    if settings.get("newsletter.attach_html_copy", True):
        attachment = (f"global-daily-intelligence-{nl.local_date}.html", html)
    msg = build_message(sender=secrets.sender_email or "", sender_name=settings.get("email.sender_name", nl.title),
                        recipients=secrets.recipient_emails, subject=renderer.subject(nl), text=text, html=html,
                        attachment=attachment)
    get_sender(settings, secrets).send(msg)


# --------------------------------------------------------------------------- pipeline
def run_pipeline(settings: Settings, secrets: Secrets, args: argparse.Namespace, run: dict[str, Any]) -> int:
    tz = ZoneInfo(settings.timezone)
    now_utc = datetime.now(timezone.utc)
    local_date = now_utc.astimezone(tz).strftime("%Y-%m-%d")
    run["local_date"] = local_date

    history = RunHistory(settings.path("history.run_history_file"), settings.get("history.max_run_history", 200))
    processed = ProcessedArticles(settings.path("history.processed_articles_file"),
                                  settings.get("dedup.history_retention_days", 21))
    tracker = StoryTracker(settings.path("history.story_tracker_file"),
                           settings.get("history.tracker_retention_days", 30),
                           settings.get("history.max_tracked_stories", 60))
    renderer = NewsletterRenderer(settings)
    output_dir = settings.root / settings.get("newsletter.output_dir", "output")
    edition = history.next_edition()
    run["edition"] = edition

    # ---------- Sample mode: test the template and email setup without AI costs
    if args.sample:
        nl = load_sample_newsletter(settings, edition=0)
        html = renderer.render_html(nl)
        path = renderer.save(nl, html, output_dir)
        log.info("Sample newsletter written to %s", path)
        if not args.dry_run:
            missing = secrets.missing_for_email()
            if missing:
                raise RuntimeError("Missing secrets: " + ", ".join(missing))
            send_newsletter(settings, secrets, renderer, nl, html)
        run.update(status="sample_sent" if not args.dry_run else "sample_rendered", sample=True)
        return 0

    # ---------- Duplicate protection
    if history.already_sent(local_date) and not args.force:
        log.info("Edition for %s was already sent - nothing to do (use --force / FORCE_SEND to resend)", local_date)
        run["status"] = "skipped_already_sent"
        return 0

    missing = secrets.missing_for_run(send_email=not args.dry_run)
    if missing:
        raise RuntimeError("Missing required secrets: " + ", ".join(missing))

    lookback = args.lookback_hours or settings.lookback_hours
    since = now_utc - timedelta(hours=lookback)
    period = (since, now_utc)
    log.info("Edition #%d for %s, lookback %.0fh", edition, local_date, lookback)

    # ---------- 1. Collect
    t0 = time.monotonic()
    articles, report = collect_all(settings, secrets, since)
    run["collection"] = {"articles": len(articles), "sources_ok": len(report.ok), "sources_failed": len(report.failed),
                         "failed": report.failed}

    # ---------- 2. Deduplicate
    processed.prune()
    tracker.prune()
    candidates = Deduplicator(settings.get("dedup.title_similarity_threshold", 86),
                              settings.get("dedup.require_publish_date", False)).run(
        articles, since, processed.sent_urls, processed.sent_titles)
    articles_by_id = {a.id: a for a in candidates}
    run["candidates"] = len(candidates)

    # ---------- 3-6. Analyse, fetch, write, validate, edit
    notices: list[str] = []
    editorial: dict[str, Any] = {}
    status = "sent"
    try:
        provider = get_provider(settings, secrets.anthropic_api_key)
        analyser = NewsAnalyser(settings, provider)
        selected = analyser.select(candidates, period, tracker.context_for_prompt())
        if not selected:
            raise AIError("The selection stage returned no stories")
        chosen = [articles_by_id[aid] for s in selected for aid in s.article_ids]
        ArticleFetcher(settings).enrich(chosen)
        stories = analyser.write(selected, articles_by_id, {t["id"]: t for t in tracker.data["stories"]}, local_date)
        stories, link_notes = SourceValidator(settings).validate_stories(stories)
        log.info("%d stories after link validation (%s)", len(stories), "; ".join(link_notes) or "no drops")
        if not stories:
            raise AIError("No stories survived writing and validation")
        editorial = analyser.editorial(stories)
        notices.extend(analyser.notices)
        usage = provider.usage
        run["ai"] = {"calls": usage.calls, "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                     "cache_read_tokens": usage.cache_read_tokens,
                     "estimated_cost_usd": usage.estimated_cost(settings.get("ai.pricing", {}) or {})}
    except AIError as exc:
        # AI unavailable: still deliver something useful, clearly labelled, and alert.
        log.error("AI analysis failed: %s - sending headline-only digest", exc)
        stories, _ = SourceValidator(settings).validate_stories(build_fallback_digest(settings, candidates))
        if not stories:
            raise
        notices.append("AI analysis was unavailable today, so this edition lists headlines and publisher summaries "
                       "from trusted outlets without analysis. Reason: " + str(exc))
        status = "sent_fallback"
        run["ai_error"] = str(exc)

    # ---------- 7. Render
    nl = build_newsletter(settings, stories, editorial, edition=edition, period=period, notices=notices,
                          stats={"candidates": len(candidates), "sources": len(report.ok)})
    html = renderer.render_html(nl)
    path = renderer.save(nl, html, output_dir)
    run.update(stories=nl.story_count, html_bytes=len(html.encode("utf-8")), output=path.name)
    log.info("Newsletter rendered: %d stories, %d KB -> %s", nl.story_count, len(html) // 1024, path)
    if len(html.encode("utf-8")) > 102_000:
        log.info("Email is over ~100 KB, so Gmail may show 'View entire message'; the full copy is attached.")

    # ---------- 8. Send & record
    if args.dry_run:
        run["status"] = "dry_run"
        log.info("Dry run: email not sent, history not updated")
        return 0
    send_newsletter(settings, secrets, renderer, nl, html)
    run["status"] = status
    processed.record(stories, articles_by_id, edition)
    if status == "sent":
        tracker.update(stories, local_date)
    processed.save()
    tracker.save()
    run["duration_s"] = round(time.monotonic() - t0)
    if status == "sent_fallback":
        send_failure_alert("AI analysis failed; a headline-only digest was sent instead.", run.get("ai_error", ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.lookback_hours is not None and not 1 <= args.lookback_hours <= 168:
        print("--lookback-hours must be between 1 and 168", file=sys.stderr)
        return 2
    settings = load_settings(args.settings)
    output_dir = settings.root / settings.get("newsletter.output_dir", "output")
    setup_logging(args.log_level, str(output_dir / "run.log"))
    secrets = Secrets.from_env()

    if args.check_feeds:
        report = check_feeds(settings, secrets)
        for name, count in sorted(report.ok.items()):
            print(f"OK    {count:4d} items  {name}")
        for name, err in sorted(report.failed.items()):
            print(f"FAIL              {name}: {err}")
        return 0

    run: dict[str, Any] = {
        "started": datetime.now(timezone.utc).isoformat(),
        "trigger": os.environ.get("GITHUB_EVENT_NAME", "local"),
        "github_run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "dry_run": args.dry_run,
    }
    code = 0
    try:
        code = run_pipeline(settings, secrets, args, run)
    except Exception as exc:
        code = 1
        run["status"] = "failed"
        run["error"] = f"{type(exc).__name__}: {exc}"
        log.error("Run failed: %s\n%s", exc, traceback.format_exc())
        if not args.dry_run:
            log_tail = ""
            log_file = output_dir / "run.log"
            if log_file.exists():
                log_tail = log_file.read_text(encoding="utf-8", errors="replace")[-6000:]
            send_failure_alert(f"{type(exc).__name__}: {exc}", log_tail)
    finally:
        run["finished"] = datetime.now(timezone.utc).isoformat()
        if not args.dry_run or run.get("status") == "failed":
            history = RunHistory(settings.path("history.run_history_file"), settings.get("history.max_run_history", 200))
            history.record(run)
            history.save()
        log.info("Run summary: %s", json.dumps({k: v for k, v in run.items() if k != "collection"}, default=str))
        write_step_summary([
            "## Global Daily Intelligence",
            f"- Status: **{run.get('status', 'unknown')}**",
            f"- Edition: {run.get('edition', '-')} ({run.get('local_date', '-')})",
            f"- Candidates: {run.get('candidates', '-')}, stories: {run.get('stories', '-')}",
            f"- AI: {run.get('ai', {})}",
            f"- Failed sources: {len((run.get('collection') or {}).get('failed', {}))}",
        ])
    return code


if __name__ == "__main__":
    sys.exit(main())
