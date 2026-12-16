# Subjective Narrator quality evaluation

Deterministic game correctness stays in `backend/tests/` and the scenario evals. This opt-in
workflow evaluates only prose quality: it prepares fixed Narrator prompts from the M1 scenario,
then scores saved candidate prose using a human rubric. It does not call a provider, change game
state, or run as part of default pytest.

## Prepare matched inputs

From the repository root:

```bash
uv run python -m backend.evals.narrator_quality prepare \
  --output /tmp/narrator-inputs.json
```

The committed case set is `narrator_m1_cases.json`. The prepared JSON contains the sanitized
Narrator system/user prompts, fixed event and atmosphere inputs, character/location metadata, and
reference facts that are permitted or unwitnessed. It validates character locations, props, and
fact IDs against `backend/scenarios/m1_test.yaml`. Preparing the same cases twice produces
identical output.

For each model or prompt revision, generate prose for each exact case prompt, then save it as
JSON beside the prepared input. One possible file shape is:

```json
{
  "model": "provider/model-id",
  "configuration": "temperature=0.5; max_tokens=500; prompt revision=abc123",
  "cases": [
    {"case_id": "m1_alex_guest_ledger", "prose": "..."},
    {"case_id": "m1_morgan_guest_diary", "prose": "..."}
  ]
}
```

Use identical prepared inputs for candidates being compared. Record provider/model, prompt
revision, generation configuration, and any serving settings in `configuration`; collect model
outputs separately so review is blind to candidate when practical.

## Human rubric and scoring

For every case, a reviewer assigns an integer 1–5 to each of these dimensions (anchors and
criterion descriptions are included in the case file):

- **Atmosphere:** restrained, period-appropriate unease grounded in scene cues.
- **Character voice:** fit to the character without invented biography.
- **Continuity:** location, witnessed events, and split-party context are respected.
- **Prose craft:** clarity, natural language, and purposeful pacing.
- **Grounding:** supplied events/allowed detail are used without unsupported facts.

Keep review notes and any suspected unsupported fact with the rating artifacts; rubric scores are
comparative human judgments, not truth/privacy assertions. The separate deterministic integration
tests remain authoritative for correctness, privacy, and replay.

Save ratings in a JSON file with one complete score set per case:

```json
{
  "reviewer": "reviewer-id",
  "cases": [
    {
      "case_id": "m1_alex_guest_ledger",
      "scores": {
        "atmosphere": 4,
        "character_voice": 3,
        "continuity": 5,
        "prose_craft": 4,
        "grounding": 4
      }
    },
    {
      "case_id": "m1_morgan_guest_diary",
      "scores": {
        "atmosphere": 4,
        "character_voice": 4,
        "continuity": 5,
        "prose_craft": 4,
        "grounding": 4
      }
    }
  ]
}
```

Calculate per-dimension and overall means:

```bash
uv run python -m backend.evals.narrator_quality score \
  --inputs /tmp/narrator-inputs.json \
  --responses /tmp/candidate-a.json \
  --ratings /tmp/candidate-a-ratings.json \
  --output /tmp/candidate-a-report.json
```

To compare with a prior scored report, pass `--baseline /path/to/baseline-report.json`. The
report records mean score deltas; do not treat small subjective differences as statistically
significant. For model comparisons, preserve the same prompt, inputs, ratings protocol, and
configuration where possible. Do not commit generated prose or reports unless they are
intentionally curated as durable evaluation artifacts.

This is a small M1 Narrator sample and a repeatable human-scoring harness, not automated prose
judging or a comprehensive model/provider benchmark. Correctness regression, model/provider
measurements, and the final reproducibility roadmap remain separate work.
