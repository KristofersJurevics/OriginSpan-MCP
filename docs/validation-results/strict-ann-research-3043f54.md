# Strict executed-plan synthetic ANN result: keep exact default

Exact source `3043f54f446ff13201d664c7c22e003bf71fb7fe`; [run 51121918375, native job 157869517132](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51121918375/job/157869517132), December 22, 2026. All five jobs passed, including 31 actual native tests with zero skips, existing exact profiler and initial four ANN cases.

Actual strict research: 36 intended-index executions (18 per case), zero default-plan refusals, generic/stale/missing/same-name wrong index all rejected on both cases, independent session zero visibility during result transaction and zero retained committed buffer rows after rollback. Index sizes: 442,368 bytes for 1k, 2,187,264 bytes for 5k. Each 32-dimensional synthetic target scope also had equal same-dimension foreign rows and 16 mixed-dimension rows; exact oracle verified. Three independent deterministic queries, top10 and top50, three samples each. Buffer read is unordered; **candidate-set recall only, no ranking qualification**.

| Target rows | Query | Limit | Exact p50 ms | Strict ANN total p50 ms | Set recall (all 3 samples) |
|---:|---:|---:|---:|---:|---:|
| 1000 | 0 | 10 | 4.297 | 8.325 | 1.00 |
| 1000 | 0 | 50 | 3.589 | 5.907 | 1.00 |
| 1000 | 1 | 10 | 3.5 | 5.666 | 1.00 |
| 1000 | 1 | 50 | 3.649 | 6.04 | 1.00 |
| 1000 | 2 | 10 | 3.781 | 6.218 | 1.00 |
| 1000 | 2 | 50 | 3.777 | 5.914 | 1.00 |
| 5000 | 0 | 10 | 7.263 | 8.046 | 1.00 |
| 5000 | 0 | 50 | 6.182 | 6.053 | 0.90 |
| 5000 | 1 | 10 | 6.265 | 5.875 | 0.90 |
| 5000 | 1 | 50 | 6.035 | 5.881 | 0.86 |
| 5000 | 2 | 10 | 6.403 | 5.9 | 1.00 |
| 5000 | 2 | 50 | 6.304 | 6.072 | 1.00 |

At 1k all set recall=1.0 but strict 5.666–8.325 ms vs exact 3.500–4.297 ms: overhead clearly worse. At 5k, three query/limit cells had recall below 1 (0.90, 0.90, 0.86); mean set recall across six cells 0.9433. Strict p50 5.875–8.046 ms vs exact 6.035–7.263 ms, only modest ~2–8% gains in five cells, one slower. This does not justify accepting loss of evidence or increased operational complexity. Keep **scoped-exact default; research-only ANN**. No ranked ANN, production selector, customer corpus, network concurrency, enterprise SLA or comparative performance claim. Rollback avoids committed results, not forensic erasure. No publication or deployment.
