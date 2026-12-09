"""Trusted reconciliation of pre-loading route changes in the presentation runtime."""
from agents.emergency_vehicle import EmergencyVehicleAgent, TransportPhase
from agents.road_traffic import RoadTrafficAgent
from common.enums import AgentType, TaskStatus
from commander.transport_routes import ApproachRouteRecord
from simulation.route_sync import _matches


async def sync_approach(commander, plan_id):
    """Call after local road review and outside Commander operations."""
    decision = commander.decision
    async with decision._lock:
        state = commander.state
        plan = state.get_plan(plan_id)
        if plan.status != TaskStatus.CONFIRMED or not state.has_full_commitment_bundle(plan_id):
            raise ValueError("Approach requires a confirmed, committed plan")
        commitments = {c.agent: c for c in state.list_commitments(plan_id)}
        vc, rc = commitments[AgentType.EMERGENCY_VEHICLE], commitments[AgentType.ROAD_TRAFFIC]
        a, road = commander.registry.get(vc.agent_id), commander.registry.get(rc.agent_id)
        if not isinstance(a, EmergencyVehicleAgent) or not isinstance(road, RoadTrafficAgent):
            raise ValueError("Actual ambulance and road agents are required")
        m = a.mission
        if (m is None or not _matches(m, plan, vc) or m.patient_on_board or m.route_blocked
                or a.phase not in {TransportPhase.ASSIGNED, TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.AT_PICKUP}
                or m.route_agent_id != road.agent_id or m.hospital_id != plan.hospital.agent_id
                or m.hospital_location != plan.hospital.location):
            raise ValueError("A matching, drivable pre-loading mission is required")
        vk, rk = str(vc.commitment_id), str(rc.commitment_id)
        if (not a.ledger.is_active(vk) or not road.ledger.is_active(rk)
                or not _matches(a.ledger.get(vk), plan, vc) or not _matches(road.ledger.get(rk), plan, rc)):
            raise ValueError("Agent ledgers do not match Commander commitments")
        current = road.current_routes.get(rk)
        if (current is None or road.committed_routes.get(rk) != plan.route
                or current["revision"] != m.route_revision
                or current["pickup_route"] != m.pickup_route or current["pickup_eta"] != m.pickup_eta
                or current["transport_route"] != m.transport_route or current["transport_eta"] != m.transport_eta
                or road.progress.get(rk) != {"location": a.location, "pickup_completed": m.pickup_completed}):
            raise ValueError("Road and ambulance records disagree")
        nodes = a.remaining_nodes()
        if not nodes or road.network.blocked_segments(nodes):
            raise ValueError("Remaining route is blocked")
        record = ApproachRouteRecord(plan_id, m.route_revision, tuple(m.pickup_route),
                                     tuple(m.transport_route), a.location, m.pickup_completed,
                                     road.network.route_travel_time(nodes))
        if tuple(nodes) != record.remaining_route:
            raise ValueError("Remaining route disagrees with mission progress")
        return decision.updates.transport_routes.record_approach(
            record, closed_segments=decision.updates.closed_segments | road.network.closed_segments)
