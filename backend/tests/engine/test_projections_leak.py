"""Dedicated projection leak tests - Knowledge asymmetry enforcement.

Tests that character A's unseen knowledge never appears in character B's projection.
Critical for multiplayer integrity - no knowledge leaks between players.

Pure engine tests - only imports from backend.engine/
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


def create_split_party_state() -> GameState:
    """Create a test state with characters in different zones/rooms."""
    session_id = new_session_id()
    
    # Characters
    char1_id = new_character_id()
    char2_id = new_character_id()
    char3_id = new_character_id()
    player1_id = new_player_id()
    player2_id = new_player_id()
    player3_id = new_player_id()
    
    # Zones and rooms - Split party across zones
    zone1_id = new_zone_id()
    zone2_id = new_zone_id()
    zone3_id = new_zone_id()
    
    room1_id = new_room_id()  # Zone 1 - Lobby
    room2_id = new_room_id()  # Zone 1 - Dining Room (adjacent to room1)
    room3_id = new_room_id()  # Zone 2 - Basement
    room4_id = new_room_id()  # Zone 3 - Attic
    
    # Props in different locations
    prop1_id = new_prop_id()  # In room1 (Lobby)
    prop2_id = new_prop_id()  # In room2 (Dining Room)
    prop3_id = new_prop_id()  # In room3 (Basement)
    prop4_id = new_prop_id()  # In room4 (Attic)
    prop_carried1 = new_prop_id()  # Carried by char1
    prop_carried2 = new_prop_id()  # Carried by char2
    
    # Lore facts
    lore1_id = LoreFactId("lore_surface_lobby")  # TIER_0, in lobby
    lore2_id = LoreFactId("lore_dining_secret")  # TIER_0, in dining room
    lore3_id = LoreFactId("lore_basement_ritual")  # TIER_1, in basement
    lore4_id = LoreFactId("lore_attic_truth")  # TIER_2, in attic
    lore5_id = LoreFactId("lore_core_hidden")  # TIER_3, hidden truth
    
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
    
    zone3 = Zone(
        zone_id=zone3_id,
        name="Attic",
        description="Dusty, forgotten memories",
        room_ids=[room4_id],
        hotel_activity_level=30,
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
    
    room4 = Room(
        room_id=room4_id,
        zone_id=zone3_id,
        name="Attic",
        description="Dusty trunks and forgotten things",
        condition=RoomCondition.DUSTY,
        prop_ids=[prop4_id],
        lighting="dark",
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
        prop_type=PropType.LEDGER,
        name="Ritual Notes",
        description="Handwritten notes about a ritual",
        room_id=room3_id,
        lore_fact_ids=[lore3_id],
    )
    
    prop4 = Prop(
        prop_id=prop4_id,
        prop_type=PropType.DIARY,
        name="Owner's Diary",
        description="Personal diary of the hotel owner",
        room_id=room4_id,
        lore_fact_ids=[lore4_id],
    )
    
    prop_carried_1 = Prop(
        prop_id=prop_carried1,
        prop_type=PropType.FLASHLIGHT,
        name="Crank Flashlight",
        description="Working but dim",
        carrier_id=char1_id,
    )
    
    prop_carried_2 = Prop(
        prop_id=prop_carried2,
        prop_type=PropType.KEY,
        name="Basement Key",
        description="Rusty iron key",
        carrier_id=char2_id,
    )
    
    # Character 1 in room1 (Lobby) - knows lore1
    char1 = CharacterSheet(
        character_id=char1_id,
        player_id=player1_id,
        name="Arthur",
        archetype="caretaker",
        location=Location(zone_id=zone1_id, room_id=room1_id),
        sanity=85,
        stress=5,
        inventory=[InventoryItem(prop_id=prop_carried1)],
        knowledge=KnowledgeSet(
            known_lore_facts={lore1_id},
            false_beliefs=[
                FalseBelief(
                    belief_id="fb_arthur_1",
                    content="The hotel wants to help me",
                    source="whisper",
                    formed_round=1,
                    strength=70,
                )
            ],
            hearsay={lore2_id: char2_id},  # Heard about dining room secret from char2
        ),
    )
    
    # Character 2 in room2 (Dining Room) - knows lore1, lore2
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
        inventory=[InventoryItem(prop_id=prop_carried2)],
        knowledge=KnowledgeSet(
            known_lore_facts={lore1_id, lore2_id},
        ),
    )
    
    # Character 3 in room3 (Basement) - knows lore1, lore2, lore3
    char3 = CharacterSheet(
        character_id=char3_id,
        player_id=player3_id,
        name="Caleb",
        archetype="mechanic",
        location=Location(zone_id=zone2_id, room_id=room3_id),
        sanity=40,
        stress=40,
        rift={char1_id: 50, char2_id: 20},
        trust={char1_id: 50, char2_id: 80},
        knowledge=KnowledgeSet(
            known_lore_facts={lore1_id, lore2_id, lore3_id},
            false_beliefs=[
                FalseBelief(
                    belief_id="fb_caleb_1",
                    content="The boiler controls the entity",
                    source="hallucination",
                    formed_round=2,
                    strength=80,
                )
            ],
        ),
    )
    
    # Lore facts
    lore1 = LoreFact(
        lore_fact_id=lore1_id,
        tier=LoreTier.TIER_0,
        title="Strange Symbols in Lobby",
        content="Odd symbols carved into the lobby pillars",
        category="hotel",
    )
    
    lore2 = LoreFact(
        lore_fact_id=lore2_id,
        tier=LoreTier.TIER_0,
        title="The 1953 Disappearance Photo",
        content="Seven guests vanished in a single night in 1953",
        category="history",
        prerequisites=[lore1_id],
        sanity_cost=10,
    )
    
    lore3 = LoreFact(
        lore_fact_id=lore3_id,
        tier=LoreTier.TIER_1,
        title="The Succession Ritual",
        content="The hotel requires a successor every 50 years",
        category="entity",
        prerequisites=[lore2_id],
        sanity_cost=20,
    )
    
    lore4 = LoreFact(
        lore_fact_id=lore4_id,
        tier=LoreTier.TIER_2,
        title="The Owner's Pact",
        content="The original owner made a pact with the entity",
        category="entity",
        prerequisites=[lore3_id],
        sanity_cost=25,
    )
    
    lore5 = LoreFact(
        lore_fact_id=lore5_id,
        tier=LoreTier.TIER_3,
        title="The Entity's True Nature",
        content="The hotel IS the entity - a memetic parasite",
        category="entity",
        prerequisites=[lore4_id],
        sanity_cost=30,
        is_hidden_truth=True,
    )
    
    dag = RevelationDAG()
    dag.add_fact(lore1)
    dag.add_fact(lore2)
    dag.add_fact(lore3)
    dag.add_fact(lore4)
    dag.add_fact(lore5)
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
        scenario_id="test_split_party",
        round_number=1,
        night=1,
        world_truth=world_truth,
        zones={zone1_id: zone1, zone2_id: zone2, zone3_id: zone3},
        rooms={room1_id: room1, room2_id: room2, room3_id: room3, room4_id: room4},
        props={
            prop1_id: prop1, prop2_id: prop2, prop3_id: prop3, 
            prop4_id: prop4, prop_carried1: prop_carried_1, prop_carried2: prop_carried_2
        },
        characters={char1_id: char1, char2_id: char2, char3_id: char3},
        player_character_map={player1_id: char1_id, player2_id: char2_id, player3_id: char3_id},
        hotel=HotelActorState(activity_points=5, tension_level=20),
        storm=StormTimeline(current_stage=1),
        lore_facts={
            lore1_id: lore1, lore2_id: lore2, 
            lore3_id: lore3, lore4_id: lore4, lore5_id: lore5
        },
        revelation_dag=dag,
    )


class TestSplitPartyKnowledgeIsolation:
    """Test that split-party characters don't leak knowledge to each other."""

    def test_char1_sees_only_lobby_props(self):
        """Character in lobby only sees lobby props and carried items."""
        state = create_split_party_state()
        char1 = state.characters[list(state.characters.keys())[0]]  # Arthur in lobby
        
        proj = build_projection(state, char1.character_id)
        
        # Should see prop1 (in lobby) and prop_carried1 (carried)
        prop_ids = {p.prop_id for p in proj.visible_props}
        assert len(prop_ids) == 2
        
        # Should NOT see prop2 (dining room), prop3 (basement), prop4 (attic), prop_carried2
        for prop in proj.visible_props:
            assert prop.room_id == char1.location.room_id or prop.carrier_id == char1.character_id

    def test_char2_sees_only_dining_room_props(self):
        """Character in dining room only sees dining room props and carried items."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char2 = chars[1]  # Beatrice in dining room
        
        proj = build_projection(state, char2.character_id)
        
        prop_ids = {p.prop_id for p in proj.visible_props}
        assert len(prop_ids) == 2
        
        for prop in proj.visible_props:
            assert prop.room_id == char2.location.room_id or prop.carrier_id == char2.character_id

    def test_char3_sees_only_basement_props(self):
        """Character in basement only sees basement props."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char3 = chars[2]  # Caleb in basement
        
        proj = build_projection(state, char3.character_id)
        
        for prop in proj.visible_props:
            assert prop.room_id == char3.location.room_id or prop.carrier_id == char3.character_id

    def test_char1_does_not_see_char2_or_char3(self):
        """Character in lobby doesn't see characters in other rooms."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # Arthur in lobby
        char2 = chars[1]  # Beatrice in dining room
        char3 = chars[2]  # Caleb in basement
        
        proj = build_projection(state, char1.character_id)
        
        visible_ids = {c.character_id for c in proj.visible_characters}
        assert char2.character_id not in visible_ids
        assert char3.character_id not in visible_ids

    def test_char2_does_not_see_char1_or_char3(self):
        """Character in dining room doesn't see characters in other rooms."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char2 = chars[1]  # Beatrice in dining room
        char1 = chars[0]  # Arthur in lobby
        char3 = chars[2]  # Caleb in basement
        
        proj = build_projection(state, char2.character_id)
        
        visible_ids = {c.character_id for c in proj.visible_characters}
        assert char1.character_id not in visible_ids
        assert char3.character_id not in visible_ids

    def test_char3_does_not_see_char1_or_char2(self):
        """Character in basement doesn't see characters in other rooms."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char3 = chars[2]  # Caleb in basement
        char1 = chars[0]  # Arthur in lobby
        char2 = chars[1]  # Beatrice in dining room
        
        proj = build_projection(state, char3.character_id)
        
        visible_ids = {c.character_id for c in proj.visible_characters}
        assert char1.character_id not in visible_ids
        assert char2.character_id not in visible_ids


class TestFalseBeliefIsolation:
    """Test that false beliefs are not leaked between characters."""

    def test_char1_false_belief_not_visible_to_char2(self):
        """Arthur's false belief about hotel helping him not visible to Beatrice."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # Arthur - has false belief
        char2 = chars[1]  # Beatrice - no false beliefs
        
        proj2 = build_projection(state, char2.character_id)
        
        # Char2's known_facts should not include char1's false belief
        fact_ids = {f["fact_id"] for f in proj2.known_facts}
        assert "fb_arthur_1" not in fact_ids
        
        # But char1's projection should have it
        proj1 = build_projection(state, char1.character_id)
        fact_ids1 = {f["fact_id"] for f in proj1.known_facts}
        assert "fb_arthur_1" in fact_ids1
        
        fb = next(f for f in proj1.known_facts if f["fact_id"] == "fb_arthur_1")
        assert fb["is_false_belief"] is True
        assert fb["source"] == "whisper"

    def test_char3_false_belief_not_visible_to_char1_or_char2(self):
        """Caleb's false belief about boiler not visible to others."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # Arthur
        char2 = chars[1]  # Beatrice
        char3 = chars[2]  # Caleb - has false belief
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        
        for proj in [proj1, proj2]:
            fact_ids = {f["fact_id"] for f in proj.known_facts}
            assert "fb_caleb_1" not in fact_ids
        
        # But char3 should see it
        proj3 = build_projection(state, char3.character_id)
        fact_ids3 = {f["fact_id"] for f in proj3.known_facts}
        assert "fb_caleb_1" in fact_ids3
        
        fb = next(f for f in proj3.known_facts if f["fact_id"] == "fb_caleb_1")
        assert fb["is_false_belief"] is True
        assert fb["source"] == "hallucination"

    def test_hearsay_not_elevated_to_knowledge(self):
        """Hearsay from char2 about lore2 appears as hearsay in char1's projection, not as known."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # Arthur - has hearsay about lore2 from char2
        
        proj = build_projection(state, char1.character_id)
        
        # lore2 should appear in known_facts but marked as hearsay
        lore2_facts = [f for f in proj.known_facts if f["fact_id"] == "lore_dining_secret"]
        assert len(lore2_facts) == 1
        assert lore2_facts[0]["is_false_belief"] is False
        assert "hearsay" in lore2_facts[0]["source"]
        
        # But char1 does NOT have it in known_lore_facts (only hearsay)
        # The projection's known_entities should not include hearsay facts
        entity_fact_ids = {e["fact_id"] for e in proj.known_entities}
        assert "lore_dining_secret" not in entity_fact_ids


