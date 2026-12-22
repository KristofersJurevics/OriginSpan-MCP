"""Paired same-run scoped exact read A/B, synthetic disposable PG only.

A is the historical read path with separate binding and timeout calls. B is
the current production exact method. Both use the identical scope checks and
rank expression, same pool/snapshot and independent oracle. No source change.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import re
import statistics
import tempfile
import time
from uuid import uuid4

from sqlalchemy import create_engine, event, text
from psycopg import sql

from benchmark_scoped_native import build_scope, disposable_urls, profile, quantiles, vector_for
from research_scoped_hnsw import render
from research_scoped_hnsw_strict import independent_oracle
from scoped_connection_profile import ScopedConnectionProfile
from diamond_mcp.catalog import Catalog
from diamond_mcp.engine import Config
from diamond_mcp.scoped_vectors import ScopedNativeVectors, vector_values, MAX_RESULTS
from diamond_mcp.service import DiscoveryService

SIZES=(1000,5000)
DIMENSIONS=(32,384)
LIMITS=(10,50)
PAIRS_PER_CELL=5
SEED=20261222


def historical_exact(native, project, app, job, model, query, limit):
    """Reference 5-call path from before 9f01f40; no runtime selector."""
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("Native vector result limit is outside the supported range")
    values = vector_values(query)
    scope = native._scope(project, app, job)
    with native.engine.connect() as conn:
        native._binding(conn)
        digest = native._job(conn, scope, model, published=True)
        if digest is None:
            raise ValueError("Native semantic query requires an admitted model profile")
        row = native._scope_row(conn, scope)
        if row is None:
            has_vectors = conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {native.chunks} "
                "WHERE project=:project AND app=:app AND job=:job AND vector IS NOT NULL)"),scope).scalar_one()
            if has_vectors:
                raise ValueError("Analysis requires explicit scoped-native migration or reanalysis")
            return []
        if row != (len(values), digest):
            raise ValueError("Native query dimension or model profile differs from the analysis scope")
        conn.execute(text("SELECT pg_catalog.set_config('statement_timeout','10000',true)"))
        return list(conn.execute(text(
            f"WITH scoped AS MATERIALIZED (SELECT id,embedding FROM {native.embeddings} "
            "WHERE project=:project AND app=:app AND job=:job) "
            f"SELECT id FROM scoped ORDER BY embedding {native.distance} CAST(:query AS {native.vector_type}),id LIMIT :limit"
        ), {**scope,"query":json.dumps(values),"limit":limit}).scalars())


def paired_run(native, scope, model, queries, oracles):
    profiler=ScopedConnectionProfile()
    hooks=[("checkout",profiler.checkout),("checkin",profiler.checkin),
           ("before_cursor_execute",profiler.before_cursor),("after_cursor_execute",profiler.after_cursor)]
    for name, callback in hooks:
        event.listen(native.engine,name,callback)
    def run(path,qid,limit,observe):
        function = (lambda: historical_exact(native,*scope,model,queries[qid],limit)) if path=="A" else (
            lambda: native.vectors(*scope,model,queries[qid],limit))
        if observe:
            profiler.begin()
        start=time.perf_counter_ns()
        result=function()
        elapsed=(time.perf_counter_ns()-start)/1e6
        if result!=oracles[qid][:limit]:
            raise AssertionError("Paired path differs from independent exact oracle")
        if not observe:
            return None
        phases=profiler.finish()
        calls=profiler.samples[-1][1]
        wanted={"binding":1,"timeout":1,"job":1,"scope":1,"rank":1} if path=="A" else {
            "binding_timeout":1,"job":1,"scope":1,"rank":1}
        if any(calls[p]!=wanted.get(p,0) for p in profiler.phases):
            raise AssertionError("Unexpected A/B actual cursor call count")
        return {"total_ms":elapsed,"phases_ms":phases,"calls":calls}
    try:
        cells=[(qid,k) for qid in range(len(queries)) for k in LIMITS]
        for qid,k in cells:
            run("A",qid,k,False)
            run("B",qid,k,False)
        schedule=[(qid,k) for qid,k in cells for _ in range(PAIRS_PER_CELL)]
        rng=random.Random(SEED+83)
        rng.shuffle(schedule)
        orders=["AB","BA"]*(len(schedule)//2)
        rng.shuffle(orders)
        pairs=[]
        for (qid,k),order in zip(schedule,orders):
            result={path:run(path,qid,k,True) for path in order}
            pairs.append({"query_id":qid,"limit":k,"order":order,**result,
                          "paired_delta_B_minus_A_ms":result["B"]["total_ms"]-result["A"]["total_ms"]})
        return pairs
    finally:
        for name,callback in hooks:
            event.remove(native.engine,name,callback)


def describe(pairs):
    delta=[p["paired_delta_B_minus_A_ms"] for p in pairs]
    def stats(path,key):
        return quantiles([p[path]["total_ms"] if key=="total_ms" else p[path]["phases_ms"][key] for p in pairs])
    return {"pairs":len(pairs),"A_historical_ms":stats("A","total_ms"),"B_current_ms":stats("B","total_ms"),
            "paired_B_minus_A_ms":quantiles(delta),"median_paired_delta_ms":round(statistics.median(delta),3),
            "B_faster_pairs":sum(v<0 for v in delta),"B_slower_pairs":sum(v>0 for v in delta),
            "tied_pairs":sum(v==0 for v in delta),
            "A_binding_cursor_ms":stats("A","cursor_binding"),"A_timeout_cursor_ms":stats("A","cursor_timeout"),
            "B_combined_cursor_ms":stats("B","cursor_binding_timeout"),
            "A_checkout_ms":stats("A","start_to_checkout"),"B_checkout_ms":stats("B","start_to_checkout"),
            "A_residence_ms":stats("A","connection_residence"),"B_residence_ms":stats("B","connection_residence"),
            "actual_cursor_calls_A":5,"actual_cursor_calls_B":4}


def run_case(owner,runtime,state,n,dim):
    schema="paired_exact_"+uuid4().hex
    admin=create_engine(owner)
    engine=None
    created=False
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn,"CREATE SCHEMA {schema}",schema=sql.Identifier(schema)))
            created=True
        options={"options":"-csearch_path="+schema+" -cmax_parallel_workers_per_gather=0"}
        owner_scoped,runtime_scoped=owner.update_query_dict(options),runtime.update_query_dict(options)
        service=DiscoveryService(Config(state/schema,database_url=owner_scoped.render_as_string(hide_password=False),
                                        shared=True),migrate=True,provision_native_scoped=True)
        service.store.engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(render(conn,"GRANT USAGE ON SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema),runtime=sql.Identifier(runtime.username)))
            conn.exec_driver_sql(render(conn,"GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {schema} TO {runtime}",
                schema=sql.Identifier(schema),runtime=sql.Identifier(runtime.username)))
        engine=create_engine(runtime_scoped,pool_pre_ping=True)
        with engine.connect() as conn:
            flags=conn.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,"
                "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') FROM pg_roles WHERE rolname=current_user")).one()
            if any(flags) or int(conn.exec_driver_sql("SHOW server_version_num").scalar_one())!=160016:
                raise ValueError("Expected restricted runtime on qualified PostgreSQL16.16")
            if conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar_one()!="0.8.7":
                raise ValueError("Expected qualified pgvector0.8.7")
        native=ScopedNativeVectors(engine)
        catalog=Catalog(engine,migrate=False)
        job,_,_=build_scope(catalog,native,"target","app",n,dim,SEED)
        g=random.Random(SEED)
        vectors=[vector_values(vector_for(i,dim,g,False)) for i in range(n)]
        q_rng=random.Random(SEED+1)
        queries=[[1.0]+[0.0]*(dim-1),[0.0,1.0]+[0.0]*(dim-2),
                 [round(q_rng.uniform(-1,1),6) for _ in range(dim)]]
        oracles=[independent_oracle(vectors,q) for q in queries]
        scope=("target","app",job)
        model=profile(dim)
        for qid,q in enumerate(queries):
            for k in LIMITS:
                if native.vectors(*scope,model,q,k)!=oracles[qid][:k] or historical_exact(native,*scope,model,q,k)!=oracles[qid][:k]:
                    raise AssertionError("Historical or current path failed independent oracle before foreign rows")
        build_scope(catalog,native,"foreign","app",min(n,1000),dim,SEED+2,foreign=True)
        build_scope(catalog,native,"target","other-app",16,dim//2,SEED+3,foreign=True)
        with engine.connect() as conn:
            storage=conn.execute(text("SELECT COALESCE(sum(pg_catalog.pg_total_relation_size(c.oid)),0) "
                "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace ns ON ns.oid=c.relnamespace "
                "WHERE ns.nspname=:s AND c.relkind='r'"),{"s":schema}).scalar_one()
            storage=int(storage)
            if not 0 < storage <= 256*1024**2:
                raise ValueError("Paired research exceeded synthetic scope storage limit")
        pairs=paired_run(native,scope,model,queries,oracles)
        return {"target_rows":n,"dimensions":dim,"foreign_rows":min(n,1000)+16,"scope_storage_bytes":storage,
                "oracle_exact_before_and_every_pair_after_foreign_rows":True,
                "balanced_order":{"AB":sum(p["order"]=="AB" for p in pairs),
                                  "BA":sum(p["order"]=="BA" for p in pairs)},
                "aggregate":describe(pairs),
                "cells":[{"query_id":qid,"limit":k,**describe([p for p in pairs if p["query_id"]==qid and p["limit"]==k])}
                         for qid in range(len(queries)) for k in LIMITS]}
    finally:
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
    with tempfile.TemporaryDirectory(prefix="paired-exact-") as directory:
        cases=[run_case(owner,runtime,Path(directory),n,d) for n in SIZES for d in DIMENSIONS]
    args.output.write_text(json.dumps({"revision":args.revision,"cases":cases,
        "limitations":"Synthetic same-run warm loopback paired timings with instrumentation; no remote simulation, "
                      "SLA or customer workload. Negative paired delta means current faster, not causal beyond this fixture."},
        indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
