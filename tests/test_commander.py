import json

import pytest

from common.base_agent import BaseAgent
from common.enums import (
    AgentType,
    AgentStatus,
    MessageType,
    HazardStatus,
    TaskType,
    TaskStatus,
)
from common.models import Incident, Patient, Commitment
from common.messages import AgentMessage

from commander.registry import AgentRegistry
from commander.state import OperationalState
from commander.task_manager import TaskManager
from commander.trace import EventTrace, EventType
from commander.core import Commander

from tests.test_common import make_response_plan


# ==================================================
# Test helpers
# ==================================================

class MockAgent(BaseAgent):

    async def handle_message(self, message):

        return self.create_reply(
            request=message,
            message_type=MessageType.REFUSE,
        )


def make_incident():

    return Incident(
        case_id="CASE-001",
        description="Building collapse with gas leak",
        location="ZONE-A",
        patients=[
            Patient(
                patient_id="PAT-001",
                priority="critical",
                location="ZONE-A",
            )
        ],
    )


@pytest.fixture
def state():

    state = OperationalState()
    state.add_incident(make_incident())

    return state


@pytest.fixture
def commander():

    commander = Commander()

    commander.register_agent(
        MockAgent("AMB-01", AgentType.EMERGENCY_VEHICLE)
    )

    commander.register_agent(
        MockAgent("AMB-02", AgentType.EMERGENCY_VEHICLE)
    )

    commander.register_agent(
        MockAgent("HOSP-01", AgentType.HOSPITAL)
    )

    commander.add_incident(make_incident())

    return commander


# ==================================================
# Agent Registry Tests
# ==================================================

def test_registry_filtering():

    registry = AgentRegistry()

    registry.register(
        MockAgent("AMB-01", AgentType.EMERGENCY_VEHICLE)
    )

    registry.register(
        MockAgent("AMB-02", AgentType.EMERGENCY_VEHICLE)
    )

    registry.register(
        MockAgent("HOSP-01", AgentType.HOSPITAL)
    )

    assert len(registry) == 3

    registry.update_status(
        "AMB-01", AgentStatus.BUSY
    )

    available = registry.available_agents(
        AgentType.EMERGENCY_VEHICLE
    )

    assert len(available) == 1
    assert available[0].agent_id == "AMB-02"


def test_registry_duplicate_agent():

    registry = AgentRegistry()

    registry.register(
        MockAgent("AMB-01", AgentType.EMERGENCY_VEHICLE)
    )

    with pytest.raises(ValueError):

        registry.register(
            MockAgent("AMB-01", AgentType.EMERGENCY_VEHICLE)
        )


def test_registry_invalid_agent_object():

    registry = AgentRegistry()

    with pytest.raises(TypeError):
        registry.register(object())


def test_registry_rejects_commander():

    registry = AgentRegistry()

    with pytest.raises(ValueError):

        registry.register(
            MockAgent("CMD-01", AgentType.COMMANDER)
        )


def test_registry_removal():

    registry = AgentRegistry()

    registry.register(
        MockAgent("RES-01", AgentType.RESCUE)
    )

    removed = registry.unregister("RES-01")

    assert removed.agent_id == "RES-01"
    assert len(registry) == 0
    assert not registry.exists("RES-01")

    with pytest.raises(KeyError):
        registry.get("RES-01")

    with pytest.raises(KeyError):
        registry.unregister("RES-01")


# ==================================================
# Operational State Tests
# ==================================================

def test_hazard_and_safe_zones(state):

    assert not state.is_safe_access(
        "CASE-001", "ZONE-A"
    )

    state.update_hazard(
        "CASE-001",
        HazardStatus.SAFE,
        ["ZONE-A"],
    )

    assert state.is_safe_access(
        "CASE-001", "ZONE-A"
    )

    assert not state.is_safe_access(
        "CASE-001", "ZONE-B"
    )

    state.update_hazard(
        "CASE-001",
        HazardStatus.UNSAFE,
        ["ZONE-A"],
    )

    assert not state.is_safe_access(
        "CASE-001", "ZONE-A"
    )

    assert state.get_incident(
        "CASE-001"
    ).safe_zones == []


def test_patient_lifecycle(state):

    with pytest.raises(ValueError):

        state.update_patient(
            "CASE-001",
            "PAT-001",
            ready_for_transport=True,
        )

    assert not state.get_patient(
        "CASE-001", "PAT-001"
    ).ready_for_transport

    state.update_patient(
        "CASE-001",
        "PAT-001",
        extracted=True,
    )

    state.update_patient(
        "CASE-001",
        "PAT-001",
        ready_for_transport=True,
    )

    state.update_patient(
        "CASE-001",
        "PAT-001",
        delivered=True,
    )

    assert state.get_patient(
        "CASE-001", "PAT-001"
    ).delivered


def test_duplicate_incident_and_patient(state):

    with pytest.raises(ValueError):
        state.add_incident(make_incident())

    with pytest.raises(ValueError):

        state.add_patient(
            "CASE-001",
            Patient(
                patient_id="PAT-001",
                priority="high",
                location="ZONE-A",
            ),
        )


