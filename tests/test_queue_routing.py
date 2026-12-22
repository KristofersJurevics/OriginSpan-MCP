"""Durable queue admission and routing; scoped runtime remains unexposed."""
import json
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.engine import make_url

from diamond_mcp.catalog import Catalog, active, jobs, tasks
from diamond_mcp.engine import Config
from diamond_mcp.pipeline import Pipeline
from diamond_mcp.queue_backend import LEGACY_QUEUE, SCOPED_QUEUE
from diamond_mcp.scoped_vectors import job_metadata


@pytest.fixture(params=["sqlite", "postgresql"])
def routed_catalog(request, tmp_path):
    if request.param == "sqlite":
        engine = create_engine("sqlite:///" + (tmp_path / "queue.sqlite").as_posix())
        try:
            yield Catalog(engine, migrate=True)
        finally:
            engine.dispose()
        return
    url = os.getenv("DIAMOND_TEST_PG_URL")
    if not url:
        pytest.skip("Requires isolated PostgreSQL fixture URL")
    owner = create_engine(url)
    schema = "queue_route_" + uuid4().hex
    scoped_engine = None
    try:
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema)
            conn.exec_driver_sql(f"CREATE SCHEMA {quoted}")
        scoped_engine = create_engine(make_url(url).update_query_dict({"options": "-csearch_path=" + schema}))
        yield Catalog(scoped_engine, migrate=True)
    finally:
        if scoped_engine is not None:
            scoped_engine.dispose()
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema)
            conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {quoted} CASCADE")
        owner.dispose()


SCOPED_PAYLOAD = {"neural_profile": None, **job_metadata(None)}


def _state(catalog, id_):
    with catalog.engine.connect() as conn:
        row = conn.execute(select(tasks.c.state, tasks.c.attempts, tasks.c.token, tasks.c.lease_until)
                           .where(tasks.c.id == id_)).one()
        return tuple(row)


def _job_state(catalog, id_):
    with catalog.engine.connect() as conn:
        return conn.execute(select(jobs.c.state).where(jobs.c.id == id_)).scalar_one()


def test_admission_and_claim_routes_keep_leases_separate(routed_catalog):
    c = routed_catalog
    for marker, route in [(SCOPED_PAYLOAD, LEGACY_QUEUE), ({}, SCOPED_QUEUE), ({}, "unsupported")]:
        with pytest.raises(ValueError, match="backend marker|Unknown worker queue backend"):
            c.create_job("p", "rejected", "synthetic", marker, queue_backend=route)
    with c.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(jobs)).scalar_one() == 0
        assert conn.execute(select(func.count()).select_from(active)).scalar_one() == 0

    legacy = c.create_job("p", "legacy", "synthetic", {})
    scoped = c.create_job("p", "scoped", "synthetic", SCOPED_PAYLOAD, queue_backend=SCOPED_QUEUE)
    before = _state(c, scoped)
    with pytest.raises(ValueError, match="different worker backend"):
        c.claim("legacy-worker", scoped)
    assert _state(c, scoped) == before
    first = c.claim("legacy-worker")
    assert first["job"] == legacy and first["attempts"] == 1
    assert c.claim("legacy-worker") is None
    assert c.claim("scoped-worker", queue_backend=SCOPED_QUEUE)["job"] == scoped
    assert c.claim("scoped-worker", queue_backend=SCOPED_QUEUE) is None
    with c.engine.begin() as conn:
        conn.execute(update(tasks).where(tasks.c.id.in_([scoped, legacy])).values(lease_until=0))
    expired = _state(c, legacy)
    with pytest.raises(ValueError, match="different worker backend"):
        c.claim("scoped-worker", legacy, queue_backend=SCOPED_QUEUE)
    assert _state(c, legacy) == expired
    assert c.claim("legacy-replacement")["job"] == legacy
    assert c.claim("scoped-replacement", queue_backend=SCOPED_QUEUE)["job"] == scoped
    assert _state(c, legacy)[1] == _state(c, scoped)[1] == 2


def test_unknown_future_marker_never_consumed(routed_catalog):
    c = routed_catalog
    job = c.create_job("p", "future", "synthetic", {})
    # Simulate a future-version database row, not a supported admission path.
    with c.engine.begin() as conn:
        conn.execute(update(jobs).where(jobs.c.id == job).values(payload=json.dumps(
            {"native_backend": "future-native-mode"})))
    before = _state(c, job)
    for route in (LEGACY_QUEUE, SCOPED_QUEUE):
        assert c.claim("worker", queue_backend=route) is None
        with pytest.raises(ValueError, match="different worker backend"):
            c.claim("worker", job, queue_backend=route)
    assert _state(c, job) == before
    with pytest.raises(ValueError, match="Unknown worker queue backend"):
        c.claim("worker", queue_backend="unknown")


def test_legacy_recovery_does_not_mutate_scoped_job(routed_catalog, tmp_path):
    c = routed_catalog
    pipeline = Pipeline(c, Config(tmp_path / "state"))
    scoped = c.create_job("p", "scoped-expired", "synthetic", SCOPED_PAYLOAD, queue_backend=SCOPED_QUEUE)
    task = c.claim("scoped-worker", scoped, queue_backend=SCOPED_QUEUE)
    with c.engine.begin() as conn:
        conn.execute(update(tasks).where(tasks.c.id == task["id"]).values(attempts=3, lease_until=0))
    expired = _state(c, scoped)
    assert pipeline.step("legacy-worker", isolate=False) is False
    pipeline.reconcile(scoped)
    assert _state(c, scoped) == expired
    assert _job_state(c, scoped) == "RUNNING"
    with pytest.raises(ValueError, match="different worker backend"):
        pipeline.step("legacy-worker", scoped, isolate=False)
    assert _state(c, scoped) == expired

    # An explicitly cancelled job can be closed through the existing
    # cancellation path even when its dedicated backend is unavailable.
    with c.engine.begin() as conn:
        conn.execute(update(jobs).where(jobs.c.id == scoped).values(cancelled=1, state="CANCELLING"))
    pipeline.reconcile(scoped)
    assert _job_state(c, scoped) == "CANCELLED"
    with c.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(active).where(active.c.job == scoped)).scalar_one() == 0


def test_legacy_reconcile_does_not_enqueue_scoped_finalizer(routed_catalog, tmp_path):
    c = routed_catalog
    pipeline = Pipeline(c, Config(tmp_path / "state"))
    scoped = c.create_job("p", "scoped-ready", "synthetic", SCOPED_PAYLOAD, queue_backend=SCOPED_QUEUE)
    scanner = c.claim("scoped-worker", scoped, queue_backend=SCOPED_QUEUE)
    with c.engine.begin() as conn:
        c.fence(conn, scanner)
        conn.execute(update(tasks).where(tasks.c.id == scanner["id"]).values(state="DONE", token=None, lease_until=0))
        conn.execute(update(jobs).where(jobs.c.id == scoped).values(inventory_done=1))
    assert pipeline.step("legacy-worker", isolate=False) is False
    pipeline.reconcile(scoped)
    with c.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(tasks).where(tasks.c.job == scoped)).scalar_one() == 1
        assert conn.execute(select(jobs.c.state).where(jobs.c.id == scoped)).scalar_one() == "RUNNING"
