# C++ capability boundary

Status: semantic review only. This document does not publish a capability
source, claim runtime availability, or replace the Core generator. The approved
initial C++ compile/run input is source-only: `inputs: ["source"]` on both
platforms. The request's existing `entry` is the single translation unit.
Snapshot-relative headers remain available to that translation unit. Options
may be absent or `{}` only; any nonempty or unknown options object is a
correlated `bad_request` after `accepted`. `argv` contains program arguments
only. It never contains source lists, and no source list is introduced through
environment variables or new request keys. Compile emits a verified typed
artifact without executing user code and declares `stdinPolicy: "none"`. Run
compiles the entry and executes the verified output. Run declares
`stdinPolicy: "request-preferred-project-input-file-fallback"`: explicit
request bytes, including explicit empty input, take precedence; absent request
input falls back to the staged project's `input.txt`. Multi-translation-unit
dispatch and prior-artifact input remain deferred until a reviewed shared
interface and capability revision exist.

Amendment 3 does not change any of those statements. It adds canonical byte
emission, the `queryModes` rule, compiled-driver ABI equality, and post-accept
NUL rejection. Source-only inputs, single-entry dispatch, absent-or-empty
options, `stdinPolicy: "none"` for compile and
`request-preferred-project-input-file-fallback` for run remain current.


## Reviewed inputs

- C++ source revision: `c76e77028219d4eda1c757cd6d04d8b82c6047bc`.
- Frozen Next amendment 2: `9e74ae678acf87573700161c38bc83e4aa09334f`.
- Parser/snapshot receipt: `research/amendment2-receipt.md`. Amendment 2
  replaces amendment 1 only for Android request parsing and snapshot bounds;
  amendment 1's unaffected capability, OHOS, runtime, and release rules remain
  in force.
- Frozen Next amendment 3: `2ceb001003b4185b01544242116bb7fb0d07e1e4`.
  Receipt: `.trellis/tasks/12-02-cross-app-toolchains/research/amendment3-review-receipt.md`.
  Amendment 3 supersedes amendment 2 only for canonical capability bytes,
  `queryModes`, compiled-driver lease ABI equality, and post-accept NUL
  rejection on semantic strings. It leaves the source-only, single-entry,
  empty-options, and stdin policies in force.
- The approved single-entry, empty-options, source-only C++ action boundary and
  stdin policies are recorded above from the owner decision under amendments 2
  and 3.

The candidate descriptors below are semantic targets for the future typed
source. They are not a supported-action declaration. The current repository
has no accepted Android PIE extension driver, no negotiated OHOS receiver, no
green Core codec/receiver handoff, and no hosted action proof. Until those
inputs and gates exist, both platform profiles must remain unavailable.

## Representation boundary

`toolchain/capabilities.json` should remain the one authored, typed source.
Its action descriptors should carry only the closed capability vocabulary:
`action`, `languages`, `engine`, `mode`, `inputs`, `outputs`, and the
action-specific `acceptedExtensions`, `stdinPolicy`, and `commands` fields.

`runMode` is not an ActionDescriptor field. It belongs to each verified output
artifact descriptor together with `type`, `abi`, `size`, `sha256`, and `path`.
Therefore:

- Android compile describes `mode: "artifact"` and output type
  `"native-shared-object"`. A verified output uses
  `runMode: "native-shared-object"` and its selected Android ABI.
- OHOS compile describes `mode: "artifact"` and output type `"wasm-wasi"`.
  A verified output uses `runMode: "vm"` and `abi: "none"`.
- Android run uses ActionDescriptor `mode: "native-shared-object"`.
- OHOS run uses ActionDescriptor `mode: "vm"`.

The Core generator must canonicalize this typed source and emit identical
Android and OHOS capability bytes. No local generator, hand-maintained second
profile, or capability resource should be created before the Core API and
merged implementation SHA are supplied. The Android and OHOS resources must
not carry artifact-only `runMode` fields in the capability document.

## Candidate descriptor semantics

