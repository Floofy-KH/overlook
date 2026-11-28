"""ScriptedKeeper class for the Nightshift engine.

Deterministic, pure-Python keeper that generates ActionDrafts from
CharacterProjections without any LLM calls. Used for M1 baseline and testing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from backend.engine.models import (
    CharacterId,
    GameState,
    ActionDraft,
    ActionType,
)
from backend.engine.projections import CharacterProjection, build_projection
from backend.agents.keeper.policy import (
    resolve_intent,
    decide_action,
    ActionContext,
    build_action_context,
    create_move_action,
    create_examine_action,
    create_talk_action,
    create_use_action,
    create_shout_action,
    create_phone_action,
    create_share_action,
    create_hotel_action,
)


@dataclass(frozen=True, slots=True)
class ScriptedKeeperConfig:
    """Configuration for ScriptedKeeper behavior."""
    
    # Safety threshold - sanity below this triggers safety-seeking behavior
    safety_sanity_threshold: int = 30
    
    # Rift threshold - rift above this (DISTANT/HOSTILE) triggers reconciliation
    rift_reconciliation_threshold: int = 50  # Corresponds to RiftLevel.DISTANT (60-80)
    
    # Whether to enable rift reduction behavior
    enable_rift_reduction: bool = True
    
    # Whether to enable safety-seeking behavior
    enable_safety_seeking: bool = True
    
    # Deterministic seed salt (for testing different deterministic behaviors)
    deterministic_salt: str = "scripted_keeper_v1"


class ScriptedKeeper:
    """
    Scripted Keeper that generates deterministic ActionDrafts for characters.
    
    No LLM calls - pure Python policy evaluation. Same projection always yields
    same ActionDraft (deterministic tiebreaking via hash of projection state).
    
    Policy priority order:
    1. NPC Communication - if NPC in same room, TALK to them
    2. Safety - if sanity < threshold, MOVE to safe room
    3. Rift Reduction - if rift with ally > threshold and in same room, TALK to reconcile
    4. Investigation - EXAMINE props with lore, MOVE to adjacent unexplored rooms
    5. Rest - EXAMINE current room (observe/rest)
    
    Handles all action types: Move, Investigate, Communicate, UseItem, Rest, HotelAction
    """
    
    def __init__(self, config: Optional[ScriptedKeeperConfig] = None):
        self.config = config or ScriptedKeeperConfig()
    
    def resolve_intent(
        self,
        projection: CharacterProjection,
        scenario: Optional[GameState] = None,
    ) -> ActionDraft:
        """
        Resolve a CharacterProjection into an ActionDraft.
        
        Args:
            projection: Sanitized view of game state for the character
            scenario: Optional full game state (not used in M1, reserved for future)
            
        Returns:
            Deterministic ActionDraft based on policy evaluation
            
        Note: The scenario parameter is accepted for API compatibility with
        future LLM-based keepers but is not used in the scripted policy.
        """
        # The scenario parameter is intentionally unused - policy only uses projection
        # This prevents knowledge leaks (hard rule #2)
        _ = scenario
        
        return resolve_intent(projection)
    
    def resolve_intent_for_character(
        self,
        state: GameState,
        character_id: CharacterId,
    ) -> ActionDraft:
        """
        Convenience method: build projection and resolve intent in one call.
        
        Args:
            state: Full game state
            character_id: ID of character to generate action for
            
        Returns:
            ActionDraft for the character
        """
        projection = build_projection(state, character_id)
        return self.resolve_intent(projection, state)
    
    def resolve_intents_for_all(
        self,
        state: GameState,
        character_ids: list[CharacterId],
    ) -> dict[CharacterId, ActionDraft]:
        """
        Generate intents for multiple characters at once.
        
        Args:
            state: Full game state
            character_ids: List of character IDs to generate actions for
            
        Returns:
            Dict mapping character_id -> ActionDraft
        """
        intents = {}
        for char_id in character_ids:
            # Only generate for player characters (not NPCs)
            if char_id not in state.npcs:
                intents[char_id] = self.resolve_intent_for_character(state, char_id)
        return intents
    
    def decide_action_with_context(
        self,
        projection: CharacterProjection,
    ) -> tuple[int, ActionDraft, ActionContext]:
        """
        Get full decision details including priority and context.
        
        Useful for debugging and testing policy decisions.
        
        Returns:
            Tuple of (priority, ActionDraft, ActionContext)
        """
        from backend.agents.keeper.policy import decide_action, build_action_context
        
        priority, action = decide_action(projection)
        context = build_action_context(projection)
        return priority, action, context


# Backwards compatibility / convenience function
def scripted_resolve_intent(
    projection: CharacterProjection,
    scenario: Optional[GameState] = None,
) -> ActionDraft:
    """
    Module-level function for resolving intent without instantiating ScriptedKeeper.
    
    This is the function called by IntentCollector for M1.
    """
    keeper = ScriptedKeeper()
    return keeper.resolve_intent(projection, scenario)