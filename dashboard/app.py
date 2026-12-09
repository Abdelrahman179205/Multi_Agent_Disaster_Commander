"""Streamlit dashboard for the Commander HTTP API.

Run with ``streamlit run dashboard/app.py`` after starting the API. Against
``api.demo`` the sidebar drives the scenario; against any other Commander API
the dashboard is read-only.
"""

import html
import os
import sys
from pathlib import Path

import httpx
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard import view  # noqa: E402

st.set_page_config(page_title="Disaster Commander", page_icon="🚨", layout="wide")

# (action id, button label) in the order of the story
STEPS = [
    ("report_incident", "Report the incident"),
    ("request_plan", "Ask agents for a plan"),
    ("start_extraction", "Start extraction"),
    ("report_progress", "Report 50% progress"),
    ("complete_extraction", "Finish extraction"),
    ("transport", "Ambulance picks up patient"),
    ("hand_over", "Hand over at hospital"),
]
DISRUPTIONS = [
    ("hospital_full", "Hospital becomes full"),
    ("close_road", "Close a road on the route"),
    ("gas_leak", "Gas leak returns"),
    ("fail_extraction", "Rescue team fails or withdraws"),
]
RECOVERY = [
    ("make_safe", "Make the scene safe"),
    ("restore_team", "Return rescue team to service"),
    ("replan", "Request a new plan"),
]


def api(method: str, path: str):
    response = httpx.request(method, f"{base_url}{path}", timeout=15.0)
    response.raise_for_status()
    return response.json()


def act(path: str) -> None:
    """Button callback: run a demo action and remember the result to show it."""
    try:
        st.session_state.notice = ("success", api("POST", path)["message"])
    except httpx.HTTPStatusError as exc:
        st.session_state.notice = ("error", exc.response.json().get("detail", str(exc)))
    except httpx.HTTPError as exc:
        st.session_state.notice = ("error", str(exc))


def buttons(group, available, *, primary=False) -> None:
    for action, label in group:
        st.button(label, key=action, disabled=action not in available,
                  type="primary" if primary and action in available else "secondary",
                  width="stretch", on_click=act, args=(f"/demo/actions/{action}",))


# Sidebar: demo controls

with st.sidebar:
    st.title("🚨 Controls")
    with st.expander("Connection"):
        base_url = st.text_input(
            "Commander API URL",
            value=os.getenv("COMMANDER_API_URL", "http://127.0.0.1:8000"),
        ).strip().rstrip("/")

try:
    demo = api("GET", "/demo/state")
except httpx.HTTPStatusError:
    demo = None                        # a real Commander API: read-only
except httpx.HTTPError as exc:
    st.error(f"Cannot reach the Commander API at {base_url}.")
    st.markdown("Start it in another terminal, then press **Try again**:")
    st.code("python -m uvicorn api.demo:create_demo_app --factory")
    st.caption(str(exc))
    st.button("Try again", type="primary")
    st.stop()

with st.sidebar:
    if demo:
        available = demo["available_actions"]
        if demo.get("patient_ids"):
            selected_patient = st.selectbox(
                "Active patient", demo["patient_ids"],
                index=demo["patient_ids"].index(demo["patient_id"]),
                key="active_patient")
            if selected_patient != demo["patient_id"]:
                try:
                    api("POST", f"/demo/patients/{selected_patient}/select")
                    st.rerun()
                except httpx.HTTPError as exc:
                    st.error(f"Could not select patient: {exc}")
        st.subheader("1 · Run the scenario")
        st.caption("Press the highlighted button to move forward.")
        buttons(STEPS, available, primary=True)
        st.subheader("2 · Cause a problem")
        buttons(DISRUPTIONS, available)
        st.subheader("3 · Recover")
        buttons(RECOVERY, available, primary=True)
        st.divider()
        st.button("↺ Start over", width="stretch", on_click=act, args=("/demo/reset",))
    else:
        st.info("Read-only view: this API has no demo controls.")
        st.button("Refresh", type="primary", width="stretch")
        st.toggle("Refresh every 3 seconds", key="auto")

st.title("Multi-Agent Disaster Commander")
st.caption("Academic simulation · not a real emergency-dispatch or medical system")

if "notice" in st.session_state:
    level, text = st.session_state.pop("notice")
    getattr(st, level)(text, icon="✅" if level == "success" else "⚠️")


