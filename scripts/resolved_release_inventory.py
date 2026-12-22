"""Local, resolved Python component inventory; no uploads or advisory scan.

Run with the clean installed interpreter and the pip --report from its actual
install. Do not feed raw install reports to external services; they may contain
paths or package-index credentials. The inventory omits URL/path values.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

PROJECT = "originspan-mcp"
RELEASE_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:rc(?:0|[1-9][0-9]*))?")
PYPI_HOSTS = {"pypi.org", "files.pythonhosted.org"}


def name_of(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name):
        raise ValueError("Invalid installed distribution name")
    return re.sub(r"[-_.]+", "-", name).lower()


def version_of(version):
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+!-]{0,199}", version):
        raise ValueError("Invalid installed distribution version")
    return version


def bootstrap_entry(report, expected_sha, expected_version):
    if report.get("version") != "1" or not isinstance(report.get("install"), list) or len(report["install"]) != 1:
        raise ValueError("Unexpected pinned bootstrap pip report")
    item = report["install"][0]
    metadata = item["metadata"]
    download = item.get("download_info", {})
    url = urlsplit(download.get("url", ""))
    archive = download.get("archive_info", {})
    digest = archive.get("hashes", {}).get("sha256")
    if digest is None and isinstance(archive.get("hash"), str) and archive["hash"].startswith("sha256="):
        digest = archive["hash"].partition("=")[2]
    if (name_of(metadata["name"]) != "pip" or version_of(metadata["version"]) != expected_version
            or not isinstance(expected_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha)
            or digest != expected_sha or url.scheme != "file"
            or not url.path.endswith(f"/pip-{expected_version}-py3-none-any.whl")
            or item.get("requested") is not True or item.get("is_yanked") is not False):
        raise ValueError("Pinned bootstrap pip artifact/version is not verified")
    return {"version": expected_version, "archive_sha256": expected_sha,
            "origin": "public_pypi_wheel", "requested": True, "toolchain_bootstrap": True}


def report_entries(report, candidate_sha):
    if report.get("version") != "1" or not isinstance(report.get("install"), list):
        raise ValueError("Unsupported pip install report")
    entries = {}
    for item in report["install"]:
        metadata = item["metadata"]
        name, version = name_of(metadata["name"]), version_of(metadata["version"])
        if name in entries:
            raise ValueError("Duplicate distribution in pip report")
        download = item.get("download_info", {})
        parsed = urlsplit(download.get("url", ""))
        archive = download.get("archive_info", {})
        hashes = archive.get("hashes", {})
        digest = hashes.get("sha256")
        if digest is None and isinstance(archive.get("hash"), str) and archive["hash"].startswith("sha256="):
            digest = archive["hash"].partition("=")[2]
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Missing or invalid resolved artifact SHA-256")
        if name == PROJECT:
            if parsed.scheme != "file" or digest != candidate_sha or item.get("requested") is not True:
                raise ValueError("Candidate install was not the exact local wheel")
            origin = "local_candidate_wheel"
        elif (parsed.scheme == "https" and parsed.hostname in PYPI_HOSTS
              and parsed.username is None and parsed.password is None
              and parsed.path.endswith(".whl") and item.get("is_direct") is False):
            origin = "public_pypi_wheel"
        else:
            raise ValueError("Non-wheel or unapproved artifact origin in resolved install")
        if item.get("is_yanked") is not False:
            raise ValueError("Yanked or unconfirmed package artifact")
        entries[name] = {"version": version, "archive_sha256": digest,
                         "origin": origin, "requested": item.get("requested") is True}
    if PROJECT not in entries:
        raise ValueError("Candidate missing from resolved install")
    return entries


def license_evidence(distribution, env_root):
    meta = distribution.metadata
    notices = []
    for member in distribution.files or ():
        path = PurePosixPath(str(member).replace("\\", "/"))
        # Include canonical dist-info license payloads and common legacy names.
        if path.is_absolute() or ".." in path.parts or not path.parts or not path.parts[0].endswith(".dist-info"):
            continue
        leaf = path.name.upper()
        if not (len(path.parts) > 2 and path.parts[1] == "licenses" or
                leaf.startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))):
            continue
        actual = Path(distribution.locate_file(member)).resolve()
        if not actual.is_relative_to(env_root) or not actual.is_file() or actual.stat().st_size > 4 * 1024**2:
            raise ValueError("Unexpected installed license file")
        notices.append({"name": "/".join(path.parts[1:]), "sha256": hashlib.sha256(actual.read_bytes()).hexdigest()})
    # License metadata is supplier-declared evidence, not a legal conclusion.
    expression = meta.get("License-Expression")
    legacy = meta.get("License")
    classifiers = [value for value in meta.get_all("Classifier", []) if value.startswith("License ::")]
    return {"declared_expression": expression[:2048] if expression else None,
            "declared_legacy": legacy[:2048] if legacy else None,
            "license_classifiers": classifiers,
            "notice_files": sorted(notices, key=lambda item: item["name"]),
            "metadata_or_notice_missing": not expression or not notices,
            "license_review_required": True}


def version_status(version, opener=urlopen):
    if not RELEASE_VERSION.fullmatch(version):
        raise ValueError("Release version must use canonical X.Y.Z or X.Y.ZrcN form")
    endpoint = "https://pypi.org/pypi/" + PROJECT + "/" + quote(version, safe="") + "/json"
    request = Request(endpoint, headers={"Accept": "application/json", "User-Agent": "OriginSpan-release-check/1"})
    try:
        with opener(request, timeout=10) as response:
            if urlsplit(response.geturl()).hostname != "pypi.org":
                raise ValueError("Unexpected registry response origin")
            payload = json.loads(response.read(2 * 1024**2 + 1))
            if name_of(payload["info"]["name"]) != PROJECT or payload["info"]["version"] != version:
                raise ValueError("Unexpected registry release identity")
            return "ALREADY_PUBLISHED"
    except HTTPError as exc:
        if exc.code != 404 or urlsplit(exc.geturl()).hostname != "pypi.org":
            raise ValueError("Registry version availability unverified") from None
    # A version 404 alone could mean a missing project or registry failure.
    try:
        request = Request("https://pypi.org/pypi/" + PROJECT + "/json",
                          headers={"Accept": "application/json", "User-Agent": "OriginSpan-release-check/1"})
        with opener(request, timeout=10) as response:
            if urlsplit(response.geturl()).hostname != "pypi.org":
                raise ValueError("Unexpected registry response origin")
            payload = json.loads(response.read(2 * 1024**2 + 1))
            if name_of(payload["info"]["name"]) != PROJECT or not isinstance(payload.get("releases"), dict):
                raise ValueError("Unexpected registry project identity")
            return "ALREADY_PUBLISHED" if version in payload["releases"] else "NOT_LISTED_AT_CHECK_TIME"
    except (HTTPError, OSError, ValueError, KeyError, TypeError):
        raise ValueError("Registry version availability unverified") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-report", type=Path, required=True)
    parser.add_argument("--candidate-wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-report", type=Path)
    parser.add_argument("--bootstrap-wheel", type=Path)
    parser.add_argument("--bootstrap-version")
    parser.add_argument("--check-pypi", action="store_true")
    parser.add_argument("--require-unpublished", action="store_true",
                        help="Fail closed unless public registry check finds a new version")
    args = parser.parse_args()
    if sys.prefix == sys.base_prefix:
        raise ValueError("Run only in a fresh installed virtual environment")
    root = Path(sys.prefix).resolve()
    candidate_sha = hashlib.sha256(args.candidate_wheel.read_bytes()).hexdigest()
    entries = report_entries(json.loads(args.install_report.read_text(encoding="utf-8")), candidate_sha)
    bootstrap_args = (args.bootstrap_report, args.bootstrap_wheel, args.bootstrap_version)
    if any(value is not None for value in bootstrap_args):
        if not all(value is not None for value in bootstrap_args) or "pip" in entries:
            raise ValueError("Complete and nonduplicate pinned bootstrap evidence required")
        digest = hashlib.sha256(args.bootstrap_wheel.read_bytes()).hexdigest()
        entries["pip"] = bootstrap_entry(
            json.loads(args.bootstrap_report.read_text(encoding="utf-8")), digest, args.bootstrap_version)
    installed = {}
    for dist in md.distributions():
        name, version = name_of(dist.metadata["Name"]), version_of(dist.version)
        if name in installed or not Path(dist.locate_file("")).resolve().is_relative_to(root):
            raise ValueError("Duplicate or non-isolated installed distribution")
        entry = entries.get(name)
        if entry is not None and entry["version"] != version:
            raise ValueError("Resolved and installed versions differ")
        if entry is None and name not in {"pip", "setuptools"}:
            raise ValueError("Unexpected pre-existing component, not resolved by candidate install")
        installed[name] = {"name": name, "version": version,
                           "purl": f"pkg:pypi/{name}@{quote(version, safe='')}",
                           **(entry or {"archive_sha256": None, "origin": "venv_bootstrap_unhashed", "requested": False}),
                           "license_evidence": license_evidence(dist, root)}
    if not set(entries) <= set(installed):
        raise ValueError("Resolved component absent from installed environment")
    status = "NOT_CHECKED"
    if args.check_pypi or args.require_unpublished:
        status = version_status(installed[PROJECT]["version"])
    result = {
        "schema": "originspan-resolved-python-inventory-1",
        "candidate": PROJECT, "candidate_version": installed[PROJECT]["version"],
        "candidate_sha256": candidate_sha, "registry_version_status": status,
        "components": [installed[n] for n in sorted(installed)],
        "advisories": "NOT_SCANNED", "license_review": "NOT_COMPLETED",
        "scope": "installed-core-only; no optional semantic/postgres/test extras, OS or container dependencies",
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("Resolved inventory:", len(entries), "wheel artifacts;", len(installed) - len(entries),
          "bootstrap components; registry:", status, "; advisories not scanned", flush=True)
    if args.require_unpublished and status != "NOT_LISTED_AT_CHECK_TIME":
        raise ValueError("Version is not eligible for a new release")


if __name__ == "__main__":
    main()
