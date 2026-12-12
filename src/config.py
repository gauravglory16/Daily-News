"""Loads config/settings.yaml, config/feeds.yaml and secrets from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Secrets:
    anthropic_api_key: str | None
    news_api_key: str | None
    sender_email: str | None
    sender_password: str | None
    recipient_emails: list[str]
    notify_emails: list[str]

    @classmethod
    def from_env(cls) -> "Secrets":
        def split(value: str | None) -> list[str]:
            return [v.strip() for v in (value or "").replace(";", ",").split(",") if v.strip()]

        recipients = split(os.environ.get("RECIPIENT_EMAIL"))
        return cls(
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
            news_api_key=os.environ.get("NEWS_API_KEY") or None,
            sender_email=os.environ.get("SENDER_EMAIL") or None,
            # Either name works: SENDER_EMAIL_PASSWORD or APP_PASSWORD
            sender_password=os.environ.get("SENDER_EMAIL_PASSWORD") or os.environ.get("APP_PASSWORD") or None,
            recipient_emails=recipients,
            # Failure alerts go to NOTIFY_EMAIL if set, otherwise to the recipients.
            notify_emails=split(os.environ.get("NOTIFY_EMAIL")) or recipients,
        )

    def missing_for_run(self, send_email: bool, use_ai: bool = True) -> list[str]:
        missing = []
        if use_ai and not self.anthropic_api_key:
            missing.append("ANTHROPIC_API_KEY")
        if send_email:
            missing += self.missing_for_email()
        return missing

    def missing_for_email(self) -> list[str]:
        missing = []
        if not self.sender_email:
            missing.append("SENDER_EMAIL")
        if not self.sender_password:
            missing.append("SENDER_EMAIL_PASSWORD (or APP_PASSWORD)")
        if not self.recipient_emails:
            missing.append("RECIPIENT_EMAIL")
        return missing


@dataclass
class Settings:
    raw: dict[str, Any]
    feeds: list[dict[str, Any]] = field(default_factory=list)
    root: Path = ROOT

    # Convenience accessors -------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def countries(self) -> list[dict[str, Any]]:
        return self.raw["layout"]["countries"]

    @property
    def topics(self) -> list[dict[str, Any]]:
        return self.raw["layout"]["topics"]

    @property
    def sections(self) -> list[dict[str, Any]]:
        """Flattened country x topic grid, in display order."""
        if "_sections" not in self.__dict__:
            extra = int(self.get("layout.world_extra_stories", 0) or 0)
            out = []
            for c in self.countries:
                for t in self.topics:
                    out.append({
                        "key": f"{c['key']}_{t['key']}",
                        "country": c["key"],
                        "country_title": c["title"],
                        "topic": t["key"],
                        "title": t["title"],
                        "full_title": f"{c['title']} - {t['title']}",
                        "description": f"{c['title']}: {t['description']} Focus: {c.get('focus', '')}",
                        "target_min": 0,
                        "target_max": int(t.get("max_stories", 3)) + (extra if c["key"] == "world" else 0),
                    })
            self.__dict__["_sections"] = out
        return self.__dict__["_sections"]

    @property
    def section_keys(self) -> list[str]:
        return [s["key"] for s in self.sections]

    def section(self, key: str) -> dict[str, Any]:
        for s in self.sections:
            if s["key"] == key:
                return s
        raise KeyError(key)

    def path(self, dotted: str) -> Path:
        value = self.get(dotted)
        if value is None:
            raise KeyError(dotted)
        p = Path(value)
        return p if p.is_absolute() else self.root / p

    @property
    def timezone(self) -> str:
        return self.get("newsletter.timezone", "Australia/Sydney")

    @property
    def lookback_hours(self) -> float:
        override = os.environ.get("LOOKBACK_HOURS", "").strip()
        if override:
            value = float(override)
            if not 1 <= value <= 168:
                raise ValueError("LOOKBACK_HOURS must be between 1 and 168")
            return value
        return float(self.get("newsletter.lookback_hours", 24))

    def _flag(self, env_name: str, dotted: str, default: bool) -> bool:
        override = os.environ.get(env_name, "").strip().lower()
        if override in ("1", "true", "yes", "on"):
            return True
        if override in ("0", "false", "no", "off"):
            return False
        return bool(self.get(dotted, default))

    @property
    def ai_enabled(self) -> bool:
        return self._flag("AI_ENABLED", "ai.enabled", False)

    @property
    def send_email(self) -> bool:
        return self._flag("SEND_EMAIL", "delivery.send_email", False)

    @property
    def publish_site(self) -> bool:
        return bool(self.get("delivery.publish_site", True))

    def source_tier(self, domain: str) -> int:
        domain = (domain or "").lower()
        tiers = self.get("source_tiers", {}) or {}
        for tier in sorted(tiers, key=int):
            for d in tiers[tier] or []:
                if domain == d or domain.endswith("." + d):
                    return int(tier)
        return 3


def load_settings(settings_path: str | Path | None = None) -> Settings:
    path = Path(settings_path) if settings_path else ROOT / "config" / "settings.yaml"
    with path.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    settings = Settings(raw=raw, root=path.resolve().parent.parent)
    feeds_file = settings.get("collection.feeds_file", "config/feeds.yaml")
    feeds_path = settings.root / feeds_file
    if feeds_path.exists():
        with feeds_path.open(encoding="utf-8") as fh:
            settings.feeds = [f for f in (yaml.safe_load(fh) or {}).get("feeds", []) if f.get("enabled", True)]
    _validate(settings)
    return settings


def _validate(settings: Settings) -> None:
    keys = settings.section_keys
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate section keys in settings.yaml")
    topics = [t["key"] for t in settings.topics]
    for feed in settings.feeds:
        if feed.get("topic") and feed["topic"] not in topics:
            raise ValueError(f"Feed {feed.get('name')} has unknown topic {feed['topic']!r}")
    for stage in ("selection", "writing", "editorial"):
        if not settings.get(f"ai.stages.{stage}.model"):
            raise ValueError(f"ai.stages.{stage}.model is not configured")
