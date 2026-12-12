"""Prompts and JSON schemas for the three AI stages.

System prompts contain only stable text so they can be prompt-cached; the
date, candidates and story material go in the user message.
"""

from __future__ import annotations

from typing import Any

EDITORIAL_PRINCIPLES = """\
You are the senior editor of GLOBAL DAILY INTELLIGENCE, a premium daily news
intelligence briefing for a reader based in Melbourne/Sydney, Australia, with
strong interests in Australia (especially Victoria), Nepal, the United States,
world affairs, technology/AI, cybersecurity, science, business and sport.

Non-negotiable accuracy rules:
- Use ONLY the material supplied in this request. Never invent a story, fact,
  date, figure, quote, name or source. If a detail is not in the material,
  leave it out or say it is not stated.
- Never write URLs. Refer to sources only by the reference ids supplied.
- Distinguish verified facts from allegations, claims, opinion and analysis.
  Attribute disputed claims ("according to ...", "police allege ...").
- If a development is preliminary, single-sourced or still unfolding, say so.
- Social media posts are not independent verification.
- Prefer primary sources (official statements, journals, advisories) when supplied.
- Distinguish the date an event happened from the date it was published.
- Do not present an old story as new. If a story is a continuation of a tracked
  ongoing story, treat it as a follow-up and focus on what changed.
- Write in clear Australian English. Be factual, neutral and concise. Avoid hype.
"""

SELECTION_INSTRUCTIONS = """\
TASK: From the candidate articles, choose the stories for today's briefing and
assign each to exactly one section.

Selection criteria, in order: public importance, economic impact, political
significance, security implications, scientific/technological significance,
international relevance, long-term consequences. Prefer reputable outlets
(tier 1 > tier 2 > tier 3). Skip celebrity gossip, entertainment, minor local
incidents, opinion columns, listicles, live-blog shells, promotional content,
and items older than the reporting period.

Rules:
- Group articles about the same development into ONE story (up to 3 article ids,
  best source first). Different outlets covering the same event strengthen it.
- Do not place the same development in more than one section.
- Section targets are guides, not quotas. If there is not enough important news
  for a section, select fewer stories. Never pad with trivial items.
- Sections are "<country>_<topic>". Put a story in the block of the country it
  is mainly about (australia, nepal, united_states); everything else goes in
  world. Sections hold only a few stories: choose only the most important.
- Nepal coverage is thin in international media: include significant Nepal
  stories from Nepali outlets when they are genuinely important.
- If a story continues one of the tracked ongoing stories, set follow_up_of to
  that tracker_id; otherwise use "".
- importance is 1-10 (10 = most important in the world today).
- reason: one sentence on why it was selected.
"""

WRITING_INSTRUCTIONS = """\
TASK: Write the full briefing entry for each story supplied, using only the
article material for that story.

For every story, fill in:
- headline: clear, factual, no clickbait (max ~14 words).
- country_region: the country or region concerned (e.g. "Australia - Victoria",
  "Nepal", "United States", "European Union", "Global").
- event_date: date the event actually happened (YYYY-MM-DD) if stated or clearly
  implied by the material; otherwise "Not stated".
- event_time: local time with timezone if stated and relevant, else "".
- published_date: publication date (YYYY-MM-DD) of the lead article, from the
  material.
- date_note: one short sentence clarifying timing when useful (e.g. "Announced
  Thursday; takes effect 1 January"), else "".
- what_happened: 100-150 words. Facts only, attributed where needed.
- background: 40-90 words of context needed to understand it.
- why_it_matters: 40-80 words.
- impacts: only the areas genuinely relevant to this story (usually 1-3), each
  1-2 sentences. Areas: Individuals & communities, Government & policy,
  Business & industry, Economy & markets, International relations,
  Technology & society.
- country_impact: implications for Australia, Nepal and/or the United States
  ONLY where there is a real, explainable link. Empty list otherwise.
- what_next: verified upcoming decisions, deadlines, hearings, votes, releases.
  If nothing specific is stated in the material, write "No scheduled next steps
  were reported." Do not speculate.
- impact_level: High / Medium / Low - an editorial assessment.
- impact_reason: one sentence explaining the classification.
- verification: choose the most accurate label.
- story_status: "new", "ongoing" (developing / follow-up) or "concluded"
  (a final outcome, e.g. verdict delivered, election result certified).
- what_changed: for follow-ups of a tracked story, what is new since the
  previous update (figures, government responses, outcomes); else "".
- key_figures: up to 3 important statistics stated in the material (inflation,
  rates, market moves, casualties, scores, amounts). Each needs label, value
  exactly as reported, as_of (the date the figure refers to or was reported),
  and source_ref (the reference id it came from). Empty list if none.
- source_refs: reference ids supporting the story: the lead article first, then
  any official/primary links, then corroborating reports. At least one.
- include: false if the material is too thin, contradictory, unverifiable,
  outdated, or not actually important - with exclusion_reason. Otherwise true
  and exclusion_reason "".
"""

