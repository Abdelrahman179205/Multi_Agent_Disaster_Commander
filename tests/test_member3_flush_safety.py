"""Flush deadlock safety, scheduling and shutdown for Member 3's integration.

Every potentially blocking await is bounded with asyncio.wait_for, so a
regression fails instead of hanging the suite. Each test also checks that no
background task is left running and no task exception went unhandled.
"""

import asyncio
import gc
import time

import pytest

from common.enums import AgentType
from common.models import Patient

from agents.flush_guard import CommanderBusyError, FlushRefusedError
from agents.member3_integration import (
    IntegrationClosedError,
    PreviousFlushFailedError,
)
from tests.test_communication_integration import IntegratedMockAgent
from tests.test_member3_integration import CASE, PATIENT, carrying_patient, environment

A, B, C = "ZONE-A", "ZONE-B", "ZONE-C"
H1, H2 = "LOCATION-HOSP-01", "LOCATION-HOSP-02"
S1 = "STATION-AMB-01"
PROMPT = 0.5          # "promptly": well under the router's 5 s timeout
BOUND = 5             # upper bound for anything that should finish

PATHS = {
    "Member3Integration.flush": lambda m: m.flush(),
    "RouteSupervisor.flush": lambda m: m.supervisor.flush(),
    "RoadTrafficAgent.flush_updates": lambda m: m.road.flush_updates(),
    "AmbulanceFleet.flush_updates": lambda m: m.fleet.flush_updates(),
    "EmergencyVehicleAgent.flush_updates": lambda m: m.fleet.get("AMB-02").flush_updates(),
}


# ==================================================
# Helpers
# ==================================================

class TaskHygiene:
    """Captures unhandled loop exceptions and finds leaked background tasks."""

    def __init__(self):
        self.errors = []
        asyncio.get_running_loop().set_exception_handler(
            lambda loop, context: self.errors.append(context.get("message")))

    async def assert_clean(self):
        await asyncio.sleep(0)
        gc.collect()
        await asyncio.sleep(0)
        leaked = [t for t in asyncio.all_tasks()
                  if t is not asyncio.current_task() and not t.done()]
        assert leaked == [], f"leaked background tasks: {leaked}"
        assert self.errors == [], f"unhandled task exceptions: {self.errors}"


def queue_updates(member3):
    """One road update and two ambulance status updates, all harmless."""
    member3.road.close_road(B, H1, case_id=CASE)
    amb2 = member3.fleet.get("AMB-02")
    amb2.mark_out_of_service("check", case_id=CASE)
    amb2.restore_service(case_id=CASE)


async def call_promptly(make_call):
    """Run a flush call; return (exception or None, elapsed seconds)."""
    start = time.perf_counter()
    try:
        await asyncio.wait_for(make_call(), timeout=2)
        error = None
    except Exception as exc:                      # noqa: BLE001 - recorded for assertions
        error = exc
    return error, time.perf_counter() - start


class LockHolder:
    """A different task that holds the Commander decision lock until released."""

    def __init__(self, commander):
        self.commander = commander
        self.holding = asyncio.Event()
        self.release = asyncio.Event()
        self.task = None

    async def __aenter__(self):
        async def hold():
            async with self.commander.decision._lock:
                self.holding.set()
                await self.release.wait()
        self.task = asyncio.create_task(hold())
        await asyncio.wait_for(self.holding.wait(), timeout=BOUND)
        return self

    async def __aexit__(self, *exc):
        self.release.set()
        await asyncio.wait_for(self.task, timeout=BOUND)


# ==================================================
# 1. Refusal from the task that owns the lock (inside Commander operations)
# ==================================================

