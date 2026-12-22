import importlib
from pathlib import Path
import pytest

def test_native_gate_allows_only_exact_development_push(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    guard = importlib.import_module("qualify_native_postgres_bootstrap").require_development_push
    valid = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "kunaldrafts25/OriginSpan-MCP",
             "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/develop/originspan-enterprise"}
    guard(valid, "linux")
    for key, rejected in (("GITHUB_ACTIONS", "false"), ("GITHUB_REPOSITORY", "fork/OriginSpan-MCP"),
                          ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_EVENT_NAME", "workflow_dispatch"),
                          ("GITHUB_REF", "refs/heads/main"), ("GITHUB_REF", "refs/pull/1/merge")):
        with pytest.raises(ValueError):
            guard({**valid, key: rejected}, "linux")
    with pytest.raises(ValueError):
        guard(valid, "win32")
    with pytest.raises(ValueError):
        guard({}, "linux")
