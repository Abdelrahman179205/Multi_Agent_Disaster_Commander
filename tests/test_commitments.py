import asyncio

import pytest

from common.base_agent import BaseAgent
from common.enums import AgentType, MessageType, TaskType
from common.models import Commitment

from commander.core import Commander
from commander.commitments import CommitmentProtocol
from commander.trace import EventType

from tests.test_common import make_response_plan


class MockCommitmentAgent(BaseAgent):

    def __init__(
        self,
        agent_id,
        agent_type,
        mode="valid",
    ):

        super().__init__(
            agent_id,
            agent_type,
        )

        self.mode = mode
        self.active_commitments = set()
        self.released_commitments = set()

    async def handle_message(self, message):

        self.validate_recipient(message)

        action = message.payload["action"]

        commitment_id = message.payload[
            "commitment_id"
        ]

        acknowledgment = {
            field: message.payload[field]

            for field in (
                "action",
                "commitment_id",
                "plan_id",
                "proposal_id",
            )
        }

        if action == "release":

            if self.mode == "release_refused":

                return self.create_reply(
                    message,
                    MessageType.REFUSE,
                    payload={
                        **acknowledgment,
                        "reason": "Release failed",
                    },
                )

            self.active_commitments.discard(
                commitment_id
            )

            self.released_commitments.add(
                commitment_id
            )

            return self.create_reply(
                message,
                MessageType.ACCEPT,
                payload=acknowledgment,
            )

        if (
            self.mode == "refuse"
            or commitment_id
            in self.released_commitments
        ):

            return self.create_reply(
                message,
                MessageType.REFUSE,
                payload={
                    **acknowledgment,
                    "reason": "Resource unavailable",
                },
            )

        # Simulate an idempotent resource reservation.

        self.active_commitments.add(
            commitment_id
        )

        if self.mode == "lost_ack":

            await asyncio.sleep(1)

        if (
            self.agent_type == AgentType.HOSPITAL
            and self.mode != "missing_reservation"
        ):

            acknowledgment["reservation_id"] = (
                f"BED-{commitment_id}"
            )

        if self.mode == "wrong_id":

            acknowledgment["commitment_id"] = (
                "INVALID"
            )

        return self.create_reply(
            message,
            MessageType.ACCEPT,
            payload=acknowledgment,
        )


def make_environment(
    role="hospital",
    mode="valid",
):

    commander = Commander()

    plan = make_response_plan()

    roles = {
        "rescue": (
            plan.rescue,
            AgentType.RESCUE,
            TaskType.PATIENT_EXTRACTION,
        ),

        "vehicle": (
            plan.vehicle,
            AgentType.EMERGENCY_VEHICLE,
            TaskType.PATIENT_TRANSPORT,
        ),

        "route": (
            plan.route,
            AgentType.ROAD_TRAFFIC,
            TaskType.ROUTE_PLANNING,
        ),

        "hospital": (
            plan.hospital,
            AgentType.HOSPITAL,
            TaskType.HOSPITAL_RESERVATION,
        ),
    }

    proposal, agent_type, task = roles[role]

    agent = MockCommitmentAgent(
        proposal.agent_id,
        agent_type,
        mode,
    )

    commander.register_agent(agent)

    commitment = Commitment(
        plan_id=plan.plan_id,
        proposal_id=proposal.proposal_id,
        agent=agent_type,
        agent_id=proposal.agent_id,
        task=task,
    )

    protocol = CommitmentProtocol(
        router=commander.router,
        trace=commander.trace,
        commander_id=commander.agent_id,
    )

    return (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    ["rescue", "vehicle", "route", "hospital"],
)
async def test_commitment_acceptance_and_release(role):

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment(role=role)

    outcome = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert outcome.status == "accepted"

    assert len(agent.active_commitments) == 1

    if role == "hospital":

        assert outcome.reservation_id is not None

    # Retry using the same commitment ID.

    retry = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert retry.status == "accepted"

    assert retry.reservation_id == (
        outcome.reservation_id
    )

    assert len(agent.active_commitments) == 1

    commitment.status = "accepted"
    commitment.reservation_id = (
        outcome.reservation_id
    )

    released = await protocol.release_commitment(
        plan,
        commitment,
    )

    assert released.status == "released"

    assert agent.active_commitments == set()

    # Repeated release must remain harmless.

    repeated = await protocol.release_commitment(
        plan,
        commitment,
    )

    assert repeated.status == "released"

    assert agent.active_commitments == set()

    events = commander.trace.list_events(
        event_type=EventType.COMMITMENT_UPDATED
    )

    assert len(events) == 4

    assert events[-1].details["outcome"] == (
        "released"
    )


@pytest.mark.asyncio
async def test_commitment_refusal():

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment(mode="refuse")

    outcome = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert outcome.status == "refused"
    assert outcome.reason == "Resource unavailable"

    assert agent.active_commitments == set()


@pytest.mark.asyncio
async def test_lost_acknowledgment_recovery():

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment(mode="lost_ack")

    outcome = await protocol.request_commitment(
        plan,
        commitment,
        timeout=0.05,
    )

    assert outcome.status == "unknown"

    # The reservation exists despite the timeout.

    assert len(agent.active_commitments) == 1

    assert outcome.reservation_id is None

    released = await protocol.release_commitment(
        plan,
        commitment,
    )

    assert released.status == "released"

    assert agent.active_commitments == set()

    # A delayed or repeated commit must not recreate
    # the released reservation.

    retry = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert retry.status == "refused"

    assert agent.active_commitments == set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    ["missing_reservation", "wrong_id"],
)
async def test_invalid_commitment_acknowledgment(mode):

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment(mode=mode)

    outcome = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert outcome.status == "unknown"

    assert outcome.reason is not None

    # An invalid acknowledgment does not establish
    # that the resource is free.

    assert len(agent.active_commitments) == 1

    released = await protocol.release_commitment(
        plan,
        commitment,
    )

    assert released.status == "released"

    assert agent.active_commitments == set()


@pytest.mark.asyncio
async def test_failed_release_remains_unknown():

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment()

    outcome = await protocol.request_commitment(
        plan,
        commitment,
    )

    assert outcome.status == "accepted"

    commitment.status = "accepted"
    commitment.reservation_id = (
        outcome.reservation_id
    )

    agent.mode = "release_refused"

    released = await protocol.release_commitment(
        plan,
        commitment,
    )

    assert released.status == "unknown"

    assert len(agent.active_commitments) == 1


@pytest.mark.asyncio
async def test_mismatched_commitment_rejected():

    (
        commander,
        protocol,
        plan,
        commitment,
        agent,
    ) = make_environment()

    commitment.agent_id = "HOSP-999"

    with pytest.raises(ValueError):

        await protocol.request_commitment(
            plan,
            commitment,
        )

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_SENT
    )

    assert agent.active_commitments == set()
