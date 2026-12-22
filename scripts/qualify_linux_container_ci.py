"""Canonical public development CI only: temporary Linux nonroot image.
No release image, upload, credentials, model assets or persistent customer state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from email.parser import BytesParser

from qualify_installed_package import (BUILD_TOOLS, PINNED_PIP_SHA256,
    PINNED_PIP_VERSION, check_wheel, extract_archive, fetch_pinned_pip, pin_pip, run)

ROOT = Path(__file__).resolve().parents[1]
# Official linux/amd64 child manifest, not mutable tag/index. This is a
# functional CI fixture, not a security-approved production base.
# https://hub.docker.com/layers/library/python/3.13-slim-trixie/images/sha256-493c6c74ffc9a9c235ac232846b1fef2820e08dcdf3ac3218b31a9ca074ff66d
BASE = "docker.io/library/python:3.13-slim-trixie@sha256:493c6c74ffc9a9c235ac232846b1fef2820e08dcdf3ac3218b31a9ca074ff66d"


def require_linux_dev_push(env, os_name, version, machine):
    if (env.get("GITHUB_ACTIONS") != "true"
            or env.get("GITHUB_REPOSITORY") != "kunaldrafts25/OriginSpan-MCP"
            or env.get("GITHUB_EVENT_NAME") != "push"
            or env.get("GITHUB_REF") != "refs/heads/develop/originspan-enterprise"
            or os_name != "linux" or version != (3, 13)
            or machine.lower() not in {"amd64", "x86_64"}):
        raise ValueError("Container qualification requires canonical Linux x64/Python3.13 development push")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def wheel_inventory(wheelhouse, app, version):
    wheels = sorted(wheelhouse.glob("*.whl"))
    if not wheels or len(wheels) > 64 or sum(p.stat().st_size for p in wheels) > 128 * 1024**2:
        raise ValueError("Wheelhouse outside bounded core/PostgreSQL pilot")
    packages = {}
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            meta, = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
            info = BytesParser().parsebytes(archive.read(meta))
        name = re.sub(r"[-_.]+", "-", info["Name"].lower())
        v = info["Version"]
        if (not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
                or not re.fullmatch(r"[A-Za-z0-9_.+!]+", v) or name in packages):
            raise ValueError("Malformed or duplicate wheel metadata")
        packages[name] = {"version": v, "sha256": digest(wheel), "file": wheel.name}
    if (packages.get("originspan-mcp") != {"version": version, "sha256": digest(app), "file": app.name}
            or packages.get("pip") != {"version": PINNED_PIP_VERSION, "sha256": PINNED_PIP_SHA256,
                                     "file": f"pip-{PINNED_PIP_VERSION}-py3-none-any.whl"}
            or any(packages.get(name, {}).get("version") != "3.3.3" for name in ("psycopg", "psycopg-binary"))):
        raise ValueError("Missing exact app, bootstrap or pinned PostgreSQL wheel")
    return packages


DOCKERFILE = """FROM {base} AS install
RUN python -m venv /opt/venv
COPY wheels /wheelhouse
COPY bootstrap-pip.txt requirements-lock.txt inventory.json /qualification/
RUN /opt/venv/bin/python -m pip --isolated install --no-index --no-deps --no-cache-dir --disable-pip-version-check --only-binary=:all: --require-hashes --force-reinstall --find-links=/wheelhouse -r /qualification/bootstrap-pip.txt \\
 && /opt/venv/bin/python -m pip --isolated install --no-index --no-cache-dir --disable-pip-version-check --only-binary=:all: --require-hashes --find-links=/wheelhouse -r /qualification/requirements-lock.txt \\
 && /opt/venv/bin/python -m pip check
FROM {base}
COPY --from=install /opt/venv /opt/venv
COPY inventory.json installed_mcp_smoke.py /qualification/
COPY LICENSE THIRD_PARTY_NOTICES.md /opt/originspan/
RUN groupadd -g 10001 originspan && useradd -m -u 10001 -g 10001 originspan \\
 && mkdir /state && chown 10001:10001 /state
WORKDIR /opt/originspan
USER 10001:10001
ENV HOME=/home/originspan ORIGINSPAN_STATE=/state ORIGINSPAN_ALLOW_GITHUB=false ORIGINSPAN_NEURAL_ENABLED=false PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH
ENTRYPOINT ["/opt/venv/bin/originspan"]
CMD ["--state","/state","--project","local","serve","--transport","stdio"]
"""


def verify_runtime_source():
    return """import importlib.metadata as m, json, os, pathlib, re
