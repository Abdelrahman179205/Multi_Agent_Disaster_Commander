"""Expanded scenario data. Positions are schematic, road weights are simulated minutes."""
MAX_PATIENTS = 12
STATIONS = {"AMB-01": "STATION-AMB-01", "AMB-02": "STATION-AMB-02"}
ZONES = tuple(f"ZONE-{letter}" for letter in "ABCDEFGH")
HOSPITALS = {
    "HOSP-01": ("Central Trauma Hospital", 3),
    "HOSP-02": ("General Hospital", 2),
    "HOSP-03": ("North Medical Center", 6),
    "HOSP-04": ("East District Hospital", 6),
    "HOSP-05": ("South Regional Hospital", 7),
}
HOSPITAL_LOCATIONS = {name: f"LOCATION-{name}" for name in HOSPITALS}
WIDTH, HEIGHT = 1600, 800
POSITIONS = {
    "STATION-AMB-01": (105, 150), "STATION-AMB-02": (105, 645),
    "ZONE-A": (390, 150), "ZONE-B": (275, 420), "ZONE-C": (590, 645),
    "LOCATION-HOSP-01": (840, 645), "LOCATION-HOSP-02": (840, 150),
    "ZONE-D": (1050, 150), "ZONE-E": (1050, 395), "ZONE-F": (1270, 150),
    "ZONE-G": (1050, 645), "ZONE-H": (1270, 645),
    "LOCATION-HOSP-03": (1480, 150), "LOCATION-HOSP-04": (1480, 395),
    "LOCATION-HOSP-05": (1480, 645),
}
# Preserve all original road weights. Add connections to eastern districts.
# Each tuple defines two directed edges with equal initial travel costs.
ROADS = (
    ("STATION-AMB-01", "ZONE-A", 4), ("STATION-AMB-01", "ZONE-B", 3),
    ("STATION-AMB-02", "ZONE-C", 3), ("STATION-AMB-02", "ZONE-B", 6),
    ("ZONE-A", "ZONE-B", 3), ("ZONE-A", "ZONE-C", 5),
    ("ZONE-B", "ZONE-C", 4), ("ZONE-B", "LOCATION-HOSP-01", 7),
    ("ZONE-C", "LOCATION-HOSP-01", 4), ("ZONE-C", "LOCATION-HOSP-02", 3),
    ("ZONE-A", "LOCATION-HOSP-02", 9), ("LOCATION-HOSP-01", "LOCATION-HOSP-02", 5),
    ("LOCATION-HOSP-02", "ZONE-D", 4), ("ZONE-D", "ZONE-F", 4),
    ("ZONE-D", "ZONE-E", 3), ("ZONE-E", "ZONE-G", 4),
    ("LOCATION-HOSP-01", "ZONE-G", 4), ("ZONE-G", "ZONE-H", 4),
    ("ZONE-F", "LOCATION-HOSP-03", 3), ("ZONE-F", "LOCATION-HOSP-04", 5),
    ("ZONE-E", "LOCATION-HOSP-04", 5), ("ZONE-H", "LOCATION-HOSP-05", 3),
    ("ZONE-H", "LOCATION-HOSP-04", 5), ("LOCATION-HOSP-03", "LOCATION-HOSP-04", 4),
    ("LOCATION-HOSP-04", "LOCATION-HOSP-05", 4), ("ZONE-E", "ZONE-F", 5),
    ("ZONE-E", "ZONE-H", 5), ("LOCATION-HOSP-02", "ZONE-E", 6),
)


def layout():
    return {"width": WIDTH, "height": HEIGHT,
            "positions": {n: list(p) for n,p in POSITIONS.items()},
            "max_patients": MAX_PATIENTS,
            "hospital_count": len(HOSPITALS), "road_count": len(ROADS),
            "zone_count": len(ZONES), "initial_beds": sum(b for _,b in HOSPITALS.values())}
