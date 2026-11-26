# Autonomous CI/CD Release Health & Rollback System

SWE412 (Designing Intelligent Agents) group project.

## Overview

When software teams release a new version of an app (`v2`), they often send a small percentage of users to it first (called a canary release) while keeping most users on the old stable version (`v1`).

This project simulates that process using three cooperating Python agents that watch the app and decide what to do next:
- **PROCEED:** Everything looks healthy, so send more traffic to `v2` (10% -> 25% -> 50% -> 100%).
- **PAUSE:** Metrics look slightly off or incomplete, so hold the current traffic split and wait.
- **ROLLBACK:** Something is broken or crashing, so immediately send 100% of users back to the safe `v1` version. If the automatic rollback fails, the system prints manual recovery steps for a human operator (and triggers an escalation alert on the dashboard).

Everything runs locally on one computer against a simulated staging service.

## Files in This Repository

- `app/service.py` — The simulated web service (`v1` and `v2`) that generates health stats, error logs, and traffic splits.
- `app/dashboard.html` — Live Release Health Control Center web UI with one-click scenario playback, real-time telemetry sparklines, inter-agent FIPA-ACL message timeline, and human escalation modal.
- `api.py` — FastAPI web layer serving `/dashboard` and `/run-orchestrator` on top of `app/service.py`.
- `agents/monitor.py` — Subsumption-architecture reactive agent that watches response speed and error rates, triggering an immediate rollback on crashes.
- `agents/investigator.py` — Deliberative LLM-powered agent (with offline mock fallback) that reads error logs to diagnose ambiguous degradation.
- `agents/commander.py` — BDI agent that decides (`PROCEED`, `PAUSE`, or `ROLLBACK`), updates the traffic split, and verifies actuation.
- `orchestrator.py` — Connects the three agents in a sense-think-act-reflect loop: Monitor -> Investigator -> Commander.
- `simulator/run_scenarios.py` — CLI runner executing 5 automated test cases (healthy release, missing data, sudden crash, database timeout + failed rollback, and minor warning).
- `tests/test_agents.py` — Automated `pytest` suite covering all agents, edge cases, and scenarios offline.

## How to Run the Project

Make sure Python 3.9 or newer is installed on your computer.

1. Open a terminal in the project folder and install the required libraries:
   pip install -r requirements.txt
2. Option A — Run with the Live Web Dashboard (recommended):
   uvicorn api:app --port 8000
   Then open http://127.0.0.1:8000/dashboard in your browser.
3. Option B — Run the CLI Scenario Simulator:
   Start the service in one terminal:
   uvicorn app.service:app --port 8000
   In a second terminal in the same folder, run:
   python simulator/run_scenarios.py
4. Run Automated Unit & Regression Tests:
   python -m pytest -q

## Team Roles

- `app/service.py` — Simulated Service Environment
- `agents/monitor.py` — Monitor Agent
- `agents/investigator.py` — Investigator Agent
- `agents/commander.py` — Commander Agent
- `simulator/run_scenarios.py` — Scenario Simulator
- `orchestrator.py` — Shared Agent Loop
