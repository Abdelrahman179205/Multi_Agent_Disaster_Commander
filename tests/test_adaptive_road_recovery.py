"""Road closure during rescue or approach must preserve a feasible mission."""
import pytest
from common.enums import TaskStatus
from simulation.command_center import CommandCenter
from tests.test_command_center import until


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["rescue_progress", "complete_extraction", "depart", "arrive_at_pickup", "load_patient", "arrive_at_hospital"])
async def test_detour_does_not_interrupt_active_response(stage):
    r = CommandCenter()
    try:
        await r.perform("report_incident", patients=1)
        await until(r, stage)
        old = r.plan()
        ambulance = r.ambulance(old)
        old_nodes = ambulance.remaining_nodes()
        blocked = next(e for e in zip(old_nodes, old_nodes[1:]) if r.member3.road.network.is_usable(*e))
        await r.perform("close_road")
        assert blocked in r.member3.road.network.closed_segments
        assert r.plan() and r.plan().plan_id == old.plan_id
        assert r.ambulance(old).mission.route_revision >= 1
        nodes = r.ambulance(old).remaining_nodes()
        assert blocked not in set(zip(nodes, nodes[1:]))
        assert r.commander.replanning.monitor.assess(old.plan_id).is_valid
        assert r.next_action() == stage
        assert all(c.status == "accepted" for c in r.commander.state.list_commitments(old.plan_id))
        await until(r, None)
        assert r.patients()[0].delivered
        assert r.commander.state.get_plan(old.plan_id).status == TaskStatus.COMPLETED
        assert blocked in r.member3.road.network.closed_segments
        assert not r.rescue.rejected_updates
        print(f"{stage}: detour selected; road stayed closed; patient delivered")
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_no_route_still_protects_custody():
    r = CommandCenter()
    try:
        await r.perform("report_incident", patients=1)
        await until(r, "arrive_at_hospital")
        old = r.plan()
        for _ in range(12):
            if r.next_action() is None:
                break
            await r.perform("close_road")
        assert r.next_action() is None
        assert r.ambulance(old).mission.patient_on_board
        assert not r.patients()[0].delivered
        assert r.ambulance(old).mission.route_blocked
        assert "reopen_roads" in r.disruptions()
        await r.perform("reopen_roads")
        assert r.next_action() == "arrive_at_hospital"
        await until(r, None)
        assert r.patients()[0].delivered
    finally:
        await r.close()
