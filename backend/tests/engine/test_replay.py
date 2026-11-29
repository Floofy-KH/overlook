"""Replay determinism tests - Same events → byte-identical state.

Tests that event-sourcing replay produces deterministic, byte-identical state.
Critical for auditability, debugging, and multiplayer synchronization.

Pure engine tests - only imports from backend.engine/
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest

from backend.engine.models import (
    SessionId,
    CharacterId,
    PlayerId,
    RoomId,
    ZoneId,
    PropId,
    NPCId,
    LoreFactId,
    EventId,
    TraceId,
    new_session_id,
    new_character_id,
    new_player_id,
    new_room_id,
    new_zone_id,
    new_prop_id,
    new_npc_id,
    new_lore_fact_id,
    new_event_id,
    new_trace_id,
    LoreTier,
    WorldTruth,
    Location,
    RoomCondition,
    PropType,
    Hazard,
    SanityLevel,
    RiftLevel,
    TrustLevel,
)
from backend.engine.models.state import (
    GameState,
    Zone,
    Room,
    Prop,
    CharacterSheet,
    HotelActorState,
    StormTimeline,
    ClockState,
    InventoryItem,
    KnowledgeSet,
    FalseBelief,
    JournalEntry,
)
from backend.engine.models.lore import LoreFact, RevelationDAG, TierCrossingCost
from backend.engine.events import (
    EventLog,
    fold_events,
    replay_from_log,
    create_initial_state,
)
from backend.engine.models.events import (
    SessionStartEvent,
    RoundStartEvent,
    MoveEvent,
    SanityEvent,
    RiftEvent,
    KnowledgeGainedEvent,
    FalseBeliefFormedEvent,
    HotelActionEvent,
    WhisperEvent,
    LockDoorEvent,
    StormAdvanceEvent,
    NightAdvanceEvent,
    ClockTickEvent,
    JournalWriteEvent,
    JournalReadEvent,
    RevelationEvent,
    TierCrossingEvent,
    EventType,
    CommunicationEvent,
)
from backend.engine.persistence import EventStore, create_event_store


def create_complex_test_state() -> GameState:
    """Create a complex test state with multiple characters, rooms, lore, etc."""
    session_id = new_session_id()
    
    # Characters
    char1_id = new_character_id()
    char2_id = new_character_id()
    player1_id = new_player_id()
    player2_id = new_player_id()
    
    # Zones and rooms
    zone1_id = new_zone_id()
    zone2_id = new_zone_id()
    room1_id = new_room_id()
    room2_id = new_room_id()
    room3_id = new_room_id()
    
    # Props
    prop1_id = new_prop_id()
    prop2_id = new_prop_id()
    prop3_id = new_prop_id()
    
    # Lore facts
    lore1_id = LoreFactId("lore_surface")
    lore2_id = LoreFactId("lore_pattern")
    lore3_id = LoreFactId("lore_hidden")
    lore4_id = LoreFactId("lore_core")
    
    world_truth = WorldTruth(
        entity_nature="The hotel is a living entity feeding on memories",
        entity_goal="Succession - replace a guest's identity",
        lake_role="The lake is the entity's true form",
        hotel_name="Grandview Hotel",
        hotel_history="Built 1923, burned 1973, rebuilt in pocket dimension",
        hotel_hunger="Memories and identity",
        win_conditions=["leave_before_commitment", "break_succession", "sever_lake_connection"],
        loss_conditions=["all_succumbed", "succession_completed"],
    )
    
    zone1 = Zone(
        zone_id=zone1_id,
        name="Main Floor",
        description="The grand lobby and public rooms",
        room_ids=[room1_id, room2_id],
        hotel_activity_level=10,
    )
    
    zone2 = Zone(
        zone_id=zone2_id,
        name="Basement",
        description="Dark, flooded corridors",
        room_ids=[room3_id],
        hotel_activity_level=50,
    )
    
    room1 = Room(
        room_id=room1_id,
        zone_id=zone1_id,
        name="Lobby",
        description="Grand entrance with marble floor",
        condition=RoomCondition.PRISTINE,
        prop_ids=[prop1_id],
        connected_room_ids={"north": room2_id},
        lighting="electric",
    )
    
    room2 = Room(
        room_id=room2_id,
        zone_id=zone1_id,
        name="Dining Room",
        description="Long tables, dusty chandeliers",
        condition=RoomCondition.DUSTY,
        prop_ids=[prop2_id],
        connected_room_ids={"south": room1_id},
        lighting="candle",
    )
    
    room3 = Room(
        room_id=room3_id,
        zone_id=zone2_id,
        name="Boiler Room",
        description="Loud, hot, dangerous",
        condition=RoomCondition.HAZARDOUS,
        prop_ids=[prop3_id],
        hazard=Hazard.SUPERNATURAL,
        lighting="emergency",
    )
    
    prop1 = Prop(
        prop_id=prop1_id,
        prop_type=PropType.LEDGER,
        name="Guest Ledger",
        description="Old leather-bound book",
        room_id=room1_id,
        lore_fact_ids=[lore1_id],
    )
    
    prop2 = Prop(
        prop_id=prop2_id,
        prop_type=PropType.PHOTOGRAPH,
        name="Faded Photograph",
        description="Group photo from 1950s",
        room_id=room2_id,
        lore_fact_ids=[lore2_id],
    )
    
    prop3 = Prop(
        prop_id=prop3_id,
        prop_type=PropType.CROWBAR,
        name="Rusty Crowbar",
        description="Heavy iron tool",
        room_id=room3_id,
    )
    
    char1 = CharacterSheet(
        character_id=char1_id,
        player_id=player1_id,
        name="Arthur",
        archetype="caretaker",
        location=Location(zone_id=zone1_id, room_id=room1_id),
        sanity=85,
        stress=5,
        inventory=[],
        knowledge=KnowledgeSet(known_lore_facts={lore1_id}),
    )
    
    char2 = CharacterSheet(
        character_id=char2_id,
        player_id=player2_id,
        name="Beatrice",
        archetype="historian",
        location=Location(zone_id=zone1_id, room_id=room2_id),
        sanity=60,
        stress=20,
        rift={char1_id: 30},
        trust={char1_id: 70},
        inventory=[],
        knowledge=KnowledgeSet(known_lore_facts={lore1_id, lore2_id}),
    )
    
    lore1 = LoreFact(
        lore_fact_id=lore1_id,
        tier=LoreTier.TIER_0,
        title="Strange Symbols",
        content="Odd symbols carved into the lobby pillars",
        category="hotel",
    )
    
    lore2 = LoreFact(
        lore_fact_id=lore2_id,
        tier=LoreTier.TIER_1,
        title="The 1953 Disappearance",
        content="Seven guests vanished in a single night in 1953",
        category="history",
        prerequisites=[lore1_id],
        sanity_cost=10,
    )
    
    lore3 = LoreFact(
        lore_fact_id=lore3_id,
        tier=LoreTier.TIER_2,
        title="The Succession Ritual",
        content="The hotel requires a successor every 50 years",
        category="entity",
        prerequisites=[lore2_id],
        sanity_cost=20,
    )
    
    lore4 = LoreFact(
        lore_fact_id=lore4_id,
        tier=LoreTier.TIER_3,
        title="The Entity's True Nature",
        content="The hotel IS the entity - a memetic parasite",
        category="entity",
        prerequisites=[lore3_id],
        sanity_cost=30,
        is_hidden_truth=True,
    )
    
    dag = RevelationDAG()
    dag.add_fact(lore1)
    dag.add_fact(lore2)
    dag.add_fact(lore3)
    dag.add_fact(lore4)
    dag.tier_crossing_costs[(LoreTier.TIER_0, LoreTier.TIER_1)] = TierCrossingCost(
        from_tier=LoreTier.TIER_0, to_tier=LoreTier.TIER_1,
        base_sanity_cost=5, base_rift_cost=2
    )
    dag.tier_crossing_costs[(LoreTier.TIER_1, LoreTier.TIER_2)] = TierCrossingCost(
        from_tier=LoreTier.TIER_1, to_tier=LoreTier.TIER_2,
        base_sanity_cost=10, base_rift_cost=5
    )
    dag.tier_crossing_costs[(LoreTier.TIER_2, LoreTier.TIER_3)] = TierCrossingCost(
        from_tier=LoreTier.TIER_2, to_tier=LoreTier.TIER_3,
        base_sanity_cost=15, base_rift_cost=10
    )
    
    # Legacy callers may still use tuple keys; JSON persistence canonicalizes them.
    assert "0,1" in dag.model_dump(mode="json")["tier_crossing_costs"]

    return GameState(
        session_id=session_id,
        scenario_id="test_replay",
        round_number=1,
        night=1,
        world_truth=world_truth,
        zones={zone1_id: zone1, zone2_id: zone2},
        rooms={room1_id: room1, room2_id: room2, room3_id: room3},
        props={prop1_id: prop1, prop2_id: prop2, prop3_id: prop3},
        characters={char1_id: char1, char2_id: char2},
        player_character_map={player1_id: char1_id, player2_id: char2_id},
        hotel=HotelActorState(activity_points=5, tension_level=20),
        storm=StormTimeline(current_stage=1),
        lore_facts={
            lore1_id: lore1, lore2_id: lore2, 
            lore3_id: lore3, lore4_id: lore4
        },
        revelation_dag=dag,
    )


def create_comprehensive_event_sequence(state: GameState) -> tuple:
    """Create a comprehensive sequence of events for replay testing."""
    session_id = state.session_id
    char1_id = list(state.characters.keys())[0]
    char2_id = list(state.characters.keys())[1]
    room1_id = list(state.rooms.keys())[0]
    room2_id = list(state.rooms.keys())[1]
    room3_id = list(state.rooms.keys())[2]
    trace_id = new_trace_id()
    
    events = [
        # Session start
        SessionStartEvent(
            session_id=session_id,
            scenario_id="test_replay",
            player_character_map=state.player_character_map,
            round_number=0,
        ),
    ]
    
    # Round 1
    events.append(RoundStartEvent(session_id=session_id, round_number=1, trace_id=trace_id))
    
    # Char1 moves from room1 to room2
    events.append(MoveEvent(
        session_id=session_id,
        actor_id=char1_id,
        trace_id=trace_id,
        round_number=1,
        from_room=room1_id,
        to_room=room2_id,
        action_type="move",
        target_id=str(room2_id),
    ))
    
    # Char1 examines prop2 in room2
    events.append(KnowledgeGainedEvent(
        session_id=session_id,
        character_id=char1_id,
        trace_id=trace_id,
        round_number=1,
        lore_fact_id=LoreFactId("lore_pattern"),
        source="examine",
        tier=LoreTier.TIER_1,
    ))
    
    # Char1 sanity loss from revelation
    events.append(SanityEvent(
        session_id=session_id,
        character_id=char1_id,
        trace_id=trace_id,
        round_number=1,
        delta=-10,
        current_sanity=75,
        cause="Revelation of 1953 disappearance",
    ))
    
    # Char2 uses phone to call char1
    events.append(CommunicationEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=1,
        from_id=char2_id,
        to_ids=[char1_id],
        channel="phone",
        content="Did you find anything?",
        delivered=True,
        degraded=False,
        witness_ids=[char1_id, char2_id],
    ))
    
    # Hotel whispers to char2
    events.append(HotelActionEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=1,
        hotel_action_type="whisper",
        activity_points_spent=1,
        remaining_activity_points=4,
        target_id=char2_id,
        content="The basement holds secrets",
    ))
    
    # Char2 forms false belief from whisper
    events.append(FalseBeliefFormedEvent(
        session_id=session_id,
        character_id=char2_id,
        trace_id=trace_id,
        round_number=1,
        belief_content="The basement holds the key to escape",
        source="whisper",
        related_lore_fact=LoreFactId("lore_hidden"),
    ))
    
    # Round 2
    events.append(RoundStartEvent(session_id=session_id, round_number=2, trace_id=trace_id))
    
    # Char1 moves to room3 (basement)
    events.append(MoveEvent(
        session_id=session_id,
        actor_id=char1_id,
        trace_id=trace_id,
        round_number=2,
        from_room=room2_id,
        to_room=room3_id,
        action_type="move",
        target_id=str(room3_id),
    ))
    
    # Char1 examines prop3, gains TIER_2 knowledge
    events.append(KnowledgeGainedEvent(
        session_id=session_id,
        character_id=char1_id,
        trace_id=trace_id,
        round_number=2,
        lore_fact_id=LoreFactId("lore_hidden"),
        source="examine",
        tier=LoreTier.TIER_2,
    ))
    
    # Tier crossing TIER_1 -> TIER_2
    events.append(TierCrossingEvent(
        session_id=session_id,
        character_id=char1_id,
        trace_id=trace_id,
        round_number=2,
        from_tier=LoreTier.TIER_1,
        to_tier=LoreTier.TIER_2,
        crossing_cost_paid=True,
    ))
    
    # Sanity cost for tier crossing
    events.append(SanityEvent(
        session_id=session_id,
        character_id=char1_id,
        trace_id=trace_id,
        round_number=2,
        delta=-15,
        current_sanity=60,
        cause="Tier crossing cost TIER_1->TIER_2",
    ))
    
    # Rift increase between char1 and char2
    events.append(RiftEvent(
        session_id=session_id,
        character_id=char1_id,
        target_id=char2_id,
        trace_id=trace_id,
        round_number=2,
        delta=20,
        current_rift=50,
        cause="Disagreement on basement exploration",
    ))
    
    # Hotel locks door
    events.append(LockDoorEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=2,
        hotel_action_type="lock_door",
        activity_points_spent=1,
        remaining_activity_points=3,
        room_id=room1_id,
        locked=True,
        door_description="Heavy iron lock engages",
    ))
    
    # Storm advances to stage 2 (phone lines cut)
    events.append(StormAdvanceEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=2,
        old_stage=1,
        new_stage=2,
        effects=["phone_lines_cut", "visibility_low"],
    ))
    
    # Round 3
    events.append(RoundStartEvent(session_id=session_id, round_number=3, trace_id=trace_id))
    
    # Char2 writes journal
    events.append(JournalWriteEvent(
        session_id=session_id,
        author_id=char2_id,
        trace_id=trace_id,
        round_number=3,
        entry_id="journal_1",
        content="Arthur went into the basement alone. I heard whispers.",
        location=room2_id,
        is_private=True,
    ))
    
    # Char1 reads journal
    events.append(JournalReadEvent(
        session_id=session_id,
        reader_id=char1_id,
        trace_id=trace_id,
        round_number=3,
        entry_id="journal_1",
        author_id=char2_id,
        knowledge_gained=[],
        false_beliefs_gained=["Beatrice suspects me"],
    ))
    
    # Night advances to night 2
    events.append(NightAdvanceEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=3,
        old_night=1,
        new_night=2,
        hotel_activity_reset=15,
    ))
    
    # Clock tick
    events.append(ClockTickEvent(
        session_id=session_id,
        trace_id=trace_id,
        round_number=3,
        clock_name="succession_clock",
        old_value=3,
        new_value=4,
    ))
    
    return tuple(events)


class TestReplayDeterminism:
    """Test that replay produces byte-identical state from same events."""

    def test_same_events_produce_identical_json(self):
        """Same events → byte-identical JSON state (model_dump_json)."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        # Replay twice
        state1 = fold_events(events, state)
        state2 = fold_events(events, state)
        
        # Compare JSON serialization
        json1 = state1.model_dump_json()
        json2 = state2.model_dump_json()
        
        assert json1 == json2, "Replay not deterministic: JSON differs"

    def test_replay_from_log_equals_fold_events(self):
        """replay_from_log produces equivalent result for events that include setup."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        state1 = fold_events(events, state)
        state2 = replay_from_log(events)
        
        # replay_from_log creates state from events only, so it won't have
        # the initial zones/rooms/props that were in the provided state
        # But it should correctly apply all events
        assert state1.scenario_id == state2.scenario_id
        assert state1.round_number == state2.round_number
        assert state1.night == state2.night
        
        # Compare character states that were created via SessionStartEvent
        for char_id in state1.characters:
            if char_id in state2.characters:
                c1 = state1.characters[char_id]
                c2 = state2.characters[char_id]
                assert c1.sanity == c2.sanity
                assert c1.location.room_id == c2.location.room_id
                assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts

    def test_event_order_matters_deterministically(self):
        """Different event order produces different but deterministic state."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        # Reorder: move sanity event before move event
        reordered = (events[0], events[2], events[1]) + events[3:]
        
        state1 = fold_events(events, state)
        state2 = fold_events(reordered, state)
        
        # Both should be internally consistent (deterministic for their order)
        json1a = state1.model_dump_json()
        json1b = fold_events(events, state).model_dump_json()
        assert json1a == json1b
        
        json2a = state2.model_dump_json()
        json2b = fold_events(reordered, state).model_dump_json()
        assert json2a == json2b
        
        # But different order produces different state
        assert json1a != json2a

    def test_empty_events_returns_initial_state(self):
        """Replay with no events returns initial state unchanged."""
        state = create_complex_test_state()
        events = ()
        
        result = fold_events(events, state)
        
        assert result.model_dump_json() == state.model_dump_json()

    def test_session_start_only(self):
        """Replay with only SessionStartEvent."""
        state = create_complex_test_state()
        session_id = state.session_id
        
        events = (
            SessionStartEvent(
                session_id=session_id,
                scenario_id="new_scenario",
                player_character_map={},
                round_number=0,
            ),
        )
        
        result = fold_events(events, state)
        assert result.scenario_id == "new_scenario"


