"""Compare initial planning with a nearest-choice baseline and measure recovery.

Run from the repository root: python -m evaluation.benchmark --trials 20
"""
import argparse
import asyncio
import csv
import json
import math
import platform
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

from common.enums import AgentStatus, AgentType, HazardStatus, TaskStatus
from commander.trace import EventType
from tests.test_decision import setup, CASE, PATIENT
from tests.test_replanning import prepare, close_pickup, update
from tests.test_communication_integration import IntegratedMockAgent

VEHICLES = ("AMB-01", "AMB-02")
HOSPITALS = ("HOSP-01", "HOSP-02")
PICKUP = {"AMB-01": 4.0, "AMB-02": 9.0}
TRANSPORT = {
    ("AMB-01", "HOSP-01"): 16.0,
    ("AMB-01", "HOSP-02"): 18.0,
    ("AMB-02", "HOSP-01"): 6.0,
    ("AMB-02", "HOSP-02"): 7.0,
}
EXTRACTION = 10.0


@dataclass(frozen=True)
class Scenario:
    name: str
    safe: bool = True
    full: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    closed: tuple[str, ...] = ()  # vehicles whose direct pickup edge is closed


SCENARIOS = (
    Scenario("normal"),
    Scenario("nearest_hospital_full", full=("HOSP-01",)),
    Scenario("nearest_pickup_closed", closed=("AMB-01",)),
    Scenario("nearest_ambulance_failed", failed=("AMB-01",)),
    Scenario("unsafe_scene", safe=False),
    Scenario("all_hospitals_full", full=HOSPITALS),
    Scenario("all_pickups_closed", closed=VEHICLES),
)
DISRUPTIONS = ("road_closed", "reservation_revoked", "ambulance_failed", "unsafe_scene", "release_failed")


def eta(vehicle, hospital):
    return max(EXTRACTION, PICKUP[vehicle]) + TRANSPORT[vehicle, hospital]


def oracle_violations(scenario, vehicle, hospital):
    """Independent fixture-level feasibility oracle, not Commander code."""
    reasons = []
    if not scenario.safe:
        reasons.append("unsafe_scene")
    if vehicle in scenario.failed:
        reasons.append("ambulance_failed")
    if hospital in scenario.full:
        reasons.append("hospital_full")
    if vehicle in scenario.closed:
        reasons.append("pickup_closed")
    return reasons


def nearest_baseline(scenario):
    """Select nearest ambulance, then nearest hospital, without constraint checks.

    The oracle evaluates the selected pair afterwards; no resources are reserved.
    """
    vehicle = min(VEHICLES, key=lambda v: (PICKUP[v], v))
    hospital = min(HOSPITALS, key=lambda h: (TRANSPORT[vehicle, h], h))
    return vehicle, hospital, oracle_violations(scenario, vehicle, hospital)


def feasible_pairs(scenario):
    return [(v, h) for v in VEHICLES for h in HOSPITALS
            if not oracle_violations(scenario, v, h)]


async def configure(scenario):
    commander = setup()
    road = commander.registry.get("ROAD-01")
    original = road.handle_message

    async def fixture_routes(message):
        response = await original(message)
        proposal = response.payload.get("proposal")
        if proposal is not None:
            v, h = proposal["vehicle_id"], proposal["hospital_id"]
            proposal["pickup_eta"] = PICKUP[v]
            proposal["transport_eta"] = TRANSPORT[v, h]
        return response

    road.handle_message = fixture_routes
    for hospital in scenario.full:
        commander.registry.get(hospital).offer_agent.mode = "full"
    for vehicle in scenario.failed:
        commander.update_agent_status(vehicle, AgentStatus.FAILED)
    if not scenario.safe:
        commander.update_hazard(CASE, HazardStatus.UNSAFE, [])
    for vehicle in scenario.closed:
        await commander.process_update(update(commander, "ROAD-01", "road_closed",
                                             origin=f"STATION-{vehicle}", destination="ZONE-A"))
    return commander


