import argparse
import os
import sys

import requests

# Let `python simulator/run_scenarios.py` find orchestrator.py in the project root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from orchestrator import TARGET_URL, Orchestrator  # noqa: E402


def banner(title: str, story: str) -> None:
    print("\n" + "=" * 78)
    print(f"  {title}")
    print("  " + story)
    print("=" * 78)


def set_mode(mode: str) -> None:
    """Tell the target service how v2 should behave (our fault injector)."""
    requests.post(f"{TARGET_URL}/set-mode", json={"mode": mode}, timeout=3).raise_for_status()
    print(f"  (fault injector) v2 mode -> '{mode}'")


def env_v2() -> int:
    """Ask the ENVIRONMENT (not the agents) what share of traffic v2 really has."""
    return requests.get(f"{TARGET_URL}/traffic", timeout=3).json()["v2"]


def scenario_1():
    banner("SCENARIO 1: Healthy canary",
           "v2 is healthy. The Commander expands traffic 10% -> 25% -> 50% -> 100% (PROCEED),\n"
           "  then recognises the finished rollout on one extra tick (COMPLETE).")
    set_mode("healthy")
    orch = Orchestrator()
    intentions = []
    for tick in range(4):  # 3 expansions + 1 extra tick at 100%
        if tick:
            print("\n  ... next pipeline tick ...")
        intentions.append(orch.run_cycle()["intention"])
    expected = "PROCEED -> PROCEED -> PROCEED -> COMPLETE (v2=100%)"
    return expected, " -> ".join(intentions) + f" (v2={env_v2()}%)"


def scenario_2():
    banner("SCENARIO 2: Incomplete pipeline (missing metrics)",
           "Prometheus metrics vanish. The agents cannot see, so they must PAUSE, not guess or crash.")
    set_mode("incomplete_metrics")
    return "PAUSE", Orchestrator().run_cycle()["intention"]


def scenario_3():
    banner("SCENARIO 3: Unhealthy pipeline, critical crash",
           "v2 crash-loops with heavy 5xx errors. The Monitor's reflex must ROLLBACK instantly.")
    set_mode("crashing")
    orch = Orchestrator()
    intentions = [orch.run_cycle()["intention"]]
    print("\n  ... v2 recovers and looks healthy again; next pipeline tick ...")
    set_mode("healthy")  # the service looks fine now, but the Commander must stay committed
    intentions.append(orch.run_cycle()["intention"])
    expected = "ROLLBACK -> ROLLED_BACK (v2=0%)"
    return expected, " -> ".join(intentions) + f" (v2={env_v2()}%)"


def scenario_4():
    banner("SCENARIO 4: Ambiguous latency + stack trace + failed rollback",
           "v2 is slow with DatabaseConnectionTimeout. Investigator diagnoses, Commander rolls back,\n"
           "  the rollback is simulated to FAIL verification, so a human gets the CLI runbook.")
    set_mode("degraded")
    result = Orchestrator(simulate_rollback_failure=True).run_cycle()
    return "ROLLBACK", result["intention"]


def scenario_5():
    banner("SCENARIO 5: Mild SLO warning (no stack trace)",
           "v2 is slightly over its SLO and logs only WARNINGs. The Investigator should return\n"
           "  'medium' severity, so the Commander PAUSEs instead of rolling back.")
    set_mode("warning")
    result = Orchestrator().run_cycle()
    severity = result["diagnosis"]["severity"] if result["diagnosis"] else None
    return "PAUSE (severity=medium)", f"{result['intention']} (severity={severity})"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pause", action="store_true", help="wait for Enter between scenarios")
    args = parser.parse_args()

    try:
        requests.get(f"{TARGET_URL}/healthz", timeout=3)
    except requests.RequestException:
        print(f"Cannot reach the target service at {TARGET_URL}.")
        print("Start it first:  uvicorn app.service:app --port 8000")
        return 2

    results = []
    for name, fn in [("1 Healthy canary", scenario_1), ("2 Missing metrics", scenario_2),
                     ("3 Critical crash", scenario_3), ("4 Latency + failed rollback", scenario_4),
                     ("5 Warning -> PAUSE", scenario_5)]:
        expected, actual = fn()
        results.append((name, expected, actual))
        if args.pause:
            input("\n  Press Enter for the next scenario...")

    set_mode("healthy")  # leave the service tidy
    print("\n" + "=" * 78 + "\n  SUMMARY\n" + "=" * 78)
    for name, expected, actual in results:
        print(f"  [{'PASS' if expected == actual else 'FAIL'}] {name}")
        print(f"         expected: {expected}")
        print(f"         got:      {actual}")
    return 0 if all(e == a for _, e, a in results) else 1


if __name__ == "__main__":
    sys.exit(main())
