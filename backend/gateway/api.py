"""FastAPI routes for player intent submission and round resolution.

The current API accepts a complete round's simultaneous player inputs as one
request. Authentication is intentionally not implemented yet; supplied player
IDs are checked against session membership but must be bound to real auth before
this API is exposed outside a trusted development environment.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.engine.models import CharacterId, PlayerId, SessionId
from backend.engine.projections import build_projection
from backend.gateway.persistence import SessionStore
from backend.gateway.rounds import run_round_async


class ResolveRoundRequest(BaseModel):
    """Player-authored intents, keyed by each submitting player's ID."""

    intents: dict[str, str] = Field(min_length=1, max_length=4)

    @field_validator("intents")
    @classmethod
    def validate_intent_lengths(cls, value: dict[str, str]) -> dict[str, str]:
        if any(len(text) > 2000 for text in value.values()):
            raise ValueError("Each player intent must be at most 2000 characters")
        return value


def create_app(session_store: SessionStore, keeper: LLMKeeper) -> FastAPI:
    """Create the gateway API using the application's configured stores/agent."""
    app = FastAPI(title="Overlook Gateway", version="0.1.0")

    @app.get("/sessions")
    async def list_sessions() -> list[dict]:
        """List all sessions for the lobby."""
        sessions = session_store.list_sessions()
        return [
            {
                "session_id": str(s.session_id),
                "name": s.name,
                "scenario_id": s.scenario_id,
                "max_players": s.max_players,
                "is_active": s.is_active,
            }
            for s in sessions
        ]

    @app.delete("/sessions/{session_id}")
    async def delete_session_endpoint(session_id: str) -> dict:
        """Delete a session and all associated data."""
        sid = SessionId(session_id)
        if session_store.get_session(sid) is None:
            raise HTTPException(status_code=404, detail="Session not found")
        ok = session_store.delete_session(sid)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to delete session")
        return {"session_id": session_id, "deleted": True}

    @app.get("/sessions/{session_id}/players/{player_id}/opening")
    async def opening_scene(session_id: str, player_id: str) -> dict:
        """Return only this player's scene; production auth must bind player_id."""
        sid = SessionId(session_id)
        pid = PlayerId(player_id)
        state = session_store.load_game_state(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="Session state not found")
        if not state.is_active:
            raise HTTPException(status_code=409, detail="Session is not active")
        player_map = session_store.get_player_character_map(sid)
        character_id = player_map.get(pid)
        if character_id is None or character_id not in state.characters:
            raise HTTPException(status_code=403, detail="Unknown or unassigned player")

        projection = build_projection(state, character_id)
        character = state.characters[character_id]
        try:
            description = await keeper.describe_scene(projection)
        except Exception:
            description = ""
        if not description:
            description = projection.location.get("room_description", "")
        room_name = projection.location.get("room_name", "Unknown")
        opening = f"You're in the {room_name}. {description}".strip()
        return {
            "session_id": str(sid),
            "player_id": str(pid),
            "opening": opening,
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

    @app.post("/sessions/{session_id}/rounds/{round_number}/resolve")
    async def resolve_player_round(
        session_id: str,
        round_number: int,
        request: ResolveRoundRequest,
    ) -> dict:
        sid = SessionId(session_id)
        state = session_store.load_game_state(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="Session state not found")
        if not state.is_active:
            raise HTTPException(status_code=409, detail="Session is not active")
        expected_round = state.round_number + 1
        if round_number != expected_round:
            raise HTTPException(
                status_code=409,
                detail=f"Expected round {expected_round}, got {round_number}",
            )

        player_map = session_store.get_player_character_map(sid)
        supplied_player_ids = {PlayerId(player_id) for player_id in request.intents}
        unknown_players = supplied_player_ids - player_map.keys()
        if unknown_players:
            raise HTTPException(status_code=403, detail="Unknown or unassigned player")

        assigned = {
            player.player_id: player.character_id
            for player in session_store.get_players(sid)
            if player.character_id is not None and not player.is_keeper
        }
        if not supplied_player_ids.issubset(assigned):
            raise HTTPException(
                status_code=403,
                detail="Intent submitted by a player who has not joined this session",
            )

        if any(not text.strip() for text in request.intents.values()):
            raise HTTPException(status_code=422, detail="Player intents must not be blank")

        character_intents: dict[CharacterId, str] = {
            assigned[PlayerId(player_id)]: text for player_id, text in request.intents.items()
        }
        result = await run_round_async(
            sid,
            session_store,
            keeper=keeper,
            player_intents=character_intents,
        )
        if not result.success or result.narration is None:
            raise HTTPException(status_code=502, detail=result.errors)

        return {
            "session_id": str(result.session_id),
            "round_number": result.round_number,
            "success": result.success,
            "events_generated": result.events_generated,
            "keeper_summary": result.narration.keeper_summary,
            "characters": {
                str(character_id): {
                    "prose_summary": narration.prose_summary,
                    "event_summaries": narration.event_summaries,
                    "npc_dialogues": [
                        {
                            "npc_id": dialogue.npc_id,
                            "npc_name": dialogue.npc_name,
                            "text": dialogue.text,
                            "belief_mode": dialogue.belief_mode,
                        }
                        for dialogue in narration.npc_dialogues
                    ],
                }
                for character_id, narration in result.narration.character_narrations.items()
                if character_id in character_intents
            },
            "llm_stats": keeper.stats,
        }

    return app
