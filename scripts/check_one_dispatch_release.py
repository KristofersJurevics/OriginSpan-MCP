"""Fail-closed one-dispatch prerelease gate. No writes, secrets, or user code."""
import json
import os
import subprocess
import tomllib
from pathlib import Path
from prepare_pypi_release import CANONICAL_REPO, verify_context
from resolved_release_inventory import version_status

REQUIRED = {f"test ({os_name}, {python})" for os_name in ("ubuntu-latest", "windows-latest") for python in ("3.12", "3.13")}

def api(path, *flags):
    return json.loads(subprocess.check_output(["gh", "api", path, *flags], text=True))

def verify_ci(runs, jobs, sha):
    if not runs:
        raise ValueError("No exact main push CI")
    run = runs[0]
    if (run.get("head_sha") != sha or run.get("head_branch") != "main"
            or run.get("event") != "push" or run.get("status") != "completed"
            or run.get("conclusion") != "success"
            or (run.get("head_repository") or {}).get("full_name") != CANONICAL_REPO):
        raise ValueError("Latest exact main push check is not successful")
    by_name = {job["name"]: job for job in jobs}
    if len(by_name) != len(jobs) or any(
        by_name.get(name, {}).get("status") != "completed"
        or by_name.get(name, {}).get("conclusion") != "success" for name in REQUIRED):
        raise ValueError("Required platform checks are missing or unsuccessful")

def verify_owner(env):
    if env.get("GITHUB_ACTOR") != "kunaldrafts25" or env.get("GITHUB_TRIGGERING_ACTOR") != "kunaldrafts25":
        raise ValueError("Only the repository owner may dispatch or rerun publication")


def main():
    verify_owner(os.environ)
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    tag, repo, sha, _ = verify_context(os.environ, version)
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != sha:
        raise ValueError("Checkout mismatch")
    if api(f"repos/{repo}/git/ref/heads/main")["object"]["sha"] != sha:
        raise ValueError("Reviewed source is no longer main")
    runs = api(f"repos/{repo}/actions/workflows/test.yml/runs?branch=main&event=push&head_sha={sha}&per_page=30")["workflow_runs"]
    if not runs:
        raise ValueError("No exact main push CI")
    jobs = api(f"repos/{repo}/actions/runs/{runs[0]['id']}/jobs?filter=latest&per_page=100")["jobs"]
    verify_ci(runs, jobs, sha)
    refs = api(f"repos/{repo}/git/matching-refs/tags/{tag}")
    if any(ref["ref"] == "refs/tags/" + tag for ref in refs):
        raise ValueError("Tag already exists")
    pages = api(f"repos/{repo}/releases?per_page=100", "--paginate", "--slurp")
    if any(item["tag_name"] == tag for page in pages for item in page):
        raise ValueError("Release already exists (including drafts)")
    if version_status(version) != "NOT_LISTED_AT_CHECK_TIME":
        raise ValueError("Registry version is not confirmed new")
    print("Exact approved main, four platform checks, unused tag and registry version verified")

if __name__ == "__main__":
    main()
