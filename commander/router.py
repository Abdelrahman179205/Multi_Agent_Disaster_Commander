import asyncio
import math

from common.enums import AgentType, MessageType
from common.messages import AgentMessage

from commander.registry import AgentRegistry
from commander.trace import EventTrace, EventType


class CommunicationError(Exception):
    """Base exception for agent communication failures."""


class AgentTimeoutError(CommunicationError):
    """Raised when an agent does not respond in time."""


class InvalidResponseError(CommunicationError):
    """Raised when an agent returns an invalid response."""


class MessageRouter:
    """
    Routes asynchronous messages between the Commander
    and registered operational agents.
    """

    ALLOWED_RESPONSES = {
        MessageType.REQUEST_FOR_PROPOSALS: {
            MessageType.PROPOSE,
            MessageType.REFUSE,
            MessageType.FAILURE,
        },

        MessageType.ACCEPT: {
            MessageType.ACCEPT,
            MessageType.REFUSE,
            MessageType.FAILURE,
        },

        MessageType.INFORM: {
            MessageType.ACCEPT,
            MessageType.REFUSE,
            MessageType.FAILURE,
            MessageType.STATUS_UPDATE,
        },
    }

    def __init__(
        self,
        registry: AgentRegistry,
        trace: EventTrace,
        commander_id: str = "CMD-01",
        default_timeout: float = 5.0,
    ) -> None:

        if (
            not math.isfinite(default_timeout)
            or default_timeout <= 0
        ):
            raise ValueError(
                "Timeout must be finite and positive"
            )

        self.registry = registry
        self.trace = trace
        self.commander_id = commander_id
        self.default_timeout = default_timeout

    # Trace communication problems.

    def _record_problem(
        self,
        request: AgentMessage,
        event_type: EventType,
        reason: str,
    ) -> None:

        self.trace.record(
            event_type=event_type,
            description=reason,
            case_id=request.case_id,
            conversation_id=request.conversation_id,
            patient_id=request.patient_id,
            task_id=request.task_id,
            agent_id=request.agent_id,
            recipient_id=request.recipient_id,
            message_id=request.message_id,
            details={
                "reason": reason,
                "request": request.model_dump(
                    mode="json"
                ),
            },
        )

    # Validate outgoing requests.

    def _validate_request(
        self,
        request: AgentMessage,
    ) -> None:

        if request.agent != AgentType.COMMANDER:
            raise CommunicationError(
                "Only Commander requests are supported"
            )

        if request.agent_id != self.commander_id:
            raise CommunicationError(
                "Invalid Commander identity"
            )

        if request.message_type not in self.ALLOWED_RESPONSES:
            raise CommunicationError(
                "Unsupported outgoing message type"
            )

        if not self.registry.exists(request.recipient_id):
            raise CommunicationError(
                f"Unknown recipient: {request.recipient_id}"
            )

        agent = self.registry.get(request.recipient_id)

        if agent.agent_type != request.recipient:
            raise CommunicationError(
                "Recipient type does not match registered agent"
            )

    # Validate incoming replies.

    def _validate_response(
        self,
        request: AgentMessage,
        response: AgentMessage,
    ) -> None:

        if not isinstance(response, AgentMessage):
            raise InvalidResponseError(
                "Response must be an AgentMessage"
            )

        checks = {
            "message ID":
                response.message_id != request.message_id,

            "reply reference":
                response.in_reply_to == request.message_id,

            "conversation ID":
                response.conversation_id
                == request.conversation_id,

            "case ID":
                response.case_id == request.case_id,

            "patient ID":
                response.patient_id == request.patient_id,

            "task ID":
                response.task_id == request.task_id,

            "task type":
                response.task == request.task,

            "sender type":
                response.agent == request.recipient,

            "sender ID":
                response.agent_id == request.recipient_id,

            "recipient type":
                response.recipient == request.agent,

            "recipient ID":
                response.recipient_id == request.agent_id,

            "message type":
                response.message_type
                in self.ALLOWED_RESPONSES[
                    request.message_type
                ],
        }

        for field, valid in checks.items():

            if not valid:
                raise InvalidResponseError(
                    f"Invalid response: {field} mismatch"
                )

    # Route an asynchronous request.

    async def send(
        self,
        request: AgentMessage,
        *,
        timeout: float | None = None,
    ) -> AgentMessage:

        timeout = (
            self.default_timeout
            if timeout is None
            else timeout
        )

        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(
                "Timeout must be finite and positive"
            )

        request = AgentMessage.model_validate(
            request.model_dump()
        )

        try:
            self._validate_request(request)

        except CommunicationError as exc:

            self._record_problem(
                request,
                EventType.MESSAGE_REJECTED,
                str(exc),
            )

            raise

        agent = self.registry.get(
            request.recipient_id
        )

        self.trace.record_message(
            request,
            EventType.MESSAGE_SENT,
        )

        try:

            response = await asyncio.wait_for(
                agent.handle_message(
                    request.model_copy(deep=True)
                ),
                timeout=timeout,
            )

        except TimeoutError as exc:

            reason = (
                f"Agent {agent.agent_id} "
                f"did not respond within {timeout} seconds"
            )

            self._record_problem(
                request,
                EventType.FAILURE,
                reason,
            )

            raise AgentTimeoutError(reason) from exc

        except Exception as exc:

            reason = (
                f"Agent {agent.agent_id} failed: {exc}"
            )

            self._record_problem(
                request,
                EventType.FAILURE,
                reason,
            )

            raise CommunicationError(reason) from exc

        try:

            self._validate_response(
                request,
                response,
            )

            response = AgentMessage.model_validate(
                response.model_dump()
            )

        except Exception as exc:

            self._record_problem(
                request,
                EventType.MESSAGE_REJECTED,
                str(exc),
            )

            raise InvalidResponseError(
                str(exc)
            ) from exc

        self.trace.record_message(
            response,
            EventType.MESSAGE_RECEIVED,
        )

        return response.model_copy(deep=True)
