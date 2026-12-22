"""No Docker or network needed for fixture guard regressions."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qualify_linux_container_ci import require_linux_dev_push, BASE, DOCKERFILE  # noqa: E402

ENV = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "kunaldrafts25/OriginSpan-MCP",
       "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/develop/originspan-enterprise"}


def test_canonical_container_guard():
    require_linux_dev_push(ENV, "linux", (3, 13), "x86_64")
    for key, value in (("GITHUB_ACTIONS", "false"), ("GITHUB_REPOSITORY", "fork/OriginSpan-MCP"),
                       ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_REF", "refs/heads/main"),
                       ("GITHUB_EVENT_NAME", "workflow_dispatch")):
        with pytest.raises(ValueError, match="canonical"):
            require_linux_dev_push(dict(ENV, **{key: value}), "linux", (3, 13), "x86_64")
    for os_name, ver, machine in (("win32", (3, 13), "amd64"), ("linux", (3, 12), "x86_64"),
                                 ("linux", (3, 13), "aarch64")):
        with pytest.raises(ValueError, match="canonical"):
            require_linux_dev_push(ENV, os_name, ver, machine)


def test_container_fixture_offline_and_nonroot():
    dockerfile = DOCKERFILE.format(base=BASE)
    assert "@sha256:" in BASE and len(BASE.split("@sha256:")[1]) == 64
    assert dockerfile.count("FROM " + BASE) == 2
    assert dockerfile.count("--no-index") == 2
    assert dockerfile.count("--require-hashes") == 2
    assert "USER 10001:10001" in dockerfile
    assert "COPY --from=install /opt/venv /opt/venv" in dockerfile
    assert "ORIGINSPAN_NEURAL_ENABLED=false" in dockerfile
