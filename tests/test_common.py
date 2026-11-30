import inspect

import pytest
from pydantic import ValidationError

from common.enums import (
    AgentType,
    AgentStatus,
    MessageType,
    TaskStatus,
    HazardStatus,
)
from common.messages import AgentMessage
from common.base_agent import BaseAgent
from common.models import (
    Patient,
    Incident,
    Task,
    RescueProposal,
    VehicleProposal,
    RouteProposal,
    HospitalProposal,
    ResponsePlan,
    Commitment,
)


# Test helpers

def make_message(**overrides):
    data = {
        "case_id": "CASE-001",
        "conversation_id": "CONV-001",
        "agent": "commander",
        "agent_id": "CMD-01",
        "recipient": "hospital",
        "recipient_id": "HOSP-01",
        "message_type": "request_for_proposals",
        "task": "hospital_reservation",
        "patient_id": "PAT-001",
    }

    data.update(overrides)

    return AgentMessage(**data)


class MockHospitalAgent(BaseAgent):

    async def handle_message(self, message):
        self.validate_recipient(message)

        return self.create_reply(
            request=message,
            message_type=MessageType.PROPOSE,
            capacity=2,
            status=AgentStatus.AVAILABLE,
        )


# Message schema tests

def test_valid_message():
    message = make_message()

    assert message.agent == AgentType.COMMANDER
    assert message.recipient == AgentType.HOSPITAL
    assert message.case_id == "CASE-001"


def test_unique_message_ids():
    first = make_message()
    second = make_message()

    assert first.message_id != second.message_id


def test_message_serialization():
    message = make_message()

    restored = AgentMessage.model_validate_json(
        message.model_dump_json()
    )

    assert restored == message


@pytest.mark.parametrize(
    "field, value",
    [
        ("eta", -5),
        ("eta", float("inf")),
        ("eta", float("nan")),
        ("capacity", -1),
        ("capacity", 1.5),
        ("capacity", True),
        ("case_id", ""),
        ("conversation_id", " "),
        ("message_type", "invalid_message"),
        ("agent", "unknown_agent"),
        ("unexpected_field", "invalid"),
    ],
)
def test_invalid_message(field, value):
    with pytest.raises(ValidationError):
        make_message(**{field: value})


# Patient and incident tests

def test_patient_defaults():
    patient = Patient(
        patient_id="PAT-001",
        priority="critical",
        location="ZONE-A",
    )

    assert patient.extracted is False
    assert patient.ready_for_transport is False
    assert patient.delivered is False


def test_invalid_patient_priority():
    with pytest.raises(ValidationError):
        Patient(
            patient_id="PAT-001",
            priority="unknown",
            location="ZONE-A",
        )


def test_incident_is_unsafe_by_default():
    incident = Incident(
        case_id="CASE-001",
        description="Building collapse",
        location="ZONE-A",
    )

    assert incident.hazard_status == HazardStatus.UNSAFE
    assert incident.safe_zones == []
    assert incident.patients == []


def test_incident_lists_are_independent():
    first = Incident(
        case_id="CASE-001",
        description="First incident",
        location="ZONE-A",
    )

    second = Incident(
        case_id="CASE-002",
        description="Second incident",
        location="ZONE-B",
    )

    first.safe_zones.append("ZONE-A")

    assert second.safe_zones == []


def test_task_default_status():
    task = Task(
        case_id="CASE-001",
        patient_id="PAT-001",
        task_type="patient_extraction",
    )

    assert task.status == TaskStatus.PENDING
    assert task.assigned_agent_id is None


# Response plan tests

def make_response_plan():

    shared = {
        "case_id": "CASE-001",
        "patient_id": "PAT-001",
        "conversation_id": "CONV-001",
    }

    rescue = RescueProposal(
        **shared,
        agent_id="RES-01",
        ready=True,
        extraction_eta=10,
    )

    vehicle = VehicleProposal(
        **shared,
        agent_id="AMB-01",
        available=True,
        location="STATION-A",
        capacity=1,
    )

    route = RouteProposal(
        **shared,
        agent_id="ROAD-01",
        vehicle_id="AMB-01",
        hospital_id="HOSP-01",
        pickup_route=["STATION-A", "ZONE-A"],
        transport_route=["ZONE-A", "HOSPITAL-A"],
        pickup_eta=6,
        transport_eta=8,
        feasible=True,
    )

    hospital = HospitalProposal(
        **shared,
        agent_id="HOSP-01",
        available_beds=2,
        suitable=True,
        location="HOSPITAL-A",
    )

    return ResponsePlan(
        **shared,
        rescue=rescue,
        vehicle=vehicle,
        route=route,
        hospital=hospital,
    )


def test_response_plan_total_eta():
    plan = make_response_plan()

    assert plan.estimated_total_eta == 18


def test_response_plan_slower_ambulance():
    plan = make_response_plan()

    plan.route.pickup_eta = 15

    assert plan.estimated_total_eta == 23


def test_negative_eta_rejected():
    plan = make_response_plan()

    with pytest.raises(ValidationError):
        plan.route.transport_eta = -5


def test_negative_hospital_capacity_rejected():
    plan = make_response_plan()

    with pytest.raises(ValidationError):
        plan.hospital.available_beds = -1


def test_commitment_defaults():
    plan = make_response_plan()

    commitment = Commitment(
        plan_id=plan.plan_id,
        proposal_id=plan.hospital.proposal_id,
        agent=AgentType.HOSPITAL,
        agent_id="HOSP-01",
        task="hospital_reservation",
    )

    assert commitment.status == "pending"
    assert commitment.reservation_id is None


# Base agent interface tests

def test_base_agent_is_abstract():
    assert inspect.isabstract(BaseAgent)


def test_base_agent_cannot_be_instantiated():
    with pytest.raises(TypeError):
        BaseAgent("TEST-01", AgentType.HOSPITAL)


def test_empty_agent_id_rejected():
    with pytest.raises(ValueError):
        MockHospitalAgent(" ", AgentType.HOSPITAL)


@pytest.mark.asyncio
async def test_agent_reply():

    hospital = MockHospitalAgent(
        "HOSP-01",
        AgentType.HOSPITAL,
    )

    request = make_message()
    reply = await hospital.handle_message(request)

    assert reply.in_reply_to == request.message_id
    assert reply.message_id != request.message_id

    assert reply.case_id == request.case_id
    assert reply.conversation_id == request.conversation_id
    assert reply.patient_id == request.patient_id
    assert reply.task == request.task

    assert reply.agent == request.recipient
    assert reply.agent_id == request.recipient_id

    assert reply.recipient == request.agent
    assert reply.recipient_id == request.agent_id

    assert reply.message_type == MessageType.PROPOSE
    assert reply.capacity == 2
    assert reply.status == AgentStatus.AVAILABLE


@pytest.mark.asyncio
async def test_wrong_recipient_id_rejected():

    hospital = MockHospitalAgent(
        "HOSP-01",
        AgentType.HOSPITAL,
    )

    request = make_message(
        recipient_id="HOSP-02"
    )

    with pytest.raises(ValueError):
        await hospital.handle_message(request)


@pytest.mark.asyncio
async def test_wrong_recipient_type_rejected():

    hospital = MockHospitalAgent(
        "HOSP-01",
        AgentType.HOSPITAL,
    )

    request = make_message(
        recipient=AgentType.RESCUE
    )

    with pytest.raises(ValueError):
        await hospital.handle_message(request)
