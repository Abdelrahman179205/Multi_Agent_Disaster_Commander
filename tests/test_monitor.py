import pytest

from common.enums import (
    AgentStatus,
    HazardStatus,
    TaskStatus,
)

from commander.monitor import PlanMonitor

from tests.test_decision import setup


CASE = "CASE-001"
PATIENT = "PAT-001"


async def prepare_environment():

    commander = setup()

    result = await commander.coordinate_patient(
        CASE,
        PATIENT,
    )

    assert result.confirmed

    monitor = PlanMonitor(
        state=commander.state,
        bundle=commander.decision.bundle,
    )

    return commander, monitor, result.plan


@pytest.mark.asyncio
async def test_healthy_plan_remains_valid():

    commander, monitor, plan = (
        await prepare_environment()
    )

    health = monitor.assess(plan.plan_id)

    assert health.is_valid
    assert health.reasons == ()

    assert monitor.scan() == []


@pytest.mark.asyncio
async def test_hazard_change_detected():

    commander, monitor, plan = (
        await prepare_environment()
    )

    commander.update_hazard(
        CASE,
        HazardStatus.UNSAFE,
        [],
    )

    health = monitor.assess(plan.plan_id)

    assert not health.is_valid

    assert (
        "unsafe_patient_location"
        in health.reasons
    )

    # Monitoring must not mutate plan status.

    assert commander.state.get_plan(
        plan.plan_id
    ).status == TaskStatus.CONFIRMED


@pytest.mark.asyncio
async def test_agent_failure_detected():

    commander, monitor, plan = (
        await prepare_environment()
    )

    commander.update_agent_status(
        plan.vehicle.agent_id,
        AgentStatus.FAILED,
    )

    health = monitor.assess(plan.plan_id)

    assert not health.is_valid

    assert (
        f"agent_not_available:{plan.vehicle.agent_id}"
        in health.reasons
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route_name",
    ["pickup_route", "transport_route"],
)
async def test_road_closure_detected(route_name):

    commander, monitor, plan = (
        await prepare_environment()
    )

    route = getattr(plan.route, route_name)

    origin, destination = route[:2]

    health = monitor.assess(
        plan.plan_id,
        closed_segments={
            (origin, destination)
        },
    )

    assert not health.is_valid

    assert (
        f"road_closed:{origin}->{destination}"
        in health.reasons
    )


@pytest.mark.asyncio
async def test_unrelated_road_closure_ignored():

    commander, monitor, plan = (
        await prepare_environment()
    )

    health = monitor.assess(
        plan.plan_id,
        closed_segments={
            ("UNRELATED-A", "UNRELATED-B")
        },
    )

    assert health.is_valid


@pytest.mark.asyncio
async def test_revoked_hospital_reservation_detected():

    commander, monitor, plan = (
        await prepare_environment()
    )

    hospital = next(
        commitment
        for commitment in
        commander.state.list_commitments(plan.plan_id)
        if commitment.agent_id == plan.hospital.agent_id
    )

    health = monitor.assess(
        plan.plan_id,
        invalid_reservations={
            (
                hospital.agent_id,
                hospital.reservation_id,
            )
        },
    )

    assert not health.is_valid

    assert any(
        reason.startswith(
            "hospital_reservation_invalidated:"
        )
        for reason in health.reasons
    )


@pytest.mark.asyncio
async def test_missing_commitment_detected():

    commander, monitor, plan = (
        await prepare_environment()
    )

    vehicle = next(
        commitment
        for commitment in
        commander.state.list_commitments(plan.plan_id)
        if commitment.agent_id == plan.vehicle.agent_id
    )

    await commander.decision.commitments.release(
        vehicle.commitment_id
    )

    health = monitor.assess(plan.plan_id)

    assert not health.is_valid

    assert (
        "incomplete_commitment_bundle"
        in health.reasons
    )


@pytest.mark.asyncio
async def test_owned_busy_agent_remains_valid():

    commander, monitor, plan = (
        await prepare_environment()
    )

    commander.update_agent_status(
        plan.vehicle.agent_id,
        AgentStatus.BUSY,
    )

    health = monitor.assess(plan.plan_id)

    assert health.is_valid


@pytest.mark.asyncio
async def test_scan_detects_invalid_confirmed_plans():

    commander, monitor, plan = (
        await prepare_environment()
    )

    commander.update_hazard(
        CASE,
        HazardStatus.UNSAFE,
        [],
    )

    invalidated = monitor.scan(case_id=CASE)

    assert len(invalidated) == 1

    assert invalidated[0].plan_id == plan.plan_id

    assert not invalidated[0].is_valid

    # Once a plan is rolled back, it should
    # no longer appear among monitored plans.

    await commander.decision.bundle.rollback(
        plan.plan_id,
        "Simulated invalidation",
    )

    assert monitor.scan(case_id=CASE) == []
