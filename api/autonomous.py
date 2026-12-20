"""One in-memory classroom exercise, shared by local browser tabs."""
import asyncio
import random
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from commander.llm_dispatch import GuardedPlanner, ModelUnavailable
from simulation.autonomous_dispatch import OPERATOR_ACTIONS, AutonomousDispatch
from simulation.generated_district import generate
from simulation.scenario import configured, demo_events, load_config

ASSETS = Path(__file__).resolve().parents[1] / 'city_ui_dispatch'


class ExerciseAPI:
    def __init__(self, app, planner=None, config=None):
        self.runtime = None
        self.planner = planner or GuardedPlanner()
        self.config = config or load_config()
        self.lock = asyncio.Lock()
        router = APIRouter(prefix='/dispatch')

        @router.get('/')
        async def desk():
            return FileResponse(ASSETS/'index.html')

        @router.get('/brain')
        async def brain():
            """Which model decides now. Checks Ollama again."""
            await self.connect()
            status = getattr(self.planner, 'status', None)
            return status() if status else dict(model=self.planner.model, online=True)

        @router.get('/current')
        async def current():
            async with self.lock:
                if self.runtime is None:
                    await self.create()
                return self.runtime.snapshot()

        @router.post('/runs')
        async def start(seed: int | None = Query(None, ge=0, le=2**48 - 1)):
            async with self.lock:
                if self.runtime:
                    await self.runtime.city.close()
                await self.create(seed)
                return self.runtime.snapshot()

        @router.post('/runs/{seed}/steps/{after}')
        async def advance(seed: int, after: int):
            async with self.lock:
                r = self.active(seed)
                if after > r.tick:
                    raise HTTPException(409, 'Invalid exercise position.')
                if after == r.tick and not r.done and (r.requests or not r.waiting_for_operator):
                    try:
                        await r.step()
                    except ModelUnavailable as exc:
                        # A completed earlier assignment in this round remains committed.
                        # Return the current tick so Resume cannot repeat that operation.
                        return {**r.snapshot(), 'model_error': str(exc)}
                return r.snapshot()

        @router.post('/runs/{seed}/events/{kind}')
        async def event(seed: int, kind: str):
            """The operator changes the situation. It takes effect in the next step."""
            async with self.lock:
                r = self.active(seed)
                if kind not in OPERATOR_ACTIONS:
                    raise HTTPException(404, 'Unknown event.')
                if kind not in r.available_actions():
                    raise HTTPException(409, 'This event is not possible right now.')
                r.requests.append(kind)
                return dict(queued=kind)

        @router.get('/runs/{seed}/patients/{patient_id}')
        async def patient(seed: int, patient_id: str):
            async with self.lock:
                return dict(patient=patient_id, messages=self.active(seed).conversation(patient_id))

        @router.get('/runs/{seed}/export')
        async def export(seed: int):
            """Everything needed to check a run by hand."""
            async with self.lock:
                r = self.active(seed)
                return dict(snapshot=r.snapshot(), disruptions=r.disruptions, violations=r.violations,
                            counts=dict(r.counts), state=r.commander.state.snapshot(),
                            hospitals=[h.snapshot() for h in r.city.member4.hospitals],
                            messages={p['id']: r.conversation(p['id']) for p in r.patient_rows()})

        app.include_router(router)
        app.mount('/dispatch-assets', StaticFiles(directory=ASSETS), name='dispatch-assets')

    async def connect(self):
        check = getattr(self.planner, 'connect', None)
        if check:
            await check()

    async def create(self, seed=None):
        await self.connect()
        district = configured(generate(random.getrandbits(48) if seed is None else seed), self.config)
        self.runtime = AutonomousDispatch(
            self.planner, district=district, events=demo_events(district) if self.config['events'] else ())

    def active(self, seed):
        if self.runtime is None or self.runtime.district['seed'] != seed:
            raise HTTPException(409, 'A different exercise is active. Start a new run.')
        return self.runtime

    async def close(self):
        async with self.lock:
            if self.runtime:
                await self.runtime.city.close()
            await self.planner.close()
