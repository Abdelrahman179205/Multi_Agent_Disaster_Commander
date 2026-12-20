# Results (generated)

Run: 2026-12-20T18:20:12+00:00 UTC, commit `c56c3b8`, Python 3.12.10, Windows-11-10.0.26300-SP0. Seeds 2001-2030 (30 trials per policy, unseen during development). Agent timeout 0.5 s. Runtime 423.2 s.

Sources: `evaluation/results/final/summary.json`, `accuracy_trials.csv`, `disruption_events.csv`, `scalability.csv`, `robustness.csv`. Reproduce with `python -m evaluation.final_criteria` then `python -m evaluation.report_tables`.

Units: simulated minutes (min) for response times; wall-clock milliseconds (ms) or seconds (s) only for computation time. A trial is one seeded incident run to the end.

## 1. Core accuracy: three policies on identical incidents
| Metric | Commander (revised rules) | Commander (earlier rules) | Nearest-ambulance baseline |
|---|---|---|---|
| Trials (incidents) | 30 | 30 | 30 |
| Patients needing transport | 170 | 170 | 170 |
| Confirmed handovers | 170 | 170 | 170 |
| Handovers per patient | 1.0 | 1.0 | 1.0 |
| Unresolved patients | 0 | 0 | 0 |
| Incidents fully resolved | 30 | 30 | 30 |
| Median of per-trial median min, report to handover | 73.25 | 71.0 | 73.25 |
| Patients served per simulated hour (mean) | 3.115 | 3.127 | 3.111 |
| Offers excluded before ranking: safety | 0 | 0 | 0 |
| Offers excluded before ranking: capacity | 0 | 0 | 0 |
| Offers excluded before ranking: route | 0 | 0 | 0 |
| Offers excluded before ranking: team/vehicle busy | 1626 | 1616 | 1644 |
| Dispatcher choices rejected (baseline only) | 0 | 0 | 196 |
| Commitments refused by agents | 5 | 30 | 5 |
| Commit requests sent | 813 | 838 | 813 |
| Candidates skipped (offer already refused) | 55 | 0 | 0 |
| Violations actually executed | 0 | 0 | 0 |
| Failed handovers | 0 | 0 | 0 |
| Replans | 32 | 32 | 37 |
| Replan time, median (ms) | 23.9 | 27.25 | 27.28 |
| Replan time, 95th percentile (ms) | 31.86 | 34.73 | 34.8 |
| Decisions that produced a feasible plan | 202 | 202 | 202 |
| Time to a feasible plan, median (s) | 0.0328 | 0.0319 | 0.0327 |
| Time to a feasible plan, 95th percentile (s) | 0.0802 | 0.0801 | 0.0803 |

Best and failed trials (best = fully resolved trial with the lowest median minutes to handover, ties broken by lower seed; chosen by this rule, not by hand; failed = any patient left unresolved):

| Policy | Best seed | Failed seeds |
|---|---|---|
| Commander (revised rules) | 2026 | none |
| Commander (earlier rules) | 2026 | none |
| Nearest-ambulance baseline | 2026 | none |

## 2. Continuous improvement: earlier vs revised rules (matched seeds)

Revised rules (2026-12-20): (a) a commitment an agent refused is not retried with the same offer in the same decision; (b) equal total ETAs prefer the closer ambulance. Earlier rules = the code before that date. Same seeds, same agents, same clock.

| Metric | Earlier | Revised | Change |
|---|---|---|---|
| Incidents fully resolved | 30 | 30 | +0.0% |
| Unresolved patients | 0 | 0 | n/a |
| Failed handovers | 0 | 0 | n/a |
| Violations executed | 0 | 0 | n/a |
| Median min to handover | 71.0 | 73.25 | +3.2% |
| Commitments refused by agents | 30 | 5 | -83.3% |
| Commit requests sent | 838 | 813 | -3.0% |
| 95th-percentile s to a feasible plan | 0.0801 | 0.0802 | +0.1% |
| 95th-percentile replan ms | 34.73 | 31.86 | -8.3% |

Paired per-incident comparison of median minutes to handover (revised minus earlier, same seed):

| Incidents | Revised faster | Revised slower | Equal | Mean difference (min) |
|---|---|---|---|---|
| 30 | 15 | 10 | 5 | -1.58 |

Dated prior run: 2026-12-01, commit `4a624b9`, evaluation/results/summary.json (python -m evaluation.benchmark). That run used the planning benchmark with simulated agents (one patient, no execution), so only its coordination and replanning latencies are comparable, and only in order of magnitude:

| Metric | Prior run 2026-12-01 | This run (revised) | Comparable? |
|---|---|---|---|
| Replan time, 95th percentile (ms) | 14.45 | 31.86 | No: prior = 1 patient, mock agents; now = up to 8 patients, real agents |
| Choices that were infeasible (baseline) | 120 of 140 | 0 executed | No: prior counted chosen pairs; now agents refuse before execution |

## 3. Every trial (accuracy experiment)

