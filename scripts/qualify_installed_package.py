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

ROOT = Path(__file__).resolve().parents[1]
BUILD_TOOLS = ("setuptools==84.2.1", "wheel==0.48.0")


def run(args, *, cwd, env, timeout=120):
    subprocess.run([str(item) for item in args], cwd=cwd, env=env, timeout=timeout, check=True)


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
        install_report = work / 'raw-install-report.json'
        run([python, "-m", "pip", "--isolated", "install", "--no-cache-dir",
             "--disable-pip-version-check", "--index-url", "https://pypi.org/simple",
             "--only-binary=:all:", "--report", install_report, wheel], cwd=run_dir, env=env, timeout=180)
        run([python, "-m", "pip", "check"], cwd=run_dir, env=env)
        inventory = run_dir / "resolved_release_inventory.py"
        inventory.write_bytes((ROOT / "scripts" / "resolved_release_inventory.py").read_bytes())
        run([python, "-I", inventory, "--install-report", install_report,
             "--candidate-wheel", wheel, "--output", work / "resolved-inventory.json"], cwd=run_dir, env=env)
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
