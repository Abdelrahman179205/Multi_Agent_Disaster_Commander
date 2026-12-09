"""Use the verified scheduler with a larger, real agent environment."""
from agents.locations import LocationConfig
from agents.road_traffic.network import RoadNetwork
from agents.hospital.models import HospitalProfile
from simulation.audited_runtime import AuditedCommandCenter
from simulation.metro_layout import (MAX_PATIENTS, STATIONS, ZONES, HOSPITALS,
                                    HOSPITAL_LOCATIONS, ROADS, layout)


def build_metro_network():
    network = RoadNetwork()
    locations = LocationConfig(stations=STATIONS, hospitals=HOSPITAL_LOCATIONS, zones=ZONES)
    for node in locations.all_locations:
        network.add_location(node)
    for a,b,minutes in ROADS:
        network.add_road(a,b,minutes,two_way=True)
    return network


class ExpandedCity(AuditedCommandCenter):
    max_patients = MAX_PATIENTS

    def __init__(self):
        locations = LocationConfig(stations=STATIONS, hospitals=HOSPITAL_LOCATIONS, zones=ZONES)
        profiles = {hid: HospitalProfile(hospital_id=hid, location=HOSPITAL_LOCATIONS[hid],
                                         total_beds=beds, urgent_reserve=1, name=name)
                    for hid,(name,beds) in HOSPITALS.items()}
        super().__init__(locations=locations, network=build_metro_network(), hospital_profiles=profiles)

    def snapshot(self):
        return {**super().snapshot(), "city_layout": layout(), "scenario": "expanded_city"}
