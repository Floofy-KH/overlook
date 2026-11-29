"""Round Loop Driver for the Nightshift gateway.

Orchestrates the complete round lifecycle:
collect intents -> resolve -> narrate -> persist -> publish
"""

from __future__ import annotations

from dataclasses import dataclass

from ..engine.events import fold_events
from ..engine.models import SessionId
from ..engine.persistence import EventStore
from ..gateway.persistence import SessionStore
from .intent_collector import collect_intents
from .narration import NarrationPayload, narrate_events
from .publish import publish_narration, publish_to_keeper, publish_to_narrator
from .resolution import (
    apply_hotel_actions,
    apply_round_end,
    resolve_intents,
)


@dataclass(frozen=True, slots=True)
class RoundResult:
    """Result of a completed round."""

    session_id: SessionId
    round_number: int
    events_generated: int
    narration: NarrationPayload
    success: bool
    errors: list[str] = None


class RoundLoop:
    """
    Main round loop driver.

    Orchestrates:
    1. Collect intents from all characters (scripted keeper for M1)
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
    ):
        self.session_store = session_store
        self.event_store = event_store or session_store.get_event_store()

    def run_round(self, session_id: SessionId) -> RoundResult:
        """
        Execute a complete round for the given session.

        Returns RoundResult with narration and status.
        """
        errors = []

        try:
            # Load current game state
            state = self.session_store.load_game_state(session_id)
            if not state:
                raise ValueError(f"No game state found for session {session_id}")

            if not state.is_active:
                raise ValueError(f"Session {session_id} is not active")

            round_number = state.round_number + 1

            # ============================================================
            # 1. ROUND START EVENT
            # ============================================================
            from ..engine.models.events import RoundStartEvent
            from ..engine.models.ids import new_trace_id

            round_start_event = RoundStartEvent(
                session_id=session_id,
                trace_id=new_trace_id(),
                round_number=round_number,
            )

            all_events = [round_start_event]

            state = fold_events((round_start_event,), state)

            # ============================================================
            # 2. COLLECT INTENTS
            # ============================================================
            intents = collect_intents(
                session_id=str(session_id),
                round_number=round_number,
                state=state,
                event_store=self.event_store,
            )

            # ============================================================
            # 3. RESOLVE INTENTS (validate + apply)
            # ============================================================
            intent_events = resolve_intents(state, intents, keeper_fn=None)
            all_events.extend(intent_events)
            state = fold_events(tuple(intent_events), state)

            # ============================================================
            # 4. APPLY HOTEL ACTIONS
            # ============================================================
            hotel_events = apply_hotel_actions(state, round_number)
            all_events.extend(hotel_events)
            state = fold_events(tuple(hotel_events), state)

            # ============================================================
            # 5. APPLY ROUND END AND CLOCK TICKS
            # ============================================================
            actions_processed = len(
                [
                    e
                    for e in intent_events
                    if e.event_type.value
                    in (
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

            # ============================================================
            # 7. NARRATE EVENTS
            # ============================================================
            narration = narrate_events(all_events, state, round_number)

            # ============================================================
            # 8. SELECT SNAPSHOT CADENCE
            # ============================================================
            should_snapshot = round_number == 0 or self.event_store.should_snapshot(round_number)

            # ============================================================
            # 9. PERSIST EVENTS AND STATE
            # ============================================================
            self.event_store.save_events(all_events)
            self.session_store.save_game_state(state, snapshot=should_snapshot)

            # ============================================================
            # 10. PUBLISH
            # ============================================================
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

            # Try to log error
            import logging

            logging.error(logger_error)

            # Return failed result with minimal narration
            return RoundResult(
                session_id=session_id,
                round_number=state.round_number if "state" in locals() else 0,
                events_generated=0,
                narration=None,
                success=False,
                errors=errors,
            )


def run_round(session_id: SessionId, session_store: SessionStore) -> RoundResult:
    """
    Convenience function to run a single round.

    Creates a RoundLoop and executes one round.
    """
    loop = RoundLoop(session_store=session_store)
    return loop.run_round(session_id)
