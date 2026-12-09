'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const pretty = s => String(s || '').replaceAll('_',' ');
const problemLabels = {hospital_full:'🏥  Close selected hospital to new admissions',close_road:'🚧  Block the next road',ambulance_failure:'🚑  Break down the ambulance',gas_leak:'⚠  Bring back the gas leak',fail_extraction:'⛑  Rescue team withdraws'};
const recoveryLabels = {make_safe:'Make the scene safe again',restore_team:'Return rescue team to service',restore_ambulance:'Repair the ambulance',reopen_roads:'Reopen blocked roads',retry:'Ask for a new response plan',cleanup:'Retry resource cleanup'};
const stages = ['Scene safe','Response plan selected','Patient rescued','Patient in ambulance','Patient delivered'];
const place=n=>String(n||'').replace('LOCATION-','').replace('STATION-','Station ').replace('ZONE-A','Zone A (disaster site)').replace('ZONE-B','Zone B').replace('ZONE-C','Zone C').replace(/ZONE-([D-H])/g,'Zone $1');
let snap=null, running=false, busy=false, animating=false, lastAction='', connected=false, errorText='';
let clock=null, frame=null, motionEntries=[];
const recordedHistory = new SimulationHistory(200);
const reviewing = () => recordedHistory.reviewing;
const patients = s => (s?.incidents || []).flatMap(i => i.patients.map(p=>({...p,case_id:i.case_id,hazard:i.hazard_status})));
const activePlan = (s,p) => (s?.plans || []).find(x => x.patient_id===p && x.status==='confirmed');
const activeAmb = (s,p) => (s?.ambulances || []).find(a=>a.mission?.patient_id===p);
const successfulReplans = s => (s?.events || []).filter(e=>e.event_type==='replanning_completed').length;
function setConnection(ok, text) { connected=ok; $('connection').className='connection '+(ok?'online':'error'); $('connection').innerHTML=`<i></i>${esc(text)}`; }
async function request(path, body, post=false) {
  const ctl = new AbortController(); const timeout=setTimeout(()=>ctl.abort(),30000);
  try {
    const res=await fetch(path,{method:post?'POST':'GET',cache:'no-store',signal:ctl.signal,...(body===undefined?{}:{headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
    if(!res.ok){let info;try{info=await res.json();}catch{}throw Error(typeof info?.detail==='string'?info.detail:`Server returned ${res.status}`);}
    return await res.json();
  } finally {clearTimeout(timeout);}
}
function cancelClock(){if(frame!==null)cancelAnimationFrame(frame);frame=null;clock=null;}
function stop(){running=false;if(clock?.kind==='wait')cancelClock();}
function duration(kind){return Math.max(120,Number($('speed').value)*(kind==='motion'?.72:1));}
function beginClock(kind,update,done){
  cancelClock();const phase=new LivePhase(performance.now(),duration(kind));
  clock={kind,phase};const owned=clock;
  const tick=now=>{if(clock!==owned)return;const progress=phase.progress(now);update(progress);if(progress>=1){clock=null;frame=null;done();}else frame=requestAnimationFrame(tick);};
  frame=requestAnimationFrame(tick);
}
function applySpeed(){if(clock)clock.phase.changeDuration(performance.now(),duration(clock.kind));}
function actionsForTarget(){return [...new Set([...(snap?.target_actions?.[selectedPatient()]||[]),...(snap?.global_actions||[])])];}
function selectedPatient(){const ids=patients(snap).filter(p=>!p.delivered).map(p=>p.patient_id);return ids.includes($('target').value)?$('target').value:ids.includes(snap?.active_patient)?snap.active_patient:ids[0];}
function syncTarget(){const target=$('target'),old=target.value;const ids=patients(snap).filter(p=>!p.delivered).map(p=>p.patient_id);const options=ids.map(id=>`<option value="${esc(id)}">${esc(id)}${activeAmb(snap,id)?' · '+esc(activeAmb(snap,id).agent_id):' · waiting'}</option>`).join('');target.innerHTML=options||'<option value="">No active patients</option>';target.value=ids.includes(old)?old:ids.includes(snap?.active_patient)?snap.active_patient:ids[0]||'';target.disabled=!ids.length;}

function canStep(){return !reviewing() && connected && !!snap?.next_action && !busy && !animating;}
function rememberState(action, reset=false){
  if(reset) recordedHistory.clear();
  recordedHistory.record(snap, action, errorText, $('count').value);
}
function reviewAt(index){
  if(busy || !recordedHistory.at(index))return;
  // Cancel only browser playback. The last server action already completed.
  stop();cancelClock();animating=false;
  const entry=recordedHistory.select(index);
  snap=entry.snapshot;lastAction=entry.action;errorText=entry.error;
  if(!patients(snap).length) $('count').value=entry.count;
  map(snap,null);renderInfo();
}
function renderHistoryControls(){
  const past=reviewing(), entry=recordedHistory.current;
  $('back').disabled=busy||!recordedHistory.canBack;
  $('live').disabled=busy||!past;
  $('step').textContent=past?'Step forward →':'Step once →';
  $('replayBar').classList.toggle('reviewing',past);
  $('replayStatus').textContent=entry?`${past?'HISTORY · Read only':'LIVE STATE'} · Step ${entry.number} of ${recordedHistory.latest.number}`:'Live state · No recorded steps';
  $('replayHint').textContent=past?`After ${pretty(entry.action)||'initial connection'}. ${recordedHistory.latest.number-entry.number} step(s) behind live. Return to live to resume or introduce disruptions.`:'Step back reviews recorded actions (one round may contain several ambulance movements).';
  $('mapMode').textContent=past?'RECORDED ENVIRONMENT':'LIVE ENVIRONMENT';
  $('activityTitle').textContent=past?'Recorded activity':'Live activity';
  $('capacityMode').textContent=past?'Recorded capacity':'Live capacity · v3';
  if(past){$('start').disabled=true;$('pause').disabled=true;$('reset').disabled=true;$('count').disabled=true;$('step').disabled=busy||!recordedHistory.canForward;$('sceneStatus').textContent='History review';$('sceneStatus').className='pill replay-pill';}
}
function controls(){
  $('start').disabled=!canStep()||running; $('start').textContent=snap?.incidents?.length?'▶ Resume simulation':'▶ Start disaster';
  $('pause').disabled=!running; $('reset').disabled=!connected||busy; $('step').disabled=!canStep()||running;
  $('count').disabled=busy||animating||running||!!snap?.incidents?.length; $('reset').disabled=!connected||busy||animating; $('sceneStatus').textContent=!connected?'Disconnected':busy?'Processing…':animating?'Fleet travelling':snap?.cleanup_required?'Cleanup required':snap?.incidents?.length?(patients(snap).every(p=>p.delivered)?'Mission complete':!snap.next_action?'Waiting for feasible response':running?'Playing':'Paused'):'Awaiting start';
  $('sceneStatus').className='pill '+(!snap?.next_action&&patients(snap).some(p=>!p.delivered)?'danger':'');
  document.querySelectorAll('[data-action]').forEach(b=>b.disabled=reviewing()||busy||animating||!connected||!actionsForTarget().includes(b.dataset.action));
  renderHistoryControls();
}
function ticket(s,pid){return s?.dispatch_authorizations?.[pid];}
function destinationText(s,pid){const t=ticket(s,pid);return t?.authorized?`${t.hospital_id} · Reserved bed`:t?`Reassigning · ${t.hospital_id} unavailable`:'Awaiting assignment';}
function planLabel(p){return p?`${p.vehicle.agent_id} · ${destinationText(snap,p.patient_id)}`:'';}
function hospitalMapStatus(h){return h.capacity_tone==='reserved'?`${h.held_beds} reserved · 0 free`:h.capacity_tone==='unavailable'?'CLOSED TO ADMISSION':h.capacity_tone==='full'?'FULL · 0 free':`${h.available_beds} free · ${h.held_beds} reserved`;}

function narrative(s){
  const ps=patients(s), pid=selectedPatient(), p=ps.find(x=>x.patient_id===pid), plan=activePlan(s,pid), a=activeAmb(s,pid), r=s.rescue;
  if(errorText) return ['Action stopped',errorText+' The simulator will not advance until you choose what to do.'];
  if(s.cleanup_required)return ['Patient delivered; cleanup needed','The patient is in hospital, but some resource commitments still need to be released. Use Retry resource cleanup.'];
  if(!ps.length)return ['Ready for a mission','A building collapse will be reported. Start the simulation and watch the teams respond.'];
  if(s.audit_errors?.length)return ['Consistency error — execution stopped',s.audit_errors.join('; ')];
  if(ps.every(x=>x.delivered))return ['Mission accomplished',`All ${ps.length} patients have been delivered to hospital. The Commander has finished their response plans.`];
  if(s.blocked_reason)return ['No safe alternative available',s.blocked_reason];
  const t=ticket(s,pid);
  if(t&&!t.authorized&&!t.admitted)return ['Destination suspended',`${t.hospital_id}: ${t.reason}. The Commander is arranging replacement resources. No ambulance travel is authorized under the old reservation.`];
  if(lastAction==='advance_round' && s.round_actions?.length){const rows=s.round_actions.filter(x=>x.patient_id===pid);return [s.round_movements?.length>1?'Coordinated fleet movement':s.round_movements?.length?'Verified movement':'Coordinated response', (rows.length?rows:s.round_actions.slice(0,3)).map(x=>x.message).join(' · ')];}

  if(s.last_movement && ['drive_pickup','drive_transport','deploy_rescue','recover_transport'].includes(lastAction)){const m=s.last_movement;return [m.leg==='transport'?'Patient en route':m.leg==='pickup'?'Ambulance en route':m.leg==='support'?'Support team en route':'Rescue team en route',`${m.actor_id} is travelling ${place(m.origin)} → ${place(m.destination)} (${m.minutes} simulated min). ${s.next_action?'The next step follows the verified route.':''}`];}
  if(s.next_action==='recover_transport')return ['Arranging emergency transfer','The Commander is searching for reachable support, replacement transport and hospital capacity. The patient stays in the ambulance until support custody is confirmed.'];
  if(s.next_action==='recover_plan')return ['Finding an alternative','The Commander is negotiating a replacement response while the original failure remains active.'];
  if(['withdraw_for_safety','mitigate_hazards','finish_mitigation','clear_scene'].includes(s.next_action))return ['Automatic hazard recovery',s.last_message+' The mitigation team will clear the scene before rescue resumes.'];
  if(problemLabels[lastAction]||recoveryLabels[lastAction]){
    const last=(s.events||[]).filter(e=>e.event_type==='replanning_completed').at(-1);
    const newPlan=last&&s.plans.find(x=>x.plan_id===last.details?.new_plan_id);
    const oldPlan=last&&s.plans.find(x=>x.plan_id===last.details?.old_plan_id);
    if(lastAction==='hospital_full'&&newPlan&&oldPlan&&newPlan.patient_id===p?.patient_id&&plan?.plan_id===newPlan.plan_id&&oldPlan.hospital.agent_id!==newPlan.hospital.agent_id)return ['Hospital changed',`${oldPlan.hospital.agent_id} has lost its reserved capacity. The Commander selected ${newPlan.hospital.agent_id} instead. ${running&&s.next_action?"Continuing automatically.":s.next_action?"Press Resume to continue.":"Review recovery options before continuing."}`];
    if(lastAction==='close_road'&&a?.mission?.route_revision>0&&!a.mission.route_blocked&&s.next_action)return ['Alternative route found',`${s.last_message} ${running?'Continuing automatically.':'Resume simulation to continue.'} The blocked road stays closed.`];
    if(lastAction==='close_road'&&s.next_action)return ['Road blocked','The Commander and road agent checked the closure. The highlighted route shows the currently assigned path.'];
    if(lastAction==='ambulance_failure'&&a?.mission?.patient_on_board)return ['Ambulance stopped','The patient remains on board. The Commander is evaluating replacement transport; custody is preserved until a safe transfer is confirmed.'];
    if(lastAction==='gas_leak')return ['Danger returns','The scene is unsafe again. The rescue team must not continue extraction until the area is safe.'];
    return [s.next_action?'Scenario updated':'Recovery needed',s.last_message||'Review the recovery buttons before continuing.'];
  }
  if(!s.next_action){const reasons=(s.health||[]).flatMap(h=>h.reasons||[]);return ['Response paused for safety',reasons.length?'The Commander reports: '+reasons.map(pretty).join('; ')+'. Review available recovery actions.':'No validated next action is available. Review recovery actions and the technical decision log.'];}
  if(p?.hazard!=='safe'&&!p?.extracted)return ['Waiting for a safe scene','The rescue team must wait until the hazards are cleared.'];
  switch(s.next_action){
    case 'coordinate':return ['Finding the best response',`The scene is safe. The Commander will request offers from the rescue team, ambulances, hospitals and road agent for ${p?.patient_id}.`];
    case 'start_extraction':return ['Response plan confirmed',`${plan?.vehicle.agent_id} will collect the patient and take them to ${plan?.hospital.agent_id}. The rescue team is preparing to enter. This is a good moment to introduce a disruption.`];
    case 'rescue_progress':return ['Rescue in progress','The rescue team has entered the building and is extracting the patient.'];
    case 'complete_extraction':return ['Halfway through extraction','The rescue team has reported 50% progress. It will finish extraction before the ambulance can load the patient.'];
    case 'depart':return ['Patient rescued',`${p?.patient_id} is out of the building and ready for pickup. ${plan?.vehicle.agent_id} will leave for the scene.`];
    case 'deploy_rescue':return ['Rescue team travelling',`${plan?.rescue.agent_id} is travelling to the patient before starting extraction.`];
    case 'drive_pickup':return ['Ambulance dispatched',`${a?.agent_id} will travel the next blue road toward the patient.`];
    case 'arrive_at_pickup':return ['Pickup reached',`${a?.agent_id} reached the patient location and will confirm arrival.`];
    case 'load_patient':return ['Ambulance at the scene',`${a?.agent_id} has reached the patient. The team will load them for transport.`];
    case 'drive_transport':return ['On the way to hospital',`${a?.agent_id} has the patient on board and will follow the next green road toward ${plan?.hospital.agent_id}.`];
    case 'arrive_at_hospital':return ['Hospital reached',`${a?.agent_id} is at ${plan?.hospital.agent_id} and will confirm arrival.`];
    case 'handover':return ['Arrived at hospital',`The ambulance has reached ${plan?.hospital.agent_id}. The hospital will verify admission and the Commander will close the plan.`];
    default:return ['Coordinating response',s.last_message];
  }
}
function flags(s,p){const plan=activePlan(s,p.patient_id);const a=activeAmb(s,p.patient_id);return [p.delivered||p.hazard==='safe',p.delivered||p.extracted||!!plan,p.extracted,p.delivered||!!a?.mission?.patient_on_board,p.delivered];}
/* Read-only explanation of the actual directed network; never changes a plan. */
function routeExplanation(roads, selected) {
  if (!Array.isArray(selected) || selected.length < 2) return null;
  const key = (a,b) => JSON.stringify([a,b]);
  const open = new Map(roads.filter(r => !r.closed && r.available !== false &&
    typeof r.travel_time === 'number' && Number.isFinite(r.travel_time) && r.travel_time > 0)
    .map(r => [key(r.origin,r.destination),r]));
  const cost = nodes => {
    let minutes=0;
    for(let i=1;i<nodes.length;i++) {const r=open.get(key(nodes[i-1],nodes[i]));if(!r)return null;minutes+=r.travel_time;}
    return minutes;
  };
  const origin=selected[0], destination=selected.at(-1);
  // Dijkstra on the current directed graph; optional excluded edge finds a distinct alternative.
  function shortest(excluded) {
    const dist=new Map([[origin,0]]), paths=new Map([[origin,[origin]]]), settled=new Set();
    while(true) {
      const next=[...dist].filter(([n])=>!settled.has(n)).sort((a,b)=>a[1]-b[1]||a[0].localeCompare(b[0]))[0];
      if(!next)return null;
      const [n,t]=next;if(n===destination)return {nodes:paths.get(n),minutes:t};settled.add(n);
      for(const [k,r] of open){if(k===excluded||r.origin!==n||settled.has(r.destination))continue;const eta=t+r.travel_time;if(eta<(dist.get(r.destination)??Infinity)){dist.set(r.destination,eta);paths.set(r.destination,[...paths.get(n),r.destination]);}}
    }
  }
  const selectedMinutes=cost(selected), shortestOpen=shortest();
  let alternate=null;
  for(let i=1;i<selected.length;i++){const candidate=shortest(key(selected[i-1],selected[i]));if(candidate&&(!alternate||candidate.minutes<alternate.minutes))alternate=candidate;}
  const directRoad=roads.find(r=>r.origin===origin&&r.destination===destination);
  const direct=directRoad?{minutes:cost([origin,destination]),nodes:[origin,destination]}:null;
  return {selected:{nodes:selected,minutes:selectedMinutes},alternate,direct,shortestOpen};
}
function renderRouteExplanation(nav,s) {
  const root=$('routeExplanation');
  if(!nav){root.innerHTML='<p>When the Commander confirms a response, this panel will compare its assigned route with other open routes to the same destination.</p>';return;}
  function explainLeg(leg,nodes){
  const data=routeExplanation(s.network.roads,nodes);
  if(!data)return ''; 
  const fmt=t=>t===null?'Not drivable':`${Number(t.toFixed(2))} min`;
  const routeText=n=>n.map(place).join(' → ');
  const {selected,alternate,direct,shortestOpen}=data;
  const rows=[{label:'Assigned '+leg.toLowerCase()+' route',...selected,chosen:true}];
  if(direct&&selected.nodes.length>2)rows.push({label:'Direct road',...direct});
  if(alternate&&(!direct||JSON.stringify(alternate.nodes)!==JSON.stringify(direct.nodes)||selected.nodes.length===2))rows.push({label:'Best distinct open alternative',...alternate});
  let reason;
  if(selected.minutes===null)reason=shortestOpen?'The assigned route is blocked. An open path exists; the road agent must reconcile a revised route before travel.':'No open path to this destination exists. Recovery or another destination is required.';
  else if(!shortestOpen)reason='No verified open path is currently available.';
  else if(selected.minutes>shortestOpen.minutes+1e-8)reason=`A faster open path exists (${fmt(shortestOpen.minutes)}). The current assignment is not the shortest under these conditions.`;
  else if(alternate){const saved=alternate.minutes-selected.minutes;reason=saved>1e-8?`The assigned route saves ${fmt(saved).replace(' min','')} simulated minute${Math.abs(saved-1)<1e-8?'':'s'} versus the best distinct open alternative.`:'The assigned route is tied for the fastest open route.';}
  else reason='This is the only open path to the assigned destination.';
  const max=Math.max(1,...rows.map(r=>r.minutes??0));
  return `<div class="explain-leg"><div class="explain-meta">${esc(leg)} leg · ${esc(nav.agent_id)} · Revision ${esc(nav.revision)}</div>${rows.map(r=>`<div class="explain-row"><div class="explain-title"><b>${esc(r.label)}</b><strong>${esc(fmt(r.minutes))}</strong></div><div class="explain-path">${esc(routeText(r.nodes))}</div><div class="explain-bar"><i class="${r.chosen?'assigned':''}" style="width:${r.minutes===null?0:Math.max(0,r.minutes/max*100)}%"></i></div></div>`).join('')}<p class="explain-reason">${esc(reason)}</p></div>`;
  }
  if(nav.destination_authorized===false){root.innerHTML=`<p class="dispatch-warning">No authorized destination. ${esc(nav.destination_reason)}. Waiting for a new bed reservation.</p>`;return;}
  const legs=explainLeg("Pickup",nav.pickup_remaining)+explainLeg("Transport",nav.transport_remaining);
  root.innerHTML=(legs||"<p>The current road legs are complete.</p>")+`<p class="explain-note">Travel-time comparison from the live road network, not a new agent decision. The Commander ranks feasible hospitals by patient-to-hospital travel time, then total response ETA. Reserved and occupied beds are unavailable to other patients; triage and safe access still apply. Map distance is illustrative.</p>`;
}

function renderInfo(){
  if(!snap)return;
  syncTarget();const ps=patients(snap), p=ps.find(p=>p.patient_id===selectedPatient())||ps.at(-1), done=ps.filter(p=>p.delivered).length;
  const availableBeds=snap.hospitals.reduce((n,h)=>n+Number(h.available_beds),0);
  $('metroStats').innerHTML=[['Hospitals',snap.hospitals.length],['Free beds',availableBeds],['Ambulances assigned',`${snap.ambulances.filter(a=>a.mission).length}/${snap.ambulances.length}`],['Roads',snap.city_layout.road_count],['Zones',snap.city_layout.zone_count]].map(([label,n])=>`<span><b>${esc(n)}</b> ${esc(label)}</span>`).join('');
  if(ps.length) $('count').value=String(ps.length);
  $('delivered').textContent=`${done} / ${ps.length||$('count').value}`;
  const [title,detail]=narrative(snap);$('storyTitle').textContent=title;$('storyText').textContent=detail;
  $('currentPatient').textContent=p?`${p.patient_id} · ${pretty(p.priority)} priority`:'No active patient';
  const f=p?flags(snap,p):stages.map(()=>false);const idx=f.indexOf(false);
  $('stages').innerHTML=stages.map((s,i)=>`<li class="${f[i]?'done':idx===i&&ps.length?'active':''}"><i>${f[i]?'✓':i+1}</i>${s}</li>`).join('');
  $('disruptions').innerHTML=Object.entries(problemLabels).map(([a,label])=>`<button class="problem" data-action="${a}">${esc(label)}</button>`).join('');
  $('recoveries').innerHTML=actionsForTarget().filter(a=>recoveryLabels[a]).map(a=>`<button class="recovery" data-action="${a}">${esc(recoveryLabels[a])}</button>`).join('');
  $('hospitals').innerHTML=snap.hospitals.map(h=>{
    const beds=h.bed_states||[], ids=(h.admitted||[]).map(a=>a.patient_id), holds=(h.reservations||[]).filter(r=>r.state==='held').map(r=>r.patient_id);
    return `<div class="hospital capacity-${esc(h.capacity_tone)}"><div class="hospital-heading"><strong>${esc(h.agent_id)}</strong><span class="capacity-tag ${esc(h.capacity_tone)}">${esc(hospitalMapStatus(h))}</span></div><p>${esc(h.name||'Hospital')}</p><div class="bed-count">${esc(h.available_beds)} <small>free / ${esc(h.physical_beds)} physical beds</small></div><div class="beds">${beds.map((state,i)=>`<i class="${esc(state)}" title="Bed ${i+1}: ${esc(state==='held'?'reserved':state==='closed'?'unavailable':state)}"></i>`).join('')}</div><div class="capacity-details"><span>${esc(h.occupied_beds)} admitted</span><span>${esc(h.held_beds)} reserved</span><span>${esc(h.unavailable_beds)} unavailable</span></div><span class="muted">${esc(h.staffed_beds)} staffed beds</span><div class="hospital-patient-list"><b>Admitted:</b> ${ids.length?ids.map(esc).join(', '):'None'}<br><b>Reserved:</b> ${holds.length?holds.map(esc).join(', '):'None'}</div></div>`;
  }).join('');
  $('patients').innerHTML=ps.length?ps.map(p=>{const a=activeAmb(snap,p.patient_id), plan=activePlan(snap,p.patient_id), admission=(snap.admissions||[]).find(x=>x.patient_id===p.patient_id&&x.case_id===p.case_id);let status=p.delivered?'Delivered ✓':ticket(snap,p.patient_id)&&!ticket(snap,p.patient_id).authorized?'Reassigning destination':a?.mission?.patient_on_board?'In ambulance':(snap.recovery_custody||[]).some(c=>c.patient_id===p.patient_id)?'With support team':p.extracted?'Ready for pickup':plan?'Response assigned':'Waiting for plan';const destination=admission?`Admitted to ${admission.hospital_id}`:planLabel(plan);return `<div class="patient-row"><div><strong>${esc(p.patient_id)}</strong> <small>${esc(p.priority)}</small><br><small>${esc(destination)}</small></div><strong>${esc(status)}</strong></div>`;}).join(''):'<p class="muted">Patients appear after the incident is reported.</p>';
  const revisions=new Set((snap.events||[]).filter(e=>e.event_type==='route_reconciled'&&e.details?.revision>0).map(e=>`${e.details.plan_id}:${e.details.revision}`));
  $('replans').textContent=`${successfulReplans(snap)} replacement plans · ${revisions.size} detours`;
  const nav=(snap.navigation||[]).find(n=>n.patient_id===selectedPatient());const m=(snap.round_movements||[]).find(m=>m.patient_id===selectedPatient())||snap.last_movement;
  const path=nodes=>nodes.length?nodes.map(n=>`<span class="route-node">${esc(place(n))}</span>`).join('<span aria-hidden="true"> → </span>'):'<span class="muted">None</span>';
  $('routeDetails').innerHTML=`<div class="route-heading"><strong>${nav?esc(nav.agent_id)+' · verified route':'No active ambulance route'}</strong><span>${Number(snap.travel_minutes||0).toFixed(1)} total simulated travel min</span></div>${nav&&nav.destination_authorized===false?`<p class="dispatch-warning">${esc(nav.destination_reason)}. Route suspended until reassignment.</p>`:nav?`<p><b>Current:</b> ${esc(place(nav.location))} ${nav.next_node?' · <b>Next:</b> '+esc(place(nav.next_node)):''} · Revision ${nav.revision}${nav.blocked?' · BLOCKED':''}</p><div class="route-line pickup"><b>Pickup</b> ${path(nav.pickup_remaining)}</div><div class="route-line transport"><b>Hospital</b> ${path(nav.transport_remaining)}</div>`:''}${snap.support_navigation?`<div class="route-line support"><b>${esc(snap.support_navigation.agent_id)} (${esc(snap.support_navigation.kind)})</b> ${path(snap.support_navigation.remaining)}</div>`:''}${m?`<p class="last-edge"><b>Last verified movement:</b> ${esc(m.actor_id)} · ${esc(place(m.origin))} → ${esc(place(m.destination))} · ${m.minutes} min</p>`:''}`;
  const all=snap.navigation||[];
  $('fleetRoutes').innerHTML=all.length?all.map(n=>{const a=activeAmb(snap,n.patient_id),p=activePlan(snap,n.patient_id);return `<button class="fleet-card ${n.patient_id===selectedPatient()?'chosen':''}" data-focus="${esc(n.patient_id)}"><b>${esc(n.agent_id)}</b><span>${esc(n.patient_id)} · ${esc(pretty(a?.phase))}</span><span>${esc(place(n.location))}${n.next_node?' → '+esc(place(n.next_node)):''}</span><span class="${n.destination_authorized?'':'dispatch-warning'}">${esc(destinationText(snap,n.patient_id))}</span></button>`;}).join(''):'<p class="muted">No active vehicle assignments.</p>';
  $('roundInfo').textContent=`Round ${snap.round_count||0} · ${(snap.round_movements||[]).length} verified movements`;
  renderRouteExplanation(nav,snap);
  const choices=snap.hospital_options?.[selectedPatient()]||[];
  $('hospitalChoices').innerHTML=choices.length?`<h3>Hospital alternatives</h3><p class="muted">From ${esc(place(choices[0].origin))}; fastest feasible travel first. Existing reservations are protected.</p>${choices.map((h,i)=>`<div class="hospital-choice ${h.selected?'chosen':h.previous_destination?'revoked':''}"><b>${esc(h.hospital_id)} · ${esc(h.name)}</b><span>${h.travel_eta===null?'No route':esc(h.travel_eta)+' min'} · ${esc(h.free_beds)} free${h.own_reserved?' + own reserved bed':''}</span><small>${h.previous_destination?'Previous destination suspended · '+esc(h.destination_reason):h.selected?'Assigned · '+esc(h.reason):esc(h.reason)}</small></div>`).join('')}`:'';


  $('waiting').innerHTML=(snap.waiting_patients||[]).map(w=>`<p>${esc(w.patient_id)} waiting: ${esc(w.reason)}</p>`).join('');
  $('events').innerHTML=(snap.events||[]).slice(-70).reverse().map(e=>`<div class="event"><small>${esc(e.timestamp?.slice(11,19))} · ${esc(e.agent_id||'Commander')}</small><br>${esc(e.description||pretty(e.event_type))}</div>`).join('')||'<p>No events yet.</p>';
  $('agents').innerHTML=(snap.agents||[]).map(a=>`<div class="event"><strong>${esc(a.agent_id)}</strong> · ${esc(pretty(a.agent_type))}<br><small>${esc(a.status)}</small></div>`).join('');
  $('health').textContent=JSON.stringify({round_actions:snap.round_actions,round_movements:snap.round_movements,hospital_policy:snap.hospital_policy,dispatch_version:snap.dispatch_version,dispatch_authorizations:snap.dispatch_authorizations,health:snap.health,consistency_problems:snap.consistency_problems,rescue_rejected_updates:snap.rescue?.rejected_updates,cleanup_required:snap.cleanup_required,blocked_reason:snap.blocked_reason,recovery_custody:snap.recovery_custody,rescue_teams:snap.rescue_teams,audit_errors:snap.audit_errors,movement_history:snap.movement_history,waiting_patients:snap.waiting_patients},null,2);
  controls();
}
// The geometry is a deliberately illustrative city layout. Only real network edges are roads.
function map(s,previous){
  const {positions:pos,width,height}=s.city_layout;
  if(s.network.locations.some(n=>!pos[n]))throw Error('City layout is missing a real road-network node');
  const roads=s.network.roads, roadKey=(a,b)=>[a,b].sort().join('|');
  const unique=new Map();roads.forEach(r=>{if(pos[r.origin]&&pos[r.destination])unique.set(roadKey(r.origin,r.destination),r);});
  const line=(a,b)=>`M${pos[a][0]} ${pos[a][1]} L${pos[b][0]} ${pos[b][1]}`;
  const poly=nodes=>nodes?.length&&nodes.every(n=>pos[n])?'M'+nodes.map(n=>pos[n].join(' ')).join(' L'):'';
  const building=(x,y,w,h,color='#d6cec1',roof='#e8ded0')=>`<g><rect x="${x+5}" y="${y+7}" width="${w}" height="${h}" rx="4" fill="#6b837c" opacity=".22"/><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="${color}" stroke="#a3b2a7"/><rect x="${x+3}" y="${y+3}" width="${w-6}" height="${h-11}" rx="3" fill="${roof}"/><path d="M${x+8} ${y+h-8} H${x+w-8}" stroke="#a8b8ae" stroke-width="2" stroke-dasharray="5 5"/></g>`;
  const tree=(x,y)=>`<circle cx="${x+2}" cy="${y+3}" r="8" fill="#608e75" opacity=".3"/><circle cx="${x}" cy="${y}" r="7" fill="#74a587"/><circle cx="${x-2}" cy="${y-2}" r="4" fill="#a3c2a0"/>`;
  const safeText=(x,y,t,sz=12,fill='#28424b',weight=600)=>`<text x="${x}" y="${y}" text-anchor="middle" font-size="${sz}" fill="${fill}" font-weight="${weight}">${esc(t)}</text>`;
  const label=(x,y,t,fill='#29454d')=>`<rect x="${x-69}" y="${y-14}" width="138" height="21" rx="5" fill="#fff" opacity=".94"/>${safeText(x,y,t,12,fill,750)}`;
  let out=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="City map with real road connections and current ambulance locations" font-family="Segoe UI, sans-serif"><defs><pattern id="grass" width="18" height="18" patternUnits="userSpaceOnUse"><path d="M18 0H0V18" fill="none" stroke="#bdd3bc" opacity=".38" stroke-width=".6"/></pattern><filter id="shadow" x="-50%" y="-50%" width="200%" height="200%"><feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="#273a36" flood-opacity=".25"/></filter><marker id="blocked-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#d6513f"/></marker></defs><rect width="${width}" height="${height}" fill="#dbe8d5"/><rect width="${width}" height="${height}" fill="url(#grass)"/>`;
  // Decorative city blocks sit behind the actual roads; they do not add graph edges.
  for(const [x,y,w,h] of [[190,28,142,52],[487,24,176,52],[708,30,112,48],[22,245,105,112],[165,230,83,65],[430,355,102,57],[735,330,72,72],[200,725,130,48],[520,725,130,48],[860,725,130,48],[990,28,115,52],[1200,28,130,52],[1400,28,105,52],[1110,250,88,53],[1330,225,88,53],[1110,475,88,54],[1350,490,83,52],[1180,725,130,48],[1420,725,90,48]]){
    out+=`<rect x="${x-7}" y="${y-7}" width="${w+14}" height="${h+14}" rx="10" fill="#c4d7bb"/>`;
    out+=building(x,y,w*.46,h,'#d3c7b1','#ede2cf')+building(x+w*.55,y,w*.45,h,'#aebfc0','#d5e0da');
  }
  for(const [x,y] of [[35,45],[52,45],[35,64],[54,65],[150,52],[350,37],[372,39],[692,48],[700,68],[1010,40],[1009,60],[61,362],[80,362],[173,385],[201,371],[394,282],[410,283],[552,337],[570,337],[766,352],[784,352],[1008,339],[1008,358],[24,518],[42,518],[367,510],[390,510],[704,522],[724,522]])out+=tree(x,y);
  out+='<g fill="none" stroke-linecap="round" stroke-linejoin="round">';for(const r of unique.values())out+=`<path d="${line(r.origin,r.destination)}" stroke="#b2b8af" stroke-width="30"/>`;
  for(const r of unique.values())out+=`<path d="${line(r.origin,r.destination)}" stroke="#697c80" stroke-width="22"/><path d="${line(r.origin,r.destination)}" stroke="#d3d9d6" stroke-width="1.4" stroke-dasharray="9 8"><title>${esc(r.origin)} ↔ ${esc(r.destination)}; directed status shown separately</title></path>`;
  out+='</g>';
  const edgeKey=(a,b)=>`${a}|${b}`;
  const openEdges=new Set(roads.filter(r=>!r.closed&&r.available!==false).map(r=>edgeKey(r.origin,r.destination)));
  function paintEdge(a,b,color,kind){if(!pos[a]||!pos[b]||!openEdges.has(edgeKey(a,b)))return;out+=`<path data-route="${kind}" data-origin="${esc(a)}" data-destination="${esc(b)}" d="${line(a,b)}" stroke="#fff" stroke-width="12" opacity=".9" fill="none" stroke-linecap="round"/><path d="${line(a,b)}" stroke="${color}" stroke-width="8" fill="none" stroke-linecap="round"/>`;const [x,y]=pos[a],[X,Y]=pos[b],l=Math.hypot(X-x,Y-y)||1,ux=(X-x)/l,uy=(Y-y)/l,mx=(x+X)/2,my=(y+Y)/2;out+=`<path d="M${mx+ux*8} ${my+uy*8} L${mx-ux*7-uy*6} ${my-uy*7+ux*6} L${mx-ux*7+uy*6} ${my-uy*7-ux*6}Z" fill="#fff"/>`;}
  function paintLeg(nodes,color,kind){for(let i=1;i<(nodes||[]).length;i++)paintEdge(nodes[i-1],nodes[i],color,kind);}
  for(const n of s.navigation||[]){if(!n.blocked){paintLeg(n.pickup_remaining,'#1479c9','pickup');paintLeg(n.transport_remaining,'#008c68','transport');}}
  // Rescue/support navigation remains in diagnostics and the route text, not on the map.
  const moves=s.round_movements||[];
  for(const move of moves)if(move.actor_kind==='ambulance')paintEdge(move.origin,move.destination,move.leg==='transport'?'#008c68':'#1479c9','last-travelled');
  // Mark a blocked directed lane, never imply the opposite lane is also closed.
  for(const r of roads){if(!pos[r.origin]||!pos[r.destination]||(!r.closed&&r.available!==false))continue;const [x,y]=pos[r.origin],[X,Y]=pos[r.destination],d=Math.hypot(X-x,Y-y)||1,ux=(X-x)/d,uy=(Y-y)/d,ox=-uy*6,oy=ux*6;const x1=x+ux*40+ox,y1=y+uy*40+oy,x2=X-ux*40+ox,y2=Y-uy*40+oy,mx=(x1+x2)/2,my=(y1+y2)/2;out+=`<g><path d="M${x1} ${y1}L${x2} ${y2}" stroke="#d6513f" stroke-width="5" stroke-dasharray="5 5" marker-end="url(#blocked-arrow)"/><circle cx="${mx}" cy="${my}" r="11" fill="#d6513f" stroke="white" stroke-width="2"/><path d="M${mx-5} ${my}h10" stroke="white" stroke-width="3"/><title>${esc(r.origin)} → ${esc(r.destination)} blocked</title></g>`;}
  // Travel-time labels are sourced from both directed edges; never assume symmetry.
  const occupiedLabels=[];
  for(const r of unique.values()){
    const a=r.origin,b=r.destination, forward=roads.find(e=>e.origin===a&&e.destination===b),reverse=roads.find(e=>e.origin===b&&e.destination===a);
    const f=forward?.travel_time, rev=reverse?.travel_time;
    if(!Number.isFinite(f))continue;
    const symmetric=Number.isFinite(rev)&&f===rev;
    const t=symmetric?`${f}m`:Number.isFinite(rev)?`${f} / ${rev}m`:`${f}m →`;
    const [x,y]=pos[a],[X,Y]=pos[b],d=Math.hypot(X-x,Y-y)||1,ux=(X-x)/d,uy=(Y-y)/d;
    const w=Math.max(35,t.length*8+10);let loc;
    for(const frac of [.5,.35,.65,.25,.75]){for(const off of [19,-19,34,-34]){const cx=x+(X-x)*frac-uy*off,cy=y+(Y-y)*frac+ux*off;if(cx<w/2||cx>width-w/2||cy<12||cy>height-12||Object.values(pos).some(([px,py])=>Math.hypot(cx-px,cy-py)<55)||occupiedLabels.some(l=>Math.abs(cx-l.x)<(w+l.w)/2+5&&Math.abs(cy-l.y)<24))continue;loc={x:cx,y:cy,w};break;}if(loc)break;}
    if(!loc)continue;occupiedLabels.push(loc);
    out+=`<g data-road-time="${esc(a)}|${esc(b)}" pointer-events="none"><rect x="${loc.x-w/2}" y="${loc.y-10}" width="${w}" height="20" rx="5" fill="#fff" stroke="#a3b4ae"/>${safeText(loc.x,loc.y+4,t,13,'#30484a',750)}<title>${esc(place(a))} → ${esc(place(b))}: ${f} min${Number.isFinite(rev)?'; reverse: '+rev+' min':''}</title></g>`;
  }
  const incidents=Object.fromEntries(s.incidents.map(i=>[i.location,i])), hospitals=Object.fromEntries(s.hospitals.map(h=>[h.location,h]));
  for(const [name,[x,y]] of Object.entries(pos)){
    const h=hospitals[name], incident=incidents[name];
    if(h){const c=h.capacity_tone==='reserved'?'#a87425':['full','unavailable'].includes(h.capacity_tone)?'#c25646':'#267b70';out+=`<g filter="url(#shadow)"><rect x="${x-45}" y="${y-36}" width="90" height="63" rx="7" fill="#eaf4ee" stroke="${c}" stroke-width="2"/><rect x="${x-38}" y="${y-29}" width="76" height="14" rx="3" fill="${c}"/><path d="M${x} ${y-9}v24m-12 -12h24" stroke="${c}" stroke-width="6"/><rect x="${x-31}" y="${y+13}" width="15" height="9" fill="#a6c5c3"/><rect x="${x+16}" y="${y+13}" width="15" height="9" fill="#a6c5c3"/></g>${label(x,y+43,h.agent_id,c)}${safeText(x,y+64,hospitalMapStatus(h),11,c)}`;}
    else if(name.startsWith('STATION-')){out+=`<g filter="url(#shadow)"><rect x="${x-38}" y="${y-30}" width="76" height="55" rx="6" fill="#edf4f2" stroke="#5785a2" stroke-width="2"/><rect x="${x-31}" y="${y-23}" width="62" height="13" rx="2" fill="#5785a2"/><rect x="${x-25}" y="${y-5}" width="50" height="25" rx="2" fill="#b8cacc"/><path d="M${x-22} ${y+2}h44m-44 7h44m-44 7h44" stroke="#819da1" stroke-width="2"/></g>${label(x,y+42,name.replace('STATION-','')+' station')}`;}
    else if(incident){const safe=incident.hazard_status==='safe',c=safe?'#257e60':'#cf523e',remaining=incident.patients.filter(p=>!p.delivered&&!p.extracted&&p.location===name).length, extracted=incident.patients.filter(p=>p.extracted&&!p.delivered&&p.location===name&&!(s.ambulances||[]).some(a=>a.mission?.patient_id===p.patient_id&&a.mission?.patient_on_board)&&!(s.recovery_custody||[]).some(c=>c.patient_id===p.patient_id)).length;out+=`<circle cx="${x}" cy="${y}" r="68" fill="${c}" opacity=".12"/><circle cx="${x}" cy="${y}" r="57" fill="none" stroke="${c}" stroke-width="2" stroke-dasharray="6 5"/><g filter="url(#shadow)"><path d="M${x-35} ${y+24}v-46l19 -16 16 20 16 -14 21 19v37z" fill="#d4b29a" stroke="#826c5e" stroke-width="2"/><path d="M${x-15} ${y-30}l11 15 -9 9 14 10 -5 20" stroke="#806454" stroke-width="3" fill="none"/><path d="M${x-28} ${y-8}h10v12h-10zm44 -2h11v12h-11z" fill="#7e9794"/><rect x="${x+4}" y="${y+10}" width="13" height="14" fill="#896e5d"/></g>`;for(const [dx,dy] of [[-38,26],[-25,32],[32,28],[42,20]])out+=`<rect x="${x+dx}" y="${y+dy}" width="10" height="7" transform="rotate(20 ${x+dx} ${y+dy})" fill="#b0957e"/>`;if(!safe)out+=`<g fill="#858c82" opacity=".6"><circle cx="${x-8}" cy="${y-42}" r="14"/><circle cx="${x+7}" cy="${y-56}" r="19"/><circle cx="${x+21}" cy="${y-73}" r="15"/></g>`;out+=`${label(x,y+54,'Disaster site',c)}${safeText(x,y+75,safe?'Scene safe':'UNSAFE – keep out',12,c)}${safeText(x,y+90,`${remaining} inside${extracted?' · '+extracted+' awaiting pickup':''}`,10,'#355b56')}`;}
    else if(name==='ZONE-A'){out+=building(x-33,y-30,66,56,'#c0c9bf','#e5e8da')+label(x,y+46,'Building site');}
    else{out+=`<circle cx="${x}" cy="${y}" r="11" fill="#6e827f" stroke="#d0dcd6" stroke-width="3"/>${safeText(x,y+32,name,11,'#536e68')}`;}
  }
  motionEntries=[];
  const previousVehicles=Object.fromEntries((previous?.ambulances||[]).map(a=>[a.agent_id,a]));
  function motionFor(actor,kind,old){
    const move=moves.find(m=>m.actor_id===actor.agent_id&&m.actor_kind===kind);
    if(!previous||!move||move.sequence<=(previous.movement_history||[]).length||old?.location!==move.origin||actor.location!==move.destination||!openEdges.has(edgeKey(move.origin,move.destination)))return null;
    const from=pos[move.origin],to=pos[move.destination];if(!from||!to)return null;
    motionEntries.push({id:actor.agent_id,from,to});return from;
  }
  function motionAttrs(actor,point,x,y){const [px,py]=point||[x,y];return `data-motion-actor="${esc(actor.agent_id)}" transform="translate(${px} ${py})"`;}
  for(const [i,a] of s.ambulances.entries()){
    if(!pos[a.location])continue;const [x,y]=pos[a.location],motion=motionFor(a,'ambulance',previousVehicles[a.agent_id]);
    const stack=s.ambulances.filter(v=>v.location===a.location),stackIndex=stack.findIndex(v=>v.agent_id===a.agent_id);
    const sameMove=motion?moves.filter(m=>m.actor_kind==='ambulance'&&m.origin===moves.find(q=>q.actor_id===a.agent_id)?.origin&&m.destination===a.location):[];const moveIndex=sameMove.findIndex(m=>m.actor_id===a.agent_id);const offset=motion?(moveIndex-(sameMove.length-1)/2)*22:(stackIndex-(stack.length-1)/2)*33, color=a.phase==='out_of_service'?'#cc6251':a.mission?.patient_on_board?'#138e75':'#2687b8';
    out+=`<g ${motionAttrs(a,motion,x,y)}><g transform="translate(0 ${offset})" filter="url(#shadow)"><rect x="-24" y="-12" width="48" height="24" rx="6" fill="#fafffd" stroke="${color}" stroke-width="2"/><rect x="-20" y="-8" width="27" height="16" rx="3" fill="#eaf2ee"/><path d="M-7 -5v10m-5 -5h10" stroke="#ce5546" stroke-width="3"/><rect x="12" y="-7" width="9" height="14" rx="2" fill="#668d9b"/><rect x="4" y="-14" width="7" height="4" rx="1" fill="${color}"/><circle cx="-15" cy="13" r="4" fill="#314a50"/><circle cx="15" cy="13" r="4" fill="#314a50"/><rect x="-29" y="-31" width="58" height="15" rx="5" fill="${color}"/>${safeText(0,-20,a.agent_id,10,'#fff',750)}${a.mission?safeText(0,29,ticket(s,a.mission.patient_id)?.authorized?'To '+ticket(s,a.mission.patient_id).hospital_id:'REASSIGNING',10,ticket(s,a.mission.patient_id)?.authorized?'#0c644f':'#a43f30',750):''}<title>${esc(a.agent_id)}: ${esc(pretty(a.phase))}, ${esc(a.location)}</title></g></g>`;
  }
  // Rescue agents remain operational but are intentionally not drawn as vehicle markers.
  out+='</svg>';$('city').innerHTML=out;return motionEntries.length;
}
function schedule(){
  if(clock?.kind==='wait')cancelClock();
  if(running&&canStep())beginClock('wait',()=>{},()=>perform(snap.next_action));
  else if(!busy&&!animating){if(patients(snap).length&&patients(snap).every(p=>p.delivered)&&!snap.cleanup_required)stop();if(snap.audit_errors?.length)stop();controls();}
}
function animateRound(){
  animating=true;const entries=motionEntries.map(m=>({...m,node:[...$('city').querySelectorAll('[data-motion-actor]')].find(e=>e.dataset.motionActor===m.id)}));
  beginClock('motion',progress=>{for(const e of entries)if(e.node){const x=e.from[0]+(e.to[0]-e.from[0])*progress,y=e.from[1]+(e.to[1]-e.from[1])*progress;e.node.setAttribute('transform',`translate(${x} ${y})`);}},()=>{animating=false;controls();schedule();});
}
async function perform(action){
  if(reviewing()||busy||animating||!connected||!action||!(action===snap.next_action||actionsForTarget().includes(action)))return;
  if(clock?.kind==='wait')cancelClock();recordedHistory.updateCount($('count').value);busy=true;controls();const previous=snap;
  let movements=0;
  try{snap=await request('/command-center/action',{action,patients:Number($('count').value),patient_id:selectedPatient()||null},true);lastAction=action;errorText='';rememberState(action);setConnection(true,'Simulation online · v3');movements=map(snap,previous);}
  catch(e){stop();errorText=`${e.message}. Check the current state before trying again.`;try{snap=await request('/command-center/snapshot');lastAction='resynchronized_after_error';rememberState(lastAction);setConnection(true,'Simulation online · v3');map(snap,null);}catch{setConnection(false,'Connection lost');}}
  finally{busy=false;if(movements>0)animateRound();renderInfo();if(!animating)schedule();}
}
async function connect(){
  try{snap=await request('/command-center/snapshot');if(snap.dispatch_version!=='live-hospital-guard-v3')throw Error('Wrong backend version. Stop the previous server and launch Parallel City again.');setConnection(true,'Simulation online · v3');rememberState('initial_connection',true);map(snap,null);renderInfo();}
  catch(e){setConnection(false,'Connection lost');$('storyTitle').textContent='Cannot connect';$('storyText').textContent='Open this page using Start_City_Parallel.bat. '+e.message;controls();}
}
$('start').addEventListener('click',()=>{if(!canStep())return;running=true;controls();perform(snap.next_action);});
$('pause').addEventListener('click',()=>{stop();controls();});
$('back').addEventListener('click',()=>{if(recordedHistory.canBack)reviewAt(recordedHistory.index-1);});
$('live').addEventListener('click',()=>{if(reviewing())reviewAt(recordedHistory.length-1);});
$('step').addEventListener('click',()=>{if(reviewing()){if(recordedHistory.canForward)reviewAt(recordedHistory.index+1);return;}stop();if(canStep())perform(snap.next_action);});
$('reset').addEventListener('click',async()=>{if(reviewing()||busy||animating||!connected)return;stop();busy=true;controls();try{snap=await request('/command-center/reset',undefined,true);lastAction='';errorText='';rememberState('reset',true);map(snap,null);}catch(e){errorText=e.message;}finally{busy=false;renderInfo();}});
$('count').addEventListener('change',()=>renderInfo());
$('speed').addEventListener('change',applySpeed);
$('target').addEventListener('change',renderInfo);
$('fleetRoutes').addEventListener('click',e=>{const b=e.target.closest('[data-focus]');if(b){$('target').value=b.dataset.focus;renderInfo();}});

// Preserve playback intent even while awaiting new feasible resources. A recovery action automatically schedules the next validated step.
for(const id of ['disruptions','recoveries'])$(id).addEventListener('click',e=>{const b=e.target.closest('button[data-action]');if(!b||b.disabled)return;perform(b.dataset.action);});
connect();

$('expandMap').addEventListener('click',async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.querySelector('.scene').requestFullscreen();}catch{document.querySelector('.scene').scrollIntoView({behavior:'smooth'});}});
