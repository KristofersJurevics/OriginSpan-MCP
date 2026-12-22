"""Guarded isolated setup for the native PostgreSQL CI gate."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

from qualify_installed_package import BUILD_TOOLS, fetch_pinned_pip, pin_pip, run

ROOT = Path(__file__).resolve().parents[1]

def require_development_push(env, platform):
    if (env.get("GITHUB_ACTIONS") != "true" or platform != "linux"
            or env.get("GITHUB_REPOSITORY") != "kunaldrafts25/OriginSpan-MCP"
            or env.get("GITHUB_EVENT_NAME") != "push"
            or env.get("GITHUB_REF") != "refs/heads/develop/originspan-enterprise"):
        raise ValueError("Native qualification is limited to the designated repository development push on Linux CI")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-disposable-ci", required=True, action="store_true")
    parser.parse_args()
    require_development_push(os.environ, sys.platform)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("ORIGINSPAN_", "DIAMOND_", "PG", "POSTGRES_",
                                         "PYTHONPATH", "PYTHONHOME", "PIP_", "UV_"))}
    env.update(PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    with tempfile.TemporaryDirectory(prefix="originspan-native-venv-") as directory:
        work = Path(directory)
        venv = work / "venv"
        run([sys.executable, "-m", "venv", venv], cwd=work, env=env)
        python = venv / "bin" / "python"
        wheel, requirements = fetch_pinned_pip(work)
        pin_pip(python, wheel=wheel, requirements=requirements, report=work / "pip-report.json",
                cwd=work, env=env)
        common = [python, "-m", "pip", "--isolated", "install", "--no-cache-dir",
                  "--disable-pip-version-check", "--index-url", "https://pypi.org/simple",
                  "--only-binary=:all:"]
        run([*common, *BUILD_TOOLS], cwd=work, env=env)
        run([*common, "--no-build-isolation", ".[test,postgres]"], cwd=ROOT, env=env, timeout=180)
        run([python, "-m", "pip", "check"], cwd=work, env=env)
        run([python, "-E", "-s", ROOT / "scripts" / "qualify_native_postgres_ci.py",
             "--confirm-disposable-ci"], cwd=ROOT, env=env, timeout=360)

if __name__ == "__main__":
    main()
