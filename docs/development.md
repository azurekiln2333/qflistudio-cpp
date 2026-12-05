# QFLIForge development

User documentation: [English](../README.md), [简体中文](README.zh-CN.md), [繁體中文](README.zh-TW.md).

## Build policy

All builds, dependency installation, analysis, tests, and packaging run on GitHub-hosted runners.
Local work is limited to source edits, text inspection, Git metadata, and coordination.
Keep build artifacts on GitHub.
Read [AGENTS.md](../AGENTS.md) before changing this repository.

Code and workflow changes require a PR with successful CI before merge.
Documentation-only changes may go directly to main.
Read the [Trellis workflow](../.trellis/workflow.md) for task records and reviews.

## Repository and dependencies

QFLIForge uses the editor and workspace from QFLIStudio Core.
The application repository is `qflistudio-cpp`.
Its Dart dependency keeps the package name `qfli_studio_core`.
Place the source repositories beside each other:

```text
checkout-parent/
  qflistudio-core/
  qflistudio-cpp/
```

The Dart SDK constraint is `^3.11.5`.
Use the Flutter and core revisions pinned in the application workflow.
The editor dependency is `../qflistudio-core/vendor/re_editor`.
Platform builds need their platform SDKs, and initial dependency resolution needs network access.

| Path | Purpose |
| --- | --- |
| `lib/` | App entry, C/C++ content access, and runtime adapters |
| `packages/qfli_c_runtime/` | Dart interpreter for C source |
| `native/` | Native compiler and WASI runtime integration |
| `tool/forge_content/` | Tutorial and example content tools |
| `ohos/` | HarmonyOS project and native bridge |
| `test/` | Flutter and Dart tests |
| `.trellis/` | Specs, tasks, research, and journals |

The C interpreter runs in the application process.
Its presence does not replace the platform-specific native compiler contracts.
Read the [LLVM capability audit](../.trellis/tasks/10-01-cross-platform-native-runtime/research/llvm-platform-parity-2026-12-01.md) for the routes and gaps.

## Hosted builds and tests

The [Application installers workflow](../.github/workflows/app-installers.yml) runs application checks and packaging.
The [Native artifacts workflow](../.github/workflows/native-artifacts.yml) builds native dependencies.
The [Project records workflow](../.github/workflows/project-records.yml) checks workflows and controlled Chinese text.
Use workflow dispatch and read run results through `gh`.

These commands from the former README belong in hosted runners, not the local workspace:

```sh
flutter pub get
flutter analyze
flutter test
python scripts/ste-lint-zh.py docs/README.zh-CN.md docs/README.zh-TW.md
```

The old README also listed `flutter devices` and `flutter run -d <device-id>`.
Device execution requires a separate approved acceptance procedure.
Do not run those commands in this local workspace.

Package formats, native input selection, signing states, and artifact retention are defined in the
[installer contract](../.trellis/spec/backend/app-installers.md) and [CI guide](../tool/ci/README.md).
The [desktop split report](../.trellis/tasks/11-18-desktop-env-icons-packages/reports/desktop-download-split-2026-12-01.md) records immutable runs and artifact metadata.

## OHOS build script and terminal

The former README described the OHOS script and terminal adapter as awaiting integration.
Both now exist in the source tree.
The cloud-only policy overrides the script's historical local invocation examples.

[tool/build_ohos_release.ps1](../tool/build_ohos_release.ps1) accepts `-FlutterSdk`.
Otherwise it reads `flutter.sdk` from `ohos/local.properties`.
It refreshes dependencies and verifies core and editor package paths.
It builds `ohos-arm64` and expects `build/ohos/hap/entry-default-signed.hap`.
That historical script assumes SDK and signing configuration.
The hosted installer workflow uses the separate unsigned packaging contract.

The OHOS terminal adapter compiles with bundled Clang and executes WASI modules through an interpreter.
Compilation and program execution are separate commands.
It resolves paths from the terminal directory and confines them to the project sandbox.
It accepts object linking and selected `-c`, `-S`, `-E`, `-I`, `-D`, `-O`, and warning options.
Unsupported options return an error.
Program input comes from `input.txt`, followed by EOF.
WASI modules do not call native OHOS SDK APIs directly.

