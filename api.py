"""
api.py  --  WEB LAYER: LIVE DASHBOARD + "RUN THE AGENTS" BUTTON  (shared file)
===========================================================================

WHY A SEPARATE FILE?
    app/service.py is the ENVIRONMENT (the thing being released). It must not know that
    agents exist, exactly like a real production service does not know who monitors it.
    This file sits ABOVE both worlds:  it re-uses the environment's `app` and adds
        GET  /dashboard         the live control-center web page (app/dashboard.html)
        POST /run-orchestrator  run N agent cycles and return everything as JSON

    Import direction (no cycles):   api.py  ->  app.service   and   api.py -> orchestrator
                                    orchestrator -> agents.*     (service imports nothing of ours)

Run it (from the project root):
    uvicorn api:app --port 8000
Then open  http://127.0.0.1:8000/dashboard
"""

import contextlib
import io
import threading
from pathlib import Path
from typing import Optional

from fastapi import Request
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.service import ModeRequest, app, set_mode  # re-use the environment's FastAPI app
from orchestrator import Orchestrator

DASHBOARD_FILE = Path(__file__).resolve().parent / "app" / "dashboard.html"

# One Orchestrator is kept between button clicks so the Commander's BDI memory
# (for example "I already rolled back") survives from one tick to the next.
_active: dict = {"orchestrator": None}
# redirect_stdout() is process-wide, so only one run may happen at a time.
_run_lock = threading.Lock()


class OrchestratorRequest(BaseModel):
    reset: bool = False                       # True -> start a brand-new Commander (fresh BDI memory)
    simulate_rollback_failure: bool = False   # True -> pretend a stuck pod ignores the rollback
    ticks: int = Field(default=1, ge=1, le=10)  # how many agent cycles to run back to back
    post_tick_healthy: bool = False           # Scenario 3: after the cycles, make v2 look healthy and run once more


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/dashboard")


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    return FileResponse(DASHBOARD_FILE)


@app.post("/run-orchestrator")
def run_orchestrator(request: Request, req: Optional[OrchestratorRequest] = None):
    """Run the Observe -> Reason -> Act -> Reflect cycle and return structured results."""
    req = req or OrchestratorRequest()
    base_url = str(request.base_url).rstrip("/")   # talk to the same server the browser is using

    with _run_lock:
        if (req.reset or _active["orchestrator"] is None
                or _active["orchestrator"].monitor.base_url != base_url):
            _active["orchestrator"] = Orchestrator(
                base_url=base_url,
                simulate_rollback_failure=req.simulate_rollback_failure,
            )
        else:
            _active["orchestrator"].commander.simulate_rollback_failure = req.simulate_rollback_failure
        orchestrator = _active["orchestrator"]

        buf = io.StringIO()
        results = []
        with contextlib.redirect_stdout(buf):       # keep the terminal-style log for the dashboard
            for tick in range(req.ticks):
                if tick > 0:
                    print("\n  ... next pipeline tick ...")
                results.append(orchestrator.run_cycle())

            if req.post_tick_healthy:
                print("\n  ... v2 recovers and looks healthy again; next pipeline tick ...")
                # set_mode() ALSO resets the environment's traffic split to 90/10. That is the point of
                # Scenario 3: the Commander must notice and re-assert v2 = 0% (rollback persistence).
                set_mode(ModeRequest(mode="healthy"))
                results.append(orchestrator.run_cycle())

    return {
        "intentions": [r["intention"] for r in results],
        "ticks": results,                      # one full summary per cycle (messages, diagnosis, escalation...)
        "latest_result": results[-1],
        "output": buf.getvalue().strip(),
    }
