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


LINKER = "/apex/com.android.runtime/bin/linker64"
LINKER_BIAS = 0x70000000
HELPER_PID = 4250
CLANG_PID = 5000
LLD_PID = 5001


def map_event(pid, path, *, source="mmap-syscall-exit", protection=5,
              address=0x60000000, offset=0, length=4096):
    return {"pid": pid, "kind": "map", "file": path, "address": address,
            "length": length, "offset": offset, "protection": protection, "source": source}


def linker_map(pid, reason):
    source = {"initial-root": "stopped-initial-root", "newborn": "stopped-fork-inheritance",
              "exec": "stopped-exec"}[reason]
    return map_event(pid, LINKER, source=source, address=LINKER_BIAS, length=0x10000)


def loader_arm(pid, reason):
    return {"pid": pid, "kind": "loader-arm", "reason": reason, "dr7": 5,
            "linker": {"path": LINKER, "loadBias": LINKER_BIAS, "size": 1024 * 1024,
                       "inode": 12345, "deviceMajor": 7, "deviceMinor": 1,
                       "buildId": "a1" * 20, "sha256": "c" * 64},
            "slots": [{"slot": slot, "entrypoint": name, "address": LINKER_BIAS + (slot + 1) * 4096}
                      for slot, name in enumerate(verify.LOADER_ENTRYPOINTS)]}


def extinfo_record(*, pointer=0, flags=None, fd=None, path=None, offset=None):
    return {"pointer": pointer, "isNull": pointer == 0, "flags": flags, "flagsReadError": None,
            "libraryFd": fd, "libraryFdReadError": None, "libraryFdPath": path,
            "libraryFdDeviceMajor": 7 if fd is not None else None,
            "libraryFdDeviceMinor": 1 if fd is not None else None,
            "libraryFdInode": 45678 if fd is not None else None, "libraryFdIdentityError": None,
            "libraryFdOffset": offset, "libraryFdOffsetReadError": None}


def load_request(pid=HELPER_PID, name=b"libc.so", *, android=False, extinfo=None):
    slot = 1 if android else 0
    return {"pid": pid, "kind": "load-request", "entrypoint": verify.LOADER_ENTRYPOINTS[slot],
            "pc": LINKER_BIAS + (slot + 1) * 4096,
            "filename": {"pointer": 0 if name is None else 0x12340000, "isNull": name is None,
                         "terminated": name is not None, "bytesHex": "" if name is None else name.hex(),
                         "readError": None}, "flags": 2, "caller": 0x12341000, "callerReadError": None,
            "extinfo": (extinfo_record() if extinfo is None else extinfo) if android else None}


def trace_record(*, variant="baseline", denied=False, events=(), complete=False) -> dict:
    reasons = [] if complete else ["loader-entry-coverage-incomplete"]
    return {"schema": "gate-d-load-trace/2", "diagnosticOnly": True, "variant": variant,
            "process": {"pid": ROOT_PID, "uid": -1 if denied else DEVICE["uid"],
                        "api": 29, "pageSize": 0 if denied else 4096},
            "events": [{"seq": index, "observed": True, **event}
                       for index, event in enumerate(events)],
            "coverage": {"exec": not denied, "load": not denied, "descendants": not denied,
                         "reads": not denied, "mechanism": verify.TRACE_MECHANISM,
                         "loadScope": verify.TRACE_LOAD_SCOPE},
            "complete": complete, "incompleteReason": None if complete else reasons[0], "reasons": reasons}


