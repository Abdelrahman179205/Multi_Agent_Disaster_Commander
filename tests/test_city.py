"""Check that the browser presentation is served beside the real-agent API."""
import httpx
import pytest
from api.city import create_city_app


@pytest.mark.asyncio
async def test_city_assets_and_api_share_one_origin():
    app = create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as c:
            page = await c.get('/')
            assert page.status_code == 200 and 'Disaster Response Simulator' in page.text
            assert (await c.get('/city-assets/city.js')).status_code == 200
            assert (await c.get('/city-assets/style.css')).status_code == 200
            assert (await c.get('/city/ready')).json()['service'] == 'city_simulator'
            initial = (await c.get('/command-center/snapshot')).json()
            assert initial['next_action'] == 'report_incident'
            assert initial['rescue_execution'] == 'actual_agent'
            assert initial['network']['roads']
            assert (await c.post('/command-center/action', json={'action':'handover'})).status_code == 409


@pytest.mark.asyncio
async def test_city_uses_real_rescue_and_completes_delivery():
    app = create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as c:
            snap = (await c.get('/command-center/snapshot')).json()
            for _ in range(30):
                if snap['next_action'] is None:
                    break
                result = await c.post('/command-center/action', json={'action':snap['next_action'], 'patients':1})
                assert result.status_code == 200, result.text
                snap = result.json()
            assert snap['incidents'][0]['patients'][0]['delivered']
            assert any(p['status'] == 'completed' for p in snap['plans'])
            assert all(x['status'] == 'released' for x in snap['commitments'])
            assert any(e['event_type'] == 'rescue_status_updated' for e in snap['events'])
            assert not any(e['event_type'] == 'rescue_ready' for e in snap['events'])
            assert not snap['consistency_problems']
            assert not snap['cleanup_required']
            reset = await c.post('/command-center/reset')
            assert reset.status_code == 200 and reset.json()['next_action'] == 'report_incident'
