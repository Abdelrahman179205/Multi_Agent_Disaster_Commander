"""Member 3 integration with the existing Commander.

One place that builds Member 3's agents, registers them through the
Commander's existing registry, and wires the RouteSupervisor around the
exact instances the Commander routes messages to.

    commander = Commander()
    member3 = Member3Integration.create(commander)
    ...register other members' agents, add incidents...
    await commander.coordinate_patient(case_id, patient_id)

    member3.supervisor.close_road("ZONE-C", "LOCATION-HOSP-02")
    await member3.flush()           # outside any Commander operation
    ...
    await member3.close()           # asynchronous; see close()

What this module does NOT do
----------------------------
* It sends nothing to the Commander except the existing contract messages
  (proposals, commit/release acknowledgments, and road_closed /
  road_opened / agent_status updates).
* It does not bypass the commitment ledgers or the Commander's validation:
  all commitments still come only from the Commander's commit/release
  messages.
* It does not own the transport lifecycle in the Commander. Departure,
  pickup, loading, arrival and handover remain local mission operations
  on each ambulance (see docs/change_requests/member3_vehicle_tracking.md).

Deadlock safety
---------------
The Commander processes updates under the same decision lock it holds
during coordinate_patient, replan_patient and process_update. One shared
FlushGuard (agents/flush_guard.py) is given to every public flush entry
point: this integration, the RouteSupervisor, ROAD-01, the fleet and both
ambulances. Each refuses promptly (FlushRefusedError) when called from
inside a Commander operation or from inside an agent's handle_message, and
waits safely when a *different* task holds the lock. The guard re-checks
immediately before every individual delivery, with no await in between.

Every delivery goes through _deliver(), which runs the Commander call in
its own task shielded from cancellation. A cancelled or timed-out flush
therefore never aborts the Commander part-way through processing an
update; the in-flight delivery completes, and the message stays queued so
a later flush re-sends it (the Commander ignores exact duplicates).

flush() also has a timeout (flush_timeout, default 10 s). It is a safety
net for the one ownership case the guard cannot see (code that acquires the
Commander lock directly, outside the Commander and API packages): such a
flush raises FlushTimeoutError instead of hanging.
"""

import asyncio
import logging
from dataclasses import dataclass, field

from commander.core import Commander

from agents.emergency_vehicle import AmbulanceFleet, create_ambulance_fleet
from agents.flush_guard import FlushGuard, FlushRefusedError
from agents.locations import DEFAULT_LOCATIONS, LocationConfig
from agents.road_traffic import RoadNetwork, RoadTrafficAgent, build_road_network
from agents.route_supervisor import FlushResult, RouteSupervisor

ROAD_AGENT_ID = "ROAD-01"
DEFAULT_FLUSH_TIMEOUT = 10.0

logger = logging.getLogger(__name__)


class IntegrationClosedError(RuntimeError):
    """The integration was closed; no further flushing or scheduling."""


class PreviousFlushFailedError(RuntimeError):
    """A scheduled flush failed and its error has not been acknowledged yet."""


class FlushTimeoutError(TimeoutError):
    """flush() did not finish in time; in-flight deliveries keep running."""


