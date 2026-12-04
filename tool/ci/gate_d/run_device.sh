#!/usr/bin/env bash
# Run one Gate D diagnostic profile on a GitHub-hosted Linux emulator.
# The app instrumentation is the only driver launch path; run-as is readback only.
set -Eeuo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

usage() {
  printf 'Usage: bash tool/ci/gate_d/run_device.sh D1|D2 <signed-debug-apk> <fresh-evidence-dir>\n' >&2
  exit 2
}

fail() {
  local message="$1"
  printf 'Gate D runner failure: %s\n' "$message" >&2
  if [[ -n "${EVIDENCE_DIR:-}" && -d "$EVIDENCE_DIR" ]]; then
    printf '%s\n' "$message" > "$EVIDENCE_DIR/failure.txt"
  fi
  exit 1
}

[[ $# -eq 3 ]] || usage
PROFILE="$1"
APK_INPUT="$2"
EVIDENCE_INPUT="$3"
case "$PROFILE" in
  D1) EXPECTED_API=29; EXPECTED_PAGE_SIZE=4096; SYSTEM_IMAGE='system-images;android-29;default;x86_64' ;;
  D2) EXPECTED_API=35; EXPECTED_PAGE_SIZE=16384; SYSTEM_IMAGE='system-images;android-35;google_apis_ps16k;x86_64' ;;
  *) usage ;;
esac

[[ "${GITHUB_ACTIONS:-}" == true ]] || fail 'GitHub-hosted Actions is required.'
[[ "$(uname -s)" == Linux ]] || fail 'A hosted Linux runner is required.'
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"
: "${GITHUB_SHA:?GITHUB_SHA is required}"
: "${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
: "${GITHUB_RUN_ATTEMPT:?GITHUB_RUN_ATTEMPT is required}"
: "${GATE_D_JOB_ID:?Root must supply the authenticated numeric device-job ID as GATE_D_JOB_ID}"

[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]] || fail 'GITHUB_SHA must be a full lowercase source SHA.'
[[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ ]] || fail 'GITHUB_RUN_ID must be decimal.'
[[ "$GITHUB_RUN_ATTEMPT" =~ ^[1-9][0-9]*$ ]] || fail 'GITHUB_RUN_ATTEMPT must be a positive integer.'
[[ "$GATE_D_JOB_ID" =~ ^[0-9]+$ ]] || fail 'GATE_D_JOB_ID must be the numeric GitHub device-job ID.'

APK="$(realpath -- "$APK_INPUT")" || fail 'Cannot resolve the APK path.'
[[ -f "$APK" && ! -L "$APK" && -s "$APK" ]] || fail 'APK must be a nonempty regular file, not a symlink.'
EVIDENCE_DIR="$(realpath -m -- "$EVIDENCE_INPUT")"
[[ "$EVIDENCE_DIR" != / && ! -e "$EVIDENCE_DIR" && ! -L "$EVIDENCE_DIR" ]] ||
  fail 'Evidence directory must be a fresh, nonexistent path.'
mkdir -p -- "$(dirname -- "$EVIDENCE_DIR")"
mkdir -- "$EVIDENCE_DIR" || fail 'Cannot create the fresh evidence directory.'
chmod 700 "$EVIDENCE_DIR"

APK_PACKAGE='com.azurekiln.qfli.cpp.linkdiagnostic'
INSTRUMENTATION='com.azurekiln.qfli.cpp.linkdiagnostic/.GateDInstrumentation'
ADB_SERIAL='emulator-5554'
AVD_NAME="gate-d-${PROFILE,,}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
AVD_NAME="${AVD_NAME:0:48}"
CHALLENGE="$(python3 -I -c 'import secrets; print(secrets.token_hex(16))')" || fail 'Cannot create a random challenge.'
[[ "$CHALLENGE" =~ ^[0-9a-f]{32}$ ]] || fail 'Challenge generator returned an invalid value.'

