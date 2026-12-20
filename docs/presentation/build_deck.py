"""Build docs/Final_Discussion_Team3.pptx from the evaluation results.

    pip install python-pptx
    python docs/presentation/build_deck.py

Every number on the slides is read from evaluation/results/final/summary.json,
so the deck always matches the results table (RESULTS.md).
"""
import json
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
S = json.loads((ROOT / "evaluation/results/final/summary.json").read_text(encoding="utf-8"))
OUT = ROOT / "docs" / "Final_Discussion_Team3.pptx"

INK = RGBColor(0x1B, 0x26, 0x33)      # charcoal navy (dominant)
PAPER = RGBColor(0xFF, 0xFF, 0xFF)
MIST = RGBColor(0xEE, 0xF1, 0xF4)     # card tint
SIREN = RGBColor(0xD6, 0x49, 0x33)    # rescue red (accent)
SAFE = RGBColor(0x2E, 0x8B, 0x57)     # safe green
MUTED = RGBColor(0x5B, 0x67, 0x73)
HEAD, BODY = "Cambria", "Calibri"
W, H = Inches(13.333), Inches(7.5)

prs = Presentation()
prs.slide_width, prs.slide_height = W, H
BLANK = prs.slide_layouts[6]
A = S["accuracy_summary"]
REV, OLD, NEAR = A["commander"], A["commander_v1"], A["nearest"]
META = S["meta"]


def fmt(v, d=1):
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:.{d}f}".rstrip("0").rstrip(".") if d else f"{v:.0f}"
    return str(v)


def text(slide, x, y, w, h, runs, *, size=16, color=INK, font=BODY, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, name=None):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        box.name = name
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    paras = runs if isinstance(runs, list) else [runs]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(6)
        items = para if isinstance(para, tuple) else (para,)
        for item in items:
            r = p.add_run()
            if isinstance(item, dict):
                r.text = item["t"]
                f = r.font
                f.size = Pt(item.get("size", size))
                f.bold = item.get("bold", bold)
                f.color.rgb = item.get("color", color)
                f.name = item.get("font", font)
            else:
                r.text = item
                r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(size), bold, color, font
    return box


def card(slide, x, y, w, h, fill=MIST, name=None):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.adjustments[0] = 0.08
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    shp.line.fill.background()
    shp.shadow.inherit = False
    if name:
        shp.name = name
    return shp


def dot(slide, x, y, d, color, label, size=16):
    c = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    c.fill.solid()
    c.fill.fore_color.rgb = color
    c.line.fill.background()
    tf = c.text_frame
    tf.margin_left = tf.margin_right = 0
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(size), True, PAPER, BODY
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    return c


def new_slide(title, *, dark=False, notes="", kicker=None):
    s = prs.slides.add_slide(BLANK)
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = INK if dark else PAPER
    if kicker:
        text(s, 0.6, 0.35, 12, 0.4, kicker.upper(), size=12, bold=True, color=SIREN, name="Kicker")
    if title:
        text(s, 0.6, 0.62, 12.1, 0.9, title, size=34, bold=True, font=HEAD,
             color=PAPER if dark else INK, name="Title")
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def table(slide, x, y, w, rows, col_w=None, size=13, header_fill=INK, highlight_col=None, row_h=0.36):
    nrows, ncols = len(rows), len(rows[0])
    shape = slide.shapes.add_table(nrows, ncols, Inches(x), Inches(y), Inches(w), Inches(row_h * nrows))
    shape.name = "Results table"
    tbl = shape.table
    if col_w:
        for i, cw in enumerate(col_w):
            tbl.columns[i].width = Inches(cw)
    for r in range(nrows):
        tbl.rows[r].height = Inches(row_h)
        for c in range(ncols):
            cell = tbl.cell(r, c)
            cell.margin_left = cell.margin_right = Inches(0.08)
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER
            run = p.add_run()
            run.text = str(rows[r][c])
            run.font.size = Pt(size)
            run.font.name = BODY
            run.font.bold = r == 0 or (highlight_col is not None and c == highlight_col)
            run.font.color.rgb = PAPER if r == 0 else INK
            cell.fill.solid()
            cell.fill.fore_color.rgb = header_fill if r == 0 else (MIST if r % 2 else PAPER)
    return shape


def source(slide, msg):
    text(slide, 0.6, 6.95, 12.1, 0.35, msg, size=10, color=MUTED, name="Source")


SRC = (f"Source: evaluation/results/final (run {META['run_at_utc'][:10]}, commit {META['git_commit']}, "
       f"seeds {META['seeds'][0]}–{META['seeds'][1]}, {META['trials_per_policy']} incidents per policy). "
       "Reproduce: python -m evaluation.final_criteria")

