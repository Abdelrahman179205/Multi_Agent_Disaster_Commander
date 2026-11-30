import asyncio
from uuid import uuid4

import pytest

from commander.commitment_manager import (
    CommitmentManager,
    ResourceUnavailableError,
)

from tests.test_communication_integration import (
    make_environment,
    make_candidate,
)


async def prepare_environment():

    commander, engine, protocol = (
        make_environment()
    )

    negotiation = await engine.negotiate(
        "CASE-001",
        "PAT-001",
    )

    plan = make_candidate(negotiation)

    commander.state.add_plan(plan)

    manager = CommitmentManager(
        registry=commander.registry,
        state=commander.state,
        protocol=protocol,
    )

    return commander, manager, plan


def make_second_plan(commander, plan):

    alternative = plan.model_copy(
        deep=True,
        update={"plan_id": uuid4()},
    )

    commander.state.add_plan(alternative)

    return alternative


# ==============================================
# Test 1: Store successful hospital reservation
# ==============================================

@pytest.mark.asyncio
async def test_hospital_commitment_persisted():

    commander, manager, plan = (
        await prepare_environment()
    )

    commitment = await manager.request(
        plan.plan_id,
        plan.hospital.proposal_id,
    )

    assert commitment.status == "accepted"

    assert commitment.reservation_id is not None

    stored = commander.state.get_commitment(
        commitment.commitment_id
    )

    assert stored.status == "accepted"

    assert stored.reservation_id == (
        commitment.reservation_id
    )

    assert not manager.is_quarantined(
        "HOSP-01"
    )


# ==============================================
# Test 2: Duplicate local requests
# ==============================================

@pytest.mark.asyncio
async def test_duplicate_commitment_prevented():

    commander, manager, plan = (
        await prepare_environment()
    )

    first, second = await asyncio.gather(

        manager.request(
            plan.plan_id,
            plan.hospital.proposal_id,
        ),

        manager.request(
            plan.plan_id,
            plan.hospital.proposal_id,
        ),
    )

    assert first.commitment_id == second.commitment_id

    assert len(
        commander.state.list_commitments(plan.plan_id)
    ) == 1

    hospital = commander.registry.get("HOSP-01")

    assert len(
        hospital.commitment_agent.active_commitments
    ) == 1


# ==============================================
# Test 3: Explicit refusal
# ==============================================

@pytest.mark.asyncio
async def test_refusal_persisted():

    commander, manager, plan = (
        await prepare_environment()
    )

    hospital = commander.registry.get("HOSP-01")

    hospital.commitment_agent.mode = "refuse"

    commitment = await manager.request(
        plan.plan_id,
        plan.hospital.proposal_id,
    )

    assert commitment.status == "refused"

    assert not manager.is_quarantined(
        "HOSP-01"
    )

    assert (
        hospital.commitment_agent.active_commitments
        == set()
    )


# ==============================================
# Test 4: Lost acknowledgment and recovery
# ==============================================

@pytest.mark.asyncio
async def test_unknown_commitment_quarantined():

    commander, manager, plan = (
        await prepare_environment()
    )

    hospital = commander.registry.get("HOSP-01")

    hospital.commitment_agent.mode = "lost_ack"

    commitment = await manager.request(
        plan.plan_id,
        plan.hospital.proposal_id,
        timeout=0.05,
    )

    assert commitment.status == "failed"

    assert manager.is_quarantined(
        "HOSP-01"
    )

    alternative = make_second_plan(
        commander,
        plan,
    )

    with pytest.raises(ResourceUnavailableError):

        await manager.request(
            alternative.plan_id,
            alternative.hospital.proposal_id,
        )

    released = await manager.release(
        commitment.commitment_id
    )

    assert released.status == "released"

    assert not manager.is_quarantined(
        "HOSP-01"
    )

    assert (
        hospital.commitment_agent.active_commitments
        == set()
    )


# ==============================================
# Test 5: Failed resource release
# ==============================================

