"""Scoped vector DML primitives; integration remains intentionally unexposed."""
import json
import os
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, event, select, text, update
from sqlalchemy.engine import Engine as SQLAlchemyEngine

from diamond_mcp.catalog import Catalog, LeaseLost, active, chunks, jobs, tasks
from diamond_mcp.engine import Config
from diamond_mcp.queue_backend import LEGACY_QUEUE, SCOPED_QUEUE
from diamond_mcp.scoped_vectors import BACKEND, ScopedNativeVectors, job_metadata, profile_digest, vector_values
from diamond_mcp.service import DiscoveryService


PROFILE = {"model": "synthetic-fixture", "revision": "1"}


def test_profile_digest_canonical_and_mode_marker():
    assert profile_digest({"b": 2, "a": 1}) == profile_digest({"a": 1, "b": 2})
    assert profile_digest(PROFILE) != profile_digest({**PROFILE, "revision": "2"})
    assert job_metadata(None) == {"native_backend": BACKEND, "native_profile_digest": None}
    assert job_metadata(PROFILE)["native_profile_digest"] == profile_digest(PROFILE)
    for value in ({}, [], {"x": float("nan")}, {"x": object()}):
        with pytest.raises(ValueError):
            profile_digest(value)


@pytest.mark.parametrize("invalid", [
    [], [0, -0.0], [1e-50], [float("nan"), 1], [float("inf")],
    [1e80], [True, 1], ["1", 2], [1] * 2001, "not-a-vector",
])
def test_vector_rejects_invalid_or_unrepresentable_values(invalid):
    with pytest.raises(ValueError):
        vector_values(invalid)


def test_vector_normalizes_float32_without_replacing_cosine_values():
    result = vector_values([1.0, 0.1])
    assert result[0] == 1.0
    assert result[1] == pytest.approx(0.1)
    assert result[1] != 0.1


URL = os.getenv("DIAMOND_TEST_PG_URL")
RUNTIME_URL = os.getenv("DIAMOND_TEST_PG_RUNTIME_URL")
real_pg = pytest.mark.skipif(not URL, reason="Requires disposable PostgreSQL/pgvector fixture URL")


def _task(catalog, job, project, app, kind, queue_backend=SCOPED_QUEUE):
    id_ = uuid4().hex
    with catalog.engine.begin() as conn:
        conn.execute(tasks.insert().values(id=id_, job=job, project=project, app=app, kind=kind,
            state="PENDING", attempts=0, lease_until=0, available_at=0, payload="{}"))
    task = catalog.claim("fixture-worker", job, queue_backend=queue_backend)
    assert task["id"] == id_ and task["kind"] == kind
    return task


def _begin(catalog, project, app, profile=PROFILE, *, scoped=True):
    payload = {"neural_profile": profile, **(job_metadata(profile) if scoped else {})}
    route = SCOPED_QUEUE if scoped else LEGACY_QUEUE
    job = catalog.create_job(project, app, "synthetic fixture", payload, queue_backend=route)
    scanner = catalog.claim("fixture-scanner", job, queue_backend=route)
    assert scanner["kind"] == "inventory"
    with catalog.engine.begin() as conn:
        catalog.fence(conn, scanner)
        conn.execute(update(tasks).where(tasks.c.id == scanner["id"]).values(state="DONE", token=None, lease_until=0))
        conn.execute(update(jobs).where(jobs.c.id == job).values(inventory_done=1))
    return job, _task(catalog, job, project, app, "extract", route)


def _chunk(catalog, conn, task, id_, vector):
    catalog.upsert(conn, chunks, dict(project=task["project"], app=task["app"], job=task["job"],
        id=id_, file="fixture", name=id_, alias=id_, kind="fixture", body="synthetic",
        payload="{}", vector=json.dumps(vector) if vector is not None else None),
        ["project", "app", "job", "id"])


def _extract(catalog, native, task, vectors, profile=PROFILE):
    with catalog.engine.begin() as conn:
        catalog.fence(conn, task)
        for id_, vector in vectors.items():
            _chunk(catalog, conn, task, id_, vector)
        assert native.write_batch(catalog, conn, task, profile, list(vectors)) == len(vectors)
        conn.execute(update(tasks).where(tasks.c.id == task["id"]).values(state="DONE", token=None, lease_until=0))


