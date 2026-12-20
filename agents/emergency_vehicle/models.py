"""Private models for the Emergency Vehicle Agent (Member 3).

These complement, and never replace, the shared models in common/.
Integration contract section 11 allows agents to keep additional private
models for their own implementation.
"""

from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from common.enums import AgentStatus
from common.models import Identifier, Minutes

AMBULANCE_CAPACITY = 1


class TransportPhase(StrEnum):
    """Local execution lifecycle of one ambulance."""

    AVAILABLE = "available"
    ASSIGNED = "assigned"
    EN_ROUTE_TO_PICKUP = "en_route_to_pickup"
    AT_PICKUP = "at_pickup"
    TRANSPORTING = "transporting"
    AT_HOSPITAL = "at_hospital"
    OUT_OF_SERVICE = "out_of_service"


ALLOWED_TRANSITIONS: dict[TransportPhase, frozenset[TransportPhase]] = {
    TransportPhase.AVAILABLE: frozenset({
        TransportPhase.ASSIGNED,
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.ASSIGNED: frozenset({
        TransportPhase.EN_ROUTE_TO_PICKUP,
        TransportPhase.AVAILABLE,          # released before departure
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.EN_ROUTE_TO_PICKUP: frozenset({
        TransportPhase.AT_PICKUP,
        TransportPhase.AVAILABLE,          # recalled while en route
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.AT_PICKUP: frozenset({
        TransportPhase.TRANSPORTING,
        TransportPhase.AVAILABLE,          # released before loading
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.TRANSPORTING: frozenset({
        TransportPhase.AT_HOSPITAL,
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.AT_HOSPITAL: frozenset({
        TransportPhase.AVAILABLE,          # handover complete
        TransportPhase.TRANSPORTING,       # sent on to another hospital
        TransportPhase.OUT_OF_SERVICE,
    }),
    TransportPhase.OUT_OF_SERVICE: frozenset({
        TransportPhase.AVAILABLE,
        # Resuming a mission with the patient on board after repair.
        TransportPhase.EN_ROUTE_TO_PICKUP,
        TransportPhase.AT_PICKUP,
        TransportPhase.TRANSPORTING,
        TransportPhase.AT_HOSPITAL,
    }),
}

# Registry status that each phase should be reported as.
PHASE_AGENT_STATUS: dict[TransportPhase, AgentStatus] = {
    TransportPhase.AVAILABLE: AgentStatus.AVAILABLE,
    # Committed but not yet moving: the Commander already treats the
    # ambulance as exclusive, so it remains AVAILABLE in the registry.
    TransportPhase.ASSIGNED: AgentStatus.AVAILABLE,
    TransportPhase.EN_ROUTE_TO_PICKUP: AgentStatus.BUSY,
    TransportPhase.AT_PICKUP: AgentStatus.BUSY,
    TransportPhase.TRANSPORTING: AgentStatus.BUSY,
    TransportPhase.AT_HOSPITAL: AgentStatus.BUSY,
    TransportPhase.OUT_OF_SERVICE: AgentStatus.FAILED,
}


class InvalidTransitionError(ValueError):
    """Raised when a lifecycle action is not valid in the current phase."""


class RouteBlockedError(InvalidTransitionError):
    """Raised when travel is attempted on a blocked or invalid remaining route."""


class _PrivateModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


class PhaseTransition(_PrivateModel):
    previous: TransportPhase
    phase: TransportPhase
    location: Identifier
    sim_time: Minutes | None = None
    note: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RouteRevision(_PrivateModel):
    """One locally applied route change, kept for audit.

    ETAs are the remaining travel times from from_location at the time of
    the revision. Before pickup both legs are replaced; after pickup only
    the transport leg is.
    """

    revision: int = Field(ge=1)
    from_location: Identifier
    pickup_completed: bool
    pickup_route: list[Identifier]
    transport_route: list[Identifier] = Field(min_length=1)
    pickup_eta: Minutes
    transport_eta: Minutes
    reasons: list[str] = Field(default_factory=list)
    sim_time: Minutes | None = None


class Mission(_PrivateModel):
    """One accepted transport commitment and its execution progress."""

    commitment_id: Identifier
    plan_id: Identifier
    proposal_id: Identifier
    case_id: Identifier
    patient_id: Identifier
    conversation_id: Identifier

    pickup_location: Identifier
    hospital_id: Identifier
    hospital_location: Identifier

    pickup_route: list[Identifier] = Field(min_length=1)
    transport_route: list[Identifier] = Field(min_length=1)
    pickup_eta: Minutes
    transport_eta: Minutes

    route_agent_id: Identifier

    # True from loading until handover; release is refused while True.
    patient_on_board: bool = False

    # Route safety (Phase 4). pickup_completed is set on arrival at the
    # pickup; from then on only the transport leg is ever considered.
    pickup_completed: bool = False
    route_blocked: bool = False
    blocked_reasons: list[str] = Field(default_factory=list)
    route_revision: int = Field(default=0, ge=0)
    route_updates: list[RouteRevision] = Field(default_factory=list)

    assigned_at: Minutes | None = None
    departed_at: Minutes | None = None
    arrived_pickup_at: Minutes | None = None
    patient_loaded_at: Minutes | None = None
    arrived_hospital_at: Minutes | None = None
    completed_at: Minutes | None = None

    outcome: str | None = None  # "completed", "released" or None while active


class IssuedProposal(_PrivateModel):
    """A VehicleProposal this ambulance sent, used to verify commitments."""

    proposal_id: Identifier
    case_id: Identifier
    patient_id: Identifier
    conversation_id: Identifier
    location: Identifier
    available: bool
