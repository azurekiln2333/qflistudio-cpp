#!/usr/bin/env python3
"""Inventory Android link-time and runtime inputs for one packaged ABI.

Read-only evidence collector for a hosted runner. It accepts the Actions
artifact ZIP, the inner package ``.tar.gz``, or an already extracted package
root, and writes exactly one JSON document to stdout. It never writes files,
extracts, fetches, or spawns a process. Nothing is deleted.

Two layers are read, because the probes live in different ones:

* the package tar (or root): ``jniLibs/<abi>/libc++_shared.so``,
  ``manifests/build-<abi>.json``, ``SHA256SUMS-<abi>``;
* the packaged data ZIP (``assets/qfli_toolchain/<abi>.zip``): the NDK sysroot
  link-time members ``crtbegin_so.o``, ``crtend_so.o``, ``libc.so``,
  ``libm.so``, ``libdl.so``, ``libc++.so`` and the runtime ``libc++_shared.so``.

``native/toolchain/package-android-llvm.ps1:155-163`` copies the NDK sysroot
library directory verbatim and writes ``libc++.so`` as an ``INPUT`` script, so a
collector that scans only ``jniLibs/`` reports every crt/libc probe ``absent``.
The inner ZIP is therefore read in memory.

Each occurrence reports the raw member SHA-256 and size, ELF magic, class, type,
machine and role, plus the original archive and member path. Linker scripts,
non-ELF data, static archives and damaged headers are classified as what they
are, never "repaired". Duplicate occurrences stay separate records.

Severity is bounded on purpose. Unreadable or self-contradictory evidence fails
the collector. An absent probe fails unless ``--allow-absent-probe`` is given.
Everything the collector merely observes - a wrong ELF machine, a member that is
not the expected form, a duplicated member - is a ``deviation`` and does not
fail the run: the point is to obtain the finding, not to suppress it.

Evidence only. This document is not a promotion, eligibility, release-source or
Next-UID receipt, and it cannot prove that linking succeeds from these inputs.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import PurePosixPath
import struct
import sys
import tarfile
import zipfile

SCHEMA = 1

# Caps apply only to members that are read; unread members are counted.
MAX_MEMBER_BYTES = 128 << 20
MAX_ARCHIVE_BYTES = 512 << 20
MAX_SIDECAR_BYTES = 4 << 10
MAX_ENTRIES = 200000
MAX_SCRIPT_LINE = 160
MAX_HEAD_TEXT = 64

LINK_TIME_PROBES = ("crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so",
                    "libdl.so", "libc++.so")
RUNTIME_PROBES = ("libc++_shared.so",)
PROBES = LINK_TIME_PROBES + RUNTIME_PROBES

ABIS = {
    "arm64-v8a": {"machine": 183, "machineName": "AArch64",
                  "triple": "aarch64-linux-android"},
    "x86_64": {"machine": 62, "machineName": "x86-64",
               "triple": "x86_64-linux-android"},
}

PINNED = {"llvmVersion": "15.0.7", "ndkVersion": "27.0.12077973"}

ELF_MAGIC = b"\x7fELF"
ARCHIVE_MAGIC = b"!<arch>\n"
ELF_CLASS = {1: "ELF32", 2: "ELF64"}
ELF_DATA = {1: "2LSB", 2: "2MSB"}
ELF_TYPE = {0: "none", 1: "rel", 2: "exec", 3: "dyn", 4: "core"}
ELF_MACHINE = {3: "X86", 8: "MIPS", 20: "PPC", 21: "PPC64", 40: "ARM",
               50: "IA64", 62: "x86-64", 183: "AArch64", 243: "RISC-V"}
PT_LOAD = 1
PT_INTERP = 3
SHF_ALLOC = 0x2
SHF_EXECINSTR = 0x4
SHF_TLS = 0x400
PN_XNUM = 0xFFFF
PAGE_16K = 16384

# Content-based linker-script detection. A file named ``libc.so`` is only
# classified as a script when its first statement really is a script command.
SCRIPT_KEYWORDS = (b"INPUT", b"GROUP", b"OUTPUT", b"OUTPUT_FORMAT", b"SEARCH_DIR",
                   b"PROVIDE", b"TARGET", b"ENTRY", b"EXTERN", b"INCLUDE",
                   b"MEMORY", b"PHDRS", b"SECTIONS", b"STARTUP", b"VERSION")


class EvidenceError(Exception):
    """Unreadable, damaged or self-contradictory evidence. A hard failure."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bounded_read(handle, expected: int, label: str) -> bytes:
    data = handle.read(expected + 1)
    if len(data) != expected:
        raise EvidenceError(f"{label}: read {len(data)} bytes, header says {expected}")
    return data


def script_first_line(data: bytes) -> str | None:
    """Return the first statement of a linker script, or None if it is not one."""
    rest = data
    for _ in range(64):
        rest = rest.lstrip()
        if not rest:
            return None
        if rest.startswith(b"/*"):
            end = rest.find(b"*/")
            if end < 0:
                return None
            rest = rest[end + 2:]
            continue
        if rest.startswith(b"#"):
            newline = rest.find(b"\n")
            if newline < 0:
                return None
            rest = rest[newline + 1:]
            continue
        break
    if not any(rest.startswith(keyword) for keyword in SCRIPT_KEYWORDS):
        return None
    line = rest.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
    return line[:MAX_SCRIPT_LINE]