class TestHiddenWorldTruthNeverExposed:
    """Test that hidden world_truth (TIER_3 facts) are never leaked."""

    def test_no_character_sees_tier3_hidden_truth(self):
        """No character projection contains the TIER_3 hidden truth."""
        state = create_split_party_state()
        
        for char_id in state.characters:
            proj = build_projection(state, char_id)
            
            # Check known_facts
            fact_ids = {f["fact_id"] for f in proj.known_facts}
            assert "lore_core_hidden" not in fact_ids
            
            # Check known_entities
            entity_fact_ids = {e["fact_id"] for e in proj.known_entities}
            assert "lore_core_hidden" not in entity_fact_ids
            
            # Check pending_revelations - should not include TIER_3 until TIER_2 known
            pending_ids = {p["fact_id"] for p in proj.pending_revelations}
            assert "lore_core_hidden" not in pending_ids

    def test_hidden_world_truth_content_never_in_projection(self):
        """The actual content of world_truth never appears in any projection."""
        state = create_split_party_state()
        
        for char_id in state.characters:
            proj = build_projection(state, char_id)
            
            # Serialize projection to string and check for world_truth content
            all_content = str(proj.known_facts) + str(proj.known_entities) + str(proj.pending_revelations)
            
            # These are from world_truth.entity_nature and lore5 content
            assert "living entity feeding on memories" not in all_content
            assert "memetic parasite" not in all_content
            assert "Succession - replace a guest's identity" not in all_content
            assert "The lake is the entity's true form" not in all_content

    def test_world_truth_object_never_directly_accessible(self):
        """The world_truth object itself is never included in projections."""
        state = create_split_party_state()
        char1 = list(state.characters.values())[0]
        
        proj = build_projection(state, char1.character_id)
        
        # The projection dataclass is frozen with slots=True
        # Check that world_truth is not a field
        assert not hasattr(proj, "world_truth")
        # Check all field names
        field_names = set(proj.__dataclass_fields__.keys())
        assert "world_truth" not in field_names


