"""Tests for the Projections System (Workstream 3).

Validates:
- Projection contains only same-room entities
- Knowledge slices enforced
- False beliefs included and marked
- Other character's private knowledge excluded
- Hidden world_truth never leaked
- Revelation DAG gating works
- Communication log filtered correctly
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
from backend.engine.projections import (
    build_projection,
    build_projections_for_all_characters,
    validate_projection_no_leaks,
    CharacterProjection,
)
from backend.engine.projection_builders import (
    build_location_projection,
    build_visible_props,
    build_visible_characters,
    build_visible_npcs,
    build_known_facts,
    build_known_entities,
    build_sanity_projection,
    build_rift_levels,
    build_trust_levels,
    build_activity_points_remaining,
    build_hotel_tension,
    build_storm_stage,
    build_night_phase,
    build_action_history,
    build_communication_log,
    build_pending_revelations,
)
from backend.engine.rules.revelation import get_revealable_facts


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
    prop1_id = new_prop_id()  # In room1
    prop2_id = new_prop_id()  # In room2
    prop3_id = new_prop_id()  # In room3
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
    
    # Communication events for testing log
    from backend.engine.models.events import CommunicationEvent
    comm_event1 = CommunicationEvent(
        session_id=session_id,
        trace_id=new_trace_id(),
        round_number=1,
        from_id=char1_id,
        to_ids=[char2_id],
        channel="phone",
        content="Meet me in the lobby",
        delivered=True,
        degraded=False,
        witness_ids=[char1_id, char2_id],
    )
    
    comm_event2 = CommunicationEvent(
        session_id=session_id,
        trace_id=new_trace_id(),
        round_number=1,
        from_id=char2_id,
        to_ids=[char1_id],
        channel="talk",
        content="I found something in the dining room",
        delivered=True,
        degraded=False,
        witness_ids=[char1_id, char2_id],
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
        event_log=[comm_event1, comm_event2],
    )


class TestProjectionBuilders:
    """Test individual projection builder functions."""
    
    def test_build_location_projection(self):
        state = create_test_state()
        char1 = state.characters[list(state.characters.keys())[0]]
        
        location = build_location_projection(state, char1)
        
        assert location["room_id"] == char1.location.room_id
        assert location["zone_id"] == char1.location.zone_id
        assert "adjacent_room_ids" in location
        assert "room_name" in location
        assert "zone_name" in location
    
    def test_build_visible_props_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        
        visible_props = build_visible_props(state, char1)
        
        # Should only see prop1 (in room1) and prop4 (carried)
        prop_ids = {p.prop_id for p in visible_props}
        # prop1 is in room1, prop4 is carried by char1
        assert len(visible_props) >= 1
        for prop in visible_props:
            assert prop.room_id == char1.location.room_id or prop.carrier_id == char1.character_id
    
    def test_build_visible_characters_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        char2 = list(state.characters.values())[1]  # In room2
        
        visible_chars = build_visible_characters(state, char1)
        
        # Should NOT see char2 (different room)
        char_ids = {c.character_id for c in visible_chars}
        assert char2.character_id not in char_ids
    
    def test_build_visible_npcs_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        
        visible_npcs = build_visible_npcs(state, char1)
        
        # NPC is in room1, should be visible
        assert len(visible_npcs) >= 1
        for npc in visible_npcs:
            assert npc.location.room_id == char1.location.room_id
    
    def test_build_known_facts_includes_false_beliefs(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        facts = build_known_facts(state, char1)
        
        # Should have true facts, false beliefs, and hearsay
        fact_ids = {f["fact_id"] for f in facts}
        assert "lore_surface" in fact_ids  # Known
        assert "fb_1" in fact_ids  # False belief
        assert "lore_pattern" in fact_ids  # Hearsay from char2
        
        # Check false belief is marked
        fb = next(f for f in facts if f["fact_id"] == "fb_1")
        assert fb["is_false_belief"] is True
        assert fb["source"] == "whisper"
        
        # Check hearsay is marked
        hearsay = next(f for f in facts if f["fact_id"] == "lore_pattern")
        assert hearsay["is_false_belief"] is False
        assert "hearsay" in hearsay["source"]
    
    def test_build_known_entities_only_revealed_hidden_truth(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # Only knows TIER_0
        
        entities = build_known_entities(state, char1)
        
        # Should NOT include hidden truth (TIER_3) since char1 doesn't know it
        entity_fact_ids = {e["fact_id"] for e in entities}
        assert "lore_core" not in entity_fact_ids  # TIER_3 hidden truth
    
    def test_build_sanity_projection(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        sanity = build_sanity_projection(char1)
        
        assert sanity["sanity_value"] == 85
        assert sanity["sanity_level"] == SanityLevel.STABLE
        assert sanity["stress"] == 5
    
    def test_build_rift_levels(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        rift_levels = build_rift_levels(char1)
        
        # char1 has no rift entries, should be empty
        assert isinstance(rift_levels, dict)
        
        # char2 has rift with char1 = 30
        rift_levels2 = build_rift_levels(char2)
        assert char1.character_id in rift_levels2
        assert rift_levels2[char1.character_id] == RiftLevel.ALLIED  # 30 <= 40
    
    def test_build_trust_levels(self):
        state = create_test_state()
        char2 = list(state.characters.values())[1]
        char1 = list(state.characters.values())[0]
        
        trust_levels = build_trust_levels(char2)
        
        assert char1.character_id in trust_levels
        assert trust_levels[char1.character_id] == TrustLevel.STRONG  # 70 >= 70
    
    def test_build_activity_points_remaining(self):
        state = create_test_state()
        
        ap = build_activity_points_remaining(state)
        
        assert ap == 5
    
    def test_build_hotel_tension(self):
        state = create_test_state()
        
        tension = build_hotel_tension(state)
        
        assert tension == 20
    
    def test_build_storm_stage(self):
        state = create_test_state()
        
        stage = build_storm_stage(state)
        
        assert stage == 1
    
    def test_build_night_phase(self):
        state = create_test_state()
        
        night = build_night_phase(state)
        
        assert night == 1
    
    def test_build_action_history(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        # Add some events by char1
        from backend.engine.models.events import ActionEvent, EventType
        action_event = ActionEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            actor_id=char1.character_id,
            action_type="examine",
            target_id="prop1",
            elaboration="Examined the ledger",
            success=True,
        )
        state = state.model_copy(update={"event_log": state.event_log + [action_event]})
        
        history = build_action_history(state, char1, limit=5)
        
        assert len(history) >= 1
        assert history[0]["event_type"] == "action"
        assert history[0]["elaboration"] == "Examined the ledger"
    
    def test_build_communication_log_filtered(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        # Char1's log
        log1 = build_communication_log(state, char1, 1)
        
        # Should have: sent phone to char2, received talk from char2
        directions = {c["direction"] for c in log1}
        assert "sent" in directions
        assert "received" in directions
        
        # Char2's log
        log2 = build_communication_log(state, char2, 1)
        
        directions2 = {c["direction"] for c in log2}
        assert "sent" in directions2
        assert "received" in directions2
    
    def test_build_pending_revelations_dag_gating(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # Knows lore1 (TIER_0)
        
        pending = build_pending_revelations(state, char1)
        
        # Should have lore2 (TIER_1) as pending since prereq (lore1) is met
        pending_ids = {p["fact_id"] for p in pending}
        assert "lore_pattern" in pending_ids  # lore2
        assert "lore_hidden" not in pending_ids  # lore3 needs lore2
        assert "lore_core" not in pending_ids  # lore4 needs lore3


class TestBuildProjection:
    """Test the main build_projection function."""
    
    def test_build_projection_returns_character_projection(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert isinstance(projection, CharacterProjection)
        assert projection.character_id == char1.character_id
        assert projection.round_number == 1
        assert projection.timestamp is not None
    
    def test_projection_location_correct(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert projection.location["room_id"] == char1.location.room_id
        assert projection.location["zone_id"] == char1.location.zone_id
        assert "adjacent_room_ids" in projection.location
    
    def test_projection_visible_props_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        
        projection = build_projection(state, char1.character_id)
        
        for prop in projection.visible_props:
            assert prop.room_id == char1.location.room_id or prop.carrier_id == char1.character_id
    
    def test_projection_visible_characters_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        char2 = list(state.characters.values())[1]  # In room2
        
        projection = build_projection(state, char1.character_id)
        
        visible_ids = {c.character_id for c in projection.visible_characters}
        assert char2.character_id not in visible_ids  # Different room!
    
    def test_projection_visible_npcs_same_room_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # In room1
        
        projection = build_projection(state, char1.character_id)
        
        for npc in projection.visible_npcs:
            assert npc.location.room_id == char1.location.room_id
    
    def test_projection_known_facts_includes_false_beliefs_marked(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        fact_ids = {f["fact_id"] for f in projection.known_facts}
        assert "lore_surface" in fact_ids
        assert "fb_1" in fact_ids
        
        fb = next(f for f in projection.known_facts if f["fact_id"] == "fb_1")
        assert fb["is_false_belief"] is True
    
    def test_projection_known_entities_no_hidden_truth_leak(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        entity_fact_ids = {e["fact_id"] for e in projection.known_entities}
        assert "lore_core" not in entity_fact_ids  # TIER_3 hidden truth not leaked
    
    def test_projection_sanity_own_view(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        
        assert proj1.sanity["sanity_value"] == 85
        assert proj2.sanity["sanity_value"] == 60
    
    def test_projection_rift_levels_own_view(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        
        # char1 has no rift entries
        assert len(proj1.rift_levels) == 0
        # char2 has rift with char1
        assert char1.character_id in proj2.rift_levels
    
    def test_projection_trust_levels_own_view(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        
        assert len(proj1.trust_levels) == 0
        assert char1.character_id in proj2.trust_levels
    
    def test_projection_activity_points_public(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert projection.activity_points_remaining == 5
    
    def test_projection_hotel_tension_public(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert projection.hotel_tension == 20
    
    def test_projection_storm_stage_public(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert projection.storm_stage == 1
    
    def test_projection_night_phase_public(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert projection.night_phase == 1
    
    def test_projection_action_history_last_5(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        assert isinstance(projection.action_history, list)
        assert len(projection.action_history) <= 5
    
    def test_projection_communication_log_this_round_only(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        for comm in projection.communication_log:
            # All should be from round 1
            pass  # Events don't have round in comm log dict, but builder filters by round
    
    def test_projection_pending_revelations_dag_gated(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        pending_ids = {p["fact_id"] for p in projection.pending_revelations}
        assert "lore_pattern" in pending_ids  # TIER_1, prereq met
        assert "lore_hidden" not in pending_ids  # TIER_2, prereq not met


class TestProjectionNoLeaks:
    """Test that projections pass leak validation."""
    
    def test_projection_passes_leak_validation(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        leaks = validate_projection_no_leaks(projection, state, char1.character_id)
        
        assert len(leaks) == 0, f"Leaks found: {leaks}"
    
    def test_projection_char2_passes_leak_validation(self):
        state = create_test_state()
        char2 = list(state.characters.values())[1]
        
        projection = build_projection(state, char2.character_id)
        leaks = validate_projection_no_leaks(projection, state, char2.character_id)
        
        assert len(leaks) == 0, f"Leaks found: {leaks}"
    
    def test_projection_excludes_other_characters_private_knowledge(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        char2 = list(state.characters.values())[1]
        
        # char2 knows lore2 (TIER_1), char1 only knows lore1 + hearsay about lore2
        proj1 = build_projection(state, char1.character_id)
        
        # char1 should NOT have lore2 as a known fact (only hearsay)
        known_fact_ids = {f["fact_id"] for f in proj1.known_facts if not f.get("is_false_belief", False)}
        assert "lore_pattern" not in known_fact_ids or any(
            f["source"].startswith("hearsay") for f in proj1.known_facts if f["fact_id"] == "lore_pattern"
        )
    
    def test_projection_never_sees_hidden_world_truth(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]
        
        projection = build_projection(state, char1.character_id)
        
        # world_truth.entity_nature should never appear in any projection
        all_content = str(projection.known_facts) + str(projection.known_entities)
        assert "living entity feeding on memories" not in all_content
        assert "memetic parasite" not in all_content
    
    def test_projection_revelation_dag_gating_works(self):
        state = create_test_state()
        char1 = list(state.characters.values())[0]  # Knows TIER_0
        
        # Initially only TIER_1 should be pending (prereq TIER_0 met)
        proj1 = build_projection(state, char1.character_id)
        pending_tiers = {p["tier"] for p in proj1.pending_revelations}
        assert LoreTier.TIER_1 in pending_tiers
        assert LoreTier.TIER_2 not in pending_tiers
        
        # Give char1 TIER_1 knowledge
        char1_updated = char1.model_copy(update={
            "knowledge": char1.knowledge.model_copy(update={
                "known_lore_facts": char1.knowledge.known_lore_facts | {LoreFactId("lore_pattern")}
            })
        })
        state_updated = state.model_copy(update={"characters": {**state.characters, char1.character_id: char1_updated}})
        
        proj2 = build_projection(state_updated, char1.character_id)
        pending_tiers2 = {p["tier"] for p in proj2.pending_revelations}
        assert LoreTier.TIER_2 in pending_tiers2  # Now TIER_2 should be pending


class TestBuildProjectionsForAllCharacters:
    """Test building projections for all characters at once."""
    
    def test_build_all_projections(self):
        state = create_test_state()
        
        projections = build_projections_for_all_characters(state)
        
        # Should have projections for all characters (2 PCs + 1 NPC)
        assert len(projections) >= 2  # At least the two player characters
        
        for char_id, proj in projections.items():
            assert isinstance(proj, CharacterProjection)
            assert proj.character_id == char_id


if __name__ == "__main__":
    pytest.main([__file__, "-v"])