# Discussion Q&A: Multi-Agent Disaster Commander (Team 3)

Short answers that the whole team can give the same way. Each answer names
the file that proves it, so you can open it on screen if asked.

---

## 1. What the professor asked for last time

| Request | What we built | Where to show it |
|---|---|---|
| Use an LLM | qwen2.5 runs locally through Ollama. It writes the plan and chooses between safe offers | Plan tab, "Why this decision", `commander/llm_dispatch.py` |
| Reason and plan before acting | Before any unit moves, the model returns an assessment, reasoning, risks, patient order, staging, steps, a backup hospital and what to do if it fails. The JSON schema puts reasoning before the choice, so it reasons first | Plan tab, `OllamaDispatcher.plan()` |
| Become dynamic | Roads close, hospitals fill, ambulances break, hazards return, a second incident starts, and agents go silent while the run is going. The Commander replans in the middle of the run and repairs only the part that broke | "Change the situation" menu, `commander/repair.py`, `simulation/scenario.py` |

---

## 2. Agents

**Who are the agents?**

| Agent | Instances | Owner | Decides on its own |
|---|---|---|---|
| Commander | CMD-01 | Abdulrahman | Which bundle to accept, when to repair, when to escalate |
| Incident & Mitigation | MIT-01 | Ahmed | Whether the scene is safe, safe zones, entry route |
| Rescue | RES-01 … RES-06 | Mohamed Negm | Whether it can extract the patient and how long it takes |
| Emergency Vehicle | AMB-01 … AMB-04 | Mahmoud | Whether it can take the mission from where it is |
| Road & Traffic | ROAD-01 | Mahmoud | Which route is drivable now, closures, reroutes |
| Hospital | HOSP-01 … HOSP-05 | Yousef | Whether it has a bed for this priority, opening a surge bed |

Crews (ENGINE-1/2, TECH-1/2) are resources that the mitigation agent uses.
They are not agents: they do not negotiate.

**What type of agent is each one? (Lecture 2)**

- **Commander:** a utility-based agent (utility = 1 / (1 + total minutes))
  with a deliberative LLM layer on top. It runs the agentic loop from
  Lecture 2: observe → plan → act → reflect.
- **Local agents:** model-based reflex agents with goals. Each keeps an
  internal model (bed counts, ambulance position and phase, the road graph,
  hazard state) and answers by rules and state machines. They are
  deterministic on purpose, so the model can never invent a bed or a road.

**Environment (Lecture 1, PEAS):**

| Property | Value |
|---|---|
| Observability | Partially observable: the Commander only knows what the agents report, and reports can be late or stale |
| Determinism | Stochastic: events and service times come from the seed |
| Episodes | Sequential: early decisions change later options |
| Change | Dynamic: the world changes while the Commander is deciding |
| State | Discrete road graph, simulated minutes |
| Agents | Multi-agent, cooperative, with local authority to refuse |

---

## 3. "Is it negotiation or communication?"

**It is both. Communication is the channel, and negotiation is what happens over it.**

- **Communication:** every agent talks through FIPA-style messages
  (`AgentMessage`). The message types are inform, request_for_proposals,
  propose, accept, refuse, failure and status_update. Every message carries
  the `case_id` and one `conversation_id` for the patient.
- **Negotiation:** the Contract Net Protocol (Lecture 4).
  1. The Commander sends a call for proposals to all rescue teams,
     ambulances, the road agent and hospitals at the same time.
  2. Each agent proposes or refuses with a reason (unsafe scene, no bed,
     out of service, road closed).
  3. The Commander checks the hard constraints, ranks what remains, and the
     LLM chooses among the safe options.
  4. The Commander sends accept to all four parts of the bundle (hospital,
     rescue, ambulance, route). If any part refuses, it releases the others
     (rollback) and tries the next bundle.
  5. Later, inform messages release, redirect or cancel.
- **It is multi-stage, not single-stage.** If no hospital has a normal bed for
  a critical or high-priority patient, the Commander opens a second round
  with a counter-offer ("open a surge bed"). The hospital may accept for
  critical/high patients only. That is a concession inside a negotiation, not
  just an exchange of messages.
- **Coordination** is the result: no two plans hold the same bed or
  ambulance, and the ledgers of the Commander and each agent always match.

Proof: open any patient's **Messages** dialog. It shows the whole
conversation with the same conversation ID, in simulated minutes.

---

## 4. "Sequential or parallel?"

- **Units act in parallel.** Every rescue team, ambulance and crew is its own
  SimPy process on one simulated clock (minutes). Two ambulances can drive at
  the same time.
- **Proposals are collected concurrently.** The Commander asks all agents at
  once and waits for replies or a timeout.
- **Commitment decisions are serialized.** A lock makes the Commander decide
  one bundle at a time, so two patients can never be promised the same bed.
  This is deliberate: parallel decisions on shared resources cause double
  booking.
- It is one Python process with an event-driven simulated clock. That makes
  every run reproducible from its seed, which the evaluation needs.

---

## 5. The LLM

