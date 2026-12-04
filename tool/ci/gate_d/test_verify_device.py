"""Hosted regressions for Gate D app evidence readback and verification."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

import verify_device as verify


CHALLENGE = "0123456789abcdef" * 2
SHA = "a" * 40
NATIVES = "/data/app/fixture/lib/x86_64"
FILES = f"/data/user/0/{verify.PACKAGE}/files/"
ROOT_PID = 4242
DEVICE = {"api": 29, "pageSize": 4096, "uid": 10234, "pid": 4240,
          "abi": "x86_64", "packageName": verify.PACKAGE, "nativeLibraryDir": NATIVES}
SOURCE = {"repository": verify.REPOSITORY, "sha": SHA}
PRODUCER = {"runId": "42", "attempt": 1, "jobId": "3000"}


def encoded(value: object) -> bytes:
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


def identity(raw: bytes) -> dict:
    return {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def case_record(variant: str = "baseline", language: str = "c", *, skipped=False) -> dict:
    case_id = variant + "-" + language
    base = f"gate-d/{CHALLENGE}/{case_id}/"
    case = {"id": case_id, "variant": variant, "language": language,
            "status": "inconclusive", "exitCode": -1 if skipped else 3,
            "traceComplete": False, "observedOutput": "", "errors": [],
            "expectedOutput": ("GATE_D_CPP_OK" if language == "cpp" else "GATE_D_C_OK")
            + " uid=10234 pagesize=4096\n"}
    for field, name in (("request", "request.json"), ("stdout", "driver.jsonl"),
                        ("stderr", "driver.stderr"), ("trace", "trace.json")):
        case[field] = "" if skipped else base + name
    if not skipped:
        driver = "libqfli_toolchain.so" if variant == "baseline" else "libqfli_gate_d_mapped.so"
        case["command"] = [NATIVES + "/libqfli_gate_d_trace.so", "--driver", NATIVES + "/" + driver,
                           "--request", FILES + case["request"], "--trace", FILES + case["trace"],
                           "--stdout", FILES + case["stdout"], "--stderr", FILES + case["stderr"],
                           "--timeout-ms", "120000"]
    return case


def request_record(profile_hash: str = "b" * 64) -> dict:
    return {"protocol": "qfli-toolchain/1", "sessionId": CHALLENGE, "action": "run",
            "language": "c", "assetsRoot": FILES + f"gate-d/{CHALLENGE}/baseline-c/assets",
            "lease": {"packageName": verify.PACKAGE, "longVersionCode": "1",
                      "abi": "x86_64", "manifestSha256": profile_hash}}


def driver_jsonl(request: dict, text: str) -> bytes:
    # Production accepted frames echo only the lease, with no action/language.
    common = {"protocol": "qfli-toolchain/1", "sessionId": CHALLENGE}
    return b"".join(encoded({**common, **event}) for event in (
        {"seq": 1, "event": "accepted", "lease": request["lease"]},
        {"seq": 2, "event": "stdout", "text": text},
        {"seq": 3, "event": "done", "exitCode": 0, "outputTruncated": False},
    ))


def trace_record(*, variant="baseline", denied=False, events=()) -> dict:
    reason = "dlopen-load-events-unavailable"
    return {"schema": "gate-d-load-trace/1", "diagnosticOnly": True, "variant": variant,
            "process": {"pid": ROOT_PID, "uid": -1 if denied else DEVICE["uid"],
                        "api": 29, "pageSize": 0 if denied else 4096},
            "events": [{"seq": index, "observed": True, **event}
                       for index, event in enumerate(events)],
            "coverage": {"exec": not denied, "load": False, "descendants": not denied,
                         "reads": not denied, "mechanism": "ptrace-syscall",
                         "loadScope": "all-file-backed-mappings"},
            "complete": False, "incompleteReason": reason,
            "reasons": [reason] + (["ptrace-traceme-unavailable:errno=1"] if denied else [])}


class CommandTests(unittest.TestCase):
    def test_accepts_exact_thirteen_argument_baseline_and_mapped_commands(self):
        for variant in ("baseline", "mapped"):
            with self.subTest(variant=variant):
                case = case_record(variant)
                self.assertEqual(verify.verify_command(case, NATIVES, variant), case["command"])

    def test_rejects_old_nine_and_ten_argument_commands(self):
        for length in (9, 10):
            with self.subTest(length=length):
                case = case_record()
                case["command"] = case["command"][:length]
                with self.assertRaises(verify.VerifyError):
                    verify.verify_command(case, NATIVES, "baseline")

    def test_rejects_stderr_from_another_case_or_app_files_root(self):
        replacements = [FILES + f"gate-d/{CHALLENGE}/mapped-c/driver.stderr",
                        "/data/user/0/another.package/files/" + case_record()["stderr"]]
        for replacement in replacements:
            with self.subTest(stderr=replacement):
                case = case_record()
                case["command"][10] = replacement
                with self.assertRaises(verify.VerifyError):
                    verify.verify_command(case, NATIVES, "baseline")


class DriverEventsTests(unittest.TestCase):
    def test_accepts_production_lease_only_accepted_then_stdout_and_done(self):
        request = request_record()
        output = "GATE_D_C_OK uid=10234 pagesize=4096\n"
        self.assertEqual(verify.verify_driver_events(driver_jsonl(request, output),
                         CHALLENGE, request, "probe"), (output, 0))

    def test_rejects_wrong_echoed_lease_and_truncated_terminal(self):
        request = request_record()
        changed = copy.deepcopy(request)
        changed["lease"]["longVersionCode"] = "2"
        for raw in (driver_jsonl(changed, "ok\n"), driver_jsonl(request, "ok\n")[:-1]):
            with self.subTest(raw=raw):
                with self.assertRaises(verify.VerifyError):
                    verify.verify_driver_events(raw, CHALLENGE, request, "probe")


class TraceTests(unittest.TestCase):
    def verify(self, trace: dict):
        return verify.verify_trace(trace, trace["variant"], DEVICE,
                                   case_record(trace["variant"]), set())

    def test_denied_empty_trace_remains_incomplete(self):
        self.assertEqual(self.verify(trace_record(denied=True)), (False, []))

    def test_root_126_without_driver_exec_is_observer_failure(self):
        trace = trace_record(denied=True, events=[
            {"pid": ROOT_PID, "kind": "exit", "code": 126, "signal": 0}])
        self.assertEqual(self.verify(trace), (False, []))

    def test_root_126_after_driver_exec_is_rejected(self):
        case = case_record()
        trace = trace_record(events=[
            {"pid": ROOT_PID, "kind": "exec", "path": case["command"][2],
             "argv": [case["command"][2], "--qfli-request", case["command"][4]]},
            {"pid": ROOT_PID, "kind": "exit", "code": 126, "signal": 0}])
        with self.assertRaisesRegex(verify.VerifyError, "driver did not exit successfully"):
            self.verify(trace)

    def test_rejects_forged_complete_or_load_coverage(self):
        for field in ("complete", "load"):
            with self.subTest(field=field):
                trace = trace_record(denied=True)
                if field == "complete":
                    trace[field] = True
                else:
                    trace["coverage"][field] = True
                with self.assertRaisesRegex(verify.VerifyError, "unsupported load coverage"):
                    self.verify(trace)

    def inherited_trace(self, *, executable="libqfli-ld.lld-.so", protection=1):
        linker = NATIVES + "/" + executable
        link_input = NATIVES + "/libqfli_link_stub_libc.so"
        return trace_record(variant="mapped", events=[
            {"pid": 5000, "kind": "exec", "path": linker, "argv": [linker]},
            {"pid": 5001, "kind": "process", "parentPid": 5000, "purpose": "fixture-descendant"},
            {"pid": 5001, "kind": "map", "file": link_input, "address": 65536,
             "length": 4096, "offset": 0, "protection": protection, "source": "stopped-fork-inheritance"},
            {"pid": 5001, "kind": "linker-read", "path": link_input,
             "bytes": 4096, "offset": 0, "access": "mmap"}])

    def test_inherited_linker_child_maps_and_reads_keep_linker_identity(self):
        self.assertEqual(self.verify(self.inherited_trace()), (False, []))

    def test_inherited_linker_identity_does_not_allow_executable_link_input(self):
        with self.assertRaisesRegex(verify.VerifyError, "Private link input mapped"):
            self.verify(self.inherited_trace(protection=5))

    def test_nonlinker_descendant_cannot_claim_linker_read(self):
        with self.assertRaisesRegex(verify.VerifyError, "actual LLD process"):
            self.verify(self.inherited_trace(executable="libqfli_clang.so"))


class PersistedEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gate-d-verify-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fixture(self):
        # These synthetic bytes exercise binding/readback, never ELF or runtime acceptance.
        members = {}
        profiles = {}
        driver_rows = []
        link_names = ("crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so", "libdl.so")
        for abi in verify.ABIS:
            rows = {}
            for name in verify.ORIGINALS + verify.LINKS + tuple(verify.DRIVERS):
                raw = f"synthetic native fixture: {abi}/{name}\n".encode()
                members[f"lib/{abi}/{name}"] = raw
                rows[name] = {"abi": abi, "file": name, "role": verify.DRIVERS.get(name, "original-input"),
                              **identity(raw)}
                if name in verify.DRIVERS:
                    driver_rows.append(rows[name])
            resource_path = f"assets/qfli_toolchain/{abi}.zip"
            members[resource_path] = f"synthetic resource fixture: {abi}\n".encode()
            triple = "x86_64-linux-android" if abi == "x86_64" else "aarch64-linux-android"
            links = [{**rows[name], "path": f"sysroot/usr/lib/{triple}/21/{original}"}
                     for name, original in zip(verify.LINKS, link_names)]
            profile = {"schema": "gate-d-input-profile/1", "diagnosticOnly": True, "abi": abi,
                       "source": SOURCE, "producer": PRODUCER,
                       "nativeFiles": [rows[name] for name in verify.ORIGINALS], "linkInputs": links,
                       "resourceZip": {"path": resource_path, **identity(members[resource_path])}}
            profiles[abi] = profile
            members[f"assets/gate-d/input-profiles/{abi}.json"] = encoded(profile)
        driver_profile = {"schema": "gate-d-driver-profile/1", "diagnosticOnly": True,
                          "source": SOURCE, "producer": PRODUCER, "files": driver_rows}
        members["assets/gate-d/driver-profile.json"] = encoded(driver_profile)
        apk = self.root / "fixture.apk"
        with zipfile.ZipFile(apk, "w") as archive:
            for name, raw in members.items():
                archive.writestr(name, raw)
        receipt = {"schema": "gate-d-device-receipt/1", "diagnosticOnly": True,
                   "nextUidVerified": False, "productionEligible": False, "status": "inconclusive",
                   "profile": "D1", "challenge": CHALLENGE, "source": SOURCE,
                   "producer": {**PRODUCER, "jobId": "4000"}, "device": DEVICE,
                   "checks": {name: False for name in ("deviceProfile", "installedBytes",
                              "resourceBytes", "driverBytes", "probes", "tracing")},
                   "installedFiles": [], "cases": [], "evidence": [], "errors": []}
        for field, asset in (("inputProfile", "gate-d/input-profiles/x86_64.json"),
                             ("driverProfile", "gate-d/driver-profile.json")):
            receipt[field] = {"asset": asset, "source": SOURCE, "producer": PRODUCER,
                              **identity(members["assets/" + asset])}
        x64 = profiles["x86_64"]
        for row in x64["nativeFiles"] + x64["linkInputs"] + [
                row for row in driver_rows if row["abi"] == "x86_64"]:
            receipt["installedFiles"].append({**row, "path": NATIVES + "/" + row["file"],
                "origin": "driver-profile" if row["file"] in verify.DRIVERS else "input-profile"})
        case = case_record()
        request = request_record(receipt["inputProfile"]["sha256"])
        trace = trace_record(denied=True, events=[
            {"pid": ROOT_PID, "kind": "exit", "code": 126, "signal": 0}])
        payloads = {case["request"]: encoded(request), case["trace"]: encoded(trace),
                    case["stdout"]: b"", case["stderr"]: b""}
        receipt["cases"] = [case, case_record(language="cpp", skipped=True),
                            case_record("mapped", skipped=True), case_record("mapped", "cpp", skipped=True)]
        receipt["evidence"] = [{"path": path, **identity(raw)} for path, raw in payloads.items()]
        payloads["gate-d-device.json"] = encoded(receipt)
        return apk, receipt, payloads

    def test_missing_result_bundle_retains_checkpoint_case_evidence_and_log(self):
        logs = (("empty", b""),
                ("nonempty", b"INSTRUMENTATION_STATUS: stream=diagnostic interrupted before RESULT\n"))
        for name, raw_log in logs:
            with self.subTest(log=name):
                self.assert_checkpoint_readback(raw_log, name)

    def assert_checkpoint_readback(self, raw_log: bytes, name: str):
        apk, receipt, payloads = self.fixture()
        evidence = self.root / ("evidence-" + name)
        evidence.mkdir()
        log = evidence / "instrumentation.log"
        log.write_bytes(raw_log)
        readbacks = []

        def adb_readback(adb, serial, relative, destination, maximum, label, timeout_seconds=45):
            self.assertEqual((adb, serial), ("fixture-adb", "emulator-5554"))
            self.assertIn(relative, payloads)
            raw = payloads[relative]
            self.assertLessEqual(len(raw), maximum)
            with destination.open("xb") as output:
                output.write(raw)
            readbacks.append(relative)
            return identity(raw)

        argv = ["verify_device.py", "--apk", str(apk), "--evidence-dir", str(evidence),
                "--profile", "D1", "--challenge", CHALLENGE, "--source-sha", SHA,
                "--run-id", "42", "--run-attempt", "1", "--job-id", "4000",
                "--device-api", "29", "--instrumentation-exit", "124",
                "--instrumentation-log", str(log), "--adb", "fixture-adb",
                "--serial", "emulator-5554", "--package", verify.PACKAGE]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(verify, "run_as_cat", side_effect=adb_readback), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = verify.main()
        self.assertEqual(code, 1)
        self.assertCountEqual(readbacks, payloads)
        for row in receipt["evidence"]:
            relative = row["path"]
            saved = evidence / "app-evidence" / relative.removeprefix(f"gate-d/{CHALLENGE}/")
            self.assertEqual(saved.read_bytes(), payloads[relative])
        summary = json.loads((evidence / "result.json").read_text())
        self.assertEqual(summary["status"], "inconclusive")
        self.assertIsNone(summary["instrumentationResult"])
        self.assertEqual(summary["instrumentationLog"], identity(raw_log))
        self.assertEqual(summary["receipt"], receipt)
        self.assertTrue(any("RESULT bundle is missing" in item for item in summary["findings"]))
        self.assertFalse(summary["productionEligible"])
        self.assertFalse(summary["nextUidVerified"])
        self.assertEqual(log.read_bytes(), raw_log)
        self.assertEqual((evidence / "readback/instrumentation.log").read_bytes(), raw_log)


if __name__ == "__main__":
    unittest.main()
