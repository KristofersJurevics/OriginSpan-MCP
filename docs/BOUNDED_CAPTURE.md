# Bounded local content capture — development evidence

Exact source baseline `1580c79acaec05ead636bf923698e9c5ffb22fc7`.
Production `Pipeline.inventory` previously checked the path's apparent size
against the operator quota and free-space reserve, then invoked
`BlobStore.capture`. Capture read until EOF and wrote to a pending file before
its final descriptor-stat change check. A growing regular file could thus
consume storage beyond the observed size/quota before rejection.

Reproduced in the exact old BlobStore class using a **synthetic mocked
descriptor and output**, not a real repository: initial stat size 7, growing
fixture stream 16 bytes. The old capture wrote all 16 pending bytes and
only then rejected the change. It did remove its own pending path, but the
temporary disk-budget breach had already happened.

## Correction

* Inventory passes the non-following pre-stat identity and actual remaining
  operator quota (None for the existing explicitly unlimited quota mode),
  plus the configured free-space reserve, into capture.
* The helper compares expected path metadata with opened descriptor metadata
  before reading. A regular file only is allowed. Reads are bounded by
  remaining observed bytes plus one growth-detection byte, at most 1 MiB
  per read. Growth is rejected **before any over-budget write**; premature
  EOF, partial write, exhausted quota or reserve also rejects.
* Available storage is checked before reading, immediately before each
  write and after flushing/fsync. The descriptor is checked against its
  initial metadata (device/inode, type, size, modification and change time)
  and the current non-followed pathname after reading. The opened-handle
  authorized-root boundary is checked both before and after capture.
  O_NONBLOCK is used where available to avoid blocking on a FIFO substituted
  between path observation and open.
* A uniquely owned mkstemp pending file is placed atomically only after
  verification. Failed attempts, cancellation and deduplication clean only
  their own pending path. Existing content-addressed blobs are not deleted.
  The native parser size gate and stable-file behavior remain unchanged.

This bounds individual capture and rejects observable file mutation. It is
not an immutable filesystem snapshot, global storage reservation, filesystem
sandbox, or adversarial metadata-tampering guarantee. Concurrent workloads
may consume available disk between checks; a separately enforced shared
quota/reservation remains necessary for hard global capacity guarantees.
Stable very large source files continue to obey configured operator limits
and free reserve; no-quota mode stays supported. No destructive garbage
collection or changes to SQL parsing/extraction were introduced.
The legacy `sources.copy_folder` path also has an independent pre-stat/read
risk; it is not the production streaming BlobStore path and remains a
separate compatibility-path audit item.

## Verification

Eight exact-source stdlib tests passed in memory with Python 3.12.16:
stable known bytes and digest, growth probe bounded before write, quota
and identity replacement before reading, shrink, per-write free reserve,
zero quota, post-stat identity, lease interruption and short writes.
No file writes, actual repository scans or network were used.

Extracting the actual patched BlobStore class from its reviewed source and
using mocked descriptors, growth scenario read only 8 bytes (7+1 probe),
wrote 0, removed its own pending file, and made no content-addressed
placement. Same-size substituted pathname read the original 7 bytes,
failed path identity verification, cleaned its pending file and made no
placement. This is exact-source mock evidence, not a real filesystem run.

Two additional synthetic writable-directory integration cases cover
real growth cleanup, quota rejection, dedupe preserving an already published
blob, and Linux rename/path replacement while the prior descriptor is open.
These require the installed source dependencies and a writable test
directory, and weren't run in the read-only review host. Run in the
parent's exact isolated test checkout:

```sh
python -m pytest -q tests/test_bounded_capture.py tests/test_runtime_safety.py
python -m pytest -q
```

No real application, employer source, secrets, external network scan,
hosted CI, package publishing or release deployment were performed.
