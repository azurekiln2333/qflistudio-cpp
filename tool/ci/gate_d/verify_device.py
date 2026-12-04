#!/usr/bin/env python3
"""Read back and verify app-origin Gate D evidence on GitHub-hosted Linux.

The device is only read through bounded ``adb exec-out run-as PACKAGE cat``
after app-owned instrumentation. This verifier never launches the driver.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import select
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

REPOSITORY = "azurekiln2333/qflistudio-cpp"
PACKAGE = "com.azurekiln.qfli.cpp.linkdiagnostic"
ABIS = ("arm64-v8a", "x86_64")
CASES = ("baseline-c", "baseline-cpp", "mapped-c", "mapped-cpp")
ORIGINALS = ("libqfli_clang.so", "libqfli-ld.lld-.so", "libqfli_executor.so", "libc++_shared.so")
LINKS = ("libqfli_link_crtbegin.so", "libqfli_link_crtend.so", "libqfli_link_stub_libc.so",
         "libqfli_link_stub_libm.so", "libqfli_link_stub_libdl.so")
DRIVERS = {"libqfli_toolchain.so": "baseline-driver",
           "libqfli_gate_d_mapped.so": "mapped-driver",
           "libqfli_gate_d_trace.so": "trace-wrapper"}
MAX_APK_BYTES = 2 * 1024 * 1024 * 1024
MAX_PROFILE_BYTES = 512 * 1024 * 1024
MAX_DRIVER_PROFILE_BYTES = 8 * 1024 * 1024
MAX_RECEIPT_BYTES = 32 * 1024 * 1024
MAX_CASE_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 65536
MAX_TRACE_BYTES = 128 * 1024 * 1024
MAX_TRACE_PARSE_BYTES = 32 * 1024 * 1024
MAX_EVIDENCE_TOTAL = 544 * 1024 * 1024
CHUNK = 65536
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")


class VerifyError(ValueError):
    """Evidence is missing, inconsistent, malformed, or unsafe."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerifyError(message)


def json_pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def json_constant(value):
    raise VerifyError(f"non-finite JSON number: {value}")


def parse_json_bytes(raw: bytes, label: str):
    try:
        return json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=json_pairs,
                          parse_constant=json_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise VerifyError(f"invalid UTF-8 JSON in {label}: {error}") from error


def parse_json_file(path: Path, maximum: int, label: str):
    metadata = hash_file(path, maximum)
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    require(len(raw) == metadata["size"] and len(raw) <= maximum,
            f"{label} changed or exceeds its byte cap")
    return parse_json_bytes(raw, label), metadata


def hash_file(path: Path, maximum: int) -> dict:
    require(path.is_file() and not path.is_symlink(), f"missing/nonregular file: {path}")
    before = path.stat()
    require(0 <= before.st_size <= maximum, f"file exceeds byte limit: {path}")
    digest = hashlib.sha256()
    length = 0
    with path.open("rb") as stream:
        while block := stream.read(CHUNK):
            length += len(block)
            require(length <= before.st_size and length <= maximum, f"file grew beyond limit: {path}")
            digest.update(block)
    after = path.stat()
    require(length == before.st_size and
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) ==
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
            f"file changed while hashing: {path}")
    return {"size": length, "sha256": digest.hexdigest()}


def copy_bounded(source: Path, destination: Path, maximum: int, label: str,
                 *, allow_empty: bool = False) -> dict:
    require(source.is_file() and not source.is_symlink(), f"missing/nonregular {label}")
    before = source.stat()
    require((0 if allow_empty else 1) <= before.st_size <= maximum,
            f"{label} is empty or exceeds byte limit")
    digest = hashlib.sha256()
    length = 0
    with source.open("rb") as reader, destination.open("xb") as writer:
        while block := reader.read(CHUNK):
            length += len(block)
            require(length <= before.st_size and length <= maximum, f"{label} grew beyond byte limit")
            digest.update(block)
            writer.write(block)
    after = source.stat()
    require(length == before.st_size and
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) ==
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
            f"{label} changed while copied")
    return {"size": length, "sha256": digest.hexdigest()}


def safe_relative(value: object, label: str) -> str:
    require(isinstance(value, str) and bool(value) and "\\" not in value and "\x00" not in value,
            f"invalid relative path: {label}")
    parts = value.split("/")
    require(all(part not in ("", ".", "..") for part in parts) and
            not PurePosixPath(value).is_absolute(), f"unsafe relative path: {label}")
    return value


def checked_sha256(value: object, label: str) -> str:
    require(isinstance(value, str) and HEX64.fullmatch(value) is not None,
            f"invalid SHA-256: {label}")
    return value


def check_source(value: object, expected_sha: str, label: str) -> dict:
    require(isinstance(value, dict) and value.get("repository") == REPOSITORY and
            value.get("sha") == expected_sha and HEX40.fullmatch(str(value.get("sha", ""))) is not None,
            f"source identity mismatch: {label}")
    return value


def check_producer(value: object, label: str) -> dict:
    require(isinstance(value, dict) and isinstance(value.get("runId"), str) and
            re.fullmatch(r"[0-9]+", value["runId"]) is not None and
            type(value.get("attempt")) is int and value["attempt"] > 0 and
            isinstance(value.get("jobId"), str) and
            re.fullmatch(r"[0-9]+", value["jobId"]) is not None,
            f"invalid producer identity: {label}")
    return value