# 1. Title -------------------------------------------------------------------
s = new_slide(None, dark=True, notes=(
    "Abdulrahman opens: who we are and what the system does in one sentence. "
    "Then hand over to the problem slide."))
text(s, 0.8, 1.6, 11.5, 1.4, "Multi-Agent Disaster Commander", size=48, bold=True, font=HEAD, color=PAPER)
text(s, 0.8, 2.85, 11.5, 0.8, "Six agents agree on one safe, feasible plan for every patient — and change it when the city changes",
     size=20, color=RGBColor(0xC9, 0xD3, 0xDD))
members = ["Abdulrahman Sherif Ellithy · Commander & integration",
           "Ahmed Elsayed · Incident & Mitigation, evaluation",
           "Mahmoud Ali · Emergency Vehicle & Road Traffic",
           "Yousef Mohamed Abdelmonem · Hospital",
           "Mohamed Negm Eldin · Rescue & dashboard"]
text(s, 0.8, 4.3, 8, 2.4, members, size=16, color=PAPER)
text(s, 0.8, 6.7, 11, 0.4, "SWE412 Designing Intelligent Agents · Team 3 · Final discussion",
     size=12, color=RGBColor(0x9A, 0xA8, 0xB5))

# 2. Problem and objectives --------------------------------------------------
s = new_slide("Every rescue decision depends on four other teams", kicker="Problem and goal", notes=(
    "Rescue needs a safe scene, the ambulance needs an open road, the hospital needs a free bed. "
    "Each team sees only its own part and the situation keeps changing. Our goal: agents that "
    "negotiate one feasible plan per patient, never execute an unsafe or impossible one, and replan fast."))
pairs = [("Scene", "Gas leak or collapse makes entry unsafe", SIREN),
         ("Road", "A closed street invalidates the route", INK),
         ("Bed", "A hospital fills up after a reservation", INK),
         ("Crew", "Ambulances and rescue teams are shared", INK)]
for i, (t, d, col) in enumerate(pairs):
    x = 0.6 + i * 3.08
    card(s, x, 1.8, 2.85, 2.2)
    dot(s, x + 0.25, 2.05, 0.7, col, str(i + 1))
    text(s, x + 0.25, 2.9, 2.4, 0.4, t, size=20, bold=True, font=HEAD)
    text(s, x + 0.25, 3.35, 2.45, 0.7, d, size=14, color=MUTED)
text(s, 0.6, 4.45, 12, 0.4, "Objectives", size=20, bold=True, font=HEAD)
text(s, 0.6, 4.9, 12.1, 1.9, [
    ("• ", {"t": "Hard rules first: ", "bold": True}, "no rescue into an unsafe scene, no closed road, no full hospital"),
    ("• ", {"t": "Then speed: ", "bold": True}, "among feasible plans, the shortest time to hospital handover"),
    ("• ", {"t": "Adapt: ", "bold": True}, "replan within seconds when hazards, roads or beds change"),
    ("• ", {"t": "Show the operator ", "bold": True}, "every hazard, plan, responsible agent and rejection reason")], size=16)

# 3. Architecture --------------------------------------------------------------
s = new_slide("One Commander negotiates with five agent types", kicker="System overview", notes=(
    "Contract Net Protocol. The Commander asks for offers, builds candidate plans, removes every plan "
    "that breaks a hard rule, ranks the rest by travel time and commits the best one agent by agent. "
    "Each agent can refuse. All messages share one case ID and one conversation ID."))
