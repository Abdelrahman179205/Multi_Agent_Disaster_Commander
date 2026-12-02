"""Incident and Mitigation Agent (Member 2), agent ID ``MIT-01``.

Responsibilities (team work distribution, Member 2):

* Represent the incident, hazard status, victim reports and safe zones.
* Model mitigation updates, including whether a zone / entry route is safe.
* Publish incident and mitigation updates to the Commander.
* Answer requests with the current hazard state, safe-access status and
  relevant constraints.

How it talks to the Commander (contract v0.4)
---------------------------------------------
*Answers* (``handle_message``), task ``incident_assessment`` or
``hazard_mitigation``:

* REQUEST_FOR_PROPOSALS -> PROPOSE with ``{"assessment": {...}}``
* INFORM                -> STATUS_UPDATE with ``{"assessment": {...}}``
* INFORM action=release -> ACCEPT (the agent never holds commitments, so a
  release is always harmless and idempotent)
* ACCEPT action=commit  -> REFUSE (mitigation is not part of a response plan)
* anything else         -> REFUSE with a reason

An optional ``"zone"`` (or ``"location"``) in the request payload adds
``safe_access`` and the blocking ``constraints`` for that zone. A request
with a ``patient_id`` and no zone is answered for that patient's location.

*Publishes* (unsolicited STATUS_UPDATE, task ``hazard_mitigation``):

* ``{"action": "hazard_changed", "hazard_status": ..., "safe_zones": [...]}``
  whenever the derived (status, safe zones) pair changes.
* ``{"action": "agent_status", "status": ...}`` for the agent's own status.

Updates are queued in ``outbox`` and only delivered by ``flush_updates()``,
which refuses to run inside ``handle_message`` or inside a Commander
operation, because the Commander processes updates under the same lock it
holds while talking to agents (contract v0.4, lock reentry rule).
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from common.base_agent import BaseAgent
from common.enums import AgentStatus, AgentType, HazardStatus, MessageType, TaskType
from common.messages import AgentMessage
from common.models import Incident

from agents.flush_guard import FlushRefusedError, handling_in_current_task
from agents.incident_mitigation.models import (
    EntryRoute,
    Hazard,
    HazardSeverity,
    HazardType,
    IncidentScene,
    MitigationState,
    VictimReport,
)

UpdateSink = Callable[[AgentMessage], Awaitable[Any]]


class SceneError(ValueError):
    """A scene change was impossible (unknown case, hazard, route, unsafe clearance...)."""


class IncidentMitigationAgent(BaseAgent):

    TASKS = {TaskType.INCIDENT_ASSESSMENT, TaskType.HAZARD_MITIGATION}
    UPDATE_TASK = TaskType.HAZARD_MITIGATION

    def __init__(
        self,
        agent_id: str = "MIT-01",
        *,
        commander_id: str = "CMD-01",
        update_sink: UpdateSink | None = None,
    ) -> None:
        super().__init__(agent_id, AgentType.INCIDENT_MITIGATION)
        self.commander_id = commander_id
        self.update_sink = update_sink
        self.flush_guard = None                       # optional shared FlushGuard
        self.scenes: dict[str, IncidentScene] = {}
        self.outbox: list[AgentMessage] = []
        self.rejected_updates: list[tuple[AgentMessage, str]] = []
        self._published: dict[str, tuple[HazardStatus, tuple[str, ...]]] = {}
        self._update_sequence = 0
        self._handling = 0
        self._handling_tasks: list = []
        self._flush_lock = asyncio.Lock()

    # ==================================================
    # Incident registration
    # ==================================================

    def open_incident(self, incident: Incident, *, sim_time: float | None = None) -> IncidentScene:
        """Start tracking an incident. The Commander is assumed to know it as
        given (new incidents are UNSAFE with no cleared zones)."""
        if incident.case_id in self.scenes:
            raise SceneError(f"Incident already open: {incident.case_id}")
        scene = IncidentScene(incident)
        self.scenes[incident.case_id] = scene
        self._published[incident.case_id] = (incident.hazard_status, tuple(incident.safe_zones))
        scene.record("incident_opened", incident.description, sim_time=sim_time)
        self._publish_if_changed(scene)
        return scene

    def scene(self, case_id: str) -> IncidentScene:
        try:
            return self.scenes[case_id]
        except KeyError as exc:
            raise SceneError(f"Unknown incident: {case_id}") from exc

    # ==================================================
    # Scene changes (each one may queue a hazard_changed update)
    # ==================================================

    def report_hazard(self, case_id: str, hazard_type: HazardType | str, zones: list[str], *,
                      severity: HazardSeverity | str = HazardSeverity.HIGH,
                      description: str = "", hazard_id: str | None = None,
                      sim_time: float | None = None) -> Hazard:
        scene = self.scene(case_id)
        fields = dict(hazard_type=HazardType(hazard_type), zones=list(zones),
                      severity=HazardSeverity(severity), description=description)
        if hazard_id is not None:
            if hazard_id in scene.hazards:
                raise SceneError(f"Duplicate hazard ID: {hazard_id}")
            fields["hazard_id"] = hazard_id
        hazard = Hazard(**fields)
        scene.hazards[hazard.hazard_id] = hazard
        # A new danger voids earlier clearances of the zones it affects.
        scene.cleared_zones.difference_update(hazard.zones)
        scene.record("hazard_reported", f"{hazard.hazard_type.value} in {hazard.zones}",
                     sim_time=sim_time)
        self._publish_if_changed(scene)
        return hazard

    def start_mitigation(self, case_id: str, hazard_id: str, *,
                         sim_time: float | None = None) -> Hazard:
        return self._set_hazard_state(case_id, hazard_id, MitigationState.MITIGATING,
                                      "mitigation_started", sim_time)

    def complete_mitigation(self, case_id: str, hazard_id: str, *,
                            sim_time: float | None = None) -> Hazard:
        return self._set_hazard_state(case_id, hazard_id, MitigationState.NEUTRALISED,
                                      "mitigation_completed", sim_time)

    def escalate_hazard(self, case_id: str, hazard_id: str, *,
                        severity: HazardSeverity | str | None = None,
                        sim_time: float | None = None) -> Hazard:
        """The hazard is dangerous again (e.g. renewed gas leak, secondary collapse)."""
        scene = self.scene(case_id)
        hazard = self._hazard(scene, hazard_id)
        if severity is not None:
            hazard.severity = HazardSeverity(severity)
        hazard.state = MitigationState.ACTIVE
        scene.cleared_zones.difference_update(hazard.zones)
        scene.record("hazard_escalated", hazard.hazard_id, sim_time=sim_time)
        self._publish_if_changed(scene)
        return hazard

    def clear_zone(self, case_id: str, zone: str, *, sim_time: float | None = None) -> None:
        """Mitigation team declares a zone safe to enter."""
        scene = self.scene(case_id)
        blocking = scene.hazards_in(zone)
        if blocking:
            raise SceneError(f"Cannot clear {zone}: active hazards "
                             f"{[h.hazard_id for h in blocking]}")
        scene.cleared_zones.add(zone)
        scene.record("zone_cleared", zone, sim_time=sim_time)
        self._publish_if_changed(scene)

    def revoke_zone(self, case_id: str, zone: str, *, reason: str = "",
                    sim_time: float | None = None) -> None:
        scene = self.scene(case_id)
        scene.cleared_zones.discard(zone)
        scene.record("zone_revoked", f"{zone} {reason}".strip(), sim_time=sim_time)
        self._publish_if_changed(scene)

    def add_entry_route(self, case_id: str, route_id: str, zone: str, *, open: bool = True,
                        sim_time: float | None = None) -> EntryRoute:
        scene = self.scene(case_id)
        if route_id in scene.entry_routes:
            raise SceneError(f"Duplicate entry route: {route_id}")
        route = EntryRoute(route_id=route_id, zone=zone, open=open,
                           blocked_reason=None if open else "registered_closed")
        scene.entry_routes[route_id] = route
        scene.record("entry_route_added", f"{route_id} -> {zone}", sim_time=sim_time)
        self._publish_if_changed(scene)
        return route

    def block_entry_route(self, case_id: str, route_id: str, *, reason: str = "blocked",
                          sim_time: float | None = None) -> EntryRoute:
        return self._set_route(case_id, route_id, False, reason, sim_time)

    def open_entry_route(self, case_id: str, route_id: str, *,
                         sim_time: float | None = None) -> EntryRoute:
        return self._set_route(case_id, route_id, True, None, sim_time)

    def add_victim_report(self, case_id: str, zone: str, *, victim_count: int = 1,
                          priority=None, patient_id: str | None = None, notes: str = "",
                          sim_time: float | None = None) -> VictimReport:
        """Victim reports are scene facts; they do not change safety by themselves."""
        scene = self.scene(case_id)
        report = VictimReport(zone=zone, victim_count=victim_count, priority=priority,
                              patient_id=patient_id, notes=notes, sim_time=sim_time)
        scene.victim_reports.append(report)
        scene.record("victim_reported", f"{victim_count} in {zone}", sim_time=sim_time)
        return report

    def report_agent_status(self, case_id: str, status: AgentStatus | str) -> AgentMessage:
        """Queue an agent_status update (e.g. mitigation team unavailable)."""
        self.scene(case_id)
        status = AgentStatus(status)
        self.status = status
        return self._queue(case_id, {"action": "agent_status", "status": status.value},
                           status=status)

    # ----------------------------------------------

    @staticmethod
    def _hazard(scene: IncidentScene, hazard_id: str) -> Hazard:
        try:
            return scene.hazards[hazard_id]
        except KeyError as exc:
            raise SceneError(f"Unknown hazard: {hazard_id}") from exc

    def _set_hazard_state(self, case_id, hazard_id, state, event, sim_time) -> Hazard:
        scene = self.scene(case_id)
        hazard = self._hazard(scene, hazard_id)
        if hazard.state == MitigationState.NEUTRALISED and state == MitigationState.MITIGATING:
            raise SceneError(f"Hazard {hazard_id} is already neutralised")
        hazard.state = state
        scene.record(event, hazard_id, sim_time=sim_time)
        self._publish_if_changed(scene)
        return hazard

    def _set_route(self, case_id, route_id, is_open, reason, sim_time) -> EntryRoute:
        scene = self.scene(case_id)
        try:
            route = scene.entry_routes[route_id]
        except KeyError as exc:
            raise SceneError(f"Unknown entry route: {route_id}") from exc
        route.open = is_open
        route.blocked_reason = reason
        scene.record("entry_route_opened" if is_open else "entry_route_blocked",
                     f"{route_id} {reason or ''}".strip(), sim_time=sim_time)
        self._publish_if_changed(scene)
        return route

    # ==================================================
    # Publishing to the Commander
    # ==================================================

    def _publish_if_changed(self, scene: IncidentScene) -> AgentMessage | None:
        status, zones = scene.hazard_status(), tuple(scene.safe_zones())
        if self._published.get(scene.case_id) == (status, zones):
            return None
        self._published[scene.case_id] = (status, zones)
        scene.incident.hazard_status = status
        scene.incident.safe_zones = list(zones)
        return self._queue(scene.case_id, {"action": "hazard_changed",
                                           "hazard_status": status.value,
                                           "safe_zones": list(zones)}, status=status)

    def _queue(self, case_id: str, payload: dict, *, status) -> AgentMessage:
        self._update_sequence += 1
        message = AgentMessage(
            conversation_id=f"{self.agent_id}-UPDATE-{self._update_sequence:04d}",
            case_id=case_id,
            agent=self.agent_type,
            agent_id=self.agent_id,
            recipient=AgentType.COMMANDER,
            recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE,
            task=self.UPDATE_TASK,
            status=status,
            payload=payload,
        )
        self.outbox.append(message)
        return message

    def _refuse_unsafe_flush(self) -> None:
        if handling_in_current_task(self):
            raise FlushRefusedError("Mitigation updates cannot be flushed inside handle_message")
        if self.flush_guard is not None:
            self.flush_guard.check(f"{self.agent_id} hazard update flush")

    async def flush_updates(self) -> list[Any]:
        """Deliver queued updates in order through ``update_sink``.

        * Must be awaited outside any handle_message / Commander operation.
        * A delivery that raises stays queued and the exception propagates
          (the Commander ignores exact duplicates, so retrying is safe).
        * An update the Commander rejects as invalid (InvalidUpdateError) is
          moved to ``rejected_updates`` instead of blocking the queue forever.
        """
        from commander.updates import InvalidUpdateError

        self._refuse_unsafe_flush()
        if self.update_sink is None:
            raise RuntimeError("No update sink configured for the mitigation agent")
        async with self._flush_lock:
            results = []
            while self.outbox:
                self._refuse_unsafe_flush()
                message = self.outbox[0]
                try:
                    results.append(await self.update_sink(message))
                except InvalidUpdateError as exc:
                    self.rejected_updates.append((message, str(exc)))
                self.outbox.pop(0)
            return results

    # ==================================================
    # Answering the Commander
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
        payload = message.payload
        action = payload.get("action")

        if message.task not in self.TASKS:
            return self._refuse(message, f"Unsupported task for the mitigation agent: "
                                         f"{message.task.value}")

        if message.message_type == MessageType.INFORM and action == "release":
            # Nothing is ever reserved here, so release is always a harmless no-op.
            return self.create_reply(message, MessageType.ACCEPT,
                                     payload=self._echo(payload, "release"))
        if message.message_type == MessageType.ACCEPT:
            return self.create_reply(message, MessageType.REFUSE, payload={
                **self._echo(payload, action if isinstance(action, str) else "commit"),
                "reason": "The mitigation agent does not take plan commitments"})

        if message.message_type not in (MessageType.REQUEST_FOR_PROPOSALS, MessageType.INFORM):
            return self._refuse(message, "Unsupported message type")
        if message.case_id not in self.scenes:
            return self._refuse(message, f"Unknown incident: {message.case_id}")
        if self.status in (AgentStatus.UNAVAILABLE, AgentStatus.FAILED):
            return self.create_reply(message, MessageType.FAILURE, status=self.status,
                                     payload={"reason": f"Agent is {self.status.value}"})

        scene = self.scenes[message.case_id]
        zone = payload.get("zone", payload.get("location"))
        if zone is not None and (not isinstance(zone, str) or not zone.strip()):
            return self._refuse(message, "zone must be a non-empty string")
        if zone is None and message.patient_id is not None:
            zone = next((p.location for p in scene.incident.patients
                         if p.patient_id == message.patient_id), None)
            if zone is None:
                return self._refuse(message, f"Unknown patient: {message.patient_id}")

        reply_type = (MessageType.PROPOSE
                      if message.message_type == MessageType.REQUEST_FOR_PROPOSALS
                      else MessageType.STATUS_UPDATE)
        return self.create_reply(message, reply_type, status=scene.hazard_status(),
                                 payload={"assessment": scene.assessment(zone)})

    def _refuse(self, message: AgentMessage, reason: str) -> AgentMessage:
        return self.create_reply(message, MessageType.REFUSE, payload={"reason": reason})

    @staticmethod
    def _echo(payload: dict, action: str) -> dict:
        echoed = {key: payload[key] for key in ("commitment_id", "plan_id", "proposal_id")
                  if key in payload}
        return {"action": action, **echoed}

    # ==================================================
    # Inspection
    # ==================================================

    def snapshot(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "status": self.status.value,
            "incidents": {cid: {**scene.assessment(),
                                "history": [e.model_dump(mode="json") for e in scene.history]}
                          for cid, scene in self.scenes.items()},
            "pending_updates": len(self.outbox),
            "rejected_updates": [{"message_id": str(m.message_id), "reason": r}
                                 for m, r in self.rejected_updates],
        }
