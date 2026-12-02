"""The two-ambulance fleet for the initial scenario (Member 3).

The fleet is only a convenience container. Each ambulance remains an
independent EmergencyVehicleAgent that the Commander registers, negotiates
with and commits separately.
"""

from collections.abc import Iterator

from agents.emergency_vehicle.agent import EmergencyVehicleAgent, UpdateSink
from agents.locations import DEFAULT_LOCATIONS, LocationConfig

FLEET_SIZE = 2


class AmbulanceFleet:
    """Exactly two independent ambulance agents."""

    def __init__(self, ambulances: list[EmergencyVehicleAgent] | tuple[EmergencyVehicleAgent, ...]):
        ambulances = tuple(ambulances)
        if len(ambulances) != FLEET_SIZE:
            raise ValueError(f"The fleet must contain exactly {FLEET_SIZE} ambulances")
        if not all(isinstance(a, EmergencyVehicleAgent) for a in ambulances):
            raise TypeError("Fleet members must be EmergencyVehicleAgent instances")
        ids = [a.agent_id for a in ambulances]
        if len(set(ids)) != FLEET_SIZE:
            raise ValueError("Ambulance IDs must be unique")
        if len({id(a) for a in ambulances}) != FLEET_SIZE:
            raise ValueError("Each ambulance must be a separate agent instance")
        self._ambulances = {a.agent_id: a for a in ambulances}
        # Optional shared deadlock guard (agents.flush_guard.FlushGuard).
        self.flush_guard = None

    @property
    def agents(self) -> tuple[EmergencyVehicleAgent, ...]:
        return tuple(self._ambulances.values())

    def get(self, agent_id: str) -> EmergencyVehicleAgent:
        try:
            return self._ambulances[agent_id]
        except KeyError as exc:
            raise KeyError(f"Unknown ambulance: {agent_id}") from exc

    def available(self) -> list[EmergencyVehicleAgent]:
        return [a for a in self._ambulances.values() if a.is_available_for_assignment]

    def register_with(self, commander) -> None:
        """Register each ambulance with the Commander as its own agent."""
        for ambulance in self._ambulances.values():
            if ambulance.commander_id != commander.agent_id:
                raise ValueError(
                    f"{ambulance.agent_id} reports to {ambulance.commander_id}, "
                    f"not {commander.agent_id}")
        for ambulance in self._ambulances.values():
            commander.register_agent(ambulance)

    async def flush_updates(self) -> list:
        """Flush each ambulance in turn; each ambulance also checks the guard."""
        if self.flush_guard is not None:
            self.flush_guard.check("fleet status flush")
        results = []
        for ambulance in self._ambulances.values():
            if ambulance.outbox:
                results.extend(await ambulance.flush_updates())
        return results

    def snapshot(self) -> list[dict]:
        return [a.snapshot() for a in self._ambulances.values()]

    def __iter__(self) -> Iterator[EmergencyVehicleAgent]:
        return iter(self._ambulances.values())

    def __len__(self) -> int:
        return len(self._ambulances)


def create_ambulance_fleet(
    locations: LocationConfig = DEFAULT_LOCATIONS,
    *,
    commander_id: str = "CMD-01",
    update_sink: UpdateSink | None = None,
) -> AmbulanceFleet:
    """Create the scenario's two ambulances at their configured stations.

    Pass update_sink=commander.process_update to let flush_updates()
    deliver status updates to the Commander.
    """
    if len(locations.stations) != FLEET_SIZE:
        raise ValueError(
            f"Location config must define exactly {FLEET_SIZE} ambulance stations")
    return AmbulanceFleet([
        EmergencyVehicleAgent(
            vehicle_id,
            station,
            commander_id=commander_id,
            update_sink=update_sink,
        )
        for vehicle_id, station in locations.stations.items()
    ])
