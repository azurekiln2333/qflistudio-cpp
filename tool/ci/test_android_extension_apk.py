"""Source-only tests for the hosted Android extension APK verifier.

The fixtures are synthetic: this module builds binary XML and ZIP archives in
memory so the checker's contract can be reviewed without an Android build.
A real Gradle/APK run is a hosted GitHub Actions claim, not a local one.
"""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import xml.sax.saxutils
import zipfile


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "tool/ci/check_android_extension_apk.py"
SPEC = importlib.util.spec_from_file_location("check_android_extension_apk", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
apk_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(apk_check)


METADATA = {
    "protocol": "qfli-toolchain/1",
    "language": "cpp",
    "version": "1.0.0",
    "actions": "[]",
    "commands": "{}",
    "assets_version": "1",
    "manifest": "qfli-toolchain/manifest.json",
}
META_PREFIX = "com.azurekiln.qfli.toolchain."
# The external contract spelling is stated literally here, not derived from
# the checker, so a verifier that accepts the owner-local snake_case adapter
# key instead of the frozen camelCase contract key fails this module.
EXTERNAL_ASSETS_KEY = "assetsVersion"
CONTRACT_METADATA_NAMES = (
    "protocol",
    "language",
    "version",
    "actions",
    "commands",
    EXTERNAL_ASSETS_KEY,
    "manifest",
)


def android_escape(value: str) -> str:
    """Escape one value the way the staging helper does (Android, then XML)."""
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("'", "\\'").replace("\n", "\\n")
               .replace("\r", "\\u000d").replace("\t", "\\t"))
    return xml.sax.saxutils.escape('"' + escaped + '"')


def staged_xml(metadata: dict | None = None) -> str:
    values = METADATA if metadata is None else metadata
    body = "".join(
        f'    <string name="{name}" translatable="false" formatted="false">'
        f'{android_escape(values[key])}</string>\n'
        for key, name in apk_check.STRING_RESOURCES
    )
    return ('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
            + body + "</resources>\n")


# --- Binary XML construction ---------------------------------------------

POOL = 0x0001
RESOURCE_MAP = 0x0180
NS_START = 0x0100
NS_END = 0x0101
ELEMENT_START = 0x0102
ELEMENT_END = 0x0103


def _pool(strings: list[str], *, utf8: bool = False) -> bytes:
    offsets: list[int] = []
    data = bytearray()
    if utf8:
        for value in strings:
            offsets.append(len(data))
            encoded = value.encode("utf-8")
            units = len(value)
            assert units < 0x8000 and len(encoded) < 0x8000
            data += bytes([units, len(encoded)]) + encoded + b"\x00"
    else:
        for value in strings:
            offsets.append(len(data))
            encoded = value.encode("utf-16-le")
            units = len(encoded) // 2
            assert units < 0x8000
            data += struct.pack("<H", units) + encoded + b"\x00\x00"
    while len(data) % 4:
        data += b"\x00"
    header = 28
    strings_start = header + 4 * len(strings)
    chunk_size = strings_start + len(data)
    flags = 0x100 if utf8 else 0
    return (struct.pack("<HHIIIIII", POOL, header, chunk_size, len(strings),
                        0, flags, strings_start, 0)
            + b"".join(struct.pack("<I", offset) for offset in offsets)
            + bytes(data))


def _resource_map(count: int) -> bytes:
    return struct.pack("<HHI", RESOURCE_MAP, 8, 8 + 4 * count) + b"\x00" * (4 * count)


def _namespace(chunk_type: int, prefix: int, uri: int) -> bytes:
    return (struct.pack("<HHIII", chunk_type, 16, 24, 0, 0)
            + struct.pack("<II", prefix, uri))


def _element_start(name: int, attributes: list[tuple[int, int, int, int, int]]) -> bytes:
    extension = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name, 20, 20,
                            len(attributes), 0, 0, 0)
    body = b"".join(
        struct.pack("<IIIHBBI", namespace, attribute_name, raw_value, 8, 0,
                    data_type, data)
        for namespace, attribute_name, raw_value, data_type, data in attributes
    )
    size = 16 + len(extension) + len(body)
    return struct.pack("<HHIII", ELEMENT_START, 16, size, 0, 0) + extension + body


def _element_end(name: int) -> bytes:
    return struct.pack("<HHIIIII", ELEMENT_END, 16, 24, 0, 0, 0xFFFFFFFF, name)


def build_manifest(
    *,
    package: str = apk_check.PACKAGE_NAME,
    version_name: str = "1.0.0",
    version_code: int = 1,
    min_sdk: int = 24,
    target_sdk: int = 36,
    has_code: bool | None = False,
    extract_native_libs: bool | None = True,
    application_attributes: tuple[tuple[str, str], ...] = (),
    manifest_attributes: tuple[tuple[str, str], ...] = (),
    application_children: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (),
    manifest_children: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (),
    metadata_keys: tuple[str, ...] = CONTRACT_METADATA_NAMES,
    metadata_ids: dict | None = None,
    omit: tuple[str, ...] = (),
    metadata_value_as_string: bool = False,
    debuggable: bool | None = None,
    utf8: bool = False,
) -> bytes:
    """Encode a merged manifest the way AAPT writes it.

    Child elements are declared, not pre-encoded, so every chunk shares the
    document's single string pool exactly like a real compiled manifest.
    """
    strings: list[str] = []
    index: dict[str, int] = {}

    def intern(value: str) -> int:
        if value not in index:
            index[value] = len(strings)
            strings.append(value)
        return index[value]

    namespace_uri = intern(apk_check.ANDROID_NS)
    prefix = intern("android")
    children = (*application_children, *manifest_children)
    for literal in (
        "manifest", "application", "uses-sdk", "meta-data", "name", "value", "package",
        "versionName", "versionCode", "minSdkVersion", "targetSdkVersion",
        "hasCode", "extractNativeLibs", "debuggable", "label", "literal",
        *apk_check.RESOURCE_NAMES,
        *(f"com.azurekiln.qfli.toolchain.{key}" for key in metadata_keys),
        *(name for name, _ in application_attributes),
        *(value for _, value in application_attributes),
        *(name for name, _ in manifest_attributes),
        *(value for _, value in manifest_attributes),
        *(name for name, _ in children),
        *(attribute for _, attributes in children for attribute, _ in attributes),
        *(value for _, attributes in children for _, value in attributes),
    ):
        intern(literal)
    package_index = intern(package)
    version_name_index = intern(version_name)

    def attribute(name: str, value: str,
                  namespace: int = namespace_uri) -> tuple[int, int, int, int, int]:
        value_index = intern(value)
        return (namespace, index[name], value_index, apk_check.TYPE_STRING, value_index)

    def encode(name: str, attributes: tuple[tuple[str, str], ...]) -> bytes:
        encoded = [attribute(attribute_name, value)
                   for attribute_name, value in attributes]
        return (_element_start(index[name], encoded) + _element_end(index[name]))

    meta_chunks = b""
    for metadata_index, key in enumerate(metadata_keys):
        if key in omit:
            continue
        entry_name = f"{META_PREFIX}{key}"
        if metadata_value_as_string:
            value_attribute = attribute("value", "literal")
        else:
            resource_id = (metadata_ids or {}).get(key, 0x7F010000 + metadata_index)
            value_attribute = (namespace_uri, index["value"], 0xFFFFFFFF,
                               apk_check.TYPE_REFERENCE, resource_id)
        meta_chunks += _element_start(index["meta-data"], [
            attribute("name", entry_name),
            value_attribute,
        ])
        meta_chunks += _element_end(index["meta-data"])

    attributes: list[tuple[int, int, int, int, int]] = []
    if has_code is not None:
        attributes.append((namespace_uri, index["hasCode"], 0xFFFFFFFF,
                           apk_check.TYPE_INT_BOOLEAN,
                           apk_check.BOOLEAN_TRUE if has_code else 0))
    if extract_native_libs is not None:
        attributes.append((namespace_uri, index["extractNativeLibs"], 0xFFFFFFFF,
                           apk_check.TYPE_INT_BOOLEAN,
                           apk_check.BOOLEAN_TRUE if extract_native_libs else 0))
    if debuggable is not None:
        attributes.append((namespace_uri, index["debuggable"], 0xFFFFFFFF,
                           apk_check.TYPE_INT_BOOLEAN,
                           apk_check.BOOLEAN_TRUE if debuggable else 0))
    attributes.extend(attribute(name, value)
                      for name, value in application_attributes)

    manifest_typed: list[tuple[int, int, int, int, int]] = [
        (0xFFFFFFFF, index["package"], package_index, apk_check.TYPE_STRING, package_index),
        (namespace_uri, index["versionName"], version_name_index,
         apk_check.TYPE_STRING, version_name_index),
        (namespace_uri, index["versionCode"], 0xFFFFFFFF,
         apk_check.TYPE_INT_DEC, version_code),
    ]
    manifest_typed.extend(attribute(name, value,
                                    0xFFFFFFFF if name in ("package", "split")
                                    else namespace_uri)
                          for name, value in manifest_attributes)

    sdk_attributes = [
        (namespace_uri, index["minSdkVersion"], 0xFFFFFFFF,
         apk_check.TYPE_INT_DEC, min_sdk),
        (namespace_uri, index["targetSdkVersion"], 0xFFFFFFFF,
         apk_check.TYPE_INT_DEC, target_sdk),
    ]

    body = _namespace(NS_START, prefix, namespace_uri)
    body += _element_start(index["manifest"], manifest_typed)
    body += _element_start(index["uses-sdk"], sdk_attributes)
    body += _element_end(index["uses-sdk"])
    body += b"".join(encode(name, attributes) for name, attributes in manifest_children)
    body += _element_start(index["application"], attributes)
    body += b"".join(encode(name, attributes) for name, attributes in application_children)
    body += meta_chunks
    body += _element_end(index["application"])
    body += _element_end(index["manifest"])
    body += _namespace(NS_END, prefix, namespace_uri)

    payload = _pool(strings, utf8=utf8) + _resource_map(len(strings)) + body
    return struct.pack("<HHI", 0x0003, 8, 8 + len(payload)) + payload


