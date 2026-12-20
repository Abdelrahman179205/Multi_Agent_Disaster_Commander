"""Write results/dispatch/RESULTS.md from the raw result files. Every number comes from them."""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "results" / "dispatch"
NAMES = {
    "revised": "Commander, revised", "earlier": "Commander, earlier rules",
    "nearest, waits for safety": "Nearest ambulance, waits for safety", "nearest": "Nearest ambulance",
}
EVENTS = {
    "none": "No change", "road_closed": "Road closes", "hospital_full": "Hospital loses its beds",
    "road_then_hospital": "Road closes, then hospital loses its beds", "ambulance_failed": "Ambulance breaks down",
    "hazard_returns": "Hazard returns", "new_incident": "Second incident", "stale_capacity": "Old bed count",
    "agent_silent": "Hospital stops answering",
}


def load(name):
    path = OUT / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def cell(value, suffix=""):
    return "–" if value is None else f"{value:g}{suffix}" if isinstance(value, (int, float)) else str(value)


def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)



def change_rows(before, after):
    """Earlier and revised values with units and the change between them."""
    def ch(x, y):
        if x is None or y is None:
            return "–"
        if x == 0:
            return "no change" if y == 0 else f"+{y}"
        return f"{(y - x) / x * 100:+.1f}%"
    spec = [("Incidents fully resolved", "incidents", "fully_resolved"),
            ("Confirmed handovers", "patients", "handovers"),
            ("Unresolved patients (failed handovers)", "patients", "unresolved"),
            ("Violations executed", "count", "violations"),
            ("Median report to handover", "simulated min", "median_minutes"),
            ("95th percentile report to handover", "simulated min", "p95_minutes"),
            ("Patients served", "per simulated hour", "patients_per_hour"),
            ("Bookings affected by events", "count", "affected"),
            ("Bookings recovered in the run", "count", "recovered"),
            ("95th percentile time to a new feasible plan", "ms computing", "replan_ms_p95"),
            ("95th percentile time to a new feasible plan", "simulated min", "replan_minutes_p95")]
    rows = []
    for name, unit, key in spec:
        x, y = before.get(key), after.get(key)
        rows.append([name, unit, "no replan" if x is None and key.startswith("replan") else cell(x),
                     cell(y), ch(x, y) if not key.startswith("replan") else "–"])
    return rows

