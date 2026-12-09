"""Recovery-aware presentation runtime (academic simulation, not medical dispatch).

Recovery actions are scheduled by the same serialized API as normal execution.
No failure is silently undone. A finite support team may take temporary custody
at a reachable cleared node before a replacement bundle is negotiated.
"""
from agents.emergency_vehicle import TransportPhase
from agents.incident_mitigation.models import MitigationState
from agents.incident_mitigation.scenario import CASE_ID, GAS_LEAK_ID, COLLAPSE_ID, INCIDENT_ZONE
from agents.rescue import RescueAgent
from commander.trace import EventType
from common.enums import AgentType, AgentStatus, TaskStatus
from simulation.command_center import CommandCenter
from simulation.approach_sync import sync_approach
from simulation.route_sync import sync_transport_route


class AdaptiveCommandCenter(CommandCenter):
    def __init__(self, **configuration):
        super().__init__(**configuration)
        self.teams = {self.rescue.agent_id: self.rescue}
        for i in (2, 3):
            team = RescueAgent(f"RES-{i:02}", extraction_eta=10 + i,
                               update_sink=self.commander.process_update)
            team.flush_guard = self.member3.guard
            self.commander.register_agent(team)
            self.teams[team.agent_id] = team
        # These are explicit scenario assumptions for rescue support dispatch.
        self.team_locations = {"RES-01": "ZONE-A", "RES-02": "STATION-AMB-01",
                               "RES-03": "STATION-AMB-02"}
        self.custody = {}  # patient_id -> support-team handoff record
        self.recovery_events = []
        self._blocked_signature = None
        self.blocked_reason = None
        self._withdrawn = set()

    def _select_team(self):
        plan = self.plan()
        if plan:
            self.rescue = self.teams[plan.rescue.agent_id]
        else:
            executing = next((t for t in self.teams.values()
                              if t.snapshot()["executing_commitment"]), None)
            if executing:
                self.rescue = executing

    def _executing_team(self):
        return next((t for t in self.teams.values()
                     if t.snapshot()["executing_commitment"]), None)

    def _signature(self):
        p = self.patient()
        net = self.member3.road.network
        return (p.patient_id if p else None, self.safe(),
                tuple(sorted(net.closed_segments)), tuple(sorted(net.unavailable_segments)),
                tuple((a.agent_id, a.phase.value, a.location) for a in self.member3.fleet),
                tuple((h.agent_id, h.total_beds, h.occupied_beds, h.status.value)
                      for h in self.member4.hospitals),
                tuple((t.agent_id, t.status.value, bool(t.ledger.active())) for t in self.teams.values()),
                bool(self.pending_cleanup()))

    def _blocked(self, reason):
        self.blocked_reason = reason
        self._blocked_signature = self._signature()
        return reason

    def _record(self, kind, text, p, **details):
        self.commander.trace.record(kind, text, case_id=CASE_ID,
                                    patient_id=p.patient_id if p else None, details=details)
        self.recovery_events.append({"patient_id": p.patient_id if p else None,
                                     "description": text, **details})

    def _health(self, plan):
        return self.commander.replanning.monitor.assess(plan.plan_id)

    def next_action(self):
        if self._blocked_signature is not None and self._signature() == self._blocked_signature:
            return None
        if self.pending_cleanup():
            return "cleanup"
        if not self.patients():
            return "report_incident"
        p = self.patient()
        if p is None:
            return None
        if not self.safe():
            if self._executing_team():
                return "withdraw_for_safety"
            scene = self.member2.agent.scene(CASE_ID)
            if any(h.state == MitigationState.ACTIVE for h in scene.hazards.values()):
                return "mitigate_hazards"
            if any(h.state == MitigationState.MITIGATING for h in scene.hazards.values()):
                return "finish_mitigation"
            return "clear_scene"
        plan = self.plan()
        if plan is None:
            return "recover_plan" if p.extracted or p.patient_id in self.attempted or self.commander.state.list_plans(CASE_ID, p.patient_id) else "coordinate"
        a = self.ambulance(plan)
        m = a.mission
        if not m or a.phase == TransportPhase.OUT_OF_SERVICE or m.route_blocked or not self._health(plan).is_valid:
            return "recover_transport" if m and m.patient_on_board else "recover_plan"
        return super().next_action()

    def disruptions(self):
        actions = super().disruptions()
        if any(t.status == AgentStatus.FAILED and not t.ledger.active() for t in self.teams.values()) and "restore_team" not in actions:
            actions.append("restore_team")
        if self.patient() and self.safe() and "gas_leak" not in actions:
            actions.append("gas_leak")
        if self.patient() and self.plan() and self.ambulance(self.plan()).phase == TransportPhase.OUT_OF_SERVICE and "restore_ambulance" not in actions:
            actions.append("restore_ambulance")
        if self.patient() and any(a.phase == TransportPhase.OUT_OF_SERVICE and a.mission is None for a in self.member3.fleet) and "restore_ambulance" not in actions:
            actions.append("restore_ambulance")
        return actions

    async def flush(self):
        for _ in range(12):
            await self.member2.flush()
            await self.member4.flush()
            await self.member3.flush()
            for team in self.teams.values():
                await team.flush_updates()
            if not (self.member3.queued_updates() or any(t.outbox for t in self.teams.values())
                    or any(h.outbox for h in self.member4.hospitals)):
                break
        else:
            raise RuntimeError("Agent queues did not settle")
        self._select_team()
        for plan in self.commander.state.list_plans():
            if plan.status != TaskStatus.CONFIRMED:
                continue
            a = self.ambulance(plan)
            if not a.mission or a.mission.route_blocked:
                continue
            if a.mission.patient_on_board and a.phase in {TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL}:
                await sync_transport_route(self.commander, plan.plan_id)
            elif not a.mission.patient_on_board and a.phase in {TransportPhase.ASSIGNED, TransportPhase.EN_ROUTE_TO_PICKUP, TransportPhase.AT_PICKUP}:
                await sync_approach(self.commander, plan.plan_id)

    async def _withdraw(self, reason):
        team = self._executing_team()
        if team:
            team.fail_extraction(team.snapshot()["executing_commitment"], reason)
            self._withdrawn.add(team.agent_id)
            await team.flush_updates()

    async def _restore_withdrawn(self):
        # Only planned withdrawals, never an injected equipment/team failure.
        for tid in sorted(self._withdrawn):
            team = self.teams[tid]
            if team.status == AgentStatus.FAILED and not team.ledger.active():
                team.restore_service()
                await team.flush_updates()
        self._withdrawn = {tid for tid in self._withdrawn if self.teams[tid].status == AgentStatus.FAILED}

    async def _recover_plan(self):
        p = self.patient()
        c = self.commander
        if not self.safe():
            return self._blocked("Pickup site is not cleared")
        if self._executing_team():
            await self._withdraw("Planned withdrawal for replacement assignment")
        self.attempted.add(p.patient_id)
        await self._restore_withdrawn()
        await self.flush()
        current = self.plan()
        if current and self._health(current).is_valid:
            return "Replacement response confirmed; continuing mission."
        previous = c.state.list_plans(CASE_ID, p.patient_id)
        old_id = current.plan_id if current else (previous[-1].plan_id if previous else None)
        self._record(EventType.REPLANNING_STARTED, "Recovering the response assignment", p,
                     old_plan_id=str(old_id) if old_id else None)
        async with c.decision._lock:
            # A patient aboard must never enter this rollback path.
            if any(a.mission and a.mission.patient_id == p.patient_id and a.mission.patient_on_board
                   for a in self.member3.fleet):
                return self._blocked("Patient still in ambulance; supervised transfer required")
            for old in previous:
                if old.status == TaskStatus.CONFIRMED or (old.status == TaskStatus.FAILED and any(
                        x.status not in {"released", "refused"} for x in c.state.list_commitments(old.plan_id))):
                    outcome = await c.decision.bundle.rollback(old.plan_id, "Adaptive recovery")
                    if outcome.unresolved_commitments:
                        return self._blocked("Resource release not acknowledged; custody retained")
            result = await c.decision._coordinate_locked(CASE_ID, p.patient_id)
        await self.flush()
        if not result.confirmed:
            self._record(EventType.REPLANNING_FAILED, result.reason or "No feasible replacement", p,
                         old_plan_id=str(old_id) if old_id else None, new_plan_id=None, status=result.status)
            return self._blocked(result.reason or "No feasible replacement resource bundle")
        self._record(EventType.REPLANNING_COMPLETED, "Replacement plan confirmed", p,
                     old_plan_id=str(old_id) if old_id else None, new_plan_id=str(result.plan.plan_id), status="replanned")
        return f"Replacement confirmed: {result.plan.vehicle.agent_id} → {result.plan.hospital.agent_id}."

    def _transfer_options(self, plan, a, p):
        """Check reachable replacement trips and finite support capacity before transfer."""
        network = self.member3.road.network
        location = a.location
        supports = []
        for team in self.teams.values():
            if team.available:
                route = network.shortest_route(self.team_locations[team.agent_id], location)
                if route.feasible:
                    supports.append((route.eta, team.agent_id, tuple(route.nodes)))
        # One team supervises custody, another must be available for the new bundle.
        if len(supports) < 2:
            return None
        choices = []
        for vehicle in self.member3.fleet:
            if vehicle.phase == TransportPhase.OUT_OF_SERVICE:
                continue
            if vehicle is not a and not vehicle.is_available_for_assignment:
                continue
            for hospital in self.member4.hospitals:
                # A held bed belonging to this plan is reusable after acknowledged release.
                own_hold = sum(r.plan_id == str(plan.plan_id) and r.state.value == "held"
                               for r in hospital.reservations.values())
                beds = hospital.available_beds + own_hold
                if beds <= 0 or not hospital.is_suitable(p.priority, beds):
                    continue
                trip = network.plan_trip(vehicle.location, location, hospital.location)
                if trip.feasible:
                    choices.append((trip.total_eta, vehicle.agent_id, hospital.agent_id))
        if not choices:
            return None
        return min(supports), min(choices)

    async def _recover_transport(self):
        """Model a supervised transfer to a reachable support team before replanning.

        The holding team remains BUSY until an actual ambulance loads the patient.
        This is an explicit simulation of the support handoff, not a real EMS protocol.
        """
        c, p, plan = self.commander, self.patient(), self.plan()
        a = self.ambulance(plan)
        if not a or not a.mission or not a.mission.patient_on_board:
            return self._blocked("No active custody record for transport recovery")
        options = self._transfer_options(plan, a, p)
        if not options:
            return self._blocked("No reachable alternative ambulance, suitable hospital, or support team; patient remains in current ambulance")
        (eta, tid, route), (_, vehicle_id, hospital_id) = options
        location = a.location
        mitigation = self.member2.agent
        if not c.is_safe_access(CASE_ID, location):
            mitigation.clear_zone(CASE_ID, location)
            await self.flush()
        if not c.is_safe_access(CASE_ID, location):
            return self._blocked("No safe transfer location; patient remains on board")
        team = self.teams[tid]
        async with c.decision._lock:
            if not team.available or self.member3.road.network.blocked_segments(route):
                return self._blocked("Support route or team unavailable")
            # No await between establishing support custody and releasing ambulance custody.
            record = {"patient_id": p.patient_id, "team_id": tid, "location": location,
                      "source_vehicle": a.agent_id, "support_route": list(route), "support_eta": eta,
                      "candidate_vehicle": vehicle_id, "candidate_hospital": hospital_id}
            c.update_agent_status(tid, AgentStatus.BUSY)
            self.custody[p.patient_id] = record
            try:
                a.transfer_to_support(p.patient_id, location, tid)
            except Exception:
                self.custody.pop(p.patient_id, None)
                c.update_agent_status(tid, AgentStatus.AVAILABLE)
                raise
            self.team_locations[tid] = location
            self._record(EventType.VEHICLE_PROGRESS, f"{tid} accepted temporary custody from {a.agent_id} at {location}", p, **{k:v for k,v in record.items() if k != "patient_id"})
            # Invalidate old plan before relocating the extracted patient.
            c.state.relocate_extracted_patient(CASE_ID, p.patient_id, location)
            self._record(EventType.PATIENT_UPDATED, "Extracted patient moved into supervised holding custody", p, location=location)
            outcome = await c.decision.bundle.rollback(plan.plan_id, "Supervised transfer to support custody")
            if outcome.unresolved_commitments:
                return self._blocked("Support team holds patient; previous resource release not acknowledged")
        await self.flush()
        return f"{tid} is caring for {p.patient_id} at {location}; arranging replacement transport."

    async def perform(self, action, *, patients=2):
        # Validate against the same action list exposed by the API.
        if action != self.next_action() and action not in self.disruptions():
            raise ValueError("Action is not available in the current simulation state")
        self._select_team()
        self._blocked_signature = None
        self.blocked_reason = None
        p, plan = self.patient(), self.plan()
        c = self.commander
        a = self.ambulance(plan)
        message = None
        if action in {"ambulance_failure", "hospital_full", "gas_leak"}:
            # When an extraction is active, perform a safe withdrawal before
            # the initial-plan rollback attempts to release that rescue team.
            if self._executing_team():
                if action == "ambulance_failure":
                    a.mark_out_of_service("Simulated mechanical fault", case_id=CASE_ID)
                elif action == "hospital_full":
                    self.member4.hospital(plan.hospital.agent_id).mark_full()
                await self._withdraw("Planned withdrawal while response resources are replaced")
                if action == "gas_leak":
                    from agents.incident_mitigation.scenario import secondary_gas_leak
                    await secondary_gas_leak(self.member2)
                message = "Disruption reported; Commander is evaluating replacement resources."
            # Other cases use the original agent's operation, then schedule recovery.
        if action == "withdraw_for_safety":
            await self._withdraw("Safety withdrawal due to renewed hazard")
            message = "Rescue team withdrawn safely; mitigation team dispatched."
        elif action in {"mitigate_hazards", "finish_mitigation", "clear_scene"}:
            agent = self.member2.agent
            scene = agent.scene(CASE_ID)
            if action == "mitigate_hazards":
                for h in list(scene.hazards.values()):
                    if h.state == MitigationState.ACTIVE:
                        agent.start_mitigation(CASE_ID, h.hazard_id)
                message = "Mitigation team is neutralizing the active hazards."
            elif action == "finish_mitigation":
                for h in list(scene.hazards.values()):
                    if h.state == MitigationState.MITIGATING:
                        agent.complete_mitigation(CASE_ID, h.hazard_id)
                message = "Mitigation team reports hazards neutralized."
            else:
                agent.clear_zone(CASE_ID, INCIDENT_ZONE)
                if p.location != INCIDENT_ZONE:
                    agent.clear_zone(CASE_ID, p.location)
                message = "Mitigation team checked access and reported clearance."
        elif action in {"recover_plan", "retry"}:
            message = await self._recover_plan()
        elif action == "recover_transport":
            message = await self._recover_transport()
        elif action == "restore_team":
            team = next(t for t in self.teams.values() if t.status == AgentStatus.FAILED and not t.ledger.active())
            team.restore_service()
            message = f"Operator restored {team.agent_id} to service."
        elif action == "restore_ambulance":
            if a is None or a.phase != TransportPhase.OUT_OF_SERVICE:
                a = next(v for v in self.member3.fleet if v.phase == TransportPhase.OUT_OF_SERVICE and v.mission is None)
            a.restore_service(case_id=CASE_ID)
            message = f"Operator restored {a.agent_id} to service."
        if message is None:
            # Parent revalidates and executes actual normal operations.
            result = await super().perform(action, patients=patients)
            if action == "load_patient" and p and p.patient_id in self.custody:
                # Actual vehicle now holds the patient; only now release support.
                if not a.mission or not a.mission.patient_on_board:
                    raise RuntimeError("Replacement vehicle did not confirm custody")
                record = self.custody.pop(p.patient_id)
                c.update_agent_status(record["team_id"], AgentStatus.AVAILABLE)
                self._record(EventType.VEHICLE_PROGRESS, f"{a.agent_id} accepted custody from {record['team_id']}", p, agent_id=a.agent_id)
                await self.flush()
            if action == "coordinate" and self.plan() is None:
                self._blocked(self.last_message)
            if action == "cleanup" and self.pending_cleanup():
                self._blocked(self.last_message)
            if action in {"start_extraction", "complete_extraction", "fail_extraction"} and plan:
                self.team_locations[plan.rescue.agent_id] = p.location
            return self.snapshot()
        await self.flush()
        if self.safe() and self._withdrawn:
            await self._restore_withdrawn()
            await self.flush()
        if action == "clear_scene" and not self.safe():
            message = self._blocked("Hazards neutralized, but no verified safe access route exists")
        self.step_count += 1
        self.last_message = message
        return self.snapshot()

    def snapshot(self):
        out = super().snapshot()
        out.update(recovery_policy="adaptive_v1", recovery_custody=list(self.custody.values()),
                   recovery_events=list(self.recovery_events), blocked_reason=self.blocked_reason,
                   rescue_teams=[{**t.snapshot(), "location": self.team_locations[t.agent_id]}
                                 for t in self.teams.values()])
        return out
