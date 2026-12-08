"""Async OpenAI-compatible clients with retries and call accounting.

The generic client supports local and hosted OpenAI-compatible endpoints. The
OpenRouter subclass adds its attribution headers and cost-usage conventions.
Pure agent-layer infrastructure — no game engine imports, no framework imports.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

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
class OpenAICompatibleConfig:
    """Common configuration for an OpenAI-compatible chat-completions API."""

    api_key: str | None = None
    base_url: str = "http://localhost:1234/v1"
    default_model: str | None = None
    timeout_seconds: float = 120.0
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    send_reasoning: bool = False


@dataclass
class OpenRouterConfig(OpenAICompatibleConfig):
    """OpenRouter defaults; credentials can also come from OVERLOOK_OPENAI_KEY."""

    base_url: str = "https://openrouter.ai/api/v1"
    default_model: str | None = "openrouter/auto"
    timeout_seconds: float = 30.0
    send_reasoning: bool = True


class LLMClient(Protocol):
    """Client interface consumed by Keeper, Voices, and Narrator agents."""

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        trace_id: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        call_type: str = "llm",
        reasoning: dict[str, Any] | None = None,
    ) -> LLMCallResult: ...

    async def close(self) -> None: ...

    @property
    def stats(self) -> dict[str, Any]: ...


class OpenAICompatibleClient:
    """Generic async client for OpenAI-compatible chat-completions servers."""

    def __init__(self, config: OpenAICompatibleConfig | None = None):
        self.config = config or OpenAICompatibleConfig()
        self.api_key = self.config.api_key
        self._client: httpx.AsyncClient | None = None
        self._total_calls = 0
        self._total_tokens = 0
        self._total_cost_usd = 0.0

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _extract_usage(self, response: httpx.Response) -> tuple[int, int, float]:
        """Read standard token usage; unknown cost is reported as zero."""
        try:
            usage = response.json().get("usage", {})
        except (ValueError, AttributeError):
            usage = {}
        if not isinstance(usage, dict):
            usage = {}
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        return prompt_tokens, completion_tokens, 0.0

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.config.base_url,
                headers=self._headers(),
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
        call_type: str = "llm",
        max_tokens: int | None = None,
    ) -> None:
        """Append a JSON-lines log entry for observability."""
        entry = {
            "ts": time.time(),
            "trace_id": trace_id,
            "call_type": call_type,
            "model": model,
            "request_message_count": len(prompt) if isinstance(prompt, list) else 1,
            "request_chars": sum(
                len(str(message.get("content", "")))
                for message in prompt
                if isinstance(message, dict)
            )
            if isinstance(prompt, list)
            else len(str(prompt)),
            "request_max_tokens": max_tokens,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "total_tokens": result.total_tokens,
            "cost_usd": result.cost_usd,
            "latency_ms": result.latency_ms,
            "attempts": result.attempts,
            "finish_reason": result.finish_reason,
            "truncated": result.is_truncated,
            "error": error,
            "response_id": result.raw_response.get("id"),
            "provider_model": result.raw_response.get("model"),
            "response_content_type": self._response_content_type(result.raw_response),
            "response_content_chars": self._response_content_chars(result.raw_response),
            "response_reasoning_chars": self._response_reasoning_chars(result.raw_response),
            "response_refusal": self._response_has_refusal(result.raw_response),
            "response_tool_calls": self._response_has_tool_calls(result.raw_response),
            "response_usage_details": self._response_usage_details(result.raw_response),
        }
        logger.info(json.dumps(entry))

    @staticmethod
    def _response_message(response: dict[str, Any]) -> dict[str, Any]:
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return {}
        message = choices[0].get("message")
        return message if isinstance(message, dict) else {}

    @classmethod
    def _response_content_type(cls, response: dict[str, Any]) -> str:
        content = cls._response_message(response).get("content")
        return type(content).__name__ if content is not None else "null"

    @classmethod
    def _response_content_chars(cls, response: dict[str, Any]) -> int:
        content = cls._response_message(response).get("content")
        return len(content) if isinstance(content, str) else 0

    @classmethod
    def _response_reasoning_chars(cls, response: dict[str, Any]) -> int:
        reasoning = cls._response_message(response).get("reasoning")
        return len(reasoning) if isinstance(reasoning, str) else 0

    @classmethod
    def _response_has_refusal(cls, response: dict[str, Any]) -> bool:
        return bool(cls._response_message(response).get("refusal"))

    @classmethod
    def _response_has_tool_calls(cls, response: dict[str, Any]) -> bool:
        return bool(cls._response_message(response).get("tool_calls"))

    @staticmethod
    def _response_usage_details(response: dict[str, Any]) -> dict[str, Any]:
        usage = response.get("usage")
        if not isinstance(usage, dict):
            return {}
        details = {
            key: usage[key]
            for key in (
                "prompt_tokens_details",
                "completion_tokens_details",
                "cost_details",
            )
            if key in usage and isinstance(usage[key], dict)
        }
        return details

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        trace_id: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        call_type: str = "llm",
        reasoning: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        """
        Send a chat completion request to OpenRouter.

        Retries on 429 (rate limit) and 5xx (server errors) with exponential
        backoff. Returns a fully accounted LLMCallResult.
        """
        model = model or self.config.default_model
        if not model:
            raise ValueError("No model configured; pass model=... or set OVERLOOK_MODEL")
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if reasoning is not None and self.config.send_reasoning:
            payload["reasoning"] = reasoning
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
                        logger.warning(
                            "llm_provider_retry trace=%s call_type=%s model=%s "
                            "attempt=%d/%d status=%d request_chars=%d max_tokens=%s "
                            "delay_seconds=%.1f",
                            trace_id,
                            call_type,
                            model,
                            attempt,
                            self.config.max_retries,
                            response.status_code,
                            sum(len(str(message.get("content", ""))) for message in messages),
                            max_tokens,
                            delay,
                        )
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

                self._log_call(
                    trace_id,
                    model,
                    messages,
                    result,
                    call_type=call_type,
                    max_tokens=max_tokens,
                )
                return result

            except httpx.HTTPStatusError as e:
                last_error = f"HTTP {e.response.status_code}: {str(e)[:200]}"
                logger.warning(
                    "llm_provider_rejected trace=%s call_type=%s model=%s "
                    "attempt=%d/%d status=%d request_chars=%d max_tokens=%s",
                    trace_id,
                    call_type,
                    model,
                    attempt,
                    self.config.max_retries,
                    e.response.status_code,
                    sum(len(str(message.get("content", ""))) for message in messages),
                    max_tokens,
                )
                if attempt < self.config.max_retries and e.response.status_code in (
                    429,
                    500,
                    502,
                    503,
                    504,
                ):
                    logger.warning(
                        "llm_provider_retry trace=%s call_type=%s model=%s "
                        "attempt=%d/%d status=%d request_chars=%d max_tokens=%s "
                        "delay_seconds=%.1f",
                        trace_id,
                        call_type,
                        model,
                        attempt,
                        self.config.max_retries,
                        e.response.status_code,
                        sum(len(str(message.get("content", ""))) for message in messages),
                        max_tokens,
                        delay,
                    )
                    await _async_sleep(delay)
                    delay = min(delay * 2, self.config.max_delay_seconds)
                    continue
                raise
            except (httpx.TransportError, httpx.TimeoutException) as e:
                last_error = f"Transport error: {str(e)[:200]}"
                if attempt < self.config.max_retries:
                    logger.warning(
                        "llm_provider_retry trace=%s call_type=%s model=%s "
                        "attempt=%d/%d error=%s request_chars=%d max_tokens=%s "
                        "delay_seconds=%.1f",
                        trace_id,
                        call_type,
                        model,
                        attempt,
                        self.config.max_retries,
                        type(e).__name__,
                        sum(len(str(message.get("content", ""))) for message in messages),
                        max_tokens,
                        delay,
                    )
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


class OpenRouterClient(OpenAICompatibleClient):
    """OpenAI-compatible client with OpenRouter auth, attribution and cost support."""

    def __init__(self, config: OpenRouterConfig | None = None):
        resolved_config = config or OpenRouterConfig()
        if resolved_config.api_key is None:
            resolved_config = replace(resolved_config, api_key=os.getenv("OVERLOOK_OPENAI_KEY"))
        super().__init__(resolved_config)
        if not self.api_key:
            raise ValueError("OVERLOOK_OPENAI_KEY not set and no api_key provided in config")

    def _headers(self) -> dict[str, str]:
        return {
            **super()._headers(),
            "HTTP-Referer": "https://overlook.local",
            "X-Title": "Overlook Nightshift Engine",
        }

    def _extract_usage(self, response: httpx.Response) -> tuple[int, int, float]:
        prompt_tokens, completion_tokens, _ = super()._extract_usage(response)
        try:
            usage = response.json().get("usage", {})
            cost_usd = float(usage.get("cost", 0.0) or 0.0) if isinstance(usage, dict) else 0.0
        except (ValueError, AttributeError, TypeError):
            cost_usd = 0.0
        if cost_usd == 0.0:
            try:
                cost_usd = float(response.headers.get("x-cost", 0) or 0)
            except (ValueError, TypeError):
                cost_usd = 0.0
        if prompt_tokens == 0:
            prompt_tokens = int(response.headers.get("x-prompt-tokens", 0) or 0)
        if completion_tokens == 0:
            completion_tokens = int(response.headers.get("x-completion-tokens", 0) or 0)
        return prompt_tokens, completion_tokens, cost_usd
