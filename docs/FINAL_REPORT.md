# Multi-Agent Disaster Commander: Final Report

SWE412 Designing Intelligent Agents, Fall 2026, Team 3.
Instructor: Prof. Walaa Hassan Elashmawi.

| # | Member | Role |
|---|---|---|
| 1 | Abdulrahman Sherif Ellithy (leader) | Commander, integration, LLM dispatch |
| 2 | Yousef Mohamed Abdelmonem | Hospital agent |
| 3 | Mohamed Negm Eldin | Rescue agent, dashboard |
| 4 | Ahmed Elsayed | Incident & Mitigation agent, final evaluation |
| 5 | Mahmoud Ali | Emergency Vehicle and Road & Traffic agents |

## Summary

A building collapses. Patients need to be extracted, driven to a hospital and
handed over. A Commander agent coordinates five kinds of local agents through
the Contract Net Protocol. A local language model (qwen2.5 via Ollama) writes
a plan before anything moves and chooses between the safe offers. The local
agents keep the authority to refuse. During the run, roads close, hospitals
lose beds, ambulances break down and agents stop answering. The Commander
repairs only the broken part of the plan.

On 90 unseen incidents (351 patients), the revised Commander confirmed 351
handovers with 0 executed violations and a median of 60 simulated minutes from
report to handover. The nearest-ambulance baseline that also waits for safety
had the same median time (61 min), but executed 173 violations, mostly
ambulances arriving at hospitals without a bed. The earlier version of our own
Commander left 65 patients unresolved on the same seeds.

## 1. Design

### 1.1 Agents

| Agent | Instances | Internal model | Can refuse when |
|---|---|---|---|
| Commander | CMD-01 | Plans, commitments, ledgers, trace | – (decides) |
| Incident & Mitigation | MIT-01 | Hazard state UNSAFE → MITIGATING → SAFE, safe zones, entry route | Scene is not safe |
| Rescue | RES-01…06 | Team position, extraction progress | Scene unsafe, team busy, no route |
| Emergency Vehicle | AMB-01…04 | Position, phase, mission, custody | Out of service, busy |
| Road & Traffic | ROAD-01 | Road graph, closures, route revisions | No drivable route |
| Hospital | HOSP-01…05 | Beds by priority, reservations, surge capacity | No suitable bed |

The Commander is a utility-based agent (utility = 1 / (1 + total minutes))
with a deliberative LLM layer. The local agents are model-based agents with
goals. They are deterministic, so the model can never invent a resource.

### 1.2 Decision strategy (Contract Net Protocol)

1. **Call for proposals** to all rescue teams, ambulances, the road agent and
   all hospitals at the same time, under one `case_id` and `conversation_id`.
2. **Propose or refuse.** Each agent answers from its own state.
3. **Hard constraints first.** Unsafe scenes, full hospitals, busy units and
   closed roads are excluded before anything is ranked
   (`commander/constraints.py`).
4. **Ranking.** The remaining bundles are ranked by total minutes to
   handover, including time still needed for extraction
   (`ResponseRanker`).
5. **Choice.** The LLM chooses among up to five safe options within five
   minutes of the best, and writes why (`commander/llm_dispatch.py`).
6. **Commit.** Accept is sent to all four parts (hospital, rescue,
   ambulance, route). If any refuses, the others are released and the next
   bundle is tried (`commander/commitments.py`). Rule A: a refused offer is
   not asked again.
7. **Second round.** If no hospital has a normal bed for a critical or
   high-priority patient, the Commander sends a counter-offer to open a surge
   bed. This makes the negotiation multi-stage.

### 1.3 Planning and reasoning (the LLM layer)

Before the first dispatch, the model receives the incident, hazards, patients
with triage, units and hospitals, and its memory of the last three runs. It
returns JSON in this order: assessment, reasoning, risks, crew, patient
order, number of ambulances to stage, steps, backup hospital, what to do if
it fails. The reasoning fields come before the decision fields, so the model
reasons first.

Guardrails (`guard_plan`) correct only broken fields: triage order, unknown
crew or hospital, invalid steps. The page marks each corrected field. If the
model is offline, slow or chooses an option that was not offered, the rule
planner decides, and the page says so.

