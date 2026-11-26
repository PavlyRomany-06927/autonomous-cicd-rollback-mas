"""
app/service.py  --  TARGET MICROSERVICE (Owner: Teammate 1)
==========================================================

DEVOPS VIEW
    This is the application being released. In a real pipeline there would be two
    Kubernetes Deployments (v1 = stable, v2 = canary). Here we fake that with ONE
    small FastAPI app whose behaviour we can switch at runtime via /set-mode.

    The modes describe how the NEW version (v2) is behaving:
        "healthy"            -> normal latency, almost no errors
        "degraded"           -> slow + a few errors + a stack trace in the logs
        "crashing"           -> /healthz fails (like a Kubernetes CrashLoopBackOff)
        "incomplete_metrics" -> app is fine, but /metrics returns nothing
                                (simulates a broken Prometheus scrape / missing telemetry)
        "warning"            -> slightly over the SLO (340 ms, 1.2 % errors), WARNING logs
                                only, no stack trace: the "medium severity" case

    The environment also owns the TRAFFIC SPLIT between v1 and v2 (GET/POST /traffic),
    so the Commander's actuation can be verified by sensing the environment itself.

AGENT THEORY VIEW
    In PEAS terms this file is the ENVIRONMENT. The agents SENSE it through
    /healthz, /metrics and /logs (their sensors). It never imports any agent code.

Run it (from the project root). Either of these works:
    uvicorn api:app --port 8000          # service + dashboard (recommended for demos)
    uvicorn app.service:app --port 8000  # service only (no dashboard)
"""

import random
from datetime import datetime
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Target Microservice (canary v2 under test)")

# State: which behaviour is v2 currently showing, and how is traffic split v1/v2 (in %)?
Mode = Literal["healthy", "degraded", "crashing", "incomplete_metrics", "warning"]
DEFAULT_TRAFFIC = {"v1": 90, "v2": 10}   # every scenario starts at a 90/10 canary split
state = {"mode": "healthy", "traffic": dict(DEFAULT_TRAFFIC)}

# ---------------------------------------------------------------------------
# Simulated RED metrics for each mode.
#   Rate     = requests per second
#   Errors   = fraction of requests that returned HTTP 5xx (0.05 == 5 %)
#   Duration = p95 latency in milliseconds
# ---------------------------------------------------------------------------
PROFILES = {
    "healthy":            {"rate": 50, "errors": 0.002, "latency_ms": 120},
    "incomplete_metrics": {"rate": 50, "errors": 0.002, "latency_ms": 120},  # not exposed, see /metrics
    "degraded":           {"rate": 35, "errors": 0.020, "latency_ms": 850},  # ambiguous: slow, not dead
    "crashing":           {"rate": 5,  "errors": 0.450, "latency_ms": 2000},
    "warning":            {"rate": 45, "errors": 0.012, "latency_ms": 340},  # just over SLO (300 ms / 1 %)
}


class ModeRequest(BaseModel):
    """Body of POST /set-mode, e.g. {"mode": "degraded"}"""
    mode: Mode


class TrafficRequest(BaseModel):
    """Body of POST /traffic, e.g. {"v2": 25}. FastAPI answers 422 if v2 is outside 0..100."""
    v2: int = Field(ge=0, le=100)


@app.post("/set-mode")
def set_mode(req: ModeRequest):
    """Switch how v2 behaves. Used by the scenario simulator (and by you, via curl).
    Also resets the traffic split to 90/10 so consecutive scenarios start cleanly."""
    state["mode"] = req.mode
    state["traffic"] = dict(DEFAULT_TRAFFIC)
    return {"mode": state["mode"]}


@app.get("/traffic")
def get_traffic() -> dict:
    """Current traffic split in %, e.g. {"v1": 90, "v2": 10}. The Commander VERIFIES against this."""
    return state["traffic"]


@app.post("/traffic")
def set_traffic(req: TrafficRequest) -> dict:
    """Actuator endpoint (stand-in for an Istio VirtualService / kubectl patch)."""
    state["traffic"] = {"v1": 100 - req.v2, "v2": req.v2}
    return state["traffic"]


@app.get("/healthz")
def healthz():
    """
    Liveness probe, like a Kubernetes `livenessProbe`.
    200 = alive. 503 = the pod is crash-looping.
    """
    if state["mode"] == "crashing":
        raise HTTPException(status_code=503, detail="CrashLoopBackOff")
    return {"status": "ok", "mode": state["mode"]}


@app.get("/metrics")
def metrics() -> Optional[dict]:
    """
    Simulated Prometheus RED metrics for v2 (as JSON to keep things readable).
    Returns null (None) when the pipeline's telemetry is "incomplete".
    """
    if state["mode"] == "incomplete_metrics":
        return None  # -> JSON `null`: the Monitor must cope with missing data

    p = PROFILES[state["mode"]]
    jitter = lambda: random.uniform(0.95, 1.05)  # +/-5 % noise: the world is stochastic
    return {
        "version": "v2",
        "http_requests_per_second": round(p["rate"] * jitter(), 1),   # R
        "http_5xx_error_rate": round(p["errors"] * jitter(), 4),      # E
        "http_p95_latency_ms": round(p["latency_ms"] * jitter(), 1),  # D
    }


@app.get("/logs")
def logs() -> dict:
    """Raw, UNSTRUCTURED application logs. The Investigator agent reads these."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    mode = state["mode"]

    if mode == "degraded":
        text = (
            f"{now} WARNING order-service v2: slow query detected (2.4s)\n"
            f"{now} ERROR   order-service v2: request failed\n"
            "Traceback (most recent call last):\n"
            '  File "app/orders.py", line 88, in create_order\n'
            "    conn = db_pool.acquire(timeout=2.0)\n"
            '  File "app/db.py", line 41, in acquire\n'
            '    raise DatabaseConnectionTimeout("connection pool exhausted after 2.0s")\n'
            "app.db.DatabaseConnectionTimeout: connection pool exhausted after 2.0s\n"
        )
    elif mode == "crashing":
        text = (
            f"{now} CRITICAL order-service v2: failed to start\n"
            "Traceback (most recent call last):\n"
            '  File "app/main.py", line 12, in <module>\n'
            '    password = os.environ["DB_PASSWORD"]\n'
            "KeyError: 'DB_PASSWORD'\n"
        )
    elif mode == "warning":
        text = (
            f"{now} WARNING order-service v2: p95 latency above SLO (slow responses)\n"
            f"{now} WARNING order-service v2: elevated upstream retry rate\n"
            f"{now} INFO    order-service v2: handled 180 requests, 2 slow\n"
        )
    else:  # healthy and incomplete_metrics both have normal-looking logs
        text = f"{now} INFO order-service v2: handled 200 requests, all OK\n"

    return {"mode": mode, "logs": text}
