import json

import pytest

from common.enums import AgentType, AgentStatus, HazardStatus, MessageType, TaskType, TaskStatus
from common.messages import AgentMessage
from commander.updates import InvalidUpdateError
from commander.trace import EventType
from tests.test_decision import setup, CASE, PATIENT
from tests.test_communication_integration import IntegratedMockAgent


def update(commander, agent_id, action, *, plan=None, **payload):
    agent = commander.registry.get(agent_id)
    return AgentMessage(
        case_id=CASE, patient_id=plan.patient_id if plan else None,
        conversation_id=plan.conversation_id if plan else "UPDATE-001",
        agent=agent.agent_type, agent_id=agent_id,
        recipient=AgentType.COMMANDER, recipient_id=commander.agent_id,
        message_type=MessageType.STATUS_UPDATE,
        task=commander.decision.updates.ROLE_TASKS[agent.agent_type],
        payload={"action": action, **payload},
    )


async def prepare():
    commander = setup()
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    return commander, result.plan


def close_pickup(commander, plan):
    a, b = plan.route.pickup_route[:2]
    return update(commander, "ROAD-01", "road_closed", origin=a, destination=b)


def assert_released(commander, plan):
    assert commander.state.get_plan(plan.plan_id).status == TaskStatus.FAILED
    assert all(c.status in {"released", "refused"}
               for c in commander.state.list_commitments(plan.plan_id))


@pytest.mark.asyncio
async def test_road_closure_replans_and_rejects_stale_routes():
    commander, old = await prepare()
    results = await commander.process_update(close_pickup(commander, old))
    assert len(results) == 1
    result = results[0]
    assert result.status == "replanned"
    assert result.old_plan_id == old.plan_id
    assert result.plan.plan_id != old.plan_id
    assert result.plan.vehicle.agent_id == "AMB-02"
    assert result.plan.conversation_id != old.conversation_id
    assert result.elapsed_seconds >= 0
    assert_released(commander, old)
    assert commander.state.has_full_commitment_bundle(result.plan.plan_id)
    assert not commander.decision.updates.violations(result.plan)
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    completed = commander.trace.list_events(event_type=EventType.REPLANNING_COMPLETED)
    assert completed[-1].details["new_plan_id"] == str(result.plan.plan_id)
    assert completed[-1].details["elapsed_seconds"] >= 0
    json.dumps(commander.decision.updates.snapshot())


@pytest.mark.asyncio
async def test_unrelated_road_closure_does_not_replan():
    commander, old = await prepare()
    result = await commander.process_update(update(commander, "ROAD-01", "road_closed",
                                                   origin="OTHER-A", destination="OTHER-B"))
    assert result == []
    repeated = await commander.coordinate_patient(CASE, PATIENT)
    assert repeated.reused and repeated.plan.plan_id == old.plan_id


@pytest.mark.asyncio
async def test_closure_before_initial_planning_is_enforced():
    commander = setup()
    first = await commander.decision.negotiator.negotiate(CASE, PATIENT)
    route = next(r for r in first.route_proposals if r.vehicle_id == "AMB-01")
    a, b = route.pickup_route[:2]
    assert await commander.process_update(update(commander, "ROAD-01", "road_closed",
                                                 origin=a, destination=b)) == []
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed and result.plan.vehicle.agent_id == "AMB-02"
    assert not commander.decision.updates.violations(result.plan)


@pytest.mark.asyncio
async def test_hospital_revocation_replans_to_other_hospital():
    commander, old = await prepare()
    hospital = commander.registry.get(old.hospital.agent_id)
    reservation = next(c.reservation_id for c in commander.state.list_commitments(old.plan_id)
                       if c.agent_id == hospital.agent_id)
    # Mock hospital has withdrawn the old bed and has no new capacity.
    hospital.offer_agent.mode = "full"
    result, = await commander.process_update(update(commander, hospital.agent_id,
                                                    "reservation_revoked", plan=old,
                                                    reservation_id=reservation))
    assert result.status == "replanned"
    assert result.plan.hospital.agent_id == "HOSP-02"
    assert_released(commander, old)


@pytest.mark.asyncio
async def test_agent_failure_replans_to_other_ambulance():
    commander, old = await prepare()
    result, = await commander.process_update(update(commander, old.vehicle.agent_id,
                                                    "agent_status", status="failed"))
    assert result.status == "replanned"
    assert result.plan.vehicle.agent_id == "AMB-02"
    assert commander.registry.get(old.vehicle.agent_id).status == AgentStatus.FAILED
    assert_released(commander, old)


