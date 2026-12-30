# InferenceRouter benchmarks

[Project overview](README.md) · [Setup and operations](OPERATIONS.md) · [Benchmark code](bench/run.py)

The load tests use real HTTP requests and simulated providers. A separate live trace shows what one request through SolveAI looked like. None of the runs establishes production throughput or availability.

## Local PostgreSQL and Redis

The recorded Docker run used one isolated Compose stack with ten concurrent clients. It finished 1,000 requests in 11.62 seconds.

| Successes | Requests/s | p50 | p95 | p99 | Fallbacks recovered |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 / 1,000 | 86.05 | 111.54 ms | 166.35 ms | 190.78 ms | 100 / 100 |

The primary served 900 requests. The ledger matched 30,000 simulated tokens and $0.08 in simulated charges. This is the previously recorded result. The December 30 repeat runs below used SQLite.

## Local SQLite repeat runs

On December 30, 2026, three runs used Windows, Python 3.14.7, a fresh SQLite database in WAL mode, the in-memory rate limiter and ten concurrent clients. Each run sent 1,000 measured requests after one warmup on a different project.

| Run | Elapsed | Successful requests/s | p50 | p95 | p99 | Recovered | Ledger |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 20.30 s | 49.26 | 188.06 ms | 281.55 ms | 456.40 ms | 100 / 100 | Matched |
| 2 | 19.87 s | 50.32 | 184.38 ms | 294.18 ms | 449.91 ms | 100 / 100 | Matched |
| 3 | 22.72 s | 44.02 | 210.34 ms | 351.98 ms | 495.46 ms | 100 / 100 | Matched |

**All 3,000 requests succeeded.** The secondary handled all 300 injected failures. Each run recorded 30,000 simulated tokens and 80,000 microdollars in simulated charges. The median of the three throughput measurements was 49.26 requests/s. Variability across runs and differences in host load limit comparisons with [earlier local measurements](#earlier-sqlite-tuning-runs).

### Reproduce the workload

Run these commands from the repository root after [installing dependencies](README.md#run-locally).

```powershell
# SQLite, no Docker required
1..3 | ForEach-Object {
    python -m bench.run --requests 1000 --concurrency 10
    if ($LASTEXITCODE -ne 0) { throw "Benchmark failed" }
}

# Isolated PostgreSQL and Redis, requires Docker
python ops.py bench --requests 1000 --concurrency 10
```

The runner starts a loopback gateway. Each client waits for its response before sending the next request. Every tenth prompt is `/fail`, which causes the primary to return 503 before any output. All other requests send `hello`. A successful mock response includes a 15 ms simulated delay.

The runner verifies the reply body, counts the final provider, and checks the analytics totals, recent history length and monthly ledger. It fails on client errors, missed recoveries or inconsistent accounting. Latency measures successful HTTP calls using nearest-rank percentiles. The client and gateway share a process, so the timing includes local scheduling overhead.

## Earlier SQLite tuning runs

Single runs on Windows, 28 December 2026. The optimized store reuses parameterized SQL statements and combines monthly ledger initialization and reservation in one conditional upsert. The baseline and optimized runs used the same workload. Other work on the machine can affect these timings.

| Store | Requests | Workers | Successful req/s | P50 ms | P95 ms | P99 ms | Recovered / injected |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline | 1,000 | 10 | 78.24 | 121.95 | 174.33 | 211.38 | 100 / 100 |
| Optimized | 1,000 | 10 | 90.46 | 103.77 | 162.24 | 198.28 | 100 / 100 |
| Baseline | 1,000 | 32 | 50.57 | 550.47 | 1,119.40 | 1,582.95 | 100 / 100 |
| Optimized | 1,000 | 32 | 76.90 | 400.54 | 510.89 | 792.44 | 100 / 100 |
| Optimized | 10,000 | 10 | 100.60 | 92.96 | 146.47 | 179.64 | 1,000 / 1,000 |

Every run completed without client errors and passed accounting checks. The 10,000-request run took 99.4 seconds. The client and ledger agreed on 300,000 simulated tokens and $0.80 in simulated charges. Ten workers performed better than 32 for this local setup.

### Earlier 200-request comparison on Windows

| Local database configuration | Req/s | P50 ms | P95 ms | P99 ms | Secondary responses |
|---|---:|---:|---:|---:|---:|
| Default connection pool | 28.1 | 138.37 | 1930.51 | 2951.51 | 20 |
| Single connection + WAL | 89.2 | 103.04 | 156.87 | 188.07 | 20 |

## One live SolveAI request

On December 30, 2026, a private request went through the deployed SolveAI backend and InferenceRouter to Qubrid GPT-OSS 120B. The question asked how a flywheel reduces engine speed fluctuations. The response correctly described storing and releasing rotational energy. The trial was disabled after this request.

| Observation point | Elapsed | Evidence |
| --- | ---: | --- |
| Qubrid inference log | 406 ms | 105 input and 78 output tokens, including 31 reasoning tokens |
| InferenceRouter ledger | 676.93 ms | Successful GPT-OSS route, 183 tokens, request ID prefix `7df388d6` |
| SolveAI backend | 1,513 ms | Matching request ID and token total |

These are overlapping intervals. Adding them would double-count time. SolveAI measures server-side elapsed time and excludes the browser round trip.

At the observed catalog rates of $0.03 per million input tokens and $0.14 per million output tokens, the estimate is (105 × 0.03 + 78 × 0.14) / 1,000,000 = **$0.00001407**. Qubrid displayed $0.0000 at four decimal places. The gateway recorded $0.000183 because it conservatively rounded both rates up to one microdollar per token. The ledger amount is an estimate, separate from provider billing.
