import asyncio
import json

import pytest

from common.enums import AgentStatus, HazardStatus, TaskStatus
from common.models import Patient
from commander.trace import EventType
from tests.test_communication_integration import make_environment, make_candidate


CASE = "CASE-001"
PATIENT = "PAT-001"


def setup():
    commander, _, _ = make_environment()
    return commander


def assert_mock_resources_released(commander):
    for agent in commander.registry.list_agents():
        assert agent.commitment_agent.active_commitments == set()


@pytest.mark.asyncio
async def test_complete_intelligent_decision():
    commander = setup()
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    assert result.plan.status == TaskStatus.CONFIRMED
    assert result.plan.estimated_total_eta == 18
    assert len(result.attempted_plan_ids) == 1
    assert commander.state.has_full_commitment_bundle(result.plan.plan_id)
    commitments = commander.state.list_commitments(result.plan.plan_id)
    assert len(commitments) == 4
    assert all(c.status == "accepted" for c in commitments)
    assert next(c for c in commitments if c.agent_id == "HOSP-01").reservation_id
    assert len(commander.trace.list_events(event_type=EventType.PLAN_CONFIRMED)) == 1
    assert len(commander.trace.list_events(event_type=EventType.PLAN_SELECTED)) == 1
    assert not commander.state.get_patient(CASE, PATIENT).delivered
    json.dumps(commander.snapshot())


@pytest.mark.asyncio
async def test_fastest_candidate_is_confirmed():
    commander = setup()
    road = commander.registry.get("ROAD-01")
    original = road.handle_message

    async def changed_eta(message):
        response = await original(message)
        proposal = response.payload.get("proposal")
        if proposal is not None:
            proposal["transport_eta"] = (4 if proposal["vehicle_id"] == "AMB-02"
                                         and proposal["hospital_id"] == "HOSP-02" else 20)
        return response

    road.handle_message = changed_eta
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    assert result.plan.vehicle.agent_id == "AMB-02"
    assert result.plan.hospital.agent_id == "HOSP-02"
    assert result.plan.estimated_total_eta == 14


@pytest.mark.asyncio
async def test_refusal_falls_back_to_next_candidate():
    commander = setup()
    commander.registry.get("HOSP-01").commitment_agent.mode = "refuse"
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    assert result.plan.hospital.agent_id == "HOSP-02"
    assert len(result.attempted_plan_ids) == 2
    failed = commander.state.get_plan(result.attempted_plan_ids[0])
    assert failed.status == TaskStatus.FAILED
    assert all(c.status in {"refused", "released"}
               for c in commander.state.list_commitments(failed.plan_id))


@pytest.mark.asyncio
async def test_partial_bundle_failure_rolls_back_resources():
    commander = setup()
    commander.registry.get("ROAD-01").commitment_agent.mode = "refuse"
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert len(result.attempted_plan_ids) == 4
    assert len(commander.state.list_commitments()) == 16
    assert all(p.status == TaskStatus.FAILED for p in commander.state.list_plans())
    assert all(c.status in {"released", "refused"} for c in commander.state.list_commitments())
    assert_mock_resources_released(commander)
    assert not commander.trace.list_events(event_type=EventType.PLAN_CONFIRMED)


@pytest.mark.asyncio
async def test_lost_ack_is_recovered_before_fallback():
    commander = setup()
    hospital = commander.registry.get("HOSP-01")
    hospital.commitment_agent.mode = "lost_ack"
    result = await commander.coordinate_patient(CASE, PATIENT, timeout=0.05)
    assert result.confirmed
    assert result.plan.hospital.agent_id == "HOSP-02"
    assert hospital.commitment_agent.active_commitments == set()
    assert not commander.decision.commitments.is_quarantined("HOSP-01")
    first = commander.state.list_commitments(result.attempted_plan_ids[0])
    assert len(first) == 1 and first[0].status == "released"


@pytest.mark.asyncio
async def test_unresolved_release_blocks_fallback_and_retry():
    commander = setup()
    ambulance = commander.registry.get("AMB-01")
    ambulance.commitment_agent.mode = "release_refused"
    commander.registry.get("ROAD-01").commitment_agent.mode = "refuse"
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "recovery_required"
    assert len(result.attempted_plan_ids) == 1
    assert len(result.unresolved_commitments) == 1
    assert commander.decision.commitments.is_quarantined("AMB-01")
    assert commander.state.get_commitment(result.unresolved_commitments[0]).status == "failed"
    assert len(ambulance.commitment_agent.active_commitments) == 1
    again = await commander.coordinate_patient(CASE, PATIENT)
    assert again.status == "recovery_required"
    assert again.attempted_plan_ids == ()
    assert len(commander.state.list_plans()) == 1

    # Explicit recovery, not automatic replanning (Phase 6).
    ambulance.commitment_agent.mode = "valid"
    recovery = await commander.decision.bundle.rollback(result.attempted_plan_ids[0], "Retry release")
    assert recovery.unresolved_commitments == ()
    commander.registry.get("ROAD-01").commitment_agent.mode = "valid"
    recovered = await commander.coordinate_patient(CASE, PATIENT)
    assert recovered.confirmed


