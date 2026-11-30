import asyncio
from dataclasses import dataclass
from time import perf_counter
from typing import Literal
from uuid import UUID

from common.enums import TaskStatus
from common.messages import AgentMessage
from common.models import ResponsePlan
from commander.decision import DecisionEngine
from commander.monitor import PlanMonitor
from commander.trace import EventType


@dataclass(frozen=True)
class ReplanResult:
    status: Literal["unchanged", "replanned", "blocked", "recovery_required", "manual_required"]
    case_id: str
    patient_id: str
    old_plan_id: UUID | None = None
    plan: ResponsePlan | None = None
    reason: str | None = None
    elapsed_seconds: float = 0.0
    unresolved_commitments: tuple[UUID, ...] = ()
    attempted_plan_ids: tuple[UUID, ...] = ()


class ReplanningEngine:
    """Initial-plan recovery. Never automatically release an extracted patient's bundle."""

    def __init__(self, decision: DecisionEngine):
        self.decision = decision
        self.state = decision.state
        self.trace = decision.trace
        self.monitor = PlanMonitor(self.state, decision.bundle)

    async def process_update(self, message: AgentMessage, *,
                             timeout: float | None = None) -> list[ReplanResult]:
        # Updates, initial planning and replanning share the same lock.
        # Agents submit updates outside handle_message to avoid lock reentry.
        async with self.decision._lock:
            if not self.decision.updates.apply(message):
                return []
            results = []
            for health in self.monitor.scan():
                plan = self.state.get_plan(health.plan_id)
                results.append(await self._replan_locked(plan.case_id, plan.patient_id,
                                                         timeout=timeout))
            return results

    async def replan(self, case_id: str, patient_id: str, *,
                     timeout: float | None = None) -> ReplanResult:
        async with self.decision._lock:
            return await self._replan_locked(case_id, patient_id, timeout=timeout)

    async def _replan_locked(self, case_id: str, patient_id: str, *,
                             timeout: float | None = None) -> ReplanResult:
        patient = self.state.get_patient(case_id, patient_id)
        previous = self.state.list_plans(case_id, patient_id)
        active = next((p for p in previous if p.status == TaskStatus.CONFIRMED), None)
        if active is not None:
            health = self.monitor.assess(active.plan_id)
            if health.is_valid:
                return ReplanResult("unchanged", case_id, patient_id, active.plan_id, active)
            reason = "; ".join(health.reasons)
        elif previous:
            reason = "Explicit retry of previous unsuccessful plan"
        else:
            return ReplanResult("blocked", case_id, patient_id, reason="No previous plan to replan")

        old_id = active.plan_id if active else previous[-1].plan_id
        start = perf_counter()
        self.trace.record(EventType.REPLANNING_STARTED, reason, case_id=case_id,
                          patient_id=patient_id, details={"old_plan_id": str(old_id)})

        def finish(status, *, plan=None, reason=None, unresolved=(), attempted=()):
            elapsed = perf_counter() - start
            result = ReplanResult(status, case_id, patient_id, old_id, plan, reason,
                                  elapsed, tuple(unresolved), tuple(attempted))
            self.trace.record(EventType.REPLANNING_COMPLETED if status == "replanned"
                              else EventType.REPLANNING_FAILED,
                              reason or status, case_id=case_id, patient_id=patient_id,
                              details={"old_plan_id": str(old_id),
                                       "new_plan_id": str(plan.plan_id) if plan else None,
                                       "status": status, "elapsed_seconds": elapsed,
                                       "attempted_plan_ids": [str(i) for i in attempted],
                                       "unresolved_commitments": [str(i) for i in unresolved]})
            return result

        # Phase 6 does not know which physical tasks are currently underway.
        # Do not automatically discard custody or transport resources.
        if patient.extracted or patient.ready_for_transport or patient.delivered:
            return finish("manual_required", reason="Patient has progressed beyond initial planning")
        if any(p.status == TaskStatus.PENDING for p in previous):
            return finish("manual_required", reason="Pending plan requires explicit resolution")

        try:
            for plan in previous:
                if plan.status == TaskStatus.CONFIRMED or (
                    plan.status == TaskStatus.FAILED and any(
                        c.status not in {"released", "refused"}
                        for c in self.state.list_commitments(plan.plan_id))):
                    recovery = await self.decision.bundle.rollback(plan.plan_id, reason, timeout=timeout)
                    if recovery.unresolved_commitments:
                        return finish("recovery_required", reason="Resource release incomplete",
                                      unresolved=recovery.unresolved_commitments)

            decision = await self.decision._coordinate_locked(case_id, patient_id, timeout=timeout)
            if decision.confirmed:
                return finish("replanned", plan=decision.plan, attempted=decision.attempted_plan_ids)
            return finish(decision.status, reason=decision.reason,
                          unresolved=decision.unresolved_commitments, attempted=decision.attempted_plan_ids)
        except asyncio.CancelledError:
            finish("recovery_required", reason="Replanning cancelled; inspect and retry recovery")
            raise
        except Exception as exc:
            finish("recovery_required", reason=f"Unexpected replanning error: {exc}")
            raise
