const pptxgen = require("pptxgenjs");
const { applyTheme } = { applyTheme: async () => {} } /* theme colors were applied when this deck was built */;

const THEME = {
  name: "Disaster Commander",
  headFontFace: "Cambria",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1B2430", lt1: "FFFFFF", dk2: "26364A", lt2: "EEF1F5",
    accent1: "D7263D", accent2: "F29E4C", accent3: "2A9D8F", accent4: "5B6B7F",
    accent5: "8FA3B8", accent6: "3C4F66", hlink: "2A9D8F", folHlink: "5B6B7F",
  },
};
const HEX = THEME.colors;
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Multi-Agent Disaster Commander";
pres.author = "Team 3";
const C = pres.SchemeColor;
const W = 13.333;

pres.defineSlideMaster({
  title: "TITLE_DARK",
  background: { color: C.text1 },
  objects: [],
  placeholders: undefined,
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  margin: [0.5, 0.6, 0.6, 0.6],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.35, w: 12.1, h: 0.9,
      fontSize: 32, bold: true, color: C.text1, valign: "middle", margin: 0 }, text: "" } },
    { text: { text: "Team 3 · SWE412 Designing Intelligent Agents", options: {
      x: 0.6, y: 7.0, w: 8, h: 0.3, fontSize: 10, color: C.accent4, margin: 0 } } },
  ],
  slideNumber: { x: 12.3, y: 7.0, w: 0.5, h: 0.3, fontSize: 10, color: C.accent4, align: "right" },
});

let n = 0;
const content = (section, title) => {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  return s;
};
const tb = (s, text, o) => s.addText(text, { isTextBox: true, margin: 0, valign: "top", ...o, objectName: o.objectName || `t${n++}` });
const card = (s, x, y, w, h, fill) => s.addShape(pres.shapes.ROUNDED_RECTANGLE, {
  x, y, w, h, rectRadius: 0.08, fill: { color: fill || C.background2 }, line: { type: "none" }, objectName: `c${n++}` });
const dot = (s, x, y, d, fill, label, fs) => {
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { type: "none" }, objectName: `d${n++}` });
  if (label) tb(s, label, { x, y, w: d, h: d, align: "center", valign: "middle", fontSize: fs || 16, bold: true, color: C.background1 });
};

// 1 Title ------------------------------------------------------------
pres.addSection({ title: "Opening" });
let s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Opening" });
dot(s, 0.8, 0.9, 0.5, C.accent1);
dot(s, 1.45, 0.9, 0.5, C.accent2);
dot(s, 2.1, 0.9, 0.5, C.accent3);
tb(s, "Multi-Agent Disaster Commander", { x: 0.8, y: 1.9, w: 11.5, h: 1.2, fontSize: 48, bold: true, color: C.background1, fontFace: "Cambria" });
tb(s, "An LLM that plans before it acts, agents that negotiate every booking, and a plan that repairs itself while the disaster changes",
  { x: 0.8, y: 3.2, w: 10.5, h: 1.0, fontSize: 20, color: "CADCFC" });
tb(s, "Team 3 · SWE412 Designing Intelligent Agents · Fall 2026 · Prof. Walaa Hassan Elashmawi",
  { x: 0.8, y: 5.4, w: 11, h: 0.4, fontSize: 14, color: "A9B6C6" });
tb(s, "Abdulrahman Sherif Ellithy · Yousef Mohamed Abdelmonem · Mohamed Negm Eldin · Ahmed Elsayed · Mahmoud Ali",
  { x: 0.8, y: 5.85, w: 11.5, h: 0.4, fontSize: 14, color: "A9B6C6" });
s.addNotes("Opening. One line: a building collapses, and our system decides who goes where, explains why, and fixes its own plan when the situation changes.");

