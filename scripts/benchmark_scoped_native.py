"""Bounded, disposable PostgreSQL benchmark of the actual scoped-exact backend.

No production database, model downloads, HNSW construction or SLA claims.
Run on a dedicated loopback cluster with separate synthetic roles.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import statistics
import tempfile
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import create_engine, delete, event, text, update
from scoped_connection_profile import ScopedConnectionProfile
from sqlalchemy.engine import make_url

from diamond_mcp.catalog import Catalog, active, chunks, jobs, tasks
from diamond_mcp.engine import Config
from diamond_mcp.queue_backend import SCOPED_QUEUE
from diamond_mcp.scoped_vectors import MAX_BATCH, ScopedNativeVectors, job_metadata, vector_values
from diamond_mcp.service import DiscoveryService


SIZES = (100, 1000, 5000)
DIMENSIONS = (32, 384, 768)
LIMITS = (10, 50, 150)
MAX_SCOPE_STORAGE = 256 * 1024**2


def disposable_urls():
    owner = make_url(os.environ["ORIGINSPAN_BENCH_OWNER_URL"])
    runtime = make_url(os.environ["ORIGINSPAN_BENCH_RUNTIME_URL"])
    for url in (owner, runtime):
        if (url.drivername != "postgresql+psycopg" or url.host not in {"127.0.0.1", "::1", "localhost"}
                or not url.port or url.port == 5432 or not url.database
                or not url.database.startswith("originspan_bench_") or not url.username or url.query):
            raise ValueError("Benchmark requires dedicated loopback PostgreSQL URLs on a non-default port and originspan_bench_* database")
    if ((owner.host, owner.port, owner.database) != (runtime.host, runtime.port, runtime.database)
            or owner.username == runtime.username):
        raise ValueError("Benchmark requires separate migration and runtime roles on the same disposable database")
    return owner, runtime


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def hardware():
    model = None
    for line in (read_text("/proc/cpuinfo") or "").splitlines():
        if line.startswith("model name"):
            model = line.partition(":")[2].strip()
            break
    return {"platform": platform.platform(), "machine": platform.machine(),
            "python": platform.python_version(), "visible_logical_cpus": os.cpu_count(),
            "cpu_model": model, "cgroup_cpu_max": read_text("/sys/fs/cgroup/cpu.max"),
            "cgroup_memory_max": read_text("/sys/fs/cgroup/memory.max")}


def profile(dim):
    return {"model": "deterministic-synthetic-benchmark", "revision": "1", "dimensions": dim}


def claim_task(catalog, job, project, app, kind):
    id_ = uuid4().hex
    with catalog.engine.begin() as conn:
        conn.execute(tasks.insert().values(id=id_, job=job, project=project, app=app, kind=kind,
                     state="PENDING", attempts=0, lease_until=0, available_at=0, payload="{}"))
    task = catalog.claim("benchmark-local", job, lease_seconds=300, queue_backend=SCOPED_QUEUE)
    if not task or task["id"] != id_:
        raise AssertionError("Synthetic benchmark task was not claimed")
    return task


def vector_for(index, dim, rng, foreign=False):
    if foreign:
        return [1.0] + [0.0] * (dim - 1)
    if index < 2:
        # Two equal close vectors exercise deterministic tie ordering.
        return [0.99, 0.1] + [0.0] * (dim - 2)
    return [round(rng.uniform(-1, 1), 6) for _ in range(dim)]


def build_scope(catalog, native, project, app, n, dim, seed, *, foreign=False):
    """Single synthetic worker, catalog-fenced batched DML, no application parsing."""
    model = profile(dim)
    job = catalog.create_job(project, app, "synthetic benchmark",
        {"neural_profile": model, **job_metadata(model)}, queue_backend=SCOPED_QUEUE)
    inventory = catalog.claim("benchmark-local", job, lease_seconds=300, queue_backend=SCOPED_QUEUE)
    with catalog.engine.begin() as conn:
        native.validate_inventory(catalog, conn, inventory, model)
        conn.execute(update(tasks).where(tasks.c.id == inventory["id"]).values(state="DONE", token=None, lease_until=0))
        conn.execute(update(jobs).where(jobs.c.id == job).values(inventory_done=1))
    task = claim_task(catalog, job, project, app, "extract")
    rng = random.Random(seed)
    oracle = []
    started = time.perf_counter()
    with catalog.engine.begin() as conn:
        native.validate_extraction(catalog, conn, task, model)
        for offset in range(0, n, MAX_BATCH):
            rows = []
            ids = []
            for index in range(offset, min(offset + MAX_BATCH, n)):
                id_ = ("foreign-" if foreign and index else "vec-") + f"{index:06d}"
                raw = vector_for(index, dim, rng, foreign)
                vector = vector_values(raw)
                if not foreign:
                    distance = 1.0 - vector[0] / math.sqrt(math.fsum(v * v for v in vector))
                    oracle.append((distance, id_))
                ids.append(id_)
                rows.append(dict(project=project, app=app, job=job, id=id_, file="fixture", name=id_, alias=id_,
                                 kind="fixture", body="synthetic benchmark", payload="{}",
                                 vector=json.dumps(raw, separators=(",", ":"))))
            conn.execute(chunks.insert(), rows)
            native.write_batch(catalog, conn, task, model, ids)
        conn.execute(update(tasks).where(tasks.c.id == task["id"]).values(state="DONE", token=None, lease_until=0))
    insert_seconds = time.perf_counter() - started
    final = claim_task(catalog, job, project, app, "finalize")
    started = time.perf_counter()
    with catalog.engine.begin() as conn:
        native.validate_finalization(catalog, conn, final, model)
        conn.execute(update(tasks).where(tasks.c.id == final["id"]).values(state="DONE", token=None, lease_until=0))
        conn.execute(update(jobs).where(jobs.c.id == job).values(state="COMPLETED"))
        conn.execute(delete(active).where(active.c.job == job))
    finalize_seconds = time.perf_counter() - started
    return job, [id_ for _, id_ in sorted(oracle)], {
        "insert_seconds_including_generation_and_validation": round(insert_seconds, 4),
        "finalize_seconds": round(finalize_seconds, 4),
    }


def quantiles(samples):
    ordered = sorted(samples)
    nearest = lambda p: ordered[math.ceil(p * len(ordered)) - 1]
    return {"samples": len(samples), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(nearest(.95), 3), "p99_ms": round(nearest(.99), 3),
            "min_ms": round(ordered[0], 3), "max_ms": round(ordered[-1], 3)}


def explain(native, project, app, job, query, limit):
    scope = {"project": project, "app": app, "job": job, "query": json.dumps(query), "limit": limit}
    with native.engine.connect() as conn:
        conn.execute(text("SELECT pg_catalog.set_config('statement_timeout','10000',true)"))
        plan = conn.execute(text(
            f"EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) WITH scoped AS MATERIALIZED "
            f"(SELECT id,embedding FROM {native.embeddings} WHERE project=:project AND app=:app AND job=:job) "
            f"SELECT id FROM scoped ORDER BY embedding {native.distance} "
            f"CAST(:query AS {native.vector_type}),id LIMIT :limit"
        ), scope).scalar_one()
    if isinstance(plan, str):
        plan = json.loads(plan)
    report = plan[0]
    nodes = []
    def walk(node):
        nodes.append({key: node[key] for key in ("Node Type", "Relation Name", "Index Name",
            "Actual Rows", "Actual Loops", "Sort Method", "Sort Space Used", "Sort Space Type",
            "Shared Hit Blocks", "Shared Read Blocks", "Temp Read Blocks", "Temp Written Blocks") if key in node})
        for child in node.get("Plans", []):
            walk(child)
    walk(report["Plan"])
    return {"planning_ms": report["Planning Time"], "execution_ms": report["Execution Time"], "nodes": nodes}


def run_case(owner, runtime, state, n, dim, seed, warmups, repetitions, profile_connection=False):
    schema = "bench_" + uuid4().hex
    admin = create_engine(owner)
    runtime_engine = None
    created = False
    try:
        with admin.begin() as conn:
            quote = conn.dialect.identifier_preparer.quote_identifier
            conn.exec_driver_sql(f"CREATE SCHEMA {quote(schema)}")
            created = True
        options = "-csearch_path=" + schema + " -cmax_parallel_workers_per_gather=0"
        owner_scoped = owner.update_query_dict({"options": options})
        runtime_scoped = runtime.update_query_dict({"options": options})
        service = DiscoveryService(Config(state / schema, database_url=owner_scoped.render_as_string(hide_password=False),
                                         shared=True), migrate=True, provision_native_scoped=True)
        service.store.engine.dispose()
        with admin.begin() as conn:
            quote = conn.dialect.identifier_preparer.quote_identifier
            conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA {quote(schema)} TO {quote(runtime.username)}")
            conn.exec_driver_sql(f"GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {quote(schema)} TO {quote(runtime.username)}")
        runtime_engine = create_engine(runtime_scoped, pool_pre_ping=True)
        with runtime_engine.connect() as conn:
            privileges = conn.execute(text(
                "SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,"
                "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') "
                "FROM pg_catalog.pg_roles WHERE rolname=current_user"
            )).one()
            if any(privileges):
                raise ValueError("Benchmark runtime role must not have schema CREATE or elevated privileges")
            settings = dict(conn.execute(text(
                "SELECT name,setting FROM pg_catalog.pg_settings WHERE name IN "
                "('server_version','work_mem','shared_buffers','jit','max_parallel_workers_per_gather','temp_file_limit')"
            )).all())
            settings["pgvector"] = conn.execute(text(
                "SELECT extversion FROM pg_catalog.pg_extension WHERE extname='vector'"
            )).scalar_one()
        catalog = Catalog(runtime_engine, migrate=False)
        native = ScopedNativeVectors(runtime_engine)
        job, expected, build = build_scope(catalog, native, "target", "app", n, dim, seed)
        query = [1.0] + [0.0] * (dim - 1)
        for k in LIMITS:
            if native.vectors("target", "app", job, profile(dim), query, k) != expected[:k]:
                raise AssertionError("Target scope differs from independent Python cosine oracle")

        foreign_count = min(n, 1000)
        build_scope(catalog, native, "foreign", "app", foreign_count, dim, seed, foreign=True)
        # Mixed dimensions make accidental cross-scope distance computation fail.
        build_scope(catalog, native, "target", "foreign-app", 16, dim // 2, seed, foreign=True)
        with runtime_engine.connect() as conn:
            storage = int(conn.execute(text(
                "SELECT COALESCE(sum(pg_catalog.pg_total_relation_size(c.oid)),0) FROM pg_catalog.pg_class c "
                "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=:s AND c.relkind='r'"
            ), {"s": schema}).scalar_one())
        if storage > MAX_SCOPE_STORAGE:
            raise ValueError("Synthetic case exceeded its 256 MiB relation storage ceiling")
        timings = {}
        profiler = ScopedConnectionProfile() if profile_connection else None
        if profiler is not None:
            event.listen(runtime_engine, 'checkout', profiler.checkout)
            event.listen(runtime_engine, 'checkin', profiler.checkin)
            event.listen(runtime_engine, 'before_cursor_execute', profiler.before_cursor)
            event.listen(runtime_engine, 'after_cursor_execute', profiler.after_cursor)
        for k in LIMITS:
            oracle = expected[:k]
            if native.vectors("target", "app", job, profile(dim), query, k) != oracle:
                raise AssertionError("Foreign-scope vectors changed exact ranking")
            for _ in range(warmups):
                native.vectors("target", "app", job, profile(dim), query, k)
            samples = []
            if profiler is not None:
                profiler.samples.clear()
            for _ in range(repetitions):
                if profiler is not None:
                    profiler.begin()
                started = time.perf_counter_ns()
                got = native.vectors("target", "app", job, profile(dim), query, k)
                samples.append((time.perf_counter_ns() - started) / 1e6)
                if profiler is not None:
                    profiler.finish()
                if got != oracle:
                    raise AssertionError("Measured retrieval differs from exact scoped oracle")
            timings[str(k)] = {**quantiles(samples), "returned": len(oracle),
                "rank_sha256": hashlib.sha256(json.dumps(oracle).encode()).hexdigest()}
            if profiler is not None:
                timings[str(k)]["connection_profile"] = profiler.report(quantiles)
        return {"target_rows": n, "dimensions": dim, "foreign_same_dimension_rows": foreign_count,
                "foreign_mixed_dimension_rows": 16, "rank_unchanged_after_foreign_rows": True,
                "oracle": "Python float32-input cosine, ID tie order", "timings": timings,
                "target_build": build, "relation_storage_bytes_all_scopes": storage,
                "plan_limit_150": explain(native, "target", "app", job, query, 150), "settings": settings}
    finally:
        if runtime_engine is not None:
            runtime_engine.dispose()
        if created:
            with admin.begin() as conn:
                quoted = conn.dialect.identifier_preparer.quote_identifier(schema)
                conn.exec_driver_sql(f"DROP SCHEMA {quoted} CASCADE")
        admin.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable", action="store_true", required=True)
    parser.add_argument("--revision", required=True, help="Exact source/harness Git SHA")
    parser.add_argument("--sizes", nargs="+", type=int, choices=SIZES, default=list(SIZES))
    parser.add_argument("--dimensions", nargs="+", type=int, choices=DIMENSIONS, default=list(DIMENSIONS))
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=30)
    parser.add_argument("--seed", type=int, default=20261222)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument('--profile-connection', action='store_true', help='Record pool and cursor timings without SQL or parameters')
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("--revision must be an exact lowercase Git SHA")
    if not 0 <= args.warmups <= 10 or not 1 <= args.repetitions <= 50:
        parser.error("Use 0–10 warmups and 1–50 repetitions")
    if len(set(args.sizes)) != len(args.sizes) or len(set(args.dimensions)) != len(args.dimensions):
        parser.error("Duplicate benchmark cases are not permitted")
    owner, runtime = disposable_urls()
    # The harness provisions explicitly and invokes the scoped DML primitive;
    # no model is loaded and no existing retrieval mode is altered externally.
    os.environ["ORIGINSPAN_PGVECTOR"] = "false"
    os.environ["ORIGINSPAN_PGVECTOR_MODE"] = "hnsw"
    results = []
    with tempfile.TemporaryDirectory(prefix="originspan-bench-state-") as directory:
        for n, dim in itertools.product(args.sizes, args.dimensions):
            result = run_case(owner, runtime, Path(directory), n, dim, args.seed, args.warmups, args.repetitions, args.profile_connection)
            results.append(result)
            print(f"Completed synthetic scope rows={n} dimensions={dim}", flush=True)
    report = {"revision": args.revision, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
              "seed": args.seed, "warmups_per_case_and_limit": args.warmups,
              "repetitions_per_case_and_limit": args.repetitions, "parallel_query_workers": 0,
              "hardware": hardware(), "cases": results, "profile_connection": args.profile_connection,
              "limitations": [
                  "Disposable synthetic float32 vectors, one process and one fixed query per case; no model, source parsing, MCP transport or end-user SLA.",
                  "Warm repeated query timings include scoped native Python/DB method overhead; no claim of cold disk performance.",
                  "p50 median; p95/p99 nearest-rank estimates; small samples make p99 coarse.",
                  "Foreign-scope correctness checked before and after distractor insertion. Shared-machine resource contention is possible.",
                  "Only exact retrieval measured; no HNSW construction, ANN recall or enterprise-scale extrapolation.",
                  "Optional timing instrumentation adds overhead. Start-to-checkout contains Python admission work and pool checkout/pre-ping; cursor times exclude later row iteration; residual includes Python, scheduling and rollback/reset."
              ]}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(results)} synthetic case receipts", flush=True)


if __name__ == "__main__":
    main()
