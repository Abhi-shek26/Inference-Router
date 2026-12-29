# PostgreSQL and Redis benchmark

Run `python ops.py bench --requests 1000 --concurrency 10` with Docker running.
This test uses an isolated Compose stack with simulated model responses. It measures
the local gateway, database and rate limiter together. Live Qubrid latency and
billing are outside the scope of this test.

| Metric | Observed |
| --- | ---: |
| Successful requests | 1,000 / 1,000 |
| Concurrent workers | 10 |
| Elapsed time | 11.62 s |
| Throughput | 86.05 requests/s |
| Median latency | 111.54 ms |
| P95 latency | 166.35 ms |
| P99 latency | 190.78 ms |

The primary served 900 requests. The secondary recovered all 100 injected
primary failures. The ledger check passed for 30,000 simulated tokens and
$0.08 in simulated charges. These figures describe a single local run and
should not be used as production capacity estimates.
