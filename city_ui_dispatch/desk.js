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
  hospital = (id) => "Hospital " + Number(id.slice(-2));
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
  const moving = s.ambulances.filter((a) => a.call === c.id);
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
      if (s.drill) contents.push(element("p","drillNote","Disruption drill · Step " + s.tick + " · " + s.minutes + " simulated min"));
      const closure = s.log.find((e) => e.kind === "closure" && e.node === c.zone);
      if (closure) {
        const message = c.road && (cleared(c) || c.stage === "Containing spill")
          ? "The tanker wreck still blocks the road between " + c.road.join(" and ") + "."
          : closure.text;
        contents.push(element("p", "detour", readable(message, s)));
      }
    }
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
        decision ? "AI Commander" : readable(event.actor, s),
      ),
      element("small", "", "Step " + event.tick),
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
        element("p", "", readable(event.reason, s)),
      );
      if (decision) details.append(element("small", "", "Model · " + s.model));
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
  el("audit").disabled = !s || busy;
  el("drill").disabled = busy;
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
  if (s?.halted) el("play").disabled = true;
  el("forward").disabled = busy || !s || s.done || !!s.halted;
  el("timeline").max = Math.max(0, frames.length - 1);
  el("timeline").value = index;
  el("timeline").setAttribute(
    "aria-valuetext",
    "Step " + (s?.tick || 0) + " of " + (frames.at(-1)?.tick || 0),
  );
  el("timeline").disabled = busy || frames.length < 2;
  el("step").textContent = "Step " + (s?.tick || 0);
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
  el("count").textContent = s.delivered + " / " + s.reported;
  drawMap(s);
  renderDetails(s);
  renderLog(s);
}
async function request(path, method = "POST") {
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
async function loadRun(initial, drill = false) {
  if (busy) return;
  playing = false;
  stopMotion();
  busy = true;
  lastError = "";
  schedule();
  controls();
  try {
    frames = [
      await request(initial ? "current" : drill ? "runs?drill=true" : "runs", initial ? "GET" : "POST"),
    ];
    index = 0;
    playing = !initial;
    lastError = current().halted || "";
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
  if (s.halted) { playing = false; lastError = s.halted; }
  if (s.model_error) {
    playing = false;
    lastError = s.model_error + " Resume after reconnecting.";
  }
  resetMotion(!s.model_error && !s.halted);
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
let resumeAfterDialog = false;
let nextDrill = false;
el("new").onclick = () => startScenario(false);
el("drill").onclick = () => startScenario(true);
function startScenario(drill) {
  nextDrill = drill;
  el("confirm").querySelector("h2").textContent = drill ? "Start a disruption drill?" : "Start a new scenario?";
  if (
    !current() ||
    (current().done && !motion.active) ||
    frames.at(-1).tick === 0
  )
    return loadRun(false, drill);
  resumeAfterDialog = playing;
  motion.manual = false;
  playing = false;
  schedule();
  controls();
  el("confirm").returnValue = "cancel";
  el("confirm").showModal();
};
el("confirm").onclose = () => {
  if (el("confirm").returnValue === "start") loadRun(false, nextDrill);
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
