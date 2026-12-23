# Contributing to OriginSpan MCP

Thanks for helping make application discovery more useful, accurate, and
reviewable. OriginSpan is an Apache-2.0 pilot prerelease. Please read
[the project boundaries](README.md), [security policy](SECURITY.md), and
[community conduct](CODE_OF_CONDUCT.md) first.

## Before starting

- For a small documentation correction or reproducible benign defect, send a
  focused pull request. For larger changes, discuss the intended behavior,
  compatibility and acceptance checks in a public issue first.
- Look for an existing issue; add useful context rather than opening a duplicate.
  Choose a task labeled [good first issue](https://github.com/kunaldrafts25/OriginSpan-MCP/labels/good%20first%20issue)
  or propose one from the [contributor roadmap](docs/CONTRIBUTOR-ROADMAP.md).
- Public issues and pull requests are public permanently. Security-sensitive
  reports must follow [SECURITY.md](SECURITY.md), not normal issue templates.

## Source and fixture policy

Use publicly licensed example repositories or wholly synthetic fixtures. No
employer/customers' code, schemas, identifiers, credentials, tokens, real
record values, proprietary mapping documents, screenshots with sensitive paths,
or private datasets. Do not commit service-account files, real environment
files, model weights, generated evidence stores, dumps, or private logs.

Keep fixtures minimal and deterministic; preserve their upstream license,
source revision, attribution and expected result. Do not ask contributors to
run third-party application code to discover it. Use only explicitly approved
local source roots and a new disposable state directory. Do not contact live
databases, index unapproved network sources, or exercise real identity/provider
accounts for a contribution.

When changing analysis, test both what should be reported **and what must remain
unknown**. Parser facts, supplied metadata and heuristic/model hypotheses are
different categories. Citation validity is not business correctness. Never
auto-approve meanings or mappings; keep unsupported language/SQL shapes visible.

## Local setup

Prerequisites: Git, Python 3.12 or 3.13, a writable isolated workspace, and the
approved package dependencies. CI currently declares these two Python versions
on Windows and Ubuntu, but that is not a promise that every deployment is
qualified. Optional PostgreSQL, model inference and container tooling are not
needed for the first core contribution.

Use a fresh secret-free clone and clean shell/environment; do not inherit
production database URLs, model-provider tokens, Git credentials, or other
deployed OriginSpan/DIAMOND environment configuration. Provision dependencies
from an approved package index or previously verified local wheelhouse. Do not
download packages on locked-down machines without permission.

```sh
python -m venv .venv
# Linux/macOS shell:
source .venv/bin/activate
# Windows PowerShell instead: .\.venv\Scripts\Activate.ps1
python -m pip install -e '.[test]'
python -m pip check
originspan --help
```

Package installation is not a network-isolation test. For offline work, use
approved local wheels and the pinned asset guidance in
[offline discovery](docs/offline-discovery.md). Do not turn on optional neural
inference or provider access for core testing.

## Reproducible local tests

The pytest configuration discovers `tests/` and sets `src` on the import path.
Run from the repository root in the isolated environment. For first changes,
start with code-level fixture files, then the relevant changed test module:

Keep network access disabled during tests when your environment supports it.
Explicitly disable network source access and neural downloads in your clean test
environment; OriginSpan recognizes current and legacy environment prefixes.

```sh
# POSIX shell example; set equivalent values with $env:NAME in PowerShell.
export ORIGINSPAN_ALLOW_GITHUB=false DIAMOND_ALLOW_GITHUB=false
export ORIGINSPAN_NEURAL_ENABLED=false DIAMOND_NEURAL_ENABLED=false
unset DIAMOND_TEST_PG_URL
```

```sh
python -m pytest -q tests/test_scip.py tests/test_analysis_precision.py
python -m pytest -q tests/test_pypi_release.py
python -m pytest -q tests/test_transport.py
```

The transport test launches an actual local MCP subprocess and uses synthetic
source/state. It inherits its test process environment at this source baseline;
use a clean test environment without real credentials. The SCIP/analysis tests
do not require an enterprise repository or local model. `tests/conftest.py`
creates unique paths in `.diamond/tests/` or the directory provided by
`DIAMOND_TEST_DIR`. Choose an owned scratch directory when preserving outputs.

Before submitting, inspect the full selected suite for current external
prerequisites. In a dedicated synthetic core environment with no
`DIAMOND_TEST_PG_URL` or deployed config, run:

```sh
python -m pytest -q
```

The external PostgreSQL test is intentionally skipped without the dedicated
`DIAMOND_TEST_PG_URL` variable. Do not point it at development or production
data; ask for a separately approved disposable local database and review its
mutations first. Do not run deployment rehearsal, hosted integration, model
download, release publishing, or source-fetch scripts simply to satisfy a PR.
`scripts/validate_render.py` fetches an official remote schema and writes a
validation report, so it is not part of the no-network core test recipe.

Record the exact command, Python/platform, dependency version when relevant,
result (including skips), and any environmental limitations. Don't report
historical tests as freshly run.

## Pull request checklist

- Small change tied to a reproducible public or synthetic fixture.
- Test fails before the behavior correction where practicable and passes after.
- Security and project/snapshot isolation not weakened; no new unapproved
  outbound access or source execution.
- Appropriate docs and compatibility updated. Do not claim unsupported metrics
  or broad competitor/quality superiority based on a single sample.
- No private artifacts or new licenses not explicitly reviewed.
- Explain observed versus inferred facts and testing limits.
- Existing Apache-2.0 licensing and third-party notices remain intact.
  Contribute only material you have the right to license under those terms.

Maintainers review according to project scope and available capacity; there is
no guaranteed response time or merge commitment. A concise reproducible report
is more useful than a large speculative rewrite.

## Maintainer-controlled integration

Contribute from a fork; open a focused pull request targeting `main`. The
repository maintains only `main` (protected release source) and
`develop/originspan-enterprise` (maintainer integration and extended native
checks). Do not request direct pushes to either branch.

The main branch requires an up-to-date pull request, four GitHub Actions
Ubuntu/Windows Python 3.12/3.13 checks, a fresh maintainer review, and resolved
review conversations. Stale approvals are dismissed on new commits. Code-owner
review is required for owned paths. The repository maintainer owns the final
decision; CI is not approval. Merge commits preserve contributor history.

Fork PRs execute on GitHub-hosted runners via `pull_request` with read-only
repository permissions and no publication credentials. Established contributors'
workflows run automatically; GitHub may still require approval for new GitHub
accounts. Never use privileged workflows to execute unreviewed PR code.

Package and release changes are reviewed with source. The PyPI release workflow
is maintainer-triggered on the exact reviewed main revision, checks current CI
and release identity, then qualifies and attests the wheel before publishing.
No PR workflow can publish or approve its own merge.
