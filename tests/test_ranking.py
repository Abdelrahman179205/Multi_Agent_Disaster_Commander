from uuid import uuid4

import pytest

from common.enums import AgentStatus, HazardStatus

from commander.constraints import ConstraintValidator
from commander.ranking import PlanRanker

from tests.test_candidates import prepare_environment


def make_ranker(commander):

    return PlanRanker(
        validator=ConstraintValidator(
            registry=commander.registry,
            state=commander.state,
        )
    )


@pytest.mark.asyncio
async def test_fastest_feasible_plan_selected():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    for index, original in enumerate(
        negotiation.route_proposals
    ):

        route = original.model_copy(deep=True)

        route.proposal_id = uuid4()

        route.transport_eta = (
            4 if (
                route.vehicle_id == "AMB-02"
                and route.hospital_id == "HOSP-02"
            )
            else 20
        )

        commander.state.add_proposal(route)

        negotiation.route_proposals[index] = route

    candidates = generator.generate(negotiation)

    ranker = make_ranker(commander)

    ranked = ranker.rank(candidates)

    assert len(ranked) == 4

    best = ranked[0]

    assert best.rank == 1
    assert best.plan.vehicle.agent_id == "AMB-02"
    assert best.plan.hospital.agent_id == "HOSP-02"

    assert best.estimated_eta == 14

    assert best.utility == pytest.approx(
        1 / 15
    )

    assert ranked[0].utility > ranked[-1].utility

    assert [
        item.rank for item in ranked
    ] == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_deterministic_tie_breaking():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    candidates = generator.generate(negotiation)

    ranker = make_ranker(commander)

    first = ranker.rank(candidates)

    candidates.evaluations.reverse()

    second = ranker.rank(candidates)

    assert [
        item.plan.plan_id for item in first
    ] == [
        item.plan.plan_id for item in second
    ]

    assert first[0].plan.vehicle.agent_id == "AMB-01"

    assert first[0].plan.hospital.agent_id == "HOSP-01"


@pytest.mark.asyncio
async def test_unavailable_agent_excluded_from_ranking():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    candidates = generator.generate(negotiation)

    commander.update_agent_status(
        "AMB-01",
        AgentStatus.BUSY,
    )

    ranker = make_ranker(commander)

    ranked = ranker.rank(candidates)

    assert len(ranked) == 2

    assert all(
        item.plan.vehicle.agent_id == "AMB-02"
        for item in ranked
    )


@pytest.mark.asyncio
async def test_unsafe_scene_has_no_ranked_plans():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    candidates = generator.generate(negotiation)

    commander.update_hazard(
        "CASE-001",
        HazardStatus.UNSAFE,
        [],
    )

    ranker = make_ranker(commander)

    assert ranker.rank(candidates) == []

    assert ranker.select_best(candidates) is None


@pytest.mark.asyncio
async def test_ranking_does_not_reserve_resources():

    commander, generator, negotiation = (
        await prepare_environment()
    )

    candidates = generator.generate(negotiation)

    ranker = make_ranker(commander)

    best = ranker.select_best(candidates)

    assert best is not None

    assert commander.state.list_plans() == []

    assert commander.state.list_commitments() == []

    best.plan.hospital.available_beds = 99

    repeated = ranker.select_best(candidates)

    assert repeated.plan.hospital.available_beds == 2


@pytest.mark.parametrize(
    "eta",
    [-1, float("inf"), float("nan")],
)
def test_invalid_utility_input(eta):

    with pytest.raises(ValueError):

        PlanRanker.calculate_utility(eta)
