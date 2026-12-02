import json
from uuid import uuid4

import pytest

from common.enums import AgentStatus, AgentType, HazardStatus, MessageType, TaskStatus, TaskType
from common.messages import AgentMessage
from common.models import (
    HospitalProposal,
    Incident,
    Patient,
    RescueProposal,
    ResponsePlan,
    RouteProposal,
    VehicleProposal,
)
from commander.core import Commander
from commander.proposals import ProposalCollector
from commander.trace import EventType

from agents.emergency_vehicle import TransportPhase, create_ambulance_fleet
from agents.road_traffic import RoadTrafficAgent, build_default_network
from tests.test_communication_integration import IntegratedMockAgent

CASE, PATIENT, CONV = "CASE-001", "PAT-001", "CONV-001"
S1, S2 = "STATION-AMB-01", "STATION-AMB-02"
A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


# ==================================================
# Helpers
# ==================================================

def route_request(agent, *, vehicle="AMB-01", vehicle_location=S1, hospital="HOSP-01",
                  hospital_location=H1, pickup=A, conversation_id=CONV, **overrides):
    payload = {"patient_priority": "critical", "pickup_location": pickup,
               "vehicle_id": vehicle, "vehicle_location": vehicle_location,
               "hospital_id": hospital, "hospital_location": hospital_location}
    payload.update(overrides)
    payload = {k: v for k, v in payload.items() if v is not None}
    return AgentMessage(
        conversation_id=conversation_id, case_id=CASE, patient_id=PATIENT,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.ROAD_TRAFFIC, recipient_id=agent.agent_id,
        message_type=MessageType.REQUEST_FOR_PROPOSALS, task=TaskType.ROUTE_PLANNING,
        payload=payload)


async def propose(agent, **kwargs):
    request = route_request(agent, **kwargs)
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.PROPOSE, reply.payload
    return RouteProposal.model_validate(reply.payload["proposal"]), reply, request


def plan_with(route: RouteProposal, *, vehicle_location=S1, hospital_location=H1):
    shared = dict(case_id=route.case_id, patient_id=route.patient_id,
                  conversation_id=route.conversation_id)
    return ResponsePlan(
        **shared,
        rescue=RescueProposal(**shared, agent_id="RES-01", ready=True, extraction_eta=10),
        vehicle=VehicleProposal(**shared, agent_id=route.vehicle_id, available=True,
                                location=vehicle_location, capacity=1),
        route=route,
        hospital=HospitalProposal(**shared, agent_id=route.hospital_id, available_beds=2,
                                  suitable=True, location=hospital_location),
    )


def commit_message(agent, plan, *, commitment_id=None, proposal_id=None, action="commit"):
    return AgentMessage(
        conversation_id=plan.conversation_id, case_id=plan.case_id, patient_id=plan.patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.ROAD_TRAFFIC, recipient_id=agent.agent_id,
        message_type=MessageType.ACCEPT if action == "commit" else MessageType.INFORM,
        task=TaskType.ROUTE_PLANNING,
        payload={"action": action, "commitment_id": commitment_id or str(uuid4()),
                 "plan_id": str(plan.plan_id),
                 "proposal_id": proposal_id or str(plan.route.proposal_id),
                 "reservation_id": None, "plan": plan.model_dump(mode="json")})


def release_of(message):
    return message.model_copy(update={
        "message_id": uuid4(), "message_type": MessageType.INFORM,
        "payload": {**message.payload, "action": "release"}})


# ==================================================
# Route proposals
# ==================================================

@pytest.mark.asyncio
async def test_route_proposal_matches_request_exactly():
    agent = RoadTrafficAgent()
    route, reply, request = await propose(agent)
    assert agent.agent_id == "ROAD-01" and agent.agent_type == AgentType.ROAD_TRAFFIC
    assert reply.in_reply_to == request.message_id
    assert (route.case_id, route.patient_id, route.conversation_id, route.agent_id) == (
        CASE, PATIENT, CONV, "ROAD-01")
    assert (route.vehicle_id, route.hospital_id) == ("AMB-01", "HOSP-01")
    assert route.pickup_route == [S1, A] and route.pickup_eta == 4.0
    assert route.transport_route == [A, C, H1] and route.transport_eta == 9.0
    assert route.feasible
    assert reply.eta == 13.0 and reply.payload["total_eta"] == 13.0


