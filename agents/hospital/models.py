"""Local data models for the Hospital Agent (Member 4).

These records live inside the owning agent. Only the shared contract
models (HospitalProposal, AgentMessage) cross the agent boundary.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from common.enums import PatientPriority

# Higher number = more urgent. Used to decide which reservation is revoked
# first when beds disappear (the least urgent patient loses the bed first).
PRIORITY_RANK = {
    PatientPriority.LOW: 0,
    PatientPriority.MEDIUM: 1,
    PatientPriority.HIGH: 2,
    PatientPriority.CRITICAL: 3,
}

URGENT_PRIORITIES = frozenset({PatientPriority.CRITICAL, PatientPriority.HIGH})


class ReservationState(StrEnum):
    HELD = "held"            # bed is held for the patient (counts against capacity)
    ADMITTED = "admitted"    # patient handed over, bed is occupied
    RELEASED = "released"    # Commander released the commitment, bed is free again
    REVOKED = "revoked"      # hospital lost the bed (capacity change), bed is not held


@dataclass(frozen=True)
class HospitalProfile:
    """Static description of one hospital."""

    hospital_id: str
    location: str
    total_beds: int
    accepted_priorities: frozenset = frozenset(PatientPriority)
    # Beds that only CRITICAL / HIGH patients may take. A LOW or MEDIUM
    # patient is "not suitable" when only this many beds (or fewer) are left.
    urgent_reserve: int = 1
    name: str = ""


@dataclass
class Reservation:
    """One bed commitment made on behalf of the Commander."""

    reservation_id: str
    commitment_id: str
    plan_id: str
    proposal_id: str
    case_id: str
    patient_id: str
    conversation_id: str
    priority: PatientPriority
    sequence: int
    state: ReservationState = ReservationState.HELD
    revoked_reason: str | None = None

    def to_dict(self) -> dict:
        return {
            "reservation_id": self.reservation_id,
            "commitment_id": self.commitment_id,
            "plan_id": self.plan_id,
            "proposal_id": self.proposal_id,
            "case_id": self.case_id,
            "patient_id": self.patient_id,
            "conversation_id": self.conversation_id,
            "priority": self.priority.value,
            "state": self.state.value,
            "revoked_reason": self.revoked_reason,
        }


@dataclass(frozen=True)
class IssuedProposal:
    """What this agent offered, so that a later commit can be checked against it."""

    proposal_id: str
    case_id: str
    patient_id: str
    conversation_id: str
    priority: PatientPriority
    surge: bool = False


@dataclass
class HospitalEvent:
    """One line of the hospital's local history (shown on the dashboard)."""

    event: str
    detail: str = ""
    sim_time: float | None = None

    def to_dict(self) -> dict:
        return {"event": self.event, "detail": self.detail, "sim_time": self.sim_time}


@dataclass
class AdmittedPatient:
    patient_id: str
    case_id: str
    reservation_id: str
    priority: PatientPriority
    sim_time: float | None = None
    history: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "patient_id": self.patient_id,
            "case_id": self.case_id,
            "reservation_id": self.reservation_id,
            "priority": self.priority.value,
            "sim_time": self.sim_time,
        }


DEFAULT_PROFILES = {
    "HOSP-01": HospitalProfile(
        hospital_id="HOSP-01", location="LOCATION-HOSP-01", total_beds=3,
        urgent_reserve=1, name="Central Trauma Hospital"),
    "HOSP-02": HospitalProfile(
        hospital_id="HOSP-02", location="LOCATION-HOSP-02", total_beds=2,
        urgent_reserve=1, name="General Hospital"),
}
