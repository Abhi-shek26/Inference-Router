# InferenceRouter

InferenceRouter sits between your application backend and its text generation providers. Your app sends one chat request. The gateway chooses a provider, handles eligible failures and records the route, latency and estimated cost against a project budget.

[**Explore as guest**](https://inference-router-demo.onrender.com/guest) · [Run a guided demo](https://inference-router-demo.onrender.com/demo) · [Watch the walkthrough](walkthrough.webm)

## Try a provider failure

Open **Explore as guest** and click **Run fallback test**. The primary returns `503` before sending text. The secondary returns `200`. Expand the newest request in **Activity** to see the request ID. In **Playground**, try a full outage and compare the results in **Analytics** and **Monitoring**.

No account, key, fork or installation is required. The free host may take a moment to wake up.

![A simulated request recovers from a primary provider failure](walkthrough.gif)

## Choose your starting point

| Goal | Where to start | Access |
| --- | --- | --- |
| Explore the dashboard with sample projects | [Guest dashboard](https://inference-router-demo.onrender.com/guest) | Public |
| Compare four fixed routing scenarios | [Guided demo](https://inference-router-demo.onrender.com/demo) | Public |
| Send requests from an app | [Node.js and Python integration](INTEGRATION.md) | Project key from your gateway operator |
| Run your own instance or manage projects | [Setup and operator access](OPERATIONS.md) | Your deployment's `ADMIN_KEY` |
| Review performance and limitations | [Benchmarks and live trace](BENCHMARKS.md) | Public |

The hosted preview has no public admin account or key signup. If you want your own admin console, run a separate instance. If your team already runs one, ask its operator for a project key and gateway URL.

## How the pieces fit together

```mermaid
flowchart LR
    A["App backend"] -->|"Project key"| G["FastAPI gateway"]
    O["Operator console"] -->|"Admin session"| G
    G --> L[("SQLite or PostgreSQL")]
    G --> R["Local or Redis rate limiter"]
    G --> P["Routing and circuit breakers"]
    P --> F["Primary"]
    P --> S["Secondary"]
    V["Guest dashboard or guided demo"] --> D["Isolated simulation"]
    D --> M["Mock providers"]
```

### Public preview

The [guest dashboard](web/Guest.tsx) starts with two sample projects. It sends up to 500 characters of trimmed text to `POST /guest/run`. The [server](gateway/console.py) runs the selected policy against mock providers and returns an attempt list, reply, usage and timing. Use non-sensitive examples because text reaches the server.

Each tab holds the latest 100 entries per sample project. **Reset demo** or a reload restores the examples. Guest charts describe those entries. The guided `/demo` uses fixed inputs instead. Neither path uses project credentials, writes to the project ledger or calls a paid provider. Public simulations skip project admission controls and live circuit state.

### Application traffic

1. The [gateway](gateway/main.py) validates the text request and identifies the project from its bearer key. The [rate limiter](gateway/limits.py) checks the project's requests per minute.
2. The [router](gateway/routing.py) orders candidates. The [ledger](gateway/store.py) reserves the estimated maximum cost once, including the more expensive eligible fallback.
3. The gateway checks [circuit state](gateway/reliability.py) before dispatch. A retryable failure before the first packet can move the request to the next provider. Once streaming begins, switching providers could duplicate text, so an interrupted stream ends there.
4. The ledger records the route and outcome under one request ID. Reported token usage determines the final charge. Missing usage can leave the estimate in place. Request history excludes prompt and answer bodies.
5. The operator can search **Activity** by `X-Request-ID`, compare projects in the console and inspect service health. Optional Prometheus and Grafana monitor the running gateway.

Local development uses SQLite and a single worker with in-memory limits. Shared deployments use PostgreSQL and Redis. Circuit state, recent latency samples and metrics remain local to each worker.

## Run locally

Use Python 3.11+, Node.js 20.19+ and npm. A fresh checkout starts in simulation with no provider credentials required.

```sh
git clone https://github.com/Abhi-shek26/Inference-Router.git
cd Inference-Router
python -m venv .venv
```

**Windows PowerShell**

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
.\start.ps1
```

**macOS or Linux**

```sh
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
(cd web && npm install && npm run build)
export ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf 'Local operator key: %s\n' "$ADMIN_KEY"
python -m uvicorn gateway.main:app --host 127.0.0.1 --port 8000
```

Open the [local console](http://127.0.0.1:8000/) with the key from your private terminal. Choose **+ New project**, select primary first, create the project and save its key. Send `/fail` in **Playground** and check **Activity**. The [local guest dashboard](http://127.0.0.1:8000/guest) stays separate.

For a Docker stack, Render deployment, persistent credentials or live providers, follow the [operator guide](OPERATIONS.md). For an end-to-end client check, follow the [integration guide](INTEGRATION.md).

## Results and scope

A local PostgreSQL and Redis run served **1,000 simulated requests at 86.05 requests/s** with 166.35 ms p95 latency and 100 of 100 injected failures recovered. A separate private SolveAI request verified the live GPT-OSS path. That trial is disabled. [Workloads, timings and caveats](BENCHMARKS.md)

The API covers text chat and server-sent events. It does not implement the full OpenAI API, image input, tool calls or individual operator accounts.

## Development checks

```sh
python -m pytest -q
node --test web/stream.test.mjs web/project.test.mjs
npm --prefix web run build
python -m bench.run
```

The benchmark uses simulated providers. The [CI workflow](.github/workflows/check.yml) also exercises PostgreSQL, Redis, Compose and monitoring.
