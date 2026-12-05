"""Hosted process acceptance tests for the Android toolchain driver.

This module defines no unittest cases at import time. The explicit invocation
is hosted-only and builds the real public driver in RUNNER_TEMP:

    python3 -I -B tool/ci/test_android_toolchain_driver_process.py -v

The fixture tools occupy the production sibling filenames. Requests still
enter only through ``libqfli_toolchain.so --qfli-request <request.json>``.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
TOOLCHAIN = ROOT / "native" / "toolchain"
FIXTURE_ROOT = ROOT / "tool" / "ci" / "fixtures" / "android_toolchain_driver_process"
TOOL_FIXTURE = FIXTURE_ROOT / "tool_fixture.c"
PROGRAM_FIXTURE = FIXTURE_ROOT / "program_fixture.c"
DRIVER_SOURCES = (
    TOOLCHAIN / "android-toolchain-driver.c",
    TOOLCHAIN / "android-toolchain-driver-files.c",
    TOOLCHAIN / "android-toolchain-driver-sha256.c",
    TOOLCHAIN / "android-toolchain-request.c",
    TOOLCHAIN / "android-toolchain-events.c",
)
DRIVER_HEADERS = (
    TOOLCHAIN / "android-toolchain-driver-private.h",
    TOOLCHAIN / "android-toolchain-driver-sha256.h",
    TOOLCHAIN / "android-toolchain-request.h",
    TOOLCHAIN / "android-toolchain-events.h",
)
NATIVE_NAMES = (
    "libqfli_toolchain.so",
    "libqfli_clang.so",
    "libqfli-ld.lld-.so",
    "libqfli_executor.so",
    "libc++_shared.so",
)
SESSION_ID = "0123456789abcdef0123456789abcdef"
LEASE = {
    "packageName": "com.azurekiln.qfli.cpp.toolchain",
    "longVersionCode": "1",
    "abi": "x86_64",
    "manifestSha256": "0123456789abcdef" * 4,
}
ASSET_FILES = (
    "sysroot/usr/include/stdio.h",
    "sysroot/usr/include/c++/v1/vector",
    "sysroot/usr/lib/x86_64-linux-android/21/crtbegin_so.o",
    "sysroot/usr/lib/x86_64-linux-android/21/crtend_so.o",
    "sysroot/usr/lib/x86_64-linux-android/21/libc.so",
    "sysroot/usr/lib/x86_64-linux-android/21/libc++.so",
    "sysroot/usr/lib/x86_64-linux-android/libatomic.a",
    "sysroot/usr/lib/x86_64-linux-android/libunwind.a",
    "lib/clang/15.0.7/include/stddef.h",
    "lib/clang/15.0.7/lib/linux/libclang_rt.builtins-x86_64-android.a",
)


def _base_request(paths: dict[str, Path]) -> dict[str, object]:
    return {
        "protocol": "qfli-toolchain/1",
        "sessionId": SESSION_ID,
        "action": "compile",
        "language": "c",
        "projectRoot": str(paths["project"]),
        "entry": "main.c",
        "outputDir": str(paths["output"]),
        "assetsRoot": str(paths["assets"]),
        "timeoutMs": 30000,
        "stdinPresent": False,
        "argv": [],
        "lease": dict(LEASE),
    }


def _encode_request(request: dict[str, object]) -> bytes:
    return json.dumps(request, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _compile_command(command: list[str], description: str) -> None:
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True,
                                text=True, check=False, timeout=120)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{description} exceeded the hosted compile timeout") from error
    if result.returncode != 0:
        raise RuntimeError(
            f"{description} failed with exit {result.returncode}:\n"
            f"{result.stdout}\n{result.stderr}"
        )


# Linked only into the hosted test executable. Faults enter at real syscall
# boundaries; production source has no environment-controlled test hooks.
DRIVER_FAULT_WRAPPERS = r'''
#define _GNU_SOURCE 1
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static pid_t owner;
static char fault[96];
static bool expired;
static unsigned int phase;
static unsigned int pending_verifications;
static unsigned int hot_reads;
static int hot_fd = -1;
static bool hot_ready;
static bool proc_failed_once;

__attribute__((constructor)) static void initialize_fault(void) {
    owner = getpid();
    const char *value = getenv("QFLI_DRIVER_TEST_FAULT");
    if (value != NULL) (void)snprintf(fault, sizeof(fault), "%s", value);
}

static void trigger_at(const char *boundary) {
    if (getpid() != owner) return;
    const size_t length = strlen(boundary);
    if (strncmp(fault, boundary, length) != 0 || fault[length] != '-') return;
    if (strcmp(fault + length, "-cancel") == 0) (void)raise(SIGTERM);
    if (strcmp(fault + length, "-timeout") == 0) expired = true;
}

int __real_clock_gettime(clockid_t clock_id, struct timespec *value);
int __wrap_clock_gettime(clockid_t clock_id, struct timespec *value) {
    const int result = __real_clock_gettime(clock_id, value);
    if (result == 0 && clock_id == CLOCK_MONOTONIC && expired) value->tv_sec += 3600;
    return result;
}

pid_t __real_getpgrp(void);
pid_t __wrap_getpgrp(void) {
    const pid_t result = __real_getpgrp();
    if (getpid() == owner) {
        ++phase;
        if (phase == 1u) trigger_at("before-compile-fork");
        if (phase == 2u) trigger_at("before-link-fork");
        if (phase == 3u) trigger_at("before-run-fork");
    }
    return result;
}

ssize_t __real_read(int fd, void *buffer, size_t capacity);
ssize_t __wrap_read(int fd, void *buffer, size_t capacity) {
    if (getpid() == owner && phase == 3u && fd > STDERR_FILENO &&
        capacity == 8192u && strncmp(fault, "hot-", 4u) == 0) {
        struct stat status;
        if (hot_fd < 0 && fstat(fd, &status) == 0 && S_ISFIFO(status.st_mode)) hot_fd = fd;
        if (fd == hot_fd) {
            if (!hot_ready) {
                const ssize_t amount = __real_read(fd, buffer, capacity);
                if (amount > 0) hot_ready = true;
                return amount;
            }
            /* Model a perpetually readable pipe deterministically, including
             * after the retained output cap. The other pipe remains real. */
            const struct timespec delay = {0, 1000000L};
            (void)nanosleep(&delay, NULL);
            memset(buffer, 'x', capacity);
            if (++hot_reads == 64u) trigger_at("hot");
            return (ssize_t)capacity;
        }
    }
    return __real_read(fd, buffer, capacity);
}

int __real_open(const char *path, int flags, ...);
int __wrap_open(const char *path, int flags, ...) {
    mode_t mode = 0;
    if ((flags & O_CREAT) != 0) {
        va_list arguments;
        va_start(arguments, flags);
        mode = (mode_t)va_arg(arguments, int);
        va_end(arguments);
    }
    long parent = 0, thread = 0;
    int used = 0;
    if (getpid() == owner && phase == 3u &&
        sscanf(path, "/proc/%ld/task/%ld/children%n", &parent, &thread, &used) == 2 &&
        used > 0 && path[used] == '\0' && parent == thread &&
        ((strcmp(fault, "proc-root") == 0 && parent == (long)owner) ||
         (strcmp(fault, "proc-subtree") == 0 && parent != (long)owner) ||
         (strcmp(fault, "proc-once") == 0 && parent == (long)owner &&
          !proc_failed_once))) {
        if (strcmp(fault, "proc-once") == 0) proc_failed_once = true;
        errno = EACCES;
        return -1;
    }
    return __real_open(path, flags, mode);
}

static bool fd_ends_with(int fd, const char *suffix, bool private_path) {
    char link[64], path[8192];
    (void)snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
    const ssize_t length = readlink(link, path, sizeof(path) - 1u);
    if (length < 0 || (size_t)length >= sizeof(path) - 1u) return false;
    path[length] = '\0';
    const size_t suffix_length = strlen(suffix);
    return (size_t)length >= suffix_length &&
        strcmp(path + (size_t)length - suffix_length, suffix) == 0 &&
        (!private_path || strstr(path, "/.qfli-toolchain-") != NULL);
}

int __real_fchmod(int fd, mode_t mode);
int __wrap_fchmod(int fd, mode_t mode) {
    const int result = __real_fchmod(fd, mode);
    if (result == 0 && getpid() == owner) {
        if (mode == 0500 && fd_ends_with(fd, "/project", true)) trigger_at("snapshot");
        if (mode == 0400 && fd_ends_with(fd, "/program.pending.so", true)) {
            ++pending_verifications;
            if (pending_verifications == 1u) trigger_at("verified");
            if (pending_verifications == 2u) trigger_at("prepublish");
        }
        if (mode == 0400 && fd_ends_with(fd, "/program.so", false)) trigger_at("published");
    }
    return result;
}

int __real_unlinkat(int directory, const char *name, int flags);
int __wrap_unlinkat(int directory, const char *name, int flags) {
    const int result = __real_unlinkat(directory, name, flags);
    if (result == 0 && flags == AT_REMOVEDIR &&
        strncmp(name, ".qfli-toolchain-", strlen(".qfli-toolchain-")) == 0)
        trigger_at("finished");
    return result;
}

pid_t __real_waitpid(pid_t child, int *status, int options);
pid_t __wrap_waitpid(pid_t child, int *status, int options) {
    if (getpid() == owner && strcmp(fault, "wait-never-ready") == 0 &&
        (options & WNOHANG) != 0) return 0;
    return __real_waitpid(child, status, options);
}
'''


def _compile_host_inputs(directory: Path) -> Path:
    required = (*DRIVER_SOURCES, *DRIVER_HEADERS, TOOL_FIXTURE, PROGRAM_FIXTURE)
    missing = [path for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(
            "required Android toolchain process-test input is missing: "
            + ", ".join(map(str, missing))
        )
    gcc = shutil.which("gcc")
    if gcc is None:
        raise FileNotFoundError("required hosted host compiler gcc is not available")
    gcc = str(Path(gcc).resolve())

    # The driver deliberately excludes host tools from PATH. Pin GCC's
    # transitive assembler/linker lookup to this fixture-only -B directory.
    host_tools = directory / "fixture-host-tools"
    host_tools.mkdir(mode=0o700)
    for name in ("as", "ld"):
        tool = shutil.which(name)
        if tool is None:
            raise FileNotFoundError(f"required hosted host tool {name} is not available")
        (host_tools / name).symlink_to(Path(tool).resolve(strict=True))

    native = directory / "native-template"
    native.mkdir(mode=0o700)
    host_compiler_header = directory / "fixture-host-compiler.h"
    host_compiler_header.write_text(
        f"#define QFLI_FIXTURE_HOST_CC {json.dumps(gcc)}\n"
        f"#define QFLI_FIXTURE_HOST_TOOL_PREFIX {json.dumps(str(host_tools) + '/')}\n",
        encoding="ascii",
    )
    pie_flags = [
        "-fPIE",
        "-pie",
        "-Wl,-z,max-page-size=16384,-z,common-page-size=16384",
        "-Wl,-z,relro,-z,now",
    ]
    for role, name in ((1, "libqfli_clang.so"),
                       (2, "libqfli-ld.lld-.so"),
                       (3, "libqfli_executor.so")):
        _compile_command(
            [gcc, "-std=gnu17", "-Wall", "-Wextra", "-Werror", *pie_flags,
             f"-DQFLI_FIXTURE_ROLE={role}", "-include", str(host_compiler_header),
             str(TOOL_FIXTURE), "-o", str(native / name)],
            f"{name} hosted PIE fixture",
        )

    _compile_command(
        [gcc, "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared",
         "-DQFLI_FIXTURE_ROLE=4", str(TOOL_FIXTURE), "-o",
         str(native / "libc++_shared.so")],
        "libc++_shared.so hosted runtime fixture",
    )

    wrapper_source = directory / "driver-fault-wrappers.c"
    wrapper_source.write_text(DRIVER_FAULT_WRAPPERS, encoding="ascii")
    wrapper_flags = [f"-Wl,--wrap={name}" for name in
                     ("clock_gettime", "getpgrp", "read", "open", "fchmod",
                      "unlinkat", "waitpid")]
    driver = native / "libqfli_toolchain.so"
    _compile_command(
        [gcc, "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-fPIE", "-pie",
         "-DQFLI_DRIVER_HOST_TEST=1",
         "-Wl,-z,max-page-size=16384,-z,common-page-size=16384",
         "-Wl,-z,relro,-z,now", "-pthread", "-I", str(TOOLCHAIN),
         *(str(path) for path in DRIVER_SOURCES), str(wrapper_source),
         *wrapper_flags, "-ldl", "-o", str(driver)],
        "public Android toolchain driver hosted PIE",
    )
    for name in NATIVE_NAMES:
        path = native / name
        if not path.is_file():
            raise FileNotFoundError(f"hosted driver build did not produce {path}")
        os.chmod(path, 0o700 if name != "libc++_shared.so" else 0o600)
    return native


def _create_assets(root: Path) -> None:
    for relative in ASSET_FILES:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(("hosted fixture: " + relative + "\n").encode("ascii"))
        os.chmod(path, 0o400)
    for current, directories, _files in os.walk(root, topdown=False):
        for name in directories:
            os.chmod(Path(current) / name, 0o500)
    os.chmod(root, 0o500)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> object:
    raise ValueError(f"non-JSON numeric constant: {token}")


def _parse_jsonl(test: unittest.TestCase,
                 result: subprocess.CompletedProcess[bytes], *,
                 expected_lease: dict[str, object] | None = None) -> list[dict[str, object]]:
    test.assertLessEqual(len(result.stdout), 1024 * 1024)
    lines = result.stdout.splitlines(keepends=True)
    test.assertTrue(lines, result.stderr.decode("utf-8", "replace"))
    test.assertLessEqual(len(lines), 8192)
    records: list[dict[str, object]] = []
    for line in lines:
        test.assertTrue(line.endswith(b"\n"), "protocol frame is missing LF")
        test.assertFalse(line.endswith(b"\r\n"), "protocol frame uses CRLF")
        test.assertLessEqual(len(line), 65536)
        value = json.loads(line[:-1].decode("utf-8", "strict"),
                           object_pairs_hook=_unique_object,
                           parse_constant=_reject_json_constant)
        test.assertIsInstance(value, dict)
        record = value
        event = record.get("event")
        common = {"protocol", "sessionId", "seq", "event"}
        event_keys = {
            "accepted": common | {"lease"},
            "stdout": common | {"text"},
            "stderr": common | {"text"},
            "artifact": common | {"artifact"},
            "done": common | {"exitCode", "outputTruncated"},
            "error": common | {"code", "text", "exitCode", "outputTruncated"},
        }
        test.assertIn(event, event_keys)
        test.assertEqual(set(record), event_keys[event])
        records.append(record)

    test.assertEqual([record["protocol"] for record in records],
                     ["qfli-toolchain/1"] * len(records))
    test.assertEqual([record["sessionId"] for record in records],
                     [SESSION_ID] * len(records))
    test.assertEqual([record["seq"] for record in records],
                     list(range(1, len(records) + 1)))
    test.assertEqual(records[0]["event"], "accepted")
    test.assertEqual(sum(record["event"] in ("done", "error") for record in records), 1)
    test.assertIn(records[-1]["event"], ("done", "error"))
    test.assertEqual(records[-1]["exitCode"], result.returncode)
    test.assertEqual(records[0]["lease"], LEASE if expected_lease is None else expected_lease)
    for record in records:
        if record["event"] in ("stdout", "stderr"):
            test.assertIsInstance(record["text"], str)
        elif record["event"] == "artifact":
            artifact = record["artifact"]
            test.assertIsInstance(artifact, dict)
            test.assertEqual(set(artifact),
                             {"id", "path", "type", "size", "sha256", "abi", "runMode"})
    return records


def _process_group_members(group_id: int) -> list[int]:
    members: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="ascii")
            fields = text[text.rfind(")") + 1:].split()
            if len(fields) >= 3 and int(fields[2]) == group_id:
                members.append(int(entry.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
            continue
    return members


def _wait_process_group_empty(group_id: int, timeout: float = 2.0) -> list[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _reap_adopted_children()
        members = _process_group_members(group_id)
        if not members:
            return []
        time.sleep(0.02)
    _reap_adopted_children()
    return _process_group_members(group_id)


def _reap_adopted_children() -> None:
    while True:
        try:
            child, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if child == 0:
            return


def _signal_group(group_id: int, signum: int) -> None:
    try:
        os.killpg(group_id, signum)
    except ProcessLookupError:
        pass


def _clean_group(group_id: int) -> None:
    _signal_group(group_id, signal.SIGTERM)
    deadline = time.monotonic() + 0.3
    while time.monotonic() < deadline and _process_group_members(group_id):
        _reap_adopted_children()
        time.sleep(0.02)
    _signal_group(group_id, signal.SIGKILL)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        _reap_adopted_children()
        if not _process_group_members(group_id):
            return
        time.sleep(0.02)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                return digest.hexdigest()
            digest.update(block)


def _fixture_invocations(text: str) -> list[list[str]]:
    invocations: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("pid="):
            if current is not None:
                invocations.append(current)
            current = []
        elif line.startswith("arg[") and current is not None:
            _prefix, encoded = line.split("=", 1)
            current.append(bytes.fromhex(encoded).decode("utf-8", "strict"))
    if current is not None:
        invocations.append(current)
    return invocations


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Android toolchain process tests run only on GitHub Actions")
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise RuntimeError("Android toolchain process tests require hosted Linux x86_64")
    runner_temp = os.environ.get("RUNNER_TEMP")
    if not runner_temp or not Path(runner_temp).is_dir():
        raise RuntimeError("RUNNER_TEMP must name the hosted runner scratch directory")

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), "PR_SET_CHILD_SUBREAPER")

    with tempfile.TemporaryDirectory(prefix="android-toolchain-process-tests-",
                                     dir=runner_temp) as temporary:
        native_template = _compile_host_inputs(Path(temporary))

        class DriverProcessAcceptanceTests(unittest.TestCase):
            maxDiff = None

            def setUp(self) -> None:
                case_root = Path(temporary) / ("case-" + self.id().rsplit(".", 1)[-1])
                if case_root.exists():
                    raise AssertionError(f"test case scratch already exists: {case_root}")
                case_root.mkdir(mode=0o700)
                self.case_root = case_root
                self.paths = {
                    "native": case_root / "native",
                    "assets": case_root / "assets",
                    "project": case_root / "project",
                    "session": case_root / "session",
                    "output": case_root / "output",
                }
                for key in ("native", "project", "session", "output"):
                    self.paths[key].mkdir(mode=0o700)
                for name in NATIVE_NAMES:
                    source = native_template / name
                    destination = self.paths["native"] / name
                    shutil.copyfile(source, destination)
                    os.chmod(destination, 0o700 if name != "libc++_shared.so" else 0o600)
                _create_assets(self.paths["assets"])
                self.paths["source"] = self.paths["project"] / "main.c"
                self.paths["source"].write_bytes(PROGRAM_FIXTURE.read_bytes())
                os.chmod(self.paths["source"], 0o600)
                self.request_path = self.paths["session"] / "request.json"
                self.driver_path = self.paths["native"] / "libqfli_toolchain.so"

            def request(self, **overrides: object) -> dict[str, object]:
                request = _base_request(self.paths)
                request.update(overrides)
                self.request_path.write_bytes(_encode_request(request))
                os.chmod(self.request_path, 0o600)
                return request

            def invoke(self, *, request: dict[str, object] | None = None,
                       raw_request: bytes | None = None,
                       input_bytes: bytes = b"", timeout: float = 20.0,
                       fault: str = ""
                       ) -> subprocess.CompletedProcess[bytes]:
                if request is not None and raw_request is not None:
                    raise ValueError("request and raw_request are mutually exclusive")
                if raw_request is not None:
                    self.request_path.write_bytes(raw_request)
                    os.chmod(self.request_path, 0o600)
                elif request is None:
                    self.request()
                else:
                    self.request_path.write_bytes(_encode_request(request))
                    os.chmod(self.request_path, 0o600)
                process = subprocess.Popen(
                    [str(self.driver_path), "--qfli-request", str(self.request_path)],
                    cwd=self.paths["project"], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    start_new_session=True, close_fds=True,
                    env={**os.environ, "QFLI_DRIVER_TEST_FAULT": fault},
                )
                self.driver_group_id = process.pid
                try:
                    stdout, stderr = process.communicate(input=input_bytes, timeout=timeout)
                except subprocess.TimeoutExpired as error:
                    observed = b"".join(
                        value for value in (error.stdout, error.stderr) if value is not None
                    )
                    groups = {process.pid}
                    groups.update(int(value) for value in re.findall(rb"pgid=(\d+)", observed))
                    for group_id in groups:
                        _clean_group(group_id)
                    try:
                        stdout, stderr = process.communicate(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        stdout, stderr = process.communicate(timeout=3.0)
                    raise AssertionError(
                        f"driver exceeded {timeout}s; stdout={stdout[-2000:]!r}; "
                        f"stderr={stderr[-2000:]!r}"
                    ) from error

                groups = {process.pid}
                groups.update(int(value) for value in
                              re.findall(rb"pgid=(\d+)", stdout + stderr))
                leaked: dict[int, list[int]] = {}
                for group_id in groups:
                    members = _wait_process_group_empty(group_id)
                    if members:
                        leaked[group_id] = members
                if leaked:
                    for group_id in leaked:
                        _clean_group(group_id)
                    self.fail(f"driver returned with live process-group members: {leaked}")
                return subprocess.CompletedProcess(
                    [str(self.driver_path), "--qfli-request", str(self.request_path)],
                    process.returncode, stdout, stderr,
                )

            def records(self, result: subprocess.CompletedProcess[bytes], *,
                        expected_lease: dict[str, object] | None = None) -> list[dict[str, object]]:
                return _parse_jsonl(self, result, expected_lease=expected_lease)

            def assert_correlated_error(self, result: subprocess.CompletedProcess[bytes],
                                        code: str | None = None, *,
                                        expected_lease: dict[str, object] | None = None
                                        ) -> list[dict[str, object]]:
                records = self.records(result, expected_lease=expected_lease)
                self.assertEqual(records[-1]["event"], "error")
                self.assertNotEqual(result.returncode, 0)
                if code is not None:
                    self.assertEqual(records[-1]["code"], code)
                self.assertEqual(records[-1]["exitCode"], result.returncode)
                return records

            def assert_preaccept_rejection(self, result: subprocess.CompletedProcess[bytes]) -> None:
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"QFLI toolchain: invalid request\n")
                self.assertLessEqual(len(result.stderr), 4096)
                self.assert_no_tool_invocation()
                self.assertFalse((self.paths["project"] / ".qfli-user-main-ran").exists())

            def assert_no_tool_invocation(self) -> None:
                for role in (1, 2, 3):
                    self.assertFalse((self.paths["native"] / f".fixture-role-{role}.log").exists())
                self.assertEqual(list(self.paths["output"].iterdir()), [])

            def test_compile_emits_typed_hashed_artifact_without_running_main(self) -> None:
                request = self.request(action="compile")
                result = self.invoke(request=request)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                self.assertEqual([record["event"] for record in records][0], "accepted")
                self.assertEqual(records[-1]["event"], "done")
                artifact_records = [record for record in records if record["event"] == "artifact"]
                self.assertEqual(len(artifact_records), 1)
                self.assertEqual(records[-2], artifact_records[0])
                artifact = artifact_records[0]["artifact"]
                self.assertEqual(artifact["id"], "program")
                self.assertEqual(artifact["path"], "program.so")
                self.assertEqual(artifact["type"], "native-shared-object")
                self.assertEqual(artifact["runMode"], "native-shared-object")
                self.assertEqual(artifact["abi"], "x86_64")
                self.assertIs(type(artifact["size"]), int)
                output = self.paths["output"] / "program.so"
                self.assertTrue(output.is_file())
                self.assertEqual(artifact["size"], output.stat().st_size)
                self.assertEqual(artifact["sha256"], _sha256(output))
                self.assertEqual(stat.S_IMODE(output.stat().st_mode) & 0o222, 0)
                text = "".join(str(record.get("text", "")) for record in records)
                self.assertNotIn("program-pid=", text)
                self.assertNotIn(".qfli-user-main-ran", text)
                self.assertFalse((self.paths["project"] / ".qfli-user-main-ran").exists())

                compiler_log = (self.paths["native"] / ".fixture-role-1.log").read_text(
                    encoding="ascii"
                )
                calls = _fixture_invocations(compiler_log)
                self.assertEqual(len(calls), 2, compiler_log)
                self.assertIn("--target=x86_64-linux-android21", calls[0])
                self.assertIn("-std=c17", calls[0])
                self.assertIn("-c", calls[0])
                self.assertIn("./main.c", calls[0])
                self.assertTrue(any(argument.startswith("--ld-path=") for argument in calls[1]))
                self.assertIn("-shared", calls[1])
                linker_log = (self.paths["native"] / ".fixture-role-2.log").read_text(
                    encoding="ascii"
                )
                linker_calls = _fixture_invocations(linker_log)
                self.assertEqual(len(linker_calls), 1, linker_log)
                self.assertIn("-shared", linker_calls[0])
                self.assertTrue(any(argument.endswith("program.o")
                                    for argument in linker_calls[0]))

            def test_run_preserves_argument_boundaries_and_finite_stdin_bytes(self) -> None:
                arguments = ["echo-both", "space with quote ' \"", "café🙂",
                             "; touch qfli-shell-injection-marker ;"]
                stdin = b"\x00\xffUTF-8: \xc3\xa9\x00\n"
                request = self.request(action="run", argv=arguments, stdinPresent=True)
                result = self.invoke(request=request, input_bytes=stdin)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                self.assertEqual(records[-1]["event"], "done")
                self.assertFalse(any(record["event"] == "artifact" for record in records))
                output = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stdout")
                expected_arguments = ["main.c", *arguments]
                for index, argument in enumerate(expected_arguments):
                    expected = f"argv[{index}]={argument.encode('utf-8').hex()}\n"
                    self.assertIn(expected, output)
                self.assertIn(f"stdin-bytes={len(stdin)} hex={stdin.hex()}\n", output)
                self.assertFalse((self.paths["project"] /
                                  "qfli-shell-injection-marker").exists())

            def test_explicit_empty_stdin_is_eof_and_does_not_read_input_file(self) -> None:
                (self.paths["project"] / "input.txt").write_bytes(b"must-not-be-read")
                request = self.request(action="run", argv=["echo-stdin"], stdinPresent=True)
                result = self.invoke(request=request, input_bytes=b"")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                output = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stdout")
                self.assertIn("stdin-bytes=0 hex=\n", output)
                self.assertNotIn(b"must-not-be-read", result.stdout)

            def test_absent_explicit_stdin_uses_the_project_input_file(self) -> None:
                input_file = b"project-input\x00\xff"
                (self.paths["project"] / "input.txt").write_bytes(input_file)
                request = self.request(action="run", argv=["echo-stdin"], stdinPresent=False)
                result = self.invoke(request=request)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                output = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stdout")
                self.assertIn(f"stdin-bytes={len(input_file)} hex={input_file.hex()}\n", output)

            def test_invalid_stdin_presence_and_absent_input_bytes_do_not_launch_tools(self) -> None:
                cases: list[tuple[str, dict[str, object], bytes]] = []
                missing = _base_request(self.paths)
                missing["action"] = "run"
                missing.pop("stdinPresent")
                cases.append(("missing presence flag", missing, b""))
                wrong_type = _base_request(self.paths)
                wrong_type["action"] = "run"
                wrong_type["stdinPresent"] = "false"
                cases.append(("wrong presence type", wrong_type, b""))
                absent_with_bytes = _base_request(self.paths)
                absent_with_bytes["action"] = "run"
                absent_with_bytes["stdinPresent"] = False
                cases.append(("bytes without request input", absent_with_bytes,
                              b"not declared as request input"))

                for label, request, input_bytes in cases:
                    with self.subTest(case=label):
                        result = self.invoke(request=request, input_bytes=input_bytes)
                        records = self.assert_correlated_error(result, "bad_request")
                        self.assertEqual(records[0]["event"], "accepted")
                        self.assert_no_tool_invocation()
                        self.assertFalse((self.paths["project"] /
                                          ".qfli-user-main-ran").exists())

            def test_streaming_output_preserves_unicode_and_replaces_invalid_bytes(self) -> None:
                request = self.request(action="run", argv=["output-fixture"])
                result = self.invoke(request=request)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                stdout = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stdout")
                stderr = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stderr")
                self.assertIn("A€\r\n\n�Z", stdout)
                self.assertIn('E\n\\"🙂', stderr)

            def test_compiler_and_program_processes_inherit_the_driver_group(self) -> None:
                compile_request = self.request(action="compile")
                compile_result = self.invoke(request=compile_request)
                self.assertEqual(compile_result.returncode, 0,
                                 compile_result.stderr.decode("utf-8", "replace"))
                compile_records = self.records(compile_result)
                compiler_transcript = "".join(str(record.get("text", ""))
                                               for record in compile_records)
                compiler_group_ids = [int(value) for value in
                                      re.findall(r"pgid=(\d+)", compiler_transcript)]
                self.assertTrue(compiler_group_ids, compiler_transcript)
                compiler_driver_group = self.driver_group_id
                self.assertEqual(set(compiler_group_ids), {compiler_driver_group})

                run_request = self.request(action="run", argv=["echo-argv"])
                run_result = self.invoke(request=run_request)
                self.assertEqual(run_result.returncode, 0,
                                 run_result.stderr.decode("utf-8", "replace"))
                run_records = self.records(run_result)
                program_transcript = "".join(str(record.get("text", ""))
                                              for record in run_records)
                program_group_ids = [int(value) for value in
                                     re.findall(r"pgid=(\d+)", program_transcript)]
                self.assertTrue(program_group_ids, program_transcript)
                self.assertEqual(set(program_group_ids), {self.driver_group_id})

            def test_program_nonzero_exit_uses_done_with_the_original_status(self) -> None:
                request = self.request(action="run", argv=["exit", "37"])
                result = self.invoke(request=request)
                self.assertEqual(result.returncode, 37, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                self.assertEqual(records[-1]["event"], "done")
                self.assertEqual(records[-1]["exitCode"], 37)
                self.assertFalse(any(record["event"] == "error" for record in records))

            def test_compiler_failure_is_correlated_and_emits_no_artifact(self) -> None:
                self.paths["source"].write_text(
                    "/* QFLI_FIXTURE_COMPILER_FAIL */\nint main(void) { return 0; }\n",
                    encoding="ascii",
                )
                request = self.request(action="compile")
                result = self.invoke(request=request)
                records = self.assert_correlated_error(result, "compile_failed")
                self.assertTrue(any(record["event"] == "stderr" and
                                    "fixture compiler failure" in record["text"]
                                    for record in records))
                self.assertFalse(any(record["event"] == "artifact" for record in records))
                self.assertFalse((self.paths["output"] / "program.so").exists())
                self.assertFalse((self.paths["project"] / ".qfli-user-main-ran").exists())

            def test_traversal_entry_is_rejected_after_acceptance_without_tool_launch(self) -> None:
                outside = self.case_root / "outside.c"
                outside.write_bytes(b"protected path sentinel\n")
                before = _sha256(outside)
                request = self.request(action="compile", entry="../outside.c")
                result = self.invoke(request=request)
                records = self.assert_correlated_error(result, "bad_request")
                self.assertEqual(records[0]["event"], "accepted")
                self.assert_no_tool_invocation()
                self.assertEqual(_sha256(outside), before)

            def test_symlinked_project_entry_cannot_escape_the_snapshot(self) -> None:
                outside = self.case_root / "outside.c"
                outside.write_bytes(b"protected symlink sentinel\n")
                before = _sha256(outside)
                (self.paths["project"] / "escape.c").symlink_to(outside)
                request = self.request(action="compile", entry="escape.c")
                result = self.invoke(request=request)
                records = self.assert_correlated_error(result)
                self.assertEqual(records[0]["event"], "accepted")
                self.assert_no_tool_invocation()
                self.assertEqual(_sha256(outside), before)

            def test_unsupported_action_is_a_correlated_no_launch_failure(self) -> None:
                request = self.request(action="execute-shell")
                result = self.invoke(request=request)
                records = self.assert_correlated_error(result, "unsupported_action")
                self.assertEqual([record["event"] for record in records],
                                 ["accepted", "error"])
                self.assert_no_tool_invocation()

            def test_unsupported_language_is_a_correlated_no_launch_failure(self) -> None:
                request = self.request(action="run", language="rust")
                result = self.invoke(request=request)
                records = self.assert_correlated_error(result, "unsupported_language")
                self.assertEqual([record["event"] for record in records],
                                 ["accepted", "error"])
                self.assert_no_tool_invocation()

            def test_a46_valid_package_syntax_is_echoed_before_owner_action_error(self) -> None:
                # The portable driver has no independent selected-package
                # facts. Next owns catalog/host exclusion and installed identity.
                packages = (
                    "a.b", "a.B", "A.B0_", "com.Example_tool.V2", "a.class",
                    "com.azurekiln.qfli.sql.toolchain", "com.azurekiln.qflistudio",
                    *("a." + "b" * (length - 2)
                      for length in (128, 129, 200, 201, 222, 223)),
                )
                for package in packages:
                    with self.subTest(package=package):
                        request = _base_request(self.paths)
                        request["action"] = "execute-shell"
                        request["lease"]["packageName"] = package
                        result = self.invoke(request=request)
                        records = self.assert_correlated_error(
                            result, "unsupported_action", expected_lease=request["lease"])
                        self.assertEqual([record["event"] for record in records],
                                         ["accepted", "error"])
                        self.assertEqual(result.returncode, 2)
                        self.assertEqual(result.stderr, b"")
                        self.assert_no_tool_invocation()

            def test_a46_escaped_package_names_use_decoded_length_and_identity(self) -> None:
                for length in (3, 222, 223, 224, 256):
                    package = "a." + "b" * (length - 2)
                    request = _base_request(self.paths)
                    request["action"] = "execute-shell"
                    request["lease"]["packageName"] = package
                    escaped = b'"' + b"".join(
                        f"\\u{byte:04x}".encode("ascii") for byte in package.encode("ascii")
                    ) + b'"'
                    raw = _encode_request(request).replace(
                        b'"packageName":' + json.dumps(package).encode("ascii"),
                        b'"packageName":' + escaped, 1)
                    with self.subTest(length=length):
                        result = self.invoke(raw_request=raw)
                        if length > 223:
                            self.assert_preaccept_rejection(result)
                            continue
                        records = self.assert_correlated_error(
                            result, "unsupported_action", expected_lease=request["lease"])
                        self.assertEqual([record["event"] for record in records],
                                         ["accepted", "error"])
                        self.assertEqual(result.stderr, b"")
                        self.assert_no_tool_invocation()

            def test_a46_invalid_package_syntax_has_fixed_preaccept_rejection(self) -> None:
                packages = (
                    "", "a", "ab", "android", ".a", "a.", "a..b", ".", "..",
                    "1a.b", "_a.b", "a.1b", "a._b", "a.$b",
                    "a.b-c", "a.b+c", "a/b", "a\\b", "a:b", 'a."b', "a.%62",
                    " a.b", "a. b", "a.b ", "a.\tb", "a.b\r", "a.b\n",
                    "a.b\r\n", "a.b\x00", "a.b\x7f", "é.b", "a.中", "ａ.b", "a．b",
                    "a.\u2028b", "a.\u2029b", "a.🙂", None, 1, True, [], {},
                    *("a." + "b" * (length - 2) for length in (224, 255, 256)),
                )
                for package in packages:
                    with self.subTest(package=package):
                        request = _base_request(self.paths)
                        request["lease"]["packageName"] = package
                        self.assert_preaccept_rejection(self.invoke(request=request))
                missing = _base_request(self.paths)
                del missing["lease"]["packageName"]
                self.assert_preaccept_rejection(self.invoke(request=missing))

            def test_a46_package_escaped_controls_and_duplicate_keys_are_preaccept(self) -> None:
                request = _base_request(self.paths)
                request["lease"]["packageName"] = "a.b"
                member = b'"packageName":"a.b"'
                for spelling in (b'"a.b\\u0000"', b'"\\u0020a.b"', b'"a.\\u0020b"',
                                 b'"a.\\u0009b"', b'"a.b\\u000d"', b'"a.b\\u000a"',
                                 b'"a.b\\r\\n"', b'"a\\u002fb"', b'"a\\/b"',
                                 b'"a\\u005cb"'):
                    with self.subTest(spelling=spelling):
                        raw = _encode_request(request).replace(
                            member, b'"packageName":' + spelling, 1)
                        self.assert_preaccept_rejection(self.invoke(raw_request=raw))
                for duplicate in (b',"packageName":"a.b"',
                                  b',"package\\u004eame":"\\u0061\\u002eb"'):
                    with self.subTest(duplicate=duplicate):
                        raw = _encode_request(request).replace(member, member + duplicate, 1)
                        self.assert_preaccept_rejection(self.invoke(raw_request=raw))

            def test_a46_valid_other_package_keeps_later_semantic_errors_correlated(self) -> None:
                for package in ("com.azurekiln.qfli.sql.toolchain", "a." + "b" * 221):
                    for field, value in (("action", None), ("argv", ["before\x00after"])):
                        with self.subTest(package=package, field=field):
                            request = _base_request(self.paths)
                            request["lease"]["packageName"] = package
                            if field == "action":
                                del request[field]
                            else:
                                request[field] = value
                            result = self.invoke(request=request)
                            records = self.assert_correlated_error(
                                result, "bad_request", expected_lease=request["lease"])
                            self.assertEqual([record["event"] for record in records],
                                             ["accepted", "error"])
                            self.assertEqual(result.stderr, b"")
                            self.assert_no_tool_invocation()

            def test_a46_test_oracle_still_rejects_a_mismatching_accepted_lease(self) -> None:
                # This guards the test expectation, not the Next/Core cleanup
                # implementation, whose correlation gate is independently owned.
                request = _base_request(self.paths)
                request["action"] = "execute-shell"
                request["lease"]["packageName"] = "com.azurekiln.qfli.sql.toolchain"
                result = self.invoke(request=request)
                self.assert_correlated_error(
                    result, "unsupported_action", expected_lease=request["lease"])
                with self.assertRaises(AssertionError):
                    self.records(result)
                self.assert_no_tool_invocation()

            def test_untrusted_requests_fail_before_acceptance_with_fixed_diagnostic(self) -> None:
                valid = _base_request(self.paths)
                unknown_key = dict(valid)
                unknown_key["attackerControlled"] = "do-not-reflect-this-value"
                invalid_session = dict(valid)
                invalid_session["sessionId"] = "../invalid-session"
                cases = (
                    ("malformed JSON", b"{"),
                    ("closed envelope", _encode_request(unknown_key)),
                    ("invalid session", _encode_request(invalid_session)),
                )
                for label, raw_request in cases:
                    with self.subTest(case=label):
                        result = self.invoke(raw_request=raw_request)
                        self.assert_preaccept_rejection(result)
                        self.assertNotIn(b"do-not-reflect-this-value", result.stderr)

            def assert_no_artifact_or_workspace(self, records: list[dict[str, object]]) -> None:
                self.assertFalse(any(record["event"] == "artifact" for record in records))
                self.assertEqual(list(self.paths["output"].iterdir()), [])
                self.assertEqual(list(self.case_root.glob(".qfli-toolchain-*")), [])

            def compiler_calls(self) -> list[list[str]]:
                log = self.paths["native"] / ".fixture-role-1.log"
                return _fixture_invocations(log.read_text(encoding="ascii")) if log.exists() else []

            def test_b1_option_and_response_like_entries_are_single_inert_sources(self) -> None:
                # Each spelling remains a canonical project filename. Do not
                # reject @ or '-' names instead of making their operands inert.
                entries = ("@selected.c", "-Iselected.c", "--help.c",
                           "nested/@selected.c", "nested/-Dselected.c")
                (self.paths["project"] / "unselected.c").write_text(
                    "#error the driver must compile only the selected entry\n", encoding="ascii")
                for entry in entries:
                    with self.subTest(entry=entry):
                        source = self.paths["project"] / entry
                        source.parent.mkdir(parents=True, exist_ok=True)
                        source.write_bytes(PROGRAM_FIXTURE.read_bytes())
                        before = len(self.compiler_calls())
                        request = self.request(action="run", entry=entry,
                                               argv=["echo-argv"], options={})
                        result = self.invoke(request=request)
                        self.assertEqual(result.returncode, 0, result.stdout[-2000:])
                        records = self.records(result)
                        calls = self.compiler_calls()[before:]
                        self.assertEqual(len(calls), 2)
                        self.assertEqual(calls[0].count("./" + entry), 1)
                        self.assertNotIn(entry, calls[0])
                        self.assertEqual([arg for arg in calls[0] if arg.endswith(".c")],
                                         ["./" + entry])
                        output = "".join(str(record.get("text", "")) for record in records
                                         if record["event"] == "stdout")
                        basename = entry.rsplit("/", 1)[-1]
                        self.assertIn(f"argv[0]={basename.encode('utf-8').hex()}\n", output)
                        self.assert_no_artifact_or_workspace(records)

            def test_b1_response_file_cannot_select_a_different_translation_unit(self) -> None:
                (self.paths["project"] / "@injected.c").write_text(
                    "-DRESPONSE_OPTION=1 replacement.c\n", encoding="ascii")
                (self.paths["project"] / "replacement.c").write_text(
                    "int main(void) { return 0; }\n", encoding="ascii")
                result = self.invoke(request=self.request(action="run", entry="@injected.c",
                                                         options={}))
                records = self.assert_correlated_error(result, "compile_failed")
                calls = self.compiler_calls()
                self.assertEqual(len(calls), 1)
                self.assertIn("./@injected.c", calls[0])
                self.assert_no_artifact_or_workspace(records)

            def test_b1_nonempty_options_remain_correlated_no_launch_errors(self) -> None:
                for options in ({"flags": ["-include", "replacement.c"]},
                                {"responseFile": "@injected.c"}, {"sources": ["extra.c"]}):
                    with self.subTest(options=options):
                        result = self.invoke(request=self.request(options=options))
                        self.assert_correlated_error(result, "bad_request")
                        self.assert_no_tool_invocation()

            def test_b2_perpetually_readable_stdout_yields_to_stderr_and_timeout(self) -> None:
                self.paths["source"].write_text(
                    '#include <unistd.h>\n'
                    'int main(void) { write(2, "fair-stderr\\n", 12); '
                    'write(1, "ready\\n", 6); for (;;) pause(); }\n',
                    encoding="ascii")
                started = time.monotonic()
                result = self.invoke(request=self.request(action="run"),
                                     fault="hot-timeout", timeout=8.0)
                records = self.assert_correlated_error(result, "timeout")
                self.assertEqual(result.returncode, 124)
                self.assertLess(time.monotonic() - started, 6.0)
                self.assertTrue(records[-1]["outputTruncated"])
                stderr = "".join(str(record.get("text", "")) for record in records
                                 if record["event"] == "stderr")
                self.assertIn("fair-stderr\n", stderr)
                self.assert_no_artifact_or_workspace(records)

            def test_b2_perpetually_readable_stdout_honors_cancellation(self) -> None:
                self.paths["source"].write_text(
                    '#include <unistd.h>\n'
                    'int main(void) { write(1, "ready\\n", 6); for (;;) pause(); }\n',
                    encoding="ascii")
                result = self.invoke(request=self.request(action="run"),
                                     fault="hot-cancel", timeout=8.0)
                records = self.assert_correlated_error(result, "cancelled")
                self.assertEqual(result.returncode, 130)
                self.assertTrue(records[-1]["outputTruncated"])
                self.assert_no_artifact_or_workspace(records)

            def test_b2_real_continuous_output_cannot_starve_timeout_or_cleanup(self) -> None:
                self.paths["source"].write_text(
                    '#include <signal.h>\n#include <string.h>\n#include <unistd.h>\n'
                    'int main(void) { char b[8192]; memset(b, 120, sizeof b); '
                    'signal(SIGTERM, SIG_IGN); for (;;) { write(1, b, sizeof b); '
                    'write(2, b, sizeof b); } }\n', encoding="ascii")
                started = time.monotonic()
                result = self.invoke(request=self.request(action="run", timeoutMs=1500),
                                     timeout=8.0)
                records = self.assert_correlated_error(result, "timeout")
                self.assertEqual(result.returncode, 124)
                self.assertLess(time.monotonic() - started, 6.0)
                self.assertTrue(records[-1]["outputTruncated"])
                self.assert_no_artifact_or_workspace(records)

            def test_b3_failed_subtree_enumeration_keeps_partial_pids_and_reports_failure(self) -> None:
                self.paths["source"].write_text(
                    '#include <signal.h>\n#include <unistd.h>\n'
                    'int main(void) { signal(SIGTERM, SIG_IGN); '
                    'for (int i = 0; i < 3; ++i) if (fork() == 0) for (;;) pause(); '
                    'for (;;) pause(); }\n', encoding="ascii")
                result = self.invoke(request=self.request(action="run", timeoutMs=1500),
                                     fault="proc-subtree", timeout=8.0)
                self.assertEqual(len(self.compiler_calls()), 2)
                records = self.assert_correlated_error(result, "internal")
                self.assertEqual(result.returncode, 125)
                self.assertIn("cleanup", str(records[-1]["text"]))
                self.assert_no_artifact_or_workspace(records)

            def test_b3_transient_enumeration_failure_is_not_hidden_by_successful_cleanup(self) -> None:
                result = self.invoke(request=self.request(action="run"),
                                     fault="proc-once", timeout=8.0)
                self.assertEqual(len(self.compiler_calls()), 2)
                records = self.assert_correlated_error(result, "internal")
                self.assertEqual(result.returncode, 125)
                self.assertIn("cleanup", str(records[-1]["text"]))
                self.assert_no_artifact_or_workspace(records)

            def test_b3_failed_root_enumeration_still_kills_and_reaps_known_child(self) -> None:
                self.paths["source"].write_text(
                    '#include <signal.h>\n#include <unistd.h>\n'
                    'int main(void) { signal(SIGTERM, SIG_IGN); for (;;) pause(); }\n',
                    encoding="ascii")
                result = self.invoke(request=self.request(action="run", timeoutMs=1500),
                                     fault="proc-root", timeout=8.0)
                self.assertEqual(len(self.compiler_calls()), 2)
                records = self.assert_correlated_error(result, "internal")
                self.assertEqual(result.returncode, 125)
                self.assertIn("cleanup", str(records[-1]["text"]))
                self.assert_no_artifact_or_workspace(records)

            def test_b3_never_ready_waitpid_is_bounded_and_reports_cleanup_failure(self) -> None:
                self.paths["source"].write_text(
                    "/* QFLI_FIXTURE_COMPILER_WAIT */\nint main(void) { return 0; }\n",
                    encoding="ascii")
                result = self.invoke(request=self.request(timeoutMs=1000),
                                     fault="wait-never-ready", timeout=6.0)
                records = self.assert_correlated_error(result, "internal")
                self.assertEqual(result.returncode, 125)
                self.assertIn("cleanup", str(records[-1]["text"]))
                self.assertEqual(len(self.compiler_calls()), 1)
                self.assert_no_artifact_or_workspace(records)

            def test_b4_prelaunch_fences_block_compile_link_and_run(self) -> None:
                for boundary, expected_calls in (("snapshot", 0),
                                                 ("before-compile-fork", 0),
                                                 ("before-link-fork", 1),
                                                 ("before-run-fork", 2)):
                    for condition, code, exit_code in (("cancel", "cancelled", 130),
                                                       ("timeout", "timeout", 124)):
                        with self.subTest(boundary=boundary, condition=condition):
                            before = len(self.compiler_calls())
                            result = self.invoke(request=self.request(action="run"),
                                                 fault=f"{boundary}-{condition}")
                            records = self.assert_correlated_error(result, code)
                            self.assertEqual(result.returncode, exit_code)
                            self.assertEqual(len(self.compiler_calls()) - before, expected_calls)
                            self.assertFalse(any("program-pid=" in str(record.get("text", ""))
                                                 for record in records))
                            self.assert_no_artifact_or_workspace(records)

            def test_b4_verification_publication_and_terminal_fences_remove_artifacts(self) -> None:
                cases = (("verified", "compile"), ("verified", "run"),
                         ("prepublish", "compile"), ("published", "compile"),
                         ("finished", "compile"), ("finished", "run"))
                for boundary, action in cases:
                    for condition, code, exit_code in (("cancel", "cancelled", 130),
                                                       ("timeout", "timeout", 124)):
                        with self.subTest(boundary=boundary, action=action, condition=condition):
                            result = self.invoke(request=self.request(action=action),
                                                 fault=f"{boundary}-{condition}")
                            records = self.assert_correlated_error(result, code)
                            self.assertEqual(result.returncode, exit_code)
                            if boundary == "verified":
                                self.assertFalse(any("program-pid=" in str(record.get("text", ""))
                                                     for record in records))
                            self.assert_no_artifact_or_workspace(records)

            def test_output_bound_drains_the_child_and_preserves_the_terminal(self) -> None:
                request = self.request(action="run", argv=["large-output"])
                result = self.invoke(request=request, timeout=20.0)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.records(result)
                self.assertEqual(records[-1]["event"], "done")
                self.assertTrue(records[-1]["outputTruncated"])
                text_records = [record for record in records
                                if record["event"] in ("stdout", "stderr")]
                self.assertTrue(text_records)
                for record in text_records:
                    self.assertLessEqual(len(record["text"].encode("utf-8")), 4096)
                self.assertIn("program-pid=", "".join(
                    str(record.get("text", "")) for record in records
                    if record["event"] == "stderr"
                ))

            def test_program_and_grandchild_inherit_the_driver_group_and_are_reaped(self) -> None:
                request = self.request(action="run", argv=["leave-grandchild"])
                result = self.invoke(request=request, timeout=15.0)
                records = self.assert_correlated_error(result, "run_failed")
                self.assertEqual(records[-1]["event"], "error")
                self.assertEqual(result.returncode, 125)
                transcript = result.stdout.decode("utf-8", "replace")
                observed = [int(value) for value in re.findall(r"pgid=(\d+)", transcript)]
                self.assertTrue(observed, transcript)
                self.assertEqual(set(observed), {self.driver_group_id})
                terminal_text = str(records[-1]["text"])
                self.assertIn("orphan", terminal_text.lower())

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(DriverProcessAcceptanceTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
