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
from commander.trace import EventType

from agents.emergency_vehicle import (
    AmbulanceFleet,
    EmergencyVehicleAgent,
    InvalidTransitionError,
    TransportPhase,
    create_ambulance_fleet,
)
from agents.locations import DEFAULT_LOCATIONS, LocationConfig
from tests.test_communication_integration import IntegratedMockAgent

CASE = "CASE-001"
PATIENT = "PAT-001"
CONV = "CONV-001"


# ==================================================
# Helpers
# ==================================================

def rfp(agent, *, task=TaskType.PATIENT_TRANSPORT, patient_id=PATIENT, conversation_id=CONV):
    return AgentMessage(
        conversation_id=conversation_id, case_id=CASE, patient_id=patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.EMERGENCY_VEHICLE, recipient_id=agent.agent_id,
        message_type=MessageType.REQUEST_FOR_PROPOSALS, task=task,
        payload={"patient_priority": "critical", "pickup_location": "ZONE-A"},
    )


async def propose(agent, **kwargs):
    reply = await agent.handle_message(rfp(agent, **kwargs))
    assert reply.message_type == MessageType.PROPOSE
    return VehicleProposal.model_validate(reply.payload["proposal"]), reply


def plan_for(vehicle: VehicleProposal, *, pickup="ZONE-A", hospital="HOSP-01",
             hospital_location="LOCATION-HOSP-01", pickup_route=None):
    shared = dict(case_id=vehicle.case_id, patient_id=vehicle.patient_id,
                  conversation_id=vehicle.conversation_id)
    return ResponsePlan(
        **shared,
        rescue=RescueProposal(**shared, agent_id="RES-01", ready=True, extraction_eta=10),
        vehicle=vehicle,
        route=RouteProposal(
            **shared, agent_id="ROAD-01", vehicle_id=vehicle.agent_id, hospital_id=hospital,
            pickup_route=pickup_route or [vehicle.location, pickup],
            transport_route=[pickup, hospital_location],
            pickup_eta=6, transport_eta=8),
        hospital=HospitalProposal(**shared, agent_id=hospital, available_beds=2,
                                  suitable=True, location=hospital_location),
    )


def commitment_message(agent, plan, *, action="commit", commitment_id=None, proposal_id=None):
    return AgentMessage(
        conversation_id=plan.conversation_id, case_id=plan.case_id, patient_id=plan.patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.EMERGENCY_VEHICLE, recipient_id=agent.agent_id,
        message_type=MessageType.ACCEPT if action == "commit" else MessageType.INFORM,
        task=TaskType.PATIENT_TRANSPORT,
        payload={
            "action": action,
            "commitment_id": commitment_id or str(uuid4()),
            "plan_id": str(plan.plan_id),
            "proposal_id": proposal_id or str(plan.vehicle.proposal_id),
            "reservation_id": None,
            "plan": plan.model_dump(mode="json"),
        },
    )


def ack_fields(reply):
    return {k: reply.payload[k] for k in ("action", "commitment_id", "plan_id", "proposal_id")}


async def committed_ambulance(agent_id="AMB-01"):
    agent = EmergencyVehicleAgent(agent_id, f"STATION-{agent_id}")
    vehicle, _ = await propose(agent)
    plan = plan_for(vehicle)
    request = commitment_message(agent, plan)
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.ACCEPT
    return agent, plan, request


def release_of(request):
    payload = {**request.payload, "action": "release"}
    return request.model_copy(update={
        "message_id": uuid4(), "message_type": MessageType.INFORM, "payload": payload})


# ==================================================
# Location configuration
# ==================================================