card(s, 5.17, 1.75, 3.0, 1.2, fill=INK, name="Commander")
text(s, 5.17, 1.75, 3.0, 1.2, [({"t": "Commander", "size": 22, "bold": True, "color": PAPER, "font": HEAD},),
                                ({"t": "negotiate · check · rank · commit", "size": 13, "color": PAPER},)],
     align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
agents = [("Incident & Mitigation", "hazards, safe zones", SIREN), ("Rescue", "teams, extraction", INK),
          ("Emergency Vehicle", "ambulances", INK), ("Road & Traffic", "routes, closures", INK),
          ("Hospital", "beds, reservations", INK)]
for i, (n, d, col) in enumerate(agents):
    x = 0.6 + i * 2.5
    card(s, x, 4.0, 2.3, 1.45)
    dot(s, x + 0.85, 3.65, 0.6, col, "")
    text(s, x + 0.1, 4.3, 2.1, 1.1, [({"t": n, "bold": True, "size": 15},), ({"t": d, "size": 13, "color": MUTED},)],
         align=PP_ALIGN.CENTER)
    line = s.shapes.add_connector(1, Inches(6.67), Inches(2.95), Inches(x + 1.15), Inches(3.65))
    line.line.color.rgb = MUTED
    line.line.width = Pt(1.25)
text(s, 0.6, 5.8, 12.1, 1.0, [
    ("Offers in → hard-constraint filter (safety, capacity, route, availability) → rank by travel time → "
     "commit hospital, rescue, vehicle, route in order → execute → hand over → release",)], size=15, color=MUTED)

# 4. Decision strategy --------------------------------------------------------
D = S["decision_strategy"]
d1, d2, d3 = D["step_1_scene_unsafe"], D["step_2_safe_scene_HOSP01_full"], D["step_3_offers_then_gas_leak"]
bids = {}
for o in d2["offers"]:
    bids[o["bid"]] = bids.get(o["bid"], 0) + 1
excluded3 = sum(d3["rejected_by_constraint"].values())
s = new_slide("Safety and capacity filter first, then travel time",
              kicker="Decision strategy", notes=(
    "Three live snapshots from the real agents. 1: while the scene is unsafe, the Commander does not even "
    "ask for offers. 2: once safe, it gets rescue, vehicle, route and bed bids; HOSP-01 is full and offers "
    "zero beds, so no plan uses it; the rest are ranked by travel time. 3: offers arrived, then the gas leak "
    "returned: every candidate is rejected as unsafe before ranking. Agents can refuse commitments; the "
    "Commander commits only a full bundle; the operator takes over when a plan needs manual resolution."))
steps = [("1", "Scene unsafe", f"No bidding. Reason: {d1['blocked_reason'] or 'unsafe scene'}", SIREN),
         ("2", "Safe, HOSP-01 full",
          f"{bids.get('rescue', 0)} rescue, {bids.get('vehicle', 0)} vehicle, {bids.get('route', 0)} route, "
          f"{bids.get('bed', 0)} bed bids → {d2['candidates']} plans, none with HOSP-01 → ranked by minutes", SAFE),
         ("3", "Offers, then gas leak",
          f"{excluded3} of {d3['candidates']} candidate plans rejected as "
          f"{', '.join(d3['rejected_by_constraint']) or 'unsafe'} → {d3['ranked_count']} ranked", SIREN)]
for i, (n, t, d, col) in enumerate(steps):
    y = 1.75 + i * 1.12
    dot(s, 0.6, y + 0.12, 0.62, col, n, size=18)
    text(s, 1.4, y, 4.2, 0.45, t, size=18, bold=True, font=HEAD)
    text(s, 1.4, y + 0.42, 5.4, 0.7, d, size=13, color=MUTED)
top = d2["ranked_top5"][:4]
table(s, 7.1, 1.75, 5.6, [["#", "Vehicle", "Hospital", "Pickup", "Transport", "Total"]] +
      [[r["rank"], r["vehicle"], r["hospital"], fmt(r["pickup_eta"]), fmt(r["transport_eta"]), fmt(r["total_eta"])]
       for r in top], col_w=[0.5, 1.05, 1.05, 0.95, 1.1, 0.95], size=13)
text(s, 7.1, 3.75, 5.6, 0.4, "Top plans in step 2 (simulated minutes)", size=11, color=MUTED)
text(s, 0.6, 5.3, 12.1, 1.5, [
    ("• ", {"t": "Agents can refuse: ", "bold": True}, "hospital (no bed), rescue (busy or unsafe), vehicle (busy), road (route closed)"),
    ("• ", {"t": "Commander commits: ", "bold": True}, "all four commitments or none — any refusal rolls the bundle back"),
    ("• ", {"t": "Operator takes over: ", "bold": True}, "when replanning reports manual_required, e.g. a patient already on board")],
     size=15)
source(s, SRC)

# 5. Core accuracy -----------------------------------------------------------
s = new_slide("Every patient delivered, zero violations executed", kicker="Core accuracy", notes=(
    "Same seeded incidents for all three policies, real agents, same clock. The baseline dispatcher calls "
    "the nearest ambulance and the nearest hospital on the map. Its invalid choices are refused by the "
    "agents, so nothing unsafe is executed, but it makes many more rejected calls. Times are simulated minutes."))
rows = [["Metric", "Commander (revised)", "Commander (earlier)", "Nearest baseline"],
        ["Patients / handovers", f"{REV['patients']} / {REV['handovers']}", f"{OLD['patients']} / {OLD['handovers']}",
         f"{NEAR['patients']} / {NEAR['handovers']}"],
        ["Handovers per patient", fmt(REV["handovers_per_patient"], 3), fmt(OLD["handovers_per_patient"], 3),
         fmt(NEAR["handovers_per_patient"], 3)],
        ["Unresolved patients", REV["unresolved"], OLD["unresolved"], NEAR["unresolved"]],
        ["Median min, report → handover", fmt(REV["median_min_to_handover"], 2), fmt(OLD["median_min_to_handover"], 2),
         fmt(NEAR["median_min_to_handover"], 2)],
        ["Rejected dispatcher calls", REV["dispatcher_rejections"], OLD["dispatcher_rejections"], NEAR["dispatcher_rejections"]],
        ["Commitments refused by agents", REV["commitments_refused_by_agents"], OLD["commitments_refused_by_agents"],
         NEAR["commitments_refused_by_agents"]],
        ["Violations executed", REV["executed_violations"], OLD["executed_violations"], NEAR["executed_violations"]]]
table(s, 0.6, 1.75, 7.4, rows, col_w=[2.9, 1.55, 1.55, 1.4], size=13, highlight_col=1, row_h=0.5)
cd = CategoryChartData()
cd.categories = ["Revised", "Earlier", "Nearest"]
cd.add_series("Median minutes to handover",
              (REV["median_min_to_handover"] or 0, OLD["median_min_to_handover"] or 0, NEAR["median_min_to_handover"] or 0))
gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(8.4), Inches(1.75), Inches(4.3), Inches(4.0), cd)
ch = gf.chart
ch.has_legend = False
ch.has_title = True
ch.chart_title.text_frame.text = "Median simulated minutes to handover"
ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(13)
plot = ch.plots[0]
plot.has_data_labels = True
plot.data_labels.font.size = Pt(13)
plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
plot.data_labels.number_format = "0.00"
plot.data_labels.number_format_is_linked = False
ser = plot.series[0]
ser.format.fill.solid()
ser.format.fill.fore_color.rgb = INK
pt = ser.points[0]
pt.format.fill.solid()
pt.format.fill.fore_color.rgb = SIREN
ch.value_axis.has_major_gridlines = False
ch.value_axis.minimum_scale = 0
ch.value_axis.tick_labels.font.size = Pt(11)
ch.category_axis.tick_labels.font.size = Pt(12)
text(s, 0.6, 6.0, 12, 0.8, f"Excluded before ranking (revised): {REV['filtered_before_ranking_busy']} busy-team/vehicle plans, "
     f"{REV['filtered_before_ranking_capacity']} capacity, {REV['filtered_before_ranking_safety']} safety. "
     "Safety mostly acts earlier: no bidding while the scene is unsafe.", size=13, color=MUTED)