| seed | policy | patients | disruptions | handovers | unresolved | median_min_to_handover | sim_minutes_total | replans | dispatcher_rejections | commitments_refused_by_agents | executed_violations | mark |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2001 | commander | 7 | none | 7 | 0 | 68.0 | 122.0 | 0 | 0 | 0 | 0 |  |
| 2001 | commander_v1 | 7 | none | 7 | 0 | 67.0 | 115.0 | 0 | 0 | 0 | 0 |  |
| 2001 | nearest | 7 | none | 7 | 0 | 68.0 | 122.0 | 0 | 7 | 0 | 0 |  |
| 2002 | commander | 8 | close_road+hospital_full | 8 | 0 | 96.5 | 139.0 | 2 | 0 | 0 | 0 |  |
| 2002 | commander_v1 | 8 | close_road+hospital_full | 8 | 0 | 107.5 | 155.0 | 2 | 0 | 0 | 0 |  |
| 2002 | nearest | 8 | close_road+hospital_full | 8 | 0 | 96.5 | 139.0 | 2 | 13 | 0 | 0 |  |
| 2003 | commander | 3 | close_road | 3 | 0 | 56.0 | 67.0 | 0 | 0 | 0 | 0 |  |
| 2003 | commander_v1 | 3 | close_road | 3 | 0 | 62.0 | 64.0 | 0 | 0 | 0 | 0 |  |
| 2003 | nearest | 3 | close_road | 3 | 0 | 56.0 | 67.0 | 0 | 1 | 0 | 0 |  |
| 2004 | commander | 7 | close_road+hospital_full | 7 | 0 | 88.0 | 123.0 | 2 | 0 | 0 | 0 |  |
| 2004 | commander_v1 | 7 | close_road+hospital_full | 7 | 0 | 94.0 | 140.0 | 2 | 0 | 0 | 0 |  |
| 2004 | nearest | 7 | close_road+hospital_full | 7 | 0 | 88.0 | 123.0 | 2 | 11 | 0 | 0 |  |
| 2005 | commander | 6 | gas_leak | 6 | 0 | 72.5 | 111.0 | 0 | 0 | 0 | 0 |  |
| 2005 | commander_v1 | 6 | gas_leak | 6 | 0 | 72.5 | 123.0 | 0 | 0 | 0 | 0 |  |
| 2005 | nearest | 6 | gas_leak | 6 | 0 | 72.5 | 111.0 | 0 | 5 | 0 | 0 |  |
| 2006 | commander | 7 | stale_capacity | 7 | 0 | 114.0 | 164.0 | 2 | 0 | 1 | 0 |  |
| 2006 | commander_v1 | 7 | stale_capacity | 7 | 0 | 120.0 | 159.0 | 2 | 0 | 6 | 0 |  |
| 2006 | nearest | 7 | stale_capacity | 7 | 0 | 114.0 | 164.0 | 3 | 13 | 1 | 0 |  |
| 2007 | commander | 4 | stale_capacity | 4 | 0 | 62.0 | 67.0 | 0 | 0 | 0 | 0 |  |
| 2007 | commander_v1 | 4 | stale_capacity | 4 | 0 | 62.0 | 66.0 | 0 | 0 | 0 | 0 |  |
| 2007 | nearest | 4 | stale_capacity | 4 | 0 | 62.0 | 67.0 | 0 | 2 | 0 | 0 |  |
| 2008 | commander | 4 | close_road+stale_capacity | 4 | 0 | 67.0 | 77.0 | 0 | 0 | 0 | 0 |  |
| 2008 | commander_v1 | 4 | close_road+stale_capacity | 4 | 0 | 69.5 | 77.0 | 0 | 0 | 0 | 0 |  |
| 2008 | nearest | 4 | close_road+stale_capacity | 4 | 0 | 67.0 | 77.0 | 0 | 2 | 0 | 0 |  |
| 2009 | commander | 5 | none | 5 | 0 | 66.0 | 94.0 | 0 | 0 | 0 | 0 |  |
| 2009 | commander_v1 | 5 | none | 5 | 0 | 62.0 | 93.0 | 0 | 0 | 0 | 0 |  |
| 2009 | nearest | 5 | none | 5 | 0 | 66.0 | 94.0 | 0 | 3 | 0 | 0 |  |
| 2010 | commander | 4 | close_road+hospital_full | 4 | 0 | 76.5 | 82.0 | 2 | 0 | 0 | 0 |  |
| 2010 | commander_v1 | 4 | close_road+hospital_full | 4 | 0 | 77.5 | 83.0 | 2 | 0 | 0 | 0 |  |
| 2010 | nearest | 4 | close_road+hospital_full | 4 | 0 | 76.5 | 82.0 | 2 | 5 | 0 | 0 |  |
| 2011 | commander | 7 | stale_capacity | 7 | 0 | 114.0 | 164.0 | 2 | 0 | 1 | 0 |  |
| 2011 | commander_v1 | 7 | stale_capacity | 7 | 0 | 120.0 | 159.0 | 2 | 0 | 6 | 0 |  |
| 2011 | nearest | 7 | stale_capacity | 7 | 0 | 114.0 | 164.0 | 3 | 13 | 1 | 0 |  |
| 2012 | commander | 3 | hospital_full | 3 | 0 | 61.0 | 61.0 | 2 | 0 | 0 | 0 |  |
| 2012 | commander_v1 | 3 | hospital_full | 3 | 0 | 61.0 | 61.0 | 2 | 0 | 0 | 0 |  |
| 2012 | nearest | 3 | hospital_full | 3 | 0 | 61.0 | 61.0 | 2 | 3 | 0 | 0 |  |
| 2013 | commander | 6 | gas_leak | 6 | 0 | 74.0 | 124.0 | 1 | 0 | 0 | 0 |  |
| 2013 | commander_v1 | 6 | gas_leak | 6 | 0 | 70.0 | 113.0 | 1 | 0 | 0 | 0 |  |
| 2013 | nearest | 6 | gas_leak | 6 | 0 | 74.0 | 124.0 | 1 | 5 | 0 | 0 |  |
| 2014 | commander | 5 | gas_leak | 5 | 0 | 74.0 | 102.0 | 1 | 0 | 0 | 0 |  |
| 2014 | commander_v1 | 5 | gas_leak | 5 | 0 | 70.0 | 101.0 | 1 | 0 | 0 | 0 |  |
| 2014 | nearest | 5 | gas_leak | 5 | 0 | 74.0 | 102.0 | 1 | 3 | 0 | 0 |  |
| 2015 | commander | 8 | none | 8 | 0 | 86.0 | 122.0 | 0 | 0 | 0 | 0 |  |
| 2015 | commander_v1 | 8 | none | 8 | 0 | 85.0 | 127.0 | 0 | 0 | 0 | 0 |  |
| 2015 | nearest | 8 | none | 8 | 0 | 86.0 | 122.0 | 0 | 9 | 0 | 0 |  |
| 2016 | commander | 8 | none | 8 | 0 | 86.0 | 122.0 | 0 | 0 | 0 | 0 |  |
| 2016 | commander_v1 | 8 | none | 8 | 0 | 85.0 | 127.0 | 0 | 0 | 0 | 0 |  |
| 2016 | nearest | 8 | none | 8 | 0 | 86.0 | 122.0 | 0 | 9 | 0 | 0 |  |
| 2017 | commander | 4 | close_road | 4 | 0 | 66.0 | 69.0 | 0 | 0 | 0 | 0 |  |
| 2017 | commander_v1 | 4 | close_road | 4 | 0 | 66.0 | 69.0 | 0 | 0 | 0 | 0 |  |
| 2017 | nearest | 4 | close_road | 4 | 0 | 66.0 | 69.0 | 0 | 2 | 0 | 0 |  |
| 2018 | commander | 7 | none | 7 | 0 | 68.0 | 122.0 | 0 | 0 | 0 | 0 |  |
| 2018 | commander_v1 | 7 | none | 7 | 0 | 67.0 | 115.0 | 0 | 0 | 0 | 0 |  |
| 2018 | nearest | 7 | none | 7 | 0 | 68.0 | 122.0 | 0 | 7 | 0 | 0 |  |
| 2019 | commander | 4 | stale_capacity | 4 | 0 | 62.0 | 67.0 | 0 | 0 | 0 | 0 |  |
| 2019 | commander_v1 | 4 | stale_capacity | 4 | 0 | 62.0 | 66.0 | 0 | 0 | 0 | 0 |  |
| 2019 | nearest | 4 | stale_capacity | 4 | 0 | 62.0 | 67.0 | 0 | 2 | 0 | 0 |  |
| 2020 | commander | 7 | gas_leak | 7 | 0 | 80.0 | 128.0 | 3 | 0 | 0 | 0 |  |
| 2020 | commander_v1 | 7 | gas_leak | 7 | 0 | 81.0 | 129.0 | 3 | 0 | 0 | 0 |  |
| 2020 | nearest | 7 | gas_leak | 7 | 0 | 80.0 | 128.0 | 3 | 8 | 0 | 0 |  |
| 2021 | commander | 6 | gas_leak | 6 | 0 | 74.0 | 124.0 | 1 | 0 | 0 | 0 |  |
| 2021 | commander_v1 | 6 | gas_leak | 6 | 0 | 70.0 | 113.0 | 1 | 0 | 0 | 0 |  |
| 2021 | nearest | 6 | gas_leak | 6 | 0 | 74.0 | 124.0 | 1 | 5 | 0 | 0 |  |
| 2022 | commander | 7 | close_road+stale_capacity | 7 | 0 | 121.0 | 169.0 | 2 | 0 | 1 | 0 |  |
| 2022 | commander_v1 | 7 | close_road+stale_capacity | 7 | 0 | 127.0 | 178.0 | 2 | 0 | 6 | 0 |  |
| 2022 | nearest | 7 | close_road+stale_capacity | 7 | 0 | 121.0 | 169.0 | 3 | 13 | 1 | 0 |  |
| 2023 | commander | 6 | hospital_full | 6 | 0 | 70.0 | 109.0 | 2 | 0 | 0 | 0 |  |
| 2023 | commander_v1 | 6 | hospital_full | 6 | 0 | 76.5 | 113.0 | 2 | 0 | 0 | 0 |  |
| 2023 | nearest | 6 | hospital_full | 6 | 0 | 70.0 | 109.0 | 2 | 9 | 0 | 0 |  |
| 2024 | commander | 6 | gas_leak | 6 | 0 | 69.5 | 121.0 | 1 | 0 | 0 | 0 |  |
| 2024 | commander_v1 | 6 | gas_leak | 6 | 0 | 71.0 | 114.0 | 1 | 0 | 0 | 0 |  |
| 2024 | nearest | 6 | gas_leak | 6 | 0 | 69.5 | 121.0 | 1 | 5 | 0 | 0 |  |
| 2025 | commander | 7 | gas_leak | 7 | 0 | 80.0 | 128.0 | 3 | 0 | 0 | 0 |  |
| 2025 | commander_v1 | 7 | gas_leak | 7 | 0 | 81.0 | 129.0 | 3 | 0 | 0 | 0 |  |
| 2025 | nearest | 7 | gas_leak | 7 | 0 | 80.0 | 128.0 | 3 | 8 | 0 | 0 |  |
| 2026 | commander | 3 | stale_capacity | 3 | 0 | 55.0 | 59.0 | 0 | 0 | 0 | 0 | BEST |
| 2026 | commander_v1 | 3 | stale_capacity | 3 | 0 | 54.0 | 54.0 | 0 | 0 | 0 | 0 | BEST |
| 2026 | nearest | 3 | stale_capacity | 3 | 0 | 55.0 | 59.0 | 0 | 1 | 0 | 0 | BEST |
| 2027 | commander | 3 | stale_capacity | 3 | 0 | 55.0 | 59.0 | 0 | 0 | 0 | 0 |  |
| 2027 | commander_v1 | 3 | stale_capacity | 3 | 0 | 54.0 | 54.0 | 0 | 0 | 0 | 0 |  |
| 2027 | nearest | 3 | stale_capacity | 3 | 0 | 55.0 | 59.0 | 0 | 1 | 0 | 0 |  |
| 2028 | commander | 5 | hospital_full | 5 | 0 | 69.0 | 111.0 | 2 | 0 | 0 | 0 |  |
| 2028 | commander_v1 | 5 | hospital_full | 5 | 0 | 71.0 | 113.0 | 2 | 0 | 0 | 0 |  |
| 2028 | nearest | 5 | hospital_full | 5 | 0 | 69.0 | 111.0 | 2 | 7 | 0 | 0 |  |
| 2029 | commander | 8 | close_road+stale_capacity | 8 | 0 | 121.0 | 194.0 | 2 | 0 | 1 | 0 |  |
| 2029 | commander_v1 | 8 | close_road+stale_capacity | 8 | 0 | 129.0 | 197.0 | 2 | 0 | 6 | 0 |  |
| 2029 | nearest | 8 | close_road+stale_capacity | 8 | 0 | 121.0 | 194.0 | 3 | 15 | 1 | 0 |  |
| 2030 | commander | 5 | stale_capacity | 5 | 0 | 104.0 | 115.0 | 2 | 0 | 1 | 0 |  |
| 2030 | commander_v1 | 5 | stale_capacity | 5 | 0 | 109.0 | 116.0 | 2 | 0 | 6 | 0 |  |
| 2030 | nearest | 5 | stale_capacity | 5 | 0 | 103.0 | 121.0 | 3 | 9 | 1 | 0 |  |

