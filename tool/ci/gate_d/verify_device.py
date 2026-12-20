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


LOADER_ENTRYPOINTS = ("__loader_dlopen", "__loader_android_dlopen_ext")
TRACE_MECHANISM = "ptrace-syscall+hardware-loader-entry"
TRACE_LOAD_SCOPE = "+".join(LOADER_ENTRYPOINTS)
RUNTIME_LIBRARIES = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libc++_shared.so"}
UINT64_MAX = (1 << 64) - 1


class TraceVerificationError(VerifyError):
    """Keep observed violations even when another trace field is malformed."""

    def __init__(self, findings: list[str], unsafe: list[str]):
        self.unsafe = list(unsafe)
        super().__init__("; ".join(dict.fromkeys(unsafe + findings)))


def trace_integer(value: object, label: str, minimum: int = 0,
                  maximum: int = UINT64_MAX) -> int:
    require(type(value) is int and minimum <= value <= maximum, f"invalid {label}")
    return value


def trace_path(value: object, label: str) -> str:
    require(isinstance(value, str) and value.startswith("/") and "\x00" not in value and
            len(value) < 4096 and all(part not in ("", ".", "..") for part in value.split("/")[1:]),
            f"invalid {label}")
    return value


def private_link_name(raw: bytes, expected_paths: set[str]) -> bool:
    # Do not UTF-8 decode loader filenames. These are the actual observed bytes,
    # including a partial prefix when the stopped tracee could not be read fully.
    clean = raw.removesuffix(b" (deleted)")
    return (b"libqfli_link_" in clean or b"crtbegin_so.o" in clean or b"crtend_so.o" in clean or
            any(clean == path.encode("utf-8", "surrogatepass") for path in expected_paths) or
            (b"sysroot/" in clean and clean.rsplit(b"/", 1)[-1] in
             (b"libc.so", b"libm.so", b"libdl.so")))


def trace_error(value: object, label: str, gaps: list[str]) -> None:
    require(value is None or (isinstance(value, str) and 0 < len(value) <= 159),
            f"invalid {label}")
    if value is not None:
        patterns = {"filename.readError": r"loader-filename-(?:read:errno=[0-9]+|unterminated)",
                    "extinfo.flagsReadError": r"loader-extinfo-flags-read:errno=[0-9]+",
                    "extinfo.libraryFdReadError": r"loader-extinfo-library-fd-read:errno=[0-9]+",
                    "extinfo.libraryFdIdentityError": r"loader-extinfo-library-fd-(?:stat|path):errno=[0-9]+",
                    "extinfo.libraryFdOffsetReadError": r"loader-extinfo-library-fd-offset-read:errno=[0-9]+"}
        require(label in patterns and re.fullmatch(patterns[label], value) is not None,
                f"unsupported {label}")
        gaps.append(f"{label}: {value}")