def _finish(catalog, native, project, app, job, profile=PROFILE):
    final = _task(catalog, job, project, app, "finalize")
    with catalog.engine.begin() as conn:
        native.validate_finalization(catalog, conn, final, profile)
        conn.execute(update(tasks).where(tasks.c.id == final["id"]).values(state="DONE", token=None, lease_until=0))
        conn.execute(update(jobs).where(jobs.c.id == job).values(state="COMPLETED"))
        conn.execute(delete(active).where(active.c.project == project, active.c.app == app))


@real_pg
def test_fenced_static_dml_scope_exact_ranking_and_old_snapshots(tmp_path):
    migration = DiscoveryService(Config(tmp_path / "migration", database_url=URL, shared=True),
                                 migrate=True, provision_native_scoped=True)
    migration.store.engine.dispose()
    engine = create_engine(RUNTIME_URL or URL, pool_pre_ping=True)
    statements = []
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())
    event.listen(SQLAlchemyEngine, "before_cursor_execute", record)
    try:
        if RUNTIME_URL:
            with engine.connect() as conn:
                privileges = conn.execute(text(
                    "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, "
                    "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') "
                    "FROM pg_roles WHERE rolname=current_user"
                )).one()
                assert not any(privileges)
        catalog = Catalog(engine, migrate=False)
        native = ScopedNativeVectors(engine)
        project = "scoped-" + uuid4().hex
        app = "a"
        current, extract = _begin(catalog, project, app)
        values = {"near": [0.9, 0.1], "near2": [0.9, 0.1], "same-id": [0.7, 0.3], "far": [0, 1]}
        _extract(catalog, native, extract, values)
        _finish(catalog, native, project, app, current)
        expected = ["near", "near2", "same-id", "far"]
        assert native.vectors(project, app, current, PROFILE, [1, 0]) == expected

        # Same IDs and closer vectors in a different project, app or snapshot
        # must never influence candidate ranking. Mixed dimensions in another
        # scope must not cause a distance calculation error in this one.
        for p, a, vector in [("foreign-" + uuid4().hex, app, [1, 0]),
                              (project, "other-app", [1, 0, 0]), (project, app, [1, 0])]:
            foreign, task = _begin(catalog, p, a)
            _extract(catalog, native, task, {"same-id": vector,
                **{f"closer-{i}": vector for i in range(100)}})
            _finish(catalog, native, p, a, foreign)
            assert native.vectors(project, app, current, PROFILE, [1, 0]) == expected
        with pytest.raises(ValueError, match="outside its authorized scope"):
            native.vectors("unauthorized", app, current, PROFILE, [1, 0])
        with pytest.raises(ValueError, match="dimension or model profile"):
            native.vectors(project, app, current, PROFILE, [1, 0, 0])
        with pytest.raises(ValueError, match="profile differs"):
            native.vectors(project, app, current, {**PROFILE, "revision": "2"}, [1, 0])

        old, old_task = _begin(catalog, project, app, scoped=False)
        with engine.begin() as conn:
            catalog.fence(conn, old_task)
            _chunk(catalog, conn, old_task, "same-id", [1, 0])
            conn.execute(update(tasks).where(tasks.c.id == old_task["id"]).values(state="DONE", token=None, lease_until=0))
            conn.execute(update(jobs).where(jobs.c.id == old).values(state="COMPLETED"))
            conn.execute(delete(active).where(active.c.project == project, active.c.app == app))
        with pytest.raises(ValueError, match="migration or reanalysis"):
            native.vectors(project, app, old, PROFILE, [1, 0])

        failed, task = _begin(catalog, project, "bad")
        # Stale token and forged project cannot write via any scoped DML path.
        with engine.begin() as conn:
            conn.execute(update(tasks).where(tasks.c.id == task["id"]).values(lease_until=0))
        replacement = catalog.claim("replacement", failed, queue_backend=SCOPED_QUEUE)
        assert replacement["token"] != task["token"]
        for invalid in (task, {**replacement, "project": "forged"}):
            with pytest.raises(LeaseLost), engine.begin() as conn:
                native.write_batch(catalog, conn, invalid, PROFILE, [])
        with pytest.raises(ValueError, match="profile differs"), engine.begin() as conn:
            native.write_batch(catalog, conn, replacement, {**PROFILE, "revision": "2"}, [])

        # A malformed mixed-dimension extraction rolls back its pending chunks and vectors.
        with pytest.raises(ValueError, match="mixes vector dimensions"), engine.begin() as conn:
            catalog.fence(conn, replacement)
            _chunk(catalog, conn, replacement, "mixed1", [1, 0])
            _chunk(catalog, conn, replacement, "mixed2", [1, 0, 0])
            native.write_batch(catalog, conn, replacement, PROFILE, ["mixed1", "mixed2"])
        assert catalog.count_chunks(project, "bad", failed) == 0
        with engine.begin() as conn:
            catalog.fence(conn, replacement)
            _chunk(catalog, conn, replacement, "incomplete", [0, 1])
            conn.execute(update(tasks).where(tasks.c.id == replacement["id"]).values(state="DONE", token=None, lease_until=0))
        final = _task(catalog, failed, project, "bad", "finalize")
        with pytest.raises(ValueError, match="incomplete or differs"), engine.begin() as conn:
            native.validate_finalization(catalog, conn, final, PROFILE)
        inconsistent, task = _begin(catalog, project, "mismatch")
        _extract(catalog, native, task, {"changed": [1, 0]})
        with engine.begin() as conn:
            conn.execute(update(chunks).where(chunks.c.job == inconsistent, chunks.c.project == project,
                chunks.c.app == "mismatch", chunks.c.id == "changed").values(vector="[0,1]"))
        final = _task(catalog, inconsistent, project, "mismatch", "finalize")
        with pytest.raises(ValueError, match="incomplete or differs"), engine.begin() as conn:
            native.validate_finalization(catalog, conn, final, PROFILE)
        assert not any(sql.startswith(("CREATE ", "ALTER ", "DROP ")) for sql in statements)
    finally:
        event.remove(SQLAlchemyEngine, "before_cursor_execute", record)
        engine.dispose()

