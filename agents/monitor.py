"""
agents/monitor.py  --  MONITOR AGENT (Owner: Teammate 2)
=======================================================

AGENT THEORY: REACTIVE / SUBSUMPTION ARCHITECTURE (Rodney Brooks)
    A subsumption agent is a stack of simple behaviour LAYERS. Each layer maps a
    percept straight to an action (no planning, no memory). Layers are checked in
    PRIORITY ORDER, and a higher-priority layer that fires SUBSUMES (overrides) every
    layer below it.

        Layer 0  SAFETY REFLEX    healthz down or 5xx > 5 %   -> ROLLBACK immediately
        Layer 1  MISSING SIGNAL   metrics null/malformed      -> flag "partial observability"
        Layer 2  AMBIGUITY        latency/errors above SLO    -> ask the Investigator
        Layer 3  DEFAULT          everything is fine          -> report HEALTHY

DEVOPS VIEW
    The Monitor is our "fast on-call reflex". It polls the same endpoints a
    Kubernetes probe / Prometheus alert would (/healthz and /metrics).

This file imports NO other agent. It just returns a plain dict ("observation") that the
orchestrator passes along. That keeps module boundaries clean.
"""

from typing import Optional

import requests

# --- Thresholds ------------------------------------------------------------
ERROR_RATE_CRITICAL = 0.05   # >5 % HTTP 5xx  => safety reflex (instant rollback)
SLO_LATENCY_MS = 300         # SLO: p95 latency should stay under 300 ms
SLO_ERROR_RATE = 0.01        # SLO: error rate should stay under 1 %

# FIPA-ACL envelope metadata attached to every message this agent sends
ACL_ONTOLOGY = "canary-slo-v1"
REQUIRED_METRIC_KEYS = ("http_p95_latency_ms", "http_5xx_error_rate")


class MonitorAgent:
    def __init__(self, base_url: str, timeout: float = 2.0):
        self.base_url = base_url
        self.timeout = timeout

    # ------------------------------------------------------------------ SENSORS
    def sense(self) -> dict:
        """Poll the service and return raw PERCEPTS (what the agent can see right now)."""
        # Sensor 1: /healthz.  Any failure (503, timeout, refused) counts as "not healthy".
        try:
            healthz_ok = requests.get(f"{self.base_url}/healthz", timeout=self.timeout).status_code == 200
        except requests.RequestException:
            healthz_ok = False

        # Sensor 2: /metrics.  `None` means "I could not observe this" (partial observability).
        metrics: Optional[dict] = None
        try:
            resp = requests.get(f"{self.base_url}/metrics", timeout=self.timeout)
            if resp.status_code == 200:
                metrics = resp.json()  # a dict, or None if the service returned `null`
        except (requests.RequestException, ValueError):
            metrics = None

        return {"healthz_ok": healthz_ok, "metrics": metrics}

    @staticmethod
    def _metrics_valid(m) -> bool:
        """True only if `m` is a dict holding non-null NUMERIC p95 latency and 5xx error rate.
        Guards against `null`, `{}`, partial payloads, lists, strings... (partial observability)."""
        return (isinstance(m, dict)
                and all(isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool)
                        for k in REQUIRED_METRIC_KEYS))

    # ------------------------------------------------------ SUBSUMPTION LAYERS
    # Each layer returns an observation dict if it fires, otherwise None.
    def _layer0_safety_reflex(self, p: dict) -> Optional[dict]:
        if not p["healthz_ok"]:
            return self._obs(p, "CRITICAL", "ROLLBACK",
                             "/healthz failed (CrashLoopBackOff): safety reflex fired")
        m = p["metrics"]
        if self._metrics_valid(m) and m["http_5xx_error_rate"] > ERROR_RATE_CRITICAL:
            return self._obs(p, "CRITICAL", "ROLLBACK",
                             f"5xx error rate {m['http_5xx_error_rate']:.1%} > 5%: safety reflex fired")
        return None

    def _layer1_missing_signal(self, p: dict) -> Optional[dict]:
        if not self._metrics_valid(p["metrics"]):
            # null, {}, or a payload missing latency / error rate: treat all as "cannot observe".
            # Telemetry is reported as None so downstream agents never see a half-filled dict.
            return self._obs({**p, "metrics": None}, "MISSING_SIGNAL", None,
                             "metrics unavailable or incomplete: partial observability, cannot judge the release",
                             missing=["metrics"])
        return None

    def _layer2_ambiguity(self, p: dict) -> Optional[dict]:
        m = p["metrics"]
        if m["http_p95_latency_ms"] > SLO_LATENCY_MS or m["http_5xx_error_rate"] > SLO_ERROR_RATE:
            return self._obs(p, "AMBIGUOUS", None,
                             f"SLO breach but no crash (p95={m['http_p95_latency_ms']}ms, "
                             f"errors={m['http_5xx_error_rate']:.1%}): need log diagnosis",
                             investigate=True)
        return None

    def _layer3_default(self, p: dict) -> dict:
        return self._obs(p, "HEALTHY", None, "all signals within SLO")

    # ------------------------------------------------------------- MAIN ENTRY
    def observe(self) -> dict:
        """Sense, then walk the layers from highest to lowest priority. First hit wins."""
        percepts = self.sense()
        for layer in (self._layer0_safety_reflex, self._layer1_missing_signal, self._layer2_ambiguity):
            result = layer(percepts)
            if result is not None:
                return result  # higher layer SUBSUMES everything below it
        return self._layer3_default(percepts)

    @staticmethod
    def _obs(p: dict, status: str, reflex: Optional[str], reason: str,
             missing: Optional[list] = None, investigate: bool = False) -> dict:
        """Build the message the Monitor sends to the other agents."""
        return {
            "status": status,                      # CRITICAL | MISSING_SIGNAL | AMBIGUOUS | HEALTHY
            "reflex_action": reflex,               # "ROLLBACK" if the safety reflex fired, else None
            "needs_investigation": investigate,    # True -> orchestrator should call the Investigator
            "missing_signals": missing or [],
            "healthz_ok": p["healthz_ok"],
            "telemetry": p["metrics"],             # RED metrics dict, or None
            "reason": reason,
            # --- FIPA-ACL envelope (speech act metadata) ---
            "performative": "inform",
            "sender": "Monitor",
            "receiver": "Orchestrator/Commander",
            "ontology": ACL_ONTOLOGY,
        }
