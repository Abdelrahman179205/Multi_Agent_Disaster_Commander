from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
)

from common.messages import AgentMessage


class EventType(StrEnum):
    AGENT_REGISTERED = "agent_registered"
    AGENT_REMOVED = "agent_removed"
    AGENT_STATUS_CHANGED = "agent_status_changed"

    INCIDENT_CREATED = "incident_created"
    HAZARD_UPDATED = "hazard_updated"
    PATIENT_UPDATED = "patient_updated"

    MESSAGE_SENT = "message_sent"
    MESSAGE_RECEIVED = "message_received"
    MESSAGE_REJECTED = "message_rejected"

    TASK_CREATED = "task_created"
    TASK_STATUS_CHANGED = "task_status_changed"

    PROPOSAL_RECEIVED = "proposal_received"
    PROPOSAL_REJECTED = "proposal_rejected"

    PLAN_SELECTED = "plan_selected"
    PLAN_REJECTED = "plan_rejected"
    PLAN_CONFIRMED = "plan_confirmed"
    PLAN_INVALIDATED = "plan_invalidated"

    COMMITMENT_UPDATED = "commitment_updated"

    FAILURE = "failure"
    REPLANNING_STARTED = "replanning_started"
    REPLANNING_COMPLETED = "replanning_completed"
    REPLANNING_FAILED = "replanning_failed"

    PATIENT_HANDOVER = "patient_handover"
    ROUTE_RECONCILED = "route_reconciled"
    VEHICLE_PROGRESS = "vehicle_progress"
    PLAN_COMPLETED = "plan_completed"
    RESCUE_STATUS_UPDATED = "rescue_status_updated"


class TraceEvent(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    event_id: UUID = Field(default_factory=uuid4)

    sequence: int = Field(ge=1)

    event_type: EventType

    description: str = Field(min_length=1)

    case_id: str | None = None
    conversation_id: str | None = None
    patient_id: str | None = None
    task_id: str | None = None

    agent_id: str | None = None
    recipient_id: str | None = None

    message_id: UUID | None = None

    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    simulation_time: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )

    details: dict[str, JsonValue] = Field(
        default_factory=dict
    )


class EventTrace:
    """
    Maintains an ordered history of coordination events.
    """

    def __init__(self) -> None:

        self._events: list[TraceEvent] = []
        self._next_sequence = 1
        self.clock = None  # Optional: returns the current simulated minute.

    def record(
        self,
        event_type: EventType,
        description: str,
        *,
        case_id: str | None = None,
        conversation_id: str | None = None,
        patient_id: str | None = None,
        task_id: str | None = None,
        agent_id: str | None = None,
        recipient_id: str | None = None,
        message_id: UUID | None = None,
        simulation_time: float | None = None,
        details: dict[str, JsonValue] | None = None,
    ) -> TraceEvent:

        event = TraceEvent(
            sequence=self._next_sequence,
            event_type=event_type,
            description=description,
            case_id=case_id,
            conversation_id=conversation_id,
            patient_id=patient_id,
            task_id=task_id,
            agent_id=agent_id,
            recipient_id=recipient_id,
            message_id=message_id,
            simulation_time=(
                self.clock()
                if simulation_time is None and self.clock is not None
                else simulation_time
            ),
            details=details if details is not None else {},
        )

        self._events.append(
            event.model_copy(deep=True)
        )

        self._next_sequence += 1

        return event.model_copy(deep=True)

    # Agent communication

    def record_message(
        self,
        message: AgentMessage,
        event_type: EventType,
        *,
        simulation_time: float | None = None,
    ) -> TraceEvent:

        if event_type not in {
            EventType.MESSAGE_SENT,
            EventType.MESSAGE_RECEIVED,
            EventType.MESSAGE_REJECTED,
        }:
            raise ValueError(
                "Invalid message trace event type"
            )

        return self.record(
            event_type=event_type,

            description=(
                f"{message.agent_id} -> "
                f"{message.recipient_id}: "
                f"{message.message_type.value}"
            ),

            case_id=message.case_id,
            conversation_id=message.conversation_id,
            patient_id=message.patient_id,
            task_id=message.task_id,

            agent_id=message.agent_id,
            recipient_id=message.recipient_id,

            message_id=message.message_id,

            simulation_time=simulation_time,

            details={
                "message": message.model_dump(mode="json")
            },
        )

    # Event retrieval and filtering

    def list_events(
        self,
        *,
        case_id: str | None = None,
        conversation_id: str | None = None,
        patient_id: str | None = None,
        agent_id: str | None = None,
        event_type: EventType | None = None,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> list[TraceEvent]:

        if after_sequence < 0:
            raise ValueError(
                "Sequence cannot be negative"
            )

        if limit is not None and limit < 1:
            raise ValueError(
                "Limit must be greater than zero"
            )

        events = [
            event
            for event in self._events

            if event.sequence > after_sequence

            and (
                case_id is None
                or event.case_id == case_id
            )

            and (
                conversation_id is None
                or event.conversation_id == conversation_id
            )

            and (
                patient_id is None
                or event.patient_id == patient_id
            )

            and (
                agent_id is None
                or event.agent_id == agent_id
                or event.recipient_id == agent_id
            )

            and (
                event_type is None
                or event.event_type == event_type
            )
        ]

        if limit is not None:
            events = events[:limit]

        return [
            event.model_copy(deep=True)
            for event in events
        ]

    def snapshot(self, **filters) -> list[dict]:

        return [
            event.model_dump(mode="json")
            for event in self.list_events(**filters)
        ]

    @property
    def latest_sequence(self) -> int:

        return self._next_sequence - 1

    def __len__(self) -> int:

        return len(self._events)