def overview(snapshot, extra) -> None:
    for incident in snapshot["incidents"]:
        st.subheader(f"{incident['description']}")
        hazard = {"safe": "🟢 Safe", "mitigating": "🟠 Being made safe",
                  "unsafe": "🔴 Unsafe"}[incident["hazard_status"]]
        st.markdown(f"**{incident['case_id']}** · {incident['location']} · Scene: **{hazard}**")
        for patient in incident["patients"]:
            patient_card(snapshot, extra, incident, patient)


def patient_card(snapshot, extra, incident, patient) -> None:
    with st.container(border=True):
        st.markdown(f"#### Patient {patient['patient_id']} · {view.pretty(patient['priority'])} priority")
        level, text = view.headline(incident, patient, snapshot)
        getattr(st, level)(text)

        flags = view.stage_flags(incident, patient, snapshot,
                                 (extra or {}).get("ambulances", []))
        for column, name, done in zip(st.columns(len(view.STAGES)), view.STAGES, flags):
            column.markdown(f"{'✅' if done else '⬜'} {name}")

        confirmed, latest = view.current_plan(snapshot, incident["case_id"], patient["patient_id"])
        plan = confirmed or latest
        if not plan:
            return
        if plan["status"] == "completed":
            st.caption("Response plan completed successfully.")
        elif not confirmed:
            st.caption("Showing the last plan, which is no longer valid.")
        columns = st.columns(4)
        columns[0].metric("Rescue team", plan["rescue"]["agent_id"])
        columns[1].metric("Ambulance", plan["vehicle"]["agent_id"])
        columns[2].metric("Hospital", plan["hospital"]["agent_id"])
        columns[3].metric("Estimated time", f"{plan['estimated_total_eta']:.0f} min")
        st.caption("Route: " + " → ".join(plan["route"]["pickup_route"])
                   + "  then  " + " → ".join(plan["route"]["transport_route"]))

        commitments = view.plan_commitments(snapshot, plan)
        if commitments:
            with st.expander(f"Assignments and commitments · {len(commitments)}"):
                st.caption(f"Conversation: {plan.get('conversation_id', '—')}")
                for commitment in commitments:
                    reservation = (f" · reservation {commitment['reservation_id']}"
                                   if commitment.get("reservation_id") else "")
                    st.markdown(
                        f"**{view.pretty(commitment['agent'])}** · {commitment['agent_id']} · "
                        f"{view.pretty(commitment['task'])} · **{view.pretty(commitment['status'])}**"
                        f"{reservation}")

        progress = view.rescue_progress(snapshot, incident["case_id"], patient["patient_id"])
        if progress:
            last = progress[-1]
            label = f"Extraction: {view.pretty(last['phase'])} · {last['progress']:.0f}%"
            if last.get("reason"):
                label += f" · {last['reason']}"
            st.progress(int(last["progress"]), text=label)


def replanning(snapshot) -> None:
    rows = view.replans(snapshot)
    if not rows:
        st.info("No replanning yet. Use **Cause a problem** to see the Commander react.")
    for number, row in reversed(list(enumerate(rows, 1))):
        with st.container(border=True):
            result = "✅ New plan confirmed" if row["success"] else "⚠️ No new plan yet"
            st.markdown(f"#### Replan {number} · {result}")
            st.markdown(f"**What happened:** {row['cause']}")
            if row["outcome"]:
                st.markdown(f"**Why it stopped:** {row['outcome']}")
            if row["old"] and row["new"]:
                table = "| | Before | After |\n|---|---|---|\n"
                for label, key in (("Ambulance", "vehicle"), ("Hospital", "hospital")):
                    before, after = row["old"][key]["agent_id"], row["new"][key]["agent_id"]
                    mark = " 🔁" if before != after else ""
                    table += f"| {label} | {before} | {after}{mark} |\n"
                table += (f"| Estimated time | {row['old']['estimated_total_eta']:.0f} min "
                          f"| {row['new']['estimated_total_eta']:.0f} min |\n")
                st.markdown(table)
            st.caption(f"Decided in {row['milliseconds']:.0f} ms")


