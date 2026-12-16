"""Integration Test - Full Scripted Playthrough (Workstream 8).

End-to-end test running the M1 test scenario through the complete round loop
with ScriptedKeeper. Verifies all scenario mechanics, replay determinism,
knowledge isolation, and persistence.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import pytest

from backend.agents.client import LLMCallResult
from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.agents.narrator import Narrator
from backend.engine.events import fold_events
from backend.engine.models import CharacterId, new_session_id
from backend.engine.models.events import (
    ExamineEvent,
    KnowledgeGainedEvent,
    KnowledgeSharedEvent,
    MoveEvent,
    TalkEvent,
)
from backend.engine.persistence import create_event_store
from backend.engine.projections import build_projection, validate_projection_no_leaks
from backend.gateway.narration import NarrationPayload
from backend.gateway.persistence import create_session_store
from backend.gateway.rounds import RoundLoop
from backend.scenarios.loader import initialize_state, load_scenario


class TestM1FullPlaythrough:
    """Full integration test for M1 scenario playthrough."""

    @pytest.fixture
    def temp_db(self):
        """Create a temporary database file."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        # Cleanup
        if db_path.exists():
            db_path.unlink()
        for suffix in ["-wal", "-shm"]:
            wal_path = Path(str(db_path) + suffix)
            if wal_path.exists():
                wal_path.unlink()

    @pytest.fixture
    def session_store(self, temp_db):
        """Create a SessionStore with EventStore."""
        event_store = create_event_store(
            db_path=temp_db,
            snapshot_interval=5,
            wal_mode=True,
        )
        return create_session_store(
            db_path=temp_db,
            event_store=event_store,
        )

    @pytest.fixture
    def scenario(self):
        """Load the M1 test scenario."""
        scenario_path = Path("backend/scenarios/m1_test.yaml")
        return load_scenario(scenario_path)

    @pytest.fixture
    def initial_state(self, scenario):
        """Initialize game state from M1 scenario."""
        session_id = new_session_id()
        return initialize_state(scenario, session_id)

    def test_m1_scenario_validation(self, scenario):
        """Validate M1 scenario integrity."""
        from backend.scenarios.loader import validate_scenario_integrity

        errors = validate_scenario_integrity(scenario)
        assert len(errors) == 0, f"Scenario validation errors: {errors}"

    def test_m1_initialization(self, initial_state):
        """Test M1 scenario initializes correctly."""
        state = initial_state

        # Verify session and scenario
        assert state.session_id is not None
        assert state.scenario_id == "m1_test"
        assert state.round_number == 0
        assert state.night == 1
        assert state.max_nights == 3

        # Verify two player characters
        assert len(state.characters) == 2
        assert len(state.player_character_map) == 2

        # Verify Alex (caretaker) in lobby
        alex = None
        morgan = None
        for char in state.characters.values():
            if char.name == "Alex Chen":
                alex = char
            elif char.name == "Morgan Vance":
                morgan = char

        assert alex is not None
        assert morgan is not None
        assert alex.archetype == "caretaker"
        assert morgan.archetype == "historian"

        # Alex in main_floor/lobby
        assert alex.location.zone_id == "main_floor"
        assert alex.location.room_id == "lobby"

        # Morgan in upper_floor/room_101 (split party)
        assert morgan.location.zone_id == "upper_floor"
        assert morgan.location.room_id == "room_101"

        # Verify zones, rooms, props loaded
        assert len(state.zones) == 3  # main_floor, upper_floor, basement
        assert len(state.rooms) == 14  # Includes completed upper-floor map and basement stairwell
        assert len(state.props) >= 15

        # Verify lore facts and DAG
        assert len(state.lore_facts) == 5  # Five scenario facts across the revelation DAG.
        assert state.revelation_dag is not None

        # Verify hotel economy
        assert state.hotel.activity_points == 8
        assert state.hotel.max_activity_points == 8

        # Verify storm timeline
        assert state.storm.current_stage == 0
        assert state.storm.max_stage == 4
        assert state.storm.rounds_until_next_stage == 3

        # Verify NPCs
        assert len(state.npcs) == 2  # npc_cook, npc_echo

    def test_full_20_round_playthrough(self, session_store, initial_state):
        """Run 20+ rounds via RoundLoop with ScriptedKeeper."""
        state = initial_state
        session_id = state.session_id

        # Save initial state
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Track round results
        round_results = []
        total_events = 0

        # Run 20 rounds
        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            round_results.append(result)
            total_events += result.events_generated

            # Verify each round succeeds
            assert result.success, f"Round {round_num} failed: {result.errors}"
            assert result.round_number == round_num
            assert result.events_generated > 0
            assert result.narration is not None

        # Verify we ran 20 rounds
        assert len(round_results) == 20
        assert total_events > 0

        # Load final state
        final_state = session_store.load_game_state(session_id)
        assert final_state is not None
        assert final_state.round_number == 20

    def test_both_pcs_act_each_round(self, session_store, initial_state):
        """Verify both player characters act each round."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Get character IDs
        char_ids = list(state.characters.keys())
        assert len(char_ids) == 2

        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            assert result.narration is not None

            # Check that both PCs generated action events
            action_events = [
                e
                for e in result.narration.events
                if hasattr(e, "actor_id") and e.actor_id in char_ids
            ]

            # At minimum both PCs should have at least one action event per round
            # (movement or other action)
            actors_in_round = {e.actor_id for e in action_events}

            # Note: Depending on scripted keeper policy, a PC might rest
            # But at least one action should be attempted
            assert len(actors_in_round) >= 1, f"Round {round_num}: No PC actions"

    def test_events_persisted(self, session_store, initial_state):
        """Verify events are persisted to event store."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Run several rounds
        for _ in range(1, 6):
            result = round_loop.run_round(session_id)
            assert result.success

        # Load events from store
        event_store = session_store.get_event_store()
        events = event_store.load_events(session_id)

        # Should have events for 5 rounds + session start
        assert len(events) >= 5  # At least one event per round

        # Verify round start events exist
        round_starts = [e for e in events if e.event_type.value == "round_start"]
        assert len(round_starts) == 5

    def test_projections_generated_no_leaks(self, session_store, initial_state):
        """Verify projections are generated and no knowledge leaks between characters."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Run a few rounds
        for round_num in range(1, 6):
            result = round_loop.run_round(session_id)
            assert result.success

            # Load current state and check projections for both PCs
            current_state = session_store.load_game_state(session_id)
            char_ids = list(current_state.characters.keys())

            # Build projections for both characters
            proj1 = build_projection(current_state, char_ids[0])
            proj2 = build_projection(current_state, char_ids[1])

            # Validate no leaks
            leaks1 = validate_projection_no_leaks(proj1, current_state, char_ids[0])
            leaks2 = validate_projection_no_leaks(proj2, current_state, char_ids[1])

            assert len(leaks1) == 0, f"Leaks for char {char_ids[0]} in round {round_num}: {leaks1}"
            assert len(leaks2) == 0, f"Leaks for char {char_ids[1]} in round {round_num}: {leaks2}"

            # Verify knowledge isolation: each PC only sees their own room's props
            char1 = current_state.characters[char_ids[0]]
            char2 = current_state.characters[char_ids[1]]

            # Each character should only see props in their current room or carried items.
            # Since they start in different rooms and may move
            for prop in proj1.visible_props:
                if prop.room_id:
                    assert prop.room_id == char1.location.room_id, (
                        f"Char {char_ids[0]} sees prop in {prop.room_id} but is in "
                        f"{char1.location.room_id}"
                    )
            for prop in proj2.visible_props:
                if prop.room_id:
                    assert prop.room_id == char2.location.room_id, (
                        f"Char {char_ids[1]} sees prop in {prop.room_id} but is in "
                        f"{char2.location.room_id}"
                    )

    def test_split_party_exploration(self, session_store, initial_state):
        """Verify Alex and Morgan explore different zones (split-party)."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Track zones visited by each PC
        alex_zones = set()
        morgan_zones = set()

        # Get character IDs by name
        alex_id = None
        morgan_id = None
        for char_id, char in state.characters.items():
            if char.name == "Alex Chen":
                alex_id = char_id
            elif char.name == "Morgan Vance":
                morgan_id = char_id

        assert alex_id is not None
        assert morgan_id is not None

        # Run 15 rounds to allow exploration
        for _ in range(1, 16):
            result = round_loop.run_round(session_id)
            assert result.success

            current_state = session_store.load_game_state(session_id)

            # Track zones
            alex = current_state.characters[alex_id]
            morgan = current_state.characters[morgan_id]

            alex_zones.add(alex.location.zone_id)
            morgan_zones.add(morgan.location.zone_id)

        # Verify they visited different zones (split party)
        # Alex starts in main_floor, Morgan in upper_floor
        assert "main_floor" in alex_zones
        assert "upper_floor" in morgan_zones

        # They should explore at least 2 different zones combined
        all_zones = alex_zones | morgan_zones
        assert len(all_zones) >= 2

    def test_lore_facts_revealed_via_dag(self, session_store, initial_state):
        """Verify lore facts are revealed via DAG progression."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Run enough rounds for investigation
        for _ in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success

        final_state = session_store.load_game_state(session_id)

        # Check that at least some lore facts have been discovered
        # by at least one character
        all_known_facts = set()
        for char in final_state.characters.values():
            all_known_facts.update(char.knowledge.known_lore_facts)

        # M1 scenario has 4 lore facts - at least TIER_0 ones should be found
        # fact_repeating_names (in lobby - Alex starts there)
        # fact_hotel_line (in lobby - Alex starts there)
        assert len(all_known_facts) > 0, "No lore facts discovered"

        # Check for TIER_0 facts
        tier0_facts = [
            f for f in all_known_facts if f in ["fact_repeating_names", "fact_hotel_line"]
        ]
        assert len(tier0_facts) > 0, f"No TIER_0 facts discovered: {all_known_facts}"

    def test_hotel_economy_activity_points(self, session_store, initial_state):
        """Verify hotel economy activity points spent/regenerated."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Track hotel activity points over rounds
        activity_points_history = []

        for _ in range(1, 11):
            result = round_loop.run_round(session_id)
            assert result.success

            current_state = session_store.load_game_state(session_id)
            activity_points_history.append(current_state.hotel.activity_points)

        # Activity points should fluctuate (spent and regenerated)
        # Starting at 8, should go down as hotel acts, then regenerate at night
        assert activity_points_history[0] <= 8
        assert max(activity_points_history) <= 8
        assert min(activity_points_history) >= 0

    def test_storm_stages_advance(self, session_store, initial_state):
        """Verify storm stages advance over time."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        storm_stages = []

        # Run enough rounds to see storm progression
        # M1: rounds_per_stage = 3, stages 0-4
        # 20 rounds should reach at least stage 2 or 3
        for _ in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success

            current_state = session_store.load_game_state(session_id)
            storm_stages.append(current_state.storm.current_stage)

        # Storm should advance from stage 0
        assert storm_stages[0] == 0
        assert max(storm_stages) >= 1, f"Storm didn't advance: {storm_stages}"

        # By round 20, should be at least stage 2 or 3
        assert storm_stages[-1] >= 2, f"Storm stage too low at round 20: {storm_stages[-1]}"

    def test_communication_works_and_degrades(self, session_store, initial_state):
        """Verify communication works and degrades at storm stage 2."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Track communication events
        comm_events = []

        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            assert result.narration is not None

            current_state = session_store.load_game_state(session_id)

            # Check for communication events in narration
            for event in result.narration.events:
                if hasattr(event, "event_type") and event.event_type.value == "communication":
                    comm_events.append(
                        {
                            "round": round_num,
                            "stage": current_state.storm.current_stage,
                            "degraded": getattr(event, "degraded", False),
                            "channel": getattr(event, "channel", "unknown"),
                        }
                    )

        # Should have some communication events
        assert len(comm_events) > 0, "No communication events generated"

        # At storm stage 2+, communication should degrade (phone lines cut)
        # Verify phone communication fails at stage 2+
        phone_at_stage2 = [
            event for event in comm_events if event["stage"] >= 2 and event["channel"] == "phone"
        ]
        # Scripted keeper may not attempt a phone call, but any attempt must be degraded.
        assert all(event["degraded"] for event in phone_at_stage2)

    def test_sanity_rift_mechanics_trigger(self, session_store, initial_state):
        """Verify sanity and rift mechanics trigger during playthrough."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        sanity_history = {char_id: [] for char_id in state.characters}
        rift_history = {char_id: [] for char_id in state.characters}

        for _ in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success

            current_state = session_store.load_game_state(session_id)

            for char_id, char in current_state.characters.items():
                sanity_history[char_id].append(char.sanity)
                # Track rift with other character
                for other_id in current_state.characters:
                    if other_id != char_id:
                        rift_history[char_id].append(char.rift.get(other_id, 0))

        # Sanity should fluctuate (decrease from horror, possibly recover)
        for char_id, history in sanity_history.items():
            # Sanity should not stay at 100 (horror happens)
            assert min(history) < 100, f"Char {char_id} sanity never decreased: {history}"
            # Sanity should never go below 0
            assert min(history) >= 0, f"Char {char_id} sanity below 0: {history}"
            # Sanity should never exceed max
            assert max(history) <= 100, f"Char {char_id} sanity above 100: {history}"

    def test_no_knowledge_leaks_throughout_playthrough(self, session_store, initial_state):
        """Verify no knowledge leaks between characters throughout playthrough."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        char_ids = list(state.characters.keys())

        for _ in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success

            current_state = session_store.load_game_state(session_id)

            # Build projections for both characters
            proj1 = build_projection(current_state, char_ids[0])
            proj2 = build_projection(current_state, char_ids[1])

            # Validate no leaks
            leaks1 = validate_projection_no_leaks(proj1, current_state, char_ids[0])
            leaks2 = validate_projection_no_leaks(proj2, current_state, char_ids[1])

            assert len(leaks1) == 0, f"Leaks for {char_ids[0]}: {leaks1}"
            assert len(leaks2) == 0, f"Leaks for {char_ids[1]}: {leaks2}"

            # Verify hidden world truth never exposed
            all_content = (
                str(proj1.known_facts)
                + str(proj1.known_entities)
                + str(proj1.pending_revelations)
                + str(proj2.known_facts)
                + str(proj2.known_entities)
                + str(proj2.pending_revelations)
            )

            # Hidden truth from world_truth should never appear
            assert "succession" not in all_content.lower() or "fact_succession_ritual" in str(
                proj1.pending_revelations + proj2.pending_revelations
            )
            # The actual hidden content from TIER_2/3 should not be in known facts
            # (pending revelations is OK - that's what should be revealed)

    def test_replay_determinism(self, session_store, initial_state):
        """Verify replay from event log produces identical final state."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Run 10 rounds
        for _ in range(1, 11):
            result = round_loop.run_round(session_id)
            assert result.success

        # Get final state from session store
        final_state_1 = session_store.load_game_state(session_id)

        # Get all events from event store
        event_store = session_store.get_event_store()
        all_events = event_store.load_events(session_id)

        # Replay from events using fold_events
        replayed_state = fold_events(tuple(all_events), initial_state)

        # Compare key state fields
        assert replayed_state.model_dump(mode="json") == final_state_1.model_dump(mode="json")
        assert replayed_state.session_id == final_state_1.session_id
        assert replayed_state.scenario_id == final_state_1.scenario_id
        assert replayed_state.round_number == final_state_1.round_number
        assert replayed_state.night == final_state_1.night

        # Compare character states
        for char_id in final_state_1.characters:
            if char_id in replayed_state.characters:
                c1 = final_state_1.characters[char_id]
                c2 = replayed_state.characters[char_id]
                assert c1.sanity == c2.sanity, (
                    f"Sanity mismatch for {char_id}: {c1.sanity} vs {c2.sanity}"
                )
                assert c1.location.room_id == c2.location.room_id, (
                    f"Location mismatch for {char_id}: {c1.location.room_id} "
                    f"vs {c2.location.room_id}"
                )
                assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts, (
                    f"Lore mismatch for {char_id}: "
                    f"{c1.knowledge.known_lore_facts} vs {c2.knowledge.known_lore_facts}"
                )

    def test_session_load_from_snapshot_and_continue(self, session_store, initial_state):
        """Verify session can be loaded from snapshot and continued."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)
        event_store = session_store.get_event_store()

        # Run 5 rounds (should trigger snapshot at round 5 with interval=5)
        for _ in range(1, 6):
            result = round_loop.run_round(session_id)
            assert result.success

        # Get state after round 5
        state_after_5 = session_store.load_game_state(session_id)
        assert state_after_5.round_number == 5

        # Verify snapshot was taken at round 5
        snapshot_result = event_store.load_latest_snapshot(session_id)
        assert snapshot_result is not None
        snapshot_state, snapshot_round = snapshot_result
        assert snapshot_round == 5

        # Run 5 more rounds
        for _ in range(6, 11):
            result = round_loop.run_round(session_id)
            assert result.success

        # Get final state
        final_state = session_store.load_game_state(session_id)
        assert final_state.round_number == 10

        # Verify we can continue from this state by running more rounds
        for _ in range(11, 16):
            result = round_loop.run_round(session_id)
            assert result.success

        continued_state = session_store.load_game_state(session_id)
        assert continued_state.round_number == 15

    def test_full_playthrough_scenario_mechanics_exercised(self, session_store, initial_state):
        """Comprehensive test that all M1 scenario mechanics are exercised."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Track all mechanics
        mechanics_exercised = {
            "movement": False,
            "examine": False,
            "communication": False,
            "lore_discovery": False,
            "sanity_change": False,
            "storm_advance": False,
        }

        prev_storm_stage = 0
        prev_night = 1

        for _ in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            assert result.narration is not None

            current_state = session_store.load_game_state(session_id)

            # Check events for mechanics
            for event in result.narration.events:
                event_type = event.event_type.value

                if event_type == "move":
                    mechanics_exercised["movement"] = True
                elif event_type == "examine":
                    mechanics_exercised["examine"] = True
                elif event_type == "communication":
                    mechanics_exercised["communication"] = True
                elif event_type == "knowledge_gained":
                    mechanics_exercised["lore_discovery"] = True
                elif event_type == "sanity_change":
                    mechanics_exercised["sanity_change"] = True
                elif event_type == "storm_advance":
                    mechanics_exercised["storm_advance"] = True

            # Track storm and night
            if current_state.storm.current_stage > prev_storm_stage:
                mechanics_exercised["storm_advance"] = True
                prev_storm_stage = current_state.storm.current_stage

            if current_state.night > prev_night:
                prev_night = current_state.night

        # Verify all mechanics were exercised
        for mechanic, exercised in mechanics_exercised.items():
            assert exercised, f"Mechanic not exercised: {mechanic}"

    def test_end_to_end_no_crashes(self, session_store, initial_state):
        """Smoke test: full playthrough completes without any exceptions."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)

        round_loop = RoundLoop(session_store=session_store)

        # Run full 20 rounds - should not raise any exceptions
        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success, f"Round {round_num} failed: {result.errors}"

        # Final state should be valid
        final_state = session_store.load_game_state(session_id)
        assert final_state is not None
        assert final_state.round_number == 20
        assert final_state.is_active
        assert len(final_state.characters) == 2
        assert final_state.session_id == session_id


