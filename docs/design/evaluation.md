# Independent evaluation protocol (mock agents)

Run `python -m pytest tests/test_evaluation.py -v`, then
`python -m evaluation.benchmark --trials 20` from the repository root.
Use `--output <directory>` to change the destination. Output files are overwritten
on another run to the same directory. Keep raw files and machine configuration
when reporting measured timing. One warm-up per evaluation path is excluded.

## Initial planning comparison

Two ambulances, two hospitals, one rescue team (extraction ETA 10 simulated min),
one road agent. Pickup ETAs: AMB-01 4, AMB-02 9. Transport ETAs in minutes:

| Vehicle | HOSP-01 | HOSP-02 |
|---|---:|---:|
| AMB-01 | 16 | 18 |
| AMB-02 | 6 | 7 |

Baseline: independently select nearest ambulance by pickup ETA, then nearest
hospital by transport ETA for that vehicle, without availability, safety or
capacity filtering. Check its selected pair afterward against a separate
fixture-level oracle. This baseline does not negotiate or reserve resources;
its feasible-selection rate is not an actual commitment or delivery rate.
The Commander receives the same fixture ETAs and operational conditions through
mock offers and state updates, and must confirm a feasible minimum-ETA plan or
block when no feasible pair exists. ETA comparison only uses paired feasible
trials; do not treat an invalid plan as a fast delivery. Scenarios: normal,
nearest hospital full, nearest pickup closed, nearest ambulance failed, unsafe
scene, all hospitals full, all pickup routes closed.

## Disruption evaluation

Use a fresh standard mock environment per trial; confirm the initial plan, then
apply one disruption: road closure, reservation revocation (hospital has no
new capacity), ambulance failure, unsafe scene, or failed resource release.
Expect the first three to replan, the unsafe scene to block and the failed
release to require recovery. The latter two are correct protective outcomes,
not failed correctness tests. Verify old plan invalidation, old commitments,
replacement bundle integrity, and quarantine as applicable.

## Outputs and interpretation

- `initial_trials.csv`: paired selection data, constraints, estimated ETA,
  coordination wall time, attempts, traced rejection events and unresolved state.
- `disruption_trials.csv`: expected/observed recovery, old/new resources, elapsed
  internal replanning and wall-clock update time, release outcomes.
- `summary.json`: counts, paired ETA means, mean/median/min/max and nearest-rank
  p95 latency, per-disruption latency and runtime metadata.

Times in milliseconds are real processing durations on the test machine;
ETA in minutes is simulated, not observed travel or handover time. Results
are deterministic scenario checks with repeated latency measurements, not
independent random samples or evidence of real-world effectiveness. The
baseline is deliberately simple, not a strong optimization competitor. The
scenario mix is fixed and percentages must not be generalized to emergencies.
No physical patient delivery, multi-patient throughput, live road network,
network authentication or real operational agents are evaluated in this batch.
The evaluation relies on shared mock fixtures under `tests/` and does not
modify teammate agent implementations. Final execution/handover metrics need
the integrated simulation and should not be inferred from confirmed plans.
