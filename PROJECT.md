# NIGHTSHIFT AT THE GRANDVIEW
## An AI Game-Master Engine for Multiplayer Cosmic Horror — Project Kickoff

> **Status:** Design brief / kickoff document
> **Version:** 0.1 (2026-11-20)
> **Purpose:** Foundational reference for implementation. Follow-up implementation
> details will be fleshed out from this document, possibly with coding agents.
> Where this document is ambiguous, the design principles in §1 win arguments.

---

## 1. Project Vision

NIGHTSHIFT is an AI-powered game master engine that runs **dread-and-investigation
cosmic horror sessions** (The Shining is the tonal reference: 1970s/80s isolated
rural hotel, lake outside, slow-building wrongness) for **2–4 simultaneous players**,
each controlling their own character through a web client.

**What makes it technically interesting — this is a learning project first:**

- **Agent orchestration:** a Keeper (orchestrator/GM) agent plus specialist agents
  (NPC Voices, Narrator, later Dream sequences) cooperating on a shared, strictly
  validated world state.
- **MLOps for LLMs:** full tracing of every LLM call (tokens, cost, latency,
  trace IDs), replayable sessions, eval suites per scenario, and regression testing
  across model/prompt changes.
- **The iron rule:** *LLMs propose; code disposes.* No LLM ever mutates state
  directly. All mutations flow through deterministic, schema-validated engine APIs.

**Non-goals (deliberately):**
- Real-time gameplay (sessions are **turn-based rounds**).
- Survival/management mechanics (no hunger/ammo bookkeeping).
- LLM-decided plot. The scenario's hidden truth is fixed at authoring time.
- Microservices, Kubernetes, Redis, Celery, Postgres. One process, one DB file.

---

## 2. Game Design Summary (drives the architecture)

- **Setting:** Grandview Hotel (placeholder name), remote lakefront, late-1970s
  Colorado Rockies. Off-season. A winter caretaking party arrives. A storm closes
  in — the classic isolation ratchet.
- **Antagonist:** the **hotel itself** (history, memory, hunger), with the **lake**
  as an older, exterior, silent second pole. The hotel is a *stateful actor* whose
  moves go through the same validated tool-call interface as everything else.
- **Genre beat:** dread-and-investigation slow burn. Knowing more costs you.
  Failure modes are absorbing too much truth (sanity) and losing trust within
  the party (rift).
- **Truth model:** tiered revelation (Tier 0 surface → Tier 1 unease →
  Tier 2 partial comprehension → Tier 3 the real shape of it). Each tier crossing
  has declared costs. Revelation conditions form a DAG validated topologically.
- **Multiplayer core:** knowledge asymmetry is the horror engine. Characters
  perceive different things, know different things, and can only share knowledge
  through explicit in-game communication actions.

---

## 3. System Architecture

### 3.1 Component diagram

```
┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│  Player Web │   │  Player Web │   │  Keeper     │
│  Client (A) │   │  Client (B) │   │  Console    │
│  TS/React   │   │  TS/React   │   │  (privileged)│
└──────┬──────┘   └──────┬──────┘   └──────┬──────┘
       │  WebSocket      │                 │
       └────────┬────────┴─────────────────┘
                ▼
┌───────────────────────────────────────────────┐
│              API Gateway (FastAPI)             │
│   auth · session mgmt · round-loop driver      │
│   projection/sanitization · WS fan-out         │
└──────┬────────────────────────────┬───────────┘
       │ in-process calls           │ in-process
       ▼                            ▼
┌───────────────┐          ┌─────────────────────┐
│  Agent Layer  │          │    Game Engine      │
│  (Keeper,     │◀─propsals│  pure Python        │
│  Voices,      │─tools───▶│  validators · rules │
│  Narrator)    │  errors  │  event sourcing     │
└───────┬───────┘          └──────────┬──────────┘
        │ HTTPS                SQL / appends
        ▼                             ▼
┌───────────────┐          ┌─────────────────────┐
│  OpenRouter   │          │  SQLite (WAL mode)  │
│  (LLM router) │          │  state + event log  │
└───────────────┘          └─────────────────────┘
```

**One process, one database file, one external API.** Deliberately boring
infrastructure; all learning budget goes to the engine and agent layers.

### 3.2 Component responsibilities

