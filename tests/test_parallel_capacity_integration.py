"""Real-agent acceptance: nearest hospitals must be filled before farther ones."""
import pytest
from tests.test_parallel_city import session, snap, act, reach, finish, active


def hospitals(s):
    return {h['agent_id']: h for h in s['hospitals']}


def check_capacity(s):
    for h in hospitals(s).values():
        assert h['urgent_reserve'] == 0
        assert len(h['bed_states']) == h['physical_beds']
        assert h['bed_states'].count('occupied') == h['occupied_beds']
        assert h['bed_states'].count('held') == h['held_beds']
        assert h['bed_states'].count('free') == h['available_beds']
        assert h['bed_states'].count('closed') == h['unavailable_beds']
        assert len(h['admitted']) == h['occupied_beds']


@pytest.mark.asyncio
@pytest.mark.parametrize('n', [3, 5, 6, 12])
async def test_nearest_hospitals_use_every_bed(n):
    async with session() as c:
        s = await act(c, await snap(c), patients=n)
        s = await finish(c, s, n)
        check_capacity(s)
        hs = hospitals(s)
        assert hs['HOSP-02']['occupied_beds'] == 2
        assert hs['HOSP-01']['occupied_beds'] == min(n - 2, 3)
        assert sum(h['occupied_beds'] for k,h in hs.items() if k not in {'HOSP-01','HOSP-02'}) == max(0, n-5)
        assert len(s['admissions']) == n
        assert len({a['patient_id'] for a in s['admissions']}) == n
        assert all(h['held_beds'] == 0 for h in hs.values())
        print('Admissions:', {k:[a['patient_id'] for a in h['admitted']] for k,h in hs.items()})


@pytest.mark.asyncio
async def test_capacity_loss_visible_and_nearest_fallback():
    async with session() as c:
        s = await act(c, await snap(c), patients=6)
        s = await reach(c, s, lambda s: len(active(s)) == 4)
        p = next(p for p in active(s) if p['patient_id'] == 'PAT-001')
        assert p['hospital']['agent_id'] == 'HOSP-02'
        s = await act(c, s, 'hospital_full', pid='PAT-001')
        h = hospitals(s)['HOSP-02']
        assert h['physical_beds'] == 2 and h['available_beds'] == 0
        assert h['bed_states'] == ['closed', 'closed']
        assert h['capacity_label'] == 'CAPACITY LOST'
        s = await finish(c, s, 6)
        check_capacity(s)
        assert hospitals(s)['HOSP-02']['occupied_beds'] == 0
        assert hospitals(s)['HOSP-01']['occupied_beds'] == 3
        print('Disruption admissions:', s['admissions'])
