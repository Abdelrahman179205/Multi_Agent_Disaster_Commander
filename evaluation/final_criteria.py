"""Final-discussion evaluation with the real agents (SWE412, Team 3).

Every experiment drives the parallel city: the real Commander, the real
Incident & Mitigation, Rescue, Emergency Vehicle, Road & Traffic and Hospital
agents, one road graph and one simulation clock. Nothing is mocked except the
two fault injections in the robustness experiment, which wrap a real agent.

Run from the repository root:

    python -m evaluation.final_criteria            # every experiment
    python -m evaluation.final_criteria --quick    # fewer seeds, for a smoke test

Results are written to evaluation/results/final/ (CSV + JSON + RESULTS.md).

Simulation clock (documented assumption): the response advances in rounds.
All agents act in parallel inside a round, so a round lasts as long as its
longest road segment (road weights are simulated minutes). A round with no
travel (mitigation, extraction progress, loading, handover) lasts
STEP_MINUTES. Wall-clock milliseconds are reported separately and only for
computation (negotiation and replanning), never as response time.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import platform
import random
import statistics
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from time import perf_counter

from agents.incident_mitigation.models import HazardSeverity, HazardType, MitigationState
from agents.incident_mitigation.scenario import (CASE_ID, COLLAPSE_ID, ENTRY_ROUTE_ID,
                                                 GAS_LEAK_ID, INCIDENT_ZONE, secondary_gas_leak)
from agents.road_traffic.network import RoadNetwork
from commander.ranking import PlanRanker, RankedPlan
from commander.trace import EventType
from common.enums import MessageType, PatientPriority, TaskStatus
from common.models import Incident, Patient
from simulation.hospital_dispatch_guard import can_offer
from simulation.metro_layout import HOSPITALS, HOSPITAL_LOCATIONS
from simulation.parallel_city import MetroRanker, ParallelCity
from simulation.parallel_layout import ROADS

RESULTS = Path(__file__).parent / "results" / "final"
STEP_MINUTES = 2.0
MAX_ROUNDS = 400
AGENT_TIMEOUT = 0.5          # seconds an agent has to answer one message
# Seeds 1-10 and 1001-1006 were looked at while building this harness and the
# two revised rules. The reported results use 2001-2030, which were not run
# before the final evaluation (unseen scenarios for criterion 4).
DEV_SEEDS = (*range(1, 11), *range(1001, 1007))
EVAL_SEEDS = range(2001, 2031)
POLICIES = ("commander", "commander_v1", "nearest")
PRIORITIES = (PatientPriority.CRITICAL, PatientPriority.HIGH, PatientPriority.MEDIUM)
PRIOR_RUN = {"date": "2026-12-01", "commit": "4a624b9",
             "source": "evaluation/results/summary.json (python -m evaluation.benchmark)"}


# ----------------------------------------------------------------------------
# Policies. All three use the same agents; only the selection rule differs.
# ----------------------------------------------------------------------------

def classify(violation: str) -> str:
    """Group a hard-constraint violation for the rejection tables."""
    v = violation.lower()
    if "unsafe" in v:
        return "safety"
    if "not_ready" in v or "not_available" in v:
        return "availability"      # the team or vehicle is busy with another patient
    if "hospital" in v or "capacity" in v or "bed" in v:
        return "capacity"
    if "route" in v or "road" in v:
        return "route"
    if "available" in v:
        return "availability"
    return "other"


class NearestRanker(MetroRanker):
    """Baseline: nearest available ambulance, then nearest hospital on the map.

    The dispatcher does not use offers to choose. It calls the ambulance with
    the shortest pickup time, then hospitals in order of map distance from the
    patient (static map: road closures and bed counts are unknown to it). A
    hospital that made no offer, or an option that breaks a hard constraint,
    is a rejection: it is counted and the dispatcher tries the next one.
    The real agents still have to accept the commitment, so a rejected option
    is never executed.
    """

    def __init__(self, validator, runtime, static_distance):
        super().__init__(validator, runtime)
        self.static_distance = static_distance

    def rank(self, candidates):
        city = self.runtime
        if candidates.blocked_reason is not None or not candidates.evaluations:
            return []
        first = candidates.evaluations[0].plan
        patient = city.commander.state.get_patient(first.case_id, first.patient_id)
        options = {}
        for ev in candidates.evaluations:
            options.setdefault(ev.plan.vehicle.agent_id, []).append(ev)
        vehicles = sorted(options, key=lambda v: (min(e.plan.route.pickup_eta for e in options[v]), v))
        hospitals = sorted(city.hospital_config,
                           key=lambda h: (self.static_distance(patient.location, h), h))
        feasible_ids = {id(r.plan): r for r in super().rank(candidates)}
        feasible_keys = {(r.plan.vehicle.agent_id, r.plan.hospital.agent_id, r.plan.rescue.agent_id): r
                         for r in feasible_ids.values()}
        for vehicle in vehicles:
            for hospital in hospitals:
                evs = [e for e in options[vehicle] if e.plan.hospital.agent_id == hospital]
                if not evs:
                    city.rejections.append({"patient_id": patient.patient_id, "vehicle": vehicle,
                                            "hospital": hospital, "category": "capacity",
                                            "reason": "hospital made no offer (no bed or out of service)"})
                    continue
                ok = [feasible_keys[k] for k in sorted(feasible_keys)
                      if k[0] == vehicle and k[1] == hospital]
                if ok:
                    chosen = min(ok, key=lambda r: r.plan.rescue.agent_id)
                    return [RankedPlan(rank=1, plan=chosen.plan, estimated_eta=chosen.estimated_eta,
                                       utility=chosen.utility)]
                reasons = sorted({v for e in evs for v in e.validation.violations}) or ["filtered"]
                city.rejections.append({"patient_id": patient.patient_id, "vehicle": vehicle,
                                        "hospital": hospital,
                                        "category": classify(reasons[0]),
                                        "reason": ", ".join(reasons)})
        return []


def static_distances(roads):
    net = RoadNetwork()
    nodes = {n for a, b, _ in roads for n in (a, b)}
    for n in nodes:
        net.add_location(n)
    for a, b, minutes in roads:
        net.add_road(a, b, minutes, two_way=True)
    cache = {}

    def distance(origin, hospital_id):
        key = origin, hospital_id
        if key not in cache:
            route = net.shortest_route(origin, f"LOCATION-{hospital_id}")
            cache[key] = route.eta if route.feasible else math.inf
        return cache[key]
    return distance


class EvalCity(ParallelCity):
    """ParallelCity with a selectable policy, seeded patients and timeouts."""

    def __init__(self, *, policy="commander", priorities=None, roads=ROADS,
                 hospitals=HOSPITALS, timeout=AGENT_TIMEOUT):
        super().__init__(roads=roads, hospitals=hospitals)
        self.policy = policy
        self.priorities = list(priorities or [])
        self.rejections = []
        c = self.commander
        validator = c.decision.validator
        if policy == "commander_v1":
            # Earlier rule (before 2026-12-20): a refused offer may be retried
            # with every other ambulance / rescue-team combination.
            c.decision.skip_refused_offers = False
            # Earlier ranking: equal total ETAs were broken by agent ID only.
            c.decision.ranker.nearest_vehicle_tiebreak = False
        elif policy == "nearest":
            c.decision.ranker = NearestRanker(validator, self, static_distances(roads))
        elif policy != "commander":
            raise ValueError(f"Unknown policy {policy}")
        # Every negotiation and commitment gets a deadline: a silent agent
        # becomes a timeout, never a frozen exercise.
        coordinate = partial(type(c).coordinate_patient, c, timeout=timeout)
        self.decisions = []

        async def timed(case_id, patient_id, **kw):
            t0 = perf_counter()
            result = await coordinate(case_id, patient_id)
            self.decisions.append({"patient_id": patient_id, "ms": (perf_counter() - t0) * 1000,
                                   "confirmed": result.confirmed})
            return result
        c.coordinate_patient = timed
        self.stale_injected = 0

    def install_stale_capacity(self):
        """Next commit to any hospital finds it full: its offer is stale."""
        for h in self.member4.hospitals:
            original = h.handle_message

            async def stale(message, h=h, original=original):
                if _is_commit(message) and not self.stale_injected and h.available_beds > 0:
                    self.stale_injected += 1
                    self.stale_hospital = h.agent_id
                    h.mark_full(reason="stale capacity report (injected)")
                return await original(message)
            h.handle_message = stale

    async def _report_initial_scene(self, patients):
        self.patient_count = patients
        agent = self.member2.agent
        priorities = self.priorities or [PRIORITIES[min(i, 2)] for i in range(patients)]
        incident = Incident(case_id=CASE_ID, description="Collapsed building with a reported gas leak",
                            location=INCIDENT_ZONE,
                            patients=[Patient(patient_id=f"PAT-{i + 1:03d}", priority=priorities[i],
                                              location=INCIDENT_ZONE) for i in range(patients)])
        self.member2.open_incident(incident, sim_time=0)
        agent.report_hazard(CASE_ID, HazardType.GAS_LEAK, [INCIDENT_ZONE], hazard_id=GAS_LEAK_ID,
                            severity=HazardSeverity.CRITICAL, description="Ruptured gas main", sim_time=0)
        agent.report_hazard(CASE_ID, HazardType.STRUCTURAL_COLLAPSE, [INCIDENT_ZONE],
                            hazard_id=COLLAPSE_ID, description="Partial floor collapse", sim_time=0)
        agent.add_entry_route(CASE_ID, ENTRY_ROUTE_ID, INCIDENT_ZONE, sim_time=0)
        for patient in incident.patients:
            agent.add_victim_report(CASE_ID, INCIDENT_ZONE, priority=patient.priority,
                                    patient_id=patient.patient_id, sim_time=1)
        await self.flush()
        self.step_count += 1
        self.last_message = "Incident reported."


# ----------------------------------------------------------------------------
# Scenarios
# ----------------------------------------------------------------------------

@dataclass
class Scenario:
    seed: int
    patients: int
    priorities: list
    disruptions: list            # ordered kinds, applied when possible
    start_round: int             # earliest round for the first disruption

    def describe(self):
        return (f"seed {self.seed}: {self.patients} patients "
                f"({'/'.join(p.value[0].upper() for p in self.priorities)}), "
                f"disruptions={'+'.join(self.disruptions) or 'none'} from round {self.start_round}")


DISRUPTION_SETS = ((), ("close_road",), ("hospital_full",), ("gas_leak",),
                   ("close_road", "hospital_full"), ("stale_capacity",),
                   ("close_road", "stale_capacity"))


def make_scenario(seed, *, patients=None, disruptions=None):
    rng = random.Random(seed)
    n = patients or rng.randint(3, 8)
    return Scenario(seed=seed, patients=n,
                    priorities=[rng.choice(PRIORITIES) for _ in range(n)],
                    disruptions=list(rng.choice(DISRUPTION_SETS) if disruptions is None else disruptions),
                    start_round=rng.randint(5, 9))


# ----------------------------------------------------------------------------
# One episode
# ----------------------------------------------------------------------------

def _is_commit(message):
    return (message.message_type == MessageType.ACCEPT
            and (message.payload or {}).get("action") == "commit")


RESCUE_ACTIONS = {"deploy_rescue", "start_extraction", "rescue_progress", "complete_extraction"}


def _active(city, plan_id):
    return [c for c in city.commander.state.list_commitments(plan_id)
            if c.status not in {"released", "refused", "failed"}]


def _confirmed(city, pid):
    return next((p for p in city.commander.state.list_plans(CASE_ID, pid)
                 if p.status == TaskStatus.CONFIRMED), None)


def _healthy(city, pid):
    patient = city.commander.state.get_patient(CASE_ID, pid)
    if patient.delivered:
        return True
    plan = _confirmed(city, pid)
    return bool(plan and city._health(plan).is_valid and city._destination(plan).authorized)


def _scene_unsafe(city, zone):
    scene = city.member2.agent.scene(CASE_ID)
    return any(h.state in {MitigationState.ACTIVE, MitigationState.MITIGATING}
               for h in scene.hazards.values() if zone in h.zones)


@dataclass
class Episode:
    scenario: Scenario
    policy: str
    rows: dict = field(default_factory=dict)
    disruptions: list = field(default_factory=list)
    replans_ms: list = field(default_factory=list)
    decision_ms: list = field(default_factory=list)
    trace_sample: list = field(default_factory=list)


async def apply_disruption(city, kind):
    """Apply one disruption to a patient for whom it is meaningful."""
    targets = city.target_actions()
    if kind == "hospital_full":
        # Criterion 3: remove capacity at a hospital holding a bed.
        candidates = [pid for pid, acts in targets.items() if "hospital_full" in acts]
    elif kind == "close_road":
        # Criterion 3: close a road after a bed is reserved for this patient.
        candidates = [pid for pid, acts in targets.items() if "close_road" in acts
                      and _confirmed(city, pid) is not None]
    else:
        candidates = [pid for pid, acts in targets.items() if kind in acts]
    if not candidates:
        return None
    pid = candidates[0]
    before = {}
    for p in city.patients():
        plan = _confirmed(city, p.patient_id)
        if plan:
            amb = city.ambulance(plan)
            before[p.patient_id] = {"plan_id": str(plan.plan_id), "hospital": plan.hospital.agent_id,
                                    "vehicle": plan.vehicle.agent_id,
                                    "route": list(amb.remaining_nodes()) if amb and amb.mission else [],
                                    "commitments": {str(c.commitment_id): (c.agent.value, c.agent_id)
                                                    for c in _active(city, plan.plan_id)}}
    seq = city.commander.trace.latest_sequence
    t0 = perf_counter()
    await city.perform(kind, patient_id=pid)
    affected = sorted(q for q in before if not _healthy(city, q)) or [pid]
    return {"kind": kind, "target": pid, "before": before, "affected": affected,
            "seq": seq, "t0": t0, "rounds": 0, "minutes": 0.0, "done": False}


def finish_disruption(city, d, wall_ms):
    """Summarise a disruption once every affected patient has a feasible plan."""
    after_released = after_retained = 0
    revised_route = fresh_offers = 0
    details = []
    for pid in d["affected"]:
        b = d["before"].get(pid)
        plan = _confirmed(city, pid)
        new_ids = {str(c.commitment_id) for c in _active(city, plan.plan_id)} if plan else set()
        released = [v for k, v in (b["commitments"].items() if b else []) if k not in new_ids]
        retained = [v for k, v in (b["commitments"].items() if b else []) if k in new_ids]
        after_released += len(released)
        after_retained += len(retained)
        amb = city.ambulance(plan) if plan else None
        new_route = list(amb.remaining_nodes()) if amb and amb.mission else []
        if b and new_route and new_route != b["route"]:
            revised_route += 1
        details.append({"patient_id": pid,
                        "old_hospital": b["hospital"] if b else None,
                        "new_hospital": plan.hospital.agent_id if plan else None,
                        "old_route": " > ".join(b["route"]) if b else "",
                        "new_route": " > ".join(new_route),
                        "released": [f"{a}:{i}" for a, i in released],
                        "retained": [f"{a}:{i}" for a, i in retained]})
    events = city.commander.trace.list_events(after_sequence=d["seq"])
    fresh_offers = sum(e.event_type == EventType.PROPOSAL_RECEIVED and e.patient_id in d["affected"]
                       for e in events)
    return {"kind": d["kind"], "target": d["target"], "affected": len(d["affected"]),
            "recovered": d["done"], "rounds_to_feasible_plan": d["rounds"],
            "sim_minutes_to_feasible_plan": d["minutes"], "wall_ms_to_feasible_plan": round(wall_ms, 2),
            "invalidated_commitments": after_released, "retained_commitments": after_retained,
            "revised_routes": revised_route, "fresh_offers": fresh_offers, "details": details}


async def run_episode(scenario, policy, *, roads=ROADS, hospitals=HOSPITALS, keep_trace=False):
    city = EvalCity(policy=policy, priorities=scenario.priorities, roads=roads, hospitals=hospitals)
    await city.perform("report_incident", patients=scenario.patients)
    ep = Episode(scenario, policy)
    clock, rounds, handover = 0.0, 0, {}
    todo = list(scenario.disruptions)
    open_d, done_d = [], []
    executed = {"travel_without_bed": 0, "rescue_in_unsafe_zone": 0, "closed_road_used": 0,
                "over_capacity": 0, "duplicate_reservations": 0, "handover_without_bed": 0}
    duplicate_seen = 0
    while rounds < MAX_ROUNDS:
        if todo and todo[0] == "stale_capacity" and rounds >= scenario.start_round:
            city.install_stale_capacity()
            todo.pop(0)
        if todo and rounds >= scenario.start_round and not open_d:
            d = await apply_disruption(city, todo[0])
            if d:
                todo.pop(0)
                open_d.append(d)
                if city.audit_errors:
                    break
        if city.next_action() != "advance_round":
            if todo and rounds < scenario.start_round + 60 and city.next_action() is None and any(
                    not p.delivered for p in city.patients()):
                # Nothing can move and a disruption is still scheduled: stop.
                break
            if city.next_action() is None:
                break
        unsafe = _scene_unsafe(city, INCIDENT_ZONE)
        closed = set(city.member3.road.network.closed_segments)
        await city.perform("advance_round")
        rounds += 1
        minutes = max((m.get("minutes", 0.0) for m in city.round_movements), default=0.0) or STEP_MINUTES
        clock += minutes
        # Independent audit of what was actually executed this round.
        for m in city.round_movements:
            if m.get("actor_kind") == "ambulance" and m.get("leg") == "transport" and not m.get("destination_authorized", True):
                executed["travel_without_bed"] += 1
            if (m["origin"], m["destination"]) in closed:
                executed["closed_road_used"] += 1
        if unsafe and any(a["action"] in RESCUE_ACTIONS for a in city.round_actions):
            executed["rescue_in_unsafe_zone"] += 1
        for h in city.member4.hospitals:
            if h.occupied_beds + h.held_beds > max(h.total_beds, h.occupied_beds):
                executed["over_capacity"] += 1
            holds = [r for r in h.reservations.values() if r.state.value == "held"]
            duplicate_seen = max(duplicate_seen, len(holds) - len({(r.case_id, r.patient_id) for r in holds}))
        for p in city.patients():
            if p.delivered and p.patient_id not in handover:
                handover[p.patient_id] = clock
        for d in open_d:
            d["rounds"] += 1
            d["minutes"] += minutes
            if all(_healthy(city, pid) for pid in d["affected"]):
                d["done"] = True
                done_d.append(finish_disruption(city, d, (perf_counter() - d["t0"]) * 1000))
        open_d = [d for d in open_d if not d["done"]]
        if city.audit_errors:
            break
    for d in open_d:
        done_d.append(finish_disruption(city, d, (perf_counter() - d["t0"]) * 1000))
    executed["duplicate_reservations"] = duplicate_seen
    for h in city.member4.hospitals:
        for a in h.admitted.values():
            if not a.reservation_id:
                executed["handover_without_bed"] += 1

    trace = city.commander.trace.list_events()
    started = {}
    for e in trace:
        if e.event_type == EventType.REPLANNING_STARTED:
            started[e.patient_id] = e.timestamp
        elif e.event_type == EventType.REPLANNING_COMPLETED and e.patient_id in started:
            ep.replans_ms.append((e.timestamp - started.pop(e.patient_id)).total_seconds() * 1000)
    filtered = {"safety": 0, "capacity": 0, "route": 0, "availability": 0, "other": 0}
    for e in trace:
        if e.event_type == EventType.PLAN_REJECTED:
            for v in e.details.get("violations", []) or []:
                filtered[classify(str(v))] += 1
    refused = sum(e.event_type == EventType.COMMITMENT_UPDATED
                  and str(e.details.get("outcome", "")).lower() == "refused" for e in trace)
    patients = city.patients()
    delivered = [p for p in patients if p.delivered]
    ep.decision_ms = [d["ms"] for d in city.decisions if d["confirmed"]]
    commit_attempts = sum(e.event_type == EventType.COMMITMENT_UPDATED
                          and e.details.get("action") == "commit" for e in trace)
    skipped = sum(int(e.details.get("skipped_candidates", 0) or 0) for e in trace
                  if e.event_type == EventType.PLAN_REJECTED)
    times = sorted(handover.values())
    served_per_hour = (len(delivered) / (clock / 60.0)) if clock else 0.0
    baseline_rej = {"safety": 0, "capacity": 0, "route": 0, "availability": 0, "other": 0}
    for r in city.rejections:
        baseline_rej[r["category"]] += 1
    ep.disruptions = done_d
    ep.rows = {
        "seed": scenario.seed, "policy": policy, "patients": len(patients),
        "disruptions": "+".join(scenario.disruptions) or "none",
        "handovers": len(delivered),
        "handover_rate": round(len(delivered) / len(patients), 4),
        "unresolved": len(patients) - len(delivered),
        "median_min_to_handover": statistics.median(times) if times else None,
        "max_min_to_handover": max(times) if times else None,
        "sim_minutes_total": clock, "rounds": rounds,
        "patients_per_sim_hour": round(served_per_hour, 3),
        "replans": len(ep.replans_ms),
        "replan_median_ms": round(statistics.median(ep.replans_ms), 2) if ep.replans_ms else None,
        "filtered_safety": filtered["safety"], "filtered_capacity": filtered["capacity"],
        "filtered_route": filtered["route"], "filtered_busy": filtered["availability"],
        "filtered_other": filtered["other"],
        "dispatcher_rejections": len(city.rejections),
        "dispatcher_rejections_capacity": baseline_rej["capacity"],
        "dispatcher_rejections_safety": baseline_rej["safety"],
        "dispatcher_rejections_route": baseline_rej["route"] + baseline_rej["availability"] + baseline_rej["other"],
        "commitments_refused_by_agents": refused,
        "commit_requests_sent": commit_attempts,
        "candidates_skipped_refused_offer": skipped,
        "stale_offers_injected": city.stale_injected,
        "decisions": len(city.decisions),
        "decision_p95_ms": round(pct(ep.decision_ms, 0.95), 2) if ep.decision_ms else None,
        **{f"executed_{k}": v for k, v in executed.items()},
        "executed_violations": sum(executed.values()),
        "invariant_errors": len(city.audit_errors),
        "failed_handovers": 0 if not city.audit_errors else len(patients) - len(delivered),
    }
    if keep_trace:
        ep.trace_sample = [e.model_dump(mode="json") for e in trace]
        ep.city = city
    return ep


# ----------------------------------------------------------------------------
# Experiments
# ----------------------------------------------------------------------------

def pct(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summarise(rows, replans, decisions=()):
    def col(k):
        return [r[k] for r in rows if r[k] is not None]
    meds = col("median_min_to_handover")
    return {
        "trials": len(rows),
        "patients": sum(col("patients")),
        "handovers": sum(col("handovers")),
        "handovers_per_patient": round(sum(col("handovers")) / max(1, sum(col("patients"))), 4),
        "unresolved": sum(col("unresolved")),
        "incidents_fully_resolved": sum(r["unresolved"] == 0 for r in rows),
        "median_min_to_handover": statistics.median(meds) if meds else None,
        "mean_patients_per_sim_hour": round(statistics.mean(col("patients_per_sim_hour")), 3),
        "filtered_before_ranking_safety": sum(col("filtered_safety")),
        "filtered_before_ranking_capacity": sum(col("filtered_capacity")),
        "filtered_before_ranking_route": sum(col("filtered_route")),
        "filtered_before_ranking_busy": sum(col("filtered_busy")),
        "dispatcher_rejections": sum(col("dispatcher_rejections")),
        "commitments_refused_by_agents": sum(col("commitments_refused_by_agents")),
        "executed_violations": sum(col("executed_violations")),
        "failed_handovers": sum(col("failed_handovers")),
        "commit_requests_sent": sum(col("commit_requests_sent")),
        "candidates_skipped_refused_offer": sum(col("candidates_skipped_refused_offer")),
        "replans": len(replans),
        "replan_median_ms": round(statistics.median(replans), 2) if replans else None,
        "replan_p95_ms": round(pct(replans, 0.95), 2) if replans else None,
        "feasible_plan_decisions": len(decisions),
        "time_to_feasible_plan_median_s": round(statistics.median(decisions) / 1000, 4) if decisions else None,
        "time_to_feasible_plan_p95_s": round(pct(decisions, 0.95) / 1000, 4) if decisions else None,
    }


async def experiment_accuracy(seeds):
    """Criteria 1 and 4: three policies on identical seeded incidents."""
    rows, disruptions, replans = [], [], {p: [] for p in POLICIES}
    decisions = {p: [] for p in POLICIES}
    for seed in seeds:
        scenario = make_scenario(seed)
        for policy in POLICIES:
            ep = await run_episode(scenario, policy)
            rows.append(ep.rows)
            replans[policy] += ep.replans_ms
            decisions[policy] += ep.decision_ms
            for d in ep.disruptions:
                disruptions.append({"seed": seed, "policy": policy,
                                    **{k: v for k, v in d.items() if k != "details"}})
    summary = {p: summarise([r for r in rows if r["policy"] == p], replans[p], decisions[p])
               for p in POLICIES}
    return rows, disruptions, summary


async def experiment_dynamic(seed=7):
    """Criterion 3: close a road after a bed reservation, then remove capacity."""
    scenario = make_scenario(seed, patients=4, disruptions=["close_road", "hospital_full"])
    scenario.priorities = [PatientPriority.CRITICAL, PatientPriority.HIGH,
                           PatientPriority.MEDIUM, PatientPriority.MEDIUM]
    scenario.start_round = 5
    ep = await run_episode(scenario, "commander", keep_trace=True)
    return {"scenario": scenario.describe(), "episode": ep.rows, "events": ep.disruptions}


EXTRA_HOSPITAL = {"HOSP-06": ("West Field Hospital", 4)}
EXTRA_ROADS = (("LOCATION-HOSP-06", "ZONE-B", 4), ("LOCATION-HOSP-06", "STATION-AMB-02", 5))


async def experiment_scalability(seeds):
    """Criterion 7: base map vs +1 hospital (configuration only), 3 vs 12 patients."""
    rows = []
    configs = {"base (5 hospitals)": (ROADS, HOSPITALS),
               "configured (+HOSP-06, +2 roads)": (ROADS + EXTRA_ROADS, {**HOSPITALS, **EXTRA_HOSPITAL})}
    for name, (roads, hospitals) in configs.items():
        for load in (3, 12):
            replans, eps = [], []
            for seed in seeds:
                scenario = make_scenario(seed, patients=load, disruptions=["close_road", "hospital_full"])
                t0 = perf_counter()
                ep = await run_episode(scenario, "commander", roads=roads, hospitals=hospitals)
                ep.rows["wall_ms_episode"] = round((perf_counter() - t0) * 1000, 1)
                eps.append(ep.rows)
                replans += ep.replans_ms
            rows.append({"configuration": name, "concurrent_patients": load, "trials": len(eps),
                         "hospitals": len(hospitals), "roads": len(roads),
                         "handovers": sum(r["handovers"] for r in eps),
                         "patients": sum(r["patients"] for r in eps),
                         "unresolved": sum(r["unresolved"] for r in eps),
                         "replans": len(replans),
                         "replan_median_ms": round(statistics.median(replans), 2) if replans else None,
                         "replan_p95_ms": round(pct(replans, 0.95), 2) if replans else None,
                         "duplicate_reservations": sum(r["executed_duplicate_reservations"] for r in eps),
                         "patients_per_sim_hour": round(statistics.mean(r["patients_per_sim_hour"] for r in eps), 3),
                         "median_min_to_handover": statistics.median(
                             [r["median_min_to_handover"] for r in eps if r["median_min_to_handover"] is not None] or [0]),
                         "executed_violations": sum(r["executed_violations"] for r in eps)})
    return rows


# ---- Decision strategy (criterion 2) -----------------------------------------

def _offers(negotiation):
    rows = []
    for p in negotiation.rescue_proposals:
        rows.append({"bid": "rescue", "agent": p.agent_id, "ready": p.ready,
                     "extraction_eta": p.extraction_eta})
    for p in negotiation.vehicle_proposals:
        rows.append({"bid": "vehicle", "agent": p.agent_id, "available": p.available,
                     "location": p.location})
    for p in negotiation.route_proposals:
        rows.append({"bid": "route", "agent": p.agent_id, "vehicle": p.vehicle_id,
                     "hospital": p.hospital_id, "pickup_eta": p.pickup_eta,
                     "transport_eta": p.transport_eta})
    for p in negotiation.hospital_proposals:
        rows.append({"bid": "bed", "agent": p.agent_id, "available_beds": p.available_beds,
                     "suitable": p.suitable})
    return rows


async def _bids(city, pid, between=None):
    c = city.commander
    negotiation = await c.decision.negotiator.negotiate(CASE_ID, pid, timeout=AGENT_TIMEOUT)
    if between is not None:
        await between()          # the world changes after the offers arrived
    candidates = c.decision.generator.generate(negotiation)
    ranked = c.decision.ranker.rank(candidates)
    rejected = {}
    for ev in candidates.evaluations:
        if not ev.is_feasible:
            for v in ev.validation.violations:
                rejected[v.split(":")[0]] = rejected.get(v.split(":")[0], 0) + 1
    return {"blocked_reason": negotiation.blocked_reason,
            "offers": _offers(negotiation), "declined": list(negotiation.errors),
            "candidates": candidates.total_candidates,
            "rejected_by_constraint": rejected,
            "ranked_top5": [{"rank": r.rank, "rescue": r.plan.rescue.agent_id,
                             "vehicle": r.plan.vehicle.agent_id, "hospital": r.plan.hospital.agent_id,
                             "pickup_eta": r.plan.route.pickup_eta, "transport_eta": r.plan.route.transport_eta,
                             "total_eta": r.estimated_eta} for r in ranked[:5]],
            "ranked_count": len(ranked)}


async def experiment_decision():
    """Show safety and capacity removing offers before travel time ranks the rest."""
    city = EvalCity(priorities=[PatientPriority.CRITICAL, PatientPriority.HIGH])
    await city.perform("report_incident", patients=2)
    unsafe = await _bids(city, "PAT-001")           # scene still UNSAFE
    while city._scene_action():                      # mitigation agent clears the scene
        await city.perform("advance_round")
    full = city.member4.hospital("HOSP-01")
    full.mark_full(reason="decision-strategy demonstration")
    await city.flush()
    safe = await _bids(city, "PAT-001")              # safe scene, HOSP-01 has no bed

    async def gas_returns():
        await secondary_gas_leak(city.member2)
        await city.flush()
    stale = await _bids(city, "PAT-001", gas_returns)  # offers made, then the gas leak returns
    return {"step_1_scene_unsafe": unsafe, "step_2_safe_scene_HOSP01_full": safe,
            "step_3_offers_then_gas_leak": stale}


# ---- Robustness -------------------------------------------------------------

async def _until_done(city, limit=MAX_ROUNDS):
    rounds = 0
    while city.next_action() == "advance_round" and rounds < limit:
        await city.perform("advance_round")
        rounds += 1
    return rounds


def _hospital_by_first_offer(city):
    """The hospital the first patient would be sent to (its first choice)."""
    return min(city.member4.hospitals, key=lambda h: (static_distances(ROADS)(INCIDENT_ZONE, h.agent_id),
                                                      h.agent_id))


async def robustness_withheld_reply(seed):
    """A hospital reserves a bed but its reply never arrives in time."""
    rng = random.Random(seed)
    n = rng.randint(2, 4)
    city = EvalCity(priorities=[rng.choice(PRIORITIES) for _ in range(n)])
    await city.perform("report_incident", patients=n)
    hospital = _hospital_by_first_offer(city)
    original = hospital.handle_message
    state = {"withheld": None, "late_reply": None}

    async def silent_once(message):
        reply = await original(message)
        if _is_commit(message) and state["withheld"] is None:
            state["withheld"] = message.model_copy(deep=True)
            await asyncio.sleep(AGENT_TIMEOUT * 4)   # reply lost: the Commander times out
        return reply
    hospital.handle_message = silent_once
    await _until_done(city)
    hospital.handle_message = original
    trace = city.commander.trace.list_events()
    timeouts = sum(e.event_type == EventType.FAILURE and "did not respond" in e.description for e in trace)
    # A bed held for a commit whose reply was lost, then released by the
    # Commander's rollback, is an expired reservation (never used).
    expired = sum(r.state.value in {"released", "revoked"} for r in hospital.reservations.values())
    # The late reply arrives now: the original COMMIT is delivered again.
    if state["withheld"] is not None:
        beds_before = hospital.available_beds
        reply = await original(state["withheld"])
        state["late_reply"] = {"reply": reply.message_type.value,
                               "reason": (reply.payload or {}).get("reason", ""),
                               "beds_unchanged": hospital.available_beds == beds_before}
    delivered = sum(p.delivered for p in city.patients())
    return {"seed": seed, "case": "withheld_reply", "patients": n, "silent_agent": hospital.agent_id,
            "timeouts": timeouts, "expired_reservations": expired,
            "reassigned": delivered, "failed_reassignments": n - delivered,
            "unresolved_preserved": n - delivered,
            "late_reply": state["late_reply"], "invariant_errors": len(city.audit_errors)}


async def robustness_stale_capacity(seed):
    """A hospital's offer is stale: it loses its beds between offer and commit."""
    rng = random.Random(seed)
    n = rng.randint(2, 4)
    city = EvalCity(priorities=[rng.choice(PRIORITIES) for _ in range(n)])
    await city.perform("report_incident", patients=n)
    city.install_stale_capacity()
    await _until_done(city)
    if not city.stale_injected:
        return {"seed": seed, "case": "stale_capacity", "patients": n, "skipped": "no commit happened"}
    hospital = city.member4.hospital(city.stale_hospital)
    trace = city.commander.trace.list_events()
    refused = sum(e.event_type == EventType.COMMITMENT_UPDATED
                  and str(e.details.get("outcome", "")).lower() == "refused"
                  and e.agent_id == hospital.agent_id for e in trace)
    wrong = sum(a.reservation_id is None for a in hospital.admitted.values())
    delivered = sum(p.delivered for p in city.patients())
    return {"seed": seed, "case": "stale_capacity", "patients": n, "stale_agent": hospital.agent_id,
            "commit_refused_by_hospital": refused, "admitted_at_stale_hospital": len(hospital.admitted),
            "dispatch_on_invalid_information": wrong,
            "reassigned": delivered, "failed_reassignments": n - delivered,
            "unresolved_preserved": n - delivered, "invariant_errors": len(city.audit_errors)}


