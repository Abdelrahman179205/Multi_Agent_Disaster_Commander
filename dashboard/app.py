"""Guided Streamlit interface for the local Commander API demonstration."""

import os

import httpx
import streamlit as st


st.set_page_config(page_title="Disaster Commander", page_icon="🚨", layout="wide")
st.markdown("""
<style>
.block-container {max-width: 1180px; padding-top: 2rem; padding-bottom: 4rem;}
[data-testid="stMetric"] {background: #f5f8fc; border: 1px solid #e2e8f0;
  padding: 1rem 1.2rem; border-radius: 14px;}
[data-testid="stMetricLabel"] {color: #516174;}
div[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 14px;}
</style>
""", unsafe_allow_html=True)


@st.cache_data(ttl=3, show_spinner=False)
def get_json(url: str, path: str) -> dict:
    response = httpx.get(f"{url}{path}", timeout=5.0)
    response.raise_for_status()
    return response.json()


def run_patient_action(base_url: str, case_id: str, patient_id: str, action: str) -> None:
    path = f"/incidents/{case_id}/patients/{patient_id}/{action}"
    try:
        response = httpx.post(f"{base_url}{path}", timeout=60.0)
        response.raise_for_status()
        result = response.json()
        if result.get("confirmed") or result.get("status") == "confirmed":
            st.session_state["dashboard_notice"] = ("success", "Response plan confirmed.")
        else:
            detail = result.get("reason") or result.get("status") or "No feasible plan was confirmed."
            st.session_state["dashboard_notice"] = ("warning", f"Coordination result: {detail}")
        get_json.clear()
        st.rerun()
    except httpx.HTTPError as exc:
        st.error(f"The Commander could not complete that request: {exc}")


with st.sidebar:
    st.markdown("## 🚨 Commander")
    base_url = st.text_input(
        "Commander API",
        value=os.getenv("COMMANDER_API_URL", "http://127.0.0.1:8000"),
        label_visibility="collapsed",
    ).strip().rstrip("/")
    if st.button("Refresh overview", use_container_width=True):
        get_json.clear()
        st.rerun()
    st.caption("Local academic simulation")

try:
    snapshot = get_json(base_url, "/snapshot")
    health = get_json(base_url, "/health")
except (httpx.HTTPError, ValueError) as exc:
    st.title("🚨 Disaster response overview")
    st.error(f"Can’t connect to the Commander at {base_url}.")
    st.info("Start the API in another terminal, then select **Refresh overview**.")
    st.caption(str(exc))
    st.stop()

if "dashboard_notice" in st.session_state:
    kind, notice = st.session_state.pop("dashboard_notice")
    getattr(st, kind)(notice)

agents = snapshot.get("agents", [])
incidents = snapshot.get("incidents", [])
plans = snapshot.get("plans", [])
commitments = snapshot.get("commitments", [])
events = snapshot.get("events", [])
environment = snapshot.get("environment", {})
rescue_updates = environment.get("rescue_progress", [])
active_plans = {(p["case_id"], p["patient_id"]): p for p in plans if p.get("status") == "confirmed"}
available_agents = sum(1 for agent in agents if agent.get("status") == "available")
patients = [patient for incident in incidents for patient in incident.get("patients", [])]

st.title("Disaster response overview")
st.caption("Follow each incident from scene safety through rescue and hospital assignment.")

metric_cols = st.columns(4)
metric_cols[0].metric("Incidents", len(incidents))
metric_cols[1].metric("Patients", len(patients))
metric_cols[2].metric("Confirmed plans", len(active_plans))
metric_cols[3].metric("Available agents", f"{available_agents} / {health.get('registered_agents', len(agents))}")

st.divider()
st.header("Incidents and patients")
if not incidents:
    st.info("No incidents have been added yet.")