The root identity should use primary language `cpp` and the sorted language
set `["c", "cpp"]`, because the existing compiler accepts C and C++ source
units. The following values are proposed owner values, not new schema enums.
The engine strings are ASCII tokens; the contract does not prescribe their
literal spelling. These spellings make the pinned runtime distinction visible.

### Android profile

```text
profile.delivery       = "jsonl"
profile.presentation    = "caller"
profile.nestedPath      = false
profile.commands        = {}

compile:
  action               = "compile"
  languages            = ["c", "cpp"]
  engine               = "clang-15.0.7"
  mode                 = "artifact"
  inputs               = ["source"]
  outputs              = ["native-shared-object"]
  acceptedExtensions   = [".c", ".cc", ".cpp", ".cxx"]
  stdinPolicy          = "none"
  commands             = []

run:
  action               = "run"
  languages            = ["c", "cpp"]
  engine               = "clang-15.0.7-executor"
  mode                 = "native-shared-object"
  inputs               = ["source"]
  outputs              = []
  acceptedExtensions   = [".c", ".cc", ".cpp", ".cxx"]
  stdinPolicy          = "request-preferred-project-input-file-fallback"
  commands             = []
```

The initial Android C++ boundary uses the request's `entry` as its sole
translation unit. Snapshot-relative headers remain available. Options are
absent or `{}` only; nonempty or unknown options produce correlated
`bad_request` after `accepted`. `argv` carries program arguments only and does
not select sources. No source-list field or argv/environment workaround is
introduced. Compile declares `stdinPolicy: "none"`, creates a verified typed
output, and never executes user code. Run compiles the entry and executes the
verified output. Explicit request bytes, including explicit empty input, take
precedence; staged project `input.txt` is used only when request input is
absent. Multi-TU dispatch and prior-artifact input are deferred pending a
reviewed shared interface and capability revision.

### OHOS profile

```text
profile.delivery       = "final"
profile.presentation    = "receiver"
profile.nestedPath      = false
profile.commands        = {}

compile:
  action               = "compile"
  languages            = ["c", "cpp"]
  engine               = "clang-22.1.0-wasi"
  mode                 = "artifact"
  inputs               = ["source"]
  outputs              = ["wasm-wasi"]
  acceptedExtensions   = [".c", ".cc", ".cpp", ".cxx"]
  stdinPolicy          = "none"
  commands             = []

run:
  action               = "run"
  languages            = ["c", "cpp"]
  engine               = "wasmedge-interpreter"
  mode                 = "vm"
  inputs               = ["source"]
  outputs              = []
  acceptedExtensions   = [".c", ".cc", ".cpp", ".cxx"]
  stdinPolicy          = "request-preferred-project-input-file-fallback"
  commands             = []
```

The approved initial C++ boundary is source-only and single-entry on OHOS too.
`entry` is the only translation unit; snapshot-relative headers remain
available. Options are absent or empty, and `argv` contains program arguments
only. Compile has no stdin, emits a verified WASI artifact, and does not execute
user code. Run compiles the entry and executes the verified output. Explicit
request bytes, including empty input, take precedence; staged `input.txt` is
the fallback only when request input is absent. Multi-TU and prior-artifact
input remain deferred pending a reviewed shared interface and capability
revision.
`runMode: "vm"` is the correct artifact value for a WASI module. The module
is not an OHOS native executable and is not a source interpreter run. The
current runtime config explicitly enables WasmEdge force-interpreter mode.
The compile output is WASI Wasm data, so its artifact ABI is `none`; the
runtime mode is the WasmEdge VM/interpreter path.

The OHOS receiver is not present in the current repository. Consequently the
profile above is a semantic target only. The committed capability profile
must stay empty (`actions: []`, `commands: {}`, `delivery: "none"`,
`nestedPath: false`) until the Core receiver, CPP adapter, negotiated
identity, grants, cancellation, and hosted/device gates are green.
The same availability rule applies to Android until the real PIE driver and
two-APK Next-UID gates pass.

## Source support

### Android native shared-object path