def test_operational_state_isolation(state):

    incident = state.get_incident("CASE-001")

    incident.description = "External modification"
    incident.patients[0].delivered = True

    stored = state.get_incident("CASE-001")

    assert stored.description == (
        "Building collapse with gas leak"
    )

    assert stored.patients[0].delivered is False


def test_plan_and_commitment_storage(state):

    plan = make_response_plan()

    for proposal in (
        plan.rescue,
        plan.vehicle,
        plan.route,
        plan.hospital,
    ):
        state.add_proposal(proposal)

    state.add_plan(plan)

    commitment = Commitment(
        plan_id=plan.plan_id,
        proposal_id=plan.hospital.proposal_id,
        agent=AgentType.HOSPITAL,
        agent_id="HOSP-01",
        task=TaskType.HOSPITAL_RESERVATION,
    )

    state.add_commitment(commitment)

    assert len(state.list_proposals()) == 4
    assert len(state.list_plans()) == 1

    assert len(
        state.list_commitments(plan.plan_id)
    ) == 1

    assert state.get_plan(
        plan.plan_id
    ).estimated_total_eta == 18

    with pytest.raises(ValueError):
        state.add_proposal(plan.hospital)

    with pytest.raises(ValueError):
        state.add_commitment(commitment)

    json.dumps(state.snapshot())


def test_modified_proposal_rejected(state):

    plan = make_response_plan()

    for proposal in (
        plan.rescue,
        plan.vehicle,
        plan.route,
        plan.hospital,
    ):
        state.add_proposal(proposal)

    plan.hospital.available_beds = 99

    with pytest.raises(ValueError):
        state.add_plan(plan)

    assert len(state.list_plans()) == 0


# ==================================================
# Task Manager Tests
# ==================================================

def test_normal_task_lifecycle():

    manager = TaskManager()

    task = manager.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    task_id = task.task_id

    assert task.status == TaskStatus.PENDING

    manager.start_negotiation(task_id)
    manager.assign_task(task_id, "AMB-01")
    manager.confirm_task(task_id)
    manager.start_task(task_id)
    manager.complete_task(task_id)

    assert manager.get_task(
        task_id
    ).status == TaskStatus.COMPLETED

    assert len(
        manager.list_tasks(status=TaskStatus.COMPLETED)
    ) == 1


def test_invalid_task_transitions():

    manager = TaskManager()

    task = manager.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    with pytest.raises(ValueError):
        manager.complete_task(task.task_id)

    manager.start_negotiation(task.task_id)

    with pytest.raises(ValueError):
        manager.assign_task(task.task_id, " ")

    with pytest.raises(ValueError):
        manager.confirm_task(task.task_id)

    assert manager.get_task(
        task.task_id
    ).status == TaskStatus.NEGOTIATING


def test_task_failure_and_replanning():

    manager = TaskManager()

    task = manager.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    task_id = task.task_id

    manager.start_negotiation(task_id)
    manager.assign_task(task_id, "AMB-01")
    manager.confirm_task(task_id)
    manager.start_task(task_id)
    manager.fail_task(task_id)

    replanned = manager.replan_task(task_id)

    assert replanned.status == TaskStatus.REPLANNING
    assert replanned.assigned_agent_id is None

    manager.start_negotiation(task_id)
    manager.assign_task(task_id, "AMB-02")
    manager.confirm_task(task_id)
    manager.start_task(task_id)
    manager.complete_task(task_id)

    completed = manager.get_task(task_id)

    assert completed.status == TaskStatus.COMPLETED
    assert completed.assigned_agent_id == "AMB-02"

    with pytest.raises(ValueError):
        manager.replan_task(task_id)


def test_task_state_isolation():

    manager = TaskManager()

    task = manager.create_task(
        "CASE-001",
        TaskType.HAZARD_MITIGATION,
    )

    task.status = TaskStatus.COMPLETED

    assert manager.get_task(
        task.task_id
    ).status == TaskStatus.PENDING

    json.dumps(manager.snapshot())


# ==================================================
# Event Trace Tests
# ==================================================

def test_trace_order_and_filtering():

    trace = EventTrace()

    first = trace.record(
        EventType.INCIDENT_CREATED,
        "Incident reported",
        case_id="CASE-001",
    )

    second = trace.record(
        EventType.HAZARD_UPDATED,
        "Scene declared safe",
        case_id="CASE-001",
    )

    trace.record(
        EventType.INCIDENT_CREATED,
        "Another incident",
        case_id="CASE-002",
    )

    assert first.sequence == 1
    assert second.sequence == 2
    assert trace.latest_sequence == 3

    assert len(
        trace.list_events(case_id="CASE-001")
    ) == 2

    assert len(
        trace.list_events(after_sequence=1)
    ) == 2

    assert len(trace.list_events(limit=1)) == 1

    with pytest.raises(ValueError):
        trace.list_events(after_sequence=-1)

    with pytest.raises(ValueError):
        trace.list_events(limit=0)


