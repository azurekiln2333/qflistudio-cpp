# OHOS language adapter plan

## Status and authority

This is an implementation plan, not an implemented Core API or runtime receipt.
The task permits this research document only until the green Core handoff arrives.
Source baseline: C++ main `c76e77028219d4eda1c757cd6d04d8b82c6047bc`.
The assigned task commit is `cfe8ded279f88c49e6f6d9194efdd5bdf33539c5`.
The normative Next revision-1 amendment is
`a22773e89f6a04bfcb3006342c10da84fd1217cb`, read with `git show` from
`qflistudio-next/.trellis/tasks/12-02-cross-app-toolchains/`.
Its `design.md` sections 3, 7, 11 and 12 own the capability, artifact and OHOS
semantics. Its `implement.md` S3/S5 require the merged green Core implementation
pin before receiver integration. Contract examples are synthetic.
No new Core import, class, function, request shape or implementation SHA is
specified here. All operation names below describe responsibilities only.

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
- The typed project compiler accepts selected translation units through
  `native/compiler/include/qfli_compiler.h:20-24`. The command compiler is at
  lines 33-40. Both avoid subprocesses and process-global cwd/stdio changes.
- `native/compiler/compiler.cpp:675-733` uses a pending module and publishes
  `program.wasm` only after successful linking and cancellation checks.
- `native/portable/include/qfli_wasm.h:16-27` borrows finite input/output FDs,
  accepts argv excluding argv[0], and requires joining before session destruction.
  `qfli_ohos_portable.cpp:322-324` already calls this argument-taking entry point.
- Existing NAPI declarations are in
  `ohos/entry/src/main/cpp/types/libqfli_ohos_runner/index.d.ts:27-40`.
  There is no typed interop compile/output-retention entry point there yet.

## Local adapter operations

### Compile-only

The adapter needs a Core-validated receiver-owned project root, selected entry
and translation units, private build/output roots, supported options and an
operation-owned cancellation context. Selection follows
[the source-selection contract](../../../spec/backend/source-selection.md): an
explicit list is authoritative, includes the entry and does not replace the
complete header/project snapshot. Do not duplicate a main-function scanner.

Use typed project compilation for the initial source-to-program operation.
Use the existing command compiler only where the agreed option/command mapping
requires it. Do not build a shell command string. A successful compile must
produce a real `wasm-wasi` program; diagnostics or object-only output do not
satisfy the advertised compile action. Compilation never invokes user main.

The operation must finish compilation before publishing output. On failure or
accepted cancellation, publish no executable artifact and never return an old
module. Keep fresh per-operation paths and the compiler's pending-publication
checks. No compiler/runtime C ABI rewrite is required for the initial mapping.

### Run and finite input

Artifact run receives a staged and verified WASI module plus its project context,
not an arbitrary caller path. Source run may compile privately and then interpret
only if the negotiated profile explicitly advertises source input. Core must
supply the actual typed request representation before implementation.

The current NAPI worker always opens cwd/project `input.txt`, with `/dev/null`
for a missing file (`qfli_ohos_portable.cpp:300-310`). Add an additive typed input
selection for interop. Core validates native boolean `stdinPresent`; the language
adapter receives its validated meaning and the exact finite bytes or owned file.
Explicit empty input means immediate EOF, not fallback. A false flag requires
empty request input. The capability must declare its selected stdin policy;
there is no implied policy when absent. Preserve the editor's current input.txt
behavior. The owner must choose and record whether interop uses request-only or
request-preferred/project-file fallback before advertising it.

Enforce amendment-1 limits before native dispatch: stdin at most 4 KiB UTF-8 with
no NUL; argv at most 64 strings, 16 KiB aggregate and 4096 bytes per string, with
no NUL. Native argv excludes argv[0]. The current terminal accepts up to 4096
arguments (`qfli_ohos_portable.cpp:594-602`); that app-local limit is not the
cross-app limit. Use a receiver-owned finite input file/FD rather than inherited
process stdin. Drain independent stdout/stderr concurrently.

### Cancel and completion

Preserve `RequestCancel` and the native session mutex/destruction ordering
(`qfli_ohos_portable.cpp:141-156`). Cancellation is idempotent and targets only
the opaque owned operation. Fence preparation and late launch. Do not confirm
stop from a timer, the synchronous cancel return or destroy invocation.

Native completion follows session destruction, closed input/output writers and
joined pipe readers (lines 336-348), then private worker cleanup before exit
(lines 351-383). The adapter reports actual cleanup completion to Core. Core
alone maps timeout/cancel/result fields and releases its execution/input leases.
Absent terminal cleanup remains unconfirmed; it is not a successful stop.

## Artifact lifetime is separate from the runtime session

`RunOnWorker` deletes its entire mkdtemp directory at
`qfli_ohos_portable.cpp:367`, before the exit event at lines 379-383. Retaining a
path into that directory cannot deliver an artifact.

Before native scratch cleanup, atomically publish or copy the successful module
to storage owned by the receiver's output-grant subsystem. An additive native
request must identify the approved output destination, or expose an equivalent
owned publication hook; the exact Core interface is a handoff blocker. Do not
export compiler objects, scratch directories or stale modules. Do not alter the
legacy editor's cleanup policy to retain every run directory.

