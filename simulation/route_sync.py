"""Reconcile the two actual agents after Member3Integration.flush().

No new network message actions; this is a trusted in-process adapter.
"""
from uuid import UUID

from agents.emergency_vehicle import EmergencyVehicleAgent, TransportPhase
from agents.road_traffic import RoadTrafficAgent
from common.enums import AgentType, TaskStatus
from commander.core import Commander
from commander.transport_routes import TransportRouteRecord


def _matches(entry, plan, commitment) -> bool:
    return (entry.commitment_id == str(commitment.commitment_id)
            and entry.plan_id == str(plan.plan_id)
            and entry.proposal_id == str(commitment.proposal_id)
            and entry.case_id == plan.case_id
            and entry.patient_id == plan.patient_id
            and entry.conversation_id == plan.conversation_id)


async def sync_transport_route(commander: Commander, plan_id: UUID) -> TransportRouteRecord:
    """Record a drivable post-pickup route agreed by ambulance and road agent.

    Call outside agent exchanges, after flushing Member 3's updates. A blocked,
    inconsistent or unconfirmed mission cannot clear the Commander's warnings.
    """
    decision = commander.decision
    state = commander.state
    async with decision._lock:
        plan = state.get_plan(plan_id)
        if plan.status != TaskStatus.CONFIRMED or not state.has_full_commitment_bundle(plan_id):
            raise ValueError("Route synchronization requires a confirmed, committed plan")
        commitments = {c.agent: c for c in state.list_commitments(plan_id)}
        vc = commitments[AgentType.EMERGENCY_VEHICLE]
        rc = commitments[AgentType.ROAD_TRAFFIC]
        ambulance = commander.registry.get(vc.agent_id)
        road = commander.registry.get(rc.agent_id)
        if not isinstance(ambulance, EmergencyVehicleAgent) or not isinstance(road, RoadTrafficAgent):
            raise ValueError("Actual ambulance and road agents are required")
        mission = ambulance.mission
        if (mission is None or not _matches(mission, plan, vc)
                or not mission.pickup_completed or not mission.patient_on_board
                or ambulance.phase not in {TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL}
                or mission.route_agent_id != road.agent_id
                or mission.hospital_id != plan.hospital.agent_id
                or mission.hospital_location != plan.hospital.location):
            raise ValueError("A matching patient transport mission is required")
        if mission.route_blocked:
            raise ValueError("Ambulance mission is blocked")
        vehicle_key, road_key = str(vc.commitment_id), str(rc.commitment_id)
        if (not ambulance.ledger.is_active(vehicle_key) or not road.ledger.is_active(road_key)
                or not _matches(ambulance.ledger.get(vehicle_key), plan, vc)
                or not _matches(road.ledger.get(road_key), plan, rc)):
            raise ValueError("Agent ledgers do not match the Commander commitments")
        current = road.current_routes.get(road_key)
        progress = road.progress.get(road_key)
        if (current is None or progress is None or road.committed_routes.get(road_key) != plan.route
                or current["revision"] != mission.route_revision
                or current["transport_route"] != mission.transport_route
                or current["transport_eta"] != mission.transport_eta
                or progress != {"location": ambulance.location, "pickup_completed": True}):
            raise ValueError("Road and ambulance records disagree; flush and reconcile first")
        if mission.route_revision > 0:
            if not mission.route_updates:
                raise ValueError("Missing local route revision history")
            latest = mission.route_updates[-1]
            if (latest.revision != mission.route_revision
                    or latest.transport_route != mission.transport_route
                    or latest.transport_eta != mission.transport_eta):
                raise ValueError("Local route revision history disagrees with mission")
        if ambulance.location not in mission.transport_route:
            raise ValueError("Ambulance location is not on the transport route")
        remaining = mission.transport_route[mission.transport_route.index(ambulance.location):]
        if road.network.blocked_segments(remaining):
            raise ValueError("Remaining transport route is blocked")
        return decision.updates.transport_routes.record(
            plan_id, revision=mission.route_revision, route=mission.transport_route,
            location=ambulance.location, remaining_eta=road.network.route_travel_time(remaining),
            closed_segments=decision.updates.closed_segments,
        )
