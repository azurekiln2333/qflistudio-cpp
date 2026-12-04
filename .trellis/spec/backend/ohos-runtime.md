> 发布状态（2026-11-25）：本地 `main` 包含 OHOS 终端和启动页改动。
> `b5896d9` 合并桌面内容，`9e34dcc` 修复测试换行。
> 这些提交尚未推送，GitHub 也未验证这些源码。
> 历史运行 `44822103705` 对应 `f2529c3`。
> 构建全部交给 GitHub Actions，本地不再构建。
> 以下本地构建脚本只供追溯。它不是当前指令。

# OHOS LLVM / WASI Runtime Contract

## 1. Scope / Trigger

Applies to `package-ohos-portable.ps1`, `build-ohos-portable.sh`,
`qfli_ohos_portable.cpp`, `QfliCNative.ets`, the native module declarations,
`EntryAbility` registration and the OHOS Dart native route. Shared compiler
and interpreter contracts live in [portable-runtime.md](./portable-runtime.md).

The current app route compiles C/C++ with signed in-process LLVM 22 and LLD,
then interprets WASI Wasm data with signed WasmEdge. It does not execute fresh
OHOS machine code. OHOS SDK APIs and the native OHOS ABI are not WASI APIs.

## 2. Signatures

```powershell
./native/toolchain/package-ohos-portable.ps1 `
  [-DependencyDirectory <verified-archive-directory>] [-ProjectRoot <repo>] `
  [-OutputArchive <resource-zip>] [-Python <python-3.11-or-newer>]
```

The module remains `libqfli_ohos_runner.so`:

```typescript
create({toolchainRoot: string, onEvent: (event: RunnerEvent) => void}): RunnerHandle | null;
run(handle, projectPath, entryFile, sources: string[], cacheDirectory): boolean;
terminal(handle, projectRoot, workingDirectory, command, arguments: string[], cacheDirectory): boolean;
cancel(handle): void;
destroy(handle): void;
```

`RunnerHandle` is the returned opaque external itself; never access `.native`.
Legacy executor/compiler/linker/runtime path options are optional declarations
for source compatibility and are unused by this backend. The type package is
`cpp/types/libqfli_ohos_runner/`, registered by `entry/oh-package.json5`.

The private interop bridge additionally exposes:

```typescript
reserveBackend(cacheDirectory: string): BackendLease | null;
releaseBackend(lease: BackendLease): boolean;
createInterop({toolchainRoot, backendLease}): RunnerHandle | null;
startInterop(handle, {action, projectPath, entryFile, cacheDirectory,
  stdinPresent, stdin, argv, timeoutMs}): Promise<InteropNativeOutcome>;
stopAndRelease(handle): Promise<{runtimeStopped: boolean, resourcesReleased: boolean}>;
```

`InteropNativeOutcome` contains `exitCode`, `text`, `outputTruncated` and owned
`artifact: Uint8Array`. Only a successful source compile returns artifact bytes.
The existing editor `RunnerOptions` also accepts an optional `backendLease`.
These private fields do not extend the external Want/request contract.

MethodChannel `qfli_forge/native` retains `start({runId,type,projectPath,entryFile,
sources?}) -> {available:boolean}` and `cancel({runId})`. EventChannel
`qfli_forge/native/events` retains independent stdout/stderr line events and
one terminal `{runId,kind:'exit',exitCode}`. Dart subscribes before starting.
`terminalStart({runId,projectPath,workingDirectory,command,arguments})` uses the
same active slot, preparation, event stream and cancellation as `start`.
`forgeProfile.terminalCommandDelegate` selects this route on OHOS. Both Dart
entry points share one broadcast EventChannel subscription and run-ID counter.

## 3. Contracts

- Pin LLVM 22.1.0, WASI SDK 33.0 and WasmEdge commits from
  `native/toolchain/portable-dependencies.json`. Apply and record all checked
  runtime patches, including OHOS musl and interruptible polling fixes.
- Package data directly from SHA256-checked source archives. Include dependency
  license notices. Reject path traversal, duplicate entries and special files.
  Exclude host `bin/`, alternate no-EH and LTO trees. ZIP names use `/`.