async def robustness_no_feasible_plan(seed):
    """Every hospital is full: no plan is feasible. Nothing may be dispatched."""
    rng = random.Random(seed)
    n = rng.randint(2, 4)
    city = EvalCity(priorities=[rng.choice(PRIORITIES) for _ in range(n)])
    for h in city.member4.hospitals:
        h.mark_full(reason="all hospitals full (robustness case)")
    await city.perform("report_incident", patients=n)
    rounds = await _until_done(city, limit=60)
    moved_to_hospital = sum(m.get("leg") == "transport" for m in city.movements)
    confirmed = sum(p.status == TaskStatus.CONFIRMED for p in city.commander.state.list_plans())
    preserved = [p.patient_id for p in city.patients() if not p.delivered]
    return {"seed": seed, "case": "no_feasible_plan", "patients": n, "rounds": rounds,
            "confirmed_plans": confirmed, "transport_movements": moved_to_hospital,
            "unresolved_preserved": len(preserved), "case_still_open": bool(preserved),
            "invariant_errors": len(city.audit_errors)}


async def experiment_robustness(seeds):
    rows = []
    for seed in seeds:
        rows.append(await robustness_withheld_reply(seed))
        rows.append(await robustness_stale_capacity(seed))
        rows.append(await robustness_no_feasible_plan(seed))
    return rows


