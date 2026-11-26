"""
agents/investigator.py  --  INVESTIGATOR AGENT (Owner: Teammate 3)
=================================================================

AGENT THEORY: AGENTIC AI (LLM-powered reasoning)
    Metrics tell us THAT something is wrong; logs tell us WHY. Logs are unstructured
    text, which rule-based code handles badly but an LLM handles well. The Investigator
    is a DELIBERATIVE, knowledge-based agent: it reads evidence, reasons about it and
    returns a structured diagnosis. It never acts on the cluster itself (that is the
    Commander's job), so it stays safe.

DEVOPS VIEW
    This is the "engineer reading the stack trace during an incident" step.

OFFLINE-FRIENDLY
    If OPENAI_API_KEY is not set (or the API call fails), a built-in MOCK LLM answers
    instead, so the demo always runs without internet.
"""

import json
import os
from typing import List

import requests
from dotenv import load_dotenv

load_dotenv()  # reads a local .env file (if any) so OPENAI_API_KEY can live there

# FIPA-ACL envelope metadata attached to every diagnosis this agent sends
ACL_ONTOLOGY = "canary-slo-v1"


class InvestigatorAgent:
    def __init__(self, base_url: str, model: str = "gpt-4o-mini", timeout: float = 5.0):
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self.api_key = os.getenv("OPENAI_API_KEY")  # None -> use the mock LLM

    # ------------------------------------------------------------ MAIN ENTRY
    def diagnose(self, observation: dict) -> dict:
        """
        Input : the Monitor's observation (why we were called)
        Output: {"root_cause": str, "severity": "low|medium|high|critical",
                 "rationale": str, "source": "openai|mock",
                 + FIPA-ACL envelope: performative="propose", sender, receiver, ontology}
        """
        logs = self.fetch_logs()
        past = self.retrieve_past_postmortems(logs)  # RAG memory (stubbed for now)
        prompt = self._build_prompt(observation, logs, past)

        if self.api_key:
            try:
                return self._with_acl(self._call_llm(prompt))
            except Exception as exc:  # network error, bad key, bad JSON ... never crash the cycle
                result = self._mock_llm(logs)
                result["source"] = f"mock (OpenAI call failed: {type(exc).__name__})"
                return self._with_acl(result)
        return self._with_acl(self._mock_llm(logs))

    @staticmethod
    def _with_acl(diagnosis: dict) -> dict:
        """Add the FIPA-ACL envelope: the Investigator PROPOSES a diagnosis to the Commander."""
        diagnosis.update({
            "performative": "propose",
            "sender": "Investigator",
            "receiver": "Commander",
            "ontology": ACL_ONTOLOGY,
        })
        return diagnosis

    # ----------------------------------------------------------------- SENSOR
    def fetch_logs(self) -> str:
        """Read the raw, unstructured logs (including any Python stack trace)."""
        try:
            return requests.get(f"{self.base_url}/logs", timeout=self.timeout).json()["logs"]
        except (requests.RequestException, ValueError, KeyError):
            return ""  # no logs available -> the LLM/mock must say it is unsure

    # ------------------------------------------------------- RAG MEMORY (STUB)
    def retrieve_past_postmortems(self, logs: str) -> List[str]:
        """
        PHASE 3 PLUG-IN POINT  (ChromaDB / RAG memory).

        Future behaviour:
          1. Embed the current stack trace.
          2. Query a vector database (ChromaDB) of past incident post-mortems.
          3. Return the top-k most similar post-mortems as text snippets.
          4. They get added to the LLM prompt so it can say
             "this looks like incident #42, fixed by raising the DB pool size".

        For the MVP we return an empty list: the LLM works from the logs alone.
        """
        return []

    # --------------------------------------------------------------- LLM CALLS
    def _build_prompt(self, observation: dict, logs: str, past: List[str]) -> str:
        past_text = "\n".join(past) if past else "(none yet: RAG memory arrives in Phase 3)"
        return (
            "You are an SRE assistant judging a canary release (v2).\n"
            f"Telemetry: {observation.get('telemetry')}\n"
            f"Monitor note: {observation.get('reason')}\n"
            f"Similar past post-mortems:\n{past_text}\n"
            f"Logs:\n{logs}\n\n"
            'Reply with JSON only: {"root_cause": str, "severity": "low|medium|high|critical", '
            '"rationale": str}'
        )

    def _call_llm(self, prompt: str) -> dict:
        from openai import OpenAI  # imported here so offline mode never needs the package working

        client = OpenAI(api_key=self.api_key)
        reply = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0,
        )
        data = json.loads(reply.choices[0].message.content)
        return {
            "root_cause": data["root_cause"],
            "severity": data["severity"],
            "rationale": data["rationale"],
            "source": "openai",
        }

    def _mock_llm(self, logs: str) -> dict:
        """A tiny pretend-LLM: recognises a few patterns so the demo works offline."""
        if "DatabaseConnectionTimeout" in logs:
            return {
                "root_cause": "Database connection pool exhaustion in v2 (DatabaseConnectionTimeout)",
                "severity": "high",
                "rationale": ("The stack trace shows create_order() waiting 2.0s for a database connection "
                              "and timing out. This matches the high latency and rising 5xx errors, and v1 "
                              "does not show it, so v2 introduced the problem. Rolling back is safest."),
                "source": "mock",
            }
        if "Traceback" in logs:
            return {
                "root_cause": "Unhandled exception in v2 (see stack trace)",
                "severity": "high",
                "rationale": "An unhandled exception is being raised repeatedly, so the release is unstable.",
                "source": "mock",
            }
        if "WARNING" in logs:
            return {
                "root_cause": "Warnings only, no failing code path found",
                "severity": "medium",
                "rationale": "Logs show warnings but no stack trace. Hold traffic and keep watching.",
                "source": "mock",
            }
        return {
            "root_cause": "No clear problem found in logs",
            "severity": "low",
            "rationale": "Logs contain no warnings or stack traces, so the metric breach may be transient.",
            "source": "mock",
        }
