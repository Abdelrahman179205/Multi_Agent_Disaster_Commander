"""Emergency Vehicle Agent (Member 3).

One instance represents exactly one ambulance (for example AMB-01). The
Commander requires one registered agent per vehicle identifier, so a fleet
is a set of independent agents (see fleet.py), never one agent managing
several vehicles.

Responsibilities implemented here:

* Answer patient_transport proposal requests with a VehicleProposal.
* Accept, refuse and release commitments idempotently
  (integration contract v0.2, sections 11-15).
* Track the local execution lifecycle: assignment, departure, arrival at
  the pickup, patient loading, transport, arrival at the hospital and
  handover.
* Queue supported agent_status updates (AVAILABLE / BUSY / FAILED) for the
  Commander. Updates are never sent from inside handle_message, because the
  Commander processes updates under the same lock that is held while it
  talks to agents (contract v0.4). Call flush_updates() afterwards.

Route calculation is not done here; routes and ETAs come from the Road
Traffic Agent through the Commander's response plan.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import JsonValue, ValidationError

from common.base_agent import BaseAgent
from common.enums import AgentStatus, AgentType, MessageType, TaskType
from common.messages import AgentMessage
from common.models import ResponsePlan, VehicleProposal

from agents.flush_guard import FlushRefusedError, handling_in_current_task
from agents.commitment_ledger import (
    CommitmentLedger,
    CommitmentRequest,
    CommitmentRequestError,
    LedgerEntry,
    parse_commitment_request,
    partial_acknowledgment,
)
from agents.emergency_vehicle.models import (
    ALLOWED_TRANSITIONS,
    AMBULANCE_CAPACITY,
    PHASE_AGENT_STATUS,
    InvalidTransitionError,
    RouteBlockedError,
    RouteRevision,
    IssuedProposal,
    Mission,
    PhaseTransition,
    TransportPhase,
)

UpdateSink = Callable[[AgentMessage], Awaitable[Any]]
# Returns reasons why a node sequence is not drivable (empty if drivable),
# e.g. RoadNetwork.blocked_segments.
RouteChecker = Callable[[list[str]], list[str]]


class EmergencyVehicleAgent(BaseAgent):
    """An independent ambulance agent."""

    TASK = TaskType.PATIENT_TRANSPORT

    def __init__(
        self,
        agent_id: str,
        station: str,
        *,
        commander_id: str = "CMD-01",
        update_sink: UpdateSink | None = None,
        route_checker: RouteChecker | None = None,
    ) -> None:
        super().__init__(agent_id, AgentType.EMERGENCY_VEHICLE)

        if not isinstance(station, str) or not station.strip():
            raise ValueError("Ambulance station cannot be empty")
        if not commander_id.strip():
            raise ValueError("Commander ID cannot be empty")

        self.station = station.strip()
        self.location = self.station
        self.capacity = AMBULANCE_CAPACITY
        self.commander_id = commander_id.strip()
        self.update_sink = update_sink
        self.route_checker = route_checker

        self.phase = TransportPhase.AVAILABLE
        self.mission: Mission | None = None
        self.mission_history: list[Mission] = []
        self.history: list[PhaseTransition] = []
        self.out_of_service_reason: str | None = None

        self.ledger = CommitmentLedger()
        self.outbox: list[AgentMessage] = []

        self._issued: dict[str, IssuedProposal] = {}
        self._last_case_id: str | None = None
        self._update_sequence = 0
        self._phase_before_failure = TransportPhase.AVAILABLE
        self._handling = 0
        self._handling_tasks: list = []
        self._flush_lock = asyncio.Lock()
        # Optional shared deadlock guard (agents.flush_guard.FlushGuard),
        # supplied by Member3Integration.
        self.flush_guard = None

    # ==================================================
    # Availability
    # ==================================================

    @property
    def is_available_for_assignment(self) -> bool:
        return (
            self.phase == TransportPhase.AVAILABLE
            and self.status == AgentStatus.AVAILABLE
            and len(self.ledger) == 0
            and self.mission is None
        )

    def _commit_blocker(self) -> str | None:
        if self.phase != TransportPhase.AVAILABLE:
            return f"Ambulance is {self.phase.value}"
        if self.status != AgentStatus.AVAILABLE:
            return f"Ambulance registry status is {self.status.value}"
        if len(self.ledger) or self.mission is not None:
            return "Ambulance already has an active commitment"
        if self.capacity < 1:
            return "Ambulance has no remaining capacity"
        return None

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

        if message.task != self.TASK:
            return self._refuse(
                message,
                f"Unsupported task for an ambulance: {message.task.value}",
                payload=partial_acknowledgment(message),
            )

        if message.message_type == MessageType.REQUEST_FOR_PROPOSALS:
            return self._handle_proposal_request(message)

        action = message.payload.get("action")

        if message.message_type == MessageType.ACCEPT and action == "commit":
            return self._handle_commit(message)

        if message.message_type == MessageType.INFORM and action == "release":
            return self._handle_release(message)

        if message.message_type == MessageType.INFORM and action == "redirect":
            return self._handle_redirect(message)

        return self._refuse(
            message,
            "Unsupported message type or action",
            payload=partial_acknowledgment(message),
        )

    def _refuse(
        self,
        message: AgentMessage,
        reason: str,
        *,
        payload: dict[str, JsonValue] | None = None,
    ) -> AgentMessage:
        return self.create_reply(
            message,
            MessageType.REFUSE,
            payload={**(payload or {}), "reason": reason},
        )

    # Proposal requests

    def _handle_proposal_request(self, message: AgentMessage) -> AgentMessage:
        if message.patient_id is None:
            return self._refuse(message, "Proposal requests require a patient ID")

        available = self.is_available_for_assignment
        capacity = self.capacity if available else 0

        proposal = VehicleProposal(
            case_id=message.case_id,
            patient_id=message.patient_id,
            conversation_id=message.conversation_id,
            agent_id=self.agent_id,
            available=available,
            location=self.location,
            capacity=capacity,
        )

        self._issued[str(proposal.proposal_id)] = IssuedProposal(
            proposal_id=str(proposal.proposal_id),
            case_id=proposal.case_id,
            patient_id=proposal.patient_id,
            conversation_id=proposal.conversation_id,
            location=proposal.location,
            available=available,
        )
        self._last_case_id = message.case_id

        return self.create_reply(
            message,
            MessageType.PROPOSE,
            capacity=capacity,
            payload={
                "proposal": proposal.model_dump(mode="json"),
                "phase": self.phase.value,
            },
        )

    # Commitment requests

    def _handle_commit(self, message: AgentMessage) -> AgentMessage:
        try:
            request = parse_commitment_request(message)
        except CommitmentRequestError as exc:
            return self._refuse(message, str(exc), payload=partial_acknowledgment(message))

        ack = request.acknowledgment
        cid = request.commitment_id

        closed = self.ledger.closed_reason(cid)
        if closed is not None:
            return self._refuse(
                message, f"Commitment was {closed} and cannot be re-activated", payload=ack)

        if self.ledger.is_active(cid):
            if self.ledger.matches(request):
                # Idempotent repeat: nothing new is reserved.
                return self.create_reply(message, MessageType.ACCEPT, payload=ack)
            return self._refuse(message, "Conflicting request for an active commitment ID",
                                payload=ack)

        blocker = self._commit_blocker()
        if blocker is not None:
            return self._refuse(message, blocker, payload=ack)

        try:
            mission = self._build_mission(message, request)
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
        self.mission = mission
        self._last_case_id = message.case_id
        self._transition(TransportPhase.ASSIGNED,
                         note=f"Committed to plan {request.plan_id}")
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    def _build_mission(self, message: AgentMessage, request: CommitmentRequest) -> Mission:
        """Verify the plan selected this ambulance's own, still-valid proposal."""
        if request.plan is None:
            raise ValueError("Missing response plan")

        plan = ResponsePlan.model_validate(request.plan)

        checks = {
            "plan ID": str(plan.plan_id) == request.plan_id,
            "vehicle proposal ID": str(plan.vehicle.proposal_id) == request.proposal_id,
            "vehicle agent ID": plan.vehicle.agent_id == self.agent_id,
            "route vehicle ID": plan.route.vehicle_id == self.agent_id,
            "case ID": plan.case_id == message.case_id,
            "patient ID": plan.patient_id == message.patient_id,
            "conversation ID": plan.conversation_id == message.conversation_id,
        }
        for name, valid in checks.items():
            if not valid:
                raise ValueError(f"{name} mismatch")

        issued = self._issued.get(request.proposal_id)
        if issued is None:
            raise ValueError("Proposal was not issued by this ambulance")
        if (issued.case_id, issued.patient_id, issued.conversation_id) != (
                plan.case_id, plan.patient_id, plan.conversation_id):
            raise ValueError("Proposal belongs to a different negotiation")
        if not issued.available:
            raise ValueError("Proposal declared the ambulance unavailable")
        if issued.location != self.location or plan.vehicle.location != self.location:
            raise ValueError("Ambulance location changed since the proposal")
        if plan.route.pickup_route[0] != self.location:
            raise ValueError("Pickup route does not start at the ambulance location")
        if plan.route.transport_route[-1] != plan.hospital.location:
            raise ValueError("Transport route does not end at the hospital")
        if plan.route.pickup_route[-1] != plan.route.transport_route[0]:
            raise ValueError("Pickup and transport routes do not meet")

        return Mission(
            commitment_id=request.commitment_id,
            plan_id=request.plan_id,
            proposal_id=request.proposal_id,
            case_id=plan.case_id,
            patient_id=plan.patient_id,
            conversation_id=plan.conversation_id,
            pickup_location=plan.route.pickup_route[-1],
            hospital_id=plan.hospital.agent_id,
            hospital_location=plan.hospital.location,
            pickup_route=list(plan.route.pickup_route),
            transport_route=list(plan.route.transport_route),
            pickup_eta=plan.route.pickup_eta,
            transport_eta=plan.route.transport_eta,
            route_agent_id=plan.route.agent_id,
        )

    # Release requests

    def _handle_release(self, message: AgentMessage) -> AgentMessage:
        try:
            request = parse_commitment_request(message)
        except CommitmentRequestError as exc:
            return self._refuse(message, str(exc), payload=partial_acknowledgment(message))

        ack = request.acknowledgment
        cid = request.commitment_id

        if self.ledger.is_active(cid):
            if not self.ledger.matches(request):
                return self._refuse(
                    message, "Release identifiers do not match the active commitment",
                    payload=ack)
            if self.mission is not None and self.mission.patient_on_board:
                # Refusing keeps the Commander's record unresolved, which is the
                # protective outcome: the patient is still in this ambulance.
                return self._refuse(
                    message, "Patient is on board; transport cannot be released",
                    payload=ack)
            self._close_mission("released", note="Released by Commander")
        else:
            # Unknown or already closed: harmless, and tombstoned so a delayed
            # commit with this ID can never activate.
            self.ledger.close(cid, "released")

        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    # Redirection to another hospital (the commitment and custody are kept)

    def _handle_redirect(self, message: AgentMessage) -> AgentMessage:
        """Change only the destination of the active mission, from where it is now."""
        ack = {name: message.payload.get(name)
               for name in ("action", "commitment_id", "plan_id", "proposal_id")}
        mission = self.mission
        try:
            plan = ResponsePlan.model_validate(message.payload.get("plan"))
            route = plan.route
            if (mission is None or not self.ledger.is_active(str(ack["commitment_id"]))
                    or mission.commitment_id != ack["commitment_id"]
                    or (mission.plan_id, mission.proposal_id) != (ack["plan_id"], ack["proposal_id"])
                    or (str(plan.plan_id), str(plan.vehicle.proposal_id)) != (
                        mission.plan_id, mission.proposal_id)
                    or (plan.case_id, plan.patient_id, plan.conversation_id) != (
                        mission.case_id, mission.patient_id, mission.conversation_id)):
                raise ValueError("Redirect does not match the active mission")
            if self.phase == TransportPhase.OUT_OF_SERVICE:
                raise ValueError("Ambulance is out of service")
            boarding = self.location if mission.pickup_completed else mission.pickup_location
            if (route.vehicle_id != self.agent_id or route.hospital_id != plan.hospital.agent_id
                    or route.pickup_route[0] != self.location or route.pickup_route[-1] != boarding
                    or route.transport_route[0] != boarding
                    or route.transport_route[-1] != plan.hospital.location):
                raise ValueError("Redirect route does not continue from the ambulance location")
            if self.route_checker is not None:
                problems = list(self.route_checker(
                    route.pickup_route[:-1] + route.transport_route))
                if problems:
                    raise ValueError("Redirect route is not drivable: " + "; ".join(problems))
        except (ValueError, ValidationError) as exc:
            return self._refuse(message, str(exc), payload=ack)

        mission.hospital_id = plan.hospital.agent_id
        mission.hospital_location = plan.hospital.location
        mission.pickup_route = list(route.pickup_route)
        mission.transport_route = list(route.transport_route)
        mission.pickup_eta = route.pickup_eta
        mission.transport_eta = route.transport_eta
        mission.route_agent_id = route.agent_id
        mission.route_revision = 0
        mission.route_blocked = False
        mission.blocked_reasons = []
        if self.phase == TransportPhase.AT_HOSPITAL:
            self._transition(TransportPhase.TRANSPORTING, note=f"Sent on to {mission.hospital_id}")
        else:
            self.history.append(PhaseTransition(
                previous=self.phase, phase=self.phase, location=self.location,
                note=f"Redirected to {mission.hospital_id}"))
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    def reposition(self, next_location: str) -> None:
        """Move an unassigned ambulance one segment, for example to a staging point."""
        if not self.is_available_for_assignment:
            raise InvalidTransitionError("Only a free ambulance can be repositioned")
        if self.route_checker is not None:
            problems = list(self.route_checker([self.location, next_location]))
            if problems:
                raise RouteBlockedError("Cannot reposition: " + "; ".join(problems))
        self.location = next_location

    def _close_mission(self, outcome: str, *, note: str, sim_time: float | None = None) -> None:
        mission = self.mission
        if mission is None:
            raise InvalidTransitionError("No active mission")
        self.ledger.close(mission.commitment_id,
                          "completed" if outcome == "completed" else "released")
        mission.outcome = outcome
        if outcome == "completed":
            mission.completed_at = sim_time
        self.mission_history.append(mission)
        self.mission = None
        if self.phase != TransportPhase.OUT_OF_SERVICE:
            self._transition(TransportPhase.AVAILABLE, note=note, sim_time=sim_time,
                             case_id=mission.case_id, patient_id=mission.patient_id)

    # ==================================================
    # Route safety: remaining legs and enforcement
    # ==================================================

    @staticmethod
    def _from_location(route: list[str], location: str) -> list[str]:
        if location not in route:
            raise RouteBlockedError(
                f"Ambulance location {location} is not on its route {route}")
        return route[route.index(location):]

    def remaining_route(self) -> tuple[list[str] | None, list[str]]:
        """(remaining pickup leg or None once pickup is done, remaining transport leg).

        Legs start at the ambulance's current location. A completed pickup
        leg is never returned.
        """
        mission = self.mission
        if mission is None:
            raise InvalidTransitionError("No active mission")
        if not mission.pickup_completed:
            return (self._from_location(mission.pickup_route, self.location),
                    list(mission.transport_route))
        return None, self._from_location(mission.transport_route, self.location)

    def remaining_nodes(self) -> list[str]:
        pickup, transport = self.remaining_route()
        return (pickup or [])[:-1] + transport if pickup else transport

    def _check_route(self, nodes: list[str], what: str, sim_time: float | None = None) -> None:
        """Refuse travel on a blocked mission or (with a checker) a closed segment."""
        mission = self.mission
        if mission.route_blocked:
            raise RouteBlockedError(
                f"Mission route is blocked ({'; '.join(mission.blocked_reasons)}); "
                f"cannot {what}")
        if self.route_checker is not None:
            reasons = list(self.route_checker(nodes))
            if reasons:
                self.block_route(reasons, sim_time=sim_time)
                raise RouteBlockedError(
                    f"Remaining route is not drivable ({'; '.join(reasons)}); cannot {what}")

    def block_route(self, reasons: list[str], *, sim_time: float | None = None) -> bool:
        """Mark the remaining route as not drivable. Custody and phase are unchanged.

        Returns True if the block is new or gained new reasons.
        """
        mission = self.mission
        if mission is None:
            raise InvalidTransitionError("No active mission")
        reasons = [r for r in reasons if isinstance(r, str) and r.strip()]
        if not reasons:
            raise ValueError("A blocked route needs at least one reason")
        new = [r for r in reasons if r not in mission.blocked_reasons]
        if mission.route_blocked and not new:
            return False
        mission.route_blocked = True
        mission.blocked_reasons = mission.blocked_reasons + new
        self.history.append(PhaseTransition(
            previous=self.phase, phase=self.phase, location=self.location, sim_time=sim_time,
            note="Route blocked: " + "; ".join(mission.blocked_reasons)))
        return True

    def clear_route_block(self, *, sim_time: float | None = None) -> None:
        """Lift a block only after the current remaining route is verified drivable."""
        mission = self.mission
        if mission is None or not mission.route_blocked:
            return
        if self.route_checker is None:
            raise RouteBlockedError("Cannot verify the route: no route checker configured")
        reasons = list(self.route_checker(self.remaining_nodes()))
        if reasons:
            raise RouteBlockedError("Remaining route is still not drivable: " + "; ".join(reasons))
        mission.route_blocked = False
        mission.blocked_reasons = []
        self.history.append(PhaseTransition(
            previous=self.phase, phase=self.phase, location=self.location, sim_time=sim_time,
            note="Route verified drivable again"))

    def apply_route_update(
        self,
        *,
        transport_route: list[str],
        transport_eta: float,
        pickup_route: list[str] | None = None,
        pickup_eta: float | None = None,
        reasons: list[str] | None = None,
        sim_time: float | None = None,
    ) -> RouteRevision:
        """Replace the remaining route with a recalculated one from the current location.

        Before pickup, both a new pickup leg and a new transport leg are
        required. After pickup, only a transport leg is accepted. The new
        route must start where the ambulance is, and (with a checker) must be
        drivable now; otherwise nothing changes.
        """
        mission = self.mission
        if mission is None:
            raise InvalidTransitionError("No active mission")
        if mission.pickup_completed and self.location == mission.hospital_location:
            raise InvalidTransitionError("Mission has already reached the hospital")

        transport_route = list(transport_route)
        if not transport_route or transport_route[-1] != mission.hospital_location:
            raise ValueError("Transport route must end at the mission hospital")

        if mission.pickup_completed:
            if pickup_route is not None or pickup_eta is not None:
                raise ValueError("Pickup is complete; a pickup leg must not be supplied")
            if transport_route[0] != self.location:
                raise ValueError("Transport route must start at the ambulance's current location")
            new_pickup = list(mission.pickup_route)      # kept as history only
            new_pickup_eta = mission.pickup_eta
            check_nodes = transport_route
        else:
            if pickup_route is None or pickup_eta is None:
                raise ValueError("Before pickup, a pickup leg and its ETA are required")
            pickup_route = list(pickup_route)
            if not pickup_route or pickup_route[0] != self.location:
                raise ValueError("Pickup route must start at the ambulance's current location")
            if pickup_route[-1] != mission.pickup_location:
                raise ValueError("Pickup route must end at the patient's location")
            if transport_route[0] != mission.pickup_location:
                raise ValueError("Transport route must start at the patient's location")
            new_pickup, new_pickup_eta = pickup_route, pickup_eta
            check_nodes = pickup_route[:-1] + transport_route

        for eta in (transport_eta, new_pickup_eta):
            if (isinstance(eta, bool) or not isinstance(eta, (int, float))
                    or not math.isfinite(eta) or eta < 0):
                raise ValueError("ETAs must be finite, non-negative minutes")

        if self.route_checker is not None:
            problems = list(self.route_checker(check_nodes))
            if problems:
                raise RouteBlockedError(
                    "Proposed route is not drivable: " + "; ".join(problems))

        revision = RouteRevision(
            revision=mission.route_revision + 1,
            from_location=self.location,
            pickup_completed=mission.pickup_completed,
            pickup_route=[] if mission.pickup_completed else new_pickup,
            transport_route=transport_route,
            pickup_eta=0.0 if mission.pickup_completed else float(new_pickup_eta),
            transport_eta=float(transport_eta),
            reasons=list(reasons or []),
            sim_time=sim_time,
        )
        # Validate everything before changing any mission field.
        mission.pickup_route = new_pickup
        mission.pickup_eta = float(new_pickup_eta)
        mission.transport_route = transport_route
        mission.transport_eta = float(transport_eta)
        mission.route_revision = revision.revision
        mission.route_updates = mission.route_updates + [revision]
        mission.route_blocked = False
        mission.blocked_reasons = []
        self.history.append(PhaseTransition(
            previous=self.phase, phase=self.phase, location=self.location, sim_time=sim_time,
            note=f"Route revision {revision.revision} applied"))
        return revision

    def advance(self, next_location: str, *, sim_time: float | None = None) -> None:
        """Drive one segment along the remaining route (refused if blocked/closed)."""
        if self.phase not in (TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.TRANSPORTING) \
                or self.mission is None:
            raise InvalidTransitionError(f"Cannot drive while {self.phase.value}")
        if self.mission.route_blocked:
            raise RouteBlockedError(
                f"Mission route is blocked ({'; '.join(self.mission.blocked_reasons)}); "
                f"cannot drive to {next_location}")
        pickup, transport = self.remaining_route()
        leg = pickup if pickup is not None else transport
        if len(leg) < 2 or leg[1] != next_location:
            raise InvalidTransitionError(
                f"{next_location} is not the next location on the remaining route {leg}")
        self._check_route([self.location, next_location], f"drive to {next_location}", sim_time)
        self.location = next_location

    # ==================================================
    # Lifecycle (called by the simulation, never by the router)
    # ==================================================

    def _require_mission(self, phase: TransportPhase) -> Mission:
        if self.phase != phase or self.mission is None:
            raise InvalidTransitionError(
                f"Action requires phase {phase.value}; current phase is {self.phase.value}")
        return self.mission

    def depart(self, *, sim_time: float | None = None) -> AgentMessage | None:
        """Leave the current location toward the pickup."""
        mission = self._require_mission(TransportPhase.ASSIGNED)
        self._check_route(self.remaining_nodes(), "depart", sim_time)
        mission.departed_at = sim_time
        return self._transition(TransportPhase.EN_ROUTE_TO_PICKUP, sim_time=sim_time,
                                note=f"Departed toward {mission.pickup_location}")

    def arrive_at_pickup(self, *, sim_time: float | None = None) -> AgentMessage | None:
        mission = self._require_mission(TransportPhase.EN_ROUTE_TO_PICKUP)
        pickup, _ = self.remaining_route()
        self._check_route(pickup, "arrive at the pickup", sim_time)
        mission.arrived_pickup_at = sim_time
        mission.pickup_completed = True
        self.location = mission.pickup_location
        return self._transition(TransportPhase.AT_PICKUP, sim_time=sim_time,
                                note="Arrived at pickup location")

    def load_patient(
        self,
        *,
        patient_ready_for_transport: bool,
        sim_time: float | None = None,
    ) -> AgentMessage | None:
        """Start patient transport.

        The contract forbids transport before the patient is ready. The
        caller must pass the Commander's current readiness flag
        (Patient.ready_for_transport). Loading is also refused while the
        transport leg is blocked, so a patient is never taken on board with
        no drivable way to the hospital.
        """
        mission = self._require_mission(TransportPhase.AT_PICKUP)
        if patient_ready_for_transport is not True:
            raise InvalidTransitionError("Patient is not ready for transport")
        _, transport = self.remaining_route()
        self._check_route(transport, "load the patient", sim_time)
        mission.patient_loaded_at = sim_time
        mission.patient_on_board = True
        return self._transition(TransportPhase.TRANSPORTING, sim_time=sim_time,
                                note=f"Transporting patient {mission.patient_id} "
                                     f"to {mission.hospital_id}")

    def arrive_at_hospital(self, *, sim_time: float | None = None) -> AgentMessage | None:
        """Arrive at the hospital; refused while the remaining transport leg is invalid."""
        mission = self._require_mission(TransportPhase.TRANSPORTING)
        _, transport = self.remaining_route()
        self._check_route(transport, "arrive at the hospital", sim_time)
        mission.arrived_hospital_at = sim_time
        self.location = mission.hospital_location
        return self._transition(TransportPhase.AT_HOSPITAL, sim_time=sim_time,
                                note=f"Arrived at {mission.hospital_id}")

    def complete_handover(self, *, sim_time: float | None = None) -> AgentMessage | None:
        """Hand the patient over and become available at the hospital."""
        mission = self._require_mission(TransportPhase.AT_HOSPITAL)
        if mission.route_blocked:
            raise RouteBlockedError(
                "Mission is marked blocked; a blocked mission is never completed")
        if self.location != mission.hospital_location:
            raise RouteBlockedError("Ambulance is not at the mission hospital")
        mission.patient_on_board = False
        before = len(self.outbox)
        self._close_mission("completed", note="Patient handed over", sim_time=sim_time)
        return self.outbox[-1] if len(self.outbox) > before else None

    def mark_out_of_service(
        self,
        reason: str,
        *,
        case_id: str | None = None,
        sim_time: float | None = None,
    ) -> AgentMessage | None:
        """Record a breakdown. An active commitment stays until the Commander releases it.

        Patient custody (patient_on_board) and route state are unchanged.
        """
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A failure reason is required")
        if self.phase == TransportPhase.OUT_OF_SERVICE:
            raise InvalidTransitionError("Ambulance is already out of service")
        self.out_of_service_reason = reason.strip()
        self._phase_before_failure = self.phase
        return self._transition(TransportPhase.OUT_OF_SERVICE, sim_time=sim_time,
                                note=self.out_of_service_reason, case_id=case_id)

    def transfer_to_support(self, patient_id: str, location: str, support_id: str,
                            *, sim_time: float | None = None) -> None:
        """Trusted simulated handoff to an already-present, verified support custodian.

        The recovery coordinator must verify and establish support custody first.
        This is deliberately distinct from hospital completion; a broken vehicle
        stays out of service, and this mission is not marked as delivered.
        """
        mission = self.mission
        if (mission is None or not mission.patient_on_board or mission.patient_id != patient_id
                or self.location != location or not self.ledger.is_active(mission.commitment_id)
                or self.phase not in {TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL,
                                      TransportPhase.OUT_OF_SERVICE}
                or not isinstance(support_id, str) or not support_id.strip()):
            raise InvalidTransitionError("A matching onboard patient and verified support handoff are required")
        previous = self.phase
        note = f"Patient custody transferred to {support_id}"
        update = None
        if previous != TransportPhase.OUT_OF_SERVICE:
            update = self._prepare_status_update(AgentStatus.AVAILABLE, mission.case_id, patient_id)
        mission.patient_on_board = False
        mission.outcome = "transferred"
        self.ledger.close(mission.commitment_id, "released")
        self.mission_history.append(mission)
        self.mission = None
        if previous != TransportPhase.OUT_OF_SERVICE:
            self.phase = TransportPhase.AVAILABLE
        self.history.append(PhaseTransition(previous=previous, phase=self.phase,
                                             location=self.location, sim_time=sim_time, note=note))
        if update is not None:
            self.outbox.append(update)

    def restore_service(
        self,
        *,
        case_id: str | None = None,
        sim_time: float | None = None,
    ) -> AgentMessage | None:
        """Return to service.

        Without a mission the ambulance becomes available. With the patient
        on board it resumes the interrupted phase (the route still has to be
        drivable before it can arrive anywhere). A mission without a patient
        must first be released by the Commander.
        """
        if self.phase != TransportPhase.OUT_OF_SERVICE:
            raise InvalidTransitionError("Ambulance is not out of service")
        if self.mission is not None and self.mission.patient_on_board:
            resume = self._phase_before_failure
            self.out_of_service_reason = None
            return self._transition(resume, sim_time=sim_time, case_id=case_id,
                                    note=f"Restored to service; resuming {resume.value}")
        if self.mission is not None or len(self.ledger):
            raise InvalidTransitionError(
                "Active commitment must be released before restoring service")
        self.out_of_service_reason = None
        return self._transition(TransportPhase.AVAILABLE, sim_time=sim_time,
                                note="Restored to service", case_id=case_id)

    # ==================================================
    # Transitions and Commander status updates
    # ==================================================

    def _transition(
        self,
        phase: TransportPhase,
        *,
        note: str | None = None,
        sim_time: float | None = None,
        case_id: str | None = None,
        patient_id: str | None = None,
    ) -> AgentMessage | None:
        previous = self.phase
        if phase not in ALLOWED_TRANSITIONS[previous]:
            raise InvalidTransitionError(
                f"Invalid ambulance transition: {previous.value} -> {phase.value}")

        if self.mission is not None:
            case_id = case_id or self.mission.case_id
            patient_id = patient_id or self.mission.patient_id
            if phase == TransportPhase.ASSIGNED:
                self.mission.assigned_at = sim_time

        # Validate the status update before changing state, so a missing
        # case ID cannot leave the ambulance half-transitioned.
        update = self._prepare_status_update(PHASE_AGENT_STATUS[phase], case_id, patient_id)

        self.phase = phase
        self.history.append(PhaseTransition(
            previous=previous, phase=phase, location=self.location,
            sim_time=sim_time, note=note))

        if update is not None:
            self.outbox.append(update)
        return update

    def _expected_registry_status(self) -> AgentStatus:
        """Registry status once all queued updates are applied."""
        for message in reversed(self.outbox):
            return AgentStatus(message.payload["status"])
        return self.status

    def _prepare_status_update(
        self,
        status: AgentStatus,
        case_id: str | None,
        patient_id: str | None,
    ) -> AgentMessage | None:
        if status == self._expected_registry_status():
            return None

        case_id = case_id or self._last_case_id
        if case_id is None:
            raise ValueError(
                "A case ID is required to report status to the Commander")

        self._update_sequence += 1
        self._last_case_id = case_id
        return AgentMessage(
            conversation_id=f"{self.agent_id}-STATUS-{self._update_sequence:04d}",
            case_id=case_id,
            patient_id=patient_id,
            agent=self.agent_type,
            agent_id=self.agent_id,
            recipient=AgentType.COMMANDER,
            recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE,
            task=self.TASK,
            status=status,
            payload={"action": "agent_status", "status": status.value},
        )

    def _refuse_unsafe_flush(self) -> None:
        if handling_in_current_task(self):
            raise FlushRefusedError("Status updates cannot be flushed inside handle_message")
        if self.flush_guard is not None:
            self.flush_guard.check(f"{self.agent_id} status update flush")

    async def flush_updates(self) -> list[Any]:
        """Send queued status updates, in order, through the update sink.

        Must be called outside handle_message. A message that fails to send
        stays at the front of the queue and the exception propagates.
        """
        self._refuse_unsafe_flush()
        if self.update_sink is None:
            raise RuntimeError("No update sink configured for this ambulance")
        async with self._flush_lock:
            results = []
            while self.outbox:
                # Re-check right before each delivery: no await separates the
                # check from handing the message to the sink.
                self._refuse_unsafe_flush()
                results.append(await self.update_sink(self.outbox[0]))
                self.outbox.pop(0)
            return results

    # ==================================================
    # Inspection
    # ==================================================

    def snapshot(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "agent_type": self.agent_type.value,
            "registry_status": self.status.value,
            "phase": self.phase.value,
            "station": self.station,
            "location": self.location,
            "capacity": self.capacity,
            "available_for_assignment": self.is_available_for_assignment,
            "out_of_service_reason": self.out_of_service_reason,
            "mission": self.mission.model_dump(mode="json") if self.mission else None,
            "mission_history": [m.model_dump(mode="json") for m in self.mission_history],
            "history": [t.model_dump(mode="json") for t in self.history],
            "commitments": self.ledger.snapshot(),
            "pending_updates": len(self.outbox),
        }
