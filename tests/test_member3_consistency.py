"""Member3Integration.consistency_problems() must be read-only and complete."""

import copy

import pytest

from tests.test_member3_integration import CASE, carrying_patient, environment

A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H2 = "LOCATION-HOSP-02"


def full_state(member3):
    """Everything consistency_problems() could conceivably touch."""
    road = member3.road
    return copy.deepcopy({
        "progress": road.progress,
        "current_routes": road.current_routes,
        "committed_routes": {k: v.model_dump() for k, v in road.committed_routes.items()},
        "road_ledger": road.ledger.snapshot(),
        "advice": road.reroute_advice,
        "road_outbox": [m.model_dump() for m in road.outbox],
        "ambulances": [
            {"mission": a.mission.model_dump() if a.mission else None,
             "location": a.location, "phase": a.phase, "ledger": a.ledger.snapshot(),
             "outbox": [m.model_dump() for m in a.outbox], "history": len(a.history)}
            for a in member3.fleet],
        "review_pending": member3.supervisor.review_pending,
    })


def inspect(member3):
    """Call twice; assert identical results and untouched state."""
    before = full_state(member3)
    first = member3.consistency_problems()
    second = member3.consistency_problems()
    assert first == second
    assert full_state(member3) == before
    return first


async def setup():
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)     # flushed: progress synced
    (cid,) = [e.commitment_id for e in member3.road.ledger.active()]
    return commander, member3, amb, cid


@pytest.mark.asyncio
async def test_consistent_state_reports_nothing_and_changes_nothing():
    commander, member3, amb, cid = await setup()
    assert inspect(member3) == []
    commander2, member3b = environment()
    assert inspect(member3b) == []                           # no missions at all


@pytest.mark.asyncio
async def test_position_mismatch_is_reported_not_silently_synced():
    commander, member3, amb, cid = await setup()
    amb.advance(C)                                           # ROAD-01 not told yet
    problems = inspect(member3)
    assert problems == [f"AMB-01: position {C} differs from ROAD-01 progress {A}"]
    assert member3.road.progress[cid]["location"] == A       # still stale: not synced
    member3.sync_road_progress()                             # the explicit operation
    assert member3.road.progress[cid]["location"] == C
    assert inspect(member3) == []


@pytest.mark.asyncio
async def test_off_route_position_is_reported_not_raised():
    commander, member3, amb, cid = await setup()
    amb.location = B                                         # not on [A, C, H2]
    problems = inspect(member3)
    assert "AMB-01: position ZONE-B is not on its remaining transport route" in problems
    assert f"AMB-01: position {B} differs from ROAD-01 progress {A}" in problems


@pytest.mark.asyncio
@pytest.mark.parametrize("field, value, expected", [
    ("transport_route", [A, H2], "AMB-01: transport route differs from ROAD-01"),
    ("transport_eta", 99.0, "AMB-01: transport ETA differs from ROAD-01"),
    ("revision", 7, "AMB-01: route revision differs from ROAD-01"),
])
async def test_route_eta_and_revision_mismatches(field, value, expected):
    commander, member3, amb, cid = await setup()
    member3.road.current_routes[cid][field] = value
    assert inspect(member3) == [expected]


@pytest.mark.asyncio
async def test_pickup_status_mismatch():
    commander, member3, amb, cid = await setup()
    member3.road.progress[cid]["pickup_completed"] = False
    assert inspect(member3) == ["AMB-01: pickup status differs from ROAD-01 progress"]


@pytest.mark.asyncio
async def test_orphaned_road_commitment():
    commander, member3, amb, cid = await setup()
    plan_id = amb.mission.plan_id
    amb.mission = None
    assert inspect(member3) == [
        f"ROAD-01: commitment {cid} (plan {plan_id}) has no active ambulance mission"]


@pytest.mark.asyncio
async def test_mission_without_road_record():
    commander, member3, amb, cid = await setup()
    member3.road.ledger.close(cid)                           # commitment gone, record kept
    problems = inspect(member3)
    assert f"AMB-01: active mission for plan {amb.mission.plan_id} has no ROAD-01 commitment" \
        in problems
    assert f"ROAD-01: route record {cid} has no active commitment" in problems


@pytest.mark.asyncio
async def test_missing_route_record_for_active_commitment():
    commander, member3, amb, cid = await setup()
    del member3.road.current_routes[cid]
    assert inspect(member3) == [f"AMB-01: ROAD-01 has no route record for commitment {cid}"]


@pytest.mark.asyncio
async def test_snapshot_is_read_only_too():
    commander, member3, amb, cid = await setup()
    amb.advance(C)
    before = full_state(member3)
    snapshot = member3.snapshot()
    assert full_state(member3) == before
    assert snapshot["consistency_problems"] == [
        f"AMB-01: position {C} differs from ROAD-01 progress {A}"]