def run_as_cat(adb: str, serial: str, relative: str, destination: Path,
               maximum: int, label: str, timeout_seconds: int = 45) -> dict:
    relative = safe_relative(relative, label)
    command = [adb, "-s", serial, "exec-out", "run-as", PACKAGE, "cat", f"files/{relative}"]
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
        except OSError as error:
            raise VerifyError(f"cannot start bounded run-as cat for {label}: {error}") from error
        assert process.stdout is not None
        os.set_blocking(process.stdout.fileno(), False)
        digest = hashlib.sha256()
        length = 0
        deadline = time.monotonic() + timeout_seconds
        try:
            with destination.open("xb") as output:
                while True:
                    remaining = deadline - time.monotonic()
                    require(remaining > 0, f"run-as cat timed out: {label}")
                    ready, _, _ = select.select([process.stdout], [], [], min(remaining, 1.0))
                    if ready:
                        block = os.read(process.stdout.fileno(), CHUNK)
                        if not block:
                            break
                        length += len(block)
                        if length > maximum:
                            process.kill()
                            raise VerifyError(f"run-as cat exceeded byte cap: {label}")
                        digest.update(block)
                        output.write(block)
                    elif process.poll() is not None:
                        break
            try:
                code = process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as error:
                raise VerifyError(f"run-as cat did not finish: {label}") from error
            errors.seek(0)
            diagnostic = errors.read(4096)
            require(code == 0, f"run-as cat failed for {label}: {diagnostic!r}")
        except BaseException:
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise
        finally:
            process.stdout.close()
    saved = hash_file(destination, maximum)
    require(saved["size"] == length and saved["sha256"] == digest.hexdigest(),
            f"readback changed while saving: {label}")
    return saved


def zip_member_identity(archive: zipfile.ZipFile, info: zipfile.ZipInfo,
                        maximum: int, destination: Path | None = None) -> dict:
    require(info.file_size <= maximum, f"APK member exceeds cap: {info.filename}")
    digest = hashlib.sha256()
    length = 0
    output = destination.open("xb") if destination is not None else None
    try:
        with archive.open(info, "r") as source:
            while block := source.read(CHUNK):
                length += len(block)
                require(length <= info.file_size and length <= maximum,
                        f"APK member expanded beyond size: {info.filename}")
                digest.update(block)
                if output is not None:
                    output.write(block)
    finally:
        if output is not None:
            output.close()
    require(length == info.file_size, f"APK member length mismatch: {info.filename}")
    return {"size": length, "sha256": digest.hexdigest()}


def profile_rows(profile: dict, abi: str) -> dict[str, dict]:
    native = profile.get("nativeFiles")
    links = profile.get("linkInputs")
    require(isinstance(native, list) and len(native) == 4 and
            isinstance(links, list) and len(links) == 5,
            f"{abi} profile must contain four original natives and five link inputs")
    rows = {}
    for row in native + links:
        require(isinstance(row, dict) and row.get("abi") == abi,
                f"invalid native profile row for {abi}")
        name = row.get("file")
        require(isinstance(name, str) and re.fullmatch(r"lib[A-Za-z0-9_.+-]+\.so", name),
                f"invalid native filename for {abi}")
        size = row.get("size")
        require(type(size) is int and 0 < size <= MAX_APK_BYTES and name not in rows,
                f"duplicate/invalid native row for {abi}: {name}")
        checked_sha256(row.get("sha256"), f"{abi}/{name}")
        require(isinstance(row.get("role"), str) and bool(row["role"]),
                f"native profile role missing: {abi}/{name}")
        rows[name] = row
    require(set(rows) == set(ORIGINALS + LINKS), f"unexpected original native inventory for {abi}")
    return rows


