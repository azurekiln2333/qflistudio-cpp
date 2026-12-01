# LLVM platform parity audit

## Scope and evidence

Audit date: 2026-12-01. Application baseline: `e3bc51a500d774490811bc02cd91d092c253f760`.
Shared core pin: `8e031313ffc8d531c5a6b4d131f721f35da04c86`.
Source references below refer to these revisions, before the concurrent artifact upload change.

Eight existing Herdr Pi workers used `gpt-6.1-sol` before starting work.
The coordinator verified each model in its pane.
Workers `w6J:p2` and `w6J:p3` own desktop delivery code and records.
Workers `p4` through `p8` audited Android, OHOS, iOS, desktop, and editor integration.
Worker `p9` reviewed delivery changes and cloud evidence independently.

All implementation edits use the detached worktree at
`E:/MyNewProjects/Temp/qflistudio-cpp-delivery-parity-20261201`.
No temporary branch was created. The main checkout's existing changes are preserved.
This audit used source inspection, Git metadata, and GitHub metadata or text logs.
It ran no local product, compiler, test, analyzer, lint, installation, or device command.
No build artifact was downloaded. No cleanup occurred.

The platforms do **not** have full functional parity.
Basic C/C++ execution exists in source across the six native platforms.
Compiler targets, system access, editor services, and runtime evidence differ.
Source support, hosted build success, and device execution are separate claims.

## Capability matrix

| Capability | Windows / Linux | macOS | Android | OHOS | iOS |
| --- | --- | --- | --- | --- | --- |
| Compiler used by editor Run | Selected host Clang or GCC | Selected host compiler, normally Apple Clang | Packaged Android LLVM | Packaged LLVM 22.1.0 / LLD | Packaged LLVM 22.1.0 / LLD |
| User program execution | Native child process | Native child process, subject to release sandbox | Native Android shared object through executor | WASI 33, WasmEdge interpreter | WASI 33, WasmEdge interpreter |
| Language mode | C17/C11 and C++20/17/14/11 probes | Same host probes | C17 / C++20 source path | C17 / C++20 source path | C17 / C++20 source path |
| Selected and mixed source files | Implemented | Implemented | Implemented | Implemented | Implemented |
| Editor Run input | Finite `input.txt`, then EOF | Same | Finite input file | Finite input file | Finite input file |
| Stop and fresh Run | Supervised child cleanup | Same code; signed-app behavior unverified | Executor/process cleanup | Cooperative compiler/runtime cancellation | Cooperative compiler/runtime cancellation |
| Unsaved Clang diagnostics | Missing native analysis bridge | Missing native analysis bridge | Missing dispatch | Implemented snapshot analysis | Missing dispatch |
| Compiler commands in terminal | Real host shell | Real host shell; sandbox behavior unverified | No native delegate or OS-shell fallback | Restricted compiler/program delegate | No native delegate or OS-shell fallback |
| Semantic completion / hover / definition | No integrated service found | Same | Same | Same | Same |
| C/C++ debugger | No provider configured | Same | Same | Same | Same |
| Current device or installed-app parity proof | Incomplete | Incomplete | Incomplete | Incomplete | Incomplete |

Language mode selection does not prove complete C++20 or standard-library conformance.
Native threads, exceptions, RTTI, and operating-system APIs depend on the selected toolchain.
The table does not claim that every native compiler capability is exposed by the product.
Android entries describe the available LLVM route.
When LLVM is unavailable, Android C can use the legacy native or Dart interpreter fallback.
C++ has no such fallback. Accepted compile/runtime failures do not trigger fallback.
Desktop terminal lookup does not follow Forge's selected compiler directory or family.

## Desktop baseline

`lib/clang_runner.dart:169` selects the host process route.
`lib/toolchain/toolchain_lookup.dart:31` defines compiler discovery and preferences.
Dialect probes choose C17 with C11 fallback, and C++20 with older fallbacks.
Compiler versions are probed rather than pinned globally.

The runner compiles each selected translation unit with an explicit language mode.
It uses C++ linking when any selected unit is C++.
It includes the project and project include directories.
Linux adds `-lm` (`lib/clang_runner.dart:416`).
No cross-target, custom link configuration, or explicit `-pthread` is supplied.
Generated programs use the host driver's default target and libraries.
A universal macOS application does not imply universal user-program output.

