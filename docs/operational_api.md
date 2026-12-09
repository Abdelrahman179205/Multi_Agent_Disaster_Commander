# Operational simulation API (Member 1 integration)

Run from the project root in the existing virtual environment:

```powershell
python -m uvicorn api.operational:create_operational_demo_app --factory --host 127.0.0.1 --port 8000
```

Use `/docs` for OpenAPI. This demo uses the real agents of all five members:
mitigation, rescue, vehicles, road and hospitals. It does not replace the
existing `api.main`; the Streamlit dashboard uses `api.demo`.

| Method | Path | Body |
|---|---|---|
| GET | /health | none |
| GET | /snapshot | none |
| POST | /simulation/start | `{"patients": 2}` (1–3, once per runtime) |
| POST | /simulation/patients/{patient_id}/coordinate | none |
| POST | /simulation/patients/{patient_id}/retry | none |
| POST | /simulation/plans/{plan_id}/advance | `{"action":"depart"}` (also arrive_at_pickup, load_patient, arrive_at_hospital) |
| POST | /simulation/plans/{plan_id}/rescue-extraction | none (real rescue team begins and completes extraction) |
| POST | /simulation/plans/{plan_id}/handover | none |
| POST | /simulation/roads | `{"origin":"ZONE-A","destination":"ZONE-C","closed":true}` |
| POST | /simulation/hospitals/{hospital_id}/full | none |
| POST | /simulation/ambulances/{ambulance_id}/breakdown | none |
| POST | /simulation/flush | none |

All commands and snapshots share an outer runtime lock, distinct from the
Commander's decision lock. Agent outboxes are flushed outside the decision
lock, then drivable post-pickup routes are reconciled. Blocked/interrupted
missions retain custody and are reported as skipped. `update_results` is the
history of effects during a command; `plan_health` reports the current state
after reconciliation. For example a transient manual_required report can be
followed by a healthy route after local rerouting. Inspect both.

No raw message injection or low-level mutation endpoints are exposed here.
Actions are explicit simulation steps, not timed physical operations. There
is no background scheduler, automatic road-reopening retry, authentication,
durability, cross-process support or transactional rollback across agents.
A command can fail after local mutation; inspect `/snapshot` and reconcile
before retrying. Hospital admission cleanup is explicitly retryable through
the handover endpoint. Restart the one-worker localhost server to reset the
scenario. Do not expose this academic API publicly.
