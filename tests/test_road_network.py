import math

import networkx as nx
import pytest

from agents.locations import DEFAULT_LOCATIONS, LocationConfig
from agents.road_traffic import (
    DEFAULT_ROADS,
    RoadNetwork,
    RoadSpec,
    UnknownLocationError,
    UnknownRoadError,
    build_default_network,
    build_road_network,
)

S1, S2 = "STATION-AMB-01", "STATION-AMB-02"
A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"


@pytest.fixture
def network():
    return build_default_network()


# ==================================================
# Initialization
# ==================================================

def test_default_map_contains_all_required_locations(network):
    assert set(network.locations) == {S1, S2, A, B, C, H1, H2}
    assert set(network.locations) == set(DEFAULT_LOCATIONS.all_locations)


def test_default_map_is_directed_weighted_and_two_way(network):
    assert isinstance(network.graph, nx.DiGraph)
    assert len(network.roads()) == 2 * len(DEFAULT_ROADS)
    road = network.road(S1, A)
    assert road == {"origin": S1, "destination": A, "travel_time": 4.0,
                    "available": True, "closed": False}
    assert network.road(A, S1)["travel_time"] == 4.0
    assert network.closed_segments == set() and network.unavailable_segments == set()


def test_default_map_is_connected_with_alternatives(network):
    graph = network.graph
    assert nx.is_strongly_connected(graph)
    # No single road whose loss disconnects the map.
    assert list(nx.bridges(graph.to_undirected())) == []
    assert all(graph.out_degree(n) >= 2 for n in graph)


def test_graph_property_is_read_only(network):
    with pytest.raises(nx.NetworkXError):
        network.graph.add_edge("X", "Y")


def test_construction_validation():
    net = RoadNetwork()
    with pytest.raises(ValueError):
        net.add_location(" ")
    with pytest.raises(ValueError):
        net.add_road("X", "X", 1)
    for bad in (0, -1, math.inf, math.nan, True, "5"):
        with pytest.raises(ValueError):
            net.add_road("X", "Y", bad)
    net.add_road("X", "Y", 2, two_way=True)
    with pytest.raises(ValueError):
        net.add_road("Y", "X", 3)
    assert net.has_road("X", "Y") and net.has_road("Y", "X")


# ==================================================
# Shortest travel-time routing
# ==================================================

def test_shortest_route_uses_minimum_travel_time(network):
    route = network.shortest_route(A, H1)
    # Via ZONE-C (5 + 4 = 9) beats via ZONE-B (3 + 7 = 10).
    assert route.nodes == (A, C, H1)
    assert route.eta == 9.0 and route.feasible
    assert route.segments == ((A, C), (C, H1))


def test_multi_hop_route_beats_direct_road(network):
    # Direct ZONE-A -> HOSP-02 road takes 9; via ZONE-C takes 5 + 3 = 8.
    assert network.shortest_route(A, H2).nodes == (A, C, H2)
    assert network.shortest_route(A, H2).eta == 8.0


def test_alternative_route_selected_after_closure(network):
    network.close_road(A, C)
    route = network.shortest_route(A, H1)
    assert route.nodes == (A, B, H1) and route.eta == 10.0
    assert network.shortest_route(A, H2).nodes == (A, H2)


def test_pickup_route_calculation(network):
    trip = network.plan_trip(S1, A, H2)
    assert trip.pickup.nodes == (S1, A) and trip.pickup.eta == 4.0
    trip = network.plan_trip(S2, A, H2)
    assert trip.pickup.nodes == (S2, C, A) and trip.pickup.eta == 8.0


def test_hospital_transport_route_calculation(network):
    trip = network.plan_trip(S1, A, H1)
    assert trip.transport.nodes[0] == A and trip.transport.nodes[-1] == H1
    assert trip.transport.eta == 9.0
    assert trip.total_eta == 13.0 and trip.feasible and trip.reason is None


def test_same_origin_and_destination_is_zero_minutes(network):
    route = network.shortest_route(A, A)
    assert route.nodes == (A,) and route.eta == 0.0


