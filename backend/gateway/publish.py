"""WebSocket fan-out for the Nightshift gateway.

Publishes narration payloads to connected players.
M1: Stub that logs to console. Real WebSocket implementation deferred.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from ..engine.models import SessionId, CharacterId, PlayerId
from .narration import NarrationPayload, CharacterNarration

logger = logging.getLogger(__name__)


class WebSocketManager:
    """
    Manages WebSocket connections for a session.
    
    M1: Stub implementation that logs to console.
    Real WebSocket implementation will be added in M2+.
    """

    def __init__(self):
        # In M2+, this will hold active WebSocket connections
        # session_id -> {player_id: websocket}
        self._connections: dict[SessionId, dict[PlayerId, object]] = {}
        # Character to player mapping
        self._character_to_player: dict[SessionId, dict[CharacterId, PlayerId]] = {}

    def register_connection(
        self,
        session_id: SessionId,
        player_id: PlayerId,
        websocket: object,
        character_id: Optional[CharacterId] = None,
    ) -> None:
        """Register a WebSocket connection for a player."""
        if session_id not in self._connections:
            self._connections[session_id] = {}
        self._connections[session_id][player_id] = websocket
        
        if character_id:
            if session_id not in self._character_to_player:
                self._character_to_player[session_id] = {}
            self._character_to_player[session_id][character_id] = player_id
        
        logger.info(f"WebSocket registered: session={session_id}, player={player_id}, character={character_id}")

    def unregister_connection(self, session_id: SessionId, player_id: PlayerId) -> None:
        """Unregister a WebSocket connection."""
        if session_id in self._connections:
            self._connections[session_id].pop(player_id, None)
            if not self._connections[session_id]:
                del self._connections[session_id]
        
        logger.info(f"WebSocket unregistered: session={session_id}, player={player_id}")

    def get_player_for_character(
        self,
        session_id: SessionId,
        character_id: CharacterId,
    ) -> Optional[PlayerId]:
        """Get the player ID for a character."""
        if session_id in self._character_to_player:
            return self._character_to_player[session_id].get(character_id)
        return None

    def get_connections(self, session_id: SessionId) -> dict[PlayerId, object]:
        """Get all connections for a session."""
        return self._connections.get(session_id, {})


# Global instance for M1 stub
_ws_manager = WebSocketManager()


def get_ws_manager() -> WebSocketManager:
    """Get the global WebSocket manager."""
    return _ws_manager


def publish_narration(narration: NarrationPayload) -> None:
    """
    Publish narration payload to all connected players.
    
    M1: Logs to console. M2+: Sends via WebSocket.
    """
    session_id = narration.session_id
    round_number = narration.round_number
    
    # Log the full narration for debugging
    logger.info(f"=== ROUND {round_number} NARRATION (session={session_id}) ===")
    logger.info(f"Keeper Summary:\n{narration.keeper_summary}")
    logger.info(f"Narrator Notes: {narration.narrator_notes}")
    logger.info(f"Total Events: {len(narration.events)}")
    
    # Log per-character narration
    for char_id, char_narration in narration.character_narrations.items():
        logger.info(f"\n--- Character {char_id} ---")
        logger.info(f"Prose: {char_narration.prose_summary}")
        logger.info(f"Events: {char_narration.event_summaries}")
        logger.info(f"Projection Keys: {list(char_narration.projection.keys())}")
    
    # M2+: Actually send via WebSocket
    # _send_via_websocket(narration)


def publish_to_character(
    session_id: SessionId,
    character_id: CharacterId,
    narration: NarrationPayload,
) -> None:
    """
    Publish narration to a specific character's player.
    
    M1: Logs to console.
    """
    logger.info(f"Publishing to character {character_id} in session {session_id}")
    char_narration = narration.character_narrations.get(character_id)
    if char_narration:
        logger.info(f"  Prose: {char_narration.prose_summary}")
        logger.info(f"  Events: {char_narration.event_summaries}")
    else:
        logger.warning(f"  No narration found for character {character_id}")


def publish_to_keeper(session_id: SessionId, narration: NarrationPayload) -> None:
    """
    Publish keeper summary to keeper agent.
    
    M1: Logs to console.
    """
    logger.info(f"Publishing keeper summary for session {session_id}:")
    logger.info(narration.keeper_summary)


def publish_to_narrator(session_id: SessionId, narration: NarrationPayload) -> None:
    """
    Publish events to narrator agent.
    
    M1: Logs to console.
    """
    logger.info(f"Publishing to narrator for session {session_id}:")
    logger.info(f"  Events to narrate: {len(narration.events)}")
    logger.info(f"  Notes: {narration.narrator_notes}")


def _send_via_websocket(narration: NarrationPayload) -> None:
    """
    Send narration via WebSocket (M2+ implementation).
    
    For each character:
    - Find their player's WebSocket
    - Send their CharacterNarration (projection + prose + event summaries)
    
    Also send keeper summary to keeper WebSocket,
    and events to narrator WebSocket.
    """
    # TODO: M2 implementation
    pass


def serialize_narration_for_client(narration: NarrationPayload, character_id: CharacterId) -> str:
    """
    Serialize a character's narration for WebSocket transmission.
    
    Returns JSON string with:
    - round_number
    - timestamp
    - prose_summary
    - event_summaries
    - projection (sanitized)
    """
    char_narration = narration.character_narrations.get(character_id)
    if not char_narration:
        return json.dumps({"error": f"No narration for character {character_id}"})
    
    payload = {
        "type": "round_narration",
        "session_id": str(narration.session_id),
        "round_number": narration.round_number,
        "timestamp": narration.timestamp,
        "prose_summary": char_narration.prose_summary,
        "event_summaries": char_narration.event_summaries,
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
        "events": [e.model_dump() if hasattr(e, 'model_dump') else str(e) for e in narration.events],
    }
    return json.dumps(payload, default=str)


def serialize_narrator_narration(narration: NarrationPayload) -> str:
    """Serialize narrator narration for WebSocket."""
    payload = {
        "type": "narrator_narration",
        "session_id": str(narration.session_id),
        "round_number": narration.round_number,
        "timestamp": narration.timestamp,
        "events": [e.model_dump() if hasattr(e, 'model_dump') else str(e) for e in narration.events],
        "notes": narration.narrator_notes,
    }
    return json.dumps(payload, default=str)