- Resource asset is `qfli_toolchain/ohos-wasi.zip` plus an ASCII `.sha256`
  sidecar. SDK paths remain `share/wasi-sysroot/` and `lib/clang/22/`.
  Include common C headers/libraries, EH libc++/libc++abi/libunwind, startup
  objects, SjLj/process-clock archives and compiler builtins for both
  `wasm32-wasip1` and `wasm32-wasip1-threads` layouts.
- Manifest format is `formatVersion:2`, `llvmVersion:'22.1.0'`,
  `wasiSdkVersion:'33.0'`, exact compiler/runtime commits,
  `targetTriple:'wasm32-unknown-wasip1'`,
  `supportedTargets:['wasm32-unknown-wasip1','wasm32-unknown-wasip1-threads']`,
  `runtime:'wasmedge-interpreter'`, `execution:'interpreter'`, `jit:false`,
  `threading:'wasi-threads'`, `maxWorkerThreads:32`. It records runtime patch
  hashes, the resource inventory digest and key-file path/size/SHA256 entries.
- Stream raw ZIP bytes using the HAP descriptor's exact offset and length.
  Bound buffers, handle short reads/writes and close both descriptors. Verify
  the copied ZIP against the signed HAP sidecar before decompression. Remove
  the temporary ZIP on success and failure.
- Use `filesDir/forge-toolchain/ohos-wasi/<versionCode>-<updateTime>-wasi33-layout2`.
  Validate manifest/version/targets/interpreter/thread settings and required
  file sizes. Verify key-file hashes after extraction and on the first cached
  use of each app session. Re-extract a corrupt cache. Write `.ready` last.
- ArkTS emits `QFLI_OHOS_TOOLCHAIN_PREPARE_FAILED` on unavailable resources and
  `QFLI_OHOS_TOOLCHAIN_CACHE_INVALID` when repairing failed cached hashes.
  Native `create` throws `QFLI_NATIVE_INIT` on invalid resource paths or NAPI
  failures; preserve its exact message in MethodChannel `QFLI_NATIVE_FAILED`.
- Source lists follow [source-selection.md](./source-selection.md): explicit
  lists are authoritative; only absence enables discovery. Native validates
  absolute canonical readable project-local files, extensions, uniqueness and
  selected-entry membership, including symlink destinations.
- OHOS opts into `qfli_compiler_set_threads(session,true)` before compiling.
  Other callers retain the default single-thread target. Compile C17/C++20
  units separately, link with the EH/SjLj/process-clock libraries and publish
  `program.wasm` only after successful completion and cancellation checks.
- Each run uses `mkdtemp` under a validated writable cache. Open finite
  `input.txt` or `/dev/null`; preserve borrowed stdout/stderr descriptors and
  process cwd. Drain the two pipes concurrently while compilation/execution
  runs. Never redirect the app's process-wide standard streams.
- One external handle accepts one successful run. Its worker owns shared state
  separately. Cancel/destroy/GC request cancellation; session mutexes exclude
  cancellation from compiler/runtime destruction. Repeated cancel/destroy is
  safe. Exit follows session destruction, stream drain and private-tree cleanup
  without following symlinks. Buffer incomplete UTF-8 per stream before NAPI.
- Shared-memory modules receive one shared `env.memory`, one WASI descriptor
  table, and `wasi.thread-spawn(i32)->i32`. Each guest thread gets a separate
  VM invoking `wasi_thread_start(tid,arg)`. Limit concurrent workers to 32,
  reclaim completed slots and keep positive thread IDs unique within the run.
- A thread-group mutex protects startup, slots and process-exit state. Override
  WASI `proc_exit` before its module is finalized; a child's process exit stops
  the group and preserves the first exit code. Child traps stop the group with
  runtime failure. Repeatedly cancel every active VM through startup until all
  async executions join. Keep the AST, shared memory and WASI imports alive
  until then. Main exit also stops detached workers. Never join under the
  callback mutex.
- The shared-memory-growth patch serializes the returned old page count and
  growth commit. Interpreter size/bounds read an atomic count; imported worker
  VMs snapshot live memory limits under the growth lock. Preserve stable memory
  addresses while other workers access existing pages. Collect ready workers
  again before main-exit cleanup so completed detached traps retain status 125.
