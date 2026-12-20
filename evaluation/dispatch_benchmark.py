"""Team 3 evaluation on the real agents, in simulated minutes.

    python -m evaluation.dispatch_benchmark              all experiments, rules as the planner (minutes)
    python -m evaluation.dispatch_benchmark --llm 10     the same Commander with the local LLM (needs Ollama)

Every policy gets the same seed: the same map, patients, service times and mid-run
events. Seeds 0-40000 were used while building. The reported seeds start at 40001.
"""
import argparse
import asyncio
import csv
import json
import platform
import subprocess
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean, median

from commander.llm_dispatch import GuardedPlanner, RulePlanner
from commander.trace import EventType
from evaluation.nearest_dispatch import NearestDispatch
from simulation.autonomous_dispatch import EARLIER, REVISED, AutonomousDispatch, Policy
from simulation.generated_district import generate
from simulation.scenario import EVENT_SETS, schedule, with_hospital, with_patients

OUT = Path(__file__).resolve().parent / "results" / "dispatch"
FIRST_SEED = 40001
MIXES = list(EVENT_SETS)
ABLATION = [
    REVISED,
    Policy("without staging", staging=False),
    Policy("without total-time ranking", total_time=False),
    Policy("full replan instead of partial", partial_repair=False),
    Policy("without recovery", recovery=False, partial_repair=False),
    EARLIER,
]