# --- Synthetic staged root and APK ---------------------------------------

GRADLE_SCRIPT = '''\
val toolchainVersionName = requiredProperty("qfliToolchainVersionName").also {
    require(Regex("[0-9][A-Za-z0-9._-]{0,63}").matches(it))
}
val toolchainVersionCodeText = requiredProperty("qfliToolchainVersionCode")
val toolchainVersionCode = toolchainVersionCodeText.toIntOrNull()?.takeIf {
    Regex("[1-9][0-9]*").matches(toolchainVersionCodeText) && it in 1..2100000000
} ?: throw GradleException("qfliToolchainVersionCode must be a decimal integer in 1..2100000000.")
android {
    defaultConfig {
        versionCode = toolchainVersionCode
        versionName = toolchainVersionName
    }
}
'''


def native_bytes(abi: str, kind: str) -> bytes:
    return (b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 8
            + abi.encode("ascii") + b"\x00" + kind.encode("ascii") + b"\x00" * 32)


def resource_name_for(key: str) -> str:
    """Return the staged resource name for one manifest contract key."""
    return "qfli_toolchain_" + ("assets_version" if key == EXTERNAL_ASSETS_KEY
                                 else key)


def resource_id_for(key: str) -> int:
    """Return the synthetic resource id used for one manifest contract key."""
    return 0x7F010000 + CONTRACT_METADATA_NAMES.index(key)


