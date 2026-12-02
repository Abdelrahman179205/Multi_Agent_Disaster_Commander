"""Centralized, configurable location names for Member 3's agents.

The initial values match the mock agents used by the Commander tests and
the evaluation benchmark (STATION-AMB-0x, ZONE-A, LOCATION-HOSP-0x).

Hospital locations are owned by the Hospital Agent (Member 4). They are
listed here only so that routes and ambulance missions can be aligned
with them; when the real Hospital Agent defines its own locations, build
a new LocationConfig instead of editing agent code.
"""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


def _check_identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a non-empty, trimmed identifier")
    return value


@dataclass(frozen=True)
class LocationConfig:
    """Immutable set of named locations used by vehicles and roads."""

    stations: Mapping[str, str]
    hospitals: Mapping[str, str]
    zones: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        stations = {
            _check_identifier(k, "Vehicle ID"): _check_identifier(v, "Station location")
            for k, v in dict(self.stations).items()
        }
        hospitals = {
            _check_identifier(k, "Hospital ID"): _check_identifier(v, "Hospital location")
            for k, v in dict(self.hospitals).items()
        }
        zones = tuple(_check_identifier(z, "Zone") for z in self.zones)

        if len(set(zones)) != len(zones):
            raise ValueError("Duplicate zone names")

        named = list(stations.values()) + list(hospitals.values()) + list(zones)
        if len(set(named)) != len(named):
            raise ValueError("Station, hospital and zone locations must be distinct")

        object.__setattr__(self, "stations", MappingProxyType(stations))
        object.__setattr__(self, "hospitals", MappingProxyType(hospitals))
        object.__setattr__(self, "zones", zones)

    def station_for(self, vehicle_id: str) -> str:
        try:
            return self.stations[vehicle_id]
        except KeyError as exc:
            raise KeyError(f"No station configured for vehicle {vehicle_id}") from exc

    def hospital_location(self, hospital_id: str) -> str:
        try:
            return self.hospitals[hospital_id]
        except KeyError as exc:
            raise KeyError(f"No location configured for hospital {hospital_id}") from exc

    @property
    def all_locations(self) -> tuple[str, ...]:
        return (*self.stations.values(), *self.zones, *self.hospitals.values())


DEFAULT_LOCATIONS = LocationConfig(
    stations={
        "AMB-01": "STATION-AMB-01",
        "AMB-02": "STATION-AMB-02",
    },
    hospitals={
        "HOSP-01": "LOCATION-HOSP-01",
        "HOSP-02": "LOCATION-HOSP-02",
    },
    zones=("ZONE-A", "ZONE-B", "ZONE-C"),
)
