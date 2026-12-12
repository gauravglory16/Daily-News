"""Claude (Anthropic API) implementation of ``AIProvider``.

* Structured outputs (``output_config.format``) guarantee schema-valid JSON.
* Streaming avoids HTTP timeouts on long responses.
* The SDK retries transient errors (429/5xx/connection) with backoff.
* Server-side refusal fallback is enabled by default (``ai.fallbacks``).
* The large, unchanging system prompt is cached between calls.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import anthropic

from .base import AIError, AIProvider, AIRefusal

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(AIProvider):
    name = "anthropic"

    def __init__(self, settings: Any, api_key: str | None) -> None:
        super().__init__(settings, api_key)
        if not api_key:
            raise AIError("ANTHROPIC_API_KEY is not set")
        self.client = anthropic.Anthropic(
            api_key=api_key,
            max_retries=int(settings.get("ai.max_retries", 3)),
            timeout=float(settings.get("ai.request_timeout_seconds", 600)),
        )
        self.fallbacks = settings.get("ai.fallbacks", "default")

    def generate_json(self, *, stage: str, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        cfg = self.settings.get(f"ai.stages.{stage}", {}) or {}
        model = cfg["model"]
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": int(cfg.get("max_tokens", 32000)),
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": cfg.get("effort", "medium"),
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        if self.fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = self.fallbacks

        last_error: Exception | None = None
        for attempt in range(1, 3):  # one extra attempt for unusable output
            start = time.monotonic()
            try:
                with self.client.beta.messages.stream(**params) as stream:
                    message = stream.get_final_message()
            except anthropic.AuthenticationError as exc:
                raise AIError("Anthropic API key was rejected (check the ANTHROPIC_API_KEY secret)") from exc
            except anthropic.PermissionDeniedError as exc:
                raise AIError(f"Anthropic API permission denied: {exc.message}") from exc
            except anthropic.NotFoundError as exc:
                raise AIError(f"Model {model!r} not found - update ai.stages.{stage}.model") from exc
            except anthropic.BadRequestError as exc:
                raise AIError(f"Anthropic API rejected the request: {exc.message}") from exc
            except anthropic.RateLimitError as exc:
                raise AIError("Anthropic API rate limit still exceeded after retries") from exc
            except anthropic.APIStatusError as exc:
                raise AIError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
            except anthropic.APIConnectionError as exc:
                raise AIError("Could not connect to the Anthropic API") from exc

            usage = message.usage
            self.usage.add(
                message.model or model,
                usage.input_tokens or 0,
                usage.output_tokens or 0,
                getattr(usage, "cache_read_input_tokens", 0) or 0,
                getattr(usage, "cache_creation_input_tokens", 0) or 0,
            )
            log.info("Claude %s stage: model=%s in=%s out=%s stop=%s (%.0fs) request_id=%s",
                     stage, message.model, usage.input_tokens, usage.output_tokens,
                     message.stop_reason, time.monotonic() - start, getattr(message, "_request_id", "?"))

            if message.stop_reason == "refusal":
                details = getattr(message, "stop_details", None)
                raise AIRefusal(f"Model declined the {stage} request"
                                f" ({getattr(details, 'category', None) or 'no category'})")
            if message.stop_reason == "max_tokens":
                last_error = AIError(f"{stage} output hit max_tokens ({params['max_tokens']})")
                params["max_tokens"] = min(int(params["max_tokens"] * 1.5), 128000)
                log.warning("%s - retrying with max_tokens=%d", last_error, params["max_tokens"])
                continue

            text = "".join(b.text for b in message.content if getattr(b, "type", "") == "text")
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                last_error = AIError(f"{stage} returned invalid JSON: {exc}")
                log.warning("%s - retrying", last_error)
                continue
            if not isinstance(data, dict):
                last_error = AIError(f"{stage} returned JSON that is not an object")
                continue
            return data
        raise last_error or AIError(f"{stage} failed")
