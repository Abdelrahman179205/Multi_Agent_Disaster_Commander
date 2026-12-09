"""Serve the city visualization and existing real-agent API on one origin."""
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from api.expanded_command_center import create_expanded_command_center_app

ASSETS = Path(__file__).resolve().parents[1] / 'city_ui_expanded'


def create_expanded_city_app():
    app = create_expanded_command_center_app()
    app.title = 'Disaster Response Simulator | Expanded City'
    app.mount('/city-assets', StaticFiles(directory=ASSETS), name='city-assets')

    @app.get('/', include_in_schema=False)
    async def city():
        return FileResponse(ASSETS / 'index.html', headers={'Cache-Control': 'no-store'})

    @app.get('/city/ready', include_in_schema=False)
    async def ready():
        return {'service': 'expanded_city_simulator', 'status': 'ok'}

    return app
