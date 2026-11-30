import asyncio
from uuid import uuid4

import pytest

from common.base_agent import BaseAgent
from common.enums import AgentType, MessageType
from common.messages import AgentMessage

from commander.core import Commander
from commander.trace import EventType
from commander.router import (
    CommunicationError,
    AgentTimeoutError,
    InvalidResponseError,
)


class MockHospital(BaseAgent):

    def __init__(
        self,
        agent_id="HOSP-01",
        mode="success",
    ):

        super().__init__(
            agent_id,
            AgentType.HOSPITAL,
        )

        self.mode = mode

    async def handle_message(self, message):

        self.validate_recipient(message)

        if self.mode == "timeout":
            await asyncio.sleep(1)

        if self.mode == "exception":
            raise RuntimeError("Simulated agent failure")

        if self.mode == "refuse":

            return self.create_reply(
                message,
                MessageType.REFUSE,
                payload={"reason": "Hospital full"},
            )

        response = self.create_reply(
            message,
            MessageType.PROPOSE,
            capacity=2,
        )

        if self.mode == "wrong_conversation":
            response.conversation_id = "INVALID"

        if self.mode == "wrong_reference":
            response.in_reply_to = uuid4()

        if self.mode == "wrong_sender":
            response.agent_id = "HOSP-999"

        return response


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
async def test_successful_message_routing():

    commander = Commander()

    commander.register_agent(MockHospital())

    request = make_request()

    response = await commander.router.send(request)

    assert response.message_type == MessageType.PROPOSE
    assert response.capacity == 2
    assert response.in_reply_to == request.message_id

    events = commander.trace.list_events(
        conversation_id="CONV-001"
    )

    assert len(events) == 2

    assert events[0].event_type == EventType.MESSAGE_SENT
    assert events[1].event_type == EventType.MESSAGE_RECEIVED

    assert events[0].message_id == request.message_id
    assert events[1].message_id == response.message_id


@pytest.mark.asyncio
async def test_valid_agent_refusal():

    commander = Commander()

    commander.register_agent(
        MockHospital(mode="refuse")
    )

    response = await commander.router.send(
        make_request()
    )

    assert response.message_type == MessageType.REFUSE

    assert response.payload["reason"] == "Hospital full"

    assert not commander.trace.list_events(
        event_type=EventType.FAILURE
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode",
    [
        "wrong_conversation",
        "wrong_reference",
        "wrong_sender",
    ],
)
async def test_invalid_response_rejected(mode):

    commander = Commander()

    commander.register_agent(
        MockHospital(mode=mode)
    )

    with pytest.raises(InvalidResponseError):

        await commander.router.send(
            make_request()
        )

    rejected = commander.trace.list_events(
        event_type=EventType.MESSAGE_REJECTED
    )

    assert len(rejected) == 1

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_RECEIVED
    )


@pytest.mark.asyncio
async def test_unknown_recipient_rejected():

    commander = Commander()

    with pytest.raises(CommunicationError):

        await commander.router.send(
            make_request()
        )

    assert len(
        commander.trace.list_events(
            event_type=EventType.MESSAGE_REJECTED
        )
    ) == 1


@pytest.mark.asyncio
async def test_agent_timeout():

    commander = Commander()

    commander.register_agent(
        MockHospital(mode="timeout")
    )

    with pytest.raises(AgentTimeoutError):

        await commander.router.send(
            make_request(),
            timeout=0.01,
        )

    failures = commander.trace.list_events(
        event_type=EventType.FAILURE
    )

    assert len(failures) == 1

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_RECEIVED
    )


@pytest.mark.asyncio
async def test_invalid_commander_identity():

    commander = Commander()

    commander.register_agent(MockHospital())

    with pytest.raises(CommunicationError):

        await commander.router.send(
            make_request(agent_id="INVALID-CMD")
        )

    assert not commander.trace.list_events(
        event_type=EventType.MESSAGE_SENT
    )


@pytest.mark.asyncio
async def test_agent_execution_failure():

    commander = Commander()

    commander.register_agent(
        MockHospital(mode="exception")
    )

    with pytest.raises(CommunicationError):

        await commander.router.send(
            make_request()
        )

    failures = commander.trace.list_events(
        event_type=EventType.FAILURE
    )

    assert len(failures) == 1

    assert "Simulated agent failure" in (
        failures[0].description
    )