def test_unknown_locations_raise(network):
    with pytest.raises(UnknownLocationError):
        network.shortest_route("NOWHERE", A)
    with pytest.raises(UnknownLocationError):
        network.plan_trip(S1, A, "NOWHERE")
    with pytest.raises(UnknownRoadError):
        network.close_road(S1, H1)


def test_unreachable_destination_is_infeasible():
    net = build_default_network()
    net.add_location("ISLAND")
    route = net.shortest_route(A, "ISLAND")
    assert not route.feasible and route.eta is None and route.nodes == ()
    assert "No open route" in route.reason


def test_closed_roads_are_never_used(network):
    for a, b in [(S1, A), (S1, B)]:
        network.close_road(a, b)
    trip = network.plan_trip(S1, A, H1)
    assert not trip.feasible and not trip.pickup.feasible
    assert trip.total_eta is None and S1 in trip.reason
    # Other vehicles are unaffected.
    assert network.plan_trip(S2, A, H1).feasible


def test_closures_are_directed(network):
    network.close_road(A, C)
    assert network.closed_segments == {(A, C)}
    assert network.is_usable(C, A) and not network.is_usable(A, C)
    assert network.shortest_route(C, A).nodes == (C, A)


def test_unavailable_roads_are_never_used(network):
    network.set_available(A, C, False)
    assert network.shortest_route(A, H1).nodes == (A, B, H1)
    assert network.unavailable_segments == {(A, C)}
    network.set_available(A, C, True)
    assert network.shortest_route(A, H1).nodes == (A, C, H1)


def test_reopening_restores_route_and_changes_are_reported(network):
    assert network.close_road(A, C) is True
    assert network.close_road(A, C) is False
    assert network.open_road(A, C) is True
    assert network.open_road(A, C) is False
    assert network.shortest_route(A, H1).nodes == (A, C, H1)


def test_travel_time_change_reroutes(network):
    network.set_travel_time(C, H1, 20)
    assert network.shortest_route(A, H1).nodes == (A, B, H1)


def test_blocked_segments_and_route_travel_time(network):
    assert network.blocked_segments([S1, A, C, H1]) == []
    assert network.route_travel_time([S1, A, C, H1]) == 13.0
    network.close_road(A, C)
    network.set_available(C, H1, False)
    assert network.blocked_segments([S1, A, C, H1]) == [
        f"road_closed:{A}->{C}", f"road_unavailable:{C}->{H1}"]
    assert network.blocked_segments([S1, H1]) == [f"no_road:{S1}->{H1}"]
    assert network.blocked_segments(["X"]) == ["unknown_location:X"]
    with pytest.raises(ValueError):
        network.route_travel_time([S1, A, C, H1])


# ==================================================
# Configurability
# ==================================================

def test_map_follows_central_location_config():
    config = LocationConfig(
        stations={"AMB-01": "DEPOT-N", "AMB-02": "DEPOT-S"},
        hospitals={"HOSP-01": "GENERAL", "HOSP-02": "CHILDRENS"},
        zones=("ZONE-A", "ZONE-B", "ZONE-C"))
    net = build_road_network(config)
    assert "DEPOT-N" in net.locations and S1 not in net.locations
    assert net.shortest_route("DEPOT-N", "ZONE-A").eta == 4.0


def test_custom_road_layout_and_bad_keys():
    roads = (RoadSpec("station:AMB-01", "zone:ZONE-A", 2, two_way=False),)
    net = build_road_network(DEFAULT_LOCATIONS, roads)
    assert net.has_road(S1, A) and not net.has_road(A, S1)
    with pytest.raises(KeyError):
        build_road_network(DEFAULT_LOCATIONS, (RoadSpec("zone:ZONE-Q", "zone:ZONE-A", 1),))
    with pytest.raises(ValueError):
        build_road_network(DEFAULT_LOCATIONS, (RoadSpec("ZONE-A", "zone:ZONE-B", 1),))


def test_snapshot_is_serializable(network):
    import json
    network.close_road(A, C)
    snap = network.snapshot()
    json.dumps(snap)
    assert snap["closed_segments"] == [[A, C]]
