"""Validates source links before they are emailed.

Rules
* Only http(s) URLs with a real public hostname; no credentials, IPs, localhost
  or blocked shorteners/aggregators.
* Every URL in the newsletter must come from the collected articles (the AI
  references articles by id and never writes URLs itself), so links cannot be
  invented. This module checks that the links actually resolve.
* 401/403/429/451 usually mean a paywall or bot protection, not a dead link,
  so those are kept and marked "restricted". 404/410 and DNS failures are
  removed. A story left with no working link is dropped.
"""

from __future__ import annotations

import ipaddress
import logging
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

from .config import Settings
from .models import Story

log = logging.getLogger(__name__)

RESTRICTED_STATUSES = {401, 402, 403, 405, 406, 429, 451, 999}
BROKEN_STATUSES = {404, 410}


def is_valid_url(url: str, blocked_domains: list[str] | None = None) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    host = parts.hostname.lower()
    if host == "localhost" or "." not in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False  # raw IP addresses are not news sources
    except ValueError:
        pass
    for blocked in blocked_domains or []:
        if host == blocked or host.endswith("." + blocked):
            return False
    return True


def classify_status(status: int) -> str:
    if status < 400:
        return "ok"
    if status in RESTRICTED_STATUSES:
        return "restricted"
    if status in BROKEN_STATUSES:
        return "broken"
    if status >= 500:
        return "unchecked"  # server hiccup - don't punish the link
    return "broken"


class SourceValidator:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", settings.get("collection.user_agent", "GlobalDailyIntelligence/1.0"))
        self.timeout = settings.get("validation.timeout_seconds", 12)
        self.blocked = settings.get("validation.blocked_domains", []) or []
        self._cache: dict[str, str] = {}

    def check_url(self, url: str) -> str:
        if url in self._cache:
            return self._cache[url]
        if not is_valid_url(url, self.blocked):
            status = "broken"
        else:
            status = self._probe(url)
        self._cache[url] = status
        return status

    def _probe(self, url: str) -> str:
        try:
            resp = self.session.head(url, timeout=self.timeout, allow_redirects=True)
            if resp.status_code in (405, 403, 400) or resp.status_code >= 500:
                # Many sites reject HEAD; confirm with a streamed GET.
                resp = self.session.get(url, timeout=self.timeout, allow_redirects=True, stream=True)
                resp.close()
            return classify_status(resp.status_code)
        except requests.exceptions.ConnectionError as exc:
            # DNS failure / refused connection => broken; other transient errors => unchecked
            return "broken" if "Name or service not known" in str(exc) or "NameResolution" in str(exc) else "unchecked"
        except requests.RequestException:
            return "unchecked"

    def validate_stories(self, stories: list[Story]) -> tuple[list[Story], list[str]]:
        """Checks every link; returns (stories with at least one usable link, notes)."""
        notes: list[str] = []
        if self.settings.get("validation.check_links", True):
            urls = sorted({link.url for story in stories for link in story.sources})
            workers = int(self.settings.get("validation.concurrency", 8))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                statuses = dict(zip(urls, pool.map(self.check_url, urls)))
        else:
            statuses = {link.url: ("unchecked" if is_valid_url(link.url, self.blocked) else "broken")
                        for story in stories for link in story.sources}

        kept: list[Story] = []
        for story in stories:
            for link in story.sources:
                link.status = statuses.get(link.url, "unchecked")
            story.sources = [l for l in story.sources if l.status != "broken"]
            if not story.sources:
                notes.append(f"Dropped '{story.headline}': no working source link")
                log.warning("Dropping story with no working links: %s", story.headline)
                continue
            # Original article first, then official, then corroborating.
            order = {"article": 0, "official": 1, "corroborating": 2}
            story.sources.sort(key=lambda l: order.get(l.kind, 3))
            kept.append(story)
        broken = sum(1 for s in statuses.values() if s == "broken")
        log.info("Link validation: %d links checked, %d broken, %d stories kept of %d",
                 len(statuses), broken, len(kept), len(stories))
        return kept, notes