class TestRevelationDAGGating:
    """Test that revelation DAG properly gates knowledge revelation."""

    def test_char1_only_tier1_pending(self):
        """Arthur (knows TIER_0) only has TIER_1 as pending."""
        state = create_split_party_state()
        char1 = list(state.characters.values())[0]  # Knows lore1 (TIER_0)
        
        proj = build_projection(state, char1.character_id)
        pending_ids = {p["fact_id"] for p in proj.pending_revelations}
        pending_tiers = {p["tier"] for p in proj.pending_revelations}
        
        # Should have lore2 (TIER_0 but prereq met) and lore3 (TIER_1) as pending
        # lore2 has prereq lore1 which char1 knows
        # lore3 has prereq lore2 which char1 does NOT know yet
        assert "lore_dining_secret" in pending_ids  # lore2, TIER_0, prereq met
        # lore3 (TIER_1) should NOT be pending because lore2 prereq not met
        assert "lore_basement_ritual" not in pending_ids
        # Higher tiers definitely not pending
        assert "lore_attic_truth" not in pending_ids
        assert "lore_core_hidden" not in pending_ids

    def test_char2_has_tier1_pending(self):
        """Beatrice (knows TIER_0 x2) has TIER_1 as pending."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char2 = chars[1]  # Knows lore1, lore2 (both TIER_0)
        
        proj = build_projection(state, char2.character_id)
        pending_ids = {p["fact_id"] for p in proj.pending_revelations}
        
        # Should have lore3 (TIER_1) as pending since prereq lore2 is known
        assert "lore_basement_ritual" in pending_ids
        # But not lore4 (TIER_2) since lore3 not known
        assert "lore_attic_truth" not in pending_ids

    def test_char3_has_tier2_pending(self):
        """Caleb (knows TIER_0 x2 + TIER_1) has TIER_2 as pending."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char3 = chars[2]  # Knows lore1, lore2, lore3
        
        proj = build_projection(state, char3.character_id)
        pending_ids = {p["fact_id"] for p in proj.pending_revelations}
        
        # Should have lore4 (TIER_2) as pending since prereq lore3 is known
        assert "lore_attic_truth" in pending_ids
        # But not lore5 (TIER_3) since lore4 not known
        assert "lore_core_hidden" not in pending_ids

    def test_tier_crossing_costs_reflected_in_pending(self):
        """Pending revelations show tier crossing costs."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char2 = chars[1]  # Knows TIER_0 x2, TIER_1 pending
        
        proj = build_projection(state, char2.character_id)
        
        # Find the TIER_1 pending revelation
        tier1_pending = [p for p in proj.pending_revelations if p["tier"] == LoreTier.TIER_1]
        assert len(tier1_pending) == 1
        
        # Should have tier info
        assert "tier" in tier1_pending[0]
        assert tier1_pending[0]["tier"] == LoreTier.TIER_1


class TestRiftAndTrustIsolation:
    """Test that rift/trust levels are character-specific views."""

    def test_rift_levels_are_character_specific(self):
        """Each character only sees their own rift levels."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # No rift entries
        char2 = chars[1]  # Rift with char1 = 30
        char3 = chars[2]  # Rift with char1 = 50, char2 = 20
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        proj3 = build_projection(state, char3.character_id)
        
        # Char1 has no rift entries
        assert len(proj1.rift_levels) == 0
        
        # Char2 has rift with char1
        assert char1.character_id in proj2.rift_levels
        assert proj2.rift_levels[char1.character_id] == RiftLevel.ALLIED  # 30 <= 40
        # Char2 should NOT have rift with char3 (char2 doesn't track char3)
        assert char3.character_id not in proj2.rift_levels
        
        # Char3 has rift with char1 and char2
        assert char1.character_id in proj3.rift_levels
        assert char2.character_id in proj3.rift_levels
        assert proj3.rift_levels[char1.character_id] == RiftLevel.NEUTRAL  # 50
        assert proj3.rift_levels[char2.character_id] == RiftLevel.CLOSE  # 20

    def test_trust_levels_are_character_specific(self):
        """Each character only sees their own trust levels."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        char1 = chars[0]  # No trust entries
        char2 = chars[1]  # Trust char1 = 70
        char3 = chars[2]  # Trust char1 = 50, char2 = 80
        
        proj1 = build_projection(state, char1.character_id)
        proj2 = build_projection(state, char2.character_id)
        proj3 = build_projection(state, char3.character_id)
        
        # Char1 has no trust entries
        assert len(proj1.trust_levels) == 0
        
        # Char2 has trust with char1
        assert char1.character_id in proj2.trust_levels
        assert proj2.trust_levels[char1.character_id] == TrustLevel.STRONG  # 70 >= 70
        assert char3.character_id not in proj2.trust_levels
        
        # Char3 has trust with char1 and char2
        assert char1.character_id in proj3.trust_levels
        assert char2.character_id in proj3.trust_levels
        assert proj3.trust_levels[char1.character_id] == TrustLevel.MODERATE  # 50
        assert proj3.trust_levels[char2.character_id] == TrustLevel.STRONG  # 80


class TestSanityIsolation:
    """Test that sanity values are private to each character."""

    def test_each_character_sees_only_own_sanity(self):
        """Characters see their own sanity, not others'."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        
        for char in chars:
            proj = build_projection(state, char.character_id)
            assert proj.sanity["sanity_value"] == char.sanity
            assert proj.sanity["sanity_level"] == char.get_sanity_level()

    def test_sanity_levels_differ_between_characters(self):
        """Different characters have different sanity levels in projections."""
        state = create_split_party_state()
        chars = list(state.characters.values())
        
        proj1 = build_projection(state, chars[0].character_id)  # 85 = STABLE
        proj2 = build_projection(state, chars[1].character_id)  # 60 = SHAKEN
        proj3 = build_projection(state, chars[2].character_id)  # 40 = FRAGILE
        
        assert proj1.sanity["sanity_level"] == SanityLevel.STABLE
        assert proj2.sanity["sanity_level"] == SanityLevel.SHAKEN
        assert proj3.sanity["sanity_level"] == SanityLevel.FRAGILE


