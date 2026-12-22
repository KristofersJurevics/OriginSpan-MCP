import hashlib
import importlib.util
import io
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

path = Path(__file__).resolve().parents[1] / "scripts" / "resolved_release_inventory.py"
spec = importlib.util.spec_from_file_location("resolved_release_inventory", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
DIGEST = hashlib.sha256(b"fixture").hexdigest()


def fixture():
    def entry(name, url, requested, direct):
        return {"metadata": {"name": name, "version": "0.5.2rc2" if requested else "1.2.3"},
                "download_info": {"url": url, "archive_info": {"hashes": {"sha256": DIGEST}}},
                "requested": requested, "is_direct": direct, "is_yanked": False}
    return {"version": "1", "install": [
        entry("originspan_mcp", "file:///private/build/fixture.whl", True, True),
        entry("Fixture_Dep", "https://files.pythonhosted.org/packages/fixture.whl", False, False),
    ]}


def test_inventory_keeps_hashes_and_normalizes_identity_without_urls():
    result = module.report_entries(fixture(), DIGEST)
    assert result["originspan-mcp"]["archive_sha256"] == DIGEST
    assert result["fixture-dep"]["origin"] == "public_pypi_wheel"
    assert "private" not in repr(result)
    assert "pythonhosted" not in repr(result)


@pytest.mark.parametrize("corruption", ["yanked", "duplicate", "origin", "hash", "candidate"])
def test_inventory_rejects_unverified_artifacts(corruption):
    data = fixture()
    dep = data["install"][1]
    if corruption == "yanked":
        dep["is_yanked"] = True
    elif corruption == "duplicate":
        data["install"].append(dep)
    elif corruption == "origin":
        dep["download_info"]["url"] = "https://user:secret@files.pythonhosted.org/packages/x.whl"
    elif corruption == "hash":
        dep["download_info"]["archive_info"]["hashes"] = {}
    else:
        data["install"][0]["download_info"]["archive_info"]["hashes"]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        module.report_entries(data, DIGEST)


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(json.dumps(data).encode())
        self.url = url

    def geturl(self):
        return self.url


def test_registry_existing_version_blocks_release():
    def open_(request, timeout):
        assert request.full_url.endswith("/0.5.2rc2/json")
        return Response({"info": {"name": "originspan-mcp", "version": "0.5.2rc2"}}, request.full_url)
    assert module.version_status("0.5.2rc2", opener=open_) == "ALREADY_PUBLISHED"


def test_registry_new_version_only_after_project_confirmation():
    def open_(request, timeout):
        if request.full_url.endswith("/0.5.2rc3/json"):
            raise HTTPError(request.full_url, 404, "not found", {}, None)
        return Response({"info": {"name": "originspan-mcp"}, "releases": {"0.5.2rc2": []}}, request.full_url)
    assert module.version_status("0.5.2rc3", opener=open_) == "NOT_LISTED_AT_CHECK_TIME"


def test_registry_unconfirmed_missing_version_fails_closed():
    def open_(request, timeout):
        raise HTTPError(request.full_url, 404, "not found", {}, None)
    with pytest.raises(ValueError, match="unverified"):
        module.version_status("0.5.2rc3", opener=open_)

def test_license_evidence_uses_only_installed_notice_hashes(tmp_path):
    from email.message import Message
    metadata = Message()
    metadata["License-Expression"] = "MIT"
    metadata["Classifier"] = "License :: OSI Approved :: MIT License"
    relative = Path("fixture-1.2.3.dist-info/licenses/LICENSE")
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_bytes(b"notice fixture")
    class Distribution:
        files = [relative]
        def locate_file(self, member):
            return tmp_path / member
    dist = Distribution()
    dist.metadata = metadata
    evidence = module.license_evidence(dist, tmp_path.resolve())
    assert evidence["declared_expression"] == "MIT"
    assert evidence["metadata_or_notice_missing"] is False
    assert evidence["license_review_required"] is True
    assert evidence["notice_files"] == [{"name": "licenses/LICENSE",
        "sha256": hashlib.sha256(b"notice fixture").hexdigest()}]
    assert "notice fixture" not in repr(evidence)

def test_pinned_bootstrap_evidence_matches_local_exact_wheel_and_remains_scanned():
    report = {"version": "1", "install": [{
        "metadata": {"name": "pip", "version": "26.3.1"},
        "download_info": {"url": "file:///temporary/pip-26.3.1-py3-none-any.whl",
                          "archive_info": {"hashes": {"sha256": DIGEST}}},
        "requested": True, "is_direct": False, "is_yanked": False,
    }]}
    result = module.bootstrap_entry(report, DIGEST, "26.3.1")
    assert result["toolchain_bootstrap"] is True
    assert result["origin"] == "public_pypi_wheel"
    assert result["archive_sha256"] == DIGEST
    assert "temporary" not in repr(result)
    with pytest.raises(ValueError, match="not verified"):
        module.bootstrap_entry(report, "0" * 64, "26.3.1")
    with pytest.raises(ValueError, match="not verified"):
        module.bootstrap_entry(report, DIGEST, "25.0.1")
