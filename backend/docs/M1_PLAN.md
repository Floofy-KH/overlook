# Archived: M1 Implementation Plan — Playable Substrate, No LLM

> Historical implementation checklist. The repository has progressed through
> the M1 substrate and subsequent LLM, multiplayer, and UI work. This document
> is retained as design history; see `PROJECT.md` §9 for the active roadmap.


**Goal:** Engine + action/event contract + round loop driven by a **scripted dumb keeper**. Two local simulated players. One tiny scenario skeleton proves: split-party scenes, knowledge asymmetry, revelation DAG gating, hotel economy, replay from event log. Exit criterion: a human can "play" a scripted scenario end-to-end via engine API calls.

---

## Overview

M1 is the **pure engine substrate**. No LLM calls, no web frontend. The scripted keeper forces precise definition of the intent→validation→application→event pipeline that the LLM keeper will later plug into. All workstreams are independent and parallelizable.

---

## Workstream 1: Event Sourcing & Persistence

### Files to Create

```
backend/engine/events.py           # Event log, fold/replay, append-only storage
backend/engine/persistence.py      # SQLite WAL: snapshots + event log tables
backend/gateway/persistence.py     # Gateway SQLite access (session mgmt)
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `EventLog` | `engine/events.py` | Append-only event list; `append(event)`, `get_events(since_round)` |
| `fold_events(events: list[GameEvent]) -> GameState` | `engine/events.py` | Deterministic state reconstruction from event log |
| `replay_from_log(events: list[GameEvent]) -> GameState` | `engine/events.py` | Full replay equality test entry point |
| `EventStore` | `engine/persistence.py` | SQLite WAL persistence; `save_event(event)`, `load_events(session_id)`, `save_snapshot(state)`, `load_latest_snapshot(session_id)` |
| `SessionStore` | `gateway/persistence.py` | Session CRUD, player↔character mapping, session metadata |

### Dependencies

- Depends on: `engine.models.events`, `engine.models.state`, `engine.models.ids`
- Required by: Workstream 2 (rules need event log), Workstream 4 (round loop needs persistence), Workstream 8 (integration test needs full replay)

### Acceptance Criteria

- [ ] `fold_events` produces identical `GameState` from same event sequence (determinism test)
- [ ] SQLite WAL mode enabled; event log table with columns: `event_id`, `session_id`, `trace_id`, `round_number`, `event_type`, `payload_json`, `created_at`
- [ ] Snapshot table: `session_id`, `round_number`, `state_json`, `created_at`
- [ ] `EventStore.save_event` + `load_events` round-trip preserves event equality
- [ ] Snapshot every N rounds (configurable, default 10); replay from snapshot + subsequent events = full replay
- [ ] No framework imports in `engine/events.py` or `engine/persistence.py`

---

## Workstream 2: Core Engine Rules

### Files to Create

```
backend/engine/validators/action_validator.py   # validate(ActionDraft, GameState) -> ValidatedAction | list[EngineError]
backend/engine/validators/preconditions.py      # Precondition checkers (movement, communication, etc.)
backend/engine/rules/revelation.py              # Revelation DAG evaluation, tier crossing, costs
backend/engine/rules/sanity_rift.py             # Sanity/rift mechanics, false belief injection
backend/engine/rules/hotel_economy.py           # Hotel activity points, action costs, tension pacing
backend/engine/rules/clocks.py                  # Storm, night, hotel activity clocks
backend/engine/rules/communication.py           # Talk/shout/phone/intercom/journal resolution
backend/engine/apply.py                         # apply(ValidatedAction, GameState) -> list[GameEvent]
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `validate_action(draft, state)` | `action_validator.py` | Dispatch to action-specific validator; return `ValidatedAction` or `list[EngineError]` |
| `check_preconditions(action, state)` | `preconditions.py` | Room adjacency, same-room for talk, line status for phone, etc. |
| `evaluate_revelations(state, character_id)` | `revelation.py` | Check DAG for newly revealable facts; apply tier crossing costs |
| `apply_sanity_cost(character, cost, cause)` | `sanity_rift.py` | Sanity delta + potential revelation trigger; return `SanityEvent` |
| `apply_rift_change(character, target, delta, cause)` | `sanity_rift.py` | Rift/trust delta; return `RiftEvent` / `TrustChangeEvent` |
| `inject_false_belief(character, content, source)` | `sanity_rift.py` | Add `FalseBelief` to knowledge; return `FalseBeliefFormedEvent` |
| `spend_activity_points(hotel, amount, action_type)` | `hotel_economy.py` | Deduct from pool; return `bool` success + `HotelActivityChangeEvent` |
| `tick_clocks(state)` | `clocks.py` | Advance storm, night, hotel activity; return list of `ClockTickEvent`, `StormAdvanceEvent`, etc. |
| `resolve_communication(action, state)` | `communication.py` | Determine witnesses, degradation, knowledge transfer; return events |
| `apply_action(validated, state)` | `apply.py` | Central dispatcher; mutates state via events; returns `list[GameEvent]` |

