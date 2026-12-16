"""Offline, human-scored Narrator quality evaluation workflow tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.evals.narrator_quality import DIMENSIONS, prepare_inputs, score_run

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CASES = REPOSITORY_ROOT / "backend/evals/narrator_m1_cases.json"


def _prepared_inputs(tmp_path: Path) -> dict[str, Any]:
    output_path = tmp_path / "prepared.json"
    assert prepare_inputs(CASES, output_path) == 2
    return json.loads(output_path.read_text(encoding="utf-8"))


def _score_documents(inputs: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    responses = {
        "model": "offline-example-model",
        "configuration": "temperature=0.5; max_tokens=500; prompt revision=working-tree",
        "cases": [
            {"case_id": case["case_id"], "prose": f"A saved sample for {case['case_id']}."}
            for case in inputs["cases"]
        ],
    }
    ratings = {
        "reviewer": "test-reviewer",
        "cases": [
            {
                "case_id": case["case_id"],
                "scores": dict.fromkeys(DIMENSIONS, 4),
            }
            for case in inputs["cases"]
        ],
    }
    return responses, ratings


def test_prepare_narrator_inputs_from_m1_scenario(tmp_path: Path) -> None:
    output_path = tmp_path / "prepared.json"

    assert prepare_inputs(CASES, output_path) == 2
    prepared = json.loads(output_path.read_text(encoding="utf-8"))

    assert prepared["scenario_id"] == "m1_test"
    assert prepared["case_file"] == CASES.name
    assert {case["case_id"] for case in prepared["cases"]} == {
        "m1_alex_guest_ledger",
        "m1_morgan_guest_diary",
    }
    alex_case = next(case for case in prepared["cases"] if case["case_id"].endswith("guest_ledger"))
    morgan_case = next(
        case for case in prepared["cases"] if case["case_id"].endswith("guest_diary")
    )
    assert "fact_repeating_names" in alex_case["prompt"]["user"]
    assert "fact_previous_caretaker_madness" not in alex_case["prompt"]["user"]
    assert "fact_previous_caretaker_madness" in morgan_case["prompt"]["user"]
    assert "fact_repeating_names" not in morgan_case["prompt"]["user"]
    alex_unwitnessed_fact = alex_case["reference"]["unwitnessed_facts"][0]["fact_id"]
    assert "fact_previous_caretaker_madness" == alex_unwitnessed_fact


def test_prepared_prompts_are_repeatable(tmp_path: Path) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"

    prepare_inputs(CASES, first)
    prepare_inputs(CASES, second)

    assert first.read_bytes() == second.read_bytes()


def test_score_run_reports_rubric_means_and_baseline_deltas(tmp_path: Path) -> None:
    inputs = _prepared_inputs(tmp_path)
    responses, ratings = _score_documents(inputs)
    baseline_ratings = {
        "reviewer": "blind-reviewer",
        "cases": [
            {"case_id": case["case_id"], "scores": dict.fromkeys(DIMENSIONS, 3)}
            for case in inputs["cases"]
        ],
    }
    baseline = score_run(inputs, {**responses, "model": "previous-model"}, baseline_ratings)

    report = score_run(inputs, responses, ratings, baseline)

    assert report["scored_case_count"] == 2
    assert report["dimension_means"] == dict.fromkeys(DIMENSIONS, 4.0)
    assert report["overall_mean"] == 4.0
    assert report["baseline_comparison"]["overall_delta"] == 1.0
    assert report["baseline_comparison"]["dimension_deltas"] == dict.fromkeys(DIMENSIONS, 1.0)


def test_score_run_rejects_missing_or_out_of_range_ratings(tmp_path: Path) -> None:
    inputs = _prepared_inputs(tmp_path)
    responses, ratings = _score_documents(inputs)
    ratings["cases"][0]["scores"]["grounding"] = 6

    with pytest.raises(ValueError, match="integer from 1 to 5"):
        score_run(inputs, responses, ratings)


def test_score_run_requires_exact_prepared_case_ids(tmp_path: Path) -> None:
    inputs = _prepared_inputs(tmp_path)
    responses, ratings = _score_documents(inputs)
    responses["cases"].pop()

    with pytest.raises(ValueError, match="exactly the prepared input case_ids"):
        score_run(inputs, responses, ratings)


def test_score_run_requires_exact_baseline_inputs(tmp_path: Path) -> None:
    inputs = _prepared_inputs(tmp_path)
    responses, ratings = _score_documents(inputs)
    baseline_ratings = {
        "reviewer": "baseline-reviewer",
        "cases": [
            {"case_id": case["case_id"], "scores": dict.fromkeys(DIMENSIONS, 3)}
            for case in inputs["cases"]
        ],
    }
    baseline_report = score_run(inputs, responses, baseline_ratings)
    changed_inputs = {**inputs, "cases": list(reversed(inputs["cases"]))}

    with pytest.raises(ValueError, match="exact same prepared inputs"):
        score_run(changed_inputs, responses, ratings, baseline_report)


def test_score_run_rejects_unmatched_or_invalid_baseline(tmp_path: Path) -> None:
    inputs = _prepared_inputs(tmp_path)
    responses, ratings = _score_documents(inputs)
    baseline_ratings = {
        "reviewer": "baseline-reviewer",
        "cases": [
            {"case_id": case["case_id"], "scores": dict.fromkeys(DIMENSIONS, 4)}
            for case in inputs["cases"]
        ],
    }
    baseline = score_run(inputs, responses, baseline_ratings)
    baseline["cases"] = [{"case_id": "unmatched-case"}]

    with pytest.raises(ValueError, match="exactly the prepared input case_ids"):
        score_run(inputs, responses, ratings, baseline)

    baseline["cases"] = [{"case_id": case["case_id"]} for case in inputs["cases"]]
    baseline["overall_mean"] = 5.5
    with pytest.raises(ValueError, match="valid aggregate scores"):
        score_run(inputs, responses, ratings, baseline)
