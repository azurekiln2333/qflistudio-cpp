"""Bounded package and ZIP readers for the hosted Gate D input collector.

These are diagnostic limits, not a production manifest or eligibility policy.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

CHUNK = 65536
MAX_FILE_BYTES = 256 << 20
MAX_TOTAL_BYTES = 2 << 30
MAX_ENTRIES = 100000
MAX_JSON_BYTES = 8 << 20


class InputError(ValueError):
    """The input cannot support a complete, unambiguous diagnostic receipt."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise InputError(message)


def relative_path(value: str) -> str:
    require(isinstance(value, str) and bool(value), "empty member path")
    require(len(value.encode("utf-8")) <= 1024, "member path is too long")
    require(not any(ord(c) < 32 or ord(c) == 127 for c in value),
            f"control character in member path: {value!r}")
    require("\\" not in value and ":" not in value, f"unsafe member path: {value!r}")
    parts = value.split("/")
    require(all(p not in ("", ".", "..") and len(p.encode("utf-8")) <= 255
                for p in parts), f"noncanonical member path: {value!r}")
    require(not PurePosixPath(value).is_absolute(), f"absolute member path: {value!r}")
    return value


def no_symlink_path(path: Path, *, directory: bool = False) -> Path:
    path = Path(os.path.abspath(path))
    for component in (path, *path.parents):
        require(not component.is_symlink(), f"symlink in input path: {component}")
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode),
            f"wrong file kind: {path}")
    return path


def identity(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_uid,
            info.st_nlink, info.st_mtime_ns, info.st_ctime_ns)


def read_regular(path: Path, *, maximum: int = MAX_FILE_BYTES,
                 destination: Path | None = None, retain: bool = False) -> tuple[dict, bytes]:
    no_symlink_path(path)
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as source:
        before = os.fstat(source.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                f"nonregular or hard-linked input: {path}")
        require(0 <= before.st_size <= maximum, f"file exceeds byte cap: {path}")
        digest = hashlib.sha256()
        size = 0
        chunks = []
        target = destination.open("xb") if destination is not None else None
        try:
            while block := source.read(CHUNK):
                size += len(block)
                require(size <= maximum and size <= before.st_size,
                        f"file grew while reading: {path}")
                digest.update(block)
                if retain:
                    chunks.append(block)
                if target is not None:
                    target.write(block)
            require(size == before.st_size, f"file shrank while reading: {path}")
            require(identity(before) == identity(os.fstat(source.fileno())) ==
                    identity(path.lstat()), f"file changed while reading: {path}")
        finally:
            if target is not None:
                target.close()
    return {"size": size, "sha256": digest.hexdigest()}, b"".join(chunks)


def strict_json(raw: bytes, label: str) -> dict:
    require(len(raw) <= MAX_JSON_BYTES, f"JSON exceeds cap: {label}")

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, f"duplicate JSON key {key!r}: {label}")
            result[key] = value
        return result

    def nonfinite(value):
        raise InputError(f"nonfinite JSON value {value}: {label}")

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                            parse_constant=nonfinite)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"invalid JSON {label}: {error}") from error
    require(isinstance(result, dict), f"JSON root is not an object: {label}")
    return result


def checksum_inventory(raw: bytes) -> dict[str, str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise InputError("checksum inventory is not UTF-8") from error
    require(text.endswith("\n"), "checksum inventory has no final newline")
    rows = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        require(match is not None, f"invalid checksum row: {line!r}")
        digest, name = match.groups()
        relative_path(name)
        require(name not in rows, f"duplicate checksum member: {name}")
        rows[name] = digest
        require(len(rows) <= MAX_ENTRIES, "checksum inventory exceeds entry cap")
    require(bool(rows), "empty checksum inventory")
    return rows


def inspect_package(root: Path, abi: str) -> dict[str, dict]:
    root = no_symlink_path(root, directory=True)
    members = {}
    count = total = 0
    for current, directories, files in os.walk(root, followlinks=False):
        for name in sorted(directories + files):
            count += 1
            require(count <= MAX_ENTRIES, "package exceeds entry cap")
            path = Path(current) / name
            relative = relative_path(path.relative_to(root).as_posix())
            info = path.lstat()
            require(not stat.S_ISLNK(info.st_mode), f"package symlink: {relative}")
            if stat.S_ISDIR(info.st_mode):
                continue
            require(stat.S_ISREG(info.st_mode), f"nonregular package member: {relative}")
            metadata, _ = read_regular(path)
            total += metadata["size"]
            require(total <= MAX_TOTAL_BYTES, "package exceeds total byte cap")
            members[relative] = {"path": relative, **metadata}
    inventory_name = f"SHA256SUMS-{abi}"
    require(inventory_name in members, f"missing inventory: {inventory_name}")
    _, raw = read_regular(root / inventory_name, maximum=MAX_JSON_BYTES, retain=True)
    inventory = checksum_inventory(raw)
    require(set(inventory) == set(members) - {inventory_name},
            "package checksum coverage differs from actual regular members")
    for name, digest in inventory.items():
        require(members[name]["sha256"] == digest, f"package checksum mismatch: {name}")
    return members


def zip_members(archive: zipfile.ZipFile, *, maximum: int = MAX_FILE_BYTES) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    require(len(infos) <= MAX_ENTRIES, "resource ZIP exceeds entry cap")
    seen = set()
    regular = set()
    total = 0
    for entry in infos:
        require(entry.filename == entry.orig_filename, "NUL-truncated ZIP filename")
        name = relative_path(entry.filename[:-1] if entry.is_dir() else entry.filename)
        require(name not in seen, f"duplicate ZIP member: {name}")
        seen.add(name)
        mode = (entry.external_attr >> 16) & 0xFFFF
        kind = stat.S_IFMT(mode)
        require(kind in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG),
                f"nonregular resource ZIP member: {name}")
        require(not entry.flag_bits & 1, f"encrypted resource ZIP member: {name}")
        require(entry.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                f"unsupported ZIP compression: {name}")
        require(0 <= entry.file_size <= maximum, f"ZIP member exceeds cap: {name}")
        total += entry.file_size
        require(total <= MAX_TOTAL_BYTES, "resource ZIP exceeds decoded byte cap")
        if entry.is_dir():
            require(entry.file_size == 0, f"nonempty ZIP directory: {name}")
        else:
            regular.add(name)
    for name in seen:
        require(not any(parent.as_posix() in regular
                        for parent in PurePosixPath(name).parents
                        if parent.as_posix() != "."), f"ZIP file/ancestor collision: {name}")
    return [entry for entry in infos if not entry.is_dir()]


def read_zip_member(archive: zipfile.ZipFile, entry: zipfile.ZipInfo,
                    destination: Path, *, maximum: int = MAX_FILE_BYTES) -> dict:
    digest = hashlib.sha256()
    size = 0
    with archive.open(entry) as source, destination.open("xb") as target:
        while block := source.read(CHUNK):
            size += len(block)
            require(size <= entry.file_size and size <= maximum,
                    f"ZIP member expanded past declared size: {entry.filename}")
            digest.update(block)
            target.write(block)
    require(size == entry.file_size, f"ZIP member size mismatch: {entry.filename}")
    return {"path": entry.filename, "size": size, "sha256": digest.hexdigest()}
