from uuid import UUID

from common.enums import AgentType, HazardStatus, TaskStatus, TaskType
from common.models import Incident, Patient, Proposal, ResponsePlan, Commitment


class OperationalState:
    """In-memory operational state; returned models are isolated copies."""

    def __init__(self) -> None:
        self._incidents: dict[str, Incident] = {}
        self._proposals: dict[UUID, Proposal] = {}
        self._plans: dict[UUID, ResponsePlan] = {}
        self._commitments: dict[UUID, Commitment] = {}
        self._finished: set[UUID] = set()
        self._superseded: set[UUID] = set()
        self._anchors: dict[UUID, tuple[str, str]] = {}

    def add_incident(self, incident: Incident) -> None:
        if incident.case_id in self._incidents:
            raise ValueError(f"Duplicate incident: {incident.case_id}")
        patient_ids = [p.patient_id for p in incident.patients]
        if len(patient_ids) != len(set(patient_ids)):
            raise ValueError("Duplicate patient IDs in incident")
        self._incidents[incident.case_id] = incident.model_copy(deep=True)

    def get_incident(self, case_id: str) -> Incident:
        if case_id not in self._incidents:
            raise KeyError(f"Unknown incident: {case_id}")
        return self._incidents[case_id].model_copy(deep=True)

    def list_incidents(self) -> list[Incident]:
        return [i.model_copy(deep=True) for i in self._incidents.values()]

    def update_hazard(self, case_id: str, hazard_status: HazardStatus,
                      safe_zones: list[str]) -> Incident:
        incident = self.get_incident(case_id)
        incident.hazard_status = HazardStatus(hazard_status)
        incident.safe_zones = (list(safe_zones)
                               if incident.hazard_status == HazardStatus.SAFE else [])
        self._incidents[case_id] = incident
        return incident.model_copy(deep=True)

    def is_safe_access(self, case_id: str, location: str) -> bool:
        incident = self.get_incident(case_id)
        return (incident.hazard_status == HazardStatus.SAFE
                and location in incident.safe_zones)

    def add_patient(self, case_id: str, patient: Patient) -> None:
        incident = self.get_incident(case_id)
        if any(p.patient_id == patient.patient_id for p in incident.patients):
            raise ValueError(f"Duplicate patient: {patient.patient_id}")
        incident.patients.append(patient.model_copy(deep=True))
        self._incidents[case_id] = incident

    def get_patient(self, case_id: str, patient_id: str) -> Patient:
        for patient in self.get_incident(case_id).patients:
            if patient.patient_id == patient_id:
                return patient.model_copy(deep=True)
        raise KeyError(f"Unknown patient: {patient_id}")

    def update_patient(self, case_id: str, patient_id: str, *,
                       extracted: bool | None = None,
                       ready_for_transport: bool | None = None,
                       delivered: bool | None = None) -> Patient:
        incident = self.get_incident(case_id)
        for patient in incident.patients:
            if patient.patient_id != patient_id:
                continue
            if extracted is not None:
                patient.extracted = extracted
            if ready_for_transport is not None:
                patient.ready_for_transport = ready_for_transport
            if delivered is not None:
                patient.delivered = delivered
            if patient.ready_for_transport and not patient.extracted:
                raise ValueError("Patient must be extracted before being ready for transport")
            if patient.delivered and not patient.ready_for_transport:
                raise ValueError("Patient must be ready for transport before delivery")
            self._incidents[case_id] = incident
            return patient.model_copy(deep=True)
        raise KeyError(f"Unknown patient: {patient_id}")

    def add_proposal(self, proposal: Proposal) -> None:
        self.get_patient(proposal.case_id, proposal.patient_id)
        if proposal.proposal_id in self._proposals:
            raise ValueError("Duplicate proposal ID")
        self._proposals[proposal.proposal_id] = proposal.model_copy(deep=True)

    def get_proposal(self, proposal_id: UUID) -> Proposal:
        if proposal_id not in self._proposals:
            raise KeyError(f"Unknown proposal: {proposal_id}")
        return self._proposals[proposal_id].model_copy(deep=True)

    def list_proposals(self, case_id: str | None = None,
                       patient_id: str | None = None,
                       conversation_id: str | None = None) -> list[Proposal]:
        return [p.model_copy(deep=True) for p in self._proposals.values()
                if (case_id is None or p.case_id == case_id)
                and (patient_id is None or p.patient_id == patient_id)
                and (conversation_id is None or p.conversation_id == conversation_id)]

    @staticmethod
    def selected_roles(plan: ResponsePlan) -> dict[UUID, tuple[str, AgentType, TaskType]]:
        return {
            plan.rescue.proposal_id: (plan.rescue.agent_id, AgentType.RESCUE,
                                      TaskType.PATIENT_EXTRACTION),
            plan.vehicle.proposal_id: (plan.vehicle.agent_id, AgentType.EMERGENCY_VEHICLE,
                                       TaskType.PATIENT_TRANSPORT),
            plan.route.proposal_id: (plan.route.agent_id, AgentType.ROAD_TRAFFIC,
                                     TaskType.ROUTE_PLANNING),
            plan.hospital.proposal_id: (plan.hospital.agent_id, AgentType.HOSPITAL,
                                        TaskType.HOSPITAL_RESERVATION),
        }

    def add_plan(self, plan: ResponsePlan) -> None:
        self.get_patient(plan.case_id, plan.patient_id)
        if plan.plan_id in self._plans:
            raise ValueError("Duplicate response plan ID")
        if plan.status != TaskStatus.PENDING:
            raise ValueError("New response plans must be pending")
        if len(self.selected_roles(plan)) != 4:
            raise ValueError("Duplicate selected proposal")
        for proposal in (plan.rescue, plan.vehicle, plan.route, plan.hospital):
            if self.get_proposal(proposal.proposal_id) != proposal:
                raise ValueError("Selected proposal differs from stored proposal")
            if (proposal.case_id != plan.case_id or proposal.patient_id != plan.patient_id
                    or proposal.conversation_id != plan.conversation_id):
                raise ValueError("Proposal does not belong to plan")
        self._plans[plan.plan_id] = plan.model_copy(deep=True)

    def get_plan(self, plan_id: UUID) -> ResponsePlan:
        if plan_id not in self._plans:
            raise KeyError(f"Unknown response plan: {plan_id}")
        return self._plans[plan_id].model_copy(deep=True)

    def list_plans(self, case_id: str | None = None,
                   patient_id: str | None = None) -> list[ResponsePlan]:
        return [p.model_copy(deep=True) for p in self._plans.values()
                if (case_id is None or p.case_id == case_id)
                and (patient_id is None or p.patient_id == patient_id)]

    def has_full_commitment_bundle(self, plan_id: UUID) -> bool:
        plan = self.get_plan(plan_id)
        expected = self.selected_roles(plan)
        commitments = self.list_commitments(plan_id)
        return (len(expected) == 4 and len(commitments) == 4
                and {c.proposal_id for c in commitments} == set(expected)
                and all(c.status == "accepted"
                        and expected[c.proposal_id] == (c.agent_id, c.agent, c.task)
                        and (c.agent != AgentType.HOSPITAL or bool(c.reservation_id))
                        for c in commitments))

    def update_plan_status(self, plan_id: UUID, status: TaskStatus) -> ResponsePlan:
        plan = self.get_plan(plan_id)
        status = TaskStatus(status)
        allowed = {TaskStatus.PENDING: {TaskStatus.CONFIRMED, TaskStatus.FAILED},
                   TaskStatus.CONFIRMED: {TaskStatus.FAILED, TaskStatus.COMPLETED}}
        if status not in allowed.get(plan.status, set()):
            raise ValueError(f"Invalid plan transition: {plan.status} -> {status}")
        if status == TaskStatus.CONFIRMED:
            if not self.has_full_commitment_bundle(plan_id):
                raise ValueError("All four commitments must be accepted")
            patient = self.get_patient(plan.case_id, plan.patient_id)
            if patient.delivered or not self.is_safe_access(plan.case_id, patient.location):
                raise ValueError("Patient or scene is no longer eligible")
            if any(p.plan_id != plan_id and p.status == TaskStatus.CONFIRMED
                   for p in self.list_plans(plan.case_id, plan.patient_id)):
                raise ValueError("Patient already has a confirmed plan")
        if status == TaskStatus.COMPLETED:
            if not self.get_patient(plan.case_id, plan.patient_id).delivered:
                raise ValueError("Plan completion requires patient delivery")
            if not self.has_full_commitment_bundle(plan_id):
                raise ValueError("Plan completion requires the accepted commitment bundle")
        plan.status = status
        self._plans[plan_id] = plan
        return plan.model_copy(deep=True)

    def add_commitment(self, commitment: Commitment) -> None:
        plan = self.get_plan(commitment.plan_id)
        if plan.status != TaskStatus.PENDING or commitment.status != "pending":
            raise ValueError("New commitments must be pending on a pending plan")
        if self.selected_roles(plan).get(commitment.proposal_id) != (
                commitment.agent_id, commitment.agent, commitment.task):
            raise ValueError("Commitment does not match plan")
        if commitment.commitment_id in self._commitments:
            raise ValueError("Duplicate commitment ID")
        if any(c.plan_id == commitment.plan_id and c.proposal_id == commitment.proposal_id
               for c in self._commitments.values()):
            raise ValueError("Proposal already has a commitment for this plan")
        self._commitments[commitment.commitment_id] = commitment.model_copy(deep=True)

    def get_commitment(self, commitment_id: UUID) -> Commitment:
        if commitment_id not in self._commitments:
            raise KeyError(f"Unknown commitment: {commitment_id}")
        return self._commitments[commitment_id].model_copy(deep=True)

    def list_commitments(self, plan_id: UUID | None = None) -> list[Commitment]:
        """All commitments, or the ones a plan relies on now.

        A commitment replaced by ``amend_plan`` stays in the full list, so an
        agent that has not been released yet is still treated as taken.
        """
        return [c.model_copy(deep=True) for c in self._commitments.values()
                if plan_id is None or (c.plan_id == plan_id
                                       and c.commitment_id not in self._superseded)]

    def set_route_anchor(self, proposal_id: UUID, vehicle_location: str, pickup_location: str) -> None:
        """Record where a mission already under way stood when its route was offered."""
        self._anchors[proposal_id] = (vehicle_location, pickup_location)

    def route_anchor(self, plan: ResponsePlan) -> tuple[str, str]:
        """(start of the pickup leg, place where the patient boards)."""
        return self._anchors.get(plan.route.proposal_id) or (
            plan.vehicle.location, self.get_patient(plan.case_id, plan.patient_id).location)

    def amend_plan(self, plan: ResponsePlan, accepted: list[Commitment]) -> list[Commitment]:
        """Swap the broken parts of a confirmed plan for already accepted ones.

        Returns the commitments that were replaced; the caller releases them.
        """
        old = self.get_plan(plan.plan_id)
        if old.status != TaskStatus.CONFIRMED:
            raise ValueError("Only a confirmed plan can be amended")
        if (plan.case_id, plan.patient_id, plan.conversation_id) != (
                old.case_id, old.patient_id, old.conversation_id):
            raise ValueError("An amendment must keep the case, patient and conversation")
        roles = self.selected_roles(plan)
        if len(roles) != 4 or any(self.get_proposal(p.proposal_id) != p for p in (
                plan.rescue, plan.vehicle, plan.route, plan.hospital)):
            raise ValueError("Amended proposals must match the stored offers")
        replaced = [c for c in self.list_commitments(plan.plan_id) if c.proposal_id not in roles]
        kept = {c.proposal_id for c in self.list_commitments(plan.plan_id)
                if c.proposal_id in roles and c.status == "accepted"}
        fresh = {c.proposal_id: c for c in accepted}
        if kept | set(fresh) != set(roles) or kept & set(fresh):
            raise ValueError("An amendment needs exactly one accepted commitment per role")
        for c in accepted:
            if (c.status != "accepted" or c.plan_id != plan.plan_id
                    or roles[c.proposal_id] != (c.agent_id, c.agent, c.task)
                    or (c.agent == AgentType.HOSPITAL and not c.reservation_id)):
                raise ValueError("Amended commitment does not match the plan")
        self._superseded.update(c.commitment_id for c in replaced)
        for c in accepted:
            self._commitments[c.commitment_id] = c.model_copy(deep=True)
        self._plans[plan.plan_id] = plan.model_copy(deep=True, update={"status": TaskStatus.CONFIRMED})
        return replaced

    def keep_unresolved(self, commitment: Commitment) -> None:
        """Remember an unanswered request, so its agent is not booked again by mistake."""
        self._commitments[commitment.commitment_id] = commitment.model_copy(
            deep=True, update={"status": "failed"})
        self._superseded.add(commitment.commitment_id)

    def update_commitment(self, commitment_id: UUID, status: str, *,
                          reservation_id: str | None = None) -> Commitment:
        commitment = self.get_commitment(commitment_id)
        allowed = {"pending": {"accepted", "refused", "failed", "released"},
                   "accepted": {"failed", "released"}, "failed": {"failed", "released"},
                   "refused": set(), "released": set()}
        if status not in allowed[commitment.status]:
            raise ValueError(f"Invalid commitment transition: {commitment.status} -> {status}")
        if reservation_id is not None:
            if not isinstance(reservation_id, str) or not reservation_id.strip():
                raise ValueError("Invalid reservation ID")
            reservation_id = reservation_id.strip()
            if commitment.reservation_id is not None and commitment.reservation_id != reservation_id:
                raise ValueError("Reservation ID cannot be changed")
            commitment.reservation_id = reservation_id
        if status == "accepted" and commitment.agent == AgentType.HOSPITAL and not commitment.reservation_id:
            raise ValueError("Hospital acceptance requires a reservation ID")
        commitment.status = status
        self._commitments[commitment_id] = commitment
        return commitment.model_copy(deep=True)

    def finish_commitment(self, commitment_id: UUID) -> None:
        """Mark the committed work as done; the resource may be committed again.

        The commitment stays "accepted" so the plan's history remains complete.
        """
        self.get_commitment(commitment_id)
        self._finished.add(commitment_id)

    def is_commitment_finished(self, commitment_id: UUID) -> bool:
        return commitment_id in self._finished

    def relocate_extracted_patient(self, case_id: str, patient_id: str, location: str) -> Patient:
        """Trusted simulation handoff: caller must hold the decision lock and custody."""
        if not self.is_safe_access(case_id, location):
            raise ValueError("Patient relocation requires a cleared location")
        incident = self.get_incident(case_id)
        for patient in incident.patients:
            if patient.patient_id == patient_id:
                if not patient.extracted or not patient.ready_for_transport or patient.delivered:
                    raise ValueError("Only an extracted, undelivered patient may be relocated")
                patient.location = location
                self._incidents[case_id] = incident
                return patient.model_copy(deep=True)
        raise KeyError(f"Unknown patient: {patient_id}")

    def snapshot(self) -> dict:
        return {
            "incidents": [i.model_dump(mode="json") for i in self._incidents.values()],
            "proposals": [p.model_dump(mode="json") for p in self._proposals.values()],
            "plans": [{**p.model_dump(mode="json"), "estimated_total_eta": p.estimated_total_eta}
                      for p in self._plans.values()],
            "commitments": [c.model_dump(mode="json") for c in self._commitments.values()],
        }
