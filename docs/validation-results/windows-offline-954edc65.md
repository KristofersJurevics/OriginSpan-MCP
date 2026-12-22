# Windows index-offline pilot installer qualification

- Source: `954edc6568dad08716daa2d14fa5ad6866c52b17` (0.5.2rc3 prerelease, Alpha).
- Actual test-only public GitHub Actions [run 51127593918](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/51127593918), 2026-12-22 UTC.
- Branch: `develop/originspan-enterprise`. All five jobs concluded SUCCESS; no publishing, deployment, model download, or upload was attempted by the installer lane.

| Job | Actual outcome |
| --- | --- |
| [Ubuntu / Python 3.12](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/jobs/157889405752) | 239 passed, 22 skipped; installed wheel/CLI/MCP passed; core inventory 40 wheels, no unhashed bootstrap; rc3 not listed at check time; official PyPI advisory verdict no known active dependency advisories for this resolved core profile |
| [Ubuntu / Python 3.13](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/jobs/157889405633) | 239 passed, 22 skipped; installed wheel/CLI/MCP passed |
| [Windows / Python 3.12](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/jobs/157889405902) | 241 passed, 20 skipped; installed wheel/CLI/MCP passed |
| [Windows / Python 3.13](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/jobs/157889405951) | 241 passed, 20 skipped; installed wheel/CLI/MCP and temporary offline pilot installer passed |
| [Native PostgreSQL](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/jobs/157889405209) | 33 passed, zero targeted skips; existing disposable exact/profile research gates completed |

## Real installer result

The Windows x64/Python 3.13 runner built and exercised the temporary core + PostgreSQL pilot ZIP. Installation used the actual PowerShell installer, a path containing spaces, an independently created environment, and local hash-locked binary wheels with package index access disabled. The isolated bootstrap used pinned pip 26.3.1. The installer did not depend on the source checkout being importable.

The actual machine-readable result at **2026-12-22 17:51:02 UTC** records 44 wheels totaling 26,154,558 bytes, ZIP 26,126,908 bytes, installed app/source version 0.5.2rc3 and PostgreSQL client 3.3.3. Public sample indexing yielded 4,076 evidence records; MCP stdio exposed 25 tools and a real context call passed. `pip check` passed. No package index was used during the installer itself; the preceding wheel acquisition used public package sources. This is not proof of an OS-level air gap. The temporary ZIP and receipts were removed; no retained release artifact exists from this run.

## Limits and next evidence

This is a single Windows x64/Python 3.13 installer profile, not a general Windows, model, customer, signed-release or offline operating-system qualification. The registry check is point-in-time and does not reserve a version. The core advisory result does not cover the Windows PostgreSQL wheel set, OS, optional model stacks, or unknown issues. No complete licensing or provenance assertion is made.

Next targeted supply-chain evidence: build a temporary Linux container from the exact local candidate wheel and an independently verified, digest-pinned official base; install hash-locked core/PostgreSQL wheels without package-index access during the image build; record exact wheel and image identity, package inventory and non-root/no-network CLI and MCP operation. Keep that test lane branch-guarded, ephemeral, and upload-free. Separate OS/package advisory and license review, signed build attestation, release artifact retention, and owner-approved publication remain outstanding. Do not claim release provenance from CI logs alone.
