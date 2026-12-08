"""Narrator agent — turns resolved events into period-accurate 1970s cosmic-horror prose.

Uses only a sanitized NarratorProjection and returns narration proposals.
The engine never accepts narration as game-state truth. Never mutates state.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from backend.agents.client import (
    LLMCallResult,
    LLMClient,
    OpenAICompatibleClient,
    OpenRouterClient,
)
from backend.agents.projections.narrator_prompt import (
    build_narrator_system_prompt,
    build_narrator_user_prompt,
)
from backend.engine.models import CharacterId, new_trace_id
from backend.engine.models.projections import NarratorProjection

logger = logging.getLogger("nightshift.agents.narrator.narrator")


@dataclass(frozen=True, slots=True)
class NarrationDraft:
    """A narration proposal published to the target character's feed only.

    Narration is presentation, not game-state truth, and never mutates state.
    """

    target_character_id: CharacterId
    prose: str
    trace_id: str
    llm_result: LLMCallResult | None = None
    raw_response: str = ""
    attempts: int = 1

    model_config = {"frozen": True}


@dataclass
class NarratorConfig:
    """Configuration for the Narrator agent."""

    model: str = "google/gemini-2.5-flash-lite"
    temperature: float = 0.5
    max_tokens: int = 500
    max_retries: int = 3


class Narrator:
    """Converts resolved game events into personalized, period-accurate prose."""

    def __init__(
        self,
        client: LLMClient | None = None,
        config: NarratorConfig | None = None,
    ):
        self.config = config or NarratorConfig()
        self._owns_client = client is None
        self.client = client or OpenRouterClient()
        self._call_count = 0
        self._accounting_totals: dict[str, int | float] = {
            "calls": 0,
            "tokens": 0,
            "cost_usd": 0.0,
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        if self._owns_client:
            await self.client.close()

    @property
    def stats(self) -> dict[str, int | float]:
        return dict(self._accounting_totals)

    async def narrate(
        self,
        narrator_projection: NarratorProjection,
        trace_id: str | None = None,
    ) -> NarrationDraft:
        """Generate narration for one character, retrying only failed/empty calls."""
        trace_id = trace_id or new_trace_id()
        target_id = narrator_projection.target_character_id

        if narrator_projection.target_character is None:
            raise ValueError("Narrator projection is missing its target character")
        if narrator_projection.room is None or narrator_projection.zone is None:
            raise ValueError("Narrator projection is missing its location context")

        messages = [
            {"role": "system", "content": build_narrator_system_prompt(narrator_projection)},
            {"role": "user", "content": build_narrator_user_prompt(narrator_projection)},
        ]

        last_error: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            result: LLMCallResult | None = None
            try:
                result = await self.client.chat_completion(
                    messages=messages,
                    trace_id=trace_id,
                    model=self.config.model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                    call_type="narrator",
                    reasoning={"enabled": False},
                )
                self._record_call(result)
                content = result.content
                prose = content.strip() if isinstance(content, str) else ""

                if result.is_truncated:
                    usage_details = OpenAICompatibleClient._response_usage_details(
                        result.raw_response
                    )
                    completion_details = usage_details.get("completion_tokens_details", {})
                    reasoning_tokens = (
                        completion_details.get("reasoning_tokens", 0)
                        if isinstance(completion_details, dict)
                        else 0
                    )
                    request_chars = sum(len(message["content"]) for message in messages)
                    logger.warning(
                        "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                        "outcome=truncated model=%s request_chars=%d request_max_tokens=%d "
                        "prompt_tokens=%d completion_tokens=%d reasoning_tokens=%s "
                        "cost_usd=%.8f finish_reason=%s response_id=%s response_chars=%d",
                        trace_id,
                        target_id,
                        attempt,
                        self.config.max_retries,
                        result.model,
                        request_chars,
                        self.config.max_tokens,
                        result.prompt_tokens,
                        result.completion_tokens,
                        reasoning_tokens,
                        result.cost_usd,
                        result.finish_reason,
                        result.raw_response.get("id"),
                        len(prose),
                    )
                    return NarrationDraft(
                        target_character_id=target_id,
                        prose="",
                        trace_id=trace_id,
                        llm_result=result,
                        raw_response=prose,
                        attempts=attempt,
                    )

                if not prose:
                    raise ValueError("Narrator returned empty prose")

                logger.info(
                    "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                    "outcome=accepted model=%s request_max_tokens=%d prompt_tokens=%d "
                    "completion_tokens=%d cost_usd=%.8f finish_reason=%s response_id=%s "
                    "response_chars=%d",
                    trace_id,
                    target_id,
                    attempt,
                    self.config.max_retries,
                    result.model,
                    self.config.max_tokens,
                    result.prompt_tokens,
                    result.completion_tokens,
                    result.cost_usd,
                    result.finish_reason,
                    result.raw_response.get("id"),
                    len(prose),
                )
                return NarrationDraft(
                    target_character_id=target_id,
                    prose=prose,
                    trace_id=trace_id,
                    llm_result=result,
                    raw_response=prose,
                    attempts=attempt,
                )

            except Exception as exc:  # noqa: BLE001 — bounded retry on LLM failure
                last_error = exc
                outcome = (
                    "empty"
                    if isinstance(exc, ValueError) and str(exc) == "Narrator returned empty prose"
                    else "provider_or_processing_error"
                )
                logger.warning(
                    "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                    "outcome=%s error=%s model=%s request_chars=%d request_max_tokens=%d "
                    "prompt_tokens=%d completion_tokens=%d cost_usd=%.8f finish_reason=%s "
                    "response_id=%s refusal=%s",
                    trace_id,
                    target_id,
                    attempt,
                    self.config.max_retries,
                    outcome,
                    exc,
                    result.model if result else self.config.model,
                    sum(len(message["content"]) for message in messages),
                    self.config.max_tokens,
                    result.prompt_tokens if result else 0,
                    result.completion_tokens if result else 0,
                    result.cost_usd if result else 0.0,
                    result.finish_reason if result else None,
                    result.raw_response.get("id") if result else None,
                    OpenAICompatibleClient._response_has_refusal(result.raw_response)
                    if result
                    else False,
                )
                if attempt < self.config.max_retries:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response was invalid or empty. "
                                "Reply with only the narration prose, no preface or explanation."
                            ),
                        }
                    )

        if last_error is not None:
            raise last_error
        raise ValueError(
            f"Narrator could not produce narration for {target_id} after "
            f"{self.config.max_retries} attempts"
        )

    async def narrate_concurrent(
        self,
        requests: list[tuple[NarratorProjection, str | None]],
    ) -> list[NarrationDraft]:
        """Narrate for multiple target characters concurrently.

        Each request is (narrator_projection, trace_id). Runs all LLM calls
        concurrently so one slow narration never blocks another (hard rule #5).
        """
        import asyncio

        results = await asyncio.gather(
            *(self.narrate(narrator_proj, trace_id) for narrator_proj, trace_id in requests),
            return_exceptions=True,
        )

        drafts: list[NarrationDraft] = []
        for result in results:
            if isinstance(result, BaseException):
                logger.error("Narrator concurrent request failed: %s", result)
            else:
                drafts.append(result)
        return drafts

    def _record_call(self, result: LLMCallResult) -> None:
        """Track every provider call for cost/token/trace accounting."""
        self._call_count += 1
        self._accounting_totals["calls"] += 1
        self._accounting_totals["tokens"] += result.total_tokens
        self._accounting_totals["cost_usd"] += result.cost_usd
