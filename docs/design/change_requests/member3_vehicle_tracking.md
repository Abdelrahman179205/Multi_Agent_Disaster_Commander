# Change Request: Emergency Vehicle Progress Updates

From: Member 3 (Emergency Vehicle and Road Traffic Agents)
To: Member 1 (Commander, Integration API and shared contract)
Status: Proposed. Nothing in `common/`, `commander/` or `api/` has been changed.

## 1. Current situation

The Emergency Vehicle Agent now tracks each ambulance's execution lifecycle
locally:

    available -> assigned -> en_route_to_pickup -> at_pickup
              -> transporting -> at_hospital -> available

plus `out_of_service` for breakdowns. It reports only what contract v0.4
supports, using `{"action": "agent_status", "status": ...}`:

| Local phase | Reported registry status |
|---|---|
| available, assigned | available (no update; exclusivity comes from commitments) |
| en_route_to_pickup, at_pickup, transporting, at_hospital | busy |
| out_of_service | failed |

Updates are queued and sent outside `handle_message` (contract v0.4, lock
reentry rule).

## 2. Gaps observed

1. **Progress is invisible to the Commander and dashboard.** Departure,
   arrival at pickup, patient loading, arrival at hospital and handover
   exist only inside the ambulance. `OperationalUpdates._validate` rejects
   any other action with "Unsupported update action".
2. **Completed transports never free the ambulance in the Commander.**
   After handover the plan stays `confirmed` and the vehicle commitment
   stays `accepted`. `CommitmentManager._check_resource` treats ambulances
   as exclusive, so the same ambulance can never be committed to another
   patient, even though it reports `available` again. In a multi-patient
   scenario this makes each ambulance single-use.

   Verified against the current code: after a full transport and handover,
   coordinating a second patient returns
   `blocked - Resource AMB-01 already has an active commitment`. The rescue
   team (also exclusive) is affected in the same way
   (`Resource RES-01 already has an active commitment`).

   Side effect: once the patient is `delivered`, the still-confirmed plan
   fails `ConstraintValidator` (`patient_already_delivered`), so every later
   operational update from any agent returns a `manual_required`
   ReplanResult for that patient.
3. **Patient flags have no message path.** `extracted`,
   `ready_for_transport` and `delivered` can only be set through
   `Commander.update_patient` in Python. The ambulance must not start
   transport before `ready_for_transport`, so the simulation has to read
   that flag and pass it in.
4. **Route changes during transport are not recorded.** After extraction,
   replanning returns `manual_required` and the plan keeps its original
   route. Member 3 now reroutes locally (RouteSupervisor; see CR-B,
   section 7), but the Commander's plan and the dashboard still show the
   original route.

## 3. Requested additions

All proposals keep the existing `AgentMessage` schema (only new `payload`
actions) and the existing `STATUS_UPDATE` rules (unsolicited, addressed to
the Commander, sender role and task checked, `in_reply_to` null).

### 3.1 `vehicle_progress` (emergency_vehicle / patient_transport)

    {
      "action": "vehicle_progress",
      "plan_id": "<UUID>",
      "commitment_id": "<UUID>",
      "phase": "en_route_to_pickup | at_pickup | transporting | at_hospital",
      "location": "<location identifier>",
      "eta": <simulated minutes, optional, may be null>
    }

Suggested Commander behaviour: validate that the sender holds the accepted
vehicle commitment for that confirmed plan, record a trace event (for
example a new `vehicle_progress` EventType) and apply no replanning. The
`patient_id` and `case_id` of the message must match the plan.

### 3.2 `transport_completed` (emergency_vehicle / patient_transport)

    {
      "action": "transport_completed",
      "plan_id": "<UUID>",
      "commitment_id": "<UUID>",
      "hospital_id": "<hospital agent ID>"
    }

Suggested Commander behaviour: mark the vehicle commitment as finished so
the ambulance is no longer exclusive (for example a new `completed`
commitment status, or `released`), record a `patient_handover` trace event
(the EventType already exists), and leave hospital bed, patient `delivered`
and rescue state to their owning agents. The ambulance already treats a
later `release` for a completed commitment as a harmless no-op.

### 3.3 Optional: `route_updated` (road_traffic / route_planning)

Superseded by CR-B (section 7), which specifies this action in full.

    {
      "action": "route_updated",
      "plan_id": "<UUID>",
      "pickup_route": ["..."],
      "transport_route": ["..."],
      "pickup_eta": <minutes>,
      "transport_eta": <minutes>
    }

For plans past `manual_required`, this would let the Commander record the
road agent's in-transit reroute and re-check it against `closed_segments`,
instead of keeping a stale route.

## 4. Compatibility

* No change to `AgentMessage`, the shared models or the four-commitment
  bundle rules.
* Existing actions and their strict payload-field checks are unchanged.
* Until these are accepted, Member 3 keeps the detailed lifecycle local and
  exposes it through `EmergencyVehicleAgent.snapshot()` and
  `AmbulanceFleet.snapshot()`.

