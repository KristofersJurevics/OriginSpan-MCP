# Contributor roadmap

This is a discussion-ready collection of candidate work, not a schedule,
release commitment, or list of verified current bugs. The maintainers may tag
well-scoped items as `good first issue`, `help wanted`, `documentation`,
`bug`, `enhancement`, or `accessibility`. These are existing repository labels.
Search [open issues](https://github.com/kunaldrafts25/OriginSpan-MCP/issues)
before proposing work; an issue does not need to be opened for every row.

## Good first issue candidates

Small contributions should improve one concrete behavior and include a
synthetic or appropriately licensed public example.

| Area | Candidate | Acceptance evidence |
| --- | --- | --- |
| Documentation | Clarify distinction between observed source facts and proposed business meanings in the public sample guide | One small sample showing a citation whose interpretation remains unknown/unapproved; doc links verified |
| Fixtures | Add one SQL dialect/parser fixture for an alias, CTE, or simple CASE expression | Exact expected value lineage and separate selection/filter dependency; missing schema yields an explicit gap; no database execution |
| Metadata | Add one synthetic dictionary example with identical short field names in different entities | Distinct entity identities, no auto-approved business meaning, evidence paths/lines valid |
| SCIP | Add a narrowly scoped supported occurrence-range fixture | Expected document/symbol/reference and invalid-input test; no running compiler or downloading a language server |
| CLI | Clarify one model-free stdio startup or missing-asset error | Reproduce with a fresh local state and synthetic source; actionable error with no credential/path disclosure |
| Accessibility | Improve one keyboard/focus/semantic-label behavior in the local evidence viewer | Real local browser against synthetic state; keyboard and narrow viewport checks documented |
| Testing | Add a deterministic test for a documented coverage gap | Failing or missing behavior shown with a minimal fixture; test passes only when the intended contract is implemented |

## Medium-size improvements

| Area | Direction | Acceptance evidence |
| --- | --- | --- |
| MCP interoperability | Published capability/version matrix for supported clients and transports | Actual local stdio and authenticated HTTP fixture, version-specific schema/error/cursor/cancel tests; distinguish untested hosts |
| Evidence integrity | Snapshot-scoped source and relationship claims, review provenance, stale citation behavior | Immutable source identity, exact path/range/hash checks, explicit invalidation after source change, no cross-project evidence |
| Lineage interoperability | Approved offline artifact import/export, e.g. dbt manifest or versioned OpenLineage declared lineage | Schema-conformant synthetic fixture, exact edge sets, declared versus observed provenance, explicit unsupported constructs; no invented runtime events |
| Evaluation | Frozen, independently reviewable test set with ambiguous and unknown cases | Report precision/recall, coverage, abstention/citation validity separately; retain misses; exact versions/hardware, no unsupported competitor ranking |
| Installation | Repeat a fresh isolated package install and model-free stdio smoke on a stated OS/Python combination | Reproduce official version/checksum and record real result; no claims for untested environments |
| Operations | Redacted audit signals, reproducible recovery/restore and resource bounds | Synthetic workload, scoped retention, no raw prompts/tokens/customer data in reports, explicit local and external prerequisites |

## Scope that requires maintainer review

Changes to authorization, isolation, import policy, model/runtime execution,
release packaging, evidence retention, or review approval require a prior design
discussion and targeted tests. Do not disclose possible vulnerabilities through
this public roadmap. Follow [SECURITY.md](../SECURITY.md). Changes involving paid
services, third-party accounts, sensitive datasets, source execution or external
data access require explicit authorization and are not first-contribution tasks.

See the [contribution guide](../CONTRIBUTING.md) for fixture and local test rules.
