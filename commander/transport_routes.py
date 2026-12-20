"""Trusted, post-pickup route-in-force records. Original proposals stay immutable."""
from dataclasses import dataclass
from math import isfinite
from uuid import UUID

from common.enums import TaskStatus
from commander.trace import EventType


@dataclass(frozen=True)
class TransportRouteRecord:
    plan_id: UUID
    revision: int
    route: tuple[str, ...]
    location: str
    remaining_eta: float

    @property
    def remaining_route(self) -> tuple[str, ...]:
        return self.route[self.route.index(self.location):]

    def snapshot(self) -> dict:
        return {"plan_id": str(self.plan_id), "revision": self.revision,
                "transport_route": list(self.route), "location": self.location,
                "remaining_route": list(self.remaining_route),
                "remaining_eta": self.remaining_eta, "pickup_completed": True}


@dataclass(frozen=True)
class ApproachRouteRecord:
    plan_id: UUID
    revision: int
    pickup_route: tuple[str, ...]
    transport_route: tuple[str, ...]
    location: str
    pickup_completed: bool
    remaining_eta: float

    @property
    def remaining_route(self):
        if self.pickup_completed:
            return self.transport_route[self.transport_route.index(self.location):]
        return self.pickup_route[self.pickup_route.index(self.location):][:-1] + self.transport_route

    def snapshot(self):
        return {"plan_id": str(self.plan_id), "revision": self.revision,
                "pickup_route": list(self.pickup_route), "transport_route": list(self.transport_route),
                "location": self.location, "pickup_completed": self.pickup_completed,
                "remaining_route": list(self.remaining_route), "remaining_eta": self.remaining_eta}