def write_stage(root: Path, *, extra_native: dict | None = None,
                assets: dict | None = None, metadata: dict | None = None,
                extra_assets: dict | None = None) -> Path:
    """Write the same file set the staging helper emits for a green input."""
    metadata = dict(METADATA if metadata is None else metadata)
    members = {abi: {"libc++_shared.so": native_bytes(abi, "shared"),
                     "libqfli_toolchain.so": native_bytes(abi, "pie")}
               for abi in apk_check.ABIS}
    for abi, extra in (extra_native or {}).items():
        members[abi].update(extra)
    for abi, files in members.items():
        directory = root / "jniLibs" / abi
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (directory / name).write_bytes(data)
    asset_root = root / "assets/qfli-toolchain"
    asset_root.mkdir(parents=True, exist_ok=True)
    documents = {
        "manifest.json": {"schema": 1, "platform": "android"},
        "capabilities.json": {"schema": 1, "language": "cpp", "languages": ["c", "cpp"]},
    }
    documents.update(assets or {})
    for name, document in documents.items():
        (asset_root / name).write_text(
            json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8")
    for name, data in (extra_assets or {}).items():
        path = asset_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    resource = root / "res/values/qfli_toolchain_metadata.xml"
    resource.parent.mkdir(parents=True, exist_ok=True)
    resource.write_text(staged_xml(metadata), encoding="utf-8")
    return root


def build_apk(path: Path, stage_root: Path, *,
              manifest: bytes | None = None,
              extra_entries: dict | None = None,
              drop: tuple[str, ...] = (),
              replace: dict | None = None,
              signature_block: bool = False) -> Path:
    """Write one unsigned APK whose payload mirrors the staged root."""
    entries: list[tuple[str, bytes]] = []
    entries.append(("AndroidManifest.xml", build_manifest() if manifest is None else manifest))
    for abi in apk_check.ABIS:
        for member in sorted((stage_root / "jniLibs" / abi).iterdir()):
            entries.append((f"lib/{abi}/{member.name}", member.read_bytes()))
    asset_root = stage_root / "assets"
    for member in sorted((asset_root / "qfli-toolchain").rglob("*")):
        if member.is_file():
            entries.append((f"assets/{member.relative_to(asset_root).as_posix()}",
                            member.read_bytes()))
    entries.append(("resources.arsc", b"\x02\x00\x0c\x00" + b"\x00" * 8))
    entries = [(name, data) for name, data in entries if name not in drop]
    for name, transform in (replace or {}).items():
        present = [existing for existing, _ in entries]
        assert name in present, f"replace target is absent: {name}"
        entries = [(existing, transform(payload) if existing == name else payload)
                   for existing, payload in entries]
    for name, data in (extra_entries or {}).items():
        entries.append((name, data))
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    if signature_block:
        # One length-prefixed v2 id/value pair. This is structural evidence,
        # not a cryptographically valid signature or a signed-package fixture.
        pair = struct.pack("<QI", 4 + len(b"synthetic signer"), 0x7109871A)
        pair += b"synthetic signer"
        path.write_bytes(_insert_signing_block(path.read_bytes(), pair))
    return path


def patch_declared_sizes(path: Path, sizes: dict) -> Path:
    """Rewrite central-directory uncompressed sizes without touching payloads."""
    with zipfile.ZipFile(path) as archive:
        central = archive.start_dir
        infos = archive.infolist()
    data = bytearray(path.read_bytes())
    for info in infos:
        if info.filename not in sizes:
            continue
        header = data.find(b"PK\x01\x02", central)
        while header >= 0:
            (name_length,) = struct.unpack_from("<H", data, header + 28)
            name = bytes(data[header + 46:header + 46 + name_length]).decode("utf-8")
            if name == info.filename:
                struct.pack_into("<I", data, header + 24, sizes[info.filename])
                break
            header = data.find(b"PK\x01\x02", header + 4)
        else:
            raise AssertionError(f"central directory entry is absent: {info.filename}")
    path.write_bytes(bytes(data))
    return path


def _insert_signing_block(apk: bytes, pairs: bytes) -> bytes:
    """Insert the wire-format signing block independently of checker constants.

    Its total length is ``len(pairs) + 32``. Both uint64 sizes exclude only the
    first size field, so each stores ``len(pairs) + 24``. The last 16 bytes,
    immediately before the ZIP central directory, are the literal magic.
    """
    eocd = apk.rfind(b"PK\x05\x06")
    (central_offset,) = struct.unpack_from("<I", apk, eocd + 16)
    size = len(pairs) + 24
    signed = (struct.pack("<Q", size) + pairs + struct.pack("<Q", size)
              + b"APK Sig Block 42")
    updated = bytearray(apk[:central_offset] + signed + apk[central_offset:])
    struct.pack_into("<I", updated, eocd + len(signed) + 16,
                     central_offset + len(signed))
    return bytes(updated)


def decode_value(value: str) -> str:
    """Mirror only AOSP ResTable::normalizeForOutput's three escapes."""
    body = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{body}"'


def aapt_dump(metadata: dict | None = None, *, drop: tuple[str, ...] = (),
              override: dict | None = None, ids: dict | None = None) -> str:
    """Render AAPT1's sourced ``dump --values resources`` record grammar."""
    values = {**(METADATA if metadata is None else metadata), **(override or {})}
    ids = {**{key: resource_id_for(key) for key in CONTRACT_METADATA_NAMES},
           **(ids or {})}
    rows = [(key, name, ids[apk_check.MANIFEST_KEY_FOR_RESOURCE[key]])
            for key, name in apk_check.STRING_RESOURCES
            if key not in drop and name not in drop]
    lines = ["Package Groups (1)",
             f"Package Group 0 id=0x7f packageCount=1 name={apk_check.PACKAGE_NAME}",
             f"  Package 0 id=0x7f name={apk_check.PACKAGE_NAME}",
             f"    type 0 configCount=1 entryCount={len(rows)}"]
    for _, name, identifier in rows:
        lines.append(f"      spec resource 0x{identifier:08x}"
                     f" {apk_check.PACKAGE_NAME}:string/{name}: flags=0x00000000")
    lines.append("      config (default):")
    for key, name, identifier in rows:
        lines.append(f"        resource 0x{identifier:08x}"
                     f" {apk_check.PACKAGE_NAME}:string/{name}: t=0x03 d=0x00000000"
                     " (s=0x0008 r=0x00)")
        lines.append(f"          (string8) {decode_value(values[key])}")
    return "\n".join(lines) + "\n"


def observed_aapt_dump(*, include_values: bool = False,
                       string_kind: str = "string8") -> str:
    """Reproduce job 144809488093's exact 1932-byte index-only stdout.

    Optional literals are synthetic, not observed: their placement and grammar
    follow AOSP ResTable::print/print_value at the pinned source in the checker.
    """
    rows = (
        ("qfli_toolchain_actions", 0x7F010000, 0x00000001, "[]"),
        ("qfli_toolchain_assets_version", 0x7F010001, 0x00000005, "1"),
        ("qfli_toolchain_commands", 0x7F010002, 0x00000006, "{}"),
        ("qfli_toolchain_language", 0x7F010003, 0x00000002, "cpp"),
        ("qfli_toolchain_manifest", 0x7F010004, 0x00000004, "qfli-toolchain/manifest.json"),
        ("qfli_toolchain_protocol", 0x7F010005, 0x00000003, "qfli-toolchain/1"),
        ("qfli_toolchain_version", 0x7F010006, 0x00000000, "1.0.0"),
    )
    lines = [
        "Package Groups (1)",
        "Package Group 0 id=0x7f packageCount=1 name=" + apk_check.PACKAGE_NAME,
        "  Package 0 id=0x7f name=" + apk_check.PACKAGE_NAME,
        f"    type 0 configCount=1 entryCount={len(rows)}",
    ]
    for name, identifier, _, _ in rows:
        lines.append(f"      spec resource 0x{identifier:08x}"
                     f" {apk_check.PACKAGE_NAME}:string/{name}: flags=0x00000000")
    lines.append("      config (default):")
    for name, identifier, data_index, value in rows:
        lines.append(f"        resource 0x{identifier:08x}"
                     f" {apk_check.PACKAGE_NAME}:string/{name}: t=0x03 "
                     f"d=0x{data_index:08x} (s=0x0008 r=0x00)")
        if include_values:
            lines.append(f"          ({string_kind}) {decode_value(value)}")
    return "\n".join(lines) + "\n"


class ManifestFixtureTest(unittest.TestCase):
    def test_package_attribute_name_is_literal_and_unqualified(self) -> None:
        root = apk_check.parse_binary_xml(build_manifest())
        package = root.attribute("package", "")
        self.assertIsNotNone(package)
        self.assertEqual(package.name, "package")
        self.assertEqual(package.namespace, "")
        self.assertEqual(package.value, "com.azurekiln.qfli.cpp.toolchain")
        self.assertIsNone(root.attribute(package.value, ""))
        self.assertIsNone(root.attribute("package"))

    def test_android_attributes_keep_the_android_namespace(self) -> None:
        root = apk_check.parse_binary_xml(build_manifest(
            manifest_attributes=(("sharedUserId", "example.uid"), ("split", "base")),
            application_attributes=(("label", "Toolchain"),),
            manifest_children=(("uses-permission",
                                (("name", "android.permission.INTERNET"),)),)))
        android_uri = "http://schemas.android.com/apk/res/android"
        for element in root.walk():
            for attribute in element.attributes:
                with self.subTest(element=element.name, attribute=attribute.name):
                    unqualified = element is root and attribute.name in ("package", "split")
                    self.assertEqual(attribute.namespace, "" if unqualified else android_uri)
        application = next(child for child in root.children if child.name == "application")
        for element in application.children:
            self.assertEqual({attribute.name for attribute in element.attributes},
                             {"name", "value"})
            self.assertIsNone(element.attribute("name", ""))
            self.assertIsNone(element.attribute("value", ""))

    def test_android_lookup_does_not_accept_an_unqualified_name(self) -> None:
        element = apk_check.BinaryXmlElement("meta-data")
        element.attributes.append(apk_check.BinaryXmlAttribute(
            "", "name", "com.azurekiln.qfli.toolchain.protocol"))
        self.assertIsNone(element.attribute("name"))
        self.assertEqual(element.attribute("name", "").value,
                         "com.azurekiln.qfli.toolchain.protocol")
        with self.assertRaisesRegex(apk_check.ApkCheckError, "missing name"):
            apk_check._require_string_attribute(element, "name")


class CheckerTestCase(unittest.TestCase):
    """Build one synthetic release tree per test and exercise the checker."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.release = self.root / "release"
        self.release.mkdir()
        self.stage = write_stage(self.root / "stage")
        self.gradle = self.root / "build.gradle.kts"
        self.gradle.write_text(GRADLE_SCRIPT, encoding="utf-8")
        self.aapt = self.root / "aapt"
        self.aapt.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.aapt_text = aapt_dump()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def apk(self, name: str = "qfli-cpp-toolchain-1.0.0-arm64-x64-unsigned.apk",
            release: Path | None = None, **kwargs) -> Path:
        return build_apk((release or self.release) / name, self.stage, **kwargs)

    def run_check(self, apk: Path | None = None, release: Path | None = None) -> dict:
        target = apk or self.apk()
        completed = apk_check.subprocess.CompletedProcess(
            [], 0, self.aapt_text.encode("utf-8"), b"")
        with mock.patch.object(apk_check.subprocess, "run", return_value=completed) as run:
            report = apk_check.check_extension_apk(
                target, release or self.release, self.stage, self.gradle, self.aapt)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         [str(self.aapt), "dump", "--values", "resources", str(target)])
        return report


class GreenPackageTest(CheckerTestCase):
    def test_complete_unsigned_package_passes(self) -> None:
        report = self.run_check()
        self.assertEqual(report["manifest"]["package"], apk_check.PACKAGE_NAME)
        self.assertEqual(report["manifest"]["versionName"], METADATA["version"])
        self.assertFalse(report["manifest"]["hasCode"])
        self.assertTrue(report["manifest"]["extractNativeLibs"])
        self.assertEqual(sorted(report["payload"]["abis"]), sorted(apk_check.ABIS))
        self.assertEqual(report["resources"],
                         {name: METADATA[key]
                          for key, name in apk_check.STRING_RESOURCES})
        self.assertFalse(report["unsigned"]["signingBlock"])
        self.assertEqual(report["gradle"]["properties"],
                         ["qfliToolchainVersionName", "qfliToolchainVersionCode"])

    def test_release_basename_is_not_assumed(self) -> None:
        first = self.root / "release-first"
        second = self.root / "release-nested/deep"
        first.mkdir()
        second.mkdir(parents=True)
        self.run_check(self.apk("toolchain-release-unsigned.apk", release=first), first)
        self.run_check(self.apk("renamed.apk", release=second), second)

    def test_utf8_string_pool_is_accepted(self) -> None:
        self.run_check(self.apk(manifest=build_manifest(utf8=True)))

    def test_unicode_metadata_round_trips(self) -> None:
        metadata = dict(METADATA)
        metadata["actions"] = json.dumps(["编译", "run\n", 'quote"'],
                                         ensure_ascii=False)
        self.stage = write_stage(self.root / "stage-unicode", metadata=metadata)
        self.aapt_text = aapt_dump(metadata)
        report = self.run_check()
        self.assertEqual(report["resources"]["qfli_toolchain_actions"],
                         metadata["actions"])


class PackageShapeFailureTest(CheckerTestCase):
    def assertRejected(self, pattern: str, apk: Path | None = None) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, pattern):
            self.run_check(apk)

    def test_two_release_apks_are_rejected(self) -> None:
        apk = self.apk()
        build_apk(self.release / "second.apk", self.stage)
        self.assertRejected("exactly one APK", apk)

    def test_missing_release_root_apk_is_rejected(self) -> None:
        self.assertRejected("exactly one APK", self.release / "absent.apk")

    def test_explicit_apk_must_be_the_discovered_one(self) -> None:
        self.apk()
        other_release = self.root / "elsewhere"
        other = build_apk(other_release / "release.apk", self.stage)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "differs from the explicit"):
            self.run_check(other, self.release)

    def test_v1_signature_entry_is_rejected(self) -> None:
        self.assertRejected("v1 signature", self.apk(
            extra_entries={"META-INF/CERT.SF": b"Signature-Version: 1.0\n",
                           "META-INF/CERT.RSA": b"\x30\x82"}))

    def test_signing_block_is_rejected(self) -> None:
        self.assertRejected("APK Signing Block", self.apk(signature_block=True))

    def test_dex_entry_is_rejected(self) -> None:
        self.assertRejected("DEX", self.apk(extra_entries={"classes.dex": b"dex\n035\x00"}))

    def test_uninventoried_native_member_is_rejected(self) -> None:
        self.assertRejected("native entries differ", self.apk(
            extra_entries={"lib/arm64-v8a/libextra.so": b"\x7fELF\x02\x01"}))

    def test_missing_native_member_is_rejected(self) -> None:
        self.assertRejected("native entries differ", self.apk(
            drop=("lib/x86_64/libc++_shared.so",)))

    def test_native_bytes_must_match_staged_hashes(self) -> None:
        self.assertRejected("raw SHA-256", self.apk(
            replace={"lib/arm64-v8a/libqfli_toolchain.so":
                     lambda data: data[:-1] + bytes([data[-1] ^ 0xFF])}))

    def test_asset_bytes_must_match_staged_documents(self) -> None:
        self.assertRejected("disagrees with the staged document", self.apk(
            replace={"assets/qfli-toolchain/manifest.json":
                     lambda data: bytes([data[0] ^ 0xFF]) + data[1:]}))

    def test_missing_capabilities_asset_is_rejected(self) -> None:
        self.assertRejected("assets/qfli-toolchain/capabilities.json", self.apk(
            drop=("assets/qfli-toolchain/capabilities.json",)))

    def test_duplicate_zip_entry_is_rejected(self) -> None:
        apk = self.apk()
        with zipfile.ZipFile(apk, "a") as archive:
            archive.writestr("AndroidManifest.xml", build_manifest())
        self.assertRejected("duplicate entry", apk)

    def test_encrypted_entry_is_rejected(self) -> None:
        apk = self.apk()
        # ZipFile clears flag_bits during writes. Patch both on-disk headers
        # after writing, rather than mocking ZipInfo and producing plain ZIPs.
        data = bytearray(apk.read_bytes())
        with zipfile.ZipFile(apk) as archive:
            central = archive.start_dir
            infos = archive.infolist()
        for info in infos:
            self.assertEqual(data[central:central + 4], b"PK\x01\x02")
            name_length, extra_length, comment_length = struct.unpack_from(
                "<HHH", data, central + 28)
            if info.filename.endswith(".so"):
                (flags,) = struct.unpack_from("<H", data, central + 8)
                struct.pack_into("<H", data, central + 8, flags | 0x1)
                (flags,) = struct.unpack_from("<H", data, info.header_offset + 6)
                struct.pack_into("<H", data, info.header_offset + 6, flags | 0x1)
            central += 46 + name_length + extra_length + comment_length
        apk.write_bytes(bytes(data))
        with zipfile.ZipFile(apk) as archive:
            self.assertTrue(all(info.flag_bits & 0x1 for info in archive.infolist()
                                if info.filename.endswith(".so")))
        self.assertRejected("encrypted", apk)

    def test_missing_release_apk_argument_is_rejected(self) -> None:
        empty = self.release / "empty.apk"
        empty.parent.mkdir(parents=True, exist_ok=True)
        empty.write_bytes(b"")
        self.assertRejected("APK is empty", empty)


class SigningBlockTest(CheckerTestCase):
    def test_fixture_places_trailing_size_then_magic_before_central_directory(self) -> None:
        apk = self.apk(signature_block=True)
        data = apk.read_bytes()
        with zipfile.ZipFile(apk) as archive:
            central = archive.start_dir
        self.assertEqual(data[central - 16:central], b"APK Sig Block 42")
        (size,) = struct.unpack_from("<Q", data, central - 24)
        start = central - size - 8
        self.assertEqual(struct.unpack_from("<Q", data, start)[0], size)
        pair_size, identifier = struct.unpack_from("<QI", data, start + 8)
        self.assertEqual(identifier, 0x7109871A)
        self.assertEqual(pair_size, 4 + len(b"synthetic signer"))
        self.assertEqual(data[start + 20:central - 24], b"synthetic signer")
        self.assertNotEqual(data[start + 8:start + 24], b"APK Sig Block 42")

    def test_v2_v3_and_v31_block_ids_are_all_rejected(self) -> None:
        apk = self.apk()
        unsigned = apk.read_bytes()
        for identifier in (0x7109871A, 0xF05368C0, 0x1B93AD61):
            with self.subTest(identifier=hex(identifier)):
                value = b"not a cryptographic signature"
                pair = struct.pack("<QI", 4 + len(value), identifier) + value
                apk.write_bytes(_insert_signing_block(unsigned, pair))
                self.assertTrue(apk_check._has_apk_signing_block(apk))
                with self.assertRaisesRegex(apk_check.ApkCheckError, "APK Signing Block"):
                    self.run_check(apk)

    def test_magic_in_payload_is_not_a_signing_block(self) -> None:
        apk = self.release / "payload-magic.apk"
        with zipfile.ZipFile(apk, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("payload", b"APK Sig Block 42" + b"\x00" * 64)
        self.assertIn(b"APK Sig Block 42", apk.read_bytes())
        self.assertFalse(apk_check._has_apk_signing_block(apk))

    def test_recognized_footer_with_out_of_bounds_size_fails_closed(self) -> None:
        apk = self.apk(signature_block=True)
        signed = apk.read_bytes()
        with zipfile.ZipFile(apk) as archive:
            central = archive.start_dir
        for invalid in (0, 23, central, 0xFFFFFFFFFFFFFFFF):
            with self.subTest(size=invalid):
                data = bytearray(signed)
                struct.pack_into("<Q", data, central - 24, invalid)
                apk.write_bytes(bytes(data))
                with self.assertRaisesRegex(apk_check.ApkCheckError,
                                            "APK Signing Block size is outside"):
                    apk_check._has_apk_signing_block(apk)

    def test_recognized_footer_with_mismatched_leading_size_fails_closed(self) -> None:
        apk = self.apk(signature_block=True)
        data = bytearray(apk.read_bytes())
        with zipfile.ZipFile(apk) as archive:
            central = archive.start_dir
        (size,) = struct.unpack_from("<Q", data, central - 24)
        struct.pack_into("<Q", data, central - size - 8, size + 1)
        apk.write_bytes(bytes(data))
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "APK Signing Block size fields differ"):
            apk_check._has_apk_signing_block(apk)

    def test_reads_are_bounded_and_do_not_materialize_pairs(self) -> None:
        apk = self.apk()
        value = b"x" * (128 * 1024)
        pair = struct.pack("<QI", 4 + len(value), 0x7109871A) + value
        data = _insert_signing_block(apk.read_bytes(), pair)
        apk.write_bytes(data)
        with zipfile.ZipFile(apk) as archive:
            central = archive.start_dir
        reads: list[tuple[int, int]] = []

        class BoundedReader(io.BytesIO):
            def read(self, count: int = -1) -> bytes:
                if not 0 <= count <= 22 + 65535:
                    raise AssertionError(f"unbounded signing-block read: {count}")
                reads.append((self.tell(), count))
                return super().read(count)

        with mock.patch.object(Path, "open", return_value=BoundedReader(data)):
            self.assertTrue(apk_check._has_apk_signing_block(apk))
        self.assertEqual([count for _, count in reads],
                         [min(len(data), 22 + 65535), 24, 8])
        self.assertEqual(reads[-2:], [(central - 24, 24),
                                     (central - len(pair) - 32, 8)])

    def test_maximum_zip_comment_and_embedded_eocd_marker_are_supported(self) -> None:
        apk = self.apk(signature_block=True)
        data = bytearray(apk.read_bytes())
        eocd = data.rfind(b"PK\x05\x06")
        marker = b"PK\x05\x06bad"
        comment = b"x" * (65535 - len(marker)) + marker
        struct.pack_into("<H", data, eocd + 20, len(comment))
        apk.write_bytes(bytes(data) + comment)
        self.assertTrue(apk_check._has_apk_signing_block(apk))


class ManifestFailureTest(CheckerTestCase):
    def assertManifestRejected(self, pattern: str, **kwargs) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, pattern):
            self.run_check(self.apk(manifest=build_manifest(**kwargs)))

    def test_wrong_package_is_rejected(self) -> None:
        self.assertManifestRejected("package is", package="com.example.toolchain")

    def test_wrong_version_code_is_rejected(self) -> None:
        self.assertManifestRejected("versionCode", version_code=0)

    def test_version_code_above_the_gradle_limit_is_rejected(self) -> None:
        self.assertManifestRejected("versionCode", version_code=2100000001)

    def test_invalid_version_name_is_rejected(self) -> None:
        self.assertManifestRejected("nonempty string", version_name="")

    def test_wrong_min_sdk_is_rejected(self) -> None:
        self.assertManifestRejected("minSdkVersion", min_sdk=21)

    def test_wrong_target_sdk_is_rejected(self) -> None:
        self.assertManifestRejected("targetSdkVersion", target_sdk=35)

    def test_has_code_true_is_rejected(self) -> None:
        self.assertManifestRejected("hasCode must be false", has_code=True)

    def test_missing_has_code_is_rejected(self) -> None:
        self.assertManifestRejected("missing hasCode", has_code=None)

    def test_extract_native_libs_false_is_rejected(self) -> None:
        self.assertManifestRejected("extractNativeLibs must be true",
                                    extract_native_libs=False)

    def test_debuggable_application_is_rejected(self) -> None:
        self.assertManifestRejected("debuggable", debuggable=True)

    def test_component_without_a_name_is_still_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "unexpected elements"):
            self.run_check(self.apk(manifest=build_manifest(
                application_children=(("service", ()),))))

    def test_permission_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "unexpected elements"):
            self.run_check(self.apk(manifest=build_manifest(
                manifest_children=(("uses-permission",
                                    (("name", "android.permission.INTERNET"),)),))))

    def test_instrumentation_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "unexpected elements"):
            self.run_check(self.apk(manifest=build_manifest(
                application_children=(("instrumentation", (("name", "Runner"),)),))))

    def test_split_name_is_rejected(self) -> None:
        self.assertManifestRejected("split name", manifest_attributes=(("split", "base"),))

    def test_forbidden_android_manifest_attributes_are_rejected(self) -> None:
        for name in ("versionCodeMajor", "sharedUserId", "requiredSplitTypes", "splitTypes"):
            with self.subTest(attribute=name):
                self.assertManifestRejected(name, manifest_attributes=((name, "1"),))

    def test_missing_meta_data_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "meta-data keys differ"):
            self.run_check(self.apk(manifest=build_manifest(omit=("commands",))))

    def test_extra_meta_data_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "not a contract key"):
            self.run_check(self.apk(manifest=build_manifest(
                metadata_keys=(*CONTRACT_METADATA_NAMES, "extra"))))

    def test_snake_case_assets_key_is_rejected(self) -> None:
        """The external contract key is camelCase ``assetsVersion`` only."""
        with self.assertRaisesRegex(apk_check.ApkCheckError, "not a contract key"):
            self.run_check(self.apk(manifest=build_manifest(
                metadata_keys=tuple("assets_version" if key == EXTERNAL_ASSETS_KEY
                                    else key for key in CONTRACT_METADATA_NAMES))))

    def test_contract_assets_key_is_camel_case(self) -> None:
        """The external name is asserted literally, not read from a shared list."""
        literal = "com.azurekiln.qfli.toolchain.assetsVersion".encode("utf-16-le")
        self.assertIn(literal, build_manifest())
        self.assertIn("assetsVersion", apk_check.MANIFEST_METADATA_KEYS)
        self.assertNotIn("assets_version", apk_check.MANIFEST_METADATA_KEYS)
        self.assertEqual(apk_check.MANIFEST_KEY_FOR_RESOURCE["assets_version"],
                         "assetsVersion")

    def test_meta_data_must_reference_a_compiled_resource(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "must reference a string resource"):
            self.run_check(self.apk(manifest=build_manifest(
                metadata_value_as_string=True)))

    def test_wrong_version_name_against_staged_metadata_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "staged metadata.version"):
            self.run_check(self.apk(manifest=build_manifest(version_name="2.0.0")))

    def test_truncated_manifest_is_rejected(self) -> None:
        truncated = build_manifest()[:60]
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "binary XML: chunk runs past the parent chunk"):
            self.run_check(self.apk(manifest=truncated))

    def test_plain_text_manifest_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "binary XML"):
            self.run_check(self.apk(
                manifest=b'<manifest package="com.azurekiln.qfli.cpp.toolchain"/>'))


class StagedResourceFailureTest(CheckerTestCase):
    def use_metadata(self, **overrides) -> None:
        metadata = {**METADATA, **overrides}
        self.stage = write_stage(self.root / "stage-alt", metadata=metadata)
        self.aapt_text = aapt_dump(metadata)

    def assertRejected(self, pattern: str) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, pattern):
            self.run_check()

    def test_empty_actions_json_is_rejected(self) -> None:
        self.use_metadata(actions="")
        self.assertRejected("actions is required|metadata.actions is empty")

    def test_actions_must_be_json(self) -> None:
        self.use_metadata(actions="not json")
        self.assertRejected("actions/commands must be JSON")

    def test_commands_must_be_a_json_object(self) -> None:
        self.use_metadata(commands="[]")
        self.assertRejected("commands must be a JSON object")

    def test_protocol_value_is_fixed(self) -> None:
        self.use_metadata(protocol="qfli-toolchain/2")
        self.assertRejected("metadata.protocol")

    def test_manifest_pointer_is_fixed(self) -> None:
        self.use_metadata(manifest="qfli-toolchain/other.json")
        self.assertRejected("metadata.manifest")

    def test_staged_xml_must_quote_each_value(self) -> None:
        resource = self.stage / apk_check.METADATA_RESOURCE
        resource.write_text(staged_xml().replace(
            '<string name="qfli_toolchain_language" translatable="false" '
            'formatted="false">"cpp"',
            '<string name="qfli_toolchain_language" translatable="false" '
            'formatted="false">cpp', 1), encoding="utf-8")
        self.assertRejected("one quoted Android string")

    def test_missing_staged_resource_is_rejected(self) -> None:
        resource = self.stage / apk_check.METADATA_RESOURCE
        text = staged_xml().replace('    <string name="qfli_toolchain_manifest"'
                                    ' translatable="false" formatted="false">'
                                    '"qfli-toolchain/manifest.json"</string>\n', "")
        resource.write_text(text, encoding="utf-8")
        self.aapt_text = aapt_dump(drop=("qfli_toolchain_manifest",))
        self.assertRejected("missing resources")

    def test_translatable_resource_is_rejected(self) -> None:
        resource = self.stage / apk_check.METADATA_RESOURCE
        resource.write_text(staged_xml().replace(
            'name="qfli_toolchain_protocol" translatable="false"',
            'name="qfli_toolchain_protocol" translatable="true"'), encoding="utf-8")
        self.assertRejected("must not be translatable")

    def test_compiled_value_mismatch_is_rejected(self) -> None:
        self.aapt_text = aapt_dump(override={"language": "c++"})
        self.assertRejected("differs from staged metadata.language")

    def test_missing_compiled_resource_is_rejected(self) -> None:
        self.aapt_text = aapt_dump(drop=("qfli_toolchain_assets_version",))
        self.assertRejected("compiled string resources differ")

    def test_conflicting_compiled_values_are_rejected(self) -> None:
        text = aapt_dump() + aapt_dump(override={"language": "cpp2"})
        with self.assertRaisesRegex(apk_check.ApkCheckError, "conflicting decoded values"):
            apk_check.parse_decoded_string_resources(text)

    def test_aapt_escape_decoding_is_exact(self) -> None:
        self.aapt_text = aapt_dump(override={"actions": '["a\\tb"]'})
        parsed = apk_check.parse_decoded_string_resources(self.aapt_text)
        self.assertEqual(parsed["qfli_toolchain_actions"]["value"],
                         '["a\\tb"]')

    def test_resource_without_a_declared_id_is_rejected(self) -> None:
        text = "\n".join(
            line.replace("0x7f010000", "")
            for line in aapt_dump().splitlines()
            if "spec resource" not in line)
        with self.assertRaisesRegex(apk_check.ApkCheckError, "no declared resource id"):
            apk_check.parse_decoded_string_resources(text)

    def test_resource_declared_with_two_ids_is_rejected(self) -> None:
        text = aapt_dump() + ("      spec resource 0x7f019999"
                             f" {apk_check.PACKAGE_NAME}:string/qfli_toolchain_protocol:"
                             " flags=0x00000000")
        with self.assertRaisesRegex(apk_check.ApkCheckError, "two different ids"):
            apk_check.parse_decoded_string_resources(text)

    def test_aapt_index_only_dump_is_not_treated_as_compiled_text(self) -> None:
        # Hosted AAPT output reports d=0x... string-pool indices, with no
        # literals, unless the checker requests --values.
        text = observed_aapt_dump()
        self.assertEqual(len(text.encode("utf-8")), 1932)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "resource qfli_toolchain_actions declares no compiled value"):
            apk_check.parse_decoded_string_resources(text)

    def test_non_string_compiled_value_is_rejected(self) -> None:
        text = aapt_dump().replace(
            "qfli_toolchain_actions: t=0x03", "qfli_toolchain_actions: t=0x01", 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "qfli_toolchain_actions is not a compiled string"):
            apk_check.parse_decoded_string_resources(text)

    def test_untyped_quoted_value_is_rejected(self) -> None:
        text = aapt_dump().replace('(string8) "[]"', '(other) "[]"', 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "qfli_toolchain_actions has an unknown compiled value"):
            apk_check.parse_decoded_string_resources(text)

    def test_resource_without_a_compiled_value_is_rejected(self) -> None:
        text = "\n".join([
            "Package Resources:",
            "    spec resource 0x7f010005"
            f" {apk_check.PACKAGE_NAME}:string/qfli_toolchain_assets_version: flags=0x00000000",
            "    resource 0x7f010005"
            f" {apk_check.PACKAGE_NAME}:string/qfli_toolchain_assets_version:"
            " t=0x03 d=0x00000000 (s=0x0008 r=0x00)",
        ])
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "declares no compiled value"):
            apk_check.parse_decoded_string_resources(text)


class AaptObservedGrammarTest(CheckerTestCase):
    """The hosted index-only layout plus literals from the official grammar."""

    EXPECTED = {
        "qfli_toolchain_actions": {"id": 0x7F010000, "value": "[]"},
        "qfli_toolchain_assets_version": {"id": 0x7F010001, "value": "1"},
        "qfli_toolchain_commands": {"id": 0x7F010002, "value": "{}"},
        "qfli_toolchain_language": {"id": 0x7F010003, "value": "cpp"},
        "qfli_toolchain_manifest": {"id": 0x7F010004,
                                    "value": "qfli-toolchain/manifest.json"},
        "qfli_toolchain_protocol": {"id": 0x7F010005, "value": "qfli-toolchain/1"},
        "qfli_toolchain_version": {"id": 0x7F010006, "value": "1.0.0"},
    }

    def test_sourced_string8_and_string16_rows_bind_all_seven_ids(self) -> None:
        for kind in ("string8", "string16"):
            with self.subTest(kind=kind):
                parsed = apk_check.parse_decoded_string_resources(
                    observed_aapt_dump(include_values=True, string_kind=kind))
                self.assertEqual(parsed, self.EXPECTED)

    def test_numeric_only_dump_is_rejected_by_the_whole_package_check(self) -> None:
        self.aapt_text = observed_aapt_dump()
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "qfli_toolchain_actions declares no compiled value") as raised:
            self.run_check()
        self.assertIn("aapt dump resources stdout excerpt ", str(raised.exception))

    def test_observed_id_order_passes_the_whole_package_check(self) -> None:
        ids = {"actions": 0x7F010000, "assetsVersion": 0x7F010001,
               "commands": 0x7F010002, "language": 0x7F010003,
               "manifest": 0x7F010004, "protocol": 0x7F010005, "version": 0x7F010006}
        for kind in ("string8", "string16"):
            with self.subTest(kind=kind):
                self.aapt_text = observed_aapt_dump(include_values=True, string_kind=kind)
                report = self.run_check(self.apk(manifest=build_manifest(metadata_ids=ids)))
                self.assertEqual(report["resources"],
                                 {name: entry["value"] for name, entry in self.EXPECTED.items()})

    def test_exact_aosp_escaping_preserves_every_value_byte(self) -> None:
        value = '雪"\\\n\t\r\v\f\x85\u2028\u2029 @string/not_a_reference'
        self.assertEqual(decode_value('a\\b"c\nd\t\r'), '"a\\\\b\\"c\\nd\t\r"')
        for kind in ("string8", "string16"):
            with self.subTest(kind=kind):
                text = aapt_dump(override={"actions": value}).replace(
                    "(string8)", f"({kind})")
                parsed = apk_check.parse_decoded_string_resources(text)
                self.assertEqual(parsed["qfli_toolchain_actions"]["value"], value)

    def test_literal_is_not_reinterpreted_as_a_resource_declaration(self) -> None:
        value = ('resource 0x7f019999 '
                 'com.azurekiln.qfli.cpp.toolchain:string/qfli_toolchain_protocol: '
                 't=0x01 d=0x00000000 "decoy"')
        parsed = apk_check.parse_decoded_string_resources(
            aapt_dump(override={"actions": value}))
        self.assertEqual(parsed["qfli_toolchain_actions"]["value"], value)
        self.assertEqual(parsed["qfli_toolchain_protocol"]["id"], resource_id_for("protocol"))

    def test_public_string_and_equal_repeated_configuration_are_accepted(self) -> None:
        text = observed_aapt_dump(include_values=True)
        public = text.replace("(s=0x0008 r=0x00)", "(s=0x0008 r=0x00) (PUBLIC)")
        parsed = apk_check.parse_decoded_string_resources(text + public)
        self.assertEqual(parsed, self.EXPECTED)

    def test_unknown_or_unquoted_value_after_valid_configuration_is_not_skipped(self) -> None:
        good = observed_aapt_dump(include_values=True)
        for replacement in ('(string) null', '(reference) 0x7f010000',
                            '(other) "[]"', '(string8) []',
                            '(default) (string8) "[]"', '(string8) "[]" trailing',
                            '(string8) "[]" "second"', '(string8) "unterminated'):
            with self.subTest(replacement=replacement):
                malformed = good.replace('(string8) "[]"', replacement, 1)
                with self.assertRaisesRegex(apk_check.ApkCheckError,
                                            "qfli_toolchain_actions has an unknown compiled value"):
                    apk_check.parse_decoded_string_resources(good + malformed)

    def test_unknown_escapes_are_not_decoded_using_a_guessed_grammar(self) -> None:
        good = observed_aapt_dump(include_values=True)
        for escaped in (r"\t", r"\r", r"\u005b", r"\x5b", r"\q", r"\/", r"\'", r"\0"):
            with self.subTest(escaped=escaped):
                malformed = good.replace('(string8) "[]"', f'(string8) "{escaped}"', 1)
                with self.assertRaisesRegex(apk_check.ApkCheckError, "unsupported AAPT escape"):
                    apk_check.parse_decoded_string_resources(malformed)

    def test_absent_value_in_any_configuration_is_not_covered_by_a_good_one(self) -> None:
        good = observed_aapt_dump(include_values=True)
        malformed = good.replace('          (string8) "[]"\n', "", 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "qfli_toolchain_actions declares no compiled value"):
            apk_check.parse_decoded_string_resources(good + malformed)

    def test_value_cannot_be_donated_across_an_unrelated_resource(self) -> None:
        text = observed_aapt_dump(include_values=True).replace(
            '          (string8) "[]"',
            '        resource 0x7f020000 '
            'com.azurekiln.qfli.cpp.toolchain:drawable/decoy: '
            't=0x03 d=0x00000001 (s=0x0008 r=0x00)\n'
            '          (string8) "[]"', 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "qfli_toolchain_actions declares no compiled value"):
            apk_check.parse_decoded_string_resources(text)

    def test_spec_only_and_extra_unbound_values_are_rejected(self) -> None:
        good = observed_aapt_dump(include_values=True)
        first = good.index("        resource ")
        with self.assertRaisesRegex(apk_check.ApkCheckError, "declares no compiled value"):
            apk_check.parse_decoded_string_resources(good[:first])
        doubled = good.replace('(string8) "[]"', '(string8) "[]"\n          (string8) "[]"', 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError, "unbound compiled value"):
            apk_check.parse_decoded_string_resources(doubled)

    def test_invalid_typed_rows_do_not_borrow_correct_literals(self) -> None:
        good = observed_aapt_dump(include_values=True)
        for original, replacement, error in (
            ("qfli_toolchain_actions: t=0x03", "qfli_toolchain_actions: t=0x01",
             "not a compiled string"),
            ("qfli_toolchain_actions: t=0x03", "qfli_toolchain_actions: t=0x10",
             "not a compiled string"),
            ("qfli_toolchain_actions: t=0x03", "qfli_toolchain_actions: type=string",
             "unknown compiled record"),
            ("d=0x00000001", "d=not-an-index", "unknown compiled record"),
            ("(s=0x0008 r=0x00)", "(s=0x0007 r=0x00)", "unknown compiled record"),
            ("(s=0x0008 r=0x00)", "(s=0x0008 r=0x01)", "unknown compiled record"),
            ("qfli_toolchain_actions: t=0x03 d=0x00000001 (s=0x0008 r=0x00)",
             "qfli_toolchain_actions: <bag>", "unknown compiled record"),
            ("flags=0x00000000", "flags=unknown", "unknown spec record"),
        ):
            with self.subTest(replacement=replacement):
                with self.assertRaisesRegex(apk_check.ApkCheckError, error):
                    apk_check.parse_decoded_string_resources(
                        good.replace(original, replacement, 1))

    def test_spec_and_compiled_identity_must_agree(self) -> None:
        good = observed_aapt_dump(include_values=True)
        for original, replacement, error in (
            ("resource 0x7f010000", "resource 0x00000000", "null resource id"),
            ("        resource 0x7f010000", "        resource 0x7f019999", "two different ids"),
            ("        resource 0x7f010000", "        resource invalid", "no declared resource id"),
            ("string/qfli_toolchain_actions:", "string/qfli_toolchain_actions.:",
             "malformed record"),
            ("com.azurekiln.qfli.cpp.toolchain:string/qfli_toolchain_actions:",
             "other.package:string/qfli_toolchain_actions:", "wrong package"),
            ("string/qfli_toolchain_actions:", "integer/qfli_toolchain_actions:",
             "not declared as a string"),
        ):
            with self.subTest(replacement=replacement):
                with self.assertRaisesRegex(apk_check.ApkCheckError, error):
                    apk_check.parse_decoded_string_resources(
                        good.replace(original, replacement, 1))

    def test_observed_ids_still_require_manifest_binding_and_seven_value_equality(self) -> None:
        text = observed_aapt_dump(include_values=True)
        ids = {"actions": 0x7F010000, "assetsVersion": 0x7F010001,
               "commands": 0x7F010002, "language": 0x7F010003,
               "manifest": 0x7F010004, "protocol": 0x7F010005, "version": 0x7F010006}
        parsed = apk_check.parse_decoded_string_resources(text)
        self.assertEqual(apk_check.verify_string_resources(parsed, METADATA, ids),
                         {name: entry["value"] for name, entry in self.EXPECTED.items()})
        swapped = {**ids, "protocol": ids["language"], "language": ids["protocol"]}
        with self.assertRaisesRegex(apk_check.ApkCheckError, "meta-data for protocol"):
            apk_check.verify_string_resources(parsed, METADATA, swapped)
        tampered = apk_check.parse_decoded_string_resources(
            text.replace('(string8) "cpp"', '(string8) "c++"', 1))
        with self.assertRaisesRegex(apk_check.ApkCheckError, "staged metadata.language"):
            apk_check.verify_string_resources(tampered, METADATA, ids)
        missing = dict(parsed)
        del missing["qfli_toolchain_version"]
        with self.assertRaisesRegex(apk_check.ApkCheckError, "compiled string resources differ"):
            apk_check.verify_string_resources(missing, METADATA, ids)
        conflicting = text.replace('(string8) "cpp"', '(string8) "c++"', 1)
        with self.assertRaisesRegex(apk_check.ApkCheckError, "conflicting decoded values"):
            apk_check.parse_decoded_string_resources(text + conflicting)


class AaptParseDiagnosticTest(CheckerTestCase):
    """Mock only AAPT; exercise strict parsing and its diagnostic boundary."""

    MISSING_VALUE_DUMP = (
        b"Package Resources:\n"
        b"    resource 0x7f010003 "
        b"com.azurekiln.qfli.cpp.toolchain:string/qfli_toolchain_actions: "
        b"t=0x03 d=0x00000001 (s=0x0008 r=0x00)\n"
    )
    MISSING_VALUE_ERROR = "resource qfli_toolchain_actions declares no compiled value"

    def decode(self, stdout: bytes, *, returncode: int = 0,
               stderr: bytes = b"") -> dict:
        completed = apk_check.subprocess.CompletedProcess(
            [], returncode, stdout, stderr)
        with mock.patch.object(apk_check.subprocess, "run", return_value=completed) as run:
            try:
                return apk_check.decode_apk_resources(
                    self.aapt, self.release / "synthetic.apk")
            finally:
                run.assert_called_once()
                command = run.call_args.args[0]
                self.assertEqual(command,
                                 [str(self.aapt), "dump", "--values", "resources",
                                  str(self.release / "synthetic.apk")])

    def test_success_has_no_dump_diagnostic(self) -> None:
        dump = aapt_dump().encode("utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            decoded = self.decode(dump)
        self.assertEqual(decoded, {
            name: {"id": resource_id_for(apk_check.MANIFEST_KEY_FOR_RESOURCE[key]),
                   "value": METADATA[key]}
            for key, name in apk_check.STRING_RESOURCES
        })
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(stdout.getvalue(), "")

    def test_missing_value_keeps_error_and_quotes_dump_controls(self) -> None:
        dump = (self.MISSING_VALUE_DUMP + b"\x1b[31m\r\n::error::synthetic\x00"
                + "雪\u2028".encode("utf-8"))
        with self.assertRaises(apk_check.ApkCheckError) as raised:
            self.decode(dump)
        message = str(raised.exception)
        original, diagnostic = message.split("\n", 1)
        self.assertEqual(original, self.MISSING_VALUE_ERROR)
        self.assertIsInstance(raised.exception.__cause__, apk_check.ApkCheckError)
        self.assertEqual(str(raised.exception.__cause__), original)
        self.assertEqual(diagnostic,
                         f"aapt dump resources stdout excerpt ({len(dump)}/{len(dump)} bytes): "
                         + json.dumps(dump.decode("utf-8"), ensure_ascii=True))
        self.assertEqual(message.count("\n"), 1)
        for control in ("\x1b", "\r", "\x00", "\u2028"):
            self.assertNotIn(control, message)

    def test_dump_excerpt_is_bounded_and_marks_only_truncated_output(self) -> None:
        limit = apk_check.MAX_AAPT_DIAGNOSTIC_BYTES
        prefix = self.MISSING_VALUE_DUMP.ljust(limit, b"\x01")
        for tail in (b"", b"OMITTED_TAIL"):
            with self.subTest(truncated=bool(tail)):
                dump = prefix + tail
                with self.assertRaises(apk_check.ApkCheckError) as raised:
                    self.decode(dump)
                message = str(raised.exception)
                marker = "; truncated" if tail else ""
                self.assertEqual(
                    message,
                    self.MISSING_VALUE_ERROR
                    + f"\naapt dump resources stdout excerpt ({limit}/{len(dump)} bytes{marker}): "
                    + json.dumps(prefix.decode("utf-8"), ensure_ascii=True))
                self.assertLessEqual(len(message.encode("utf-8")), 6 * limit + 256)
                self.assertNotIn("OMITTED_TAIL", message)

    def test_excerpt_truncation_inside_utf8_does_not_mask_parse_error(self) -> None:
        limit = apk_check.MAX_AAPT_DIAGNOSTIC_BYTES
        dump = self.MISSING_VALUE_DUMP.ljust(limit - 1, b" ") + "雪".encode("utf-8")
        with self.assertRaises(apk_check.ApkCheckError) as raised:
            self.decode(dump)
        message = str(raised.exception)
        self.assertTrue(message.startswith(self.MISSING_VALUE_ERROR + "\n"))
        self.assertIn(f"({limit}/{len(dump)} bytes; truncated)", message)
        quoted = message.split(": ", 1)[1]
        self.assertEqual(json.loads(quoted), dump[:limit].decode("utf-8", "replace"))

    def test_conflicting_values_still_fail_with_dump_diagnostic(self) -> None:
        dump = (aapt_dump() + aapt_dump(override={"language": "cpp2"})).encode("utf-8")
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "conflicting decoded values") as raised:
            self.decode(dump)
        self.assertIn("\naapt dump resources stdout excerpt ", str(raised.exception))
        self.assertIsInstance(raised.exception.__cause__, apk_check.ApkCheckError)

    def test_nonzero_exit_does_not_add_parse_diagnostic(self) -> None:
        with self.assertRaises(apk_check.ApkCheckError) as raised:
            self.decode(self.MISSING_VALUE_DUMP, returncode=1, stderr=b"synthetic failure")
        self.assertEqual(str(raised.exception),
                         "aapt dump resources failed: synthetic failure")

    def test_invalid_utf8_does_not_add_parse_diagnostic(self) -> None:
        with self.assertRaises(apk_check.ApkCheckError) as raised:
            self.decode(self.MISSING_VALUE_DUMP + b"\xff")
        self.assertEqual(str(raised.exception), "aapt output is not UTF-8")

    def test_output_limit_is_checked_before_parse_diagnostic(self) -> None:
        limit = len(self.MISSING_VALUE_DUMP) - 1
        with mock.patch.object(apk_check, "MAX_AAPT_OUTPUT_BYTES", limit), \
                self.assertRaises(apk_check.ApkCheckError) as raised:
            self.decode(self.MISSING_VALUE_DUMP)
        self.assertEqual(str(raised.exception), f"aapt output exceeds {limit} bytes")

    def test_cli_parse_failure_emits_diagnostic_without_success_report(self) -> None:
        apk = self.apk()
        report = self.root / "report.json"
        completed = apk_check.subprocess.CompletedProcess(
            [], 0, self.MISSING_VALUE_DUMP, b"")
        with mock.patch.object(apk_check.subprocess, "run", return_value=completed) as run, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as stderr, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            status = apk_check.main([
                "--release-root", str(self.release), "--apk", str(apk),
                "--stage-root", str(self.stage), "--gradle-file", str(self.gradle),
                "--aapt", str(self.aapt), "--report", str(report),
            ])
        run.assert_called_once()
        self.assertEqual(status, 1)
        self.assertFalse(report.exists())
        self.assertEqual(stdout.getvalue(), "")
        self.assertTrue(stderr.getvalue().startswith(
            "check-android-extension-apk: " + self.MISSING_VALUE_ERROR + "\n"))
        self.assertIn("aapt dump resources stdout excerpt ", stderr.getvalue())


class SwappedResourceTest(CheckerTestCase):
    """A manifest may not alias one metadata key to another key's resource."""

    def test_swapped_protocol_reference_is_rejected(self) -> None:
        swapped = {"protocol": resource_id_for("language")}
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "but qfli_toolchain_protocol is"):
            self.run_check(self.apk(manifest=build_manifest(metadata_ids=swapped)))

    def test_swapped_language_reference_is_rejected(self) -> None:
        swapped = {"language": resource_id_for("protocol")}
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "but qfli_toolchain_language is"):
            self.run_check(self.apk(manifest=build_manifest(metadata_ids=swapped)))

    def test_swapped_commands_and_actions_reference_is_rejected(self) -> None:
        swapped = {"actions": resource_id_for("commands"),
                   "commands": resource_id_for("actions")}
        with self.assertRaisesRegex(apk_check.ApkCheckError, "meta-data for actions"):
            self.run_check(self.apk(manifest=build_manifest(metadata_ids=swapped)))

    def test_aliasing_two_keys_to_one_resource_is_rejected(self) -> None:
        shared = resource_id_for("actions")
        self.aapt_text = aapt_dump(ids={"commands": shared})
        with self.assertRaisesRegex(apk_check.ApkCheckError, "aliases the resource"):
            self.run_check(self.apk(manifest=build_manifest(
                metadata_ids={"commands": shared})))

    def test_all_seven_strings_present_does_not_excuse_a_swap(self) -> None:
        # All seven staged strings and all seven compiled resources stay intact;
        # only the meta-data reference for ``version`` is pointed elsewhere.
        swapped = {"version": resource_id_for(EXTERNAL_ASSETS_KEY)}
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "but qfli_toolchain_version is"):
            self.run_check(self.apk(manifest=build_manifest(metadata_ids=swapped)))

    def test_aapt_ids_must_match_the_manifest_references(self) -> None:
        self.aapt_text = aapt_dump(ids={"language": 0x7F019ABC})
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "but qfli_toolchain_language is"):
            self.run_check()

    def test_string_value_that_looks_like_a_resource_is_not_a_declaration(self) -> None:
        parsed = apk_check.parse_decoded_string_resources(aapt_dump())
        self.assertEqual(set(parsed), set(apk_check.RESOURCE_NAMES))
        self.assertEqual(parsed["qfli_toolchain_protocol"]["value"],
                         METADATA["protocol"])

    def test_other_resource_types_do_not_donate_values(self) -> None:
        # A ``drawable/...`` block between two string blocks must end the first
        # block instead of leaking its literal into the previous string.
        text = aapt_dump().replace(
            '          (string8) "{}"\n',
            '          (string8) "{}"\n'
            "        resource 0x7f020000 "
            "com.azurekiln.qfli.cpp.toolchain:drawable/decoy: "
            "t=0x03 d=0x00000000 (s=0x0008 r=0x00)\n"
            '          (string8) "decoy"\n', 1)
        parsed = apk_check.parse_decoded_string_resources(text)
        self.assertEqual(parsed["qfli_toolchain_manifest"]["value"],
                         METADATA["manifest"])


