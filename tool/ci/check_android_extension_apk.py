#!/usr/bin/env python3
"""Verify one generated Android toolchain extension APK on a hosted runner.

This check owns package truth for the pure Android extension only:

* exactly one unsigned APK under the explicit Gradle ``release`` output root;
* the merged manifest package, version, SDK levels and no-debuggable state;
* no component, permission or instrumentation entry;
* ``hasCode=false`` and ``extractNativeLibs=true`` in the merged manifest;
* every ``meta-data`` reference bound to its own string resource id and value;
* the seven contract meta-data keys, including camelCase ``assetsVersion``,
  mapped to the owner-local ``qfli_toolchain_assets_version`` resource;
* all seven compiled string resources equal the staged metadata values;
* both ABI native inventories, raw member bytes and hashes;
* every staged ``assets/qfli-toolchain`` member matched by size and SHA-256;
* no undeclared APK asset, no DEX entry, no native entry outside the inventory.

The staged input root is the explicit generated Gradle input directory written
by ``native/toolchain/stage-android-extension.py``. The staged XML is already
Android-escaped and XML-escaped, so this module decodes it independently and
compares the result with the values AAPT compiled into the APK.

It does not build, sign, install or execute the APK. 16 KiB ELF/ZIP alignment
belongs to the staging and ZIP gates. Next-UID execution proof is owned by the
Next reusable gate and is never asserted here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
import zipfile
import zlib


PACKAGE_NAME = "com.azurekiln.qfli.cpp.toolchain"
ABIS = ("arm64-v8a", "x86_64")
DRIVER_NAME = "libqfli_toolchain.so"
PROTOCOL = "qfli-toolchain/1"
MANIFEST_ASSET = "qfli-toolchain/manifest.json"
CAPABILITIES_ASSET = "qfli-toolchain/capabilities.json"
METADATA_RESOURCE = "res/values/qfli_toolchain_metadata.xml"
META_PREFIX = "com.azurekiln.qfli.toolchain."
# Resources written by the owner-local staging adapter.
STRING_RESOURCES = (
    ("protocol", "qfli_toolchain_protocol"),
    ("language", "qfli_toolchain_language"),
    ("version", "qfli_toolchain_version"),
    ("actions", "qfli_toolchain_actions"),
    ("commands", "qfli_toolchain_commands"),
    ("assets_version", "qfli_toolchain_assets_version"),
    ("manifest", "qfli_toolchain_manifest"),
)
RESOURCE_NAMES = tuple(name for _, name in STRING_RESOURCES)
# External contract keys, as frozen by the cross-toolchain design: the merged
# manifest meta-data names use camelCase ``assetsVersion``.  The staged JSON
# and resource names keep the owner-local ``assets_version`` spelling, so the
# mapping between the two is stated here instead of derived from one list.
MANIFEST_METADATA_KEYS = (
    "protocol",
    "language",
    "version",
    "actions",
    "commands",
    "assetsVersion",
    "manifest",
)
MANIFEST_KEY_FOR_RESOURCE = {
    "protocol": "protocol",
    "language": "language",
    "version": "version",
    "actions": "actions",
    "commands": "commands",
    "assets_version": "assetsVersion",
    "manifest": "manifest",
}
RESOURCE_KEY_FOR_MANIFEST = {external: key
                             for key, external in MANIFEST_KEY_FOR_RESOURCE.items()}
FORMAT_VERSION = re.compile(r"[0-9][A-Za-z0-9._-]{0,63}")
FORMAT_SHA256 = re.compile(r"[0-9a-f]{64}")
FORMAT_NATIVE_FILE = re.compile(r"lib[A-Za-z0-9_.+-]*\.so")
FORMAT_DEX = re.compile(r"classes[0-9]*\.dex")
FORMAT_SIGNATURE = re.compile(r"META-INF/[^/]+\.(?:SF|RSA|DSA|EC)", re.IGNORECASE)
COMPONENT_TAGS = frozenset(
    ("activity", "activity-alias", "service", "receiver", "provider", "instrumentation")
)
MAX_APK_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_NATIVE_MEMBER_BYTES = 512 * 1024 * 1024
MAX_ASSET_BYTES = 1024 * 1024 * 1024
MAX_ASSET_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
MAX_ZIP_ENTRIES = 20000
MAX_STAGED_JSON_BYTES = 1024 * 1024
MAX_STAGED_XML_BYTES = 64 * 1024
MAX_GRADLE_BYTES = 256 * 1024
MAX_AAPT_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_AAPT_DIAGNOSTIC_BYTES = 4 * 1024
MAX_RESOURCE_BYTES = 16 * 1024
MAX_RESOURCE_TOTAL_BYTES = 32 * 1024
AAPT_TIMEOUT_SECONDS = 300
APK_SIGNING_MAGIC = b"APK Sig Block 42"
ZIP_END_OF_CENTRAL_DIRECTORY = b"PK\x05\x06"


class ApkCheckError(ValueError):
    """A deterministic package or staged input contract failure."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ApkCheckError(message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_text(path: Path, label: str, limit: int) -> str:
    require(path.is_file() and not path.is_symlink(), f"{label} is missing or not regular")
    require(path.stat().st_size <= limit, f"{label} exceeds {limit} bytes")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ApkCheckError(f"{label} is not UTF-8 text") from error


def _read_json(path: Path, label: str, limit: int = MAX_STAGED_JSON_BYTES) -> dict:
    text = _read_text(path, label, limit)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise ApkCheckError(f"{label} is not valid JSON") from error
    require(isinstance(value, dict), f"{label} must contain an object")
    return value


def staged_file(root: Path, relative: str) -> Path:
    """Resolve one staged relative path without following links."""
    require(root.is_absolute(), "staged root must be an absolute path")
    root = root.resolve()
    require(relative and "\\" not in relative and "\x00" not in relative,
            f"staged path is not canonical: {relative!r}")
    parts = relative.split("/")
    require(all(part not in ("", ".", "..") for part in parts),
            f"staged path is not canonical: {relative}")
    candidate = root
    for part in parts:
        candidate = candidate / part
        require(not candidate.is_symlink(), f"staged path crosses a link: {relative}")
    path = candidate.resolve(strict=False)
    require(path == root or root in path.parents, f"staged path escapes the root: {relative}")
    return path


