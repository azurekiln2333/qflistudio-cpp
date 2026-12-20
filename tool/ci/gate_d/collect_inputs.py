#!/usr/bin/env python3
"""Collect a read-only Gate D profile from one extracted Android ABI package.

This command is diagnostic-only. It does not alter the producer, the driver,
the frozen manifest, an APK, a release record, or a candidate. It must run on
the hosted runner that owns the current producer package and its pinned NDK.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

from gate_d_input_formats import LlvmTools
from gate_d_input_package import (
    InputError,
    MAX_FILE_BYTES,
    MAX_TOTAL_BYTES,
    no_symlink_path,
    read_regular,
    require,
    strict_json,
    zip_members,
    checksum_inventory,
    inspect_package,
)

SCHEMA = "gate-d-input-profile/1"
REPOSITORY = "azurekiln2333/qflistudio-cpp"
LLVM_VERSION = "15.0.7"
NDK_VERSION = "27.0.12077973"
ABI_INFO = {
    "arm64-v8a": {"machine": 183, "triple": "aarch64-linux-android"},
    "x86_64": {"machine": 62, "triple": "x86_64-linux-android"},
}
LINK_SOURCES = {
    "crtbegin_so.o": ("libqfli_link_crtbegin.so", "crt-start", "elf-rel"),
    "crtend_so.o": ("libqfli_link_crtend.so", "crt-end", "elf-rel"),
    "libc.so": ("libqfli_link_stub_libc.so", "system-stub", "elf-dyn-stub"),
    "libm.so": ("libqfli_link_stub_libm.so", "system-stub", "elf-dyn-stub"),
    "libdl.so": ("libqfli_link_stub_libdl.so", "system-stub", "elf-dyn-stub"),
}
NATIVE_FILES = (
    ("libqfli_clang.so", "pie"),
    ("libqfli-ld.lld-.so", "pie"),
    ("libqfli_executor.so", "pie"),
    ("libc++_shared.so", "shared"),
)
MAX_ZIP_PROFILE_BYTES = 384 << 20
MAX_INPUT_PROFILE_BYTES = 512 << 20


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--abi", choices=tuple(ABI_INFO), required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--producer-run", required=True)
    parser.add_argument("--producer-attempt", type=int, required=True)
    parser.add_argument("--producer-job", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    require(re.fullmatch(r"[0-9a-f]{40}", args.source_sha) is not None,
            "--source-sha must be a lowercase full Git SHA-1")
    require(re.fullmatch(r"[1-9][0-9]*", args.producer_run) is not None,
            "--producer-run must be a positive numeric ID")
    require(args.producer_attempt >= 1, "--producer-attempt must be positive")
    require(re.fullmatch(r"[1-9][0-9]*", args.producer_job) is not None,
            "--producer-job must be a positive numeric ID")
    return args


def fresh_directory(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    require(not path.exists() and not path.is_symlink(),
            f"--output-dir must be fresh: {path}")
    parent = path.parent
    require(parent.is_dir(), f"output parent is not a directory: {parent}")
    no_symlink_path(parent, directory=True)
    path.mkdir()
    no_symlink_path(path, directory=True)
    (path / "native-inputs").mkdir()
    return path


def file_row(members: dict[str, dict], path: str) -> dict:
    require(path in members, f"missing package member: {path}")
    row = members[path]
    return {"path": path, "size": row["size"], "sha256": row["sha256"]}


def package_manifest(package: Path, members: dict[str, dict], abi: str,
                     source_sha: str, run_id: str, attempt: int,
                     job_id: str) -> tuple[dict, dict]:
    path = f"manifests/build-{abi}.json"
    _, raw = read_regular(package / path, maximum=8 << 20, retain=True)
    manifest = strict_json(raw, path)
    require(manifest.get("platform") == "android", f"{path}: platform mismatch")
    require(manifest.get("architecture") == abi, f"{path}: architecture mismatch")
    require(manifest.get("sourceCommit") == source_sha,
            f"{path}: sourceCommit does not equal --source-sha")
    require(manifest.get("sourceDirty") is False, f"{path}: sourceDirty is not false")
    require(str(manifest.get("runId")) == run_id, f"{path}: runId mismatch")
    require(str(manifest.get("runAttempt")) == str(attempt),
            f"{path}: runAttempt mismatch")
    require(isinstance(manifest.get("packagerSha256"), str) and
            re.fullmatch(r"[0-9a-f]{64}", manifest["packagerSha256"]),
            f"{path}: invalid packagerSha256")
    checksum_path = f"SHA256SUMS-{abi}"
    _, checksum_raw = read_regular(package / checksum_path, maximum=8 << 20, retain=True)
    # inspect_package already checked every line against every regular member.
    checksum_inventory(checksum_raw)
    producer = {
        "runId": run_id,
        "attempt": attempt,
        "jobId": job_id,
        "producerJobBinding": "caller-supplied",
        "buildManifest": file_row(members, path),
        "checksumInventory": file_row(members, checksum_path),
    }
    return manifest, producer


def sidecar_digest(package: Path, members: dict[str, dict], zip_path: str) -> dict:
    sidecar = zip_path + ".sha256"
    _, raw = read_regular(package / sidecar, maximum=4096, retain=True)
    text = raw.decode("ascii")
    lines = text.splitlines()
    require(len(lines) == 1, f"{sidecar}: expected one checksum line")
    fields = lines[0].split()
    require(len(fields) == 2 and fields[1] == Path(zip_path).name and
            re.fullmatch(r"[0-9a-f]{64}", fields[0]) is not None,
            f"{sidecar}: invalid checksum line")
    require(fields[0] == members[zip_path]["sha256"],
            f"{sidecar}: ZIP checksum mismatch")
    return {**file_row(members, zip_path), "checksumSidecar": file_row(members, sidecar),
            "declaredSha256": fields[0]}


def classify(raw: bytes) -> str:
    if raw.startswith(b"\x7fELF"):
        return "elf"
    if raw.startswith((b"!<arch>\n", b"!<thin>\n")):
        return "ar"
    if raw.startswith((b"INPUT", b"GROUP", b"OUTPUT", b"SEARCH_DIR", b"PROVIDE",
                       b"TARGET", b"ENTRY", b"EXTERN", b"INCLUDE", b"MEMORY",
                       b"PHDRS", b"SECTIONS", b"STARTUP", b"VERSION")):
        return "link-script"
    return "file"


def zip_member_bytes(archive: zipfile.ZipFile, entry: zipfile.ZipInfo,
                     maximum: int = MAX_FILE_BYTES) -> tuple[dict, bytes]:
    digest = hashlib.sha256()
    chunks = []
    size = 0
    with archive.open(entry) as source:
        while block := source.read(65536):
            size += len(block)
            require(size <= entry.file_size <= maximum,
                    f"ZIP member exceeds declared/diagnostic cap: {entry.filename}")
            digest.update(block)
            chunks.append(block)
    require(size == entry.file_size, f"ZIP member size mismatch: {entry.filename}")
    return {"path": entry.filename, "size": size, "sha256": digest.hexdigest()}, b"".join(chunks)


def text_profile(raw: bytes, path: str) -> dict:
    require(len(raw) <= (1 << 20), f"link script too large: {path}")
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise InputError(f"link script is not UTF-8: {path}") from error
    require("\x00" not in text and len(text.splitlines()) <= 4096,
            f"invalid link script: {path}")
    return {"encoding": "UTF-8", "text": text}


def make_elf_temp(raw: bytes, scratch: Path, ordinal: str) -> Path:
    path = scratch / f"input-{ordinal}.bin"
    path.write_bytes(raw)
    no_symlink_path(path)
    return path


def inspect_zip(archive_path: Path, package: Path, members: dict[str, dict], abi: str,
                output: Path, tools: LlvmTools, producer: dict) -> dict:
    info = ABI_INFO[abi]
    resource_path = f"assets/qfli_toolchain/{abi}.zip"
    sidecar = sidecar_digest(package, members, resource_path)
    resource_rows = []
    additional = []
    link_rows = []
    required = {f"sysroot/usr/lib/{info['triple']}/21/{name}": spec
                for name, spec in LINK_SOURCES.items()}
    script_paths = {
        f"sysroot/usr/lib/{info['triple']}/21/libc++.so",
        f"sysroot/usr/lib/{info['triple']}/libc++.so",
    }
    runtime_path = f"sysroot/usr/lib/{info['triple']}/libc++_shared.so"
    scratch = Path(tempfile.mkdtemp(prefix="gate-d-inputs-", dir=str(output.parent)))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries = zip_members(archive)
            by_path = {entry.filename: entry for entry in entries}
            for path in required:
                require(path in by_path, f"resource ZIP missing required input: {path}")
            for path in script_paths | {runtime_path}:
                require(path in by_path, f"resource ZIP missing C++ runtime input: {path}")
            profile_budget = 0
            for ordinal, entry in enumerate(entries):
                row, raw = zip_member_bytes(archive, entry)
                kind = classify(raw[:64])
                row["format"] = kind
                row["profile"] = None
                if kind == "link-script":
                    row["profile"] = text_profile(raw, entry.filename)
                elif kind == "elf":
                    temp = make_elf_temp(raw, scratch, f"{ordinal:06d}")
                    row["profile"] = tools.elf(temp, abi)
                    profile_budget += len(json.dumps(row["profile"]))
                elif kind == "ar":
                    temp = make_elf_temp(raw, scratch, f"{ordinal:06d}")
                    row["profile"] = tools.archive(temp, abi, scratch)
                    profile_budget += len(json.dumps(row["profile"]))
                require(profile_budget <= MAX_ZIP_PROFILE_BYTES,
                        "resource ZIP structural profiles exceed diagnostic cap")
                resource_rows.append(row)
                if entry.filename in required:
                    file, role, format_name = required[entry.filename]
                    profile = row["profile"]
                    require(kind == "elf" and profile["header"]["eType"] ==
                            (1 if format_name == "elf-rel" else 3),
                            f"required link input has wrong ELF type: {entry.filename}")
                    private = output / "native-inputs" / file
                    private.write_bytes(raw)
                    no_symlink_path(private)
                    native = {**row, "file": file, "outputPath": f"native-inputs/{file}",
                              "abi": abi, "api": 21, "triple": info["triple"],
                              "role": role, "format": format_name,
                              "profile": profile}
                    link_rows.append(native)
                if kind in ("elf", "ar") and entry.filename not in required:
                    additional.append({**row, "role": "additional", "observedLinkerRead": None})
            require(len(link_rows) == len(LINK_SOURCES),
                    "resource ZIP did not produce exactly five private inputs")
            require(len({row["file"] for row in link_rows}) == 5,
                    "private link-input names are not unique")
            require(all((output / row["outputPath"]).stat().st_size == row["size"]
                        for row in link_rows), "private input byte size changed")
            toolchain = strict_json(archive.read("toolchain.json"),
                                     f"{resource_path}:toolchain.json")
            require(toolchain.get("architecture") == abi and
                    toolchain.get("targetTriple") == info["triple"] and
                    toolchain.get("llvmVersion") == LLVM_VERSION and
                    toolchain.get("ndkVersion") == NDK_VERSION and
                    toolchain.get("sysroot") == "sysroot" and
                    toolchain.get("resourceDirectory") == f"lib/clang/{LLVM_VERSION}" and
                    toolchain.get("apiLevel") == 21,
                    "toolchain.json does not match the pinned ABI/API")
            toolchain_raw = archive.read("toolchain.json")
            package_manifest_path = f"manifests/{abi}.json"
            require(package_manifest_path in members,
                    f"missing copied toolchain manifest: {package_manifest_path}")
            _, copied_manifest = read_regular(package / package_manifest_path,
                                               maximum=8 << 20, retain=True)
            require(copied_manifest == toolchain_raw,
                    "copied toolchain manifest differs from ZIP manifest")
            resource_zip = {**sidecar, "toolchain": {
                "path": "toolchain.json", "size": len(toolchain_raw),
                "sha256": hashlib.sha256(toolchain_raw).hexdigest(),
                "manifest": toolchain,
            }}
    finally:
        shutil.rmtree(scratch)
    return {
        "resourceZip": resource_zip,
        "resourceMembers": resource_rows,
        "linkInputs": sorted(link_rows, key=lambda row: row["path"]),
        "additionalInputs": sorted(additional, key=lambda row: row["path"]),
        "observedLinkerReads": None,
    }


def native_profiles(package: Path, members: dict[str, dict], abi: str,
                    tools: LlvmTools, output: Path) -> list[dict]:
    rows = []
    scratch = Path(tempfile.mkdtemp(prefix="gate-d-native-", dir=str(output.parent)))
    try:
        for file, role in NATIVE_FILES:
            path = f"jniLibs/{abi}/{file}"
            metadata = file_row(members, path)
            source_metadata, _ = read_regular(package / path)
            require(source_metadata == {key: metadata[key] for key in ("size", "sha256")},
                    f"native package member changed before inspection: {path}")
            temp = scratch / file
            shutil.copyfile(package / path, temp)
            copied_metadata, _ = read_regular(temp)
            require(copied_metadata == {key: metadata[key] for key in ("size", "sha256")},
                    f"native inspection copy changed bytes: {path}")
            profile = tools.elf(temp, abi)
            header = profile["header"]
            require(header["eType"] == 3 and header["machine"] == ABI_INFO[abi]["machine"],
                    f"native file is not the expected ET_DYN ABI: {path}")
            rows.append({**metadata, "file": file, "abi": abi, "role": role,
                         "profile": profile})
    finally:
        shutil.rmtree(scratch)
    return rows


def collect(args: argparse.Namespace) -> dict:
    package = no_symlink_path(args.package_root, directory=True)
    output = fresh_directory(args.output_dir)
    members = inspect_package(package, args.abi)
    _, producer = package_manifest(package, members, args.abi, args.source_sha,
                                   args.producer_run, args.producer_attempt,
                                   args.producer_job)
    tools = LlvmTools()
    resource_name = f"assets/qfli_toolchain/{args.abi}.zip"
    resource_path = package / resource_name
    no_symlink_path(resource_path)
    resource_metadata, _ = read_regular(resource_path)
    require(resource_metadata == {key: members[resource_name][key]
                                  for key in ("size", "sha256")},
            f"resource ZIP changed after package inventory: {resource_path}")
    profile = inspect_zip(resource_path, package, members, args.abi, output, tools,
                          producer)
    require(read_regular(resource_path)[0] == resource_metadata,
            "resource ZIP changed during inspection")
    native = native_profiles(package, members, args.abi, tools, output)
    binary_metadata = profile["resourceZip"]["toolchain"]["manifest"].get("binaryMetadata")
    require(isinstance(binary_metadata, dict), "toolchain.json lacks native binary metadata")
    for row in native:
        declared = binary_metadata.get(row["file"], {})
        require(declared.get("sha256") == row["sha256"],
                f"toolchain.json native checksum mismatch: {row['file']}")
    runtime_name = f"sysroot/usr/lib/{ABI_INFO[args.abi]['triple']}/libc++_shared.so"
    runtime = next(row for row in profile["resourceMembers"] if row["path"] == runtime_name)
    native_runtime = next(row for row in native if row["file"] == "libc++_shared.so")
    require(all(runtime[key] == native_runtime[key] for key in ("size", "sha256")),
            "resource ZIP runtime differs from installed native runtime")
    profile_document = {
        "schema": SCHEMA,
        "diagnosticOnly": True,
        "abi": args.abi,
        "source": {"repository": REPOSITORY, "sha": args.source_sha},
        "producer": producer,
        "tools": tools.description,
        "nativeFiles": native,
        **profile,
    }
    return profile_document


def main() -> int:
    try:
        args = parse_args()
        require(os.environ.get("GITHUB_ACTIONS") == "true" and
                os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
                "Gate D collection runs only on GitHub-hosted Actions runners")
        checkout = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[3]),
                                   "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True).stdout.strip()
        require(checkout == args.source_sha == os.environ.get("GITHUB_SHA"),
                "source SHA must equal actual hosted checkout and GITHUB_SHA")
        document = collect(args)
        output = Path(os.path.abspath(args.output_dir))
        serialized = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
        require(len(serialized) <= MAX_INPUT_PROFILE_BYTES,
                "input-profile.json exceeds the 512 MiB diagnostic cap")
        (output / "input-profile.json").write_bytes(serialized)
        print(json.dumps({"schema": SCHEMA, "abi": args.abi,
                          "output": str(output / "input-profile.json"),
                          "linkInputs": len(document["linkInputs"]),
                          "additionalInputs": len(document["additionalInputs"])},
                         sort_keys=True))
        return 0
    except (InputError, OSError, ValueError, KeyError, TypeError, MemoryError, RecursionError,
            zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"gate-d input collection failed: {error}", file=os.sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
