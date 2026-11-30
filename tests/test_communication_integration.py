import json

import pytest

from common.base_agent import BaseAgent
from common.enums import (
    AgentType,
    MessageType,
    HazardStatus,
    TaskType,
    TaskStatus,
)
from common.models import (
    Incident,
    Patient,
    ResponsePlan,
    Commitment,
)

from commander.core import Commander
from commander.proposals import ProposalCollector
from commander.negotiation import NegotiationEngine
from commander.commitments import CommitmentProtocol
from commander.trace import EventType

from tests.test_negotiation import MockNegotiationAgent
from tests.test_commitments import MockCommitmentAgent


# ==================================================
# Combined mock agent
# ==================================================

class IntegratedMockAgent(BaseAgent):
    """
    Supports both proposal negotiation and commitment
    exchanges through the existing test agents.
    """

    def __init__(
        self,
        agent_id,
        agent_type,
    ):

        super().__init__(
            agent_id,
            agent_type,
        )

        self.offer_agent = MockNegotiationAgent(
            agent_id,
            agent_type,
        )

        self.commitment_agent = MockCommitmentAgent(
            agent_id,
            agent_type,
        )

        self.on_proposal_request = None

    async def handle_message(self, message):

        self.validate_recipient(message)

        if message.message_type == (
            MessageType.REQUEST_FOR_PROPOSALS
        ):

            if self.on_proposal_request is not None:

                callback = self.on_proposal_request
                self.on_proposal_request = None

                callback()

            return await self.offer_agent.handle_message(
                message
            )

        if message.payload.get("action") in {
            "commit",
            "release",
        }:

            return await (
                self.commitment_agent.handle_message(
                    message
                )
            )

        return self.create_reply(
            message,
            MessageType.REFUSE,
        )


# ==================================================
# Environment setup
# ==================================================