def discover_release_apk(release_root: Path) -> Path:
    """Return the single APK under an explicit Gradle release output root.

    The root is supplied by the caller, so no AGP version-layout guess and no
    ``app-release-unsigned.apk`` basename assumption is made.  Zero or several
    APKs fail; signature state is checked separately by :func:`verify_unsigned`.
    """
    require(release_root.is_absolute(), "release root must be an absolute path")
    require(release_root.is_dir() and not release_root.is_symlink(),
            f"release root is missing or not a directory: {release_root}")
    apks: list[Path] = []
    for directory, subdirectories, filenames in os.walk(release_root, followlinks=False):
        subdirectories[:] = sorted(
            name for name in subdirectories
            if not (Path(directory) / name).is_symlink()
        )
        for name in sorted(filenames):
            candidate = Path(directory) / name
            if candidate.suffix == ".apk" and candidate.is_file() and not candidate.is_symlink():
                apks.append(candidate)
    require(len(apks) == 1,
            f"expected exactly one APK under {release_root}, found {len(apks)}")
    apk = apks[0]
    require(apk.stat().st_size > 0, f"APK is empty: {apk.name}")
    require(apk.stat().st_size <= MAX_APK_BYTES, f"APK exceeds {MAX_APK_BYTES} bytes")
    return apk


def _has_apk_signing_block(apk: Path) -> bool:
    """Detect an in-APK Signing Block (v2/v3) before the central directory.

    The on-disk layout is::

        size(8) | id-value pairs | size(8) | "APK Sig Block 42"(16)

    ``size`` excludes only the leading size field. After the bounded EOCD
    search, read the 24-byte footer at ``central_offset - 24`` and the leading
    8-byte size; never allocate or read using a pair's declared length. A
    recognized footer with invalid sizes is malformed, not proof of unsigned
    output. Detached v4 ``.idsig`` files are outside this APK-only check.
    """
    size = apk.stat().st_size
    require(size >= 32, "APK is too small to contain a ZIP archive")
    with apk.open("rb") as stream:
        # The EOCD itself is 22 bytes; its ZIP comment can be 65535 bytes.
        window = min(size, 22 + 0xFFFF)
        stream.seek(size - window)
        tail = stream.read(window)
        eocd = tail.rfind(ZIP_END_OF_CENTRAL_DIRECTORY)
        while eocd >= 0:
            if eocd + 22 <= len(tail):
                (comment_size,) = struct.unpack_from("<H", tail, eocd + 20)
                if eocd + 22 + comment_size == len(tail):
                    break
            eocd = tail.rfind(ZIP_END_OF_CENTRAL_DIRECTORY, 0, eocd)
        require(eocd >= 0, "APK has no complete ZIP end-of-central-directory record")
        (central_offset,) = struct.unpack_from("<I", tail, eocd + 16)
        require(central_offset <= size - window + eocd,
                "APK central directory offset is outside the file")
        if central_offset < 32:
            # No room for the leading size and the 24-byte footer.
            return False
        stream.seek(central_offset - 24)
        footer = stream.read(24)
        require(len(footer) == 24, "APK central directory footer is truncated")
        if footer[8:] != APK_SIGNING_MAGIC:
            return False
        (block_size,) = struct.unpack_from("<Q", footer)
        require(24 <= block_size <= central_offset - 8,
                "APK Signing Block size is outside its bounded pre-directory region")
        stream.seek(central_offset - block_size - 8)
        header = stream.read(8)
    require(len(header) == 8, "APK Signing Block leading size is truncated")
    (leading_size,) = struct.unpack("<Q", header)
    require(leading_size == block_size, "APK Signing Block size fields differ")
    return True


def _zip_entry_names(apk: Path) -> list[str]:
    try:
        with zipfile.ZipFile(apk) as archive:
            infos = archive.infolist()
    except (OSError, zipfile.BadZipFile) as error:
        raise ApkCheckError(f"APK is not a readable ZIP archive: {error}") from error
    require(len(infos) <= MAX_ZIP_ENTRIES,
            f"APK has {len(infos)} entries, limit is {MAX_ZIP_ENTRIES}")
    names: list[str] = []
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        require(name == name.strip(), f"APK entry has surrounding whitespace: {name!r}")
        require("\\" not in name and "\x00" not in name,
                f"APK entry is not canonical: {name!r}")
        if info.is_dir():
            continue
        require(not info.flag_bits & 0x1, f"APK entry is encrypted: {name}")
        require(name not in seen, f"APK contains a duplicate entry: {name}")
        seen.add(name)
        names.append(name)
    require(names, "APK contains no file entries")
    return names


def verify_unsigned(apk: Path, names: list[str]) -> dict:
    """Prove the APK carries no v1 entries or in-APK Signing Block."""
    v1 = sorted(name for name in names if FORMAT_SIGNATURE.fullmatch(name))
    require(not v1, f"APK carries v1 signature entries: {v1}")
    require(not _has_apk_signing_block(apk),
            "APK carries an APK Signing Block; the release build must be unsigned")
    return {"sha256": sha256_file(apk), "size": apk.stat().st_size,
            "v1Entries": [], "signingBlock": False}


# --- Compiled Android binary XML (AXML) -----------------------------------

ANDROID_NS = "http://schemas.android.com/apk/res/android"
CHUNK_STRING_POOL = 0x0001
CHUNK_XML = 0x0003
CHUNK_XML_RESOURCE_MAP = 0x0180
CHUNK_XML_START_NAMESPACE = 0x0100
CHUNK_XML_END_NAMESPACE = 0x0101
CHUNK_XML_START_ELEMENT = 0x0102
CHUNK_XML_END_ELEMENT = 0x0103
CHUNK_XML_CDATA = 0x0104
STRING_POOL_UTF8 = 0x100
TYPE_REFERENCE = 0x01
TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
TYPE_INT_HEX = 0x11
TYPE_INT_BOOLEAN = 0x12
BOOLEAN_TRUE = 0xFFFFFFFF


def _chunk_header(data: bytes, offset: int, limit: int, label: str) -> tuple[int, int, int]:
    require(offset + 8 <= limit, f"{label}: truncated chunk header")
    chunk_type, header_size, size = struct.unpack_from("<HHI", data, offset)
    require(header_size >= 8, f"{label}: chunk header size {header_size} is invalid")
    require(offset + header_size <= limit, f"{label}: chunk header is truncated")
    require(size >= header_size, f"{label}: chunk size {size} is smaller than its header")
    require(offset + size <= limit, f"{label}: chunk runs past the parent chunk")
    return chunk_type, header_size, size


