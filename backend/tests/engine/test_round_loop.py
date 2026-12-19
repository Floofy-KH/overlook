"""Tests for the Round Loop Driver (Workstream 4)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import cast

import pytest

from backend.engine.models import (
    CharacterId,
    CharacterSheet,
    ClockTickEvent,
    GameState,
    Hazard,
    Location,
    LoreFactId,
    NPCId,
    Prop,
    PropType,
    Room,
    RoomCondition,
    Zone,
    new_character_id,
    new_prop_id,
    new_room_id,
    new_zone_id,
)
from backend.engine.models.actions import ActionDraft, ActionType
from backend.engine.models.lore import RevelationDAG
from backend.engine.models.state import HotelActorState, KnowledgeSet, StormTimeline, WorldTruth
from backend.engine.persistence import create_event_store
from backend.gateway.intent_collector import collect_intents
from backend.gateway.narration import NarrationPayload, narrate_events
from backend.gateway.persistence import create_session_store
from backend.gateway.publish import publish_narration
from backend.gateway.resolution import resolve_intents
from backend.gateway.rounds import RoundLoop


@pytest.fixture
def test_setup():
    """Create a test session with basic state."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)

    try:
        event_store = create_event_store(
            db_path=db_path,
            snapshot_interval=10,
            wal_mode=True,
        )

        session_store = create_session_store(
            db_path=db_path,
            event_store=event_store,
        )

        session = session_store.create_session(
            scenario_id="test_scenario",
            name="Test Session",
            max_players=2,
        )

        # Add two players with characters
        player1 = session_store.add_player(session.session_id, is_keeper=False)
        player2 = session_store.add_player(session.session_id, is_keeper=False)

        char1_id = new_character_id()
        char2_id = new_character_id()

        session_store.assign_character(session.session_id, player1.player_id, char1_id)
        session_store.assign_character(session.session_id, player2.player_id, char2_id)

        # Create initial game state
        zone_id = new_zone_id()
        room1_id = new_room_id()
        room2_id = new_room_id()

        zone = Zone(
            zone_id=zone_id,
            name="Test Zone",
            description="A test zone",
            connected_zone_ids=[],
            room_ids=[room1_id, room2_id],
        )

        room1 = Room(
            room_id=room1_id,
            zone_id=zone_id,
            name="Room 1",
            description="First room",
            condition=RoomCondition.PRISTINE,
            hazard=Hazard.NONE,
            lighting="electric",
            connected_room_ids={"north": room2_id},
            prop_ids=[],
            is_locked=False,
        )

        room2 = Room(
            room_id=room2_id,
            zone_id=zone_id,
            name="Room 2",
            description="Second room",
            condition=RoomCondition.PRISTINE,
            hazard=Hazard.NONE,
            lighting="electric",
            connected_room_ids={"south": room1_id},
            prop_ids=[],
            is_locked=False,
        )

        char1 = CharacterSheet(
            character_id=char1_id,
            player_id=player1.player_id,
            name="Alice",
            archetype="investigator",
            location=Location(room_id=room1_id, zone_id=zone_id),
            sanity=100,
            stress=0,
            rift={},
            knowledge=KnowledgeSet(),
            inventory=[],
            journal_entries=[],
        )

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=player2.player_id,
            name="Bob",
            archetype="historian",
            location=Location(room_id=room1_id, zone_id=zone_id),
            sanity=100,
            stress=0,
            rift={},
            knowledge=KnowledgeSet(),
            inventory=[],
            journal_entries=[],
        )

        # Add a prop with lore to room1
        prop_id = new_prop_id()
        prop = Prop(
            prop_id=prop_id,
            room_id=room1_id,
            name="Old Diary",
            description="A dusty diary",
            prop_type=PropType.DIARY,
            lore_fact_ids=[LoreFactId("lore_fact_1")],
        )
        room1.prop_ids.append(prop_id)

        world_truth = WorldTruth(
            entity_nature="Test Entity",
            entity_goal="Test Goal",
            lake_role="Test Lake Role",
            tier_definitions={0: "Surface", 1: "Pattern", 2: "Hidden", 3: "Core"},
        )

        hotel = HotelActorState()
        storm = StormTimeline()

        state = GameState(
            session_id=session.session_id,
            scenario_id="test_scenario",
            round_number=0,
            night=1,
            is_active=True,
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room1_id: room1, room2_id: room2},
            props={prop_id: prop},
            characters={char1_id: char1, char2_id: char2},
            player_character_map={player1.player_id: char1_id, player2.player_id: char2_id},
            npcs={},
            lore_facts={},
            hotel=hotel,
            storm=storm,
            clocks={},
            revelation_dag=RevelationDAG(),
            event_log=[],
            all_journal_entries={},
        )

        # Save initial state
        session_store.save_game_state(state)

        yield (
            session_store,
            session.session_id,
            char1_id,
            char2_id,
            player1.player_id,
            player2.player_id,
        )
    finally:
        # Cleanup
        if db_path.exists():
            db_path.unlink()
        for suffix in ["-wal", "-shm"]:
            wal_path = Path(str(db_path) + suffix)
            if wal_path.exists():
                wal_path.unlink()


