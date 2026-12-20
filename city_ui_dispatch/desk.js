"use strict";
const el = (id) => document.getElementById(id);
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/dispatch-assets/icons.svg#" + name);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
function element(tag, cls = "", text = "") {
  const item = document.createElement(tag);
  item.className = cls;
  item.textContent = text;
  return item;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((x) => x.append(icon(x.dataset.icon)));
const types = {
  tanker_explosion: ["Petrol tanker explosion", "Flame", "Fighting tanker fire"],
  fire: ["Fire", "Flame", "Fighting fire"],
  gas_leak: ["Gas leak", "Wind", "Isolating leak"],
  structural_collapse: ["Building collapse", "Building2", "Securing structure"],
  electrical: ["Electrical hazard", "Zap", "Isolating power"],
  flooding: ["Flooding", "Waves", "Clearing water"],
};
const zone = (id) => "Zone " + id.slice(-1),
  hospital = (id) => (id ? "Hospital " + Number(id.slice(-2)) : "");
function unit(id) {
  const [type, n] = id.split("-");
  return (
    ({
      AMB: "Ambulance",
      TECH: "Technical crew",
      ENGINE: "Fire engine",
      RES: "Rescue team",
    }[type] || type) +
    " " +
    Number(n)
  );
}
function units(s) {
  return [
    ...s.ambulances,
    ...Object.entries(s.crews).map(([id, data]) => ({ id, ...data })),
  ];
}
const cleared = (c) => ["Scene cleared", "Complete"].includes(c.stage);
function action(c, s) {
  const crew = Object.entries(s.crews).find(([, v]) => v.call === c.id);
  if (c.stage === "Crew en route" && crew)
    return unit(crew[0]) + (crew[1].node === c.zone ? " on site" : " en route");
  if (c.stage === "Containing spill") return "Fire out · Containing spilled petrol";
  if (c.stage === "Mitigating") return types[c.kind][2];
  if (c.stage === "Reported") return "Awaiting crew assignment";
  if (c.stage === "Complete") return "All patients admitted";
  const moving = s.ambulances.filter((a) => a.call === c.id && a.phase !== "staging");
  if (moving.some((a) => ["transporting", "at_hospital"].includes(a.phase)))
    return "Transport to hospital underway";
  return moving.length
    ? "Scene safe · Ambulance response"
    : "Scene safe · Awaiting transport";
}
function describe(u, s) {
  const call = s.calls.find((c) => c.id === u.call);
  if (!call) return "Available";
  const dest = zone(call.zone);
  if (!u.phase)
    return action(call, s).replace(unit(u.id) + " ", "") + " · " + dest;
  return (
    {
      staging: "Waiting near " + dest,
      out_of_service: "Broken down",
      assigned: "Assigned to " + dest,
      en_route_to_pickup: "Driving to " + dest,
      at_pickup: "At pickup · " + dest,
      transporting: "To " + hospital(u.hospital),
      at_hospital: "Handover · " + hospital(u.hospital),
    }[u.phase] || u.phase
  );
}
let frames = [],
  index = -1,
  busy = false,
  playing = false,
  lastError = "",
  zoom = 1,
  panel = "calls",
  focusCall = null,
  onlyDecisions = false;
const current = () => frames[index];
const viewport = el("viewport"),
  world = el("world");
let points = {},
  background,
  backgroundKey;
function drawMap(s) {
  const w = world.clientWidth,
    h = world.clientHeight,
    ratio = Math.min(
      window.devicePixelRatio || 1,
      2,
      Math.sqrt(8500000 / (w * h)),
    );
  const portrait = viewport.clientWidth < 650;
  const compact = w < 790;
  world.classList.toggle("compact", compact);
  const key = [s.seed, w, h, ratio, portrait].join("/");
  if (key !== backgroundKey) {
    backgroundKey = key;
    background = document.createElement("canvas");
    background.width = el("map").width = Math.round(w * ratio);
    background.height = el("map").height = Math.round(h * ratio);
    const bg = background.getContext("2d");
    bg.scale(ratio, ratio);
    points = {};
    for (const [n, [x, y]] of Object.entries(s.points)) {
      const col = ((x - 65) / 144 + 0.5) / 5;
      const row = ((y - 50) / 96 + 0.5) / 4;
      points[n] = portrait ? [w * row, h * (1 - col)] : [w * col, h * row];
    }
    cityBlocks(bg, w, h, s.seed);
    streets(bg, s);
  }
  const ctx = el("map").getContext("2d");
  ctx.drawImage(background, 0, 0);
  ctx.save();
  ctx.scale(ratio, ratio);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  for (const [a, b] of s.closed)
    if (a < b) {
      path(ctx, [a, b], "#c23625", 5, [8, 7]);
      const [x, y] = street(a, b, 0.5);
      ctx.beginPath();
      ctx.arc(x, y, 10, 0, Math.PI * 2);
      ctx.fillStyle = "#c23625";
      ctx.fill();
      ctx.fillStyle = "white";
      ctx.fillRect(x - 6, y - 2, 12, 4);
    }
  const fleet = units(s);
  for (const u of fleet)
    if (u.call && (!focusCall || u.call === focusCall)) {
      const from = current().log.findLast(
        (e) => e.tick === s.tick && e.actor === u.id && e.kind === "travel",
      )?.origin;
      const route = from ? [from, u.node, ...u.route.slice(1)] : u.route;
      path(ctx, route, u.phase ? "#58cdff" : "#ff896d", 5);
      path(ctx, route, "#ffffffba", 1.5, [6, 9]);
    }
  drawMinutes(ctx, s);
  ctx.restore();
  const labels = [];
  for (const [id, [x, y]] of Object.entries(points)) {
    const c = s.calls.find((c) => c.zone === id);
    const bed = s.hospitals.find((b) => "LOCATION-" + b.id === id);
    let label, kind, symbol;
    if (c) {
      kind =
        "hazard" +
        (cleared(c) ? " safe" : "") +
        (focusCall === c.id ? " selected" : "");
      label = c.road ? zone(id) + " · Pickup"
        : compact ? zone(id) : types[c.kind][0] + " · " + id.slice(-1);
      symbol = cleared(c) ? "Check" : c.road ? "MapPin" : types[c.kind][1];
    } else if (bed) {
      kind = bed.free ? "hospital" : bed.held ? "hospital reserved" : "hospital full";
      label =
        "H" +
        Number(bed.id.slice(-2)) +
        " · " +
        (!bed.held && !bed.free ? "Full" : bed.free + " free");
      symbol = "Plus";
    } else if (id.startsWith("STATION")) {
      kind = "base";
      symbol = "Flag";
      label = "Base " + Number(id.slice(-2));
    } else {
      kind = "zone";
      label = zone(id);
    }
    const item = element("div", "node " + kind);
    item.dataset.node = id;
    if (bed?.held && y > h - 62) item.classList.add("bottomBed");
    if (c) {
      item.title = action(c, s);
      item.dataset.hazard = c.kind;
      item.classList.toggle("working", c.stage === "Mitigating");
    }
    if (bed)
      item.title =
        hospital(bed.id) +
        " · " +
        bed.free +
        " available, " +
        bed.held +
        " reserved, " +
        bed.occupied +
        " occupied";
    item.style.left = x + "px";
    item.style.top = y + "px";
    if (symbol) {
      const pin = element("span", "pin");
      pin.append(icon(symbol));
      const caption = element("span", "caption", label);
      if (bed?.held) caption.append(element("span", "held", bed.held + " reserved"));
      item.append(pin, caption);
    } else item.textContent = label;
    labels.push(item);
  }
  const wreck = s.calls.find((c) => c.road);
  if (wreck) {
    const [a, b] = wreck.road;
    const [x, y] = street(a, b, 0.5);
    const truck = element("div", "tanker");
    truck.classList.toggle("vertical", points[a][0] === points[b][0]);
    truck.classList.toggle("burning", !cleared(wreck) && wreck.stage !== "Containing spill");
    truck.classList.toggle("spill", wreck.stage === "Containing spill");
    truck.style.left = x + "px";
    truck.style.top = y + "px";
    truck.title = "Petrol tanker · " + action(wreck, s);
    truck.append(element("i", "tank"), icon("Flame"));
    labels.push(truck);
  }
  el("locations").replaceChildren(...labels);
  positionFleet(s);
}
function centerCall() {
  const selected = current()?.calls.find((c) => c.id === focusCall);
  if (!selected) return;
  const [x, y] = points[selected.zone];
  viewport.scrollTo({
    left: x - viewport.clientWidth / 2,
    top: y - viewport.clientHeight / 2,
  });
}
function setZoom(value) {
  const cx =
      (viewport.scrollLeft + viewport.clientWidth / 2) / world.clientWidth,
    cy = (viewport.scrollTop + viewport.clientHeight / 2) / world.clientHeight;
  zoom = Math.max(1, Math.min(2.5, value));
  world.style.width = viewport.clientWidth * zoom + "px";
  world.style.height = viewport.clientHeight * zoom + "px";
  el("less").disabled = zoom <= 1;
  el("more").disabled = zoom >= 2.5;
  if (current()) drawMap(displayFrame());
  viewport.scrollTo(
    cx * world.clientWidth - viewport.clientWidth / 2,
    cy * world.clientHeight - viewport.clientHeight / 2,
  );
}
function renderDetails(s) {
  const box = el("details"),
    restore = document.activeElement?.dataset.call;
  const contents = [];
  if (panel === "calls" && !s.tick)
    contents.push(
      element(
        "p",
        "info",
        "Start the simulation to watch the Commander dispatch crews, clear hazards and transfer patients to hospitals.",
      ),
    );
  if (panel === "calls") {
    for (const c of s.calls) {
      const button = element("button", "call" + (cleared(c) ? " safe" : ""));
      button.dataset.call = c.id;
      button.title = "Show priorities and assigned units";
      button.setAttribute("aria-pressed", String(c.id === focusCall));
      const top = element("div", "calltop"),
        badge = element("span", "badge");
      badge.append(icon(types[c.kind][1]));
      top.append(
        badge,
        element("strong", "", types[c.kind][0] + " · " + zone(c.zone)),
      );
      const total = c.priorities.length;
      button.append(
        top,
        element("p", "", action(c, s)),
        element(
          "p",
          "",
          total === 1
            ? c.delivered
              ? "1 patient admitted"
              : "1 patient awaiting admission"
            : c.delivered + " of " + total + " patients admitted",
        ),
      );
      const indicator = icon("ChevronRight");
      indicator.classList.add("indicator");
      button.append(indicator);
      if (focusCall === c.id) {
        button.append(
          element("p", "", "Priorities · " + c.priorities.join(", ")),
        );
        for (const u of units(s).filter((u) => u.call === c.id))
          button.append(
            element(
              "p",
              "",
              unit(u.id) + (u.hospital ? " → " + hospital(u.hospital) : ""),
            ),
          );
      }
      button.onclick = () => {
        focusCall = focusCall === c.id ? null : c.id;
        renderDetails(s);
        drawMap(s);
        centerCall();
      };
      contents.push(button);
      const closure = s.log.find((e) => e.kind === "closure" && e.node === c.zone);
      if (closure) {
        const message = c.road && (cleared(c) || c.stage === "Containing spill")
          ? "The tanker wreck still blocks the road between " + c.road.join(" and ") + "."
          : closure.text;
        contents.push(element("p", "detour", readable(message, s)));
      }
    }
  } else if (panel === "plan") {
    contents.push(...planPanel(s));
  } else if (panel === "patients") {
    contents.push(...patientPanel(s));
  } else {
    const rows =
      panel === "units"
        ? units(s).map((u) => [unit(u.id), describe(u, s)])
        : s.hospitals.map((h) => [
            hospital(h.id),
            h.free +
              " free · " +
              h.held +
              " reserved · " +
              h.occupied +
              " in use" +
              (h.free ? "" : h.held ? " · No free beds" : " · Full"),
          ]);
    for (const [title, value] of rows) {
      const line = element("div", "line");
      line.append(element("b", "", title), element("span", "", value));
      contents.push(line);
    }
  }
  box.replaceChildren(...contents);
  if (restore)
    contents
      .find((n) => n.dataset.call === restore)
      ?.focus({ preventScroll: true });
}
function readable(text, s) {
  return text
    .replace(/LOCATION-HOSP-(\d+)/g, (_, n) => "Hospital " + Number(n))
    .replace(/STATION-AMB-(\d+)/g, (_, n) => "Base " + Number(n))
    .replace(/(AMB|ENGINE|RES|TECH)-\d+/g, unit)
    .replace(/HOSP-\d+/g, hospital)
    .replace(/PAT-(\d+)/g, (_, n) => "Patient " + Number(n))
    .replace(/ZONE-[A-H]/g, zone)
    .replace(/CALL-\d+/g, (id) => {
      const c = s.calls.find((c) => c.id === id);
      return c ? types[c.kind][0] + " in " + zone(c.zone) : id;
    })
    .replace(
      /(\d+) patient\(s\)/g,
      (_, n) => n + (n === "1" ? " patient" : " patients"),
    );
}
const stepNames = {
  send_hazard_crew: "Send the hazard crew",
  stage_ambulances: "Move ambulances close to the scene",
  wait_for_scene_clearance: "Wait until the scene is safe",
  book_bed_and_route: "Book a team, an ambulance, a route and a bed",
  extract_patient: "Bring the patient out",
  transport_patient: "Drive to the hospital",
  confirm_handover: "Confirm the handover",
};
function decidedBy(e) {
  return e.source === "llm" ? "LLM · " + e.model : "Rules";
}
function planPanel(s) {
  const out = [];
  for (const [id, plan] of Object.entries(s.plans || {})) {
    const call = s.calls.find((c) => c.id === id);
    const event = s.log.findLast((e) => e.plan && e.call === id);
    const box = element("div", "plan");
    const row = (title, text) => {
      if (text) box.append(element("h3", "", title), element("p", "", readable(String(text), s)));
    };
    box.append(
      element("strong", "", types[call.kind][0] + " · " + zone(call.zone)),
      element("small", "", "Version " + plan.revision + " · minute " + plan.minute + " · " + (event ? decidedBy(event) : "")),
    );
    if (plan.revision > 1) row("Why it was revised", plan.trigger);
    row("Situation", plan.assessment);
    row("Reasoning", plan.reasoning);
    row("Patient order", plan.patient_order.map((p) => readable(p, s)).join(" → "));
    const steps = element("ol");
    for (const step of plan.steps) steps.append(element("li", "", stepNames[step] || step));
    box.append(element("h3", "", "Steps"), steps);
    row("Risks", plan.risks.join(". "));
    row("Backup hospital", plan.backup_hospital);
    row("If a step fails", plan.if_it_fails);
    if (event?.corrected?.length)
      row("Corrected by the safety rules", event.corrected.join(", "));
    out.push(box);
  }
  return out.length ? out : [element("p", "info", "The Commander writes a plan before it acts. Start the simulation to see it.")];
}
function patientPanel(s) {
  return (s.patients || []).map((p) => {
    const line = element("div", "person");
    const state = p.delivered
      ? "In hospital at minute " + p.handover
      : p.unresolved
        ? "Waiting: " + readable(p.unresolved, s)
        : p.ambulance
          ? (p.extracted ? "Out of danger" : "Plan confirmed")
          : "Waiting";
    const team = p.ambulance
      ? [p.rescue, p.ambulance, p.hospital].map((x) => readable(x, s)).join(" · ")
      : "";
    const talk = element("button", "", "Messages");
    talk.onclick = () => showTalk(s.seed, p.id);
    const text = element("div");
    text.append(element("b", "", readable(p.id, s) + " · " + p.priority), element("span", "", state), element("small", "", team));
    line.append(text, talk);
    return line;
  });
}
const acts = {
  request_for_proposals: "asks for an offer",
  propose: "offers",
  refuse: "refuses",
  accept: "accepts",
  inform: "informs",
  failure: "did not answer",
  plan_rejected: "rejects a plan",
  plan_confirmed: "confirms the plan",
  replanning_started: "starts replanning",
  replanning_completed: "finishes replanning",
  replanning_failed: "finds no replacement",
  patient_handover: "records the handover",
};
async function showTalk(seed, id) {
  const data = await request("runs/" + seed + "/patients/" + id, "GET", true);
  const s = current();
  el("talkTitle").textContent = readable(id, s) + " · messages between agents";
  const ids = [...new Set(data.messages.map((m) => m.conversation).filter((c) => c?.startsWith("CONV-")))];
  data.messages = data.messages.filter((m) => m.act !== "request_for_proposals" || m.round === 2);
  el("talkInfo").textContent = data.messages.length
    ? "Offers, bookings and cancellations for this patient. Conversation: " + ids.join(", ") + ". The requests for offers are hidden."
    : "No messages yet. The Commander asks for offers when the scene is safe.";
  const rows = data.messages.map((m) => {
    const line = element("div", "message " + m.act);
    const who = readable(m.sender.replace("CMD-01", "Commander"), s);
    const to = m.receiver ? " → " + readable(m.receiver.replace("CMD-01", "Commander"), s) : "";
    let what = m.act === "accept" && m.sender === "CMD-01" ? "books this offer" : acts[m.act] || m.act;
    if (m.action === "release") what = m.sender === "CMD-01" ? "cancels the booking" : "confirms the cancellation";
    if (m.action === "redirect") what = m.sender === "CMD-01" ? "gives a new destination" : "accepts the new destination";
    if (m.round === 2) what = "asks again for a surge bed (round 2)";
    const facts = [];
    if (m.usable === false) facts.push("not usable");
    if (m.beds != null) facts.push(m.beds + (m.beds === 1 ? " free bed" : " free beds"));
    if (m.eta != null) facts.push(m.eta + " min");
    if (m.act === "accept" && m.reservation) facts.push(m.reservation);
    if (m.reason) facts.push(readable(m.reason, s));
    line.append(
      element("small", "", "min " + (m.minute ?? 0).toFixed(0)),
      element("span", "", who + to + " " + what + (facts.length ? " · " + facts.join(" · ") : "")),
    );
    return line;
  });
  el("talkRows").replaceChildren(...rows);
  if (!el("talk").open) el("talk").showModal();
}
function renderOperator(s) {
  const select = el("event"), ready = s && index === frames.length - 1 && !s.done && s.actions?.length;
  const key = ready ? s.actions.map((a) => a.id).join() : "";
  if (select.dataset.key !== key) {
    const kept = select.value;
    select.replaceChildren(...(ready
      ? s.actions.map((a) => new Option(a.label, a.id))
      : [new Option(s?.done ? "The response is complete" : "Available after the start", "")]));
    if (ready && s.actions.some((a) => a.id === kept)) select.value = kept;
    select.dataset.key = key;
  }
  select.disabled = el("apply").disabled = !ready || busy;
}
function renderBrain(s) {
  const b = s?.brain, pill = el("brain");
  if (!b) return;
  pill.textContent = b.online ? "LLM · " + b.model : "Rules only · no LLM";
  pill.className = b.online ? "on" : "off";
  pill.title = b.online
    ? "Ollama is connected. LLM decisions: " + b.decisions.llm + ". Rule decisions: " + b.decisions.rules + "."
    : (b.error || "Ollama is not running.") + " The backup rules decide until the next scenario.";
}
function renderLog(s) {
  const log = el("log"),
    items = [];
  // Travel can animate ahead of other work in the same step. Only count
  // entries that can appear here when resuming the incremental log.
  const entries = s.log.filter((e) => e.kind !== "travel" && e.kind !== "approach");
  const update =
    log.dataset.seed === String(s.seed) &&
    log.dataset.filter === String(onlyDecisions) &&
    Number(log.dataset.size) <= entries.length;
  const offset = update ? Number(log.dataset.size) : 0;
  for (const event of entries.slice(offset).reverse()) {
    const decision = event.actor === "Commander";
    if (onlyDecisions && !decision) continue;
    const li = element("li", decision ? "decision" : ""),
      head = element("div");
    head.append(
      element(
        "b",
        "",
        decision ? "Commander" : readable(event.actor, s),
      ),
      element("small", "", "min " + Math.round(event.minute ?? event.tick)),
    );
    li.append(head, element("p", "", readable(event.text, s)));
    if (event.route?.length > 1) {
      const route = element("details", "routeCost");
      const weights = event.route.slice(1).map((b, i) => {
        const a = event.route[i];
        return s.roads.find(([x, y]) => (x === a && y === b) || (y === a && x === b))[2];
      });
      route.append(
        element("summary", "", "Fastest open route · " + event.minutes + " min"),
        element("p", "", event.route.map((n) => readable(n, s)).join(" → ")),
        element("p", "", weights.join(" + ") + " = " + event.minutes + " min"),
        element("small", "", "Dijkstra adds travel times and skips closed roads."),
      );
      li.append(route);
    }
    if (event.reason) {
      const details = element("details");
      details.append(
        element("summary", "", decision ? "Why this decision?" : "More details"),
      );
      if (event.analysis) details.append(element("p", "", readable(event.analysis, s)));
      details.append(element("p", "", readable(event.reason, s)));
      if (event.options) {
        const table = element("table");
        table.append(rowOf("th", ["Ambulance", "Team", "Hospital", "Total"]));
        for (const o of event.options) {
          const row = rowOf("td", [unit(o.ambulance), unit(o.rescue), hospital(o.hospital), o.total_eta + " min"]);
          if (o.chosen) row.className = "chosen";
          table.append(row);
        }
        details.append(table);
      }
      if (event.corrected?.length)
        details.append(element("p", "", "Corrected by the safety rules: " + event.corrected.join(", ") + "."));
      if (decision)
        details.append(element("small", "", "Decided by " + decidedBy(event) + (event.seconds >= 0.1 ? " in " + event.seconds + " s" : "")));
      li.append(details);
    }
    items.push(li);
  }
  if (update && log.children.length && !log.querySelector(".info")) {
    log.prepend(...items);
  } else {
    if (!items.length)
      items.push(
        element(
          "li",
          "info",
          "Commander decisions will appear here as crews are assigned.",
        ),
      );
    log.replaceChildren(...items);
  }
  log.dataset.size = entries.length;
  log.dataset.seed = s.seed;
  log.dataset.filter = onlyDecisions;
  if (playing) log.scrollTop = 0;
}
function rowOf(tag, cells) {
  const row = element("tr");
  for (const text of cells) row.append(element(tag, "", text));
  return row;
}
function controls() {
  const s = current(),
    latest = index === frames.length - 1,
    finished = s?.done && latest && !motion.active;
  const status = el("status");
  const text = lastError
    ? "Paused"
    : busy && playing
      ? "Planning…"
      : !s
        ? "Connecting"
        : finished
          ? "Complete"
          : !latest
            ? "Review"
            : playing || motion.manual
              ? "Running"
              : s.tick
                ? "Paused"
                : "Ready";
  if (status.textContent !== text) status.textContent = text;
  status.className = playing ? "live" : lastError ? "wait" : "";
  el("decision").classList.toggle("pending", busy && playing);
  el("decision").setAttribute("aria-busy", String(busy));
  el("new").disabled = busy;
  el("repeat").disabled = busy || !motion.groups.length;
  document.body.classList.toggle("paused", !(playing || motion.manual));
  el("play").disabled = !s || (finished && !index);
  const running = playing || motion.manual;
  el("play").replaceChildren(
    icon(finished ? "RotateCcw" : running ? "Pause" : "Play"),
    document.createTextNode(
      finished && !index
        ? "Complete"
        : finished
          ? "Replay"
          : running
            ? "Pause"
            : !s || !s.tick
              ? "Start simulation"
              : "Resume",
    ),
  );
  el("prev").disabled = busy || index < 1;
  el("forward").disabled = busy || !s || s.done;
  el("timeline").max = Math.max(0, frames.length - 1);
  el("timeline").value = index;
  el("timeline").setAttribute(
    "aria-valuetext",
    "Step " + (s?.tick || 0) + " of " + (frames.at(-1)?.tick || 0),
  );
  el("timeline").disabled = busy || frames.length < 2;
  el("step").textContent = "Step " + (s?.tick || 0);
  renderOperator(s);
  renderBrain(s);
  el("error").hidden = !lastError;
  el("error").textContent = lastError;
}
function render() {
  const s = displayFrame();
  controls();
  if (!s) return;
  if (!s.calls.some((c) => c.id === focusCall)) focusCall = null;
  const open = s.calls.filter((c) => c.stage !== "Complete").length;
  const deployed = units(s).filter((u) => u.call).length;
  el("active").textContent = open;
  el("incidentLabel").textContent = open === 1 ? "Open incident" : "Open incidents";
  el("deployed").textContent = deployed;
  el("unitLabel").textContent = deployed === 1 ? "Unit deployed" : "Units deployed";
  el("minute").textContent = Math.round(s.minute ?? 0);
  el("count").textContent = s.delivered + " / " + s.reported;
  drawMap(s);
  renderDetails(s);
  renderLog(s);
}
async function request(path, method = "POST", plain = false) {
  const response = await fetch("/dispatch/" + path, {
    method,
    cache: "no-store",
    signal: AbortSignal.timeout(180000),
  });
  if (!response.ok)
    throw Error(
      (await response.json().catch(() => ({}))).detail ||
        "Simulation request failed.",
    );
  const data = await response.json();
  if (plain) return data;
  if (
    !Array.isArray(data.log) ||
    !data.calls?.length ||
    !data.points ||
    !data.ambulances ||
    !data.log[0]?.kind
  )
    throw Error(
      "Update the simulator and restart the server to load action playback.",
    );
  return data;
}
async function loadRun(initial) {
  if (busy) return;
  playing = false;
  stopMotion();
  busy = true;
  lastError = "";
  schedule();
  controls();
  try {
    frames = [
      await request(initial ? "current" : "runs", initial ? "GET" : "POST"),
    ];
    index = 0;
    playing = !initial;
    focusCall = null;
    resetMotion(false);
    setZoom(1);
    const [x, y] = points[current().calls[0].zone];
    viewport.scrollTo(
      x - viewport.clientWidth / 2,
      y - viewport.clientHeight / 2,
    );
  } catch (e) {
    lastError = e.message;
  } finally {
    busy = false;
    render();
    schedule();
  }
}
async function next(manual = false) {
  if (busy || !current()) return;
  const previous = current();
  if (index === frames.length - 1) {
    if (previous.done) return;
    busy = true;
    lastError = "";
    controls();
    try {
      const s = await request(
        "runs/" + previous.seed + "/steps/" + previous.tick,
      );
      if (s.waiting_for_operator && s.tick === previous.tick) {
        playing = false;
        lastError = "No safe plan is possible now. Choose an action under Change the situation.";
        return;
      }
      if (s.seed !== previous.seed || s.tick <= previous.tick)
        throw Error("The exercise stopped advancing. Resume to retry.");
      // Reuse immutable history across replay frames.
      s.log = previous.log.concat(s.log.slice(previous.log.length));
      frames.push(s);
    } catch (e) {
      playing = false;
      lastError =
        e.name === "TimeoutError"
          ? "The Commander is taking too long. Resume to check the last committed step."
          : e.message;
    } finally {
      busy = false;
      controls();
    }
    if (!playing && !manual) return;
  }
  if (index >= frames.length - 1) return;
  index++;
  const s = current();
  if (s.model_error) {
    playing = false;
    lastError = s.model_error + " Resume after reconnecting.";
  } else if (s.waiting_for_operator) {
    playing = false;
    lastError = "No safe plan is possible now. Choose an action under Change the situation.";
  }
  resetMotion(!s.model_error);
  render();
  schedule();
}
function review(i) {
  if (busy || i < 0 || i >= frames.length) return;
  playing = false;
  lastError = "";
  index = i;
  resetMotion(false);
  render();
  schedule();
}
el("timeline").oninput = (e) => review(Number(e.target.value));
el("prev").onclick = () => review(index - 1);
el("forward").onclick = () => {
  if (busy) return;
  playing = false;
  if (motion.active) {
    stopMotion();
    resetMotion(false);
    render();
  }
  next(true);
};
el("play").onclick = () => {
  if (current().done && !motion.active) {
    index = 0;
    resetMotion(false);
    render();
  }
  playing = !(playing || motion.manual);
  motion.manual = false;
  lastError = "";
  controls();
  schedule();
};
el("operator").onsubmit = async (event) => {
  event.preventDefault();
  const kind = el("event").value;
  if (!kind || busy || index !== frames.length - 1) return;
  try {
    await request("runs/" + current().seed + "/events/" + kind, "POST", true);
  } catch (e) {
    lastError = e.message;
    controls();
    return;
  }
  lastError = "";
  if (motion.active) {
    stopMotion();
    resetMotion(false);
    render();
  }
  playing = true;
  next();
};
let resumeAfterDialog = false;
el("new").onclick = () => {
  if (
    !current() ||
    (current().done && !motion.active) ||
    frames.at(-1).tick === 0
  )
    return loadRun(false);
  resumeAfterDialog = playing;
  motion.manual = false;
  playing = false;
  schedule();
  controls();
  el("confirm").returnValue = "cancel";
  el("confirm").showModal();
};
el("confirm").onclose = () => {
  if (el("confirm").returnValue === "start") loadRun(false);
  else {
    playing = resumeAfterDialog;
    controls();
    schedule();
  }
};
el("speed").onchange = schedule;
el("more").onclick = () => setZoom(zoom + 0.5);
el("less").onclick = () => setZoom(zoom - 0.5);
el("fit").onclick = () => {
  setZoom(1);
  centerCall();
};
document.querySelectorAll("[data-panel]").forEach(
  (button) =>
    (button.onclick = () => {
      panel = button.dataset.panel;
      focusCall = null;
      document
        .querySelectorAll("[data-panel]")
        .forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      el("details").scrollTop = 0;
      if (current()) {
        renderDetails(displayFrame());
        drawMap(displayFrame());
      }
    }),
);
el("filter").onclick = () => {
  onlyDecisions = !onlyDecisions;
  el("filter").setAttribute("aria-pressed", String(onlyDecisions));
  if (current()) renderLog(displayFrame());
};
new ResizeObserver(() => setZoom(zoom)).observe(viewport);
window.addEventListener("DOMContentLoaded", () => loadRun(true));