## 4. Dynamic adjustment: road closed after a bed reservation, then hospital capacity removed

Scenario: seed 7: 4 patients (C/H/M/M), disruptions=close_road+hospital_full from round 5.

**close_road** on PAT-001: affected patients 1, new feasible plan after 1 round(s) = 5.0 simulated min (117.51 ms computation), invalidated commitments 0, retained 4, fresh offers 0, revised routes 1.

| Patient | Old hospital | New hospital | Old route | New route | Released | Retained |
|---|---|---|---|---|---|---|
| PAT-001 | HOSP-02 | HOSP-02 | STATION-AMB-01 > ZONE-A > ZONE-C > LOCATION-HOSP-02 | ZONE-B > ZONE-A > ZONE-C > LOCATION-HOSP-02 | - | hospital:HOSP-02, rescue:RES-01, emergency_vehicle:AMB-01, road_traffic:ROAD-01 |

**hospital_full** on PAT-001: affected patients 2, new feasible plan after 1 round(s) = 5.0 simulated min (159.97 ms computation), invalidated commitments 8, retained 0, fresh offers 32, revised routes 2.

| Patient | Old hospital | New hospital | Old route | New route | Released | Retained |
|---|---|---|---|---|---|---|
| PAT-001 | HOSP-02 | HOSP-01 | ZONE-B > ZONE-A > ZONE-C > LOCATION-HOSP-02 | ZONE-B > ZONE-A > ZONE-C > LOCATION-HOSP-01 | hospital:HOSP-02, rescue:RES-01, emergency_vehicle:AMB-01, road_traffic:ROAD-01 | - |
| PAT-002 | HOSP-02 | HOSP-03 | ZONE-A > ZONE-C > LOCATION-HOSP-02 | ZONE-A > ZONE-C > LOCATION-HOSP-02 > ZONE-D > ZONE-F > LOCATION-HOSP-03 | hospital:HOSP-02, rescue:RES-02, emergency_vehicle:AMB-03, road_traffic:ROAD-01 | - |

