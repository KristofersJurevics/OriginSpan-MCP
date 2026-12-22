"""Test-only wheel → isolated install → CLI/MCP qualification on free CI.

No package upload, external MCP service, credentials, model, cache or deployment.
Requires a clean checkout and Python 3.12+.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BUILD_TOOLS = ("setuptools==84.2.1", "wheel==0.48.0")
PINNED_PIP_VERSION = "26.3.1"
PINNED_PIP_SHA256 = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
PINNED_PIP_URL = (
    "https://files.pythonhosted.org/packages/81/58/"
    "267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/"
    "pip-26.3.1-py3-none-any.whl"
)
MAX_BOOTSTRAP_WHEEL_BYTES = 4 * 1024**2


def run(args, *, cwd, env, timeout=120):
    subprocess.run([str(item) for item in args], cwd=cwd, env=env, timeout=timeout, check=True)


def fetch_pinned_pip(work, opener=urlopen):
    request = Request(PINNED_PIP_URL, headers={"User-Agent": "OriginSpan-CI-bootstrap/1"})
    with opener(request, timeout=15) as response:
        if response.geturl() != PINNED_PIP_URL:
            raise ValueError("Unexpected pinned bootstrap wheel origin")
        artifact = response.read(MAX_BOOTSTRAP_WHEEL_BYTES + 1)
    if (len(artifact) > MAX_BOOTSTRAP_WHEEL_BYTES or
            hashlib.sha256(artifact).hexdigest() != PINNED_PIP_SHA256):
        raise ValueError("Pinned bootstrap pip wheel hash or size mismatch")
    wheel = work / "pip-26.3.1-py3-none-any.whl"
    wheel.write_bytes(artifact)
    requirements = work / "bootstrap-pip.txt"
    requirements.write_text(f"pip=={PINNED_PIP_VERSION} --hash=sha256:{PINNED_PIP_SHA256}\n", encoding="utf-8")
    return wheel, requirements


def pin_pip(python, *, wheel, requirements, report, cwd, env):
    # ensurepip's bundled version is used once, offline, solely to install
    # the hash-verified official pinned wheel. No untrusted dependency or index
    # is opened by that bootstrap installer.
    run([python, "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
         "--no-cache-dir", "--disable-pip-version-check", "--only-binary=:all:",
         "--require-hashes", "--force-reinstall", "--find-links", wheel.parent,
         "--report", report, "-r", requirements], cwd=cwd, env=env)
    run([python, "-I", "-c",
         "import importlib.metadata as m,sys; assert m.version('pip') == sys.argv[1]",
         PINNED_PIP_VERSION], cwd=cwd, env=env)


def extract_archive(path, destination):
    with tarfile.open(path, "r:*") as archive:
        members = archive.getmembers()
        for member in members:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or "\\" in member.name or not (member.isfile() or member.isdir()):
                raise ValueError("Unsafe source archive member")
        archive.extractall(destination, members=members, filter="data")


def check_wheel(wheel):
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for item in names:
            name = PurePosixPath(item)
            if name.is_absolute() or ".." in name.parts or "\\" in item:
                raise ValueError("Unsafe wheel member")
        if len(set(names)) != len(names):
            raise ValueError("Duplicate wheel member")
        record = next(n for n in names if n.endswith(".dist-info/RECORD"))
        rows = list(csv.reader(io.StringIO(archive.read(record).decode("utf-8"))))
        assert sorted(names) == sorted(r[0] for r in rows)
        for name, digest, size in rows:
            if name == record:
                assert not digest and not size
                continue
            contents = archive.read(name)
            expected = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).decode().rstrip("=")
            assert digest == "sha256=" + expected and int(size) == len(contents)
        assert "diamond_mcp/viewer/index.html" in names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-public-advisories', action='store_true',
                        help='Opt in to read-only public PyPI version advisory lookups')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="originspan-installed-") as directory:
        work = Path(directory)
        # Exclude all checkout state except exact tracked source.
        archive = work / "source.tar"
        run(["git", "archive", "--format=tar", "-o", archive, "HEAD"], cwd=ROOT, env=os.environ)
        source = work / "source"
        source.mkdir()
        extract_archive(archive, source)
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("ORIGINSPAN_", "DIAMOND_", "PYTHONPATH", "PYTHONHOME", "PIP_", "UV_"))}
        env.update(SOURCE_DATE_EPOCH="1797930000", PYTHONHASHSEED="0", PIP_NO_CACHE_DIR="1",
                   PIP_DISABLE_PIP_VERSION_CHECK="1")
        venv = work / "build-env"
        run([sys.executable, "-m", "venv", venv], cwd=work, env=env)
        bin_dir = "Scripts" if os.name == "nt" else "bin"
        executable = "python.exe" if os.name == "nt" else "python"
        build_python = venv / bin_dir / executable
        pip_wheel, pip_requirements = fetch_pinned_pip(work)
        pin_pip(build_python, wheel=pip_wheel, requirements=pip_requirements,
                report=work / "build-pip-report.json", cwd=work, env=env)
        run([build_python, "-m", "pip", "--isolated", "install", "--no-cache-dir",
             "--disable-pip-version-check", *BUILD_TOOLS], cwd=work, env=env)
        output = work / "dist"
        output.mkdir()
        # Isolated subprocesses for the two PEP 517 artifact types.
        for name in ("build_wheel", "build_sdist"):
            run([build_python, "-c", f"from setuptools.build_meta import {name}; import sys; print({name}(sys.argv[1]))",
                 output], cwd=source, env=env)
        wheel, = output.glob("*.whl")
        sdist, = output.glob("*.tar.gz")
        check_wheel(wheel)
        from_sdist = work / "from-sdist"
        from_sdist.mkdir()
        extract_archive(sdist, from_sdist)
        sdist_root, = from_sdist.iterdir()
        rebuilt = work / "rebuilt"
        rebuilt.mkdir()
        run([build_python, "-c", "from setuptools.build_meta import build_wheel; import sys; print(build_wheel(sys.argv[1]))",
             rebuilt], cwd=sdist_root, env=env)
        rebuilt_wheel, = rebuilt.glob("*.whl")
        check_wheel(rebuilt_wheel)
        # Some platform-specific zip metadata can differ. Require complete
        # member content equivalence, and transparently print raw equality.
        with zipfile.ZipFile(wheel) as direct, zipfile.ZipFile(rebuilt_wheel) as other:
            assert set(direct.namelist()) == set(other.namelist())
            assert all(direct.read(name) == other.read(name) for name in direct.namelist())
        print("Wheel from sdist byte-identical:", wheel.read_bytes() == rebuilt_wheel.read_bytes(), flush=True)

        run_dir = work / "run"
        run_dir.mkdir()
        installed = work / "installed-env"
        run([sys.executable, "-m", "venv", installed], cwd=run_dir, env=env)
        python = installed / bin_dir / executable
        bootstrap_report = work / "installed-pip-report.json"
        pin_pip(python, wheel=pip_wheel, requirements=pip_requirements,
                report=bootstrap_report, cwd=run_dir, env=env)
        install_report = work / 'raw-install-report.json'
        run([python, "-m", "pip", "--isolated", "install", "--no-cache-dir",
             "--disable-pip-version-check", "--index-url", "https://pypi.org/simple",
             "--only-binary=:all:", "--report", install_report, wheel], cwd=run_dir, env=env, timeout=180)
        run([python, "-m", "pip", "check"], cwd=run_dir, env=env)
        inventory = run_dir / "resolved_release_inventory.py"
        inventory.write_bytes((ROOT / "scripts" / "resolved_release_inventory.py").read_bytes())
        run([python, "-I", inventory, "--install-report", install_report,
             "--candidate-wheel", wheel, "--bootstrap-report", bootstrap_report,
             "--bootstrap-wheel", pip_wheel, "--bootstrap-version", PINNED_PIP_VERSION,
             "--output", work / "resolved-inventory.json"], cwd=run_dir, env=env)
        # Raw report and sanitized inventory remain temporary and are never uploaded.
        suffix = ".exe" if os.name == "nt" else ""
        for cli in ("originspan", "diamond"):
            run([installed / bin_dir / f"{cli}{suffix}", "--help"], cwd=run_dir, env=env)
        # Copy only the smoke script, not a package or source tree.
        smoke = run_dir / "installed_mcp_smoke.py"
        smoke.write_bytes((ROOT / "scripts" / "installed_mcp_smoke.py").read_bytes())
        run([python, "-I", smoke, installed], cwd=run_dir, env=env, timeout=120)
        print("Installed wheel CLI/MCP qualification passed", flush=True)
        if args.audit_public_advisories:
            audit = run_dir / 'audit_resolved_inventory.py'
            audit.write_bytes((ROOT / 'scripts' / 'audit_resolved_inventory.py').read_bytes())
            # -E/-s ignores environment and user site; sibling helper is the
            # exact controlled temporary script, not the source checkout.
            run([python, '-E', '-s', audit, '--inventory', work / 'resolved-inventory.json',
                 '--output', work / 'advisory-receipt.json', '--confirm-public-lookup'],
                cwd=run_dir, env=env, timeout=120)


if __name__ == "__main__":
    main()
