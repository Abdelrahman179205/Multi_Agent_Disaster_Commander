"""Phase 4: dynamic road closures/reopenings and Commander replanning.

Real Commander, real ROAD-01 and both real ambulances. Rescue and
hospitals are the existing mock agents (those members' agents do not
exist yet).
"""

import asyncio
import json

import pytest

from common.enums import AgentStatus, AgentType, HazardStatus, MessageType, TaskStatus, TaskType
from common.models import Incident, Patient
from commander.core import Commander
from commander.trace import EventType
from commander.updates import InvalidUpdateError

from agents.emergency_vehicle import TransportPhase, create_ambulance_fleet
from agents.road_traffic import RoadTrafficAgent
from tests.test_communication_integration import IntegratedMockAgent

CASE, PATIENT = "CASE-001", "PAT-001"
S1, S2 = "STATION-AMB-01", "STATION-AMB-02"
A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


# ==================================================
# Environment and helpers
# ==================================================

def environment():
    commander = Commander()
    road = RoadTrafficAgent(update_sink=commander.process_update)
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


async def confirmed_environment():
    commander, road, fleet = environment()
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    # Baseline: AMB-01 -> HOSP-02, [S1, A] then [A, C, H2], ETA 18.
    assert result.plan.route.transport_route == [A, C, H2]
    return commander, road, fleet, result.plan


def segments(route):
    return set(zip(route.pickup_route, route.pickup_route[1:])) | set(
        zip(route.transport_route, route.transport_route[1:]))


def flat(results):
    return [r for batch in results for r in batch]


def confirmed_plans(commander):
    return [p for p in commander.state.list_plans() if p.status == TaskStatus.CONFIRMED]


def assert_resources_consistent(commander, road, fleet):
    """Every agent-side reservation matches an accepted Commander commitment, and vice versa."""
    accepted = {str(c.commitment_id): c for c in commander.state.list_commitments()
                if c.status == "accepted"}
    road_active = {e.commitment_id for e in road.ledger.active()}
    assert road_active == {cid for cid, c in accepted.items() if c.agent_id == road.agent_id}
    assert set(road.committed_routes) == road_active
    for ambulance in fleet:
        active = {e.commitment_id for e in ambulance.ledger.active()}
        assert active == {cid for cid, c in accepted.items() if c.agent_id == ambulance.agent_id}
        assert len(active) <= 1
        assert (ambulance.mission is not None) == bool(active)
    # Accepted commitments belong only to confirmed plans, four per plan.
    plans = confirmed_plans(commander)
    assert len(accepted) == 4 * len(plans)
    assert all(commander.state.get_plan(c.plan_id).status == TaskStatus.CONFIRMED
               for c in accepted.values())


# ==================================================
# Update messages
# ==================================================

def test_closure_update_uses_existing_contract():
    road = RoadTrafficAgent()
    (message,) = road.close_road(A, C, case_id=CASE)
    assert message.message_type == MessageType.STATUS_UPDATE
    assert message.in_reply_to is None and message.patient_id is None
    assert (message.agent, message.agent_id) == (AgentType.ROAD_TRAFFIC, "ROAD-01")
    assert (message.recipient, message.recipient_id) == (AgentType.COMMANDER, "CMD-01")
    assert message.task == TaskType.ROUTE_PLANNING
    assert message.payload == {"action": "road_closed", "origin": A, "destination": C}
    (reopen,) = road.open_road(A, C, case_id=CASE)
    assert reopen.payload == {"action": "road_opened", "origin": A, "destination": C}
    assert reopen.conversation_id != message.conversation_id
    assert road.outbox == [message, reopen]


def test_repeated_changes_queue_nothing_new():
    road = RoadTrafficAgent()
    assert len(road.close_road(A, C, case_id=CASE)) == 1
    assert road.close_road(A, C, case_id=CASE) == []
    # Becoming unavailable as well does not change drivability.
    assert road.set_road_available(A, C, False, case_id=CASE) == []
    # Reopening while still unavailable is still undrivable: nothing to report.
    assert road.open_road(A, C, case_id=CASE) == []
    (opened,) = road.set_road_available(A, C, True, case_id=CASE)
    assert opened.payload["action"] == "road_opened"
    assert len(road.outbox) == 2


