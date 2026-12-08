# Integration API v0.5.0

Academic simulation only. One in-memory Commander per application. Run one Uvicorn worker on localhost. No authentication, durable storage, network agent registration or real dispatch. Do not expose this API publicly. Agent identifiers are validated by the core but are not authenticated credentials.

## Launch

`python -m uvicorn api.main:app --host 127.0.0.1 --port 8000` starts an empty Commander. Register actual agents in Python and inject the instance with `api.main.create_app(commander)` when integrating the team. `python -m uvicorn api.demo:create_demo_app --factory --host 127.0.0.1 --port 8000` starts an interactive demonstration with the real agents (CASE-001, PAT-001), adding `GET /demo/state`, `POST /demo/actions/{action}` and `POST /demo/reset` on that app only. Swagger UI: `/docs`; OpenAPI schema: `/openapi.json`.

## Endpoints

| Method | Path | Response |
|---|---|---|
| GET | /health | Process health, Commander ID, registered agent count (not operational readiness) |
| GET | /agents | agents array |
| GET | /snapshot | Commander snapshot plus environment |
| GET | /environment | closed_segments, revoked_reservations, rescue_progress, processed_updates |
| POST | /incidents | Incident body, created incident (201) |
| GET | /incidents | incidents array |
| GET | /incidents/{case_id} | Incident |
| GET | /incidents/{case_id}/patients/{patient_id} | Patient |
| POST | /incidents/{case_id}/patients/{patient_id}/coordinate | DecisionResult plus confirmed boolean |
| POST | /incidents/{case_id}/patients/{patient_id}/replan | ReplanResult |
| POST | /updates | AgentMessage body; results array |
| GET | /plans | plans array; optional case_id and patient_id |
| GET | /plans/{plan_id} | ResponsePlan plus estimated_total_eta |
| GET | /plans/{plan_id}/health | is_valid and reasons for confirmed plan; 409 otherwise |
| GET | /plans/{plan_id}/commitments | commitments array |
| GET | /tasks | tasks array (bookkeeping only) |
| GET | /events | events, latest_sequence, next_after_sequence |

A new incident starts unsafe with no cleared zones and no patient execution flags. Mitigation updates follow the shared message contract. No endpoint directly changes task execution state or grants physical execution authorization.

## Decisions and errors

Coordinate, replan and update accept an optional query parameter `timeout` greater than zero and at most 60 real seconds per agent exchange; omitted uses core default. This is not a total request deadline. HTTP 200 means the operation returned a domain result, not necessarily a confirmed plan. Inspect `status` (`confirmed`, `blocked`, `recovery_required`, or the replanning statuses from contract v0.4). A successful update can return an empty results list if it requires no replanning or is a duplicate. 404 denotes missing read/coordination resources; 409 duplicate incident or nonconfirmed plan health; 422 malformed input or invalid operational update. Unexpected server errors remain 500.

All returned UUIDs and timestamps are JSON strings. ETA is in simulated minutes; elapsed replanning seconds are real processing time. A confirmed plan is a resource commitment, not a dispatch instruction. In particular, manual_required can leave a previously confirmed plan invalid while its patient custody resources remain held; consult plan health and trace.

## Dashboard polling

`GET /events?after_sequence=0&limit=100` returns an ordered page. For the next poll use `next_after_sequence`, not `latest_sequence`, to avoid skipping events. Limit is 1–500. Optional filters: case_id, patient_id, conversation_id, agent_id, event_type. Reset the cursor if filters change or the server restarts. `/snapshot` includes full histories; use paged events for regular polling. Reads may observe an intermediate state during an asynchronous negotiation; pending records are not confirmed plans. No cross-request transaction snapshot is promised.

## Verification

`python -m pytest tests/test_api.py -v` uses HTTPX ASGITransport with injected mock agents and no live socket. `python -m pytest -q` runs the regression suite. Real-agent integration remains separate. CORS is not enabled; Streamlit's Python HTTP client can access the local server directly. Browser clients on another origin require a separately reviewed CORS configuration.