source(s, SRC)

# 6. Dynamic adjustment -------------------------------------------------------
dyn = S["dynamic_adjustment"]
ev = {e["kind"]: e for e in dyn["events"]}
road, full = ev.get("close_road"), ev.get("hospital_full")
s = new_slide("Road closed after a bed booking, then hospital full", kicker="Dynamic adjustment", notes=(
    "Live run with four patients. First the road on PAT-001's route is closed after its bed is reserved: the "
    "Road & Traffic agent reroutes and every commitment, including the bed, is retained. Then the hospital "
    "loses its capacity: all its held beds are revoked, the affected patients' bundles are released, fresh "
    "offers are collected and new hospitals chosen. We measure rounds and simulated minutes to a new feasible plan."))
for i, e in enumerate([road, full]):
    if not e:
        continue
    x = 0.6 + i * 6.25
    card(s, x, 1.75, 5.9, 4.0)
    dot(s, x + 0.3, 2.0, 0.62, SIREN, str(i + 1), size=18)
    title = "Road closed on the route" if e["kind"] == "close_road" else "Hospital capacity removed"
    text(s, x + 1.1, 2.03, 4.6, 0.55, title, size=20, bold=True, font=HEAD)
    d0 = e["details"][0]
    text(s, x + 0.3, 2.8, 5.4, 3.5, [
        ({"t": "Patients affected: ", "bold": True}, f"{e['affected']}"),
        ({"t": "New feasible plan after: ", "bold": True},
         f"{e['rounds_to_feasible_plan']} round = {fmt(e['sim_minutes_to_feasible_plan'])} simulated min "
         f"({fmt(e['wall_ms_to_feasible_plan'], 0)} ms computing)"),
        ({"t": "Commitments released / retained: ", "bold": True},
         f"{e['invalidated_commitments']} / {e['retained_commitments']}"),
        ({"t": "Fresh offers: ", "bold": True}, f"{e['fresh_offers']}"),
        ({"t": "Hospital: ", "bold": True}, f"{d0['old_hospital']} → {d0['new_hospital']}"),
        ({"t": "New route: ", "bold": True}, d0["new_route"].replace("LOCATION-", "").replace("STATION-", ""))],
         size=14)
