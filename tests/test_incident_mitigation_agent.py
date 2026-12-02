"""Member 2: Incident and Mitigation Agent.

Unit tests for the scene model and message handling, plus integration with
the real Commander and Member 3's real ambulances and road agent. Rescue
and hospital agents are still the shared mocks (owners: Members 4 and 5).
"""

import json
from uuid import uuid4

import pytest

from common.enums import AgentStatus, AgentType, HazardStatus, MessageType, TaskStatus, TaskType
from common.messages import AgentMessage
from common.models import Incident, Patient
from commander.core import Commander
from commander.trace import EventType

from agents.flush_guard import FlushRefusedError
from agents.incident_mitigation import (
    HazardType,
    IncidentMitigationAgent,
    Member2Integration,
    MitigationState,
    SceneError,
)
from agents.incident_mitigation import scenario
from agents.member3_integration import Member3Integration
from tests.test_communication_integration import IntegratedMockAgent

CASE, PATIENT, ZONE = "CASE-001", "PAT-001", "ZONE-A"


def incident(**overrides) -> Incident:
    return Incident(**{"case_id": CASE, "description": "Collapsed building", "location": ZONE,
                       "patients": [Patient(patient_id=PATIENT, priority="critical",
                                            location=ZONE)], **overrides})


def agent_with_incident() -> IncidentMitigationAgent:
    agent = IncidentMitigationAgent()
    agent.open_incident(incident())
    return agent


def hazard_updates(agent):
    return [(m.payload["hazard_status"], m.payload["safe_zones"]) for m in agent.outbox
            if m.payload["action"] == "hazard_changed"]


def request(agent, message_type=MessageType.INFORM, task=TaskType.INCIDENT_ASSESSMENT,
            **fields) -> AgentMessage:
    return AgentMessage(**{"case_id": CASE, "conversation_id": "CONV-1",
                           "agent": AgentType.COMMANDER, "agent_id": "CMD-01",
                           "recipient": agent.agent_type, "recipient_id": agent.agent_id,
                           "message_type": message_type, "task": task, **fields})


# ==================================================
# Scene model: changing conditions
# ==================================================

def test_new_scene_is_unsafe_and_publishes_nothing():
    agent = agent_with_incident()
    scene = agent.scene(CASE)
    assert scene.hazard_status() == HazardStatus.UNSAFE
    assert scene.safe_zones() == []
    assert "scene_not_assessed" in scene.access_constraints()
    assert agent.outbox == []          # Commander already knows a new incident is unsafe


def test_unsafe_mitigating_safe_sequence():
    agent = agent_with_incident()
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    agent.start_mitigation(CASE, gas.hazard_id)
    agent.complete_mitigation(CASE, gas.hazard_id)
    agent.clear_zone(CASE, ZONE)
    assert hazard_updates(agent) == [("mitigating", []), ("safe", []), ("safe", [ZONE])]
    assert agent.scene(CASE).is_safe_access(ZONE)


def test_one_unmitigated_hazard_keeps_scene_unsafe():
    agent = agent_with_incident()
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    fire = agent.report_hazard(CASE, HazardType.FIRE, ["ZONE-B"])
    agent.start_mitigation(CASE, gas.hazard_id)
    assert agent.scene(CASE).hazard_status() == HazardStatus.UNSAFE
    agent.start_mitigation(CASE, fire.hazard_id)
    assert agent.scene(CASE).hazard_status() == HazardStatus.MITIGATING


def test_zone_with_active_hazard_cannot_be_cleared():
    agent = agent_with_incident()
    agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    with pytest.raises(SceneError):
        agent.clear_zone(CASE, ZONE)


def test_escalation_revokes_clearance():
    agent = agent_with_incident()
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    agent.complete_mitigation(CASE, gas.hazard_id)
    agent.clear_zone(CASE, ZONE)
    agent.escalate_hazard(CASE, gas.hazard_id, severity="critical")
    assert agent.scene(CASE).hazard_status() == HazardStatus.UNSAFE
    assert ZONE not in agent.scene(CASE).cleared_zones
    assert hazard_updates(agent)[-1] == ("unsafe", [])
    # Neutralising the hazard again is not enough: the zone needs a new inspection.
    agent.complete_mitigation(CASE, gas.hazard_id)
    assert agent.scene(CASE).safe_zones() == []