def write():
    s, ex, llm = load("summary.json"), load("example.json"), load("llm.json")
    out = ["# Results", ""]
    if s:
        a = s["accuracy"]
        out += [
            f"Run {s['info']['date']}, commit `{s['info']['commit']}`, Python {s['info']['python']}. "
            f"Unseen seeds {s['seeds'][0]}–{s['seeds'][1]}: {a['revised']['incidents']} incidents, "
            f"{a['revised']['patients']} patients per policy. Times are simulated minutes from the report to the "
            "confirmed handover. Every policy gets the same map, patients and mid-run events. The planner here is "
            "the rule planner, so the run can be repeated exactly. The LLM is compared in section 9.", "",
            "## 1. Core accuracy", "",
            table(["Policy", "Handovers", "Unresolved", "Incidents fully resolved", "Median min", "95th pct min",
                   "Patients per simulated hour", "Safety rejections", "Capacity rejections", "Violations executed"],
                  [[NAMES[p], f"{a[p]['handovers']} / {a[p]['patients']}", a[p]["unresolved"],
                    f"{a[p]['fully_resolved']} / {a[p]['incidents']}", a[p]["median_minutes"], a[p]["p95_minutes"],
                    a[p]["patients_per_hour"], a[p].get("safety_rejections"), a[p].get("capacity_rejections"),
                    a[p]["violations"]] for p in NAMES]), "",
            "Rejections are offers or bookings the Commander refused or an agent refused before anything moved. "
            "Violations are actions that really happened, found by an independent check of the ground truth: "
            "entering a scene that is not safe, arriving at a hospital without a bed, driving on a closed road, "
            "or a hospital over capacity.", "",
            "Nearest ambulance broke rules in practice: "
            f"{a['nearest']['unsafe_entries']} entries into a dangerous scene and {a['nearest']['turned_away']} "
            "arrivals without a bed. Waiting for safety removes most unsafe entries "
            f"({a['nearest, waits for safety']['unsafe_entries']} left, when a hazard came back), but not the arrivals "
            f"without a bed ({a['nearest, waits for safety']['turned_away']}).", "",
            "Matched comparison per incident (median minutes of the revised Commander minus the other policy; "
            "negative means the Commander was faster):", "",
            table(["Compared with", "Incidents both resolved", "Commander faster", "Equal", "Commander slower",
                   "Mean change", "Median change"],
                  [[NAMES.get(p, p), d["incidents"], d["faster"], d["equal"], d["slower"], d["mean_change"],
                    d["median_change"]] for p, d in s["paired"].items()]), "",
            "### By event", "",
            table(["Event", *[NAMES[p] for p in NAMES]],
                  [[EVENTS[m], *[f"{r[p]['handovers']}/{r[p]['patients']} · {cell(r[p]['median_minutes'])} min · "
                                 f"{r[p]['violations']} viol." for p in NAMES]] for m, r in s["by_event"].items()]),
            "", f"Best trial (fully resolved, lowest median, then lowest seed): seed {s['best']['seed']}, "
                f"{EVENTS[s['best']['events']]}, {s['best']['patients']} patients, minutes "
                f"{', '.join(cell(m) for m in s['best']['minutes'])}.", "",
            "Failed trials (any patient unresolved): " + (
                "; ".join(f"seed {f['seed']} {NAMES.get(f['policy'], f['policy'])} ({EVENTS[f['events']]}, "
                          f"{f['unresolved']} open)" for f in s["failed"]) or "none") + ".", "",
            "## 2. Continuous improvement: what each rule adds", "",
            "Each row switches off one rule of the revised Commander. Same seeds.", "",
            table(["Policy", "Handovers", "Median min", "95th pct min", "Commitments replaced",
                   "Commitments kept", "Failed reassignments", "Violations"],
                  [[p, f"{a[p]['handovers']} / {a[p]['patients']}", a[p]["median_minutes"], a[p]["p95_minutes"],
                    a[p]["replaced"], a[p]["kept"], a[p]["failed_reassignments"], a[p]["violations"]]
                   for p in a if p not in ("nearest", "nearest, waits for safety")]), "",
            "### Earlier against revised policy, metric by metric", "",
            f"Matched: same unseen seeds {s['seeds'][0]}–{s['seeds'][1]}, n = {a['revised']['incidents']} incidents, "
            f"{a['revised']['patients']} patients per policy, run {s['info']['date']}. The earlier policy is the "
            "Commander before staging, total-time ranking and in-run recovery were added.", "",
            table(["Metric", "Unit", "Earlier", "Revised", "Change"], change_rows(a["earlier"], a["revised"])), "",
            "## 3. Scalability", "",
            "A sixth hospital is added in `config/dispatch.json` only. Road closes, then hospital loses its beds.", "",
            table(["Hospitals", "Patients at once", "Handovers", "Median min", "Patients per simulated hour",
                   "Replan time 95th pct (ms)", "Duplicate reservations", "Violations"],
                  [[r["hospitals"], r["at_once"], f"{r['handovers']} / {r['patients']}", r["median_minutes"],
                    r["patients_per_hour"], r["replan_ms_p95"], r["duplicates"], r["violations"]]
                   for r in s["scalability"]]), "",
            "## 4. Robustness and invalid input", "",
        ]
        r = s["robustness"]
        out += [
            table(["Fault", "Cases", "Handovers", "Timeouts", "Capacity rejections", "Expired reservations",
                   "Failed reassignments", "Violations", "Notes"], [
                ["Hospital stops answering", r["agent_silent"]["incidents"],
                 f"{r['agent_silent']['handovers']} / {r['agent_silent']['patients']}", r["agent_silent"]["timeouts"],
                 r["agent_silent"]["capacity_rejections"], r["agent_silent"]["expired"],
                 r["agent_silent"]["failed_reassignments"], r["agent_silent"]["violations"],
                 "planned without it after the reply limit"],
                ["Old bed count", r["stale_capacity"]["incidents"],
                 f"{r['stale_capacity']['handovers']} / {r['stale_capacity']['patients']}", r["stale_capacity"]["timeouts"],
                 r["stale_capacity"]["capacity_rejections"], r["stale_capacity"]["expired"],
                 r["stale_capacity"]["failed_reassignments"], r["stale_capacity"]["violations"],
                 "the hospital refused, the next offer was booked"],
                ["Late reply for a cancelled bed", r["late_reply"]["incidents"],
                 f"{r['late_reply']['handovers']} / {r['late_reply']['patients']}", r["late_reply"]["timeouts"],
                 r["late_reply"]["capacity_rejections"], r["late_reply"]["expired"],
                 r["late_reply"]["failed_reassignments"], r["late_reply"]["violations"],
                 f"refused in {r['late_reply']['refused']} of {r['late_reply']['incidents']}"],
                ["No feasible plan (every hospital full)", r["no_feasible_plan"]["incidents"],
                 f"{r['no_feasible_plan']['handovers']} / {r['no_feasible_plan']['patients']}",
                 r["no_feasible_plan"]["timeouts"], r["no_feasible_plan"]["capacity_rejections"],
                 r["no_feasible_plan"]["expired"], r["no_feasible_plan"]["failed_reassignments"],
                 r["no_feasible_plan"]["violations"],
                 f"stopped for the operator in {r['no_feasible_plan']['stopped_for_operator']}, "
                 f"{r['no_feasible_plan']['kept_open']} patients kept open, "
                 f"{r['no_feasible_plan']['delivered_after_operator']} delivered after beds reopened"]]), "",
            "Per disrupted case (one case = one incident with a fault):", "",
            table(["Fault", "Expired reservations per case", "Failed reassignments per case", "Timeouts per case"],
                  [[name, cell(round(r[k]["expired"] / r[k]["incidents"], 2)),
                    cell(round(r[k]["failed_reassignments"] / r[k]["incidents"], 2)),
                    cell(round(r[k]["timeouts"] / r[k]["incidents"], 2))]
                   for k, name in (("agent_silent", "Hospital stops answering"), ("stale_capacity", "Old bed count"),
                                   ("late_reply", "Late reply for a cancelled bed"),
                                   ("no_feasible_plan", "No feasible plan"))]), "",
            f"Main run, revised Commander: {a['revised']['affected']} bookings were hit by an event; "
            f"{a['revised']['expired']} reservations expired and {a['revised']['failed_reassignments']} first "
            "reassignments failed and were repaired later "
            f"({a['revised']['expired'] / a['revised']['affected']:.2f} and "
            f"{a['revised']['failed_reassignments'] / a['revised']['affected']:.2f} per affected booking).", "",
        ]
    if ex:
        out += ["## 5. Worked example: road closes after booking, then the hospital loses its beds", "",
                f"Seed {ex['seed']}, patient {ex['patient']}, handover at minute {cell(ex['handover'])}.", ""]
        rows = []
        for d in ex["disruptions"]:
            for o in d["outcomes"]:
                if o["patient"] == ex["patient"]:
                    rows.append([d["minute"], d["text"], o["status"], ", ".join(o["retained"]) or "–",
                                 ", ".join(o["replaced"]) or "–", cell(o["minutes"]),
                                 cell(round(o["milliseconds"], 1) if o["milliseconds"] else None)])
        out += [table(["Minute", "Event", "Result", "Kept", "Replaced", "Minutes to new plan", "Computing (ms)"],
                      rows), ""]
        # Every bid, grouped by negotiation round, so offers can be traced to the decision.
        bids = [m for m in ex["messages"] if m["act"] in ("propose", "refuse")]
        rounds = sorted({m["minute"] for m in bids})
        for minute in rounds:
            here = [m for m in bids if m["minute"] == minute]
            out += [f"Bids received at minute {cell(minute)} (conversation `{here[0]['conversation']}`):", ""]
            rows = []
            for kind, label in (("RES", "Rescue"), ("AMB", "Ambulance"), ("HOSP", "Hospital")):
                for m in here:
                    if m["sender"].startswith(kind):
                        detail = (f"ready in {cell(m['eta'])} min" if kind == "RES" and m.get("eta") is not None
                                  else f"{m['beds']} free beds" if m.get("beds") is not None
                                  else f"free at {m['location']}" if m.get("location") else "")
                        rows.append([label, m["sender"], m["act"], detail or "–",
                                     "yes" if m.get("usable") else "no", m.get("reason") or "–"])
            routes = [m for m in here if m["sender"].startswith("ROAD")]
            if routes:
                rows.append(["Route", "ROAD-01", f"{sum(m['act'] == 'propose' for m in routes)} propose, "
                             f"{sum(m['act'] == 'refuse' for m in routes)} refuse",
                             "one route per ambulance and hospital pair", "–", "–"])
            out += [table(["Role", "Agent", "Reply", "Offer", "Usable", "Reason"], rows), ""]
        out += ["Commitments, redirects and releases:", ""]
        for m in ex["messages"]:
            if m["act"] in ("propose", "refuse", "request_for_proposals"):
                continue
            out.append(f"- min {cell(m['minute'])} · {m['sender']} → {m['receiver'] or ''} · {m['act']}"
                       + (f" · {m['action']}" if m.get("action") else "")
                       + (f" · {m['reason']}" if m.get("reason") else ""))
        out.append("")
    if llm:
        t = llm["table"]
        out += ["## 9. The LLM and the rule planner on the same seeds", "",
                f"Run {llm['info']['date']}, model `{t['llm']['model']}`, seeds {llm['seeds'][0]}–{llm['seeds'][1]}.",
                "", table(["Planner", "Handovers", "Median min", "Violations", "Decisions", "Made by the LLM",
                           "Plans corrected by guardrails", "Seconds per LLM decision (median / 95th)"],
                          [[n, f"{t[n]['handovers']} / {t[n]['patients']}", t[n]["median_minutes"], t[n]["violations"],
                            t[n]["decisions"], t[n]["by_llm"], t[n]["corrected"],
                            f"{cell(t[n]['seconds_median'])} / {cell(t[n]['seconds_p95'])}"] for n in t]), "",
                f"Per incident the LLM was faster in {llm['paired']['faster']}, equal in {llm['paired']['equal']} "
                f"and slower in {llm['paired']['slower']} (mean change {cell(llm['paired']['mean_change'])} min).", ""]
        if not str(t["llm"]["model"]).startswith("qwen"):
            out += ["This run used a tiny stand-in model to check the wiring on a machine without Ollama. "
                    "It is not the presented model. Run `python -m evaluation.dispatch_benchmark --llm 6` "
                    "on a laptop with qwen2.5 installed to replace this section.", ""]
    (OUT / "RESULTS.md").write_text("\n".join(out), encoding="utf-8")


if __name__ == "__main__":
    write()
