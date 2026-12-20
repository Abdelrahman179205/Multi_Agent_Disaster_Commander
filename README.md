# Multi-Agent Disaster Commander (Team 3, SWE412)

A Commander agent and five kinds of local agents handle a building collapse
together: incident and mitigation, rescue teams, ambulances, road and traffic,
and hospitals. A local language model (qwen2.5 via Ollama) writes a plan
before anything moves: it assesses the incident, explains its reasoning, lists
risks, orders the patients and picks between safe offers. The agents still
negotiate and confirm every booking, so the model can never send a unit to an
unsafe place or a full hospital. While the run is going, roads close, hospitals
fill up and ambulances break down. The Commander then repairs only the part of
the plan that broke.

## Start the demo (Windows)

1. Install Python 3.12 or newer from python.org (tick "Add to PATH").
2. Install Ollama from https://ollama.com and run once:
   `ollama pull qwen2.5:1.5b`
   (on 16 GB of RAM or more, `qwen2.5:3b` gives better plans; it is slower.)
3. Double-click **Start_Demo.bat**. The first start installs the packages
   (a few minutes). The browser opens http://127.0.0.1:8012/dispatch/.

The Commander uses the largest qwen2.5 chat model that is installed. To pick
one yourself, run `set DISASTER_MODEL=qwen2.5:3b` before the launcher. If
Ollama is not running, the page shows "Rules only · no LLM" and the same
agents run with the backup rule planner, so the demo never stops.

Other launchers:

| File | What it does |
|---|---|
| `Run_Tests.bat` | Runs all automated tests (about 4 minutes) |
| `Run_Evaluation.bat` | Re-runs the full evaluation, then optionally the LLM comparison |

On Linux or macOS: `python -m venv .venv`, `.venv/bin/pip install -r requirements.txt`,
then `.venv/bin/python launch_city_parallel.py`.

## Using the page

- **Start** creates an incident from a seed. The same seed always gives the
  same map, patients and surprise events.
- **Plan** shows the model's written plan: assessment, reasoning, risks,
  patient order, steps, backup hospital and what to do if it fails. Fields the
  guardrails corrected are marked.
- **Patients** follows each patient from report to handover. "Messages" opens
  the full conversation for that patient (call for proposals, offers,
  refusals, accept, release, redirect) with simulated minutes.
- **Units** and **Hospitals** show who holds what, live.
- **Change the situation** lets you close a road, fill a hospital, break an
  ambulance, make a hospital stop answering, send stale bed numbers, or try a
  late message that would restore a cancelled bed.
- **Why this decision** lists the options the model compared, the one it chose
  and why, and whether the LLM or the rules decided.

## How it fits together

| Folder | Contents |
|---|---|
| `agents/` | The local agents. Each answers calls for proposals, refuses what it cannot do, and keeps its own commitment ledger |
| `commander/` | Negotiation (Contract Net), constraints, ranking, commitment bundles with rollback, partial repair (`repair.py`), the LLM planner and guardrails (`llm_dispatch.py`) |
| `simulation/autonomous_dispatch.py` | The live run: SimPy clock in minutes, parallel units, events, monitoring and recovery |
| `simulation/scenario.py` | Seeds, event sets, configuration (`config/dispatch.json`) |
| `simulation/parallel_city.py` | The shared city: map, agents and audits |
| `api/autonomous.py`, `city_ui_dispatch/` | The dispatch page and its API |
| `city_ui_parallel/`, `dashboard/` | The step-by-step city view and the Streamlit dashboard |
| `evaluation/` | `dispatch_benchmark.py` (LLM mode, all policies, baselines), `final_criteria.py` (step-mode criteria run), `benchmark.py` (first evaluation) |
| `tests/` | 700+ automated tests |
| `docs/` | Final report, discussion Q&A, presentation; `docs/design/` holds the design notes |

## Adding a hospital

Add it to `config/dispatch.json`:

```json
{"events": true,
 "extra_hospitals": [{"id": "HOSP-06", "name": "New Cairo Field Hospital", "beds": 6}]}
```

It gets a road to the network automatically and takes part in every
negotiation from the next run.

## Results

See `docs/FINAL_REPORT.md` and `evaluation/results/dispatch/RESULTS.md`.
Reproduce them with `python -m evaluation.dispatch_benchmark`.
