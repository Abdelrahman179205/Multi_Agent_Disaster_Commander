from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from common.enums import (
    AgentType,
    HazardStatus,
    PatientPriority,
    TaskType,
    TaskStatus,
)


# Common validated field types

Identifier = Annotated[str, Field(min_length=1)]

Minutes = Annotated[
    float,
    Field(ge=0, allow_inf_nan=False),
]

Capacity = Annotated[
    int,
    Field(ge=0, strict=True),
]


class SharedModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


# Patient and incident models

class Patient(SharedModel):
    patient_id: Identifier
    priority: PatientPriority
    location: Identifier
    access_requirements: list[Identifier] = Field(default_factory=lambda: ["standard"])

    extracted: bool = False
    ready_for_transport: bool = False
    delivered: bool = False


class Incident(SharedModel):
    case_id: Identifier
    description: Identifier
    location: Identifier

    hazard_status: HazardStatus = HazardStatus.UNSAFE

    safe_zones: list[Identifier] = Field(
        default_factory=list
    )

    patients: list[Patient] = Field(
        default_factory=list
    )


# Task model

class Task(SharedModel):
    task_id: UUID = Field(default_factory=uuid4)

    case_id: Identifier
    patient_id: Identifier | None = None

    task_type: TaskType
    status: TaskStatus = TaskStatus.PENDING

    assigned_agent_id: Identifier | None = None


# Base proposal model

class Proposal(SharedModel):
    proposal_id: UUID = Field(default_factory=uuid4)

    case_id: Identifier
    patient_id: Identifier
    conversation_id: Identifier

    agent_id: Identifier


# Rescue agent proposal

class RescueProposal(Proposal):
    ready: bool
    extraction_eta: Minutes


# Emergency vehicle agent proposal

class VehicleProposal(Proposal):
    available: bool
    location: Identifier
    capacity: Capacity = 1


# Road and traffic agent proposal

class RouteProposal(Proposal):
    vehicle_id: Identifier
    hospital_id: Identifier

    pickup_route: list[Identifier] = Field(
        min_length=1
    )

    transport_route: list[Identifier] = Field(
        min_length=1
    )

    pickup_eta: Minutes
    transport_eta: Minutes

    feasible: bool = True


# Hospital agent proposal

class HospitalProposal(Proposal):
    available_beds: Capacity
    suitable: bool
    location: Identifier


# Response plan

class ResponsePlan(SharedModel):
    plan_id: UUID = Field(default_factory=uuid4)

    case_id: Identifier
    patient_id: Identifier
    conversation_id: Identifier

    rescue: RescueProposal
    vehicle: VehicleProposal
    route: RouteProposal
    hospital: HospitalProposal

    status: TaskStatus = TaskStatus.PENDING

    @property
    def estimated_total_eta(self) -> float:
        pickup_ready = max(
            self.rescue.extraction_eta,
            self.route.pickup_eta,
        )

        return pickup_ready + self.route.transport_eta


# Agent commitment model

class Commitment(SharedModel):
    commitment_id: UUID = Field(default_factory=uuid4)

    plan_id: UUID
    proposal_id: UUID

    agent: AgentType
    agent_id: Identifier
    task: TaskType

    status: Literal[
        "pending",
        "accepted",
        "refused",
        "released",
        "failed",
    ] = "pending"

    reservation_id: Identifier | None = None
