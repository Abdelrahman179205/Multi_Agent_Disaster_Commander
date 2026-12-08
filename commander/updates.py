from uuid import UUID

from common.enums import AgentType, AgentStatus, HazardStatus, MessageType, TaskType
from common.messages import AgentMessage
from common.models import ResponsePlan
from commander.registry import AgentRegistry
from commander.state import OperationalState
from commander.trace import EventTrace, EventType
from commander.transport_routes import TransportRoutes


class InvalidUpdateError(ValueError):
    pass


class OperationalUpdates:
    """Validated, in-memory environmental facts. Apply under the decision lock."""

    ROLE_TASKS = {
        AgentType.INCIDENT_MITIGATION: TaskType.HAZARD_MITIGATION,
        AgentType.RESCUE: TaskType.PATIENT_EXTRACTION,
        AgentType.EMERGENCY_VEHICLE: TaskType.PATIENT_TRANSPORT,
        AgentType.ROAD_TRAFFIC: TaskType.ROUTE_PLANNING,
        AgentType.HOSPITAL: TaskType.HOSPITAL_RESERVATION,
    }

    def __init__(self, registry: AgentRegistry, state: OperationalState,
                 trace: EventTrace, commander_id: str):
        self.registry = registry
        self.state = state
        self.trace = trace
        self.commander_id = commander_id
        self.closed_segments: set[tuple[str, str]] = set()
        self.revoked_reservations: set[tuple[str, str]] = set()
        self._seen: dict[UUID, AgentMessage] = {}
        self.transport_routes = TransportRoutes(state, trace)

    @staticmethod
    def _identifier(value) -> str:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise InvalidUpdateError("Expected a non-empty, trimmed identifier")
        return value

    @staticmethod
    def _fields(payload: dict, *fields: str) -> None:
        if set(payload) != set(fields) | {"action"}:
            raise InvalidUpdateError("Unexpected or missing update payload fields")

    def _validate(self, message: AgentMessage):
        if (message.message_type != MessageType.STATUS_UPDATE
                or message.recipient != AgentType.COMMANDER
                or message.recipient_id != self.commander_id
                or message.in_reply_to is not None):
            raise InvalidUpdateError("Expected an unsolicited STATUS_UPDATE addressed to Commander")
        agent = self.registry.get(message.agent_id)
        if agent.agent_type != message.agent or self.ROLE_TASKS.get(message.agent) != message.task:
            raise InvalidUpdateError("Sender role or task mismatch")
        self.state.get_incident(message.case_id)
        if message.patient_id is not None:
            self.state.get_patient(message.case_id, message.patient_id)
        payload = message.payload
        action = payload.get("action")
        if action in ("road_closed", "road_opened"):
            if message.agent != AgentType.ROAD_TRAFFIC:
                raise InvalidUpdateError("Only road agents may update roads")
            self._fields(payload, "origin", "destination")
            origin = self._identifier(payload["origin"])
            destination = self._identifier(payload["destination"])
            if origin == destination:
                raise InvalidUpdateError("Road endpoints must differ")
            return action, (origin, destination)
        if action == "hazard_changed":
            if message.agent != AgentType.INCIDENT_MITIGATION:
                raise InvalidUpdateError("Only mitigation agents may update hazards")
            self._fields(payload, "hazard_status", "safe_zones")
            status = HazardStatus(payload["hazard_status"])
            zones = payload["safe_zones"]
            if not isinstance(zones, list):
                raise InvalidUpdateError("safe_zones must be a list")
            zones = [self._identifier(zone) for zone in zones]
            if len(zones) != len(set(zones)) or (status != HazardStatus.SAFE and zones):
                raise InvalidUpdateError("Invalid safe zones for hazard status")
            if message.status is not None and message.status != status:
                raise InvalidUpdateError("Conflicting outer hazard status")
            return action, (status, zones)
        if action == "agent_status":
            self._fields(payload, "status")
            status = AgentStatus(payload["status"])
            if message.status is not None and message.status != status:
                raise InvalidUpdateError("Conflicting outer agent status")
            return action, status
        if action == "reservation_revoked":
            if message.agent != AgentType.HOSPITAL:
                raise InvalidUpdateError("Only hospitals may revoke reservations")
            self._fields(payload, "reservation_id")
            reservation = self._identifier(payload["reservation_id"])
            for commitment in self.state.list_commitments():
                if (commitment.agent == AgentType.HOSPITAL
                        and commitment.agent_id == message.agent_id
                        and commitment.reservation_id == reservation):
                    plan = self.state.get_plan(commitment.plan_id)
                    if (plan.case_id == message.case_id
                            and plan.patient_id == message.patient_id
                            and plan.conversation_id == message.conversation_id):
                        return action, (message.agent_id, reservation)
            raise InvalidUpdateError("Unknown reservation for this case, patient and conversation")
        raise InvalidUpdateError("Unsupported update action")

    def apply(self, message: AgentMessage) -> bool:
        """Return False for an exact replay. Reject malformed or conflicting updates."""
        try:
            message = AgentMessage.model_validate(message.model_dump())
            previous = self._seen.get(message.message_id)
            if previous is not None:
                if previous != message:
                    raise InvalidUpdateError("Conflicting duplicate message ID")
                return False
            action, value = self._validate(message)
        except (ValueError, KeyError, TypeError) as exc:
            self.trace.record(EventType.MESSAGE_REJECTED, "Operational update rejected",
                              case_id=message.case_id, agent_id=message.agent_id,
                              message_id=message.message_id, details={"reason": str(exc)})
            raise InvalidUpdateError(str(exc)) from exc

        self.trace.record_message(message, EventType.MESSAGE_RECEIVED)
        if action == "road_closed":
            self.closed_segments.add(value)
        elif action == "road_opened":
            self.closed_segments.discard(value)
        elif action == "reservation_revoked":
            self.revoked_reservations.add(value)
        elif action == "hazard_changed":
            status, zones = value
            old = self.state.get_incident(message.case_id).hazard_status
            self.state.update_hazard(message.case_id, status, zones)
            self.trace.record(EventType.HAZARD_UPDATED, "Operational hazard update applied",
                              case_id=message.case_id, agent_id=message.agent_id,
                              details={"previous_status": old.value, "hazard_status": status.value,
                                       "safe_zones": zones})
        elif action == "agent_status":
            old = self.registry.get(message.agent_id).status
            self.registry.update_status(message.agent_id, value)
            self.trace.record(EventType.AGENT_STATUS_CHANGED, "Operational agent status applied",
                              case_id=message.case_id, agent_id=message.agent_id,
                              details={"previous_status": old.value, "new_status": value.value})
        self._seen[message.message_id] = message.model_copy(deep=True)
        return True

    def violations(self, plan: ResponsePlan) -> tuple[str, ...]:
        segments = self.transport_routes.segments(plan)
        reasons = [f"road_closed:{a}->{b}" for a, b in sorted(segments & self.closed_segments)]
        for commitment in self.state.list_commitments(plan.plan_id):
            if (commitment.agent == AgentType.HOSPITAL
                    and (commitment.agent_id, commitment.reservation_id) in self.revoked_reservations):
                reasons.append(f"hospital_reservation_invalidated:{commitment.agent_id}:{commitment.reservation_id}")
        return tuple(reasons)

    def snapshot(self) -> dict:
        return {"closed_segments": [list(edge) for edge in sorted(self.closed_segments)],
                "revoked_reservations": [list(key) for key in sorted(self.revoked_reservations)],
                "processed_updates": len(self._seen),
                "transport_routes": self.transport_routes.snapshot()}
