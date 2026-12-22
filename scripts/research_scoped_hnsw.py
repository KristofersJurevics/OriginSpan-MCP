"""Standalone disposable per-snapshot HNSW research; never a runtime selector.

Requires the existing dedicated loopback benchmark operator/runtime URLs, a
synthetic corpus, explicit confirmation and PostgreSQL16/pgvector0.8.7. No
production data or automatic worker DDL. The only schema dropped is ours.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

from sqlalchemy import create_engine, text
from psycopg import sql

from benchmark_scoped_native import build_scope, disposable_urls, profile, quantiles
from diamond_mcp.catalog import Catalog
from diamond_mcp.engine import Config
from diamond_mcp.scoped_vectors import ScopedNativeVectors, profile_digest
from diamond_mcp.service import DiscoveryService

ROWS = 1000
DIMENSIONS = (32, 384)
LIMITS = (10, 50)
REPETITIONS = 5


def index_names(plan):
    if isinstance(plan, str):
        plan = json.loads(plan)
    result = []
    def walk(node):
        if "Index Name" in node:
            result.append(node["Index Name"])
        for child in node.get("Plans", []):
            walk(child)
    walk(plan[0]["Plan"])
    return sorted(set(result))


def render(conn, statement, **parts):
    return sql.SQL(statement).format(**parts).as_string(conn.connection.driver_connection)


def scope_sql(project, app, job, dim, digest):
    return sql.SQL("project={} AND app={} AND job={} AND dimensions={} AND profile_digest={}").format(
        sql.Literal(project), sql.Literal(app), sql.Literal(job), sql.Literal(dim), sql.Literal(digest))


def run_case(owner, runtime, state, dim):
    schema = "ann_research_" + uuid4().hex
    admin = create_engine(owner)
    operator_engine = runtime_engine = None
    created = False
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn, "CREATE SCHEMA {schema}", schema=sql.Identifier(schema)))
            created = True
        options = {"options": "-csearch_path=" + schema + " -cmax_parallel_workers_per_gather=0"}
        owner_scoped = owner.update_query_dict(options)
        runtime_scoped = runtime.update_query_dict(options)
        service = DiscoveryService(Config(state / schema, database_url=owner_scoped.render_as_string(hide_password=False),
                                         shared=True), migrate=True, provision_native_scoped=True)
        service.store.engine.dispose()
        operator_engine = create_engine(owner_scoped)
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn, "GRANT USAGE ON SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema), runtime=sql.Identifier(runtime.username)))
            conn.exec_driver_sql(render(conn, "GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema), runtime=sql.Identifier(runtime.username)))
        runtime_engine = create_engine(runtime_scoped, pool_pre_ping=True)
        with runtime_engine.connect() as conn:
            flags = conn.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,"
                "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') FROM pg_catalog.pg_roles "
                "WHERE rolname=current_user")).one()
            if any(flags):
                raise ValueError("Research runtime role has unsafe privileges")
        native = ScopedNativeVectors(runtime_engine)
        catalog = Catalog(runtime_engine, migrate=False)
        target, oracle, _ = build_scope(catalog, native, "target", "app", ROWS, dim, 20261222)
        build_scope(catalog, native, "foreign", "app", ROWS, dim, 20261223, foreign=True)
        build_scope(catalog, native, "target", "other-app", 16, dim // 2, 20261224, foreign=True)
        query = [1.0] + [0.0] * (dim - 1)
        expected_scope = ("target", "app", target, dim, profile_digest(profile(dim)))
        for k in LIMITS:
            if native.vectors("target", "app", target, profile(dim), query, k) != oracle[:k]:
                raise AssertionError("Exact scoped baseline differs from independent cosine oracle")

        table = sql.Identifier(schema, "d3_native_embeddings")
        extension = sql.Identifier(native.extension_schema)
        # Typmod must be a literal integer, not a quoted text value.
        dtype = sql.SQL("{}.vector({})").format(extension, sql.SQL(str(dim)))
        expression = sql.SQL("(embedding::{} )").format(dtype)
        opclass = sql.SQL("{}.vector_cosine_ops").format(extension)
        distance = sql.SQL("OPERATOR({}.<=>)").format(extension)
        predicate = scope_sql(*expected_scope)
        name = "ann_" + uuid4().hex
        index = sql.Identifier(name)
        with operator_engine.begin() as conn:
            role = conn.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls "
                "FROM pg_catalog.pg_roles WHERE rolname=current_user")).one()
            if any(role) or int(conn.exec_driver_sql("SHOW server_version_num").scalar_one()) != 160016:
                raise ValueError("Research requires restricted operator on PostgreSQL16.16")
            if conn.execute(text("SELECT extversion FROM pg_catalog.pg_extension WHERE extname='vector'")).scalar_one() != "0.8.7":
                raise ValueError("Research requires qualified pgvector0.8.7")
            counts = conn.exec_driver_sql(render(conn, "SELECT count(*) FILTER (WHERE {predicate}),count(*) FROM {table}",
                predicate=predicate, table=table)).one()
            if counts != (ROWS, ROWS * 2 + 16):
                raise AssertionError("Synthetic corpus scope membership changed")
            started = time.perf_counter()
            conn.exec_driver_sql(render(conn, "CREATE INDEX {index} ON {table} USING hnsw ({expression} {opclass}) "
                "WITH (m=16, ef_construction=64) WHERE {predicate}",
                index=index, table=table, expression=sql.SQL("({})").format(expression), opclass=opclass, predicate=predicate))
            build_ms = (time.perf_counter() - started) * 1000
            conn.exec_driver_sql(render(conn, "ANALYZE {table}", table=table))
            info = conn.execute(text("SELECT i.indisvalid,i.indisready,i.indpred IS NOT NULL,am.amname,"
                "pg_catalog.pg_relation_size(c.oid),c.reltuples "
                "FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid=i.indexrelid "
                "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace JOIN pg_catalog.pg_am am ON am.oid=c.relam "
                "WHERE n.nspname=:s AND c.relname=:i"), {"s": schema, "i": name}).one()
            if tuple(info[:4]) != (True, True, True, "hnsw") or info[4] <= 0:
                raise AssertionError("Operator index is not a valid, ready, partial HNSW index")
            if info[4] > 64 * 1024**2:
                raise ValueError("Synthetic index exceeded storage ceiling")
        literal_query = sql.SQL("SELECT id,project,app,job,dimensions,profile_digest FROM {table} "
            "WHERE {predicate} ORDER BY {expression} {distance} {query}::{dtype} LIMIT {limit}")
        prepared_sql = sql.SQL("PREPARE scope_ann(text,text,text,int,text,text,int) AS "
            "SELECT id,project,app,job,dimensions,profile_digest FROM {table} "
            "WHERE project=$1 AND app=$2 AND job=$3 AND dimensions=$4 AND profile_digest=$5 "
            "ORDER BY {expression} {distance} $6::{dtype} LIMIT $7")
        receipt = {}
        with runtime_engine.connect() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='10s'")
            conn.exec_driver_sql("SET LOCAL hnsw.ef_search=100")
            # Probe planner eligibility separately; forcing index preference is
            # a diagnostic, not a representative latency configuration.
            conn.exec_driver_sql("SET LOCAL enable_seqscan=off")
            conn.exec_driver_sql(prepared_sql.format(table=table, expression=expression,
                distance=distance, dtype=dtype).as_string(conn.connection.driver_connection))
            for mode in ("force_custom_plan", "force_generic_plan"):
                conn.exec_driver_sql("SET LOCAL plan_cache_mode=" + mode)
                args = sql.SQL(",").join(sql.Literal(v) for v in (*expected_scope, json.dumps(query), 10))
                plan = conn.exec_driver_sql(render(conn, "EXPLAIN (FORMAT JSON) EXECUTE scope_ann({arguments})",
                    arguments=args)).scalar_one()
                receipt[mode] = {"index_names": index_names(plan), "selected_snapshot_index": name in index_names(plan)}
            conn.exec_driver_sql("DEALLOCATE scope_ann")
        with runtime_engine.connect() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='10s'")
            conn.exec_driver_sql("SET LOCAL hnsw.ef_search=100")
            for k in LIMITS:
                statement = literal_query.format(table=table, predicate=predicate, expression=expression,
                    distance=distance, query=sql.Literal(json.dumps(query)), dtype=dtype,
                    limit=sql.Literal(k)).as_string(conn.connection.driver_connection)
                plan = conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement).scalar_one()
                default_index = name in index_names(plan)
                # Always verify actual ANN path separately when a default
                # planner chooses a cheaper exact plan. record that distinction.
                conn.exec_driver_sql("SET LOCAL enable_seqscan=off")
                forced_plan = conn.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement).scalar_one()
                selected = name in index_names(forced_plan)
                samples, recalls = [], []
                if selected:
                    for _ in range(REPETITIONS + 1):
                        started = time.perf_counter_ns()
                        result = conn.exec_driver_sql(statement).all()
                        elapsed = (time.perf_counter_ns() - started) / 1e6
                        if len(result) != k or any(tuple(row[1:]) != expected_scope for row in result):
                            raise AssertionError("ANN returned a foreign scope or incomplete candidate set")
                        recall = len(set(row[0] for row in result) & set(oracle[:k])) / k
                        samples.append(elapsed)
                        recalls.append(recall)
                conn.exec_driver_sql("SET LOCAL enable_seqscan=on")
                receipt[str(k)] = {"default_plan_index": default_index, "forced_probe_index": selected,
                    "ann_recall_samples": recalls, "first_query_ms": samples[0] if samples else None,
                    "warm_query_ms": quantiles(samples[1:]) if samples else None}
        for k in LIMITS:
            if native.vectors("target", "app", target, profile(dim), query, k) != oracle[:k]:
                raise AssertionError("Operator index changed existing exact retrieval semantics")
        return {"target_rows": ROWS, "dimensions": dim, "predicate_matches": counts[0],
                "all_scope_rows": counts[1], "index_bytes": info[4], "estimated_index_tuples": info[5],
                "build_ms": round(build_ms, 3), "scope_exact_unchanged": True,
                "membership_basis": "exact predicate count, partial index metadata, returned scope identity",
                "research": receipt}
    finally:
        for engine in (runtime_engine, operator_engine):
            if engine is not None:
                engine.dispose()
        if created:
            with admin.begin() as conn:
                conn.exec_driver_sql(render(conn, "DROP SCHEMA {schema} CASCADE", schema=sql.Identifier(schema)))
        admin.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable", action="store_true", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        raise ValueError("Expected exact source revision")
    owner, runtime = disposable_urls()
    if not all(isinstance(d, int) and 1 <= d <= 2000 for d in DIMENSIONS):
        raise ValueError("Unqualified synthetic index dimensions")
    # Explicit database naming/loopback role requirements are enforced by
    # benchmark_scoped_native.disposable_urls. No arbitrary remote target.
    with tempfile.TemporaryDirectory(prefix="originspan-ann-research-") as directory:
        cases = [run_case(owner, runtime, Path(directory), dim) for dim in DIMENSIONS]
    args.output.write_text(json.dumps({"revision": args.revision, "cases": cases,
        "repeat_count": REPETITIONS, "cold_definition": "first measured query, not cold cache or disk",
        "limitations": "Synthetic research only; no production ANN selector, recall/SLA claim or runtime DDL. "
                       "Planner-forced probe is not representative default latency."}, indent=2)+"\n", encoding="utf-8")
    print("Per-snapshot HNSW research receipt written; no production behavior changed.")


if __name__ == "__main__":
    main()