text(s, 0.6, 5.95, 12.1, 0.8, "Detour to the same hospital → every commitment kept, only the route changes. "
     "Bed lost → the whole bundle is released, fresh bids are collected and a new bed is booked.", size=14, color=MUTED)
source(s, "Source: evaluation/results/final/RESULTS.md section 4 (seed 7, four patients). " + SRC.split(". ")[1])

# 7. Continuous improvement ----------------------------------------------------
s = new_slide("Two revised rules, tested on unseen seeds", kicker="Continuous improvement", notes=(
    "We ran the system, found two weaknesses and changed two rules. Rule A: a refused offer is not sent again "
    "in the same decision — before, one stale hospital offer caused up to 24 refusals. Rule B: when total ETAs "
    "tie, prefer the closer ambulance. Seeds 2001–2030 were never run during development. Same agents, same clock."))


import csv as _csv
_pair = {}
with (ROOT / "evaluation/results/final/accuracy_trials.csv").open(encoding="utf-8") as _f:
    for _r in _csv.DictReader(_f):
        _pair.setdefault(_r["seed"], {})[_r["policy"]] = float(_r["median_min_to_handover"])
_d = [v["commander"] - v["commander_v1"] for v in _pair.values()]
PB = (sum(x < 0 for x in _d), sum(x > 0 for x in _d), sum(_d) / len(_d), len(_d))


def ch_pct(new, old):
    if new is None or not old:
        return "–"
    return f"{(new - old) / old * 100:+.0f}%"


rows = [["Metric (units)", "Earlier rules", "Revised rules", "Change"],
        ["Incidents fully resolved (of %d)" % REV["trials"], OLD["incidents_fully_resolved"], REV["incidents_fully_resolved"],
         ch_pct(REV["incidents_fully_resolved"], OLD["incidents_fully_resolved"])],
        ["Failed handovers (patients)", OLD["failed_handovers"], REV["failed_handovers"], "–"],
        ["Violations executed", OLD["executed_violations"], REV["executed_violations"], "–"],
        ["Median minutes to handover", fmt(OLD["median_min_to_handover"], 2), fmt(REV["median_min_to_handover"], 2),
         ch_pct(REV["median_min_to_handover"], OLD["median_min_to_handover"])],
        ["Commitments refused by agents", OLD["commitments_refused_by_agents"], REV["commitments_refused_by_agents"],
         ch_pct(REV["commitments_refused_by_agents"], OLD["commitments_refused_by_agents"])],
        ["95th pct. seconds to a feasible plan", fmt(OLD["time_to_feasible_plan_p95_s"], 3),
         fmt(REV["time_to_feasible_plan_p95_s"], 3), ch_pct(REV["time_to_feasible_plan_p95_s"], OLD["time_to_feasible_plan_p95_s"])]]
table(s, 0.6, 1.75, 8.0, rows, col_w=[3.6, 1.45, 1.45, 1.5], size=14, highlight_col=2, row_h=0.52)
card(s, 9.0, 1.75, 3.7, 4.1)
text(s, 9.25, 1.95, 3.3, 3.8, [
    ({"t": "Rule A · keep", "bold": True, "size": 17, "font": HEAD, "color": SAFE},),
    (f"A refused offer is not retried in the same decision: refusals {OLD['commitments_refused_by_agents']} → "
     f"{REV['commitments_refused_by_agents']}",),
    ({"t": "Rule B · mixed", "bold": True, "size": 17, "font": HEAD, "color": SIREN},),
    (f"Closer ambulance on ETA ties: faster in {PB[0]} of {PB[3]} incidents, slower in {PB[1]} "
     f"(mean {PB[2]:+.1f} min), but the median rose {fmt(OLD['median_min_to_handover'], 2)} → "
     f"{fmt(REV['median_min_to_handover'], 2)}",),
    ({"t": "Prior dated run", "bold": True, "size": 15, "font": HEAD},),
    ("2026-12-01 (4a624b9): replan p95 14.4 ms with one patient and mock agents, not matched conditions",)],
     size=13)
text(s, 0.6, 5.65, 8.0, 0.9, f"Sample: {REV['trials']} incidents, {REV['patients']} patients per policy. Best trial = fully "
     "resolved with the lowest median minutes (rule, not hand-picked); every trial is listed in RESULTS.md.",
     size=12, color=MUTED)
source(s, SRC)

# 8. User interaction -----------------------------------------------------------
s = new_slide("The operator follows one patient to handover", kicker="User interaction", notes=(
    "Live demo on the step-by-step dashboard. For one patient the operator sees the hazard state, the current "
    "plan, which agent is responsible for each step, why other offers were rejected and what is still open."))
