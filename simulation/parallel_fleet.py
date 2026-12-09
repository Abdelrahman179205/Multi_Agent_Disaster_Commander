"""Explicit opt-in fleet construction. No changes to Member 3's default two-vehicle contract."""
from agents.emergency_vehicle.agent import EmergencyVehicleAgent
from agents.emergency_vehicle.fleet import AmbulanceFleet
from agents.member3_integration import Member3Integration
from agents.road_traffic import RoadTrafficAgent
from agents.route_supervisor import RouteSupervisor
from agents.flush_guard import FlushGuard


class FourAmbulanceFleet(AmbulanceFleet):
    def __init__(self, ambulances):
        ambulances = tuple(ambulances)
        if (len(ambulances) != 4 or not all(isinstance(a, EmergencyVehicleAgent) for a in ambulances)
                or len({a.agent_id for a in ambulances}) != 4 or len({id(a) for a in ambulances}) != 4):
            raise ValueError('The metropolitan fleet requires four distinct ambulance agents')
        self._ambulances = {a.agent_id: a for a in ambulances}
        self.flush_guard = None


class ParallelMember3(Member3Integration):
    @classmethod
    def build(cls, commander, locations, network):
        fleet = FourAmbulanceFleet(EmergencyVehicleAgent(a, s, commander_id=commander.agent_id)
                                   for a,s in locations.stations.items())
        road = RoadTrafficAgent('ROAD-01', network, commander_id=commander.agent_id)
        ids = [a.agent_id for a in fleet] + [road.agent_id]
        if commander.agent_id in ids or any(commander.registry.exists(i) for i in ids):
            raise ValueError('Fleet registration conflicts with existing agent IDs')
        guard = FlushGuard(commander)
        guard.watch(*fleet, road)
        supervisor = RouteSupervisor(road, fleet)
        integration = cls(commander, fleet, road, supervisor, guard)
        for a in (*fleet, road):
            a.update_sink = integration._deliver
            a.flush_guard = guard
        fleet.flush_guard = supervisor.flush_guard = guard
        fleet.register_with(commander)
        commander.register_agent(road)
        problems = integration.wiring_problems()
        if problems:
            raise RuntimeError('; '.join(problems))
        return integration

    def wiring_problems(self):
        # The original check hardcodes two. All identity and guard checks stay.
        problems = [p for p in super().wiring_problems() if p != 'fleet must contain exactly two ambulances']
        if len(self.fleet) != 4:
            problems.append('parallel fleet must contain exactly four ambulances')
        return problems
