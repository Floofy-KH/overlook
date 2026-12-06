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
        self._pending_messages: dict[SessionId, dict[PlayerId, list[str]]] = {}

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
            self.register_character(session_id, player_id, character_id)

        logger.info(
            "WebSocket registered: session=%s, player=%s, character=%s",
            session_id,
            player_id,
            character_id,
        )

    def register_character(
        self, session_id: SessionId, player_id: PlayerId, character_id: CharacterId
    ) -> None:
        """Remember player routing even while their WebSocket is disconnected."""
        self._character_to_player.setdefault(session_id, {})[character_id] = player_id

    def unregister_connection(
        self, session_id: SessionId, player_id: PlayerId, websocket: Any | None = None
    ) -> None:
        """Unregister a socket only if it is still the player's current connection."""
        connections = self._connections.get(session_id)
        is_current = connections is not None and (
            websocket is None or connections.get(player_id) is websocket
        )
        if connections is not None and is_current:
            connections.pop(player_id, None)
            if not connections:
                del self._connections[session_id]
        logger.info("WebSocket unregistered: session=%s, player=%s", session_id, player_id)

    async def flush_pending(self, session_id: SessionId, player_id: PlayerId) -> None:
        """Deliver buffered messages after a player reconnects."""
        messages = self._pending_messages.get(session_id, {}).pop(player_id, [])
        for index, message in enumerate(messages):
            if not await self._send_now(session_id, player_id, message):
                pending = self._pending_messages.setdefault(session_id, {}).setdefault(
                    player_id, []
                )
                pending[:0] = messages[index:]
                return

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
        if await self._send_now(session_id, player_id, message):
            return True
        self._queue_message(session_id, player_id, message)
        return False

    async def _send_now(self, session_id: SessionId, player_id: PlayerId, message: str) -> bool:
        websocket = self._connections.get(session_id, {}).get(player_id)
        if websocket is None:
            return False
        try:
            import asyncio

            send = getattr(websocket, "send_text", None)
            if send is None:
                logger.warning(
                    "WebSocket for session=%s player=%s has no send_text",
                    session_id,
                    player_id,
                )
                return False
            await asyncio.wait_for(send(message), timeout=5.0)
            return True
        except Exception as exc:  # noqa: BLE001 — dead client must not kill the round
            logger.warning("Failed to send to session=%s player=%s: %s", session_id, player_id, exc)
            return False

    def _queue_message(self, session_id: SessionId, player_id: PlayerId, message: str) -> None:
        pending = self._pending_messages.setdefault(session_id, {}).setdefault(player_id, [])
        if len(pending) >= 100:
            logger.error(
                "Pending narration queue full; dropping oldest message for session=%s player=%s",
                session_id,
                player_id,
            )
            pending.pop(0)
        pending.append(message)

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


async def publish_narration_async(narration: NarrationPayload) -> None:
    """Await narration delivery so round resolution includes fan-out completion."""
    import asyncio

    session_id = narration.session_id
    round_number = narration.round_number
    logger.info("=== ROUND %s NARRATION (session=%s) ===", round_number, session_id)
    logger.info("Keeper Summary:\n%s", narration.keeper_summary)
    logger.info("Narrator Notes: %s", narration.narrator_notes)
    logger.info("Total Events: %s", len(narration.events))
    ws_manager = get_ws_manager()

    async def send_character_narration(character_id: CharacterId) -> None:
        player_id = ws_manager.get_player_for_character(session_id, character_id)
        if player_id is None:
            logger.warning(
                "Cannot route round %s narration: no player mapped to character %s in session %s",
                round_number,
                character_id,
                session_id,
            )
            return
        sent = await ws_manager.send_to_player(
            session_id,
            player_id,
            serialize_narration_for_client(narration, character_id),
        )
        logger.info(
            "Round %s narration %s for session=%s player=%s (character=%s)",
            round_number,
            "sent" if sent else "queued for reconnect",
            session_id,
            player_id,
            character_id,
        )

    # Deliver concurrently so a stalled socket cannot delay other players.
    await asyncio.gather(
        *(send_character_narration(char_id) for char_id in narration.character_narrations)
    )
    await ws_manager.send_to_player(
        session_id, PlayerId("keeper"), serialize_keeper_narration(narration)
    )
    await ws_manager.send_to_player(
        session_id, PlayerId("narrator"), serialize_narrator_narration(narration)
    )


def publish_narration(narration: NarrationPayload) -> None:
    """Sync wrapper retained for the legacy synchronous round loop."""
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(publish_narration_async(narration))
    else:
        asyncio.ensure_future(publish_narration_async(narration))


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