def hook_hospital(commander, member3, make_call, *, when):
    hospital = commander.registry.get("HOSP-02")
    original = hospital.handle_message
    seen = {}

    async def hook(message):
        if when(message) and "result" not in seen:
            seen["locked"] = commander.decision._lock.locked()
            seen["result"] = await call_promptly(lambda: make_call(member3))
        return await original(message)

    hospital.handle_message = hook
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize("path", list(PATHS))
@pytest.mark.parametrize("context", ["commit_exchange", "negotiation_subtask"])
async def test_every_flush_path_refuses_inside_coordinate(path, context):
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    when = ((lambda m: m.payload.get("action") == "commit") if context == "commit_exchange"
            else (lambda m: m.message_type.value == "request_for_proposals"))
    seen = hook_hospital(commander, member3, PATHS[path], when=when)

    start = time.perf_counter()
    result = await asyncio.wait_for(commander.coordinate_patient(CASE, PATIENT), timeout=BOUND)
    error, elapsed = seen["result"]

    assert seen["locked"] is True                             # the caller's chain owns it
    assert isinstance(error, FlushRefusedError), (path, error)
    assert "decision is in progress" in str(error)
    assert elapsed < PROMPT
    assert result.confirmed and time.perf_counter() - start < 2   # no 5 s router stall
    assert member3.road.outbox and member3.fleet.get("AMB-02").outbox   # nothing lost
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", list(PATHS))
async def test_every_flush_path_refuses_inside_process_update(path):
    hygiene = TaskHygiene()
    commander, member3 = environment()
    await asyncio.wait_for(commander.coordinate_patient(CASE, PATIENT), timeout=BOUND)
    (closure,) = member3.road.close_road(A, C)                 # affects the plan
    queue_updates(member3)
    seen = hook_hospital(commander, member3, PATHS[path],
                         when=lambda m: m.payload.get("action") == "release")
    results = await asyncio.wait_for(commander.process_update(closure), timeout=BOUND)
    error, elapsed = seen["result"]
    assert isinstance(error, FlushRefusedError) and elapsed < PROMPT
    assert [r.status for r in results] == ["replanned"]
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", list(PATHS))
async def test_every_flush_path_refuses_inside_replan_patient(path):
    hygiene = TaskHygiene()
    commander, member3 = environment()
    await asyncio.wait_for(commander.coordinate_patient(CASE, PATIENT), timeout=BOUND)
    closures = []
    for origin in (S1, B, C, H2):                              # nobody can reach ZONE-A
        closures += member3.road.close_road(origin, A)
    for message in closures:
        await asyncio.wait_for(commander.process_update(message), timeout=BOUND)
    reopened = member3.road.open_road(C, A)
    await asyncio.wait_for(commander.process_update(reopened[0]), timeout=BOUND)
    member3.road.outbox.clear()                                # all delivered above
    queue_updates(member3)
    seen = hook_hospital(commander, member3, PATHS[path],
                         when=lambda m: m.message_type.value == "request_for_proposals")
    result = await asyncio.wait_for(commander.replan_patient(CASE, PATIENT), timeout=BOUND)
    error, elapsed = seen["result"]
    assert isinstance(error, FlushRefusedError) and elapsed < PROMPT
    assert result.status == "replanned"
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


# ==================================================
# 2. Refusal from inside message handling
# ==================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("path", list(PATHS))
@pytest.mark.parametrize("handler", ["ROAD-01", "AMB-01", "AMB-02"])
async def test_every_flush_path_refuses_inside_member3_message_handling(path, handler):
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    agent = commander.registry.get(handler)
    me = asyncio.current_task()
    agent._handling += 1                     # exactly what handle_message records
    agent._handling_tasks.append(me)
    try:
        error, elapsed = await call_promptly(lambda: PATHS[path](member3))
    finally:
        agent._handling_tasks.remove(me)
        agent._handling -= 1
    assert isinstance(error, FlushRefusedError), (path, error)
    assert "handle_message" in str(error) and elapsed < PROMPT
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_handling_in_another_task_does_not_block_this_task():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    road, other = member3.road, asyncio.create_task(asyncio.sleep(0.01))
    road._handling += 1
    road._handling_tasks.append(other)       # ROAD-01 busy in a different task
    try:
        result = await asyncio.wait_for(member3.flush(), timeout=BOUND)
    finally:
        road._handling_tasks.remove(other)
        road._handling -= 1
    await other
    assert result.road == [[]] and member3.road.outbox == []
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


