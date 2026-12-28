import time
from collections import Counter

from fastapi.responses import PlainTextResponse


class Circuit:
    """Per-worker circuit. Only the event loop mutates this state."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.failures = 0
        self.until = 0
        self.probing = False
        self.generation = 0

    def acquire(self):
        if self.probing or self.until > self.clock():
            return None
        self.probing = bool(self.until)
        return self.generation

    def complete(self, ticket, success, retry_after=0):
        if self.generation != ticket:
            return
        if success:
            self.failures = 0
            self.until = 0
        else:
            self.failures += 1
            if self.probing or self.failures >= 3 or retry_after:
                self.until = self.clock() + max(15, retry_after)
                self.generation += 1
        self.probing = False


class Metrics:
    def __init__(self):
        self.counts = Counter()
        self.seconds = 0.0
        self.fallbacks = 0
        self.live_requests = 0
        self.live_tokens = 0
        self.model_tokens = Counter()
        self.model_attempts = Counter()
        self.buckets = {
            x: 0 for x in (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120)
        }

    def record(self, result, elapsed, fallback):
        self.counts[result] += 1
        self.seconds += elapsed
        self.fallbacks += int(fallback)
        for x in self.buckets:
            self.buckets[x] += int(elapsed <= x)

    def render(self, circuits):
        lines = ["# TYPE ir_requests_total counter"]
        lines.extend(
            f'ir_requests_total{{outcome="{k}"}} {v}' for k, v in self.counts.items()
        )
        for model in ("gpt-oss", "nemotron"):
            lines.append(
                f'ir_qubrid_model_attempts_total{{model="{model}"}} {self.model_attempts[model]}'
            )
            lines.append(
                f'ir_qubrid_model_tokens_total{{model="{model}"}} {self.model_tokens[model]}'
            )
        lines.append(f"ir_fallbacks_total {self.fallbacks}")
        lines.append(f"ir_qubrid_requests_total {self.live_requests}")
        lines.append(f"ir_qubrid_tokens_total {self.live_tokens}")
        lines.extend(
            f'ir_circuit_open{{provider="{name}"}} {int(bool(c.until))}'
            for name, c in circuits.items()
        )
        lines.append("# TYPE ir_duration_seconds histogram")
        lines.extend(
            f'ir_duration_seconds_bucket{{le="{k}"}} {v}'
            for k, v in self.buckets.items()
        )
        count = sum(self.counts.values())
        lines.extend(
            [
                f'ir_duration_seconds_bucket{{le="+Inf"}} {count}',
                f"ir_duration_seconds_count {count}",
                f"ir_duration_seconds_sum {self.seconds}",
            ]
        )
        return PlainTextResponse(
            "\n".join(lines) + "\n", media_type="text/plain; version=0.0.4"
        )
