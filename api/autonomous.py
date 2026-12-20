"""One in-memory classroom exercise, shared by local browser tabs."""
import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from commander.llm_dispatch import ModelUnavailable, OllamaDispatcher
from simulation.autonomous_dispatch import AutonomousDispatch

ASSETS = Path(__file__).resolve().parents[1] / 'city_ui_dispatch'


class ExerciseAPI:
    def __init__(self, app, planner=None):
        self.runtime = None
        self.planner = planner or OllamaDispatcher()
        self.lock = asyncio.Lock()
        router = APIRouter(prefix='/dispatch')

        @router.get('/')
        async def desk():
            return FileResponse(ASSETS/'index.html')

        @router.get('/current')
        async def current():
            async with self.lock:
                if self.runtime is None:
                    self.runtime = AutonomousDispatch(self.planner)
                return self.runtime.snapshot()

        @router.get('/runs/{seed}/review')
        async def review(seed: int):
            async with self.lock:
                if not self.runtime or self.runtime.district['seed'] != seed:
                    raise HTTPException(409,'This scenario has been replaced.')
                return self.runtime.review_data()

        @router.post('/runs')
        async def start(drill: bool=False, seed: int | None=Query(None,ge=0,le=2**48-1)):
            async with self.lock:
                if self.runtime:
                    await self.runtime.city.close()
                self.runtime = AutonomousDispatch(self.planner,seed=seed,drill='both' if drill else None)
                return self.runtime.snapshot()

        @router.post('/runs/{seed}/steps/{after}')
        async def advance(seed: int, after: int):
            async with self.lock:
                r = self.runtime
                if r is None or r.district['seed'] != seed:
                    raise HTTPException(409, 'A different exercise is active. Start a new run.')
                if after > r.tick:
                    raise HTTPException(409, 'Invalid exercise position.')
                if after == r.tick and not r.done:
                    try:
                        await r.step()
                    except ModelUnavailable as exc:
                        # A completed earlier assignment in this round remains committed.
                        # Return the current tick so Resume cannot repeat that operation.
                        return {**r.snapshot(), 'model_error': str(exc)}
                return r.snapshot()
        app.include_router(router)
        app.mount('/dispatch-assets', StaticFiles(directory=ASSETS), name='dispatch-assets')

    async def close(self):
        async with self.lock:
            if self.runtime:
                await self.runtime.city.close()
            await self.planner.close()