def p95(values):
    values = sorted(values)
    return values[max(0, -(-95 * len(values) // 100) - 1)] if values else None


def rounded(value, digits=1):
    return None if value is None else round(value, digits)


def scenario(seed, mix=None):
    """The event mix rotates with the seed, so every mix appears equally often."""
    district = generate(seed)
    mix = mix or MIXES[seed % len(MIXES)]
    return district, mix, schedule(district, EVENT_SETS[mix])


async def commander(district, events, policy=REVISED, planner=None):
    run = AutonomousDispatch(planner or RulePlanner(), district=district, events=events, policy=policy,
                             reply_timeout=0.25)
    duplicates = 0
    try:
        while not run.done and not run.waiting_for_operator and run.tick < 400:
            await run.step()
            held = [(r.case_id, r.patient_id) for h in run.city.member4.hospitals
                    for r in h.reservations.values() if r.state.value == "held"]
            duplicates = max(duplicates, len(held) - len(set(held)))
        return measure(run, duplicates), run
    finally:
        await run.city.close()


def measure(run, duplicates=0):
    trace = Counter(e.event_type for e in run.commander.trace._events)
    outcomes = [o for d in run.disruptions for o in d["outcomes"]]
    hospital_refusals = sum(
        1 for e in run.commander.trace._events if e.event_type == EventType.COMMITMENT_UPDATED
        and e.details.get("outcome") == "refused" and str(e.agent_id).startswith("HOSP"))
    no_bed_offers = sum(
        1 for e in run.commander.trace._events if e.event_type == EventType.PROPOSAL_RECEIVED
        and e.details.get("proposal_type") == "HospitalProposal"
        and not (e.details["proposal"]["suitable"] and e.details["proposal"]["available_beds"]))
    minutes = [run.handed_over[p] - run.reported[p] for p in run.handed_over]
    return dict(
        patients=len(run.reported), handovers=len(minutes), unresolved=len(run.reported) - len(minutes),
        minutes=minutes, end=max(run.handed_over.values(), default=run.clock.now),
        safety_rejections=run.counts["safety_rejections"],
        capacity_rejections=no_bed_offers + hospital_refusals,
        violations=len(run.violations), duplicates=duplicates,
        expired=run.counts["reservations_expired"], failed_reassignments=run.counts["failed_reassignments"],
        replaced=run.counts["commitments_voided"], kept=run.counts["commitments_kept"],
        affected=len(outcomes), recovered=sum(o["status"] in ("replaced", "rerouted") for o in outcomes),
        replan_ms=[o["milliseconds"] for o in outcomes if o["milliseconds"] is not None],
        replan_minutes=[o["minutes"] for o in outcomes if o["minutes"] is not None],
        timeouts=sum("did not respond" in e.description for e in run.commander.trace._events
                     if e.event_type == EventType.FAILURE),
        messages=trace[EventType.MESSAGE_SENT] + trace[EventType.MESSAGE_RECEIVED])


def baseline(district, events, staged):
    r = NearestDispatch(district, events, staged=staged).run()
    minutes = [r.handed_over[p] - r.reported[p] for p in r.handed_over]
    return dict(patients=len(r.reported), handovers=len(minutes), unresolved=len(r.reported) - len(minutes),
                minutes=minutes, end=max(r.handed_over.values(), default=0),
                violations=r.unsafe_entries + r.turned_away, unsafe_entries=r.unsafe_entries,
                turned_away=r.turned_away, closed_roads_met=r.closed_roads_met)


def total(rows):
    """Pool the rows of one policy."""
    minutes = [m for r in rows for m in r["minutes"]]
    hours = sum(r["end"] for r in rows) / 60
    out = dict(incidents=len(rows), patients=sum(r["patients"] for r in rows),
               handovers=sum(r["handovers"] for r in rows), unresolved=sum(r["unresolved"] for r in rows),
               fully_resolved=sum(not r["unresolved"] for r in rows),
               median_minutes=rounded(median(minutes)) if minutes else None, p95_minutes=rounded(p95(minutes)),
               patients_per_hour=rounded(sum(r["handovers"] for r in rows) / hours, 2) if hours else None)
    for key in ("safety_rejections", "capacity_rejections", "violations", "duplicates", "expired",
                "failed_reassignments", "replaced", "kept", "affected", "recovered", "timeouts", "messages",
                "unsafe_entries", "turned_away", "closed_roads_met"):
        if key in rows[0]:
            out[key] = sum(r[key] for r in rows)
    if "replan_ms" in rows[0]:
        out["replan_ms_p95"] = rounded(p95([x for r in rows for x in r["replan_ms"]]))
        out["replan_minutes_p95"] = rounded(p95([x for r in rows for x in r["replan_minutes"]]))
    return out


async def accuracy(count):
    rows = []
    for seed in range(FIRST_SEED, FIRST_SEED + count):
        district, mix, events = scenario(seed)
        for policy in ABLATION:
            result, _ = await commander(district, events, policy)
            rows.append(dict(seed=seed, events=mix, policy=policy.name, **result))
        for staged in (True, False):
            rows.append(dict(seed=seed, events=mix, policy="nearest, waits for safety" if staged else "nearest",
                             **baseline(district, events, staged)))
    return rows


def paired(rows, one, two):
    """Median difference on patients that both policies delivered for the same seed."""
    a = {r["seed"]: r for r in rows if r["policy"] == one}
    b = {r["seed"]: r for r in rows if r["policy"] == two}
    change = [median(a[s]["minutes"]) - median(b[s]["minutes"]) for s in a
              if not a[s]["unresolved"] and not b[s]["unresolved"]]
    return dict(incidents=len(change), faster=sum(c < 0 for c in change), equal=sum(c == 0 for c in change),
                slower=sum(c > 0 for c in change), mean_change=rounded(mean(change), 2) if change else None,
                median_change=rounded(median(change), 2) if change else None)


async def scalability(count):
    rows = []
    for added in (False, True):
        for patients in (4, 12):
            for seed in range(FIRST_SEED + 1000, FIRST_SEED + 1000 + count):
                district = with_patients(generate(seed), patients)
                if added:
                    district = with_hospital(district, "HOSP-06", "Field Hospital", 6)
                result, _ = await commander(district, schedule(district, EVENT_SETS["road_then_hospital"]))
                rows.append(dict(seed=seed, hospitals=6 if added else 5, at_once=patients, **result))
    return rows


async def robustness(count):
    """Bad input: a silent agent, an old bed count, a late reply, and no feasible plan."""
    rows = []
    for seed in range(FIRST_SEED + 2000, FIRST_SEED + 2000 + count):
        district = generate(seed)
        for kind in ("agent_silent", "stale_capacity"):
            result, _ = await commander(district, schedule(district, [kind]))
            rows.append(dict(seed=seed, case=kind, **result))
        run = AutonomousDispatch(RulePlanner(), district=district, events=schedule(district, ["hospital_full"]),
                                 reply_timeout=0.25)
        refused = None
        while not run.done and run.tick < 400 and not run.waiting_for_operator:
            if refused is None and "late_reply" in run.available_actions():
                event = await run.disrupt("late_reply")
                refused = "refused" in event["text"] and not run.violations
            await run.step()
        rows.append(dict(seed=seed, case="late_reply", refused=refused, **measure(run)))
        await run.city.close()
        run = AutonomousDispatch(RulePlanner(), district=district, reply_timeout=0.25)
        while not run.confirmed():
            await run.step()
        for h in run.city.member4.hospitals:
            h.surge_beds = 0
        await run.disrupt("all_hospitals_full")
        await run.run()
        blocked = measure(run)
        waiting, stopped = len(run.unresolved), run.waiting_for_operator
        await run.disrupt("restore_beds")
        run.waiting_for_operator = run._idle_reported = False
        await run.run()
        rows.append(dict(seed=seed, case="no_feasible_plan", stopped_for_operator=stopped, kept_open=waiting,
                         delivered_after_operator=len(run.handed_over), **blocked))
        await run.city.close()
    return rows


async def worked_example():
    """Criterion 3: a road closes after the bed was booked, then the hospital loses its beds."""
    for seed in range(FIRST_SEED + 3000, FIRST_SEED + 3200):
        district = generate(seed)
        result, run = await commander(district, schedule(district, EVENT_SETS["road_then_hospital"]))
        kinds = [d for d in run.disruptions if d["affected"]]
        both = set.intersection(*(set(d["affected"]) for d in kinds)) if len(kinds) == 2 else set()
        if both and not result["unresolved"]:
            patient = sorted(both)[0]
            return dict(seed=seed, patient=patient, disruptions=run.disruptions, log=run.log,
                        messages=run.conversation(patient),
                        conversation=run.patient_rows()[0].get("conversation"),
                        handover=run.handed_over[patient], roads=district["roads"],
                        hospitals=run.snapshot()["hospitals"],
                        plans=[p.model_dump(mode="json") for p in run.commander.state.list_plans()
                               if p.patient_id == patient])
    raise RuntimeError("No example found")


async def llm(count):
    """The LLM and the rules direct the same Commander on the same seeds."""
    planner = GuardedPlanner()
    if not await planner.connect():
        raise SystemExit(planner.error + " Start Ollama and pull a model first.")
    rows = []
    for n, seed in enumerate(range(FIRST_SEED + 4000, FIRST_SEED + 4000 + count), 1):
        district, mix, events = scenario(seed)
        for name, brain in (("llm", planner), ("rules", RulePlanner())):
            result, run = await commander(district, events, planner=brain)
            made = [e for e in run.log if e["actor"] == "Commander"]
            llm_made = [e for e in made if e.get("source") == "llm"]
            rows.append(dict(
                seed=seed, events=mix, policy=name, model=planner.model if name == "llm" else "rules",
                decisions=len(made), by_llm=len(llm_made), corrected=sum(bool(e.get("corrected")) for e in made),
                seconds=[e["seconds"] for e in llm_made if e.get("seconds")], **result))
        print(f"  {n}/{count} incidents", flush=True)
    await planner.close()
    table = {}
    for name in ("llm", "rules"):
        part = [r for r in rows if r["policy"] == name]
        seconds = [s for r in part for s in r["seconds"]]
        table[name] = {**total(part), "model": part[0]["model"], "decisions": sum(r["decisions"] for r in part),
                       "by_llm": sum(r["by_llm"] for r in part), "corrected": sum(r["corrected"] for r in part),
                       "seconds_median": rounded(median(seconds)) if seconds else None,
                       "seconds_p95": rounded(p95(seconds)) if seconds else None}
    return dict(info=info(), seeds=[FIRST_SEED + 4000, FIRST_SEED + 4000 + count - 1], table=table, rows=rows,
                paired=paired(rows, "llm", "rules"))


def info():
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "not a git checkout"
    return dict(date=datetime.now().strftime("%Y-%m-%d %H:%M"), commit=commit, python=platform.python_version(),
                machine=platform.platform())


def save(name, data):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")


def save_csv(name, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r if not isinstance(r[k], list)))
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, [*keys, "median_minutes"], extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({**r, "median_minutes": rounded(median(r["minutes"])) if r["minutes"] else None})


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=90, help="incidents in the accuracy experiment")
    parser.add_argument("--llm", type=int, metavar="N", help="only compare the LLM with the rules on N incidents")
    args = parser.parse_args()
    if args.llm:
        result = await llm(args.llm)
        save("llm.json", result)
        save_csv("llm_trials.csv", result["rows"])
    else:
        rows = await accuracy(args.seeds)
        policies = list(dict.fromkeys(r["policy"] for r in rows))
        by_event = {mix: {p: total([r for r in rows if r["policy"] == p and r["events"] == mix])
                          for p in ("revised", "earlier", "nearest, waits for safety", "nearest")}
                    for mix in MIXES if any(r["events"] == mix for r in rows)}
        best = min((r for r in rows if r["policy"] == "revised" and not r["unresolved"]),
                   key=lambda r: (median(r["minutes"]), r["seed"]))
        scale = await scalability(20)
        hard = await robustness(10)
        save("summary.json", dict(
            info=info(), seeds=[FIRST_SEED, FIRST_SEED + args.seeds - 1],
            accuracy={p: total([r for r in rows if r["policy"] == p]) for p in policies}, by_event=by_event,
            paired={p: paired(rows, "revised", p) for p in policies if p != "revised"},
            best={k: best[k] for k in ("seed", "events", "patients", "minutes")},
            failed=[dict(seed=r["seed"], events=r["events"], policy=r["policy"], unresolved=r["unresolved"])
                    for r in rows if r["unresolved"]],
            scalability=[dict(hospitals=h, at_once=n, **total(
                [r for r in scale if r["hospitals"] == h and r["at_once"] == n])) for h in (5, 6) for n in (4, 12)],
            robustness={c: {**total([r for r in hard if r["case"] == c]),
                            **{k: sum(bool(r.get(k)) if k != "kept_open" and k != "delivered_after_operator"
                                      else r.get(k, 0) for r in hard if r["case"] == c)
                               for k in ("refused", "stopped_for_operator", "kept_open", "delivered_after_operator")}}
                        for c in ("agent_silent", "stale_capacity", "late_reply", "no_feasible_plan")}))
        save_csv("accuracy_trials.csv", rows)
        save_csv("scalability_trials.csv", scale)
        save_csv("robustness_trials.csv", hard)
        save("example.json", await worked_example())
    from evaluation.report import write
    write()
    print("Results:", OUT / "RESULTS.md")


if __name__ == "__main__":
    asyncio.run(main())
