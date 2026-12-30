# Operator guide

[Overview](README.md) · [Backend integration](INTEGRATION.md) · [Benchmarks](BENCHMARKS.md)

Start with the [local quick start](README.md#run-locally), the [Docker lab](#local-docker-lab) or the [Render blueprint](#render-deployment). All three start in simulation on a fresh install. The public [guest dashboard](https://inference-router-demo.onrender.com/guest) works independently of operator sign-in.

## Who gets which key?

| Role | Credential | Scope |
| --- | --- | --- |
| Visitor | None | `/guest` and `/demo` simulations |
| Gateway owner | `ADMIN_KEY` (operator key) | Manage every project, rotate keys and inspect usage across one deployment |
| Application backend | Project key (`ir_...`) | Send chat requests against one project's limits |
| Upstream adapter | Provider API key | Authenticate the gateway to the configured model service |
| Metrics collector | `METRICS_TOKEN` (20+ characters) | Read `/metrics` |

There is **one operator secret per deployment**. The service has no registration, invite flow, individual admin accounts or per-project admin roles. A new computer does not get a new key. A deployment owner can sign in on another device using the same key over HTTPS. Anyone with that key has full operator privileges. Give independent owners separate deployments with separate databases, credentials and rate-limit stores.

### Find or set the operator key

| How you started the service | Where the key comes from |
| --- | --- |
| Windows `start.ps1` | The script prints a random key in its terminal if `ADMIN_KEY` is unset. Otherwise it uses your existing value. |
| Direct Uvicorn launch | Supply `ADMIN_KEY` in the server process environment. The [shell example](README.md#run-locally) generates one. |
| `python stack.py up` | Read `ADMIN_KEY` in the generated, ignored `stack.local` on the machine running the stack. |
| Direct Docker Compose | Use the value you supplied in the deployment environment or private `.env`. |
| Your own Render Blueprint | [render.yaml](render.yaml) requests a generated value. Open your service's **Environment** settings and locate `ADMIN_KEY`. Only someone with deployment access can retrieve it there. |

For a stable installation, generate a unique random secret once with `python -c "import secrets; print(secrets.token_urlsafe(32))"` in a private terminal. Store it in your deployment's secret manager. The core server requires at least 20 characters and the Render launcher requires at least 32. The standalone Python server reads process variables directly.

If the key is lost or exposed, replace `ADMIN_KEY` at its source and restart or redeploy all gateway workers together. Old operator sessions fail verification under the new secret. Existing projects and project keys remain in the same database. If a project key was also exposed, rotate it separately.

## Project access

1. Sign in at the root of your gateway and click **+ New project**. Give it an identifiable name such as `support-staging`, set **Monthly USD**, requests per minute and routing preference. Choose primary first for a predictable first test.
2. Click **Create project**. In **Playground**, use **Copy key** and save the full value immediately. The database retains only a digest and display prefix. After leaving, a lost key must be replaced.
3. Give the developer the gateway origin and the project key through a private secret-sharing channel. They can follow the [integration guide](INTEGRATION.md) without console access.
4. In **Activity**, match their request ID. If they need independent revocation, billing estimates or quotas, create a separate project for each application, environment or developer.

For example, create `alice-dev` and `bob-dev` with separate limits. Alice's requests consume only her project's quota. Revoking Bob's key leaves Alice's project usable. If both developers share one project, they share its single active key and limits. For end users of one application, keep the key on the backend and manage user identity in that application.

**Rotate key** replaces the old key immediately. Coordinate the backend secret update and restart affected clients. **Revoke** removes access until you issue a replacement with **Rotate key**. Neither action clears recorded usage. There is no overlapping grace period.

### Automating project provisioning

Trusted operator scripts can send `Authorization: Bearer <ADMIN_KEY>` to the [admin API](gateway/admin.py). Keep this separate from application traffic. All paths below are relative to the gateway origin.

| Method and path | Purpose |
| --- | --- |
| `POST /admin/projects` | Send `{"name":"support-staging","budget":1000000,"rpm":60,"preferred":"primary"}`. HTTP 201 returns `id` and `key`. The API budget is in microdollars, so this example sets $1. |
| `GET /admin/projects` | List project IDs, limits, key prefixes and usage. |
| `POST /admin/projects/{pid}/key` | Replace the project's key and return the new secret. |
| `POST /admin/projects/{pid}/key?revoke=true` | Remove access. The returned `key` is null. |
| `POST /admin/projects/{pid}/routing` | Send a preference such as `{"preferred":"adaptive"}`. |
| `GET /admin/projects/{pid}/requests` | Retrieve up to 100 recent records. |

Use the returned project ID for `{pid}`. Keep creation and rotation response bodies out of logs. Retrying either operation can create another project or invalidate a newly issued key.

### Remember me

On a trusted device, check Remember me and select 1, 7 or 30 days. The default selection is 7 days. Leaving it unchecked uses a browser-session cookie with an eight-hour server limit. Refreshing keeps the session. Use Sign out to revoke access on this browser. Other devices have separate sessions. The console does not save project keys between page loads.

The console exchanges the operator key for an opaque HttpOnly cookie scoped to /admin. The database stores a keyed digest and an absolute expiration. A gateway restart preserves access when the database, origin and ADMIN_KEY stay the same. The standalone launcher generates a fresh key if none is configured. Use HTTPS outside loopback. Existing bearer-authenticated clients can keep using their keys.

## Local Docker lab

Run `python stack.py` from the repository root with Docker Desktop running. It builds the dashboard and starts an isolated Compose project named ir-local. It disables live routing, uses a separate PostgreSQL volume and leaves the existing SQLite server on port 8000 alone. The first build downloads public packages and container images.

- Open http://127.0.0.1:8100 with ADMIN_KEY from stack.local.
- Open http://127.0.0.1:3300 as admin with GRAFANA_PASSWORD from stack.local. Choose Dashboards > InferenceRouter | Traffic and reliability.
- Send synthetic traffic from a new project to populate the charts. Duration percentiles need several scrapes and recent traffic. Metrics update every five seconds.
- The launcher creates a disposable project, forces fallback, checks the history and a 429 response, revokes the key and checks the Grafana dashboard and a real Prometheus query. The project record remains for inspection.
- Run `python stack.py down` to stop this stack while retaining the PostgreSQL volume. Keep stack.local for subsequent starts. Never share stack.local or metrics.local. Both are ignored by Git and Docker build contexts. The scraper has only metrics access.
- Use `python stack.py config` for offline Compose validation. That command also initializes local secrets. The optional direct PostgreSQL and Redis test in tests/test_services.py runs separately in CI.

## Render deployment

The [Render launcher](gateway/free_demo.py) requires simulation for the default route. Use the standard server entry point for a custom live deployment. Check your hosting plans and billing limits before provisioning.

The [Render Blueprint](render.yaml) serves the React console and gateway on one HTTPS origin.

1. Create a dedicated Neon Free database. Copy its direct PostgreSQL connection
   string with `sslmode=require`. The launcher selects the psycopg driver.
2. Create an Upstash Redis Free database. Use its TLS `rediss://` URL, not the
   HTTP REST endpoint. The Blueprint uses Ohio. Choose nearby database
   regions where available to minimize round trips.
3. Create a Render Blueprint from
   this repository. Verify one free web service and no paid resources before
   applying. Enter the two URLs privately as `DATABASE_URL` and `REDIS_URL`.
   Never commit these values or upload local credentials. Leave Qubrid unset.
4. First startup initializes the dedicated schema. Check `/health` for liveness
   and visit `/ready` once to verify both dependencies. Avoid continuous readiness
   polling, which can consume free database compute. Allow for cold starts.
5. Sign in at the service URL with the generated Render `ADMIN_KEY`. Keep it
   private. Create a test project, run a simulation and verify its history
   after a restart. Only the project key belongs in a consuming backend.

Deploy updates manually. The launcher trusts forwarded headers only for
this proxy-hosted setup. Do not expose it directly on an unproxied host.

## Verify a project

For a preview check, open /guest in a signed-out tab and run the fallback test. Verify that the new guest record disappears after reload and the operator project history stays unchanged. For the following tests, use an authenticated simulation project.

### Three-minute walkthrough

1. On a fresh primary-first project in Simulation mode, send hello. Check provider, latency, cost and token usage in the history.
2. Send /fail three times. The primary fails before emitting content and the secondary responds. A normal request now skips the open primary. After 15 seconds, send hello again to test recovery.
3. After recovery, send /outage to see both providers fail. Use /invalid to see rejection without fallback. Send /interrupt with stream=true from an API client to see a partial stream without replay.
4. Create a second project with one request per minute. The second immediate request returns 429. Rotate the key and verify the old one returns 401. Rotation does not reset project limits.

### Find a request from another application

Open Activity on the gateway that your application calls. On initial load, the console selects the project enabled for live API trials, otherwise the last project selected in this browser or an active project. The selector groups the automated stack checks separately. Switching projects does not change application routing.

While the tab is visible, request history, project usage and trial counts refresh every five seconds. Switch off auto-refresh to inspect a fixed set of rows. Expand a request ID or paste the ID from the client into search. Only requests that reach the gateway ledger appear here.

Connect provides server-side Node.js and Python examples with a runtime project key. It defaults to the standard endpoint. For local trials, choose Qubrid explicitly for the authorized project. The private cloud trial keeps the console simulated. No example is executed by the console. Use Playground for manual prompts and project key management.

### Project analytics

Open Analytics under the project selector. Choose the last hour, 24 hours, 7 days or 30 days. The report refreshes every 30 seconds while open. Hover, focus or tap a chart column for its local time range and value. The chart includes all recorded requests started in that window. Request history below it searches the latest 100 entries independently by route, request ID and outcome.

The success rate excludes pending requests. Each finished request is attributed to its final route, with total elapsed time including earlier attempts. A fallback path counts once. Token totals include only reported usage. Recorded costs include simulated charges and exclude pending holds. The ledger preserves the original outcome of earlier requests, including empty responses marked successful before empty-stream detection was added.

The operator endpoint is GET /admin/projects/{pid}/analytics?window=24h. It returns aggregate counts, time buckets and final-route statistics without prompt or response text.

## Simulation experiments

Choose Simulation in the playground and change the project's Routing menu. The two experimental policies apply only to simulated requests. Live Qubrid uses its own model selector. If you change the entire gateway to custom providers, choose a supported policy for each project before sending traffic.

- **Cost-aware** (`cost`) compares the price of the supplied input plus the full output limit. Primary costs 1 micro-USD per input token and 3 per output token. Secondary costs 2 and 1 respectively. The simulator counts one character per token. Primary wins ties. These example rates apply only to the two experimental policies.
- **Complexity-aware** (`complexity`) sends the latest user message to primary first for code fences, selected English reasoning or engineering keywords, at least 120 words, or multiple question marks. Otherwise it starts with secondary. This is a rule of thumb and does not measure model quality.

Try the same 100-character prompt with output limits of 32 and 512 in Cost-aware mode. Expect primary then secondary. For Complexity-aware mode compare "What is recursion?" with "Implement binary search". Try "/fail Design an API" to see the fallback path.

Successful responses include an X-Routing-Decision header with the rule, initial choice, actual route and both cost estimates. The dashboard displays these alongside the answer. The budget hold still covers the more expensive fallback and message overhead. The final simulated charge uses the selected provider's reported usage.

## Adaptive routing

Choose Adaptive in the project's Routing menu to let either configured provider handle a request first. Existing projects keep their saved order. Use this setting only if both endpoints are acceptable for the project's data and pricing. It does not add a provider or send extra probes. The optional Qubrid trial ranks its own models independently.

The gateway ranks available providers by average time to first packet (full response for non-streaming). Each retryable failure or interrupted stream contributes a 30-second penalty instead of a latency sample. Each worker keeps at most 20 observations per provider and response mode from the past minute, shared across projects. A provider without recent observations gets a turn before scored providers. Circuit breakers and existing fallback rules still apply. Restarting clears measurements and keeps project preferences.

For a simulation demo on a fresh gateway, select Adaptive and send `/fail`, then send a normal prompt within a minute. The first request should fall back to secondary. The second should start there. The preview reflects measurements at refresh time. Use authenticated GET `/admin/routing?stream=true` to inspect rankings and POST `/admin/projects/{pid}/routing` with `{"preferred":"adaptive"}` to change the preference.

## Decisions and boundaries

- The operator picks a preferred provider at project creation. Each candidate gets at most one attempt. A 408, 429, 5xx, connection error or malformed response can trigger fallback. Retry-After in whole seconds suspends that upstream. There is no same-provider retry loop. A timeout can still leave billable work upstream.
- First packet deadline is 30 seconds per candidate, with a shared 90-second upstream deadline. Three consecutive retryable failures open a per-worker circuit for 15 seconds. Only one recovery probe enters. A stream that fails mid-response is never spliced with a new completion.
- The token bucket allows a burst of one minute's quota. Redis mode uses server time and a single atomic script. Redis errors fail closed. In-memory buckets require one worker. Metrics and circuits are process-local in both modes.
- Project keys are random and stored as digests with display prefixes. No prompt bodies or responses are written to the request ledger. Protect the operator endpoint with TLS and access controls before exposing it outside localhost.
- The monthly UTC ledger uses integer micro-USD. A conditional update reserves an estimated maximum using UTF-8 input bytes plus message overhead and the output cap. Finalization adjusts it once using the successful response's token counts. Unavailable and rejected requests release the hold. Missing usage retains the estimate. A crashed process can leave pending holds requiring manual review. Provider-specific tokenization, hidden fees and failed attempts mean this is an estimated cap, not invoice enforcement.
- GET /metrics accepts an operator key or the configured metrics bearer token. Counters cover admitted requests. The histogram measures gateway processing from reservation through response preparation or stream completion. Dashboard latency statistics use the latest 100 records. GET /health is liveness only.
- SQLite queues local transactions through a single connection with WAL. PostgreSQL is the intended shared store. Local startup initializes or upgrades the schema. See the operations section for backup and migration commands.

## Operations

In the operator console, **Check service health** reads dependency status, circuits and worker counters. Restarting clears the counters. Project Analytics reads the persistent ledger. Guest Monitoring only describes simulated results in the current tab.

### Verify the local stack after upgrading

Run these commands from the project root with the existing ir-local database running. Check each command before moving on. If the database container is stopped, start it from Docker Desktop before taking the backup. Skip the backup for a brand-new installation.

```powershell
python ops.py backup --verify
python stack.py up
python ops.py bench --requests 1000 --concurrency 10
```

The first command reads the local PostgreSQL ledger using pg_dump and excludes operator session rows. The default archive directory is %LOCALAPPDATA%/InferenceRouter/backups on Windows and ~/InferenceRouter/backups elsewhere. Treat archives as private. They contain project metadata, key digests and request history. Store protected copies separately. The command does not back up stack.local, .env, Redis or Grafana. Keep credentials separately. Schedule backups and retention outside this tool.

Verification restores the archive with pg_restore into a temporary PostgreSQL 17 database and reads project, request and monthly ledger counts. Compare the reported counts with the expected data. Rehearse again with `python ops.py restore-check PATH_TO_DUMP` on a trusted archive. This command never replaces the running database. For recovery, restore to a new database with pg_restore --single-transaction --no-owner --no-privileges, verify it and switch DATABASE_URL during maintenance. Keep the previous database until validation is complete.

The service benchmark uses its own randomly named Compose project and internal network. It starts PostgreSQL and Redis without publishing ports, builds the API image and runs simulated HTTP traffic inside the runner. It removes only that temporary project and its volumes after the run. For larger runs use `python ops.py bench --requests 10000 --concurrency 10`. The local gateway, production credentials and Qubrid quota are not used.

### Health, logs and alerts

- GET /health checks process liveness. GET /ready checks the database and configured Redis connection with two-second probe deadlines. HTTP 503 means a dependency failed. Neither probe calls an inference provider.
- Docker enables IR_JSON_LOGS=1 and rotates gateway logs. Match X-Request-ID in an API response with request_id in `docker logs ir-local-api-1` and the request history ID. The structured request log uses endpoint templates and excludes prompts, response bodies, raw paths, headers and query strings. For streams check outcome as well as HTTP status.
- Prometheus evaluates three rules in monitoring/alerts.yml. They cover an unreachable gateway, missing dependency connectivity and sustained gateway failures above 5% with at least 20 requests in five minutes. In Grafana Explore, query ALERTS using the Prometheus source. Delivery to a notification channel requires separate Alertmanager configuration. No external notifications are enabled.

### Versioned schema and deployment overlay

Version 1 creates missing baseline tables and checks required column names. Version 2 adds missing declared indexes. The migrator refuses unknown or non-contiguous versions. Changes are forward-only. Back up the database before upgrades. Set IR_SCHEMA_MODE=check to refuse startup until migrations have run.

The production overlay keeps the API bound to loopback and disables the trial. Use a separate Compose project and host port from ir-local. Supply stable ADMIN_KEY, DB_PASSWORD and METRICS_TOKEN through the deployment environment. Use a URL-safe database password. The following example starts in simulation with no paid calls.

```powershell
$env:COMPOSE_DISABLE_ENV_FILE = "1"
$env:ROUTER_MODE = "simulation"
$env:API_PORT = "8200"
docker compose -p ir-prod -f compose.yaml -f compose.production.yaml build api
docker compose -p ir-prod -f compose.yaml -f compose.production.yaml run --rm api python -m gateway.migrations
docker compose -p ir-prod -f compose.yaml -f compose.production.yaml up -d
Invoke-RestMethod http://127.0.0.1:8200/ready
```

This overlay is a single-host starting point. Configure TLS termination, trusted proxy forwarding, secret management and access controls before exposing the service. The overlay does not provision cloud infrastructure or external monitoring.

## Development and verification

Run the [development checks](README.md#development-checks) after changes. The optional service test needs requirements-services.txt and disposable TEST_DATABASE_URL (postgresql+psycopg) and TEST_REDIS_URL instances. CI provisions them. Never target production. After editing the console, run `npm --prefix web run build` before restarting. The Windows launcher only builds when the bundle is missing.

See [benchmark methodology and results](BENCHMARKS.md) for the test workload.

## Live configuration

Set `ROUTER_MODE=custom` on the standard gateway. Set PRIMARY_URL to an HTTPS chat completions endpoint, PRIMARY_KEY to its server-side key, PRIMARY_MODEL to its model ID, and PRIMARY_INPUT_RATE and PRIMARY_OUTPUT_RATE to integer micro-USD per token. A rate of 3 represents $3 per million tokens. Fractional rates need rounding up or a finer accounting unit. Repeat with SECONDARY_ for fallback. Only explicitly configured providers are used once any URL is set. Both must support the same text chat format and streamed usage. Routing can transmit the prompt to both providers. Confirm permission and pricing before use.

Local Python reads process environment variables. Compose also reads a local ignored .env file. For Compose set ADMIN_KEY and DB_PASSWORD to separate random URL-safe strings (32 bytes each), keep DB_PASSWORD stable, then run docker compose up --build. Compose binds the gateway to loopback and keeps PostgreSQL and Redis internal. This local Compose setup does not configure cloud hosting.

## Optional Qubrid trials

For the optional Qubrid trial use ROUTER_MODE=qubrid, QUBRID_API_KEY and QUBRID_NO_PAID_BALANCE=confirmed only after verifying an unfunded account, no automatic payments and remaining eligible free calls. Keep the key out of source control. Do not enable on funded accounts. This confirmation is manual, not an account balance check. Check https://www.qubrid.com/docs/credits-and-top-ups first. The preset sends text to openai/gpt-oss-120b only, caps input bytes and output tokens, records zero estimated cost, and pauses this worker on 402 until restart. No cross-provider retry. If eligibility is uncertain, stay in simulation.

### One-request streaming check

Run `python trial.py` for a simulated stream. For one live GPT-OSS 120B request, first verify the Qubrid trial conditions above, then run `python trial.py --live` in an interactive terminal. After you type `TRIAL`, the script checks `QUBRID_API_KEY` in the process environment, then the project `.env`, then a hidden prompt. Keep the file private. The script sends a fixed request for a short answer, caps output at 256 tokens and never retries. It checks visible text, stream completion and token usage in a temporary SQLite ledger. It leaves the Docker stack in simulation and produces no Grafana data. A 402 means stop and check eligibility. A 429 means the provider throttled the call.

### Qubrid in the Docker console

Start with `python stack.py trial 1` after verifying the unfunded account and free-call conditions above. Type `TRIAL` to enable the console route. This reads the provider key using the same priority as trial.py. The key is passed to the local API container environment and is visible to Docker administrators. Startup checks only use simulation.

Open http://127.0.0.1:8100 and sign in with ADMIN_KEY from stack.local. Create a project or select one whose project key you have saved. In Prompt playground select GPT-OSS 120B, Nemotron 3.5 Lightning or Qubrid / Adaptive and confirm each submission. Normal /v1 requests and the default route remain simulated. The console sends the selected project key and operator authorization to the local gateway. Only the gateway calls Qubrid.

Manual selection pins one model. Adaptive ranks both models separately from simulation, using the same latency and failure rules described above. It may try the alternate model once on a timeout or temporary backend failure before the first packet. The second attempt needs its own available slot. A 402 pauses both models on this worker. A 429 stops that request without switching. No retries occur once streaming begins. Both models use the same Qubrid account and share its quota.

The authenticated console endpoint accepts POST /admin/projects/{pid}/trial?model=gpt-oss, nemotron or adaptive (default gpt-oss). Keep the body model set to default-chat. GET /admin/routing?trial=true returns the streaming rankings. These endpoints require operator authentication and the trial POST also requires X-Project-Key.

The number is a cumulative ceiling of 1 to 100 attempts across all projects in this PostgreSQL volume. Restarts retain usage. Failed attempts after admission count too. To allow a second attempt after using one, run `python stack.py trial 2`. This limit excludes trial.py and other clients outside this stack. Trial cost is recorded as zero and does not verify the provider invoice.

History shows the provider, duration and reported tokens. The Grafana dashboard includes Qubrid request totals plus per-model attempt and token counters since the gateway started. Run `python stack.py up` to disable the console trial and recreate the API without the provider key. Reload the page after switching.

### Opt in one external text application

Keep the local Docker stack in simulation for normal traffic. Verify free calls for both models, no paid balance and no automatic payments before enabling trials. The gateway cannot verify billing. Check the cumulative attempt count with operator-authenticated GET /admin/trial-usage. Use `python stack.py trial LIMIT PROJECT_ID` with a total limit of 1 to 100 and the full 32-character project ID. Without a project ID the trial is console-only. Never give the application the operator or Qubrid key.

On the application backend, use its project bearer key and send the usual text body with model `default-chat`. To opt in, supply `X-Qubrid-Route: adaptive` on POST /v1/chat/completions, or set the client base URL to `http://127.0.0.1:8100/v1/qubrid/adaptive` for clients that append /chat/completions. Replace adaptive with gpt-oss or nemotron to pin a model. No live call is made by the stack startup checks. Ordinary calls without opt-in continue to use simulation on this stack.

Adaptive fallback consumes another attempt. The console and application share a persistent counter. The trial records zero configured charges, so the attempt limit is the control for this mode. Check the request ID, final provider, history and model counters. Incomplete non-streaming answers return HTTP 502 without replay. Run `python stack.py up` to disable trials while preserving the database.

### Private SolveAI deployment

The [one-request integration check](BENCHMARKS.md#one-live-solveai-request) is complete and disabled. It used a separate, project-bound exception in the [Render launcher](gateway/free_demo.py). It is outside the general trial setup. Keep `IR_SOLVEAI_TRIAL` and provider credentials unset on a public preview. The [isolation tests](tests/test_private_solveai.py) document its limits.
