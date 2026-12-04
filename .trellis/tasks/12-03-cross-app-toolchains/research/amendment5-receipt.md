# Lease package-name amendment receipt

The coordinator and p8 read the immutable Next objects on December 4, 2026:

- Commit: `67b384e0be946af43796852ceb920f15ee0b5c42`.
- Root: `.trellis/tasks/12-02-cross-app-toolchains/`.
- `design.md`: `40c81bc0e2da3c9339ecaab8c0069627d92c637a`.
- `implement.md`: `cc147c9026accc8ce5632305d81b9c73c28178cc`.
- `research/amendment5-review-receipt.md`:
  `2a0be7a9317f6caf8ad8f40047a21e12ffec86a0`.
- Predecessor: `bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd`.

The request and echoed lease `packageName` must fullmatch
`[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+` after JSON decoding,
with 3..223 UTF-8 bytes inclusive. Preserve case and exact decoded identity.
Do not trim, normalize, percent-decode, truncate or apply a catalog allowlist
inside the generic request parser. Invalid syntax rejects before `accepted`.
A valid different package remains correlatable and is echoed exactly; Next
owns prelaunch catalog/installed-identity checks, and Core/Next owns comparison
against the expected accepted lease. Later semantic errors remain correlated.

At CPP `86080d195641e994609debbf6468a6234273c24d`, source review found the
request parser allowed up to 255 bytes while the accepted writer allowed only
128. The assigned correction makes both cover the frozen 223-byte boundary.
Hosted A46 tests must cover decoded escapes, exact echoes, invalid envelopes,
case distinctions and boundary lengths. The fixed CPP package requirement in
the stager and APK verifier remains `com.azurekiln.qfli.cpp.toolchain`.

Amendment 4 opaque IDs, snapshot limits, OHOS, release records and the separate
200-character `testApk.applicationId` limit are unchanged. Source-only
single-entry compile/run with absent or empty options remains the CPP scope.
No new field, error code, schema, command or artifact-input route is adopted.

This is a contract read receipt, not hosted implementation or device evidence.
Core S3 and actual Next-UID gate/uploader/verifier green pins remain separate
owner handoffs. Signature classification at
`3ae0f5b7648df0f3585cbdbb6fb2243b135383d2` remains separately accepted.
HTTP preview, preserved acquisition and canonical ZIP proposals are unadopted.
ELF-bearing data still fails the asset rule; this amendment supplies no waiver.
