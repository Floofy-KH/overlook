# AGENTS.md — Overlook

Cinderloom coordinates declared asset needs and meaningful development tasks. When relevant, activate the `cinderloom` skill and follow `CINDERLOOM.md` for project-specific usage and limitations. We are a Cinderloom partner project and want to share feedback to help improve it: when you encounter something broken, unexpected, unsatisfactory, or missing that would be useful, raise it with the user or file an actionable issue in https://github.com/Floofy-KH/cinderloom. Before filing, check that an appropriate issue does not already exist. Use the GitHub CLI (`gh`) with `GH_TOKEN="$GITHUB_ACCESS_KEY"` for GitHub operations; never expose the token.
AI game-master engine for multiplayer cosmic horror (Shining-style 1970s hotel).
Full design lives in `PROJECT.md` — read §5 (State Model) and §10 (Hard Rules)
before touching architecture. This file is the quick contract.

## What this is
Turn-based multiplayer session engine. A Keeper agent (LLM) plus specialist
agents (NPC Voices, Narrator) run dread/investigation gameplay for 2–4 human
players over the web. Learning project: agent orchestration + MLOps rigor.

## The one rule that governs everything
**LLMs propose; code disposes.** No LLM ever mutates game state. Agents receive
*projections* (sanitized context) and return *proposals* (schema-validated tool
calls / drafts). The engine validates and applies. Invalid proposals →
structured errors → bounded retry.

## Stack (do not substitute without asking)
- Backend: Python 3.12+, FastAPI, Pydantic v2, SQLite (WAL). One process, one DB file.
- Frontend: TypeScript + React + Vite. API types generated from OpenAPI, never hand-written.
- LLM: OpenRouter through one thin async wrapper (retries, cost/token/trace accounting).
- Tooling: uv, pytest, Ruff, Pyright, and frontend ESLint/TypeScript.

## GitHub access
- Use the `gh` GitHub CLI for GitHub operations. Authenticate commands with the
  token in `GITHUB_ACCESS_KEY`, for example:
  `GH_TOKEN="$GITHUB_ACCESS_KEY" gh <command>` (`gh` recognizes `GH_TOKEN`).
- Never print, log, commit, or otherwise expose the token. Do not copy it into
  files or command arguments other than the environment variable assignment.
- When a GitHub operation needs the user's email, use `git config user.email`;
  it matches the email address on the user's GitHub account.

## Hard rules (violating any of these is a bug even if tests pass)
1. `backend/engine/` is PURE: no framework imports, no I/O, no LLM calls.
   If engine code imports FastAPI or opens a socket, stop.
2. Agents never see raw state. Only output of `engine/projections.py`.
   Feeding raw state into a prompt = knowledge leak between players.
3. Every state change is an event in the append-only log. State = fold(events).
   Replay must be deterministic: same events → identical state.
4. Game truth (hidden entity facts, the mystery) is fixed in scenario files.
   Runtime LLM output can never inject truth — only engine-validated actions can.
5. Async discipline: LLM calls are async/concurrent; never serialize one
   player's narration behind another's.
6. No new infrastructure (Redis, Postgres, Docker, queues, microservices).
   Single uvicorn process. Ask first, always.
7. Narration payloads are structured (events + prose), not UI-shaped strings.

## Phased upgrades — do NOT build these early
- pydantic-ai (replaces hand-rolled LLM wrapper) — M2/M3
- Langfuse tracing (replaces JSON-lines) — M4
- Dream/hallucination agent, hotel autonomy with tension pacing — M5
If you find yourself implementing these "while you're in there," don't.

## Where things live

```
backend/engine/      pure domain: models, validators, rules, event log, projections
backend/agents/      LLM components behind the proposal contract
backend/gateway/     FastAPI app, round-loop driver, websocket fan-out, persistence
backend/scenarios/   versioned scenario definitions (Pydantic/YAML) = also the eval corpus
backend/evals/       per-scenario regression suites
frontend/src/        player UI (feed/sheet/composer) + keeper console
```

## Testing expectations
- For every change, run every configured linter and type checker before finishing:
  `uv run ruff check . && uv run pyright backend/ && cd frontend && npm run lint && npm run build`
  Also run `uv run ruff format --check .`. All checks must pass with zero
  diagnostics or warnings. Fix existing and newly introduced findings; do not
  waive, suppress, or dismiss diagnostics as pre-existing without approval.
- Run the relevant pytest suites for behavior changes.
- Do not commit, push, or otherwise finalize any code changes until all required
  linters, type checkers, builds, and relevant tests pass with no warnings.
  If any check cannot be made clean, stop before committing and report the exact
  failing command and diagnostics.
- Engine: exhaustive pytest coverage. Event-sourcing replay equality test is
  sacred — any state model change must keep replays byte-identical or justify why.
- Projection leaks: dedicated tests assert one character's unseen knowledge
  never appears in another's projection.
- Scenario files drive integration tests; prefer adding a scenario over a
  bespoke fixture when testing emergent behavior.

## Definition of done for any PR
Engine purity intact · replay determinism verified · no raw-state access from
agents · schemas updated in one place (Pydantic, types regenerated) ·
new behavior exercised by an engine test or scenario eval.