"""Phase 4 route safety: post-extraction closures and mission rerouting.

Real Commander, real ROAD-01, both real ambulances and the RouteSupervisor.
Rescue and hospitals are the existing mock agents.

Default map (two-way): S1-A 4, S1-B 3, S2-C 3, S2-B 6, A-B 3, A-C 5, B-C 4,
B-H1 7, C-H1 4, C-H2 3, A-H2 9, H1-H2 5. Baseline plan: AMB-01 -> HOSP-02,
pickup [S1, A], transport [A, C, H2].
"""

import pytest
from uuid import uuid4

from common.enums import AgentStatus, MessageType, TaskStatus, TaskType, AgentType
from common.messages import AgentMessage

from agents.emergency_vehicle import InvalidTransitionError, RouteBlockedError, TransportPhase
from agents.route_supervisor import RouteSupervisor
from tests.test_road_updates import CASE, PATIENT, environment, flat

S1, S2 = "STATION-AMB-01", "STATION-AMB-02"
A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


# ==================================================
# Helpers
# ==================================================

async def assigned():
    commander, road, fleet = environment()
    supervisor = RouteSupervisor(road, fleet)
    result = await commander.coordinate_patient(CASE, PATIENT)
    assert result.confirmed
    amb = fleet.get(result.plan.vehicle.agent_id)
    assert amb.agent_id == "AMB-01" and amb.mission.transport_route == [A, C, H2]
    return commander, road, fleet, supervisor, amb, result.plan


async def on_board():
    """Patient extracted and loaded; AMB-01 at ZONE-A on [A, C, H2]."""
    commander, road, fleet, supervisor, amb, plan = await assigned()
    amb.depart(sim_time=0)
    amb.arrive_at_pickup(sim_time=4)
    commander.update_patient(CASE, PATIENT, extracted=True, ready_for_transport=True)
    amb.load_patient(patient_ready_for_transport=True, sim_time=10)
    await supervisor.flush()                                  # BUSY reaches the Commander
    assert commander.registry.get("AMB-01").status == AgentStatus.BUSY
    return commander, road, fleet, supervisor, amb, plan


def road_cid(road):
    (cid,) = road.ledger.active()
    return cid.commitment_id


def release_message(commander, amb, plan):
    commitment = next(c for c in commander.state.list_commitments(plan.plan_id)
                      if c.agent_id == amb.agent_id)
    return AgentMessage(
        conversation_id=plan.conversation_id, case_id=plan.case_id, patient_id=plan.patient_id,
        agent=AgentType.COMMANDER, agent_id="CMD-01",
        recipient=AgentType.EMERGENCY_VEHICLE, recipient_id=amb.agent_id,
        message_type=MessageType.INFORM, task=TaskType.PATIENT_TRANSPORT,
        payload={"action": "release", "commitment_id": str(commitment.commitment_id),
                 "plan_id": str(plan.plan_id), "proposal_id": str(commitment.proposal_id),
                 "reservation_id": None, "plan": plan.model_dump(mode="json")})


def close_all_into_h2(supervisor, **kwargs):
    reviews = []
    for origin in (C, A, H1):
        reviews += supervisor.close_road(origin, H2, **kwargs)[1]
    return reviews


# ==================================================
# 1, 3, 5. Closure on the remaining transport leg -> alternative route + ETA
# ==================================================