def inspect_apk(apk: Path, scratch: Path) -> tuple[dict, dict[str, dict], dict]:
    require(apk.is_file() and not apk.is_symlink() and 0 < apk.stat().st_size <= MAX_APK_BYTES,
            "APK is missing, nonregular, empty, or too large")
    expected_assets = {f"assets/gate-d/input-profiles/{abi}.json" for abi in ABIS}
    expected_assets |= {f"assets/qfli_toolchain/{abi}.zip" for abi in ABIS}
    expected_assets.add("assets/gate-d/driver-profile.json")
    extracted: dict[str, dict] = {}
    native_infos: dict[str, dict[str, zipfile.ZipInfo]] = {abi: {} for abi in ABIS}
    with zipfile.ZipFile(apk, "r") as archive:
        infos = archive.infolist()
        require(0 < len(infos) <= 100000, "APK entry count exceeds diagnostic cap")
        names = set()
        assets = set()
        decoded_total = 0
        for info in infos:
            name = info.filename
            require(name == info.orig_filename and "\x00" not in name and "\\" not in name,
                    "APK contains a truncated or noncanonical member name")
            if info.is_dir():
                clean = name[:-1]
                require(clean and all(piece not in ("", ".", "..") for piece in clean.split("/")),
                        f"unsafe APK directory: {name}")
            else:
                safe_relative(name, "APK member")
            require(name not in names, f"duplicate APK member: {name}")
            names.add(name)
            mode = (info.external_attr >> 16) & 0xFFFF
            kind = stat.S_IFMT(mode)
            require(kind in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG),
                    f"nonregular APK member: {name}")
            require(not info.flag_bits & 1, f"encrypted APK member: {name}")
            decoded_total += info.file_size
            require(decoded_total <= MAX_APK_BYTES * 4, "decoded APK entries exceed diagnostic limit")
            if name.startswith("assets/"):
                assets.add(name)
            match = re.fullmatch(r"lib/(arm64-v8a|x86_64)/(lib[^/]+\.so)", name)
            if match:
                abi, filename = match.groups()
                require(filename not in native_infos[abi], f"duplicate APK library basename: {abi}/{filename}")
                native_infos[abi][filename] = info
            elif name.startswith("lib/") and name.endswith(".so"):
                raise VerifyError(f"unexpected APK ABI/library directory: {name}")
            if name in expected_assets:
                maximum = MAX_PROFILE_BYTES if "/input-profiles/" in name else (
                    MAX_DRIVER_PROFILE_BYTES if name.endswith("driver-profile.json") else MAX_APK_BYTES)
                leaf = name.replace("/", "_")
                target = scratch / leaf
                extracted[name] = {**zip_member_identity(archive, info, maximum, target), "path": target}
        require(assets == expected_assets, "APK contains missing or extra diagnostic assets")
        for abi in ABIS:
            require(set(native_infos[abi]) == set(ORIGINALS + LINKS + tuple(DRIVERS)),
                    f"APK {abi} native inventory is not the exact 12-file set")
        profiles = {}
        asset_descriptors = {}
        resource_hashes = {}
        for abi in ABIS:
            asset_name = f"assets/gate-d/input-profiles/{abi}.json"
            profile, descriptor = parse_json_file(extracted[asset_name]["path"], MAX_PROFILE_BYTES, asset_name)
            require(isinstance(profile, dict) and profile.get("schema") == "gate-d-input-profile/1" and
                    profile.get("diagnosticOnly") is True and profile.get("abi") == abi,
                    f"invalid {abi} input profile")
            src = profile.get("source")
            require(isinstance(src, dict) and src.get("repository") == REPOSITORY and
                    isinstance(src.get("sha"), str) and HEX40.fullmatch(src["sha"]) is not None,
                    f"invalid input profile source for {abi}")
            check_producer(profile.get("producer"), f"input profile {abi}")
            rows = profile_rows(profile, abi)
            for filename, row in rows.items():
                info = native_infos[abi][filename]
                require(info.file_size == row["size"], f"APK native size differs from profile: {abi}/{filename}")
                actual = zip_member_identity(archive, info, row["size"])
                require(actual["sha256"] == row["sha256"], f"APK native bytes differ from profile: {abi}/{filename}")
            zip_name = f"assets/qfli_toolchain/{abi}.zip"
            zip_profile = profile.get("resourceZip")
            zip_identity = extracted[zip_name]
            require(isinstance(zip_profile, dict) and zip_profile.get("path") == zip_name and
                    zip_profile.get("size") == zip_identity["size"] and
                    zip_profile.get("sha256") == zip_identity["sha256"],
                    f"original resource ZIP differs from profile for {abi}")
            profiles[abi] = profile
            asset_descriptors[asset_name] = descriptor
            resource_hashes[abi] = zip_identity

        driver_name = "assets/gate-d/driver-profile.json"
        driver_profile, driver_descriptor = parse_json_file(extracted[driver_name]["path"],
                                                             MAX_DRIVER_PROFILE_BYTES, driver_name)
        require(isinstance(driver_profile, dict) and driver_profile.get("schema") == "gate-d-driver-profile/1" and
                driver_profile.get("diagnosticOnly") is True, "invalid diagnostic driver profile")
        check_producer(driver_profile.get("producer"), "driver profile")
        files = driver_profile.get("files")
        require(isinstance(files, list) and len(files) == 6, "driver profile must contain six real native rows")
        seen = set()
        for row in files:
            require(isinstance(row, dict), "driver profile contains a nonobject row")
            abi, filename = row.get("abi"), row.get("file")
            key = (abi, filename)
            require(abi in ABIS and filename in DRIVERS and key not in seen and
                    row.get("role") == DRIVERS[filename], "invalid diagnostic driver row")
            require(type(row.get("size")) is int and row["size"] > 0,
                    f"invalid diagnostic size: {abi}/{filename}")
            checked_sha256(row.get("sha256"), f"{abi}/{filename}")
            actual = zip_member_identity(archive, native_infos[abi][filename], row["size"])
            require(actual["size"] == row["size"] and actual["sha256"] == row["sha256"],
                    f"APK diagnostic bytes differ from profile: {abi}/{filename}")
            seen.add(key)
        require(seen == {(abi, filename) for abi in ABIS for filename in DRIVERS},
                "driver profile is missing an ABI diagnostic file")
        driver_source = driver_profile.get("source")
        require(driver_source == profiles["x86_64"].get("source") and
                all(profiles[abi].get("source") == driver_source for abi in ABIS),
                "universal APK profiles disagree on source")
        driver_producer = driver_profile.get("producer")
        for abi in ABIS:
            profile_producer = profiles[abi]["producer"]
            require(profile_producer.get("runId") == driver_producer.get("runId") and
                    profile_producer.get("attempt") == driver_producer.get("attempt"),
                    f"universal APK profiles disagree on run/attempt: {abi}")
        asset_descriptors[driver_name] = driver_descriptor
        profiles["driver"] = driver_profile
        profiles["assetDescriptors"] = asset_descriptors
        profiles["resourceHashes"] = resource_hashes
        source_sha = profiles["x86_64"]["source"]["sha"]
    apk_identity = {"size": apk.stat().st_size, "sha256": hash_file(apk, MAX_APK_BYTES)["sha256"],
                    "sourceSha": source_sha}
    native = {abi: profile_rows(profiles[abi], abi) for abi in ABIS}
    for row in profiles["driver"]["files"]:
        native[row["abi"]][row["file"]] = row
    return apk_identity, native, profiles


def instrumentation_result(raw: bytes, challenge: str) -> dict:
    values = {}
    codes = []
    for line in raw.decode("utf-8", "replace").splitlines():
        prefix = "INSTRUMENTATION_RESULT: "
        if line.startswith(prefix):
            key, separator, value = line[len(prefix):].partition("=")
            require(separator and key not in values, "malformed/duplicate instrumentation RESULT field")
            values[key] = value
        elif line.startswith("INSTRUMENTATION_CODE: "):
            codes.append(line.split(": ", 1)[1].strip())
    require(set(values) == {"schema", "status", "receipt", "challenge"} and
            values.get("schema") == "gate-d-device-receipt/1" and
            values.get("receipt") == "files/gate-d-device.json" and
            values.get("challenge") == challenge and
            values.get("status") in ("passed", "failed", "inconclusive"),
            "instrumentation RESULT bundle is missing, extra, or mismatched")
    require(len(codes) == 1 and codes[0] in ("-1", "0") and
            (codes[0] == "-1") == (values["status"] == "passed"),
            "instrumentation RESULT_CODE disagrees with Bundle status")
    return {"bundle": values, "resultCode": codes[0]}


