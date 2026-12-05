"""Narrator agent — turns resolved events into period-accurate 1970s cosmic-horror prose.

Includes an entity-scan guard that scans output for entity names, locations,
or facts not present in the supplied NarratorProjection. Violations are
rejected (the LLM may retry with corrected output). Never mutates game state.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from backend.agents.client import LLMCallResult, OpenRouterClient
from backend.agents.projections.narrator_prompt import (
    build_narrator_system_prompt,
    build_narrator_user_prompt,
)
from backend.engine.models import CharacterId, new_trace_id
from backend.engine.models.projections import NarratorProjection

logger = logging.getLogger("nightshift.agents.narrator.narrator")


@dataclass(frozen=True, slots=True)
class EntityScanResult:
    """Result of scanning narration text for unauthorized entities."""

    clean: bool
    violations: list[str] = field(default_factory=list)
    scanned_entities: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.clean


@dataclass(frozen=True, slots=True)
class NarrationDraft:
    """A narration proposal from the Narrator agent.

    Contains the prose plus scan results. The gateway publishes the prose to
    the target character's WebSocket feed. Never mutates state directly.
    """

    target_character_id: CharacterId
    prose: str
    scan_result: EntityScanResult
    trace_id: str
    llm_result: LLMCallResult | None = None
    raw_response: str = ""
    attempts: int = 1

    model_config = {"frozen": True}


@dataclass
class NarratorConfig:
    """Configuration for the Narrator agent."""

    model: str = "openrouter/auto"
    temperature: float = 0.5
    max_tokens: int = 500
    max_retries: int = 3


class Narrator:
    """Converts resolved game events into personalized, period-accurate prose.

    The entity-scan guard is the first anti-hallucination eval: any entity
    name, location, or fact appearing in the output that is not present in
    the projection causes the draft to be rejected and the LLM to retry.
    """

    def __init__(
        self,
        client: OpenRouterClient | None = None,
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

    def _collect_allowed_entities(self, projection: NarratorProjection) -> set[str]:
        """Collect all entity names, locations, and facts allowed in narration.

        Anything the LLM mentions that isn't in this set is a potential
        hallucination and triggers the entity-scan guard.
        """
        allowed: set[str] = set()

        # Target character
        target = projection.target_character
        if target:
            allowed.add(target.name)
            if target.location:
                allowed.add(target.location.room_id)
                allowed.add(target.location.zone_id)

        # Room and zone
        if projection.room:
            allowed.add(projection.room.name)
            allowed.add(projection.room.description)
            allowed.add(projection.room.room_id)
            allowed.add(projection.room.zone_id)
        if projection.zone:
            allowed.add(projection.zone.name)
            allowed.add(projection.zone.description)
            allowed.add(projection.zone.zone_id)

        # Events to narrate — extract entity references
        for ev in projection.events_to_narrate:
            ev_str = str(ev)
            allowed.add(ev_str)
            # Common entity fields on events
            for attribute in (
                "actor_id",
                "target_id",
                "character_id",
                "reader_id",
                "room_id",
                "zone_id",
                "from_room",
                "to_room",
            ):
                val = getattr(ev, attribute, None)
                if val:
                    allowed.add(str(val))

        # Period details and atmospheric cues are always allowed
        for detail in projection.period_details:
            allowed.add(detail)
        for cue in projection.atmosphere:
            allowed.add(cue)
        for details in projection.sensory_details.values():
            for d in details:
                allowed.add(d)

        # Remove empty strings
        allowed.discard("")
        return allowed

    def scan_for_entities(
        self,
        prose: str,
        projection: NarratorProjection,
    ) -> EntityScanResult:
        """Scan narration prose for entity names not present in the projection.

        Returns clean=True if no violations found. Violations are capitalized
        words or quoted phrases that don't appear in the allowed entity set.
        """
        allowed = self._collect_allowed_entities(projection)
        violations: list[str] = []

        # Extract capitalized words / proper noun phrases (potential entities)
        # Match words starting with uppercase, possibly multi-word
        proper_noun_pattern = re.compile(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*\b")
        for match in proper_noun_pattern.finditer(prose):
            phrase = match.group(0)
            # Skip common sentence-starter words
            if phrase in {
                "The",
                "You",
                "It",
                "I",
                "We",
                "They",
                "He",
                "She",
                "This",
                "That",
                "These",
                "Those",
                "A",
                "An",
                "In",
                "On",
                "At",
                "By",
                "With",
                "From",
                "To",
                "Of",
                "And",
                "Or",
                "But",
                "Then",
                "Down",
                "Out",
                "Somewhere",
                "Beyond",
            }:
                continue
            # Check if this phrase (or any word in it) appears in allowed set
            found = False
            for allowed_entity in allowed:
                if phrase.lower() in allowed_entity.lower():
                    found = True
                    break
            if not found:
                violations.append(phrase)

        # Also check quoted dialogue for entity names
        quoted = re.findall(r'"([^"]*)"', prose)
        for quote in quoted:
            for word in quote.split():
                clean_word = word.strip(".,!?;:\"'").strip()
                if clean_word and clean_word[0].isupper():
                    found = False
                    for allowed_entity in allowed:
                        if clean_word.lower() in allowed_entity.lower():
                            found = True
                            break
                    if not found and clean_word not in violations:
                        violations.append(clean_word)

        return EntityScanResult(
            clean=len(violations) == 0,
            violations=violations,
            scanned_entities=sorted(allowed),
        )

    async def narrate(
        self,
        narrator_projection: NarratorProjection,
        trace_id: str | None = None,
    ) -> NarrationDraft:
        """Generate narration prose for one target character from resolved events.

        Runs the entity-scan guard on the output. If violations are found,
        retries (bounded) with feedback. Returns a NarrationDraft proposal.
        """
        trace_id = trace_id or new_trace_id()
        target_id = narrator_projection.target_character_id

        if narrator_projection.target_character is None:
            raise ValueError("Narrator projection is missing its target character")
        if narrator_projection.room is None or narrator_projection.zone is None:
            raise ValueError("Narrator projection is missing its location context")

        system_prompt = build_narrator_system_prompt(narrator_projection)
        user_prompt = build_narrator_user_prompt(narrator_projection)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Exception | None = None
        result: LLMCallResult | None = None
        raw_response = ""
        scan_result: EntityScanResult | None = None

        for attempt in range(1, self.config.max_retries + 1):
            result = None
            try:
                result = await self.client.chat_completion(
                    messages=messages,
                    trace_id=trace_id,
                    model=self.config.model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                    call_type="narrator",
                )
                self._record_call(result)
                content = result.content
                raw_response = content.strip() if isinstance(content, str) else ""

                if not raw_response:
                    raise ValueError("Narrator returned empty prose")

                scan_result = self.scan_for_entities(raw_response, narrator_projection)

                if not scan_result.clean:
                    violation_list = ", ".join(scan_result.violations)
                    logger.warning(
                        "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                        "outcome=entity_violation violations=%s model=%s prompt_tokens=%d "
                        "completion_tokens=%d cost_usd=%.8f finish_reason=%s "
                        "response_id=%s response_chars=%d",
                        trace_id,
                        target_id,
                        attempt,
                        self.config.max_retries,
                        violation_list,
                        result.model,
                        result.prompt_tokens,
                        result.completion_tokens,
                        result.cost_usd,
                        result.finish_reason,
                        result.raw_response.get("id"),
                        len(raw_response),
                    )
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous narration mentioned entities not present "
                                f"in the scene: {violation_list}. Rewrite the narration "
                                "using only entities from the supplied projection. "
                                "No preface, no explanation."
                            ),
                        }
                    )
                    if attempt < self.config.max_retries:
                        continue
                    # Preserve the rejected response for diagnostics, but never
                    # expose it as publishable narration.
                    return NarrationDraft(
                        target_character_id=target_id,
                        prose="",
                        scan_result=scan_result,
                        trace_id=trace_id,
                        llm_result=result,
                        raw_response=raw_response,
                        attempts=attempt,
                    )

                logger.info(
                    "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                    "outcome=accepted model=%s prompt_tokens=%d completion_tokens=%d "
                    "cost_usd=%.8f finish_reason=%s response_id=%s response_chars=%d",
                    trace_id,
                    target_id,
                    attempt,
                    self.config.max_retries,
                    result.model,
                    result.prompt_tokens,
                    result.completion_tokens,
                    result.cost_usd,
                    result.finish_reason,
                    result.raw_response.get("id"),
                    len(raw_response),
                )

                return NarrationDraft(
                    target_character_id=target_id,
                    prose=raw_response,
                    scan_result=scan_result,
                    trace_id=trace_id,
                    llm_result=result,
                    raw_response=raw_response,
                    attempts=attempt,
                )

            except Exception as exc:  # noqa: BLE001 — bounded retry on any LLM failure
                last_error = exc
                outcome = (
                    "empty"
                    if isinstance(exc, ValueError) and str(exc) == "Narrator returned empty prose"
                    else "provider_or_processing_error"
                )
                logger.warning(
                    "narrator_attempt_outcome trace=%s target=%s attempt=%d/%d "
                    "outcome=%s error=%s model=%s prompt_tokens=%d completion_tokens=%d "
                    "cost_usd=%.8f finish_reason=%s response_id=%s refusal=%s",
                    trace_id,
                    target_id,
                    attempt,
                    self.config.max_retries,
                    outcome,
                    exc,
                    result.model if result else None,
                    result.prompt_tokens if result else 0,
                    result.completion_tokens if result else 0,
                    result.cost_usd if result else 0.0,
                    result.finish_reason if result else None,
                    result.raw_response.get("id") if result else None,
                    OpenRouterClient._response_has_refusal(result.raw_response)
                    if result
                    else False,
                )
                if attempt < self.config.max_retries:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response was invalid or empty. "
                                "Reply with only the narration prose, no preface or "
                                "explanation."
                            ),
                        }
                    )

        if result is not None:
            self._call_count += 1
        raise last_error or ValueError(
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
