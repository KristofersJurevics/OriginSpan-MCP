"""Lease-fenced static pgvector operations for explicit scoped-exact mode.

The caller must authorize project/application at the service boundary and
use actual catalog transactions. This module creates no schema objects.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct

from sqlalchemy import text

from .catalog import LeaseLost
from .native_schema import NativeScopedSchema
from .queue_backend import SCOPED_QUEUE


BACKEND = SCOPED_QUEUE
MAX_DIMENSIONS = 2000
MAX_BATCH = 512
MAX_RESULTS = 150


def profile_digest(profile):
    if profile is None:
        return None
    if not isinstance(profile, dict) or not profile:
        raise ValueError("Native vector model profile must be a nonempty JSON object")
    try:
        value = json.dumps(profile, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Native vector model profile is not canonical JSON") from None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def vector_values(vector):
    """Validate and normalize to the single-precision values stored by pgvector."""
    if not isinstance(vector, (list, tuple)) or not 1 <= len(vector) <= MAX_DIMENSIONS:
        raise ValueError("Native embedding dimensions are outside the supported range")
    values = []
    for item in vector:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError("Native embedding must contain finite numeric values")
        try:
            number = struct.unpack("!f", struct.pack("!f", float(item)))[0]
        except (OverflowError, struct.error, ValueError):
            raise ValueError("Native embedding must contain finite float32 values") from None
        if not math.isfinite(number):
            raise ValueError("Native embedding must contain finite float32 values")
        values.append(number)
    if not any(values):
        raise ValueError("Native cosine embedding must be nonzero at float32 precision")
    return values


def job_metadata(profile):
    """Attach at admission only when the explicitly selected backend is scoped."""
    return {"native_backend": BACKEND, "native_profile_digest": profile_digest(profile)}


class ScopedNativeVectors:
    def __init__(self, engine):
        self.engine = engine
        schema = NativeScopedSchema(engine)
        with engine.connect() as conn:
            app, extension = schema._binding(conn)
            schema._check(conn, app, extension, allow_missing=False)
        self.app_schema = app
        quote = engine.dialect.identifier_preparer.quote_identifier
        qualified = lambda name: quote(app) + "." + quote(name)
        self.jobs = qualified("d3_jobs")
        self.tasks = qualified("d3_tasks")
        self.chunks = qualified("d3_chunks")
        self.versions = qualified("diamond_schema")
        self.scopes = qualified(schema.SCOPES)
        self.embeddings = qualified(schema.EMBEDDINGS)
        self.vector_type = quote(extension) + "." + quote("vector")
        self.distance = "OPERATOR(" + quote(extension) + ".<=>)"
        self.equal = "OPERATOR(" + quote(extension) + ".=)"
        self.extension_schema = extension

    def _binding(self, conn, *, read_timeout=False):
        if conn.engine is not self.engine:
            raise ValueError("Native vector transaction belongs to a different database engine")
        # Catalog fencing uses unqualified relations; require the exact same
        # trusted app binding before any writes in that transaction.
        condition = (
            "pg_catalog.current_schema()=:schema "
            "AND pg_catalog.to_regclass('d3_jobs')=pg_catalog.to_regclass(:jobs) "
            "AND pg_catalog.to_regclass('d3_tasks')=pg_catalog.to_regclass(:tasks) "
            "AND pg_catalog.to_regclass('d3_chunks')=pg_catalog.to_regclass(:chunks) "
            "AND pg_catalog.to_regclass('diamond_schema')=pg_catalog.to_regclass(:versions) "
            "AND EXISTS (SELECT 1 FROM pg_catalog.pg_extension e "
            "JOIN pg_catalog.pg_namespace n ON n.oid=e.extnamespace "
            "WHERE e.extname='vector' AND n.nspname=:extension)"
        )
        params = {"schema": self.app_schema, "jobs": self.jobs, "tasks": self.tasks,
                  "chunks": self.chunks, "versions": self.versions, "extension": self.extension_schema}
        if read_timeout:
            # Only the read path combines binding and transaction-local timeout.
            # Materialize the identical binding condition; CASE never sets the
            # timeout on a false/NULL guard. No application table is read here.
            matches = conn.execute(text(
                "WITH binding AS MATERIALIZED (SELECT " + condition + " AS matches) "
                "SELECT matches, CASE WHEN matches THEN "
                "pg_catalog.set_config(\'statement_timeout\',\'10000\',true) END FROM binding"
            ), params).one()[0]
        else:
            matches = conn.execute(text("SELECT " + condition), params).scalar_one()
        if not matches:
            raise ValueError("Native vector transaction catalog binding changed")

    @staticmethod
    def _scope(project, app, job):
        return {"project": project, "app": app, "job": job}

    def _job(self, conn, scope, profile, *, published):
        row = conn.execute(text(
            f"SELECT payload,state FROM {self.jobs} WHERE project=:project AND app=:app AND id=:job"
        ), scope).mappings().one_or_none()
        if row is None:
            raise ValueError("Native vector job is outside its authorized scope")
        payload = json.loads(row["payload"])
        if payload.get("native_backend") != BACKEND:
            raise ValueError("Analysis requires explicit scoped-native migration or reanalysis")
        digest = profile_digest(profile)
        if (payload.get("native_profile_digest") != digest
                or profile_digest(payload.get("neural_profile")) != digest
                or "native_profile_digest" not in payload or "neural_profile" not in payload):
            raise ValueError("Native vector model profile differs from the admitted analysis")
        if published and row["state"] not in {"COMPLETED", "PARTIAL"}:
            raise ValueError("Native vector analysis is not published")
        if not published and row["state"] != "RUNNING":
            raise LeaseLost("Native vector analysis is no longer running")
        return digest

    def _task(self, catalog, conn, task, profile, kind):
        if catalog.engine is not self.engine or not conn.in_transaction():
            raise ValueError("Native vector writes require an active matching catalog transaction")
        self._binding(conn)
        catalog.fence(conn, task)
        # The ordinary fence verifies token, lease and cancellation. Bind its
        # authorized task row to all scope fields and the expected task kind.
        actual = conn.execute(text(
            f"SELECT project,app,job,kind FROM {self.tasks} WHERE id=:id"
        ), {"id": task["id"]}).one_or_none()
        if actual != (task["project"], task["app"], task["job"], kind):
            raise LeaseLost("Native vector task lease does not bind the requested scope and kind")
        scope = self._scope(task["project"], task["app"], task["job"])
        digest = self._job(conn, scope, profile, published=False)
        return scope, digest

    def _scope_row(self, conn, scope):
        return conn.execute(text(
            f"SELECT dimensions,profile_digest FROM {self.scopes} "
            "WHERE project=:project AND app=:app AND job=:job"
        ), scope).one_or_none()

    def validate_inventory(self, catalog, conn, task, profile):
        self._task(catalog, conn, task, profile, "inventory")

    def validate_extraction(self, catalog, conn, task, profile):
        self._task(catalog, conn, task, profile, "extract")

    def write_batch(self, catalog, conn, task, profile, ids):
        """Store the already-written chunk vectors using the same fenced transaction.

        IDs correspond to chunks written by the caller; vector values are read
        from the scoped catalog, so the static vector cannot diverge from the
        source value. The caller commits or rolls back the entire extraction.
        """
        scope, digest = self._task(catalog, conn, task, profile, "extract")
        if (not isinstance(ids, (list, tuple)) or len(ids) > MAX_BATCH
                or any(not isinstance(i, str) or not i or len(i) > 100 for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Invalid native embedding batch identifiers")
        if not ids:
            return 0
        if digest is None:
            raise ValueError("Native vector chunks require an admitted model profile")
        chunks = dict(conn.execute(text(
            f"SELECT id,vector FROM {self.chunks} WHERE project=:project AND app=:app AND job=:job "
            "AND id=ANY(CAST(:ids AS text[]))"
        ), {**scope, "ids": list(ids)}).all())
        if set(chunks) != set(ids) or any(value is None for value in chunks.values()):
            raise ValueError("Native vector batch does not match scoped evidence chunks")
        values = []
        for id_ in sorted(ids):
            try:
                vector = json.loads(chunks[id_])
            except (TypeError, ValueError):
                raise ValueError("Malformed scoped evidence vector") from None
            values.append((id_, vector_values(vector)))
        dimensions = len(values[0][1])
        if any(len(vector) != dimensions for _, vector in values):
            raise ValueError("Native embedding batch mixes vector dimensions")
        binding = {**scope, "dimensions": dimensions, "digest": digest}
        conn.execute(text(
            f"INSERT INTO {self.scopes} (project,app,job,dimensions,profile_digest) "
            "VALUES (:project,:app,:job,:dimensions,:digest) ON CONFLICT (project,app,job) DO NOTHING"
        ), binding)
        if self._scope_row(conn, scope) != (dimensions, digest):
            raise ValueError("Native embedding dimension or profile differs from the existing analysis scope")
        conn.execute(text(
            f"INSERT INTO {self.embeddings} (project,app,job,id,dimensions,profile_digest,embedding) "
            f"VALUES (:project,:app,:job,:id,:dimensions,:digest,CAST(:embedding AS {self.vector_type})) "
            "ON CONFLICT (project,app,job,id) DO UPDATE SET embedding=EXCLUDED.embedding"
        ), [{**binding, "id": id_, "embedding": json.dumps(vector)} for id_, vector in values])
        return len(values)

    def validate_finalization(self, catalog, conn, task, profile):
        scope, digest = self._task(catalog, conn, task, profile, "finalize")
        row = self._scope_row(conn, scope)
        if row is not None and row[1] != digest:
            raise ValueError("Native embedding scope model profile mismatch")
        # Compare pairwise presence and actual single-precision values, not
        # merely counts. FKs already guarantee every vector names a real chunk.
        mismatch = conn.execute(text(
            f"SELECT EXISTS (SELECT 1 FROM {self.chunks} c LEFT JOIN {self.embeddings} v "
            "ON v.project=c.project AND v.app=c.app AND v.job=c.job AND v.id=c.id "
            "WHERE c.project=:project AND c.app=:app AND c.job=:job AND CASE "
            "WHEN c.vector IS NULL OR v.id IS NULL THEN ((c.vector IS NULL) <> (v.id IS NULL)) "
            f"ELSE NOT (v.embedding {self.equal} CAST(c.vector AS {self.vector_type})) END)"
        ), scope).scalar_one()
        if mismatch:
            raise ValueError("Native vector snapshot is incomplete or differs from catalog evidence")

    def vectors(self, project, app, job, profile, query, limit=MAX_RESULTS):
        """Internal scope-first exact cosine rank. Caller must authorize scope."""
        if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
            raise ValueError("Native vector result limit is outside the supported range")
        values = vector_values(query)
        scope = self._scope(project, app, job)
        with self.engine.connect() as conn:
            self._binding(conn, read_timeout=True)
            digest = self._job(conn, scope, profile, published=True)
            if digest is None:
                raise ValueError("Native semantic query requires an admitted model profile")
            row = self._scope_row(conn, scope)
            if row is None:
                has_vectors = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM {self.chunks} "
                    "WHERE project=:project AND app=:app AND job=:job AND vector IS NOT NULL)"
                ), scope).scalar_one()
                if has_vectors:
                    raise ValueError("Analysis requires explicit scoped-native migration or reanalysis")
                return []
            if row != (len(values), digest):
                raise ValueError("Native query dimension or model profile differs from the analysis scope")
            # Materialization precludes whole-table ANN candidate selection.
            # The scoped primary key supports the first filter before ranking.
            return list(conn.execute(text(
                f"WITH scoped AS MATERIALIZED (SELECT id,embedding FROM {self.embeddings} "
                "WHERE project=:project AND app=:app AND job=:job) "
                f"SELECT id FROM scoped ORDER BY embedding {self.distance} CAST(:query AS {self.vector_type}),id LIMIT :limit"
            ), {**scope, "query": json.dumps(values), "limit": limit}).scalars())
