#!/usr/bin/env bash
# Strict host link and Android PIE checks for the cross-app toolchain driver.
# Hosted Linux runner only; the host executable is reserved for the separate
# process-test suite and is never executed here.

set -euo pipefail

fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }

[[ "${GITHUB_ACTIONS:-}" == "true" ]] ||
  fail "run only on GitHub Actions; local execution is not permitted"
[[ "$(uname -s)" == "Linux" ]] || fail "hosted Linux runner required"
: "${RUNNER_TEMP:?RUNNER_TEMP is not set}"
: "${ANDROID_HOME:?ANDROID_HOME is not set}"
: "${GITHUB_STEP_SUMMARY:?GITHUB_STEP_SUMMARY is not set}"
[[ -d "$RUNNER_TEMP" ]] || fail "runner scratch directory is missing: $RUNNER_TEMP"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
TOOLCHAIN="$REPO_ROOT/native/toolchain"

NDK_VERSION=27.0.12077973
NDK_API=24
NDK="$ANDROID_HOME/ndk/$NDK_VERSION"
[[ -d "$NDK" ]] || fail "Android NDK $NDK_VERSION is not installed at $NDK"
[[ -s "$NDK/source.properties" ]] || fail "NDK source.properties is missing or empty: $NDK/source.properties"
grep -Eq "^Pkg\.Revision[[:space:]]*=[[:space:]]*${NDK_VERSION//./\\.}[[:space:]]*$" \
  "$NDK/source.properties" ||
  fail "NDK at $NDK does not report Pkg.Revision=$NDK_VERSION"

CLANG="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
READELF="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf"
HOST_CC="$(command -v gcc || true)"
[[ -n "$HOST_CC" ]] || fail "host GNU C compiler gcc is required"
for tool in "$CLANG" "$READELF"; do
  [[ -f "$tool" && -s "$tool" && -x "$tool" ]] ||
    fail "required NDK tool is missing, empty, or not executable: $tool"
done

DRIVER_SOURCES=(
  "$TOOLCHAIN/android-toolchain-driver.c"
  "$TOOLCHAIN/android-toolchain-driver-files.c"
  "$TOOLCHAIN/android-toolchain-driver-sha256.c"
  "$TOOLCHAIN/android-toolchain-request.c"
  "$TOOLCHAIN/android-toolchain-events.c"
)
DRIVER_HEADERS=(
  "$TOOLCHAIN/android-toolchain-driver-private.h"
  "$TOOLCHAIN/android-toolchain-driver-sha256.h"
  "$TOOLCHAIN/android-toolchain-request.h"
  "$TOOLCHAIN/android-toolchain-events.h"
)
for source in "${DRIVER_SOURCES[@]}" "${DRIVER_HEADERS[@]}"; do
  [[ -f "$source" ]] || fail "required driver source is missing: $source"
  [[ -s "$source" ]] || fail "required driver source is empty: $source"
done

OUT="$(mktemp -d "$RUNNER_TEMP/android-toolchain-driver-checks.XXXXXX")"
mkdir -p "$OUT/host" "$OUT/arm64-v8a" "$OUT/x86_64"
PAGE_SIZE_FLAGS=(-Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384)

info "host compiler: $("$HOST_CC" --version | sed -n '1p')"
info "NDK clang: $("$CLANG" --version | sed -n '1p')"
info "pinned NDK: $NDK_VERSION, API $NDK_API"
info "scratch: $OUT"

# Compile and link every production driver unit on the host with the dedicated
# interpreter test define. Do not execute this binary in this script.
HOST_DRIVER="$OUT/host/libqfli_toolchain.so"
info "== strict host driver compile and link"
"$HOST_CC" -std=gnu17 -Wall -Wextra -Werror -O2 \
  -DQFLI_DRIVER_HOST_TEST -I "$TOOLCHAIN" -fPIE -pie \
  "${PAGE_SIZE_FLAGS[@]}" -o "$HOST_DRIVER" \
  "${DRIVER_SOURCES[@]}" -ldl
[[ -s "$HOST_DRIVER" ]] || fail "host driver is missing or empty: $HOST_DRIVER"

# Prove the host-only PT_INTERP override cannot be enabled in an Android build.
HOST_ANDROID_GUARD_LOG="$OUT/host/host-test-android-guard.log"
if "$HOST_CC" -std=gnu17 -Wall -Wextra -Werror \
  -DQFLI_DRIVER_HOST_TEST -D__ANDROID__ -I "$TOOLCHAIN" -fsyntax-only \
  "$TOOLCHAIN/android-toolchain-driver.c" >"$HOST_ANDROID_GUARD_LOG" 2>&1; then
  fail "driver accepted QFLI_DRIVER_HOST_TEST together with __ANDROID__"
fi
grep -Fq 'QFLI_DRIVER_HOST_TEST is forbidden for Android production builds' \
  "$HOST_ANDROID_GUARD_LOG" ||
  fail "driver host-test guard did not reject __ANDROID__; see $HOST_ANDROID_GUARD_LOG"
info "host-test define rejected with __ANDROID__ as required"

declare -A TARGET_TRIPLE=(
  [arm64-v8a]="aarch64-linux-android"
  [x86_64]="x86_64-linux-android"
)
declare -A EXPECTED_MACHINE=(
  [arm64-v8a]="AArch64"
  [x86_64]="(Advanced Micro Devices )?X86-64"
)

