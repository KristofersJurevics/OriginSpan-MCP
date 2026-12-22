# Scoped-exact native retrieval benchmark (synthetic only)

This benchmark exercises the real static pgvector DML/query primitive on an
isolated loopback PostgreSQL 16 + pgvector database, with a migration role and
separate no-CREATE runtime role. It is not a production SLA, model-quality
evaluation, HNSW benchmark, or end-user latency measurement.

## Reproduce

Use a **disposable** loopback database on a non-default port named
`originspan_bench_*`, with the pgvector extension already provisioned and
two non-elevated roles. The owner can create the temporary benchmark schemas;
the runtime role must not be the database/schema owner or have CREATE on the
benchmark schema. Both URLs must point to the same disposable database.
Do not use a production or customer database. Set
`ORIGINSPAN_BENCH_OWNER_URL` and `ORIGINSPAN_BENCH_RUNTIME_URL` in the process
environment (never put credentials in the receipt).

From the repository root, install the pinned test/PostgreSQL dependencies,
then run:

```sh
python scripts/benchmark_scoped_native.py --confirm-disposable \
  --revision <exact-git-sha> --output /tmp/scoped-native-receipt.json
```

Use `PYTHONPATH=src` when running from source without an installed package.
The script creates and removes one isolated schema per case, never drops
existing named user schemas, and requires a disposable database naming guard.
The default matrix is 100/1,000/5,000 target rows × 32/384/768 dimensions,
with top-k 10/50/150, 3 warmups and 30 timed repetitions per limit. Up to
1,000 closer foreign rows and 16 mixed-dimension foreign rows check that
ranking stays identical. The case relation ceiling is 256 MiB. Run on a
bounded local cluster with a temporary-file/WAL budget and one query worker;
the script disables parallel query workers in its per-schema connection.
Use subsets with `--sizes` and `--dimensions` to shorten a run.

The synthetic vectors and oracle are deterministic from the seed. Two equal
near vectors check ID tie ordering. Exact ranking is compared against an
independent Python cosine reference both before and after adding foreign
distractors and during every measured query. The receipt records hardware,
PostgreSQL/extension settings, relation storage, warm query distributions,
target insertion/finalization timing, and summarized EXPLAIN with buffers.

p50 is the median; p95/p99 are nearest-rank estimates from a small sample.
These measure one repeated query per case, including native Python/DB method
overhead, not disk-cold performance or real model encoding. Contention on
shared hardware may affect timings. There is no enterprise capacity or SLA
claim. An optional operator-provisioned HNSW accelerator remains a separate
future gate; it must be separately selected, physically scoped, and compared
against this exact oracle for recall, latency, storage and build cost.

## Recorded synthetic run (2026-12-22)

Exact harness revision `b3eeac717c331aecfea9955df9ddabdaa0b710cf` ran against PostgreSQL 16.16
and pgvector 0.8.7 on a shared Linux x86_64 host (AMD EPYC 7763; nine visible
logical CPUs, dedicated CPU quota not available). All nine cases completed,
including 810 timed queries at 30 samples per size/dimension/limit. Every
measured rank matched the independent oracle, and insertion of closer
foreign-scope and mixed-dimension vectors did not change the target rank.
The [full machine-readable receipt](validation-results/scoped-native-benchmark.json)
includes all top-k settings, timings, rank digests, plan summaries, settings,
storage and insertion/finalization measurements.

Warm **top-150** retrieval latency (milliseconds; top-100 returned when only
100 target rows existed):

| Target rows | Dimensions | p50 | p95 | p99 |
|---:|---:|---:|---:|---:|
| 100 | 32 | 15.318 | 43.736 | 61.483 |
| 100 | 384 | 6.273 | 43.408 | 70.777 |
| 100 | 768 | 22.209 | 85.399 | 146.883 |
| 1000 | 32 | 18.181 | 30.705 | 31.719 |
| 1000 | 384 | 44.502 | 96.398 | 124.494 |
| 1000 | 768 | 61.336 | 184.249 | 204.104 |
| 5000 | 32 | 21.37 | 52.467 | 211.626 |
| 5000 | 384 | 56.97 | 143.345 | 169.698 |
| 5000 | 768 | 92.312 | 389.646 | 518.412 |

Across all three result limits, the highest observed p95 was 517.808 ms and
p99 was 784.243 ms (5,000 rows, 32 dimensions, top-10). Latencies were
nonmonotonic across cases, consistent with a shared-host measurement; these
are observations, not stable capacity targets. The largest 5,000 × 768 case
used 57,352,192 bytes across its synthetic target/foreign relations, and the
sampled peak whole fixture was 430,964,736 bytes (about 411 MiB), below the
900 MiB runner guard. Eight of nine top-150 EXPLAIN plans used an index scan
to materialize the scope; the largest used a sequential scan before scoped
sorting. Neither uses ANN.

The 5,000 × 768 target generation/insertion/validation took 56.1957 s in this
run; the highest finalization observation was 18.912 s (5,000 × 384).
Benchmark these pipeline costs and query tails on controlled hardware before
promoting a larger deployment. No HNSW comparison, real model inference,
production throughput or enterprise SLA was established.
