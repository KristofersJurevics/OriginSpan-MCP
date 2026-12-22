import importlib
from pathlib import Path
import pytest

def test_windows_offline_ci_exact_guard(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    check=importlib.import_module("qualify_windows_offline_ci").require_windows_dev_push
    env={"GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":"kunaldrafts25/OriginSpan-MCP",
         "GITHUB_EVENT_NAME":"push","GITHUB_REF":"refs/heads/develop/originspan-enterprise"}
    check(env,"win32",(3,13),"AMD64")
    for key,value in (("GITHUB_EVENT_NAME","workflow_dispatch"),("GITHUB_EVENT_NAME","pull_request"),
                      ("GITHUB_REF","refs/heads/main"),("GITHUB_REPOSITORY","fork/OriginSpan-MCP")):
        with pytest.raises(ValueError):
            check({**env,key:value},"win32",(3,13),"AMD64")
    for os_name,version,machine in (("linux",(3,13),"AMD64"),("win32",(3,12),"AMD64"),("win32",(3,13),"arm64")):
        with pytest.raises(ValueError):
            check(env,os_name,version,machine)