@pytest.mark.asyncio
async def test_failed_release_quarantines_resource():

    commander, manager, plan = (
        await prepare_environment()
    )

    commitment = await manager.request(
        plan.plan_id,
        plan.vehicle.proposal_id,
    )

    ambulance = commander.registry.get("AMB-01")

    ambulance.commitment_agent.mode = (
        "release_refused"
    )

    released = await manager.release(
        commitment.commitment_id
    )

    assert released.status == "failed"

    assert manager.is_quarantined(
        "AMB-01"
    )

    alternative = make_second_plan(
        commander,
        plan,
    )

    with pytest.raises(ResourceUnavailableError):

        await manager.request(
            alternative.plan_id,
            alternative.vehicle.proposal_id,
        )

    ambulance.commitment_agent.mode = "valid"

    recovered = await manager.release(
        commitment.commitment_id
    )

    assert recovered.status == "released"

    assert not manager.is_quarantined(
        "AMB-01"
    )


# ==============================================
# Test 6: Conflicting ambulance commitments
# ==============================================

@pytest.mark.asyncio
async def test_exclusive_resource_protected():

    commander, manager, plan = (
        await prepare_environment()
    )

    original = await manager.request(
        plan.plan_id,
        plan.vehicle.proposal_id,
    )

    alternative = make_second_plan(
        commander,
        plan,
    )

    with pytest.raises(ResourceUnavailableError):

        await manager.request(
            alternative.plan_id,
            alternative.vehicle.proposal_id,
        )

    await manager.release(
        original.commitment_id
    )

    replacement = await manager.request(
        alternative.plan_id,
        alternative.vehicle.proposal_id,
    )

    assert replacement.status == "accepted"

    assert replacement.commitment_id != (
        original.commitment_id
    )


# ==============================================
# Test 7: Idempotent resource release
# ==============================================

@pytest.mark.asyncio
async def test_repeated_release_is_harmless():

    commander, manager, plan = (
        await prepare_environment()
    )

    commitment = await manager.request(
        plan.plan_id,
        plan.hospital.proposal_id,
    )

    first = await manager.release(
        commitment.commitment_id
    )

    second = await manager.release(
        commitment.commitment_id
    )

    assert first.status == "released"

    assert second.status == "released"

    assert second.reservation_id == (
        commitment.reservation_id
    )

    hospital = commander.registry.get("HOSP-01")

    assert (
        hospital.commitment_agent.active_commitments
        == set()
    )


# ==============================================
# Test 8: Invalid commitment transition
# ==============================================

@pytest.mark.asyncio
async def test_released_commitment_cannot_reactivate():

    commander, manager, plan = (
        await prepare_environment()
    )

    commitment = await manager.request(
        plan.plan_id,
        plan.hospital.proposal_id,
    )

    await manager.release(
        commitment.commitment_id
    )

    with pytest.raises(ValueError):

        commander.state.update_commitment(
            commitment.commitment_id,
            "accepted",
        )

    assert commander.state.get_commitment(
        commitment.commitment_id
    ).status == "released"


# ==============================================
# Test 9: Cancelled commitment exchange
# ==============================================

@pytest.mark.asyncio
async def test_cancelled_request_preserves_uncertainty():

    commander, manager, plan = (
        await prepare_environment()
    )

    hospital = commander.registry.get("HOSP-01")

    hospital.commitment_agent.mode = "lost_ack"

    operation = asyncio.create_task(

        manager.request(
            plan.plan_id,
            plan.hospital.proposal_id,
        )
    )

    # Wait until the mock hospital actually
    # holds the reservation.

    async with asyncio.timeout(0.5):

        while not hospital.commitment_agent.active_commitments:

            await asyncio.sleep(0)

    operation.cancel()

    with pytest.raises(asyncio.CancelledError):

        await operation

    stored = commander.state.list_commitments(
        plan.plan_id
    )[0]

    assert stored.status == "failed"

    assert manager.is_quarantined(
        "HOSP-01"
    )

    released = await manager.release(
        stored.commitment_id
    )

    assert released.status == "released"

    assert not manager.is_quarantined(
        "HOSP-01"
    )