def test_default_locations_match_mock_names():
    assert DEFAULT_LOCATIONS.station_for("AMB-01") == "STATION-AMB-01"
    assert DEFAULT_LOCATIONS.station_for("AMB-02") == "STATION-AMB-02"
    assert DEFAULT_LOCATIONS.hospital_location("HOSP-01") == "LOCATION-HOSP-01"
    assert DEFAULT_LOCATIONS.hospital_location("HOSP-02") == "LOCATION-HOSP-02"
    assert "ZONE-A" in DEFAULT_LOCATIONS.zones
    with pytest.raises(KeyError):
        DEFAULT_LOCATIONS.station_for("AMB-03")


def test_location_config_is_validated_and_immutable():
    with pytest.raises(ValueError):
        LocationConfig(stations={"AMB-01": "X"}, hospitals={"HOSP-01": "X"})
    with pytest.raises(ValueError):
        LocationConfig(stations={"AMB-01": " "}, hospitals={})
    with pytest.raises(TypeError):
        DEFAULT_LOCATIONS.stations["AMB-03"] = "S"


# ==================================================
# Fleet
# ==================================================

def test_fleet_has_exactly_two_independent_ambulances():
    fleet = create_ambulance_fleet()
    assert len(fleet) == 2
    a, b = fleet.agents
    assert (a.agent_id, b.agent_id) == ("AMB-01", "AMB-02")
    assert (a.location, b.location) == ("STATION-AMB-01", "STATION-AMB-02")
    assert a is not b and a.ledger is not b.ledger
    assert all(x.agent_type == AgentType.EMERGENCY_VEHICLE for x in fleet)


def test_fleet_size_and_uniqueness_enforced():
    one = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    with pytest.raises(ValueError):
        AmbulanceFleet([one])
    with pytest.raises(ValueError):
        AmbulanceFleet([one, one])
    with pytest.raises(ValueError):
        AmbulanceFleet([one, EmergencyVehicleAgent("AMB-01", "S2")])
    with pytest.raises(ValueError):
        AmbulanceFleet([one, *create_ambulance_fleet().agents])
    three = LocationConfig(stations={"A": "S1", "B": "S2", "C": "S3"}, hospitals={})
    with pytest.raises(ValueError):
        create_ambulance_fleet(three)


def test_custom_locations_are_used():
    config = LocationConfig(stations={"AMB-01": "DEPOT-N", "AMB-02": "DEPOT-S"},
                            hospitals={"HOSP-01": "GENERAL"}, zones=("Z1",))
    fleet = create_ambulance_fleet(config)
    assert [a.location for a in fleet] == ["DEPOT-N", "DEPOT-S"]


def test_fleet_registers_each_ambulance_with_commander():
    commander = Commander()
    fleet = create_ambulance_fleet()
    fleet.register_with(commander)
    registered = commander.registry.available_agents(AgentType.EMERGENCY_VEHICLE)
    assert {a.agent_id for a in registered} == {"AMB-01", "AMB-02"}
    with pytest.raises(ValueError):
        create_ambulance_fleet(commander_id="CMD-99").register_with(Commander())


# ==================================================
# Proposals
# ==================================================

@pytest.mark.asyncio
async def test_available_ambulance_proposes_valid_vehicle_proposal():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    request = rfp(agent)
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.PROPOSE
    assert reply.in_reply_to == request.message_id
    assert reply.conversation_id == request.conversation_id and reply.task == request.task
    proposal = VehicleProposal.model_validate(reply.payload["proposal"])
    assert proposal.available and proposal.capacity == 1
    assert proposal.location == "STATION-AMB-01"
    assert (proposal.case_id, proposal.patient_id, proposal.conversation_id,
            proposal.agent_id) == (CASE, PATIENT, CONV, "AMB-01")
    assert reply.capacity == proposal.capacity
    assert reply.agent == AgentType.EMERGENCY_VEHICLE and reply.recipient == AgentType.COMMANDER


@pytest.mark.asyncio
async def test_wrong_task_and_missing_patient_are_refused():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    reply = await agent.handle_message(rfp(agent, task=TaskType.ROUTE_PLANNING))
    assert reply.message_type == MessageType.REFUSE
    reply = await agent.handle_message(rfp(agent, patient_id=None))
    assert reply.message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_wrong_recipient_is_rejected():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    message = rfp(agent).model_copy(update={"recipient_id": "AMB-02"})
    with pytest.raises(ValueError):
        await agent.handle_message(message)