This is the agentic loop from Lecture 2: observe (agent reports), plan (LLM),
act (negotiate and commit), reflect (memory of the run).

### 1.4 Adaptation during the run

A SimPy clock runs every unit as its own process, in simulated minutes.
`monitor()` checks every confirmed booking against the agents after each step.
When something breaks, `PlanRepair` (`commander/repair.py`) renegotiates only
the broken role in the same conversation, books the replacement first, then
releases the old commitment. An ambulance that already has the patient keeps
custody and is redirected. Cancelled commitments stay as tombstones, so a late
reply cannot restore them. When no plan is feasible, the case stays open and
the operator is asked.

## 2. Setup

| Item | Value |
|---|---|
| Language | Python 3.12+ (results below: 3.13) |
| Clock | SimPy 4.1, simulated minutes |
| LLM | qwen2.5 via Ollama (largest installed; 1.5b on 8 GB laptops), temperature 0.2, JSON schema |
| Map | District graph with 5 hospitals, 4 ambulances, 6 rescue teams, 2 engine and 2 technical crews |
| Events | road closed, hospital full, road then hospital, ambulance failed, hazard returns, second incident, stale bed count, hospital silent |
| Seeds | 0–40000 used during development; reported results use 40001+ |
| Agent reply limit | 1 s wall clock |
| Tests | 700+ automated tests (`Run_Tests.bat`) |

Reproduce: `python -m evaluation.dispatch_benchmark` (90 incidents,
about 15 minutes) and `python -m evaluation.dispatch_benchmark --llm 6`.
All numbers below come from `evaluation/results/dispatch/` (run
2026-12-20 22:54) unless a different source is named.

## 3. Results against the criteria

### 3.1 Core accuracy

Same 90 incidents, same map, patients, service times and events for every
policy. Source: `summary.json`, `accuracy_trials.csv`.

| Policy | Handovers | Unresolved | Incidents fully resolved | Median min | 95th pct min | Patients / sim. hour | Violations executed |
|---|---|---|---|---|---|---|---|
| Commander, revised | 351 / 351 | 0 | 90 / 90 | 60 | 86 | 3.18 | **0** |
| Commander, earlier rules | 286 / 351 | 65 | 70 / 90 | 70 | 104 | 2.39 | 0 |
| Nearest ambulance, waits for safety | 351 / 351 | 0 | 90 / 90 | 61 | 91 | 3.04 | 173 |
| Nearest ambulance | 351 / 351 | 0 | 90 / 90 | 38 | 64 | 4.40 | 770 |

Rejections are kept separate from violations. The revised Commander rejected
461 offers for safety and 137 for capacity before anything moved. Violations
are actions that really happened, found by an independent ground-truth check.
Plain nearest dispatch is faster because it drives into 651 unsafe scenes and
arrives 119 times at hospitals with no bed. Waiting for safety removes most
unsafe entries, but 150 arrivals without a bed remain.

Per incident, against nearest-with-safety: the Commander was faster in 33,
equal in 36 and slower in 21 (median change 0 min). It reaches the same speed
without a single executed violation.

### 3.2 Decision strategy

Section 5 of `RESULTS.md` lists every bid in the worked example: six rescue
offers with extraction times (10–15 min), four ambulance offers, five
hospital offers with free beds, and 20 route offers (one per ambulance and
hospital pair). In the repair round at minute 35, HOSP-03 still answers but
with 0 free beds, so the capacity check removes it before ranking; HOSP-05 is
chosen among the remaining four by total minutes to handover. Scene safety
and capacity remove invalid offers before travel time ranks the rest. Local agents refuse what they cannot do. The Commander
commits only complete four-part bundles. The operator takes over when no
feasible plan exists.

### 3.3 Dynamic adjustment: road closure after booking, then hospital loss

Seed 43001, patient PAT-001. Source: `example.json`.

