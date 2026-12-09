"""Configuration-only checks, runnable without the agent runtime."""
import networkx as nx
import pytest
from simulation.metro_layout import (ROADS, POSITIONS, STATIONS, ZONES, HOSPITALS,
                                      HOSPITAL_LOCATIONS, WIDTH, HEIGHT, MAX_PATIENTS, layout)


def graph():
    g=nx.DiGraph()
    g.add_nodes_from(POSITIONS)
    for a,b,t in ROADS:
        g.add_edge(a,b,weight=t)
        g.add_edge(b,a,weight=t)
    return g


def test_all_real_nodes_have_unique_positions():
    assert set(POSITIONS)==set(STATIONS.values())|set(ZONES)|set(HOSPITAL_LOCATIONS.values())
    assert len(POSITIONS)==15 and len(set(POSITIONS.values()))==15
    assert all(70<=x<=WIDTH-70 and 90<=y<=HEIGHT-90 for x,y in POSITIONS.values())


def test_positive_unique_road_costs():
    assert len(ROADS)==28
    assert all(a in POSITIONS and b in POSITIONS and a!=b and t>0 for a,b,t in ROADS)
    assert len({frozenset((a,b)) for a,b,_ in ROADS})==28
    assert graph().number_of_edges()==56


def test_all_nodes_reachable_even_after_one_directed_closure():
    g=graph()
    assert nx.is_strongly_connected(g)
    for a,b in list(g.edges):
        broken=g.copy();broken.remove_edge(a,b)
        assert nx.is_strongly_connected(broken), (a,b)


def test_original_weighted_decision_preserved():
    g=graph()
    assert nx.shortest_path(g,'ZONE-A','LOCATION-HOSP-02',weight='weight')==['ZONE-A','ZONE-C','LOCATION-HOSP-02']
    assert nx.shortest_path_length(g,'ZONE-A','LOCATION-HOSP-02',weight='weight')==8
    assert g['ZONE-A']['LOCATION-HOSP-02']['weight']==9


def test_capacity_for_largest_scenario_after_one_hospital_closes():
    # Even if every patient were nonurgent, capacity remaining above one
    # urgent reserve per open hospital covers the selected 12 patients.
    assert len(HOSPITALS)==5 and sum(b for _,b in HOSPITALS.values())==24
    for closed in HOSPITALS:
        assert sum(b-1 for h,(_,b) in HOSPITALS.items() if h!=closed)>=MAX_PATIENTS
    assert layout()['max_patients']==12
