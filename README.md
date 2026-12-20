# Multi-Agent Disaster Commander

## Overview

An academic multi-agent simulation developed for the
Designing Intelligent Agents course.

The system coordinates disaster mitigation, rescue
operations, emergency vehicles, road networks, and
hospitals through a central Commander Agent.

## Intelligent Agent Concepts

- Heterogeneous multi-agent systems
- Contract Net Protocol
- Model-based and goal-based agents
- Utility-based decision-making
- Agent negotiation and commitments
- Dynamic replanning

## Technology Stack

- Python
- FastAPI
- Pydantic
- SimPy
- NetworkX
- Streamlit
- Pytest

## Team Responsibilities

- Member 1: Integration API and Commander
- Member 2: Incident and Mitigation Agent
- Member 3: Emergency Vehicle and Road Agent
- Member 4: Hospital Agent
- Member 5: Rescue Agent and Dashboard

## Setup (once)

Requires Python 3.12. From the repository root, in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Run the tests

```powershell
python -m pytest -q
```

All tests should pass (725 at the time of writing). A single area can be run
on its own, e.g. `python -m pytest tests/test_incident_mitigation_agent.py -v`.

## Final evaluation (discussion criteria)

The experiments for the final discussion run the real agents in the parallel
city. No Ollama or internet connection is needed.

```powershell
python -m evaluation.final_criteria
python -m evaluation.report_tables
```

The first command takes a few minutes and writes the raw results to
`evaluation/results/final/` (CSV and `summary.json`). The second builds the
results table `evaluation/results/final/RESULTS.md` from them. The report is
[docs/FINAL_REPORT.md](docs/FINAL_REPORT.md) and the slides are
`docs/Final_Discussion_Team3.pptx` (rebuild with
`python docs/presentation/build_deck.py` after `pip install python-pptx`).
Use `--quick` for a short smoke run.

## Autonomous dispatch exercise (Windows)

Install Ollama for Windows and run `ollama pull qwen2.5:7b` once per machine.
Start Ollama, then run `.\Start_City_Parallel.bat` from the project root.
The launcher opens http://127.0.0.1:8012/dispatch/. Click **New run**.
To use another installed Ollama model, set `$env:DISASTER_MODEL="your-model-tag"`
in PowerShell before starting the launcher.

Each run generates a new street grid and one incident with two to five patients.
A street leading directly to the incident closes before crews leave. The cause
matches the hazard and all locations remain reachable. Start a new run for
another incident. The Commander asks the model to assign a suitable crew, prioritize
waiting patients, and select a feasible ambulance/rescue team bundle for a
nearest eligible hospital. Accepted offers still require actual agent commitments.
Expand “Why this decision?” in the dispatch log to see the model’s reasoning. Movement is one road
segment per logical step. A model failure pauses the exercise and displays the
reason. Previous step reviews stored frames; Resume returns through that history.

### Reading the response map

Each open road shows its travel time in simulated minutes, based on its length
and a seeded traffic delay of 0–3 minutes. Dijkstra’s algorithm minimizes the
sum of open road times. Expand **Fastest open route** in the dispatch log to
see the route and the addition. Playback steps are actions, not clock minutes.

Planning leaves the bed count unchanged. A confirmed reservation moves one bed
from free to reserved. Admission moves it from reserved to occupied. The map
and Hospitals panel follow the current action during playback and review.

A petrol tanker can explode midway along a generated street. The wreck blocks
both directions. A fire engine reaches the marked pickup end via open streets.
The fire and the fuel spill must both be under control before rescue and
ambulance entry. The wreck stays on the closed street for the rest of the run.

## Run the system

Every mode runs the real agents of all five members and is local and
in-memory. Run one mode at a time; stop it with Ctrl+C before starting another.

| Mode | Start (Windows) | Open |
|------|-----------------|------|
| Command Center (main presentation) | `Start_Project.bat` | http://127.0.0.1:8501 |
| City map, 1–3 patients | `Start_City.bat` | http://127.0.0.1:8010 |
| Expanded city, 5 hospitals, 1–12 patients | `Start_City_Expanded.bat` | http://127.0.0.1:8011 |
| Parallel city, 4 ambulances, 1–12 patients | `Start_City_Parallel.bat` | http://127.0.0.1:8012 |
| Step-by-step dashboard | see below | http://127.0.0.1:8501 |
| **Discussion demo, no Ollama needed**: step-by-step dashboard + parallel city together | `Start_Discussion.bat` | http://127.0.0.1:8501 and http://127.0.0.1:8012/ |

Details for each mode are in `docs/command_center.md`, `docs/city_simulator.md`,
`docs/expanded_city.md` and `docs/parallel_city.md`.

### Step-by-step dashboard

Start the demo API and the dashboard in two terminals:

```powershell
python -m uvicorn api.demo:create_demo_app --factory --host 127.0.0.1 --port 8000
```

```powershell
python -m streamlit run dashboard/app.py
```

In the dashboard sidebar:

1. **Run the scenario**: press the highlighted button until the patient is handed over.
2. **Cause a problem**: full hospital, closed road, returning gas leak, or rescue failure.
3. **Recover**: make the scene safe, return the team to service, or request a new plan.

Set `COMMANDER_API_URL` to connect to a different API instance. Without the demo
endpoints the dashboard is read-only.

### Technical API

`python -m uvicorn api.operational:create_operational_demo_app --factory --port 8000`
serves the operational simulation API; open http://127.0.0.1:8000/docs.
Endpoints are listed in `docs/operational_api.md`.

## Rescue agent

Register the rescue team with `from agents.rescue import RescueAgent` and `commander.register_agent(RescueAgent("RES-01", update_sink=commander.process_update))`. Flush its queued updates after Commander operations have completed. `begin_extraction()` requires a safe-scene check, supported access requirements, and explicit execution authorization. Use `report_progress()`, `complete_extraction()`, or `fail_extraction()` to report the rescue lifecycle. Completion updates the patient's extraction and transport-readiness state; failure is traced and sent through the Commander's existing replanning path. A plan commitment alone does not start task execution. After a failure, `restore_service()` returns the team once the Commander has released the commitment. In the simulators, `ExecutionCoordinator.begin_rescue()` and `complete_rescue()` drive this agent for a confirmed plan.

## Disclaimer

This project is an academic simulation and is not
intended for real-world emergency response or
medical decision-making.
