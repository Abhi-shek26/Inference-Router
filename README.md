# InferenceRouter

A self-hosted text chat gateway for comparing routing policies and supervising project spending. One FastAPI service provides an OpenAI-style subset, a React operator console, per-project usage records and Prometheus-format metrics. Simulation is the default.

## Start on Windows

Use Python 3.11+ (tested on 3.14). The local working copy includes an ignored console build. A fresh checkout needs Node 20.19+ and npm to generate it.

```powershell
python -m pip install -r requirements-dev.txt
.\start.ps1
```

If the dependencies and console are already available, just run the script. If script execution is restricted, use these commands with the built console:

```powershell
$env:ADMIN_KEY = python -c "import secrets; print(secrets.token_urlsafe(32))"
Write-Host $env:ADMIN_KEY
python -m uvicorn gateway.main:app
```

Open http://127.0.0.1:8000 and enter the operator key from your own terminal. Keep it private. The console holds it in memory. Create a project with primary selected, copy the project key once and send a prompt. Sign out by reloading. Use only the project key in client applications. The operator has access to every project.

### Three-minute walkthrough

1. In Simulation mode, send hello. Check provider, latency, cost and token usage in the history.
2. Send /fail three times. The primary fails before emitting content and the secondary responds. A normal request now skips the open primary. After 15 seconds, send hello again to test recovery.
3. After recovery, send /outage to see both providers fail. Use /invalid to see rejection without fallback. Send /interrupt with stream=true from an API client to see a partial stream without replay.
4. Create a second project with one request per minute. The second immediate request returns 429. Rotate the key and verify the old one returns 401. Rotation does not reset project limits.

### Connect a client

Set INFERENCE_KEY privately in the calling process. Never put it into browser-side application code. For SolveAI, send text-only tasks through the backend. Vision input is outside the current contract.

```python
import os, httpx
response = httpx.post("http://127.0.0.1:8000/v1/chat/completions",
    headers={"Authorization": "Bearer " + os.environ["INFERENCE_KEY"]},
    json={"model":"default-chat","messages":[{"role":"user","content":"hello"}]},
    timeout=95)
response.raise_for_status()
print(response.headers["X-Provider"], response.json()["choices"][0]["message"])
```

See /docs for the API. Only text messages, temperature, max_tokens, stream and the default-chat alias are accepted. For SSE, read data lines until [DONE]. Treat an error packet or missing terminator as incomplete. No second provider is selected after the first packet.

## Live configuration

Simulation is the default even if provider keys exist. Set ROUTER_MODE=custom only for explicitly billable custom endpoints. For the optional Qubrid trial use ROUTER_MODE=qubrid, QUBRID_API_KEY and QUBRID_NO_PAID_BALANCE=confirmed only after verifying an unfunded account, no automatic payments and remaining eligible free calls. Keep the key out of source control. Do not enable on funded accounts. This confirmation is manual, not an account balance check. Check https://www.qubrid.com/docs/credits-and-top-ups first. The preset sends text to openai/gpt-oss-120b only, caps input bytes and output tokens, records zero estimated cost, and pauses this worker on 402 until restart. No cross-provider retry. If eligibility is uncertain, stay in simulation.

For custom mode set PRIMARY_URL to an HTTPS chat completions endpoint, PRIMARY_KEY to its server-side key, PRIMARY_MODEL to its model ID, and PRIMARY_INPUT_RATE and PRIMARY_OUTPUT_RATE to integer micro-USD per token. A rate of 3 represents $3 per million tokens. Fractional rates need rounding up or a finer accounting unit. Repeat with SECONDARY_ for fallback. Only explicitly configured providers are used once any URL is set. Both must support the same text chat format and streamed usage. Routing can transmit the prompt to both providers. Confirm permission and pricing before use.

Local Python reads process environment variables. Compose also reads a local ignored .env file. For Compose set ADMIN_KEY and DB_PASSWORD to separate random URL-safe strings (32 bytes each), keep DB_PASSWORD stable, then run docker compose up --build. Compose binds the gateway to loopback and keeps PostgreSQL and Redis internal. No external deployment is configured.