def _string_pool(data: bytes, offset: int, end: int) -> list[str]:
    chunk_type, header_size, size = _chunk_header(data, offset, end, "string pool")
    require(chunk_type == CHUNK_STRING_POOL, "expected a string pool chunk")
    require(header_size >= 28, "string pool header is too small")
    count, style_count, flags, strings_start, _ = struct.unpack_from(
        "<5I", data, offset + 8)
    require(count <= 65535, f"string pool has too many entries: {count}")
    offsets_end = offset + header_size + 4 * (count + style_count)
    require(offsets_end <= offset + size, "string pool offsets are truncated")
    strings_base = offset + strings_start
    require(strings_base <= offset + size, "string pool data offset is outside the chunk")
    utf8 = bool(flags & STRING_POOL_UTF8)
    result: list[str] = []
    limit = offset + size
    for index in range(count):
        entry_offset = struct.unpack_from("<I", data, offset + header_size + 4 * index)[0]
        start = strings_base + entry_offset
        require(strings_base <= start < limit, f"string pool entry {index} is outside the chunk")
        if utf8:
            char_count = data[start]
            cursor = start + 1
            if char_count & 0x80:
                require(cursor < limit, f"string pool entry {index} is truncated")
                char_count = ((char_count & 0x7F) << 8) | data[cursor]
                cursor += 1
            require(cursor < limit, f"string pool entry {index} is truncated")
            byte_count = data[cursor]
            cursor += 1
            if byte_count & 0x80:
                require(cursor < limit, f"string pool entry {index} is truncated")
                byte_count = ((byte_count & 0x7F) << 8) | data[cursor]
                cursor += 1
            require(cursor + byte_count <= limit, f"string pool entry {index} is truncated")
            try:
                value = data[cursor:cursor + byte_count].decode("utf-8")
            except UnicodeDecodeError as error:
                raise ApkCheckError(f"string pool entry {index} is not UTF-8") from error
            require(len(value.encode("utf-16-le")) // 2 == char_count,
                    f"string pool entry {index} length disagrees with its header")
            result.append(value)
        else:
            require(start + 2 <= limit, f"string pool entry {index} is truncated")
            char_count = struct.unpack_from("<H", data, start)[0]
            cursor = start + 2
            if char_count & 0x8000:
                require(cursor + 2 <= limit, f"string pool entry {index} is truncated")
                char_count = ((char_count & 0x7FFF) << 16) | struct.unpack_from("<H", data, cursor)[0]
                cursor += 2
            byte_count = 2 * char_count
            require(cursor + byte_count <= limit, f"string pool entry {index} is truncated")
            try:
                value = data[cursor:cursor + byte_count].decode("utf-16-le")
            except UnicodeDecodeError as error:
                raise ApkCheckError(f"string pool entry {index} is not UTF-16") from error
            result.append(value)
    return result


class BinaryXmlAttribute:
    __slots__ = ("namespace", "name", "value")

    def __init__(self, namespace: str, name: str, value) -> None:
        self.namespace = namespace
        self.name = name
        self.value = value

    def __repr__(self) -> str:
        return f"BinaryXmlAttribute({self.namespace!r}, {self.name!r}, {self.value!r})"


class BinaryXmlElement:
    __slots__ = ("name", "attributes", "children")

    def __init__(self, name: str) -> None:
        self.name = name
        self.attributes: list[BinaryXmlAttribute] = []
        self.children: list["BinaryXmlElement"] = []

    def attribute(self, name: str, namespace: str = ANDROID_NS) -> BinaryXmlAttribute | None:
        matches = [item for item in self.attributes
                   if item.name == name and item.namespace == namespace]
        require(len(matches) <= 1, f"<{self.name}> has duplicate {name} attributes")
        return matches[0] if matches else None

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def parse_binary_xml(data: bytes) -> BinaryXmlElement:
    """Parse the compiled Android manifest encoded by AAPT."""
    chunk_type, header_size, size = _chunk_header(data, 0, len(data), "binary XML")
    require(chunk_type == CHUNK_XML, "APK manifest is not an Android binary XML document")
    require(size == len(data), "binary XML chunk size disagrees with the entry size")
    cursor = header_size
    strings: list[str] | None = None
    stack: list[BinaryXmlElement] = []
    root: BinaryXmlElement | None = None
    while cursor < size:
        chunk_type, chunk_header, chunk_size = _chunk_header(
            data, cursor, size, "binary XML chunk")
        chunk_end = cursor + chunk_size
        if chunk_type == CHUNK_STRING_POOL:
            require(strings is None, "binary XML contains more than one string pool")
            strings = _string_pool(data, cursor, size)
        elif chunk_type == CHUNK_XML_RESOURCE_MAP:
            require(chunk_header >= 8, "resource map header is too small")
        elif chunk_type == CHUNK_XML_START_NAMESPACE:
            require(chunk_header >= 16 and chunk_end - cursor >= 16,
                    "start namespace chunk is truncated")
        elif chunk_type == CHUNK_XML_END_NAMESPACE:
            require(chunk_header >= 16 and chunk_end - cursor >= 16,
                    "end namespace chunk is truncated")
        elif chunk_type == CHUNK_XML_START_ELEMENT:
            require(strings is not None, "element chunk precedes the string pool")
            require(chunk_header >= 16 and chunk_end - cursor >= chunk_header,
                    "start element chunk is truncated")
            # The header is the 16-byte node header; the attribute extension
            # follows it and holds "attributeStart" relative to itself.
            extension = cursor + chunk_header
            require(extension + 20 <= chunk_end, "start element extension is truncated")
            namespace_index, name_index, attribute_start, attribute_size, \
                attribute_count, _, _, _ = struct.unpack_from("<IIHHHHHH", data, extension)
            require(attribute_start >= 20,
                    "start element attributes overlap the node extension")
            require(name_index != 0xFFFFFFFF and name_index < len(strings),
                    "element name index is outside the string pool")
            element = BinaryXmlElement(strings[name_index])
            require(attribute_size >= 20, "start element attribute size is too small")
            require(attribute_count <= 1024, "start element declares too many attributes")
            attributes_base = extension + attribute_start
            attributes_end = attributes_base + attribute_size * attribute_count
            require(attributes_base >= extension,
                    "start element attributes overlap the header")
            require(attributes_end <= chunk_end, "start element attributes are truncated")
            for index in range(attribute_count):
                base = attributes_base + index * attribute_size
                ns_index, attr_name, raw_value, _, _, data_type, value_data = \
                    struct.unpack_from("<IIIHBBI", data, base)
                require(attr_name != 0xFFFFFFFF and attr_name < len(strings),
                        "attribute name index is outside the string pool")
                namespace = ""
                if ns_index != 0xFFFFFFFF:
                    require(ns_index < len(strings), "attribute namespace index is invalid")
                    namespace = strings[ns_index]
                if data_type == TYPE_STRING:
                    require(value_data < len(strings), "attribute string value is outside the pool")
                    value = strings[value_data]
                elif data_type == TYPE_REFERENCE:
                    value = ("@", value_data)
                elif data_type in (TYPE_INT_DEC, TYPE_INT_HEX):
                    value = value_data
                elif data_type == TYPE_INT_BOOLEAN:
                    require(value_data in (0, BOOLEAN_TRUE), "boolean attribute is neither true nor false")
                    value = value_data == BOOLEAN_TRUE
                else:
                    require(raw_value != 0xFFFFFFFF,
                            f"unsupported attribute type 0x{data_type:02x} for {strings[attr_name]}")
                    require(raw_value < len(strings), "attribute raw value is outside the pool")
                    value = strings[raw_value]
                element.attributes.append(
                    BinaryXmlAttribute(namespace, strings[attr_name], value))
            require(namespace_index == 0xFFFFFFFF or namespace_index < len(strings),
                    "element namespace index is outside the string pool")
            if stack:
                stack[-1].children.append(element)
            else:
                require(root is None, "binary XML contains more than one root element")
                root = element
            stack.append(element)
        elif chunk_type == CHUNK_XML_END_ELEMENT:
            require(stack, "end element chunk without a start element")
            stack.pop()
        elif chunk_type == CHUNK_XML_CDATA:
            require(chunk_header >= 12, "CDATA chunk is truncated")
        else:
            raise ApkCheckError(f"unexpected binary XML chunk type 0x{chunk_type:04x}")
        cursor = chunk_end
    require(cursor == size, "binary XML chunks do not fill the document")
    require(root is not None, "binary XML contains no root element")
    require(not stack, "binary XML contains an unclosed element")
    require(root.name == "manifest", f"compiled manifest root is <{root.name}>, not <manifest>")
    return root