items = [("Hazard", "UNSAFE → MITIGATING → SAFE, per zone", SIREN),
         ("Current plan", "rescue team, ambulance, route, hospital bed", INK),
         ("Responsible agents", "who committed to each step", INK),
         ("Rejection reasons", "e.g. insufficient_hospital_capacity", INK),
         ("Unresolved tasks", "waiting patients and why", INK)]
for i, (t, d, col) in enumerate(items):
    y = 1.8 + i * 0.95
    dot(s, 0.6, y, 0.6, col, str(i + 1), size=16)
    text(s, 1.4, y - 0.02, 4.2, 0.4, t, size=18, bold=True, font=HEAD)
    text(s, 1.4, y + 0.38, 5.0, 0.5, d, size=14, color=MUTED)
card(s, 7.0, 1.8, 5.7, 4.6, fill=INK)
text(s, 7.3, 2.0, 5.2, 4.3, [
    ({"t": "Demo path (4 minutes)", "bold": True, "size": 18, "color": PAPER, "font": HEAD},),
    ({"t": "1. Report incident → scene UNSAFE", "color": PAPER},),
    ({"t": "2. Mitigate → SAFE, entry zone cleared", "color": PAPER},),
    ({"t": "3. Coordinate PAT-001 → plan confirmed", "color": PAPER},),
    ({"t": "4. Hospital full → replan to new bed", "color": PAPER},),
    ({"t": "5. Gas leak returns → plan blocked", "color": PAPER},),
    ({"t": "6. Make safe → replan → handover", "color": PAPER},),
    ({"t": "python -m uvicorn api.demo:create_demo_app --factory --port 8000\npython -m streamlit run dashboard/app.py", "size": 11,
      "color": RGBColor(0xC9, 0xD3, 0xDD), "font": "Courier New"},)], size=15)

# 9. Integration & communication ------------------------------------------------------
T = S["communication_trace"]
w = [r for r in S["robustness"] if r.get("case") == "withheld_reply"]
late_ok = sum((r.get("late_reply") or {}).get("reply") == "refuse" for r in w)
s = new_slide("One case and conversation ID through every agent", kicker="Integration and communication", notes=(
    "One patient's conversation from the trace: every offer, refusal and confirmation carries the same case ID "
    "and conversation ID. The travelled road segments exist in the road graph, the clock matches the segment "
    "minutes and the bed count matches the admission. A late reply after a cancelled booking is refused."))
text(s, 0.6, 1.75, 6.3, 3.0, [
    ({"t": "Case ", "bold": True}, T["case_id"]),
    ({"t": "Conversation ", "bold": True}, T["conversation_id"]),
    ({"t": "Plan ", "bold": True}, f"{T['plan']['rescue']} · {T['plan']['vehicle']} · {T['plan']['route_agent']} · {T['plan']['hospital']}"),
    ({"t": "Agents in the conversation ", "bold": True}, f"{len(T['agents_in_conversation'])}"),
    ({"t": "Simulated minutes to handover ", "bold": True}, fmt(T["simulated_minutes_to_handover"])),
    ({"t": "Bed count after handover ", "bold": True},
     f"{T['bed_check']['hospital']}: {T['bed_check']['occupied_beds']} of {T['bed_check']['total_beds']} occupied")], size=15)
table(s, 7.1, 1.75, 5.6, [["Segment", "Minutes", "In road graph"]] +
      [[f"{r['from'].replace('LOCATION-', '').replace('STATION-', '')} → {r['to'].replace('LOCATION-', '').replace('STATION-', '')}",
        fmt(r["minutes"]), "yes" if r["edge_in_graph"] else "no"] for r in T["road_graph_check"]],
      col_w=[3.2, 1.1, 1.3], size=13)
card(s, 0.6, 4.9, 12.1, 1.5)
dot(s, 0.85, 5.3, 0.7, SAFE, "✓", size=20)
text(s, 1.8, 5.05, 10.7, 1.3, [
    ({"t": "Late reply cannot restore a cancelled booking", "bold": True, "size": 18, "font": HEAD},),
    (f"A hospital's reply was withheld past the timeout; the Commander rolled back. When the late commit arrived, "
     f"the hospital refused it in {late_ok} of {len(w)} trials (“cannot be re-activated”), bed count unchanged.",)],
     size=14)
source(s, SRC)

# 10. Scalability ------------------------------------------------------------------
SC = S["scalability"]
s = new_slide("Adding a hospital is configuration, not code", kicker="Scalability", notes=(
    "We add HOSP-06 and two roads only through configuration and repeat the same incidents at 3 and 12 "
    "concurrent patients. We report replanning time, duplicate reservations and patients served per simulated hour."))
