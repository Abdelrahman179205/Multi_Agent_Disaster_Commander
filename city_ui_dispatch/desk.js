'use strict';
const el = id => document.getElementById(id);
let frames = [], index = -1, playing = false, busy = false, timer, lastError = '';
const current = () => frames[index];
async function post(path) {
  const response = await fetch('/dispatch/' + path, {method:'POST'});
  if (!response.ok) throw Error((await response.json().catch(()=>({}))).detail || 'Simulation request failed.');
  return response.json();
}
function row(id, value) {
  const div = document.createElement('div'), title = document.createElement('strong'), detail = document.createElement('span');
  div.className = 'item'; title.textContent = id+' '; detail.textContent = value; div.append(title,detail); return div;
}
function draw(s) {
  const cv = el('map'), ctx = cv.getContext('2d'), ratio = window.devicePixelRatio || 1;
  const scale = cv.clientWidth * ratio / 760;
  cv.width = Math.round(760*scale); cv.height = Math.round(400*scale);
  ctx.scale(scale,scale); ctx.fillStyle='#eeeee5'; ctx.fillRect(0,0,760,400);
  const pts = s.points, closed = new Set(s.closed.map(e=>e.join('/')));
  for(const [a,b] of s.roads) {
    const shut = closed.has(a+'/'+b);
    ctx.beginPath();ctx.moveTo(...pts[a]);ctx.lineTo(...pts[b]);ctx.strokeStyle=shut?'#a64735':'#bcc5bc';
    ctx.lineWidth=shut?3:4;ctx.setLineDash(shut?[5,4]:[]);ctx.stroke();
  }
  ctx.setLineDash([]);ctx.font='11px monospace';
  for(const [id,[x,y]] of Object.entries(pts)) {
    ctx.fillStyle=id.includes('HOSP')?'#276352':'#667773';ctx.fillRect(x-3,y-3,7,7);
    ctx.fillStyle='#384d45';ctx.fillText(id.replace('LOCATION-','').replace('STATION-AMB-','BASE-'),x-20,y+19);
  }
  for(const c of s.calls) {
    const [x,y]=pts[c.zone]; ctx.fillStyle=['Scene cleared','Complete'].includes(c.stage)?'#638776':'#b0522e';
    ctx.beginPath();ctx.moveTo(x,y-11);ctx.lineTo(x+8,y+3);ctx.lineTo(x-8,y+3);ctx.closePath();ctx.fill();
  }
  const counts={};
  for(const u of [...s.ambulances,...Object.entries(s.crews).map(([id,c])=>({id,node:c.node}))]) {
    const [x,y]=pts[u.node], n=counts[u.node]||0;counts[u.node]=n+1;
    ctx.fillStyle=u.id.startsWith('AMB')?'#285a86':'#973e2d';
    const px=x-10+(n%3)*19, py=y-20-Math.floor(n/3)*14;
    ctx.fillRect(px-9,py-6,17,11);
    ctx.fillStyle='#37403c';ctx.fillRect(px-7,py+5,4,2);ctx.fillRect(px+3,py+5,4,2);
    ctx.fillStyle='white';ctx.font='bold 8px monospace';ctx.textAlign='center';
    ctx.fillText(u.id[0]+Number(u.id.split('-')[1]),px,py+2);ctx.textAlign='left';
  }
}
function render() {
  const s=current(), live=index===frames.length-1;
  el('new').disabled=busy;el('play').disabled=!s || (live && s.done);
  el('prev').disabled=busy || index<1;el('forward').disabled=busy || !s || (live && s.done);
  el('play').textContent=playing?'Pause':'Resume';
  if(!s)return;
  el('status').textContent=lastError || (busy?'Commander working…':!live?'Reviewing a recorded step':s.done?'Exercise complete':playing?'Exercise running':'Exercise paused');
  el('step').textContent='Map '+s.seed+' · Step '+s.tick;
  el('model').textContent='Commander · '+s.model;
  el('count').textContent=s.delivered+' / '+s.reported+' reported patients delivered';
  el('calls').replaceChildren(...s.calls.map(c=>row(c.id, c.kind.replaceAll('_',' ')+' · '+c.zone+' · '+c.stage)));
  el('units').replaceChildren(...Object.entries(s.crews).map(([id,c])=>row(id,c.call||'Available')),
    ...s.ambulances.map(a=>row(a.id,a.phase.replaceAll('_',' ')+(a.patient?' · '+a.patient:''))));
  el('beds').replaceChildren(...s.hospitals.map(h=>{const tr=document.createElement('tr');tr.title=h.label;
    for(const v of [h.id,h.free,h.held,h.occupied,h.label]){const td=document.createElement('td');td.textContent=v;tr.append(td)}return tr}));
  el('log').replaceChildren(...s.log.slice().reverse().map(e=>{const li=document.createElement('li'), b=document.createElement('b');
    b.textContent='S'+e.tick+' · '+e.actor+'  ';li.append(b,document.createTextNode(e.text));return li}));
  draw(s);
}
function schedule(){clearTimeout(timer);if(playing&&!busy)timer=setTimeout(next,Number(el('speed').value))}
async function next(){
  clearTimeout(timer);
  if(busy||!current())return;
  if(index<frames.length-1){index++;render();schedule();return}
  if(current().done){playing=false;render();return}
  busy=true;lastError='';render();
  try {
    const s=await post('runs/'+current().seed+'/steps/'+current().tick);
    frames.push(s);index++;if(s.done||s.model_error)playing=false;
    if(s.model_error)lastError=s.model_error+' Resume after fixing the model connection.';
  }catch(e){playing=false;lastError=e.message}
  finally{busy=false;render();schedule()}
}
el('new').onclick=async()=>{
  if(busy)return;clearTimeout(timer);playing=false;busy=true;lastError='';render();
  try{frames=[await post('runs')];index=0;playing=true}
  catch(e){lastError=e.message;el('status').textContent=lastError}
  finally{busy=false;render();schedule()}
};
el('play').onclick=()=>{playing=!playing;lastError='';render();schedule()};
el('prev').onclick=()=>{playing=false;clearTimeout(timer);lastError='';if(index>0)index--;render()};
el('forward').onclick=()=>{playing=false;next()};
el('speed').onchange=schedule;
window.addEventListener('resize',()=>{if(current())draw(current())});
