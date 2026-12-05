# Gate D implementation handoff

Gate D is an isolated diagnostic implementation. The v2 contract permits
complete coverage only after actual loader arming and every request, identity,
lifecycle, mapping, read and cleanup condition passes. Missing observations
remain inconclusive; a detected unsafe condition or failed probe remains
failed. The v1 implementation always reported incomplete loader coverage.
No exact-head hosted v2 device acceptance is recorded in this handoff.
This handoff establishes no runtime acceptance, Gate N acceptance, Next UID
proof, candidate promotion, release eligibility or signing authorization.

## Immutable boundaries and ownership

- Next receipt: `411f0712f1bd5eba79936657930f18ca1ade1b2e`. Its isolated
  Gate D planning boundary preserves A5 extracted-ELF rejection and the
  missing Next UID gate. It adopts no production `linkOnly` exception.
- Release review: `a195f295078423bb15cba2bf63e0b12ad0534da4`,
  `.trellis/tasks/12-02-toolchain-signing/research/g5-link-input-release-impact-review.md`,
  blob `6900192cfac786ba46d3ffdb255081c24ade7af7`. This is a research
  boundary, not a schema, Stage C or eligibility amendment.
- CPP native implementation: `f138b7c9395ef4ce8bfbc2d2b99cf79274288d83`,
  `feat(diagnostics): add isolated Gate D native probes`. The integration
  paths below describe the source handoff accompanying that native commit;
  their final integrated commit and hosted results must be recorded separately.
- CPP acquisition/inventory: `25e271c36a65720ca85591308a161666f6e93492`;
  diagnostic APK/app: `882fd52b014f37528c6bce9fc3177da3492b3b28`;
  device readback/verifier: `c5f4e0cc4a985643dfd605d5559f0c3ec3693864`;
  hosted integration: `a00142b9aee9161767e7dfd128887a3f94dac51a`.
  Each layer received independent source review. Execution acceptance remains
  with the exact-head hosted helper, package and device jobs.
- CPP owns native probes, original-input collection, the diagnostic APK and
  hosted evidence collection. Next owns the separate Next UID/Gate N runtime
  proof. Release owns its verifier, eligibility and official signing. The CPP
  coordinator owns PR 4 integration, commits, pushes and hosted validation.

## Entrypoints and source responsibilities

| Source | Contract |
| --- | --- |
| `.github/workflows/android-link-input-diagnostic.yml` | Reusable or standalone diagnostic workflow; package and D1/D2 device jobs. `app-installers.yml` calls it after native production. |
| `tool/ci/gate_d/acquire.py`, `job_id.sh` | Bind actual checkout, current run/attempt, successful native jobs and exact upload ID/digest/size before accepting downloaded package bytes. Parent-run completion is not required. |
| `tool/ci/gate_d/collect_inputs.py`, `gate_d_input_package.py`, `gate_d_input_formats.py` | Validate full original package/checksum inventory and retain original resource, ELF and linker-input facts. |
| `native/toolchain/gate_d/build.sh`, `prepare-mapped.py`, `mapping.c`, `trace.c` | Build the unchanged baseline driver, narrowly mapped diagnostic driver and trace wrapper for both ABIs. Only the five declared CRT/stub links use the mapped adapter. |
| `tool/ci/gate_d/stage_apk.py` | Stage exact original bytes, record implementation sources, inspect native roles and compare originals, staged files and final APK members. |
| `android/toolchain-diagnostics/` | Standalone debug/test-only Gradle root; no production receiver or release variant. |
| `tool/ci/gate_d/run_device.sh`, `verify_device.py` | Install the supplied fixture, invoke app instrumentation, read private evidence and independently verify its identity and limits. |

The Java directory is
`android/toolchain-diagnostics/src/main/java/com/azurekiln/qfli/cpp/linkdiagnostic/`.
`GateDInstrumentation.java` owns app-origin launches and receipts.
`DiagnosticFiles.java` owns confined files, byte identity and extraction.
`InputProfileReader.java` streams the complete original input profile.
`TraceEvidence.java` checks event semantics and preserves observed failures.

The application ID is `com.azurekiln.qfli.cpp.linkdiagnostic`; the exact
instrumentation component is
`com.azurekiln.qfli.cpp.linkdiagnostic/.GateDInstrumentation`.
Its APK has minSdk 24, targetSdk 36, `debuggable=true`, `testOnly=true`,
`extractNativeLibs=true` and `allowBackup=false`.

Native build entrypoint:

```text
bash native/toolchain/gate_d/build.sh <ndk-root> <fresh-dual-ABI-output-dir>
```

The app launches the wrapper from its installed `nativeLibraryDir` using
exactly 13 argv entries, including argv[0]:

```text
<nativeLibraryDir>/libqfli_gate_d_trace.so
  --driver <nativeLibraryDir>/libqfli_toolchain.so
  --request <absolute-private-request.json>
  --trace <absolute-fresh-trace.json>
  --stdout <absolute-fresh-driver.jsonl>
  --stderr <absolute-fresh-driver.stderr>
  --timeout-ms 120000
```

