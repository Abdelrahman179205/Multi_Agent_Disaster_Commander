"""Run against all real submitted agents on the project PC."""
from contextlib import asynccontextmanager
import httpx
import pytest
from api.parallel_city import create_parallel_city_app

@asynccontextmanager
async def session():
    app=create_parallel_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as c:
            yield c

async def snap(c):
    r=await c.get('/command-center/snapshot');r.raise_for_status();return r.json()

async def act(c,s,action=None,patients=6,pid=None):
    action=action or s['next_action']
    assert action, (s['blocked_reason'],s['waiting_patients'],s['health'])
    r=await c.post('/command-center/action',json={'action':action,'patients':patients,'patient_id':pid})
    assert r.status_code==200,r.text
    result=r.json()
    assert not result['audit_errors'],result['audit_errors']
    assert not result['consistency_problems'],result['consistency_problems']
    return result

def active(s):
    return [p for p in s['plans'] if p['status']=='confirmed']

def verify(s):
    assigned=[a for a in s['ambulances'] if a['mission']]
    assert len({a['mission']['patient_id'] for a in assigned})==len(assigned)
    assert len({p['vehicle']['agent_id'] for p in active(s)})==len(active(s))
    for h in s['hospitals']:
        assert h['held_beds']+h['occupied_beds']<=h['total_beds']
    roads={(r['origin'],r['destination']) for r in s['network']['roads'] if not r['closed'] and r['available']}
    moves=s['round_movements']
    assert len({m['actor_id'] for m in moves})==len(moves)
    assert all((m['origin'],m['destination']) in roads for m in moves)

def done(s,n):
    ps=[p for i in s['incidents'] for p in i['patients']]
    return len(ps)==n and all(p['delivered'] for p in ps) and not s['cleanup_required']

async def reach(c,s,predicate,limit=180):
    for _ in range(limit):
        verify(s)
        if predicate(s):return s
        s=await act(c,s)
    pytest.fail(f'Target not reached: {s["last_message"]}')

async def finish(c,s,n):
    s=await reach(c,s,lambda s:done(s,n),limit=400)
    assert sum(h['occupied_beds'] for h in s['hospitals'])==n
    assert not any(a['mission'] for a in s['ambulances'])
    return s

@pytest.mark.asyncio
async def test_new_fleet_and_reset():
    async with session() as c:
        s=await snap(c)
        assert len(s['ambulances'])==4 and len(s['rescue_teams'])==6 and len(s['hospitals'])==5
        assert len(s['network']['roads'])==68 and len(s['network']['locations'])==17
        assert (await c.get('/city-assets/playback.js')).status_code==200
        s=await act(c,s,patients=12)
        assert len(s['incidents'][0]['patients'])==12
        r=await c.post('/command-center/reset');r.raise_for_status()
        assert not r.json()['incidents'] and len(r.json()['ambulances'])==4

@pytest.mark.asyncio
async def test_four_independent_active_missions_and_multiple_movements():
    async with session() as c:
        s=await act(c,await snap(c),patients=4)
        s=await reach(c,s,lambda s:len(active(s))==4)
        assert len({p['rescue']['agent_id'] for p in active(s)})==4
        s=await reach(c,s,lambda s:sum(m['actor_kind']=='ambulance' for m in s['round_movements'])>=2)
        await finish(c,s,4)

@pytest.mark.asyncio
async def test_nearest_eligible_hospital_reservations_and_fallback():
    async with session() as c:
        s=await act(c,await snap(c),patients=4)
        s=await reach(c,s,lambda s:len(active(s))==4)
        plans={p['patient_id']:p for p in active(s)}
        assert plans['PAT-001']['hospital']['agent_id']=='HOSP-02'
        assert plans['PAT-002']['hospital']['agent_id']=='HOSP-02'
        assert all(plans[pid]['hospital']['agent_id']!='HOSP-02' for pid in ['PAT-003','PAT-004'])
        assert next(h for h in s['hospitals'] if h['agent_id']=='HOSP-02')['held_beds']==2
        await finish(c,s,4)

