# Multi-Agent Disaster Commander: Final Report

SWE412 Designing Intelligent Agents, Fall 2026, Team 3

| # | Member | Role |
|---|---|---|
| 1 | Abdulrahman Sherif Ellithy | Commander and integration (team leader) |
| 2 | Ahmed Elsayed | Incident & Mitigation agent, final evaluation |
| 3 | Mahmoud Ali | Emergency Vehicle and Road & Traffic agents |
| 4 | Yousef Mohamed Abdelmonem | Hospital agent |
| 5 | Mohamed Negm Eldin | Rescue agent and dashboard |

All measured values in this report come from
[evaluation/results/final/RESULTS.md](../evaluation/results/final/RESULTS.md),
which is generated from the raw files of one run. Section 7 explains how to
reproduce every number.

## 1. Problem

In a disaster, saving one patient needs four independent teams to agree. The
rescue team needs a safe scene, the ambulance needs an open road, and the
hospital needs a free bed. Each team only sees its own part, the teams are
shared between patients, and the situation keeps changing: a gas leak returns,
a road closes, a hospital fills up. A wrong decision costs time or lives, for
example rescuers sent into a gas leak or an ambulance driving to a hospital
with no bed.

**Goal:** independent agents negotiate one safe, feasible plan for each
patient, never execute a plan that breaks a hard rule, choose the fastest
feasible plan, and replan quickly when the world changes.

## 2. Design

### 2.1 Agents

| Agent | Type (course terms) | Owns | Can refuse |
|---|---|---|---|
| Commander (CMD-01) | Utility-based, mediator | Negotiation, constraint check, ranking, commitments, replanning, trace | — |
| Incident & Mitigation (MIT-01) | Model-based reflex | Hazards, mitigation state UNSAFE → MITIGATING → SAFE, safe entry zones | Any commitment (it informs, it is never booked) |
| Rescue (RES-01..06) | Model-based | Extraction teams and progress | Commit when busy, not ready or unsafe |
| Emergency Vehicle (AMB-01..04) | Model-based | Ambulances, missions, movement | Commit when busy or out of service |
| Road & Traffic (ROAD-01) | Model-based | Road graph, routes, closures, reroutes | Route that uses a closed road |
| Hospital (HOSP-01..05) | Model-based | Beds, reservations, revocations, admissions | Commit with no bed or unsuitable priority |

### 2.2 Decision strategy (Contract Net Protocol)

1. **Safety gate.** While the incident zone is not safe, the Commander does not
   ask for offers at all. The Incident & Mitigation agent decides when a zone
   is safe.
2. **Call for proposals.** The Commander asks every rescue team, ambulance,
   the road agent and every hospital for offers (bids) for one patient.
   All messages carry the case ID and one conversation ID.
3. **Build candidate plans.** Every combination of rescue, vehicle, route and
   bed offer.
4. **Hard-constraint filter.** Plans that break a rule are removed *before*
   ranking: unsafe patient location, no bed or unsuitable hospital, route not
   feasible, agent busy or not available, mismatched offers.
5. **Rank by travel time.** Feasible plans are ordered by transport time to the
   hospital, then by total response time; ties prefer the closer ambulance
   (revised rule B, section 5.4).
6. **Commit.** The Commander books the bed first, then the rescue team, the
   ambulance and the route. Each agent re-checks and may refuse. If any
   commitment is refused or times out, all commitments of that plan are rolled
   back, and the next plan is tried. An offer that was refused is not retried
   in the same decision (revised rule A).
7. **Execute and monitor.** Agents report progress and changes as updates.
   An update that invalidates a plan triggers replanning.
8. **Operator takeover.** Replanning returns `manual_required` when a patient
   has progressed beyond automatic recovery (for example, a pending plan or a
   patient already on board without a reachable transfer). The operator sees
   the reason on the dashboard.

### 2.3 Adaptation

| Event | Who reports | What the Commander does |
|---|---|---|
| Gas leak returns | Incident & Mitigation | Withdraws rescue from the zone; waits for SAFE; replans |
| Road closed | Road & Traffic | Detour to the same hospital if one exists (bed retained); otherwise release and replan |
| Hospital loses capacity | Hospital | Revokes held beds; affected plans release all commitments, collect fresh offers and pick a new hospital |
| Agent silent | Router timeout | Marks the commitment failed, quarantines the resource until released, reassigns |
| Stale offer | Agent refuses commit | Rolls back, skips plans using that offer, tries the next one |

## 3. Setup

- Python 3.12, FastAPI, Pydantic, NetworkX, pytest. One process; agents talk
  through the Commander's message router.