class TestIntentCollector:
    """Tests for intent collection."""

    def test_collect_intents_returns_dict(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)

        assert isinstance(intents, dict)
        assert char1_id in intents
        assert char2_id in intents
        assert all(isinstance(v, ActionDraft) for v in intents.values())

    def test_intents_are_action_drafts(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)

        for char_id, intent in intents.items():
            assert intent.actor_id == char_id
            assert intent.action_type in ActionType
            assert intent.target_id is not None or intent.action_type == ActionType.SHOUT


class TestResolution:
    """Tests for intent resolution."""

    def test_resolve_intents_returns_events(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)
        events = resolve_intents(state, intents)

        assert isinstance(events, list)
        assert len(events) > 0
        # resolve_intents returns action events (examine, move, etc.) and hotel_activity_change
        # round_start/round_end are added by RoundLoop, not resolve_intents
        event_types = [e.event_type.value for e in events]
        assert len(event_types) > 0
        # Should have some action events
        assert any(t in ("examine", "move", "talk", "shout") for t in event_types)

    def test_movement_resolves_first(self, test_setup):
        """Verify movement actions resolve before communication/investigation."""
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        # Create intents: char1 moves, char2 examines
        move_intent = ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=char1_id,
            target_id=str(list(state.rooms.values())[1].room_id),  # room2
            elaboration="Move to room 2",
        )
        examine_intent = ActionDraft(
            action_type=ActionType.EXAMINE,
            actor_id=char2_id,
            target_id=str(list(state.rooms.values())[0].room_id),  # room1
            elaboration="Examine room",
        )

        intents = {char1_id: move_intent, char2_id: examine_intent}
        events = resolve_intents(state, intents)

        # Find action events (not round_start/end)
        action_events = [e for e in events if e.event_type.value in ("move", "examine")]

        # Move should come before examine
        move_idx = next(i for i, e in enumerate(action_events) if e.event_type.value == "move")
        examine_idx = next(
            i for i, e in enumerate(action_events) if e.event_type.value == "examine"
        )
        assert move_idx < examine_idx

    def test_move_resolves_before_talk_and_updates_validation_state(self, test_setup):
        from backend.engine.models.events import TalkEvent

        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        room2 = list(state.rooms.values())[1]
        char2 = state.characters[char2_id].model_copy(
            update={"location": Location(room_id=room2.room_id, zone_id=room2.zone_id)}
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})
        intents = {
            char1_id: ActionDraft(
                action_type=ActionType.MOVE,
                actor_id=char1_id,
                target_id=str(room2.room_id),
            ),
            char2_id: ActionDraft(
                action_type=ActionType.TALK,
                actor_id=char2_id,
                target_id=str(char1_id),
                elaboration="We need to compare notes.",
            ),
        }

        events = resolve_intents(state, intents)

        assert any(event.event_type.value == "move" for event in events)
        assert any(isinstance(event, TalkEvent) for event in events)
        assert not any(
            getattr(event, "success", True) is False
            and getattr(event, "actor_id", None) == char2_id
            for event in events
        )

    def test_world_precondition_failure_is_narrated_to_actor_only(self, test_setup):
        from backend.engine.models.events import ActionEvent
        from backend.gateway.narration import _filter_witnessed_events, _summarize_event

        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        destination = list(state.rooms.values())[1]
        locked_destination = destination.model_copy(
            update={"is_locked": True, "lock_description": "The bolt will not move."}
        )
        state = state.model_copy(
            update={"rooms": {**state.rooms, destination.room_id: locked_destination}}
        )
        intent = ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=char1_id,
            target_id=str(destination.room_id),
            elaboration="I try the locked door.",
        )

        events = resolve_intents(state, {char1_id: intent})
        failure = next(event for event in events if isinstance(event, ActionEvent))
        assert failure.success is False
        assert failure.actor_id == char1_id
        assert "locked" in (failure.error_message or "")
        assert _filter_witnessed_events([failure], char1_id) == [failure]
        assert _filter_witnessed_events([failure], char2_id) == []
        assert "You tried to move" in _summarize_event(failure, char1_id)
        assert "locked" in _summarize_event(failure, char1_id)

    def test_failed_phone_attempt_is_visible_only_to_caller(self, test_setup):
        from backend.engine.models.events import PhoneEvent
        from backend.engine.models.ids import CharacterId, new_trace_id
        from backend.gateway.narration import _filter_witnessed_events, _summarize_event

        session_store, session_id, caller_id, recipient_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        event = PhoneEvent(
            session_id=session_id,
            trace_id=new_trace_id(),
            round_number=state.round_number,
            actor_id=caller_id,
            target_id=CharacterId(recipient_id),
            message="The key is under the desk.",
            line_cut=True,
            failure_reason="target_no_phone",
            action_type="phone",
            success=False,
        )

        assert _filter_witnessed_events([event], caller_id) == [event]
        assert _filter_witnessed_events([event], recipient_id) == []
        assert "You tried to call" in _summarize_event(event, caller_id)
        assert "received a phone call" not in _summarize_event(event, recipient_id)

    def test_gateway_failed_attempt_records_actor_only_event(self, test_setup):
        from backend.engine.models.events import ActionEvent
        from backend.gateway.narration import _filter_witnessed_events, _summarize_event

        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        intent = ActionDraft(
            action_type=ActionType.FAILED_ATTEMPT,
            actor_id=char1_id,
            elaboration="I inspect the impossible thing",
            parameters={"failure_reason": "I couldn't make out a clear action."},
        )

        events = resolve_intents(state, {char1_id: intent})
        failure = next(event for event in events if isinstance(event, ActionEvent))

        assert failure.success is False
        assert failure.action_type == ActionType.FAILED_ATTEMPT
        assert failure.actor_id == char1_id
        assert failure.error_message == "I couldn't make out a clear action."
        assert _filter_witnessed_events([failure], char1_id) == [failure]
        assert _filter_witnessed_events([failure], char2_id) == []
        assert "You tried to do that" in _summarize_event(failure, char1_id)

    def test_validation_errors_create_events(self, test_setup):
        """Invalid intents should generate error events, not crash."""
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        # Invalid intent: move to non-existent room
        bad_intent = ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=char1_id,
            target_id="room_nonexistent",
            elaboration="Try to move to invalid room",
        )

        intents = {char1_id: bad_intent}
        events = resolve_intents(state, intents)

        # Should have error event
        error_events = [e for e in events if hasattr(e, "success") and e.success is False]
        assert len(error_events) > 0

    def test_private_hotel_events_are_only_visible_to_the_target(self, test_setup):
        from backend.engine.models.events import WhisperEvent
        from backend.engine.models.ids import new_trace_id
        from backend.gateway.narration import _filter_witnessed_events, _summarize_event

        _, session_id, char1_id, char2_id, _, _ = test_setup
        whisper = WhisperEvent(
            session_id=session_id,
            trace_id=new_trace_id(),
            target_id=char1_id,
            content="behind the boiler",
            is_true=False,
            hotel_action_type="whisper",
            activity_points_spent=1,
            remaining_activity_points=0,
        )

        assert _filter_witnessed_events([whisper], char1_id) == [whisper]
        assert _filter_witnessed_events([whisper], char2_id) == []
        assert "behind the boiler" in _summarize_event(whisper, char1_id)
        assert "behind the boiler" not in _summarize_event(whisper, char2_id)


