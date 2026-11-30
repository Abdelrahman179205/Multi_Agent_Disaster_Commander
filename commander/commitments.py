from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from common.enums import (
    AgentType,
    MessageType,
    TaskType,
)
from common.messages import AgentMessage
from common.models import (
    Commitment,
    ResponsePlan,
)

from commander.router import (
    MessageRouter,
    CommunicationError,
)
from commander.trace import EventTrace, EventType


@dataclass(frozen=True)
class CommitmentOutcome:

    commitment_id: UUID

    status: Literal[
        "accepted",
        "refused",
        "released",
        "unknown",
    ]

    reservation_id: str | None = None
    reason: str | None = None


class CommitmentProtocol:
    """
    Handles commitment requests, acknowledgments,
    and resource-release communication.
    """

    def __init__(
        self,
        router: MessageRouter,
        trace: EventTrace,
        commander_id: str = "CMD-01",
    ) -> None:

        self.router = router
        self.trace = trace
        self.commander_id = commander_id

    # Validate commitment against the selected plan.

    def _validate_commitment(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
    ) -> None:

        if commitment.plan_id != plan.plan_id:

            raise ValueError(
                "Commitment belongs to a different plan"
            )

        selected = {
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

        expected = selected.get(
            commitment.proposal_id
        )

        actual = (
            commitment.agent_id,
            commitment.agent,
            commitment.task,
        )

        if expected != actual:

            raise ValueError(
                "Commitment does not match selected proposal"
            )

    # Construct a commitment or release message.

    def _make_request(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
        action: Literal["commit", "release"],
    ) -> AgentMessage:

        return AgentMessage(
            case_id=plan.case_id,
            patient_id=plan.patient_id,
            conversation_id=plan.conversation_id,

            agent=AgentType.COMMANDER,
            agent_id=self.commander_id,

            recipient=commitment.agent,
            recipient_id=commitment.agent_id,

            message_type=(
                MessageType.ACCEPT
                if action == "commit"
                else MessageType.INFORM
            ),

            task=commitment.task,

            payload={
                "action": action,

                "commitment_id": str(
                    commitment.commitment_id
                ),

                "plan_id": str(plan.plan_id),

                "proposal_id": str(
                    commitment.proposal_id
                ),

                "reservation_id":
                    commitment.reservation_id,

                "plan": plan.model_dump(
                    mode="json"
                ),
            },
        )

    # Validate acknowledgment identifiers.

    def _validate_acknowledgment(
        self,
        request: AgentMessage,
        response: AgentMessage,
    ) -> None:

        required_fields = (
            "action",
            "commitment_id",
            "plan_id",
            "proposal_id",
        )

        for field in required_fields:

            if response.payload.get(field) != (
                request.payload[field]
            ):

                raise ValueError(
                    f"Invalid acknowledgment: "
                    f"{field} mismatch"
                )

    # Record the communication outcome.

    def _record_outcome(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
        outcome: CommitmentOutcome,
        action: str,
    ) -> CommitmentOutcome:

        self.trace.record(
            EventType.COMMITMENT_UPDATED,

            f"{commitment.agent_id}: "
            f"{action} -> {outcome.status}",

            case_id=plan.case_id,
            patient_id=plan.patient_id,
            conversation_id=plan.conversation_id,
            agent_id=commitment.agent_id,

            details={
                "action": action,

                "commitment_id": str(
                    commitment.commitment_id
                ),

                "plan_id": str(plan.plan_id),

                "proposal_id": str(
                    commitment.proposal_id
                ),

                "outcome": outcome.status,

                "reservation_id":
                    outcome.reservation_id,

                "reason": outcome.reason,
            },
        )

        return outcome

    # Request commitment or resource release.

    async def _exchange(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
        action: Literal["commit", "release"],
        timeout: float | None,
    ) -> CommitmentOutcome:

        self._validate_commitment(
            plan,
            commitment,
        )

        request = self._make_request(
            plan,
            commitment,
            action,
        )

        try:

            response = await self.router.send(
                request,
                timeout=timeout,
            )

            self._validate_acknowledgment(
                request,
                response,
            )

            if response.message_type == (
                MessageType.ACCEPT
            ):

                if action == "release":

                    outcome = CommitmentOutcome(
                        commitment_id=(
                            commitment.commitment_id
                        ),
                        status="released",
                    )

                else:

                    reservation_id = response.payload.get(
                        "reservation_id"
                    )

                    if reservation_id is not None:

                        if (
                            not isinstance(
                                reservation_id, str
                            )
                            or not reservation_id.strip()
                        ):

                            raise ValueError(
                                "Invalid reservation ID"
                            )

                        reservation_id = (
                            reservation_id.strip()
                        )

                    if (
                        commitment.agent == AgentType.HOSPITAL
                        and reservation_id is None
                    ):

                        raise ValueError(
                            "Hospital acceptance requires "
                            "a reservation ID"
                        )

                    outcome = CommitmentOutcome(
                        commitment_id=(
                            commitment.commitment_id
                        ),
                        status="accepted",
                        reservation_id=reservation_id,
                    )

            elif (
                response.message_type == MessageType.REFUSE
                and action == "commit"
            ):

                outcome = CommitmentOutcome(
                    commitment_id=(
                        commitment.commitment_id
                    ),
                    status="refused",
                    reason=str(
                        response.payload.get(
                            "reason",
                            "Commitment refused",
                        )
                    ),
                )

            else:

                outcome = CommitmentOutcome(
                    commitment_id=(
                        commitment.commitment_id
                    ),
                    status="unknown",
                    reason=str(
                        response.payload.get(
                            "reason",
                            "Resource state not confirmed",
                        )
                    ),
                )

        except (
            CommunicationError,
            ValueError,
        ) as exc:

            outcome = CommitmentOutcome(
                commitment_id=(
                    commitment.commitment_id
                ),
                status="unknown",
                reason=str(exc),
            )

        return self._record_outcome(
            plan,
            commitment,
            outcome,
            action,
        )

    # Public commitment interface.

    async def request_commitment(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
        *,
        timeout: float | None = None,
    ) -> CommitmentOutcome:

        if commitment.status != "pending":

            raise ValueError(
                "Only pending commitments can be requested"
            )

        return await self._exchange(
            plan,
            commitment,
            action="commit",
            timeout=timeout,
        )

    # Public resource-release interface.

    async def release_commitment(
        self,
        plan: ResponsePlan,
        commitment: Commitment,
        *,
        timeout: float | None = None,
    ) -> CommitmentOutcome:

        return await self._exchange(
            plan,
            commitment,
            action="release",
            timeout=timeout,
        )