@pytest.mark.asyncio
async def test_closure_on_remaining_transport_leg_reroutes_with_updated_eta():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    cid = road_cid(road)

    messages, (review,) = supervisor.close_road(C, H2, sim_time=12)

    assert review.outcome == "rerouted" and review.pickup_completed
    assert review.reasons == (f"road_closed:{C}->{H2}",)
    assert review.from_location == A
    # Alternative: A -> H2 direct (9) beats A -> C -> H1 -> H2 (14).
    assert review.transport_route == (A, H2) and review.pickup_route == ()
    assert review.remaining_eta == 9.0 and review.revision == 1

    mission = amb.mission
    assert mission.transport_route == [A, H2] and mission.transport_eta == 9.0
    assert mission.route_revision == 1 and not mission.route_blocked
    assert mission.pickup_route == [S1, A]                    # history only, unchanged
    rev = mission.route_updates[-1]
    assert (rev.from_location, rev.pickup_completed, rev.pickup_route, rev.pickup_eta) == (
        A, True, [], 0.0)
    assert rev.transport_eta == 9.0 and rev.sim_time == 12

    # ROAD-01 stores the same route in force; the committed (contract) route is untouched.
    current = road.current_routes[cid]
    assert current["transport_route"] == [A, H2] and current["transport_eta"] == 9.0
    assert current["revision"] == 1
    assert road.committed_routes[cid].transport_route == [A, C, H2]
    assert road.affected_commitments() == {} and road.reroute_advice == {}

    # The Commander is informed through the existing contract and keeps custody.
    result = await supervisor.flush()
    assert [r.status for r in flat(result.road)] == ["manual_required"]
    assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))


# ==================================================
# 2. Closure on the already-travelled pickup road
# ==================================================

@pytest.mark.asyncio
async def test_closure_on_travelled_pickup_road_changes_nothing():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    messages, reviews = supervisor.close_road(S1, A)
    assert len(messages) == 1 and reviews == []
    assert amb.mission.route_revision == 0 and not amb.mission.route_blocked
    assert road.affected_commitments() == {} and road.reroute_advice == {}
    amb.arrive_at_hospital()                                  # transport leg still fine
    assert amb.phase == TransportPhase.AT_HOSPITAL


# ==================================================
# 4. Calculation starts at the ambulance's actual current location
# ==================================================

@pytest.mark.asyncio
async def test_reroute_is_calculated_from_current_location():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    amb.advance(C)                                            # now at ZONE-C, mid-transport
    supervisor.sync_progress()
    assert road.progress[road_cid(road)] == {"location": C, "pickup_completed": True}

    _, (review,) = supervisor.close_road(C, H2)
    # From ZONE-C: C -> H1 -> H2 (4 + 5 = 9). Starting from ZONE-A would give [A, H2].
    assert review.from_location == C
    assert review.transport_route == (C, H1, H2) and review.remaining_eta == 9.0
    assert amb.mission.transport_route == [C, H1, H2]
    assert A not in amb.mission.transport_route and S1 not in amb.mission.transport_route
    assert amb.remaining_nodes() == [C, H1, H2]


@pytest.mark.asyncio
async def test_closure_before_pickup_considers_both_remaining_legs():
    commander, road, fleet, supervisor, amb, plan = await assigned()
    amb.depart()
    _, (review,) = supervisor.close_road(S1, A)               # remaining pickup leg
    assert review.outcome == "rerouted" and not review.pickup_completed
    assert review.pickup_route == (S1, B, A)                  # 3 + 3 = 6
    assert review.transport_route == (A, C, H2)
    assert amb.mission.pickup_eta == 6.0 and amb.mission.transport_eta == 8.0
    assert review.remaining_eta == 14.0
    assert road.current_routes[road_cid(road)]["pickup_route"] == [S1, B, A]


# ==================================================
# 6, 8, 7. No alternative: blocked, custody kept, arrival refused
# ==================================================

@pytest.mark.asyncio
async def test_no_alternative_blocks_mission_and_keeps_custody():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    reviews = close_all_into_h2(supervisor)

    # C->H2 closed: reroute A->H2. A->H2 closed: reroute A->C->H1->H2.
    # H1->H2 closed: no way into HOSP-02 is left.
    assert [r.outcome for r in reviews] == ["rerouted", "rerouted", "blocked"]
    mission = amb.mission
    assert mission.route_blocked
    assert any("No open route" in r for r in mission.blocked_reasons)
    assert mission.patient_on_board is True                   # custody preserved
    assert amb.phase == TransportPhase.TRANSPORTING
    assert len(amb.ledger) == 1 and len(road.ledger) == 1

    with pytest.raises(RouteBlockedError):
        amb.arrive_at_hospital()
    with pytest.raises(RouteBlockedError):
        amb.advance(C)                                       # the next stop on its route
    assert amb.phase == TransportPhase.TRANSPORTING and amb.location == A
    assert mission.outcome is None and amb.mission is mission  # never silently completed


