"""Fetches the body text of selected articles so the AI analyses the actual
reporting, not just the headline. Also extracts links to official/primary
sources (government sites, journals, advisories) that the article cites.

Paywalled or blocked pages are fine: the RSS summary is used instead.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests
import trafilatura

from .config import Settings
from .models import Article
from .utils import truncate

log = logging.getLogger(__name__)


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):  # type: ignore[override]
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):  # type: ignore[override]
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):  # type: ignore[override]
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


def is_official_domain(host: str, suffixes: list[str]) -> bool:
    host = (host or "").lower().removeprefix("www.")
    for suffix in suffixes:
        s = suffix.lower().lstrip(".")
        if host == s or host.endswith("." + s):
            return True
    return False


def extract_official_links(html: str, base_url: str, suffixes: list[str], limit: int = 5) -> list[dict[str, str]]:
    parser = _LinkParser()
    try:
        parser.feed(html)
    except Exception:  # malformed HTML
        return []
    own_host = (urlparse(base_url).hostname or "").lower()
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, anchor in parser.links:
        url = urljoin(base_url, href)
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or parts.hostname == own_host:
            continue
        if not is_official_domain(parts.hostname or "", suffixes):
            continue
        clean = url.split("#")[0]
        if clean in seen:
            continue
        seen.add(clean)
        found.append({"url": clean, "anchor": truncate(anchor or parts.hostname or "", 120)})
        if len(found) >= limit:
            break
    return found


class ArticleFetcher:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", settings.get("collection.user_agent", "GlobalDailyIntelligence/1.0"))
        self.max_chars = int(settings.get("fetching.max_chars_per_article", 3500))
        self.timeout = settings.get("fetching.timeout_seconds", 15)
        self.suffixes = settings.get("validation.official_domain_suffixes", []) or []

    def enrich(self, articles: list[Article]) -> None:
        if not self.settings.get("fetching.enabled", True) or not articles:
            return
        workers = int(self.settings.get("fetching.concurrency", 6))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(self._fetch_one, articles))
        log.info("Fetched article text for %d/%d articles", sum(results), len(articles))

    def _fetch_one(self, article: Article) -> bool:
        try:
            resp = self.session.get(article.url, timeout=self.timeout, allow_redirects=True)
            if resp.status_code >= 400 or "html" not in resp.headers.get("Content-Type", "html"):
                return False
            html = resp.text
        except requests.RequestException as exc:
            log.debug("Could not fetch %s: %s", article.url, exc)
            return False
        text = trafilatura.extract(html, include_comments=False, include_tables=False, favor_precision=True) or ""
        if text:
            article.text = truncate(text, self.max_chars)
        article.official_links = extract_official_links(html, resp.url, self.suffixes)
        return bool(text)
