"""Phase 5: Member 3 integration with the real Commander.

Real: Commander, AMB-01, AMB-02, ROAD-01, RouteSupervisor, Member3Integration.
Mocked (not implemented yet by their owners): rescue (RES-*) and hospitals
(HOSP-*), using the existing IntegratedMockAgent.

Default map baseline: AMB-01 -> HOSP-02, pickup [S1, A], transport [A, C, H2].
"""

import asyncio

import pytest

from common.enums import AgentStatus, AgentType, HazardStatus, MessageType, TaskStatus, TaskType
from common.models import Incident, Patient, RouteProposal, VehicleProposal
from commander.core import Commander
from commander.trace import EventType

from agents.emergency_vehicle import (
    EmergencyVehicleAgent,
    InvalidTransitionError,
    RouteBlockedError,
    TransportPhase,
)
from agents.member3_integration import FlushTimeoutError, Member3Integration
from agents.road_traffic import RoadTrafficAgent
from tests.test_communication_integration import IntegratedMockAgent

CASE, PATIENT = "CASE-001", "PAT-001"
S1, S2 = "STATION-AMB-01", "STATION-AMB-02"
A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


# ==================================================
# Environment
# ==================================================

def environment(rescue_teams=("RES-01",)):
    commander = Commander()
    member3 = Member3Integration.create(commander)
    for agent_id in rescue_teams:
        commander.register_agent(IntegratedMockAgent(agent_id, AgentType.RESCUE))
    for agent_id in ("HOSP-01", "HOSP-02"):
        commander.register_agent(IntegratedMockAgent(agent_id, AgentType.HOSPITAL))
    commander.add_incident(Incident(
        case_id=CASE, description="Building collapse", location=A,
        patients=[Patient(patient_id=PATIENT, priority="critical", location=A)]))
    commander.update_hazard(CASE, HazardStatus.SAFE, [A])
    return commander, member3


def flat(results):
    return [r for batch in results for r in batch]


def accepted(commander, agent_id=None):
    return [c for c in commander.state.list_commitments()
            if c.status == "accepted" and (agent_id is None or c.agent_id == agent_id)]


def assert_ledgers_match_commander(commander, member3):
    """Every Member 3 reservation is an accepted Commander commitment, and vice versa."""
    for agent in (*member3.fleet, member3.road):
        local = {e.commitment_id for e in agent.ledger.active()}
        remote = {str(c.commitment_id) for c in accepted(commander, agent.agent_id)}
        assert local == remote, agent.agent_id
    assert member3.consistency_problems() == []


async def confirmed(commander, member3, patient=PATIENT):
    result = await commander.coordinate_patient(CASE, patient)
    assert result.confirmed, result.reason
    return result.plan


async def carrying_patient(commander, member3):
    plan = await confirmed(commander, member3)
    amb = member3.fleet.get(plan.vehicle.agent_id)
    amb.depart(sim_time=0)
    amb.arrive_at_pickup(sim_time=4)
    commander.update_patient(CASE, PATIENT, extracted=True, ready_for_transport=True)
    amb.load_patient(patient_ready_for_transport=True, sim_time=10)
    await member3.flush()
    return plan, amb


# ==================================================
# 1. Registration
# ==================================================

def test_two_separate_ambulances_and_road_agent_are_registered_once():
    commander, member3 = environment()
    amb1, amb2 = member3.ambulances
    assert (amb1.agent_id, amb2.agent_id) == ("AMB-01", "AMB-02")
    assert amb1 is not amb2 and amb1.ledger is not amb2.ledger
    assert isinstance(amb1, EmergencyVehicleAgent) and isinstance(member3.road, RoadTrafficAgent)
    assert commander.registry.get("AMB-01") is amb1
    assert commander.registry.get("AMB-02") is amb2
    assert commander.registry.get("ROAD-01") is member3.road
    assert {a.agent_id for a in commander.registry.list_agents(AgentType.EMERGENCY_VEHICLE)} \
        == {"AMB-01", "AMB-02"}
    assert [a.agent_id for a in commander.registry.list_agents(AgentType.ROAD_TRAFFIC)] \
        == ["ROAD-01"]
    assert member3.supervisor.road is member3.road and member3.supervisor.fleet is member3.fleet
    assert member3.wiring_problems() == []
    registered = commander.trace.list_events(event_type=EventType.AGENT_REGISTERED)
    assert {e.agent_id for e in registered} >= {"AMB-01", "AMB-02", "ROAD-01"}


