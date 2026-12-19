"""Tests for action validators and preconditions."""

from __future__ import annotations

import pytest

from backend.engine.models import (
    ActionType,
    JournalId,
    Location,
    LoreFactId,
    LoreTier,
    PreconditionError,
    PropId,
    PropType,
    RoomCondition,
    RoomId,
    WorldTruth,
    new_character_id,
    new_player_id,
    new_prop_id,
    new_room_id,
    new_session_id,
    new_zone_id,
)
from backend.engine.models.actions import (
    ActionDraft,
    ExamineActionDraft,
    MoveActionDraft,
    PhoneActionDraft,
    ShoutActionDraft,
    TalkActionDraft,
)
from backend.engine.models.lore import LoreFact, RevelationDAG
from backend.engine.models.state import (
    CharacterSheet,
    GameState,
    InventoryItem,
    JournalEntry,
    KnowledgeSet,
    Prop,
    Room,
    StormTimeline,
    Zone,
)
from backend.engine.rules.communication import get_intercom_status, get_phone_line_status
from backend.engine.validators import (
    check_communication_preconditions,
    check_examine_preconditions,
    check_movement_preconditions,
    check_read_journal_preconditions,
    check_share_preconditions,
    check_use_preconditions,
    validate_action,
)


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

    dag = RevelationDAG()
    dag.add_fact(lore_fact)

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
        lore_facts={LoreFactId("lore_1"): lore_fact},
        revelation_dag=dag,
    )