@pytest.mark.asyncio
async def test_hazard_blocks_until_clearance_and_explicit_retry():
    commander, old = await prepare()
    commander.register_agent(IntegratedMockAgent("MIT-01", AgentType.INCIDENT_MITIGATION))
    result, = await commander.process_update(update(commander, "MIT-01", "hazard_changed",
                                                   hazard_status="unsafe", safe_zones=[]))
    assert result.status == "blocked"
    assert_released(commander, old)
    assert not commander.is_safe_access(CASE, "ZONE-A")
    assert await commander.process_update(update(commander, "MIT-01", "hazard_changed",
                                                  hazard_status="safe", safe_zones=["ZONE-A"])) == []
    retry = await commander.replan_patient(CASE, PATIENT)
    assert retry.status == "replanned"
    assert retry.plan.plan_id != old.plan_id


@pytest.mark.asyncio
async def test_failed_release_blocks_then_recovers():
    commander, old = await prepare()
    ambulance = commander.registry.get(old.vehicle.agent_id)
    ambulance.commitment_agent.mode = "release_refused"
    result, = await commander.process_update(close_pickup(commander, old))
    assert result.status == "recovery_required"
    assert result.unresolved_commitments
    assert len(commander.state.list_plans()) == 1
    assert commander.decision.commitments.is_quarantined(ambulance.agent_id)
    ambulance.commitment_agent.mode = "valid"
    retry = await commander.replan_patient(CASE, PATIENT)
    assert retry.status == "replanned"
    assert retry.plan.vehicle.agent_id == "AMB-02"
    assert_released(commander, old)


@pytest.mark.asyncio
async def test_all_routes_closed_blocks_replacement_then_reopening():
    commander, old = await prepare()
    other = next(r for r in commander.state.list_proposals(conversation_id=old.conversation_id)
                 if hasattr(r, "vehicle_id") and r.vehicle_id == "AMB-02")
    a, b = other.pickup_route[:2]
    assert await commander.process_update(update(commander, "ROAD-01", "road_closed",
                                                 origin=a, destination=b)) == []
    result, = await commander.process_update(close_pickup(commander, old))
    assert result.status == "blocked"
    assert_released(commander, old)
    assert not any(p.status == TaskStatus.CONFIRMED for p in commander.state.list_plans())
    assert await commander.process_update(update(commander, "ROAD-01", "road_opened",
                                                 origin=a, destination=b)) == []
    retry = await commander.replan_patient(CASE, PATIENT)
    assert retry.status == "replanned"
    assert retry.plan.vehicle.agent_id == "AMB-02"


@pytest.mark.asyncio
async def test_duplicate_update_is_idempotent_and_conflict_rejected():
    commander, old = await prepare()
    message = close_pickup(commander, old)
    result, = await commander.process_update(message)
    assert result.status == "replanned"
    assert await commander.process_update(message) == []
    altered = message.model_copy(deep=True)
    altered.payload["action"] = "road_opened"
    with pytest.raises(InvalidUpdateError):
        await commander.process_update(altered)
    assert len(commander.state.list_plans()) == 2
    assert len(commander.decision.updates.closed_segments) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["wrong_sender", "wrong_recipient", "wrong_role", "bad_payload", "unknown_reservation"])
async def test_invalid_updates_rejected(kind):
    commander, old = await prepare()
    message = close_pickup(commander, old)
    if kind == "wrong_sender":
        message.agent_id = "UNKNOWN"
    elif kind == "wrong_recipient":
        message.recipient_id = "OTHER"
    elif kind == "wrong_role":
        message = update(commander, "HOSP-01", "road_closed", origin="A", destination="B")
    elif kind == "bad_payload":
        message.payload["origin"] = 5
    else:
        message = update(commander, "HOSP-01", "reservation_revoked", plan=old,
                         reservation_id="NONEXISTENT")
    with pytest.raises(InvalidUpdateError):
        await commander.process_update(message)
    assert commander.decision.updates.closed_segments == set()
    assert commander.decision.updates.revoked_reservations == set()
    assert commander.state.get_plan(old.plan_id).status == TaskStatus.CONFIRMED
    assert commander.trace.list_events(event_type=EventType.MESSAGE_REJECTED)


@pytest.mark.asyncio
async def test_extracted_patient_requires_manual_recovery():
    commander, old = await prepare()
    commander.update_patient(CASE, PATIENT, extracted=True, ready_for_transport=True)
    result, = await commander.process_update(close_pickup(commander, old))
    assert result.status == "manual_required"
    assert commander.state.has_full_commitment_bundle(old.plan_id)
    assert (await commander.coordinate_patient(CASE, PATIENT)).status == "blocked"
    assert len(commander.state.list_plans()) == 1


@pytest.mark.asyncio
async def test_healthy_explicit_replan_keeps_existing_plan():
    commander, old = await prepare()
    result = await commander.replan_patient(CASE, PATIENT)
    assert result.status == "unchanged"
    assert result.plan.plan_id == old.plan_id
    assert len(commander.state.list_plans()) == 1
