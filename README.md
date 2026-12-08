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

## Run the Member 5 dashboard

From the repository root, start the sample API and dashboard in separate terminals:

```text
python -m uvicorn api.demo:create_demo_app --factory --host 127.0.0.1 --port 8000
streamlit run dashboard/app.py
```

The demo server runs the real agents of all five members. In the dashboard sidebar:

1. **Run the scenario**: press the highlighted button until the patient is handed over.
2. **Cause a problem**: full hospital, closed road, returning gas leak, or rescue failure.
3. **Recover**: make the scene safe, return the team to service, or request a new plan.

For the presentation, press *Report the incident*, *Ask agents for a plan*, then *Hospital becomes full*, and open the **Replanning** tab.

Set `COMMANDER_API_URL` to connect to a different API instance. Without the demo endpoints the dashboard is read-only.

Register the rescue team with `from agents.rescue import RescueAgent` and `commander.register_agent(RescueAgent("RES-01", update_sink=commander.process_update))`. Flush its queued updates after Commander operations have completed. `begin_extraction()` requires a safe-scene check, supported access requirements, and explicit execution authorization. Use `report_progress()`, `complete_extraction()`, or `fail_extraction()` to report the rescue lifecycle. Completion updates the patient's extraction and transport-readiness state; failure is traced and sent through the Commander's existing replanning path. A plan commitment alone does not start task execution. After a failure, `restore_service()` returns the team once the Commander has released the commitment.

## Disclaimer

This project is an academic simulation and is not
intended for real-world emergency response or
medical decision-making.
