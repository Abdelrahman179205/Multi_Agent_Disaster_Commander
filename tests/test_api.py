import httpx
import pytest

from api.main import create_app
from tests.test_decision import setup
from tests.test_replanning import close_pickup

ROOT = "/incidents/CASE-001/patients/PAT-001"


def client(commander=None):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(commander)),
                             base_url="http://test")


def new_incident():
    return {"case_id": "NEW-001", "description": "Training incident", "location": "ZONE-B",
            "patients": [{"patient_id": "PAT-NEW", "priority": "high", "location": "ZONE-B"}]}


@pytest.mark.asyncio
async def test_empty_app_and_isolation():
    async with client() as first, client() as second:
        assert (await first.get("/health")).json()["registered_agents"] == 0
        assert (await first.post("/incidents", json=new_incident())).status_code == 201
        assert (await second.get("/incidents")).json() == {"incidents": []}


@pytest.mark.asyncio
async def test_create_read_incident_and_patient():
    async with client() as api:
        assert (await api.post("/incidents", json=new_incident())).status_code == 201
        incident = (await api.get("/incidents/NEW-001")).json()
        assert incident["hazard_status"] == "unsafe"
        assert (await api.get("/incidents")).json()["incidents"] == [incident]
        patient = (await api.get("/incidents/NEW-001/patients/PAT-NEW")).json()
        assert patient["priority"] == "high" and not patient["extracted"]


@pytest.mark.asyncio
async def test_duplicate_incident_conflict():
    async with client() as api:
        assert (await api.post("/incidents", json=new_incident())).status_code == 201
        assert (await api.post("/incidents", json=new_incident())).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["safe", "progress", "duplicate_patient", "bad_schema"])
async def test_invalid_initial_incident(kind):
    data = new_incident()
    if kind == "safe":
        data.update(hazard_status="safe", safe_zones=["ZONE-B"])
    elif kind == "progress":
        data["patients"][0]["extracted"] = True
    elif kind == "duplicate_patient":
        data["patients"].append(data["patients"][0].copy())
    else:
        del data["case_id"]
    async with client() as api:
        assert (await api.post("/incidents", json=data)).status_code == 422
        assert (await api.get("/incidents")).json()["incidents"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [
    ("GET", "/incidents/MISSING"),
    ("GET", "/incidents/CASE-001/patients/MISSING"),
    ("POST", "/incidents/CASE-001/patients/MISSING/coordinate"),
    ("GET", "/plans/00000000-0000-0000-0000-000000000001"),
])
async def test_missing_resource(method, path):
    async with client(setup()) as api:
        assert (await api.request(method, path)).status_code == 404


@pytest.mark.asyncio
async def test_coordinate_and_plan_reads():
    commander = setup()
    async with client(commander) as api:
        response = await api.post(ROOT + "/coordinate")
        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "confirmed" and result["confirmed"]
        plan = result["plan"]
        assert plan["estimated_total_eta"] == 18
        assert (await api.get("/plans", params={"case_id": "CASE-001"})).json()["plans"] == [plan]
        path = "/plans/" + plan["plan_id"]
        assert (await api.get(path)).json() == plan
        assert (await api.get(path + "/health")).json()["is_valid"]
        commitments = (await api.get(path + "/commitments")).json()["commitments"]
        assert len(commitments) == 4 and all(c["status"] == "accepted" for c in commitments)
        assert next(c for c in commitments if c["agent"] == "hospital")["reservation_id"]


@pytest.mark.asyncio
async def test_blocked_decision_is_domain_result():
    async with client() as api:
        await api.post("/incidents", json=new_incident())
        response = await api.post("/incidents/NEW-001/patients/PAT-NEW/coordinate")
        assert response.status_code == 200
        assert response.json()["status"] == "blocked"
        assert response.json()["plan"] is None


@pytest.mark.asyncio
async def test_repeated_coordination_and_explicit_replan():
    async with client(setup()) as api:
        first = (await api.post(ROOT + "/coordinate")).json()
        second = (await api.post(ROOT + "/coordinate")).json()
        assert second["reused"] and first["plan"]["plan_id"] == second["plan"]["plan_id"]
        retry = (await api.post(ROOT + "/replan")).json()
        assert retry["status"] == "unchanged"
        assert retry["plan"]["plan_id"] == first["plan"]["plan_id"]


@pytest.mark.asyncio
async def test_update_replans_and_records_environment():
    commander = setup()
    async with client(commander) as api:
        first = (await api.post(ROOT + "/coordinate")).json()["plan"]
        old = commander.state.list_plans()[0]
        message = close_pickup(commander, old).model_dump(mode="json")
        response = await api.post("/updates", json=message)
        assert response.status_code == 200
        result, = response.json()["results"]
        assert result["status"] == "replanned" and result["old_plan_id"] == first["plan_id"]
        assert result["plan"]["vehicle"]["agent_id"] == "AMB-02"
        assert result["elapsed_seconds"] >= 0
        previous = (await api.get("/plans/" + first["plan_id"])).json()
        assert previous["status"] == "failed"
        assert (await api.get("/plans/" + first["plan_id"] + "/health")).status_code == 409
        assert (await api.post("/updates", json=message)).json() == {"results": []}
        env = (await api.get("/environment")).json()
        assert env["closed_segments"] == [old.route.pickup_route[:2]]


@pytest.mark.asyncio
async def test_invalid_update_rejected_without_mutation():
    commander = setup()
    async with client(commander) as api:
        await api.post(ROOT + "/coordinate")
        message = close_pickup(commander, commander.state.list_plans()[0]).model_dump(mode="json")
        message["agent_id"] = "UNKNOWN"
        assert (await api.post("/updates", json=message)).status_code == 422
        assert (await api.get("/environment")).json()["closed_segments"] == []


@pytest.mark.asyncio
async def test_event_pagination_and_filtering():
    async with client(setup()) as api:
        await api.post(ROOT + "/coordinate")
        a = (await api.get("/events", params={"limit": 5})).json()
        b = (await api.get("/events", params={"limit": 5, "after_sequence": a["next_after_sequence"]})).json()
        assert len(a["events"]) == len(b["events"]) == 5
        assert a["events"][-1]["sequence"] < b["events"][0]["sequence"]
        selected = (await api.get("/events", params={"event_type": "plan_confirmed"})).json()
        assert len(selected["events"]) == 1
        assert selected["latest_sequence"] >= selected["next_after_sequence"]


@pytest.mark.asyncio
async def test_dashboard_snapshot_and_agents():
    async with client(setup()) as api:
        await api.post(ROOT + "/coordinate")
        snapshot = (await api.get("/snapshot")).json()
        assert len(snapshot["agents"]) == 6
        assert len(snapshot["plans"]) == 1
        assert len(snapshot["commitments"]) == 4
        assert snapshot["environment"]["closed_segments"] == []
        assert (await api.get("/agents")).json()["agents"] == snapshot["agents"]
        assert (await api.get("/tasks")).json()["tasks"] == snapshot["tasks"]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [ROOT + "/coordinate?timeout=0", "/events?limit=0", "/events?after_sequence=-1", "/plans/not-a-uuid"])
async def test_invalid_parameters(path):
    async with client(setup()) as api:
        method = "POST" if "/coordinate" in path else "GET"
        assert (await api.request(method, path)).status_code == 422