Desktop installers do not guarantee a bundled compiler.
Windows offers optional managed LLVM-MinGW and WinLibs packages
(`lib/toolchain/windows_toolchain_packages.dart:55`).
Linux setup uses distro packages through `pkexec`.
macOS setup uses `xcode-select --install` (`lib/toolchain/toolchain_setup.dart:640`).

Run reads `input.txt`, closes stdin, and exposes separate program output streams.
Compile/link diagnostics are merged into run stderr
(`lib/clang_runner.dart:404` and `lib/clang_runner.dart:425`).
Stop waits for child cleanup and returns 130.
The adapter supplies no user-program timeout.
Compiler discovery precedes the returned cancel handle and has per-probe timeouts.
Repeated builds share `.qfli/build/forge`, so this is not an isolated concurrent-build API.

The selected toolchain's runtime directories enter the child environment only
(`lib/clang_runner.dart:295`).
The real terminal shell may therefore resolve a different compiler.
Windows and Linux native programs use host permissions and APIs.
macOS release enables App Sandbox (`macos/Runner/Release.entitlements:5`).
Its signed-app compiler access, subprocesses, filesystem, network, and library loading need runtime evidence.
Shared Dart process code does not establish macOS parity.

## Android

`lib/clang_runner.dart:117` selects `AndroidClangRunner` with the chosen translation units.
`AndroidToolchain.kt:17` selects packaged ARM64 or x86_64 ELF tools and matching resource assets.
It validates the manifest, sysroot, target triple, and target API.
Build sources pin LLVM/Clang 15.0.7 at `8dfdcc7b7bf66834a761bd8de445840ef68e4d1a`,
NDK `27.0.12077973`, and default API 21.
The package combines LLVM 15 frontends with NDK Clang 18 runtime archives and NDK libc++.
It is not a single-version LLVM runtime (`native/toolchain/package-android-llvm.ps1:142`).

`NativeCompilerBridge.kt:201` compiles selected units as C17 or C++20 PIC objects.
It uses packaged libc++ headers, project include paths, and C++ linking for mixed projects.
LLD links a shared object with 16-KiB page settings, `-latomic`, and `-lm`.
The executor loads that object with `dlopen` and invokes exported `main` in a separate process
(`native/toolchain/android-executor.c:40`).
It supplies argv[0] only; there is no user argument contract.

The native bridge streams finite `input.txt` into stdin, then closes it.
It reads separate output streams as UTF-8 lines.
The executor creates a process group and a parent-death signal.
Cancellation kills the group, including descendants (`NativeCompilerBridge.kt:169`).
However, the Dart wrapper has a five-second cancellation deadline.
On timeout it synthesizes status 130 without confirming Kotlin cleanup or the final exit event.
The timeout case remains unverified.

Android C may fall back only when the LLVM backend is unavailable.
The fallback selects legacy native C or the Dart interpreter
(`lib/android_clang_runner.dart:13`, `lib/forge_runner_native.dart:29`, `lib/c_runner.dart:82`).
C++ has no fallback. Accepted compilation/runtime errors are returned unchanged.
Do not attribute fallback language behavior to LLVM.

The bridge dispatches only start/cancel, so unsaved native analysis is unavailable.
No semantic completion or debugger protocol was found.
The source chooses C/C++ by a lowercased extension but omits explicit `-x`.
Uppercase `.C` therefore risks a mismatch with Clang's extension inference
(`NativeCompilerBridge.kt:204`, compared with desktop `lib/clang_runner.dart:384`).
This is an inspected source risk, not a reproduced current-device failure.

Historical x86_64 API 37 evidence covers eight engine cases and editor C++ Run.
Those cases include exceptions, mixed linking, streams, diagnostics, crash isolation,
child cancellation, and a fresh run (`.trellis/spec/backend/android-runtime.md:118`).
They do not establish current APK or ARM64 behavior.
No current evidence proves `std::thread`, RTTI, `std::filesystem`, or the wider NDK API surface.
Java framework/JNI APIs are not exposed by the executor contract.