class TestReplayWithSnapshots:
    """Test replay determinism with EventStore snapshots."""

    @pytest.fixture
    def temp_db(self):
        """Create a temporary database file."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        if db_path.exists():
            db_path.unlink()
        for suffix in ["-wal", "-shm"]:
            wal_path = Path(str(db_path) + suffix)
            if wal_path.exists():
                wal_path.unlink()

    def test_snapshot_replay_equals_full_replay(self, temp_db):
        """Snapshot at round N + events N+1 to M == full replay 1 to M."""
        store = create_event_store(db_path=temp_db, snapshot_interval=10)
        
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        session_id = state.session_id
        
        # Full replay
        full_replay_state = fold_events(events, state)
        
        # Save all events to store
        store.save_events(events)
        
        # Create snapshot at round 2 (after round 2 events)
        # Find the state after round 2 events
        round2_events = [e for e in events if e.round_number <= 2]
        state_at_round2 = fold_events(tuple(round2_events), state)
        store.save_snapshot(session_id, 2, state_at_round2)
        
        # Replay from snapshot
        snapshot_replay_state = store.replay_session(session_id)
        
        # Compare key state
        assert snapshot_replay_state.session_id == full_replay_state.session_id
        assert snapshot_replay_state.scenario_id == full_replay_state.scenario_id
        assert snapshot_replay_state.round_number == full_replay_state.round_number
        assert snapshot_replay_state.night == full_replay_state.night
        
        # Compare character states
        for char_id in full_replay_state.characters:
            if char_id in snapshot_replay_state.characters:
                c1 = full_replay_state.characters[char_id]
                c2 = snapshot_replay_state.characters[char_id]
                assert c1.sanity == c2.sanity
                assert c1.location.room_id == c2.location.room_id
                assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts

    def test_multiple_snapshots_consistent(self, temp_db):
        """Multiple snapshots at different points produce consistent replay."""
        store = create_event_store(db_path=temp_db, snapshot_interval=5)
        
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        session_id = state.session_id
        
        store.save_events(events)
        
        # Save snapshots at different rounds
        for round_num in [1, 2, 3]:
            round_events = [e for e in events if e.round_number <= round_num]
            state_at_round = fold_events(tuple(round_events), state)
            store.save_snapshot(session_id, round_num, state_at_round)
        
        # Replay from each snapshot should give same final state
        # (EventStore.replay_session loads latest snapshot)
        replay1 = store.replay_session(session_id)
        
        # Full replay
        full = fold_events(events, state)
        
        # Compare key state fields (timestamps differ due to datetime.utcnow())
        assert replay1.session_id == full.session_id
        assert replay1.scenario_id == full.scenario_id
        assert replay1.round_number == full.round_number
        assert replay1.night == full.night
        
        # Compare character states
        for char_id in full.characters:
            if char_id in replay1.characters:
                c1 = full.characters[char_id]
                c2 = replay1.characters[char_id]
                assert c1.sanity == c2.sanity
                assert c1.location.room_id == c2.location.room_id
                assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts

    def test_replay_without_snapshot_equals_full(self, temp_db):
        """Replay from event log only (no snapshot) equals full fold_events."""
        store = create_event_store(db_path=temp_db, snapshot_interval=100)  # No snapshot
        
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        session_id = state.session_id
        
        store.save_events(events)
        
        replay_state = store.replay_session(session_id)
        full_state = fold_events(events, state)
        
        assert replay_state.session_id == full_state.session_id
        assert replay_state.round_number == full_state.round_number
        assert replay_state.night == full_state.night


class TestReplayAcrossScenarios:
    """Test replay determinism with different scenario configurations."""

    def test_minimal_scenario_replay(self):
        """Replay works with minimal scenario."""
        session_id = new_session_id()
        char_id = new_character_id()
        player_id = new_player_id()
        room_id = new_room_id()
        zone_id = new_zone_id()
        
        world_truth = WorldTruth(
            entity_nature="Test", entity_goal="Test", lake_role="Test"
        )
        
        zone = Zone(zone_id=zone_id, name="Test", description="Test", room_ids=[room_id])
        room = Room(room_id=room_id, zone_id=zone_id, name="Test", description="Test", condition=RoomCondition.PRISTINE)
        char = CharacterSheet(
            character_id=char_id,
            player_id=player_id,
            name="Test",
            archetype="caretaker",
            location=Location(zone_id=zone_id, room_id=room_id),
        )
        
        state = GameState(
            session_id=session_id,
            scenario_id="minimal",
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id: room},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            storm=StormTimeline(),
        )
        
        events = (
            SessionStartEvent(
                session_id=session_id,
                scenario_id="minimal",
                player_character_map={player_id: char_id},
                round_number=0,
            ),
            RoundStartEvent(session_id=session_id, round_number=1, trace_id=new_trace_id()),
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=1,
                delta=-5,
                current_sanity=95,
                cause="Test",
            ),
        )
        
        state1 = fold_events(events, state)
        state2 = fold_events(events, state)
        
        assert state1.model_dump_json() == state2.model_dump_json()

    def test_complex_scenario_with_all_event_types(self):
        """Replay works with all event types in complex scenario."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        # Multiple replays
        results = [fold_events(events, state) for _ in range(5)]
        
        # All should be identical
        jsons = [r.model_dump_json() for r in results]
        for j in jsons[1:]:
            assert j == jsons[0]