# ==================================================
# 3. Waiting safely when a different task owns the lock
# ==================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("path", list(PATHS))
async def test_every_flush_path_waits_while_another_task_holds_the_lock(path):
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    async with LockHolder(commander):
        flush = asyncio.create_task(PATHS[path](member3))
        await asyncio.sleep(0.05)
        assert not flush.done()                              # waiting, not refused
    await asyncio.wait_for(flush, timeout=BOUND)
    snapshot = commander.decision.updates.snapshot()
    if path in ("Member3Integration.flush", "RouteSupervisor.flush",
                "RoadTrafficAgent.flush_updates"):
        assert member3.road.outbox == [] and [B, H1] in snapshot["closed_segments"]
    if path != "RoadTrafficAgent.flush_updates":
        assert member3.fleet.get("AMB-02").outbox == []
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


# ==================================================
# 4. No local review or mission mutation during a Commander decision
# ==================================================

@pytest.mark.asyncio
async def test_supervisor_flush_reviews_only_after_the_decision_ends():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    member3.road.network.close_road(C, H2)          # change roads without any review
    calls = []
    original = member3.supervisor._review

    def spy(**kwargs):
        calls.append(holder.release.is_set())
        return original(**kwargs)

    member3.supervisor._review = spy
    holder = LockHolder(commander)
    async with holder:
        flush = asyncio.create_task(member3.supervisor.flush())
        await asyncio.sleep(0.05)
        assert calls == [] and not flush.done()
        assert amb.mission.transport_route == ["ZONE-A", C, H2]    # untouched
    result = await asyncio.wait_for(flush, timeout=BOUND)
    assert calls == [True]                                       # only after release
    assert [r.outcome for r in result.reviews] == ["rerouted"]
    assert amb.mission.transport_route == ["ZONE-A", H2]
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_road_change_during_a_decision_defers_review_to_next_flush():
    hygiene = TaskHygiene()
    commander, member3 = environment(rescue_teams=("RES-01", "RES-02"))
    plan, amb = await carrying_patient(commander, member3)
    commander.state.add_patient(CASE, Patient(patient_id="PAT-002", priority="high", location=A))
    seen = {}

    def hook_for(hospital):
        original = hospital.handle_message

        async def hook(message):
            if message.payload.get("action") == "commit" and "reviews" not in seen:
                _, seen["reviews"] = member3.supervisor.close_road(C, H2)
                seen["route"] = list(amb.mission.transport_route)
                with pytest.raises(CommanderBusyError):
                    member3.supervisor.review()
            return await original(message)
        return hook

    for hospital_id in ("HOSP-01", "HOSP-02"):
        hospital = commander.registry.get(hospital_id)
        hospital.handle_message = hook_for(hospital)
    await asyncio.wait_for(commander.coordinate_patient(CASE, "PAT-002"), timeout=BOUND)
    assert seen["reviews"] == [] and seen["route"] == [A, C, H2]  # nothing changed mid-decision
    assert member3.supervisor.review_pending
    result = await asyncio.wait_for(member3.flush(), timeout=BOUND)
    assert not member3.supervisor.review_pending
    assert amb.mission.transport_route == [A, H2]
    assert member3.consistency_problems() == []
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


# ==================================================
# 5. Scheduling: deduplication, observable failures, retry
# ==================================================

