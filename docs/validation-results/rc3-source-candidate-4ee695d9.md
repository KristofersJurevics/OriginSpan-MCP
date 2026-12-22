# Actual rc3 source-candidate qualification (unpublished)

Exact source `4ee695d9ebcde02b83f4d2d181fd37ab19323c54`; [test-only run 51125912711](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51125912711), 2026-12-22. All five jobs completed successfully. The preceding source candidate failed only on release helper checksum-format syntax and was corrected before this run.

| Job | Source tests | Installed wheel / package evidence |
|---|---|---|
| Ubuntu / Python 3.12 | 237 passed, 22 skipped | Wheel-from-sdist byte identical; source, wheel metadata and installed `__version__` consistent (0.5.2rc3, Alpha); pip check, CLI/MCP synthetic end-to-end; 40 wheel artifacts, 0 unhashed bootstrap |
| Ubuntu / Python 3.13 | 237 passed, 22 skipped | Same package gates, 40 wheel artifacts, 0 unhashed bootstrap |
| Windows / Python 3.12 | 239 passed, 20 skipped | Same package gates, 41 wheel artifacts, 0 unhashed bootstrap |
| Windows / Python 3.13 | 239 passed, 20 skipped | Same package gates, 41 wheel artifacts, 0 unhashed bootstrap |
| Guarded disposable PostgreSQL16.16 / pgvector0.8.7 | 33 actual native tests passed, zero skipped | Exact scope/authority/independent oracle, isolated research and paired benchmark gates passed |

On the exact development-push Ubuntu3.12 job 157883518822, the actual read-only official PyPI version gate returned **NOT_LISTED_AT_CHECK_TIME** at 17:41:50 UTC: the version-specific endpoint returned 404 and the existing public project's release listing did not contain rc3. This confirms point-in-time version availability, not reservation or an upload. Recheck immediately before any separately approved publication.

The same installed core profile verified exact resolved wheel hashes (including pinned pip toolchain) and returned **NO_KNOWN_ACTIVE_DEPENDENCY_ADVISORIES** from the version-specific PyPI source. That is a bounded point-in-time known-advisory check, not a guarantee of security; other platform/optional/native/container/model profiles, source security issues, full license/notice review and formal SBOM/provenance remain separate.

The last published pilot remains [0.5.2rc2](https://pypi.org/project/originspan-mcp/0.5.2rc2/) (November 4, 2026). No rc3 tag, artifact, release, upload, container, deployment or PyPI publication was performed by these checks. The offline bundled Windows installer, attested build provenance, actual container and customer/enterprise pilot acceptance remain open. The source candidate remains Alpha/prerelease; owner approval and immutable source-matching build evidence are prerequisites for release.
