#!/usr/bin/env python3
"""Source fixtures for inspect_android_link_inputs.py.

Every fixture is built in memory with the standard library. Nothing here runs
the collector as a subprocess, touches the network, or reads a downloaded
artifact: the tests import the module and call its functions with synthetic
bytes.

Coverage is deliberately narrow and matches the reviewed regressions:

1. A four- or five-byte ELF magic becomes a recorded `elf-unreadable` record
   instead of an `IndexError` escaping the collector.
2. The Actions artifact layer bounds its entry count, its sidecar read and its
   inner-archive read, and rejects duplicate or ambiguous identities instead of
   choosing one.
3. A duplicated target data-ZIP container path is ambiguous and fails, while a
   duplicated probe member inside one container stays an observation.
4. The run-level claimed head SHA is recorded and never compared to the
   archived `sourceCommit`.

These are source tests, not artifact checks. They prove nothing about run
46815303681 or any real package.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

import inspect_android_link_inputs as collector


ARM64 = 183
X86_64 = 62
CLAIMED_HEAD = "ac52ea04bb08e84e0886fe53f0db24844b6271a7"
SOURCE_COMMIT = "1" * 40
ARM_TRIPLE = "aarch64-linux-android"
X64_TRIPLE = "x86_64-linux-android"


def elf(machine: int = ARM64, e_type: int = 1, elf_class: int = 2) -> bytes:
    """Return a minimal, header-valid ELF image with no sections or segments."""
    if elf_class == 2:
        identification = b"\x7fELF\x02\x01\x01" + b"\0" * 9
        return struct.pack(
            "<16sHHIQQQIHHHHHH", identification, e_type, machine, 1,
            0, 0, 0, 0, 64, 56, 0, 64, 0, 0)
    identification = b"\x7fELF\x01\x01\x01" + b"\0" * 9
    return struct.pack(
        "<16sHHIIIIIHHHHHH", identification, e_type, machine, 1,
        0, 0, 0, 0, 52, 32, 0, 40, 0, 0)


def zip_bytes(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        for name, data in members:
            package.writestr(name, data)
    return buffer.getvalue()


def tar_bytes(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as package:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            package.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def toolchain_json(abi: str = "arm64-v8a", triple: str = ARM_TRIPLE) -> bytes:
    return json.dumps({
        "formatVersion": 1,
        "llvmVersion": "15.0.7",
        "ndkVersion": "27.0.12077973",
        "architecture": abi,
        "targetTriple": triple,
        "apiLevel": 21,
        "resourceDirectory": "lib/clang/15.0.7",
        "sysroot": "sysroot",
    }).encode("utf-8")


def build_manifest(abi: str = "arm64-v8a", **overrides) -> bytes:
    document = {
        "platform": "android",
        "architecture": abi,
        "sourceCommit": SOURCE_COMMIT,
        "sourceDirty": False,
        "runId": "46815303681",
        "runAttempt": "3",
        "runUrl": None,
        "packagerSha256": "0" * 64,
        "llvmVersion": "15.0.7",
        "ndkVersion": "27.0.12077973",
        "deviceExecutionVerified": False,
    }
    document.update(overrides)
    return json.dumps(document).encode("utf-8")


def probe_members(triple: str = ARM_TRIPLE, machine: int = ARM64,
                  extra: list[tuple[str, bytes]] | None = None) -> list[tuple[str, bytes]]:
    """The probe set in the form package-android-llvm.ps1 produces it."""
    root = f"sysroot/usr/lib/{triple}"
    members = [
        (f"{root}/crtbegin_so.o", elf(machine, 1)),
        (f"{root}/crtend_so.o", elf(machine, 1)),
        (f"{root}/libc.so", b"INPUT ( libc.so )\n"),
        (f"{root}/libm.so", b"INPUT ( libm.so )\n"),
        (f"{root}/libdl.so", b"INPUT ( libdl.so )\n"),
        (f"{root}/libc++.so", b"INPUT ( libc++_shared.so )"),
        (f"{root}/libc++_shared.so", elf(machine, 3)),
    ]
    members.extend(extra or [])
    return members


def probe_data_zip(abi: str = "arm64-v8a", machine: int = ARM64,
                   extra: list[tuple[str, bytes]] | None = None) -> bytes:
    triple = ARM_TRIPLE if abi == "arm64-v8a" else X64_TRIPLE
    return zip_bytes([("toolchain.json", toolchain_json(abi, triple))]
                     + probe_members(triple, machine, extra))


def package_members(abi: str = "arm64-v8a", machine: int = ARM64,
                    data_zip: bytes | None = None, **manifest) -> list[tuple[str, bytes]]:
    """A package tar whose checksum inventory matches its data ZIP."""
    zip_name = f"assets/qfli_toolchain/{abi}.zip"
    payload = probe_data_zip(abi, machine) if data_zip is None else data_zip
    digest = hashlib.sha256(payload).hexdigest()
    return [
        (zip_name, payload),
        (f"manifests/build-{abi}.json", build_manifest(abi, **manifest)),
        (f"SHA256SUMS-{abi}", f"{digest}  {zip_name}\n".encode("ascii")),
    ]


def full_package(abi: str = "arm64-v8a", machine: int = ARM64) -> bytes:
    return tar_bytes(package_members(abi, machine))


class TemporaryPackage:
    """Write one archive to a temporary directory and clean it up."""

    def __init__(self, raw: bytes, name: str = "package.tar.gz"):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / name
        self.path.write_bytes(raw)

    def close(self) -> None:
        self.directory.cleanup()

    def run(self, *extra: str) -> tuple[int, str, str]:
        argv = ["inspect_android_link_inputs.py", "--abi", "arm64-v8a",
                "--archive", str(self.path), *extra]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = collector.main()
        return code, out.getvalue(), err.getvalue()


class TruncatedElfTest(unittest.TestCase):
    """A short member must become evidence, never an index error."""

    def test_four_byte_magic_is_an_evidence_error(self):
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.parse_elf(b"\x7fELF")
        self.assertIn("truncated ELF identification", str(caught.exception))

    def test_five_byte_magic_is_an_evidence_error(self):
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.parse_elf(b"\x7fELF\x02")
        self.assertIn("truncated ELF identification", str(caught.exception))

    def test_short_member_becomes_an_elf_unreadable_record(self):
        record = collector.describe({
            "member": "sysroot/usr/lib/x/libc.so", "layer": "data-zip",
            "archive": "assets/qfli_toolchain/arm64-v8a.zip", "data": b"\x7fELF"})
        self.assertEqual(record["status"], "present")
        self.assertEqual(record["format"], "elf-unreadable")
        self.assertEqual(record["role"], "unreadable-elf")
        self.assertFalse(record["expectation"]["satisfied"])
        self.assertEqual(record["bytes"], 4)
        self.assertEqual(record["sha256"], hashlib.sha256(b"\x7fELF").hexdigest())
        self.assertIn("truncated ELF identification", record["problem"])

    def test_relocatable_object_decodes_with_null_program_fields(self):
        record = collector.describe({
            "member": "sysroot/usr/lib/x/crtbegin_so.o", "layer": "data-zip",
            "archive": "a.zip", "data": elf(ARM64, 1)})
        self.assertEqual(record["format"], "elf")
        self.assertEqual(record["type"], "rel")
        self.assertEqual(record["machine"], "AArch64")
        self.assertEqual(record["role"], "link-time-object")
        self.assertTrue(record["expectation"]["satisfied"])
        self.assertIsNone(record["sixteenKibLoads"])
        self.assertEqual(record["loadSegments"], 0)
        self.assertEqual(record["loadAlignments"], [])


class ArtifactUnwrapTest(unittest.TestCase):
    """The Actions artifact layer must be bounded and unambiguous."""

    def test_single_archive_and_sidecar_round_trip(self):
        inner = tar_bytes([("LICENSE", b"license\n")])
        digest = hashlib.sha256(inner).hexdigest()
        raw = zip_bytes([
            ("qfli-native-android-arm64-v8a.tar.gz", inner),
            ("qfli-native-android-arm64-v8a.tar.gz.sha256",
             f"{digest}  qfli-native-android-arm64-v8a.tar.gz\n".encode("ascii")),
        ])
        data, shape = collector.unwrap_actions_artifact(raw)
        self.assertEqual(data, inner)
        self.assertEqual(shape["member"], "qfli-native-android-arm64-v8a.tar.gz")
        self.assertEqual(shape["declared"]["sha256"], digest)

    def test_two_inner_archives_are_rejected(self):
        raw = zip_bytes([("a.tar.gz", b"a"), ("b.tar.gz", b"b")])
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.unwrap_actions_artifact(raw)
        self.assertIn("expected exactly 1", str(caught.exception))

    def test_duplicate_member_names_are_rejected(self):
        raw = zip_bytes([("a.tar.gz", b"a"), ("a.tar.gz", b"b"),
                         ("a.tar.gz.sha256", b"x")])
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.unwrap_actions_artifact(raw)
        self.assertIn("duplicate member names", str(caught.exception))

    def test_sidecar_for_another_archive_is_rejected(self):
        inner = tar_bytes([("LICENSE", b"license\n")])
        digest = hashlib.sha256(inner).hexdigest()
        raw = zip_bytes([
            ("a.tar.gz", inner),
            ("b.tar.gz.sha256", f"{digest}  b.tar.gz\n".encode("ascii")),
        ])
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.unwrap_actions_artifact(raw)
        self.assertIn("checksum members for other archives", str(caught.exception))

    def test_oversized_sidecar_is_rejected(self):
        inner = tar_bytes([("LICENSE", b"license\n")])
        digest = hashlib.sha256(inner).hexdigest()
        raw = zip_bytes([
            ("a.tar.gz", inner),
            ("a.tar.gz.sha256", f"{digest}  a.tar.gz\n".encode("ascii")),
        ])
        with mock.patch.object(collector, "MAX_SIDECAR_BYTES", 8):
            with self.assertRaises(collector.EvidenceError) as caught:
                collector.unwrap_actions_artifact(raw)
        self.assertIn("over the", str(caught.exception))

    def test_member_count_over_the_cap_is_rejected(self):
        raw = zip_bytes([("a.tar.gz", b"a"),
                         ("a.tar.gz.sha256", b"x"), ("extra", b"y")])
        with mock.patch.object(collector, "MAX_ENTRIES", 2):
            with self.assertRaises(collector.EvidenceError) as caught:
                collector.unwrap_actions_artifact(raw)
        self.assertIn("entry cap", str(caught.exception))

    def test_directory_entries_count_towards_the_cap(self):
        # Directories were previously filtered before the cap check, so an
        # archive of empty directories could carry any number of entries past
        # the bound. The cap now counts the whole central directory.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as package:
            for index in range(6):
                package.writestr(f"dir{index}/", b"")
        raw = buffer.getvalue()
        with mock.patch.object(collector, "MAX_ENTRIES", 4):
            with self.assertRaises(collector.EvidenceError) as caught:
                collector.unwrap_actions_artifact(raw)
        message = str(caught.exception)
        self.assertIn("entry cap", message)
        self.assertIn("files and directories", message)

    def test_directory_entries_within_the_cap_do_not_hide_the_archive(self):
        # Directories may still be present; they must not be mistaken for the
        # inner archive, and the bounded failure must remain the identity rule.
        inner = tar_bytes([("LICENSE", b"license\n")])
        digest = hashlib.sha256(inner).hexdigest()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as package:
            package.writestr("nested/", b"")
            package.writestr("a.tar.gz", inner)
            package.writestr("a.tar.gz.sha256",
                             f"{digest}  a.tar.gz\n".encode("ascii"))
        data, shape = collector.unwrap_actions_artifact(buffer.getvalue())
        self.assertEqual(data, inner)
        self.assertEqual(shape["member"], "a.tar.gz")

    def test_duplicate_scan_is_linear_and_bounded(self):
        # Nine duplicate groups are enough to report; the scan stops there
        # instead of rescanning every name for every name.
        members = [("a.tar.gz", b"a"), ("a.tar.gz.sha256", b"x")]
        members.extend((f"dup{index}", b"y") for index in range(12))
        members.extend((f"dup{index}", b"z") for index in range(12))
        raw = zip_bytes(members)
        with mock.patch.object(collector, "MAX_ENTRIES", 1000):
            with self.assertRaises(collector.EvidenceError) as caught:
                collector.unwrap_actions_artifact(raw)
        message = str(caught.exception)
        self.assertIn("duplicate member names", message)
        named = message.split(":", 1)[1].count("dup")
        self.assertLessEqual(named, 8)

    def test_declared_content_over_the_cap_is_rejected(self):
        raw = zip_bytes([("a.tar.gz", b"a" * 100)])
        with mock.patch.object(collector, "MAX_ARCHIVE_BYTES", 8):
            with self.assertRaises(collector.EvidenceError) as caught:
                collector.unwrap_actions_artifact(raw)
        self.assertIn("cap", str(caught.exception))


class DataZipIdentityTest(unittest.TestCase):
    """Container identity fails; member-level duplication stays an observation."""

    def test_duplicate_target_container_path_is_ambiguous(self):
        data_zip = probe_data_zip()
        raw = tar_bytes([
            ("assets/qfli_toolchain/arm64-v8a.zip", data_zip),
            ("other/arm64-v8a.zip", data_zip),
            ("manifests/build-arm64-v8a.json", build_manifest()),
        ])
        package = TemporaryPackage(raw)
        self.addCleanup(package.close)
        with self.assertRaises(collector.EvidenceError) as caught:
            collector.collect("arm64-v8a", str(package.path), None)
        self.assertIn("ambiguous", str(caught.exception))

    def test_duplicate_probe_member_stays_a_deviation(self):
        extra = [(f"sysroot/usr/lib/{ARM_TRIPLE}/alt/libm.so",
                  b"INPUT ( libm.so )\n")]
        data_zip = probe_data_zip(extra=extra)
        package = TemporaryPackage(tar_bytes(package_members(data_zip=data_zip)))
        self.addCleanup(package.close)
        document = collector.collect("arm64-v8a", str(package.path), None)
        codes = {item["code"]: item["severity"] for item in document["findings"]}
        self.assertEqual(codes.get("probe-duplicate"), "deviation")
        occurrences = [member for member in document["members"]
                       if member["name"] == "libm.so" and member["status"] == "present"]
        self.assertEqual(len(occurrences), 2)


class InvocationTest(unittest.TestCase):
    """The claimed head SHA is recorded, never compared to sourceCommit."""

    def test_clean_package_reports_no_findings(self):
        package = TemporaryPackage(full_package())
        self.addCleanup(package.close)
        code, out, err = package.run()
        self.assertEqual(code, 0, err)
        document = json.loads(out)
        self.assertEqual(document["findings"], [])
        self.assertEqual(len(document["members"]), 7)
        self.assertTrue(all(member["status"] == "present"
                            for member in document["members"]))

    def test_claimed_head_sha_is_recorded_and_not_compared(self):
        package = TemporaryPackage(full_package())
        self.addCleanup(package.close)
        code, out, err = package.run(
            "--expected-run-id", "46815303681",
            "--expected-run-attempt", "3",
            "--expected-head-sha", CLAIMED_HEAD)
        self.assertEqual(code, 0, err)
        identity = json.loads(out)["identity"]
        self.assertEqual(identity["claimedHeadSha"], CLAIMED_HEAD)
        self.assertEqual(identity["sourceCommit"], SOURCE_COMMIT)
        self.assertIs(identity["headShaComparedToSourceCommit"], False)
        self.assertNotEqual(identity["claimedHeadSha"], identity["sourceCommit"])

    def test_run_id_mismatch_fails(self):
        package = TemporaryPackage(full_package())
        self.addCleanup(package.close)
        code, _, err = package.run("--expected-run-id", "46815303680")
        self.assertEqual(code, 1)
        self.assertIn("runId", err)

    def test_run_attempt_mismatch_fails(self):
        package = TemporaryPackage(full_package())
        self.addCleanup(package.close)
        code, _, err = package.run("--expected-run-attempt", "1")
        self.assertEqual(code, 1)
        self.assertIn("runAttempt", err)

    def partial_package(self) -> "TemporaryPackage":
        """A package whose data ZIP holds only the runtime probe."""
        data_zip = zip_bytes([
            ("toolchain.json", toolchain_json()),
            (f"sysroot/usr/lib/{ARM_TRIPLE}/libc++_shared.so", elf(ARM64, 3)),
        ])
        package = TemporaryPackage(tar_bytes(package_members(data_zip=data_zip)))
        self.addCleanup(package.close)
        return package

    def test_absent_probe_fails_by_default(self):
        package = self.partial_package()
        code, out, err = package.run()
        self.assertEqual(code, 3)
        document = json.loads(out)
        absent = [member["name"] for member in document["members"]
                  if member["status"] == "absent"]
        self.assertEqual(len(document["members"]), 7)
        self.assertEqual(len(absent), 6)
        self.assertEqual(sorted(absent),
                         sorted(name for name in collector.PROBES
                                if name not in collector.RUNTIME_PROBES))

        # The code and severity live in the JSON document; stderr carries the
        # human diagnostic only. Assert both surfaces as they actually are.
        absent_findings = [item for item in document["findings"]
                           if item["code"] == "probe-absent"]
        self.assertEqual(len(absent_findings), 6)
        for item in absent_findings:
            self.assertEqual(item["severity"], "absent")
        for probe in absent:
            message = (f"{probe}: no occurrence for arm64-v8a in the package "
                       f"or its data ZIP")
            self.assertIn(f"failure: {message}", err)
            self.assertIn(message, [item["message"] for item in absent_findings])
        self.assertEqual(sum(line.startswith("failure: ")
                             for line in err.splitlines()), 6)

    def test_allow_absent_probe_reports_zero(self):
        package = self.partial_package()
        code, out, err = package.run("--allow-absent-probe")
        self.assertEqual(code, 0, err)
        self.assertIn("deviation:", err)
        self.assertEqual(sum(member["status"] == "absent"
                             for member in json.loads(out)["members"]), 6)

    def test_wrong_machine_is_a_deviation_not_a_failure(self):
        package = TemporaryPackage(full_package(machine=X86_64))
        self.addCleanup(package.close)
        code, out, err = package.run()
        self.assertEqual(code, 0, err)
        codes = {item["code"] for item in json.loads(out)["findings"]}
        self.assertIn("abi-mismatch", codes)


if __name__ == "__main__":
    unittest.main()
