from dataclasses import dataclass
from types import SimpleNamespace as N
import networkx as nx
from simulation.parallel_layout import STATIONS, POSITIONS, ROADS, layout
from simulation.parallel_policy import hospital_first, patient_order

@dataclass(frozen=True)
class Rank:
    rank: int
    plan: object


def test_hospital_first_then_original_response_rank():
    rows = [Rank(i,N(route=N(transport_eta=t),hospital=N(agent_id=h))) for i,t,h in [(1,9,'H1'),(2,8,'H2'),(3,8,'H3')]]
    ranked = hospital_first(rows)
    assert [r.plan.hospital.agent_id for r in ranked] == ['H2','H3','H1']
    assert [r.rank for r in ranked] == [1,2,3]


def test_priority_and_delivered_filter():
    rows = [N(patient_id=f'P{i}',priority=N(value=p),delivered=d) for i,p,d in [(1,'medium',False),(2,'critical',False),(3,'high',True),(4,'high',False)]]
    assert [p.patient_id for p in patient_order(rows)] == ['P2','P4','P1']


def test_four_stations_and_map_coverage():
    assert len(STATIONS)==4 and len(POSITIONS)==17 and len(ROADS)==34
    assert len(set(POSITIONS.values()))==len(POSITIONS)
    assert layout()['ambulance_count']==4
    graph=nx.DiGraph()
    for a,b,t in ROADS:
        assert a in POSITIONS and b in POSITIONS and t>0
        graph.add_edge(a,b,weight=t);graph.add_edge(b,a,weight=t)
    assert set(graph)==set(POSITIONS) and graph.number_of_edges()==68
    for a,b in list(graph.edges):
        copy=graph.copy();copy.remove_edge(a,b)
        assert nx.is_strongly_connected(copy)
    assert nx.shortest_path_length(graph,'ZONE-A','LOCATION-HOSP-02',weight='weight')==8
