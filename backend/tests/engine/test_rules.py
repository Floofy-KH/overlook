"""Tests for core engine rules: revelation, sanity/rift, hotel economy, clocks, communication."""

from __future__ import annotations

import pytest

from backend.engine.apply import apply_action
from backend.engine.events import fold_events
from backend.engine.models import (
    ActionType,
    CommunicationEvent,
    Location,
    LoreFactId,
    LoreTier,
    PhoneEvent,
    PropType,
    RiftLevel,
    RoomCondition,
    SanityLevel,
    ValidatedExamineAction,
    ValidatedPhoneAction,
    WorldTruth,
    new_character_id,
    new_player_id,
    new_prop_id,
    new_room_id,
    new_session_id,
    new_zone_id,
)
from backend.engine.models.events import RiftEvent
from backend.engine.models.lore import LoreFact, RevelationDAG, TierCrossingCost
from backend.engine.models.state import (
    CharacterSheet,
    ClockState,
    GameState,
    HotelActorState,
    KnowledgeSet,
    Prop,
    Room,
    StormTimeline,
    Zone,
)
from backend.engine.rules import (
    advance_night,
    advance_storm,
    apply_rift_change,
    apply_sanity_cost,
    apply_tier_crossing_cost,
    calculate_action_cost,
    calculate_degradation,
    can_spend_activity_points,
    check_sanity_thresholds,
    check_tier_crossing,
    determine_witnesses,
    evaluate_revelations,
    get_intercom_status,
    get_night_effects,
    get_phone_line_status,
    get_revealable_facts,
    get_sanity_level,
    get_storm_effects,
    inject_false_belief,
    reset_hotel_activity,
    resolve_communication,
    spend_activity_points,
    tick_clocks,
)
from backend.engine.rules.revelation import RevelationResult
from backend.engine.rules.sanity_rift import RiftResult, SanityResult


def create_test_state() -> GameState:
    """Create a minimal test game state."""
    session_id = new_session_id()
    char_id = new_character_id()
    player_id = new_player_id()
    zone_id = new_zone_id()
    room_id1 = new_room_id()
    room_id2 = new_room_id()
    prop_id = new_prop_id()

    world_truth = WorldTruth(
        entity_nature="Test entity",
        entity_goal="Test goal",
        lake_role="Test lake",
    )

    zone = Zone(
        zone_id=zone_id,
        name="Test Zone",
        description="Test",
        room_ids=[room_id1, room_id2],
    )

    room1 = Room(
        room_id=room_id1,
        zone_id=zone_id,
        name="Room 1",
        description="First room",
        condition=RoomCondition.PRISTINE,
        connected_room_ids={"north": room_id2},
    )

    room2 = Room(
        room_id=room_id2,
        zone_id=zone_id,
        name="Room 2",
        description="Second room",
        condition=RoomCondition.PRISTINE,
        connected_room_ids={"south": room_id1},
    )

    prop = Prop(
        prop_id=prop_id,
        prop_type=PropType.LEDGER,
        name="Guest Ledger",
        description="An old ledger",
        room_id=room_id1,
        lore_fact_ids=[LoreFactId("lore_1")],
    )

    char = CharacterSheet(
        character_id=char_id,
        player_id=player_id,
        name="Test Character",
        archetype="caretaker",
        location=Location(zone_id=zone_id, room_id=room_id1),
        sanity=100,
    )

    lore_fact = LoreFact(
        lore_fact_id=LoreFactId("lore_1"),
        tier=LoreTier.TIER_0,
        title="Test Fact",
        content="This is a test fact",
        category="test",
    )

    lore_fact2 = LoreFact(
        lore_fact_id=LoreFactId("lore_2"),
        tier=LoreTier.TIER_1,
        title="Test Fact 2",
        content="This is a tier 1 fact",
        category="test",
        prerequisites=[LoreFactId("lore_1")],
        sanity_cost=10,
    )

    dag = RevelationDAG()
    dag.add_fact(lore_fact)
    dag.add_fact(lore_fact2)

    # Add tier crossing cost
    dag.tier_crossing_costs[(LoreTier.TIER_0, LoreTier.TIER_1)] = TierCrossingCost(
        from_tier=LoreTier.TIER_0,
        to_tier=LoreTier.TIER_1,
        base_sanity_cost=5,
        base_rift_cost=2,
    )

    return GameState(
        session_id=session_id,
        scenario_id="test",
        world_truth=world_truth,
        zones={zone_id: zone},
        rooms={room_id1: room1, room_id2: room2},
        props={prop_id: prop},
        characters={char_id: char},
        player_character_map={player_id: char_id},
        storm=StormTimeline(),
        lore_facts={LoreFactId("lore_1"): lore_fact, LoreFactId("lore_2"): lore_fact2},
        revelation_dag=dag,
    )


