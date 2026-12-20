import asyncio
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from common.enums import TaskStatus
from common.models import ResponsePlan
from commander.bundle import BundleManager
from commander.candidates import CandidateGenerator
from commander.commitment_manager import CommitmentManager
from commander.commitments import CommitmentProtocol
from commander.constraints import ConstraintValidator
from commander.negotiation import NegotiationEngine
from commander.proposals import ProposalCollector
from commander.ranking import PlanRanker
from commander.registry import AgentRegistry
from commander.router import MessageRouter
from commander.state import OperationalState
from commander.trace import EventTrace, EventType
from commander.updates import OperationalUpdates


@dataclass(frozen=True)
class DecisionResult:
    status: Literal["confirmed", "blocked", "recovery_required"]
    plan: ResponsePlan | None = None
    reason: str | None = None
    attempted_plan_ids: tuple[UUID, ...] = ()
    unresolved_commitments: tuple[UUID, ...] = ()
    reused: bool = False

    @property
    def confirmed(self) -> bool:
        return self.status == "confirmed"


class DecisionEngine:
    """Orchestrates initial response planning within a single Commander."""

    def __init__(self, registry: AgentRegistry, state: OperationalState,
                 router: MessageRouter, trace: EventTrace, commander_id: str) -> None:
        self.state = state
        self.trace = trace
        self.collector = ProposalCollector(router, state, trace)
        self.negotiator = NegotiationEngine(registry, state, self.collector, commander_id)
        self.validator = ConstraintValidator(registry, state)
        self.generator = CandidateGenerator(self.validator, trace)
        self.ranker = PlanRanker(self.validator)
        self.plan_selector = None  # Optional asynchronous dispatch policy.
        # Rule A: an agent that refused a commitment has answered for that exact
        # offer. Other candidates built on the same offer are skipped.
        self.skip_refused_offers = True
        self.protocol = CommitmentProtocol(router, trace, commander_id)
        self.commitments = CommitmentManager(registry, state, self.protocol)
        self.updates = OperationalUpdates(registry, state, trace, commander_id)
        self.bundle = BundleManager(state, self.validator, self.commitments, trace, self.updates)
        # Serialize initial response decisions in this academic simulation.
        # Individual proposal requests inside a negotiation remain concurrent.
        self._lock = asyncio.Lock()

    def _record_skipped(self, case_id: str, patient_id: str, skipped: int) -> None:
        if skipped:
            self.trace.record(EventType.PLAN_REJECTED,
                              f"Skipped {skipped} candidate(s) reusing an offer that was already refused",
                              case_id=case_id, patient_id=patient_id,
                              details={"skipped_candidates": skipped, "violations": []})

    async def coordinate(self, case_id: str, patient_id: str, *,
                         timeout: float | None = None) -> DecisionResult:
        async with self._lock:
            return await self._coordinate_locked(case_id, patient_id, timeout=timeout)

    async def _coordinate_locked(self, case_id: str, patient_id: str, *,
                                 timeout: float | None = None) -> DecisionResult:
        """Caller must hold the decision lock."""
        patient = self.state.get_patient(case_id, patient_id)
        if patient.delivered:
            return DecisionResult("blocked", reason="Patient has already been delivered")

        previous = self.state.list_plans(case_id, patient_id)
        unresolved = tuple(c.commitment_id for p in previous
                           if p.status != TaskStatus.CONFIRMED
                           for c in self.state.list_commitments(p.plan_id)
                           if c.status not in {"refused", "released"})
        if unresolved:
            return DecisionResult("recovery_required", reason="Previous resource recovery incomplete",
                                  unresolved_commitments=unresolved)

        for plan in previous:
            if plan.status == TaskStatus.CONFIRMED:
                if (self.state.has_full_commitment_bundle(plan.plan_id)
                        and not self.bundle.violations(plan, allow_owned_busy=True)):
                    return DecisionResult("confirmed", plan=plan, reused=True)
                return DecisionResult("blocked", reason="Existing plan requires replanning")
            if plan.status == TaskStatus.PENDING:
                return DecisionResult("blocked", reason="Existing pending plan requires resolution")

        negotiation = await self.negotiator.negotiate(case_id, patient_id, timeout=timeout)
        candidates = self.generator.generate(negotiation)
        ranked = self.ranker.rank(candidates)
        if not ranked:
            return DecisionResult("blocked", reason=candidates.blocked_reason
                                  or "No feasible ranked plans")

        if self.plan_selector is not None:
            selected = await self.plan_selector(patient, ranked)
            if not any(selected is item for item in ranked):
                raise ValueError("Dispatch selection is outside the validated candidate set")
            # The other safe offers stay available if an agent refuses this one.
            ranked = [selected] + [item for item in ranked if item is not selected]

        attempted = []
        last_reason = None
        refused_offers: set[str] = set()
        skipped = 0
        for item in ranked:
            plan = item.plan
            # An agent that refused has answered for that offer. Do not ask again.
            if self.skip_refused_offers and refused_offers.intersection(
                    str(p.proposal_id) for p in (plan.hospital, plan.rescue, plan.vehicle, plan.route)):
                skipped += 1
                continue
            violations = self.bundle.violations(plan)
            if violations:
                last_reason = "; ".join(violations)
                self.trace.record(EventType.PLAN_REJECTED, "Candidate no longer feasible",
                                  case_id=case_id, patient_id=patient_id,
                                  conversation_id=plan.conversation_id,
                                  details={"plan_id": str(plan.plan_id),
                                           "violations": list(violations)})
                continue
            self.state.add_plan(plan)
            attempted.append(plan.plan_id)
            self.trace.record(EventType.PLAN_SELECTED, "Ranked candidate selected for commitment",
                              case_id=case_id, patient_id=patient_id,
                              conversation_id=plan.conversation_id,
                              details={"plan_id": str(plan.plan_id), "rank": item.rank,
                                       "utility": item.utility, "estimated_total_eta": item.estimated_eta,
                                       "vehicle_id": plan.vehicle.agent_id,
                                       "hospital_id": plan.hospital.agent_id})
            result = await self.bundle.confirm(plan.plan_id, timeout=timeout)
            if result.confirmed:
                self._record_skipped(case_id, patient_id, skipped)
                return DecisionResult("confirmed", plan=result.plan,
                                      attempted_plan_ids=tuple(attempted))
            last_reason = result.reason
            refused_offers.update(str(c.proposal_id) for c in self.state.list_commitments(plan.plan_id)
                                  if c.status == "refused")
            if result.unresolved_commitments:
                # Do not try another plan for this patient until recovery is confirmed.
                return DecisionResult("recovery_required", reason=last_reason,
                                      attempted_plan_ids=tuple(attempted),
                                      unresolved_commitments=result.unresolved_commitments)

        self._record_skipped(case_id, patient_id, skipped)
        return DecisionResult("blocked", reason=last_reason or "All candidates failed commitment",
                              attempted_plan_ids=tuple(attempted))