@pytest.mark.asyncio
async def test_ambulance_refuses_closed_route_even_without_review():
    """The ambulance's own route checker enforces closures, not only the supervisor."""
    commander, road, fleet, supervisor, amb, plan = await on_board()
    road.close_road(C, H2)                                    # no supervisor.review()
    assert not amb.mission.route_blocked
    with pytest.raises(RouteBlockedError, match="road_closed"):
        amb.arrive_at_hospital()
    assert amb.mission.route_blocked and amb.mission.patient_on_board
    assert amb.phase == TransportPhase.TRANSPORTING
    # A later review recovers with an alternative.
    (review,) = supervisor.review()
    assert review.outcome == "rerouted" and not amb.mission.route_blocked
    amb.arrive_at_hospital()


@pytest.mark.asyncio
async def test_failed_recalculation_never_makes_closed_road_executable():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    close_all_into_h2(supervisor)
    mission = amb.mission
    assert mission.route_blocked

    # Re-running the review keeps it blocked; the old route is not reinstated.
    assert supervisor.review() == []
    assert mission.route_blocked
    with pytest.raises(RouteBlockedError):
        amb.clear_route_block()
    with pytest.raises(RouteBlockedError):
        amb.apply_route_update(transport_route=[A, C, H2], transport_eta=8)
    with pytest.raises(RouteBlockedError):
        amb.arrive_at_hospital()

    # Only a real reopening lifts the block, after verification. Reopening
    # H1->H2 makes the blocked route [A, C, H1, H2] drivable again as is.
    assert mission.transport_route == [A, C, H1, H2]
    _, (review,) = supervisor.open_road(H1, H2)
    assert review.outcome == "unblocked" and not mission.route_blocked
    assert amb.remaining_nodes() == [A, C, H1, H2]
    amb.arrive_at_hospital()
    amb.complete_handover()
    assert amb.phase == TransportPhase.AVAILABLE


@pytest.mark.asyncio
async def test_complete_handover_refuses_blocked_mission():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    amb.arrive_at_hospital()
    amb.block_route(["manual block for test"])
    with pytest.raises(RouteBlockedError):
        amb.complete_handover()
    assert amb.mission.patient_on_board and amb.phase == TransportPhase.AT_HOSPITAL


# ==================================================
# 9. Commitment cannot be released while the patient is on board
# ==================================================

@pytest.mark.asyncio
async def test_release_refused_while_patient_on_board_and_route_blocked():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    close_all_into_h2(supervisor)
    message = release_message(commander, amb, plan)
    reply = await amb.handle_message(message)
    assert reply.message_type == MessageType.REFUSE
    assert "Patient is on board" in reply.payload["reason"]
    assert len(amb.ledger) == 1 and amb.mission.patient_on_board

    # The Commander did not release anything either (manual_required).
    result = await supervisor.flush()
    assert {r.status for r in flat(result.road)} == {"manual_required"}
    assert all(c.status == "accepted" for c in commander.state.list_commitments(plan.plan_id))


# ==================================================
# 10. Handover after a valid alternative route
# ==================================================

@pytest.mark.asyncio
async def test_successful_handover_after_alternative_route():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    supervisor.close_road(C, H2)
    await supervisor.flush()
    amb.advance(H2, sim_time=19)
    amb.arrive_at_hospital(sim_time=19)
    assert amb.location == H2
    available = amb.complete_handover(sim_time=20)
    assert available.payload["status"] == "available"
    done = amb.mission_history[-1]
    assert done.outcome == "completed" and done.transport_route == [A, H2]
    assert done.route_revision == 1 and not done.patient_on_board
    await supervisor.flush()
    assert commander.registry.get("AMB-01").status == AgentStatus.AVAILABLE


# ==================================================
# 11. Breakdown during transport
# ==================================================