@pytest.mark.asyncio
async def test_committed_or_failed_ambulance_proposes_unavailable():
    agent, _, _ = await committed_ambulance()
    proposal, reply = await propose(agent, conversation_id="CONV-002")
    assert not proposal.available and proposal.capacity == 0 and reply.capacity == 0

    other = EmergencyVehicleAgent("AMB-02", "STATION-AMB-02")
    other.status = AgentStatus.FAILED
    proposal, _ = await propose(other)
    assert not proposal.available


# ==================================================
# Commitments and releases
# ==================================================

@pytest.mark.asyncio
async def test_commit_accepts_and_echoes_identifiers():
    agent, plan, request = await committed_ambulance()
    assert agent.phase == TransportPhase.ASSIGNED
    assert agent.mission.plan_id == str(plan.plan_id)
    assert agent.mission.pickup_location == "ZONE-A"
    assert agent.mission.hospital_location == "LOCATION-HOSP-01"
    assert agent.status == AgentStatus.AVAILABLE          # no registry mutation
    assert agent.outbox == []                             # still AVAILABLE in registry


@pytest.mark.asyncio
async def test_repeated_commit_is_idempotent():
    agent, plan, request = await committed_ambulance()
    again = request.model_copy(update={"message_id": uuid4()})
    reply = await agent.handle_message(again)
    assert reply.message_type == MessageType.ACCEPT
    assert ack_fields(reply) == ack_fields(again)
    assert len(agent.ledger) == 1 and len(agent.history) == 1


@pytest.mark.asyncio
async def test_second_commitment_is_refused_without_reserving():
    agent, plan, _ = await committed_ambulance()
    reply = await agent.handle_message(commitment_message(agent, plan))
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["reason"]
    assert len(agent.ledger) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["unknown_proposal", "other_vehicle", "moved", "bad_route",
                                    "missing_plan", "unavailable_proposal"])
async def test_invalid_commitments_are_refused(tamper):
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    vehicle, _ = await propose(agent)
    plan = plan_for(vehicle)
    kwargs = {}
    if tamper == "unknown_proposal":
        kwargs["proposal_id"] = str(uuid4())
    elif tamper == "other_vehicle":
        plan = plan_for(vehicle.model_copy(update={"agent_id": "AMB-02"}))
    elif tamper == "moved":
        agent.location = "ZONE-B"
    elif tamper == "bad_route":
        plan = plan_for(vehicle, pickup_route=["ELSEWHERE", "ZONE-A"])
    elif tamper == "unavailable_proposal":
        agent.status = AgentStatus.BUSY
        vehicle, _ = await propose(agent, conversation_id="CONV-X")
        agent.status = AgentStatus.AVAILABLE
        plan = plan_for(vehicle)
    request = commitment_message(agent, plan, **kwargs)
    if tamper == "missing_plan":
        request.payload.pop("plan")
    reply = await agent.handle_message(request)
    assert reply.message_type == MessageType.REFUSE
    assert reply.payload["commitment_id"] == request.payload["commitment_id"]
    assert len(agent.ledger) == 0 and agent.phase == TransportPhase.AVAILABLE


@pytest.mark.asyncio
async def test_commit_refused_when_registry_status_not_available():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    vehicle, _ = await propose(agent)
    agent.status = AgentStatus.FAILED
    reply = await agent.handle_message(commitment_message(agent, plan_for(vehicle)))
    assert reply.message_type == MessageType.REFUSE


