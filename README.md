# Autonomous CI/CD Release Health & Automatic Rollback Multi-Agent System (MVP, ~25-30%)

SWE412: Designing Intelligent Agents. Runs fully locally with Python + FastAPI.
Kubernetes, Istio, ChromaDB and the live dashboard are **stubbed/simulated** and arrive in later phases.
Everything targets a simulated **staging** service only. Nothing touches production.

## What it does

A canary release (`v2`) is watched by three cooperating agents. Every cycle they choose one of
`PROCEED` (expand v2 traffic), `PAUSE` (hold traffic) or `ROLLBACK` (v2 traffic back to 0%).
If an automated rollback fails verification, a human gets exact CLI recovery commands.

## Architecture

```
            +-----------------------------+
            |  app/service.py  (v2 app)   |  <- environment: /healthz /metrics /logs /traffic
            +--------------+--------------+
                           | sensors
   OBSERVE        +--------v--------+
                  |  Monitor Agent  |  Reactive SUBSUMPTION: crash or 5xx>5% => instant ROLLBACK
                  +----+------+-----+
          ambiguous    |      | telemetry / reflex
   REASON    +---------v--+   |
             | Investigator|  |  Agentic AI: LLM reads stack traces (mock LLM offline)
             +------+------+  |  + stub for RAG post-mortem memory (Phase 3)
                    | diagnosis
                  +-v---------v-----+
   ACT + REFLECT  | Commander Agent |  BDI: update_beliefs -> deliberate -> act -> verify
                  +--------+--------+  + human-in-the-loop fallback (CLI runbook)
                           v  POST /traffic (actuate), GET /traffic (verify)
                  traffic split (v1 / v2) held by the environment
```

`orchestrator.py` is the only file that knows the order of the agents. Agents never import each
other; they exchange plain Python dicts. This means no circular imports.

## Module map (one owner per file, one Git branch each)

| Owner      | File                          | Role                                              |
|------------|-------------------------------|---------------------------------------------------|
| Teammate 1 | `app/service.py`              | Target microservice (health, metrics, logs, traffic split)|
| Teammate 2 | `agents/monitor.py`           | Monitor Agent (Subsumption safety reflex)         |
| Teammate 3 | `agents/investigator.py`      | Investigator Agent (LLM log diagnosis, RAG stub)  |
| Teammate 4 | `agents/commander.py`         | Commander Agent (BDI, actuation, human fallback)  |
| Teammate 5 | `simulator/run_scenarios.py`  | 5 progressive scenarios + PASS/FAIL summary       |
| Shared     | `orchestrator.py`             | Observe -> Reason -> Act -> Reflect cycle         |

## Setup and run

Requires Python 3.9+. From the project root:

```bash
# 1. Create and activate a virtual environment (recommended)
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Terminal A: start the target app
uvicorn app.service:app --port 8000

# 4. Terminal B: run the 5 scenarios
python simulator/run_scenarios.py
#    optional: python simulator/run_scenarios.py --pause   (wait for Enter between scenarios)
```

No API key needed: without `OPENAI_API_KEY` the Investigator uses a built-in mock LLM.
To use a real LLM, create a `.env` file containing `OPENAI_API_KEY=sk-...`.

Try things by hand while the app runs:

```bash
curl -X POST localhost:8000/set-mode -H "Content-Type: application/json" -d '{"mode":"degraded"}'
curl localhost:8000/metrics
curl localhost:8000/logs
curl localhost:8000/traffic       # {"v1":90,"v2":10}
curl -X POST localhost:8000/traffic -H "Content-Type: application/json" -d '{"v2":25}'
python orchestrator.py            # run a single agent cycle
```

Modes: `healthy`, `degraded`, `crashing`, `incomplete_metrics`, `warning`.
(`warning` = p95 340 ms / 1.2% errors, `WARNING` logs only, no stack trace.)
`POST /set-mode` also resets the traffic split to 90/10 so scenarios start cleanly.

## Expected scenario results

| # | Scenario                                         | Expected                         |
|---|--------------------------------------------------|----------------------------------|
| 1 | Healthy canary (4 ticks)                         | PROCEED x3 (10% -> 25% -> 50% -> 100%), then COMPLETE at 100% |
| 2 | Missing metrics                                  | PAUSE                            |
| 3 | Critical crash (+1 tick after mode -> healthy)   | ROLLBACK by Monitor reflex, then ROLLED_BACK (v2 stays 0%) |
| 4 | Slow + DB timeout trace + failed rollback        | ROLLBACK, then human CLI runbook |
| 5 | `warning` mode (slightly over SLO, no traceback) | Investigator `medium` severity -> PAUSE |

## SWE412 concept map

| Concept | Where it lives | How |
|---------|----------------|-----|
| **PEAS environment** | `app/service.py` | Performance: SLOs (p95 < 300 ms, errors < 1%). Environment: the canary service. Actuators: `POST /traffic`, `POST /set-mode`. Sensors: `/healthz`, `/metrics`, `/logs`, `GET /traffic`. Partially observable and stochastic (jittered metrics, `incomplete_metrics`, malformed payloads). |
| **Subsumption layers** (Brooks) | `agents/monitor.py` | Layer 0 safety reflex > Layer 1 missing/malformed signal > Layer 2 SLO ambiguity > Layer 3 default. A higher layer that fires overrides all lower ones, with no planning. |
| **BDI intention persistence** | `agents/commander.py` | Beliefs (telemetry, traffic re-read from the environment), Desires (SLOs), Intentions as commitments. After a rollback the agent stays `ROLLED_BACK` (v2 held at 0%) even if the service looks healthy again; at 100% with SLOs met it commits to `COMPLETE`. Only a new Commander/Orchestrator resets this. |
| **FIPA-ACL speech acts** | all agents, `orchestrator.py` | Messages keep their plain dict keys and add `performative`, `sender`, `receiver`, `ontology` (`canary-slo-v1`). Monitor **informs**, Investigator **proposes**, Commander **requests** the cluster to change traffic. The orchestrator prints them, e.g. `[Monitor -> Commander] (inform) ...`. |
| **Autonomic self-reconfiguration** | Monitor + Investigator + Commander | A MAPE-K style loop: Monitor, Analyze (Investigator), Plan (BDI deliberate), Execute (`POST /traffic`), with Knowledge in the beliefs and the RAG stub. The system reconfigures itself (traffic split, rollback) without a human, and escalates to a human CLI runbook when verification of the environment fails. |

## Not built yet (later phases)

Real Kubernetes/Istio actuation, ChromaDB RAG memory (`retrieve_past_postmortems()` stub),
Streamlit/React dashboard, GitHub Actions/ArgoCD pipeline, fixed-threshold baseline benchmark.
