from dataclasses import dataclass, field
from uuid import UUID

from common.models import (
    ResponsePlan,
    VehicleProposal,
    HospitalProposal,
)

from commander.constraints import (
    ConstraintValidator,
    ConstraintResult,
)
from commander.negotiation import NegotiationResult
from commander.trace import EventTrace, EventType


@dataclass
class CandidateEvaluation:

    plan: ResponsePlan
    validation: ConstraintResult

    @property
    def is_feasible(self) -> bool:

        return self.validation.is_feasible


@dataclass
class CandidateGenerationResult:

    case_id: str
    patient_id: str
    conversation_id: str

    evaluations: list[CandidateEvaluation] = field(
        default_factory=list
    )

    unmatched_routes: int = 0

    blocked_reason: str | None = None

    @property
    def feasible_plans(self) -> list[ResponsePlan]:

        return [
            evaluation.plan.model_copy(deep=True)
            for evaluation in self.evaluations
            if evaluation.is_feasible
        ]

    @property
    def rejected_candidates(self) -> list[CandidateEvaluation]:

        return [
            evaluation
            for evaluation in self.evaluations
            if not evaluation.is_feasible
        ]

    @property
    def total_candidates(self) -> int:

        return len(self.evaluations)

    @property
    def has_feasible_plans(self) -> bool:

        return any(
            evaluation.is_feasible
            for evaluation in self.evaluations
        )


class CandidateGenerator:
    """
    Generates compatible response-plan combinations
    and evaluates their mandatory constraints.
    """

    def __init__(
        self,
        validator: ConstraintValidator,
        trace: EventTrace,
    ) -> None:

        self.validator = validator
        self.trace = trace

    # ==============================================
    # Proposal indexing
    # ==============================================

    def _index_vehicles(
        self,
        negotiation: NegotiationResult,
    ) -> dict[str, list[VehicleProposal]]:

        index = {}

        for proposal in negotiation.vehicle_proposals:

            index.setdefault(
                proposal.agent_id,
                [],
            ).append(proposal)

        return index

    def _index_hospitals(
        self,
        negotiation: NegotiationResult,
    ) -> dict[str, list[HospitalProposal]]:

        index = {}

        for proposal in negotiation.hospital_proposals:

            index.setdefault(
                proposal.agent_id,
                [],
            ).append(proposal)

        return index

    # ==============================================
    # Rejected candidate tracing
    # ==============================================

    def _record_rejection(
        self,
        evaluation: CandidateEvaluation,
    ) -> None:

        plan = evaluation.plan

        self.trace.record(
            EventType.PLAN_REJECTED,

            "Candidate rejected by hard constraints",

            case_id=plan.case_id,
            patient_id=plan.patient_id,
            conversation_id=plan.conversation_id,

            details={
                "plan_id": str(plan.plan_id),

                "rescue_id": plan.rescue.agent_id,
                "vehicle_id": plan.vehicle.agent_id,
                "route_agent_id": plan.route.agent_id,
                "hospital_id": plan.hospital.agent_id,

                "violations": list(
                    evaluation.validation.violations
                ),
            },
        )

    # ==============================================
    # Candidate generation
    # ==============================================

    def generate(
        self,
        negotiation: NegotiationResult,
    ) -> CandidateGenerationResult:

        result = CandidateGenerationResult(
            case_id=negotiation.case_id,
            patient_id=negotiation.patient_id,
            conversation_id=negotiation.conversation_id,
        )

        # A blocked negotiation cannot produce an
        # operationally eligible response plan.

        if negotiation.blocked_reason is not None:

            result.blocked_reason = (
                negotiation.blocked_reason
            )

            return result

        vehicles = self._index_vehicles(
            negotiation
        )

        hospitals = self._index_hospitals(
            negotiation
        )

        seen: set[tuple[UUID, UUID, UUID, UUID]] = set()

        # Use each route to identify matching
        # ambulance and hospital proposals.

        for route in negotiation.route_proposals:

            matching_vehicles = vehicles.get(
                route.vehicle_id,
                [],
            )

            matching_hospitals = hospitals.get(
                route.hospital_id,
                [],
            )

            if (
                not matching_vehicles
                or not matching_hospitals
            ):

                result.unmatched_routes += 1

                continue

            for rescue in negotiation.rescue_proposals:

                for vehicle in matching_vehicles:

                    for hospital in matching_hospitals:

                        combination = (
                            rescue.proposal_id,
                            vehicle.proposal_id,
                            route.proposal_id,
                            hospital.proposal_id,
                        )

                        if combination in seen:
                            continue

                        seen.add(combination)

                        plan = ResponsePlan(
                            case_id=result.case_id,
                            patient_id=result.patient_id,
                            conversation_id=(
                                result.conversation_id
                            ),

                            rescue=rescue.model_copy(
                                deep=True
                            ),

                            vehicle=vehicle.model_copy(
                                deep=True
                            ),

                            route=route.model_copy(
                                deep=True
                            ),

                            hospital=hospital.model_copy(
                                deep=True
                            ),
                        )

                        validation = self.validator.validate(
                            plan
                        )

                        evaluation = CandidateEvaluation(
                            plan=plan,
                            validation=validation,
                        )

                        result.evaluations.append(
                            evaluation
                        )

                        if not evaluation.is_feasible:

                            self._record_rejection(
                                evaluation
                            )

        # Explain why generation produced no
        # operationally eligible candidates.

        if result.total_candidates == 0:

            result.blocked_reason = (
                "No compatible proposal combinations"
            )

        elif not result.has_feasible_plans:

            result.blocked_reason = (
                "All candidate plans violate hard constraints"
            )

        return result