def parse_elf(data: bytes) -> dict:
    """Decode the ELF header plus bounded section and program summaries."""
    # The caller only guarantees the four magic bytes. Reading the class and
    # data bytes needs six, so a four- or five-byte member must become a
    # recorded finding, never an IndexError escaping the collector.
    if len(data) < 16:
        raise EvidenceError(
            f"truncated ELF identification ({len(data)} of 16 bytes)")
    elf_class, elf_data = data[4], data[5]
    if elf_class not in ELF_CLASS:
        raise EvidenceError(f"unsupported ELF class byte {elf_class}")
    if elf_data not in ELF_DATA:
        raise EvidenceError(f"unsupported ELF data byte {elf_data}")
    is64 = elf_class == 2
    endian = "<" if elf_data == 1 else ">"
    header_size = 64 if is64 else 52
    if len(data) < header_size:
        raise EvidenceError(f"truncated ELF header ({len(data)} of {header_size} bytes)")
    fields = struct.unpack_from(
        endian + ("HHIQQQIHHHHHH" if is64 else "HHIIIIIHHHHHH"), data, 16)
    (e_type, e_machine, e_version, e_entry, e_phoff, e_shoff, e_flags,
     e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx) = fields
    del e_flags, e_shstrndx
    if e_version != 1:
        raise EvidenceError(f"unsupported ELF version {e_version}")
    if e_ehsize != header_size:
        raise EvidenceError(f"ELF header size field {e_ehsize} contradicts class")
    record = {
        "format": "elf",
        "magic": ELF_MAGIC.hex(),
        "class": ELF_CLASS[elf_class],
        "endian": "little" if elf_data == 1 else "big",
        "dataEncoding": ELF_DATA[elf_data],
        "osabi": data[7],
        "abiVersion": data[8],
        "typeCode": e_type,
        "type": ELF_TYPE.get(e_type, "unknown"),
        "machineCode": e_machine,
        "machine": ELF_MACHINE.get(e_machine, "unknown"),
        "entry": e_entry,
        # Program-header facts are always present so a consumer can assert the
        # field exists. They stay null when the member has no PT_LOAD.
        "interpreter": None,
        "loadSegments": 0,
        "minLoadAlign": None,
        "loadAlignments": [],
        "sixteenKibLoads": None,
    }
    section_size = 64 if is64 else 40
    if e_shnum:
        if e_shentsize != section_size:
            raise EvidenceError(
                f"section header entry size {e_shentsize} contradicts "
                f"{ELF_CLASS[elf_class]}")
        if e_shoff == 0 or e_shoff + e_shnum * e_shentsize > len(data):
            raise EvidenceError("section header table runs past the member end")
        alloc_exec = 0
        tls_alloc = 0
        for index in range(e_shnum):
            offset = e_shoff + index * e_shentsize
            fields = struct.unpack_from(
                endian + ("IIQQQQIIQQ" if is64 else "IIIIIIIIII"), data, offset)
            flags, size = fields[2], fields[5]
            if flags & SHF_ALLOC and flags & SHF_EXECINSTR and size:
                alloc_exec += 1
            if flags & SHF_ALLOC and flags & SHF_TLS and size:
                tls_alloc += 1
        record["sections"] = e_shnum
        record["allocExecSections"] = alloc_exec
        record["tlsAllocSections"] = tls_alloc
    else:
        record["sections"] = 0
    if e_phnum:
        if e_phnum == PN_XNUM:
            raise EvidenceError("extended program header count is not supported")
        program_size = 56 if is64 else 32
        if e_phentsize != program_size:
            raise EvidenceError(
                f"program header entry size {e_phentsize} contradicts "
                f"{ELF_CLASS[elf_class]}")
        if e_phoff == 0 or e_phoff + e_phnum * program_size > len(data):
            raise EvidenceError("program header table runs past the member end")
        loads = []
        interpreter = None
        for index in range(e_phnum):
            offset = e_phoff + index * program_size
            if is64:
                p_type, _, p_offset, p_vaddr, _, p_filesz, _, p_align = \
                    struct.unpack_from(endian + "IIQQQQQQ", data, offset)
            else:
                p_type, p_offset, p_vaddr, _, p_filesz, _, _, p_align = \
                    struct.unpack_from(endian + "IIIIIIII", data, offset)
            if p_type == PT_LOAD:
                align = p_align or 1
                loads.append({"offset": p_offset, "vaddr": p_vaddr, "align": p_align,
                              "relroPadding": (p_vaddr - p_offset) % align})
            elif p_type == PT_INTERP:
                if p_filesz == 0 or p_offset + p_filesz > len(data):
                    raise EvidenceError("PT_INTERP runs past the member end")
                raw = data[p_offset:p_offset + p_filesz].split(b"\0", 1)[0]
                interpreter = raw.decode("utf-8", "replace")
        record["segments"] = e_phnum
        record["interpreter"] = interpreter
        record["loadSegments"] = len(loads)
        record["minLoadAlign"] = min((item["align"] for item in loads), default=None)
        record["loadAlignments"] = sorted({item["align"] for item in loads})
        # The 16 KiB page target needs both a 16 KiB p_align and RELRO padding to
        # the same page size; either alone is not the property under test.
        record["sixteenKibLoads"] = (
            all(item["align"] >= PAGE_16K and item["relroPadding"] % PAGE_16K == 0
                for item in loads)
            if loads else None)
    else:
        record["segments"] = 0
    return record


