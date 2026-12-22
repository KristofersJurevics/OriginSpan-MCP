import importlib.util
import io
import json
from pathlib import Path
import sys
from urllib.error import HTTPError

import pytest

path = Path(__file__).resolve().parents[1] / "scripts"
def load_module(name):
    spec = importlib.util.spec_from_file_location(name, path / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    return spec, module

# Load the sibling helper without putting the repository source on sys.path.
inventory_spec, inventory_module = load_module("resolved_release_inventory")
inventory_spec.loader.exec_module(inventory_module)
spec, module = load_module("audit_resolved_inventory")
previous = sys.modules.get("resolved_release_inventory")
sys.modules["resolved_release_inventory"] = inventory_module
try:
    spec.loader.exec_module(module)
finally:
    if previous is None:
        sys.modules.pop("resolved_release_inventory")
    else:
        sys.modules["resolved_release_inventory"] = previous

HASH = "a" * 64
CANDIDATE = {"name": "originspan-mcp", "version": "0.5.2rc2",
             "archive_sha256": "b" * 64, "origin": "local_candidate_wheel"}
DEP = {"name": "fixture-package", "version": "1.2.3",
       "archive_sha256": HASH, "origin": "public_pypi_wheel"}


def inventory():
    return {"schema": "originspan-resolved-python-inventory-1", "candidate": "originspan-mcp",
            "candidate_version": CANDIDATE["version"], "candidate_sha256": CANDIDATE["archive_sha256"],
            "components": [CANDIDATE.copy(), DEP.copy()]}


def release(vulnerabilities):
    return {"info": {"name": "Fixture_Package", "version": "1.2.3"},
            "urls": [{"digests": {"sha256": HASH}, "packagetype": "bdist_wheel", "yanked": False}],
            "vulnerabilities": vulnerabilities}


class Response(io.BytesIO):
    def __init__(self, payload, url):
        super().__init__(json.dumps(payload).encode())
        self.url = url

    def geturl(self):
        return self.url


def test_advisory_gate_separates_withdrawn_and_active_without_retaining_prose():
    data = release([
        {"id": "PYSEC-2026-FIXTURE", "aliases": ["CVE-2026-12345"],
         "fixed_in": ["1.2.4"], "withdrawn": None, "details": "fixture details not retained"},
        {"id": "PYSEC-2025-WITHDRAWN", "withdrawn": "2025-01-01T00:00:00Z"},
    ])
    requests = []
    def opener(req, timeout):
        requests.append(req.full_url)
        return Response(data, req.full_url)
    out = module.audit(inventory(), opener=opener)
    assert out["dependency_verdict"] == "ACTIVE_ADVISORIES"
    assert out["release_authorized"] is False
    assert requests == ["https://pypi.org/pypi/fixture-package/1.2.3/json"]
    dep = next(row for row in out["components"] if row["name"] == DEP["name"])
    assert dep["withdrawn"] == ["PYSEC-2025-WITHDRAWN"]
    assert dep["active"] == [{"id": "PYSEC-2026-FIXTURE", "aliases": ["CVE-2026-12345"], "fixed_in": ["1.2.4"]}]
    assert "details" not in repr(out)


def test_empty_active_results_are_limited_dependency_evidence():
    out = module.audit(inventory(), opener=lambda req, timeout: Response(release([]), req.full_url))
    assert out["dependency_verdict"] == "NO_KNOWN_ACTIVE_DEPENDENCY_ADVISORIES"
    assert out["release_authorized"] is False
    assert any(row["status"] == "LOCAL_CANDIDATE_NOT_PYPI_SCANNED" for row in out["components"])


@pytest.mark.parametrize("bad", ["missing", "hash", "yanked", "version", "withdrawal", "redirect", "network"])
def test_unverified_is_not_empty_or_clean(bad):
    data = release([])
    if bad == "missing":
        del data["vulnerabilities"]
    elif bad == "hash":
        data["urls"][0]["digests"]["sha256"] = "0" * 64
    elif bad == "yanked":
        data["urls"][0]["yanked"] = True
    elif bad == "version":
        data["info"]["version"] = "1.2.4"
    elif bad == "withdrawal":
        data["vulnerabilities"] = [{"id": "PYSEC-2026-MALFORMED"}]
    def opener(req, timeout):
        if bad == "network":
            raise HTTPError(req.full_url, 503, "fixture", {}, None)
        return Response(data, "https://example.invalid/data" if bad == "redirect" else req.full_url)
    out = module.audit(inventory(), opener=opener)
    assert out["dependency_verdict"] == "UNVERIFIED"
    assert any(row["status"] == "UNVERIFIED" for row in out["components"])


def test_unhashed_nonbootstrap_dependency_is_rejected_before_network():
    data = inventory()
    data["components"][1]["archive_sha256"] = None
    with pytest.raises(ValueError, match="hash"):
        module.audit(data, opener=lambda *args, **kwargs: pytest.fail("unexpected external lookup"))


def test_bootstrap_requires_version_lookup_but_does_not_claim_hash():
    component = {"name": "pip", "version": "25.0", "archive_sha256": None,
                 "origin": "venv_bootstrap_unhashed"}
    result = module.lookup(component, opener=lambda req, timeout: Response(
        {"info": {"name": "pip", "version": "25.0"}, "urls": [], "vulnerabilities": []}, req.full_url))
    assert result["status"] == "NO_KNOWN_ACTIVE_ADVISORIES"
    assert result["artifact_identity"] == "BOOTSTRAP_VERSION_ONLY_UNHASHED"