### Dependencies

- Depends on: Workstream 1 (event log), `engine.models.*`
- Required by: Workstream 4 (round loop calls validate→apply), Workstream 5 (scripted keeper uses validate/apply), Workstream 7 (engine tests exercise rules)

### Acceptance Criteria

- [ ] `validate_action` rejects invalid moves (locked doors, non-adjacent rooms, wrong room for talk)
- [ ] Revelation DAG: facts only reveal when ALL prerequisites met; cycle detection on load
- [ ] Tier crossing (0→1, 1→2, 2→3) applies declared sanity/rift/NPC/safe-zone costs
- [ ] Sanity loss at thresholds (80, 60, 40, 20) triggers `SanityLevel` change + potential false belief
- [ ] Rift/trust symmetric: `character.rift[target]` and `target.rift[character]` track independently
- [ ] Hotel activity pool resets each night; actions have fixed costs (whisper=1, show_thing=2, lock_door=1, corrupt_echo=3)
- [ ] Storm stages advance on schedule; stage effects (phone cut, road blocked) are applied as events
- [ ] Communication actions respect hotel degradation (phone lines cut, intercom degraded)
- [ ] All validators/rules are pure functions — no I/O, no framework imports

---

## Workstream 3: Projections System

### Files to Create/Extend

```
backend/engine/projections.py        # Build Player/Keeper/NPC/Narrator projections (extend existing)
backend/engine/projections/builders.py  # Pure builder functions per projection type
backend/engine/projections/filters.py   # Knowledge leak prevention filters
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `build_player_projection(state, player_id, context)` | `projections.py` | Sanitized view for one player — only what their character perceives |
| `build_keeper_projection(state, context)` | `projections.py` | Full orchestration view for Keeper agent |
| `build_npc_projection(state, npc, context)` | `projections.py` | NPC view filtered by belief mode |
| `build_narrator_projection(state, character_id, events, context)` | `projections.py` | Personalized narration context |
| `filter_knowledge_for_character(state, character_id, facts)` | `filters.py` | Strip facts character doesn't know; inject false beliefs as "knowledge" |
| `filter_events_for_witnesses(events, character_id)` | `filters.py` | Only events where character is in `witness_ids` |
| `sanitize_character_sheet(other, viewer)` | `filters.py` | Strip private fields (sanity numeric, rift numeric, false beliefs) |

### Dependencies

- Depends on: `engine.models.projections`, `engine.models.state`, `engine.models.events`
- Required by: Workstream 4 (round loop builds projections for scripted keeper), Workstream 5 (scripted keeper consumes projections), Workstream 7 (projection leak tests)

### Acceptance Criteria

- [ ] Player projection **never** contains: other characters' numeric sanity/rift, unrevealed lore facts, world truth, hotel internal state
- [ ] Player projection **does** contain: own character sheet (full), visible props/characters in room, known lore facts, false beliefs (as if true), hearsay with source names, environmental cues
- [ ] Two players in different rooms receive different `visible_characters`, `visible_props`, `recent_events`
- [ ] Keeper projection contains all characters, all rooms, pending intents, full revelation DAG status
- [ ] NPC projection filters perceived characters through `BeliefMode` (CORRECT=truth, LYING=inverted, BROKEN=corrupted, FOLKLORIC=metaphorical)
- [ ] Dedicated test: `test_no_knowledge_leak_between_players` — player A's unrevealed facts never appear in player B's projection

---

## Workstream 4: Round Loop Driver

### Files to Create

```
backend/gateway/rounds.py            # Round loop: collect → resolve → apply → narrate → publish
backend/gateway/intent_queue.py      # Per-round intent buffer (player_id → ActionDraft)
backend/gateway/state_machine.py     # Session state machine: SETUP → ACTIVE → ROUND_N → ENDED
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `RoundLoop.run_round(session_id)` | `rounds.py` | Orchestrate one full round; return `RoundResult` |
| `collect_intents(session_id, timeout_seconds)` | `rounds.py` | Wait for all active players' intents (or timeout) |
| `resolve_intents(intents, state)` | `rounds.py` | Scripted keeper: convert `ActionDraft` → `ValidatedAction` via `validate_action` |
| `apply_and_log(validated_actions, state)` | `rounds.py` | Call `apply_action` for each; append events to log; persist |
| `narrate_events(events, state)` | `rounds.py` | For each character, build narrator projection + generate narration |
| `publish_results(session_id, round_result)` | `rounds.py` | Fan out per-player narration + updated sheets (WebSocket stub for M1) |
| `IntentQueue.add_intent(player_id, draft)` | `intent_queue.py` | Thread-safe buffer; reject duplicate/late intents |
| `SessionStateMachine.transition(session_id, new_state)` | `state_machine.py` | Valid transitions only; persist state |

