# C++ cross-app toolchains

The user approved this task and implementation on December 3, 2026 after the
product rollout closed. Base main is `c76e77028219d4eda1c757cd6d04d8b82c6047bc`.
Application run `46876342099` attempt 2 and records run `46876350012` succeeded.
The original checkout retains only user-owned untracked `icon/`.

## Normative contract

Read exact Git objects in `azurekiln2333/qflistudio-next` at amendment 6 commit
`b3c53351fd01cc3dd6996aa910e9bbbaa302098d`, under
`.trellis/tasks/12-02-cross-app-toolchains/`: `design.md`, `implement.md`,
`research/capability-matrix.md` and the five `release-gate/next-gate-*` files.
Amendment 6 adds a JSON product routing exception and JSON-owned A47 checks.
It preserves CPP behavior, A1–A46, public protocol and release-record shapes.
Future producer records use the current amendment-6 `contractSha`.
Amendment 5 defines the decoded request and echoed lease package grammar:
ASCII dotted letter-leading segments, with 3..223 decoded UTF-8 bytes.
Syntax, installed identity, correlation and action semantics remain separate.
Amendment 4 defines decoded opaque ASCII engine, archive and artifact IDs.
Amendment 3 adds canonical string bytes, queryModes restrictions, compiled-ABI
lease equality and post-accept semantic NUL rejection. Amendment 2's parser
and private snapshot rules otherwise remain in force. OHOS, runtime and
release-record rules are unchanged. Examples are synthetic. See
`research/amendment6-receipt.md` for the current exact read receipt and
`research/amendment5-receipt.md` for the retained package-name requirements.
The contract commit is not a green Core, Next harness or verifier implementation.
Report conflicts to w6D:p1 before changing any schema.

## Required behavior

1. Build an actual Android PIE `libqfli_toolchain.so` for arm64-v8a and x86_64.
   Accept exactly `--qfli-request <request.json>` and implement bounded compile
   and run actions with typed outputs, finite input and truthful terminal status.
   Initial inputs are source-only; prior-artifact input mapping is not advertised.
   Preserve the current app executor; the new driver inherits Next supervision.
2. Reuse the same pinned Clang, LLD, C++ runtime and data payload as the app.
   Do not rebuild LLVM in the extension APK job or rename an FFI library.
3. Produce one independent pure Android universal APK with package
   `com.azurekiln.qfli.cpp.toolchain`, both ABIs, native extraction, no permissions
   or components, verified metadata and actual ELF/ZIP 16 KiB alignment.
4. Maintain one canonical dual-platform capability source. Advertise only
   implemented and accepted actions; commands remain empty without real CLI
   adapters and parser-parity evidence. OHOS uses LLVM/WASI and WasmEdge,
   not native OHOS machine-code execution.
5. Integrate the exact green Core codec/catalog/shared OHOS receiver when its
   owner supplies the implementation receipt. Preserve authenticated system
   Want identity, bounded transfer, generation/busy/cancel, finite stdin and
   independent 15-minute output grants. Preserve editor runtime behavior.
6. Extend the existing application producer with amendment 1 candidate, Next
   gate and promotion jobs. Bind immutable repository/source/run/attempt and
   archive/member hashes. Only a valid Next-UID gate permits final promotion.
7. Add only the frozen four-key `androidToolchain` release entry, retaining all
   existing app Android/OHOS fields. Central release performs official signing.

## Acceptance

- Host checks cover malformed/untrusted envelopes, trusted semantic errors,
  closed schemas, finite input, Unicode and output limits, path confinement,
  no-execution compile, typed artifact hashes, process inheritance and cleanup.
- Hosted package checks cover merged manifest, both ABI inventories, actual
  PIE roles, dependencies, hashes and 16 KiB ELF/ZIP alignment.
- Next-owned two-APK probes execute from Next UID on API 29/4 KiB and API 35+
  x86_64/16 KiB. Every advertised action passes; package checks are not proof.
- Approved immutable Core/Next/upload/verifier/test pins and authenticated
  same-attempt receipts are mandatory before eligibility or release claims.
- All code/workflow changes go through PR and exact-head all-green workflows.
  Record source SHA, run IDs/attempts, jobs, artifacts and actual proof limits.
- After merge and main acceptance, recycle worktrees and retain only main refs.

## Execution policy

Local work is source/document edits, read-only text/Git/API inspection, Git
operations and Herdr coordination. No local executable validation, dependency
installation, builds, emulators or artifact downloads. Keep temporary material
under the assigned Temp path and recycle it without deletion. Each coherent
change is committed and pushed by the coordinator with explicit path ownership.
