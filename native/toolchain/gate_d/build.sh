#!/usr/bin/env bash
# Hosted runner only. No LLVM rebuild, JNI, package rewrite, or device policy hook.
set -euo pipefail
if [[ $# != 2 ]]; then
  echo 'usage: bash native/toolchain/gate_d/build.sh <ndk-root> <fresh-dual-ABI-output-dir>' >&2
  exit 2
fi
ndk=$(cd "$1" && pwd)
out=$2
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
src=$(cd "$here/.." && pwd)
if [[ -e "$out" || -L "$out" ]]; then
  echo 'diagnostics output directory must be absent' >&2
  exit 2
fi
tools="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
[[ -x "$tools/clang" ]] || { echo 'Linux NDK clang missing' >&2; exit 2; }
mkdir -p "$out"
common=(-std=c17 -O2 -g -Wall -Wextra -Werror -fPIE -fstack-protector-strong
        -D_FILE_OFFSET_BITS=64 -I"$src"
        -pie -Wl,-z,relro,-z,now,-z,max-page-size=16384,-z,common-page-size=16384)
sources=("$src/android-toolchain-driver-files.c"
         "$src/android-toolchain-driver-sha256.c" "$src/android-toolchain-events.c"
         "$src/android-toolchain-request.c")
mapped_source="$out/mapped-driver.c"
python3 -I -B "$here/prepare-mapped.py" "$src/android-toolchain-driver.c" "$mapped_source"
for abi in arm64-v8a x86_64; do
  if [[ "$abi" == arm64-v8a ]]; then triple=aarch64-linux-android; else triple=x86_64-linux-android; fi
  cc="$tools/${triple}21-clang"
  [[ -x "$cc" ]] || { echo "NDK compiler missing: $cc" >&2; exit 2; }
  mkdir "$out/$abi"
  # Compile the unchanged public translation units under the production name.
  "$cc" "${common[@]}" "$src/android-toolchain-driver.c" "${sources[@]}" -ldl \
    -o "$out/$abi/libqfli_toolchain.so"
  # A link-time adapter permits only the five target-bound diagnostic symlinks.
  # It neither edits compiler arguments nor rewrites any resource or ELF bytes.
  "$cc" "${common[@]}" "$mapped_source" "${sources[@]}" "$here/mapping.c" \
    -Wl,--wrap=qfli_driver_open_relative -ldl \
    -o "$out/$abi/libqfli_gate_d_mapped.so"
  "$cc" "${common[@]}" "$here/trace.c" "$here/load_observer.c" \
    "$src/android-toolchain-driver-sha256.c" -ldl \
    -o "$out/$abi/libqfli_gate_d_trace.so"
done
