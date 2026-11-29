"""Gateway package for the Nightshift game engine.

Contains the FastAPI application, round loop driver, and WebSocket handling.
"""

from .intent_collector import IntentCollector, collect_intents
from .narration import CharacterNarration, NarrationPayload, narrate_events
from .persistence import SessionStore, SessionStoreConfig, create_session_store
from .publish import (
    WebSocketManager,
    get_ws_manager,
    publish_narration,
    publish_to_character,
    publish_to_keeper,
    publish_to_narrator,
)
from .resolution import apply_clock_ticks, apply_hotel_actions, apply_round_end, resolve_intents
from .rounds import RoundLoop, RoundResult, run_round

__all__ = [
    # Round loop
    "RoundLoop",
    "RoundResult",
    "run_round",
    # Intent collection
    "collect_intents",
    "IntentCollector",
    # Resolution
    "resolve_intents",
    "apply_hotel_actions",
    "apply_clock_ticks",
    "apply_round_end",
    # Narration
    "narrate_events",
    "NarrationPayload",
    "CharacterNarration",
    # Publish
    "WebSocketManager",
    "get_ws_manager",
    "publish_narration",
    "publish_to_character",
    "publish_to_keeper",
    "publish_to_narrator",
    # Persistence
    "SessionStore",
    "SessionStoreConfig",
    "create_session_store",
]