# --- Merged manifest, AAPT resources and staged metadata ------------------


def _require_string_attribute(element: BinaryXmlElement, name: str,
                              namespace: str = ANDROID_NS) -> str:
    item = element.attribute(name, namespace)
    require(item is not None, f"<{element.name}> is missing {name}")
    require(isinstance(item.value, str) and item.value != "",
            f"<{element.name}> {name} must be a nonempty string")
    return item.value


def _require_boolean_attribute(element: BinaryXmlElement, name: str,
                               expected: bool) -> bool:
    item = element.attribute(name)
    require(item is not None, f"<{element.name}> is missing {name}")
    require(item.value is expected,
            f"<{element.name}> {name} must be {str(expected).lower()}, got {item.value!r}")
    return expected


def _require_int_attribute(element: BinaryXmlElement, name: str) -> int:
    item = element.attribute(name)
    require(item is not None, f"<{element.name}> is missing {name}")
    value = item.value
    require(isinstance(value, int) and not isinstance(value, bool),
            f"<{element.name}> {name} must be a compiled integer")
    return value


def verify_manifest(manifest_data: bytes) -> dict:
    """Compare the merged manifest with the frozen extension package shape."""
    root = parse_binary_xml(manifest_data)
    package_name = _require_string_attribute(root, "package", "")
    require(package_name == PACKAGE_NAME,
            f"merged manifest package is {package_name}, expected {PACKAGE_NAME}")
    version_name = _require_string_attribute(root, "versionName")
    require(FORMAT_VERSION.fullmatch(version_name) is not None,
            f"merged manifest versionName is invalid: {version_name!r}")
    version_code = _require_int_attribute(root, "versionCode")
    require(1 <= version_code <= 2100000000,
            f"merged manifest versionCode must be in 1..2100000000, got {version_code}")
    require(root.attribute("versionCodeMajor") is None,
            "merged manifest must not declare versionCodeMajor")
    split = [item for item in root.attributes
             if item.name == "split" and item.namespace == ""]
    require(not split, "merged manifest must not declare a split name")
    sdk = [child for child in root.children if child.name == "uses-sdk"]
    require(len(sdk) == 1, f"merged manifest must contain one <uses-sdk>, found {len(sdk)}")
    require(_require_int_attribute(sdk[0], "minSdkVersion") == 24,
            "merged manifest minSdkVersion must be 24")
    require(_require_int_attribute(sdk[0], "targetSdkVersion") == 36,
            "merged manifest targetSdkVersion must be 36")
    allowed = {"manifest", "uses-sdk", "application", "meta-data"}
    unexpected = sorted({element.name for element in root.walk()} - allowed)
    require(not unexpected, f"merged manifest declares unexpected elements: {unexpected}")
    debug = root.attribute("debuggable")
    require(debug is None or debug.value is False,
            "merged manifest must not be debuggable")
    for forbidden in ("sharedUserId", "requiredSplitTypes", "splitTypes"):
        require(root.attribute(forbidden) is None,
                f"merged manifest must not declare {forbidden}")

    applications = [child for child in root.children if child.name == "application"]
    require(len(applications) == 1,
            f"merged manifest must contain one <application>, found {len(applications)}")
    application = applications[0]
    _require_boolean_attribute(application, "hasCode", False)
    _require_boolean_attribute(application, "extractNativeLibs", True)
    require(application.attribute("debuggable") is None
            or application.attribute("debuggable").value is False,
            "<application> must not be debuggable")

    components = sorted(element.name for element in root.walk()
                        if element.name in COMPONENT_TAGS)
    require(not components, f"merged manifest declares components: {components}")
    permissions = sorted(element.name for element in root.walk()
                         if element.name in ("permission", "uses-permission",
                                             "uses-permission-sdk-23",
                                             "permission-group", "permission-tree"))
    require(not permissions, f"merged manifest declares permissions: {permissions}")

    meta = {}
    for element in application.children:
        if element.name != "meta-data":
            continue
        name = _require_string_attribute(element, "name")
        require(name.startswith(META_PREFIX),
                f"unexpected meta-data name: {name}")
        external = name[len(META_PREFIX):]
        require(external in RESOURCE_KEY_FOR_MANIFEST,
                f"meta-data key {external!r} is not a contract key; expected "
                f"{sorted(MANIFEST_METADATA_KEYS)}")
        require(external not in meta, f"duplicate meta-data entry: {name}")
        value = element.attribute("value")
        require(value is not None, f"meta-data {name} is missing a value")
        require(isinstance(value.value, tuple) and value.value[0] == "@",
                f"meta-data {name} must reference a string resource, got {value.value!r}")
        meta[external] = value.value[1]
    require(sorted(meta) == sorted(MANIFEST_METADATA_KEYS),
            f"merged manifest meta-data keys differ: {sorted(meta)}")

    return {
        "package": package_name,
        "versionName": version_name,
        "versionCode": version_code,
        "minSdk": 24,
        "targetSdk": 36,
        "hasCode": False,
        "extractNativeLibs": True,
        "components": [],
        "permissions": [],
        "metaData": meta,
    }


# AAPT1's ResTable::print/print_value grammar, not the AAPT2 dump layout.
# Source: AOSP frameworks/base 99b01a65cc4c104933788b3143285ab6bae65827,
# libs/androidfw/ResourceTypes.cpp:7637-7701, 7813-7817, 7909-7967.
# ``d=0x...`` is a pool index, never text. ``dump --values resources``
# prints one typed literal immediately after each compiled resource record.
RESOURCE_RECORD_PREFIX = re.compile(r"^[ \t]*(?:spec[ \t]+)?resource\b")
RESOURCE_DECLARATION = re.compile(
    r"\b(?P<type>[A-Za-z][A-Za-z0-9_-]*)/(?P<name>[A-Za-z0-9_.]+)\b")