@pytest.mark.asyncio
async def test_hazard_change_after_final_ack_prevents_confirmation():
    commander = setup()
    road = commander.registry.get("ROAD-01")
    original = road.handle_message

    async def unsafe_after_ack(message):
        reply = await original(message)
        if message.payload.get("action") == "commit":
            commander.update_hazard(CASE, HazardStatus.UNSAFE, [])
        return reply

    road.handle_message = unsafe_after_ack
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert not commander.trace.list_events(event_type=EventType.PLAN_CONFIRMED)
    assert all(p.status == TaskStatus.FAILED for p in commander.state.list_plans())
    assert_mock_resources_released(commander)


@pytest.mark.asyncio
async def test_same_patient_concurrent_requests_reuse_plan():
    commander = setup()
    first, second = await asyncio.gather(
        commander.coordinate_patient(CASE, PATIENT),
        commander.coordinate_patient(CASE, PATIENT),
    )
    assert first.confirmed and second.confirmed
    assert first.plan.plan_id == second.plan.plan_id
    assert sorted([first.reused, second.reused]) == [False, True]
    assert len(commander.state.list_plans()) == 1
    assert len(commander.state.list_commitments()) == 4


@pytest.mark.asyncio
async def test_unsafe_scene_sends_no_requests():
    commander = setup()
    commander.update_hazard(CASE, HazardStatus.UNSAFE, [])
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert commander.state.list_plans() == []
    assert commander.state.list_commitments() == []
    assert not commander.trace.list_events(event_type=EventType.MESSAGE_SENT)


@pytest.mark.asyncio
async def test_state_refuses_premature_plan_confirmation():
    commander = setup()
    negotiation = await commander.decision.negotiator.negotiate(CASE, PATIENT)
    plan = make_candidate(negotiation)
    commander.state.add_plan(plan)
    with pytest.raises(ValueError, match="four commitments"):
        commander.state.update_plan_status(plan.plan_id, TaskStatus.CONFIRMED)
    assert commander.state.get_plan(plan.plan_id).status == TaskStatus.PENDING


@pytest.mark.asyncio
async def test_cancelled_bundle_releases_resources():
    commander = setup()
    hospital = commander.registry.get("HOSP-01")
    hospital.commitment_agent.mode = "lost_ack"
    operation = asyncio.create_task(commander.coordinate_patient(CASE, PATIENT))
    async with asyncio.timeout(1):
        while not hospital.commitment_agent.active_commitments:
            await asyncio.sleep(0)
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation
    assert_mock_resources_released(commander)
    assert all(p.status == TaskStatus.FAILED for p in commander.state.list_plans())
    assert all(c.status == "released" for c in commander.state.list_commitments())


@pytest.mark.asyncio
async def test_owned_busy_agent_can_confirm():
    commander = setup()
    vehicle = commander.registry.get("AMB-01")
    original = vehicle.handle_message

    async def become_busy(message):
        response = await original(message)
        if message.payload.get("action") == "commit":
            commander.update_agent_status("AMB-01", AgentStatus.BUSY)
        return response

    vehicle.handle_message = become_busy
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    assert result.plan.vehicle.agent_id == "AMB-01"
    assert vehicle.status == AgentStatus.BUSY


@pytest.mark.asyncio
async def test_existing_unsafe_confirmed_plan_is_not_reused():
    commander = setup()
    first = await commander.coordinate_patient(CASE, PATIENT)
    assert first.confirmed
    commander.update_hazard(CASE, HazardStatus.UNSAFE, [])
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert result.reason == "Existing plan requires replanning"
    assert result.plan is None
    assert len(commander.state.list_plans()) == 1


@pytest.mark.asyncio
async def test_different_patients_cannot_share_exclusive_rescue():
    commander = setup()
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location="ZONE-A"))
    first = await commander.coordinate_patient(CASE, PATIENT)
    assert first.confirmed
    second = await commander.coordinate_patient(CASE, "PAT-002")
    assert second.status == "blocked"
    assert len([p for p in commander.state.list_plans() if p.status == TaskStatus.CONFIRMED]) == 1
    rescue = commander.registry.get("RES-01")
    assert len(rescue.commitment_agent.active_commitments) == 1
    # Beds held by failed alternatives have been released.
    assert sum(len(commander.registry.get(i).commitment_agent.active_commitments)
               for i in ("HOSP-01", "HOSP-02")) == 1
