# Publish OriginSpan to PyPI

Repository: `kunaldrafts25/OriginSpan-MCP`. Python distribution: `originspan-mcp`.

The guarded manual workflow may publish only an already released, checksummed wheel with independently verified source-bound SLSA build attestation, preserving the exact release artifact rather than rebuilding it. Missing attestation stops publication. The source candidate rc3 is provisional pending exact candidate CI and registry uniqueness check; no tag or publication is created by this source change. No PyPI password or long-lived token is stored in this repository.

## Publisher status

The project is already published: [originspan-mcp 0.5.2rc2](https://pypi.org/project/originspan-mcp/0.5.2rc2/) was uploaded using Trusted Publishing on 2026-11-04. The published wheel checksum matches the GitHub release asset metadata. Do **not** register a duplicate project or upload this version again. The following is historical first-time setup context; use the existing project's approved publisher settings for subsequent releases. Publishing requires maintainer authorization and validated new-version artifacts.

## Historical one-time account setup

1. Create your own account at https://pypi.org/account/register/ and verify your email.
2. Configure PyPI account two-factor authentication as required by PyPI.
3. Open https://pypi.org/manage/account/publishing/ and add a **pending publisher** for a new project.
4. Select GitHub and enter these exact values:

| Field | Value |
| --- | --- |
| PyPI project name | `originspan-mcp` |
| GitHub owner | `kunaldrafts25` |
| Repository | `OriginSpan-MCP` |
| Workflow filename | `publish-pypi.yml` |
| Environment | `pypi` |

This name is now registered. Use the current project's publisher settings for maintenance; do not recreate a pending publisher for the already registered name.

## Publish

1. Ensure the GitHub release exists and includes a wheel plus `SHA256SUMS.txt`.
2. In GitHub Actions, select **Publish verified wheel to PyPI**.
3. Select **Run workflow**, use the approved `main` revision, enter the exact approved source SHA, tag and explicit `PUBLISH-PYPI-PRERELEASE` confirmation. `v0.5.2rc2` is already published.
4. The preparation job checks that the tag is a published release, verifies its tag points at the selected current main SHA, confirms the new version is unlisted using official PyPI JSON, downloads its wheel, and verifies matching checksum/version and independently signed build provenance from the approved `.github/workflows/release.yml` signer for that source SHA and main ref; then runs strict metadata validation. The existing build workflow does not yet produce that provenance, so actual publishing remains blocked until separately approved attested release tooling and tests exist.
5. The publishing job runs in GitHub environment `pypi`, obtains a short-lived publishing identity and uploads the checked artifact to PyPI with attestations.
6. Check https://pypi.org/project/originspan-mcp/ and test the exact new version in a new virtual environment. This example installs the already published pilot version, not a new release:

```console
python -m pip install originspan-mcp==0.5.2rc2
originspan --help
```

A prerelease should be installed by exact version or with `--pre`. Uploaded versions cannot be silently replaced. Create a new version for changed distributions. Package publication does not include model assets or establish model quality.

If publishing reports an invalid publisher, check the exact repository, workflow filename, environment and PyPI project name. Do not paste account passwords or API tokens into issues.

Primary references: https://docs.pypi.org/trusted-publishers/ and https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/.
