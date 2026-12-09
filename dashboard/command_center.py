"""Streamlit command-center dashboard. All facts and actions come from the API."""
import os
import sys
import time
from pathlib import Path
import httpx
import streamlit as st
import streamlit.components.v1 as components
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard.command_center_view import map_svg, esc
from dashboard import view

BASE = os.getenv("COMMAND_CENTER_API_URL", "http://127.0.0.1:8000").rstrip("/")
LABELS = {"report_incident":"Report & mitigate incident", "coordinate":"Negotiate response plan",
          "start_extraction":"Start rescue extraction", "rescue_progress":"Report 50% extraction",
          "complete_extraction":"Complete extraction", "depart":"Dispatch ambulance",
          "arrive_at_pickup":"Arrive at pickup", "load_patient":"Load patient",
          "arrive_at_hospital":"Arrive at hospital", "handover":"Complete handover",
          "hospital_full":"Hospital capacity loss", "close_road":"Close next route segment",
          "gas_leak":"Secondary gas leak", "fail_extraction":"Rescue withdrawal",
          "ambulance_failure":"Ambulance breakdown", "make_safe":"Clear hazards",
          "restore_team":"Restore rescue team", "restore_ambulance":"Repair ambulance",
          "reopen_roads":"Reopen closed roads", "retry":"Retry coordination",
          "cleanup":"Retry commitment cleanup"}

def request(method, path, **kwargs):
    response = httpx.request(method, BASE+path, timeout=20, **kwargs)
    response.raise_for_status()
    return response.json()

st.set_page_config(page_title="Disaster Commander | Command Center", page_icon="🚨", layout="wide")
st.markdown('''<style>
.stApp {background:radial-gradient(ellipse at 65% -25%,#203b53 0%,#081321 50%,#07101d 100%);color:#e7effb}
[data-testid="stSidebar"] {background:#0c1a2b;border-right:1px solid #24384f}
.block-container {padding-top:1.6rem;max-width:1500px}
[data-testid="stMetric"] {background:#112235;border:1px solid #27415a;border-radius:12px;padding:14px 16px}
[data-testid="stMetricValue"] {font-weight:750;color:#e6f6ff}
.stButton button {border-radius:9px;font-weight:600}
[data-testid="stHeader"] {background:#08132188}
</style>''', unsafe_allow_html=True)
for key,value in {"running":False,"last_tick":0.,"previous":None,"notice":"Ready. Press Start simulation or Step once."}.items():
    if key not in st.session_state: st.session_state[key]=value

st.markdown("<div style='color:#38bdf8;letter-spacing:.2em;font-size:12px;font-weight:700'>EMERGENCY RESPONSE / OPERATIONS</div>", unsafe_allow_html=True)
st.title("Disaster Command Center")
st.caption("Intelligent multi-agent coordination · Academic simulation · Schematic map, not GPS")

