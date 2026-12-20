"""Hospital Agent (Member 4), agent IDs ``HOSP-01`` and ``HOSP-02``.

Responsibilities (team work distribution, Member 4):

* Represent a hospital and its available capacity.
* Track capacity, triage suitability and reservation status.
* Answer requests with suitable capacity and constraints.
* Reserve a bed when the Commander selects the hospital, and confirm or
  refuse the reservation.
* Report capacity changes and patient handover status.

How it talks to the Commander (contract v0.4)
---------------------------------------------
*Answers* (``handle_message``), task ``hospital_reservation``:

* REQUEST_FOR_PROPOSALS -> PROPOSE with ``{"proposal": HospitalProposal}``.
  A proposal never reserves a bed.
* ACCEPT action=commit   -> ACCEPT with the acknowledgment identifiers and a
  ``reservation_id``, or REFUSE (with the same identifiers) when the bed is
  no longer available / suitable. Repeating the same commitment_id returns
  the original reservation_id and never takes a second bed.
* INFORM action=release  -> ACCEPT. Always harmless and idempotent. A release
  for an unknown commitment leaves a tombstone, so a delayed commit with
  that commitment_id can never activate afterwards.

*Publishes* (unsolicited STATUS_UPDATE, task ``hospital_reservation``):

* ``{"action": "reservation_revoked", "reservation_id": ...}`` when a
  capacity change removes a bed that was held for a patient.
* ``{"action": "agent_status", "status": ...}`` for the hospital's own status.

Updates are queued in ``outbox`` and only delivered by ``flush_updates()``,
which refuses to run inside ``handle_message`` or inside a Commander
operation (the Commander processes updates under the same lock it holds
while talking to agents; contract v0.4, lock reentry rule).

Triage rule
-----------
Every hospital has ``urgent_reserve`` beds that only CRITICAL / HIGH patients
may take. For a LOW / MEDIUM patient the proposal is ``suitable=False`` when
only that many beds (or fewer) remain. A hospital may also restrict
``accepted_priorities``.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import JsonValue

from common.base_agent import BaseAgent
from common.enums import AgentStatus, AgentType, MessageType, PatientPriority, TaskType
from common.messages import AgentMessage
from common.models import HospitalProposal

from agents.commitment_ledger import (
    CommitmentLedger,
    CommitmentRequestError,
    LedgerEntry,
    parse_commitment_request,
    partial_acknowledgment,
)
from agents.flush_guard import FlushRefusedError, handling_in_current_task
from agents.hospital.models import (
    PRIORITY_RANK,
    URGENT_PRIORITIES,
    AdmittedPatient,
    HospitalEvent,
    HospitalProfile,
    IssuedProposal,
    Reservation,
    ReservationState,
)

UpdateSink = Callable[[AgentMessage], Awaitable[Any]]


class HospitalError(ValueError):
    """A local hospital operation was impossible (unknown patient, bad capacity...)."""


class HospitalAgent(BaseAgent):

    TASK = TaskType.HOSPITAL_RESERVATION

    def __init__(
        self,
        agent_id: str,
        location: str,
        *,
        total_beds: int = 2,
        accepted_priorities=None,
        urgent_reserve: int = 1,
        name: str = "",
        commander_id: str = "CMD-01",
        update_sink: UpdateSink | None = None,
    ) -> None:
        super().__init__(agent_id, AgentType.HOSPITAL)
        if not isinstance(location, str) or not location.strip():
            raise ValueError("Hospital location must be a non-empty string")
        self._check_count(total_beds, "total_beds")
        self._check_count(urgent_reserve, "urgent_reserve")

        self.location = location.strip()
        self.name = name or agent_id
        self.total_beds = total_beds
        self.urgent_reserve = urgent_reserve
        self.surge_beds = 0            # extra beds it may open if the Commander asks
        self.accepted_priorities = frozenset(
            PatientPriority(p) for p in (accepted_priorities or PatientPriority))
        self.commander_id = commander_id
        self.update_sink = update_sink
        self.flush_guard = None                        # optional shared FlushGuard

        self.ledger = CommitmentLedger()
        self.reservations: dict[str, Reservation] = {}     # commitment_id -> Reservation
        self.admitted: dict[str, AdmittedPatient] = {}     # patient_id -> patient in a bed
        self.history: list[HospitalEvent] = []
        self.outbox: list[AgentMessage] = []
        self.rejected_updates: list[tuple[AgentMessage, str]] = []

        self._issued: dict[str, IssuedProposal] = {}
        self._reservation_seq = 0
        self._update_sequence = 0
        self._last_case_id: str | None = None
        self._handling = 0
        self._handling_tasks: list = []
        self._flush_lock = asyncio.Lock()

    @classmethod
    def from_profile(cls, profile: HospitalProfile, **kwargs) -> "HospitalAgent":
        return cls(
            profile.hospital_id, profile.location,
            total_beds=profile.total_beds,
            accepted_priorities=profile.accepted_priorities,
            urgent_reserve=profile.urgent_reserve,
            name=profile.name, **kwargs)

    @staticmethod
    def _check_count(value, label: str) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{label} must be a non-negative integer")

    # ==================================================
    # Capacity model
    # ==================================================

    @property
    def in_service(self) -> bool:
        return self.status not in (AgentStatus.UNAVAILABLE, AgentStatus.FAILED)

    @property
    def occupied_beds(self) -> int:
        return len(self.admitted)

    @property
    def held_beds(self) -> int:
        return sum(1 for r in self.reservations.values() if r.state == ReservationState.HELD)

    @property
    def available_beds(self) -> int:
        if not self.in_service:
            return 0
        return max(0, self.total_beds - self.occupied_beds - self.held_beds)

    def is_suitable(self, priority: PatientPriority, available: int | None = None) -> bool:
        """Triage match for a patient priority, given the beds that are free."""
        if not self.in_service or priority not in self.accepted_priorities:
            return False
        available = self.available_beds if available is None else available
        if priority in URGENT_PRIORITIES:
            return True
        return available > self.urgent_reserve

    def _record(self, event: str, detail: str = "", sim_time: float | None = None) -> None:
        self.history.append(HospitalEvent(event, detail, sim_time))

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

        if message.task != self.TASK:
            return self._refuse(
                message, f"Unsupported task for a hospital: {message.task.value}",
                payload=partial_acknowledgment(message))

        if message.message_type == MessageType.REQUEST_FOR_PROPOSALS:
            return self._handle_proposal_request(message)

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

    # ----------------------------------------------
    # Proposal requests
    # ----------------------------------------------

    def _handle_proposal_request(self, message: AgentMessage) -> AgentMessage:
        if message.patient_id is None:
            return self._refuse(message, "Proposal requests require a patient ID")
        try:
            priority = PatientPriority(message.payload.get("patient_priority"))
        except ValueError:
            return self._refuse(message, "Proposal requests require a valid patient_priority")

        available = self.available_beds
        suitable = self.is_suitable(priority, available)
        surge = False
        if message.payload.get("counter_offer") == "open_surge_bed" and not (available and suitable):
            # Second negotiation round: the Commander asked for a concession.
            if not self.in_service or self.surge_beds < 1:
                return self._refuse(message, "No surge bed can be staffed")
            if priority not in URGENT_PRIORITIES or priority not in self.accepted_priorities:
                return self._refuse(message, "Surge beds are kept for critical and high priority patients")
            available, suitable, surge = 1, True, True
        proposal = HospitalProposal(
            case_id=message.case_id,
            patient_id=message.patient_id,
            conversation_id=message.conversation_id,
            agent_id=self.agent_id,
            available_beds=available,
            suitable=suitable,
            location=self.location,
        )
        self._issued[str(proposal.proposal_id)] = IssuedProposal(
            proposal_id=str(proposal.proposal_id),
            case_id=proposal.case_id,
            patient_id=proposal.patient_id,
            conversation_id=proposal.conversation_id,
            priority=priority,
            surge=surge,
        )
        self._last_case_id = message.case_id
        return self.create_reply(
            message, MessageType.PROPOSE, capacity=available,
            payload={"proposal": proposal.model_dump(mode="json"),
                     **({"concession": "surge_bed"} if surge else {})})

    # ----------------------------------------------
    # Commitment requests (reserve a bed)
    # ----------------------------------------------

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
            if not self.ledger.matches(request):
                return self._refuse(
                    message, "Conflicting request for an active commitment ID", payload=ack)
            reservation = self.reservations[cid]
            if reservation.state != ReservationState.HELD:
                return self._refuse(
                    message, f"Reservation {reservation.reservation_id} was "
                             f"{reservation.state.value}", payload=ack)
            # Idempotent repeat: same bed, nothing new is reserved.
            return self.create_reply(
                message, MessageType.ACCEPT,
                payload={**ack, "reservation_id": reservation.reservation_id})

        issued = self._issued.get(request.proposal_id)
        opens_bed = bool(issued and issued.surge and self.in_service and self.surge_beds
                         and self.available_beds < 1)
        if opens_bed:
            self.total_beds += 1
        refusal = self._commit_blocker(message, request)
        if refusal is not None:
            if opens_bed:
                self.total_beds -= 1
            return self._refuse(message, refusal, payload=ack)
        if opens_bed:
            self.surge_beds -= 1
            self._record("surge_bed_opened", f"Opened for {issued.patient_id}")

        self._reservation_seq += 1
        reservation = Reservation(
            reservation_id=f"{self.agent_id}-BED-{self._reservation_seq:03d}",
            commitment_id=cid,
            plan_id=request.plan_id,
            proposal_id=request.proposal_id,
            case_id=message.case_id,
            patient_id=issued.patient_id,
            conversation_id=message.conversation_id,
            priority=issued.priority,
            sequence=self._reservation_seq,
        )
        self.ledger.activate(LedgerEntry(
            commitment_id=cid, plan_id=request.plan_id, proposal_id=request.proposal_id,
            case_id=message.case_id, patient_id=issued.patient_id,
            conversation_id=message.conversation_id))
        self.reservations[cid] = reservation
        self._last_case_id = message.case_id
        self._record("bed_reserved",
                     f"{reservation.reservation_id} for {reservation.patient_id} "
                     f"({reservation.priority.value}); {self.available_beds} bed(s) left")
        return self.create_reply(
            message, MessageType.ACCEPT,
            payload={**ack, "reservation_id": reservation.reservation_id})

    def _commit_blocker(self, message: AgentMessage, request) -> str | None:
        """Re-verify everything before taking a bed. None means: go ahead."""
        issued = self._issued.get(request.proposal_id)
        if issued is None:
            return "Unknown proposal: it was not offered by this hospital"
        if (issued.case_id != message.case_id
                or issued.patient_id != message.patient_id
                or issued.conversation_id != message.conversation_id):
            return "Commitment does not match the proposal's case, patient and conversation"

        plan = request.plan
        if plan is not None:
            offered = plan.get("hospital")
            if isinstance(offered, dict) and (
                    offered.get("agent_id") != self.agent_id
                    or str(offered.get("proposal_id")) != request.proposal_id):
                return "Plan does not select this hospital's proposal"

        if not self.in_service:
            return f"Hospital is {self.status.value}"

        patient_id = issued.patient_id
        if patient_id in self.admitted:
            return f"Patient {patient_id} is already admitted here"
        for existing in self.reservations.values():
            if (existing.state == ReservationState.HELD
                    and existing.case_id == message.case_id
                    and existing.patient_id == patient_id):
                return (f"Patient {patient_id} already holds reservation "
                        f"{existing.reservation_id}")

        available = self.available_beds
        if available < 1:
            return "No bed available"
        if not self.is_suitable(issued.priority, available):
            return f"Hospital is not suitable for a {issued.priority.value} patient now"
        return None

    # ----------------------------------------------
    # Release requests
    # ----------------------------------------------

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
            reservation = self.reservations[cid]
            if reservation.state == ReservationState.HELD:
                reservation.state = ReservationState.RELEASED
                self._record("bed_released",
                             f"{reservation.reservation_id} for {reservation.patient_id}")
            elif reservation.state == ReservationState.REVOKED:
                # Capacity was already taken away; nothing is held any more.
                reservation.state = ReservationState.RELEASED
                self._record("revoked_reservation_released", reservation.reservation_id)
            self.ledger.close(cid, "released")
        else:
            # Unknown, already released, or already completed (patient admitted):
            # harmless, and tombstoned so a delayed commit can never activate.
            self.ledger.close(cid, "released")

        return self.create_reply(message, MessageType.ACCEPT, payload=ack)

    # ==================================================
    # Local operations (outside the Commander's messages)
    # ==================================================

    def set_total_beds(self, total_beds: int, *, reason: str = "capacity_changed",
                       sim_time: float | None = None) -> list[AgentMessage]:
        """Change the number of beds this hospital can staff.

        If the held reservations plus admitted patients no longer fit, the
        least urgent (then newest) reservations are revoked and a
        ``reservation_revoked`` update is queued for each. Returns those updates.
        """
        self._check_count(total_beds, "total_beds")
        old = self.total_beds
        self.total_beds = total_beds
        self._record("capacity_changed", f"{old} -> {total_beds} beds ({reason})", sim_time)
        return self._enforce_capacity(reason, sim_time)

    def mark_full(self, *, reason: str = "hospital_full",
                  sim_time: float | None = None) -> list[AgentMessage]:
        """The hospital cannot take anyone else: every held reservation is revoked."""
        return self.set_total_beds(self.occupied_beds, reason=reason, sim_time=sim_time)

    def _enforce_capacity(self, reason: str, sim_time: float | None) -> list[AgentMessage]:
        revoked = []
        while self.occupied_beds + self.held_beds > self.total_beds:
            held = [r for r in self.reservations.values() if r.state == ReservationState.HELD]
            victim = min(held, key=lambda r: (PRIORITY_RANK[r.priority], -r.sequence))
            victim.state = ReservationState.REVOKED
            victim.revoked_reason = reason
            self._record("reservation_revoked",
                         f"{victim.reservation_id} for {victim.patient_id} ({reason})", sim_time)
            revoked.append(self._queue_revocation(victim))
        return revoked

    def admit_patient(self, patient_id: str, *, case_id: str | None = None,
                      sim_time: float | None = None) -> AdmittedPatient:
        """Patient handover: the held bed becomes an occupied bed."""
        matches = [r for r in self.reservations.values()
                   if r.patient_id == patient_id and r.state == ReservationState.HELD
                   and (case_id is None or r.case_id == case_id)]
        if not matches:
            raise HospitalError(f"No held reservation for patient {patient_id}")
        reservation = matches[0]
        reservation.state = ReservationState.ADMITTED
        self.ledger.close(reservation.commitment_id, "completed")
        admitted = AdmittedPatient(
            patient_id=patient_id, case_id=reservation.case_id,
            reservation_id=reservation.reservation_id, priority=reservation.priority,
            sim_time=sim_time)
        self.admitted[patient_id] = admitted
        self._record("patient_handover",
                     f"{patient_id} admitted to {reservation.reservation_id}", sim_time)
        return admitted

    def discharge_patient(self, patient_id: str, *, sim_time: float | None = None) -> None:
        """Free the bed of an admitted patient."""
        if patient_id not in self.admitted:
            raise HospitalError(f"Patient {patient_id} is not admitted here")
        del self.admitted[patient_id]
        self._record("patient_discharged", patient_id, sim_time)

    def report_status(self, status: AgentStatus | str, *,
                      case_id: str | None = None) -> AgentMessage:
        """Change the hospital's own status (e.g. UNAVAILABLE) and queue the update.

        While UNAVAILABLE / FAILED the hospital offers zero beds and refuses
        new commitments. Existing reservations are not revoked automatically;
        use ``mark_full()`` for that.
        """
        status = AgentStatus(status)
        case_id = case_id or self._last_case_id
        if case_id is None:
            raise HospitalError("A case ID is required to report status to the Commander")
        self.status = status
        self._record("agent_status", status.value)
        self._update_sequence += 1
        return self._queue(AgentMessage(
            conversation_id=f"{self.agent_id}-STATUS-{self._update_sequence:04d}",
            case_id=case_id,
            agent=self.agent_type, agent_id=self.agent_id,
            recipient=AgentType.COMMANDER, recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE, task=self.TASK,
            status=status,
            payload={"action": "agent_status", "status": status.value},
        ))

    # ==================================================
    # Publishing to the Commander
    # ==================================================

    def _queue_revocation(self, reservation: Reservation) -> AgentMessage:
        # The Commander only accepts a revocation that names the original
        # case, patient and conversation of the reservation.
        return self._queue(AgentMessage(
            conversation_id=reservation.conversation_id,
            case_id=reservation.case_id,
            patient_id=reservation.patient_id,
            agent=self.agent_type, agent_id=self.agent_id,
            recipient=AgentType.COMMANDER, recipient_id=self.commander_id,
            message_type=MessageType.STATUS_UPDATE, task=self.TASK,
            payload={"action": "reservation_revoked",
                     "reservation_id": reservation.reservation_id},
        ))

    def _queue(self, message: AgentMessage) -> AgentMessage:
        self.outbox.append(message)
        return message

    def _refuse_unsafe_flush(self) -> None:
        if handling_in_current_task(self):
            raise FlushRefusedError("Hospital updates cannot be flushed inside handle_message")
        if self.flush_guard is not None:
            self.flush_guard.check(f"{self.agent_id} update flush")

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
            raise RuntimeError("No update sink configured for this hospital")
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
    # Inspection
    # ==================================================

    def snapshot(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "agent_type": self.agent_type.value,
            "name": self.name,
            "status": self.status.value,
            "location": self.location,
            "total_beds": self.total_beds,
            "occupied_beds": self.occupied_beds,
            "held_beds": self.held_beds,
            "available_beds": self.available_beds,
            "urgent_reserve": self.urgent_reserve,
            "accepted_priorities": sorted(p.value for p in self.accepted_priorities),
            "reservations": [r.to_dict() for r in self.reservations.values()],
            "admitted": [a.to_dict() for a in self.admitted.values()],
            "commitments": self.ledger.snapshot(),
            "history": [e.to_dict() for e in self.history],
            "pending_updates": len(self.outbox),
            "rejected_updates": [{"message_id": str(m.message_id), "reason": r}
                                 for m, r in self.rejected_updates],
        }
