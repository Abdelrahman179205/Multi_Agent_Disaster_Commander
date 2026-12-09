"""City presentation runtime: stepwise movement, explicit recovery and invariants.

The established decision engine still chooses the plan. This layer schedules
actual agent methods; travel advances by one usable directed graph edge. The
legacy demo/operational APIs are not changed by this presentation upgrade.
"""
from agents.emergency_vehicle import TransportPhase
from agents.incident_mitigation.models import HazardSeverity, HazardType
from agents.incident_mitigation.scenario import (CASE_ID, INCIDENT_ZONE, GAS_LEAK_ID, COLLAPSE_ID, ENTRY_ROUTE_ID, demo_incident)
from commander.trace import EventType
from common.enums import AgentStatus, TaskStatus
from simulation.adaptive_recovery import AdaptiveCommandCenter
from simulation.verified_travel import next_edge


class AuditedCommandCenter(AdaptiveCommandCenter):
    max_patients = 3

    def __init__(self, **configuration):
        super().__init__(**configuration)
        self.movements = []
        self.last_movement = None
        self.travel_minutes = 0.0
        self.audit_errors = []
        self.unreachable_teams = set()
        self.deferred = {}

    def _resources(self):
        # No timestamps or trace IDs: repeated unsuccessful negotiations must
        # not masquerade as a resource change and cause endless retries.
        network = self.member3.road.network
        return (tuple(sorted(network.closed_segments)), tuple(sorted(network.unavailable_segments)),
                tuple((i.case_id, i.hazard_status.value, tuple(i.safe_zones))
                      for i in self.commander.state.list_incidents()),
                tuple((a.agent_id, a.phase.value, a.location, bool(a.mission))
                      for a in self.member3.fleet),
                tuple((h.agent_id, h.total_beds, h.occupied_beds, h.held_beds, h.status.value)
                      for h in self.member4.hospitals),
                tuple((t.agent_id, t.status.value, bool(t.ledger.active()), self.team_locations[t.agent_id])
                      for t in self.teams.values()))

    def patient(self):
        waiting = [p for p in self.patients() if not p.delivered]
        if not waiting:
            return None
        deferred = getattr(self, 'deferred', {})
        if not deferred:
            return waiting[0]
        signature = self._resources()
        # Never switch away from a mission which retains custody or resources.
        for p in waiting:
            if (p.patient_id in self.custody or any(a.mission and a.mission.patient_id == p.patient_id
                                                   for a in self.member3.fleet)
                    or any(x.status == TaskStatus.CONFIRMED for x in
                           self.commander.state.list_plans(CASE_ID, p.patient_id))):
                return p
        return next((p for p in waiting if deferred.get(p.patient_id, (None,))[0] != signature), waiting[0])

    def _all_deferred(self):
        waiting = [p for p in self.patients() if not p.delivered]
        return bool(waiting) and all(self.deferred.get(p.patient_id, (None,))[0] == self._resources() for p in waiting)

    def _defer_if_unassigned(self):
        p = self.patient()
        if (not p or not self.blocked_reason or self.plan() or p.patient_id in self.custody
                or self._executing_team() or any(a.mission and a.mission.patient_id == p.patient_id for a in self.member3.fleet)):
            return
        if any(c.status not in {'released', 'refused'} for plan in self.commander.state.list_plans(CASE_ID, p.patient_id)
               for c in self.commander.state.list_commitments(plan.plan_id)):
            return
        self.deferred[p.patient_id] = (self._resources(), self.blocked_reason)
        if not self._all_deferred() and self.patient().patient_id != p.patient_id:
            self.last_message = f'{p.patient_id} is waiting for a feasible response; evaluating {self.patient().patient_id} next.'
            self._blocked_signature = None
            self.blocked_reason = None

    def _refresh_rescue_access(self):
        """Exclude only genuinely unreachable, unassigned teams; never repair a failure."""
        p = self.patient()
        network = self.member3.road.network
        for tid, team in self.teams.items():
            can_reach = not p or p.extracted or network.shortest_route(self.team_locations[tid], p.location).feasible
            if tid in self.unreachable_teams and can_reach:
                if team.status == AgentStatus.UNAVAILABLE and not team.ledger.active():
                    self.commander.update_agent_status(tid, AgentStatus.AVAILABLE)
                self.unreachable_teams.discard(tid)
            elif not can_reach and team.available:
                self.commander.update_agent_status(tid, AgentStatus.UNAVAILABLE)
                self.unreachable_teams.add(tid)

    def next_action(self):
        if getattr(self, 'audit_errors', []):
            return None
        if getattr(self, 'deferred', {}) and self._all_deferred() and not self.pending_cleanup():
            return None
        action = super().next_action()
        plan = self.plan()
        if not plan:
            return action
        a = self.ambulance(plan)
        if action == 'start_extraction' and self.team_locations[plan.rescue.agent_id] != self.patient().location:
            return 'deploy_rescue'
        if action in {'arrive_at_pickup', 'arrive_at_hospital'}:
            pickup, transport = a.remaining_route()
            leg = pickup if action == 'arrive_at_pickup' else transport
            if len(leg) > 1:
                return 'drive_pickup' if action == 'arrive_at_pickup' else 'drive_transport'
        return action

    def _log_movement(self, actor_id, actor_kind, p, plan, edge, leg, revision=None):
        origin, destination, minutes = edge
        self.travel_minutes += minutes
        event = {'sequence': len(self.movements) + 1, 'actor_id': actor_id,
                 'actor_kind': actor_kind, 'case_id': plan.case_id, 'patient_id': p.patient_id,
                 'plan_id': str(plan.plan_id), 'leg': leg, 'origin': origin, 'destination': destination,
                 'minutes': minutes, 'route_revision': revision}
        self.movements.append(event)
        self.last_movement = event
        self.commander.trace.record(EventType.VEHICLE_PROGRESS,
                                    f'{actor_id} travelled {origin} -> {destination} ({minutes:g} simulated min)',
                                    case_id=plan.case_id, patient_id=p.patient_id,
                                    conversation_id=plan.conversation_id, agent_id=actor_id, details=event)

    async def _drive(self, action):
        c, p, plan = self.commander, self.patient(), self.plan()
        a = self.ambulance(plan)
        phase = TransportPhase.EN_ROUTE_TO_PICKUP if action == 'drive_pickup' else TransportPhase.TRANSPORTING
        async with c.decision._lock:
            if not plan or not a.mission or a.phase != phase or not self._health(plan).is_valid:
                raise ValueError('No authorized drivable mission for this action')
            if not c.state.has_full_commitment_bundle(plan.plan_id) or not a.ledger.is_active(a.mission.commitment_id):
                raise ValueError('Movement requires the accepted resource commitments')
            if a.mission.plan_id != str(plan.plan_id) or a.mission.patient_id != p.patient_id:
                raise ValueError('Movement mission identity does not match the plan')
            if action == 'drive_transport' and not a.mission.patient_on_board:
                raise ValueError('Transport movement requires patient custody')
            pickup, transport = a.remaining_route()
            leg = pickup if action == 'drive_pickup' else transport
            edge = next_edge(self.member3.road.network, a.location, leg)
            if edge is None:
                raise ValueError('Already at the end of the leg; acknowledge arrival first')
            a.advance(edge[1])
            if a.location != edge[1]:
                raise RuntimeError('Ambulance did not confirm its destination node')
            self._log_movement(a.agent_id, 'ambulance', p, plan, edge,
                               'pickup' if action == 'drive_pickup' else 'transport', a.mission.route_revision)
        return f'{a.agent_id} drove {edge[0]} → {edge[1]} ({edge[2]:g} simulated min).'

    def _move_team(self, tid, p, plan, route, leg):
        edge = next_edge(self.member3.road.network, self.team_locations[tid], route)
        if edge is None:
            return None
        self.team_locations[tid] = edge[1]
        self._log_movement(tid, 'rescue', p, plan, edge, leg)
        return f'{tid} travelled {edge[0]} → {edge[1]} ({edge[2]:g} simulated min).'

    async def _deploy_rescue(self):
        p, plan = self.patient(), self.plan()
        tid = plan.rescue.agent_id
        team = self.teams[tid]
        route = self.member3.road.network.shortest_route(self.team_locations[tid], p.location)
        if not route.feasible:
            # A committed but not yet executing team cannot reach the incident.
            # Exclude it from negotiations until access changes, then use the
            # existing acknowledged rollback and replacement protocol.
            if team.snapshot()['executing_commitment']:
                raise ValueError('Cannot change an executing rescue team through deployment')
            self.commander.update_agent_status(tid, AgentStatus.UNAVAILABLE)
            self.unreachable_teams.add(tid)
            return await self._recover_plan()
        if not self.rescue_id(plan) or not team.ledger.is_active(self.rescue_id(plan)) or not self.safe():
            raise ValueError('Rescue deployment requires a safe, accepted assignment')
        message = self._move_team(tid, p, plan, route.nodes, 'rescue')
        return message or f'{tid} arrived at the rescue location.'

    async def _recover_transport(self):
        """Move support to the actual stranded vehicle before custody handoff.

        The parent implements the existing guarded transfer, rollback and
        replacement negotiation. Until a support team is physically at the
        same simulated node, the patient remains aboard the original vehicle.
        """
        p, plan = self.patient(), self.plan()
        a = self.ambulance(plan)
        if not a or not a.mission or not a.mission.patient_on_board:
            return self._blocked('No active patient custody for recovery')
        if any(p.patient_id in h.admitted and h.admitted[p.patient_id].case_id == CASE_ID for h in self.member4.hospitals):
            return self._blocked('Hospital admission already exists; reconcile the existing handover before moving the patient')
        options = self._transfer_options(plan, a, p)
        if not options:
            return self._blocked('No reachable support and feasible replacement trip; patient remains in the current ambulance')
        (_, tid, route), _ = options
        if self.team_locations[tid] != a.location:
            return self._move_team(tid, p, plan, route, 'support')
        return await super()._recover_transport()

    def _check_invariants(self):
        """Fail visibly on inconsistent custody or an impossible completed mission."""
        errors = []
        for p in self.patients():
            onboard = [a for a in self.member3.fleet if a.mission and a.mission.patient_id == p.patient_id
                       and a.mission.patient_on_board]
            held = p.patient_id in self.custody
            admitted = [h for h in self.member4.hospitals if p.patient_id in h.admitted
                        and h.admitted[p.patient_id].case_id == CASE_ID]
            if len(onboard) + int(held) > 1:
                errors.append(f'{p.patient_id}: multiple transport custodians')
            if len(admitted) > 1:
                errors.append(f'{p.patient_id}: duplicate hospital admission')
            if p.delivered and (len(admitted) != 1 or onboard or held):
                errors.append(f'{p.patient_id}: delivery does not match hospital and custody records')
            if p.delivered and len([x for x in self.commander.state.list_plans(CASE_ID,p.patient_id)
                                   if x.status == TaskStatus.COMPLETED]) != 1:
                errors.append(f'{p.patient_id}: delivery does not match a completed plan')
            if onboard and (not p.extracted or not p.ready_for_transport):
                errors.append(f'{p.patient_id}: transported before rescue readiness')
            if held and self.teams[self.custody[p.patient_id]['team_id']].status != AgentStatus.BUSY:
                errors.append(f'{p.patient_id}: support custody is not reserved')
        return errors

    async def _report_initial_scene(self, patients):
        if type(patients) is not int or not 1 <= patients <= self.max_patients:
            raise ValueError(f'Select 1 to {self.max_patients} patients')
        self.patient_count = patients
        agent = self.member2.agent
        incident = demo_incident(patients)
        self.member2.open_incident(incident, sim_time=0)
        agent.report_hazard(CASE_ID, HazardType.GAS_LEAK, [INCIDENT_ZONE],
                            hazard_id=GAS_LEAK_ID, severity=HazardSeverity.CRITICAL,
                            description='Ruptured gas main', sim_time=0)
        agent.report_hazard(CASE_ID, HazardType.STRUCTURAL_COLLAPSE, [INCIDENT_ZONE],
                            hazard_id=COLLAPSE_ID, description='Partial floor collapse', sim_time=0)
        agent.add_entry_route(CASE_ID, ENTRY_ROUTE_ID, INCIDENT_ZONE, sim_time=0)
        for patient in incident.patients:
            agent.add_victim_report(CASE_ID, INCIDENT_ZONE, priority=patient.priority,
                                    patient_id=patient.patient_id, sim_time=1)
        await self.flush()
        self.step_count += 1
        self.last_message = 'Incident reported: gas leak and structural damage. Mitigation must clear the scene before rescue.'

    async def perform(self, action, *, patients=2):
        if self.audit_errors and action not in {'cleanup'}:
            raise ValueError('Invariant violation: ' + '; '.join(self.audit_errors))
        if action != self.next_action() and action not in self.disruptions():
            raise ValueError('Action is not available in the current simulation state')
        self.last_movement = None
        if action == 'retry' and self.patient():
            self.deferred.pop(self.patient().patient_id, None)
        if action == 'report_incident':
            await self._report_initial_scene(patients)
        elif action in {'drive_pickup', 'drive_transport', 'deploy_rescue'}:
            self._blocked_signature = None
            self.blocked_reason = None
            self._select_team()
            self.last_message = await (self._deploy_rescue() if action == 'deploy_rescue' else self._drive(action))
            await self.flush()
            self.step_count += 1
        else:
            if action in {'arrive_at_pickup', 'arrive_at_hospital'}:
                a = self.ambulance(self.plan())
                destination = a.mission.pickup_location if action == 'arrive_at_pickup' else a.mission.hospital_location
                if a.location != destination:
                    raise ValueError('Travel all route segments before acknowledging arrival')
            await super().perform(action, patients=patients)
        self._refresh_rescue_access()
        self._defer_if_unassigned()
        self.audit_errors = self._check_invariants()
        return self.snapshot()

    def snapshot(self):
        out = super().snapshot()
        navigation = []
        for a in self.member3.fleet:
            if not a.mission:
                continue
            pickup, transport = a.remaining_route()
            leg = pickup if pickup is not None else transport
            navigation.append({'agent_id': a.agent_id, 'plan_id': a.mission.plan_id,
                               'patient_id': a.mission.patient_id, 'location': a.location,
                               'pickup_remaining': pickup or [], 'transport_remaining': transport,
                               'next_node': leg[1] if len(leg) > 1 else None,
                               'revision': a.mission.route_revision, 'blocked': a.mission.route_blocked})
        waiting = [{'patient_id': pid, 'reason': reason} for pid,(sig,reason) in self.deferred.items()
                   if sig == self._resources() and any(p.patient_id == pid and not p.delivered for p in self.patients())]
        support_navigation = None
        plan, p = self.plan(), self.patient()
        if plan and p:
            if out['next_action'] == 'deploy_rescue':
                tid = plan.rescue.agent_id
                route = self.member3.road.network.shortest_route(self.team_locations[tid], p.location)
                if route.feasible:
                    support_navigation = {'agent_id': tid, 'kind': 'rescue', 'remaining': list(route.nodes)}
            elif out['next_action'] == 'recover_transport':
                a = self.ambulance(plan)
                if a and a.mission and a.mission.patient_on_board:
                    options = self._transfer_options(plan, a, p)
                    if options:
                        (_, tid, route), _ = options
                        support_navigation = {'agent_id': tid, 'kind': 'support', 'remaining': list(route)}
        out.update(logic_version='segment_verified_v2', navigation=navigation, support_navigation=support_navigation,
                   last_movement=self.last_movement, movement_history=list(self.movements),
                   travel_minutes=self.travel_minutes, audit_errors=list(self.audit_errors), waiting_patients=waiting)
        if self.audit_errors:
            out['blocked_reason'] = 'State invariant violation: ' + '; '.join(self.audit_errors)
        elif self._all_deferred():
            out['blocked_reason'] = '; '.join(f"{w['patient_id']}: {w['reason']}" for w in waiting)
        return out