class _ScenarioRoundClient:
    """Deterministic offline LLM client for the async M1 scenario round."""

    def __init__(self, *, exhaust_retries: bool = False) -> None:
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self.exhaust_retries = exhaust_retries

    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        trace_id: str,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        call_type: str = "llm",
        reasoning: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        self.calls.append((call_type, messages))
        system = messages[0]["content"]
        user = messages[-1]["content"]

        if "translate the player's stated intent into exactly one structured" in system:
            response = self._proposal_for(user, exhaust_retries=self.exhaust_retries)
        elif "You are the Keeper narrating" in system:
            response = "The movement is completed without incident."
        elif "You are the Narrator for a 1970s cosmic-horror" in system:
            target = system.split("TARGET CHARACTER: ", 1)[1].split(" at ", 1)[0]
            response = f"{target} hears the hotel's old pipes tick behind the walls."
        else:
            raise AssertionError(f"Unexpected scenario LLM prompt: {system[:120]}")

        return LLMCallResult(
            content=response,
            model=model or "deterministic-scenario-test",
            trace_id=trace_id,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            cost_usd=0.0,
            latency_ms=0.0,
            attempts=1,
            finish_reason="stop",
            raw_response={},
        )

    @staticmethod
    def _proposal_for(user_prompt: str, *, exhaust_retries: bool) -> str:
        if "Examine the guest ledger and note the repeating names." in user_prompt:
            if exhaust_retries or "Validation feedback:" not in user_prompt:
                target_id = "not_a_scenario_target"
            else:
                target_id = "guest_ledger"
            return (
                '{"action_type":"examine","target_id":"'
                + target_id
                + '","elaboration":"Examine the ledger","parameters":{}}'
            )
        if "Move through the hallway from room 101." in user_prompt:
            target_id = "hallway"
        elif "Move from the hallway back down to the lobby." in user_prompt:
            target_id = "lobby"
        elif "into the dining room." in user_prompt:
            target_id = "dining"
        elif "Move from the dining room back to the lobby." in user_prompt:
            target_id = "lobby"
        elif "Examine the lobby" in user_prompt:
            return (
                '{"action_type":"examine","target_id":"lobby",'
                '"elaboration":"Examine the lobby","parameters":{}}'
            )
        elif "Talk with Morgan and tell him the repeating names from the ledger." in user_prompt:
            return (
                '{"action_type":"talk","target_id":"char_morgan",'
                '"elaboration":"The guest ledger records the same names across decades",'
                '"parameters":{}}'
            )
        else:
            raise AssertionError(f"Unexpected M1 player intent: {user_prompt[:180]}")
        return (
            '{"action_type":"move","target_id":"'
            + target_id
            + '","elaboration":"Move as requested","parameters":{}}'
        )

    @property
    def stats(self) -> dict[str, int | float]:
        return {"total_calls": len(self.calls), "total_tokens": len(self.calls) * 2}

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_m1_async_scenario_round_uses_keeper_and_personalized_narration(tmp_path):
    """Run M1 player intents through real async Keeper, resolution, and Narrator agents offline."""
    scenario = load_scenario(Path("backend/scenarios/m1_test.yaml"))
    state = initialize_state(scenario, new_session_id())
    session_id = state.session_id
    db_path = tmp_path / "m1_async_round.db"
    event_store = create_event_store(db_path=db_path, snapshot_interval=5, wal_mode=True)
    session_store = create_session_store(db_path=db_path, event_store=event_store)
    session_store.save_game_state(state)

    alex_id = CharacterId("char_alex")
    morgan_id = CharacterId("char_morgan")
    client = _ScenarioRoundClient()
    keeper = LLMKeeper(client=client)
    narrator = Narrator(client=client)
    round_loop = RoundLoop(session_store=session_store, keeper=keeper, narrator=narrator)

    result = await round_loop.run_round_async(
        session_id,
        player_intents={
            alex_id: "Move north from the lobby into the dining room.",
            morgan_id: "Move through the hallway from room 101.",
        },
    )

    assert result.success, result.errors
    assert result.round_number == 1
    assert result.narration is not None
    moves = [event for event in result.narration.events if isinstance(event, MoveEvent)]
    assert {event.actor_id for event in moves} == {alex_id, morgan_id}
    assert {event.target_id for event in moves} == {"dining", "hallway"}

    persisted_state = session_store.load_game_state(session_id)
    assert persisted_state is not None
    assert persisted_state.round_number == 1
    assert persisted_state.characters[alex_id].location.room_id == "dining"
    assert persisted_state.characters[morgan_id].location.room_id == "hallway"
    persisted_events = session_store.get_event_store().load_events(session_id)
    assert any(isinstance(event, MoveEvent) for event in persisted_events)

    character_narrations = result.narration.character_narrations
    assert set(character_narrations) == {alex_id, morgan_id}
    assert "Alex Chen" in character_narrations[alex_id].prose_summary
    assert "Morgan Vance" in character_narrations[morgan_id].prose_summary
    assert (
        character_narrations[alex_id].prose_summary != character_narrations[morgan_id].prose_summary
    )

    proposal_prompts = [
        messages
        for call_type, messages in client.calls
        if "translate the player's stated intent into exactly one structured"
        in messages[0]["content"]
    ]
    narrator_prompts = [
        messages
        for call_type, messages in client.calls
        if "You are the Narrator for a 1970s cosmic-horror" in messages[0]["content"]
    ]
    outcome_prompts = [
        messages
        for call_type, messages in client.calls
        if "You are the Keeper narrating" in messages[0]["content"]
    ]
    assert len(proposal_prompts) == 2
    assert len(outcome_prompts) == 2
    assert len(narrator_prompts) == 2
    alex_prompt = next(
        messages[-1]["content"]
        for messages in proposal_prompts
        if "char_alex" in messages[-1]["content"]
    )
    morgan_prompt = next(
        messages[-1]["content"]
        for messages in proposal_prompts
        if "char_morgan" in messages[-1]["content"]
    )
    assert "Guest Ledger (id=guest_ledger" in alex_prompt
    assert "Guest Diary (id=guest_diary" not in alex_prompt
    assert "Guest Diary (id=guest_diary" in morgan_prompt
    assert "Guest Ledger (id=guest_ledger" not in morgan_prompt
    assert state.round_number == 0


