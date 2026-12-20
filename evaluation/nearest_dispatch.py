"""Baseline: nearest-available dispatch without any coordination.

Each patient gets the nearest free rescue team and the nearest free ambulance in
the order of the reports, then goes to the nearest hospital. Nobody asks the
hospital for a bed or the road agent for closures after the first one. A closed
road or a full hospital is discovered on arrival.

``staged=False``  drives straight into the scene, as a plain nearest rule would.
``staged=True``   waits one road away until the scene is declared safe.

It uses the same map, service times, teams, beds and mid-run events as the
Commander, so both can be compared on the same seed.
"""
from dataclasses import dataclass, field

import networkx as nx
import simpy

from simulation.generated_district import CREWS
from simulation.metro_layout import HOSPITAL_LOCATIONS, HOSPITALS
from simulation.parallel_city import ParallelCity
from simulation.parallel_layout import STATIONS
from simulation.scenario import (AMBULANCE_REPAIR_MINUTES, HANDOVER_MINUTES, LOAD_MINUTES, MITIGATION_MINUTES,
                                 TIME_LIMIT, road_graph)


@dataclass
class Result:
    reported: dict = field(default_factory=dict)
    handed_over: dict = field(default_factory=dict)
    unsafe_entries: int = 0
    turned_away: int = 0          # arrived at a hospital without a bed
    closed_roads_met: int = 0


