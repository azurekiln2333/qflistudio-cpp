# OHOS language adapter plan

## Status and authority

Core S3 source acceptance is delivered. On December 4 the owner explicitly
approved CPP-only adoption of the accepted source and hosted sync/canonicalizer.
CPP committed the native lifecycle at `4b01e5d`, the reviewed private adapter
at `0118352` and the hosted Core integration at `562c3a2`. Hosted validation
is in progress. Production receiver publication requires a working grant port.

- CPP source baseline for this update:
  `58cb73955b09004c45addd6f2722d20c686cee1b`, PR 4.
- Current normative Next amendment 5:
  `67b384e0be946af43796852ceb920f15ee0b5c42`, under
  `.trellis/tasks/12-02-cross-app-toolchains/`. Earlier unaffected OHOS,
  runtime and release-record rules remain in force. Examples are synthetic.
- Accepted Core implementation:
  `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`, merged through Core PR 5.
- Core archived receipt commit, not the implementation:
  `d45a0415cc66f6a1a6b455c81235efbbeb464103`, path
  `.trellis/tasks/archive/2026-12/12-03-cross-app-toolchains/research/accepted-merge-receipt.md`,
  blob `5da314cd7c215c78ec9eb5e05e557833b28ea54f`. Its earlier receipt was
  `0fff0893c8faee2d2a6f72d5c703d5d9acdbe74a`, blob
  `2adbaa469ba2178c3a903ff133572d4a7ddf1ad5`.

Receipt lines 16-18 record Core run `47254204593`, attempt 1, all nine jobs
successful, and consumer run `47254204633`, attempt 1, both jobs successful.
Both runs identify the accepted merge. Receipt lines 22-30 distinguish source,
synchronization, Dart/Node tests, genuine ArkTS compilation and consumer smoke
acceptance from OS identity, URI grants, runtime cleanup, device execution,
signing and promotion. The receipt supersedes historical pending-acceptance
statements in the guide at that implementation revision.

The separate owner approval advances CPP's hosted Core pin from
`8e031313ffc8d531c5a6b4d131f721f35da04c86` to accepted `97cad7ed`, including all
seven checkouts and the helper guard. `pubspec.yaml:13-14` still uses the sibling
path. This is CPP-only authorization, not another repository's pin wave. Genuine
selected-SDK compilation, provenance, signatures/correlation, canonical bytes,
full PR CI and exact-main verification remain required before closure.
See `ohos-os-port-evidence.md` for the unresolved real grant/revoke port and
API26-versus-target24 evidence; a successful compile does not resolve that gate.

All Core file references below mean the accepted implementation above. All CPP
file references mean the stated CPP baseline. Report wire/schema conflicts to
the coordinator before changing semantics.

## Delivered Core interfaces and synchronization

The public Dart barrel is
`package:qfli_studio_core/interop/interop_toolchain.dart` (`lib/interop/interop_toolchain.dart:8-15`).
The OHOS source barrel is `interop/ohos/receiver/v1/index.ets:1-19`, exporting
`createInteropReceiverHost(ports: ReceiverPorts)` and the typed request,
identity, preparation, runtime, grant and lifecycle interfaces. These are
actual delivered symbols, not proposed CPP APIs.

`tool/interop/sync_ohos_receiver.py:19-22,60-102,125-139` reads committed Git
blobs at an explicit full `--core-ref` and appends `interop/shared/core` to
`--consumer-root`. For CPP, the consumer root is
`ohos/entry/src/main/ets`, so the compiled destination is
`ohos/entry/src/main/ets/interop/shared/core/`, not a repository-root staging
copy. The Core SDK fixture uses the same ETS layout
(`tool/interop/compile_receiver_arkts.sh:153-155`).

The shared set contains ten unchanged modules: `capability_codec.ets`,
`event_writer.ets`, `identity.ets`, `index.ets`, `payload_grants.ets`,
`receiver_host.ets`, `request_codec.ets`, `session_registry.ets`,
`strict_json.ets` and `types.ets`. Keep CPP adapters outside that directory.
The destination also contains `CORE-SOURCE-MANIFEST.json` and
`CORE-SOURCE.sha256`. The manifest records the full source revision, source
path and sorted file path/length/SHA-256 records. Its exact-byte digest is
`075d71ab737c731414a804c094583484210efeb0ddd045df2e9f045a68c497de`, as
published in receipt line 22, not recomputed in this update. The provenance
digest has a final LF. Sync refuses unexpected files and never deletes them.

