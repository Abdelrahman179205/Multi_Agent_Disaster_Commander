"""Route safety supervisor for Member 3's agents.

Keeps every active ambulance mission consistent with ROAD-01's current road
conditions. It joins the two Member 3 agents locally and never talks to the
Commander itself; Commander communication stays with the agents' own
contract messages (flush_updates).

What it guarantees
------------------
* Each ambulance gets ROAD-01's network as its route checker, so the
  ambulance itself refuses to depart, drive, load or arrive over a closed
  or unavailable segment, even if review() is never called.
* review() checks each mission's REMAINING route from the ambulance's
  current location: pickup + transport legs before pickup, only the
  transport leg after pickup. A completed pickup leg is never considered.
* An affected mission gets the shortest alternative from its current
  location. The ambulance validates and applies it (route + remaining ETA),
  and ROAD-01 records it as the route in force.
* With no alternative, the mission is marked blocked. Patient custody and
  the commitment are untouched; the old route stays unusable, and the block
  is lifted only once the remaining route is verified drivable again.

Typical driver sequence (outside any agent's handle_message):

    supervisor.close_road("ZONE-C", "LOCATION-HOSP-02")   # local safety now
    await supervisor.flush()                               # Commander updates

The Commander's stored plan keeps its original route after a local reroute
(post-extraction it returns manual_required). See change request CR-B.
"""

from dataclasses import dataclass, field
from typing import Literal

from contextlib import asynccontextmanager

from agents.emergency_vehicle.agent import EmergencyVehicleAgent
from agents.emergency_vehicle.fleet import AmbulanceFleet
from agents.flush_guard import CommanderBusyError
from agents.road_traffic.agent import RoadTrafficAgent


@dataclass(frozen=True)
class RouteReview:
    agent_id: str
    outcome: Literal["rerouted", "blocked", "unblocked"]
    from_location: str
    pickup_completed: bool
    reasons: tuple[str, ...] = ()
    transport_route: tuple[str, ...] = ()
    pickup_route: tuple[str, ...] = ()
    remaining_eta: float | None = None
    revision: int | None = None
    road_commitment_id: str | None = None


@dataclass
class FlushResult:
    road: list = field(default_factory=list)
    fleet: list = field(default_factory=list)
    reviews: list[RouteReview] = field(default_factory=list)


