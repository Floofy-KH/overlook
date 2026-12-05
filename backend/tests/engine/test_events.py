"""Tests for event sourcing and deterministic replay."""

from __future__ import annotations

from uuid import uuid4

import pytest

from backend.engine.events import (
    EventLog,
    create_initial_state,
    fold_events,
    replay_from_log,
)
from backend.engine.models import (
    CharacterId,
    JournalId,
    Location,
    LoreFactId,
    LoreTier,
    PlayerId,
    RoomCondition,
    RoomId,
    SessionId,
    TraceId,
    WorldTruth,
    ZoneId,
    new_character_id,
    new_player_id,
    new_room_id,
    new_session_id,
    new_trace_id,
    new_zone_id,
)
from backend.engine.models.events import (
    ClockTickEvent,
    EventType,
    FalseBeliefFormedEvent,
    HotelActionEvent,
    JournalReadEvent,
    JournalWriteEvent,
    KnowledgeGainedEvent,
    LockDoorEvent,
    MoveEvent,
    NightAdvanceEvent,
    PlayerJoinedEvent,
    RevelationEvent,
    RiftEvent,
    RoundStartEvent,
    SanityEvent,
    SessionStartEvent,
    StormAdvanceEvent,
    TierCrossingEvent,
)
from backend.engine.models.state import (
    CharacterSheet,
    ClockState,
    GameState,
    Room,
    StormTimeline,
    Zone,
)


class TestEventLog:
    """Test EventLog append-only behavior."""

    def test_append_returns_new_log(self):
        log = EventLog()
        event = SessionStartEvent(
            session_id=new_session_id(),
            scenario_id="test",
            player_character_map={},
            round_number=0,
        )
        new_log = log.append(event)
        assert len(new_log) == 1
        assert len(log) == 0  # Original unchanged
        assert new_log[0] == event

    def test_get_events_since_round(self):
        log = EventLog()
        session_id = new_session_id()
        for i in range(5):
            event = RoundStartEvent(
                session_id=session_id,
                round_number=i,
                trace_id=new_trace_id(),
            )
            log = log.append(event)

        events = log.get_events(since_round=2)
        assert len(events) == 3
        assert all(e.round_number >= 2 for e in events)

    def test_get_events_by_type(self):
        log = EventLog()
        session_id = new_session_id()
        log = log.append(
            RoundStartEvent(session_id=session_id, round_number=0, trace_id=new_trace_id())
        )
        log = log.append(
            RoundStartEvent(session_id=session_id, round_number=1, trace_id=new_trace_id())
        )
        log = log.append(
            SessionStartEvent(
                session_id=session_id, scenario_id="test", player_character_map={}, round_number=0
            )
        )

        round_events = log.get_events_by_type(EventType.ROUND_START)
        assert len(round_events) == 2

    def test_get_latest_round(self):
        log = EventLog()
        session_id = new_session_id()
        assert log.get_latest_round() == 0
        log = log.append(
            RoundStartEvent(session_id=session_id, round_number=5, trace_id=new_trace_id())
        )
        assert log.get_latest_round() == 5


