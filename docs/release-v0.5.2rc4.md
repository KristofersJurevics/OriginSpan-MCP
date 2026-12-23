# OriginSpan MCP 0.5.2rc4 — verified wheel prerelease

**Alpha / pilot prerelease. Published December 23, 2026.** This is the verified Python wheel release only, not a new Windows offline bundle, container image or stable enterprise release.

## Release receipt

| Field | Verified value |
| --- | --- |
| Package | [originspan-mcp 0.5.2rc4](https://pypi.org/project/originspan-mcp/0.5.2rc4/) |
| GitHub tag | [v0.5.2rc4](https://github.com/kunaldrafts25/OriginSpan-MCP/releases/tag/v0.5.2rc4) |
| Reviewed source | [1ea5f43b85dd2bf371c742e2f2158a92d0f06615](https://github.com/kunaldrafts25/OriginSpan-MCP/commit/1ea5f43b85dd2bf371c742e2f2158a92d0f06615) |
| Exact main CI | [Standalone MCP checks run 51353287452](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51353287452) — successful |
| One-dispatch qualification and release | [run 51353946779](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51353946779) — all four release jobs successful |
| Signed build provenance | [attestation 85845040](https://github.com/kunaldrafts25/OriginSpan-MCP/attestations/85845040) |
| Wheel filename | `originspan_mcp-0.5.2rc4-py3-none-any.whl` |
| Size | 175162 bytes |
| SHA-256 | `3f7c98405a0774d0cbd214b4afacc10143202ed7840782c13ea1a0226ffb0414` |
| Registry upload time (UTC) | `2026-12-23T14:19:50.044473Z` |

The official registry metadata and independently downloaded registry wheel matched this digest. The exact main source was reviewed through [PR #78](https://github.com/kunaldrafts25/OriginSpan-MCP/pull/78). The release qualified the artifact, attested the exact same-run wheel, created the GitHub prerelease with its checksum, and published that wheel through PyPI Trusted Publishing. The published bytes are immutable; this later documentation update does not rebuild or replace them.

## Changes since RC3

The reviewed integration includes the bounded SQL-inventory pagination fix, SQL-lineage and Python-provenance regression fixtures, accessible viewer labels, Java JPA declaring-entity isolation and strict portable-path indexing. Original contributor ancestry is preserved where integrated. PR #47 overlaps the previously merged evaluation coverage in PR #48; no duplicate tests or merge claim. The redesigned viewer was separately qualified in a local browser. These changes and the one-dispatch release automation were integrated under PR #78.

## Installed-wheel smoke receipt

In a fresh Python 3.12.16 virtual environment, the registry-downloaded wheel installed successfully, `python -m pip check` reported no broken requirements, and `originspan --help` succeeded. A synthetic SQL application was registered and analyzed through the installed CLI (`COMPLETED`: one file, seven evidence items, three tasks). Searching for `gross_total` found two candidates, both at `schema.sql:1`. This is a small synthetic smoke test, not enterprise workload qualification.

## Install

In a fresh Python 3.12+ virtual environment:

```console
python -m pip install originspan-mcp==0.5.2rc4
originspan --help
python -m pip check
```

For controlled upgrades, verify the wheel checksum and [signed build provenance](https://github.com/kunaldrafts25/OriginSpan-MCP/attestations/85845040), preserve separate application state and test against a backup first. See [PyPI publishing](PYPI-PUBLISHING.md) for the maintainer's release workflow and recovery limits.

## Qualification boundaries

The separate Windows x64/Python 3.13 [offline bundle](https://github.com/kunaldrafts25/OriginSpan-MCP/releases/tag/v0.5.2rc2) and historical container image remain at `0.5.2rc2`. This wheel-only release does not update or qualify either distribution, bundle model weights or prove optional runtime quality. The historical [rc3 evidence](release-v0.5.2rc3.md) remains available with its original measurements and limitations.

Exact source CI and package qualification demonstrate their recorded checks, not exhaustive discovery, business interpretation accuracy, universal Copilot superiority, customer-scale performance or a production SLA. Container vulnerability review, optional model/runtime review, enterprise operational readiness and representative customer pilot validation remain separate gates.
