"""The actual City API must continue after recoverable failures without undoing them."""
import pytest
import httpx
from api.city import create_city_app


async def step(client, snap, action=None):
    action = action or snap['next_action']
    assert action, (snap.get('blocked_reason'), snap.get('health'))
    response = await client.post('/command-center/action', json={'action':action,'patients':1})
    assert response.status_code == 200, (action, response.text)
    return response.json()


async def reach(client, snap, target, limit=65):
    for _ in range(limit):
        if snap['next_action'] == target:
            return snap
        snap = await step(client,snap)
    pytest.fail(f'No progress to {target}: {snap.get("blocked_reason")}')


def plan(s):
    return next(x for x in s['plans'] if x['status']=='confirmed')


def assert_delivered(s):
    assert s['incidents'][0]['patients'][0]['delivered'], s.get('blocked_reason')
    assert sum(h['occupied_beds'] for h in s['hospitals']) == 1
    assert not s['recovery_custody']
    assert not s['consistency_problems']
    assert all(c['status'] in {'released','refused'} for c in s['commitments'])
    assert all(not t['rejected_updates'] for t in s['rescue_teams']), s['rescue_teams']
    assert len([p for p in s['plans'] if p['status']=='completed']) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('disruption,stage',[
    ('ambulance_failure','start_extraction'),
    ('ambulance_failure','rescue_progress'),
    ('ambulance_failure','depart'),
    ('ambulance_failure','drive_transport'),
    ('ambulance_failure','handover'),
    ('hospital_full','rescue_progress'),
    ('hospital_full','depart'),
    ('hospital_full','drive_transport'),
    ('hospital_full','handover'),
    ('gas_leak','rescue_progress'),
    ('fail_extraction','rescue_progress'),
    ('close_road','rescue_progress'),
    ('close_road','drive_transport'),
])
async def test_adaptive_city_delivers_after_disruption(disruption,stage):
    app=create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            s=(await client.get('/command-center/snapshot')).json()
            assert s['recovery_policy']=='adaptive_v1'
            s=await reach(client,s,stage)
            old=plan(s)
            assert disruption in s['disruptions']
            s=await step(client,s,disruption)
            s=await reach(client,s,None)
            assert_delivered(s)
            completed=next(p for p in s['plans'] if p['status']=='completed')
            if disruption=='ambulance_failure':
                assert completed['vehicle']['agent_id']!=old['vehicle']['agent_id']
                failed=next(a for a in s['ambulances'] if a['agent_id']==old['vehicle']['agent_id'])
                assert failed['phase']=='out_of_service'
                if stage in {'drive_transport','handover'}:
                    assert any('temporary custody' in e['description'] for e in s['recovery_events'])
            elif disruption=='hospital_full':
                assert completed['hospital']['agent_id']!=old['hospital']['agent_id']
                full=next(h for h in s['hospitals'] if h['agent_id']==old['hospital']['agent_id'])
                assert full['available_beds']==0
            elif disruption=='close_road':
                assert s['network']['closed_segments']
            elif disruption=='gas_leak':
                assert s['incidents'][0]['hazard_status']=='safe'
            else:
                assert completed['rescue']['agent_id']!=old['rescue']['agent_id']
                failed=next(t for t in s['rescue_teams'] if t['agent_id']==old['rescue']['agent_id'])
                assert failed['status']=='failed'
            print(f'{disruption} at {stage}: delivered via {completed["vehicle"]["agent_id"]} / {completed["hospital"]["agent_id"]}')


@pytest.mark.asyncio
async def test_total_route_isolation_reports_no_solution_and_keeps_custody():
    from simulation.audited_runtime import AuditedCommandCenter
    r=AuditedCommandCenter()
    try:
        await r.perform('report_incident',patients=1)
        for _ in range(50):
            if r.next_action()=='drive_transport': break
            await r.perform(r.next_action())
        assert r.next_action()=='drive_transport'
        a=r.ambulance(r.plan())
        loc=a.location
        for road in r.member3.road.network.roads():
            if road['origin']==loc:
                r.member3.supervisor.close_road(road['origin'],road['destination'],case_id='CASE-001')
        await r.flush()
        assert r.next_action()=='recover_transport'
        s=await r.perform('recover_transport')
        assert s['next_action'] is None and s['blocked_reason']
        assert a.mission.patient_on_board and not r.patient().delivered
        assert not s['recovery_custody']
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_transfer_retains_custody_until_replacement_loads():
    app=create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            s=(await client.get('/command-center/snapshot')).json()
            s=await reach(client,s,'drive_transport')
            old=plan(s)['vehicle']['agent_id']
            s=await step(client,s,'ambulance_failure')
            assert s['next_action']=='recover_transport'
            assert next(a for a in s['ambulances'] if a['agent_id']==old)['mission']['patient_on_board']
            # Support must travel before taking custody. The patient remains
            # onboard at every intermediate support movement.
            for _ in range(20):
                if s['recovery_custody']:
                    break
                assert s['next_action']=='recover_transport'
                assert next(a for a in s['ambulances'] if a['agent_id']==old)['mission']['patient_on_board']
                s=await step(client,s)
            assert s['recovery_custody'][0]['source_vehicle']==old
            assert not s['incidents'][0]['patients'][0]['delivered']
            assert not any((a['mission'] or {}).get('patient_on_board') for a in s['ambulances'])
            s=await reach(client,s,'load_patient')
            assert s['recovery_custody']
            assert plan(s)['vehicle']['agent_id']!=old
            s=await step(client,s)
            assert not s['recovery_custody']
            assert any((a['mission'] or {}).get('patient_on_board') for a in s['ambulances'])
            s=await reach(client,s,None)
            assert_delivered(s)


@pytest.mark.asyncio
async def test_second_patient_can_use_remaining_vehicle_after_failure():
    app=create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            result=await client.post('/command-center/action',json={'action':'report_incident','patients':2})
            assert result.status_code==200
            s=await reach(client,result.json(),'drive_transport')
            old=plan(s)['vehicle']['agent_id']
            s=await step(client,s,'ambulance_failure')
            s=await reach(client,s,None,limit=120)
            assert all(p['delivered'] for p in s['incidents'][0]['patients'])
            assert next(a for a in s['ambulances'] if a['agent_id']==old)['phase']=='out_of_service'
            assert not s['recovery_custody'] and not s['consistency_problems']
            assert sum(h['occupied_beds'] for h in s['hospitals'])==2
            assert all(c['status'] in {'released','refused'} for c in s['commitments'])
