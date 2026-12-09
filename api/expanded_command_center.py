"""Single operator presentation API, bound to localhost by launcher."""
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from simulation.expanded_city import ExpandedCity
from simulation.metro_layout import MAX_PATIENTS


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: str
    patients: int = Field(default=2, ge=1, le=MAX_PATIENTS)


def create_expanded_command_center_app():
    runtime = ExpandedCity()
    lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        yield
        async with lock:
            await runtime.close()

    app = FastAPI(title="Disaster Commander | Expanded City", lifespan=lifespan)

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "command_center"}

    @app.get("/command-center/snapshot")
    async def snapshot():
        async with lock:
            return runtime.snapshot()

    @app.post("/command-center/action")
    async def action(body: ActionBody):
        async with lock:
            try:
                return await runtime.perform(body.action, patients=body.patients)
            except (ValueError, KeyError) as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post("/command-center/reset")
    async def reset():
        nonlocal runtime
        async with lock:
            await runtime.close()
            runtime = ExpandedCity()
            return runtime.snapshot()

    return app
