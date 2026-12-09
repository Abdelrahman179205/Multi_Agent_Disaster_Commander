"""Serialized, trusted in-process runtime for the academic demonstration.

Public commands are serialized by the operational API (or a trusted caller
holding ``lock``). Never acquire the Commander decision lock around a flush.
"""
import asyncio

from agents.emergency_vehicle import TransportPhase
from agents.hospital.integration import Member4Integration
from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.scenario import CASE_ID, run_initial_mitigation
from agents.member3_integration import Member3Integration
from commander.core import Commander
from agents.rescue import RescueAgent
from common.enums import TaskStatus
from simulation.execution import ExecutionCoordinator
from simulation.route_sync import sync_transport_route


class OperationalRuntime:
    def __init__(self, rescue_agent: RescueAgent | None = None):
        self.lock = asyncio.Lock()
        self.commander = Commander()
        if rescue_agent is None:
            rescue_agent = RescueAgent("RES-01", commander_id=self.commander.agent_id)
        if not isinstance(rescue_agent, RescueAgent):
            raise ValueError("The actual rescue agent implementation is required")
        self.member3 = Member3Integration.create(self.commander)
        self.member2 = Member2Integration.create(self.commander, guard=self.member3.guard)
        self.member4 = Member4Integration.create(self.commander)
        rescue_agent.update_sink = self.commander.process_update
        rescue_agent.flush_guard = self.member3.guard
        self.rescue = rescue_agent
        self.commander.register_agent(rescue_agent)
        self.execution = ExecutionCoordinator(self.commander)
        self.scenario_status = "not_started"
        self.closed = False

    def _ready(self):
        if self.closed or self.scenario_status != "ready":
            raise ValueError("Start a ready simulation first")

    async def start(self, patients=1):
        if self.closed or self.scenario_status != "not_started":
            raise ValueError("Scenario already started or runtime closed; restart to reset")
        if type(patients) is not int or not 1 <= patients <= 3:
            raise ValueError("Choose one to three patients")
        self.scenario_status = "starting"
        try:
            await run_initial_mitigation(self.member2, patients=patients)
        except BaseException:
            self.scenario_status = "failed"
            raise
        self.scenario_status = "ready"
        return self.snapshot()

    async def flush(self):
        self._ready()
        mitigation = await self.member2.flush()
        rescue = await self.rescue.flush_updates()
        hospital = await self.member4.flush()
        transport = await self.member3.flush()
        outcomes = [r for batch in mitigation + rescue + hospital + transport.road
                    + transport.fleet for r in batch]
        reconciled, skipped = [], []
        for plan in self.commander.state.list_plans():
            if plan.status != TaskStatus.CONFIRMED:
                continue
            ambulance = self.member3.fleet.get(plan.vehicle.agent_id)
            mission = ambulance.mission
            if mission is None or not mission.patient_on_board:
                continue
            if mission.route_blocked or ambulance.phase not in {
                TransportPhase.TRANSPORTING, TransportPhase.AT_HOSPITAL
            }:
                skipped.append({"plan_id": str(plan.plan_id), "reason": "blocked or interrupted transport"})
                continue
            record = await sync_transport_route(self.commander, plan.plan_id)
            reconciled.append(record.snapshot())
        return {"update_results": outcomes, "route_reviews": transport.reviews,
                "reconciled_routes": reconciled, "skipped_routes": skipped,
                "plan_health": self.plan_health()}

    async def coordinate(self, patient_id, *, retry=False):
        self._ready()
        if retry:
            result = await self.commander.replan_patient(CASE_ID, patient_id)
        else:
            result = await self.commander.coordinate_patient(CASE_ID, patient_id)
        return {"decision": result, "updates": await self.flush()}

    async def advance(self, plan_id, action):
        self._ready()
        phase = await self.execution.advance_vehicle(plan_id, action)
        return {"phase": phase, "updates": await self.flush()}

    async def rescue_extraction(self, plan_id):
        """Run the plan's real rescue team: begin, then complete extraction.

        Each step is reported by the rescue agent as a rescue_progress update;
        the Commander, not this runtime, marks the patient extracted.
        """
        self._ready()
        await self.execution.begin_rescue(plan_id)
        await self.rescue.flush_updates()
        await self.execution.complete_rescue(plan_id)
        updates = await self.flush()
        plan = self.commander.state.get_plan(plan_id)
        return {"patient": self.commander.state.get_patient(plan.case_id, plan.patient_id),
                "rescue": self.rescue.snapshot(), "updates": updates}

    async def handover(self, plan_id):
        self._ready()
        result = await self.execution.complete_handover(plan_id)
        return {"handover": result, "updates": await self.flush()}

    async def road_change(self, origin, destination, closed):
        self._ready()
        method = self.member3.road.close_road if closed else self.member3.road.open_road
        method(origin, destination, case_id=CASE_ID)
        return await self.flush()

    async def hospital_full(self, hospital_id):
        self._ready()
        self.member4.hospital(hospital_id).mark_full()
        return await self.flush()

    async def ambulance_failure(self, ambulance_id):
        self._ready()
        self.member3.fleet.get(ambulance_id).mark_out_of_service(
            "Simulated breakdown", case_id=CASE_ID)
        return await self.flush()

    def plan_health(self):
        return [{"plan_id": str(plan.plan_id), "is_valid": health.is_valid,
                 "reasons": list(health.reasons)}
                for plan in self.commander.state.list_plans()
                if plan.status == TaskStatus.CONFIRMED
                for health in [self.commander.replanning.monitor.assess(plan.plan_id)]]

    def snapshot(self):
        return {"mode": "academic_simulation", "rescue_execution": "agent",
                "rescue": self.rescue.snapshot(),
                "scenario_status": self.scenario_status, "closed": self.closed,
                **self.commander.snapshot(),
                "environment": self.commander.decision.updates.snapshot(),
                "mitigation": self.member2.snapshot(),
                "transport": self.member3.snapshot(), "hospitals": self.member4.snapshot(),
                "plan_health": self.plan_health()}

    async def close(self):
        if not self.closed:
            self.closed = True
            await self.member3.close()