All disruptions in the accuracy experiment (per seed and policy):

| seed | policy | kind | affected | recovered | rounds_to_feasible_plan | sim_minutes_to_feasible_plan | wall_ms_to_feasible_plan | invalidated_commitments | retained_commitments | fresh_offers | revised_routes |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2002 | commander | close_road | 1 | True | 1 | 5.0 | 141.19 | 0 | 4 | 0 | 1 |
| 2002 | commander | hospital_full | 2 | True | 1 | 5.0 | 194.57 | 8 | 0 | 32 | 2 |
| 2002 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 140.2 | 0 | 4 | 0 | 1 |
| 2002 | commander_v1 | hospital_full | 2 | True | 1 | 5.0 | 204.82 | 8 | 0 | 32 | 2 |
| 2002 | nearest | close_road | 1 | True | 1 | 5.0 | 146.65 | 0 | 4 | 0 | 1 |
| 2002 | nearest | hospital_full | 2 | True | 1 | 5.0 | 199.89 | 8 | 0 | 32 | 2 |
| 2003 | commander | close_road | 1 | True | 1 | 5.0 | 88.56 | 0 | 4 | 0 | 1 |
| 2003 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 88.31 | 0 | 4 | 0 | 1 |
| 2003 | nearest | close_road | 1 | True | 1 | 5.0 | 95.46 | 0 | 4 | 0 | 1 |
| 2004 | commander | close_road | 1 | True | 1 | 3.0 | 137.04 | 0 | 4 | 0 | 1 |
| 2004 | commander | hospital_full | 2 | True | 1 | 2.0 | 187.94 | 8 | 0 | 29 | 2 |
| 2004 | commander_v1 | close_road | 1 | True | 1 | 3.0 | 139.19 | 0 | 4 | 0 | 1 |
| 2004 | commander_v1 | hospital_full | 2 | True | 1 | 2.0 | 196.68 | 8 | 0 | 27 | 2 |
| 2004 | nearest | close_road | 1 | True | 1 | 3.0 | 139.22 | 0 | 4 | 0 | 1 |
| 2004 | nearest | hospital_full | 2 | True | 1 | 2.0 | 189.03 | 8 | 0 | 29 | 2 |
| 2005 | commander | gas_leak | 4 | True | 3 | 6.0 | 162.82 | 0 | 16 | 0 | 0 |
| 2005 | commander_v1 | gas_leak | 4 | True | 3 | 6.0 | 161.85 | 0 | 16 | 0 | 0 |
| 2005 | nearest | gas_leak | 4 | True | 3 | 6.0 | 160.6 | 0 | 16 | 0 | 0 |
| 2008 | commander | close_road | 1 | True | 1 | 5.0 | 117.02 | 0 | 4 | 0 | 1 |
| 2008 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 125.55 | 0 | 4 | 0 | 1 |
| 2008 | nearest | close_road | 1 | True | 1 | 5.0 | 117.63 | 0 | 4 | 0 | 1 |
| 2010 | commander | close_road | 1 | True | 1 | 5.0 | 118.52 | 0 | 4 | 0 | 1 |
| 2010 | commander | hospital_full | 2 | True | 1 | 3.0 | 164.73 | 8 | 0 | 29 | 2 |
| 2010 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 116.36 | 0 | 4 | 0 | 1 |
| 2010 | commander_v1 | hospital_full | 2 | True | 1 | 3.0 | 163.79 | 8 | 0 | 29 | 2 |
| 2010 | nearest | close_road | 1 | True | 1 | 5.0 | 125.57 | 0 | 4 | 0 | 1 |
| 2010 | nearest | hospital_full | 2 | True | 1 | 3.0 | 165.37 | 8 | 0 | 29 | 2 |
| 2012 | commander | hospital_full | 2 | True | 1 | 2.0 | 159.08 | 8 | 0 | 42 | 2 |
| 2012 | commander_v1 | hospital_full | 2 | True | 1 | 2.0 | 159.43 | 8 | 0 | 42 | 2 |
| 2012 | nearest | hospital_full | 2 | True | 1 | 2.0 | 159.36 | 8 | 0 | 42 | 2 |
| 2013 | commander | gas_leak | 4 | True | 4 | 9.0 | 277.87 | 4 | 12 | 17 | 1 |
| 2013 | commander_v1 | gas_leak | 4 | True | 4 | 11.0 | 300.94 | 4 | 12 | 17 | 1 |
| 2013 | nearest | gas_leak | 4 | True | 4 | 9.0 | 287.43 | 4 | 12 | 17 | 1 |
| 2014 | commander | gas_leak | 4 | True | 4 | 9.0 | 260.33 | 4 | 12 | 17 | 1 |
| 2014 | commander_v1 | gas_leak | 4 | True | 4 | 11.0 | 268.44 | 4 | 12 | 17 | 1 |
| 2014 | nearest | gas_leak | 4 | True | 4 | 9.0 | 271.7 | 4 | 12 | 17 | 1 |
| 2017 | commander | close_road | 1 | True | 1 | 5.0 | 108.93 | 0 | 4 | 0 | 1 |
| 2017 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 109.36 | 0 | 4 | 0 | 1 |
| 2017 | nearest | close_road | 1 | True | 1 | 5.0 | 110.09 | 0 | 4 | 0 | 1 |
| 2020 | commander | gas_leak | 4 | True | 4 | 8.0 | 363.88 | 12 | 4 | 49 | 0 |
| 2020 | commander_v1 | gas_leak | 4 | True | 4 | 8.0 | 369.89 | 12 | 4 | 49 | 0 |
| 2020 | nearest | gas_leak | 4 | True | 4 | 8.0 | 360.95 | 12 | 4 | 49 | 0 |
| 2021 | commander | gas_leak | 4 | True | 4 | 9.0 | 286.86 | 4 | 12 | 17 | 1 |
| 2021 | commander_v1 | gas_leak | 4 | True | 4 | 11.0 | 280.79 | 4 | 12 | 17 | 1 |
| 2021 | nearest | gas_leak | 4 | True | 4 | 9.0 | 276.6 | 4 | 12 | 17 | 1 |
| 2022 | commander | close_road | 1 | True | 1 | 5.0 | 134.8 | 0 | 4 | 0 | 1 |
| 2022 | commander_v1 | close_road | 1 | True | 1 | 5.0 | 145.8 | 0 | 4 | 0 | 1 |
| 2022 | nearest | close_road | 1 | True | 1 | 5.0 | 133.6 | 0 | 4 | 0 | 1 |
| 2023 | commander | hospital_full | 2 | True | 1 | 3.0 | 185.2 | 8 | 0 | 32 | 2 |
| 2023 | commander_v1 | hospital_full | 2 | True | 1 | 5.0 | 176.26 | 8 | 0 | 32 | 2 |
| 2023 | nearest | hospital_full | 2 | True | 1 | 3.0 | 177.5 | 8 | 0 | 32 | 2 |
| 2024 | commander | gas_leak | 4 | True | 4 | 11.0 | 286.09 | 4 | 12 | 17 | 0 |
| 2024 | commander_v1 | gas_leak | 4 | True | 4 | 11.0 | 270.51 | 4 | 12 | 17 | 0 |
| 2024 | nearest | gas_leak | 4 | True | 4 | 11.0 | 273.22 | 4 | 12 | 17 | 0 |
| 2025 | commander | gas_leak | 4 | True | 4 | 8.0 | 370.21 | 12 | 4 | 49 | 0 |
| 2025 | commander_v1 | gas_leak | 4 | True | 4 | 8.0 | 360.32 | 12 | 4 | 49 | 0 |
| 2025 | nearest | gas_leak | 4 | True | 4 | 8.0 | 373.68 | 12 | 4 | 49 | 0 |
| 2028 | commander | hospital_full | 2 | True | 1 | 5.0 | 166.2 | 8 | 0 | 32 | 2 |
| 2028 | commander_v1 | hospital_full | 2 | True | 1 | 5.0 | 166.59 | 8 | 0 | 32 | 2 |
| 2028 | nearest | hospital_full | 2 | True | 1 | 5.0 | 166.7 | 8 | 0 | 32 | 2 |
| 2029 | commander | close_road | 1 | True | 1 | 3.0 | 143.76 | 0 | 4 | 0 | 1 |
| 2029 | commander_v1 | close_road | 1 | True | 1 | 3.0 | 145.58 | 0 | 4 | 0 | 1 |
| 2029 | nearest | close_road | 1 | True | 1 | 3.0 | 145.71 | 0 | 4 | 0 | 1 |

