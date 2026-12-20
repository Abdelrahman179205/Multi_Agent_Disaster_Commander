"""Partial renegotiation: replace only the part of a plan that an event broke.

A full replan releases all four commitments and starts again, which also throws
away work that is still good. This module keeps the healthy commitments, asks
for fresh offers for the broken ones inside the same conversation, and secures
the replacement before it lets the old resource go.

    hospital lost its beds   -> new bed + new route    (rescue, ambulance kept)
    ambulance broke down     -> new ambulance + route  (rescue, bed kept)
    rescue team failed       -> new rescue team        (ambulance, route, bed kept)
"""
import asyncio
from dataclasses import dataclass
from time import perf_counter
from typing import Literal
from uuid import UUID

from commander.decision import DecisionEngine
from commander.negotiation import NegotiationResult
from commander.ranking import RankedPlan
from commander.trace import EventType
from common.enums import AgentType, MessageType, TaskStatus, TaskType
from common.messages import AgentMessage
from common.models import Commitment, HospitalProposal, ResponsePlan, RescueProposal, RouteProposal, VehicleProposal

ROLES = {
    "hospital": (AgentType.HOSPITAL, TaskType.HOSPITAL_RESERVATION),
    "rescue": (AgentType.RESCUE, TaskType.PATIENT_EXTRACTION),
    "vehicle": (AgentType.EMERGENCY_VEHICLE, TaskType.PATIENT_TRANSPORT),
    "route": (AgentType.ROAD_TRAFFIC, TaskType.ROUTE_PLANNING),
}


@dataclass(frozen=True)
class RepairResult:
    status: Literal["repaired", "blocked"]
    plan: ResponsePlan
    reason: str | None = None
    replaced: tuple[str, ...] = ()
    retained: tuple[str, ...] = ()
    refusals: int = 0
    elapsed_seconds: float = 0.0
    held: tuple[Commitment, ...] = ()      # old commitments released later (patient aboard)


