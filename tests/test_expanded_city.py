"""Real-agent acceptance tests for the new, isolated presentation profile."""
from contextlib import asynccontextmanager
import httpx
import pytest
from api.expanded_city import create_expanded_city_app
from api.city import create_city_app
from tests.test_logic_audit import act, delivered, reach, nav, confirmed


@asynccontextmanager
async def session():
    app=create_expanded_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
            yield c


async def snapshot(c):
    r=await c.get('/command-center/snapshot');r.raise_for_status();return r.json()


async def finish(c,s,limit=500):
    for _ in range(limit):
        if all(p['delivered'] for i in s['incidents'] for p in i['patients']) and not s['cleanup_required']:
            return s
        s=await act(c,s)
    pytest.fail(f'Mission did not finish: {s["blocked_reason"]}, {s["next_action"]}')


@pytest.mark.asyncio
async def test_expanded_resources_and_frontend_contract():
    async with session() as c:
        s=await snapshot(c)
        assert s['scenario']=='expanded_city'
        assert len(s['hospitals'])==5 and sum(h['total_beds'] for h in s['hospitals'])==24
        assert len(s['ambulances'])==2 and len(s['rescue_teams'])==3
        assert len(s['network']['locations'])==15 and len(s['network']['roads'])==56
        assert set(s['city_layout']['positions'])==set(s['network']['locations'])
        assert all(h['location'] in s['network']['locations'] for h in s['hospitals'])
        assert all(any(a['agent_id']==h['agent_id'] for a in s['agents']) for h in s['hospitals'])
        html=(await c.get('/')).text
        assert 'Metropolitan emergency operations' in html and '<option>12</option>' in html
        assert (await c.get('/city-assets/city.js')).status_code==200


@pytest.mark.asyncio
async def test_maximum_patients_delivered_with_real_bed_capacity():
    async with session() as c:
        s=await act(c,await snapshot(c),patients=12)
        s=await finish(c,s)
        delivered(s,12)
        # Original two hospitals have only five beds, so new agents must
        # actually receive patients, not simply appear on the map.
        assert sum(h['occupied_beds'] for h in s['hospitals'] if h['agent_id'] not in {'HOSP-01','HOSP-02'})>=7


@pytest.mark.asyncio
async def test_hospital_stays_full_while_larger_mission_finishes():
    async with session() as c:
        s=await act(c,await snapshot(c),patients=6)
        s=await reach(c,s,'start_extraction')
        hospital=confirmed(s)['hospital']['agent_id']
        s=await act(c,s,'hospital_full')
        s=await finish(c,s)
        delivered(s,6)
        h=next(h for h in s['hospitals'] if h['agent_id']==hospital)
        assert h['available_beds']==0 and h['occupied_beds']==0


@pytest.mark.asyncio
async def test_road_remains_closed_after_detour():
    async with session() as c:
        s=await act(c,await snapshot(c),patients=1)
        s=await reach(c,s,'drive_transport')
        a,b=nav(s)['transport_remaining'][:2]
        s=await act(c,s,'close_road')
        s=await finish(c,s)
        delivered(s)
        assert any(r['origin']==a and r['destination']==b and r['closed'] for r in s['network']['roads'])
        assert not any(m['origin']==a and m['destination']==b and m['leg']=='transport' for m in s['movement_history'])


@pytest.mark.asyncio
async def test_limits_reset_and_original_mode_unchanged():
    async with session() as c:
        for n in (0,13,True,'12'):
            r=await c.post('/command-center/action',json={'action':'report_incident','patients':n})
            assert r.status_code==422
        s=await act(c,await snapshot(c),patients=12)
        assert len(s['incidents'][0]['patients'])==12
        r=await c.post('/command-center/reset');r.raise_for_status();s=r.json()
        assert not s['incidents'] and len(s['hospitals'])==5 and sum(h['available_beds'] for h in s['hospitals'])==24
    app=create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
            s=await snapshot(c)
            assert len(s['hospitals'])==2
            r=await c.post('/command-center/action',json={'action':'report_incident','patients':4})
            assert r.status_code==422
