"""Round Loop Driver for the Nightshift gateway.

Orchestrates the complete round lifecycle:
collect intents -> resolve -> narrate -> persist -> publish
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from ..agents.keeper.llm_keeper import LLMKeeper
from ..agents.keeper.scripted import ScriptedKeeper
from ..agents.narrator import Narrator
from ..agents.voices import NPCVoices
from ..engine.events import fold_events
from ..engine.models import (
    BeliefMode,
    CharacterId,
    GameEvent,
    GameState,
    KnowledgeSliceId,
    NPCId,
    SessionId,
)
from ..engine.models.events import TalkEvent
from ..engine.models.npc import NPC, NPCRole
from ..engine.models.projections import (
    ProjectionContext,
    ProjectionType,
    build_narrator_projection,
    build_npc_projection,
)
from ..engine.persistence import EventStore
from ..gateway.persistence import SessionStore
from .intent_collector import collect_intents
from .narration import (
    NarrationPayload,
    NPCDialogue,
    _filter_witnessed_events,
    narrate_events,
)
from .publish import (
    publish_narration,
    publish_narration_async,
    publish_to_keeper,
    publish_to_narrator,
)
from .resolution import (
    apply_hotel_actions,
    apply_round_end,
    resolve_intents,
)

logger = logging.getLogger("nightshift.gateway.rounds")


@dataclass(frozen=True, slots=True)
class RoundResult:
    """Result of a completed round."""

    session_id: SessionId
    round_number: int
    events_generated: int
    narration: NarrationPayload | None
    success: bool
    errors: list[str] = dataclass_field(default_factory=list)


class RoundLoop:
    """
    Main round loop driver.

    Orchestrates:
    1. Collect intents from all characters (scripted keeper for M1, LLM keeper for M2)
    2. Resolve intents (validate + apply in priority order)
    3. Apply hotel actor actions
    4. Apply round end and clock ticks
    5. Narrate from the completed state
    6. Persist events and state
    7. Publish to players/agents
    """

    def __init__(
        self,
        session_store: SessionStore,
        event_store: EventStore | None = None,
        keeper: ScriptedKeeper | LLMKeeper | None = None,
        voices: NPCVoices | None = None,
        narrator: Narrator | None = None,
    ):
        self.session_store = session_store
        self.event_store = event_store or session_store.get_event_store()
        self._keeper = keeper or ScriptedKeeper()
        self._voices = voices or NPCVoices()
        self._narrator = narrator or Narrator()

    def run_round(self, session_id: SessionId) -> RoundResult:
        """Execute a complete round for the given session (M1 sync path).

        Uses ScriptedKeeper (or whatever sync keeper was injected).
        Returns RoundResult with narration and status.
        """
        return self._run_round_sync(session_id)

    async def run_round_async(
        self,
        session_id: SessionId,
        player_intents: dict | None = None,
    ) -> RoundResult:
        """Execute a complete round for the given session (M2 async path).

        Uses LLMKeeper if injected; falls back to ScriptedKeeper.
        LLM calls are concurrent across characters (hard rule #5).
        Returns RoundResult with narration and status.
        """
        return await self._run_round_async_impl(session_id, player_intents or {})

    # ------------------------------------------------------------------
    # Internal implementations
    # ------------------------------------------------------------------

    def _run_round_sync(self, session_id: SessionId) -> RoundResult:
        errors = []

        try:
            state = self.session_store.load_game_state(session_id)
            if not state:
                raise ValueError(f"No game state found for session {session_id}")

            if not state.is_active:
                raise ValueError(f"Session {session_id} is not active")

            round_number = state.round_number + 1

            # 1. ROUND START EVENT
            from ..engine.models.events import RoundStartEvent
            from ..engine.models.ids import new_trace_id

            round_start_event = RoundStartEvent(
                session_id=session_id,
                trace_id=new_trace_id(),
                round_number=round_number,
            )

            all_events: list[GameEvent] = [round_start_event]
            state = fold_events((round_start_event,), state)

            # 2. COLLECT INTENTS (sync)
            intents = collect_intents(
                session_id=str(session_id),
                round_number=round_number,
                state=state,
                event_store=self.event_store,
                keeper=self._keeper if isinstance(self._keeper, ScriptedKeeper) else None,
            )

            # 3. RESOLVE INTENTS
            intent_events = resolve_intents(state, intents, keeper_fn=None)
            all_events.extend(intent_events)
            state = fold_events(tuple(intent_events), state)

            # 4. APPLY HOTEL ACTIONS
            hotel_events = apply_hotel_actions(state, round_number)
            all_events.extend(hotel_events)
            state = fold_events(tuple(hotel_events), state)

            # 5. APPLY ROUND END AND CLOCK TICKS
            actions_processed = len(
                [
                    e
                    for e in intent_events
                    if e.event_type.value
                    in (
                        "action",
                        "move",
                        "examine",
                        "talk",
                        "shout",
                        "phone",
                        "intercom",
                        "share",
                        "use",
                        "read_journal",
                    )
                ]
            )
            round_end_events = apply_round_end(state, round_number, actions_processed)
            all_events.extend(round_end_events)
            state = fold_events(tuple(round_end_events), state)

            # 7. NARRATE EVENTS
            narration = narrate_events(all_events, state, round_number)

            # 8. SELECT SNAPSHOT CADENCE
            should_snapshot = round_number == 0 or self.event_store.should_snapshot(round_number)

            # 9. PERSIST EVENTS AND STATE
            self.event_store.save_events(all_events)
            self.session_store.save_game_state(state, snapshot=should_snapshot)

            # 10. PUBLISH
            publish_narration(narration)
            publish_to_keeper(session_id, narration)
            publish_to_narrator(session_id, narration)

            return RoundResult(
                session_id=session_id,
                round_number=round_number,
                events_generated=len(all_events),
                narration=narration,
                success=True,
                errors=[],
            )

        except Exception as e:
            errors.append(str(e))
            import traceback

            logger_error = (
                f"Round loop error for session {session_id}: {e}\n{traceback.format_exc()}"
            )
            import logging

            logging.error(logger_error)

            failed_state = locals().get("state")
            return RoundResult(
                session_id=session_id,
                round_number=(
                    failed_state.round_number if isinstance(failed_state, GameState) else 0
                ),
                events_generated=0,
                narration=None,
                success=False,
                errors=errors,
            )

    async def _run_round_async_impl(
        self,
        session_id: SessionId,
        player_intents: dict,
    ) -> RoundResult:
        from ..engine.models.events import RoundStartEvent
        from ..engine.models.ids import new_trace_id

        errors = []

        try:
            state = self.session_store.load_game_state(session_id)
            if not state:
                raise ValueError(f"No game state found for session {session_id}")

            if not state.is_active:
                raise ValueError(f"Session {session_id} is not active")

            round_number = state.round_number + 1

            # 1. ROUND START EVENT
            round_start_event = RoundStartEvent(
                session_id=session_id,
                trace_id=new_trace_id(),
                round_number=round_number,
            )

            all_events: list[GameEvent] = [round_start_event]
            state = fold_events((round_start_event,), state)

            # 2. COLLECT INTENTS (async — LLM calls concurrent per character)
            from .intent_collector import IntentCollector

            collector = IntentCollector(
                event_store=self.event_store,
                keeper=self._keeper,
            )
            intents = await collector.collect_intents_async(
                session_id=str(session_id),
                round_number=round_number,
                state=state,
                player_intents=player_intents,
            )

            # A round advances only when every submitted player intent was
            # interpreted; never silently drop a player's action after an LLM error.
            if isinstance(self._keeper, LLMKeeper) and len(intents) != len(player_intents):
                errors.append("LLM Keeper failed to interpret every submitted player intent")
                return RoundResult(
                    session_id=session_id,
                    round_number=state.round_number,
                    events_generated=0,
                    narration=None,
                    success=False,
                    errors=errors,
                )

            if isinstance(self._keeper, LLMKeeper) and not intents:
                return RoundResult(
                    session_id=session_id,
                    round_number=state.round_number,
                    events_generated=0,
                    narration=None,
                    success=False,
                    errors=["No player intents were submitted; round was not advanced"],
                )

            before_projections = {}
            if isinstance(self._keeper, LLMKeeper):
                from ..engine.projections import build_projection

                before_projections = {
                    character_id: build_projection(state, character_id) for character_id in intents
                }

            # 3. RESOLVE INTENTS
            intent_events = resolve_intents(state, intents, keeper_fn=None)
            all_events.extend(intent_events)
            state = fold_events(tuple(intent_events), state)

            # 4. APPLY HOTEL ACTIONS
            hotel_events = apply_hotel_actions(state, round_number)
            all_events.extend(hotel_events)
            state = fold_events(tuple(hotel_events), state)

            # 5. APPLY ROUND END AND CLOCK TICKS
            actions_processed = len(
                [
                    e
                    for e in intent_events
                    if e.event_type.value
                    in (
                        "action",
                        "move",
                        "examine",
                        "talk",
                        "shout",
                        "phone",
                        "intercom",
                        "share",
                        "use",
                        "read_journal",
                    )
                ]
            )
            round_end_events = apply_round_end(state, round_number, actions_processed)
            all_events.extend(round_end_events)
            state = fold_events(tuple(round_end_events), state)

            # 7. NPC VOICES — answer validated player conversations with NPCs.
            #    Projections and LLM calls are concurrent; proposals are delivered
            #    only to the player character who addressed that NPC.
            voice_requests: list[tuple[NPC, CharacterId, str]] = []
            npc_by_character: dict[CharacterId, NPC] = {}
            for npc_id, npc_sheet in state.npcs.items():
                custom_data = npc_sheet.custom_data
                try:
                    npc = NPC(
                        npc_id=NPCId(str(custom_data["npc_id"])),
                        character_id=npc_sheet.character_id,
                        name=npc_sheet.name,
                        role=NPCRole(str(custom_data["role"]).lower()),
                        description="",
                        knowledge_slice_id=KnowledgeSliceId(str(custom_data["knowledge_slice"])),
                        belief_mode=BeliefMode(str(custom_data["belief_mode"]).lower()),
                        motivation=str(custom_data.get("motivation", "")),
                        fear=str(custom_data.get("fear", "")),
                    )
                except (KeyError, TypeError, ValueError):
                    logger.warning("Skipping NPC with invalid voice metadata: %s", npc_id)
                    continue
                npc_by_character[npc.character_id] = npc

            for event in intent_events:
                if not isinstance(event, TalkEvent) or not event.success:
                    continue
                speaker_id = event.actor_id
                if speaker_id is None or speaker_id not in state.characters:
                    continue
                npc = npc_by_character.get(event.target_id)
                if npc is not None:
                    voice_requests.append((npc, speaker_id, event.topic))

            voice_results: list[object] = []
            if voice_requests:
                voice_results = await asyncio.gather(
                    *(
                        self._voices.respond(
                            build_npc_projection(
                                state,
                                npc,
                                ProjectionContext(
                                    projection_type=ProjectionType.NPC,
                                    recipient_id=str(npc.npc_id),
                                    session_id=state.session_id,
                                    round_number=round_number,
                                    include_private_thoughts=False,
                                    include_hidden_truth=False,
                                    max_events=10,
                                ),
                            ),
                            player_said=player_said,
                            trace_id=str(round_start_event.trace_id),
                        )
                        for npc, _, player_said in voice_requests
                    ),
                    return_exceptions=True,
                )
            dialogue_by_character: dict[CharacterId, list[NPCDialogue]] = {}
            for (npc, speaker_id, _), result in zip(voice_requests, voice_results, strict=True):
                if isinstance(result, BaseException):
                    logger.warning("NPC voices failed for %s: %s", npc.npc_id, result)
                    continue
                dialogue = getattr(result, "dialogue", None)
                if dialogue is None:
                    logger.warning("NPC voices returned an invalid result for %s", npc.npc_id)
                    continue
                dialogue_by_character.setdefault(speaker_id, []).append(
                    NPCDialogue(
                        npc_id=str(dialogue.npc_id),
                        npc_name=dialogue.npc_name,
                        text=dialogue.text,
                        belief_mode=dialogue.belief_mode,
                    )
                )

            # 8. NARRATOR — per-player prose from resolved events, entity-scanned.
            #    Called concurrently per player character.
            narrator_prose = {}
            narrator_requests = []
            for char_id in state.characters:
                if char_id in state.npcs:
                    continue
                narrator_requests.append(
                    (
                        build_narrator_projection(
                            state,
                            char_id,
                            _filter_witnessed_events(all_events, char_id),
                            ProjectionContext(
                                projection_type=ProjectionType.NARRATOR,
                                recipient_id=str(char_id),
                                session_id=state.session_id,
                                round_number=round_number,
                                include_private_thoughts=False,
                                include_hidden_truth=False,
                                max_events=50,
                            ),
                        ),
                        new_trace_id(),
                    )
                )

            if narrator_requests:
                narrator_results = await asyncio.gather(
                    *(
                        self._narrator.narrate(proj, trace_id=trace_id)
                        for proj, trace_id in narrator_requests
                    ),
                    return_exceptions=True,
                )
                narrator_char_ids = [cid for cid in state.characters if cid not in state.npcs]
                for char_id, result in zip(narrator_char_ids, narrator_results, strict=True):
                    if isinstance(result, BaseException):
                        logger.warning("Narrator failed for %s: %s", char_id, result)
                        continue
                    if not isinstance(getattr(result, "prose", None), str) or not result.prose:
                        logger.warning(
                            "Narrator returned empty or invalid prose for character %s (trace=%s)",
                            char_id,
                            getattr(result, "trace_id", "unknown"),
                        )
                        continue
                    narrator_prose[char_id] = result.prose

            # 9. NARRATE EVENTS (deterministic summaries, optionally enriched by
            # the Keeper using only sanitized before/after character projections).
            narration = narrate_events(all_events, state, round_number)
            if dialogue_by_character:
                character_narrations = dict(narration.character_narrations)
                for character_id, dialogues in dialogue_by_character.items():
                    character_narration = character_narrations.get(character_id)
                    if character_narration is None:
                        continue
                    character_narrations[character_id] = type(character_narration)(
                        character_id=character_narration.character_id,
                        prose_summary=character_narration.prose_summary,
                        event_summaries=character_narration.event_summaries,
                        projection=character_narration.projection,
                        npc_dialogues=dialogues,
                    )
                narration = type(narration)(
                    session_id=narration.session_id,
                    round_number=narration.round_number,
                    timestamp=narration.timestamp,
                    events=narration.events,
                    character_narrations=character_narrations,
                    keeper_summary=narration.keeper_summary,
                    narrator_notes=narration.narrator_notes,
                )
            if isinstance(self._keeper, LLMKeeper):
                from ..engine.projections import build_projection

                character_narrations = dict(narration.character_narrations)
                character_ids_to_narrate = [
                    character_id
                    for character_id in character_narrations
                    if character_id in intents and character_id in before_projections
                ]
                narration_results = await asyncio.gather(
                    *(
                        self._keeper.describe_outcome(
                            before_projections[character_id],
                            build_projection(state, character_id),
                            player_intents[character_id],
                            character_narrations[character_id].event_summaries,
                        )
                        for character_id in character_ids_to_narrate
                    ),
                    return_exceptions=True,
                )
                for character_id, prose in zip(
                    character_ids_to_narrate, narration_results, strict=True
                ):
                    if isinstance(prose, BaseException) or not isinstance(prose, str):
                        # Narration is presentational and must not invalidate an
                        # already-resolved, deterministic state transition.
                        prose = character_narrations[character_id].prose_summary
                    character_narration = character_narrations[character_id]
                    character_narrations[character_id] = type(character_narration)(
                        character_id=character_id,
                        prose_summary=prose,
                        event_summaries=character_narration.event_summaries,
                        projection=character_narration.projection,
                        npc_dialogues=character_narration.npc_dialogues,
                    )
                narration = type(narration)(
                    session_id=narration.session_id,
                    round_number=narration.round_number,
                    timestamp=narration.timestamp,
                    events=narration.events,
                    character_narrations=character_narrations,
                    keeper_summary=narration.keeper_summary,
                    narrator_notes=narration.narrator_notes,
                )

            # Override prose with Narrator agent output (entity-scanned).
            if narrator_prose:
                final_narrations = {}
                for char_id, char_narration in narration.character_narrations.items():
                    prose = narrator_prose.get(char_id, char_narration.prose_summary)
                    final_narrations[char_id] = type(char_narration)(
                        character_id=char_id,
                        prose_summary=prose,
                        event_summaries=char_narration.event_summaries,
                        projection=char_narration.projection,
                        npc_dialogues=char_narration.npc_dialogues,
                    )
                narration = type(narration)(
                    session_id=narration.session_id,
                    round_number=narration.round_number,
                    timestamp=narration.timestamp,
                    events=narration.events,
                    character_narrations=final_narrations,
                    keeper_summary=narration.keeper_summary,
                    narrator_notes=narration.narrator_notes,
                )

            # 8. SELECT SNAPSHOT CADENCE
            should_snapshot = round_number == 0 or self.event_store.should_snapshot(round_number)

            # 9. PERSIST EVENTS AND STATE
            self.event_store.save_events(all_events)
            self.session_store.save_game_state(state, snapshot=should_snapshot)

            # 10. PUBLISH — await delivery before reporting the round resolved.
            await publish_narration_async(narration)
            publish_to_keeper(session_id, narration)
            publish_to_narrator(session_id, narration)

            return RoundResult(
                session_id=session_id,
                round_number=round_number,
                events_generated=len(all_events),
                narration=narration,
                success=True,
                errors=[],
            )

        except Exception as e:
            errors.append(str(e))
            import traceback

            logger_error = (
                f"Round loop async error for session {session_id}: {e}\n{traceback.format_exc()}"
            )
            import logging

            logging.error(logger_error)

            failed_state = locals().get("state")
            return RoundResult(
                session_id=session_id,
                round_number=(
                    failed_state.round_number if isinstance(failed_state, GameState) else 0
                ),
                events_generated=0,
                narration=None,
                success=False,
                errors=errors,
            )


def run_round(session_id: SessionId, session_store: SessionStore) -> RoundResult:
    """Convenience function to run a single round.

    Creates a RoundLoop and executes one round (M1 sync path).
    """
    loop = RoundLoop(session_store=session_store)
    return loop.run_round(session_id)


async def run_round_async(
    session_id: SessionId,
    session_store: SessionStore,
    keeper: ScriptedKeeper | LLMKeeper | None = None,
    player_intents: dict | None = None,
    voices: NPCVoices | None = None,
    narrator: Narrator | None = None,
) -> RoundResult:
    """Convenience function to run a single round asynchronously (M2 path).

    Creates a RoundLoop and executes one round with concurrent LLM calls.
    """
    loop = RoundLoop(
        session_store=session_store,
        keeper=keeper,
        voices=voices,
        narrator=narrator,
    )
    return await loop.run_round_async(session_id, player_intents=player_intents)