// 2 What was asked -----------------------------------------------------
pres.addSection({ title: "What changed" });
s = content("What changed", "You asked for three things last time");
const asks = [
  ["1", C.accent1, "Use an LLM", "qwen2.5 runs locally through Ollama. It writes the plan and chooses between the safe offers. No internet, no API key."],
  ["2", C.accent2, "Reason and plan first", "Before any unit moves, the model returns an assessment, reasoning, risks, patient order, steps, a backup hospital and what to do if it fails."],
  ["3", C.accent3, "Become dynamic", "Roads close, beds disappear, ambulances break and agents go silent during the run. The Commander repairs only the part that broke."],
];
asks.forEach(([num, col, head, body], i) => {
  const x = 0.6 + i * 4.1;
  card(s, x, 1.6, 3.8, 3.9);
  dot(s, x + 0.35, 1.95, 0.7, col, num, 22);
  tb(s, head, { x: x + 0.35, y: 2.9, w: 3.1, h: 0.6, fontSize: 22, bold: true, color: C.text1, fontFace: "Cambria" });
  tb(s, body, { x: x + 0.35, y: 3.6, w: 3.1, h: 2.4, fontSize: 15, color: C.text2 });
});
s.addNotes("These are the three requests from the last discussion. Each one is visible on the dispatch page: the Plan tab, the reasoning in 'Why this decision', and the 'Change the situation' menu.");

// 3 Agents --------------------------------------------------------------
pres.addSection({ title: "Design" });
s = content("Design", "Six kinds of agents, each with the right to refuse");
const agents = [
  ["CMD", C.text1, "Commander", "CMD-01 · Abdulrahman", "Utility-based + LLM layer. Decides which bundle to accept, when to repair, when to ask the operator"],
  ["MIT", C.accent1, "Incident & Mitigation", "MIT-01 · Ahmed", "Hazard state, safe zones, entry route. Refuses entry while unsafe"],
  ["RES", C.accent2, "Rescue", "RES-01…06 · Mohamed Negm", "Extraction progress. Refuses when the scene is unsafe or the team is busy"],
  ["AMB", C.accent3, "Emergency Vehicle", "AMB-01…04 · Mahmoud", "Position, phase, custody. Accepts redirects; refuses when out of service"],
  ["ROAD", C.accent4, "Road & Traffic", "ROAD-01 · Mahmoud", "Road graph and closures. Offers only drivable routes"],
  ["HOSP", C.accent6, "Hospital", "HOSP-01…05 · Yousef", "Beds by priority, reservations, surge bed on a second round"],
];
agents.forEach(([code, col, name, who, body], i) => {
  const x = 0.6 + (i % 3) * 4.1, y = 1.55 + Math.floor(i / 3) * 2.65;
  card(s, x, y, 3.8, 2.4);
  dot(s, x + 0.3, y + 0.3, 0.8, col, code, code.length > 3 ? 12 : 14);
  tb(s, name, { x: x + 1.3, y: y + 0.3, w: 2.35, h: 0.45, fontSize: 17, bold: true, color: C.text1 });
  tb(s, who, { x: x + 1.3, y: y + 0.75, w: 2.35, h: 0.35, fontSize: 12, color: C.accent4 });
  tb(s, body, { x: x + 0.3, y: y + 1.25, w: 3.25, h: 1.05, fontSize: 13, color: C.text2 });
});
s.addNotes("Lecture 2 agent types: the Commander is utility-based (utility = 1 / (1 + total minutes)) with a deliberative LLM on top. The local agents are model-based agents with goals: each keeps its own state and ledger and answers by rules, so the model can never invent a bed or a road. Crews ENGINE and TECH are resources, not agents.");

