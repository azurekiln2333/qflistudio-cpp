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

    native = directory / "native-template"
    native.mkdir(mode=0o700)
    host_compiler_header = directory / "fixture-host-compiler.h"
    host_compiler_header.write_text(
        f"#define QFLI_FIXTURE_HOST_CC {json.dumps(gcc)}\n", encoding="ascii"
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

    driver = native / "libqfli_toolchain.so"
    _compile_command(
        [gcc, "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-fPIE", "-pie",
         "-DQFLI_DRIVER_HOST_TEST=1",
         "-Wl,-z,max-page-size=16384,-z,common-page-size=16384",
         "-Wl,-z,relro,-z,now", "-pthread", "-I", str(TOOLCHAIN),
         *(str(path) for path in DRIVER_SOURCES), "-ldl", "-o", str(driver)],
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
                 result: subprocess.CompletedProcess[bytes]) -> list[dict[str, object]]:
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
    test.assertEqual(records[0]["lease"], LEASE)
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
                       input_bytes: bytes = b"", timeout: float = 20.0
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

            def records(self, result: subprocess.CompletedProcess[bytes]) -> list[dict[str, object]]:
                return _parse_jsonl(self, result)

            def assert_correlated_error(self, result: subprocess.CompletedProcess[bytes],
                                        code: str | None = None) -> list[dict[str, object]]:
                records = self.records(result)
                self.assertEqual(records[-1]["event"], "error")
                self.assertNotEqual(result.returncode, 0)
                if code is not None:
                    self.assertEqual(records[-1]["code"], code)
                self.assertEqual(records[-1]["exitCode"], result.returncode)
                return records

            def assert_no_tool_invocation(self) -> None:
                self.assertFalse((self.paths["native"] / ".fixture-role-1.log").exists())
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
                self.assertIn("main.c", calls[0])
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
                        self.assertEqual(result.returncode, 2)
                        self.assertEqual(result.stdout, b"")
                        self.assertEqual(
                            result.stderr,
                            b"QFLI toolchain: invalid request\n",
                        )
                        self.assertNotIn(b"do-not-reflect-this-value", result.stderr)
                        self.assert_no_tool_invocation()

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