### Dependencies

- Depends on: Workstream 1 (persistence), Workstream 2 (validate/apply), Workstream 3 (projections)
- Required by: Workstream 5 (scripted keeper called from `resolve_intents`), Workstream 8 (integration test drives full rounds)

### Acceptance Criteria

- [ ] Round loop executes: `ROUND_START` event → collect intents → resolve → apply → `ClockTick`/`StormAdvance` → narrate → `ROUND_END` event
- [ ] All player intents for a round are collected **before** any resolution (simultaneous intent)
- [ ] Intent timeout (default 60s) auto-submits `WaitAction` for missing players
- [ ] Events persisted to SQLite event log within the round
- [ ] State snapshot saved every 10 rounds
- [ ] Deterministic ordering: actions resolved in `player_id` sort order (declared rule)
- [ ] Round result contains: `events`, `per_player_narration`, `updated_sheets`, `clocks`

---

## Workstream 5: Scripted Keeper

### Files to Create

```
backend/agents/keeper/scripted.py    # Deterministic intent resolution for M1
backend/agents/keeper/base.py        # Keeper protocol interface (for M2 LLM keeper)
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `ScriptedKeeper` | `scripted.py` | Implements `KeeperProtocol`; no LLM calls |
| `resolve_intents(projection: KeeperProjection) -> list[ValidatedAction]` | `scripted.py` | For each pending intent: validate via engine; on error, apply fallback (WaitAction) |
| `propose_hotel_actions(state) -> list[ValidatedAction]` | `scripted.py` | Deterministic hotel behavior: spend activity points on whispers/locks/show_things per fixed rules |
| `order_actions(actions) -> list[ValidatedAction]` | `scripted.py` | Sort by: hotel actions first, then player actions by `player_id` |
| `FallbackAction` | `scripted.py` | `WaitAction` / `ConfusedAction` when validation fails |

### Dependencies

- Depends on: Workstream 2 (validate_action), Workstream 3 (KeeperProjection), Workstream 4 (called from round loop)
- Required by: Workstream 8 (integration test uses scripted keeper)

### Acceptance Criteria

- [ ] Scripted keeper produces valid `ValidatedAction` for every player intent in test scenario
- [ ] On validation error, returns `WaitAction` with error logged (bounded retry not needed in M1)
- [ ] Hotel actor spends activity points deterministically: prefers targeting lowest-sanity character, whispers tier-0 facts, locks doors to block movement
- [ ] No LLM imports, no async HTTP calls — pure Python
- [ ] Implements `KeeperProtocol` interface so M2 can swap in LLM keeper

---

## Workstream 6: Mini Scenario (M1 Test Scenario)

### Files to Create

```
backend/scenarios/m1_test.yaml           # Scenario definition (YAML)
backend/scenarios/loader.py              # YAML → Pydantic loader
backend/scenarios/models.py              # Scenario Pydantic models (if not in engine/models)
```

### Scenario Content (m1_test.yaml)

```
scenario_id: "m1_test"
name: "M1 Smoke Test — The Grandview Off-Season"
version: "0.1.0"
max_nights: 3

