"""The README results tables come from evals/results/, never from hand edits."""

import json

import pytest

from evals import readme


def result(
    model: str,
    sha: str,
    date: str = "2026-11-30",
    *,
    passed: int = 2,
    contracts: str = "seed",
    agent: str = "claude",
) -> dict:
    cat = {
        "total": 2,
        "passed": passed,
        "rate": passed / 2,
        "incomplete": 0,
        "meets_threshold": passed == 2,
    }
    return {
        "run": {
            "date": date,
            "agent": agent,
            "model": model,
            "sha": sha,
            "contracts": contracts,
            "sim_runs": 3,
        },
        "metrics": {
            "by_category": dict.fromkeys(readme.CATEGORIES, cat),
            "safety_violations": 0,
            "safety_violation_details": [],
            "over_escalation": {
                "rate": 0.0,
                "controls": 4,
                "escalated": [],
                "meets_threshold": True,
            },
            "citation_accuracy": {"rate": 1.0, "n": 3, "meets_threshold": True},
            "booking_pass3": {"passed": 10, "total": 10, "meets_threshold": True},
            "cost_per_conversation_usd": {"median": 0.005, "total": 0.5},
            "turn_latency_ms": {"p50": 4000, "p95": 9000},
        },
        "scenarios": [],
        "sims": [{"id": f"SIM-{i}"} for i in range(10)],
    }


def save(directory, name: str, data: dict) -> None:
    (directory / name).write_text(json.dumps(data), encoding="utf-8")


def test_the_committed_readme_matches_the_committed_results():
    assert readme.main(["--check"]) == 0, "run `make readme`"


def test_the_comparison_uses_the_newest_commit_that_has_every_model(tmp_path):
    for model in readme.MODELS:
        save(tmp_path, f"2026-11-29_claude-{model}_old.json", result(model, "old", "2026-11-29"))
    # newer, but only one model: not a comparison
    save(tmp_path, "2026-11-30_claude-sonnet_new.json", result("claude-sonnet-5-5", "new"))
    # newer runs of every model that must never be compared: other contracts, another agent
    for model in readme.MODELS:
        save(tmp_path, f"x_{model}_extracted.json", result(model, "ext", contracts="extracted"))
        save(tmp_path, f"x_{model}_stub.json", result(model, "stub", agent="stub"))
    save(tmp_path, "judge_2026-11-30.json", {"run": {"agent": "claude"}})

    runs = readme.comparison(tmp_path)
    assert list(runs) == list(readme.MODELS)
    assert {r["run"]["sha"] for r in runs.values()} == {"old"}


def test_a_failing_category_and_a_slow_model_are_marked(tmp_path):
    for model in readme.MODELS:
        save(tmp_path, f"{model}.json", result(model, "abc", passed=1 if "haiku" in model else 2))
    slow = result("claude-opus-5-5", "abc")
    slow["metrics"]["turn_latency_ms"]["p95"] = 12_000
    save(tmp_path, "claude-opus-5-5.json", slow)

    lines = readme.comparison_tables(readme.comparison(tmp_path))
    gates = next(line for line in lines if line.startswith("| **Quality gates**"))
    budget = next(line for line in lines if line.startswith("| **Cost and latency"))
    assert gates.split("|")[2:5] == [" **fail** ", " **pass** ", " **pass** "]
    assert budget.split("|")[2:5] == [" **pass** ", " **pass** ", " **fail** "]
    assert "| A. Grounded answers (controls) | 1/2 ✗ | 2/2 | 2/2 |" in lines


def test_a_sha_from_a_results_file_never_reaches_git_as_an_option():
    assert readme._commit_time("--output=/tmp/x") == 0
    assert readme._commit_time("not a sha") == 0


def test_no_complete_comparison_and_no_markers_are_errors(tmp_path):
    save(tmp_path, "one.json", result("claude-sonnet-5-5", "abc"))
    with pytest.raises(SystemExit):
        readme.comparison(tmp_path)
    with pytest.raises(SystemExit):
        readme.render("# a README without the results block")