// 4 Negotiation vs communication ---------------------------------------------
s = content("Design", "Negotiation or communication? Both, in layers");
card(s, 0.6, 1.55, 4.0, 4.9);
tb(s, "Communication", { x: 0.9, y: 1.8, w: 3.4, h: 0.5, fontSize: 22, bold: true, color: C.accent3, fontFace: "Cambria" });
tb(s, [
  { text: "FIPA-style messages between agents", options: { bullet: true, breakLine: true } },
  { text: "inform, request_for_proposals, propose, accept, refuse, failure, status_update", options: { bullet: true, breakLine: true } },
  { text: "Every message carries the case ID and one conversation ID per patient", options: { bullet: true } },
], { x: 0.9, y: 2.45, w: 3.4, h: 3.8, fontSize: 15, color: C.text2, paraSpaceAfter: 8 });
tb(s, "Negotiation: Contract Net, multi-stage", { x: 5.0, y: 1.55, w: 7.7, h: 0.5, fontSize: 22, bold: true, color: C.accent1, fontFace: "Cambria" });
const steps = [
  ["Call for proposals", "to every rescue team, ambulance, road agent and hospital at once"],
  ["Propose or refuse", "each agent answers from its own state, with a reason"],
  ["Filter, rank, choose", "constraints remove unsafe and full offers; the LLM picks among the rest"],
  ["Accept all four or none", "hospital, rescue, ambulance, route; rollback if one refuses"],
  ["Round 2: counter-offer", "no normal bed for a critical patient → ask for a surge bed"],
];
steps.forEach(([h, b], i) => {
  const y = 2.2 + i * 0.86;
  dot(s, 5.0, y, 0.55, i === 4 ? C.accent1 : C.text2, String(i + 1), 15);
  tb(s, h, { x: 5.8, y: y - 0.02, w: 6.9, h: 0.35, fontSize: 16, bold: true, color: C.text1 });
  tb(s, b, { x: 5.8, y: y + 0.32, w: 6.9, h: 0.35, fontSize: 14, color: C.text2 });
});
s.addNotes("Answer to the professor's question. Communication is the channel: the message format and the protocol. Negotiation is what happens over it: Contract Net (Lecture 4). It is multi-stage because of the second round: the hospital makes a concession (a surge bed) for critical and high patients only. Coordination is the result: no double bookings.");

// 5 Agentic loop ------------------------------------------------------
s = content("Design", "The Commander plans before anything moves");
const loop = [
  ["Observe", "Agent reports: hazards, triage, units, beds, roads", C.accent4],
  ["Plan", "LLM writes assessment, reasoning, risks, order, steps, backup", C.accent1],
  ["Guard", "Guardrails fix only broken fields and mark them", C.accent2],
  ["Act", "Negotiate and commit full bundles with the agents", C.accent3],
  ["Reflect", "Memory of the last three runs goes into the next prompt", C.text2],
];
loop.forEach(([h, b, col], i) => {
  const x = 0.6 + i * 2.5;
  card(s, x, 1.7, 2.25, 2.8);
  dot(s, x + 0.25, 1.95, 0.6, col, String(i + 1), 16);
  tb(s, h, { x: x + 0.25, y: 2.7, w: 1.8, h: 0.45, fontSize: 19, bold: true, color: C.text1 });
  tb(s, b, { x: x + 0.25, y: 3.2, w: 1.85, h: 1.25, fontSize: 13, color: C.text2 });
  if (i < 4) s.addShape(pres.shapes.RIGHT_ARROW, { x: x + 2.27, y: 2.95, w: 0.2, h: 0.3, fill: { color: C.accent5 }, line: { type: "none" }, objectName: `a${n++}` });
});
card(s, 0.6, 4.85, 12.1, 1.75, C.background2);
tb(s, [
  { text: "Model: ", options: { bold: true, color: C.text1 } },
  { text: "qwen2.5 via Ollama, the largest installed (1.5b on 8 GB laptops). Temperature 0.2, JSON schema with reasoning before the choice.", options: { breakLine: true } },
  { text: "If the LLM fails: ", options: { bold: true, color: C.text1 } },
  { text: "an invalid choice twice, or Ollama offline → the rule planner decides and the page says \"Decided by: rules\". The run never stops.", options: { breakLine: true } },
  { text: "It can never: ", options: { bold: true, color: C.accent1 } },
  { text: "create an option. It only picks from offers that the agents made and the constraints allowed." },
], { x: 0.9, y: 5.0, w: 11.5, h: 1.5, fontSize: 15, color: C.text2, paraSpaceAfter: 4 });
s.addNotes("This is the agentic loop from Lecture 2: observe, plan, act, reflect, with guardrails and schema enforcement. Show the Plan tab live: corrected fields are marked.");

