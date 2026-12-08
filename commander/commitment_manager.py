import asyncio
from uuid import UUID

from common.enums import (
    AgentType,
    AgentStatus,
    TaskType,
    TaskStatus,
)
from common.models import Commitment, ResponsePlan

from commander.registry import AgentRegistry
from commander.state import OperationalState
from commander.commitments import CommitmentProtocol
from commander.trace import EventType


class ResourceUnavailableError(ValueError):
    """
    Raised when a resource cannot safely accept
    another commitment.
    """


class CommitmentManager:
    """
    Manages individual resource commitments and
    persists their communication outcomes.
    """

    def __init__(
        self,
        registry: AgentRegistry,
        state: OperationalState,
        protocol: CommitmentProtocol,
    ) -> None:

        self.registry = registry
        self.state = state
        self.protocol = protocol

        self._agent_locks: dict[
            str, asyncio.Lock
        ] = {}

    # ==============================================
    # Resource locking
    # ==============================================

    def _get_lock(
        self,
        agent_id: str,
    ) -> asyncio.Lock:

        if agent_id not in self._agent_locks:

            self._agent_locks[agent_id] = (
                asyncio.Lock()
            )

        return self._agent_locks[agent_id]

    def is_quarantined(
        self,
        agent_id: str,
    ) -> bool:

        return any(

            commitment.agent_id == agent_id

            and commitment.status in {
                "pending",
                "failed",
            }

            for commitment in self.state.list_commitments()
        )

    def _check_resource(
        self,
        agent_id: str,
        agent_type: AgentType,
    ) -> None:

        agent = self.registry.get(agent_id)

        if agent.agent_type != agent_type:

            raise ResourceUnavailableError(
                "Incompatible agent type"
            )

        if self.is_quarantined(agent_id):

            raise ResourceUnavailableError(
                f"Resource {agent_id} has an "
                "unresolved commitment"
            )

        if agent.status != AgentStatus.AVAILABLE:

            raise ResourceUnavailableError(
                f"Resource {agent_id} is unavailable"
            )

        exclusive_types = {
            AgentType.RESCUE,
            AgentType.EMERGENCY_VEHICLE,
        }

        if agent_type in exclusive_types:

            for commitment in self.state.list_commitments():

                if (
                    commitment.agent_id == agent_id

                    and commitment.status == "accepted"

                    and not self.state.is_commitment_finished(
                        commitment.commitment_id
                    )
                ):

                    raise ResourceUnavailableError(
                        f"Resource {agent_id} already "
                        "has an active commitment"
                    )

    # ==============================================
    # Selected proposal mapping
    # ==============================================

    def _get_selected_role(
        self,
        plan: ResponsePlan,
        proposal_id: UUID,
    ) -> tuple[str, AgentType, TaskType]:

        roles = {
            plan.rescue.proposal_id: (
                plan.rescue.agent_id,
                AgentType.RESCUE,
                TaskType.PATIENT_EXTRACTION,
            ),

            plan.vehicle.proposal_id: (
                plan.vehicle.agent_id,
                AgentType.EMERGENCY_VEHICLE,
                TaskType.PATIENT_TRANSPORT,
            ),

            plan.route.proposal_id: (
                plan.route.agent_id,
                AgentType.ROAD_TRAFFIC,
                TaskType.ROUTE_PLANNING,
            ),

            plan.hospital.proposal_id: (
                plan.hospital.agent_id,
                AgentType.HOSPITAL,
                TaskType.HOSPITAL_RESERVATION,
            ),
        }

        if proposal_id not in roles:

            raise ValueError(
                "Proposal is not part of selected plan"
            )

        return roles[proposal_id]

    # ==============================================
    # Unexpected interruption handling
    # ==============================================

    def _mark_uncertain(
        self,
        commitment: Commitment,
        reason: str,
    ) -> None:

        self.state.update_commitment(
            commitment.commitment_id,
            "failed",
        )

        plan = self.state.get_plan(
            commitment.plan_id
        )

        self.protocol.trace.record(
            EventType.COMMITMENT_UPDATED,

            "Commitment exchange interrupted",

            case_id=plan.case_id,
            patient_id=plan.patient_id,
            conversation_id=plan.conversation_id,
            agent_id=commitment.agent_id,

            details={
                "commitment_id": str(
                    commitment.commitment_id
                ),

                "plan_id": str(plan.plan_id),

                "outcome": "unknown",
                "reason": reason,
            },
        )

    # ==============================================
    # Request and persist a commitment
    # ==============================================

    async def request(
        self,
        plan_id: UUID,
        proposal_id: UUID,
        *,
        timeout: float | None = None,
    ) -> Commitment:

        plan = self.state.get_plan(plan_id)

        agent_id, agent_type, task = (
            self._get_selected_role(
                plan,
                proposal_id,
            )
        )

        async with self._get_lock(agent_id):

            plan = self.state.get_plan(plan_id)

            # Repeated local requests must not create
            # duplicate resource commitments.

            for existing in self.state.list_commitments(
                plan_id
            ):

                if existing.proposal_id == proposal_id:

                    return existing

            if plan.status != TaskStatus.PENDING:

                raise ValueError(
                    "Only pending plans can acquire "
                    "new commitments"
                )

            patient = self.state.get_patient(
                plan.case_id,
                plan.patient_id,
            )

            if patient.delivered:

                raise ValueError(
                    "Patient has already been delivered"
                )

            if not self.state.is_safe_access(
                plan.case_id,
                patient.location,
            ):

                raise ValueError(
                    "Patient location is unsafe"
                )

            self._check_resource(
                agent_id,
                agent_type,
            )

            commitment = Commitment(
                plan_id=plan.plan_id,
                proposal_id=proposal_id,
                agent=agent_type,
                agent_id=agent_id,
                task=task,
            )

            self.state.add_commitment(
                commitment
            )

            try:

                outcome = await (
                    self.protocol.request_commitment(
                        plan,
                        commitment,
                        timeout=timeout,
                    )
                )

                if outcome.status == "accepted":

                    return self.state.update_commitment(
                        commitment.commitment_id,
                        "accepted",

                        reservation_id=(
                            outcome.reservation_id
                        ),
                    )

                if outcome.status == "refused":

                    return self.state.update_commitment(
                        commitment.commitment_id,
                        "refused",
                    )

                # Unknown communication outcome.
                # Resource state must remain unresolved.

                return self.state.update_commitment(
                    commitment.commitment_id,
                    "failed",
                )

            except asyncio.CancelledError:

                self._mark_uncertain(
                    commitment,
                    "Commitment request cancelled",
                )

                raise

            except Exception as exc:

                self._mark_uncertain(
                    commitment,
                    str(exc),
                )

                raise

    # ==============================================
    # Release and persist a commitment
    # ==============================================

    async def release(
        self,
        commitment_id: UUID,
        *,
        timeout: float | None = None,
    ) -> Commitment:

        commitment = self.state.get_commitment(
            commitment_id
        )

        async with self._get_lock(
            commitment.agent_id
        ):

            commitment = self.state.get_commitment(
                commitment_id
            )

            if commitment.status in {
                "released",
                "refused",
            }:

                return commitment

            plan = self.state.get_plan(
                commitment.plan_id
            )

            try:

                outcome = await (
                    self.protocol.release_commitment(
                        plan,
                        commitment,
                        timeout=timeout,
                    )
                )

                if outcome.status == "released":

                    return self.state.update_commitment(
                        commitment_id,
                        "released",
                    )

                return self.state.update_commitment(
                    commitment_id,
                    "failed",
                )

            except asyncio.CancelledError:

                self._mark_uncertain(
                    commitment,
                    "Resource release cancelled",
                )

                raise

            except Exception as exc:

                self._mark_uncertain(
                    commitment,
                    str(exc),
                )

                raise
