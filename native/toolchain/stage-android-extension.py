#!/usr/bin/env python3
"""Stage the generated Android C++ extension input tree.

The input inventory is an owner-local handoff, not a release or candidate
record.  It must contain exactly two ABI records and two driver records:

```
{
  "sourceSha": "<40 lowercase hex>",
  "runId": 123,
  "runAttempt": 1,
  "capabilitiesPath": "/host/generated/capabilities.json",
  "metadata": {
    "protocol": "qfli-toolchain/1",
    "language": "cpp",
    "version": "1.0.0",
    "actions": "[...]",
    "commands": "{}",
    "assets_version": "1",
    "manifest": "qfli-toolchain/manifest.json"
  },
  "manifest": { ... frozen manifest fields ... },
  "abis": [ ... ],
  "drivers": [ ... ],
  "assets": [ ... ]
}
```

Each ABI/driver record carries ``artifact`` (``id`` and SHA-256 ``digest``),
``sourceSha``, ``runId``, ``runAttempt``, an absolute ``sourceRoot`` and
regular-file members.  A member carries a relative ``source`` path, original
``memberPath``, positive ``size``, lowercase ``sha256`` and expected ``kind``.
Asset rows additionally carry ``path`` and a source descriptor.  All source
bytes are re-hashed while staging; archive members are inspected for ELF
payloads before any selected member is copied.

The output directory is an explicit absolute generated Gradle input root.  It
contains only ``jniLibs/``, ``assets/`` and ``res/``.  Provenance is written to
a separate explicit directory and is never used as a Gradle source directory.
No LLVM build, artifact lookup, or cross-run fallback is performed here.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
from typing import Any, Iterable, Mapping, Sequence
from xml.sax.saxutils import escape as xml_escape
import zipfile


ABIS = ("arm64-v8a", "x86_64")
MACHINES = {"arm64-v8a": 183, "x86_64": 62}
PAGE_SIZE = 16 * 1024
ANDROID_INTERPRETER = "/system/bin/linker64"
SYSTEM_NEEDED = frozenset(("libc.so", "libm.so", "libdl.so", "liblog.so"))
ALLOWED_NEEDED = SYSTEM_NEEDED | {"libc++_shared.so"}
MAX_ASSET_BYTES = 2147483648
MAX_ASSET_FILES = 100000
ZIP_READ_CHUNK_BYTES = 64 * 1024
PIE_ROLES = frozenset(("driver", "command", "cli", "compiler", "linker", "executor"))
SHARED_ROLES = frozenset(("runtime", "shared", "dependency"))
ELF_MAGIC = b"\x7fELF"
ET_DYN = 3
PT_LOAD = 1
PT_DYNAMIC = 2
PT_INTERP = 3
PF_X = 1
DT_NULL = 0
DT_NEEDED = 1
DT_STRTAB = 5
DT_STRSZ = 10
DT_TEXTREL = 22
DT_FLAGS = 30
DT_FLAGS_1 = 0x6FFFFFFB
DF_TEXTREL = 0x4
DF_1_PIE = 0x08000000

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ARCHIVE_ID = re.compile(r"[\x21-\x7e]{1,64}")
VERSION_NAME = re.compile(r"^[0-9][A-Za-z0-9._-]{0,63}$")


class StageError(ValueError):
    """A deterministic input or staging contract failure."""


def _fail(message: str) -> None:
    raise StageError(message)


def _require(condition: bool, message: str) -> None:
    if not condition:
        _fail(message)


def _positive_int(value: Any, name: str) -> int:
    _require(isinstance(value, int) and not isinstance(value, bool) and value > 0,
             f"{name} must be a positive integer")
    return value


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_hash(value: Any, name: str) -> str:
    _require(isinstance(value, str) and HEX64.fullmatch(value) is not None,
             f"{name} must be 64 lowercase hexadecimal characters")
    return value


def _require_source_sha(value: Any, name: str = "sourceSha") -> str:
    _require(isinstance(value, str) and HEX40.fullmatch(value) is not None,
             f"{name} must be 40 lowercase hexadecimal characters")
    return value


def _artifact_identity(record: Mapping[str, Any], label: str) -> dict[str, str]:
    artifact = record.get("artifact")
    if not isinstance(artifact, Mapping):
        artifact = {}
    artifact_id = artifact.get("id", record.get("artifactId"))
    digest = artifact.get("digest", record.get("artifactDigest"))
    _require(not isinstance(artifact_id, bool) and
             isinstance(artifact_id, (str, int)) and
             re.fullmatch(r"[1-9][0-9]*", str(artifact_id)) is not None,
             f"{label} artifact id must be a canonical positive decimal")
    if isinstance(digest, str) and digest.startswith("sha256:"):
        digest = digest[7:]
    _require_hash(digest, f"{label} artifact digest")
    if "artifactId" in record:
        _require(str(record["artifactId"]) == str(artifact_id),
                 f"{label} has conflicting artifact ID aliases")
    if "artifactDigest" in record:
        alias = record["artifactDigest"]
        if isinstance(alias, str):
            alias = alias.removeprefix("sha256:")
        _require(alias == digest, f"{label} has conflicting artifact digest aliases")
    return {"id": str(artifact_id), "digest": digest}


def _identity(record: Mapping[str, Any], label: str) -> dict[str, Any]:
    artifact = record.get("artifact")
    if not isinstance(artifact, Mapping):
        artifact = {}
    source_sha = record.get("sourceSha", artifact.get("sourceSha"))
    source_sha = _require_source_sha(source_sha, f"{label}.sourceSha")
    run_id = record.get("runId", artifact.get("runId"))
    run_attempt = record.get("runAttempt", artifact.get("runAttempt"))
    for key, value in (("sourceSha", source_sha), ("runId", run_id),
                       ("runAttempt", run_attempt)):
        if key in artifact:
            _require(artifact[key] == value,
                     f"{label} has conflicting {key} aliases")
    return {
        "sourceSha": source_sha,
        "runId": _positive_int(run_id, f"{label}.runId"),
        "runAttempt": _positive_int(run_attempt, f"{label}.runAttempt"),
        "artifact": _artifact_identity(record, label),
    }


def _records(value: Any, name: str) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        result = []
        for key, item in value.items():
            _require(isinstance(item, Mapping), f"{name}[{key!r}] must be an object")
            result.append({**item, "abi": key})
        return result
    _require(isinstance(value, list), f"{name} must be an array or ABI object")
    _require(all(isinstance(item, Mapping) for item in value),
             f"{name} must contain only objects")
    return list(value)


def _relative_path(value: Any, name: str, *, max_bytes: int = 4096) -> str:
    _require(isinstance(value, str) and value != "", f"{name} must be a nonempty path")
    _require("\\" not in value and "\x00" not in value,
             f"{name} must use forward slashes and contain no NUL")
    _require(not value.startswith("/") and not re.match(r"^[A-Za-z]:", value),
             f"{name} must be relative")
    _require(len(value.encode("utf-8")) <= max_bytes, f"{name} is too long")
    parts = value.split("/")
    _require(all(part not in ("", ".", "..") for part in parts),
             f"{name} contains an empty, dot or parent component")
    _require(not any(any(ord(char) < 32 or ord(char) == 127 or char == ":"
                        for char in part) for part in parts),
             f"{name} contains a control character")
    return "/".join(parts)


def _absolute_directory(value: Any, name: str) -> Path:
    _require(isinstance(value, str) and value, f"{name} is required")
    path = Path(value)
    _require(path.is_absolute(), f"{name} must be absolute")
    _require(path.exists() and path.is_dir() and not path.is_symlink(),
             f"{name} must be a regular directory")
    return path.resolve()


def _source_path(root: Path, relative: str, name: str) -> Path:
    relative = _relative_path(relative, name)
    candidate = root
    for component in relative.split("/"):
        candidate /= component
        _require(not candidate.is_symlink(), f"{name} must not traverse a symlink")
    path = candidate.resolve(strict=False)
    try:
        path.relative_to(root)
    except ValueError:
        _fail(f"{name} escapes sourceRoot")
    _require(path.is_file() and not path.is_symlink(),
             f"{name} must identify a regular file")
    return path


def _member_list(record: Mapping[str, Any], label: str) -> list[Mapping[str, Any]]:
    members = record.get("members")
    if members is None and isinstance(record.get("member"), Mapping):
        members = [record["member"]]
    _require(isinstance(members, list) and members,
             f"{label}.members must be a nonempty array")
    _require(all(isinstance(item, Mapping) for item in members),
             f"{label}.members must contain objects")
    return list(members)


def _normalize_member(
    member: Mapping[str, Any],
    *,
    abi: str,
    source_root: Path,
    identity: Mapping[str, Any],
    label: str,
    default_role: str | None = None,
    fixed_destination: str | None = None,
) -> dict[str, Any]:
    source = member.get("source", member.get("path"))
    source = _relative_path(source, f"{label}.source")
    member_path = member.get("memberPath", member.get("archiveMember", source))
    member_path = _relative_path(member_path, f"{label}.memberPath")
    file_name = Path(source).name
    _require(file_name.startswith("lib") and file_name.endswith(".so"),
             f"{label}.source must name a lib*.so native member")
    expected_size = member.get("size")
    expected_hash = member.get("sha256", member.get("rawSha256"))
    _require(isinstance(expected_size, int) and expected_size > 0,
             f"{label}.size must be positive")
    expected_hash = _require_hash(expected_hash, f"{label}.sha256")
    kind = member.get("kind")
    _require(kind in ("pie", "shared"), f"{label}.kind must be pie or shared")
    role = member.get("role", default_role)
    _require(isinstance(role, str) and role, f"{label}.role is required")
    if role in PIE_ROLES:
        _require(kind == "pie", f"{label}.role {role} requires kind pie")
    elif role in SHARED_ROLES:
        _require(kind == "shared", f"{label}.role {role} requires kind shared")
    else:
        _fail(f"{label}.role is not a recognized native role")
    destination = fixed_destination or member.get(
        "destination", f"jniLibs/{abi}/{file_name}")
    destination = _relative_path(destination, f"{label}.destination")
    _require(destination == f"jniLibs/{abi}/{file_name}",
             f"{label}.destination must be jniLibs/{abi}/{file_name}")
    return {
        "abi": abi,
        "sourceRoot": str(source_root),
        "source": source,
        "memberPath": member_path,
        "file": file_name,
        "destination": destination,
        "size": expected_size,
        "sha256": expected_hash,
        "kind": kind,
        "role": role,
        "sourceArtifact": copy.deepcopy(identity["artifact"]),
        "sourceSha": identity["sourceSha"],
        "runId": identity["runId"],
        "runAttempt": identity["runAttempt"],
    }


def _same_identity(reference: Mapping[str, Any], current: Mapping[str, Any], label: str) -> None:
    for field in ("sourceSha", "runId", "runAttempt"):
        _require(current[field] == reference[field],
                 f"{label} {field} differs from the selected source/run identity")


def build_android_extension_input_inventory(
    abi_records: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
    driver_records: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]],
    expected_source_sha: str,
) -> dict[str, Any]:
    """Normalize and close the two-ABI native and driver handoff.

    This function deliberately requires source/run identity on every ABI and
    driver record. These are local consistency checks over an acquisition
    receipt; the hosted acquisition step must authenticate archive membership
    and GitHub artifact/run association before supplying these records.
    This helper does not resolve artifact names, query latest runs, or rebuild
    a missing member.
    """
    expected_source_sha = _require_source_sha(expected_source_sha)
    abi_items = _records(abi_records, "abi_records")
    driver_items = _records(driver_records, "driver_records")
    _require(len(abi_items) == 2, "exactly two ABI input records are required")
    _require(len(driver_items) == 2, "exactly two driver input records are required")
    _require({item.get("abi") for item in abi_items} == set(ABIS),
             "ABI input records must contain exactly two ABI records: arm64-v8a and x86_64")
    _require({item.get("abi") for item in driver_items} == set(ABIS),
             "driver input records must contain exactly two ABI records: arm64-v8a and x86_64")

    normalized_abis: dict[str, Any] = {}
    reference: dict[str, Any] | None = None
    seen_artifacts: set[str] = set()
    artifact_digests: dict[str, str] = {}
    seen_members: set[tuple[str, str]] = set()
    for raw in abi_items:
        abi = raw["abi"]
        identity = _identity(raw, f"abi[{abi}]")
        _require(identity["sourceSha"] == expected_source_sha,
                 f"abi[{abi}] sourceSha differs from expected sourceSha")
        if reference is None:
            reference = identity
        else:
            _same_identity(reference, identity, f"abi[{abi}]")
        artifact_key = identity["artifact"]["id"]
        _require(artifact_key not in seen_artifacts,
                 f"ABI input artifacts must be distinct: {abi}")
        seen_artifacts.add(artifact_key)
        artifact_digests[artifact_key] = identity["artifact"]["digest"]
        source_root = _absolute_directory(raw.get("sourceRoot"), f"abi[{abi}].sourceRoot")
        members = []
        for index, member in enumerate(_member_list(raw, f"abi[{abi}]")):
            normalized = _normalize_member(
                member,
                abi=abi,
                source_root=source_root,
                identity=identity,
                label=f"abi[{abi}].members[{index}]",
            )
            key = (abi, normalized["file"])
            _require(key not in seen_members, f"duplicate native member {abi}/{normalized['file']}")
            source = _source_path(source_root, normalized["source"],
                                  f"abi[{abi}].members[{index}].source")
            _require(source.stat().st_size == normalized["size"],
                     f"abi[{abi}].members[{index}] size does not match source bytes")
            _require(sha256_file(source) == normalized["sha256"],
                     f"abi[{abi}].members[{index}] SHA-256 does not match source bytes")
            seen_members.add(key)
            members.append(normalized)
        normalized_abis[abi] = {
            "abi": abi,
            "sourceRoot": str(source_root),
            "sourceArtifact": identity["artifact"],
            "sourceSha": identity["sourceSha"],
            "runId": identity["runId"],
            "runAttempt": identity["runAttempt"],
            "members": sorted(members, key=lambda item: item["file"]),
        }

    normalized_drivers: dict[str, Any] = {}
    for raw in driver_items:
        abi = raw["abi"]
        identity = _identity(raw, f"driver[{abi}]")
        _require(identity["sourceSha"] == expected_source_sha,
                 f"driver[{abi}] sourceSha differs from expected sourceSha")
        _require(reference is not None, "ABI identity reference is missing")
        _same_identity(reference, identity, f"driver[{abi}]")
        artifact_id = identity["artifact"]["id"]
        artifact_digest = identity["artifact"]["digest"]
        _require(artifact_digests.get(artifact_id, artifact_digest) == artifact_digest,
                 f"driver[{abi}] artifact ID has conflicting digests")
        artifact_digests[artifact_id] = artifact_digest
        source_root = _absolute_directory(raw.get("sourceRoot"), f"driver[{abi}].sourceRoot")
        members = _member_list(raw, f"driver[{abi}]")
        _require(len(members) == 1, f"driver[{abi}] must contain exactly one member")
        driver = _normalize_member(
            members[0],
            abi=abi,
            source_root=source_root,
            identity=identity,
            label=f"driver[{abi}].members[0]",
            default_role="driver",
            fixed_destination=f"jniLibs/{abi}/libqfli_toolchain.so",
        )
        _require(driver["file"] == "libqfli_toolchain.so",
                 f"driver[{abi}] must be libqfli_toolchain.so")
        _require(driver["kind"] == "pie", f"driver[{abi}] must be kind pie")
        _require(driver["role"] == "driver", f"driver[{abi}] must have role driver")
        driver_source = _source_path(source_root, driver["source"],
                                     f"driver[{abi}].members[0].source")
        _require(driver_source.stat().st_size == driver["size"],
                 f"driver[{abi}] size does not match source bytes")
        _require(sha256_file(driver_source) == driver["sha256"],
                 f"driver[{abi}] SHA-256 does not match source bytes")
        _require((abi, driver["file"]) not in seen_members,
                 f"driver duplicates native member {abi}/{driver['file']}")
        normalized_drivers[abi] = driver

    _require(reference is not None, "input identity is missing")
    member_claims: dict[tuple[str, str], tuple[int, str]] = {}
    records = [member for abi in normalized_abis.values() for member in abi["members"]]
    records.extend(normalized_drivers.values())
    for record in records:
        key = (record["sourceArtifact"]["id"], record["memberPath"])
        claim = (record["size"], record["sha256"])
        _require(member_claims.get(key, claim) == claim,
                 "one immutable artifact member has conflicting size or SHA-256 claims")
        member_claims[key] = claim
    return {
        "sourceSha": expected_source_sha,
        "runId": reference["runId"],
        "runAttempt": reference["runAttempt"],
        "abis": normalized_abis,
        "drivers": normalized_drivers,
    }


def _asset_rows(value: Any, name: str, expected_abi: str | None = None) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    rows = value if isinstance(value, list) else list(value.values()) if isinstance(value, Mapping) else None
    _require(rows is not None and all(isinstance(row, Mapping) for row in rows),
             f"{name} must be an array of objects")
    result = []
    for row in rows:
        row_copy = dict(row)
        if expected_abi is not None:
            row_copy.setdefault("abi", expected_abi)
        result.append(row_copy)
    return result


def _validate_asset_path(value: Any, label: str) -> str:
    return _relative_path(value, label, max_bytes=240)


def _apk_asset_path(value: Any, label: str) -> str:
    path = _relative_path(value, label, max_bytes=240)
    _require(path.startswith("qfli-toolchain/data/"),
             f"{label} must be under qfli-toolchain/data/")
    return path


def _row_kind(row: Mapping[str, Any], label: str) -> str:
    kind = row.get("kind", "file")
    _require(kind in ("file", "link"), f"{label}.kind must be file or link")
    return kind


def validate_asset_destinations(
    common_rows: Iterable[Mapping[str, Any]],
    abi_rows: Iterable[Mapping[str, Any]] | Mapping[str, Iterable[Mapping[str, Any]]],
) -> dict[str, dict[str, Mapping[str, Any]]]:
    """Validate common/ABI asset and link destinations per materialization.

    The same ABI-exclusive path may occur once in each ABI inventory because
    only one is materialized.  A common path may not collide with either ABI.
    Files and links share one namespace and both participate in prefix checks.
    """
    common = _asset_rows(list(common_rows), "common_rows")
    if isinstance(abi_rows, Mapping):
        by_abi = {
            abi: _asset_rows(rows, f"abi_rows[{abi}]")
            for abi, rows in abi_rows.items()
        }
    else:
        rows = _asset_rows(list(abi_rows), "abi_rows")
        by_abi = {abi: [] for abi in ABIS}
        for row in rows:
            abi = row.get("abi")
            _require(abi in ABIS, "ABI asset row must name arm64-v8a or x86_64")
            by_abi[abi].append(row)
    _require(set(by_abi).issubset(set(ABIS)), "unknown ABI asset inventory")

    def normalize(rows: Iterable[Mapping[str, Any]], label: str, owner: str) -> list[dict[str, Any]]:
        normalized = []
        for index, row in enumerate(rows):
            item = dict(row)
            declared_abi = item.get("abi", "common" if owner == "common" else owner)
            _require(declared_abi == owner,
                     f"{label}[{index}].abi does not match its inventory")
            item["abi"] = declared_abi
            item["path"] = _validate_asset_path(item.get("path"), f"{label}[{index}].path")
            item["kind"] = _row_kind(item, f"{label}[{index}]")
            normalized.append(item)
        return normalized

    normalized_common = normalize(common, "common_rows", "common")
    result: dict[str, dict[str, Mapping[str, Any]]] = {}
    for abi in ABIS:
        rows = normalize(by_abi.get(abi, []), f"abi_rows[{abi}]", abi)
        combined = [("common", row) for row in normalized_common] + [(abi, row) for row in rows]
        destinations: dict[str, tuple[str, Mapping[str, Any]]] = {}
        for owner, row in combined:
            path = row["path"]
            _require(path not in destinations,
                     f"asset destination collision in {abi}: {path} ({owner})")
            destinations[path] = (owner, row)
        for path in destinations:
            parts = path.split("/")
            for index in range(1, len(parts)):
                parent = "/".join(parts[:index])
                _require(parent not in destinations,
                         f"asset file/directory prefix collision in {abi}: {parent} and {path}")
        result[abi] = {path: row for path, (_, row) in destinations.items()}
    return result


def _vaddr_to_offset(loads: Sequence[Mapping[str, int]], address: int, size: int, data_size: int) -> int:
    for segment in loads:
        start = segment["vaddr"]
        end = start + segment["memsz"]
        if start <= address and address + size <= end:
            offset = segment["offset"] + (address - start)
            _require(offset + size <= data_size, "ELF virtual address is outside file bytes")
            return offset
    _fail("ELF dynamic string table is not backed by a LOAD segment")


def _elf_string(data: bytes, offset: int, limit: int, label: str) -> str:
    _require(0 <= offset < len(data), f"{label} offset is outside ELF")
    end = data.find(b"\x00", offset, min(len(data), offset + limit))
    _require(end >= 0, f"{label} is not NUL terminated")
    try:
        return data[offset:end].decode("ascii")
    except UnicodeDecodeError as error:
        raise StageError(f"{label} is not ASCII") from error


def inspect_elf(
    data: bytes,
    abi: str,
    expected_kind: str,
    expected_interpreter: str = ANDROID_INTERPRETER,
    page_size: int = PAGE_SIZE,
    *,
    name: str = "ELF",
    allowed_needed: Iterable[str] = ALLOWED_NEEDED,
) -> dict[str, Any]:
    """Inspect one ELF and prove its ABI, role, loader, entry and alignment."""
    _require(abi in ABIS, f"{name}: unsupported ABI {abi}")
    _require(expected_kind in ("pie", "shared"),
             f"{name}: expected kind must be pie or shared")
    _require(data[:4] == ELF_MAGIC, f"{name}: missing ELF magic")
    _require(len(data) >= 64 and data[4] == 2 and data[5] == 1,
             f"{name}: expected ELF64 little-endian")
    header = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
    e_type, e_machine, _, entry, phoff, _, _, _, phentsize, phnum, _, _, _ = header
    _require(e_type == ET_DYN, f"{name}: expected ET_DYN")
    _require(e_machine == MACHINES[abi], f"{name}: ELF machine does not match {abi}")
    _require(phentsize >= 56 and phoff + phentsize * phnum <= len(data),
             f"{name}: program headers are truncated")

    loads: list[dict[str, int]] = []
    interpreters: list[tuple[int, int]] = []
    dynamics: list[dict[str, int]] = []
    for index in range(phnum):
        values = struct.unpack_from("<IIQQQQQQ", data, phoff + index * phentsize)
        p_type, flags, offset, vaddr, _, filesz, memsz, align = values
        _require(offset + filesz <= len(data), f"{name}: program segment is truncated")
        if p_type == PT_LOAD:
            _require(align >= page_size and (vaddr - offset) % page_size == 0,
                     f"{name}: PT_LOAD is not {page_size}-byte aligned")
            loads.append({
                "offset": offset, "vaddr": vaddr, "filesz": filesz,
                "memsz": memsz, "align": align, "flags": flags,
            })
        elif p_type == PT_INTERP:
            interpreters.append((offset, filesz))
        elif p_type == PT_DYNAMIC:
            dynamics.append({"offset": offset, "filesz": filesz})
    _require(loads, f"{name}: no PT_LOAD segments")

    _require(dynamics, f"{name}: missing PT_DYNAMIC segment")
    _require(len(dynamics) == 1, f"{name}: multiple PT_DYNAMIC segments")

    needed: list[str] = []
    strtab_address: int | None = None
    strtab_size: int | None = None
    flags = 0
    flags_1 = 0
    textrel = False
    for dynamic in dynamics:
        _require(dynamic["filesz"] % 16 == 0, f"{name}: malformed PT_DYNAMIC")
        for offset in range(dynamic["offset"], dynamic["offset"] + dynamic["filesz"], 16):
            tag, value = struct.unpack_from("<qQ", data, offset)
            if tag == DT_NULL:
                break
            if tag == DT_NEEDED:
                needed.append(str(value))
            elif tag == DT_STRTAB:
                strtab_address = value
            elif tag == DT_STRSZ:
                strtab_size = value
            elif tag == DT_FLAGS:
                flags = value
            elif tag == DT_FLAGS_1:
                flags_1 = value
            elif tag == DT_TEXTREL:
                textrel = True
    if needed:
        _require(strtab_address is not None and strtab_size is not None,
                 f"{name}: DT_NEEDED lacks a string table")
        string_offset = _vaddr_to_offset(loads, strtab_address, strtab_size, len(data))
        needed = [_elf_string(data, string_offset + int(item), strtab_size, f"{name} DT_NEEDED")
                  for item in needed]
    _require(not textrel and not (flags & DF_TEXTREL),
             f"{name}: text relocations are forbidden")
    unexpected = sorted(set(needed) - set(allowed_needed))
    _require(not unexpected, f"{name}: unexpected DT_NEEDED {unexpected}")

    interpreter: str | None = None
    if interpreters:
        _require(len(interpreters) == 1, f"{name}: multiple PT_INTERP segments")
        offset, size = interpreters[0]
        _require(size >= 2, f"{name}: empty PT_INTERP")
        raw = data[offset:offset + size]
        _require(raw.endswith(b"\x00"), f"{name}: PT_INTERP is not NUL terminated")
        try:
            interpreter = raw[:-1].decode("ascii")
        except UnicodeDecodeError as error:
            raise StageError(f"{name}: PT_INTERP is not ASCII") from error

    executable_loads = [segment for segment in loads if segment["flags"] & PF_X]
    entry_load = next(
        (segment for segment in executable_loads
         if segment["vaddr"] <= entry < segment["vaddr"] + segment["memsz"]),
        None,
    )
    if expected_kind == "pie":
        _require(interpreter == expected_interpreter,
                 f"{name}: PIE interpreter must be {expected_interpreter}")
        _require(entry != 0 and entry_load is not None,
                 f"{name}: PIE entry must be inside an executable PT_LOAD")
        _require(bool(flags_1 & DF_1_PIE), f"{name}: missing DF_1_PIE dynamic flag")
    else:
        _require(interpreter is None, f"{name}: shared object must not have PT_INTERP")
        _require(not (flags_1 & DF_1_PIE), f"{name}: shared object carries DF_1_PIE")

    return {
        "abi": abi,
        "class": 64,
        "machine": e_machine,
        "type": "ET_DYN",
        "entry": entry,
        "interpreter": interpreter,
        "pie": bool(flags_1 & DF_1_PIE),
        "neededLibraries": sorted(needed),
        "textRelocations": False,
        "loadSegments": [
            {"offset": item["offset"], "virtualAddress": item["vaddr"],
             "alignment": item["align"], "flags": item["flags"]}
            for item in loads
        ],
        "kind": expected_kind,
        "size": len(data),
        "sha256": _sha256_bytes(data),
    }


def _read_json(path: Path, label: str) -> dict[str, Any]:
    _require(path.is_file() and not path.is_symlink(), f"{label} is missing or not regular")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StageError(f"{label} is not valid UTF-8 JSON") from error
    _require(isinstance(value, dict), f"{label} must contain an object")
    return value


def _read_bounded_file(path: Path, max_bytes: int, label: str) -> bytes:
    _require(isinstance(max_bytes, int) and not isinstance(max_bytes, bool) and
             0 <= max_bytes <= MAX_ASSET_BYTES,
             f"{label}: read limit is outside the asset data limit")
    _require(path.stat().st_size <= max_bytes,
             f"{label}: source exceeds its declared size")
    chunks = bytearray()
    with path.open("rb") as stream:
        while True:
            remaining = max_bytes - len(chunks)
            chunk = stream.read(min(ZIP_READ_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            _require(len(chunk) <= remaining,
                     f"{label}: source exceeds its read limit")
            chunks.extend(chunk)
    return bytes(chunks)


def _read_zip_member_bounded(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    remaining_budget: int,
    label: str,
    *,
    retain: bool,
    member_limit: int | None = None,
) -> tuple[int, bytes, bytes | None]:
    declared_size = info.file_size
    _require(isinstance(declared_size, int) and not isinstance(declared_size, bool) and
             declared_size >= 0,
             f"{label}: invalid declared archive member size")
    _require(isinstance(remaining_budget, int) and not isinstance(remaining_budget, bool) and
             0 <= remaining_budget <= MAX_ASSET_BYTES,
             f"{label}: remaining archive data limit is invalid")
    _require(declared_size <= remaining_budget,
             f"{label}: declared archive expansion exceeds the data limit")
    if member_limit is not None:
        _require(isinstance(member_limit, int) and not isinstance(member_limit, bool) and
                 0 <= member_limit <= MAX_ASSET_BYTES,
                 f"{label}: member read limit is invalid")
        _require(declared_size <= member_limit,
                 f"{label}: declared archive member exceeds its expected asset size")
    prefix = bytearray()
    chunks: list[bytes] | None = [] if retain else None
    actual_size = 0
    with archive.open(info, "r") as stream:
        while True:
            # Read at most one byte beyond the tightest remaining limit so a
            # stream that outgrows ZIP metadata fails closed without expanding
            # the full untrusted member.
            limits = [declared_size - actual_size,
                      remaining_budget - actual_size]
            if member_limit is not None:
                limits.append(member_limit - actual_size)
            requested = min(ZIP_READ_CHUNK_BYTES, min(limits) + 1)
            chunk = stream.read(requested)
            if not chunk:
                break
            _require(len(chunk) <= declared_size - actual_size,
                     f"{label}: actual archive expansion exceeds its declared size")
            _require(len(chunk) <= remaining_budget - actual_size,
                     f"{label}: actual archive expansion exceeds the data limit")
            if member_limit is not None:
                _require(len(chunk) <= member_limit - actual_size,
                         f"{label}: actual archive expansion exceeds its expected asset size")
            if len(prefix) < len(ELF_MAGIC):
                prefix.extend(chunk[:len(ELF_MAGIC) - len(prefix)])
            if chunks is not None:
                chunks.append(chunk)
            actual_size += len(chunk)
    _require(actual_size == declared_size,
             f"{label}: actual archive member size differs from its declaration")
    return actual_size, bytes(prefix), b"".join(chunks) if chunks is not None else None


def _read_asset_source(row: Mapping[str, Any], label: str) -> bytes:
    source = row.get("source")
    _require(isinstance(source, Mapping), f"{label}.source is required")
    source_kind = source.get("kind", source.get("type"))
    _require(source_kind in ("file", "archive"),
             f"{label}.source.kind must be file or archive")
    expected_size = row.get("size")
    _require(isinstance(expected_size, int) and not isinstance(expected_size, bool) and
             0 <= expected_size <= MAX_ASSET_BYTES,
             f"{label}.size is outside the data limit")
    root = _absolute_directory(source.get("root"), f"{label}.source.root")
    source_path = _source_path(root, source.get("path"), f"{label}.source.path")
    if source_kind == "file":
        data = _read_bounded_file(source_path, expected_size, label)
        _require(not data.startswith(ELF_MAGIC),
                 "ELF data payload rejected; sysroot/link-time stubs cannot be staged under assets/qfli-toolchain/data")
        return data
    entry_value = source.get("entry")
    entry_name = None if entry_value is None else _relative_path(
        entry_value, f"{label}.source.entry")
    _require(source_path.stat().st_size <= MAX_ASSET_BYTES,
             f"{label}: source archive exceeds the data limit")
    if entry_name is None:
        _require(source_path.stat().st_size <= expected_size,
                 f"{label}: source archive exceeds its declared size")
    try:
        with zipfile.ZipFile(source_path) as archive:
            infos = archive.infolist()
            _require(len(infos) <= MAX_ASSET_FILES,
                     f"{label}: archive entry count exceeds the asset file limit")
            names: set[str] = set()
            normalized_infos: list[tuple[str, zipfile.ZipInfo]] = []
            selected_found = entry_name is None
            declared_total = 0
            for info in infos:
                raw_name = info.filename
                normalized = _relative_path(raw_name.rstrip("/"), f"{label}: archive member")
                _require(normalized not in names, f"{label}: duplicate archive member {normalized}")
                names.add(normalized)
                if info.is_dir():
                    continue
                _require("\\" not in raw_name, f"{label}: archive member uses backslashes")
                mode = (info.external_attr >> 16) & 0o170000
                _require(mode in (0, 0o100000),
                         f"{label}: archive member is not a regular file: {normalized}")
                member_size = info.file_size
                _require(isinstance(member_size, int) and not isinstance(member_size, bool) and
                         member_size >= 0,
                         f"{label}: invalid declared archive member size")
                remaining_declared = MAX_ASSET_BYTES - declared_total
                _require(member_size <= remaining_declared,
                         f"{label}: declared archive expansion exceeds the data limit")
                declared_total += member_size
                normalized_infos.append((normalized, info))
                if entry_name is not None and normalized == entry_name:
                    _require(member_size <= expected_size,
                             f"{label}: declared archive member exceeds its expected asset size")
                    selected_found = True
            _require(selected_found,
                     f"{label}: archive member is missing: {entry_name}")
            actual_total = 0
            selected: bytes | None = None
            for normalized, info in normalized_infos:
                remaining_actual = MAX_ASSET_BYTES - actual_total
                actual_size, prefix, contents = _read_zip_member_bounded(
                    archive, info, remaining_actual, f"{label}: {normalized}",
                    retain=normalized == entry_name,
                    member_limit=expected_size if normalized == entry_name else None,
                )
                actual_total += actual_size
                _require(not prefix.startswith(ELF_MAGIC),
                         "ELF data payload rejected; sysroot/link-time stubs cannot be staged under assets/qfli-toolchain/data")
                if normalized == entry_name:
                    selected = contents
            if entry_name is None:
                return _read_bounded_file(source_path, expected_size, label)
            _require(selected is not None, f"{label}: archive member is missing: {entry_name}")
            return selected
    except zipfile.BadZipFile as error:
        raise StageError(f"{label}: source archive is invalid") from error


def _copy_checked(data: bytes, destination: Path, expected_hash: str, expected_size: int, label: str) -> str:
    _require(len(data) == expected_size, f"{label}: raw member size mismatch")
    _require(_sha256_bytes(data) == expected_hash, f"{label}: raw member SHA-256 mismatch")
    _require(not destination.exists() and not destination.is_symlink(),
             f"{label}: destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    staged_hash = sha256_file(destination)
    _require(staged_hash == expected_hash, f"{label}: copied member SHA-256 mismatch")
    _require(destination.stat().st_size == expected_size, f"{label}: copied member size mismatch")
    return staged_hash


def _metadata_xml(metadata: Mapping[str, Any]) -> str:
    names = (
        ("protocol", "qfli_toolchain_protocol"),
        ("language", "qfli_toolchain_language"),
        ("version", "qfli_toolchain_version"),
        ("actions", "qfli_toolchain_actions"),
        ("commands", "qfli_toolchain_commands"),
        ("assets_version", "qfli_toolchain_assets_version"),
        ("manifest", "qfli_toolchain_manifest"),
    )
    values: dict[str, str] = {}
    for key, _ in names:
        value = metadata.get(key)
        _require(isinstance(value, str) and value, f"metadata.{key} is required")
        _require(not any(ord(char) < 32 and char not in "\n\r\t" for char in value),
                 f"metadata.{key} contains a control character")
        _require(len(value.encode("utf-8")) <= 16384,
                 f"metadata.{key} exceeds 16 KiB")
        values[key] = value
    _require(sum(len(value.encode("utf-8")) for value in values.values()) <= 32768,
             "metadata exceeds the 32 KiB aggregate limit")

    def android_string(value: str) -> str:
        # XML decoding precedes Android's string-resource parsing. Quote the
        # whole value to preserve whitespace, then escape Android metacharacters.
        escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
                   .replace("'", "\\'").replace("\n", "\\n")
                   .replace("\r", "\\u000d").replace("\t", "\\t"))
        return xml_escape('"' + escaped + '"')

    return "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<resources>\n" + "".join(
        f'    <string name="{name}" translatable="false" formatted="false">'
        f'{android_string(values[key])}</string>\n'
        for key, name in names
    ) + "</resources>\n"


def _validate_manifest_template(template: Mapping[str, Any], capabilities: Mapping[str, Any], metadata: Mapping[str, Any]) -> None:
    _require(template.get("schema") == 1, "manifest.schema must be 1")
    _require(template.get("platform") == "android", "manifest.platform must be android")
    _require(template.get("packageName") == "com.azurekiln.qfli.cpp.toolchain",
             "manifest.packageName must identify the C++ extension")
    _require(isinstance(template.get("languages"), list) and template["languages"],
             "manifest.languages is required")
    _require(isinstance(template.get("actions"), list), "manifest.actions must be an array")
    _require(isinstance(template.get("commands"), dict), "manifest.commands must be an object")
    _require(template.get("capabilities") == capabilities,
             "manifest.capabilities differs from capabilities.json")
    _require(template.get("driver") == {"file": "libqfli_toolchain.so", "kind": "pie"},
             "manifest.driver must name the PIE driver")
    assets = template.get("assets")
    _require(isinstance(assets, dict), "manifest.assets is required")
    _require(isinstance(assets.get("version"), str) and assets["version"],
             "manifest.assets.version is required")
    for key in ("archives", "files", "links"):
        _require(isinstance(assets.get(key), list), f"manifest.assets.{key} must be an array")
    _require(metadata.get("protocol") == "qfli-toolchain/1",
             "metadata.protocol must be qfli-toolchain/1")
    _require(template.get("languages") == capabilities.get("languages"),
             "manifest.languages differs from canonical capabilities.languages")
    _require(capabilities.get("language") == "cpp" and
             capabilities.get("languages") == ["c", "cpp"],
             "C++ extension capabilities must identify cpp with languages [c, cpp]")
    _require(metadata.get("language") == capabilities["language"],
             "metadata.language must match canonical capabilities.language")
    _require(metadata.get("version") == template.get("toolchainVersion"),
             "metadata.version must match manifest.toolchainVersion")
    _require(isinstance(metadata.get("version"), str) and
             VERSION_NAME.fullmatch(metadata["version"]) is not None,
             "metadata.version must match the Android version-name grammar")
    _require(metadata.get("assets_version") == assets["version"],
             "metadata.assets_version must match manifest.assets.version")
    _require(metadata.get("manifest") == "qfli-toolchain/manifest.json",
             "metadata.manifest must be qfli-toolchain/manifest.json")
    try:
        actions = json.loads(metadata["actions"])
        commands = json.loads(metadata["commands"])
    except (TypeError, json.JSONDecodeError) as error:
        raise StageError("metadata actions/commands must be JSON strings") from error
    _require(actions == template["actions"], "metadata.actions differs from manifest.actions")
    _require(commands == template["commands"], "metadata.commands differs from manifest.commands")
    profiles = capabilities.get("platforms")
    _require(isinstance(profiles, dict) and set(profiles) == {"android", "ohos"},
             "capabilities must contain both platform profiles")
    profile = profiles["android"]
    _require(isinstance(profile, dict) and isinstance(profile.get("actions"), list) and
             all(isinstance(item, dict) and isinstance(item.get("action"), str)
                 for item in profile["actions"]) and isinstance(profile.get("commands"), dict),
             "Android capability profile lacks actions or commands")
    _require(actions == [item["action"] for item in profile["actions"]],
             "manifest.actions differs from Android capability descriptors")
    _require(all(isinstance(item, dict) and set(item) == {"file", "kind"} and
                 item["kind"] == "pie" for item in profile["commands"].values()),
             "Android capability command mappings must identify PIE files")
    _require(commands == {name: item["file"] for name, item in profile["commands"].items()},
             "manifest.commands differs from Android capability descriptors")


def _manifest_asset_archive(row: Mapping[str, Any], staged_hash: str) -> dict[str, Any]:
    archive_id = row.get("id")
    _require(isinstance(archive_id, str) and ARCHIVE_ID.fullmatch(archive_id) is not None,
             "asset archive requires a valid id")
    return {
        "id": archive_id,
        "assetPath": _apk_asset_path(row.get("assetPath"), "archive.assetPath"),
        "abi": row["abi"],
        "size": row["size"],
        "sha256": staged_hash,
    }


def _manifest_asset_file(row: Mapping[str, Any], staged_hash: str) -> dict[str, Any]:
    source = row.get("manifestSource", row.get("sourceDescriptor"))
    _require(isinstance(source, Mapping),
             f"asset {row['path']} requires an explicit manifestSource/sourceDescriptor")
    if "manifestSource" in row and "sourceDescriptor" in row:
        _require(row["manifestSource"] == row["sourceDescriptor"],
                 f"asset {row['path']} has conflicting manifest sources")
    if set(source) == {"assetPath"}:
        _apk_asset_path(source["assetPath"], f"asset {row['path']}.source.assetPath")
    elif set(source) == {"archive", "entry"}:
        _require(isinstance(source["archive"], str) and
                 ARCHIVE_ID.fullmatch(source["archive"]) is not None,
                 f"asset {row['path']}.source.archive is required")
        _relative_path(source["entry"], f"asset {row['path']}.source.entry", max_bytes=240)
    else:
        _fail(f"asset {row['path']} source must contain only assetPath or archive/entry")
    return {
        "path": row["path"],
        "size": row["size"],
        "sha256": staged_hash,
        "abi": row["abi"],
        "source": copy.deepcopy(dict(source)),
    }


def stage_android_extension(
    inventory: Mapping[str, Any],
    stage_root: str | Path,
    provenance_dir: str | Path | None = None,
    version_name: str | None = None,
) -> dict[str, Any]:
    """Write exactly the generated Gradle input tree and separate provenance."""
    stage = Path(stage_root)
    _require(stage.is_absolute(), "stage_root must be absolute")
    provenance = None if provenance_dir is None else Path(provenance_dir)
    for label, directory in (("stage_root", stage), ("provenance_dir", provenance)):
        if directory is None:
            continue
        _require(directory.is_absolute(), f"{label} must be absolute")
        _require(not any(path.is_symlink() for path in (directory, *directory.parents)),
                 f"{label} must not traverse a symlink")
        if directory.exists():
            _require(directory.is_dir() and not any(directory.iterdir()),
                     f"{label} must be a fresh empty directory")
    if provenance is not None:
        resolved_stage = stage.resolve()
        resolved_provenance = provenance.resolve()
        _require(not resolved_stage.is_relative_to(resolved_provenance) and
                 not resolved_provenance.is_relative_to(resolved_stage),
                 "stage_root and provenance_dir must be disjoint")
    if stage.exists():
        _require(stage.is_dir() and not stage.is_symlink(), "stage_root must be a directory")
        _require(not any(stage.iterdir()), "stage_root must be fresh and empty")
    else:
        stage.mkdir(parents=True)
    _require(set(inventory.get("abis", {})) == set(ABIS),
             "normalized inventory must contain exactly two ABIs")
    _require(set(inventory.get("drivers", {})) == set(ABIS),
             "normalized inventory must contain exactly two drivers")

    capabilities_path = inventory.get("capabilitiesPath")
    _require(isinstance(capabilities_path, str) and Path(capabilities_path).is_absolute(),
             "capabilitiesPath must be an explicit absolute path")
    capabilities_file = Path(capabilities_path)
    _require(capabilities_file.is_file() and not capabilities_file.is_symlink(),
             "capabilitiesPath must identify a regular file")
    capability_bytes = capabilities_file.read_bytes()
    _require(capability_bytes, "capabilities.json must be nonempty")
    try:
        capabilities = json.loads(capability_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise StageError("capabilities.json is not valid UTF-8 JSON") from error
    _require(isinstance(capabilities, dict), "capabilities.json must contain an object")

    template = inventory.get("manifest")
    metadata = inventory.get("metadata")
    _require(isinstance(template, Mapping), "manifest template is required")
    _require(isinstance(metadata, Mapping), "metadata values are required")
    if version_name is not None:
        _require(VERSION_NAME.fullmatch(version_name) is not None,
                 "version_name must match the Android version-name grammar")
        _require(metadata.get("version") == version_name,
                 "metadata.version must equal the explicit Gradle versionName")
    _validate_manifest_template(template, capabilities, metadata)

    native_records: list[dict[str, Any]] = []
    for abi in ABIS:
        native_records.extend(inventory["abis"][abi]["members"])
        native_records.append(inventory["drivers"][abi])
    native_records.sort(key=lambda item: (item["abi"], item["file"]))
    seen_destination: set[str] = set()
    provenance_native: list[dict[str, Any]] = []
    for record in native_records:
        destination = stage / record["destination"]
        _require(record["destination"] not in seen_destination,
                 f"duplicate native destination {record['destination']}")
        seen_destination.add(record["destination"])
        source = _source_path(Path(record["sourceRoot"]), record["source"],
                              f"native {record['abi']}/{record['file']}")
        data = source.read_bytes()
        elf = inspect_elf(
            data,
            record["abi"],
            record["kind"],
            name=f"native {record['abi']}/{record['file']}",
        )
        staged_hash = _copy_checked(data, destination, record["sha256"], record["size"],
                                    f"native {record['abi']}/{record['file']}")
        provenance_native.append({
            **{key: record[key] for key in (
                "abi", "file", "memberPath", "destination", "size", "kind", "role",
                "sourceSha", "runId", "runAttempt", "sourceArtifact",
            )},
            "rawSha256": record["sha256"],
            "stagedSha256": staged_hash,
            "elf": elf,
        })

    native_by_abi = {
        abi: {record["file"]: record for record in inventory["abis"][abi]["members"]}
        | {inventory["drivers"][abi]["file"]: inventory["drivers"][abi]}
        for abi in ABIS
    }
    for record in provenance_native:
        for dependency in record["elf"]["neededLibraries"]:
            if dependency in SYSTEM_NEEDED:
                continue
            target = native_by_abi[record["abi"]].get(dependency)
            _require(target is not None and target["kind"] == "shared",
                     f"native {record['abi']}/{record['file']} lacks shared dependency {dependency}")
    for public_name, native_name in template["commands"].items():
        _require(isinstance(public_name, str) and public_name,
                 "manifest.commands names must be nonempty strings")
        _require(isinstance(native_name, str),
                 f"manifest.commands[{public_name!r}] must name a native file")
        for abi in ABIS:
            command = native_by_abi[abi].get(native_name)
            _require(command is not None and command["kind"] == "pie",
                     f"manifest command {public_name!r} lacks a PIE target for {abi}")

    common_rows = _asset_rows(inventory.get("commonAssets", []), "commonAssets")
    abi_rows = []
    for abi in ABIS:
        abi_rows.extend(_asset_rows(inventory["abis"][abi].get("assets", []), f"abis[{abi}].assets", abi))
    abi_rows.extend(_asset_rows(inventory.get("assets", []), "assets"))
    materialized = validate_asset_destinations(common_rows, abi_rows)
    # Logical leased-layout destinations and physical APK source paths have
    # separate namespaces. ABI-exclusive files can have different bytes at the
    # same logical path by referencing distinct APK assets or ZIP members.
    manifest_files: list[dict[str, Any]] = []
    manifest_archives: list[dict[str, Any]] = []
    manifest_links: list[dict[str, Any]] = []
    provenance_assets: list[dict[str, Any]] = []
    emitted_asset_records: set[tuple[str, str]] = set()
    staged_assets: dict[str, tuple[str, int]] = {}
    archives_by_id: dict[str, dict[str, Any]] = {}

    def check_asset_identity(row: Mapping[str, Any], label: str) -> None:
        for field in ("sourceSha", "runId", "runAttempt"):
            _require(row.get(field) == inventory[field],
                     f"{label} {field} differs from the selected source/run identity")
        _artifact_identity({"artifact": row.get("sourceArtifact")}, label)

    def checked_asset_bytes(row: Mapping[str, Any], label: str) -> bytes:
        check_asset_identity(row, label)
        data = _read_asset_source(row, label)
        size = row.get("size")
        digest = _require_hash(row.get("sha256"), f"{label}.sha256")
        _require(isinstance(size, int) and not isinstance(size, bool) and
                 0 <= size <= MAX_ASSET_BYTES, f"{label}.size is outside the data limit")
        _require(len(data) == size and _sha256_bytes(data) == digest,
                 f"{label}: raw member size or SHA-256 mismatch")
        return data

    def copy_asset(row: Mapping[str, Any], asset_path: str, data: bytes) -> None:
        expected = (row["sha256"], row["size"])
        prior = staged_assets.get(asset_path)
        if prior is not None:
            _require(prior == expected,
                     f"APK asset source path has conflicting bytes: {asset_path}")
            return
        for other in staged_assets:
            _require(not other.startswith(asset_path + "/") and
                     not asset_path.startswith(other + "/"),
                     f"APK asset file/directory prefix collision: {asset_path}")
        _copy_checked(data, stage / "assets" / asset_path, *expected,
                      f"APK asset {asset_path}")
        staged_assets[asset_path] = expected

    def asset_provenance(row: Mapping[str, Any], destination: str) -> None:
        provenance_assets.append({
            "abi": row["abi"],
            "path": row.get("path"),
            "memberPath": row.get("memberPath", row["source"].get("entry", row["source"]["path"])),
            "destination": destination,
            "size": row["size"],
            "assetKind": row.get("assetKind", "file"),
            "rawSha256": row["sha256"],
            "stagedSha256": row["sha256"],
            "source": copy.deepcopy(dict(row["source"])),
            "sourceSha": row["sourceSha"],
            "runId": row["runId"],
            "runAttempt": row["runAttempt"],
            "sourceArtifact": copy.deepcopy(row["sourceArtifact"]),
        })

    archive_rows = _asset_rows(inventory.get("archives", []), "archives")
    _require(len(archive_rows) <= 32, "too many asset archives")
    for index, raw in enumerate(archive_rows):
        row = dict(raw)
        row.setdefault("abi", "common")
        _require(row["abi"] in ("common", *ABIS), f"archives[{index}].abi is invalid")
        source = row.get("source")
        _require(isinstance(source, Mapping) and
                 source.get("kind", source.get("type")) == "archive" and
                 "entry" not in source,
                 f"archives[{index}] must supply a complete inspected ZIP source")
        record = _manifest_asset_archive(row, _require_hash(row.get("sha256"), "archive.sha256"))
        _require(record["id"] not in archives_by_id, "duplicate asset archive id")
        data = checked_asset_bytes(row, f"archive {record['id']}")
        copy_asset(row, record["assetPath"], data)
        row["assetKind"] = "archive"
        row["assetPath"] = record["assetPath"]
        archives_by_id[record["id"]] = row
        manifest_archives.append(record)
        asset_provenance(row, f"assets/{record['assetPath']}")

    for abi in ABIS:
        for path, row in sorted(materialized[abi].items()):
            if row["kind"] == "link":
                link = row.get("manifest")
                _require(isinstance(link, Mapping) and
                         set(link) == {"path", "nativeFile", "abi"},
                         f"asset link {path} requires the closed manifest link record")
                link_abi = link["abi"]
                native_file = link.get("nativeFile")
                _require(link_abi == abi == row["abi"] and link["path"] == path and
                         isinstance(native_file, str),
                         f"asset link {path} must match its path and selected ABI")
                target = native_by_abi[link_abi].get(native_file)
                _require(target is not None,
                         f"asset link {path} targets an uninventoried native file")
                _require(target["kind"] in ("pie", "shared"),
                         f"asset link {path} targets an invalid native file")
                manifest_links.append(dict(link))
                continue
            record_key = (row["abi"], path)
            if record_key in emitted_asset_records:
                continue
            emitted_asset_records.add(record_key)
            record = _manifest_asset_file(row, _require_hash(row.get("sha256"), "asset.sha256"))
            data = checked_asset_bytes(row, f"asset {abi}/{path}")
            wire_source = record["source"]
            if "assetPath" in wire_source:
                copy_asset(row, wire_source["assetPath"], data)
                destination = f"assets/{wire_source['assetPath']}"
            else:
                archive = archives_by_id.get(wire_source["archive"])
                _require(archive is not None and archive["abi"] in ("common", row["abi"]),
                         f"asset {path} references an absent or wrong-ABI archive")
                local = row["source"]
                declared = archive["source"]
                _require(local.get("kind", local.get("type")) == "archive" and
                         local.get("entry") == wire_source["entry"] and
                         _source_path(Path(local["root"]), local["path"], path) ==
                         _source_path(Path(declared["root"]), declared["path"], path) and
                         row["sourceArtifact"] == archive["sourceArtifact"],
                         f"asset {path} does not match its declared archive source")
                destination = f"assets/{archive['assetPath']}!/{wire_source['entry']}"
            manifest_files.append(record)
            asset_provenance(row, destination)

    output_assets = stage / "assets/qfli-toolchain"
    output_assets.mkdir(parents=True, exist_ok=True)
    (output_assets / "capabilities.json").write_bytes(capability_bytes)
    manifest = copy.deepcopy(dict(template))
    manifest["nativeFiles"] = [
        {"file": item["file"], "abi": item["abi"], "kind": item["kind"],
         "size": item["size"], "sha256": item["stagedSha256"]}
        for item in provenance_native
    ]
    manifest_assets = copy.deepcopy(manifest["assets"])
    manifest_assets["archives"] = sorted(
        manifest_archives, key=lambda item: (item["abi"], item["assetPath"]))
    manifest_assets["files"] = sorted(manifest_files, key=lambda item: (item["abi"], item["path"]))
    manifest_assets["links"] = sorted(manifest_links, key=lambda item: (item["abi"], item["path"]))
    manifest["assets"] = manifest_assets
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    (output_assets / "manifest.json").write_bytes(manifest_bytes)
    resource_path = stage / "res/values/qfli_toolchain_metadata.xml"
    resource_path.parent.mkdir(parents=True, exist_ok=True)
    resource_path.write_text(_metadata_xml(metadata), encoding="utf-8")

    result = {
        "sourceSha": inventory["sourceSha"],
        "runId": inventory["runId"],
        "runAttempt": inventory["runAttempt"],
        "stageRoot": str(stage),
        "native": provenance_native,
        "assets": provenance_assets,
        "files": [
            {
                "path": path.relative_to(stage).as_posix(),
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
            for path in sorted(stage.rglob("*")) if path.is_file()
        ],
    }
    if provenance is not None:
        provenance.mkdir(parents=True, exist_ok=True)
        inventory_file = provenance / "input-inventory.json"
        inventory_file.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        sums = "".join(f"{item['sha256']}  {item['path']}\n" for item in result["files"])
        (provenance / "SHA256SUMS").write_text(sums, encoding="ascii")
        result["provenanceDir"] = str(provenance)
    return result


def load_input_inventory(path: str | Path) -> dict[str, Any]:
    """Load the owner-local JSON handoff and attach non-identity inputs."""
    source = Path(path)
    raw = _read_json(source, "input inventory")
    normalized = build_android_extension_input_inventory(
        raw.get("abis", raw.get("abiRecords")),
        raw.get("drivers", raw.get("driverRecords")),
        raw.get("sourceSha"),
    )
    normalized["capabilitiesPath"] = raw.get("capabilitiesPath")
    normalized["manifest"] = raw.get("manifest")
    normalized["metadata"] = raw.get("metadata")
    normalized["commonAssets"] = raw.get("commonAssets", [])
    normalized["archives"] = raw.get("archives", [])
    normalized["assets"] = raw.get("assets", [])
    for abi in ABIS:
        normalized["abis"][abi]["assets"] = next(
            (record.get("assets", []) for record in _records(raw.get("abis", raw.get("abiRecords")), "abis")
             if record.get("abi") == abi), []
        )
    return normalized


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True,
                        help="fresh absolute generated Gradle input root")
    parser.add_argument("--provenance", type=Path, required=True,
                        help="fresh absolute non-Gradle provenance directory")
    parser.add_argument("--version-name",
                        help="explicit Gradle versionName to compare with metadata.version")
    args = parser.parse_args(argv)
    try:
        inventory = load_input_inventory(args.inventory)
        result = stage_android_extension(
            inventory, args.output, args.provenance, args.version_name)
    except (OSError, StageError, KeyError, TypeError) as error:
        print(f"stage-android-extension: {error}", file=sys.stderr)
        return 1
    print(json.dumps({
        "stageRoot": result["stageRoot"],
        "provenanceDir": result.get("provenanceDir"),
        "sourceSha": result["sourceSha"],
        "runId": result["runId"],
        "runAttempt": result["runAttempt"],
        "fileCount": len(result["files"]),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