// 6 Sequential or parallel ----------------------------------------------
s = content("Design", "Sequential or parallel?");
const sp = [
  ["Parallel", C.accent3, "Every rescue team, ambulance and crew is its own process on one SimPy clock in minutes. Two ambulances drive at the same time."],
  ["Concurrent", C.accent2, "Calls for proposals go to all agents at once; the Commander waits for replies or the reply limit."],
  ["Serialized", C.accent1, "Commitment decisions take a lock: one bundle at a time, so two patients are never promised the same bed."],
];
sp.forEach(([h, col, b], i) => {
  const y = 1.6 + i * 1.6;
  card(s, 0.6, y, 7.4, 1.4);
  dot(s, 0.85, y + 0.35, 0.7, col);
  tb(s, h, { x: 1.8, y: y + 0.2, w: 6, h: 0.4, fontSize: 19, bold: true, color: C.text1 });
  tb(s, b, { x: 1.8, y: y + 0.6, w: 6, h: 0.75, fontSize: 14, color: C.text2 });
});
card(s, 8.4, 1.6, 4.3, 4.6, C.text1);
tb(s, "Environment (Lecture 1)", { x: 8.7, y: 1.85, w: 3.8, h: 0.4, fontSize: 17, bold: true, color: C.background1 });
tb(s, [
  { text: "Partially observable", options: { bullet: true, breakLine: true } },
  { text: "Stochastic, from the seed", options: { bullet: true, breakLine: true } },
  { text: "Sequential decisions", options: { bullet: true, breakLine: true } },
  { text: "Dynamic: changes while deciding", options: { bullet: true, breakLine: true } },
  { text: "Discrete road graph", options: { bullet: true, breakLine: true } },
  { text: "Cooperative multi-agent", options: { bullet: true } },
], { x: 8.7, y: 2.4, w: 3.8, h: 3.6, fontSize: 15, color: "DCE3EC", paraSpaceAfter: 6 });
s.addNotes("Units act in parallel, proposals are collected concurrently, and commitments are serialized on purpose: parallel decisions on shared beds cause double booking. One process and a simulated clock make every run reproducible from its seed.");

// 7 Worked example ------------------------------------------------------
pres.addSection({ title: "Dynamic" });
s = content("Dynamic", "A road closes after the booking, then the hospital fills");
const tl = [
  ["26", "Booked", "HOSP-03, RES-01, AMB-01 and a route, all four accepted", C.accent3],
  ["32", "Road closes", "New route from where the ambulance is. Bed, rescue, ambulance kept", C.accent2],
  ["35", "HOSP-03 full", "Same conversation: new offers, HOSP-05 booked first, AMB-01 redirected, old bed released", C.accent1],
  ["58", "Handover", "Patient handed over at HOSP-05", C.text2],
];
s.addShape(pres.shapes.LINE, { x: 0.9, y: 2.35, w: 11.5, h: 0, line: { color: C.accent5, width: 2 }, objectName: "tl" });
tl.forEach(([m, h, b, col], i) => {
  const x = 0.6 + i * 3.1;
  dot(s, x + 0.1, 1.85, 1.0, col, m, 20);
  tb(s, "min " + m, { x: x + 1.25, y: 2.05, w: 1.5, h: 0.35, fontSize: 12, color: C.accent4 });
  tb(s, h, { x: x, y: 3.1, w: 2.8, h: 0.45, fontSize: 18, bold: true, color: C.text1 });
  tb(s, b, { x: x, y: 3.6, w: 2.8, h: 1.3, fontSize: 14, color: C.text2 });
});
const stats = [["0 min", "simulated time to a new plan"], ["13 ms", "computing time"], ["2 of 4", "commitments replaced"]];
stats.forEach(([v, l], i) => {
  const x = 0.6 + i * 4.1;
  card(s, x, 5.15, 3.8, 1.5);
  tb(s, v, { x: x + 0.3, y: 5.25, w: 3.2, h: 0.75, fontSize: 36, bold: true, color: C.accent1, fontFace: "Cambria" });
  tb(s, l, { x: x + 0.3, y: 6.0, w: 3.2, h: 0.4, fontSize: 14, color: C.text2 });
});
s.addNotes("Seed 43001, patient PAT-001, from evaluation/results/dispatch/example.json. The criteria ask exactly this: close a road after a bed reservation, then remove capacity. Kept: rescue and vehicle. Replaced: hospital and route. The new bed is booked before the old is released, so the patient is never without a bed. Over all 90 incidents: 284 commitments replaced and 360 kept; 95th percentile 15.1 ms to a new plan.");