The existing app path compiles each selected source separately as PIC and
links `program.so` with `-shared`, `-z,defs`, and 16 KiB page alignment in
`android/app/src/main/kotlin/com/example/qflistudio/c/NativeCompilerBridge.kt:200-221`.
It then invokes the packaged executor with `--run` at lines 223-226.
`native/toolchain/android-executor.c:40-60` opens that shared object with
`dlopen`, resolves `main`, and invokes it. This supports the semantic split
between `native-shared-object` compile output and native shared-object run.

The current app input is the project `input.txt`, when present, and the input
pipe is closed after copying it in
`NativeCompilerBridge.kt:321-335`. The current bridge has only the Flutter
`start`/`cancel` channel and no `--qfli-request` driver or CLI parser. The
packaged inputs are the existing Clang, LLD, executor and C++ runtime files
(`AndroidToolchain.kt:16-19`, `:61-96`), not a public command adapter.
`commands` must therefore remain empty.

The current app deletes `program.so` with its temporary work directory in the
`finally` block at `NativeCompilerBridge.kt:227`. The approved initial run
capability is source-only and does not claim a source-free artifact rerun.
Artifact-input execution requires a later reviewed capability revision and
end-to-end acceptance.

### OHOS WASI path

`ohos/entry/src/main/cpp/CMakeLists.txt:13-29` links the portable compiler and
Wasm runtime into `qfli_ohos_runner`; it does not make OHOS machine-code
execution the product path. `qfli_ohos_portable.cpp:285-300` calls the
in-process compiler, while `native/compiler/compiler.cpp:675-734` produces
`program.pending.wasm` and publishes `program.wasm` only after success and
cancellation checks.

The runtime call is
`qfli_wasm_run_with_args` at `qfli_ohos_portable.cpp:317-327`. The runtime
config sets `WasmEdge_ConfigureSetForceInterpreter(..., true)` at
`native/portable/wasm_runtime.cpp:287-290`, runs `_start` at `:342-357`, and
passes borrowed input/output/error descriptors at `:293-305`. This is direct
source evidence for `type: "wasm-wasi"`, `abi: "none"`, and
`runMode: "vm"`.

The current OHOS bridge reads project `input.txt` and otherwise uses `/dev/null`
(`qfli_ohos_portable.cpp:300-310`). It drains stdout and stderr concurrently
(`:261-267`, `:342-348`). Cancellation is real cooperative session
cancellation: `RequestCancel` calls both compiler and Wasm cancellation APIs
(`:141-146`), and the runtime reissues asynchronous cancellation while waiting
(`native/portable/wasm_runtime.cpp:342-353`, `:365-366`). This proves output
routing and cancellation support in the existing app bridge, but it does not
prove the amended OHOS receiver contract, authenticated caller identity,
Core generation/busy state, final-only delivery, confirmed stop, or artifact
grant lifetime.

The existing OHOS terminal path can run an existing confined module: it marks
non-`clang` terminal requests as `Mode::Program` at
`qfli_ohos_portable.cpp:604-612`, and the runtime selects `state->entry` as
the module at `:317-324`. This is source-free runtime evidence at the native
API boundary, not an interop capability proof. The current worker removes its
temporary directory after the run. The approved initial run capability is
source-only and does not claim a source-free artifact rerun. Artifact-input
execution requires a later reviewed capability revision and end-to-end
acceptance.

## Closed-schema and availability conclusions

- `compile`, `run`, `artifact`, `native-shared-object`, `vm`, `wasm-wasi`,
  `none`, `project-input-file`,
  `request-preferred-project-input-file-fallback`, `jsonl`, `final`, `caller`,
  and `receiver` are existing closed-contract values. No new enum or field is
  proposed.
- `runMode` belongs to typed artifact descriptors, not capability actions.
  Android native output uses `native-shared-object`; OHOS WASI output uses
  `vm`.
- `commands` is `{}` at profile level and `[]` on every action until a real
  PIE CLI adapter, parser-parity cases, and PATH/Next gates exist. Neither the
  Android executor nor the NAPI/FFI bridge is a public command.