The delivered capability producer is
`tool/interop/canonicalize_capabilities.dart`, with `--input`, `--output`,
`--digest-output` and optional `--check`. It calls production
`ToolchainCapabilities.decode` and emits canonical UTF-8 plus exactly 64
lowercase ASCII digest bytes, neither LF-terminated (`:7-19,115-152`). Its
runner guard requires actual GitHub-hosted Actions execution (`:45-54`).
After authorized integration, use one authored `toolchain/capabilities.json`
and package identical canonical bytes for Android and OHOS. Do not run the
producer or synchronization tool locally. This update publishes no resources.

## Additive Ability and authenticated Want boundary

Add `ohos/entry/src/main/ets/interop/InteropAbility.ets` and its exported
request skill in `ohos/entry/src/main/module.json5`. Keep
`entryability/EntryAbility.ets` unchanged: its Flutter engine and native
channel registration at lines 42-60 remain the editor route. The current
module declares only that home Ability (`module.json5:14-40`).

Routing is source-defined, not an open choice:

- CPP receiver: `com.azurekiln.qfli.cpp` / `InteropAbility`.
- Fixed Studio reply: `com.azurekiln.qflistudio` / `InteropBridgeAbility`,
  action `action.system.qfli.interop.event`.
- Request action: `action.system.qfli.interop.request`, type `application/zip`.

Core `lib/interop/interop_targets.dart:33-60` defines the receiver and fixed
reply. Next at amendment 5, `ohos/entry/src/main/ets/interop/StudioInterop.ets:18,342-352`,
imports `wantConstant` from `@kit.AbilityKit` and uses
`wantConstant.Flags.FLAG_AUTH_READ_URI_PERMISSION`. Bind grant checks to the
actual pinned CPP SDK constant, never a guessed numeric flag. This existing
Next transport is routing/SDK-usage evidence, not a revision-1 execution
receipt or a payload template; use Core's current codec for envelope fields.

Map the additive Ability's `onCreate` and `onNewWant` Wants to Core
`onColdStart` and `onWarmWant`. Keep authenticated cancel on Core's control
path, with `requestCancel` available for explicit control entry. Signal
`onReady` only for actual receiver readiness; waiting consumes the original
deadline. Use `dispose` for owned receiver teardown, not focus/pause or editor
listener disposal (`types.ets:248-255`; `receiver_host.ets:32-49`).

Pass `ReceiverWantEnvelope.parameters` as a `ReadonlyMap`, preserving native
scalar types and actual OS-injected `ohos.aafwk.param.callerBundleName`,
`ohos.aafwk.param.callerUid` and `ohos.aafwk.param.callerToken`. Core normalizes
them but cannot establish OS provenance. Authentication must precede pending
replacement, busy/cancel mutation, URI work and replies. Never substitute
`callerBundle`, lifecycle IPC caller identity or protocol `sessionToken` for
those system fields. Use a fixed reply destination, never one selected by a
Want (`identity.ets:3-24`; `receiver_host.ets:82-109`). The frozen Next design
at lines 1214-1262 supplies the system-Want provenance and lifecycle authority.

## Bounded project staging and OS ports

CPP supplies real `ReceiverPorts`: receiver bundle, fixed Studio action, clock,
SHA-256, bounded self identity/version lookup, capabilities, real read-grant
checking, stage creation, runtime mapping, fixed reply and grant storage
(`types.ets:222-242`). Core owns their validation and session policy, not the
OS implementations. Identity reads without preparation control must also be
bounded (`docs/interop-toolchains.md:279`).

`createStage`, `readArchive`, `materialize` and `prepareInput` share the
admission-owned `ReceiverPreparationControl` with `deadlineMs`, `stopReason()`
and `onStop`. Readiness, identity, copying and preparation consume the same
monotonic deadline. Settle each preparation Promise only after its actual I/O
quiesces. A stop-signal race that leaves I/O running is not cleanup. Clean
partial allocations before stage creation rejects, or return an owned stage
for Core to release (`types.ets:110-114,148-162`; guide lines 267-292).