@dataclass
class Member3Integration:
    commander: Commander
    fleet: AmbulanceFleet
    road: RoadTrafficAgent
    supervisor: RouteSupervisor
    guard: FlushGuard
    flush_timeout: float | None = DEFAULT_FLUSH_TIMEOUT

    # Error from the most recent failed scheduled flush, until acknowledged
    # with clear_flush_error(). All failures are also kept in flush_errors.
    last_flush_error: BaseException | None = field(default=None, init=False)
    flush_errors: list[BaseException] = field(default_factory=list, init=False)
    delivery_errors: list[BaseException] = field(default_factory=list, init=False)
    _scheduled: asyncio.Task | None = field(default=None, init=False, repr=False)
    _in_flight: set = field(default_factory=set, init=False, repr=False)
    _closed: bool = field(default=False, init=False)

    # ==================================================
    # Construction and registration
    # ==================================================

    @classmethod
    def create(
        cls,
        commander: Commander,
        locations: LocationConfig = DEFAULT_LOCATIONS,
        *,
        network: RoadNetwork | None = None,
        road_id: str = ROAD_AGENT_ID,
        flush_timeout: float | None = DEFAULT_FLUSH_TIMEOUT,
    ) -> "Member3Integration":
        """Build exactly two ambulances and ROAD-01, and register each once.

        Registration is NOT transactional:

        * All agent IDs are checked against the registry (and the Commander's
          own ID) before anything is registered, so a known ID conflict
          registers nothing.
        * An unexpected failure during registration, or a failed
          post-registration wiring check, can leave some or all Member 3
          agents registered. create() then raises, and no integration
          object is returned.
        * The current Commander API has no supported unregister or
          transactional registration method. Removing agents directly
          through AgentRegistry.unregister() is intentionally NOT done,
          because it would not record a matching Commander trace event
          (the trace would still show the agents as registered).
        * The proper fix is a Commander-owned atomic register/unregister
          API (a Member 1 change); see
          docs/change_requests/member3_vehicle_tracking.md, section 8.
        """
        fleet = create_ambulance_fleet(locations, commander_id=commander.agent_id)
        road = RoadTrafficAgent(
            road_id,
            network if network is not None else build_road_network(locations),
            commander_id=commander.agent_id,
        )

        # Check every ID first, so a known conflict cannot register anything.
        ids = [a.agent_id for a in fleet] + [road.agent_id]
        taken = [agent_id for agent_id in ids if commander.registry.exists(agent_id)]
        if commander.agent_id in ids:
            taken.append(commander.agent_id)
        if taken:
            raise ValueError(f"Agent IDs already registered: {taken}")

        guard = FlushGuard(commander)
        guard.watch(*fleet, road)
        supervisor = RouteSupervisor(road, fleet)
        integration = cls(commander, fleet, road, supervisor, guard, flush_timeout)

        for agent in (*fleet, road):
            agent.update_sink = integration._deliver
            agent.flush_guard = guard
        fleet.flush_guard = guard
        supervisor.flush_guard = guard

        fleet.register_with(commander)
        commander.register_agent(road)

        problems = integration.wiring_problems()
        if problems:
            raise RuntimeError("Member 3 wiring is inconsistent: " + "; ".join(problems))
        return integration

    @property
    def ambulances(self):
        return self.fleet.agents

    @property
    def closed(self) -> bool:
        return self._closed

    def wiring_problems(self) -> list[str]:
        """Everything must point at the same, registered instances."""
        problems = []
        registry = self.commander.registry
        for agent in (*self.fleet, self.road):
            if not registry.exists(agent.agent_id):
                problems.append(f"{agent.agent_id} is not registered")
            elif registry.get(agent.agent_id) is not agent:
                problems.append(f"{agent.agent_id}: registry holds a different instance")
            if agent.commander_id != self.commander.agent_id:
                problems.append(f"{agent.agent_id} reports to {agent.commander_id}")
            if agent.update_sink != self._deliver:
                problems.append(f"{agent.agent_id} does not deliver updates through this "
                                "integration")
            if agent.flush_guard is not self.guard:
                problems.append(f"{agent.agent_id} is not using the integration's flush guard")
        if len(self.fleet) != 2:
            problems.append("fleet must contain exactly two ambulances")
        if self.fleet.flush_guard is not self.guard:
            problems.append("fleet is not using the integration's flush guard")
        if self.supervisor.flush_guard is not self.guard:
            problems.append("supervisor is not using the integration's flush guard")
        if self.supervisor.road is not self.road:
            problems.append("supervisor is bound to a different road agent")
        if self.supervisor.fleet is not self.fleet:
            problems.append("supervisor is bound to a different fleet")
        if self.guard.commander is not self.commander:
            problems.append("flush guard watches a different Commander")
        for ambulance in self.fleet:
            if ambulance.route_checker != self.supervisor.check_nodes:
                problems.append(f"{ambulance.agent_id} is not checked against ROAD-01")
        return problems

    # ==================================================
    # Consistency between ambulance missions and ROAD-01 (read-only)
    # ==================================================

    def sync_road_progress(self) -> None:
        """Explicitly copy each ambulance's position into ROAD-01's progress.

        This mutates ROAD-01 state. consistency_problems() never calls it.
        """
        self.supervisor.sync_progress()

    def consistency_problems(self) -> list[str]:
        """Compare ambulance missions with ROAD-01's records exactly as stored.

        Read-only: no synchronization, no state change, no exceptions for
        inconsistent data (inconsistencies are reported as problems).
        """
        problems: list[str] = []
        active_road = {entry.commitment_id: entry for entry in self.road.ledger.active()}
        matched_road: set[str] = set()

        for ambulance in self.fleet:
            mission = ambulance.mission
            if mission is None:
                continue
            name = ambulance.agent_id

            # Position on the ambulance's own remaining route (no raising).
            leg = mission.transport_route if mission.pickup_completed else mission.pickup_route
            if ambulance.location not in leg:
                problems.append(f"{name}: position {ambulance.location} is not on its remaining "
                                f"{'transport' if mission.pickup_completed else 'pickup'} route")

            cids = [cid for cid, entry in active_road.items() if entry.plan_id == mission.plan_id]
            if not cids:
                problems.append(f"{name}: active mission for plan {mission.plan_id} has no "
                                "ROAD-01 commitment")
                continue
            if len(cids) > 1:
                problems.append(f"{name}: plan {mission.plan_id} has {len(cids)} ROAD-01 "
                                "commitments")
            cid = cids[0]
            matched_road.update(cids)

            current = self.road.current_routes.get(cid)
            progress = self.road.progress.get(cid)
            if current is None or progress is None:
                problems.append(f"{name}: ROAD-01 has no route record for commitment {cid}")
                continue

            if current["transport_route"] != mission.transport_route:
                problems.append(f"{name}: transport route differs from ROAD-01")
            if current["transport_eta"] != mission.transport_eta:
                problems.append(f"{name}: transport ETA differs from ROAD-01")
            if not mission.pickup_completed and (
                    current["pickup_route"] != mission.pickup_route
                    or current["pickup_eta"] != mission.pickup_eta):
                problems.append(f"{name}: pickup leg differs from ROAD-01")
            if current["revision"] != mission.route_revision:
                problems.append(f"{name}: route revision differs from ROAD-01")
            if progress["location"] != ambulance.location:
                problems.append(f"{name}: position {ambulance.location} differs from ROAD-01 "
                                f"progress {progress['location']}")
            if progress["pickup_completed"] != mission.pickup_completed:
                problems.append(f"{name}: pickup status differs from ROAD-01 progress")

        for cid, entry in active_road.items():
            if cid not in matched_road:
                problems.append(f"ROAD-01: commitment {cid} (plan {entry.plan_id}) has no "
                                "active ambulance mission")
        for cid in self.road.current_routes:
            if cid not in active_road:
                problems.append(f"ROAD-01: route record {cid} has no active commitment")
        return problems

    # ==================================================
    # Delivering updates to the Commander
    # ==================================================

    def decision_in_progress(self) -> bool:
        """True while the Commander holds its decision lock (read-only check)."""
        return self.guard.decision_in_progress()

    async def _deliver(self, message):
        """Update sink for every Member 3 agent.

        The Commander call runs in its own task and is shielded, so
        cancelling a flush never aborts the Commander mid-update.
        """
        if self._closed:
            raise IntegrationClosedError("Member 3 integration is closed; update kept queued")
        inner = asyncio.ensure_future(self.commander.process_update(message))
        self._in_flight.add(inner)
        inner.add_done_callback(self._delivery_done)
        return await asyncio.shield(inner)

    def _delivery_done(self, task: asyncio.Task) -> None:
        self._in_flight.discard(task)
        if not task.cancelled() and task.exception() is not None:
            # Retrieved here so it is never "unretrieved"; the awaiting flush
            # (if still waiting) receives the same exception.
            self.delivery_errors.append(task.exception())

    async def flush(self, *, sim_time: float | None = None) -> FlushResult:
        """Deliver road updates, then ambulance updates, then review missions.

        Refuses promptly inside a Commander operation or agent handler;
        waits safely when another task holds the Commander lock; raises
        FlushTimeoutError after flush_timeout seconds instead of hanging.
        """
        if self._closed:
            raise IntegrationClosedError("Member 3 integration is closed")
        self.guard.check("Member3Integration.flush")
        if self.flush_timeout is None:
            return await self.supervisor.flush(sim_time=sim_time)
        try:
            async with asyncio.timeout(self.flush_timeout):
                return await self.supervisor.flush(sim_time=sim_time)
        except TimeoutError as exc:
            raise FlushTimeoutError(
                f"flush did not finish within {self.flush_timeout}s; queued updates are kept "
                "and in-flight deliveries continue") from exc

    def schedule_flush(self, *, sim_time: float | None = None) -> asyncio.Task:
        """Deliver updates as soon as the Commander's decision lock is free.

        * Never awaits, so it is safe inside any agent exchange.
        * While a scheduled flush is pending, returns that same task.
        * A failed scheduled flush is recorded in last_flush_error (and
          flush_errors) and logged; its updates stay queued. Scheduling again
          raises PreviousFlushFailedError until the error is acknowledged
          with clear_flush_error(), so a failure is never silently replaced.
        * Refused after close().
        """
        if self._closed:
            raise IntegrationClosedError("Member 3 integration is closed")
        if self._scheduled is not None and not self._scheduled.done():
            return self._scheduled
        if self.last_flush_error is not None:
            raise PreviousFlushFailedError(
                "The previous scheduled flush failed and has not been acknowledged; "
                "call clear_flush_error() first") from self.last_flush_error
        task = asyncio.get_running_loop().create_task(
            self._run_scheduled_flush(sim_time=sim_time)
        )
        task.add_done_callback(self._scheduled_done)
        self._scheduled = task
        return task

    async def _run_scheduled_flush(
        self, *, sim_time: float | None = None
    ) -> FlushResult:
        try:
            return await self.supervisor.flush(sim_time=sim_time)
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            self.last_flush_error = error
            self.flush_errors.append(error)
            logger.warning("Scheduled Member 3 flush failed: %r", error)
            raise

    def _scheduled_done(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()  # Retrieve the already-recorded exception.

    def clear_flush_error(self) -> BaseException | None:
        """Acknowledge and return the last scheduled-flush error."""
        error, self.last_flush_error = self.last_flush_error, None
        return error

    async def close(self) -> int:
        """Shut the integration down. Asynchronous: must be awaited.

        * New flushes and schedules are refused from now on.
        * A pending scheduled flush is cancelled and awaited.
        * Deliveries already inside the Commander are allowed to finish
          (never aborted mid-update) and are awaited.
        * Queued updates are NOT discarded; they stay in the agents' outboxes.
        * Refused (FlushRefusedError) when called from inside a Commander
          operation, because awaiting in-flight deliveries there would wait
          on the caller's own lock.

        Returns the number of updates still queued. Idempotent.
        """
        self.guard.check("Member3Integration.close")
        self._closed = True
        task = self._scheduled
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._in_flight:
            await asyncio.gather(*list(self._in_flight), return_exceptions=True)
        return self.queued_updates()

    def queued_updates(self) -> int:
        return len(self.road.outbox) + sum(len(a.outbox) for a in self.fleet)

    def snapshot(self) -> dict:
        return {
            "ambulances": self.fleet.snapshot(),
            "road": self.road.snapshot(),
            "closed": self._closed,
            "queued_updates": self.queued_updates(),
            "last_flush_error": repr(self.last_flush_error) if self.last_flush_error else None,
            "wiring_problems": self.wiring_problems(),
            "consistency_problems": self.consistency_problems(),
        }