class TestMovementPreconditions:
    """Test movement precondition validation."""

    def test_valid_move_adjacent_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id2 = list(state.rooms.keys())[1]

        errors = check_movement_preconditions(char, room_id2, state)
        assert len(errors) == 0

    def test_invalid_move_same_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id1 = char.location.room_id

        errors = check_movement_preconditions(char, room_id1, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "already_in_room"

    def test_invalid_move_nonexistent_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        fake_room = RoomId("fake_room")

        errors = check_movement_preconditions(char, fake_room, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "invalid_target_room"

    def test_invalid_move_locked_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id2 = list(state.rooms.keys())[1]

        # Lock the room
        state = state.model_copy(
            update={
                "rooms": {
                    **state.rooms,
                    room_id2: state.rooms[room_id2].model_copy(
                        update={"is_locked": True, "lock_description": "Rusted shut"}
                    ),
                }
            }
        )

        errors = check_movement_preconditions(char, room_id2, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "room_locked"

    def test_invalid_move_incapacitated(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id2 = list(state.rooms.keys())[1]

        char = char.model_copy(update={"conditions": ["incapacitated"]})
        state = state.model_copy(update={"characters": {char.character_id: char}})

        errors = check_movement_preconditions(char, room_id2, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "incapacitated"


class TestCommunicationPreconditions:
    """Test communication precondition validation."""

    def test_valid_talk_same_room(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()

        # Add second character in same room
        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        errors = check_communication_preconditions(char1, char2_id, state, "talk")
        assert len(errors) == 0

    def test_invalid_talk_different_room(self):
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

        errors = check_communication_preconditions(char1, char2_id, state, "talk")
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "not_same_room"

    def test_phone_lines_cut_by_storm(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()

        # Advance storm to stage 2 (cuts phone lines)
        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 2})}
        )

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(update={"characters": {**state.characters, char2_id: char2}})

        # Add phones to both rooms
        phone_prop = Prop(
            prop_id=new_prop_id(),
            prop_type=PropType.PHONE,
            name="Phone",
            description="A rotary phone",
            room_id=char1.location.room_id,
        )
        state = state.model_copy(update={"props": {**state.props, phone_prop.prop_id: phone_prop}})

        errors = check_communication_preconditions(char1, char2_id, state, "phone")
        assert errors == []

        result = validate_action(
            PhoneActionDraft(
                actor_id=char1.character_id,
                target_id=char2_id,
                parameters={"message": "Call me back"},
            ),
            state,
        )
        assert not isinstance(result, list)
        assert result.action_type == ActionType.PHONE
        assert result.line_cut is True
        assert result.failure_reason == "phone_lines_down"

    def test_phone_without_phone_props_is_a_failed_attempt_not_validation_error(self):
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

        result = validate_action(
            PhoneActionDraft(
                actor_id=char1.character_id,
                target_id=char2_id,
                parameters={"message": "Call me back"},
            ),
            state,
        )

        assert not isinstance(result, list)
        assert result.action_type == ActionType.PHONE
        assert result.line_cut is True
        assert result.failure_reason == "no_phone"

    def test_intercom_requires_intercom_prop(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        zone_id = char1.location.zone_id

        errors = check_communication_preconditions(char1, zone_id, state, "intercom")
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "no_intercom"


class TestExaminePreconditions:
    """Test examine precondition validation."""

    def test_valid_examine_prop_in_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        prop_id = list(state.props.keys())[0]

        errors = check_examine_preconditions(char, str(prop_id), state)
        assert len(errors) == 0

    def test_invalid_examine_too_dark_no_light(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id = char.location.room_id

        # Make room dark
        state = state.model_copy(
            update={
                "rooms": {
                    **state.rooms,
                    room_id: state.rooms[room_id].model_copy(update={"lighting": "dark"}),
                }
            }
        )

        prop_id = list(state.props.keys())[0]
        errors = check_examine_preconditions(char, str(prop_id), state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "too_dark"

    def test_valid_examine_with_flashlight(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id = char.location.room_id
        prop_id = list(state.props.keys())[0]

        # Make room dark but give character a lit flashlight
        flashlight = Prop(
            prop_id=new_prop_id(),
            prop_type=PropType.FLASHLIGHT,
            name="Flashlight",
            description="A flashlight",
            room_id=None,
            carrier_id=char.character_id,
            state={"lit": True, "battery": 100},
        )
        char = char.model_copy(update={"inventory": [InventoryItem(prop_id=flashlight.prop_id)]})

        state = state.model_copy(
            update={
                "rooms": {
                    **state.rooms,
                    room_id: state.rooms[room_id].model_copy(update={"lighting": "dark"}),
                },
                "props": {**state.props, flashlight.prop_id: flashlight},
                "characters": {char.character_id: char},
            }
        )

        errors = check_examine_preconditions(char, str(prop_id), state)
        assert len(errors) == 0


class TestUsePreconditions:
    """Test use prop precondition validation."""

    def test_valid_use_prop_in_room(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        prop_id = list(state.props.keys())[0]

        errors = check_use_preconditions(char, prop_id, state)
        assert len(errors) == 0

    def test_invalid_use_prop_not_accessible(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id2 = list(state.rooms.keys())[1]

        # Move prop to different room
        prop_id = list(state.props.keys())[0]
        prop = state.props[prop_id]
        prop = prop.model_copy(update={"room_id": room_id2})
        state = state.model_copy(update={"props": {prop_id: prop}})

        errors = check_use_preconditions(char, prop_id, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "prop_not_accessible"

    def test_invalid_use_consumable_no_uses(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        prop_id = list(state.props.keys())[0]

        # Make prop consumable with 0 uses
        prop = state.props[prop_id]
        prop = prop.model_copy(update={"is_consumable": True, "uses_remaining": 0})
        state = state.model_copy(update={"props": {prop_id: prop}})

        errors = check_use_preconditions(char, prop_id, state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "no_uses_remaining"


class TestSharePreconditions:
    """Test share knowledge precondition validation."""

    def test_valid_share_same_room_known_facts(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2_id = new_character_id()
        lore_fact_id = LoreFactId("lore_1")

        # Give char1 the knowledge
        char1 = char1.model_copy(
            update={"knowledge": KnowledgeSet(known_lore_facts={lore_fact_id})}
        )

        char2 = CharacterSheet(
            character_id=char2_id,
            player_id=new_player_id(),
            name="Other Character",
            archetype="historian",
            location=char1.location,
            sanity=100,
        )
        state = state.model_copy(
            update={"characters": {**state.characters, char1.character_id: char1, char2_id: char2}}
        )

        errors = check_share_preconditions(char1, char2_id, [str(lore_fact_id)], state)
        assert len(errors) == 0

    def test_invalid_share_unknown_fact(self):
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

        errors = check_share_preconditions(char1, char2_id, ["unknown_fact"], state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "actor_unknown_facts"


class TestReadJournalPreconditions:
    """Test read journal precondition validation."""

    def test_valid_read_own_journal(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        entry_id = JournalId("journal_1")

        # Add journal entry by this character
        entry = JournalEntry(
            entry_id=entry_id,
            author_id=char.character_id,
            content="Test entry",
            round_written=1,
            location=char.location.room_id,
        )
        state = state.model_copy(update={"all_journal_entries": {entry_id: entry}})

        errors = check_read_journal_preconditions(char, entry_id, state)
        assert len(errors) == 0

    def test_invalid_read_nonexistent_journal(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        errors = check_read_journal_preconditions(char, "nonexistent", state)
        assert len(errors) == 1
        assert isinstance(errors[0], PreconditionError)
        assert errors[0].precondition == "entry_not_found"


class TestValidateAction:
    """Test the main validate_action dispatcher."""

    def test_validate_move_action(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        room_id2 = list(state.rooms.keys())[1]

        draft = MoveActionDraft(
            actor_id=char.character_id,
            target_id=room_id2,
        )

        result = validate_action(draft, state)
        assert not isinstance(result, list)
        assert result.action_type == ActionType.MOVE
        assert result.target_id == room_id2

    def test_validate_examine_action(self):
        state = create_test_state()
        char = list(state.characters.values())[0]
        prop_id = list(state.props.keys())[0]

        draft = ExamineActionDraft(
            actor_id=char.character_id,
            target_id=prop_id,
        )

        result = validate_action(draft, state)
        assert not isinstance(result, list)
        assert result.action_type == ActionType.EXAMINE
        assert result.accessible is True

    def test_validate_examine_scenario_named_prop_and_reject_inaccessible_prop(self):
        state = create_test_state()
        actor = list(state.characters.values())[0]
        prop = list(state.props.values())[0]
        renamed_prop = prop.model_copy(update={"prop_id": "guest_ledger"})
        state = state.model_copy(update={"props": {"guest_ledger": renamed_prop}})

        result = validate_action(
            ExamineActionDraft(actor_id=actor.character_id, target_id=PropId("guest_ledger")),
            state,
        )

        assert not isinstance(result, list)
        assert result.target_id == "guest_ledger"

        other_room = list(state.rooms.values())[1]
        inaccessible_prop = renamed_prop.model_copy(update={"room_id": other_room.room_id})
        state = state.model_copy(update={"props": {"guest_ledger": inaccessible_prop}})
        result = validate_action(
            ExamineActionDraft(actor_id=actor.character_id, target_id=PropId("guest_ledger")),
            state,
        )
        assert isinstance(result, list)
        assert isinstance(result[0], PreconditionError)
        assert result[0].precondition == "prop_not_accessible"

    def test_validate_talk_action(self):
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

        draft = TalkActionDraft(
            actor_id=char1.character_id,
            target_id=char2_id,
        )

        result = validate_action(draft, state)
        assert not isinstance(result, list)
        assert result.action_type == ActionType.TALK
        assert result.same_room is True

    def test_validate_shout_action(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        draft = ShoutActionDraft(
            actor_id=char.character_id,
            parameters={"message": "Hello!"},
        )

        result = validate_action(draft, state)
        assert not isinstance(result, list)
        assert result.action_type == ActionType.SHOUT
        assert result.message == "Hello!"

    def test_validate_invalid_action_missing_target(self):
        state = create_test_state()
        char = list(state.characters.values())[0]

        # Test with empty target_id
        draft = ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=char.character_id,
            target_id="",
        )

        result = validate_action(draft, state)
        assert isinstance(result, list)
        assert len(result) > 0
        assert result[0].code == "VALIDATION_ERROR"


class TestPhoneLineStatus:
    """Test phone line status calculation."""

    def test_phone_functional_clear_weather(self):
        state = create_test_state()
        status = get_phone_line_status(state)
        assert status["functional"] is True
        assert status["reason"] == "normal"

    def test_phone_cut_storm_stage_2(self):
        state = create_test_state()
        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 2})}
        )
        status = get_phone_line_status(state)
        assert status["functional"] is False
        assert status["reason"] == "storm_damage"

    def test_phone_degraded_storm_stage_1(self):
        state = create_test_state()
        state = state.model_copy(
            update={"storm": state.storm.model_copy(update={"current_stage": 1})}
        )
        status = get_phone_line_status(state)
        assert status["functional"] is True
        assert status["reason"] == "degraded"


class TestIntercomStatus:
    """Test intercom system status calculation."""

    def test_intercom_functional_normal(self):
        state = create_test_state()
        zone_id = list(state.zones.keys())[0]
        status = get_intercom_status(state, zone_id)
        assert status["functional"] is True
        assert status["reason"] == "normal"

    def test_intercom_degraded_high_zone_activity(self):
        state = create_test_state()
        zone_id = list(state.zones.keys())[0]
        state = state.model_copy(
            update={
                "hotel": state.hotel.model_copy(update={"activity_level_by_zone": {zone_id: 50}})
            }
        )
        status = get_intercom_status(state, zone_id)
        assert status["functional"] is True
        assert status["reason"] == "degraded"

    def test_intercom_cut_very_high_zone_activity(self):
        state = create_test_state()
        zone_id = list(state.zones.keys())[0]
        state = state.model_copy(
            update={
                "hotel": state.hotel.model_copy(update={"activity_level_by_zone": {zone_id: 80}})
            }
        )
        status = get_intercom_status(state, zone_id)
        assert status["functional"] is False
        assert status["reason"] == "hotel_corruption"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
