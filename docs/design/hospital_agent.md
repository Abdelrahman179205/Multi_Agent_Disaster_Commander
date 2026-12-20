# Hospital Agent (Member 4)

Agents `HOSP-01` (3 beds, "Central Trauma Hospital") and `HOSP-02` (2 beds,
"General Hospital"), both at the locations in `agents/locations.py`.
Academic simulation only.

## Wiring

```python
commander = Commander()
member4 = Member4Integration.create(commander)   # builds, wires and registers both
...
member4.hospital("HOSP-01").mark_full()          # disruption
await member4.flush()                            # outside any Commander operation
```

## Messages (task `hospital_reservation`)

| In | Out |
|---|---|
| `REQUEST_FOR_PROPOSALS` (`patient_priority`) | `PROPOSE` with `HospitalProposal`; `capacity` equals `available_beds`. Never reserves. |
| `ACCEPT` action `commit` | `ACCEPT` with the ack identifiers and `reservation_id`, or `REFUSE` (ack identifiers + `reason`) |
| `INFORM` action `release` | `ACCEPT` (ack identifiers). Always harmless. |

Commit re-checks everything: the proposal was offered by this hospital and
matches case/patient/conversation, the plan selects this hospital, the hospital
is in service, the patient does not already hold or occupy a bed, a bed is free
and the triage rule still allows the patient.

## Triage rule

`urgent_reserve` beds (default 1) are only for CRITICAL / HIGH patients. For a
LOW / MEDIUM patient the proposal is `suitable=False` once only that many beds
remain. `accepted_priorities` can exclude priorities entirely.

## Safety properties

* Same `commitment_id` again: same `reservation_id`, no second bed.
* Repeated release: harmless. Release of an unknown commitment leaves a
  tombstone, so a delayed commit for it is refused.
* A released, revoked or completed commitment can never be re-activated.
* Two patients competing for the last bed: the first commit wins, the other is
  refused. Proposals alone never hold a bed.

## Updates sent to the Commander (queued, delivered by `flush_updates()`)

* `reservation_revoked` when a capacity change removes a held bed. Least urgent
  patient first, then newest reservation. Carries the original case, patient
  and conversation. The Commander then invalidates the plan and replans.
* `agent_status` from `report_status()`.

## Local operations (not Commander messages)

`set_total_beds(n)`, `mark_full()`, `admit_patient(patient_id)` (handover: held
bed becomes occupied), `discharge_patient(patient_id)`, `report_status(...)`.
Handover is local because the contract has no "handover" update; who calls
`admit_patient` is part of the open change request in
`docs/change_requests/member3_vehicle_tracking.md`.

Tests: `python -m pytest tests/test_hospital_agent.py -v`
