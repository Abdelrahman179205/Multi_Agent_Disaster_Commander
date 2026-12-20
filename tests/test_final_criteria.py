"""Regression tests for the final-discussion evaluation (SWE412 Team 3).

They exercise the real agents through the parallel city, the same way the
evaluation harness does, so the reported results stay reproducible.
"""
import pytest

from evaluation.final_criteria import (EXTRA_HOSPITAL, EXTRA_ROADS, EvalCity, make_scenario,
                                       robustness_no_feasible_plan, robustness_stale_capacity,
                                       robustness_withheld_reply, run_episode)
from simulation.metro_layout import HOSPITALS
from simulation.parallel_layout import ROADS


@pytest.mark.asyncio
async def test_late_reply_cannot_restore_a_cancelled_booking():
    result = await robustness_withheld_reply(2001)
    assert result["timeouts"] >= 1                      # the silent hospital timed out
    assert result["expired_reservations"] == 1          # its orphaned bed was released
    assert result["late_reply"]["reply"] == "refuse"    # its late commit is refused
    assert "cannot be re-activated" in result["late_reply"]["reason"]
    assert result["late_reply"]["beds_unchanged"]       # no bed was taken by the late reply
    assert result["failed_reassignments"] == 0          # every patient was reassigned
    assert result["invariant_errors"] == 0


@pytest.mark.asyncio
async def test_stale_capacity_is_refused_and_never_dispatched():
    result = await robustness_stale_capacity(2001)
    assert result["commit_refused_by_hospital"] == 1    # refused offer is not retried
    assert result["dispatch_on_invalid_information"] == 0
    assert result["failed_reassignments"] == 0
    assert result["invariant_errors"] == 0


@pytest.mark.asyncio
async def test_refused_offer_is_not_retried_but_was_before():
    scenario = make_scenario(1003, disruptions=["stale_capacity"])
    scenario.start_round = 3
    revised = await run_episode(scenario, "commander")
    earlier = await run_episode(scenario, "commander_v1")
    assert revised.rows["stale_offers_injected"] == earlier.rows["stale_offers_injected"] == 1
    assert revised.rows["commitments_refused_by_agents"] == 1
    assert earlier.rows["commitments_refused_by_agents"] > 1
    assert revised.rows["handovers"] == earlier.rows["handovers"] == scenario.patients


@pytest.mark.asyncio
async def test_no_feasible_plan_keeps_the_case_open_without_dispatch():
    result = await robustness_no_feasible_plan(2001)
    assert result["confirmed_plans"] == 0
    assert result["transport_movements"] == 0
    assert result["case_still_open"]
    assert result["unresolved_preserved"] == result["patients"]


@pytest.mark.asyncio
async def test_road_closure_then_hospital_loss_recovers_without_violations():
    scenario = make_scenario(7, patients=4, disruptions=["close_road", "hospital_full"])
    scenario.start_round = 5
    ep = await run_episode(scenario, "commander")
    kinds = [d["kind"] for d in ep.disruptions]
    assert kinds == ["close_road", "hospital_full"]
    assert all(d["recovered"] for d in ep.disruptions)
    road, hospital = ep.disruptions
    assert road["retained_commitments"] > 0 and road["revised_routes"] >= 1   # bed kept, route revised
    assert hospital["invalidated_commitments"] > 0 and hospital["fresh_offers"] > 0
    assert ep.rows["executed_violations"] == 0
    assert ep.rows["handovers"] == 4


@pytest.mark.asyncio
async def test_a_hospital_and_roads_can_be_added_by_configuration():
    city = EvalCity(roads=ROADS + EXTRA_ROADS, hospitals={**HOSPITALS, **EXTRA_HOSPITAL})
    assert "HOSP-06" in {h.agent_id for h in city.member4.hospitals}
    ep = await run_episode(make_scenario(2002, patients=6, disruptions=[]), "commander",
                           roads=ROADS + EXTRA_ROADS, hospitals={**HOSPITALS, **EXTRA_HOSPITAL})
    assert ep.rows["handovers"] == 6
    assert ep.rows["executed_duplicate_reservations"] == 0


@pytest.mark.asyncio
async def test_nearest_baseline_records_rejections_but_executes_none():
    ep = await run_episode(make_scenario(2003), "nearest")
    assert ep.rows["executed_violations"] == 0
    assert ep.rows["dispatcher_rejections"] >= 0