def test_two_way_closure_and_availability_are_reported_per_segment():
    road = RoadTrafficAgent()
    closed = road.close_road(A, C, two_way=True, case_id=CASE)
    assert [(m.payload["origin"], m.payload["destination"]) for m in closed] == [(A, C), (C, A)]
    (unavailable,) = road.set_road_available(S1, A, False, case_id=CASE)
    assert unavailable.payload["action"] == "road_closed"


def test_invalid_changes_leave_state_untouched():
    road = RoadTrafficAgent()
    with pytest.raises(ValueError):
        road.close_road(A, C)                          # no case seen yet
    with pytest.raises(KeyError):
        road.close_road(S1, H1, case_id=CASE)          # no such road
    road2 = RoadTrafficAgent()
    with pytest.raises(KeyError):
        road2.close_road(S1, H1, two_way=True, case_id=CASE)
    assert road2.network.closed_segments == set() and road2.outbox == []


@pytest.mark.asyncio
async def test_flush_guards():
    road = RoadTrafficAgent()
    road.close_road(A, C, case_id=CASE)
    with pytest.raises(RuntimeError):
        await road.flush_updates()                     # no sink

    async def broken(message):
        raise ConnectionError("down")

    road.update_sink = broken
    with pytest.raises(ConnectionError):
        await road.flush_updates()
    assert len(road.outbox) == 1                       # kept for retry

    road._handling = 1                                 # as if inside handle_message
    with pytest.raises(RuntimeError, match="inside handle_message"):
        await road.flush_updates()


@pytest.mark.asyncio
async def test_case_id_is_remembered_from_commander_messages():
    commander, road, fleet, plan = await confirmed_environment()
    (message,) = road.close_road(B, H1)
    assert message.case_id == CASE


# ==================================================
# Closures and the Commander workflow
# ==================================================

@pytest.mark.asyncio
async def test_closure_before_planning_is_known_and_avoided():
    commander, road, fleet = environment()
    road.close_road(A, C, case_id=CASE)
    assert await road.flush_updates() == [[]]          # accepted, nothing to replan
    assert commander.decision.updates.snapshot()["closed_segments"] == [[A, C]]
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed and (A, C) not in segments(result.plan.route)


@pytest.mark.asyncio
async def test_unrelated_closure_does_not_replan():
    commander, road, fleet, plan = await confirmed_environment()
    road.close_road(B, H1)
    assert await road.flush_updates() == [[]]
    assert commander.trace.list_events(event_type=EventType.REPLANNING_STARTED) == []
    assert confirmed_plans(commander)[0].plan_id == plan.plan_id
    assert road.reroute_advice == {}


@pytest.mark.asyncio
async def test_closure_during_active_plan_selects_alternative_route():
    commander, road, fleet, old = await confirmed_environment()
    old_road_cid = next(str(c.commitment_id) for c in commander.state.list_commitments(old.plan_id)
                        if c.agent_id == "ROAD-01")

    road.close_road(A, C)
    assert old_road_cid in road.reroute_advice         # recalculated locally at once
    (replan,) = flat(await road.flush_updates())

    assert replan.status == "replanned" and replan.old_plan_id == old.plan_id
    new = replan.plan
    assert (A, C) not in segments(new.route)
    # ZONE-A -> HOSP-02 direct (9) is now the best transport leg.
    assert new.route.transport_route == [A, H2] and new.estimated_total_eta == 19.0
    assert commander.state.get_plan(old.plan_id).status == TaskStatus.FAILED
    assert all(c.status == "released" for c in commander.state.list_commitments(old.plan_id))
    assert road.ledger.closed_reason(old_road_cid) == "released"
    assert road.reroute_advice == {}                   # the affected commitment is gone
    assert_resources_consistent(commander, road, fleet)
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_COMPLETED)) == 1


