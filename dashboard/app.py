"""Streamlit read-only dashboard for the Commander HTTP API.

Run with ``streamlit run dashboard/app.py`` after starting the API.
"""

import os

import httpx
import pandas as pd
import streamlit as st


st.set_page_config(page_title="Disaster Commander", page_icon="🚨", layout="wide")
st.title("🚨 Multi-Agent Disaster Commander")
st.caption("Academic simulation dashboard · Read-only operational view")

with st.sidebar:
    st.header("Connection")
    base_url = st.text_input(
        "Commander API URL",
        value=os.getenv("COMMANDER_API_URL", "http://127.0.0.1:8000"),
    ).strip().rstrip("/")
    if st.button("Refresh dashboard", type="primary"):
        st.rerun()
    st.caption("Start the API first. Data refreshes when this page is rerun.")


@st.cache_data(ttl=3, show_spinner=False)
def load_json(url: str, path: str):
    response = httpx.get(f"{url}{path}", timeout=5.0)
    response.raise_for_status()
    return response.json()


try:
    snapshot = load_json(base_url, "/snapshot")
    health = load_json(base_url, "/health")
except (httpx.HTTPError, ValueError) as exc:
    st.error(f"Could not reach Commander API at {base_url}: {exc}")
    st.info("Run `python -m uvicorn api.demo:create_demo_app --factory` from the repository root for a sample view.")
    st.stop()

agents = snapshot.get("agents", [])
incidents = snapshot.get("incidents", [])
plans = snapshot.get("plans", [])
commitments = snapshot.get("commitments", [])
events = snapshot.get("events", [])

metric_cols = st.columns(5)
metric_cols[0].metric("Commander", snapshot.get("commander", {}).get("agent_id", "—"))
metric_cols[1].metric("Connected agents", health.get("registered_agents", len(agents)))
metric_cols[2].metric("Incidents", len(incidents))
metric_cols[3].metric("Plans", len(plans))
metric_cols[4].metric("Trace events", snapshot.get("latest_sequence", len(events)))

tab_incidents, tab_agents, tab_plans, tab_rescue, tab_trace = st.tabs(
    ["Incidents & patients", "Agents", "Assignments & commitments",
     "Rescue progress", "Messages & task trace"]
)

with tab_incidents:
    if not incidents:
        st.info("No incidents have been registered.")
    for incident in incidents:
        with st.expander(f"{incident['case_id']} · {incident['description']}", expanded=True):
            st.write(f"**Location:** {incident['location']} · **Hazard:** {incident['hazard_status']}")
            st.write(f"**Cleared zones:** {', '.join(incident.get('safe_zones', [])) or 'None'}")
            patients = incident.get("patients", [])
            if patients:
                st.dataframe(pd.DataFrame(patients), use_container_width=True, hide_index=True)
            else:
                st.caption("No patients recorded.")

with tab_agents:
    if agents:
        st.dataframe(pd.DataFrame(agents), use_container_width=True, hide_index=True)
    else:
        st.info("No operational agents are registered. Inject agents when creating the Commander app.")

with tab_plans:
    if plans:
        plan_rows = [{
            "plan_id": p.get("plan_id"), "case_id": p.get("case_id"),
            "patient_id": p.get("patient_id"), "status": p.get("status"),
            "estimated_total_eta": p.get("estimated_total_eta"),
            "rescue": p.get("rescue", {}).get("agent_id"),
            "ambulance": p.get("vehicle", {}).get("agent_id"),
            "hospital": p.get("hospital", {}).get("agent_id"),
        } for p in plans]
        st.dataframe(pd.DataFrame(plan_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No response plans yet.")
    st.subheader("Commitments")
    if commitments:
        st.dataframe(pd.DataFrame(commitments), use_container_width=True, hide_index=True)
    else:
        st.caption("No commitments recorded.")

with tab_rescue:
    environment = snapshot.get("environment", {})
    progress = environment.get("rescue_progress", [])
    if progress:
        st.dataframe(pd.DataFrame(progress), use_container_width=True, hide_index=True)
    else:
        st.info("No rescue acceptance or extraction updates have been reported yet.")

with tab_trace:
    if events:
        view = st.selectbox("Trace view", ["All events", "Messages only", "Replanning only"])
        if view == "Messages only":
            event_rows = [event for event in events
                          if event.get("event_type") in {
                              "message_sent", "message_received", "message_rejected"}]
        elif view == "Replanning only":
            event_rows = [event for event in events
                          if str(event.get("event_type", "")).startswith("replanning_")
                          or event.get("event_type") == "plan_invalidated"]
        else:
            event_rows = events
        st.dataframe(pd.DataFrame(list(reversed(event_rows))),
                     use_container_width=True, hide_index=True)
    else:
        st.info("No communication or coordination events yet.")
