#!/usr/bin/env python3
"""Isolated Gate D APK staging and original/stage/APK byte comparison.

Run only on GitHub-hosted runners. No input download, extraction, compiler,
production manifest, candidate, signing, or Gate N implementation lives here.
The two --input-dir and --packages-dir arguments use ABI=absolute-directory.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import zipfile

from gate_d_input_formats import LlvmTools
from gate_d_input_package import (
    CHUNK, MAX_ENTRIES, MAX_FILE_BYTES, MAX_JSON_BYTES,
    InputError, inspect_package, no_symlink_path, read_regular, relative_path,
    require, strict_json, zip_members,
)

REPO = Path(__file__).resolve().parents[3]
ABIS = ("arm64-v8a", "x86_64")
PACKAGE = "com.azurekiln.qfli.cpp.linkdiagnostic"
MAX_INPUT_PROFILE_BYTES = 512 << 20
MAX_APK_BYTES = 2 << 30
MAX_APK_DECODED_BYTES = 4 << 30
MAX_STAGE_BYTES = 4 << 30
NATIVE = {
    "libqfli_clang.so": "pie", "libqfli-ld.lld-.so": "pie",
    "libqfli_executor.so": "pie", "libc++_shared.so": "shared",
}
LINKS = {
    "libqfli_link_crtbegin.so": ("crtbegin_so.o", "crt-start", "elf-rel"),
    "libqfli_link_crtend.so": ("crtend_so.o", "crt-end", "elf-rel"),
    "libqfli_link_stub_libc.so": ("libc.so", "system-stub", "elf-dyn-stub"),
    "libqfli_link_stub_libm.so": ("libm.so", "system-stub", "elf-dyn-stub"),
    "libqfli_link_stub_libdl.so": ("libdl.so", "system-stub", "elf-dyn-stub"),
}
DIAGNOSTICS = {
    "libqfli_toolchain.so": "baseline-driver",
    "libqfli_gate_d_mapped.so": "mapped-driver",
    "libqfli_gate_d_trace.so": "trace-wrapper",
}
TRIPLES = {"arm64-v8a": "aarch64-linux-android", "x86_64": "x86_64-linux-android"}
LIMITATIONS = [
    "Gate D diagnostic only; no production linkOnly or ELF-asset exception is adopted.",
    "ARM64 is build/static packaging evidence only; no installed-byte or runtime claim.",
    "This record contains no device, Next-UID, eligibility, signing or release result.",
    "Job IDs are caller-supplied; the workflow owner authenticates API run/attempt/job bindings.",
    "Packaged bytes and static dependencies do not prove observed linker reads or transient loads.",
]


def json_bytes(value: dict) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def descriptor(path: Path, *, maximum: int = MAX_FILE_BYTES) -> dict:
    metadata, _ = read_regular(path, maximum=maximum)
    return {"path": str(path.absolute()), **metadata}


def read_json(path: Path, *, maximum: int = MAX_JSON_BYTES) -> tuple[dict, dict]:
    metadata, raw = read_regular(path, maximum=maximum, retain=True)
    if maximum <= MAX_JSON_BYTES:
        value = strict_json(raw, str(path))
    else:
        # The p5 input profile retains complete raw LLVM tables. Its distinct
        # 512 MiB cap is not the producer JSON cap. Keep duplicate/nonfinite
        # rejection identical without changing the collector's frozen helper.
        def pairs(items):
            result = {}
            for key, item in items:
                require(key not in result, f"duplicate JSON key {key!r}: {path}")
                result[key] = item
            return result

        def nonfinite(item):
            raise InputError(f"nonfinite JSON value {item}: {path}")

        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=nonfinite)
        require(isinstance(value, dict), f"JSON root is not an object: {path}")
    return value, {"path": str(path.absolute()), **metadata}


def same_bytes(actual: dict, expected: dict, label: str, *, maximum: int = MAX_INPUT_PROFILE_BYTES) -> None:
    require(type(expected.get("size")) is int and 0 <= expected["size"] <= maximum,
            f"invalid expected size: {label}")
    require(isinstance(expected.get("sha256"), str) and
            re.fullmatch(r"[0-9a-f]{64}", expected["sha256"]) is not None,
            f"invalid expected SHA256: {label}")
    require(actual["size"] == expected["size"] and actual["sha256"] == expected["sha256"],
            f"byte identity mismatch: {label}")


def directory(value: str | Path) -> Path:
    path = Path(value)
    require(path.is_absolute(), f"directory must be absolute: {path}")
    return no_symlink_path(path, directory=True)


def inside(root: Path, name: str) -> Path:
    return root / relative_path(name)


def abi_directories(values: list[str]) -> dict[str, Path]:
    result = {}
    for value in values:
        abi, separator, name = value.partition("=")
        require(bool(separator) and abi in ABIS and abi not in result,
                "provide exactly one ABI=absolute-directory for each supported ABI")
        result[abi] = directory(name)
    require(set(result) == set(ABIS), "both arm64-v8a and x86_64 are required")
    return result


def rows_by_file(rows: object, expected: set[str], label: str) -> dict[str, dict]:
    require(isinstance(rows, list) and len(rows) == len(expected), f"wrong row count: {label}")
    result = {}
    for row in rows:
        require(isinstance(row, dict) and row.get("file") in expected and row["file"] not in result,
                f"wrong/duplicate file row: {label}")
        result[row["file"]] = row
    return result


def identity(source_sha: str, run_id: str, attempt: int, job_id: str) -> tuple[dict, dict]:
    require(re.fullmatch(r"[0-9a-f]{40}", source_sha) is not None, "invalid checkout source SHA")
    require(re.fullmatch(r"[1-9][0-9]*", run_id) is not None, "invalid producer run ID")
    require(type(attempt) is int and attempt > 0, "invalid producer attempt")
    require(re.fullmatch(r"[1-9][0-9]*", job_id) is not None, "invalid producer job ID")
    return ({"repository": "azurekiln2333/qflistudio-cpp", "sha": source_sha},
            {"runId": run_id, "attempt": attempt, "jobId": job_id})


def check_binding(profile: dict, abi: str, source: dict, producer: dict) -> None:
    require(profile.get("schema") == "gate-d-input-profile/1" and
            profile.get("diagnosticOnly") is True and profile.get("abi") == abi,
            f"invalid input-profile identity: {abi}")
    require(profile.get("source") == source, f"input-profile source differs from actual checkout: {abi}")
    current = profile.get("producer")
    require(isinstance(current, dict) and current.get("runId") == producer["runId"] and
            current.get("attempt") == producer["attempt"] and
            isinstance(current.get("jobId"), str) and re.fullmatch(r"[1-9][0-9]*", current["jobId"]),
            f"input-profile run/attempt/job identity is missing or mismatched: {abi}")
    require(profile.get("observedLinkerReads") is None, "static profile cannot supply observed reads")


def inspect_native(path: Path, abi: str, role: str) -> dict:
    # Reuse the unchanged production PIE/shared inspector only for actual
    # executables/runtime. CRT/stub diagnostic rows NEVER enter that API.
    module_path = REPO / "native/toolchain/stage-android-extension.py"
    spec = importlib.util.spec_from_file_location("gate_d_existing_elf", module_path)
    require(spec is not None and spec.loader is not None, "missing approved ELF inspector")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, raw = read_regular(path, retain=True)
    try:
        return module.inspect_elf(raw, abi, role, name=str(path))
    except ValueError as error:
        raise InputError(f"approved native ELF validation failed: {error}") from error


def dynamic_summary(profile: dict, label: str) -> dict:
    require(isinstance(profile, dict) and isinstance(profile.get("needed"), list) and
            isinstance(profile.get("rpath"), list) and isinstance(profile.get("runpath"), list),
            f"missing typed dynamic profile: {label}")
    require(all(isinstance(name, str) and name in {"libc.so", "libm.so", "libdl.so", "liblog.so", "libc++_shared.so"}
                for name in profile["needed"]), f"undeclared/private native dependency: {label}")
    require(not profile["rpath"] and not profile["runpath"], f"native runtime search path is forbidden: {label}")
    soname = profile.get("soname")
    require(soname is None or (isinstance(soname, str) and not soname.startswith("libqfli_link_")),
            f"approved executable/runtime cannot shadow a private link-only basename: {label}")
    return {key: profile.get(key) for key in ("needed", "soname", "rpath", "runpath")}


def stream_identity(source, expected_size: int, maximum: int = MAX_FILE_BYTES) -> dict:
    digest = hashlib.sha256()
    size = 0
    while block := source.read(CHUNK):
        size += len(block)
        require(size <= maximum and size <= expected_size, "ZIP member exceeds declared bound")
        digest.update(block)
    require(size == expected_size, "ZIP member shorter than declared size")
    return {"size": size, "sha256": digest.hexdigest()}


def check_resources(path: Path, profile: dict, package: Path, abi: str) -> None:
    expected = profile.get("resourceMembers")
    require(isinstance(expected, list) and 0 < len(expected) <= MAX_ENTRIES,
            "resourceMembers must inventory the complete original ZIP")
    inventory = {}
    for row in expected:
        require(isinstance(row, dict), "invalid resource member row")
        name = relative_path(row.get("path"))
        require(name not in inventory, f"duplicate resource member: {name}")
        inventory[name] = row
    with zipfile.ZipFile(path) as archive:
        members = zip_members(archive)
        require({item.filename for item in members} == set(inventory),
                f"original ZIP/member profile inventory mismatch: {abi}")
        for item in members:
            with archive.open(item) as member:
                current = stream_identity(member, item.file_size)
            same_bytes(current, inventory[item.filename], item.filename)
    # Re-read the complete source ZIP after scanning; mutation cannot be hidden
    # by matching only the extracted profile or copied native-inputs.
    same_bytes(descriptor(path), profile["resourceZip"], f"original ZIP {abi}")
    for key in ("buildManifest", "checksumInventory"):
        record = profile["producer"].get(key)
        require(isinstance(record, dict), f"profile lacks producer {key}")
        same_bytes(descriptor(inside(package, record.get("path"))), record, f"{abi} {key}")


def fresh_output(path: Path, roots: list[Path]) -> Path:
    require(path.is_absolute() and not path.exists() and not path.is_symlink(),
            "output must be an absent absolute directory")
    for root in roots:
        require(path != root and root not in path.parents and path not in root.parents,
                "stage output and source directories must be disjoint")
    # The hosted owner supplies an existing parent. Never create a source tree
    # or follow a symlink to obtain a writable generated input root.
    directory(path.parent)
    path.mkdir()
    return path


def implementation_inventory() -> list[dict]:
    names = [
        "tool/ci/gate_d/stage_apk.py", "tool/ci/gate_d/collect_inputs.py", "tool/ci/gate_d/acquire.py",
        "tool/ci/gate_d/gate_d_input_package.py", "tool/ci/gate_d/gate_d_input_formats.py",
        "native/toolchain/stage-android-extension.py", "tool/ci/check_android_extension_apk.py",
        "native/toolchain/android-toolchain-driver.c", "native/toolchain/android-toolchain-driver-files.c",
        "native/toolchain/android-toolchain-driver-private.h", "native/toolchain/android-toolchain-driver-sha256.c",
        "native/toolchain/android-toolchain-driver-sha256.h", "native/toolchain/android-toolchain-events.c",
        "native/toolchain/android-toolchain-events.h", "native/toolchain/android-toolchain-request.c",
        "native/toolchain/android-toolchain-request.h", "native/toolchain/package-android-llvm.ps1",
        "android/toolchain-diagnostics/settings.gradle.kts",
        "android/toolchain-diagnostics/build.gradle.kts",
        "android/toolchain-diagnostics/src/main/AndroidManifest.xml",
    ]
    for root in (REPO / "native/toolchain/gate_d", REPO / "android/toolchain-diagnostics/src/main/java"):
        require(root.is_dir(), f"missing diagnostic implementation source directory: {root}")
        names.extend(item.relative_to(REPO).as_posix() for item in sorted(root.rglob("*")) if item.is_file())
    subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", "--", *sorted(set(names))],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(REPO), "diff", "--exit-code", "HEAD", "--", *sorted(set(names))],
                   check=True, capture_output=True)
    result = []
    for name in sorted(set(names)):
        path = inside(REPO, name)
        result.append({"path": name, **read_regular(path)[0]})
    return result


def stage(inputs: dict[str, Path], packages: dict[str, Path], diagnostics: Path,
          output: Path, source: dict, producer: dict) -> dict:
    profiles, origins, members, drivers, static = {}, [], [], [], []
    # Full original packages must pass p5's safe/current inventory contract,
    # rather than trusting arbitrary extraction results or a historical path.
    for abi in ABIS:
        inspect_package(packages[abi], abi)
        profile, original = read_json(inputs[abi] / "input-profile.json", maximum=MAX_INPUT_PROFILE_BYTES)
        check_binding(profile, abi, source, producer)
        profiles[abi] = profile
        origins.append({"abi": abi, **original, "source": profile["source"], "producer": profile["producer"]})
    implementation = implementation_inventory()
    diagnostic_tools = LlvmTools()
    output = fresh_output(output, list(inputs.values()) + list(packages.values()) + [diagnostics])

    def copy_member(original: Path, target: str, expected: dict, *, abi: str | None = None,
                    role: str | None = None, archive_origin: dict | None = None) -> None:
        same_bytes(expected, expected, target)
        destination = inside(output, target)
        destination.parent.mkdir(parents=True, exist_ok=True)
        limit = MAX_INPUT_PROFILE_BYTES if target.startswith("assets/gate-d/input-profiles/") else MAX_FILE_BYTES
        metadata, _ = read_regular(original, maximum=limit, destination=destination)
        same_bytes(metadata, expected, target, maximum=limit)
        row = {"path": target, "apkPath": target.replace("jniLibs/", "lib/", 1) if target.startswith("jniLibs/") else target,
               **metadata, "origin": {"path": str(original.absolute()), **metadata}}
        if abi is not None:
            row["abi"] = abi
        if role is not None:
            row["role"] = role
        if archive_origin is not None:
            row["archiveOrigin"] = archive_origin
        members.append(row)

    for abi in ABIS:
        profile, package, input_root = profiles[abi], packages[abi], inputs[abi]
        zip_row = profile.get("resourceZip")
        require(isinstance(zip_row, dict) and zip_row.get("path") == f"assets/qfli_toolchain/{abi}.zip",
                "resource ZIP path must be the original app package path")
        resource_zip = inside(package, zip_row["path"])
        same_bytes(descriptor(resource_zip), zip_row, zip_row["path"])
        check_resources(resource_zip, profile, package, abi)
        copy_member(resource_zip, zip_row["path"], zip_row, abi=abi, role="original-resource-zip")
        original_profile = next(row for row in origins if row["abi"] == abi)
        copy_member(input_root / "input-profile.json", f"assets/gate-d/input-profiles/{abi}.json",
                    original_profile, abi=abi, role="input-profile")
        native_rows = rows_by_file(profile.get("nativeFiles"), set(NATIVE), f"nativeFiles {abi}")
        for filename, expected_role in NATIVE.items():
            row = native_rows[filename]
            require(row.get("abi") == abi and row.get("role") == expected_role and
                    row.get("path") == f"jniLibs/{abi}/{filename}", "invalid original native mapping")
            original = inside(package, row["path"])
            same_bytes(descriptor(original), row, filename)
            facts = inspect_native(original, abi, expected_role)
            summary = dynamic_summary(row.get("profile"), filename)
            require(facts["neededLibraries"] == sorted(summary["needed"]), "ELF/profile dependency mismatch")
            static.append({"abi": abi, "file": filename, "role": expected_role, "profile": facts, "dynamic": summary})
            copy_member(original, row["path"], row, abi=abi, role=expected_role)
        link_rows = rows_by_file(profile.get("linkInputs"), set(LINKS), f"linkInputs {abi}")
        resource_rows = {row["path"]: row for row in profile["resourceMembers"]}
        for filename, (original_name, role, format_name) in LINKS.items():
            row = link_rows[filename]
            name = f"sysroot/usr/lib/{TRIPLES[abi]}/21/{original_name}"
            require(row.get("abi") == abi and row.get("api") == 21 and row.get("triple") == TRIPLES[abi] and
                    row.get("role") == role and row.get("format") == format_name and
                    row.get("path") == name and row.get("outputPath") == f"native-inputs/{filename}",
                    f"invalid diagnostic-only original link mapping: {abi} {filename}")
            require(isinstance(row.get("profile"), dict) and name in resource_rows,
                    f"missing original link profile/member: {name}")
            header = row["profile"].get("header", {})
            require(header.get("eType") == (1 if format_name == "elf-rel" else 3) and
                    header.get("machine") == (183 if abi == "arm64-v8a" else 62),
                    "diagnostic original link input ABI/type mismatch")
            require(not row["profile"].get("rpath") and not row["profile"].get("runpath"),
                    "link-only row cannot add a runtime search path")
            same_bytes(row, resource_rows[name], f"original resource/link copy {name}")
            original = inside(input_root, row["outputPath"])
            same_bytes(descriptor(original), row, filename)
            copy_member(original, f"jniLibs/{abi}/{filename}", row, abi=abi, role=role,
                        archive_origin={"path": str(resource_zip), "member": name, **{key: row[key] for key in ("size", "sha256")}})
        diagnostic_root = directory(diagnostics / abi)
        require({item.name for item in diagnostic_root.iterdir()} == set(DIAGNOSTICS),
                f"diagnostic artifact directory must contain exactly three original executables: {abi}")
        for filename, role in DIAGNOSTICS.items():
            original = diagnostic_root / filename
            metadata = descriptor(original)
            facts = inspect_native(original, abi, "pie")
            dynamic = dynamic_summary(diagnostic_tools.elf(original, abi), filename)
            require(facts["neededLibraries"] == sorted(dynamic["needed"]), "diagnostic ELF inspector disagreement")
            static.append({"abi": abi, "file": filename, "role": role, "profile": facts, "dynamic": dynamic})
            copy_member(original, f"jniLibs/{abi}/{filename}", metadata, abi=abi, role=role)
            drivers.append({"file": filename, "abi": abi, "role": role,
                            "size": metadata["size"], "sha256": metadata["sha256"]})
    driver_profile = {"schema": "gate-d-driver-profile/1", "diagnosticOnly": True,
                      "source": source, "producer": producer, "files": drivers}
    driver_target = "assets/gate-d/driver-profile.json"
    destination = inside(output, driver_target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as writer:
        writer.write(json_bytes(driver_profile))
    members.append({"path": driver_target, "apkPath": driver_target, **read_regular(destination)[0],
                    "origin": None, "generatedFrom": "original diagnostic files bound by this stage record"})
    require(sum(row["size"] for row in members) <= MAX_STAGE_BYTES, "diagnostic stage exceeds decoded byte cap")
    record = {
        "schema": "gate-d-stage-evidence/1", "diagnosticOnly": True, "applicationId": PACKAGE,
        "source": source, "producer": producer, "producerJobBinding": "caller-supplied",
        "inputProfiles": origins, "implementation": implementation,
        "members": sorted(members, key=lambda row: row["path"]), "nativeProfiles": static,
        "diagnosticInspectionTools": diagnostic_tools.description,
        "observedLinkerReads": None, "deviceEvidence": None,
        "nextUidVerified": False, "productionEligible": False, "limitations": LIMITATIONS,
    }
    with (output / "stage-evidence.json").open("xb") as writer:
        writer.write(json_bytes(record))
    return record


def tree_inventory(root: Path) -> set[str]:
    result = set()
    for current, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            path = Path(current) / name
            no_symlink_path(path, directory=name in directories)
            if name in files:
                result.add(relative_path(path.relative_to(root).as_posix()))
            require(len(result) <= MAX_ENTRIES, "staged inventory exceeds entry cap")
    return result


def verify(stage_root: Path, apk: Path, output: Path) -> dict:
    record, stage_descriptor = read_json(stage_root / "stage-evidence.json")
    require(record.get("schema") == "gate-d-stage-evidence/1" and record.get("diagnosticOnly") is True and
            record.get("applicationId") == PACKAGE, "invalid diagnostic stage record")
    require(record.get("source", {}).get("repository") == "azurekiln2333/qflistudio-cpp", "wrong stage source repository")
    require(record.get("nextUidVerified") is False and record.get("productionEligible") is False,
            "diagnostic stage cannot assert production or Next-UID acceptance")
    identity(record["source"]["sha"], record["producer"]["runId"], record["producer"]["attempt"], record["producer"]["jobId"])
    require(isinstance(record.get("members"), list) and len(record["members"]) <= MAX_ENTRIES,
            "invalid staged-member inventory")
    require(sum(row["size"] for row in record["members"]) <= MAX_STAGE_BYTES, "stage record exceeds decoded byte cap")
    expected = {}
    for row in record["members"]:
        target = relative_path(row["path"])
        require(target not in expected and (target.startswith("jniLibs/") or target.startswith("assets/")),
                "duplicate/unexpected staged member")
        require(row["apkPath"] == (target.replace("jniLibs/", "lib/", 1) if target.startswith("jniLibs/") else target),
                "stage record cannot retarget an APK member")
        same_bytes(descriptor(inside(stage_root, target), maximum=MAX_INPUT_PROFILE_BYTES), row, target)
        origin = row.get("origin")
        if origin is not None:
            require(isinstance(origin, dict) and Path(origin["path"]).is_absolute(), "unbound original path")
            same_bytes(descriptor(Path(origin["path"]), maximum=MAX_INPUT_PROFILE_BYTES), row, f"independent original {target}")
            same_bytes(origin, row, f"stage/original record {target}")
        else:
            require(target == "assets/gate-d/driver-profile.json", "only the independent driver profile is generated")
        archive_origin = row.get("archiveOrigin")
        if archive_origin is not None:
            archive_path = Path(archive_origin["path"])
            no_symlink_path(archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                members = {member.filename: member for member in zip_members(archive)}
                name = relative_path(archive_origin["member"])
                require(name in members, "original link member disappeared")
                member = members[name]
                with archive.open(member) as reader:
                    same_bytes(stream_identity(reader, member.file_size), row, f"independent ZIP link member {name}")
        expected[target] = row
    require(tree_inventory(stage_root) == set(expected) | {"stage-evidence.json"},
            "stage contains undeclared/missing regular files")
    original_names = set(NATIVE) | set(LINKS) | set(DIAGNOSTICS)
    for abi in ABIS:
        require({name for name in expected if name.startswith(f"jniLibs/{abi}/")} ==
                {f"jniLibs/{abi}/{name}" for name in original_names}, "stage must contain exactly twelve native files per ABI")
    expected_assets = {f"assets/gate-d/input-profiles/{abi}.json" for abi in ABIS} | {
        f"assets/qfli_toolchain/{abi}.zip" for abi in ABIS} | {"assets/gate-d/driver-profile.json"}
    require({name for name in expected if name.startswith("assets/")} == expected_assets,
            "unexpected diagnostic assets")
    for abi in ABIS:
        profile, _ = read_json(stage_root / f"assets/gate-d/input-profiles/{abi}.json", maximum=MAX_INPUT_PROFILE_BYTES)
        check_binding(profile, abi, record["source"], record["producer"])
        rows = rows_by_file(profile["nativeFiles"], set(NATIVE), abi)
        rows.update(rows_by_file(profile["linkInputs"], set(LINKS), abi))
        for filename, row in rows.items():
            same_bytes(expected[f"jniLibs/{abi}/{filename}"], row, f"profile/native {abi} {filename}")
        same_bytes(expected[f"assets/qfli_toolchain/{abi}.zip"], profile["resourceZip"], f"profile/resource {abi}")
    driver_profile, _ = read_json(stage_root / "assets/gate-d/driver-profile.json")
    require(driver_profile.get("schema") == "gate-d-driver-profile/1" and driver_profile.get("diagnosticOnly") is True and
            driver_profile.get("source") == record["source"] and driver_profile.get("producer") == record["producer"],
            "driver profile source/producer differs")
    require(isinstance(driver_profile.get("files"), list) and len(driver_profile["files"]) == 6,
            "driver profile must contain exactly six real artifact rows")
    driver_keys = set()
    for row in driver_profile["files"]:
        key = (row.get("abi"), row.get("file"))
        require(key[0] in ABIS and key[1] in DIAGNOSTICS and key not in driver_keys and
                row.get("role") == DIAGNOSTICS[key[1]], "driver profile row mismatch")
        driver_keys.add(key)
        same_bytes(row, expected[f"jniLibs/{key[0]}/{key[1]}"], "driver profile/artifact")
    apk_descriptor = descriptor(apk, maximum=MAX_APK_BYTES)
    inventory, merged_manifest = apk_inventory(apk, {row["apkPath"]: row for row in expected.values()})
    same_bytes(descriptor(apk, maximum=MAX_APK_BYTES), apk_descriptor, "APK verification subject changed", maximum=MAX_APK_BYTES)
    same_bytes(descriptor(stage_root / "stage-evidence.json"), stage_descriptor, "stage record changed during verification")
    result = {
        "schema": "gate-d-apk-evidence/1", "diagnosticOnly": True, "status": "passed",
        "applicationId": PACKAGE, "source": record["source"], "producer": record["producer"],
        "stageEvidence": stage_descriptor, "apk": apk_descriptor, "members": inventory,
        "manifest": merged_manifest,
        "abis": list(ABIS), "nativeFilesPerAbi": 12, "originalBytesVerified": True,
        "arm64Evidence": "build-static-packaging-only", "deviceEvidence": None,
        "observedLinkerReads": None, "nextUidVerified": False, "productionEligible": False,
        "limitations": LIMITATIONS + ["APK debug-signature identity is a separate hosted Android signing-tool check."],
    }
    require(output.is_absolute() and not output.exists() and not output.is_symlink(), "verification output must be a fresh absolute file")
    directory(output.parent)
    with output.open("xb") as writer:
        writer.write(json_bytes(result))
    return result


def manifest_identity(raw: bytes) -> dict:
    spec = importlib.util.spec_from_file_location(
        "gate_d_existing_apk", REPO / "tool/ci/check_android_extension_apk.py")
    require(spec is not None and spec.loader is not None, "missing binary Android manifest reader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        root = module.parse_binary_xml(raw)
    except ValueError as error:
        raise InputError(f"diagnostic manifest could not be decoded: {error}") from error

    def attribute(element, name: str, namespace: str = module.ANDROID_NS):
        item = element.attribute(name, namespace)
        return None if item is None else item.value

    require(attribute(root, "package", "") == PACKAGE, "wrong diagnostic APK package")
    applications = [child for child in root.children if child.name == "application"]
    instrumentation = [child for child in root.children if child.name == "instrumentation"]
    require(len(applications) == 1 and len(instrumentation) == 1,
            "diagnostic APK needs exactly one application and one instrumentation")
    app, runner = applications[0], instrumentation[0]
    for name, expected in (("extractNativeLibs", True), ("debuggable", True), ("testOnly", True), ("allowBackup", False)):
        require(attribute(app, name) is expected, f"diagnostic application {name} mismatch")
    require(attribute(runner, "name") in (".GateDInstrumentation", PACKAGE + ".GateDInstrumentation") and
            attribute(runner, "targetPackage") == PACKAGE, "wrong same-app instrumentation component")
    forbidden = {"activity", "activity-alias", "service", "receiver", "provider", "uses-permission", "permission", "meta-data"}
    require(not any(element.name in forbidden for element in root.walk()),
            "diagnostic APK cannot contain production components, permissions or toolchain metadata")
    sdk = [child for child in root.children if child.name == "uses-sdk"]
    require(len(sdk) == 1 and attribute(sdk[0], "minSdkVersion") == 24 and
            attribute(sdk[0], "targetSdkVersion") == 36, "diagnostic SDK contract mismatch")
    return {"packageName": PACKAGE, "instrumentation": PACKAGE + "/.GateDInstrumentation",
            "extractNativeLibs": True, "debuggable": True, "testOnly": True,
            "minSdk": 24, "targetSdk": 36}


def apk_inventory(apk: Path, expected: dict[str, dict]) -> tuple[list[dict], dict]:
    before = descriptor(apk, maximum=MAX_APK_BYTES)
    result, found = [], set()
    with zipfile.ZipFile(apk) as archive:
        entries = archive.infolist()
        require(len(entries) <= MAX_ENTRIES, "APK exceeds entry limit")
        seen, regular = set(), set()
        decoded = 0
        for entry in entries:
            require(entry.filename == entry.orig_filename, "NUL-truncated APK member")
            name = relative_path(entry.filename[:-1] if entry.is_dir() else entry.filename)
            require(name not in seen, f"duplicate APK member: {name}")
            seen.add(name)
            mode = stat.S_IFMT((entry.external_attr >> 16) & 0xffff)
            require(mode in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG), "special/symlink APK member")
            require(not entry.flag_bits & 1 and entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "encrypted or unsupported APK member")
            decoded += entry.file_size
            limit = MAX_INPUT_PROFILE_BYTES if name.startswith("assets/gate-d/input-profiles/") else MAX_FILE_BYTES
            require(0 <= entry.file_size <= limit and decoded <= MAX_APK_DECODED_BYTES, "APK decoded byte limit exceeded")
            if entry.is_dir():
                require(entry.file_size == 0, "nonempty APK directory")
                continue
            regular.add(name)
            with archive.open(entry) as reader:
                current = stream_identity(reader, entry.file_size, maximum=limit)
            if name.startswith(("lib/", "assets/")):
                require(name in expected, f"unexpected native/asset APK payload: {name}")
                same_bytes(current, expected[name], f"original/stage/APK {name}")
                found.add(name)
                if name.startswith("lib/"):
                    require(entry.compress_type == zipfile.ZIP_DEFLATED, "native APK bytes must use extraction packaging")
            result.append({"path": name, **current})
        for name in seen:
            parts = name.split("/")
            require(not any("/".join(parts[:index]) in regular for index in range(1, len(parts))),
                    f"APK file/ancestor collision: {name}")
        require(found == set(expected), "APK omitted declared staged payload")
        require("AndroidManifest.xml" in seen and "classes.dex" in seen, "diagnostic APK lacks manifest or instrumentation code")
        manifest_entry = archive.getinfo("AndroidManifest.xml")
        require(manifest_entry.file_size <= 4 << 20, "diagnostic manifest exceeds byte cap")
        merged_manifest = manifest_identity(archive.read(manifest_entry))
    same_bytes(descriptor(apk, maximum=MAX_APK_BYTES), before, "APK changed during verification", maximum=MAX_APK_BYTES)
    return sorted(result, key=lambda row: row["path"]), merged_manifest


def hosted_guard() -> None:
    require(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "Gate D staging/verification runs only on GitHub-hosted Actions runners")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("stage")
    build.add_argument("--input-dir", action="append", required=True)
    build.add_argument("--packages-dir", action="append", required=True)
    build.add_argument("--diagnostics-dir", type=Path, required=True)
    build.add_argument("--source-sha", required=True)
    build.add_argument("--run-id", required=True)
    build.add_argument("--run-attempt", type=int, required=True)
    build.add_argument("--job-id", required=True)
    build.add_argument("--output-dir", type=Path, required=True)
    check = commands.add_parser("verify")
    check.add_argument("--stage-dir", type=Path, required=True)
    check.add_argument("--apk", type=Path, required=True)
    check.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        hosted_guard()
        if args.command == "stage":
            source, producer = identity(args.source_sha, args.run_id, args.run_attempt, args.job_id)
            checkout = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=True,
                                      capture_output=True, text=True).stdout.strip()
            require(checkout == source["sha"] == os.environ.get("GITHUB_SHA"),
                    "source SHA must equal actual checkout and GITHUB_SHA")
            result = stage(abi_directories(args.input_dir), abi_directories(args.packages_dir),
                           directory(args.diagnostics_dir), args.output_dir, source, producer)
        else:
            result = verify(directory(args.stage_dir), no_symlink_path(args.apk), args.output)
        print(json.dumps({"schema": result["schema"], "diagnosticOnly": True,
                          "status": "passed", "nextUidVerified": False, "productionEligible": False}, sort_keys=True))
        return 0
    except (InputError, OSError, ValueError, KeyError, TypeError, MemoryError, RecursionError,
            zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Gate D {args.command} rejected: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
