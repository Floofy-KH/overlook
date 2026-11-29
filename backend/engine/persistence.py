"""SQLite persistence for event sourcing with WAL mode.

Pure domain logic - no framework imports, no I/O beyond SQLite.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from .models import (
    GameEvent,
    GameState,
    SessionId,
    EventId,
    TraceId,
    RoundStartEvent,
    SessionStartEvent,
    EventType,
)
from .models.ids import new_event_id, new_trace_id
from .models.state import WorldTruth


# Default snapshot interval (configurable)
DEFAULT_SNAPSHOT_INTERVAL = 10


@dataclass(frozen=True, slots=True)
class EventStoreConfig:
    """Configuration for EventStore."""

    db_path: Path
    snapshot_interval: int = DEFAULT_SNAPSHOT_INTERVAL
    wal_mode: bool = True


class EventStore:
    """
    SQLite-backed event store with WAL mode and snapshot support.
    
    Tables:
    - event_log: event_id, session_id, trace_id, round_number, event_type, payload_json, created_at
    - snapshots: session_id, round_number, state_json, created_at
    """

    def __init__(self, config: EventStoreConfig):
        self.config = config
        self._init_db()

    def _init_db(self) -> None:
        """Initialize database schema with WAL mode."""
        with self._connect() as conn:
            if self.config.wal_mode:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            
            # Event log table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS event_log (
                    event_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_event_log_session_round
                ON event_log(session_id, round_number)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_event_log_session_trace
                ON event_log(session_id, trace_id)
            """)
            
            # Snapshots table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    session_id TEXT PRIMARY KEY,
                    round_number INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

    @contextmanager
    def _connect(self):
        """Context manager for database connections."""
        conn = sqlite3.connect(self.config.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def save_event(self, event: GameEvent) -> None:
        """Save a single event to the event log."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO event_log (event_id, session_id, trace_id, round_number, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.event_id),
                    str(event.session_id),
                    str(event.trace_id),
                    event.round_number,
                    event.event_type.value,
                    event.model_dump_json(),
                    event.timestamp.isoformat() if event.timestamp else datetime.now(UTC).isoformat(),
                ),
            )

    def save_events(self, events: list[GameEvent]) -> None:
        """Save multiple events in a single transaction."""
        if not events:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO event_log (event_id, session_id, trace_id, round_number, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(e.event_id),
                        str(e.session_id),
                        str(e.trace_id),
                        e.round_number,
                        e.event_type.value,
                        e.model_dump_json(),
                        e.timestamp.isoformat() if e.timestamp else datetime.now(UTC).isoformat(),
                    )
                    for e in events
                ],
            )

    def load_events(self, session_id: SessionId, since_round: int = 0) -> list[GameEvent]:
        """Load events for a session from a given round (inclusive)."""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT payload_json FROM event_log
                WHERE session_id = ? AND round_number >= ?
                ORDER BY round_number ASC, created_at ASC
                """,
                (str(session_id), since_round),
            )
            rows = cursor.fetchall()
            return [self._deserialize_event(row["payload_json"]) for row in rows]

    def load_all_events(self, session_id: SessionId) -> list[GameEvent]:
        """Load all events for a session."""
        return self.load_events(session_id, since_round=0)

    def get_latest_round(self, session_id: SessionId) -> int:
        """Get the highest round number for a session."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT MAX(round_number) as max_round FROM event_log WHERE session_id = ?",
                (str(session_id),),
            )
            row = cursor.fetchone()
            return row["max_round"] if row and row["max_round"] is not None else 0

    def save_snapshot(self, session_id: SessionId, round_number: int, state: GameState) -> None:
        """Save a state snapshot."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO snapshots (session_id, round_number, state_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    str(session_id),
                    round_number,
                    state.model_dump_json(),
                    datetime.now(UTC).isoformat(),
                ),
            )

    def load_latest_snapshot(self, session_id: SessionId) -> tuple[GameState, int] | None:
        """Load the latest snapshot for a session. Returns (state, round_number) or None."""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT state_json, round_number FROM snapshots
                WHERE session_id = ?
                ORDER BY round_number DESC
                LIMIT 1
                """,
                (str(session_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            state = GameState.model_validate_json(row["state_json"])
            # Deserialize event_log from dicts to GameEvent objects
            if state.event_log:
                deserialized_log = []
                for event_data in state.event_log:
                    if isinstance(event_data, dict):
                        deserialized_log.append(self._deserialize_event(json.dumps(event_data)))
                    else:
                        deserialized_log.append(event_data)
                state = state.model_copy(update={"event_log": deserialized_log})
            return state, row["round_number"]

    def should_snapshot(self, round_number: int) -> bool:
        """Check if a snapshot should be taken at this round."""
        return round_number > 0 and round_number % self.config.snapshot_interval == 0

    def replay_session(self, session_id: SessionId) -> GameState:
        """
        Full replay: load latest snapshot + subsequent events.
        
        This is the primary method for restoring a session.
        """
        snapshot = self.load_latest_snapshot(session_id)
        
        if snapshot:
            state, snapshot_round = snapshot
            # Load events after snapshot
            events = self.load_events(session_id, since_round=snapshot_round + 1)
            if events:
                from .events import fold_events
                state = fold_events(tuple(events), state)
            return state
        else:
            # No snapshot, full replay from event log
            events = self.load_all_events(session_id)
            if events:
                # Use session_id from first event if available
                first_event_session_id = events[0].session_id if events[0].session_id else session_id
                from .events import fold_events
                # Create minimal initial state with correct session_id for fold_events
                initial_state = GameState(
                    session_id=first_event_session_id,
                    scenario_id="",
                    world_truth=WorldTruth(
                        entity_nature="",
                        entity_goal="",
                        lake_role="",
                    ),
                )
                return fold_events(tuple(events), initial_state)
            # No events at all - return minimal state
            return GameState(
                session_id=session_id,
                scenario_id="",
                world_truth=WorldTruth(
                    entity_nature="",
                    entity_goal="",
                    lake_role="",
                ),
            )

    def _deserialize_event(self, payload_json: str) -> GameEvent:
        """Deserialize event from JSON payload."""
        data = json.loads(payload_json)
        event_type = EventType(data.pop("event_type"))
        
        # Import create_event here to avoid circular import
        from .models.events import create_event
        
        return create_event(event_type, **data)

    def delete_session(self, session_id: SessionId) -> None:
        """Delete all data for a session (for testing)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM event_log WHERE session_id = ?", (str(session_id),))
            conn.execute("DELETE FROM snapshots WHERE session_id = ?", (str(session_id),))

    def get_session_ids(self) -> list[SessionId]:
        """Get all session IDs that have events."""
        with self._connect() as conn:
            cursor = conn.execute("SELECT DISTINCT session_id FROM event_log")
            return [SessionId(row["session_id"]) for row in cursor.fetchall()]


def create_event_store(
    db_path: Path | str,
    snapshot_interval: int = DEFAULT_SNAPSHOT_INTERVAL,
    wal_mode: bool = True,
) -> EventStore:
    """Factory function to create EventStore with default config."""
    return EventStore(
        EventStoreConfig(
            db_path=Path(db_path),
            snapshot_interval=snapshot_interval,
            wal_mode=wal_mode,
        )
    )