@pytest.mark.asyncio
async def test_closure_while_ambulance_en_route_recalls_it_and_uses_other_ambulance():
    commander, road, fleet, old = await confirmed_environment()
    amb1 = fleet.get("AMB-01")
    amb1.depart(sim_time=0)
    await fleet.flush_updates()
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY

    road.close_road(S1, A)                             # AMB-01's pickup segment
    (replan,) = flat(await road.flush_updates())
    assert replan.status == "replanned"
    assert replan.plan.vehicle.agent_id == "AMB-02"    # BUSY AMB-01 is not asked
    assert replan.plan.route.pickup_route == [S2, C, A]

    # AMB-01 was recalled; its AVAILABLE update is delivered afterwards.
    assert amb1.phase == TransportPhase.AVAILABLE and amb1.mission is None
    assert [m.payload["status"] for m in amb1.outbox] == ["available"]
    assert flat(await fleet.flush_updates()) == []
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE
    assert fleet.get("AMB-02").phase == TransportPhase.ASSIGNED
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_unavailable_road_triggers_the_same_replanning():
    commander, road, fleet, old = await confirmed_environment()
    road.set_road_available(C, H2, False)
    (replan,) = flat(await road.flush_updates())
    assert replan.status == "replanned" and (C, H2) not in segments(replan.plan.route)
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_two_way_closure_replans_once():
    commander, road, fleet, old = await confirmed_environment()
    road.close_road(A, C, two_way=True)
    first, second = await road.flush_updates()
    assert [r.status for r in first] == ["replanned"]
    assert second == []                                # replacement already avoids C->A
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_no_route_blocks_with_full_rollback_then_reopening_recovers():
    commander, road, fleet, old = await confirmed_environment()
    for a in (S1, B, C, H2):                           # every road into ZONE-A
        road.close_road(a, A)
    results = await road.flush_updates()
    statuses = [r.status for r in flat(results)]
    assert statuses == ["blocked"]
    blocked = flat(results)[0]
    assert blocked.reason == "No feasible transportation route"

    # Rollback left nothing reserved anywhere.
    assert confirmed_plans(commander) == []
    assert all(c.status == "released" for c in commander.state.list_commitments(old.plan_id))
    assert len(road.ledger) == 0 and road.committed_routes == {}
    assert all(a.phase == TransportPhase.AVAILABLE and len(a.ledger) == 0 for a in fleet)
    assert_resources_consistent(commander, road, fleet)

    # Reopening is reported; the Commander does not auto-replan blocked patients,
    # so recovery uses the existing explicit replan workflow.
    road.open_road(C, A)
    assert await road.flush_updates() == [[]]
    assert commander.decision.updates.snapshot()["closed_segments"] == sorted(
        [[S1, A], [B, A], [H2, A]])
    recovered = await commander.replan_patient(CASE, PATIENT)
    assert recovered.status == "replanned"
    assert recovered.plan.vehicle.agent_id == "AMB-02"   # AMB-01 cannot reach ZONE-A
    assert recovered.plan.route.pickup_route == [S2, C, A]
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_reopening_keeps_valid_plan_and_restores_shorter_routes():
    commander, road, fleet, old = await confirmed_environment()
    road.close_road(A, C)
    (replan,) = flat(await road.flush_updates())
    current = replan.plan

    road.open_road(A, C)
    assert await road.flush_updates() == [[]]          # current plan stays valid
    assert confirmed_plans(commander)[0].plan_id == current.plan_id
    assert commander.decision.updates.snapshot()["closed_segments"] == []

    commander.register_agent(IntegratedMockAgent("RES-02", AgentType.RESCUE))
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location=A))
    second = await commander.coordinate_patient(CASE, "PAT-002")
    assert second.confirmed and second.plan.route.transport_route == [A, C, H2]
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_closure_between_proposal_and_commitment():
    commander, road, fleet = environment()

    # Close ZONE-C -> HOSP-02 while the Commander secures the hospital bed:
    # routes were already proposed, the road commitment comes later.
    # The update can only be queued here (we are inside an exchange).
    hospital = commander.registry.get("HOSP-02")
    original = hospital.handle_message

    async def close_during_commit(message):
        if message.payload.get("action") == "commit" and not road.outbox:
            road.close_road(C, H2, case_id=CASE)
        return await original(message)

    hospital.handle_message = close_during_commit
    result = await commander.coordinate_patient(CASE, PATIENT)

    assert result.confirmed and len(result.attempted_plan_ids) >= 2
    rejected = commander.state.get_plan(result.attempted_plan_ids[0])
    assert (C, H2) in segments(rejected.route)
    assert next(c for c in commander.state.list_commitments(rejected.plan_id)
                if c.agent_id == "ROAD-01").status == "refused"
    assert (C, H2) not in segments(result.plan.route)

    # Delivered afterwards, outside the exchange: the Commander learns the
    # closure and has nothing to replan.
    assert await road.flush_updates() == [[]]
    assert [C, H2] in commander.decision.updates.snapshot()["closed_segments"]
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_closure_after_extraction_is_not_replanned_but_advice_is_progress_aware():
    commander, road, fleet, plan = await confirmed_environment()
    amb = fleet.get("AMB-01")
    amb.depart(); amb.arrive_at_pickup()
    commander.update_patient(CASE, PATIENT, extracted=True, ready_for_transport=True)
    amb.load_patient(patient_ready_for_transport=True)
    road_cid = next(iter(road.committed_routes))
    # ROAD-01 only knows the ambulance's position once told (RouteSupervisor does this).
    road.update_progress(road_cid, location=A, pickup_completed=True)

    road.close_road(C, H2)
    (result,) = flat(await road.flush_updates())
    assert result.status == "manual_required"          # Commander keeps custody resources

    # Nothing was released: patient, ambulance and route stay committed.
    assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))
    assert amb.mission is not None and amb.mission.patient_on_board
    assert road.committed_routes[road_cid] == plan.route

    advice = road.reroute_advice[road_cid]
    assert advice["reasons"] == [f"road_closed:{C}->{H2}"]
    assert advice["pickup_completed"] and advice["pickup_route"] is None
    assert advice["from_location"] == A
    assert advice["feasible"] and advice["transport_route"] == [A, H2]
    assert advice["total_eta"] == 9.0                  # no completed pickup leg included
    trip = road.recalculate_route(road_cid)
    assert trip.pickup.nodes == (A,) and trip.transport.nodes == (A, H2)
    json.dumps(road.snapshot())


