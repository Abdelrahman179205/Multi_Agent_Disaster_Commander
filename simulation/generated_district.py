"""Seeded, connected street networks with separately reported incidents."""
import math
import random
import secrets

import networkx as nx

from simulation.parallel_layout import POSITIONS
from simulation.metro_layout import ZONES

KINDS = {"fire": "Fire", "gas_leak": "Gas leak", "structural_collapse": "Building collapse",
         "electrical": "Electrical incident", "flooding": "Flooding"}


def generate(seed=None):
    seed = secrets.randbits(48) if seed is None else seed
    rng = random.Random(seed)
    nodes = sorted(POSITIONS)
    rng.shuffle(nodes)
    cells = [(x, y) for y in range(4) for x in range(5)]
    rng.shuffle(cells)
    points = {node: (65 + x*144 + rng.randrange(-15, 16), 50 + y*96 + rng.randrange(-11, 12))
              for node, (x, y) in zip(nodes, cells)}
    graph = nx.complete_graph(nodes)
    for a, b in graph.edges:
        graph[a][b]['weight'] = math.dist(points[a], points[b])
    street = nx.minimum_spanning_tree(graph)
    extras = sorted((e for e in graph.edges if not street.has_edge(*e)),
                    key=lambda e: graph.edges[e]['weight'] * rng.uniform(.75, 1.25))[:8]
    roads = [(a,b,max(1, round(graph[a][b]['weight']/44))) for a,b in [*street.edges, *extras]]
    count = rng.randint(2, 4)
    calls = []
    patient = 0
    for i, (zone, kind) in enumerate(zip(rng.sample(ZONES, count), rng.sample(list(KINDS), count))):
        patients = []
        for _ in range(rng.randint(1, 3)):
            patient += 1
            patients.append((f'PAT-{patient:03}', rng.choice(['critical','high','medium','low'])))
        calls.append(dict(id=f'CALL-{i+1:02}', zone=zone, kind=kind,
                          reported_at=0 if i == 0 else rng.randint(1, 5), patients=patients))
    return dict(seed=seed, points=points, roads=roads, calls=calls, closed=rng.choice(extras),
                obstacle=rng.choice(['Debris on road', 'Surface flooding', 'Damaged pavement']))