Run `46179847862` built both native packages and both APKs at the audited revision.
The APKs use ephemeral debug signing. The run did not install or execute an APK.
The existence of `tool/android_native_audit.dart` is not a new device result.

## OHOS

The active route is `lib/clang_runner.dart:136`, the Dart native channel,
`ohos/entry/src/main/ets/plugins/QfliCNative.ets:644`, and `qfli_ohos_portable.cpp`.
`ohos/entry/src/main/cpp/CMakeLists.txt:22` selects the portable bridge.
The legacy native-child source is not the active route.
The compiler and interpreter are native ARM64; user programs target WASI.

Pins in `native/toolchain/portable-dependencies.json` select LLVM 22.1.0,
WASI SDK 33, and WasmEdge commit `845df599`.
The runtime forces interpretation and caps guest memory at 256 MiB
(`native/portable/wasm_runtime.cpp:287`, `native/include/qfli_wasm_limits.h:4`).
OHOS enables the WASI threads target before compilation.
The host supports up to 32 concurrent guest workers.
Source supports C17, C++20, mixed units, exception handling, and thread cleanup.

The terminal accepts simple `clang`/`clang++` commands and explicit relative program paths.
It supports selected compilation flags, objects, and archives.
It rejects unsupported flags such as `-L`, `-l`, `-x`, and `-Wl`
(`native/compiler/compiler.cpp:291`).
This is not a complete shell, build system, or Clang driver interface.
Program argv is supported on this terminal route.
Editor Run remains finite-input execution.

WASI preopens the project or terminal working directory and inherits no host environment.
It does not provide native OHOS ABI, arbitrary libraries, or process APIs.
General socket/network parity is unproven; the app manifest has no INTERNET permission.
The app uses an instruction cost limit of zero.
Compiler cancellation is cooperative; synchronous LLD returns before cancellation is observed.
Compiler faults have different isolation from desktop child processes.

Historical phone evidence passed 212 cases on 2026-10-16.
`ohos-portable-device-2026-10-16.json` records its source and HAP hashes.
Separate production UI evidence records Run, Stop 130, and a fresh Run.
These records predate later analysis and terminal changes and do not verify `e3bc51a` on a device.

## iOS

The route is implemented, not a missing compiler stub.
`ios/Runner/NativeCompilerBridge.mm:276` calls `qfli_compiler_compile`.
Line 303 calls `qfli_wasm_run`.
It validates bundled WASI resources and uses the shared LLVM/LLD interpreter path.
Source supports selected mixed units, project includes, finite input, output/status,
exceptions, cancellation, cleanup, and fresh runs.

Dispatch only accepts `start` and `cancel` (`NativeCompilerBridge.mm:379`).
Other methods return `FlutterMethodNotImplemented`.
The bridge does not call compiler command/options, argv, analysis, or thread opt-in APIs.
Compiler sessions default to threads disabled (`native/compiler/compiler.cpp:43`).
The shared runtime's thread host does not establish iOS product thread support.
RTTI is not explicitly disabled, but no iOS RTTI execution proof was found.

Missing generated package configuration or bundled resources returns unavailable.
There is no silent C fallback.
Guest memory is limited to 256 MiB, with no JIT or generated native code execution.
WASI does not establish native desktop ABI, process, networking, or library parity.
An LLD failure can disable further linking until restart (`native/compiler/compiler.cpp:147`).

Current iOS cloud evidence is build, link, and package evidence only.
The three device/simulator slices and the assembled XCFramework passed.
The unsigned IPA consumed native artifact `15280636757` from the same run.
Its provenance states `deviceRuntimeVerified: false`.
The native package states `appExecutionVerified: false`.
No current-source simulator execution smoke was found.
`ios/RunnerTests/RunnerTests.swift:7` contains no runtime test implementation.
The six Dart native-runner tests use mocked channels.
No signed physical-device runtime acceptance is claimed.

## Shared editor and terminal gaps

