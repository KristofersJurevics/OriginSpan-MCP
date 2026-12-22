"""Explicit scoped runtime integration; real PG tests use disposable roles."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, inspect, select, text, update
from sqlalchemy.engine import Engine as SQLAlchemyEngine, make_url

from diamond_mcp.catalog import chunks, jobs, tasks
from diamond_mcp.engine import Actor, Config
from diamond_mcp.queue_backend import LEGACY_QUEUE, SCOPED_QUEUE
from diamond_mcp.service import DiscoveryService


def _mode(monkeypatch, enabled, mode):
    monkeypatch.setenv("ORIGINSPAN_PGVECTOR", "true" if enabled else "false")
    monkeypatch.setenv("ORIGINSPAN_PGVECTOR_MODE", mode)


@pytest.mark.parametrize("enabled,mode,message", [
    (False, "scoped-exact", "requires ORIGINSPAN_PGVECTOR=true"),
    (True, "scoped-exact", "requires PostgreSQL"),
    (False, "typo", "Unknown pgvector mode"),
])
def test_explicit_mode_rejects_before_sqlite_schema_mutation(tmp_path, monkeypatch, enabled, mode, message):
    _mode(monkeypatch, enabled, mode)
    url = "sqlite:///" + (tmp_path / "guard.sqlite").as_posix()
    config = Config(tmp_path / "state", database_url=url)
    with pytest.raises(ValueError, match=message):
        DiscoveryService(config)
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


URL = os.getenv("DIAMOND_TEST_PG_URL")
RUNTIME_URL = os.getenv("DIAMOND_TEST_PG_RUNTIME_URL")
real_pg = pytest.mark.skipif(not URL, reason="Requires disposable PostgreSQL/pgvector test URL")


class Embeddings:
    profile = {"model": "synthetic-scoped-runtime-adapter", "revision": "1"}

    def encode(self, values, query=False):
        return [[1.0, 0.0] if "birth" in v.lower() or "dob" in v.lower() else [0.0, 1.0] for v in values]


@real_pg
def test_scoped_runtime_requires_prior_operator_provisioning(tmp_path, monkeypatch):
    _mode(monkeypatch, True, "scoped-exact")
    owner = create_engine(URL)
    schema = "runtime_guard_" + uuid4().hex
    engine = None
    try:
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema)
            conn.exec_driver_sql(f"CREATE SCHEMA {quoted}")
        url = make_url(URL).update_query_dict({"options": "-csearch_path=" + schema})
        engine = create_engine(url)
        config = Config(tmp_path / "state", database_url=url.render_as_string(hide_password=False))
        # Even a local (nonshared) scoped service must not auto-provision.
        with pytest.raises(ValueError, match="not provisioned"):
            DiscoveryService(config)
        assert inspect(engine).get_table_names() == []
    finally:
        if engine is not None:
            engine.dispose()
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema)
            conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {quoted} CASCADE")
        owner.dispose()


@real_pg
def test_restricted_scoped_worker_end_to_end_and_failed_finalization(tmp_path, monkeypatch):
    _mode(monkeypatch, True, "scoped-exact")
    source = tmp_path / "input"
    source.mkdir()
    (source / "schema.sql").write_text("CREATE TABLE person (id INT,dob DATE);")
    (source / "dictionary.md").write_text("dob is a date of birth for a person")
    state = tmp_path / "state"
    migration = DiscoveryService(Config(state, (source,), database_url=URL, shared=True),
                                 Embeddings(), migrate=True, provision_native_scoped=True)
    migration.store.engine.dispose()
    config = Config(state, (source,), database_url=RUNTIME_URL or URL, shared=True)
    statements = []
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())
    event.listen(SQLAlchemyEngine, "before_cursor_execute", record)
    scoped = None
    legacy = None
    try:
        scoped = DiscoveryService(config, Embeddings())
        assert scoped.retrieval.backend == SCOPED_QUEUE
        assert scoped.pipeline.queue_backend == SCOPED_QUEUE
        if RUNTIME_URL:
            with scoped.store.engine.connect() as conn:
                privileges = conn.execute(text(
                    "SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls,"
                    "pg_catalog.has_schema_privilege(current_user,current_schema(),'CREATE') "
                    "FROM pg_roles WHERE rolname=current_user"
                )).one()
                assert not any(privileges)

        # Configured operator-managed synthetic sources only; shared API
        # registration itself still rejects a caller-supplied server path.
        project = "scoped-run-" + uuid4().hex
        actor = Actor("fixture", frozenset({project}))
        with pytest.raises(PermissionError):
            scoped.register(actor, project, "unapproved-path", source)
        config.shared = False
        app = scoped.register(actor, project, "Scoped native", source)["id"]
        config.shared = True
        job = scoped.start(actor, project, app)["id"]

        _mode(monkeypatch, False, "hnsw")
        legacy_config = Config(state, (source,), database_url=RUNTIME_URL or URL, shared=True)
        legacy = DiscoveryService(legacy_config, Embeddings())
        assert legacy.pipeline.queue_backend == LEGACY_QUEUE
        legacy_config.shared = False
        old_app = legacy.register(actor, project, "Legacy", source)["id"]
        legacy_config.shared = True
        old_job = legacy.start(actor, project, old_app)["id"]
        with pytest.raises(ValueError, match="different worker backend"):
            legacy.pipeline.step("wrong-mode", job, isolate=False)
        with pytest.raises(ValueError, match="different worker backend"):
            scoped.pipeline.step("wrong-mode", old_job, isolate=False)
        assert scoped.job(actor, project, app, job)["status"] == "QUEUED"
        assert legacy.job(actor, project, old_app, old_job)["status"] == "QUEUED"
        legacy.pipeline.run("legacy-fixture", old_job, isolate=False)
        assert legacy.job(actor, project, old_app, old_job)["status"] == "COMPLETED"

        # Exercise an independent worker process with the real service/queue,
        # using a deterministic synthetic embedding adapter, not a model download.
        code = """
