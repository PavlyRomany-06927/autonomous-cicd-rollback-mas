"""
tests/test_agents.py  --  AUTOMATED TESTS (no server needed)
===========================================================

Run from the project root:
    python -m pytest -q

HOW IT WORKS
    The agents talk to the target service with `requests.get/post`. In these tests we swap
    those two functions for a FAKE that calls the REAL service functions from app/service.py
    directly in memory. So the test uses the real environment logic, with no network.
"""

import os
import sys

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import HTTPException  # noqa: E402

from agents.commander import CommanderAgent  # noqa: E402
from agents.investigator import InvestigatorAgent  # noqa: E402
from agents.monitor import MonitorAgent  # noqa: E402
from app import service  # noqa: E402
from orchestrator import Orchestrator  # noqa: E402


# --------------------------------------------------------------------------- fake network
class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def fake_get(url, timeout=None, **_):
    path = "/" + url.split("/", 3)[3]
    if path == "/healthz":
        try:
            return FakeResponse(service.healthz())
        except HTTPException as exc:
            return FakeResponse({"detail": exc.detail}, exc.status_code)
    return FakeResponse({"/metrics": service.metrics, "/logs": service.logs,
                         "/traffic": service.get_traffic}[path]())


def fake_post(url, json=None, timeout=None, **_):
    path = "/" + url.split("/", 3)[3]
    if path == "/traffic":
        return FakeResponse(service.set_traffic(service.TrafficRequest(**json)))
    return FakeResponse(service.set_mode(service.ModeRequest(**json)))


@pytest.fixture(autouse=True)
def fake_environment(monkeypatch):
    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)   # always use the offline mock LLM
    service.set_mode(service.ModeRequest(mode="healthy"))  # also resets traffic to 90/10


URL = "http://test"


def cycle(**kw):
    return Orchestrator(base_url=URL, **kw).run_cycle()


# --------------------------------------------------------------------------- Monitor
def monitor_with(percepts):
    m = MonitorAgent(URL)
    m.sense = lambda: percepts
    return m.observe()


GOOD = {"http_p95_latency_ms": 120, "http_5xx_error_rate": 0.002}


def test_monitor_healthy():
    assert monitor_with({"healthz_ok": True, "metrics": GOOD})["status"] == "HEALTHY"


def test_monitor_reflex_when_healthz_fails():
    obs = monitor_with({"healthz_ok": False, "metrics": GOOD})
    assert obs["reflex_action"] == "ROLLBACK" and obs["status"] == "CRITICAL"


def test_monitor_reflex_when_5xx_above_5_percent():
    obs = monitor_with({"healthz_ok": True, "metrics": {**GOOD, "http_5xx_error_rate": 0.06}})
    assert obs["reflex_action"] == "ROLLBACK"


def test_monitor_missing_metrics_is_not_a_crash():
    obs = monitor_with({"healthz_ok": True, "metrics": None})
    assert obs["status"] == "MISSING_SIGNAL" and obs["reflex_action"] is None and obs["telemetry"] is None


@pytest.mark.parametrize("bad", [{}, {"http_p95_latency_ms": 100}, "oops", [1, 2], {"http_p95_latency_ms": None, "http_5xx_error_rate": 0}])
def test_monitor_malformed_metrics_count_as_missing(bad):
    assert monitor_with({"healthz_ok": True, "metrics": bad})["status"] == "MISSING_SIGNAL"


def test_monitor_slow_service_is_ambiguous():
    obs = monitor_with({"healthz_ok": True, "metrics": {**GOOD, "http_p95_latency_ms": 800}})
    assert obs["status"] == "AMBIGUOUS" and obs["needs_investigation"] and obs["reflex_action"] is None


def test_subsumption_higher_layer_wins():
    # healthz is down AND metrics are missing: the safety reflex (layer 0) must win
    assert monitor_with({"healthz_ok": False, "metrics": None})["reflex_action"] == "ROLLBACK"


# --------------------------------------------------------------------------- Investigator
@pytest.mark.parametrize("mode,severity", [("degraded", "high"), ("crashing", "high"),
                                           ("warning", "medium"), ("healthy", "low")])
def test_investigator_mock_llm(mode, severity):
    service.set_mode(service.ModeRequest(mode=mode))
    d = InvestigatorAgent(URL).diagnose({"telemetry": None, "reason": ""})
    assert d["severity"] == severity and d["source"] == "mock" and d["performative"] == "propose"
    assert {"root_cause", "rationale"} <= d.keys()


def test_rag_stub_returns_empty_list():
    assert InvestigatorAgent(URL).retrieve_past_postmortems("any logs") == []


# --------------------------------------------------------------------------- Commander
def test_commander_syncs_beliefs_from_environment():
    """Regression: a fresh Commander used to assume 10% and 'expand' 50% back down to 25%."""
    service.set_traffic(service.TrafficRequest(v2=50))
    r = cycle()
    assert r["intention"] == "PROCEED" and r["traffic"]["v2"] == 100


def test_rollback_commitment_persists_even_if_service_looks_healthy():
    service.set_mode(service.ModeRequest(mode="crashing"))
    orch = Orchestrator(base_url=URL)
    assert orch.run_cycle()["intention"] == "ROLLBACK"
    service.set_mode(service.ModeRequest(mode="healthy"))   # also resets traffic to 90/10
    r = orch.run_cycle()
    assert r["intention"] == "ROLLED_BACK" and r["traffic"]["v2"] == 0 and r["verified"]


def test_failed_rollback_escalates_to_human(capsys):
    service.set_mode(service.ModeRequest(mode="degraded"))
    r = cycle(simulate_rollback_failure=True)
    assert r["intention"] == "ROLLBACK" and r["verified"] is False
    assert r["escalation"] and any("kubectl rollout undo" in c["cmd"] for c in r["escalation"]["commands"])
    assert "AUTOMATED ROLLBACK FAILED" in capsys.readouterr().out


def test_commander_never_touches_anything_outside_staging():
    c = CommanderAgent(base_url=URL)
    c._human_fallback()
    assert all("-n staging" in x["cmd"] or "-n" not in x["cmd"] for x in c.escalation["commands"])


# --------------------------------------------------------------------------- full scenarios
def run_ticks(n, **kw):
    orch = Orchestrator(base_url=URL, **kw)
    return [orch.run_cycle()["intention"] for _ in range(n)]


def test_scenario_1_healthy_canary():
    assert run_ticks(4) == ["PROCEED", "PROCEED", "PROCEED", "COMPLETE"]
    assert service.get_traffic()["v2"] == 100


def test_scenario_2_missing_metrics_pauses():
    service.set_mode(service.ModeRequest(mode="incomplete_metrics"))
    assert run_ticks(1) == ["PAUSE"]


def test_scenario_3_crash_rolls_back_without_llm():
    service.set_mode(service.ModeRequest(mode="crashing"))
    r = cycle()
    assert r["intention"] == "ROLLBACK" and r["diagnosis"] is None   # reflex skipped the Investigator


def test_scenario_5_warning_pauses_on_medium_severity():
    service.set_mode(service.ModeRequest(mode="warning"))
    r = cycle()
    assert r["intention"] == "PAUSE" and r["diagnosis"]["severity"] == "medium"


def test_cycle_returns_structured_messages_for_the_dashboard():
    r = cycle()
    phases = [m["phase"] for m in r["messages"]]
    assert phases[0] == "OBSERVE" and phases[-1] == "REFLECT"
    assert all({"sender", "receiver", "text"} <= m.keys() for m in r["messages"])