## 5. Scalability (configuration only, same incidents, two loads)

| configuration | concurrent_patients | trials | hospitals | roads | patients | handovers | unresolved | replans | replan_median_ms | replan_p95_ms | duplicate_reservations | patients_per_sim_hour | median_min_to_handover | executed_violations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (5 hospitals) | 3 | 10 | 5 | 34 | 30 | 30 | 0 | 20 | 31.62 | 47.36 | 0 | 3.098 | 56.0 | 0 |
| base (5 hospitals) | 12 | 10 | 5 | 34 | 120 | 120 | 0 | 20 | 29.7 | 38.35 | 0 | 3.277 | 128.0 | 0 |
| configured (+HOSP-06, +2 roads) | 3 | 10 | 6 | 36 | 30 | 30 | 0 | 30 | 31.88 | 47.57 | 0 | 3.023 | 56.5 | 0 |
| configured (+HOSP-06, +2 roads) | 12 | 10 | 6 | 36 | 120 | 120 | 0 | 40 | 31.57 | 32.19 | 0 | 3.631 | 123.5 | 0 |

## 6. Robustness: withheld reply, stale capacity, no feasible plan

**withheld_reply**

| seed | patients | silent_agent | timeouts | expired_reservations | reassigned | failed_reassignments | unresolved_preserved | late_reply | invariant_errors |
|---|---|---|---|---|---|---|---|---|---|
| 2001 | 4 | HOSP-02 | 1 | 1 | 4 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2002 | 4 | HOSP-02 | 1 | 1 | 4 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2003 | 2 | HOSP-02 | 1 | 1 | 2 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2004 | 4 | HOSP-02 | 1 | 1 | 4 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2005 | 3 | HOSP-02 | 1 | 1 | 3 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2006 | 4 | HOSP-02 | 1 | 1 | 4 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2007 | 2 | HOSP-02 | 1 | 1 | 2 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2008 | 2 | HOSP-02 | 1 | 1 | 2 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2009 | 3 | HOSP-02 | 1 | 1 | 3 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |
| 2010 | 2 | HOSP-02 | 1 | 1 | 2 | 0 | 0 | {"reply": "refuse", "reason": "Commitment was released and cannot be re-activated", "beds_unchanged": true} | 0 |