async def evaluate_initial(scenario, trial=1):
    commander = await configure(scenario)
    bv, bh, violations = nearest_baseline(scenario)
    possible = feasible_pairs(scenario)
    start = perf_counter()
    result = await commander.coordinate_patient(CASE, PATIENT)
    elapsed = (perf_counter() - start) * 1000
    plan = result.plan
    if result.confirmed:
        assert plan is not None
        v, h = plan.vehicle.agent_id, plan.hospital.agent_id
        assert not oracle_violations(scenario, v, h)
        assert commander.state.has_full_commitment_bundle(plan.plan_id)
        assert math.isclose(plan.estimated_total_eta, eta(v, h))
        assert math.isclose(plan.estimated_total_eta, min(eta(*p) for p in possible))
    else:
        assert result.status == "blocked" and not possible
        assert not result.unresolved_commitments
    return {
        "trial": trial, "scenario": scenario.name,
        "feasible_pair_count": len(possible),
        "baseline_vehicle": bv, "baseline_hospital": bh,
        "baseline_feasible": not violations,
        "baseline_violations": ";".join(violations),
        "baseline_eta_minutes": eta(bv, bh) if not violations else None,
        "commander_status": result.status,
        "commander_vehicle": plan.vehicle.agent_id if plan else None,
        "commander_hospital": plan.hospital.agent_id if plan else None,
        "commander_eta_minutes": plan.estimated_total_eta if plan else None,
        "commander_reason": result.reason,
        "coordination_ms": elapsed,
        "attempted_plans": len(result.attempted_plan_ids),
        "plan_rejected_events": len(commander.trace.list_events(event_type=EventType.PLAN_REJECTED)),
        "unresolved_commitments": len(result.unresolved_commitments),
        "patient_delivered": commander.state.get_patient(CASE, PATIENT).delivered,
    }


async def evaluate_disruption(kind, trial=1):
    commander, old = await prepare()
    if kind in {"road_closed", "release_failed"}:
        if kind == "release_failed":
            commander.registry.get(old.vehicle.agent_id).commitment_agent.mode = "release_refused"
        message = close_pickup(commander, old)
    elif kind == "reservation_revoked":
        hospital = commander.registry.get(old.hospital.agent_id)
        hospital.offer_agent.mode = "full"
        reservation = next(c.reservation_id for c in commander.state.list_commitments(old.plan_id)
                           if c.agent_id == hospital.agent_id)
        message = update(commander, hospital.agent_id, kind, plan=old, reservation_id=reservation)
    elif kind == "ambulance_failed":
        message = update(commander, old.vehicle.agent_id, "agent_status", status="failed")
    elif kind == "unsafe_scene":
        commander.register_agent(IntegratedMockAgent("MIT-01", AgentType.INCIDENT_MITIGATION))
        message = update(commander, "MIT-01", "hazard_changed", hazard_status="unsafe", safe_zones=[])
    else:
        raise ValueError(f"Unknown disruption: {kind}")
    start = perf_counter()
    result, = await commander.process_update(message)
    wall_ms = (perf_counter() - start) * 1000
    expected = {"unsafe_scene": "blocked", "release_failed": "recovery_required"}.get(kind, "replanned")
    assert result.status == expected
    commitments = commander.state.list_commitments(old.plan_id)
    assert commander.state.get_plan(old.plan_id).status == TaskStatus.FAILED
    released = sum(c.status == "released" for c in commitments)
    if result.status == "replanned":
        assert released == len(commitments)
        assert result.plan.plan_id != old.plan_id
        assert commander.state.has_full_commitment_bundle(result.plan.plan_id)
        assert not commander.decision.updates.violations(result.plan)
        if kind in {"road_closed", "ambulance_failed"}:
            assert result.plan.vehicle.agent_id != old.vehicle.agent_id
        if kind == "reservation_revoked":
            assert result.plan.hospital.agent_id != old.hospital.agent_id
    elif kind == "release_failed":
        assert result.unresolved_commitments and result.plan is None
        assert commander.decision.commitments.is_quarantined(old.vehicle.agent_id)
    else:
        assert released == len(commitments) and result.plan is None
    return {
        "trial": trial, "scenario": kind, "status": result.status,
        "expected_status": expected, "old_vehicle": old.vehicle.agent_id,
        "old_hospital": old.hospital.agent_id,
        "new_vehicle": result.plan.vehicle.agent_id if result.plan else None,
        "new_hospital": result.plan.hospital.agent_id if result.plan else None,
        "old_eta_minutes": old.estimated_total_eta,
        "new_eta_minutes": result.plan.estimated_total_eta if result.plan else None,
        "replanning_ms": result.elapsed_seconds * 1000,
        "update_wall_ms": wall_ms,
        "old_commitments": len(commitments), "old_released": released,
        "unresolved_commitments": len(result.unresolved_commitments),
        "reason": result.reason,
    }


