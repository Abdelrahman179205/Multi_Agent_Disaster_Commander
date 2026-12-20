"""Single-incident exercise sharing one Commander, fleet, road graph and bed ledger."""
from simulation.dispatch_review import DispatchReview
from time import perf_counter
from agents.emergency_vehicle import TransportPhase
from agents.incident_mitigation.models import HazardType
from common.models import Incident, Patient
from common.enums import TaskStatus
from simulation.generated_district import generate, KINDS, CREWS
from simulation.parallel_city import ParallelCity
from simulation.parallel_capacity import capacity_view


MITIGATION = {
    "tanker_explosion": "Firefighters are putting out the tanker fire",
    "fire": "Firefighters are putting out the fire",
    "gas_leak": "Firefighters are stopping the gas leak",
    "electrical": "Firefighters are shutting off power",
    "structural_collapse": "Crews are stabilizing the building",
    "flooding": "Crews are pumping out floodwater",
}


class AutonomousDispatch(DispatchReview):
    def __init__(self, planner, *, seed=None, drill=None, policy="revised", patients=None, extra_roads=()):
        self.district = generate(seed)
        if extra_roads:
            self.district['roads'].extend(extra_roads)
        if patients:
            original = self.district['calls'][0]['patients']
            self.district['calls'][0]['patients'] = [(f'PAT-{i+1:03}',original[i%len(original)][1])
                                                      for i in range(patients)]
        self.city = ParallelCity(roads=self.district['roads'])
        self.commander = self.city.commander
        self.planner = planner
        self.commander.decision.plan_selector = self.choose_transport
        self.network = self.city.member3.road.network
        self.tick = 0
        self.log = []
        self.calls = {}
        self.crews = {unit: dict(node=base, types=skills, call=None)
                      for unit, (base, skills) in CREWS.items()}
        self.done = False
        self.setup_review(drill,policy)
        self.publish_calls()

    def record(self, actor, text, kind, node, *, origin=None, reason=None, route=None, vehicle=None):
        event = dict(tick=self.tick, actor=actor, text=text, kind=kind, node=node)
        if origin is not None:
            event["origin"] = origin
            if kind in {"travel", "approach"}:
                event["minutes"] = self.network.route_travel_time([origin, node])
        if route:
            event["route"] = list(route)
            event["minutes"] = self.network.route_travel_time(route)
        if vehicle:
            event["vehicle"] = vehicle
        if reason:
            event["reason"] = reason
        self.log.append(event)

    def publish_calls(self):
        agent = self.city.member2.agent
        new_calls = set()
        for item in self.district['calls']:
            cid, zone = item['id'], item['zone']
            if cid in self.calls or item['reported_at'] > self.tick:
                continue
            patients = [Patient(patient_id=p, priority=v, location=zone) for p,v in item['patients']]
            incident = Incident(case_id=cid, location=zone, description=KINDS[item['kind']], patients=patients)
            self.city.member2.open_incident(incident)
            if item['kind'] == 'tanker_explosion':
                agent.report_hazard(cid, HazardType.FIRE, [zone], hazard_id=cid+'-H')
                agent.report_hazard(cid, HazardType.CHEMICAL, [zone], hazard_id=cid+'-SPILL')
            else:
                agent.report_hazard(cid, HazardType(item['kind']), [zone], hazard_id=cid+'-H')
            agent.add_entry_route(cid, cid+'-ENTRY', zone)
            for p in patients:
                agent.add_victim_report(cid, zone, patient_id=p.patient_id, priority=p.priority)
            self.calls[cid] = dict(id=cid, zone=zone, kind=item['kind'], stage='Reported',
                                   priorities=[p.priority.value for p in patients])
            place = f"in {zone}"
            if 'road' in item:
                self.calls[cid]['road'] = item['road']
                place = f"between {item['road'][0]} and {zone}. Crews will meet at {zone}"
            self.record('Dispatch', f"{incident.description} reported {place}. {len(patients)} people need help.",
                        "report", zone)
            new_calls.add(cid)
        return new_calls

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
            self.record('Commander', f"{unit}: {'continue to' if target == cid else 'divert to'} {target}.", "review", self.calls[target]["zone"], reason=note)

    def situation(self):
        return dict(calls=list(self.calls.values()), units={a.agent_id: a.location for a in self.city.member3.fleet},
                    closed_roads=sorted(self.network.closed_segments),
                    free_beds={h.agent_id: h.available_beds for h in self.city.member4.hospitals})

    async def choose_transport(self, patient, ranked):
        # Preserve nearest eligible hospital policy. Let the model staff the mission.
        best = ranked[0].plan.route.transport_eta
        choices = [r for r in ranked if r.plan.route.transport_eta == best]
        if self.policy == 'nearest':
            choices = ranked
        elif self.policy == 'revised':
            # Keep the fastest hospital constraint, then remove slower pickup
            # options for the same team and destination before LLM selection.
            closest = {}
            for r in choices:
                key = (r.plan.hospital.agent_id,r.plan.rescue.agent_id)
                closest[key] = min(closest.get(key,float('inf')),r.plan.route.pickup_eta)
            choices = [r for r in choices if r.plan.route.pickup_eta ==
                       closest[r.plan.hospital.agent_id,r.plan.rescue.agent_id]]
        rows = [dict(ambulance=r.plan.vehicle.agent_id, hospital=r.plan.hospital.agent_id,
                     rescue=r.plan.rescue.agent_id, pickup_eta=r.plan.route.pickup_eta,
                     transport_eta=r.plan.route.transport_eta, total_eta=r.estimated_eta,
                     team_location=self.city.team_locations[r.plan.rescue.agent_id])
                for r in choices]
        task = f"Assign an ambulance, rescue team and bed for {patient.patient_id} at {patient.location} ({patient.priority.value})."
        if self.policy == 'nearest':
            i = min(range(len(rows)),key=lambda j:(rows[j]['pickup_eta'],rows[j]['transport_eta']))
            note = 'Nearest available ambulance with a feasible destination.'
        else:
            i, note = await self.planner.choose(task, self.situation(), rows)
        row = rows[i]
        self.record('Commander', f"Send {row['rescue']} and {row['ambulance']} to help {patient.patient_id}.",
                    "plan", patient.location, reason=note)
        return choices[i]

    async def dispatch_crews(self):
        while True:
            rows = [dict(unit=unit, call=c['id'], incident=c['kind'], zone=c['zone'],
                         eta=self.network.shortest_route(crew['node'], c['zone']).eta)
                    for unit,crew in self.crews.items() if crew['call'] is None
                    for c in self.calls.values() if c['stage']=='Reported' and c['kind'] in crew['types']]
            if not rows:
                return
            i, note = await self.planner.choose("Prioritize an open incident and dispatch a compatible mitigation unit.",
                                                self.situation(), rows)
            row = rows[i]
            self.crews[row['unit']]['call'] = row['call']
            self.calls[row['call']]['stage'] = 'Crew en route'
            route = self.network.shortest_route(self.crews[row['unit']]['node'], row['zone'])
            self.record('Commander', f"{row['unit']} is on the way to {row['zone']} ({route.eta:g} min).",
                        "dispatch", row["zone"], reason=note, route=route.nodes)

    def move_crews(self):
        agent = self.city.member2.agent
        for unit,crew in self.crews.items():
            cid = crew['call']
            if cid is None:
                continue
            c = self.calls[cid]
            if crew['node'] != c['zone']:
                path = self.network.shortest_route(crew['node'], c['zone'])
                origin = crew['node']
                crew['node'] = path.nodes[1]
                self.record(unit, f"Driving from {origin} to {crew['node']} for {cid}",
                            "travel", crew['node'], origin=origin)
                if crew['node'] == c['zone']:
                    self.record(unit, f"Arrived in {c['zone']}.", "arrival", c["zone"])
            elif c['stage'] == 'Crew en route':
                agent.start_mitigation(cid, cid+'-H')
                c['stage'] = 'Mitigating'
                self.record(unit, f"{MITIGATION[c['kind']]} in {c['zone']}.", "mitigate", c["zone"])
            elif c['kind'] == 'tanker_explosion' and c['stage'] == 'Mitigating':
                agent.complete_mitigation(cid, cid+'-H')
                agent.start_mitigation(cid, cid+'-SPILL')
                c['stage'] = 'Containing spill'
                self.record(unit, "The fire is out. Crews are containing spilled petrol. Ambulances must wait.",
                            "spill", c['zone'])
            else:
                hazard = '-SPILL' if c['stage'] == 'Containing spill' else '-H'
                agent.complete_mitigation(cid, cid+hazard)
                agent.clear_zone(cid, c['zone'])
                c['stage'] = 'Scene cleared'
                crew['call'] = None
                self.record(unit, f"{c['zone']} is now safe for rescue teams and ambulances.", "clear", c["zone"])

    async def advance_mission(self, plan):
        city = self.city
        patient = self.commander.state.get_patient(plan.case_id, plan.patient_id)
        ambulance = city.ambulance(plan)
        ticket = city._destination(plan)
        if not ticket.authorized:
            raise ValueError(f'{plan.patient_id}: {ticket.reason}')
        team = city.teams[plan.rescue.agent_id]
        if not patient.extracted:
            loc = city.team_locations[team.agent_id]
            if loc != patient.location:
                destination = self.network.shortest_route(loc, patient.location).nodes[1]
                city.team_locations[team.agent_id] = destination
                self.record(team.agent_id, f"Approaching {patient.patient_id} via {destination}",
                            "approach", destination, origin=loc)
            elif team.snapshot()['executing_commitment']:
                await city.execution.complete_rescue(plan.plan_id)
                self.record(team.agent_id, f"{patient.patient_id} is out of danger and ready for pickup.", "extracted", loc)
            else:
                await city.execution.begin_rescue(plan.plan_id)
                self.record(team.agent_id, f"Helping {patient.patient_id} reach safety.", "extract", loc)
        phase = ambulance.phase
        if phase == TransportPhase.ASSIGNED:
            await city.execution.advance_vehicle(plan.plan_id, 'depart')
            self.record(ambulance.agent_id, f"Heading to {patient.location} to pick up {patient.patient_id}.",
                        "depart", ambulance.location, route=ambulance.remaining_route()[0])
        elif phase in {TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.TRANSPORTING}:
            pickup, transport = ambulance.remaining_route()
            route = pickup if pickup is not None else transport
            if len(route) > 1:
                origin = ambulance.location
                ambulance.advance(route[1])
                leg = "Transporting" if phase == TransportPhase.TRANSPORTING else "Driving to collect"
                self.record(ambulance.agent_id, f"{leg} {patient.patient_id} · {origin} → {route[1]}",
                            "travel", ambulance.location, origin=origin)
            else:
                action = 'arrive_at_pickup' if phase == TransportPhase.EN_ROUTE_TO_PICKUP else 'arrive_at_hospital'
                await city.execution.advance_vehicle(plan.plan_id, action)
                self.record(ambulance.agent_id, f"Arrived at {ambulance.location} for {patient.patient_id}.",
                            action, ambulance.location)
        elif phase == TransportPhase.AT_PICKUP and patient.ready_for_transport:
            await city.execution.advance_vehicle(plan.plan_id, 'load_patient')
            self.record(ambulance.agent_id, f"{patient.patient_id} is on board and heading to {plan.hospital.agent_id}.",
                        "load", ambulance.location, route=ambulance.remaining_route()[1])
        elif phase == TransportPhase.AT_HOSPITAL:
            try:
                result = await city.execution.complete_handover(plan.plan_id)
            except (ValueError,RuntimeError):
                self.failed_handovers += 1
                raise
            if result.status != 'completed':
                raise ValueError(f'Handover requires attention: {result.status}')
            self.record(ambulance.agent_id, f'{plan.hospital.agent_id} has admitted {patient.patient_id}.', 'admit', ambulance.location)
        await self.city.flush()

    async def step(self):
        if self.done or self.halted:
            return
        try:
            await self._step()
        except (ValueError,RuntimeError) as exc:
            from commander.llm_dispatch import ModelUnavailable
            if isinstance(exc,ModelUnavailable):
                raise
            self.halted = f'Operator review required. {exc}'
        finally:
            self.observe_step()

    async def _step(self):
        self.tick += 1
        new_calls = self.publish_calls()
        if self.tick == 1:
            a,b = self.district['closed']
            self.city.member3.road.close_road(a, b, two_way=True, case_id=next(iter(self.calls)))
            self.record('Road control', f"{self.district['obstacle']}. The road between {a} and {b} is closed.", "closure", b, origin=a)
        await self.city.flush()
        await self.review_assignments(new_calls)
        await self.dispatch_crews()
        self.move_crews()
        await self.city.flush()
        state = self.commander.state
        if self.drill and await self.disrupt():
            return
        if self.phase == 2:
            self.resume_time = perf_counter()
        for plan in list(state.list_plans()) if self.phase != 2 else []:
            if plan.status == TaskStatus.CONFIRMED:
                await self.advance_mission(plan)
        waiting = []
        for incident in state.list_incidents():
            if not self.commander.is_safe_access(incident.case_id, incident.location):
                continue
            for patient in incident.patients:
                plans = state.list_plans(incident.case_id, patient.patient_id)
                if not patient.delivered and not any(p.status == TaskStatus.CONFIRMED for p in plans):
                    waiting.append((incident.case_id, patient))
        if self.phase == 2:
            affected = {p.patient_id for p in self.pending_loss[2]}
            waiting = [(cid,p) for cid,p in waiting if p.patient_id in affected]
        while waiting and self.city.member3.fleet.available():
            index = 0
            if len(waiting) > 1:
                options = [dict(call=cid, patient=p.patient_id, zone=p.location, priority=p.priority.value)
                           for cid,p in waiting]
                index, note = await self.planner.choose("Which waiting patient gets the next available response bundle?",
                                                        self.situation(), options)
                self.record('Commander', f"Help {options[index]['patient']} next ({options[index]['priority']} priority).",
                            "priority", waiting[index][1].location, reason=note)
            cid, patient = waiting.pop(index)
            result = await self.commander.coordinate_patient(cid, patient.patient_id, timeout=1.0)
            await self.city.flush()
            if result.confirmed:
                self.record('Dispatch', f'{result.plan.hospital.agent_id} has reserved a bed for {patient.patient_id}.',
                            'reserve', result.plan.hospital.location, vehicle=result.plan.vehicle.agent_id)
            else:
                if result.status == 'recovery_required':
                    self.halted = 'Unconfirmed release. Operator must reconcile bookings before reassignment.'
                    break
                self.record('Dispatch', f'{patient.patient_id} is waiting for a team and a hospital bed.',
                            'waiting', patient.location, reason=result.reason)
        if not self.halted:
            self.finish_loss()
        if waiting == [] and not self.active_plans() and any(e['kind']=='waiting' and e['tick']==self.tick for e in self.log):
            self.halted = 'No safe assignment. Keep the case open for operator review.'
        for incident in state.list_incidents():
            if (self.calls[incident.case_id]['stage'] != 'Complete'
                    and all(p.delivered for p in incident.patients)):
                self.record('Dispatch', f"All patients are in hospital. The response in {incident.location} is complete.", "complete", incident.location)
                self.calls[incident.case_id]['stage'] = 'Complete'
        self.done = len(self.calls)==len(self.district['calls']) and all(p.delivered for p in self.city.patients())

    def vehicle_view(self, ambulance):
        mission = ambulance.mission
        route = []
        if mission:
            pickup, transport = ambulance.remaining_route()
            route = pickup if pickup is not None else transport
        return dict(id=ambulance.agent_id, node=ambulance.location, phase=ambulance.phase.value,
                    patient=mission.patient_id if mission else None,
                    hospital=mission.hospital_id if mission else None,
                    call=mission.case_id if mission else None, route=route)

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
        return dict(seed=self.district['seed'], tick=self.tick, done=self.done, minutes=self.minutes,
                    drill=self.drill, halted=self.halted, points=self.district['points'],
                    roads=self.district['roads'], closed=sorted(self.network.closed_segments),
                    calls=calls, crews=crews, model=self.planner.model, log=list(self.log),
                    ambulances=[self.vehicle_view(a) for a in self.city.member3.fleet],
                    hospitals=[dict(id=h.agent_id, free=h.available_beds, held=h.held_beds, occupied=h.occupied_beds,
                                label=capacity_view(h.snapshot(),h.total_beds,in_service=h.in_service)['capacity_label'])
                               for h in self.city.member4.hospitals],
                    delivered=sum(p.delivered for p in self.city.patients()), reported=len(self.city.patients()))