**stale_capacity**

| seed | patients | stale_agent | commit_refused_by_hospital | admitted_at_stale_hospital | dispatch_on_invalid_information | reassigned | failed_reassignments | unresolved_preserved | invariant_errors |
|---|---|---|---|---|---|---|---|---|---|
| 2001 | 4 | HOSP-02 | 1 | 0 | 0 | 4 | 0 | 0 | 0 |
| 2002 | 4 | HOSP-02 | 1 | 0 | 0 | 4 | 0 | 0 | 0 |
| 2003 | 2 | HOSP-02 | 1 | 0 | 0 | 2 | 0 | 0 | 0 |
| 2004 | 4 | HOSP-02 | 1 | 0 | 0 | 4 | 0 | 0 | 0 |
| 2005 | 3 | HOSP-02 | 1 | 0 | 0 | 3 | 0 | 0 | 0 |
| 2006 | 4 | HOSP-02 | 1 | 0 | 0 | 4 | 0 | 0 | 0 |
| 2007 | 2 | HOSP-02 | 1 | 0 | 0 | 2 | 0 | 0 | 0 |
| 2008 | 2 | HOSP-02 | 1 | 0 | 0 | 2 | 0 | 0 | 0 |
| 2009 | 3 | HOSP-02 | 1 | 0 | 0 | 3 | 0 | 0 | 0 |
| 2010 | 2 | HOSP-02 | 1 | 0 | 0 | 2 | 0 | 0 | 0 |

