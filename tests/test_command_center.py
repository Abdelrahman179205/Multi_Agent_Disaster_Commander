"""Presentation runtime tests: real agents, actual plan completion, map data."""
import pytest
from simulation.command_center import CommandCenter
from dashboard.command_center_view import map_svg


async def until(runtime, action, limit=45):
    for _ in range(limit):
        if runtime.next_action()==action: return
        next_step=runtime.next_action()
        assert next_step, runtime.snapshot()["health"]
        await runtime.perform(next_step)
    pytest.fail(f"Did not reach {action}")


@pytest.mark.asyncio
async def test_two_patients_delivered_without_simulated_rescue():
    r=CommandCenter()
    try:
        await r.perform("report_incident",patients=2)
        await until(r,None)
        snap=r.snapshot()
        assert len(r.patients())==2 and all(p.delivered for p in r.patients())
        assert sum(h["occupied_beds"] for h in snap["hospitals"])==2
        assert len([p for p in snap["plans"] if p["status"]=="completed"])==2
        assert all(c["status"]=="released" for c in snap["commitments"])
        assert not snap["consistency_problems"] and not snap["rescue"]["rejected_updates"]
        assert not any(e["event_type"]=="rescue_ready" for e in snap["events"])
        assert any(e["event_type"]=="rescue_status_updated" for e in snap["events"])
    finally: await r.close()


@pytest.mark.asyncio
async def test_capacity_loss_uses_replacement_and_delivers():
    r=CommandCenter()
    try:
        await r.perform("report_incident",patients=1)
        await r.perform("coordinate")
        old=r.plan()
        await r.perform("hospital_full")
        assert r.plan() and r.plan().hospital.agent_id!=old.hospital.agent_id
        await until(r,None)
        assert r.patients()[0].delivered
    finally: await r.close()


@pytest.mark.asyncio
async def test_route_closure_in_transit_and_confirmed_movement_map():
    r=CommandCenter()
    try:
        await r.perform("report_incident",patients=1)
        await until(r,"arrive_at_hospital")
        old=r.plan()
        await r.perform("close_road")
        assert r.plan().plan_id==old.plan_id
        assert r.next_action()=="arrive_at_hospital"
        before=r.snapshot()
        assert "BLOCKED" in map_svg(before)
        assert before["environment"]["transport_routes"][0]["revision"]>=1
        after=await r.perform("arrive_at_hospital")
        assert "animateMotion" in map_svg(after,before)
        await r.perform("handover")
        assert r.patients()[0].delivered
    finally: await r.close()


@pytest.mark.asyncio
async def test_breakdown_stops_automatic_progress_without_dropping_patient():
    r=CommandCenter()
    try:
        await r.perform("report_incident",patients=1)
        await until(r,"arrive_at_hospital")
        await r.perform("ambulance_failure")
        assert r.next_action() is None
        assert r.ambulance(r.plan()).mission.patient_on_board
        assert not r.patients()[0].delivered
        with pytest.raises(ValueError): await r.perform("handover")
    finally: await r.close()


@pytest.mark.asyncio
async def test_api_reset_and_bad_actions():
    import httpx
    from api.command_center import create_command_center_app
    app=create_command_center_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            assert (await client.get("/health")).json()["service"]=="command_center"
            assert (await client.post("/command-center/action",json={"action":"handover"})).status_code==409
            assert (await client.post("/command-center/action",json={"action":"report_incident","patients":1})).status_code==200
            assert (await client.post("/command-center/reset")).json()["next_action"]=="report_incident"
