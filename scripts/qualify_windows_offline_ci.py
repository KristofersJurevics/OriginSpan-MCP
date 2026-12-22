"""Public dev-only Windows test of the actual offline pilot bundle, no upload."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib

from qualify_installed_package import BUILD_TOOLS, fetch_pinned_pip, pin_pip, run, extract_archive, check_wheel

ROOT=Path(__file__).resolve().parents[1]


def require_windows_dev_push(env, os_name, version, machine):
    if (env.get("GITHUB_ACTIONS")!="true" or env.get("GITHUB_REPOSITORY")!="kunaldrafts25/OriginSpan-MCP"
            or env.get("GITHUB_EVENT_NAME")!="push" or env.get("GITHUB_REF")!="refs/heads/develop/originspan-enterprise"
            or os_name!="win32" or version!=(3,13) or machine.lower() not in {"amd64","x86_64"}):
        raise ValueError("Offline installer qualification requires canonical Windows x64/Python3.13 development push")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-ci",action="store_true",required=True)
    parser.parse_args()
    require_windows_dev_push(os.environ,sys.platform,sys.version_info[:2],platform.machine())
    env={k:v for k,v in os.environ.items()
         if not k.upper().startswith(("ORIGINSPAN_","DIAMOND_","PYTHONPATH","PYTHONHOME","PIP_","UV_"))}
    env.update(PIP_NO_CACHE_DIR="1",PIP_DISABLE_PIP_VERSION_CHECK="1",
               ORIGINSPAN_ALLOW_GITHUB="false",ORIGINSPAN_NEURAL_ENABLED="false")
    with tempfile.TemporaryDirectory(prefix="originspan-offline-windows-") as directory:
        work=Path(directory)
        archive=work/"source.tar"
        run(["git","archive","--format=tar","-o",archive,"HEAD"],cwd=ROOT,env=env)
        source=work/"source"
        source.mkdir()
        extract_archive(archive,source)
        revision=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,env=env,text=True).strip()
        expected=tomllib.loads((source/"pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        venv=work/"build-env"
        run([sys.executable,"-m","venv",venv],cwd=work,env=env)
        python=venv/"Scripts"/"python.exe"
        pip_wheel,pip_requirements=fetch_pinned_pip(work)
        pin_pip(python,wheel=pip_wheel,requirements=pip_requirements,report=work/"build-pip-report.json",
                cwd=work,env=env)
        run([python,"-m","pip","--isolated","install","--no-cache-dir",
             "--disable-pip-version-check","--index-url","https://pypi.org/simple",
             "--only-binary=:all:",*BUILD_TOOLS],cwd=work,env=env)
        env.update(SOURCE_DATE_EPOCH="1797930000",PYTHONHASHSEED="0")
        dist=work/"dist"
        dist.mkdir()
        run([python,"-c","from setuptools.build_meta import build_wheel; import sys; print(build_wheel(sys.argv[1]))",
             dist],cwd=source,env=env)
        app,=dist.glob("*.whl")
        check_wheel(app,expected)
        wheelhouse=work/"wheelhouse"
        wheelhouse.mkdir()
        run([python,"-m","pip","--isolated","download","--no-cache-dir",
             "--disable-pip-version-check","--index-url","https://pypi.org/simple","--only-binary=:all:",
             "--dest",wheelhouse,str(app)+"[postgres]"],cwd=work,env=env,timeout=180)
        shutil.copy2(pip_wheel,wheelhouse/pip_wheel.name)
        wheels=list(wheelhouse.glob("*.whl"))
        if len(wheels)>64 or sum(w.stat().st_size for w in wheels)>128*1024**2:
            raise ValueError("Offline wheelhouse exceeds bounded test limit")
        built=wheelhouse/app.name
        if not built.is_file() or hashlib.sha256(built.read_bytes()).digest()!=hashlib.sha256(app.read_bytes()).digest():
            raise ValueError("Offline wheelhouse does not contain the exact candidate app wheel")
        output=work/"bundle"
        run([python,source/"scripts"/"build_release.py","--wheelhouse",wheelhouse,"--output",output,
             "--commit",revision],cwd=work,env=env,timeout=120)
        bundle,=output.glob("*.zip")
        files=dict(line.split(maxsplit=1)[::-1] for line in (output/"SHA256SUMS.txt").read_text().splitlines())
        for artifact in (bundle,app):
            with artifact.open("rb") as stream:
                digest=hashlib.file_digest(stream,"sha256").hexdigest()
            if files.get(artifact.name)!=digest:
                raise AssertionError("Built bundle or exact app checksum mismatch")
        receipt=work/"offline-install.json"
        # The verifier uses no-index/require-hashes inside the actual installed
        # PowerShell installer. This is index-offline, not OS network isolation.
        run([python,source/"scripts"/"verify_release_install.py","--archive",bundle,"--output",receipt],
            cwd=work,env=env,timeout=240)
        result=json.loads(receipt.read_text(encoding="utf-8"))
        if (result["status"]!="PASS" or result["version"]!=expected or result["source_commit"]!=revision
                or result["installed"]["pip"]!="26.3.1" or result["installed"]["postgres"]!="3.3.3"
                or result["installed"]["app"]!=expected or result["installed"]["source"]!=expected
                or result["mcp"]["context_call"]!="PASS" or result["evidence"]<100):
            raise ValueError("Actual bundled Windows installed receipt incomplete")
        print(json.dumps({"qualification":"Windows x64/Python3.13 temporary index-offline pilot bundle",
                          "source_commit":revision,"version":expected,"wheel_count":len(wheels),
                          "wheel_bytes":sum(w.stat().st_size for w in wheels),
                          "bundle_bytes":bundle.stat().st_size,"installed":result["installed"],
                          "public_evidence_count":result["evidence"],"mcp":result["mcp"],
                          "model":"NOT_RUN","network":"No package index used by installer; OS air-gap not asserted",
                          "publication":"NOT_ATTEMPTED"}),flush=True)


if __name__=="__main__":
    main()