class TestNarration:
    """Tests for narration payload generation."""

    def test_narrate_events_returns_payload(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)
        events = resolve_intents(state, intents)

        narration = narrate_events(events, state, 1)

        assert isinstance(narration, NarrationPayload)
        assert narration.session_id == session_id
        assert narration.round_number == 1
        assert narration.events == events
        assert char1_id in narration.character_narrations
        assert char2_id in narration.character_narrations
        assert narration.keeper_summary != ""
        assert isinstance(narration.narrator_notes, list)

    def test_character_narration_has_projection(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)
        events = resolve_intents(state, intents)

        narration = narrate_events(events, state, 1)

        char_narration = narration.character_narrations[char1_id]
        assert char_narration.character_id == char1_id
        assert char_narration.prose_summary != ""
        assert isinstance(char_narration.event_summaries, list)
        # Projection should have expected keys
        assert char_narration.projection["current_room"] is not None
        assert char_narration.projection["projection_type"] == "player"
        assert "visible_props" in char_narration.projection
        assert "known_lore_count" in char_narration.projection

    def test_talk_event_is_visible_only_to_its_participants(self, test_setup):
        from backend.engine.models.events import TalkEvent
        from backend.engine.models.ids import new_trace_id
        from backend.gateway.narration import _filter_witnessed_events, _summarize_event

        _, session_id, char1_id, char2_id, _, _ = test_setup
        talk = TalkEvent(
            session_id=session_id,
            trace_id=new_trace_id(),
            actor_id=char1_id,
            target_id=char2_id,
            topic="the ledger",
        )

        assert _filter_witnessed_events([talk], char1_id) == [talk]
        assert _filter_witnessed_events([talk], char2_id) == [talk]
        assert _filter_witnessed_events([talk], CharacterId("unrelated")) == []
        assert "the ledger" not in _summarize_event(talk, CharacterId("unrelated"))
        assert _summarize_event(talk, char2_id) == "Someone talked to you about the ledger"

    def test_event_summaries_are_strings(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)
        events = resolve_intents(state, intents)

        narration = narrate_events(events, state, 1)

        for char_narration in narration.character_narrations.values():
            for summary in char_narration.event_summaries:
                assert isinstance(summary, str)
                assert len(summary) > 0


