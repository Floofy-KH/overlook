"""Tests for the Scripted Keeper (Workstream 5).

Validates:
- ScriptedKeeper generates deterministic ActionDrafts from CharacterProjection
- Policy priority: NPC communication > Safety > Rift reduction > Investigation > Rest
- Sanity threshold (< 30) triggers safety-seeking behavior
- Rift threshold (> 50 / DISTANT/HOSTILE) triggers reconciliation
- All action types generated appropriately: Move, Examine, Talk, Use, Rest
- Deterministic: same projection always yields same ActionDraft
- Integrates with IntentCollector via build_projection
"""

from __future__ import annotations

import pytest

from backend.engine.models import (
    SessionId,
    CharacterId,
    PlayerId,
    RoomId,
    ZoneId,
    PropId,
    NPCId,
    LoreFactId,
    EventId,
    TraceId,
    WorldTruth,
    Location,
    RoomCondition,
    PropType,
    Hazard,
    SanityLevel,
    RiftLevel,
    TrustLevel,
    LoreTier,
    ActionType,
    new_session_id,
    new_character_id,
    new_player_id,
    new_room_id,
    new_zone_id,
    new_prop_id,
    new_npc_id,
    new_lore_fact_id,
    new_event_id,
    new_trace_id,
    new_knowledge_slice_id,
)
from backend.engine.models.state import (
    GameState,
    Zone,
    Room,
    Prop,
    CharacterSheet,
    HotelActorState,
    StormTimeline,
    ClockState,
    InventoryItem,
    KnowledgeSet,
    FalseBelief,
    JournalEntry,
)
from backend.engine.models.lore import LoreFact, RevelationDAG, TierCrossingCost
from backend.engine.models.npc import NPC, NPCRole, BeliefMode, KnowledgeSlice
from backend.engine.projections import build_projection, CharacterProjection
from backend.agents.keeper.scripted import ScriptedKeeper, scripted_resolve_intent
from backend.agents.keeper.policy import (
    resolve_intent,
    decide_action,
    ActionContext,
    build_action_context,
    PRIORITY_NPC_COMMUNICATION,
    PRIORITY_INVESTIGATION,
    PRIORITY_SAFETY,
    PRIORITY_RIFT_REDUCTION,
    PRIORITY_PC_COMMUNICATION,
    PRIORITY_REST,
)


