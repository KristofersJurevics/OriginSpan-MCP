# Actual paired exact read A/B qualification

Exact source `d95726cd1ef282c8304866ca01f78900610b4168`, [test-only run 51123881387, native job 157876389314](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51123881387/job/157876389314), 2026-12-22. All five jobs passed, including the existing 33 real native PostgreSQL tests, exact binding/timeout guard, independent scoped oracle, ANN/strict isolated research, and new same-run A/B.

Four bounded synthetic published snapshot cases on the same qualified PostgreSQL16.16/pgvector0.8.7 disposable loopback cluster. Three independent deterministic queries, limits10/50, five observations per cell, same pool, warmed both methods, shuffled cells and 15 AB/15 BA order per case. Across **120 pairs / 240 measured exact executions**, both historical A and current B matched the independent exact oracle every time before/after foreign same/mixed-dimension scopes. Actual cursor counts A=5, B=4 throughout. B faster 105/120; 15 slower, no ties.

| Target rows | Dimensions | Historical A p50 ms | Current B p50 ms | Median paired B−A ms | B faster pairs | A p95 ms | B p95 ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 32 | 2.534 | 2.38 | -0.161 | 28/30 | 2.798 | 2.662 |
| 1000 | 384 | 2.896 | 2.702 | -0.162 | 30/30 | 3.245 | 3.186 |
| 5000 | 32 | 5.562 | 5.405 | -0.238 | 25/30 | 6.263 | 6.108 |
| 5000 | 384 | 12.797 | 12.757 | -0.141 | 22/30 | 15.076 | 15.081 |

Negative delta is faster B in paired observations. The paired median reductions were 0.141–0.238 ms; small, consistent at aggregate median in these fixtures, not guaranteed for every query. The 5k×384 p95 was essentially unchanged (15.076→15.081 ms). Per-cell observations are only five; tail statistics on 30 cases are coarse. Same-run pairing improves evidence versus comparing unrelated runners, but this is still one synthetic warm local shared-runner workload. No causal claim beyond the controlled fixture, remote latency or concurrency simulation, universal performance promise, customer corpus, enterprise SLA, production ANN selector or release publication. Exact mode remains the supported default; strict HNSW research remains separate and nonproduction.

Do not prioritize further microoptimization over release qualification, documented operator workflow, reproducible supply-chain evidence, and representative customer pilot acceptance.