class TestRoundLoop:
    """Tests for the complete round loop."""

    def test_run_round_completes_successfully(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        loop = RoundLoop(session_store=session_store)
        result = loop.run_round(session_id)

        assert result.success is True
        assert result.round_number == 1
        assert result.events_generated > 0
        assert result.narration is not None
        assert result.errors == []

    def test_run_round_persists_events(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        loop = RoundLoop(session_store=session_store)
        result = loop.run_round(session_id)
        assert result.success

        # Reload state and check events were persisted
        state = session_store.load_game_state(session_id)
        assert state.round_number == 1
        assert len(state.event_log) > 0

        # Check event store has events
        event_store = session_store.get_event_store()
        events = event_store.load_events(session_id)
        assert len(events) > 0

    def test_run_round_narrates_post_action_projection(self, test_setup, monkeypatch):
        import backend.gateway.rounds as rounds_module

        session_store, session_id, char1_id, _, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        destination = list(state.rooms.values())[1]
        monkeypatch.setattr(
            rounds_module,
            "collect_intents",
            lambda **kwargs: {
                char1_id: ActionDraft(
                    action_type=ActionType.MOVE,
                    actor_id=char1_id,
                    target_id=str(destination.room_id),
                )
            },
        )

        result = RoundLoop(session_store=session_store).run_round(session_id)

        assert result.success
        assert result.narration is not None
        assert (
            result.narration.character_narrations[char1_id].projection["current_room"]
            == destination.name
        )
        storm_ticks = [
            event
            for event in result.narration.events
            if isinstance(event, ClockTickEvent) and event.clock_name == "storm"
        ]
        assert len(storm_ticks) == 1
        assert session_store.get_event_store().load_latest_snapshot(session_id)[1] == 0
        for _ in range(9):
            assert RoundLoop(session_store=session_store).run_round(session_id).success
        assert session_store.get_event_store().load_latest_snapshot(session_id)[1] == 10

    @pytest.mark.asyncio
    async def test_async_round_publishes_narrator_prose_without_scan_metadata(
        self, test_setup, monkeypatch
    ):
        from types import SimpleNamespace

        import backend.gateway.rounds as rounds_module
        from backend.agents.narrator import Narrator
        from backend.gateway.intent_collector import IntentCollector

        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        async def collect_no_intents(self, **kwargs):
            return {}

        monkeypatch.setattr(IntentCollector, "collect_intents_async", collect_no_intents)
        published = []

        async def capture_narration(narration):
            published.append(narration)

        monkeypatch.setattr(rounds_module, "publish_narration_async", capture_narration)

        class _UncleanNarrator:
            trace_ids = []

            async def narrate(self, projection, trace_id):
                self.trace_ids.append(trace_id)
                return SimpleNamespace(prose="Margaret appears in the room.")

        loop = RoundLoop(session_store=session_store)
        loop._narrator = cast(Narrator, _UncleanNarrator())

        result = await loop.run_round_async(session_id, {})

        assert result.success
        assert result.narration is not None
        assert published == [result.narration]
        assert len(_UncleanNarrator.trace_ids) == 2
        assert len(set(_UncleanNarrator.trace_ids)) == 2
        assert set(result.narration.character_narrations) == {char1_id, char2_id}
        for character_narration in result.narration.character_narrations.values():
            assert character_narration.prose_summary == "Margaret appears in the room."

    @pytest.mark.asyncio
    async def test_async_round_delivers_npc_reply_only_to_talking_character(
        self, test_setup, monkeypatch
    ):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from backend.agents.keeper.llm_keeper import LLMKeeper
        from backend.engine.models import ActionDraft
        from backend.engine.models.actions import ActionType
        from backend.gateway.intent_collector import IntentCollector
        from backend.gateway.narration import NPCDialogue

        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)
        npc_character_id = CharacterId("npc-cook-character")
        npc_sheet = CharacterSheet(
            character_id=npc_character_id,
            player_id=None,
            name="Mrs. Halloway",
            archetype="staff",
            location=state.characters[char1_id].location,
            sanity=100,
            stress=0,
            rift={},
            knowledge=KnowledgeSet(),
            inventory=[],
            journal_entries=[],
            custom_data={
                "npc_id": "npc-cook",
                "role": "STAFF",
                "belief_mode": "FOLKLORIC",
                "knowledge_slice": "slice_cook",
                "knowledge_slice_name": "Cook's Knowledge",
                "knowledge_slice_description": "Knows the old hotel stories.",
                "motivation": "Keep the hotel running.",
                "fear": "The cold.",
            },
        )
        state = state.model_copy(update={"npcs": {NPCId("npc-cook"): npc_sheet}})
        session_store.save_game_state(state)

        async def collect_intents(self, **kwargs):
            return {
                char1_id: ActionDraft(
                    action_type=ActionType.TALK,
                    actor_id=char1_id,
                    target_id=npc_character_id,
                    elaboration="What happened in the boiler room?",
                )
            }

        monkeypatch.setattr(IntentCollector, "collect_intents_async", collect_intents)

        class _Voices:
            async def respond(self, projection, player_said, trace_id):
                assert projection.npc_id == NPCId("npc-cook")
                assert player_said == "What happened in the boiler room?"
                return SimpleNamespace(
                    dialogue=SimpleNamespace(
                        npc_id=NPCId("npc-cook"),
                        npc_name="Mrs. Halloway",
                        text="The pipes remember every winter.",
                        belief_mode="folkloric",
                    )
                )

        class _Narrator:
            async def narrate(self, projection, trace_id):
                return SimpleNamespace(prose="The room settles into silence.")

        keeper = LLMKeeper()
        keeper.describe_outcome = AsyncMock(return_value="You speak with the cook.")
        from backend.agents.narrator import Narrator
        from backend.agents.voices import NPCVoices

        loop = RoundLoop(session_store=session_store, keeper=keeper)
        loop._voices = cast(NPCVoices, _Voices())
        loop._narrator = cast(Narrator, _Narrator())
        result = await loop.run_round_async(
            session_id, {char1_id: "Ask the cook about the boiler."}
        )

        assert result.success
        assert result.narration is not None
        assert result.narration.character_narrations[char1_id].npc_dialogues == [
            NPCDialogue(
                npc_id="npc-cook",
                npc_name="Mrs. Halloway",
                text="The pipes remember every winter.",
                belief_mode="folkloric",
            )
        ]
        assert result.narration.character_narrations[char2_id].npc_dialogues == []

        import json

        from backend.gateway.publish import serialize_narration_for_client

        message = json.loads(serialize_narration_for_client(result.narration, char1_id))
        other_message = json.loads(serialize_narration_for_client(result.narration, char2_id))
        assert message["type"] == "narration"
        assert message["npc_dialogues"][0]["text"] == "The pipes remember every winter."
        assert other_message["npc_dialogues"] == []

    def test_run_round_updates_session_metadata(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        loop = RoundLoop(session_store=session_store)
        result = loop.run_round(session_id)
        assert result.success

        # Check session metadata updated
        session_meta = session_store.get_session(session_id)
        assert session_meta.current_round == 1
        assert session_meta.status == "active"

    def test_multiple_rounds_work(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        loop = RoundLoop(session_store=session_store)

        # Run 3 rounds
        for i in range(3):
            result = loop.run_round(session_id)
            assert result.success is True
            assert result.round_number == i + 1

        # Verify final state
        state = session_store.load_game_state(session_id)
        assert state.round_number == 3

    def test_round_result_has_correct_structure(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup

        loop = RoundLoop(session_store=session_store)
        result = loop.run_round(session_id)

        assert isinstance(result.session_id, str)  # SessionId is str alias
        assert isinstance(result.round_number, int)
        assert isinstance(result.events_generated, int)
        assert isinstance(result.success, bool)
        assert isinstance(result.errors, list)
        assert result.narration is not None or not result.success


class TestPublish:
    """Tests for publish (stub)."""

    def test_publish_narration_runs_without_error(self, test_setup):
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        intents = collect_intents(str(session_id), 1, state)
        events = resolve_intents(state, intents)
        narration = narrate_events(events, state, 1)

        # Should not raise
        publish_narration(narration)


class TestSimultaneousActions:
    """Tests for simultaneous action resolution order."""

    def test_move_resolves_before_shout(self, test_setup):
        """Verify movement actions resolve before communication actions."""
        session_store, session_id, char1_id, char2_id, _, _ = test_setup
        state = session_store.load_game_state(session_id)

        # Create one movement and one communication action.
        room2_id = list(state.rooms.values())[1].room_id

        move_intent = ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=char1_id,
            target_id=str(room2_id),
            elaboration="Move to room 2",
        )

        shout_intent = ActionDraft(
            action_type=ActionType.SHOUT,
            actor_id=char2_id,
            target_id=None,
            elaboration="Hello!",
            parameters={"message": "Hello there!"},
        )

        intents = {char1_id: move_intent, char2_id: shout_intent}
        events = resolve_intents(state, intents)

        # Check ordering in action events
        action_events = [e for e in events if e.event_type.value in ("move", "shout")]
        move_idx = next(i for i, e in enumerate(action_events) if e.event_type.value == "move")
        shout_idx = next(i for i, e in enumerate(action_events) if e.event_type.value == "shout")
        assert move_idx < shout_idx


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