Bound untrusted URI copy buffers, transport bytes, ZIP metadata and declared
and actual expansion before allocating the returned entry array. Enforce the
frozen 64-file / 262144-decoded-byte input limits while reading. Return bounded
inventory and entry bytes without filesystem extraction or following links;
Core validates regular entries, paths, counts and exact content before
`materialize` (`request_codec.ets:12-13`; `receiver_host.ets:178-201`). Do not
reuse the signed toolchain archive's decompression path as an untrusted project
parser. Internal transport ceilings add no wire fields or schema exceptions.

Stage `release(): Promise<boolean>` is idempotent and uncancelled. It releases
the input URI grant, finite input and complete stage only after active I/O and
runtime use have stopped. Failed or unconfirmed cleanup retains busy ownership.

## Actual runtime and existing seams

- `ohos/entry/src/main/cpp/CMakeLists.txt:22-29` builds
  `qfli_ohos_portable.cpp` and links the imported compiler and Wasm archives.
  The legacy `qfli_ohos_runner.cpp` is not this CMake target.
- User output targets LLVM 22/WASI and runs through the WasmEdge interpreter.
  Native OHOS executables, arbitrary native libraries and JIT are not the route.
- `qfli_ohos_portable.cpp:114` separates Project, Compiler and Program modes.
  Compiler mode calls `qfli_compiler_command` at lines 285-290 and does not enter
  the interpreter at lines 300-324. Program mode runs a previously staged module.
  Existing `run(handle,...)` compiles and runs; it is not compile-only.
- The typed project compiler accepts an explicit source array through
  `native/compiler/include/qfli_compiler.h:20-23`. Interop supplies only its
  selected entry. The command compiler at lines 33-40 is an app-local terminal
  seam, not permission to advertise CLI commands or nonempty interop options.
  Both avoid subprocesses and process-global cwd/stdio changes.
- `native/compiler/compiler.cpp:675-733` uses a pending module and publishes
  `program.wasm` only after successful linking and cancellation checks.
- `native/portable/include/qfli_wasm.h:15-28` borrows finite input/output FDs,
  accepts argv excluding argv[0], and requires joining before session destruction.
  `qfli_ohos_portable.cpp:322-324` already calls this argument-taking entry point.
- Existing NAPI declarations are in
  `ohos/entry/src/main/cpp/types/libqfli_ohos_runner/index.d.ts:25-40`.
  They expose no interop compile-only/output-publication operation or awaited
  cleanup result. Additive CPP native mapping is still required.

## Local adapter operations

### Approved action scope and compile-only

The approved initial boundary on **both Android and OHOS** is source-only,
**one selected `entry` translation unit**, options absent or empty, and argv
containing program arguments only. Snapshot-relative headers remain available.
Do not add source lists through fields, argv or environment variables. Multi-TU
dispatch and prior-artifact input remain deferred. These decisions are already
recorded in `research/capability-boundary.md:4-24,158-179`; they are not pending
Core choices. Preserve each transport's required envelope fields: OHOS still
uses its required canonical `optionsJson` string containing `{}`. This plan
does not import Android's `accepted` frame into OHOS final-only delivery.

Compile declares `stdinPolicy: "none"`. Pass the one validated canonical entry
to `qfli_compiler_compile` in a fresh private output directory, with the full
staged header snapshot available. Preserve C17/C++20 language selection. Do not
use the existing compile-and-run NAPI operation for compile-only, discover other
translation units, build a shell string or duplicate a main-function scanner.
The editor's multi-source selection behavior remains unchanged under
[the source-selection contract](../../../spec/backend/source-selection.md).

A successful OHOS compile produces a real `wasm-wasi` program with artifact
`abi: "none"` and `runMode: "vm"`; diagnostics and object-only output do not
satisfy it. Compilation never invokes user main. Publish no artifact after
failure or accepted cancellation, and never return stale output. Retain the
compiler's pending-publication and cancellation checks. The existing compiler
and interpreter C ABI needs no rewrite for this initial mapping.

### Run and finite input

Initial run compiles the same single source entry privately, then interprets
only that successful module. It does not accept a prior program artifact or an
arbitrary caller path. Its action mode is `vm`; commands remain empty.

