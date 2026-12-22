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
