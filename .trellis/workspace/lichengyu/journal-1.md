# Journal - lichengyu (Part 1)

> AI development session journal
> Started: 2026-09-30

---



## Session 1: Forge tools and OHOS LLVM package
<!-- trellis-session: v=2 fp=a74c24c8afb30a17 -->

**Date**: 2026-09-30
**Task**: Forge tools and OHOS LLVM package
**Branch**: `main`

### Summary

Completed Forge tools, replaced the legacy C++ placeholder, built ARM64 Clang/LLD, and verified the portable OHOS headers/runtime package. User requested no further device debugging.

### Main Changes

- Integer conversion, fixed-width bit operations, and searchable ASCII tools use existing navigation.
- LLVM build supports arm64-v8a and x86_64; packaging validates ELF architecture, dependencies, version, and hashes.

### Git Commits

| Hash | Message |
|------|---------|
| `59aeb05` | feat(forge): add integer conversion bit operations and ASCII tools |
| `12d7ea7` | fix(forge): replace legacy C++ placeholder with native compiler runner |
| `e724903` | build(toolchain): package OHOS LLVM with headers runtimes and verification |

### Testing

- [OK] 40 Flutter tests passed; Flutter analyze reported no issues.
- [OK] ARM64 Clang and LLD built successfully; x86_64 configuration and architecture rejection passed.
- [OK] Clang 15.0.7 host cross compilation passed C headers, C++20 standard library, exceptions, and mixed C/C++ linking with the packaged configuration.

### Status

[OK] **Completed**

### Next Steps

- Integrate the toolchain into the actual HarmonyOS App runtime. App execution, output streaming, and cancellation remain unverified; retain the existing C fallback until the replacement is proven.
- Device debugging was stopped at user request. ARM64 archive: native/build/qfli-forge-llvm-15.0.7-ohos-arm64.tar.gz (63511308 bytes); SHA256 2854cf2a57c59439b1fa26ead01a113550ecb6db0b85e1aa87d7e44b0d4540e4.


## Session 2: Android LLVM runtime and native startup progress
<!-- trellis-session: v=2 fp=83dad13f33c60e29 -->

**Date**: 2026-10-01
**Task**: Android LLVM runtime and native startup progress
**Branch**: `main`

### Summary

Completed Android LLVM C/C++ integration, dual-ABI packaging and native startup progress based on qflistudio. Local validation only; device debugging and HarmonyOS execution were not performed.

### Main Changes

- Packaged actual LLVM 15.0.7 ARM64/x86_64 compilers, LLD, resources and isolated executor.
- Added asynchronous Android compilation/output/cancel bridge and streaming Dart client.
- Normalized resource ZIP entry paths for Windows PowerShell 5 and added an APK rejection gate.
- Added native startup icon/progress with matching light/dark backgrounds; defer Flutter until bootstrap and home layout finish.

### Git Commits

| Hash | Message |
|------|---------|
| `a3c1d4b` | build(android): package LLVM toolchains and verify APK artifacts |
| `2a16d36` | feat(android): run C and C++ with packaged LLVM |
| `398b093` | fix(android): normalize LLVM resource archive paths |
| `4f86187` | fix(android): keep native startup progress until Flutter renders |

### Testing

- [OK] All 56 Flutter tests and Flutter analyze passed.
- [OK] Final Android assembleDebug and lint passed, with zero lint errors and one existing resource-directory warning.
- [OK] Each ABI passed eight cross-linked fixtures, four exported main checks and two compiler/linker error gates.
- [OK] Windows PowerShell 5 verifier passed final APK ELF architecture, dependencies, loader, hashes, resources and 16 KB alignment.

### Status

[OK] **Completed**

### Next Steps

- Device execution, SELinux, actual page-size behavior and startup visuals remain unverified under the user's no-debugging instruction.
- APK: build/app/outputs/flutter-apk/app-debug.apk (189218686 bytes), SHA256 883c7ee2c18690535dce71fa8c80e67cdfcf5941bc4ce3373c8b57d8ae1f76c3.


## Session 3: OHOS LLVM repairs, Android build and curriculum acceptance
<!-- trellis-session: v=2 fp=3410fb8a48b11c50 -->

