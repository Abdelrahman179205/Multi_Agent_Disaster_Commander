"""Acceptance tests against the real City HTTP API and all submitted agents.

These assertions check movement/custody/route invariants after each operation,
not just the final 'delivered' flag. All outcomes remain finite-resource tests.
"""
from contextlib import asynccontextmanager
import httpx
import pytest
from api.city import create_city_app


@asynccontextmanager
async def session():
    app = create_city_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as c:
            yield c


def actor(s, identity):
    return next(a for a in [*s['ambulances'], *s['rescue_teams']] if a['agent_id'] == identity)


def confirmed(s):
    return next(p for p in s['plans'] if p['status']=='confirmed' and p['patient_id']==s['active_patient'])


def nav(s):
    return next(n for n in s['navigation'] if n['patient_id']==s['active_patient'])


async def get(c):
    s=(await c.get('/command-center/snapshot')).json()
    assert s['logic_version']=='segment_verified_v2'
    return s


async def act(c,s,action=None,patients=1):
    action=action or s['next_action']
    assert action, (s['blocked_reason'],s['health'],s['waiting_patients'])
    result=await c.post('/command-center/action',json={'action':action,'patients':patients})
    assert result.status_code==200,(action,result.text)
    new=result.json()
    assert not new['audit_errors'],new['audit_errors']
    assert not new['consistency_problems'],new['consistency_problems']
    assert all(not t['rejected_updates'] for t in new['rescue_teams']),new['rescue_teams']
    before={a['agent_id']:a['location'] for a in [*s['ambulances'],*s['rescue_teams']]}
    after={a['agent_id']:a['location'] for a in [*new['ambulances'],*new['rescue_teams']]}
    moved=[i for i in before if before[i]!=after[i]]
    movement=new['last_movement']
    if movement:
        i=movement['actor_id']; edge=(movement['origin'],movement['destination'])
        assert moved==[i],(action,moved,movement)
        assert (before[i],after[i])==edge
        road=next(r for r in s['network']['roads'] if (r['origin'],r['destination'])==edge)
        assert road['available'] and not road['closed']
        assert movement['minutes']==road['travel_time']
        assert new['travel_minutes']==pytest.approx(s['travel_minutes']+road['travel_time'])
        assert new['movement_history'][:-1]==s['movement_history']
        if movement['actor_kind']=='ambulance':
            n=nav(s)
            leg=n['pickup_remaining'] if movement['leg']=='pickup' else n['transport_remaining']
            assert list(edge)==leg[:2],(movement,n)
            assert nav(new)['location']==edge[1]
        else:
            support=s['support_navigation']
            assert support and support['agent_id']==i
            assert list(edge)==support['remaining'][:2]
    else:
        assert not moved,(action,moved,'Unlogged teleportation')
        assert new['travel_minutes']==s['travel_minutes']
    return new


async def reach(c,s,target,limit=120):
    for _ in range(limit):
        if s['next_action']==target:return s
        s=await act(c,s)
    pytest.fail(f'Failed to reach {target}; last state {s["next_action"]}, {s["blocked_reason"]}')


def delivered(s,n=1):
    ps=s['incidents'][0]['patients']
    assert len(ps)==n and all(p['delivered'] for p in ps),s['blocked_reason']
    assert len([p for p in s['plans'] if p['status']=='completed'])==n
    assert sum(h['occupied_beds'] for h in s['hospitals'])==n
    assert all(c['status'] in {'released','refused'} for c in s['commitments'])
    assert not s['recovery_custody'] and not s['navigation'] and not s['audit_errors']
    assert len({(a['case_id'],a['patient_id']) for h in s['hospitals'] for a in h['admitted']})==n


@pytest.mark.asyncio
async def test_multisegment_trip_visits_all_nodes_and_no_premature_arrival():
    async with session() as c:
        s=await act(c,await get(c),patients=1)
        s=await reach(c,s,'drive_transport')
        n=nav(s); expected=n['transport_remaining']
        assert len(expected)>=3,expected  # default route is Zone A -> Zone C -> HOSP-02
        response=await c.post('/command-center/action',json={'action':'arrive_at_hospital','patients':1})
        assert response.status_code==409
        assert nav(await get(c))['location']==n['location']
        observed=[expected[0]]
        while s['next_action']=='drive_transport':
            s=await act(c,s)
            observed.append(s['last_movement']['destination'])
        assert observed==expected
        assert s['next_action']=='arrive_at_hospital'
        assert nav(s)['location']==expected[-1]
        s=await reach(c,s,None)
        delivered(s)


