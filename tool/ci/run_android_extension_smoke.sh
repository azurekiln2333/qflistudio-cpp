#!/usr/bin/env bash
# Android toolchain extension synthetic Gradle smoke. Hosted runner only.
#
# Called by the `toolchain-extension-smoke` job in
# .github/workflows/app-installers.yml. This script proves exactly one thing:
# the committed android/toolchain-extension root assembles a release APK from a
# complete synthetic input tree, and that APK passes the frozen package checker
# tool/ci/check_android_extension_apk.py.
#
# The input is synthetic on purpose. Driver binaries are compiled on the hosted
# runner from a minimal PIE stub, never checked in, and the capability and
# manifest documents declare an empty unavailable action profile:
#   actions  []   no action is offered
#   commands {}   no command is offered
# No Core generator runs, no production capability document is read, and no
# schema value is invented beyond the shape the checker already requires.
#
# Explicit non-coverage, reported at the end of every run: this is not a
# production artifact, not a capability proof, not runtime execution of any
# driver, not a release source, and not a signing input. The APK is unsigned.
#
# Every required tool, input and output is asserted. A missing tool, a missing
# or empty input, a zero or plural APK, or a checker failure all exit non-zero.
# Nothing here may be skipped or treated as optional.
#
# Pins: Build Tools 36.0.0 and its `aapt`, NDK 27.0.12077973 at API 24, Gradle
# 8.14 wrapper at android/gradlew, AGP 8.11.1 from the extension settings file.

set -euo pipefail

fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }

[[ "${GITHUB_ACTIONS:-}" == "true" ]] ||
  fail "run only on GitHub Actions; no local execution is permitted"
[[ "$(uname -s)" == "Linux" ]] || fail "hosted Linux runner required"
: "${RUNNER_TEMP:?RUNNER_TEMP is not set}"
: "${ANDROID_HOME:?ANDROID_HOME is not set}"
: "${JAVA_HOME:?JAVA_HOME is not set}"

# The workflow checks the repository out to qfli_c, so GITHUB_WORKSPACE is the
# runner workspace, not the repository root. Resolve the root from this script
# instead of assuming either layout.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
[[ -f "$REPO_ROOT/android/toolchain-extension/build.gradle.kts" ]] ||
  fail "repository root was not resolved from $SCRIPT_DIR"

BUILD_TOOLS_VERSION=36.0.0
NDK_VERSION=27.0.12077973
NDK_API=24 # matches android/toolchain-extension defaultConfig.minSdk
VERSION_NAME=0.0.0-smoke
VERSION_CODE=1
TRIPLES=("aarch64-linux-android" "x86_64-linux-android")
ABIS=("arm64-v8a" "x86_64")
declare -A EXPECTED_MACHINE=(
  [arm64-v8a]="AArch64"
  [x86_64]="(Advanced Micro Devices )?X86-64"
)
declare -A MACHINE_LABEL=(
  [arm64-v8a]="AArch64"
  [x86_64]="Advanced Micro Devices X86-64"
)
FIXTURES="$REPO_ROOT/tool/ci/fixtures/android_extension_smoke"
EXTENSION="$REPO_ROOT/android/toolchain-extension"

# 1. Required tools, each at a pinned path. No glob and no PATH fallback.
NDK="$ANDROID_HOME/ndk/$NDK_VERSION"
[[ -d "$NDK" ]] || fail "Android NDK $NDK_VERSION is not installed at $NDK"
# Dots are escaped so the revision must match exactly, not as a regex wildcard.
grep -Eq "^Pkg\.Revision[[:space:]]*=[[:space:]]*${NDK_VERSION//./\\.}[[:space:]]*$" \
  "$NDK/source.properties" ||
  fail "NDK at $NDK does not report Pkg.Revision=$NDK_VERSION"

CLANG="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
READELF="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf"
AAPT="$ANDROID_HOME/build-tools/$BUILD_TOOLS_VERSION/aapt"
GRADLEW="$REPO_ROOT/android/gradlew"
GRADLE_FILE="$EXTENSION/build.gradle.kts"
SETTINGS_FILE="$EXTENSION/settings.gradle.kts"
CHECKER="$REPO_ROOT/tool/ci/check_android_extension_apk.py"
JAVA="$JAVA_HOME/bin/java"

for tool in "$CLANG" "$READELF" "$AAPT" "$GRADLEW" "$GRADLE_FILE" \
            "$SETTINGS_FILE" "$CHECKER" "$JAVA"; do
  [[ -f "$tool" ]] || fail "required file is missing: $tool"
  [[ -s "$tool" ]] || fail "required file is empty: $tool"
done
for tool in "$CLANG" "$READELF" "$AAPT" "$GRADLEW" "$JAVA"; do
  [[ -x "$tool" ]] || fail "required tool is not executable: $tool"
done
command -v python3 >/dev/null || fail "python3 is required for the package checker"

