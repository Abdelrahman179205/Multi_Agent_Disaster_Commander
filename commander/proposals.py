from pydantic import ValidationError

from common.enums import (
    AgentType,
    MessageType,
    TaskType,
)
from common.messages import AgentMessage
from common.models import (
    Proposal,
    RescueProposal,
    VehicleProposal,
    RouteProposal,
    HospitalProposal,
)

from commander.router import MessageRouter
from commander.state import OperationalState
from commander.trace import EventTrace, EventType


class InvalidProposalError(ValueError):
    """Raised when an agent submits an invalid proposal."""


class ProposalCollector:
    """
    Requests, validates, and stores operational proposals.
    """

    PROPOSAL_MODELS = {
        (
            AgentType.RESCUE,
            TaskType.PATIENT_EXTRACTION,
        ): RescueProposal,

        (
            AgentType.EMERGENCY_VEHICLE,
            TaskType.PATIENT_TRANSPORT,
        ): VehicleProposal,

        (
            AgentType.ROAD_TRAFFIC,
            TaskType.ROUTE_PLANNING,
        ): RouteProposal,

        (
            AgentType.HOSPITAL,
            TaskType.HOSPITAL_RESERVATION,
        ): HospitalProposal,
    }

    def __init__(
        self,
        router: MessageRouter,
        state: OperationalState,
        trace: EventTrace,
    ) -> None:

        self.router = router
        self.state = state
        self.trace = trace

    # Validate the outgoing proposal request.

    def _validate_request(
        self,
        request: AgentMessage,
    ) -> None:

        if request.message_type != (
            MessageType.REQUEST_FOR_PROPOSALS
        ):
            raise ValueError(
                "Expected a request for proposals"
            )

        key = (
            request.recipient,
            request.task,
        )

        if key not in self.PROPOSAL_MODELS:
            raise ValueError(
                "Unsupported agent and proposal task"
            )

        if request.patient_id is None:
            raise ValueError(
                "Proposal request requires a patient ID"
            )

        self.state.get_patient(
            request.case_id,
            request.patient_id,
        )

        if request.task == TaskType.ROUTE_PLANNING:

            for field in ("vehicle_id", "hospital_id"):

                value = request.payload.get(field)

                if (
                    not isinstance(value, str)
                    or not value.strip()
                ):
                    raise ValueError(
                        f"Route request requires {field}"
                    )

    # Validate the actual proposal payload.

    def _parse_proposal(
        self,
        request: AgentMessage,
        response: AgentMessage,
    ) -> Proposal:

        key = (
            request.recipient,
            request.task,
        )

        model = self.PROPOSAL_MODELS[key]

        raw_proposal = response.payload.get(
            "proposal"
        )

        if not isinstance(raw_proposal, dict):
            raise InvalidProposalError(
                "Missing or invalid proposal payload"
            )

        try:

            proposal = model.model_validate(
                raw_proposal
            )

        except ValidationError as exc:

            raise InvalidProposalError(
                f"Proposal schema validation failed: {exc}"
            ) from exc

        checks = {
            "case ID":
                proposal.case_id == request.case_id,

            "patient ID":
                proposal.patient_id == request.patient_id,

            "conversation ID":
                proposal.conversation_id
                == request.conversation_id,

            "agent ID":
                proposal.agent_id == response.agent_id,
        }

        for field, valid in checks.items():

            if not valid:
                raise InvalidProposalError(
                    f"Proposal {field} mismatch"
                )

        # Validate route compatibility.

        if isinstance(proposal, RouteProposal):

            if proposal.vehicle_id != (
                request.payload["vehicle_id"]
            ):
                raise InvalidProposalError(
                    "Route vehicle ID mismatch"
                )

            if proposal.hospital_id != (
                request.payload["hospital_id"]
            ):
                raise InvalidProposalError(
                    "Route hospital ID mismatch"
                )

        # Check repeated capacity information.

        if response.capacity is not None:

            if isinstance(proposal, HospitalProposal):

                if response.capacity != (
                    proposal.available_beds
                ):
                    raise InvalidProposalError(
                        "Hospital capacity mismatch"
                    )

            if isinstance(proposal, VehicleProposal):

                if response.capacity != proposal.capacity:
                    raise InvalidProposalError(
                        "Vehicle capacity mismatch"
                    )

        return proposal

    # Record rejected or declined offers.

    def _record_rejection(
        self,
        response: AgentMessage,
        reason: str,
    ) -> None:

        self.trace.record(
            EventType.PROPOSAL_REJECTED,
            reason,
            case_id=response.case_id,
            conversation_id=response.conversation_id,
            patient_id=response.patient_id,
            task_id=response.task_id,
            agent_id=response.agent_id,
            message_id=response.message_id,
            details={
                "reason": reason,
                "response": response.model_dump(
                    mode="json"
                ),
            },
        )

    # Request, validate and store one proposal.

    async def request_proposal(
        self,
        request: AgentMessage,
        *,
        timeout: float | None = None,
    ) -> Proposal | None:

        request = AgentMessage.model_validate(
            request.model_dump()
        )

        self._validate_request(request)

        response = await self.router.send(
            request,
            timeout=timeout,
        )

        if response.message_type in {
            MessageType.REFUSE,
            MessageType.FAILURE,
        }:

            reason = response.payload.get(
                "reason",
                response.message_type.value,
            )

            self._record_rejection(
                response,
                f"{response.agent_id}: {reason}",
            )

            return None

        if response.message_type != MessageType.PROPOSE:

            self._record_rejection(
                response,
                "Expected a proposal response",
            )

            raise InvalidProposalError(
                "Expected a proposal response"
            )

        try:

            proposal = self._parse_proposal(
                request,
                response,
            )

            self.state.add_proposal(proposal)

        except (ValueError, KeyError) as exc:

            self._record_rejection(
                response,
                str(exc),
            )

            raise InvalidProposalError(
                str(exc)
            ) from exc

        self.trace.record(
            EventType.PROPOSAL_RECEIVED,
            f"Received proposal from {proposal.agent_id}",
            case_id=proposal.case_id,
            conversation_id=proposal.conversation_id,
            patient_id=proposal.patient_id,
            task_id=response.task_id,
            agent_id=proposal.agent_id,
            message_id=response.message_id,
            details={
                "proposal": proposal.model_dump(
                    mode="json"
                ),
                "proposal_type":
                    type(proposal).__name__,
            },
        )

        return proposal.model_copy(deep=True)
