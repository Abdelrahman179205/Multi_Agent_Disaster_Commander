from uuid import uuid4

import pytest

from agents.rescue import RescueAgent
from common.enums import AgentStatus, AgentType, MessageType, TaskType
from common.messages import AgentMessage
from common.models import (HospitalProposal, RescueProposal, ResponsePlan,
                           RouteProposal, VehicleProposal)


def request(agent, *, message_type=MessageType.REQUEST_FOR_PROPOSALS, action=None,
            commitment_id=None, proposal_id=None, plan=None):
    payload = {"patient_priority": "critical", "pickup_location": "ZONE-A"}
    if action:
        payload.update(action=action, commitment_id=commitment_id,
                       plan_id=str(plan["plan_id"]) if plan else "PLAN-1",
                       proposal_id=proposal_id, plan=plan)
    return AgentMessage(
        conversation_id="CONV-1", case_id="CASE-1", patient_id="PAT-1",
        agent=AgentType.COMMANDER, agent_id="CMD-01", recipient=AgentType.RESCUE,
        recipient_id=agent.agent_id, message_type=message_type,
        task=TaskType.PATIENT_EXTRACTION, payload=payload)


def response_plan(proposal):
    shared = {k: proposal[k] for k in ("case_id", "patient_id", "conversation_id")}
    return ResponsePlan(
        **shared, rescue=RescueProposal.model_validate(proposal),
        vehicle=VehicleProposal(**shared, agent_id="AMB-01", available=True,
                                location="STATION-A", capacity=1),
        route=RouteProposal(**shared, agent_id="ROAD-01", vehicle_id="AMB-01",
                            hospital_id="HOSP-01", pickup_route=["STATION-A", "ZONE-A"],
                            transport_route=["ZONE-A", "HOSPITAL-A"],
                            pickup_eta=5, transport_eta=8),
        hospital=HospitalProposal(**shared, agent_id="HOSP-01", available_beds=1,
                                  suitable=True, location="HOSPITAL-A"),
    )


@pytest.mark.asyncio
async def test_rescue_proposal_and_commitment_are_idempotent():
    agent = RescueAgent("RES-01", extraction_eta=7)
    proposal_reply = await agent.handle_message(request(agent))
    assert proposal_reply.message_type == MessageType.PROPOSE
    proposal = RescueProposal.model_validate(proposal_reply.payload["proposal"])
    plan = response_plan(proposal.model_dump(mode="json"))
    assert proposal.ready and proposal.extraction_eta == 7

    cid = str(uuid4())
    commit = request(agent, message_type=MessageType.ACCEPT, action="commit",
                     commitment_id=cid, proposal_id=str(proposal.proposal_id),
                     plan=plan.model_dump(mode="json"))
    first = await agent.handle_message(commit)
    second = await agent.handle_message(commit)
    assert first.message_type == second.message_type == MessageType.ACCEPT
    assert len(agent.ledger) == 1
    assert agent.status == AgentStatus.AVAILABLE


@pytest.mark.asyncio
async def test_released_commitment_cannot_be_reactivated_and_unknown_release_tombstones():
    agent = RescueAgent("RES-01")
    proposal = (await agent.handle_message(request(agent))).payload["proposal"]
    plan = response_plan(proposal).model_dump(mode="json")
    cid = str(uuid4())
    commit = request(agent, message_type=MessageType.ACCEPT, action="commit",
                     commitment_id=cid, proposal_id=proposal["proposal_id"], plan=plan)
    assert (await agent.handle_message(commit)).message_type == MessageType.ACCEPT
    release = request(agent, message_type=MessageType.INFORM, action="release",
                      commitment_id=cid, proposal_id=proposal["proposal_id"], plan=plan)
    assert (await agent.handle_message(release)).message_type == MessageType.ACCEPT
    assert (await agent.handle_message(commit)).message_type == MessageType.REFUSE
    unknown_id = str(uuid4())
    unknown_release = request(agent, message_type=MessageType.INFORM, action="release",
                              commitment_id=unknown_id, proposal_id="not-issued")
    assert (await agent.handle_message(unknown_release)).message_type == MessageType.ACCEPT


