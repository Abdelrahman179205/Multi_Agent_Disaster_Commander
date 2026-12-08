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

---

# Version 0.2 - Agent Communication Protocol

## 1. Communication Architecture

The Commander coordinates independent operational agents
through an asynchronous, in-process message router.

All operational agents must inherit from BaseAgent and
implement:

    async def handle_message(self, message: AgentMessage) -> AgentMessage

Agents maintain their own operational state and respond
using the shared AgentMessage model.

Use BaseAgent.create_reply() to preserve message
correlation and communication identifiers.

The default communication timeout is five real seconds.
Operational ETA values are expressed in simulated minutes.

## 2. Message Correlation

Every response must preserve the request's:

- case_id
- conversation_id
- patient_id
- task_id
- task

The response must have its own message_id.

The in_reply_to field must equal the original request's
message_id.

The sender and recipient identities must be reversed
correctly when constructing a reply.

Invalid responses are rejected by the MessageRouter.

## 3. Supported Message Exchanges

REQUEST_FOR_PROPOSALS:
- PROPOSE
- REFUSE
- FAILURE

ACCEPT:
- ACCEPT
- REFUSE
- FAILURE

INFORM:
- ACCEPT
- REFUSE
- FAILURE
- STATUS_UPDATE

A valid refusal is not a communication failure.

Timeouts, invalid replies and agent exceptions are
recorded in the event trace.

## 4. Negotiation Process

The Commander initiates negotiation only when the
patient's location is cleared for rescue.

Each negotiation receives a unique conversation_id.

Stage 1 requests proposals from:

- Rescue agents
- Emergency vehicle agents
- Hospital agents

Stage 2 requests route proposals for eligible
ambulance-hospital combinations.

Requests to different agents are concurrent.

Requests to the same agent are sequential within
a negotiation batch.

All proposals belonging to a negotiation must share
the same case, patient and conversation identifiers.

## 5. Proposal Request Payload

Initial proposal requests contain:

    {
        "patient_priority": "critical",
        "pickup_location": "ZONE-A"
    }

Route requests additionally contain:

    {
        "vehicle_id": "AMB-01",
        "vehicle_location": "STATION-A",
        "hospital_id": "HOSP-01",
        "hospital_location": "HOSPITAL-A"
    }

Route proposals must match the requested vehicle
and hospital identifiers.

## 6. Proposal Response Format

Successful proposals use MessageType.PROPOSE.

The payload must contain:

    {
        "proposal": proposal.model_dump(mode="json")
    }

Every proposal must contain:

- proposal_id
- case_id
- patient_id
- conversation_id
- agent_id

The proposal identity must match the enclosing message.

The Commander rejects malformed, inconsistent and
duplicate proposal identifiers.

When the message includes a capacity field, it must
match the corresponding hospital or vehicle proposal.

## 7. Rescue Proposal

Agent type: rescue

Task: patient_extraction

Model: RescueProposal

Required operational fields:

- ready: boolean
- extraction_eta: non-negative simulated minutes

The rescue agent must not begin extraction before
the required safety and execution authorization.

## 8. Emergency Vehicle Proposal

Agent type: emergency_vehicle

Task: patient_transport

Model: VehicleProposal

Operational fields:

- available: boolean
- location: string
- capacity: non-negative integer

The ambulance must not begin patient transportation
before the patient is ready and execution is authorized.

## 9. Hospital Proposal

Agent type: hospital

Task: hospital_reservation

Model: HospitalProposal

Operational fields:

- available_beds: non-negative integer
- suitable: boolean
- location: string

A proposal does not reserve a hospital bed.

Zero available beds is structurally valid information,
but the proposal is not eligible for plan selection.

## 10. Road Traffic Proposal

Agent type: road_traffic

Task: route_planning

Model: RouteProposal

Operational fields:

- vehicle_id
- hospital_id
- pickup_route
- transport_route
- pickup_eta
- transport_eta
- feasible

Routes are represented as ordered lists of locations.

Route ETA values must be non-negative and finite.

The road agent must account for its current road
conditions when evaluating candidate routes.

## 11. Commitment Request

After selecting a candidate response plan, the
Commander can request agent commitments.

Message type: ACCEPT

Payload:

    {
        "action": "commit",
        "commitment_id": "<UUID>",
        "plan_id": "<UUID>",
        "proposal_id": "<UUID>",
        "reservation_id": null,
        "plan": "<serialized ResponsePlan object>"
    }

The plan field is a JSON object produced by
ResponsePlan.model_dump(mode="json"), not a JSON string.

Agents must verify resource availability again before
accepting a commitment.

Receiving a commitment request does not authorize
physical execution of the task.

## 12. Commitment Acknowledgment

Successful commitment acknowledgment:

Message type: ACCEPT

Payload:

    {
        "action": "commit",
        "commitment_id": "<same commitment UUID>",
        "plan_id": "<same plan UUID>",
        "proposal_id": "<same proposal UUID>"
    }

