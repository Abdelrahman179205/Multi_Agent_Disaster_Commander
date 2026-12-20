"""Autonomous response exercise on a simulated clock.

One Commander, the real agents, and one SimPy clock in minutes. Crews, rescue
teams and ambulances all move at the same time; each movement takes the travel
time of its road. ``step()`` plays the next few minutes and returns one frame
for the map. Agent negotiation is asynchronous and takes no simulated time.
"""
import asyncio
from collections import Counter
from dataclasses import dataclass

import networkx as nx
from simpy import Interrupt

from agents.emergency_vehicle import TransportPhase
from agents.incident_mitigation.models import HazardType, MitigationState
from commander.ranking import PlanRanker, RankedPlan
from commander.repair import PlanRepair
from commander.trace import EventType
from common.enums import AgentStatus, AgentType, MessageType, TaskStatus
from common.models import Incident, Patient
from simulation.clock import Clock
from simulation.generated_district import CREWS, KINDS, generate
from simulation.parallel_capacity import capacity_view
from simulation.parallel_city import ParallelCity
from simulation.scenario import (
    AMBULANCE_REPAIR_MINUTES, HANDOVER_MINUTES, LOAD_MINUTES, MITIGATION_MINUTES,
    SILENCE_MINUTES, TIME_LIMIT, schedule,
)

MITIGATION = {
    "tanker_explosion": "Firefighters are putting out the tanker fire",
    "fire": "Firefighters are putting out the fire",
    "gas_leak": "Firefighters are stopping the gas leak",
    "electrical": "Firefighters are shutting off power",
    "structural_collapse": "Crews are stabilizing the building",
    "flooding": "Crews are pumping out floodwater",
}
FRAME_MINUTES = 6          # longest stretch of simulated time in one frame
CLOSE_CHOICES = 5          # offers within this many minutes of the best are a real choice
URGENCY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
OPERATOR_ACTIONS = {
    "road_closed": "Close a road on the route",
    "hospital_full": "Selected hospital loses its beds",
    "ambulance_failed": "Ambulance breaks down",
    "rescue_failed": "Rescue team cannot continue",
    "hazard_returns": "Hazard returns",
    "new_incident": "Second incident",
    "agent_silent": "A hospital stops answering",
    "stale_capacity": "A hospital reports old bed numbers",
    "late_reply": "A late message tries to restore a cancelled bed",
    "all_hospitals_full": "Every hospital is full",
    "reopen_roads": "Reopen closed roads",
    "restore_beds": "Hospitals open beds again",
}


@dataclass(frozen=True)
class Policy:
    """Decision rules that can be switched off one by one for evaluation."""
    name: str
    staging: bool = True           # free units wait next to the scene while it is cleared
    total_time: bool = True        # rank by the whole response, not by the nearest hospital
    recovery: bool = True          # react when a booking breaks
    partial_repair: bool = True    # replace only the broken booking; else release all four


REVISED = Policy("revised")
EARLIER = Policy("earlier", staging=False, total_time=False, recovery=False, partial_repair=False)


class ResponseRanker(PlanRanker):
    """Rank by the estimated minute of handover, including the rescue team's own drive."""

    def __init__(self, validator, estimate):
        super().__init__(validator)
        self.estimate = estimate

    def rank(self, candidates):
        rows = [(self.estimate(r.plan), r.rank, r.plan) for r in super().rank(candidates)]
        rows = sorted((r for r in rows if r[0] is not None), key=lambda r: r[:2])
        return [RankedPlan(i, plan, eta, self.calculate_utility(eta))
                for i, (eta, _, plan) in enumerate(rows, 1)]


