"""Opt-in four-station metropolitan layout; legacy layouts are unchanged."""
from simulation import metro_layout as metro

STATIONS = {**metro.STATIONS, 'AMB-03': 'STATION-AMB-03', 'AMB-04': 'STATION-AMB-04'}
POSITIONS = {**metro.POSITIONS, 'STATION-AMB-03': (590, 320), 'STATION-AMB-04': (1270, 395)}
ROADS = metro.ROADS + (
    ('STATION-AMB-03', 'ZONE-A', 5), ('STATION-AMB-03', 'ZONE-C', 4),
    ('STATION-AMB-03', 'LOCATION-HOSP-02', 5),
    ('STATION-AMB-04', 'ZONE-E', 3), ('STATION-AMB-04', 'ZONE-F', 4),
    ('STATION-AMB-04', 'ZONE-H', 4),
)


def layout():
    return {**metro.layout(), 'positions': {n: list(p) for n,p in POSITIONS.items()},
            'road_count': len(ROADS), 'ambulance_count': len(STATIONS)}