world_truth:
  entity_nature: "The hotel is a succession engine — it replaces caretakers with echoes."
  entity_goal: "Complete the succession before the storm breaks."
  lake_role: "The lake is the entity's memory; severing the connection breaks the cycle."
  win_conditions:
    - "leave_before_commitment"  # Escape via rowboat before night 3
    - "break_succession"         # Destroy the guest book in boiler room
    - "sever_lake_connection"    # Drain the boiler → lake link
  loss_conditions:
    - "all_succumbed"            # All characters sanity < 20 or rift > 80
    - "succession_completed"     # Hotel activity reaches 100 on night 3

tier_definitions:
  0: "Surface oddities — cold spots, old ledgers, staff rumors."
  1: "The hotel has a pattern — previous caretakers vanished, guest book names repeat."
  2: "The hotel *replaces* people. The lake feeds it. The guest book is the contract."
  3: "The entity is the hotel's hunger given form. Succession is a ritual. You can break it."

zones:
  - zone_id: "main_floor"
    name: "Main Floor"
    description: "Lobby, dining room, kitchen, office."
    room_ids: ["lobby", "dining", "kitchen", "office"]
    hotel_activity_level: 10
    connected_zone_ids: ["upper_floor", "basement"]
  - zone_id: "upper_floor"
    name: "Guest Floor"
    description: "Guest rooms, hallway, linen closet."
    room_ids: ["room_101", "room_102", "room_103", "hallway", "linen"]
    hotel_activity_level: 20
    connected_zone_ids: ["main_floor"]
  - zone_id: "basement"
    name: "Basement"
    description: "Boiler, generator, storage, lake access tunnel."
    room_ids: ["boiler", "generator", "storage", "tunnel"]
    hotel_activity_level: 30
    connected_zone_ids: ["main_floor"]
    special_properties: { "lake_access": true }

rooms: (4 rooms minimum — lobby, dining, boiler, room_101)
  - room_id: "lobby"
    zone_id: "main_floor"
    name: "Lobby"
    description: "Rotunda with guest ledger, rotary switchboard, brass mail chutes."
    condition: "dusty"
    prop_ids: ["guest_ledger", "switchboard", "front_door_key"]
    connected_room_ids: { "north": "dining", "east": "office", "up": "hallway" }
  - room_id: "dining"
    zone_id: "main_floor"
    name: "Dining Room"
    description: "Long tables, dusty chandeliers, kitchen access."
    condition: "pristine"
    prop_ids: ["silver_service", "wine_cellar_key"]
    connected_room_ids: { "south": "lobby", "west": "kitchen" }
  - room_id: "boiler"
    zone_id: "basement"
    name: "Boiler Room"
    description: "Massive iron boiler, pressure gauges, tunnel to lake pump."
    condition: "corrupted"
    hazard: "supernatural"
    hazard_severity: 40
    prop_ids: ["boiler_controls", "guest_book", "drain_valve"]
    connected_room_ids: { "up": "generator", "down": "tunnel" }
  - room_id: "room_101"
    zone_id: "upper_floor"
    name: "Room 101"
    description: "Standard guest room. A diary on the nightstand."
    condition: "dusty"
    prop_ids: ["guest_diary", "room_key_101"]
    connected_room_ids: { "hallway": "hallway" }

props: (enough for interaction)
  - prop_id: "guest_ledger"
    prop_type: "GUEST_BOOK"
    name: "Guest Ledger"
    description: "Names repeat every 20 years. Last entry: 'J. Caretaker — 1954'."
    room_id: "lobby"
    lore_fact_ids: ["fact_repeating_names"]
  - prop_id: "guest_book"
    prop_type: "GUEST_BOOK"
    name: "The True Guest Book"
    description: "Bound in leather. Names written in different hands — same handwriting."
    room_id: "boiler"
    lore_fact_ids: ["fact_succession_ritual", "fact_lake_connection"]
  - prop_id: "guest_diary"
    prop_type: "DIARY"
    name: "Guest Diary"
    description: "'Day 12. The walls breathe. The lake calls. He says I'm next.'"
    room_id: "room_101"
    lore_fact_ids: ["fact_previous_caretaker_madness"]
  - prop_id: "switchboard"
    prop_type: "SWITCHBOARD"
    name: "Switchboard"
    description: "Lines 1-4: rooms. Line 5: outside (dead). Line 0: hotel."
    room_id: "lobby"
    lore_fact_ids: ["fact_hotel_line"]
  - prop_id: "boiler_controls"
    prop_type: "BOILER"
    name: "Boiler Controls"
    description: "Pressure at 90%. Drain valve rusted shut."
    room_id: "boiler"
    state: { "pressure": 90, "drain_seized": true }
  - prop_id: "drain_valve"
    prop_type: "CUSTOM"
    name: "Lake Drain Valve"
    description: "Opens boiler to lake tunnel. Requires crowbar."
    room_id: "boiler"
    is_portable: false

