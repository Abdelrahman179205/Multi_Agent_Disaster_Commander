"""Turns a Commander snapshot into plain-language dashboard data (no Streamlit)."""

AGENT_NAMES = {
    "commander": "Commander", "incident_mitigation": "Hazard team", "rescue": "Rescue team",
    "emergency_vehicle": "Ambulance", "road_traffic": "Road traffic", "hospital": "Hospital",
}

PLAIN_REASONS = {
    "unsafe_patient_location": "the patient's area is not safe",
    "road_closed": "a road on the route closed",
    "hospital_reservation_invalidated": "the hospital withdrew its reserved bed",
    "agent_not_available": "an assigned agent became unavailable",
    "incomplete_commitment_bundle": "an agent no longer holds its commitment",
    "No ready rescue team": "no rescue team is ready",
    "Resource release incomplete": "the team inside could not be released yet",
    "Patient has progressed beyond initial planning":
        "the patient is already out, so a person must decide the next step",
}

STAGES = ["Scene safe", "Plan confirmed", "Patient extracted", "In transport", "At hospital"]


def pretty(value) -> str:
    return str(value or "").replace("_", " ").capitalize()


def plain_reason(text) -> str:
    """Translate Commander violation codes; unknown text is kept as written."""
    parts = []
    for part in str(text or "").split("; "):
        plain = next((v for k, v in PLAIN_REASONS.items() if part.startswith(k)), part)
        if plain not in parts:
            parts.append(plain)
    return "; ".join(parts)


def current_plan(snapshot, case_id, patient_id):
    """The plan in force (confirmed, or completed after handover), or None.

    The second value is the latest plan of any status.
    """
    plans = [p for p in snapshot.get("plans", [])
             if p["case_id"] == case_id and p["patient_id"] == patient_id]
    confirmed = next((p for p in reversed(plans)
                      if p["status"] in ("confirmed", "completed")), None)
    return confirmed, (plans[-1] if plans else None)


def rescue_progress(snapshot, case_id, patient_id) -> list[dict]:
    """Progress records carry a plan ID rather than a patient ID."""
    plan_ids = {p["plan_id"] for p in snapshot.get("plans", [])
                if p["case_id"] == case_id and p["patient_id"] == patient_id}
    return [r for r in snapshot.get("environment", {}).get("rescue_progress", [])
            if r["plan_id"] in plan_ids]


def stage_flags(incident, patient, snapshot, ambulances=()) -> list[bool]:
    confirmed, _ = current_plan(snapshot, incident["case_id"], patient["patient_id"])
    on_board = any((a.get("mission") or {}).get("patient_on_board")
                   and (a.get("mission") or {}).get("patient_id") == patient["patient_id"]
                   for a in ambulances)
    delivered = patient["delivered"]
    return [delivered or incident["hazard_status"] == "safe",
            delivered or patient["extracted"] or confirmed is not None,
            patient["extracted"], delivered or on_board, delivered]


def headline(incident, patient, snapshot) -> tuple[str, str]:
    """(level, sentence) describing the situation and what is needed next."""
    confirmed, latest = current_plan(snapshot, incident["case_id"], patient["patient_id"])
    who = patient["patient_id"]
    if patient["delivered"]:
        return "success", f"{who} has been handed over to hospital. Task complete."
    if patient["ready_for_transport"]:
        return "info", f"{who} is out of the building and waiting for transport to hospital."
    if incident["hazard_status"] != "safe":
        return "error", (f"The scene is {incident['hazard_status']}. "
                         "Rescue must not enter until it is cleared.")
    if confirmed:
        return "info", f"A response plan for {who} is confirmed. Rescue can proceed."
    if latest:
        return "warning", f"The last plan for {who} is no longer valid. A new plan is needed."
    return "warning", f"{who} is waiting for a response plan."


def replans(snapshot) -> list[dict]:
    """One row per replanning attempt, with what changed."""
    plans = {p["plan_id"]: p for p in snapshot.get("plans", [])}
    rows, started = [], {}
    for event in snapshot.get("events", []):
        kind, details = event["event_type"], event.get("details", {})
        key = (event.get("case_id"), event.get("patient_id"))
        if kind == "replanning_started":
            started[key] = event["description"]
        elif kind in ("replanning_completed", "replanning_failed"):
            old = plans.get(details.get("old_plan_id"))
            new = plans.get(details.get("new_plan_id"))
            rows.append({
                "success": kind == "replanning_completed",
                "patient_id": key[1],
                "cause": plain_reason(started.pop(key, "")),
                "outcome": "" if new else plain_reason(event["description"]),
                "old": old, "new": new,
                "milliseconds": details.get("elapsed_seconds", 0) * 1000,
            })
    return rows