**no_feasible_plan**

| seed | patients | rounds | confirmed_plans | transport_movements | unresolved_preserved | case_still_open | invariant_errors |
|---|---|---|---|---|---|---|---|
| 2001 | 4 | 4 | 0 | 0 | 4 | True | 0 |
| 2002 | 4 | 4 | 0 | 0 | 4 | True | 0 |
| 2003 | 2 | 4 | 0 | 0 | 2 | True | 0 |
| 2004 | 4 | 4 | 0 | 0 | 4 | True | 0 |
| 2005 | 3 | 4 | 0 | 0 | 3 | True | 0 |
| 2006 | 4 | 4 | 0 | 0 | 4 | True | 0 |
| 2007 | 2 | 4 | 0 | 0 | 2 | True | 0 |
| 2008 | 2 | 4 | 0 | 0 | 2 | True | 0 |
| 2009 | 3 | 4 | 0 | 0 | 3 | True | 0 |
| 2010 | 2 | 4 | 0 | 0 | 2 | True | 0 |

Per disrupted case:

| Case | Trials | Expired reservations per case | Failed reassignments per case | Late replies refused | Dispatch on invalid information |
|---|---|---|---|---|---|
| withheld_reply | 10 | 1.0 | 0.0 | 10 of 10 | 0 |
| stale_capacity | 10 | 0 | 0.0 | n/a | 0 |

## 7. Decision strategy: bids and exclusions

**step_1_scene_unsafe**: blocked reason = Patient location is not cleared for rescue; offers = none; candidates = 0; excluded by constraint = none; ranked = 0.

**step_2_safe_scene_HOSP01_full**: blocked reason = None; offers = {'rescue': 6, 'vehicle': 4, 'route': 16, 'bed': 5}; candidates = 96; excluded by constraint = none; ranked = 96.

| Hospital bid | Available beds | Suitable |
|---|---|---|
| HOSP-01 | 0 | True |
| HOSP-02 | 2 | True |
| HOSP-03 | 6 | True |
| HOSP-04 | 6 | True |
| HOSP-05 | 7 | True |

| Rank | Rescue | Vehicle | Hospital | Pickup min | Transport min | Total min |
|---|---|---|---|---|---|---|
| 1 | RES-01 | AMB-01 | HOSP-02 | 4.0 | 8.0 | 18.0 |
| 2 | RES-01 | AMB-03 | HOSP-02 | 5.0 | 8.0 | 18.0 |
| 3 | RES-01 | AMB-02 | HOSP-02 | 8.0 | 8.0 | 18.0 |
| 4 | RES-02 | AMB-01 | HOSP-02 | 4.0 | 8.0 | 19.0 |
| 5 | RES-02 | AMB-03 | HOSP-02 | 5.0 | 8.0 | 19.0 |

**step_3_offers_then_gas_leak**: blocked reason = None; offers = {'rescue': 6, 'vehicle': 4, 'route': 16, 'bed': 5}; candidates = 96; excluded by constraint = {'unsafe_patient_location': 96}; ranked = 0.

| Hospital bid | Available beds | Suitable |
|---|---|---|
| HOSP-01 | 0 | True |
| HOSP-02 | 2 | True |
| HOSP-03 | 6 | True |
| HOSP-04 | 6 | True |
| HOSP-05 | 7 | True |

## 8. One case through every agent (criterion 6)

