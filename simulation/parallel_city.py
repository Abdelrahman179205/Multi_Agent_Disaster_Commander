"""Multi-patient presentation runtime. One committed operation per patient per round.

    Single in-process Commander, real agent ledgers and proposals. Rounds are
    interleaved logical operations, not a continuous-time traffic simulator.
    Updates are applied immediately; recovery is scheduled by patient, not by
    globally rolling back another patient's extraction inside an update callback.
"""
from contextlib import contextmanager
from dataclasses import replace
from agents.locations import LocationConfig
from agents.road_traffic.network import RoadNetwork
from agents.hospital.models import HospitalProfile
from agents.hospital.integration import Member4Integration
from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.models import MitigationState
from agents.incident_mitigation.scenario import CASE_ID, INCIDENT_ZONE, secondary_gas_leak
from agents.emergency_vehicle import TransportPhase
from agents.rescue import RescueAgent
from commander.core import Commander
from commander.replanning import ReplanningEngine
from commander.ranking import PlanRanker
from commander.constraints import ConstraintValidator, ConstraintResult
from commander.trace import EventType
from common.enums import AgentStatus, AgentType, TaskStatus
from simulation.execution import ExecutionCoordinator
from simulation.audited_runtime import AuditedCommandCenter
from simulation.parallel_fleet import ParallelMember3
from simulation.parallel_layout import STATIONS, POSITIONS, ROADS, layout
from simulation.metro_layout import ZONES, HOSPITALS, HOSPITAL_LOCATIONS, MAX_PATIENTS
from simulation.parallel_policy import hospital_first, patient_order
from simulation.parallel_capacity import capacity_view, hospital_reason
from simulation.hospital_dispatch_guard import check_destination, can_offer


class ScheduledReplanning(ReplanningEngine):
    async def process_update(self, message, *, timeout=None):
        # Keep validation, replay protection, state updates and trace. The
        # parallel scheduler owns recovery so other active extractions cannot
        # be rolled back from inside another patient's update delivery.
        async with self.decision._lock:
            self.decision.updates.apply(message)
        return []


class CompletedRescueValidator(ConstraintValidator):
    def validate(self, plan):
        result = super().validate(plan)
        try:
            stored = self.state.get_plan(plan.plan_id)
        except KeyError:
            return result
        if stored.status != TaskStatus.CONFIRMED:
            return result
        finished = any(c.agent == AgentType.RESCUE and c.agent_id == plan.rescue.agent_id
                       and self.state.is_commitment_finished(c.commitment_id)
                       for c in self.state.list_commitments(plan.plan_id))
        if not finished:
            return result
        return ConstraintResult(tuple(v for v in result.violations
                                      if v != f'agent_not_available:{plan.rescue.agent_id}'))


class MetroRanker(PlanRanker):
    nearest_vehicle_tiebreak = True

    def __init__(self, validator, runtime):
        super().__init__(validator)
        self.runtime = runtime

    def rank(self, candidates):
        city = self.runtime
        ranked = super().rank(candidates)
        # Rescue agents must actually be able to reach their assignment.
        # A support custodian remains unavailable through the real registry.
        network = city.member3.road.network
        return hospital_first([r for r in ranked if can_offer(
            city.member4.hospital(r.plan.hospital.agent_id),
            city.commander.state.get_patient(r.plan.case_id, r.plan.patient_id).priority)
            and r.plan.rescue.agent_id not in city.support_claims.values() and network.shortest_route(
            city.team_locations[r.plan.rescue.agent_id],
            city.commander.state.get_patient(r.plan.case_id, r.plan.patient_id).location).feasible],
            nearest_vehicle_tiebreak=self.nearest_vehicle_tiebreak)