@pytest.mark.asyncio
async def test_release_returns_ambulance_and_is_idempotent():
    agent, plan, request = await committed_ambulance()
    release = release_of(request)
    for _ in range(2):
        reply = await agent.handle_message(release)
        assert reply.message_type == MessageType.ACCEPT
        assert reply.payload["action"] == "release"
        assert ack_fields(reply) == ack_fields(release)
    assert agent.phase == TransportPhase.AVAILABLE
    assert agent.is_available_for_assignment
    assert agent.mission_history[-1].outcome == "released"

    # A delayed duplicate commit cannot resurrect the released commitment.
    reply = await agent.handle_message(request.model_copy(update={"message_id": uuid4()}))
    assert reply.message_type == MessageType.REFUSE
    assert len(agent.ledger) == 0


@pytest.mark.asyncio
async def test_release_of_unknown_commitment_blocks_delayed_commit():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    vehicle, _ = await propose(agent)
    commit = commitment_message(agent, plan_for(vehicle))
    reply = await agent.handle_message(release_of(commit))
    assert reply.message_type == MessageType.ACCEPT
    reply = await agent.handle_message(commit)
    assert reply.message_type == MessageType.REFUSE
    assert agent.phase == TransportPhase.AVAILABLE and len(agent.ledger) == 0


@pytest.mark.asyncio
async def test_unsupported_actions_are_refused():
    agent, plan, request = await committed_ambulance()
    inform = request.model_copy(update={"message_id": uuid4(), "message_type": MessageType.INFORM})
    assert (await agent.handle_message(inform)).message_type == MessageType.REFUSE
    other = request.model_copy(update={"message_id": uuid4(),
                                       "payload": {"action": "dispatch"}})
    assert (await agent.handle_message(other)).message_type == MessageType.REFUSE
    assert agent.phase == TransportPhase.ASSIGNED


# ==================================================
# Execution lifecycle
# ==================================================

@pytest.mark.asyncio
async def test_full_transport_lifecycle_and_status_updates():
    agent, plan, request = await committed_ambulance()

    busy = agent.depart(sim_time=1)
    assert agent.phase == TransportPhase.EN_ROUTE_TO_PICKUP
    assert busy.message_type == MessageType.STATUS_UPDATE
    assert busy.payload == {"action": "agent_status", "status": "busy"}
    assert busy.status == AgentStatus.BUSY and busy.in_reply_to is None
    assert busy.recipient == AgentType.COMMANDER and busy.recipient_id == "CMD-01"
    assert busy.task == TaskType.PATIENT_TRANSPORT
    assert busy.case_id == CASE and busy.patient_id == PATIENT

    assert agent.arrive_at_pickup(sim_time=7) is None
    assert agent.location == "ZONE-A"
    with pytest.raises(InvalidTransitionError):
        agent.load_patient(patient_ready_for_transport=False)
    agent.load_patient(patient_ready_for_transport=True, sim_time=10)
    assert agent.mission.patient_on_board

    # The patient's custody cannot be released mid-transport.
    reply = await agent.handle_message(release_of(request))
    assert reply.message_type == MessageType.REFUSE
    assert agent.phase == TransportPhase.TRANSPORTING

    agent.arrive_at_hospital(sim_time=18)
    assert agent.location == "LOCATION-HOSP-01"
    available = agent.complete_handover(sim_time=20)
    assert available.payload["status"] == "available"
    assert agent.phase == TransportPhase.AVAILABLE and agent.mission is None
    mission = agent.mission_history[-1]
    assert mission.outcome == "completed"
    assert (mission.departed_at, mission.arrived_pickup_at, mission.patient_loaded_at,
            mission.arrived_hospital_at, mission.completed_at) == (1, 7, 10, 18, 20)
    assert agent.ledger.closed_reason(request.payload["commitment_id"]) == "completed"
    assert [t.phase for t in agent.history] == [
        TransportPhase.ASSIGNED, TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.AT_PICKUP,
        TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL, TransportPhase.AVAILABLE]

    # A late release of a completed commitment is harmless.
    assert (await agent.handle_message(release_of(request))).message_type == MessageType.ACCEPT
    # Only the two registry changes were queued, in order.
    assert [m.payload["status"] for m in agent.outbox] == ["busy", "available"]
    json.dumps(agent.snapshot())