for incident in incidents:
    case_id = incident.get("case_id", "")
    hazard = incident.get("hazard_status", "unknown")
    hazard_label = hazard.replace("_", " ").title()
    with st.container(border=True):
        case_cols = st.columns([3, 1, 2])
        case_cols[0].subheader(incident.get("description", case_id))
        case_cols[1].metric("Scene safety", hazard_label)
        case_cols[2].write(f"**Case:** {case_id}  \n**Location:** {incident.get('location', '—')}")
        safe_zones = incident.get("safe_zones", [])
        st.caption("Safe access: " + (", ".join(safe_zones) if safe_zones else "No zones cleared"))

        case_patients = incident.get("patients", [])
        if not case_patients:
            st.info("This incident has no patients recorded.")
        for patient in case_patients:
            patient_id = patient.get("patient_id", "")
            plan = active_plans.get((case_id, patient_id))
            st.markdown(f"### Patient {patient_id} · {patient.get('priority', 'unknown').title()} priority")
            state_cols = st.columns(3)
            state_cols[0].metric("Extracted", "Yes" if patient.get("extracted") else "Not yet")
            state_cols[1].metric("Ready for transport", "Yes" if patient.get("ready_for_transport") else "Not yet")
            state_cols[2].metric("Hospital handover", "Complete" if patient.get("delivered") else "Pending")

            if plan:
                st.success(f"Plan confirmed · estimated response time {plan.get('estimated_total_eta', '—')} minutes")
                assignment_cols = st.columns(4)
                assignment_cols[0].markdown(f"**Rescue team**  \n{plan.get('rescue', {}).get('agent_id', '—')}")
                assignment_cols[1].markdown(f"**Ambulance**  \n{plan.get('vehicle', {}).get('agent_id', '—')}")
                assignment_cols[2].markdown(f"**Hospital**  \n{plan.get('hospital', {}).get('agent_id', '—')}")
                assignment_cols[3].markdown(f"**Route**  \n{plan.get('route', {}).get('pickup_route', ['—'])[-1]} → {plan.get('hospital', {}).get('location', '—')}")
                plan_commitments = [c for c in commitments if c.get("plan_id") == plan.get("plan_id")]
                with st.expander("Resource confirmations"):
                    if plan_commitments:
                        for commitment in plan_commitments:
                            st.write(f"{commitment.get('agent', 'agent').replace('_', ' ').title()} · "
                                     f"{commitment.get('agent_id', '—')} · {commitment.get('status', 'unknown')}")
                    else:
                        st.caption("No resource confirmations are recorded.")
                if not patient.get("extracted"):
                    if st.button("Reassess and replan", key=f"replan-{case_id}-{patient_id}"):
                        run_patient_action(base_url, case_id, patient_id, "replan")
            elif not patient.get("delivered"):
                st.info("No response plan yet. Coordinate this patient to request offers from the agents.")
                if st.button("Coordinate patient", type="primary", key=f"coordinate-{case_id}-{patient_id}"):
                    run_patient_action(base_url, case_id, patient_id, "coordinate")

st.divider()
lower_left, lower_right = st.columns([1, 1])
with lower_left:
    st.header("Rescue progress")
    if rescue_updates:
        for update in reversed(rescue_updates):
            with st.container(border=True):
                st.markdown(f"**{update.get('patient_id', 'Patient')} · "
                            f"{update.get('phase', 'update').replace('_', ' ').title()}**")
                st.progress(min(100, int(update.get("progress", 0))))
                st.caption("Scene safe" if update.get("scene_is_safe") else "Scene safety not reported")
                st.caption("Patient ready for transport" if update.get("patient_ready_for_transport")
                           else "Patient not yet marked ready for transport")
                if update.get("reason"):
                    st.warning(update["reason"])
    else:
        st.info("Rescue updates will appear here after the rescue team reports acceptance or progress.")

with lower_right:
    st.header("Agent roster")
    if agents:
        for agent in agents:
            status = agent.get("status", "unknown").replace("_", " ").title()
            st.write(f"**{agent.get('agent_id', '—')}** · "
                     f"{agent.get('agent_type', 'agent').replace('_', ' ').title()} · {status}")
    else:
        st.info("No operational agents are registered.")

st.divider()
st.header("Recent activity")
if events:
    filter_choice = st.selectbox("Show", ["Everything", "Messages", "Replanning"])
    if filter_choice == "Messages":
        visible_events = [e for e in events if e.get("event_type") in {
            "message_sent", "message_received", "message_rejected"}]
    elif filter_choice == "Replanning":
        visible_events = [e for e in events if str(e.get("event_type", "")).startswith("replanning_")
                          or e.get("event_type") == "plan_invalidated"]
    else:
        visible_events = events
    for event in reversed(visible_events[-12:]):
        with st.container(border=True):
            st.markdown(f"**{event.get('description', 'Activity')}**")
            st.caption(f"{event.get('event_type', 'event').replace('_', ' ').title()} · "
                       f"{event.get('timestamp', '')} · "
                       f"{event.get('case_id') or 'No case'}")
            details = event.get("details", {})
            if details:
                with st.expander("View details"):
                    st.json(details)
else:
    st.info("No coordination activity has been recorded yet.")

st.caption(f"Commander {snapshot.get('commander', {}).get('agent_id', '—')} · "
           f"{snapshot.get('latest_sequence', len(events))} trace events · Academic simulation only")