class PlanRepair:
    def __init__(self, decision: DecisionEngine) -> None:
        self.decision = decision
        self.state = decision.state
        self.trace = decision.trace
        self.negotiator = decision.negotiator
        self.protocol = decision.protocol
        self.estimate = lambda plan: plan.estimated_total_eta

    def _record(self, kind, plan, text, **details):
        self.trace.record(kind, text, case_id=plan.case_id, patient_id=plan.patient_id,
                          conversation_id=plan.conversation_id,
                          details={"plan_id": str(plan.plan_id), **details})

    async def repair(self, plan_id: UUID, broken: str, *, reason: str,
                     vehicle_location: str, boarding: str, keep_old: bool = False,
                     exclude: frozenset[str] = frozenset(),
                     timeout: float | None = None) -> RepairResult:
        """``broken`` is hospital, vehicle or rescue. Call outside agent handlers.

        ``boarding`` is where the patient gets into the ambulance: the scene, or
        the ambulance's own position when the patient is already on board.
        ``keep_old`` leaves the replaced commitment in force until the caller has
        moved the patient out of the broken ambulance.
        """
        if broken not in ("hospital", "vehicle", "rescue"):
            raise ValueError("Only hospital, vehicle or rescue can be replaced")
        started = perf_counter()
        async with self.decision._lock:
            plan = self.state.get_plan(plan_id)
            if plan.status != TaskStatus.CONFIRMED:
                raise ValueError("Only a confirmed plan can be repaired")
            self._record(EventType.REPLANNING_STARTED, plan, reason, scope=broken,
                         old_plan_id=str(plan_id))
            changed = {broken} if broken == "rescue" else {broken, "route"}
            retained = tuple(r for r in ROLES if r not in changed)
            ranked, why = await self._candidates(plan, broken, vehicle_location, boarding,
                                                 exclude, timeout)
            if ranked and self.decision.plan_selector is not None:
                patient = self.state.get_patient(plan.case_id, plan.patient_id)
                chosen = await self.decision.plan_selector(patient, ranked)
                if not any(chosen is item for item in ranked):
                    raise ValueError("Selection is outside the offered candidates")
                ranked = [chosen] + [item for item in ranked if item is not chosen]
            refusals = 0
            for item in ranked:
                outcome = await self._secure(plan, item.plan, changed, keep_old, timeout)
                if isinstance(outcome, str):
                    refusals += 1
                    why = outcome
                    continue
                elapsed = perf_counter() - started
                self._record(EventType.REPLANNING_COMPLETED, item.plan, f"Replaced {broken}",
                             status="repaired", scope=broken, old_plan_id=str(plan_id),
                             new_plan_id=str(plan_id), elapsed_seconds=elapsed,
                             retained=list(retained), replaced=sorted(changed), refusals=refusals)
                return RepairResult("repaired", self.state.get_plan(plan_id), None,
                                    tuple(sorted(changed)), retained, refusals, elapsed, outcome)
            elapsed = perf_counter() - started
            self._record(EventType.REPLANNING_FAILED, plan, why or "No feasible replacement",
                         status="blocked", scope=broken, old_plan_id=str(plan_id),
                         new_plan_id=None, elapsed_seconds=elapsed, refusals=refusals)
            return RepairResult("blocked", plan, why or "No feasible replacement",
                                retained=retained, refusals=refusals, elapsed_seconds=elapsed)

    async def _candidates(self, plan, broken, vehicle_location, boarding, exclude, timeout):
        patient = self.state.get_patient(plan.case_id, plan.patient_id)
        talk = NegotiationResult(plan.case_id, plan.patient_id, plan.conversation_id)
        payload = {"patient_priority": patient.priority.value, "pickup_location": boarding,
                   "access_requirements": list(patient.access_requirements),
                   "continues_mission": True}
        agent_type, task = ROLES[broken]
        ask = [self.negotiator._make_request(talk, agent_type, a.agent_id, task, dict(payload))
               for a in self.decision.validator.registry.available_agents(agent_type)
               if a.agent_id not in exclude]
        offers = await self.negotiator._collect_batch(ask, talk, timeout)
        if broken == "rescue":
            plans = [plan.model_copy(deep=True, update={"rescue": o}) for o in offers
                     if isinstance(o, RescueProposal) and o.ready]
            return self._rank(plans), "No other rescue team is ready"
        if broken == "hospital":
            good = [o for o in offers if isinstance(o, HospitalProposal)
                    and o.suitable and o.available_beds > 0]
            if not good:
                good = await self.negotiator.counter_offer(talk, payload, timeout)
            pairs = [(plan.vehicle, o, vehicle_location) for o in good]
            why = "No hospital has a suitable free bed"
        else:
            good = [o for o in offers if isinstance(o, VehicleProposal)
                    and o.available and o.capacity > 0]
            pairs = [(o, plan.hospital, o.location) for o in good]
            why = "No other ambulance is available"
        if not pairs:
            return [], why
        roads = self.decision.validator.registry.available_agents(AgentType.ROAD_TRAFFIC)
        ask = [self.negotiator._make_request(
                   talk, AgentType.ROAD_TRAFFIC, road.agent_id, TaskType.ROUTE_PLANNING,
                   {**payload, "vehicle_id": v.agent_id, "vehicle_location": at,
                    "hospital_id": h.agent_id, "hospital_location": h.location})
               for road in roads for v, h, at in pairs]
        routes = [r for r in await self.negotiator._collect_batch(ask, talk, timeout)
                  if isinstance(r, RouteProposal) and r.feasible]
        by_pair = {(v.agent_id, h.agent_id): (v, h, at) for v, h, at in pairs}
        plans = []
        for route in routes:
            v, h, at = by_pair[route.vehicle_id, route.hospital_id]
            self.state.set_route_anchor(route.proposal_id, at, boarding)
            plans.append(plan.model_copy(deep=True, update={
                "vehicle": v.model_copy(deep=True), "hospital": h.model_copy(deep=True),
                "route": route.model_copy(deep=True)}))
        return self._rank(plans), "No open route to a replacement"

    def _rank(self, plans):
        rows = sorted(((self.estimate(p), p.vehicle.agent_id, p.hospital.agent_id,
                        p.rescue.agent_id, i, p) for i, p in enumerate(plans)), key=lambda r: r[:5])
        return [RankedPlan(n, r[5], r[0], 1 / (1 + r[0])) for n, r in enumerate(rows, 1)]

    async def _secure(self, old, new, changed, keep_old, timeout):
        """Book the replacement first, then release. Returns held commitments or a reason."""
        fresh = []
        commitments = self.decision.commitments
        for role in [r for r in ROLES if r in changed]:
            proposal = getattr(new, role)
            agent_type, task = ROLES[role]
            try:
                commitments._check_resource(proposal.agent_id, agent_type)
            except ValueError as exc:
                await self._undo(new, fresh, timeout)
                return str(exc)
            wanted = Commitment(plan_id=new.plan_id, proposal_id=proposal.proposal_id,
                                agent=agent_type, agent_id=proposal.agent_id, task=task)
            answer = await self.protocol.request_commitment(new, wanted, timeout=timeout)
            if answer.status != "accepted":
                if answer.status == "unknown":       # it may have booked without telling us
                    await self._undo(new, [*fresh, wanted], timeout)
                else:
                    await self._undo(new, fresh, timeout)
                return f"{proposal.agent_id}: {answer.reason or answer.status}"
            fresh.append(wanted.model_copy(update={"status": "accepted",
                                                   "reservation_id": answer.reservation_id}))
        if "hospital" in changed:
            refusal = await self._redirect(old, new, timeout)
            if refusal:
                await self._undo(new, fresh, timeout)
                return refusal
        replaced = self.state.amend_plan(new, fresh)
        self.decision.updates.transport_routes.reset(new.plan_id)
        held = []
        for commitment in replaced:
            if keep_old and commitment.agent == AgentType.EMERGENCY_VEHICLE:
                held.append(commitment)
                continue
            await self.release_replaced(old, commitment, timeout)
        return tuple(held)

    async def release_replaced(self, old_plan, commitment, timeout=None):
        outcome = await self.protocol.release_commitment(old_plan, commitment, timeout=timeout)
        self.state.update_commitment(
            commitment.commitment_id, "released" if outcome.status == "released" else "failed")

    async def _undo(self, plan, commitments, timeout):
        for commitment in reversed(commitments):
            outcome = await self.protocol.release_commitment(plan, commitment, timeout=timeout)
            if outcome.status != "released":
                self.state.keep_unresolved(commitment)

    async def _redirect(self, old, new, timeout):
        """Tell the ambulance its new destination. Returns a reason if it refuses."""
        held = next(c for c in self.state.list_commitments(old.plan_id)
                    if c.agent == AgentType.EMERGENCY_VEHICLE)
        request = AgentMessage(
            case_id=new.case_id, patient_id=new.patient_id, conversation_id=new.conversation_id,
            agent=AgentType.COMMANDER, agent_id=self.protocol.commander_id,
            recipient=AgentType.EMERGENCY_VEHICLE, recipient_id=held.agent_id,
            message_type=MessageType.INFORM, task=TaskType.PATIENT_TRANSPORT,
            payload={"action": "redirect", "commitment_id": str(held.commitment_id),
                     "plan_id": str(new.plan_id), "proposal_id": str(held.proposal_id),
                     "plan": new.model_dump(mode="json")})
        try:
            reply = await self.protocol.router.send(request, timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return str(exc)
        if reply.message_type != MessageType.ACCEPT:
            return f"{held.agent_id}: {reply.payload.get('reason', 'redirect refused')}"
        return None