def verify_loader_request(event: dict, arm: dict | None, gaps: list[str]) -> None:
    require(set(event) == {"seq", "kind", "pid", "observed", "entrypoint", "pc", "filename",
                           "flags", "caller", "callerReadError", "extinfo"},
            "load-request fields differ from trace/2")
    entrypoint = event["entrypoint"]
    require(entrypoint in LOADER_ENTRYPOINTS and arm is not None,
            "load-request has no live armed loader")
    require(trace_integer(event["pc"], "loader pc", 1) == arm[entrypoint],
            "load-request PC differs from armed entrypoint")
    trace_integer(event["flags"], "loader flags", maximum=(1 << 32) - 1)
    trace_error(event["callerReadError"], "callerReadError", gaps)
    if event["caller"] is None:
        require(event["callerReadError"] is not None, "unobserved caller has no read error")
    else:
        trace_integer(event["caller"], "loader caller")
    filename = event["filename"]
    require(isinstance(filename, dict) and set(filename) ==
            {"pointer", "isNull", "terminated", "bytesHex", "readError"}, "invalid loader filename fields")
    pointer = trace_integer(filename["pointer"], "filename pointer")
    require(type(filename["isNull"]) is bool and filename["isNull"] == (pointer == 0) and
            type(filename["terminated"]) is bool, "filename null/termination facts disagree")
    raw_hex = filename["bytesHex"]
    require(isinstance(raw_hex, str) and len(raw_hex) <= 8192 and
            re.fullmatch(r"(?:[0-9a-f]{2})*", raw_hex) is not None,
            "filename bytesHex is not bounded canonical hex")
    raw = bytes.fromhex(raw_hex)
    require(b"\x00" not in raw, "observed filename includes its NUL terminator")
    trace_error(filename["readError"], "filename.readError", gaps)
    if pointer == 0:
        require(not raw and filename["terminated"] is False and filename["readError"] is None,
                "null filename has invented bytes/error/terminator")
    elif filename["terminated"]:
        require(len(raw) < 4096 and filename["readError"] is None,
                "terminated filename has contradictory bounds/error")
    else:
        require(filename["readError"] is not None, "unterminated filename has no observation error")

    info = event["extinfo"]
    if entrypoint == LOADER_ENTRYPOINTS[0]:
        require(info is None, "ordinary dlopen has invented extinfo")
        return
    fields = {"pointer", "isNull", "flags", "flagsReadError", "libraryFd", "libraryFdReadError",
              "libraryFdPath", "libraryFdDeviceMajor", "libraryFdDeviceMinor", "libraryFdInode",
              "libraryFdIdentityError", "libraryFdOffset", "libraryFdOffsetReadError"}
    require(isinstance(info, dict) and set(info) == fields, "invalid android loader extinfo fields")
    pointer = trace_integer(info["pointer"], "extinfo pointer")
    require(type(info["isNull"]) is bool and info["isNull"] == (pointer == 0),
            "extinfo null fact differs from pointer")
    for key in ("flagsReadError", "libraryFdReadError", "libraryFdIdentityError", "libraryFdOffsetReadError"):
        trace_error(info[key], f"extinfo.{key}", gaps)
    unused = fields - {"pointer", "isNull"}
    if pointer == 0:
        require(all(info[key] is None for key in unused), "null extinfo has invented observations")
        return
    flags = info["flags"]
    if flags is None:
        require(info["flagsReadError"] is not None and all(info[key] is None for key in
                unused - {"flags", "flagsReadError"}), "unobserved extinfo flags have inconsistent fields")
        return
    trace_integer(flags, "extinfo flags")
    require(info["flagsReadError"] is None, "observed extinfo flags also claim a read error")
    fd_fields = {"libraryFd", "libraryFdReadError", "libraryFdPath", "libraryFdDeviceMajor",
                 "libraryFdDeviceMinor", "libraryFdInode", "libraryFdIdentityError"}
    if not flags & 0x10:
        require(all(info[key] is None for key in fd_fields), "unused library FD fields are not null")
    elif info["libraryFd"] is None:
        require(info["libraryFdReadError"] is not None and all(info[key] is None for key in
                fd_fields - {"libraryFd", "libraryFdReadError"}), "unobserved library FD has inconsistent identity")
    else:
        trace_integer(info["libraryFd"], "library FD", -(1 << 31), (1 << 31) - 1)
        require(info["libraryFdReadError"] is None, "observed library FD also claims a read error")
        path = info["libraryFdPath"]
        if path is not None:
            require(isinstance(path, str) and 0 < len(path) < 4096 and "\x00" not in path,
                    "invalid library FD path")
        identity = (info["libraryFdDeviceMajor"], info["libraryFdDeviceMinor"], info["libraryFdInode"])
        require(all(value is None for value in identity) or all(type(value) is int for value in identity),
                "partial library FD stat identity")
        if identity[0] is not None:
            trace_integer(identity[0], "library FD device major", maximum=(1 << 32) - 1)
            trace_integer(identity[1], "library FD device minor", maximum=(1 << 32) - 1)
            trace_integer(identity[2], "library FD inode")
        if path is None or identity[0] is None:
            require(info["libraryFdIdentityError"] is not None, "missing library FD identity has no read error")
    if not flags & 0x20:
        require(info["libraryFdOffset"] is None and info["libraryFdOffsetReadError"] is None,
                "unused library FD offset is not null")
    elif info["libraryFdOffset"] is None:
        require(info["libraryFdOffsetReadError"] is not None, "unobserved FD offset has no read error")
    else:
        trace_integer(info["libraryFdOffset"], "library FD offset", -(1 << 63), (1 << 63) - 1)
        require(info["libraryFdOffsetReadError"] is None, "observed FD offset also claims a read error")


