"""Private data model of the Incident and Mitigation Agent (Member 2).

The shared ``Incident`` and ``Patient`` models in ``common.models`` describe
what the Commander needs. This module adds the agent's own, richer picture
of the scene:

* hazards (gas leak, structural collapse, ...) and their mitigation state,
* entry routes into each zone (open or blocked),
* zones explicitly cleared by the mitigation team,
* victim reports received from the scene.

From that picture the scene derives the two facts the Commander uses as a
hard safety constraint (contract v0.4, ``hazard_changed``):

* ``hazard_status``: UNSAFE, MITIGATING or SAFE
* ``safe_zones``: zones where rescue may enter (empty unless SAFE)

Derivation rules (conservative: safety is a constraint, not a preference)
--------------------------------------------------------------------------
1. Any active hazard whose mitigation has not started -> UNSAFE.
2. Otherwise, any active hazard still being mitigated  -> MITIGATING.
3. Otherwise (every hazard neutralised)                -> SAFE.
4. A zone is a safe zone only when the status is SAFE, the zone has been
   cleared by the mitigation team, and, if entry routes are registered for
   that zone, at least one of them is open.

The Commander's contract carries one hazard status per incident, so an
active hazard anywhere on the scene blocks entry everywhere. This is the
intended, conservative reading for a single urban incident.
"""

from enum import StrEnum
from uuid import uuid4

from pydantic import Field

from common.enums import HazardStatus, PatientPriority
from common.models import Capacity, Identifier, Incident, SharedModel


class HazardType(StrEnum):
    GAS_LEAK = "gas_leak"
    STRUCTURAL_COLLAPSE = "structural_collapse"
    FIRE = "fire"
    FLOODING = "flooding"
    ELECTRICAL = "electrical"
    CHEMICAL = "chemical"
    OTHER = "other"


class HazardSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class MitigationState(StrEnum):
    ACTIVE = "active"              # reported, nobody is working on it yet
    MITIGATING = "mitigating"      # mitigation team is working on it
    NEUTRALISED = "neutralised"    # no longer a danger


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8].upper()}"


class Hazard(SharedModel):
    hazard_id: Identifier = Field(default_factory=lambda: _new_id("HAZ"))
    hazard_type: HazardType
    severity: HazardSeverity = HazardSeverity.HIGH
    zones: list[Identifier] = Field(min_length=1)
    state: MitigationState = MitigationState.ACTIVE
    description: str = ""

    @property
    def is_dangerous(self) -> bool:
        return self.state != MitigationState.NEUTRALISED


class EntryRoute(SharedModel):
    route_id: Identifier
    zone: Identifier
    open: bool = True
    blocked_reason: str | None = None


class VictimReport(SharedModel):
    report_id: Identifier = Field(default_factory=lambda: _new_id("VIC"))
    zone: Identifier
    victim_count: Capacity = 1
    priority: PatientPriority | None = None
    patient_id: Identifier | None = None
    notes: str = ""
    sim_time: float | None = None


class SceneEvent(SharedModel):
    """One line of the agent's local history, for the dashboard and tests."""

    sim_time: float | None = None
    event: Identifier
    detail: str = ""
    hazard_status: HazardStatus
    safe_zones: list[Identifier] = Field(default_factory=list)


class IncidentScene:
    """Everything the agent knows about one incident (one case ID)."""

    def __init__(self, incident: Incident) -> None:
        self.incident = incident.model_copy(deep=True)
        self.hazards: dict[str, Hazard] = {}
        self.entry_routes: dict[str, EntryRoute] = {}
        self.cleared_zones: set[str] = set(incident.safe_zones)
        self.victim_reports: list[VictimReport] = []
        self.history: list[SceneEvent] = []

    @property
    def case_id(self) -> str:
        return self.incident.case_id

    # ----------------------------------------------
    # Derived safety facts
    # ----------------------------------------------

    def active_hazards(self) -> list[Hazard]:
        return [h for h in self.hazards.values() if h.is_dangerous]

    def hazard_status(self) -> HazardStatus:
        active = self.active_hazards()
        if any(h.state == MitigationState.ACTIVE for h in active):
            return HazardStatus.UNSAFE
        if active:
            return HazardStatus.MITIGATING
        if not self.hazards and not self.cleared_zones:
            # Nothing assessed yet: never assume a scene is safe.
            return HazardStatus.UNSAFE
        return HazardStatus.SAFE

    def zone_reachable(self, zone: str) -> bool:
        routes = [r for r in self.entry_routes.values() if r.zone == zone]
        return not routes or any(r.open for r in routes)

    def safe_zones(self) -> list[str]:
        if self.hazard_status() != HazardStatus.SAFE:
            return []
        return sorted(z for z in self.cleared_zones if self.zone_reachable(z))

    def is_safe_access(self, zone: str) -> bool:
        return zone in self.safe_zones()

    def hazards_in(self, zone: str) -> list[Hazard]:
        return [h for h in self.active_hazards() if zone in h.zones]

    def access_constraints(self, zone: str | None = None) -> list[str]:
        """Machine-readable reasons why rescue may not enter (empty = allowed)."""
        status = self.hazard_status()
        reasons: list[str] = []
        for hazard in self.active_hazards():
            reasons.append(f"hazard_{hazard.state.value}:{hazard.hazard_type.value}:"
                           f"{hazard.hazard_id}")
        if status == HazardStatus.UNSAFE and not self.hazards:
            reasons.append("scene_not_assessed")
        if zone is not None:
            if zone not in self.cleared_zones:
                reasons.append(f"zone_not_cleared:{zone}")
            if not self.zone_reachable(zone):
                reasons.append(f"no_open_entry_route:{zone}")
        return reasons

    def victim_count(self, zone: str | None = None) -> int:
        return sum(r.victim_count for r in self.victim_reports
                   if zone is None or r.zone == zone)

    def assessment(self, zone: str | None = None) -> dict:
        """JSON-compatible answer to 'what is the scene like right now?'."""
        data = {
            "case_id": self.case_id,
            "incident_location": self.incident.location,
            "hazard_status": self.hazard_status().value,
            "safe_zones": self.safe_zones(),
            "active_hazards": [h.model_dump(mode="json") for h in self.active_hazards()],
            "entry_routes": [r.model_dump(mode="json")
                             for r in sorted(self.entry_routes.values(),
                                             key=lambda r: r.route_id)],
            "cleared_zones": sorted(self.cleared_zones),
            "victim_reports": [r.model_dump(mode="json") for r in self.victim_reports],
            "reported_victims": self.victim_count(),
        }
        if zone is not None:
            constraints = self.access_constraints(zone)
            data["zone"] = zone
            data["safe_access"] = not constraints
            data["constraints"] = constraints
        else:
            data["constraints"] = self.access_constraints()
        return data

    def record(self, event: str, detail: str = "", *, sim_time: float | None = None) -> None:
        self.history.append(SceneEvent(sim_time=sim_time, event=event, detail=detail,
                                       hazard_status=self.hazard_status(),
                                       safe_zones=self.safe_zones()))