// 8 Core accuracy chart -------------------------------------------------
pres.addSection({ title: "Results" });
s = content("Results", "Same speed as nearest-ambulance, with zero violations");
s.addChart(pres.charts.BAR, [{ name: "Violations executed", labels: ["Commander (revised)", "Nearest, waits for safety", "Nearest ambulance"], values: [0, 173, 770] }], {
  x: 0.6, y: 1.5, w: 6.3, h: 4.9, barDir: "bar", chartColors: [HEX.accent1],
  showTitle: true, title: "Violations actually executed (90 incidents)", titleFontSize: 14, titleColor: HEX.dk1, titleFontFace: "+mn-lt",
  showValue: true, dataLabelPosition: "outEnd", dataLabelFontSize: 13, dataLabelColor: HEX.dk1, dataLabelFontFace: "+mn-lt",
  catAxisLabelColor: HEX.accent4, catAxisLabelFontSize: 12, catAxisLabelFontFace: "+mn-lt", valAxisHidden: true,
  valGridLine: { style: "none" }, catGridLine: { style: "none" }, showLegend: false, catAxisOrientation: "maxMin",
  objectName: "violations",
});
const acc = [["351 / 351", "handovers, 0 unresolved"], ["60 min", "median report → handover (nearest + safety: 61)"], ["65", "patients the earlier rules left open"]];
acc.forEach(([v, l], i) => {
  const y = 1.55 + i * 1.65;
  card(s, 7.3, y, 5.4, 1.45);
  tb(s, v, { x: 7.6, y: y + 0.12, w: 4.8, h: 0.7, fontSize: 32, bold: true, color: i === 2 ? C.accent2 : C.accent3, fontFace: "Cambria" });
  tb(s, l, { x: 7.6, y: y + 0.85, w: 4.8, h: 0.45, fontSize: 14, color: C.text2 });
});
tb(s, "Unseen seeds 40001–40090, 351 patients per policy. Source: evaluation/results/dispatch/summary.json", { x: 0.6, y: 6.5, w: 12, h: 0.3, fontSize: 10, color: C.accent4 });
s.addNotes("Plain nearest dispatch is faster (38 min) because it drives into 651 unsafe scenes and arrives 119 times at hospitals with no bed. Waiting for safety removes most unsafe entries, but 150 arrivals without a bed remain. Rejections (461 safety, 137 capacity) are refusals before anything moved; violations are what really happened, checked against ground truth.");