def verify_trace(trace: object, variant: str, device: dict, case: dict,
                 expected_link_paths: set[str], *, observation: dict | None = None) -> tuple[bool, list[str]]:
    require(isinstance(trace, dict), "trace is not an object")
    events = trace.get("events")
    require(isinstance(events, list), "trace events are not a list")
    problems: list[str] = []
    if len(events) > 250000:
        problems.append("trace event list exceeds cap; bounded prefix retained")
        events = events[:250000]
    gaps: list[str] = []
    unsafe: list[str] = []
    observed_reads: set[str] = set()
    loaded: set[str] = set()
    helper_requests: set[str] = set()
    private_maps: list[tuple[int, str, int, int]] = []
    reads: dict[tuple[int, str], list[tuple[int, int]]] = {}
    tasks: dict[int, dict] = {}
    root_pid = 0
    root_exec = root_exit = actual_linker = False
    initial_arm = False
    helper_pid = None
    linker_identity = None
    slot_offsets = None
    coverage: dict = {}
    reasons: list = []
    claimed_complete = False
    native_root = device.get("nativeLibraryDir", "").rstrip("/") + "/"
    lld = native_root + "libqfli-ld.lld-.so"
    expected_driver = expected_request = ""
    identity_available = False
    try:
        command = verify_command(case, device.get("nativeLibraryDir", ""), variant)
        expected_driver, expected_request = command[2], command[4]
    except (VerifyError, TypeError, AttributeError) as error:
        problems.append(str(error))
    try:
        require(set(trace) == {"schema", "diagnosticOnly", "variant", "process", "events", "coverage",
                               "complete", "incompleteReason", "reasons"} and
                trace.get("schema") == "gate-d-load-trace/2" and trace.get("diagnosticOnly") is True and
                trace.get("variant") == variant, "trace schema/variant mismatch")
        process = trace.get("process")
        require(isinstance(process, dict) and set(process) == {"pid", "uid", "api", "pageSize"} and
                all(type(process[key]) is int for key in process), "trace process facts are malformed")
        root_pid = trace_integer(process["pid"], "root PID", -1, (1 << 31) - 1)
        trace_integer(process["uid"], "trace UID", -1, (1 << 32) - 1)
        trace_integer(process["api"], "trace API", -1, (1 << 31) - 1)
        trace_integer(process["pageSize"], "trace page size")
        identity_available = root_pid > 0 and process["uid"] >= 0 and process["api"] > 0 and process["pageSize"] > 0
        for key in ("uid", "api", "pageSize"):
            if process[key] >= (0 if key == "uid" else 1) and process[key] != device.get(key):
                unsafe.append(f"trace process {key} differs from ordinary app process")
        if root_pid > 0:
            tasks[root_pid] = {"live": True, "executable": None, "arm": None,
                               "pending": "initial-root", "maps": [], "armedEver": False}
        coverage = trace.get("coverage")
        require(isinstance(coverage, dict) and set(coverage) ==
                {"exec", "load", "descendants", "reads", "mechanism", "loadScope"} and
                all(type(coverage[key]) is bool for key in ("exec", "load", "descendants", "reads")) and
                coverage["mechanism"] == TRACE_MECHANISM and coverage["loadScope"] == TRACE_LOAD_SCOPE,
                "trace coverage metadata is invalid")
        require(type(trace.get("complete")) is bool, "trace complete is not boolean")
        claimed_complete = trace["complete"]
        reasons = trace.get("reasons")
        require(isinstance(reasons, list) and len(reasons) <= 48 and
                all(isinstance(item, str) and 0 < len(item) <= 159 for item in reasons) and
                len(set(reasons)) == len(reasons), "invalid trace reasons")
        require("incompleteReason" in trace and
                ((claimed_complete and reasons == [] and trace["incompleteReason"] is None) or
                 (not claimed_complete and bool(reasons) and trace["incompleteReason"] == reasons[0])),
                "complete/reasons/incompleteReason disagree")
        if not identity_available:
            require(not any(coverage[key] for key in ("exec", "load", "descendants", "reads")),
                    "unobserved process identity contradicts positive trace coverage")
            gaps.append("stopped tracee identity unavailable")
    except VerifyError as error:
        problems.append(str(error))

    for sequence, event in enumerate(events):
        # Inspect independently observed forbidden targets before validating the
        # rest of this event. A malformed suffix must not erase an earlier fact.
        if isinstance(event, dict) and event.get("observed") is True:
            kind = event.get("kind")
            raw_targets = []
            if kind == "load-request":
                name = event.get("filename")
                if isinstance(name, dict):
                    raw_hex = name.get("bytesHex")
                    if isinstance(raw_hex, str) and len(raw_hex) <= 8192 and re.fullmatch(r"(?:[0-9a-f]{2})*", raw_hex):
                        raw_targets.append(bytes.fromhex(raw_hex))
                info = event.get("extinfo")
                if isinstance(info, dict) and isinstance(info.get("libraryFdPath"), str):
                    raw_targets.append(info["libraryFdPath"].encode("utf-8", "surrogatepass"))
            elif kind == "exec":
                path = event.get("path")
                if isinstance(path, str):
                    raw_targets.append(path.encode("utf-8", "surrogatepass"))
                # LLD argv legitimately names the original sysroot CRT/stubs.
                # The executable itself cannot be one, and no argv may select
                # the installed private aliases as a tool/runtime replacement.
                argv = event.get("argv")
                if isinstance(argv, list):
                    for value in argv:
                        if isinstance(value, str) and "libqfli_link_" in value:
                            unsafe.append(f"Private link alias named in observed exec argv: {value!r}")
            elif kind == "map":
                path = event.get("file")
                protection = event.get("protection")
                if (isinstance(path, str) and type(protection) is int and protection & 4 and
                        private_link_name(path.encode("utf-8", "surrogatepass"), expected_link_paths)):
                    unsafe.append(f"Private link input mapped executable: {path}")
            for raw in raw_targets:
                if private_link_name(raw, expected_link_paths):
                    unsafe.append(f"Private link input named in observed {kind}: {raw!r}")
        try:
            require(isinstance(event, dict) and type(event.get("seq")) is int and event["seq"] == sequence and
                    event.get("observed") is True, "trace event is not contiguous/observed")
            pid = trace_integer(event.get("pid"), "event PID", 1, (1 << 31) - 1)
            kind = event.get("kind")
            if kind == "process":
                require(set(event) == {"seq", "kind", "pid", "observed", "parentPid", "purpose"},
                        "invalid process event fields")
                parent = trace_integer(event.get("parentPid"), "parent PID", 1, (1 << 31) - 1)
                require(pid not in tasks and parent in tasks and tasks[parent]["live"],
                        "process has duplicate PID or no live parent")
                require(sum(1 for item in tasks.values() if item["live"]) < 512,
                        "live tracee registry exceeds native limit")
                purpose = event.get("purpose")
                require(purpose in ("diagnostic-resolution", "fixture-descendant"), "invalid process purpose")
                if purpose == "diagnostic-resolution":
                    require(parent == root_pid and not root_exec and helper_pid is None,
                            "diagnostic helper is not the first preexec root child")
                    helper_pid = pid
                elif not root_exec:
                    gaps.append("fixture descendant observed before primary driver exec")
                if tasks[parent]["arm"] is None:
                    gaps.append(f"parent {parent} forked before loader arm")
                tasks[pid] = {"live": True, "executable": tasks[parent]["executable"], "arm": None,
                              "pending": "newborn", "maps": [], "armedEver": False}
                continue
            require(pid in tasks and tasks[pid]["live"], f"{kind} has no live registered PID")
            task = tasks[pid]
            if kind == "loader-arm":
                require(set(event) == {"seq", "kind", "pid", "observed", "reason", "linker", "slots", "dr7"} and
                        event["reason"] == task["pending"] and event["reason"] in ("initial-root", "newborn", "exec"),
                        "loader-arm lifecycle/reason mismatch")
                require(type(event["dr7"]) is int and event["dr7"] == 5, "loader-arm DR7 readback differs from 5")
                linker = event["linker"]
                require(isinstance(linker, dict) and set(linker) ==
                        {"path", "loadBias", "size", "inode", "deviceMajor", "deviceMinor", "buildId", "sha256"},
                        "loader-arm linker identity fields are incomplete")
                path = trace_path(linker["path"], "linker path")
                require(re.fullmatch(r"(?:/system/bin/linker64|/apex/com[.]android[.]runtime(?:@[0-9]+)?/bin/linker64)",
                                     path) is not None,
                        "loader-arm path is not a canonical platform linker64 interpreter")
                bias = trace_integer(linker["loadBias"], "linker load bias", 1)
                size = trace_integer(linker["size"], "linker size", 1, 64 * 1024 * 1024)
                require(any(row["file"] == path and row["address"] == bias and row["offset"] == 0
                            for row in task["maps"]), "loader-arm has no offset-zero interpreter-base mapping")
                trace_integer(linker["inode"], "linker inode", 1)
                for key in ("deviceMajor", "deviceMinor"):
                    trace_integer(linker[key], "linker " + key, maximum=(1 << 32) - 1)
                require(isinstance(linker["buildId"], str) and
                        re.fullmatch(r"(?:[0-9a-f]{2}){1,64}", linker["buildId"]) is not None,
                        "invalid linker buildId")
                checked_sha256(linker["sha256"], "linker")
                current_identity = {key: value for key, value in linker.items() if key != "loadBias"}
                require(linker_identity is None or current_identity == linker_identity,
                        "linker identity changed between armed tracees")
                slots = event["slots"]
                require(isinstance(slots, list) and len(slots) == 2, "loader-arm must contain two slots")
                addresses = {}
                for index, slot in enumerate(slots):
                    require(isinstance(slot, dict) and set(slot) == {"slot", "entrypoint", "address"} and
                            type(slot["slot"]) is int and slot["slot"] == index and
                            slot["entrypoint"] == LOADER_ENTRYPOINTS[index], "loader-arm slot/entrypoint mismatch")
                    address = trace_integer(slot["address"], "loader slot address", 1)
                    require(address >= bias and any(row["file"] == path and row["protection"] & 4 and
                            row["address"] <= address < row["address"] + row["length"] and
                            row["offset"] + address - row["address"] < size for row in task["maps"]),
                            "armed loader entrypoint has no matching executable linker mapping")
                    addresses[slot["entrypoint"]] = address
                require(len(set(addresses.values())) == 2, "loader-arm addresses are not distinct")
                offsets = tuple(addresses[name] - bias for name in LOADER_ENTRYPOINTS)
                require(slot_offsets is None or offsets == slot_offsets, "loader symbol offsets changed between tracees")
                linker_identity, slot_offsets = current_identity, offsets
                task["arm"], task["pending"], task["armedEver"] = addresses, None, True
                if event["reason"] == "initial-root":
                    require(pid == root_pid and not initial_arm, "duplicate/nonroot initial arm")
                    initial_arm = True
            elif kind == "load-request":
                verify_loader_request(event, task["arm"], gaps)
                name = event["filename"]
                if pid == helper_pid and not name["isNull"] and name["terminated"]:
                    raw = bytes.fromhex(name["bytesHex"])
                    for library in RUNTIME_LIBRARIES:
                        expected_name = native_root + library if library == "libc++_shared.so" else library
                        if raw == expected_name.encode("utf-8"):
                            helper_requests.add(library)
            elif kind == "exec":
                require(set(event) == {"seq", "kind", "pid", "observed", "path", "argv"},
                        "invalid exec event fields")
                path = trace_path(event.get("path"), "observed executable")
                argv = event.get("argv")
                require(isinstance(argv, list) and 1 <= len(argv) <= 4096 and
                        all(isinstance(item, str) and "\x00" not in item for item in argv), "malformed observed exec argv")
                if task["arm"] is None:
                    gaps.append(f"PID {pid} exec occurred without prior loader arm")
                if pid == root_pid:
                    require(not root_exec and path == expected_driver and
                            argv == [expected_driver, "--qfli-request", expected_request],
                            "observed app driver launch differs from exact request")
                    if helper_pid is None or tasks[helper_pid]["live"]:
                        gaps.append("primary driver exec preceded completed diagnostic helper")
                    root_exec = True
                elif pid == helper_pid:
                    raise VerifyError("diagnostic resolution helper unexpectedly execed")
                elif path not in {native_root + name for name in ORIGINALS[:3]}:
                    unsafe.append(f"Unexpected child executable observed: {path}")
                task["executable"], task["arm"], task["pending"], task["maps"] = path, None, "exec", []
                actual_linker |= path == lld
            elif kind == "map":
                require(set(event) == {"seq", "kind", "pid", "observed", "file", "address", "length",
                                       "offset", "protection", "source"}, "invalid map event fields")
                path = trace_path(event.get("file"), "observed mapping path")
                address = trace_integer(event.get("address"), "map address")
                length = trace_integer(event.get("length"), "map length", 1)
                offset = trace_integer(event.get("offset"), "map offset")
                protection = trace_integer(event.get("protection"), "map protection", maximum=7)
                require(address <= UINT64_MAX - length and offset <= UINT64_MAX - length,
                        "mapping range overflow")
                source = event.get("source")
                require(source in {"stopped-initial-root", "stopped-fork-inheritance", "stopped-exec",
                                   "mmap-syscall-exit", "mprotect-syscall-exit"}, "unknown mapping source")
                stopped_sources = {"initial-root": "stopped-initial-root", "newborn": "stopped-fork-inheritance",
                                   "exec": "stopped-exec"}
                if source.startswith("stopped-"):
                    require(source == stopped_sources.get(task["pending"]), "map snapshot violates arm/exec lifecycle")
                elif task["arm"] is None:
                    gaps.append(f"PID {pid} syscall map occurred before loader arm")
                task["maps"].append(event)
                private = private_link_name(path.encode("utf-8", "surrogatepass"), expected_link_paths)
                basename = path.rsplit("/", 1)[-1]
                approved_runtime = ((basename in RUNTIME_LIBRARIES - {"libc++_shared.so"} and
                                     (path.startswith("/system/lib64/") or path.startswith("/apex/"))) or
                                    path == native_root + "libc++_shared.so")
                if private or (basename in RUNTIME_LIBRARIES and not approved_runtime):
                    private_maps.append((pid, path, offset, length))
                    if task["executable"] != lld or protection != 1:
                        unsafe.append(f"Private link input mapped outside linker read-only context: {path}")
                elif approved_runtime and protection == 5:
                    loaded.add(basename)
            elif kind == "linker-read":
                require(set(event) == {"seq", "kind", "pid", "observed", "path", "bytes", "offset", "access"},
                        "invalid linker-read event fields")
                path = trace_path(event.get("path"), "linker-read path")
                length = trace_integer(event.get("bytes"), "linker-read bytes", 1)
                offset = trace_integer(event.get("offset"), "linker-read offset")
                require(offset <= UINT64_MAX - length and event.get("access") in ("read", "pread", "mmap"),
                        "invalid linker-read access/range")
                require(task["executable"] == lld, "linker-read was not observed in the actual LLD process")
                if task["arm"] is None:
                    gaps.append(f"PID {pid} input read occurred before loader rearm")
                reads.setdefault((pid, path), []).append((offset, offset + length))
                if path in expected_link_paths:
                    observed_reads.add(path)
            elif kind == "exit":
                require(set(event) == {"seq", "kind", "pid", "observed", "code", "signal"},
                        "invalid exit event fields")
                code = trace_integer(event.get("code"), "exit code", maximum=255)
                signal = trace_integer(event.get("signal"), "exit signal", maximum=127)
                if task["arm"] is None:
                    gaps.append(f"PID {pid} exited without a current loader arm")
                task["live"], task["arm"] = False, None
                if code != 0 or signal != 0:
                    gaps.append(f"PID {pid} did not exit successfully")
                    if pid == root_pid and root_exec:
                        unsafe.append("actual app-origin driver did not exit successfully")
                if pid == root_pid:
                    root_exit = True
            else:
                raise VerifyError(f"unknown observed trace event kind: {kind!r}")
        except (VerifyError, KeyError, TypeError, ValueError, OverflowError) as error:
            problems.append(f"event {sequence}: {error}")

    for pid, path, offset, length in private_maps:
        if not any(start < offset + length and end > offset for start, end in reads.get((pid, path), [])):
            gaps.append(f"Private read-only mapping lacks matching LLD input read: {pid}:{path}")
    if not initial_arm or not root_exec or not root_exit or not actual_linker:
        gaps.append("initial loader arm, actual driver/LLD exec or root exit missing")
    if helper_pid is None:
        gaps.append("diagnostic runtime-resolution child missing")
    if any(task["live"] or not task["armedEver"] for task in tasks.values()):
        gaps.append("owned process arm/exit lifecycle is incomplete")
    if not observed_reads:
        gaps.append("No original link-input consumption was observed")
    if helper_requests != RUNTIME_LIBRARIES:
        gaps.append("Fixed helper loader-entry requests are missing: " + ",".join(sorted(RUNTIME_LIBRARIES - helper_requests)))
    if loaded != RUNTIME_LIBRARIES:
        gaps.append("Actual approved runtime executable mappings are missing: " + ",".join(sorted(RUNTIME_LIBRARIES - loaded)))
    # The probe need not consume every packaged CRT/stub (it does not use -ldl).
    # Report the positive closure, not an invented requirement to read all five.
    if observation is not None:
        observation.update({"observedLinkInputs": sorted(observed_reads), "observedLibraryNames": sorted(loaded),
                            "gaps": list(dict.fromkeys(gaps)), "unsafe": list(dict.fromkeys(unsafe)),
                            "observedHelperRequests": sorted(helper_requests),
                            "findings": problems, "mechanism": TRACE_MECHANISM, "loadScope": TRACE_LOAD_SCOPE})
    if claimed_complete and not all(coverage.get(key) is True for key in ("exec", "load", "descendants", "reads")):
        problems.append("complete trace has incomplete coverage flags")
    if problems or unsafe:
        raise TraceVerificationError(problems, unsafe)
    # An arm is emitted only after the native writer validates ELF/symbol bytes
    # and exact debug-register readback. The host validates its recorded shape,
    # stable identity, mappings and lifecycle; it cannot re-read device ELF here.
    complete = (claimed_complete and not reasons and identity_available and not gaps and
                all(coverage.get(key) is True for key in ("exec", "load", "descendants", "reads")))
    return complete, unsafe