class TestRevelationRules:
    """Test revelation DAG evaluation and tier crossing."""

    def test_revelation_rift_cost_creates_relationship_when_none_exists(self):
        state = create_test_state()
        actor_id = next(iter(state.characters))
        actor = state.characters[actor_id]
        target_id = new_character_id()
        target = CharacterSheet(
            character_id=target_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=actor.location,
        )
        actor = actor.model_copy(
            update={
                "knowledge": KnowledgeSet(known_lore_facts={LoreFactId("lore_1")}),
                "rift": {},
            }
        )
        fact = state.lore_facts[LoreFactId("lore_2")].model_copy(
            update={"rift_cost": 7, "tier": LoreTier.TIER_0}
        )
        dag = state.revelation_dag
        dag.nodes[LoreFactId("lore_2")] = fact
        state = state.model_copy(
            update={
                "characters": {actor_id: actor, target_id: target},
                "lore_facts": {**state.lore_facts, LoreFactId("lore_2"): fact},
                "revelation_dag": dag,
            }
        )

        events = apply_action(
            ValidatedExamineAction(actor_id=actor_id, target_id=actor.location.room_id),
            state,
        )

        rift_events = [event for event in events if isinstance(event, RiftEvent)]
        assert len(rift_events) == 1
        assert rift_events[0].target_id == target_id
        assert rift_events[0].current_rift == 7
        folded = fold_events(tuple(events), state)
        assert folded.characters[actor_id].rift[target_id] == 7

    def test_get_revealable_facts_no_prereqs(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        revealable = get_revealable_facts(char, state)
        assert LoreFactId("lore_1") in revealable
        assert LoreFactId("lore_2") not in revealable  # Has prerequisite

    def test_get_revealable_facts_with_prereqs_met(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # Give character the prerequisite fact
        char = char.model_copy(
            update={"knowledge": KnowledgeSet(known_lore_facts={LoreFactId("lore_1")})}
        )
        state = state.model_copy(update={"characters": {char.character_id: char}})

        revealable = get_revealable_facts(char, state)
        assert LoreFactId("lore_2") in revealable

    def test_tier_crossing_rift_cost_creates_relationship_when_none_exists(self):
        state = create_test_state()
        actor_id = next(iter(state.characters))
        actor = state.characters[actor_id].model_copy(
            update={
                "knowledge": KnowledgeSet(known_lore_facts={LoreFactId("lore_1")}),
                "rift": {},
            }
        )
        target_id = new_character_id()
        target = CharacterSheet(
            character_id=target_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=actor.location,
        )
        state = state.model_copy(
            update={
                "characters": {actor_id: actor, target_id: target},
            }
        )

        events = apply_action(
            ValidatedExamineAction(actor_id=actor_id, target_id=actor.location.room_id),
            state,
        )

        rift_events = [event for event in events if isinstance(event, RiftEvent)]
        assert len(rift_events) == 1
        assert rift_events[0].target_id == target_id
        assert rift_events[0].current_rift == 2
        folded = fold_events(tuple(events), state)
        assert folded.characters[actor_id].rift[target_id] == 2

    def test_evaluate_revelations_returns_result(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # Give character the prerequisite fact
        char = char.model_copy(
            update={"knowledge": KnowledgeSet(known_lore_facts={LoreFactId("lore_1")})}
        )
        state = state.model_copy(update={"characters": {char.character_id: char}})

        result = evaluate_revelations(char, state, "examine")
        assert isinstance(result, RevelationResult)
        assert LoreFactId("lore_2") in result.newly_revealable
        assert (LoreTier.TIER_0, LoreTier.TIER_1) in result.tier_crossings
        assert result.costs["sanity"] > 0

    def test_check_tier_crossing(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # No tier crossed yet
        crossings = check_tier_crossing(char, LoreTier.TIER_0)
        assert len(crossings) == 0

        # Crossing to tier 1
        crossings = check_tier_crossing(char, LoreTier.TIER_1)
        assert (LoreTier.TIER_0, LoreTier.TIER_1) in crossings

        # Crossing to tier 2 (skips tier 1)
        crossings = check_tier_crossing(char, LoreTier.TIER_2)
        assert (LoreTier.TIER_0, LoreTier.TIER_1) in crossings
        assert (LoreTier.TIER_1, LoreTier.TIER_2) in crossings

    def test_apply_tier_crossing_cost(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        sanity_cost, rift_cost = apply_tier_crossing_cost(
            char, LoreTier.TIER_0, LoreTier.TIER_1, state.revelation_dag
        )
        assert sanity_cost == 5
        assert rift_cost == 2


class TestSanityRiftRules:
    """Test sanity and rift mechanics."""

    def test_apply_sanity_cost_loss(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        result = apply_sanity_cost(char, -10, "horror", state, 1)
        assert isinstance(result, SanityResult)
        assert result.new_sanity == 90
        assert result.old_level == SanityLevel.STABLE
        assert result.new_level == SanityLevel.STABLE
        assert result.level_changed is False
        assert len(result.events) == 1

    def test_apply_sanity_cost_clamped_at_zero(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        result = apply_sanity_cost(char, -200, "overwhelming", state, 1)
        assert result.new_sanity == 0
        assert result.new_level == SanityLevel.SHATTERED

    def test_apply_sanity_cost_level_change(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # Drop from STABLE (100) to SHAKEN (60)
        result = apply_sanity_cost(char, -45, "terror", state, 1)
        assert result.new_sanity == 55
        assert result.old_level == SanityLevel.STABLE
        assert result.new_level == SanityLevel.FRAGILE
        assert result.level_changed is True

    def test_apply_rift_change_increase(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        target_id = new_character_id()

        result = apply_rift_change(char, target_id, 20, "betrayal", state, 1)
        assert isinstance(result, RiftResult)
        assert result.new_rift == 20
        assert result.old_level == RiftLevel.CLOSE
        assert result.new_level == RiftLevel.CLOSE  # Still close at 20
        assert len(result.events) == 2  # RiftEvent + TrustChangeEvent

    def test_apply_rift_change_decrease(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        target_id = new_character_id()

        # Set initial rift
        char = char.model_copy(update={"rift": {target_id: 50}})
        state = state.model_copy(update={"characters": {char.character_id: char}})

        result = apply_rift_change(char, target_id, -20, "reconciliation", state, 1)
        assert result.new_rift == 30
        assert result.old_level == RiftLevel.NEUTRAL
        assert result.new_level == RiftLevel.ALLIED
        assert result.level_changed is True

    def test_inject_false_belief(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        event = inject_false_belief(char, "The hotel loves me", "whisper", state, 1)
        assert event.event_type.value == "false_belief_formed"
        assert event.belief_content == "The hotel loves me"
        assert event.source == "whisper"

    def test_check_sanity_thresholds(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        effects = check_sanity_thresholds(char, state)
        assert "heightened_anxiety" not in effects  # Stable

        char = char.model_copy(update={"sanity": 55})
        state = state.model_copy(update={"characters": {char.character_id: char}})
        effects = check_sanity_thresholds(char, state)
        assert "increased_suggestibility" in effects
        assert "memory_gaps" in effects

    def test_get_sanity_level(self):
        assert get_sanity_level(90) == SanityLevel.STABLE
        assert get_sanity_level(70) == SanityLevel.SHAKEN
        assert get_sanity_level(50) == SanityLevel.FRAGILE
        assert get_sanity_level(30) == SanityLevel.BREAKING
        assert get_sanity_level(10) == SanityLevel.SHATTERED


class TestHotelEconomyRules:
    """Test hotel activity points and action costs."""

    def test_spend_activity_points_success(self):
        state = create_test_state()
        # Give hotel some activity points
        state = state.model_copy(
            update={"hotel": HotelActorState(activity_points=10, max_activity_points=10)}
        )

        result = spend_activity_points(state, 3, "whisper", round_number=1)
        assert result.success is True
        assert result.remaining_points == 7
        assert result.event is not None
        assert result.event.old_level == 10
        assert result.event.new_level == 7

    def test_spend_activity_points_insufficient(self):
        state = create_test_state()
        state = state.model_copy(
            update={"hotel": HotelActorState(activity_points=2, max_activity_points=10)}
        )

        result = spend_activity_points(state, 5, "show_thing", round_number=1)
        assert result.success is False
        assert result.remaining_points == 2
        assert result.event is None

    def test_can_spend_activity_points(self):
        state = create_test_state()
        state = state.model_copy(
            update={"hotel": HotelActorState(activity_points=5, max_activity_points=10)}
        )

        assert can_spend_activity_points(state, 3) is True
        assert can_spend_activity_points(state, 6) is False

    def test_reset_hotel_activity(self):
        state = create_test_state()
        state = state.model_copy(
            update={
                "hotel": HotelActorState(
                    activity_points=0,
                    max_activity_points=10,
                    tension_level=30,
                    activity_level_by_zone={list(state.zones.keys())[0]: 50},
                )
            }
        )

        new_points, event = reset_hotel_activity(state, 2, round_number=1)
        assert new_points > 0  # Night 2 gives base 12 + tension bonus
        assert event.new_level == new_points
        assert event.cause == "night_advance_night_2"

    def test_calculate_action_cost(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # Hotel actions cost points
        assert calculate_action_cost(ActionType.WHISPER, state, char) == 1
        assert calculate_action_cost(ActionType.SHOW_THING, state, char) == 2
        assert calculate_action_cost(ActionType.LOCK_DOOR, state, char) == 1
        assert calculate_action_cost(ActionType.CORRUPT_ECHO, state, char) == 3

        # Player actions give hotel points
        assert calculate_action_cost(ActionType.EXAMINE, state, char) == 1
        assert calculate_action_cost(ActionType.SHOUT, state, char) == 1
        assert calculate_action_cost(ActionType.INTERCOM, state, char) == 2
        assert calculate_action_cost(ActionType.MOVE, state, char) == 0


class TestClockRules:
    """Test clock and timeline mechanics."""

    def test_advance_storm(self):
        state = create_test_state()

        result = advance_storm(state, 1)
        assert result.old_stage == 0
        assert result.new_stage == 1
        assert "wind_howls" in result.effects
        assert result.event is not None

    def test_storm_ticks_each_round_and_advances_on_threshold(self):
        state = create_test_state()
        initial_stage = state.storm.current_stage

        first = tick_clocks(state, 1)
        assert [event.event_type.value for event in first.events] == ["clock_tick"]
        assert first.storm_advanced is False
        state = fold_events(tuple(first.events), state)
        assert state.storm.rounds_at_stage == 1

        second = tick_clocks(state, 2)
        assert [event.event_type.value for event in second.events] == ["clock_tick"]
        assert second.storm_advanced is False
        state = fold_events(tuple(second.events), state)
        assert state.storm.rounds_at_stage == 2

        third = tick_clocks(state, 3)
        assert [event.event_type.value for event in third.events] == ["clock_tick", "storm_advance"]
        assert third.storm_advanced is True
        state = fold_events(tuple(third.events), state)
        assert state.storm.current_stage == initial_stage + 1
        assert state.storm.rounds_at_stage == 0

    def test_advance_storm_max_stage(self):
        state = create_test_state()
        state = state.model_copy(update={"storm": StormTimeline(current_stage=4, max_stage=4)})

        result = advance_storm(state, 1)
        assert result.old_stage == 4
        assert result.new_stage == 4
        assert len(result.effects) == 0
        assert result.event is None

    def test_get_storm_effects(self):
        assert get_storm_effects(0) == []
        assert "phone_lines_cut" in get_storm_effects(2)
        assert "complete_isolation" in get_storm_effects(4)

    def test_advance_night(self):
        state = create_test_state()

        result = advance_night(state, 1)
        assert result.old_night == 1
        assert result.new_night == 2
        assert result.hotel_activity_reset > 0
        assert result.event is not None

    def test_get_night_effects(self):
        effects = get_night_effects(1)
        assert effects["hotel_activity_base"] == 10
        assert effects["special"] == "orientation"

        effects = get_night_effects(7)
        assert effects["special"] == "final_night"

    def test_tick_clocks(self):
        state = create_test_state()
        state = state.model_copy(
            update={"clocks": {"test_clock": ClockState(name="test_clock", value=5, max_value=10)}}
        )

        result = tick_clocks(state, 1)
        assert len(result.events) >= 1  # At least clock tick
        # Find clock tick event
        clock_events = [
            event
            for event in result.events
            if event.event_type.value == "clock_tick" and event.clock_name == "test_clock"
        ]
        assert len(clock_events) == 1
        assert clock_events[0].old_value == 5
        assert clock_events[0].new_value == 6


class TestCommunicationRules:
    """Test communication resolution."""

    def test_resolve_talk(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        result = resolve_communication(state, char1, "talk", str(char2_id), "Hello", 1)
        assert len(result.events) > 0
        assert char2_id in result.witnesses
        assert result.degraded is False

    def test_resolve_shout(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()
        room_id2 = list(state.rooms.keys())[1]

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location.model_copy(update={"room_id": room_id2}),
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        result = resolve_communication(state, char1, "shout", "", "HELLO!", 1)
        assert len(result.events) > 0
        assert char2_id in result.witnesses  # Adjacent room hears shout

    def test_apply_phone_without_props_records_failed_call_events(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()
        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})
        action = ValidatedPhoneAction(
            actor_id=char1.character_id,
            target_id=char2_id,
            message="Are you there?",
            line_cut=True,
            failure_reason="no_phone",
        )

        events = apply_action(action, state)

        phone_events = [event for event in events if isinstance(event, PhoneEvent)]
        comm_events = [event for event in events if isinstance(event, CommunicationEvent)]
        assert len(phone_events) == 1
        assert phone_events[0].line_cut is True
        assert phone_events[0].failure_reason == "no_phone"
        assert comm_events == []

    def test_resolve_phone_line_cut(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        # Advance storm to cut phone lines
        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 2})}
        )

        result = resolve_communication(state, char1, "phone", str(char2_id), "Hello", 1)
        assert result.degraded is True
        assert result.degraded_reason == "phone_lines_down"
        # No communication event is created, so the recipient cannot see the message.
        assert not any(e.event_type.value == "communication" for e in result.events)

    def test_get_phone_line_status(self):
        state = create_test_state()

        status = get_phone_line_status(state)
        assert status["functional"] is True
        assert status["reason"] == "normal"

        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 2})}
        )
        status = get_phone_line_status(state)
        assert status["functional"] is False
        assert status["reason"] == "storm_damage"

    def test_get_intercom_status(self):
        state = create_test_state()
        zone_id = list(state.zones.keys())[0]

        status = get_intercom_status(state, zone_id)
        assert status["functional"] is True
        assert status["reason"] == "normal"

        state = state.model_copy(
            update={
                "hotel": state.hotel.model_copy(update={"activity_level_by_zone": {zone_id: 80}})
            }
        )
        status = get_intercom_status(state, zone_id)
        assert status["functional"] is False
        assert status["reason"] == "hotel_corruption"

    def test_calculate_degradation(self):
        state = create_test_state()

        degraded, reason = calculate_degradation(state, "phone")
        assert degraded is False
        assert reason is None

        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 2})}
        )
        degraded, reason = calculate_degradation(state, "phone")
        assert degraded is True
        assert reason == "storm_damage"

    def test_determine_witnesses_talk(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        witnesses = determine_witnesses(state, char1, "talk")
        assert char2_id in witnesses

    def test_determine_witnesses_shout(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()
        room_id2 = list(state.rooms.keys())[1]

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location.model_copy(update={"room_id": room_id2}),
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        witnesses = determine_witnesses(state, char1, "shout")
        assert char2_id in witnesses


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