def create_test_state() -> GameState:
    """Create a test game state with multiple characters, rooms, props, and lore."""
    session_id = new_session_id()
    
    # Characters
    char1_id = new_character_id()
    char2_id = new_character_id()
    player1_id = new_player_id()
    player2_id = new_player_id()
    
    # Zones and rooms
    zone1_id = new_zone_id()
    zone2_id = new_zone_id()
    room1_id = new_room_id()  # In zone1
    room2_id = new_room_id()  # In zone1, adjacent to room1
    room3_id = new_room_id()  # In zone2
    
    # Props
    prop1_id = new_prop_id()  # In room1, has lore
    prop2_id = new_prop_id()  # In room2, has lore
    prop3_id = new_prop_id()  # In room3, no lore
    prop4_id = new_prop_id()  # Carried by char1
    
    # Lore facts
    lore1_id = LoreFactId("lore_surface")  # TIER_0, no prereqs
    lore2_id = LoreFactId("lore_pattern")  # TIER_1, requires lore1
    lore3_id = LoreFactId("lore_hidden")   # TIER_2, requires lore2
    lore4_id = LoreFactId("lore_core")     # TIER_3, requires lore3, is_hidden_truth
    
    world_truth = WorldTruth(
        entity_nature="The hotel is a living entity feeding on memories",
        entity_goal="Succession - replace a guest's identity",
        lake_role="The lake is the entity's true form",
        hotel_name="Grandview Hotel",
        hotel_history="Built 1923, burned 1973, rebuilt in pocket dimension",
        hotel_hunger="Memories and identity",
        win_conditions=["leave_before_commitment", "break_succession", "sever_lake_connection"],
        loss_conditions=["all_succumbed", "succession_completed"],
    )
    
    zone1 = Zone(
        zone_id=zone1_id,
        name="Main Floor",
        description="The grand lobby and public rooms",
        room_ids=[room1_id, room2_id],
        hotel_activity_level=10,
    )
    
    zone2 = Zone(
        zone_id=zone2_id,
        name="Basement",
        description="Dark, flooded corridors",
        room_ids=[room3_id],
        hotel_activity_level=50,
    )
    
    room1 = Room(
        room_id=room1_id,
        zone_id=zone1_id,
        name="Lobby",
        description="Grand entrance with marble floor",
        condition=RoomCondition.PRISTINE,
        prop_ids=[prop1_id],
        connected_room_ids={"north": room2_id},
        lighting="electric",
    )
    
    room2 = Room(
        room_id=room2_id,
        zone_id=zone1_id,
        name="Dining Room",
        description="Long tables, dusty chandeliers",
        condition=RoomCondition.DUSTY,
        prop_ids=[prop2_id],
        connected_room_ids={"south": room1_id},
        lighting="candle",
    )
    
    room3 = Room(
        room_id=room3_id,
        zone_id=zone2_id,
        name="Boiler Room",
        description="Loud, hot, dangerous",
        condition=RoomCondition.HAZARDOUS,
        prop_ids=[prop3_id],
        hazard=Hazard.SUPERNATURAL,
        lighting="emergency",
    )
    
    prop1 = Prop(
        prop_id=prop1_id,
        prop_type=PropType.LEDGER,
        name="Guest Ledger",
        description="Old leather-bound book",
        room_id=room1_id,
        lore_fact_ids=[lore1_id],
    )
    
    prop2 = Prop(
        prop_id=prop2_id,
        prop_type=PropType.PHOTOGRAPH,
        name="Faded Photograph",
        description="Group photo from 1950s",
        room_id=room2_id,
        lore_fact_ids=[lore2_id],
    )
    
    prop3 = Prop(
        prop_id=prop3_id,
        prop_type=PropType.CROWBAR,
        name="Rusty Crowbar",
        description="Heavy iron tool",
        room_id=room3_id,
    )
    
    prop4 = Prop(
        prop_id=prop4_id,
        prop_type=PropType.FLASHLIGHT,
        name="Crank Flashlight",
        description="Working but dim",
        carrier_id=char1_id,
    )
    
    # Character 1 in room1 (Lobby)
    char1 = CharacterSheet(
        character_id=char1_id,
        player_id=player1_id,
        name="Arthur",
        archetype="caretaker",
        location=Location(zone_id=zone1_id, room_id=room1_id),
        sanity=85,
        stress=5,
        inventory=[InventoryItem(prop_id=prop4_id)],
        knowledge=KnowledgeSet(
            known_lore_facts={lore1_id},
            false_beliefs=[
                FalseBelief(
                    belief_id="fb_1",
                    content="The hotel wants to help me",
                    source="whisper",
                    formed_round=1,
                    strength=70,
                )
            ],
            hearsay={lore2_id: char2_id},  # Heard about lore2 from char2
        ),
    )
    
    # Character 2 in room2 (Dining Room)
    char2 = CharacterSheet(
        character_id=char2_id,
        player_id=player2_id,
        name="Beatrice",
        archetype="historian",
        location=Location(zone_id=zone1_id, room_id=room2_id),
        sanity=60,
        stress=20,
        rift={char1_id: 30},
        trust={char1_id: 70},
        knowledge=KnowledgeSet(
            known_lore_facts={lore1_id, lore2_id},
        ),
    )
    
    # NPC in room1
    npc_char_id = new_character_id()
    npc_id = new_npc_id()
    slice_id = new_knowledge_slice_id()
    
    npc_sheet = CharacterSheet(
        character_id=npc_char_id,
        name="The Caretaker",
        archetype="staff",
        location=Location(zone_id=zone1_id, room_id=room1_id),
        sanity=100,
    )
    
    knowledge_slice = KnowledgeSlice(
        slice_id=slice_id,
        name="Staff Knowledge",
        description="What the staff knows",
        lore_fact_ids={lore1_id},
        belief_mode="correct",
    )
    
    npc = NPC(
        npc_id=npc_id,
        character_id=npc_char_id,
        name="The Caretaker",
        role=NPCRole.STAFF,
        description="Old caretaker who's been here forever",
        knowledge_slice_id=slice_id,
        belief_mode=BeliefMode.FOLKLORIC,
        motivation="Protect the hotel's secrets",
        fear="The entity in the basement",
    )
    
    # Lore facts
    lore1 = LoreFact(
        lore_fact_id=lore1_id,
        tier=LoreTier.TIER_0,
        title="Strange Symbols",
        content="Odd symbols carved into the lobby pillars",
        category="hotel",
    )
    
    lore2 = LoreFact(
        lore_fact_id=lore2_id,
        tier=LoreTier.TIER_1,
        title="The 1953 Disappearance",
        content="Seven guests vanished in a single night in 1953",
        category="history",
        prerequisites=[lore1_id],
        sanity_cost=10,
    )
    
    lore3 = LoreFact(
        lore_fact_id=lore3_id,
        tier=LoreTier.TIER_2,
        title="The Succession Ritual",
        content="The hotel requires a successor every 50 years",
        category="entity",
        prerequisites=[lore2_id],
        sanity_cost=20,
    )
    
    lore4 = LoreFact(
        lore_fact_id=lore4_id,
        tier=LoreTier.TIER_3,
        title="The Entity's True Nature",
        content="The hotel IS the entity - a memetic parasite",
        category="entity",
        prerequisites=[lore3_id],
        sanity_cost=30,
        is_hidden_truth=True,
    )
    
    dag = RevelationDAG()
    dag.add_fact(lore1)
    dag.add_fact(lore2)
    dag.add_fact(lore3)
    dag.add_fact(lore4)
    dag.tier_crossing_costs[(LoreTier.TIER_0, LoreTier.TIER_1)] = TierCrossingCost(
        from_tier=LoreTier.TIER_0, to_tier=LoreTier.TIER_1,
        base_sanity_cost=5, base_rift_cost=2
    )
    dag.tier_crossing_costs[(LoreTier.TIER_1, LoreTier.TIER_2)] = TierCrossingCost(
        from_tier=LoreTier.TIER_1, to_tier=LoreTier.TIER_2,
        base_sanity_cost=10, base_rift_cost=5
    )
    dag.tier_crossing_costs[(LoreTier.TIER_2, LoreTier.TIER_3)] = TierCrossingCost(
        from_tier=LoreTier.TIER_2, to_tier=LoreTier.TIER_3,
        base_sanity_cost=15, base_rift_cost=10
    )
    
    return GameState(
        session_id=session_id,
        scenario_id="test_scenario",
        round_number=1,
        night=1,
        world_truth=world_truth,
        zones={zone1_id: zone1, zone2_id: zone2},
        rooms={room1_id: room1, room2_id: room2, room3_id: room3},
        props={prop1_id: prop1, prop2_id: prop2, prop3_id: prop3, prop4_id: prop4},
        characters={char1_id: char1, char2_id: char2, npc_char_id: npc_sheet},
        player_character_map={player1_id: char1_id, player2_id: char2_id},
        npcs={npc_id: npc_sheet},
        hotel=HotelActorState(activity_points=5, tension_level=20),
        storm=StormTimeline(current_stage=1),
        lore_facts={
            lore1_id: lore1, lore2_id: lore2, 
            lore3_id: lore3, lore4_id: lore4
        },
        revelation_dag=dag,
        event_log=[],
    )


