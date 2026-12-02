"""ROAD-01 route records only move forward: stale or duplicate revisions are rejected."""

import copy

import pytest

from common.enums import MessageType

from agents.emergency_vehicle import RouteBlockedError
from agents.road_traffic.agent import StaleRouteUpdateError
from tests.test_member3_integration import carrying_patient, environment

A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


def full_state(commander, member3):
    road = member3.road
    return copy.deepcopy({
        "current_routes": road.current_routes,              # route, ETA, revision
        "progress": road.progress,                           # ambulance position/progress
        "committed_routes": {k: v.model_dump() for k, v in road.committed_routes.items()},
        "road_ledger": road.ledger.snapshot(),               # commitment state
        "advice": road.reroute_advice,
        "road_outbox": [m.model_dump() for m in road.outbox],
        "ambulances": [
            {"mission": a.mission.model_dump() if a.mission else None, "location": a.location,
             "phase": a.phase, "ledger": a.ledger.snapshot(),
             "outbox": [m.model_dump() for m in a.outbox]}
            for a in member3.fleet],
        "commander_commitments": sorted(
            (str(c.commitment_id), c.status) for c in commander.state.list_commitments()),
    })


async def at_revision_two():
    """Patient on board, two supervisor reroutes: ambulance and ROAD-01 at revision 2."""
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    (cid,) = list(member3.road.current_routes)
    member3.supervisor.close_road(C, H2)                     # revision 1: [A, H2]
    member3.supervisor.close_road(A, H2)                     # revision 2: [A, C, H1, H2]
    assert member3.road.current_routes[cid]["revision"] == 2
    assert amb.mission.route_revision == 2
    assert member3.road.current_routes[cid]["transport_route"] == [A, C, H1, H2]
    assert member3.consistency_problems() == []
    return commander, member3, amb, cid


def update(member3, cid, revision, route, eta):
    member3.road.record_route_update(cid, pickup_route=None, transport_route=route,
                                     pickup_eta=0.0, transport_eta=eta, revision=revision)


# ==================================================
# Revision 2 followed by 1, 2 and 3
# ==================================================

@pytest.mark.asyncio
async def test_revision_2_then_1_is_rejected_as_stale_without_changes():
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    with pytest.raises(StaleRouteUpdateError, match="older than the stored revision 2"):
        update(member3, cid, 1, [A, B, H1, H2], 15.0)       # valid, drivable, but stale
    assert full_state(commander, member3) == before
    assert member3.consistency_problems() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("route, eta", [
    ([A, C, H1, H2], 14.0),                                  # identical to the stored route
    ([A, B, H1, H2], 15.0),                                  # different, still drivable
])
async def test_revision_2_then_2_is_rejected_as_duplicate_without_changes(route, eta):
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    with pytest.raises(StaleRouteUpdateError, match="Duplicate route update"):
        update(member3, cid, 2, route, eta)
    assert full_state(commander, member3) == before


@pytest.mark.asyncio
async def test_revision_2_then_3_is_accepted():
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    update(member3, cid, 3, [A, B, H1, H2], 15.0)
    current = member3.road.current_routes[cid]
    assert current["revision"] == 3
    assert current["transport_route"] == [A, B, H1, H2] and current["transport_eta"] == 15.0
    after = full_state(commander, member3)
    # Only ROAD-01's route record changed; position, commitments and ambulance did not.
    for key in ("progress", "committed_routes", "road_ledger", "road_outbox",
                "ambulances", "commander_commitments"):
        assert after[key] == before[key], key
    # A direct ROAD-01 update without the ambulance is visible, not hidden.
    assert "AMB-01: route revision differs from ROAD-01" in member3.consistency_problems()


# ==================================================
# Rejections never change state, whatever else is wrong
# ==================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("revision", [0, -1, True, 3.0, "3", None])
async def test_invalid_revision_values_are_rejected_without_changes(revision):
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    with pytest.raises(ValueError):
        update(member3, cid, revision, [A, B, H1, H2], 15.0)
    assert full_state(commander, member3) == before


@pytest.mark.asyncio
async def test_stale_revision_is_rejected_even_with_a_closed_or_misplaced_route():
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    for route in ([A, H2], [C, H1, H2]):                      # closed road / wrong start
        with pytest.raises(StaleRouteUpdateError):
            update(member3, cid, 1, route, 9.0)
    assert full_state(commander, member3) == before


@pytest.mark.asyncio
async def test_newer_revision_with_an_invalid_route_is_still_rejected_without_changes():
    commander, member3, amb, cid = await at_revision_two()
    before = full_state(commander, member3)
    with pytest.raises(ValueError, match="not drivable"):
        update(member3, cid, 3, [A, H2], 9.0)                 # A->H2 is closed
    with pytest.raises(ValueError, match="must start at the ambulance location"):
        update(member3, cid, 3, [C, H1, H2], 9.0)
    assert full_state(commander, member3) == before


# ==================================================
# Supported path and ambulance-side validation are preserved
# ==================================================

@pytest.mark.asyncio
async def test_supervisor_path_keeps_revisions_strictly_increasing():
    commander, member3, amb, cid = await at_revision_two()
    member3.supervisor.open_road(A, H2)                       # current route still fine: no change
    assert member3.road.current_routes[cid]["revision"] == 2
    member3.supervisor.close_road(C, H1)                      # revision 3: back to [A, H2]
    assert member3.road.current_routes[cid]["revision"] == amb.mission.route_revision == 3
    assert amb.mission.transport_route == [A, H2]
    assert [r.revision for r in amb.mission.route_updates] == [1, 2, 3]
    assert member3.consistency_problems() == []
    result = await member3.flush()
    assert {r.status for batch in result.road for r in batch} == {"manual_required"}
    amb.arrive_at_hospital()
    amb.complete_handover()
    assert amb.mission_history[-1].route_revision == 3


@pytest.mark.asyncio
async def test_ambulance_side_stale_route_validation_is_unchanged():
    commander, member3, amb, cid = await at_revision_two()
    before = amb.mission.model_copy(deep=True)
    with pytest.raises(RouteBlockedError):                    # stale route over a closed road
        amb.apply_route_update(transport_route=[A, H2], transport_eta=9.0)
    amb.advance(C)
    with pytest.raises(ValueError):                           # stale route from an old position
        amb.apply_route_update(transport_route=[A, C, H1, H2], transport_eta=14.0)
    assert amb.mission.route_revision == before.route_revision == 2
    assert amb.mission.transport_route == before.transport_route


@pytest.mark.asyncio
@pytest.mark.parametrize("revision", [1, 2])
async def test_rejection_leaves_pending_advice_and_outbox_untouched(revision):
    commander, member3, amb, cid = await at_revision_two()
    member3.road.close_road(C, H1)            # direct change, no review: advice + queued update
    # Three queued updates: the two setup closures (never flushed) plus this one.
    assert cid in member3.road.reroute_advice and len(member3.road.outbox) == 3
    before = full_state(commander, member3)
    with pytest.raises(StaleRouteUpdateError):
        update(member3, cid, revision, [A, B, H1, H2], 15.0)
    assert full_state(commander, member3) == before
