"""
agents/commander.py  --  COMMANDER AGENT (Owner: Teammate 4)
===========================================================

AGENT THEORY: BDI (Belief-Desire-Intention) DELIBERATION
    BDI is a classic model of rational agents:
        BELIEFS    what the agent thinks is true about the world  (self.beliefs)
        DESIRES    the goals it wants to satisfy                  (the SLO targets below)
        INTENTIONS the plan it commits to right now               (PROCEED / PAUSE / ROLLBACK,
                   plus the terminal commitments ROLLED_BACK and COMPLETE)

    INTENTION PERSISTENCE: intentions are commitments, not whims. After a ROLLBACK the agent
    stays ROLLED_BACK (v2 held at 0%) even if the service looks healthy again, until a human
    starts a new release (new CommanderAgent). Once v2 reaches 100% with SLOs met it is COMPLETE.

    The BDI loop in this file, one call per step of the orchestrator cycle:
        update_beliefs()  ->  deliberate()  ->  act()  ->  verify()

DEVOPS VIEW
    The Commander is the "release manager". It owns the traffic split between v1 (stable)
    and v2 (canary). In production, act() would call `kubectl` / Istio; here it calls
    POST /traffic on app/service.py (a SIMULATED ACTUATOR), and verify() re-reads
    GET /traffic, so the REFLECT step senses the real environment, not its own memory.

HUMAN-IN-THE-LOOP FALLBACK
    Automation can fail (stuck pod, locked Helm release...). If a ROLLBACK cannot be
    verified, the Commander stops pretending and prints exact manual commands for a human.
    In Phase 3 this alert becomes a dashboard pop-up.

This file imports NO other agent: it consumes the plain dicts the others produce.
"""

from typing import Optional

import requests

# --- DESIRES: the goals the agent tries to keep true (Service Level Objectives) ---
SLO_LATENCY_MS = 300
SLO_ERROR_RATE = 0.01

CANARY_STEPS = [10, 25, 50, 100]   # % of traffic v2 may receive, step by step
DEPLOYMENT = "demo-service"        # name used in the human runbook commands
NAMESPACE = "staging"              # SAFETY: we only ever touch the team's staging namespace

# FIPA-ACL envelope for the Commander's actuation requests to the cluster/environment
ACL_ONTOLOGY = "canary-slo-v1"
ACL_ACTUATION = {"performative": "request", "sender": "Commander",
                 "receiver": "Cluster", "ontology": ACL_ONTOLOGY}


