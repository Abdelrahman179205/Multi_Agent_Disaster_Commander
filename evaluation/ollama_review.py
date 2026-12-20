"""Reproducible, sequential comparisons on the actual animated dispatch runtime."""
import argparse
import asyncio
import csv
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
from statistics import median

from commander.llm_dispatch import OllamaDispatcher, ModelUnavailable
from simulation.autonomous_dispatch import AutonomousDispatch
from simulation.generated_district import generate


class Fixture:
    model = "TEST ONLY - no Ollama"
    async def choose(self, task, state, options):
        return 0, "First valid test choice"


def shortcut(seed):
    district = generate(seed)
    existing = {frozenset((a,b)) for a,b,_ in district['roads']}
    points = district['points']
    for a,(x,y) in points.items():
        for b,(u,v) in points.items():
            if (a < b and (x==u or y==v) and frozenset((a,b)) not in existing
                    and abs(x-u)<190 and abs(y-v)<120):
                return [(a,b,2)]
    raise ValueError('No missing adjacent link on this map')


def inject(run, fault):
    state = {}
    for h in run.city.member4.hospitals:
        if fault == 'full':
            h.mark_full(reason='Exercise: no beds')
        if fault not in ('timeout','stale'):
            continue
        original = h.handle_message
        async def receive(msg, hospital=h, handler=original):
            if not state and msg.message_type.value=='accept' and msg.payload.get('action')=='commit':
                state.update(hospital=hospital,handler=handler,msg=msg)
                if fault == 'stale':
                    hospital.mark_full(reason='Offer expired before confirmation')
                else:
                    reply = await handler(msg)
                    state['reserved'] = hospital.held_beds
                    await asyncio.sleep(2)
                    return reply
            return await handler(msg)
        h.handle_message = receive
    return state


def p95(values):
    return sorted(values)[math.ceil(.95*len(values))-1] if values else None


async def trial(planner,seed,policy='revised',drill='both',load=None,roads=(),fault='none'):
    r = AutonomousDispatch(planner, seed=seed, drill=drill, policy=policy, patients=load, extra_roads=roads)
    state = inject(r,fault)
    try:
        for _ in range(120):
            if r.done or r.halted:
                break
            await r.step()
        data = r.review_data()
        late,expired = None,0
        if state and fault=='timeout':
            h = state['hospital']
            before = (h.available_beds,h.held_beds,h.occupied_beds)
            reply = await state['handler'](state['msg'])
            late = reply.message_type.value=='refuse' and before==(h.available_beds,h.held_beds,h.occupied_beds)
            expired = sum(x.state.value=='released' for x in h.reservations.values()
                          if x.commitment_id==str(state['msg'].payload.get('commitment_id')))
        patients = len(r.city.patients())
        times = list(r.admitted_at.values())
        delays = list({c['step']:c['seconds'] for c in r.changes}.values())
        unresolved = patients-len(times)
        summary = dict(seed=seed,policy=policy,drill=drill or 'control',fault=fault,links=len(roads),
            patients=patients,handovers=len(times),unresolved=unresolved,resolved=int(r.done),
            median_min=median(times) if times else None,per_hour=round(60*len(times)/r.minutes,3),
            failed_handovers=r.failed_handovers,duplicate_holds=r.max_duplicates,
            safety_rejections=sum(n for b in r.bids for v,n in b['rejected'].items() if 'unsafe' in v),
            refusals=sum(e['kind']=='commitment_updated' and str(e['details'].get('outcome','')).lower()=='refused' for e in r.timeline),
            invalid_dispatches=r.violations['invalid booking'],timeouts=sum(e['kind']=='failure' and 'did not respond' in e['text'] for e in r.timeline),
            capacity_exclusions=sum(bed[1]==0 for b in r.bids for bed in b['beds']),
            executed_violations=sum(r.violations.values()),recovery_p95_s=p95(delays),
            fault_triggered=bool(state) if fault in ('timeout','stale') else fault=='full',
            released_after_timeout=expired,late_commit_refused=late,
            failed_reassignments=unresolved if state else None,
            invalidated=sum(len(c['released']) for c in r.changes),retained=sum(len(c['retained']) for c in r.changes),
            fresh_offers=sum(c['offers'] for c in r.changes),reason=r.halted or ('' if r.done else 'Step limit reached'))
        data.update(metrics=summary, delays=delays,violations=dict(r.violations))
        return data
    finally:
        await r.city.close()


def aggregate(group):
    times = [t for d in group for t in d['admissions'].values()]
    delay = [t for d in group for t in d['delays']]
    return dict(trials=len(group),**{k:sum(d['metrics'][k] for d in group)
        for k in ('patients','handovers','unresolved','resolved','failed_handovers','executed_violations',
                  'safety_rejections','capacity_exclusions','refusals','duplicate_holds','invalid_dispatches',
                  'invalidated','retained','fresh_offers','timeouts')},
        pooled_median_min=median(times) if times else None,events=len(delay),p95_recovery_s=p95(delay))