The former README's example commands are retained here as terminal usage examples:

```sh
clang --version
clang hello.c -o hello
./hello
clang++ -std=c++20 main.cpp -o program
./program "argument with spaces"
```

Read the [OHOS runtime contract](../.trellis/spec/backend/ohos-runtime.md) and
[portable runtime contract](../.trellis/spec/backend/portable-runtime.md) for supported dispatch and limits.

## Signing and acceptance

Build, package, and link checks are distinct from installed-app runtime acceptance.
Every device result must identify the source revision and installed package.
Keep signing keys outside this repository.
The installer contract records unsigned, debug-signed, and ad hoc package states.

The [release manifest](../.github/release-artifacts.json) identifies the unsigned OHOS HAP/APP and debug-signed Android APKs for handoff.
The private [qflistudio-release](https://github.com/azurekiln2333/qflistudio-release) repository owns production signing and verification.
The OHOS bundle name remains `com.azurekiln.qfli.cpp`, and this repository keeps no production signing keys.

The capability audit separates current cloud results from historical Android and OHOS device tests.
It also records the open iOS simulator/device and macOS sandbox checks.

## Cross-app diagnostics and current acceptance

The [Gate D workflow](../.github/workflows/android-link-input-diagnostic.yml)
builds a separate debug/test application from fresh native outputs of the same
run and attempt. It binds the actual checkout, producer job IDs, upload IDs,
archive digests and original/staged/APK bytes. Direct PR checks run the helper
regressions. The application workflow runs package and device diagnostics.

The installed diagnostic covers x86_64 API 29 with observed 4096-byte pages
and API 35 or later with observed 16384-byte pages. ARM64 evidence is static.
The app launches its own baseline and mapped probes. The runner only reads
private receipts with `run-as`; shell-origin execution supplies no device proof.

The v2 diagnostic contract combines syscall observation with hardware entry
breakpoints for `__loader_dlopen` and `__loader_android_dlopen_ext`. Requests
record attempted loads. A complete verdict requires actual arming of every
tracee, matching loader identity and entry bytes, request coverage, executable
and file-read evidence, and successful bounded cleanup. Missing observations
remain inconclusive; an observed unsafe operation remains failed. Hosted
source compilation and helper checks do not establish device acceptance.
Raw trace retention is bounded at 128 MiB and semantic parsing at 32 MiB.
An interrupted instrumentation run still retrieves its saved checkpoint and
evidence, including when the terminal log is empty.

Historical source `a44aeacb88392dd0159f32dd6ac2b867412cc5b4` passed the actual
Linux NAPI lifecycle regression in run `47344381842`, job `145085948334`,
completed `2026-12-04T14:51:37Z`. Its Android synthetic APK job `145084842773`
also passed after removing unused generated R bytecode through R8. The parent
run was cancelled by a later push, so these are individual job receipts.

Production OHOS grant publication remains unsupported until the owners supply
ordinary-app revocation, the original independent 900000 ms deadline and
restart/epoch-loss recovery. Next UID gates and release implementation receipts
remain separate requirements. No diagnostic result adopts a `linkOnly` schema
or relaxes the existing rejection of ELF-bearing extension assets.
Read the [exact implementation handoff](../.trellis/tasks/12-03-cross-app-toolchains/research/gate-d-implementation-handoff.md)
for immutable owner receipts, schemas and hosted acceptance commands.

## Third-party components

QFLIForge uses the [GNU GPL v3.0](../LICENSE).
Third-party components retain their own licenses.
Flutter and Dart dependencies are declared in [pubspec.yaml](../pubspec.yaml).
The shared editor dependency is maintained in [QFLIStudio Core](https://github.com/azurekiln2333/qflistudio-core).
Native resource packages retain upstream license notices as described in the
[portable dependency documentation](../native/toolchain/README.portable.md).
Android compiler packaging is described in the [Android toolchain documentation](../native/toolchain/README.android.md).
Distribution must retain the license files from each dependency package.