#### API Gateway — FastAPI
- Session lifecycle: create/join session, assign players to characters.
- Receives player **intents** (structured or free text), buffers them per round.
- Drives the **round loop** (§4).
- Builds **projections** (sanitized views of state per player/agent — §5.4).
- Fans out per-player filtered narration over WebSockets; never blocks one
  player's delivery on another player's LLM latency (async, concurrent).
- Serves static files for the SPA. Never trusts any client-submitted action;
  everything re-validates at the engine.

#### Game Engine — pure Python package
- Domain models: world truth, zones/rooms, character sheets, knowledge sets,
  clocks, hotel actor state, lore ledger (§5).
- Two central operations:
  - `validate(intent_or_action, state) -> ValidatedAction | StructuredErrors`
  - `apply(action, state) -> list[Event]`
- Event-sourced: state is a fold over the append-only event log. Deterministic,
  replayable, unit-testable. **Zero LLM, zero I/O, zero framework imports** at
  its core.
- Implements the mechanical soul of the game: revelation DAG gating,
  tier-crossing costs, knowledge-set updates, perception filtering inputs,
  hotel activity-point economy, sanity/rift effects, false-knowledge injection.

#### Agent Layer — LLM components
- **Keeper (orchestrator):** parses each player's intent → proposes structured
  actions; orders and merges simultaneous intents; manages scene flow and
  tension pacing (when to withhold, when to deliver a hint, when the hotel
  brushes past). Never touches state except via proposals.
- **Voices:** one instance per NPC (human staff, guests, echoes of the hotel).
  Answers *only* from that NPC's knowledge slice + belief mode (correct /
  lying / broken-or-folkloric). Echo NPC knowledge slices derive from the
  hotel's knowledge, revealed selectively; a state flag can flip an echo from
  "residual repetition" to "the hotel speaking to you."
- **Narrator:** turns resolved events into prose. Period-consistent voice
  (1970s texture: rotary phones, switchboard logs, guest ledgers, polaroids).
  No authority over facts; output is scanned for entity names not present in
  state (first anti-hallucination eval).
- **Dream/Hallucination agent (later phase):** generates non-canonical
  interludes on sanity-threshold crossings. Outputs explicitly flagged
  unreliable/non-canonical — an agent whose output never enters state.

**Boundary contract:** agents receive **projections** (sanitized context they
may legitimately know) and return **proposals** (strict schema-validated tool
calls or narration drafts). The engine validates; rejections return structured
errors agents may retry against. Violating this boundary is the #1 architectural
risk. Never let the agent layer mutate state "just this once."

#### LLM access
- Single thin async client wrapper over **OpenRouter**: retry/backoff,
  timeout, token + cost accounting on every call, trace-ID propagation.
  Written by hand in early phases (learning value), replaced by **pydantic-ai**
  in a later phase.
- Per-role model routing (cheap models for Voices/Narrator, stronger for
  Keeper) — OpenRouter makes A/B and regression testing across models trivial.

#### Observability
- Every agent invocation carries a trace ID; spans (input projection hash,
  prompt, model, tokens, cost, latency, output, validation outcome) are logged
  as JSON-lines in early phases; migrate to **self-hosted Langfuse** later.
- The Keeper Console (web) doubles as the observability surface: full state,
  all clocks, all knowledge sets, event log, live traces.

### 3.3 Communication
- Players ⇄ Gateway: WebSocket (intent up; filtered, streamed narration down).
- Gateway ⇄ Engine: in-process synchronous calls (fast, pure).
- Gateway ⇄ Agent layer: in-process async calls (LLM calls are the latency).
- Agent layer → OpenRouter: HTTPS (the only external network dependency).
- Everything is in one deployable monolith (`uvicorn`).

---

## 4. Round Loop (turn structure)

Turn-based rounds, not real-time. Per round:

