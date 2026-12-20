"""Road Traffic Agent (Member 3).

One agent (ROAD-01 by default) that owns the road network and answers the
Commander's stage-2 route requests (contract v0.2, sections 5 and 10).

For each request the Commander sends:

    {
        "patient_priority": "...",
        "pickup_location": "ZONE-A",
        "vehicle_id": "AMB-01",
        "vehicle_location": "STATION-AMB-01",
        "hospital_id": "HOSP-01",
        "hospital_location": "LOCATION-HOSP-01"
    }

the agent computes two shortest-travel-time routes over open roads:

    pickup route:    vehicle_location -> pickup_location
    transport route: pickup_location  -> hospital_location

and replies with a RouteProposal whose endpoints equal the requested
locations exactly, or with REFUSE and a reason when a location is unknown
or no open route exists.

Commitments use the shared CommitmentLedger. Before accepting, the agent
checks that the plan carries its own unmodified proposal and that every
segment is still open with the same travel time. Several commitments may
be active at once, because roads are not an exclusive resource.

Dynamic road conditions (Phase 4)
---------------------------------
Change roads through close_road(), open_road() and set_road_available(),
not through self.network directly. Each change of a segment's
drivability queues one STATUS_UPDATE for the Commander, using the existing
contract v0.4 actions:

    {"action": "road_closed", "origin": ..., "destination": ...}
    {"action": "road_opened", "origin": ..., "destination": ...}

An unavailable segment is reported as road_closed and its return as
road_opened, because the Commander only tracks drivability. Repeating a
change that does not alter drivability queues nothing.

Queued updates are delivered by flush_updates(), which must run outside
any agent's handle_message: the Commander processes updates under the
same lock it holds while talking to agents (contract v0.4). The agent
refuses to flush from inside its own handle_message. The Commander then
invalidates affected confirmed plans, rolls them back (releasing this
agent's commitments through the normal release protocol) and renegotiates.
Fresh route proposals already avoid the closure.

Route safety for committed routes
---------------------------------
committed_routes keeps each route exactly as committed to the Commander.
current_routes holds the route actually in force for the ambulance, which
can differ after a local reroute (see agents.route_supervisor). progress
records where the ambulance is and whether its pickup is complete, so that
affected_commitments() and recalculate_route() only ever consider the legs
still to be driven, starting at the ambulance's current location. A
completed pickup leg is never part of a recalculation.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import JsonValue, ValidationError

from common.base_agent import BaseAgent
from common.enums import AgentStatus, AgentType, MessageType, TaskType
from common.messages import AgentMessage
from common.models import ResponsePlan, RouteProposal

from agents.flush_guard import FlushRefusedError, handling_in_current_task
from agents.commitment_ledger import (
    CommitmentLedger,
    CommitmentRequest,
    CommitmentRequestError,
    LedgerEntry,
    parse_commitment_request,
    partial_acknowledgment,
)
from agents.road_traffic.default_map import build_default_network
from agents.road_traffic.network import RoadNetwork, TripPlan

UpdateSink = Callable[[AgentMessage], Awaitable[Any]]


class StaleRouteUpdateError(ValueError):
    """A route update whose revision is not newer than the stored one."""

ROUTE_REQUEST_FIELDS = (
    "vehicle_id",
    "vehicle_location",
    "hospital_id",
    "hospital_location",
    "pickup_location",
)

# Tolerance when comparing ETAs that went through JSON serialization.
ETA_TOLERANCE = 1e-9


class RoadTrafficAgent(BaseAgent):
    """Owns the road network and plans ambulance routes."""

    TASK = TaskType.ROUTE_PLANNING

    def __init__(
        self,
        agent_id: str = "ROAD-01",
        network: RoadNetwork | None = None,
        *,
        commander_id: str = "CMD-01",
        update_sink: UpdateSink | None = None,
    ) -> None:
        super().__init__(agent_id, AgentType.ROAD_TRAFFIC)
        if not commander_id.strip():
            raise ValueError("Commander ID cannot be empty")
        self.network = network if network is not None else build_default_network()
        self.commander_id = commander_id.strip()
        self.update_sink = update_sink
        self.ledger = CommitmentLedger()
        self.committed_routes: dict[str, RouteProposal] = {}
        self.reroute_advice: dict[str, dict] = {}
        self.current_routes: dict[str, dict] = {}
        self.progress: dict[str, dict] = {}
        self.outbox: list[AgentMessage] = []
        self._issued: dict[str, RouteProposal] = {}
        self._continuations: set[str] = set()   # routes for a mission already under way
        self._last_case_id: str | None = None
        self._update_sequence = 0
        self._handling = 0
        self._handling_tasks: list = []
        self._flush_lock = asyncio.Lock()
        # Optional shared deadlock guard (agents.flush_guard.FlushGuard),
        # supplied by Member3Integration.
        self.flush_guard = None

    # ==================================================
    # Message handling
    # ==================================================

    async def handle_message(self, message: AgentMessage) -> AgentMessage:
        task = asyncio.current_task()
        self._handling += 1
        self._handling_tasks.append(task)
        try:
            return self._dispatch(message)
        finally:
            self._handling_tasks.remove(task)
            self._handling -= 1

    def _dispatch(self, message: AgentMessage) -> AgentMessage:
        self.validate_recipient(message)
        self._last_case_id = message.case_id

        if message.task != self.TASK:
            return self._refuse(
                message,
                f"Unsupported task for the road agent: {message.task.value}",
                payload=partial_acknowledgment(message),
            )

        if message.message_type == MessageType.REQUEST_FOR_PROPOSALS:
            return self._handle_route_request(message)

        action = message.payload.get("action")
        if message.message_type == MessageType.ACCEPT and action == "commit":
            return self._handle_commit(message)
        if message.message_type == MessageType.INFORM and action == "release":
            return self._handle_release(message)

        return self._refuse(message, "Unsupported message type or action",
                            payload=partial_acknowledgment(message))

    def _refuse(self, message: AgentMessage, reason: str, *,
                payload: dict[str, JsonValue] | None = None) -> AgentMessage:
        return self.create_reply(message, MessageType.REFUSE,
                                 payload={**(payload or {}), "reason": reason})

    # ==================================================
    # Route requests
    # ==================================================

    def _handle_route_request(self, message: AgentMessage) -> AgentMessage:
        if self.status != AgentStatus.AVAILABLE:
            return self._refuse(message, f"Road agent is {self.status.value}")
        if message.patient_id is None:
            return self._refuse(message, "Route requests require a patient ID")

        values = {}
        for name in ROUTE_REQUEST_FIELDS:
            value = message.payload.get(name)
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                return self._refuse(message, f"Missing or invalid {name}")
            values[name] = value

        unknown = [
            f"{name}={values[name]}"
            for name in ("vehicle_location", "pickup_location", "hospital_location")
            if not self.network.has_location(values[name])
        ]
        if unknown:
            return self._refuse(message, "Unknown location(s): " + ", ".join(unknown))

        trip = self.network.plan_trip(values["vehicle_location"],
                                      values["pickup_location"],
                                      values["hospital_location"])
        if not trip.feasible:
            return self._refuse(message, f"No feasible route: {trip.reason}")

        proposal = RouteProposal(
            case_id=message.case_id,
            patient_id=message.patient_id,
            conversation_id=message.conversation_id,
            agent_id=self.agent_id,
            vehicle_id=values["vehicle_id"],
            hospital_id=values["hospital_id"],
            pickup_route=list(trip.pickup.nodes),
            transport_route=list(trip.transport.nodes),
            pickup_eta=trip.pickup.eta,
            transport_eta=trip.transport.eta,
            feasible=True,
        )
        self._issued[str(proposal.proposal_id)] = proposal.model_copy(deep=True)
        if message.payload.get("continues_mission") is True:
            self._continuations.add(str(proposal.proposal_id))

        return self.create_reply(
            message,
            MessageType.PROPOSE,
            eta=trip.total_eta,
            payload={
                "proposal": proposal.model_dump(mode="json"),
                "total_eta": trip.total_eta,
            },
        )

    # ==================================================
    # Commitments
    # ==================================================

    def _handle_commit(self, message: AgentMessage) -> AgentMessage:
        try:
            request = parse_commitment_request(message)
        except CommitmentRequestError as exc:
            return self._refuse(message, str(exc), payload=partial_acknowledgment(message))

        ack = request.acknowledgment
        cid = request.commitment_id

        closed = self.ledger.closed_reason(cid)
        if closed is not None:
            return self._refuse(message, f"Commitment was {closed} and cannot be re-activated",
                                payload=ack)

        if self.ledger.is_active(cid):
            if self.ledger.matches(request):
                return self.create_reply(message, MessageType.ACCEPT, payload=ack)
            return self._refuse(message, "Conflicting request for an active commitment ID",
                                payload=ack)

        if self.status != AgentStatus.AVAILABLE:
            return self._refuse(message, f"Road agent is {self.status.value}", payload=ack)

        try:
            route = self._validate_committed_route(message, request)
        except (ValueError, ValidationError) as exc:
            return self._refuse(message, f"Commitment rejected: {exc}", payload=ack)

        self.ledger.activate(LedgerEntry(
            commitment_id=cid,
            plan_id=request.plan_id,
            proposal_id=request.proposal_id,
            case_id=message.case_id,
            patient_id=message.patient_id,
            conversation_id=message.conversation_id,
        ))
        self.committed_routes[cid] = route
        self.current_routes[cid] = {
            "pickup_route": list(route.pickup_route),
            "transport_route": list(route.transport_route),
            "pickup_eta": route.pickup_eta,
            "transport_eta": route.transport_eta,
            "revision": 0,
        }
        self.progress[cid] = {"location": route.pickup_route[0], "pickup_completed": False}
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    def _validate_committed_route(self, message: AgentMessage,
                                  request: CommitmentRequest) -> RouteProposal:
        if request.plan is None:
            raise ValueError("Missing response plan")
        plan = ResponsePlan.model_validate(request.plan)
        route = plan.route

        checks = {
            "plan ID": str(plan.plan_id) == request.plan_id,
            "route proposal ID": str(route.proposal_id) == request.proposal_id,
            "route agent ID": route.agent_id == self.agent_id,
            "case ID": plan.case_id == message.case_id,
            "patient ID": plan.patient_id == message.patient_id,
            "conversation ID": plan.conversation_id == message.conversation_id,
            "vehicle ID": route.vehicle_id == plan.vehicle.agent_id,
            "hospital ID": route.hospital_id == plan.hospital.agent_id,
            "pickup origin": (str(route.proposal_id) in self._continuations
                              or route.pickup_route[0] == plan.vehicle.location),
            "transport destination": route.transport_route[-1] == plan.hospital.location,
            "pickup and transport junction": route.pickup_route[-1] == route.transport_route[0],
        }
        for name, valid in checks.items():
            if not valid:
                raise ValueError(f"{name} mismatch")

        issued = self._issued.get(request.proposal_id)
        if issued is None:
            raise ValueError("Route proposal was not issued by this agent")
        if issued != route:
            raise ValueError("Route differs from the issued proposal")

        # Outdated routes: any segment closed/unavailable, or travel times changed.
        for leg, nodes, eta in (("pickup", route.pickup_route, route.pickup_eta),
                                ("transport", route.transport_route, route.transport_eta)):
            blocked = self.network.blocked_segments(nodes)
            if blocked:
                raise ValueError(f"{leg} route no longer feasible: " + "; ".join(blocked))
            current = self.network.route_travel_time(nodes)
            if not math.isclose(current, eta, rel_tol=0, abs_tol=ETA_TOLERANCE):
                raise ValueError(
                    f"{leg} route is outdated: ETA {eta} is now {current}")

        return route.model_copy(deep=True)

    def _handle_release(self, message: AgentMessage) -> AgentMessage:
        try:
            request = parse_commitment_request(message)
        except CommitmentRequestError as exc:
            return self._refuse(message, str(exc), payload=partial_acknowledgment(message))

        ack = request.acknowledgment
        cid = request.commitment_id

        if self.ledger.is_active(cid) and not self.ledger.matches(request):
            return self._refuse(message, "Release identifiers do not match the active commitment",
                                payload=ack)

        # Active, unknown or already closed: always harmless; unknown IDs are
        # tombstoned so a delayed commit cannot activate them.
        self.ledger.close(cid, "released")
        self.committed_routes.pop(cid, None)
        self.reroute_advice.pop(cid, None)
        self.current_routes.pop(cid, None)
        self.progress.pop(cid, None)
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    # ==================================================
    # Dynamic road conditions (Phase 4)
    # ==================================================

    def close_road(self, origin: str, destination: str, *, two_way: bool = False,
                   case_id: str | None = None) -> list[AgentMessage]:
        """Close a segment (and its reverse when two_way=True)."""
        return self._change_roads(origin, destination, two_way, case_id,
                                  lambda a, b: self.network.close_road(a, b))

    def open_road(self, origin: str, destination: str, *, two_way: bool = False,
                  case_id: str | None = None) -> list[AgentMessage]:
        """Reopen a closed segment (and its reverse when two_way=True)."""
        return self._change_roads(origin, destination, two_way, case_id,
                                  lambda a, b: self.network.open_road(a, b))

    def set_road_available(self, origin: str, destination: str, available: bool, *,
                           two_way: bool = False,
                           case_id: str | None = None) -> list[AgentMessage]:
        """Mark a segment (un)available for operational reasons."""
        return self._change_roads(
            origin, destination, two_way, case_id,
            lambda a, b: self.network.set_available(a, b, available))

    def _change_roads(self, origin, destination, two_way, case_id, change) -> list[AgentMessage]:
        segments = [(origin, destination)] + ([(destination, origin)] if two_way else [])
        for a, b in segments:
            self.network.road(a, b)                  # raises for unknown roads
        case_id = case_id or self._last_case_id
        if case_id is None:
            raise ValueError("A case ID is required to report road changes to the Commander")

        before = {seg: self.network.is_usable(*seg) for seg in segments}
        for a, b in segments:
            change(a, b)

        queued = []
        for seg in segments:
            after = self.network.is_usable(*seg)
            if after != before[seg]:
                queued.append(self._queue_road_update(
                    "road_opened" if after else "road_closed", seg, case_id))
        self.recalculate_committed_routes()
        return queued

    def _queue_road_update(self, action: str, segment: tuple[str, str],
                           case_id: str) -> AgentMessage:
        self._update_sequence += 1
        message = AgentMessage(
            conversation_id=f"{self.agent_id}-UPDATE-{self._update_sequence:04d}",
            case_id=case_id,
            agent=self.agent_type,
            agent_id=self.agent_id,
            recipient=AgentType.COMMANDER,
            recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE,
            task=self.TASK,
            payload={"action": action, "origin": segment[0], "destination": segment[1]},
        )
        self.outbox.append(message)
        return message

    def _refuse_unsafe_flush(self) -> None:
        if handling_in_current_task(self):
            raise FlushRefusedError("Road updates cannot be flushed inside handle_message")
        if self.flush_guard is not None:
            self.flush_guard.check(f"{self.agent_id} road update flush")

    async def flush_updates(self) -> list[Any]:
        """Deliver queued road updates, in order, through the update sink.

        Must be awaited outside any agent's handle_message. A message that
        fails to send stays queued and the exception propagates. Delivery
        is serialized, and the Commander ignores exact duplicates.
        """
        self._refuse_unsafe_flush()
        if self.update_sink is None:
            raise RuntimeError("No update sink configured for the road agent")
        async with self._flush_lock:
            results = []
            while self.outbox:
                # Re-check right before each delivery: no await separates the
                # check from handing the message to the sink.
                self._refuse_unsafe_flush()
                results.append(await self.update_sink(self.outbox[0]))
                self.outbox.pop(0)
            return results

    def update_progress(self, commitment_id: str, *, location: str,
                        pickup_completed: bool) -> None:
        """Record the ambulance's position for a committed route."""
        route = self.current_routes[commitment_id]
        self.network.require_location(location)
        leg = route["transport_route"] if pickup_completed else route["pickup_route"]
        if location not in leg:
            raise ValueError(f"{location} is not on the remaining "
                             f"{'transport' if pickup_completed else 'pickup'} leg")
        self.progress[commitment_id] = {"location": location,
                                        "pickup_completed": bool(pickup_completed)}

    def remaining_legs(self, commitment_id: str) -> tuple[list[str] | None, list[str]]:
        """(remaining pickup leg or None after pickup, remaining transport leg)."""
        route = self.current_routes[commitment_id]
        progress = self.progress[commitment_id]
        location = progress["location"]
        if progress["pickup_completed"]:
            transport = route["transport_route"]
            return None, transport[transport.index(location):]
        pickup = route["pickup_route"]
        return pickup[pickup.index(location):], list(route["transport_route"])

    def record_route_update(self, commitment_id: str, *, pickup_route: list[str] | None,
                            transport_route: list[str], pickup_eta: float,
                            transport_eta: float, revision: int) -> None:
        """Store the route now in force after a reroute the ambulance accepted.

        Revisions are strictly monotonic per commitment. ``revision`` must be
        an integer greater than the stored revision:

        * an older revision is rejected as stale;
        * an equal revision is rejected as a duplicate (the only supported
          caller, RouteSupervisor, always passes the ambulance's newly
          incremented revision, so no idempotent re-acceptance is needed).

        A rejected update raises StaleRouteUpdateError (a ValueError) before
        anything is changed. All validation happens before the single final
        assignment, so any rejection leaves every stored value untouched.
        """
        current = self.current_routes[commitment_id]
        progress = self.progress[commitment_id]
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ValueError("Route revision must be a positive integer")
        stored = current["revision"]
        if revision < stored:
            raise StaleRouteUpdateError(
                f"Stale route update for {commitment_id}: revision {revision} is older "
                f"than the stored revision {stored}")
        if revision == stored:
            raise StaleRouteUpdateError(
                f"Duplicate route update for {commitment_id}: revision {revision} is "
                "already stored")
        if progress["pickup_completed"]:
            if transport_route[0] != progress["location"]:
                raise ValueError("Transport route must start at the ambulance location")
            new = {**current, "transport_route": list(transport_route),
                   "transport_eta": transport_eta}
        else:
            if pickup_route is None or pickup_route[0] != progress["location"]:
                raise ValueError("Pickup route must start at the ambulance location")
            new = {**current, "pickup_route": list(pickup_route), "pickup_eta": pickup_eta,
                   "transport_route": list(transport_route), "transport_eta": transport_eta}
        # The pickup leg ends where the transport leg starts: join without
        # repeating that node.
        problems = self.network.blocked_segments(
            (new["pickup_route"][:-1] if not progress["pickup_completed"] else [])
            + new["transport_route"])
        if problems:
            raise ValueError("Route is not drivable: " + "; ".join(problems))
        new["revision"] = revision
        self.current_routes[commitment_id] = new
        self.reroute_advice.pop(commitment_id, None)

    def affected_commitments(self) -> dict[str, list[str]]:
        """Committed routes whose REMAINING legs are no longer drivable, with reasons."""
        affected = {}
        for cid in self.current_routes:
            pickup, transport = self.remaining_legs(cid)
            reasons = (self.network.blocked_segments(pickup) if pickup else []) \
                + self.network.blocked_segments(transport)
            if reasons:
                affected[cid] = reasons
        return affected

    def recalculate_route(self, commitment_id: str, *,
                          from_location: str | None = None) -> TripPlan:
        """Alternative for the remaining legs under current road conditions.

        Starts at the recorded ambulance location (or from_location). Once
        the pickup is complete, only location -> hospital is calculated; the
        completed pickup leg is never included.
        """
        route = self.current_routes[commitment_id]
        progress = self.progress[commitment_id]
        start = from_location or progress["location"]
        pickup = None if progress["pickup_completed"] else route["pickup_route"][-1]
        return self.network.plan_from(start, pickup, route["transport_route"][-1])

    def recalculate_committed_routes(self) -> dict[str, dict]:
        """Refresh reroute_advice for every affected committed route."""
        affected = self.affected_commitments()
        self.reroute_advice = {}
        for cid, reasons in affected.items():
            trip = self.recalculate_route(cid)
            pickup_done = self.progress[cid]["pickup_completed"]
            self.reroute_advice[cid] = {
                "reasons": reasons,
                "from_location": self.progress[cid]["location"],
                "pickup_completed": pickup_done,
                "feasible": trip.feasible,
                "pickup_route": None if pickup_done else list(trip.pickup.nodes),
                "transport_route": list(trip.transport.nodes),
                "pickup_eta": None if pickup_done else trip.pickup.eta,
                "transport_eta": trip.transport.eta,
                "total_eta": trip.total_eta,
                "reason": trip.reason,
            }
        return self.reroute_advice

    # ==================================================
    # Inspection
    # ==================================================

    def snapshot(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "agent_type": self.agent_type.value,
            "status": self.status.value,
            "network": self.network.snapshot(),
            "commitments": self.ledger.snapshot(),
            "reroute_advice": self.reroute_advice,
            "current_routes": self.current_routes,
            "progress": self.progress,
            "pending_updates": len(self.outbox),
            "committed_routes": {
                cid: route.model_dump(mode="json")
                for cid, route in self.committed_routes.items()
            },
        }
