"""Scenario settings: service times, mid-run events, and configuration changes.

Events are fixed by the seed and the map alone. They never depend on what the
Commander decides, so two policies (or the nearest-ambulance baseline) face
exactly the same incident.
"""
import copy
import json
import random
from pathlib import Path

import networkx as nx

from simulation.generated_district import CREWS
from simulation.metro_layout import HOSPITAL_LOCATIONS, ZONES
from simulation.parallel_layout import STATIONS

CONFIG = Path(__file__).resolve().parents[1] / "config" / "dispatch.json"

# Simulated minutes.
MITIGATION_MINUTES = {"fire": 12, "gas_leak": 8, "electrical": 6, "structural_collapse": 15,
                      "flooding": 14, "tanker_explosion": 12, "spill": 8}
LOAD_MINUTES = 2
HANDOVER_MINUTES = 3
AMBULANCE_REPAIR_MINUTES = 45
SILENCE_MINUTES = 20
TIME_LIMIT = 360

EVENT_SETS = {
    "none": [],
    "road_closed": ["road_closed"],
    "hospital_full": ["hospital_full"],
    "road_then_hospital": ["road_closed", "hospital_full"],
    "ambulance_failed": ["ambulance_failed"],
    "hazard_returns": ["hazard_returns"],
    "new_incident": ["new_incident"],
    "stale_capacity": ["stale_capacity"],
    "agent_silent": ["agent_silent"],
}


def road_graph(district, closed=()):
    graph = nx.Graph()
    graph.add_weighted_edges_from(district["roads"])
    graph.remove_edges_from([e for e in closed if graph.has_edge(*e)])
    return graph


def scene_clear_minute(district):
    """Earliest minute at which the first scene can be safe (nearest suitable crew)."""
    call = district["calls"][0]
    distance = nx.single_source_dijkstra_path_length(
        road_graph(district, [district["closed"]]), call["zone"])
    travel = min(distance[base] for base, kinds in CREWS.values() if call["kind"] in kinds)
    extra = MITIGATION_MINUTES["spill"] if call["kind"] == "tanker_explosion" else 0
    return travel + MITIGATION_MINUTES[call["kind"]] + extra


def schedule(district, kinds):
    """Give each event a minute and a target chosen from the map only."""
    rng = random.Random(f"events:{district['seed']}")
    zone = district["calls"][0]["zone"]
    closed = [district["closed"]]
    graph = road_graph(district, closed)
    clear = scene_clear_minute(district)
    places = {**HOSPITAL_LOCATIONS, **{h: f"LOCATION-{h}" for h in district.get("extra_hospitals", {})}}
    distance = nx.single_source_dijkstra_path_length(graph, zone)
    hospitals = sorted(places, key=lambda h: (distance[places[h]], h))
    events, offset = [], 0
    for kind in kinds:
        offset += rng.randint(3, 8)
        event = dict(kind=kind, minute=clear + offset)
        if kind == "road_closed":
            path = nx.shortest_path(graph, zone, places[hospitals[0]], weight="weight")
            for edge in reversed(list(zip(path, path[1:]))):
                trial = road_graph(district, [*closed, edge])
                if nx.is_connected(trial):
                    event["road"] = edge
                    closed.append(edge)
                    break
            else:
                continue
        elif kind in ("hospital_full", "stale_capacity"):
            event["hospital"] = hospitals[0]
        elif kind == "agent_silent":
            event.update(agent=hospitals[0], minute=max(0, clear - 1))
        elif kind == "ambulance_failed":
            event["ambulance"] = min(STATIONS, key=lambda a: (distance[STATIONS[a]], a))
        elif kind == "new_incident":
            other = rng.choice([z for z in ZONES if z != zone])
            count = rng.randint(1, 2)
            first = len(district["calls"][0]["patients"]) + 1
            event["call"] = dict(
                id="CALL-02", zone=other, kind=rng.choice(["fire", "gas_leak", "electrical", "flooding"]),
                reported_at=event["minute"],
                patients=[(f"PAT-{first + i:03}", rng.choice(["critical", "high", "medium", "low"]))
                          for i in range(count)])
        events.append(event)
    return events


def demo_events(district):
    """Live demo: a road closes, the nearest hospital fills up, then one surprise."""
    rng = random.Random(f"demo:{district['seed']}")
    surprise = rng.choice(["ambulance_failed", "hazard_returns", "new_incident", "stale_capacity"])
    return schedule(district, ["road_closed", "hospital_full", surprise])


def with_patients(district, count):
    """Same map and incident with a different number of patients."""
    district = copy.deepcopy(district)
    call = district["calls"][0]
    rng = random.Random(f"patients:{district['seed']}")
    people = list(call["patients"])
    while len(people) < count:
        people.append((f"PAT-{len(people) + 1:03}", rng.choice(["critical", "high", "medium", "low"])))
    call["patients"] = people[:count]
    return district


def with_hospital(district, hospital_id, name, beds):
    """Add one hospital on a free corner of the map. Existing roads do not change."""
    district = copy.deepcopy(district)
    node = f"LOCATION-{hospital_id}"
    if node in district["points"]:
        raise ValueError(f"{hospital_id} already exists")
    if type(beds) is not int or beds < 1:
        raise ValueError("A hospital needs at least one bed")
    xs = sorted({x for x, _ in district["points"].values()})
    ys = sorted({y for _, y in district["points"].values()})
    used = set(district["points"].values())
    corner = next(((x, y) for x in (xs[0], xs[-1]) for y in (ys[0], ys[-1]) if (x, y) not in used), None)
    if corner is None:
        raise ValueError("The map has no free corner for another hospital")
    near = [(xs[1] if corner[0] == xs[0] else xs[-2], corner[1]),
            (corner[0], ys[1] if corner[1] == ys[0] else ys[-2])]
    nodes = {p: n for n, p in district["points"].items()}
    district["points"][node] = corner
    district["roads"] = list(district["roads"]) + [
        (nodes[p], node, max(1, round((abs(p[0] - corner[0]) + abs(p[1] - corner[1])) / 44)))
        for p in near if p in nodes]
    district["extra_hospitals"] = {**district.get("extra_hospitals", {}), hospital_id: (name, beds)}
    return district


def load_config(path=CONFIG):
    """Read config/dispatch.json. A missing file means the default city."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    return {"extra_hospitals": data.get("extra_hospitals", []), "events": bool(data.get("events", True))}


def configured(district, config):
    for row in config["extra_hospitals"]:
        district = with_hospital(district, row["id"], row["name"], row["beds"])
    return district
