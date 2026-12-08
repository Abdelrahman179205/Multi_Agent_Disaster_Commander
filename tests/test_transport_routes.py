"""Verify route reconciliation using actual submitted ambulance/road agents."""
import json
import pytest

from common.enums import TaskStatus
from commander.trace import EventType
from simulation.execution import ExecutionCoordinator
from simulation.route_sync import sync_transport_route
from tests.test_combined_integration import environment, CASE_ID, PATIENT


async def carrying(commander, member3, plan):
    execution = ExecutionCoordinator(commander)
    await execution.advance_vehicle(plan.plan_id, "depart")
    await execution.advance_vehicle(plan.plan_id, "arrive_at_pickup")
    await execution.record_simulated_rescue_ready(plan.plan_id)
    await execution.advance_vehicle(plan.plan_id, "load_patient")
    await member3.flush()
    return execution


async def reroute(commander, member3, plan):
    member3.road.close_road(*plan.route.transport_route[:2], case_id=CASE_ID)
    result = await member3.flush()
    assert any(r.status == "manual_required" for batch in result.road for r in batch)
    return await sync_transport_route(commander, plan.plan_id)


@pytest.mark.asyncio
async def test_initial_transport_record_is_idempotent():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        first = await sync_transport_route(commander, plan.plan_id)
        second = await sync_transport_route(commander, plan.plan_id)
        assert first == second and first.revision == 0
        assert first.remaining_route == tuple(plan.route.transport_route)
        assert first.remaining_eta == plan.route.transport_eta
        assert len(commander.trace.list_events(event_type=EventType.ROUTE_RECONCILED)) == 1
        json.dumps(commander.decision.updates.snapshot())


@pytest.mark.asyncio
async def test_actual_reroute_clears_stale_health_without_replacing_proposal():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        await sync_transport_route(commander, plan.plan_id)
        revision = await reroute(commander, member3, plan)
        assert revision.revision == 1
        assert revision.remaining_route == ("ZONE-A", plan.hospital.location)
        assert revision.remaining_eta == 9.0
        assert commander.replanning.monitor.assess(plan.plan_id).is_valid
        assert commander.state.get_plan(plan.plan_id).route == plan.route
        assert commander.state.get_proposal(plan.route.proposal_id) == plan.route
        assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))
        assert member3.consistency_problems() == []
        print("Actual reroute synchronized; original proposal and commitments preserved")


@pytest.mark.asyncio
async def test_closed_completed_pickup_leg_does_not_invalidate_transport():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        await sync_transport_route(commander, plan.plan_id)
        member3.road.close_road(*plan.route.pickup_route[:2], case_id=CASE_ID)
        result = await member3.flush()
        assert not any(result.road + result.fleet)
        assert commander.replanning.monitor.assess(plan.plan_id).is_valid


@pytest.mark.asyncio
async def test_new_closure_on_revised_route_is_detected():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        await sync_transport_route(commander, plan.plan_id)
        revision = await reroute(commander, member3, plan)
        member3.road.close_road(*revision.remaining_route[:2], case_id=CASE_ID)
        result = await member3.flush()
        assert any(r.status == "manual_required" for batch in result.road for r in batch)
        assert not commander.replanning.monitor.assess(plan.plan_id).is_valid
        assert member3.fleet.get(plan.vehicle.agent_id).mission.patient_on_board


@pytest.mark.asyncio
async def test_disagreeing_local_records_are_rejected():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        first = await sync_transport_route(commander, plan.plan_id)
        key = next(iter(member3.road.current_routes))
        member3.road.current_routes[key]["transport_eta"] += 1
        with pytest.raises(ValueError, match="disagree"):
            await sync_transport_route(commander, plan.plan_id)
        assert commander.decision.updates.transport_routes.get(plan.plan_id) == first


@pytest.mark.asyncio
async def test_stale_and_conflicting_revision_are_rejected():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        await sync_transport_route(commander, plan.plan_id)
        revision = await reroute(commander, member3, plan)
        updates = commander.decision.updates
        async with commander.decision._lock:
            for number, route, error in [(0, plan.route.transport_route, "Stale"),
                                         (1, plan.route.transport_route, "Conflicting")]:
                with pytest.raises(ValueError, match=error):
                    updates.transport_routes.record(plan.plan_id, revision=number, route=route,
                        location=revision.location, remaining_eta=8.0,
                        closed_segments=updates.closed_segments)
        assert updates.transport_routes.get(plan.plan_id) == revision


@pytest.mark.asyncio
async def test_arrival_has_zero_remaining_route_and_completion_stays_terminal():
    async with environment() as (commander, _, member3, _, plan):
        execution = await carrying(commander, member3, plan)
        await sync_transport_route(commander, plan.plan_id)
        await execution.advance_vehicle(plan.plan_id, "arrive_at_hospital")
        await member3.flush()
        arrived = await sync_transport_route(commander, plan.plan_id)
        assert arrived.remaining_route == (plan.hospital.location,) and arrived.remaining_eta == 0
        member3.road.close_road(*plan.route.transport_route[:2], case_id=CASE_ID)
        result = await member3.flush()
        assert not any(result.road + result.fleet)
        outcome = await execution.complete_handover(plan.plan_id)
        await member3.flush()
        assert outcome.status == "completed"
        assert commander.state.get_plan(plan.plan_id).status == TaskStatus.COMPLETED
        with pytest.raises(ValueError, match="confirmed"):
            await sync_transport_route(commander, plan.plan_id)


@pytest.mark.asyncio
async def test_no_drivable_route_cannot_clear_health_or_release_custody():
    async with environment() as (commander, _, member3, _, plan):
        await carrying(commander, member3, plan)
        first = await sync_transport_route(commander, plan.plan_id)
        for destination in ("STATION-AMB-01", "ZONE-B", "ZONE-C", "LOCATION-HOSP-02"):
            member3.road.close_road("ZONE-A", destination, case_id=CASE_ID)
        await member3.flush()
        with pytest.raises(ValueError, match="blocked"):
            await sync_transport_route(commander, plan.plan_id)
        assert not commander.replanning.monitor.assess(plan.plan_id).is_valid
        assert commander.decision.updates.transport_routes.get(plan.plan_id) == first
        assert member3.fleet.get(plan.vehicle.agent_id).mission.patient_on_board
        assert not commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))
