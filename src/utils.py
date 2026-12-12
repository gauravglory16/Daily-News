"""Shared helpers: logging with secret redaction, retries, JSON storage, time."""

from __future__ import annotations

import functools
import json
import logging
import os
import random
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")

# Environment variables whose values must never appear in logs.
SECRET_ENV_VARS = (
    "ANTHROPIC_API_KEY",
    "NEWS_API_KEY",
    "SENDER_EMAIL_PASSWORD",
    "APP_PASSWORD",
    "SMTP_PASSWORD",
    "SENDER_EMAIL",
    "RECIPIENT_EMAIL",
    "NOTIFY_EMAIL",
)

_SECRET_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),            # Anthropic keys
    re.compile(r"(apiKey=)[A-Za-z0-9]{16,}", re.I),         # NewsAPI key in URLs
    re.compile(r"(api[_-]?key[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9_\-]{12,}", re.I),
)


class Redactor:
    """Replaces secret values (from env vars and known key formats) with ***."""

    def __init__(self) -> None:
        self._secrets = sorted(
            {v for k in SECRET_ENV_VARS if (v := os.environ.get(k)) and len(v) >= 4},
            key=len,
            reverse=True,
        )

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "***", text)
        return text


class RedactingFormatter(logging.Formatter):
    """Formats the full record (message *and* traceback), then redacts it."""

    def __init__(self, redactor: Redactor, fmt: str) -> None:
        super().__init__(fmt)
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redactor.redact(super().format(record))


_redactor: Redactor | None = None


def redact(text: str) -> str:
    global _redactor
    if _redactor is None:
        _redactor = Redactor()
    return _redactor.redact(text)


def setup_logging(level: str = "INFO", log_file: str | None = None) -> None:
    global _redactor
    _redactor = Redactor()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    root = logging.getLogger()
    root.handlers.clear()
    for handler in handlers:
        handler.setFormatter(RedactingFormatter(_redactor, "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(level)
    # Third-party libraries can be noisy, and some log full URLs.
    for noisy in ("urllib3", "httpx", "httpcore", "trafilatura", "charset_normalizer", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def retry(
    attempts: int = 3,
    base_delay: float = 2.0,
    max_delay: float = 30.0,
    exceptions: tuple[type[BaseException], ...] = (Exception,),
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Retry with exponential backoff and jitter."""

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            log = logging.getLogger(func.__module__)
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    if attempt == attempts:
                        raise
                    delay = min(max_delay, base_delay * 2 ** (attempt - 1)) + random.uniform(0, 1)
                    log.warning("%s failed (attempt %d/%d): %s - retrying in %.1fs",
                                func.__name__, attempt, attempts, exc, delay)
                    time.sleep(delay)
            raise RuntimeError("unreachable")  # pragma: no cover

        return wrapper

    return decorator


def load_json(path: str | Path, default: Any) -> Any:
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return default
    try:
        with p.open(encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError:
        logging.getLogger(__name__).error("Corrupt JSON in %s; starting fresh (backup kept)", p)
        p.rename(p.with_suffix(p.suffix + ".corrupt"))
        return default


def save_json(path: str | Path, data: Any) -> None:
    """Atomic write so a crash never leaves a half-written history file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False, default=str)
            fh.write("\n")
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def chunked(items: Iterable[T], size: int) -> Iterable[list[T]]:
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"