def test_second_integration_is_refused_without_partial_registration():
    commander, member3 = environment()
    before = len(commander.registry)
    with pytest.raises(ValueError, match="already registered"):
        Member3Integration.create(commander)
    assert len(commander.registry) == before
    assert commander.registry.get("AMB-01") is member3.fleet.get("AMB-01")


def test_conflict_on_any_id_registers_nothing():
    commander = Commander()
    commander.register_agent(RoadTrafficAgent("ROAD-01"))       # someone else's ROAD-01
    with pytest.raises(ValueError, match="ROAD-01"):
        Member3Integration.create(commander)
    assert not commander.registry.exists("AMB-01")
    assert not commander.registry.exists("AMB-02")
    assert len(commander.registry) == 1


def test_wiring_problems_detect_a_foreign_instance():
    commander, member3 = environment()
    commander.registry.unregister("ROAD-01")
    commander.registry.register(RoadTrafficAgent("ROAD-01"))
    problems = member3.wiring_problems()
    assert "ROAD-01: registry holds a different instance" in problems


# ==================================================
# 2. Vehicle proposals through the real Commander
# ==================================================

@pytest.mark.asyncio
async def test_vehicle_proposal_flow():
    commander, member3 = environment()
    negotiation = await commander.decision.negotiator.negotiate(CASE, PATIENT)
    vehicles = {p.agent_id: p for p in negotiation.vehicle_proposals}
    assert set(vehicles) == {"AMB-01", "AMB-02"}
    assert all(isinstance(p, VehicleProposal) and p.available and p.capacity == 1
               for p in vehicles.values())
    assert (vehicles["AMB-01"].location, vehicles["AMB-02"].location) == (S1, S2)
    for p in vehicles.values():
        assert commander.state.get_proposal(p.proposal_id) == p      # validated and stored
    received = commander.trace.list_events(event_type=EventType.PROPOSAL_RECEIVED)
    assert {e.agent_id for e in received} >= {"AMB-01", "AMB-02", "ROAD-01"}


@pytest.mark.asyncio
async def test_committed_or_busy_ambulance_never_offers_itself_as_available():
    commander, member3 = environment(rescue_teams=("RES-01", "RES-02"))
    await confirmed(commander, member3)                               # AMB-01 committed
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location=A))

    # Committed but not moving: still AVAILABLE in the registry, so it is asked,
    # and it answers "not available".
    negotiation = await commander.decision.negotiator.negotiate(CASE, "PAT-002")
    amb1 = next(p for p in negotiation.vehicle_proposals if p.agent_id == "AMB-01")
    assert not amb1.available and amb1.capacity == 0

    # Moving: BUSY in the registry, so the Commander no longer asks it at all.
    member3.fleet.get("AMB-01").depart()
    await member3.flush()
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY
    negotiation = await commander.decision.negotiator.negotiate(CASE, "PAT-002")
    assert [p.agent_id for p in negotiation.vehicle_proposals] == ["AMB-02"]


# ==================================================
# 3. Route proposals through ROAD-01
# ==================================================

