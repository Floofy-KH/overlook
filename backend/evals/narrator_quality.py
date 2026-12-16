"""Prepare reproducible Narrator prompts and score saved prose responses offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.agents.projections.narrator_prompt import (
    build_narrator_system_prompt,
    build_narrator_user_prompt,
)
from backend.engine.models import (
    CharacterId,
    EventId,
    LoreFactId,
    PropId,
    SessionId,
    TraceId,
)
from backend.engine.models.events import ExamineEvent
from backend.engine.models.projections import (
    ProjectionContext,
    ProjectionType,
    build_narrator_projection,
)
from backend.scenarios.loader import initialize_state, load_scenario

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES = REPOSITORY_ROOT / "backend/evals/narrator_m1_cases.json"
DIMENSIONS = (
    "atmosphere",
    "character_voice",
    "continuity",
    "prose_craft",
    "grounding",
)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read JSON from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _case_map(document: dict[str, Any], source: str) -> dict[str, dict[str, Any]]:
    cases = document.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{source} must contain a non-empty cases list")
    result: dict[str, dict[str, Any]] = {}
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("case_id"), str):
            raise ValueError(f"Every case in {source} needs a string case_id")
        case_id = case["case_id"]
        if case_id in result:
            raise ValueError(f"Duplicate case_id {case_id!r} in {source}")
        result[case_id] = case
    return result


def prepare_inputs(cases_path: Path, output_path: Path) -> int:
    """Build fixed scenario-backed prompts and reviewer references without an LLM call."""
    cases_document = _read_json(cases_path)
    scenario_file = cases_document.get("scenario_file")
    if not isinstance(scenario_file, str):
        raise ValueError("Case file must name its scenario_file")
    scenario_path = Path(scenario_file)
    if not scenario_path.is_absolute():
        scenario_path = REPOSITORY_ROOT / scenario_path
    scenario = load_scenario(scenario_path)
    if scenario.scenario_id != cases_document.get("scenario_id"):
        raise ValueError("Case file scenario_id does not match the scenario file")
    state = initialize_state(scenario, SessionId("narrator-quality-eval"))
    facts = {str(fact.lore_fact_id): fact for fact in scenario.lore_facts}
    case_map = _case_map(cases_document, str(cases_path))
    prepared_cases = []

    for case_id, case in case_map.items():
        character_info = case.get("character")
        event_data = case.get("witnessed_events")
        location = case.get("location")
        reference = case.get("reference")
        if not isinstance(character_info, dict):
            raise ValueError(f"Case {case_id} needs a character object")
        if not isinstance(location, dict):
            raise ValueError(f"Case {case_id} needs a location object")
        if not isinstance(reference, dict):
            raise ValueError(f"Case {case_id} needs a reference object")
        if not isinstance(event_data, list) or len(event_data) != 1:
            raise ValueError(f"Case {case_id} must contain exactly one witnessed event")
        event_spec = event_data[0]
        if not isinstance(event_spec, dict) or event_spec.get("type") != "examine":
            raise ValueError(f"Case {case_id} must use an examine witnessed event")

        character_id = CharacterId(str(character_info.get("character_id", "")))
        character = state.characters.get(character_id)
        if character is None:
            raise ValueError(f"Case {case_id} character is missing from the scenario")
        if character.name != character_info.get(
            "name"
        ) or character.archetype != character_info.get("archetype"):
            raise ValueError(f"Case {case_id} character does not match the scenario")
        if str(character.location.zone_id) != location.get("zone_id") or str(
            character.location.room_id
        ) != location.get("room_id"):
            raise ValueError(f"Case {case_id} location does not match the scenario start")

        target_id = str(event_spec.get("target_id", ""))
        prop = state.props.get(PropId(target_id))
        if prop is None or prop.room_id != character.location.room_id:
            raise ValueError(f"Case {case_id} examine target is not in the character's room")
        revealed_fact_ids = event_spec.get("revealed_fact_ids")
        if not isinstance(revealed_fact_ids, list) or not all(
            isinstance(fact_id, str) and fact_id in facts for fact_id in revealed_fact_ids
        ):
            raise ValueError(f"Case {case_id} references an unknown revealed fact")
        prop_fact_ids = {str(fact_id) for fact_id in prop.lore_fact_ids}
        if not set(revealed_fact_ids).issubset(prop_fact_ids):
            raise ValueError(
                f"Case {case_id} event reveals facts not attached to its examine target"
            )

        event = ExamineEvent(
            event_id=EventId(f"quality-{case_id}"),
            trace_id=TraceId("narrator-quality-eval"),
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
            session_id=state.session_id,
            round_number=1,
            actor_id=character_id,
            witness_ids=[character_id],
            target_id=PropId(target_id),
            revelations=[LoreFactId(fact_id) for fact_id in revealed_fact_ids],
        )
        projection = build_narrator_projection(
            state,
            character_id,
            [event],
            ProjectionContext(
                projection_type=ProjectionType.NARRATOR,
                recipient_id="narrator",
                session_id=state.session_id,
                round_number=1,
            ),
        )
        atmosphere_cues = case.get("atmosphere_cues", [])
        period_details = case.get("period_details", [])
        if not all(
            isinstance(values, list) and all(isinstance(value, str) for value in values)
            for values in (atmosphere_cues, period_details)
        ):
            raise ValueError(
                f"Case {case_id} atmosphere_cues and period_details must be string lists"
            )
        projection = projection.model_copy(
            update={"atmosphere": atmosphere_cues, "period_details": period_details}
        )

        permitted_ids = reference.get("permitted_fact_ids", [])
        unwitnessed_ids = reference.get("unwitnessed_fact_ids", [])
        for fact_ids, label in ((permitted_ids, "permitted"), (unwitnessed_ids, "unwitnessed")):
            if not isinstance(fact_ids, list) or not all(
                isinstance(fact_id, str) and fact_id in facts for fact_id in fact_ids
            ):
                raise ValueError(f"Case {case_id} has an unknown {label} reference fact")
        if not set(revealed_fact_ids).issubset(permitted_ids):
            raise ValueError(f"Case {case_id} revealed facts must be listed as permitted")
        if set(permitted_ids).intersection(unwitnessed_ids):
            raise ValueError(f"Case {case_id} cannot mark a fact both permitted and unwitnessed")

        prepared_cases.append(
            {
                "case_id": case_id,
                "character": character_info,
                "location": location,
                "structured_input": {
                    "witnessed_events": event_data,
                    "atmosphere_cues": case.get("atmosphere_cues", []),
                    "period_details": case.get("period_details", []),
                },
                "prompt": {
                    "system": build_narrator_system_prompt(projection),
                    "user": build_narrator_user_prompt(projection),
                },
                "reference": {
                    "permitted_facts": [
                        {"fact_id": fact_id, "content": facts[fact_id].content}
                        for fact_id in permitted_ids
                    ],
                    "unwitnessed_facts": [
                        {"fact_id": fact_id, "content": facts[fact_id].content}
                        for fact_id in unwitnessed_ids
                    ],
                    "continuity_note": reference.get("continuity_note", ""),
                },
            }
        )

    output = {
        "schema_version": 1,
        "scenario_id": scenario.scenario_id,
        "case_file": cases_path.name,
        "rating_scale": cases_document.get("rating_scale", {}),
        "dimensions": cases_document.get("dimensions", {}),
        "cases": prepared_cases,
    }
    _write_json(output_path, output)
    return len(prepared_cases)


def score_run(
    inputs: dict[str, Any],
    responses: dict[str, Any],
    ratings: dict[str, Any],
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate human ratings and calculate aggregate and optional baseline deltas."""
    input_cases = _case_map(inputs, "prepared inputs")
    response_cases = _case_map(responses, "responses")
    rating_cases = _case_map(ratings, "ratings")
    expected_ids = set(input_cases)
    if set(response_cases) != expected_ids:
        raise ValueError("Responses must contain exactly the prepared input case_ids")
    if set(rating_cases) != expected_ids:
        raise ValueError("Ratings must contain exactly the prepared input case_ids")
    model = responses.get("model")
    configuration = responses.get("configuration")
    reviewer = ratings.get("reviewer")
    if not all(
        isinstance(value, str) and value.strip() for value in (model, configuration, reviewer)
    ):
        raise ValueError("Responses need model and configuration; ratings need reviewer")

    scored_cases = []
    dimension_totals = dict.fromkeys(DIMENSIONS, 0)
    for case_id in input_cases:
        prose = response_cases[case_id].get("prose")
        scores = rating_cases[case_id].get("scores")
        if not isinstance(prose, str) or not prose.strip():
            raise ValueError(f"Response {case_id} needs non-empty prose")
        if not isinstance(scores, dict) or set(scores) != set(DIMENSIONS):
            raise ValueError(f"Ratings for {case_id} must score exactly: {', '.join(DIMENSIONS)}")
        for dimension in DIMENSIONS:
            value = scores[dimension]
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
                raise ValueError(f"Rating {case_id}.{dimension} must be an integer from 1 to 5")
            dimension_totals[dimension] += value
        scored_cases.append(
            {
                "case_id": case_id,
                "scores": scores,
                "mean": round(sum(scores.values()) / len(DIMENSIONS), 2),
            }
        )

    case_count = len(scored_cases)
    dimension_means = {
        dimension: round(total / case_count, 2) for dimension, total in dimension_totals.items()
    }
    input_fingerprint = hashlib.sha256(
        json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    report: dict[str, Any] = {
        "schema_version": 1,
        "scenario_id": inputs.get("scenario_id"),
        "input_fingerprint": input_fingerprint,
        "model": model,
        "configuration": configuration,
        "reviewer": reviewer,
        "scored_case_count": case_count,
        "dimension_means": dimension_means,
        "overall_mean": round(sum(dimension_means.values()) / len(DIMENSIONS), 2),
        "cases": scored_cases,
    }
    if baseline is not None:
        if baseline.get("scenario_id") != inputs.get("scenario_id"):
            raise ValueError("Baseline report must use the same scenario as prepared inputs")
        if baseline.get("input_fingerprint") != input_fingerprint:
            raise ValueError("Baseline report must use the exact same prepared inputs")
        baseline_cases = _case_map(baseline, "baseline report")
        if set(baseline_cases) != expected_ids:
            raise ValueError("Baseline report must contain exactly the prepared input case_ids")
        base_means = baseline.get("dimension_means")
        base_overall = baseline.get("overall_mean")
        if (
            not isinstance(base_means, dict)
            or isinstance(base_overall, bool)
            or not isinstance(base_overall, (int, float))
            or not 1 <= base_overall <= 5
        ):
            raise ValueError("Baseline report does not contain valid aggregate scores")
        if set(base_means) != set(DIMENSIONS) or any(
            isinstance(base_means[dimension], bool)
            or not isinstance(base_means[dimension], (int, float))
            or not 1 <= base_means[dimension] <= 5
            for dimension in DIMENSIONS
        ):
            raise ValueError("Baseline dimensions do not contain valid rubric scores")
        report["baseline_comparison"] = {
            "baseline_model": baseline.get("model"),
            "baseline_overall_mean": base_overall,
            "overall_delta": round(report["overall_mean"] - base_overall, 2),
            "dimension_deltas": {
                dimension: round(dimension_means[dimension] - base_means[dimension], 2)
                for dimension in DIMENSIONS
            },
        }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="build fixed scenario-backed Narrator prompts")
    prepare.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    prepare.add_argument("--output", type=Path, required=True)
    score = commands.add_parser("score", help="score saved Narrator outputs with human ratings")
    score.add_argument("--inputs", type=Path, required=True)
    score.add_argument("--responses", type=Path, required=True)
    score.add_argument("--ratings", type=Path, required=True)
    score.add_argument("--baseline", type=Path)
    score.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "prepare":
            count = prepare_inputs(args.cases, args.output)
            sys.stdout.write(f"Prepared {count} Narrator cases in {args.output}\n")
        else:
            baseline = _read_json(args.baseline) if args.baseline else None
            report = score_run(
                _read_json(args.inputs),
                _read_json(args.responses),
                _read_json(args.ratings),
                baseline,
            )
            _write_json(args.output, report)
            sys.stdout.write(
                f"Scored {report['scored_case_count']} Narrator cases in {args.output}\n"
            )
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
