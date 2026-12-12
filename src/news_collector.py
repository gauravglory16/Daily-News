"""News discovery from RSS/Atom feeds, the GDELT DOC API and (optionally) NewsAPI.

Each provider implements ``NewsSource.collect``. To add a provider, subclass
``NewsSource`` and add it to ``SOURCE_REGISTRY``.
"""

from __future__ import annotations

import calendar
import html
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import feedparser
import requests
from dateutil import parser as dateparser

from .config import Secrets, Settings
from .models import Article
from .utils import retry, to_utc, truncate

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    text = html.unescape(_TAG_RE.sub(" ", value))
    return re.sub(r"\s+", " ", text).strip()


_IMG_SRC = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def safe_image(url: str | None) -> str:
    """Only absolute https image URLs (the site is served over https)."""
    url = (url or "").strip()
    if not url.startswith("https://") or len(url) > 1000 or " " in url:
        return ""
    lowered = url.lower().split("?")[0]
    if any(lowered.endswith(ext) for ext in (".mp4", ".mp3", ".m3u8", ".pdf")):
        return ""
    if any(bad in lowered for bad in ("pixel", "tracking", "1x1", "spacer", "blank.gif", "feedburner")):
        return ""
    return url


def entry_image(entry: Any) -> str:
    """Picture from an RSS/Atom entry: media:content, media:thumbnail, enclosure, or <img> in the HTML."""
    candidates: list[str] = []
    for media in entry.get("media_content", []) or []:
        if media.get("medium", "image") == "image" or "image" in (media.get("type") or ""):
            candidates.append(media.get("url"))
    for thumb in entry.get("media_thumbnail", []) or []:
        candidates.append(thumb.get("url"))
    for enc in entry.get("enclosures", []) or entry.get("links", []) or []:
        if "image" in (enc.get("type") or ""):
            candidates.append(enc.get("href") or enc.get("url"))
    for html_field in [entry.get("summary", "")] + [c.get("value", "") for c in entry.get("content", []) or []]:
        m = _IMG_SRC.search(html_field or "")
        if m:
            candidates.append(html.unescape(m.group(1)))
    for c in candidates:
        if safe_image(c):
            return safe_image(c)
    return ""


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


@dataclass
class CollectionReport:
    ok: dict[str, int] = field(default_factory=dict)       # source name -> item count
    failed: dict[str, str] = field(default_factory=dict)   # source name -> error

    def merge(self, other: "CollectionReport") -> None:
        self.ok.update(other.ok)
        self.failed.update(other.failed)


class NewsSource:
    name = "base"

    def __init__(self, settings: Settings, secrets: Secrets, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.secrets = secrets
        self.session = session or make_session(settings)
        self.timeout = settings.get("collection.request_timeout_seconds", 20)

    def enabled(self) -> bool:
        return bool(self.settings.get(f"collection.providers.{self.name}.enabled", False))

    def collect(self, since: datetime) -> tuple[list[Article], CollectionReport]:
        raise NotImplementedError


def make_session(settings: Settings) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": settings.get("collection.user_agent", "GlobalDailyIntelligence/1.0"),
        "Accept": "application/rss+xml, application/atom+xml, application/xml, application/json, text/html;q=0.9, */*;q=0.8",
    })
    return session


