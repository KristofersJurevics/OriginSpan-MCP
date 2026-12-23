"""Bounded evidence projections at both indexing and public response boundaries.

This is best-effort credential-pattern redaction, not a data-loss-prevention
system. Approved source and operator-controlled private storage remain required.
Exact internal source locators and evidence identities are not rewritten.
"""
from __future__ import annotations

from pathlib import PurePosixPath
from .sources import redact

MAX_SEARCH_TEXT = 20_000
_TEXT = {
    "id": 100, "name": 300, "kind": 80, "file": 4096,
    "description": 6000, "declaration": 80, "extractor": 120,
    "extractor_version": 120, "source_sha256": 128, "snapshot": 128,
    "application_id": 120, "analysis_id": 120,
    "entity": 300, "declaring_entity": 300, "reference": 1000, "service": 300,
    "owner": 200, "compiler_symbol": 2000, "index_file": 4096,
    "function": 300, "role": 120,
}
_INTS = {"line", "end_line"}
_LOCATION_TEXT = {"file": 4096, "path": 4096, "uri": 4096}
_LOCATION_INTS = {"line", "end_line", "column", "end_column", "character"}


def safe_text(value, limit):
    """Redact before slicing or tokenizing; partial credential text must not escape."""
    if not isinstance(value, str):
        return None
    # Source parsers and supported metadata are already globally size-bounded.
    # Full redaction before clipping avoids leaking a suffix of a long token.
    return redact(value)[:limit]


def _typed_strings(value, count, length):
    if not isinstance(value, list):
        return None
    return [safe_text(part, length) for part in value[:count] if isinstance(part, str)]


def _relative_location(value, limit):
    if not isinstance(value, str):
        return None
    # Index-supplied absolute workstation paths/URIs are not approved source
    # locations. A normal evidence file is always a logical relative path.
    path = PurePosixPath(value)
    if not value or path.is_absolute() or "\\" in value or ":" in value or ".." in path.parts:
        return None
    return safe_text(value, limit)


def _location(value):
    if not isinstance(value, dict):
        return None
    result = {}
    for key, limit in _LOCATION_TEXT.items():
        if isinstance(value.get(key), str):
            sanitized = _relative_location(value[key], limit)
            if sanitized is not None:
                result[key] = sanitized
    for key in _LOCATION_INTS:
        if type(value.get(key)) is int and 0 <= value[key] <= 2**31 - 1:
            result[key] = value[key]
    # Common supplied LSP range shapes; never copy arbitrary metadata.
    if isinstance(value.get("range"), dict):
        coordinates = {}
        for bound in ("start", "end"):
            point = value["range"].get(bound)
            if isinstance(point, dict):
                coordinates[bound] = {k: point[k] for k in ("line", "character")
                    if type(point.get(k)) is int and 0 <= point[k] <= 2**31 - 1}
        if coordinates:
            result["range"] = coordinates
    elif isinstance(value.get("range"), list):
        raw = value["range"]
        if 1 <= len(raw) <= 4 and all(type(x) is int and 0 <= x <= 2**31 - 1 for x in raw):
            result["range"] = raw.copy()
    return result or None


def public_evidence(item):
    """Explicit metadata allowlist; no preexisting excerpt, search body, vector or unknown data."""
    data = {}
    for key, limit in _TEXT.items():
        value = item.get(key)
        if isinstance(value, str):
            data[key] = (_relative_location(value, limit) or "[unavailable location]") if key in {"file", "index_file"} else safe_text(value, limit)
    for key in _INTS:
        value = item.get(key)
        if type(value) is int and 1 <= value <= 2**31 - 1:
            data[key] = value
    # JSON schema permits an array of primitive type names.
    value = item.get("data_type")
    if isinstance(value, str):
        data["data_type"] = safe_text(value, 200)
    elif isinstance(value, list):
        data["data_type"] = _typed_strings(value, 8, 200)
    elif "data_type" in item and value is None:
        data["data_type"] = None
    if isinstance(item.get("terms"), list):
        data["terms"] = _typed_strings(item["terms"], 30, 200)
    location = _location(item.get("supplied_location"))
    if location:
        data["supplied_location"] = location
    if isinstance(item.get("file"), str) and data.get("file") != item["file"]:
        data["location_redacted"] = True
    return data


def minimize_index_evidence(item):
    """Keep routing keys exact internally while minimizing stored/indexed metadata.

    Callers must already have sanitized individual token inputs before they
    transformed them into search text. This final pass prevents raw metadata
    or unknown keys from accidentally persisting in evidence payloads.
    """
    data = public_evidence(item)
    # Internal file path/ID are used for scoped catalog joins, citation lookup
    # and checked opt-in excerpt reads. Never derive identity from a redacted
    # display label. Do not expose these raw values via the response projection.
    for key in ("id", "file", "analysis_id", "application_id"):
        if isinstance(item.get(key), str):
            data[key] = item[key]
    data.pop("location_redacted", None)
    if isinstance(item.get("search_text"), str):
        data["search_text"] = safe_text(item["search_text"], MAX_SEARCH_TEXT)
    elif isinstance(data.get("name"), str):
        data["search_text"] = " ".join([data["name"], data.get("description", "")])[:MAX_SEARCH_TEXT]
    # This one internal digest is only for preserving distinct, redacted SCIP
    # symbols at a shared location. No raw symbol is stored for this purpose.
    value = item.get("_symbol_identity")
    if isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value):
        data["_symbol_identity"] = value
    return data
