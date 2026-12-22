"""Synthetic operator-only native vector schema provisioning tests."""
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from diamond_mcp.catalog import chunks, jobs
from diamond_mcp.engine import Config
from diamond_mcp.native_schema import NativeScopedSchema
from diamond_mcp.service import DiscoveryService


def test_explicit_native_provisioning_rejects_sqlite_before_ddl(tmp_path):
    url = "sqlite:///" + (tmp_path / "state.sqlite").as_posix()
    config = Config(tmp_path / "state", database_url=url)
    with pytest.raises(ValueError, match="explicit migrate command"):
        DiscoveryService(config, provision_native_scoped=True)
    with pytest.raises(ValueError, match="requires PostgreSQL"):
        DiscoveryService(config, migrate=True, provision_native_scoped=True)
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


URL = os.getenv("DIAMOND_TEST_PG_URL")
real_pg = pytest.mark.skipif(not URL, reason="Requires isolated PostgreSQL/pgvector test URL")


@real_pg
def test_operator_provisioning_idempotent_and_scope_constraints(tmp_path):
    config = Config(tmp_path / "state", database_url=URL, shared=True)
    service = DiscoveryService(config, migrate=True, provision_native_scoped=True)
    engine = service.store.engine
    try:
        assert service.native_scoped_schema_version == NativeScopedSchema.VERSION
        schema = NativeScopedSchema(engine)
        before = inspect(engine).get_table_names()
        assert schema.preflight() == schema.provision() == schema.VERSION
        assert inspect(engine).get_table_names() == before

        tag = uuid4().hex
        project, foreign, app = "native-" + tag, "foreign-" + tag, "app"
        job, other_job = uuid4().hex, uuid4().hex
        digest = "a" * 64
        with engine.begin() as conn:
            app_schema, extension_schema = schema._binding(conn)
            scopes = schema._qualified(conn, app_schema, schema.SCOPES)
            vectors = schema._qualified(conn, app_schema, schema.EMBEDDINGS)
            vector_type = schema._qualified(conn, extension_schema, "vector")
            for p, j in [(project, job), (foreign, other_job)]:
                conn.execute(jobs.insert().values(id=j, project=p, app=app, state="COMPLETED",
                    created=0, source="fixture", payload="{}"))
                conn.execute(chunks.insert().values(project=p, app=app, job=j, id="same-id",
                    file="fixture", name="fixture", alias="fixture", kind="fixture",
                    body="synthetic", payload="{}", vector="[1,0]"))

            scope_insert = text(f"INSERT INTO {scopes} (project,app,job,dimensions,profile_digest) "
                                "VALUES (:project,:app,:job,:dimensions,:digest)")
            vector_insert = text(f"INSERT INTO {vectors} (project,app,job,id,dimensions,profile_digest,embedding) "
                                 f"VALUES (:project,:app,:job,:id,:dimensions,:digest,CAST(:embedding AS {vector_type}))")
            valid = dict(project=project, app=app, job=job, dimensions=2, digest=digest)
            for changed in [
                dict(project=foreign), dict(app="other-app"), dict(dimensions=0),
                dict(dimensions=2001), dict(digest="not-a-profile-digest"),
            ]:
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(scope_insert, {**valid, **changed})
            conn.execute(scope_insert, valid)
            conn.execute(scope_insert, {**valid, "project": foreign, "job": other_job})
            row = dict(**valid, id="same-id", embedding="[1,0]")
            for changed in [
                dict(project=foreign), dict(app="other-app"), dict(job=other_job),
                dict(id="missing"), dict(dimensions=3), dict(digest="b" * 64),
                dict(embedding="[1,0,0]"), dict(embedding="[0,0]"),
            ]:
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(vector_insert, {**row, **changed})
            conn.execute(vector_insert, row)
            conn.execute(vector_insert, {**row, "project": foreign, "job": other_job})
            assert conn.execute(text(
                f"SELECT count(*) FROM {vectors} WHERE project=:project AND app=:app AND job=:job"
            ), valid).scalar_one() == 1
            # Roll back synthetic data, preserving all existing tables/evidence.
            conn.rollback()
    finally:
        engine.dispose()


@real_pg
def test_unsupported_native_component_rejected_before_legacy_ddl(tmp_path):
    # Isolate the unsupported marker in a fresh schema on the disposable test DB.
    schema_name = "native_guard_" + uuid4().hex
    engine = create_engine(URL)
    scoped = None
    try:
        with engine.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema_name)
            conn.exec_driver_sql(f"CREATE SCHEMA {quoted}")
            conn.exec_driver_sql(f"CREATE TABLE {quoted}.diamond_schema (component VARCHAR(30) "
                                 "PRIMARY KEY, version INTEGER NOT NULL)")
            conn.execute(text(f"INSERT INTO {quoted}.diamond_schema VALUES (:component,:version)"),
                         {"component": NativeScopedSchema.COMPONENT, "version": NativeScopedSchema.VERSION+1})
        url = make_url(URL).update_query_dict({"options": "-csearch_path=" + schema_name})
        scoped = create_engine(url)
        before = inspect(scoped).get_table_names()
        config = Config(tmp_path / "guard", database_url=url.render_as_string(hide_password=False), shared=True)
        with pytest.raises(ValueError, match="Unsupported native vector schema version"):
            DiscoveryService(config, migrate=True, provision_native_scoped=True)
        assert inspect(scoped).get_table_names() == before == ["diamond_schema"]
        with scoped.connect() as conn:
            assert conn.execute(text("SELECT version FROM diamond_schema WHERE component=:c"),
                                {"c": NativeScopedSchema.COMPONENT}).scalar_one() == NativeScopedSchema.VERSION+1
    finally:
        if scoped:
            scoped.dispose()
        with engine.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema_name)
            conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {quoted} CASCADE")
        engine.dispose()


