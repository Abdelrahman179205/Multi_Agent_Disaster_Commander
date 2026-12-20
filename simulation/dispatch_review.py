"""Observation and pre-departure disruptions for the generated Ollama district."""
from time import perf_counter
from collections import Counter
import networkx as nx
from common.enums import TaskStatus


class DispatchReview:
    def setup_review(self, drill, policy):
        self.drill, self.policy = drill, policy
        self.phase = 0
        self.minutes = 0
        self.bids, self.changes, self.timeline = [], [], []
        self.pending_loss = None
        self.halted = None
        self.failed_handovers = 0
        self.violations = Counter()
        self.seen = 0
        self.admitted_at = {}
        self.max_duplicates = 0
        self.bed_history = []
        self.commander.decision.observe_bids = self.observe_bids

    def observe_bids(self, n, candidates, ranked):
        rejected = Counter(str(v) for item in candidates.evaluations for v in item.validation.violations)
        self.bids.append(dict(step=self.tick, case=n.case_id, patient=n.patient_id,
            conversation=n.conversation_id, rescue=[[p.agent_id,p.ready,p.extraction_eta] for p in n.rescue_proposals],
            vehicles=[[p.agent_id,p.available,p.location] for p in n.vehicle_proposals],
            beds=[[p.agent_id,p.available_beds,p.suitable] for p in n.hospital_proposals],
            roads=[[p.agent_id,p.vehicle_id,p.hospital_id,p.pickup_eta,p.transport_eta,p.feasible]
                   for p in n.route_proposals], rejected=dict(rejected), errors=n.errors,
            blocked=n.blocked_reason, ranked=len(ranked)))

    def active_plans(self):
        return [p for p in self.commander.state.list_plans() if p.status == TaskStatus.CONFIRMED]

    def resources(self, p):
        return [f'{c.agent_id} · {c.commitment_id}' for c in self.commander.state.list_commitments(p.plan_id)]

    async def disrupt(self):
        plans = self.active_plans()
        if self.phase == 0 and plans:
            graph = nx.Graph()
            graph.add_edges_from((a,b) for a,b,_ in self.district['roads'] if self.network.is_usable(a,b))
            bridges = {frozenset(e) for e in nx.bridges(graph)}
            routes = [(p,self.city.ambulance(p).remaining_nodes()) for p in plans]
            edge = next(((p,a,b) for p,path in routes for a,b in zip(path,path[1:])
                         if frozenset((a,b)) not in bridges), None)
            if not edge:
                self.halted = 'No safe detour on this map. Keep bookings and request operator review.'
                return True
            p,a,b = edge
            self.loss_target = p.hospital.agent_id
            start = perf_counter()
            self.city.member3.supervisor.close_road(a,b,two_way=True,case_id=p.case_id)
            await self.city.flush()
            self.record('Road control', f'{a} to {b} closed after booking. Checking alternate routes.',
                        'closure', b, origin=a)
            for plan,old in routes:
                new = self.city.ambulance(plan).remaining_nodes()
                if new == old:
                    continue
                if self.network.blocked_segments(new) or not self.city._destination(plan).authorized:
                    self.halted = 'No authorized detour. Dispatch paused for operator review.'
                    return True
                delay = perf_counter()-start
                self.changes.append(dict(step=self.tick, kind='Detour', patient=plan.patient_id,
                    old=old, new=new, retained=self.resources(plan), released=[], offers=0, seconds=delay))
                self.record('Road control',f'{plan.patient_id} keeps the bed at {plan.hospital.agent_id}. '
                    f'Detour confirmed in {delay:.3f} s.', 'detour',plan.hospital.location,route=new)
            self.phase = 1 if self.drill == 'both' else 3
            return True
        if self.phase == 1:
            start = perf_counter()
            h = self.city.member4.hospital(self.loss_target)
            affected = [p for p in plans if p.hospital.agent_id == h.agent_id]
            h.mark_full(reason='Admission capacity withdrawn after booking')
            await self.city.flush()
            self.pending_loss = (start, len(self.bids), affected)
            for p in affected:
                result = await self.commander.decision.bundle.rollback(p.plan_id,'Hospital capacity withdrawn',timeout=2)
                if result.unresolved_commitments:
                    self.halted = 'Release incomplete. Operator must reconcile commitments before dispatch.'
                    return True
                await self.city.flush()
                self.record('Dispatch',f'{h.agent_id} lost capacity. Released the old plan for {p.patient_id}. '
                            'Requesting fresh offers.', 'loss',h.location)
            self.release_seconds = perf_counter()-start
            self.phase = 2
            return True
        return False

    def finish_loss(self):
        if self.phase != 2:
            return
        start,offset,old = self.pending_loss
        active = {p.patient_id:p for p in self.active_plans()}
        if not all(p.patient_id in active and self.city._destination(active[p.patient_id]).authorized for p in old):
            self.halted = 'No confirmed replacement. Patients remain open for operator intervention.'
            return
        elapsed = self.release_seconds + perf_counter()-self.resume_time
        for p in old:
            new = active[p.patient_id]
            offers = sum(len(b[k]) for b in self.bids[offset:] if b['patient']==p.patient_id
                         for k in ('rescue','vehicles','beds','roads'))
            self.changes.append(dict(step=self.tick,kind='Hospital loss',patient=p.patient_id,
                old=[p.hospital.agent_id],new=self.city.ambulance(new).remaining_nodes(),retained=[],
                released=self.resources(p),offers=offers,seconds=elapsed))
            self.record('Dispatch',f'{p.patient_id} redirected to {new.hospital.agent_id} after {offers} '
                        f'new offers. All replacements confirmed in {elapsed:.3f} s.', 'replacement',new.hospital.location)
        self.phase = 3

    def observe_step(self):
        events = [e for e in self.log if e['tick']==self.tick]
        self.minutes += max([e['minutes'] for e in events if e['kind'] in ('travel','approach')] or [2])
        for p in self.city.patients():
            if p.delivered:
                self.admitted_at.setdefault(p.patient_id,self.minutes)
        holds = []
        for h in self.city.member4.hospitals:
            holds.extend((r.case_id,r.patient_id) for r in h.reservations.values() if r.state.value=='held')
            if h.occupied_beds+h.held_beds>h.total_beds:
                self.violations['capacity'] += 1
        self.bed_history.append(dict(step=self.tick,minute=self.minutes,
            beds={h.agent_id:dict(free=h.available_beds,reserved=h.held_beds,occupied=h.occupied_beds)
                  for h in self.city.member4.hospitals}))
        dup = len(holds)-len(set(holds))
        self.max_duplicates = max(self.max_duplicates,dup)
        if dup:
            self.violations['duplicate'] += dup
        for e in events:
            if e['kind'] in ('travel','approach') and not self.network.is_usable(e['origin'],e['node']):
                self.violations['closed road'] += 1
            if e['kind'] in ('depart','load'):
                plan = next((p for p in self.active_plans() if p.vehicle.agent_id==e['actor']),None)
                if not plan or not self.city._destination(plan).authorized:
                    self.violations['invalid booking'] += 1
            if e['kind'] in ('extract','load','depart') and not self.commander.is_safe_access(
                    'CALL-01',self.calls['CALL-01']['zone']):
                self.violations['unsafe entry'] += 1
        for e in self.commander.trace.list_events(after_sequence=self.seen):
            self.seen = e.sequence
            if e.event_type.value in ('agent_registered','agent_status_changed'):
                continue
            self.timeline.append(dict(step=self.tick,minute=self.minutes,seq=e.sequence,
                case=e.case_id,conversation=e.conversation_id,patient=e.patient_id,
                agent=e.agent_id,kind=e.event_type.value,text=e.description,details=e.details))
        for e in events:
            e['minute'] = self.minutes
        if self.halted:
            self.record('Dispatch',self.halted,'waiting',self.calls['CALL-01']['zone'])

    def review_data(self):
        return dict(seed=self.district['seed'], model=self.planner.model, policy=self.policy,
                    bed_history=self.bed_history,drill=self.drill,minutes=self.minutes,admissions=self.admitted_at,
                    changes=self.changes,bids=self.bids,events=self.timeline,actions=self.log,
                    roads=self.district['roads'],calls=list(self.calls.values()),halted=self.halted,
                    plans=[dict(patient=p.patient_id,conversation=p.conversation_id,status=p.status.value,
                            hospital=p.hospital.agent_id,ambulance=p.vehicle.agent_id,rescue=p.rescue.agent_id,
                            route=p.route.agent_id) for p in self.commander.state.list_plans()],
                    reservations=[dict(hospital=h.agent_id,**r.to_dict()) for h in self.city.member4.hospitals
                                  for r in h.reservations.values()])