@pytest.mark.asyncio
async def test_extraction_requires_commitment_safety_and_execution_authorization():
    agent = RescueAgent("RES-01")
    proposal = (await agent.handle_message(request(agent))).payload["proposal"]
    plan = response_plan(proposal).model_dump(mode="json")
    cid = str(uuid4())
    commit = request(agent, message_type=MessageType.ACCEPT, action="commit",
                     commitment_id=cid, proposal_id=proposal["proposal_id"], plan=plan)
    await agent.handle_message(commit)
    with pytest.raises(ValueError, match="unsafe"):
        agent.begin_extraction(cid, scene_is_safe=False, execution_authorized=True)
    with pytest.raises(ValueError, match="authorized"):
        agent.begin_extraction(cid, scene_is_safe=True, execution_authorized=False)
    agent.begin_extraction(cid, scene_is_safe=True, execution_authorized=True)
    assert agent.status == AgentStatus.BUSY
    agent.complete_extraction(cid)
    assert agent.status == AgentStatus.AVAILABLE
    assert not agent.ledger.active()


@pytest.mark.asyncio
async def test_rescue_reports_acceptance_progress_and_patient_readiness_to_commander():
    from tests.test_hospital_agent import CASE as case_id
    from tests.test_hospital_agent import CASE_PATIENT as patient_id
    from tests.test_hospital_agent import environment

    commander, _, _ = environment()
    commander.registry.unregister("RES-01")
    rescue = RescueAgent("RES-01", update_sink=commander.process_update)
    commander.register_agent(rescue)
    decision = await commander.coordinate_patient(case_id, patient_id)
    assert decision.confirmed, decision.reason
    commitment_id = str(next(c.commitment_id for c in commander.state.list_commitments(
        decision.plan.plan_id) if c.agent == AgentType.RESCUE))

    assert len(rescue.outbox) == 1
    await rescue.flush_updates()
    rescue.begin_extraction(commitment_id, scene_is_safe=True, execution_authorized=True)
    rescue.report_progress(commitment_id, 55)
    rescue.complete_extraction(commitment_id, patient_ready_for_transport=True)
    await rescue.flush_updates()

    patient = commander.state.get_patient(case_id, patient_id)
    assert patient.extracted and patient.ready_for_transport
    updates = commander.decision.updates.snapshot()["rescue_progress"]
    # The snapshot keeps the latest state per commitment; history is in the trace.
    assert len(updates) == 1
    assert updates[0]["phase"] == "completed" and updates[0]["progress"] == 100
    assert [event["details"]["phase"] for event in commander.trace.snapshot()
            if event["event_type"] == "rescue_status_updated"] == [
                "accepted", "in_progress", "in_progress", "completed"]
    assert any(event["event_type"] == "rescue_status_updated"
               for event in commander.trace.snapshot())


@pytest.mark.asyncio
async def test_rescue_failure_is_reported_and_triggers_replanning():
    from tests.test_hospital_agent import CASE as case_id
    from tests.test_hospital_agent import CASE_PATIENT as patient_id
    from tests.test_hospital_agent import environment

    commander, _, _ = environment()
    commander.registry.unregister("RES-01")
    rescue = RescueAgent("RES-01", update_sink=commander.process_update)
    commander.register_agent(rescue)
    decision = await commander.coordinate_patient(case_id, patient_id)
    assert decision.confirmed, decision.reason
    commitment_id = str(next(c.commitment_id for c in commander.state.list_commitments(
        decision.plan.plan_id) if c.agent == AgentType.RESCUE))
    await rescue.flush_updates()
    rescue.begin_extraction(commitment_id, scene_is_safe=True, execution_authorized=True)
    await rescue.flush_updates()
    rescue.fail_extraction(commitment_id, "Access route became blocked")
    results = await rescue.flush_updates()

    assert results and results[0][0].status == "blocked"
    assert rescue.status == AgentStatus.FAILED
    assert any(event["event_type"] == "failure" and "Rescue extraction failed" in event["description"]
               for event in commander.trace.snapshot())


