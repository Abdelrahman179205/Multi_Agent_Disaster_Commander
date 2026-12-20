import pytest
from evaluation.ollama_review import Fixture, trial, aggregate, shortcut


@pytest.mark.asyncio
async def test_live_drill_keeps_then_replaces_beds():
    d = await trial(Fixture(), 4101)
    m = d['metrics']
    assert m['resolved'] and m['handovers'] == m['patients']
    assert m['executed_violations'] == m['duplicate_holds'] == 0
    detour = next(c for c in d['changes'] if c['kind']=='Detour')
    loss = next(c for c in d['changes'] if c['patient']==detour['patient'] and c['kind']=='Hospital loss')
    assert detour['old'] != detour['new'] and detour['retained'] == loss['released']
    assert len(loss['released'])==4 and loss['offers']>0
    assert any(e['agent']=='MIT-01' for e in d['events'])
    assert all(b['conversation'] for b in d['bids'])
    assert aggregate([d])['events']==2
    assert shortcut(4101)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['timeout','stale','full'])
async def test_unsafe_input_never_causes_invalid_dispatch(fault):
    data = await trial(Fixture(),4101,drill=None,fault=fault)
    m = data['metrics']
    assert m['fault_triggered'] and not m['executed_violations']
    if fault=='timeout':
        assert m['released_after_timeout']==1 and m['late_commit_refused']
    if fault=='full':
        assert m['unresolved']==m['patients'] and data['halted']
        assert not any(a['kind']=='depart' for a in data['actions'])
    else:
        assert m['failed_reassignments']==0