def read_receipt(args: argparse.Namespace, root: Path) -> dict:
    destination = root / "readback" / "gate-d-device.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    run_as_cat(args.adb, args.serial, "gate-d-device.json", destination,
               MAX_RECEIPT_BYTES, "app receipt")
    receipt, _ = parse_json_file(destination, MAX_RECEIPT_BYTES, "app receipt")
    require(isinstance(receipt, dict), "app receipt is not an object")
    return receipt


def evidence_limit(path: str) -> int:
    if path.endswith("/trace.json"):
        return MAX_TRACE_BYTES
    if path.endswith("/request.json") or path.endswith((".c", ".cpp")):
        return MAX_REQUEST_BYTES
    return MAX_CASE_BYTES


def expected_case_paths(case: dict) -> dict[str, str]:
    result = {}
    for field in ("request", "stdout", "stderr", "trace"):
        value = case.get(field)
        if value in (None, ""):
            continue
        result[field] = safe_relative(value, f"case.{field}")
    return result


def verify_command(case: dict, native_directory: str, variant: str) -> list[str]:
    command = case.get("command")
    require(isinstance(command, list) and len(command) == 13 and
            all(isinstance(item, str) for item in command), "case command binding is missing")
    native_root = native_directory.rstrip("/") + "/"
    selected = "libqfli_toolchain.so" if variant == "baseline" else "libqfli_gate_d_mapped.so"
    require(command[0] == native_root + "libqfli_gate_d_trace.so" and
            command[1::2] == ["--driver", "--request", "--trace", "--stdout", "--stderr", "--timeout-ms"] and
            command[2] == native_root + selected and command[12] == "120000",
            "case command is not the frozen app-owned trace-wrapper invocation")
    for field, index in (("request", 4), ("trace", 6), ("stdout", 8), ("stderr", 10)):
        relative = safe_relative(case.get(field), f"case.{field}")
        require(command[index].startswith("/") and command[index].endswith("/files/" + relative),
                f"case command {field} differs from its app-private evidence path")
    prefixes = {command[index][:-len(case[field])] for field, index in
                (("request", 4), ("trace", 6), ("stdout", 8), ("stderr", 10))}
    require(len(prefixes) == 1, "case command evidence paths have different app files roots")
    return command


def verify_driver_events(raw: bytes, challenge: str, request: dict, label: str) -> tuple[str, int]:
    require(raw.endswith(b"\n") and len(raw) <= MAX_CASE_BYTES, f"driver JSONL missing final LF or exceeds cap: {label}")
    lines = raw.splitlines()
    require(1 <= len(lines) <= 8192, f"driver JSONL event count invalid: {label}")
    text = []
    accepted = False
    terminal = False
    exit_code = -1
    expected_lease = request.get("lease")
    for sequence, line in enumerate(lines, 1):
        require(0 < len(line) <= 65536 and not terminal, f"driver JSONL frame invalid: {label}")
        event = parse_json_bytes(line, label)
        require(isinstance(event, dict) and event.get("protocol") == "qfli-toolchain/1" and
                event.get("sessionId") == challenge and event.get("seq") == sequence,
                f"driver event identity/sequence mismatch: {label}")
        kind = event.get("event")
        if not accepted:
            require(kind == "accepted" and event.get("lease") == expected_lease,
                    f"driver did not accept the exact app request: {label}")
            accepted = True
        elif kind == "stdout":
            require(isinstance(event.get("text"), str), f"invalid stdout event: {label}")
            text.append(event["text"])
        elif kind == "stderr":
            require(isinstance(event.get("text"), str), f"invalid stderr event: {label}")
        elif kind == "done":
            require(type(event.get("exitCode")) is int and type(event.get("outputTruncated")) is bool,
                    f"invalid done event: {label}")
            exit_code = event["exitCode"]
            terminal = True
        elif kind == "error":
            require(type(event.get("exitCode")) is int and event["exitCode"] != 0 and
                    isinstance(event.get("code"), str), f"invalid error event: {label}")
            exit_code = event["exitCode"]
            terminal = True
        else:
            raise VerifyError(f"unexpected driver event {kind!r}: {label}")
    require(accepted and terminal, f"driver accepted/terminal event missing: {label}")
    return "".join(text), exit_code