def test_new_hazard_in_cleared_zone_revokes_it():
    agent = agent_with_incident()
    agent.clear_zone(CASE, ZONE)
    assert agent.scene(CASE).safe_zones() == [ZONE]
    agent.report_hazard(CASE, HazardType.STRUCTURAL_COLLAPSE, [ZONE])
    assert hazard_updates(agent)[-1] == ("unsafe", [])


def test_blocked_entry_routes_remove_zone_until_reopened():
    agent = agent_with_incident()
    agent.add_entry_route(CASE, "ENTRY-1", ZONE)
    agent.add_entry_route(CASE, "ENTRY-2", ZONE)
    agent.clear_zone(CASE, ZONE)
    agent.block_entry_route(CASE, "ENTRY-1", reason="debris")
    assert agent.scene(CASE).safe_zones() == [ZONE]          # ENTRY-2 still open
    agent.block_entry_route(CASE, "ENTRY-2", reason="debris")
    assert agent.scene(CASE).safe_zones() == []
    assert "no_open_entry_route:ZONE-A" in agent.scene(CASE).access_constraints(ZONE)
    agent.open_entry_route(CASE, "ENTRY-2")
    assert hazard_updates(agent) == [("safe", [ZONE]), ("safe", []), ("safe", [ZONE])]


def test_victim_reports_do_not_change_safety():
    agent = agent_with_incident()
    agent.add_victim_report(CASE, ZONE, victim_count=3, priority="high")
    assert agent.scene(CASE).victim_count() == 3
    assert agent.outbox == []


def test_unchanged_conditions_do_not_publish_duplicates():
    agent = agent_with_incident()
    a = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    agent.report_hazard(CASE, HazardType.FIRE, [ZONE])                # still unsafe
    agent.start_mitigation(CASE, a.hazard_id)                         # still unsafe (fire)
    assert agent.outbox == []


def test_invalid_scene_changes_are_rejected():
    agent = agent_with_incident()
    with pytest.raises(SceneError):
        agent.report_hazard("CASE-404", HazardType.GAS_LEAK, [ZONE])
    with pytest.raises(SceneError):
        agent.start_mitigation(CASE, "HAZ-404")
    with pytest.raises(ValueError):
        agent.report_hazard(CASE, HazardType.GAS_LEAK, [])
    with pytest.raises(SceneError):
        agent.open_incident(incident())
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE], hazard_id="HAZ-1")
    with pytest.raises(SceneError):
        agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE], hazard_id="HAZ-1")
    agent.complete_mitigation(CASE, gas.hazard_id)
    with pytest.raises(SceneError):
        agent.start_mitigation(CASE, gas.hazard_id)
    assert gas.state == MitigationState.NEUTRALISED


def test_published_updates_follow_the_contract():
    agent = agent_with_incident()
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    agent.complete_mitigation(CASE, gas.hazard_id)
    agent.clear_zone(CASE, ZONE)
    for message in agent.outbox:
        assert message.message_type == MessageType.STATUS_UPDATE
        assert message.task == TaskType.HAZARD_MITIGATION
        assert message.recipient == AgentType.COMMANDER and message.in_reply_to is None
        assert set(message.payload) == {"action", "hazard_status", "safe_zones"}
        assert message.status == HazardStatus(message.payload["hazard_status"])
    assert len({m.conversation_id for m in agent.outbox}) == len(agent.outbox)


# ==================================================
# Answering requests
# ==================================================

@pytest.mark.asyncio
async def test_inform_returns_assessment_for_patient_zone():
    agent = agent_with_incident()
    agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE], hazard_id="HAZ-1")
    message = request(agent, patient_id=PATIENT)
    reply = await agent.handle_message(message)
    assert reply.message_type == MessageType.STATUS_UPDATE
    assert reply.in_reply_to == message.message_id
    assert reply.conversation_id == message.conversation_id
    assert reply.status == HazardStatus.UNSAFE
    assessment = reply.payload["assessment"]
    assert assessment["safe_access"] is False
    assert "hazard_active:gas_leak:HAZ-1" in assessment["constraints"]
    json.dumps(reply.model_dump(mode="json"))


