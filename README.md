# Autonomous CI/CD Release Health & Rollback System

SWE412 (Designing Intelligent Agents) course project. This prototype simulates a canary deployment (`v2`) monitored by three cooperating Python agents that decide whether to `PROCEED`, `HOLD`, or `ROLLBACK` a release based on live service metrics.

Everything runs locally using Python and FastAPI against a simulated staging service.

## Project Structure

- `app/service.py` — Simulated staging environment (FastAPI) exposing metrics, logs, and traffic shifting (`v1` vs `v2`).
- `agents/monitor.py` — Watches latency and error rates and flags anomalies.
- `agents/investigator.py` — Checks logs and metrics to identify probable root causes.
- `agents/commander.py` — Decides on `PROCEED`, `HOLD`, or `ROLLBACK` and updates traffic routing.
- `orchestrator.py` — Runs the main sense-diagnose-act loop across the agents.
- `simulator/run_scenarios.py` — Runs multi-cycle test scenarios (healthy release, gradual degradation, sudden spike).

## Setup & Running

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