SDK_ROOT="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-}}"
[[ -n "$SDK_ROOT" ]] || fail 'ANDROID_SDK_ROOT or ANDROID_HOME is required.'
SDK_ROOT="$(realpath -- "$SDK_ROOT")" || fail 'Cannot resolve the Android SDK root.'
if [[ -n "${ANDROID_HOME:-}" && -n "${ANDROID_SDK_ROOT:-}" ]]; then
  [[ "$(realpath -- "$ANDROID_HOME")" == "$SDK_ROOT" ]] || fail 'ANDROID_HOME and ANDROID_SDK_ROOT differ.'
fi
ADB="$SDK_ROOT/platform-tools/adb"
EMULATOR="$SDK_ROOT/emulator/emulator"
SDKMANAGER=''
AVDMANAGER=''
SDKMANAGER="$SDK_ROOT/cmdline-tools/latest/bin/sdkmanager"
AVDMANAGER="$SDK_ROOT/cmdline-tools/latest/bin/avdmanager"
[[ -x "$ADB" ]] || fail "Android platform-tools adb is missing under $SDK_ROOT."
[[ -x "$EMULATOR" ]] || fail "Android emulator is missing under $SDK_ROOT."
[[ -x "$SDKMANAGER" && -x "$AVDMANAGER" ]] || fail 'Android command-line tools are missing.'
[[ -c /dev/kvm && -r /dev/kvm && -w /dev/kvm ]] || fail 'KVM is unavailable to the hosted runner.'