Run declares `stdinPolicy: "request-preferred-project-input-file-fallback"`
on both platforms. Explicit request input, including an explicitly empty
value, takes precedence. Only absent request input falls back to the staged
project's `input.txt`; a missing fallback file means EOF. `stdinPresent` is a
native boolean, never inferred from byte length. False requires empty request
input. Core constructs `ReceiverFiniteInput` with the exact finite bytes,
fallback/overlay selection and `eof: true`
(`receiver_host.ets:203-217`; `types.ets:139-159`).

The current NAPI worker opens cwd/project `input.txt`, with `/dev/null` for a
missing file (`qfli_ohos_portable.cpp:300-310`). Add typed interop input
selection without changing that editor behavior. Use a receiver-owned finite
file/FD and never inherited/global stdin. The runtime borrows the FD until its
call returns. Core validates stdin at 4096 UTF-8 bytes without NUL, and argv at
64 strings, 4096 bytes each and 16384 bytes aggregate without NUL
(`request_codec.ets:121-133,203-208`). Native argv excludes argv[0]. The app-local
terminal's 4096-argument ceiling (`qfli_ohos_portable.cpp:594-602`) does not
replace these cross-app limits.

### Cancel, completion and bounded output

`ReceiverPorts.startRuntime(request, context)` returns a
`ReceiverRuntimeHandle` **synchronously**, before asynchronous toolchain/native
start. Register operation ownership and its stop latch before that return.
Fence delayed preparation and launch against stop, binding/generation and the
original deadline. Artifact publication is valid only from a later
continuation, after the handle has returned (`types.ets:164-172,237-239`).

`completion: Promise<ReceiverRuntimeOutcome>` reports actual exit/reason,
text and truncation. Separate
`stopAndRelease(reason): Promise<ReceiverStopOutcome>` reports truthful
`runtimeStopped` and `resourcesReleased` flags (`types.ets:121-135`). Core then
awaits stage release; only both flags and successful stage release establish
`confirmedStop`. Unconfirmed cleanup keeps Core's busy slot
(`receiver_host.ets:274-308`). Completion, a cancel return, destroy invocation,
UI focus/pause or a timer is not that confirmation.

Preserve native `RequestCancel` and session mutex/destruction ordering
(`qfli_ohos_portable.cpp:141-156`). Stop is idempotent and operation-owned.
Native currently destroys sessions, closes input/output writers and joins both
pipe readers before returning (`:342-348`), then attempts scratch cleanup before
exit (`:351-383`). `RemoveTreeAt` ignores removal errors (`:72-87`), and the
NAPI API has no awaited cleanup result. The additive interop path must expose
real teardown/owned-resource failures; do not translate an existing exit alone
into `resourcesReleased: true`.

Drain stdout/stderr independently and concurrently. Consume raw native chunks,
not editor `emitLines` (`QfliCNative.ets:315-327`), preserving newlines and
Unicode boundaries. The current NAPI threadsafe callback uses
`max_queue_size = 0` (`qfli_ohos_portable.cpp:468-471`). Add interop-specific
bounded queue/drain and retained-text handling, including early callbacks and
continued draining of discarded bytes after truncation. Queue pressure must
not lose stop/cleanup completion or block cancellation/deadline servicing.
Preserve the editor's event path and line behavior.

Core `boundReceiverText` and final serialization enforce the 4096-byte UTF-8
foreground result (`event_writer.ets:12-32,63-85`). That final bound alone does
not bound native-to-ArkTS backlog. The adapter must bound retention before final
serialization and report discarded text through `outputTruncated`. No streaming
Want events or new result fields are introduced.

## Artifact lifetime is separate from the runtime session

`RunOnWorker` deletes its entire mkdtemp directory at
`qfli_ohos_portable.cpp:367`, before exit at lines 379-383. A retained path into
that directory cannot deliver an artifact. Add an owned native publication or
export seam that preserves complete successful module bytes before scratch
cleanup; it is a CPP implementation gap, not an unavailable Core interface.
Do not retain every editor run directory or export compiler objects/stale data.

