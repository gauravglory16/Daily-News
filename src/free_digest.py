"""Free mode: builds the briefing WITHOUT any paid AI.

Stories are chosen by transparent rules instead of a language model:

* Country: the feed's region (Australia / Nepal / United States / World); for
  World feeds, a story is moved to a country block when its headline clearly
  concerns that country (e.g. "Kathmandu", "Albanese", "White House").
* Topic: politics, economy, society, science (incl. technology, cyber and
  environment) or sports, from the feed's topic or headline keywords.
* Importance score: source reputation tier + how many outlets reported the
  same story + recency + "hard news" keywords. Only the highest-scoring stories
  above ``free_mode.min_score`` are kept. Soft content (quizzes, live blogs,
  reviews, podcasts...) is skipped.
* Text and pictures: the publisher's own headline, summary and image, unchanged.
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
               "wallabies", "kangaroos", "big bash", "ipl", "champions league", "coach", "batting", "bowler",
               "runs", "qualifier", "squad", "striker", "medal", "championship", "tournament", "match",
               "semi-final", "quarter-final", "nba cup", "wembanyama", "boxing", "fury"],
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
TOPIC_ORDER = ("sports", "science", "economy", "politics")   # first keyword match wins; else society

POLITICS_WORDS = ["politics", "political", "politician", "government", "minister", "parliament", "election", "elections", "senate", "congress", "president",
                  "premier", "party", "policy", "court", "law", "bill", "vote", "voters", "campaign", "opposition",
                  "coalition", "labor", "liberal", "greens", "republican", "republicans", "democrat", "democrats",
                  "white house", "trump", "albanese", "dutton", "ley", "allan", "prime minister", "mp", "mps",
                  "council", "ceasefire", "war", "military", "army", "troops", "missile", "strike", "strikes",
                  "sanctions", "diplomat", "diplomatic", "treaty", "summit", "nato", "un ", "embassy", "envoy",
                  "corruption", "commission", "ministry", "cabinet", "governor", "mayor", "legislation", "referendum",
                  "putin", "zelenskyy", "netanyahu", "modi", "xi", "coup", "protest", "protests", "attack",
                  "bomb", "bombing", "terror", "terrorist", "militant", "militants", "rebel", "airstrike", "hostage"]

COUNTRY_MARKERS = {
    "nepal": ["nepal", "nepali", "nepalese", "kathmandu", "pokhara", "lalitpur", "rastra bank"],
    "australia": ["australia", "australian", "australians", "albanese", "canberra", "sydney", "melbourne",
                  "brisbane", "perth", "adelaide", "hobart", "queensland", "nsw", "new south wales", "tasmania",
                  "victorian", "rba", "asx", "afl", "nrl", "socceroos", "matildas", "wallabies"],
    "united_states": ["trump", "white house", "congress", "senate", "pentagon", "washington", "u.s.",
                      "american", "americans", "federal reserve", "wall street", "biden", "republican",
                      "democrat", "new york", "california", "texas", "florida", "nba", "nfl"],
}

HARD_NEWS = ["prime minister", "president", "government", "parliament", "minister", "election", "court",
             "senate", "congress", "law", "bill", "budget", "killed", "dead", "war", "ceasefire", "attack",
             "missile", "sanction", "summit", "treaty", "interest rate", "inflation", "recession", "earthquake",
             "evacuat", "emergency", "investigation", "charged", "resign", "reserve bank", "rastra bank",
             "white house", "premier", "policy", "outbreak"]

SOFT_CONTENT = re.compile(
    r"\b(quiz|recipe|horoscope|crossword|wordle|podcast|watch live|live updates|live:|as it happened|"
    r"in pictures|photos of the|review:|best .* to buy|deals?|celebrity|kardashian|royal baby|"
    r"opinion|editorial|letters?:|newsletter|sponsored|advertisement|what to stream|tv guide|apod|"
    r"telethon|donate|christmas events|gift guide|competition|giveaway|subscribe)\b"
    r"|[–—-]\s*live\s*$"
    r"|\|\s*[A-Z][a-z]+(?:\s+[A-Z][a-z'’-]+)+\s*$",   # "Headline | Author Name" = opinion column
    re.I,
)

STOPWORDS = set("""about after again against also amid among another because been before being between both
could does doing during each from further have having here into just last like made make many more most much
must near next once only other over said says same should since some such than that their them then there these
they this those through under until very what when where which while will with would your know year years week
first""".split())


SYNONYMS = {
    "explosion": "blast", "explosive": "blast", "explode": "blast", "exploded": "blast",
    "killed": "dead", "kill": "dead", "die": "dead", "dies": "dead", "died": "dead", "death": "dead",
    "deaths": "dead", "fatal": "dead", "wounded": "injured", "injuries": "injured", "injure": "injured",
    "facility": "factory", "plant": "factory", "shooting": "attack", "gunman": "attack", "stopgap": "funding",
    "averting": "avert", "averted": "avert", "averts": "avert", "polls": "election", "poll": "election",
}


def keywords(title: str) -> set[str]:
    words = re.findall(r"[a-z]+", title.lower().replace("’", "'"))
    out = set()
    for w in words:
        w = SYNONYMS.get(w, w)
        if len(w) < 4 or w in STOPWORDS:
            continue
        for suffix in ("ing", "es", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                break
        out.add(SYNONYMS.get(w, w))
    return out


def same_story(a: set[str], b: set[str]) -> bool:
    """Different headlines about the same event share most of their key words."""
    shared = len(a & b)
    return shared >= 3 and shared / max(1, min(len(a), len(b))) >= 0.4


TOPIC_KEYWORDS["science"] = (TOPIC_KEYWORDS["science"] + TOPIC_KEYWORDS["technology"]
                             + TOPIC_KEYWORDS["cybersecurity"] + TOPIC_KEYWORDS["environment"])
TOPIC_KEYWORDS["economy"] = TOPIC_KEYWORDS["business"]
TOPIC_KEYWORDS["politics"] = POLITICS_WORDS


def _word_re(words: list[str]) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(k.strip()) for k in words) + r")(?:s|es)?(?![a-z0-9])", re.I)


_TOPIC_RE = {topic: _word_re(TOPIC_KEYWORDS[topic]) for topic in TOPIC_ORDER}
_COUNTRY_RE = {c: _word_re(words) for c, words in COUNTRY_MARKERS.items()}
FOREIGN_PLACES = _word_re([
    "ukraine", "ukrainian", "kyiv", "russia", "russian", "moscow", "kremlin", "serbia", "serbian", "gaza", "israel",
    "israeli", "palestinian", "iran", "iranian", "tehran", "syria", "yemen", "houthi", "lebanon", "iraq", "saudi",
    "china", "chinese", "beijing", "taiwan", "japan", "japanese", "korea", "korean", "pakistan", "bangladesh",
    "sri lanka", "afghanistan", "myanmar", "thailand", "vietnam", "indonesia", "philippines", "malaysia",
    "uk", "britain", "british", "london", "england", "scotland", "france", "french", "paris", "germany", "german",
    "italy", "italian", "spain", "spanish", "europe", "european", "eu", "nato", "africa", "african", "nigeria",
    "sudan", "kenya", "egypt", "brazil", "mexico", "canada", "venezuela", "argentina", "jersey", "zealand",
])
REGION_TO_COUNTRY = {"australia": "australia", "nepal": "nepal", "united states": "united_states", "world": "world"}


def _text(a: Article) -> str:
    return f" {a.title} {a.summary} ".lower()


def classify_country(a: Article, country_keys: list[str]) -> str:
    country = REGION_TO_COUNTRY.get((a.region_hint or "world").lower(), "world")
    title = f" {a.title} "
    if country != "world" and country in _COUNTRY_RE and not _COUNTRY_RE[country].search(title):
        # A national outlet's foreign-news story ("Kyiv car bomb...") belongs in World,
        # unless it is about another focus country.
        if FOREIGN_PLACES.search(title) or any(_COUNTRY_RE[c].search(title) for c in _COUNTRY_RE if c != country):
            country = "world"
    if country == "world":
        # A world feed's story that is clearly about one of the focus countries goes there.
        for c in ("nepal", "australia", "united_states"):
            if c in country_keys and _COUNTRY_RE[c].search(f" {a.title} "):
                return c
    return country if country in country_keys else "world"


def classify_topic(a: Article, topic_keys: list[str]) -> str:
    """The topic whose keywords appear most often in the headline; the feed's
    topic counts as one extra match. Ties: sports > science > economy > politics."""
    title = f" {a.title} "
    best, best_count = "", 0
    for topic in TOPIC_ORDER:
        if topic not in topic_keys:
            continue
        count = len(_TOPIC_RE[topic].findall(title)) + (1 if a.topic_hint == topic else 0)
        if count > best_count:
            best, best_count = topic, count
    if best:
        return best
    if a.topic_hint in topic_keys:
        return a.topic_hint
    return "society" if "society" in topic_keys else topic_keys[0]


def classify_section(a: Article, settings: Settings) -> str:
    country = classify_country(a, [c["key"] for c in settings.countries])
    topic = classify_topic(a, [t["key"] for t in settings.topics])
    return f"{country}_{topic}"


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
    min_score = float(settings.get("free_mode.min_score", 3.0))
    usable = [a for a in candidates if not is_soft(a) and (a.language or "en") == "en"]
    scored = sorted(((score(a, now), a) for a in usable), key=lambda x: -x[0])

    buckets: dict[str, list[tuple[float, Article]]] = {s["key"]: [] for s in settings.sections}
    chosen: list[tuple[set[str], Article]] = []

    def merge_if_duplicate(a: Article) -> bool:
        """If an already-chosen story covers the same event, add this one as an extra source."""
        kw = keywords(a.title)
        for other_kw, other in chosen:
            if same_story(kw, other_kw):
                if a.domain != other.domain and len(other.corroborating) < 6:
                    other.corroborating.append({"source": a.source, "url": a.url, "title": a.title})
                if not other.image and a.image:
                    other.image = a.image
                return True
        return False

    for sc, a in scored:
        if sc < min_score:
            break
        if merge_if_duplicate(a):
            continue
        key = classify_section(a, settings)
        if len(buckets[key]) < settings.section(key)["target_max"]:
            buckets[key].append((sc, a))
            chosen.append((keywords(a.title), a))

    tz = ZoneInfo(settings.timezone)
    stories: list[Story] = []
    n = 0
    for section in settings.sections:
        for sc, a in buckets[section["key"]]:
            n += 1
            stories.append(_to_story(f"S{n:02d}", section, a, sc, tz))
    return stories, _front_page(settings, stories)


def _to_story(sid: str, section: dict[str, Any], a: Article, sc: float, tz: ZoneInfo) -> Story:
    outlets = len(a.corroborating) + 1
    sources = [SourceLink(title=a.title, url=a.url, kind="article", publisher=a.source)]
    sources += [SourceLink(title=c["title"], url=c["url"], kind="corroborating", publisher=c["source"])
                for c in a.corroborating]
    return Story(
        id=sid,
        section=section["key"],
        headline=a.title,
        country_region=section["country_title"],
        category=section["full_title"],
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
        image=a.image,
    )


def _front_page(settings: Settings, stories: list[Story]) -> dict[str, Any]:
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
    tech_stories = [s for s in stories if s.section.endswith(("_science", "_economy"))]
    for company in settings.get("technology_watch", []) or []:
        pattern = re.compile(rf"\b{re.escape(company)}\b", re.I)
        match = next((s for s in tech_stories if pattern.search(s.headline + " " + s.what_happened)), None)
        if match:
            tech_watch.append(ref(match, company=company, update=match.headline))
    return {"executive_summary": "", "top_developments": top, "technology_watch": tech_watch}