- Keep the active ArkTS slot during asynchronous preparation. Cancel or listener
  disconnect during preparation remains accepted cancellation, terminal 130
  after preparation cleanup. Preserve diagnostics, nonzero statuses and empty
  output lines. Missing resources report unavailable without a C-only fallback.
- Terminal compiler commands accept exactly `clang` and `clang++`, tokenize
  quoted operands once in Dart, and preserve the sandbox cwd without `chdir`.
  Confine source, object/archive, include and output paths to the canonical
  sandbox root. Compile and link in process; publish explicit/default output
  only after success. Compilation never starts the program automatically.
  Explicit `./program` or `../program` executes an existing confined module;
  forward argv to WASI and use cwd/input.txt for finite input. Shell pipelines,
  redirection, chaining and globs retain the shared sandbox diagnostics.
- A stop received while the delegate awaits toolchain preparation must reach
  the cancel callback when `SandboxShellBackend.runStreams` attaches it.
- Historical production builds used `tool/build_ohos_release.ps1`. Current
  production builds run only on GitHub with the reviewed pinned core revision;
  do not run that local build script. Preserve the dependency-resolution guard:
  refresh pub dependencies and verify core/re_editor resolve to the selected
  reviewed sources. Never leave
  `.dart_tool/package_config.json` pointing at an ignored shared-core snapshot.
  Rebuild/stage compiler and runtime adapters after native API changes before
  HAP linking; a header or NAPI call alone cannot update the static archives.
- Package only ARM64: retain `externalNativeOptions.abiFilters: ['arm64-v8a']`
  and Flutter `--target-platform ohos-arm64`. Use
  `nativeLib.filter.excludes` for `**/x86_64/**` and `**/armeabi-v7a/**`
  to exclude dependency libraries from the HAP as well. Putting these patterns
  under `nativeLib.debugSymbol.exclude` only changes symbol stripping and does
  not exclude them from packaging. Verify the final HAP's native library paths
  and ELF machine types, not just the CMake build target.
- The OHOS launch view is an ArkUI `StartupSplash` supplied through
  `FlutterPage.splashScreenView`, following JVMX. Dart must defer its first
  engine frame before `runApp` and release it after bootstrap and the ready
  page's layout, including a `finally` release on failure. Progress travels
  through `qflistudio/platform.startupProgress` to the native event hub; accept
  only finite numbers and clamp them to 0..1. Unsubscribe when the view leaves.
- `OhosStartup.complete` measures its display floor from entry with a
  cancellable `Timer` in the active Zone. Complete the floor immediately for
  nonpositive durations. After successful loading, await that gate alongside
  the settle delay, then await `endOfFrame`. Cancel the timer in `finally`
  before releasing the frame, including when loading fails. Do not combine
  a wall-clock `Stopwatch` with fake-time widget delays. Widget tests assert
  unresolved-load hold, the exact floor boundary, ready-home layout before
  release and failure without an orphan timer.
- Keep AppScope `app_icon.png`, entry `icon.png`, and Flutter
  `assets/app_icon.png` in sync. Native resource compilation can resize PNGs,
  so inspect packaged artwork as well as the Flutter asset hash. Check the
  HAP bundle ID and explicitly launch it on device: changing `.forge` to
  `.cpp` creates a separate installation, and the old launcher entry may still
  open an earlier build. Do not uninstall an existing app to refresh its icon.

## 4. Validation & Error Matrix

### Private interop ownership

- `createOhosReceiverRuntime(ports)` exposes Core's synchronous `startRuntime`.
  Its ports require the shared cache directory, monotonic clock, SHA-256,
  `prepareToolchain(control)` and explicit retryable
  `releasePreparation(control): Promise<boolean>`. The optional native port is
  an injected test seam; production defaults to the actual NAPI module.
- Validate the source entry, empty options, binding and finite-input policy
  before admission. Copy stdin and argv, reserve natively before preparation,
  then defer preparation, launch and publication until the handle returns.
  Every continuation uses the original deadline and a latched stop reason.
- A native worker can release its reservation on verified teardown. Therefore
  preparation-owned temporary cleanup must finish before native dispatch.
  Stop awaits actual preparation, native work and artifact publication to
  settle. Failed cleanup retains ownership and permits a real retry.
