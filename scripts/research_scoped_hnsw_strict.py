"""Strict executed-plan ANN research in a disposable synthetic schema only."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import random
import re
import tempfile
import time
from uuid import uuid4

from sqlalchemy import create_engine, text
from psycopg import sql

from benchmark_scoped_native import build_scope, disposable_urls, profile, quantiles, vector_for
from research_scoped_hnsw import render, scope_sql
from diamond_mcp.catalog import Catalog
from diamond_mcp.engine import Config
from diamond_mcp.scoped_vectors import ScopedNativeVectors, profile_digest, vector_values
from diamond_mcp.service import DiscoveryService

DIM = 32
SIZES = (1000, 5000)
LIMITS = (10, 50)
SEED = 20261222


class PlanRejected(ValueError):
    pass


def index_identity(conn, schema, name):
    row = conn.execute(text("SELECT i.indexrelid,i.indrelid,i.indisvalid,i.indisready,i.indpred IS NOT NULL,"
        "am.amname,pg_catalog.pg_get_indexdef(i.indexrelid),pg_catalog.pg_get_expr(i.indpred,i.indrelid) "
        "FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class c ON c.oid=i.indexrelid "
        "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace JOIN pg_catalog.pg_am am ON am.oid=c.relam "
        "WHERE n.nspname=:s AND c.relname=:i"), {"s": schema, "i": name}).one_or_none()
    if row is None or tuple(row[2:6]) != (True, True, True, "hnsw"):
        raise PlanRejected("Snapshot index missing or not valid/ready partial HNSW")
    return tuple(row)


def executed_index(plan, name):
    if isinstance(plan, str):
        plan = json.loads(plan)
    def walk(node):
        if (node.get("Index Name") == name and node.get("Relation Name") == "d3_native_embeddings"
                and node.get("Node Type") == "Index Scan" and node.get("Actual Loops", 0) > 0
                and node.get("Actual Rows", 0) > 0):
            return True
        return any(walk(child) for child in node.get("Plans", []))
    return walk(plan[0]["Plan"])


def independent_oracle(vectors, query):
    q = vector_values(query)
    qnorm = math.sqrt(math.fsum(x*x for x in q))
    rank = []
    for index, vector in enumerate(vectors):
        norm = math.sqrt(math.fsum(x*x for x in vector))
        distance = 1 - math.fsum(a*b for a,b in zip(vector,q)) / (norm*qnorm)
        rank.append((distance, f"vec-{index:06d}"))
    return [id_ for _,id_ in sorted(rank)]


def zero_rows(engine, buffer):
    with engine.connect() as conn:
        if conn.exec_driver_sql(render(conn, "SELECT count(*) FROM {buffer}", buffer=buffer)).scalar_one() != 0:
            raise AssertionError("Cross-session visibility or retained research buffer rows")


def strict_query(engine, schema, index_name, expected_identity, scope, table, buffer,
                 expression, distance, dtype, query, limit, *, generic=False, force_probe=False):
    req = uuid4().hex
    started = time.perf_counter_ns()
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                conn.exec_driver_sql("SET LOCAL statement_timeout='10s'")
                conn.exec_driver_sql("SET LOCAL hnsw.ef_search=100")
                if force_probe:
                    conn.exec_driver_sql("SET LOCAL enable_seqscan=off")
                if index_identity(conn, schema, index_name) != expected_identity:
                    raise PlanRejected("Snapshot index identity drift or stale registration")
                if generic:
                    conn.exec_driver_sql("SET LOCAL plan_cache_mode=force_generic_plan")
                    prepared = sql.SQL("PREPARE strict_ann(text,text,text,text,int,text,text,int) AS "
                        "INSERT INTO {buffer}(request_id,id,project,app,job,dimensions,profile_digest) "
                        "SELECT $1,id,project,app,job,dimensions,profile_digest FROM {table} "
                        "WHERE project=$2 AND app=$3 AND job=$4 AND dimensions=$5 AND profile_digest=$6 "
                        "ORDER BY {expression} {distance} $7::{dtype} LIMIT $8").format(
                            buffer=buffer, table=table, expression=expression, distance=distance, dtype=dtype)
                    conn.exec_driver_sql(prepared.as_string(conn.connection.driver_connection))
                    arguments = sql.SQL(",").join(sql.Literal(v) for v in (req,*scope,json.dumps(query),limit))
                    plan = conn.exec_driver_sql(render(conn, "EXPLAIN (ANALYZE,FORMAT JSON) EXECUTE strict_ann({args})",
                                                       args=arguments)).scalar_one()
                    conn.exec_driver_sql("DEALLOCATE strict_ann")
                else:
                    # All identifiers/literals are controlled synthetic fixture
                    # values, not a proposed production query API.
                    statement = sql.SQL("EXPLAIN (ANALYZE,FORMAT JSON) INSERT INTO {buffer}"
                        "(request_id,id,project,app,job,dimensions,profile_digest) "
                        "SELECT {req},id,project,app,job,dimensions,profile_digest FROM {table} "
                        "WHERE {predicate} ORDER BY {expression} {distance} {query}::{dtype} LIMIT {limit}").format(
                            buffer=buffer, req=sql.Literal(req), table=table, predicate=scope_sql(*scope),
                            expression=expression, distance=distance, query=sql.Literal(json.dumps(query)),
                            dtype=dtype, limit=sql.Literal(limit))
                    plan = conn.exec_driver_sql(statement.as_string(conn.connection.driver_connection)).scalar_one()
                zero_rows(engine, buffer)  # even a rejected executed plan stays invisible to another session
                if not executed_index(plan, index_name):
                    raise PlanRejected("Actual executed plan did not use the intended snapshot index")
                if index_identity(conn, schema, index_name) != expected_identity:
                    raise PlanRejected("Snapshot index identity changed during request")
                rows = conn.exec_driver_sql(render(conn,
                    "SELECT id,project,app,job,dimensions,profile_digest FROM {buffer} WHERE request_id={req}",
                    buffer=buffer, req=sql.Literal(req))).all()
                if len(rows) != limit or len({row[0] for row in rows}) != limit or any(tuple(row[1:]) != scope for row in rows):
                    raise PlanRejected("Research buffer result scope/count mismatch")
                result = [row[0] for row in rows]
            finally:
                tx.rollback()  # both success and rejection; no committed result rows
    finally:
        zero_rows(engine, buffer)
    return result, (time.perf_counter_ns() - started) / 1e6


def run_case(owner, runtime, state, n):
    schema = "strict_ann_" + uuid4().hex
    admin = create_engine(owner)
    operator = worker = None
    created = False
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn, "CREATE SCHEMA {schema}", schema=sql.Identifier(schema)))
            created = True
        opts = {"options": "-csearch_path=" + schema + " -cmax_parallel_workers_per_gather=0"}
        owner_scoped, runtime_scoped = owner.update_query_dict(opts), runtime.update_query_dict(opts)
        service = DiscoveryService(Config(state / schema, database_url=owner_scoped.render_as_string(hide_password=False),
                                         shared=True), migrate=True, provision_native_scoped=True)
        service.store.engine.dispose()
        operator = create_engine(owner_scoped)
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn, "GRANT USAGE ON SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema), runtime=sql.Identifier(runtime.username)))
            conn.exec_driver_sql(render(conn, "GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema), runtime=sql.Identifier(runtime.username)))
        worker = create_engine(runtime_scoped, pool_pre_ping=True, pool_size=3, max_overflow=0)
        with worker.connect() as conn:
            flags = conn.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,"
                "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') FROM pg_roles WHERE rolname=current_user")).one()
            if any(flags):
                raise ValueError("Unsafe runtime role")
        native = ScopedNativeVectors(worker)
        catalog = Catalog(worker, migrate=False)
        job, _, _ = build_scope(catalog, native, "target", "app", n, DIM, SEED)
        build_scope(catalog, native, "foreign", "app", n, DIM, SEED+1, foreign=True)
        build_scope(catalog, native, "target", "other-app", 16, DIM//2, SEED+2, foreign=True)
        scope = ("target", "app", job, DIM, profile_digest(profile(DIM)))
        table = sql.Identifier(schema, "d3_native_embeddings")
        buffer = sql.Identifier(schema, "ann_results")
        extension = sql.Identifier(native.extension_schema)
        dtype = sql.SQL("{}.vector({})").format(extension, sql.SQL(str(DIM)))
        expression = sql.SQL("(embedding::{})").format(dtype)
        distance = sql.SQL("OPERATOR({}.<=>)").format(extension)
        opclass = sql.SQL("{}.vector_cosine_ops").format(extension)
        index_name = "ann_" + uuid4().hex
        index = sql.Identifier(index_name)
        predicate = scope_sql(*scope)
        with operator.begin() as conn:
            if int(conn.exec_driver_sql("SHOW server_version_num").scalar_one()) != 160016:
                raise ValueError("Expected qualified PostgreSQL16.16")
            if conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar_one() != "0.8.7":
                raise ValueError("Expected qualified pgvector0.8.7")
            flags = conn.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls "
                "FROM pg_roles WHERE rolname=current_user")).one()
            if any(flags):
                raise ValueError("Unsafe operator role")
            counts = conn.exec_driver_sql(render(conn, "SELECT count(*) FILTER (WHERE {predicate}),count(*) FROM {table}",
                predicate=predicate, table=table)).one()
            if counts != (n, 2*n+16):
                raise ValueError("Unexpected synthetic scope population")
            conn.exec_driver_sql(render(conn, "CREATE INDEX {index} ON {table} USING hnsw ({expression} {opclass}) "
                "WITH (m=16,ef_construction=64) WHERE {predicate}", index=index, table=table,
                expression=sql.SQL("({})").format(expression), opclass=opclass, predicate=predicate))
            conn.exec_driver_sql(render(conn, "ANALYZE {table}", table=table))
            conn.exec_driver_sql(render(conn, "CREATE UNLOGGED TABLE {buffer} (request_id text NOT NULL,id text NOT NULL,"
                "project text NOT NULL,app text NOT NULL,job text NOT NULL,dimensions integer NOT NULL,profile_digest text NOT NULL,"
                "PRIMARY KEY(request_id,id),CHECK({predicate}))", buffer=buffer, predicate=predicate))
            conn.exec_driver_sql(render(conn, "GRANT SELECT,INSERT ON {buffer} TO {runtime}",
                buffer=buffer, runtime=sql.Identifier(runtime.username)))
            identity = index_identity(conn, schema, index_name)
            index_bytes = conn.execute(text("SELECT pg_catalog.pg_relation_size(CAST(:oid AS oid))"),{"oid":identity[0]}).scalar_one()
            if not 0 < index_bytes <= 64*1024**2:
                raise ValueError("Synthetic HNSW index exceeded storage cap")
        with worker.connect() as conn:
            rights = conn.execute(text("SELECT pg_catalog.has_table_privilege(current_user,:t,'SELECT'),"
                "pg_catalog.has_table_privilege(current_user,:t,'INSERT'),pg_catalog.has_table_privilege(current_user,:t,'UPDATE'),"
                "pg_catalog.has_table_privilege(current_user,:t,'DELETE'),pg_catalog.has_table_privilege(current_user,:t,'TRUNCATE')"),
                {"t":schema+".ann_results"}).one()
            if tuple(rights) != (True,True,False,False,False):
                raise ValueError("Research buffer runtime privileges are too broad")
        zero_rows(worker, buffer)
        generator = random.Random(SEED)
        vectors = [vector_values(vector_for(i,DIM,generator,False)) for i in range(n)]
        query_rng = random.Random(SEED+3)
        queries = [[1.0]+[0.0]*(DIM-1), [0.0,1.0]+[0.0]*(DIM-2),
                   [round(query_rng.uniform(-1,1),6) for _ in range(DIM)]]
        timings = []
        measured = rejected = 0
        for query_id,query in enumerate(queries):
            oracle = independent_oracle(vectors, query)
            for limit in LIMITS:
                exact_samples, strict_samples, recalls = [], [], []
                for _ in range(3):
                    start = time.perf_counter_ns()
                    exact = native.vectors("target","app",job,profile(DIM),query,limit)
                    exact_samples.append((time.perf_counter_ns()-start)/1e6)
                    if exact != oracle[:limit]:
                        raise AssertionError("Exact mode differs from independent oracle")
                    try:
                        result, duration = strict_query(worker,schema,index_name,identity,scope,table,buffer,
                            expression,distance,dtype,query,limit)
                    except PlanRejected:
                        rejected += 1
                        continue
                    strict_samples.append(duration)
                    recalls.append(len(set(result)&set(oracle[:limit]))/limit)
                    measured += 1
                timings.append({"query_id":query_id,"limit":limit,"exact_ms":quantiles(exact_samples),
                    "strict_actual_index_ms":quantiles(strict_samples) if strict_samples else None,
                    "set_recalls":recalls,"rejected_default_plan":3-len(recalls)})
        # Negative generic, stale identity, missing index, same-name drift.
        args=(worker,schema,index_name,identity,scope,table,buffer,expression,distance,dtype,queries[0],10)
        def must_reject(label, action):
            try:
                action()
            except PlanRejected:
                zero_rows(worker,buffer)
                return label
            raise AssertionError("Strict execution incorrectly accepted " + label)
        negatives=[must_reject("generic_plan",lambda:strict_query(*args,generic=True,force_probe=True)),
                   must_reject("stale_identity",lambda:strict_query(worker,schema,index_name,identity[:-1]+("stale",),
                       scope,table,buffer,expression,distance,dtype,queries[0],10))]
        with operator.begin() as conn:
            conn.exec_driver_sql(render(conn,"DROP INDEX {index}",index=sql.Identifier(schema,index_name)))
        negatives.append(must_reject("missing_index",lambda:strict_query(*args)))
        with operator.begin() as conn:
            conn.exec_driver_sql(render(conn,"CREATE INDEX {index} ON {table}(id)",index=index,table=table))
        negatives.append(must_reject("same_name_wrong_index",lambda:strict_query(*args)))
        zero_rows(worker,buffer)
        return {"rows":n,"dimensions":DIM,"query_vectors":len(queries),"measured":measured,
                "rejected_default_plan":rejected,"timings":timings,"negative_cases":negatives,
                "cross_session_visibility":"zero while accepted result transaction open" if measured else "accepted ANN plan not measured",
                "index_bytes":index_bytes,
                "retained_buffer_rows":0,"synthetic_only":True,"recall_kind":"unordered_candidate_set_only_Not_rank_qualified"}
    finally:
        for engine in (worker,operator):
            if engine is not None:
                engine.dispose()
        if created:
            with admin.begin() as conn:
                conn.exec_driver_sql(render(conn,"DROP SCHEMA {schema} CASCADE",schema=sql.Identifier(schema)))
        admin.dispose()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable",action="store_true",required=True)
    parser.add_argument("--revision",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}",args.revision):
        raise ValueError("Exact revision required")
    owner,runtime=disposable_urls()
    with tempfile.TemporaryDirectory(prefix="strict-ann-") as directory:
        cases=[run_case(owner,runtime,Path(directory),n) for n in SIZES]
    args.output.write_text(json.dumps({"revision":args.revision,"cases":cases,
        "limitations":"Synthetic unlogged buffer rolled back; not forensic erasure. Actual plan checked after executing, "
        "no result returned on mismatch. Buffer read has no ORDER BY; set recall only, not ranked ANN. "
        "No production selector, runtime DDL or performance guarantee."},indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