class AssetTreeTest(CheckerTestCase):
    def test_all_staged_assets_are_required_in_the_apk(self) -> None:
        self.stage = write_stage(
            self.root / "stage-assets",
            extra_assets={"data/sysroot.zip": b"PK\x03\x04payload",
                          "data/notes.txt": b"direct data"})
        report = self.run_check()
        self.assertEqual(report["payload"]["assetCount"], 4)
        self.assertIn("qfli-toolchain/data/sysroot.zip", report["payload"]["assets"])

    def test_missing_declared_data_asset_is_rejected(self) -> None:
        self.stage = write_stage(self.root / "stage-assets",
                                 extra_assets={"data/sysroot.zip": b"payload"})
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "asset entries differ|assets tree"):
            self.run_check(self.apk(drop=("assets/qfli-toolchain/data/sysroot.zip",)))

    def test_tampered_data_asset_is_rejected(self) -> None:
        self.stage = write_stage(self.root / "stage-assets",
                                 extra_assets={"data/sysroot.zip": b"payload"})
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "SHA-256 disagrees with the staged asset"):
            self.run_check(self.apk(
                replace={"assets/qfli-toolchain/data/sysroot.zip":
                         lambda _data: b"payloaX"}))

    def test_undeclared_apk_asset_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "asset entries differ"):
            self.run_check(self.apk(
                extra_entries={"assets/qfli-toolchain/data/extra.bin": b"x"}))

    def test_undeclared_asset_outside_payload_root_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "asset entries differ"):
            self.run_check(self.apk(
                extra_entries={"assets/qfli-toolchain-extra/leak.bin": b"x"}))

    def test_asset_inside_a_subdirectory_is_hashed(self) -> None:
        self.stage = write_stage(self.root / "stage-assets",
                                 extra_assets={"data/deep/nested/blob.bin": b"blob"})
        report = self.run_check()
        self.assertIn("qfli-toolchain/data/deep/nested/blob.bin",
                      report["payload"]["assets"])

    def test_manifest_and_capabilities_must_stay_in_the_tree(self) -> None:
        (self.stage / "assets/qfli-toolchain/capabilities.json").unlink()
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    r"missing qfli-toolchain/capabilities\.json"):
            self.run_check()

    def test_staged_asset_outside_the_payload_root_is_rejected(self) -> None:
        (self.stage / "assets/stray.bin").write_bytes(b"stray")
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "undeclared entries"):
            self.run_check()


