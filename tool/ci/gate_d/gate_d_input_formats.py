"""Pinned NDK tool inspection and ordered regular-ar identity for Gate D.

ELF structural tables, relocations and symbol versions come from llvm-readelf,
not a second ELF parser. The small ELF identification summary is independently
checked against the requested ABI. ar parsing preserves names and ordinals;
it never extracts by member name, collapses duplicate names, or repacks bytes.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time

from gate_d_input_package import CHUNK, InputError, no_symlink_path, read_regular, require

NDK_VERSION = "27.0.12077973"
LLVM_VERSION = "15.0.7"
ELF_MAGIC = b"\x7fELF"
AR_MAGIC = b"!<arch>\n"
THIN_MAGIC = b"!<thin>\n"
MAX_TOOL_BYTES = 64 << 20
MAX_MEMBER_COUNT = 100000
MAX_PROFILE_BYTES = 256 << 20
MACHINES = {"arm64-v8a": 183, "x86_64": 62}
TABLES = {
    "fileHeader": "--file-header",
    "programHeaders": "--program-headers",
    "sectionHeaders": "--sections",
    "dynamicTable": "--dynamic",
    "symbols": "--symbols",
    "relocations": "--relocations",
    "symbolVersions": "--version-info",
}


def run_tool(arguments: list[str], maximum: int = MAX_TOOL_BYTES) -> str:
    """Keep tool output out of an unbounded PIPE; retain complete output only."""
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(arguments, stdout=output, stderr=errors,
                                       env={**os.environ, "LC_ALL": "C"})
            deadline = time.monotonic() + 120
            try:
                while process.poll() is None:
                    require(time.monotonic() < deadline, f"tool timed out: {arguments[0]}")
                    require(os.fstat(output.fileno()).st_size <= maximum and
                            os.fstat(errors.fileno()).st_size <= maximum,
                            f"tool output exceeded diagnostic cap: {arguments[0]}")
                    time.sleep(0.05)
                code = process.returncode
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        except OSError as error:
            raise InputError(f"cannot start pinned tool: {arguments[0]}: {error}") from error
        require(output.tell() <= maximum and errors.tell() <= maximum,
                f"tool output exceeded diagnostic cap: {arguments[0]}")
        output.seek(0)
        errors.seek(0)
        stdout = output.read(maximum + 1).decode("utf-8", "strict")
        stderr = errors.read(maximum + 1).decode("utf-8", "strict")
    require(code == 0 and not stderr.strip(),
            f"pinned tool failed or reported an incomplete table: {arguments[0]}: "
            f"exit={code}, stderr={stderr[:1024]!r}")
    return stdout


class LlvmTools:
    def __init__(self) -> None:
        home = os.environ.get("ANDROID_NDK_HOME") or os.environ.get("ANDROID_NDK_ROOT")
        if home is None:
            sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
            require(bool(sdk), "ANDROID_HOME or ANDROID_NDK_HOME is required")
            home = str(Path(sdk) / "ndk" / NDK_VERSION)
        self.root = no_symlink_path(Path(home), directory=True)
        properties = (self.root / "source.properties").read_text(encoding="utf-8")
        require(re.search(r"(?m)^Pkg\.Revision\s*=\s*" + re.escape(NDK_VERSION) +
                          r"\s*$", properties) is not None, "NDK revision mismatch")
        binary = self.root / "toolchains/llvm/prebuilt/linux-x86_64/bin"
        # NDK tools can themselves be in-tree symlinks. Resolve them once and
        # require their real regular targets to remain within this exact NDK.
        self.readelf = (binary / "llvm-readelf").resolve(strict=True)
        self.ar = (binary / "llvm-ar").resolve(strict=True)
        for tool in (self.readelf, self.ar):
            require(tool.is_relative_to(self.root), "NDK tool escapes the pinned SDK")
            no_symlink_path(tool)
        self.description = {
            "ndkVersion": NDK_VERSION,
            "llvmVersion": LLVM_VERSION,
            "readelfVersion": run_tool([str(self.readelf), "--version"], 65536).strip(),
            "arVersion": run_tool([str(self.ar), "--version"], 65536).strip(),
            "elfInspector": "NDK llvm-readelf; complete named text tables",
        }
        self.profile_bytes = 0

    def elf(self, path: Path, abi: str) -> dict:
        original = read_regular(path)[0]
        header = elf_identity(path, abi)
        arguments = [str(self.readelf), "--wide"] + list(TABLES.values()) + [str(path)]
        text = run_tool(arguments)
        require(read_regular(path)[0] == original, "ELF bytes changed during tool inspection")
        self.profile_bytes += len(text.encode("utf-8"))
        require(self.profile_bytes <= MAX_PROFILE_BYTES,
                "ELF table evidence exceeds diagnostic total cap")
        # A single LLVM invocation per object keeps the complete original
        # archives affordable without inventing a second table parser. These
        # are the exact requested table families, not prefix-only inspection.
        text = text.replace(str(path), "<input>")
        tables = {"requested": list(TABLES), "llvmReadelf": text}
        dynamic = text
        needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dynamic)
        sonames = re.findall(r"\(SONAME\).*?\[([^\]]+)\]", dynamic)
        rpaths = re.findall(r"\(RPATH\).*?\[([^\]]*)\]", dynamic)
        runpaths = re.findall(r"\(RUNPATH\).*?\[([^\]]*)\]", dynamic)
        require(len(sonames) <= 1, "ELF has ambiguous SONAME entries")
        return {
            "kind": "elf",
            "header": header,
            "needed": needed,
            "soname": sonames[0] if sonames else None,
            "rpath": rpaths,
            "runpath": runpaths,
            "tables": tables,
            "structuralInspection": "pinned-llvm-readelf-complete-output",
            "loadOrExecObserved": None,
        }

    def archive(self, path: Path, abi: str, scratch: Path) -> dict:
        original = read_regular(path)[0]
        members = archive_members(path)
        member_root = Path(tempfile.mkdtemp(prefix="ar-members-", dir=scratch))
        for row in members:
            if row["role"] != "object":
                continue
            member = member_root / f"ar-member-{row['ordinal']:06d}.elf"
            with path.open("rb") as source, member.open("xb") as target:
                source.seek(row["dataOffset"])
                remaining = row["size"]
                while remaining:
                    block = source.read(min(CHUNK, remaining))
                    require(bool(block), "archive member truncated during inspection")
                    target.write(block)
                    remaining -= len(block)
            require(read_regular(member)[0] == {key: row[key] for key in ("size", "sha256")},
                    "archive member bytes changed during copy")
            row["profile"] = self.elf(member, abi)
        require(read_regular(path)[0] == original, "archive changed during inspection")
        return {
            "kind": "ar",
            "format": "regular-ar",
            "thin": False,
            "memberNamePolicy": "ordered; repeated names preserved",
            "members": members,
            "observedLinkerReads": None,
        }


def elf_identity(path: Path, abi: str) -> dict:
    """Decode only the fixed ELF64 header, leaving all tables to LLVM."""
    with path.open("rb") as source:
        raw = source.read(64)
    require(len(raw) == 64 and raw[:4] == ELF_MAGIC, "truncated or non-ELF input")
    require(raw[4:7] == b"\x02\x01\x01", "input is not ELF64 little-endian v1")
    (kind, machine, version, entry, phoff, shoff, flags, ehsize, phentsize,
     phnum, shentsize, shnum, shstrndx) = struct.unpack_from("<HHIQQQIHHHHHH", raw, 16)
    require(machine == MACHINES[abi], f"ELF machine does not match {abi}")
    require(version == 1 and ehsize == 64, "invalid ELF version or header size")
    return {
        "class": 64, "endian": "little", "osabi": raw[7], "abiVersion": raw[8],
        "eType": kind, "machine": machine, "entry": entry, "flags": flags,
        "programHeaderOffset": phoff, "programHeaderEntrySize": phentsize,
        "programHeaderCount": phnum, "sectionHeaderOffset": shoff,
        "sectionHeaderEntrySize": shentsize, "sectionHeaderCount": shnum,
        "sectionNameTableIndex": shstrndx,
    }


def _decimal(raw: bytes, label: str) -> int:
    require(re.fullmatch(rb"[0-9]+ *", raw) is not None, f"invalid ar {label}")
    return int(raw.rstrip())


def _hash_region(source, offset: int, size: int) -> str:
    source.seek(offset)
    digest = hashlib.sha256()
    while size:
        block = source.read(min(size, CHUNK))
        require(bool(block), "truncated ar member")
        digest.update(block)
        size -= len(block)
    return digest.hexdigest()


def _name(raw: bytes) -> str:
    try:
        name = raw.decode("utf-8", "strict")
    except UnicodeError as error:
        raise InputError("ar member name is not UTF-8") from error
    require(bool(name) and len(raw) <= 4096 and
            not any(ord(c) < 32 or ord(c) == 127 for c in name),
            "invalid ar member name")
    require("/" not in name and "\\" not in name and ":" not in name and
            name not in (".", ".."), "external/path-like ar member name")
    return name


def archive_members(path: Path) -> list[dict]:
    """Read regular GNU/BSD ar records without resolving any external path."""
    size = path.stat().st_size
    rows = []
    names = None
    with path.open("rb") as source:
        magic = source.read(8)
        require(magic != THIN_MAGIC, "thin archives are not diagnostic inputs")
        require(magic == AR_MAGIC, "invalid regular ar magic")
        offset = 8
        while offset < size:
            require(len(rows) < MAX_MEMBER_COUNT and offset + 60 <= size,
                    "ar member header exceeds count/file extent")
            source.seek(offset)
            header = source.read(60)
            require(len(header) == 60 and header[58:60] == b"`\n",
                    "invalid ar member header terminator")
            require(all(32 <= c < 127 for c in header[:58]), "non-ASCII ar header")
            stored_size = _decimal(header[48:58], "member size")
            data_offset = offset + 60
            end = data_offset + stored_size
            require(end <= size, "ar member data exceeds file extent")
            token = header[:16].rstrip(b" ")
            role = "object"
            name_bytes = None
            payload_offset = data_offset
            payload_size = stored_size
            if token == b"//":
                require(names is None and stored_size <= (8 << 20),
                        "duplicate/oversized ar name table")
                source.seek(data_offset)
                names = source.read(stored_size)
                require(names.endswith(b"\n") or not names, "unterminated ar name table")
                name = "//"
                role = "name-table"
            elif token in (b"/", b"/SYM64/"):
                name = token.decode("ascii")
                role = "symbol-table"
            elif token.startswith(b"#1/"):
                length = _decimal(token[3:], "BSD name length")
                require(0 < length <= min(stored_size, 4096), "invalid BSD ar name length")
                source.seek(data_offset)
                name_bytes = source.read(length).rstrip(b"\x00")
                payload_offset += length
                payload_size -= length
                name = _name(name_bytes)
                if name in ("__.SYMDEF", "__.SYMDEF SORTED", "__.SYMDEF_64",
                            "__.SYMDEF_64 SORTED"):
                    role = "symbol-table"
            elif token.startswith(b"/"):
                require(names is not None, "ar name reference precedes name table")
                index = _decimal(token[1:], "GNU name offset")
                require(index < len(names) and (index == 0 or names[index - 1:index] == b"\n"),
                        "ar GNU name offset is not a table-entry boundary")
                stop = names.find(b"/\n", index)
                require(stop >= index, "unterminated ar GNU long name")
                name = _name(names[index:stop])
            else:
                name = _name(token[:-1] if token.endswith(b"/") else token)
                if name in ("__.SYMDEF", "__.SYMDEF SORTED", "__.SYMDEF_64",
                            "__.SYMDEF_64 SORTED"):
                    role = "symbol-table"
            source.seek(payload_offset)
            prefix = source.read(min(8, payload_size))
            if role == "object":
                require(prefix not in (AR_MAGIC, THIN_MAGIC), "nested ar member")
                require(prefix.startswith(ELF_MAGIC), "undeclared/non-ELF ar object member")
            row = {
                "ordinal": len(rows), "headerName": token.decode("ascii"),
                "name": name, "offset": offset, "dataOffset": payload_offset,
                "size": payload_size,
                "sha256": _hash_region(source, payload_offset, payload_size),
                "storedSize": stored_size,
                "storedSha256": _hash_region(source, data_offset, stored_size),
                "role": role, "profile": None,
            }
            rows.append(row)
            offset = end + stored_size % 2
            if stored_size % 2:
                source.seek(end)
                require(source.read(1) == b"\n", "invalid ar alignment padding")
            require(offset <= size, "ar padding exceeds file extent")
        require(offset == size and bool(rows), "empty or truncated ar archive")
        _validate_symbol_tables(source, rows)
    return rows


def _validate_symbol_tables(source, rows: list[dict]) -> None:
    """Validate GNU symbol offsets; retain BSD tables for the LLVM inspection."""
    offsets = {row["offset"] for row in rows if row["role"] == "object"}
    for row in rows:
        if row["role"] != "symbol-table" or row["name"] not in ("/", "/SYM64/"):
            continue
        width = 8 if row["name"] == "/SYM64/" else 4
        require(row["size"] >= width, "truncated GNU ar symbol table")
        source.seek(row["dataOffset"])
        count = int.from_bytes(source.read(width), "big")
        require(count <= 1000000 and width + count * width <= row["size"],
                "GNU ar symbol table exceeds declared extent/count cap")
        for _ in range(count):
            require(int.from_bytes(source.read(width), "big") in offsets,
                    "GNU ar symbol table refers to a non-object header")
        remaining = row["size"] - width - count * width
        require(remaining <= (32 << 20), "GNU ar symbol strings exceed cap")
        strings = source.read(remaining)
        require(strings.endswith(b"\x00") or count == 0, "unterminated ar symbol name")
        names = strings.split(b"\x00")
        require(len(names) - 1 >= count, "missing GNU ar symbol names")
        source.seek(row["dataOffset"] + width)
        by_offset = {item["offset"]: item["ordinal"] for item in rows}
        symbols = []
        for index in range(count):
            target = int.from_bytes(source.read(width), "big")
            symbols.append({"name": names[index].decode("utf-8", "strict"),
                            "memberOffset": target, "memberOrdinal": by_offset[target]})
        row["symbolCount"] = count
        row["symbols"] = symbols