## 5. Questions for Member 1

1. Should completion use a new commitment status (`completed`) or reuse
   `released`?
2. Should progress updates be allowed for plans in `manual_required`
   recovery, or only for `confirmed` plans?
3. Who sets `Patient.delivered`: the Hospital Agent's handover, the vehicle's
   `transport_completed`, or the Commander after both?


---

## 6. CR-A: Retry Blocked Patients on Road Reopening

Status: **PROPOSAL. Requires Member 1's approval and implementation.**
Member 3 has not changed and will not change any Commander code.

### Problem

`ReplanningEngine.process_update()` re-checks only *confirmed* plans
(`PlanMonitor.scan()`). When a closure leaves a patient with no feasible
plan, the replanning result is `blocked` and the patient has no confirmed
plan. A later `road_opened` update is applied to `closed_segments`, but the
blocked patient is never re-evaluated. Recovery today needs someone to call
`commander.replan_patient(case_id, patient_id)` explicitly.

Verified in `tests/test_road_updates.py::
test_no_route_blocks_with_full_rollback_then_reopening_recovers`: after
reopening, `process_update` returns `[]`; only an explicit
`replan_patient()` recovers the patient.

### Proposal

1. After a `road_opened` update is applied, also consider patients that:
   * are not delivered and not extracted,
   * have no confirmed or pending plan, and
   * whose latest plan is `failed` with every commitment `released` or
     `refused` (resource recovery complete).
2. For each such patient, either:
   * **Option 1 (automatic):** run the existing `_replan_locked()` under
     the decision lock, exactly as `replan_patient()` does; or
   * **Option 2 (advisory):** record a new trace event (for example
     `replanning_available`) and return it in the update results, leaving
     the actual retry to an explicit `replan_patient()` call.
3. Never retry a patient with unresolved commitments
   (`recovery_required`), and never retry automatically on any update
   other than `road_opened`, to avoid replanning storms.

### Compatibility

* No change to `AgentMessage`, the shared models or the update payloads;
  `road_opened` is already a supported action.
* Option 2 changes no resource state at all.

### Questions for Member 1

1. Automatic retry (Option 1) or advisory event (Option 2)?
2. Should a retry be limited to patients whose blocked reason mentions a
   route (for example "No feasible transportation route")?

---

## 7. CR-B: Post-Extraction Route Updates

Status: **PROPOSAL. Requires Member 1's approval and implementation.**
Member 3 has not changed and will not change any Commander code.

### Problem

After extraction, `ReplanningEngine` returns `manual_required` and keeps
the plan `confirmed` with its original route. Member 3 now keeps the
ambulance safe locally (see "Member 3 behaviour today" below), but the
Commander's stored plan and the dashboard still show the original, closed
route, and the Commander keeps reporting the problem:

* `/plans/{plan_id}/health` reports `road_closed:...` for the stored route.
* Every later operational update, even an unrelated one, returns another
  `manual_required` result for the same patient.
* A closure on an already-travelled pickup segment also makes the plan
  invalid, because the Commander checks both legs regardless of progress.

### Proposal

1. **New update action** from the road agent (agent type `road_traffic`,
   task `route_planning`, `STATUS_UPDATE`, unsolicited, `in_reply_to`
   null):

       {
         "action": "route_updated",
         "plan_id": "<UUID>",
         "commitment_id": "<road commitment UUID>",
         "revision": <int, strictly increasing per plan>,
         "from_location": "<ambulance location at recalculation>",
         "pickup_completed": true,
         "pickup_route": ["..."] | null,
         "transport_route": ["..."],
         "pickup_eta": <minutes> | null,
         "transport_eta": <minutes>
       }

2. **Validation by the Commander:**
   * the plan is `confirmed`, belongs to the message's case and patient,
     and the sender holds its accepted road commitment;
   * `revision` is newer than the last applied revision; exact replays
     are ignored, and conflicting duplicates are rejected;
   * routes are non-empty, the transport route ends at the plan's hospital
     location, and before pickup the pickup route ends at the patient's
     location and the transport route starts there;
   * no segment of the remaining route is in `closed_segments`;
   * ETAs are finite and non-negative.
3. **Safe update of the stored plan:** keep the original proposals for
   audit, and store the revision as the route in force (for example a
   separate route-revision record linked to the plan) rather than
   silently rewriting the accepted `RouteProposal`. Plan health then checks
   the route in force and, after pickup, only its remaining transport leg.
4. **Custody and commitment consistency:** applying a route update never
   releases, re-requests or changes any commitment, never changes patient
   flags, and never changes plan status other than clearing the route
   problem from plan health.
5. **No repeated `manual_required`:** remember the set of reasons already
   reported for a `manual_required` plan, and return a new result only
   when those reasons change, rather than on every later update.

### Member 3 behaviour today (implemented, local only)

* `RouteSupervisor.review()` recalculates the remaining route from the
  ambulance's current location (only the transport leg after pickup) and
  applies it to the ambulance's `Mission` and to ROAD-01's
  `current_routes`.