lore_facts: (5 facts, tiers 0-2)
  - lore_fact_id: "fact_repeating_names"
    tier: 0
    title: "Repeating Names in Ledger"
    content: "The guest ledger shows the same names recurring every ~20 years: J. Caretaker, M. Cook, T. Groundskeeper."
    category: "history"
    prerequisites: []
    location_requirements: ["lobby"]
    action_triggers: ["examine"]
    sanity_cost: 0
    rift_cost: 0
  - lore_fact_id: "fact_hotel_line"
    tier: 0
    title: "Switchboard Line 0 — The Hotel"
    content: "The switchboard has a line labeled '0 — Hotel'. It connects to nothing visible."
    category: "mechanics"
    prerequisites: []
    location_requirements: ["lobby"]
    action_triggers: ["examine", "use"]
    sanity_cost: 1
    rift_cost: 0
  - lore_fact_id: "fact_previous_caretaker_madness"
    tier: 1
    title: "Previous Caretaker's Descent"
    content: "The 1954 caretaker heard the lake, wrote about 'succession', vanished in the storm."
    category: "history"
    prerequisites: ["fact_repeating_names"]
    location_requirements: ["room_101"]
    action_triggers: ["examine", "read_journal"]
    sanity_cost: 5
    rift_cost: 0
  - lore_fact_id: "fact_succession_ritual"
    tier: 2
    title: "The Succession Ritual"
    content: "The hotel replaces caretakers by writing their names in the True Guest Book during the storm's peak. The boiler room is the ritual site."
    category: "entity"
    prerequisites: ["fact_previous_caretaker_madness", "fact_hotel_line"]
    location_requirements: ["boiler"]
    action_triggers: ["examine", "use"]
    sanity_cost: 15
    rift_cost: 10
    is_hidden_truth: true
  - lore_fact_id: "fact_lake_connection"
    tier: 2
    title: "The Lake Feeds the Hotel"
    content: "A tunnel connects the boiler to the lake. The entity's memory resides in the water. Draining the boiler severs the connection."
    category: "lake"
    prerequisites: ["fact_succession_ritual"]
    location_requirements: ["boiler", "tunnel"]
    action_triggers: ["examine", "use"]
    sanity_cost: 20
    rift_cost: 15
    is_hidden_truth: true

revelation_dag:
  edges:
    "fact_previous_caretaker_madness": ["fact_repeating_names"]
    "fact_succession_ritual": ["fact_previous_caretaker_madness", "fact_hotel_line"]
    "fact_lake_connection": ["fact_succession_ritual"]

tier_crossing_costs:
  "0->1": { "base_sanity_cost": 5, "base_rift_cost": 0 }
  "1->2": { "base_sanity_cost": 15, "base_rift_cost": 10, "safe_zones_lost": ["main_floor"] }
  "2->3": { "base_sanity_cost": 30, "base_rift_cost": 20, "npc_defection_chance": 0.3 }

characters: (2 PCs)
  - character_id: "char_alex"
    name: "Alex Chen"
    archetype: "caretaker"
    player_id: "player_1"
    location: { "zone_id": "main_floor", "room_id": "lobby" }
    sanity: 100
    inventory: ["flashlight", "master_key"]
  - character_id: "char_morgan"
    name: "Morgan Vance"
    archetype: "historian"
    player_id: "player_2"
    location: { "zone_id": "upper_floor", "room_id": "room_101" }
    sanity: 100
    inventory: ["notebook", "camera", "room_key_101"]