EDITORIAL_INSTRUCTIONS = """\
TASK: Write the front page of today's briefing from the finished stories.

- executive_summary: 120-180 words giving the reader the shape of the day.
- top_developments: the 5 most important stories (by story_id), each with
  one or two sentences on why it matters. Fewer if fewer stories exist.
- biggest_issue: the single most important global issue to monitor, with a
  60-100 word explanation, linked to a story_id.
- what_to_watch: 3-6 specific things to watch today/this week, each linked to
  the story_id it comes from. Only things supported by the stories.
- upcoming_events: dated upcoming events mentioned in the stories (decisions,
  votes, data releases, matches, deadlines). Each needs the date as stated and
  the story_id. Empty list if none are stated. Never invent dates.
- technology_watch: for each tracked company with news in today's stories, one
  line on the development and its story_id. Omit companies with no news. You may
  add one entry "Other AI & cyber" for other major AI/cybersecurity items.
- key_statistics: choose up to 8 of the supplied key figures (by figure_id)
  most useful to the reader, each with a short context line.
Use only story_ids and figure_ids that appear in the material.
"""


def _string() -> dict[str, Any]:
    return {"type": "string"}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def selection_schema(section_keys: list[str]) -> dict[str, Any]:
    story = _obj({
        "section": {"type": "string", "enum": section_keys},
        "article_ids": {"type": "array", "items": _string()},
        "working_headline": _string(),
        "importance": {"type": "integer"},
        "follow_up_of": _string(),
        "reason": _string(),
    })
    return _obj({"stories": {"type": "array", "items": story}})


IMPACT_AREAS = ["Individuals & communities", "Government & policy", "Business & industry",
                "Economy & markets", "International relations", "Technology & society"]
VERIFICATION_LABELS = ["Confirmed by multiple sources", "Official announcement", "Single-source report",
                       "Developing story", "Allegation / disputed claim"]


def writing_schema() -> dict[str, Any]:
    story = _obj({
        "story_id": _string(),
        "include": {"type": "boolean"},
        "exclusion_reason": _string(),
        "headline": _string(),
        "country_region": _string(),
        "event_date": _string(),
        "event_time": _string(),
        "published_date": _string(),
        "date_note": _string(),
        "what_happened": _string(),
        "background": _string(),
        "why_it_matters": _string(),
        "impacts": {"type": "array", "items": _obj({
            "area": {"type": "string", "enum": IMPACT_AREAS}, "text": _string()})},
        "country_impact": {"type": "array", "items": _obj({
            "country": {"type": "string", "enum": ["Australia", "Nepal", "United States"]}, "text": _string()})},
        "what_next": _string(),
        "impact_level": {"type": "string", "enum": ["High", "Medium", "Low"]},
        "impact_reason": _string(),
        "verification": {"type": "string", "enum": VERIFICATION_LABELS},
        "story_status": {"type": "string", "enum": ["new", "ongoing", "concluded"]},
        "what_changed": _string(),
        "key_figures": {"type": "array", "items": _obj({
            "label": _string(), "value": _string(), "as_of": _string(), "source_ref": _string()})},
        "source_refs": {"type": "array", "items": _string()},
    })
    return _obj({"stories": {"type": "array", "items": story}})


def editorial_schema() -> dict[str, Any]:
    return _obj({
        "executive_summary": _string(),
        "top_developments": {"type": "array", "items": _obj({"story_id": _string(), "why_it_matters": _string()})},
        "biggest_issue": _obj({"title": _string(), "explanation": _string(), "story_id": _string()}),
        "what_to_watch": {"type": "array", "items": _obj({"item": _string(), "story_id": _string()})},
        "upcoming_events": {"type": "array", "items": _obj({"date": _string(), "event": _string(), "story_id": _string()})},
        "technology_watch": {"type": "array", "items": _obj({"company": _string(), "update": _string(), "story_id": _string()})},
        "key_statistics": {"type": "array", "items": _obj({"figure_id": _string(), "context": _string()})},
    })


def sections_block(sections: list[dict[str, Any]]) -> str:
    lines = ["SECTIONS (key - title - max stories - scope):"]
    for s in sections:
        lines.append(f"- {s['key']} - {s.get('full_title', s['title'])} - up to {s['target_max']} - {s['description']}")
    return "\n".join(lines)


def selection_system(sections: list[dict[str, Any]]) -> str:
    return "\n\n".join([EDITORIAL_PRINCIPLES, SELECTION_INSTRUCTIONS, sections_block(sections)])


def writing_system(sections: list[dict[str, Any]]) -> str:
    return "\n\n".join([EDITORIAL_PRINCIPLES, WRITING_INSTRUCTIONS, sections_block(sections)])


def editorial_system(companies: list[str]) -> str:
    return "\n\n".join([EDITORIAL_PRINCIPLES, EDITORIAL_INSTRUCTIONS,
                        "TRACKED TECHNOLOGY COMPANIES: " + ", ".join(companies)])