def complete_trace(variant="baseline", language="c"):
    case = case_record(variant, language)
    assets = FILES + f"gate-d/{CHALLENGE}/{variant}-{language}/assets/"
    paths = ({NATIVES + "/" + name for name in verify.LINKS} if variant == "mapped" else
             {assets + "sysroot/usr/lib/x86_64-linux-android/21/" + name for name in
              ("crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so", "libdl.so")})
    consumed = (NATIVES + "/libqfli_link_stub_libc.so" if variant == "mapped" else
                assets + "sysroot/usr/lib/x86_64-linux-android/21/libc.so")
    events = [linker_map(ROOT_PID, "initial-root"), loader_arm(ROOT_PID, "initial-root"),
              {"pid": HELPER_PID, "kind": "process", "parentPid": ROOT_PID, "purpose": "diagnostic-resolution"},
              linker_map(HELPER_PID, "newborn"), loader_arm(HELPER_PID, "newborn")]
    for library in sorted(verify.RUNTIME_LIBRARIES):
        path = NATIVES + "/" + library if library == "libc++_shared.so" else "/system/lib64/" + library
        request_name = path.encode() if library == "libc++_shared.so" else library.encode()
        events.extend([load_request(name=request_name), map_event(HELPER_PID, path)])
    events.extend([{"pid": HELPER_PID, "kind": "exit", "code": 0, "signal": 0},
                   {"pid": ROOT_PID, "kind": "exec", "path": case["command"][2],
                    "argv": [case["command"][2], "--qfli-request", case["command"][4]]},
                   linker_map(ROOT_PID, "exec"), loader_arm(ROOT_PID, "exec")])
    for pid, parent, executable in ((CLANG_PID, ROOT_PID, "libqfli_clang.so"),
                                    (LLD_PID, CLANG_PID, "libqfli-ld.lld-.so")):
        events.extend([{"pid": pid, "kind": "process", "parentPid": parent, "purpose": "fixture-descendant"},
                       linker_map(pid, "newborn"), loader_arm(pid, "newborn"),
                       {"pid": pid, "kind": "exec", "path": NATIVES + "/" + executable,
                        "argv": [NATIVES + "/" + executable]},
                       linker_map(pid, "exec"), loader_arm(pid, "exec")])
    events.extend([map_event(LLD_PID, consumed, protection=1),
                   {"pid": LLD_PID, "kind": "linker-read", "path": consumed,
                    "bytes": 64, "offset": 0, "access": "pread"}])
    events.extend({"pid": pid, "kind": "exit", "code": 0, "signal": 0}
                  for pid in (LLD_PID, CLANG_PID, ROOT_PID))
    return trace_record(variant=variant, events=events, complete=True), paths


