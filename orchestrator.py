"""
orchestrator.py  --  SHARED ENTRY POINT
======================================

Wires the three agents into ONE decision cycle and prints every inter-agent message:

    OBSERVE  ->  REASON  ->  ACT  ->  REFLECT
    Monitor      Investigator  Commander   Commander
                 + Commander   (BDI act)   (BDI verify)

AGENT THEORY: this is the multi-agent "sense-think-act" loop. The agents never import
each other; they only exchange plain dicts, and THIS file is the only place that knows
the order. (Teammates can therefore edit their own agent file without merge conflicts.)

Run one cycle against a running service:
    python orchestrator.py
"""

import os

from agents.commander import ACL_ACTUATION, CommanderAgent
from agents.investigator import InvestigatorAgent
from agents.monitor import MonitorAgent

TARGET_URL = os.getenv("TARGET_URL", "http://127.0.0.1:8000")


def say(sender: str, receiver: str, text: str, performative: str = "") -> None:
    """Print one inter-agent message, e.g.  [Monitor -> Commander] (inform) ...
    `performative` is the FIPA-ACL speech act carried in the message envelope."""
    tag = f" ({performative})" if performative else ""
    print(f"   [{sender} -> {receiver}]{tag} {text}")


class Orchestrator:
    def __init__(self, base_url: str = TARGET_URL, simulate_rollback_failure: bool = False):
        self.monitor = MonitorAgent(base_url)
        self.investigator = InvestigatorAgent(base_url)
        self.commander = CommanderAgent(simulate_rollback_failure, base_url=base_url)

    def run_cycle(self) -> dict:
        """Run one full cycle and return a summary dict (used by the simulator & dashboard)."""
        messages = []
        phase = "OBSERVE"

        def record(sender: str, receiver: str, text: str, performative: str = "") -> None:
            say(sender, receiver, text, performative)
            messages.append({
                "phase": phase,
                "sender": sender,
                "receiver": receiver,
                "performative": performative,
                "text": text,
            })

        # ---- 1. OBSERVE: the Monitor polls the service (subsumption layers) ----
        print("  -- OBSERVE --")
        obs = self.monitor.observe()
        record("Monitor", "Commander", f"{obs['status']}: {obs['reason']}", obs.get("performative", ""))

        # ---- 2. REASON ----
        phase = "REASON"
        print("  -- REASON --")
        diagnosis = None
        if obs["reflex_action"]:
            # Subsumption: the reflex overrides everything, so we skip slow LLM reasoning.
            record("Monitor", "Investigator", "SKIPPED (safety reflex overrides deliberation)")
        elif obs["needs_investigation"]:
            record("Monitor", "Investigator", "ambiguous degradation, please diagnose the logs", "request")
            diagnosis = self.investigator.diagnose(obs)
            perf = diagnosis.get("performative", "")
            record("Investigator", "Commander",
                   f"[{diagnosis['source']}] severity={diagnosis['severity']} | {diagnosis['root_cause']}", perf)
            record("Investigator", "Commander", f"rationale: {diagnosis['rationale']}", perf)
        else:
            record("Monitor", "Investigator", "not needed")

        self.commander.update_beliefs(obs, diagnosis)
        intention = self.commander.deliberate()
        record("Commander", "(self)", f"BDI intention = {intention}  ({self.commander.reason})")

        # ---- 3. ACT ----
        phase = "ACT"
        print("  -- ACT --")
        what = self.commander.act(intention)
        record("Commander", "Cluster", what, ACL_ACTUATION["performative"])

        # ---- 4. REFLECT ----
        phase = "REFLECT"
        print("  -- REFLECT --")
        verified = self.commander.verify()
        record("Commander", "(self)", "verification " + ("PASSED" if verified else "FAILED"))

        return {
            "observation": obs,
            "diagnosis": diagnosis,
            "intention": intention,
            "verified": verified,
            "traffic": dict(self.commander.beliefs["traffic"]),
            "messages": messages,
            "escalation": self.commander.escalation,
        }


if __name__ == "__main__":
    summary = Orchestrator().run_cycle()
    print(f"\nTraffic split now: {summary['traffic']}")