def elf_role(elf: dict) -> str:
    kind = elf["type"]
    if kind == "rel":
        return "link-time-object"
    if kind == "dyn":
        return "pie-executable" if elf.get("interpreter") else "shared-object"
    if kind == "exec":
        return "executable"
    return f"unexpected-{kind}"


def expected_kind(name: str) -> str:
    """What a probe must be to serve its linker or runtime role.

    The crt objects are real relocatable inputs and the packaged C++ runtime is
    a shared library. ``libc++.so`` is generated by the packager as an
    ``INPUT`` script, and the NDK ships ``libc.so``, ``libm.so`` and ``libdl.so``
    as either scripts or ELF link-time stubs, so those accept either form.
    """
    if name.startswith("crt"):
        return "relocatable-elf"
    if name in RUNTIME_PROBES:
        return "shared-elf"
    return "linker-script-or-elf-stub"


def form_satisfied(name: str, elf: dict | None, is_script: bool) -> bool:
    wanted = expected_kind(name)
    if wanted == "relocatable-elf":
        return elf is not None and elf["typeCode"] == 1
    if wanted == "shared-elf":
        return elf is not None and elf["typeCode"] == 3
    return is_script or (elf is not None and elf["typeCode"] in (1, 3))


def describe(occurrence: dict) -> dict:
    """Describe one raw occurrence without repairing or trusting its name."""
    data = occurrence["data"]
    name = PurePosixPath(occurrence["member"]).name
    record = {
        "name": name,
        "member": occurrence["member"],
        "layer": occurrence["layer"],
        "archive": occurrence.get("archive"),
        "kind": "link-time" if name in LINK_TIME_PROBES else "runtime",
        "status": "present",
        "bytes": len(data),
        "size": len(data),
        "sha256": sha256(data),
        "magic": data[:4].hex(),
        "linkScript": False,
        # Always present so a consumer can assert the field exists; null means
        # the member is not ELF and has no class/type/machine.
        "class": None,
        "type": None,
        "machine": None,
        "machineCode": None,
        "typeCode": None,
    }
    if data.startswith(ELF_MAGIC):
        try:
            elf = parse_elf(data)
        except EvidenceError as error:
            record.update({"format": "elf-unreadable", "magic": ELF_MAGIC.hex(),
                           "role": "unreadable-elf", "problem": str(error)})
            record["expectation"] = {"kind": expected_kind(name), "satisfied": False}
            return record
        record.update(elf)
        record["role"] = elf_role(elf)
        record["expectation"] = {"kind": expected_kind(name),
                                 "satisfied": form_satisfied(name, elf, False)}
        return record
    if data.startswith(ARCHIVE_MAGIC):
        record.update({"format": "archive", "role": "static-archive"})
        record["expectation"] = {"kind": expected_kind(name), "satisfied": False}
        return record
    line = script_first_line(data)
    if line is not None:
        record.update({"format": "link-script", "role": "link-script",
                       "linkScript": True, "linkScriptFirstLine": line})
        record["expectation"] = {"kind": expected_kind(name),
                                 "satisfied": form_satisfied(name, None, True)}
        return record
    record.update({"format": "data", "role": "non-elf-data",
                   "headText": data[:MAX_HEAD_TEXT].decode("latin-1").strip()})
    record["expectation"] = {"kind": expected_kind(name), "satisfied": False}
    return record


def is_probe(name: str) -> bool:
    return name in PROBES


