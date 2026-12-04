"""Hospital Agent package (Member 4)."""

from agents.hospital.agent import HospitalAgent, HospitalError
from agents.hospital.integration import Member4Integration
from agents.hospital.models import (
    DEFAULT_PROFILES,
    AdmittedPatient,
    HospitalProfile,
    Reservation,
    ReservationState,
)

__all__ = [
    "DEFAULT_PROFILES",
    "AdmittedPatient",
    "HospitalAgent",
    "HospitalError",
    "HospitalProfile",
    "Member4Integration",
    "Reservation",
    "ReservationState",
]