- Copy complete native WASI bytes into the Core artifact descriptor and await
  `publishArtifacts` before successful compile completion. Grant failure is a
  failure; an injected grant fixture establishes no ordinary-app OS grant.
- Editor run, analysis and terminal reserve the same backend before preparing
  resources. Preserve existing channel errors/events and uncontended behavior.
  Retain the active owner after failed cleanup; never infer ownership release
  from the Flutter event sink or an attempted cancellation.
- Keep the private adapter unrooted until actual Ability, staging, identity,
  clock and grant ports satisfy the owner contract. No-op revoke, file deletion
  or input-FD close cannot establish producer-scoped OS revocation.

- Reserve the application's shared cache directory before asynchronous resource
  preparation. The native owner and a nonblocking directory-FD `flock` exclude
  other Ability runtimes/processes using that directory. Bind its device/inode
  to the lease and recheck it at launch. A supplied invalid or consumed lease
  never falls back to automatic acquisition. Directory-lock failure rejects.
- A successful create binds a lease to one handle; launch is a separate step.
  After launch, external release cannot close the lock before native cleanup.
  Release by an old already-released lease cannot affect a successor. Preserve
  existing automatic reservation for editor callers without an explicit lease.
- Interop accepts one canonical selected source, no source list or compiler
  options. Compile never runs user main. Explicit stdin, including empty, wins;
  absence snapshots staged `input.txt`, or uses EOF when absent. Bound the
  explicit UTF-8 input to 4096 bytes and fallback snapshot to 262144 bytes.
- Drain both streams concurrently after the shared retained UTF-8 prefix reaches
  4096 bytes. Set truncation and discard further retained bytes without creating
  interop streaming callbacks or an unbounded native-to-ArkTS event queue.
- Capture the steady-clock budget synchronously at native admission. A watchdog
  requests cancellation; fence compiler/runtime launch, artifact export and JS
  Promise delivery. Export verified complete WASI bytes, at most 32 MiB, before
  scratch deletion. Cancel/failure/late delivery returns no artifact.
- Completion and stop confirmation are separate. Confirm stop only after actual
  sessions, descriptors, readers and scratch cleanup. Failed deletion retains
  the owner and returns `resourcesReleased:false`; retry after repair is real
  cleanup, not inferred from an exit event. A stop work item holds its external
  handle reference through its last raw handle access, including failed retries.

| Interop condition | Required result |
| --- | --- |
| Cache owner busy, wrong cache inode or consumed explicit lease | Reject admission/launch without an automatic fallback |
| Nonempty options/source list, malformed finite input or invalid budget | Reject private request before queued work |
| Cancellation/deadline before delivery | Status 130/124 and no exported artifact |
| Scratch deletion or descriptor cleanup failure | Retain ownership and return false cleanup confirmation |
| Repeated successful stop or stale lease release | Idempotent result without touching successor ownership |

| Condition | Required behavior |
| --- | --- |
| Dependency archive SHA mismatch, unsafe/special SDK entry or missing required resource | Fail packaging without replacing the previous ZIP |
| ZIP/key-file SHA mismatch | Reject or repair cache; never create a runner from unchecked resources |
| LLVM/WASI/target/JIT/thread manifest mismatch | Rebuild extraction; report unavailable if the packaged data remains invalid |
| Missing listener, malformed run fields, another active run | `missing_listener`, `invalid_run`, `runner_busy` respectively |
| Outside-project/duplicate/unreadable source or missing selected entry | Reject run; stderr and exactly one exit 127 |
| Native initialization throws | Forward exact message as `QFLI_NATIVE_FAILED`; release the active slot |
| Compile/link failure | Actual nonzero status and diagnostics; no stale module execution |
| Input resource or interpreter setup fails | Diagnostic and nonzero status |
| Wasm trap / child-thread trap / cost limit | Runtime status 125; app and subsequent runs remain usable |
| Program/child process exit | Preserve actual process status; stop remaining guest workers |
| More than 32 concurrent guest workers | WASI thread-spawn returns negative error; no resource leak |
| Accepted stop, including atomic wait or child sleep | Cancel every VM and join, then exactly one exit 130 |