@pytest.mark.asyncio
async def test_rfp_returns_propose_with_safe_access():
    agent = agent_with_incident()
    agent.clear_zone(CASE, ZONE)
    reply = await agent.handle_message(request(
        agent, MessageType.REQUEST_FOR_PROPOSALS, TaskType.HAZARD_MITIGATION,
        payload={"zone": ZONE}))
    assert reply.message_type == MessageType.PROPOSE
    assert reply.payload["assessment"]["safe_access"] is True
    assert reply.payload["assessment"]["constraints"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("fields, reason", [
    ({"task": TaskType.PATIENT_TRANSPORT}, "Unsupported task"),
    ({"case_id": "CASE-404"}, "Unknown incident"),
    ({"patient_id": "PAT-404"}, "Unknown patient"),
    ({"payload": {"zone": 5}}, "zone must be"),
])
async def test_bad_requests_are_refused(fields, reason):
    agent = agent_with_incident()
    reply = await agent.handle_message(request(agent, **fields))
    assert reply.message_type == MessageType.REFUSE
    assert reason in reply.payload["reason"]


@pytest.mark.asyncio
async def test_commitments_refused_and_release_is_harmless():
    agent = agent_with_incident()
    ids = {"commitment_id": str(uuid4()), "plan_id": str(uuid4()), "proposal_id": str(uuid4())}
    commit = await agent.handle_message(request(agent, MessageType.ACCEPT,
                                                payload={"action": "commit", **ids}))
    assert commit.message_type == MessageType.REFUSE
    for _ in range(2):
        release = await agent.handle_message(request(agent, MessageType.INFORM,
                                                     payload={"action": "release", **ids}))
        assert release.message_type == MessageType.ACCEPT
        assert release.payload == {"action": "release", **ids}


@pytest.mark.asyncio
async def test_wrong_recipient_raises():
    agent = agent_with_incident()
    with pytest.raises(ValueError):
        await agent.handle_message(request(agent, recipient_id="MIT-99"))


@pytest.mark.asyncio
async def test_unavailable_agent_reports_failure():
    agent = agent_with_incident()
    agent.report_agent_status(CASE, AgentStatus.UNAVAILABLE)
    reply = await agent.handle_message(request(agent))
    assert reply.message_type == MessageType.FAILURE
    assert agent.outbox[-1].payload == {"action": "agent_status", "status": "unavailable"}


# ==================================================
# Integration with the real Commander
# ==================================================

def environment():
    """Real Commander, MIT-01, AMB-01/02 and ROAD-01; mock rescue and hospitals."""
    commander = Commander()
    member3 = Member3Integration.create(commander)
    member2 = Member2Integration.create(commander, guard=member3.guard)
    commander.register_agent(IntegratedMockAgent("RES-01", AgentType.RESCUE))
    for hospital in ("HOSP-01", "HOSP-02"):
        commander.register_agent(IntegratedMockAgent(hospital, AgentType.HOSPITAL))
    return commander, member2, member3


@pytest.mark.asyncio
async def test_commander_blocks_rescue_until_mitigation_clears_zone():
    commander, member2, _ = environment()
    member2.open_incident(incident())
    agent = member2.agent
    gas = agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    await member2.flush()

    blocked = await commander.coordinate_patient(CASE, PATIENT)
    assert not blocked.confirmed
    assert not commander.is_safe_access(CASE, ZONE)

    agent.start_mitigation(CASE, gas.hazard_id)
    agent.complete_mitigation(CASE, gas.hazard_id)
    agent.clear_zone(CASE, ZONE)
    await member2.flush()
    assert agent.outbox == [] and agent.rejected_updates == []
    assert commander.is_safe_access(CASE, ZONE)

    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed, result.reason


@pytest.mark.asyncio
async def test_demo_scenario_and_secondary_leak_replanning():
    commander, member2, _ = environment()
    await scenario.run_initial_mitigation(member2)
    hazard_events = commander.trace.list_events(event_type=EventType.HAZARD_UPDATED)
    assert [e.details["hazard_status"] for e in hazard_events] == ["mitigating", "safe", "safe"]
    assert hazard_events[-1].details["safe_zones"] == [ZONE]

    first = await commander.coordinate_patient(scenario.CASE_ID, PATIENT)
    assert first.confirmed, first.reason

    # Disruption: gas leak returns -> plan invalidated, replacement blocked.
    results = await scenario.secondary_gas_leak(member2)
    (outcome,) = [r for batch in results for r in batch]
    assert outcome.status == "blocked"
    assert commander.state.get_plan(first.plan.plan_id).status == TaskStatus.FAILED
    assert not commander.is_safe_access(CASE, ZONE)

    # Mitigation again, re-inspection, then explicit retry succeeds.
    agent = member2.agent
    agent.start_mitigation(CASE, scenario.GAS_LEAK_ID)
    agent.complete_mitigation(CASE, scenario.GAS_LEAK_ID)
    agent.clear_zone(CASE, ZONE)
    await member2.flush()
    retry = await commander.replan_patient(CASE, PATIENT)
    assert retry.status == "replanned"
    assert retry.plan.plan_id != first.plan.plan_id
    json.dumps(commander.snapshot())
    json.dumps(member2.snapshot())


@pytest.mark.asyncio
async def test_blocked_entry_route_invalidates_confirmed_plan():
    commander, member2, _ = environment()
    await scenario.run_initial_mitigation(member2)
    first = await commander.coordinate_patient(CASE, PATIENT)
    assert first.confirmed
    member2.agent.block_entry_route(CASE, scenario.ENTRY_ROUTE_ID, reason="secondary collapse")
    (outcome,) = [r for batch in await member2.flush() for r in batch]
    assert outcome.status == "blocked"
    assert commander.state.get_plan(first.plan.plan_id).status == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_commander_answers_are_routed_through_the_router():
    commander, member2, _ = environment()
    await scenario.run_initial_mitigation(member2)
    message = AgentMessage(case_id=CASE, conversation_id="ASSESS-1",
                           agent=AgentType.COMMANDER, agent_id=commander.agent_id,
                           recipient=AgentType.INCIDENT_MITIGATION, recipient_id="MIT-01",
                           message_type=MessageType.INFORM, task=TaskType.INCIDENT_ASSESSMENT,
                           patient_id=PATIENT)
    reply = await commander.router.send(message)
    assert reply.message_type == MessageType.STATUS_UPDATE
    assert reply.payload["assessment"]["safe_access"] is True


@pytest.mark.asyncio
async def test_flush_refused_inside_handle_message():
    _, member2, _ = environment()
    member2.open_incident(incident())
    agent = member2.agent
    agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    agent.complete_mitigation(CASE, agent.scene(CASE).active_hazards()[0].hazard_id)
    agent._handling, agent._handling_tasks = 1, []           # simulate "inside handle_message"
    with pytest.raises(FlushRefusedError):
        await member2.flush()
    agent._handling = 0
    assert len(agent.outbox) == 1                              # update kept, not lost
    await member2.flush()
    assert agent.outbox == []


@pytest.mark.asyncio
async def test_commander_rejection_does_not_block_queue():
    commander, member2, _ = environment()
    member2.open_incident(incident())
    agent = member2.agent
    agent.clear_zone(CASE, ZONE)
    agent.outbox[0].payload["safe_zones"] = [ZONE, ZONE]          # corrupt: duplicate zones
    agent.report_hazard(CASE, HazardType.GAS_LEAK, [ZONE])
    await member2.flush()
    assert agent.outbox == []
    assert len(agent.rejected_updates) == 1
    assert commander.state.get_incident(CASE).hazard_status == HazardStatus.UNSAFE


def test_duplicate_registration_rejected():
    commander, _, _ = environment()
    with pytest.raises(ValueError):
        Member2Integration.create(commander)