**Date**: 2026-10-15
**Task**: OHOS LLVM repairs, Android build and curriculum acceptance
**Branch**: `main`

### Summary

Scoped qfli_c delivery with three Herdr Pi reviewers; source, host and build checks pass. OHOS actual app acceptance remains pending on physical phone unlock (10106102).

### Main Changes

- Repaired installed OHOS LLVM layout, NAPI and resource/process lifecycle; preserved user signing changes.
- Built production and diagnostic OHOS HAPs and ARM64/x86_64 Android APK; no Android device actions.
- Audited 100 C and 100 C++ pairs: zero placeholders; 400 current live rows match staging; regeneration unnecessary.
- Reissued tasks to verified Herdr workspace w6:p4/w6:p5/w6:p7 only; root serialized conventional commits.

### Git Commits

| Hash | Message |
|------|---------|
| `797d9b7` | fix(ohos): integrate installed LLVM runtime and harden native bridge |
| `49a7579` | test(ohos): audit all C and C++ curriculum examples in the app |
| `cccc0b8` | test(content): verify 200 substantive C and C++ curriculum pairs |
| `7f92787` | fix(build): restore platform adapters and exclude generated analysis inputs |
| `1f5da12` | docs(ohos): record runtime contracts and platform acceptance evidence |
| `ca88979` | docs(content): finalize curriculum review and pending device gates |

### Testing

- [OK] Full Flutter analysis: zero issues; 176/176 VM tests; seven actual native bridge/executor/NAPI host groups passed.
- [OK] OHOS SDK syntax/cross-link and final HAP exact hashes passed; Android ABI, ELF, resource and signature checks passed.
- [OK] Curriculum native: 200/200; negative probes: 10/10; focused content tests: 33; staged Edge filesystem/editor probe: 2/2.
- [OK] Both Trellis context manifests validate without truncation warnings; documentation whitespace and JSON gates pass.

### Status

**In progress — OHOS phone execution and ordinary UI acceptance pending.**

### Next Steps

- User unlocks nova 14 Ultra and keeps the screen on; run installed OHOS audit and require 210/210 actual app cases.
- Restore production HAP without deleting app data; verify ordinary Run/Stop and Tutorial/Examples UI. Keep tasks in progress until these gates pass.
- Older production Web integration/compiler and unavailable Apple acceptance remain separately unfinished.


## Session 4: OHOS C++ device acceptance and Android build completion
<!-- trellis-session: v=2 fp=4e2d85b02e78baa5 -->

**Date**: 2026-10-16
**Task**: OHOS C++ device acceptance and Android build completion
**Branch**: `main`

### Summary

Replaced the blocked OHOS process toolchain with signed in-process LLVM22/WASI33/WasmEdge interpretation. Real OHOS audit 212/212 and production C++ Run/Stop130/recovery pass. Completed the 200-pair curriculum task, verified Android build only, preserved existing data and workspace boundaries.

### Main Changes

- OHOS uses WASI ABI and an interpreter; native OHOS ABI/system-library linking is outside this execution route.
- All work stays in qfli_c; preserve pre-existing signing configuration and LICENSE. Shared-core acceptance uses committed snapshot 7768b91a3ea3591fc9d0b333cb177d08025277e7.

### Git Commits

| Hash | Message |
|------|---------|
| `53ea4bd` | fix(ohos): resolve native libraries inside the bundle sandbox |
| `06b0634` | fix(ohos): diagnose installed tool startup and verify process support |
| `514d722` | fix(runtime): recover portable compilation and add the OHOS NAPI adapter |
| `eebd56d` | fix(content): ship owned curriculum and correct WASI portability |
| `fe9e326` | test(android): verify release assets and both packaged ABIs |
| `245a99f` | feat(runtime): support WASI threads and synchronize shared memory growth |
| `d493efe` | feat(ohos): bundle in-process LLVM and the WASI interpreter |
| `731bb6e` | test(ohos): validate threaded cancellation without fixture warnings |
| `d4d1683` | docs(ohos): describe the in-process LLVM and WASI route |
| `9bd186c` | test(content): verify all curriculum examples with the final WASI runtime |
| `eb9d98d` | docs(trellis): record complete OHOS device and production UI acceptance |