class NearestDispatch:
    def __init__(self, district, events=(), *, staged=False):
        self.staged = staged
        self.district = district
        self.env = simpy.Environment()
        self.truth = road_graph(district, [district["closed"]])
        self.known = self.truth.copy()           # the first closure is announced to everyone
        city = ParallelCity(roads=district["roads"])
        self.teams = {t.agent_id: dict(node=city.team_locations[t.agent_id], free=True, minutes=t.extraction_eta)
                      for t in city.teams.values()}
        self.ambulances = {a: dict(node=n, free=True, broken=None) for a, n in STATIONS.items()}
        self.crews = {u: dict(node=n, kinds=k, free=True) for u, (n, k) in CREWS.items()}
        extra = district.get("extra_hospitals", {})
        self.hospitals = {h: dict(node=HOSPITAL_LOCATIONS.get(h, f"LOCATION-{h}"), beds=b)
                          for h, (_, b) in {**HOSPITALS, **extra}.items()}
        self.scenes = {}
        self.result = Result()
        self.queue = []
        self.changed = self.env.event()
        calls = [*district["calls"], *(e["call"] for e in events if "call" in e)]
        self.expected = sum(len(c["patients"]) for c in calls)
        for call in district["calls"]:
            self.open(call)
        self.env.process(self.dispatch())
        for event in events:
            self.env.process(self.event(event))

    def notify(self):
        self.changed.succeed()
        self.changed = self.env.event()

    def path(self, a, b):
        return nx.shortest_path(self.known, a, b, weight="weight")

    def minutes(self, a, b):
        return nx.shortest_path_length(self.known, a, b, weight="weight")

    def open(self, call):
        cid = call["id"]
        self.scenes[cid] = dict(zone=call["zone"], kind=call["kind"], safe=False, clear=self.env.event(), working=False)
        for patient, _ in call["patients"]:
            self.result.reported[patient] = self.env.now
            self.queue.append((patient, cid))
        self.env.process(self.mitigate(cid))

    def mitigate(self, cid):
        scene = self.scenes[cid]
        while True:
            free = [(self.minutes(c["node"], scene["zone"]), u) for u, c in self.crews.items()
                    if c["free"] and scene["kind"] in c["kinds"]]
            if free:
                break
            yield self.changed
        crew = self.crews[min(free)[1]]
        crew["free"] = False
        yield from self.drive(crew, scene["zone"])
        yield self.env.timeout(MITIGATION_MINUTES[scene["kind"]])
        if scene["kind"] == "tanker_explosion":
            yield self.env.timeout(MITIGATION_MINUTES["spill"])
        crew["free"] = scene["safe"] = True
        scene["clear"].succeed()
        self.notify()

    def drive(self, unit, target, stop_before=False):
        """Drive with the known map. A road that closed is noticed only when reaching it."""
        while unit["node"] != target:
            route = self.path(unit["node"], target)
            if stop_before and len(route) == 2:
                return
            a, b = route[:2]
            if not self.truth.has_edge(a, b):
                self.result.closed_roads_met += 1
                self.known.remove_edge(a, b)
                continue
            yield self.env.timeout(self.truth[a][b]["weight"])
            unit["node"] = b

    def enter(self, unit, scene):
        if self.staged:
            while True:
                yield from self.drive(unit, scene["zone"], stop_before=True)
                if scene["safe"]:
                    break
                yield scene["clear"]
        yield from self.drive(unit, scene["zone"])
        if not scene["safe"]:
            self.result.unsafe_entries += 1

    def dispatch(self):
        while True:
            while self.queue:
                patient, cid = self.queue[0]
                zone = self.scenes[cid]["zone"]
                teams = [(self.minutes(t["node"], zone), k) for k, t in self.teams.items() if t["free"]]
                units = [(self.minutes(a["node"], zone), k) for k, a in self.ambulances.items()
                         if a["free"] and not a["broken"]]
                if not teams or not units:
                    break
                self.queue.pop(0)
                team, unit = self.teams[min(teams)[1]], self.ambulances[min(units)[1]]
                team["free"] = unit["free"] = False
                ready = self.env.event()
                self.env.process(self.rescue(team, cid, ready))
                self.env.process(self.transport(unit, patient, cid, ready))
            yield self.changed

    def rescue(self, team, cid, ready):
        scene = self.scenes[cid]
        yield from self.enter(team, scene)
        left = team["minutes"]
        while left > 0:
            if self.staged and not scene["safe"]:
                yield scene["clear"]
                left = team["minutes"]
                continue
            yield self.env.timeout(1)
            left -= 1
        ready.succeed()
        team["free"] = True
        self.notify()

    def transport(self, unit, patient, cid, ready):
        scene = self.scenes[cid]
        yield from self.enter(unit, scene)
        if unit["broken"]:
            unit = yield from self.replace(unit, scene["zone"])
        yield ready
        if self.staged and not scene["safe"]:
            yield scene["clear"]
        yield self.env.timeout(LOAD_MINUTES)
        tried = set()
        while True:
            options = [(self.minutes(unit["node"], h["node"]), k) for k, h in self.hospitals.items() if k not in tried]
            if not options:
                unit["free"] = True
                return                                  # nobody accepts the patient
            name = min(options)[1]
            hospital = self.hospitals[name]
            while unit["node"] != hospital["node"]:
                if unit["broken"]:
                    unit = yield from self.replace(unit, unit["node"])
                    yield self.env.timeout(LOAD_MINUTES)
                route = self.path(unit["node"], hospital["node"])
                yield from self.drive(unit, route[1])
            if hospital["beds"] > 0:
                break
            self.result.turned_away += 1
            tried.add(name)
        hospital["beds"] -= 1
        yield self.env.timeout(HANDOVER_MINUTES)
        self.result.handed_over[patient] = self.env.now
        unit["free"] = True
        self.notify()

    def replace(self, broken, place):
        """The crew calls for the nearest free ambulance."""
        while True:
            free = [(self.minutes(a["node"], place), k) for k, a in self.ambulances.items()
                    if a["free"] and not a["broken"]]
            if free:
                break
            yield self.changed
        unit = self.ambulances[min(free)[1]]
        unit["free"] = False
        yield from self.drive(unit, place)
        return unit

    def event(self, event):
        yield self.env.timeout(event["minute"])
        kind = event["kind"]
        if kind == "road_closed" and self.truth.has_edge(*event["road"]):
            self.truth.remove_edge(*event["road"])
        elif kind in ("hospital_full", "stale_capacity"):
            self.hospitals[event["hospital"]]["beds"] = 0
        elif kind == "new_incident":
            self.open(event["call"])
            self.notify()
        elif kind == "hazard_returns":
            scene = next(iter(self.scenes.values()))
            if scene["safe"] and len(self.result.handed_over) < len(self.district["calls"][0]["patients"]):
                scene.update(safe=False, clear=self.env.event())
                inside = sum(u["node"] == scene["zone"] and not u["free"]
                             for u in [*self.teams.values(), *self.ambulances.values()])
                if not self.staged:
                    self.result.unsafe_entries += inside     # they keep working in the hazard
                self.env.process(self.mitigate(next(iter(self.scenes))))
        elif kind == "ambulance_failed":
            unit = self.ambulances[event["ambulance"]]
            unit["broken"] = True
            yield self.env.timeout(AMBULANCE_REPAIR_MINUTES)
            unit.update(broken=None, free=True)
            self.notify()

    def run(self):
        while self.env.peek() <= TIME_LIMIT and len(self.result.handed_over) < self.expected:
            self.env.step()
        return self.result
