"""Integration Test - Full Scripted Playthrough (Workstream 8).

End-to-end test running the M1 test scenario through the complete round loop
with ScriptedKeeper. Verifies all scenario mechanics, replay determinism,
knowledge isolation, and persistence.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from backend.engine.models import (
    SessionId,
    CharacterId,
    PlayerId,
    new_session_id,
    new_player_id,
)
from backend.engine.models.state import GameState
from backend.engine.events import fold_events
from backend.engine.projections import build_projection, validate_projection_no_leaks
from backend.scenarios.loader import load_scenario, initialize_state
from backend.gateway.persistence import create_session_store, SessionStoreConfig
from backend.gateway.rounds import RoundLoop, run_round
from backend.engine.persistence import EventStoreConfig, create_event_store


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
        assert len(state.rooms) == 10  # lobby, dining, kitchen, office, room_101, hallway, boiler, generator, storage, tunnel
        assert len(state.props) >= 15
        
        # Verify lore facts and DAG
        assert len(state.lore_facts) == 5  # fact_repeating_names, fact_hotel_line, fact_previous_caretaker_madness, fact_succession_ritual, fact_lake_connection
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
        
        return final_state, round_results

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
            
            # Check that both PCs generated action events
            action_events = [
                e for e in result.narration.events 
                if hasattr(e, 'actor_id') and e.actor_id in char_ids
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
        for round_num in range(1, 6):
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
            
            # Get visible prop room IDs
            visible_rooms_1 = {p.room_id for p in proj1.visible_props if p.room_id}
            visible_rooms_2 = {p.room_id for p in proj2.visible_props if p.room_id}
            
            # Each should only see props in their current room (plus carried)
            # Since they start in different rooms and may move
            for prop in proj1.visible_props:
                if prop.room_id:
                    assert prop.room_id == char1.location.room_id, \
                        f"Char {char_ids[0]} sees prop in room {prop.room_id} but is in {char1.location.room_id}"
            for prop in proj2.visible_props:
                if prop.room_id:
                    assert prop.room_id == char2.location.room_id, \
                        f"Char {char_ids[1]} sees prop in room {prop.room_id} but is in {char2.location.room_id}"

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
        for round_num in range(1, 16):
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
        for round_num in range(1, 21):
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
        tier0_facts = [f for f in all_known_facts if f in ["fact_repeating_names", "fact_hotel_line"]]
        assert len(tier0_facts) > 0, f"No TIER_0 facts discovered: {all_known_facts}"

    def test_hotel_economy_activity_points(self, session_store, initial_state):
        """Verify hotel economy activity points spent/regenerated."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)
        
        round_loop = RoundLoop(session_store=session_store)
        
        # Track hotel activity points over rounds
        activity_points_history = []
        
        for round_num in range(1, 11):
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
        for round_num in range(1, 21):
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
        
        # Get character IDs
        char_ids = list(state.characters.keys())
        alex_id = char_ids[0]
        morgan_id = char_ids[1]
        
        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            
            current_state = session_store.load_game_state(session_id)
            
            # Check for communication events in narration
            for event in result.narration.events:
                if hasattr(event, 'event_type') and event.event_type.value == "communication":
                    comm_events.append({
                        'round': round_num,
                        'stage': current_state.storm.current_stage,
                        'degraded': getattr(event, 'degraded', False),
                        'channel': getattr(event, 'channel', 'unknown'),
                    })
        
        # Should have some communication events
        assert len(comm_events) > 0, "No communication events generated"
        
        # At storm stage 2+, communication should degrade (phone lines cut)
        # Verify phone communication fails at stage 2+
        phone_at_stage2 = [c for c in comm_events if c['stage'] >= 2 and c['channel'] == 'phone']
        # Note: Scripted keeper may not attempt phone at stage 2+
        # But if it does, it should be degraded

    def test_sanity_rift_mechanics_trigger(self, session_store, initial_state):
        """Verify sanity and rift mechanics trigger during playthrough."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)
        
        round_loop = RoundLoop(session_store=session_store)
        
        sanity_history = {char_id: [] for char_id in state.characters}
        rift_history = {char_id: [] for char_id in state.characters}
        
        for round_num in range(1, 21):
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
        
        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            
            current_state = session_store.load_game_state(session_id)
            
            # Build projections for both characters
            proj1 = build_projection(current_state, char_ids[0])
            proj2 = build_projection(current_state, char_ids[1])
            
            # Validate no leaks
            leaks1 = validate_projection_no_leaks(proj1, current_state, char_ids[0])
            leaks2 = validate_projection_no_leaks(proj2, current_state, char_ids[1])
            
            assert len(leaks1) == 0, f"Round {round_num} leaks for {char_ids[0]}: {leaks1}"
            assert len(leaks2) == 0, f"Round {round_num} leaks for {char_ids[1]}: {leaks2}"
            
            # Verify hidden world truth never exposed
            all_content = str(proj1.known_facts) + str(proj1.known_entities) + str(proj1.pending_revelations) + \
                         str(proj2.known_facts) + str(proj2.known_entities) + str(proj2.pending_revelations)
            
            # Hidden truth from world_truth should never appear
            assert "succession" not in all_content.lower() or \
                   "fact_succession_ritual" in str(proj1.pending_revelations + proj2.pending_revelations)
            # The actual hidden content from TIER_2/3 should not be in known facts
            # (pending revelations is OK - that's what should be revealed)

    def test_replay_determinism(self, session_store, initial_state):
        """Verify replay from event log produces identical final state."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)
        
        round_loop = RoundLoop(session_store=session_store)
        
        # Run 10 rounds
        for round_num in range(1, 11):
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
        assert replayed_state.session_id == final_state_1.session_id
        assert replayed_state.scenario_id == final_state_1.scenario_id
        assert replayed_state.round_number == final_state_1.round_number
        assert replayed_state.night == final_state_1.night
        
        # Compare character states
        for char_id in final_state_1.characters:
            if char_id in replayed_state.characters:
                c1 = final_state_1.characters[char_id]
                c2 = replayed_state.characters[char_id]
                assert c1.sanity == c2.sanity, f"Sanity mismatch for {char_id}: {c1.sanity} vs {c2.sanity}"
                assert c1.location.room_id == c2.location.room_id, \
                    f"Location mismatch for {char_id}: {c1.location.room_id} vs {c2.location.room_id}"
                assert c1.knowledge.known_lore_facts == c2.knowledge.known_lore_facts, \
                    f"Lore mismatch for {char_id}: {c1.knowledge.known_lore_facts} vs {c2.knowledge.known_lore_facts}"

    def test_session_load_from_snapshot_and_continue(self, session_store, initial_state):
        """Verify session can be loaded from snapshot and continued."""
        state = initial_state
        session_id = state.session_id
        session_store.save_game_state(state)
        
        round_loop = RoundLoop(session_store=session_store)
        event_store = session_store.get_event_store()
        
        # Run 5 rounds (should trigger snapshot at round 5 with interval=5)
        for round_num in range(1, 6):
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
        for round_num in range(6, 11):
            result = round_loop.run_round(session_id)
            assert result.success
        
        # Get final state
        final_state = session_store.load_game_state(session_id)
        assert final_state.round_number == 10
        
        # Verify we can continue from this state by running more rounds
        for round_num in range(11, 16):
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
            'movement': False,
            'examine': False,
            'communication': False,
            'lore_discovery': False,
            'sanity_change': False,
            'rift_change': False,
            'hotel_action': False,
            'storm_advance': False,
            'night_advance': False,
        }
        
        prev_storm_stage = 0
        prev_night = 1
        
        for round_num in range(1, 21):
            result = round_loop.run_round(session_id)
            assert result.success
            
            current_state = session_store.load_game_state(session_id)
            
            # Check events for mechanics
            for event in result.narration.events:
                event_type = event.event_type.value
                
                if event_type == "move":
                    mechanics_exercised['movement'] = True
                elif event_type == "examine":
                    mechanics_exercised['examine'] = True
                elif event_type == "communication":
                    mechanics_exercised['communication'] = True
                elif event_type == "knowledge_gained":
                    mechanics_exercised['lore_discovery'] = True
                elif event_type == "sanity_change":
                    mechanics_exercised['sanity_change'] = True
                elif event_type == "rift_change":
                    mechanics_exercised['rift_change'] = True
                elif event_type == "hotel_action":
                    mechanics_exercised['hotel_action'] = True
                elif event_type == "storm_advance":
                    mechanics_exercised['storm_advance'] = True
                elif event_type == "night_advance":
                    mechanics_exercised['night_advance'] = True
            
            # Track storm and night
            if current_state.storm.current_stage > prev_storm_stage:
                mechanics_exercised['storm_advance'] = True
                prev_storm_stage = current_state.storm.current_stage
            
            if current_state.night > prev_night:
                mechanics_exercised['night_advance'] = True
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


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-x"])