npcs: (2 NPCs)
  - npc_id: "npc_cook"
    name: "Mrs. Halloway"
    role: "STAFF"
    character_id: "npc_char_cook"
    belief_mode: "FOLKLORIC"
    knowledge_slice: "slice_cook"
    location: { "zone_id": "main_floor", "room_id": "kitchen" }
    motivation: "Keep the hotel running. Feed everyone."
    fear: "The cold. The dark."
  - npc_id: "npc_echo"
    name: "The 1954 Caretaker"
    role: "ECHO"
    character_id: "npc_char_echo"
    belief_mode: "BROKEN"
    knowledge_slice: "slice_echo"
    location: { "zone_id": "basement", "room_id": "boiler" }
    motivation: "Warn them. Complete the ritual."
    fear: "Being replaced."

knowledge_slices:
  - slice_id: "slice_cook"
    name: "Cook's Knowledge"
    lore_fact_ids: ["fact_repeating_names"]
    belief_mode: "FOLKLORIC"
  - slice_id: "slice_echo"
    name: "Echo's Knowledge"
    lore_fact_ids: ["fact_repeating_names", "fact_previous_caretaker_madness", "fact_succession_ritual"]
    belief_mode: "BROKEN"

hotel_economy:
  max_activity_points_per_night: 8
  action_costs:
    whisper: 1
    show_thing: 2
    lock_door: 1
    corrupt_echo: 3

storm_timeline:
  stages:
    0: { description: "Clear, cold night.", effects: [] }
    1: { description: "Wind rising. Pressure dropping.", effects: ["unease"] }
    2: { description: "Storm hits. Phone lines cut.", effects: ["phone_lines_cut"] }
    3: { description: "Whiteout. Road blocked. Power flickers.", effects: ["road_blocked", "power_unstable"] }
    4: { description: "Total isolation. Hotel on generator.", effects: ["generator_only", "hotel_activity_max"] }
  rounds_per_stage: 3

endings:
  - ending_id: "escape_by_boat"
    condition: "characters_in_room:tunnel AND prop:rowboat_used AND night<3"
    description: "You row across the black lake as the hotel screams behind you."
  - ending_id: "break_succession"
    condition: "lore_fact:fact_succession_ritual_known AND prop:guest_book_destroyed"
    description: "The book burns. The hotel shudders. The succession is broken."
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `load_scenario(path)` | `loader.py` | Parse YAML → `Scenario` Pydantic model |
| `initialize_state(scenario)` | `loader.py` | Build initial `GameState` from scenario (zones, rooms, props, characters, lore, DAG) |
| `Scenario` | `models.py` | Pydantic model for scenario definition |

### Dependencies

- Depends on: `engine.models.*` (all model types)
- Required by: Workstream 7 (engine tests use scenario), Workstream 8 (integration test loads scenario)

### Acceptance Criteria

- [ ] YAML loads without error into Pydantic models
- [ ] `initialize_state` produces valid `GameState` with all cross-references resolved (room→zone, prop→room, character→room, lore→DAG)
- [ ] Revelation DAG validates acyclic; `get_revealable_facts(empty_set)` returns tier-0 facts only
- [ ] Two characters start in different zones (split-party from round 1)
- [ ] Hotel economy configured: 8 activity points/night, action costs defined
- [ ] Storm timeline: 5 stages, 3 rounds each, effects declared
- [ ] Two distinct win conditions encoded in `endings`

---

## Workstream 7: Engine Tests

### Files to Create

```
backend/tests/engine/test_revelation_gating.py     # Revelation DAG, tier crossing, costs
backend/tests/engine/test_knowledge_updates.py     # Knowledge set, false beliefs, hearsay, sharing
backend/tests/engine/test_split_party_perception.py # Projections: different rooms = different views
backend/tests/engine/test_replay_equality.py       # Deterministic fold: same events = identical state
backend/tests/engine/test_hotel_economy.py         # Activity points, costs, night reset
backend/tests/engine/test_sanity_rift.py           # Sanity thresholds, rift mechanics, false beliefs
backend/tests/engine/test_communication.py         # Talk/shout/phone/intercom/journal resolution
backend/tests/engine/conftest.py                   # Fixtures: scenario, initial_state, event_log
```

### Key Test Cases (per file)