* If no alternative exists, the mission is marked blocked.
  `arrive_at_hospital()` and `complete_handover()` refuse, patient custody
  and the commitment are kept, and a release is refused while the patient
  is on board.
* The ambulance's own route checker refuses travel over a closed segment
  even if no review has run.
* None of this is visible to the Commander until CR-B exists. The road
  agent would send `route_updated` once Member 1 supports it; it does not
  send it today, because the current Commander rejects unknown actions.

### Questions for Member 1

1. Should the route in force be a new record linked to the plan, or a new
   plan revision?
2. Should the Commander require the ambulance's own acknowledgement of a
   route update, or is the road agent's update sufficient?
3. Should the same mechanism also suppress repeated `manual_required`
   results for other unchanged reasons (for example ambulance breakdown)?

---

## 8. Known limitation: non-transactional agent registration

Status: **Documented limitation. A fix requires Member 1's approval and
implementation.** Member 3 has not changed and will not change any Commander
or registry code.

`Member3Integration.create(commander)` (agents/member3_integration.py)
registers AMB-01, AMB-02 and ROAD-01 through the existing
`Commander.register_agent()`:

* **Checked first:** every agent ID (and the Commander's own ID) is checked
  against the registry before anything is registered. A known ID conflict
  therefore registers nothing.
* **Not transactional:** an unexpected failure during registration, or a
  failed post-registration wiring check, can leave some or all Member 3
  agents registered. `create()` raises and returns no integration object.
* **No supported undo:** the Commander API has no unregister or
  transactional registration method.
* **Direct removal intentionally not used:** `AgentRegistry.unregister()`
  exists, but calling it directly would remove agents without a matching
  Commander trace event; the trace would still show them as registered
  (`EventType.AGENT_REMOVED` exists but nothing records it).

### Proposed fix (for Member 1)

A Commander-owned registration API, for example:

* `Commander.register_agents([...])`: validate all, then register all, or
  register none; and
* `Commander.unregister_agent(agent_id, reason)`: remove an agent and
  record `AGENT_REMOVED` in the trace, refusing while the agent holds
  unresolved commitments.

### Related note: flush guard ownership detection

The Member 3 flush guard (agents/flush_guard.py) decides whether the caller
is inside a Commander decision by inspecting the active call chain for
`commander.` / `api.` frames, because `asyncio.Lock` records no owner and the
Commander has no public "decision in progress for this task" API. Code that
acquires `commander.decision._lock` directly outside those packages is not
recognised; `Member3Integration.flush()` bounds that case with a timeout. A
small public Commander API (for example a context-aware
`is_deciding_in_current_task()`) would make this exact. Optional; not
required for correctness of the current Member 3 code.


---

## 9. Integration dependencies on the Commander and on a driver

Status: **Documented dependencies.** No Commander change is required for
the current Member 3 code; items marked "Member 1" are optional improvements.

### 9.1 A simulation driver must deliver Member 3's updates

Member 3 agents never push messages to the Commander on their own. Road
changes (`road_closed` / `road_opened`) and ambulance status changes
(`agent_status`) are queued in each agent's outbox and are delivered only
when some orchestration layer calls one of:

* `await Member3Integration.flush()`, outside any Commander operation and
  outside any agent's `handle_message`; or
* `Member3Integration.schedule_flush()`, which is safe from anywhere and
  delivers once the Commander's decision lock is free.

No such driver exists in the repository yet (`simulation/` is empty). Until
one does:

* the Commander does not learn about road closures, so it does not replan
  affected confirmed plans (new proposals and road commitments still avoid
  closed roads, because ROAD-01 checks its own network);
* an ambulance recalled by a Commander rollback stays BUSY in the registry
  until its AVAILABLE update is flushed;
* road changes made during a Commander decision have their local route
  review deferred to the next flush (ambulances still refuse closed roads
  themselves in the meantime).

The intended driver sequence is: change roads through
`member3.supervisor.close_road()` / `open_road()`, then `await
member3.flush()`; after each local lifecycle step (`depart`,
`complete_handover`, `mark_out_of_service`, `restore_service`), flush again;
call `await member3.close()` at shutdown.

### 9.2 Use of the Commander's internal decision lock

Member 3 depends on `Commander.decision._lock`, an internal attribute (the
existing API layer, `api/main.py`, uses the same attribute):

* `FlushGuard.decision_in_progress()` reads `_lock.locked()` (read-only).
* `RouteSupervisor.flush()` acquires the lock briefly, only around its
  purely synchronous local route review, so that no Commander decision runs
  while local mission state is being changed. It never awaits Commander
  work while holding it.
* Ownership of a held lock is inferred from the call stack (section 8,
  related note), because `asyncio.Lock` records no owner.

If Member 1 renames or replaces this lock, `agents/flush_guard.py` must be
updated. **Member 1 (optional):** a small public API such as
`Commander.decision_in_progress()` plus a context-aware
`is_deciding_in_current_task()`, or an async context manager for "run when
no decision is in progress", would remove this dependency.