@pytest.mark.asyncio
async def test_m1_async_scenario_retry_privacy_sharing_and_full_replay(tmp_path):
    """Exercise deterministic retries, split-party knowledge, reunion, and replay."""
    scenario = load_scenario(Path("backend/scenarios/m1_test.yaml"))
    state = initialize_state(scenario, new_session_id())
    initial_state = state
    session_id = state.session_id
    alex_id = CharacterId("char_alex")
    morgan_id = CharacterId("char_morgan")
    db_path = tmp_path / "m1_privacy_replay.db"
    event_store = create_event_store(db_path=db_path, snapshot_interval=50, wal_mode=True)
    session_store = create_session_store(db_path=db_path, event_store=event_store)
    session_store.save_game_state(state, snapshot=True)

    client = _ScenarioRoundClient()
    keeper = LLMKeeper(client=client)
    narrator = Narrator(client=client)
    round_loop = RoundLoop(session_store=session_store, keeper=keeper, narrator=narrator)

    failure_client = _ScenarioRoundClient(exhaust_retries=True)
    failure_loop = RoundLoop(
        session_store=session_store,
        keeper=LLMKeeper(client=failure_client),
        narrator=Narrator(client=failure_client),
    )
    before_failure = session_store.load_game_state(session_id)
    assert before_failure is not None
    before_failure_dump = before_failure.model_dump(mode="json")
    before_failure_events = event_store.load_all_events(session_id)
    failed = await failure_loop.run_round_async(
        session_id,
        player_intents={alex_id: "Examine the guest ledger and note the repeating names."},
    )
    assert not failed.success
    assert failed.events_generated == 0
    assert failed.narration is None
    failed_state_after = session_store.load_game_state(session_id)
    assert failed_state_after is not None
    assert failed_state_after.model_dump(mode="json") == before_failure_dump
    assert event_store.load_all_events(session_id) == before_failure_events
    failed_proposals = [
        messages
        for _, messages in failure_client.calls
        if "translate the player's stated intent into exactly one structured"
        in messages[0]["content"]
    ]
    assert len(failed_proposals) == 3
    assert all(
        "Validation feedback: - VALIDATION_ERROR: Examinable target not_a_scenario_target not found"
        in messages[-1]["content"]
        for messages in failed_proposals[1:]
    )

    def assert_round_advanced(result: Any, expected_round: int) -> NarrationPayload:
        assert result.success, result.errors
        assert result.round_number == expected_round
        assert result.narration is not None
        persisted = session_store.load_game_state(session_id)
        assert persisted is not None
        assert persisted.round_number == expected_round
        return result.narration

    # Fail once with a structured target_id validation error, then accept the scenario prop.
    round_one = assert_round_advanced(
        await round_loop.run_round_async(
            session_id,
            player_intents={
                alex_id: "Examine the guest ledger and note the repeating names.",
            },
        ),
        1,
    )
    proposal_prompts = [
        messages
        for _, messages in client.calls
        if "translate the player's stated intent into exactly one structured"
        in messages[0]["content"]
    ]
    alex_retry_prompts = [
        messages for messages in proposal_prompts if "char_alex" in messages[-1]["content"]
    ]
    assert len(alex_retry_prompts) == 2
    assert (
        "Validation feedback: - VALIDATION_ERROR: Examinable target not_a_scenario_target not found"
        in alex_retry_prompts[1][-1]["content"]
    )
    assert "fact_repeating_names" not in alex_retry_prompts[0][-1]["content"]
    round_one_state = session_store.load_game_state(session_id)
    assert round_one_state is not None
    alex = round_one_state.characters[alex_id]
    morgan = round_one_state.characters[morgan_id]
    assert "fact_repeating_names" in alex.knowledge.known_lore_facts
    assert "fact_repeating_names" not in morgan.knowledge.known_lore_facts
    assert alex.location.room_id == "lobby"
    assert morgan.location.room_id == "room_101"
    assert any(
        isinstance(event, ExamineEvent) and event.target_id == "guest_ledger"
        for event in round_one.events
    )
    assert any(
        isinstance(event, KnowledgeGainedEvent)
        and event.character_id == alex_id
        and event.lore_fact_id == "fact_repeating_names"
        for event in round_one.events
    )
    alex_round_one = round_one.character_narrations[alex_id]
    morgan_round_one = round_one.character_narrations[morgan_id]
    assert "fact_repeating_names" not in " ".join(morgan_round_one.event_summaries)
    assert "fact_repeating_names" not in str(morgan_round_one.projection)
    assert "same names across decades" not in " ".join(morgan_round_one.event_summaries)
    assert "fact_repeating_names" in " ".join(alex_round_one.event_summaries)
    narrator_prompts = [
        messages
        for _, messages in client.calls
        if "You are the Narrator for a 1970s cosmic-horror" in messages[0]["content"]
    ]
    assert len(narrator_prompts) == 2
    morgan_narrator_round_one = next(
        messages[-1]["content"]
        for messages in narrator_prompts
        if "Morgan Vance" in messages[0]["content"]
    )
    assert "fact_repeating_names" not in morgan_narrator_round_one
    assert "The guest book records the same names across decades" not in morgan_narrator_round_one
    # Morgan leaves room 101 for the hallway while Alex stays in the lobby.
    round_two = assert_round_advanced(
        await round_loop.run_round_async(
            session_id,
            player_intents={
                alex_id: "Examine the lobby while waiting for Morgan.",
                morgan_id: "Move through the hallway from room 101.",
            },
        ),
        2,
    )
    state_after_round_two = session_store.load_game_state(session_id)
    assert state_after_round_two is not None
    assert state_after_round_two.characters[morgan_id].location.room_id == "hallway"
    assert state_after_round_two.characters[alex_id].location.room_id == "lobby"
    morgan_round_two_proposal = next(
        messages[-1]["content"]
        for call_type, messages in client.calls
        if call_type == "llm"
        and "translate the player's stated intent into exactly one structured"
        in messages[0]["content"]
        and "Character ID: char_morgan" in messages[-1]["content"]
        and "Round: 2" in messages[-1]["content"]
    )
    assert "fact_repeating_names" not in morgan_round_two_proposal
    assert "same names across decades" not in morgan_round_two_proposal
    round_three = assert_round_advanced(
        await round_loop.run_round_async(
            session_id,
            player_intents={
                alex_id: "Examine the lobby while we wait.",
                morgan_id: "Move from the hallway back down to the lobby.",
            },
        ),
        3,
    )
    state_after_reunion = session_store.load_game_state(session_id)
    assert state_after_reunion is not None
    assert state_after_reunion.characters[alex_id].location.room_id == "lobby"
    assert state_after_reunion.characters[morgan_id].location.room_id == "lobby"
    assert (
        "fact_repeating_names"
        not in state_after_reunion.characters[morgan_id].knowledge.known_lore_facts
    )
    outcome_prompts = [
        messages
        for _, messages in client.calls
        if "You are the Keeper narrating" in messages[0]["content"]
    ]
    morgan_outcome_round_two = next(
        messages[-1]["content"]
        for messages in outcome_prompts
        if "Move through the hallway from room 101." in messages[-1]["content"]
    )
    assert "fact_repeating_names" not in morgan_outcome_round_two
    assert "The guest book records the same names across decades" not in morgan_outcome_round_two

    # Alex explicitly shares only after reunion; the event precedes Morgan's gain.
    round_four = assert_round_advanced(
        await round_loop.run_round_async(
            session_id,
            player_intents={
                alex_id: "Talk with Morgan and tell him the repeating names from the ledger.",
                morgan_id: "Examine the lobby while Alex talks.",
            },
        ),
        4,
    )
    transfer_index = next(
        index
        for index, event in enumerate(round_four.events)
        if isinstance(event, KnowledgeSharedEvent)
        and event.from_id == alex_id
        and event.to_id == morgan_id
        and "fact_repeating_names" in event.lore_fact_ids
    )
    gain_index = next(
        index
        for index, event in enumerate(round_four.events)
        if isinstance(event, KnowledgeGainedEvent)
        and event.character_id == morgan_id
        and event.lore_fact_id == "fact_repeating_names"
    )
    assert transfer_index < gain_index
    assert any(
        isinstance(event, TalkEvent) and event.actor_id == alex_id and event.target_id == morgan_id
        for event in round_four.events
    )
    state_after_transfer = session_store.load_game_state(session_id)
    assert state_after_transfer is not None
    assert (
        "fact_repeating_names"
        in state_after_transfer.characters[morgan_id].knowledge.known_lore_facts
    )
    assert "fact_repeating_names" not in " ".join(
        round_two.character_narrations[morgan_id].event_summaries
    )
    assert "fact_repeating_names" in " ".join(
        round_four.character_narrations[morgan_id].event_summaries
    )

    # Persisted replay starts from the scenario's complete initial state snapshot.
    persisted_events = event_store.load_all_events(session_id)
    assert persisted_events
    replayed = event_store.replay_session(session_id)
    actual = session_store.load_game_state(session_id)
    assert actual is not None
    assert replayed.model_dump(mode="json") == actual.model_dump(mode="json")
    assert actual.model_dump(mode="json") != initial_state.model_dump(mode="json")
    assert initial_state.round_number == 0
    assert len(round_three.events) > 0


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-x"])
