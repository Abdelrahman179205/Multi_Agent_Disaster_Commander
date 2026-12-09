"""Actual rescue and integrated execution through dashboard actions."""

import pytest

from agents.rescue import RescueAgent
from common.enums import TaskStatus
from commander.trace import EventType
from tests.test_demo import HAPPY, play


@pytest.mark.asyncio
@pytest.mark.parametrize("disruption", [None, "hospital_full"])
async def test_actual_rescue_and_complete_execution(disruption):
    actions = list(HAPPY)

    if disruption:
        actions.insert(2, disruption)

    demo = await play(*actions)

    try:
        commander = demo.commander

        assert isinstance(demo.rescue, RescueAgent)
        assert demo._patient().extracted
        assert demo._patient().ready_for_transport
        assert demo._patient().delivered

        completed = [
            plan for plan in commander.state.list_plans()
            if plan.status == TaskStatus.COMPLETED
        ]

        assert len(completed) == 1

        plan = completed[0]
        commitments = commander.state.list_commitments(
            plan.plan_id
        )

        assert len(commitments) == 4
        assert all(
            c.status == "released"
            for c in commitments
        )

        hospital = demo.member4.hospital(
            plan.hospital.agent_id
        )

        assert hospital.occupied_beds == 1
        assert hospital.held_beds == 0

        ambulance = demo.member3.fleet.get(
            plan.vehicle.agent_id
        )

        assert ambulance.mission is None
        assert not demo.rescue.ledger.active()
        assert not demo.rescue.rejected_updates
        assert not demo.member3.consistency_problems()

        record = commander.decision.updates.transport_routes.get(
            plan.plan_id
        )

        assert record is not None
        assert record.remaining_eta == 0

        trace = commander.trace

        assert len(trace.list_events(
            event_type=EventType.PLAN_COMPLETED
        )) == 1

        assert len(trace.list_events(
            event_type=EventType.PATIENT_HANDOVER
        )) == 1

        assert trace.list_events(
            event_type=EventType.RESCUE_STATUS_UPDATED
        )

        # The simulated "rescue_ready" shortcut no longer exists; extraction
        # state comes only from the real rescue agent's progress updates.
        assert not [
            event for event in trace.snapshot()
            if event["event_type"] == "rescue_ready"
        ]

        print("\nActual rescue verified")
        print("Patient delivered")
        print("Plan completed")
        print("All four commitments released")
        print("Occupied hospital bed preserved")

    finally:
        await demo.member3.close()