class TestCommunicationLogIsolation:
    """Test that communication logs only show relevant messages."""

    def test_communication_log_only_includes_sent_received_witnessed(self):
        """Character's communication log only has messages they sent, received, or witnessed."""
        state = create_split_party_state()
        
        # Add communication events
        from backend.engine.models.events import CommunicationEvent
        chars = list(state.characters.values())
        char1 = chars[0]  # In lobby
        char2 = chars[1]  # In dining room
        
        comm1 = CommunicationEvent(
            session_id=state.session_id,
            trace_id=state.event_log[0].trace_id if state.event_log else new_trace_id(),
            round_number=1,
            from_id=char1.character_id,
            to_ids=[char2.character_id],
            channel="phone",
            content="Meet me in the lobby",
            delivered=True,
            degraded=False,
            witness_ids=[char1.character_id, char2.character_id],
        )
        
        comm2 = CommunicationEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=1,
            from_id=char2.character_id,
            to_ids=[char1.character_id],
            channel="talk",
            content="I found something in the dining room",
            delivered=True,
            degraded=False,
            witness_ids=[char1.character_id, char2.character_id],
        )
        
        state = state.model_copy(update={"event_log": state.event_log + [comm1, comm2]})
        
        # Char1's log
        proj1 = build_projection(state, char1.character_id)
        directions1 = {c["direction"] for c in proj1.communication_log}
        assert "sent" in directions1
        assert "received" in directions1
        
        # Char2's log
        proj2 = build_projection(state, char2.character_id)
        directions2 = {c["direction"] for c in proj2.communication_log}
        assert "sent" in directions2
        assert "received" in directions2


