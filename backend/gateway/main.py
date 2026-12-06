"""Nightshift gateway application entry point.

Wires together:
- session store + event store (SQLite WAL)
- LLM Keeper agent (OpenRouter)
- FastAPI app: session CRUD, intent resolution, WebSocket fan-out

Run:

    OVERLOOK_OPENAI_KEY=... .venv/Scripts/python -m backend.gateway.main

or via Uvicorn's application factory:

    OVERLOOK_OPENAI_KEY=... uvicorn backend.gateway.main:create_asgi_app --factory
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from backend.agents.keeper.llm_keeper import LLMKeeper, LLMKeeperConfig
from backend.engine.models import CharacterId, PlayerId, SessionId
from backend.engine.models.events import PlayerJoinedEvent
from backend.engine.persistence import create_event_store
from backend.gateway.api import create_app
from backend.gateway.persistence import SessionStore, create_session_store
from backend.gateway.publish import WebSocketManager, get_ws_manager
from backend.scenarios.loader import initialize_state, load_scenario


class JoinRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)


DEFAULT_DB_PATH = Path("overlook.db")
DEFAULT_SCENARIO_PATH = Path("backend/scenarios/m1_test.yaml")


def build_app(
    *,
    db_path: Path | str = DEFAULT_DB_PATH,
    scenario_path: Path | str = DEFAULT_SCENARIO_PATH,
    keeper: LLMKeeper | None = None,
) -> tuple[FastAPI, SessionStore, LLMKeeper]:
    """Build the FastAPI app with session store, event store, and keeper.

    Returns ``(app, session_store, keeper)`` for testing / inspection.
    """
    db_path = Path(db_path)
    scenario_path = Path(scenario_path)

    scenario = load_scenario(scenario_path)

    event_store = create_event_store(
        db_path=db_path,
        snapshot_interval=5,
        wal_mode=True,
    )
    session_store: SessionStore = create_session_store(
        db_path=db_path,
        event_store=event_store,
    )

    if keeper is None:
        keeper = LLMKeeper(
            config=LLMKeeperConfig(
                model=os.getenv("OVERLOOK_MODEL", "openrouter/auto"),
                max_retries=3,
            )
        )

    app = create_app(session_store=session_store, keeper=keeper)

    # Attach shared objects for the WebSocket route and dependency access.
    app.state.session_store = session_store  # type: ignore[attr-defined]
    app.state.event_store = event_store  # type: ignore[attr-defined]
    app.state.scenario = scenario  # type: ignore[attr-defined]
    app.state.ws_manager = get_ws_manager()  # type: ignore[attr-defined]

    @app.post("/sessions")
    async def create_session() -> dict[str, str | int | bool]:
        """Create a new session from the configured scenario."""
        session = session_store.create_session(
            scenario_id=scenario.scenario_id,
            name=f"Nightshift — {scenario.scenario_id}",
            max_players=len(scenario.characters),
        )
        initial_state = initialize_state(scenario, SessionId(str(session.session_id)))
        session_store.save_game_state(initial_state, snapshot=True)
        return {
            "session_id": str(session.session_id),
            "name": session.name,
            "scenario_id": session.scenario_id,
            "max_players": session.max_players,
            "is_active": session.is_active,
            "status": "waiting",
            "player_count": 0,
        }

    @app.post("/sessions/{session_id}/players/{player_id}/join")
    async def join_session(session_id: str, player_id: str, request: JoinRequest):
        """Register a player in a session (assigns them to their scenario character)."""
        sid = SessionId(session_id)
        pid = PlayerId(player_id)
        state = session_store.load_game_state(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="Session not found")

        metadata = session_store.get_session(sid)
        existing_player = session_store.get_player(sid, pid)
        if metadata is None or (metadata.status != "waiting" and existing_player is None):
            raise HTTPException(status_code=409, detail="Session is not accepting players")
        name = request.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="Player name must not be blank")
        if existing_player is not None and existing_player.name != name:
            raise HTTPException(status_code=409, detail="Player ID already belongs to another name")
        if existing_player is None and metadata.player_count >= metadata.max_players:
            raise HTTPException(status_code=409, detail="Session is full")
        character_id = existing_player.character_id if existing_player is not None else None

        if character_id is None:
            # Auto-assign a character not reserved by a scenario mapping or
            # already assigned to a joined player.
            joined_players = session_store.get_players(sid)
            joined_player_ids = {player.player_id for player in joined_players}
            assigned_characters = {
                character_id
                for player_id, character_id in state.player_character_map.items()
                if player_id in joined_player_ids
            } | {
                player.character_id for player in joined_players if player.character_id is not None
            }
            preferred = state.player_character_map.get(pid)
            choices = ([preferred] if preferred is not None else []) + list(state.characters)
            for cid in choices:
                if cid in state.characters and cid not in assigned_characters:
                    character_id = cid
                    break
            if character_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="No unassigned characters available in this session",
                )

            join_event = PlayerJoinedEvent(
                session_id=sid,
                player_id=pid,
                character_id=character_id,
                # Persist at the next round boundary so replay includes joins
                # made after a snapshot at the current round.
                round_number=state.round_number + 1,
            )
            session_store.save_events([join_event])

        if existing_player is None:
            session_store.add_player(
                sid,
                player_id=pid,
                character_id=character_id,
                is_keeper=False,
                name=name,
            )
        session_store.set_player_connected(sid, pid, True)
        ws_manager: WebSocketManager = app.state.ws_manager  # type: ignore[attr-defined]
        if character_id is not None:
            ws_manager.register_character(sid, pid, CharacterId(character_id))

        return {
            "session_id": str(sid),
            "player_id": str(pid),
            "character_id": str(character_id),
        }

    @app.websocket("/ws/sessions/{session_id}/players/{player_id}")
    async def websocket_endpoint(websocket: WebSocket, session_id: str, player_id: str):
        """WebSocket for a player: receive intents, stream narration."""
        sid = SessionId(session_id)
        pid = PlayerId(player_id)
        state = session_store.load_game_state(sid)
        if state is None:
            await websocket.close(code=4004, reason="Session not found")
            return

        # Runtime joins are persisted in the session-player table. The loaded
        # GameState map only contains scenario-defined player IDs.
        player_info = session_store.get_player(sid, pid)
        if player_info is None or player_info.character_id is None or player_info.is_keeper:
            await websocket.close(code=4003, reason="Player not assigned to this session")
            return
        character_id = player_info.character_id

        await websocket.accept()

        ws_manager: WebSocketManager = app.state.ws_manager  # type: ignore[attr-defined]
        ws_manager.register_connection(sid, pid, websocket, CharacterId(character_id))

        try:
            await ws_manager.flush_pending(sid, pid)
            while True:
                _ = await websocket.receive_text()
                # Intents are submitted via the HTTP resolve endpoint; the socket
                # stays open to stream per-player narration fan-out.
                await websocket.send_text(
                    json.dumps({"type": "ack", "round_number": state.round_number})
                )
        except WebSocketDisconnect:
            pass
        finally:
            ws_manager.unregister_connection(sid, pid, websocket)

    return app, session_store, keeper


def create_asgi_app() -> FastAPI:
    """Uvicorn factory: build the application only when the server starts."""
    return build_app()[0]


def main() -> None:
    """CLI entry point."""
    host = os.getenv("OVERLOOK_HOST", "127.0.0.1")
    port = int(os.getenv("OVERLOOK_PORT", "8000"))
    reload = os.getenv("OVERLOOK_RELOAD", "0") == "1"
    import uvicorn

    uvicorn.run(
        "backend.gateway.main:create_asgi_app",
        host=host,
        port=port,
        reload=reload,
        factory=True,
    )


if __name__ == "__main__":
    main()
