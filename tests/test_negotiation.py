import asyncio

import pytest

from common.base_agent import BaseAgent
from common.enums import (
    AgentType,
    AgentStatus,
    MessageType,
    HazardStatus,
)
from common.models import (
    Incident,
    Patient,
    RescueProposal,
    VehicleProposal,
    HospitalProposal,
    RouteProposal,
)

from commander.core import Commander
from commander.proposals import ProposalCollector
from commander.negotiation import NegotiationEngine
from commander.trace import EventType


class MockNegotiationAgent(BaseAgent):

    def __init__(
        self,
        agent_id,
        agent_type,
        mode="valid",
        concurrency_gate=None,
    ):

        super().__init__(
            agent_id,
            agent_type,
        )

        self.mode = mode
        self.concurrency_gate = concurrency_gate
        self.active_requests = 0
        self.max_active_requests = 0

    async def handle_message(self, message):

        self.validate_recipient(message)

        self.active_requests += 1

        self.max_active_requests = max(
            self.max_active_requests,
            self.active_requests,
        )

        try:

            if self.concurrency_gate is not None:

                arrived, release = self.concurrency_gate

                arrived.add(self.agent_id)

                if len(arrived) >= 2:
                    release.set()

                await release.wait()

            await asyncio.sleep(0)

            if self.mode == "exception":

                raise RuntimeError(
                    "Simulated communication failure"
                )

            if self.mode == "refuse":

                return self.create_reply(
                    message,
                    MessageType.REFUSE,
                    payload={"reason": "Unavailable"},
                )

            shared = {
                "case_id": message.case_id,
                "patient_id": message.patient_id,
                "conversation_id": message.conversation_id,
                "agent_id": self.agent_id,
            }

            if self.agent_type == AgentType.RESCUE:

                proposal = RescueProposal(
                    **shared,
                    ready=True,
                    extraction_eta=10,
                )

            elif self.agent_type == (
                AgentType.EMERGENCY_VEHICLE
            ):

                proposal = VehicleProposal(
                    **shared,
                    available=True,
                    location=f"STATION-{self.agent_id}",
                    capacity=1,
                )

            elif self.agent_type == AgentType.HOSPITAL:

                proposal = HospitalProposal(
                    **shared,
                    available_beds=(
                        0 if self.mode == "full" else 2
                    ),
                    suitable=True,
                    location=f"LOCATION-{self.agent_id}",
                )

            elif self.agent_type == AgentType.ROAD_TRAFFIC:

                proposal = RouteProposal(
                    **shared,

                    vehicle_id=message.payload["vehicle_id"],

                    hospital_id=message.payload["hospital_id"],

                    pickup_route=[
                        message.payload["vehicle_location"],
                        message.payload["pickup_location"],
                    ],

                    transport_route=[
                        message.payload["pickup_location"],
                        message.payload["hospital_location"],
                    ],

                    pickup_eta=6,
                    transport_eta=8,

                    feasible=self.mode != "closed",
                )

            else:

                return self.create_reply(
                    message,
                    MessageType.REFUSE,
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

        finally:

            self.active_requests -= 1


def make_environment(safe=True):

    commander = Commander()

    agents = [
        ("RES-01", AgentType.RESCUE),
        ("AMB-01", AgentType.EMERGENCY_VEHICLE),
        ("AMB-02", AgentType.EMERGENCY_VEHICLE),
        ("HOSP-01", AgentType.HOSPITAL),
        ("HOSP-02", AgentType.HOSPITAL),
        ("ROAD-01", AgentType.ROAD_TRAFFIC),
    ]

    for agent_id, agent_type in agents:

        commander.register_agent(
            MockNegotiationAgent(
                agent_id,
                agent_type,
            )
        )

    commander.add_incident(
        Incident(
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
    )

    if safe:

        commander.update_hazard(
            "CASE-001",
            HazardStatus.SAFE,
            ["ZONE-A"],
        )

    collector = ProposalCollector(
        router=commander.router,
        state=commander.state,
        trace=commander.trace,
    )

    engine = NegotiationEngine(
        registry=commander.registry,
        state=commander.state,
        collector=collector,
        commander_id=commander.agent_id,
    )

    return commander, engine


@pytest.mark.asyncio
async def test_complete_negotiation():

    commander, engine = make_environment()

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert result.has_candidates
    assert result.blocked_reason is None
    assert result.errors == []

    assert len(result.rescue_proposals) == 1
    assert len(result.vehicle_proposals) == 2
    assert len(result.hospital_proposals) == 2
    assert len(result.route_proposals) == 4

    proposals = commander.state.list_proposals(
        conversation_id=result.conversation_id
    )

    assert len(proposals) == 9

    route_pairs = {
        (route.vehicle_id, route.hospital_id)
        for route in result.route_proposals
    }

    assert route_pairs == {
        ("AMB-01", "HOSP-01"),
        ("AMB-01", "HOSP-02"),
        ("AMB-02", "HOSP-01"),
        ("AMB-02", "HOSP-02"),
    }

    events = commander.trace.list_events(
        conversation_id=result.conversation_id
    )

    assert len(events) == 27

    assert len(
        commander.trace.list_events(
            conversation_id=result.conversation_id,
            event_type=EventType.PROPOSAL_RECEIVED,
        )
    ) == 9

    assert commander.state.list_commitments() == []


@pytest.mark.asyncio
async def test_unsafe_scene_blocks_negotiation():

    commander, engine = make_environment(
        safe=False
    )

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert not result.has_candidates
    assert result.blocked_reason is not None

    assert commander.state.list_proposals() == []

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_SENT
    )


@pytest.mark.asyncio
async def test_unavailable_ambulance_excluded():

    commander, engine = make_environment()

    commander.update_agent_status(
        "AMB-01",
        AgentStatus.BUSY,
    )

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert result.has_candidates

    assert len(result.vehicle_proposals) == 1
    assert len(result.route_proposals) == 2

    assert result.vehicle_proposals[0].agent_id == (
        "AMB-02"
    )

    assert all(
        route.vehicle_id == "AMB-02"
        for route in result.route_proposals
    )


@pytest.mark.asyncio
async def test_full_hospitals_block_negotiation():

    commander, engine = make_environment()

    commander.registry.get("HOSP-01").mode = "full"
    commander.registry.get("HOSP-02").mode = "full"

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert not result.has_candidates

    assert result.blocked_reason == (
        "No suitable hospital with capacity"
    )

    assert len(result.hospital_proposals) == 2
    assert result.route_proposals == []


@pytest.mark.asyncio
async def test_single_agent_failure_does_not_stop_negotiation():

    commander, engine = make_environment()

    commander.registry.get("HOSP-01").mode = (
        "exception"
    )

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert result.has_candidates

    assert len(result.errors) == 1
    assert "HOSP-01" in result.errors[0]

    assert len(result.hospital_proposals) == 1
    assert len(result.route_proposals) == 2

    assert all(
        route.hospital_id == "HOSP-02"
        for route in result.route_proposals
    )


@pytest.mark.asyncio
async def test_infeasible_routes_block_negotiation():

    commander, engine = make_environment()

    commander.registry.get("ROAD-01").mode = "closed"

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert not result.has_candidates

    assert len(result.route_proposals) == 4

    assert result.blocked_reason == (
        "No feasible transportation route"
    )


@pytest.mark.asyncio
async def test_negotiation_conversations_are_unique():

    commander, engine = make_environment()

    first = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    second = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert first.conversation_id != (
        second.conversation_id
    )

    assert len(
        commander.state.list_proposals(
            conversation_id=first.conversation_id
        )
    ) == 9

    assert len(
        commander.state.list_proposals(
            conversation_id=second.conversation_id
        )
    ) == 9


@pytest.mark.asyncio
async def test_agents_are_contacted_concurrently():

    commander, engine = make_environment()

    arrived = set()
    release = asyncio.Event()

    gate = (arrived, release)

    commander.registry.get(
        "AMB-01"
    ).concurrency_gate = gate

    commander.registry.get(
        "AMB-02"
    ).concurrency_gate = gate

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
        timeout=1.0,
    )

    assert result.has_candidates
    assert result.errors == []

    assert arrived == {
        "AMB-01",
        "AMB-02",
    }

    assert len(result.vehicle_proposals) == 2

    road = commander.registry.get("ROAD-01")

    assert road.max_active_requests == 1


@pytest.mark.asyncio
async def test_delivered_patient_is_not_negotiated_again():

    commander, engine = make_environment()

    commander.update_patient(
        "CASE-001",
        "PAT-001",
        extracted=True,
        ready_for_transport=True,
        delivered=True,
    )

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert not result.has_candidates

    assert result.blocked_reason == (
        "Patient has already been delivered"
    )

    assert commander.state.list_proposals() == []