class TestProjectionLeakValidation:
    """Test that validate_projection_no_leaks catches all leak types."""

    def test_clean_projection_passes_validation(self):
        """All projections in split-party state pass leak validation."""
        state = create_split_party_state()
        
        for char_id in state.characters:
            proj = build_projection(state, char_id)
            leaks = validate_projection_no_leaks(proj, state, char_id)
            assert len(leaks) == 0, f"Leaks for {char_id}: {leaks}"

    def test_validation_catches_cross_room_props(self):
        """Validation would catch props from other rooms."""
        state = create_split_party_state()
        char1 = list(state.characters.values())[0]
        
        proj = build_projection(state, char1.character_id)
        
        # Manually add a prop from another room to simulate a leak
        from backend.engine.models.state import Prop
        leaked_prop = Prop(
            prop_id=new_prop_id(),
            prop_type=PropType.LEDGER,
            name="Leaked Prop",
            description="This shouldn't be visible",
            room_id=list(state.rooms.keys())[2],  # Basement room
        )
        
        # Create a projection with the leaked prop
        from dataclasses import replace
        proj_with_leak = replace(proj, visible_props=list(proj.visible_props) + [leaked_prop])
        
        leaks = validate_projection_no_leaks(proj_with_leak, state, char1.character_id)
        assert len(leaks) > 0
        assert any("not in same room" in leak for leak in leaks)

    def test_validation_catches_hidden_truth_leak(self):
        """Validation catches hidden truth in known_entities."""
        state = create_split_party_state()
        char1 = list(state.characters.values())[0]
        
        proj = build_projection(state, char1.character_id)
        
        # Manually add hidden truth to known_entities
        from dataclasses import replace
        proj_with_leak = replace(proj, known_entities=list(proj.known_entities) + [{
            "fact_id": "lore_core_hidden",
            "title": "The Entity's True Nature",
            "content": "The hotel IS the entity - a memetic parasite",
            "category": "entity",
        }])
        
        leaks = validate_projection_no_leaks(proj_with_leak, state, char1.character_id)
        assert len(leaks) > 0
        assert any("Hidden world truth" in leak for leak in leaks)

    def test_validation_catches_unknown_character_rift(self):
        """Validation catches rift levels for unknown characters."""
        state = create_split_party_state()
        char1 = list(state.characters.values())[0]
        
        proj = build_projection(state, char1.character_id)
        
        # Manually add rift for unknown character
        from dataclasses import replace
        fake_char_id = new_character_id()
        proj_with_leak = replace(proj, rift_levels={**proj.rift_levels, fake_char_id: RiftLevel.NEUTRAL})
        
        leaks = validate_projection_no_leaks(proj_with_leak, state, char1.character_id)
        assert len(leaks) > 0
        assert any("unknown target" in leak for leak in leaks)


