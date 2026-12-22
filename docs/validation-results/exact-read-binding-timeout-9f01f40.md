# Actual exact read binding + timeout qualification

Exact source `9f01f40f8301abf7f4d009623fdcc6a8c330e6a8`; [test-only run 51122908347, native job 157872991039](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51122908347/job/157872991039), 2026-12-22. All five jobs passed, including 33 actual targeted PostgreSQL16.16/pgvector0.8.7 tests, zero skipped, new valid/shadow/empty/missing binding tests and phase classifier. The guarded development-only native job observed one each of **binding_timeout, job, scope, rank**, zero separate binding/timeout cursor events. Earlier local timeout, original binding errors, no metadata before guard, unchanged write/lease and exact independent ranking/foreign-scope oracle verified. Prior HNSW and strict rollback-only experiments remain isolated and do not change runtime selection.

| Rows | Dimensions | Limit | Warm total p50 ms | Warm total p95 ms | Combined guard cursor p50 ms |
|---:|---:|---:|---:|---:|---:|
| 100 | 32 | 10 | 2.026 | 2.112 | 0.421 |
| 100 | 32 | 50 | 2.058 | 2.072 | 0.439 |
| 100 | 32 | 150 | 2.107 | 2.15 | 0.436 |
| 100 | 384 | 10 | 1.973 | 2.003 | 0.372 |
| 100 | 384 | 50 | 2.154 | 2.185 | 0.414 |
| 100 | 384 | 150 | 2.152 | 2.16 | 0.398 |
| 1000 | 32 | 10 | 2.391 | 2.402 | 0.406 |
| 1000 | 32 | 50 | 2.413 | 2.424 | 0.401 |
| 1000 | 32 | 150 | 2.543 | 2.582 | 0.407 |
| 1000 | 384 | 10 | 3.531 | 3.608 | 0.402 |
| 1000 | 384 | 50 | 3.693 | 3.714 | 0.409 |
| 1000 | 384 | 150 | 3.669 | 3.804 | 0.388 |

Five warm samples per cell in one shared standard runner. The measured round-trip reduction from five to four and stronger earlier timeout are verified. **No speed gain established.** This run's total p50 values were generally higher than earlier separate-run measurements; those comparisons are not causal because the environment, runner contention and scheduling vary. Stable same-run paired historical/current A/B research is the appropriate next measurement, not another speculative optimization. No SLA, customer workload, production ANN selector or release publication.