@st.fragment(run_every=1.0)
def console():
    try:
        snap=request("GET","/command-center/snapshot")
    except httpx.HTTPError as exc:
        st.session_state.running=False
        st.error(f"Cannot reach the command-center backend. Start_Project.bat launches both services. ({exc})")
        return
    with st.container(border=True):
        st.markdown("### Mission control")
        config1,config2=st.columns(2)
        n=config1.selectbox("Patients in next scenario",[1,2,3],index=1,key="patient_count",disabled=bool(snap["incidents"]))
        speed=config2.select_slider("Playback speed",options=["Slow","Normal","Fast"],value="Normal",key="speed")
        delay={"Slow":5,"Normal":3,"Fast":1.5}[speed]
        c1,c2,c3,c4=st.columns(4)
        start=c1.button("▶ Start",type="primary",disabled=st.session_state.running,use_container_width=True)
        pause=c2.button("Ⅱ Pause",disabled=not st.session_state.running,use_container_width=True)
        step=c3.button("Step once",disabled=st.session_state.running or not snap["next_action"],use_container_width=True)
        reset=c4.button("Reset scenario",use_container_width=True)
        st.caption("Automatic mode schedules validated actions. Pause to inspect or inject a disruption.")
        st.divider()
        st.markdown("#### Disrupt / recover")
        chosen=None
        actions=snap["disruptions"]
        action_cols=st.columns(max(1,min(4,len(actions))))
        for index,action in enumerate(actions):
            if action_cols[index%len(action_cols)].button(LABELS.get(action,action),key="action_"+action,use_container_width=True): chosen=action
        if not snap["disruptions"]: st.caption("Disruptions become available as the scenario progresses.")
    if start:
        st.session_state.running=True
        st.session_state.last_tick=0.
    if pause or chosen or reset:
        st.session_state.running=False
    previous=st.session_state.previous
    try:
        if reset:
            snap=request("POST","/command-center/reset")
            previous=None
            st.session_state.notice="Scenario reset."
        elif chosen or step or (st.session_state.running and time.monotonic()-st.session_state.last_tick>=delay):
            action=chosen or snap["next_action"]
            if action:
                previous=snap
                snap=request("POST","/command-center/action",json={"action":action,"patients":n})
                st.session_state.last_tick=time.monotonic()
                st.session_state.notice=snap["last_message"]
            else:
                st.session_state.running=False
        if st.session_state.running and not snap["next_action"]:
            st.session_state.running=False
    except httpx.HTTPError as exc:
        st.session_state.running=False
        detail=str(exc)
        if isinstance(exc,httpx.HTTPStatusError):
            try: detail=exc.response.json().get("detail",detail)
            except ValueError: pass
        st.session_state.notice=f"Action stopped: {detail}"
        st.warning(st.session_state.notice)
        try: snap=request("GET","/command-center/snapshot")
        except httpx.HTTPError: return
    patients=[p for i in snap["incidents"] for p in i["patients"]]
    delivered=sum(p["delivered"] for p in patients)
    measures=view.measures(snap)
    mode="RUNNING" if st.session_state.running else "COMPLETE" if patients and delivered==len(patients) and not snap["cleanup_required"] else "PAUSED" if snap["incidents"] else "STANDBY"
    cols=st.columns(5)
    cols[0].metric("Registered agents",len(snap["agents"]))
    cols[1].metric("Patients delivered",f"{delivered}/{len(patients)}")
    cols[2].metric("Successful replans",measures["replans"])
    cols[3].metric("Simulation steps",snap["step_count"])
    cols[4].metric("Playback",mode)
    st.info(st.session_state.notice)
    if snap["next_action"]:
        st.caption("Next validated action: "+LABELS.get(snap["next_action"],snap["next_action"]))
    elif snap["cleanup_required"]:
        st.warning("Patient delivered, but resource cleanup needs a retry.")
    elif patients and delivered<len(patients):
        st.warning("Progress paused by the current operational state. Review recovery controls and plan health; custody is not released automatically.")
    main, side=st.columns([2.4,1])
    with main:
        st.markdown("### Operational road network")
        svg=map_svg(snap,previous)
        components.html('<html><body style="margin:0;background:#0b1525;font-family:Arial">'+svg+'</body></html>',height=520,scrolling=False)
        st.caption("Blue: pickup route · Green: transport route · Red: closed/unavailable directed edge. Hover roads for details. Movement is a brief animation of confirmed location transitions, not continuous GPS.")
    with side:
        st.markdown("### Resource status")
        for a in snap["ambulances"]:
            st.markdown(f"**{a['agent_id']}** · {view.pretty(a['phase'])}")
            st.caption(a["location"] + (" · Patient on board" if (a.get("mission") or {}).get("patient_on_board") else ""))
        for h in snap["hospitals"]:
            st.markdown(f"**{h['agent_id']}** · {h['available_beds']} free")
            st.progress(min(1.,(h["occupied_beds"]+h["held_beds"])/max(1,h["total_beds"])))
            st.caption(f"{h['occupied_beds']} occupied · {h['held_beds']} reserved · capacity {h['total_beds']}")
        st.markdown("**RES-01 · Rescue**")
        st.caption(view.pretty(snap["rescue"]["status"]))
        progress=list(snap["rescue"]["progress"].values())
        if progress: st.progress(float(progress[-1]["progress"])/100,text=view.pretty(progress[-1]["phase"]))
    tabs=st.tabs(["Mission overview","Replanning","Agent communications","Diagnostics"])
    with tabs[0]:
        if not patients: st.info("Start a scenario to display patient missions.")
        for i in snap["incidents"]:
            st.markdown(f"**{i['description']}** · {view.pretty(i['hazard_status'])}")
            for p in i["patients"]:
                confirmed,latest=view.current_plan(snap,i["case_id"],p["patient_id"])
                plan=confirmed or latest
                with st.container(border=True):
                    st.markdown(f"**{p['patient_id']}** · {view.pretty(p['priority'])} priority")
                    flags=view.stage_flags(i,p,snap,snap["ambulances"])
                    st.progress(sum(flags)/len(flags),text=" · ".join(f"{'✓' if flag else '○'} {label}" for flag,label in zip(flags,view.STAGES)))
                    if plan:
                        st.caption(f"{view.pretty(plan['status'])} | {plan['rescue']['agent_id']} → {plan['vehicle']['agent_id']} → {plan['hospital']['agent_id']} | planned ETA {plan['estimated_total_eta']:.0f} min")
                        route=next((r for r in snap["environment"].get("transport_routes",[]) if r["plan_id"]==plan["plan_id"]),None)
                        if route: st.caption(f"Route revision {route['revision']} · Remaining {route['remaining_eta']:.0f} simulated min")
    with tabs[1]:
        rows=view.replans(snap)
        if not rows: st.info("No replanning attempts recorded yet.")
        for row in reversed(rows):
            with st.container(border=True):
                st.markdown(f"**{'Replacement confirmed' if row['success'] else 'Recovery required'}** · {row['patient_id']}")
                st.write(row["cause"] or row["outcome"])
                for label,plan in [("Before",row["old"]),("After",row["new"])]:
                    if plan: st.caption(f"{label}: {plan['vehicle']['agent_id']} → {plan['hospital']['agent_id']} · {plan['estimated_total_eta']:.0f} min")
                st.caption(f"Real decision latency: {row['milliseconds']:.2f} ms")
    with tabs[2]:
        events=view.timeline(snap)
        st.dataframe([{"Time":r["time"],"Agent":r["who"],"Event":r["text"],"Category":r["kind"]} for r in events[:100]],use_container_width=True,hide_index=True)
    with tabs[3]:
        st.json({"plan_health":snap["health"],"consistency_problems":snap["consistency_problems"],"rescue_rejected_updates":snap["rescue"]["rejected_updates"],"commitments":snap["commitments"]})
    st.session_state.previous=snap

console()