def agents(snapshot, extra) -> None:
    extra = extra or {}
    details = {}
    for ambulance in extra.get("ambulances", []):
        details[ambulance["agent_id"]] = (f"{view.pretty(ambulance.get('phase'))} · "
                                          f"at {ambulance.get('location')}")
    for hospital in extra.get("hospitals", []):
        details[hospital["agent_id"]] = (f"{hospital['available_beds']} free of "
                                         f"{hospital['total_beds']} beds · "
                                         f"{hospital['held_beds']} reserved")
    if rescue := extra.get("rescue"):
        details[rescue["agent_id"]] = (f"Extraction takes about {rescue['extraction_eta']:.0f} min · "
                                       f"access: {', '.join(rescue['access_capabilities'])}")
    colours = {"available": "🟢", "busy": "🟠", "unavailable": "⚪", "failed": "🔴"}
    if not snapshot["agents"]:
        st.info("No agents are connected.")
        return
    columns = st.columns(3)
    for index, agent in enumerate(snapshot["agents"]):
        with columns[index % 3].container(border=True):
            st.markdown(f"**{view.AGENT_NAMES.get(agent['agent_type'], agent['agent_type'])}** "
                        f"· {agent['agent_id']}")
            st.markdown(f"{colours.get(agent['status'], '⚪')} {view.pretty(agent['status'])}")
            if agent["agent_id"] in details:
                st.caption(details[agent["agent_id"]])


def activity(snapshot) -> None:
    show = st.segmented_control(
        "Show", ["Key events", "Replanning", "Problems", "Messages", "Everything"],
        default="Key events", key="filter") or "Key events"
    rows = view.timeline(snapshot)
    if show == "Key events":
        rows = [r for r in rows if r["kind"] in ("Key events", "Replanning", "Problems")]
    elif show != "Everything":
        rows = [r for r in rows if r["kind"] == show]
    if not rows:
        st.info("Nothing to show here yet.")
        return
    body = "".join(
        f"<tr><td>{r['time']}</td><td>{html.escape(r['case_id'])}</td>"
        f"<td>{html.escape(r['conversation_id'])}</td><td>{r['icon']}</td>"
        f"<td>{html.escape(r['who'])}</td><td>{html.escape(r['text'])}</td></tr>" for r in rows[:150])
    st.html("<style>.feed{width:100%;border-collapse:collapse;font-size:.95rem}"
            ".feed td{padding:.35rem .6rem;border-bottom:1px solid #8884;vertical-align:top}"
            ".feed td:nth-child(-n+5){white-space:nowrap}</style>"
            f"<table class='feed'><thead><tr><th>Time</th><th>Case</th><th>Conversation</th>"
            f"<th></th><th>From</th><th>Activity</th></tr></thead>{body}</table>")
    st.caption(f"Newest first · showing {min(len(rows), 150)} of {len(rows)}")
    with st.expander("Raw trace (with conversation IDs)"):
        st.json(list(reversed(snapshot["events"])))


@st.fragment(run_every=3 if st.session_state.get("auto") else None)
def content() -> None:
    try:
        snapshot = api("GET", "/snapshot")
        extra = api("GET", "/demo/state") if demo else None
    except httpx.HTTPError as exc:
        st.error(f"Lost connection to the Commander API: {exc}")
        return

    totals = view.measures(snapshot)
    columns = st.columns(5)
    columns[0].metric("Patients delivered", totals["delivered"])
    columns[1].metric("Still in progress", totals["unresolved"])
    columns[2].metric("Plans rejected", totals["rejected"],
                      help="Candidates refused for safety, capacity or feasibility")
    columns[3].metric("Successful replans", totals["replans"],
                      help=None if totals["replan_ms"] is None
                      else f"Average {totals['replan_ms']:.0f} ms")
    columns[4].metric("Avg. incident → handover",
                      f"{totals['handover_seconds']:.2f} s"
                      if totals["handover_seconds"] is not None else "—",
                      help="Elapsed wall-clock time from incident creation to the confirmed hospital handover update.")

    if not snapshot["incidents"]:
        st.info("Nothing has happened yet. Press **Report the incident** in the sidebar to begin."
                if demo else "No incidents have been registered.")
    tabs = st.tabs(["Overview", f"Replanning ({len(view.replans(snapshot))})",
                    "Agents", "Activity log"])
    with tabs[0]:
        overview(snapshot, extra)
    with tabs[1]:
        replanning(snapshot)
    with tabs[2]:
        agents(snapshot, extra)
    with tabs[3]:
        activity(snapshot)


content()