### Testing

- [OK] Final repository analysis: zero issues; full Flutter VM suite: 178/178.
- [OK] Real phone: 212/212, including all 100 C and 100 C++ examples, exceptions, mixing, diagnostics, traps, thread cancellation and concurrent memory growth.
- [OK] Production main.dart signed HAP restored with install-r; ordinary C++ Hello, stop130, successful rerun, Tutorial/lesson and 200-entry Examples/detail verified.
- [OK] Final patched portable host curriculum 200/200; native curriculum 200/200; real NAPI host 31/31.
- [OK] Android ARM64+x86_64 release APK build, resource/ELF/16 KiB alignment and v2 signature checks pass; no Android device actions.

### Status

[OK] **Completed**

### Next Steps

- Keep the cross-platform runtime task in progress for independent iOS and Web gates. Five matching cpp remotes are authorized for normal main push; synchronization evidence is native/build/remote-sync-20261016.json.


## Session 5: OHOS Clang terminal and live shared UI delivered to 14 Ultra
<!-- trellis-session: v=2 fp=e20f31bf653fa567 -->

**Date**: 2026-10-17
**Task**: OHOS Clang terminal and live shared UI delivered to 14 Ultra
**Branch**: `main`

### Summary

Coordinated 3 pi agents through Herdr; fixed terminal routing, compiler archive linkage, early cancellation and stale shared-core resolution. 190 app tests, analysis, actual native and ArkTS regressions passed. 20 phone terminal cases passed; production HAP restored and ordinary terminal/editor Run Stop recovery plus About/title/My UI verified.

### Main Changes

- OHOS terminal compiler and program command bridge; live shared-core release dependency guard

### Git Commits

当次会话未创建提交。
后续提交收录了本次实现，不应倒填到会话日期。

| 后续提交 | 收录内容 |
| --- | --- |
| `b930c01` | 进程内编译器实现 |
| `d7345f1` | OHOS 终端桥接 |
| `a1a3bfe` | Dart 启动握手 |
| `3cc8a1f` | 终端命令委托 |
| `f834dbe` | 运行时测试 |
| `9511f4a` | 规范和交付记录 |

### Testing

- [OK] 190 application tests; 166 focused checks; actual native and ArkTS regressions; 20/20 phone cases and production UI Run Stop recovery

### Status

[OK] **Completed**


## Session 6: OHOS native startup and C icon delivered
<!-- trellis-session: v=2 fp=b8fcaffc17a50dce -->

**Date**: 2026-10-17
**Task**: OHOS native startup and C icon delivered
**Branch**: `main`

### Summary

Matched JVMX ArkUI startup through deferred first frame and progress, synchronized icon resources, built and installed the signed .cpp production HAP, and captured native splash/home/About on nova 14 Ultra.

### Main Changes

- Three Herdr pi agents implemented native splash, Dart handshake and independent review; root integrated and verified.
- Preserved .cpp bundle, existing projects and old .forge installation without uninstall or signing changes.

### Git Commits

当次会话未创建提交。
后续提交收录了本次实现，不应倒填到会话日期。

| 后续提交 | 收录内容 |
| --- | --- |
| `27db9ff` | OHOS 原生启动进度与图标 |
| `a1a3bfe` | Dart 启动握手 |
| `9511f4a` | 启动页交付记录 |

### Testing

- [OK] Dart analysis clean; 8 focused startup tests passed; signed Hvigor HAP build and package verifier passed.
- [OK] Device layout captured native splash Stack and Progress IDs at 100 percent, then ready home and updated About icon.

### Status

[OK] **Completed**


## Session 7: OHOS HAP packaging restricted to ARM64
<!-- trellis-session: v=2 fp=347393e23016a200 -->

**Date**: 2026-10-17
**Task**: OHOS HAP packaging restricted to ARM64
**Branch**: `main`

### Summary

Moved x86_64 exclusion from symbol stripping to actual native library packaging filter; also excluded armeabi-v7a and preserved ARM64 build flags.

### Git Commits

当次会话未创建提交。
后续提交收录了本次实现，不应倒填到会话日期。