@pytest.mark.asyncio
async def test_breakdown_during_transport_keeps_custody_and_resumes():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    amb.mark_out_of_service("Engine failure")
    result = await supervisor.flush()
    assert [r.status for r in flat(result.fleet)] == ["manual_required"]
    assert amb.mission.patient_on_board and amb.phase == TransportPhase.OUT_OF_SERVICE
    assert (await amb.handle_message(release_message(commander, amb, plan))).message_type \
        == MessageType.REFUSE

    # A closure during the breakdown still reroutes the mission safely.
    _, (review,) = supervisor.close_road(C, H2)
    assert review.outcome == "rerouted" and amb.mission.transport_route == [A, H2]
    with pytest.raises(InvalidTransitionError, match="requires phase transporting"):
        amb.arrive_at_hospital()                              # cannot drive while broken

    resumed = amb.restore_service()
    assert amb.phase == TransportPhase.TRANSPORTING and resumed.payload["status"] == "busy"
    assert amb.mission.patient_on_board
    await supervisor.flush()
    amb.arrive_at_hospital()
    amb.complete_handover()
    assert amb.mission_history[-1].outcome == "completed"


@pytest.mark.asyncio
async def test_breakdown_without_patient_still_requires_release():
    commander, road, fleet, supervisor, amb, plan = await assigned()
    amb.mark_out_of_service("Flat tyre", case_id=CASE)
    with pytest.raises(InvalidTransitionError, match="must be released"):
        amb.restore_service()                                 # unchanged Phase 2 rule


# ==================================================
# 12. Duplicate road updates
# ==================================================

@pytest.mark.asyncio
async def test_duplicate_road_updates_do_not_duplicate_reroutes():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    first_messages, first = supervisor.close_road(C, H2)
    again_messages, again = supervisor.close_road(C, H2)
    assert len(first_messages) == 1 and again_messages == []
    assert [r.outcome for r in first] == ["rerouted"] and again == []
    assert supervisor.review() == []
    assert amb.mission.route_revision == 1 and len(amb.mission.route_updates) == 1

    result = await supervisor.flush()
    assert len(flat(result.road)) == 1
    assert await commander.process_update(first_messages[0]) == []   # exact replay ignored
    assert amb.mission.route_revision == 1


# ==================================================
# Validation of route updates
# ==================================================

@pytest.mark.asyncio
async def test_invalid_route_updates_are_rejected_without_changes():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    before = amb.mission.model_copy(deep=True)
    bad = [
        dict(transport_route=[C, H2], transport_eta=3),                         # not from location
        dict(transport_route=[A, H1], transport_eta=9),                         # wrong hospital
        dict(transport_route=[A, H2], transport_eta=-1),                        # bad ETA
        dict(transport_route=[A, H2], transport_eta=9, pickup_route=[S1, A], pickup_eta=4),
    ]
    for kwargs in bad:
        with pytest.raises(ValueError):
            amb.apply_route_update(**kwargs)
    road.close_road(A, H2)
    with pytest.raises(RouteBlockedError):
        amb.apply_route_update(transport_route=[A, H2], transport_eta=9)       # closed
    assert amb.mission == before


@pytest.mark.asyncio
async def test_advance_only_follows_the_remaining_route():
    commander, road, fleet, supervisor, amb, plan = await on_board()
    with pytest.raises(InvalidTransitionError, match="not the next location"):
        amb.advance(H1)                                      # not the next node
    road.close_road(A, C)
    with pytest.raises(RouteBlockedError):
        amb.advance(C)
    assert amb.location == A and amb.mission.route_blocked


@pytest.mark.asyncio
async def test_pre_pickup_reroute_then_commander_replan_stays_consistent():
    from tests.test_road_updates import assert_resources_consistent
    commander, road, fleet, supervisor, amb, plan = await assigned()
    supervisor.close_road(A, C)
    assert amb.mission.transport_route == [A, H2]            # local safety first
    result = await supervisor.flush()
    (replan,) = flat(result.road)
    assert replan.status == "replanned"                      # Commander's own workflow
    assert commander.state.get_plan(plan.plan_id).status == TaskStatus.FAILED
    assert_resources_consistent(commander, road, fleet)
    new_amb = fleet.get(replan.plan.vehicle.agent_id)
    assert new_amb.mission.transport_route == replan.plan.route.transport_route
    assert road.current_routes[road_cid(road)]["revision"] == 0
