"""Tests for the Narrator agent (M3).

Validates:
- Narrator converts resolved events into prose for one target character
- Narrator preserves generated prose, including capitalized words and names
- Bounded retry on empty output
- Concurrent narration doesn't serialize per player
- No state mutation (proposals only)
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import cast

import pytest

from backend.agents.client import LLMCallResult, OpenRouterClient
from backend.agents.narrator import NarrationDraft, Narrator, NarratorConfig
from backend.engine.models import (
    PlayerId,
    RoomId,
    ZoneId,
    new_character_id,
    new_session_id,
    new_trace_id,
)
from backend.engine.models.events import RoundStartEvent
from backend.engine.models.projections import NarratorProjection, ProjectionType
from backend.engine.models.state import CharacterSheet, Location, Room, RoomCondition, Zone


def make_narrator_projection(
    target_name: str = "Sarah",
    events: list | None = None,
    sensory: dict | None = None,
) -> NarratorProjection:
    char_id = new_character_id()
    session_id = new_session_id()
    room = Room(
        room_id=RoomId("lobby"),
        zone_id=ZoneId("ground_floor"),
        name="Lobby",
        description="A dim lobby with a brass desk bell.",
        condition=RoomCondition.PRISTINE,
    )
    zone = Zone(
        zone_id=ZoneId("ground_floor"),
        name="Ground Floor",
        description="The hotel's lobby level.",
        room_ids=[RoomId("lobby")],
    )
    return NarratorProjection(
        projection_type=ProjectionType.NARRATOR,
        recipient_id=str(char_id),
        session_id=session_id,
        round_number=1,
        timestamp="2026-01-01T00:00:00Z",
        target_character_id=char_id,
        target_character=CharacterSheet(
            character_id=char_id,
            player_id=PlayerId(str(new_character_id())),
            name=target_name,
            archetype="player",
            location=Location(room_id=RoomId("lobby"), zone_id=ZoneId("ground_floor")),
        ),
        room=room,
        zone=zone,
        atmosphere=["quiet tension", "dust motes"],
        period_details=["rotary phone", "guest ledger", "polaroid camera"],
        narrative_style="slow dread",
        events_to_narrate=events or [],
        sensory_details=sensory or {"sound": ["a distant thud"], "sight": ["flickering light"]},
    )


class _FakeClient(OpenRouterClient):
    def __init__(self, responses: list[str | None]):
        self._responses = list(responses)
        self.call_count = 0
        self.last_messages: list[dict] = []
        self.last_kwargs: dict = {}

    async def chat_completion(self, *args, **kwargs) -> LLMCallResult:
        idx = min(self.call_count, len(self._responses) - 1)
        content = self._responses[idx]
        self.call_count += 1
        self.last_messages = args[0] if args else []
        self.last_kwargs = kwargs
        finish_reason = "length" if content is None else "stop"
        return LLMCallResult(
            content=cast(str, content),
            model="test",
            trace_id="t",
            prompt_tokens=5,
            completion_tokens=len(content.split()) if isinstance(content, str) else 0,
            total_tokens=5 + (len(content.split()) if isinstance(content, str) else 0),
            cost_usd=0.001,
            latency_ms=10.0,
            finish_reason=finish_reason,
            attempts=1,
            raw_response={
                "id": f"generation-{self.call_count}",
                "model": "test",
                "choices": [{"message": {"content": content}}],
            },
        )

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_narrator_narrates_events():
    client = _FakeClient(["The lobby hums with quiet tension as the bell flickers."])
    narrator = Narrator(client=client)
    proj = make_narrator_projection()
    start_event = RoundStartEvent(
        session_id=proj.session_id,
        round_number=1,
        actor_id=proj.target_character_id,
    )
    proj = proj.model_copy(update={"events_to_narrate": [start_event]})

    draft = await narrator.narrate(proj)

    assert isinstance(draft, NarrationDraft)
    assert draft.prose == "The lobby hums with quiet tension as the bell flickers."
    assert draft.target_character_id == proj.target_character_id
    assert narrator.stats["calls"] == 1
    assert client.last_kwargs["reasoning"] == {"enabled": False}
    assert client.last_kwargs["max_tokens"] == 500


@pytest.mark.asyncio
async def test_narrator_does_not_reject_capitalized_words_or_new_names():
    prose = "Across the hall, Margaret appears beside the old clock."
    client = _FakeClient([prose])
    narrator = Narrator(client=client)

    draft = await narrator.narrate(make_narrator_projection())

    assert draft.prose == prose
    assert draft.attempts == 1
    assert client.call_count == 1
    assert narrator.stats["calls"] == 1


@pytest.mark.asyncio
async def test_narrator_uses_configured_max_tokens():
    client = _FakeClient(["The lobby hums softly."])
    narrator = Narrator(client=client, config=NarratorConfig(max_tokens=2400))

    draft = await narrator.narrate(make_narrator_projection())

    assert draft.prose == "The lobby hums softly."
    assert client.last_kwargs["max_tokens"] == 2400


@pytest.mark.asyncio
async def test_narrator_logs_attempt_outcomes_without_logging_prose(caplog):
    caplog.set_level(logging.INFO, logger="nightshift.agents.narrator.narrator")
    client = _FakeClient(["Across the hall, Margaret appears."])
    narrator = Narrator(client=client, config=NarratorConfig(max_retries=2))
    trace_id = new_trace_id()

    draft = await narrator.narrate(make_narrator_projection(), trace_id=trace_id)

    assert draft.prose == "Across the hall, Margaret appears."
    assert client.last_kwargs["call_type"] == "narrator"
    assert f"trace={trace_id}" in caplog.text
    assert "outcome=accepted" in caplog.text
    assert "generation-1" in caplog.text
    assert "generation-2" not in caplog.text
    assert "Across the hall, Margaret appears." not in caplog.text
    assert "response_chars=" in caplog.text
    assert "cost_usd=" in caplog.text
    assert "request_max_tokens=500" in caplog.text


@pytest.mark.asyncio
async def test_narrator_does_not_retry_empty_truncated_output(caplog):
    caplog.set_level(logging.WARNING, logger="nightshift.agents.narrator.narrator")
    client = _FakeClient([None, "The lobby is quiet."])
    narrator = Narrator(client=client, config=NarratorConfig(max_retries=2))

    draft = await narrator.narrate(make_narrator_projection())

    assert draft.prose == ""
    assert draft.attempts == 1
    assert client.call_count == 1
    assert "outcome=truncated" in caplog.text
    assert "request_chars=" in caplog.text
    assert "max_tokens=500" in caplog.text
    assert "response_chars=0" in caplog.text


@pytest.mark.asyncio
async def test_narrator_concurrent_does_not_serialize():
    """Multiple narrations run concurrently."""

    async def slow_completion(*args, **kwargs):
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

    narrator = Narrator(client=_SlowClient())
    proj = make_narrator_projection()
    requests: list[tuple[NarratorProjection, str | None]] = [(proj, None)] * 3

    start = time.monotonic()
    results = await narrator.narrate_concurrent(requests)
    elapsed = time.monotonic() - start

    assert len(results) == 3
    assert elapsed < 0.25


@pytest.mark.asyncio
async def test_narrator_trace_id_propagation():
    client = _FakeClient(["The lobby is quiet."])
    narrator = Narrator(client=client)
    trace_id = new_trace_id()
    proj = make_narrator_projection()

    draft = await narrator.narrate(proj, trace_id=trace_id)

    assert draft.trace_id == trace_id
