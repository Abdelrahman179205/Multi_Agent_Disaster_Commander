from uuid import UUID

from common.enums import HazardStatus, TaskStatus
from common.models import (
    Incident,
    Patient,
    Proposal,
    ResponsePlan,
    Commitment,
)


class OperationalState:
    """
    Maintains the Commander's shared operational picture.
    """

    def __init__(self) -> None:

        self._incidents: dict[str, Incident] = {}
        self._proposals: dict[UUID, Proposal] = {}
        self._plans: dict[UUID, ResponsePlan] = {}
        self._commitments: dict[UUID, Commitment] = {}

    # Incident management

    def add_incident(self, incident: Incident) -> None:

        if incident.case_id in self._incidents:
            raise ValueError(
                f"Incident already exists: {incident.case_id}"
            )

        patient_ids = [
            patient.patient_id
            for patient in incident.patients
        ]

        if len(patient_ids) != len(set(patient_ids)):
            raise ValueError("Duplicate patient IDs in incident")

        self._incidents[incident.case_id] = (
            incident.model_copy(deep=True)
        )

    def get_incident(self, case_id: str) -> Incident:

        if case_id not in self._incidents:
            raise KeyError(f"Unknown incident: {case_id}")

        return self._incidents[case_id].model_copy(deep=True)

    def list_incidents(self) -> list[Incident]:

        return [
            incident.model_copy(deep=True)
            for incident in self._incidents.values()
        ]

    def update_hazard(
        self,
        case_id: str,
        hazard_status: HazardStatus,
        safe_zones: list[str],
    ) -> Incident:

        incident = self.get_incident(case_id)

        incident.hazard_status = HazardStatus(hazard_status)

        incident.safe_zones = (
            safe_zones.copy()
            if incident.hazard_status == HazardStatus.SAFE
            else []
        )

        self._incidents[case_id] = incident

        return incident.model_copy(deep=True)

    def is_safe_access(
        self,
        case_id: str,
        location: str,
    ) -> bool:

        incident = self.get_incident(case_id)

        return (
            incident.hazard_status == HazardStatus.SAFE
            and location in incident.safe_zones
        )

    # Patient management

    def add_patient(
        self,
        case_id: str,
        patient: Patient,
    ) -> None:

        incident = self.get_incident(case_id)

        if any(
            p.patient_id == patient.patient_id
            for p in incident.patients
        ):
            raise ValueError(
                f"Patient already exists: {patient.patient_id}"
            )

        incident.patients.append(
            patient.model_copy(deep=True)
        )

        self._incidents[case_id] = incident

    def get_patient(
        self,
        case_id: str,
        patient_id: str,
    ) -> Patient:

        incident = self.get_incident(case_id)

        for patient in incident.patients:

            if patient.patient_id == patient_id:
                return patient.model_copy(deep=True)

        raise KeyError(f"Unknown patient: {patient_id}")

    def update_patient(
        self,
        case_id: str,
        patient_id: str,
        *,
        extracted: bool | None = None,
        ready_for_transport: bool | None = None,
        delivered: bool | None = None,
    ) -> Patient:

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

            if (
                patient.ready_for_transport
                and not patient.extracted
            ):
                raise ValueError(
                    "Patient must be extracted before transport"
                )

            if (
                patient.delivered
                and not patient.ready_for_transport
            ):
                raise ValueError(
                    "Patient must be ready before delivery"
                )

            self._incidents[case_id] = incident

            return patient.model_copy(deep=True)

        raise KeyError(f"Unknown patient: {patient_id}")

    # Proposal management

    def add_proposal(self, proposal: Proposal) -> None:

        self.get_patient(
            proposal.case_id,
            proposal.patient_id,
        )

        if proposal.proposal_id in self._proposals:
            raise ValueError("Duplicate proposal ID")

        self._proposals[proposal.proposal_id] = (
            proposal.model_copy(deep=True)
        )

    def get_proposal(
        self,
        proposal_id: UUID,
    ) -> Proposal:

        if proposal_id not in self._proposals:
            raise KeyError("Unknown proposal ID")

        return self._proposals[proposal_id].model_copy(
            deep=True
        )

    def list_proposals(
        self,
        case_id: str | None = None,
        patient_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list[Proposal]:

        return [
            proposal.model_copy(deep=True)
            for proposal in self._proposals.values()
            if (
                case_id is None
                or proposal.case_id == case_id
            )
            and (
                patient_id is None
                or proposal.patient_id == patient_id
            )
            and (
                conversation_id is None
                or proposal.conversation_id == conversation_id
            )
        ]

    # Response plan management

    def add_plan(self, plan: ResponsePlan) -> None:

        self.get_patient(
            plan.case_id,
            plan.patient_id,
        )

        if plan.plan_id in self._plans:
            raise ValueError("Duplicate response plan ID")

        for proposal in (
            plan.rescue,
            plan.vehicle,
            plan.route,
            plan.hospital,
        ):

            stored = self.get_proposal(proposal.proposal_id)

            if stored != proposal:
                raise ValueError(
                    "Plan proposal differs from stored proposal"
                )

            if (
                proposal.case_id != plan.case_id
                or proposal.patient_id != plan.patient_id
                or proposal.conversation_id
                != plan.conversation_id
            ):
                raise ValueError(
                    "Proposal does not belong to this plan"
                )

        self._plans[plan.plan_id] = (
            plan.model_copy(deep=True)
        )

    def get_plan(
        self,
        plan_id: UUID,
    ) -> ResponsePlan:

        if plan_id not in self._plans:
            raise KeyError("Unknown response plan ID")

        return self._plans[plan_id].model_copy(deep=True)

    def list_plans(
        self,
        case_id: str | None = None,
        patient_id: str | None = None,
    ) -> list[ResponsePlan]:

        return [
            plan.model_copy(deep=True)
            for plan in self._plans.values()
            if (
                case_id is None
                or plan.case_id == case_id
            )
            and (
                patient_id is None
                or plan.patient_id == patient_id
            )
        ]

    # Commitment management

    def add_commitment(
        self,
        commitment: Commitment,
    ) -> None:

        plan = self.get_plan(commitment.plan_id)

        selected_proposals = {
            plan.rescue.proposal_id: plan.rescue.agent_id,
            plan.vehicle.proposal_id: plan.vehicle.agent_id,
            plan.route.proposal_id: plan.route.agent_id,
            plan.hospital.proposal_id: plan.hospital.agent_id,
        }

        if (
            commitment.proposal_id not in selected_proposals
            or selected_proposals[commitment.proposal_id]
            != commitment.agent_id
        ):
            raise ValueError(
                "Commitment does not match a selected proposal"
            )

        if commitment.commitment_id in self._commitments:
            raise ValueError("Duplicate commitment ID")

        if any(
            existing.plan_id == commitment.plan_id
            and existing.proposal_id == commitment.proposal_id
            for existing in self._commitments.values()
        ):
            raise ValueError(
                "Commitment already exists for this proposal"
            )

        self._commitments[commitment.commitment_id] = (
            commitment.model_copy(deep=True)
        )

    def get_commitment(
        self,
        commitment_id: UUID,
    ) -> Commitment:

        if commitment_id not in self._commitments:
            raise KeyError("Unknown commitment ID")

        return self._commitments[
            commitment_id
        ].model_copy(deep=True)

    def list_commitments(
        self,
        plan_id: UUID | None = None,
    ) -> list[Commitment]:

        return [
            commitment.model_copy(deep=True)
            for commitment in self._commitments.values()
            if (
                plan_id is None
                or commitment.plan_id == plan_id
            )
        ]

    # Dashboard and API snapshot

    def snapshot(self) -> dict:

        plans = []

        for plan in self._plans.values():

            data = plan.model_dump(mode="json")

            data["estimated_total_eta"] = (
                plan.estimated_total_eta
            )

            plans.append(data)

        return {
            "incidents": [
                incident.model_dump(mode="json")
                for incident in self._incidents.values()
            ],
            "proposals": [
                proposal.model_dump(mode="json")
                for proposal in self._proposals.values()
            ],
            "plans": plans,
            "commitments": [
                commitment.model_dump(mode="json")
                for commitment in self._commitments.values()
            ],
        }