import json, os, sys
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.engine import Engine
from diamond_mcp.engine import Config, Actor
from diamond_mcp.service import DiscoveryService
class Embeddings:
    profile = {"model":"synthetic-scoped-runtime-adapter","revision":"1"}
    def encode(self, values, query=False):
        return [[1.0,0.0] if "birth" in v.lower() or "dob" in v.lower() else [0.0,1.0] for v in values]
statements=[]
def record(conn,cursor,statement,parameters,context,executemany):
    statements.append(statement.strip().upper())
event.listen(Engine,"before_cursor_execute",record)
state,source,project,app,job=sys.argv[1:]
service=DiscoveryService(Config(Path(state),(Path(source),),database_url=os.environ["ORIGINSPAN_DATABASE_URL"],shared=True), Embeddings())
service.pipeline.run("independent-scoped-worker",job,isolate=False)
status=service.job(Actor("fixture",frozenset({project})),project,app,job)["status"]
assert not any(s.startswith(("CREATE ","ALTER ","DROP ")) for s in statements)
print(json.dumps({"status":status,"backend":service.retrieval.backend,"ddl":False}),flush=True)
service.store.engine.dispose()
"""
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "PYTHONDONTWRITEBYTECODE")
               if k in os.environ}
        # Preserve the exact source and any explicitly selected public test deps.
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[1] / "src"), os.environ.get("PYTHONPATH")]))
        env.update(ORIGINSPAN_DATABASE_URL=RUNTIME_URL or URL, ORIGINSPAN_PGVECTOR="true",
                   ORIGINSPAN_PGVECTOR_MODE="scoped-exact", ORIGINSPAN_EXTERNAL_WORKERS="true")
        result = subprocess.run([sys.executable, "-c", code, str(state), str(source), project, app, job],
                                env=env, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.strip().splitlines()[-1]) == {"status": "COMPLETED", "backend": SCOPED_QUEUE, "ddl": False}
        published = scoped.job(actor, project, app, job)
        assert published["status"] == "COMPLETED"
        assert published["neural"]["backend"] == SCOPED_QUEUE
        query = scoped.search(actor, project, app, job, "birth date", "semantic")
        assert query["findings"] and query["neural"]["backend"] == SCOPED_QUEUE
        with pytest.raises(PermissionError):
            scoped.search(Actor("foreign", frozenset({"different"})), project, app, job, "birth", "semantic")
        with pytest.raises(ValueError, match="matching native backend"):
            scoped.search(actor, project, old_app, old_job, "birth", "semantic")
        with pytest.raises(ValueError, match="matching native backend"):
            legacy.search(actor, project, app, job, "birth", "hybrid")
        with scoped.store.engine.connect() as conn:
            assert conn.execute(text("SELECT pg_catalog.to_regclass(:table)"),
                                {"table": scoped.retrieval.table(project, app, job)}).scalar_one() is None

        # Inject a synthetic inconsistency only after extraction, and prove
        # exhausting the scoped finalizer does not replace the good snapshot.
        failed = scoped.start(actor, project, app)["id"]
        final = None
        for _ in range(30):
            scoped.pipeline.step("fixture-scoped", failed, isolate=False)
            with scoped.store.engine.connect() as conn:
                final = conn.execute(select(tasks.c.id).where(tasks.c.job == failed,
                    tasks.c.kind == "finalize", tasks.c.state == "PENDING")).scalar_one_or_none()
            if final:
                break
        assert final, "Scoped finalization task was not queued"
        with scoped.store.engine.begin() as conn:
            row = conn.execute(select(chunks.c.id, chunks.c.vector).where(chunks.c.project == project,
                chunks.c.app == app, chunks.c.job == failed, chunks.c.vector.is_not(None)).limit(1)).one()
            changed = "[0,1]" if json.loads(row.vector) == [1.0, 0.0] else "[1,0]"
            conn.execute(update(chunks).where(chunks.c.project == project, chunks.c.app == app,
                chunks.c.job == failed, chunks.c.id == row.id).values(vector=changed))
        for _ in range(3):
            scoped.pipeline.step("fixture-scoped", failed, isolate=False)
            with scoped.store.engine.begin() as conn:
                conn.execute(update(tasks).where(tasks.c.id == final, tasks.c.state == "PENDING").values(available_at=0))
        assert scoped.job(actor, project, app, failed)["status"] == "FAILED"
        assert scoped.app(actor, project, app)["current_analysis"] == job
        with pytest.raises(ValueError, match="not published"):
            scoped.search(actor, project, app, failed, "birth", "semantic")
        assert not any(sql.startswith(("CREATE ", "ALTER ", "DROP ")) for sql in statements)
    finally:
        event.remove(SQLAlchemyEngine, "before_cursor_execute", record)
        if scoped is not None:
            scoped.store.engine.dispose()
        if legacy is not None:
            legacy.store.engine.dispose()
