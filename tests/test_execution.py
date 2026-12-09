"""Combined real rescue, ambulance and hospital execution through to handover."""
import pytest

from common.enums import AgentType, TaskStatus
from common.models import Patient
from commander.trace import EventType
from simulation.execution import ExecutionCoordinator
from tests.test_combined_integration import environment, extract, CASE_ID, PATIENT, INCIDENT_ZONE


async def arrive(execution, commander, member3, plan):
    await execution.advance_vehicle(plan.plan_id, "depart", sim_time=0)
    await execution.advance_vehicle(plan.plan_id, "arrive_at_pickup", sim_time=4)
    await extract(execution, commander, plan, sim_time=10)
    await execution.advance_vehicle(plan.plan_id, "load_patient", sim_time=10)
    await member3.flush()
    await execution.advance_vehicle(plan.plan_id, "arrive_at_hospital", sim_time=18)
    await member3.flush()


async def finish(execution, commander, member3, plan):
    await arrive(execution, commander, member3, plan)
    outcome = await execution.complete_handover(plan.plan_id, sim_time=18)
    await member3.flush()
    return outcome


@pytest.mark.asyncio
async def test_delivery_completes_plan_and_releases_resources():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        result = await finish(execution, commander, member3, plan)
        assert result.status == "completed" and not result.unresolved_commitments
        assert commander.state.get_plan(plan.plan_id).status == TaskStatus.COMPLETED
        assert commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert all(c.status == "released" for c in commander.state.list_commitments(plan.plan_id))
        hospital = member4.hospital(plan.hospital.agent_id)
        assert hospital.held_beds == 0 and hospital.occupied_beds == 1
        assert PATIENT in hospital.admitted
        assert not member3.consistency_problems()
        assert len(commander.trace.list_events(event_type=EventType.VEHICLE_PROGRESS)) == 4
        assert len(commander.trace.list_events(event_type=EventType.PATIENT_HANDOVER)) == 1
        assert len(commander.trace.list_events(event_type=EventType.PLAN_COMPLETED)) == 1
        print("Patient delivered; all commitments released; occupied bed preserved")


@pytest.mark.asyncio
async def test_completed_resources_can_be_reused_for_second_patient():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await finish(execution, commander, member3, plan)
        # Force the same ambulance to be used; demonstrate reuse, not just a new vehicle.
        for ambulance in member3.fleet:
            if ambulance.agent_id != plan.vehicle.agent_id:
                ambulance.mark_out_of_service("Unavailable for reuse test", case_id=CASE_ID)
        await member3.flush()
        commander.state.add_patient(CASE_ID, Patient(patient_id="PAT-002", priority="high", location=INCIDENT_ZONE))
        second = await commander.coordinate_patient(CASE_ID, "PAT-002")
        assert second.confirmed, second.reason
        assert second.plan.vehicle.agent_id == plan.vehicle.agent_id
        assert second.plan.rescue.agent_id == plan.rescue.agent_id
        assert member4.hospital(plan.hospital.agent_id).occupied_beds == 1
        assert not member3.consistency_problems()
        print("Same ambulance and rescue resource successfully reused")


@pytest.mark.asyncio
async def test_premature_handover_rejected_without_admission():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await extract(execution, commander, plan)
        with pytest.raises(ValueError, match="must arrive"):
            await execution.complete_handover(plan.plan_id)
        assert not commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert member4.hospital(plan.hospital.agent_id).occupied_beds == 0
        assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))


@pytest.mark.asyncio
async def test_loading_without_rescue_clearance_refused():
    async with environment() as (commander, _, member3, _, plan):
        execution = ExecutionCoordinator(commander)
        await execution.advance_vehicle(plan.plan_id, "depart")
        await execution.advance_vehicle(plan.plan_id, "arrive_at_pickup")
        with pytest.raises(ValueError, match="not ready"):
            await execution.advance_vehicle(plan.plan_id, "load_patient")
        assert not member3.fleet.get(plan.vehicle.agent_id).mission.patient_on_board


@pytest.mark.asyncio
async def test_revoked_bed_after_pickup_does_not_drop_custody():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await arrive(execution, commander, member3, plan)
        hospital = member4.hospital(plan.hospital.agent_id)
        hospital.mark_full()
        await member4.flush()
        with pytest.raises(ValueError, match="no longer valid"):
            await execution.complete_handover(plan.plan_id)
        assert member3.fleet.get(plan.vehicle.agent_id).mission.patient_on_board
        assert not commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert hospital.occupied_beds == 0
        assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))


