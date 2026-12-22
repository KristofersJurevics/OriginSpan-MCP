# Publish OriginSpan to PyPI

Repository: `kunaldrafts25/OriginSpan-MCP`. Python distribution: `originspan-mcp`.

The workflow publishes the already released and checksummed wheel, preserving the exact GitHub release artifact rather than rebuilding a different wheel under the same version. No PyPI password or long-lived token is stored in this repository.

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
3. Select **Run workflow**, use the approved `main` revision, and enter the new approved and previously unpublished release tag. `v0.5.2rc2` is already published.
4. The preparation job checks that the tag is a published release, downloads its wheel, verifies the published checksum and wheel version, and runs strict metadata validation.
5. The publishing job runs in GitHub environment `pypi`, obtains a short-lived publishing identity and uploads the checked artifact to PyPI with attestations.
6. Check https://pypi.org/project/originspan-mcp/ and test the exact new version in a new virtual environment. This example installs the already published pilot version, not a new release:

```console
python -m pip install originspan-mcp==0.5.2rc2
originspan --help
```

A prerelease should be installed by exact version or with `--pre`. Uploaded versions cannot be silently replaced. Create a new version for changed distributions. Package publication does not include model assets or establish model quality.

If publishing reports an invalid publisher, check the exact repository, workflow filename, environment and PyPI project name. Do not paste account passwords or API tokens into issues.

Primary references: https://docs.pypi.org/trusted-publishers/ and https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/.