def timeline(snapshot) -> list[dict]:
    """Newest-first activity feed. ``kind`` is used for filtering."""
    rows = []
    for event in snapshot.get("events", []):
        kind, details = event["event_type"], event.get("details", {})
        actor, text = event.get("agent_id"), event["description"]
        group, icon = "Key events", "•"
        if kind in ("message_sent", "message_received", "message_rejected"):
            message = details.get("message", {})
            group, icon = "Messages", "✉️"
            if kind == "message_rejected":
                group, icon = "Problems", "⛔"
                text = f"Update rejected: {details.get('reason', text)}"
            else:
                text = (f"{event.get('agent_id')} → {event.get('recipient_id')}: "
                        f"{pretty(message.get('message_type'))} "
                        f"({pretty(message.get('task')).lower()})")
        elif kind in ("agent_registered", "task_created", "task_status_changed",
                      "proposal_received", "commitment_updated"):
            group = "Details"
            text = f"{pretty(kind)}: {text}"
        elif kind == "incident_created":
            icon, text = "🚨", f"Incident reported: {text}"
        elif kind == "hazard_updated":
            icon, text = "☣️", f"Scene is now {details.get('hazard_status')}"
        elif kind == "plan_selected":
            icon = "📋"
            text = (f"Plan chosen: {details.get('vehicle_id')} to {details.get('hospital_id')}, "
                    f"about {details.get('estimated_total_eta', 0):.0f} min")
        elif kind == "plan_confirmed":
            icon, text = "✅", "Plan confirmed by all agents"
        elif kind == "plan_rejected":
            group, icon = "Problems", "⛔"
            reasons = "; ".join(details.get("violations", [])) or text
            text = f"Candidate plan rejected: {plain_reason(reasons)}"
        elif kind == "plan_invalidated":
            group, icon = "Replanning", "⚠️"
            text = f"Plan cancelled because {plain_reason(text)}"
        elif kind.startswith("replanning_"):
            group, icon = "Replanning", "🔁"
            label = {"replanning_started": "Replanning started",
                     "replanning_completed": "Replanning succeeded",
                     "replanning_failed": "Replanning could not finish"}[kind]
            text = label if kind == "replanning_completed" else f"{label}: {plain_reason(text)}"
        elif kind == "rescue_status_updated":
            icon = "⛑️"
            text = text.replace("in_progress", "in progress")
        elif kind == "failure":
            group, icon = "Problems", "❌"
            text = f"{text}: {details['reason']}" if details.get("reason") else text
        rows.append({"sequence": event["sequence"], "time": event["timestamp"][11:19],
                     "case_id": event.get("case_id") or "—",
                     "conversation_id": event.get("conversation_id") or "—",
                     "kind": group, "icon": icon, "who": actor or "Commander", "text": text})
    return list(reversed(rows))


def measures(snapshot) -> dict:
    """The evaluation measures listed in the project proposal."""
    events = snapshot.get("events", [])
    patients = [p for i in snapshot.get("incidents", []) for p in i["patients"]]
    times = [r["milliseconds"] for r in replans(snapshot) if r["success"]]
    created = {e.get("case_id"): e["timestamp"] for e in events
               if e["event_type"] == "incident_created" and e.get("case_id")}
    handovers = []
    from datetime import datetime
    for event in events:
        patient = event.get("details", {}).get("patient", {})
        case_id = event.get("case_id")
        if (event["event_type"] == "patient_updated" and patient.get("delivered")
                and case_id in created):
            try:
                start = datetime.fromisoformat(created[case_id].replace("Z", "+00:00"))
                end = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
                handovers.append(max(0, (end - start).total_seconds()))
            except (TypeError, ValueError):
                continue
    return {
        "delivered": sum(p["delivered"] for p in patients),
        "unresolved": sum(not p["delivered"] for p in patients),
        "rejected": sum(e["event_type"] == "plan_rejected" for e in events),
        "replans": len(times),
        "replan_ms": sum(times) / len(times) if times else None,
        "handover_seconds": sum(handovers) / len(handovers) if handovers else None,
    }


def plan_commitments(snapshot, plan) -> list[dict]:
    """Return the contract ledger for a plan, including its conversation ID."""
    return [{**c, "conversation_id": plan.get("conversation_id", "—")}
            for c in snapshot.get("commitments", []) if c.get("plan_id") == plan.get("plan_id")]
