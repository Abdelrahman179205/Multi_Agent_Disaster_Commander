"""One incident per exercise, with a connected street grid and a local detour."""
import random
import secrets

import networkx as nx

from simulation.parallel_layout import POSITIONS, STATIONS
from simulation.metro_layout import ZONES

KINDS = {"fire": "Fire", "gas_leak": "Gas leak", "structural_collapse": "Building collapse",
         "electrical": "Electrical incident", "flooding": "Flooding",
         "tanker_explosion": "Petrol tanker explosion"}
CLOSURES = {
    "tanker_explosion": "A burning petrol tanker is blocking the road",
    "fire": "Firefighters need space to work",
    "gas_leak": "Gas is leaking nearby",
    "structural_collapse": "Rubble is blocking the road",
    "electrical": "A power line has fallen",
    "flooding": "Water has covered the road",
}
CREWS = {
    "ENGINE-1": (STATIONS["AMB-01"], ["fire", "gas_leak", "electrical", "tanker_explosion"]),
    "ENGINE-2": (STATIONS["AMB-03"], ["fire", "gas_leak", "electrical", "tanker_explosion"]),
    "TECH-1": (STATIONS["AMB-02"], ["structural_collapse", "flooding"]),
    "TECH-2": (STATIONS["AMB-04"], ["structural_collapse", "flooding"]),
}


def generate(seed=None):
    seed = secrets.randbits(48) if seed is None else seed
    rng = random.Random(seed)
    nodes = sorted(POSITIONS)
    rng.shuffle(nodes)
    grid = nx.grid_2d_graph(5, 4)
    grid.remove_nodes_from(rng.sample([(0, 0), (0, 3), (4, 0), (4, 3)], 3))
    # Vary the blocks but keep a detour available for every possible closure.
    edges = list(grid.edges)
    rng.shuffle(edges)
    for a, b in edges[:6]:
        grid.remove_edge(a, b)
        if not nx.is_connected(grid) or nx.has_bridges(grid):
            grid.add_edge(a, b)
    cells = dict(zip(grid, nodes))
    xs = [65, *(65 + i * 144 + rng.randint(-18, 18) for i in range(1, 4)), 641]
    ys = [50, 146 + rng.randint(-10, 10), 242 + rng.randint(-10, 10), 338]
    points = {node: (xs[x], ys[y]) for (x, y), node in cells.items()}
    graph = nx.relabel_nodes(grid, cells)
    # Separate stream keeps layout and incident sampling independent of traffic.
    traffic = random.Random(f"traffic:{seed}")
    for a, b in graph.edges:
        distance = sum(abs(u - v) for u, v in zip(points[a], points[b]))
        graph[a][b]['weight'] = max(1, round(distance / 44)) + traffic.randint(0, 3)
    roads = list(graph.edges.data('weight'))
    zone, kind = rng.choice(ZONES), rng.choice(list(KINDS))
    # Block the last street on the closest suitable crew's original approach.
    bases = [base for base, skills in CREWS.values() if kind in skills]
    routes = [nx.shortest_path(graph, base, zone, weight='weight') for base in bases]
    approach = min(routes, key=lambda path: nx.path_weight(graph, path, 'weight'))
    patients = [(f'PAT-{i+1:03}', rng.choice(['critical', 'high', 'medium', 'low']))
                for i in range(rng.randint(2, 5))]
    call = dict(id='CALL-01', zone=zone, kind=kind, reported_at=0, patients=patients)
    if kind == 'tanker_explosion':
        # The wreck is midway down the closed street. Stage at its zone end.
        call['road'] = (approach[-2], zone)
    return dict(seed=seed, points=points, roads=roads, calls=[call],
                closed=(approach[-2], zone), obstacle=CLOSURES[kind])
