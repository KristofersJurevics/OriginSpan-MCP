# Scoped native vector schema (operator preparation only)

This is an **opt-in schema preparation step**, not a new retrieval backend or
an enterprise production certification. Current SQLite, PostgreSQL lexical
search, and existing per-snapshot HNSW retrieval behavior are unchanged.
No existing native tables or evidence are dropped, copied or backfilled.

## Provision on an isolated approved database

1. Stop API/worker processes and validate an operator-owned backup on a
   separate database. This migration creates a unique job-scope index, which
   can briefly lock writes. Never experiment on a production catalog.
2. The database owner provisions the pgvector extension. Use a trusted
   application schema and extension schema; remove CREATE privileges on
   writable shared schemas from runtime roles and set a trusted search path.
3. Use a schema-owning migration role with the approved metadata database URL.
   Execute `originspan migrate --native-scoped`. The command reports
   `native_vector_schema: 1` after provisioning. Repeating it is idempotent.
   The command does not install the extension or switch any runtime backend.

Native schema validation is qualified for PostgreSQL 16 (verified 16.16);
other majors are rejected until their catalog/deparser behavior is tested.
Preflight checks the actual native relations, column types and nullability,
ordered keys and referenced relations, validated foreign/check constraints,
and backing index definitions. CHECK expressions are compared against the
code-owned PostgreSQL 16 deparse under a transaction-local controlled search
path. Definition drift is rejected without automatic repair. This validates
the native schema and its referenced keys, not every legacy catalog table or
a compromised schema-owning administrator.

The native component is versioned separately in `diamond_schema`. Missing
pgvector, split catalog search paths, unknown schema versions, and unversioned
or incomplete native tables are rejected rather than automatically repaired.
The new static tables and component marker are created transactionally.

A scope binds project, application and job to a 1–2000 dimension count and
64-character SHA-256 profile digest. The job FK enforces scope; the vector FK
enforces scope, dimensions, profile and evidence chunk identity. Nonzero vector
and dimension checks guard cosine-compatible data. Runtime DML and retrieval
are intentionally not exposed yet; the existing HNSW mode still requires
DDL privileges. A separate qualified implementation must move vector writes
inside fenced task transactions, use scope-first exact cosine ranking, enforce
profile consistency, and pass no-CREATE runtime and isolation tests. Historical
backfill, rollback of data written after a future cutover, and HNSW scale
qualification remain open. Do not grant new privileges or advertise this
preparation as an operational least-privilege vector backend.

## Internal DML preparation

The internal scoped vector component uses fenced catalog transactions, reads
only the already-written vector metadata of the exact evidence chunk IDs,
validates finite nonzero float32 vectors and immutable admitted model profile,
and writes static composite-key rows. Finalization checks scoped presence and
vector equality; queries materialize the scope before exact cosine ranking.
This component is deliberately **not connected to the CLI/API/worker runtime**
yet. Internal admission and queue selection now distinguish legacy and scoped job
markers. The existing pipeline cannot claim, reclaim, finalize or publish a scoped
job; explicit cancellation remains supported. Unknown future markers are not
consumed. This is not an upgrade barrier for older installed worker versions:
stop older workers before any future scoped-runtime cutover. Scoped worker
routing, atomic pipeline integration, backend labels,
historical snapshot migration, and end-to-end worker qualification are separate
gates. No existing runtime configuration selects this component.