RESOURCE_RECORD = re.compile(
    r"^[ \t]*(?P<spec>spec[ \t]+)?resource[ \t]+"
    r"0x(?P<id>[0-9a-fA-F]{8})[ \t]+"
    r"(?P<package>[A-Za-z0-9_.]+):(?P<type>[A-Za-z][A-Za-z0-9_-]*)/"
    r"(?P<name>[A-Za-z0-9_.]+):[ \t]+(?P<detail>.*)$")
RESOURCE_SPEC_FLAGS = re.compile(r"flags=0x[0-9a-fA-F]{8}")
RESOURCE_COMPILED_VALUE = re.compile(
    r"t=0x(?P<type>[0-9a-fA-F]{2}) d=0x[0-9a-fA-F]{8} "
    r"\(s=0x0008 r=0x00\)(?: \(PUBLIC\))?")
STRING_VALUE_RECORD = re.compile(
    r'^[ \t]*\((?:string8|string16)\) (?P<literal>"(?:[^"\\\n]|\\.)*")[ \t]*$')
AAPT_SIMPLE_ESCAPES = {"\\": "\\", '"': '"', "n": "\n"}


def _unescape_quoted(fragment: str, label: str) -> str:
    """Invert exactly ResTable::normalizeForOutput's three escapes."""
    require(fragment.startswith('"') and fragment.endswith('"') and len(fragment) >= 2,
            f"{label}: value is not a quoted string")
    body = fragment[1:-1]
    result: list[str] = []
    cursor = 0
    while cursor < len(body):
        character = body[cursor]
        cursor += 1
        if character != "\\":
            result.append(character)
            continue
        require(cursor < len(body), f"{label}: value ends with an incomplete escape")
        token = body[cursor]
        cursor += 1
        require(token in AAPT_SIMPLE_ESCAPES, f"{label}: unsupported AAPT escape \\{token}")
        result.append(AAPT_SIMPLE_ESCAPES[token])
    return "".join(result)


def parse_decoded_string_resources(text: str) -> dict:
    """Bind each expected AAPT1 id/TYPE_STRING row to its next typed literal.

    Spec rows and compiled rows must agree on the package, string name and id.
    Every compiled row for an expected name must have a decoded value, even
    when a previous configuration already supplied one. Unknown, absent and
    conflicting values fail instead of becoming pool-index text or a fallback.
    """
    collected: dict[str, list[str]] = {}
    ids: dict[str, int] = {}
    declared: set[str] = set()
    current: str | None = None
    pending_value: str | None = None
    # AAPT escapes LF, but preserves CR, tabs and Unicode line separators in
    # literals. splitlines() would silently split or discard those value bytes.
    for number, line in enumerate(text.split("\n"), start=1):
        if pending_value is not None:
            value_record = STRING_VALUE_RECORD.fullmatch(line)
            require(value_record is not None,
                    f"resource {pending_value} "
                    + ("has an unknown compiled value" if line.lstrip().startswith(("(", '"'))
                       else "declares no compiled value"))
            collected.setdefault(pending_value, []).append(
                _unescape_quoted(value_record.group("literal"),
                                 f"{pending_value} (line {number})"))
            pending_value = None
            continue

        if RESOURCE_RECORD_PREFIX.match(line):
            current = None
            declaration = RESOURCE_DECLARATION.search(line)
            if declaration is None or declaration.group("name") not in RESOURCE_NAMES:
                continue
            current = declaration.group("name")
            record = RESOURCE_RECORD.fullmatch(line)
            require(record is not None and record.group("name") == current,
                    f"resource {current} has no declared resource id or has a malformed record")
            require(record.group("package") == PACKAGE_NAME,
                    f"resource {current} is declared in the wrong package")
            require(record.group("type") == "string",
                    f"resource {current} is not declared as a string")
            identifier = int(record.group("id"), 16)
            require(identifier != 0, f"resource {current} declares the null resource id")
            prior = ids.get(current)
            require(prior is None or prior == identifier,
                    f"resource {current} is declared with two different ids")
            ids[current] = identifier
            declared.add(current)
            if record.group("spec") is not None:
                require(RESOURCE_SPEC_FLAGS.fullmatch(record.group("detail")) is not None,
                        f"resource {current} has an unknown spec record")
                continue
            compiled = RESOURCE_COMPILED_VALUE.fullmatch(record.group("detail"))
            require(compiled is not None,
                    f"resource {current} has an unknown compiled record")
            compiled_type = int(compiled.group("type"), 16)
            require(compiled_type == TYPE_STRING,
                    f"resource {current} is not a compiled string (t=0x{compiled_type:02x})")
            pending_value = current
        elif current is not None and line.lstrip().startswith(("(", '"')):
            raise ApkCheckError(f"resource {current} has an unbound compiled value")

    if pending_value is not None:
        raise ApkCheckError(f"resource {pending_value} declares no compiled value")
    values: dict[str, dict] = {}
    for name, candidates in collected.items():
        unique = sorted(set(candidates))
        require(len(unique) == 1,
                f"resource {name} has conflicting decoded values: {unique}")
        values[name] = {"id": ids[name], "value": unique[0]}
    for name in sorted(declared - set(values)):
        raise ApkCheckError(f"resource {name} declares no compiled value")
    return values


ANDROID_ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.S)
ANDROID_SIMPLE_ESCAPES = {
    "\\": "\\", '"': '"', "'": "'", "n": "\n", "t": "\t", "r": "\r",
}


def android_unescape(value: str, label: str) -> str:
    """Decode the Android string-resource escaping used inside a values XML."""
    result: list[str] = []
    cursor = 0
    while cursor < len(value):
        character = value[cursor]
        if character != "\\":
            result.append(character)
            cursor += 1
            continue
        match = ANDROID_ESCAPE.match(value, cursor)
        require(match is not None, f"{label}: value ends with an incomplete escape")
        token = match.group(1)
        cursor = match.end()
        if token.startswith("u") and len(token) == 5:
            result.append(chr(int(token[1:], 16)))
        else:
            require(token in ANDROID_SIMPLE_ESCAPES,
                    f"{label}: unsupported Android escape \\{token}")
            result.append(ANDROID_SIMPLE_ESCAPES[token])
    return "".join(result)