@pytest.mark.asyncio
async def test_cleanup_failure_requires_retry_without_repeating_handover():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await arrive(execution, commander, member3, plan)
        rescue = commander.registry.get(plan.rescue.agent_id)
        # The team reports it is still inside, so it refuses the release.
        rescue._executing = str(next(c.commitment_id for c in commander.state.list_commitments(
            plan.plan_id) if c.agent == AgentType.RESCUE))
        first = await execution.complete_handover(plan.plan_id)
        assert first.status == "cleanup_required" and len(first.unresolved_commitments) == 1
        assert commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert commander.state.get_plan(plan.plan_id).status == TaskStatus.COMPLETED
        assert commander.decision.commitments.is_quarantined(rescue.agent_id)
        rescue._executing = None
        retry = await execution.complete_handover(plan.plan_id)
        await member3.flush()
        assert retry.status == "completed" and not retry.unresolved_commitments
        assert not commander.decision.commitments.is_quarantined(rescue.agent_id)
        assert member4.hospital(plan.hospital.agent_id).occupied_beds == 1
        assert len(commander.trace.list_events(event_type=EventType.PATIENT_HANDOVER)) == 1


@pytest.mark.asyncio
async def test_hospital_admission_can_be_reconciled_after_vehicle_error(monkeypatch):
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await arrive(execution, commander, member3, plan)
        ambulance = member3.fleet.get(plan.vehicle.agent_id)
        original = ambulance.complete_handover
        def fail(**kwargs):
            raise RuntimeError("Simulated handover failure")
        monkeypatch.setattr(ambulance, "complete_handover", fail)
        with pytest.raises(RuntimeError, match="Simulated handover failure"):
            await execution.complete_handover(plan.plan_id)
        assert member4.hospital(plan.hospital.agent_id).occupied_beds == 1
        assert not commander.state.get_patient(CASE_ID, PATIENT).delivered
        assert ambulance.mission.patient_on_board
        assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))
        monkeypatch.setattr(ambulance, "complete_handover", original)
        result = await execution.complete_handover(plan.plan_id)
        await member3.flush()
        assert result.status == "completed"
        assert member4.hospital(plan.hospital.agent_id).occupied_beds == 1


@pytest.mark.asyncio
async def test_completed_plan_not_replanned_on_later_updates():
    async with environment() as (commander, _, member3, member4, plan):
        execution = ExecutionCoordinator(commander)
        await finish(execution, commander, member3, plan)
        member3.road.close_road(*plan.route.transport_route[:2], case_id=CASE_ID)
        results = await member3.flush()
        assert not any(results.road + results.fleet)
        assert commander.state.get_plan(plan.plan_id).status == TaskStatus.COMPLETED
        assert (await execution.complete_handover(plan.plan_id)).status == "completed"
        assert len(commander.trace.list_events(event_type=EventType.PATIENT_HANDOVER)) == 1


@pytest.mark.asyncio
async def test_state_refuses_completion_before_delivery():
    async with environment() as (commander, _, _, _, plan):
        with pytest.raises(ValueError, match="requires patient delivery"):
            commander.state.update_plan_status(plan.plan_id, TaskStatus.COMPLETED)
        assert commander.state.get_plan(plan.plan_id).status == TaskStatus.CONFIRMED


@pytest.mark.asyncio
async def test_rescue_refused_in_unsafe_scene_and_patient_not_marked():
    async with environment() as (commander, member2, member3, _, plan):
        execution = ExecutionCoordinator(commander)
        member2.agent.escalate_hazard(CASE_ID, "HAZ-GAS-01")
        await member2.flush()
        with pytest.raises(ValueError):
            await execution.begin_rescue(plan.plan_id)
        rescue = commander.registry.get(plan.rescue.agent_id)
        assert rescue.snapshot()["executing_commitment"] is None
        assert not commander.state.get_patient(CASE_ID, PATIENT).extracted


@pytest.mark.asyncio
async def test_coordinator_has_no_simulated_rescue_shortcut():
    assert not hasattr(ExecutionCoordinator, "record_simulated_rescue_ready")
