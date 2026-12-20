"use strict";
(() => {
  const modal = el("evidence"), report = el("report");
  let resume = false, manual = false;
  modal.onclose = () => {
    playing = resume;
    motion.manual = manual;
    controls();
    schedule();
  };
  function details(title, lines) {
    const box = element("details");
    box.append(element("summary", "", title));
    for (const line of lines) box.append(element("p", "", line));
    report.append(box);
  }
  function draw(data, patient) {
    const select = element("select");
    select.setAttribute("aria-label","Patient");
    data.calls[0].priorities.forEach((priority,i) => {
      const id = "PAT-" + String(i+1).padStart(3,"0");
      select.add(new Option(id + " · " + priority,id));
    });
    select.value = patient;
    select.onchange = () => draw(data,select.value);
    const save = element("button","","Export JSON");
    save.onclick = () => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
      const link = element("a");
      link.href = url;
      link.download = "case-" + data.seed + ".json";
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),2000);
    };
    report.replaceChildren(select,save);
    const call = data.calls[0];
    const plans = data.plans.filter(p=>p.patient===patient);
    const bids = data.bids.filter(b=>b.patient===patient);
    const changes = data.changes.filter(c=>c.patient===patient);
    const plan = plans.at(-1);
    const status = data.admissions[patient] != null ? "Handover confirmed at " + data.admissions[patient] + " min"
      : data.halted || (plan?.status==="confirmed" ? "Response underway" : "Waiting for a confirmed plan");
    report.append(element("p","",call.id+" · "+types[call.kind][0]+" · "+zone(call.zone)+" · "+call.stage),
      element("h3","",status),element("p","","Latest server step · "+data.minutes+" simulated min · Seed "+data.seed+" · "+data.model));
    for (const p of plans) {
      report.append(element("p","assignment",readable([p.status.toUpperCase(),p.rescue,p.ambulance,p.route,p.hospital].join(" · "),current())));
    }
    for (const c of changes) {
      report.append(element("h3","",c.kind+" · "+c.seconds.toFixed(3)+" s"),
        element("p","",c.retained.length+" retained · "+c.released.length+" released · "+c.offers+" new bids"));
      details("Before and after",["Before · "+c.old.join(" → "),"After · "+c.new.join(" → "),
        ...c.retained.map(v=>"Kept "+v),...c.released.map(v=>"Released "+v)]);
    }
    details("Bed history",data.reservations.filter(r=>r.patient_id===patient)
      .map(r=>[r.hospital,r.state,r.reservation_id,r.revoked_reason].filter(Boolean).join(" · ")));
    for (const b of bids) {
      details("Step "+b.step+" · "+b.ranked+" feasible plans · "+b.conversation,[
        b.blocked || "Eligibility checked before ranking. A zero-bed offer cannot win.",
        ...b.errors,...Object.entries(b.rejected).map(([v,n])=>n+" × "+v),
        ...b.beds.map(([h,n,ok])=>h+" · "+n+" free · "+(ok?"suitable":"unsuitable")),
        ...b.rescue.map(([r,ok,m])=>r+" · "+(ok?"ready":"unavailable")+" · "+m+" min"),
        ...b.vehicles.map(([v,ok,n])=>v+" · "+(ok?"available":"busy")+" · "+n),
        ...b.roads.map(([r,v,h,a,t,ok])=>r+" · "+v+" → "+h+" · "+(ok?a+" + "+t+" min":"blocked"))]);
    }
    const ids = new Set(bids.map(b=>b.conversation));
    const events = data.events.filter(e=>e.patient===patient || ids.has(e.conversation) ||
      e.agent==="MIT-01" || ["hazard_updated","incident_created"].includes(e.kind));
    details("Agent messages and scene updates · "+events.length,events.map(e=>
      e.minute+" min · "+(e.agent||"Commander")+" · "+e.text+" · "+(e.conversation||call.id)));
    details("Actions and decisions",data.actions.filter(a=>a.text.includes(patient)||["clear","mitigate","closure","report"].includes(a.kind))
      .map(a=>[a.minute??0,"min ·",a.actor,a.text,a.reason].filter(x=>x!=null).join(" ")));
  }
  el("audit").onclick = async () => {
    resume=playing; manual=motion.manual; playing=false; motion.manual=false; schedule(); controls();
    report.textContent="Reading the latest committed step…";
    modal.showModal();
    try {
      const r=await fetch("/dispatch/runs/"+current().seed+"/review",{cache:"no-store"});
      if(!r.ok) throw Error("Scenario changed. Reload to view the active case.");
      draw(await r.json(),"PAT-001");
    } catch(error) { report.textContent=error.message; }
  };
})();