class DeclaredSizeTest(CheckerTestCase):
    def test_oversize_declared_manifest_is_rejected_before_reading(self) -> None:
        apk = patch_declared_sizes(self.apk(), {"AndroidManifest.xml": 8 * 1024 * 1024})
        with self.assertRaisesRegex(apk_check.ApkCheckError,
                                    "AndroidManifest.xml declares .* limit is"):
            self.run_check(apk)

    def test_oversize_declared_asset_is_rejected_before_reading(self) -> None:
        apk = patch_declared_sizes(
            self.apk(), {"assets/qfli-toolchain/manifest.json": 2 * 1024 * 1024})
        with self.assertRaisesRegex(apk_check.ApkCheckError, "declares .* limit is"):
            self.run_check(apk)

    def test_bounded_read_applies_the_caller_limit(self) -> None:
        apk = self.apk()
        with zipfile.ZipFile(apk) as archive:
            info = archive.getinfo("AndroidManifest.xml")
            with self.assertRaisesRegex(apk_check.ApkCheckError,
                                        "declares .* limit is 2"):
                apk_check._bounded_zip_read(archive, info, 2, "AndroidManifest.xml")

    def test_bounded_read_rejects_a_directory_entry(self) -> None:
        apk = self.apk()
        with zipfile.ZipFile(apk, "a") as archive:
            archive.writestr("assets/qfli-toolchain/data/", b"")
        with zipfile.ZipFile(apk) as archive:
            info = archive.getinfo("assets/qfli-toolchain/data/")
            with self.assertRaisesRegex(apk_check.ApkCheckError, "directory entry"):
                apk_check._bounded_zip_read(archive, info, 1024, "data/")