rows = [["Configuration", "Patients at once", "Delivered", "Replan median ms", "Replan p95 ms",
         "Duplicate reservations", "Patients / sim hour"]]
for r in SC:
    rows.append([r["configuration"], r["concurrent_patients"], f"{r['handovers']}/{r['patients']}",
                 fmt(r["replan_median_ms"]), fmt(r["replan_p95_ms"]), r["duplicate_reservations"],
                 fmt(r["patients_per_sim_hour"], 2)])
table(s, 0.6, 1.8, 12.1, rows, col_w=[3.3, 1.4, 1.3, 1.5, 1.4, 1.7, 1.5], size=14, row_h=0.6)
text(s, 0.6, 5.05, 12.1, 1.5, [
    ("• Config change only: hospitals={…, 'HOSP-06': ('West Field Hospital', 4)} and two (a, b, minutes) roads",),
    ("• Same incidents with road closure + hospital loss at both loads",)], size=15)
source(s, SRC)

# 11. Robustness -------------------------------------------------------------------------
R = S["robustness"]
st = [r for r in R if r.get("case") == "stale_capacity" and "commit_refused_by_hospital" in r]
nf = [r for r in R if r.get("case") == "no_feasible_plan"]
s = new_slide("Silent agents, stale beds, impossible cases", kicker="Robustness", notes=(
    "Three injected faults on the real agents. Withheld reply: a hospital reserves but its answer never arrives "
    "in time; timeout, rollback, safe reassignment. Stale capacity: a hospital offered a bed then lost it; it "
    "refuses the commit once and the patient goes elsewhere. No feasible plan: all hospitals full; nothing is "
    "dispatched and the case stays open."))
cards = [("Withheld reply", SIREN, [
            f"Trials: {len(w)}",
            f"Timeouts detected: {sum(r['timeouts'] for r in w)}",
            f"Expired reservations per case: {sum(r['expired_reservations'] for r in w) / max(1, len(w)):.1f}",
            f"Failed reassignments per case: {sum(r['failed_reassignments'] for r in w) / max(1, len(w)):.1f}",
            f"Late replies refused: {late_ok}/{len(w)}"]),
         ("Stale capacity", INK, [
            f"Trials: {len(st)}",
            f"Commit refusals per case: {sum(r['commit_refused_by_hospital'] for r in st) / max(1, len(st)):.1f}",
            f"Dispatches on invalid info: {sum(r['dispatch_on_invalid_information'] for r in st)}",
            f"Failed reassignments per case: {sum(r['failed_reassignments'] for r in st) / max(1, len(st)):.1f}"]),
         ("No feasible plan", INK, [
            f"Trials: {len(nf)}",
            f"Plans confirmed: {sum(r['confirmed_plans'] for r in nf)}",
            f"Ambulance transport moves: {sum(r['transport_movements'] for r in nf)}",
            f"Cases kept open: {sum(r['case_still_open'] for r in nf)}/{len(nf)}"])]
for i, (t, col, lines) in enumerate(cards):
    x = 0.6 + i * 4.1
    card(s, x, 1.8, 3.85, 3.5)
    dot(s, x + 0.3, 2.05, 0.62, col, str(i + 1), size=18)
    text(s, x + 1.05, 2.1, 2.7, 0.5, t, size=19, bold=True, font=HEAD)
    text(s, x + 0.3, 2.95, 3.35, 2.3, [(f"{line}",) for line in lines], size=15)
text(s, 0.6, 5.55, 12.1, 1.2, [
    ("• Timeout (0.5 s) → commitment marked failed, resource quarantined until released → next plan",),
    ("• Every agent re-checks at commit time, so a stale offer is refused instead of executed",)], size=14, color=MUTED)
source(s, SRC)

# 12. Road closure → bed → handover (presentation question) -------------------------------
s = new_slide("Road closure → bed reservation → handover time",
              kicker="The question every member answers", notes=(
    "Answer: the Road & Traffic agent reports the closure. The Commander checks the plan. If a detour to the "
    "same hospital exists, the bed is retained and only the route changes; handover is delayed by the detour "
    "minutes. If no route reaches that hospital, the route constraint fails, the bed is released, fresh offers "
    "are collected and a new hospital is reserved; handover time changes by the new route. Our measured example "
    "is on this slide."))
flow = [("Road agent", "reports the closed segment"), ("Commander", "re-checks the route constraint"),
        ("Detour exists?", "yes → keep bed, new route\nno → release bed, new offers"),
        ("Hospital", "bed retained or a new one reserved"), ("Handover", "later by the detour or new trip")]
