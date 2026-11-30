# Multi-Agent Disaster Commander
## Shared Integration Contract

Version: 0.1
Owner: Member 1 - Integration API and Commander
Status: Initial shared contract

## 1. Technology Stack

- Python 3.12
- FastAPI
- Pydantic
- Asyncio
- SimPy
- NetworkX
- Streamlit
- Pytest
- Git and GitHub

## 2. Architecture

The Commander coordinates communication between
heterogeneous operational agents.

Each operational agent maintains its own local state,
decision-making logic, availability, and commitments.

The Commander maintains the shared operational picture,
negotiations, response plans, and communication trace.

## 3. Team Ownership

| Member | Responsibility |
|---|---|
| 1 | Commander, Integration API and shared contract |
| 2 | Incident and Mitigation Agent |
| 3 | Emergency Vehicle and Road Traffic Agents |
| 4 | Hospital Agent |
| 5 | Rescue Agent and Streamlit Dashboard |

## 4. Shared Modules

All members must reuse the following modules:

- common/enums.py
- common/messages.py
- common/models.py
- common/base_agent.py

Do not create duplicate shared models or enumerations.

Changes to these modules must be coordinated with
Member 1 and communicated to the entire team.

## 5. Agent Types

- commander
- incident_mitigation
- rescue
- emergency_vehicle
- road_traffic
- hospital

## 6. Agent Identifiers

Suggested identifiers for the initial scenario:

- CMD-01: Commander
- MIT-01: Incident and Mitigation Agent
- RES-01: Rescue Agent
- AMB-01: First ambulance
- AMB-02: Second ambulance
- ROAD-01: Road Traffic Agent
- HOSP-01: First hospital
- HOSP-02: Second hospital

Each agent instance must have a unique identifier.

## 7. Message Types

- inform
- request_for_proposals
- propose
- accept
- refuse
- failure
- status_update

The Commander sends requests for proposals.

Agents respond with proposals, refusals, or failures.

The Commander selects compatible proposals and sends
accept messages to the selected agents.

Selected agents acknowledge acceptance only after
successfully securing the required local resources.

Agents report progress through status updates.

## 8. Message Schema

All agent communication must use AgentMessage
from common.messages.

Required fields:

- case_id
- conversation_id
- agent
- agent_id
- recipient
- recipient_id
- message_type
- task

Additional fields:

- message_id
- in_reply_to
- task_id
- patient_id
- eta
- capacity
- status
- payload
- timestamp

Message IDs and timestamps are generated automatically.

The conversation ID remains unchanged throughout
a negotiation and its corresponding replies.

The case ID remains unchanged throughout an incident.

Each reply must reference the original message ID
through in_reply_to.

Nonapplicable optional fields may be null.

## 9. Units and Time

All ETA values are measured in simulated minutes.

Capacity represents a nonnegative integer count.

Message timestamps represent actual UTC creation time,
not simulated elapsed time.

Simulation time will be maintained separately.

## 10. Agent Interface

Every operational agent must inherit BaseAgent
from common.base_agent.

Each agent must implement:

    async def handle_message(self, message: AgentMessage) -> AgentMessage

Agents should call validate_recipient() before
processing incoming messages.

Agents should use create_reply() to construct responses.

Example:

    from common.base_agent import BaseAgent
    from common.enums import MessageType

    class ExampleAgent(BaseAgent):

        async def handle_message(self, message):
            self.validate_recipient(message)

            return self.create_reply(
                request=message,
                message_type=MessageType.REFUSE,
                payload={"reason": "Not implemented"},
            )

## 11. Shared Data Models

The following models are available:

- Patient
- Incident
- Task
- Proposal
- RescueProposal
- VehicleProposal
- RouteProposal
- HospitalProposal
- ResponsePlan
- Commitment

Operational agents may maintain additional private
models for their own implementation.

## 12. Proposal Format

Agents must use the appropriate shared proposal model.

Proposed payload convention:

    payload = {
        "proposal": proposal.model_dump(mode="json")
    }

The Commander will validate the proposal using
the corresponding shared Pydantic model.

A proposal's case ID, patient ID, conversation ID,
and agent ID must match the enclosing message.

Submitting a proposal does not reserve resources.

RescueProposal describes readiness and extraction ETA.

VehicleProposal describes ambulance availability,
location, and capacity.

RouteProposal describes pickup and transport routes,
vehicle and hospital identifiers, travel times,
and route feasibility.

HospitalProposal describes available beds,
patient suitability, and hospital location.

The mitigation agent reports hazard state and
safe-access information.

## 13. Coordination Protocol

The system uses a Contract Net-style protocol.

1. Receive incident and hazard information.
2. Verify safe access.
3. Request operational proposals.
4. Collect available rescue, vehicle, and hospital offers.
5. Request routes for candidate vehicle-hospital pairs.
6. Reject incompatible or unsafe combinations.
7. Select the best feasible response plan.
8. Request commitments from selected agents.
9. Confirm the plan only after required acknowledgments
   and a successful hospital reservation.
10. Monitor task execution and patient handover.
11. Replan when relevant conditions change.

## 14. Safety and Feasibility Constraints

The Commander must not authorize:

- Rescue operations in unsafe locations.
- Transport using unavailable ambulances.
- Transport along infeasible routes.
- Hospital assignments without suitable capacity.
- Patient transport before the patient is ready.
- Unconfirmed resource commitments.

Safety and capacity are mandatory constraints,
not optional preferences.

## 15. Decision-Making

Feasible plans are compared using estimated completion
time and patient priority.

Initial estimated response time:

    max(extraction_eta, pickup_eta) + transport_eta

This assumes safe access has already been established
and rescue and ambulance travel can occur concurrently.

## 16. Commitments

A selected proposal is not a confirmed assignment.

The selected agents must acknowledge acceptance.

The hospital agent must provide a valid reservation ID
before the Commander confirms the response plan.

Refused or failed commitments must trigger recovery.

Resources reserved during unsuccessful negotiations
must be released where applicable.

The exact release-message convention will be finalized
during Commander implementation.

## 17. Dynamic Replanning

Replanning may be triggered by:

- Road closure
- Hospital capacity or reservation changes
- Ambulance unavailability
- Rescue failure
- Hazard conditions changing
- Other operational failures

The Commander must reassess affected commitments,
request updated proposals, and select a feasible
alternative when one exists.

If no feasible alternative exists, the affected task
must remain blocked or unresolved.

## 18. Communication Trace

The system must record:

- Incident reports
- Requests for proposals
- Received proposals
- Selected assignments
- Accepted or refused commitments
- Operational status updates
- Failures
- Replanning decisions
- Completed patient handovers

The dashboard must expose this trace so the coordination
between all operational agents is clearly demonstrated.

## 19. Testing

Run all automated tests from the repository root:

    python -m pytest

Every member is responsible for testing their own agent.

Integration tests will verify communication,
coordination, safety constraints, and replanning.

## 20. Implementation Status

The shared enumerations, message schema, data models,
base agent interface, and initial validation tests
have been implemented.

Commander logic, message routing, API endpoints,
event payload conventions, resource release handling,
and full integration are subsequent milestones.

## 21. Project Scope

The initial simulation contains:

- One urban disaster incident
- Multiple patients
- Two ambulances
- Two hospitals
- One rescue team
- Dynamic road and hazard conditions

This is an academic simulation, not a real-world
emergency dispatch or medical decision system.