## 5. Good / Base / Bad Cases

- Private interop good: compile one source without calling main, copy WASI bytes
  before cleanup, and retain the independent bytes after scratch removal.
- Private interop base: host NAPI and selected SDK compilation establish their
  stated source/host coverage; actual OHOS locking/grants remain platform gates.
- Private interop bad: release a reservation on Promise settlement alone,
  abandon underlying I/O with `Promise.race`, or infer revoke from file deletion.

- Good: actual app compiles original C/C++ sources, standard-library exceptions,
  thread/join, mutex/condition-variable and atomics examples, preserves statuses
  and accepts a fresh run after errors and cancellation.
- Base: actual host compiler/interpreter/NAPI tests pass and the signed HAP
  builds; phone execution remains a separate acceptance gate.
- Bad: describe WASI as the native OHOS ABI, enable JIT, silently replace the
  threading lessons, or infer ordinary-app execution from `hdc shell` results.

## 6. Tests Required

- Run `native/toolchain/tests/ohos-portable-bridge-regression.py` on a hosted
  runner with actual host Clang/WasmEdge and NAPI. Retain all legacy cases and
  exercise source-only compile/run, empty/fallback stdin, bounded floods,
  cancellation and delayed delivery, independent artifact bytes, worker/process
  directory-lock contention and real permission-induced cleanup failure/retry.
  `UV_THREADPOOL_SIZE=1` plus an outer timeout must catch stop/worker deadlocks.
  Source review alone does not execute or accept these cases.

- Run the actual package script and negative dependency-hash, missing-resource,
  traversal and special-file cases. Verify the resulting ZIP CRC, SHA256,
  manifest, both target layouts, notices and absence of host executables.
- `ohos-arkts-native-path-regression.cjs <typescript.js>` retains its historical
  filename but now tests production WASI preparation/start: realistic raw-FD
  slices/short I/O, archive and key-file hash failures, cache repair, incompatible
  manifest/JIT/thread settings, prepare cancellation, init-error propagation,
  blank/split lines and actual exit status. Native-library metadata is unused.
- Run the common portable compiler/runtime gates and actual OHOS NAPI bridge
  tests. Cover both default nonthread and opted-in thread targets, EH/SjLj,
  process clocks, large independent streams, destruction/GC and fresh recovery.
- Thread gates include original cpp090–093 unchanged, 32-worker rejection,
  more than 32 sequential creations, detached cleanup, child exit/trap,
  atomic-wait/CPU/sleep cancellation and subsequent successful runs.
- Run `ohpm install` and hvigor for ArkTS/SDK checking. Host binaries must be
  rebuilt after runtime changes; an older probe without the Threads proposal
  rejects these modules as `malformed limits flags`.
- Phone gate: require `QFLI_C_OHOS_AUDIT` with `ok:true` from the actual owning
  app, inspect every case, and exercise ordinary editor Run/Stop. Record exact
  HAP/device/ABI/results; host and build checks do not establish phone success.
- Terminal phone gate uses `tool/ohos_terminal_audit.dart` and requires
  `QFLI_OHOS_TERMINAL_AUDIT` with `ok:true`. Restore the signed production
  `lib/main.dart` HAP afterward, then verify the ordinary terminal and shared UI.

## 7. Wrong vs Correct

Wrong: allow a GC finalizer or external release to close a launched owner's
directory FD while work or cleanup remains active.
Correct: bind once, fence external release after launch, and keep ownership until
verified cleanup closes that owner's open-file description.

Wrong: keep retrying `execve` against installed Clang after release-app EACCES.
Correct: use the signed in-process compiler and interpreter for the ordinary
phone route and report the real native-code restriction separately.

Wrong: interpret native-child API error 16010004 as device error 801.
Correct: 16010004 is `NCP_ERR_MULTI_PROCESS_DISABLED`; the 2026-10-16 phone
probe found the API but multi-process mode was disabled. The SDK documents
device restrictions separately. Do not change system security parameters to
claim a normal-app pass.

Wrong: cancel only the main VM or destroy its imports while guest workers run.
Correct: repeatedly cancel every VM, join all workers and release shared
memory/WASI/AST afterward, then emit the terminal event.