class StagedInventoryFailureTest(CheckerTestCase):
    def test_unexpected_native_member_in_stage_is_rejected(self) -> None:
        apk = self.apk()
        path = self.stage / "jniLibs/x86_64/notes.txt"
        path.write_text("payload", encoding="utf-8")
        with self.assertRaisesRegex(apk_check.ApkCheckError, r"not a lib\*\.so member"):
            self.run_check(apk)

    def test_symlinked_native_member_is_rejected(self) -> None:
        apk = self.apk()
        path = self.stage / "jniLibs/x86_64/libextra.so"
        path.symlink_to(self.root / "outside.so")
        with self.assertRaisesRegex(apk_check.ApkCheckError, "not a regular file|link"):
            self.run_check(apk)

    def test_missing_driver_in_stage_is_rejected(self) -> None:
        apk = self.apk()
        (self.stage / "jniLibs/arm64-v8a/libqfli_toolchain.so").unlink()
        with self.assertRaisesRegex(apk_check.ApkCheckError, "missing libqfli_toolchain.so"):
            self.run_check(apk)

    def test_missing_abi_directory_is_rejected(self) -> None:
        apk = self.apk()
        for member in (self.stage / "jniLibs/x86_64").iterdir():
            member.unlink()
        (self.stage / "jniLibs/x86_64").rmdir()
        with self.assertRaisesRegex(apk_check.ApkCheckError, "jniLibs/x86_64"):
            self.run_check(apk)

    def test_staging_escape_is_rejected(self) -> None:
        with self.assertRaisesRegex(apk_check.ApkCheckError, "not canonical|escapes"):
            apk_check.staged_file(self.root, "jniLibs/../../escape.so")


