"""Planning, simulated minutes, mid-run events and partial renegotiation."""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.autonomous import ExerciseAPI
from commander.llm_dispatch import GuardedPlanner, ModelUnavailable, OllamaDispatcher, RulePlanner, guard_plan, pick_model
from evaluation.nearest_dispatch import NearestDispatch
from simulation.autonomous_dispatch import EARLIER, REVISED, AutonomousDispatch
from simulation.generated_district import generate
from simulation.scenario import EVENT_SETS, schedule, with_hospital, with_patients

FACTS = dict(
    trigger="test", crews=[dict(unit="ENGINE-1", eta=9), dict(unit="ENGINE-2", eta=4)],
    patients=[dict(patient="PAT-001", priority="low"), dict(patient="PAT-002", priority="critical"),
              dict(patient="PAT-003", priority="high")],
    hospitals=[dict(hospital="HOSP-01", free_beds=0, eta=3), dict(hospital="HOSP-02", free_beds=2, eta=5)])


async def play(district, events=(), policy=REVISED, planner=None):
    run = AutonomousDispatch(planner or RulePlanner(), district=district, events=events, policy=policy,
                             reply_timeout=0.2)
    await run.run()
    return run


def test_guardrails_correct_only_the_broken_fields():
    plan = dict(crew="ENGINE-9", patient_order=["PAT-001", "PAT-003", "PAT-001"], stage_ambulances=2,
                steps=["extract_patient"], backup_hospital="HOSP-01", reasoning="r", assessment="a",
                risks=["x"], if_it_fails="y")
    fixed, corrected = guard_plan(plan, FACTS)
    assert fixed["patient_order"] == ["PAT-002", "PAT-003", "PAT-001"]
    assert fixed["crew"] == "ENGINE-2" and fixed["backup_hospital"] == "HOSP-02"
    assert len(fixed["steps"]) >= 3 and len(corrected) == 4
    good = dict(fixed, crew="ENGINE-1")
    assert guard_plan(good, FACTS) == (good, [])


def test_model_choice_prefers_the_wanted_then_the_largest_qwen():
    installed = ["nomic-embed-text:latest", "qwen2.5:0.5b", "qwen2.5:1.5b", "llama3.2:3b"]
    assert pick_model(installed, "qwen2.5:7b") == "qwen2.5:1.5b"
    assert pick_model(installed, "llama3.2:3b") == "llama3.2:3b"
    assert pick_model(["nomic-embed-text:latest"], "qwen2.5:7b") is None


@pytest.mark.asyncio
async def test_plan_reasons_before_it_decides_and_is_guarded():
    def fake(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:1.5b"}]})
        body = json.loads(request.content)
        fields = list(body["format"]["properties"])
        assert fields.index("reasoning") < fields.index("patient_order")
        answer = dict(assessment="Three people", reasoning="Clear first", risks=["gas"], crew="ENGINE-1",
                      patient_order=["PAT-001", "PAT-002", "PAT-003"], stage_ambulances=3,
                      steps=["send_hazard_crew", "wait_for_scene_clearance", "book_bed_and_route"],
                      backup_hospital="HOSP-02", if_it_fails="Replace the broken part")
        return httpx.Response(200, json={"message": {"content": json.dumps(answer)}})
    planner = GuardedPlanner(OllamaDispatcher(transport=httpx.MockTransport(fake)))
    try:
        assert await planner.connect() and planner.model == "qwen2.5:1.5b"
        plan = await planner.plan(dict(FACTS))
        assert plan["patient_order"][0] == "PAT-002"
        assert planner.last["source"] == "llm" and planner.last["corrected"]
    finally:
        await planner.close()


@pytest.mark.asyncio
async def test_rules_take_over_when_the_model_is_unreachable():
    def down(request):
        raise httpx.ConnectError("refused")
    planner = GuardedPlanner(OllamaDispatcher(transport=httpx.MockTransport(down)))
    try:
        assert not await planner.connect()
        assert (await planner.plan(dict(FACTS)))["crew"] == "ENGINE-2"
        assert planner.last["source"] == "rules" and planner.status()["online"] is False
    finally:
        await planner.close()


@pytest.mark.asyncio
async def test_choice_must_be_listed():
    def fake(request):
        return httpx.Response(200, json={"message": {"content": '{"comparison":"c","choice":7,"reason":"r"}'}})
    model = OllamaDispatcher(transport=httpx.MockTransport(fake))
    try:
        with pytest.raises(ModelUnavailable):
            await model.choose("pick", {}, [{"eta": 1}, {"eta": 2}])
    finally:
        await model.close()


@pytest.mark.asyncio
async def test_road_then_hospital_keeps_good_bookings_and_replaces_only_the_bed():
    for seed in range(40):
        district = generate(seed)
        run = await play(district, schedule(district, EVENT_SETS["road_then_hospital"]))
        if len(run.disruptions) == 2 and all(d["affected"] for d in run.disruptions):
            road, beds = run.disruptions
            break
    assert run.done and not run.violations
    assert all(o["retained"] == ["hospital", "rescue", "vehicle", "route"] for o in road["outcomes"])
    for outcome in beds["outcomes"]:
        assert outcome["status"] == "replaced"
        assert outcome["replaced"] == ["hospital", "route"] and outcome["retained"] == ["rescue", "vehicle"]
    patient = beds["outcomes"][0]["patient"]
    talk = run.conversation(patient)
    assert len({m["conversation"] for m in talk if m["conversation"].startswith("CONV-")}) == 1
    assert any(m.get("action") == "redirect" for m in talk)
    assert any(m.get("action") == "release" and m["receiver"].startswith("HOSP") for m in talk)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["ambulance_failed", "hazard_returns", "new_incident", "stale_capacity",
                                  "agent_silent"])