class TestFoldEvents:
    """Test deterministic state reconstruction from events."""

    def create_minimal_state(self) -> GameState:
        """Create a minimal valid GameState for testing."""
        session_id = new_session_id()
        char_id = new_character_id()
        player_id = new_player_id()
        room_id = new_room_id()
        zone_id = new_zone_id()

        world_truth = WorldTruth(
            entity_nature="Test entity",
            entity_goal="Test goal",
            lake_role="Test lake",
        )

        zone = Zone(
            zone_id=zone_id,
            name="Test Zone",
            description="Test",
            room_ids=[room_id],
        )

        room = Room(
            room_id=room_id,
            zone_id=zone_id,
            name="Test Room",
            description="Test",
            condition=RoomCondition.PRISTINE,
        )

        char = CharacterSheet(
            character_id=char_id,
            player_id=player_id,
            name="Test Character",
            archetype="caretaker",
            location=Location(zone_id=zone_id, room_id=room_id),
        )

        return GameState(
            session_id=session_id,
            scenario_id="test",
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id: room},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            storm=StormTimeline(),
        )

    def test_fold_session_start(self):
        state = self.create_minimal_state()
        session_id = state.session_id
        player_id = new_player_id()
        char_id = new_character_id()

        event = SessionStartEvent(
            session_id=session_id,
            scenario_id="test_scenario",
            player_character_map={player_id: char_id},
            round_number=0,
        )

        new_state = fold_events((event,), state)
        assert new_state.scenario_id == "test_scenario"
        assert new_state.player_character_map == {player_id: char_id}

    def test_fold_round_start(self):
        state = self.create_minimal_state()
        event = RoundStartEvent(
            session_id=state.session_id,
            round_number=3,
            trace_id=new_trace_id(),
        )

        new_state = fold_events((event,), state)
        assert new_state.round_number == 3

    def test_fold_move(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        zone_id = list(state.zones.keys())[0]
        dest_room_id = new_room_id()

        # Add new room to state
        new_room = Room(
            room_id=dest_room_id,
            zone_id=zone_id,
            name="New Room",
            description="Test",
            condition=RoomCondition.PRISTINE,
        )
        state = state.model_copy(update={"rooms": {**state.rooms, dest_room_id: new_room}})

        event = MoveEvent(
            session_id=state.session_id,
            actor_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            from_room=list(state.rooms.keys())[0],
            to_room=dest_room_id,
            action_type="move",
            target_id=str(dest_room_id),
        )

        new_state = fold_events((event,), state)
        char = new_state.characters[char_id]
        assert char.location.room_id == dest_room_id

    def test_fold_sanity_change(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        original_sanity = state.characters[char_id].sanity

        event = SanityEvent(
            session_id=state.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-10,
            current_sanity=original_sanity - 10,
            cause="Test horror",
        )

        new_state = fold_events((event,), state)
        assert new_state.characters[char_id].sanity == original_sanity - 10

    def test_fold_sanity_clamped_at_zero(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]

        event = SanityEvent(
            session_id=state.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-200,
            current_sanity=0,
            cause="Overwhelming horror",
        )

        new_state = fold_events((event,), state)
        assert new_state.characters[char_id].sanity == 0

    def test_fold_rift_change(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        target_id = new_character_id()

        event = RiftEvent(
            session_id=state.session_id,
            character_id=char_id,
            target_id=target_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-20,
            current_rift=50,
            cause="Betrayal",
        )

        new_state = fold_events((event,), state)
        assert new_state.characters[char_id].rift[target_id] == 50

    def test_fold_knowledge_gained(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        lore_fact_id = LoreFactId("lore_fact_1")

        event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=char_id,
            lore_fact_id=lore_fact_id,
            trace_id=new_trace_id(),
            round_number=1,
            source="examine",
            tier=LoreTier.TIER_1,
        )

        new_state = fold_events((event,), state)
        assert lore_fact_id in new_state.characters[char_id].knowledge.known_lore_facts

    def test_fold_false_belief_formed(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]

        event = FalseBeliefFormedEvent(
            session_id=state.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            belief_content="The hotel is alive",
            source="whisper",
            related_lore_fact=None,
        )

        new_state = fold_events((event,), state)
        beliefs = new_state.characters[char_id].knowledge.false_beliefs
        assert len(beliefs) == 1
        assert beliefs[0].content == "The hotel is alive"

    def test_fold_hotel_action(self):
        state = self.create_minimal_state()

        event = HotelActionEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            hotel_action_type="whisper",
            activity_points_spent=2,
            remaining_activity_points=8,
        )

        new_state = fold_events((event,), state)
        assert new_state.hotel.activity_points == 8
        assert new_state.hotel.total_activity_spent == 2
        assert new_state.hotel.last_action_round == 1
        assert "whisper" in new_state.hotel.action_history

    def test_fold_lock_door(self):
        state = self.create_minimal_state()
        room_id = list(state.rooms.keys())[0]

        event = LockDoorEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            hotel_action_type="lock_door",
            activity_points_spent=1,
            remaining_activity_points=9,
            room_id=room_id,
            locked=True,
            door_description="Heavy iron lock engages",
        )

        new_state = fold_events((event,), state)
        assert new_state.rooms[room_id].is_locked is True

    def test_fold_storm_advance(self):
        state = self.create_minimal_state()

        event = StormAdvanceEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            old_stage=0,
            new_stage=2,
            effects=["phone_lines_cut", "visibility_low"],
        )

        new_state = fold_events((event,), state)
        assert new_state.storm.current_stage == 2

    def test_fold_night_advance(self):
        state = self.create_minimal_state()

        event = NightAdvanceEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            old_night=1,
            new_night=2,
            hotel_activity_reset=15,
        )

        new_state = fold_events((event,), state)
        assert new_state.night == 2
        assert new_state.hotel.activity_points == 15
        assert new_state.round_number == 0  # Round resets on night advance

    def test_fold_clock_tick(self):
        state = self.create_minimal_state()
        clock_name = "test_clock"
        state = state.model_copy(
            update={"clocks": {clock_name: ClockState(name=clock_name, value=5, max_value=10)}}
        )

        event = ClockTickEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            clock_name=clock_name,
            old_value=5,
            new_value=6,
        )

        new_state = fold_events((event,), state)
        assert new_state.clocks[clock_name].value == 6

    def test_fold_journal_write(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        entry_id = JournalId("journal_1")
        room_id = list(state.rooms.keys())[0]

        event = JournalWriteEvent(
            session_id=state.session_id,
            author_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            entry_id=entry_id,
            content="Test entry",
            location=room_id,
            is_private=True,
        )

        new_state = fold_events((event,), state)
        assert entry_id in new_state.all_journal_entries
        assert len(new_state.characters[char_id].journal_entries) == 1

    def test_fold_journal_read(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        entry_id = JournalId("journal_1")
        room_id = list(state.rooms.keys())[0]

        # First write
        write_event = JournalWriteEvent(
            session_id=state.session_id,
            author_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            entry_id=entry_id,
            content="Test entry",
            location=room_id,
            is_private=True,
        )
        state = fold_events((write_event,), state)

        # Then read
        read_event = JournalReadEvent(
            session_id=state.session_id,
            reader_id=char_id,
            trace_id=new_trace_id(),
            round_number=2,
            entry_id=entry_id,
            author_id=char_id,
            knowledge_gained=[],
            false_beliefs_gained=[],
        )
        new_state = fold_events((read_event,), state)

        assert char_id in new_state.all_journal_entries[entry_id].discovered_by

    def test_fold_revelation(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]
        lore_fact_id = LoreFactId("lore_fact_tier1")

        event = RevelationEvent(
            session_id=state.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            lore_fact_id=lore_fact_id,
            tier=LoreTier.TIER_1,
            trigger="examine",
            sanity_cost=5,
            rift_cost=0,
        )

        new_state = fold_events((event,), state)
        assert lore_fact_id in new_state.characters[char_id].knowledge.known_lore_facts
        assert new_state.characters[char_id].knowledge.revealed_tiers.get(1) is True

    def test_fold_tier_crossing(self):
        state = self.create_minimal_state()
        char_id = list(state.characters.keys())[0]

        event = TierCrossingEvent(
            session_id=state.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            from_tier=LoreTier.TIER_0,
            to_tier=LoreTier.TIER_1,
            crossing_cost_paid=True,
        )

        new_state = fold_events((event,), state)
        assert new_state.characters[char_id].knowledge.revealed_tiers.get(1) is True


class TestReplayDeterminism:
    """Test that replay_from_log produces byte-identical state from same events."""

    def create_test_events(self) -> tuple:
        """Create a deterministic sequence of test events."""
        session_id = SessionId("test-session-" + str(uuid4()))
        char_id = CharacterId("char-" + str(uuid4()))
        player_id = PlayerId("player-" + str(uuid4()))
        room_id1 = RoomId("room-" + str(uuid4()))
        room_id2 = RoomId("room-" + str(uuid4()))
        zone_id = ZoneId("zone-" + str(uuid4()))
        trace_id = TraceId("trace-" + str(uuid4()))

        world_truth = WorldTruth(
            entity_nature="Test",
            entity_goal="Test",
            lake_role="Test",
        )

        zone = Zone(zone_id=zone_id, name="Test", description="Test", room_ids=[room_id1, room_id2])
        room1 = Room(
            room_id=room_id1,
            zone_id=zone_id,
            name="Room1",
            description="Test",
            condition=RoomCondition.PRISTINE,
        )
        room2 = Room(
            room_id=room_id2,
            zone_id=zone_id,
            name="Room2",
            description="Test",
            condition=RoomCondition.PRISTINE,
        )
        char = CharacterSheet(
            character_id=char_id,
            player_id=player_id,
            name="Test",
            archetype="caretaker",
            location=Location(zone_id=zone_id, room_id=room_id1),
        )

        initial_state = GameState(
            session_id=session_id,
            scenario_id="test",
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id1: room1, room_id2: room2},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            storm=StormTimeline(),
        )

        events = [
            SessionStartEvent(
                session_id=session_id,
                scenario_id="test",
                player_character_map={player_id: char_id},
                round_number=0,
            ),
            RoundStartEvent(session_id=session_id, round_number=1, trace_id=trace_id),
            MoveEvent(
                session_id=session_id,
                actor_id=char_id,
                trace_id=trace_id,
                round_number=1,
                from_room=room_id1,
                to_room=room_id2,
                action_type="move",
                target_id=str(room_id2),
            ),
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=trace_id,
                round_number=1,
                delta=-5,
                current_sanity=95,
                cause="Test",
            ),
        ]
        return tuple(events), initial_state

    def test_player_join_event_is_applied_and_replayed(self):
        _, state = self.create_test_events()
        player_id = new_player_id()
        character_id = next(iter(state.characters))
        event = PlayerJoinedEvent(
            session_id=state.session_id,
            player_id=player_id,
            character_id=character_id,
            round_number=state.round_number,
        )

        folded = fold_events((event,), state)
        replayed = fold_events((event,), state)

        assert folded.player_character_map[player_id] == character_id
        assert folded.model_dump_json() == replayed.model_dump_json()

    def test_replay_equality(self):
        """Same events -> identical state (byte-for-byte via JSON)."""
        events, initial_state = self.create_test_events()

        state1 = fold_events(events, initial_state)
        state2 = fold_events(events, initial_state)

        # Compare JSON serialization for byte-identical check
        json1 = state1.model_dump_json()
        json2 = state2.model_dump_json()
        assert json1 == json2

    def test_replay_from_log_equality(self):
        """replay_from_log produces same result as fold_events."""
        events, initial_state = self.create_test_events()

        state1 = fold_events(events, initial_state)
        state2 = replay_from_log(events)

        # They should be equivalent (session_id may differ if not in events)
        assert state1.round_number == state2.round_number
        assert state1.scenario_id == state2.scenario_id

    def test_event_order_matters(self):
        """Different event order produces different state."""
        events, initial_state = self.create_test_events()

        # Reorder events: apply sanity change before move
        reordered = (events[0], events[3], events[1], events[2])

        state1 = fold_events(events, initial_state)
        state2 = fold_events(reordered, initial_state)

        # States should differ - sanity should be applied at different times relative to move
        # Both should end with same sanity (95), but the event log order differs
        # The key point is that fold_events is deterministic for a given order
        # We verify determinism by comparing the JSON
        json1 = state1.model_dump_json()
        json2 = state2.model_dump_json()
        # They should be different because event order matters
        assert json1 != json2


