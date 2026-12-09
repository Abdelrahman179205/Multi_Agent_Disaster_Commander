"""The demo behind the dashboard, driven the way the dashboard drives it."""
import random

import pytest

from api.demo import DemoScenario
from commander.core import Commander

HAPPY = ["report_incident", "request_plan", "start_extraction", "report_progress",
         "complete_extraction", "transport", "hand_over"]


async def play(*actions):
    demo = DemoScenario(Commander())
    for action in actions:
        await demo.run(action)
    return demo


@pytest.mark.asyncio
async def test_full_scenario_ends_with_hospital_handover():
    demo = await play(*HAPPY)
    assert demo._patient().delivered
    assert not demo.rescue.rejected_updates


@pytest.mark.asyncio
async def test_second_patient_can_be_served_after_first_handover():
    demo = await play(*HAPPY)
    incident = demo.commander.state.get_incident("CASE-001")
    assert len(incident.patients) == 2
    demo.patient_id = "PAT-002"
    for action in HAPPY[1:]:
        await demo.run(action)
    assert demo._patient().delivered


@pytest.mark.asyncio
@pytest.mark.parametrize("disruption", ["hospital_full", "close_road"])
async def test_disruption_before_extraction_replans_and_still_delivers(disruption):
    demo = await play(*HAPPY[:2], disruption, *HAPPY[2:])
    assert demo._patient().delivered
    assert any(e["event_type"] == "replanning_completed"
               for e in demo.commander.trace.snapshot())


@pytest.mark.asyncio
async def test_gas_leak_during_extraction_withdraw_recover_and_deliver():
    demo = await play(*HAPPY[:3], "gas_leak", "fail_extraction", "make_safe")
    for action in ("replan", "restore_team", "replan"):
        if action in demo.available_actions():
            await demo.run(action)
    for action in HAPPY[2:]:
        await demo.run(action)
    assert demo._patient().delivered


@pytest.mark.asyncio
async def test_reset_returns_to_the_start():
    demo = await play(*HAPPY[:2])
    demo.reset()
    assert demo.available_actions() == ["report_incident"]
    assert not demo.commander.state.list_incidents()


@pytest.mark.asyncio
async def test_no_offered_action_ever_crashes():
    for seed in range(300):
        rng, demo, path = random.Random(seed), DemoScenario(Commander()), []
        for _ in range(25):
            actions = demo.available_actions()
            if not actions:
                break
            path.append(rng.choice(actions))
            try:
                await demo.run(path[-1])
            except Exception as exc:
                raise AssertionError(f"seed {seed}: {path}") from exc


def replanning_reasons(demo):
    return [e["description"] + " " + str(e.get("details")) for e in demo.commander.trace.snapshot()
            if e["event_type"] in ("replanning_started", "replanning_failed")]


@pytest.mark.asyncio
async def test_delivered_plan_is_completed_and_never_replanned():
    """Regression: a handed-over patient's plan used to stay 'confirmed', so every
    later update re-checked it and logged a false 'patient_already_delivered' replan."""
    from common.enums import TaskStatus
    demo = await play(*HAPPY)
    plan = demo._assigned_plan()
    assert plan.status == TaskStatus.COMPLETED
    assert all(c.status == "released" for c in demo.commander.state.list_commitments(plan.plan_id))
    # Updates after the handover: next patient's plan, then a disruption.
    demo.patient_id = "PAT-002"
    await demo.run("request_plan")
    await demo.run("gas_leak")
    assert not any("already_delivered" in reason for reason in replanning_reasons(demo))


@pytest.mark.asyncio
async def test_extraction_state_comes_only_from_rescue_agent_updates():
    demo = await play(*HAPPY[:5])
    assert demo._patient().extracted and demo._patient().ready_for_transport
    events = [e for e in demo.commander.trace.snapshot()
              if e["event_type"] == "rescue_status_updated"]
    assert [e["details"]["phase"] for e in events] == [
        "accepted", "in_progress", "in_progress", "completed"]
    assert not demo.rescue.rejected_updates