# --------------------------------------------------------------------------- RSS
class RSSSource(NewsSource):
    name = "rss"

    def collect(self, since: datetime) -> tuple[list[Article], CollectionReport]:
        report = CollectionReport()
        articles: list[Article] = []
        feeds = self.settings.feeds
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda f: self._collect_feed(f, since), feeds))
        for feed, (items, error) in zip(feeds, results):
            if error:
                report.failed[feed["name"]] = error
            else:
                report.ok[feed["name"]] = len(items)
                articles.extend(items)
        return articles, report

    def _collect_feed(self, feed: dict[str, Any], since: datetime) -> tuple[list[Article], str | None]:
        try:
            content = self._fetch(feed["url"])
        except Exception as exc:  # network / HTTP errors
            log.warning("Feed failed: %s (%s)", feed["name"], exc)
            return [], str(exc)[:200]
        parsed = feedparser.parse(content)
        if parsed.bozo and not parsed.entries:
            return [], f"unparseable feed: {parsed.bozo_exception}"[:200]
        limit = self.settings.get("collection.max_items_per_feed", 40)
        items: list[Article] = []
        for entry in parsed.entries[:limit]:
            article = self.entry_to_article(entry, feed)
            if article is None:
                continue
            if article.published and article.published < since:
                continue
            items.append(article)
        return items, None

    @retry(attempts=2, base_delay=2, exceptions=(requests.RequestException,))
    def _fetch(self, url: str) -> bytes:
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        return resp.content

    def entry_to_article(self, entry: Any, feed: dict[str, Any]) -> Article | None:
        link = entry.get("link") or ""
        title = clean_text(entry.get("title"))
        if not link.startswith(("http://", "https://")) or not title:
            return None
        published = None
        for key in ("published_parsed", "updated_parsed"):
            if entry.get(key):
                published = datetime.fromtimestamp(calendar.timegm(entry[key]), tz=timezone.utc)
                break
        summary = clean_text(entry.get("summary") or entry.get("description"))
        domain = domain_of(link)
        return Article(
            title=title,
            url=link,
            source=feed["name"],
            domain=domain,
            published=published,
            summary=truncate(summary, 600),
            region_hint=feed.get("region", "World"),
            topic_hint=feed.get("topic", ""),
            provider="rss",
            language=feed.get("language", "en"),
            tier=self.settings.source_tier(domain),
            image=entry_image(entry),
        )