- **Map:** the parallel city, 8 zones, 4 ambulance stations, 5 hospitals with
  3, 2, 6, 6 and 7 beds, 34 two-way roads. Road weights are simulated minutes.
- **Teams:** 6 rescue teams, 4 ambulances, 1 road agent, 1 mitigation agent.
- **Incident:** collapsed building with a gas leak in ZONE-A; patients have
  critical, high or medium priority.
- **Simulation clock:** the response advances in rounds. All agents act in
  parallel inside a round, so a round lasts as long as its longest road segment;
  a round with no travel lasts 2 simulated minutes. Response times are in
  simulated minutes; computation times are in milliseconds and are reported
  separately.
- **Agent timeout:** 0.5 s per message in the experiments.
- **Seeds:** a seed fixes the number of patients (3 to 8), their priorities,
  the disruptions (none, road closure, hospital full, gas leak, road closure +
  hospital full, stale capacity, road closure + stale capacity) and the round
  of the first disruption. Seeds 1–10 and 1001–1006 were used while building
  the harness and the revised rules. **All reported results use seeds
  2001–2030, which were not run before the final evaluation.** The scenario of
  every seed is listed in `evaluation/results/final/scenarios.json`.
- **Policies compared on identical seeds:**
  - *Commander (revised rules)*: the current system.
  - *Commander (earlier rules)*: the system before 2026-12-20, without rules A and B.
  - *Nearest-ambulance baseline*: a dispatcher that calls the nearest available
    ambulance, then hospitals in order of map distance from the patient. It
    does not use the offers to choose; an option the agents cannot serve is
    counted as a rejected call and the next option is tried. The same real
    agents still have to accept, so rejected options are never executed.
- **Executed violations** are counted by an independent audit after every
  round, not by the Commander: an ambulance driving to a hospital without an
  authorised bed, rescue activity while the zone is unsafe, travel on a closed
  road, a hospital over capacity, duplicate reservations, and a handover with
  no reservation.

## 4. Results summary

Run of 2026-12-20, commit `c56c3b8`, seeds 2001–2030, 30 incidents and 170
patients per policy. Full tables, every trial and every disruption:
[RESULTS.md](../evaluation/results/final/RESULTS.md).

| Metric | Commander (revised) | Commander (earlier) | Nearest baseline |
|---|---|---|---|
| Confirmed handovers / patients | 170 / 170 | 170 / 170 | 170 / 170 |
| Unresolved patients | 0 | 0 | 0 |
| Median of per-incident median minutes, report to handover | 73.25 | 71.0 | 73.25 |
| Patients served per simulated hour (mean) | 3.12 | 3.13 | 3.11 |
| Dispatcher calls rejected | 0 | 0 | 196 |
| Commitments refused by agents | 5 | 30 | 5 |
| Violations actually executed | 0 | 0 | 0 |
| Failed handovers | 0 | 0 | 0 |
| Replan time, median / 95th percentile (ms) | 23.9 / 31.9 | 27.3 / 34.7 | 27.3 / 34.8 |
| Time to a feasible plan, 95th percentile (s) | 0.080 | 0.080 | 0.080 |

Best trial for every policy: seed 2026 (fully resolved, lowest median minutes;
chosen by that rule). Failed trials: none for any policy.

## 5. Evaluation against the discussion criteria

### 5.1 Core accuracy

All three policies delivered every patient (170 of 170, 0 unresolved) on the
same 30 incidents. **Safety and capacity rejections are separated from
executed violations:** the baseline dispatcher made 196 choices the agents
could not serve (6.5 per incident on average), all of them rejected before
anything moved; the independent audit counted **0 executed violations** for
every policy. The Commander never needed a rejected call because invalid plans
are removed before ranking: in the accuracy runs 1,626 plans were excluded
because a team or ambulance was busy. Capacity is excluded even earlier: a full
hospital bids 0 beds and no candidate plan is built with it (section 5.2).
Safety acts earliest of all: no bids are requested while the scene is unsafe.

On delivery time the revised Commander and the baseline tie (median 73.25 min).
The Commander's advantage here is not speed but that it never sends an
impossible request. Without the safe execution layer, the earlier planning
benchmark (2026-12-01) showed what such a dispatcher chooses: 120 of 140
choices infeasible.

### 5.2 Decision strategy

Three snapshots with the real agents (RESULTS.md section 7):