def resequence(trace):
    for index, event in enumerate(trace["events"]):
        event["seq"] = index
        event["observed"] = True
    return trace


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
    def verify(self, trace, expected_paths=None, *, observation=None):
        return verify.verify_trace(trace, trace["variant"], DEVICE, case_record(trace["variant"]),
                                   set() if expected_paths is None else expected_paths, observation=observation)

    def test_complete_trace_requires_real_events_and_records_actual_subset(self):
        for variant in ("baseline", "mapped"):
            with self.subTest(variant=variant):
                trace, paths = complete_trace(variant)
                observation = {}
                self.assertEqual(self.verify(trace, paths, observation=observation), (True, []))
                self.assertEqual(len(observation["observedLinkInputs"]), 1)
                self.assertEqual(len(paths), 5)  # In particular the probe does not consume libdl.
                self.assertCountEqual(observation["observedLibraryNames"], verify.RUNTIME_LIBRARIES)

    def test_denied_empty_trace_remains_incomplete(self):
        self.assertEqual(self.verify(trace_record(denied=True)), (False, []))

    def test_root_126_without_driver_exec_is_observer_failure(self):
        trace = trace_record(denied=True, events=[
            {"pid": ROOT_PID, "kind": "exit", "code": 126, "signal": 0}])
        self.assertEqual(self.verify(trace), (False, []))

    def test_root_126_after_driver_exec_is_preserved_failure(self):
        trace, paths = complete_trace()
        trace["events"][-1]["code"] = 126
        with self.assertRaisesRegex(verify.TraceVerificationError, "driver did not exit successfully") as caught:
            self.verify(trace, paths)
        self.assertTrue(caught.exception.unsafe)

    def test_positive_coverage_flags_without_arm_or_events_never_pass(self):
        trace = trace_record(complete=True)
        self.assertEqual(self.verify(trace), (False, []))
        trace["process"]["uid"] = -1
        with self.assertRaisesRegex(verify.VerifyError, "unobserved process identity"):
            self.verify(trace)

    def test_v1_cannot_be_relabeled_as_complete_v2_evidence(self):
        trace, paths = complete_trace()
        trace["schema"] = "gate-d-load-trace/1"
        with self.assertRaisesRegex(verify.VerifyError, "schema/variant"):
            self.verify(trace, paths)

    def test_loader_arm_rejects_forged_slots_dr7_and_identity(self):
        changes = [("dr7", lambda arm: arm.update(dr7=4)),
                   ("bool-dr7", lambda arm: arm.update(dr7=True)),
                   ("slot", lambda arm: arm["slots"][0].update(slot=1)),
                   ("entrypoint", lambda arm: arm["slots"][0].update(entrypoint="dlopen")),
                   ("pc", lambda arm: arm["slots"][0].update(address=1)),
                   ("duplicate", lambda arm: arm["slots"][1].update(address=arm["slots"][0]["address"])),
                   ("sha", lambda arm: arm["linker"].update(sha256="c" * 63)),
                   ("build-id", lambda arm: arm["linker"].update(buildId="aaZ1")),
                   ("odd-build-id", lambda arm: arm["linker"].update(buildId="abc")),
                   ("inode", lambda arm: arm["linker"].update(inode=0)),
                   ("size", lambda arm: arm["linker"].update(size=64 * 1024 * 1024 + 1)),
                   ("path", lambda arm: arm["linker"].update(path="/data/local/tmp/not-linker"))]
        for name, mutate in changes:
            with self.subTest(field=name):
                trace, paths = complete_trace()
                mutate(next(item for item in trace["events"] if item["kind"] == "loader-arm"))
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)

    def test_linker_identity_and_symbol_offsets_are_stable_across_arms(self):
        for key, value in (("sha256", "d" * 64), ("buildId", "d1" * 20), ("inode", 8888)):
            with self.subTest(key=key):
                trace, paths = complete_trace()
                arms = [item for item in trace["events"] if item["kind"] == "loader-arm"]
                arms[-1]["linker"][key] = value
                with self.assertRaisesRegex(verify.VerifyError, "identity changed"):
                    self.verify(trace, paths)
        trace, paths = complete_trace()
        [item for item in trace["events"] if item["kind"] == "loader-arm"][-1]["slots"][0]["address"] += 8
        with self.assertRaisesRegex(verify.VerifyError, "offsets changed"):
            self.verify(trace, paths)

    def test_loader_address_requires_observed_executable_map_and_base(self):
        for field, value in (("protection", 1), ("offset", 4096), ("file", "/system/bin/other")):
            with self.subTest(field=field):
                trace, paths = complete_trace()
                trace["events"][0][field] = value
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)

    def test_platform_linker_path_grammar_includes_only_frozen_roots(self):
        for path in ("/system/bin/linker64", LINKER, "/apex/com.android.runtime@12345/bin/linker64"):
            trace, paths = complete_trace()
            for event in trace["events"]:
                if event["kind"] == "loader-arm":
                    event["linker"]["path"] = path
                elif event["kind"] == "map" and event["file"] == LINKER:
                    event["file"] = path
            self.assertEqual(self.verify(trace, paths), (True, []))
        for path in ("/data/app/example/linker64", "/tmp/linker64", "/system/bin/../bin/linker64",
                     "/apex/com.android.runtime@/bin/linker64", "/apex/com.android.runtime@1.2/bin/linker64",
                     "/apex/com.android.runtime/123/bin/linker64", "/apex/com.android.runtime@１２/bin/linker64",
                     "/apex/com.android.runtime@123/bin/linker64/extra"):
            with self.subTest(path=path):
                trace, paths = complete_trace()
                for event in trace["events"]:
                    if event["kind"] == "loader-arm":
                        event["linker"]["path"] = path
                    elif event["kind"] == "map" and event["file"] == LINKER:
                        event["file"] = path
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)

    def test_loader_virtual_offset_is_not_bounded_by_file_size(self):
        trace, paths = complete_trace()
        virtual_shift = 2 * 1024 * 1024
        for event in trace["events"]:
            if event["kind"] == "loader-arm":
                for slot in event["slots"]:
                    slot["address"] += virtual_shift
            elif event["kind"] == "load-request":
                event["pc"] += virtual_shift
        maps = []
        for event in trace["events"]:
            maps.append(event)
            if event["kind"] == "map" and event["file"] == LINKER:
                code_map = copy.deepcopy(event)
                code_map.update(address=event["address"] + virtual_shift, offset=4096)
                maps.append(code_map)
        trace["events"] = maps
        self.assertEqual(self.verify(resequence(trace), paths), (True, []))

    def test_load_request_requires_exact_armed_pc_slot_and_live_pid(self):
        changes = [("pc", 17), ("entrypoint", "__loader_android_dlopen_ext"), ("pid", 9999)]
        for field, value in changes:
            with self.subTest(field=field):
                trace, paths = complete_trace()
                request = next(item for item in trace["events"] if item["kind"] == "load-request")
                request[field] = value
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)

    def test_exec_requires_rearm_and_rejects_replayed_initial_arm(self):
        for mode in ("missing", "replay"):
            with self.subTest(mode=mode):
                trace, paths = complete_trace()
                arm = next(item for item in trace["events"] if item["kind"] == "loader-arm" and item["reason"] == "exec")
                if mode == "missing":
                    trace["events"].remove(arm)
                    self.assertEqual(self.verify(resequence(trace), paths), (False, []))
                else:
                    arm["reason"] = "initial-root"
                    with self.assertRaisesRegex(verify.VerifyError, "lifecycle/reason"):
                        self.verify(trace, paths)

    def test_newborn_must_be_registered_armed_and_parent_live(self):
        for mode in ("unknown-parent", "duplicate", "wrong-arm", "after-exit"):
            with self.subTest(mode=mode):
                trace, paths = complete_trace()
                process = next(item for item in trace["events"] if item["kind"] == "process")
                if mode == "unknown-parent":
                    process["parentPid"] = 99999
                elif mode == "duplicate":
                    trace["events"].insert(3, copy.deepcopy(process))
                    resequence(trace)
                elif mode == "wrong-arm":
                    next(item for item in trace["events"] if item["kind"] == "loader-arm" and
                         item["pid"] == HELPER_PID)["reason"] = "exec"
                else:
                    trace["events"].append(load_request(pid=HELPER_PID))
                    resequence(trace)
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)

    def test_missing_helper_requests_maps_link_reads_or_exits_are_incomplete(self):
        predicates = [lambda event: event["kind"] == "load-request",
                      lambda event: event["kind"] == "map" and event["file"].endswith("/liblog.so"),
                      lambda event: event["kind"] == "linker-read",
                      lambda event: event["kind"] == "exit" and event["pid"] == LLD_PID]
        for omit in predicates:
            trace, paths = complete_trace()
            trace["events"] = [item for item in trace["events"] if not omit(item)]
            self.assertEqual(self.verify(resequence(trace), paths), (False, []))

    def test_runtime_closure_requires_rx_not_execute_only_or_writable(self):
        for protection in (1, 4, 7):
            with self.subTest(protection=protection):
                trace, paths = complete_trace()
                next(item for item in trace["events"] if item["kind"] == "map" and
                     item["file"].endswith("/liblog.so"))["protection"] = protection
                self.assertEqual(self.verify(trace, paths), (False, []))

    def test_original_crt_operands_in_lld_argv_are_data_not_exec_targets(self):
        trace, paths = complete_trace()
        event = next(item for item in trace["events"] if item["kind"] == "exec" and item["pid"] == LLD_PID)
        event["argv"].extend(sorted(paths))
        self.assertEqual(self.verify(trace, paths), (True, []))
        event["argv"].append(NATIVES + "/libqfli_link_crtbegin.so")
        with self.assertRaises(verify.TraceVerificationError) as caught:
            self.verify(trace, paths)
        self.assertTrue(caught.exception.unsafe)

    def test_private_map_requires_matching_same_pid_path_and_overlap_read(self):
        for field, value in (("path", "/unrelated/file"), ("offset", 8192)):
            with self.subTest(field=field):
                trace, paths = complete_trace("mapped")
                event = next(item for item in trace["events"] if item["kind"] == "linker-read")
                event[field] = value
                self.assertEqual(self.verify(trace, paths), (False, []))

    def inherited_trace(self, *, executable="libqfli-ld.lld-.so", protection=1):
        trace, paths = complete_trace("mapped")
        events = trace["events"]
        read_index = next(index for index, item in enumerate(events) if item["kind"] == "linker-read")
        private_map = events.pop(read_index - 1)
        read_index -= 1
        read = events.pop(read_index)
        if executable != "libqfli-ld.lld-.so":
            event = next(item for item in events if item["kind"] == "exec" and item["pid"] == LLD_PID)
            event["path"] = NATIVES + "/" + executable
            event["argv"] = [event["path"]]
        private_map.update(pid=5100, protection=protection, source="stopped-fork-inheritance")
        read["pid"] = 5100
        additions = [{"pid": 5100, "kind": "process", "parentPid": LLD_PID, "purpose": "fixture-descendant"},
                     linker_map(5100, "newborn"), private_map, loader_arm(5100, "newborn"), read,
                     {"pid": 5100, "kind": "exit", "code": 0, "signal": 0}]
        events[read_index:read_index] = additions
        return resequence(trace), paths

    def test_inherited_linker_child_maps_and_reads_keep_linker_identity(self):
        self.assertEqual(self.verify(*self.inherited_trace()), (True, []))

    def test_inherited_linker_identity_does_not_allow_executable_link_input(self):
        with self.assertRaisesRegex(verify.VerifyError, "Private link input mapped"):
            self.verify(*self.inherited_trace(protection=5))

    def test_nonlinker_descendant_cannot_claim_linker_read(self):
        with self.assertRaisesRegex(verify.VerifyError, "actual LLD process"):
            self.verify(*self.inherited_trace(executable="libqfli_clang.so"))

    def test_any_private_alias_runtime_request_is_unsafe_even_for_lld(self):
        aliases = [name.encode() for name in verify.LINKS] + [b"crtbegin_so.o", b"crtend_so.o",
                  b"/tmp/sysroot/usr/lib/x86_64-linux-android/21/libc.so",
                  b"/tmp/sysroot/usr/lib/x86_64-linux-android/21/libm.so",
                  b"/tmp/sysroot/usr/lib/x86_64-linux-android/21/libdl.so"]
        for raw in aliases:
            with self.subTest(raw=raw):
                trace, paths = complete_trace("mapped")
                index = next(index for index, item in enumerate(trace["events"]) if item["kind"] == "linker-read")
                trace["events"].insert(index, load_request(pid=LLD_PID, name=raw))
                with self.assertRaises(verify.TraceVerificationError) as caught:
                    self.verify(resequence(trace), paths)
                self.assertTrue(caught.exception.unsafe)

    def test_null_filename_is_allowed_but_fd_target_still_forbidden(self):
        for raw_name in (None, b"innocent.so"):
            trace, paths = complete_trace("mapped")
            info = extinfo_record(pointer=1234, flags=0x30, fd=7,
                                  path=NATIVES + "/libqfli_link_crtbegin.so", offset=0)
            event = load_request(name=raw_name, android=True, extinfo=info)
            trace["events"].insert(5, event)
            with self.assertRaisesRegex(verify.TraceVerificationError, "Private link input") as caught:
                self.verify(resequence(trace), paths)
            self.assertTrue(caught.exception.unsafe)

    def test_safe_null_filename_and_unused_extinfo_fields(self):
        trace, paths = complete_trace()
        trace["events"].insert(5, load_request(name=None))
        trace["events"].insert(6, load_request(name=None, android=True))
        trace["events"].insert(7, load_request(name=b"absent.so", android=True,
                                               extinfo=extinfo_record(pointer=1234, flags=0)))
        self.assertEqual(self.verify(resequence(trace), paths), (True, []))

    def test_safe_observed_fd_and_offset_are_not_load_success(self):
        trace, paths = complete_trace()
        info = extinfo_record(pointer=1234, flags=0x30, fd=7, path="/system/lib64/libm.so", offset=0)
        trace["events"].insert(5, load_request(android=True, extinfo=info))
        trace["events"] = [item for item in trace["events"] if not
                           (item["kind"] == "map" and item["file"].endswith("/libm.so"))]
        self.assertEqual(self.verify(resequence(trace), paths), (False, []))

    def test_filename_byte_bounds_errors_and_partial_unsafe_are_retained(self):
        changes = [("odd-hex", {"bytesHex": "a"}), ("uppercase", {"bytesHex": "FF"}),
                   ("NUL", {"bytesHex": "610062"}), ("cap", {"bytesHex": "61" * 4097}),
                   ("null", {"pointer": 0, "isNull": True}),
                   ("unterminated-no-error", {"terminated": False})]
        for name, update in changes:
            with self.subTest(name=name):
                trace, paths = complete_trace()
                next(item for item in trace["events"] if item["kind"] == "load-request")["filename"].update(update)
                with self.assertRaises(verify.VerifyError):
                    self.verify(trace, paths)
        trace, paths = complete_trace()
        event = load_request(name=b"\xff/libqfli_link_stub_libdl.so")
        event["filename"].update(terminated=False, readError="loader-filename-read:errno=14")
        trace["events"].insert(5, event)
        with self.assertRaises(verify.TraceVerificationError) as caught:
            self.verify(resequence(trace), paths)
        self.assertTrue(caught.exception.unsafe)

    def test_observation_errors_prevent_green_without_discarding_raw_event(self):
        trace, paths = complete_trace()
        event = next(item for item in trace["events"] if item["kind"] == "load-request")
        original_hex = event["filename"]["bytesHex"]
        event["filename"].update(terminated=False, readError="loader-filename-read:errno=14")
        observation = {}
        self.assertEqual(self.verify(trace, paths, observation=observation), (False, []))
        self.assertTrue(any("filename.readError" in gap for gap in observation["gaps"]))
        self.assertEqual(event["filename"]["bytesHex"], original_hex)

    def test_extinfo_missing_fields_flags_and_error_relations_are_strict(self):
        changes = [lambda info: info.pop("libraryFdOffsetReadError"),
                   lambda info: info.update(flags=-1),
                   lambda info: info.update(flags=0, libraryFd=7),
                   lambda info: info.update(flags=0x10),
                   lambda info: info.update(flags=0x20),
                   lambda info: info.update(flags=0x10, libraryFd=7, libraryFdDeviceMajor=1),
                   lambda info: info.update(pointer=0, isNull=True, flags=1)]
        for mutate in changes:
            trace, paths = complete_trace()
            info = extinfo_record(pointer=1234, flags=0)
            mutate(info)
            trace["events"].insert(5, load_request(android=True, extinfo=info))
            with self.assertRaises(verify.VerifyError):
                self.verify(resequence(trace), paths)

    def test_offset_flag_is_independent_of_fd_flag(self):
        trace, paths = complete_trace()
        info = extinfo_record(pointer=1234, flags=0x20, offset=-7)
        trace["events"].insert(5, load_request(android=True, extinfo=info))
        self.assertEqual(self.verify(resequence(trace), paths), (True, []))
        info["libraryFdOffset"] = None
        info["libraryFdOffsetReadError"] = "loader-extinfo-library-fd-offset-read:errno=14"
        self.assertEqual(self.verify(trace, paths), (False, []))

    def test_fd_identity_error_does_not_hide_observed_forbidden_path(self):
        trace, paths = complete_trace()
        info = extinfo_record(pointer=1234, flags=0x10, fd=7,
                              path=NATIVES + "/libqfli_link_stub_libdl.so (deleted)")
        info.update(libraryFdDeviceMajor=None, libraryFdDeviceMinor=None, libraryFdInode=None,
                    libraryFdIdentityError="loader-extinfo-library-fd-stat:errno=2")
        trace["events"].insert(5, load_request(name=None, android=True, extinfo=info))
        with self.assertRaises(verify.TraceVerificationError) as caught:
            self.verify(resequence(trace), paths)
        self.assertTrue(caught.exception.unsafe)

    def test_partial_extinfo_read_gap_is_incomplete_not_fabricated_success(self):
        trace, paths = complete_trace()
        info = extinfo_record(pointer=1234)
        info["flagsReadError"] = "loader-extinfo-flags-read:errno=14"
        trace["events"].insert(5, load_request(android=True, extinfo=info))
        self.assertEqual(self.verify(resequence(trace), paths), (False, []))

    def test_loader_missing_and_noninteger_fields_fail_closed(self):
        for mutate in (lambda event: event.pop("callerReadError"),
                       lambda event: event.update(flags=True),
                       lambda event: event.update(pc=float(LINKER_BIAS + 4096)),
                       lambda event: event["filename"].update(pointer="1234"),
                       lambda event: event["filename"].update(readError="made-up-gap")):
            trace, paths = complete_trace()
            event = next(item for item in trace["events"] if item["kind"] == "load-request")
            mutate(event)
            with self.assertRaises(verify.VerifyError):
                self.verify(trace, paths)

    def test_load_request_after_exec_without_rearm_is_rejected(self):
        trace, paths = complete_trace()
        index = next(index for index, item in enumerate(trace["events"]) if item["kind"] == "exec")
        trace["events"].insert(index + 1, load_request(pid=ROOT_PID))
        with self.assertRaisesRegex(verify.VerifyError, "no live armed loader"):
            self.verify(resequence(trace), paths)

    def test_safe_non_utf8_filename_is_compared_as_bytes_not_replacement_text(self):
        trace, paths = complete_trace()
        trace["events"].insert(5, load_request(name=b"/tmp/\xff-user-library.so"))
        self.assertEqual(self.verify(resequence(trace), paths), (True, []))

    def test_map_unsafe_survives_later_malformed_event(self):
        trace, paths = complete_trace("mapped")
        event = next(item for item in trace["events"] if item["kind"] == "map" and
                     "libqfli_link_" in item["file"])
        event["protection"] = 5
        trace["events"].append({"kind": "map", "pid": ROOT_PID})
        with self.assertRaises(verify.TraceVerificationError) as caught:
            self.verify(resequence(trace), paths)
        self.assertTrue(any("mapped" in item for item in caught.exception.unsafe))

    def test_unsafe_survives_later_malformed_event_and_coverage(self):
        trace, paths = complete_trace("mapped")
        trace["events"].insert(5, load_request(name=b"libqfli_link_stub_libm.so"))
        trace["events"].append({"pid": ROOT_PID, "kind": "bogus"})
        resequence(trace)
        trace["events"][-1].pop("pid")
        trace["coverage"].pop("load")
        observation = {}
        with self.assertRaises(verify.TraceVerificationError) as caught:
            self.verify(trace, paths, observation=observation)
        self.assertTrue(caught.exception.unsafe)
        self.assertTrue(observation["unsafe"])
        self.assertTrue(observation["findings"])

    def test_full_filename_byte_cap_is_incomplete_and_raw_bytes_are_retained(self):
        trace, paths = complete_trace()
        event = load_request(name=b"x" * 4096)
        event["filename"].update(terminated=False, readError="loader-filename-unterminated")
        trace["events"].insert(5, event)
        self.assertEqual(self.verify(resequence(trace), paths), (False, []))
        self.assertEqual(len(bytes.fromhex(event["filename"]["bytesHex"])), 4096)

    def test_incomplete_reasons_and_completion_are_consistent(self):
        for reason in ("event-buffer-overflow", "trace-cleanup-incomplete", "shared-fd-concurrency-not-serialized",
                       "exec-thread-identity-change", "loader-debug-register-readback-mismatch"):
            trace, paths = complete_trace()
            trace.update(complete=False, reasons=[reason], incompleteReason=reason)
            self.assertEqual(self.verify(trace, paths), (False, []))
        for update in ({"incompleteReason": "gap"}, {"reasons": ["gap"]},
                       {"complete": False}, {"complete": 1}):
            trace, paths = complete_trace()
            trace.update(update)
            with self.assertRaises(verify.VerifyError):
                self.verify(trace, paths)

    def test_sequence_unknown_event_and_wrong_process_identity_fail_closed(self):
        for field, value in (("uid", 0), ("api", 35), ("pageSize", 16384)):
            trace, paths = complete_trace()
            trace["process"][field] = value
            with self.assertRaises(verify.TraceVerificationError) as caught:
                self.verify(trace, paths)
            self.assertTrue(caught.exception.unsafe)
        for event in ({"pid": ROOT_PID, "kind": "unknown"},
                      {"pid": ROOT_PID, "kind": "exit", "code": 0, "signal": 0}):
            trace, paths = complete_trace()
            trace["events"].append(event)
            with self.assertRaises(verify.VerifyError):
                self.verify(resequence(trace), paths)
        trace, paths = complete_trace()
        trace["events"][1]["seq"] = 99
        with self.assertRaisesRegex(verify.VerifyError, "contiguous"):
            self.verify(trace, paths)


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

    def invoke(self, apk, receipt, payloads, name, raw_log=b"", instrumentation_exit=124):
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
                "--device-api", "29", "--instrumentation-exit", str(instrumentation_exit),
                "--instrumentation-log", str(log), "--adb", "fixture-adb",
                "--serial", "emulator-5554", "--package", verify.PACKAGE]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(verify, "run_as_cat", side_effect=adb_readback), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = verify.main()
        return code, evidence, readbacks

    def assert_checkpoint_readback(self, raw_log: bytes, name: str):
        apk, receipt, payloads = self.fixture()
        code, evidence, readbacks = self.invoke(apk, receipt, payloads, name, raw_log)
        log = evidence / "instrumentation.log"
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

    def bind_receipt(self, receipt, payloads):
        receipt["evidence"] = [{"path": path, **identity(raw)} for path, raw in payloads.items()
                               if path != "gate-d-device.json"]
        payloads["gate-d-device.json"] = encoded(receipt)

    def passed_fixture(self):
        apk, receipt, _ = self.fixture()
        payloads = {}
        receipt["cases"] = []
        for variant in ("baseline", "mapped"):
            for language in ("c", "cpp"):
                case = case_record(variant, language)
                request = request_record(receipt["inputProfile"]["sha256"])
                request.update(language=language, assetsRoot=FILES +
                               f"gate-d/{CHALLENGE}/{case['id']}/assets")
                trace, _ = complete_trace(variant, language)
                case.update(status="passed", exitCode=0, traceComplete=True,
                            observedOutput=case["expectedOutput"])
                payloads.update({case["request"]: encoded(request), case["trace"]: encoded(trace),
                                 case["stdout"]: driver_jsonl(request, case["expectedOutput"]), case["stderr"]: b""})
                receipt["cases"].append(case)
        receipt.update(status="passed", checks={key: True for key in receipt["checks"]})
        self.bind_receipt(receipt, payloads)
        log = ("INSTRUMENTATION_RESULT: schema=gate-d-device-receipt/1\n"
               "INSTRUMENTATION_RESULT: status=passed\n"
               "INSTRUMENTATION_RESULT: receipt=files/gate-d-device.json\n"
               f"INSTRUMENTATION_RESULT: challenge={CHALLENGE}\nINSTRUMENTATION_CODE: -1\n").encode()
        return apk, receipt, payloads, log

    def test_complete_v2_entrypoint_requires_four_real_semantic_closures(self):
        # Synthetic profile bytes test verifier control flow, not actual ELF or device acceptance.
        apk, receipt, payloads, log = self.passed_fixture()
        code, evidence, readbacks = self.invoke(apk, receipt, payloads, "complete", log, 0)
        self.assertEqual(code, 0)
        self.assertCountEqual(readbacks, payloads)
        summary = json.loads((evidence / "result.json").read_text())
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["findings"], [])
        self.assertEqual(summary["receipt"], receipt)
        self.assertEqual(len(summary["traceObservations"]), 4)
        for observation in summary["traceObservations"].values():
            self.assertEqual(len(observation["observedLinkInputs"]), 1)
            self.assertFalse(observation["gaps"])
        self.assertFalse(summary["productionEligible"])
        self.assertFalse(summary["nextUidVerified"])

    def test_missing_loader_field_never_passes_a_positive_receipt(self):
        apk, receipt, payloads, log = self.passed_fixture()
        path = receipt["cases"][0]["trace"]
        trace = json.loads(payloads[path])
        next(event for event in trace["events"] if event["kind"] == "loader-arm").pop("linker")
        payloads[path] = encoded(trace)
        self.bind_receipt(receipt, payloads)
        code, evidence, readbacks = self.invoke(apk, receipt, payloads, "missing-arm-field", log, 0)
        self.assertEqual(code, 1)
        self.assertCountEqual(readbacks, payloads)
        summary = json.loads((evidence / "result.json").read_text())
        self.assertEqual(summary["status"], "inconclusive")
        self.assertTrue(summary["findings"])
        raw_path = evidence / "app-evidence" / path.removeprefix(f"gate-d/{CHALLENGE}/")
        self.assertEqual(raw_path.read_bytes(), payloads[path])

    def test_observed_unsafe_remains_failed_with_missing_result_and_malformed_suffix(self):
        apk, receipt, payloads = self.fixture()
        case = receipt["cases"][0]
        trace, _ = complete_trace()
        trace["events"].insert(5, load_request(name=b"libqfli_link_stub_libdl.so"))
        trace["events"].append({"kind": "map", "pid": ROOT_PID})
        payloads[case["trace"]] = encoded(resequence(trace))
        self.bind_receipt(receipt, payloads)
        code, evidence, readbacks = self.invoke(apk, receipt, payloads, "unsafe-malformed")
        self.assertEqual(code, 1)
        self.assertCountEqual(readbacks, payloads)
        summary = json.loads((evidence / "result.json").read_text())
        self.assertEqual(summary["status"], "failed")
        self.assertTrue(summary["traceObservations"][case["id"]]["unsafe"])
        self.assertTrue(any("Private link input" in finding for finding in summary["findings"]))
        self.assertIsNone(summary["instrumentationResult"])
        self.assertEqual(summary["receipt"], receipt)

    def test_raw_trace_cap_is_independent_of_semantic_parse_cap(self):
        apk, receipt, payloads = self.fixture()
        path = receipt["cases"][0]["trace"]
        payloads[path] = b" " * (verify.MAX_TRACE_PARSE_BYTES + 1)
        self.bind_receipt(receipt, payloads)
        code, evidence, readbacks = self.invoke(apk, receipt, payloads, "raw-over-semantic")
        self.assertEqual(code, 1)
        self.assertCountEqual(readbacks, payloads)
        saved = evidence / "app-evidence" / path.removeprefix(f"gate-d/{CHALLENGE}/")
        self.assertEqual(saved.read_bytes(), payloads[path])
        summary = json.loads((evidence / "result.json").read_text())
        self.assertEqual(summary["status"], "inconclusive")
        self.assertTrue(any("semantic parse cap exceeded" in item for item in summary["findings"]))
        self.assertEqual(verify.evidence_limit(path), 128 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
