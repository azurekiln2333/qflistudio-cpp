#!/usr/bin/env bash
# Android toolchain utility source checks. Hosted GitHub Linux runner only.
#
# Called by the `toolchain-source-checks` job in
# .github/workflows/app-installers.yml. This increment covers exactly:
#
#   1. Strict host compile and link of the real request/event units with the
#      p3 utility harness. This script stops there: it compiles and links, and
#      never executes the harness, so it claims no case result and no parser
#      behavior.
#   2. Compile-only cross builds of the same two units for arm64-v8a and
#      x86_64 with the pinned NDK clang, plus object header verification.
#
# Case execution is a separate workflow step, after this script, that runs
# `python3 -I -B tool/ci/test_android_toolchain_driver.py -v`. That suite owns
# every parser, accessor and event assertion. This script does not duplicate,
# pre-run or partially run it.
#
# Explicit non-coverage, reported at the end of every run: real driver source
# and driver process tests, Android driver link and 16 KiB ELF/ZIP alignment,
# APK/Gradle shape, capability identity, runtime behavior and Next UID
# observation. Those land in separate coherent changes and hosted gates.
# Missing input or a failing compile is a hard failure; nothing here may be
# skipped.
#
# Accepted initial driver scope under Next amendment 3
# 2ceb001003b4185b01544242116bb7fb0d07e1e4. Amendment 3 adds codec and
# capability rules; it does not widen this compile-only job. The initial
# scope is unchanged: the project entry is the sole translation unit; options
# are absent or empty {} only; nonempty or unknown options and any multi-source
# list are correlated bad_request; argv carries program arguments only, never
# source lists; snapshot-relative headers are allowed; compile emits verified
# typed output without running user code and run compiles that entry first.
# Multi-translation-unit dispatch and prior-artifact input stay deferred. Those
# are driver-suite assertions owned by p2/p3, not assertions of this utility
# job.
#
# The owned utility sources are exactly android-toolchain-request.{h,c} and
# android-toolchain-events.{h,c}. Nothing else is compiled, and this script
# never discovers or compiles future source automatically.

set -euo pipefail

fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }

[[ "${GITHUB_ACTIONS:-}" == "true" ]] ||
  fail "run only on GitHub Actions; no local execution is permitted"
[[ "$(uname -s)" == "Linux" ]] || fail "hosted Linux runner required"
: "${RUNNER_TEMP:?RUNNER_TEMP is not set}"
: "${ANDROID_HOME:?ANDROID_HOME is not set}"
NDK_VERSION="${NDK_VERSION:-27.0.12077973}"
NDK="$ANDROID_HOME/ndk/$NDK_VERSION"
[[ -d "$NDK" ]] || fail "Android NDK $NDK_VERSION is not installed at $NDK"
# Dots are escaped so the revision must match exactly, not as a regex wildcard.
grep -Eq "^Pkg\.Revision[[:space:]]*=[[:space:]]*${NDK_VERSION//./\\.}[[:space:]]*$" \
  "$NDK/source.properties" ||
  fail "NDK at $NDK does not report Pkg.Revision=$NDK_VERSION"
NDK_API=24 # matches android/toolchain-extension defaultConfig.minSdk

TOOLCHAIN=native/toolchain
HARNESS=tool/ci/fixtures/android_toolchain_driver/utility_harness.c
UNITS=(
  "$TOOLCHAIN/android-toolchain-request.c"
  "$TOOLCHAIN/android-toolchain-events.c"
)
HEADERS=(
  "$TOOLCHAIN/android-toolchain-request.h"
  "$TOOLCHAIN/android-toolchain-events.h"
)

for file in "${UNITS[@]}" "${HEADERS[@]}" "$HARNESS"; do
  [[ -f "$file" ]] || fail "required source is missing: $file"
  [[ -s "$file" ]] || fail "required source is empty: $file"
done

CLANG="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
READELF="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf"
HOST_CC="${CC:-cc}"
for tool in "$CLANG" "$READELF"; do
  [[ -x "$tool" ]] || fail "missing NDK tool: $tool"
done
command -v "$HOST_CC" >/dev/null || fail "missing host C compiler: $HOST_CC"

# gnu17 is the NDK clang and hosted gcc default language mode for these units.
# The approved gate is -Wall -Wextra -Werror; warnings are never downgraded.
WARN=(-Wall -Wextra -Werror)
STD=(-std=gnu17)