| Test File | Critical Tests |
|-----------|----------------|
| `test_revelation_gating.py` | `test_tier_0_reveals_without_prereqs`, `test_tier_1_blocks_without_prereq`, `test_tier_crossing_applies_costs`, `test_dag_cycle_detection_on_load` |
| `test_knowledge_updates.py` | `test_examine_adds_lore_to_knowledge`, `test_share_transfers_knowledge`, `test_false_belief_injected_on_sanity_threshold`, `test_hearsay_tracks_source`, `test_journal_read_gains_knowledge_and_false_beliefs` |
| `test_split_party_perception.py` | `test_player_a_sees_room_props_only`, `test_player_b_in_different_room_sees_nothing_of_a`, `test_whisper_only_target_sees_content`, `test_projection_never_leaks_numeric_sanity_of_others` |
| `test_replay_equality.py` | `test_fold_events_deterministic`, `test_replay_from_snapshot_plus_events_equals_full_replay`, `test_byte_identical_state_after_replay` |
| `test_hotel_economy.py` | `test_activity_points_spent_on_whisper`, `test_night_reset_restores_pool`, `test_insufficient_points_blocks_action` |
| `test_sanity_rift.py` | `test_sanity_loss_at_threshold_changes_level`, `test_rift_increase_decreases_trust`, `test_false_belief_formed_on_tier_crossing` |
| `test_communication.py` | `test_talk_same_room_shares_knowledge`, `test_shout_adjacent_rooms_heard`, `test_phone_fails_when_lines_cut`, `test_intercom_zone_broadcast`, `test_journal_persists_and_discoverable` |

### Dependencies

- Depends on: Workstreams 1–3 (engine core), Workstream 6 (scenario fixture)
- Required by: CI gate — all must pass before M1 merge

### Acceptance Criteria

- [ ] All tests pass with `pytest backend/tests/engine/ -v`
- [ ] `test_replay_equality` is the **sacred test** — any state model change must keep replays byte-identical or justify why
- [ ] Projection leak tests assert: `player_a_projection.known_lore_facts` ∩ `player_b_unrevealed_facts` = ∅
- [ ] Coverage target: ≥90% on `engine/validators/`, `engine/rules/`, `engine/projections.py`

---

## Workstream 8: Integration Test — Full Scripted Playthrough

### Files to Create

```
backend/tests/integration/test_m1_scenario.py    # End-to-end scripted scenario run
```

### Test Scenario (deterministic intent sequence)

```
Round 1:
  - Alex (lobby): examine guest_ledger → reveals fact_repeating_names
  - Morgan (room_101): examine guest_diary → reveals fact_previous_caretaker_madness
  Hotel: whisper to Alex (fact_hotel_line), spend 1 AP

Round 2:
  - Alex: move to dining
  - Morgan: move to hallway
  Hotel: lock_door boiler (block access), spend 1 AP

Round 3:
  - Alex: examine switchboard → reveals fact_hotel_line, use line 0
  - Morgan: shout "Alex, found something!"
  Hotel: show_thing to Morgan (vision of 1954 caretaker), spend 2 AP

Round 4:
  - Alex: move to office, examine papers
  - Morgan: move to linen, examine
  Storm advances to stage 2 (phone lines cut)

Round 5:
  - Alex: phone Morgan → fails (lines cut)
  - Morgan: intercom main_floor "Lines dead"
  Hotel: corrupt_echo npc_echo → BROKEN→HOTEL_DIRECT, spend 3 AP

Round 6:
  - Alex: move to lobby, shout to upper
  - Morgan: move to hallway, shout down
  - Both: meet in hallway (split party merges)

Round 7:
  - Alex: move to generator (via main→basement)
  - Morgan: move to boiler
  Hotel: whisper to both (succession truth), spend 2 AP

Round 8:
  - Alex: examine boiler_controls
  - Morgan: examine guest_book → reveals fact_succession_ritual (tier 2), sanity -15
  Hotel: lock_door tunnel, spend 1 AP

Round 9:
  - Alex: use crowbar on drain_valve (need to find crowbar first)
  - Morgan: read journal (Alex's earlier entry)
  Storm stage 3 (road blocked)

Round 10:
  - Both: use drain_valve → reveals fact_lake_connection (tier 2), sanity -20
  - Ending check: fact_lake_connection known + drain_valve used → "sever_lake_connection" win

... continue to night 3 or win condition ...
```

### Key Functions/Classes

