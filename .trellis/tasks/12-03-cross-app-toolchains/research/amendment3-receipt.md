# Canonical bytes and request amendment receipt

The coordinator read these exact Next Git objects on December 3, 2026:

- Commit: `2ceb001003b4185b01544242116bb7fb0d07e1e4`.
- Design blob: `8117175f49c174d190b340e29d4851a4bc8dba34`.
- Task root: `.trellis/tasks/12-02-cross-app-toolchains/`.
- Files: `design.md`, `implement.md`,
  `research/amendment3-review-receipt.md` and
  `research/capability-canonical-vectors.json`.
- Predecessor: `9e74ae678acf87573700161c38bc83e4aa09334f`.

## Adopted boundaries

1. Capability canonicalization recursively escapes keys and values, orders
   decoded keys by Unicode scalar value and preserves array order. It emits
   no BOM or final LF and performs no Unicode normalization. The four frozen
   primitive vectors define exact bytes and digests. Core owns the canonical
   generator and its hosted execution proof; CPP does not invent that API.
2. Query descriptors require nonempty unique statement/script queryModes.
   Other actions forbid that field, including CPP compile and run.
3. A request lease ABI must equal the driver's compiled ABI before acceptance.
   Derive the ABI from the compiled target, without environment overrides,
   additional wire keys or a test-only process interface.
4. Valid escaped U+0000 survives request JSON syntax parsing. Validate decoded
   string lengths explicitly. Semantic entry and argv reject NUL after
   accepted, with bad_request. Protocol, session and lease strings still
   require valid correlation before acceptance. Capability strings forbid NUL.

The initial assignments were p2 request parsing, p3 request/event fixtures,
p6 event serialization, p8 capability review and p9 workflow integration.
Current ownership and subsequent explicit transfers are recorded in
`implement.md`. They preserve the reviewed source-only, single-entry,
empty-options action scope.

Snapshot, lease value bounds, OHOS and release records remain unchanged.
Core S3 and Next UID harness/uploader/verifier green implementation pins are
still external prerequisites. HTTP preview, preserved-binary acquisition,
ELF link-time assets and signature classification remain separate reviews.
This source receipt is not implementation, runtime, device or release proof.

## Evidence distinction

The link-input collector will inspect native run `46815303681` by exact
artifact IDs and archive digests on a hosted runner. That PR-triggered run
checked out the merge ref. Its API head SHA must not be represented as the
built source commit. The archive build manifest and authenticated checkout
evidence must establish the actual source identity before any stronger claim.