@pytest.mark.asyncio
async def test_closure_on_completed_pickup_leg_is_ignored_by_road_agent():
    commander, road, fleet, plan = await confirmed_environment()
    road_cid = next(iter(road.committed_routes))
    road.update_progress(road_cid, location=A, pickup_completed=True)
    road.close_road(S1, A)
    assert road.affected_commitments() == {} and road.reroute_advice == {}


# ==================================================
# Duplicate and repeated updates
# ==================================================

@pytest.mark.asyncio
async def test_replayed_update_is_ignored_and_conflicting_duplicate_rejected():
    commander, road, fleet, old = await confirmed_environment()
    (message,) = road.close_road(A, C)
    first = await road.flush_updates()
    assert [r.status for r in flat(first)] == ["replanned"]

    assert await commander.process_update(message) == []          # exact replay
    tampered = message.model_copy(update={"payload": {**message.payload, "destination": H1}})
    with pytest.raises(InvalidUpdateError):
        await commander.process_update(tampered)
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_concurrent_flushes_deliver_each_update_once():
    commander, road, fleet, old = await confirmed_environment()
    road.close_road(A, C)
    first, second = await asyncio.gather(road.flush_updates(), road.flush_updates())
    assert sorted(len(x) for x in (first, second)) == [0, 1]
    assert commander.decision.updates.snapshot()["processed_updates"] == 1
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_close_reopen_close_cycle_stays_consistent():
    commander, road, fleet, old = await confirmed_environment()
    for _ in range(3):
        road.close_road(A, C)
        await road.flush_updates()
        road.open_road(A, C)
        await road.flush_updates()
    assert len(confirmed_plans(commander)) == 1
    assert commander.decision.updates.snapshot()["closed_segments"] == []
    # Only the first closure hits the plan (it used A->C). The replacement goes
    # A->HOSP-02 directly, so later closures of A->C replan nothing.
    assert len(commander.trace.list_events(event_type=EventType.REPLANNING_STARTED)) == 1
    assert confirmed_plans(commander)[0].route.transport_route == [A, H2]
    assert_resources_consistent(commander, road, fleet)


@pytest.mark.asyncio
async def test_ambulance_flush_is_also_guarded_and_serialized():
    commander, road, fleet = environment()
    amb = fleet.get("AMB-01")
    amb.mark_out_of_service("Engine failure", case_id=CASE)
    amb._handling = 1                                  # as if inside handle_message
    with pytest.raises(RuntimeError, match="inside handle_message"):
        await amb.flush_updates()
    amb._handling = 0
    first, second = await asyncio.gather(amb.flush_updates(), amb.flush_updates())
    assert sorted(len(x) for x in (first, second)) == [0, 1]
    assert commander.registry.get("AMB-01").status == AgentStatus.FAILED