inspect_android_pie() {
  local driver="$1"
  local abi="$2"
  local header program_headers dynamic elf_type machine entry_hex entry_value
  local interp_count load_count line offset virtual align offset_value virtual_value align_value last
  local -a fields

  [[ -s "$driver" ]] || fail "$abi driver is missing or empty: $driver"
  header="$("$READELF" -h "$driver")"
  elf_type="$(sed -n 's/^[[:space:]]*Type:[[:space:]]*\([[:alnum:]_]*\).*$/\1/p' <<<"$header")"
  [[ "$elf_type" == "DYN" ]] || fail "$abi driver ELF type is '$elf_type', not ET_DYN"
  machine="$(sed -n 's/^[[:space:]]*Machine:[[:space:]]*//p' <<<"$header")"
  grep -Eq "^${EXPECTED_MACHINE[$abi]}$" <<<"$machine" ||
    fail "$abi driver machine is '$machine'"
  entry_hex="$(sed -n 's/^[[:space:]]*Entry point address:[[:space:]]*0x\([[:xdigit:]]\+\).*$/\1/p' <<<"$header")"
  [[ -n "$entry_hex" ]] || fail "$abi driver has no ELF entry point"
  entry_value=$((16#$entry_hex))
  (( entry_value != 0 )) || fail "$abi driver ELF entry point is zero"

  program_headers="$("$READELF" --wide -l "$driver")"
  interp_count="$(grep -Ec '^[[:space:]]*INTERP[[:space:]]' <<<"$program_headers" || true)"
  [[ "$interp_count" == "1" ]] || fail "$abi driver must have exactly one PT_INTERP"
  grep -Fq '[Requesting program interpreter: /system/bin/linker64]' <<<"$program_headers" ||
    fail "$abi driver PT_INTERP is not /system/bin/linker64"

  load_count=0
  while IFS= read -r line; do
    [[ "$line" =~ ^[[:space:]]*LOAD[[:space:]] ]] || continue
    read -r -a fields <<<"$line"
    (( ${#fields[@]} >= 7 )) || fail "$abi driver has an incomplete PT_LOAD row: $line"
    last=$((${#fields[@]} - 1))
    offset="${fields[1]}"
    virtual="${fields[2]}"
    align="${fields[$last]}"
    [[ "$offset" =~ ^0x[[:xdigit:]]+$ && "$virtual" =~ ^0x[[:xdigit:]]+$ &&
       "$align" =~ ^0x[[:xdigit:]]+$ ]] ||
      fail "$abi driver has an invalid PT_LOAD address or alignment: $line"
    offset_value=$((16#${offset#0x}))
    virtual_value=$((16#${virtual#0x}))
    align_value=$((16#${align#0x}))
    (( align_value >= 16384 )) ||
      fail "$abi driver PT_LOAD alignment is smaller than 16 KiB: $align"
    (( (align_value & (align_value - 1)) == 0 )) ||
      fail "$abi driver PT_LOAD alignment is not a power of two: $align"
    (( (offset_value & 16383) == (virtual_value & 16383) )) ||
      fail "$abi driver PT_LOAD offset and virtual address are not 16 KiB congruent: $line"
    (( (offset_value % align_value) == (virtual_value % align_value) )) ||
      fail "$abi driver PT_LOAD offset and virtual address disagree with p_align: $line"
    (( load_count += 1 ))
  done <<<"$program_headers"
  (( load_count > 0 )) || fail "$abi driver has no PT_LOAD segments"

  dynamic="$("$READELF" -d "$driver")"
  grep -Eq '\(FLAGS_1\).*Flags:.*(^|[[:space:],])PIE([[:space:],]|$)' <<<"$dynamic" ||
    fail "$abi driver dynamic flags do not include DF_1_PIE"
  info "$abi ELF verified: ET_DYN, $machine, Android linker64, DF_1_PIE, nonzero entry, $load_count aligned PT_LOAD segments"
}

for abi in arm64-v8a x86_64; do
  target="${TARGET_TRIPLE[$abi]}$NDK_API"
  driver="$OUT/$abi/libqfli_toolchain.so"
  info "== $abi production driver PIE ($target)"
  # The production cross builds intentionally omit QFLI_DRIVER_HOST_TEST.
  "$CLANG" --target="$target" -std=gnu17 -Wall -Wextra -Werror -O2 \
    -I "$TOOLCHAIN" -fPIE -pie "${PAGE_SIZE_FLAGS[@]}" \
    -o "$driver" "${DRIVER_SOURCES[@]}" -ldl
  inspect_android_pie "$driver" "$abi"
done

{
  echo '### Android toolchain driver build checks'
  echo
  echo "Pinned NDK \`$NDK_VERSION\`, API $NDK_API; host and Android builds use GNU C17, \`-Wall -Wextra -Werror\`, and 16 KiB linker page-size flags."
  echo
  echo '| ABI/build | Bytes | SHA-256 |'
  echo '| --- | ---: | --- |'
  while IFS= read -r artifact; do
    printf '| `%s` | %s | `%s` |\n' \
      "${artifact#"$OUT"/}" "$(stat -c %s "$artifact")" \
      "$(sha256sum "$artifact" | cut -d' ' -f1)"
  done < <(find "$OUT" -type f -name 'libqfli_toolchain.so' -print | sort)
  echo
  echo 'Covers: strict host compilation and linking of all production driver units, plus Android PIE links for arm64-v8a and x86_64 with ELF header, PT_INTERP, DF_1_PIE, entry-point and PT_LOAD alignment checks.'
  echo
  echo 'The host-only loader define was rejected when __ANDROID__ was defined.'
  echo
  echo 'The host executable is built for the separate process-test suite. This script does not execute it.'
} >>"$GITHUB_STEP_SUMMARY"

info "host and both Android driver builds passed; artifacts are under $OUT"