// 9 Ablation chart -------------------------------------------------------
s = content("Results", "What each change adds, on the same seeds");
s.addChart(pres.charts.BAR, [{ name: "Median minutes", labels: ["Revised", "No staging", "No total-time ranking", "Full replan", "Earlier rules"], values: [60, 68, 65, 61, 70] }], {
  x: 0.6, y: 1.5, w: 7.0, h: 4.9, barDir: "col", chartColors: [HEX.accent3, HEX.accent5, HEX.accent5, HEX.accent5, HEX.accent2],
  showTitle: true, title: "Median minutes from report to handover", titleFontSize: 14, titleColor: HEX.dk1, titleFontFace: "+mn-lt",
  showValue: true, dataLabelPosition: "outEnd", dataLabelFontSize: 13, dataLabelColor: HEX.dk1, dataLabelFontFace: "+mn-lt",
  catAxisLabelColor: HEX.accent4, catAxisLabelFontSize: 11, catAxisLabelFontFace: "+mn-lt", valAxisHidden: true, valAxisMinVal: 0,
  valGridLine: { style: "none" }, catGridLine: { style: "none" }, showLegend: false, objectName: "ablation",
});
const abl = [
  ["Recovery", "resolves the 65 patients left open when a hospital lost its beds"],
  ["Staging", "−7 min median; faster in 83 of 90 incidents"],
  ["Total-time ranking", "−2 min median; faster in 51 of 90"],
  ["Partial repair", "keeps 144 more commitments than a full replan"],
];
abl.forEach(([h, b], i) => {
  const y = 1.6 + i * 1.2;
  card(s, 8.0, y, 4.7, 1.05);
  tb(s, h, { x: 8.25, y: y + 0.12, w: 4.3, h: 0.35, fontSize: 16, bold: true, color: C.text1 });
  tb(s, b, { x: 8.25, y: y + 0.5, w: 4.3, h: 0.5, fontSize: 13, color: C.text2 });
});
tb(s, "Each policy switches off one change. 90 matched incidents. Best and failed trials picked by a fixed rule; list in RESULTS.md", { x: 0.6, y: 6.5, w: 12, h: 0.3, fontSize: 10, color: C.accent4 });
s.addNotes("Continuous improvement: earlier versus revised policy on the same unseen seeds. Earlier rules left 20 trials with open patients, all after a hospital lost its beds. The revised Commander has no failed trial. Dated prior run: Ahmed's run on 20 Dec (step mode, seeds 2001-2030): Rule A cut refused commitments from 30 to 5; Rule B changed the median from 71.0 to 73.25 min, so its effect was mixed and it is not used in the LLM mode.");

// 10 Scalability & robustness ------------------------------------------------
s = content("Results", "It scales and it fails safely");
const rowsS = [
  ["Hospitals", "Patients", "Handovers", "Per sim. hour", "Replan p95", "Duplicates"],
  ["5", "4", "80 / 80", "3.77", "14.9 ms", "0"],
  ["5", "12", "240 / 240", "4.99", "15.5 ms", "0"],
  ["6", "4", "80 / 80", "3.94", "16.3 ms", "0"],
  ["6", "12", "240 / 240", "5.31", "18.4 ms", "0"],
];
const tbl = (rows, x, y, w, colW) => s.addTable(rows.map((r, i) => r.map(c => ({ text: c, options: {
  bold: i === 0, color: i === 0 ? HEX.lt1 : HEX.dk1, fill: { color: i === 0 ? HEX.dk2 : (i % 2 ? HEX.lt2 : HEX.lt1) } } }))),
  { x, y, w, colW, fontSize: 13, fontFace: "Calibri", border: { type: "none" }, margin: 0.06, rowH: 0.42, objectName: `tb${n++}` });
tb(s, "Scalability: a sixth hospital added in config only", { x: 0.6, y: 1.5, w: 6, h: 0.4, fontSize: 17, bold: true, color: C.text1 });
tbl(rowsS, 0.6, 2.0, 6.0, [0.95, 0.9, 1.15, 1.1, 1.0, 0.9]);
const rowsR = [
  ["Fault (10 cases)", "Delivered", "Outcome"],
  ["Hospital silent", "39 / 39", "timed out, planned without it"],
  ["Stale bed count", "39 / 39", "hospital refused, next offer booked"],
  ["Late reply", "39 / 39", "cancelled bed not restored, 10 / 10"],
  ["Every hospital full", "0 → 39", "waits for operator; nothing dispatched"],
];
tb(s, "Robustness: 0 violations in every fault", { x: 7.0, y: 1.5, w: 5.7, h: 0.4, fontSize: 17, bold: true, color: C.text1 });
tbl(rowsR, 7.0, 2.0, 5.7, [1.75, 1.05, 2.9]);
card(s, 0.6, 4.6, 12.1, 1.3);
tb(s, [
  { text: "When no plan is feasible, ", options: { bold: true, color: C.accent1 } },
  { text: "the case stays open, nothing is dispatched on invalid information and the page asks the operator. After the operator reopens beds, all 39 patients are delivered. Cancelled commitments are kept as tombstones, so a late accept cannot bring them back." },
], { x: 0.9, y: 4.8, w: 11.5, h: 1.0, fontSize: 15, color: C.text2 });
s.addNotes("20 seeds per scalability row, road closes then hospital loses beds. Patients served per simulated hour rises with load; replanning stays under 20 ms; no duplicate reservations. Robustness: 36 timeouts for the silent hospital, 31 expired reservations in the late-reply test, 0 failed reassignments.");

