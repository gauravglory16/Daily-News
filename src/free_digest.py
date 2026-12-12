"""Free mode: builds the briefing WITHOUT any paid AI.

Stories are chosen by transparent rules instead of a language model:

* Section: the feed's section, with keyword rules that move clearly topical
  items (sport, cybersecurity, technology, science) to their own sections,
  and region hints (Australia, Nepal, US) for items from GDELT/NewsAPI.
* Importance score: source reputation tier + how many other outlets reported
  the same story (from de-duplication) + recency + "hard news" keywords.
  Soft content (quizzes, recipes, reviews, podcasts, live blogs, celebrity) is skipped.
* Text: the publisher's own headline and summary, clearly labelled as such.
  Nothing is rewritten, so nothing can be invented.

The trade-off versus AI mode: no "why it matters", impact analysis, executive
summary or follow-up explanations - just a well-organised, de-duplicated,
linked list of the most important reporting.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .config import Settings
from .models import Article, SourceLink, Story

TOPIC_KEYWORDS: dict[str, list[str]] = {
    "sports": ["cricket", "football", "soccer", "afl", "nrl", "a-league", "tennis", "formula 1", "formula one",
               "grand prix", "f1", "olympic", "fifa", "world cup", "premier league", "test match", "t20", "odi",
               "wicket", "innings", "nba", "basketball", "rugby", "golf", "grand slam", "socceroos", "matildas",
               "wallabies", "kangaroos", "big bash", "ipl", "champions league", "coach", "batting", "bowler"],
    "cybersecurity": ["cyber", "ransomware", "data breach", "hacker", "hackers", "hacked", "malware", "phishing",
                      "vulnerability", "vulnerabilities", "zero-day", "cve-", "ddos", "spyware", "botnet",
                      "security advisory", "infostealer", "exploit"],
    "technology": ["artificial intelligence", " ai ", "ai-", "openai", "anthropic", "chatgpt", "claude", "gemini",
                   "microsoft", "google", "apple", "meta ", "nvidia", "amazon", "semiconductor", "chip", "chips",
                   "software", "robot", "robotics", "quantum computing", "cloud computing", "smartphone",
                   "startup", "tech ", "technology", "data centre", "data center"],
    "science": ["study finds", "researchers", "scientists", "research", "nasa", "space", "telescope", "planet",
                "asteroid", "species", "fossil", "vaccine", "clinical trial", "genome", "physics", "journal",
                "astronomers", "spacecraft", "rocket", "mars", "moon"],
    "environment": ["climate", "emissions", "bushfire", "wildfire", "flood", "cyclone", "hurricane", "drought",
                    "heatwave", "earthquake", "renewable", "solar", "wind farm", "coral", "conservation",
                    "biodiversity", "cop3", "net zero", "pollution"],
    "business": ["shares", "stocks", "asx", "wall street", "inflation", "interest rate", "cash rate", "economy",
                 "gdp", "earnings", "profit", "revenue", "tariff", "trade", "merger", "acquisition", "ipo",
                 "bank", "reserve bank", "federal reserve", "oil price", "unemployment", "jobs data", "bond"],
}

# Sections whose keyword match overrides a regional feed hint (an AFL result from
# ABC's general feed belongs in Sports, an RBA decision stays in Australia).
OVERRIDE_TOPICS = ("sports", "cybersecurity", "technology", "science")

REGION_TO_SECTION = {"australia": "australia", "nepal": "nepal", "united states": "united_states"}

HARD_NEWS = ["prime minister", "president", "government", "parliament", "minister", "election", "court",
             "senate", "congress", "law", "bill", "budget", "killed", "dead", "war", "ceasefire", "attack",
             "missile", "sanction", "summit", "treaty", "interest rate", "inflation", "recession", "earthquake",
             "evacuat", "emergency", "investigation", "charged", "resign", "reserve bank", "rastra bank",
             "white house", "premier", "policy", "outbreak"]

SOFT_CONTENT = re.compile(
    r"\b(quiz|recipe|horoscope|crossword|wordle|podcast|watch live|live updates|live:|as it happened|"
    r"in pictures|photos of the|review:|best .* to buy|deals?|celebrity|kardashian|royal baby|"
    r"opinion|editorial|letters?:|newsletter|sponsored|advertisement|what to stream|tv guide|apod)\b"
    r"|[–—-]\s*live\s*$",
    re.I,
)

STOPWORDS = set("""about after again against also amid among another because been before being between both
could does doing during each from further have having here into just last like made make many more most much
must near next once only other over said says same should since some such than that their them then there these
they this those through under until very what when where which while will with would your know year years week
first""".split())


def keywords(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower())
    out = set()
    for w in words:
        if len(w) < 4 or w in STOPWORDS:
            continue
        for suffix in ("ing", "es", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                break
        out.add(w)
    return out


def same_story(a: set[str], b: set[str]) -> bool:
    """Different headlines about the same event share most of their key words."""
    shared = len(a & b)
    return shared >= 3 and shared / max(1, min(len(a), len(b))) >= 0.5


GENERAL_HINTS = ("", "australia", "nepal", "united_states", "top_global", "world_politics", "other", "society")

_TOPIC_RE = {topic: re.compile(r"\b(" + "|".join(re.escape(k.strip()) for k in words) + r")\b", re.I)
             for topic, words in TOPIC_KEYWORDS.items()}


def _text(a: Article) -> str:
    return f" {a.title} {a.summary} ".lower()


def classify_section(a: Article, section_keys: list[str]) -> str:
    """Topical feeds keep their section; general/regional items are moved to
    a topical section when the headline clearly belongs there."""
    if a.section_hint in section_keys and a.section_hint not in GENERAL_HINTS:
        return a.section_hint
    headline = a.title
    for topic in OVERRIDE_TOPICS:
        if topic in section_keys and _TOPIC_RE[topic].search(headline):
            return topic
    if a.section_hint in section_keys:
        return a.section_hint
    region_section = REGION_TO_SECTION.get((a.region_hint or "").lower())
    if region_section:
        return region_section
    for topic in OVERRIDE_TOPICS + ("business", "environment"):
        if topic in section_keys and _TOPIC_RE[topic].search(headline):
            return topic
    return "world_politics"


def score(a: Article, now: datetime) -> float:
    text = _text(a)
    s = {1: 3.0, 2: 2.0}.get(a.tier, 1.0)
    s += 1.5 * min(len(a.corroborating), 4)                # widely reported = important
    if a.published:
        age_h = max(0.0, (now - a.published).total_seconds() / 3600)
        s += max(0.0, 1.0 - age_h / 24)                    # fresher is better
    if a.summary:
        s += 0.5
    s += min(2, sum(1 for k in HARD_NEWS if k in text)) * 0.75
    return round(s, 2)


def is_soft(a: Article) -> bool:
    return bool(SOFT_CONTENT.search(a.title)) or len(a.title) < 15


def build_free_digest(
    settings: Settings,
    candidates: list[Article],
    now: datetime | None = None,
) -> tuple[list[Story], dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    keys = settings.section_keys
    usable = [a for a in candidates if not is_soft(a) and (a.language or "en") == "en"]
    scored = sorted(((score(a, now), a) for a in usable), key=lambda x: -x[0])

    buckets: dict[str, list[tuple[float, Article]]] = {k: [] for k in keys}
    used: set[str] = set()
    chosen: list[tuple[set[str], Article]] = []

    def merge_if_duplicate(a: Article) -> bool:
        """If an already-chosen story covers the same event, add this one as an extra source."""
        kw = keywords(a.title)
        for other_kw, other in chosen:
            if same_story(kw, other_kw):
                if a.domain != other.domain and len(other.corroborating) < 6:
                    other.corroborating.append({"source": a.source, "url": a.url, "title": a.title})
                return True
        return False

    def take(section: str, sc: float, a: Article) -> None:
        buckets[section].append((sc, a))
        used.add(a.id)
        chosen.append((keywords(a.title), a))

    # Top global: the most widely reported, highest-scoring stories of the day.
    if "top_global" in keys:
        top_max = settings.section("top_global")["target_max"]
        for sc, a in scored:
            if len(buckets["top_global"]) >= top_max:
                break
            if len(a.corroborating) >= 1 and a.tier <= 2 and not merge_if_duplicate(a):
                take("top_global", sc, a)

    for sc, a in scored:
        if a.id in used or merge_if_duplicate(a):
            continue
        section = classify_section(a, keys)
        if section == "top_global":
            section = "world_politics"
        limit = settings.section(section)["target_max"]
        if len(buckets[section]) < limit:
            take(section, sc, a)

    stories: list[Story] = []
    n = 0
    for section in settings.sections:
        for sc, a in buckets[section["key"]]:
            n += 1
            stories.append(_to_story(f"S{n:02d}", section, a, sc, ZoneInfo(settings.timezone)))

    return stories, _front_page(settings, stories, buckets)


def _to_story(sid: str, section: dict[str, Any], a: Article, sc: float, tz: ZoneInfo) -> Story:
    outlets = len(a.corroborating) + 1
    sources = [SourceLink(title=a.title, url=a.url, kind="article", publisher=a.source)]
    sources += [SourceLink(title=c["title"], url=c["url"], kind="corroborating", publisher=c["source"])
                for c in a.corroborating]
    return Story(
        id=sid,
        section=section["key"],
        headline=a.title,
        country_region=a.region_hint or "World",
        category=section["title"],
        event_date="",
        event_time="",
        published_date=a.published.astimezone(tz).strftime("%Y-%m-%d %-I:%M %p %Z") if a.published else "Not stated",
        date_note="",
        what_happened=a.summary or "",
        background="",
        why_it_matters="",
        impacts=[],
        country_impact=[],
        what_next="",
        impact_level="",
        impact_reason="",
        verification=f"Reported by {outlets} outlets" if outlets > 1 else "Single-source report",
        sources=sources,
        importance=int(sc),
        article_ids=[a.id],
    )


def _front_page(settings: Settings, stories: list[Story], buckets: dict[str, Any]) -> dict[str, Any]:
    def ref(s: Story, **extra: Any) -> dict[str, Any]:
        return {"story_id": s.id, "headline": s.headline, "anchor": f"story-{s.id}", "url": s.primary_url, **extra}

    ranked = sorted(stories, key=lambda s: (-len(s.sources), -s.importance))
    top = []
    for s in ranked[:5]:
        pubs = [l.publisher for l in s.sources if l.publisher][:3]
        why = f"Reported by {len(s.sources)} outlet{'s' if len(s.sources) > 1 else ''}"
        why += f", including {', '.join(pubs)}." if pubs else "."
        top.append(ref(s, why_it_matters=why))

    tech_watch = []
    tech_stories = [s for s in stories if s.section in ("technology", "cybersecurity", "top_global", "business")]
    for company in settings.get("technology_watch", []) or []:
        pattern = re.compile(rf"\b{re.escape(company)}\b", re.I)
        match = next((s for s in tech_stories if pattern.search(s.headline + " " + s.what_happened)), None)
        if match:
            tech_watch.append(ref(match, company=company, update=match.headline))
    return {"executive_summary": "", "top_developments": top, "technology_watch": tech_watch}
