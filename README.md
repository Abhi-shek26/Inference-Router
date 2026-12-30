# InferenceRouter

InferenceRouter sits between your application backend and its text generation providers. Your app sends one chat request. The gateway chooses a provider, handles eligible failures and records the route, latency and estimated cost against a project budget.

[**Explore as guest**](https://inference-router-demo.onrender.com/guest) · [Run a guided demo](https://inference-router-demo.onrender.com/demo) · [Watch the walkthrough](walkthrough.webm)

Imagine a study app that answers questions using two AI services. A student asks "What is gravity?" just as the first service goes offline. InferenceRouter can send the same question to the second service before any answer reaches the student. The student sees one reply. The developer can look up both attempts with one request ID.

The app always calls `POST /v1/chat/completions` with the model alias `default-chat`. The gateway maps that alias to the configured model at each provider. This lets the operator change which provider gets the first attempt without changing the app's request format.

## Documentation

| File | What you'll find | Start here if you want to… |
| --- | --- | --- |
| [README.md](README.md) | A guided tour, architecture diagram, local setup and a complete request example. | [See a provider failure](#try-a-provider-failure) |
| [INTEGRATION.md](INTEGRATION.md) | Working Node.js and Python clients, environment variables, accepted request fields, streaming and HTTP errors. | [Connect an existing backend](INTEGRATION.md#move-an-existing-app) |
| [OPERATIONS.md](OPERATIONS.md) | Operator credentials, project keys, routing policies, Docker and Render setup, monitoring, backups and recovery. | [Find the operator key](OPERATIONS.md#find-or-set-the-operator-key) or [give a developer access](OPERATIONS.md#project-access) |
| [BENCHMARKS.md](BENCHMARKS.md) | Test conditions, latency percentiles, fallback counts, accounting checks and a separate live SolveAI trace. | [Reproduce the workload](BENCHMARKS.md#reproduce-the-workload) |

## Try a provider failure

Open **Explore as guest** and click **Run fallback test**. The primary returns `503` before sending text. The secondary returns `200`. Expand the newest request in **Activity** to see the request ID. In **Playground**, try a full outage and compare the results in **Analytics** and **Monitoring**.

No account, key, fork or installation is required. The free host may take a moment to wake up.

![A simulated request recovers from a primary provider failure](walkthrough.gif)

### What to look for in the guest dashboard

| View | Try this | What it tells you |
| --- | --- | --- |
| **Activity** | Find the newest row after the fallback test. | A failed first attempt and a successful second attempt count as one successful request. |
| **Playground** | Choose **Complexity-aware** and compare `What is a queue?` with `Implement a queue`. | The second prompt contains an engineering keyword, so the simulator tries the primary first. |
| **Analytics** | Run **Full outage**, then check the success rate for a time range that includes the run. | With both providers unavailable, the request fails and contributes no simulated tokens or charge. |
| **Monitoring** | Inspect both providers after the outage. | Their latest simulated results explain why there was no fallback left. |

Switch **Active project** from **Study assistant** to **Support desk** to explore a separate set of sample requests. Guest replies echo the input so you can focus on routing decisions without spending model credits.

## Choose your starting point

| Goal | Where to start | Access |
| --- | --- | --- |
| Explore the dashboard with sample projects | [Guest dashboard](https://inference-router-demo.onrender.com/guest) | Public |
| Compare four fixed routing scenarios | [Guided demo](https://inference-router-demo.onrender.com/demo) | Public |
| Send requests from an app | [Node.js and Python integration](INTEGRATION.md) | Project key from your gateway operator |
| Run your own instance or manage projects | [Setup and operator access](OPERATIONS.md) | Your deployment's `ADMIN_KEY` |
| Review performance and limitations | [Benchmarks and live trace](BENCHMARKS.md) | Public |

The hosted preview has no public admin account or key signup. If you want your own admin console, run a separate instance. If your team already runs one, ask its operator for a project key and gateway URL.

### Who needs a key?

A **project** groups an application's traffic, monthly budget, request limit and routing preference. For example, a team might create `study-dev` and `study-production` so a load test cannot consume the production project's request allowance.

- **Visitors** can use the guest dashboard immediately. They never need an operator key.
- **Developers** receive a gateway URL and a project key from the operator. Store the key on the application server as `INFERENCE_ROUTER_KEY`. A browser or mobile client should call that server.
- **Operators** use the deployment's `ADMIN_KEY` to manage all projects. There is one operator secret per deployment. Moving to a new computer does not create a new admin account.
- **The gateway** holds the upstream provider credentials for live calls. Your app only needs its own project key.

Each project has one active key at a time. Give developers separate projects when they need independent limits or revocation. [How to issue, rotate and revoke keys](OPERATIONS.md#project-access)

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

### How a provider gets chosen

A routing policy decides which provider to try first. A circuit breaker decides whether that provider is currently available. **Fallback** is the next attempt when a request encounters an eligible failure.

| Policy | First choice | Where it works |
| --- | --- | --- |
| Primary first | Prefer the primary whenever available. | Guest and project requests |
| Secondary first | Reverse the order to prefer the secondary. | Guest and project requests |
| Adaptive | Compare recent response times and penalize retryable failures. Providers without recent samples get a turn. | Projects with multiple providers |
| Lowest estimated cost | Compare the price of the input plus the requested maximum output. | Guest and simulated projects |
| Complexity-aware | Prefer the primary for code blocks, engineering keywords, long prompts or multiple questions. Otherwise prefer the secondary. | Guest and simulated projects |

For example, the cost simulator prices the primary at 1 microdollar per input token and 3 per output token. The secondary costs 2 per input token and 1 per output token. With 100 input characters and a 32-token output cap, the estimates are 196 and 232 microdollars, so the primary wins. Raise the cap to 512 and the secondary wins at 712 versus 1,636. The simulator counts one character as one token. Live providers use their own tokenization and pricing.

### What happens during an outage?

For project traffic, three consecutive retryable failures normally open a provider's circuit for 15 seconds. While it is open, that worker skips the provider. After the cooldown, one request tests recovery. An upstream `Retry-After` can impose a longer wait.

With streaming enabled, the app receives text in chunks using server-sent events (SSE). Once the first packet has been forwarded, the gateway will not start a second answer. The client should treat an error event or a missing `[DONE]` marker as an incomplete stream, even when the HTTP status is 200. [Streaming and error handling](INTEGRATION.md#streaming)

### How project limits work

- **Request rate** controls how quickly a project can send requests. A 60 RPM project starts with capacity for 60 requests and replenishes about one request per second. Exhausting it returns HTTP 429.
- **Monthly budget** controls estimated spend. Before dispatch, the gateway reserves funds so concurrent requests cannot all claim the same remaining balance. A request that cannot fit returns HTTP 402. The console displays dollars and the ledger stores integer microdollars, with 1,000,000 microdollars per dollar.
- **Final usage** replaces the reservation when the provider reports token counts. A provider may bill for work even if a connection fails, so compare gateway estimates with provider invoices.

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

### Follow one request from your app to Activity

Keep the gateway running. In a second terminal, [set the gateway URL and project key](INTEGRATION.md#1-get-the-url-and-project-key). For the setup above, the URL is `http://127.0.0.1:8000`. Use a fresh primary-first project in **Simulation** mode. The `/fail` prefix is a simulator instruction. A live provider would receive it as ordinary text.

Run this in Bash, or use the [Node.js](INTEGRATION.md#nodejs-20) or [Python](INTEGRATION.md#python-311) client with the same prompt.

```bash
curl -i "$INFERENCE_ROUTER_URL/v1/chat/completions" \
  -H "Authorization: Bearer $INFERENCE_ROUTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "default-chat",
    "messages": [{"role": "user", "content": "/fail Explain gravity"}],
    "max_tokens": 128
  }'
```

| What to inspect | Expected result |
| --- | --- |
| HTTP status | `200` because the secondary completed the request |
| `X-Provider` | `secondary` |
| `X-Request-ID` | A unique ID you can paste into **Activity** |
| `choices[0].message.content` | `Simulated response: /fail Explain gravity` |
| `usage.total_tokens` | `62` from 21 input characters and 41 output characters |

In the operator console, select the same project and search **Activity** for the header's request ID. The route should show `primary:503 > secondary`. The JSON body's `id` identifies the completion and can repeat in simulation. Use the header to find the gateway record.

For comparison, send `Explain gravity` without the prefix to see the normal path. Send `/outage Explain gravity` to make both simulated providers fail. [Troubleshoot unexpected status codes](INTEGRATION.md#troubleshooting)

## Where to find the implementation

| Question | Source |
| --- | --- |
| Where does a chat request enter the gateway? | [FastAPI endpoints and request lifecycle](gateway/main.py) |
| What counts as a valid message, and how are mock and live responses handled? | [Request types and provider adapters](gateway/providers.py) |
| How does the gateway pick a route and track failures? | [Routing policies](gateway/routing.py) and [circuit breakers](gateway/reliability.py) |
| Where are limits and project usage enforced? | [Rate limiter](gateway/limits.py) and [project ledger](gateway/store.py) |
| How do operator sessions and project management work? | [Sessions](gateway/sessions.py) and [admin endpoints](gateway/admin.py) |
| How are guest requests kept separate? | [Public handlers](gateway/console.py), [guest interface](web/Guest.tsx) and [isolation tests](tests/test_public_demo.py) |
| How are the dashboard and reports built? | [React console](web/app.tsx), [charts](web/Analytics.tsx) and [analytics queries](gateway/analytics.py) |

## Results and scope

A local PostgreSQL and Redis run served **1,000 simulated requests at 86.05 requests/s** with 166.35 ms p95 latency and 100 of 100 injected failures recovered. A separate private SolveAI request verified the live GPT-OSS path. That trial is disabled. [Workloads, timings and caveats](BENCHMARKS.md)

The API covers text chat and server-sent events. It does not implement the full OpenAI API, image input, tool calls or individual operator accounts.

A p95 of 166.35 ms means 95% of measured requests finished within the reported time. The load test measured gateway work with mock providers. The [live SolveAI request](BENCHMARKS.md#one-live-solveai-request) demonstrates that one real request traversed the application, gateway and model provider. It cannot establish live throughput or availability.

## Development checks

```sh
python -m pytest -q
node --test web/stream.test.mjs web/project.test.mjs
npm --prefix web run build
python -m bench.run
```

The benchmark uses simulated providers. The [CI workflow](.github/workflows/check.yml) also exercises PostgreSQL, Redis, Compose and monitoring.
