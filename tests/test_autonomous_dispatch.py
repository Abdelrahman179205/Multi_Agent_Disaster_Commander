import json
import httpx
import pytest
import networkx as nx

from commander.llm_dispatch import GuardedPlanner, ModelUnavailable, OllamaDispatcher, RulePlanner, guard_plan, pick_model
from simulation.autonomous_dispatch import AutonomousDispatch
from simulation.generated_district import generate


class ScriptedDispatcher(RulePlanner):
    model = 'test-only'

    def __init__(self, last=False):
        self.last = last
        self.decisions = []

    async def choose(self, task, situation, options):
        i = len(options)-1 if self.last else 0
        self.decisions.append((task, options[i]))
        return i, 'Exercise test selection.'


def test_district_is_reproducible_connected_and_variable():
    previous = set()
    wrecks = set()
    for seed in range(40):
        d = generate(seed)
        assert d == generate(seed)
        graph = nx.Graph()
        graph.add_weighted_edges_from(d['roads'])
        assert all(weight > 0 for _, _, weight in d['roads'])
        if d['calls'][0]['kind'] == 'tanker_explosion':
            assert d['calls'][0]['road'] == d['closed']
            wrecks.add(tuple(d['points'][node] for node in d['closed']))
        graph.remove_edge(*d['closed'])
        assert nx.is_connected(graph)
        assert len(d['calls']) == 1
        assert d['calls'][0]['zone'] == d['closed'][1]
        xs, ys = (sorted(set(axis)) for axis in zip(*d['points'].values()))
        for a, b, _ in d['roads']:
            x, y = d['points'][a]
            u, v = d['points'][b]
            assert abs(xs.index(x) - xs.index(u)) + abs(ys.index(y) - ys.index(v)) == 1
        previous.add(frozenset(tuple(sorted((a,b))) for a,b,_ in d['roads']))
    assert len(previous) == 40
    assert len(wrecks) > 1


@pytest.mark.asyncio
async def test_model_choice_changes_dispatched_units_and_patients_arrive():
    assignments = []
    for last in [False, True]:
        planner = ScriptedDispatcher(last)
        run = AutonomousDispatch(planner, seed=1)
        try:
            for _ in range(100):
                await run.step()
                for plan in run.commander.state.list_plans():
                    if plan.status.value == 'confirmed':
                        assert run.city._destination(plan).authorized
                        assert run.calls[plan.case_id]['stage'] == 'Scene cleared'
                if run.done:
                    break
            assert run.done
            chosen = [o for _,o in planner.decisions if 'ambulance' in o]
            committed = {(p.patient_id, p.vehicle.agent_id, p.hospital.agent_id, p.rescue.agent_id)
                         for p in run.commander.state.list_plans() if p.status.value=='completed'}
            assert {(o['ambulance'],o['hospital'],o['rescue']) for o in chosen} == {r[1:] for r in committed}
            assignments.append(committed)
            assert sum(h.occupied_beds for h in run.city.member4.hospitals) == len(run.city.patients())
            assert all(h.held_beds == 0 for h in run.city.member4.hospitals)
        finally:
            await run.city.close()
    assert assignments[0] != assignments[1]


@pytest.mark.asyncio
async def test_model_protocol_rejects_unlisted_order():
    def fake(req):
        body=json.loads(req.content)
        assert req.url.path == '/api/chat' and body['format']['properties']['choice']['enum']==[0]
        return httpx.Response(200,json={'message':{'content':'{"choice":9,"reason":"Invalid"}'}})
    model=OllamaDispatcher(transport=httpx.MockTransport(fake))
    try:
        with pytest.raises(ModelUnavailable):
            await model.choose('dispatch',{},[{'unit':'ENGINE-1'}])
    finally:
        await model.close()


@pytest.mark.asyncio
async def test_new_report_can_divert_a_dispatched_engine():
    run = AutonomousDispatch(ScriptedDispatcher(last=True), seed=2)
    try:
        run.calls = {
            'original': dict(id='original',kind='fire',zone='ZONE-A',stage='Crew en route',priorities=['low']),
            'incoming': dict(id='incoming',kind='gas_leak',zone='ZONE-B',stage='Reported',priorities=['critical'])
        }
        run.crews['ENGINE-1']['call'] = 'original'
        await run.review_assignments({'incoming'})
        assert run.crews['ENGINE-1']['call'] == 'incoming'
        assert run.calls['original']['stage'] == 'Reported'
        assert run.calls['incoming']['stage'] == 'Crew en route'
    finally:
        await run.city.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 10])
async def test_animation_trace_matches_real_movements_and_admissions(seed):
    run = AutonomousDispatch(ScriptedDispatcher(), seed=seed)
    try:
        graph = nx.Graph()
        graph.add_weighted_edges_from(run.district['roads'])
        graph.remove_edge(*run.district['closed'])
        for _ in range(80):
            before = run.snapshot()
            await run.step()
            after = run.snapshot()
            events = after['log'][len(before['log']):]
            for old, new in zip(before['hospitals'], after['hospitals']):
                at_hospital = [e['kind'] for e in events if e['node'] == 'LOCATION-' + new['id']]
                reserved, admitted = at_hospital.count('reserve'), at_hospital.count('admit')
                assert new['free'] == old['free'] - reserved
                assert new['held'] == old['held'] + reserved - admitted
                assert new['occupied'] == old['occupied'] + admitted
            for event in events:
                assert event['tick'] == after['tick']
                assert event['node'] in after['points']
                if event['kind'] in ('travel', 'approach'):
                    assert run.network.is_usable(event['origin'], event['node'])
                    assert event['minutes'] == graph[event['origin']][event['node']]['weight']
                if event['kind'] in ('dispatch', 'depart', 'load'):
                    path = event['route']
                    assert event['minutes'] == nx.path_weight(graph, path, 'weight')
                    assert event['minutes'] == nx.shortest_path_length(graph, path[0], path[-1], weight='weight')
            moves = {e['actor']: e for e in events if e['kind'] == 'travel'}
            for old, new in zip(before['ambulances'], after['ambulances']):
                if old['node'] != new['node']:
                    move = moves[new['id']]
                    assert (move['origin'], move['node']) == (old['node'], new['node'])
            if run.done:
                break
        assert run.done
        kinds = [e['kind'] for e in run.log]
        if seed == 3:
            assert after['calls'][0]['kind'] == 'tanker_explosion'
            assert kinds.index('mitigate') < kinds.index('spill') < kinds.index('clear') < kinds.index('reserve')
            assert next(e['actor'] for e in run.log if e['kind'] == 'mitigate').startswith('ENGINE-')
        assert kinds.index('closure') < kinds.index('dispatch') < kinds.index('travel')
        assert all(e['reason'] and e['reason'] not in e['text']
                   for e in run.log if e['actor'] == 'Commander')
        for action in ['reserve', 'extract', 'extracted', 'load', 'arrive_at_hospital', 'admit']:
            assert sum(e['kind'] == action for e in run.log) == after['reported']
    finally:
        await run.city.close()
