from uuid import uuid4

import pytest

from common.enums import (
    AgentType,
    AgentStatus,
    HazardStatus,
    TaskStatus,
)

from commander.constraints import ConstraintValidator
from commander.candidates import CandidateGenerator
from commander.trace import EventType

from tests.test_negotiation import (
    make_environment,
    MockNegotiationAgent,
)


# ==============================================
# Environment setup
# ==============================================

def make_generator(commander):

    validator = ConstraintValidator(
        registry=commander.registry,
        state=commander.state,
    )

    return CandidateGenerator(
        validator=validator,
        trace=commander.trace,
    )


async def prepare_environment():

    commander, engine = make_environment()

    negotiation = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    generator = make_generator(commander)

    return commander, generator, negotiation


# ==============================================
# Test 1: Complete candidate generation
# ==============================================

@pytest.mark.asyncio
async def test_complete_candidate_generation():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    result = generator.generate(
        negotiation
    )

    assert result.has_feasible_plans
    assert result.blocked_reason is None

    assert result.total_candidates == 4
    assert len(result.feasible_plans) == 4
    assert result.rejected_candidates == []
    assert result.unmatched_routes == 0

    combinations = {
        (
            plan.vehicle.agent_id,
            plan.hospital.agent_id,
        )
        for plan in result.feasible_plans
    }

    assert combinations == {
        ("AMB-01", "HOSP-01"),
        ("AMB-01", "HOSP-02"),
        ("AMB-02", "HOSP-01"),
        ("AMB-02", "HOSP-02"),
    }

    assert all(
        plan.estimated_total_eta == 18
        for plan in result.feasible_plans
    )

    assert all(
        plan.status == TaskStatus.PENDING
        for plan in result.feasible_plans
    )

    # Generation must not reserve resources
    # or persist unselected plans.

    assert commander.state.list_plans() == []
    assert commander.state.list_commitments() == []


# ==============================================
# Test 2: Blocked negotiation
# ==============================================

@pytest.mark.asyncio
async def test_blocked_negotiation():

    commander, engine = make_environment(
        safe=False
    )

    negotiation = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    generator = make_generator(commander)

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 0
    assert not result.has_feasible_plans

    assert result.blocked_reason == (
        negotiation.blocked_reason
    )


# ==============================================
# Test 3: Missing routes
# ==============================================

@pytest.mark.asyncio
async def test_no_route_proposals():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    negotiation.route_proposals.clear()

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 0
    assert not result.has_feasible_plans

    assert result.blocked_reason == (
        "No compatible proposal combinations"
    )


# ==============================================
# Test 4: Unmatched routes
# ==============================================

@pytest.mark.asyncio
async def test_unmatched_routes():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    negotiation.vehicle_proposals = [
        proposal
        for proposal in negotiation.vehicle_proposals
        if proposal.agent_id == "AMB-02"
    ]

    result = generator.generate(
        negotiation
    )

    assert result.unmatched_routes == 2
    assert result.total_candidates == 2

    assert len(result.feasible_plans) == 2

    assert all(
        plan.vehicle.agent_id == "AMB-02"
        for plan in result.feasible_plans
    )


# ==============================================
# Test 5: Agent status changes after negotiation
# ==============================================

@pytest.mark.asyncio
async def test_agent_becomes_unavailable():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    commander.update_agent_status(
        "AMB-01",
        AgentStatus.BUSY,
    )

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 4

    assert len(result.feasible_plans) == 2
    assert len(result.rejected_candidates) == 2

    for evaluation in result.rejected_candidates:

        assert (
            "agent_not_available:AMB-01"
            in evaluation.validation.violations
        )

    rejected_events = commander.trace.list_events(
        conversation_id=negotiation.conversation_id,
        event_type=EventType.PLAN_REJECTED,
    )

    assert len(rejected_events) == 2

    assert all(
        "agent_not_available:AMB-01"
        in event.details["violations"]
        for event in rejected_events
    )


# ==============================================
# Test 6: Duplicate combination protection
# ==============================================

@pytest.mark.asyncio
async def test_duplicate_combinations_removed():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    negotiation.route_proposals.append(
        negotiation.route_proposals[0].model_copy(
            deep=True
        )
    )

    negotiation.rescue_proposals.append(
        negotiation.rescue_proposals[0].model_copy(
            deep=True
        )
    )

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 4

    assert len(result.feasible_plans) == 4


# ==============================================
# Test 7: Multiple rescue teams
# ==============================================

@pytest.mark.asyncio
async def test_multiple_rescue_teams():

    commander, engine = make_environment()

    commander.register_agent(
        MockNegotiationAgent(
            "RES-02",
            AgentType.RESCUE,
        )
    )

    negotiation = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    generator = make_generator(commander)

    result = generator.generate(
        negotiation
    )

    assert len(
        negotiation.rescue_proposals
    ) == 2

    assert result.total_candidates == 8

    assert len(result.feasible_plans) == 8

    rescue_ids = {
        plan.rescue.agent_id
        for plan in result.feasible_plans
    }

    assert rescue_ids == {
        "RES-01",
        "RES-02",
    }


# ==============================================
# Test 8: Cross-conversation isolation
# ==============================================

@pytest.mark.asyncio
async def test_foreign_proposal_rejected():

    commander, engine = make_environment()

    first = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    second = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    foreign_hospital = next(
        proposal
        for proposal in second.hospital_proposals
        if proposal.agent_id == "HOSP-01"
    )

    first.hospital_proposals = [
        (
            foreign_hospital
            if proposal.agent_id == "HOSP-01"
            else proposal
        )
        for proposal in first.hospital_proposals
    ]

    generator = make_generator(commander)

    result = generator.generate(first)

    assert result.total_candidates == 4

    assert len(result.feasible_plans) == 2
    assert len(result.rejected_candidates) == 2

    for evaluation in result.rejected_candidates:

        assert (
            "proposal_conversation_mismatch:HOSP-01"
            in evaluation.validation.violations
        )


# ==============================================
# Test 9: Individual infeasible route
# ==============================================

@pytest.mark.asyncio
async def test_infeasible_route_rejected():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    route = negotiation.route_proposals[0].model_copy(
        deep=True
    )

    route.proposal_id = uuid4()
    route.feasible = False

    commander.state.add_proposal(route)

    negotiation.route_proposals[0] = route

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 4

    assert len(result.feasible_plans) == 3
    assert len(result.rejected_candidates) == 1

    rejected = result.rejected_candidates[0]

    assert (
        "route_not_feasible"
        in rejected.validation.violations
    )


# ==============================================
# Test 10: Environment becomes unsafe
# ==============================================

@pytest.mark.asyncio
async def test_all_candidates_rejected_when_unsafe():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    commander.update_hazard(
        "CASE-001",
        HazardStatus.UNSAFE,
        [],
    )

    result = generator.generate(
        negotiation
    )

    assert result.total_candidates == 4

    assert result.feasible_plans == []
    assert len(result.rejected_candidates) == 4

    assert not result.has_feasible_plans

    assert result.blocked_reason == (
        "All candidate plans violate hard constraints"
    )

    assert all(
        "unsafe_patient_location"
        in evaluation.validation.violations

        for evaluation
        in result.rejected_candidates
    )

    assert commander.state.list_commitments() == []
