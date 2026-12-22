# Security policy

OriginSpan MCP is a pilot prerelease. It indexes approved application source and
metadata, and may produce unapproved interpretations. It is not a certified
enterprise security product.

## Supported releases

The current published pilot is [0.5.2rc2](https://github.com/kunaldrafts25/OriginSpan-MCP/releases/tag/v0.5.2rc2).
The newer rc3 source candidate is unpublished and remains Alpha; no new supported production release is implied.
Report issues against the affected version and, if safe to check using only
public or synthetic fixtures, whether the behavior also exists on current main.
Older prereleases do not have a guaranteed backport or response SLA.

## Report a potential vulnerability privately

Do not include vulnerability details, exploit steps, sensitive paths, customer
source, record values, credentials, tokens, attachments, or private logs in
public issues, discussions, pull requests, or comments.

At the time this policy was prepared, a private vulnerability-reporting button
was not verifiable on the repository's
[Security page](https://github.com/kunaldrafts25/OriginSpan-MCP/security).
Do not assume that a GitHub security advisory form is available. To arrange a
private handoff, use the neutral
[private maintainer contact request form](https://github.com/kunaldrafts25/OriginSpan-MCP/issues/new?template=private-contact-request.yml&title=Private%20maintainer%20contact%20request).
The contact request itself is **public**. It must contain no technical,
personal, security, employer, or customer details. Ask only for a private
conversation. Wait for a maintainer to confirm a suitable private channel
before sharing even a sanitized report. If no safe channel is arranged, keep
the details private.

Once a private channel is established, include:

- Affected release/source revision, platform and deployment mode.
- A concise description of the impact and the permission boundary.
- Minimal synthetic reproduction steps, observed result and expected result.
- Sanitized evidence and suggested mitigation, if available.

We welcome coordinated disclosure and will assess reports as maintainer
capacity allows. Do not test a third party's deployment, access other users'
projects, obtain or expose secrets, or perform destructive testing. Reproduce
only in your own explicitly authorized isolated environment. Do not publish
unresolved exploit details or proprietary artifacts.

A report does not grant permission to test systems or data you do not own.

## Operating safely

Use approved, least-privilege source roots and isolated state. Keep local
inference assets separate and hash-verified. Treat source and retrieved metadata
as untrusted evidence, not control instructions. Do not enable external source
access, connect to private repositories, or use remote model services unless
explicitly authorized under the deployment's data-handling rules.

For non-security defects, use the [public issue templates](.github/ISSUE_TEMPLATE).
See [contributing guidance](CONTRIBUTING.md) for safe synthetic reproduction.
