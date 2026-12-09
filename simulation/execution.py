"""Trusted in-process simulation adapter for confirmed response plans.

No new network update actions. The actual agent methods own their local
state; the adapter verifies identities and reconciles the shared state.
"""
import asyncio
from dataclasses import dataclass
from math import isfinite
from typing import Literal
from uuid import UUID

from agents.emergency_vehicle import EmergencyVehicleAgent, TransportPhase
from agents.hospital import HospitalAgent, ReservationState
from agents.rescue import RescueAgent
from commander.core import Commander
from commander.trace import EventType
from common.enums import AgentType, TaskStatus
from common.models import ResponsePlan


@dataclass(frozen=True)
class HandoverResult:
    status: Literal["completed", "cleanup_required"]
    plan: ResponsePlan
    unresolved_commitments: tuple[UUID, ...] = ()


class ExecutionCoordinator:
    """Explicit simulation lifecycle; never call from inside an agent exchange."""

    def __init__(self, commander: Commander):
        self.commander = commander
        self.state = commander.state
        self.decision = commander.decision

    @staticmethod
    def _time(value):
        if value is not None and (isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value) or value < 0):
            raise ValueError("Simulation time must be finite and non-negative")

    def _record(self, kind, plan, description, *, sim_time=None, agent_id=None, **details):
        self.commander.trace.record(
            kind, description, case_id=plan.case_id,
            patient_id=plan.patient_id, conversation_id=plan.conversation_id,
            agent_id=agent_id, simulation_time=sim_time,
            details={"plan_id": str(plan.plan_id), **details},
        )

    def _confirmed(self, plan_id):
        plan = self.state.get_plan(plan_id)
        if plan.status != TaskStatus.CONFIRMED:
            raise ValueError("Execution requires a confirmed plan")
        if not self.state.has_full_commitment_bundle(plan_id):
            raise ValueError("Execution requires all four accepted commitments")
        if self.state.get_patient(plan.case_id, plan.patient_id).delivered:
            raise ValueError("Patient already delivered")
        return plan

    def _commitment(self, plan, role):
        matches = [c for c in self.state.list_commitments(plan.plan_id)
                   if c.agent == role and c.status == "accepted"]
        if len(matches) != 1:
            raise ValueError(f"Missing unique accepted {role.value} commitment")
        return matches[0]

    @staticmethod
    def _matches(record, plan, commitment):
        return (record.commitment_id == str(commitment.commitment_id)
                and record.plan_id == str(plan.plan_id)
                and record.proposal_id == str(commitment.proposal_id)
                and record.case_id == plan.case_id
                and record.patient_id == plan.patient_id
                and record.conversation_id == plan.conversation_id)

    def _vehicle(self, plan):
        commitment = self._commitment(plan, AgentType.EMERGENCY_VEHICLE)
        agent = self.commander.registry.get(commitment.agent_id)
        if not isinstance(agent, EmergencyVehicleAgent):
            raise ValueError("An actual ambulance implementation is required")
        return agent, commitment

    def _active_mission(self, plan, ambulance, commitment):
        mission = ambulance.mission
        if (mission is None or not self._matches(mission, plan, commitment)
                or mission.hospital_id != plan.hospital.agent_id
                or mission.hospital_location != plan.hospital.location
                or not ambulance.ledger.is_active(str(commitment.commitment_id))):
            raise ValueError("Ambulance mission does not match the accepted plan")
        return mission

    def _rescue(self, plan):
        commitment = self._commitment(plan, AgentType.RESCUE)
        agent = self.commander.registry.get(commitment.agent_id)
        if not isinstance(agent, RescueAgent):
            raise ValueError("An actual rescue team implementation is required")
        return agent, str(commitment.commitment_id)

    async def begin_rescue(self, plan_id: UUID, *, sim_time=None) -> str:
        """Authorize the plan's real rescue team to start extraction.

        The rescue agent reports progress itself (``rescue_progress`` updates),
        so patient extraction state has a single source. Flush the rescue
        agent's outbox outside this call.
        """
        self._time(sim_time)
        async with self.decision._lock:
            plan = self._confirmed(plan_id)
            patient = self.state.get_patient(plan.case_id, plan.patient_id)
            if patient.extracted:
                raise ValueError("Patient has already been extracted")
            safe = self.commander.is_safe_access(plan.case_id, patient.location)
            if not safe:
                raise ValueError("Rescue cannot proceed without safety clearance")
            problems = self.decision.bundle.violations(plan, allow_owned_busy=True)
            if problems:
                raise ValueError("Plan not eligible: " + "; ".join(problems))
            agent, commitment_id = self._rescue(plan)
            agent.begin_extraction(commitment_id, scene_is_safe=safe, execution_authorized=True)
            return commitment_id

    async def complete_rescue(self, plan_id: UUID, *, sim_time=None) -> str:
        """Tell the plan's rescue team that extraction finished.

        The Commander marks the patient extracted and ready for transport when
        it processes the rescue agent's ``completed`` update; flush the agent
        outside this call.
        """
        self._time(sim_time)
        async with self.decision._lock:
            plan = self._confirmed(plan_id)
            agent, commitment_id = self._rescue(plan)
            agent.complete_extraction(commitment_id)
            return commitment_id

    async def advance_vehicle(self, plan_id: UUID, action: str, *, sim_time=None):
        """Advance one local ambulance step. Flush agent outboxes outside this call."""
        self._time(sim_time)
        if action not in {"depart", "arrive_at_pickup", "load_patient", "arrive_at_hospital"}:
            raise ValueError("Unknown vehicle execution action")
        async with self.decision._lock:
            plan = self._confirmed(plan_id)
            ambulance, commitment = self._vehicle(plan)
            mission = self._active_mission(plan, ambulance, commitment)
            patient = self.state.get_patient(plan.case_id, plan.patient_id)
            if action == "depart":
                problems = self.decision.bundle.violations(plan, allow_owned_busy=True)
                if problems:
                    raise ValueError("Plan not eligible: " + "; ".join(problems))
                ambulance.depart(sim_time=sim_time)
            elif action == "arrive_at_pickup":
                ambulance.arrive_at_pickup(sim_time=sim_time)
            elif action == "load_patient":
                ambulance.load_patient(patient_ready_for_transport=patient.ready_for_transport,
                                       sim_time=sim_time)
            else:
                ambulance.arrive_at_hospital(sim_time=sim_time)
            self._record(EventType.VEHICLE_PROGRESS, plan, action, sim_time=sim_time,
                         agent_id=ambulance.agent_id, phase=ambulance.phase.value,
                         location=ambulance.location, route_revision=mission.route_revision,
                         patient_on_board=mission.patient_on_board)
            return ambulance.phase

    async def complete_handover(self, plan_id: UUID, *, sim_time=None,
                                timeout: float | None = None) -> HandoverResult:
        """Reconcile hospital admission and ambulance completion before cleanup.

        If an admission succeeds but the vehicle operation fails, the plan
        stays confirmed and custody is retained. A retry uses the same admission.
        If cleanup fails after delivery, retry only cleanup, never handover.
        """
        self._time(sim_time)
        async with self.decision._lock:
            plan = self.state.get_plan(plan_id)
            if plan.status == TaskStatus.COMPLETED:
                return await self._cleanup(plan, timeout=timeout)
            plan = self._confirmed(plan_id)
            patient = self.state.get_patient(plan.case_id, plan.patient_id)
            if not patient.extracted or not patient.ready_for_transport:
                raise ValueError("Patient must be extracted and ready for transport")
            ambulance, vehicle_c = self._vehicle(plan)
            hospital_c = self._commitment(plan, AgentType.HOSPITAL)
            hospital = self.commander.registry.get(hospital_c.agent_id)
            if not isinstance(hospital, HospitalAgent):
                raise ValueError("An actual hospital implementation is required")
            hc_id = str(hospital_c.commitment_id)
            vc_id = str(vehicle_c.commitment_id)
            reservation = hospital.reservations.get(hc_id)
            if (reservation is None or not self._matches(reservation, plan, hospital_c)
                    or reservation.reservation_id != hospital_c.reservation_id):
                raise ValueError("Hospital reservation does not match the accepted plan")
            if reservation.state not in {ReservationState.HELD, ReservationState.ADMITTED}:
                raise ValueError("Hospital reservation is no longer valid")

            finished = any(self._matches(m, plan, vehicle_c)
                           and m.hospital_id == hospital.agent_id
                           and m.hospital_location == hospital.location
                           and m.outcome == "completed" and not m.patient_on_board
                           for m in ambulance.mission_history)
            finished = finished and ambulance.ledger.closed_reason(vc_id) == "completed"
            if not finished:
                mission = self._active_mission(plan, ambulance, vehicle_c)
                if (ambulance.phase != TransportPhase.AT_HOSPITAL
                        or not mission.patient_on_board or mission.route_blocked
                        or ambulance.location != hospital.location):
                    raise ValueError("Ambulance must arrive at the reserved hospital with patient on board")
            if reservation.state == ReservationState.HELD:
                if finished or not hospital.ledger.is_active(hc_id):
                    raise ValueError("Cannot admit without an active held reservation and custody")
                if plan.patient_id in hospital.admitted:
                    raise ValueError("Patient ID already has an admission")
                candidates = [r for r in hospital.reservations.values()
                              if r.case_id == plan.case_id and r.patient_id == plan.patient_id
                              and r.state == ReservationState.HELD]
                if len(candidates) != 1 or candidates[0] is not reservation:
                    raise ValueError("Ambiguous held hospital reservation")
                hospital.admit_patient(plan.patient_id, case_id=plan.case_id, sim_time=sim_time)

            admission = hospital.admitted.get(plan.patient_id)
            if (reservation.state != ReservationState.ADMITTED or admission is None
                    or admission.case_id != plan.case_id
                    or admission.reservation_id != hospital_c.reservation_id
                    or hospital.ledger.closed_reason(hc_id) != "completed"):
                raise ValueError("Hospital admission is not confirmed")
            if not finished:
                ambulance.complete_handover(sim_time=sim_time)
            if (ambulance.ledger.closed_reason(vc_id) != "completed"
                    or not any(self._matches(m, plan, vehicle_c) and m.outcome == "completed"
                               and not m.patient_on_board for m in ambulance.mission_history)):
                raise ValueError("Ambulance handover is not confirmed")

            # No await between shared delivery and terminal-plan transition.
            # The monitor scans confirmed plans only, never completed ones.
            self.commander.update_patient(plan.case_id, plan.patient_id, delivered=True)
            plan = self.state.update_plan_status(plan_id, TaskStatus.COMPLETED)
            self._record(EventType.PATIENT_HANDOVER, plan, "Hospital and ambulance handover confirmed",
                         sim_time=sim_time, agent_id=hospital.agent_id,
                         reservation_id=hospital_c.reservation_id, vehicle_id=ambulance.agent_id)
            self._record(EventType.PLAN_COMPLETED, plan, "Patient delivered; commitment cleanup follows",
                         sim_time=sim_time)
            return await self._cleanup(plan, timeout=timeout)

    async def _cleanup(self, plan, *, timeout):
        """Normal release exchange, not rollback. Keep completed plan terminal."""
        if (plan.status != TaskStatus.COMPLETED
                or not self.state.get_patient(plan.case_id, plan.patient_id).delivered):
            raise ValueError("Cleanup requires a completed, delivered plan")
        for commitment in reversed(self.state.list_commitments(plan.plan_id)):
            if commitment.status in {"released", "refused"}:
                continue
            try:
                await self.decision.commitments.release(commitment.commitment_id, timeout=timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._record(EventType.FAILURE, plan, "Completed-plan cleanup failed",
                             commitment_id=str(commitment.commitment_id), reason=str(exc))
        unresolved = tuple(c.commitment_id for c in self.state.list_commitments(plan.plan_id)
                           if c.status not in {"released", "refused"})
        if unresolved:
            self._record(EventType.FAILURE, plan, "Completed-plan cleanup incomplete",
                         unresolved_commitments=[str(c) for c in unresolved])
        return HandoverResult("cleanup_required" if unresolved else "completed", plan, unresolved)
