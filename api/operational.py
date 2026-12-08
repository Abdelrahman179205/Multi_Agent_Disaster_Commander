"""Explicit mock-rescue demo API. Bind to localhost, one worker only."""
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

from common.enums import AgentType
from simulation.operational import OperationalRuntime


class CommandBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class StartBody(CommandBody):
    patients: int = Field(default=1, ge=1, le=3)


class AdvanceBody(CommandBody):
    action: Literal["depart", "arrive_at_pickup", "load_patient", "arrive_at_hospital"]


class RoadBody(CommandBody):
    origin: str = Field(min_length=1)
    destination: str = Field(min_length=1)
    closed: bool


def create_operational_app(runtime: OperationalRuntime) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            async with runtime.lock:
                await runtime.close()

    app = FastAPI(title="Multi-Agent Disaster Commander - Operational Simulation",
                  version="0.6.0", lifespan=lifespan,
                  description="Local academic simulation; rescue readiness is simulated. Not physical dispatch.")
    app.state.runtime = runtime

    async def invoke(method, *args, **kwargs):
        async with runtime.lock:
            try:
                return jsonable_encoder(await method(*args, **kwargs))
            except KeyError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.get("/health")
    async def health():
        async with runtime.lock:
            return {"status": "closed" if runtime.closed else "ok",
                    "scenario_status": runtime.scenario_status,
                    "registered_agents": len(runtime.commander.registry),
                    "rescue_execution": "simulated"}

    @app.get("/snapshot")
    async def snapshot():
        async with runtime.lock:
            return jsonable_encoder(runtime.snapshot())

    @app.post("/simulation/start")
    async def start(body: StartBody):
        return await invoke(runtime.start, body.patients)

    @app.post("/simulation/patients/{patient_id}/coordinate")
    async def coordinate(patient_id: str):
        return await invoke(runtime.coordinate, patient_id)

    @app.post("/simulation/patients/{patient_id}/retry")
    async def retry(patient_id: str):
        return await invoke(runtime.coordinate, patient_id, retry=True)

    @app.post("/simulation/plans/{plan_id}/advance")
    async def advance(plan_id: UUID, body: AdvanceBody):
        return await invoke(runtime.advance, plan_id, body.action)

    @app.post("/simulation/plans/{plan_id}/simulated-rescue-ready")
    async def rescue_ready(plan_id: UUID):
        return await invoke(runtime.rescue_ready, plan_id)

    @app.post("/simulation/plans/{plan_id}/handover")
    async def handover(plan_id: UUID):
        return await invoke(runtime.handover, plan_id)

    @app.post("/simulation/roads")
    async def roads(body: RoadBody):
        return await invoke(runtime.road_change, body.origin, body.destination, body.closed)

    @app.post("/simulation/hospitals/{hospital_id}/full")
    async def hospital_full(hospital_id: str):
        return await invoke(runtime.hospital_full, hospital_id)

    @app.post("/simulation/ambulances/{ambulance_id}/breakdown")
    async def ambulance_failure(ambulance_id: str):
        return await invoke(runtime.ambulance_failure, ambulance_id)

    @app.post("/simulation/flush")
    async def flush():
        return await invoke(runtime.flush)

    return app


def create_operational_demo_app() -> FastAPI:
    # Explicit demonstration factory; the missing rescue implementation is not hidden.
    from tests.test_communication_integration import IntegratedMockAgent
    return create_operational_app(OperationalRuntime(IntegratedMockAgent("RES-01", AgentType.RESCUE)))