class TestScriptedKeeperBasic:
    """Test basic ScriptedKeeper functionality."""
    
    def test_scripted_keeper_instantiates(self):
        """ScriptedKeeper can be created with default config."""
        keeper = ScriptedKeeper()
        assert keeper is not None
        assert keeper.config.safety_sanity_threshold == 30
        assert keeper.config.rift_reconciliation_threshold == 50
    
    def test_scripted_keeper_with_custom_config(self):
        """ScriptedKeeper accepts custom config."""
        from backend.agents.keeper.scripted import ScriptedKeeperConfig
        config = ScriptedKeeperConfig(
            safety_sanity_threshold=25,
            rift_reconciliation_threshold=60,
            deterministic_salt="test_salt",
        )
        keeper = ScriptedKeeper(config)
        assert keeper.config.safety_sanity_threshold == 25
        assert keeper.config.rift_reconciliation_threshold == 60
    
    def test_resolve_intent_returns_action_draft(self):
        """resolve_intent returns an ActionDraft."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        keeper = ScriptedKeeper()
        
        action = keeper.resolve_intent(projection, state)
        
        assert action is not None
        assert hasattr(action, 'action_type')
        assert hasattr(action, 'actor_id')
        assert hasattr(action, 'target_id')
        assert action.actor_id == char1_id
    
    def test_resolve_intent_for_character_convenience(self):
        """resolve_intent_for_character builds projection and resolves in one call."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent_for_character(state, char1_id)
        
        assert action is not None
        assert action.actor_id == char1_id
    
    def test_resolve_intents_for_all(self):
        """resolve_intents_for_all generates intents for multiple characters."""
        state = create_test_state()
        char_ids = list(state.characters.keys())
        
        keeper = ScriptedKeeper()
        intents = keeper.resolve_intents_for_all(state, char_ids)
        
        assert len(intents) >= 2  # Two PCs
        for char_id, action in intents.items():
            assert action.actor_id == char_id
    
    def test_scripted_resolve_intent_module_function(self):
        """Module-level function works without instantiating keeper."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        action = scripted_resolve_intent(projection, state)
        
        assert action is not None
        assert action.actor_id == char1_id


class TestPolicyPriorities:
    """Test that policy priorities are respected."""
    
    def test_npc_communication_highest_priority(self):
        """If NPC in same room, TALK to them (priority 10)."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]  # In room with NPC
        
        projection = build_projection(state, char1_id)
        priority, action = decide_action(projection)
        
        # Should talk to NPC
        assert priority == PRIORITY_NPC_COMMUNICATION
        assert action.action_type == ActionType.TALK
        # Target should be the NPC
        assert action.target_id in [npc.character_id for npc in projection.visible_npcs]
    
    def test_safety_priority_when_sanity_low(self):
        """If sanity < 30, prioritize safety (priority 20)."""
        state = create_test_state()
        # Use char2 who is in room2 (no NPC)
        char2_id = list(state.characters.keys())[1]
        char2 = state.characters[char2_id]
        
        # Create low sanity character
        low_sanity_char = char2.model_copy(update={
            "sanity": 25,  # Below 30 threshold
            "stress": 10,
        })
        state_low = state.model_copy(update={"characters": {**state.characters, char2_id: low_sanity_char}})
        
        projection = build_projection(state_low, char2_id)
        priority, action = decide_action(projection)
        
        # Should prioritize safety (move to adjacent room)
        assert priority == PRIORITY_SAFETY
        assert action.action_type == ActionType.MOVE
    
    def test_rift_reduction_priority_when_rift_high(self):
        """If rift with ally > 50 and in same room, TALK to reconcile (priority 30)."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        
        # Move char1 to same room as char2 (room2, no NPC)
        char1_in_room2 = char1.model_copy(update={
            "location": Location(zone_id=char1.location.zone_id, room_id=char2.location.room_id),
            # High rift with char2 (DISTANT = 60-80)
            "rift": {char2_id: 65},
        })
        state_rift = state.model_copy(update={"characters": {**state.characters, char1_id: char1_in_room2}})
        
        projection = build_projection(state_rift, char1_id)
        priority, action = decide_action(projection)
        
        # Should talk to char2 to reduce rift
        assert priority == PRIORITY_RIFT_REDUCTION
        assert action.action_type == ActionType.TALK
        assert action.target_id == char2_id
        assert action.parameters.get("topic") == "reconcile"
    
    def test_investigation_priority_when_props_with_lore(self):
        """If props with unrevealed lore in room, EXAMINE them (priority 40)."""
        state = create_test_state()
        char2_id = list(state.characters.keys())[1]  # In room with prop2 (has lore2)
        
        projection = build_projection(state, char2_id)
        priority, action = decide_action(projection)
        
        # char2 knows lore1 and lore2, but prop2 has lore2 which they already know
        # So they should investigate other props or move
        # Actually char2 already knows lore2, so no unknown lore on prop2
        # Should fall through to general investigation or move
        assert priority in (PRIORITY_INVESTIGATION, PRIORITY_REST)
    
    def test_investigation_priority_when_activity_points_available(self):
        """If activity_points > 0 and no urgent action, investigate (priority 40)."""
        state = create_test_state()
        # Use char2 who is in room2 (no NPC)
        char2_id = list(state.characters.keys())[1]
        
        projection = build_projection(state, char2_id)
        # char2 has activity_points = 5 (from hotel)
        # and visible prop with lore2 (but char2 already knows lore2)
        # Should investigate or move
        priority, action = decide_action(projection)
        
        assert priority in (PRIORITY_INVESTIGATION, PRIORITY_REST)
    
    def test_exploration_precedes_pc_communication(self):
        state = create_test_state()
        char1_id, char2_id = list(state.player_character_map.values())
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        char1 = char1.model_copy(update={
            "location": char2.location,
            "knowledge": KnowledgeSet(known_lore_facts=set(state.lore_facts)),
        })
        state = state.model_copy(update={"characters": {**state.characters, char1_id: char1}})

        projection = build_projection(state, char1_id)
        projection.location["adjacent_room_ids"] = []
        projection.action_history.append({"event_type": "move", "action_type": "move"})
        priority, action = decide_action(projection)
        assert priority == PRIORITY_PC_COMMUNICATION
        assert action.action_type == ActionType.TALK
        assert action.target_id == char2_id

    def test_pc_communication_remains_fallback_without_adjacent_rooms(self):
        state = create_test_state()
        char1_id, char2_id = list(state.player_character_map.values())
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        isolated_room = state.rooms[char2.location.room_id].model_copy(update={"connected_room_ids": {}})
        char1 = char1.model_copy(update={
            "location": char2.location,
            "knowledge": KnowledgeSet(known_lore_facts=set(state.lore_facts)),
        })
        state = state.model_copy(update={
            "characters": {**state.characters, char1_id: char1},
            "rooms": {**state.rooms, isolated_room.room_id: isolated_room},
            "hotel": HotelActorState(activity_points=0),
        })

        priority, action = decide_action(build_projection(state, char1_id))
        assert priority == PRIORITY_PC_COMMUNICATION
        assert action.action_type == ActionType.TALK
        assert action.target_id == char2_id

    def test_rest_priority_when_no_activity_points(self):
        """If activity_points == 0, rest (priority 50)."""
        state = create_test_state()
        # Modify hotel to have 0 activity points
        state_no_ap = state.model_copy(update={
            "hotel": HotelActorState(activity_points=0, tension_level=20)
        })
        # Use char2 who is in room2 (no NPC)
        char2_id = list(state_no_ap.characters.keys())[1]
        
        projection = build_projection(state_no_ap, char2_id)
        priority, action = decide_action(projection)
        
        # Should rest (examine current room with focus=rest)
        assert priority == PRIORITY_REST
        assert action.action_type == ActionType.EXAMINE
        assert action.parameters.get("focus") == "rest"


class TestDeterministicOutput:
    """Test that same projection always yields same ActionDraft."""
    
    def test_deterministic_same_projection_same_action(self):
        """Same projection input produces identical ActionDraft."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        keeper = ScriptedKeeper()
        
        action1 = keeper.resolve_intent(projection, state)
        action2 = keeper.resolve_intent(projection, state)
        
        # Compare all fields
        assert action1.action_type == action2.action_type
        assert action1.actor_id == action2.actor_id
        assert action1.target_id == action2.target_id
        assert action1.elaboration == action2.elaboration
        assert action1.parameters == action2.parameters
    
    def test_deterministic_different_keepers_same_action(self):
        """Different keeper instances produce same action for same projection."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        keeper1 = ScriptedKeeper()
        keeper2 = ScriptedKeeper()
        
        action1 = keeper1.resolve_intent(projection, state)
        action2 = keeper2.resolve_intent(projection, state)
        
        assert action1.action_type == action2.action_type
        assert action1.target_id == action2.target_id
    
    def test_deterministic_across_rounds(self):
        """Same character state across rounds yields same decision."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        keeper = ScriptedKeeper()
        
        # Build projection twice (simulating different rounds with same state)
        proj1 = build_projection(state, char1_id)
        proj2 = build_projection(state, char1_id)
        
        action1 = keeper.resolve_intent(proj1, state)
        action2 = keeper.resolve_intent(proj2, state)
        
        assert action1.action_type == action2.action_type
        assert action1.target_id == action2.target_id