class TransportRoutes:
    """In-memory store; only the trusted simulation adapter writes under the lock."""

    def __init__(self, state, trace):
        self.state = state
        self.trace = trace
        self._records: dict[UUID, TransportRouteRecord] = {}
        self._approaches: dict[UUID, ApproachRouteRecord] = {}

    def reset(self, plan_id: UUID) -> None:
        """Forget the old route after the plan itself was amended."""
        self._records.pop(plan_id, None)
        self._approaches.pop(plan_id, None)

    def get(self, plan_id: UUID) -> TransportRouteRecord | None:
        return self._records.get(plan_id)

    def record(self, plan_id: UUID, *, revision: int, route, location: str,
               remaining_eta: float, closed_segments) -> TransportRouteRecord:
        plan = self.state.get_plan(plan_id)
        if plan.status != TaskStatus.CONFIRMED or not self.state.has_full_commitment_bundle(plan_id):
            raise ValueError("Route synchronization requires a confirmed, committed plan")
        patient = self.state.get_patient(plan.case_id, plan.patient_id)
        if not patient.extracted or not patient.ready_for_transport or patient.delivered:
            raise ValueError("Route synchronization requires an extracted, undelivered patient")
        if type(revision) is not int or revision < 0:
            raise ValueError("Invalid route revision")
        if not isinstance(route, (tuple, list)) or not route:
            raise ValueError("Invalid transport route")
        if any(not isinstance(n, str) or not n or n.strip() != n for n in route):
            raise ValueError("Invalid transport route location")
        route = tuple(route)
        if len(set(route)) != len(route) or location not in route or route[-1] != plan.hospital.location:
            raise ValueError("Invalid transport route endpoints or repeated location")
        if (isinstance(remaining_eta, bool) or not isinstance(remaining_eta, (int, float))
                or not isfinite(remaining_eta) or remaining_eta < 0):
            raise ValueError("Invalid remaining ETA")
        if revision == 0 and route != tuple(plan.route.transport_route):
            raise ValueError("Revision zero must preserve the accepted route")
        approach = self._approaches.get(plan_id)
        if approach is not None:
            if revision < approach.revision:
                raise ValueError("Stale route revision")
            if revision == approach.revision and route != approach.transport_route:
                raise ValueError("Conflicting route for the same revision")
        old = self.get(plan_id)
        if old is not None:
            if revision < old.revision:
                raise ValueError("Stale route revision")
            if revision == old.revision:
                if route != old.route:
                    raise ValueError("Conflicting route for the same revision")
                if route.index(location) < route.index(old.location):
                    raise ValueError("Vehicle progress cannot move backwards")
        record = TransportRouteRecord(plan_id, revision, route, location, float(remaining_eta))
        remaining = record.remaining_route
        if set(zip(remaining, remaining[1:])) & closed_segments:
            raise ValueError("Remaining route contains a Commander-known closed segment")
        if len(remaining) == 1 and record.remaining_eta != 0:
            raise ValueError("Arrival requires zero remaining ETA")
        if record == old:
            return old
        self._records[plan_id] = record
        self.trace.record(EventType.ROUTE_RECONCILED, "Verified transport route in force",
                          case_id=plan.case_id, patient_id=plan.patient_id,
                          conversation_id=plan.conversation_id, agent_id=plan.route.agent_id,
                          details=record.snapshot())
        return record

    def record_approach(self, record: ApproachRouteRecord, *, closed_segments):
        plan = self.state.get_plan(record.plan_id)
        if plan.status != TaskStatus.CONFIRMED or not self.state.has_full_commitment_bundle(plan.plan_id):
            raise ValueError("Approach requires a confirmed, committed plan")
        patient = self.state.get_patient(plan.case_id, plan.patient_id)
        if patient.delivered or self.get(plan.plan_id) is not None:
            raise ValueError("Approach cannot replace an active transport record")
        if type(record.revision) is not int or record.revision < 0:
            raise ValueError("Invalid approach revision")
        pickup, transport = record.pickup_route, record.transport_route
        if (not pickup or not transport or pickup[-1] != self.state.route_anchor(plan)[1]
                or transport[-1] != plan.hospital.location
                or (not record.pickup_completed and transport[0] != pickup[-1])
                or record.location not in (transport if record.pickup_completed else pickup)):
            raise ValueError("Invalid approach route endpoints")
        if not isfinite(record.remaining_eta) or record.remaining_eta < 0:
            raise ValueError("Invalid approach ETA")
        if record.revision == 0 and (pickup != tuple(plan.route.pickup_route)
                or transport != tuple(plan.route.transport_route)):
            raise ValueError("Revision zero must preserve the accepted route")
        old = self._approaches.get(plan.plan_id)
        if old is not None:
            if record.revision < old.revision or (old.pickup_completed and not record.pickup_completed):
                raise ValueError("Stale approach progress")
            if record.revision == old.revision and (pickup != old.pickup_route or transport != old.transport_route):
                raise ValueError("Conflicting approach revision")
            if record.revision == old.revision and record.pickup_completed == old.pickup_completed:
                leg = transport if record.pickup_completed else pickup
                if leg.index(record.location) < leg.index(old.location):
                    raise ValueError("Approach progress cannot move backwards")
        remaining = record.remaining_route
        if set(zip(remaining, remaining[1:])) & closed_segments:
            raise ValueError("Remaining approach contains a closed segment")
        if record != old:
            self._approaches[plan.plan_id] = record
            self.trace.record(EventType.ROUTE_RECONCILED, "Verified pickup and transport route in force",
                              case_id=plan.case_id, patient_id=plan.patient_id,
                              conversation_id=plan.conversation_id, agent_id=plan.route.agent_id,
                              details=record.snapshot())
        return record

    def segments(self, plan) -> set[tuple[str, str]]:
        record = self.get(plan.plan_id) or self._approaches.get(plan.plan_id)
        if record is not None and plan.status == TaskStatus.CONFIRMED:
            remaining = record.remaining_route
            return set(zip(remaining, remaining[1:]))
        return (set(zip(plan.route.pickup_route, plan.route.pickup_route[1:])) |
                set(zip(plan.route.transport_route, plan.route.transport_route[1:])))

    def snapshot(self) -> list[dict]:
        records = {**self._approaches, **self._records}
        return [records[k].snapshot() for k in sorted(records, key=str)]