@pytest.mark.asyncio
async def test_route_proposal_flow_through_road_agent():
    commander, member3 = environment()
    negotiation = await commander.decision.negotiator.negotiate(CASE, PATIENT)
    routes = negotiation.route_proposals
    assert len(routes) == 4 and all(isinstance(r, RouteProposal) for r in routes)
    stations = {"AMB-01": S1, "AMB-02": S2}
    hospitals = {"HOSP-01": H1, "HOSP-02": H2}
    for route in routes:
        assert route.agent_id == "ROAD-01" and route.feasible
        assert route.pickup_route[0] == stations[route.vehicle_id]
        assert route.pickup_route[-1] == A == route.transport_route[0]
        assert route.transport_route[-1] == hospitals[route.hospital_id]
        assert commander.state.get_proposal(route.proposal_id) == route
    sent = [e for e in commander.trace.list_events(event_type=EventType.MESSAGE_SENT)
            if e.recipient_id == "ROAD-01"]
    assert len(sent) == 4
    requests = [e.details["message"] for e in sent]
    assert all(r["task"] == TaskType.ROUTE_PLANNING.value for r in requests)
    assert all(r["message_type"] == MessageType.REQUEST_FOR_PROPOSALS.value for r in requests)
    assert {(r["payload"]["vehicle_id"], r["payload"]["hospital_id"]) for r in requests} == {
        ("AMB-01", "HOSP-01"), ("AMB-01", "HOSP-02"), ("AMB-02", "HOSP-01"), ("AMB-02", "HOSP-02")}


# ==================================================
# 4. Successful commitment
# ==================================================

@pytest.mark.asyncio
async def test_successful_commitment_flow():
    commander, member3 = environment()
    plan = await confirmed(commander, member3)
    assert (plan.vehicle.agent_id, plan.hospital.agent_id) == ("AMB-01", "HOSP-02")
    assert plan.status == TaskStatus.CONFIRMED and plan.estimated_total_eta == 18.0
    assert commander.state.has_full_commitment_bundle(plan.plan_id)
    amb1 = member3.fleet.get("AMB-01")
    assert amb1.phase == TransportPhase.ASSIGNED and amb1.mission.plan_id == str(plan.plan_id)
    assert member3.fleet.get("AMB-02").phase == TransportPhase.AVAILABLE
    assert len(member3.road.ledger) == 1
    assert_ledgers_match_commander(commander, member3)


# ==================================================
# 5. Rollback when commitments fail
# ==================================================

@pytest.mark.asyncio
async def test_failed_commitments_roll_back_member3_resources():
    commander, member3 = environment()
    for hospital in ("HOSP-01", "HOSP-02"):
        commander.registry.get(hospital).commitment_agent.mode = "refuse"
    result = await commander.coordinate_patient(CASE, PATIENT)
    # Each hospital's offer is tried once: a refused offer is not sent again
    # with the other ambulance (2 offers -> 2 attempts, not 4 combinations).
    assert result.status == "blocked" and len(result.attempted_plan_ids) == 2
    attempted = {commander.state.get_plan(pid).hospital.agent_id for pid in result.attempted_plan_ids}
    assert attempted == {"HOSP-01", "HOSP-02"}
    # Hospital is committed first, so nothing of Member 3's was ever reserved.
    assert all(a.phase == TransportPhase.AVAILABLE and len(a.ledger) == 0 for a in member3.fleet)
    assert len(member3.road.ledger) == 0
    assert_ledgers_match_commander(commander, member3)


@pytest.mark.asyncio
async def test_road_refusal_releases_the_already_committed_ambulance():
    commander, member3 = environment()
    hospital = commander.registry.get("HOSP-02")
    original = hospital.handle_message

    async def close_during_commit(message):
        if message.payload.get("action") == "commit" and not member3.road.outbox:
            member3.road.close_road(C, H2, case_id=CASE)     # queue only; inside an exchange
        return await original(message)

    hospital.handle_message = close_during_commit
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed and len(result.attempted_plan_ids) >= 2

    first = commander.state.get_plan(result.attempted_plan_ids[0])
    by_agent = {c.agent_id: c.status for c in commander.state.list_commitments(first.plan_id)}
    assert by_agent["ROAD-01"] == "refused"
    assert by_agent[first.vehicle.agent_id] == "released"     # rolled back
    released_cid = next(str(c.commitment_id) for c in commander.state.list_commitments(first.plan_id)
                        if c.agent_id == first.vehicle.agent_id)
    assert member3.fleet.get(first.vehicle.agent_id).ledger.closed_reason(released_cid) == "released"
    assert_ledgers_match_commander(commander, member3)


