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


class TransportRoutes:
    """In-memory store; only the trusted simulation adapter writes under the lock."""

    def __init__(self, state, trace):
        self.state = state
        self.trace = trace
        self._records: dict[UUID, TransportRouteRecord] = {}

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

    def segments(self, plan) -> set[tuple[str, str]]:
        record = self.get(plan.plan_id)
        if record is not None and plan.status == TaskStatus.CONFIRMED:
            remaining = record.remaining_route
            return set(zip(remaining, remaining[1:]))
        return (set(zip(plan.route.pickup_route, plan.route.pickup_route[1:])) |
                set(zip(plan.route.transport_route, plan.route.transport_route[1:])))

    def snapshot(self) -> list[dict]:
        return [self._records[k].snapshot() for k in sorted(self._records, key=str)]
