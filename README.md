# Autonomous CI/CD Release Health & Rollback System

SWE412 (Designing Intelligent Agents) group project.

## Overview

When software teams release a new version of an app (`v2`), they often send a small percentage of users to it first (called a canary release) while keeping most users on the old stable version (`v1`).

This project simulates that process using three cooperating Python agents that watch the app and decide what to do next:
- **PROCEED:** Everything looks healthy, so send more traffic to `v2` (10% -> 25% -> 50% -> 100%).
- **PAUSE:** Metrics look slightly off or incomplete, so hold the current traffic split and wait.
- **ROLLBACK:** Something is broken or crashing, so immediately send 100% of users back to the safe `v1` version. If the automatic rollback fails, the system prints manual recovery steps for a human operator.

Everything runs locally on one computer against a simulated staging service.

## Files in This Repository

- `app/service.py` — The simulated web service (`v1` and `v2`) that generates health stats, error logs, and traffic splits.
- `agents/monitor.py` — Watches response speed and error rates, and triggers an immediate rollback if the app crashes.
- `agents/investigator.py` — Reads error logs to figure out why the service is slowing down or failing.
- `agents/commander.py` — Makes the final decision (`PROCEED`, `PAUSE`, or `ROLLBACK`) and updates the traffic split.
- `orchestrator.py` — Connects the three agents so they run in order: Monitor -> Investigator -> Commander.
- `simulator/run_scenarios.py` — Runs 5 automated test cases (healthy release, missing data, sudden crash, database timeout, and minor warning) and shows whether each passed.

## How to Run the Project

Make sure Python 3.9 or newer is installed on your computer.

1. Open a terminal in the project folder and install the required libraries:
pip install -r requirements.txt
2. Start the simulated web service:
uvicorn app.service:app --port 8000
3. Open a second terminal in the same folder and run the test scenarios:
python simulator/run_scenarios.py

## Team Roles

- `app/service.py` — Simulated Service Environment
- `agents/monitor.py` — Monitor Agent
- `agents/investigator.py` — Investigator Agent
- `agents/commander.py` — Commander Agent
- `simulator/run_scenarios.py` — Scenario Simulator
- `orchestrator.py` — Shared Agent Loop