async def test_every_event_ends_with_all_patients_in_hospital_and_no_violation(kind):
    for seed in (3, 11):
        district = generate(seed)
        run = await play(district, schedule(district, EVENT_SETS[kind]))
        assert run.done and not run.violations
        assert len(run.handed_over) == len(run.reported)
        assert all(h.held_beds == 0 for h in run.city.member4.hospitals)


@pytest.mark.asyncio
async def test_surge_bed_is_a_second_negotiation_round():
    run = AutonomousDispatch(RulePlanner(), district=with_patients(generate(5), 3), reply_timeout=0.2)
    while not run.confirmed():
        await run.step()
    for hospital in run.city.member4.hospitals:
        hospital.mark_full()
    await run.flush()
    await run.run()
    rounds = [m for p in run.reported for m in run.conversation(p) if m.get("round") == 2]
    assert rounds and not run.violations
    urgency = {p["id"]: p["priority"] for p in run.patient_rows()}
    # A hospital opens a surge bed only for critical and high priority patients.
    assert all(urgency[p] in ("medium", "low") for p in run.unresolved)
    assert all(urgency[p] in ("critical", "high") for p in run.unresolved) or run.waiting_for_operator


@pytest.mark.asyncio
async def test_no_feasible_plan_waits_for_the_operator_and_a_late_reply_is_refused():
    run = AutonomousDispatch(RulePlanner(), district=generate(8), reply_timeout=0.2)
    while not run.confirmed():
        await run.step()
    for hospital in run.city.member4.hospitals:
        hospital.surge_beds = 0
    await run.disrupt("all_hospitals_full")
    await run.run()
    assert run.waiting_for_operator and run.unresolved and not run.handed_over
    await run.disrupt("restore_beds")
    run.waiting_for_operator = False
    while not run.done and "late_reply" not in run.available_actions():
        await run.step()
    beds = [h.held_beds for h in run.city.member4.hospitals]
    event = await run.disrupt("late_reply")
    assert "refused" in event["text"] and beds == [h.held_beds for h in run.city.member4.hospitals]
    await run.run()
    assert run.done and not run.violations


@pytest.mark.asyncio
async def test_clock_minutes_match_the_roads():
    run = await play(generate(4))
    for event in run.log:
        if event["kind"] in ("travel", "approach"):
            assert event["minutes"] == run.network.road(event["origin"], event["node"])["travel_time"]
    minutes = [e["minute"] for e in run.log]
    assert minutes == sorted(minutes)
    trace = [e.simulation_time for e in run.commander.trace._events if e.simulation_time is not None]
    assert trace == sorted(trace) and trace[-1] == max(run.handed_over.values())


@pytest.mark.asyncio
async def test_earlier_rules_leave_a_broken_booking_open():
    district = generate(2)
    events = schedule(district, ["hospital_full"])
    earlier, revised = await play(district, events, EARLIER), await play(district, events, REVISED)
    assert revised.done
    assert earlier.unresolved and not earlier.violations


def test_configuration_adds_a_hospital_without_changing_the_rest():
    base = generate(9)
    more = with_hospital(base, "HOSP-06", "Field Hospital", 4)
    assert set(base["roads"]) < set(more["roads"]) and "LOCATION-HOSP-06" in more["points"]
    assert len(with_patients(base, 12)["calls"][0]["patients"]) == 12


def test_baseline_meets_closures_and_full_hospitals_on_arrival():
    district = generate(6)
    result = NearestDispatch(district, schedule(district, EVENT_SETS["road_then_hospital"])).run()
    assert len(result.handed_over) == len(result.reported)
    assert result.unsafe_entries > 0
    staged = NearestDispatch(district, staged=True).run()
    assert staged.unsafe_entries == 0


def test_api_events_messages_and_export():
    app = FastAPI()
    ExerciseAPI(app, planner=RulePlanner(), config=dict(extra_hospitals=[], events=False))
    with TestClient(app) as client:
        state = client.post("/dispatch/runs?seed=12").json()
        seed = state["seed"]
        while not any(p.get("ambulance") for p in state["patients"]):
            state = client.post(f"/dispatch/runs/{seed}/steps/{state['tick']}").json()
        assert client.post(f"/dispatch/runs/{seed}/events/unknown").status_code == 404
        kind = state["actions"][0]["id"]
        assert client.post(f"/dispatch/runs/{seed}/events/{kind}").json() == {"queued": kind}
        state = client.post(f"/dispatch/runs/{seed}/steps/{state['tick']}").json()
        assert state["plans"]["CALL-01"]["patient_order"]
        assert client.get(f"/dispatch/runs/{seed}/patients/PAT-001").json()["messages"]
        assert client.get(f"/dispatch/runs/{seed}/export").json()["counts"] is not None
        assert client.get("/dispatch/brain").status_code == 200