| Symbol | Location | Responsibility |
|--------|----------|----------------|
| `test_full_scripted_playthrough()` | `test_m1_scenario.py` | Load scenario → initialize state → run 10+ rounds via `RoundLoop` with scripted intents → assert final state matches expected |
| `ScriptedPlayer` | `test_m1_scenario.py` | Helper: feeds pre-defined intents per round |
| `assert_final_state(state)` | `test_m1_scenario.py` | Verify: win condition met, lore facts revealed, sanity/rift values, event log length |

### Dependencies

- Depends on: Workstreams 1–5 (full stack), Workstream 6 (scenario), Workstream 7 (engine tests pass)
- Required by: M1 exit criterion

### Acceptance Criteria

- [ ] `test_full_scripted_playthrough` passes — runs 10+ rounds without error
- [ ] Final state contains: `fact_lake_connection` revealed to both characters, `sanity < 60` for both, `rift > 20` between them
- [ ] Event log contains: `SESSION_START`, 10× `ROUND_START`/`ROUND_END`, `MoveEvent`, `ExamineEvent`, `RevelationEvent`, `SanityEvent`, `HotelActionEvent`, `StormAdvanceEvent`, `SESSION_END`
- [ ] Replay test: fold(event_log) == final_state (byte-identical)
- [ ] No knowledge leaks: Morgan never sees `fact_hotel_line` unless shared; Alex never sees `fact_previous_caretaker_madness` unless shared

---

## Cross-Workstream Dependency Graph

```
WS1 (Events/Persistence) ──► WS2 (Rules) ──► WS4 (Round Loop) ──► WS8 (Integration)
      │                          │                ▲
      │                          ▼                │
      └──────────► WS3 (Projections) ─────────────┘
                           │
                           ▼
                    WS5 (Scripted Keeper)
                           │
                    WS6 (Scenario) ──► WS7 (Engine Tests)
                           │
                           └──────────────────► WS8
```

**Parallelizable groups:**
- Group A (start immediately): WS1, WS6
- Group B (after WS1 models stable): WS2, WS3
- Group C (after WS2, WS3): WS4, WS5
- Group D (after WS1-3): WS7
- Group E (after all): WS8

---

## Milestone Exit Checklist (Definition of Done for M1)

- [ ] All 8 workstreams' acceptance criteria met
- [ ] `pytest backend/tests/engine/ backend/tests/integration/test_m1_scenario.py -v` passes
- [ ] No `FastAPI`, `httpx`, `openrouter`, `pydantic-ai` imports in `backend/engine/`
- [ ] Replay determinism verified: `test_replay_equality` passes
- [ ] Zero knowledge leaks verified: `test_split_party_perception` passes
- [ ] Scenario `m1_test.yaml` loads and plays end-to-end via scripted keeper
- [ ] Human can run: `python -m backend.gateway.main --scenario m1_test --rounds 10 --players 2` and see per-player narration output

---

## Estimated Effort (Rough)

| Workstream | Files | Est. Days |
|------------|-------|-----------|
| WS1: Events/Persistence | 3 | 2 |
| WS2: Core Rules | 7 | 4 |
| WS3: Projections | 3 | 2 |
| WS4: Round Loop | 3 | 2 |
| WS5: Scripted Keeper | 2 | 1 |
| WS6: Mini Scenario | 3 | 1 |
| WS7: Engine Tests | 8 | 3 |
| WS8: Integration Test | 1 | 1 |
| **Total** | **30** | **~16 days** |

---

## Notes for Implementers

1. **Engine purity is non-negotiable.** If `engine/` imports `fastapi` or `httpx`, stop and refactor.
2. **Projections are the security boundary.** Every leak is a bug. Write the leak test first (WS7), then make it pass (WS3).
3. **Replay equality is the regression anchor.** Any state model change must pass `test_replay_equality` or have a documented, reviewed justification.
4. **Scenario file is the contract.** If a feature can't be expressed in `m1_test.yaml`, it probably belongs in the engine, not in prompts (per PROJECT.md §10 rule 6).
5. **Scripted keeper is disposable but the protocol is not.** `KeeperProtocol` in `agents/keeper/base.py` is the M2 interface — design it carefully.
6. **No new infrastructure.** SQLite, one process, no Redis/Postgres/Docker. If you need it, ask first.