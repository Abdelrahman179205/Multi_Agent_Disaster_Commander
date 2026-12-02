"""Deadlock guard for Member 3's update flushing.

Why it exists
-------------
The Commander processes operational updates (process_update) under the same
asyncio lock it holds during coordinate_patient, replan_patient and
process_update. Awaiting update delivery from code that runs *inside* one of
those operations would wait on a lock that its own call chain already holds.

What it decides
---------------
For each flush or local review, FlushGuard.check() refuses promptly
(FlushRefusedError) when:

1. the current task is inside a Member 3 agent's handle_message, or
2. a Commander decision is in progress AND the current call chain runs
   inside Commander or API code (it is part of the operation that holds the
   lock).

When a *different* task holds the lock, check() passes and delivery simply
waits for the lock, which is safe.

How ownership is determined (and its limits)
--------------------------------------------
asyncio.Lock records no owner, and the Commander has no public "is this
task inside a decision" API. The guard therefore inspects the active call
chain (inspect.currentframe) for frames from the ``commander.`` or ``api.``
packages. This is read-only and needs no Commander change. It covers every
Commander operation, including handler calls from the negotiation's
concurrent sub-tasks (their chain runs through commander.negotiation).

Limits, documented on purpose:
* Code that acquires ``commander.decision._lock`` directly, outside the
  Commander and API packages, is not recognised as the owner. The
  integration's flush() adds a timeout so even that case fails instead of
  hanging (see Member3Integration).
* The router runs agent handlers in the caller's task on Python 3.12+
  (asyncio.wait_for no longer creates a task), which the project targets.
  On Python 3.11, wait_for runs the handler in a separate task whose chain
  does not include Commander frames; only Member 3's own handlers and the
  integration timeout would protect that case.
* If frame inspection is unavailable (non-CPython), the guard assumes the
  caller owns any held lock and refuses.
"""

import asyncio
import inspect
from contextlib import asynccontextmanager

OWNER_MODULE_PREFIXES = ("commander.", "api.")


class FlushRefusedError(RuntimeError):
    """A flush or review would deadlock, or would mutate state mid-decision."""


class CommanderBusyError(RuntimeError):
    """A local route review was requested while a Commander decision is running."""


def handling_in_current_task(agent) -> bool:
    """True if ``agent`` is handling a message in the current task.

    A positive counter without recorded tasks (set manually) is treated as
    "this task", which is the conservative choice.
    """
    if not getattr(agent, "_handling", 0):
        return False
    tasks = getattr(agent, "_handling_tasks", None)
    if not tasks:
        return True
    try:
        current = asyncio.current_task()
    except RuntimeError:
        current = None
    return current in tasks


def call_chain_inside_commander() -> bool:
    """True if any active frame belongs to the Commander or API packages."""
    frame = inspect.currentframe()
    if frame is None:
        return True                       # cannot tell: assume the worst
    try:
        while frame is not None:
            name = frame.f_globals.get("__name__") or ""
            if name.startswith(OWNER_MODULE_PREFIXES):
                return True
            frame = frame.f_back
        return False
    finally:
        del frame


class FlushGuard:
    """Shared guard given to the supervisor, ROAD-01, the fleet and each ambulance."""

    def __init__(self, commander=None) -> None:
        self.commander = commander
        self._agents: list = []

    def watch(self, *agents) -> None:
        for agent in agents:
            if agent not in self._agents:
                self._agents.append(agent)

    @property
    def _lock(self) -> asyncio.Lock | None:
        if self.commander is None:
            return None
        return self.commander.decision._lock      # read-only use, as in api/main.py

    def decision_in_progress(self) -> bool:
        lock = self._lock
        return lock is not None and lock.locked()

    def check(self, operation: str) -> None:
        """Raise FlushRefusedError if ``operation`` must not proceed from here."""
        for agent in self._agents:
            if handling_in_current_task(agent):
                raise FlushRefusedError(
                    f"{operation} refused: called while {agent.agent_id} is handling a "
                    "Commander message (inside handle_message)")
        if self.decision_in_progress() and call_chain_inside_commander():
            raise FlushRefusedError(
                f"{operation} refused: a Commander decision is in progress in the current "
                "call chain and holds the decision lock; awaiting delivery here would "
                "deadlock. Use Member3Integration.schedule_flush() instead.")

    @asynccontextmanager
    async def commander_idle(self, operation: str):
        """Hold the Commander decision lock around a short, synchronous local step.

        Guarantees no Commander decision runs while the step mutates local
        mission state. Refuses (instead of deadlocking) inside a decision.
        """
        self.check(operation)
        lock = self._lock
        if lock is None:
            yield
            return
        async with lock:
            yield