class CommanderAgent:
    def __init__(self, simulate_rollback_failure: bool = False,
                 base_url: str = "http://127.0.0.1:8000", timeout: float = 2.0):
        self.base_url = base_url
        self.timeout = timeout
        # BELIEFS (filled by update_beliefs)
        self.beliefs = {
            "telemetry": None,                           # latest RED metrics (or None = missing)
            "traffic": {"v1": 90, "v2": CANARY_STEPS[0]},  # believed split in %; re-synced from GET /traffic
            "missing_signals": [],                       # e.g. ["metrics"]
            "reflex_action": None,                       # set if the Monitor's safety reflex fired
            "diagnosis": None,                           # Investigator's answer, if any
        }
        self.intention: Optional[str] = None
        self.reason: str = ""
        self._expected_v2: Optional[int] = None          # what act() asked the "cluster" to do
        self.simulate_rollback_failure = simulate_rollback_failure  # demo switch for the fallback
        self.rolled_back: bool = False                   # persistent commitment: once True, never re-promote
        self.escalation: Optional[dict] = None           # set when a human must step in (read by the dashboard)

    # ------------------------------------------------------------ 1. BELIEFS
    def update_beliefs(self, observation: dict, diagnosis: Optional[dict] = None) -> dict:
        """Fold the newest messages from Monitor / Investigator into the belief state.
        Also SENSES the traffic split from the environment, so beliefs never rest on a stale guess
        (e.g. a Commander started while v2 is already at 50% must not 'expand' to 25%)."""
        self.escalation = None                        # a new cycle starts with no open human alert
        self.beliefs["telemetry"] = observation["telemetry"]
        self.beliefs["missing_signals"] = observation["missing_signals"]
        self.beliefs["reflex_action"] = observation["reflex_action"]
        self.beliefs["diagnosis"] = diagnosis
        actual_v2 = self._read_v2_traffic()
        if actual_v2 is not None:                     # if the read fails we keep the last belief
            self.beliefs["traffic"] = {"v1": 100 - actual_v2, "v2": actual_v2}
        return self.beliefs

    def _read_v2_traffic(self) -> Optional[int]:
        """SENSOR: GET /traffic on the environment. Returns v2's share in %, or None if unreadable."""
        try:
            resp = requests.get(f"{self.base_url}/traffic", timeout=self.timeout)
            resp.raise_for_status()
            return int(resp.json()["v2"])
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return None

    # ----------------------------------------------------------- 2. DESIRES
    def slo_met(self) -> bool:
        """Desire check: is the service currently inside its SLO targets?"""
        t = self.beliefs["telemetry"]
        return (t is not None
                and t["http_p95_latency_ms"] < SLO_LATENCY_MS
                and t["http_5xx_error_rate"] < SLO_ERROR_RATE)

    # --------------------------------------------------------- 3. INTENTIONS
    def deliberate(self) -> str:
        """Pick ONE intention from beliefs + desires. Rules are in priority order."""
        b = self.beliefs
        sev = b["diagnosis"]["severity"] if b["diagnosis"] else None

        if self.rolled_back:
            # INTENTION PERSISTENCE: a rollback is a commitment. Looking healthy again is not
            # permission to re-expand v2; that needs a human (a new Commander/Orchestrator).
            self.intention, self.reason = "ROLLED_BACK", "Rollback is a persistent commitment: holding v2 at 0% until a human restarts the release"
        elif b["reflex_action"] == "ROLLBACK":
            self.intention, self.reason = "ROLLBACK", "Monitor's safety reflex demanded a rollback"
            self.rolled_back = True
        elif sev in ("high", "critical"):
            self.intention, self.reason = "ROLLBACK", f"Investigator reports {sev} severity: {b['diagnosis']['root_cause']}"
            self.rolled_back = True
        elif b["missing_signals"]:
            self.intention, self.reason = "PAUSE", f"Missing signals {b['missing_signals']}: cannot judge safely, holding traffic"
        elif not self.slo_met():
            self.intention, self.reason = "PAUSE", "SLO not met but no severe diagnosis: holding traffic"
        elif b["traffic"]["v2"] == 100:
            self.intention, self.reason = "COMPLETE", "SLOs met and v2 is at 100%: canary rollout complete"
        else:
            self.intention, self.reason = "PROCEED", "SLOs met: safe to expand v2"
        return self.intention

    # ------------------------------------------------------------- 4. ACT
    def act(self, intention: str) -> str:
        """Execute the intention with the (simulated) actuators. Returns a description."""
        if intention == "PROCEED":
            current = self.beliefs["traffic"]["v2"]
            nxt = next((s for s in CANARY_STEPS if s > current), 100)
            self._expected_v2 = nxt
            self._set_traffic(nxt)
            return f"expanded v2 traffic {current}% -> {nxt}%"
        if intention == "PAUSE":
            self._expected_v2 = self.beliefs["traffic"]["v2"]
            return f"holding v2 traffic at {self._expected_v2}%"
        if intention == "COMPLETE":
            self._expected_v2 = 100
            return "canary rollout complete: holding v2 traffic at 100%"
        if intention == "ROLLED_BACK":
            # Hold v2 at 0%. Re-asserting it is idempotent and keeps the commitment even if the
            # environment's split was reset behind our back.
            self._expected_v2 = 0
            self._set_traffic(0)
            return "rollback persists: holding v2 traffic at 0%"
        # ROLLBACK
        self.rolled_back = True
        self._expected_v2 = 0
        self._set_traffic(0)
        return "requested rollback: v2 traffic -> 0%  (equivalent to `kubectl rollout undo`)"

    def _set_traffic(self, v2_percent: int) -> None:
        """SIMULATED ACTUATOR: POST /traffic on the environment (real version: Istio / kubectl)."""
        if self.simulate_rollback_failure and v2_percent == 0:
            return  # pretend a stuck pod / Istio rule ignored our request: NO call is made
        try:
            resp = requests.post(f"{self.base_url}/traffic", json={"v2": v2_percent}, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException:
            return  # actuation failed: beliefs stay as they were and verify() will notice
        self.beliefs["traffic"] = {"v1": 100 - v2_percent, "v2": v2_percent}

    # ---------------------------------------------------------- 5. VERIFY
    def verify(self) -> bool:
        """Re-read the ENVIRONMENT (GET /traffic) and check the action really took effect."""
        actual_v2 = self._read_v2_traffic()
        if actual_v2 is None:
            ok = False  # cannot sense the environment => cannot confirm the action worked
        else:
            self.beliefs["traffic"] = {"v1": 100 - actual_v2, "v2": actual_v2}  # beliefs follow reality
            ok = actual_v2 == self._expected_v2
        if not ok and self.intention in ("ROLLBACK", "ROLLED_BACK"):
            self._human_fallback()  # automation failed: hand over to a person
        return ok

    def _human_fallback(self) -> None:
        """Human-in-the-loop: print an alert box with exact manual recovery commands and
        keep the same information in `self.escalation` so a dashboard can show it as a pop-up."""
        d, n = DEPLOYMENT, NAMESPACE
        commands = [
            (f"kubectl rollout undo deployment/{d} -n {n}", "roll the deployment back to the previous revision"),
            (f"kubectl rollout status deployment/{d} -n {n}", "wait until the rollback has finished"),
            (f"kubectl get pods -n {n} -l app={d}", "look for stuck / Terminating pods"),
            (f"istioctl analyze -n {n}", "check the routing configuration for errors"),
            (f"kubectl get virtualservice {d} -n {n} -o yaml", "confirm the v2 weight is 0"),
        ]
        reason = f"v2 still receives {self.beliefs['traffic']['v2']}% of traffic (expected 0%)."
        self.escalation = {
            "title": "AUTOMATED ROLLBACK FAILED VERIFICATION",
            "reason": reason,
            "commands": [{"cmd": c, "note": note} for c, note in commands],
        }

        lines = ["!!  AUTOMATED ROLLBACK FAILED VERIFICATION  !!", reason,
                 "Human operator, please run these commands (staging only):", ""]
        lines += [f"  {i}. {c}   ({note})" for i, (c, note) in enumerate(commands, 1)]
        width = max(len(l) for l in lines) + 4
        print("\n" + "#" * width)
        for l in lines:
            print("# " + l.ljust(width - 4) + " #")
        print("#" * width + "\n")
