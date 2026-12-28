"""Worker-local adaptive ordering. Never sends background probes."""

import re
import time
from collections import deque
from dataclasses import replace


class Routing:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.samples = {}

    def observe(self, name, stream, seconds):
        # None denotes a retryable failure or an interrupted stream.
        history = self.samples.setdefault((name, stream), deque(maxlen=20))
        history.append((self.clock(), seconds))

    def rank(self, providers, circuits, stream):
        now = self.clock()
        rows = []
        for provider in providers:
            name = provider.name
            circuit = circuits[name]
            blocked = circuit.probing or circuit.until > circuit.clock()
            recent = [
                elapsed
                for at, elapsed in self.samples.get((name, stream), ())
                if now - at < 60
            ]
            successes = [v for v in recent if v is not None]
            failures = len(recent) - len(successes)
            # Charge a failure the same weight as the first-packet deadline.
            score = (sum(successes) + 30 * failures) / len(recent) if recent else None
            rows.append(
                {
                    "name": name,
                    "blocked": blocked,
                    "samples": len(recent),
                    "failures": failures,
                    "latency_ms": round(1000 * sum(successes) / len(successes), 1)
                    if successes
                    else None,
                    "score_ms": round(score * 1000, 1) if score is not None else None,
                }
            )
        return sorted(
            rows,
            key=lambda row: (
                row["blocked"],
                -1 if row["score_ms"] is None else row["score_ms"],
            ),
        )

    def order(self, providers, circuits, stream, preferred):
        if preferred != "adaptive" or len(providers) < 2:
            return sorted(providers, key=lambda p: p.name != preferred)
        by_name = {p.name: p for p in providers}
        return [by_name[row["name"]] for row in self.rank(providers, circuits, stream)]


SIMULATION_POLICIES = {"cost", "complexity"}
DEMANDING = re.compile(
    r"\b(prove|derive|debug|implement|optimi[sz]e|refactor|diagnose|design|analy[sz]e)\b"
    r"|\bstep[- ]by[- ]step\b|\btime complexity\b|\btrade[- ]?offs?\b",
    re.IGNORECASE,
)


def complexity_reason(messages):
    prompt = next((m.content for m in reversed(messages) if m.role == "user"), "")
    if "```" in prompt:
        return "Code block"
    if DEMANDING.search(prompt):
        return "Reasoning or engineering keyword"
    if len(prompt.split()) >= 120:
        return "Long prompt (120+ words)"
    if prompt.count("?") >= 2:
        return "Multiple questions"
    return None


def simulation_plan(body, candidates, policy):
    """Illustrative prices in micro-USD per simulated token, never live prices."""
    if not all(p.url.startswith("mock://") for p in candidates):
        raise ValueError("Simulation policy requires mock providers")
    providers = [
        replace(p, input_rate=2, output_rate=1) if p.name == "secondary" else p
        for p in candidates
    ]
    # The simulator reports one input token per character.
    inputs = sum(len(m.content) for m in body.messages)
    costs = {
        p.name: inputs * p.input_rate + body.max_tokens * p.output_rate
        for p in providers
    }
    if policy == "cost":
        providers.sort(key=lambda p: costs[p.name])
        reason = (
            "Lowest estimated cost at the output cap"
            if len(set(costs.values())) > 1
            else "Equal estimated costs"
        )
    elif policy == "complexity":
        signal = complexity_reason(body.messages)
        target = "primary" if signal else "secondary"
        providers.sort(key=lambda p: p.name != target)
        reason = signal or "Short, single task"
    else:
        raise ValueError("Unsupported simulation policy")
    return providers, {
        "policy": policy,
        "reason": reason,
        "first": providers[0].name,
        "costs": costs,
        "max_tokens": body.max_tokens,
    }