def verify_string_resources(decoded: dict, metadata: dict,
                            references: dict) -> dict:
    """Bind each manifest reference to its own resource name, id and value."""
    require(set(decoded) == set(RESOURCE_NAMES),
            f"compiled string resources differ: {sorted(decoded)}")
    require(sorted(references) == sorted(MANIFEST_METADATA_KEYS),
            f"manifest references differ: {sorted(references)}")
    bound_ids: dict[int, str] = {}
    for key, name in STRING_RESOURCES:
        external = MANIFEST_KEY_FOR_RESOURCE[key]
        record = decoded[name]
        manifest_id = references[external]
        require(manifest_id == record["id"],
                "meta-data for "
                f"{external} references 0x{manifest_id:08x}, but {name} is "
                f"0x{record['id']:08x}")
        bound = bound_ids.get(manifest_id)
        require(bound is None,
                f"meta-data {external} aliases the resource bound to {bound}")
        bound_ids[manifest_id] = external
        expected = metadata[key]
        require(record["value"] == expected,
                f"compiled resource {name} differs from staged metadata.{key}")
    return {name: decoded[name]["value"] for _, name in STRING_RESOURCES}


def read_staged_metadata(stage_root: Path) -> dict:
    """Decode the staged Android resource XML into the original JSON strings."""
    path = staged_file(stage_root, METADATA_RESOURCE)
    text = _read_text(path, METADATA_RESOURCE, MAX_STAGED_XML_BYTES)
    try:
        document = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ApkCheckError(f"{METADATA_RESOURCE} is not valid XML: {error}") from error
    require(document.tag == "resources",
            f"{METADATA_RESOURCE} root is <{document.tag}>, not <resources>")
    metadata: dict[str, str] = {}
    for child in document:
        require(child.tag == "string",
                f"{METADATA_RESOURCE} declares <{child.tag}>, not <string>")
        name = child.get("name", "")
        require(name in RESOURCE_NAMES, f"{METADATA_RESOURCE} declares {name!r}")
        require(name not in metadata, f"{METADATA_RESOURCE} declares {name} twice")
        require(child.get("translatable") == "false",
                f"{METADATA_RESOURCE} {name} must not be translatable")
        require(len(child) == 0, f"{METADATA_RESOURCE} {name} must hold text only")
        staged = (child.text or "").strip()
        require(staged.startswith('"') and staged.endswith('"') and len(staged) >= 2,
                f"{METADATA_RESOURCE} {name} must be one quoted Android string")
        metadata[name] = android_unescape(staged[1:-1], name)
    require(set(metadata) == set(RESOURCE_NAMES),
            f"{METADATA_RESOURCE} is missing resources: "
            f"{sorted(set(RESOURCE_NAMES) - set(metadata))}")
    ordered = {key: metadata[name] for key, name in STRING_RESOURCES}
    for key, value in ordered.items():
        require(value != "", f"staged metadata.{key} is empty")
        require(len(value.encode("utf-8")) <= MAX_RESOURCE_BYTES,
                f"staged metadata.{key} exceeds {MAX_RESOURCE_BYTES} bytes")
    total = sum(len(value.encode("utf-8")) for value in ordered.values())
    require(total <= MAX_RESOURCE_TOTAL_BYTES,
            f"staged metadata exceeds {MAX_RESOURCE_TOTAL_BYTES} bytes")
    try:
        actions = json.loads(ordered["actions"])
        commands = json.loads(ordered["commands"])
    except json.JSONDecodeError as error:
        raise ApkCheckError("staged metadata actions/commands must be JSON") from error
    require(isinstance(actions, list), "staged metadata.actions must be a JSON array")
    require(isinstance(commands, dict), "staged metadata.commands must be a JSON object")
    require(ordered["protocol"] == PROTOCOL,
            f"staged metadata.protocol must be {PROTOCOL}")
    require(ordered["manifest"] == MANIFEST_ASSET,
            f"staged metadata.manifest must be {MANIFEST_ASSET}")
    return ordered


# --- Native inventory and payload members --------------------------------


def read_staged_native_inventory(stage_root: Path) -> dict:
    """Inventory the staged ``jniLibs`` tree per ABI with raw file hashes."""
    inventory: dict[str, dict[str, dict]] = {}
    for abi in ABIS:
        directory = staged_file(stage_root, f"jniLibs/{abi}")
        require(directory.is_dir() and not directory.is_symlink(),
                f"staged jniLibs/{abi} is not a directory")
        members: dict[str, dict] = {}
        for path in sorted(directory.iterdir()):
            require(path.is_file() and not path.is_symlink(),
                    f"staged jniLibs/{abi}/{path.name} is not a regular file")
            require(FORMAT_NATIVE_FILE.fullmatch(path.name) is not None,
                    f"staged jniLibs/{abi}/{path.name} is not a lib*.so member")
            size = path.stat().st_size
            require(0 < size <= MAX_NATIVE_MEMBER_BYTES,
                    f"staged jniLibs/{abi}/{path.name} has invalid size {size}")
            members[path.name] = {"size": size, "sha256": sha256_file(path)}
        require(members, f"staged jniLibs/{abi} contains no native members")
        require(DRIVER_NAME in members,
                f"staged jniLibs/{abi} is missing {DRIVER_NAME}")
        inventory[abi] = members
    require(set(inventory) == set(ABIS), "staged native inventory must cover both ABIs")
    return inventory


def read_staged_json_companions(stage_root: Path) -> dict:
    """Read the two JSON payload documents the APK must carry verbatim."""
    result: dict[str, dict] = {}
    for relative in (MANIFEST_ASSET, CAPABILITIES_ASSET):
        path = staged_file(stage_root, f"assets/{relative}")
        document = _read_json(path, relative)
        result[relative] = {
            "document": document,
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
        }
    return result


def read_staged_asset_inventory(stage_root: Path) -> dict:
    """Inventory the whole staged ``assets/qfli-toolchain`` tree with hashes.

    Archive and direct-data rows from the staging manifest land in this tree, so
    hashing every staged member is what makes declared payload data verifiable.
    The capability/manifest JSON schema itself stays owned by Core and staging;
    this function only records bytes.
    """
    assets_root = staged_file(stage_root, "assets")
    require(assets_root.is_dir(), "staged assets/ is not a directory")
    payload_root = staged_file(stage_root, "assets/qfli-toolchain")
    require(payload_root.is_dir(), "staged assets/qfli-toolchain/ is not a directory")
    unexpected = sorted(entry.name for entry in assets_root.iterdir()
                        if entry.name != "qfli-toolchain")
    require(not unexpected,
            f"staged assets/ holds undeclared entries: {unexpected}")
    inventory: dict[str, dict] = {}
    total = 0
    for directory, subdirectories, filenames in os.walk(payload_root, followlinks=False):
        linked = sorted(name for name in subdirectories
                        if (Path(directory) / name).is_symlink())
        require(not linked, f"staged assets contain a linked directory: {linked}")
        subdirectories[:] = sorted(subdirectories)
        for name in sorted(filenames):
            path = Path(directory) / name
            require(path.is_file() and not path.is_symlink(),
                    f"staged asset is not a regular file: {path.name}")
            relative = path.relative_to(assets_root).as_posix()
            require(relative.startswith("qfli-toolchain/"),
                    f"staged asset is outside qfli-toolchain/: {relative}")
            require(relative not in inventory, f"duplicate staged asset: {relative}")
            size = path.stat().st_size
            require(size <= MAX_ASSET_BYTES,
                    f"staged asset {relative} exceeds {MAX_ASSET_BYTES} bytes")
            total += size
            require(total <= MAX_ASSET_TOTAL_BYTES,
                    f"staged assets exceed {MAX_ASSET_TOTAL_BYTES} bytes")
            inventory[relative] = {"size": size, "sha256": sha256_file(path)}
    require(inventory, "staged assets/qfli-toolchain/ contains no payload files")
    for relative in (MANIFEST_ASSET, CAPABILITIES_ASSET):
        require(relative in inventory,
                f"staged assets tree is missing {relative}")
    return inventory


