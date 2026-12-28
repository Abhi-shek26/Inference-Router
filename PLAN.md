# InferenceRouter

Goal: a developer can point an existing chat application at one endpoint, enforce project limits and investigate failed requests without storing prompt text.

1. Implement a small OpenAI-compatible text chat contract, reusable HTTP connections, simulated providers and streaming. Test response shape and failover before any output.
2. Add project authentication, key rotation, rate limiting and transactional cost reservations. Test duplicate/concurrent admissions and isolation.
3. Bound outages with circuit breakers and deadlines. Report request outcomes and latency. Exercise partial streams and recovery.
4. Ship an operator interface, repeatable deployment, CI, benchmark and integration instructions. Verify with simulated failures before connecting a paid service.

Scope: one service, ordered pair of compatible upstreams, operator-managed projects. No model training, arbitrary proxy URLs, distributed tracing or autonomous agents. Local mode requires neither cloud accounts nor API credits. Never silently retry after output begins.

