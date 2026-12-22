# Explicit scoped native vector runtime

OriginSpan retains its existing SQLite, PostgreSQL lexical and per-snapshot
HNSW behavior by default. The separate `scoped-exact` backend is opt-in. It
uses static pgvector tables and exact scope-first cosine retrieval, not HNSW.
This is not an enterprise production qualification or an ANN performance claim.

## Provision on an isolated approved database

1. Stop API/worker processes, including any older installed worker versions,
   and validate an operator-owned backup on a separate database. Older
   versions do not understand backend queue markers. This migration creates a
   unique job-scope index, which can briefly lock writes.
2. The database owner provisions the pgvector extension. Use a trusted
   application schema and extension schema; remove CREATE privileges on
   writable shared schemas from runtime roles and set a trusted search path.
3. Use a schema-owning migration role with the approved metadata database URL.
   Execute `originspan migrate --native-scoped`. The command reports
   `native_vector_schema: 1`. Repeating it is idempotent. The command does not
   install the extension, backfill snapshots or change the selected backend.
4. Provision a non-owner runtime role with USAGE on the app/extension schemas
   and the DML privileges required by the existing catalog, legacy storage,
   and static native vector tables. Do not grant schema CREATE or ownership.
   Use that role's database URL only for runtime processes.

Native schema validation is qualified for PostgreSQL 16 (verified 16.16);
other majors are rejected until their catalog/deparser behavior is tested.
Preflight checks native relations, column types and nullability, ordered keys,
referenced relations, validated constraints and backing index definitions.
CHECK expressions are compared against the code-owned PostgreSQL 16 deparse
under a transaction-local controlled search path. Definition drift is rejected
without automatic repair. This validates the native schema and its referenced
keys, not every legacy catalog table or a compromised schema-owning administrator.

## Explicit runtime configuration

Set these variables on the API and each worker that should consume scoped jobs:

```
ORIGINSPAN_PGVECTOR=true
ORIGINSPAN_PGVECTOR_MODE=scoped-exact
```

Legacy DIAMOND aliases remain supported; ORIGINSPAN names take precedence.
An invalid mode, a missing flag, SQLite, unsupported or missing native schema
rejects startup rather than provisioning it. Scoped runtime never
automatically migrates, even in local CLI mode. Explicit operator migration is
separate.

New scoped jobs record their backend and admitted model profile digest. Updated
workers claim, recover and publish only jobs assigned to their backend; an
authorized cancellation can close either. Historical legacy snapshots require
the matching legacy backend or explicit reanalysis/migration for semantic or
hybrid retrieval. No data is dropped or copied and no automatic backfill or
silent fallback occurs. Existing per-snapshot HNSW remains available in its
legacy mode and still requires DDL privileges. Do not mix old installed worker
versions with new scoped jobs.

A scope binds project, application and job to 1–2000 dimensions and a
SHA-256 profile digest. The scoped vector foreign keys enforce job, evidence
chunk, dimensions and profile identity. Workers write vectors from their
already-written evidence chunks in the same fenced extraction transaction.
Invalid, nonfinite, zero or inconsistent embeddings fail closed. Finalization
checks presence and vector equality; exhausting an invalid finalizer fails
the analysis without replacing the previously published snapshot.

Scoped semantic queries materialize only the authorized project/application/
analysis scope, then rank exactly by cosine distance with deterministic ties,
bounded results and a statement timeout. The reported backend is
`pgvector-scoped-exact`, not HNSW. The application authorizes each request;
a shared runtime credential is not tenant-specific database RLS. Capacity,
historical vector backfill, rollback of data written after cutover, and
independently qualified ANN acceleration remain separate gates.
