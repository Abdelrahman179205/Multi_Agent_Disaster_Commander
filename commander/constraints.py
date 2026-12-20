from dataclasses import dataclass

from pydantic import ValidationError

from common.enums import AgentType, AgentStatus
from common.models import ResponsePlan

from commander.registry import AgentRegistry
from commander.state import OperationalState


@dataclass(frozen=True)
class ConstraintResult:

    violations: tuple[str, ...]

    @property
    def is_feasible(self) -> bool:

        return len(self.violations) == 0


class ConstraintValidator:
    """
    Evaluates candidate response plans against
    mandatory operational constraints.
    """

    def __init__(
        self,
        registry: AgentRegistry,
        state: OperationalState,
    ) -> None:

        self.registry = registry
        self.state = state

    def validate(
        self,
        plan: ResponsePlan,
    ) -> ConstraintResult:

        violations = []

        # ==========================================
        # 1. Plan schema validation
        # ==========================================

        try:

            plan = ResponsePlan.model_validate(
                plan.model_dump()
            )

        except ValidationError:

            return ConstraintResult(
                violations=("invalid_plan_schema",)
            )

        # ==========================================
        # 2. Patient and scene safety
        # ==========================================

        try:

            patient = self.state.get_patient(
                plan.case_id,
                plan.patient_id,
            )

        except KeyError:

            patient = None

            violations.append(
                "unknown_incident_or_patient"
            )

        if patient is not None:

            if patient.delivered:

                violations.append(
                    "patient_already_delivered"
                )

            if not self.state.is_safe_access(
                plan.case_id,
                patient.location,
            ):

                violations.append(
                    "unsafe_patient_location"
                )

        # ==========================================
        # 3. Rescue constraints
        # ==========================================

        if not plan.rescue.ready:

            violations.append(
                "rescue_team_not_ready"
            )

        # ==========================================
        # 4. Emergency vehicle constraints
        # ==========================================

        if not plan.vehicle.available:

            violations.append(
                "vehicle_not_available"
            )

        if plan.vehicle.capacity < 1:

            violations.append(
                "insufficient_vehicle_capacity"
            )

        # ==========================================
        # 5. Hospital constraints
        # ==========================================

        if not plan.hospital.suitable:

            violations.append(
                "hospital_not_suitable"
            )

        if plan.hospital.available_beds < 1:

            violations.append(
                "insufficient_hospital_capacity"
            )

        # ==========================================
        # 6. Route feasibility and compatibility
        # ==========================================

        route = plan.route

        # A mission already under way is re-routed from where it stands now.
        start, boarding = (
            self.state.route_anchor(plan)
            if patient is not None
            else (plan.vehicle.location, None)
        )

        if not route.feasible:

            violations.append(
                "route_not_feasible"
            )

        if route.vehicle_id != plan.vehicle.agent_id:

            violations.append(
                "route_vehicle_mismatch"
            )

        if route.hospital_id != plan.hospital.agent_id:

            violations.append(
                "route_hospital_mismatch"
            )

        if route.pickup_route[0] != start:

            violations.append(
                "invalid_pickup_route_origin"
            )

        if route.transport_route[-1] != (
            plan.hospital.location
        ):

            violations.append(
                "invalid_transport_route_destination"
            )

        if patient is not None:

            if route.pickup_route[-1] != boarding:

                violations.append(
                    "invalid_pickup_route_destination"
                )

            if route.transport_route[0] != boarding:

                violations.append(
                    "invalid_transport_route_origin"
                )

        # ==========================================
        # 7. Proposal identity and integrity
        # ==========================================

        selected = (
            (
                plan.rescue,
                AgentType.RESCUE,
            ),
            (
                plan.vehicle,
                AgentType.EMERGENCY_VEHICLE,
            ),
            (
                plan.route,
                AgentType.ROAD_TRAFFIC,
            ),
            (
                plan.hospital,
                AgentType.HOSPITAL,
            ),
        )

        proposal_ids = {
            proposal.proposal_id
            for proposal, _ in selected
        }

        if len(proposal_ids) != 4:

            violations.append(
                "duplicate_selected_proposal"
            )

        for proposal, expected_type in selected:

            agent_id = proposal.agent_id

            if proposal.case_id != plan.case_id:

                violations.append(
                    f"proposal_case_mismatch:{agent_id}"
                )

            if proposal.patient_id != plan.patient_id:

                violations.append(
                    f"proposal_patient_mismatch:{agent_id}"
                )

            if proposal.conversation_id != (
                plan.conversation_id
            ):

                violations.append(
                    f"proposal_conversation_mismatch:{agent_id}"
                )

            try:

                stored = self.state.get_proposal(
                    proposal.proposal_id
                )

            except KeyError:

                violations.append(
                    f"unknown_proposal:{agent_id}"
                )

            else:

                if stored != proposal:

                    violations.append(
                        f"modified_proposal:{agent_id}"
                    )

            # ======================================
            # 8. Current agent registration and status
            # ======================================

            try:

                agent = self.registry.get(agent_id)

            except KeyError:

                violations.append(
                    f"unknown_agent:{agent_id}"
                )

                continue

            if agent.agent_type != expected_type:

                violations.append(
                    f"incompatible_agent_type:{agent_id}"
                )

            if agent.status != AgentStatus.AVAILABLE:

                violations.append(
                    f"agent_not_available:{agent_id}"
                )

        return ConstraintResult(
            violations=tuple(violations)
        )