1. Scene UNSAFE: the Commander requests no bids ("Patient location is not
   cleared for rescue").
2. Scene SAFE, HOSP-01 full: 6 rescue, 4 vehicle, 16 route and 5 bed bids.
   HOSP-01 bids 0 beds, so the 96 candidate plans use only the other four
   hospitals; they are ranked by transport minutes, then total minutes
   (top plan: RES-01, AMB-01, HOSP-02, 4 + 8 min, 18 min total).
3. Bids received, then the gas leak returns: all 96 candidates are rejected as
   `unsafe_patient_location` and none is ranked.

Local agents can refuse a commitment (section 2.1). The Commander commits only
a complete bundle. The operator takes over when replanning reports
`manual_required`.

### 5.3 Dynamic adjustments

Seed 7, four patients. A road on PAT-001's route was closed **after** its bed
at HOSP-02 was reserved; then HOSP-02 lost its capacity.

| Event | Affected patients | New feasible plan after | Commitments released / retained | Fresh offers | Result |
|---|---|---|---|---|---|
| Road closed | 1 | 1 round = 5 simulated min (118 ms computing) | 0 / 4 | 0 | Detour ZONE-B > ZONE-A > ZONE-C > HOSP-02, bed kept |
| Hospital capacity removed | 2 | 1 round = 5 simulated min (160 ms computing) | 8 / 0 | 32 | PAT-001 → HOSP-01, PAT-002 → HOSP-03 |

All disruptions of the accuracy experiment, with the same measures, are listed
in RESULTS.md section 4.

### 5.4 Continuous improvement

Running the system exposed two weaknesses, and we changed two rules on
2026-12-20:

- **Rule A:** when an agent refuses a commitment, the Commander no longer sends
  the same offer again with another ambulance or rescue team in the same
  decision. Before, one stale hospital offer caused up to 24 refusals in one
  decision.
- **Rule B:** when two plans have the same total ETA, prefer the closer
  ambulance.

Matched comparison on the 30 unseen seeds (same agents, clock and seeds):

| Metric | Earlier | Revised | Change |
|---|---|---|---|
| Incidents fully resolved (of 30) | 30 | 30 | 0 |
| Failed handovers | 0 | 0 | 0 |
| Violations executed | 0 | 0 | 0 |
| Commitments refused by agents | 30 | 5 | −83% |
| Commit requests sent | 838 | 813 | −3% |
| Replan time, 95th percentile (ms) | 34.7 | 31.9 | −8% |
| Time to a feasible plan, 95th percentile (s) | 0.080 | 0.080 | 0% |
| Median of per-incident median minutes to handover | 71.0 | 73.25 | +3% |

**Effect.** Rule A did what it was meant to: in the 10 incidents with a stale
offer, refusals fell from 30 to 5 (one per stale offer). Rule B is mixed. Per
incident the revised policy was faster in 15, slower in 10 and equal in 5,
with a mean of 1.58 min faster, but the median across incidents rose from 71.0
to 73.25 min. We keep Rule A. Rule B needs another test on a fresh seed set
before we keep it, and we did not change it after seeing these results, so that
the comparison stays honest.

### 5.5 Comparison with a dated prior run

The prior run is the planning benchmark of 2026-12-01 (commit `4a624b9`,
`evaluation/results/summary.json`): 140 initial trials and 100 disruption
trials with simulated agents and one patient. Its replanning time at the 95th
percentile was 14.45 ms; ours is 31.9 ms. The conditions are **not matched**
(one patient and mock agents then; up to 8 patients and the real agents, with
execution, now), so the difference is not a regression claim. The matched
comparison is section 5.4.

### 5.6 User interaction

The step-by-step dashboard follows one patient from the incident report to the
confirmed handover. It shows the hazard state of each zone (UNSAFE, MITIGATING,
SAFE), the current plan, the agent responsible for each step, the reasons other
plans were rejected, and the patients still waiting and why. The demo path is
on the slides.

### 5.7 System integration and agent communication

One patient (seed 42) traced through every agent: case `CASE-001`, one
conversation ID shared by 17 agents (Commander, 6 rescue teams, 4 ambulances,
the road agent and 5 hospitals). Every travelled segment
(AMB-01 station → ZONE-A 4 min → ZONE-C 5 min → HOSP-02 3 min) exists in the
road graph. The simulation clock gives 36 minutes to handover, and HOSP-02
shows 1 of 2 beds occupied by that patient. **A late reply cannot restore a
cancelled booking:** in 10 of 10 withheld-reply trials, the hospital refused
the late commit ("cannot be re-activated") and its bed count did not change.
The Commander's own state also refuses to re-activate a released commitment.

### 5.8 Scalability

A sixth hospital and two roads were added through configuration only (the
`hospitals=` and `roads=` arguments). The same incidents with a road closure
and a hospital loss were run at 3 and 12 concurrent patients, 10 seeds each:

| Configuration | Patients at once | Delivered | Replan median / p95 (ms) | Duplicate reservations | Patients per simulated hour |
|---|---|---|---|---|---|
| Base, 5 hospitals | 3 | 30/30 | 31.6 / 47.4 | 0 | 3.10 |
| Base, 5 hospitals | 12 | 120/120 | 29.7 / 38.4 | 0 | 3.28 |
| +HOSP-06, +2 roads | 3 | 30/30 | 31.9 / 47.6 | 0 | 3.02 |
| +HOSP-06, +2 roads | 12 | 120/120 | 31.6 / 32.2 | 0 | 3.63 |

Replanning time does not grow with load. There were no duplicate reservations
at either load, and the extra hospital raises throughput at 12 patients from
3.28 to 3.63 patients per simulated hour.

### 5.9 Robustness and invalid input

| Fault (10 trials each) | What happened | Per disrupted case |
|---|---|---|
| Withheld reply: a hospital reserves a bed but its answer arrives after the 0.5 s timeout | Timeout detected 10/10; the commitment is marked failed and the hospital quarantined until released; the patient is reassigned | 1.0 expired reservation, 0.0 failed reassignments |
| Stale capacity: a hospital loses its beds between its offer and the commit | The hospital refuses the commit once; Rule A skips the other plans using that offer; the patient goes to another hospital | 1.0 refusal, 0 dispatches on invalid information, 0.0 failed reassignments |
| No feasible plan: every hospital full | No plan confirmed, no ambulance transport movement, the case stays open with all patients unresolved | 10/10 cases kept open |

## 6. Limitations

- The city, the traffic and the clock are simulated. A round lasts as long as
  its longest road segment; real traffic, driving speed variation and real
  extraction times are not modelled.
- One incident zone per run; all patients share the same scene. The newer
  multi-incident LLM dispatch mode (`/dispatch/`, needs Ollama) is not part of
  these measurements. In that mode the language model only chooses among the
  plans the Commander has already validated.
- All agents run in one process. Timeouts and late replies are produced by
  wrapping a real agent with an injected delay, not by a real network.
- The nearest-ambulance baseline runs on the same safe execution layer, so its
  wrong choices show up as rejected calls, not as executed violations. The
  earlier planning benchmark (2026-12-01) measured what such a dispatcher would
  choose without that protection: 120 of 140 choices were infeasible.
- The prior dated run used mock agents and one patient, so its latencies are
  not matched conditions (section 5.5).

## 7. Reproducing the results

```powershell
python -m pip install -r requirements.txt
python -m evaluation.final_criteria      # raw results, a few minutes
python -m evaluation.report_tables       # RESULTS.md from the raw results
python -m pytest -q                      # 725 tests
```

Raw files: `evaluation/results/final/accuracy_trials.csv` (one row per seed and
policy), `disruption_events.csv` (one row per disruption), `scalability.csv`,
`robustness.csv`, `summary.json` (everything, including run date, commit,
Python version and seeds), `scenarios.json` (scenario of every seed).

## 8. Individual contributions

| Member | Contribution | Main files |
|---|---|---|
| Abdulrahman Sherif Ellithy | Commander: negotiation, candidate generation, constraints, ranking, commitments, bundle rollback, replanning, trace; integration API; command center and city simulators; LLM dispatch mode | `commander/`, `api/`, `simulation/`, `city_ui*/` |
| Ahmed Elsayed | Incident & Mitigation agent: hazard model, UNSAFE → MITIGATING → SAFE, safe zones and entry routes, outbox flushed after Commander operations (deadlock fix), 27 tests; real rescue-agent lifecycle and delivered-plan fix (PR #4); integration of the final branch; final evaluation harness, revised rules A and B, this report and the slides | `agents/incident_mitigation/`, `evaluation/final_criteria.py`, `docs/` |
| Mahmoud Ali | Emergency Vehicle agent (fleet, missions, movement) and Road & Traffic agent (road graph, routes, closures, reroutes, route revisions) | `agents/emergency_vehicle/`, `agents/road_traffic/` |
| Yousef Mohamed Abdelmonem | Hospital agent: bed offers, reservations, revocation on capacity loss, admissions, refusal of stale or re-activated commitments | `agents/hospital/` |
| Mohamed Negm Eldin | Rescue agent (extraction progress, refusals) and the Streamlit dashboard | `agents/rescue/`, `dashboard/` |
