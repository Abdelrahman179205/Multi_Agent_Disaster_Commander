# Results

Run 2026-12-20 22:54, commit `bc356c1`, Python 3.13.18. Unseen seeds 40001–40090: 90 incidents, 351 patients per policy. Times are simulated minutes from the report to the confirmed handover. Every policy gets the same map, patients and mid-run events. The planner here is the rule planner, so the run can be repeated exactly. The LLM is compared in section 9.

## 1. Core accuracy

| Policy | Handovers | Unresolved | Incidents fully resolved | Median min | 95th pct min | Patients per simulated hour | Safety rejections | Capacity rejections | Violations executed |
|---|---|---|---|---|---|---|---|---|---|
| Commander, revised | 351 / 351 | 0 | 90 / 90 | 60 | 86 | 3.18 | 461 | 137 | 0 |
| Commander, earlier rules | 286 / 351 | 65 | 70 / 90 | 70 | 104 | 2.39 | 424 | 58 | 0 |
| Nearest ambulance, waits for safety | 351 / 351 | 0 | 90 / 90 | 61 | 91 | 3.04 | – | – | 173 |
| Nearest ambulance | 351 / 351 | 0 | 90 / 90 | 38 | 64 | 4.4 | – | – | 770 |

Rejections are offers or bookings the Commander refused or an agent refused before anything moved. Violations are actions that really happened, found by an independent check of the ground truth: entering a scene that is not safe, arriving at a hospital without a bed, driving on a closed road, or a hospital over capacity.

Nearest ambulance broke rules in practice: 651 entries into a dangerous scene and 119 arrivals without a bed. Waiting for safety removes most unsafe entries (23 left, when a hazard came back), but not the arrivals without a bed (150).

Matched comparison per incident (median minutes of the revised Commander minus the other policy; negative means the Commander was faster):

| Compared with | Incidents both resolved | Commander faster | Equal | Commander slower | Mean change | Median change |
|---|---|---|---|---|---|---|
| without staging | 90 | 83 | 6 | 1 | -8.23 | -7 |
| without total-time ranking | 90 | 51 | 38 | 1 | -5.09 | -2 |
| full replan instead of partial | 89 | 13 | 75 | 1 | -0.48 | 0 |
| without recovery | 70 | 4 | 66 | 0 | -1.01 | 0 |
| Commander, earlier rules | 70 | 68 | 1 | 1 | -10.96 | -11 |
| Nearest ambulance, waits for safety | 90 | 33 | 36 | 21 | -0.84 | 0 |
| Nearest ambulance | 90 | 2 | 0 | 88 | 21.9 | 19.75 |

### By event

| Event | Commander, revised | Commander, earlier rules | Nearest ambulance, waits for safety | Nearest ambulance |
|---|---|---|---|---|
| No change | 34/34 · 58.5 min · 0 viol. | 34/34 · 69.5 min · 0 viol. | 34/34 · 58.5 min · 2 viol. | 34/34 · 37 min · 70 viol. |
| Road closes | 35/35 · 65 min · 0 viol. | 35/35 · 74 min · 0 viol. | 35/35 · 60 min · 3 viol. | 35/35 · 36 min · 66 viol. |
| Hospital loses its beds | 38/38 · 60 min · 0 viol. | 3/38 · 95 min · 0 viol. | 38/38 · 64.5 min · 42 viol. | 38/38 · 46.5 min · 101 viol. |
| Road closes, then hospital loses its beds | 41/41 · 62 min · 0 viol. | 11/41 · 93 min · 0 viol. | 41/41 · 69 min · 30 viol. | 41/41 · 42 min · 94 viol. |
| Ambulance breaks down | 35/35 · 59 min · 0 viol. | 35/35 · 75 min · 0 viol. | 35/35 · 59 min · 3 viol. | 35/35 · 37 min · 67 viol. |
| Hazard returns | 41/41 · 71 min · 0 viol. | 41/41 · 78 min · 0 viol. | 41/41 · 73 min · 31 viol. | 41/41 · 36 min · 100 viol. |
| Second incident | 52/52 · 54 min · 0 viol. | 52/52 · 67.5 min · 0 viol. | 52/52 · 55.5 min · 6 viol. | 52/52 · 35 min · 96 viol. |
| Old bed count | 41/41 · 54 min · 0 viol. | 41/41 · 65 min · 0 viol. | 41/41 · 59 min · 51 viol. | 41/41 · 41 min · 108 viol. |
| Hospital stops answering | 34/34 · 58 min · 0 viol. | 34/34 · 66.5 min · 0 viol. | 34/34 · 56 min · 5 viol. | 34/34 · 38 min · 68 viol. |