# ==================================================
# 6. Release and subsequent availability (supported mechanism only)
# ==================================================

@pytest.mark.asyncio
async def test_released_ambulance_becomes_available_again_and_is_reused():
    commander, member3 = environment(rescue_teams=("RES-01", "RES-02"))
    plan = await confirmed(commander, member3)
    amb1 = member3.fleet.get("AMB-01")
    amb1.depart()
    await member3.flush()
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY

    # Supported release path: a road update makes the Commander replan and roll back.
    member3.supervisor.close_road(S1, A)
    result = await member3.flush()
    (replan,) = flat(result.road)
    assert replan.status == "replanned" and replan.plan.vehicle.agent_id == "AMB-02"
    # The recalled ambulance's AVAILABLE update was delivered in the same flush.
    assert [m.payload["status"] for m in amb1.outbox] == []
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE
    assert amb1.phase == TransportPhase.AVAILABLE and len(amb1.ledger) == 0

    # It is offered and committed again for the next patient.
    member3.supervisor.open_road(S1, A)
    await member3.flush()
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location=A))
    second = await confirmed(commander, member3, "PAT-002")
    assert second.vehicle.agent_id == "AMB-01"
    assert amb1.phase == TransportPhase.ASSIGNED
    assert_ledgers_match_commander(commander, member3)


@pytest.mark.asyncio
async def test_limitation_commander_keeps_ambulance_committed_after_local_handover():
    """Known Member 1 dependency (change request 3.2): documented, not worked around."""
    commander, member3 = environment(rescue_teams=("RES-01", "RES-02"))
    plan, amb = await carrying_patient(commander, member3)
    amb.arrive_at_hospital(); amb.complete_handover()
    commander.update_patient(CASE, PATIENT, delivered=True)
    await member3.flush()
    assert amb.phase == TransportPhase.AVAILABLE
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE
    assert len(accepted(commander, "AMB-01")) == 1            # still held by the Commander

    commander.update_agent_status("AMB-02", AgentStatus.UNAVAILABLE)
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location=A))
    second = await commander.coordinate_patient(CASE, "PAT-002")
    assert second.status == "blocked"
    assert "AMB-01 already has an active commitment" in second.reason


# ==================================================
# 7. Local mission lifecycle, departure to handover
# ==================================================

@pytest.mark.asyncio
async def test_full_local_lifecycle_with_commander_status_updates():
    commander, member3 = environment()
    plan = await confirmed(commander, member3)
    amb = member3.fleet.get("AMB-01")

    amb.depart(sim_time=0)
    await member3.flush()
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY
    amb.advance(A, sim_time=4)                     # S1 -> A is the whole pickup leg
    amb.arrive_at_pickup(sim_time=4)
    assert amb.location == A and amb.mission.pickup_completed

    with pytest.raises(InvalidTransitionError):
        amb.load_patient(patient_ready_for_transport=commander.state.get_patient(
            CASE, PATIENT).ready_for_transport)    # Commander says: not ready yet
    commander.update_patient(CASE, PATIENT, extracted=True, ready_for_transport=True)
    amb.load_patient(patient_ready_for_transport=commander.state.get_patient(
        CASE, PATIENT).ready_for_transport, sim_time=10)

    amb.advance(C, sim_time=15)
    amb.advance(H2, sim_time=18)
    amb.arrive_at_hospital(sim_time=18)
    amb.complete_handover(sim_time=20)
    await member3.flush()

    assert amb.phase == TransportPhase.AVAILABLE and amb.location == H2
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE
    done = amb.mission_history[-1]
    assert done.outcome == "completed" and not done.patient_on_board
    assert (done.departed_at, done.arrived_pickup_at, done.patient_loaded_at,
            done.arrived_hospital_at, done.completed_at) == (0, 4, 10, 18, 20)
    statuses = [e.details["new_status"] for e in
                commander.trace.list_events(event_type=EventType.AGENT_STATUS_CHANGED)
                if e.agent_id == "AMB-01"]
    assert statuses == ["busy", "available"]
    # The Commander does not own the lifecycle: its plan stays confirmed.
    assert commander.state.get_plan(plan.plan_id).status == TaskStatus.CONFIRMED