| Minute | Event | Result | Kept | Replaced | Computing |
|---|---|---|---|---|---|
| 26 | Bundle confirmed: HOSP-03, RES-01, AMB-01, route | confirmed | – | – | – |
| 32 | Road ZONE-D – HOSP-03 closed | rerouted | hospital, rescue, vehicle, route | – | – |
| 35 | HOSP-03 loses its free beds | replaced | rescue, vehicle | hospital, route | 13 ms |
| 58 | Handover at HOSP-05 | delivered | – | – | – |

At minute 35 the Commander asked all hospitals again in the same
conversation, booked HOSP-05 and a new route, redirected AMB-01, and only
then released HOSP-03 and the old route. The new feasible plan existed in
0 simulated minutes and 13 ms of computing. Two commitments were invalidated
(hospital and route); two were kept.

Over all 90 incidents, the revised Commander replaced 284 commitments and kept
360. The 95th percentile time to a new plan was 15.1 ms of computing and 0
simulated minutes.

### 3.4 Continuous improvement: earlier and revised policies

Same unseen seeds. Each row switches off one change.

| Policy | Handovers | Median min | 95th pct min | Replaced | Kept | Violations |
|---|---|---|---|---|---|---|
| Revised | 351 / 351 | 60 | 86 | 284 | 360 | 0 |
| without staging | 351 / 351 | 68 | 97 | 284 | 368 | 0 |
| without total-time ranking | 351 / 351 | 65 | 95 | 284 | 360 | 0 |
| full replan instead of partial | 350 / 351 | 61 | 86 | 424 | 216 | 0 |
| without recovery | 286 / 351 | 60 | 93 | 180 | 216 | 0 |
| Earlier (all off) | 286 / 351 | 70 | 104 | 180 | 220 | 0 |

What each change does:

- **Recovery** resolves the 65 patients that the earlier rules left open
  after a hospital lost its beds.
- **Staging** (sending free ambulances toward the scene while extraction is
  still running) saves a median of 7 minutes per incident; faster in 83 of 90.
- **Total-time ranking** (counting remaining extraction time) saves a median
  of 2 minutes; faster in 51 of 90.
- **Partial repair** keeps 144 more commitments than a full replan, and one
  patient that a full replan lost is delivered.

**Earlier against revised, metric by metric** (same seeds, n = 90 incidents,
351 patients, run 2026-12-20 22:54):

| Metric | Unit | Earlier | Revised | Change |
|---|---|---|---|---|
| Incidents fully resolved | incidents | 70 | 90 | +28.6% |
| Unresolved patients (failed handovers) | patients | 65 | 0 | −100% |
| Violations executed | count | 0 | 0 | none |
| Median report to handover | simulated min | 70 | 60 | −14.3% |
| 95th percentile report to handover | simulated min | 104 | 86 | −17.3% |
| Patients served | per simulated hour | 2.39 | 3.18 | +33.1% |
| Bookings recovered during the run | count | 55 | 126 | +129% |
| 95th percentile time to a new feasible plan | ms computing / sim. min | no replan | 15.1 / 0 | – |

**Comparison with a dated prior run.** Ahmed's criteria run of 20 Dec 2026
(`evaluation/results/final/RESULTS.md`, seeds 2001–2030, step-by-step mode,
no mid-run hospital loss) reported 170/170 handovers, 0 violations and a
median of 73.25 min for the Commander with Rules A and B. Rule A cut refused
commitments from 30 to 5 (–83%). Rule B changed the median from 71.0 to
73.25 min (+3.2%), so we report its effect as mixed and do not use it in the
LLM mode. The conditions are not identical (different seeds and mode), so we
use that run as a dated reference and the matched comparison above for
claims.

**Best and failed trials** are chosen by a fixed rule. Best = revised-policy
trial with every patient resolved and the lowest median (seed 40030: 34, 37,
41 min). Failed = any patient unresolved: 20 trials for the earlier rules and
20 for "without recovery" (all with hospital loss), 1 for full replan
(seed 40071), none for the revised Commander. The full list is in
`RESULTS.md`.

### 3.5 User interaction

The dispatch page (`/dispatch/`) follows a patient from report to handover.
It shows the hazard, the current plan and its reasoning, which agent holds
each part, every rejection with its reason, the full message conversation,
and any task waiting for the operator.

### 3.6 System integration and agent communication