From a continuation after `startRuntime` returns, submit typed
`ReceiverArtifact` bytes/descriptors through `context.publishArtifacts` and
await grant delivery before resolving successful compile completion
(`types.ets:164-195`; `receiver_host.ets:219-234,335-345`). Any temporary export
storage remains operation-owned and must be cleaned before resource-release
confirmation. The artifact descriptor contains `id`, canonical relative `path`,
`type: "wasm-wasi"`, byte `size`, lowercase `sha256`, `abi: "none"` and
`runMode: "vm"`. Artifact-only `runMode` is not an action capability field.

Core validates declared output types and bounded contents. Outputs are at most
64 regular files and 33554432 decoded bytes
(`receiver_host.ets:51-70`; `payload_grants.ets:7-8,99-120`). A descriptor is
not a filesystem grant. Failed publication cannot become successful compile
delivery; cancellation/deadline during publication must not expose stale output.

Core owns grant binding, validation, lifetime policy and final delivery. CPP
implements the injected `ReceiverGrantPorts.create`, `persist`, `recover`,
`revoke` and `deleteOwnedData` using actual OS/storage services. `create` copies
into grant-owned storage, never retaining the execution stage/runtime
(`types.ets:213-220`). Use the shared grant manager, not a second session or TTL
scheme. Expiry is exactly 900000 ms without renewal, with epoch-checked recovery
and revocation (`payload_grants.ets:30-58,79-97,139-172`).

Retained output survives runtime/input teardown independently. It must not
retain a compiler/interpreter, input ZIP grant, execution lease or editor
listener. Core disposal does not revoke a still-live retained output merely
because the receiver runtime stops (`receiver_host.ets:43-49`).

## Private busy state and editor compatibility

`plugins/QfliCNative.ets:290` keeps `activeRun` private. Editor Run, analysis and
terminal check it at lines 408, 463 and 508. Preparation/cancellation and release
remain coordinated at lines 525-635.

Introduce a narrow owner-scoped runtime arbiter or opaque operations that
serialize editor and interop acquisition atomically. The exclusion must work
across the actual Ability/native runtime contexts; importing an ArkTS module
alone is not proof of a shared slot across contexts. Reject conflicts without
replacing the active operation. Do not export writable `activeRun`, native
pointers or a duplicate cross-app session table. Core's generation/busy registry
remains the sole cross-app session authority (`session_registry.ets:56-89`);
the CPP arbiter only protects the shared backend with editor consumers.

Preserve existing MethodChannel/EventChannel names, event shapes, selected
editor sources, input.txt behavior and line formatting. Keep the editor's
listener-disposal path (`QfliCNative.ets:673-685`) scoped to its owned editor
operation, never an interop lease. Late callbacks and stale cancellation cannot
complete or stop a successor. Keep EntryAbility's Flutter lifecycle unchanged.

## Core and CPP ownership boundary

| Delivered Core policy/interface | CPP implementation responsibility |
| --- | --- |
| Authentication, correlation and negotiation checks | Actual system Want provenance, own identity and fixed reply |
| Sole session/generation/busy/deadline registry | Owner-scoped backend arbitration with editor operations |
| Input path/count/digest validation and preparation control | Bounded URI/ZIP I/O, isolated materialization, finite input and actual stage release |
| Final-only seq/result mapping and UTF-8 bound | Bounded raw queue/drain/retention and truthful native outcome |
| Separate runtime completion and cleanup fences | Synchronous handle, late-start stop fence and actual native/resource teardown |
| Grant binding, expiry/recovery policy and artifact validation | Pre-cleanup module export and OS-backed create/persist/recover/revoke/delete ports |

The shared APIs are delivered. Do not list their request, stdin, artifact or
lifecycle types as missing handoffs. No fallback receiver or guessed Core symbol
may replace them.

## Minimal CPP implementation boundary

- Add the separate `ohos/entry/src/main/ets/interop/InteropAbility.ets` and narrow
  CPP platform/runtime adapters. Add its export/request skill in `module.json5`.
  Leave `entryability/EntryAbility.ets` unchanged.
- Synchronize the exact ten Core ETS sources and two provenance files into
  `ohos/entry/src/main/ets/interop/shared/core/` using the ETS consumer root.
  Never independently edit the synchronized modules.
- Narrowly extend `ohos/entry/src/main/cpp/qfli_ohos_portable.cpp` and
  `types/libqfli_ohos_runner/index.d.ts` for interop compile/run, finite input,
  bounded output, successful artifact export and truthful awaited cleanup.
  Preserve the existing native entry points and editor behavior.
