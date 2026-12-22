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
    _SCOPE_KEYS = ("project", "app", "job")
    _PROFILE_KEYS = _SCOPE_KEYS + ("dimensions", "profile_digest")
    _CHUNK_KEYS = _SCOPE_KEYS + ("id",)
    _SCOPE_COLUMNS = {"project": ("varchar", 124), "app": ("varchar", 84),
                      "job": ("varchar", 68), "dimensions": ("int4", -1),
                      "profile_digest": ("varchar", 68)}
    _EMBEDDING_COLUMNS = {**_SCOPE_COLUMNS, "id": ("varchar", 104), "embedding": ("vector", -1)}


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
        major = int(conn.execute(text(
            "SELECT pg_catalog.current_setting('server_version_num')"
        )).scalar_one()) // 10000
        if major != 16:
            raise ValueError("Scoped native vector schema validation is qualified for PostgreSQL 16 only")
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

    def _check(self, conn, app_schema, extension_schema, *, allow_missing):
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
        self._validate_tables(conn, app_schema, extension_schema)
        return current

    @staticmethod
    def _drift():
        raise ValueError("Native vector schema definition drift; operator inspection required")

    def _relation(self, conn, app_schema, name):
        row = conn.execute(text(
            "SELECT c.oid::bigint AS oid,c.relkind::text AS kind,c.relpersistence::text AS persistence "
            "FROM pg_catalog.pg_class c WHERE c.oid=pg_catalog.to_regclass(:name)"
        ), {"name": self._qualified(conn, app_schema, name)}).mappings().one_or_none()
        if row is None or row["kind"] != "r" or row["persistence"] != "p":
            self._drift()
        return row["oid"]

    @staticmethod
    def _attributes(conn, oid):
        rows = conn.execute(text(
            "SELECT a.attnum,a.attname,n.nspname AS type_schema,t.typname,a.atttypmod,"
            "a.attnotnull,a.attidentity::text,a.attgenerated::text,a.atthasdef,"
            "a.attcollation::bigint,t.typcollation::bigint "
            "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_type t ON t.oid=a.atttypid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=t.typnamespace "
            "WHERE a.attrelid=:oid AND a.attnum>0 AND NOT a.attisdropped"
        ), {"oid": oid}).mappings()
        return {row["attname"]: dict(row) for row in rows}

    def _validate_columns(self, attributes, expected, extension_schema):
        if attributes.keys() != expected.keys():
            self._drift()
        for name, (typname, typmod) in expected.items():
            col = attributes[name]
            type_schema = extension_schema if typname == "vector" else "pg_catalog"
            if not (
                (col["type_schema"], col["typname"], col["atttypmod"]) == (type_schema, typname, typmod)
                and col["attnotnull"] and not col["attidentity"] and not col["attgenerated"]
                and not col["atthasdef"] and col["attcollation"] == col["typcollation"]
            ):
                self._drift()

    def _key(self, attributes, names):
        if any(name not in attributes for name in names):
            self._drift()
        return [attributes[name]["attnum"] for name in names]

    def _validate_index(self, conn, index_oid, relation_oid, attrs, names, *, primary, name=None):
        row = conn.execute(text(
            "SELECT ic.relname,i.indrelid::bigint,i.indkey::smallint[] AS keys,"
            "i.indoption::smallint[] AS options,i.indcollation::oid[] AS collations,"
            "i.indisprimary,i.indisunique,i.indisvalid,i.indisready,i.indislive,"
            "i.indnullsnotdistinct,i.indnatts,i.indnkeyatts,am.amname,"
            "i.indpred IS NULL AND i.indexprs IS NULL AS plain,"
            "(SELECT pg_catalog.bool_and(op.opcdefault) FROM "
            "pg_catalog.unnest(i.indclass::oid[]) AS oid_list(oid) "
            "JOIN pg_catalog.pg_opclass op ON op.oid=oid_list.oid) AS default_ops "
            "FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class ic ON ic.oid=i.indexrelid "
            "JOIN pg_catalog.pg_am am ON am.oid=ic.relam WHERE i.indexrelid=:oid"
        ), {"oid": index_oid}).mappings().one_or_none()
        keys = self._key(attrs, names)
        collations = [attrs[col]["attcollation"] for col in names]
        if row is None or not (
            (name is None or row["relname"] == name)
            and row["indrelid"] == relation_oid and row["keys"] == keys
            and row["collations"] == collations and row["options"] == [0] * len(keys)
            and row["indnatts"] == row["indnkeyatts"] == len(keys)
            and row["amname"] == "btree" and row["indisprimary"] == primary
            and row["indisunique"] and row["indisvalid"] and row["indisready"] and row["indislive"]
            and not row["indnullsnotdistinct"] and row["plain"] and row["default_ops"]
        ):
            self._drift()

    @staticmethod
    def _constraints(conn, oid):
        rows = conn.execute(text(
            "SELECT conname,contype::text,convalidated,condeferrable,condeferred,"
            "conislocal,coninhcount,conparentid::bigint,connoinherit,conkey,confkey,"
            "confrelid::bigint,conindid::bigint,confupdtype::text,confdeltype::text,confmatchtype::text,"
            "pg_catalog.pg_get_expr(conbin,conrelid,false) AS check_expr "
            "FROM pg_catalog.pg_constraint WHERE conrelid=:oid"
        ), {"oid": oid}).mappings()
        return {row["conname"]: dict(row) for row in rows}

    def _validate_tables(self, conn, app_schema, extension_schema):
        names = (self.SCOPES, self.EMBEDDINGS, "d3_jobs", "d3_chunks")
        relations = {name: self._relation(conn, app_schema, name) for name in names}
        attrs = {name: self._attributes(conn, oid) for name, oid in relations.items()}
        self._validate_columns(attrs[self.SCOPES], self._SCOPE_COLUMNS, extension_schema)
        self._validate_columns(attrs[self.EMBEDDINGS], self._EMBEDDING_COLUMNS, extension_schema)

        # PostgreSQL 16 deparses CHECK expressions canonically. A savepoint
        # restores the caller's search path even on rollback; with only
        # pg_catalog visible, extension functions are deterministically qualified.
        with conn.begin_nested() as stable_path:
            conn.execute(text("SELECT pg_catalog.set_config('search_path','pg_catalog',true)"))
            qualifier = conn.execute(text("SELECT pg_catalog.quote_ident(:schema)"),
                                      {"schema": extension_schema}).scalar_one()
            prefix = "" if extension_schema == "pg_catalog" else qualifier + "."
            sets = {name: self._constraints(conn, relations[name]) for name in self._CONSTRAINTS}
            stable_path.rollback()

        checks = {
            "d3_native_scopes_dimensions_ck": "((dimensions >= 1) AND (dimensions <= 2000))",
            "d3_native_scopes_profile_ck": "((profile_digest)::text ~ '^[0-9a-f]{64}$'::text)",
            "d3_native_embeddings_dimensions_ck":
                f"(((dimensions >= 1) AND (dimensions <= 2000)) AND ({prefix}vector_dims(embedding) = dimensions))",
            "d3_native_embeddings_nonzero_ck":
                f"({prefix}vector_norm(embedding) > (0)::double precision)",
        }
        keys = {
            "d3_native_scopes_pk": self._SCOPE_KEYS,
            "d3_native_scopes_profile_key": self._PROFILE_KEYS,
            "d3_native_embeddings_pk": self._CHUNK_KEYS,
        }
        foreign_keys = {
            "d3_native_scopes_job_fk": (self._SCOPE_KEYS, "d3_jobs", ("project", "app", "id"), False, self.JOBS_INDEX),
            "d3_native_embeddings_scope_fk": (self._PROFILE_KEYS, self.SCOPES, self._PROFILE_KEYS,
                                               False, "d3_native_scopes_profile_key"),
            "d3_native_embeddings_chunk_fk": (self._CHUNK_KEYS, "d3_chunks", self._CHUNK_KEYS, True, None),
        }

        for table, required in self._CONSTRAINTS.items():
            observed = sets[table]
            if observed.keys() != required.keys():
                self._drift()
            for name, kind in required.items():
                constraint = observed[name]
                if not (constraint["contype"] == kind and constraint["convalidated"]
                        and not constraint["condeferrable"] and not constraint["condeferred"]
                        and constraint["conislocal"] and not constraint["coninhcount"]
                        and not constraint["conparentid"]):
                    self._drift()
                if kind == "c":
                    if constraint["connoinherit"] or constraint["check_expr"] != checks[name]:
                        self._drift()
                elif kind in {"p", "u"}:
                    if constraint["conkey"] != self._key(attrs[table], keys[name]):
                        self._drift()
                    self._validate_index(conn, constraint["conindid"], relations[table], attrs[table],
                                         keys[name], primary=kind == "p", name=name)
                else:
                    local, target, remote, primary, index_name = foreign_keys[name]
                    if not (
                        constraint["conkey"] == self._key(attrs[table], local)
                        and constraint["confrelid"] == relations[target]
                        and constraint["confkey"] == self._key(attrs[target], remote)
                        and (constraint["confupdtype"], constraint["confdeltype"], constraint["confmatchtype"])
                            == ("a", "a", "s")
                    ):
                        self._drift()
                    self._validate_index(conn, constraint["conindid"], relations[target], attrs[target],
                                         remote, primary=primary, name=index_name)

    def preflight(self, *, allow_missing=False):
        """Read-only validation; unknown or partial schema never triggers DDL."""
        with self.engine.connect() as conn:
            app_schema, extension_schema = self._binding(conn)
            return self._check(conn, app_schema, extension_schema, allow_missing=allow_missing)

    def provision(self):
        """One transactional, idempotent operator migration of empty static tables."""
        with self.engine.begin() as conn:
            app_schema, extension_schema = self._binding(conn)
            conn.execute(text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:scope,0))"),
                         {"scope": f"originspan:native_vectors:{app_schema}"})
            current = self._check(conn, app_schema, extension_schema, allow_missing=True)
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
            self._validate_tables(conn, app_schema, extension_schema)
            version_table = self._qualified(conn, app_schema, "diamond_schema")
            conn.execute(text(f"INSERT INTO {version_table} (component,version) VALUES (:component,:version)"),
                         {"component": self.COMPONENT, "version": self.VERSION})
            return self.VERSION