class GradleContractTest(unittest.TestCase):
    def read_contract(self, text: str) -> dict:
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "build.gradle.kts"
            script.write_text(text, encoding="utf-8")
            return apk_check.read_gradle_version_contract(script)

    def test_decimal_text_conversion_chain_is_accepted(self) -> None:
        contract = self.read_contract(GRADLE_SCRIPT)
        self.assertEqual(contract["properties"],
                         ["qfliToolchainVersionName", "qfliToolchainVersionCode"])

    def test_direct_version_property_binding_is_still_accepted(self) -> None:
        contract = self.read_contract(
            'val toolchainVersionName = requiredProperty("qfliToolchainVersionName")\n'
            'val toolchainVersionCode = requiredProperty("qfliToolchainVersionCode")\n'
            'versionCode = toolchainVersionCode\n'
            'versionName = toolchainVersionName\n')
        self.assertIn("qfliToolchainVersionCode", contract["properties"])

    def test_broken_decimal_conversion_chains_are_rejected(self) -> None:
        mutations = (
            ('requiredProperty("qfliToolchainVersionCode")', '"7"'),
            ('requiredProperty("qfliToolchainVersionCode")',
             'requiredProperty("otherVersionCode")'),
            ('= toolchainVersionCodeText.toIntOrNull()', '= otherText.toIntOrNull()'),
            ('.toIntOrNull()', '.toInt()'),
            ('Regex("[1-9][0-9]*")', 'Regex("[0-9]+")'),
            ('it in 1..2100000000', 'it in 0..2100000000'),
            ('} ?: throw GradleException', '} ?: fallbackCode // GradleException'),
        )
        for old, new in mutations:
            with self.subTest(replacement=new):
                changed = GRADLE_SCRIPT.replace(old, new)
                self.assertNotEqual(changed, GRADLE_SCRIPT)
                with self.assertRaisesRegex(apk_check.ApkCheckError,
                                            "does not bind versionCode"):
                    self.read_contract(changed)

    def test_converted_code_must_be_assigned_without_derivation(self) -> None:
        for expression in ("1", "toolchainVersionCode + 1", "toolchainVersionCodeText"):
            with self.subTest(expression=expression):
                text = GRADLE_SCRIPT.replace("versionCode = toolchainVersionCode",
                                             "versionCode = " + expression)
                with self.assertRaisesRegex(apk_check.ApkCheckError,
                                            "does not assign the property versionCode"):
                    self.read_contract(text)

    def test_committed_gradle_root_binds_explicit_version_properties(self) -> None:
        script = ROOT / "android/toolchain-extension/build.gradle.kts"
        contract = apk_check.read_gradle_version_contract(script)
        self.assertIn("qfliToolchainVersionName", contract["properties"])
        self.assertIn("qfliToolchainVersionCode", contract["properties"])

    def test_derived_version_name_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "build.gradle.kts"
            script.write_text('val toolchainVersionName = "1.0.0"\n'
                              'val toolchainVersionCode = "1"\n'
                              'versionCode = toolchainVersionCode\n'
                              'versionName = toolchainVersionName\n', encoding="utf-8")
            with self.assertRaisesRegex(apk_check.ApkCheckError, "qfliToolchainVersionName"):
                apk_check.read_gradle_version_contract(script)

    def test_commented_version_name_property_does_not_satisfy_binding(self) -> None:
        text = GRADLE_SCRIPT.replace(
            'val toolchainVersionName = requiredProperty("qfliToolchainVersionName").also {',
            '// val toolchainVersionName = requiredProperty("qfliToolchainVersionName")\n'
            'val toolchainVersionName = derivedName.also {',
        )
        with self.assertRaisesRegex(apk_check.ApkCheckError, "qfliToolchainVersionName"):
            self.read_contract(text)

    def test_derived_version_code_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "build.gradle.kts"
            script.write_text(
                'val toolchainVersionName = requiredProperty("qfliToolchainVersionName")\n'
                'val toolchainVersionCode = 7\n'
                'versionCode = toolchainVersionCode\n'
                'versionName = toolchainVersionName\n', encoding="utf-8")
            with self.assertRaisesRegex(apk_check.ApkCheckError, "qfliToolchainVersionCode"):
                apk_check.read_gradle_version_contract(script)

    def test_unassigned_gradle_property_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "build.gradle.kts"
            script.write_text(
                'val toolchainVersionName = requiredProperty("qfliToolchainVersionName")\n'
                'val toolchainVersionCode = requiredProperty("qfliToolchainVersionCode")\n'
                'versionCode = 1\n'
                'versionName = toolchainVersionName\n', encoding="utf-8")
            with self.assertRaisesRegex(apk_check.ApkCheckError,
                                        "does not assign the property versionCode"):
                apk_check.read_gradle_version_contract(script)