| 后续提交 | 收录内容 |
| --- | --- |
| `d7345f1` | ARM64 打包过滤改动 |
| `9511f4a` | ARM64 打包说明 |

### Testing

- [OK] Signed HAP rebuilt; four packaged native libraries all ELF64 AArch64, no x86_64 or armeabi-v7a paths, portable verifier passed.

### Status

[OK] **Completed**


## Session 8: Verified Android OHOS and iOS cloud artifacts
<!-- trellis-session: v=2 fp=2812c15de2973f32 -->

**Date**: 2026-11-17
**Task**: Verified Android OHOS and iOS cloud artifacts
**Branch**: `ci/native-artifacts`

### Summary

Published GPL alignment and complete mobile native workflows; downloaded and verified final packages for Android ARM64/x86_64, OHOS ARM64 and iOS device/simulators.

### Main Changes

- Preserved local signing configuration and existing native packages; published only the reviewed CI branch and required interfaces.

### Git Commits

2026-11-25 与 GitHub `main` 历史比较得到相同 patch-id。
下表证明补丁等效，不表示两个提交对象相同。

| 会话记录提交 | 当前主分支等效补丁 |
| --- | --- |
| `1cc0b11` | `1a09613` |
| `0819d2e` | `2486056` |
| `043abaa` | `715efaa` |
| `bf1d1f5` | `b69f5d7` |

协调者后来将这些补丁纳入本地 `main`。
历史整合提交为 `9e19179` 和 `529c927`。
`b5896d9` 属于后续桌面合并，不属于 Session 8。
`9e34dcc` 修复 core 补丁测试换行。
以上核对不代表重新下载或复验产物。

### Testing

- [OK] Android and full OHOS succeeded in run 43940966765; all iOS slices and XCFramework assembly succeeded in run 43952556198.
- [OK] Downloaded archive hashes and inventories passed; OHOS API18 archives also linked with local API26 SDK.

### Status

[OK] **Completed**

### Next Steps

- Reviewed PR #1 before the later main-branch merge. Signing and device execution remain separate.## Session 9: Trellis status and archive cleanup
<!-- trellis-session: v=2 fp=trellis-cleanup-20261125 -->

**Date**: 2026-11-25
**Task**: Trellis audit and publication handoff
**Branch**: `main`

### Summary

更新任务归档、项目状态和工作日志。
记录本地合并与 GitHub 历史验收边界。
保留四个未完成任务。

### Main Changes

- 归档终端选源和 C/C++ 课程任务。
- 清理安装包任务的重复活动目录。
- 更新项目状态和 Session 5–8 记录。
- 修复归档任务导航和链接。

### Git Commits

本次未创建功能提交。
整理记录由后续路径限定提交保存。

### Testing

- [OK] Trellis context manifests validate for both archived tasks.
- [OK] Active task list contains four tasks.
- [ ] JSON, JSONL, links, Chinese lint and diff checks pending.
- [ ] No build, push or device acceptance was run.

### Status

**In progress — awaiting metadata checks and scoped commit.**


## Session 10: GitHub workspace migration and cloud-only delivery
<!-- trellis-session: v=2 fp=b35f09258079c734 -->

**Date**: 2026-11-27
**Task**: GitHub workspace migration and cloud-only delivery
**Branch**: `main`

### Summary

Reconciled branches, preserved generated and private paths outside Git, curated Trellis progress, and prepared the exact-commit publication gate. No local builds, tests, lint, analysis, installs, artifact downloads, WSL operations, or direct pushes.

### Main Changes

- Added reviewed migration records and cloud-only project-records workflow
- Recorded native/build metadata-preserving move and branch dispositions

### Git Commits

| Hash | Message |
|------|---------|
| `a9a1088` | docs(trellis): activate the unified migration execution contract |

### Testing

- [OK] Not run locally by policy; GitHub Actions run 45892017304 attempt 2 remains the accepted baseline

### Status

[OK] **Completed**

### Next Steps

- Publish the reviewed main commit through the push gate, inspect current hosted results, pull and compare the target, then hand off through Herdr

## Final migration closure

