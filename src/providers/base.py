"""Provider-neutral interface for the AI model used for analysis.

To switch AI provider, implement ``AIProvider.generate_json`` in a new module
and register it in ``src/providers/__init__.py``; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class AIError(RuntimeError):
    """The AI provider failed (after retries) or returned unusable output."""


class AIRefusal(AIError):
    """The model declined the request."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    calls: int = 0
    by_model: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, model: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read
        self.cache_write_tokens += cache_write
        self.calls += 1
        m = self.by_model.setdefault(model, {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
        m["input"] += input_tokens
        m["output"] += output_tokens
        m["cache_read"] += cache_read
        m["cache_write"] += cache_write

    def estimated_cost(self, pricing: dict[str, dict[str, float]]) -> float:
        total = 0.0
        for model, t in self.by_model.items():
            price = pricing.get(model)
            if not price:
                continue
            # cache reads ~10% of input price, cache writes ~125%
            total += (t["input"] * price["input"] + t["cache_read"] * price["input"] * 0.1
                      + t["cache_write"] * price["input"] * 1.25 + t["output"] * price["output"]) / 1_000_000
        return round(total, 4)


class AIProvider:
    name = "base"

    def __init__(self, settings: Any, api_key: str | None) -> None:
        self.settings = settings
        self.api_key = api_key
        self.usage = Usage()

    def generate_json(
        self,
        *,
        stage: str,
        system: str,
        user: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Return a JSON object that matches ``schema``.

        ``stage`` selects model / effort / max_tokens from settings
        (``ai.stages.<stage>``).
        """
        raise NotImplementedError
