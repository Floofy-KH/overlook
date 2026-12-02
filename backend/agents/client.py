"""Thin async OpenRouter wrapper with retries, cost/token/trace accounting.

Pure agent-layer infrastructure — no game engine imports, no framework imports.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger("nightshift.agents.client")


@dataclass
class LLMCallResult:
    """Result of a single LLM call with full accounting."""

    content: str
    model: str
    trace_id: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: float
    attempts: int
    finish_reason: str | None = None
    raw_response: dict[str, Any] = field(default_factory=dict)

    @property
    def is_truncated(self) -> bool:
        """Whether the provider stopped generation at its output-token limit."""
        return self.finish_reason in {"length", "max_tokens", "max_output_tokens"}


@dataclass
class OpenRouterConfig:
    """Configuration for the OpenRouter client."""

    api_key: str | None = None
    base_url: str = "https://openrouter.ai/api/v1"
    default_model: str = "openrouter/auto"
    timeout_seconds: float = 30.0
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0


class OpenRouterClient:
    """
    Thin async client over OpenRouter.

    Features:
    - Exponential backoff retry on 429/5xx errors
    - Per-call token + cost accounting (uses OpenRouter usage headers)
    - Trace-ID propagation for observability
    - JSON-lines logging of every call
    """

    def __init__(self, config: OpenRouterConfig | None = None):
        self.config = config or OpenRouterConfig()
        self.api_key = self.config.api_key or os.getenv("OVERLOOK_OPENAI_KEY")
        if not self.api_key:
            raise ValueError("OVERLOOK_OPENAI_KEY not set and no api_key provided in config")
        self._client: httpx.AsyncClient | None = None
        self._total_calls = 0
        self._total_tokens = 0
        self._total_cost_usd = 0.0

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.config.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://overlook.local",
                    "X-Title": "Overlook Nightshift Engine",
                },
                timeout=self.config.timeout_seconds,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    def _log_call(
        self,
        trace_id: str,
        model: str,
        prompt: str | list[dict],
        result: LLMCallResult,
        error: str | None = None,
    ) -> None:
        """Append a JSON-lines log entry for observability."""
        entry = {
            "ts": time.time(),
            "trace_id": trace_id,
            "model": model,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "total_tokens": result.total_tokens,
            "cost_usd": result.cost_usd,
            "latency_ms": result.latency_ms,
            "attempts": result.attempts,
            "finish_reason": result.finish_reason,
            "truncated": result.is_truncated,
            "error": error,
        }
        logger.info(json.dumps(entry))

    def _estimate_cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        """Estimate cost in USD. OpenRouter pricing varies by model; this is a
        rough approximation using per-1M-token rates. Override with real
        pricing as models are added."""
        # Very rough default: $1 per 1M input tokens, $3 per 1M output tokens
        input_rate = 1.0 / 1_000_000
        output_rate = 3.0 / 1_000_000
        return prompt_tokens * input_rate + completion_tokens * output_rate

    def _extract_usage(self, response: httpx.Response) -> tuple[int, int, float]:
        """Extract token usage and cost from OpenRouter response headers/body."""
        prompt_tokens = 0
        completion_tokens = 0
        cost_usd = 0.0

        # OpenRouter returns usage in the response body
        try:
            body = response.json()
            usage = body.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            cost_usd = usage.get("cost", 0.0)
        except Exception:
            pass

        # Fallback to headers if body parsing failed
        if prompt_tokens == 0:
            prompt_tokens = int(response.headers.get("x-prompt-tokens", 0) or 0)
        if completion_tokens == 0:
            completion_tokens = int(response.headers.get("x-completion-tokens", 0) or 0)
        if cost_usd == 0.0:
            cost_usd = float(response.headers.get("x-cost", 0) or 0)

        return prompt_tokens, completion_tokens, cost_usd

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        trace_id: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        """
        Send a chat completion request to OpenRouter.

        Retries on 429 (rate limit) and 5xx (server errors) with exponential
        backoff. Returns a fully accounted LLMCallResult.
        """
        model = model or self.config.default_model
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if response_format is not None:
            payload["response_format"] = response_format

        client = await self._get_client()
        last_error: str | None = None
        delay = self.config.base_delay_seconds

        for attempt in range(1, self.config.max_retries + 1):
            start = time.monotonic()
            try:
                response = await client.post("/chat/completions", json=payload)

                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                    if attempt < self.config.max_retries:
                        await _async_sleep(delay)
                        delay = min(delay * 2, self.config.max_delay_seconds)
                        continue
                    response.raise_for_status()

                response.raise_for_status()
                body = response.json()
                choice = body.get("choices", [{}])[0]
                content = choice.get("message", {}).get("content", "")
                finish_reason = choice.get("finish_reason")

                prompt_tokens, completion_tokens, cost_usd = self._extract_usage(response)
                latency_ms = (time.monotonic() - start) * 1000

                result = LLMCallResult(
                    content=content,
                    model=model,
                    trace_id=trace_id,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=prompt_tokens + completion_tokens,
                    cost_usd=cost_usd,
                    latency_ms=latency_ms,
                    attempts=attempt,
                    finish_reason=finish_reason,
                    raw_response=body,
                )

                self._total_calls += 1
                self._total_tokens += result.total_tokens
                self._total_cost_usd += result.cost_usd

                self._log_call(trace_id, model, messages, result)
                return result

            except httpx.HTTPStatusError as e:
                last_error = f"HTTP {e.response.status_code}: {str(e)[:200]}"
                if attempt < self.config.max_retries and e.response.status_code in (
                    429,
                    500,
                    502,
                    503,
                    504,
                ):
                    await _async_sleep(delay)
                    delay = min(delay * 2, self.config.max_delay_seconds)
                    continue
                raise
            except (httpx.TransportError, httpx.TimeoutException) as e:
                last_error = f"Transport error: {str(e)[:200]}"
                if attempt < self.config.max_retries:
                    await _async_sleep(delay)
                    delay = min(delay * 2, self.config.max_delay_seconds)
                    continue
                raise

        # Should not reach here, but be safe
        raise RuntimeError(
            f"LLM call failed after {self.config.max_retries} attempts: {last_error}"
        )

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "total_calls": self._total_calls,
            "total_tokens": self._total_tokens,
            "total_cost_usd": round(self._total_cost_usd, 6),
        }


async def _async_sleep(seconds: float) -> None:
    """Async sleep without importing asyncio directly in hot paths."""
    import asyncio

    await asyncio.sleep(seconds)
