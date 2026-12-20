"""Hosted acceptance tests for the Android toolchain utility C units.

This module deliberately defines no unittest.TestCase at import time. Generic
unittest discovery may import it, but only the explicit hosted invocation runs
the utility suite:

    python3 -I -B tool/ci/test_android_toolchain_driver.py -v

The suite compiles the checked-in utility harness against the production
request/event sources with strict host GCC flags. It does not exercise or guess
the not-yet-integrated production action driver CLI.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
TOOLCHAIN = ROOT / "native" / "toolchain"
FIXTURE = ROOT / "tool" / "ci" / "fixtures" / "android_toolchain_driver" / "utility_harness.c"
REQUEST_SOURCE = TOOLCHAIN / "android-toolchain-request.c"
EVENT_SOURCE = TOOLCHAIN / "android-toolchain-events.c"


def _base_request() -> dict[str, object]:
    return {
        "protocol": "qfli-toolchain/1",
        "sessionId": "0123456789abcdef0123456789abcdef",
        "action": "compile",
        "language": "cpp",
        "projectRoot": "/tmp/qfli-project",
        "entry": "src/main.cpp",
        "outputDir": "/tmp/qfli-output",
        "assetsRoot": "/tmp/qfli-assets",
        "timeoutMs": 120000,
        "stdinPresent": False,
        "argv": [],
        "lease": {
            "packageName": "com.azurekiln.qfli.cpp.toolchain",
            "longVersionCode": "1",
            "abi": "x86_64",
            "manifestSha256": "0123456789abcdef" * 4,
        },
    }


def _json_bytes(request: dict[str, object]) -> bytes:
    return json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _escaped_ascii_package_request(request: dict[str, object]) -> bytes:
    """Spell every decoded package byte as a JSON Unicode escape."""
    package = request["lease"]["packageName"]
    literal = json.dumps(package).encode("ascii")
    escaped = b'"' + b"".join(
        f"\\u{byte:04x}".encode("ascii") for byte in package.encode("ascii")
    ) + b'"'
    return _json_bytes(request).replace(
        b'"packageName":' + literal, b'"packageName":' + escaped, 1)


def _compile_harness(directory: Path) -> Path:
    missing = [path for path in (FIXTURE, REQUEST_SOURCE, EVENT_SOURCE) if not path.is_file()]
    if missing:
        raise FileNotFoundError("required Android toolchain test source is missing: " + ", ".join(map(str, missing)))
    gcc = shutil.which("gcc")
    if gcc is None:
        raise FileNotFoundError("required hosted host compiler gcc is not available")
    executable = directory / "android-toolchain-utility-harness"
    command = [
        gcc,
        "-std=gnu17",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-O1",
        "-g",
        "-fno-omit-frame-pointer",
        "-I",
        str(TOOLCHAIN),
        "-o",
        str(executable),
        str(FIXTURE),
        str(REQUEST_SOURCE),
        str(EVENT_SOURCE),
    ]
    try:
        subprocess.run(command, check=True, cwd=ROOT, capture_output=True, text=True, timeout=120)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"utility harness compilation failed:\n{error.stdout}\n{error.stderr}") from error
    return executable


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Android toolchain utility tests run only on GitHub Actions")
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise RuntimeError("Android toolchain utility tests require a hosted Linux x86_64 runner")
    runner_temp = os.environ.get("RUNNER_TEMP")
    if not runner_temp or not Path(runner_temp).is_dir():
        raise RuntimeError("RUNNER_TEMP must name the hosted runner scratch directory")
    with tempfile.TemporaryDirectory(prefix="android-toolchain-utility-tests-",
                                     dir=runner_temp) as temporary:
        harness = _compile_harness(Path(temporary))

        class UtilityAcceptanceTests(unittest.TestCase):
            maxDiff = None

            def invoke(self, *arguments: str, input_bytes: bytes | None = None,
                       timeout: float = 10.0) -> subprocess.CompletedProcess[bytes]:
                return subprocess.run(
                    [str(harness), *arguments],
                    input=input_bytes,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                    check=False,
                )

            def parse_request(self, request: dict[str, object], *, raw: bytes | None = None):
                return self.invoke("parse", input_bytes=_json_bytes(request) if raw is None else raw)

            def assert_preaccept_rejection(self, result: subprocess.CompletedProcess[bytes]) -> None:
                self.assertEqual(result.returncode, 2, result.stderr.decode("utf-8", "replace"))
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"request_status=", result.stderr)

            def assert_semantic_rejection(self, result: subprocess.CompletedProcess[bytes],
                                          status: str) -> None:
                self.assertEqual(result.returncode, 2, result.stderr.decode("utf-8", "replace"))
                self.assertIn(b"request_status=0", result.stderr)
                self.assertIn(f"semantic_status={status}".encode(), result.stderr)
                records = self.event_records(result)
                self.assertEqual([record["event"] for record in records], ["accepted", "error"])
                self.assertEqual([record["seq"] for record in records], [1, 2])
                self.assertEqual(records[1]["code"], "bad_request")
                self.assertEqual(records[1]["exitCode"], 2)

            def event_records(self, result: subprocess.CompletedProcess[bytes]) -> list[dict[str, object]]:
                lines = result.stdout.splitlines(keepends=True)
                self.assertTrue(lines, result.stderr.decode("utf-8", "replace"))
                self.assertTrue(all(line.endswith(b"\n") for line in lines))
                self.assertTrue(all(len(line) <= 65536 for line in lines))
                self.assertLessEqual(len(result.stdout), 1024 * 1024)
                self.assertLessEqual(len(lines), 8192)
                records = [json.loads(line[:-1].decode("utf-8")) for line in lines]
                self.assertTrue(all(record["protocol"] == "qfli-toolchain/1" for record in records))
                self.assertTrue(all(record["sessionId"] == _base_request()["sessionId"]
                                    for record in records))
                self.assertEqual([record["seq"] for record in records],
                                 list(range(1, len(records) + 1)))
                self.assertEqual(sum(record["event"] in ("done", "error") for record in records), 1)
                self.assertIn(records[-1]["event"], ("done", "error"))
                self.assertEqual(records[-1]["exitCode"], result.returncode)
                return records

            def test_valid_request_is_correlated_and_emits_accepted_then_one_terminal(self):
                result = self.parse_request(_base_request())
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual([record["event"] for record in records], ["accepted", "done"])
                self.assertEqual([record["seq"] for record in records], [1, 2])
                self.assertTrue(all(record["sessionId"] == _base_request()["sessionId"] for record in records))
                self.assertEqual(records[0]["lease"]["packageName"], "com.azurekiln.qfli.cpp.toolchain")

            def test_malformed_syntax_has_no_accepted_event(self):
                for payload in (b"", b"{", b"[]", b"{\"x\":1,}", b"{} trailing", b"{\"x\":01}"):
                    with self.subTest(payload=payload):
                        self.assert_preaccept_rejection(self.parse_request(_base_request(), raw=payload))

            def test_duplicate_decoded_keys_are_rejected_before_acceptance(self):
                request = _base_request()
                raw = _json_bytes(request)[:-1] + b',"\\u0061ction":"run"}'
                self.assert_preaccept_rejection(self.parse_request(request, raw=raw))

            def test_duplicate_lease_keys_are_rejected_before_acceptance(self):
                request = _base_request()
                raw = _json_bytes(request)
                lease_digest = request["lease"]["manifestSha256"].encode()
                raw = raw.replace(
                    b'"manifestSha256":"' + lease_digest + b'"}',
                    b'"manifestSha256":"' + lease_digest +
                    b'","manifestSha256":"' + lease_digest + b'"}',
                )
                self.assert_preaccept_rejection(self.parse_request(request, raw=raw))

            def test_invalid_utf8_and_unpaired_surrogates_are_rejected(self):
                valid = _json_bytes(_base_request())
                for raw in (valid[:-1] + b',"extra":"\xff"}',
                            valid[:-1] + b',"extra":"\\ud800"}',
                            valid[:-1] + b',"extra":"\\udc00"}'):
                    with self.subTest(raw=raw[-24:]):
                        self.assert_preaccept_rejection(self.parse_request(_base_request(), raw=raw))

            def test_escaped_nul_in_semantic_argv_is_correlated_bad_request(self):
                request = _base_request()
                request["argv"] = ["before\u0000after"]
                self.assert_semantic_rejection(self.parse_request(request), "invalid_token")

            def test_escaped_nul_in_semantic_entry_is_correlated_bad_request(self):
                request = _base_request()
                request["entry"] = "src/\u0000main.cpp"
                self.assert_semantic_rejection(self.parse_request(request), "invalid_path")

            def test_escaped_key_and_paired_surrogate_decode_as_utf8(self):
                request = _base_request()
                request["argv"] = ["café-🙂"]
                raw = _json_bytes(request).replace(b'"action"', b'"\\u0061ction"')
                raw = raw.replace("café-🙂".encode("utf-8"), b"caf\\u00e9-\\ud83d\\ude42")
                result = self.parse_request(request, raw=raw)
                literal = self.parse_request(request)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual(literal.returncode, 0, literal.stderr.decode("utf-8", "replace"))
                self.assertIn(b"argv.0=636166c3a92df09f9982", result.stderr)
                self.assertEqual(result.stderr, literal.stderr)

            def test_session_id_must_be_exactly_32_lowercase_hex_characters(self):
                for token in ("0123456789abcdef0123456789abcde", "0123456789abcdef0123456789abcdeF",
                              "0123456789abcdef0123456789abcdeg"):
                    request = _base_request()
                    request["sessionId"] = token
                    with self.subTest(token=token):
                        self.assert_preaccept_rejection(self.parse_request(request))

            def test_lease_version_decimal_and_positive_int64_boundaries(self):
                maximum = _base_request()
                maximum["lease"]["longVersionCode"] = "9223372036854775807"
                result = self.parse_request(maximum)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                for version in ("0", "00", "+1", "-1", " 1", "9223372036854775808"):
                    request = _base_request()
                    request["lease"]["longVersionCode"] = version
                    with self.subTest(version=version):
                        self.assert_preaccept_rejection(self.parse_request(request))

            def test_a46_package_segments_and_catalog_names_echo_exactly(self):
                # These are the eleven exact design section-2 IDs, not a
                # driver allowlist. Catalog admission belongs to Next.
                packages = (
                    "a.b", "a.B", "A.B0_", "com.Example_tool.V2", "a.class",
                    "com.azurekiln.qfli.cpp.toolchain",
                    "com.azurekiln.qfli.dart.toolchain",
                    "com.azurekiln.qfli.go.toolchain",
                    "com.azurekiln.qfli.java.toolchain",
                    "com.azurekiln.qfli.json.toolchain",
                    "com.azurekiln.qfli.script.toolchain",
                    "com.azurekiln.qfli.note.toolchain",
                    "com.azurekiln.qfli.pyflow.toolchain",
                    "com.azurekiln.qfli.rust.toolchain",
                    "com.azurekiln.qfli.sql.toolchain",
                    "com.azurekiln.qfli.web.toolchain",
                )
                for package in packages:
                    with self.subTest(package=package):
                        request = _base_request()
                        request["lease"]["packageName"] = package
                        result = self.parse_request(request)
                        self.assertEqual(result.returncode, 0,
                                         result.stderr.decode("utf-8", "replace"))
                        records = self.event_records(result)
                        self.assertEqual([record["event"] for record in records],
                                         ["accepted", "done"])
                        self.assertEqual(records[0]["lease"], request["lease"])

            def test_a46_package_byte_boundaries_apply_after_json_decoding(self):
                for length in (3, 128, 129, 200, 201, 222, 223, 224, 255, 256):
                    package = "a." + "b" * (length - 2)
                    request = _base_request()
                    request["lease"]["packageName"] = package
                    self.assertEqual(len(package.encode("utf-8")), length)
                    for spelling, raw in (("literal", _json_bytes(request)),
                                          ("escaped", _escaped_ascii_package_request(request))):
                        with self.subTest(length=length, spelling=spelling):
                            result = self.parse_request(request, raw=raw)
                            if length > 223:
                                self.assert_preaccept_rejection(result)
                                continue
                            self.assertEqual(result.returncode, 0,
                                             result.stderr.decode("utf-8", "replace"))
                            records = self.event_records(result)
                            self.assertEqual([record["event"] for record in records],
                                             ["accepted", "done"])
                            self.assertEqual(records[0]["lease"], request["lease"])

            def test_a46_literal_and_mixed_escape_packages_have_the_same_identity(self):
                request = _base_request()
                request["lease"]["packageName"] = "a.b"
                literal = self.parse_request(request)
                self.assertEqual(literal.returncode, 0,
                                 literal.stderr.decode("utf-8", "replace"))
                raw = _json_bytes(request).replace(
                    b'"packageName":"a.b"', b'"packageName":"\\u0061\\u002eb"', 1)
                escaped = self.parse_request(request, raw=raw)
                self.assertEqual(escaped.returncode, 0,
                                 escaped.stderr.decode("utf-8", "replace"))
                self.assertEqual(escaped.stdout, literal.stdout)
                self.assertEqual(self.event_records(escaped)[0]["lease"], request["lease"])

            def test_a46_package_rejects_invalid_segments_unicode_and_types(self):
                packages = (
                    "", "a", "ab", "android", ".a", "a.", "a..b", ".", "..",
                    "1a.b", "_a.b", "a.1b", "a._b", "a.$b",
                    "a.b-c", "a.b+c", "a/b", "a\\b", "a:b", 'a."b', "a.%62",
                    "a.b\r\n", "é.b", "a.中", "ａ.b", "a．b",
                    "a.\u2028b", "a.\u2029b", "a.🙂",
                    None, 1, True, [], {},
                )
                for package in packages:
                    with self.subTest(package=package):
                        request = _base_request()
                        request["lease"]["packageName"] = package
                        self.assert_preaccept_rejection(self.parse_request(request))

            def test_a46_package_fullmatch_rejects_controls_space_and_del_anywhere(self):
                for codepoint in (*range(0x21), 0x7f):
                    character = chr(codepoint)
                    for package in (character + "a.b", "a" + character + ".b",
                                    "a.b" + character):
                        with self.subTest(codepoint=codepoint, package=package):
                            request = _base_request()
                            request["lease"]["packageName"] = package
                            self.assert_preaccept_rejection(self.parse_request(request))

            def test_a46_package_escaped_spelling_does_not_bypass_fullmatch(self):
                for package in ("a.b\x00", " a.b", "a. b", "a.\tb", "a.b\r",
                                "a.b\n", "a.b\r\n", "a/b", "a\\b"):
                    with self.subTest(package=package):
                        request = _base_request()
                        request["lease"]["packageName"] = package
                        self.assert_preaccept_rejection(self.parse_request(
                            request, raw=_escaped_ascii_package_request(request)))

            def test_a46_package_duplicate_decoded_keys_fail_before_acceptance(self):
                request = _base_request()
                request["lease"]["packageName"] = "a.b"
                member = b'"packageName":"a.b"'
                for duplicate in (b',"packageName":"a.b"',
                                  b',"package\\u004eame":"\\u0061\\u002eb"'):
                    with self.subTest(duplicate=duplicate):
                        raw = _json_bytes(request).replace(member, member + duplicate, 1)
                        self.assert_preaccept_rejection(self.parse_request(request, raw=raw))

            def test_a46_valid_other_package_precedes_semantic_bad_request(self):
                request = _base_request()
                request["lease"]["packageName"] = "com.azurekiln.qfli.sql.toolchain"
                del request["action"]
                result = self.parse_request(request)
                self.assert_semantic_rejection(result, "wrong_type")
                self.assertEqual(self.event_records(result)[0]["lease"], request["lease"])

            def test_request_size_limit_includes_the_json_envelope(self):
                raw = _json_bytes(_base_request())
                exact = raw + b" " * (65536 - len(raw))
                accepted = self.parse_request(_base_request(), raw=exact)
                self.assertEqual(accepted.returncode, 0, accepted.stderr.decode("utf-8", "replace"))
                oversized = exact + b" "
                self.assert_preaccept_rejection(self.parse_request(_base_request(), raw=oversized))

            def test_argv_count_and_aggregate_byte_limits(self):
                allowed = _base_request()
                allowed["argv"] = ["x" * 256] * 64
                result = self.parse_request(allowed)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                exactly_at_aggregate = _base_request()
                exactly_at_aggregate["argv"] = ["x" * 4096] * 4
                result = self.parse_request(exactly_at_aggregate)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                too_many = _base_request()
                too_many["argv"] = [""] * 65
                self.assert_semantic_rejection(self.parse_request(too_many), "limit_exceeded")
                too_large = _base_request()
                too_large["argv"] = ["x" * 4096] * 4 + ["x"]
                self.assert_semantic_rejection(self.parse_request(too_large), "limit_exceeded")
                too_long_item = _base_request()
                too_long_item["argv"] = ["x" * 4097]
                self.assert_semantic_rejection(self.parse_request(too_long_item), "limit_exceeded")

            def test_malformed_and_missing_lease_members_fail_before_acceptance(self):
                for lease in (None, [], {}, "not-an-object"):
                    request = _base_request()
                    request["lease"] = lease
                    with self.subTest(lease=lease):
                        self.assert_preaccept_rejection(self.parse_request(request))
                for field in ("packageName", "longVersionCode", "abi", "manifestSha256"):
                    request = _base_request()
                    del request["lease"][field]
                    with self.subTest(missing=field):
                        self.assert_preaccept_rejection(self.parse_request(request))
                for field, values in (
                    ("packageName", ("single", ".bad.package", "bad..package", "9bad.name", "ok.bad/leaf")),
                    ("longVersionCode", (1, None, "", "1e3", "1.0", "1\u0000")),
                    ("abi", (None, "armeabi-v7a", "x86_64\u0000")),
                    ("manifestSha256", ("A" * 64, "a" * 63, "a" * 65, "g" * 64)),
                ):
                    for value in values:
                        request = _base_request()
                        request["lease"][field] = value
                        with self.subTest(field=field, value=value):
                            self.assert_preaccept_rejection(self.parse_request(request))

            def test_unknown_top_level_and_lease_fields_are_closed_schema_failures(self):
                for key in ("sourceFiles", "env", "shell"):
                    request = _base_request()
                    request[key] = []
                    with self.subTest(key=key):
                        self.assert_preaccept_rejection(self.parse_request(request))
                request = _base_request()
                request["lease"]["unexpected"] = True
                self.assert_preaccept_rejection(self.parse_request(request))

            def test_owned_regular_mode_0600_request_is_read(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    path = Path(directory) / "request.json"
                    path.write_bytes(_json_bytes(_base_request()))
                    path.chmod(0o600)
                    result = self.invoke("owned", str(path))
                    self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                    self.assertEqual([record["event"] for record in self.event_records(result)], ["accepted", "done"])

            def test_owned_file_rejects_wrong_mode_and_symlink(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    root = Path(directory)
                    target = root / "request.json"
                    target.write_bytes(_json_bytes(_base_request()))
                    target.chmod(0o644)
                    self.assert_preaccept_rejection(self.invoke("owned", str(target)))
                    target.chmod(0o600)
                    link = root / "request-link.json"
                    link.symlink_to(target)
                    self.assert_preaccept_rejection(self.invoke("owned", str(link)))

            def test_owned_file_rejects_nonregular_directory(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    request_directory = Path(directory) / "request-directory"
                    request_directory.mkdir()
                    self.assert_preaccept_rejection(
                        self.invoke("owned", str(request_directory)))

            def test_owned_file_rejects_another_owner(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    target = Path(directory) / "request.json"
                    target.write_bytes(_json_bytes(_base_request()))
                    target.chmod(0o600)
                    other_uid = 65534 if os.geteuid() == 0 else 0
                    if os.geteuid() == 0:
                        os.chown(target, other_uid)
                    else:
                        sudo = shutil.which("sudo")
                        self.assertIsNotNone(sudo, "hosted owner test requires noninteractive sudo")
                        subprocess.run([sudo, "-n", "chown", str(other_uid), str(target)],
                                       check=True, capture_output=True, text=True, timeout=10)
                    self.assertNotEqual(target.stat().st_uid, os.geteuid())
                    self.assertEqual(target.stat().st_mode & 0o7777, 0o600)
                    self.assert_preaccept_rejection(self.invoke("owned", str(target)))

            def test_owned_file_rejects_symlink_in_an_ancestor(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    root = Path(directory)
                    real = root / "real" / "nested"
                    real.mkdir(parents=True)
                    request = real / "request.json"
                    request.write_bytes(_json_bytes(_base_request()))
                    request.chmod(0o600)
                    alias = root / "alias"
                    alias.symlink_to(real.parent, target_is_directory=True)
                    self.assert_preaccept_rejection(
                        self.invoke("owned", str(alias / "nested" / "request.json")))
                    nested_alias = real.parent / "nested-alias"
                    nested_alias.symlink_to(real, target_is_directory=True)
                    self.assert_preaccept_rejection(self.invoke(
                        "owned", str(nested_alias / "request.json")))

            def test_owned_file_under_search_only_ancestor_succeeds_as_nonroot(self):
                self.assertNotEqual(os.geteuid(), 0, "search-only proof requires the hosted nonroot user")
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    ancestor = Path(directory) / "search-only"
                    ancestor.mkdir()
                    request = ancestor / "request.json"
                    request.write_bytes(_json_bytes(_base_request()))
                    request.chmod(0o600)
                    ancestor.chmod(0o111)
                    try:
                        self.assertFalse(os.access(ancestor, os.R_OK))
                        self.assertTrue(os.access(ancestor, os.X_OK))
                        result = self.invoke("owned", str(request))
                        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                        self.assertEqual([record["event"] for record in self.event_records(result)],
                                         ["accepted", "done"])
                    finally:
                        ancestor.chmod(0o700)

            def test_owned_fifo_is_rejected_without_waiting_for_a_writer(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    fifo = Path(directory) / "request.fifo"
                    os.mkfifo(fifo, 0o600)
                    try:
                        result = self.invoke("owned", str(fifo), timeout=2.0)
                    except subprocess.TimeoutExpired:
                        self.fail("request parser blocked opening a FIFO before rejecting it")
                    self.assert_preaccept_rejection(result)

            def test_event_writer_rejects_premature_duplicate_and_invalid_terminal_events(self):
                result = self.invoke("events", "guards")
                self.assertEqual(result.returncode, 17, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual([record["event"] for record in records], ["accepted", "stdout", "done"])
                self.assertEqual([record["seq"] for record in records], [1, 2, 3])
                self.assertTrue(records[-1]["outputTruncated"])

            def test_event_writer_json_escapes_controls_and_preserves_utf8(self):
                result = self.invoke("events", "roundtrip")
                self.assertEqual(result.returncode, 7, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["text"], 'quotes"\\\t\r\n\n\x00é中🙂')
                self.assertEqual(records[2]["text"], "stderr\r\nlast-without-newline")
                self.assertEqual(records[-1]["exitCode"], 7)

            def test_error_terminal_json_escapes_text_and_closes_the_writer(self):
                result = self.invoke("events", "error")
                self.assertEqual(result.returncode, 2, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual([record["event"] for record in records], ["accepted", "error"])
                self.assertEqual(records[-1]["code"], "bad_request")
                self.assertEqual(records[-1]["text"], 'bad "input"\né')

            def test_artifact_fields_are_json_escaped_and_preserve_unicode(self):
                result = self.invoke("events", "artifact")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["artifact"]["id"],
                                 "!#$%&'()*+,-./:;<=>?@[\\]^_{}~\"")
                self.assertEqual(records[1]["artifact"]["path"], 'nested/quote"-é.so')
                self.assertEqual(records[1]["artifact"]["runMode"], "native-shared-object")

            def test_artifact_id_accepts_64_escaped_ascii_characters(self):
                result = self.invoke("events", "artifact-max-id")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["artifact"]["id"], '"\\' * 32)
                self.assertEqual(records[1]["artifact"]["path"], "program.so")

            def test_artifact_id_accepts_one_character(self):
                result = self.invoke("events", "artifact-min-id")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["artifact"]["id"], "!")
                self.assertEqual(records[1]["artifact"]["path"], "program.so")

            def test_large_controls_are_escaped_within_bounded_output_chunk(self):
                result = self.invoke("events", "escaped-chunk")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["text"], "\x01" * 4096)

            def test_split_utf8_scalar_is_reassembled_before_event_serialization(self):
                result = self.invoke("events", "split-utf8")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual([record["event"] for record in records], ["accepted", "stdout", "done"])
                self.assertEqual(records[1]["text"], "é")

            def test_invalid_lead_and_incomplete_tail_each_emit_one_replacement(self):
                result = self.invoke("events", "invalid-tail")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["text"], "A�B�")

            def test_text_budget_exhaustion_preserves_artifact_and_terminal(self):
                result = self.invoke("events", "saturate", timeout=20.0)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[0]["event"], "accepted")
                self.assertEqual(records[-2]["event"], "artifact")
                self.assertEqual(records[-1]["event"], "done")
                self.assertTrue(records[-1]["outputTruncated"])
                self.assertEqual([record["seq"] for record in records],
                                 list(range(1, len(records) + 1)))
                self.assertLessEqual(len(result.stdout), 1024 * 1024)
                self.assertTrue(all(len(line) <= 65536 for line in result.stdout.splitlines(keepends=True)))

            def test_artifact_and_error_metadata_are_validated_without_partial_frames(self):
                for mode in ("artifact-invalid", "error-invalid"):
                    with self.subTest(mode=mode):
                        result = self.invoke("events", mode)
                        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                        records = self.event_records(result)
                        self.assertEqual([record["event"] for record in records], ["accepted", "done"])
                        if mode == "artifact-invalid":
                            self.assertEqual(records[0]["seq"], 1)
                            self.assertEqual(records[1]["seq"], 2)

            def test_event_aggregate_budget_counts_json_line_terminators(self):
                probe = self.invoke("events", "budget", str(1024 * 1024))
                self.assertEqual(probe.returncode, 0, probe.stderr.decode("utf-8", "replace"))
                exact_remaining = len(probe.stdout)
                exact = self.invoke("events", "budget", str(exact_remaining))
                exact_stats = dict(line.split("=", 1) for line in exact.stderr.decode().splitlines()
                                   if "=" in line)
                self.assertEqual(exact.returncode, 0, exact.stderr.decode("utf-8", "replace"))
                self.assertEqual(len(exact.stdout), exact_remaining)
                self.assertEqual(int(exact_stats["bytes_after"]) - int(exact_stats["bytes_before"]),
                                 len(exact.stdout))
                self.assertTrue(exact.stdout.endswith(b"\n"))
                short = self.invoke("events", "budget", str(exact_remaining - 1))
                self.assertNotEqual(short.returncode, 0)
                self.assertEqual(short.stdout, b"")

            def test_event_count_limit_allows_last_slot_and_rejects_exhausted_writer(self):
                last_slot = self.invoke("events", "count", "1")
                last_stats = dict(line.split("=", 1) for line in last_slot.stderr.decode().splitlines()
                                  if "=" in line)
                self.assertEqual(last_slot.returncode, 0)
                self.assertEqual(int(last_stats["count_after"]), 8192)
                exhausted = self.invoke("events", "count", "0")
                self.assertNotEqual(exhausted.returncode, 0)
                self.assertEqual(exhausted.stdout, b"")

            def test_valid_numeric_tokens_parse_then_fail_semantic_integer_validation(self):
                for number in ("1000.0", "1e3", "1E+3"):
                    raw = _json_bytes(_base_request()).replace(
                        b'"timeoutMs":120000', b'"timeoutMs":' + number.encode())
                    with self.subTest(number=number):
                        self.assert_semantic_rejection(
                            self.parse_request(_base_request(), raw=raw), "non_integer")

            def test_out_of_range_integer_token_is_semantic_bad_request(self):
                for number in ("-9223372036854775809", "9223372036854775808", "9" * 80,
                               "-0", "0", "999", "120001"):
                    raw = _json_bytes(_base_request()).replace(
                        b'"timeoutMs":120000', b'"timeoutMs":' + number.encode())
                    with self.subTest(number=number):
                        self.assert_semantic_rejection(
                            self.parse_request(_base_request(), raw=raw), "integer_range")

            def test_missing_semantic_fields_are_correlated_bad_requests(self):
                for field in ("action", "language", "projectRoot", "entry", "outputDir",
                              "assetsRoot", "timeoutMs", "stdinPresent", "argv"):
                    request = _base_request()
                    del request[field]
                    with self.subTest(missing=field):
                        self.assert_semantic_rejection(
                            self.parse_request(request), "wrong_type")

            def test_wrong_type_semantic_fields_are_correlated_bad_requests(self):
                cases = {
                    "action": (None, True, {}, []),
                    "language": (None, False, {}, []),
                    "projectRoot": (None, True, {}, []),
                    "entry": (None, True, {}, []),
                    "outputDir": (None, True, {}, []),
                    "assetsRoot": (None, True, {}, []),
                    "timeoutMs": (None, True, "120000", {}, []),
                    "stdinPresent": (None, 0, 1, "false", {}, []),
                    "argv": (None, True, "not-an-array", {}, [1]),
                    "options": (None, True, "", []),
                }
                for field, values in cases.items():
                    for value in values:
                        request = _base_request()
                        request[field] = value
                        with self.subTest(field=field, value=value):
                            self.assert_semantic_rejection(
                                self.parse_request(request), "wrong_type")

            def test_nonempty_options_object_is_correlated_bad_request(self):
                request = _base_request()
                request["options"] = {"unknown": True}
                self.assert_semantic_rejection(
                    self.parse_request(request), "unknown_key")

            def test_escaped_nul_in_each_semantic_path_is_correlated_bad_request(self):
                for field, value in (("projectRoot", "/tmp/project\u0000suffix"),
                                     ("entry", "src/\u0000main.cpp"),
                                     ("outputDir", "/tmp/output\u0000suffix"),
                                     ("assetsRoot", "/tmp/assets\u0000suffix")):
                    request = _base_request()
                    request[field] = value
                    with self.subTest(field=field):
                        self.assert_semantic_rejection(
                            self.parse_request(request), "invalid_path")

            def test_unsafe_semantic_paths_are_correlated_bad_requests(self):
                cases = (
                    ("projectRoot", "relative/root"),
                    ("projectRoot", "/tmp/../outside"),
                    ("outputDir", "/tmp//output"),
                    ("assetsRoot", "/tmp\\assets"),
                    ("entry", "../outside.c"),
                    ("entry", "src\\main.c"),
                    ("entry", "src/C:main.c"),
                )
                for field, value in cases:
                    request = _base_request()
                    request[field] = value
                    with self.subTest(field=field, value=value):
                        self.assert_semantic_rejection(
                            self.parse_request(request), "invalid_path")

            def test_null_error_pointer_is_safe_for_invalid_and_valid_inputs(self):
                result = self.invoke("null-error-arguments", input_bytes=_json_bytes(_base_request()))
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual(result.stdout, b"")

            def test_owned_request_api_accepts_a_null_error_pointer(self):
                with tempfile.TemporaryDirectory(dir=runner_temp) as directory:
                    path = Path(directory) / "request.json"
                    path.write_bytes(_json_bytes(_base_request()))
                    path.chmod(0o600)
                    result = self.invoke("owned-null-error", str(path))
                    self.assertEqual(result.returncode, 0,
                                     result.stderr.decode("utf-8", "replace"))
                    self.assertEqual(result.stdout, b"")

            def test_null_error_pointer_preserves_two_phase_semantic_rejection(self):
                changes = (
                    ("argv", [""] * 65),
                    ("argv", ["x" * 4097]),
                    ("argv", ["x" * 4096] * 4 + ["x"]),
                    ("argv", ["before\u0000after"]),
                    ("options", {"unknown": True}),
                )
                for key, value in changes:
                    request = _base_request()
                    request[key] = value
                    with self.subTest(key=key, size=len(value)):
                        result = self.invoke("parse-null-error", input_bytes=_json_bytes(request))
                        self.assert_semantic_rejection(result, "unreported")
                raw = _json_bytes(_base_request()).replace(b'"timeoutMs":120000',
                                                           b'"timeoutMs":1e3')
                self.assert_semantic_rejection(
                    self.invoke("parse-null-error", input_bytes=raw), "unreported")

            def test_event_text_chunk_limit_is_4096_utf8_bytes(self):
                result = self.invoke("events", "chunk-boundary")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["event"], "stdout")
                self.assertEqual(len(records[1]["text"].encode("utf-8")), 4096)

            def test_event_text_chunk_limit_rejects_4097_bytes(self):
                result = self.invoke("events", "chunk-overflow")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual([record["event"] for record in self.event_records(result)],
                                 ["accepted", "done"])

            def test_final_buffered_text_loss_surfaces_in_terminal_truncation(self):
                for mode in ("finish-loss", "done-loss", "error-loss"):
                    with self.subTest(mode=mode):
                        result = self.invoke("events", mode)
                        expected_exit = 2 if mode == "error-loss" else 0
                        expected_terminal = "error" if mode == "error-loss" else "done"
                        self.assertEqual(result.returncode, expected_exit,
                                         result.stderr.decode("utf-8", "replace"))
                        records = self.event_records(result)
                        self.assertEqual([record["event"] for record in records],
                                         ["accepted", expected_terminal])
                        self.assertTrue(records[-1]["outputTruncated"])

            def test_error_text_limit_is_inclusive_at_4096_bytes(self):
                result = self.invoke("events", "error-boundary")
                self.assertEqual(result.returncode, 2, result.stderr.decode("utf-8", "replace"))
                records = self.event_records(result)
                self.assertEqual(records[1]["event"], "error")
                self.assertEqual(len(records[1]["text"].encode("utf-8")), 4096)

            def test_error_text_4097_bytes_is_rejected_without_partial_frame(self):
                result = self.invoke("events", "error-overflow")
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual([record["event"] for record in self.event_records(result)],
                                 ["accepted", "done"])

            def test_compiled_abi_mismatch_rejects_before_acceptance(self):
                request = _base_request()
                request["lease"]["abi"] = "arm64-v8a"
                self.assert_preaccept_rejection(self.parse_request(request))

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(UtilityAcceptanceTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
