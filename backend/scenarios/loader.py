"""Scenario loader - YAML to Pydantic to GameState.

Pure Python - no framework imports, no I/O beyond file reading.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from backend.engine.models.ids import (
    CharacterId,
    LoreFactId,
    NPCId,
    PlayerId,
    PropId,
    RoomId,
    SessionId,
    ZoneId,
    new_session_id,
)
from backend.engine.models.lore import (
    LoreFact,
    LoreTier,
    RevelationDAG,
    TierCrossingCost,
)
from backend.engine.models.state import (
    CharacterSheet,
    GameState,
    HotelActorState,
    InventoryItem,
    KnowledgeSet,
    Location,
    Prop,
    Room,
    StormTimeline,
    Zone,
)
from backend.engine.models.state import (
    WorldTruth as EngineWorldTruth,
)

from .models import (
    Scenario,
)

# =============================================================================
# YAML Loading
# =============================================================================


def load_scenario(path: str | Path) -> Scenario:
    """Load scenario from YAML file into Pydantic model."""
    with Path(path).open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return Scenario(**data)


# =============================================================================
# State Initialization
# =============================================================================


def initialize_state(scenario: Scenario, session_id: SessionId | None = None) -> GameState:
    """Build initial GameState from scenario definition.

    Resolves all cross-references:
    - room.zone_id → zone
    - prop.room_id → room
    - character.location → zone + room
    - lore_fact.prerequisites → DAG edges
    """
    if session_id is None:
        session_id = new_session_id()

    # Build zones
    zones: dict[ZoneId, Zone] = {}
    for z in scenario.zones:
        zones[z.zone_id] = Zone(
            zone_id=z.zone_id,
            name=z.name,
            description=z.description,
            room_ids=z.room_ids,
            hotel_activity_level=z.hotel_activity_level,
            connected_zone_ids=z.connected_zone_ids,
            is_accessible=z.is_accessible,
            special_properties=z.special_properties,
        )

    # Build rooms
    rooms: dict[RoomId, Room] = {}
    for r in scenario.rooms:
        rooms[r.room_id] = Room(
            room_id=r.room_id,
            zone_id=r.zone_id,
            name=r.name,
            description=r.description,
            condition=r.condition,
            prop_ids=r.prop_ids,
            hazard=r.hazard,
            hazard_severity=r.hazard_severity,
            is_locked=r.is_locked,
            lock_description=r.lock_description,
            connected_room_ids=r.connected_room_ids,
            hotel_activity_modifier=r.hotel_activity_modifier,
            secrets=r.secrets,
            temperature=r.temperature,
            lighting=r.lighting,
        )

    # Build props
    props: dict[PropId, Prop] = {}
    for p in scenario.props:
        props[p.prop_id] = Prop(
            prop_id=p.prop_id,
            prop_type=p.prop_type,
            name=p.name,
            description=p.description,
            room_id=p.room_id,
            is_portable=p.is_portable,
            is_consumable=p.is_consumable,
            uses_remaining=p.uses_remaining,
            state=p.state,
            lore_fact_ids=p.lore_fact_ids,
            custom_data=p.custom_data,
        )

    # Build lore facts
    lore_facts: dict[LoreFactId, LoreFact] = {}
    for lf in scenario.lore_facts:
        lore_facts[lf.lore_fact_id] = LoreFact(
            lore_fact_id=lf.lore_fact_id,
            tier=lf.tier,
            title=lf.title,
            content=lf.content,
            category=lf.category,
            prerequisites=lf.prerequisites,
            location_requirements=lf.location_requirements,
            action_triggers=lf.action_triggers,
            time_requirements=lf.time_requirements,
            hotel_activity_requirement=lf.hotel_activity_requirement,
            witness_requirements=lf.witness_requirements,
            sanity_cost=lf.sanity_cost,
            rift_cost=lf.rift_cost,
            npc_defection_risk=lf.npc_defection_risk,
            safe_zone_loss=lf.safe_zone_loss,
            is_hidden_truth=lf.is_hidden_truth,
            is_red_herring=lf.is_red_herring,
            related_facts=lf.related_facts,
        )

    # Build revelation DAG
    dag = RevelationDAG()
    for fact in lore_facts.values():
        dag.add_fact(fact)

    # Add tier crossing costs from scenario
    for tier_key, cost_data in scenario.revelation_dag.tier_crossing_costs.items():
        # Parse "0->1" format
        if "->" in tier_key:
            from_str, to_str = tier_key.split("->")
            from_tier = LoreTier(int(from_str))
            to_tier = LoreTier(int(to_str))
            key = f"{from_tier.value},{to_tier.value}"
            dag.tier_crossing_costs[key] = TierCrossingCost(
                from_tier=from_tier,
                to_tier=to_tier,
                base_sanity_cost=cost_data.get("base_sanity_cost", 0),
                base_rift_cost=cost_data.get("base_rift_cost", 0),
                npc_defection_chance=cost_data.get("npc_defection_chance", 0.0),
                safe_zones_lost=cost_data.get("safe_zones_lost", []),
                custom_effects={
                    k: v
                    for k, v in cost_data.items()
                    if k
                    not in [
                        "base_sanity_cost",
                        "base_rift_cost",
                        "npc_defection_chance",
                        "safe_zones_lost",
                    ]
                },
            )

    # Validate DAG
    cycles = dag.validate_dag()
    if cycles:
        raise ValueError(f"Revelation DAG has cycles: {cycles}")

    # Build characters (PCs)
    characters: dict[CharacterId, CharacterSheet] = {}
    player_character_map: dict[PlayerId, CharacterId] = {}

    for c in scenario.characters:
        location = Location(
            zone_id=ZoneId(c.location["zone_id"]),
            room_id=RoomId(c.location["room_id"]),
        )

        # Build inventory from prop IDs
        inventory = []
        for prop_id_str in c.inventory:
            inventory.append(InventoryItem(prop_id=PropId(prop_id_str)))

        char_sheet = CharacterSheet(
            character_id=c.character_id,
            player_id=c.player_id,
            name=c.name,
            archetype=c.archetype,
            location=location,
            inventory=inventory,
            sanity=c.sanity,
            max_sanity=100,
            knowledge=KnowledgeSet(),
        )
        characters[c.character_id] = char_sheet
        player_character_map[c.player_id] = c.character_id

    # Build NPCs
    npcs: dict[NPCId, CharacterSheet] = {}
    for npc_def in scenario.npcs:
        location = Location(
            zone_id=ZoneId(npc_def.location["zone_id"]),
            room_id=RoomId(npc_def.location["room_id"]),
        )

        # Get knowledge slice for this NPC
        slice_def = next(
            (ks for ks in scenario.knowledge_slices if ks.slice_id == npc_def.knowledge_slice), None
        )
        known_facts = set(slice_def.lore_fact_ids) if slice_def else set()

        # Build knowledge with belief mode
        knowledge = KnowledgeSet(known_lore_facts=known_facts)

        npc_sheet = CharacterSheet(
            character_id=npc_def.character_id,
            player_id=None,
            name=npc_def.name,
            archetype=npc_def.role.lower(),
            location=location,
            sanity=100,
            max_sanity=100,
            knowledge=knowledge,
            custom_data={
                "npc_id": npc_def.npc_id,
                "role": npc_def.role,
                "belief_mode": npc_def.belief_mode,
                "knowledge_slice": npc_def.knowledge_slice,
                "knowledge_slice_name": slice_def.name if slice_def else "",
                "knowledge_slice_description": slice_def.description if slice_def else "",
                "motivation": npc_def.motivation,
                "fear": npc_def.fear,
            },
        )
        npcs[npc_def.npc_id] = npc_sheet

    # Build hotel actor state
    hotel = HotelActorState(
        activity_points=scenario.hotel_economy.max_activity_points_per_night,
        max_activity_points=scenario.hotel_economy.max_activity_points_per_night,
        activity_level_by_zone={z.zone_id: z.hotel_activity_level for z in scenario.zones},
    )

    # Build storm timeline
    stage_descriptions = {}
    stage_effects = {}
    for stage_num, stage_def in scenario.storm_timeline.stages.items():
        stage_descriptions[stage_num] = stage_def.description
        stage_effects[stage_num] = stage_def.effects

    storm = StormTimeline(
        current_stage=0,
        max_stage=max(scenario.storm_timeline.stages.keys())
        if scenario.storm_timeline.stages
        else 4,
        stage_descriptions=stage_descriptions,
        stage_effects=stage_effects,
        rounds_at_stage=0,
        rounds_until_next_stage=scenario.storm_timeline.rounds_per_stage,
    )

    # Build world truth
    world_truth = EngineWorldTruth(
        entity_nature=scenario.world_truth.entity_nature,
        entity_goal=scenario.world_truth.entity_goal,
        lake_role=scenario.world_truth.lake_role,
        hotel_name=scenario.world_truth.hotel_name,
        hotel_history=scenario.world_truth.hotel_history,
        hotel_hunger=scenario.world_truth.hotel_hunger,
        win_conditions=scenario.world_truth.win_conditions,
        loss_conditions=scenario.world_truth.loss_conditions,
        tier_definitions=scenario.world_truth.tier_definitions,
    )

    # Create game state
    state = GameState(
        session_id=session_id,
        scenario_id=scenario.scenario_id,
        round_number=0,
        night=1,
        max_nights=scenario.max_nights,
        world_truth=world_truth,
        zones=zones,
        rooms=rooms,
        props=props,
        characters=characters,
        player_character_map=player_character_map,
        npcs=npcs,
        hotel=hotel,
        storm=storm,
        lore_facts=lore_facts,
        revelation_dag=dag,
    )

    return state


# =============================================================================
# Validation Helpers
# =============================================================================


def validate_scenario_integrity(scenario: Scenario) -> list[str]:
    """Validate scenario integrity. Returns list of error messages (empty if valid)."""
    errors = []

    # Check room and zone membership references are internally consistent.
    zone_ids = {z.zone_id for z in scenario.zones}
    room_ids = {r.room_id for r in scenario.rooms}
    rooms_by_id = {room.room_id: room for room in scenario.rooms}

    for room in scenario.rooms:
        if room.zone_id not in zone_ids:
            errors.append(f"Room {room.room_id} references unknown zone {room.zone_id}")
        for target_room_id in room.connected_room_ids.values():
            if target_room_id not in room_ids:
                errors.append(f"Room {room.room_id} connects to unknown room {target_room_id}")

    for zone in scenario.zones:
        for room_id in zone.room_ids:
            if room_id not in room_ids:
                errors.append(f"Zone {zone.zone_id} references unknown room {room_id}")
            elif rooms_by_id[room_id].zone_id != zone.zone_id:
                errors.append(
                    f"Zone {zone.zone_id} lists room {room_id} assigned to zone "
                    f"{rooms_by_id[room_id].zone_id}"
                )

    # Check room IDs referenced by props exist
    for prop in scenario.props:
        if prop.room_id and prop.room_id not in room_ids:
            errors.append(f"Prop {prop.prop_id} references unknown room {prop.room_id}")

    # Check character locations exist
    for char in scenario.characters:
        if char.location["zone_id"] not in zone_ids:
            errors.append(
                f"Character {char.character_id} references unknown zone {char.location['zone_id']}"
            )
        if char.location["room_id"] not in room_ids:
            errors.append(
                f"Character {char.character_id} references unknown room {char.location['room_id']}"
            )
        elif rooms_by_id[RoomId(char.location["room_id"])].zone_id != char.location["zone_id"]:
            errors.append(f"Character {char.character_id} location zone does not match its room")

    # Check NPC locations exist
    for npc in scenario.npcs:
        if npc.location["zone_id"] not in zone_ids:
            errors.append(f"NPC {npc.npc_id} references unknown zone {npc.location['zone_id']}")
        if npc.location["room_id"] not in room_ids:
            errors.append(f"NPC {npc.npc_id} references unknown room {npc.location['room_id']}")
        elif rooms_by_id[RoomId(npc.location["room_id"])].zone_id != npc.location["zone_id"]:
            errors.append(f"NPC {npc.npc_id} location zone does not match its room")

    # Check lore fact prerequisites exist
    lore_fact_ids = {lf.lore_fact_id for lf in scenario.lore_facts}
    for lf in scenario.lore_facts:
        for prereq in lf.prerequisites:
            if prereq not in lore_fact_ids:
                errors.append(
                    f"Lore fact {lf.lore_fact_id} references unknown prerequisite {prereq}"
                )

    # Check revelation DAG edges reference existing facts
    for fact_id, prereqs in scenario.revelation_dag.edges.items():
        if fact_id not in lore_fact_ids:
            errors.append(f"DAG edge references unknown fact {fact_id}")
        for prereq in prereqs:
            if prereq not in lore_fact_ids:
                errors.append(f"DAG edge for {fact_id} references unknown prerequisite {prereq}")

    # Check knowledge slices reference existing facts
    for ks in scenario.knowledge_slices:
        for fact_id in ks.lore_fact_ids:
            if fact_id not in lore_fact_ids:
                errors.append(
                    f"Knowledge slice {ks.slice_id} references unknown lore fact {fact_id}"
                )

    # Check NPCs reference existing knowledge slices
    slice_ids = {ks.slice_id for ks in scenario.knowledge_slices}
    for npc in scenario.npcs:
        if npc.knowledge_slice not in slice_ids:
            errors.append(
                f"NPC {npc.npc_id} references unknown knowledge slice {npc.knowledge_slice}"
            )

    # Check tier crossing costs reference valid tiers
    for tier_key in scenario.revelation_dag.tier_crossing_costs:
        if "->" not in tier_key:
            errors.append(f"Invalid tier crossing cost key format: {tier_key} (expected 'X->Y')")
        else:
            from_str, to_str = tier_key.split("->")
            try:
                from_tier = int(from_str)
                to_tier = int(to_str)
                if from_tier not in [0, 1, 2] or to_tier not in [1, 2, 3] or to_tier <= from_tier:
                    errors.append(f"Invalid tier crossing: {tier_key}")
            except ValueError:
                errors.append(f"Invalid tier numbers in: {tier_key}")

    return errors
