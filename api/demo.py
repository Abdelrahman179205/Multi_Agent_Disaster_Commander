"""Interactive demonstration server using the real operational agents.

Starts empty; the dashboard drives the proposal scenario one step at a time
through the /demo endpoints. These endpoints exist only on this demo app,
never on api.main. Academic simulation only.
"""
import asyncio

from fastapi import FastAPI, HTTPException

from agents.hospital.integration import Member4Integration
from agents.incident_mitigation.integration import Member2Integration
from agents.incident_mitigation.scenario import (
    CASE_ID, COLLAPSE_ID, GAS_LEAK_ID, INCIDENT_ZONE, run_initial_mitigation,
    secondary_gas_leak,
)
from agents.incident_mitigation.models import MitigationState
from agents.member3_integration import Member3Integration
from agents.rescue import RescueAgent
from api.main import create_app
from commander.core import Commander
from simulation.execution import ExecutionCoordinator
from simulation.route_sync import sync_transport_route
from common.enums import AgentStatus, AgentType, TaskStatus

PATIENT_ID = "PAT-001"


class DemoScenario:
    """One incident, one priority patient, and the disruptions around it."""

    def __init__(self, commander: Commander) -> None:
        self.commander = commander
        self.lock = asyncio.Lock()
        self.patient_id = PATIENT_ID
        self._build()

    def _build(self) -> None:
        c = self.commander
        self.member3 = Member3Integration.create(c)
        self.member4 = Member4Integration.create(c)
        self.member2 = Member2Integration.create(c, guard=self.member3.guard)
        self.rescue = RescueAgent("RES-01", update_sink=c.process_update)
        c.register_agent(self.rescue)
        self.execution = ExecutionCoordinator(c)

    def reset(self) -> None:
        # Re-initialise in place: the API routes hold this Commander instance.
        self.commander.__init__(self.commander.agent_id)
        self.patient_id = PATIENT_ID
        self._build()

    # Read-only helpers

    def _patient(self):
        try:
            return self.commander.state.get_patient(CASE_ID, self.patient_id)
        except KeyError:
            return None

    def _plan(self):
        """The patient's current confirmed plan, if any."""
        return next((p for p in self.commander.state.list_plans(CASE_ID, self.patient_id)
                     if p.status == TaskStatus.CONFIRMED), None)

    def _commitment(self):
        """The rescue assignment the team currently holds."""
        active = self.rescue.ledger.active()
        return active[0].commitment_id if active else None

    def _assigned_plan(self):
        """The plan being executed, even if a later disruption invalidated it."""
        plan = self._plan()
        if plan is not None:
            return plan
        plans = self.commander.state.list_plans(CASE_ID, self.patient_id)
        patient = self._patient()
        return plans[-1] if plans and patient and patient.extracted else None

    def _ambulance(self):
        plan = self._assigned_plan()
        return self.member3.fleet.get(plan.vehicle.agent_id) if plan else None

    def _safe(self) -> bool:
        return self._patient() is not None and self.commander.state.is_safe_access(
            CASE_ID, INCIDENT_ZONE)

    def available_actions(self) -> list[str]:
        patient, plan, rescue = self._patient(), self._plan(), self.rescue
        if patient is None:
            return ["report_incident"]
        actions = []
        has_plans = bool(self.commander.state.list_plans(CASE_ID, self.patient_id))
        executing = rescue.snapshot()["executing_commitment"]
        failed = rescue.status == AgentStatus.FAILED
        safe = self._safe()
        if not safe:
            actions.append("make_safe")
        if not patient.extracted:
            if not has_plans:
                actions.append("request_plan")
            elif plan is None and not executing:
                actions.append("replan")
            if plan and self._commitment() and not executing and not failed and safe:
                actions.append("start_extraction")
            if executing:
                if safe:
                    if rescue.progress[executing].progress < 50:
                        actions.append("report_progress")
                    actions.append("complete_extraction")
                actions.append("fail_extraction")
            if failed and not rescue.ledger.active():
                actions.append("restore_team")
        ambulance = self._ambulance()
        if (patient.ready_for_transport and not patient.delivered
                and plan and ambulance and ambulance.mission):
            if ambulance.mission.patient_on_board:
                actions.append("hand_over")
            elif safe and self.commander.replanning.monitor.assess(plan.plan_id).is_valid:
                actions.append("transport")
        if safe and not patient.delivered:
            actions.append("gas_leak")
        if plan and not patient.extracted:
            actions += ["hospital_full", "close_road"]
        return actions

    def state(self) -> dict:
        incident = self.commander.state.get_incident(CASE_ID) if self._patient() else None
        return {"case_id": CASE_ID, "patient_id": self.patient_id,
                "patient_ids": [p.patient_id for p in incident.patients] if incident else [],
                "available_actions": self.available_actions(),
                "rescue": self.rescue.snapshot(),
                "ambulances": self.member3.fleet.snapshot(),
                "hospitals": [h.snapshot() for h in self.member4.hospitals]}

    # Actions

    async def run(self, action: str) -> str:
        async with self.lock:
            if action not in self.available_actions():
                raise ValueError(f"'{action}' is not possible at this stage")
            message = await getattr(self, f"_do_{action}")()
            # Releases during replanning can queue road and ambulance updates.
            await self.member3.flush()
            return message

    async def _do_report_incident(self):
        await run_initial_mitigation(self.member2, patients=2)
        return "Incident reported. Hazards were mitigated and ZONE-A is safe to enter."

    async def _do_make_safe(self):
        agent = self.member2.agent
        for hazard in (GAS_LEAK_ID, COLLAPSE_ID):
            if agent.scene(CASE_ID).hazards[hazard].state != MitigationState.NEUTRALISED:
                agent.start_mitigation(CASE_ID, hazard)
                agent.complete_mitigation(CASE_ID, hazard)
        agent.clear_zone(CASE_ID, INCIDENT_ZONE)
        await self.member2.flush()
        return "Hazard mitigated. ZONE-A is safe again."

    async def _do_request_plan(self):
        result = await self.commander.coordinate_patient(CASE_ID, self.patient_id)
        await self.rescue.flush_updates()
        return ("Plan confirmed by all four agents." if result.confirmed
                else f"No plan: {result.reason}")

    async def _do_replan(self):
        result = await self.commander.replan_patient(CASE_ID, self.patient_id)
        await self.rescue.flush_updates()
        return ("A new plan was confirmed." if result.status == "replanned"
                else f"Replanning {result.status}: {result.reason}")

    async def _do_start_extraction(self):
        self.rescue.begin_extraction(self._commitment(), scene_is_safe=self._safe(),
                                     execution_authorized=True)
        await self.rescue.flush_updates()
        return "Rescue team entered the building and started extraction."

    async def _do_report_progress(self):
        self.rescue.report_progress(self._commitment(), 50)
        await self.rescue.flush_updates()
        return "Extraction is 50% complete."

    async def _do_complete_extraction(self):
        self.rescue.complete_extraction(self._commitment())
        await self.rescue.flush_updates()
        return "Patient extracted and ready for transport."

    async def _do_fail_extraction(self):
        reason = "Withdrawn: scene unsafe" if not self._safe() else "Access blocked by debris"
        self.rescue.fail_extraction(self._commitment(), reason)
        await self.rescue.flush_updates()
        return f"Rescue team reported failure: {reason}."

    async def _do_restore_team(self):
        self.rescue.restore_service()
        await self.rescue.flush_updates()
        return "Rescue team is back in service."

    async def _do_transport(self):
        # Member 1's execution adapter checks the plan before every ambulance step.
        ambulance, plan = self._ambulance(), self._assigned_plan()
        steps = {"assigned": ("depart", "arrive_at_pickup", "load_patient"),
                 "en_route_to_pickup": ("arrive_at_pickup", "load_patient"),
                 "at_pickup": ("load_patient",)}.get(ambulance.phase.value, ())
        try:
            for step in steps:
                await self.execution.advance_vehicle(plan.plan_id, step)
        except ValueError as exc:
            await self.member3.flush()
            return f"{ambulance.agent_id} cannot continue yet: {exc}"
        await self.member3.flush()
        await sync_transport_route(self.commander, plan.plan_id)
        return (
            f"{ambulance.agent_id} picked up the patient "
            "and is driving to hospital."
        )

    async def _do_hand_over(self):
        # complete_handover admits the patient, closes the ambulance mission,
        # marks the plan completed (so it is never replanned) and releases
        # every commitment, so the agents can serve the next patient.
        ambulance, plan = self._ambulance(), self._assigned_plan()
        hospital_id = plan.hospital.agent_id
        try:
            if ambulance.phase.value != "at_hospital":
                await self.execution.advance_vehicle(plan.plan_id, "arrive_at_hospital")
            await self.member3.flush()
            await sync_transport_route(self.commander, plan.plan_id)
            result = await self.execution.complete_handover(plan.plan_id)
        except ValueError as exc:
            return f"{hospital_id} cannot complete the handover: {exc}"
        await self.member3.flush()
        await self.rescue.flush_updates()
        if result.status != "completed":
            return (f"Patient handed over to {hospital_id}, but "
                    f"{len(result.unresolved_commitments)} release(s) still need a retry.")
        return f"Patient handed over to {hospital_id}."

    async def _do_gas_leak(self):
        await secondary_gas_leak(self.member2)
        await self.rescue.flush_updates()
        return "Gas leak returned. The area is unsafe and the plan was re-checked."

    async def _do_hospital_full(self):
        hospital = self.member4.hospital(self._plan().hospital.agent_id)
        hospital.mark_full()
        await self.member4.flush()
        await self.rescue.flush_updates()
        return f"{hospital.agent_id} is now full. The Commander looked for another plan."

    async def _do_close_road(self):
        origin, destination = self._plan().route.transport_route[-2:]
        self.member3.supervisor.close_road(origin, destination, case_id=CASE_ID)
        await self.member3.flush()
        await self.rescue.flush_updates()
        return f"Road {origin} to {destination} closed. The Commander looked for another plan."


def create_demo_app() -> FastAPI:
    commander = Commander()
    scenario = DemoScenario(commander)
    app = create_app(commander)
    app.state.scenario = scenario

    @app.get("/demo/state", tags=["Demo"])
    async def demo_state():
        return scenario.state()

    @app.post("/demo/patients/{patient_id}/select", tags=["Demo"])
    async def select_demo_patient(patient_id: str):
        async with scenario.lock:
            patient_ids = scenario.state()["patient_ids"]
            if patient_id not in patient_ids:
                raise HTTPException(404, "Patient not found")
            scenario.patient_id = patient_id
        return {"patient_id": patient_id}

    @app.post("/demo/actions/{action}", tags=["Demo"])
    async def demo_action(action: str):
        try:
            return {"message": await scenario.run(action)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/demo/reset", tags=["Demo"])
    async def demo_reset():
        async with scenario.lock:
            scenario.reset()
        return {"message": "Simulation reset."}

    return app