**Which model?** qwen2.5 (Alibaba, open weights) run locally by Ollama.
The program picks the largest installed qwen2.5 chat model: 1.5b on our
8 GB laptops, 3b or 7b if the machine has more RAM. Override it with
`DISASTER_MODEL`. Settings: temperature 0.2, 4096-token context, JSON-schema
output.

**Why a small local model?** No internet, no API key and no cost during a
disaster. It runs on a laptop CPU. The model only decides where judgement
helps. Safety is enforced by the agents and the constraints, not by the model.

**What exactly does the LLM decide?**
1. The written plan: assessment, reasoning, risks, which crew goes first,
   patient order, how many ambulances to stage, steps, backup hospital, and
   what to do if the plan fails.
2. The choice between the safe transport options (up to 5 that are within
   5 minutes of the best).
It cannot create an option. It can only pick from options that the agents
offered and the constraints allowed.

**What if the model is wrong or slow?** Guardrails (`guard_plan`) fix only
the broken fields: patient order must follow triage, the crew and backup
hospital must exist, and the steps must be in a valid order. The page marks
corrected fields. If the model picks something that was not offered twice,
or Ollama is down, the rule planner decides and the page says
"Decided by: rules". The run never stops.

**Does it remember?** Yes, short-term. The last three finished runs
(what worked, what broke) go into the next prompt. That is the "reflect"
step of the agentic loop.

**Is the LLM better than the rules?** We measured it honestly; see the
report, section "LLM against rules". The safety numbers are the same because
the agents enforce safety. The LLM adds explanations, written plans and
flexibility. It is slower per decision.

---

## 6. Dynamic events and repair

**What happens when a road closes after a bed is booked?**
1. The road agent reports the closure. The ambulance turns back at the next
   junction if it is on that road.
2. The Commander asks the road agent for a new route from where the
   ambulance is now.
3. The bed and the ambulance are **kept**. Only the route is replaced.
If the hospital then loses its beds:
4. Only the hospital part is renegotiated, in the same conversation: a call
   for proposals to the other hospitals, then the surge-bed round if needed.
5. The new bed is booked **before** the old one is released, so the patient is
   never without a bed. The ambulance gets a redirect and keeps the patient.

The page logs how many minutes and seconds it took to reach a new feasible
plan, and which commitments were released or kept.

**What can each agent refuse?** A hospital refuses with no suitable bed. An
ambulance refuses if it is out of service or busy. A rescue team refuses if
the scene is unsafe. The road agent refuses if there is no drivable route.

**When does the operator take over?** When no feasible plan exists (for
example every hospital is full), the case stays open, nothing is dispatched on
invalid information, and the page asks the operator. The operator can restore
beds or reopen roads, and the Commander continues on its own.

**Can a late reply bring back a cancelled booking?** No. Cancelled
commitments are kept as tombstones, so a late accept is refused. The "late
message" event in the menu demonstrates this.

---

## 7. Evaluation questions

- **Baseline:** nearest-available ambulance dispatch, in two versions (plain,
  and one that waits for the scene to be safe). It runs on the same seeds,
  the same map and the same events.
- **Earlier vs revised policy:** the same unseen seeds with the earlier
  policy (no staging, no total-time ranking, no recovery, full replan) and
  the revised one. Each change is also switched off on its own (ablation).
- **Seeds:** 0–40000 were used while building. The reported results start
  at 40001, so they are unseen.
- **How the best trials were chosen:** by a fixed rule, not by hand: the
  revised-policy trial with every patient resolved and the lowest median
  handover time (lowest seed on a tie). Every failed trial (any patient left
  unresolved) is listed too, with its policy.
- **Rule A (Ahmed):** skip offers that an agent already refused, so the
  Commander does not ask again.
- **Rule B (Ahmed):** in the step-by-step mode, break ties by the closer
  ambulance. Its effect was mixed, and we report it that way. In the LLM
  mode it is replaced by the measured total-time ranking.

---

## 8. Limitations, said plainly

- The model is small. Its plans are sometimes corrected by the guardrails;
  the page shows when.
- A decision by the LLM takes seconds on a laptop CPU. The simulated clock
  waits for it, so the simulation stays correct.
- One process with simulated time, not separate machines. The messages and
  timeouts behave like a network, so the agents could be split later.
- The map is a simplified district of Cairo, not real traffic data.

---

## 9. Demo script (about 5 minutes)

1. Start_Demo.bat. Point at the pill: "LLM · qwen2.5".
2. Start seed **40001**. Open the **Plan** tab and read the reasoning and
   risks aloud.
3. Let it run until a patient is in an ambulance. In "Change the situation",
   choose **Close a road on the route**. Show the turn-back and the new
   route. The bed is kept.
4. Choose **Selected hospital loses its beds**. Open that patient's
   **Messages**: new offers, the counter-offer round if needed, booking
   before release, redirect. Same conversation ID.
5. Choose **A late message tries to restore a cancelled bed**. It is refused.
6. Choose **Every hospital is full**. The case waits for the operator.
   Choose **Hospitals open beds again**. It continues.
7. Show the results table in the report.