class CliContractTest(CheckerTestCase):
    def test_relative_arguments_are_rejected(self) -> None:
        status = apk_check.main([
            "--release-root", "release", "--apk", "apk",
            "--stage-root", "stage", "--gradle-file", "build.gradle.kts",
            "--aapt", "aapt",
        ])
        self.assertEqual(status, 1)

    def test_failure_exit_code_and_report_file(self) -> None:
        apk = self.apk()
        report = self.root / "report.json"
        completed = apk_check.subprocess.CompletedProcess(
            [], 0, self.aapt_text.encode("utf-8"), b"")
        with mock.patch.object(apk_check.subprocess, "run", return_value=completed) as run:
            status = apk_check.main([
                "--release-root", str(self.release), "--apk", str(apk),
                "--stage-root", str(self.stage), "--gradle-file", str(self.gradle),
                "--aapt", str(self.aapt), "--report", str(report),
            ])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         [str(self.aapt), "dump", "--values", "resources", str(apk)])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["apk"]["name"],
                         apk.name)

    def test_missing_apk_returns_failure(self) -> None:
        with mock.patch.object(apk_check.subprocess, "run") as run:
            status = apk_check.main([
                "--release-root", str(self.release),
                "--apk", str(self.release / "absent.apk"),
                "--stage-root", str(self.stage), "--gradle-file", str(self.gradle),
                "--aapt", str(self.aapt),
            ])
        run.assert_not_called()
        self.assertEqual(status, 1)


if __name__ == "__main__":
    unittest.main()