Hospital acknowledgments MUST additionally include:

    {
        "reservation_id": "BED-001"
    }

The reservation identifier must be a non-empty string.

Explicit refusal uses MessageType.REFUSE with matching
acknowledgment identifiers and an optional reason.

A refusal means that no new resource was reserved
for that commitment.

## 13. Resource Release

Message type: INFORM

Payload action: release

The Commander sends the original commitment_id,
plan_id and proposal_id.

The remaining payload fields follow the same
structure as commitment requests.

The agent must release resources associated with
the specified commitment_id.

A successful release uses MessageType.ACCEPT and
echoes the acknowledgment identifiers.

The acknowledgment action must be release.

A release request must work even when the Commander
does not know the reservation_id.

## 14. Idempotency Requirements

Agents must implement the following protections:

- Repeated commitment requests using the same
  commitment_id must not reserve resources twice.

- Repeated successful hospital acknowledgments must
  return the original reservation identifier.

- Repeated release requests must remain harmless.

- A release request for an unrecognized commitment
  must establish that it cannot subsequently be
  activated by a delayed request for that same ID.

- Delayed commitment requests must not recreate
  previously released commitments.

Agents must protect their local resources against
conflicting commitments.

## 15. Commitment Outcomes

The communication protocol distinguishes:

accepted:
    The agent acknowledged the commitment.

refused:
    The agent explicitly declined the commitment.

released:
    The agent confirmed resource release.

unknown:
    The actual resource state could not be established.

Timeouts and invalid acknowledgments must not be
interpreted as proof that resources are available.

Unknown resource states require explicit recovery
before affected resources can safely be reused.

## 16. Safety and Plan Authorization

The Commander must not confirm an operational plan
unless all required commitments have been accepted
and hospital capacity has been reserved.

Scene safety, patient readiness and route feasibility
must be checked before the corresponding operational
actions are authorized.

The estimated response time is:

    max(extraction_eta, pickup_eta) + transport_eta

This assumes rescue and ambulance travel toward
the pickup location can proceed in parallel.

The estimate is not a guarantee of execution time.

## 17. Dashboard Integration

The Commander exposes a JSON-compatible snapshot
containing:

- commander
- agents
- incidents
- proposals
- plans
- commitments
- tasks
- events
- latest_sequence

Trace events include ordered sequence numbers,
timestamps and relevant coordination identifiers.

The EventTrace supports incremental retrieval using
after_sequence.

The current snapshot is an internal Python interface.
HTTP endpoints will be introduced during API integration.

## 18. Implementation Status

Implemented and tested:

- Asynchronous message routing
- Message correlation and validation
- Communication timeout handling
- Proposal validation and storage
- Concurrent proposal negotiation
- Route candidate collection
- Individual commitment acknowledgments
- Individual resource-release exchanges
- Communication integration with mock agents

Pending:

- Intelligent candidate ranking
- Automatic bundle confirmation
- Stored commitment-state updates
- Automatic rollback and resource quarantine
- Unsolicited operational updates
- Dynamic replanning
- FastAPI endpoints
- Integration with operational agents and dashboard

Idempotency and resource protection are requirements
for operational agents. Current tests verify these
behaviors using mock implementations.

This version clarifies the communication conventions
and supersedes earlier provisional descriptions of
proposal, commitment and release message formats.

The system is an academic simulation and is not
intended for real emergency dispatch.


---

# Version 0.3 - Intelligent Decision-Making

## 1. Commander Entry Point

The initial response coordination workflow is available through:

    result = await commander.coordinate_patient(
        case_id,
        patient_id,
    )

The result is a DecisionResult with one of three statuses:

- confirmed
- blocked
- recovery_required

Confirmation secures the required resource commitments.
It does not authorize physical execution.

## 2. Decision-Making Architecture

The Commander uses:

- Concurrent Contract Net negotiation
- Compatible proposal combination generation
- Hard-constraint validation
- Utility-based plan ranking
- Automatic commitment management
- Bundle confirmation and compensating rollback

## 3. Mandatory Constraints

A candidate must satisfy:

- Safe patient location
- Rescue readiness
- Vehicle availability and capacity
- Hospital suitability and capacity
- Route feasibility
- Compatible vehicle and hospital identifiers
- Valid route endpoints
- Registered and eligible agents
- Consistent proposal identities
- Matching case, patient and conversation identifiers

## 4. Utility Function

Estimated total response time:

    ETA = max(extraction_eta, pickup_eta) + transport_eta

Utility:

    U = 1 / (1 + ETA)

The Commander prefers the feasible candidate with the
lowest estimated response time.

Equal scores use deterministic identifier-based
tie-breaking.

This optimizes initial coordination for an individual
patient among the available candidates.

## 5. Commitment Order

The Commander requests commitments in this order:

1. Hospital
2. Rescue team
3. Emergency vehicle
4. Road traffic agent

Hospital capacity is secured first.

The Commander must receive all four acceptances and a
valid hospital reservation identifier before confirmation.

## 6. Failure Recovery