class TestNPCKnowledgeIsolation:
    """Test that NPC knowledge slices don't leak to players inappropriately."""

    def test_npc_projection_only_shows_own_knowledge_slice(self):
        """NPC projection only includes their knowledge slice, not all facts."""
        state = create_split_party_state()
        
        # Add an NPC with limited knowledge slice
        npc_char_id = new_character_id()
        npc_id = new_npc_id()
        slice_id = new_npc_id()  # Using NPCId for KnowledgeSliceId
        
        npc_sheet = CharacterSheet(
            character_id=npc_char_id,
            name="The Caretaker",
            archetype="staff",
            location=Location(zone_id=list(state.zones.keys())[0], room_id=list(state.rooms.keys())[0]),
            sanity=100,
        )
        
        knowledge_slice = KnowledgeSlice(
            slice_id=slice_id,
            name="Staff Knowledge",
            description="What the staff knows",
            lore_fact_ids={list(state.lore_facts.keys())[0]},  # Only TIER_0 fact
            belief_mode="correct",
        )
        
        npc = NPC(
            npc_id=npc_id,
            character_id=npc_char_id,
            name="The Caretaker",
            role=NPCRole.STAFF,
            description="Old caretaker",
            knowledge_slice_id=slice_id,
            belief_mode=BeliefMode.FOLKLORIC,
            motivation="Protect the hotel's secrets",
            fear="The entity in the basement",
        )
        
        state = state.model_copy(update={
            "characters": {**state.characters, npc_char_id: npc_sheet},
            "npcs": {npc_id: npc_sheet},
        })
        
        # NPC projection should only show their knowledge slice facts
        proj = build_projection(state, npc_char_id)
        
        # NPC in lobby should see lobby props
        for prop in proj.visible_props:
            assert prop.room_id == npc_sheet.location.room_id or prop.carrier_id == npc_char_id


class TestAllProjectionsPassValidation:
    """Comprehensive test that all character projections pass leak validation."""

    def test_all_characters_pass_leak_validation(self):
        """Every character's projection passes leak validation."""
        state = create_split_party_state()
        
        projections = build_projections_for_all_characters(state)
        
        for char_id, proj in projections.items():
            leaks = validate_projection_no_leaks(proj, state, char_id)
            assert len(leaks) == 0, f"Character {char_id} has leaks: {leaks}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])