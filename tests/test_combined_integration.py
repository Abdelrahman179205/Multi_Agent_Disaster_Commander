"""Combined integration tests for Members 1-5, all with their real agents."""

from contextlib import asynccontextmanager

import pytest

from commander.core import Commander
from common.enums import AgentType, TaskStatus

from agents.member3_integration import Member3Integration
from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.scenario import (
    CASE_ID,
    GAS_LEAK_ID,
    INCIDENT_ZONE,
    run_initial_mitigation,
    secondary_gas_leak,
)
from agents.hospital.integration import Member4Integration
from agents.rescue import RescueAgent


PATIENT = "PAT-001"


@asynccontextmanager
async def environment():
    commander = Commander()
    member3 = Member3Integration.create(commander)

    try:
        member2 = Member2Integration.create(
            commander,
            guard=member3.guard,
        )

        member4 = Member4Integration.create(commander)

        commander.register_agent(
            RescueAgent(
                "RES-01",
                update_sink=commander.process_update,
            )
        )

        await run_initial_mitigation(member2)

        first = await commander.coordinate_patient(
            CASE_ID,
            PATIENT,
        )

        assert first.confirmed, first.reason
        assert not member3.consistency_problems()

        yield commander, member2, member3, member4, first.plan

    finally:
        await member3.close()


async def extract(execution, commander, plan, *, sim_time=None):
    """Run the plan's real rescue team through extraction.

    The rescue agent reports each step as a rescue_progress update, and the
    Commander marks the patient extracted when it processes "completed".
    """
    rescue = commander.registry.get(plan.rescue.agent_id)
    await execution.begin_rescue(plan.plan_id, sim_time=sim_time)
    await rescue.flush_updates()
    await execution.complete_rescue(plan.plan_id, sim_time=sim_time)
    await rescue.flush_updates()
    assert rescue.rejected_updates == []
    return commander.state.get_patient(plan.case_id, plan.patient_id)


def flatten(batches):
    return [
        result
        for batch in batches
        for result in batch
    ]


def assert_released(commander, old_plan):
    assert commander.state.get_plan(
        old_plan.plan_id
    ).status == TaskStatus.FAILED

    commitments = commander.state.list_commitments(
        old_plan.plan_id
    )

    assert len(commitments) == 4
    assert all(
        c.status == "released"
        for c in commitments
    )


def assert_confirmed(commander, member3, member4, plan):
    assert commander.state.get_plan(
        plan.plan_id
    ).status == TaskStatus.CONFIRMED

    commitments = commander.state.list_commitments(
        plan.plan_id
    )

    assert len(commitments) == 4
    assert all(
        c.status == "accepted"
        for c in commitments
    )

    hospital_commitment = next(
        c for c in commitments
        if c.agent == AgentType.HOSPITAL
    )

    hospital = member4.hospital(
        plan.hospital.agent_id
    )

    assert hospital_commitment.reservation_id
    assert hospital.held_beds == 1

    assert any(
        reservation.reservation_id
        == hospital_commitment.reservation_id
        and reservation.state.value == "held"
        for reservation in hospital.reservations.values()
    )

    assert sum(
        h.held_beds for h in member4.hospitals
    ) == 1

    assert member3.consistency_problems() == []

    for agent in (*member3.fleet, member3.road):
        local_ids = {
            entry.commitment_id
            for entry in agent.ledger.active()
        }

        commander_ids = {
            str(c.commitment_id)
            for c in commander.state.list_commitments()
            if c.agent_id == agent.agent_id
            and c.status == "accepted"
        }

        assert local_ids == commander_ids


@pytest.mark.asyncio
async def test_combined_road_closure():
    async with environment() as env:
        commander, _, member3, member4, old = env

        origin, destination = old.route.transport_route[:2]

        member3.road.close_road(
            origin,
            destination,
            case_id=CASE_ID,
        )

        updates = await member3.flush()

        results = flatten(updates.road + updates.fleet)

        assert [r.status for r in results] == ["replanned"]

        new = results[0].plan

        segments = set(
            zip(
                new.route.pickup_route,
                new.route.pickup_route[1:],
            )
        ) | set(
            zip(
                new.route.transport_route,
                new.route.transport_route[1:],
            )
        )

        assert (origin, destination) not in segments
        assert new.plan_id != old.plan_id

        assert_released(commander, old)
        assert_confirmed(commander, member3, member4, new)

        print(
            "\nRoad closure:",
            origin,
            "->",
            destination,
        )
        print("Old route:", old.route.transport_route)
        print("New route:", new.route.transport_route)
        print("New ETA:", new.estimated_total_eta)