@pytest.mark.asyncio
async def test_all_four_vehicle_hospital_pairs():
    agent = RoadTrafficAgent()
    expected = {("AMB-01", "HOSP-01"): (4, 9), ("AMB-01", "HOSP-02"): (4, 8),
                ("AMB-02", "HOSP-01"): (8, 9), ("AMB-02", "HOSP-02"): (8, 8)}
    for (vehicle, hospital), (pickup_eta, transport_eta) in expected.items():
        route, _, _ = await propose(
            agent, vehicle=vehicle, vehicle_location=S1 if vehicle == "AMB-01" else S2,
            hospital=hospital, hospital_location=H1 if hospital == "HOSP-01" else H2)
        assert (route.pickup_eta, route.transport_eta) == (pickup_eta, transport_eta)
        assert route.pickup_route[0] == (S1 if vehicle == "AMB-01" else S2)
        assert route.pickup_route[-1] == A == route.transport_route[0]
        assert route.transport_route[-1] == (H1 if hospital == "HOSP-01" else H2)


@pytest.mark.asyncio
async def test_proposal_passes_commander_proposal_validation():
    commander = Commander()
    road = RoadTrafficAgent()
    commander.register_agent(road)
    commander.add_incident(Incident(case_id=CASE, description="Collapse", location=A,
                                    patients=[Patient(patient_id=PATIENT, priority="critical",
                                                      location=A)]))
    collector = ProposalCollector(commander.router, commander.state, commander.trace)
    request = route_request(road)
    proposal = await collector.request_proposal(request)
    assert isinstance(proposal, RouteProposal)
    assert commander.state.get_proposal(proposal.proposal_id) == proposal
    assert commander.trace.list_events(event_type=EventType.PROPOSAL_RECEIVED)


@pytest.mark.asyncio
@pytest.mark.parametrize("override, reason", [
    ({"vehicle_location": "NOWHERE"}, "Unknown location(s): vehicle_location=NOWHERE"),
    ({"pickup": "ZONE-Z"}, "Unknown location(s): pickup_location=ZONE-Z"),
    ({"hospital_location": "MARS"}, "Unknown location(s): hospital_location=MARS"),
    ({"vehicle": None}, "Missing or invalid vehicle_id"),
    ({"hospital_location": " "}, "Missing or invalid hospital_location"),
])
async def test_invalid_route_requests_are_refused(override, reason):
    agent = RoadTrafficAgent()
    reply = await agent.handle_message(route_request(agent, **override))
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["reason"] == reason


@pytest.mark.asyncio
async def test_unreachable_destination_is_refused_with_reason():
    agent = RoadTrafficAgent()
    agent.network.close_road(S1, A)
    agent.network.close_road(S1, B)
    reply = await agent.handle_message(route_request(agent))
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["reason"] == f"No feasible route: No open route from {S1} to {A}"

    for a, b in [(B, H1), (C, H1), (H2, H1)]:
        agent.network.close_road(a, b)
    reply = await agent.handle_message(route_request(agent, vehicle="AMB-02",
                                                     vehicle_location=S2))
    assert reply.message_type == MessageType.REFUSE
    assert f"No open route from {A} to {H1}" in reply.payload["reason"]


@pytest.mark.asyncio
async def test_proposals_avoid_closed_roads():
    agent = RoadTrafficAgent()
    agent.network.close_road(S1, A)
    agent.network.close_road(A, C)
    route, _, _ = await propose(agent)
    assert route.pickup_route == [S1, B, A] and route.pickup_eta == 6.0
    assert route.transport_route == [A, B, H1] and route.transport_eta == 10.0
    segments = set(zip(route.pickup_route, route.pickup_route[1:])) | set(
        zip(route.transport_route, route.transport_route[1:]))
    assert not segments & agent.network.closed_segments