1. **Intent collection.** Each player privately submits intent for their
   character. Intents may be submitted *simultaneously* (players cannot react
   to each other's choices in-round — this is where interpersonal horror lives).
   Intent = structured verb + target + free-text elaboration.
2. **Resolution.** Keeper agent parses/interprets each intent (free text →
   proposed structured actions), merges and conflict-checks across players,
   orders resolution (declared, deterministic ordering rules), and submits
   proposals to the engine for validation. Invalid proposals return structured
   errors; Keeper may retry (bounded attempts).
3. **Event application.** Validated actions apply; event log appends; clocks
   tick; revelation DAG checks run; hotel actor may spend activity points on
   its own validated moves (whispers, locked doors, visions).
4. **Narration.** Narrator converts resolved events into prose — streamed,
   and **filtered into personalized views** (§5.4): each player receives only
   what their character perceived. Two characters in the same room can get
   different narration.
5. **Publish.** Gateway fans out per-player feeds over WebSocket; character
   sheets update (sanity, journal, rift, hearsay).

---

## 5. State Model (load-bearing decisions)

Four layers, all persisted in SQLite, all event-sourced:

### 5.1 World truth
Canonical facts: the entity's nature, the hotel's properties and history, the
lake connection, win-condition prerequisites. **Never directly readable** by
any agent or player; only exposed through revelation conditions. A character
can hold *false* knowledge (belief ≠ truth) — the model distinguishes them
per character.

### 5.2 Zones and rooms
Map as graph; per-room condition, objects present (enumerable prop universe:
ledger, switchboard, bar, generator, rowboats...), hazards, hotel activity
level per zone. Zone-level state enables split-party parallel scenes.

### 5.3 Character sheets
Per character: controller (player ID or NPC), location, inventory, sanity/stress
track, trust/rift levels toward other characters, and a **knowledge set**:
IDs of revealed facts this character has been exposed to, plus false beliefs
(marked as such internally, NOT visually distinguished in the UI — players
shouldn't know which hearsay is wrong). Private journals (player-writable;
can be found, read, or stolen by other characters — mechanically simple,
socially brutal).

### 5.4 Perception filtering & projections
Every event carries a list of witnessing characters. Personalized narration
derives from witness lists + character locations + knowledge sets. Projections
(sent to agents and players) are built by an explicit sanitization function —
never by dumping raw state into prompts. Knowledge leakage between players is
the #2 architectural risk; the projection builder is the fix and deserves
dedicated unit tests.

### 5.5 Lore ledger / revelation DAG
Each lore fact: tier (0–3), revelation condition (precondition facts, triggers,
locations), and cost of crossing (sanity, rift, NPC defection, safe-zone loss).
Conditions form a DAG; engine validates topological ordering — nothing reveals
before its prerequisites. Scenario authoring declares the DAG; the engine only
executes it.

### 5.6 Clocks and escalators
Storm timeline (one-way ratchet: phone lines night 2, road night 4...),
night/day counter, hotel hunger/activity meter, per-thread tier progress
(hotel thread, lake thread — two revelation DAGs with deliberate cross-links).

### 5.7 Hotel actor
Peer actor with its own action set (`whisper_through_pipes`, `show_thing`,
`lock_door`, `corrupt_echo`, ...) gated by preconditions (activity level,
zone state, time) and an **activity-point economy** per night — real costs,
not arbitrary spookiness. Hotel moves are validated events like any others.

### 5.8 Communication-as-mechanics
Knowledge travels only via explicit actions: `talk` (same room), `shout`
(adjacent), `phone`/`intercom` (only if the hotel hasn't degraded them — the
hotel can attack comms via its own validated actions). Journals persist and
are physically discoverable.

---

## 6. Scenario Format

A scenario is a versioned file (YAML parsed into Pydantic models, or pure
Pydantic modules): hidden truth, truth tier definitions, revelation DAG,
NPC roster with knowledge slices + belief modes, hotel action menu + economy,
storm timeline, win/loss conditions, seeded prop universe, opening scene.
**Scenario files double as eval datasets:** per-scenario automated eval suites
regression-test the full stack (e.g., "after N rounds with these intents, the
state must contain fact X and must not contain fact Y"). Author 2–3 small
scenarios early; they are the test corpus forever after.

First scenario outline: winter caretaking party arrives at the Grandview;
hidden truth defines what the hotel wants (succession/replacement) and the
lake's role; viable endings require specific Tier-2/3 revelations (leave before
commitment, break the succession, sever the lake connection).

---

## 7. Tech Stack (locked)

| Layer            | Choice                                | Notes |
|------------------|---------------------------------------|-------|
| Language (back)  | Python 3.12+                          | |
| Framework        | FastAPI                               | Async websockets, Pydantic native |
| Schema/contracts | Pydantic v2                           | OpenAPI types generated for frontend |
| Storage          | SQLite, WAL mode                      | State snapshot + append-only event log |
| LLM access       | OpenRouter via thin async wrapper     | → pydantic-ai in later phase |
| Tracing          | Hand-rolled JSON-lines w/ trace IDs   | → self-hosted Langfuse later phase |
| Frontend         | TypeScript + React + Vite SPA         | Websockets; types generated from OpenAPI |
| Package mgmt     | uv                                    | |
| Testing          | pytest                                | Engine must be trivially testable |
| Lint/format      | Ruff (backend), ESLint (frontend)    | TypeScript checked by `tsc` in frontend build |
| Deployment       | single uvicorn process + static files | No containers until wanted |

Frontend panels per player: scene feed (their filtered stream), character
sheet (sanity, inventory, journal, hearsay — never raw fact IDs), intent
composer (suggested verbs: go/examine/ask/use/share + free text). Separate
Keeper Console: full state, clocks, all knowledge sets, event log, traces.

---

## 8. Repository Layout (proposed)

```
nightshift/
├── backend/
│   ├── engine/            # PURE. No frameworks, no I/O, no LLM.
│   │   ├── models/        # Pydantic domain models (state, events, actions)
│   │   ├── validators/    # action validation
│   │   ├── rules/         # revelation DAG, sanity, rift, hotel economy
│   │   ├── events.py      # event log schema + fold/replay
│   │   └── projections.py # sanitized views for agents/players
│   ├── agents/
│   │   ├── client.py      # OpenRouter wrapper (retries, cost, trace IDs)
│   │   ├── keeper/        # intent parsing, ordering, tension pacing
│   │   ├── voices/        # NPC agents + belief modes
│   │   ├── narrator/      # prose generation + entity-scan guard
│   │   └── projections/   # prompt builders from engine projections
│   ├── gateway/
│   │   ├── main.py        # FastAPI app
│   │   ├── rounds.py      # round-loop driver
│   │   ├── ws.py          # websocket fan-out
│   │   └── persistence.py # SQLite access (snapshot + event log)
│   ├── scenarios/         # versioned scenario definitions (YAML/Pydantic)
│   ├── evals/             # per-scenario eval suites
│   └── tests/
│       ├── engine/        # exhaustive — this is the core
│       ├── projections/   # knowledge-leak tests
│       └── integration/   # scripted-keeper full sessions
├── frontend/              # Vite + React + TS
│   ├── src/player/        # feed, sheet, composer
│   ├── src/console/       # keeper console
│   └── src/api/           # generated OpenAPI client types
└── PROJECT.md             # this document
```

Key interfaces (signatures to refine in M1):

```python
# engine boundary
def validate(action: ActionDraft, state: GameState) -> ValidatedAction | list[EngineError]: ...
def apply(action: ValidatedAction, state: GameState) -> list[Event]: ...


# agent protocol
class Agent:
    async def propose(self, projection: Projection) -> Proposal: ...


# proposal contract
Proposal = KeeperActionProposals | NarrationDraft | DialogueLine  # strict schemas
```

---

## 9. Roadmap (status as of 2026-12-16)

The original M1–M5 sequence is a guide, not a claim about current status. The
repository now contains the event-sourced engine and scenario tests (M1), an
LLM Keeper and provider wrapper (M2), and the multiplayer web experience,
Voices, and Narrator (M3). These are implemented capabilities; keep their
invariants covered by tests as the project evolves. `backend/docs/M1_PLAN.md`
is retained as the original implementation checklist, not the active roadmap.

### Current priority — reliability and evaluation baseline

Before adding more agent behavior, make the existing end-to-end loop measurable
and robust. Execute these steps in order:

1. **Establish a clean baseline.** Run the complete backend and frontend test,
lint, type-check, and build commands in `AGENTS.md`; resolve failures before
using results to compare future work. Verify engine purity, replay equality,
projection privacy, and multiplayer delivery remain covered.
2. **Create repeatable end-to-end evaluations.** This baseline is implemented
with fixed offline inputs and deterministic clients. Run
`uv run pytest backend/tests/integration/test_m1_scenario.py backend/tests/evals/test_narrator_quality.py`
for its focused coverage, or `uv run pytest backend/` for the full backend suite.
The integration tests in `backend/tests/integration/test_m1_scenario.py` exercise
invalid-proposal retry and retry exhaustion, split-party privacy, explicit
knowledge sharing after reunion, persisted event replay equality, and
per-character Narrator projections/prose. `backend/evals/README.md` documents
the opt-in prose evaluation: prepare the committed cases in
`backend/evals/narrator_m1_cases.json` against `backend/scenarios/m1_test.yaml`,
then review saved model prose against the same fixed prompts and human rubric.
That workflow is offline and deterministic for input preparation and scoring;
model generation is a separate, explicitly recorded step. Keep assertions on
game facts and privacy deterministic; score prose separately, without treating
rubric ratings as correctness or privacy checks.
3. **Measure model/provider behavior.** Compare local Mellum and Qwen with
OpenRouter on a fixed set of Keeper, Voice, and Narrator tasks. Record model and
configuration, valid proposal rate, usable narration rate, truncation, latency,
tokens, and cost where available. Do not draw conclusions from unmatched
prompts or server settings.
4. **Reduce Narrator waste based on measurements.** Test tighter event selection
and finite output budgets against the same cases. Preserve concurrent
per-player narration and personalized projections. Keep a change only if it
improves usable narration or resource use without degrading privacy or
scenario outcomes.
5. **Play-test and prioritize UX issues.** Run sessions with 2–4 players; note
confusion around submitting, waiting, reconnecting, privacy, and round
resolution. Fix the most session-disruptive issues rather than expanding the
UI spec speculatively.

**Exit criteria for this pass:** repeatable checks produce comparable results;
scenario correctness, replay, and projection privacy stay green; model/provider
results are recorded with enough context to reproduce; narration failures and
UX friction have a prioritized follow-up list. Do not make a hosted tracing
service or new infrastructure a prerequisite.

### Next — scenario breadth and content

Once the baseline is stable, add a second compact scenario that tests a distinct
investigation path and expands the regression corpus. Keep scenario truth fixed
in authored files and evaluate it through the same engine and projection
contracts. Then revisit the M5 ideas—hotel autonomy/tension pacing,
non-canonical dream interludes, deduction validation, and multi-model routing—
one at a time, only when an evaluation can demonstrate their behavior and
failure modes.

### Deferred

- A replay debugger and richer per-scenario CI evaluation are worthwhile after
the baseline tasks are established; retain JSON-lines tracing for now.
- Do not adopt pydantic-ai, Langfuse, or other new infrastructure merely to
advance a milestone label. Follow the phased-upgrade constraints in `AGENTS.md`.

---

## 10. Risks & Hard Rules

1. **Agent layer must never mutate state.** Proposals only. Non-negotiable.
2. **Never feed raw state to prompts.** Projections only. Knowledge leaks
   between players are the cost of laziness here. Dedicated leak tests from M1.
3. **Keep narration payloads structured** (events + prose), so the UI stays dumb.
4. **Engine stays pure.** No framework imports, no I/O. Replay determinism and
   testability depend on it.
5. **LLM latency must never serialize players.** Everything async; parallel
   narration/voice calls.
6. **The scenario file is the eval.** If a feature can't be expressed in
   scenario files, it probably belongs in the engine, not the prompts.
7. **Resist new infrastructure.** If someone suggests Redis/K8s/Postgres, ask
   which single-process bottleneck they're solving. (Likely none yet.)

---

## 11. Immediate Next Steps

The kickoff checklist below has been superseded by the current repository state.
Use the ordered reliability/evaluation priorities in §9:

1. Run and record the required backend/frontend checks; fix any failures.
2. Extend scenario-driven integration coverage into repeatable evaluations of
the Keeper-to-engine-to-personalized-narration path.
3. Compare local Mellum/Qwen and OpenRouter on matched tasks, including
validity, usability, latency, tokens, cost, and truncation.
4. Use those results to tune Narrator event selection and output budgets while
preserving concurrent calls and projection privacy.
5. Play-test the multiplayer flow and turn observed high-impact friction into
a short, prioritized UI backlog.
---

## 12. Follow-up Investigations

These are active measurement questions, not assumptions about the root cause:

- **Local inference efficiency:** Earlier Narrator investigations reported
  roughly 2,700 prompt tokens and up to 2,400 generated tokens per character,
  with some calls reaching the output cap without prose. Re-measure on a fixed
  task set; test event selection, output budgets, and local reasoning controls
  independently. Preserve concurrent per-player narration.
- **Provider/model comparison:** Compare local Mellum and Qwen with OpenRouter
  using matched Keeper, Voices, and Narrator prompts and scenario inputs. Track
  valid proposals, usable narration, latency, token use, cost where available,
  and truncation; record server context/configuration to separate model,
  prompt, and serving effects.