- Narrowly adapt `plugins/QfliCNative.ets` for real owner-scoped backend
  arbitration, without exposing writable runtime state or redirecting events.
- Extend the existing hosted test seams below and add CPP receiver/lifecycle
  coverage. Keep editor, analysis and terminal regression coverage intact.

Leave `lib/*` editor runners, legacy native sources and LLVM/Wasm runtime ABI
unchanged. CMake needs no change unless a separate translation unit is actually
required. Core pin changes, hosted sync/CI wiring and capability publication are
separate coordinator-owned integration changes, not authorized by this update.

## Remaining bounded review

1. **CPP/Core owners: literal engine identifiers and profile publication.**
   `research/capability-boundary.md` contains proposed engine spellings, not an
   accepted published capability. Preserve the approved single-entry, empty
   options, stdin policies and WASI artifact semantics. Commands stay empty.
   Advertise only implemented and accepted actions after the required gates.
2. **OHOS platform owner: actual OS ports and SDK binding.** Review the pinned
   SDK's lifecycle/Want conversion, own identity/version, named read-grant flag,
   URI/ZIP I/O, fixed reply, monotonic clock/epoch and persistent output-grant
   implementations. Core's successful API-26 compile fixture does not supply
   CPP's OS adapters or device evidence. Routing constants are already fixed.
3. **CPP coordinator: hosted integration acceptance.** CPP adopted the approved
   pin in `562c3a2`. Verify the synchronized bytes, selected SDK compilation,
   adapter regressions and canonicalizer on the PR and merged main.

Source/options/stdin choices and delivered Core APIs are not open decisions.

## Hosted acceptance to schedule after source integration

Existing CPP test seams are:

- `native/toolchain/tests/ohos-portable-bridge-regression.py`: actual portable
  NAPI worker/compiler/interpreter lifecycle, cancellation, destruction/GC and
  recovery; terminal compiler/program cases start at line 236.
- `native/toolchain/tests/ohos-arkts-native-path-regression.cjs`: production
  ArkTS resource preparation, raw-FD copy/hash failures, busy/preparation cancel,
  native init errors and output/exit preservation.
- `test/ohos_native_runner_test.dart`: mocked native-channel routing and payload
  compatibility. It is not native execution or real Want/grant evidence.

Add hosted CPP adapter/Ability coverage against the exact synchronized receiver.
Prove compile never executes user main; inspect delivered WASI bytes/hashes and
independent grant storage. Test source run by recompiling the single selected
entry, not by enabling deferred prior-artifact input. Cover C and C++ entries,
headers and an unselected extra translation unit. Preserve existing mixed-TU
editor tests without widening the interop source set.

Cover argv/Unicode, explicit empty stdin overriding input.txt, absent-input
fallback and EOF, invalid options, compile/link failures with no stale artifact,
and raw CRLF/final truncation. Bound ZIP copy/metadata/expansion before allocation
and exercise malicious entries, short I/O, grant failure and preparation stop.
Cancel during readiness, preparation, compilation, CPU work, sleep and output
saturation; wait for actual cleanup and prove a fresh run succeeds. Exercise
editor/interop conflicts, editor-listener disposal isolation, stale generations,
late launch, synchronous handle return, publication timing and failed scratch
cleanup. Verify output survives runtime teardown and expires at its original
independent grant deadline without retaining runtime/input resources.

Hosted source/SDK checks do not establish installed-app OS identity injection,
real URI grants, actual runtime stop or device lifecycle success. Those CPP
integration receipts remain absent. Next-UID API-29/4-KiB and API-35+/real-16-KiB
app-origin proof, reusable gate, uploader and verifier handoffs also remain
absent; see `research/release-gate-handoff.md`. Amendment 5 extracted-ELF data
rejection remains unchanged (`research/elf-data-decision.md`). This plan grants
no signing, capability availability, candidate eligibility or promotion claim.

This documentation update changes only
`.trellis/tasks/12-03-cross-app-toolchains/research/ohos-adapter-plan.md`.
It runs no local validation, parser, lint, text check, test, build, installation,
download, Git mutation or CI dispatch. The coordinator owns review, commit,
push and hosted validation. All other owners' files remain outside this scope.
