"""AI analysis in three stages:

1. selection  - one call: choose and group the day's stories from all candidates
2. writing    - one call per section: full analysis of each story
3. editorial  - one call: executive summary, top 5, what to watch, statistics,
                technology watch

The model only ever refers to sources by reference id; this module maps ids
back to the collected URLs, so a link can never be fabricated.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import prompts
from .config import Settings
from .models import Article, SourceLink, Story
from .providers import AIError, AIProvider
from .utils import truncate

log = logging.getLogger(__name__)


@dataclass
class SelectedStory:
    id: str
    section: str
    article_ids: list[str]
    working_headline: str
    importance: int
    follow_up_of: str = ""
    reason: str = ""


@dataclass
class ReferenceMap:
    """Maps reference ids shown to the model -> real links."""

    links: dict[str, SourceLink] = field(default_factory=dict)

    def add(self, ref: str, link: SourceLink) -> str:
        self.links[ref] = link
        return ref


class NewsAnalyser:
    def __init__(self, settings: Settings, provider: AIProvider) -> None:
        self.settings = settings
        self.ai = provider
        self.section_keys = settings.section_keys
        self.notices: list[str] = []

    # ------------------------------------------------------------------ stage 1
    def select(
        self,
        candidates: list[Article],
        period: tuple[datetime, datetime],
        tracked: list[dict[str, Any]],
    ) -> list[SelectedStory]:
        cap = int(self.settings.get("ai.max_candidates_for_selection", 650))
        ranked = sorted(candidates, key=lambda a: (a.tier, -(a.published.timestamp() if a.published else 0)))
        if len(ranked) > cap:
            log.info("Trimming %d candidates to %d for selection", len(ranked), cap)
        ranked = ranked[:cap]
        by_id = {a.id: a for a in ranked}

        lines = []
        for a in ranked:
            when = a.published.strftime("%Y-%m-%d %H:%MZ") if a.published else "date n/a"
            extra = f" | +{len(a.corroborating)} other outlets" if a.corroborating else ""
            hint = f" section-hint:{a.section_hint}" if a.section_hint else ""
            summary = f" — {truncate(a.summary, 220)}" if a.summary else ""
            lines.append(f"{a.id} | {when} | {a.source} ({a.domain}, tier {a.tier}) | region:{a.region_hint}{hint}"
                         f"{extra} | {a.title}{summary}")

        user = (
            f"Reporting period (UTC): {period[0]:%Y-%m-%d %H:%M} to {period[1]:%Y-%m-%d %H:%M}\n\n"
            f"TRACKED ONGOING STORIES (for follow_up_of):\n{json.dumps(tracked, ensure_ascii=False) if tracked else '[]'}\n\n"
            f"CANDIDATE ARTICLES ({len(lines)}): id | published | source | region | title — summary\n"
            + "\n".join(lines)
        )
        data = self.ai.generate_json(stage="selection",
                                     system=prompts.selection_system(self.settings.sections),
                                     user=user,
                                     schema=prompts.selection_schema(self.section_keys))
        return self._clean_selection(data.get("stories", []), by_id, {t["tracker_id"] for t in tracked})

    def _clean_selection(self, raw: list[dict[str, Any]], by_id: dict[str, Article], tracker_ids: set[str]) -> list[SelectedStory]:
        max_articles = int(self.settings.get("ai.max_articles_per_story", 3))
        used_lead: set[str] = set()
        per_section: dict[str, list[SelectedStory]] = {k: [] for k in self.section_keys}
        for item in raw:
            ids = [i for i in dict.fromkeys(item.get("article_ids", [])) if i in by_id][:max_articles]
            if not ids or item.get("section") not in per_section:
                continue
            if ids[0] in used_lead:
                continue  # same development already placed in another section
            used_lead.add(ids[0])
            per_section[item["section"]].append(SelectedStory(
                id="",
                section=item["section"],
                article_ids=ids,
                working_headline=item.get("working_headline", ""),
                importance=int(item.get("importance") or 5),
                follow_up_of=item.get("follow_up_of") if item.get("follow_up_of") in tracker_ids else "",
                reason=item.get("reason", ""),
            ))
        selected: list[SelectedStory] = []
        n = 0
        for section in self.settings.sections:
            items = sorted(per_section[section["key"]], key=lambda s: -s.importance)[: section["target_max"]]
            for s in items:
                n += 1
                s.id = f"S{n:02d}"
                selected.append(s)
        log.info("Selection: %d stories (%s)", len(selected),
                 ", ".join(f"{k}={len(v)}" for k, v in per_section.items() if v))
        return selected

    # ------------------------------------------------------------------ stage 2
    def write(
        self,
        selected: list[SelectedStory],
        articles_by_id: dict[str, Article],
        tracker: dict[str, dict[str, Any]],
        local_date: str,
    ) -> list[Story]:
        by_section: dict[str, list[SelectedStory]] = {}
        for s in selected:
            by_section.setdefault(s.section, []).append(s)

        def run(section_key: str) -> list[Story]:
            try:
                return self._write_section(section_key, by_section[section_key], articles_by_id, tracker, local_date)
            except AIError as exc:
                title = self.settings.section(section_key)["title"]
                log.error("Writing failed for section %s: %s", section_key, exc)
                self.notices.append(f"The {title} section could not be generated today.")
                return []

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(run, list(by_section)))
        stories = [s for group in results for s in group]
        order = {k: i for i, k in enumerate(self.section_keys)}
        stories.sort(key=lambda s: (order[s.section], s.id))
        return stories

    def _write_section(
        self,
        section_key: str,
        selected: list[SelectedStory],
        articles_by_id: dict[str, Article],
        tracker: dict[str, dict[str, Any]],
        local_date: str,
    ) -> list[Story]:
        section = self.settings.section(section_key)
        refs_by_story: dict[str, ReferenceMap] = {}
        blocks = []
        for s in selected:
            refs = ReferenceMap()
            parts = [f"=== STORY {s.id} (editor's working headline: {s.working_headline}) ==="]
            if s.follow_up_of and s.follow_up_of in tracker:
                t = tracker[s.follow_up_of]
                parts.append("FOLLOW-UP OF TRACKED STORY: " + json.dumps({
                    "title": t["title"], "last_updated": t["last_updated"][:10],
                    "previous_summary": t["latest_summary"], "previous_updates": t.get("updates", [])[-3:],
                    "previous_key_facts": t.get("key_facts", [])[-5:]}, ensure_ascii=False))
            for i, aid in enumerate(s.article_ids):
                a = articles_by_id[aid]
                ref = refs.add(aid, SourceLink(title=a.title, url=a.url, kind="article", publisher=a.source))
                published = a.published.strftime("%Y-%m-%d %H:%M UTC") if a.published else "not stated"
                body = a.text or a.summary or "(only the headline is available)"
                parts.append(f"[{ref}] {'LEAD ' if i == 0 else ''}ARTICLE - {a.source} ({a.domain}, tier {a.tier}), "
                             f"published {published}\nTitle: {a.title}\nText: {body}")
                for j, link in enumerate(a.official_links, 1):
                    oref = refs.add(f"{aid}-O{j}", SourceLink(title=link["anchor"] or link["url"], url=link["url"],
                                                              kind="official"))
                    parts.append(f"[{oref}] OFFICIAL/PRIMARY LINK cited in {aid}: {link['anchor']} ({link['url']})")
                for j, c in enumerate(a.corroborating, 1):
                    cref = refs.add(f"{aid}-C{j}", SourceLink(title=c["title"], url=c["url"], kind="corroborating",
                                                              publisher=c["source"]))
                    parts.append(f"[{cref}] CORROBORATING REPORT - {c['source']}: {c['title']}")
            refs_by_story[s.id] = refs
            blocks.append("\n".join(parts))

        user = (f"Today's date: {local_date}\nSection: {section['title']} ({section_key})\n\n"
                + "\n\n".join(blocks))
        data = self.ai.generate_json(stage="writing", system=prompts.writing_system(self.settings.sections),
                                     user=user, schema=prompts.writing_schema())
        selected_by_id = {s.id: s for s in selected}
        stories: list[Story] = []
        for item in data.get("stories", []):
            sel = selected_by_id.get(item.get("story_id"))
            if not sel:
                continue
            if not item.get("include", True):
                log.info("Writer excluded %s (%s): %s", sel.id, sel.working_headline, item.get("exclusion_reason"))
                continue
            story = self._to_story(item, sel, section, refs_by_story[sel.id])
            if story:
                stories.append(story)
        return stories

    @staticmethod
    def _to_story(item: dict[str, Any], sel: SelectedStory, section: dict[str, Any], refs: ReferenceMap) -> Story | None:
        sources: list[SourceLink] = []
        seen: set[str] = set()
        # Lead article is always the first source, whether or not it was listed.
        for ref in [sel.article_ids[0]] + list(item.get("source_refs", [])):
            link = refs.links.get(ref)
            if link and link.url not in seen:
                seen.add(link.url)
                sources.append(SourceLink(**vars(link)))
        if not sources:
            return None
        figures = []
        for f in item.get("key_figures", [])[:3]:
            link = refs.links.get(f.get("source_ref", ""))
            if not link or not f.get("value"):
                continue  # a figure without a traceable source is not shown
            figures.append({"label": f.get("label", ""), "value": f["value"], "as_of": f.get("as_of", ""),
                            "source_title": link.publisher or link.title, "source_url": link.url})
        return Story(
            id=sel.id,
            section=sel.section,
            headline=item.get("headline") or sel.working_headline,
            country_region=item.get("country_region", ""),
            category=section["title"],
            event_date=item.get("event_date", ""),
            event_time=item.get("event_time", ""),
            published_date=item.get("published_date", ""),
            date_note=item.get("date_note", ""),
            what_happened=item.get("what_happened", ""),
            background=item.get("background", ""),
            why_it_matters=item.get("why_it_matters", ""),
            impacts=item.get("impacts", []),
            country_impact=item.get("country_impact", []),
            what_next=item.get("what_next", ""),
            impact_level=item.get("impact_level", "Medium"),
            impact_reason=item.get("impact_reason", ""),
            verification=item.get("verification", ""),
            sources=sources,
            importance=sel.importance,
            follow_up_of=sel.follow_up_of,
            what_changed=item.get("what_changed", "") if sel.follow_up_of else "",
            story_status=item.get("story_status", "new"),
            key_figures=figures,
            article_ids=sel.article_ids,
        )

    # ------------------------------------------------------------------ stage 3
    def editorial(self, stories: list[Story]) -> dict[str, Any]:
        if not stories:
            return {}
        figures: dict[str, dict[str, str]] = {}
        lines = []
        for s in stories:
            lines.append(json.dumps({
                "story_id": s.id, "section": s.category, "headline": s.headline, "region": s.country_region,
                "impact": s.impact_level, "importance": s.importance,
                "why_it_matters": truncate(s.why_it_matters, 400), "what_next": truncate(s.what_next, 300),
                "status": s.story_status,
            }, ensure_ascii=False))
            for i, f in enumerate(s.key_figures, 1):
                fid = f"{s.id}-F{i}"
                figures[fid] = {**f, "story_id": s.id}
        fig_lines = [json.dumps({"figure_id": k, "label": v["label"], "value": v["value"], "as_of": v["as_of"],
                                 "story_id": v["story_id"]}, ensure_ascii=False) for k, v in figures.items()]
        user = ("STORIES:\n" + "\n".join(lines) + "\n\nKEY FIGURES:\n" + ("\n".join(fig_lines) or "(none)"))
        companies = self.settings.get("technology_watch", []) or []
        try:
            data = self.ai.generate_json(stage="editorial", system=prompts.editorial_system(companies),
                                         user=user, schema=prompts.editorial_schema())
        except AIError as exc:
            log.error("Editorial stage failed: %s", exc)
            self.notices.append("The executive summary could not be generated today.")
            return {}
        return self._clean_editorial(data, {s.id: s for s in stories}, figures)

    @staticmethod
    def _clean_editorial(data: dict[str, Any], stories: dict[str, Story], figures: dict[str, dict[str, str]]) -> dict[str, Any]:
        def link(item: dict[str, Any]) -> dict[str, Any] | None:
            story = stories.get(item.get("story_id", ""))
            if not story:
                return None
            return {**item, "headline": story.headline, "anchor": f"story-{story.id}", "url": story.primary_url}

        out: dict[str, Any] = {"executive_summary": data.get("executive_summary", "")}
        out["top_developments"] = [x for x in (link(i) for i in data.get("top_developments", [])[:5]) if x]
        out["what_to_watch"] = [x for x in (link(i) for i in data.get("what_to_watch", [])[:6]) if x]
        out["upcoming_events"] = [x for x in (link(i) for i in data.get("upcoming_events", [])[:8]) if x]
        out["technology_watch"] = [x for x in (link(i) for i in data.get("technology_watch", [])[:10]) if x]
        bi = data.get("biggest_issue") or {}
        out["biggest_issue"] = link(bi) or ({} if not bi.get("title") else {**bi, "anchor": "", "url": ""})
        stats = []
        for item in data.get("key_statistics", [])[:8]:
            f = figures.get(item.get("figure_id", ""))
            if f:
                stats.append({**f, "context": item.get("context", ""), "anchor": f"story-{f['story_id']}"})
        out["key_statistics"] = stats
        return out


def build_fallback_digest(settings: Settings, articles: list[Article], per_section: int = 4) -> list[Story]:
    """Headline-only digest used when the AI is unavailable. No analysis is
    claimed; every item is the outlet's own headline and summary with its link."""
    stories: list[Story] = []
    n = 0
    for section in settings.sections:
        picks = [a for a in articles if a.section_hint == section["key"] and a.tier <= 2]
        picks.sort(key=lambda a: (a.tier, -(a.published.timestamp() if a.published else 0)))
        for a in picks[:per_section]:
            n += 1
            stories.append(Story(
                id=f"S{n:02d}", section=section["key"], headline=a.title, country_region=a.region_hint,
                category=section["title"], event_date="Not stated", event_time="",
                published_date=a.published.strftime("%Y-%m-%d") if a.published else "Not stated",
                date_note="", what_happened=a.summary or "Summary not available - see the original article.",
                background="", why_it_matters="", impacts=[], country_impact=[], what_next="",
                impact_level="", impact_reason="", verification="Unanalysed headline",
                sources=[SourceLink(title=a.title, url=a.url, publisher=a.source)], article_ids=[a.id],
            ))
    return stories