EMULATOR_PID=''
CLEANED=0
cleanup() {
  local original_status=$?
  trap - EXIT INT TERM
  if [[ "$CLEANED" -eq 0 ]]; then
    CLEANED=1
    if [[ -n "$EMULATOR_PID" ]] && kill -0 "$EMULATOR_PID" 2>/dev/null; then
      "$ADB" -s "$ADB_SERIAL" emu kill >> "$EVIDENCE_DIR/cleanup.log" 2>&1 || true
      for _ in {1..20}; do
        kill -0 "$EMULATOR_PID" 2>/dev/null || break
        sleep 1
      done
      if kill -0 "$EMULATOR_PID" 2>/dev/null; then
        kill -TERM "$EMULATOR_PID" 2>/dev/null || true
        sleep 2
      fi
      if kill -0 "$EMULATOR_PID" 2>/dev/null; then
        kill -KILL "$EMULATOR_PID" 2>/dev/null || true
      fi
      wait "$EMULATOR_PID" 2>/dev/null || true
    fi
    if [[ -x "$AVDMANAGER" ]]; then
      timeout --signal=TERM --kill-after=5s 20s "$AVDMANAGER" --silent delete avd --name "$AVD_NAME" \
        >> "$EVIDENCE_DIR/cleanup.log" 2>&1 || true
    fi
  fi
  if [[ "$original_status" -ne 0 && ! -s "$EVIDENCE_DIR/failure.txt" ]]; then
    printf 'Runner stopped before a verified result (exit %s).\n' "$original_status" > "$EVIDENCE_DIR/failure.txt"
  fi
  exit "$original_status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

log() { printf '[gate-d] %s\n' "$*" | tee -a "$EVIDENCE_DIR/runner.log"; }
run_log() {
  log "COMMAND: $*"
  set +e
  "$@" 2>&1 | tee -a "$EVIDENCE_DIR/runner.log"
  local result=${PIPESTATUS[0]}
  set -e
  return "$result"
}

{
  printf 'profile=%s\nexpectedApi=%s\nexpectedPageSize=%s\n' "$PROFILE" "$EXPECTED_API" "$EXPECTED_PAGE_SIZE"
  printf 'challenge=%s\nsourceSha=%s\nrunId=%s\nrunAttempt=%s\njobId=%s\n' \
    "$CHALLENGE" "$GITHUB_SHA" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" "$GATE_D_JOB_ID"
  printf 'systemImage=%s\nserial=%s\napk=%s\n' "$SYSTEM_IMAGE" "$ADB_SERIAL" "$APK"
} > "$EVIDENCE_DIR/invocation.txt"

# Accept licenses on the hosted runner only. Ignore yes(1)'s expected SIGPIPE,
# but preserve sdkmanager's result and the complete terminal output.
log 'Accepting Android SDK licenses on the hosted runner.'
set +e
set -o pipefail
yes | timeout --signal=TERM --kill-after=5s 180s "$SDKMANAGER" --sdk_root="$SDK_ROOT" --licenses 2>&1 \
  | tee -a "$EVIDENCE_DIR/sdk-licenses.log"
license_status=${PIPESTATUS[1]}
set -e
[[ "$license_status" -eq 0 ]] || fail 'Android SDK license acceptance failed.'

log "Profile $PROFILE: requesting official SDK image $SYSTEM_IMAGE."
run_log timeout --signal=TERM --kill-after=10s 900s "$SDKMANAGER" --sdk_root="$SDK_ROOT" --channel=0 --install \
  platform-tools emulator "$SYSTEM_IMAGE" || fail 'SDK image installation failed or exceeded 15 minutes.'
{
  "$EMULATOR" -version
  "$ADB" version
  "$SDKMANAGER" --version
  cat "$SDK_ROOT/system-images/android-$EXPECTED_API/$( [[ "$PROFILE" == D1 ]] && printf default || printf google_apis_ps16k )/x86_64/source.properties"
} > "$EVIDENCE_DIR/sdk-versions.txt" 2>&1

IMAGE_PATH="$SDK_ROOT/${SYSTEM_IMAGE//\;/\/}"
[[ -d "$IMAGE_PATH" ]] || fail "Selected official system image is absent: $IMAGE_PATH"
[[ -s "$IMAGE_PATH/package.xml" ]] || fail 'System image package.xml is missing.'
cp -- "$IMAGE_PATH/package.xml" "$EVIDENCE_DIR/system-image-package.xml"
"$ADB" version > "$EVIDENCE_DIR/adb-version.txt" 2>&1 || fail 'Cannot record adb version.'
"$EMULATOR" -version > "$EVIDENCE_DIR/emulator-version.txt" 2>&1 || fail 'Cannot record emulator version.'
timeout --signal=TERM --kill-after=5s 30s "$EMULATOR" -accel-check \
  > "$EVIDENCE_DIR/emulator-accel-check.log" 2>&1 || fail 'Android emulator did not confirm KVM acceleration.'

log "Creating fresh AVD $AVD_NAME."
set +e
printf 'no\n' | timeout --signal=TERM --kill-after=5s 90s "$AVDMANAGER" --silent create avd \
  --name "$AVD_NAME" --package "$SYSTEM_IMAGE" --device pixel_2 --force \
  > "$EVIDENCE_DIR/avd-create.log" 2>&1
avd_status=${PIPESTATUS[1]}
set -e
[[ "$avd_status" -eq 0 ]] || fail 'AVD creation failed.'

log 'Starting the x86_64 emulator with hardware acceleration; no page-size override is used.'
"$EMULATOR" -avd "$AVD_NAME" -port 5554 -accel on -no-window -no-audio -no-boot-anim \
  -gpu swiftshader_indirect -no-snapshot -no-snapshot-save -wipe-data \
  > "$EVIDENCE_DIR/emulator.log" 2>&1 &
EMULATOR_PID=$!
timeout --signal=TERM --kill-after=5s 240s "$ADB" -s "$ADB_SERIAL" wait-for-device \
  > "$EVIDENCE_DIR/adb-wait.log" 2>&1 || fail 'Emulator did not become available within four minutes.'
boot_deadline=$((SECONDS + 240))
booted=''
while (( SECONDS < boot_deadline )); do
  booted="$(timeout --signal=TERM --kill-after=2s 8s "$ADB" -s "$ADB_SERIAL" shell getprop sys.boot_completed 2>>"$EVIDENCE_DIR/adb-boot.log" || true)"
  [[ "$booted" == *1* ]] && break
  sleep 2
done
[[ "$booted" == *1* ]] || fail 'Android system boot exceeded four minutes.'
"$ADB" -s "$ADB_SERIAL" devices -l > "$EVIDENCE_DIR/adb-devices.txt" 2>&1 || fail 'Cannot record emulator device inventory.'
DEVICE_API="$(timeout --signal=TERM --kill-after=2s 10s "$ADB" -s "$ADB_SERIAL" shell getprop ro.build.version.sdk \
  | tr -d '\r')" || fail 'Cannot read emulator API level.'
[[ "$DEVICE_API" =~ ^[0-9]+$ ]] || fail 'Emulator returned a nonnumeric API level.'
if [[ "$PROFILE" == D1 ]]; then
  [[ "$DEVICE_API" == 29 ]] || fail "D1 emulator API is $DEVICE_API, expected exactly 29."
else
  (( DEVICE_API >= 35 )) || fail "D2 emulator API is $DEVICE_API, expected at least 35."
fi
printf 'observedSdkApi=%s\n' "$DEVICE_API" >> "$EVIDENCE_DIR/invocation.txt"

log 'Installing only the supplied diagnostic APK; compiler/driver processes are never shell-launched.'
run_log timeout --signal=TERM --kill-after=10s 120s "$ADB" -s "$ADB_SERIAL" install -t -r "$APK" \
  || fail 'Debug APK installation failed.'

log "Invoking app-owned instrumentation $INSTRUMENTATION for challenge $CHALLENGE."
set +e
timeout --signal=INT --kill-after=10s 600s "$ADB" -s "$ADB_SERIAL" shell am instrument -w -r \
  -e profile "$PROFILE" \
  -e expectedApi "$EXPECTED_API" \
  -e expectedPageSize "$EXPECTED_PAGE_SIZE" \
  -e receipt gate-d-device.json \
  -e challenge "$CHALLENGE" \
  -e sourceSha "$GITHUB_SHA" \
  -e runId "$GITHUB_RUN_ID" \
  -e runAttempt "$GITHUB_RUN_ATTEMPT" \
  -e jobId "$GATE_D_JOB_ID" \
  "$INSTRUMENTATION" 2>&1 | tee "$EVIDENCE_DIR/instrumentation.log" | tee -a "$EVIDENCE_DIR/runner.log"
instrumentation_status=${PIPESTATUS[0]}
set -e
printf 'instrumentationExitCode=%s\n' "$instrumentation_status" >> "$EVIDENCE_DIR/invocation.txt"

log 'Reading the app-owned receipt and case evidence with run-as cat only.'
set +e
python3 -I -B "$SCRIPT_DIR/verify_device.py" \
  --apk "$APK" \
  --evidence-dir "$EVIDENCE_DIR" \
  --profile "$PROFILE" \
  --challenge "$CHALLENGE" \
  --source-sha "$GITHUB_SHA" \
  --run-id "$GITHUB_RUN_ID" \
  --run-attempt "$GITHUB_RUN_ATTEMPT" \
  --job-id "$GATE_D_JOB_ID" \
  --device-api "$DEVICE_API" \
  --instrumentation-exit "$instrumentation_status" \
  --instrumentation-log "$EVIDENCE_DIR/instrumentation.log" \
  --adb "$ADB" --serial "$ADB_SERIAL" --package "$APK_PACKAGE" \
  2>&1 | tee "$EVIDENCE_DIR/verification.log" | tee -a "$EVIDENCE_DIR/runner.log"
verification_status=${PIPESTATUS[0]}
set -e
if [[ "$verification_status" -ne 0 ]]; then
  printf 'Instrumentation exit=%s; hosted receipt verification exit=%s.\n' \
    "$instrumentation_status" "$verification_status" > "$EVIDENCE_DIR/failure.txt"
  exit 1
fi

printf 'Gate D %s completed with a complete app-origin device receipt.\n' "$PROFILE" \
  | tee "$EVIDENCE_DIR/READY.txt" | tee -a "$EVIDENCE_DIR/runner.log"