The intended descriptor is `type=wasm-wasi`, `abi=none`, `runMode=vm`, with
`id`, canonical relative `path`, byte `size` and lowercase `sha256`, subject to
Core's actual codec. The complete output must remain within 64 regular files and
32 MiB decoded aggregate. A descriptor is not a filesystem grant.

Core's authenticated receiver owns the read-only URI grant, backing files,
metadata, fixed 900000 ms expiry, restart recovery, bounded sweep and revocation.
CPP returns owned successful bytes for that subsystem; it does not invent a
second grant store. Runtime cleanup releases execution resources even while the
output grant survives. Grant retention does not retain a compiler/interpreter,
input ZIP grant, package lease or receiver UI session. If publication/import
fails, report delivery failure rather than successful compile delivery.

## Private busy state and editor compatibility

`plugins/QfliCNative.ets:290` keeps `activeRun` private. Editor Run, analysis and
terminal all check it at lines 408, 463 and 508. Preparation/cancellation and
release remain coordinated at lines 525-635.

Introduce a narrow module-private runtime service/arbiter, or opaque operations
that wrap the same private slot. Both editor and interop acquire that slot
atomically. Reject a conflict without replacing the active handle. Do not export
writable `activeRun`, native pointers, or a duplicate cross-app session table.
Core's generation/busy table remains the only cross-app session authority;
the local arbiter only serializes the backend with editor consumers.

Preserve existing MethodChannel names, event shapes, selected sources, editor
input behavior and line formatting. Interop must consume raw native chunks,
not `emitLines` at lines 315-327, which strips line separators for the editor.
Editor listener disposal cancels only the editor-owned operation, not an interop
lease. Late callbacks and stale cancellation cannot complete or stop a successor.

## Core and CPP ownership handoff

| Core receiver owns | CPP language adapter owns |
| --- | --- |
| Caller identity, negotiation and canonical wire/capability decoding | Verified toolchain resource preparation and native validation |
| Session/generation/deadline and authenticated bounded readiness | Private backend arbitration with existing editor operations |
| Input URI/ZIP grants, validation and isolated staging | Selected-unit compile-only and staged WASI interpretation |
| Final-only callback, seq/result/error mapping and 4 KiB UTF-8 truncation | Raw independent output/error drain and actual native exit status |
| Cancellation control and execution/input lease accounting | Owned stop request and completion after native teardown |
| Output grant backing, 15-minute expiry and recovery | Successful module publication into approved grant-owned storage |

Core must deliver these exact items in a reviewed implementation receipt:

1. Merged green Core SHA and actual generated receiver/sync/provenance paths.
2. Adapter registration, readiness, request/result and cancellation signatures.
3. Validated project/working/build/output roots and source-versus-artifact input
   representation, including the approved compiler-options mapping.
4. `stdinPresent`/finite byte or FD ownership and explicit stdin-policy mapping.
5. Artifact publication ownership, descriptor acceptance, grant creation failure
   handling and cleanup/expiry ordering without extending the runtime lease.
6. Raw-output/final-result interfaces and bounded Unicode-safe truncation owner.
7. Busy/error/cancel confirmation mapping and late-start/generation fences.
8. EntryAbility cold/warm lifecycle registration and disposal behavior.

No guessed Core symbols or fallback receiver may substitute for this receipt.
Report a wire/schema conflict to the coordinator before changing semantics.

## Minimal CPP file boundaries after that handoff

- Add one language adapter under `ohos/entry/src/main/ets/interop/` and the exact
  Core-generated receiver resources/provenance. Generated copies are not edited
  independently of their pinned source.
- Narrowly extend `ohos/entry/src/main/cpp/qfli_ohos_portable.cpp` and its
  `types/libqfli_ohos_runner/index.d.ts` with typed operations, finite input and
  successful output publication. Preserve existing entry points.
- Narrowly adapt `plugins/QfliCNative.ets` for shared private runtime ownership.
- Wire `entryability/EntryAbility.ets` and `module.json5` only to the actual Core
  lifecycle/ability contract. Existing engine registration is at lines 17 and 56.
- Publish `toolchain/capabilities.json` and exact generated resources only after
  the Core generator/schema and accepted action mapping are available.
- Extend hosted native bridge and adapter lifecycle fixtures. The existing
  `native/toolchain/tests/ohos-portable-bridge-regression.py:236+` covers terminal
  compiler/program seams that can be reused without replacing editor coverage.

Leave `lib/*` editor runners, legacy native sources and LLVM/Wasm runtime ABI
unchanged for the initial adapter. CMake needs no change unless implementation
extracts an additional translation unit. Core pin, sync/CI and capability
publication remain separately owned integration changes.

## Hosted acceptance to schedule after source integration

Prove compile does not execute source, then import its artifact and run with
source removed. Cover mixed C/C++, headers, argv/Unicode, exact empty stdin,
selected project-file fallback and EOF. Compile/link failure must not expose a
stale module. Cancel during preparation, compilation, CPU work and sleep, wait
for cleanup and run again. Exercise editor/interop busy isolation, stale cancel,
raw CRLF output and final truncation. Verify artifacts survive runtime teardown
and expire at the original independent grant deadline. Host tests do not replace
physical OHOS identity, URI-grant and installed-app lifecycle acceptance.

This planning pass ran no local parser, lint, test, build or product command and
claimed no new runtime, device, signing or hosted acceptance result.
