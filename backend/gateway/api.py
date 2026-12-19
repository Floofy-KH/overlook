"""Session lobby and private per-player simultaneous round submissions."""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.agents.narrator.narrator import Narrator
from backend.agents.voices.voices import NPCVoices
from backend.engine.models import PlayerId, SessionId
from backend.engine.projections import build_projection
from backend.gateway.persistence import SessionStore
from backend.gateway.rounds import run_round_async


class IntentRequest(BaseModel):
    player_id: str
    intent: str = Field(min_length=1, max_length=2000)


def create_app(
    session_store: SessionStore,
    keeper: LLMKeeper,
    voices: NPCVoices | None = None,
    narrator: Narrator | None = None,
) -> FastAPI:
    app = FastAPI(title="Overlook Gateway", version="0.1.0")
    locks: dict[SessionId, asyncio.Lock] = {}

    @app.get("/sessions")
    async def list_sessions() -> list[dict]:
        return [
            {
                "session_id": str(s.session_id),
                "name": s.name,
                "scenario_id": s.scenario_id,
                "max_players": s.max_players,
                "player_count": s.player_count,
                "status": s.status,
                "is_active": s.is_active,
            }
            for s in session_store.list_sessions()
        ]

    @app.get("/sessions/{session_id}")
    async def session_detail(session_id: str) -> dict:
        sid = SessionId(session_id)
        session = session_store.get_session(sid)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        state = session_store.load_game_state(sid)
        round_number = session.current_round + 1
        submitted = (
            session_store.pending_intents(sid, round_number) if session.status == "active" else {}
        )
        players = [p for p in session_store.get_players(sid) if not p.is_keeper]
        return {
            "session_id": session_id,
            "status": session.status,
            "round_number": round_number,
            "max_players": session.max_players,
            "players": [
                {
                    "player_id": str(p.player_id),
                    "name": p.name,
                    "character_id": str(p.character_id) if p.character_id else None,
                    "character_name": state.characters[p.character_id].name
                    if (
                        state is not None
                        and p.character_id is not None
                        and p.character_id in state.characters
                    )
                    else "",
                    "submitted": p.player_id in submitted,
                }
                for p in players
            ],
        }

    @app.post("/sessions/{session_id}/start")
    async def start_session(session_id: str, player_id: str) -> dict:
        sid = SessionId(session_id)
        players = [p for p in session_store.get_players(sid) if not p.is_keeper]
        if not players or players[0].player_id != PlayerId(player_id):
            raise HTTPException(status_code=403, detail="Only the first player may start")
        if not session_store.start_session(sid):
            raise HTTPException(status_code=409, detail="Session cannot be started")
        return await session_detail(session_id)

    @app.post("/sessions/{session_id}/rounds/{round_number}/intents")
    async def submit_player_intent(
        session_id: str, round_number: int, request: IntentRequest
    ) -> dict:
        sid = SessionId(session_id)
        async with locks.setdefault(sid, asyncio.Lock()):
            session = session_store.get_session(sid)
            if session is None:
                raise HTTPException(status_code=404, detail="Session not found")
            if session.status != "active" or not session.is_active:
                raise HTTPException(status_code=409, detail="Session is not active")
            if round_number != session.current_round + 1:
                raise HTTPException(status_code=409, detail="Wrong round; refresh session status")
            participants = {
                p.player_id: p.character_id
                for p in session_store.get_players(sid)
                if not p.is_keeper and p.character_id is not None
            }
            pid = PlayerId(request.player_id)
            if pid not in participants:
                raise HTTPException(status_code=403, detail="Player has not joined")
            if not request.intent.strip():
                raise HTTPException(status_code=422, detail="Intent must not be blank")
            session_store.submit_intent(sid, round_number, pid, request.intent)
            pending = session_store.pending_intents(sid, round_number)
            if set(pending) != set(participants):
                return {
                    "status": "waiting",
                    "round_number": round_number,
                    "submitted": len(pending),
                    "total": len(participants),
                }
            result = await run_round_async(
                sid,
                session_store,
                keeper=keeper,
                voices=voices,
                narrator=narrator,
                player_intents={participants[player]: text for player, text in pending.items()},
            )
            if not result.success or result.narration is None:
                raise HTTPException(status_code=502, detail=result.errors)
            session_store.clear_intents(sid, round_number)
            # The round-loop publishes each player's filtered narration over WebSocket.
            return {"status": "resolved", "round_number": round_number}

    @app.post("/sessions/{session_id}/rounds/{round_number}/resolve")
    async def reject_legacy_batch(session_id: str, round_number: int) -> dict:
        raise HTTPException(status_code=410, detail="Use the per-player intent endpoint")

    @app.delete("/sessions/{session_id}")
    async def delete_session_endpoint(session_id: str) -> dict:
        sid = SessionId(session_id)
        if session_store.get_session(sid) is None:
            raise HTTPException(status_code=404, detail="Session not found")
        if not session_store.delete_session(sid):
            raise HTTPException(status_code=500, detail="Failed to delete session")
        return {"session_id": session_id, "deleted": True}

    @app.get("/sessions/{session_id}/players/{player_id}/opening")
    async def opening_scene(session_id: str, player_id: str) -> dict:
        sid = SessionId(session_id)
        pid = PlayerId(player_id)
        state = session_store.load_game_state(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="Session state not found")
        if not state.is_active:
            raise HTTPException(status_code=409, detail="Session is not active")
        character_id = session_store.get_player_character_map(sid).get(pid)
        if character_id is None or character_id not in state.characters:
            raise HTTPException(status_code=403, detail="Unknown or unassigned player")
        projection = build_projection(state, character_id)
        character = state.characters[character_id]
        try:
            description = await keeper.describe_scene(projection)
        except Exception:
            description = ""
        if not description or any(marker in description for marker in "{}[]"):
            description = projection.location.get("room_description", "")
        room_name = projection.location.get("room_name", "Unknown")
        return {
            "session_id": str(sid),
            "player_id": str(pid),
            "opening": f"You're in the {room_name}. {description}".strip(),
            "visible_characters": [c.name for c in projection.visible_characters],
            "character": {
                "character_id": str(character_id),
                "name": character.name,
                "archetype": character.archetype,
                "location": room_name,
                "sanity": character.sanity,
                "max_sanity": character.max_sanity,
                "rift": max(character.rift.values(), default=0),
                "dread": projection.hotel_tension,
            },
        }

    return app