Best trial (fully resolved, lowest median, then lowest seed): seed 40030, Old bed count, 3 patients, minutes 34, 37, 41.

Failed trials (any patient unresolved): seed 40007 without recovery (Hospital loses its beds, 3 open); seed 40007 Commander, earlier rules (Hospital loses its beds, 3 open); seed 40008 without recovery (Road closes, then hospital loses its beds, 2 open); seed 40008 Commander, earlier rules (Road closes, then hospital loses its beds, 2 open); seed 40016 without recovery (Hospital loses its beds, 3 open); seed 40016 Commander, earlier rules (Hospital loses its beds, 3 open); seed 40017 without recovery (Road closes, then hospital loses its beds, 4 open); seed 40017 Commander, earlier rules (Road closes, then hospital loses its beds, 4 open); seed 40025 without recovery (Hospital loses its beds, 2 open); seed 40025 Commander, earlier rules (Hospital loses its beds, 2 open); seed 40026 without recovery (Road closes, then hospital loses its beds, 2 open); seed 40026 Commander, earlier rules (Road closes, then hospital loses its beds, 2 open); seed 40034 without recovery (Hospital loses its beds, 4 open); seed 40034 Commander, earlier rules (Hospital loses its beds, 4 open); seed 40035 without recovery (Road closes, then hospital loses its beds, 5 open); seed 40035 Commander, earlier rules (Road closes, then hospital loses its beds, 5 open); seed 40043 without recovery (Hospital loses its beds, 4 open); seed 40043 Commander, earlier rules (Hospital loses its beds, 4 open); seed 40044 without recovery (Road closes, then hospital loses its beds, 3 open); seed 40044 Commander, earlier rules (Road closes, then hospital loses its beds, 3 open); seed 40052 without recovery (Hospital loses its beds, 2 open); seed 40052 Commander, earlier rules (Hospital loses its beds, 2 open); seed 40053 without recovery (Road closes, then hospital loses its beds, 3 open); seed 40053 Commander, earlier rules (Road closes, then hospital loses its beds, 3 open); seed 40061 without recovery (Hospital loses its beds, 4 open); seed 40061 Commander, earlier rules (Hospital loses its beds, 4 open); seed 40062 without recovery (Road closes, then hospital loses its beds, 2 open); seed 40062 Commander, earlier rules (Road closes, then hospital loses its beds, 2 open); seed 40070 without recovery (Hospital loses its beds, 3 open); seed 40070 Commander, earlier rules (Hospital loses its beds, 3 open); seed 40071 full replan instead of partial (Road closes, then hospital loses its beds, 1 open); seed 40071 without recovery (Road closes, then hospital loses its beds, 2 open); seed 40071 Commander, earlier rules (Road closes, then hospital loses its beds, 2 open); seed 40079 without recovery (Hospital loses its beds, 5 open); seed 40079 Commander, earlier rules (Hospital loses its beds, 5 open); seed 40080 without recovery (Road closes, then hospital loses its beds, 3 open); seed 40080 Commander, earlier rules (Road closes, then hospital loses its beds, 3 open); seed 40088 without recovery (Hospital loses its beds, 5 open); seed 40088 Commander, earlier rules (Hospital loses its beds, 5 open); seed 40089 without recovery (Road closes, then hospital loses its beds, 4 open); seed 40089 Commander, earlier rules (Road closes, then hospital loses its beds, 4 open).

## 2. Continuous improvement: what each rule adds

Each row switches off one rule of the revised Commander. Same seeds.

| Policy | Handovers | Median min | 95th pct min | Commitments replaced | Commitments kept | Failed reassignments | Violations |
|---|---|---|---|---|---|---|---|
| revised | 351 / 351 | 60 | 86 | 284 | 360 | 5 | 0 |
| without staging | 351 / 351 | 68 | 97 | 284 | 368 | 5 | 0 |
| without total-time ranking | 351 / 351 | 65 | 95 | 284 | 360 | 5 | 0 |
| full replan instead of partial | 350 / 351 | 61 | 86 | 424 | 216 | 0 | 0 |
| without recovery | 286 / 351 | 60 | 93 | 180 | 216 | 0 | 0 |
| earlier | 286 / 351 | 70 | 104 | 180 | 220 | 0 | 0 |