@pytest.mark.asyncio
async def test_combined_hospital_capacity_loss():
    async with environment() as env:
        commander, _, member3, member4, old = env

        hospital = member4.hospital(
            old.hospital.agent_id
        )

        hospital.mark_full()

        results = flatten(await member4.flush())

        assert [r.status for r in results] == ["replanned"]

        new = results[0].plan

        await member3.flush()

        assert new.hospital.agent_id != old.hospital.agent_id
        assert hospital.held_beds == 0

        assert_released(commander, old)
        assert_confirmed(commander, member3, member4, new)

        print("\nHospital unavailable:", old.hospital.agent_id)
        print("Replacement:", new.hospital.agent_id)


@pytest.mark.asyncio
async def test_combined_ambulance_breakdown():
    async with environment() as env:
        commander, _, member3, member4, old = env

        ambulance = member3.fleet.get(
            old.vehicle.agent_id
        )

        ambulance.mark_out_of_service("Simulated engine failure")

        updates = await member3.flush()

        results = flatten(updates.road + updates.fleet)

        assert [r.status for r in results] == ["replanned"]

        new = results[0].plan

        assert new.vehicle.agent_id != old.vehicle.agent_id

        assert_released(commander, old)
        assert_confirmed(commander, member3, member4, new)

        print("\nFailed ambulance:", old.vehicle.agent_id)
        print("Replacement:", new.vehicle.agent_id)


@pytest.mark.asyncio
async def test_combined_hazard_and_recovery():
    async with environment() as env:
        commander, member2, member3, member4, old = env

        results = flatten(
            await secondary_gas_leak(member2)
        )

        assert [r.status for r in results] == ["blocked"]

        assert not commander.is_safe_access(
            CASE_ID,
            INCIDENT_ZONE,
        )

        assert_released(commander, old)

        assert sum(
            h.held_beds for h in member4.hospitals
        ) == 0

        agent = member2.agent

        agent.start_mitigation(
            CASE_ID,
            GAS_LEAK_ID,
        )

        agent.complete_mitigation(
            CASE_ID,
            GAS_LEAK_ID,
        )

        agent.clear_zone(
            CASE_ID,
            INCIDENT_ZONE,
        )

        await member2.flush()
        await member3.flush()

        retry = await commander.replan_patient(
            CASE_ID,
            PATIENT,
        )

        assert retry.status == "replanned"

        assert_confirmed(
            commander,
            member3,
            member4,
            retry.plan,
        )

        print("\nSecondary gas leak: blocked")
        print("Mitigation restored: replanned")


@pytest.mark.asyncio
async def test_combined_no_available_hospital():
    async with environment() as env:
        commander, _, member3, member4, old = env

        for hospital in member4.hospitals:
            hospital.mark_full()

        results = flatten(await member4.flush())

        await member3.flush()

        assert results
        assert all(r.status == "blocked" for r in results)

        assert_released(commander, old)

        assert not any(
            p.status == TaskStatus.CONFIRMED
            for p in commander.state.list_plans()
        )

        assert all(
            h.held_beds == 0
            for h in member4.hospitals
        )

        assert all(
            len(agent.ledger) == 0
            for agent in (*member3.fleet, member3.road)
        )

        assert not member3.consistency_problems()

        print("\nAll hospitals full: safely blocked")
        print("All old commitments released")


@pytest.mark.asyncio
async def test_combined_patient_custody_protection():
    async with environment() as env:
        commander, _, member3, member4, plan = env

        ambulance = member3.fleet.get(
            plan.vehicle.agent_id
        )

        ambulance.depart()
        ambulance.arrive_at_pickup()

        # Temporary simulation of rescue completion.
        commander.update_patient(
            CASE_ID,
            PATIENT,
            extracted=True,
            ready_for_transport=True,
        )

        ambulance.load_patient(
            patient_ready_for_transport=True
        )

        await member3.flush()

        ambulance.mark_out_of_service(
            "Simulated breakdown with patient on board"
        )

        updates = await member3.flush()

        results = flatten(updates.road + updates.fleet)

        assert [r.status for r in results] == [
            "manual_required"
        ]

        assert ambulance.mission is not None
        assert ambulance.mission.patient_on_board

        assert all(
            c.status == "accepted"
            for c in commander.state.list_commitments(
                plan.plan_id
            )
        )

        hospital = member4.hospital(
            plan.hospital.agent_id
        )

        assert hospital.held_beds == 1

        print("\nBreakdown during transport: manual_required")
        print("Patient custody preserved")
        print("Hospital reservation preserved")
