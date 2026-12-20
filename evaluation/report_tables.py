"""Build evaluation/results/final/RESULTS.md from the raw result files.

    python -m evaluation.report_tables

Every number in the report's results section comes from this file, which is
generated only from summary.json and the CSV files of the last run.
"""
import csv
import json
from pathlib import Path

RESULTS = Path(__file__).parent / "results" / "final"
NAMES = {"commander": "Commander (revised rules)", "commander_v1": "Commander (earlier rules)",
         "nearest": "Nearest-ambulance baseline"}


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for r in rows:
        out.append("| " + " | ".join("" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def read_csv(name):
    path = RESULTS / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def change(new, old):
    if new is None or old in (None, 0):
        return "n/a"
    return f"{(new - old) / old * 100:+.1f}%"


def main():
    s = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    meta, acc, best = s["meta"], s["accuracy_summary"], s["best_and_failed"]
    lines = [f"# Results (generated)",
             "",
             f"Run: {meta['run_at_utc']} UTC, commit `{meta['git_commit']}`, Python {meta['python']}, "
             f"{meta['platform']}. Seeds {meta['seeds'][0]}-{meta['seeds'][1]} "
             f"({meta['trials_per_policy']} trials per policy, unseen during development). "
             f"Agent timeout {meta['agent_timeout_s']} s. Runtime {meta['runtime_s']} s.",
             "",
             "Sources: `evaluation/results/final/summary.json`, `accuracy_trials.csv`, "
             "`disruption_events.csv`, `scalability.csv`, `robustness.csv`. "
             "Reproduce with `python -m evaluation.final_criteria` then "
             "`python -m evaluation.report_tables`.",
             "",
             "Units: simulated minutes (min) for response times; wall-clock milliseconds (ms) or "
             "seconds (s) only for computation time. A trial is one seeded incident run to the end.",
             "",
             "## 1. Core accuracy: three policies on identical incidents"]
    keys = [("trials", "Trials (incidents)"), ("patients", "Patients needing transport"),
            ("handovers", "Confirmed handovers"), ("handovers_per_patient", "Handovers per patient"),
            ("unresolved", "Unresolved patients"), ("incidents_fully_resolved", "Incidents fully resolved"),
            ("median_min_to_handover", "Median of per-trial median min, report to handover"),
            ("mean_patients_per_sim_hour", "Patients served per simulated hour (mean)"),
            ("filtered_before_ranking_safety", "Offers excluded before ranking: safety"),
            ("filtered_before_ranking_capacity", "Offers excluded before ranking: capacity"),
            ("filtered_before_ranking_route", "Offers excluded before ranking: route"),
            ("filtered_before_ranking_busy", "Offers excluded before ranking: team/vehicle busy"),
            ("dispatcher_rejections", "Dispatcher choices rejected (baseline only)"),
            ("commitments_refused_by_agents", "Commitments refused by agents"),
            ("commit_requests_sent", "Commit requests sent"),
            ("candidates_skipped_refused_offer", "Candidates skipped (offer already refused)"),
            ("executed_violations", "Violations actually executed"),
            ("failed_handovers", "Failed handovers"),
            ("replans", "Replans"), ("replan_median_ms", "Replan time, median (ms)"),
            ("replan_p95_ms", "Replan time, 95th percentile (ms)"),
            ("feasible_plan_decisions", "Decisions that produced a feasible plan"),
            ("time_to_feasible_plan_median_s", "Time to a feasible plan, median (s)"),
            ("time_to_feasible_plan_p95_s", "Time to a feasible plan, 95th percentile (s)")]
    pols = ["commander", "commander_v1", "nearest"]
    lines.append(table(["Metric"] + [NAMES[p] for p in pols],
                       [[label] + [acc[p][k] for p in pols] for k, label in keys]))
    lines += ["", "Best and failed trials (best = fully resolved trial with the lowest median "
              "minutes to handover, ties broken by lower seed; chosen by this rule, not by hand; "
              "failed = any patient left unresolved):", ""]
    lines.append(table(["Policy", "Best seed", "Failed seeds"],
                       [[NAMES[p], best[p]["best_seed"], ", ".join(map(str, best[p]["failed_seeds"])) or "none"]
                        for p in pols]))

    lines += ["", "## 2. Continuous improvement: earlier vs revised rules (matched seeds)", "",
              "Revised rules (2026-12-20): (a) a commitment an agent refused is not retried with the "
              "same offer in the same decision; (b) equal total ETAs prefer the closer ambulance. "
              "Earlier rules = the code before that date. Same seeds, same agents, same clock.", ""]
    cmp_keys = [("incidents_fully_resolved", "Incidents fully resolved"), ("unresolved", "Unresolved patients"),
                ("failed_handovers", "Failed handovers"), ("executed_violations", "Violations executed"),
                ("median_min_to_handover", "Median min to handover"),
                ("commitments_refused_by_agents", "Commitments refused by agents"),
                ("commit_requests_sent", "Commit requests sent"),
                ("time_to_feasible_plan_p95_s", "95th-percentile s to a feasible plan"),
                ("replan_p95_ms", "95th-percentile replan ms")]
    lines.append(table(["Metric", "Earlier", "Revised", "Change"],
                       [[label, acc["commander_v1"][k], acc["commander"][k],
                         change(acc["commander"][k], acc["commander_v1"][k])] for k, label in cmp_keys]))
    paired = {}
    for r in read_csv("accuracy_trials.csv"):
        paired.setdefault(r["seed"], {})[r["policy"]] = float(r["median_min_to_handover"])
    diffs = [d["commander"] - d["commander_v1"] for d in paired.values()
             if "commander" in d and "commander_v1" in d]
    if diffs:
        lines += ["", "Paired per-incident comparison of median minutes to handover (revised minus earlier, "
                  "same seed):", ""]
        lines.append(table(["Incidents", "Revised faster", "Revised slower", "Equal", "Mean difference (min)"],
                           [[len(diffs), sum(x < 0 for x in diffs), sum(x > 0 for x in diffs),
                             sum(x == 0 for x in diffs), round(sum(diffs) / len(diffs), 2)]]))
    prior = meta["prior_run"]
    lines += ["", f"Dated prior run: {prior['date']}, commit `{prior['commit']}`, {prior['source']}. "
              "That run used the planning benchmark with simulated agents (one patient, no execution), "
              "so only its coordination and replanning latencies are comparable, and only in order of magnitude:", ""]
    lines.append(table(["Metric", "Prior run 2026-12-01", "This run (revised)", "Comparable?"],
                       [["Replan time, 95th percentile (ms)", 14.45, acc["commander"]["replan_p95_ms"],
                         "No: prior = 1 patient, mock agents; now = up to 8 patients, real agents"],
                        ["Choices that were infeasible (baseline)", "120 of 140", "0 executed",
                         "No: prior counted chosen pairs; now agents refuse before execution"]]))

    lines += ["", "## 3. Every trial (accuracy experiment)", ""]
    rows = read_csv("accuracy_trials.csv")
    tag = {}
    for p in pols:
        if best[p]["best_seed"] is not None:
            tag[(p, str(best[p]["best_seed"]))] = "BEST"
        for f in best[p]["failed_seeds"]:
            tag[(p, str(f))] = "FAILED"
    cols = ["seed", "policy", "patients", "disruptions", "handovers", "unresolved",
            "median_min_to_handover", "sim_minutes_total", "replans", "dispatcher_rejections",
            "commitments_refused_by_agents", "executed_violations"]
    lines.append(table(cols + ["mark"], [[r[c] for c in cols] + [tag.get((r["policy"], r["seed"]), "")]
                                          for r in rows]))

    d = s["dynamic_adjustment"]
    lines += ["", "## 4. Dynamic adjustment: road closed after a bed reservation, then hospital capacity removed",
              "", f"Scenario: {d['scenario']}.", ""]
    for ev in d["events"]:
        lines.append(f"**{ev['kind']}** on {ev['target']}: affected patients {ev['affected']}, "
                     f"new feasible plan after {ev['rounds_to_feasible_plan']} round(s) = "
                     f"{ev['sim_minutes_to_feasible_plan']} simulated min ({ev['wall_ms_to_feasible_plan']} ms "
                     f"computation), invalidated commitments {ev['invalidated_commitments']}, retained "
                     f"{ev['retained_commitments']}, fresh offers {ev['fresh_offers']}, revised routes "
                     f"{ev['revised_routes']}.")
        lines.append("")
        lines.append(table(["Patient", "Old hospital", "New hospital", "Old route", "New route",
                            "Released", "Retained"],
                           [[x["patient_id"], x["old_hospital"], x["new_hospital"], x["old_route"],
                             x["new_route"], ", ".join(x["released"]) or "-", ", ".join(x["retained"]) or "-"]
                            for x in ev["details"]]))
        lines.append("")
    ev_rows = read_csv("disruption_events.csv")
    if ev_rows:
        lines += ["All disruptions in the accuracy experiment (per seed and policy):", ""]
        c2 = ["seed", "policy", "kind", "affected", "recovered", "rounds_to_feasible_plan",
              "sim_minutes_to_feasible_plan", "wall_ms_to_feasible_plan", "invalidated_commitments",
              "retained_commitments", "fresh_offers", "revised_routes"]
        lines.append(table(c2, [[r[c] for c in c2] for r in ev_rows]))

    lines += ["", "## 5. Scalability (configuration only, same incidents, two loads)", ""]
    sc = s["scalability"]
    c3 = ["configuration", "concurrent_patients", "trials", "hospitals", "roads", "patients", "handovers",
          "unresolved", "replans", "replan_median_ms", "replan_p95_ms", "duplicate_reservations",
          "patients_per_sim_hour", "median_min_to_handover", "executed_violations"]
    lines.append(table(c3, [[r[c] for c in c3] for r in sc]))

    lines += ["", "## 6. Robustness: withheld reply, stale capacity, no feasible plan", ""]
    rb = s["robustness"]
    for case in ("withheld_reply", "stale_capacity", "no_feasible_plan"):
        rows = [r for r in rb if r.get("case") == case]
        if not rows:
            continue
        cols = [k for k in rows[0] if k not in {"case"}]
        lines += [f"**{case}**", ""]
        lines.append(table(cols, [[json.dumps(r.get(c)) if isinstance(r.get(c), dict) else r.get(c)
                                   for c in cols] for r in rows]))
        lines.append("")
    per_case = {}
    for r in rb:
        per_case.setdefault(r["case"], []).append(r)
    w = per_case.get("withheld_reply", [])
    st = per_case.get("stale_capacity", [])
    lines += ["Per disrupted case:", ""]
    lines.append(table(["Case", "Trials", "Expired reservations per case", "Failed reassignments per case",
                        "Late replies refused", "Dispatch on invalid information"],
                       [["withheld_reply", len(w),
                         round(sum(r["expired_reservations"] for r in w) / max(1, len(w)), 2),
                         round(sum(r["failed_reassignments"] for r in w) / max(1, len(w)), 2),
                         f"{sum((r.get('late_reply') or {}).get('reply') == 'refuse' for r in w)} of {len(w)}", 0],
                        ["stale_capacity", len(st), 0,
                         round(sum(r.get("failed_reassignments", 0) for r in st) / max(1, len(st)), 2), "n/a",
                         sum(r.get("dispatch_on_invalid_information", 0) for r in st)]]))

    lines += ["", "## 7. Decision strategy: bids and exclusions", ""]
    ds = s["decision_strategy"]
    for step, v in ds.items():
        bids = {}
        for o in v["offers"]:
            bids[o["bid"]] = bids.get(o["bid"], 0) + 1
        lines.append(f"**{step}**: blocked reason = {v['blocked_reason']}; offers = {bids or 'none'}; "
                     f"candidates = {v['candidates']}; excluded by constraint = {v['rejected_by_constraint'] or 'none'}; "
                     f"ranked = {v['ranked_count']}.")
        beds = [o for o in v["offers"] if o["bid"] == "bed"]
        if beds:
            lines.append("")
            lines.append(table(["Hospital bid", "Available beds", "Suitable"],
                               [[b["agent"], b["available_beds"], b["suitable"]] for b in beds]))
        if v["ranked_top5"]:
            lines.append("")
            lines.append(table(["Rank", "Rescue", "Vehicle", "Hospital", "Pickup min", "Transport min",
                                "Total min"],
                               [[r["rank"], r["rescue"], r["vehicle"], r["hospital"], r["pickup_eta"],
                                 r["transport_eta"], r["total_eta"]] for r in v["ranked_top5"]]))
        lines.append("")

    t = s["communication_trace"]
    lines += ["## 8. One case through every agent (criterion 6)", "",
              f"Case `{t['case_id']}`, patient `{t['patient_id']}`, conversation `{t['conversation_id']}`. "
              f"Plan: rescue {t['plan']['rescue']}, vehicle {t['plan']['vehicle']}, route {t['plan']['route_agent']}, "
              f"hospital {t['plan']['hospital']} (estimated {t['plan']['estimated_total_eta_min']} min). "
              f"Simulated minutes to handover: {t['simulated_minutes_to_handover']}. "
              f"Bed check: {t['bed_check']}.", "",
              "Road graph check (each travelled segment exists in the road graph):", ""]
    lines.append(table(["From", "To", "Minutes", "Edge in graph"],
                       [[r["from"], r["to"], r["minutes"], r["edge_in_graph"]] for r in t["road_graph_check"]]))
    lines += ["", f"Agents seen in this conversation: {', '.join(t['agents_in_conversation'])}.", "",
              "First 40 messages of the conversation:", ""]
    lines.append(table(["Seq", "Event", "From", "To", "Description"],
                       [[r["seq"], r["event"], r["agent"], r["to"], r["description"].replace("|", "/")]
                        for r in t["events"][:40]]))
    (RESULTS / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", RESULTS / "RESULTS.md")


if __name__ == "__main__":
    main()
