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

The preceding list is the December 3 snapshot. The December 4 receipts below
supersede its pending implementation status. All changes remain on PR 4;
source/package checks do not establish release or Next-UID acceptance.

## Hosted progress and remaining gates on December 4, 2026

- `b04d963861be32c7b8a1f348823f64666e889074` published the source fixes and
  amendment-5/historical ELF receipt. Run `47263648190` passed Python,
  Flutter, actionlint and both historical inventory jobs. APK smoke rejected
  AAPT's numeric-only output, and the public process fixture could not find
  GCC's transitive assembler under the production sanitized PATH. The run
  was later cancelled by the successor push; cancelled mobile jobs are not
  additional compiler failures or successful package evidence.
- `aa6772ce9aa1e1cca1fe0e8a89be379f6174d2ba` records the driver and startup
  code-specs. `726ea5181fcd5a26489817f4f67d2b3d3882490e` pins fixture-only
  assembler/linker lookup with GCC `-B`, without changing production PATH.
- At `726ea51`, run `47275643206` attempt 1 passed Python job
  `144848798127` and driver/utility job `144848924454`. p9 streamed the public
  process result: `Ran 34 tests in 25.131s`, `OK`. Host and both Android ABI
  compilation/ELF-inspection steps also passed. The complete installer run
  is a separate gate. The AAPT literal-mode correction remains in progress.
- Core source acceptance is delivered at
  `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`, with owner receipt
  `0fff0893c8faee2d2a6f72d5c703d5d9acdbe74a`. The coordinator read its exact
  API/receipt blobs. This authorizes no dependency pin wave; CPP integration
  remains unimplemented. See `research/release-gate-handoff.md`.
- Next retained the no-ELF data rule. `research/elf-data-decision.md` records
  the CPP producer investigation and required link-only dependency decisions.
  Historical ZIPs remain ineligible. No CRT wrapping, stub relocation or
  missing-input deletion is adopted.
- Public classifier transport is delivered, but its canonical inventory
  adapter remains unadopted. Next's final audit at `5fd42d5` reports no
  accepted harness, reusable gate, uploader/verifier or API29/real-16-KiB
  app-origin runtime receipt. Candidate/gate/promotion wiring stays pending.

Remaining order: finish the AAPT correction and exact-head source/package
CI; receive the link-only dependency model and implement a complete eligible
producer; coordinate Core integration without an unauthorized dependency wave;
receive and integrate the actual Next/release implementation pins; then run
all acceptance gates before merge and branch/worktree closure.