## 3. Scalability

A sixth hospital is added in `config/dispatch.json` only. Road closes, then hospital loses its beds.

| Hospitals | Patients at once | Handovers | Median min | Patients per simulated hour | Replan time 95th pct (ms) | Duplicate reservations | Violations |
|---|---|---|---|---|---|---|---|
| 5 | 4 | 80 / 80 | 58 | 3.77 | 14.9 | 0 | 0 |
| 5 | 12 | 240 / 240 | 92 | 4.99 | 15.5 | 0 | 0 |
| 6 | 4 | 80 / 80 | 57 | 3.94 | 16.3 | 0 | 0 |
| 6 | 12 | 240 / 240 | 87 | 5.31 | 18.4 | 0 | 0 |

## 4. Robustness and invalid input

| Fault | Cases | Handovers | Timeouts | Capacity rejections | Expired reservations | Failed reassignments | Violations | Notes |
|---|---|---|---|---|---|---|---|---|
| Hospital stops answering | 10 | 39 / 39 | 36 | 12 | 0 | 0 | 0 | planned without it after the reply limit |
| Old bed count | 10 | 39 / 39 | 0 | 8 | 0 | 0 | 0 | the hospital refused, the next offer was booked |
| Late reply for a cancelled bed | 10 | 39 / 39 | 0 | 51 | 31 | 0 | 0 | refused in 10 of 10 |
| No feasible plan (every hospital full) | 10 | 0 / 39 | 0 | 965 | 36 | 0 | 0 | stopped for the operator in 10, 39 patients kept open, 39 delivered after beds reopened |

## 5. Worked example: road closes after booking, then the hospital loses its beds

Seed 43001, patient PAT-001, handover at minute 58.

| Minute | Event | Result | Kept | Replaced | Minutes to new plan | Computing (ms) |
|---|---|---|---|---|---|---|
| 32 | The road between ZONE-D and LOCATION-HOSP-03 is closed. | rerouted | hospital, rescue, vehicle, route | – | 0 | – |
| 35 | HOSP-03 has lost its free beds. | replaced | rescue, vehicle | hospital, route | 0 | 13 |

Messages about this patient:

- min 26 · CMD-01 → RES-01 · request_for_proposals
- min 26 · CMD-01 → RES-02 · request_for_proposals
- min 26 · CMD-01 → RES-03 · request_for_proposals
- min 26 · CMD-01 → RES-04 · request_for_proposals
- min 26 · CMD-01 → RES-05 · request_for_proposals
- min 26 · CMD-01 → RES-06 · request_for_proposals
- min 26 · CMD-01 → AMB-01 · request_for_proposals
- min 26 · CMD-01 → AMB-02 · request_for_proposals
- min 26 · CMD-01 → AMB-03 · request_for_proposals
- min 26 · CMD-01 → AMB-04 · request_for_proposals
- min 26 · CMD-01 → HOSP-01 · request_for_proposals
- min 26 · HOSP-01 → CMD-01 · propose
- min 26 · CMD-01 → HOSP-02 · request_for_proposals
- min 26 · HOSP-02 → CMD-01 · propose
- min 26 · CMD-01 → HOSP-03 · request_for_proposals
- min 26 · HOSP-03 → CMD-01 · propose
- min 26 · CMD-01 → HOSP-04 · request_for_proposals
- min 26 · HOSP-04 → CMD-01 · propose
- min 26 · CMD-01 → HOSP-05 · request_for_proposals
- min 26 · HOSP-05 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → ROAD-01 · request_for_proposals
- min 26 · ROAD-01 → CMD-01 · propose
- min 26 · CMD-01 → HOSP-03 · accept · commit
- min 26 · HOSP-03 → CMD-01 · accept · commit
- min 26 · CMD-01 → RES-01 · accept · commit
- min 26 · RES-01 → CMD-01 · accept · commit
- min 26 · CMD-01 → AMB-01 · accept · commit
- min 26 · AMB-01 → CMD-01 · accept · commit
- min 26 · CMD-01 → ROAD-01 · accept · commit
- min 26 · ROAD-01 → CMD-01 · accept · commit
- min 26 · CMD-01 →  · plan_confirmed · All required commitments accepted
- min 26 · RES-01 → CMD-01 · status_update · rescue_progress
- min 26 · AMB-01 → CMD-01 · status_update · agent_status
- min 28 · RES-01 → CMD-01 · status_update · rescue_progress
- min 35 · HOSP-03 → CMD-01 · status_update · reservation_revoked
- min 35 · CMD-01 →  · replanning_started · HOSP-03 withdrew the bed
- min 35 · CMD-01 → HOSP-01 · request_for_proposals
- min 35 · HOSP-01 → CMD-01 · propose
- min 35 · CMD-01 → HOSP-02 · request_for_proposals
- min 35 · HOSP-02 → CMD-01 · propose
- min 35 · CMD-01 → HOSP-03 · request_for_proposals
- min 35 · HOSP-03 → CMD-01 · propose
- min 35 · CMD-01 → HOSP-04 · request_for_proposals
- min 35 · HOSP-04 → CMD-01 · propose
- min 35 · CMD-01 → HOSP-05 · request_for_proposals
- min 35 · HOSP-05 → CMD-01 · propose
- min 35 · CMD-01 → ROAD-01 · request_for_proposals
- min 35 · ROAD-01 → CMD-01 · propose
- min 35 · CMD-01 → ROAD-01 · request_for_proposals
- min 35 · ROAD-01 → CMD-01 · propose
- min 35 · CMD-01 → ROAD-01 · request_for_proposals
- min 35 · ROAD-01 → CMD-01 · propose
- min 35 · CMD-01 → ROAD-01 · request_for_proposals
- min 35 · ROAD-01 → CMD-01 · propose
- min 35 · CMD-01 → HOSP-05 · accept · commit
- min 35 · HOSP-05 → CMD-01 · accept · commit
- min 35 · CMD-01 → ROAD-01 · accept · commit
- min 35 · ROAD-01 → CMD-01 · accept · commit
- min 35 · CMD-01 → AMB-01 · inform · redirect
- min 35 · AMB-01 → CMD-01 · accept · redirect
- min 35 · CMD-01 → HOSP-03 · inform · release
- min 35 · HOSP-03 → CMD-01 · accept · release
- min 35 · CMD-01 → ROAD-01 · inform · release
- min 35 · ROAD-01 → CMD-01 · accept · release
- min 35 · CMD-01 →  · replanning_completed · Replaced hospital
- min 38 · RES-01 → CMD-01 · status_update · rescue_progress
- min 58 · CMD-01 →  · patient_handover · Hospital and ambulance handover confirmed
- min 58 · CMD-01 → ROAD-01 · inform · release
- min 58 · ROAD-01 → CMD-01 · accept · release
- min 58 · CMD-01 → HOSP-05 · inform · release
- min 58 · HOSP-05 → CMD-01 · accept · release
- min 58 · CMD-01 → AMB-01 · inform · release
- min 58 · AMB-01 → CMD-01 · accept · release
- min 58 · CMD-01 → RES-01 · inform · release
- min 58 · RES-01 → CMD-01 · accept · release
- min 58 · AMB-01 → CMD-01 · status_update · agent_status

## 9. The LLM and the rule planner on the same seeds

Run 2026-12-20 22:58, model `smollm2:0.1b`, seeds 44001–44006.

| Planner | Handovers | Median min | Violations | Decisions | Made by the LLM | Plans corrected by guardrails | Seconds per LLM decision (median / 95th) |
|---|---|---|---|---|---|---|---|
| llm | 22 / 22 | 68 | 0 | 45 | 31 | 9 | 6.5 / 9.5 |
| rules | 22 / 22 | 60 | 0 | 51 | 0 | 0 | – / – |

Per incident the LLM was faster in 0, equal in 0 and slower in 6 (mean change 9.42 min).

This run used a tiny stand-in model to check the wiring on a machine without Ollama. It is not the presented model. Run `python -m evaluation.dispatch_benchmark --llm 6` on a laptop with qwen2.5 installed to replace this section.