@pytest.mark.asyncio
async def test_wrong_task_unavailable_agent_and_missing_patient_are_refused():
    agent = RoadTrafficAgent()
    reply = await agent.handle_message(
        route_request(agent).model_copy(update={"task": TaskType.PATIENT_TRANSPORT}))
    assert reply.message_type == MessageType.REFUSE
    reply = await agent.handle_message(
        route_request(agent).model_copy(update={"patient_id": None}))
    assert reply.message_type == MessageType.REFUSE
    agent.status = AgentStatus.FAILED
    assert (await agent.handle_message(route_request(agent))).message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_wrong_recipient_is_rejected():
    agent = RoadTrafficAgent()
    with pytest.raises(ValueError):
        await agent.handle_message(route_request(agent).model_copy(
            update={"recipient_id": "ROAD-02"}))


# ==================================================
# Commitments
# ==================================================

@pytest.mark.asyncio
async def test_valid_commitment_is_accepted():
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    message = commit_message(agent, plan_with(route))
    reply = await agent.handle_message(message)
    assert reply.message_type == MessageType.ACCEPT
    assert {k: reply.payload[k] for k in ("action", "commitment_id", "plan_id", "proposal_id")} \
        == {k: message.payload[k] for k in ("action", "commitment_id", "plan_id", "proposal_id")}
    assert agent.committed_routes[message.payload["commitment_id"]] == route


@pytest.mark.asyncio
async def test_road_agent_holds_multiple_commitments():
    agent = RoadTrafficAgent()
    first, _, _ = await propose(agent)
    second, _, _ = await propose(agent, vehicle="AMB-02", vehicle_location=S2,
                                 hospital="HOSP-02", hospital_location=H2,
                                 conversation_id="CONV-002")
    for route, kwargs in ((first, {}), (second, {"vehicle_location": S2,
                                                  "hospital_location": H2})):
        reply = await agent.handle_message(commit_message(agent, plan_with(route, **kwargs)))
        assert reply.message_type == MessageType.ACCEPT
    assert len(agent.ledger) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["unknown_proposal", "tampered_route", "tampered_eta",
                                     "closed_after_proposal", "unavailable_after_proposal",
                                     "travel_time_changed", "vehicle_mismatch",
                                     "hospital_location_mismatch", "missing_plan",
                                     "other_road_agent"])
async def test_invalid_or_outdated_commitments_are_refused(problem):
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    plan_kwargs, msg_kwargs = {}, {}
    if problem == "unknown_proposal":
        msg_kwargs["proposal_id"] = str(uuid4())
    elif problem == "tampered_route":
        route = route.model_copy(update={"transport_route": [A, B, H1]})
    elif problem == "tampered_eta":
        route = route.model_copy(update={"pickup_eta": 1.0})
    elif problem == "closed_after_proposal":
        agent.network.close_road(C, H1)
    elif problem == "unavailable_after_proposal":
        agent.network.set_available(S1, A, False)
    elif problem == "travel_time_changed":
        agent.network.set_travel_time(A, C, 6)
    elif problem == "vehicle_mismatch":
        plan_kwargs["vehicle_location"] = S2
    elif problem == "hospital_location_mismatch":
        plan_kwargs["hospital_location"] = H2
    elif problem == "other_road_agent":
        route = route.model_copy(update={"agent_id": "ROAD-02"})
    message = commit_message(agent, plan_with(route, **plan_kwargs), **msg_kwargs)
    if problem == "missing_plan":
        message.payload.pop("plan")
    reply = await agent.handle_message(message)
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["commitment_id"] == message.payload["commitment_id"]
    assert reply.payload["reason"]
    assert len(agent.ledger) == 0


@pytest.mark.asyncio
async def test_closure_reason_is_reported():
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    agent.network.close_road(C, H1)
    reply = await agent.handle_message(commit_message(agent, plan_with(route)))
    assert reply.payload["reason"] == (
        f"Commitment rejected: transport route no longer feasible: road_closed:{C}->{H1}")