@real_pg
@pytest.mark.parametrize("mutation", [
    "same_name_check",
    "nullable_embedding",
    "vector_typmod",
    "varchar_typmod",
    "wrong_fk_columns",
    "deferrable_fk",
    "wrong_pk_order",
    "wrong_job_index_order",
])
def test_native_definition_drift_rejected_without_repair(tmp_path, mutation):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine as SQLAlchemyEngine

    schema_name = "native_drift_" + uuid4().hex
    owner = create_engine(URL)
    scoped = None
    try:
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema_name)
            conn.exec_driver_sql(f"CREATE SCHEMA {quoted}")
        url = make_url(URL).update_query_dict({"options": "-csearch_path=" + schema_name})
        config = Config(tmp_path / "drift", database_url=url.render_as_string(hide_password=False), shared=True)
        service = DiscoveryService(config, migrate=True, provision_native_scoped=True)
        service.store.engine.dispose()
        scoped = create_engine(url)
        native = NativeScopedSchema(scoped)
        assert native.preflight() == native.VERSION
        with scoped.begin() as conn:
            path_before = conn.execute(text("SELECT pg_catalog.current_setting('search_path')")).scalar_one()
            app_schema, extension_schema = native._binding(conn)
            assert native._check(conn, app_schema, extension_schema, allow_missing=False) == native.VERSION
            assert conn.execute(text("SELECT pg_catalog.current_setting('search_path')")).scalar_one() == path_before
            if mutation == "same_name_check":
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes DROP CONSTRAINT d3_native_scopes_dimensions_ck")
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes ADD CONSTRAINT d3_native_scopes_dimensions_ck CHECK (TRUE)")
            elif mutation == "nullable_embedding":
                conn.exec_driver_sql("ALTER TABLE d3_native_embeddings ALTER COLUMN embedding DROP NOT NULL")
            elif mutation == "vector_typmod":
                vector_type = native._qualified(conn, extension_schema, "vector")
                conn.exec_driver_sql(f"ALTER TABLE d3_native_embeddings ALTER COLUMN embedding TYPE {vector_type}(2)")
            elif mutation == "varchar_typmod":
                conn.exec_driver_sql("ALTER TABLE d3_native_embeddings ALTER COLUMN profile_digest TYPE VARCHAR(65)")
            elif mutation == "wrong_fk_columns":
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes DROP CONSTRAINT d3_native_scopes_job_fk")
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes ADD CONSTRAINT d3_native_scopes_job_fk "
                                     "FOREIGN KEY (project,app,job) REFERENCES d3_jobs (app,project,id)")
            elif mutation == "deferrable_fk":
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes ALTER CONSTRAINT d3_native_scopes_job_fk "
                                     "DEFERRABLE INITIALLY DEFERRED")
            elif mutation == "wrong_pk_order":
                conn.exec_driver_sql("ALTER TABLE d3_native_embeddings DROP CONSTRAINT d3_native_embeddings_pk")
                conn.exec_driver_sql("ALTER TABLE d3_native_embeddings ADD CONSTRAINT d3_native_embeddings_pk "
                                     "PRIMARY KEY (job,app,project,id)")
            else:
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes DROP CONSTRAINT d3_native_scopes_job_fk")
                conn.exec_driver_sql("DROP INDEX d3_jobs_native_scope_idx")
                conn.exec_driver_sql("CREATE UNIQUE INDEX d3_jobs_native_scope_idx ON d3_jobs (project,id,app)")
                conn.exec_driver_sql("ALTER TABLE d3_native_scopes ADD CONSTRAINT d3_native_scopes_job_fk "
                                     "FOREIGN KEY (project,app,job) REFERENCES d3_jobs (project,app,id)")

        before = inspect(scoped).get_table_names()
        statements = []
        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement.strip().upper())
        event.listen(SQLAlchemyEngine, "before_cursor_execute", record)
        try:
            with pytest.raises(ValueError, match="definition drift"):
                native.preflight()
            with pytest.raises(ValueError, match="definition drift"):
                DiscoveryService(config, migrate=True, provision_native_scoped=True)
        finally:
            event.remove(SQLAlchemyEngine, "before_cursor_execute", record)
        assert statements
        assert not any(sql.startswith(("CREATE ", "ALTER ", "DROP ", "INSERT ", "UPDATE ", "DELETE "))
                       for sql in statements)
        assert inspect(scoped).get_table_names() == before
        with scoped.connect() as conn:
            assert conn.execute(text("SELECT version FROM diamond_schema WHERE component=:c"),
                                {"c": NativeScopedSchema.COMPONENT}).scalar_one() == NativeScopedSchema.VERSION
    finally:
        if scoped is not None:
            scoped.dispose()
        with owner.begin() as conn:
            quoted = conn.dialect.identifier_preparer.quote_identifier(schema_name)
            conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {quoted} CASCADE")
        owner.dispose()