@pytest.mark.asyncio
async def test_closure_after_intermediate_junction_uses_new_path_from_current_location():
    async with session() as c:
        s=await act(c,await get(c));s=await reach(c,s,'drive_transport')
        s=await act(c,s)
        assert s['next_action']=='drive_transport'
        before=nav(s);edge=before['transport_remaining'][:2];old_id=before['plan_id']
        s=await act(c,s,'close_road')
        assert edge in s['network']['closed_segments']
        assert nav(s)['plan_id']==old_id and nav(s)['location']==edge[0]
        assert nav(s)['revision']>before['revision']
        assert tuple(edge) not in set(zip(nav(s)['transport_remaining'],nav(s)['transport_remaining'][1:]))
        s=await reach(c,s,None);delivered(s)
        assert edge in s['network']['closed_segments']


@pytest.mark.asyncio
async def test_breakdown_at_intermediate_node_support_travels_before_handoff():
    async with session() as c:
        s=await act(c,await get(c));s=await reach(c,s,'drive_transport');s=await act(c,s)
        broken=nav(s)['agent_id'];location=nav(s)['location']
        s=await act(c,s,'ambulance_failure')
        support_moves=0
        for _ in range(20):
            if s['recovery_custody']:break
            assert actor(s,broken)['mission']['patient_on_board']
            assert s['next_action']=='recover_transport',s['blocked_reason']
            s=await act(c,s)
            if s['last_movement'] and s['last_movement']['leg']=='support':support_moves+=1
        assert support_moves>0
        record=s['recovery_custody'][0]
        assert record['location']==location and actor(s,record['team_id'])['location']==location
        assert actor(s,broken)['phase']=='out_of_service'
        s=await reach(c,s,None);delivered(s)
        assert actor(s,broken)['phase']=='out_of_service'


@pytest.mark.asyncio
async def test_combined_gas_leak_road_closure_breakdown_and_full_hospital():
    async with session() as c:
        s=await act(c,await get(c));s=await reach(c,s,'rescue_progress')
        s=await act(c,s,'gas_leak')
        s=await reach(c,s,'rescue_progress')
        assert s['incidents'][0]['hazard_status']=='safe'
        s=await act(c,s,'close_road');closed=s['network']['closed_segments'][:]
        s=await reach(c,s,'drive_pickup');broken=nav(s)['agent_id']
        s=await act(c,s,'ambulance_failure')
        s=await reach(c,s,'drive_transport');hospital=confirmed(s)['hospital']['agent_id']
        s=await act(c,s,'hospital_full')
        s=await reach(c,s,None);delivered(s)
        assert actor(s,broken)['phase']=='out_of_service'
        assert all(edge in s['network']['closed_segments'] for edge in closed)
        assert next(h for h in s['hospitals'] if h['agent_id']==hospital)['available_beds']==0


@pytest.mark.asyncio
async def test_three_patients_and_reset_are_consistent():
    async with session() as c:
        s=await act(c,await get(c),patients=3);s=await reach(c,s,None);delivered(s,3)
        assert len(s['movement_history'])>3
        response=await c.post('/command-center/reset');assert response.status_code==200
        fresh=response.json();assert fresh['next_action']=='report_incident'
        assert not fresh['movement_history'] and fresh['travel_minutes']==0
        assert not fresh['audit_errors'] and not fresh['waiting_patients']


@pytest.mark.asyncio
async def test_initial_hazard_assessment_precedes_rescue_negotiation():
    async with session() as c:
        s=await act(c,await get(c))
        assert s['incidents'][0]['hazard_status']=='unsafe'
        assert s['next_action']=='mitigate_hazards'
        assert not s['plans']
        s=await act(c,s);assert s['next_action']=='finish_mitigation'
        s=await act(c,s);assert s['next_action']=='clear_scene'
        s=await act(c,s);assert s['incidents'][0]['hazard_status']=='safe'
        assert s['next_action']=='coordinate'
        s=await reach(c,s,None);delivered(s)


@pytest.mark.asyncio
async def test_finite_resource_exhaustion_is_reported_for_each_waiting_patient():
    from simulation.audited_runtime import AuditedCommandCenter
    r=AuditedCommandCenter()
    try:
        await r.perform('report_incident',patients=2)
        for h in r.member4.hospitals: h.mark_full()
        await r.flush()
        for _ in range(24):
            action=r.next_action()
            if action is None: break
            await r.perform(action)
        s=r.snapshot()
        assert s['next_action'] is None and s['blocked_reason'], s['last_message']
        assert len(s['waiting_patients'])==2
        assert not any(p.delivered for p in r.patients())
        assert not s['audit_errors'] and not s['navigation']
        assert not any(p['status']=='completed' for p in s['plans'])
    finally:
        await r.close()
