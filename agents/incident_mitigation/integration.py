"""Member 2 integration with the existing Commander.

    commander = Commander()
    member2 = Member2Integration.create(commander)
    member2.open_incident(incident)            # registers it with both sides
    member2.agent.report_hazard(...)            # scene changes queue updates
    await member2.flush()                       # outside any Commander operation

Deadlock safety mirrors Member 3 (agents/member3_integration.py): updates
are delivered through ``Commander.process_update`` in a shielded task, and
the shared ``FlushGuard`` refuses a flush from inside handle_message or a
Commander operation. ``schedule_flush()`` is the non-blocking alternative
for code that runs inside an agent exchange.
"""

import asyncio
from dataclasses import dataclass, field

from common.models import Incident
from commander.core import Commander

from agents.flush_guard import FlushGuard
from agents.incident_mitigation.agent import IncidentMitigationAgent

MITIGATION_AGENT_ID = "MIT-01"


@dataclass
class Member2Integration:
    commander: Commander
    agent: IncidentMitigationAgent
    guard: FlushGuard
    flush_errors: list[BaseException] = field(default_factory=list, init=False)
    _scheduled: asyncio.Task | None = field(default=None, init=False, repr=False)

    @classmethod
    def create(cls, commander: Commander, *, agent_id: str = MITIGATION_AGENT_ID,
               guard: FlushGuard | None = None) -> "Member2Integration":
        """Build MIT-01 and register it once with the Commander.

        Pass Member 3's ``integration.guard`` as ``guard`` to share a single
        deadlock guard across both members' agents.
        """
        if commander.registry.exists(agent_id):
            raise ValueError(f"Agent ID already registered: {agent_id}")
        agent = IncidentMitigationAgent(agent_id, commander_id=commander.agent_id)
        guard = guard if guard is not None else FlushGuard(commander)
        guard.watch(agent)
        integration = cls(commander, agent, guard)
        agent.update_sink = integration._deliver
        agent.flush_guard = guard
        commander.register_agent(agent)
        return integration

    def open_incident(self, incident: Incident, *, sim_time: float | None = None):
        """Report a new incident to the Commander and start tracking it locally."""
        try:
            self.commander.state.get_incident(incident.case_id)
        except KeyError:
            self.commander.add_incident(incident)
        return self.agent.open_incident(incident, sim_time=sim_time)

    async def _deliver(self, message):
        inner = asyncio.ensure_future(self.commander.process_update(message))
        return await asyncio.shield(inner)

    async def flush(self) -> list:
        """Deliver every queued update; returns the Commander's replan results."""
        self.guard.check("Member2Integration.flush")
        return await self.agent.flush_updates()

    def schedule_flush(self) -> asyncio.Task:
        """Deliver as soon as the Commander is free; never awaits (safe anywhere)."""
        if self._scheduled is not None and not self._scheduled.done():
            return self._scheduled
        task = asyncio.get_running_loop().create_task(self.agent.flush_updates())
        task.add_done_callback(self._scheduled_done)
        self._scheduled = task
        return task

    def _scheduled_done(self, task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            self.flush_errors.append(task.exception())

    def snapshot(self) -> dict:
        return self.agent.snapshot()
