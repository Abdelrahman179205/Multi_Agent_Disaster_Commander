import csv
import json

import pytest

from evaluation.benchmark import (
    SCENARIOS, DISRUPTIONS, evaluate_initial, evaluate_disruption,
    nearest_baseline, latency_stats, run,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
async def test_initial_evaluation(scenario):
    row = await evaluate_initial(scenario)
    assert not row["patient_delivered"]
    assert row["unresolved_commitments"] == 0
    assert row["coordination_ms"] >= 0
    assert (row["commander_status"] == "confirmed") == (row["feasible_pair_count"] > 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", DISRUPTIONS)
async def test_disruption_evaluation(kind):
    row = await evaluate_disruption(kind)
    assert row["status"] == row["expected_status"]
    assert row["replanning_ms"] >= 0
    assert row["update_wall_ms"] >= 0


def test_baseline_does_not_apply_constraints():
    for scenario in SCENARIOS:
        vehicle, hospital, _ = nearest_baseline(scenario)
        assert (vehicle, hospital) == ("AMB-01", "HOSP-01")


def test_latency_statistics():
    stats = latency_stats([1, 2, 3, 4, 5])
    assert stats["mean_ms"] == 3
    assert stats["median_ms"] == 3
    assert stats["p95_ms"] == 5
    assert latency_stats([]) is None


@pytest.mark.asyncio
async def test_benchmark_exports(tmp_path):
    summary = await run(1, tmp_path)
    assert summary["initial_trials"] == 7
    assert summary["baseline_feasible_selections"] == 1
    assert summary["commander_confirmed"] == 4
    assert summary["commander_blocked"] == 3
    assert summary["paired_mean_baseline_eta_minutes"] == 26
    assert summary["paired_mean_commander_eta_minutes"] == 16
    assert summary["disruption_trials"] == 5
    assert summary["correct_disruption_outcomes"] == 5
    assert summary["successful_replans"] == 3
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == json.loads(json.dumps(summary))
    for file, expected in [("initial_trials.csv", 7), ("disruption_trials.csv", 5)]:
        with (tmp_path / file).open(newline="", encoding="utf-8") as stream:
            assert len(list(csv.DictReader(stream))) == expected