@pytest.mark.asyncio
async def test_out_of_order_lifecycle_actions_are_rejected():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    for action in (agent.depart, agent.arrive_at_pickup, agent.arrive_at_hospital,
                   agent.complete_handover):
        with pytest.raises(InvalidTransitionError):
            action()
    agent, *_ = await committed_ambulance()
    with pytest.raises(InvalidTransitionError):
        agent.arrive_at_hospital()
    assert agent.phase == TransportPhase.ASSIGNED


@pytest.mark.asyncio
async def test_recall_while_en_route_returns_to_available():
    agent, plan, request = await committed_ambulance()
    agent.depart()
    reply = await agent.handle_message(release_of(request))
    assert reply.message_type == MessageType.ACCEPT
    assert agent.phase == TransportPhase.AVAILABLE
    assert [m.payload["status"] for m in agent.outbox] == ["busy", "available"]


@pytest.mark.asyncio
async def test_out_of_service_and_restore():
    agent = EmergencyVehicleAgent("AMB-01", "STATION-AMB-01")
    with pytest.raises(ValueError):
        agent.mark_out_of_service("Engine failure")       # no case to report against
    assert agent.phase == TransportPhase.AVAILABLE

    failed = agent.mark_out_of_service("Engine failure", case_id=CASE)
    assert failed.payload == {"action": "agent_status", "status": "failed"}
    proposal, _ = await propose(agent)
    assert not proposal.available
    restored = agent.restore_service()
    assert restored.payload["status"] == "available"
    # Registry status is only changed by the Commander applying the updates.
    assert agent.status == AgentStatus.AVAILABLE and agent.is_available_for_assignment


@pytest.mark.asyncio
async def test_failure_with_commitment_waits_for_release():
    agent, plan, request = await committed_ambulance()
    agent.mark_out_of_service("Flat tyre")
    with pytest.raises(InvalidTransitionError):
        agent.restore_service()
    assert (await agent.handle_message(release_of(request))).message_type == MessageType.ACCEPT
    assert agent.phase == TransportPhase.OUT_OF_SERVICE and agent.mission is None
    agent.restore_service()
    assert agent.phase == TransportPhase.AVAILABLE


@pytest.mark.asyncio
async def test_failure_with_patient_on_board_keeps_custody():
    agent, plan, request = await committed_ambulance()
    agent.depart(); agent.arrive_at_pickup(); agent.load_patient(patient_ready_for_transport=True)
    agent.mark_out_of_service("Collision")
    reply = await agent.handle_message(release_of(request))
    assert reply.message_type == MessageType.REFUSE
    assert agent.mission is not None and agent.mission.patient_on_board


@pytest.mark.asyncio
async def test_flush_requires_sink_and_keeps_failed_messages():
    agent, *_ = await committed_ambulance()
    agent.depart()
    with pytest.raises(RuntimeError):
        await agent.flush_updates()

    async def broken(message):
        raise ConnectionError("down")

    agent.update_sink = broken
    with pytest.raises(ConnectionError):
        await agent.flush_updates()
    assert len(agent.outbox) == 1


# ==================================================
# Integration with the real Commander
# ==================================================

def commander_with_fleet():
    commander = Commander()
    fleet = create_ambulance_fleet(update_sink=commander.process_update)
    fleet.register_with(commander)
    for agent_id, agent_type in [("RES-01", AgentType.RESCUE),
                                 ("HOSP-01", AgentType.HOSPITAL),
                                 ("HOSP-02", AgentType.HOSPITAL),
                                 ("ROAD-01", AgentType.ROAD_TRAFFIC)]:
        commander.register_agent(IntegratedMockAgent(agent_id, agent_type))
    commander.add_incident(Incident(
        case_id=CASE, description="Building collapse", location="ZONE-A",
        patients=[Patient(patient_id=PATIENT, priority="critical", location="ZONE-A")]))
    commander.update_hazard(CASE, HazardStatus.SAFE, ["ZONE-A"])
    return commander, fleet


