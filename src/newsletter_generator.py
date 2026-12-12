"""Renders the Newsletter into HTML (Jinja2) and a plain-text alternative."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import Settings
from .models import Newsletter, Story

IMPACT_COLOURS = {"High": "#b42318", "Medium": "#b7791f", "Low": "#2f6f4f"}


def _paragraphs(text: str) -> list[str]:
    """Split long text into short paragraphs (max ~3 sentences) for readability."""
    text = (text or "").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out: list[str] = []
    for p in paras:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'“])", p)
        for i in range(0, len(sentences), 3):
            out.append(" ".join(sentences[i:i + 3]))
    return out


def build_newsletter(
    settings: Settings,
    stories: list[Story],
    editorial: dict[str, Any],
    *,
    edition: int,
    period: tuple[datetime, datetime],
    notices: list[str] | None = None,
    now: datetime | None = None,
    is_sample: bool = False,
    stats: dict[str, Any] | None = None,
    mode: str = "ai",
) -> Newsletter:
    tz = ZoneInfo(settings.timezone)
    local_now = (now or datetime.now(tz)).astimezone(tz)
    sections = []
    for section in settings.sections:
        items = [s for s in stories if s.section == section["key"]]
        if items:
            sections.append({"key": section["key"], "title": section["title"], "stories": items,
                             "country": section["country"]})
    countries = []
    for c in settings.countries:
        subs = [s for s in sections if s["country"] == c["key"]]
        if subs:
            countries.append({"key": c["key"], "title": c["title"], "flag": c.get("flag", ""), "sections": subs})
    fmt = "%a %d %b %Y, %-I:%M %p %Z"
    return Newsletter(
        title=settings.get("newsletter.title", "GLOBAL DAILY INTELLIGENCE"),
        subtitle=settings.get("newsletter.subtitle", ""),
        date_label=local_now.strftime("%A, %-d %B %Y"),
        local_date=local_now.strftime("%Y-%m-%d"),
        edition=edition,
        period_start=period[0].astimezone(tz).strftime(fmt),
        period_end=period[1].astimezone(tz).strftime(fmt),
        sections=sections,
        countries=countries,
        show_images=bool(settings.get("layout.show_images", True)),
        executive_summary=editorial.get("executive_summary", ""),
        top_developments=editorial.get("top_developments", []),
        biggest_issue=editorial.get("biggest_issue", {}),
        what_to_watch=editorial.get("what_to_watch", []),
        upcoming_events=editorial.get("upcoming_events", []),
        technology_watch=editorial.get("technology_watch", []),
        key_statistics=editorial.get("key_statistics", []),
        notices=list(notices or []),
        is_sample=is_sample,
        mode=mode,
        stats=stats or {},
    )


class NewsletterRenderer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.env = Environment(
            loader=FileSystemLoader(str(settings.root / "templates")),
            autoescape=select_autoescape(["html", "xml"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.filters["paragraphs"] = _paragraphs
        self.env.globals["impact_colour"] = lambda level: IMPACT_COLOURS.get(level, "#5b6573")

    def _context(self, nl: Newsletter) -> dict[str, Any]:
        return {"nl": nl, "tz": self.settings.timezone,
                "methodology_sources": "RSS feeds from major news organisations, the GDELT global news index"
                                       " and official government, central-bank, scientific and cybersecurity feeds"}

    def render_html(self, nl: Newsletter) -> str:
        return self.env.get_template("newsletter.html").render(**self._context(nl))

    def render_text(self, nl: Newsletter) -> str:
        return self.env.get_template("newsletter.txt").render(**self._context(nl))

    def subject(self, nl: Newsletter) -> str:
        prefix = "[SAMPLE] " if nl.is_sample else ""
        edition = "Sample edition" if nl.is_sample else f"Edition #{nl.edition}"
        return f"{prefix}{nl.title} | {nl.date_label} | {edition}"

    def save(self, nl: Newsletter, html: str, output_dir: Path) -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        name = "sample-newsletter.html" if nl.is_sample else f"newsletter-{nl.local_date}.html"
        path = output_dir / name
        path.write_text(html, encoding="utf-8")
        return path