def make_environment():

    commander = Commander()

    roles = [
        ("RES-01", AgentType.RESCUE),
        ("AMB-01", AgentType.EMERGENCY_VEHICLE),
        ("AMB-02", AgentType.EMERGENCY_VEHICLE),
        ("HOSP-01", AgentType.HOSPITAL),
        ("HOSP-02", AgentType.HOSPITAL),
        ("ROAD-01", AgentType.ROAD_TRAFFIC),
    ]

    for agent_id, agent_type in roles:

        commander.register_agent(
            IntegratedMockAgent(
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

    protocol = CommitmentProtocol(
        router=commander.router,
        trace=commander.trace,
        commander_id=commander.agent_id,
    )

    return commander, engine, protocol


# ==================================================
# Candidate plan construction
# ==================================================

def make_candidate(result):
    """
    Selects a fixed compatible combination for testing.

    This is not the intelligent selection algorithm.
    """

    assert result.has_candidates

    rescue = next(
        p for p in result.rescue_proposals
        if p.agent_id == "RES-01"
    )

    vehicle = next(
        p for p in result.vehicle_proposals
        if p.agent_id == "AMB-01"
    )

    hospital = next(
        p for p in result.hospital_proposals
        if p.agent_id == "HOSP-01"
    )

    route = next(
        p for p in result.route_proposals
        if p.vehicle_id == vehicle.agent_id
        and p.hospital_id == hospital.agent_id
        and p.feasible
    )

    return ResponsePlan(
        case_id=result.case_id,
        patient_id=result.patient_id,
        conversation_id=result.conversation_id,
        rescue=rescue,
        vehicle=vehicle,
        route=route,
        hospital=hospital,
    )


def make_commitments(commander, plan):

    roles = [
        (
            plan.rescue,
            AgentType.RESCUE,
            TaskType.PATIENT_EXTRACTION,
        ),
        (
            plan.vehicle,
            AgentType.EMERGENCY_VEHICLE,
            TaskType.PATIENT_TRANSPORT,
        ),
        (
            plan.route,
            AgentType.ROAD_TRAFFIC,
            TaskType.ROUTE_PLANNING,
        ),
        (
            plan.hospital,
            AgentType.HOSPITAL,
            TaskType.HOSPITAL_RESERVATION,
        ),
    ]

    commitments = []

    for proposal, agent_type, task in roles:

        commitment = Commitment(
            plan_id=plan.plan_id,
            proposal_id=proposal.proposal_id,
            agent=agent_type,
            agent_id=proposal.agent_id,
            task=task,
        )

        commander.state.add_commitment(commitment)

        commitments.append(commitment)

    return commitments


async def prepare_candidate():

    commander, engine, protocol = make_environment()

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    plan = make_candidate(result)

    commander.state.add_plan(plan)

    commitments = make_commitments(
        commander,
        plan,
    )

    return (
        commander,
        protocol,
        result,
        plan,
        commitments,
    )


# ==================================================
# Test 1: Complete communication pipeline
# ==================================================

@pytest.mark.asyncio
async def test_complete_communication_pipeline():

    (
        commander,
        protocol,
        result,
        plan,
        commitments,
    ) = await prepare_candidate()

    assert len(result.rescue_proposals) == 1
    assert len(result.vehicle_proposals) == 2
    assert len(result.hospital_proposals) == 2
    assert len(result.route_proposals) == 4

    assert plan.estimated_total_eta == 18

    outcomes = []

    for commitment in commitments:

        outcome = await protocol.request_commitment(
            plan,
            commitment,
        )

        assert outcome.status == "accepted"

        outcomes.append(outcome)

    assert len(outcomes) == 4

    # Hospital reservation must have an identifier.

    assert outcomes[-1].reservation_id is not None

    # Every selected agent holds its commitment.

    for commitment in commitments:

        agent = commander.registry.get(
            commitment.agent_id
        )

        assert str(commitment.commitment_id) in (
            agent.commitment_agent.active_commitments
        )

    assert len(
        commander.state.list_proposals(
            conversation_id=result.conversation_id
        )
    ) == 9

    assert len(
        commander.state.list_plans()
    ) == 1

    assert len(
        commander.state.list_commitments(plan.plan_id)
    ) == 4

    events = commander.trace.list_events(
        conversation_id=result.conversation_id
    )

    assert len(events) == 39

    assert len(
        commander.trace.list_events(
            conversation_id=result.conversation_id,
            event_type=EventType.COMMITMENT_UPDATED,
        )
    ) == 4

    # Communication success does not automatically
    # authorize execution.

    assert commander.state.get_plan(
        plan.plan_id
    ).status == TaskStatus.PENDING

    json.dumps(commander.snapshot())


# ==================================================
# Tests 2-3: Refusal and lost acknowledgment
# ==================================================

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hospital_mode, expected_outcome",
    [
        ("refuse", "refused"),
        ("lost_ack", "unknown"),
    ],
)
async def test_pipeline_commitment_recovery(
    hospital_mode,
    expected_outcome,
):

    (
        commander,
        protocol,
        result,
        plan,
        commitments,
    ) = await prepare_candidate()

    hospital = commander.registry.get("HOSP-01")

    hospital.commitment_agent.mode = hospital_mode

    outcomes = []

    for commitment in commitments:

        outcome = await protocol.request_commitment(
            plan,
            commitment,
            timeout=0.05,
        )

        outcomes.append(outcome)

    assert all(
        outcome.status == "accepted"
        for outcome in outcomes[:3]
    )

    assert outcomes[-1].status == expected_outcome

    if hospital_mode == "lost_ack":

        assert len(
            hospital.commitment_agent.active_commitments
        ) == 1

    # Manually exercise the recovery protocol.
    # Automatic bundle rollback is implemented later.

    for commitment, outcome in zip(
        commitments,
        outcomes,
    ):

        if outcome.status == "refused":
            continue

        if outcome.status == "accepted":

            commitment.status = "accepted"

            commitment.reservation_id = (
                outcome.reservation_id
            )

        release = await protocol.release_commitment(
            plan,
            commitment,
        )

        assert release.status == "released"

    # No selected agent should retain resources.

    for commitment in commitments:

        agent = commander.registry.get(
            commitment.agent_id
        )

        assert (
            agent.commitment_agent.active_commitments
            == set()
        )

    assert commander.state.get_plan(
        plan.plan_id
    ).status != TaskStatus.CONFIRMED


# ==================================================
# Test 4: Unconfirmed resource release
# ==================================================

@pytest.mark.asyncio
async def test_pipeline_failed_release_is_unknown():

    (
        commander,
        protocol,
        result,
        plan,
        commitments,
    ) = await prepare_candidate()

    vehicle_commitment = commitments[1]

    outcome = await protocol.request_commitment(
        plan,
        vehicle_commitment,
    )

    assert outcome.status == "accepted"

    vehicle_commitment.status = "accepted"

    ambulance = commander.registry.get("AMB-01")

    ambulance.commitment_agent.mode = "release_refused"

    release = await protocol.release_commitment(
        plan,
        vehicle_commitment,
    )

    assert release.status == "unknown"

    assert str(vehicle_commitment.commitment_id) in (
        ambulance.commitment_agent.active_commitments
    )

    events = commander.trace.list_events(
        event_type=EventType.COMMITMENT_UPDATED
    )

    assert events[-1].details["outcome"] == "unknown"

    assert commander.state.get_plan(
        plan.plan_id
    ).status != TaskStatus.CONFIRMED


# ==================================================
# Test 5: Cross-conversation isolation
# ==================================================

@pytest.mark.asyncio
async def test_cross_conversation_plan_rejected():

    commander, engine, protocol = make_environment()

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

    plan = make_candidate(first)

    # Deliberately mix proposals from separate
    # negotiation conversations.

    foreign_hospital = next(
        proposal
        for proposal in second.hospital_proposals
        if proposal.agent_id == "HOSP-01"
    )

    invalid_plan = plan.model_copy(
        update={
            "hospital": foreign_hospital,
        }
    )

    with pytest.raises(ValueError):

        commander.state.add_plan(invalid_plan)

    assert commander.state.list_plans() == []

    assert commander.state.list_commitments() == []


# ==================================================
# Test 6: Hazard changes during negotiation
# ==================================================

@pytest.mark.asyncio
async def test_hazard_change_during_route_negotiation():

    commander, engine, protocol = make_environment()

    road = commander.registry.get("ROAD-01")

    def make_scene_unsafe():

        commander.update_hazard(
            "CASE-001",
            HazardStatus.UNSAFE,
            [],
        )

    road.on_proposal_request = make_scene_unsafe

    result = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    assert not result.has_candidates

    assert result.blocked_reason == (
        "Scene became unsafe during route negotiation"
    )

    assert not commander.is_safe_access(
        "CASE-001",
        "ZONE-A",
    )

    assert commander.state.list_plans() == []

    assert commander.state.list_commitments() == []

    assert not commander.trace.list_events(
        event_type=EventType.COMMITMENT_UPDATED
    )