def latency_stats(values):
    values = sorted(values)
    if not values:
        return None
    return {"count": len(values), "mean_ms": statistics.mean(values),
            "median_ms": statistics.median(values),
            "p95_ms": values[math.ceil(0.95 * len(values)) - 1],
            "min_ms": values[0], "max_ms": values[-1]}


def summarize(initial, disruptions):
    paired = [r for r in initial if r["baseline_feasible"] and r["commander_status"] == "confirmed"]
    possible = [r for r in initial if r["feasible_pair_count"] > 0]
    return {
        "initial_trials": len(initial),
        "baseline_feasible_selections": sum(r["baseline_feasible"] for r in initial),
        "baseline_infeasible_selections": sum(not r["baseline_feasible"] for r in initial),
        "commander_confirmed": sum(r["commander_status"] == "confirmed" for r in initial),
        "commander_blocked": sum(r["commander_status"] == "blocked" for r in initial),
        "scenarios_with_feasible_pair_trials": len(possible),
        "matched_feasible_trials": len(paired),
        "paired_mean_baseline_eta_minutes": statistics.mean(r["baseline_eta_minutes"] for r in paired) if paired else None,
        "paired_mean_commander_eta_minutes": statistics.mean(r["commander_eta_minutes"] for r in paired) if paired else None,
        "coordination_latency": latency_stats([r["coordination_ms"] for r in initial]),
        "disruption_trials": len(disruptions),
        "correct_disruption_outcomes": sum(r["status"] == r["expected_status"] for r in disruptions),
        "successful_replans": sum(r["status"] == "replanned" for r in disruptions),
        "blocked_disruptions": sum(r["status"] == "blocked" for r in disruptions),
        "recovery_required_disruptions": sum(r["status"] == "recovery_required" for r in disruptions),
        "successful_replanning_latency": latency_stats([r["replanning_ms"] for r in disruptions if r["status"] == "replanned"]),
        "per_disruption_latency": {name: latency_stats([r["replanning_ms"] for r in disruptions if r["scenario"] == name]) for name in DISRUPTIONS},
    }


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


async def run(trials, output):
    if trials < 1:
        raise ValueError("trials must be positive")
    initial, disruptions = [], []
    # Warm up both paths once; exclude those measurements.
    await evaluate_initial(SCENARIOS[0], 0)
    await evaluate_disruption(DISRUPTIONS[0], 0)
    for trial in range(1, trials + 1):
        for scenario in SCENARIOS:
            initial.append(await evaluate_initial(scenario, trial))
        for kind in DISRUPTIONS:
            disruptions.append(await evaluate_disruption(kind, trial))
    summary = summarize(initial, disruptions)
    summary.update({"trials_per_scenario": trials, "python": platform.python_version(),
                    "platform": platform.platform(), "scope": "mock agents, initial planning only",
                    "scenario_definitions": [asdict(s) for s in SCENARIOS]})
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "initial_trials.csv", initial)
    write_csv(output / "disruption_trials.csv", disruptions)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--output", type=Path, default=Path("evaluation/results"))
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    summary = asyncio.run(run(args.trials, args.output))
    print(json.dumps(summary, indent=2))
    print(f"Results saved to {args.output.resolve()}")


if __name__ == "__main__":
    main()