# --------------------------------------------------------------------------- GDELT
class GDELTSource(NewsSource):
    """GDELT DOC 2.0 API - free, no key. https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/"""

    name = "gdelt"
    endpoint = "https://api.gdeltproject.org/api/v2/doc/doc"

    def collect(self, since: datetime) -> tuple[list[Article], CollectionReport]:
        report = CollectionReport()
        articles: list[Article] = []
        cfg = self.settings.get("collection.providers.gdelt", {}) or {}
        gap = float(cfg.get("min_seconds_between_requests", 6))
        hours = max(1, int((datetime.now(timezone.utc) - since).total_seconds() // 3600))
        for i, q in enumerate(cfg.get("queries", []) or []):
            label = f"GDELT: {q['query']}"
            if i:
                time.sleep(gap)  # respect GDELT's rate limit
            try:
                data = self._query(q["query"], hours, int(cfg.get("max_records", 75)))
            except Exception as exc:
                log.warning("GDELT query failed (%s): %s", q["query"], exc)
                report.failed[label] = str(exc)[:200]
                continue
            items = [a for a in (self.item_to_article(it, q.get("region", "World")) for it in data) if a]
            items = [a for a in items if not a.published or a.published >= since]
            report.ok[label] = len(items)
            articles.extend(items)
        return articles, report

    @retry(attempts=2, base_delay=15, exceptions=(requests.RequestException, ValueError))
    def _query(self, query: str, hours: int, max_records: int) -> list[dict[str, Any]]:
        params = {
            "query": query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": str(max_records),
            "timespan": f"{hours}h",
            "sort": "HybridRel",
        }
        resp = self.session.get(self.endpoint, params=params, timeout=self.timeout)
        resp.raise_for_status()
        text = resp.text.strip()
        if not text:
            return []
        if not text.startswith("{"):
            # GDELT returns plain-text errors (e.g. rate limiting) with HTTP 200
            raise ValueError(f"GDELT error: {text[:120]}")
        return resp.json().get("articles", []) or []

    def item_to_article(self, item: dict[str, Any], region: str) -> Article | None:
        url, title = item.get("url") or "", clean_text(item.get("title"))
        if not url.startswith(("http://", "https://")) or not title:
            return None
        published = None
        if item.get("seendate"):
            try:
                published = datetime.strptime(item["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                published = None
        domain = (item.get("domain") or domain_of(url)).lower().removeprefix("www.")
        language = (item.get("language") or "English").lower()
        return Article(
            title=title,
            url=url,
            source=domain,
            domain=domain,
            published=published,
            summary="",
            region_hint=region,
            provider="gdelt",
            language="en" if language == "english" else language,
            tier=self.settings.source_tier(domain),
            image=safe_image(item.get("socialimage")),
        )


# --------------------------------------------------------------------------- NewsAPI
class NewsAPISource(NewsSource):
    """https://newsapi.org - only used when NEWS_API_KEY is set."""

    name = "newsapi"
    base = "https://newsapi.org/v2"

    def enabled(self) -> bool:
        return super().enabled() and bool(self.secrets.news_api_key)

    def collect(self, since: datetime) -> tuple[list[Article], CollectionReport]:
        report = CollectionReport()
        articles: list[Article] = []
        cfg = self.settings.get("collection.providers.newsapi", {}) or {}
        requests_to_make: list[tuple[str, str, dict[str, str], str]] = []
        for th in cfg.get("top_headlines", []) or []:
            params = {k: v for k, v in th.items() if k in ("country", "category")}
            params["pageSize"] = "50"
            requests_to_make.append(("top-headlines", f"NewsAPI top {params}", params, th.get("region", "World")))
        for ev in cfg.get("everything", []) or []:
            params = {"q": ev["q"], "from": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "language": "en",
                      "sortBy": "publishedAt", "pageSize": "50"}
            requests_to_make.append(("everything", f"NewsAPI everything {ev['q']}", params, ev.get("region", "World")))
        for endpoint, label, params, region in requests_to_make:
            try:
                data = self._get(endpoint, params)
            except Exception as exc:
                report.failed[label] = str(exc)[:200]
                continue
            items = [a for a in (self.item_to_article(it, region) for it in data) if a]
            items = [a for a in items if not a.published or a.published >= since]
            report.ok[label] = len(items)
            articles.extend(items)
        return articles, report

    @retry(attempts=2, base_delay=3, exceptions=(requests.RequestException,))
    def _get(self, endpoint: str, params: dict[str, str]) -> list[dict[str, Any]]:
        # Key goes in a header, never in the URL, so it can't leak into logs.
        resp = self.session.get(f"{self.base}/{endpoint}", params=params, timeout=self.timeout,
                                headers={"X-Api-Key": self.secrets.news_api_key or ""})
        if resp.status_code == 429:
            raise requests.HTTPError("NewsAPI rate limit reached")
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("status") != "ok":
            raise requests.HTTPError(f"NewsAPI error: {payload.get('code')}")
        return payload.get("articles", []) or []

    def item_to_article(self, item: dict[str, Any], region: str) -> Article | None:
        url, title = item.get("url") or "", clean_text(item.get("title"))
        if not url.startswith(("http://", "https://")) or not title or title == "[Removed]":
            return None
        published = None
        if item.get("publishedAt"):
            try:
                published = to_utc(dateparser.isoparse(item["publishedAt"]))
            except (ValueError, OverflowError):
                published = None
        domain = domain_of(url)
        return Article(
            title=title,
            url=url,
            source=(item.get("source") or {}).get("name") or domain,
            domain=domain,
            published=published,
            summary=truncate(clean_text(item.get("description")), 600),
            region_hint=region,
            provider="newsapi",
            tier=self.settings.source_tier(domain),
            image=safe_image(item.get("urlToImage")),
        )


SOURCE_REGISTRY: dict[str, type[NewsSource]] = {
    "rss": RSSSource,
    "gdelt": GDELTSource,
    "newsapi": NewsAPISource,
}


def collect_all(settings: Settings, secrets: Secrets, since: datetime) -> tuple[list[Article], CollectionReport]:
    """Run every enabled provider. A failing provider never stops the run."""
    session = make_session(settings)
    report = CollectionReport()
    articles: list[Article] = []
    for name, cls in SOURCE_REGISTRY.items():
        source = cls(settings, secrets, session)
        if not source.enabled():
            log.info("Provider %s disabled or not configured", name)
            continue
        start = time.monotonic()
        try:
            items, sub = source.collect(since)
        except Exception as exc:  # defensive: provider bug
            log.exception("Provider %s crashed", name)
            report.failed[name] = str(exc)[:200]
            continue
        report.merge(sub)
        articles.extend(items)
        log.info("Provider %s: %d articles from %d sources (%d failed) in %.1fs",
                 name, len(items), len(sub.ok), len(sub.failed), time.monotonic() - start)
    if not articles:
        raise RuntimeError("No articles collected from any provider - check network and feeds")
    return articles, report


def check_feeds(settings: Settings, secrets: Secrets) -> CollectionReport:
    """Used by `--check-feeds`: fetch every feed once and report its health."""
    since = datetime.now(timezone.utc) - timedelta(days=7)
    _, report = RSSSource(settings, secrets).collect(since)
    return report