class ParallelCity(AuditedCommandCenter):
    max_patients = MAX_PATIENTS

    def __init__(self, *, roads=ROADS, hospitals=HOSPITALS, extra_hospitals=None):
        # Hospitals and roads are configuration: {id: (name, beds)} and
        # (a, b, minutes) tuples. A new hospital needs at least one road.
        self.hospital_config = {**dict(hospitals), **(extra_hospitals or {})}
        hospital_locations = {hid: HOSPITAL_LOCATIONS.get(hid, f'LOCATION-{hid}') for hid in self.hospital_config}
        self.commander = c = Commander()
        locations = LocationConfig(stations=STATIONS, hospitals=hospital_locations, zones=ZONES)
        network = RoadNetwork()
        for node in locations.all_locations:
            network.add_location(node)
        for a,b,minutes in roads:
            network.add_road(a,b,minutes,two_way=True)
        self.member3 = ParallelMember3.build(c, locations, network)
        self.member2 = Member2Integration.create(c, guard=self.member3.guard)
        profiles = {hid: HospitalProfile(hospital_id=hid, location=hospital_locations[hid],
                                         total_beds=beds, urgent_reserve=0, name=name)
                    for hid,(name,beds) in self.hospital_config.items()}
        self.member4 = Member4Integration.create(c, locations=locations, profiles=profiles)
        # Four primary teams + two support teams. Every team is a real agent.
        self.teams = {}
        for i in range(1,7):
            team = RescueAgent(f'RES-{i:02}', extraction_eta=9+i, update_sink=c.process_update)
            team.flush_guard = self.member3.guard
            c.register_agent(team)
            self.teams[team.agent_id] = team
        self.rescue = self.teams['RES-01']
        self.team_locations = dict(zip(self.teams, (INCIDENT_ZONE, *STATIONS.values(), 'ZONE-B')))
        self.execution = ExecutionCoordinator(c)
        self.attempted = set()
        self.patient_count = 6
        self.step_count = 0
        self.last_message = 'Ready for concurrent metropolitan response.'
        self.custody, self.recovery_events = {}, []
        self._blocked_signature, self.blocked_reason = None, None
        self._withdrawn = set()
        self.movements, self.last_movement, self.travel_minutes = [], None, 0.0
        self.audit_errors, self.unreachable_teams, self.deferred = [], set(), {}
        self._focus = None
        self._internal = False
        self._wait = {}
        self.round_count = 0
        self.round_movements = []
        self.round_actions = []
        self.display_patient = None
        self.cleanup_wait = None
        self._scene_wait = None
        self.support_claims = {}
        # Install runtime-scoped policies; legacy APIs and tests keep originals.
        validator = CompletedRescueValidator(c.registry, c.state)
        c.decision.validator = validator
        c.decision.generator.validator = validator
        c.decision.bundle.validator = validator
        c.decision.ranker = MetroRanker(validator, self)
        c.replanning = ScheduledReplanning(c.decision)

    def patient(self):
        if self._focus is not None:
            return self.commander.state.get_patient(CASE_ID, self._focus)
        pending = patient_order(self.patients())
        return next((p for p in pending if p.patient_id == self.display_patient), None) or next(iter(pending), None)

    @contextmanager
    def focus(self, pid):
        old = self._focus, self.rescue, self._blocked_signature, self.blocked_reason
        self._focus, self._blocked_signature, self.blocked_reason = pid, None, None
        self._select_team()
        try:
            yield
        finally:
            self._focus, self.rescue, self._blocked_signature, self.blocked_reason = old

    def _executing_team(self):
        plan = self.plan()
        if plan is None:
            return None
        team = self.teams[plan.rescue.agent_id]
        return team if team.snapshot()['executing_commitment'] == self.rescue_id(plan) and self.rescue_id(plan) else None

    def _select_team(self):
        plan = self.plan()
        if plan:
            self.rescue = self.teams[plan.rescue.agent_id]

    def _refresh_rescue_access(self):
        # Per-patient reachability belongs to candidate ranking, not a global
        # UNAVAILABLE flag which could exclude a team from another patient.
        # Restore only teams previously excluded by a failed deployment.
        net = self.member3.road.network
        for tid in tuple(self.unreachable_teams):
            team = self.teams[tid]
            if (team.status == AgentStatus.UNAVAILABLE and not team.ledger.active()
                    and any(net.shortest_route(self.team_locations[tid],p.location).feasible
                            for p in patient_order(self.patients()))):
                self.commander.update_agent_status(tid, AgentStatus.AVAILABLE)
                self.unreachable_teams.discard(tid)

    def _defer_if_unassigned(self):
        pass  # The outer scheduler owns patient-specific waiting state.

    def _all_deferred(self):
        return False

    def _fingerprint(self):
        return (self._resources(), tuple((p.patient_id,p.location,p.extracted,p.ready_for_transport,p.delivered)
                                        for p in self.patients()),
                tuple(sorted((c.agent_id, c.agent.value, str(c.plan_id), c.status)
                             for c in self.commander.state.list_commitments()
                             if c.status not in {'released', 'refused'})),
                tuple(sorted(self.support_claims.items())))

    def _scene_action(self):
        if not self.patients():
            return 'report_incident'
        if not patient_order(self.patients()):
            return None
        scene = self.member2.agent.scene(CASE_ID)
        if any(h.state == MitigationState.ACTIVE for h in scene.hazards.values()):
            return 'mitigate_hazards'
        if any(h.state == MitigationState.MITIGATING for h in scene.hazards.values()):
            return 'finish_mitigation'
        if any(not self.commander.is_safe_access(CASE_ID,p.location) for p in patient_order(self.patients())):
            return 'clear_scene'
        return None

    def _destination(self, plan):
        hospital = self.member4.hospital(plan.hospital.agent_id)
        ambulance = self.ambulance(plan)
        return check_destination(plan, hospital,
                                 self.commander.state.list_commitments(plan.plan_id),
                                 ambulance.mission if ambulance else None)

    def _health(self, plan):
        health = super()._health(plan)
        destination = self._destination(plan)
        if destination.authorized:
            return health
        return replace(health, reasons=tuple(dict.fromkeys((*health.reasons,
                       f"hospital_destination_unauthorized:{destination.hospital_id}:{destination.reason}"))))

    async def _drive(self, action):
        # Defense in depth: no edge is crossed on an invalid hospital ticket.
        # The HTTP API serializes all round and disruption operations.
        plan = self.plan()
        check = self._destination(plan)
        if not check.authorized:
            raise ValueError(check.reason)
        message = await super()._drive(action)
        self.movements[-1].update(hospital_id=check.hospital_id,
                                  reservation_id=check.reservation_id,
                                  destination_authorized=True)
        return message

    def _patient_action(self):
        p, plan = self.patient(), self.plan()
        if not p or p.delivered or not self.safe():
            return None
        if plan is None:
            # Do not flood the negotiation engine while every ambulance is busy.
            if not self.member3.fleet.available() or not any(t.available for t in self.teams.values()):
                return None
            return 'recover_plan' if p.extracted or p.patient_id in self.attempted or self.commander.state.list_plans(CASE_ID,p.patient_id) else 'coordinate'
        a = self.ambulance(plan)
        m = a.mission
        destination = self._destination(plan)
        if destination.admitted:
            # A partial handover must be reconciled, never redirected to a second bed.
            return 'handover' if (m and m.patient_on_board and a.phase == TransportPhase.AT_HOSPITAL
                                  and a.location == plan.hospital.location) else None
        if not m or not destination.authorized or a.phase == TransportPhase.OUT_OF_SERVICE or m.route_blocked or not self._health(plan).is_valid:
            return 'recover_transport' if m and m.patient_on_board else 'recover_plan'
        # Dispatch before extraction completes; rescue and ambulance stages
        # alternate within the same patient while other patients also progress.
        phase = a.phase
        pickup_action = None
        if phase == TransportPhase.ASSIGNED:
            pickup_action = 'depart'
        elif phase == TransportPhase.EN_ROUTE_TO_PICKUP:
            pickup, _ = a.remaining_route()
            pickup_action = 'drive_pickup' if len(pickup)>1 else 'arrive_at_pickup'
        if not p.extracted:
            team = self.teams[plan.rescue.agent_id]
            cid = self.rescue_id(plan)
            if not cid:
                return 'recover_plan'
            if not team.snapshot()['executing_commitment']:
                rescue_action = 'deploy_rescue' if self.team_locations[team.agent_id] != p.location else 'start_extraction'
            else:
                rescue_action = 'rescue_progress' if team.progress[cid].progress < 50 else 'complete_extraction'
            if pickup_action and (phase == TransportPhase.ASSIGNED or self.round_count % 2 == 0):
                return pickup_action
            return rescue_action
        if not p.ready_for_transport:
            return None
        if pickup_action:
            return pickup_action
        if phase == TransportPhase.AT_PICKUP:
            return 'load_patient'
        if phase == TransportPhase.TRANSPORTING:
            _, transport = a.remaining_route()
            return 'drive_transport' if len(transport)>1 else 'arrive_at_hospital'
        if phase == TransportPhase.AT_HOSPITAL:
            return 'handover'
        return None

    def _eligible(self):
        signature = self._fingerprint()
        rows = []
        for p in patient_order(self.patients()):
            with self.focus(p.patient_id):
                a = self._patient_action()
            if a and self._wait.get(p.patient_id, (None,))[0] != signature:
                rows.append((p.patient_id,a))
        return rows

    def next_action(self):
        if self.audit_errors:
            return None
        if self._focus is not None:
            return self._patient_action()
        if self._scene_action() == 'report_incident':
            return 'report_incident'
        if (self._scene_action() and self._scene_wait != self._fingerprint()) or self._eligible():
            return 'advance_round'
        if self.pending_cleanup() and self.cleanup_wait != self._fingerprint():
            return 'advance_round'
        return None

    def _target_disruptions(self):
        p, plan = self.patient(), self.plan()
        if not p or p.delivered:
            return []
        actions = []
        if self._executing_team():
            actions.append('fail_extraction')
        if self.safe():
            actions.append('gas_leak')
        else:
            actions.append('make_safe')
        if any(t.status == AgentStatus.FAILED and not t.ledger.active() for t in self.teams.values()):
            actions.append('restore_team')
        if plan:
            a = self.ambulance(plan)
            if a.mission:
                if a.phase != TransportPhase.OUT_OF_SERVICE:
                    actions.append('ambulance_failure')
                else:
                    actions.append('restore_ambulance')
                nodes = a.remaining_nodes()
                if any(self.member3.road.network.is_usable(x,y) for x,y in zip(nodes,nodes[1:])):
                    actions.append('close_road')
                h = self.member4.hospital(plan.hospital.agent_id)
                if any(r.plan_id == str(plan.plan_id) and r.state.value == 'held' for r in h.reservations.values()):
                    actions.append('hospital_full')
        if any(a.phase == TransportPhase.OUT_OF_SERVICE and a.mission is None for a in self.member3.fleet):
            actions.append('restore_ambulance')
        if self.member3.road.network.closed_segments:
            actions.append('reopen_roads')
        if plan is None and self.safe() and p.patient_id in self.attempted:
            actions.append('retry')
        return list(dict.fromkeys(actions))

    def disruptions(self):
        if self._focus is not None:
            return self._target_disruptions()
        return sorted({action for actions in self.target_actions().values() for action in actions} |
                      ({'cleanup'} if self.pending_cleanup() else set()))

    def target_actions(self):
        out = {}
        for p in patient_order(self.patients()):
            with self.focus(p.patient_id):
                out[p.patient_id] = self._target_disruptions()
        return out

    def _transfer_options(self, plan, a, p):
        # Reserve the support team in the scheduler while it travels. It is
        # still a real RescueAgent; custody is granted only by the existing
        # validated handoff once the team reaches the stranded vehicle.
        net = self.member3.road.network
        location = a.location
        other_claims = {tid for pid,tid in self.support_claims.items() if pid != p.patient_id}
        supports = []
        for team in self.teams.values():
            if team.available and team.agent_id not in other_claims:
                route = net.shortest_route(self.team_locations[team.agent_id], location)
                if route.feasible:
                    supports.append((route.eta, team.agent_id, tuple(route.nodes)))
        if len(supports) < 2:
            return None
        choices = []
        for v in self.member3.fleet:
            if v.phase == TransportPhase.OUT_OF_SERVICE or (v is not a and not v.is_available_for_assignment):
                continue
            for h in self.member4.hospitals:
                own = sum(r.plan_id == str(plan.plan_id) and r.state.value == 'held' for r in h.reservations.values())
                beds = h.available_beds + own
                if beds <= 0 or not h.is_suitable(p.priority,beds):
                    continue
                trip = net.plan_trip(v.location,location,h.location)
                if trip.feasible:
                    choices.append((trip.total_eta,v.agent_id,h.agent_id))
        if not choices:
            return None
        preferred = self.support_claims.get(p.patient_id)
        return next((s for s in supports if s[1]==preferred),min(supports)),min(choices)

    async def _recover_transport(self):
        p, plan = self.patient(), self.plan()
        a = self.ambulance(plan)
        if not a or not a.mission or not a.mission.patient_on_board:
            self.support_claims.pop(p.patient_id,None)
            return self._blocked('No matching onboard patient')
        options = self._transfer_options(plan,a,p)
        if not options:
            self.support_claims.pop(p.patient_id,None)
            return self._blocked('Waiting for reachable support and replacement transportation; patient remains aboard')
        self.support_claims[p.patient_id] = options[0][1]
        result = await super()._recover_transport()
        if p.patient_id in self.custody or not self.plan():
            self.support_claims.pop(p.patient_id,None)
        return result

    async def _recover_plan(self):
        p, c = self.patient(), self.commander
        if not self.safe():
            return self._blocked('Pickup site is not cleared')
        if any(a.mission and a.mission.patient_id == p.patient_id and a.mission.patient_on_board for a in self.member3.fleet):
            return self._blocked('Patient aboard; supervised transfer required')
        current = self.plan()
        if current and self._health(current).is_valid:
            return 'Existing response remains valid.'
        await self._withdraw('Safe withdrawal for replacement assignment')
        previous = c.state.list_plans(CASE_ID,p.patient_id)
        old_id = current.plan_id if current else previous[-1].plan_id if previous else None
        async with c.decision._lock:
            for old in previous:
                if old.status == TaskStatus.CONFIRMED or (old.status == TaskStatus.FAILED and any(
                        x.status not in {'released','refused'} for x in c.state.list_commitments(old.plan_id))):
                    result = await c.decision.bundle.rollback(old.plan_id,'Parallel adaptive recovery')
                    if result.unresolved_commitments:
                        return self._blocked('Previous resource release incomplete; patient protected')
        await self.flush()
        await self._restore_withdrawn()
        await self.flush()
        self.attempted.add(p.patient_id)
        self._record(EventType.REPLANNING_STARTED,'Negotiating replacement response',p,old_plan_id=str(old_id) if old_id else None)
        result = await c.coordinate_patient(CASE_ID,p.patient_id)
        await self.flush()
        if not result.confirmed:
            self._record(EventType.REPLANNING_FAILED,result.reason or 'No feasible response',p,old_plan_id=str(old_id) if old_id else None,new_plan_id=None,status=result.status)
            return self._blocked(result.reason or 'No feasible response')
        self._record(EventType.REPLANNING_COMPLETED,'Replacement response confirmed',p,old_plan_id=str(old_id) if old_id else None,new_plan_id=str(result.plan.plan_id),status='replanned')
        return f'{p.patient_id}: {result.plan.vehicle.agent_id} → {result.plan.hospital.agent_id}.'

    async def _one(self,pid,action):
        with self.focus(pid):
            plan = self.plan()
            if plan and action in {'depart','drive_pickup','arrive_at_pickup','load_patient',
                                   'drive_transport','arrive_at_hospital','handover'}:
                check = self._destination(plan)
                if not check.authorized and not (action == 'handover' and check.admitted):
                    a = self.ambulance(plan)
                    action = 'recover_transport' if a.mission and a.mission.patient_on_board else 'recover_plan'
            self._internal = True
            try:
                await super().perform(action,patients=self.patient_count)
                message = self.last_message
                if self.blocked_reason:
                    self._wait[pid] = (self._fingerprint(),self.blocked_reason)
                else:
                    self._wait.pop(pid,None)
                self.round_actions.append({'patient_id':pid,'action':action,'message':message})
            finally:
                self._internal = False
        if self.audit_errors:
            raise RuntimeError('; '.join(self.audit_errors))

    async def _global_scene(self,action):
        # Withdraw each active extraction before re-entry. No automatic repair
        # of a failed ambulance/team. The mitigation agent owns hazard clearance.
        for p in patient_order(self.patients()):
            with self.focus(p.patient_id):
                if self._executing_team():
                    await self._withdraw('Safety withdrawal due to active hazard')
        agent = self.member2.agent
        scene = agent.scene(CASE_ID)
        if action == 'mitigate_hazards':
            for h in list(scene.hazards.values()):
                if h.state == MitigationState.ACTIVE:
                    agent.start_mitigation(CASE_ID,h.hazard_id)
        elif action == 'finish_mitigation':
            for h in list(scene.hazards.values()):
                if h.state == MitigationState.MITIGATING:
                    agent.complete_mitigation(CASE_ID,h.hazard_id)
        elif action == 'clear_scene':
            for node in sorted({INCIDENT_ZONE}|{p.location for p in patient_order(self.patients())}):
                if not scene.hazards_in(node):
                    agent.clear_zone(CASE_ID,node)
        await self.flush()
        await self._restore_withdrawn()
        await self.flush()
        self._scene_wait = self._fingerprint() if action == 'clear_scene' and self._scene_action() == 'clear_scene' else None
        self.step_count += 1
        self.round_actions.append({'patient_id':None,'action':action,'message':action.replace('_',' ').capitalize()})

    async def perform(self,action,*,patients=6,patient_id=None):
        if self.audit_errors and action != 'cleanup':
            raise ValueError('State invariant violation; reset or inspect diagnostics')
        self.round_movements, self.round_actions = [], []
        start = len(self.movements)
        self.last_movement = None
        if action == 'report_incident' and self.next_action() == action:
            await self._report_initial_scene(patients)
        elif action == 'advance_round' and self.next_action() == action:
            self.round_count += 1
            cleanup = self.pending_cleanup()
            if cleanup and self.cleanup_wait != self._fingerprint():
                result = await self.execution.complete_handover(cleanup.plan_id)
                await self.flush()
                self.cleanup_wait = self._fingerprint() if result.status == 'cleanup_required' else None
            scene_action = self._scene_action()
            if scene_action and scene_action != 'report_incident' and self._scene_wait != self._fingerprint():
                await self._global_scene(scene_action)
            else:
                # Revalidate before each operation: an earlier patient may
                # have reserved the last bed or released the only free vehicle.
                # At most one transport-recovery movement per round, so a
                # support team cannot be visually moved twice in the same batch.
                recovery_used = False
                for pid,_ in self._eligible():
                    with self.focus(pid):
                        step = self._patient_action()
                    if not step or (step == 'recover_transport' and recovery_used):
                        continue
                    if step == 'recover_transport':
                        recovery_used = True
                    await self._one(pid,step)
            self.last_message = ' | '.join(r['message'] for r in self.round_actions) or 'Resource cleanup round.'
        elif action == 'cleanup' and self.pending_cleanup():
            result = await self.execution.complete_handover(self.pending_cleanup().plan_id)
            await self.flush()
            self.cleanup_wait = self._fingerprint() if result.status == 'cleanup_required' else None
        else:
            targets = self.target_actions()
            pid = patient_id or (self.patient().patient_id if self.patient() else None)
            if not pid or action not in targets.get(pid,[]):
                raise ValueError('Select a patient with an available disruption or recovery action')
            self.display_patient = pid
            if action == 'gas_leak':
                await secondary_gas_leak(self.member2)
                await self.flush()
                self.last_message = 'Gas leak reported; automatic safety recovery scheduled.'
            elif action == 'hospital_full':
                # Hospital-wide loss, not just the selected patient's local event.
                # mark_full withdraws all nonoccupied staffed beds and revokes
                # EVERY held reservation. Never fabricate admissions to fill beds.
                with self.focus(pid):
                    plan = self.plan()
                    hospital = self.member4.hospital(plan.hospital.agent_id)
                affected = [p.patient_id for p in self.commander.state.list_plans()
                            if p.status == TaskStatus.CONFIRMED and p.hospital.agent_id == hospital.agent_id]
                hospital.mark_full(reason='Operator withdrew hospital admission capacity')
                await self.flush()
                self.step_count += 1
                self.last_message = (f'{hospital.agent_id} unavailable for new admissions. '
                                     f'Suspended {len(affected)} destination(s); '
                                     'automatic reassignment scheduled for ' + ', '.join(affected))
                self.round_actions.append({'patient_id':pid,'action':action,'message':self.last_message})
            elif action == 'make_safe':
                scene_action = self._scene_action()
                if scene_action:
                    await self._global_scene(scene_action)
            else:
                await self._one(pid,action)
            self._wait.clear()
            self._scene_wait = None
        self.round_movements = self.movements[start:]
        self.last_movement = self.round_movements[-1] if self.round_movements else None
        # Release a travelling support claim if the original mission is now
        # healthy (for example, a repaired vehicle or reopened route).
        active_ids = set()
        for p in patient_order(self.patients()):
            with self.focus(p.patient_id):
                if self._patient_action() == 'recover_transport':
                    active_ids.add(p.patient_id)
        self.support_claims = {pid:tid for pid,tid in self.support_claims.items() if pid in active_ids}
        self.audit_errors = self._check_invariants()
        return self.snapshot()

    def _check_invariants(self):
        errors = super()._check_invariants()
        for h in self.member4.hospitals:
            try:
                capacity_view(h.snapshot(), self.hospital_config[h.agent_id][1], in_service=h.in_service)
            except ValueError as exc:
                errors.append(f'{h.agent_id}: {exc}')
            holds = [r for r in h.reservations.values() if r.state.value == 'held']
            if len(holds) != h.held_beds:
                errors.append(f'{h.agent_id}: held-bed count does not match reservations')
            if len({(r.case_id, r.patient_id) for r in holds}) != len(holds):
                errors.append(f'{h.agent_id}: duplicate patient reservations')
        return errors

    def hospital_options(self):
        out = {}
        net = self.member3.road.network
        for p in patient_order(self.patients()):
            plan = next((x for x in self.commander.state.list_plans(CASE_ID,p.patient_id)
                         if x.status == TaskStatus.CONFIRMED),None)
            ambulance = self.ambulance(plan) if plan else None
            origin = (ambulance.location if ambulance and ambulance.mission
                      and ambulance.mission.patient_on_board else p.location)
            rows = []
            for h in self.member4.hospitals:
                previously_selected = bool(plan and plan.hospital.agent_id == h.agent_id)
                ticket = self._destination(plan) if previously_selected else None
                own = bool(ticket and ticket.authorized)
                beds = h.available_beds + int(own)
                route = net.shortest_route(origin,h.location)
                suitable = beds > 0 and h.is_suitable(p.priority,beds)
                rows.append({'hospital_id':h.agent_id,'name':h.name,'travel_eta':route.eta,
                             'origin':origin,'free_beds':h.available_beds,'own_reserved':bool(own),
                             'eligible':bool(suitable and route.feasible),
                             'reason':hospital_reason(in_service=h.in_service, own_reserved=bool(own),
                                                      beds=beds, suitable=suitable, reachable=route.feasible),
                             'selected':own, 'previous_destination':previously_selected and not own,
                             'reservation_id':ticket.reservation_id if own else None,
                             'destination_reason':ticket.reason if ticket else None})
            out[p.patient_id] = sorted(rows,key=lambda h:(not h['eligible'], h['travel_eta'] if h['travel_eta'] is not None else float('inf'),h['hospital_id']))
        return out

    def snapshot(self):
        if self._internal:
            return {}  # Parent lifecycle methods return snapshots; the outer round owns publication.
        next_action = self.next_action()
        targets = self.target_actions()
        p = self.patient()
        if p:
            with self.focus(p.patient_id):
                out = super().snapshot()
        else:
            out = super().snapshot()
        dispatch = {}
        for plan in self.commander.state.list_plans():
            if plan.status != TaskStatus.CONFIRMED:
                continue
            ticket = self._destination(plan)
            dispatch[plan.patient_id] = {**ticket.snapshot(), 'plan_id':str(plan.plan_id),
                                        'vehicle_id':plan.vehicle.agent_id}
        for nav in out.get('navigation', []):
            ticket = dispatch.get(nav['patient_id'])
            allowed = bool(ticket and ticket['authorized'] and ticket['plan_id'] == nav['plan_id'])
            nav['destination_authorized'] = allowed
            nav['destination_reason'] = ticket['reason'] if ticket else 'No confirmed destination'
            nav['hospital_id'] = ticket['hospital_id'] if allowed else None
            nav['reservation_id'] = ticket['reservation_id'] if allowed else None
            if not allowed:
                nav.update(blocked=True, pickup_remaining=[], transport_remaining=[], next_node=None)
        out['dispatch_authorizations'] = dispatch
        out['dispatch_version'] = 'live-hospital-guard-v3'
        # Do not rely on the old monitor alone in the diagnostic view.
        out['health'] = [{'plan_id':str(plan.plan_id),'reasons':list(self._health(plan).reasons)}
                         for plan in self.commander.state.list_plans() if plan.status == TaskStatus.CONFIRMED]
        out['hospitals'] = [{**h.snapshot(), **capacity_view(h.snapshot(), self.hospital_config[h.agent_id][1], in_service=h.in_service)}
                            for h in self.member4.hospitals]
        out['admissions'] = [{'patient_id': a.patient_id, 'case_id': a.case_id,
                              'hospital_id': h.agent_id, 'hospital_name': h.name,
                              'reservation_id': a.reservation_id}
                             for h in self.member4.hospitals for a in h.admitted.values()]
        out.update(scenario='parallel_city',city_layout=layout(),next_action=next_action,
                   disruptions=self.disruptions(),global_actions=['cleanup'] if self.pending_cleanup() else [],
                   target_actions=targets,round_count=self.round_count,
                   round_movements=list(self.round_movements),round_actions=list(self.round_actions),
                   blocked_reason=None if next_action else ('; '.join(self.audit_errors) if self.audit_errors else
                       'No currently feasible response. Inspect waiting patients and available resources.' if patient_order(self.patients()) else None),
                   waiting_patients=[{'patient_id':p.patient_id,'reason':self._wait.get(p.patient_id,(None,'Waiting for an available response bundle'))[1]}
                                     for p in patient_order(self.patients()) if not any(x.patient_id==p.patient_id and x.status==TaskStatus.CONFIRMED for x in self.commander.state.list_plans())],
                   hospital_options=self.hospital_options(),hospital_policy='Severity-first dispatch; all staffed beds usable; minimum feasible patient-to-hospital travel time; total response ETA breaks ties')
        return out
