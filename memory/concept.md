# Game concept

**Working title:** NIGHTSHIFT AT THE GRANDVIEW. Both the game title and
Grandview hotel name are user-confirmed as provisional, not final.

## Premise and audience

A cooperative, turn-based cosmic-horror investigation for 2–4 simultaneous
players, each controlling a character through a web client. A winter
caretaking party arrives at a remote lakefront hotel in the late-1970s Colorado
Rockies; a storm closes in. The tonal reference is *The Shining*: isolated,
slow-building dread and the unsettling familiarity of a place with a memory.

The hotel is a stateful antagonist; the lake is a more ancient and silent
counterforce. The mystery and hidden truths are fixed when scenarios are
written, not improvised into canon by an LLM.

## Core play

Players submit private intents simultaneously each round. The Keeper proposes
an ordered resolution; deterministic game code validates and applies actions.
Characters can split up and receive distinct perceptions. Knowledge asymmetry
is intentional: characters learn separately and share only through explicit
actions such as talking, shouting, phone/intercom when available, or leaving
physical journals. Revelation brings declared costs (such as sanity or trust).
The main dangers are absorbing too much truth and losing trust within the
party, not survival-resource bookkeeping.

The central promise is investigation where **knowing more costs you**. Reveal
truth gradually across four tiers (surface, unease, partial comprehension,
real shape), while maintaining ambiguity and player-to-player uncertainty.

## Tone / content cues

- Slow-burn dread and intimate party conflict; a broad horror range is
  acceptable when it serves the story (user-confirmed), while retaining the
  slow-burn tone. No further content boundaries have been specified.
- Period texture: rotary phones, switchboard logs, guest ledgers, Polaroids.
- The storm and isolation are a ratchet; avoid turning the experience into
  real-time action or a resource-management sim.
- Scenario outlines, exact canon, endings, and final title remain authoring
  decisions; do not fill gaps with invented facts.
- UI direction is minimal: favor typography, restrained color, prose, and
  small prop illustrations over decorative chrome (user-confirmed; see
  `art-direction.md`).

## Product/technical shape

A browser player UI plus a privileged Keeper console, driven by a single
turn-based session engine. The learning goals include agent orchestration and
LLM tracing/evaluation. Non-goals include real-time gameplay, LLM-decided plot,
and additional infrastructure such as Redis, Postgres, queues, or
microservices. See `PROJECT.md` and `AGENTS.md` for authoritative contracts.