@pytest.mark.asyncio
async def test_rescue_proposal_declines_unsupported_access_requirements():
    agent = RescueAgent("RES-01", access_capabilities={"standard"})
    message = request(agent).model_copy(update={
        "payload": {"patient_priority": "critical", "pickup_location": "ZONE-A",
                    "access_requirements": ["confined_space"]}})
    reply = await agent.handle_message(message)
    assert reply.payload["proposal"]["ready"] is False
    assert reply.payload["access_requirements_met"] is False
    assert reply.payload["constraints"] == ["unsupported_access:confined_space"]


async def real_world(patients=1):
    """The real agents of all five members around one Commander."""
    from agents.hospital.integration import Member4Integration
    from agents.incident_mitigation.integration import Member2Integration
    from agents.incident_mitigation.scenario import run_initial_mitigation
    from agents.member3_integration import Member3Integration
    from commander.core import Commander

    commander = Commander()
    member3 = Member3Integration.create(commander)
    member4 = Member4Integration.create(commander)
    member2 = Member2Integration.create(commander, guard=member3.guard)
    rescue = RescueAgent("RES-01", update_sink=commander.process_update)
    commander.register_agent(rescue)
    await run_initial_mitigation(member2, patients=patients)
    return commander, rescue, member2, member4


async def committed(commander, rescue, patient_id="PAT-001"):
    decision = await commander.coordinate_patient("CASE-001", patient_id)
    assert decision.confirmed, decision.reason
    await rescue.flush_updates()
    commitment_id = str(next(c.commitment_id for c in commander.state.list_commitments(
        decision.plan.plan_id) if c.agent == AgentType.RESCUE))
    return decision, commitment_id


@pytest.mark.asyncio
async def test_hospital_full_during_extraction_does_not_lose_the_completion():
    commander, rescue, _, member4 = await real_world()
    decision, cid = await committed(commander, rescue)
    rescue.begin_extraction(cid, scene_is_safe=True, execution_authorized=True)
    member4.hospital(decision.plan.hospital.agent_id).mark_full()
    await member4.flush()
    await rescue.flush_updates()
    rescue.complete_extraction(cid)
    await rescue.flush_updates()

    assert not rescue.outbox and not rescue.rejected_updates
    assert commander.state.get_patient("CASE-001", "PAT-001").extracted


@pytest.mark.asyncio
async def test_unsafe_scene_blocks_completion_and_team_can_recover():
    from agents.incident_mitigation.scenario import secondary_gas_leak

    commander, rescue, member2, _ = await real_world()
    _, cid = await committed(commander, rescue)
    rescue.begin_extraction(cid, scene_is_safe=True, execution_authorized=True)
    await rescue.flush_updates()
    await secondary_gas_leak(member2)
    rescue.report_progress(cid, 60)
    await rescue.flush_updates()
    assert rescue.rejected_updates and not rescue.outbox

    rescue.fail_extraction(cid, "Withdrawn: gas leak")
    await rescue.flush_updates()
    assert commander.registry.get("RES-01").status == AgentStatus.FAILED
    assert not commander.state.get_patient("CASE-001", "PAT-001").extracted


@pytest.mark.asyncio
async def test_failed_team_is_restored_and_can_be_assigned_again():
    commander, rescue, _, _ = await real_world()
    _, cid = await committed(commander, rescue)
    rescue.begin_extraction(cid, scene_is_safe=True, execution_authorized=True)
    await rescue.flush_updates()
    rescue.fail_extraction(cid, "Equipment fault")
    await rescue.flush_updates()

    rescue.restore_service()
    await rescue.flush_updates()
    result = await commander.replan_patient("CASE-001", "PAT-001")
    assert result.status == "replanned", result.reason


@pytest.mark.asyncio
async def test_one_team_can_serve_a_second_patient_after_the_first():
    commander, rescue, _, _ = await real_world(patients=2)
    _, cid = await committed(commander, rescue)
    assert not (await commander.coordinate_patient("CASE-001", "PAT-002")).confirmed
    rescue.begin_extraction(cid, scene_is_safe=True, execution_authorized=True)
    rescue.complete_extraction(cid)
    await rescue.flush_updates()
    await committed(commander, rescue, "PAT-002")


@pytest.mark.parametrize("eta", [float("nan"), float("inf"), -1, True])
def test_invalid_extraction_eta_is_rejected(eta):
    with pytest.raises(ValueError):
        RescueAgent("RES-01", extraction_eta=eta)
