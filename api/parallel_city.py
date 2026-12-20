"""Single-process, localhost parallel-city presentation API."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from api.autonomous import ExerciseAPI
from simulation.parallel_city import ParallelCity
from simulation.metro_layout import MAX_PATIENTS

ASSETS = Path(__file__).resolve().parents[1] / 'city_ui_parallel'

class ActionBody(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    action: str
    patients: int = Field(default=6,ge=1,le=MAX_PATIENTS)
    patient_id: str | None = None


def create_parallel_city_app():
    runtime = ParallelCity()
    lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        yield
        await exercise.close()
        async with lock:
            await runtime.close()

    app = FastAPI(title='Disaster Commander | Parallel City',lifespan=lifespan)
    exercise = ExerciseAPI(app)
    app.mount('/city-assets', StaticFiles(directory=ASSETS),name='city-assets')

    @app.get('/')
    async def index():
        return FileResponse(ASSETS/'index.html',headers={'Cache-Control':'no-store'})

    @app.get('/health')
    async def health():
        return {'status':'ok','service':'parallel_city','dispatch_version':'live-hospital-guard-v3'}

    @app.get('/city/ready')
    async def ready():
        return {'status':'ok','service':'parallel_city_simulator'}

    @app.get('/command-center/snapshot')
    async def snapshot():
        async with lock:
            return runtime.snapshot()

    @app.post('/command-center/action')
    async def action(body: ActionBody):
        async with lock:
            try:
                return await runtime.perform(body.action,patients=body.patients,patient_id=body.patient_id)
            except (ValueError, KeyError) as exc:
                raise HTTPException(409,str(exc)) from exc

    @app.post('/command-center/reset')
    async def reset():
        nonlocal runtime
        async with lock:
            await runtime.close()
            runtime = ParallelCity()
            return runtime.snapshot()

    return app