- Compile and run both declare only `inputs: ["source"]`. The request's entry
  is the only translation unit; run compiles it before execution. Snapshot
  headers remain available. Multi-TU dispatch and prior-artifact input are not
  part of the initial capability and require a reviewed shared interface and
  capability revision.
- No action is currently publishable as available. The candidate descriptors
  require the green Android driver, Core generator/receiver handoff, exact
  OHOS adapter, artifact grants, and hosted acceptance evidence first.

## Accepted implementation boundary

The approved initial C++ compile/run scope is source-only and single-entry:
the request's `entry` is the sole translation unit, with snapshot-relative
headers available. Options may be absent or `{}` only; nonempty or unknown
options produce correlated `bad_request` after `accepted`. `argv` contains
program arguments only. Compile uses `stdinPolicy: "none"` and creates a
verified typed output without executing user code. Run compiles the entry,
executes the verified output, and uses
`request-preferred-project-input-file-fallback`. Explicit request bytes,
including an explicit empty sequence, take precedence over staged `input.txt`.
Multi-TU dispatch and prior-artifact inputs are deferred until a reviewed shared
interface and capability revision exist. Amendment 2 parser and snapshot
boundaries are recorded in `research/amendment2-receipt.md`.


## Android data ZIP / ELF boundary conflict

The amended Next contract's §4.1 says, verbatim in substance: “Reject an
extracted ELF header even when the extension calls the entry data. Native code
belongs in the installed native directory.” The same section lists “link-time
stubs” among data that may remain in the asset layout. These statements require
that link-time stubs be non-ELF data or be moved to the installed native
inventory; an ELF-header stub cannot satisfy both rules.

The current Android resource packager copies the NDK sysroot library files and
API subdirectory wholesale into the resource tree at
`native/toolchain/package-android-llvm.ps1:155-161`, and copies the linker
script `libc++.so` at `:162-163`. The runtime README separately says that
SDK link-time stubs must not enter `LD_LIBRARY_PATH`
(`native/toolchain/README.android.md:68-75`). The source therefore establishes
that link-time SDK material is intentionally placed in the data ZIP, but it
does not establish the byte format of every copied member without inspecting a
built archive.

This is a frozen-contract ambiguity, not a reason to change the schema here:
if any copied NDK sysroot member begins with the ELF magic, the current
“copy all sysroot library files” packaging plan conflicts with §4.1's
ELF-header rejection. Before packaging implementation, p5/root must decide
whether to (a) exclude or transform those ELF stubs into non-ELF link-time
representations, or (b) classify and retain them only in the installed native
inventory under the contract's explicit native-file rules. Do not weaken the
ELF-header rejection or silently treat a native stub as ordinary data.

## P5 staging helper source review (historical, fixed)

Status: the three findings below were fixed in
`native/toolchain/stage-android-extension.py` and
`tool/ci/test_android_extension_staging.py` at commit `9f46bbd`. Root reported
the hosted stager job green as run `47035696831`, job `144011222050`. This
document records source inspection; it did not execute the tests locally.

### Historical findings, fixed at `9f46bbd`

1. **ABI-exclusive asset bytes were required to match at final staging.**
   Fixed: staging no longer compares hashes across ABIs. Each logical
   destination is resolved per selected ABI, and each ABI row is copied to its
   own closed wire `assetPath` (`stage-android-extension.py:1100-1109`).
   Coverage: `test_android_extension_staging.py:378-390`. The pure validator
   still permits one logical path per materialized ABI
   (`stage-android-extension.py:464-520`,
   `test_android_extension_staging.py:235-244`).

2. **Native dependency closure was not checked against the final inventory.**
   Fixed: after staging, every non-system `DT_NEEDED` name is resolved in the
   same ABI's final native map and must be a staged `shared` member
   (`stage-android-extension.py:972-983`). Because every staged shared member is
   itself inspected in the same loop, transitive closure holds for the staged
   inventory. Coverage: `test_android_extension_staging.py:416-420`. The
   per-file enum check against `ALLOWED_NEEDED` remains at
   `stage-android-extension.py:61-64,551-624`.

