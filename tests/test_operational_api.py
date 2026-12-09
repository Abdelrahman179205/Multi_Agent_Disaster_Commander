"""HTTP-level integration against all five real agents."""
from contextlib import asynccontextmanager
import httpx
import pytest
from api.operational import create_operational_demo_app


@asynccontextmanager
async def client():
    app = create_operational_demo_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as api:
            yield api, app.state.runtime


async def post(api, path, body=None):
    response = await api.post(path, json=body) if body is not None else await api.post(path)
    assert response.status_code == 200, response.text
    return response.json()


async def prepare(api, patients=1):
    await post(api, "/simulation/start", {"patients": patients})
    result = await post(api, "/simulation/patients/PAT-001/coordinate")
    assert result["decision"]["status"] == "confirmed"
    return result["decision"]["plan"]


def root(plan):
    return "/simulation/plans/" + plan["plan_id"]


async def carrying(api, plan):
    for action in ("depart", "arrive_at_pickup"):
        await post(api, root(plan) + "/advance", {"action": action})
    ready = await post(api, root(plan) + "/rescue-extraction")
    assert ready["patient"]["extracted"] and ready["patient"]["ready_for_transport"]
    return await post(api, root(plan) + "/advance", {"action": "load_patient"})


@pytest.mark.asyncio
async def test_runtime_start_and_single_initialization():
    async with client() as (api, runtime):
        assert (await api.get("/health")).json()["registered_agents"] == 7
        assert (await api.post("/simulation/patients/PAT-001/coordinate")).status_code == 409
        data = await post(api, "/simulation/start", {"patients": 2})
        assert data["scenario_status"] == "ready"
        assert len(runtime.commander.state.get_incident("CASE-001").patients) == 2
        assert (await api.post("/simulation/start", json={"patients": 1})).status_code == 409
    assert runtime.closed and runtime.member3.closed


@pytest.mark.asyncio
async def test_http_delivery_and_second_patient():
    async with client() as (api, runtime):
        plan = await prepare(api, 2)
        loaded = await carrying(api, plan)
        assert loaded["updates"]["reconciled_routes"][0]["revision"] == 0
        arrived = await post(api, root(plan) + "/advance", {"action": "arrive_at_hospital"})
        assert arrived["updates"]["reconciled_routes"][0]["remaining_eta"] == 0
        outcome = await post(api, root(plan) + "/handover")
        assert outcome["handover"]["status"] == "completed"
        assert runtime.commander.state.get_patient("CASE-001", "PAT-001").delivered
        assert runtime.member4.hospital(plan["hospital"]["agent_id"]).occupied_beds == 1
        assert all(c.status == "released" for c in runtime.commander.state.list_commitments())
        second = await post(api, "/simulation/patients/PAT-002/coordinate")
        assert second["decision"]["status"] == "confirmed"
        assert second["decision"]["plan"]["rescue"]["agent_id"] == plan["rescue"]["agent_id"]
        assert (await api.get("/snapshot")).status_code == 200


@pytest.mark.asyncio
async def test_http_road_closure_before_extraction_replans():
    async with client() as (api, runtime):
        plan = await prepare(api)
        a, b = plan["route"]["transport_route"][:2]
        data = await post(api, "/simulation/roads", {"origin": a, "destination": b, "closed": True})
        assert [r["status"] for r in data["update_results"]] == ["replanned"]
        assert data["update_results"][0]["plan"]["plan_id"] != plan["plan_id"]
        assert not runtime.member3.consistency_problems()


@pytest.mark.asyncio
async def test_http_in_transit_reroute_reconciled_automatically():
    async with client() as (api, runtime):
        plan = await prepare(api)
        await carrying(api, plan)
        a, b = plan["route"]["transport_route"][:2]
        data = await post(api, "/simulation/roads", {"origin": a, "destination": b, "closed": True})
        assert data["reconciled_routes"][0]["revision"] == 1
        assert data["plan_health"][0]["is_valid"]
        assert runtime.member3.fleet.get(plan["vehicle"]["agent_id"]).mission.patient_on_board
        assert all(c.status == "accepted" for c in runtime.commander.state.list_commitments())


@pytest.mark.asyncio
async def test_http_hospital_capacity_loss_replans():
    async with client() as (api, runtime):
        plan = await prepare(api)
        hospital = plan["hospital"]["agent_id"]
        data = await post(api, "/simulation/hospitals/" + hospital + "/full")
        assert [r["status"] for r in data["update_results"]] == ["replanned"]
        assert data["update_results"][0]["plan"]["hospital"]["agent_id"] != hospital
        assert runtime.member4.hospital(hospital).held_beds == 0


@pytest.mark.asyncio
async def test_http_breakdown_retains_custody():
    async with client() as (api, runtime):
        plan = await prepare(api)
        await carrying(api, plan)
        vehicle = plan["vehicle"]["agent_id"]
        data = await post(api, "/simulation/ambulances/" + vehicle + "/breakdown")
        assert any(r["status"] == "manual_required" for r in data["update_results"])
        assert data["skipped_routes"] and not data["plan_health"][0]["is_valid"]
        assert runtime.member3.fleet.get(vehicle).mission.patient_on_board
        assert all(c.status == "accepted" for c in runtime.commander.state.list_commitments())


@pytest.mark.asyncio
async def test_http_invalid_actions_and_unknown_ids():
    async with client() as (api, runtime):
        assert (await api.post("/simulation/start", json={"patients": True})).status_code == 422
        plan = await prepare(api)
        assert (await api.post(root(plan) + "/advance", json={"action": "invalid"})).status_code == 422
        assert (await api.post(root(plan) + "/handover")).status_code == 409
        assert (await api.post("/simulation/patients/UNKNOWN/coordinate")).status_code == 404
        assert not runtime.commander.state.get_patient("CASE-001", "PAT-001").delivered
        assert sum(h.occupied_beds for h in runtime.member4.hospitals) == 0


@pytest.mark.asyncio
async def test_http_runtime_isolation():
    async with client() as (first, _), client() as (second, _):
        await prepare(first)
        assert (await second.get("/health")).json()["scenario_status"] == "not_started"
        snapshot = (await second.get("/snapshot")).json()
        assert snapshot["plans"] == [] and snapshot["incidents"] == []
        assert (await second.post("/updates", json={})).status_code == 404
