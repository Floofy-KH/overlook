"""NPC Voices agent — speaks as one NPC from its knowledge slice + belief mode.

The Voices agent receives an NPCProjection (sanitized view filtered through
the NPC's belief mode) and returns a DialogueLine proposal. It never mutates
game state — the engine applies all actions separately.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from backend.agents.client import LLMCallResult, LLMClient, OpenRouterClient
from backend.agents.projections.npc_prompt import (
    build_npc_system_prompt,
    build_npc_user_prompt,
)
from backend.engine.models import NPCId, new_trace_id
from backend.engine.models.projections import NPCProjection

logger = logging.getLogger("nightshift.agents.voices.voices")


@dataclass(frozen=True, slots=True)
class DialogueLine:
    """A single line of dialogue spoken by an NPC.

    Returned as a proposal — the gateway/round loop decides how to deliver it
    (narration, whisper event, etc.). Never mutates state directly.
    """

    npc_id: NPCId
    npc_name: str
    text: str
    belief_mode: str
    trace_id: str
    llm_result: LLMCallResult | None = None
    raw_response: str = ""

    model_config = {"frozen": True}


@dataclass(frozen=True, slots=True)
class NPCVoiceProposal:
    """Complete proposal from a Voices agent for one NPC response."""

    npc_id: NPCId
    player_said: str
    dialogue: DialogueLine
    trace_id: str
    llm_result: LLMCallResult
    attempts: int = 1

    model_config = {"frozen": True}


@dataclass
class NPCVoicesConfig:
    """Configuration for the NPC Voices agent."""

    model: str = "openrouter/auto"
    temperature: float = 0.7
    max_tokens: int = 300
    max_retries: int = 2


class NPCVoices:
    """Speaks as one NPC, filtered through that NPC's knowledge slice + belief mode.

    Each NPC has its own Voices instance (or the agent is called per-NPC with
    the appropriate projection). The LLM only sees the NPC's sanitized
    projection — never hidden truth, never other characters' private knowledge.
    """

    def __init__(
        self,
        client: LLMClient | None = None,
        config: NPCVoicesConfig | None = None,
    ):
        self.config = config or NPCVoicesConfig()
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

    async def respond(
        self,
        npc_projection: NPCProjection,
        player_said: str,
        trace_id: str | None = None,
    ) -> NPCVoiceProposal:
        """Generate an NPC dialogue response to what a player's character said.

        The NPC speaks only from its knowledge slice and belief mode. Returns
        a DialogueLine proposal — never mutates state.
        """
        trace_id = trace_id or new_trace_id()
        npc_id = npc_projection.npc_id

        system_prompt = build_npc_system_prompt(npc_projection)
        user_prompt = build_npc_user_prompt(npc_projection, player_said)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Exception | None = None
        result: LLMCallResult | None = None
        raw_response = ""

        for attempt in range(1, self.config.max_retries + 1):
            try:
                result = await self.client.chat_completion(
                    messages=messages,
                    trace_id=trace_id,
                    model=self.config.model,
                    temperature=self.config.temperature,
                    max_tokens=self.config.max_tokens,
                )
                self._record_call(result)
                raw_response = result.content.strip()

                if not raw_response:
                    raise ValueError("NPC returned empty dialogue")

                if npc_projection.own_character is None:
                    raise ValueError("NPC projection is missing its own character sheet")

                dialogue = DialogueLine(
                    npc_id=npc_id,
                    npc_name=npc_projection.own_character.name,
                    text=raw_response,
                    belief_mode=str(npc_projection.belief_mode),
                    trace_id=trace_id,
                    llm_result=result,
                    raw_response=raw_response,
                )

                logger.debug(
                    "voices_response npc=%s mode=%s trace=%s attempt=%d",
                    npc_id,
                    npc_projection.belief_mode,
                    trace_id,
                    attempt,
                )

                return NPCVoiceProposal(
                    npc_id=npc_id,
                    player_said=player_said,
                    dialogue=dialogue,
                    trace_id=trace_id,
                    llm_result=result,
                    attempts=attempt,
                )

            except Exception as exc:  # noqa: BLE001 — bounded retry on any LLM failure
                last_error = exc
                logger.warning(
                    "voices_attempt_failed npc=%s trace=%s attempt=%d error=%s",
                    npc_id,
                    trace_id,
                    attempt,
                    exc,
                )
                if attempt < self.config.max_retries:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response was invalid or empty. "
                                "Reply with only the NPC's dialogue line, in character, "
                                "no preface or explanation."
                            ),
                        }
                    )

        if result is not None:
            self._call_count += 1
        raise last_error or ValueError(
            f"NPC {npc_id} could not produce dialogue after {self.config.max_retries} attempts"
        )

    async def respond_concurrent(
        self,
        requests: list[tuple[NPCProjection, str, str | None]],
    ) -> list[NPCVoiceProposal]:
        """Respond to multiple NPC requests concurrently.

        Each request is (npc_projection, player_said, trace_id). Runs all LLM
        calls concurrently so one slow NPC never blocks another (hard rule #5).
        """
        import asyncio

        results = await asyncio.gather(
            *(
                self.respond(npc_proj, player_said, trace_id)
                for npc_proj, player_said, trace_id in requests
            ),
            return_exceptions=True,
        )

        proposals: list[NPCVoiceProposal] = []
        for result in results:
            if isinstance(result, BaseException):
                logger.error("Voices concurrent request failed: %s", result)
            else:
                proposals.append(result)
        return proposals

    def _record_call(self, result: LLMCallResult) -> None:
        """Track every provider call for cost/token/trace accounting."""
        self._call_count += 1
        self._accounting_totals["calls"] += 1
        self._accounting_totals["tokens"] += result.total_tokens
        self._accounting_totals["cost_usd"] += result.cost_usd