## Decisions and boundaries

- The operator picks a preferred provider at project creation. Each candidate gets at most one attempt. A 408, 429, 5xx, connection error or malformed response can trigger fallback. Retry-After in whole seconds suspends that upstream. There is no same-provider retry loop. A timeout can still leave billable work upstream.
- First packet deadline is 30 seconds per candidate, with a shared 90-second upstream deadline. Three consecutive retryable failures open a per-worker circuit for 15 seconds. Only one recovery probe enters. A stream that fails mid-response is never spliced with a new completion.
- The token bucket allows a burst of one minute's quota. Redis mode uses server time and a single atomic script. Redis errors fail closed. In-memory buckets require one worker. Metrics and circuits are process-local in both modes.
- Project keys are random and stored as digests with display prefixes. No prompt bodies or responses are written to the request ledger. Protect the operator endpoint with TLS and access controls before exposing it outside localhost.
- The monthly UTC ledger uses integer micro-USD. A conditional update reserves an estimated maximum using UTF-8 input bytes plus message overhead and the output cap. Finalization adjusts it once using the successful response's token counts. Unavailable and rejected requests release the hold. Missing usage retains the estimate. A crashed process can leave pending holds requiring manual review. Provider-specific tokenization, hidden fees and failed attempts mean this is an estimated cap, not invoice enforcement.
- GET /metrics requires the operator bearer key. Counters cover admitted requests. The histogram measures gateway processing from reservation through response preparation or stream completion. Dashboard latency statistics use the latest 100 records. GET /health is liveness only.
- SQLite queues local transactions through a single connection with WAL. PostgreSQL is the intended shared store. Tables initialize automatically on a fresh database. No schema upgrade or disaster recovery tooling is included.

## Verification

```powershell
python -m pytest -q
ruff check gateway tests bench
python -m bench.run
```

The benchmark starts a temporary loopback server, ignores live providers, creates an isolated SQLite database and sends one warmup then 200 requests at concurrency 10. Every tenth request injects a primary failure. Client times start after acquiring a concurrency slot. Simulated completion delay is 15 ms. These are single runs on Windows, not provider performance or capacity guarantees.

| Local database configuration | Req/s | P50 ms | P95 ms | P99 ms | Secondary responses |
|---|---:|---:|---:|---:|---:|
| Default connection pool | 28.1 | 138.37 | 1930.51 | 2951.51 | 20 |
| Single connection + WAL | 89.2 | 103.04 | 156.87 | 188.07 | 20 |

The optional integration test needs requirements-services.txt and disposable TEST_DATABASE_URL (postgresql+psycopg) and TEST_REDIS_URL instances. CI provisions them. Do not point tests at production. For a UI rebuild, run npm install and npm run build inside web/.

## Local Docker lab

Run `python stack.py` from the repository root with Docker Desktop running. It builds the dashboard and starts an isolated Compose project named ir-local. It disables live routing, uses a separate PostgreSQL volume and leaves the existing SQLite server on port 8000 alone. The first build downloads public packages and container images.

- Open http://127.0.0.1:8100 with ADMIN_KEY from stack.local.
- Open http://127.0.0.1:3300 as admin with GRAFANA_PASSWORD from stack.local. Choose Dashboards > InferenceRouter | Traffic and reliability.
- Send synthetic traffic from a new project to populate the charts. Duration percentiles need several scrapes and recent traffic. Metrics update every five seconds.
- The launcher creates a disposable project, forces fallback, checks the history and a 429 response, revokes the key and checks the Grafana dashboard and a real Prometheus query. The project record remains for inspection.
- Run `python stack.py down` to stop this stack while retaining the PostgreSQL volume. Keep stack.local for subsequent starts. Never share stack.local or metrics.local. Both are ignored by Git and Docker build contexts. The scraper has only metrics access.
- Use `python stack.py config` for offline Compose validation. That command also initializes local secrets. The optional direct PostgreSQL and Redis test in tests/test_services.py runs separately in CI.
