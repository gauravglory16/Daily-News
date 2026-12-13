"""Persistent state stored as JSON in data/ and committed back to the repo by
the workflow:

* processed_articles.json - articles already used, so nothing is re-sent as new
* story_tracker.json      - ongoing stories for follow-up monitoring
* run_history.json        - every run, its status and edition number
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from .models import Story
from .news_deduplicator import canonical_url
from .utils import load_json, save_json, truncate, utcnow

log = logging.getLogger(__name__)


class ProcessedArticles:
    def __init__(self, path: Any, retention_days: int = 21) -> None:
        self.path = path
        self.retention = timedelta(days=retention_days)
        self.data: dict[str, Any] = load_json(path, {"articles": []})
        self.data.setdefault("articles", [])

    def prune(self, now: datetime | None = None) -> None:
        cutoff = (now or utcnow()) - self.retention
        before = len(self.data["articles"])
        self.data["articles"] = [a for a in self.data["articles"]
                                 if datetime.fromisoformat(a["sent_at"]) >= cutoff]
        if before != len(self.data["articles"]):
            log.info("Pruned %d old processed articles", before - len(self.data["articles"]))

    @property
    def sent_urls(self) -> set[str]:
        return {a["canonical_url"] for a in self.data["articles"]}

    @property
    def sent_titles(self) -> list[str]:
        return [a["title"] for a in self.data["articles"] if a.get("title")]

    def forget(self, local_date: str, edition: int | None = None) -> None:
        """Used when an edition is redone: its articles become available again."""
        before = len(self.data["articles"])
        self.data["articles"] = [a for a in self.data["articles"]
                                 if a.get("local_date") != local_date
                                 and not (edition is not None and a.get("edition") == edition)]
        log.info("Redoing %s: %d previously used articles released", local_date, before - len(self.data["articles"]))

    def record(self, stories: list[Story], articles_by_id: dict[str, Any], edition: int,
               now: datetime | None = None, local_date: str = "") -> None:
        stamp = (now or utcnow()).isoformat()
        known = self.sent_urls
        for story in stories:
            for aid in story.article_ids:
                art = articles_by_id.get(aid)
                if not art:
                    continue
                url = canonical_url(art.url)
                if url in known:
                    continue
                known.add(url)
                self.data["articles"].append({
                    "canonical_url": url,
                    "title": art.title,
                    "story_id": story.id,
                    "edition": edition,
                    "local_date": local_date,
                    "sent_at": stamp,
                })

    def save(self) -> None:
        save_json(self.path, self.data)


class StoryTracker:
    """Remembers important ongoing stories so later editions can report what changed."""

    def __init__(self, path: Any, retention_days: int = 30, max_stories: int = 60) -> None:
        self.path = path
        self.retention = timedelta(days=retention_days)
        self.max_stories = max_stories
        self.data: dict[str, Any] = load_json(path, {"stories": []})
        self.data.setdefault("stories", [])

    @property
    def open_stories(self) -> list[dict[str, Any]]:
        return [s for s in self.data["stories"] if s.get("status") == "open"]

    def get(self, tracker_id: str) -> dict[str, Any] | None:
        return next((s for s in self.data["stories"] if s["id"] == tracker_id), None)

    def prune(self, now: datetime | None = None) -> None:
        now = now or utcnow()
        for s in self.data["stories"]:
            if s.get("status") == "open" and datetime.fromisoformat(s["last_updated"]) < now - self.retention:
                s["status"] = "expired"
        # Keep the file small: drop closed stories older than twice the retention.
        self.data["stories"] = [
            s for s in self.data["stories"]
            if s.get("status") == "open" or datetime.fromisoformat(s["last_updated"]) >= now - 2 * self.retention
        ]

    def context_for_prompt(self, limit: int = 40) -> list[dict[str, Any]]:
        stories = sorted(self.open_stories, key=lambda s: s["last_updated"], reverse=True)[:limit]
        return [{"tracker_id": s["id"], "title": s["title"], "section": s["section"],
                 "last_updated": s["last_updated"][:10], "latest_summary": s["latest_summary"],
                 "key_facts": s.get("key_facts", [])[-5:]} for s in stories]

    def update(self, stories: list[Story], local_date: str, now: datetime | None = None) -> None:
        stamp = (now or utcnow()).isoformat()
        for story in stories:
            entry = self.get(story.follow_up_of) if story.follow_up_of else None
            facts = [f"{f.get('label')}: {f.get('value')} ({f.get('as_of')})" for f in story.key_figures][:3]
            summary = truncate(story.what_happened, 500)
            if entry:
                entry["last_updated"] = stamp
                entry["latest_headline"] = story.headline
                entry["latest_summary"] = summary
                entry["updates"] = (entry.get("updates", []) + [{"date": local_date, "headline": story.headline,
                                                                 "what_changed": truncate(story.what_changed, 300)}])[-10:]
                entry["key_facts"] = (entry.get("key_facts", []) + facts)[-10:]
                if story.story_status == "concluded":
                    entry["status"] = "concluded"
            elif story.impact_level in ("High", "Medium") and story.story_status != "concluded":
                new_id = f"T{local_date.replace('-', '')}-{story.id}"
                self.data["stories"].append({
                    "id": new_id,
                    "title": story.headline,
                    "section": story.section,
                    "status": "open",
                    "first_seen": stamp,
                    "last_updated": stamp,
                    "latest_headline": story.headline,
                    "latest_summary": summary,
                    "key_facts": facts,
                    "updates": [{"date": local_date, "headline": story.headline, "what_changed": "First reported"}],
                })
        # Cap the number of open stories (oldest updated are expired first).
        open_sorted = sorted(self.open_stories, key=lambda s: s["last_updated"], reverse=True)
        for s in open_sorted[self.max_stories:]:
            s["status"] = "expired"

    def save(self) -> None:
        save_json(self.path, self.data)


DELIVERED_STATUSES = {"sent", "sent_fallback", "published", "published_fallback"}


class RunHistory:
    def __init__(self, path: Any, max_runs: int = 200) -> None:
        self.path = path
        self.max_runs = max_runs
        self.data: dict[str, Any] = load_json(path, {"runs": []})
        self.data.setdefault("runs", [])

    def already_sent(self, local_date: str, scheduled_only: bool = False) -> bool:
        """True if that date's edition exists. With scheduled_only, only an edition made by the
        daily schedule counts, so a manual test run late at night never blocks the morning edition."""
        return any(r.get("local_date") == local_date and r.get("status") in DELIVERED_STATUSES
                   and not r.get("sample") and (not scheduled_only or r.get("trigger") == "schedule")
                   for r in self.data["runs"])

    def next_edition(self) -> int:
        editions = [r.get("edition", 0) for r in self.data["runs"]
                    if r.get("status") in DELIVERED_STATUSES and not r.get("sample")]
        return (max(editions) if editions else 0) + 1

    def edition_for(self, local_date: str) -> int | None:
        for r in reversed(self.data["runs"]):
            if r.get("local_date") == local_date and r.get("status") in DELIVERED_STATUSES and not r.get("sample"):
                return r.get("edition")
        return None

    def record(self, entry: dict[str, Any]) -> None:
        self.data["runs"].append(entry)
        self.data["runs"] = self.data["runs"][-self.max_runs:]

    def save(self) -> None:
        save_json(self.path, self.data)