def table(rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    def cell(x):
        return html.escape(str(round(x,4) if isinstance(x,float) else x if x is not None else '—'))
    return '<div><table><tr>'+''.join(f'<th>{cell(k.replace("_"," "))}</th>' for k in keys)+'</tr>'+''.join(
        '<tr>'+''.join(f'<td>{cell(r.get(k))}</td>' for k in keys)+'</tr>' for r in rows)+'</table></div>'


async def main(args):
    planner = Fixture() if args.fixture else OllamaDispatcher()
    folder = Path('discussion_runs')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True)
    trials,comparisons = [],[]
    async def collect(label,*params,**kw):
        print(label,params,kw,flush=True)
        data = await trial(planner,*params,**kw)
        name = f'{len(trials)+1:03}.json'
        data['metrics'] = dict(source=name,test=label,**data['metrics'])
        (folder/name).write_text(json.dumps(data,default=str,ensure_ascii=False),encoding='utf8')
        trials.append(data)
        return data
    try:
        seeds = range(args.seed,args.seed+args.count)
        for policy in ('earlier','revised','nearest'):
            stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
            batch = [await collect('matched',seed,policy) for seed in seeds]
            comparisons.append(dict(policy=policy,started=stamp,**aggregate(batch)))
        for drill in (None,'road'):
            await collect('control',args.seed,drill=drill)
        for n in (3,8):
            for links in ([],shortcut(args.seed)):
                await collect('scale',args.seed,load=n,roads=links)
        for fault in ('timeout','stale','full'):
            await collect('fault',args.seed,drill=None,fault=fault)
    finally:
        if not args.fixture:
            await planner.close()
    rows = [d['metrics'] for d in trials]
    for policy in comparisons:
        valid = [x for x in rows if x['policy']==policy['policy'] and x['test']=='matched' and x['resolved']]
        policy['best_seed'] = min(valid,key=lambda x:(x['median_min'],x['seed']))['seed'] if valid else None
    with (folder/'trials.csv').open('w',newline='',encoding='utf8') as out:
        writer = csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    base = comparisons[0]
    deltas = [dict(metric=k,earlier=v,revised=comparisons[1][k],change=round(comparisons[1][k]-v,5))
              for k,v in base.items() if isinstance(v,(float,int)) and k!='best_seed' and comparisons[1][k]!=None]
    page = """<!doctype html><meta charset="utf-8"><title>Dispatch results</title>
    <style>body{font:16px system-ui;color:#142940;margin:4%}div{overflow:auto}table{border-collapse:collapse;font-size:14px}
    th,td{padding:9px;border-bottom:1px solid #ccd5df;white-space:nowrap}th{background:#143152;color:white}
    tr:nth-child(even){background:#eef5fa}td:first-child{position:sticky;left:0;background:#e4f1ff}</style>"""
    page += '<h1>Dispatch results · '+html.escape(planner.model)+'</h1><p>'+folder.name+' · UTC. Sources are numbered JSON files next to trials.csv.</p>'
    page += '<p>Best = resolved trial with lowest median handover, then lowest seed. Failed = unresolved &gt; 0. Per hour uses simulated time. Recovery p95 uses measured events only. — means unavailable.</p>'
    page += '<p>Policy test: earlier offers all teams for the fastest eligible destination. Revised filters slower pickups per rescue team. Nearest minimizes pickup time first. Changes are revised minus earlier.</p>'
    page += table(comparisons)+'<h2>Matched changes</h2>'+table(deltas)+'<h2>All trials</h2>'+table(rows)
    page += '<h2>Handover minutes from report</h2>'+table([dict(source=d['metrics']['source'],patient=p,minutes=t)
              for d in trials for p,t in d['admissions'].items()] or [dict(status='No handovers')])
    page += '<h2>Replanning events</h2>'+table([dict(source=d['metrics']['source'],**c)
        for d in trials for c in d['changes']] or [dict(status='No recovered events')])
    page += '<h2>Matched road example</h2>'+table([dict(source=d['metrics']['source'],scenario=d['drill'],**d['admissions'])
        for d in trials if d['seed']==args.seed and d['policy']=='revised' and d['metrics']['test'] in ('matched','control')])
    path = folder/'index.html'
    path.write_text(page,encoding='utf8')
    print(path.resolve())


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture',action='store_true',help='Test wiring only, never present as Ollama results')
    parser.add_argument('--seed',type=int,default=4101)
    parser.add_argument('--count',type=int,default=3)
    args = parser.parse_args()
    if args.count<1:
        parser.error('Use at least one seed')
    try:
        asyncio.run(main(args))
    except ModelUnavailable as e:
        raise SystemExit(str(e))