def read_package_tar(package: tarfile.TarFile, abi: str,
                     sink: dict[str, list[dict]]) -> dict:
    """Read probe members, the build manifest and the checksum list from a tar."""
    manifests: dict[str, bytes] = {}
    checksums: dict[str, bytes] = {}
    zips: list[dict] = []
    summary = {"entries": 0, "declaredBytes": 0, "readBytes": 0,
               "skipped": {"directory": 0, "link": 0, "other": 0}}
    for member in package:
        summary["entries"] += 1
        if summary["entries"] > MAX_ENTRIES:
            raise EvidenceError(f"package: more than {MAX_ENTRIES} entries")
        if member.isdir():
            summary["skipped"]["directory"] += 1
            continue
        if not member.isfile():
            # Symlinks, hard links and devices are counted, never followed.
            key = "link" if member.issym() or member.islnk() else "other"
            summary["skipped"][key] += 1
            continue
        summary["declaredBytes"] += member.size
        base = PurePosixPath(member.name).name
        wanted = (is_probe(base) or base.endswith(".zip")
                  or base == f"build-{abi}.json" or base == f"SHA256SUMS-{abi}"
                  or base == "ci-build-manifest.json")
        if not wanted:
            continue
        if member.size < 0 or member.size > MAX_MEMBER_BYTES:
            raise EvidenceError(
                f"package:{member.name} is {member.size} bytes, "
                f"over the {MAX_MEMBER_BYTES}-byte cap")
        summary["readBytes"] += member.size
        if summary["readBytes"] > MAX_ARCHIVE_BYTES:
            raise EvidenceError(f"package read content exceeds {MAX_ARCHIVE_BYTES} bytes")
        handle = package.extractfile(member)
        if handle is None:
            raise EvidenceError(f"package:{member.name} cannot be read")
        data = bounded_read(handle, member.size, f"package:{member.name}")
        if base.endswith(".zip"):
            zips.append({"member": member.name, "data": data})
        elif is_probe(base):
            sink.setdefault(base, []).append(
                {"member": member.name, "layer": "package", "archive": None, "data": data})
        elif base == f"build-{abi}.json" or base == "ci-build-manifest.json":
            if base in manifests:
                raise EvidenceError(f"package holds duplicate {base}")
            manifests[base] = data
        else:
            if base in checksums:
                raise EvidenceError(f"package holds duplicate {base}")
            checksums[base] = data
    return {"manifests": manifests, "checksums": checksums, "zips": zips,
            "summary": summary}


def read_package_root(root: str, abi: str, sink: dict[str, list[dict]]) -> dict:
    """Read probe members, the build manifest and the checksum list from disk."""
    manifests: dict[str, bytes] = {}
    checksums: dict[str, bytes] = {}
    zips: list[dict] = []
    summary = {"entries": 0, "declaredBytes": 0, "readBytes": 0,
               "skipped": {"link": 0, "other": 0}}
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            summary["entries"] += 1
            if summary["entries"] > MAX_ENTRIES:
                raise EvidenceError(f"root: more than {MAX_ENTRIES} entries")
            full = os.path.join(directory, name)
            relative = PurePosixPath(
                os.path.relpath(full, root).replace(os.sep, "/")).as_posix()
            if os.path.islink(full):
                summary["skipped"]["link"] += 1
                continue
            if not os.path.isfile(full):
                summary["skipped"]["other"] += 1
                continue
            size = os.path.getsize(full)
            summary["declaredBytes"] += size
            wanted = (is_probe(name) or name.endswith(".zip")
                      or name == f"build-{abi}.json" or name == f"SHA256SUMS-{abi}"
                      or name == "ci-build-manifest.json")
            if not wanted:
                continue
            if size > MAX_MEMBER_BYTES:
                raise EvidenceError(
                    f"{relative} is {size} bytes, over the {MAX_MEMBER_BYTES}-byte cap")
            summary["readBytes"] += size
            if summary["readBytes"] > MAX_ARCHIVE_BYTES:
                raise EvidenceError(f"root read content exceeds {MAX_ARCHIVE_BYTES} bytes")
            with open(full, "rb") as handle:
                data = bounded_read(handle, size, relative)
            if name.endswith(".zip"):
                zips.append({"member": relative, "data": data})
            elif is_probe(name):
                sink.setdefault(name, []).append(
                    {"member": relative, "layer": "package", "archive": None, "data": data})
            elif name == f"build-{abi}.json" or name == "ci-build-manifest.json":
                if name in manifests:
                    raise EvidenceError(f"root holds duplicate {name}")
                manifests[name] = data
            else:
                if name in checksums:
                    raise EvidenceError(f"root holds duplicate {name}")
                checksums[name] = data
    return {"manifests": manifests, "checksums": checksums, "zips": zips,
            "summary": summary}


def read_data_zip(raw: bytes, label: str, sink: dict[str, list[dict]]) -> dict:
    """Read probe members and toolchain.json out of one data ZIP, in memory."""
    if not raw.startswith(b"PK"):
        raise EvidenceError(f"{label}: packaged data file has no ZIP magic")
    try:
        package = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, OSError) as error:
        raise EvidenceError(f"{label}: {error}") from error
    summary = {"entries": 0, "readBytes": 0, "probes": []}
    toolchain = None
    with package:
        for info in package.infolist():
            summary["entries"] += 1
            if summary["entries"] > MAX_ENTRIES:
                raise EvidenceError(f"{label}: more than {MAX_ENTRIES} ZIP entries")
            if info.is_dir():
                continue
            base = PurePosixPath(info.filename).name
            if not is_probe(base) and base != "toolchain.json":
                continue
            if info.file_size < 0 or info.file_size > MAX_MEMBER_BYTES:
                raise EvidenceError(
                    f"{label}:{info.filename} is {info.file_size} bytes, over the cap")
            summary["readBytes"] += info.file_size
            if summary["readBytes"] > MAX_ARCHIVE_BYTES:
                raise EvidenceError(f"{label}: read content exceeds the cap")
            try:
                # Reading exactly file_size reaches EOF, so zipfile verifies the
                # member CRC here. No testzip(): that would decompress every
                # unrequested member and defeat the read caps above.
                with package.open(info) as handle:
                    data = bounded_read(handle, info.file_size,
                                        f"{label}:{info.filename}")
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as error:
                raise EvidenceError(f"{label}:{info.filename}: {error}") from error
            if base == "toolchain.json":
                if toolchain is not None:
                    raise EvidenceError(f"{label}: duplicate toolchain.json")
                toolchain = data
                continue
            summary["probes"].append(info.filename)
            sink.setdefault(base, []).append(
                {"member": info.filename, "layer": "data-zip",
                 "archive": label, "data": data})
    return {"toolchain": toolchain, "summary": summary}