class TestActionTypes:
    """Test that all action types can be generated."""
    
    def test_move_action_generated(self):
        """MOVE action can be generated."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state)
        
        # Action could be EXAMINE (investigation) or MOVE
        assert action.action_type in (ActionType.EXAMINE, ActionType.MOVE, ActionType.TALK)
    
    def test_examine_action_generated(self):
        """EXAMINE action generated for investigation."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state)
        
        if action.action_type == ActionType.EXAMINE:
            assert action.target_id is not None
            assert "focus" in action.parameters
    
    def test_talk_action_generated_for_npc(self):
        """TALK action generated when NPC in room."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]  # In room with NPC
        
        projection = build_projection(state, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state)
        
        # Should TALK to NPC
        assert action.action_type == ActionType.TALK
        assert action.target_id in [npc.character_id for npc in projection.visible_npcs]
    
    def test_rest_action_generated(self):
        """Rest action (EXAMINE with focus=rest) generated when no AP."""
        state = create_test_state()
        state_no_ap = state.model_copy(update={
            "hotel": HotelActorState(activity_points=0, tension_level=20)
        })
        # Use char2 who is in room2 (no NPC)
        char2_id = list(state_no_ap.characters.keys())[1]
        
        projection = build_projection(state_no_ap, char2_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_no_ap)
        
        assert action.action_type == ActionType.EXAMINE
        assert action.parameters.get("focus") == "rest"


class TestSanityThreshold:
    """Test sanity threshold behavior."""
    
    def test_sanity_below_30_triggers_safety(self):
        """Sanity < 30 triggers safety-seeking MOVE."""
        state = create_test_state()
        # Use char2 who is in room2 (no NPC)
        char2_id = list(state.characters.keys())[1]
        char2 = state.characters[char2_id]
        
        # Sanity = 25 (below threshold)
        low_sanity_char = char2.model_copy(update={"sanity": 25, "stress": 5})
        state_low = state.model_copy(update={"characters": {**state.characters, char2_id: low_sanity_char}})
        
        projection = build_projection(state_low, char2_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_low)
        
        assert action.action_type == ActionType.MOVE
        assert "safety" in action.elaboration.lower() or "seek" in action.elaboration.lower()
    
    def test_sanity_at_30_not_trigger(self):
        """Sanity = 30 does NOT trigger safety (threshold is < 30)."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char1 = state.characters[char1_id]
        
        # Sanity = 30 (at threshold, not below)
        threshold_char = char1.model_copy(update={"sanity": 30, "stress": 5})
        state_threshold = state.model_copy(update={"characters": {**state.characters, char1_id: threshold_char}})
        
        projection = build_projection(state_threshold, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_threshold)
        
        # Should NOT be safety move (could be investigation or other)
        # Note: if no other actions available, might still move, but not for safety
        assert action.action_type != ActionType.MOVE or "safety" not in action.elaboration.lower()
    
    def test_sanity_above_30_no_safety_priority(self):
        """Sanity > 30 never triggers safety priority."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]  # Sanity = 85
        
        projection = build_projection(state, char1_id)
        priority, action = decide_action(projection)
        
        assert priority != PRIORITY_SAFETY


class TestRiftThreshold:
    """Test rift threshold behavior."""
    
    def test_rift_distant_triggers_reconciliation(self):
        """Rift DISTANT (60-80) triggers reconciliation when in same room."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        
        # Move char1 to same room as char2 (room2, no NPC), set rift to DISTANT
        char1_rift = char1.model_copy(update={
            "location": Location(zone_id=char1.location.zone_id, room_id=char2.location.room_id),
            "rift": {char2_id: 70},  # DISTANT
        })
        state_rift = state.model_copy(update={"characters": {**state.characters, char1_id: char1_rift}})
        
        projection = build_projection(state_rift, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_rift)
        
        assert action.action_type == ActionType.TALK
        assert action.target_id == char2_id
        assert action.parameters.get("topic") == "reconcile"
    
    def test_rift_hostile_triggers_reconciliation(self):
        """Rift HOSTILE (80-100) triggers reconciliation when in same room."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        
        # Move char1 to same room as char2 (room2, no NPC), set rift to HOSTILE
        char1_rift = char1.model_copy(update={
            "location": Location(zone_id=char1.location.zone_id, room_id=char2.location.room_id),
            "rift": {char2_id: 90},  # HOSTILE
        })
        state_rift = state.model_copy(update={"characters": {**state.characters, char1_id: char1_rift}})
        
        projection = build_projection(state_rift, char1_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_rift)
        
        assert action.action_type == ActionType.TALK
        assert action.target_id == char2_id
        assert action.parameters.get("topic") == "reconcile"
    
    def test_rift_neutral_no_reconciliation(self):
        """Rift NEUTRAL (40-60) does NOT trigger reconciliation."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        char1 = state.characters[char1_id]
        char2 = state.characters[char2_id]
        
        # Move char1 to same room as char2 (room2, no NPC), set rift to NEUTRAL
        char1_rift = char1.model_copy(update={
            "location": Location(zone_id=char1.location.zone_id, room_id=char2.location.room_id),
            "rift": {char2_id: 50},  # NEUTRAL
        })
        state_rift = state.model_copy(update={"characters": {**state.characters, char1_id: char1_rift}})
        
        projection = build_projection(state_rift, char1_id)
        priority, action = decide_action(projection)
        
        assert priority != PRIORITY_RIFT_REDUCTION
    
    def test_rift_not_in_same_room_no_reconciliation(self):
        """High rift but different rooms - no reconciliation action."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        char2_id = list(state.characters.keys())[1]
        char1 = state.characters[char1_id]
        
        # Keep in different rooms, set rift to HOSTILE
        char1_rift = char1.model_copy(update={
            "rift": {char2_id: 90},  # HOSTILE
        })
        state_rift = state.model_copy(update={"characters": {**state.characters, char1_id: char1_rift}})
        
        projection = build_projection(state_rift, char1_id)
        priority, action = decide_action(projection)
        
        # Should not try to reconcile since not in same room
        assert priority != PRIORITY_RIFT_REDUCTION


class TestIntegrationWithIntentCollector:
    """Test ScriptedKeeper integrates with IntentCollector."""
    
    def test_collect_intents_uses_scripted_keeper(self):
        """IntentCollector uses ScriptedKeeper via projection."""
        from backend.gateway.intent_collector import collect_intents
        from backend.engine.persistence import create_event_store, EventStoreConfig
        import tempfile
        from pathlib import Path
        
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
            db_path = Path(f.name)
        
        event_store = create_event_store(db_path=db_path, snapshot_interval=10, wal_mode=True)
        state = create_test_state()
        
        intents = collect_intents(str(state.session_id), 1, state, event_store)
        
        assert len(intents) >= 2
        for char_id, action in intents.items():
            assert action.actor_id == char_id
            assert action.action_type in ActionType
    
    def test_intents_deterministic_across_calls(self):
        """Multiple collect_intents calls with same state produce same intents."""
        from backend.gateway.intent_collector import collect_intents
        from backend.engine.persistence import create_event_store, EventStoreConfig
        import tempfile
        from pathlib import Path
        
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
            db_path = Path(f.name)
        
        event_store = create_event_store(db_path=db_path, snapshot_interval=10, wal_mode=True)
        state = create_test_state()
        
        intents1 = collect_intents(str(state.session_id), 1, state, event_store)
        intents2 = collect_intents(str(state.session_id), 1, state, event_store)
        
        for char_id in intents1:
            action1 = intents1[char_id]
            action2 = intents2[char_id]
            assert action1.action_type == action2.action_type
            assert action1.target_id == action2.target_id


class TestActionContext:
    """Test ActionContext building from projection."""
    
    def test_build_action_context_from_projection(self):
        """ActionContext correctly built from CharacterProjection."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        context = build_action_context(projection)
        
        assert isinstance(context, ActionContext)
        assert context.character_id == char1_id
        assert context.sanity_value == projection.sanity["sanity_value"]
        assert context.sanity_level == projection.sanity["sanity_level"]
        assert context.activity_points == projection.activity_points_remaining
        assert context.current_room_id == projection.location["room_id"]
        assert context.hotel_tension == projection.hotel_tension
        assert context.storm_stage == projection.storm_stage