@pytest.mark.asyncio
async def test_commander_confirms_plan_with_real_ambulances():
    commander, fleet = commander_with_fleet()
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    chosen = fleet.get(result.plan.vehicle.agent_id)
    other = next(a for a in fleet if a is not chosen)
    assert chosen.phase == TransportPhase.ASSIGNED
    assert chosen.mission.plan_id == str(result.plan.plan_id)
    assert other.phase == TransportPhase.AVAILABLE and len(other.ledger) == 0
    assert commander.state.has_full_commitment_bundle(result.plan.plan_id)
    json.dumps(commander.snapshot())
    json.dumps(fleet.snapshot())


@pytest.mark.asyncio
async def test_busy_status_update_keeps_confirmed_plan():
    commander, fleet = commander_with_fleet()
    result = await commander.coordinate_patient(CASE, PATIENT)
    chosen = fleet.get(result.plan.vehicle.agent_id)
    chosen.depart()
    assert await fleet.flush_updates() == [[]]          # accepted, no replanning
    assert commander.registry.get(chosen.agent_id).status == AgentStatus.BUSY
    assert commander.replanning.monitor.assess(result.plan.plan_id).is_valid
    assert commander.trace.list_events(event_type=EventType.AGENT_STATUS_CHANGED)


@pytest.mark.asyncio
async def test_ambulance_failure_replans_to_other_ambulance():
    commander, fleet = commander_with_fleet()
    first = await commander.coordinate_patient(CASE, PATIENT)
    failed = fleet.get(first.plan.vehicle.agent_id)
    failed.mark_out_of_service("Engine failure")
    results = await failed.flush_updates()
    (replan,) = results[0]
    assert replan.status == "replanned"
    assert replan.plan.vehicle.agent_id != failed.agent_id
    replacement = fleet.get(replan.plan.vehicle.agent_id)
    assert replacement.phase == TransportPhase.ASSIGNED
    # The failed ambulance was released by the Commander's rollback.
    assert failed.mission is None and len(failed.ledger) == 0
    assert failed.phase == TransportPhase.OUT_OF_SERVICE
    old = commander.state.list_commitments(first.plan.plan_id)
    assert all(c.status in {"released", "refused"} for c in old)


@pytest.mark.asyncio
async def test_second_patient_cannot_take_committed_ambulance():
    commander, fleet = commander_with_fleet()
    # Rescue teams are exclusive too; add spares so only ambulances limit capacity.
    for rescue_id in ("RES-02", "RES-03"):
        commander.register_agent(IntegratedMockAgent(rescue_id, AgentType.RESCUE))
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high",
                                              location="ZONE-A"))
    first = await commander.coordinate_patient(CASE, PATIENT)
    second = await commander.coordinate_patient(CASE, "PAT-002")
    assert first.confirmed and second.confirmed
    assert first.plan.vehicle.agent_id != second.plan.vehicle.agent_id
    assert all(a.phase == TransportPhase.ASSIGNED for a in fleet)
    third_patient = Patient(patient_id="PAT-003", priority="low", location="ZONE-A")
    commander.state.add_patient(CASE, third_patient)
    third = await commander.coordinate_patient(CASE, "PAT-003")
    assert third.status == "blocked" and third.reason == "No available ambulance"


@pytest.mark.asyncio
async def test_commander_rollback_releases_ambulance():
    commander, fleet = commander_with_fleet()
    commander.registry.get("ROAD-01").commitment_agent.mode = "refuse"
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.status == "blocked"
    assert all(a.phase == TransportPhase.AVAILABLE and len(a.ledger) == 0 for a in fleet)
    assert all(c.status in {"released", "refused"} for c in commander.state.list_commitments())
    assert all(p.status == TaskStatus.FAILED for p in commander.state.list_plans())
