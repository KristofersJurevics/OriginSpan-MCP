"""Fetch a published release wheel and verify its hash and embedded version."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib
import zipfile
from email.parser import BytesParser

def verify_wheel(wheel, checksums, version):
    expected = {}
    for line in checksums.read_text(encoding='utf-8').splitlines():
        if line.strip():
            digest, filename = line.split(maxsplit=1)
            if filename in expected:
                raise ValueError('Duplicate checksum entry')
            expected[filename] = digest
    actual = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if expected.get(wheel.name) != actual:
        raise ValueError('Published wheel checksum mismatch')
    with zipfile.ZipFile(wheel) as z:
        names = [n for n in z.namelist() if n.endswith('.dist-info/METADATA')]
        if len(names) != 1:
            raise ValueError('Invalid wheel metadata')
        metadata = BytesParser().parsebytes(z.read(names[0]))
        if metadata['Name'] != 'originspan-mcp' or metadata['Version'] != version:
            raise ValueError('Wheel version/name does not match requested release')
        if not metadata.get_payload().strip():
            raise ValueError('Package description is missing')

CANONICAL_REPO = "kunaldrafts25/OriginSpan-MCP"

def verify_context(env, version):
    tag = env.get("RELEASE_TAG", "")
    repo = env.get("RELEASE_REPO")
    sha = env.get("RELEASE_SOURCE_SHA", "")
    channel = env.get("RELEASE_CHANNEL")
    confirmations = {"pypi": "PUBLISH-PYPI-PRERELEASE", "container": "PUBLISH-CONTAINER-PRERELEASE"}
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_REPOSITORY") != CANONICAL_REPO or repo != CANONICAL_REPO
            or env.get("GITHUB_REF") != "refs/heads/main" or env.get("GITHUB_SHA") != sha
            or not re.fullmatch(r"[a-f0-9]{40}", sha)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+rc[0-9]+", version)
            or tag != "v" + version or channel not in confirmations
            or env.get("RELEASE_CONFIRMATION") != confirmations[channel]):
        raise ValueError("Expected exact approved canonical main prerelease dispatch")
    return tag, repo, sha, channel

def main():
    root = Path(__file__).resolve().parents[1]
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    tag, repo, source_sha, channel = verify_context(os.environ, version)
    if channel == "pypi":
        from resolved_release_inventory import version_status
        if version_status(version) != "NOT_LISTED_AT_CHECK_TIME":
            raise ValueError("PyPI version already published or not confirmed new")
    resolved = subprocess.check_output(["gh","api",f"repos/{repo}/commits/{tag}","--jq",".sha"], text=True).strip()
    if resolved != source_sha:
        raise ValueError("Published tag does not resolve to the approved source SHA")
    release = json.loads(subprocess.check_output(['gh','release','view',tag,'--repo',repo,'--json','isDraft,isPrerelease,tagName'], text=True))
    if release['isDraft'] or release['isPrerelease'] is not True or release['tagName'] != tag:
        raise ValueError('Only an already published release may be sent to PyPI')
    output = Path('dist')
    output.mkdir(exist_ok=True)
    subprocess.run(['gh','release','download',tag,'--repo',repo,'--pattern','originspan_mcp-*.whl','--pattern','SHA256SUMS.txt','--dir',str(output)], check=True)
    wheel, = output.glob('*.whl')
    verify_wheel(wheel, output/'SHA256SUMS.txt', tag[1:])
    # Checksums alone do not attest which workflow produced an artifact.
    # Require independent, signed source-bound build evidence. Missing
    # attestations stop publication; this does not produce or upload one.
    subprocess.run(["gh","attestation","verify",str(wheel),"--repo",repo,
                    "--signer-workflow",repo+"/.github/workflows/release.yml",
                    "--source-digest",source_sha,"--source-ref","refs/heads/main",
                    "--predicate-type","https://slsa.dev/provenance/v1",
                    "--deny-self-hosted-runners"], check=True)
    print(f'Verified published prerelease wheel and source-bound build provenance: {wheel.name}')

if __name__ == '__main__':
    main()