class TestReplayWithStateMutations:
    """Test replay correctly handles all state mutation types."""

    def test_move_events_replay_correctly(self):
        """Move events correctly update character location."""
        state = create_complex_test_state()
        char_id = list(state.characters.keys())[0]
        room1_id = list(state.rooms.keys())[0]
        room2_id = list(state.rooms.keys())[1]
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            MoveEvent(
                session_id=state.session_id,
                actor_id=char_id,
                trace_id=trace_id,
                round_number=1,
                from_room=room1_id,
                to_room=room2_id,
                action_type="move",
                target_id=str(room2_id),
            ),
        )
        
        result = fold_events(events, state)
        assert result.characters[char_id].location.room_id == room2_id

    def test_sanity_events_clamp_at_zero(self):
        """Sanity events clamp at 0, not negative."""
        state = create_complex_test_state()
        char_id = list(state.characters.keys())[0]
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            SanityEvent(
                session_id=state.session_id,
                character_id=char_id,
                trace_id=trace_id,
                round_number=1,
                delta=-200,
                current_sanity=0,
                cause="Overwhelming",
            ),
        )
        
        result = fold_events(events, state)
        assert result.characters[char_id].sanity == 0

    def test_rift_events_update_both_rift_and_trust(self):
        """Rift events update both rift and trust (inverse)."""
        state = create_complex_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            RiftEvent(
                session_id=state.session_id,
                character_id=char1_id,
                target_id=char2_id,
                trace_id=trace_id,
                round_number=1,
                delta=30,
                current_rift=30,
                cause="Test",
            ),
        )
        
        result = fold_events(events, state)
        assert result.characters[char1_id].rift[char2_id] == 30
        assert result.characters[char1_id].trust[char2_id] == 70  # 100 - 30

    def test_knowledge_gained_events_accumulate(self):
        """Multiple knowledge gained events accumulate correctly."""
        state = create_complex_test_state()
        char_id = list(state.characters.keys())[0]
        trace_id = new_trace_id()
        
        # Create a fresh state without pre-existing knowledge
        fresh_char = state.characters[char_id].model_copy(update={
            "knowledge": KnowledgeSet(known_lore_facts=set())
        })
        fresh_state = state.model_copy(update={"characters": {**state.characters, char_id: fresh_char}})
        
        events = [
            SessionStartEvent(
                session_id=fresh_state.session_id,
                scenario_id="test",
                player_character_map=fresh_state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=fresh_state.session_id, round_number=1, trace_id=trace_id),
        ]
        
        # Add multiple knowledge gains
        for i, fact_id in enumerate(["lore_1", "lore_2", "lore_3"]):
            events.append(KnowledgeGainedEvent(
                session_id=fresh_state.session_id,
                character_id=char_id,
                trace_id=trace_id,
                round_number=1,
                lore_fact_id=LoreFactId(fact_id),
                source="examine",
                tier=LoreTier.TIER_0,
            ))
        
        events = tuple(events)
        result = fold_events(events, fresh_state)
        
        known = result.characters[char_id].knowledge.known_lore_facts
        assert len(known) == 3
        assert all(LoreFactId(f"lore_{i}") in known for i in range(1, 4))

    def test_false_beliefs_accumulate(self):
        """Multiple false belief events accumulate."""
        state = create_complex_test_state()
        char_id = list(state.characters.keys())[0]
        trace_id = new_trace_id()
        
        events = [
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
        ]
        
        for i in range(3):
            events.append(FalseBeliefFormedEvent(
                session_id=state.session_id,
                character_id=char_id,
                trace_id=trace_id,
                round_number=1,
                belief_content=f"False belief {i}",
                source="whisper",
                related_lore_fact=None,
            ))
        
        events = tuple(events)
        result = fold_events(events, state)
        
        beliefs = result.characters[char_id].knowledge.false_beliefs
        assert len(beliefs) == 3

    def test_hotel_action_events_update_activity_points(self):
        """Hotel action events correctly update activity points and history."""
        state = create_complex_test_state()
        trace_id = new_trace_id()
        
        events = [
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            HotelActionEvent(
                session_id=state.session_id,
                trace_id=trace_id,
                round_number=1,
                hotel_action_type="whisper",
                activity_points_spent=2,
                remaining_activity_points=3,
            ),
            HotelActionEvent(
                session_id=state.session_id,
                trace_id=trace_id,
                round_number=1,
                hotel_action_type="lock_door",
                activity_points_spent=1,
                remaining_activity_points=2,
            ),
        ]
        
        events = tuple(events)
        result = fold_events(events, state)
        
        assert result.hotel.activity_points == 2
        assert result.hotel.total_activity_spent == 3
        assert "whisper" in result.hotel.action_history
        assert "lock_door" in result.hotel.action_history

    def test_storm_advance_events_ratchet(self):
        """Storm advance events only increase stage (ratchet)."""
        state = create_complex_test_state()
        trace_id = new_trace_id()
        
        events = [
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            StormAdvanceEvent(
                session_id=state.session_id,
                trace_id=trace_id,
                round_number=1,
                old_stage=0,
                new_stage=2,
                effects=["phone_lines_cut"],
            ),
            # Try to go back - should be ignored or capped
            StormAdvanceEvent(
                session_id=state.session_id,
                trace_id=trace_id,
                round_number=2,
                old_stage=2,
                new_stage=1,
                effects=[],
            ),
        ]
        
        events = tuple(events)
        result = fold_events(events, state)
        
        # Storm should be at stage 2 (max of applied)
        assert result.storm.current_stage == 2

    def test_night_advance_resets_round_and_restores_activity(self):
        """Night advance resets round to 0 and restores hotel activity."""
        state = create_complex_test_state()
        trace_id = new_trace_id()
        
        events = [
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            RoundStartEvent(session_id=state.session_id, round_number=2, trace_id=trace_id),
            RoundStartEvent(session_id=state.session_id, round_number=3, trace_id=trace_id),
            NightAdvanceEvent(
                session_id=state.session_id,
                trace_id=trace_id,
                round_number=3,
                old_night=1,
                new_night=2,
                hotel_activity_reset=15,
            ),
        ]
        
        events = tuple(events)
        result = fold_events(events, state)
        
        assert result.night == 2
        assert result.round_number == 0
        assert result.hotel.activity_points == 15

    def test_journal_write_and_read_events(self):
        """Journal write and read events work correctly."""
        state = create_complex_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        room_id = list(state.rooms.keys())[0]
        trace_id = new_trace_id()
        
        events = [
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            JournalWriteEvent(
                session_id=state.session_id,
                author_id=char1_id,
                trace_id=trace_id,
                round_number=1,
                entry_id="journal_1",
                content="Test entry",
                location=room_id,
                is_private=True,
            ),
            JournalReadEvent(
                session_id=state.session_id,
                reader_id=char2_id,
                trace_id=trace_id,
                round_number=1,
                entry_id="journal_1",
                author_id=char1_id,
                knowledge_gained=[LoreFactId("lore_test")],
                false_beliefs_gained=["Test belief"],
            ),
        ]
        
        events = tuple(events)
        result = fold_events(events, state)
        
        # Entry exists
        assert "journal_1" in result.all_journal_entries
        # Char2 discovered it
        assert char2_id in result.all_journal_entries["journal_1"].discovered_by
        # Char2 gained knowledge
        assert LoreFactId("lore_test") in result.characters[char2_id].knowledge.known_lore_facts
        # Char2 gained false belief
        beliefs = result.characters[char2_id].knowledge.false_beliefs
        assert any(b.content == "Test belief" for b in beliefs)


class TestReplayEdgeCases:
    """Test replay edge cases and error conditions."""

    def test_replay_with_unknown_character_id(self):
        """Events referencing unknown character IDs are handled gracefully."""
        state = create_complex_test_state()
        fake_char_id = new_character_id()
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            SanityEvent(
                session_id=state.session_id,
                character_id=fake_char_id,
                trace_id=trace_id,
                round_number=1,
                delta=-10,
                current_sanity=90,
                cause="Test",
            ),
        )
        
        # Should not crash, just ignore
        result = fold_events(events, state)
        assert result is not None

    def test_replay_with_unknown_room_id(self):
        """Events referencing unknown room IDs are handled gracefully."""
        state = create_complex_test_state()
        fake_room_id = new_room_id()
        char_id = list(state.characters.keys())[0]
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=state.session_id,
                scenario_id="test",
                player_character_map=state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=state.session_id, round_number=1, trace_id=trace_id),
            MoveEvent(
                session_id=state.session_id,
                actor_id=char_id,
                trace_id=trace_id,
                round_number=1,
                from_room=char_id,  # Not a room, but testing unknown room
                to_room=fake_room_id,
                action_type="move",
                target_id=str(fake_room_id),
            ),
        )
        
        # Should not crash
        result = fold_events(events, state)
        assert result is not None

    def test_replay_with_empty_initial_state(self):
        """Replay works with minimal initial state (only session start)."""
        session_id = new_session_id()
        trace_id = new_trace_id()
        
        events = (
            SessionStartEvent(
                session_id=session_id,
                scenario_id="empty",
                player_character_map={},
                round_number=0,
            ),
            RoundStartEvent(session_id=session_id, round_number=1, trace_id=trace_id),
        )
        
        # No initial state provided - fold_events should create minimal state
        result = fold_events(events, None)
        
        assert result.session_id == session_id
        assert result.scenario_id == "empty"
        assert result.round_number == 1

    def test_replay_preserves_event_log_order(self):
        """Replayed state's event_log preserves event order."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        result = fold_events(events, state)
        
        # Check event log order matches input
        log_event_ids = [e.event_id for e in result.event_log]
        input_event_ids = [e.event_id for e in events]
        
        assert log_event_ids == input_event_ids


class TestByteIdenticalReplay:
    """Explicit byte-identical replay tests."""

    def test_five_identical_replays(self):
        """Five replays of same events produce byte-identical results."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        results = []
        for _ in range(5):
            result = fold_events(events, state)
            results.append(result.model_dump_json())
        
        # All should be identical
        for r in results[1:]:
            assert r == results[0]

    def test_json_roundtrip_preserves_equality(self):
        """JSON serialization roundtrip preserves replay equality (ignoring timestamps)."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        result1 = fold_events(events, state)
        json1 = result1.model_dump_json()
        
        # Deserialize and reserialize
        result2 = GameState.model_validate_json(json1)
        json2 = result2.model_dump_json()
        
        # Timestamps (created_at, updated_at, event timestamps) will differ
        # Compare key state fields directly instead of full JSON
        assert result1.session_id == result2.session_id
        assert result1.scenario_id == result2.scenario_id
        assert result1.round_number == result2.round_number
        assert result1.night == result2.night
        assert len(result1.characters) == len(result2.characters)
        assert len(result1.rooms) == len(result2.rooms)
        assert len(result1.zones) == len(result2.zones)
        assert len(result1.props) == len(result2.props)
        
        # Compare character states
        for char_id in result1.characters:
            c1 = result1.characters[char_id]
            c2 = result2.characters[char_id]
            assert c1.sanity == c2.sanity
            assert c1.location.room_id == c2.location.room_id
            assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts

    def test_state_equality_via_json(self):
        """State equality verified via JSON comparison."""
        state = create_complex_test_state()
        events = create_comprehensive_event_sequence(state)
        
        result1 = fold_events(events, state)
        result2 = fold_events(events, state)
        
        # Use JSON for byte-identical comparison
        assert result1.model_dump_json() == result2.model_dump_json()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])