class RouteSupervisor:
    """Applies road changes to active ambulance missions safely."""

    def __init__(self, road: RoadTrafficAgent, fleet: AmbulanceFleet) -> None:
        self.road = road
        self.fleet = fleet
        self.reviews: list[RouteReview] = []
        # Optional shared deadlock guard (agents.flush_guard.FlushGuard),
        # supplied by Member3Integration. Without it the supervisor behaves
        # as a standalone component.
        self.flush_guard = None
        # Set when a road change arrived during a Commander decision and the
        # local review had to wait; the next flush() performs it.
        self.review_pending = False
        for ambulance in fleet:
            ambulance.route_checker = self.check_nodes

    def check_nodes(self, nodes: list[str]) -> list[str]:
        """Route checker given to every ambulance.

        Always uses ROAD-01's current network, so a replaced network can
        never leave ambulances checking against stale road conditions.
        """
        return self.road.network.blocked_segments(nodes)

    # ==================================================
    # Linking ambulance missions to road commitments
    # ==================================================

    def road_commitment_for(self, ambulance: EmergencyVehicleAgent) -> str | None:
        if ambulance.mission is None:
            return None
        matches = [entry.commitment_id for entry in self.road.ledger.active()
                   if entry.plan_id == ambulance.mission.plan_id
                   and self.road.committed_routes[entry.commitment_id].vehicle_id == ambulance.agent_id]
        return matches[0] if len(matches) == 1 else None

    def sync_progress(self) -> None:
        """Tell ROAD-01 where each committed ambulance is."""
        for ambulance in self.fleet:
            cid = self.road_commitment_for(ambulance)
            if cid is None:
                continue
            self.road.update_progress(cid, location=ambulance.location,
                                      pickup_completed=ambulance.mission.pickup_completed)

    # ==================================================
    # Review
    # ==================================================

    def review(self, *, sim_time: float | None = None) -> list[RouteReview]:
        """Re-check every active mission's remaining route against current roads.

        Refuses (CommanderBusyError) while a Commander decision is in
        progress, so local missions are never changed mid-decision.
        """
        if self.flush_guard is not None and self.flush_guard.decision_in_progress():
            raise CommanderBusyError(
                "Local route review must not run while a Commander decision is in progress")
        return self._review(sim_time=sim_time)

    def _review(self, *, sim_time: float | None = None) -> list[RouteReview]:
        self.review_pending = False
        self.sync_progress()
        outcomes = []
        for ambulance in self.fleet:
            outcome = self._review_one(ambulance, sim_time)
            if outcome is not None:
                outcomes.append(outcome)
        self.road.recalculate_committed_routes()
        self.reviews.extend(outcomes)
        return outcomes

    def _review_one(self, ambulance: EmergencyVehicleAgent,
                    sim_time: float | None) -> RouteReview | None:
        mission = ambulance.mission
        if mission is None:
            return None
        if mission.pickup_completed and ambulance.location == mission.hospital_location:
            return None                                   # nothing left to drive

        network = self.road.network
        cid = self.road_commitment_for(ambulance)
        base = dict(agent_id=ambulance.agent_id, from_location=ambulance.location,
                    pickup_completed=mission.pickup_completed, road_commitment_id=cid)

        problems = network.blocked_segments(ambulance.remaining_nodes())
        if not problems:
            if mission.route_blocked:
                ambulance.clear_route_block(sim_time=sim_time)
                return RouteReview(outcome="unblocked", **base)
            return None

        trip = network.plan_from(
            ambulance.location,
            None if mission.pickup_completed else mission.pickup_location,
            mission.hospital_location)

        if not trip.feasible:
            changed = ambulance.block_route(problems + [trip.reason], sim_time=sim_time)
            if not changed:
                return None                               # already reported, nothing new
            return RouteReview(outcome="blocked", reasons=tuple(mission.blocked_reasons), **base)

        if mission.pickup_completed:
            revision = ambulance.apply_route_update(
                transport_route=list(trip.transport.nodes), transport_eta=trip.transport.eta,
                reasons=problems, sim_time=sim_time)
        else:
            revision = ambulance.apply_route_update(
                pickup_route=list(trip.pickup.nodes), pickup_eta=trip.pickup.eta,
                transport_route=list(trip.transport.nodes), transport_eta=trip.transport.eta,
                reasons=problems, sim_time=sim_time)

        if cid is not None:
            self.road.record_route_update(
                cid,
                pickup_route=None if mission.pickup_completed else revision.pickup_route,
                transport_route=revision.transport_route,
                pickup_eta=revision.pickup_eta, transport_eta=revision.transport_eta,
                revision=revision.revision)

        return RouteReview(
            outcome="rerouted", reasons=tuple(problems),
            pickup_route=tuple(revision.pickup_route),
            transport_route=tuple(revision.transport_route),
            remaining_eta=trip.total_eta, revision=revision.revision, **base)

    # ==================================================
    # Driver helpers
    # ==================================================

    def _review_or_defer(self, sim_time: float | None) -> list[RouteReview]:
        """Review now, or, during a Commander decision, defer it to the next flush().

        Ambulances still refuse closed segments themselves in the meantime.
        """
        try:
            return self.review(sim_time=sim_time)
        except CommanderBusyError:
            self.review_pending = True
            return []

    def close_road(self, origin: str, destination: str, *, two_way: bool = False,
                   case_id: str | None = None, sim_time: float | None = None):
        messages = self.road.close_road(origin, destination, two_way=two_way, case_id=case_id)
        return messages, self._review_or_defer(sim_time)

    def open_road(self, origin: str, destination: str, *, two_way: bool = False,
                  case_id: str | None = None, sim_time: float | None = None):
        messages = self.road.open_road(origin, destination, two_way=two_way, case_id=case_id)
        return messages, self._review_or_defer(sim_time)

    def set_road_available(self, origin: str, destination: str, available: bool, *,
                           two_way: bool = False, case_id: str | None = None,
                           sim_time: float | None = None):
        messages = self.road.set_road_available(origin, destination, available,
                                                two_way=two_way, case_id=case_id)
        return messages, self._review_or_defer(sim_time)

    @asynccontextmanager
    async def _commander_idle(self, operation: str):
        if self.flush_guard is None:
            yield
        else:
            async with self.flush_guard.commander_idle(operation):
                yield

    async def flush(self, *, sim_time: float | None = None) -> FlushResult:
        """Deliver road updates, then ambulance updates (e.g. recalled vehicles),
        then re-check missions the Commander may have changed.

        Must be awaited outside any agent's handle_message and outside any
        Commander operation; with a guard it refuses promptly there. The
        final review holds the Commander decision lock for its (purely
        synchronous) duration, so it never runs during a Commander decision.
        """
        if self.flush_guard is not None:
            self.flush_guard.check("RouteSupervisor.flush")
        result = FlushResult()
        result.road = await self.road.flush_updates() if self.road.outbox else []
        if any(a.outbox for a in self.fleet):
            result.fleet = await self.fleet.flush_updates()
        async with self._commander_idle("RouteSupervisor review"):
            result.reviews = self._review(sim_time=sim_time)
        return result
