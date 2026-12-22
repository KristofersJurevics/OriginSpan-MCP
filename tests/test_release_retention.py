"""Dry guard and exact artifact retention; no release action/network."""
import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qualify_installed_package import require_release_retention, retain_release_wheel  # noqa: E402

SHA = "a" * 40
ENV = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "kunaldrafts25/OriginSpan-MCP",
       "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
       "GITHUB_SHA": SHA, "RELEASE_SOURCE_SHA": SHA, "RELEASE_KIND": "pypi-wheel",
       "RELEASE_CONFIRMATION": "BUILD-PILOT-PRERELEASE"}

def test_manual_release_guard():
    require_release_retention(ENV, SHA, True, True)
    for key, value in (("GITHUB_EVENT_NAME","push"), ("GITHUB_REF","refs/heads/develop/originspan-enterprise"),
                       ("GITHUB_REPOSITORY","fork/OriginSpan-MCP"), ("RELEASE_SOURCE_SHA","b"*40),
                       ("RELEASE_KIND","windows-pilot"), ("RELEASE_CONFIRMATION","yes"),
                       ("GITHUB_ACTIONS","false")):
        with pytest.raises(ValueError):
            require_release_retention(dict(ENV, **{key:value}), SHA, True, True)
    for audit, unpublished in [(False, True), (True, False), (False, False)]:
        with pytest.raises(ValueError):
            require_release_retention(ENV, SHA, audit, unpublished)

def test_retains_exact_wheel_and_real_checksum_line(tmp_path):
    wheel = tmp_path / "originspan_mcp-0.5.2rc3-py3-none-any.whl"
    wheel.write_bytes(b"synthetic qualified wheel")
    destination = tmp_path / "retained"
    retain_release_wheel(wheel, destination)
    assert (destination / wheel.name).read_bytes() == wheel.read_bytes()
    assert (destination / "SHA256SUMS.txt").read_text() == f"{hashlib.sha256(wheel.read_bytes()).hexdigest()}  {wheel.name}\n"
    with pytest.raises(FileExistsError):
        retain_release_wheel(wheel, destination)