@pytest.mark.asyncio
async def test_twelve_patients_capacity_and_reuse():
    async with session() as c:
        s=await act(c,await snap(c),patients=12)
        await finish(c,s,12)

@pytest.mark.asyncio
async def test_full_hospital_affects_multiple_missions_without_reopening():
    async with session() as c:
        s=await act(c,await snap(c),patients=6)
        s=await reach(c,s,lambda s:len(active(s))==4)
        target=next(p for p in active(s) if p['patient_id']=='PAT-001')
        hid=target['hospital']['agent_id']
        s=await act(c,s,'hospital_full',pid='PAT-001')
        s=await finish(c,s,6)
        assert next(h for h in s['hospitals'] if h['agent_id']==hid)['available_beds']==0
        assert next(h for h in s['hospitals'] if h['agent_id']==hid)['occupied_beds']==0

@pytest.mark.asyncio
async def test_ambulance_failure_while_other_missions_continue():
    async with session() as c:
        s=await act(c,await snap(c),patients=4)
        s=await reach(c,s,lambda s:len(active(s))==4)
        failed=next(p['vehicle']['agent_id'] for p in active(s) if p['patient_id']=='PAT-001')
        s=await act(c,s,'ambulance_failure',pid='PAT-001')
        s=await finish(c,s,4)
        assert next(a for a in s['ambulances'] if a['agent_id']==failed)['phase']=='out_of_service'
        assert any(p['patient_id']=='PAT-001' and p['vehicle']['agent_id']!=failed and p['status']=='completed' for p in s['plans'])

@pytest.mark.asyncio
async def test_gas_leak_while_multiple_missions_active():
    async with session() as c:
        s=await act(c,await snap(c),patients=4)
        s=await reach(c,s,lambda s:sum(bool(t['executing_commitment']) for t in s['rescue_teams'])>=2)
        s=await act(c,s,'gas_leak',pid='PAT-001')
        s=await finish(c,s,4)
        assert s['incidents'][0]['hazard_status']=='safe'

@pytest.mark.asyncio
async def test_directed_closure_during_concurrent_pickup():
    async with session() as c:
        s=await act(c,await snap(c),patients=4)
        s=await reach(c,s,lambda s:len(active(s))==4 and 'close_road' in s['target_actions'].get('PAT-001',[]))
        previous=len(s['movement_history'])
        old={(r['origin'],r['destination']) for r in s['network']['roads'] if r['closed']}
        s=await act(c,s,'close_road',pid='PAT-001')
        closed={(r['origin'],r['destination']) for r in s['network']['roads'] if r['closed']}-old
        assert closed
        s=await finish(c,s,4)
        assert closed <= {(r['origin'],r['destination']) for r in s['network']['roads'] if r['closed']}
        assert not any((m['origin'],m['destination']) in closed for m in s['movement_history'][previous:])

@pytest.mark.asyncio
async def test_onboard_breakdown_uses_support_without_losing_other_patients():
    async with session() as c:
        s=await act(c,await snap(c),patients=3)
        s=await reach(c,s,lambda s:any(a.get('mission') and a['mission']['patient_on_board'] and a['phase']=='transporting' for a in s['ambulances']))
        a=next(a for a in s['ambulances'] if a.get('mission') and a['mission']['patient_on_board'] and a['phase']=='transporting')
        pid=a['mission']['patient_id'];failed=a['agent_id']
        s=await act(c,s,'ambulance_failure',pid=pid)
        s=await finish(c,s,3)
        assert next(a for a in s['ambulances'] if a['agent_id']==failed)['phase']=='out_of_service'
        assert any(p['patient_id']==pid and p['vehicle']['agent_id']!=failed and p['status']=='completed' for p in s['plans'])