@pytest.mark.asyncio
async def test_repeated_scheduling_creates_one_pending_task():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    async with LockHolder(commander) as holder:
        tasks = {id(member3.schedule_flush()) for _ in range(5)}
        assert len(tasks) == 1
        pending = [t for t in asyncio.all_tasks()
                   if not t.done() and t not in (asyncio.current_task(), holder.task)]
        # The scheduled flush plus at most its one in-flight Commander delivery.
        assert 1 <= len(pending) <= 2
    result = await asyncio.wait_for(member3._scheduled, timeout=BOUND)
    assert result.road == [[]] and member3.queued_updates() == 0
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_scheduled_failure_is_observable_and_updates_stay_retryable():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    member3.road.close_road(B, H1, case_id=CASE)
    real = commander.process_update

    async def unreachable(message, **kwargs):
        raise ConnectionError("Commander unreachable")

    commander.process_update = unreachable
    task = member3.schedule_flush()
    for _ in range(50):                                 # nobody awaits the task itself
        if task.done():
            break
        await asyncio.sleep(0.01)
    assert isinstance(member3.last_flush_error, ConnectionError)
    assert len(member3.flush_errors) == 1
    assert len(member3.road.outbox) == 1                # retained for retry

    with pytest.raises(PreviousFlushFailedError):       # never silently replaced
        member3.schedule_flush()
    assert isinstance(member3.clear_flush_error(), ConnectionError)
    commander.process_update = real
    result = await asyncio.wait_for(member3.schedule_flush(), timeout=BOUND)
    assert result.road == [[]] and member3.road.outbox == []
    assert [B, H1] in commander.decision.updates.snapshot()["closed_segments"]
    del task
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()                         # no "exception never retrieved"


# ==================================================
# 6. close()
# ==================================================

@pytest.mark.asyncio
async def test_close_cancels_unstarted_schedule_and_keeps_queued_updates():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    queue_updates(member3)
    before = member3.queued_updates()
    member3.schedule_flush()                              # not started yet
    remaining = await asyncio.wait_for(member3.close(), timeout=BOUND)
    assert remaining == before == 3
    assert commander.decision.updates.snapshot()["processed_updates"] == 0
    with pytest.raises(IntegrationClosedError):
        member3.schedule_flush()
    with pytest.raises(IntegrationClosedError):
        await member3.flush()
    with pytest.raises(IntegrationClosedError):           # lower-level paths too
        await asyncio.wait_for(member3.road.flush_updates(), timeout=BOUND)
    assert member3.queued_updates() == before
    assert await asyncio.wait_for(member3.close(), timeout=BOUND) == before   # idempotent
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_close_waits_for_in_flight_delivery_and_never_aborts_it():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    member3.road.close_road(B, H1, case_id=CASE)
    async with LockHolder(commander):
        member3.schedule_flush()
        await asyncio.sleep(0.05)                          # delivery waits for the lock
        closing = asyncio.create_task(member3.close())
        await asyncio.sleep(0.05)
        assert member3.closed and not closing.done()
        with pytest.raises(IntegrationClosedError):
            member3.schedule_flush()
    await asyncio.wait_for(closing, timeout=BOUND)
    # The in-flight delivery finished inside the Commander; the message stays
    # queued (its flush was cancelled), and re-sending it would be ignored.
    assert [B, H1] in commander.decision.updates.snapshot()["closed_segments"]
    assert len(member3.road.outbox) == 1
    assert await commander.process_update(member3.road.outbox[0]) == []
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_close_refuses_inside_a_commander_operation():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    seen = hook_hospital(commander, member3, lambda m: m.close(),
                         when=lambda m: m.payload.get("action") == "commit")
    result = await asyncio.wait_for(commander.coordinate_patient(CASE, PATIENT), timeout=BOUND)
    error, elapsed = seen["result"]
    assert isinstance(error, FlushRefusedError) and elapsed < PROMPT
    assert result.confirmed and not member3.closed
    await asyncio.wait_for(member3.close(), timeout=BOUND)
    await hygiene.assert_clean()


@pytest.mark.asyncio
async def test_full_lifecycle_leaves_no_background_tasks():
    hygiene = TaskHygiene()
    commander, member3 = environment()
    plan, amb = await carrying_patient(commander, member3)
    member3.supervisor.close_road(C, H2)
    await asyncio.wait_for(member3.schedule_flush(), timeout=BOUND)
    amb.arrive_at_hospital(); amb.complete_handover()
    await asyncio.wait_for(member3.flush(), timeout=BOUND)
    assert await asyncio.wait_for(member3.close(), timeout=BOUND) == 0
    await hygiene.assert_clean()
