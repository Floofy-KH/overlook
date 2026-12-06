"""Session persistence layer for the gateway.

Handles session CRUD, player-character mapping, and session metadata.
Uses the engine's EventStore for event sourcing.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..engine.models import (
    CharacterId,
    GameState,
    PlayerId,
    SessionId,
)
from ..engine.models.ids import new_player_id, new_session_id
from ..engine.persistence import EventStore, EventStoreConfig, create_event_store


@dataclass(frozen=True, slots=True)
class SessionMetadata:
    """Session metadata (not game state)."""

    session_id: SessionId
    scenario_id: str
    name: str
    created_at: datetime
    updated_at: datetime
    is_active: bool
    current_round: int
    current_night: int
    max_players: int
    player_count: int
    status: str  # "waiting", "active", "paused", "completed", "abandoned"


@dataclass(frozen=True, slots=True)
class PlayerSessionInfo:
    """Player info within a session."""

    player_id: PlayerId
    session_id: SessionId
    character_id: CharacterId | None
    joined_at: datetime
    is_connected: bool
    is_keeper: bool = False  # True for the Keeper/GM
    name: str = ""


class SessionStoreConfig:
    """Configuration for SessionStore."""

    def __init__(
        self,
        db_path: Path | str,
        event_store: EventStore | None = None,
        event_store_config: EventStoreConfig | None = None,
    ):
        self.db_path = Path(db_path)
        self.event_store = event_store
        self.event_store_config = event_store_config


class SessionStore:
    """
    Session-level persistence: CRUD, player mapping, metadata.

    Delegates event sourcing to EventStore.
    """

    def __init__(self, config: SessionStoreConfig):
        self.config = config
        self._init_db()

        # Initialize EventStore if not provided
        if self.config.event_store is None:
            if self.config.event_store_config is None:
                self.config.event_store_config = EventStoreConfig(db_path=self.config.db_path)
            self.config.event_store = create_event_store(
                db_path=self.config.event_store_config.db_path,
                snapshot_interval=self.config.event_store_config.snapshot_interval,
                wal_mode=self.config.event_store_config.wal_mode,
            )

    def _init_db(self) -> None:
        """Initialize database schema for session metadata."""
        with self._connect() as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")

            # Sessions table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    scenario_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    current_round INTEGER NOT NULL DEFAULT 0,
                    current_night INTEGER NOT NULL DEFAULT 1,
                    max_players INTEGER NOT NULL DEFAULT 4,
                    status TEXT NOT NULL DEFAULT 'waiting'
                )
            """)

            # Players table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS session_players (
                    player_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    character_id TEXT,
                    joined_at TEXT NOT NULL,
                    is_connected INTEGER NOT NULL DEFAULT 1,
                    is_keeper INTEGER NOT NULL DEFAULT 0,
                    name TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                )
            """)

            if "name" not in {row[1] for row in conn.execute("PRAGMA table_info(session_players)")}:
                conn.execute("ALTER TABLE session_players ADD COLUMN name TEXT NOT NULL DEFAULT ''")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS pending_intents (
                    session_id TEXT NOT NULL,
                    round_number INTEGER NOT NULL,
                    player_id TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    PRIMARY KEY (session_id, round_number, player_id),
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_session_players_session
                ON session_players(session_id)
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

    # =========================================================================
    # Session CRUD
    # =========================================================================

    def create_session(
        self,
        scenario_id: str,
        name: str,
        max_players: int = 4,
        session_id: SessionId | None = None,
    ) -> SessionMetadata:
        """Create a new game session."""
        sid = session_id or new_session_id()
        now = datetime.now(UTC)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, scenario_id, name, created_at, updated_at, max_players, status
                )
                VALUES (?, ?, ?, ?, ?, ?, 'waiting')
                """,
                (str(sid), scenario_id, name, now.isoformat(), now.isoformat(), max_players),
            )

        return SessionMetadata(
            session_id=sid,
            scenario_id=scenario_id,
            name=name,
            created_at=now,
            updated_at=now,
            is_active=True,
            current_round=0,
            current_night=1,
            max_players=max_players,
            player_count=0,
            status="waiting",
        )

    def get_session(self, session_id: SessionId) -> SessionMetadata | None:
        """Get session metadata by ID."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?",
                (str(session_id),),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_metadata(row)

    def update_session(
        self,
        session_id: SessionId,
        **kwargs: Any,
    ) -> SessionMetadata | None:
        """Update session metadata."""
        allowed_fields = {
            "name",
            "is_active",
            "current_round",
            "current_night",
            "status",
            "scenario_id",
        }
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return self.get_session(session_id)

        updates["updated_at"] = datetime.now(UTC).isoformat()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [str(session_id)]

        with self._connect() as conn:
            conn.execute(
                f"UPDATE sessions SET {set_clause} WHERE session_id = ?",
                values,
            )

        return self.get_session(session_id)

    def start_session(self, session_id: SessionId) -> bool:
        """Atomically transition a populated lobby into active play."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE sessions SET status = 'active', updated_at = ? "
                "WHERE session_id = ? AND status = 'waiting' AND EXISTS "
                "(SELECT 1 FROM session_players WHERE session_id = ? AND is_keeper = 0)",
                (datetime.now(UTC).isoformat(), str(session_id), str(session_id)),
            )
            return cursor.rowcount == 1

    def delete_session(self, session_id: SessionId) -> bool:
        """Delete a session and all associated data."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM sessions WHERE session_id = ?",
                (str(session_id),),
            )
            deleted = cursor.rowcount > 0

        if deleted and self.config.event_store:
            self.config.event_store.delete_session(session_id)

        return deleted

    def list_sessions(
        self,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SessionMetadata]:
        """List sessions with optional status filter."""
        with self._connect() as conn:
            if status:
                cursor = conn.execute(
                    "SELECT * FROM sessions WHERE status = ? "
                    "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                    (status, limit, offset),
                )
            else:
                cursor = conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            return [self._row_to_metadata(row) for row in cursor.fetchall()]

    # =========================================================================
    # Player <-> Character Mapping
    # =========================================================================

    def add_player(
        self,
        session_id: SessionId,
        player_id: PlayerId | None = None,
        character_id: CharacterId | None = None,
        is_keeper: bool = False,
        name: str = "",
    ) -> PlayerSessionInfo:
        """Add a player to a session."""
        pid = player_id or new_player_id()
        now = datetime.now(UTC)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO session_players (
                    player_id, session_id, character_id, joined_at, is_keeper, name
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(pid),
                    str(session_id),
                    str(character_id) if character_id else None,
                    now.isoformat(),
                    int(is_keeper),
                    name,
                ),
            )

        return PlayerSessionInfo(
            player_id=pid,
            session_id=session_id,
            character_id=character_id,
            joined_at=now,
            is_connected=True,
            is_keeper=is_keeper,
            name=name,
        )

    def submit_intent(
        self, session_id: SessionId, round_number: int, player_id: PlayerId, intent: str
    ) -> None:
        """Record one private intent; repeat submissions are idempotent, not edits."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO pending_intents VALUES (?, ?, ?, ?)",
                (str(session_id), round_number, str(player_id), intent),
            )

    def pending_intents(self, session_id: SessionId, round_number: int) -> dict[PlayerId, str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT player_id, intent FROM pending_intents "
                "WHERE session_id = ? AND round_number = ?",
                (str(session_id), round_number),
            ).fetchall()
        return {PlayerId(row["player_id"]): row["intent"] for row in rows}

    def clear_intents(self, session_id: SessionId, round_number: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM pending_intents WHERE session_id = ? AND round_number = ?",
                (str(session_id), round_number),
            )

    def remove_player(self, session_id: SessionId, player_id: PlayerId) -> bool:
        """Remove a player from a session."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM session_players WHERE session_id = ? AND player_id = ?",
                (str(session_id), str(player_id)),
            )
            return cursor.rowcount > 0

    def assign_character(
        self,
        session_id: SessionId,
        player_id: PlayerId,
        character_id: CharacterId,
    ) -> bool:
        """Assign a character to a player."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE session_players SET character_id = ? "
                "WHERE session_id = ? AND player_id = ?",
                (str(character_id), str(session_id), str(player_id)),
            )
            return cursor.rowcount > 0

    def unassign_character(self, session_id: SessionId, player_id: PlayerId) -> bool:
        """Unassign character from player."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE session_players SET character_id = NULL "
                "WHERE session_id = ? AND player_id = ?",
                (str(session_id), str(player_id)),
            )
            return cursor.rowcount > 0

    def get_player(self, session_id: SessionId, player_id: PlayerId) -> PlayerSessionInfo | None:
        """Get player info."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT * FROM session_players WHERE session_id = ? AND player_id = ?",
                (str(session_id), str(player_id)),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_player(row)

    def get_players(self, session_id: SessionId) -> list[PlayerSessionInfo]:
        """Get all players in a session."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT * FROM session_players WHERE session_id = ? ORDER BY joined_at, rowid",
                (str(session_id),),
            )
            return [self._row_to_player(row) for row in cursor.fetchall()]

    def get_player_by_character(
        self, session_id: SessionId, character_id: CharacterId
    ) -> PlayerSessionInfo | None:
        """Find player by character ID."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT * FROM session_players WHERE session_id = ? AND character_id = ?",
                (str(session_id), str(character_id)),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_player(row)

    def get_player_character_map(self, session_id: SessionId) -> dict[PlayerId, CharacterId]:
        """Get player -> character mapping for a session."""
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT player_id, character_id FROM session_players WHERE session_id = ? "
                "AND character_id IS NOT NULL",
                (str(session_id),),
            )
            return {
                PlayerId(row["player_id"]): CharacterId(row["character_id"])
                for row in cursor.fetchall()
            }

    def set_player_connected(
        self, session_id: SessionId, player_id: PlayerId, connected: bool
    ) -> bool:
        """Update player connection status."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE session_players SET is_connected = ? "
                "WHERE session_id = ? AND player_id = ?",
                (int(connected), str(session_id), str(player_id)),
            )
            return cursor.rowcount > 0

    # =========================================================================
    # Game State Integration (delegates to EventStore)
    # =========================================================================

    def save_game_state(self, state: GameState, *, snapshot: bool = True) -> None:
        """Save metadata and optionally persist an explicit state snapshot."""
        if self.config.event_store:
            if snapshot:
                self.config.event_store.save_snapshot(
                    state.session_id,
                    state.round_number,
                    state,
                )
            # Update session metadata
            updates: dict[str, Any] = {
                "current_round": state.round_number,
                "current_night": state.night,
                "is_active": state.is_active,
            }
            if not state.is_active:
                updates["status"] = "completed"
            elif state.round_number > 0:
                updates["status"] = "active"
            self.update_session(state.session_id, **updates)

    def load_game_state(self, session_id: SessionId) -> GameState | None:
        """Load game state via EventStore (replay)."""
        if self.config.event_store:
            return self.config.event_store.replay_session(session_id)
        return None

    def save_events(self, events: list[Any]) -> None:
        """Save events via EventStore."""
        if self.config.event_store:
            self.config.event_store.save_events(events)

    def get_event_store(self) -> EventStore:
        """Get the underlying EventStore."""
        if self.config.event_store is None:
            raise RuntimeError("EventStore not initialized")
        return self.config.event_store

    # =========================================================================
    # Helpers
    # =========================================================================

    def _row_to_metadata(self, row: sqlite3.Row) -> SessionMetadata:
        players = self.get_players(SessionId(row["session_id"]))
        return SessionMetadata(
            session_id=SessionId(row["session_id"]),
            scenario_id=row["scenario_id"],
            name=row["name"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            is_active=bool(row["is_active"]),
            current_round=row["current_round"],
            current_night=row["current_night"],
            max_players=row["max_players"],
            player_count=len(players),
            status=row["status"],
        )

    def _row_to_player(self, row: sqlite3.Row) -> PlayerSessionInfo:
        return PlayerSessionInfo(
            player_id=PlayerId(row["player_id"]),
            session_id=SessionId(row["session_id"]),
            character_id=CharacterId(row["character_id"]) if row["character_id"] else None,
            joined_at=datetime.fromisoformat(row["joined_at"]),
            is_connected=bool(row["is_connected"]),
            is_keeper=bool(row["is_keeper"]),
            name=row["name"],
        )


def create_session_store(
    db_path: Path | str,
    event_store: EventStore | None = None,
    event_store_config: EventStoreConfig | None = None,
) -> SessionStore:
    """Factory function to create SessionStore."""
    return SessionStore(
        SessionStoreConfig(
            db_path=db_path,
            event_store=event_store,
            event_store_config=event_store_config,
        )
    )
