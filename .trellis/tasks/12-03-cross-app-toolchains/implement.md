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
| p2 | New Android native action driver and its private source helpers |
| p3 | New driver contract/process tests; no driver or workflow edits |
| p4 | Independent `android/toolchain-extension/` source project |
| p5 | Hosted link-time ELF evidence collector and research receipt |
| p6 | Android event writer; OHOS adapter after approved Core handoff |
| p7 | Release record/writer handoff review; later isolated receipt helpers |
| p8 | Canonical capability semantic review and cross-platform evidence |
| p9 | Focused hosted workflow integration after source interfaces stabilize |
| coordinator | Staging helper/tests, task/specs, API decisions, Git/PR/CI and pins |

Workers do not stage, commit, push or run local checks. Independent reviews use
source and Git metadata. Only hosted runs execute parsers, tests and builds.
The coordinator transfers ownership explicitly before overlapping edits.