`lib/main.dart:29` installs `ForgeCodeAnalyzer` globally.
It calls `analyzeStart` and reports unavailable on a missing bridge
(`lib/forge_code_analyzer.dart:135`).
OHOS implements this method with snapshot VFS and Clang syntax/type diagnostics.
Android and iOS only dispatch start/cancel
(`android/app/src/main/kotlin/com/example/qflistudio/c/NativeCompilerBridge.kt:46`,
`ios/Runner/NativeCompilerBridge.mm:377`).
OHOS dispatch is at `ohos/entry/src/main/ets/plugins/QfliCNative.ets:424`.
Its native analysis call is at `ohos/entry/src/main/cpp/qfli_ohos_portable.cpp:274`.
Desktop hosts register generated plugins but have no equivalent analysis bridge.
Unavailable analysis must not be reported as a clean diagnostic result.

This analysis uses `SyntaxOnlyAction` / `ParseSyntaxOnly`.
It is not code execution or the Clang static analyzer.
It covers supplied open translation units and the active header, not every closed project source.

No semantic completion, hover, definition, or symbol-navigation service was found in product wiring.
The core SymbolsBar inserts punctuation (`lib/editor/symbols_bar.dart:113` at the core pin).
Formatting uses a lightweight whitespace/brace formatter, not clang-format
(`lib/services/code_formatter.dart:13` at the core pin).
The Forge profile provides no C/C++ debugger.
Core debug controls reject a missing provider (`lib/editor/editor_debug_controller.dart:298`).
UI panels alone do not establish debugging support.

Run saves owner buffers and selects the file/project entry; it does not run selected text.
The pinned core implements this in `lib/editor/editor_page.dart:2929` and `:3142`.
No project `compile_commands.json`, general custom flags, or Run argv settings are exposed.
The desktop environment page controls compiler family and directory.
Android/iOS terminal execution has neither the OHOS delegate nor a real-shell fallback.

The editor audit checked the pinned core with `git show`, not an unpinned sibling checkout.
The sibling HEAD was `bdf86f922eb259f191f4313508ed7156493b0cf1`.
Thirteen inspected blobs matched the pin, but the report remains scoped to the pin.

## Current cloud baseline

GitHub Actions run `46179847862`, attempt 1, succeeded at exact application `e3bc51a`.
It ran from 2026-11-28T19:11:15Z to 2026-11-28T20:56:11Z.
All 20 jobs succeeded. GitHub listed 28 unexpired artifacts during this audit.
Those comprise the old seven application artifacts, seven Flutter archives,
and fourteen native packages, slices, resource archives, and diagnostic archives.
This result does not validate the pending separate-upload workflow.

The hosted Windows job `141086697083` reported no analysis issues and 268 passing tests.
Its desktop fixtures used real hosted GCC/G++ for C/C++ Run and Stop 130.
The Python helper job `141086696572` reported 112 passing tests.
Mobile Dart runner tests mocked platform channels and events.
Desktop package jobs and mobile native/application jobs also passed.
Package structure and cross-link checks do not establish installed-app or device behavior.

Selected iOS metadata:

| Item | Identifier | SHA-256 |
| --- | --- | --- |
| Native iOS artifact | `15280636757` | `680d592e5f554c0ac8ea04ea4dcf8f7b58128a4aa327f7d2d5984fef6d2ce10c` |
| Unsigned iOS artifact | `15280334007` | `92b44b207e942ede2f6683d7651a03a68f3d2bb2536f43a2e2360c7c3ad14d7b` |
| Unsigned IPA job | `141112640234` | Not an artifact digest |

The artifact digests describe GitHub artifacts, not individual installer-file checksums.
Both listed artifacts expire on 2026-12-28.
Historical Linux portable fixtures, old Android emulator results, and OHOS phone results retain their original scope.
They cannot be transferred to another platform or the current application revision.

## Follow-up gates

1. Publish and run the desktop upload change on GitHub-hosted runners.
2. Verify all seven raw artifact filenames and three evidence archives on the exact new revision.
3. Decide which missing analysis, terminal, argv, options, and thread features are product requirements.
4. Add platform dispatch only after defining those capability contracts.
5. Run current-source simulator and device behavioral matrices where supported.
6. Verify installed desktop Run/Stop and toolchain selection, including the macOS release sandbox.
7. Treat signing, notarization, and physical-device acceptance as separate open gates.

This task does not implement the LLVM parity gaps or close device acceptance.
