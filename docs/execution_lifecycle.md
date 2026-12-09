# Execution lifecycle — team integration

This is an in-process academic simulation adapter, not a new agent message or
HTTP contract. Members 2–5 retain ownership of their agent implementations.
Existing proposal/commitment protocols are unchanged.

`simulation.execution.ExecutionCoordinator(commander)` provides asynchronous
`advance_vehicle(plan_id, action, sim_time=...)`,
`begin_rescue(plan_id, sim_time=...)`, `complete_rescue(plan_id, sim_time=...)`, and
`complete_handover(plan_id, sim_time=..., timeout=...)` methods.

- Actions: `depart`, `arrive_at_pickup`, `load_patient`, `arrive_at_hospital`.
- Execution requires a confirmed plan and matching accepted commitments.
- Rescue has one path: the plan's real `RescueAgent` (Member 5). `begin_rescue`
  checks safety clearance and a feasible bundle, then authorizes the team;
  `complete_rescue` finishes extraction. The agent reports both as
  `rescue_progress` updates, and only the Commander's handling of the
  `completed` update marks the patient extracted and ready for transport.
  Flush the rescue agent's outbox after each call.
- Local ambulance methods enforce their own phase and route constraints.
- Calls share the decision lock; never invoke them from agent message handlers.
- Flush queued environmental updates before execution steps, and vehicle status
  updates outside adapter calls. The simulation driver serializes its operations.
- Hospital admission and ambulance handover are verified by exact plan,
  commitment, patient, conversation and reservation identifiers. Partial local
  handover failures retain the plan and can be reconciled by a retry.
- A delivered plan becomes `completed` before the first cleanup await, so the
  confirmed-plan monitor does not try to replan it.
- Commitment cleanup uses acknowledged normal releases (not rollback). Hospital
  admission remains occupied even when the reservation commitment is released.
  The result is `completed` or `cleanup_required` with outstanding IDs. Retrying
  a completed plan only retries outstanding releases; it never re-admits.
- Trace types: `rescue_status_updated`, `vehicle_progress`, `patient_handover`,
  `plan_completed`; the original accepted route remains unchanged.

Limitations: no durable state, no network authentication or execution endpoints,
no new unsolicited progress message actions, no automatic retry of blocked
patients, no Commander-level remaining-route revision record, and no automatic custody transfer during vehicle breakdown. This is
an initial execution integration step, not a complete implementation of the
Member 3 change request. A failure between local agent calls is reconciled in
memory; there is no cross-process transaction or crash recovery. Existing direct
low-level state APIs are retained for backwards compatibility and tests; use the
adapter for the integrated lifecycle. Simulation timestamps are caller supplied,
not physical measurements or an independently advancing clock.
