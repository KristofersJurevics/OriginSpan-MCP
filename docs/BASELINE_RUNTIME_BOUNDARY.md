# OriginSpan package and local runtime boundary — development evidence

Reviewed source: `1580c79acaec05ead636bf923698e9c5ffb22fc7` (main).
Published package: [PyPI 0.5.2rc2](https://pypi.org/project/originspan-mcp/0.5.2rc2/),
pilot prerelease, not a qualified production release.

## Release verification

The release tag `v0.5.2rc2` and PyPI's verified Trusted Publishing attestation
both identify `51c89c2932d59bdce5351d0dde6c02ac43df77ed`.
Workflow [41824642894](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/41824642894)
prepare and publish succeeded. The official PyPI wheel downloaded in memory
was exactly 148,153 bytes; SHA-256:
`0cadf908c7003645672b04efbdecba0f7527a2c60c94ae8a71f8b1e47054cc87`.
ZIP inspection found 48 members (457,716 bytes uncompressed). All 47
non-RECORD entries match their recorded SHA-256 and size; RECORD paths match
all ZIP members and no duplicated filenames were found. This verifies the
artifact integrity, not independent verification of the attestation signature.

All 42 wheel application/source/viewer members use CRLF line endings
(Windows build). Normalizing CRLF to LF yields 42/42 exact Git blob SHA-1
matches against **both** the tagged release tree and reviewed main source
tree; no missing or extra package source paths. The raw byte Git hashes
are not identical because of line endings. The latest main commit changes
documentation only, not these package sources.

Existing source CI
[42076454875](https://github.com/kunaldrafts25/OriginSpan-MCP/actions/runs/42076454875)
passed all four Linux/Windows × Python 3.12/3.13 jobs (install declared test
dependencies, pytest and rendering checks). No new hosted CI was started.
The local review host has Python 3.12.16 and installed httpx 0.28.1 (matching
the package). SQLAlchemy, sqlglot, tree-sitter and pytest are absent and the
workspace is read-only. No full CLI, MCP SDK handshake, complete test suite,
wheel installation or model run was performed on this host.

## Independently reproduced defect and fix

Exact main `offline/runtime.py` copied the entire ambient environment when
starting the approved local llama runtime. Under a fake Popen and synthetic
environment, the actual launch path inherited four forbidden fixture keys:
DATABASE_URL, LLAMA_ARG_HOST, HTTP_PROXY, DIAMOND_ACCESS_TOKEN. No real
environment secrets were read, no local process started, no network socket
opened, and no file written. An offline inference process does not need
application credentials or caller-supplied server argument overrides.

The corrected launch reads a fixed allowlist of OS loader (PATH and Windows
system roots), locale and accelerator-visibility variables only, without
enumerating the parent environment. The per-run private temporary directory
serves as working directory, home/cache/profile/temp directory; offline
flags are forced. Application/service credentials, proxy settings, Python
and dynamic-loader injection variables, and LLAMA_ARG_* are not inherited.
The approved absolute runtime/model command, loopback host, model/context
budgets, private key-file mechanism, HTTP trust_env=False and cleanup
behavior are retained. This does not change the model, weights or inference
policy. PATH can still contain private directory names and platform drivers
need approved provisioning; this is not a filesystem, library or network
sandbox. Native GPU/runtime compatibility requires separate qualification.

Three tests passed using the exact reviewed runtime source and its actual
local dependency modules in memory, Python3.12.16 and httpx0.28.1; no
files/packages written. They check the strict allowlist (a synthetic
Mapping raises if enumerated), forced private/disabled settings, malformed
values, and the actual launch's fake socket, temp/path, Popen/cleanup
boundary. The fake launcher raises before process creation; no model,
network, external service, real credentials or source application involved.

## Reproduction in a writable, isolated test checkout

Use an approved public Git checkout of exact candidate source, a fresh
Python >=3.12 environment and only generated/synthetic metadata fixtures.
Install declared pinned dependencies into that environment using an
official verified package registry; direct versions are pinned in pyproject,
not a fully hash-locked Linux transitive dependency set. Capture the
platform-specific wheel hashes/lock before claiming independently repeatable
installation, and install the captured wheelhouse offline for reruns. For
Windows x64/Python3.13 the released offline bundle has its own wheel/hash
verification instructions. No optional model assets are required for MCP
evidence tools. Do not import a real employer, private repo or live database.

```sh
python -m pip install '.[test]'
python -m pytest -q tests/test_offline_runtime_environment.py
python -m pytest -q tests/test_pypi_release.py tests/test_runtime_safety.py tests/test_transport.py
python -m pytest -q tests/test_offline_discovery.py -k real_stdio_tool_client
python -m pytest -q
python scripts/validate_render.py
originspan --help
```

Use only synthetic local paths/config and explicit state directories in
the test fixture. The existing stdio test checks actual SDK tool transport
and read-only scoped behavior; its fresh local run is still required.
Run CPU/GPU and platform loader compatibility against independently approved
dummy/model assets in a separate resource-approved validation. No live
registry/database/application scans, real credentials, paid resources,
PyPI publishing, main merge or hosted CI are authorized by this evidence.
