# Implementation and hosted validation

1. Publish the approved task and frozen-contract receipt on the feature branch.
2. Integrate independent driver, test, Gradle and staging changes as separately
   reviewed commits. Read status before staging explicit paths; push each.
3. Run hosted host/NDK/package checks in the existing producer through PR.
   Preserve current product packaging and all existing tests.
4. Receive exact green Core generator/receiver APIs and Next gate implementation
   pins; record immutable receipts, then wire language resources and receiver.
5. Wire reviewed candidate/gate/promote output chains and exact four-key manifest
   addition. Require all contract and attestation negative cases on hosted CI.
6. Fix concrete failures through reviewed source changes. Record real execution
   evidence separately from source/package checks and OHOS device-only gaps.
7. Merge only exact-head green PR, verify main, archive, recycle and remove refs.

## Ownership

| Owner | Exclusive write responsibility after assignment |
|---|---|
| p2 | Request utility held at e14e638; two staging/capability review notes |
| complete_utility_tests | Utility suite held at 27a5767; new explicit process suite and its isolated fixtures |
| p4 | APK verifier and focused synthetic tests; standalone Gradle slice complete |
| p5 | Hosted link-time ELF evidence collector and research receipt |
| complete_android_driver | Android action driver and private files/SHA helpers; event writer complete |
| p7 | Release record/writer handoff review; later isolated receipt helpers |
| bound_staging_archives | Bounded archive correction held at cbe5e3d after independent source review |
| p9 | Focused hosted workflow integration after source interfaces stabilize |
| coordinator | Task/specs, API decisions, ownership, Git/PR/CI and pins |

Workers do not stage, commit, push or run local checks. Independent reviews use
source and Git metadata. Only hosted runs execute parsers, tests and builds.
The coordinator transfers ownership explicitly before overlapping edits.

Pi p3, p6 and p8 stopped writing after provider failures. Their transferred
source paths belong to the named isolated workers above. Pi p4 was restarted
with a complete assignment after a socket disconnect. Reviews begin only after
the assigned owner reports a completed freeze and exact paths.

## Hosted progress on December 3, 2026

- `2e30f667589886297fbdebbd45af32d1cd2d11f2`: application PR run
  `47045418056`, attempt 1, Python helper job `144043876915` passed 180 tests.
  Actionlint and Flutter jobs passed. Native run `47045418070` succeeded.
- `c6b8880b6eec640ade314e37752426af7bfa36dc`: application PR run
  `47051628884`, attempt 1, failed at Python job `144064739101`: 265 tests,
  46 failures and 8 errors in the APK verifier suite. Link-input inspection was
  skipped, so this run supplies no ELF member hashes. Native run `47051628414`
  succeeded.
- `27a5767` adds the explicitly invoked request/event utility suite. Its
  independent source review passed; it makes no driver-process claim.
- `cbe5e3d` bounds declared and actual ZIP expansion. Its two-file independent
  source review passed; hosted acceptance remains pending.
- `fdd7b2f` wires strict host and both-ABI utility compilation plus
  `python3 -I -B tool/ci/test_android_toolchain_driver.py -v` on hosted Linux.
- `b7520ed` separates the external `assetsVersion` metadata key from the local
  `assets_version` staging adapter. APK fixture/Gradle/signing-block corrections
  are the next owned verifier change.

All changes remain on PR 4. Production-driver process checks, actual standalone
Gradle packaging, historical ELF-member inspection and the external Core/Next
implementation pins remain outstanding. None of these source reviews supplies
release eligibility, a Next-UID runtime receipt or signing authorization.
