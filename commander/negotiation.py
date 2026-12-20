import asyncio

from dataclasses import dataclass, field
from uuid import uuid4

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

from commander.registry import AgentRegistry
from commander.state import OperationalState
from commander.router import CommunicationError
from commander.proposals import (
    ProposalCollector,
    InvalidProposalError,
)


@dataclass
class NegotiationResult:

    case_id: str
    patient_id: str
    conversation_id: str

    rescue_proposals: list[RescueProposal] = field(
        default_factory=list
    )

    vehicle_proposals: list[VehicleProposal] = field(
        default_factory=list
    )

    hospital_proposals: list[HospitalProposal] = field(
        default_factory=list
    )

    route_proposals: list[RouteProposal] = field(
        default_factory=list
    )

    errors: list[str] = field(
        default_factory=list
    )

    blocked_reason: str | None = None

    @property
    def has_candidates(self) -> bool:

        return (
            self.blocked_reason is None

            and any(
                p.ready
                for p in self.rescue_proposals
            )

            and any(
                p.available and p.capacity > 0
                for p in self.vehicle_proposals
            )

            and any(
                p.suitable and p.available_beds > 0
                for p in self.hospital_proposals
            )

            and any(
                p.feasible
                for p in self.route_proposals
            )
        )


class NegotiationEngine:
    """
    Collects proposals using concurrent Contract Net-style
    negotiation between independent operational agents.
    """

    def __init__(
        self,
        registry: AgentRegistry,
        state: OperationalState,
        collector: ProposalCollector,
        commander_id: str = "CMD-01",
    ) -> None:

        self.registry = registry
        self.state = state
        self.collector = collector
        self.commander_id = commander_id
        self.counter_offers = False  # Optional second round, see counter_offer().

    # Build standardized proposal requests.

    def _make_request(
        self,
        result: NegotiationResult,
        recipient: AgentType,
        recipient_id: str,
        task: TaskType,
        payload: dict,
    ) -> AgentMessage:

        return AgentMessage(
            case_id=result.case_id,
            patient_id=result.patient_id,
            conversation_id=result.conversation_id,

            agent=AgentType.COMMANDER,
            agent_id=self.commander_id,

            recipient=recipient,
            recipient_id=recipient_id,

            message_type=MessageType.REQUEST_FOR_PROPOSALS,
            task=task,

            payload=payload,
        )

    # Collect one request without allowing an agent
    # failure to terminate the entire negotiation.

    async def _collect_one(
        self,
        request: AgentMessage,
        result: NegotiationResult,
        timeout: float | None,
    ) -> Proposal | None:

        try:

            proposal = await self.collector.request_proposal(
                request,
                timeout=timeout,
            )

            if proposal is None:

                result.errors.append(
                    f"{request.recipient_id}: "
                    f"{request.task.value} declined or failed"
                )

            return proposal

        except (
            CommunicationError,
            InvalidProposalError,
        ) as exc:

            result.errors.append(
                f"{request.recipient_id}: {exc}"
            )

            return None

    # Process multiple requests for one agent sequentially.

    async def _collect_agent_requests(
        self,
        requests: list[AgentMessage],
        result: NegotiationResult,
        timeout: float | None,
    ) -> list[Proposal]:

        proposals = []

        for request in requests:

            proposal = await self._collect_one(
                request,
                result,
                timeout,
            )

            if proposal is not None:
                proposals.append(proposal)

        return proposals

    # Communicate with different agents concurrently.

    async def _collect_batch(
        self,
        requests: list[AgentMessage],
        result: NegotiationResult,
        timeout: float | None,
    ) -> list[Proposal]:

        grouped: dict[str, list[AgentMessage]] = {}

        for request in requests:

            grouped.setdefault(
                request.recipient_id,
                [],
            ).append(request)

        batches = await asyncio.gather(
            *(
                self._collect_agent_requests(
                    agent_requests,
                    result,
                    timeout,
                )
                for agent_requests in grouped.values()
            )
        )

        return [
            proposal
            for batch in batches
            for proposal in batch
        ]

    # Second round: ask for a concession when nobody can help on the first call.

    async def counter_offer(
        self,
        result: NegotiationResult,
        payload: dict,
        timeout: float | None,
    ) -> list[HospitalProposal]:
        """Ask every hospital to open a surge bed. Each one may still refuse."""

        if not self.counter_offers:
            return []

        proposals = await self._collect_batch(
            [
                self._make_request(
                    result=result,
                    recipient=AgentType.HOSPITAL,
                    recipient_id=agent.agent_id,
                    task=TaskType.HOSPITAL_RESERVATION,
                    payload={**payload, "round": 2, "counter_offer": "open_surge_bed"},
                )
                for agent in self.registry.available_agents(AgentType.HOSPITAL)
            ],
            result,
            timeout,
        )

        result.hospital_proposals.extend(proposals)

        return [
            proposal
            for proposal in proposals
            if proposal.suitable and proposal.available_beds > 0
        ]

    # Main negotiation process.

    async def negotiate(
        self,
        case_id: str,
        patient_id: str,
        *,
        timeout: float | None = None,
    ) -> NegotiationResult:

        patient = self.state.get_patient(
            case_id,
            patient_id,
        )

        result = NegotiationResult(
            case_id=case_id,
            patient_id=patient_id,
            conversation_id=f"CONV-{uuid4().hex}",
        )

        if patient.delivered:

            result.blocked_reason = (
                "Patient has already been delivered"
            )

            return result

        # Initial negotiation requires safe scene access.

        if not self.state.is_safe_access(
            case_id,
            patient.location,
        ):

            result.blocked_reason = (
                "Patient location is not cleared for rescue"
            )

            return result

        patient_payload = {
            "patient_priority": patient.priority.value,
            "pickup_location": patient.location,
            "access_requirements": list(patient.access_requirements),
        }

        # Stage 1: Rescue, vehicle, and hospital proposals.

        requests = []

        categories = (
            (
                AgentType.RESCUE,
                TaskType.PATIENT_EXTRACTION,
            ),
            (
                AgentType.EMERGENCY_VEHICLE,
                TaskType.PATIENT_TRANSPORT,
            ),
            (
                AgentType.HOSPITAL,
                TaskType.HOSPITAL_RESERVATION,
            ),
        )

        for agent_type, task_type in categories:

            for agent in self.registry.available_agents(
                agent_type
            ):

                requests.append(
                    self._make_request(
                        result=result,
                        recipient=agent_type,
                        recipient_id=agent.agent_id,
                        task=task_type,
                        payload=patient_payload.copy(),
                    )
                )

        proposals = await self._collect_batch(
            requests,
            result,
            timeout,
        )

        for proposal in proposals:

            if isinstance(proposal, RescueProposal):

                result.rescue_proposals.append(
                    proposal
                )

            elif isinstance(proposal, VehicleProposal):

                result.vehicle_proposals.append(
                    proposal
                )

            elif isinstance(proposal, HospitalProposal):

                result.hospital_proposals.append(
                    proposal
                )

        ready_rescue = [
            proposal
            for proposal in result.rescue_proposals
            if proposal.ready
        ]

        available_vehicles = [
            proposal
            for proposal in result.vehicle_proposals
            if proposal.available
            and proposal.capacity > 0
        ]

        suitable_hospitals = [
            proposal
            for proposal in result.hospital_proposals
            if proposal.suitable
            and proposal.available_beds > 0
        ]

        if not self.state.is_safe_access(
            case_id,
            patient.location,
        ):

            result.blocked_reason = (
                "Scene became unsafe during negotiation"
            )

            return result

        if not ready_rescue:

            result.blocked_reason = (
                "No ready rescue team"
            )

            return result

        if not available_vehicles:

            result.blocked_reason = (
                "No available ambulance"
            )

            return result

        if not suitable_hospitals:

            suitable_hospitals = await self.counter_offer(
                result,
                patient_payload,
                timeout,
            )

        if not suitable_hospitals:

            result.blocked_reason = (
                "No suitable hospital with capacity"
            )

            return result

        # Stage 2: Request routes for each eligible
        # ambulance-hospital combination.

        road_agents = self.registry.available_agents(
            AgentType.ROAD_TRAFFIC
        )

        if not road_agents:

            result.blocked_reason = (
                "No available road traffic agent"
            )

            return result

        route_requests = []

        for road_agent in road_agents:

            for vehicle in available_vehicles:

                for hospital in suitable_hospitals:

                    payload = {
                        **patient_payload,

                        "vehicle_id": vehicle.agent_id,
                        "vehicle_location": vehicle.location,

                        "hospital_id": hospital.agent_id,
                        "hospital_location": hospital.location,
                    }

                    route_requests.append(
                        self._make_request(
                            result=result,
                            recipient=AgentType.ROAD_TRAFFIC,
                            recipient_id=road_agent.agent_id,
                            task=TaskType.ROUTE_PLANNING,
                            payload=payload,
                        )
                    )

        route_proposals = await self._collect_batch(
            route_requests,
            result,
            timeout,
        )

        result.route_proposals = [
            proposal
            for proposal in route_proposals
            if isinstance(proposal, RouteProposal)
        ]

        if not self.state.is_safe_access(
            case_id,
            patient.location,
        ):

            result.blocked_reason = (
                "Scene became unsafe during route negotiation"
            )

        elif not any(
            proposal.feasible
            for proposal in result.route_proposals
        ):

            result.blocked_reason = (
                "No feasible transportation route"
            )

        return result
