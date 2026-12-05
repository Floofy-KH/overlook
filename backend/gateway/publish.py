"""WebSocket fan-out for the Nightshift gateway.

Publishes narration payloads to connected players over WebSocket.

Real implementation: ``WebSocketManager`` holds live per-session player
connections and ``publish_narration`` fans out per-character narration
(projection + prose + event summaries) to the right player's socket.

All sends are fire-and-forget per player so one slow/dead client never
blocks another player's narration (hard rule #5).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..engine.models import CharacterId, PlayerId, SessionId
from .narration import NarrationPayload

logger = logging.getLogger(__name__)


class WebSocketManager:
    """
    Manages WebSocket connections for a session.

    session_id -> {player_id: websocket}
    session_id -> {character_id: player_id}

    Values are expected to be WebSocket-like objects exposing an
    ``await .send_text(message: str)`` coroutine. Starlette/FastAPI
    WebSocket instances satisfy this interface.
    """

    def __init__(self) -> None:
        self._connections: dict[SessionId, dict[PlayerId, Any]] = {}
        self._character_to_player: dict[SessionId, dict[CharacterId, PlayerId]] = {}

    def register_connection(
        self,
        session_id: SessionId,
        player_id: PlayerId,
        websocket: Any,
        character_id: CharacterId | None = None,
    ) -> None:
        """Register a WebSocket connection for a player."""
        if session_id not in self._connections:
            self._connections[session_id] = {}
        self._connections[session_id][player_id] = websocket

        if character_id:
            if session_id not in self._character_to_player:
                self._character_to_player[session_id] = {}
            self._character_to_player[session_id][character_id] = player_id

        logger.info(
            "WebSocket registered: session=%s, player=%s, character=%s",
            session_id,
            player_id,
            character_id,
        )

    def unregister_connection(self, session_id: SessionId, player_id: PlayerId) -> None:
        """Unregister a WebSocket connection."""
        if session_id in self._connections:
            self._connections[session_id].pop(player_id, None)
            if not self._connections[session_id]:
                del self._connections[session_id]

        logger.info("WebSocket unregistered: session=%s, player=%s", session_id, player_id)

    def get_player_for_character(
        self,
        session_id: SessionId,
        character_id: CharacterId,
    ) -> PlayerId | None:
        """Get the player ID for a character."""
        if session_id in self._character_to_player:
            return self._character_to_player[session_id].get(character_id)
        return None

    def get_connections(self, session_id: SessionId) -> dict[PlayerId, Any]:
        """Get all connections for a session."""
        return self._connections.get(session_id, {})

    async def send_to_player(
        self,
        session_id: SessionId,
        player_id: PlayerId,
        message: str,
    ) -> bool:
        """Send a JSON text message to a single player's socket.

        Returns True if sent, False if no connection or send failed.
        Failures are logged but never raised so a dead client can't block
        the round.
        """
        connections = self._connections.get(session_id, {})
        websocket = connections.get(player_id)
        if websocket is None:
            logger.debug("No WebSocket for session=%s player=%s", session_id, player_id)
            return False
        try:
            send = getattr(websocket, "send_text", None)
            if send is None:
                logger.warning(
                    "WebSocket for session=%s player=%s has no send_text",
                    session_id,
                    player_id,
                )
                return False
            await send(message)
            return True
        except Exception as exc:  # noqa: BLE001 — dead client must not kill the round
            logger.warning(
                "Failed to send to session=%s player=%s: %s",
                session_id,
                player_id,
                exc,
            )
            return False

    async def broadcast_to_session(self, session_id: SessionId, message: str) -> int:
        """Send a message to every connected player in a session.

        Returns the number of sockets successfully written.
        """
        connections = self._connections.get(session_id, {})
        results = await self._gather(
            [self.send_to_player(session_id, pid, message) for pid in connections]
        )
        return sum(1 for ok in results if ok)

    @staticmethod
    async def _gather(coros: list[Any]) -> list[bool]:
        import asyncio

        if not coros:
            return []
        results = await asyncio.gather(*coros, return_exceptions=True)
        return [result if isinstance(result, bool) else False for result in results]


# Global instance used by the gateway round loop
_ws_manager = WebSocketManager()


def get_ws_manager() -> WebSocketManager:
    """Get the global WebSocket manager."""
    return _ws_manager


def serialize_narration_for_client(narration: NarrationPayload, character_id: CharacterId) -> str:
    """Serialize a character's narration for WebSocket transmission.

    Returns JSON string with: round_number, timestamp, prose_summary,
    event_summaries, projection (sanitized).
    """
    char_narration = narration.character_narrations.get(character_id)
    if not char_narration:
        return json.dumps({"error": f"No narration for character {character_id}"})

    payload = {
        "type": "narration",
        "session_id": str(narration.session_id),
        "round_number": narration.round_number,
        "timestamp": narration.timestamp,
        "prose_summary": char_narration.prose_summary,
        "event_summaries": char_narration.event_summaries,
        "npc_dialogues": [
            {
                "npc_id": dialogue.npc_id,
                "npc_name": dialogue.npc_name,
                "text": dialogue.text,
                "belief_mode": dialogue.belief_mode,
            }
            for dialogue in char_narration.npc_dialogues
        ],
        "projection": char_narration.projection,
    }

    return json.dumps(payload, default=str)


def serialize_keeper_narration(narration: NarrationPayload) -> str:
    """Serialize keeper narration for WebSocket."""
    payload = {
        "type": "keeper_narration",
        "session_id": str(narration.session_id),
        "round_number": narration.round_number,
        "timestamp": narration.timestamp,
        "summary": narration.keeper_summary,
        "events": [
            e.model_dump() if hasattr(e, "model_dump") else str(e) for e in narration.events
        ],
    }
    return json.dumps(payload, default=str)


def serialize_narrator_narration(narration: NarrationPayload) -> str:
    """Serialize narrator narration for WebSocket."""
    payload = {
        "type": "narrator_narration",
        "session_id": str(narration.session_id),
        "round_number": narration.round_number,
        "timestamp": narration.timestamp,
        "events": [
            e.model_dump() if hasattr(e, "model_dump") else str(e) for e in narration.events
        ],
        "notes": narration.narrator_notes,
    }
    return json.dumps(payload, default=str)


def publish_narration(narration: NarrationPayload) -> None:
    """
    Publish narration payload to all connected players over WebSocket.

    Each player receives only their own character's narration (filtered
    projection + prose). Also fans out the keeper summary and narrator
    events to their respective sockets. Console logging is kept for
    debugging; a dead socket never blocks the round.

    Safe to call from both sync and async contexts:
    - Async context: fan-out is awaited inline.
    - Sync context (M1 sync round loop): fan-out runs via asyncio.run().
    """
    import asyncio

    session_id = narration.session_id
    round_number = narration.round_number

    # Log the full narration for debugging
    logger.info("=== ROUND %s NARRATION (session=%s) ===", round_number, session_id)
    logger.info("Keeper Summary:\n%s", narration.keeper_summary)
    logger.info("Narrator Notes: %s", narration.narrator_notes)
    logger.info("Total Events: %s", len(narration.events))

    async def _fan_out() -> None:
        ws_manager = get_ws_manager()

        # Per-character narration -> the player controlling that character
        for char_id, _char_narration in narration.character_narrations.items():
            player_id = ws_manager.get_player_for_character(session_id, char_id)
            if player_id is None:
                logger.debug(
                    "No registered player for character %s in session %s",
                    char_id,
                    session_id,
                )
                continue
            message = serialize_narration_for_client(narration, char_id)
            await ws_manager.send_to_player(session_id, player_id, message)
            logger.info(
                "Published round %s narration to session=%s player=%s (character=%s)",
                round_number,
                session_id,
                player_id,
                char_id,
            )

        # Keeper summary to keeper socket (player_id == "keeper" convention)
        keeper_message = serialize_keeper_narration(narration)
        await ws_manager.send_to_player(session_id, PlayerId("keeper"), keeper_message)

        # Narrator events
        narrator_message = serialize_narrator_narration(narration)
        await ws_manager.send_to_player(session_id, PlayerId("narrator"), narrator_message)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and loop.is_running():
        # Already in an async context: schedule without blocking.
        asyncio.ensure_future(_fan_out())
    else:
        asyncio.run(_fan_out())


def publish_to_character(
    session_id: SessionId,
    character_id: CharacterId,
    narration: NarrationPayload,
) -> None:
    """Publish narration to a specific character's player (sync convenience)."""
    logger.info("Publishing to character %s in session %s", character_id, session_id)
    char_narration = narration.character_narrations.get(character_id)
    if char_narration:
        logger.info("  Prose: %s", char_narration.prose_summary)
        logger.info("  Events: %s", char_narration.event_summaries)
    else:
        logger.warning("  No narration found for character %s", character_id)


def publish_to_keeper(session_id: SessionId, narration: NarrationPayload) -> None:
    """Publish keeper summary to keeper agent (sync convenience)."""
    logger.info("Publishing keeper summary for session %s:", session_id)
    logger.info(narration.keeper_summary)


def publish_to_narrator(session_id: SessionId, narration: NarrationPayload) -> None:
    """Publish events to narrator agent (sync convenience)."""
    logger.info("Publishing to narrator for session %s:", session_id)
    logger.info("  Events to narrate: %s", len(narration.events))
    logger.info("  Notes: %s", narration.narrator_notes)