class AutonomousDispatch:
    def __init__(self, planner, *, seed=None, district=None, policy=REVISED, events=(),
                 reply_timeout=1.0):
        self.district = district or generate(seed)
        self.policy = policy
        self.city = ParallelCity(roads=self.district['roads'],
                                 extra_hospitals=self.district.get('extra_hospitals'))
        self.commander = self.city.commander
        self.planner = planner
        self.network = self.city.member3.road.network
        self.clock = Clock()
        self.commander.trace.clock = lambda: self.clock.now
        self.commander.router.default_timeout = reply_timeout
        decision = self.commander.decision
        decision.plan_selector = self.choose_transport
        decision.negotiator.counter_offers = policy.partial_repair
        if policy.total_time:
            decision.ranker = ResponseRanker(decision.validator, self.remaining_minutes)
        self.repair = PlanRepair(decision)
        self.repair.estimate = self.remaining_minutes

        self.tick = 0
        self.log = []
        self.calls = {}
        self.crews = {unit: dict(node=base, types=skills, call=None)
                      for unit, (base, skills) in CREWS.items()}
        self.response_plans = {}       # call -> latest written plan, with its revision number
        self.reported = {}             # patient -> minute of the report
        self.handed_over = {}          # patient -> minute of the confirmed handover
        self.promised = {}             # patient -> handover minute estimated at the first booking
        self.unresolved = {}           # patient -> why nobody can help yet
        self.disruptions = []          # one record per event, with its effect on bookings
        self.violations = []           # safety or capacity rules that were really broken
        self.counts = Counter()
        self.requests = []             # operator actions waiting for the next step
        self.events = [dict(e) for e in events]
        self.done = False
        self.waiting_for_operator = False

        self._partial = {}             # unit -> (from, to, minutes already driven)
        self._legs = {}                # unit -> (from, to, start, end)
        self._staging = {}             # unit -> (process, call)
        self._missions = {}            # plan -> its two running processes
        self._ready = {}               # patient -> event: out of danger
        self._broken = {}              # plan -> {part that still needs a replacement: reason}
        self._custody = {}             # plan -> broken ambulance that still holds the patient
        self._crew_wake = {}
        self._changed = self.clock.event()
        self._dirty = True
        self._silent, self._stale = set(), set()
        self._pause = False
        self._idle_reported = False
        for hospital in self.city.member4.hospitals:
            hospital.surge_beds = 1 if policy.partial_repair else 0
            self._watch(hospital)
        for call in self.district['calls']:
            self.publish(call)

    # ---------------------------------------------------------------- records

    def record(self, actor, text, kind, node, *, origin=None, reason=None, route=None,
               vehicle=None, patient=None, **extra):
        event = dict(tick=self.tick, minute=round(self.clock.now, 1), actor=actor, text=text,
                     kind=kind, node=node)
        if origin is not None:
            event["origin"] = origin
            if kind in {"travel", "approach"}:
                event["minutes"] = self.network.road(origin, node)["travel_time"]
        if route:
            event["route"] = list(route)
            event["minutes"] = self.network.route_travel_time(route)
        for name, value in dict(vehicle=vehicle, reason=reason, patient=patient, **extra).items():
            if value:
                event[name] = value
        if actor == "Commander":
            how = getattr(self.planner, "last", None)
            how = how if isinstance(how, dict) else {}
            event["source"] = how.get("source", "rules")
            event["model"] = how.get("model", self.planner.model)
            if how.get("analysis"):
                event["analysis"] = how["analysis"]
            if how.get("seconds"):
                event["seconds"] = how["seconds"]
            if how.get("corrected") and kind in ("assess", "replan"):
                event["corrected"] = how["corrected"]
        self.log.append(event)
        return event

    def publish(self, item):
        agent = self.city.member2.agent
        cid, zone = item['id'], item['zone']
        patients = [Patient(patient_id=p, priority=v, location=zone) for p, v in item['patients']]
        incident = Incident(case_id=cid, location=zone, description=KINDS[item['kind']], patients=patients)
        self.city.member2.open_incident(incident)
        hazards = [cid + '-H']
        if item['kind'] == 'tanker_explosion':
            agent.report_hazard(cid, HazardType.FIRE, [zone], hazard_id=cid + '-H')
            agent.report_hazard(cid, HazardType.CHEMICAL, [zone], hazard_id=cid + '-SPILL')
            hazards.append(cid + '-SPILL')
        else:
            agent.report_hazard(cid, HazardType(item['kind']), [zone], hazard_id=cid + '-H')
        agent.add_entry_route(cid, cid + '-ENTRY', zone)
        for p in patients:
            agent.add_victim_report(cid, zone, patient_id=p.patient_id, priority=p.priority)
            self.reported[p.patient_id] = self.clock.now
            self._ready[p.patient_id] = self.clock.event()
        self.calls[cid] = dict(id=cid, zone=zone, kind=item['kind'], stage='Reported',
                               priorities=[p.priority.value for p in patients])
        place = f"in {zone}"
        if 'road' in item:
            self.calls[cid]['road'] = item['road']
            place = f"between {item['road'][0]} and {zone}. Crews will meet at {zone}"
        self.record('Dispatch', f"{incident.description} reported {place}. {len(patients)} "
                    + ("person needs" if len(patients) == 1 else "people need") + " help.", "report", zone)
        return cid

    def situation(self):
        return dict(minute=self.clock.now, calls=list(self.calls.values()),
                    units={a.agent_id: a.location for a in self.city.member3.fleet},
                    closed_roads=sorted(self.network.closed_segments),
                    free_beds={h.agent_id: h.available_beds for h in self.city.member4.hospitals})

    def audit(self, ok, text):
        """Independent check of ground truth, not of what an agent believes."""
        if not ok:
            self.violations.append(dict(minute=self.clock.now, text=text))

    def scene_is_dangerous(self, cid):
        return any(h.state != MitigationState.NEUTRALISED
                   for h in self.city.member2.agent.scene(cid).hazards.values())

    def is_safe(self, cid):
        return self.commander.is_safe_access(cid, self.calls[cid]['zone'])

    async def flush(self):
        await self.city.flush()
        for h in self.city.member4.hospitals:
            self.audit(h.occupied_beds + h.held_beds <= h.total_beds, f"{h.agent_id} is over capacity")
        self.monitor()

    def monitor(self):
        """Find bookings that an agent cancelled on its own, whatever the cause."""
        for plan in self.confirmed():
            ticket = self.city._destination(plan)
            if (not ticket.authorized and not ticket.admitted
                    and "hospital" not in self._broken.get(plan.plan_id, {})):
                self._broken.setdefault(plan.plan_id, {})["hospital"] = f"{plan.hospital.agent_id} withdrew the bed"
                self.counts["reservations_expired"] += 1
                self.notify()

    def confirmed(self):
        return [p for p in self.commander.state.list_plans() if p.status == TaskStatus.CONFIRMED]

    def plan(self, plan_id):
        return self.commander.state.get_plan(plan_id)

    def patient(self, plan):
        return self.commander.state.get_patient(plan.case_id, plan.patient_id)

    def ambulance(self, plan):
        return self.city.member3.fleet.get(plan.vehicle.agent_id)

    def notify(self):
        """Something changed: waiting patients and broken plans are looked at again."""
        self._dirty = True
        if not self._changed.triggered:
            self._changed.succeed()
        self._changed = self.clock.event()

    # ---------------------------------------------------------------- estimates

    def _drive_minutes(self, unit, route):
        """Minutes left to drive a route, counting a road that is already half driven."""
        total = self.network.route_travel_time(route)
        leg = self._legs.get(unit)
        if leg:
            a, b, start, _ = leg
            done = self.clock.now - start
        elif unit in self._partial:
            a, b, done = self._partial[unit]
        else:
            return total
        if len(route) > 1 and (a, b) == (route[0], route[1]):
            return total - done
        return total + done

    def remaining_minutes(self, plan):
        """Estimated minutes until the confirmed handover if this plan is followed."""
        patient = self.patient(plan)
        team = plan.rescue.agent_id
        mission = self._missions.get(plan.plan_id, {})
        aboard = self._custody.get(plan.plan_id) is not None or any(
            a.mission and a.mission.patient_id == plan.patient_id and a.mission.patient_on_board
            for a in self.city.member3.fleet)
        if patient.extracted:
            rescue = 0
        elif mission.get("team") == team and mission.get("free_at") is not None:
            rescue = max(0, mission["free_at"] - self.clock.now)
        else:
            path = self.network.shortest_route(self.city.team_locations[team], patient.location)
            if not path.feasible:
                return None
            rescue = self._drive_minutes(team, path.nodes) + plan.rescue.extraction_eta
        own = self.ambulance(plan)
        pickup_route, transport = plan.route.pickup_route, plan.route.transport_eta
        if (own.mission and own.mission.plan_id == str(plan.plan_id)
                and self.plan(plan.plan_id).route.proposal_id == plan.route.proposal_id):
            # Already under way: use the roads it follows now, not the first route.
            if own.mission.route_blocked:
                return float(TIME_LIMIT)
            left, rest = own.remaining_route()
            pickup_route = left or [own.location]
            transport = self.network.route_travel_time(rest)
        pickup = self._drive_minutes(plan.vehicle.agent_id, pickup_route)
        same = any(a.agent_id == plan.vehicle.agent_id and a.mission and a.mission.patient_on_board
                   for a in self.city.member3.fleet)
        load = 0 if aboard and same else LOAD_MINUTES
        return max(rescue, pickup) + load + transport + HANDOVER_MINUTES

    # ---------------------------------------------------------------- reasoning

    async def write_plan(self, cid, trigger):
        """Observe, reason and plan. The plan sets the crew, the order and the backup."""
        call = self.calls[cid]
        zone = call['zone']
        people = [p for p in self.commander.state.get_incident(cid).patients if not p.delivered]
        if not people:
            return None
        crews = [dict(unit=u, eta=self.network.shortest_route(c['node'], zone).eta)
                 for u, c in self.crews.items() if c['call'] is None and call['kind'] in c['types']
                 ] if call['stage'] == 'Reported' else []
        facts = dict(
            trigger=trigger, minute=self.clock.now,
            incident=dict(kind=call['kind'], zone=zone, stage=call['stage']),
            patients=[dict(patient=p.patient_id, priority=p.priority.value) for p in people],
            crews=crews,
            hospitals=[dict(hospital=h.agent_id, free_beds=h.available_beds,
                            eta=self.network.shortest_route(zone, h.location).eta)
                       for h in self.city.member4.hospitals],
            free_ambulances=len(self.city.member3.fleet.available()),
            closed_roads=len(self.network.closed_segments) // 2,
            changes_so_far=[d["text"] for d in self.disruptions[-3:]])
        plan = await self.planner.plan(facts)
        old = self.response_plans.get(cid)
        revision = old["revision"] + 1 if old else 1
        self.response_plans[cid] = {**plan, "revision": revision, "trigger": trigger,
                                    "minute": self.clock.now}
        text = ("Help " + ", then ".join(plan["patient_order"])
                + f". Backup hospital: {plan['backup_hospital']}.")
        if plan["crew"]:
            text = f"{plan['crew']} clears {zone} first. " + text
        self.record("Commander", text, "replan" if old else "assess", zone, reason=plan["reasoning"],
                    plan=self.response_plans[cid], call=cid)
        return plan

    def waiting(self):
        """Patients without a confirmed plan, most urgent first, then in the planned order."""
        booked = {(p.case_id, p.patient_id) for p in self.confirmed()}
        rows = []
        for incident in self.commander.state.list_incidents():
            order = self.response_plans.get(incident.case_id, {}).get("patient_order", [])
            for p in incident.patients:
                if not p.delivered and (incident.case_id, p.patient_id) not in booked:
                    place = order.index(p.patient_id) if p.patient_id in order else len(order)
                    rows.append((URGENCY[p.priority.value], place, p.patient_id, incident.case_id, p))
        return [(cid, p) for *_, cid, p in sorted(rows, key=lambda r: r[:3])]

    async def choose_transport(self, patient, ranked):
        if self.policy.total_time:
            choices, seen = [], set()
            for r in ranked:
                key = r.plan.vehicle.agent_id, r.plan.hospital.agent_id
                if r.estimated_eta <= ranked[0].estimated_eta + CLOSE_CHOICES and key not in seen:
                    seen.add(key)
                    choices.append(r)
            choices = choices[:5]
        else:
            best = ranked[0].plan.route.transport_eta
            choices = [r for r in ranked if r.plan.route.transport_eta == best]
        backup = {p["backup_hospital"] for p in self.response_plans.values()}
        rows = [dict(ambulance=r.plan.vehicle.agent_id, hospital=r.plan.hospital.agent_id,
                     rescue=r.plan.rescue.agent_id, pickup_eta=r.plan.route.pickup_eta,
                     transport_eta=r.plan.route.transport_eta, total_eta=round(r.estimated_eta, 1),
                     free_beds=r.plan.hospital.available_beds,
                     planned_backup=r.plan.hospital.agent_id in backup)
                for r in choices]
        task = f"Assign an ambulance, rescue team and bed for {patient.patient_id} at {patient.location} ({patient.priority.value})."
        i, note = await self.planner.choose(task, self.situation(), rows)
        row = rows[i]
        self.record('Commander', f"Send {row['rescue']} and {row['ambulance']} to help {patient.patient_id}, "
                    f"then go to {row['hospital']}. Expected handover in {row['total_eta']:g} min.",
                    "plan", patient.location, reason=note, patient=patient.patient_id,
                    options=[dict(row, chosen=n == i) for n, row in enumerate(rows)])
        return choices[i]

    async def review_assignments(self, new_calls):
        """A new call can change an en-route assignment before a crew arrives."""
        for unit, crew in self.crews.items():
            cid = crew['call']
            if cid is None:
                continue
            current = self.calls[cid]
            if current['stage'] != 'Crew en route' or crew['node'] == current['zone']:
                continue
            alternatives = [self.calls[key] for key in sorted(new_calls)
                            if self.calls[key]['stage'] == 'Reported' and self.calls[key]['kind'] in crew['types']]
            if not alternatives:
                continue
            choices = [dict(call=c['id'], kind=c['kind'], priorities=c['priorities'],
                            eta=self.network.shortest_route(crew['node'], c['zone']).eta)
                       for c in [current, *alternatives]]
            i, note = await self.planner.choose(
                f"New call received. Keep {unit} on {cid} or divert it to another listed incident?",
                self.situation(), choices)
            target = choices[i]['call']
            if target != cid:
                current['stage'] = 'Reported'
                self.calls[target]['stage'] = 'Crew en route'
                crew['call'] = target
            self.record('Commander', f"{unit}: {'continue to' if target == cid else 'divert to'} {target}.",
                        "review", self.calls[target]["zone"], reason=note)

    async def dispatch_crews(self):
        """Send a free crew to each open incident, as planned when that crew is still free."""
        while True:
            rows = [dict(unit=unit, call=c['id'], incident=c['kind'], zone=c['zone'],
                         eta=self.network.shortest_route(crew['node'], c['zone']).eta)
                    for unit, crew in self.crews.items() if crew['call'] is None
                    for c in self.calls.values() if c['stage'] == 'Reported' and c['kind'] in crew['types']]
            if not rows:
                return
            planned = [r for r in rows if self.response_plans.get(r['call'], {}).get('crew') == r['unit']]
            if planned:
                row, note = planned[0], "The plan selected this crew: " + self.response_plans[
                    planned[0]['call']]["reasoning"]
            else:
                i, note = await self.planner.choose(
                    "Prioritize an open incident and dispatch a compatible mitigation unit.",
                    self.situation(), rows)
                row = rows[i]
            crew = self.crews[row['unit']]
            crew['call'] = row['call']
            self.calls[row['call']]['stage'] = 'Crew en route'
            route = self.network.shortest_route(crew['node'], row['zone'])
            if len(route.nodes) > 1:
                self.record('Commander', f"{row['unit']} is on the way to {row['zone']} ({route.eta:g} min).",
                            "dispatch", row["zone"], reason=note, route=route.nodes)
            else:
                self.record('Commander', f"{row['unit']} is still in {row['zone']} and starts again.",
                            "dispatch", row["zone"], reason=note)
            wake = self._crew_wake.pop(row['unit'], None)
            if wake:
                wake.succeed()

    # ---------------------------------------------------------------- movement

    def drive(self, unit, a, b):
        """Drive one road. Returns False if the road closed and the unit turned back."""
        minutes = weight = self.network.road(a, b)["travel_time"]
        self.audit(self.network.is_usable(a, b), f"{unit} entered the closed road {a}-{b}")
        before = self._partial.pop(unit, None)
        if before:
            minutes = weight - before[2] if before[:2] == (a, b) else weight + before[2]
        start = self.clock.now - (weight - minutes)
        self._legs[unit] = (a, b, start, self.clock.now + minutes)
        try:
            yield self.clock.wait(minutes)
        except Interrupt as stop:
            driven = max(0, self.clock.now - start)
            self._legs.pop(unit, None)
            if stop.cause != "road closed":
                self._partial[unit] = (a, b, driven)
                raise
            yield self.clock.wait(driven)
            return False
        self._legs.pop(unit, None)
        return True

    def stage_unit(self, unit, cid):
        """A free unit waits one road away from the scene. It never enters before clearance."""
        zone = self.calls[cid]['zone']
        ambulance = None if unit.startswith("RES") else self.city.member3.fleet.get(unit)
        try:
            while True:
                at = ambulance.location if ambulance else self.city.team_locations[unit]
                path = self.network.shortest_route(at, zone).nodes
                if len(path) <= 2 or (ambulance and not ambulance.is_available_for_assignment):
                    return
                if not (yield from self.drive(unit, at, path[1])):
                    continue
                if ambulance:
                    ambulance.reposition(path[1])
                else:
                    self.city.team_locations[unit] = path[1]
                self.record(unit, f"Moving closer to {zone}. {at} → {path[1]}",
                            "travel" if ambulance else "approach", path[1], origin=at)
        except Interrupt:
            return
        finally:
            if self._staging.get(unit, (None,))[0] is self.clock.env.active_process:
                del self._staging[unit]

    def stage(self, cid, count):
        zone = self.calls[cid]['zone']
        free = [(a.agent_id, a.location) for a in self.city.member3.fleet if a.is_available_for_assignment]
        teams = [(t.agent_id, self.city.team_locations[t.agent_id]) for t in self.city.teams.values()
                 if t.available]
        for group in (free, teams):
            near = sorted((self.network.shortest_route(at, zone).eta, unit) for unit, at in group
                          if unit not in self._staging)
            for _, unit in near[:count]:
                self._staging[unit] = (self.clock.start(self.stage_unit(unit, cid)), cid)

    def stop_staging(self, unit):
        entry = self._staging.pop(unit, None)
        if entry and entry[0].is_alive:
            entry[0].interrupt("assigned")

    def crew_process(self, unit):
        agent, crew = self.city.member2.agent, self.crews[unit]
        while True:
            cid = crew['call']
            if cid is None:
                self._crew_wake[unit] = self.clock.event()
                yield self._crew_wake[unit]
                continue
            c = self.calls[cid]
            if crew['node'] != c['zone']:
                origin = crew['node']
                nxt = self.network.shortest_route(origin, c['zone']).nodes[1]
                if (yield from self.drive(unit, origin, nxt)):
                    crew['node'] = nxt
                    self.record(unit, f"Driving from {origin} to {nxt} for {cid}", "travel", nxt, origin=origin)
                    if nxt == self.calls[crew['call']]['zone']:
                        self.record(unit, f"Arrived in {nxt}.", "arrival", nxt)
                continue
            hazards = [h for h in agent.scene(cid).hazards.values() if h.state != MitigationState.NEUTRALISED]
            for hazard in sorted(hazards, key=lambda h: h.hazard_id):
                spill = hazard.hazard_id.endswith('-SPILL')
                agent.start_mitigation(cid, hazard.hazard_id)
                c['stage'] = 'Containing spill' if spill else 'Mitigating'
                text = ("The fire is out. Crews are containing spilled petrol. Ambulances must wait."
                        if spill else f"{MITIGATION[c['kind']]} in {c['zone']}.")
                self.record(unit, text, "spill" if spill else "mitigate", c['zone'])
                yield self.clock.call(self.flush)
                yield self.clock.wait(MITIGATION_MINUTES["spill" if spill else c['kind']])
                agent.complete_mitigation(cid, hazard.hazard_id)
            agent.clear_zone(cid, c['zone'])
            c['stage'] = 'Scene cleared'
            crew['call'] = None
            self.record(unit, f"{c['zone']} is now safe for rescue teams and ambulances.", "clear", c["zone"])
            yield self.clock.call(self.flush)
            yield self.clock.call(self.dispatch_crews)
            self.notify()

    # ---------------------------------------------------------------- missions

    def rescue_process(self, plan_id):
        plan = self.plan(plan_id)
        cid, zone = plan.case_id, self.patient(plan).location
        team = self.city.teams[plan.rescue.agent_id]
        mission = self._missions.get(plan_id)
        if mission is None:                           # cancelled before it began
            return
        mission.update(team=team.agent_id, free_at=None)
        if self.patient(plan).extracted:
            return
        try:
            while True:
                at = self.city.team_locations[team.agent_id]
                if at != zone:
                    nxt = self.network.shortest_route(at, zone).nodes[1]
                    if nxt == zone and not self.is_safe(cid):
                        yield self._changed
                        continue
                    if (yield from self.drive(team.agent_id, at, nxt)):
                        if nxt == zone and not self.is_safe(cid):
                            self._partial[team.agent_id] = (at, nxt, self.network.road(at, nxt)["travel_time"])
                            continue
                        self.city.team_locations[team.agent_id] = nxt
                        self.record(team.agent_id, f"Approaching {plan.patient_id} via {nxt}", "approach", nxt,
                                    origin=at)
                elif not self.is_safe(cid) or plan_id in self._broken:
                    yield self._changed       # work starts only with a safe scene and a complete plan
                else:
                    break
            self.audit(not self.scene_is_dangerous(cid), f"{team.agent_id} started work in a dangerous scene")
            yield self.clock.call(lambda: self.city.execution.begin_rescue(plan_id, sim_time=self.clock.now))
            yield self.clock.call(self.flush)
            mission["free_at"] = self.clock.now + plan.rescue.extraction_eta
            self.record(team.agent_id, f"Helping {plan.patient_id} reach safety.", "extract", zone,
                        patient=plan.patient_id)
            yield self.clock.wait(plan.rescue.extraction_eta)
            yield self.clock.call(lambda: self.city.execution.complete_rescue(plan_id, sim_time=self.clock.now))
            yield self.clock.call(self.flush)
            self.record(team.agent_id, f"{plan.patient_id} is out of danger and ready for pickup.", "extracted",
                        zone, patient=plan.patient_id)
            self._ready[plan.patient_id].succeed()
            self.notify()
        except Interrupt:
            return

    def ambulance_process(self, plan_id):
        plan = self.plan(plan_id)
        cid, pid = plan.case_id, plan.patient_id
        ambulance = self.ambulance(plan)
        me, execution = ambulance.agent_id, self.city.execution

        def act(action):
            return self.clock.call(lambda: execution.advance_vehicle(plan_id, action, sim_time=self.clock.now))

        while plan_id in self._missions:
            try:
                phase = ambulance.phase
                if plan_id in self._broken and phase != TransportPhase.TRANSPORTING:
                    yield self._changed
                elif phase == TransportPhase.ASSIGNED:
                    if not self.is_safe(cid):
                        yield self._changed
                        continue
                    yield act('depart')
                    yield self.clock.call(self.flush)
                    self.record(me, f"Heading to {ambulance.mission.pickup_location} to pick up {pid}.",
                                "depart", ambulance.location, route=ambulance.mission.pickup_route, patient=pid)
                elif phase in (TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.TRANSPORTING):
                    if ambulance.mission.route_blocked:
                        yield self._changed
                        continue
                    pickup, transport = ambulance.remaining_route()
                    route = pickup if pickup is not None else transport
                    scene = self.calls[cid]['zone']
                    if len(route) > 1:
                        at, nxt = ambulance.location, route[1]
                        entering = pickup is not None and nxt == scene
                        if entering and not self.is_safe(cid):
                            yield self._changed
                            continue
                        if not (yield from self.drive(me, at, nxt)):
                            continue
                        if entering and not self.is_safe(cid):
                            self._partial[me] = (at, nxt, self.network.road(at, nxt)["travel_time"])
                            continue
                        if ambulance.mission.route_blocked or ambulance.remaining_nodes()[1:2] != [nxt]:
                            # The destination or the roads changed during this drive.
                            self._partial[me] = (at, nxt, self.network.road(at, nxt)["travel_time"])
                            continue
                        ambulance.advance(nxt, sim_time=self.clock.now)
                        verb = "Driving to collect" if pickup is not None else "Transporting"
                        self.record(me, f"{verb} {pid} · {at} → {nxt}", "travel", nxt, origin=at, patient=pid)
                        yield self.clock.call(self.flush)
                        continue
                    action = 'arrive_at_pickup' if pickup is not None else 'arrive_at_hospital'
                    yield act(action)
                    yield self.clock.call(self.flush)
                    self.record(me, f"Arrived at {ambulance.location} for {pid}.", action, ambulance.location,
                                patient=pid)
                elif phase == TransportPhase.AT_PICKUP:
                    if not self._ready[pid].processed:
                        yield self._ready[pid]
                        continue
                    scene = self.calls[cid]['zone']
                    if ambulance.location == scene and not self.is_safe(cid):
                        yield self._changed
                        continue
                    yield self.clock.wait(LOAD_MINUTES)
                    if ambulance.location == scene and not self.is_safe(cid):
                        continue
                    self.audit(ambulance.location != scene or not self.scene_is_dangerous(cid),
                               f"{me} loaded a patient in a dangerous scene")
                    yield self.clock.call(lambda: self.take_custody(plan_id))
                    yield act('load_patient')
                    yield self.clock.call(self.flush)
                    self.record(me, f"{pid} is on board and heading to {ambulance.mission.hospital_id}.",
                                "load", ambulance.location, route=ambulance.mission.transport_route, patient=pid)
                elif phase == TransportPhase.AT_HOSPITAL:
                    yield self.clock.wait(HANDOVER_MINUTES)
                    if ambulance.phase != TransportPhase.AT_HOSPITAL:
                        continue
                    if not self.city._destination(self.plan(plan_id)).authorized:
                        yield self._changed
                        continue
                    yield self.clock.call(lambda: self.hand_over(plan_id))
                    return
                else:
                    return
            except Interrupt as stop:
                if stop.cause != "new destination":
                    return

    async def take_custody(self, plan_id):
        """Move the patient out of a broken ambulance once the replacement is beside it."""
        held = self._custody.pop(plan_id, None)
        if held is None:
            return
        broken, old_plan, commitments = held
        plan = self.plan(plan_id)
        broken.transfer_to_support(plan.patient_id, broken.location, plan.vehicle.agent_id,
                                   sim_time=self.clock.now)
        for commitment in commitments:
            await self.repair.release_replaced(old_plan, commitment)
        self.record(plan.vehicle.agent_id, f"Took {plan.patient_id} over from {broken.agent_id}.", "transfer",
                    broken.location, patient=plan.patient_id)

    async def hand_over(self, plan_id):
        plan = self.plan(plan_id)
        result = await self.city.execution.complete_handover(plan_id, sim_time=self.clock.now)
        if result.status != 'completed':
            raise RuntimeError(f'Handover requires attention: {result.status}')
        await self.flush()
        pid = plan.patient_id
        self.handed_over[pid] = self.clock.now
        self.unresolved.pop(pid, None)
        self._missions.pop(plan_id, None)
        self.record(plan.vehicle.agent_id, f'{plan.hospital.agent_id} has admitted {pid}.', 'admit',
                    plan.hospital.location, patient=pid, call=plan.case_id)
        patients = self.commander.state.get_incident(plan.case_id).patients
        if all(p.delivered for p in patients):
            zone = self.calls[plan.case_id]['zone']
            self.record('Dispatch', f"All patients are in hospital. The response in {zone} is complete.",
                        "complete", zone, call=plan.case_id)
            self.calls[plan.case_id]['stage'] = 'Complete'
            self.reflect(plan.case_id, [p.patient_id for p in patients])
        self.notify()

    def reflect(self, cid, patients):
        """Compare the outcome with the promise and keep it for the next plan."""
        late = [round(self.handed_over[p] - self.promised[p], 1) for p in patients if p in self.promised]
        worst = max(late, default=0)
        changes = [d["text"] for d in self.disruptions if d["affected"]]
        result = dict(incident=self.calls[cid]['kind'], patients=len(patients),
                      last_handover_minute=self.clock.now, minutes_later_than_first_estimate=max(0, worst),
                      changes=changes)
        remember = getattr(self.planner, "remember", None)
        if remember:
            remember(result)
        text = (f"Finished {worst:g} min later than first promised." if worst > 0
                else "Finished no later than first promised.")
        self.record("Control", text, "reflect", self.calls[cid]['zone'],
                    reason="; ".join(changes) or "Nothing changed during the response.")

    def start_mission(self, plan):
        pid = plan.patient_id
        self._missions[plan.plan_id] = mission = {}
        for unit in (plan.rescue.agent_id, plan.vehicle.agent_id):
            self.stop_staging(unit)
        mission["rescue"] = self.clock.start(self.rescue_process(plan.plan_id))
        mission["ambulance"] = self.clock.start(self.ambulance_process(plan.plan_id))
        self.unresolved.pop(pid, None)

    async def assign_waiting(self):
        """Repair broken plans first, then book for waiting patients."""
        for plan_id in list(self._broken):
            for part in ("vehicle", "rescue", "hospital"):
                reason = self._broken.get(plan_id, {}).get(part)
                if reason:
                    await self.recover(plan_id, part, reason)
        for cid, patient in self.waiting():
            pid = patient.patient_id
            if self.is_safe(cid) and not self.city.member3.fleet.available():
                self.flag(pid, "Every ambulance is busy")
                continue
            result = await self.commander.coordinate_patient(cid, pid)
            await self.flush()
            if result.confirmed:
                plan = result.plan
                estimate = self.remaining_minutes(plan)
                self.start_mission(plan)
                self.promised.setdefault(pid, self.clock.now + estimate)
                self.counts["bookings"] += 1
                self.record('Dispatch', f'{plan.hospital.agent_id} has reserved a bed for {pid}.',
                            'reserve', plan.hospital.location, vehicle=plan.vehicle.agent_id, patient=pid,
                            conversation=plan.conversation_id)
            else:
                if not self.is_safe(cid):
                    self.counts["safety_rejections"] += 1
                self.flag(pid, result.reason)

    def flag(self, pid, reason, *, urgent=False):
        """Keep an unresolved case visible, with its reason."""
        if self.unresolved.get(pid) == reason:
            return
        self.unresolved[pid] = reason
        if reason == "Patient location is not cleared for rescue":
            return
        patient = next(p for i in self.commander.state.list_incidents() for p in i.patients
                       if p.patient_id == pid)
        self.record('Dispatch', f'{pid} is waiting. No booking was made.', 'waiting', patient.location,
                    reason=reason, patient=pid)

    def scheduler(self):
        while True:
            while self._dirty:
                self._dirty = False
                yield self.clock.call(self.assign_waiting)
            yield self._changed

    # ---------------------------------------------------------------- recovery

    def stop_mission(self, plan_id, *parts, cause="cancelled"):
        mission = self._missions.get(plan_id, {})
        for part in parts:
            process = mission.get(part)
            if process is not None and process.is_alive:
                process.interrupt(cause)

    async def cancel(self, plan, reason):
        """Release all four commitments. Used when the scene itself is unsafe."""
        self.stop_mission(plan.plan_id, "rescue", "ambulance")
        team = self.city.teams[plan.rescue.agent_id]
        working = team.snapshot()["executing_commitment"]
        if working:
            team.fail_extraction(working, reason)
            await self.flush()
        async with self.commander.decision._lock:
            result = await self.commander.decision.bundle.rollback(plan.plan_id, reason)
        await self.flush()
        if working and team.status == AgentStatus.FAILED and not team.ledger.active():
            team.restore_service()
            await self.flush()
        self._missions.pop(plan.plan_id, None)
        self._broken.pop(plan.plan_id, None)
        self.counts["commitments_voided"] += 4
        return not result.unresolved_commitments

    async def recover(self, plan_id, part, reason, event=None):
        """Replace the broken part of one plan. A failure keeps the case open and visible."""
        plan = self.plan(plan_id)
        if plan.status != TaskStatus.CONFIRMED:
            self._broken.pop(plan_id, None)
            return
        first = part not in self._broken.get(plan_id, {})
        ambulance = self.ambulance(plan)
        mission = ambulance.mission
        aboard = bool(mission and mission.patient_on_board)
        pid = plan.patient_id
        outcome = dict(patient=pid, part=part, status="unresolved", replaced=[], retained=[],
                       milliseconds=None, minutes=None)
        if event is not None:
            event["outcomes"].append(outcome)
            event["affected"].append(pid)
        since = event["minute"] if event is not None else next(
            (d["minute"] for d in reversed(self.disruptions) if pid in d["affected"]), self.clock.now)
        if not self.policy.recovery:
            self.stop_mission(plan_id, "ambulance", "rescue")
            self.flag(pid, reason)
            return
        if not self.policy.partial_repair:
            if aboard or self.patient(plan).extracted:
                self._broken.setdefault(plan_id, {})[part] = reason
                self.flag(pid, f"{reason}. The patient has left the scene, so the plan cannot be released")
                return
            loop = asyncio.get_running_loop()
            started = loop.time()
            await self.cancel(plan, reason)
            outcome.update(status="released", replaced=["hospital", "rescue", "vehicle", "route"],
                           milliseconds=(loop.time() - started) * 1000)
            self.notify()
            return
        if mission is None:
            return
        boarding = ambulance.location if aboard or mission.pickup_completed else mission.pickup_location
        result = await self.repair.repair(
            plan_id, part, reason=reason, vehicle_location=ambulance.location, boarding=boarding,
            keep_old=aboard and part == "vehicle")
        await self.flush()
        if result.status != "repaired":
            self._broken.setdefault(plan_id, {})[part] = reason
            self.counts["failed_reassignments"] += first
            self.flag(pid, f"{reason}. {result.reason}")
            return
        if self._broken.get(plan_id):
            self._broken[plan_id].pop(part, None)
        if not self._broken.get(plan_id):
            self._broken.pop(plan_id, None)
            self.unresolved.pop(pid, None)
        self.counts["repairs"] += 1
        self.counts["commitments_voided"] += len(result.replaced)
        self.counts["commitments_kept"] += len(result.retained)
        record = outcome if event is not None else next(
            (o for d in reversed(self.disruptions) for o in d["outcomes"] if o["patient"] == pid), outcome)
        record.update(status="replaced", replaced=list(result.replaced), retained=list(result.retained),
                      milliseconds=result.elapsed_seconds * 1000, minutes=self.clock.now - since)
        self.notify()                             # units that waited for a complete plan continue
        new = result.plan
        if part == "hospital":
            self.stop_mission(plan_id, "ambulance", cause="new destination")
            place = new.hospital.location
            text = f"{new.hospital.agent_id} has reserved a bed for {pid}."
            self.record('Dispatch', text, 'reserve', place, vehicle=new.vehicle.agent_id, patient=pid,
                        conversation=new.conversation_id, reason=self._kept(result))
        elif part == "vehicle":
            if result.held:
                self._custody[plan_id] = (ambulance, plan, result.held)
            self.stop_mission(plan_id, "ambulance")
            self.stop_staging(new.vehicle.agent_id)
            self._missions[plan_id]["ambulance"] = self.clock.start(self.ambulance_process(plan_id))
            self.record('Dispatch', f"{new.vehicle.agent_id} takes over {pid} from {ambulance.agent_id}.",
                        'handoff', boarding, patient=pid, reason=self._kept(result))
        else:
            self.stop_mission(plan_id, "rescue")
            self.stop_staging(new.rescue.agent_id)
            self._missions[plan_id]["rescue"] = self.clock.start(self.rescue_process(plan_id))
            self.record('Dispatch', f"{new.rescue.agent_id} takes over the rescue of {pid}.", 'handoff',
                        self.patient(new).location, patient=pid, reason=self._kept(result))

    @staticmethod
    def _kept(result):
        names = dict(hospital="bed", rescue="rescue team", vehicle="ambulance", route="route")
        return ("Replaced: " + ", ".join(names[r] for r in result.replaced)
                + ". Kept: " + (", ".join(names[r] for r in result.retained) or "nothing") + ".")

    # ---------------------------------------------------------------- events

    def _watch(self, hospital):
        """Let a hospital go silent, or answer with a bed count that is already out of date."""
        original = hospital.handle_message

        async def handle(message):
            if hospital.agent_id in self._silent:
                await asyncio.sleep(3600)
            reply = await original(message)
            if (hospital.agent_id in self._stale and message.message_type == MessageType.REQUEST_FOR_PROPOSALS
                    and hospital.available_beds):
                self._stale.discard(hospital.agent_id)
                hospital.surge_beds = 0
                hospital.set_total_beds(hospital.occupied_beds + hospital.held_beds, reason="beds already taken")
            return reply

        hospital.handle_message = handle

    def _hospital(self, hospital_id):
        return self.city.member4.hospital(hospital_id)

    def available_actions(self):
        """Operator actions that make sense right now."""
        if self.done or not self.tick:
            return []
        plans = [p for p in self.confirmed() if self.ambulance(p).mission]
        moving = [p for p in plans if self.ambulance(p).phase not in
                  (TransportPhase.AT_HOSPITAL, TransportPhase.OUT_OF_SERVICE)]
        actions = []
        if any(self._closable(p) for p in moving):
            actions.append("road_closed")
        if plans:
            actions.append("hospital_full")
        if moving:
            actions.append("ambulance_failed")
        if any(not self.patient(p).extracted for p in plans):
            actions.append("rescue_failed")
        if any(self.is_safe(c) and self._at_scene(c) for c in self.calls):
            actions.append("hazard_returns")
        if len(self.calls) == 1:
            actions.append("new_incident")
        if any(h.available_beds for h in self.city.member4.hospitals):
            actions += ["agent_silent", "stale_capacity", "all_hospitals_full"]
        if self._released_bed() is not None:
            actions.append("late_reply")
        first = self.district['closed']
        if any({a, b} != set(first) for a, b in self.network.closed_segments):
            actions.append("reopen_roads")
        if any(not h.available_beds for h in self.city.member4.hospitals):
            actions.append("restore_beds")
        return actions

    def _at_scene(self, cid):
        return [p for p in self.commander.state.get_incident(cid).patients if not p.extracted]

    def _closable(self, plan):
        """The last road on an ambulance's route that can close without cutting off a place."""
        nodes = self.ambulance(plan).remaining_nodes()
        graph = nx.Graph((a, b) for a, b, _ in self.district['roads'] if self.network.is_usable(a, b))
        for edge in reversed(list(zip(nodes, nodes[1:]))):
            if not graph.has_edge(*edge):              # already closed, waiting for a detour
                continue
            trial = graph.copy()
            trial.remove_edge(*edge)
            if nx.is_connected(trial):
                return edge
        return None

    def _released_bed(self):
        """The newest bed booking that was cancelled, with its original request."""
        sent = {}
        for e in self.commander.trace._events:
            if e.event_type == EventType.MESSAGE_SENT and e.recipient_id and e.recipient_id.startswith("HOSP"):
                message = e.details.get("message", {})
                if message.get("payload", {}).get("action") == "commit":
                    sent[message["payload"]["commitment_id"]] = message
        for c in reversed(self.commander.state.list_commitments()):
            if c.agent == AgentType.HOSPITAL and c.status == "released" and str(c.commitment_id) in sent:
                if not self.patient(self.plan(c.plan_id)).delivered:
                    return c, sent[str(c.commitment_id)]
        return None

    async def disrupt(self, kind, **target):
        """Apply one event. Without a target, pick something that is in use now."""
        if kind not in OPERATOR_ACTIONS:
            raise ValueError("Unknown event")
        event = dict(kind=kind, minute=self.clock.now, text="", affected=[], outcomes=[])
        await getattr(self, "_event_" + kind)(event, **target)
        if not event["text"]:
            return None
        self.disruptions.append(event)
        self._pause = True
        return event

    def _announce(self, event, actor, text, node, **more):
        event["text"] = text
        return self.record(actor, text, more.pop("kind", "disruption"), node, **more)

    async def _event_road_closed(self, event, road=None):
        if road is None:
            road = next((e for e in (self._closable(p) for p in self.confirmed()
                                     if self.ambulance(p).mission) if e), None)
        if road is None or not self.network.is_usable(*road):
            return
        a, b = road
        self._announce(event, "Road control", f"The road between {a} and {b} is closed.", b,
                       kind="closure", origin=a)
        _, reviews = self.city.member3.supervisor.close_road(
            a, b, two_way=True, case_id=next(iter(self.calls)), sim_time=self.clock.now)
        for unit, (x, y, _, _) in list(self._legs.items()):
            if {x, y} == {a, b}:
                for process in self._processes(unit):
                    process.interrupt("road closed")
        for ambulance in self.city.member3.fleet:
            leg = self._legs.get(ambulance.agent_id)
            if leg and ambulance.mission and {leg[0], leg[1]} != {a, b} \
                    and ambulance.remaining_nodes()[1:2] != [leg[1]]:
                for process in self._processes(ambulance.agent_id):
                    process.interrupt("new destination")
        await self.flush()
        for review in reviews:
            ambulance = self.city.member3.fleet.get(review.agent_id)
            if not ambulance.mission:
                continue
            pid = ambulance.mission.patient_id
            if review.outcome == "blocked":
                plan = next(p for p in self.confirmed() if str(p.plan_id) == ambulance.mission.plan_id)
                await self.recover(plan.plan_id, "hospital",
                                   f"No open road leads to {plan.hospital.agent_id}", event)
            if review.outcome != "rerouted":
                continue
            event["affected"].append(pid)
            event["outcomes"].append(dict(
                patient=pid, part="route", status="rerouted", replaced=[], milliseconds=None, minutes=0,
                retained=["hospital", "rescue", "vehicle", "route"]))
            self.counts["commitments_kept"] += 4
            route = ambulance.remaining_nodes()
            self.record("ROAD-01", f"New route for {ambulance.agent_id} with {pid}.", "reroute",
                        ambulance.location, route=route, patient=pid,
                        reason="All four bookings are kept. Only the roads changed.")
        self.notify()

    def _processes(self, unit):
        """The process that is driving this unit now."""
        if unit in self._staging:
            return [self._staging[unit][0]]
        if unit in self.crews:
            return [self._crew_process[unit]]
        for plan in self.confirmed():
            mission = self._missions.get(plan.plan_id, {})
            for part, agent in (("rescue", plan.rescue.agent_id), ("ambulance", plan.vehicle.agent_id)):
                if agent == unit and mission.get(part) is not None and mission[part].is_alive:
                    return [mission[part]]
        return []

    async def _event_hospital_full(self, event, hospital=None):
        if hospital is None:
            plan = next((p for p in self.confirmed() if self.ambulance(p).mission), None)
            if plan is None:
                return
            hospital = plan.hospital.agent_id
        h = self._hospital(hospital)
        self._announce(event, hospital, f"{hospital} has lost its free beds.", h.location)
        await self._remove_beds([h], event)
        await self._replan_after(event)

    async def _remove_beds(self, hospitals, event):
        for h in hospitals:
            h.surge_beds = 0 if event["kind"] == "hospital_full" else h.surge_beds
            h.mark_full(sim_time=self.clock.now)
        await self.flush()
        gone = {h.agent_id for h in hospitals}
        for plan in self.confirmed():
            if plan.hospital.agent_id in gone and "hospital" in self._broken.get(plan.plan_id, {}):
                await self.recover(plan.plan_id, "hospital", f"{plan.hospital.agent_id} withdrew the bed", event)

    async def _event_all_hospitals_full(self, event):
        hospitals = self.city.member4.hospitals
        self._announce(event, "Control", "Every hospital reports that it is full.",
                       next(iter(self.calls.values()))['zone'])
        await self._remove_beds(hospitals, event)
        await self._replan_after(event)
        self.notify()

    async def _event_ambulance_failed(self, event, ambulance=None):
        if ambulance is None:
            plan = next((p for p in self.confirmed() if self.ambulance(p).mission and self.ambulance(p).phase
                         not in (TransportPhase.AT_HOSPITAL, TransportPhase.OUT_OF_SERVICE)), None)
            if plan is None:
                return
            ambulance = plan.vehicle.agent_id
        a = self.city.member3.fleet.get(ambulance)
        if a.phase in (TransportPhase.OUT_OF_SERVICE, TransportPhase.AT_HOSPITAL):
            return
        mission = a.mission
        plan_id = next((p.plan_id for p in self.confirmed() if mission and str(p.plan_id) == mission.plan_id), None)
        self.stop_staging(ambulance)
        if plan_id is not None:
            self.stop_mission(plan_id, "ambulance")
        a.mark_out_of_service("Engine failure", sim_time=self.clock.now,
                              case_id=mission.case_id if mission else next(iter(self.calls)))
        self._announce(event, ambulance, f"{ambulance} has broken down.", a.location,
                       patient=mission.patient_id if mission else None)
        await self.flush()
        self.clock.start(self._ambulance_repair(a))
        if plan_id is not None:
            await self.recover(plan_id, "vehicle", f"{ambulance} broke down", event)
            await self._replan_after(event)

    def _ambulance_repair(self, ambulance):
        yield self.clock.wait(AMBULANCE_REPAIR_MINUTES)
        while ambulance.mission is not None or len(ambulance.ledger):
            plan = next((p for p in self.confirmed() if p.vehicle.agent_id == ambulance.agent_id), None)
            if plan is None:                          # a replacement is on its way to this patient
                yield self._changed
                continue
            if ambulance.mission.patient_on_board:    # nobody could take over, so it drives on
                break
            yield self.clock.call(lambda: self.cancel(plan, f"{ambulance.agent_id} is repaired"))
        resumed = ambulance.mission
        ambulance.restore_service(case_id=resumed.case_id if resumed else next(iter(self.calls)),
                                  sim_time=self.clock.now)
        self._partial.pop(ambulance.agent_id, None)
        if resumed:
            plan = next(p for p in self.confirmed() if p.vehicle.agent_id == ambulance.agent_id)
            broken = self._broken.get(plan.plan_id, {})
            broken.pop("vehicle", None)
            if not broken:
                self._broken.pop(plan.plan_id, None)
                self.unresolved.pop(plan.patient_id, None)
            self._missions[plan.plan_id]["ambulance"] = self.clock.start(self.ambulance_process(plan.plan_id))
        self.record(ambulance.agent_id, f"{ambulance.agent_id} is repaired and back in service.", "restored",
                    ambulance.location)
        yield self.clock.call(self.flush)
        self.notify()

    async def _event_rescue_failed(self, event, **_):
        plan = next((p for p in self.confirmed() if not self.patient(p).extracted
                     and self.city.teams[p.rescue.agent_id].ledger.active()), None)
        if plan is None:
            return
        team = self.city.teams[plan.rescue.agent_id]
        self.stop_mission(plan.plan_id, "rescue")
        working = team.snapshot()["executing_commitment"]
        self._announce(event, team.agent_id, f"{team.agent_id} cannot continue.",
                       self.city.team_locations[team.agent_id], patient=plan.patient_id)
        if working:
            team.fail_extraction(working, "Equipment failure")
        else:
            self.commander.update_agent_status(team.agent_id, AgentStatus.FAILED)
        await self.flush()
        await self.recover(plan.plan_id, "rescue", f"{team.agent_id} cannot continue", event)
        await self._replan_after(event)

    async def _event_hazard_returns(self, event, **_):
        cid = next((c for c in self.calls if self.is_safe(c) and self._at_scene(c)), None)
        if cid is None:
            return
        call = self.calls[cid]
        zone = call['zone']
        self.city.member2.agent.escalate_hazard(cid, cid + '-H')
        call['stage'] = 'Reported'
        self._announce(event, "Control", f"The hazard in {zone} is back. Nobody may enter.", zone)
        await self.flush()
        for plan in self.confirmed():
            if plan.case_id == cid and not self.patient(plan).extracted:
                event["affected"].append(plan.patient_id)
                event["outcomes"].append(dict(
                    patient=plan.patient_id, part="scene", status="released", milliseconds=None, minutes=None,
                    replaced=["hospital", "rescue", "vehicle", "route"], retained=[]))
                await self.cancel(plan, f"The hazard in {zone} returned")
        await self._replan_after(event, cid)
        await self.dispatch_crews()
        self.notify()

    async def _event_new_incident(self, event, call=None):
        if len(self.calls) > 1:
            return
        if call is None:
            call = schedule(self.district, ["new_incident"])[0]["call"]
        cid = self.publish({**call, "reported_at": self.clock.now})
        event["text"] = self.log[-1]["text"]
        await self.flush()
        await self.review_assignments({cid})
        await self.open_call(cid, "A second incident was reported.")
        self.notify()

    async def _event_agent_silent(self, event, agent=None):
        h = self._hospital(agent) if agent else max(
            (h for h in self.city.member4.hospitals if not h.held_beds),
            key=lambda h: h.available_beds, default=None)
        if h is None or h.held_beds:
            return
        self._silent.add(h.agent_id)
        self._announce(event, h.agent_id, f"{h.agent_id} has stopped answering messages.", h.location,
                       reason="The Commander waits for the reply limit, then plans without this hospital.")

        def back():
            yield self.clock.wait(SILENCE_MINUTES)
            self._silent.discard(h.agent_id)
            self.record(h.agent_id, f"{h.agent_id} answers again.", "restored", h.location)
            self.notify()
        self.clock.start(back())

    async def _event_stale_capacity(self, event, hospital=None):
        if hospital is None:
            zone = next(iter(self.calls.values()))['zone']
            rows = [(self.network.shortest_route(zone, h.location).eta, h.agent_id)
                    for h in self.city.member4.hospitals if h.available_beds]
            if not rows:
                return
            hospital = min(rows)[1]
        self._stale.add(hospital)
        self._announce(event, hospital, f"{hospital} is still reporting beds that are already taken.",
                       self._hospital(hospital).location,
                       reason="Its next offer is out of date. It has to refuse the booking.")

    async def _event_late_reply(self, event):
        found = self._released_bed()
        if found is None:
            return
        from common.messages import AgentMessage
        commitment, message = found
        h = self._hospital(commitment.agent_id)
        before = h.held_beds
        reply = await h.handle_message(AgentMessage.model_validate(message))
        restored = reply.message_type == MessageType.ACCEPT or h.held_beds != before
        self.audit(not restored, f"{h.agent_id} restored a cancelled booking")
        self._announce(event, h.agent_id, "A late message asked for the cancelled bed again. It was refused.",
                       h.location, reason=str(reply.payload.get("reason", "")))

    async def _event_reopen_roads(self, event):
        first = set(self.district['closed'])
        roads = {tuple(sorted(e)) for e in self.network.closed_segments if set(e) != first}
        for a, b in roads:
            self.city.member3.supervisor.open_road(a, b, two_way=True, case_id=next(iter(self.calls)),
                                                   sim_time=self.clock.now)
            self._announce(event, "Road control", f"The road between {a} and {b} is open again.", b,
                           kind="restored")
        await self.flush()
        self.notify()

    async def _event_restore_beds(self, event):
        for h in self.city.member4.hospitals:
            if not h.available_beds:
                h.set_total_beds(h.occupied_beds + h.held_beds + 2, reason="beds reopened")
                h.surge_beds = 1
        self._announce(event, "Control", "Hospitals have opened two beds each.",
                       self.city.member4.hospitals[0].location, kind="restored")
        await self.flush()
        self.notify()

    async def _replan_after(self, event, cid=None):
        """Reflect on an event that broke a booking, and write the plan again."""
        if not event["affected"] or not self.policy.recovery:
            return
        if cid is None:
            cid = next((i.case_id for i in self.commander.state.list_incidents()
                        if any(p.patient_id == event["affected"][0] for p in i.patients)), None)
        await self.write_plan(cid, event["text"])

    def timetable(self, event):
        target = {k: v for k, v in event.items() if k not in ("kind", "minute")}
        yield self.clock.wait(max(0, event["minute"] - self.clock.now))
        yield self.clock.call(lambda: self.disrupt(event["kind"], **target))
        self._pending_events -= 1

    # ---------------------------------------------------------------- one frame

    async def open_call(self, cid, trigger):
        plan = await self.write_plan(cid, trigger)
        await self.dispatch_crews()
        if self.policy.staging and plan:
            self.stage(cid, plan["stage_ambulances"])

    async def _begin(self):
        a, b = self.district['closed']
        self.city.member3.road.close_road(a, b, two_way=True, case_id=next(iter(self.calls)))
        self.record('Road control', f"{self.district['obstacle']}. The road between {a} and {b} is closed.",
                    "closure", b, origin=a)
        await self.flush()
        self._crew_process = {u: self.clock.start(self.crew_process(u)) for u in self.crews}
        self.clock.start(self.scheduler())
        self._pending_events = len(self.events)
        for event in self.events:
            self.clock.start(self.timetable(event))
        for cid in list(self.calls):
            await self.open_call(cid, "The incident was just reported.")

    def _finished(self):
        waiting = any(e["kind"] == "new_incident" for e in self.events) and len(self.calls) == 1 \
            and self._pending_events
        return not waiting and all(p.delivered for i in self.commander.state.list_incidents()
                                   for p in i.patients)

    async def step(self):
        """Play the next few simulated minutes. No unit moves twice in one frame."""
        if self.done:
            return
        self.tick += 1
        if self.tick == 1:
            await self._begin()
            return
        frame = len(self.log)
        began = None
        self._pause = False
        while self.requests:
            kind = self.requests.pop(0)
            self.waiting_for_operator = self._idle_reported = False
            await self.disrupt(kind)
        while not (self.done or self._pause):
            minute = self.clock.next_minute()
            if minute == float("inf") or minute > TIME_LIMIT:
                break
            events = self.log[frame:]
            if events and minute > self.clock.now:
                moved = {e["actor"] for e in events if e["kind"] in ("travel", "approach")}
                again = any(unit in moved and leg[3] <= minute for unit, leg in self._legs.items())
                if again or minute - began > FRAME_MINUTES:
                    break
            await self.clock.step()
            if began is None and len(self.log) > frame:
                began = self.clock.now
            self.done = self._finished()
        if not self.done and (self.clock.next_minute() == float("inf") or self.clock.next_minute() > TIME_LIMIT):
            self.waiting_for_operator = True
            if not self._idle_reported:
                self._idle_reported = True
                stuck = ", ".join(sorted(self.unresolved)) or "The remaining patients"
                self.record("Dispatch", f"{stuck}: no safe plan is possible. The operator must decide.",
                            "escalate", next(iter(self.calls.values()))['zone'],
                            reason="; ".join(sorted(set(self.unresolved.values()))))

    async def run(self, limit=400):
        """Play to the end without a browser."""
        while not self.done and not self.waiting_for_operator and self.tick < limit:
            await self.step()
        return self

    # ---------------------------------------------------------------- views

    def vehicle_view(self, ambulance):
        mission = ambulance.mission
        route, phase, call = [], ambulance.phase.value, mission.case_id if mission else None
        if mission:
            pickup, transport = ambulance.remaining_route()
            route = pickup if pickup is not None else transport
        elif ambulance.agent_id in self._staging:
            call = self._staging[ambulance.agent_id][1]
            phase = "staging"
            route = list(self.network.shortest_route(ambulance.location, self.calls[call]['zone']).nodes[:-1])
        return dict(id=ambulance.agent_id, node=ambulance.location, phase=phase,
                    patient=mission.patient_id if mission else None,
                    hospital=mission.hospital_id if mission else None, call=call, route=route)

    def patient_rows(self):
        plans = {p.patient_id: p for p in self.commander.state.list_plans() if p.status == TaskStatus.CONFIRMED}
        rows = []
        for incident in self.commander.state.list_incidents():
            for p in incident.patients:
                plan = plans.get(p.patient_id)
                row = dict(id=p.patient_id, call=incident.case_id, priority=p.priority.value,
                           extracted=p.extracted, delivered=p.delivered,
                           handover=self.handed_over.get(p.patient_id),
                           unresolved=self.unresolved.get(p.patient_id))
                if plan:
                    row.update(rescue=plan.rescue.agent_id, ambulance=plan.vehicle.agent_id,
                               hospital=plan.hospital.agent_id, conversation=plan.conversation_id)
                rows.append(row)
        return rows

    def snapshot(self):
        crews = {}
        for unit, crew in self.crews.items():
            call = self.calls.get(crew['call'])
            route = self.network.shortest_route(crew['node'], call['zone']).nodes if call else []
            crews[unit] = dict(crew, route=route)
        calls = []
        for call in self.calls.values():
            patients = self.commander.state.get_incident(call['id']).patients
            calls.append(dict(call, delivered=sum(p.delivered for p in patients)))
        everyone = [p for i in self.commander.state.list_incidents() for p in i.patients]
        status = getattr(self.planner, "status", None)
        return dict(seed=self.district['seed'], tick=self.tick, minute=round(self.clock.now, 1), done=self.done,
                    points=self.district['points'], roads=self.district['roads'],
                    closed=sorted(self.network.closed_segments), calls=calls, crews=crews,
                    model=self.planner.model, brain=status() if status else None, log=list(self.log),
                    plans=self.response_plans, patients=self.patient_rows(),
                    actions=[dict(id=a, label=OPERATOR_ACTIONS[a]) for a in self.available_actions()],
                    waiting_for_operator=self.waiting_for_operator,
                    ambulances=[self.vehicle_view(a) for a in self.city.member3.fleet],
                    hospitals=[dict(id=h.agent_id, free=h.available_beds, held=h.held_beds, occupied=h.occupied_beds,
                                    label=capacity_view(h.snapshot(), h.total_beds, in_service=h.in_service)['capacity_label'])
                               for h in self.city.member4.hospitals],
                    delivered=sum(p.delivered for p in everyone), reported=len(everyone))

    def conversation(self, patient_id):
        """Every message about one patient, in order, with the simulated minute."""
        rows = []
        for e in self.commander.trace._events:
            if e.patient_id != patient_id:
                continue
            message = e.details.get("message") or {}
            payload = message.get("payload") or {}
            if e.event_type in (EventType.MESSAGE_SENT, EventType.MESSAGE_RECEIVED) and message:
                proposal = payload.get("proposal") or {}
                usable = proposal.get("ready", proposal.get("available", proposal.get("suitable", proposal.get("feasible"))))
                excluded = None
                if proposal.get("available_beds") is not None and proposal["available_beds"] < 1:
                    usable, excluded = False, "no free bed: removed by the capacity check before ranking"
                elif proposal.get("suitable") is False:
                    excluded = "bed not suitable for this priority"
                rows.append(dict(
                    sequence=e.sequence, minute=e.simulation_time, conversation=e.conversation_id,
                    sender=message["agent_id"], receiver=message["recipient_id"],
                    act=message["message_type"], task=message["task"], action=payload.get("action"),
                    round=payload.get("round", 1) if message["message_type"] == "request_for_proposals" else None,
                    eta=message.get("eta"), beds=proposal.get("available_beds"),
                    reservation=payload.get("reservation_id"),
                    reason=payload.get("reason") or excluded, location=proposal.get("location"),
                    usable=usable))
            elif e.event_type in (EventType.PLAN_REJECTED, EventType.PLAN_CONFIRMED, EventType.REPLANNING_STARTED,
                                  EventType.REPLANNING_COMPLETED, EventType.REPLANNING_FAILED, EventType.FAILURE,
                                  EventType.PATIENT_HANDOVER):
                rows.append(dict(sequence=e.sequence, minute=e.simulation_time, conversation=e.conversation_id,
                                 sender="CMD-01", receiver=None, act=e.event_type.value,
                                 reason="; ".join(e.details.get("violations", [])) or e.description))
        return rows