Every message carries `case_id` and `conversation_id`, and the trace records
the simulated minute. The worked example's message list shows offers,
refusals, accepts, redirect and releases in one conversation, matched to the
road graph and the bed counts. Late replies for cancelled bookings were
refused in 10 of 10 trials (section 3.8).

### 3.7 Scalability

A sixth hospital is added only in `config/dispatch.json`. Road closes, then
hospital loses its beds; 20 seeds per row.

| Hospitals | Patients at once | Handovers | Median min | Patients / sim. hour | Replan 95th pct (ms) | Duplicate reservations |
|---|---|---|---|---|---|---|
| 5 | 4 | 80 / 80 | 58 | 3.77 | 14.9 | 0 |
| 5 | 12 | 240 / 240 | 92 | 4.99 | 15.5 | 0 |
| 6 | 4 | 80 / 80 | 57 | 3.94 | 16.3 | 0 |
| 6 | 12 | 240 / 240 | 87 | 5.31 | 18.4 | 0 |

### 3.8 Robustness and invalid input

| Fault (10 cases each, 39 patients) | Handovers | Timeouts | Expired reservations | Failed reassignments | Violations | Outcome |
|---|---|---|---|---|---|---|
| Hospital stops answering | 39 | 36 | 0 | 0 | 0 | Planned without it after the reply limit |
| Stale bed count | 39 | 0 | 0 | 0 | 0 | Hospital refused, next offer booked |
| Late reply for a cancelled bed | 39 | 0 | 31 | 0 | 0 | Refused in 10 of 10 |
| No feasible plan (every hospital full) | 0 → 39 | 0 | 36 | 0 | 0 | Stopped for the operator in 10 of 10; nothing dispatched; all 39 delivered after beds reopened |

Per disrupted case: 3.6 timeouts per case when a hospital is silent,
3.1 expired reservations per case in the late-reply test, 3.6 in the
no-feasible-plan test, and 0 failed reassignments in every fault. In the
main run, 161 bookings were hit by an event: 62 reservations expired
(0.39 per affected booking) and 5 first reassignments failed (0.03), each
repaired later, so no patient was left open.

### 3.9 The LLM against the rule planner

See section 9 of `evaluation/results/dispatch/RESULTS.md`. Safety comes from
the agents, so both planners have 0 violations. The LLM adds written plans,
reasons and flexibility. It costs seconds per decision on a laptop CPU, and
the simulated clock waits for it.

## 4. Limitations

- A small local model sometimes writes plans that the guardrails must
  correct. This is shown on screen.
- LLM decisions take seconds on a CPU. The main tables use the rule planner
  so that every number can be reproduced exactly; the LLM is compared
  separately.
- One process with a simulated clock. Messages, timeouts and ledgers behave
  like a network, but the agents do not run on separate machines.
- The map is a simplified district, not real traffic data.
- In "Hazard returns", the Commander is about 12 min slower than with no event (71 vs 58.5),
  because it waits for the scene to be safe again. That is intended.

## 5. Individual contributions

| Member | Contribution | Main files |
|---|---|---|
| Abdulrahman Sherif Ellithy | Commander: negotiation, candidates, constraints, ranking, commitment bundles and rollback, replanning, trace; integration API; city simulators; LLM dispatch | `commander/`, `api/`, `simulation/`, `city_ui*/` |
| Ahmed Elsayed | Incident & Mitigation agent (hazard model, safe zones, entry routes); rescue lifecycle fix; final criteria evaluation; Rules A and B | `agents/incident_mitigation/`, `evaluation/final_criteria.py` |
| Mahmoud Ali | Emergency Vehicle agent (fleet, missions, movement, redirect) and Road & Traffic agent (graph, closures, reroutes, route revisions) | `agents/emergency_vehicle/`, `agents/road_traffic/` |
| Yousef Mohamed Abdelmonem | Hospital agent: bed offers by priority, reservations, revocation on capacity loss, surge counter-offer, admissions, refusal of stale commitments | `agents/hospital/` |
| Mohamed Negm Eldin | Rescue agent (extraction progress, refusals) and the Streamlit dashboard | `agents/rescue/`, `dashboard/` |