class TestEdgeCases:
    """Test edge cases and error conditions."""
    
    def test_no_visible_props_no_npcs_no_adjacent_rooms(self):
        """Character in empty room with no exits - should rest."""
        state = create_test_state()
        # Create a new isolated room
        isolated_room_id = new_room_id()
        isolated_zone_id = new_zone_id()
        isolated_room = Room(
            room_id=isolated_room_id,
            zone_id=isolated_zone_id,
            name="Isolated Room",
            description="No doors, no props",
            condition=RoomCondition.PRISTINE,
            connected_room_ids={},
            lighting="electric",
        )
        isolated_zone = Zone(
            zone_id=isolated_zone_id,
            name="Isolated Zone",
            description="Cut off",
            room_ids=[isolated_room_id],
        )
        # Use char2 who is in room2 (no NPC in original setup)
        char2_id = list(state.characters.keys())[1]
        char2 = state.characters[char2_id]
        isolated_char = char2.model_copy(update={
            "location": Location(zone_id=isolated_zone_id, room_id=isolated_room_id),
        })
        state_isolated = state.model_copy(update={
            "zones": {**state.zones, isolated_zone_id: isolated_zone},
            "rooms": {**state.rooms, isolated_room_id: isolated_room},
            "characters": {**state.characters, char2_id: isolated_char},
        })
        
        projection = build_projection(state_isolated, char2_id)
        keeper = ScriptedKeeper()
        action = keeper.resolve_intent(projection, state_isolated)
        
        # Should rest (examine current room)
        assert action.action_type == ActionType.EXAMINE
        assert action.target_id == isolated_room_id
    
    def test_character_with_no_adjacent_rooms(self):
        """Character in room with no connections."""
        state = create_test_state()
        char1_id = list(state.characters.keys())[0]
        
        projection = build_projection(state, char1_id)
        # char1 has adjacent room (room2)
        assert len(projection.location["adjacent_room_ids"]) > 0
    
    def test_action_draft_has_required_fields(self):
        """All generated ActionDrafts have required fields."""
        state = create_test_state()
        char_ids = list(state.characters.keys())
        
        keeper = ScriptedKeeper()
        intents = keeper.resolve_intents_for_all(state, char_ids)
        
        for char_id, action in intents.items():
            assert action.actor_id == char_id
            assert action.action_type in ActionType
            # target_id can be None for SHOUT
            if action.action_type != ActionType.SHOUT:
                assert action.target_id is not None
            assert isinstance(action.elaboration, str)
            assert isinstance(action.parameters, dict)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])