def load_json(data: bytes, label: str) -> dict:
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EvidenceError(f"{label}: invalid JSON: {error}") from error
    if not isinstance(document, dict):
        raise EvidenceError(f"{label}: expected a JSON object")
    return document


def sha256_inventory(data: bytes, label: str) -> dict[str, str]:
    """Parse a ``SHA256SUMS``-style list into ``path -> sha256``.

    The staged inventory uses ``<lowercase sha256>  <relative path>``, one
    member per line, and holds no line for itself. Malformed, duplicate or
    unsafe lines are evidence failures, never last-wins.
    """
    inventory: dict[str, str] = {}
    text = data.decode("utf-8")
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            raise EvidenceError(f"{label}:{number}: blank inventory line")
        fields = line.split()
        if len(fields) != 2:
            raise EvidenceError(f"{label}:{number}: expected '<sha256>  <path>'")
        digest, path = fields[0], fields[1]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise EvidenceError(f"{label}:{number}: invalid SHA-256 value")
        if path.startswith("/") or "\\" in path or ".." in PurePosixPath(path).parts:
            raise EvidenceError(f"{label}:{number}: unsafe inventory path {path!r}")
        if path in inventory:
            raise EvidenceError(f"{label}:{number}: duplicate inventory entry {path!r}")
        inventory[path] = digest
    if not inventory:
        raise EvidenceError(f"{label}: empty inventory")
    return inventory