# ==================================================
# 8. Closure during transport with a successful reroute
# ==================================================

@pytest.mark.asyncio
async def test_closure_during_transport_is_rerouted_consistently():
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    _, (review,) = member3.supervisor.close_road(C, H2)
    assert review.outcome == "rerouted" and review.transport_route == (A, H2)
    assert amb.mission.transport_eta == 9.0
    assert member3.consistency_problems() == []
    result = await member3.flush()
    assert [r.status for r in flat(result.road)] == ["manual_required"]
    assert commander.decision.updates.snapshot()["closed_segments"] == [[C, H2]]
    amb.arrive_at_hospital(); amb.complete_handover()
    assert amb.mission_history[-1].transport_route == [A, H2]


# ==================================================
# 9. No alternative: custody preserved
# ==================================================

@pytest.mark.asyncio
async def test_no_alternative_preserves_custody_and_blocks_travel():
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    for origin in (C, A, H1):
        member3.supervisor.close_road(origin, H2)
    await member3.flush()
    assert amb.mission.route_blocked and amb.mission.patient_on_board
    with pytest.raises(RouteBlockedError):
        amb.arrive_at_hospital()
    assert amb.phase == TransportPhase.TRANSPORTING
    assert len(accepted(commander, "AMB-01")) == 1
    assert_ledgers_match_commander(commander, member3)


# ==================================================
# 10. Breakdown while carrying a patient
# ==================================================

@pytest.mark.asyncio
async def test_breakdown_with_patient_never_releases_unsafely():
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    amb.mark_out_of_service("Engine failure")
    result = await member3.flush()
    assert [r.status for r in flat(result.fleet)] == ["manual_required"]
    assert commander.registry.get("AMB-01").status == AgentStatus.FAILED
    assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))

    # Even if a release arrives, custody wins.
    commitment = next(c for c in commander.state.list_commitments(plan.plan_id)
                      if c.agent_id == "AMB-01")
    release = commander.decision.protocol._make_request(plan, commitment, "release")
    reply = await amb.handle_message(release)
    assert reply.message_type == MessageType.REFUSE and amb.mission.patient_on_board

    amb.restore_service()
    await member3.flush()
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY
    amb.arrive_at_hospital(); amb.complete_handover()
    assert amb.mission_history[-1].outcome == "completed"


# ==================================================
# 11. Duplicate road updates and idempotent commitments
# ==================================================

@pytest.mark.asyncio
async def test_duplicate_updates_and_repeated_commit_release_are_idempotent():
    commander, member3 = environment()
    plan = await confirmed(commander, member3)
    amb = member3.fleet.get("AMB-01")

    # Repeated commit of the exact Commander message: same acknowledgment, no new reservation.
    for agent in (amb, member3.road):
        commitment = next(c for c in commander.state.list_commitments(plan.plan_id)
                          if c.agent_id == agent.agent_id)
        message = commander.decision.protocol._make_request(plan, commitment, "commit")
        for _ in range(2):
            reply = await agent.handle_message(message.model_copy(deep=True))
            assert reply.message_type == MessageType.ACCEPT
            assert reply.payload["commitment_id"] == str(commitment.commitment_id)
        assert len(agent.ledger) == 1

    # Duplicate road change: one update; replay ignored by the Commander.
    first, _ = member3.supervisor.close_road(A, C)
    second, _ = member3.supervisor.close_road(A, C)
    assert len(first) == 1 and second == []
    result = await member3.flush()
    assert [r.status for r in flat(result.road)] == ["replanned"]
    assert await commander.process_update(first[0]) == []

    # Repeated release of the rolled-back commitments stays harmless.
    for agent in (amb, member3.road):
        commitment = next(c for c in commander.state.list_commitments(plan.plan_id)
                          if c.agent_id == agent.agent_id)
        assert commitment.status == "released"
        release = commander.decision.protocol._make_request(plan, commitment, "release")
        before = len(agent.ledger)
        for _ in range(2):
            assert (await agent.handle_message(release.model_copy(deep=True))).message_type \
                == MessageType.ACCEPT
        assert len(agent.ledger) == before
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    assert_ledgers_match_commander(commander, member3)


