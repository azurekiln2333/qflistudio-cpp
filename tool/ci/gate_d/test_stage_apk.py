"""Hosted original/stage/APK identity and diagnostic manifest regressions."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

import stage_apk as stage
from gate_d_input_package import InputError
from test_gate_d_input_package import (ROOT, SOURCE, FixtureTools, collect_fixture,
                                       make_package, native_bytes, object_bytes)

SPEC = importlib.util.spec_from_file_location("gate_d_binary_xml_fixture", ROOT / "tool/ci/test_android_extension_apk.py")
XML = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(XML)


def manifest(*, package=stage.PACKAGE, test_only=True, extract=True, extra_permission=False):
    strings = ["android", XML.apk_check.ANDROID_NS, "manifest", "package", package,
               "uses-sdk", "minSdkVersion", "targetSdkVersion", "application",
               "extractNativeLibs", "debuggable", "testOnly", "allowBackup",
               "instrumentation", "name", ".GateDInstrumentation", "targetPackage",
               "uses-permission", "android.permission.INTERNET"]
    index = {name: position for position, name in enumerate(strings)}
    ns = index[XML.apk_check.ANDROID_NS]
    def string(name, value, namespace=ns):
        return namespace, index[name], index[value], XML.apk_check.TYPE_STRING, index[value]
    def integer(name, value):
        return ns, index[name], 0xffffffff, XML.apk_check.TYPE_INT_DEC, value
    def boolean(name, value):
        return ns, index[name], 0xffffffff, XML.apk_check.TYPE_INT_BOOLEAN, 0xffffffff if value else 0
    def element(name, attributes):
        return XML._element_start(index[name], attributes) + XML._element_end(index[name])
    body = XML._namespace(XML.NS_START, index["android"], ns)
    body += XML._element_start(index["manifest"], [string("package", package, 0xffffffff)])
    body += element("uses-sdk", [integer("minSdkVersion", 24), integer("targetSdkVersion", 36)])
    body += element("application", [boolean("extractNativeLibs", extract), boolean("debuggable", True),
                                    boolean("testOnly", test_only), boolean("allowBackup", False)])
    body += element("instrumentation", [string("name", ".GateDInstrumentation"), string("targetPackage", package)])
    if extra_permission:
        body += element("uses-permission", [string("name", "android.permission.INTERNET")])
    body += XML._element_end(index["manifest"])
    body += XML._namespace(XML.NS_END, index["android"], ns)
    payload = XML._pool(strings) + XML._resource_map(len(strings)) + body
    return struct.pack("<HHI", 3, 8, 8 + len(payload)) + payload


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs, self.packages = {}, {}
        self.drivers = self.root / "drivers"
        self.drivers.mkdir()
        for abi in stage.ABIS:
            self.packages[abi] = make_package(self.root / (abi + "-package"), abi)
            self.inputs[abi] = self.root / (abi + "-input")
            collect_fixture(self.packages[abi], self.inputs[abi], abi)
            (self.drivers / abi).mkdir()
            for name in stage.DIAGNOSTICS:
                (self.drivers / abi / name).write_bytes(native_bytes(abi))
        self.source, self.producer = stage.identity(SOURCE, "42", 1, "999")
        self.output = self.root / "stage"

    def build_stage(self):
        with mock.patch.object(stage, "implementation_inventory", return_value=[]), \
                mock.patch.object(stage, "LlvmTools", FixtureTools):
            return stage.stage(self.inputs, self.packages, self.drivers, self.output, self.source, self.producer)

    def apk(self, record, *, change=None, extra=None, stored_native=False, omit=None):
        path = self.root / ("fixture-" + str(len(list(self.root.glob("*.apk")))) + ".apk")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for row in record["members"]:
                if row["apkPath"] == omit:
                    continue
                raw = (self.output / row["path"]).read_bytes()
                if row["apkPath"] == change:
                    raw += b"modified"
                compression = zipfile.ZIP_STORED if stored_native and row["apkPath"].startswith("lib/") else zipfile.ZIP_DEFLATED
                archive.writestr(row["apkPath"], raw, compress_type=compression)
            archive.writestr("AndroidManifest.xml", manifest())
            archive.writestr("classes.dex", b"synthetic instrumentation fixture; no runtime claim")
            if extra:
                archive.writestr(extra, b"undeclared")
        return path

    def test_stage_and_apk_keep_original_profiles_zips_and_twelve_files_per_abi(self):
        record = self.build_stage()
        for abi in stage.ABIS:
            files = {path.name for path in (self.output / "jniLibs" / abi).iterdir()}
            self.assertEqual(files, set(stage.NATIVE) | set(stage.LINKS) | set(stage.DIAGNOSTICS))
            self.assertEqual(len(files), 12)
            self.assertEqual((self.output / f"assets/gate-d/input-profiles/{abi}.json").read_bytes(),
                             (self.inputs[abi] / "input-profile.json").read_bytes())
            self.assertEqual((self.output / f"assets/qfli_toolchain/{abi}.zip").read_bytes(),
                             (self.packages[abi] / f"assets/qfli_toolchain/{abi}.zip").read_bytes())
        driver_profile = json.loads((self.output / "assets/gate-d/driver-profile.json").read_bytes())
        self.assertEqual(len(driver_profile["files"]), 6)
        result = stage.verify(self.output, self.apk(record), self.root / "verified.json")
        self.assertFalse(result["productionEligible"])
        self.assertFalse(result["nextUidVerified"])
        self.assertIsNone(result["observedLinkerReads"])
        self.assertEqual(result["arm64Evidence"], "build-static-packaging-only")

    def test_modified_private_crt_bytes_are_rejected(self):
        (self.inputs["x86_64"] / "native-inputs/libqfli_link_crtbegin.so").write_bytes(b"rewrapped")
        with self.assertRaisesRegex(InputError, "identity mismatch"):
            self.build_stage()

    def test_diagnostic_driver_must_be_actual_pie(self):
        (self.drivers / "x86_64/libqfli_gate_d_mapped.so").write_bytes(object_bytes("x86_64"))
        with self.assertRaisesRegex(InputError, "ELF validation"):
            self.build_stage()

    def test_input_profile_wrong_attempt_or_source_rejects(self):
        path = self.inputs["x86_64"] / "input-profile.json"
        profile = json.loads(path.read_bytes())
        profile["producer"]["attempt"] = 2
        path.write_text(json.dumps(profile))
        with self.assertRaisesRegex(InputError, "identity"):
            self.build_stage()

    def test_unexpected_diagnostic_native_file_rejects(self):
        (self.drivers / "x86_64/libextra.so").write_bytes(native_bytes("x86_64"))
        with self.assertRaisesRegex(InputError, "exactly three"):
            self.build_stage()

    def test_apk_changed_missing_extra_and_nonextraction_payload_reject(self):
        record = self.build_stage()
        changed = "lib/x86_64/libqfli_link_crtbegin.so"
        cases = [{"change": changed}, {"omit": changed}, {"extra": "assets/untracked"},
                 {"extra": "lib/x86_64/libextra.so"}, {"stored_native": True}]
        expected = {row["apkPath"]: row for row in record["members"]}
        for options in cases:
            with self.subTest(options=options), self.assertRaises(InputError):
                stage.apk_inventory(self.apk(record, **options), expected)

    def test_original_mutation_after_stage_is_detected(self):
        record = self.build_stage()
        apk = self.apk(record)
        (self.inputs["x86_64"] / "native-inputs/libqfli_link_stub_libm.so").write_bytes(b"changed after copy")
        with self.assertRaisesRegex(InputError, "independent original"):
            stage.verify(self.output, apk, self.root / "verified.json")

    def test_driver_profile_cannot_replace_trace_role(self):
        record = self.build_stage()
        profile_path = self.output / "assets/gate-d/driver-profile.json"
        profile = json.loads(profile_path.read_bytes())
        profile["files"][-1]["role"] = "baseline-driver"
        profile_path.write_text(json.dumps(profile))
        metadata = stage.descriptor(profile_path)
        row = next(row for row in record["members"] if row["path"] == "assets/gate-d/driver-profile.json")
        row.update({key: metadata[key] for key in ("size", "sha256")})
        (self.output / "stage-evidence.json").write_bytes(stage.json_bytes(record))
        with self.assertRaisesRegex(InputError, "driver profile row mismatch"):
            stage.verify(self.output, self.apk(record), self.root / "verified.json")


class ManifestAndLimitsTests(unittest.TestCase):
    def test_binary_manifest_requires_diagnostic_only_identity_and_flags(self):
        self.assertEqual(stage.manifest_identity(manifest())["packageName"], stage.PACKAGE)
        for options in ({"package": "com.azurekiln.qfli.cpp.toolchain"}, {"test_only": False},
                        {"extract": False}, {"extra_permission": True}):
            with self.subTest(options=options), self.assertRaises(InputError):
                stage.manifest_identity(manifest(**options))

    def test_raw_profile_has_512_mib_cap_distinct_from_producer_json(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "profile.json"
            value = {"rawTables": "x" * ((8 << 20) + 1)}
            path.write_text(json.dumps(value))
            parsed, metadata = stage.read_json(path, maximum=stage.MAX_INPUT_PROFILE_BYTES)
            self.assertEqual(parsed, value)
            self.assertGreater(metadata["size"], 8 << 20)
            with self.assertRaises(InputError):
                stage.read_json(path)
            for raw in ('{"x":1,"x":2}', '{"x":NaN}'):
                path.write_text(raw)
                with self.assertRaises(InputError):
                    stage.read_json(path, maximum=stage.MAX_INPUT_PROFILE_BYTES)

    def test_private_runtime_dependencies_and_search_paths_reject(self):
        for profile in ({"needed": ["libqfli_link_stub_libc.so"], "rpath": [], "runpath": []},
                        {"needed": ["libc.so"], "rpath": ["/private"], "runpath": []}):
            with self.assertRaises(InputError):
                stage.dynamic_summary(profile, "fixture")


if __name__ == "__main__":
    unittest.main()