@pytest.mark.asyncio
async def test_duplicate_commit_and_release_are_idempotent():
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    commit = commit_message(agent, plan_with(route))
    for _ in range(2):
        reply = await agent.handle_message(commit.model_copy(update={"message_id": uuid4()}))
        assert reply.message_type == MessageType.ACCEPT
    assert len(agent.ledger) == 1

    release = release_of(commit)
    for _ in range(2):
        reply = await agent.handle_message(release)
        assert reply.message_type == MessageType.ACCEPT and reply.payload["action"] == "release"
    assert len(agent.ledger) == 0 and agent.committed_routes == {}

    # A delayed commit cannot reactivate the released commitment.
    late = await agent.handle_message(commit.model_copy(update={"message_id": uuid4()}))
    assert late.message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_release_of_unknown_commitment_blocks_delayed_commit():
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    commit = commit_message(agent, plan_with(route))
    assert (await agent.handle_message(release_of(commit))).message_type == MessageType.ACCEPT
    assert (await agent.handle_message(commit)).message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_conflicting_commitment_id_is_refused():
    agent = RoadTrafficAgent()
    first, _, _ = await propose(agent)
    second, _, _ = await propose(agent, conversation_id="CONV-002")
    cid = str(uuid4())
    assert (await agent.handle_message(commit_message(agent, plan_with(first),
                                                      commitment_id=cid))).message_type \
        == MessageType.ACCEPT
    reply = await agent.handle_message(commit_message(agent, plan_with(second), commitment_id=cid))
    assert reply.message_type == MessageType.REFUSE
    assert len(agent.ledger) == 1


@pytest.mark.asyncio
async def test_unsupported_action_is_refused():
    agent = RoadTrafficAgent()
    route, _, _ = await propose(agent)
    message = commit_message(agent, plan_with(route))
    inform = message.model_copy(update={"message_type": MessageType.INFORM})
    assert (await agent.handle_message(inform)).message_type == MessageType.REFUSE
    json.dumps(agent.snapshot())


# ==================================================
# Integration: real ROAD-01 with both real ambulances
# ==================================================

def real_environment():
    commander = Commander()
    road = RoadTrafficAgent()
    fleet = create_ambulance_fleet(update_sink=commander.process_update)
    fleet.register_with(commander)
    commander.register_agent(road)
    for agent_id, agent_type in [("RES-01", AgentType.RESCUE),
                                 ("HOSP-01", AgentType.HOSPITAL),
                                 ("HOSP-02", AgentType.HOSPITAL)]:
        commander.register_agent(IntegratedMockAgent(agent_id, agent_type))
    commander.add_incident(Incident(
        case_id=CASE, description="Building collapse", location=A,
        patients=[Patient(patient_id=PATIENT, priority="critical", location=A)]))
    commander.update_hazard(CASE, HazardStatus.SAFE, [A])
    return commander, road, fleet


@pytest.mark.asyncio
async def test_road_agent_registers_with_commander():
    commander, road, fleet = real_environment()
    assert commander.registry.get("ROAD-01") is road
    assert {a["agent_id"] for a in commander.registry.snapshot()} >= {
        "ROAD-01", "AMB-01", "AMB-02"}


@pytest.mark.asyncio
async def test_commander_confirms_plan_with_real_road_and_ambulances():
    commander, road, fleet = real_environment()
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed, result.reason

    # Route proposals were requested for all 2 x 2 vehicle-hospital pairs.
    routes = [p for p in commander.state.list_proposals() if isinstance(p, RouteProposal)]
    assert {(r.vehicle_id, r.hospital_id) for r in routes} == {
        ("AMB-01", "HOSP-01"), ("AMB-01", "HOSP-02"),
        ("AMB-02", "HOSP-01"), ("AMB-02", "HOSP-02")}

    # Mock rescue extraction ETA is 10, so both ambulances tie at
    # max(10, pickup) + 8 = 18 with HOSP-02; ties break on vehicle ID.
    plan = result.plan
    assert (plan.vehicle.agent_id, plan.hospital.agent_id) == ("AMB-01", "HOSP-02")
    assert plan.route.pickup_route == [S1, A]
    assert plan.route.transport_route == [A, C, H2]
    assert plan.estimated_total_eta == 18.0

    assert commander.state.has_full_commitment_bundle(plan.plan_id)
    assert road.committed_routes and list(road.committed_routes.values())[0] == plan.route
    ambulance = fleet.get("AMB-01")
    assert ambulance.phase == TransportPhase.ASSIGNED
    assert ambulance.mission.pickup_route == plan.route.pickup_route
    assert ambulance.mission.transport_route == plan.route.transport_route
    assert fleet.get("AMB-02").phase == TransportPhase.AVAILABLE
    json.dumps(commander.snapshot())
    json.dumps(road.snapshot())