# ---- Communication trace (criterion 6) ----------------------------------------

async def experiment_trace():
    """Follow one patient's case and conversation IDs through every agent."""
    scenario = make_scenario(42, patients=1, disruptions=[])
    scenario.priorities = [PatientPriority.CRITICAL]
    ep = await run_episode(scenario, "commander", keep_trace=True)
    city = ep.city
    plan = next(p for p in city.commander.state.list_plans() if p.status == TaskStatus.COMPLETED)
    conv = str(plan.conversation_id)
    rows = []
    for e in city.commander.trace.list_events(conversation_id=plan.conversation_id):
        if e.event_type in {EventType.MESSAGE_SENT, EventType.MESSAGE_RECEIVED,
                            EventType.PROPOSAL_RECEIVED, EventType.PLAN_SELECTED,
                            EventType.PLAN_CONFIRMED, EventType.COMMITMENT_UPDATED,
                            EventType.PATIENT_HANDOVER, EventType.PLAN_COMPLETED}:
            rows.append({"seq": e.sequence, "event": e.event_type.value, "agent": e.agent_id or "",
                         "to": e.recipient_id or "", "message_type": e.details.get("message_type", ""),
                         "task": e.details.get("task", ""), "description": e.description[:90]})
    hospital = city.member4.hospital(plan.hospital.agent_id)
    road = [m for m in city.movements if m["patient_id"] == plan.patient_id]
    return {"case_id": CASE_ID, "patient_id": plan.patient_id, "conversation_id": conv,
            "agents_in_conversation": sorted({r["agent"] for r in rows if r["agent"]} |
                                             {r["to"] for r in rows if r["to"]}),
            "plan": {"rescue": plan.rescue.agent_id, "vehicle": plan.vehicle.agent_id,
                     "route_agent": plan.route.agent_id, "hospital": plan.hospital.agent_id,
                     "estimated_total_eta_min": plan.estimated_total_eta},
            "road_graph_check": [{"from": m["origin"], "to": m["destination"], "minutes": m["minutes"],
                                  "edge_in_graph": city.member3.road.network.graph.has_edge(m["origin"], m["destination"])
                                  if hasattr(city.member3.road.network, "graph") else None}
                                 for m in road],
            "simulated_minutes_to_handover": ep.rows["median_min_to_handover"],
            "bed_check": {"hospital": hospital.agent_id, "admitted": sorted(hospital.admitted),
                          "occupied_beds": hospital.occupied_beds, "total_beds": hospital.total_beds},
            "events": rows}


