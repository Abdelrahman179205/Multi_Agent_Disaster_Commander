import pytest

from common.base_agent import BaseAgent
from common.enums import AgentType, MessageType
from common.messages import AgentMessage
from common.models import (
    Incident,
    Patient,
    HospitalProposal,
    RouteProposal,
)

from commander.core import Commander
from commander.proposals import (
    ProposalCollector,
    InvalidProposalError,
)
from commander.trace import EventType


class MockProposalHospital(BaseAgent):

    def __init__(self, mode="valid"):

        super().__init__(
            "HOSP-01",
            AgentType.HOSPITAL,
        )

        self.mode = mode
        self.cached_proposal = None

    async def handle_message(self, message):

        self.validate_recipient(message)

        if self.mode in {"refuse", "failure"}:

            return self.create_reply(
                message,
                MessageType(self.mode),
                payload={
                    "reason": "Hospital unavailable"
                },
            )

        if self.cached_proposal is None:

            proposal = HospitalProposal(
                case_id=message.case_id,
                patient_id=message.patient_id,
                conversation_id=message.conversation_id,
                agent_id=self.agent_id,
                available_beds=2,
                suitable=True,
                location="HOSPITAL-A",
            )

            self.cached_proposal = (
                proposal.model_dump(mode="json")
            )

        data = self.cached_proposal.copy()
        capacity = 2

        if self.mode == "wrong_case":
            data["case_id"] = "INVALID-CASE"

        if self.mode == "wrong_patient":
            data["patient_id"] = "INVALID-PATIENT"

        if self.mode == "wrong_conversation":
            data["conversation_id"] = "INVALID-CONV"

        if self.mode == "wrong_agent":
            data["agent_id"] = "INVALID-HOSPITAL"

        if self.mode == "negative_capacity":
            data["available_beds"] = -2

        if self.mode == "capacity_mismatch":
            capacity = 5

        payload = {"proposal": data}

        if self.mode == "missing_proposal":
            payload = {}

        return self.create_reply(
            message,
            MessageType.PROPOSE,
            capacity=capacity,
            payload=payload,
        )


class MockRoadAgent(BaseAgent):

    def __init__(self, wrong_vehicle=False):

        super().__init__(
            "ROAD-01",
            AgentType.ROAD_TRAFFIC,
        )

        self.wrong_vehicle = wrong_vehicle

    async def handle_message(self, message):

        self.validate_recipient(message)

        proposal = RouteProposal(
            case_id=message.case_id,
            patient_id=message.patient_id,
            conversation_id=message.conversation_id,
            agent_id=self.agent_id,
            vehicle_id=(
                "AMB-999"
                if self.wrong_vehicle
                else message.payload["vehicle_id"]
            ),
            hospital_id=message.payload["hospital_id"],
            pickup_route=["STATION-A", "ZONE-A"],
            transport_route=["ZONE-A", "HOSPITAL-A"],
            pickup_eta=6,
            transport_eta=8,
            feasible=True,
        )

        return self.create_reply(
            message,
            MessageType.PROPOSE,
            payload={
                "proposal": proposal.model_dump(
                    mode="json"
                )
            },
        )


def make_environment(agent):

    commander = Commander()

    commander.register_agent(agent)

    commander.add_incident(
        Incident(
            case_id="CASE-001",
            description="Building collapse",
            location="ZONE-A",
            patients=[
                Patient(
                    patient_id="PAT-001",
                    priority="critical",
                    location="ZONE-A",
                )
            ],
        )
    )

    collector = ProposalCollector(
        router=commander.router,
        state=commander.state,
        trace=commander.trace,
    )

    return commander, collector


def make_request(**overrides):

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


@pytest.mark.asyncio
async def test_valid_hospital_proposal():

    commander, collector = make_environment(
        MockProposalHospital()
    )

    proposal = await collector.request_proposal(
        make_request()
    )

    assert isinstance(proposal, HospitalProposal)
    assert proposal.available_beds == 2

    assert len(
        commander.state.list_proposals()
    ) == 1

    assert len(
        commander.trace.list_events(
            event_type=EventType.PROPOSAL_RECEIVED
        )
    ) == 1

    proposal.available_beds = 99

    stored = commander.state.list_proposals()[0]

    assert stored.available_beds == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    [
        "missing_proposal",
        "wrong_case",
        "wrong_patient",
        "wrong_conversation",
        "wrong_agent",
        "negative_capacity",
        "capacity_mismatch",
    ],
)
async def test_invalid_proposal_rejected(mode):

    commander, collector = make_environment(
        MockProposalHospital(mode=mode)
    )

    with pytest.raises(InvalidProposalError):

        await collector.request_proposal(
            make_request()
        )

    assert commander.state.list_proposals() == []

    assert len(
        commander.trace.list_events(
            event_type=EventType.PROPOSAL_REJECTED
        )
    ) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    ["refuse", "failure"],
)
async def test_declined_proposal(mode):

    commander, collector = make_environment(
        MockProposalHospital(mode=mode)
    )

    proposal = await collector.request_proposal(
        make_request()
    )

    assert proposal is None

    assert commander.state.list_proposals() == []

    assert len(
        commander.trace.list_events(
            event_type=EventType.PROPOSAL_REJECTED
        )
    ) == 1


@pytest.mark.asyncio
async def test_duplicate_proposal_rejected():

    commander, collector = make_environment(
        MockProposalHospital()
    )

    await collector.request_proposal(
        make_request()
    )

    with pytest.raises(InvalidProposalError):

        await collector.request_proposal(
            make_request()
        )

    assert len(
        commander.state.list_proposals()
    ) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong_vehicle",
    [False, True],
)
async def test_route_proposal_compatibility(
    wrong_vehicle,
):

    commander, collector = make_environment(
        MockRoadAgent(
            wrong_vehicle=wrong_vehicle
        )
    )

    request = make_request(
        recipient="road_traffic",
        recipient_id="ROAD-01",
        task="route_planning",
        payload={
            "vehicle_id": "AMB-01",
            "hospital_id": "HOSP-01",
        },
    )

    if wrong_vehicle:

        with pytest.raises(InvalidProposalError):

            await collector.request_proposal(
                request
            )

        assert commander.state.list_proposals() == []

    else:

        proposal = await collector.request_proposal(
            request
        )

        assert isinstance(proposal, RouteProposal)

        assert proposal.vehicle_id == "AMB-01"
        assert proposal.hospital_id == "HOSP-01"

        assert len(
            commander.state.list_proposals()
        ) == 1


@pytest.mark.asyncio
async def test_unknown_patient_rejected():

    commander, collector = make_environment(
        MockProposalHospital()
    )

    with pytest.raises(KeyError):

        await collector.request_proposal(
            make_request(
                patient_id="UNKNOWN-PATIENT"
            )
        )

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_SENT
    )

    assert commander.state.list_proposals() == []
