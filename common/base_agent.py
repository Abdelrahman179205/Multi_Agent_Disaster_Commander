from abc import ABC, abstractmethod

from pydantic import JsonValue

from common.enums import (
    AgentType,
    AgentStatus,
    MessageType,
    TaskStatus,
    HazardStatus,
)
from common.messages import AgentMessage


class BaseAgent(ABC):

    def __init__(
        self,
        agent_id: str,
        agent_type: AgentType,
    ) -> None:

        if not agent_id.strip():
            raise ValueError("Agent ID cannot be empty")

        self.agent_id = agent_id.strip()
        self.agent_type = AgentType(agent_type)
        self.status = AgentStatus.AVAILABLE

    def validate_recipient(
        self,
        message: AgentMessage,
    ) -> None:

        if message.recipient != self.agent_type:
            raise ValueError(
                "Message addressed to a different agent type"
            )

        if message.recipient_id != self.agent_id:
            raise ValueError(
                "Message addressed to a different agent instance"
            )

    @abstractmethod
    async def handle_message(
        self,
        message: AgentMessage,
    ) -> AgentMessage:
        """
        Process an incoming request and return a response.

        Each operational agent must implement this method
        according to its own responsibilities.
        """
        raise NotImplementedError

    def create_reply(
        self,
        request: AgentMessage,
        message_type: MessageType,
        *,
        eta: float | None = None,
        capacity: int | None = None,
        status: AgentStatus | TaskStatus | HazardStatus | None = None,
        payload: dict[str, JsonValue] | None = None,
    ) -> AgentMessage:

        self.validate_recipient(request)

        return AgentMessage(
            conversation_id=request.conversation_id,
            case_id=request.case_id,
            in_reply_to=request.message_id,

            agent=self.agent_type,
            agent_id=self.agent_id,

            recipient=request.agent,
            recipient_id=request.agent_id,

            message_type=message_type,
            task=request.task,

            task_id=request.task_id,
            patient_id=request.patient_id,

            eta=eta,
            capacity=capacity,
            status=status,

            payload=payload if payload is not None else {},
        )