If any commitment fails:

- Reject the attempted plan.
- Release all possibly held resources.
- Preserve uncertainty when release is not confirmed.
- Attempt the next eligible candidate only after recovery.

Unknown commitment outcomes are represented internally
using the failed commitment status.

A failed commitment must not be interpreted as a free resource.

## 7. Resource Protection

Rescue teams and emergency vehicles are treated as
exclusive resources by the Commander.

Hospitals and road agents may support multiple commitments,
subject to their independent resource constraints.

Agents must implement idempotent commitment and release
operations using the commitment identifier.

## 8. Concurrency

Initial patient coordination is serialized within one
DecisionEngine instance.

Proposal requests to independent agents remain concurrent.

A patient cannot have multiple confirmed response plans.

## 9. Event Tracing

Relevant decision events include:

- plan_selected
- plan_rejected
- plan_confirmed
- plan_invalidated
- commitment_updated
- failure

The trace records selected plan identifiers, utility scores,
estimated response times and relevant rejection reasons.

## 10. Current Limitations

Phase 5 implements initial response planning.

Physical task execution, unsolicited operational updates,
dynamic replanning and HTTP API integration remain pending.

Operational state is maintained in memory.

Automated verification currently uses mock operational agents.

The system is intended exclusively for academic simulation.

---

# Version 0.4 - Dynamic Replanning

## Operational Update Interface

Operational agents submit unsolicited STATUS_UPDATE
messages through:

    results = await commander.process_update(message)

Messages must originate from registered agents with
matching identities, agent types and task types.

Supported payload actions:

- road_closed: origin, destination
- road_opened: origin, destination
- hazard_changed: hazard_status, safe_zones
- reservation_revoked: reservation_id
- agent_status: status

Road segments are directed edges.

Hospital reservation revocation must identify the
original case, patient and conversation.

Exact duplicate messages are ignored.
Conflicting duplicate message identifiers are rejected.

## Automatic Replanning

The Commander assesses confirmed response plans
after accepting an operational update.

When an initial response plan becomes invalid:

1. Invalidate the existing plan.
2. Recover all potentially held resources.
3. Block replacement if resource recovery is uncertain.
4. Request fresh proposals.
5. Evaluate mandatory constraints.
6. Rank eligible response plans.
7. Secure the required commitments.

Known road closures remain enforced during replacement
plan selection and bundle confirmation.

## Explicit Recovery Interface

    result = await commander.replan_patient(
        case_id,
        patient_id,
    )

This interface supports retrying recovery after a
failed release or renewed environmental clearance.

Replanning outcomes:

- unchanged
- replanned
- blocked
- recovery_required
- manual_required

## Replanning Metrics

The system records:

- Original and replacement plan identifiers
- Replanning outcome
- Rejection or recovery reason
- Elapsed real processing time
- Attempted replacement plan identifiers
- Unresolved resource commitments

Relevant trace events:

- replanning_started
- plan_invalidated
- replanning_completed
- replanning_failed

## Concurrency and Limitations

Initial planning, operational update processing and
replanning use a shared DecisionEngine lock.

Agents must submit operational updates outside their
current handle_message exchange to avoid lock reentry.

Updates are processed in arrival order and stored in
memory. Transport-level authentication, durable event
storage and out-of-order event reconciliation are not
implemented.

Automatic replanning is limited to initial response
plans before patient extraction. In-progress patient
custody and transport recovery require separate handling.

The system remains an academic simulation.

---

# Version 0.5 - Rescue Execution Updates

Rescue agents report lifecycle changes as unsolicited `STATUS_UPDATE`
messages to the Commander using the shared `AgentMessage` model, task
`patient_extraction`, and payload action `rescue_progress`.

Required payload fields:

- `commitment_id` and `plan_id` for the accepted rescue assignment
- `phase`: `accepted`, `in_progress`, `completed`, or `failed`
- `progress`: finite percentage from 0 to 100
- `scene_is_safe` and `access_requirements_met`
- `patient_ready_for_transport`
- `reason` (null except for a failure)

Acceptance begins at 0 percent. Progress increases monotonically. Completion
requires 100 percent and a safe, accessible scene; it records patient
extraction and the reported transport readiness. A failure requires a reason,
records a failure event, marks the rescue agent failed, and runs the existing
replanning and resource-recovery workflow. Updates are correlated to the
selected rescue agent, case, patient, conversation, plan, and accepted
commitment. Agents queue updates and deliver them with `flush_updates()`
outside their message handler and outside the Commander operation that
created them.

The API environment snapshot includes the latest rescue progress by
commitment. The Streamlit dashboard shows rescue progress separately from
assignments and offers trace views for messages and replanning events.

Execution reports are accepted while the team still holds the commitment,
including after the plan was invalidated and the team refused release because
it was mid-extraction. Progress and completion are rejected while the patient
location is not safe. A completed extraction frees the team for another
patient while the commitment stays in the plan history. A failed team returns
with `restore_service()` after its commitment has been released.
