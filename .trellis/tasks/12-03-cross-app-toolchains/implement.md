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
  API/receipt blobs. A subsequent explicit owner decision authorizes CPP-only
  pin advancement and hosted source sync/canonicalizer at that exact source.
  Other repositories' dependency pins are outside this authorization. The final
  archived Core receipt is `d45a0415`, blob
  `5da314cd7c215c78ec9eb5e05e557833b28ea54f`; it is not the implementation pin.
- Next retained the no-ELF data rule. `research/elf-data-decision.md` records
  the CPP producer investigation and required link-only dependency decisions.
  Historical ZIPs remain ineligible. No CRT wrapping, stub relocation or
  missing-input deletion is adopted.
- Public classifier transport is delivered, but its canonical inventory
  adapter remains unadopted. Next's final audit at `5fd42d5` reports no
  accepted harness, reusable gate, uploader/verifier or API29/real-16-KiB
  app-origin runtime receipt. Candidate/gate/promotion wiring stays pending.

Remaining order: complete the corrected AAPT exact-head source/package CI;
integrate and validate the approved CPP Core pin/native/ArkTS changes;
run the separately authorized isolated Gate D diagnostics, then receive the
link-only dependency decision before implementing an eligible producer;
receive and integrate the actual Next/release implementation pins; then run
all acceptance gates before merge and branch/worktree closure.

### Current source and ownership checkpoint

- `58cb739` contains the reviewed strict AAPT1 `dump --values resources` fix.
  At `befb34a`, helper job `144917637182` passed 323 tests and driver job
  `144917773600` passed 58 utility and 34 process tests in run `47296546674`.
  APK smoke `144917773586` failed Maven HTTP429 before assembly. The parent
  eventually cancelled on a successor push; cancelled mobile jobs are not passes.
- `4b01e5dd8b59f0bc643d7862269cf834f3dd0d6a` commits p6's private native
  interop lifecycle, real-worker regression source and code-spec. Independent
  read-only review passed after two race reports were retracted upon tracing
  strong-reference and launched-lease fences. Hosted execution is still required.
- `01183526d47731a063be1ebccd723aab3efb7332` commits the independently
  reviewed runtime adapter, editor reservation changes and CJS suite.
  The suite's `beforeExit` guard fails if its async tests never settle.
- `562c3a29dd553c3e16652ab75b3af401b72aaff3` advances CPP's Core pin and
  adds hosted source provenance, real SDK compilation and canonicalizer gates.
  Application `47335465023` attempt 1 passed Python job `145049759768`
  and actionlint `145049760295`; these results cover the first two checks only.
- At `2f0125e`, Application `47327954125` attempt 1, smoke job `145024398210`,
  assembled the release APK in 19 seconds. The strict package checker then
  rejected its DEX entry. This failure occurred after dependency resolution.
  Portable host job `145026049825` verified and extracted its dependencies.
  A newer PR run cancelled the library build before the NAPI regression ran.
- `research/ohos-os-port-evidence.md` records p2's primary-source handoff and
  Core's exact unsupported grant verdict. Production Ability/actions remain
  unpublished until real ordinary-app revoke/recovery is resolved by the owners.
- The OS receipt is committed at
  `db7a04a341e9db82744840cf83c352b69897f106`, blob
  `b00c2737c4d6c6422e00aa0923cf7f67723a6008`. Next's owner review at
  `209aaa793e80914ac02382eb03479066d70074e8`, path
  `.trellis/tasks/12-02-cross-app-toolchains/research/ohos-grant-revoke-owner-gate-review.md`,
  blob `91f69ac8bcb6b07105dda1caaefd26bdcbe92b3d`, cites that exact receipt.
  Core confirmed no source/contract/enum change. Its final documentation head
  `d45a0415cc66f6a1a6b455c81235efbbeb464103` passed Core `47303390808` and
  consumer `47303390832`; accepted implementation `97cad7ed` is unchanged.
- Next `411f0712f1bd5eba79936657930f18ca1ade1b2e` authorizes isolated Gate D
  diagnostic planning only. A5 no-ELF-assets rejection and missing NextUID gates
  remain unchanged; no proposed linkOnly schema is adopted.

### Isolated diagnostic integration checkpoint

- Android native-only extension R8 correction `a44aeac` passed synthetic APK
  job `145084842773` in run `47344381842`. That run also passed the cold Linux
  actual-worker NAPI job `145085948334` at `2026-12-04T14:51:37Z`. The parent
  was cancelled by a later push. These are bounded historical job receipts.
- Gate D source layers are committed as `f138b7c` (native), `25e271c`
  (acquisition/inventory), `882fd52` (staging/app), `c5f4e0c` (device evidence)
  and `a00142b` (hosted workflow). Each layer passed independent source review.
  Helper, native build, package and D1/D2 execution require hosted acceptance.
- Direct PR execution covers the isolated helper regressions. Application
  execution supplies current native packages for strict same-attempt acquisition,
  then packages the app and invokes ordinary-app D1/D2 probes. Interrupted
  instrumentation still recovers saved evidence, including empty terminal logs.
- The tracer emits `gate-d-load-trace/2` hardware-loader-entry requests for
  `__loader_dlopen` and `__loader_android_dlopen_ext`. Coverage and
  completeness remain conditional on every armed tracee, request, executable,
  map, read, identity and cleanup fence. Device inconclusive/failed results
  fail the workflow and retain evidence. They cannot establish Gate N.
- `research/gate-d-implementation-handoff.md` records exact owner revisions,
  schemas, source responsibilities and limits. Production OHOS grant publication,
  A5 ELF rejection and missing external acceptance gates are unchanged.