def test_trace_isolation():

    trace = EventTrace()

    event = trace.record(
        EventType.HAZARD_UPDATED,
        "Hazard updated",
        details={"hazard_status": "safe"},
    )

    event.details["hazard_status"] = "unsafe"

    assert trace.list_events()[0].details[
        "hazard_status"
    ] == "safe"

    json.dumps(trace.snapshot())


@pytest.mark.asyncio
async def test_message_trace_correlation():

    trace = EventTrace()

    hospital = MockAgent(
        "HOSP-01",
        AgentType.HOSPITAL,
    )

    request = AgentMessage(
        case_id="CASE-001",
        conversation_id="CONV-001",
        agent="commander",
        agent_id="CMD-01",
        recipient="hospital",
        recipient_id="HOSP-01",
        message_type="request_for_proposals",
        task="hospital_reservation",
        patient_id="PAT-001",
    )

    trace.record_message(
        request,
        EventType.MESSAGE_SENT,
    )

    reply = await hospital.handle_message(request)

    trace.record_message(
        reply,
        EventType.MESSAGE_RECEIVED,
    )

    events = trace.list_events(
        conversation_id="CONV-001"
    )

    assert len(events) == 2

    assert events[0].message_id == request.message_id
    assert events[1].message_id == reply.message_id

    assert events[1].details["message"][
        "in_reply_to"
    ] == str(request.message_id)

    assert len(
        trace.list_events(agent_id="HOSP-01")
    ) == 2


# ==================================================
# Commander Integration Tests
# ==================================================

def test_commander_registration_and_snapshot(commander):

    snapshot = commander.snapshot()

    assert snapshot["commander"]["agent_id"] == "CMD-01"

    assert len(snapshot["agents"]) == 3
    assert len(snapshot["incidents"]) == 1

    assert len(
        commander.trace.list_events(
            event_type=EventType.AGENT_REGISTERED
        )
    ) == 3

    json.dumps(snapshot)


def test_commander_rejects_invalid_task_references(commander):

    with pytest.raises(KeyError):

        commander.create_task(
            "UNKNOWN-CASE",
            TaskType.HAZARD_MITIGATION,
        )

    with pytest.raises(KeyError):

        commander.create_task(
            "CASE-001",
            TaskType.PATIENT_TRANSPORT,
            "UNKNOWN-PATIENT",
        )

    with pytest.raises(ValueError):

        commander.create_task(
            "CASE-001",
            TaskType.PATIENT_TRANSPORT,
        )

    assert len(commander.tasks) == 0


def test_commander_rejects_incompatible_agent(commander):

    task = commander.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    commander.transition_task(
        task.task_id,
        TaskStatus.NEGOTIATING,
    )

    before = len(commander.trace)

    with pytest.raises(ValueError):

        commander.transition_task(
            task.task_id,
            TaskStatus.ASSIGNED,
            agent_id="HOSP-01",
        )

    assert len(commander.trace) == before

    assert commander.tasks.get_task(
        task.task_id
    ).status == TaskStatus.NEGOTIATING


def test_commander_rejects_unavailable_agent(commander):

    commander.update_agent_status(
        "AMB-01",
        AgentStatus.BUSY,
    )

    task = commander.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    commander.transition_task(
        task.task_id,
        TaskStatus.NEGOTIATING,
    )

    with pytest.raises(ValueError):

        commander.transition_task(
            task.task_id,
            TaskStatus.ASSIGNED,
            agent_id="AMB-01",
        )

    assigned = commander.transition_task(
        task.task_id,
        TaskStatus.ASSIGNED,
        agent_id="AMB-02",
    )

    assert assigned.assigned_agent_id == "AMB-02"


def test_commander_automatic_event_recording(commander):

    commander.update_hazard(
        "CASE-001",
        HazardStatus.SAFE,
        ["ZONE-A"],
    )

    commander.update_patient(
        "CASE-001",
        "PAT-001",
        extracted=True,
    )

    task = commander.create_task(
        "CASE-001",
        TaskType.PATIENT_TRANSPORT,
        "PAT-001",
    )

    commander.transition_task(
        task.task_id,
        TaskStatus.NEGOTIATING,
    )

    commander.transition_task(
        task.task_id,
        TaskStatus.ASSIGNED,
        agent_id="AMB-01",
    )

    events = commander.trace.list_events(
        case_id="CASE-001"
    )

    event_types = [
        event.event_type for event in events
    ]

    assert EventType.INCIDENT_CREATED in event_types
    assert EventType.HAZARD_UPDATED in event_types
    assert EventType.PATIENT_UPDATED in event_types
    assert EventType.TASK_CREATED in event_types

    assert event_types.count(
        EventType.TASK_STATUS_CHANGED
    ) == 2

    assert commander.is_safe_access(
        "CASE-001", "ZONE-A"
    )

    assert commander.snapshot()[
        "latest_sequence"
    ] == len(commander.trace)
