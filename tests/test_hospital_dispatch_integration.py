"""Real-agent acceptance, including loss of capacity after dispatch."""
import pytest
from tests.test_parallel_city import session,snap,act,reach,finish,active


def hospital(s,hid):
    return next(h for h in s['hospitals'] if h['agent_id']==hid)


def ticket(s,pid):
    return s['dispatch_authorizations'].get(pid)


def assert_navigation(s):
    for nav in s['navigation']:
        t=ticket(s,nav['patient_id'])
        if not t or not t['authorized']:
            assert nav['blocked'] and not nav['pickup_remaining'] and not nav['transport_remaining']
            assert nav['hospital_id'] is None and nav['next_node'] is None
        else:
            assert nav['hospital_id']==t['hospital_id']
            assert nav['reservation_id']==t['reservation_id']


@pytest.mark.asyncio
async def test_reserved_zero_free_is_not_closed():
    async with session() as c:
        s=await act(c,await snap(c),patients=5)
        s=await reach(c,s,lambda x:len(active(x))>=4)
        h=hospital(s,'HOSP-02')
        assert h['available_beds']==0 and h['held_beds']==2
        assert h['capacity_tone']=='reserved'
        owners=[p for p in active(s) if p['hospital']['agent_id']=='HOSP-02']
        assert len(owners)==2
        assert all(ticket(s,p['patient_id'])['authorized'] for p in owners)
        s=await finish(c,s,5)
        assert hospital(s,'HOSP-02')['occupied_beds']==2
        assert hospital(s,'HOSP-01')['occupied_beds']==3
        assert hospital(s,'HOSP-02')['capacity_tone']=='full'
        assert hospital(s,'HOSP-01')['capacity_tone']=='full'


@pytest.mark.asyncio
@pytest.mark.parametrize('phase',['assigned','en_route_to_pickup','transporting','at_hospital'])
async def test_revoked_hospital_stops_all_old_destinations(phase):
    async with session() as c:
        s=await act(c,await snap(c),patients=3)
        def found(s):
            return any(a['mission'] and a['phase']==phase and 'hospital_full' in s['target_actions'].get(a['mission']['patient_id'],[]) for a in s['ambulances'])
        s=await reach(c,s,found)
        a=next(a for a in s['ambulances'] if a['mission'] and a['phase']==phase and 'hospital_full' in s['target_actions'].get(a['mission']['patient_id'],[]))
        pid=a['mission']['patient_id'];hid=a['mission']['hospital_id']
        before=hospital(s,hid)['occupied_beds']
        old={str(p['plan_id']) for p in active(s) if p['hospital']['agent_id']==hid}
        seq=len(s['movement_history'])
        s=await act(c,s,'hospital_full',pid=pid)
        assert s['dispatch_version']=='live-hospital-guard-v3'
        h=hospital(s,hid)
        assert h['available_beds']==0 and h['held_beds']==0
        assert h['occupied_beds']==before
        assert_navigation(s)
        assert not any(t['authorized'] and t['hospital_id']==hid for t in s['dispatch_authorizations'].values())
        for _ in range(400):
            assert_navigation(s)
            assert not any(t['authorized'] and t['hospital_id']==hid for t in s['dispatch_authorizations'].values())
            assert hospital(s,hid)['occupied_beds']==before
            for m in s['movement_history'][seq:]:
                if m['actor_kind']=='ambulance':
                    assert m['destination_authorized'] is True
                    assert m['hospital_id']!=hid and m['plan_id'] not in old
            if all(p['delivered'] for i in s['incidents'] for p in i['patients']) and not s['cleanup_required']:
                break
            s=await act(c,s)
        else: pytest.fail('Recovery failed to finish with available alternatives')
        assert len(s['admissions'])==3
        assert len({a['patient_id'] for a in s['admissions']})==3
        assert hospital(s,hid)['occupied_beds']==before


@pytest.mark.asyncio
async def test_live_reservation_gate_even_before_commander_update():
    from simulation.parallel_city import ParallelCity
    city=ParallelCity()
    try:
        s=await city.perform('report_incident',patients=1)
        for _ in range(100):
            a=next((a for a in city.member3.fleet if a.mission and a.phase.value=='transporting'
                    and len(a.remaining_route()[1])>1),None)
            if a is not None: break
            s=await city.perform(s['next_action'])
        else: pytest.fail('No in-transit mission reached')
        pid=a.mission.patient_id
        with city.focus(pid):
            plan=city.plan();h=city.member4.hospital(plan.hospital.agent_id)
            old_location=a.location;old_count=len(city.movements)
            h.mark_full()  # Intentionally DO NOT flush the reservation_revoked update yet.
            assert not city._destination(plan).authorized
            assert not city._health(plan).is_valid
            assert city._patient_action()=='recover_transport'
            with pytest.raises(ValueError):
                await city._drive('drive_transport')
            assert a.location==old_location and len(city.movements)==old_count
        await city.flush()
    finally:
        await city.close()
