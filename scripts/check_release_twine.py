"""Strict metadata check in isolated hash-pinned bootstrap, no publish."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile

from qualify_installed_package import fetch_pinned_pip, pin_pip, run

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    if args.wheel:
        wheel = args.wheel.resolve()
    else:
        wheel, = Path("dist").resolve().glob("*.whl")
    expected = os.environ.get("EXPECTED_SHA256")
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
        raise ValueError("Verified release wheel digest mismatch before metadata check")
    # No GitHub token, workflow-command output paths or externally supplied pip config.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_OUTPUT", "GITHUB_ENV", "ACTIONS_ID_TOKEN_", "PIP_", "UV_", "PYTHONPATH", "PYTHONHOME"))}
    with tempfile.TemporaryDirectory(prefix="originspan-twine-") as directory:
        work = Path(directory)
        venv = work / "venv"
        run([sys.executable, "-m", "venv", venv], cwd=work, env=env)
        python = venv / "bin" / "python"
        pip_wheel, lock = fetch_pinned_pip(work)
        pin_pip(python, wheel=pip_wheel, requirements=lock, report=work/"bootstrap.json", cwd=work, env=env)
        # Pinned Twine release; its resolved transitive toolchain is not
        # claimed as a complete hash-pinned runtime profile.
        run([python, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
             "--no-cache-dir", "--index-url", "https://pypi.org/simple", "--only-binary=:all:", "twine==7.0.0"],
            cwd=work, env=env, timeout=120)
        run([python, "-m", "twine", "check", "--strict", wheel], cwd=work, env=env)
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
        raise ValueError("Verified release wheel digest mismatch after metadata check")

if __name__ == "__main__":
    main()