# ==================================================
# 12. Flush ordering and no deadlocks
# ==================================================

@pytest.mark.asyncio
async def test_flush_inside_a_commander_operation_raises_instead_of_deadlocking():
    commander, member3 = environment()
    hospital = commander.registry.get("HOSP-02")
    original = hospital.handle_message
    seen = {}

    async def during_commit(message):
        if message.payload.get("action") == "commit" and "task" not in seen:
            member3.road.close_road(B, H1, case_id=CASE)
            with pytest.raises(RuntimeError, match="decision is in progress"):
                # Bounded: without the guard this await would deadlock.
                await asyncio.wait_for(member3.flush(), timeout=2)
            seen["task"] = member3.schedule_flush()
            assert member3.schedule_flush() is seen["task"]     # one pending task
        return await original(message)

    hospital.handle_message = during_commit
    result = await asyncio.wait_for(commander.coordinate_patient(CASE, PATIENT), timeout=5)
    assert result.confirmed

    flushed = await asyncio.wait_for(seen["task"], timeout=5)  # delivered after the lock frees
    assert flushed.road == [[]]                                # unrelated to the plan
    assert [B, H1] in commander.decision.updates.snapshot()["closed_segments"]
    assert member3.road.outbox == []


@pytest.mark.asyncio
async def test_flush_waits_while_another_task_holds_the_lock():
    """Requirement changed in the flush-safety fixes: another task's decision is
    waited for, not refused (previously this test expected a refusal)."""
    commander, member3 = environment()
    member3.road.close_road(B, H1, case_id=CASE)
    holding, release = asyncio.Event(), asyncio.Event()

    async def other_decision():
        async with commander.decision._lock:
            holding.set()
            await release.wait()

    holder = asyncio.create_task(other_decision())
    await holding.wait()
    flush = asyncio.create_task(member3.flush())
    await asyncio.sleep(0.05)
    assert not flush.done()                                    # waiting, not refused
    release.set()
    result = await asyncio.wait_for(flush, timeout=5)
    await holder
    assert result.road == [[]] and member3.road.outbox == []


@pytest.mark.asyncio
async def test_direct_lock_hold_in_own_task_times_out_instead_of_hanging():
    """The one ownership case the guard cannot see (lock taken directly, outside
    Commander/API code) is bounded by flush_timeout and loses no update."""
    commander, member3 = environment()
    member3.flush_timeout = 0.2
    member3.road.close_road(B, H1, case_id=CASE)
    async with commander.decision._lock:
        start = asyncio.get_running_loop().time()
        with pytest.raises(FlushTimeoutError):            # the integration's own net,
            await asyncio.wait_for(member3.flush(), timeout=5)   # not the outer bound
        assert asyncio.get_running_loop().time() - start < 1
    assert len(member3.road.outbox) == 1                       # kept for retry
    await asyncio.wait_for(member3.close(), timeout=5)         # in-flight delivery finishes
    assert [B, H1] in commander.decision.updates.snapshot()["closed_segments"]


@pytest.mark.asyncio
async def test_flush_delivers_road_updates_before_ambulance_updates():
    commander, member3 = environment(rescue_teams=("RES-01", "RES-02"))
    await confirmed(commander, member3)
    member3.fleet.get("AMB-01").depart()
    await member3.flush()

    order = []
    original = commander.process_update

    async def recording(message, **kwargs):
        order.append((message.agent_id, message.payload["action"]))
        return await original(message, **kwargs)

    for agent in (*member3.fleet, member3.road):
        agent.update_sink = recording
    member3.supervisor.close_road(S1, A)
    await member3.flush()
    # Road first (triggers the rollback that recalls AMB-01), then AMB-01's AVAILABLE.
    assert order == [("ROAD-01", "road_closed"), ("AMB-01", "agent_status")]
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE
