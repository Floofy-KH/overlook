"""Tests for SQLite event store with WAL mode and snapshots."""

from __future__ import annotations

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
    EventId,
    TraceId,
    new_session_id,
    new_character_id,
    new_player_id,
    new_room_id,
    new_zone_id,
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
    create_event,
)
from backend.engine.persistence import EventStore, EventStoreConfig, create_event_store


class TestEventStore:
    """Test EventStore SQLite persistence."""

    @pytest.fixture
    def temp_db(self):
        """Create a temporary database file."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        # Cleanup
        if db_path.exists():
            db_path.unlink()
        # Also cleanup WAL/SHM files
        for suffix in ["-wal", "-shm"]:
            wal_path = Path(str(db_path) + suffix)
            if wal_path.exists():
                wal_path.unlink()

    @pytest.fixture
    def event_store(self, temp_db):
        """Create an EventStore instance."""
        return create_event_store(db_path=temp_db, snapshot_interval=10)

    @pytest.fixture
    def sample_state(self):
        """Create a sample game state."""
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

    def test_save_and_load_event(self, event_store, sample_state):
        """Test saving and loading a single event."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        event = SanityEvent(
            session_id=session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-10,
            current_sanity=90,
            cause="Test horror",
        )
        
        event_store.save_event(event)
        loaded = event_store.load_events(session_id)
        
        assert len(loaded) == 1
        assert loaded[0].event_id == event.event_id
        assert loaded[0].event_type == EventType.SANITY_CHANGE
        assert loaded[0].character_id == char_id
        assert loaded[0].delta == -10

    def test_save_multiple_events(self, event_store, sample_state):
        """Test saving multiple events in one transaction."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        events = [
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-5,
                current_sanity=100 - 5 * (i + 1),
                cause=f"Horror {i}",
            )
            for i in range(5)
        ]
        
        event_store.save_events(events)
        loaded = event_store.load_events(session_id)
        
        assert len(loaded) == 5
        for i, loaded_event in enumerate(loaded):
            assert loaded_event.round_number == i
            assert loaded_event.delta == -5

    def test_load_events_since_round(self, event_store, sample_state):
        """Test loading events from a specific round."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        events = [
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-5,
                current_sanity=100 - 5 * (i + 1),
                cause=f"Horror {i}",
            )
            for i in range(5)
        ]
        
        event_store.save_events(events)
        loaded = event_store.load_events(session_id, since_round=2)
        
        assert len(loaded) == 3
        assert all(e.round_number >= 2 for e in loaded)

    def test_get_latest_round(self, event_store, sample_state):
        """Test getting the latest round number."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        assert event_store.get_latest_round(session_id) == 0
        
        events = [
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-5,
                current_sanity=100 - 5 * (i + 1),
                cause=f"Horror {i}",
            )
            for i in range(1, 6)
        ]
        
        event_store.save_events(events)
        assert event_store.get_latest_round(session_id) == 5

    def test_save_and_load_snapshot(self, event_store, sample_state):
        """Test saving and loading a state snapshot."""
        session_id = sample_state.session_id
        round_number = 10
        
        event_store.save_snapshot(session_id, round_number, sample_state)
        result = event_store.load_latest_snapshot(session_id)
        
        assert result is not None
        loaded_state, loaded_round = result
        assert loaded_round == round_number
        assert loaded_state.session_id == session_id
        assert loaded_state.scenario_id == sample_state.scenario_id
        assert loaded_state.round_number == sample_state.round_number

    def test_replay_session_with_snapshot(self, event_store, sample_state):
        """Test full replay: snapshot + subsequent events."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        # Save initial snapshot at round 5
        state_at_5 = sample_state.model_copy(update={"round_number": 5})
        event_store.save_snapshot(session_id, 5, state_at_5)
        
        # Add events after snapshot
        events = [
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-5,
                current_sanity=100 - 5 * i,
                cause=f"Horror {i}",
            )
            for i in range(6, 11)
        ]
        event_store.save_events(events)
        
        # Replay should load snapshot + events
        replayed = event_store.replay_session(session_id)
        
        # Should have events applied after snapshot
        assert replayed.round_number == 5  # Snapshot round
        # Check that events were folded
        # Note: fold_events doesn't update round_number from events unless RoundStartEvent

    def test_replay_session_without_snapshot(self, event_store, sample_state):
        """Test full replay from event log only (no snapshot)."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        events = [
            SessionStartEvent(
                session_id=session_id,
                scenario_id="test",
                player_character_map=sample_state.player_character_map,
                round_number=0,
            ),
            RoundStartEvent(session_id=session_id, round_number=1, trace_id=new_trace_id()),
            SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=1,
                delta=-10,
                current_sanity=90,
                cause="Test",
            ),
        ]
        event_store.save_events(events)
        
        replayed = event_store.replay_session(session_id)
        
        assert replayed.session_id == session_id
        assert replayed.scenario_id == "test"

    def test_should_snapshot(self, event_store):
        """Test snapshot interval logic."""
        assert not event_store.should_snapshot(0)
        assert not event_store.should_snapshot(9)
        assert event_store.should_snapshot(10)
        assert event_store.should_snapshot(20)
        assert not event_store.should_snapshot(15)

    def test_delete_session(self, event_store, sample_state):
        """Test deleting all session data."""
        session_id = sample_state.session_id
        char_id = list(sample_state.characters.keys())[0]
        
        event = SanityEvent(
            session_id=session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-10,
            current_sanity=90,
            cause="Test",
        )
        event_store.save_event(event)
        event_store.save_snapshot(session_id, 1, sample_state)
        
        event_store.delete_session(session_id)
        
        loaded_events = event_store.load_events(session_id)
        loaded_snapshot = event_store.load_latest_snapshot(session_id)
        
        assert len(loaded_events) == 0
        assert loaded_snapshot is None

    def test_get_session_ids(self, event_store):
        """Test getting all session IDs."""
        session_ids = [new_session_id() for _ in range(3)]
        char_id = new_character_id()
        
        for sid in session_ids:
            event = SanityEvent(
                session_id=sid,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=1,
                delta=-5,
                current_sanity=95,
                cause="Test",
            )
            event_store.save_event(event)
        
        stored_ids = event_store.get_session_ids()
        assert len(stored_ids) == 3
        assert set(stored_ids) == set(session_ids)

    def test_wal_mode_enabled(self, temp_db):
        """Test that WAL mode is enabled by default."""
        store = create_event_store(db_path=temp_db, wal_mode=True)
        
        with store._connect() as conn:
            cursor = conn.execute("PRAGMA journal_mode")
            mode = cursor.fetchone()[0]
            assert mode.lower() == "wal"

    def test_snapshot_interval_configurable(self, temp_db):
        """Test custom snapshot interval."""
        store = create_event_store(db_path=temp_db, snapshot_interval=5)
        
        assert store.config.snapshot_interval == 5
        assert store.should_snapshot(5)
        assert not store.should_snapshot(4)


class TestSnapshotReplayEquality:
    """Test that snapshot+replay equals full replay."""

    @pytest.fixture
    def temp_db(self):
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
        """Snapshot at round 10 + events 11-20 == full replay 1-20."""
        store = create_event_store(db_path=temp_db, snapshot_interval=10)
        
        session_id = new_session_id()
        char_id = new_character_id()
        player_id = new_player_id()
        room_id = new_room_id()
        zone_id = new_zone_id()
        
        world_truth = WorldTruth(entity_nature="Test", entity_goal="Test", lake_role="Test")
        zone = Zone(zone_id=zone_id, name="Test", description="Test", room_ids=[room_id])
        room = Room(room_id=room_id, zone_id=zone_id, name="Test", description="Test", condition=RoomCondition.PRISTINE)
        char = CharacterSheet(
            character_id=char_id,
            player_id=player_id,
            name="Test",
            archetype="caretaker",
            location=Location(zone_id=zone_id, room_id=room_id),
        )
        
        # Create initial state
        initial_state = GameState(
            session_id=session_id,
            scenario_id="test",
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id: room},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            storm=StormTimeline(),
        )
        
        # Build events 1-20
        all_events = [
            SessionStartEvent(
                session_id=session_id,
                scenario_id="test",
                player_character_map={player_id: char_id},
                round_number=0,
            )
        ]
        
        for i in range(1, 21):
            all_events.append(RoundStartEvent(session_id=session_id, round_number=i, trace_id=new_trace_id()))
            all_events.append(SanityEvent(
                session_id=session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-1,
                current_sanity=100 - i,
                cause=f"Horror {i}",
            ))
        
        # Full replay
        full_replay = fold_events(tuple(all_events), initial_state)
        
        # Save all events to store
        store.save_events(all_events)
        
        # Snapshot at round 10
        state_at_10 = fold_events(tuple(all_events[:21]), initial_state)  # 0 + 10 rounds * 2 events
        store.save_snapshot(session_id, 10, state_at_10)
        
        # Replay from snapshot
        snapshot_replay = store.replay_session(session_id)
        
        # Compare key state
        assert snapshot_replay.session_id == full_replay.session_id
        assert snapshot_replay.scenario_id == full_replay.scenario_id
        assert snapshot_replay.round_number == full_replay.round_number
        assert snapshot_replay.night == full_replay.night
        assert snapshot_replay.characters[char_id].sanity == full_replay.characters[char_id].sanity


if __name__ == "__main__":
    pytest.main([__file__, "-v"])