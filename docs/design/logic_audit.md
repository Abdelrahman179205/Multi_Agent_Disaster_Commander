# City runtime logic audit — segment_verified_v2

## Scope and verification

This upgrade targets the active City/Command Center presentation runtime installed by the Adaptive Mission Recovery batch. It retains the existing Commander, actual agents, original negotiation proposals, and previous APIs. The legacy demo/operational runtimes still support their original coarse-grained arrival operations; this is not a proof of correctness of every project module.

### Findings and changes

1. Arrival was an instantaneous location assignment. The presentation scheduler now issues `drive_pickup` and `drive_transport` actions, each calling the existing ambulance `advance()` for exactly one usable directed edge. Arrival is a separate acknowledgement permitted only at the target node.
2. The UI derived animations from a previous route and removed traversed highlights before movement. It now draws verified remaining legs, route direction and the last crossed edge from the action response. The animation is limited to that single logged edge; controls are serialized during the animation.
3. Route-in-force approach records accepted backwards progress within a revision. They now reject it, as transport records already did.
4. Rescue/support travel was represented by a direct location assignment. Rescue deployments and support transfers now traverse usable graph edges before extraction or handoff. Unreachable unassigned rescue teams are excluded until access changes.
5. The initial scene was reported and mitigated in one operation. The initial report, mitigation start, mitigation finish and safety clearance are separate steps.
6. A resource-exhausted unassigned patient could block all subsequent patients. The scheduler now defers such a patient and considers others, with a resource-state signature to avoid endless retries. It does not abandon an active custodian or unresolved commitment. This is still a sequential simulation, not parallel dispatch.
7. The page would clear the operator's playback intent when no action remained. It now waits explicitly for feasible resources and continues when a valid recovery action makes progress possible. Manual pause remains manual.
8. The delivery counter could be trusted without checking the corresponding state. The runtime checks unique ambulance/support custody, rescue readiness, unique hospital admission, completed-plan consistency, and support-team reservation. Detected inconsistencies are exposed and halt automatic execution.
9. The map labelled every undelivered patient as waiting at the disaster site, even while travelling. It now counts only patients actually awaiting extraction/pickup at that location. It displays current/next nodes, route revision, ordered remaining pickup/transport/support routes, traversed edge and total simulated travel effort (sum of road minutes, not elapsed simulation time). Route revisions and replacement plans are counted separately.

## Testing

Run from the project root with the existing virtual environment:

```
python -m pytest tests/test_verified_travel.py tests/test_logic_audit.py tests/test_adaptive_missions.py tests/test_adaptive_road_recovery.py tests/test_command_center.py tests/test_city.py -v --tb=short
python -m pytest -q
```

The previous adaptive HTTP tests now target `drive_transport` for in-transit failures, and require support to arrive before transfer. New acceptance tests assert every changed actor position corresponds to a movement record and an open graph edge, correct road duration, route progress and patient custody. They cover intermediate-junction detours and breakdowns, combined disruptions, initial safety assessment, finite-resource exhaustion, multi-patient delivery and reset. The original base CommandCenter tests are retained as legacy regressions.

Local checks completed during packaging: Python syntax compilation, JavaScript syntax, eleven pure directed-edge tests, and a Chromium UI check using representative response fixtures (not the real agent backend). Real-agent HTTP acceptance and the complete regression suite must still be executed in the user's repository. No claim of complete project correctness is made.

## Boundaries

All resources are finite. No closed road is silently reopened, and failed resources are not automatically repaired just to obtain a success. If all suitable hospitals, safe routes or available resources are exhausted, report an explicit reason and retain custody. Safe mitigation may resolve actual hazards through mitigation actions. The existing supervised holding model handles transport replacement; it is an academic abstraction, not an EMS protocol. Direct in-vehicle hospital reassignment without a new commitment bundle, external mutual aid, durable state, real-time continuous position tracking, concurrent active patient missions and full legacy API consolidation are not included. Do not use this software for real dispatch.
