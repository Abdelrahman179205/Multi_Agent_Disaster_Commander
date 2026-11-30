from datetime import datetime, timezone
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from common.enums import (
    AgentType,
    MessageType,
    TaskType,
    TaskStatus,
    AgentStatus,
    HazardStatus,
)


class AgentMessage(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    # Message identification
    message_id: UUID = Field(default_factory=uuid4)
    conversation_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    in_reply_to: UUID | None = None

    # Sender and recipient
    agent: AgentType
    agent_id: str = Field(min_length=1)

    recipient: AgentType
    recipient_id: str = Field(min_length=1)

    # Communication protocol
    message_type: MessageType
    task: TaskType

    # Task identification
    task_id: str | None = Field(default=None, min_length=1)
    patient_id: str | None = Field(default=None, min_length=1)

    # Shared operational information
    eta: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )

    capacity: int | None = Field(
        default=None,
        ge=0,
        strict=True,
    )

    status: AgentStatus | TaskStatus | HazardStatus | None = None

    # Agent-specific information
    payload: dict[str, JsonValue] = Field(
        default_factory=dict
    )

    # Message timestamp in UTC
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
