import math
from dataclasses import dataclass

from common.models import ResponsePlan

from commander.candidates import CandidateGenerationResult
from commander.constraints import ConstraintValidator


@dataclass(frozen=True)
class RankedPlan:

    rank: int
    plan: ResponsePlan
    estimated_eta: float
    utility: float


class PlanRanker:
    """
    Ranks feasible response plans using a
    utility-based decision-making strategy.
    """

    def __init__(
        self,
        validator: ConstraintValidator,
    ) -> None:

        self.validator = validator

    @staticmethod
    def calculate_utility(
        estimated_eta: float,
    ) -> float:

        if (
            not math.isfinite(estimated_eta)
            or estimated_eta < 0
        ):
            raise ValueError(
                "ETA must be finite and non-negative"
            )

        return 1.0 / (1.0 + estimated_eta)

    def rank(
        self,
        candidates: CandidateGenerationResult,
    ) -> list[RankedPlan]:

        if candidates.blocked_reason is not None:
            return []

        eligible = []

        for plan in candidates.feasible_plans:

            # Conditions may have changed since
            # candidate generation.

            validation = self.validator.validate(plan)

            if not validation.is_feasible:
                continue

            eta = plan.estimated_total_eta

            if not math.isfinite(eta):
                continue

            utility = self.calculate_utility(eta)

            eligible.append(
                (plan, eta, utility)
            )

        # Lower ETA means higher utility.
        # Agent and proposal identifiers provide
        # deterministic tie-breaking.

        eligible.sort(
            key=lambda item: (
                item[1],

                item[0].rescue.agent_id,
                item[0].vehicle.agent_id,
                item[0].hospital.agent_id,
                item[0].route.agent_id,

                str(item[0].rescue.proposal_id),
                str(item[0].vehicle.proposal_id),
                str(item[0].hospital.proposal_id),
                str(item[0].route.proposal_id),
            )
        )

        return [
            RankedPlan(
                rank=index,
                plan=plan.model_copy(deep=True),
                estimated_eta=eta,
                utility=utility,
            )

            for index, (plan, eta, utility)
            in enumerate(eligible, start=1)
        ]

    def select_best(
        self,
        candidates: CandidateGenerationResult,
    ) -> RankedPlan | None:

        ranked = self.rank(candidates)

        return ranked[0] if ranked else None