def unwrap_actions_artifact(raw: bytes) -> tuple[bytes, dict]:
    """Unwrap the Actions artifact ZIP without writing anything to disk.

    Every read here is bounded: the member count, the sidecar and the inner
    archive all have explicit ceilings, and each read is capped at its own
    declared size so a lying header cannot allocate beyond the cap. A duplicated
    or ambiguous inner/archive-sidecar identity is rejected instead of resolved,
    because picking one would silently choose which bytes the report describes.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            # The entry cap must apply to the whole central directory. Filtering
            # directories first would let a directory-only archive carry any
            # number of entries past the cap, and the cap is the only thing that
            # bounds the scans below.
            all_infos = package.infolist()
            if len(all_infos) > MAX_ENTRIES:
                raise EvidenceError(
                    f"artifact holds {len(all_infos)} entries "
                    f"(files and directories), over the {MAX_ENTRIES}-entry cap")
            infos = [entry for entry in all_infos if not entry.is_dir()]
            del all_infos
            # Linear duplicate scan with an early exit, so a hostile archive
            # cannot turn this into a quadratic pass or a large list. Nine hits
            # are enough to report; the check still fails closed.
            seen: set[str] = set()
            duplicates: list[str] = []
            for entry in infos:
                name = entry.filename
                if name in seen:
                    if name not in duplicates:
                        duplicates.append(name)
                        if len(duplicates) == 9:
                            break
                else:
                    seen.add(name)
            del seen
            if duplicates:
                raise EvidenceError(
                    "artifact holds duplicate member names: "
                    + ", ".join(sorted(duplicates)[:8]))
            names = [entry.filename for entry in infos]
            declared_bytes = sum(entry.file_size for entry in infos)
            if declared_bytes > MAX_ARCHIVE_BYTES:
                raise EvidenceError(
                    f"artifact declares {declared_bytes} bytes, over the "
                    f"{MAX_ARCHIVE_BYTES}-byte cap")
            by_name = {entry.filename: entry for entry in infos}
            archives = [name for name in names if name.endswith(".tar.gz")]
            if len(archives) != 1:
                raise EvidenceError(
                    f"artifact holds {len(archives)} .tar.gz members, expected exactly 1")
            inner = archives[0]
            # A second .tar.gz sidecar for a different archive, or a name that
            # merely ends in .sha256, must not be mistaken for this sidecar.
            sidecars = [name for name in names if name.endswith(".sha256")]
            checksum_name = f"{inner}.sha256"
            unexpected = [name for name in sidecars if name != checksum_name]
            if unexpected:
                raise EvidenceError(
                    "artifact holds checksum members for other archives: "
                    + ", ".join(sorted(unexpected)[:8]))
            shape = {"member": inner, "members": sorted(names), "declared": None}
            if checksum_name in by_name:
                sidecar = by_name[checksum_name]
                if sidecar.file_size > MAX_SIDECAR_BYTES:
                    raise EvidenceError(
                        f"{checksum_name} is {sidecar.file_size} bytes, over the "
                        f"{MAX_SIDECAR_BYTES}-byte cap")
                with package.open(sidecar) as handle:
                    text = bounded_read(handle, sidecar.file_size,
                                        checksum_name).decode("utf-8", "replace")
                fields = text.split()
                if len(fields) != 2 or fields[1].lstrip("*") != inner:
                    raise EvidenceError(f"{checksum_name} does not describe {inner}")
                digest = fields[0].lower()
                if len(digest) != 64 or any(
                        c not in "0123456789abcdef" for c in digest):
                    raise EvidenceError(f"{checksum_name} holds no SHA-256 value")
                shape["declared"] = {"sha256": digest, "name": fields[1]}
            entry = by_name[inner]
            if entry.file_size > MAX_ARCHIVE_BYTES:
                raise EvidenceError(
                    f"{inner} declares {entry.file_size} bytes, over the "
                    f"{MAX_ARCHIVE_BYTES}-byte cap")
            with package.open(entry) as handle:
                data = bounded_read(handle, entry.file_size, inner)
    except zipfile.BadZipFile as error:
        raise EvidenceError(f"artifact ZIP: {error}") from error
    return data, shape


def deviation(code: str, message: str) -> dict:
    return {"code": code, "severity": "deviation", "message": message}


def absent(code: str, message: str) -> dict:
    return {"code": code, "severity": "absent", "message": message}


def collect(abi: str, archive_path: str | None, root_path: str | None) -> dict:
    expected = ABIS[abi]
    occurrences: dict[str, list[dict]] = {}
    findings: list[dict] = []

    if archive_path is not None:
        if not os.path.isfile(archive_path):
            raise EvidenceError(f"archive is not a regular file: {archive_path}")
        size = os.path.getsize(archive_path)
        if size > MAX_ARCHIVE_BYTES:
            raise EvidenceError(
                f"archive is {size} bytes, over the {MAX_ARCHIVE_BYTES}-byte cap")
        with open(archive_path, "rb") as handle:
            raw = handle.read()
        if len(raw) != size:
            raise EvidenceError(f"archive changed while reading: {archive_path}")
        outer_digest = sha256(raw)
        source = {"kind": "package-tar", "name": os.path.basename(archive_path),
                  "bytes": size, "sha256": outer_digest}
        if raw.startswith(b"PK"):
            inner, shape = unwrap_actions_artifact(raw)
            inner_digest = sha256(inner)
            source = {"kind": "actions-artifact-zip",
                      "name": os.path.basename(archive_path),
                      "bytes": size, "sha256": outer_digest,
                      "artifactDigest": "sha256:" + outer_digest,
                      "innerMember": shape["member"],
                      "innerBytes": len(inner), "innerSha256": inner_digest,
                      "innerDeclared": shape["declared"],
                      "artifactMembers": shape["members"]}
            if shape["declared"] is None:
                findings.append(deviation(
                    "artifact-checksum-absent",
                    f"artifact holds no {shape['member']}.sha256 member"))
            elif shape["declared"]["sha256"] != inner_digest:
                raise EvidenceError(
                    "inner .tar.gz SHA-256 differs from its own .sha256 member")
            raw = inner
        try:
            package = tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")
        except tarfile.TarError as error:
            raise EvidenceError(f"package tar: {error}") from error
        with package:
            harvested = read_package_tar(package, abi, occurrences)
    else:
        if not os.path.isdir(root_path):
            raise EvidenceError(f"root is not a directory: {root_path}")
        source = {"kind": "package-root",
                  "name": os.path.basename(os.path.abspath(root_path))}
        harvested = read_package_root(root_path, abi, occurrences)

    manifests, checksums = harvested["manifests"], harvested["checksums"]
    data_zips, summary = harvested["zips"], harvested["summary"]

    manifest_kind = f"build-{abi}.json"
    build_member = (manifest_kind if manifest_kind in manifests
                    else "ci-build-manifest.json" if "ci-build-manifest.json" in manifests
                    else None)
    if build_member is None:
        raise EvidenceError(
            f"package holds no {manifest_kind} or ci-build-manifest.json")
    build = load_json(manifests[build_member], build_member)
    if build.get("architecture") not in (None, abi):
        raise EvidenceError(
            f"{build_member}: architecture {build.get('architecture')!r} is not {abi}")

    inventory_member = f"SHA256SUMS-{abi}"
    inventory = None
    if inventory_member in checksums:
        inventory = sha256_inventory(checksums[inventory_member], inventory_member)
    else:
        findings.append(deviation(
            "package-checksums-absent", f"package holds no {inventory_member}"))

    zip_name = f"{abi}.zip"
    targets = [item for item in data_zips if PurePosixPath(item["member"]).name == zip_name]
    if not targets:
        raise EvidenceError(f"package holds no packaged data ZIP named {zip_name}")
    # A duplicate target container is ambiguous, not merely noisy: two records
    # share one `member` path, so the report cannot say which container each
    # probe hash came from, and the later toolchain.json would silently replace
    # the earlier one. Fail instead of choosing. Duplicate probe members inside
    # one container remain observations by design.
    if len(targets) > 1:
        raise EvidenceError(
            f"package holds {len(targets)} packaged data ZIPs named {zip_name}, "
            "so the target container identity is ambiguous")
    if len({item["member"] for item in data_zips}) != len(data_zips):
        duplicated = sorted({item["member"] for item in data_zips
                             if [other["member"] for other in data_zips].count(
                                 item["member"]) > 1})
        raise EvidenceError(
            "package holds data ZIP members with duplicate paths: "
            + ", ".join(duplicated[:8]))

    zip_reports = []
    toolchain_manifest = None
    toolchain_member = None
    for item in data_zips:
        base = PurePosixPath(item["member"]).name
        report = {"member": item["member"], "layer": "package",
                  "bytes": len(item["data"]), "sha256": sha256(item["data"])}
        if base != zip_name:
            report["role"] = "other-abi"
            zip_reports.append(report)
            continue
        harvested_zip = read_data_zip(item["data"], item["member"], occurrences)
        report["role"] = "target-abi"
        report["entries"] = harvested_zip["summary"]["entries"]
        report["probeMembers"] = sorted(harvested_zip["summary"]["probes"])
        if inventory is not None:
            declared = inventory.get(item["member"])
            if declared is None:
                report["checkSumVerified"] = None
                findings.append(deviation(
                    "data-zip-checksum-absent",
                    f"{inventory_member} lists no entry for {item['member']}"))
            else:
                report["checkSumMember"] = inventory_member
                report["checkSumDeclared"] = declared
                report["checkSumVerified"] = declared == report["sha256"]
                if not report["checkSumVerified"]:
                    raise EvidenceError(
                        f"{item['member']}: SHA-256 differs from {inventory_member}")
        zip_reports.append(report)
        if harvested_zip["toolchain"] is not None:
            if toolchain_manifest is not None:
                raise EvidenceError(
                    f"package holds more than one {zip_name}:toolchain.json")
            toolchain_member = f"{item['member']}:toolchain.json"
            toolchain_manifest = load_json(harvested_zip["toolchain"], toolchain_member)
    if toolchain_manifest is None:
        findings.append(deviation(
            "toolchain-manifest-absent", f"{zip_name} holds no toolchain.json"))

    manifest_checks: list[dict] = []
    if toolchain_manifest is not None:
        actual = {
            "architecture": toolchain_manifest.get("architecture"),
            "targetTriple": toolchain_manifest.get("targetTriple"),
            "llvmVersion": toolchain_manifest.get("llvmVersion"),
            "ndkVersion": toolchain_manifest.get("ndkVersion"),
            "apiLevel": toolchain_manifest.get("apiLevel"),
            "resourceDirectory": toolchain_manifest.get("resourceDirectory"),
            "sysroot": toolchain_manifest.get("sysroot"),
        }
        expectations = [
            ("architecture", abi, actual["architecture"] == abi),
            ("targetTriple", expected["triple"],
             actual["targetTriple"] == expected["triple"]),
            ("llvmVersion", PINNED["llvmVersion"],
             actual["llvmVersion"] == PINNED["llvmVersion"]),
            ("ndkVersion", PINNED["ndkVersion"],
             actual["ndkVersion"] == PINNED["ndkVersion"]),
            ("apiLevel", "integer", isinstance(actual["apiLevel"], int)),
            ("resourceDirectory", "nonempty string",
             isinstance(actual["resourceDirectory"], str)
             and bool(actual["resourceDirectory"])),
            ("sysroot", "sysroot", actual["sysroot"] == "sysroot"),
        ]
        for field, wanted, satisfied in expectations:
            manifest_checks.append({"field": field, "expected": wanted,
                                    "actual": actual[field], "satisfied": satisfied})
        if not manifest_checks[0]["satisfied"]:
            raise EvidenceError(
                f"{toolchain_member}: architecture {actual['architecture']!r} "
                f"is not {abi}")
        for check in manifest_checks:
            if not check["satisfied"]:
                findings.append(deviation(
                    "toolchain-manifest-field",
                    f"{toolchain_member} {check['field']} is {check['actual']!r}, "
                    f"expected {check['expected']!r}"))

    members: list[dict] = []
    for probe in PROBES:
        found = sorted(occurrences.get(probe, []),
                       key=lambda item: (item["layer"] != "data-zip",
                                         item["archive"] or "", item["member"]))
        if not found:
            members.append({"name": probe, "member": None, "status": "absent",
                            "kind": "link-time" if probe in LINK_TIME_PROBES
                            else "runtime"})
            findings.append(absent(
                "probe-absent",
                f"{probe}: no occurrence for {abi} in the package or its data ZIP"))
            continue
        if len(found) > 1:
            # The same probe legitimately appears in two layers: the installed
            # native directory and the packaged data ZIP. Two occurrences
            # inside one archive is a different, reportable fact.
            per_archive: dict[tuple[str, str | None], int] = {}
            for item in found:
                key = (item["layer"], item["archive"])
                per_archive[key] = per_archive.get(key, 0) + 1
            for (layer, archive), count in per_archive.items():
                if count > 1:
                    findings.append(deviation(
                        "probe-duplicate",
                        f"{probe}: {count} occurrences in {layer}"
                        + (f" {archive}" if archive else "")))
        for occurrence in found:
            record = describe(occurrence)
            members.append(record)
            if record.get("format") == "elf-unreadable":
                findings.append(deviation(
                    "elf-unreadable",
                    f"{probe}: {record['problem']} at {record['member']}"))
                continue
            if record.get("machineCode") not in (None, expected["machine"]):
                record["abiMismatch"] = (
                    f"expected {expected['machineName']} ({expected['machine']}), "
                    f"found {record['machineCode']} ({record.get('machine')})")
                findings.append(deviation(
                    "abi-mismatch",
                    f"{probe}: {record['abiMismatch']} at {record['member']}"))
            if record["expectation"]["satisfied"] is False:
                findings.append(deviation(
                    "member-form",
                    f"{probe}: {record['format']}/{record.get('role')} at "
                    f"{record['member']} is not {record['expectation']['kind']}"))

    return {
        "schema": SCHEMA,
        "abi": abi,
        "expectedMachine": expected["machineName"],
        "expectedMachineCode": expected["machine"],
        "expectedTriple": expected["triple"],
        "source": source,
        "provenance": {},
        "build": {
            "member": build_member,
            **{key: build.get(key) for key in
               ("platform", "architecture", "sourceCommit", "sourceDirty",
                "runId", "runAttempt", "runUrl", "packagerSha256",
                "llvmVersion", "ndkVersion", "deviceExecutionVerified")},
        },
        "package": {
            "entries": summary["entries"],
            "declaredBytes": summary["declaredBytes"],
            "readBytes": summary["readBytes"],
            "skipped": summary["skipped"],
            "checksumMember": inventory_member if inventory is not None else None,
            "checksumEntries": len(inventory) if inventory is not None else 0,
            "dataZips": zip_reports,
            "toolchainManifest": {"member": toolchain_member, "checks": manifest_checks},
        },
        "members": members,
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inventory Android link-time and runtime inputs for one ABI.",
        epilog="Exit codes: 0 clean, 1 unreadable or self-contradictory evidence, "
               "2 usage, 3 absent probe without --allow-absent-probe.")
    parser.add_argument("--abi", required=True, choices=sorted(ABIS),
                        help="packaged ABI to inventory")
    parser.add_argument("--archive",
                        help="Actions artifact ZIP or the inner package .tar.gz")
    parser.add_argument("--root", help="already extracted native package directory")
    parser.add_argument("--expected-run-id", dest="run_id",
                        help="producer run ID that must match the package manifest")
    parser.add_argument("--expected-run-attempt", dest="run_attempt",
                        help="producer run attempt that must match the package manifest")
    parser.add_argument("--expected-head-sha", dest="head_sha",
                        help="the run's claimed head SHA, recorded but not compared")
    parser.add_argument("--repository", help="owner/repository, recorded verbatim")
    parser.add_argument("--allow-absent-probe", action="store_true",
                        help="report absent probes without failing on them")
    args = parser.parse_args()
    if bool(args.archive) == bool(args.root):
        parser.error("give exactly one of --archive or --root")

    try:
        document = collect(args.abi, args.archive, args.root)
    except EvidenceError as error:
        print(f"link-input evidence failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, struct.error, RuntimeError,
            tarfile.TarError, zipfile.BadZipFile) as error:
        print(f"link-input evidence failed: {error}", file=sys.stderr)
        return 1

    build = document["build"]
    document["provenance"] = {
        "repository": args.repository,
        "runId": args.run_id,
        "runAttempt": args.run_attempt,
        "headSha": args.head_sha,
    }
    # The artifact/package digest is the identity. The run's claimed head SHA is
    # not the checked-out revision: a pull_request run reports the merge ref as
    # github.sha, and the package records that merged commit as sourceCommit.
    # Both are reported side by side and never conflated.
    document["identity"] = {
        "packageDigest": (document["source"].get("artifactDigest")
                          or ("sha256:" + document["source"]["sha256"]
                              if document["source"].get("sha256") else None)),
        "packageSha256": document["source"].get("sha256"),
        "innerSha256": document["source"].get("innerSha256"),
        "sourceCommit": build.get("sourceCommit"),
        "sourceDirty": build.get("sourceDirty"),
        "claimedHeadSha": args.head_sha,
        "headShaComparedToSourceCommit": False,
    }

    for field, wanted in (("runId", args.run_id), ("runAttempt", args.run_attempt)):
        if wanted is not None and str(wanted) != str(build.get(field)):
            print(f"link-input evidence failed: build manifest {field} is "
                  f"{build.get(field)!r}, expected {wanted!r}", file=sys.stderr)
            return 1

    json.dump(document, sys.stdout, indent=2)
    sys.stdout.write("\n")

    absences = [item for item in document["findings"] if item["severity"] == "absent"]
    deviations = [item for item in document["findings"] if item["severity"] == "deviation"]
    failing = bool(absences) and not args.allow_absent_probe
    for item in deviations:
        print(f"deviation: {item['message']}", file=sys.stderr)
    for item in absences:
        print(f"{'failure' if failing else 'deviation'}: {item['message']}",
              file=sys.stderr)
    return 3 if failing else 0


if __name__ == "__main__":
    raise SystemExit(main())