// 11 Limitations & contributions ----------------------------------------
pres.addSection({ title: "Closing" });
s = content("Closing", "Honest limits and who built what");
tb(s, "Limitations", { x: 0.6, y: 1.5, w: 5, h: 0.4, fontSize: 19, bold: true, color: C.accent1 });
tb(s, [
  { text: "A small local model: guardrails sometimes correct its plan, and the page shows it", options: { bullet: true, breakLine: true } },
  { text: "Seconds per LLM decision on a CPU; the simulated clock waits", options: { bullet: true, breakLine: true } },
  { text: "Main tables use the rule planner so every number is reproducible; the LLM is compared separately", options: { bullet: true, breakLine: true } },
  { text: "One process, simulated network; a simplified Cairo district", options: { bullet: true } },
], { x: 0.6, y: 2.0, w: 4.8, h: 4.4, fontSize: 14, color: C.text2, paraSpaceAfter: 8 });
const team = [
  ["Abdulrahman Sherif", "Commander, integration, LLM dispatch", C.text1],
  ["Ahmed Elsayed", "Incident & Mitigation, final evaluation", C.accent1],
  ["Mohamed Negm Eldin", "Rescue agent, dashboard", C.accent2],
  ["Mahmoud Ali", "Emergency Vehicle, Road & Traffic", C.accent3],
  ["Yousef Mohamed", "Hospital agent, surge counter-offer", C.accent6],
];
team.forEach(([name, role, col], i) => {
  const y = 1.5 + i * 1.0;
  card(s, 5.9, y, 6.8, 0.85);
  dot(s, 6.1, y + 0.17, 0.5, col);
  tb(s, name, { x: 6.85, y: y + 0.1, w: 5.7, h: 0.35, fontSize: 16, bold: true, color: C.text1 });
  tb(s, role, { x: 6.85, y: y + 0.45, w: 5.7, h: 0.32, fontSize: 13, color: C.text2 });
});
s.addNotes("Each member shows their agent during the demo and explains how a road closure changes the bed reservation and the time to handover.");

// 12 Demo ---------------------------------------------------------------
s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Closing" });
tb(s, "Live demo", { x: 0.8, y: 0.8, w: 11, h: 0.9, fontSize: 40, bold: true, color: C.background1, fontFace: "Cambria" });
const demo = ["Start seed 40001 and read the plan's reasoning", "Close a road on the route: the bed is kept",
  "Fill the selected hospital: new offers, redirect, same conversation", "Send a late reply: the cancelled bed stays cancelled",
  "Fill every hospital: the operator takes over, then reopens beds"];
demo.forEach((t, i) => {
  const y = 2.0 + i * 0.85;
  dot(s, 0.8, y, 0.55, [HEX.accent3, HEX.accent2, HEX.accent1, HEX.accent5, HEX.accent4][i], String(i + 1), 15);
  tb(s, t, { x: 1.6, y: y + 0.08, w: 10.5, h: 0.45, fontSize: 19, color: C.background1 });
});
tb(s, "Questions welcome", { x: 0.8, y: 6.5, w: 6, h: 0.5, fontSize: 18, color: "A9B6C6" });
s.addNotes("Start_Demo.bat opens http://127.0.0.1:8012/dispatch/. Point at the pill: LLM · qwen2.5. Then follow the five steps using the 'Change the situation' menu. Open a patient's Messages dialog to show the conversation ID.");

(async () => {
  await pres.writeFile({ fileName: "Team3_Disaster_Commander.pptx" });
  await applyTheme("Team3_Disaster_Commander.pptx", THEME);
  console.log("done");
})();
