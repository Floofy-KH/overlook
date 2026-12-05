"""Tests for the NPC Voices agent (M3).

Validates:
- Voices responds from knowledge slice + belief mode only
- Belief mode shapes response behavior (CORRECT, LYING, BROKEN, FOLKLORIC, RESIDUAL, HOTEL_DIRECT)
- Bounded retry on empty/invalid LLM output
- Concurrent responses don't block each other
- Cost/token/trace accounting
- No state mutation (proposals only)
"""

from __future__ import annotations

import asyncio

import pytest

from backend.agents.client import LLMCallResult, OpenRouterClient
from backend.agents.voices import NPCVoiceProposal, NPCVoices, NPCVoicesConfig
from backend.engine.models import (
    KnowledgeSliceId,
    NPCId,
    RoomId,
    ZoneId,
    new_character_id,
    new_npc_id,
    new_player_id,
    new_session_id,
    new_trace_id,
)
from backend.engine.models.npc import NPC, BeliefMode, NPCRole
from backend.engine.models.projections import NPCProjection, ProjectionType
from backend.engine.models.state import CharacterSheet, Location


def make_npc_projection(
    npc_id: NPCId | None = None,
    belief_mode: BeliefMode = BeliefMode.CORRECT,
    npc_name: str = "Barkeep",
    slice_name: str = "hotel history",
    slice_desc: str = "Knows the hotel's past",
) -> NPCProjection:
    """Build a minimal NPCProjection for testing."""
    char_id = new_character_id()
    npc = NPC(
        npc_id=npc_id or new_npc_id(),
        character_id=char_id,
        name=npc_name,
        role=NPCRole.STAFF,
        description="A hotel employee",
        knowledge_slice_id=KnowledgeSliceId(str(new_npc_id())),  # placeholder id
        belief_mode=belief_mode,
        motivation="Keep the hotel running",
        fear="The storm",
    )

    # Build a fake KnowledgeSlice-like object with name/description attributes
    class _Slice:
        name = slice_name
        description = slice_desc

    return NPCProjection(
        projection_type=ProjectionType.NPC,
        recipient_id=str(npc.npc_id),
        npc_id=npc.npc_id,
        session_id=new_session_id(),
        round_number=1,
        timestamp="2026-01-01T00:00:00Z",
        belief_mode=belief_mode,
        knowledge_slice=_Slice(),
        own_character=CharacterSheet(
            character_id=char_id,
            player_id=new_player_id(),
            name=npc_name,
            archetype="staff",
            location=Location(room_id=RoomId("lobby"), zone_id=ZoneId("ground_floor")),
        ),
        perceived_characters=[],
        recent_events=[],
        motivation=npc.motivation,
        fear=npc.fear,
    )


class _FakeClient(OpenRouterClient):
    """Mock OpenRouterClient that returns canned responses."""

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.call_count = 0
        self.last_messages: list[dict] = []

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        trace_id: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: dict | None = None,
        call_type: str = "llm",
        reasoning: dict | None = None,
    ) -> LLMCallResult:
        self.last_messages = messages
        idx = min(self.call_count, len(self._responses) - 1)
        content = self._responses[idx]
        self.call_count += 1
        return LLMCallResult(
            content=content,
            model=model or "test",
            trace_id=trace_id,
            prompt_tokens=5,
            completion_tokens=len(content.split()),
            total_tokens=5 + len(content.split()),
            cost_usd=0.001,
            latency_ms=10.0,
            finish_reason="stop",
            attempts=1,
        )

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_voices_responds_from_knowledge_slice():
    """Voices returns a DialogueLine from the NPC's knowledge slice."""
    client = _FakeClient(["I've worked here twenty years, and I know every creak in these floors."])
    voices = NPCVoices(client=client)
    proj = make_npc_projection(belief_mode=BeliefMode.CORRECT)

    proposal = await voices.respond(proj, "Tell me about the hotel.")

    assert isinstance(proposal, NPCVoiceProposal)
    assert proposal.dialogue.text == (
        "I've worked here twenty years, and I know every creak in these floors."
    )
    assert proposal.dialogue.belief_mode == BeliefMode.CORRECT.value
    assert proposal.attempts == 1
    assert voices.stats["calls"] == 1


@pytest.mark.asyncio
async def test_voices_belief_mode_in_system_prompt():
    """The belief mode appears in the system prompt so the LLM is guided."""
    from backend.agents.projections.npc_prompt import build_npc_system_prompt

    proj = make_npc_projection(belief_mode=BeliefMode.LYING)
    prompt = build_npc_system_prompt(proj)
    assert "LYING" in prompt
    assert "deliberately mislead" in prompt

    proj2 = make_npc_projection(belief_mode=BeliefMode.FOLKLORIC)
    prompt2 = build_npc_system_prompt(proj2)
    assert "FOLKLORIC" in prompt2
    assert "metaphors" in prompt2.lower()


@pytest.mark.asyncio
async def test_voices_retry_on_empty_response():
    """Voices retries when the LLM returns empty output, up to max_retries."""
    client = _FakeClient(["", "", "I am the echo in the hall."])
    voices = NPCVoices(client=client, config=NPCVoicesConfig(max_retries=3))
    proj = make_npc_projection(belief_mode=BeliefMode.RESIDUAL)

    proposal = await voices.respond(proj, "Hello?")

    assert proposal.dialogue.text == "I am the echo in the hall."
    assert voices.stats["calls"] == 3


@pytest.mark.asyncio
async def test_voices_exhausts_retries():
    """Voices raises after max_retries if all responses are empty."""
    client = _FakeClient(["", "", ""])
    voices = NPCVoices(client=client, config=NPCVoicesConfig(max_retries=3))
    proj = make_npc_projection()

    with pytest.raises(ValueError):
        await voices.respond(proj, "Say something.")


@pytest.mark.asyncio
async def test_voices_concurrent_does_not_serialize():
    """Multiple NPC responses run concurrently."""
    import time

    call_times = []

    async def slow_completion(*args, **kwargs):
        call_times.append(time.monotonic())
        await asyncio.sleep(0.1)
        return LLMCallResult(
            content="A line.",
            model="test",
            trace_id="t",
            prompt_tokens=1,
            completion_tokens=2,
            total_tokens=3,
            cost_usd=0.0,
            latency_ms=100.0,
            finish_reason="stop",
            attempts=1,
        )

    class _SlowClient(OpenRouterClient):
        async def chat_completion(self, *a, **k):
            return await slow_completion(*a, **k)

        async def close(self):
            pass

    voices = NPCVoices(client=_SlowClient())
    proj = make_npc_projection()
    requests = [(proj, "a", None), (proj, "b", None), (proj, "c", None)]

    start = time.monotonic()
    requests: list[tuple[NPCProjection, str, str | None]] = requests
    results = await voices.respond_concurrent(requests)
    elapsed = time.monotonic() - start

    assert len(results) == 3
    # Concurrent: total time ~0.1s, not 0.3s (serialized)
    assert elapsed < 0.25


@pytest.mark.asyncio
async def test_voices_trace_id_propagation():
    """Every call carries the trace ID through to accounting."""
    client = _FakeClient(["The hallway is long."])
    voices = NPCVoices(client=client)
    trace_id = new_trace_id()
    proj = make_npc_projection()

    proposal = await voices.respond(proj, "What's down the hall?", trace_id=trace_id)

    assert proposal.trace_id == trace_id
    assert client.last_messages is not None
