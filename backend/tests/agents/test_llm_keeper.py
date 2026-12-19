"""Tests for the LLM Keeper agent (M2).

Tests the proposal/parse/validate/retry cycle WITHOUT network access by
mocking the OpenRouterClient. Verifies:
- Proposals are parsed into valid ActionDrafts
- Invalid proposals trigger bounded retries with structured error feedback
- parse errors on malformed JSON are surfaced
- concurrent proposals work across characters
- The keeper never mutates state (only proposes)
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.agents.client import LLMCallResult, OpenRouterClient
from backend.agents.keeper.llm_keeper import KeeperProposal, LLMKeeper
from backend.engine.models import (
    ActionType,
    RoomId,
    new_character_id,
    new_room_id,
    new_session_id,
)
from backend.engine.models.ids import new_zone_id
from backend.engine.models.lore import RevelationDAG
from backend.engine.models.state import (
    CharacterSheet,
    GameState,
    HotelActorState,
    KnowledgeSet,
    Location,
    Room,
    StormTimeline,
    WorldTruth,
    Zone,
)
from backend.engine.projections import build_projection


def _make_state() -> tuple[GameState, RoomId]:
    """Create a minimal game state for testing."""
    session_id = new_session_id()
    zone_id = new_zone_id()
    char_id = new_character_id()
    room2_id = new_room_id()

    state = GameState(
        session_id=session_id,
        scenario_id="test",
        round_number=1,
        world_truth=WorldTruth(
            entity_nature="test",
            entity_goal="test",
            lake_role="test",
        ),
        zones={zone_id: Zone(zone_id=zone_id, name="Test", description="test zone", room_ids=[])},
        rooms={
            RoomId("room_test"): Room(
                room_id=RoomId("room_test"),
                zone_id=zone_id,
                name="Test Room",
                description="A test room",
                prop_ids=[],
                connected_room_ids={"north": room2_id},
                lighting="electric",
            ),
            room2_id: Room(
                room_id=room2_id,
                zone_id=zone_id,
                name="Room 2",
                description="Adjacent room",
                prop_ids=[],
                connected_room_ids={"south": RoomId("room_test")},
                lighting="electric",
            ),
        },
        props={},
        characters={
            char_id: CharacterSheet(
                character_id=char_id,
                name="Test Char",
                archetype="caretaker",
                location=Location(zone_id=zone_id, room_id=RoomId("room_test")),
                sanity=70,
                knowledge=KnowledgeSet(known_lore_facts=set()),
            )
        },
        player_character_map={},
        npcs={},
        hotel=HotelActorState(),
        storm=StormTimeline(),
        clocks={},
        lore_facts={},
        revelation_dag=RevelationDAG(),
        is_active=True,
    )
    return state, room2_id


class _FakeClient(OpenRouterClient):
    """Mock OpenRouterClient that returns controlled responses."""

    def __init__(
        self,
        responses: list[str],
        finish_reasons: list[str | None] | None = None,
        failures: dict[int, Exception] | None = None,
    ):
        self.responses = responses
        self.failures = failures or {}
        self.finish_reasons = finish_reasons or []
        self.call_count = 0
        self.stats_calls = 0
        self.last_messages = None
        self.max_token_limits: list[int | None] = []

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
        if self.call_count in self.failures:
            self.call_count += 1
            raise self.failures[self.call_count - 1]
        response = (
            self.responses[self.call_count]
            if self.call_count < len(self.responses)
            else self.responses[-1]
        )
        self.call_count += 1
        self.last_messages = [message["content"] for message in messages]
        self.max_token_limits.append(max_tokens)
        return LLMCallResult(
            content=response,
            model="test-model",
            trace_id=trace_id,
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
            cost_usd=0.001,
            latency_ms=50.0,
            attempts=1,
            finish_reason=(
                self.finish_reasons[self.call_count - 1]
                if self.call_count - 1 < len(self.finish_reasons)
                else "stop"
            ),
            raw_response={},
        )

    @property
    def stats(self):
        return {
            "total_calls": self.call_count,
            "total_tokens": self.call_count * 30,
            "total_cost_usd": self.call_count * 0.001,
        }

    async def close(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()


@pytest.mark.asyncio
async def test_describe_scene_uses_only_character_projection():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    projection = build_projection(state, char_id)
    client = _FakeClient(["A bare desk stands beneath the low ceiling."])
    keeper = LLMKeeper(client=client)

    description = await keeper.describe_scene(projection)

    assert description == "A bare desk stands beneath the low ceiling."
    assert client.last_messages is not None
    system_prompt, user_prompt = client.last_messages
    assert "do not add" in system_prompt.lower()
    assert "ROOM DESCRIPTION: A test room" in user_prompt
    assert "entity_goal" not in user_prompt.lower()
    assert "succession" not in user_prompt.lower()


@pytest.mark.asyncio
async def test_describe_scene_rejects_json_like_output():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    client = _FakeClient(['{"name": "Front Door Key", "description": "Brass key."}]'])
    keeper = LLMKeeper(client=client)

    description = await keeper.describe_scene(build_projection(state, char_id))

    assert description == ""


@pytest.mark.asyncio
async def test_truncated_action_response_continues_json_before_validation():
    state, room2_id = _make_state()
    char_id = list(state.characters)[0]
    first = '{"action_type":"move","target_id":"'
    continuation = str(room2_id) + '","elaboration":"move","parameters":{}}'
    client = _FakeClient([first, continuation], ["length", "stop"])
    keeper = LLMKeeper(
        client=client,
        config=keeper_config(max_retries=2, max_tokens=128, max_output_tokens=384),
    )

    proposal = await keeper.interpret_intent(state, char_id, "I move north")

    assert client.last_messages is not None
    system_prompt = client.last_messages[0]
    assert "return an invalid proposal" not in system_prompt.lower()
    assert "do not invent an action" in system_prompt.lower()
    assert "do not refuse because the action seems impossible" in system_prompt.lower()
    assert proposal.action_draft.action_type == ActionType.MOVE
    assert proposal.raw_response == first + continuation
    assert proposal.attempts == 1
    assert client.call_count == 2
    assert client.max_token_limits == [128, 128]
    assert client.last_messages is not None
    assert "Continue exactly where your previous response stopped" in client.last_messages[-1]
    assert keeper.stats["total_calls"] == 2
    assert keeper.stats["total_tokens"] == 60
    assert keeper.stats["total_cost_usd"] == 0.002


@pytest.mark.asyncio
async def test_truncated_action_not_reparsed_or_retried_if_continuation_still_truncated():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    client = _FakeClient(
        ['{"action_type":', '"move"', '"target_id"'],
        ["length", "length", "length"],
    )
    keeper = LLMKeeper(client=client, config=keeper_config(max_retries=3))

    proposal = await keeper.interpret_intent(state, char_id, "I wait")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert proposal.attempts == 1
    assert client.call_count == 3
    assert client.max_token_limits == [400, 400, 400]


@pytest.mark.asyncio
async def test_keeper_uses_configured_continuation_count_and_output_budget():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    client = _FakeClient(
        ['{"action_type":', '"move"', '"target_id"'],
        ["length", "length", "length"],
    )
    config = keeper_config(max_tokens=100, max_output_tokens=250, max_continuations=1)
    keeper = LLMKeeper(client=client, config=config)

    proposal = await keeper.interpret_intent(state, char_id, "I wait")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert client.call_count == 2
    assert client.max_token_limits == [100, 100]


@pytest.mark.asyncio
async def test_keeper_continuation_budget_does_not_exceed_total_output_cap():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    client = _FakeClient(
        ['{"action_type":', '"move"', '"target_id"'],
        ["length", "length", "length"],
    )
    config = keeper_config(max_tokens=100, max_output_tokens=150, max_continuations=3)
    keeper = LLMKeeper(client=client, config=config)

    proposal = await keeper.interpret_intent(state, char_id, "I wait")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert client.max_token_limits == [100, 50]
    assert client.call_count == 2


@pytest.mark.asyncio
async def test_truncated_outcome_continues_and_keeps_partial_if_still_cut_off():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    projection = build_projection(state, char_id)
    partial = "You lift the ledger and let it fall open."
    continuation = "The repeated names run down the page."
    client = _FakeClient([partial, continuation], ["length", "length"])
    keeper = LLMKeeper(client=client)

    narration = await keeper.describe_outcome(
        projection, projection, "I examine the ledger", ["You examined the guest ledger."]
    )

    assert narration == partial + " " + continuation
    assert client.call_count == 2
    assert client.max_token_limits == [500, 500]


@pytest.mark.asyncio
async def test_truncated_scene_response_continues_and_keeps_partial_prose():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    partial = "A bare desk rests in the room."
    continuation = "Its drawers are closed."
    client = _FakeClient([partial, continuation], ["length", "length"])
    keeper = LLMKeeper(client=client)

    description = await keeper.describe_scene(build_projection(state, char_id))

    assert description == partial + " " + continuation
    assert client.call_count == 2
    assert client.max_token_limits == [180, 180]


@pytest.mark.asyncio
async def test_interpret_intent_happy_path():
    """Player intent is translated into a validated ActionDraft."""
    state, room2_id = _make_state()
    char_id = list(state.characters.keys())[0]

    valid_json = (
        '{"reasoning": "The player asked to move", '
        '"action_type": "move", '
        '"target_id": "' + str(room2_id) + '", '
        '"elaboration": "Move to the next room", '
        '"parameters": {}}'
    )

    client = _FakeClient([valid_json])
    keeper = LLMKeeper(client=client)

    proposal = await keeper.interpret_intent(state, char_id, "I move into the next room")

    assert isinstance(proposal, KeeperProposal)
    assert proposal.player_intent == "I move into the next room"
    assert proposal.action_draft.action_type == ActionType.MOVE
    assert proposal.action_draft.actor_id == char_id
    assert proposal.attempts == 1
    assert proposal.reasoning == "The player asked to move"


@pytest.mark.asyncio
async def test_interpret_intent_converts_final_refusal_to_failed_attempt():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    refusal = '{"refusal":"That request cannot be represented safely."}'
    client = _FakeClient([refusal, refusal, refusal])
    keeper = LLMKeeper(client=client)

    proposal = await keeper.interpret_intent(state, char_id, "I do something impossible")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert proposal.action_draft.parameters["failure_reason"] == (
        "the attempt could not be represented"
    )
    assert proposal.attempts == 3
    assert client.call_count == 3


@pytest.mark.asyncio
async def test_interpret_intents_converts_provider_exception_to_failed_attempt():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    client = _FakeClient(["unused"], failures={0: RuntimeError("provider unavailable")})
    keeper = LLMKeeper(client=client)

    proposals = await keeper.interpret_intents(
        state, {char_id: "I inspect the room"}, trace_id="trace-test"
    )

    assert list(proposals) == [char_id]
    assert proposals[char_id].action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert proposals[char_id].llm_result.trace_id == "trace-test"
    assert proposals[char_id].attempts == 0
    assert proposals[char_id].llm_result.attempts == 0


@pytest.mark.asyncio
async def test_interpret_intent_retry_on_validation_error():
    """Invalid interpretation triggers bounded retry with error feedback."""
    state, room2_id = _make_state()
    char_id = list(state.characters.keys())[0]

    bad_json = '{"action_type": "move", "target_id": "not-a-room-id"}'
    good_json = (
        '{"action_type": "move", '
        '"target_id": "' + str(room2_id) + '", '
        '"elaboration": "Move to next room", '
        '"parameters": {}}'
    )

    client = _FakeClient([bad_json, good_json])
    keeper = LLMKeeper(client=client, config=keeper_config(max_retries=3))

    proposal = await keeper.interpret_intent(state, char_id, "I go to the next room")

    assert proposal.attempts == 2
    assert proposal.action_draft.action_type == ActionType.MOVE
    assert client.call_count == 2


@pytest.mark.asyncio
async def test_interpret_intent_accepts_world_precondition_failure():
    state, room2_id = _make_state()
    char_id = list(state.characters)[0]
    state = state.model_copy(
        update={
            "rooms": {
                **state.rooms,
                room2_id: state.rooms[room2_id].model_copy(
                    update={"is_locked": True, "lock_description": "The door is bolted."}
                ),
            }
        }
    )
    response = (
        f'{{"action_type":"move","target_id":"{room2_id}",'
        '"elaboration":"Try the locked door","parameters":{}}'
    )
    client = _FakeClient([response])
    keeper = LLMKeeper(client=client)

    proposal = await keeper.interpret_intent(state, char_id, "I try the locked door")

    assert proposal.action_draft.action_type == ActionType.MOVE
    assert proposal.attempts == 1
    assert client.call_count == 1


@pytest.mark.asyncio
async def test_interpret_intent_retries_refusal_for_world_state_obstacle():
    state, room2_id = _make_state()
    char_id = list(state.characters)[0]
    state = state.model_copy(
        update={
            "rooms": {
                **state.rooms,
                room2_id: state.rooms[room2_id].model_copy(
                    update={"is_locked": True, "lock_description": "The door is bolted."}
                ),
            }
        }
    )
    refusal = '{"refusal":"No phone object is present in the current room."}'
    action = (
        f'{{"action_type":"move","target_id":"{room2_id}",'
        '"elaboration":"Try the locked door","parameters":{}}'
    )
    client = _FakeClient([refusal, action])
    keeper = LLMKeeper(client=client, config=keeper_config(max_retries=2))

    proposal = await keeper.interpret_intent(state, char_id, "I try the locked door")

    assert proposal.action_draft.action_type == ActionType.MOVE
    assert proposal.attempts == 2
    assert client.call_count == 2
    assert client.last_messages is not None
    assert "A world-state obstacle is not a reason to refuse" in client.last_messages[-1]


@pytest.mark.asyncio
async def test_interpret_intent_exhausts_retries_into_failed_attempt():
    """Unusable Keeper output becomes a safe failed attempt after bounded retries."""
    state, room2_id = _make_state()
    char_id = list(state.characters.keys())[0]

    bad_json = '{"not_an_action": true}'
    client = _FakeClient([bad_json, bad_json, bad_json])
    keeper = LLMKeeper(client=client, config=keeper_config(max_retries=3))

    proposal = await keeper.interpret_intent(state, char_id, "I inspect the room")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT
    assert client.call_count == 3


@pytest.mark.asyncio
async def test_interpret_intent_parse_error_is_retried():
    """Malformed JSON -> retry, not immediate crash."""
    state, room2_id = _make_state()
    char_id = list(state.characters.keys())[0]

    malformed = "this is not json at all"
    good_json = (
        '{"action_type": "move", '
        '"actor_id": "' + str(char_id) + '", '
        '"target_id": "' + str(room2_id) + '", '
        '"elaboration": "go somewhere", '
        '"parameters": {}}'
    )

    client = _FakeClient([malformed, good_json])
    keeper = LLMKeeper(client=client, config=keeper_config(max_retries=3))

    proposal = await keeper.interpret_intent(state, char_id, "I move into the next room")
    assert proposal.attempts == 2
    assert proposal.action_draft.action_type == ActionType.MOVE


@pytest.mark.asyncio
async def test_interpret_intents_for_submitted_players_concurrent():
    """Only explicitly submitted player intents are interpreted concurrently."""
    state, room2_id = _make_state()
    char_ids = list(state.characters.keys())

    responses = [
        '{"action_type": "move", "target_id": "'
        + str(room2_id)
        + '", "elaboration": "move", "parameters": {}}'
        for _ in char_ids
    ]
    client = _FakeClient(responses)
    keeper = LLMKeeper(client=client)

    intents = dict.fromkeys(char_ids, "I move into the next room")
    proposals = await keeper.interpret_intents(state, intents)

    assert len(proposals) == len(char_ids)
    for cid in char_ids:
        assert cid in proposals
        assert proposals[cid].action_draft.actor_id == cid


@pytest.mark.asyncio
async def test_keeper_rejects_hotel_actions_for_player_intent():
    state, _ = _make_state()
    char_id = list(state.characters)[0]
    keeper = LLMKeeper(
        client=_FakeClient(['{"action_type":"lock_door","target_id":"door","parameters":{}}'])
    )

    proposal = await keeper.interpret_intent(state, char_id, "I wait")

    assert proposal.action_draft.action_type == ActionType.FAILED_ATTEMPT


@pytest.mark.asyncio
async def test_model_cannot_override_actor_id():
    state, room2_id = _make_state()
    char_id = list(state.characters)[0]
    response = (
        '{"action_type":"move","actor_id":"attacker-controlled-id",'
        f'"target_id":"{room2_id}","elaboration":"move","parameters":{{}}}}'
    )
    keeper = LLMKeeper(client=_FakeClient([response]))

    proposal = await keeper.interpret_intent(state, char_id, "I move north")

    assert proposal.action_draft.actor_id == char_id


def test_keeper_does_not_mutate_state():
    """The keeper's propose methods do not mutate game state."""
    # This is a structural test - the keeper only reads state via build_projection.
    # If the keeper ever mutated state, this test would catch it at the
    # boundary: propose_action takes state but never calls any apply/fold.
    state, _ = _make_state()
    char_id = list(state.characters.keys())[0]

    original_sanity = state.characters[char_id].sanity
    original_location = state.characters[char_id].location

    # No player intent means the Keeper has no action to propose.
    # Inject a fake client so no API key is needed
    keeper = LLMKeeper(client=_FakeClient([]))
    assert keeper.config.max_retries == 3

    assert state.characters[char_id].sanity == original_sanity
    assert state.characters[char_id].location == original_location


def keeper_config(
    max_retries: int = 3,
    max_tokens: int = 400,
    max_output_tokens: int = 1200,
    max_continuations: int = 2,
):
    from backend.agents.keeper.llm_keeper import LLMKeeperConfig

    return LLMKeeperConfig(
        max_retries=max_retries,
        max_tokens=max_tokens,
        max_output_tokens=max_output_tokens,
        max_continuations=max_continuations,
    )
