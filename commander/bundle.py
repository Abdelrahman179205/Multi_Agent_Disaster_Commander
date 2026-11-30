import asyncio
from dataclasses import dataclass
from uuid import UUID

from common.enums import AgentStatus, TaskStatus
from common.models import ResponsePlan
from commander.commitment_manager import CommitmentManager
from commander.constraints import ConstraintValidator
from commander.state import OperationalState
from commander.trace import EventTrace, EventType
from commander.updates import OperationalUpdates


@dataclass(frozen=True)
class BundleResult:
    plan: ResponsePlan
    reason: str | None = None
    unresolved_commitments: tuple[UUID, ...] = ()

    @property
    def confirmed(self) -> bool:
        return self.plan.status == TaskStatus.CONFIRMED


class BundleRejected(ValueError):
    pass


class BundleManager:
    """Secure a stored plan, or compensate for every possibly held resource."""

    def __init__(self, state: OperationalState, validator: ConstraintValidator,
                 commitments: CommitmentManager, trace: EventTrace,
                 updates: OperationalUpdates | None = None) -> None:
        self.state = state
        self.validator = validator
        self.commitments = commitments
        self.trace = trace
        self.updates = updates

    def _record(self, event_type: EventType, plan: ResponsePlan, description: str,
                **details) -> None:
        self.trace.record(event_type, description, case_id=plan.case_id,
                          patient_id=plan.patient_id, conversation_id=plan.conversation_id,
                          details={"plan_id": str(plan.plan_id), **details})

    def violations(self, plan: ResponsePlan, *, allow_owned_busy: bool = False) -> tuple[str, ...]:
        violations = self.validator.validate(plan).violations
        if self.updates is not None:
            violations += self.updates.violations(plan)
        if not allow_owned_busy:
            return violations
        # An agent may mark itself BUSY after accepting this very plan.
        # Never waive FAILED, UNAVAILABLE, or a missing agent.
        owned = {c.agent_id for c in self.state.list_commitments(plan.plan_id)
                 if c.status == "accepted"}
        owned_busy = {f"agent_not_available:{agent_id}" for agent_id in owned
                      if self.commitments.registry.exists(agent_id)
                      and self.commitments.registry.get(agent_id).status == AgentStatus.BUSY}
        return tuple(v for v in violations if v not in owned_busy)

    async def rollback(self, plan_id: UUID, reason: str, *,
                       timeout: float | None = None) -> BundleResult:
        plan = self.state.get_plan(plan_id)
        if plan.status in {TaskStatus.PENDING, TaskStatus.CONFIRMED}:
            event = (EventType.PLAN_INVALIDATED if plan.status == TaskStatus.CONFIRMED
                     else EventType.PLAN_REJECTED)
            plan = self.state.update_plan_status(plan_id, TaskStatus.FAILED)
            self._record(event, plan, reason)
        elif plan.status != TaskStatus.FAILED:
            raise ValueError("Plan cannot be rolled back in its current state")

        for commitment in reversed(self.state.list_commitments(plan_id)):
            if commitment.status in {"refused", "released"}:
                continue
            try:
                await self.commitments.release(commitment.commitment_id, timeout=timeout)
            except Exception as exc:
                # Continue attempting to release the remaining resources.
                self._record(EventType.FAILURE, plan, "Resource recovery raised an exception",
                             commitment_id=str(commitment.commitment_id), reason=str(exc))

        unresolved = tuple(c.commitment_id for c in self.state.list_commitments(plan_id)
                           if c.status not in {"refused", "released"})
        if unresolved:
            self._record(EventType.FAILURE, plan, "Resource recovery incomplete",
                         unresolved_commitments=[str(i) for i in unresolved])
        return BundleResult(plan, reason, unresolved)

    async def confirm(self, plan_id: UUID, *, timeout: float | None = None) -> BundleResult:
        plan = self.state.get_plan(plan_id)
        if plan.status != TaskStatus.PENDING:
            raise ValueError("Only pending plans can be confirmed")
        try:
            initial = self.violations(plan)
            if initial:
                raise BundleRejected("; ".join(initial))

            # Reserve the bed first to avoid holding ambulances unnecessarily.
            # Recheck safety and all other hard constraints before each exchange.
            for proposal in (plan.hospital, plan.rescue, plan.vehicle, plan.route):
                current = self.violations(plan, allow_owned_busy=True)
                if current:
                    raise BundleRejected("; ".join(current))
                commitment = await self.commitments.request(
                    plan_id, proposal.proposal_id, timeout=timeout)
                if commitment.status != "accepted":
                    raise BundleRejected(f"{commitment.agent_id}: commitment {commitment.status}")

            final = self.violations(plan, allow_owned_busy=True)
            if final:
                raise BundleRejected("; ".join(final))
            # No await between final validation and the local confirmation.
            confirmed = self.state.update_plan_status(plan_id, TaskStatus.CONFIRMED)
        except asyncio.CancelledError:
            await self.rollback(plan_id, "Bundle confirmation cancelled", timeout=timeout)
            raise
        except (ValueError, KeyError) as exc:
            return await self.rollback(plan_id, str(exc), timeout=timeout)
        except Exception:
            await self.rollback(plan_id, "Unexpected bundle error", timeout=timeout)
            raise

        self._record(EventType.PLAN_CONFIRMED, confirmed, "All required commitments accepted",
                     estimated_total_eta=confirmed.estimated_total_eta)
        return BundleResult(confirmed)
