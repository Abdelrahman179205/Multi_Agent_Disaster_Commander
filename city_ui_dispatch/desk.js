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
  timer,
  lastError = "",
  zoom = 1,
  panel = "calls",
  focusCall = null,
  onlyDecisions = false;
const current = () => frames[index];
const viewport = el("viewport"),
  world = el("world");
let points = {},
  lastFrame,
  background,
  backgroundKey,
  vehicles = new Map();
function cityBlocks(ctx, w, h, seed) {
  let state = seed >>> 0;
  function random() {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  }
  ctx.fillStyle = "#f8f8f5";
  ctx.fillRect(0, 0, w, h);
  ctx.save();
  ctx.translate(w / 2, h / 2);
  ctx.rotate((random() - 0.5) * 0.46);
  const span = Math.hypot(w, h) / 2 + 120;
  for (let x = -span; x < span; x += 94) {
    for (let y = -span; y < span; y += 64) {
      const park = random() < 0.12;
      ctx.fillStyle = park ? "#c7dfbf" : "#e8e9e5";
      ctx.beginPath();
      ctx.roundRect(x, y, 89, 59, 5);
      ctx.fill();
      if (park) {
        ctx.fillStyle = "#b8d5b2";
        for (let k = 0; k < 9; k++) {
          ctx.beginPath();
          ctx.arc(
            x + 9 + random() * 69,
            y + 9 + random() * 39,
            4 + random() * 4,
            0,
            Math.PI * 2,
          );
          ctx.fill();
        }
      } else {
        ctx.fillStyle = "#dddfdb";
        for (let k = 0; k < 4; k++)
          for (let j = 0; j < 2; j++)
            if (random() > 0.14)
              ctx.fillRect(
                x + 6 + k * 20,
                y + 6 + j * 26,
                10 + random() * 8,
                11 + random() * 10,
              );
      }
    }
  }
  ctx.restore();
  const riverX = w * (0.25 + 0.5 * random());
  ctx.beginPath();
  ctx.moveTo(riverX, -50);
  ctx.bezierCurveTo(
    riverX + 180,
    h * 0.36,
    riverX - 170,
    h * 0.53,
    riverX + 30,
    h + 50,
  );
  for (const [color, width] of [
    ["#c1d9c4", 44],
    ["#add6e8", 34],
  ]) {
    ctx.lineWidth = width;
    ctx.strokeStyle = color;
    ctx.stroke();
  }
}
function path(ctx, nodes, color, width, dash = []) {
  if (!nodes || nodes.length < 2) return;
  ctx.beginPath();
  ctx.moveTo(...points[nodes[0]]);
  for (const n of nodes.slice(1)) ctx.lineTo(...points[n]);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.stroke();
  ctx.setLineDash([]);
}
function drawMap(s) {
  const w = world.clientWidth,
    h = world.clientHeight,
    ratio = window.devicePixelRatio || 1;
  const portrait = viewport.clientWidth < 650;
  const compact = w < 650;
  world.classList.toggle("compact", compact);
  const key = [s.seed, w, h, ratio, portrait].join("/");
  if (key !== backgroundKey) {
    backgroundKey = key;
    background = document.createElement("canvas");
    background.width = el("map").width = Math.round(w * ratio);
    background.height = el("map").height = Math.round(h * ratio);
    const bg = background.getContext("2d");
    bg.scale(ratio, ratio);
    cityBlocks(bg, w, h, s.seed);
    points = {};
    for (const [n, [x, y]] of Object.entries(s.points)) {
      const col = Math.round((x - 65) / 144),
        row = Math.round((y - 50) / 96);
      points[n] = portrait
        ? [(w * (row + 0.5)) / 4, (h * (4 - col + 0.5)) / 5]
        : [
            (w * (col + 0.5)) / 5 + (x - 65 - col * 144) * 0.45,
            (h * (row + 0.5)) / 4 + (y - 50 - row * 96) * 0.4,
          ];
    }
    bg.lineCap = "round";
    for (const [color, width] of [
      ["#c5cbc9", 14],
      ["#fffefa", 11],
      ["#deddd4", 1],
    ]) {
      for (const [a, b] of s.roads)
        path(bg, [a, b], color, width, width === 1 ? [5, 6] : []);
    }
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
      const x = (points[a][0] + points[b][0]) / 2,
        y = (points[a][1] + points[b][1]) / 2;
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
      path(ctx, u.route, u.phase ? "#236ae0" : "#d6492c", 5);
    }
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
      label = compact ? zone(id) : types[c.kind][0] + " · " + id.slice(-1);
      symbol = cleared(c) ? "Check" : types[c.kind][1];
    } else if (bed) {
      kind = bed.free ? "hospital" : "hospital full";
      label =
        "H" +
        Number(bed.id.slice(-2)) +
        " · " +
        (bed.free ? bed.free + " free" : bed.held ? "Held" : "Full");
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
    if (c) item.title = action(c, s);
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
      item.append(pin, element("span", "caption", label));
    } else item.textContent = label;
    labels.push(item);
  }
  el("locations").replaceChildren(...labels);
  const animate = lastFrame?.seed === s.seed && s.tick === lastFrame.tick + 1;
  if (!animate) {
    vehicles.clear();
    el("vehicles").replaceChildren();
  }
  // Dock idle vehicles in the roster. Only deployed vehicles occupy road space.
  const occupied = {};
  for (const u of fleet) {
    let marker = vehicles.get(u.id);
    if (!u.call) {
      marker?.remove();
      vehicles.delete(u.id);
      continue;
    }
    if (!marker) {
      marker = element(
        "div",
        "vehicle " +
          (u.phase ? "ambulance" : u.id.startsWith("TECH") ? "tech" : "engine"),
      );
      marker.append(
        icon(u.phase ? "Ambulance" : "Truck"),
        document.createTextNode(u.id[0] + Number(u.id.split("-")[1])),
      );
      el("vehicles").append(marker);
      vehicles.set(u.id, marker);
      const previous = animate && units(lastFrame).find((v) => v.id === u.id);
      if (previous) {
        marker.style.left = points[previous.node][0] + "px";
        marker.style.top = points[previous.node][1] + "px";
        marker.getBoundingClientRect();
      }
    }
    const [x, y] = points[u.node],
      slot = occupied[u.node] || 0;
    occupied[u.node] = slot + 1;
    const offsets = compact
      ? [
          [0, -28],
          [-25, 0],
          [25, 0],
          [0, 34],
          [-24, -28],
          [24, -28],
          [-24, 34],
          [24, 34],
        ]
      : [
          [-40, -20],
          [40, -20],
          [-45, 8],
          [45, 8],
          [0, -44],
          [-54, -47],
          [54, -47],
          [0, 61],
        ];
    const [dx, dy] = offsets[slot];
    const left = Math.max(
      compact ? 12 : 30,
      Math.min(w - (compact ? 12 : 30), x + dx),
    );
    const top = Math.max(14, Math.min(h - 14, y + dy));
    marker.style.left = left + "px";
    marker.style.top = top + "px";
    marker.style.setProperty("--angle", Math.atan2(y - top, x - left) + "rad");
    marker.style.setProperty("--length", Math.hypot(x - left, y - top) + "px");
    marker.setAttribute("aria-label", unit(u.id) + " · " + describe(u, s));
    marker.title = unit(u.id) + " · " + describe(u, s);
    marker.style.opacity = focusCall && focusCall !== u.call ? ".42" : "1";
  }
  lastFrame = s;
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
  if (current()) drawMap(current());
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
        element("small", "", c.id),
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
  for (const event of s.log.slice().reverse()) {
    const decision = event.actor === "Commander";
    if (onlyDecisions && !decision) continue;
    const li = element("li", decision ? "decision" : ""),
      head = element("div");
    head.append(
      element(
        "b",
        "",
        decision ? "AI Commander · " + s.model : readable(event.actor, s),
      ),
      element("small", "", "Step " + event.tick),
    );
    li.append(head, element("p", "", readable(event.text, s)));
    items.push(li);
  }
  if (!items.length)
    items.push(
      element(
        "li",
        "info",
        "Commander decisions will appear here as crews are assigned.",
      ),
    );
  log.replaceChildren(...items);
  if (playing) log.scrollTop = 0;
}
function controls() {
  const s = current(),
    latest = index === frames.length - 1,
    finished = s?.done && latest;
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
            : playing
              ? "Running"
              : s.tick
                ? "Paused"
                : "Ready";
  if (status.textContent !== text) status.textContent = text;
  status.className = playing ? "live" : lastError ? "wait" : "";
  el("new").disabled = busy;
  el("play").disabled = !s || (finished && !index);
  el("play").replaceChildren(
    icon(finished ? "RotateCcw" : playing ? "Pause" : "Play"),
    document.createTextNode(
      finished && !index
        ? "Complete"
        : finished
          ? "Replay"
          : playing
            ? "Pause"
            : !s || !s.tick
              ? "Start simulation"
              : "Resume",
    ),
  );
  el("prev").disabled = busy || index < 1;
  el("forward").disabled = busy || !s || finished;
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
  const s = current();
  controls();
  if (!s) return;
  if (!s.calls.some((c) => c.id === focusCall)) focusCall = null;
  const order = s.log.findLast((e) => e.actor === "Commander");
  el("decision").hidden = !order;
  el("reason").textContent = order ? readable(order.text, s) : "";
  el("decisionStep").textContent = order ? "Step " + order.tick : "";
  el("active").textContent = s.calls.filter(
    (c) => c.stage !== "Complete",
  ).length;
  el("deployed").textContent = units(s).filter((u) => u.call).length;
  el("count").textContent = s.delivered + " / " + s.reported;
  drawMap(s);
  renderDetails(s);
  renderLog(s);
}
function schedule() {
  clearTimeout(timer);
  const delay = Number(el("speed").value);
  world.style.setProperty("--motion", Math.round(delay * 0.75) + "ms");
  if (playing && !busy) timer = setTimeout(next, delay);
}
async function request(path, method = "POST") {
  const response = await fetch("/dispatch/" + path, {
    method,
    cache: "no-store",
  });
  if (!response.ok)
    throw Error(
      (await response.json().catch(() => ({}))).detail ||
        "Simulation request failed.",
    );
  return response.json();
}
async function loadRun(initial) {
  if (busy) return;
  playing = false;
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
async function next() {
  clearTimeout(timer);
  if (busy || !current()) return;
  if (index < frames.length - 1) {
    index++;
    if (current().done) playing = false;
    render();
    schedule();
    return;
  }
  if (current().done) {
    playing = false;
    controls();
    return;
  }
  busy = true;
  lastError = "";
  controls();
  try {
    const s = await request(
      "runs/" + current().seed + "/steps/" + current().tick,
    );
    frames.push(s);
    index++;
    if (s.done || s.model_error) playing = false;
    if (s.model_error)
      lastError = s.model_error + " Resume after reconnecting.";
  } catch (e) {
    playing = false;
    lastError = e.message;
  } finally {
    busy = false;
    render();
    schedule();
  }
}
function review(i) {
  playing = false;
  lastError = "";
  index = i;
  render();
  schedule();
}
el("timeline").oninput = (e) => review(Number(e.target.value));
el("prev").onclick = () => review(index - 1);
el("forward").onclick = () => {
  playing = false;
  next();
};
el("play").onclick = () => {
  if (current().done) {
    index = 0;
    render();
  }
  playing = !playing;
  lastError = "";
  controls();
  schedule();
  if (playing && !busy) next();
};
let resumeAfterDialog = false;
el("new").onclick = () => {
  if (!current() || current().done || frames.at(-1).tick === 0)
    return loadRun(false);
  resumeAfterDialog = playing;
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
        renderDetails(current());
        drawMap(current());
      }
    }),
);
el("filter").onclick = () => {
  onlyDecisions = !onlyDecisions;
  el("filter").setAttribute("aria-pressed", String(onlyDecisions));
  if (current()) renderLog(current());
};
new ResizeObserver(() => setZoom(zoom)).observe(viewport);
loadRun(true);
