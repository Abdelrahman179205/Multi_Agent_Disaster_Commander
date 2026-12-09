from dataclasses import dataclass
from uuid import UUID

from common.enums import TaskStatus

from commander.bundle import BundleManager
from commander.state import OperationalState


@dataclass(frozen=True)
class PlanHealth:

    plan_id: UUID
    reasons: tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not self.reasons


class PlanMonitor:
    """
    Detects invalidated confirmed response plans.

    This component only detects problems.
    It does not release resources or trigger execution.
    """

    def __init__(
        self,
        state: OperationalState,
        bundle: BundleManager,
    ) -> None:

        self.state = state
        self.bundle = bundle

    @staticmethod
    def route_segments(
        route: list[str],
    ) -> set[tuple[str, str]]:

        return set(
            zip(route, route[1:])
        )

    def assess(
        self,
        plan_id: UUID,
        *,
        closed_segments: set[
            tuple[str, str]
        ] | None = None,
        invalid_reservations: set[
            tuple[str, str]
        ] | None = None,
    ) -> PlanHealth:

        plan = self.state.get_plan(plan_id)

        if plan.status != TaskStatus.CONFIRMED:
            raise ValueError(
                "Only confirmed plans can be monitored"
            )

        closed_segments = closed_segments or set()
        invalid_reservations = (
            invalid_reservations or set()
        )

        reasons = list(
            self.bundle.violations(
                plan,
                allow_owned_busy=True,
            )
        )

        # Verify that all required resource
        # commitments remain accepted.

        if not self.state.has_full_commitment_bundle(
            plan_id
        ):
            reasons.append(
                "incomplete_commitment_bundle"
            )

        # Detect closed segments along either
        # of the plan's transportation routes.

        pickup_segments = self.route_segments(
            plan.route.pickup_route
        )

        transport_segments = self.route_segments(
            plan.route.transport_route
        )

        segments = pickup_segments | transport_segments
        if self.bundle.updates is not None:
            segments = self.bundle.updates.transport_routes.segments(plan)
        affected_segments = segments & closed_segments

        for origin, destination in sorted(
            affected_segments
        ):
            reasons.append(
                f"road_closed:{origin}->{destination}"
            )

        # Check specific hospital reservation IDs,
        # rather than general remaining capacity.

        for commitment in self.state.list_commitments(
            plan_id
        ):

            if commitment.reservation_id is None:
                continue

            reservation = (
                commitment.agent_id,
                commitment.reservation_id,
            )

            if reservation in invalid_reservations:
                reasons.append(
                    "hospital_reservation_invalidated:"
                    f"{commitment.agent_id}:"
                    f"{commitment.reservation_id}"
                )

        return PlanHealth(
            plan_id=plan_id,
            reasons=tuple(dict.fromkeys(reasons)),
        )

    def scan(
        self,
        *,
        case_id: str | None = None,
        closed_segments: set[
            tuple[str, str]
        ] | None = None,
        invalid_reservations: set[
            tuple[str, str]
        ] | None = None,
    ) -> list[PlanHealth]:

        invalidated = []

        for plan in self.state.list_plans(
            case_id=case_id
        ):

            if plan.status != TaskStatus.CONFIRMED:
                continue

            health = self.assess(
                plan.plan_id,
                closed_segments=closed_segments,
                invalid_reservations=(
                    invalid_reservations
                ),
            )

            if not health.is_valid:
                invalidated.append(health)

        return invalidated
