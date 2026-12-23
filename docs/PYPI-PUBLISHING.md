# Publish OriginSpan to PyPI

The distribution `originspan-mcp` is already registered on PyPI. The repository is `kunaldrafts25/OriginSpan-MCP`. See the [official registry](https://pypi.org/project/originspan-mcp/#history) for published versions and [GitHub releases](https://github.com/kunaldrafts25/OriginSpan-MCP/releases) for matching artifacts. The independently verified [0.5.2rc4 wheel](https://pypi.org/project/originspan-mcp/0.5.2rc4/) is one known published pilot. Its [release notes](release-v0.5.2rc4.md) describe qualification and limits.

Do not infer a published version from source metadata. A new source version is a candidate until all release jobs succeed and its exact wheel is available from the official registry. The Windows offline ZIP and container have separate version and qualification histories; wheel publication does not update them.

## Trusted publisher configuration

Use the existing PyPI project's approved publisher settings, not a new pending publisher. No PyPI password or long-lived token is stored in this repository.

| Field | Value |
| --- | --- |
| PyPI project name | `originspan-mcp` |
| GitHub owner | `kunaldrafts25` |
| Repository | `OriginSpan-MCP` |
| Workflow filename | `publish-pypi.yml` |
| Environment | `pypi` |

Maintain the GitHub environment restriction to main-only deployments and the protected main review policy. PyPI authenticates workflow filename and environment identity, not the branch itself. If the publisher fails, inspect the exact repository, filename, environment and project name; never paste credentials into issues.

## Release a new wheel prerelease

Follow the [one-dispatch release procedure](ONE_DISPATCH_RELEASE.md). This is deliberately an explicit maintainer-approved release, not publication on every merge. Ordinary development CI continues qualifying published-version source (including metadata and public-advisory checks on the canonical development push); an unused registry version and tag are required only when publishing a new release.

1. Review and merge the new prerelease version into protected `main`; record its full source SHA. Wait for successful exact-main push CI and all required checks. Confirm the tag, GitHub release and official PyPI version do not already exist.
2. In [GitHub Actions](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/workflows/publish-pypi.yml), select **Publish verified wheel to PyPI**, then **Run workflow** on `main`. The repository owner supplies `release_tag=v<version>` (matching package metadata exactly), `source_sha=<exact reviewed main SHA>`, and `confirmation=PUBLISH-PYPI-PRERELEASE`. These are placeholders, not commands to publish an existing version.
3. The workflow qualifies the wheel and source distribution, exercises installed CLI/MCP, checks advisories and strict metadata, and verifies the wheel checksum. A separate job attests the exact same-run artifact. Another job rechecks source, CI, tag uniqueness and provenance, creates the GitHub prerelease, and verifies the uploaded asset digests. The isolated `pypi` environment uses a short-lived publishing identity to upload the same verified wheel with attestations.
4. Require all jobs to succeed. Check the official registry release metadata and SHA256 against the GitHub release receipt. Verify the downloaded wheel's signed provenance against the recorded source and signer. Older releases may have a different workflow signer; use their own recorded provenance. Install the exact published version in a fresh virtual environment and run `originspan --help` and `python -m pip check`.

For a known published version (not a new release request):

```console
python -m pip install originspan-mcp==0.5.2rc4
originspan --help
python -m pip check
```

Prereleases require an exact pin or `--pre`. An uploaded version cannot be silently replaced; use a new version for changed distributions.

If GitHub release creation succeeds but PyPI upload fails, stop and inspect the exact failure. Follow the [recovery constraints](ONE_DISPATCH_RELEASE.md): only rerun the failed publishing job while its same-run artifact remains available and main is unchanged. Never rerun the whole release to overwrite a tag or uploaded bytes. If those conditions no longer hold, require maintainer recovery review.

The wheel-only workflow does not build or publish the Windows offline ZIP, a container or model assets. The Linux functional container fixture has unresolved OS advisories and is not a qualified release image. Optional runtime, license, model quality and production readiness remain separate evaluations.

Primary references: [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers/) and [GitHub artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations).
