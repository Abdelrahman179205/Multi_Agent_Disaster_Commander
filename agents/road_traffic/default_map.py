"""Default city road map for the initial scenario (Member 3).

Roads are described by location *keys* rather than raw names, and the
keys are resolved through agents.locations.LocationConfig. Changing a
station or hospital name therefore only requires a new LocationConfig;
replacing the whole layout only requires a different road list.

Key forms:
    "station:<vehicle_id>"   -> LocationConfig.station_for(vehicle_id)
    "hospital:<hospital_id>" -> LocationConfig.hospital_location(hospital_id)
    "zone:<zone name>"       -> the zone itself (must be in LocationConfig.zones)

Default layout (every road is two-way; travel time in simulated minutes):

    STATION-AMB-01   - ZONE-A             4
    STATION-AMB-01   - ZONE-B             3
    STATION-AMB-02   - ZONE-C             3
    STATION-AMB-02   - ZONE-B             6
    ZONE-A           - ZONE-B             3
    ZONE-A           - ZONE-C             5
    ZONE-B           - ZONE-C             4
    ZONE-B           - LOCATION-HOSP-01   7
    ZONE-C           - LOCATION-HOSP-01   4
    ZONE-C           - LOCATION-HOSP-02   3
    ZONE-A           - LOCATION-HOSP-02   9
    LOCATION-HOSP-01 - LOCATION-HOSP-02   5

Every location has at least two independent ways in and out, so a single
closure always leaves an alternative route.
"""

from dataclasses import dataclass

from agents.locations import DEFAULT_LOCATIONS, LocationConfig
from agents.road_traffic.network import RoadNetwork


@dataclass(frozen=True)
class RoadSpec:
    origin: str
    destination: str
    travel_time: float
    two_way: bool = True


DEFAULT_ROADS: tuple[RoadSpec, ...] = (
    RoadSpec("station:AMB-01", "zone:ZONE-A", 4),
    RoadSpec("station:AMB-01", "zone:ZONE-B", 3),
    RoadSpec("station:AMB-02", "zone:ZONE-C", 3),
    RoadSpec("station:AMB-02", "zone:ZONE-B", 6),
    RoadSpec("zone:ZONE-A", "zone:ZONE-B", 3),
    RoadSpec("zone:ZONE-A", "zone:ZONE-C", 5),
    RoadSpec("zone:ZONE-B", "zone:ZONE-C", 4),
    RoadSpec("zone:ZONE-B", "hospital:HOSP-01", 7),
    RoadSpec("zone:ZONE-C", "hospital:HOSP-01", 4),
    RoadSpec("zone:ZONE-C", "hospital:HOSP-02", 3),
    RoadSpec("zone:ZONE-A", "hospital:HOSP-02", 9),
    RoadSpec("hospital:HOSP-01", "hospital:HOSP-02", 5),
)


def resolve_location(key: str, locations: LocationConfig) -> str:
    kind, sep, name = key.partition(":")
    if not sep or not name:
        raise ValueError(f"Invalid location key: {key!r}")
    if kind == "station":
        return locations.station_for(name)
    if kind == "hospital":
        return locations.hospital_location(name)
    if kind == "zone":
        if name not in locations.zones:
            raise KeyError(f"Zone not configured: {name}")
        return name
    raise ValueError(f"Unknown location kind in key: {key!r}")


def build_road_network(
    locations: LocationConfig = DEFAULT_LOCATIONS,
    roads: tuple[RoadSpec, ...] = DEFAULT_ROADS,
) -> RoadNetwork:
    """Build a road network for the given locations and road layout."""
    network = RoadNetwork()
    for location in locations.all_locations:
        network.add_location(location)
    for spec in roads:
        network.add_road(
            resolve_location(spec.origin, locations),
            resolve_location(spec.destination, locations),
            spec.travel_time,
            two_way=spec.two_way,
        )
    return network


def build_default_network() -> RoadNetwork:
    return build_road_network(DEFAULT_LOCATIONS, DEFAULT_ROADS)