def verify_trace(trace: object, variant: str, device: dict, case: dict,
                 expected_link_paths: set[str]) -> tuple[bool, list[str]]:
    require(isinstance(trace, dict) and trace.get("schema") == "gate-d-load-trace/1" and
            trace.get("diagnosticOnly") is True and trace.get("variant") == variant,
            "trace schema/variant mismatch")
    process = trace.get("process")
    require(isinstance(process, dict) and all(type(process.get(key)) is int for key in
            ("pid", "uid", "api", "pageSize")), "trace process facts are malformed")
    events = trace.get("events")
    require(isinstance(events, list) and len(events) <= 250000, "trace event list exceeds cap")
    for sequence, event in enumerate(events):
        require(isinstance(event, dict) and event.get("seq") == sequence and event.get("observed") is True and
                type(event.get("pid")) is int and event["pid"] > 0, "trace event is not contiguous/observed")
    coverage = trace.get("coverage")
    require(isinstance(coverage, dict) and
            all(type(coverage.get(key)) is bool for key in ("exec", "load", "descendants", "reads")) and
            coverage.get("mechanism") == "ptrace-syscall" and
            coverage.get("loadScope") == "all-file-backed-mappings", "trace coverage metadata is invalid")
    reasons = trace.get("reasons")
    incomplete_reason = trace.get("incompleteReason")
    require(isinstance(reasons, list) and all(isinstance(item, str) for item in reasons) and
            (incomplete_reason is None or isinstance(incomplete_reason, str)),
            "trace incompleteness fields have invalid types")
    # Current tracer cannot observe every dlopen/load attempt. A positive claim
    # of complete load coverage is rejected even if other fields claim success.
    require(coverage["load"] is False and trace.get("complete") is False and
            "dlopen-load-events-unavailable" in reasons,
            "trace claims unsupported load coverage")
    if reasons:
        require(incomplete_reason == reasons[0], "trace incompleteReason is not its first recorded reason")
    command = verify_command(case, device.get("nativeLibraryDir", ""), variant)
    expected_driver = command[2]
    expected_request = command[4]
    require(expected_driver.endswith("/libqfli_toolchain.so" if variant == "baseline"
                                     else "/libqfli_gate_d_mapped.so"),
            "case command selects the wrong staged driver")
    if process["uid"] < 0 or process["pageSize"] <= 0 or process["pid"] <= 0:
        require(not any(coverage[key] for key in ("exec", "load", "descendants", "reads")),
                "unobserved process identity contradicts positive trace coverage")
    else:
        require(process["uid"] == device.get("uid") and process["api"] == device.get("api") and
                process["pageSize"] == device.get("pageSize"), "trace process differs from app process")
    root_pid = process["pid"]
    root_exec = False
    root_exit = False
    executable_by_pid = {}
    exited = set()
    observed_reads = set()
    unsafe = []
    native_root = device.get("nativeLibraryDir", "").rstrip("/") + "/"
    for event in events:
        kind = event["kind"]
        pid = event["pid"]
        if kind == "process":
            require(type(event.get("parentPid")) is int and event["parentPid"] > 0 and
                    event.get("purpose") in ("diagnostic-resolution", "fixture-descendant"),
                    "malformed observed process event")
            inherited = executable_by_pid.get(event["parentPid"])
            if inherited is not None:
                executable_by_pid[pid] = inherited
        elif kind == "exec":
            path = event.get("path")
            argv = event.get("argv")
            require(isinstance(path, str) and path.startswith("/") and
                    isinstance(argv, list) and 1 <= len(argv) <= 4096 and
                    all(isinstance(item, str) for item in argv), "malformed observed exec")
            require(not any("libqfli_link_" in item for item in argv) and "libqfli_link_" not in path,
                    "private link input appears as an exec target/argument")
            if pid == root_pid:
                require(path == expected_driver and len(argv) == 3 and argv[0] == expected_driver and
                        argv[1] == "--qfli-request" and argv[2] == expected_request,
                        "observed app driver launch differs from exact request")
                root_exec = True
            else:
                allowed = {native_root + "libqfli_clang.so", native_root + "libqfli-ld.lld-.so",
                           native_root + "libqfli_executor.so"}
                require(path in allowed, f"unexpected child executable observed: {path}")
            executable_by_pid[pid] = path
        elif kind == "map":
            path = event.get("file")
            require(isinstance(path, str) and path.startswith("/") and
                    all(type(event.get(key)) is int for key in ("address", "length", "offset", "protection")) and
                    event["length"] > 0 and event["offset"] >= 0 and 0 <= event["protection"] <= 7,
                    "malformed observed map event")
            if "/libqfli_link_" in path:
                executable = executable_by_pid.get(pid)
                if executable != native_root + "libqfli-ld.lld-.so" or event["protection"] & 4:
                    unsafe.append(f"Private link input mapped outside linker read-only context: {path}")
            basename = Path(path).name
            if basename in ("libc.so", "libm.so", "libdl.so", "liblog.so"):
                if path.startswith("/system/lib64/") or path.startswith("/apex/"):
                    pass
                elif executable_by_pid.get(pid) != native_root + "libqfli-ld.lld-.so" or event["protection"] & 4:
                    unsafe.append(f"Platform library mapped from nonplatform root: {path}")
            if basename == "libc++_shared.so" and path != native_root + "libc++_shared.so":
                if executable_by_pid.get(pid) != native_root + "libqfli-ld.lld-.so" or event["protection"] & 4:
                    unsafe.append(f"C++ runtime mapped from unapproved path: {path}")
        elif kind == "linker-read":
            path = event.get("path")
            require(isinstance(path, str) and path.startswith("/") and
                    type(event.get("bytes")) is int and event["bytes"] > 0 and
                    type(event.get("offset")) is int and event["offset"] >= 0 and
                    event.get("access") in ("read", "pread", "mmap"), "malformed linker-read event")
            require(executable_by_pid.get(pid) == native_root + "libqfli-ld.lld-.so",
                    "linker-read was not observed in the actual LLD process")
            if path in expected_link_paths:
                observed_reads.add(path)
        elif kind == "exit":
            require(type(event.get("code")) is int and type(event.get("signal")) is int and pid not in exited,
                    "malformed/duplicate process exit")
            exited.add(pid)
            if pid == root_pid:
                if root_exec:
                    require(event["code"] == 0 and event["signal"] == 0,
                            "actual app-origin driver did not exit successfully")
                root_exit = True
        else:
            raise VerifyError(f"unknown observed trace event kind: {kind!r}")
    require(not unsafe, "; ".join(unsafe))
    complete = (trace.get("complete") is True and incomplete_reason is None and reasons == [] and
                all(coverage[key] for key in ("exec", "load", "descendants", "reads")) and
                root_exec and root_exit and bool(observed_reads))
    return complete, unsafe


