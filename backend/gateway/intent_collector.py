"""Intent Collector for the Nightshift gateway.

Collects ActionDraft intents from all characters for a round.
For M1 (scripted keeper), uses ScriptedKeeper to generate deterministic
ActionDrafts for each PC based on policy evaluation.
"""

from __future__ import annotations

from typing import Optional

from ..engine.models import (
    GameState,
    CharacterId,
    ActionDraft,
)
from ..engine.projections import build_projection
from ..engine.persistence import EventStore
from ..agents.keeper.scripted import ScriptedKeeper


class IntentCollector:
    """
    Collects action intents for a round.
    
    For M1, uses ScriptedKeeper to generate deterministic
    ActionDrafts for each player character.
    """

    def __init__(self, event_store: Optional[EventStore] = None):
        self.event_store = event_store
        self._keeper = ScriptedKeeper()

    def collect_intents(
        self,
        session_id: str,
        round_number: int,
        state: GameState,
    ) -> dict[CharacterId, ActionDraft]:
        """
        Collect intents for all active characters in the session.
        
        Returns a dict mapping character_id -> ActionDraft.
        For M1, generates scripted actions via ScriptedKeeper.
        """
        intents = {}

        # Get all player characters (PCs only, not NPCs)
        for char_id, character in state.characters.items():
            # Skip NPCs - they're handled by hotel actor
            if char_id in state.npcs:
                continue

            # Build projection for this character (sanitized view, no knowledge leaks)
            projection = build_projection(state, char_id)
            
            # Generate scripted intent using ScriptedKeeper
            intent = self._keeper.resolve_intent(projection, state)
            if intent:
                intents[char_id] = intent

        return intents


def collect_intents(
    session_id: str,
    round_number: int,
    state: GameState,
    event_store: Optional[EventStore] = None,
) -> dict[CharacterId, ActionDraft]:
    """
    Convenience function to collect intents for a round.
    
    This is the main entry point used by RoundLoop.
    """
    collector = IntentCollector(event_store=event_store)
    return collector.collect_intents(session_id, round_number, state)