3. **The unit fixtures are synthetic, not the shipped ELF inputs.** Open. The
   staged fixtures are byte-built (`test_android_extension_staging.py:22-77`) and
   the staging tests reuse them (`:246-347`). Hosted inspection of the exact
   shipped ARM64 and x86_64 inventory plus post-transform member checks remain
   outside this document. The green job above covers the stager source checks;
   it is not that package-level gate.

### Contract checks that pass by source inspection

- Native files are inspected before copy for ABI machine, PIE/shared role,
  interpreter, executable entry, 16 KiB segment alignment and text
  relocations (`stage-android-extension.py:544-673`), inside the staging loop
  at `:945-970`. The per-file `DT_NEEDED` enum check is
  `stage-android-extension.py:61-64,618-624`; same-ABI inventory closure is the
  check above.
- The strict data-ELF boundary remains enforced for direct assets and every
  regular archive member at `stage-android-extension.py:774-780,826-842`. The
  test places an ELF member alongside a selected header and expects rejection
  (`test_android_extension_staging.py:572-594`). No exception was added for
  link-time stubs. Any ELF stub in data must be excluded or otherwise resolved
  within the frozen contract; this review does not weaken that rule.
- ABI-exclusive same-destination handling is correct in the materialized
  layout validator and at staging. Physical APK source paths retain separate
  identity and unequal ABI bytes are preserved
  (`stage-android-extension.py:1100-1109`).
- Closed wire sources stay separate from local provenance. A wire
  `{assetPath}` or `{archive,entry}` record must be explicit and closed
  (`stage-android-extension.py:855-876`), local roots are never emitted, and an
  archive-backed row is cross-checked against its declared archive source
  before use (`:1110-1121`). Coverage:
  `test_android_extension_staging.py:391-404,428-457`.
- Android string quoting precedes XML escaping and the compiled-resource
  equality gate stays hosted.
  `stage-android-extension.py:757-771` rejects control characters and emits
  one quoted, Android-escaped, then XML-escaped literal. Source spelling is
  asserted at `test_android_extension_staging.py:459-471`, which states it is
  not a substitute for AAPT. Compiled equality is enforced at
  `tool/ci/check_android_extension_apk.py:683-704` over `aapt dump resources`
  output (`:958-984`).
- Staging and provenance roots are proven disjoint before any directory is
  created (`stage-android-extension.py:889-908`). Coverage:
  `test_android_extension_staging.py:405-414` asserts neither path exists after
  rejection.
- ELF data rejection covers direct files and every regular archive member
  before selection (`stage-android-extension.py:685-727`). Coverage:
  `test_android_extension_staging.py:474-496`.

Residual observation at `9f46bbd`, not one of the fixed findings: archive
members were decompressed with `archive.read(info)` before any pre-extraction
size bound, and the row size/hash check ran only after the read. A member that
inflated past the declared budget was read into memory before rejection.

Status: fixed at `cbe5e3d47bcc3046f35ab40174863711cc8dda78`. The current stager
reads every archive member through `_read_zip_member_bounded`
(`native/toolchain/stage-android-extension.py:707-758`) after the central
directory preflight (`:787-817`). Declared member size, remaining aggregate
budget and row member size are checked before the member stream is opened, and
the reader requests at most one byte past the tightest limit. Aggregate and
count bounds use `MAX_ASSET_BYTES = 2147483648`, `MAX_ASSET_FILES = 100000` and
`ZIP_READ_CHUNK_BYTES = 64 * 1024` (`:64-66`). Every regular member's leading
bytes are checked for ELF magic inside the same bounded read
(`:826-842`). Coverage, including the never-opened stream and one-byte-past
assertions, is at `tool/ci/test_android_extension_staging.py:509-594`.

No edits were made to the two reviewed source files. No local tests, parsers,
builds, analyzers, installs, downloads, or artifact checks were run.
