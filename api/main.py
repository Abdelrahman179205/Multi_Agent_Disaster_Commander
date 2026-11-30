"""Local HTTP integration boundary for the academic disaster simulation."""
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from fastapi.encoders import jsonable_encoder

from common.enums import HazardStatus, TaskStatus
from common.messages import AgentMessage
from common.models import Incident, ResponsePlan
from commander.core import Commander
from commander.trace import EventType
from commander.updates import InvalidUpdateError

Timeout = Annotated[float | None, Query(gt=0, le=60, description="Timeout per agent exchange in real seconds")]


def plan_json(plan: ResponsePlan) -> dict:
    return {**plan.model_dump(mode="json"),
            "estimated_total_eta": plan.estimated_total_eta}


def result_json(result) -> dict:
    data = jsonable_encoder(result)
    if result.plan is not None:
        data["plan"] = plan_json(result.plan)
    if hasattr(result, "confirmed"):
        data["confirmed"] = result.confirmed
    return data


def create_app(commander: Commander | None = None) -> FastAPI:
    """Inject one Commander per app; never seed mock agents implicitly."""
    c = commander if commander is not None else Commander()
    app = FastAPI(title="Multi-Agent Disaster Commander", version="0.5.0",
                  description="Trusted local academic simulation API; no physical dispatch.")
    app.state.commander = c

    def incident_or_404(case_id: str):
        try:
            return c.state.get_incident(case_id)
        except KeyError as exc:
            raise HTTPException(404, "Incident not found") from exc

    def patient_or_404(case_id: str, patient_id: str):
        incident_or_404(case_id)
        try:
            return c.state.get_patient(case_id, patient_id)
        except KeyError as exc:
            raise HTTPException(404, "Patient not found") from exc

    def plan_or_404(plan_id: UUID):
        try:
            return c.state.get_plan(plan_id)
        except KeyError as exc:
            raise HTTPException(404, "Plan not found") from exc

    @app.get("/health", tags=["System"])
    async def health():
        return {"status": "ok", "commander_id": c.agent_id,
                "registered_agents": len(c.registry.snapshot())}

    @app.get("/agents", tags=["System"])
    async def agents():
        return {"agents": c.registry.snapshot()}

    @app.get("/snapshot", tags=["System"])
    async def snapshot():
        return {**c.snapshot(), "environment": c.decision.updates.snapshot()}

    @app.get("/environment", tags=["System"])
    async def environment():
        return c.decision.updates.snapshot()

    @app.post("/incidents", status_code=201, tags=["Incidents"])
    async def create_incident(incident: Incident):
        # A new incident cannot bypass the mitigation agent or claim patient progress.
        if incident.hazard_status != HazardStatus.UNSAFE or incident.safe_zones:
            raise HTTPException(422, "New incidents must be unsafe with no cleared zones")
        if any(p.extracted or p.ready_for_transport or p.delivered for p in incident.patients):
            raise HTTPException(422, "New patients must not have execution progress")
        ids = [p.patient_id for p in incident.patients]
        if len(ids) != len(set(ids)):
            raise HTTPException(422, "Duplicate patient IDs")
        async with c.decision._lock:
            try:
                c.state.get_incident(incident.case_id)
            except KeyError:
                c.add_incident(incident)
            else:
                raise HTTPException(409, "Incident already exists")
        return incident.model_dump(mode="json")

    @app.get("/incidents", tags=["Incidents"])
    async def incidents():
        return {"incidents": [i.model_dump(mode="json") for i in c.state.list_incidents()]}

    @app.get("/incidents/{case_id}", tags=["Incidents"])
    async def incident(case_id: str):
        return incident_or_404(case_id).model_dump(mode="json")

    @app.get("/incidents/{case_id}/patients/{patient_id}", tags=["Incidents"])
    async def patient(case_id: str, patient_id: str):
        return patient_or_404(case_id, patient_id).model_dump(mode="json")

    @app.post("/incidents/{case_id}/patients/{patient_id}/coordinate", tags=["Decisions"])
    async def coordinate(case_id: str, patient_id: str, timeout: Timeout = None):
        patient_or_404(case_id, patient_id)
        return result_json(await c.coordinate_patient(case_id, patient_id, timeout=timeout))

    @app.post("/incidents/{case_id}/patients/{patient_id}/replan", tags=["Decisions"])
    async def replan(case_id: str, patient_id: str, timeout: Timeout = None):
        patient_or_404(case_id, patient_id)
        return result_json(await c.replan_patient(case_id, patient_id, timeout=timeout))

    @app.post("/updates", tags=["Decisions"])
    async def update(message: AgentMessage, timeout: Timeout = None):
        try:
            results = await c.process_update(message, timeout=timeout)
        except InvalidUpdateError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"results": [result_json(r) for r in results]}

    @app.get("/plans", tags=["Plans"])
    async def plans(case_id: str | None = None, patient_id: str | None = None):
        return {"plans": [plan_json(p) for p in c.state.list_plans(case_id, patient_id)]}

    @app.get("/plans/{plan_id}", tags=["Plans"])
    async def plan(plan_id: UUID):
        return plan_json(plan_or_404(plan_id))

    @app.get("/plans/{plan_id}/health", tags=["Plans"])
    async def plan_health(plan_id: UUID):
        p = plan_or_404(plan_id)
        if p.status != TaskStatus.CONFIRMED:
            raise HTTPException(409, "Health assessment requires a confirmed plan")
        h = c.replanning.monitor.assess(plan_id)
        return {"plan_id": str(plan_id), "is_valid": h.is_valid,
                "reasons": list(h.reasons)}

    @app.get("/plans/{plan_id}/commitments", tags=["Plans"])
    async def commitments(plan_id: UUID):
        plan_or_404(plan_id)
        return {"commitments": [v.model_dump(mode="json") for v in c.state.list_commitments(plan_id)]}

    @app.get("/tasks", tags=["Plans"])
    async def tasks():
        return {"tasks": c.tasks.snapshot()}

    @app.get("/events", tags=["Trace"])
    async def events(
        after_sequence: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        case_id: str | None = None, patient_id: str | None = None,
        conversation_id: str | None = None, agent_id: str | None = None,
        event_type: EventType | None = None,
    ):
        rows = c.trace.snapshot(case_id=case_id, patient_id=patient_id,
                                conversation_id=conversation_id, agent_id=agent_id,
                                event_type=event_type, after_sequence=after_sequence,
                                limit=limit)
        return {"events": rows, "latest_sequence": c.trace.latest_sequence,
                "next_after_sequence": rows[-1]["sequence"] if rows else after_sequence}

    return app


app = create_app()
