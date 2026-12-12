"""Publishes each edition as a web page for GitHub Pages.

    docs/index.html              list of all editions (newest first)
    docs/2026-12-12/index.html   the edition for that date
    docs/editions.json           metadata used to build the index

With GitHub Pages enabled, an edition lives at
    https://<user>.github.io/<repo>/2026-12-12/
"""

from __future__ import annotations

import logging
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import Settings
from .models import Newsletter
from .utils import load_json, save_json

log = logging.getLogger(__name__)

DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SitePublisher:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.site_dir = settings.root / settings.get("site.dir", "docs")
        self.keep_days = int(settings.get("site.keep_days", 0) or 0)
        self.env = Environment(loader=FileSystemLoader(str(settings.root / "templates")),
                               autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)

    @property
    def editions_file(self) -> Path:
        return self.site_dir / "editions.json"

    def publish(self, nl: Newsletter, html: str) -> Path:
        page_dir = self.site_dir / nl.local_date
        page_dir.mkdir(parents=True, exist_ok=True)
        page = page_dir / "index.html"
        page.write_text(html, encoding="utf-8")
        (self.site_dir / ".nojekyll").touch()

        meta = load_json(self.editions_file, {"editions": []})
        editions = [e for e in meta["editions"] if e["date"] != nl.local_date]
        top = [t["headline"] for t in nl.top_developments[:3]] or [s.headline for s in nl.all_stories()[:3]]
        editions.append({
            "date": nl.local_date,
            "label": nl.date_label,
            "edition": nl.edition,
            "stories": nl.story_count,
            "mode": nl.mode,
            "highlights": top,
        })
        editions.sort(key=lambda e: e["date"], reverse=True)
        editions = self._prune(editions)
        meta["editions"] = editions
        save_json(self.editions_file, meta)
        self._write_index(editions)
        log.info("Published %s (%d editions in archive)", page, len(editions))
        return page

    def _prune(self, editions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self.keep_days:
            return editions
        newest = date.fromisoformat(editions[0]["date"])
        kept = []
        for e in editions:
            if (newest - date.fromisoformat(e["date"])).days < self.keep_days:
                kept.append(e)
            else:
                path = self.site_dir / e["date"]
                if path.is_dir() and DATE_DIR.match(path.name):
                    shutil.rmtree(path)
        return kept

    def _write_index(self, editions: list[dict[str, Any]]) -> None:
        by_month: dict[str, list[dict[str, Any]]] = {}
        for e in editions:
            month = date.fromisoformat(e["date"]).strftime("%B %Y")
            by_month.setdefault(month, []).append(e)
        html = self.env.get_template("site_index.html").render(
            title=self.settings.get("newsletter.title", "GLOBAL DAILY INTELLIGENCE"),
            subtitle=self.settings.get("newsletter.subtitle", ""),
            latest=editions[0] if editions else None,
            months=by_month,
            tz=self.settings.timezone,
        )
        (self.site_dir / "index.html").write_text(html, encoding="utf-8")
