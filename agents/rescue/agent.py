"""Rescue team agent (Member 5).

The agent offers extraction capacity, secures one team per commitment, and
keeps execution separate from coordination: a confirmed commitment alone does
not authorize entry into an unsafe scene.
"""

import asyncio
import math
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from common.base_agent import BaseAgent
from common.enums import AgentStatus, AgentType, MessageType, TaskType
from common.messages import AgentMessage
from common.models import RescueProposal, ResponsePlan
from agents.commitment_ledger import (
    CommitmentLedger, LedgerEntry, parse_commitment_request,
    partial_acknowledgment,
)
from agents.flush_guard import FlushRefusedError
from agents.rescue.models import RescuePhase, RescueProgress, RescueTeamProfile

UpdateSink = Callable[[AgentMessage], Awaitable[Any]]


class RescueAgent(BaseAgent):
    TASK = TaskType.PATIENT_EXTRACTION

    def __init__(self, agent_id: str, *, extraction_eta: float = 10.0,
                 commander_id: str = "CMD-01",
                 access_capabilities: Iterable[str] = ("standard",),
                 update_sink: UpdateSink | None = None) -> None:
        super().__init__(agent_id, AgentType.RESCUE)
        if (isinstance(extraction_eta, bool) or not isinstance(extraction_eta, (int, float)) or not math.isfinite(extraction_eta) or extraction_eta < 0):
            raise ValueError("extraction_eta must be a finite, non-negative number")
        if not commander_id.strip():
            raise ValueError("Commander ID cannot be empty")
        self.extraction_eta = float(extraction_eta)
        self.commander_id = commander_id.strip()
        capabilities = list(access_capabilities)
        if any(not isinstance(item, str) or not item.strip() for item in capabilities):
            raise ValueError("access_capabilities must contain non-empty strings")
        self.profile = RescueTeamProfile(
            agent_id=self.agent_id,
            access_capabilities={item.strip() for item in capabilities})
        self.access_capabilities = frozenset(self.profile.access_capabilities)
        self.update_sink = update_sink
        self.flush_guard = None
        self.ledger = CommitmentLedger()
        self._issued: dict[str, tuple[str, str, str, bool, bool, str, frozenset[str]]] = {}
        self._executing: str | None = None
        self.history: list[dict] = []
        self.outbox: list[AgentMessage] = []
        self.rejected_updates: list[tuple[AgentMessage, str]] = []
        self.progress: dict[str, RescueProgress] = {}
        self._update_sequence = 0
        self._handling_tasks: list[asyncio.Task | None] = []
        self._flush_lock = asyncio.Lock()
        self._last_case_id: str | None = None

    @property
    def available(self) -> bool:
        return self.status == AgentStatus.AVAILABLE and not self.ledger.active()

    async def handle_message(self, message: AgentMessage) -> AgentMessage:
        task = asyncio.current_task()
        self._handling_tasks.append(task)
        try:
            self.validate_recipient(message)
            if message.task != self.TASK:
                return self._refuse(message, "Unsupported task for a rescue agent")
            if message.message_type == MessageType.REQUEST_FOR_PROPOSALS:
                return self._proposal(message)
            action = message.payload.get("action")
            if message.message_type == MessageType.ACCEPT and action == "commit":
                return self._commit(message)
            if message.message_type == MessageType.INFORM and action == "release":
                return self._release(message)
            return self._refuse(message, "Unsupported message type or action",
                                partial_acknowledgment(message))
        finally:
            self._handling_tasks.remove(task)

    def _refuse(self, message, reason, payload=None):
        return self.create_reply(message, MessageType.REFUSE,
                                 payload={**(payload or {}), "reason": reason})

    def _proposal(self, message):
        if not message.patient_id:
            return self._refuse(message, "Proposal requests require a patient ID")
        requirements = message.payload.get("access_requirements", ["standard"])
        if (not isinstance(requirements, list)
                or any(not isinstance(item, str) or not item.strip() for item in requirements)):
            return self._refuse(message, "access_requirements must be a list of non-empty strings")
        requirements = frozenset(item.strip() for item in requirements)
        access_met = requirements.issubset(self.access_capabilities)
        proposal = RescueProposal(
            case_id=message.case_id, patient_id=message.patient_id,
            conversation_id=message.conversation_id, agent_id=self.agent_id,
            ready=self.available and access_met, extraction_eta=self.extraction_eta)
        self._issued[str(proposal.proposal_id)] = (
            message.case_id, message.patient_id, message.conversation_id,
            proposal.ready, access_met, message.payload.get("pickup_location", ""),
            requirements)
        self._last_case_id = message.case_id
        return self.create_reply(message, MessageType.PROPOSE, eta=self.extraction_eta,
                                 payload={"proposal": proposal.model_dump(mode="json"),
                                          "access_requirements": sorted(requirements),
                                          "access_requirements_met": access_met,
                                          "constraints": [] if access_met else [
                                              f"unsupported_access:{item}"
                                              for item in sorted(requirements - self.access_capabilities)]})

    def _commit(self, message):
        try:
            req = parse_commitment_request(message)
        except ValueError as exc:
            return self._refuse(message, str(exc), partial_acknowledgment(message))
        ack = req.acknowledgment
        if self.ledger.closed_reason(req.commitment_id):
            return self._refuse(message, "Commitment was released and cannot be re-activated", ack)
        if self.ledger.is_active(req.commitment_id):
            if not self.ledger.matches(req):
                return self._refuse(message, "Conflicting request for an active commitment ID", ack)
            return self.create_reply(message, MessageType.ACCEPT, payload=ack)
        issued = self._issued.get(req.proposal_id)
        if issued is None or issued[:3] != (
                message.case_id, message.patient_id, message.conversation_id):
            return self._refuse(message, "Unknown or mismatched rescue proposal", ack)
        if not issued[3]:
            return self._refuse(message, "Rescue proposal was not ready", ack)
        if not self.available:
            return self._refuse(message, "Rescue team is already committed or unavailable", ack)
        if req.plan is None:
            return self._refuse(message, "Missing response plan", ack)
        try:
            plan = ResponsePlan.model_validate(req.plan)
        except Exception:
            return self._refuse(message, "Invalid response plan", ack)
        if (str(plan.plan_id) != req.plan_id
                or plan.rescue.agent_id != self.agent_id
                or str(plan.rescue.proposal_id) != req.proposal_id
                or not plan.rescue.ready
                or plan.rescue.extraction_eta != self.extraction_eta
                or plan.case_id != message.case_id
                or plan.patient_id != message.patient_id
                or plan.conversation_id != message.conversation_id):
            return self._refuse(message, "Plan does not select this rescue proposal", ack)
        self.ledger.activate(LedgerEntry(req.commitment_id, req.plan_id, req.proposal_id,
                                         message.case_id, message.patient_id,
                                         message.conversation_id))
        self.history.append({"event": "committed", **ack})
        self._queue_progress(req.commitment_id, RescuePhase.ACCEPTED, 0)
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    def _release(self, message):
        try:
            req = parse_commitment_request(message)
        except ValueError as exc:
            return self._refuse(message, str(exc), partial_acknowledgment(message))
        ack = req.acknowledgment
        if self.ledger.is_active(req.commitment_id) and not self.ledger.matches(req):
            return self._refuse(message, "Release identifiers do not match the active commitment", ack)
        if self._executing == req.commitment_id:
            return self._refuse(message, "Cannot release a team during active extraction", ack)
        self.ledger.close(req.commitment_id, "released")
        self.history.append({"event": "released", **ack})
        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    def begin_extraction(self, commitment_id: str, *, scene_is_safe: bool,
                         execution_authorized: bool,
                         access_requirements: Iterable[str] | None = None) -> None:
        """Begin only after independent safety and execution authorization checks."""
        if not self.ledger.is_active(commitment_id):
            raise ValueError("No matching active rescue commitment")
        if not scene_is_safe:
            raise ValueError("Cannot extract from an unsafe scene")
        if not execution_authorized:
            raise ValueError("Execution has not been authorized")
        issued = self._issued.get(self.ledger.get(commitment_id).proposal_id)
        requirements = (issued[6] if access_requirements is None and issued is not None
                        else frozenset(access_requirements or ()))
        if (issued is None or not issued[4]
                or not requirements.issubset(issued[6])
                or not requirements.issubset(self.access_capabilities)):
            raise ValueError("Rescue team does not meet the scene access requirements")
        if self._executing is not None:
            raise ValueError("Rescue team is already extracting a patient")
        self._executing = commitment_id
        self.status = AgentStatus.BUSY
        self._queue_progress(commitment_id, RescuePhase.IN_PROGRESS, 1,
                             scene_is_safe=True, access_requirements_met=True)
        self.history.append({"event": "extraction_started", "commitment_id": commitment_id})

    def report_progress(self, commitment_id: str, progress: float) -> None:
        if self._executing != commitment_id:
            raise ValueError("No matching active extraction")
        previous = self.progress[commitment_id]
        if (isinstance(progress, bool) or not isinstance(progress, (int, float))
                or not 0 < progress < 100 or progress <= previous.progress):
            raise ValueError("Progress must increase to a percentage between 1 and 99")
        self._queue_progress(commitment_id, RescuePhase.IN_PROGRESS, float(progress),
                             scene_is_safe=True, access_requirements_met=True)
        self.history.append({"event": "progress", "commitment_id": commitment_id,
                             "progress": float(progress)})

    def complete_extraction(self, commitment_id: str, *,
                            patient_ready_for_transport: bool = True) -> None:
        if self._executing != commitment_id:
            raise ValueError("No matching active extraction")
        if not isinstance(patient_ready_for_transport, bool):
            raise ValueError("patient_ready_for_transport must be a boolean")
        self._queue_progress(commitment_id, RescuePhase.COMPLETED, 100,
                             scene_is_safe=True, access_requirements_met=True,
                             patient_ready_for_transport=patient_ready_for_transport)
        self.history.append({"event": "extraction_completed", "commitment_id": commitment_id})
        self._executing = None
        self.ledger.close(commitment_id, "completed")
        self.status = AgentStatus.AVAILABLE

    def fail_extraction(self, commitment_id: str, reason: str) -> None:
        if self._executing != commitment_id:
            raise ValueError("No matching active extraction")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A failure reason is required")
        previous = self.progress[commitment_id]
        self._queue_progress(commitment_id, RescuePhase.FAILED, previous.progress,
                             scene_is_safe=previous.scene_is_safe,
                             access_requirements_met=previous.access_requirements_met,
                             reason=reason.strip())
        self.history.append({"event": "extraction_failed", "commitment_id": commitment_id,
                             "reason": reason.strip()})
        self._executing = None
        self.status = AgentStatus.FAILED

    def restore_service(self) -> None:
        """Return a failed team to service once the Commander has released it."""
        if self.status != AgentStatus.FAILED:
            raise ValueError("Rescue team is not out of service")
        if self.ledger.active():
            raise ValueError("The failed commitment must be released before restoring service")
        self.status = AgentStatus.AVAILABLE
        self._update_sequence += 1
        self.outbox.append(AgentMessage(
            conversation_id=f"{self.agent_id}-STATUS-{self._update_sequence:04d}",
            case_id=self._last_case_id, agent=self.agent_type, agent_id=self.agent_id,
            recipient=AgentType.COMMANDER, recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE, task=self.TASK,
            status=AgentStatus.AVAILABLE,
            payload={"action": "agent_status", "status": AgentStatus.AVAILABLE.value}))
        self.history.append({"event": "restored"})

    def _queue_progress(self, commitment_id: str, phase: RescuePhase, progress: float,
                        *, scene_is_safe: bool = False,
                        access_requirements_met: bool = False,
                        patient_ready_for_transport: bool = False,
                        reason: str | None = None) -> None:
        entry = self.ledger.get(commitment_id)
        update = RescueProgress(
            commitment_id=commitment_id, plan_id=entry.plan_id,
            case_id=entry.case_id, patient_id=entry.patient_id,
            conversation_id=entry.conversation_id, phase=phase, progress=progress,
            scene_is_safe=scene_is_safe,
            access_requirements_met=access_requirements_met,
            patient_ready_for_transport=patient_ready_for_transport, reason=reason)
        self.progress[commitment_id] = update
        self._update_sequence += 1
        self._last_case_id = entry.case_id
        self.outbox.append(AgentMessage(
            conversation_id=entry.conversation_id, case_id=entry.case_id,
            patient_id=entry.patient_id, agent=self.agent_type, agent_id=self.agent_id,
            recipient=AgentType.COMMANDER, recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE, task=self.TASK,
            payload={"action": "rescue_progress", "commitment_id": commitment_id,
                     "plan_id": entry.plan_id, "phase": phase.value,
                     "progress": progress, "scene_is_safe": scene_is_safe,
                     "access_requirements_met": access_requirements_met,
                     "patient_ready_for_transport": patient_ready_for_transport,
                     "reason": reason}))

    def _refuse_unsafe_flush(self) -> None:
        if any(task == asyncio.current_task() for task in self._handling_tasks):
            raise FlushRefusedError("Status updates cannot be flushed inside handle_message")
        if self.flush_guard is not None:
            self.flush_guard.check(f"{self.agent_id} status update flush")

    async def flush_updates(self) -> list[Any]:
        """Deliver queued updates in order.

        A delivery that raises stays queued for retry. An update the Commander
        rejects as invalid is moved to ``rejected_updates`` so it cannot block
        every later update.
        """
        from commander.updates import InvalidUpdateError

        self._refuse_unsafe_flush()
        if self.update_sink is None:
            raise RuntimeError("No update sink configured for this rescue agent")
        async with self._flush_lock:
            results = []
            while self.outbox:
                self._refuse_unsafe_flush()
                try:
                    results.append(await self.update_sink(self.outbox[0]))
                except InvalidUpdateError as exc:
                    self.rejected_updates.append((self.outbox[0], str(exc)))
                self.outbox.pop(0)
            return results

    def snapshot(self) -> dict:
        return {"agent_id": self.agent_id, "agent_type": self.agent_type.value,
                "status": self.status.value, "available": self.available,
                "extraction_eta": self.extraction_eta,
                "executing_commitment": self._executing,
                "access_capabilities": sorted(self.access_capabilities),
                "profile": self.profile.model_dump(mode="json"),
                "patient_ready_for_transport": any(
                    state.patient_ready_for_transport for state in self.progress.values()),
                "progress": {cid: state.model_dump(mode="json")
                             for cid, state in self.progress.items()},
                "commitments": self.ledger.snapshot(), "history": list(self.history),
                "pending_updates": len(self.outbox),
                "rejected_updates": [{"message_id": str(m.message_id), "reason": r}
                                     for m, r in self.rejected_updates]}
