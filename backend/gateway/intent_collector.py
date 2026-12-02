"""Intent Collector for the Nightshift gateway.

Collects ActionDraft intents from all characters for a round.
For M1 (scripted keeper), uses ScriptedKeeper (sync).
For M2 (LLM keeper), uses LLMKeeper (async).
"""

from __future__ import annotations

from ..agents.keeper.llm_keeper import KeeperProposal, LLMKeeper
from ..agents.keeper.scripted import ScriptedKeeper
from ..engine.models import (
    ActionDraft,
    CharacterId,
    GameState,
)
from ..engine.persistence import EventStore
from ..engine.projections import build_projection


class IntentCollector:
    """
    Collects action intents for a round.

    Supports either ScriptedKeeper (M1, sync) or LLMKeeper (M2, async).
    The keeper is injected at construction time.
    """

    def __init__(
        self,
        event_store: EventStore | None = None,
        keeper: ScriptedKeeper | LLMKeeper | None = None,
    ):
        self.event_store = event_store
        self._keeper = keeper or ScriptedKeeper()

    def collect_intents(
        self,
        session_id: str,
        round_number: int,
        state: GameState,
    ) -> dict[CharacterId, ActionDraft]:
        """
        Collect intents for all active characters in the session.

        Sync variant for ScriptedKeeper (M1).
        Returns a dict mapping character_id -> ActionDraft.
        """
        if isinstance(self._keeper, LLMKeeper):
            raise TypeError("LLMKeeper is async — use collect_intents_async instead.")

        intents = {}

        # Get all player characters (PCs only, not NPCs)
        for char_id in state.characters:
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

    async def collect_intents_async(
        self,
        session_id: str,
        round_number: int,
        state: GameState,
        player_intents: dict[CharacterId, str] | None = None,
    ) -> dict[CharacterId, ActionDraft]:
        """
        Collect intents for all active characters in the session.

        Async variant. LLMKeeper interprets only submitted player intents;
        characters without a submitted intent do not receive invented actions.

        Returns a dict mapping character_id -> ActionDraft.
        """
        if not isinstance(self._keeper, LLMKeeper):
            raise TypeError("ScriptedKeeper is sync — use collect_intents instead.")

        # Get all player characters (PCs only, not NPCs)
        char_ids = [char_id for char_id in state.characters if char_id not in state.npcs]

        submitted = player_intents or {}
        invalid_ids = set(submitted) - set(char_ids)
        if invalid_ids:
            raise ValueError(f"Intents submitted for non-player characters: {invalid_ids}")

        proposals: dict[CharacterId, KeeperProposal] = await self._keeper.interpret_intents(
            state,
            submitted,
        )

        intents: dict[CharacterId, ActionDraft] = {}
        for char_id, proposal in proposals.items():
            intents[char_id] = proposal.action_draft

        return intents


def collect_intents(
    session_id: str,
    round_number: int,
    state: GameState,
    event_store: EventStore | None = None,
    keeper: ScriptedKeeper | LLMKeeper | None = None,
) -> dict[CharacterId, ActionDraft]:
    """
    Convenience function to collect intents for a round.

    This is the main entry point used by RoundLoop (M1 sync path).

    For the async LLM path, create an IntentCollector directly and call
    collect_intents_async.
    """
    collector = IntentCollector(event_store=event_store, keeper=keeper)
    return collector.collect_intents(session_id, round_number, state)
