"""Tests for SessionStore gateway persistence."""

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
from backend.gateway.persistence import SessionStore, create_session_store, SessionMetadata, PlayerSessionInfo


class TestSessionStore:
    """Test SessionStore CRUD and player mapping."""

    @pytest.fixture
    def temp_db(self):
        """Create a temporary database file."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        # Cleanup
        if db_path.exists():
            db_path.unlink()
        for suffix in ["-wal", "-shm"]:
            wal_path = Path(str(db_path) + suffix)
            if wal_path.exists():
                wal_path.unlink()

    @pytest.fixture
    def session_store(self, temp_db):
        """Create a SessionStore instance."""
        return create_session_store(db_path=temp_db)

    def test_create_session(self, session_store):
        """Test creating a new session."""
        metadata = session_store.create_session(
            scenario_id="test_scenario",
            name="Test Session",
            max_players=4,
        )
        
        assert metadata.session_id is not None
        assert metadata.scenario_id == "test_scenario"
        assert metadata.name == "Test Session"
        assert metadata.max_players == 4
        assert metadata.status == "waiting"
        assert metadata.is_active is True
        assert metadata.current_round == 0
        assert metadata.current_night == 1

    def test_create_session_with_custom_id(self, session_store):
        """Test creating session with custom session ID."""
        custom_id = SessionId("custom-session-" + str(uuid4()))
        metadata = session_store.create_session(
            scenario_id="test",
            name="Test",
            session_id=custom_id,
        )
        
        assert metadata.session_id == custom_id

    def test_get_session(self, session_store):
        """Test retrieving session by ID."""
        created = session_store.create_session(scenario_id="test", name="Test")
        retrieved = session_store.get_session(created.session_id)
        
        assert retrieved is not None
        assert retrieved.session_id == created.session_id
        assert retrieved.scenario_id == created.scenario_id
        assert retrieved.name == created.name

    def test_get_nonexistent_session(self, session_store):
        """Test retrieving non-existent session returns None."""
        fake_id = SessionId("fake-" + str(uuid4()))
        result = session_store.get_session(fake_id)
        assert result is None

    def test_update_session(self, session_store):
        """Test updating session metadata."""
        created = session_store.create_session(scenario_id="test", name="Original")
        
        updated = session_store.update_session(
            created.session_id,
            name="Updated Name",
            current_round=5,
            current_night=2,
            status="active",
            is_active=True,
        )
        
        assert updated is not None
        assert updated.name == "Updated Name"
        assert updated.current_round == 5
        assert updated.current_night == 2
        assert updated.status == "active"
        assert updated.is_active is True

    def test_update_session_partial(self, session_store):
        """Test partial update preserves other fields."""
        created = session_store.create_session(scenario_id="test", name="Test", max_players=4)
        
        updated = session_store.update_session(created.session_id, current_round=3)
        
        assert updated.current_round == 3
        assert updated.name == "Test"  # Unchanged
        assert updated.max_players == 4  # Unchanged

    def test_delete_session(self, session_store):
        """Test deleting a session."""
        created = session_store.create_session(scenario_id="test", name="Test")
        
        result = session_store.delete_session(created.session_id)
        assert result is True
        
        retrieved = session_store.get_session(created.session_id)
        assert retrieved is None

    def test_delete_nonexistent_session(self, session_store):
        """Test deleting non-existent session returns False."""
        fake_id = SessionId("fake-" + str(uuid4()))
        result = session_store.delete_session(fake_id)
        assert result is False

    def test_list_sessions(self, session_store):
        """Test listing sessions."""
        session_store.create_session(scenario_id="s1", name="Session 1")
        session_store.create_session(scenario_id="s2", name="Session 2")
        session_store.create_session(scenario_id="s3", name="Session 3")
        
        sessions = session_store.list_sessions()
        assert len(sessions) == 3
        
        # Should be ordered by updated_at DESC
        assert sessions[0].name == "Session 3"
        assert sessions[1].name == "Session 2"
        assert sessions[2].name == "Session 1"

    def test_list_sessions_with_status_filter(self, session_store):
        """Test listing sessions with status filter."""
        s1 = session_store.create_session(scenario_id="s1", name="Active 1")
        session_store.update_session(s1.session_id, status="active")
        
        s2 = session_store.create_session(scenario_id="s2", name="Waiting 1")
        # Default status is "waiting"
        
        s3 = session_store.create_session(scenario_id="s3", name="Completed 1")
        session_store.update_session(s3.session_id, status="completed")
        
        active = session_store.list_sessions(status="active")
        assert len(active) == 1
        assert active[0].name == "Active 1"
        
        waiting = session_store.list_sessions(status="waiting")
        assert len(waiting) == 1
        assert waiting[0].name == "Waiting 1"

    def test_list_sessions_pagination(self, session_store):
        """Test session list pagination."""
        for i in range(5):
            session_store.create_session(scenario_id=f"s{i}", name=f"Session {i}")
        
        page1 = session_store.list_sessions(limit=2, offset=0)
        page2 = session_store.list_sessions(limit=2, offset=2)
        page3 = session_store.list_sessions(limit=2, offset=4)
        
        assert len(page1) == 2
        assert len(page2) == 2
        assert len(page3) == 1
        
        all_names = [s.name for s in page1 + page2 + page3]
        assert len(set(all_names)) == 5

    # =========================================================================
    # Player ↔ Character Mapping Tests
    # =========================================================================

    def test_add_player(self, session_store):
        """Test adding a player to a session."""
        session = session_store.create_session(scenario_id="test", name="Test")
        
        player_info = session_store.add_player(
            session_id=session.session_id,
            is_keeper=False,
        )
        
        assert player_info.player_id is not None
        assert player_info.session_id == session.session_id
        assert player_info.character_id is None
        assert player_info.is_connected is True
        assert player_info.is_keeper is False

    def test_add_player_as_keeper(self, session_store):
        """Test adding a keeper player."""
        session = session_store.create_session(scenario_id="test", name="Test")
        
        keeper = session_store.add_player(
            session_id=session.session_id,
            is_keeper=True,
        )
        
        assert keeper.is_keeper is True

    def test_add_player_with_custom_id(self, session_store):
        """Test adding player with custom ID."""
        session = session_store.create_session(scenario_id="test", name="Test")
        custom_player_id = PlayerId("custom-player-" + str(uuid4()))
        
        player_info = session_store.add_player(
            session_id=session.session_id,
            player_id=custom_player_id,
        )
        
        assert player_info.player_id == custom_player_id

    def test_remove_player(self, session_store):
        """Test removing a player from session."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        
        result = session_store.remove_player(session.session_id, player_info.player_id)
        assert result is True
        
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        assert retrieved is None

    def test_assign_character(self, session_store):
        """Test assigning a character to a player."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        char_id = new_character_id()
        
        result = session_store.assign_character(session.session_id, player_info.player_id, char_id)
        assert result is True
        
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        assert retrieved.character_id == char_id

    def test_unassign_character(self, session_store):
        """Test unassigning character from player."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        char_id = new_character_id()
        
        session_store.assign_character(session.session_id, player_info.player_id, char_id)
        result = session_store.unassign_character(session.session_id, player_info.player_id)
        assert result is True
        
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        assert retrieved.character_id is None

    def test_get_player(self, session_store):
        """Test retrieving player info."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        
        assert retrieved is not None
        assert retrieved.player_id == player_info.player_id
        assert retrieved.session_id == session.session_id

    def test_get_players(self, session_store):
        """Test retrieving all players in a session."""
        session = session_store.create_session(scenario_id="test", name="Test")
        p1 = session_store.add_player(session_id=session.session_id)
        p2 = session_store.add_player(session_id=session.session_id)
        p3 = session_store.add_player(session_id=session.session_id)
        
        players = session_store.get_players(session.session_id)
        
        assert len(players) == 3
        player_ids = {p.player_id for p in players}
        assert player_ids == {p1.player_id, p2.player_id, p3.player_id}

    def test_get_player_by_character(self, session_store):
        """Test finding player by character ID."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        char_id = new_character_id()
        
        session_store.assign_character(session.session_id, player_info.player_id, char_id)
        
        found = session_store.get_player_by_character(session.session_id, char_id)
        
        assert found is not None
        assert found.player_id == player_info.player_id

    def test_get_player_character_map(self, session_store):
        """Test getting player -> character mapping."""
        session = session_store.create_session(scenario_id="test", name="Test")
        p1 = session_store.add_player(session_id=session.session_id)
        p2 = session_store.add_player(session_id=session.session_id)
        c1 = new_character_id()
        c2 = new_character_id()
        
        session_store.assign_character(session.session_id, p1.player_id, c1)
        session_store.assign_character(session.session_id, p2.player_id, c2)
        
        mapping = session_store.get_player_character_map(session.session_id)
        
        assert mapping == {p1.player_id: c1, p2.player_id: c2}

    def test_set_player_connected(self, session_store):
        """Test updating player connection status."""
        session = session_store.create_session(scenario_id="test", name="Test")
        player_info = session_store.add_player(session_id=session.session_id)
        
        result = session_store.set_player_connected(session.session_id, player_info.player_id, False)
        assert result is True
        
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        assert retrieved.is_connected is False
        
        # Reconnect
        session_store.set_player_connected(session.session_id, player_info.player_id, True)
        retrieved = session_store.get_player(session.session_id, player_info.player_id)
        assert retrieved.is_connected is True

    # =========================================================================
    # Game State Integration Tests
    # =========================================================================

    def test_save_and_load_game_state(self, session_store):
        """Test saving and loading game state via EventStore."""
        session = session_store.create_session(scenario_id="test", name="Test")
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
            sanity=75,
        )
        
        state = GameState(
            session_id=session.session_id,
            scenario_id="test",
            world_truth=world_truth,
            zones={zone_id: zone},
            rooms={room_id: room},
            characters={char_id: char},
            player_character_map={player_id: char_id},
            storm=StormTimeline(),
            round_number=5,
            night=2,
            is_active=True,
        )
        
        session_store.save_game_state(state)
        
        loaded = session_store.load_game_state(session.session_id)
        
        assert loaded is not None
        assert loaded.session_id == session.session_id
        assert loaded.scenario_id == "test"
        assert loaded.characters[char_id].sanity == 75

    def test_save_events(self, session_store):
        """Test saving events via EventStore."""
        session = session_store.create_session(scenario_id="test", name="Test")
        char_id = new_character_id()
        
        events = [
            SanityEvent(
                session_id=session.session_id,
                character_id=char_id,
                trace_id=new_trace_id(),
                round_number=i,
                delta=-5,
                current_sanity=100 - 5 * (i + 1),
                cause=f"Horror {i}",
            )
            for i in range(3)
        ]
        
        session_store.save_events(events)
        
        event_store = session_store.get_event_store()
        loaded = event_store.load_events(session.session_id)
        
        assert len(loaded) == 3

    def test_get_event_store(self, session_store):
        """Test getting the underlying EventStore."""
        event_store = session_store.get_event_store()
        assert isinstance(event_store, EventStore)

    def test_session_metadata_player_count(self, session_store):
        """Test that session metadata includes correct player count."""
        session = session_store.create_session(scenario_id="test", name="Test", max_players=4)
        
        metadata = session_store.get_session(session.session_id)
        assert metadata.player_count == 0
        
        session_store.add_player(session_id=session.session_id)
        metadata = session_store.get_session(session.session_id)
        assert metadata.player_count == 1
        
        session_store.add_player(session_id=session.session_id)
        metadata = session_store.get_session(session.session_id)
        assert metadata.player_count == 2

    def test_delete_session_cascades_to_event_store(self, session_store):
        """Test that deleting session also deletes event store data."""
        session = session_store.create_session(scenario_id="test", name="Test")
        char_id = new_character_id()
        
        event = SanityEvent(
            session_id=session.session_id,
            character_id=char_id,
            trace_id=new_trace_id(),
            round_number=1,
            delta=-10,
            current_sanity=90,
            cause="Test",
        )
        session_store.save_events([event])
        
        session_store.delete_session(session.session_id)
        
        event_store = session_store.get_event_store()
        loaded = event_store.load_events(session.session_id)
        assert len(loaded) == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])