@real_pg
def test_read_binding_timeout_preserves_guard_before_metadata_on_shadow_stale_missing(tmp_path):
    migration = DiscoveryService(Config(tmp_path / "binding-guard", database_url=URL, shared=True),
                                 migrate=True, provision_native_scoped=True)
    migration.store.engine.dispose()
    operator = create_engine(URL)
    engine = create_engine(RUNTIME_URL or URL)
    shadow = "read_shadow_" + uuid4().hex
    empty = "read_empty_" + uuid4().hex
    missing = "read_missing_" + uuid4().hex
    quote = operator.dialect.identifier_preparer.quote_identifier
    try:
        with operator.begin() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {quote(shadow)}")
            conn.exec_driver_sql(f"CREATE SCHEMA {quote(empty)}")
            conn.exec_driver_sql(f"CREATE TABLE {quote(shadow)}.d3_jobs (id text)")
            if RUNTIME_URL:
                runtime_role = engine.url.username
                for schema in (shadow, empty):
                    conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA {quote(schema)} TO {quote(runtime_role)}")
        native = ScopedNativeVectors(engine)
        recorded = []
        def record(conn, cursor, statement, parameters, context, executemany):
            recorded.append(statement.strip().lower())
        event.listen(engine, "before_cursor_execute", record)
        try:
            with engine.begin() as conn:
                conn.execute(text("SELECT pg_catalog.set_config('statement_timeout','2500',true)"))
                recorded.clear()
                native._binding(conn, read_timeout=True)
                assert len(recorded) == 1 and recorded[0].startswith("with binding as materialized")
                assert conn.execute(text("SELECT setting::integer FROM pg_catalog.pg_settings WHERE name='statement_timeout'")).scalar_one() == 10000
            for schema in (shadow, empty, missing):
                with engine.begin() as conn:
                    conn.execute(text("SELECT pg_catalog.set_config('statement_timeout','2500',true)"))
                    conn.execute(text("SELECT pg_catalog.set_config('search_path',:path,true)"),
                                 {"path": schema})
                    recorded.clear()
                    with pytest.raises(ValueError, match="Native vector transaction catalog binding changed"):
                        native._binding(conn, read_timeout=True)
                    assert len(recorded) == 1 and recorded[0].startswith("with binding as materialized")
                    assert conn.execute(text("SELECT setting::integer FROM pg_catalog.pg_settings WHERE name='statement_timeout'")).scalar_one() == 2500
        finally:
            event.remove(engine, "before_cursor_execute", record)
    finally:
        engine.dispose()
        with operator.begin() as conn:
            for schema in (shadow, empty):
                conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {quote(schema)} CASCADE")
        operator.dispose()