import diamond_mcp, psycopg
assert os.getuid() == os.geteuid() == 10001
assert pathlib.Path(diamond_mcp.__file__).is_relative_to('/opt/venv')
expected = json.loads(pathlib.Path('/qualification/inventory.json').read_text())
actual = {re.sub(r'[-_.]+','-', d.metadata['Name'].lower()): d.version for d in m.distributions()}
assert actual == {name: info['version'] for name, info in expected.items()}
assert diamond_mcp.__version__ == expected['originspan-mcp']['version']
assert psycopg.__version__ == '3.3.3'
print(json.dumps({'uid': os.getuid(), 'installed_count': len(actual), 'app': diamond_mcp.__version__, 'postgres': psycopg.__version__}))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-ci", action="store_true", required=True)
    parser.parse_args()
    require_linux_dev_push(os.environ, sys.platform, sys.version_info[:2], platform.machine())
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("ORIGINSPAN_", "DIAMOND_", "PYTHONPATH", "PYTHONHOME", "PIP_", "UV_", "DOCKER_", "REGISTRY_AUTH"))}
    env.update(PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
               SOURCE_DATE_EPOCH="1797930000", PYTHONHASHSEED="0")
    with tempfile.TemporaryDirectory(prefix="originspan-container-ci-") as directory:
        work = Path(directory)
        docker_config = work / "docker-config"
        docker_config.mkdir()
        env["DOCKER_CONFIG"] = str(docker_config)
        archive = work / "source.tar"
        run(["git", "archive", "--format=tar", "-o", archive, "HEAD"], cwd=ROOT, env=env)
        source = work / "source"
        source.mkdir()
        extract_archive(archive, source)
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, env=env, text=True).strip()
        if revision != env.get("GITHUB_SHA"):
            raise ValueError("Exact development push source required")
        version = tomllib.loads((source / "pyproject.toml").read_text())["project"]["version"]
        venv = work / "build-env"
        run([sys.executable, "-m", "venv", venv], cwd=work, env=env)
        python = venv / "bin" / "python"
        pip_wheel, pip_requirements = fetch_pinned_pip(work)
        pin_pip(python, wheel=pip_wheel, requirements=pip_requirements,
                report=work/"bootstrap-report.json", cwd=work, env=env)
        run([python, "-m", "pip", "--isolated", "install", "--no-cache-dir",
             "--disable-pip-version-check", "--index-url", "https://pypi.org/simple",
             "--only-binary=:all:", *BUILD_TOOLS], cwd=work, env=env)
        dist = work / "dist"
        dist.mkdir()
        run([python, "-c", "from setuptools.build_meta import build_wheel; import sys; print(build_wheel(sys.argv[1]))",
             dist], cwd=source, env=env)
        app, = dist.glob("*.whl")
        check_wheel(app, version)
        context = work / "context"
        wheelhouse = context / "wheels"
        wheelhouse.mkdir(parents=True)
        run([python, "-m", "pip", "--isolated", "download", "--no-cache-dir",
             "--disable-pip-version-check", "--index-url", "https://pypi.org/simple",
             "--only-binary=:all:", "--dest", wheelhouse, str(app)+"[postgres]"], cwd=work, env=env, timeout=180)
        shutil.copy2(pip_wheel, wheelhouse/pip_wheel.name)
        packages = wheel_inventory(wheelhouse, app, version)
        shutil.copy2(pip_requirements, context/"bootstrap-pip.txt")
        (context/"requirements-lock.txt").write_text("".join(
            f"{name}{'[postgres]' if name == 'originspan-mcp' else ''}=={p['version']} --hash=sha256:{p['sha256']}\n"
            for name, p in sorted(packages.items()) if name != "pip"))
        (context/"inventory.json").write_text(json.dumps(packages, sort_keys=True))
        shutil.copy2(source/"scripts/installed_mcp_smoke.py", context/"installed_mcp_smoke.py")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(source/name, context/name)
        (context/"Dockerfile").write_text(DOCKERFILE.format(base=BASE))
        tag = "originspan-ci-local:" + uuid.uuid4().hex
        # Explicit local socket, no context/remote daemon or registry credentials.
        docker = ["docker", "--host", "unix:///var/run/docker.sock"]
        try:
            run([*docker, "pull", "--platform=linux/amd64", BASE], cwd=work, env=env, timeout=120)
            inspect = json.loads(subprocess.check_output([*docker,"image","inspect",BASE], cwd=work, env=env, text=True))[0]
            if (inspect["Os"] != "linux" or inspect["Architecture"] != "amd64"
                    or not any(item.endswith("@"+BASE.split("@")[1]) for item in inspect["RepoDigests"])):
                raise ValueError("Official pinned base identity mismatch")
            run([*docker,"build","--platform=linux/amd64","--network=none","--pull=false","--no-cache","-t",tag,context],
                cwd=work, env=env, timeout=180)
            image = json.loads(subprocess.check_output([*docker,"image","inspect",tag], cwd=work, env=env, text=True))[0]
            if image["Config"]["User"] != "10001:10001":
                raise ValueError("Image must default to explicit nonroot user")
            common = [*docker, "run", "--rm", "--pull=never", "--network=none", "--cap-drop=ALL",
                      "--security-opt=no-new-privileges", "--read-only", "--tmpfs", "/tmp:mode=1777",
                      "--tmpfs", "/state:uid=10001,gid=10001,mode=0700"]
            image_id = image["Id"]
            run([*common, image_id, "--help"], cwd=work, env=env)
            run([*common, "--entrypoint=/opt/venv/bin/python", image_id, "-I", "-c", verify_runtime_source()],
                cwd=work, env=env)
            run([*common, "--entrypoint=/opt/venv/bin/python", image_id, "-I", "/qualification/installed_mcp_smoke.py", "/opt/venv"],
                cwd=work, env=env, timeout=120)
            print(json.dumps({"qualification":"temporary nonroot Linux image","source_commit":revision,
                              "version":version,"base":BASE,"base_image_id":inspect["Id"],"image_id":image_id,
                              "app_wheel_sha256":digest(app),"wheel_count":len(packages),
                              "wheel_bytes":sum(w.stat().st_size for w in wheelhouse.glob("*.whl")),
                              "runtime_uid":10001,"build_network":"none","run_network":"none",
                              "installed_inventory":"exact metadata match","cli":"PASS","mcp":"actual synthetic stdio PASS",
                              "model":"NOT_RUN","publication":"NOT_ATTEMPTED"}), flush=True)
        finally:
            subprocess.run([*docker,"image","rm",tag],cwd=work,env=env,timeout=30,check=False)


if __name__ == "__main__":
    main()