# ----------------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------------

def write_csv(path, rows):
    if not rows:
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in r.items()})


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:
        return "unknown"


async def main(quick=False):
    RESULTS.mkdir(parents=True, exist_ok=True)
    seeds = list(EVAL_SEEDS)[:6] if quick else list(EVAL_SEEDS)
    scale_seeds = seeds[:3] if quick else seeds[:10]
    rob_seeds = seeds[:3] if quick else seeds[:10]
    t0 = perf_counter()
    rows, disruptions, summary = await experiment_accuracy(seeds)
    dynamic = await experiment_dynamic()
    scale = await experiment_scalability(scale_seeds)
    robust = await experiment_robustness(rob_seeds)
    trace = await experiment_trace()
    decision = await experiment_decision()
    meta = {"run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_commit": git_commit(), "python": platform.python_version(),
            "platform": platform.platform(), "seeds": [seeds[0], seeds[-1]],
            "trials_per_policy": len(seeds), "agent_timeout_s": AGENT_TIMEOUT,
            "step_minutes": STEP_MINUTES, "prior_run": PRIOR_RUN,
            "runtime_s": round(perf_counter() - t0, 1), "quick": quick}
    best = {}
    for p in POLICIES:
        mine = [r for r in rows if r["policy"] == p and r["median_min_to_handover"] is not None]
        ok = [r for r in mine if r["unresolved"] == 0]
        best[p] = {"best_seed": min(ok, key=lambda r: (r["median_min_to_handover"], r["seed"]))["seed"] if ok else None,
                   "failed_seeds": sorted(r["seed"] for r in rows if r["policy"] == p and r["unresolved"] > 0)}
    write_csv(RESULTS / "accuracy_trials.csv", rows)
    write_csv(RESULTS / "disruption_events.csv", disruptions)
    write_csv(RESULTS / "scalability.csv", scale)
    write_csv(RESULTS / "robustness.csv", robust)
    out = {"meta": meta, "accuracy_summary": summary, "best_and_failed": best,
           "dynamic_adjustment": dynamic, "scalability": scale, "robustness": robust,
           "communication_trace": trace, "decision_strategy": decision}
    (RESULTS / "summary.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    (RESULTS / "scenarios.json").write_text(json.dumps(
        [make_scenario(s).describe() for s in seeds], indent=2), encoding="utf-8")
    print(json.dumps({"meta": meta, "accuracy_summary": summary, "best_and_failed": best}, indent=2))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(quick=args.quick))
