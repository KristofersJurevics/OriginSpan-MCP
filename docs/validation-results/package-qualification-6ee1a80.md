# Local package qualification receipt

Exact source: `6ee1a80b063ab157242e72d3509547e1f68de4aa` (main).
Python 3.12.16, setuptools 84.2.1, wheel 0.48.0; two clean source extractions; `SOURCE_DATE_EPOCH=1797930000`, `PYTHONHASHSEED=0`, `LC_ALL=C.UTF-8`. No publication or release tag.

| Check | Actual result |
|---|---|
| Independent wheel builds | Byte-identical; 167,909 bytes, SHA256 `d2cf3666480f95f9c5d00f07b98a677d448b8ba285a04c489ccd1784fda3ac7f` |
| Wheel RECORD | All 54 archive entries matched RECORD; nonempty SHA-256/size entries verified |
| Archive paths | Relative safe paths; obvious private filename check (not an exhaustive secret scan) |
| Metadata | originspan-mcp 0.5.2rc2, Python >=3.12, Apache-2.0, Alpha, both console entry points, direct core/Postgres/test dependencies pinned, optional semantic ranges |
| Independent sdist builds | 90 regular source entries with identical per-entry content hashes; raw tar.gz bytes NOT identical; one archive 204,449 bytes SHA256 `ba59fa792a27177975c6b25c184b5cef52cde7793982f51afd4e4b4a30408032` |
| Wheel from clean sdist | Byte-identical to direct wheel, same SHA256 |
| Local isolated no-index/no-deps install | Distribution metadata, both entry points and installed viewer (16,105 bytes) accessible |
| Installed CLI smoke | BLOCKED: missing SQLAlchemy in local environment. No dependency download invoked. |

This does not establish fully reproducible compressed source artifacts; investigate archive header normalization using a pinned packaging toolchain. Full installed-distribution CLI and representative MCP smoke with verified dependency resolution, transitive security/secret scan, SBOM, license inventory, supported platform bundle qualification and provenance are still release gates. Core direct pins do not lock all transitive dependencies. No claim that the later local bytes are published.

The public [PyPI prerelease 0.5.2rc2](https://pypi.org/project/originspan-mcp/0.5.2rc2/) has an earlier trusted publishing commit (`51c89c2932d59bdce5351d0dde6c02ac43df77ed`, November 4 2026), published wheel SHA256 `0cadf908c7003645672b04efbdecba0f7527a2c60c94ae8a71f8b1e47054cc87`. Current source must receive a unique new version and separately verified release qualification, not overwrite or substitute that existing artifact.

## Scoped connection profiler

The optional `--profile-connection` on `scripts/benchmark_scoped_native.py` is a measurement-only hook, not an optimized or new retrieval backend. Run the existing dedicated loopback disposable cluster instructions, start with 100 target rows / 32 dimensions; no real data. It records aggregate pool and cursor phase timings without SQL or bound parameter logging. The two pure synthetic collector regressions and Python syntax compilation passed. Actual PostgreSQL event integration and latency profile remain pending (local SQLAlchemy/psycopg/PG binaries unavailable during this gate); existing exact scoped benchmark receipts remain unchanged.