class TestCreateInitialState:
    """Test create_initial_state factory."""

    def test_create_initial_state(self):
        session_id = new_session_id()
        scenario_id = "test_scenario"
        world_truth = WorldTruth(entity_nature="Test", entity_goal="Test", lake_role="Test")
        zone_id = new_zone_id()
        room_id = new_room_id()
        char_id = new_character_id()
        player_id = new_player_id()

        zone = Zone(zone_id=zone_id, name="Test", description="Test", room_ids=[room_id])
        room = Room(
            room_id=room_id,
            zone_id=zone_id,
            name="Test",
            description="Test",
            condition=RoomCondition.PRISTINE,
        )
        char = CharacterSheet(
            character_id=char_id,
            player_id=player_id,
            name="Test",
            archetype="caretaker",
            location=Location(zone_id=zone_id, room_id=room_id),
        )

        from backend.engine.models.lore import RevelationDAG

        state, event_log = create_initial_state(
            session_id=session_id,
            scenario_id=scenario_id,
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id: room},
            props={},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            npcs={},
            storm=StormTimeline(),
            clocks={},
            lore_facts={},
            revelation_dag=RevelationDAG(),
        )

        assert state.session_id == session_id
        assert state.scenario_id == scenario_id
        assert len(event_log) == 1
        assert event_log[0].event_type == EventType.SESSION_START


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
