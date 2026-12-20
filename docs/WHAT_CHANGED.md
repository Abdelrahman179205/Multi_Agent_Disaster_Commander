# What changed for the final discussion (read before Monday)

Base: `feature/autonomous-llm-dispatch` (Abdulrahman), with Ahmed's
`evaluation/final-criteria` work merged in. One demo only: the LLM dispatch
page. The pre-scripted "expanded city" and the old launchers are gone.

## Run it

1. `ollama pull qwen2.5:1.5b`
2. Double-click `Start_Demo.bat` → http://127.0.0.1:8012/dispatch/
3. Rehearse the five demo steps at the end of `docs/DISCUSSION_QA.md`.

## What is new or fixed

| Area | Before | Now | Files |
|---|---|---|---|
| Planning | The LLM only picked options | The LLM writes a full plan first: assessment, reasoning, risks, patient order, staging, steps, backup hospital, fallback. Guardrails correct only broken fields and mark them | `commander/llm_dispatch.py` |
| Model choice | Fixed model name | Uses the largest installed qwen2.5; `DISASTER_MODEL` overrides; rules take over if Ollama is off | `commander/llm_dispatch.py` |
| Memory | None | The last three runs are fed into the next plan (reflect step) | `GuardedPlanner` |
| Time | Steps | SimPy clock in simulated minutes; every unit moves in parallel | `simulation/clock.py`, `simulation/autonomous_dispatch.py` |
| Dynamic events | Replanning crashed on 48 of 48 injected events | 9 event types during the run, plus operator buttons; the last 120 random disrupted runs delivered 729 of 729 patients with 0 crashes and 0 violations | `simulation/scenario.py` |
| Repair | Whole plan cancelled | Only the broken part is renegotiated, in the same conversation; the new booking is made before the old one is released | `commander/repair.py` (new) |
| Ambulance | Could not change hospital | Redirect keeps custody of the patient; free ambulances are staged near the scene | `agents/emergency_vehicle/agent.py` (Mahmoud) |
| Road agent | Routes only from the station | Routes continue from where the ambulance is now | `agents/road_traffic/agent.py` (Mahmoud) |
| Hospital | Yes or no | Second negotiation round: surge bed for critical or high patients | `agents/hospital/agent.py`, `commander/negotiation.py` (Yousef) |
| Rule A | – | A refused offer is not asked again (from Ahmed's branch) | `commander/decision.py` |
| Rule B | – | Closer-ambulance tie-break in step mode (Ahmed); the LLM mode uses total-time ranking instead | `simulation/parallel_policy.py` |
| Monitoring | – | Every booking is checked after each step; a hospital that silently drops a bed is noticed | `AutonomousDispatch.monitor()` |
| Page | Map only | Plan tab, Patients tab, Messages dialog per patient, "Why this decision", "Change the situation" menu, LLM/rules indicator | `city_ui_dispatch/` |
| Evaluation | Ahmed's 30-seed step-mode run | Plus 90 unseen incidents × 6 policies + 2 baselines, scalability, robustness, worked example, LLM against rules | `evaluation/dispatch_benchmark.py` |
| Docs | – | Report mapped to every criterion, Q&A, slides | `docs/` |

## Numbers everyone should know

- 351 / 351 handovers, **0 violations**, median **60 min** (90 unseen incidents).
- Nearest ambulance that waits for safety: 61 min but **173 violations**.
- Plain nearest ambulance: 38 min but **770 violations** (651 unsafe scene entries).
- Earlier rules: **65 patients left open** on the same seeds.
- Staging saves 7 min (median), total-time ranking 2 min, partial repair keeps 144 more commitments.
- Worked example (seed 43001): road closed at min 32 → rerouted, everything kept; hospital full at min 35 → new hospital in 13 ms, rescue and ambulance kept, handover at min 58.

## Four questions you will get

- **Negotiation or communication?** Both: FIPA-style messages are the communication; Contract Net with a second counter-offer round is the negotiation (multi-stage).
- **Which model?** qwen2.5 via Ollama, local, 1.5b on our laptops. It cannot create options, only choose among safe ones.
- **Sequential or parallel?** Units in parallel, proposals collected concurrently, commitments serialized by a lock to avoid double booking.
- **Agent types?** Commander: utility-based with an LLM deliberative layer. Others: model-based with goals.

Full answers: `docs/DISCUSSION_QA.md`.
