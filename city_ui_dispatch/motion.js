"use strict";
// All units share one clock. No server request can overtake an unfinished step.
const motion = {
  active: false,
  manual: false,
  part: 0,
  fraction: 1,
  last: 0,
  raf: 0,
  groups: [],
  sprites: [],
  shown: null,
};
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const eventNames = {
  report: "Incident reported",
  review: "Assignment reviewed",
  plan: "Transport plan",
  dispatch: "Crew dispatched",
  travel: "On the road",
  approach: "Rescue approach",
  arrival: "Crew arrived",
  mitigate: "Making the scene safe",
  spill: "Containing petrol spill",
  clear: "Scene safe",
  depart: "Departing",
  arrive_at_pickup: "At pickup",
  arrive_at_hospital: "At hospital",
  load: "Patient on board",
  extract: "Helping patient to safety",
  extracted: "Ready to move",
  admit: "Patient admitted",
  closure: "Road closed",
  priority: "Patient priority",
  reserve: "Bed reserved",
  waiting: "Waiting",
  complete: "Incident closed",
  assess: "Plan written",
  replan: "Plan revised",
  disruption: "The situation changed",
  reroute: "New route",
  handoff: "Team replaced",
  transfer: "Patient moved",
  restored: "Back in service",
  reflect: "Review",
  escalate: "Operator needed",
};
function groupActions(s) {
  const actions = s.log.filter((e) => e.tick === s.tick);
  const orders = [],
    movement = [],
    work = [];
  for (const e of actions) {
    if (["report", "review", "dispatch", "closure", "assess", "replan", "disruption", "reroute", "handoff", "restored", "escalate"].includes(e.kind))
      orders.push(e);
    else if (e.origin) movement.push(e);
    else work.push(e);
  }
  // Keep concurrent travel together. Separate actions that would cover the same place.
  function batches(events) {
    const groups = [];
    for (const e of events) {
      let group = groups.at(-1);
      if (
        !group ||
        group.length >= 3 ||
        ["admit", "reserve", "complete"].includes(e.kind) ||
        ["admit", "reserve", "complete"].includes(group[0].kind) ||
        group.some((v) => v.node === e.node) ||
        e.actor === "Commander" ||
        group[0].actor === "Commander"
      ) {
        group = [];
        groups.push(group);
      }
      group.push(e);
    }
    return groups;
  }
  return [
    ...batches(orders),
    ...(movement.length ? [movement] : []),
    ...batches(work),
  ];
}
function stopMotion() {
  cancelAnimationFrame(motion.raf);
  motion.raf = 0;
  motion.last = 0;
  motion.active = false;
  motion.manual = false;
}
function resetMotion(animate) {
  stopMotion();
  const s = current();
  motion.groups = groupActions(s);
  motion.active = animate && motion.groups.length > 0;
  motion.manual = motion.active && !playing;
  motion.part = motion.active ? 0 : Math.max(0, motion.groups.length - 1);
  motion.fraction = motion.active ? 0 : 1;
  motion.shown = null;
}
// The server commits a full step atomically. Undo actions still waiting to
// play on a temporary view, never on the ledger or the stored replay frames.
function displayFrame() {
  const s = current();
  if (!s || !motion.active || motion.part === motion.groups.length - 1) return s;
  const pending = motion.groups.slice(motion.part + 1).flat();
  const future = new Set(pending);
  const log = s.log.filter((e) => !future.has(e));
  const hospitals = s.hospitals.map((h) => ({ ...h }));
  const calls = s.calls.map((c) => ({ ...c }));
  const ambulances = s.ambulances.slice();
  let delivered = s.delivered;
  const old = frames[index - 1];
  for (const e of pending.reverse()) {
    const call = calls.find((c) => c.id === e.call) || calls[0];
    if (e.kind === "complete") call.stage = "Scene cleared";
    if (e.kind !== "reserve" && e.kind !== "admit") continue;
    const h = hospitals.find((bed) => "LOCATION-" + bed.id === e.node);
    const i = ambulances.findIndex((a) => a.id === (e.vehicle || e.actor));
    if (i >= 0 && old) ambulances[i] = old.ambulances[i];
    if (e.kind === "reserve") {
      h.free++;
      h.held--;
    } else {
      h.held++;
      h.occupied--;
      delivered--;
      call.delivered--;
    }
    h.label = h.free ? "AVAILABLE" : h.held ? "NO FREE BEDS" : "FULL";
  }
  return { ...s, log, hospitals, calls, delivered, ambulances, done: false };
}
function fleetStops(s, compact) {
  const stops = new Map(),
    counts = {};
  if (!s) return stops;
  const offsets = compact
    ? [
        [0, -25],
        [-26, 0],
        [26, 0],
        [-26, -24],
        [26, -24],
        [-25, 24],
        [25, 24],
        [0, 35],
      ]
    : [
        [-42, -16],
        [42, -16],
        [-47, 12],
        [47, 12],
        [0, -42],
        [-52, -44],
        [52, -44],
        [0, 49],
      ];
  for (const u of units(s)) {
    if (!u.call) continue;
    const slot = counts[u.node] || 0;
    counts[u.node] = slot + 1;
    const [dx, dy] = offsets[slot],
      [x, y] = points[u.node];
    const pad = compact ? 16 : 25;
    stops.set(u.id, [
      Math.max(pad, Math.min(world.clientWidth - pad, x + dx)),
      Math.max(17, Math.min(world.clientHeight - 18, y + dy)),
    ]);
  }
  return stops;
}
function positionFleet(s) {
  const compact = world.classList.contains("compact");
  const old = frames[index - 1],
    previous = fleetStops(old, compact),
    stops = fleetStops(s, compact);
  const travel = motion.groups.findIndex((group) =>
    group.some((e) => e.kind === "travel" || e.kind === "approach"),
  );
  const moves = new Map((motion.groups[travel] || []).map((e) => [e.actor, e]));
  const fleet = units(s);
  const sprites = [];
  const startSlots = new Map();
  for (const u of fleet) {
    const origin = moves.get(u.id)?.origin;
    if (!origin) continue;
    if (!startSlots.has(origin)) startSlots.set(origin, []);
    startSlots.get(origin).push(u.id);
  }
  for (const u of fleet) {
    if (!u.call) continue;
    const marker = element(
      "div",
      "vehicle " +
        (u.phase ? "ambulance" : u.id.startsWith("TECH") ? "tech" : "engine"),
    );
    const body = element("div", "truck");
    body.append(element("i", "beacon"), element("i", "roof"));
    marker.append(
      body,
      element("b", "unitCode", u.id[0] + Number(u.id.split("-")[1])),
    );
    marker.title = unit(u.id) + " · " + describe(u, s);
    marker.setAttribute("aria-label", marker.title);
    marker.style.opacity = focusCall && focusCall !== u.call ? ".36" : "1";
    const move = moves.get(u.id);
    const end = stops.get(u.id);
    const start = previous.get(u.id) || points[move?.origin] || end;
    const peers = startSlots.get(move?.origin) || [];
    const delay =
      peers.length > 1 ? (0.42 * peers.indexOf(u.id)) / (peers.length - 1) : 0;
    sprites.push({ marker, body, move, start, end, travel, delay });
  }
  motion.sprites = sprites;
  el("vehicles").replaceChildren(...sprites.map((v) => v.marker));
  showActions(true);
  paintMotion();
}
function showActions(force = false) {
  if (!force && motion.shown === motion.part) return;
  motion.shown = motion.part;
  const s = displayFrame(),
    group = motion.groups[motion.part] || [];
  const rows = [],
    cues = [],
    used = new Set();
  motion.trails = [];
  const driving = group.some(
    (e) => e.kind === "travel" || e.kind === "approach",
  );
  el("beat").textContent =
    s.done && !motion.active
      ? "Response complete"
      : driving
        ? "Units in motion"
        : group.length === 1
          ? eventNames[group[0].kind]
          : "Current actions";
  el("progress").textContent =
    motion.groups.length > 1
      ? "Action group " + (motion.part + 1) + " / " + motion.groups.length
      : "Step " + s.tick;
  el("repeat").disabled = busy || !motion.groups.length;
  for (const e of group) {
    const row = element("p", "actionRow");
    const actor = readable(e.actor, s);
    const text = readable(e.text, s);
    const destination = driving ? readable(e.node, s) + " · " + e.minutes + " min" : "";
    row.title = actor + " · " + text;
    row.append(
      element("b", "", actor + "  "),
      document.createTextNode(driving ? " → " + destination : text),
    );
    rows.push(row);
    if (e.kind === "approach") {
      const trail = element("div", "approachTrail");
      trail.append(icon("ChevronRight"));
      motion.trails.push({ trail, e });
      cues.push(trail);
    }
    if (used.has(e.node) || !points[e.node]) continue;
    used.add(e.node);
    const wreck = s.calls.find((c) => c.road && c.zone === e.node);
    const [x, y] = e.kind === "closure" ? street(e.origin, e.node, 0.5)
      : wreck && ["report", "mitigate", "spill"].includes(e.kind)
        ? street(...wreck.road, 0.5) : points[e.node];
    const cue = element("div", "cue " + e.kind);
    if (wreck && e.kind === "closure" && !reduceMotion.matches)
      cue.classList.add("ignition");
    cue.style.left = x + "px";
    cue.style.top = y + "px";
    const label = element(
      "span",
      "",
      e.kind === "mitigate"
        ? types[s.calls.find((c) => c.zone === e.node).kind][2]
        : eventNames[e.kind],
    );
    cue.append(label);
    const sign = {
      load: "BedDouble",
      admit: "HeartPulse",
      reserve: "BedDouble",
      extract: "Users",
      extracted: "ShieldCheck",
      complete: "CircleCheck",
      clear: "ShieldCheck",
      priority: "Users",
      plan: "Route",
      dispatch: "Radio",
      review: "Route",
      depart: "Ambulance",
      arrival: "MapPin",
      arrive_at_pickup: "Users",
      arrive_at_hospital: "Hospital",
      waiting: "Clock3",
      closure: "TriangleAlert",
      spill: "ShieldCheck",
      report: "Siren",
      assess: "Route",
      replan: "Route",
      disruption: "TriangleAlert",
      reroute: "Route",
      handoff: "Users",
      transfer: "HeartPulse",
      restored: "CircleCheck",
      escalate: "TriangleAlert",
    };
    if (e.kind === "mitigate") {
      const hazard = s.calls.find((c) => c.zone === e.node).kind;
      cue.classList.add(hazard);
      label.prepend(icon(types[hazard][1]));
      if (hazard === "fire" || hazard === "tanker_explosion") {
        const spray = element("i", "spray");
        for (let j = 0; j < 12; j++) spray.append(element("i"));
        cue.append(spray);
      }
    } else if (sign[e.kind]) label.prepend(icon(sign[e.kind]));
    if (["admit", "load", "extracted", "extract", "reserve"].includes(e.kind)) {
      const transfer = element("i", "transfer");
      transfer.append(icon(e.kind === "reserve" ? "BedDouble" : "HeartPulse"));
      cue.append(transfer);
    }
    cue.classList.toggle("below", y < 66);
    cue.classList.toggle("leftEdge", x < 95);
    cue.classList.toggle("rightEdge", x > world.clientWidth - 95);
    cues.push(cue);
  }
  if (!rows.length)
    rows.push(
      element(
        "p",
        "actionRow",
        s.done
          ? "All reported patients have been admitted."
          : "Waiting for a response assignment.",
      ),
    );
  el("actions").classList.toggle("movingList", driving);
  el("actions").replaceChildren(...rows);
  el("actions").scrollTop = 0;
  el("cues").replaceChildren(...cues);
  motion.droplets = reduceMotion.matches
    ? null
    : el("cues").querySelectorAll(".spray i");
}
function paintMotion() {
  const t = motion.fraction;
  for (const { trail, e } of motion.trails) {
    const [x, y] = street(e.origin, e.node, t),
      [nx, ny] = street(e.origin, e.node, t + 0.01);
    trail.style.transform =
      "translate(" +
      x +
      "px," +
      y +
      "px) rotate(" +
      Math.atan2(ny - y, nx - x) +
      "rad)";
    trail.hidden = reduceMotion.matches || t === 1;
  }
  for (const sprite of motion.sprites) {
    const { marker, body, start, end, move, travel } = sprite;
    const local = Math.max(0, (t - sprite.delay) / (1 - sprite.delay));
    const p = reduceMotion.matches
      ? 1
      : motion.part < travel
        ? 0
        : motion.part > travel
          ? 1
          : local;
    let x = end[0],
      y = end[1],
      angle = 0;
    if (move && p < 1) {
      const [a, b] = street(move.origin, move.node, p);
      const [nx, ny] = street(move.origin, move.node, p + 0.001);
      const from = points[move.origin],
        to = points[move.node];
      const departure = Math.max(0, 1 - p * 5) ** 2,
        arrival = Math.max(0, 5 * p - 4) ** 2;
      x = a + (start[0] - from[0]) * departure + (end[0] - to[0]) * arrival;
      y = b + (start[1] - from[1]) * departure + (end[1] - to[1]) * arrival;
      angle = Math.atan2(ny - b, nx - a) * Math.min(1, p * 7, (1 - p) * 7);
    }
    marker.style.transform = "translate3d(" + x + "px," + y + "px,0)";
    marker.classList.toggle("nearTop", y < 32);
    body.style.transform = "rotate(" + angle + "rad)";
  }
  const spray = motion.droplets;
  if (spray)
    for (let j = 0; j < spray.length; j++) {
      const f = (t * 1.8 + j / 12) % 1;
      spray[j].style.transform =
        "translate(" +
        (-42 + f * 44) +
        "px," +
        (-16 - Math.sin(f * Math.PI) * 15 + f * (11 + (j % 5))) +
        "px)";
    }
  el("cues").style.setProperty(
    "--progress",
    String(reduceMotion.matches ? 1 : t),
  );
  el("decision").style.setProperty("--progress", String(t));
}
function frame(now) {
  motion.raf = 0;
  if (!motion.active || (!playing && !motion.manual)) return;
  const elapsed = motion.last
    ? Math.max(0, Math.min(now - motion.last, 90))
    : 0;
  motion.last = now;
  const group = motion.groups[motion.part];
  const travel = group.some((e) => ["travel", "approach"].includes(e.kind));
  const duration =
    Number(el("speed").value) *
    (travel ? 1.12 : group[0].actor === "Commander" ? 1.2 : 0.78);
  motion.fraction = Math.min(1, motion.fraction + elapsed / duration);
  paintMotion();
  if (motion.fraction === 1) {
    if (motion.part + 1 < motion.groups.length) {
      motion.part++;
      motion.fraction = 0;
      render();
    } else {
      stopMotion();
      if (current().done) {
        playing = false;
        el("beat").textContent = "Response complete";
      }
      controls();
      if (playing) next();
      return;
    }
  }
  motion.raf = requestAnimationFrame(frame);
}
function schedule() {
  cancelAnimationFrame(motion.raf);
  motion.raf = 0;
  motion.last = 0;
  if (busy || document.hidden) return;
  if (motion.active && (playing || motion.manual))
    motion.raf = requestAnimationFrame(frame);
  else if (playing && !motion.active)
    queueMicrotask(() => {
      if (playing && !motion.active && !busy) next();
    });
}
document.addEventListener("visibilitychange", schedule);
document.addEventListener("DOMContentLoaded", () => {
  el("repeat").onclick = () => {
    if (busy || !current()) return;
    playing = false;
    resetMotion(true);
    render();
    schedule();
  };
});
