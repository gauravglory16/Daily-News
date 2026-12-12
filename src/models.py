"""Core data structures passed between pipeline stages."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Article:
    """A single news item discovered by a collector."""

    title: str
    url: str
    source: str                      # publication name, e.g. "ABC News"
    domain: str                      # e.g. "abc.net.au"
    published: datetime | None       # UTC; None when the feed gives no date
    summary: str = ""
    region_hint: str = "World"
    topic_hint: str = ""             # politics | economy | society | science | sports (topical feeds)
    image: str = ""                  # picture URL from the feed or the article page (https only)
    provider: str = ""               # rss | gdelt | newsapi
    language: str = "en"
    tier: int = 3                    # source reputation tier (1 best)
    text: str = ""                   # extracted article body (filled for selected stories)
    official_links: list[dict[str, str]] = field(default_factory=list)  # [{url, anchor}]
    corroborating: list[dict[str, str]] = field(default_factory=list)   # other outlets with the same story
    canonical_url: str = ""

    @property
    def id(self) -> str:
        key = self.canonical_url or self.url
        return "A" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["id"] = self.id
        data["published"] = self.published.isoformat() if self.published else None
        return data


@dataclass
class SourceLink:
    title: str
    url: str
    kind: str = "article"            # article | official | corroborating
    status: str = "unchecked"        # ok | restricted | unchecked | broken
    publisher: str = ""


@dataclass
class Story:
    """A fully analysed story ready for the newsletter."""

    id: str
    section: str
    headline: str
    country_region: str
    category: str
    event_date: str
    event_time: str
    published_date: str
    date_note: str
    what_happened: str
    background: str
    why_it_matters: str
    impacts: list[dict[str, str]]
    country_impact: list[dict[str, str]]
    what_next: str
    impact_level: str                # High | Medium | Low
    impact_reason: str
    verification: str
    sources: list[SourceLink]
    importance: int = 5
    follow_up_of: str = ""
    what_changed: str = ""
    story_status: str = "new"        # new | ongoing | concluded
    key_figures: list[dict[str, str]] = field(default_factory=list)
    article_ids: list[str] = field(default_factory=list)
    image: str = ""

    @property
    def primary_url(self) -> str:
        return self.sources[0].url if self.sources else ""


@dataclass
class Newsletter:
    title: str
    subtitle: str
    date_label: str
    local_date: str                  # YYYY-MM-DD in the newsletter timezone
    edition: int
    period_start: str
    period_end: str
    sections: list[dict[str, Any]]   # [{key, title, country, stories: [Story]}]
    countries: list[dict[str, Any]] = field(default_factory=list)  # [{key, title, flag, sections}]
    show_images: bool = True
    executive_summary: str = ""
    top_developments: list[dict[str, Any]] = field(default_factory=list)
    biggest_issue: dict[str, Any] = field(default_factory=dict)
    what_to_watch: list[dict[str, Any]] = field(default_factory=list)
    upcoming_events: list[dict[str, Any]] = field(default_factory=list)
    technology_watch: list[dict[str, Any]] = field(default_factory=list)
    key_statistics: list[dict[str, Any]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    is_sample: bool = False
    mode: str = "ai"                 # "ai" (Claude analysis) or "free" (no AI, publisher summaries)
    archive_url: str = ""            # link back to the list of editions (web page version)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def story_count(self) -> int:
        return sum(len(s["stories"]) for s in self.sections)

    def all_stories(self) -> list[Story]:
        return [story for s in self.sections for story in s["stories"]]