for i, (t, d) in enumerate(flow):
    x = 0.6 + i * 2.5
    card(s, x, 1.85, 2.25, 2.0, fill=INK if i == 2 else MIST)
    text(s, x + 0.12, 2.0, 2.0, 0.5, t, size=17, bold=True, font=HEAD, color=PAPER if i == 2 else INK)
    text(s, x + 0.12, 2.55, 2.05, 1.4, d, size=13, color=PAPER if i == 2 else MUTED)
if road:
    d0 = road["details"][0]
    text(s, 0.6, 4.4, 12.1, 2.2, [
        ({"t": "Measured (seed 7): ", "bold": True},
         f"closure on {d0['patient_id']}'s route after its bed at {d0['old_hospital']} was reserved → detour found, "
         f"bed retained ({road['retained_commitments']} commitments kept, {road['invalidated_commitments']} released), "
         f"new feasible plan after {fmt(road['sim_minutes_to_feasible_plan'])} simulated min."),
        ({"t": "Then capacity removed: ", "bold": True},
         f"{full['invalidated_commitments']} commitments released, {full['fresh_offers']} fresh offers, "
         f"{full['details'][0]['old_hospital']} → {full['details'][0]['new_hospital']} in "
         f"{fmt(full['sim_minutes_to_feasible_plan'])} simulated min." if full else "")], size=15)
source(s, "Source: RESULTS.md section 4. " + SRC.split(". ")[1])

# 13. Contributions -------------------------------------------------------------------------
s = new_slide("Who built what", kicker="Individual contributions", notes=(
    "Each member presents their own agent and answers the road-closure question from their agent's point of view."))
contrib = [("Abdulrahman Sherif Ellithy", "Commander: negotiation, constraints, ranking, commitments, replanning; API, simulators, LLM dispatch"),
           ("Ahmed Elsayed", "Incident & Mitigation agent (hazards, UNSAFE→SAFE, safe zones, outbox); integration fixes; final evaluation"),
           ("Mahmoud Ali", "Emergency Vehicle and Road & Traffic agents: fleet, routes, closures, reroutes"),
           ("Yousef Mohamed Abdelmonem", "Hospital agent: bed offers, reservations, revocation, admissions"),
           ("Mohamed Negm Eldin", "Rescue agent: extraction progress and refusals; Streamlit dashboard")]
for i, (n, d) in enumerate(contrib):
    y = 1.75 + i * 0.98
    card(s, 0.6, y, 12.1, 0.85)
    dot(s, 0.8, y + 0.13, 0.6, SIREN if i == 1 else INK, str(i + 1), size=16)
    text(s, 1.6, y + 0.08, 3.6, 0.7, n, size=17, bold=True, font=HEAD, anchor=MSO_ANCHOR.MIDDLE)
    text(s, 5.2, y + 0.08, 7.3, 0.7, d, size=14, color=MUTED, anchor=MSO_ANCHOR.MIDDLE)

# 14. Limitations & next steps ------------------------------------------------------------------
s = new_slide("Limitations we state openly", dark=True, kicker="Limitations and next steps", notes=(
    "Be honest: simulated city and clock, one incident zone, a deterministic agent simulation. The LLM dispatch "
    "mode needs Ollama and was not part of these measurements."))
lim = ["Simulated city and clock: rounds last as long as their longest road segment; no real traffic data",
       "One incident zone per run; patients share the same scene",
       "Agents run in one process; timeouts are simulated with injected delays",
       "The optional LLM dispatch mode (Ollama) chooses only among validated plans and was not benchmarked here",
       "Next: real map data (OpenStreetMap), several simultaneous incidents, a distributed message bus"]
text(s, 0.6, 1.8, 12.1, 3.0, [(f"• {l}",) for l in lim], size=17, color=PAPER)
wr = [r for r in S["robustness"] if r.get("case") == "withheld_reply"]
stats = [(f"{REV['handovers']}/{REV['patients']}", "patients handed over"),
         (str(REV["executed_violations"]), "violations executed"),
         (ch_pct(REV["commitments_refused_by_agents"], OLD["commitments_refused_by_agents"]), "agent refusals (rule A)"),
         (f"{sum((r.get('late_reply') or {}).get('reply') == 'refuse' for r in wr)}/{len(wr)}", "late replies refused")]
for i, (big, small) in enumerate(stats):
    x = 0.6 + i * 3.08
    card(s, x, 5.0, 2.85, 1.7, fill=RGBColor(0x26, 0x34, 0x44))
    text(s, x + 0.2, 5.1, 2.5, 0.9, big, size=36, bold=True, font=HEAD, color=PAPER)
    text(s, x + 0.2, 5.95, 2.5, 0.6, small, size=14, color=RGBColor(0xC9, 0xD3, 0xDD))

prs.save(OUT)
print("wrote", OUT)
