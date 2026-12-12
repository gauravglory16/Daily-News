"""Removes duplicate, outdated and previously-sent articles.

* Exact duplicates: same canonical URL (tracking parameters stripped).
* Near duplicates: headlines that are almost the same (rapidfuzz), e.g. the
  same wire story syndicated by several outlets. The best-tier copy is kept and
  the others are recorded as ``corroborating`` sources - useful evidence for
  cross-checking.
* Already sent: URLs / headlines used in a previous newsletter are excluded.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from rapidfuzz import fuzz

from .models import Article

log = logging.getLogger(__name__)

_TRACKING_PARAMS = re.compile(
    r"^(utm_.*|fbclid|gclid|dclid|mc_cid|mc_eid|ref|ref_src|cmpid|cmp|ocid|rss|src|sr_share|smid|taid|at_.*|ito|guccounter|outputType)$",
    re.I,
)
_NORMALISE_TITLE = re.compile(r"[^a-z0-9 ]+")
_SUFFIX = re.compile(r"\s[-|–—]\s[^-|–—]{2,40}$")  # " - BBC News", " | Reuters"


def canonical_url(url: str) -> str:
    parts = urlparse(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("amp.").removeprefix("m.")
    path = re.sub(r"/(amp|output=amp)/?$", "", parts.path or "/").rstrip("/") or "/"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)))
    return urlunparse(("https", host, path, "", query, ""))


def normalise_title(title: str) -> str:
    title = _SUFFIX.sub("", title.strip())
    return re.sub(r"\s+", " ", _NORMALISE_TITLE.sub(" ", title.lower())).strip()


class Deduplicator:
    def __init__(self, similarity_threshold: int = 86, require_date: bool = False) -> None:
        self.threshold = similarity_threshold
        self.require_date = require_date

    def run(
        self,
        articles: list[Article],
        since: datetime,
        sent_urls: set[str] | None = None,
        sent_titles: list[str] | None = None,
    ) -> list[Article]:
        sent_urls = sent_urls or set()
        sent_titles = [normalise_title(t) for t in (sent_titles or [])]
        stats = {"input": len(articles), "outdated": 0, "undated": 0, "already_sent": 0,
                 "same_url": 0, "similar_title": 0}

        # 1. Freshness and previously-sent filter
        fresh: list[Article] = []
        for art in articles:
            art.canonical_url = canonical_url(art.url)
            if art.published is None:
                if self.require_date:
                    stats["undated"] += 1
                    continue
            elif art.published < since:
                stats["outdated"] += 1
                continue
            if art.canonical_url in sent_urls:
                stats["already_sent"] += 1
                continue
            fresh.append(art)

        # Best sources first, so they become the "primary" copy of a cluster.
        fresh.sort(key=lambda a: (a.tier, a.published is None, -(a.published.timestamp() if a.published else 0)))

        # 2. Exact URL duplicates
        by_url: dict[str, Article] = {}
        for art in fresh:
            existing = by_url.get(art.canonical_url)
            if existing:
                stats["same_url"] += 1
                if not existing.summary and art.summary:
                    existing.summary = art.summary
                if not existing.topic_hint and art.topic_hint:
                    existing.topic_hint = art.topic_hint
                if not existing.image and art.image:
                    existing.image = art.image
                continue
            by_url[art.canonical_url] = art

        # 3. Near-duplicate headlines (and headlines already sent before)
        kept: list[Article] = []
        kept_titles: list[str] = []
        for art in by_url.values():
            norm = normalise_title(art.title)
            if len(norm) < 12:
                kept.append(art)
                kept_titles.append(norm)
                continue
            if any(fuzz.token_set_ratio(norm, t) >= max(self.threshold, 92) for t in sent_titles):
                stats["already_sent"] += 1
                continue
            match = next((i for i, t in enumerate(kept_titles)
                          if len(t) >= 12 and fuzz.token_set_ratio(norm, t) >= self.threshold), None)
            if match is not None:
                stats["similar_title"] += 1
                primary = kept[match]
                if not primary.image and art.image:
                    primary.image = art.image
                if art.domain != primary.domain and len(primary.corroborating) < 6:
                    primary.corroborating.append({"source": art.source, "url": art.url, "title": art.title})
                continue
            kept.append(art)
            kept_titles.append(norm)

        stats["output"] = len(kept)
        log.info("Deduplication: %s", stats)
        return kept