**Date**: 2026-11-27
**Task**: GitHub workspace migration and cloud-only delivery
**Accepted migration snapshot**: `f34deb125fccdb57c717602e0197555fc3a89be6`
**Snapshot tree**: `e59b07f88bbd65e8ec8a858b9a45c418a717edb9`

At that snapshot, source and target matched GitHub main and were clean. The target Codex accepted ownership through Herdr. Application run `45957995690` succeeded with native reuse from `45892017304` attempt 2. Records run `45959065568` succeeded. Later records-only commits require another gate, target pull, and final comparison. Final delivery identifies current main and its GitHub Actions results. Signing and device gates remain open. Cleanup remains inventory only.

## Session 11: Separate desktop downloads and user documentation

**Date**: 2026-12-02
**Task**: `11-18-desktop-env-icons-packages`
**Branch**: `main`

Published seven independent raw desktop packages with three separate evidence ZIPs.
Run `46720451625` passed all twenty jobs at `2dd49f2`.
Its 35 artifacts comprise fourteen application artifacts, seven Flutter archives,
and fourteen native, intermediate, or diagnostic artifacts.

PR #2 added PR workflow coverage and mandatory Chinese README checks.
Application `46736886715`, native checks `46736886591`, and records `46736886688`
all succeeded before merge `8161634`.
The tested PR merge tree exactly matches that merged-main tree.
Native reuse from application owner `46736886715` is recorded in the delivery report.

English, Simplified Chinese, and Traditional Chinese READMEs have separate commits
`0063b0e`, `0c732be`, and `b4663ce`. Developer notes moved in `00ff161`.
The English license link followed in `70a4056`.
P9 independently passed the final workflow and README reviews.
The eight Pi audits establish that desktop and mobile LLVM capabilities are not aligned.
The detailed audit keeps source capability, hosted packaging, and historical device proof distinct.

All four retired remote branches were already merged.
Only main remains. No PR is open.
Three clean detached worktrees were moved with `git worktree move` into `ARecyclerBin`.
No file was deleted. Unrelated main-checkout work remains preserved.
Closeout evidence commits are `bdf8e2d` and `a29f1a4`.
The final bookkeeping head receives its own application and records checks on GitHub.

The broader task remains open for actual desktop setup and device/signing acceptance.
Cross-app integration waits for the next coordinator's frozen contract.
All executable validation ran on GitHub. Local work used source edits, metadata reads,
Git operations, and Herdr coordination only.

## Session 12: Publish rollout policy and central signing inputs

**Date**: 2026-12-02
**Task**: `12-02-product-rollout`
**Branch**: `main`

PR #3 merged as `9fd4b284450eaae86a0aa11e91294a842c7d2d54` after exact-head
Application installers `46815303681` attempt 3 and Project records `46815303750`
concluded success. Hosted validation passed 268 Flutter tests and 129 Python
helper tests. The OHOS log includes successful `assembleHap` and `assembleApp`.
Android dependency-resolution failures cleared through job retries without a
source patch. Production signing and device execution remain separate gates.

Published the exact collaboration section, 54 Trellis adapter files, narrow
ignore exceptions and hosted checks, bounded UI descriptions, unsigned OHOS
profile, central release manifest, and signing handoff documentation. The
English README license sentence changed; both Chinese READMEs stayed intact.
The separate user-requested `CLAUDE.md` commit is `b4954f7`.

Preserved the original catalog and adapter trees under the approved Temp path
before fast-forwarding the original main checkout. User-owned `icon/` remains
untouched. The clean rollout worktree was detached and moved into ARecyclerBin;
both feature branch refs were removed. Only main refs remain and no PR is open.
The accepted implementation task is archived under `tasks/archive/2026-12/`.

Receipt commit `26cfc90` records immutable native-owner artifacts, wrapper
digests, expiry and unchanged native inputs. Final main acceptance runs after
this journal commit, using native owner `46815303681`; the final user/Herdr
report supplies its exact head and successful run IDs. No pending run is
represented here as successful. The recorded reviewer temporary-file policy
deviation remains in the archived implementation review.

Next work uses frozen contract `8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c`.
Candidate/gate receipt wiring awaits the immutable amendment, and shared Core
wiring awaits its green implementation SHA. The current app executor behavior
is preserved; a new Android driver will inherit Next's supervisor process group.
