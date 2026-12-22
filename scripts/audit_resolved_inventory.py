"""Opt-in, read-only PyPI advisory and artifact identity gate.

Consumes only the sanitized resolved inventory from the same isolated install.
GET requests use public distribution names/versions, never wheel contents,
source paths, raw pip reports, credentials or an inventory upload.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from resolved_release_inventory import PROJECT, name_of, version_of

MAX_COMPONENTS = 64
MAX_BODY = 2 * 1024**2
MAX_SECONDS = 90
WORKERS = 4
SHA256 = re.compile(r"[a-f0-9]{64}")
ADVISORY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,127}")


def validate_inventory(inventory):
    if inventory.get("schema") != "originspan-resolved-python-inventory-1" or inventory.get("candidate") != PROJECT:
        raise ValueError("Expected the sanitized exact installed-core inventory")
    components = inventory.get("components")
    if not isinstance(components, list) or not 1 <= len(components) <= MAX_COMPONENTS:
        raise ValueError("Invalid or excessive component inventory")
    found = {}
    for item in components:
        name, version = name_of(item["name"]), version_of(item["version"])
        if name in found or name != item["name"]:
            raise ValueError("Duplicate or noncanonical inventory component")
        digest, origin = item.get("archive_sha256"), item.get("origin")
        if origin == "local_candidate_wheel":
            if name != PROJECT or version != inventory.get("candidate_version") or digest != inventory.get("candidate_sha256"):
                raise ValueError("Inventory candidate identity mismatch")
        elif origin == "public_pypi_wheel":
            if name == PROJECT:
                raise ValueError("Local candidate cannot be represented as a public wheel")
        elif origin == "venv_bootstrap_unhashed":
            if name not in {"pip", "setuptools"} or digest is not None:
                raise ValueError("Unexpected unhashed bootstrap component")
        else:
            raise ValueError("Unknown inventory component origin")
        if origin != "venv_bootstrap_unhashed" and (not isinstance(digest, str) or not SHA256.fullmatch(digest)):
            raise ValueError("Inventory component missing exact artifact hash")
        found[name] = {"name": name, "version": version, "archive_sha256": digest, "origin": origin}
    if PROJECT not in found or found[PROJECT]["origin"] != "local_candidate_wheel":
        raise ValueError("Local candidate missing from inventory")
    return found


def advisory_id(value):
    if not isinstance(value, str) or not ADVISORY_ID.fullmatch(value):
        raise ValueError("Malformed advisory identity")
    return value


def result_base(component):
    return {key: component[key] for key in ("name", "version", "archive_sha256", "origin")}


def lookup(component, *, opener=urlopen, timeout=8):
    base = result_base(component)
    if component["origin"] == "local_candidate_wheel":
        return {**base, "status": "LOCAL_CANDIDATE_NOT_PYPI_SCANNED", "active": [], "withdrawn": []}
    path = "/pypi/" + quote(component["name"], safe="") + "/" + quote(component["version"], safe="") + "/json"
    url = "https://pypi.org" + path
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "OriginSpan-advisory-check/1"})
    try:
        with opener(request, timeout=timeout) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.netloc != "pypi.org" or final.path != path or final.query or final.fragment:
                raise ValueError("Unexpected registry response")
            raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise ValueError("Registry response exceeds bounded size")
            payload = json.loads(raw)
        if name_of(payload["info"]["name"]) != component["name"] or payload["info"]["version"] != component["version"]:
            raise ValueError("Registry package version mismatch")
        if not isinstance(payload["urls"], list):
            raise ValueError("Registry artifact metadata missing")
        if component["origin"] == "public_pypi_wheel":
            matches = [artifact for artifact in payload["urls"]
                       if artifact.get("digests", {}).get("sha256") == component["archive_sha256"]
                       and artifact.get("packagetype") == "bdist_wheel" and artifact.get("yanked") is False]
            if not matches:
                raise ValueError("Resolved wheel hash is absent or yanked in public release")
        vulnerabilities = payload.get("vulnerabilities")
        if not isinstance(vulnerabilities, list):
            raise ValueError("Registry advisories field missing")
        active, withdrawn, seen = [], [], set()
        for item in vulnerabilities:
            identifier = advisory_id(item["id"])
            if identifier in seen:
                raise ValueError("Duplicate advisory identity")
            seen.add(identifier)
            if "withdrawn" not in item:
                raise ValueError("Unknown advisory withdrawal status")
            timestamp = item["withdrawn"]
            if timestamp is not None:
                if not isinstance(timestamp, str):
                    raise ValueError("Invalid advisory withdrawal timestamp")
                when = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if when.tzinfo is None or when > datetime.now(timezone.utc):
                    raise ValueError("Advisory withdrawal timestamp is invalid")
                withdrawn.append(identifier)
                continue
            aliases = item.get("aliases", [])
            fixed = item.get("fixed_in", [])
            if not isinstance(aliases, list) or not isinstance(fixed, list):
                raise ValueError("Malformed advisory alias/fix metadata")
            active.append({"id": identifier, "aliases": sorted({advisory_id(alias) for alias in aliases}),
                           "fixed_in": sorted({version_of(version) for version in fixed})})
        status = "ACTIVE_ADVISORIES" if active else "NO_KNOWN_ACTIVE_ADVISORIES"
        return {**base, "status": status, "active": sorted(active, key=lambda item: item["id"]),
                "withdrawn": sorted(withdrawn),
                "artifact_identity": "SHA256_MATCHED_PUBLIC_WHEEL" if component["origin"] == "public_pypi_wheel"
                else "BOOTSTRAP_VERSION_ONLY_UNHASHED"}
    except Exception:
        # A failed/malformed response cannot be confused with an empty result.
        # Do not print provider bodies, URLs, exceptions or advisory prose.
        return {**base, "status": "UNVERIFIED", "active": [], "withdrawn": []}


def audit(inventory, *, opener=urlopen):
    components = validate_inventory(inventory)
    deadline = time.monotonic() + MAX_SECONDS
    results = {}
    def one(component):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {**result_base(component), "status": "UNVERIFIED", "active": [], "withdrawn": []}
        return lookup(component, opener=opener, timeout=min(8, remaining))
    executor = ThreadPoolExecutor(max_workers=WORKERS)
    pending = {executor.submit(one, item): name for name, item in components.items()}
    try:
        for future in as_completed(pending, timeout=MAX_SECONDS):
            results[pending[future]] = future.result()
    except TimeoutError:
        for future, name in pending.items():
            if name not in results:
                future.cancel()
                results[name] = {**result_base(components[name]), "status": "UNVERIFIED", "active": [], "withdrawn": []}
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    rows = list(results.values())
    active = [row for row in rows if row["status"] == "ACTIVE_ADVISORIES"]
    unavailable = [row for row in rows if row["status"] == "UNVERIFIED"]
    verdict = "UNVERIFIED" if unavailable else "ACTIVE_ADVISORIES" if active else "NO_KNOWN_ACTIVE_DEPENDENCY_ADVISORIES"
    return {"schema": "originspan-pypi-advisory-check-1", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "candidate_version": inventory["candidate_version"], "candidate_sha256": inventory["candidate_sha256"],
            "source": "PyPI release-specific JSON advisories", "dependency_verdict": verdict,
            "components": [results[name] for name in sorted(results)],
            "coverage": "Resolved public Python core wheel versions/hashes, plus unhashed bootstrap version lookup. "
                        "Local candidate source, optional extras, OS/native/container/model and unknown vulnerabilities not qualified.",
            "release_authorized": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--confirm-public-lookup", action="store_true", required=True)
    args = parser.parse_args()
    if args.inventory.stat().st_size > MAX_BODY:
        raise ValueError("Inventory exceeds bounded size")
    receipt = audit(json.loads(args.inventory.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    for row in receipt["components"]:
        if row["status"] == "ACTIVE_ADVISORIES":
            print(row["name"], row["version"], "active advisory IDs:", ", ".join(v["id"] for v in row["active"]))
        elif row["status"] == "UNVERIFIED":
            print(row["name"], row["version"], "UNVERIFIED")
    print("Dependency advisory verdict:", receipt["dependency_verdict"],
          "; local candidate source and other profiles not qualified", flush=True)
    if receipt["dependency_verdict"] != "NO_KNOWN_ACTIVE_DEPENDENCY_ADVISORIES":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
