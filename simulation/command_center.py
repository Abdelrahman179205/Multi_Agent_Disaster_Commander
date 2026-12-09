"""Presentation runtime: real submitted agents, explicit discrete simulation steps."""
from agents.emergency_vehicle import TransportPhase
from agents.locations import DEFAULT_LOCATIONS
from agents.hospital.integration import Member4Integration
from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.models import MitigationState
from agents.incident_mitigation.scenario import (
    CASE_ID, GAS_LEAK_ID, COLLAPSE_ID, INCIDENT_ZONE,
    run_initial_mitigation, secondary_gas_leak,
)
from agents.member3_integration import Member3Integration
from agents.rescue import RescueAgent
from commander.core import Commander
from common.enums import AgentType, AgentStatus, TaskStatus
from simulation.execution import ExecutionCoordinator
from simulation.route_sync import sync_transport_route
from simulation.approach_sync import sync_approach


class CommandCenter:
    """Sequential patients; decisions are made by Commander, not the UI."""

    def __init__(self, *, locations=DEFAULT_LOCATIONS, network=None, hospital_profiles=None):
        self.commander = c = Commander()
        self.member3 = Member3Integration.create(c, locations=locations, network=network)
        self.member2 = Member2Integration.create(c, guard=self.member3.guard)
        self.member4 = Member4Integration.create(c, locations=locations, profiles=hospital_profiles)
        self.rescue = RescueAgent("RES-01", update_sink=c.process_update)
        self.rescue.flush_guard = self.member3.guard
        c.register_agent(self.rescue)
        self.execution = ExecutionCoordinator(c)
        self.attempted = set()
        self.patient_count = 2
        self.step_count = 0
        self.last_message = "Ready to start the scenario."

    def patients(self):
        return [p for i in self.commander.state.list_incidents() for p in i.patients]

    def patient(self):
        return next((p for p in self.patients() if not p.delivered), None)

    def plan(self):
        p = self.patient()
        return next((x for x in self.commander.state.list_plans(CASE_ID, p.patient_id)
                     if x.status == TaskStatus.CONFIRMED), None) if p else None

    def ambulance(self, plan):
        return self.member3.fleet.get(plan.vehicle.agent_id) if plan else None

    def rescue_id(self, plan):
        return next((str(c.commitment_id) for c in self.commander.state.list_commitments(plan.plan_id)
                     if c.agent == AgentType.RESCUE and c.status == "accepted"), None)

    def safe(self):
        p = self.patient()
        return bool(p and self.commander.is_safe_access(CASE_ID, p.location))

    def pending_cleanup(self):
        c = self.commander
        return next((plan for plan in c.state.list_plans()
                     if plan.status == TaskStatus.COMPLETED
                     and any(x.status not in {"released", "refused"}
                             for x in c.state.list_commitments(plan.plan_id))), None)

    def next_action(self):
        if self.pending_cleanup():
            return None
        patients = self.patients()
        if not patients:
            return "report_incident"
        p = self.patient()
        if not p:
            return None
        plan = self.plan()
        if not plan:
            if (self.rescue.snapshot()["executing_commitment"] or p.extracted
                    or not self.safe() or p.patient_id in self.attempted):
                return None
            return "coordinate"
        ambulance = self.ambulance(plan)
        mission = ambulance.mission
        if not mission or mission.route_blocked or ambulance.phase == TransportPhase.OUT_OF_SERVICE:
            return None
        health = self.commander.replanning.monitor.assess(plan.plan_id)
        # Do not continue a mission with a revoked bed or other unresolved constraints.
        if not health.is_valid:
            return None
        if not p.extracted:
            if not self.safe():
                return None
            cid = self.rescue_id(plan)
            if not cid:
                return None
            if not self.rescue.snapshot()["executing_commitment"]:
                return "start_extraction" if self.rescue.ledger.is_active(cid) else None
            if self.rescue.progress[cid].progress < 50:
                return "rescue_progress"
            return "complete_extraction"
        if not p.ready_for_transport:
            return None
        phase = ambulance.phase
        if phase in {TransportPhase.ASSIGNED, TransportPhase.EN_ROUTE_TO_PICKUP,
                     TransportPhase.AT_PICKUP} and not self.safe():
            return None
        return {TransportPhase.ASSIGNED: "depart", TransportPhase.EN_ROUTE_TO_PICKUP: "arrive_at_pickup",
                TransportPhase.AT_PICKUP: "load_patient", TransportPhase.TRANSPORTING: "arrive_at_hospital",
                TransportPhase.AT_HOSPITAL: "handover"}.get(phase)

    def disruptions(self):
        p, plan = self.patient(), self.plan()
        if self.pending_cleanup():
            return ["cleanup"]
        if not p:
            return []
        actions = []
        executing = self.rescue.snapshot()["executing_commitment"]
        if executing:
            actions.append("fail_extraction")
        if not self.safe():
            actions.append("make_safe")
        elif not p.extracted:
            actions.append("gas_leak")
        if self.rescue.status == AgentStatus.FAILED and not self.rescue.ledger.active():
            actions.append("restore_team")
        if not plan and not p.extracted and not executing and self.safe() and p.patient_id in self.attempted:
            actions.append("retry")
        if plan:
            ambulance = self.ambulance(plan)
            mission = ambulance.mission
            if mission:
                if ambulance.phase != TransportPhase.OUT_OF_SERVICE:
                    actions.append("ambulance_failure")
                else:
                    actions.append("restore_ambulance")
                nodes = ambulance.remaining_nodes()
                if any(self.member3.road.network.is_usable(a,b) for a,b in zip(nodes,nodes[1:])):
                    actions.append("close_road")
                hospital = self.member4.hospital(plan.hospital.agent_id)
                if hospital.held_beds and not p.delivered:
                    actions.append("hospital_full")
        if self.member3.road.network.closed_segments:
            actions.append("reopen_roads")
        return actions

    async def flush(self):
        # Never hold the Commander decision lock while delivering updates.
        for _ in range(8):
            await self.member2.flush()
            await self.member4.flush()
            await self.member3.flush()
            await self.rescue.flush_updates()
            if not (self.member3.queued_updates() or self.rescue.outbox
                    or any(h.outbox for h in self.member4.hospitals)):
                break
        else:
            raise RuntimeError("Agent queues did not settle; pause and inspect the trace")
        for plan in self.commander.state.list_plans():
            if plan.status != TaskStatus.CONFIRMED:
                continue
            a = self.ambulance(plan)
            if (a.mission and a.mission.patient_on_board and not a.mission.route_blocked
                    and a.phase in {TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL}):
                await sync_transport_route(self.commander, plan.plan_id)
            elif (a.mission and not a.mission.patient_on_board and not a.mission.route_blocked
                    and a.phase in {TransportPhase.ASSIGNED, TransportPhase.EN_ROUTE_TO_PICKUP,
                                    TransportPhase.AT_PICKUP}):
                await sync_approach(self.commander, plan.plan_id)

    async def perform(self, action, *, patients=2):
        if action != self.next_action() and action not in self.disruptions():
            raise ValueError("Action is not available in the current simulation state")
        c = self.commander
        p, plan = self.patient(), self.plan()
        a = self.ambulance(plan)
        message = action.replace("_", " ").capitalize()
        if action == "report_incident":
            if type(patients) is not int or not 1 <= patients <= 3:
                raise ValueError("Select one to three patients")
            self.patient_count = patients
            await run_initial_mitigation(self.member2, patients=patients)
            message = "Incident reported; hazards mitigated and scene cleared."
        elif action in {"coordinate", "retry"}:
            self.attempted.add(p.patient_id)
            if action == "retry" and c.state.list_plans(CASE_ID, p.patient_id):
                result = await c.replan_patient(CASE_ID, p.patient_id)
                message = f"Replanning: {result.status}. {result.reason or ''}"
            else:
                result = await c.coordinate_patient(CASE_ID, p.patient_id)
                message = f"Coordination: {result.status}. {result.reason or ''}"
        elif action == "start_extraction":
            self.rescue.begin_extraction(self.rescue_id(plan), scene_is_safe=self.safe(), execution_authorized=True)
        elif action == "rescue_progress":
            self.rescue.report_progress(self.rescue_id(plan), 50)
            message = "Rescue agent reported 50% extraction progress."
        elif action == "complete_extraction":
            self.rescue.complete_extraction(self.rescue_id(plan))
        elif action in {"depart", "arrive_at_pickup", "load_patient", "arrive_at_hospital"}:
            await self.execution.advance_vehicle(plan.plan_id, action)
            message = f"{a.agent_id}: {a.phase.value.replace('_',' ')}"
        elif action == "handover":
            result = await self.execution.complete_handover(plan.plan_id)
            message = f"{p.patient_id} delivered to {plan.hospital.agent_id}. {result.status}."
        elif action == "cleanup":
            pending = self.pending_cleanup()
            result = await self.execution.complete_handover(pending.plan_id)
            message = f"Commitment cleanup: {result.status}."
        elif action == "fail_extraction":
            cid = self.rescue.snapshot()["executing_commitment"]
            self.rescue.fail_extraction(cid, "Simulated rescue withdrawal")
        elif action == "restore_team":
            self.rescue.restore_service()
        elif action == "gas_leak":
            await secondary_gas_leak(self.member2)
        elif action == "make_safe":
            agent = self.member2.agent
            for hazard in (GAS_LEAK_ID, COLLAPSE_ID):
                if agent.scene(CASE_ID).hazards[hazard].state != MitigationState.NEUTRALISED:
                    agent.start_mitigation(CASE_ID, hazard)
                    agent.complete_mitigation(CASE_ID, hazard)
            agent.clear_zone(CASE_ID, INCIDENT_ZONE)
        elif action == "hospital_full":
            self.member4.hospital(plan.hospital.agent_id).mark_full()
            message = f"{plan.hospital.agent_id} capacity withdrawn."
        elif action == "ambulance_failure":
            a.mark_out_of_service("Simulated mechanical fault", case_id=CASE_ID)
        elif action == "restore_ambulance":
            a.restore_service(case_id=CASE_ID)
        elif action == "close_road":
            nodes = a.remaining_nodes()
            edge = next((e for e in zip(nodes, nodes[1:]) if self.member3.road.network.is_usable(*e)), None)
            if edge is None:
                raise ValueError("No usable segment on the remaining route")
            # Compute and verify a local detour before the road update reaches
            # Commander during an active extraction or after extraction. Otherwise
            # its initial-plan rollback may invalidate a still-executing rescue.
            _, reviews = self.member3.supervisor.close_road(*edge, case_id=CASE_ID)
            message = f"Directed road closed: {edge[0]} → {edge[1]}"
            protected = p.extracted or bool(self.rescue.snapshot()["executing_commitment"])
            if protected and a.mission and not a.mission.route_blocked:
                if a.mission.patient_on_board:
                    await sync_transport_route(c, plan.plan_id)
                else:
                    await sync_approach(c, plan.plan_id)
                if any(review.agent_id == a.agent_id and review.outcome == "rerouted" for review in reviews):
                    message += ". Alternative route verified; rescue and transport commitments preserved."
        elif action == "reopen_roads":
            for edge in sorted(self.member3.road.network.closed_segments):
                self.member3.road.open_road(*edge, case_id=CASE_ID)
        await self.flush()
        self.step_count += 1
        self.last_message = message
        return self.snapshot()

    def snapshot(self):
        c = self.commander
        p = self.patient()
        return {**c.snapshot(), "environment": c.decision.updates.snapshot(),
                "network": self.member3.road.network.snapshot(),
                "ambulances": self.member3.fleet.snapshot(),
                "hospitals": [h.snapshot() for h in self.member4.hospitals],
                "rescue": self.rescue.snapshot(),
                "active_patient": p.patient_id if p else None,
                "next_action": self.next_action(), "disruptions": self.disruptions(),
                "step_count": self.step_count, "last_message": self.last_message,
                "health": [{"plan_id": str(plan.plan_id), "reasons": list(c.replanning.monitor.assess(plan.plan_id).reasons)}
                           for plan in c.state.list_plans() if plan.status == TaskStatus.CONFIRMED],
                "consistency_problems": self.member3.consistency_problems(),
                "cleanup_required": self.pending_cleanup() is not None,
                "mode": "academic_simulation", "rescue_execution": "actual_agent"}

    async def close(self):
        await self.member3.close()
