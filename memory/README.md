# Game memory

Concise, versioned project notes for humans and agents coordinating declared
asset needs and meaningful development tasks. These notes supplement, but do
not override, `PROJECT.md`, `AGENTS.md`, and `CINDERLOOM.md`.

## Project at a glance

**NIGHTSHIFT AT THE GRANDVIEW** is a turn-based, 2–4-player cosmic-horror
investigation game set in an isolated late-1970s Colorado lakefront hotel. The
hotel is an antagonist with agency; the lake is an older, quieter presence.
The atmosphere should build slowly through uncertainty, fragmented evidence,
and interpersonal tension—not action-horror spectacle.

## Source of truth and constraints

- `PROJECT.md` is the full game and architecture design; `AGENTS.md` is the
  implementation contract; `CINDERLOOM.md` describes Cinderloom's capabilities
  and safe usage. Consult them when details matter.
- Hidden game truth is authored in scenario files; runtime model output cannot
  create canon. Players receive personalized information, and knowledge moves
  between characters only through explicit in-game communication.
- Assets are declared needs, not automatically discovered requirements.
  Cinderloom coordinates them but does not edit source, inspect the repository
  for missing assets, or generate assets through MCP.
- Do not infer an asset's final dimensions, palette, licensing, format, or
  visual treatment where the project has not specified it; ask before locking
  down consequential art decisions.

## Notes

- [Game concept](concept.md)
- [Art direction](art-direction.md)
- [Asset ID conventions](asset-ids.md)

Update the relevant note when the user confirms durable design decisions.
Keep unresolved choices clearly marked as undecided rather than treating
assumptions as canon.
