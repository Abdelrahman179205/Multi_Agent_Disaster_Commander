"""Private rescue-team state used alongside the shared Commander models."""

from enum import StrEnum

from pydantic import Field

from common.models import Identifier, SharedModel


class RescuePhase(StrEnum):
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class RescueTeamProfile(SharedModel):
    agent_id: Identifier
    access_capabilities: set[Identifier] = Field(default_factory=lambda: {"standard"})


class RescueProgress(SharedModel):
    commitment_id: Identifier
    plan_id: Identifier
    case_id: Identifier
    patient_id: Identifier
    conversation_id: Identifier
    phase: RescuePhase
    progress: float = Field(ge=0, le=100, allow_inf_nan=False)
    scene_is_safe: bool = False
    access_requirements_met: bool = False
    patient_ready_for_transport: bool = False
    reason: str | None = None