# The hosted runner exports JDK 17. Gradle must use that exact JVM, so the major
# version is read from the binary rather than assumed from the variable name.
JAVA_VERSION="$("$JAVA" -version 2>&1 | sed -n 's/.*version "\([0-9][0-9]*\)[."].*/\1/p')"
[[ "$JAVA_VERSION" == "17" ]] ||
  fail "$JAVA reports major version '$JAVA_VERSION', not 17"

# The committed Gradle root must keep the pinned wrapper and plugin versions.
grep -q "gradle-8\.14-" "$REPO_ROOT/android/gradle/wrapper/gradle-wrapper.properties" ||
  fail "android Gradle wrapper is not Gradle 8.14"
grep -Eq 'id\("com\.android\.application"\)[[:space:]]+version[[:space:]]+"8\.11\.1"' \
  "$SETTINGS_FILE" || fail "extension settings file does not pin AGP 8.11.1"

# 2. Synthetic input tree, generated fresh under RUNNER_TEMP.
OUT="$(mktemp -d "$RUNNER_TEMP/android-extension-smoke.XXXXXX")"
INPUT="$OUT/input"
mkdir -p "$INPUT/jniLibs/arm64-v8a" "$INPUT/jniLibs/x86_64" \
  "$INPUT/assets/qfli-toolchain" "$INPUT/res/values"

for relative in qfli_toolchain_metadata.xml capabilities.json; do
  [[ -s "$FIXTURES/$relative" ]] || fail "fixture is missing or empty: $FIXTURES/$relative"
done
cp "$FIXTURES/qfli_toolchain_metadata.xml" "$INPUT/res/values/qfli_toolchain_metadata.xml"
cp "$FIXTURES/capabilities.json" "$INPUT/assets/qfli-toolchain/capabilities.json"

# The manifest document is the frozen shape the checker already requires. It
# declares an empty action profile so nothing suggests a usable capability.
python3 -I -B - "$INPUT/assets/qfli-toolchain/manifest.json" \
  "$INPUT/assets/qfli-toolchain/capabilities.json" <<'PY'
import json, sys

manifest_path, capabilities_path = sys.argv[1], sys.argv[2]
with open(capabilities_path, encoding='utf-8') as handle:
    capabilities = json.load(handle)
manifest = {
    "schema": 1,
    "platform": "android",
    "packageName": "com.azurekiln.qfli.cpp.toolchain",
    "languages": capabilities["languages"],
    "actions": [],
    "commands": {},
    "capabilities": capabilities,
    "driver": {"file": "libqfli_toolchain.so", "kind": "pie"},
    "assets": {"version": "synthetic", "archives": [], "files": [], "links": []},
    "synthetic": True,
}
with open(manifest_path, "w", encoding="utf-8", newline="\n") as handle:
    json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
    handle.write("\n")
PY
[[ -s "$INPUT/assets/qfli-toolchain/manifest.json" ]] ||
  fail "synthetic manifest document was not written"

# 3. Both ABI PIE drivers, compiled on this runner from a stub and verified.
# The stub omits argc/argv entirely and only returns zero, so it links as a real
# positioned executable without contributing behavior of any kind.
STUB="$OUT/driver_stub.c"
cat >"$STUB" <<'STUB'
int main(void) {
    return 0;
}
STUB

for index in 0 1; do
  abi="${ABIS[$index]}"
  triple="${TRIPLES[$index]}"
  driver="$INPUT/jniLibs/$abi/libqfli_toolchain.so"
  info "== $abi PIE driver ($triple$NDK_API)"
  "$CLANG" --target="$triple$NDK_API" -std=gnu17 -O2 -fPIE -pie \
    -o "$driver" "$STUB"
  [[ -s "$driver" ]] || fail "compiled driver is missing or empty: $driver"
  header="$("$READELF" -h "$driver")"
  # -fPIE -pie must yield DYN here. Accepting EXEC would hide a non-positioned
  # link, so only the type a PIE link actually produces is accepted.
  type="$(sed -n 's/^ *Type: *\([A-Za-z]*\).*$/\1/p' <<<"$header")"
  [[ "$type" == "DYN" ]] ||
    fail "$driver ELF type is '$type', not DYN"
  grep -Eq "Machine:[[:space:]]+${EXPECTED_MACHINE[$abi]}[[:space:]]*$" <<<"$header" ||
    fail "$driver does not target ${MACHINE_LABEL[$abi]}"
done

# The Gradle root validates the input tree itself before preBuild. Run that
# task first so a shape error is reported as a Gradle check, not as an APK diff.
COMMON=(
  --project-dir "$EXTENSION"
  --no-daemon
  --console=plain
  -PqfliToolchainInputDir="$INPUT"
  -PqfliToolchainVersionName="$VERSION_NAME"
  -PqfliToolchainVersionCode="$VERSION_CODE"
)

info "== Gradle input validation"
"$GRADLEW" "${COMMON[@]}" :validateToolchainInputs

# 4. The release assembly this job exists to prove.
info "== Gradle :assembleRelease"
"$GRADLEW" "${COMMON[@]}" :assembleRelease

# 5. Exactly one APK, discovered by a recursive walk below the explicit release
# root. The checker walks recursively too, so a shallower search could accept a
# root the checker later rejects. Null-delimited so any filename is safe.
RELEASE_ROOT="$EXTENSION/build/outputs/apk/release"
[[ -d "$RELEASE_ROOT" ]] || fail "release output root is missing: $RELEASE_ROOT"
mapfile -d '' -t APKS < <(find "$RELEASE_ROOT" -type f -name '*.apk' -print0 | sort -z)
[[ "${#APKS[@]}" -eq 1 ]] ||
  fail "expected exactly one APK below $RELEASE_ROOT, found ${#APKS[@]}"
APK="${APKS[0]}"
[[ -s "$APK" ]] || fail "release APK is empty: $APK"

# 6. Frozen package checker, every argument absolute and explicit.
info "== package checker"
python3 -I -B "$CHECKER" \
  --release-root "$RELEASE_ROOT" \
  --apk "$APK" \
  --stage-root "$INPUT" \
  --gradle-file "$GRADLE_FILE" \
  --aapt "$AAPT" \
  >"$OUT/check-report.json"
[[ -s "$OUT/check-report.json" ]] ||
  fail "package checker produced no report"

# 7. Read the checker's own report back. The fixture is not trusted on its own:
# the packaged APK must show the empty profile and both ABIs.
VERSION_NAME="$VERSION_NAME" APK="$APK" python3 -I -B - "$OUT/check-report.json" <<'PY'
import hashlib, json, os, sys

with open(sys.argv[1], encoding='utf-8') as handle:
    report = json.load(handle)


def require(condition, message):
    if not condition:
        print('smoke report failed: ' + message, file=sys.stderr)
        raise SystemExit(1)


resources = report.get('resources') or {}
require(resources.get('qfli_toolchain_protocol') == 'qfli-toolchain/1',
        'packaged protocol resource is not qfli-toolchain/1')
require(resources.get('qfli_toolchain_version') == os.environ['VERSION_NAME'],
        'packaged version resource is not ' + os.environ['VERSION_NAME'])
# The empty profile is asserted from the APK, not from the fixture file.
require(resources.get('qfli_toolchain_actions') == '[]',
        'packaged actions resource is not an empty JSON array')
require(resources.get('qfli_toolchain_commands') == '{}',
        'packaged commands resource is not an empty JSON object')
require(resources.get('qfli_toolchain_manifest') == 'qfli-toolchain/manifest.json',
        'packaged manifest resource is not qfli-toolchain/manifest.json')

abis = sorted((report.get('payload') or {}).get('abis') or {})
require(abis == ['arm64-v8a', 'x86_64'],
        'packaged ABI set is ' + repr(abis))

unsigned = report.get('unsigned') or {}
require(unsigned.get('signingBlock') is False, 'packaged APK carries a signing block')
require(unsigned.get('v1Entries') == [], 'packaged APK carries v1 signature entries')
require((report.get('payload') or {}).get('dexEntries') == [],
        'packaged APK carries DEX entries')

digest = hashlib.sha256()
with open(os.environ['APK'], 'rb') as handle:
    for chunk in iter(lambda: handle.read(1024 * 1024), b''):
        digest.update(chunk)
require((report.get('apk') or {}).get('sha256') == digest.hexdigest(),
        'report APK digest differs from the APK on disk')
print('packaged profile verified: empty actions/commands, both ABIs, unsigned')
PY

{
  echo "### Android toolchain extension synthetic Gradle smoke"
  echo
  echo "Pinned Build Tools \`$BUILD_TOOLS_VERSION\` (\`aapt\`), NDK"
  echo "\`$NDK_VERSION\` at API $NDK_API, Gradle 8.14 wrapper, AGP 8.11.1."
  echo
  echo "| Item | Value |"
  echo "| --- | --- |"
  echo "| Version name | \`$VERSION_NAME\` |"
  echo "| Version code | $VERSION_CODE |"
  echo "| Input root | \`$INPUT\` (synthetic) |"
  echo "| Release root | \`$RELEASE_ROOT\` |"
  echo "| APK | \`$(basename "$APK")\`, $(stat -c %s "$APK") bytes |"
  echo "| APK SHA-256 | \`$(sha256sum "$APK" | cut -d' ' -f1)\` |"
  echo "| Checker report SHA-256 | \`$(sha256sum "$OUT/check-report.json" | cut -d' ' -f1)\` |"
  echo
  echo "Both ABI \`libqfli_toolchain.so\` drivers were compiled here from a"
  echo "minimal PIE stub and verified as positioned executables of the"
  echo "expected machine type."
  echo
  echo "The synthetic capability profile is empty: \`actions\` is \`[]\` and"
  echo "\`commands\` is \`{}\`. No action or command is offered, and no Core"
  echo "generator ran."
  echo
  echo "Covers: the committed extension Gradle root assembling one unsigned"
  echo "release APK from a complete synthetic input tree, and that APK passing"
  echo "the frozen package checker for manifest, resources, native inventory and"
  echo "asset payload equality."
  echo
  echo "Does not cover: production artifact content, real capability or action"
  echo "documents, driver runtime behavior, 16 KiB ELF/ZIP alignment, signing,"
  echo "release eligibility or Next UID behavior."
} >>"$GITHUB_STEP_SUMMARY"

info "synthetic extension smoke passed; APK and report under $OUT"