@pytest.mark.asyncio
async def test_isolated_station_makes_commander_use_other_ambulance():
    commander, road, fleet = real_environment()
    road.network.close_road(S1, A)
    road.network.close_road(S1, B)
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    assert result.plan.vehicle.agent_id == "AMB-02"
    assert result.plan.route.pickup_route == [S2, C, A]
    refusals = commander.trace.list_events(event_type=EventType.PROPOSAL_REJECTED)
    assert any("No feasible route" in e.description for e in refusals)


@pytest.mark.asyncio
async def test_closed_road_changes_selected_transport_route():
    commander, road, fleet = real_environment()
    road.network.close_road(A, C)
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    # ZONE-A -> HOSP-02 direct (9) now beats ZONE-A -> ZONE-B -> HOSP-01 (10).
    assert result.plan.route.transport_route == [A, H2]
    assert result.plan.estimated_total_eta == 19.0


@pytest.mark.asyncio
async def test_no_open_route_blocks_and_releases_everything():
    commander, road, fleet = real_environment()
    for a, b in [(B, A), (C, A), (S1, A), (H2, A)]:
        road.network.close_road(a, b)           # nobody can reach the patient
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert result.reason == "No feasible transportation route"
    assert all(a.phase == TransportPhase.AVAILABLE for a in fleet)
    assert len(road.ledger) == 0


@pytest.mark.asyncio
async def test_route_outdated_before_commit_is_refused_and_commander_falls_back():
    commander, road, fleet = real_environment()

    # Close ZONE-C -> HOSP-02 while the Commander is securing the hospital bed,
    # i.e. after routes were proposed but before the road commitment.
    hospital = commander.registry.get("HOSP-02")
    original = hospital.handle_message

    async def close_on_commit(message):
        if message.payload.get("action") == "commit":
            road.network.close_road(C, H2)
        return await original(message)

    hospital.handle_message = close_on_commit
    result = await commander.coordinate_patient(CASE, PATIENT)

    assert result.confirmed
    assert len(result.attempted_plan_ids) >= 2
    first = commander.state.get_plan(result.attempted_plan_ids[0])
    assert first.status == TaskStatus.FAILED
    assert (C, H2) in set(zip(first.route.transport_route, first.route.transport_route[1:]))
    assert all(c.status in {"released", "refused"}
               for c in commander.state.list_commitments(first.plan_id))
    road_refusal = next(c for c in commander.state.list_commitments(first.plan_id)
                        if c.agent_id == "ROAD-01")
    assert road_refusal.status == "refused"

    # The confirmed replacement does not use the closed segment.
    final = result.plan.route
    used = set(zip(final.pickup_route, final.pickup_route[1:])) | set(
        zip(final.transport_route, final.transport_route[1:]))
    assert (C, H2) not in used
    assert len(road.ledger) == 1
    assert sum(a.phase == TransportPhase.ASSIGNED for a in fleet) == 1


@pytest.mark.asyncio
async def test_two_patients_get_both_real_ambulances():
    commander, road, fleet = real_environment()
    commander.register_agent(IntegratedMockAgent("RES-02", AgentType.RESCUE))
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high",
                                              location=A))
    first = await commander.coordinate_patient(CASE, PATIENT)
    second = await commander.coordinate_patient(CASE, "PAT-002")
    assert first.confirmed and second.confirmed
    assert {first.plan.vehicle.agent_id, second.plan.vehicle.agent_id} == {"AMB-01", "AMB-02"}
    assert second.plan.route.pickup_route == [S2, C, A]
    assert len(road.ledger) == 2          # roads are not exclusive
