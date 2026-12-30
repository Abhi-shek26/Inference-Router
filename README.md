# InferenceRouter

**An inference gateway that routes text requests, recovers from provider failures and tracks usage per project.** Applications call one OpenAI-style chat endpoint. Operators can trace a request across attempts without storing prompts or answers in the gateway ledger.

[**Explore the guest dashboard**](https://inference-router-demo.onrender.com/guest) · [Run the public demo](https://inference-router-demo.onrender.com/demo) · [Watch the walkthrough](walkthrough.webm) · [Read the benchmarks](BENCHMARKS.md) · [Set up the gateway](OPERATIONS.md)

## Explore without signing in

Open the [guest dashboard](https://inference-router-demo.onrender.com/guest) and select **Run fallback test**. Follow the new request ID in **Activity**, try your own sample text in **Playground**, then compare **Analytics** and **Monitoring**. The gateway runs the real simulation code. Sample projects, budget totals and recent results live in browser memory and reset on reload. Use non-sensitive text. No project key, operator login or paid provider is involved.

## See a request recover

Open the [routing demo](https://inference-router-demo.onrender.com/demo), choose **Provider failure** and click **Run simulation**. The primary returns HTTP 503 before sending text. The secondary answers with HTTP 200. Compare that path with **Normal request**, **Lowest cost** and **Complex question**.

The demo runs fixed prompts against isolated mock providers. It needs no key, spends no credits and writes nothing to project history. The free host may take a moment to wake up.

![Animated routing walkthrough showing primary failure, secondary recovery and a project trace](walkthrough.gif)

## What was measured

| Environment | Workload | Observed result |
| --- | --- | --- |
| Local Docker with PostgreSQL and Redis | 1,000 simulated requests, 10 workers | **86.05 requests/s**, 166.35 ms p95 and 100/100 injected failures recovered |
| Local SQLite, three repeat runs | 3 × 1,000 simulated requests, 10 workers | **3,000 successful responses**, 300/300 recoveries and matching token and charge totals in every run |
| Deployed SolveAI → InferenceRouter → Qubrid | One private GPT-OSS 120B request | **183 tokens**, 406 ms at the provider, 676.93 ms at the gateway and 1,513 ms in SolveAI |

The load tests measure gateway behavior with simulated providers. The live request verifies integration only. Its latency measurements overlap. [Method, run-by-run results and limitations](BENCHMARKS.md)

## Architecture

```mermaid
flowchart TD
    A["SolveAI or another backend"] -->|"Project key"| G["FastAPI gateway"]
    G -->|"Project data and budget holds"| P[("PostgreSQL ledger")]
    G -->|"Check request quota"| R[("Redis token bucket")]
    G --> D{"Routing policy and circuit state"}
    D --> F["Primary provider"]
    D --> S["Secondary provider"]
    D -. "Private trial only" .-> Q["Qubrid GPT-OSS"]
    F --> U["Finalize usage and outcome"]
    S --> U
    Q --> U
    U --> P
    C["React operator console"] -->|"History and analytics"| G
    M["Prometheus"] -->|"Scrape metrics"| G
    V["Grafana"] --> M
```

Authentication comes before rate limiting. The gateway only reserves budget after the rate check passes. PostgreSQL stores projects, budget reservations and request history. Redis shares rate limits across workers. Each worker maintains its own circuit state, latency samples and counters. The local quick start uses SQLite and in-memory rate limits. Prometheus and Grafana are optional.

### What happens when a provider fails?

```mermaid
sequenceDiagram
    participant C as Client backend
    participant G as Gateway
    participant L as Ledger
    participant P as Primary
    participant S as Secondary
    C->>G: POST /v1/chat/completions
    Note over G: Authenticate, check rate limit and rank routes
    G->>L: Reserve estimated maximum once
    G->>P: Attempt request
    alt Retryable failure before output
        P-->>G: 503
        G->>S: Try eligible secondary
        S-->>G: Answer and token usage
        G->>L: Record both attempts and reconcile usage
        G-->>C: Answer, provider and request ID
    else Stream interrupted after output begins
        P-->>G: Partial stream
        G-->>C: Forward received text
        P--xG: Connection lost
        G->>L: Record interruption
        G-->>C: End stream without replay
    end
```

Replaying a partial answer could duplicate text or combine incompatible completions. Once streaming starts, the gateway ends an interrupted stream without switching providers. If usage is missing, the ledger retains the reservation for review.

## Engineering decisions

| Problem | Implementation |
| --- | --- |
| Providers slow down or fail | [Adaptive routing](gateway/routing.py) ranks recent first-packet times and penalizes retryable failures. [Circuit breakers](gateway/reliability.py) let one recovery probe through after cooldown. |
| Multiple clients compete for quota | [One Redis script](gateway/limits.py) refills and consumes tokens atomically using Redis time. A Redis error blocks admission. |
| Concurrent requests could exceed a budget | [Conditional SQL updates](gateway/store.py) reserve estimated costs in integer microdollars before dispatch and reconcile them on completion. Estimates can differ from provider invoices. |
| Operators need to explain a response | [The console](web/app.tsx) links request IDs to routes, latency, outcomes, token counts and charges. [Health checks](gateway/console.py) separate dependency readiness from worker counters. |

## Try it locally

Use Python 3.11+ and Node.js 20.19+ in a fresh checkout. In PowerShell, run the following commands.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
.\start.ps1
```

Open [the local demo](http://127.0.0.1:8000/demo) or sign in to [the operator console](http://127.0.0.1:8000) with the key printed by the launcher. Create a project with the primary provider selected. In **Playground**, send `/fail` in Simulation mode. Search **Activity** for the returned request ID.

For an application backend, use a project key in the [Python example](OPERATIONS.md#connect-a-client). Keep the operator key private. The API supports text chat and server-sent events. Image requests are outside this gateway’s scope.

## Verify the implementation

```powershell
python -m pytest -q
python -m bench.run --requests 1000 --concurrency 10
python ops.py bench --requests 1000 --concurrency 10
```

The last command requires Docker and creates a disposable PostgreSQL and Redis stack. Neither benchmark calls a live model.

[Docker setup](OPERATIONS.md#local-docker-lab) · [Monitoring and recovery](OPERATIONS.md#operations) · [Live configuration](OPERATIONS.md#live-configuration) · [Private SolveAI check](OPERATIONS.md#optional-private-solveai-check)
