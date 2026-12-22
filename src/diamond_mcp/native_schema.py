"""Operator-only schema for the future scoped native vector backend.

This module has no retrieval or worker-write entry points. Existing HNSW
tables and behavior are unchanged; provision only via explicit migration.
"""
from __future__ import annotations

from sqlalchemy import inspect, text


class NativeScopedSchema:
    COMPONENT = "native_vectors"
    VERSION = 1
    SCOPES = "d3_native_scopes"
    EMBEDDINGS = "d3_native_embeddings"
    JOBS_INDEX = "d3_jobs_native_scope_idx"

    _CONSTRAINTS = {
        SCOPES: {
            "d3_native_scopes_pk": "p",
            "d3_native_scopes_profile_key": "u",
            "d3_native_scopes_job_fk": "f",
            "d3_native_scopes_dimensions_ck": "c",
            "d3_native_scopes_profile_ck": "c",
        },
        EMBEDDINGS: {
            "d3_native_embeddings_pk": "p",
            "d3_native_embeddings_scope_fk": "f",
            "d3_native_embeddings_chunk_fk": "f",
            "d3_native_embeddings_dimensions_ck": "c",
            "d3_native_embeddings_nonzero_ck": "c",
        },
    }
    _COLUMNS = {
        SCOPES: {"project", "app", "job", "dimensions", "profile_digest"},
        EMBEDDINGS: {"project", "app", "job", "id", "dimensions", "profile_digest", "embedding"},
    }

    def __init__(self, engine):
        self.engine = engine
        if engine.dialect.name != "postgresql":
            raise ValueError("Scoped native vector provisioning requires PostgreSQL with pgvector")

    @staticmethod
    def _qualified(conn, schema, name):
        quote = conn.dialect.identifier_preparer.quote_identifier
        return quote(schema) + "." + quote(name)

    @staticmethod
    def _binding(conn):
        app_schema = conn.execute(text("SELECT pg_catalog.current_schema()")).scalar_one()
        extension_schema = conn.execute(text(
            "SELECT n.nspname FROM pg_catalog.pg_extension e "
            "JOIN pg_catalog.pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector'"
        )).scalar_one_or_none()
        if not app_schema or not extension_schema:
            raise ValueError("Provision pgvector in an operator-controlled schema before native vector migration")
        # Reject split/shadowed discovery catalogs. The existing unqualified
        # catalog/store SQL must resolve to the same app schema we provision.
        for name in ("diamond_schema", "d3_jobs", "d3_chunks"):
            actual = conn.execute(text(
                "SELECT n.nspname FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
                "WHERE c.oid=pg_catalog.to_regclass(:name)"
            ), {"name": name}).scalar_one_or_none()
            if actual is not None and actual != app_schema:
                raise ValueError("Discovery catalog search path does not resolve to the current application schema")
        return app_schema, extension_schema

    def _check(self, conn, app_schema, *, allow_missing):
        inspector = inspect(conn)
        current = None
        if inspector.has_table("diamond_schema", schema=app_schema):
            version_table = self._qualified(conn, app_schema, "diamond_schema")
            current = conn.execute(text(
                f"SELECT version FROM {version_table} WHERE component=:component"
            ), {"component": self.COMPONENT}).scalar_one_or_none()
        present = {name: inspector.has_table(name, schema=app_schema) for name in self._CONSTRAINTS}
        if current is None:
            existing_index = conn.execute(text("SELECT pg_catalog.to_regclass(:name)"), {
                "name": self._qualified(conn, app_schema, self.JOBS_INDEX),
            }).scalar_one_or_none()
            if any(present.values()) or existing_index is not None:
                raise ValueError("Unversioned native vector schema; inspect operator migration state")
            if not allow_missing:
                raise ValueError("Scoped native vector schema is not provisioned")
            return None
        if current != self.VERSION:
            raise ValueError("Unsupported native vector schema version; database was left unchanged")
        if not all(present.values()):
            raise ValueError("Native vector schema is incomplete; inspect operator migration state")
        self._validate_tables(conn, app_schema)
        return current

    def _validate_tables(self, conn, app_schema):
        for name, required in self._CONSTRAINTS.items():
            qualified = self._qualified(conn, app_schema, name)
            observed_columns = set(conn.execute(text(
                "SELECT attname FROM pg_catalog.pg_attribute WHERE attrelid=pg_catalog.to_regclass(:name) "
                "AND attnum>0 AND NOT attisdropped"
            ), {"name": qualified}).scalars())
            observed_constraints = dict(conn.execute(text(
                "SELECT conname,contype::text FROM pg_catalog.pg_constraint "
                "WHERE conrelid=pg_catalog.to_regclass(:name) AND convalidated"
            ), {"name": qualified}).all())
            if observed_columns != self._COLUMNS[name] or any(
                observed_constraints.get(key) != value for key, value in required.items()
            ):
                raise ValueError("Native vector schema constraints or columns are incomplete")

    def preflight(self, *, allow_missing=False):
        """Read-only validation; unknown or partial schema never triggers DDL."""
        with self.engine.connect() as conn:
            app_schema, _ = self._binding(conn)
            return self._check(conn, app_schema, allow_missing=allow_missing)

    def provision(self):
        """One transactional, idempotent operator migration of empty static tables."""
        with self.engine.begin() as conn:
            app_schema, extension_schema = self._binding(conn)
            conn.execute(text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:scope,0))"),
                         {"scope": f"originspan:native_vectors:{app_schema}"})
            current = self._check(conn, app_schema, allow_missing=True)
            if current == self.VERSION:
                return current
            inspector = inspect(conn)
            if not all(inspector.has_table(name, schema=app_schema)
                       for name in ("diamond_schema", "d3_jobs", "d3_chunks")):
                raise ValueError("Migrate the discovery catalog before native vector provisioning")

            jobs = self._qualified(conn, app_schema, "d3_jobs")
            chunks = self._qualified(conn, app_schema, "d3_chunks")
            scopes = self._qualified(conn, app_schema, self.SCOPES)
            embeddings = self._qualified(conn, app_schema, self.EMBEDDINGS)
            vector = self._qualified(conn, extension_schema, "vector")
            dims = self._qualified(conn, extension_schema, "vector_dims")
            norm = self._qualified(conn, extension_schema, "vector_norm")
            # The job ID is already globally unique; this additional operator-
            # owned index lets the FK enforce exact job/project/app binding.
            conn.exec_driver_sql(f"CREATE UNIQUE INDEX {self.JOBS_INDEX} ON {jobs} (project,app,id)")
            conn.exec_driver_sql(f"""
                CREATE TABLE {scopes} (
                    project VARCHAR(120) NOT NULL, app VARCHAR(80) NOT NULL,
                    job VARCHAR(64) NOT NULL, dimensions INTEGER NOT NULL,
                    profile_digest VARCHAR(64) NOT NULL,
                    CONSTRAINT d3_native_scopes_pk PRIMARY KEY (project,app,job),
                    CONSTRAINT d3_native_scopes_profile_key UNIQUE
                        (project,app,job,dimensions,profile_digest),
                    CONSTRAINT d3_native_scopes_job_fk FOREIGN KEY
                        (project,app,job) REFERENCES {jobs} (project,app,id),
                    CONSTRAINT d3_native_scopes_dimensions_ck CHECK (dimensions BETWEEN 1 AND 2000),
                    CONSTRAINT d3_native_scopes_profile_ck CHECK (profile_digest ~ '^[0-9a-f]{{64}}$')
                )
            """)
            conn.exec_driver_sql(f"""
                CREATE TABLE {embeddings} (
                    project VARCHAR(120) NOT NULL, app VARCHAR(80) NOT NULL,
                    job VARCHAR(64) NOT NULL, id VARCHAR(100) NOT NULL,
                    dimensions INTEGER NOT NULL, profile_digest VARCHAR(64) NOT NULL,
                    embedding {vector} NOT NULL,
                    CONSTRAINT d3_native_embeddings_pk PRIMARY KEY (project,app,job,id),
                    CONSTRAINT d3_native_embeddings_scope_fk FOREIGN KEY
                        (project,app,job,dimensions,profile_digest) REFERENCES {scopes}
                        (project,app,job,dimensions,profile_digest),
                    CONSTRAINT d3_native_embeddings_chunk_fk FOREIGN KEY
                        (project,app,job,id) REFERENCES {chunks} (project,app,job,id),
                    CONSTRAINT d3_native_embeddings_dimensions_ck CHECK
                        (dimensions BETWEEN 1 AND 2000 AND {dims}(embedding)=dimensions),
                    CONSTRAINT d3_native_embeddings_nonzero_ck CHECK ({norm}(embedding)>0)
                )
            """)
            self._validate_tables(conn, app_schema)
            version_table = self._qualified(conn, app_schema, "diamond_schema")
            conn.execute(text(f"INSERT INTO {version_table} (component,version) VALUES (:component,:version)"),
                         {"component": self.COMPONENT, "version": self.VERSION})
            return self.VERSION
