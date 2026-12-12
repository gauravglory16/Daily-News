"""AI provider registry."""

from __future__ import annotations

from typing import Any

from .base import AIError, AIProvider, AIRefusal, Usage

__all__ = ["AIError", "AIProvider", "AIRefusal", "Usage", "get_provider"]


def get_provider(settings: Any, api_key: str | None) -> AIProvider:
    name = settings.get("ai.provider", "anthropic")
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings, api_key)
    raise ValueError(f"Unknown AI provider {name!r}. Add it in src/providers/__init__.py")