def verify_receipt(receipt: dict, args: argparse.Namespace, root: Path,
                   apk_identity: dict, profiles: dict, instrument: dict | None,
                   instrumentation_exit: int) -> tuple[list[str], str]:
    findings: list[str] = []
    notes: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            findings.append(message)

    check(receipt.get("schema") == "gate-d-device-receipt/1", "receipt schema mismatch")
    check(receipt.get("diagnosticOnly") is True and receipt.get("nextUidVerified") is False and
          receipt.get("productionEligible") is False, "receipt overclaims its diagnostic boundary")
    check(receipt.get("profile") == args.profile and receipt.get("challenge") == args.challenge,
          "receipt profile/challenge differs from invocation")
    check(receipt.get("source") == {"repository": REPOSITORY, "sha": args.source_sha},
          "receipt source differs from caller checkout")
    device_producer = receipt.get("producer")
    check(isinstance(device_producer, dict) and device_producer.get("runId") == args.run_id and
          device_producer.get("attempt") == args.run_attempt and device_producer.get("jobId") == args.job_id,
          "receipt device-job identity differs from same-attempt invocation")
    if instrument is None:
        findings.append("instrumentation RESULT bundle is missing; saved evidence is retained")
    else:
        check(instrument["bundle"].get("status") == receipt.get("status"),
              "instrumentation result status differs from persisted receipt")
        check((instrument["resultCode"] == "-1") == (receipt.get("status") == "passed"),
              "instrumentation result code differs from persisted receipt")

    device = receipt.get("device")
    check(isinstance(device, dict), "receipt has no app-observed device facts")
    if not isinstance(device, dict):
        device = {}
    check(type(device.get("api")) is int and type(device.get("pageSize")) is int and
          type(device.get("uid")) is int and type(device.get("pid")) is int,
          "device api/pageSize/uid/pid must be integer observations")
    check(device.get("abi") == "x86_64" and device.get("packageName") == PACKAGE and
          isinstance(device.get("nativeLibraryDir"), str) and device["nativeLibraryDir"].startswith("/"),
          "device ABI/package/native-library facts are invalid")
    uid = device.get("uid", -1)
    check(uid >= 10000 and 10000 <= uid % 100000 < 20000 and device.get("pid", 0) > 0,
          "device process is not an ordinary application UID/PID")
    if type(device.get("api")) is int and type(device.get("pageSize")) is int:
        if args.profile == "D1":
            check(device["api"] == 29 and device["pageSize"] == 4096,
                  "D1 app-process facts must be exactly API29/4096")
        else:
            check(device["api"] >= 35 and device["pageSize"] == 16384,
                  "D2 app-process facts must be API>=35/16384")
    check(apk_identity.get("sourceSha") == args.source_sha, "APK source identity differs from workflow checkout")

    checks = receipt.get("checks")
    required_checks = ("deviceProfile", "installedBytes", "resourceBytes", "driverBytes", "probes", "tracing")
    check(isinstance(checks, dict) and all(type(checks.get(key)) is bool for key in required_checks),
          "receipt checks object is incomplete")

    profile = profiles["x86_64"]
    driver_profile = profiles["driver"]
    expected = profile_rows(profile, "x86_64")
    for row in driver_profile["files"]:
        if row["abi"] == "x86_64":
            expected[row["file"]] = row
    installed = receipt.get("installedFiles")
    check(isinstance(installed, list) and len(installed) == 12,
          "receipt must bind exactly twelve installed x86_64 native files")
    installed_names = set()
    for row in installed if isinstance(installed, list) else []:
        if not isinstance(row, dict):
            findings.append("installedFiles contains a nonobject")
            continue
        name = row.get("file")
        if name not in expected or name in installed_names:
            findings.append(f"installedFiles has unexpected/duplicate name: {name}")
            continue
        source_row = expected[name]
        origin = "driver-profile" if name in DRIVERS else "input-profile"
        check(row.get("abi") == "x86_64" and row.get("size") == source_row.get("size") and
              row.get("sha256") == source_row.get("sha256") and row.get("origin") == origin and
              row.get("role") == source_row.get("role"), f"installed identity differs from APK profiles: {name}")
        path = row.get("path")
        root_path = device.get("nativeLibraryDir", "//").rstrip("/") + "/"
        check(isinstance(path, str) and path.startswith(root_path) and Path(path).name == name,
              f"installed absolute path differs from nativeLibraryDir: {name}")
        installed_names.add(name)
    check(installed_names == set(expected), "installed native profile inventory is incomplete")

    profile_descriptors = {
        "inputProfile": ("gate-d/input-profiles/x86_64.json", profile),
        "driverProfile": ("gate-d/driver-profile.json", driver_profile),
    }
    apk_asset_descriptors = profiles["assetDescriptors"]
    for key, (asset, embedded) in profile_descriptors.items():
        descriptor = receipt.get(key)
        raw_apk_path = f"assets/{asset}"
        actual = apk_asset_descriptors.get(raw_apk_path)
        check(isinstance(descriptor, dict) and descriptor.get("asset") == asset and
              type(descriptor.get("size")) is int and isinstance(actual, dict) and
              descriptor.get("size") == actual.get("size") and descriptor.get("sha256") == actual.get("sha256"),
              f"{key} descriptor differs from exact APK asset bytes")
        check(isinstance(descriptor, dict) and descriptor.get("source") == embedded.get("source") and
              descriptor.get("producer") == embedded.get("producer"),
              f"{key} descriptor source/producer differs from exact embedded bytes")
        if isinstance(descriptor, dict):
            check(descriptor.get("source") == receipt.get("source"), f"{key} source differs from device receipt")
            bound_producer = descriptor.get("producer")
            check(isinstance(bound_producer, dict) and bound_producer.get("runId") == args.run_id and
                  bound_producer.get("attempt") == args.run_attempt,
                  f"{key} producer run/attempt differs from invocation")

    evidence = receipt.get("evidence")
    check(isinstance(evidence, list) and len(evidence) <= 4096, "receipt evidence list is missing/too large")
    evidence_files: dict[str, Path] = {}
    total = 0
    for row in evidence if isinstance(evidence, list) else []:
        if not isinstance(row, dict):
            findings.append("evidence contains a nonobject")
            continue
        try:
            path = safe_relative(row.get("path"), "evidence.path")
            if not path.startswith(f"gate-d/{args.challenge}/"):
                findings.append(f"evidence is outside challenge directory: {path}")
                continue
            if path in evidence_files:
                findings.append(f"duplicate evidence path: {path}")
                continue
            size = row.get("size")
            require(type(size) is int and 0 <= size <= MAX_TRACE_BYTES,
                    f"invalid evidence size: {path}")
            checked_sha256(row.get("sha256"), path)
            total += size
            require(total <= MAX_EVIDENCE_TOTAL, "aggregate app evidence exceeds byte cap")
            cap = evidence_limit(path)
            require(size <= cap, f"evidence file exceeds type limit: {path}")
            target = root / "app-evidence" / path.removeprefix(f"gate-d/{args.challenge}/")
            target.parent.mkdir(parents=True, exist_ok=True)
            actual = run_as_cat(args.adb, args.serial, path, target, cap, path)
            require(actual["size"] == size and actual["sha256"] == row["sha256"],
                    f"app evidence row differs from run-as bytes: {path}")
            evidence_files[path] = target
        except (VerifyError, OSError, TypeError) as error:
            findings.append(str(error))

    cases = receipt.get("cases")
    check(isinstance(cases, list) and len(cases) == 4, "receipt must contain exactly four cases")
    cases_by_id = {}
    trace_incomplete = False
    for case in cases if isinstance(cases, list) else []:
        if not isinstance(case, dict):
            findings.append("cases contains a nonobject")
            continue
        case_id = case.get("id")
        if case_id not in CASES or case_id in cases_by_id:
            findings.append(f"case ID is unexpected/duplicate: {case_id}")
            continue
        variant, language = case_id.rsplit("-", 1)
        check(case.get("variant") == variant and case.get("language") == language,
              f"case variant/language mismatch: {case_id}")
        check(case.get("status") in ("passed", "failed", "inconclusive"), f"case status invalid: {case_id}")
        check(type(case.get("exitCode")) is int and type(case.get("traceComplete")) is bool and
              isinstance(case.get("expectedOutput"), str) and isinstance(case.get("observedOutput"), str) and
              isinstance(case.get("errors"), list) and all(isinstance(error, str) for error in case["errors"]),
              f"case fields are invalid: {case_id}")
        paths = expected_case_paths(case)
        if case.get("status") == "passed":
            check(set(paths) == {"request", "stdout", "stderr", "trace"},
                  f"passing case lacks request/stdout/stderr/trace paths: {case_id}")
        request = None
        for field, path in paths.items():
            check(path.startswith(f"gate-d/{args.challenge}/{case_id}/"),
                  f"case {case_id} evidence path is outside its case directory: {field}")
            check(path in evidence_files, f"case {case_id} {field} path is absent from receipt evidence")
        if "request" in paths and paths["request"] in evidence_files:
            try:
                request = parse_json_file(evidence_files[paths["request"]], MAX_REQUEST_BYTES,
                                          f"{case_id} request")[0]
                require(isinstance(request, dict), "request JSON must be an object")
                lease = request.get("lease")
                check(request.get("protocol") == "qfli-toolchain/1" and request.get("sessionId") == args.challenge and
                      request.get("action") == "run" and request.get("language") == language,
                      f"case {case_id} request identity mismatch")
                check(isinstance(lease, dict) and lease.get("packageName") == PACKAGE and
                      lease.get("abi") == "x86_64" and
                      lease.get("manifestSha256") == receipt.get("inputProfile", {}).get("sha256"),
                      f"case {case_id} request lease mismatch")
                verify_command(case, device.get("nativeLibraryDir", ""), variant)
            except (VerifyError, OSError, TypeError, AttributeError) as error:
                request = None
                findings.append(f"case {case_id} request invalid: {error}")

        observed = None
        if "stdout" in paths and paths["stdout"] in evidence_files and request is not None:
            try:
                observed, driver_exit = verify_driver_events(
                    evidence_files[paths["stdout"]].read_bytes(), args.challenge, request, f"{case_id} stdout")
                check(observed == case.get("observedOutput"), f"case {case_id} output differs from raw JSONL")
                expected_output = (("GATE_D_CPP_OK" if language == "cpp" else "GATE_D_C_OK") +
                                   f" uid={device.get('uid')} pagesize={device.get('pageSize')}\n")
                check(case.get("expectedOutput") == expected_output,
                      f"case {case_id} expected output does not match app-observed device facts")
                if case.get("status") == "passed":
                    check(driver_exit == 0 and case.get("exitCode") == 0 and observed == expected_output,
                          f"case {case_id} PASS lacks successful raw driver output")
            except (VerifyError, OSError, TypeError) as error:
                findings.append(str(error))

        if "trace" in paths and paths["trace"] in evidence_files:
            try:
                require(evidence_files[paths["trace"]].stat().st_size <= MAX_TRACE_PARSE_BYTES,
                        f"{case_id}: raw trace retained; semantic parse cap exceeded")
                raw_trace = evidence_files[paths["trace"]].read_bytes()
                trace = parse_json_bytes(raw_trace, f"{case_id} trace")
                expected_links = set()
                for row in profile.get("linkInputs", []):
                    if variant == "baseline":
                        assets_root = request.get("assetsRoot") if isinstance(request, dict) else ""
                        if isinstance(assets_root, str) and assets_root.startswith("/"):
                            expected_links.add(assets_root.rstrip("/") + "/" + row["path"])
                    else:
                        expected_links.add(device.get("nativeLibraryDir", "").rstrip("/") + "/" + row["file"])
                complete, _ = verify_trace(trace, variant, device, case, expected_links)
                if not complete:
                    trace_incomplete = True
                    notes.append(f"{case_id}: trace load coverage unavailable; dlopen-load-events-unavailable")
                check(case.get("traceComplete") is complete,
                      f"case {case_id} traceComplete disagrees with complete trace observation")
                if case.get("status") == "passed":
                    check(complete, f"case {case_id} claims PASS with incomplete native trace")
            except (VerifyError, OSError, TypeError, AttributeError) as error:
                findings.append(f"case {case_id} trace invalid: {error}")
        elif case.get("status") == "passed":
            findings.append(f"case {case_id} PASS has no trace readback")
            trace_incomplete = True
        else:
            trace_incomplete = True
        cases_by_id[case_id] = case
    check(set(cases_by_id) == set(CASES), "receipt is missing one or more required cases")

    status = receipt.get("status")
    check(status in ("passed", "failed", "inconclusive"), "receipt status is invalid")
    if isinstance(checks, dict) and status == "passed":
        check(all(checks.get(key) is True for key in required_checks), "receipt PASS has incomplete checks")
    if status == "passed":
        check(instrumentation_exit == 0 and all(cases_by_id.get(case, {}).get("status") == "passed" for case in CASES),
              "receipt PASS lacks four passing instrumentation cases")
        check(not trace_incomplete, "receipt PASS lacks complete trace coverage")
    elif status == "failed":
        check(bool(receipt.get("errors")) or any(item.get("status") == "failed" for item in cases_by_id.values()),
              "failed receipt lacks a failure cause")
    else:
        if not trace_incomplete:
            check(any(item.get("status") != "passed" for item in cases_by_id.values()),
                  "inconclusive receipt contradicts all passing cases")
    return findings, status


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--profile", choices=("D1", "D2"), required=True)
    parser.add_argument("--challenge", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", type=int, required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--device-api", type=int, required=True)
    parser.add_argument("--instrumentation-exit", type=int, required=True)
    parser.add_argument("--instrumentation-log", type=Path, required=True)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--package", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.evidence_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    (root / "readback").mkdir(exist_ok=True)
    summary = {"schema": "gate-d-device-runner-result/1", "diagnosticOnly": True,
               "status": "inconclusive", "nextUidVerified": False, "productionEligible": False}
    findings: list[str] = []
    try:
        require(args.package == PACKAGE, "unexpected instrumentation package")
        require(re.fullmatch(r"[0-9a-f]{32}", args.challenge) is not None, "invalid challenge")
        require(HEX40.fullmatch(args.source_sha) is not None, "invalid source SHA")
        require(re.fullmatch(r"[0-9]+", args.run_id) is not None and args.run_attempt > 0 and
                re.fullmatch(r"[0-9]+", args.job_id) is not None, "invalid same-attempt job identity")
        require((args.profile == "D1" and args.device_api == 29) or
                (args.profile == "D2" and args.device_api >= 35), "host-selected image API conflicts with profile")
        log_path = root / "readback" / "instrumentation.log"
        log_identity = copy_bounded(args.instrumentation_log, log_path, MAX_CASE_BYTES,
                                    "instrumentation log", allow_empty=True)
        raw_log = log_path.read_bytes()
        try:
            result_bundle = instrumentation_result(raw_log, args.challenge)
        except VerifyError as error:
            result_bundle = None
            findings.append(str(error))
        receipt = read_receipt(args, root)
        apk_path = root / "input.apk"
        apk_identity = copy_bounded(args.apk, apk_path, MAX_APK_BYTES, "debug APK")
        apk_subject, native, profiles = inspect_apk(apk_path, root / "readback")
        apk_subject["sourceSha"] = profiles["x86_64"]["source"]["sha"]
        require(apk_subject["sourceSha"] == args.source_sha, "APK embedded source differs from workflow checkout")
        for abi in ABIS:
            embedded = profiles[abi]
            check_source(embedded.get("source"), args.source_sha, f"APK {abi} profile")
            item = check_producer(embedded.get("producer"), f"APK {abi} profile")
            require(item.get("runId") == args.run_id and item.get("attempt") == args.run_attempt,
                    f"APK {abi} profile run/attempt differs from invocation")
        check_source(profiles["driver"].get("source"), args.source_sha, "APK driver profile")
        driver_producer = check_producer(profiles["driver"].get("producer"), "APK driver profile")
        require(driver_producer.get("runId") == args.run_id and driver_producer.get("attempt") == args.run_attempt,
                "APK driver profile run/attempt differs from invocation")
        receipt_findings, receipt_status = verify_receipt(receipt, args, root, apk_subject,
                                                         {**profiles, "apkNative": native},
                                                         result_bundle, args.instrumentation_exit)
        findings.extend(receipt_findings)
        summary.update({"apk": apk_identity, "verifiedApkSubject": apk_subject,
                        "instrumentationLog": log_identity, "instrumentationResult": result_bundle,
                        "receipt": receipt, "status": receipt_status,
                        "findings": findings, "traceCoverageLimit": "dlopen-load-events-unavailable",
                        "nextUidVerified": False, "productionEligible": False})
        if receipt_status != "passed":
            summary["status"] = receipt_status if receipt_status in ("failed", "inconclusive") else "inconclusive"
            if receipt_status == "inconclusive":
                summary["findings"].append("Current tracer cannot establish complete dlopen/load coverage.")
        if args.instrumentation_exit != 0:
            findings.append(f"instrumentation command exited {args.instrumentation_exit}")
            summary["findings"] = findings
        if findings or summary["status"] != "passed":
            summary["status"] = summary["status"] if summary["status"] in ("failed", "inconclusive") else "inconclusive"
            summary["findings"] = findings or summary.get("findings", [])
            (root / "failure.txt").write_text("\n".join(summary["findings"]) + "\n", encoding="utf-8")
            (root / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(f"Gate D {args.profile}: {summary['status']}; partial evidence retained.", file=sys.stderr)
            return 1
        (root / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Gate D {args.profile}: complete app-origin evidence passed.")
        return 0
    except (VerifyError, OSError, subprocess.SubprocessError, zipfile.BadZipFile,
            KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError) as error:
        findings.append(f"Gate D verification failed: {error}")
        summary["status"] = "inconclusive"
        summary["findings"] = findings
        try:
            (root / "failure.txt").write_text("\n".join(findings) + "\n", encoding="utf-8")
            (root / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                               encoding="utf-8")
        except OSError:
            pass
        print(findings[-1], file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