# Fresh scratch only; nothing is removed.
OUT="$(mktemp -d "$RUNNER_TEMP/android-toolchain-source-checks.XXXXXX")"
mkdir -p "$OUT/host" "$OUT/arm64-v8a" "$OUT/x86_64"

info "host compiler: $("$HOST_CC" --version | head -n 1)"
info "ndk clang: $("$CLANG" --version | head -n 1)"
info "ndk root: $NDK"
info "scratch: $OUT"
info "compiled units: ${UNITS[*]}"

# 1. Strict host compile and link of the real units plus the p3 harness.
info "== host unit/harness compile"
"$HOST_CC" "${STD[@]}" "${WARN[@]}" -O1 -g -fno-omit-frame-pointer \
  -I "$TOOLCHAIN" -o "$OUT/host/utility-harness" \
  "$HARNESS" "${UNITS[@]}"

# 2. Compile-only cross builds for both packaged ABIs.
declare -A TRIPLE=(
  [arm64-v8a]="aarch64-linux-android$NDK_API"
  [x86_64]="x86_64-linux-android$NDK_API"
)
# llvm-readelf writes a full canonical target name, and x86_64 carries its
# vendor prefix. Match the complete string, with the vendor prefix explicit and
# optional, and never accept a different architecture.
declare -A MACHINE=(
  [arm64-v8a]="AArch64"
  [x86_64]="(Advanced Micro Devices )?X86-64"
)
declare -A MACHINE_LABEL=(
  [arm64-v8a]="AArch64"
  [x86_64]="Advanced Micro Devices X86-64"
)

for abi in arm64-v8a x86_64; do
  info "== $abi compile-only (${TRIPLE[$abi]})"
  for unit in "${UNITS[@]}"; do
    object="$OUT/$abi/$(basename "${unit%.c}").o"
    "$CLANG" --target="${TRIPLE[$abi]}" "${STD[@]}" "${WARN[@]}" \
      -O2 -fPIC -fvisibility=hidden -I "$TOOLCHAIN" -c "$unit" -o "$object"
    header="$("$READELF" -h "$object")"
    grep -Eq "Type:[[:space:]]+REL" <<<"$header" ||
      fail "$object is not a relocatable object"
    grep -Eq "Machine:[[:space:]]+${MACHINE[$abi]}[[:space:]]*$" <<<"$header" ||
      fail "$object does not target ${MACHINE_LABEL[$abi]}"
  done
done

# 3. Report exact compiled inputs. No Android driver link, alignment, APK or
# UID claim.
{
  echo "### Android toolchain utility source checks"
  echo
  echo "Pinned NDK \`$NDK_VERSION\`, API $NDK_API, \`-Wall -Wextra -Werror\`."
  echo
  echo "| Artifact | Bytes | SHA-256 |"
  echo "| --- | ---: | --- |"
  while IFS= read -r artifact; do
    printf '| `%s` | %s | `%s` |\n' \
      "${artifact#"$OUT"/}" "$(stat -c %s "$artifact")" \
      "$(sha256sum "$artifact" | cut -d' ' -f1)"
  done < <(find "$OUT" -type f -print | sort)
  echo
  echo "Covers: strict host compile/link of the real request and event units with"
  echo "the p3 utility harness, and compile-only cross builds of both units for"
  echo "arm64-v8a and x86_64 with verified object headers."
  echo
  echo "This script compiles and links only. It does not execute the harness, so it"
  echo "claims no parser case. Case results come from the separate workflow step"
  echo "that runs the explicit driver utility suite."
  echo
  echo "Does not cover: real driver source or driver process tests, Android"
  echo "driver link and 16 KiB ELF/ZIP alignment, APK/Gradle shape, capability"
  echo "identity, runtime execution and Next UID observation."
  echo
  echo "Initial driver scope under contract 2ceb0010 (amendment 3): source-only"
  echo "single entry, options absent or empty {}, program-only argv,"
  echo "snapshot-relative headers, no user code at compile time."
  echo "Multi-translation-unit and prior-artifact dispatch remain deferred;"
  echo "the driver suite asserts those semantics."
} >>"$GITHUB_STEP_SUMMARY"

info "utility source checks passed; coverage limits recorded in the step summary."