def verify_receipt(receipt: dict, args: argparse.Namespace, root: Path,
                   apk_identity: dict, profiles: dict, instrument: dict | None,
                   instrumentation_exit: int, *,
                   trace_observations: dict | None = None) -> tuple[list[str], str]:
    findings: list[str] = []
    notes: list[str] = []
    observed_unsafe: list[str] = []
    if trace_observations is None:
        trace_observations = {}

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
    check(type(uid) is int and uid >= 10000 and 10000 <= uid % 100000 < 20000 and
          type(device.get("pid")) is int and device["pid"] > 0,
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
        try:
            paths = expected_case_paths(case)
        except VerifyError as error:
            findings.append(f"case {case_id} paths invalid: {error}")
            paths = {}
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
                command = verify_command(case, device.get("nativeLibraryDir", ""), variant)
                check(request.get("assetsRoot") == command[4].rsplit("/", 1)[0] + "/assets",
                      f"case {case_id} assetsRoot differs from its private case directory")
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
                observation = {}
                trace_observations[case_id] = observation
                complete, _ = verify_trace(trace, variant, device, case, expected_links, observation=observation)
                if not complete:
                    trace_incomplete = True
                    notes.extend(f"{case_id}: {gap}" for gap in observation.get("gaps", []))
                    notes.extend(f"{case_id}: native trace reason: {reason}" for reason in trace.get("reasons", []))
                check(case.get("traceComplete") is complete,
                      f"case {case_id} traceComplete disagrees with complete trace observation")
                if case.get("status") == "passed":
                    check(complete, f"case {case_id} claims PASS with incomplete native trace")
            except (VerifyError, OSError, TypeError, AttributeError) as error:
                trace_incomplete = True
                if isinstance(error, TraceVerificationError):
                    observed_unsafe.extend(f"{case_id}: {item}" for item in error.unsafe)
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
    findings.extend(notes)
    if observed_unsafe:
        findings.extend(observed_unsafe)
        return findings, "failed"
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
        trace_observations = {}
        receipt_findings, receipt_status = verify_receipt(receipt, args, root, apk_subject,
                                                         {**profiles, "apkNative": native},
                                                         result_bundle, args.instrumentation_exit,
                                                         trace_observations=trace_observations)
        findings.extend(receipt_findings)
        summary.update({"apk": apk_identity, "verifiedApkSubject": apk_subject,
                        "instrumentationLog": log_identity, "instrumentationResult": result_bundle,
                        "receipt": receipt, "status": receipt_status,
                        "traceObservations": trace_observations,
                        "findings": findings, "traceCoverage": {"mechanism": TRACE_MECHANISM,
                                                               "loadScope": TRACE_LOAD_SCOPE},
                        "nextUidVerified": False, "productionEligible": False})
        if receipt_status != "passed":
            summary["status"] = receipt_status if receipt_status in ("failed", "inconclusive") else "inconclusive"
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