def _bounded_zip_read(archive: zipfile.ZipFile, info: zipfile.ZipInfo,
                      limit: int, label: str) -> bytes:
    """Materialize one small ZIP member after checking its declared size."""
    require(not info.is_dir(), f"{label} is a directory entry")
    require(info.file_size <= limit,
            f"{label} declares {info.file_size} bytes, limit is {limit}")
    try:
        with archive.open(info) as stream:
            data = stream.read(limit + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as error:
        raise ApkCheckError(f"{label} is not readable: {error}") from error
    require(len(data) == info.file_size,
            f"{label} decoded to {len(data)} bytes, declared {info.file_size}")
    return data


def _bounded_zip_digest(archive: zipfile.ZipFile, info: zipfile.ZipInfo,
                        limit: int, label: str) -> tuple[int, str]:
    """Hash one ZIP member without ever buffering more than ``limit`` bytes."""
    require(not info.is_dir(), f"{label} is a directory entry")
    require(info.file_size <= limit,
            f"{label} declares {info.file_size} bytes, limit is {limit}")
    digest = hashlib.sha256()
    total = 0
    try:
        with archive.open(info) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                total += len(chunk)
                require(total <= limit, f"{label} exceeds {limit} bytes")
                digest.update(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as error:
        raise ApkCheckError(f"{label} is not readable: {error}") from error
    require(total == info.file_size,
            f"{label} decoded to {total} bytes, declared {info.file_size}")
    return total, digest.hexdigest()


def verify_payload(apk: Path, names: list[str], inventory: dict,
                   companions: dict, assets: dict) -> dict:
    """Prove the APK native and asset payload equals the staged inventory."""
    require(not [name for name in names if FORMAT_DEX.fullmatch(name)],
            "APK contains a DEX entry; hasCode=false package must not ship code")
    require(not [name for name in names if name.startswith("META-INF/versions/")],
            "APK contains a multi-release META-INF tree")
    stranded = sorted(name for name in names
                      if name.endswith(".so") and not name.startswith("lib/"))
    require(not stranded, f"APK carries native members outside lib/: {stranded}")

    expected = {
        f"lib/{abi}/{member}" for abi, members in inventory.items() for member in members
    }
    actual = {name for name in names if name.startswith("lib/")}
    require(actual == expected,
            "APK native entries differ from the staged inventory: "
            f"missing={sorted(expected - actual)} extra={sorted(actual - expected)}")

    declared_assets = {
        f"assets/{relative}" for relative in assets
    }
    actual_assets = {name for name in names if name.startswith("assets/")}
    require(actual_assets == declared_assets,
            "APK asset entries differ from the staged assets tree: "
            f"missing={sorted(declared_assets - actual_assets)} "
            f"extra={sorted(actual_assets - declared_assets)}")

    with zipfile.ZipFile(apk) as archive:
        for abi in ABIS:
            for member, record in sorted(inventory[abi].items()):
                entry = f"lib/{abi}/{member}"
                info = archive.getinfo(entry)
                size, digest = _bounded_zip_digest(
                    archive, info, MAX_NATIVE_MEMBER_BYTES, entry)
                require(size == record["size"],
                        f"{entry} size disagrees with the staged bytes")
                require(digest == record["sha256"],
                        f"{entry} raw SHA-256 disagrees with the staged bytes")
        for relative, record in sorted(assets.items()):
            if relative in companions:
                # The tighter JSON limit and the document comparison run below.
                continue
            entry = f"assets/{relative}"
            info = archive.getinfo(entry)
            size, digest = _bounded_zip_digest(archive, info, MAX_ASSET_BYTES, entry)
            require(size == record["size"],
                    f"{entry} size disagrees with the staged asset")
            require(digest == record["sha256"],
                    f"{entry} SHA-256 disagrees with the staged asset")
        for relative, record in sorted(companions.items()):
            entry = f"assets/{relative}"
            info = archive.getinfo(entry)
            data = _bounded_zip_read(archive, info, MAX_STAGED_JSON_BYTES, entry)
            require(len(data) == record["size"],
                    f"{entry} size disagrees with the staged document")
            require(hashlib.sha256(data).hexdigest() == record["sha256"],
                    f"{entry} SHA-256 disagrees with the staged document")
            try:
                document = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ApkCheckError(f"{entry} is not UTF-8 JSON") from error
            require(document == record["document"],
                    f"{entry} does not describe the staged document")

    return {
        "abis": {
            abi: {member: record["sha256"]
                  for member, record in sorted(inventory[abi].items())}
            for abi in ABIS
        },
        "dexEntries": [],
        "assets": {relative: record["sha256"] for relative, record in assets.items()},
        "assetCount": len(assets),
    }


# --- Gradle version binding and AAPT decoding ----------------------------

GRADLE_VERSION_NAME = re.compile(
    r"^[ \t]*val\s+toolchainVersionName\s*=\s*requiredProperty\(\s*\"qfliToolchainVersionName\"\s*\)",
    re.M,
)
GRADLE_VERSION_CODE = re.compile(
    r"^[ \t]*val\s+toolchainVersionCode\s*=\s*requiredProperty\(\s*\"qfliToolchainVersionCode\"\s*\)[ \t]*$",
    re.M,
)
# The committed Gradle root validates decimal text before passing its Int to
# defaultConfig. Recognize that exact chain, not merely a property mentioned
# somewhere beside an unrelated or hard-coded versionCode declaration.
GRADLE_PARSED_VERSION_CODE = re.compile(
    r'^[ \t]*val\s+toolchainVersionCodeText\s*=\s*'
    r'requiredProperty\(\s*"qfliToolchainVersionCode"\s*\)[ \t]*\r?\n'
    r'[ \t]*val\s+toolchainVersionCode\s*=\s*toolchainVersionCodeText'
    r'\.toIntOrNull\(\)\?\.takeIf\s*\{\s*'
    r'Regex\("\[1-9\]\[0-9\]\*"\)\.matches\(toolchainVersionCodeText\)'
    r'\s*&&\s*it\s+in\s+1\.\.2100000000\s*\}'
    r'\s*\?:\s*throw\s+GradleException\("[^"\r\n]*"\)[ \t]*$',
    re.M,
)


def read_gradle_version_contract(gradle_file: Path) -> dict:
    """Read the version properties the Gradle root is required to consume.

    The check does not evaluate Gradle. It recognizes direct property binding
    or the committed decimal-text/toIntOrNull/range-check chain, followed by
    assignment to defaultConfig. Other Kotlin expressions are not evaluated.
    """
    text = _read_text(gradle_file, "toolchain Gradle script", MAX_GRADLE_BYTES)
    require(GRADLE_VERSION_NAME.search(text) is not None,
            "Gradle root does not bind versionName to qfliToolchainVersionName")
    require(GRADLE_VERSION_CODE.search(text) is not None
            or GRADLE_PARSED_VERSION_CODE.search(text) is not None,
            "Gradle root does not bind versionCode to qfliToolchainVersionCode")
    require(re.search(r"^[ \t]*versionCode\s*=\s*toolchainVersionCode[ \t]*$",
                      text, re.M) is not None,
            "Gradle root does not assign the property versionCode")
    require(re.search(r"^[ \t]*versionName\s*=\s*toolchainVersionName[ \t]*$",
                      text, re.M) is not None,
            "Gradle root does not assign the property versionName")
    return {"properties": ["qfliToolchainVersionName", "qfliToolchainVersionCode"]}


def decode_apk_resources(aapt: Path, apk: Path) -> dict:
    """Decode compiled string resources with the pinned build-tools AAPT."""
    require(aapt.is_file() and not aapt.is_symlink(),
            f"aapt binary is missing or not regular: {aapt}")
    command = [str(aapt), "dump", "--values", "resources", str(apk)]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=AAPT_TIMEOUT_SECONDS,
            check=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ApkCheckError(f"aapt could not decode the APK: {error}") from error
    require(completed.returncode == 0,
            "aapt dump resources failed: "
            + completed.stderr.decode("utf-8", "replace").strip()[:2048])
    require(len(completed.stdout) <= MAX_AAPT_OUTPUT_BYTES,
            f"aapt output exceeds {MAX_AAPT_OUTPUT_BYTES} bytes")
    try:
        text = completed.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ApkCheckError("aapt output is not UTF-8") from error
    try:
        return parse_decoded_string_resources(text)
    except ApkCheckError as error:
        # Keep the parser fail-closed. Quote only a bounded stdout prefix so
        # hosted logs reveal the dump shape without emitting raw control lines.
        prefix = completed.stdout[:MAX_AAPT_DIAGNOSTIC_BYTES]
        excerpt = json.dumps(prefix.decode("utf-8", "replace"), ensure_ascii=True)
        truncated = "; truncated" if len(prefix) < len(completed.stdout) else ""
        raise ApkCheckError(
            f"{error}\naapt dump resources stdout excerpt "
            f"({len(prefix)}/{len(completed.stdout)} bytes{truncated}): {excerpt}"
        ) from error


def check_extension_apk(apk: Path, release_root: Path, stage_root: Path,
                        gradle_file: Path, aapt: Path) -> dict:
    """Run the full package contract against one explicit staged input root."""
    require(stage_root.is_absolute(), "stage root must be an absolute path")
    require(stage_root.is_dir() and not stage_root.is_symlink(),
            f"stage root is missing or not a directory: {stage_root}")
    discovered = discover_release_apk(release_root)
    require(discovered == apk,
            f"discovered APK {discovered} differs from the explicit --apk argument")

    names = _zip_entry_names(apk)
    signing = verify_unsigned(apk, names)
    try:
        with zipfile.ZipFile(apk) as archive:
            manifest_info = archive.getinfo("AndroidManifest.xml")
            manifest_data = _bounded_zip_read(
                archive, manifest_info, MAX_MANIFEST_BYTES, "AndroidManifest.xml")
    except KeyError as error:
        raise ApkCheckError("APK is missing AndroidManifest.xml") from error

    metadata = read_staged_metadata(stage_root)
    manifest = verify_manifest(manifest_data)
    require(manifest["versionName"] == metadata["version"],
            "merged manifest versionName differs from staged metadata.version")
    gradle = read_gradle_version_contract(gradle_file)

    decoded = decode_apk_resources(aapt, apk)
    resources = verify_string_resources(decoded, metadata, manifest["metaData"])

    inventory = read_staged_native_inventory(stage_root)
    assets = read_staged_asset_inventory(stage_root)
    companions = read_staged_json_companions(stage_root)
    payload = verify_payload(apk, names, inventory, companions, assets)
    return {
        "apk": {"path": str(apk), "name": apk.name,
                "size": signing["size"], "sha256": signing["sha256"]},
        "releaseRoot": str(release_root),
        "stageRoot": str(stage_root),
        "unsigned": {"v1Entries": signing["v1Entries"],
                     "signingBlock": signing["signingBlock"]},
        "manifest": manifest,
        "resources": resources,
        "payload": payload,
        "gradle": gradle,
        "entryCount": len(names),
    }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-root", type=Path, required=True,
                        help="explicit Gradle release output root containing one APK")
    parser.add_argument("--apk", type=Path, required=True,
                        help="the exact APK file selected by the caller")
    parser.add_argument("--stage-root", type=Path, required=True,
                        help="explicit generated Gradle input root from staging")
    parser.add_argument("--gradle-file", type=Path, required=True,
                        help="committed android/toolchain-extension build script")
    parser.add_argument("--aapt", type=Path, required=True,
                        help="pinned build-tools aapt binary")
    parser.add_argument("--report", type=Path,
                        help="optional explicit path for the JSON report")
    args = parser.parse_args(argv)
    try:
        require(args.release_root.is_absolute(), "--release-root must be absolute")
        require(args.apk.is_absolute(), "--apk must be absolute")
        require(args.stage_root.is_absolute(), "--stage-root must be absolute")
        require(args.gradle_file.is_absolute(), "--gradle-file must be absolute")
        require(args.aapt.is_absolute(), "--aapt must be absolute")
        if args.report is not None:
            require(args.report.is_absolute(), "--report must be absolute")
        report = check_extension_apk(
            args.apk.resolve(strict=False), args.release_root.resolve(strict=False),
            args.stage_root.resolve(strict=False),
            args.gradle_file.resolve(strict=False), args.aapt.resolve(strict=False))
        text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if args.report is not None:
            args.report.write_text(text, encoding="utf-8")
    except (ApkCheckError, OSError) as error:
        print(f"check-android-extension-apk: {error}", file=sys.stderr)
        return 1
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