Case `CASE-001`, patient `PAT-001`, conversation `CONV-0badd0da7fe847b78c6a9e4db1f1c6d0`. Plan: rescue RES-01, vehicle AMB-01, route ROAD-01, hospital HOSP-02 (estimated 18.0 min). Simulated minutes to handover: 36.0. Bed check: {'hospital': 'HOSP-02', 'admitted': ['PAT-001'], 'occupied_beds': 1, 'total_beds': 2}.

Road graph check (each travelled segment exists in the road graph):

| From | To | Minutes | Edge in graph |
|---|---|---|---|
| STATION-AMB-01 | ZONE-A | 4.0 | True |
| ZONE-A | ZONE-C | 5.0 | True |
| ZONE-C | LOCATION-HOSP-02 | 3.0 | True |

Agents seen in this conversation: AMB-01, AMB-02, AMB-03, AMB-04, CMD-01, HOSP-01, HOSP-02, HOSP-03, HOSP-04, HOSP-05, RES-01, RES-02, RES-03, RES-04, RES-05, RES-06, ROAD-01.

First 40 messages of the conversation:

| Seq | Event | From | To | Description |
|---|---|---|---|---|
| 25 | message_sent | CMD-01 | RES-01 | CMD-01 -> RES-01: request_for_proposals |
| 26 | message_received | RES-01 | CMD-01 | RES-01 -> CMD-01: propose |
| 27 | proposal_received | RES-01 |  | Received proposal from RES-01 |
| 28 | message_sent | CMD-01 | RES-02 | CMD-01 -> RES-02: request_for_proposals |
| 29 | message_received | RES-02 | CMD-01 | RES-02 -> CMD-01: propose |
| 30 | proposal_received | RES-02 |  | Received proposal from RES-02 |
| 31 | message_sent | CMD-01 | RES-03 | CMD-01 -> RES-03: request_for_proposals |
| 32 | message_received | RES-03 | CMD-01 | RES-03 -> CMD-01: propose |
| 33 | proposal_received | RES-03 |  | Received proposal from RES-03 |
| 34 | message_sent | CMD-01 | RES-04 | CMD-01 -> RES-04: request_for_proposals |
| 35 | message_received | RES-04 | CMD-01 | RES-04 -> CMD-01: propose |
| 36 | proposal_received | RES-04 |  | Received proposal from RES-04 |
| 37 | message_sent | CMD-01 | RES-05 | CMD-01 -> RES-05: request_for_proposals |
| 38 | message_received | RES-05 | CMD-01 | RES-05 -> CMD-01: propose |
| 39 | proposal_received | RES-05 |  | Received proposal from RES-05 |
| 40 | message_sent | CMD-01 | RES-06 | CMD-01 -> RES-06: request_for_proposals |
| 41 | message_received | RES-06 | CMD-01 | RES-06 -> CMD-01: propose |
| 42 | proposal_received | RES-06 |  | Received proposal from RES-06 |
| 43 | message_sent | CMD-01 | AMB-01 | CMD-01 -> AMB-01: request_for_proposals |
| 44 | message_received | AMB-01 | CMD-01 | AMB-01 -> CMD-01: propose |
| 45 | proposal_received | AMB-01 |  | Received proposal from AMB-01 |
| 46 | message_sent | CMD-01 | AMB-02 | CMD-01 -> AMB-02: request_for_proposals |
| 47 | message_received | AMB-02 | CMD-01 | AMB-02 -> CMD-01: propose |
| 48 | proposal_received | AMB-02 |  | Received proposal from AMB-02 |
| 49 | message_sent | CMD-01 | AMB-03 | CMD-01 -> AMB-03: request_for_proposals |
| 50 | message_received | AMB-03 | CMD-01 | AMB-03 -> CMD-01: propose |
| 51 | proposal_received | AMB-03 |  | Received proposal from AMB-03 |
| 52 | message_sent | CMD-01 | AMB-04 | CMD-01 -> AMB-04: request_for_proposals |
| 53 | message_received | AMB-04 | CMD-01 | AMB-04 -> CMD-01: propose |
| 54 | proposal_received | AMB-04 |  | Received proposal from AMB-04 |
| 55 | message_sent | CMD-01 | HOSP-01 | CMD-01 -> HOSP-01: request_for_proposals |
| 56 | message_received | HOSP-01 | CMD-01 | HOSP-01 -> CMD-01: propose |
| 57 | proposal_received | HOSP-01 |  | Received proposal from HOSP-01 |
| 58 | message_sent | CMD-01 | HOSP-02 | CMD-01 -> HOSP-02: request_for_proposals |
| 59 | message_received | HOSP-02 | CMD-01 | HOSP-02 -> CMD-01: propose |
| 60 | proposal_received | HOSP-02 |  | Received proposal from HOSP-02 |
| 61 | message_sent | CMD-01 | HOSP-03 | CMD-01 -> HOSP-03: request_for_proposals |
| 62 | message_received | HOSP-03 | CMD-01 | HOSP-03 -> CMD-01: propose |
| 63 | proposal_received | HOSP-03 |  | Received proposal from HOSP-03 |
| 64 | message_sent | CMD-01 | HOSP-04 | CMD-01 -> HOSP-04: request_for_proposals |
