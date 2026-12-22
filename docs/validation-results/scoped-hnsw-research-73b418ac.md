# Actual per-snapshot synthetic HNSW research receipt

Exact source `73b418ac67b0e62de98298efd43a79f04db3d793`; [public test-only run 51119182727](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51119182727/job/157859918761), native job 157859918761, Ubuntu/Python 3.12, 2026-12-22. Actual immutable PG16.16/pgvector0.8.7 disposable cluster, migration owner distinct from runtime (no CREATE/elevated flags). No user/provider data or model. The 31 native tests passed with zero skips and the preexisting exact scoped profile passed before this research.

Each of two synthetic cases indexed exactly one published snapshot of 1,000 target rows, alongside 1,000 same-dimension foreign rows and 16 mixed-dimension foreign-app rows. Exact predicate membership was 1,000 / 2,016 rows and planner tuple estimate was 1,000; estimate is not a physical index-page count. Index valid/ready and partial, operator-created, runtime without DDL. Every returned candidate verified its full project/app/job/dimension/profile scope. Existing exact scoped retrieval still matched independent float32 cosine oracle after index construction.

| Dimensions | Limit | Build ms (same index per dimension) | Index bytes | First measured ms | Warm p50 ms | Warm p95 ms | Recall samples |
|---:|---:|---:|---:|---:|---:|---:|---|
| 32 | 10 | 170.965 | 450560 | 0.829 | 0.705 | 0.812 | 6 × 1.0 |
| 32 | 50 | 170.965 | 450560 | 0.728 | 0.708 | 0.894 | 6 × 1.0 |
| 384 | 10 | 276.733 | 2056192 | 1.102 | 0.846 | 0.984 | 6 × 1.0 |
| 384 | 50 | 276.733 | 2056192 | 0.931 | 0.884 | 1.052 | 6 × 1.0 |

All four intended-index research cases measured actual ANN recall, 24 samples total at 1.0 against the independent synthetic oracle. Default planner and forced custom prepared probe selected the partial snapshot index in these cases; the forced generic prepared probe did **not** select it. This is a real planner caveat, not a production compatibility promise. Timing uses forced diagnostic index preference, one first measured and five warm samples per limit. First measured is not cold disk/cache. The same fixed query and synthetic distribution are not representative of enterprise corpus, concurrency or workload diversity. No comparative SLA, general recall guarantee, throughput claim, production ANN selector, silent fallback or automatic runtime DDL is qualified.

Next step requires a separately reviewed opt-in operator-owned index architecture; see [research architecture](../scoped-hnsw-research.md). The prior exact mode remains the default and unchanged.
