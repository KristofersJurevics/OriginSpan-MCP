"""Internal durable worker queue identities; no runtime mode selection here."""
LEGACY_QUEUE = "legacy"
SCOPED_QUEUE = "pgvector-scoped-exact"


def validate_queue_backend(backend):
    if not isinstance(backend, str) or backend not in {LEGACY_QUEUE, SCOPED_QUEUE}:
        raise ValueError("Unknown worker queue backend")
    return backend


def require_admission_route(payload, backend):
    validate_queue_backend(backend)
    if not isinstance(payload, dict):
        raise ValueError("Analysis queue payload must be a JSON object")
    marker = payload.get("native_backend")
    expected = None if backend == LEGACY_QUEUE else SCOPED_QUEUE
    if marker != expected:
        raise ValueError("Analysis backend marker does not match its admission queue")