For `mapped`, replace only the driver basename with
`libqfli_gate_d_mapped.so`. The six option/value pairs occur once each. All
five paths are absolute and distinct. The underlying driver still accepts
exactly `--qfli-request <request.json>`. Wrapper exit 2
means admission failure, 3 means retained incomplete evidence, and 4 means
trace finalization failed. A startup-root exit 126 without observed driver
exec is observer/startup evidence, not proof that the driver failed.

## Package and evidence contract

Each of `arm64-v8a` and `x86_64` contains exactly 12 native files:

- Four original native files: `libqfli_clang.so`, `libqfli-ld.lld-.so`,
  `libqfli_executor.so`, `libc++_shared.so`.
- Five byte-preserved link inputs: `libqfli_link_crtbegin.so`,
  `libqfli_link_crtend.so`, `libqfli_link_stub_libc.so`,
  `libqfli_link_stub_libm.so`, `libqfli_link_stub_libdl.so`.
- Three diagnostic PIEs: `libqfli_toolchain.so`,
  `libqfli_gate_d_mapped.so`, `libqfli_gate_d_trace.so`.

Retain `assets/qfli_toolchain/<abi>.zip`,
`assets/gate-d/input-profiles/<abi>.json` and
`assets/gate-d/driver-profile.json`. Repackaging, stripping, relinking or
rewrapping original inputs must not substitute for their original bytes.
ARM64 supplies build/static/package evidence only.

Schemas are `gate-d-producer/1`, `gate-d-input-profile/1`,
`gate-d-driver-profile/1`, `gate-d-stage-evidence/1`,
`gate-d-apk-evidence/1`, `gate-d-load-trace/2`,
`gate-d-device-receipt/1` and `gate-d-device-runner-result/1`.
The trace contains `variant`, observed `process` identity, ordered `events`,
typed `coverage`, `complete`, `incompleteReason` and `reasons`. Loader
requests are emitted only after verified hardware breakpoint arming and
entrypoint discrimination for `__loader_dlopen` and
`__loader_android_dlopen_ext`; requests are observations, not load success.
Its coverage boundary is conditional on every armed tracee and all lifecycle,
map, read, identity and cleanup checks:

```json
{
  "coverage": {
    "load": true,
    "mechanism": "ptrace-syscall+hardware-loader-entry",
    "loadScope": "__loader_dlopen+__loader_android_dlopen_ext"
  },
  "complete": true
}
```

The excerpt shows the successful shape only. Any failed arm, missing request,
PID reuse, lifecycle gap, map/read/identity error, cleanup failure or observer
limit sets `load` or `complete` false with explicit reasons. Requests do not
prove successful loads, and unsupported observation remains inconclusive.

Raw trace retention and hashing are bounded at **128 MiB**; semantic JSON
parsing is bounded separately at **32 MiB**. A retained larger trace remains
inconclusive. Native events are capped at 250,000. Complete input profiles
are bounded at **512 MiB** in collection/staging, app streaming and hosted
verification. The 32 MiB Java general JSON limit does not replace that
separate input-profile limit.

## Hosted acceptance and outstanding evidence

The device entrypoint is
`bash tool/ci/gate_d/run_device.sh D1|D2 <signed-debug-apk> <fresh-evidence-dir>`.
D1 requires x86_64 API 29 and observed 4096-byte pages. D2 requires x86_64
API 35 or later and observed 16384-byte pages. App instrumentation launches
the driver; `run-as` only reads evidence. Each device covers baseline/mapped
times C/C++, for four cases, with a fresh 32-character hex challenge.

Acceptance must bind the actual checkout independently from the API run head,
the same run/attempt, distinct native/package/device job identities, exact
artifact uploads and original/stage/APK/installed byte identities. Reject
substituted sources, old attempts, changed bytes, undeclared files and forged
positive coverage. Preserve valid unsafe observations even if a later row is
malformed; missing/truncated evidence must not become PASS. Unconfirmed
descendant cleanup blocks subsequent app launches.

Passing helper, build or package jobs cannot convert source evidence into
device acceptance. The coordinator must record the integrated source SHA,
exact run/attempt/job conclusions and retained evidence after hosted
execution. No such Gate D execution PASS is recorded by this handoff.

The coordinator's historical Linux NAPI receipt is separate: source
`a44aeacb88392dd0159f32dd6ac2b867412cc5b4`, run `47344381842`,
job `145085948334`, conclusion **SUCCESS**, completed
`2026-12-04T14:51:37Z`. The parent run conclusion is **CANCELLED**.
That successful job is not an all-green parent run or Gate D/device receipt.

Only this handoff file was written for this assignment. Source and Git
metadata were read; no local build, test, lint, analysis, hash computation,
installation or artifact download was performed. Other agents' files remain
under their owners. The coordinator owns publication and hosted checks.
