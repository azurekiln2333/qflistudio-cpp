"""Focused tests for the Android extension input staging primitives."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "native/toolchain/stage-android-extension.py"
SPEC = importlib.util.spec_from_file_location("stage_android_extension", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
stage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stage)


class ElfFixture:
    @staticmethod
    def make(
        abi: str = "arm64-v8a",
        *,
        kind: str = "pie",
        interpreter: str | None = "/system/bin/linker64",
        entry: int = 0x100,
        aligned: bool = True,
        pie_flag: bool = True,
        needed: str = "libc.so",
    ) -> bytes:
        machine = stage.MACHINES[abi]
        page = stage.PAGE_SIZE
        size = 0x1000
        data = bytearray(size)
        data[:4] = stage.ELF_MAGIC
        data[4:6] = b"\x02\x01"
        program_offset = 64
        program_count = 3 if interpreter is not None else 2
        dynamic_offset = 0x800
        string_offset = 0x900
        needed_offset = 1
        strings = (b"\x00" + needed.encode("ascii") + b"\x00")
        data[string_offset:string_offset + len(strings)] = strings
        phdrs = []
        load_align = page if aligned else 0x1000
        phdrs.append((stage.PT_LOAD, stage.PF_X, 0, 0, 0, size, size,
                      load_align))
        phdrs.append((stage.PT_DYNAMIC, 0, dynamic_offset, dynamic_offset, 0,
                      6 * 16, 6 * 16, 8))
        if interpreter is not None:
            interpreter_bytes = interpreter.encode("ascii") + b"\x00"
            interpreter_offset = 0x700
            data[interpreter_offset:interpreter_offset + len(interpreter_bytes)] = interpreter_bytes
            phdrs.append((stage.PT_INTERP, 0, interpreter_offset, interpreter_offset,
                          0, len(interpreter_bytes), len(interpreter_bytes), 1))
        for index, values in enumerate(phdrs):
            struct.pack_into("<IIQQQQQQ", data, program_offset + index * 56, *values)
        flags_1 = stage.DF_1_PIE if pie_flag else 0
        dynamic = [
            (stage.DT_NEEDED, needed_offset),
            (stage.DT_STRTAB, string_offset),
            (stage.DT_STRSZ, len(strings)),
            (stage.DT_FLAGS_1, flags_1),
            (stage.DT_NULL, 0),
            (stage.DT_NULL, 0),
        ]
        for index, values in enumerate(dynamic):
            struct.pack_into("<qQ", data, dynamic_offset + index * 16, *values)
        header = (
            3, machine, 1, entry, program_offset, 0, 0, 64, 56,
            program_count, 0, 0, 0,
        )
        struct.pack_into("<HHIQQQIHHHHHH", data, 16, *header)
        return bytes(data)


class ElfInspectionTest(unittest.TestCase):
    def test_pie_requires_real_android_loader_entry_and_pie_flag(self):
        record = stage.inspect_elf(
            ElfFixture.make(), "arm64-v8a", "pie", name="driver")
        self.assertEqual(record["kind"], "pie")
        self.assertEqual(record["interpreter"], stage.ANDROID_INTERPRETER)
        self.assertTrue(record["pie"])
        self.assertEqual(record["entry"], 0x100)
        self.assertEqual(record["neededLibraries"], ["libc.so"])

    def test_shared_object_has_no_interpreter_or_pie_flag(self):
        data = ElfFixture.make(
            abi="x86_64", kind="shared", interpreter=None, pie_flag=False)
        record = stage.inspect_elf(data, "x86_64", "shared", name="runtime")
        self.assertIsNone(record["interpreter"])
        self.assertFalse(record["pie"])
        self.assertEqual(record["abi"], "x86_64")

    def test_wrong_machine_is_rejected(self):
        with self.assertRaisesRegex(stage.StageError, "machine"):
            stage.inspect_elf(ElfFixture.make(), "x86_64", "pie")

    def test_wrong_interpreter_is_rejected(self):
        with self.assertRaisesRegex(stage.StageError, "interpreter"):
            stage.inspect_elf(
                ElfFixture.make(interpreter="/lib/ld-musl-aarch64.so.1"),
                "arm64-v8a", "pie")

    def test_alignment_is_required_for_every_load(self):
        with self.assertRaisesRegex(stage.StageError, "aligned"):
            stage.inspect_elf(ElfFixture.make(aligned=False), "arm64-v8a", "pie")

    def test_entry_must_be_inside_executable_load(self):
        with self.assertRaisesRegex(stage.StageError, "entry"):
            stage.inspect_elf(
                ElfFixture.make(entry=0x2000), "arm64-v8a", "pie")

    def test_pie_flag_is_required(self):
        with self.assertRaisesRegex(stage.StageError, "DF_1_PIE"):
            stage.inspect_elf(
                ElfFixture.make(pie_flag=False), "arm64-v8a", "pie")

    def test_shared_object_cannot_have_interpreter(self):
        with self.assertRaisesRegex(stage.StageError, "PT_INTERP"):
            stage.inspect_elf(
                ElfFixture.make(kind="shared", pie_flag=False),
                "arm64-v8a", "shared")

    def test_unexpected_dependency_is_rejected(self):
        with self.assertRaisesRegex(stage.StageError, "DT_NEEDED"):
            stage.inspect_elf(
                ElfFixture.make(needed="libuntrusted.so"),
                "arm64-v8a", "pie")


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source_sha = "a" * 40
        self.digest = "b" * 64

    def _record(self, abi: str, artifact_id: str, source_name: str,
                data: bytes, *, run_id: int = 10, run_attempt: int = 1):
        root = self.root / artifact_id
        root.mkdir()
        (root / source_name).write_bytes(data)
        return {
            "abi": abi,
            "artifact": {"id": artifact_id, "digest": self.digest},
            "sourceSha": self.source_sha,
            "runId": run_id,
            "runAttempt": run_attempt,
            "sourceRoot": str(root),
            "members": [{
                "source": source_name,
                "memberPath": f"native/{abi}/{source_name}",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "kind": "shared",
                "role": "runtime",
            }],
        }

    def _driver(self, abi: str, *, run_id: int = 10):
        data = ElfFixture.make(abi=abi)
        root = self.root / f"driver-{abi}"
        root.mkdir()
        (root / "libqfli_toolchain.so").write_bytes(data)
        return {
            "abi": abi,
            "artifact": {"id": "201" if abi == "arm64-v8a" else "202", "digest": self.digest},
            "sourceSha": self.source_sha,
            "runId": run_id,
            "runAttempt": 1,
            "sourceRoot": str(root),
            "members": [{
                "source": "libqfli_toolchain.so",
                "memberPath": f"driver/{abi}/libqfli_toolchain.so",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "kind": "pie",
                "role": "driver",
            }],
        }

    def test_inventory_requires_both_abis_and_same_run(self):
        arm = self._record("arm64-v8a", "101", "libc++_shared.so", b"arm")
        x64 = self._record("x86_64", "102", "libc++_shared.so", b"x64")
        drivers = [self._driver("arm64-v8a"), self._driver("x86_64")]
        inventory = stage.build_android_extension_input_inventory(
            [arm, x64], drivers, self.source_sha)
        self.assertEqual(set(inventory["abis"]), set(stage.ABIS))
        self.assertEqual(set(inventory["drivers"]), set(stage.ABIS))
        x64["runAttempt"] = 2
        with self.assertRaisesRegex(stage.StageError, "runAttempt"):
            stage.build_android_extension_input_inventory(
                [arm, x64], drivers, self.source_sha)

    def test_duplicate_and_missing_abi_records_are_rejected(self):
        arm = self._record("arm64-v8a", "101", "libc++_shared.so", b"arm")
        with self.assertRaisesRegex(stage.StageError, "exactly two ABI"):
            stage.build_android_extension_input_inventory(
                [arm, dict(arm)], [self._driver("arm64-v8a"), self._driver("x86_64")],
                self.source_sha)

    def test_hash_mismatch_is_caught_when_copying_native_bytes(self):
        with self.assertRaisesRegex(stage.StageError, "SHA-256"):
            stage._copy_checked(
                b"native", self.root / "out/lib.so", "c" * 64, 6, "native")

    def test_artifact_id_and_aliases_are_unambiguous(self):
        for artifact_id in (True, False, 0, -1, "", "01", "arbitrary"):
            with self.subTest(artifact_id=artifact_id), self.assertRaises(stage.StageError):
                stage._artifact_identity(
                    {"artifact": {"id": artifact_id, "digest": self.digest}}, "input")
        with self.assertRaisesRegex(stage.StageError, "conflicting"):
            stage._artifact_identity({
                "artifact": {"id": "123", "digest": self.digest},
                "artifactId": "124",
            }, "input")

    def test_one_immutable_member_cannot_claim_two_different_hashes(self):
        arm = self._record("arm64-v8a", "101", "libc++_shared.so", b"arm")
        x64 = self._record("x86_64", "102", "libc++_shared.so", b"x64")
        drivers = [self._driver("arm64-v8a"), self._driver("x86_64")]
        for driver in drivers:
            driver["artifact"]["id"] = "300"
            driver["members"][0]["memberPath"] = "libqfli_toolchain.so"
        with self.assertRaisesRegex(stage.StageError, "immutable artifact member"):
            stage.build_android_extension_input_inventory([arm, x64], drivers, self.source_sha)


class AssetCollisionTest(unittest.TestCase):
    def test_abi_exclusive_same_path_is_allowed(self):
        result = stage.validate_asset_destinations(
            [],
            {
                "arm64-v8a": [{"path": "data/sdk/runtime", "abi": "arm64-v8a"}],
                "x86_64": [{"path": "data/sdk/runtime", "abi": "x86_64"}],
            },
        )
        self.assertIn("data/sdk/runtime", result["arm64-v8a"])
        self.assertIn("data/sdk/runtime", result["x86_64"])

    def test_common_collision_is_rejected_for_each_materialization(self):
        with self.assertRaisesRegex(stage.StageError, "collision"):
            stage.validate_asset_destinations(
                [{"path": "data/sdk/runtime", "abi": "common"}],
                {"arm64-v8a": [{"path": "data/sdk/runtime", "abi": "arm64-v8a"}]},
            )

    def test_file_link_and_prefix_collisions_share_one_namespace(self):
        with self.assertRaisesRegex(stage.StageError, "collision"):
            stage.validate_asset_destinations(
                [{"path": "data/sdk", "kind": "file", "abi": "common"}],
                {"arm64-v8a": [{"path": "data/sdk/link", "kind": "link", "abi": "arm64-v8a"}]},
            )

    def test_noncanonical_path_is_rejected(self):
        with self.assertRaisesRegex(stage.StageError, "parent"):
            stage.validate_asset_destinations(
                [{"path": "data/../escape", "abi": "common"}], {},
            )


class StagingOutputTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.capabilities = self.root / "capabilities.json"
        capability_document = {
            "schema": 1, "protocol": "qfli-toolchain/1", "revision": 1,
            "language": "cpp", "languages": ["c", "cpp"],
            "platforms": {
                platform: {"actions": [], "commands": {}, "delivery": "none",
                           "presentation": presentation, "nestedPath": False}
                for platform, presentation in (("android", "caller"), ("ohos", "receiver"))
            },
        }
        self.capabilities.write_text(json.dumps(capability_document), encoding="utf-8")
        source_sha = "a" * 40
        digest = "b" * 64
        abi_records = []
        driver_records = []
        for index, abi in enumerate(stage.ABIS):
            abi_root = self.root / f"abi-{abi}"
            abi_root.mkdir()
            runtime = ElfFixture.make(abi=abi, kind="shared", interpreter=None, pie_flag=False)
            (abi_root / "libc++_shared.so").write_bytes(runtime)
            abi_records.append({
                "abi": abi, "artifact": {"id": str(100 + index), "digest": digest},
                "sourceSha": source_sha, "runId": 10, "runAttempt": 1,
                "sourceRoot": str(abi_root),
                "members": [{
                    "source": "libc++_shared.so",
                    "memberPath": f"native/{abi}/libc++_shared.so",
                    "size": len(runtime), "sha256": hashlib.sha256(runtime).hexdigest(),
                    "kind": "shared", "role": "runtime",
                }],
            })
            driver_root = self.root / f"driver-{abi}"
            driver_root.mkdir()
            driver = ElfFixture.make(abi=abi, needed="libc++_shared.so")
            (driver_root / "libqfli_toolchain.so").write_bytes(driver)
            driver_records.append({
                "abi": abi, "artifact": {"id": str(200 + index), "digest": digest},
                "sourceSha": source_sha, "runId": 10, "runAttempt": 1,
                "sourceRoot": str(driver_root),
                "members": [{
                    "source": "libqfli_toolchain.so",
                    "memberPath": f"driver/{abi}/libqfli_toolchain.so",
                    "size": len(driver), "sha256": hashlib.sha256(driver).hexdigest(),
                    "kind": "pie", "role": "driver",
                }],
            })
        self.inventory = stage.build_android_extension_input_inventory(
            abi_records, driver_records, source_sha)
        self.inventory.update({
            "capabilitiesPath": str(self.capabilities),
            "metadata": {
                "protocol": "qfli-toolchain/1", "language": "cpp",
                "version": "1.0.0", "actions": "[]", "commands": "{}",
                "assets_version": "1", "manifest": "qfli-toolchain/manifest.json",
            },
            "manifest": {
                "schema": 1, "platform": "android",
                "packageName": "com.azurekiln.qfli.cpp.toolchain",
                "languages": ["c", "cpp"], "toolchainVersion": "1.0.0",
                "capabilities": capability_document, "actions": [], "commands": {},
                "driver": {"file": "libqfli_toolchain.so", "kind": "pie"},
                "assets": {"version": "1", "archives": [], "files": [], "links": []},
            },
        })
        self.output = self.root / "generated-input"
        self.provenance = self.root / "provenance"

    def asset(self, name, abi, data, *, logical="sdk/include/value.h"):
        (self.root / name).write_bytes(data)
        return {
            "abi": abi, "path": logical, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": {"kind": "file", "root": str(self.root), "path": name},
            "manifestSource": {"assetPath": f"qfli-toolchain/data/{abi}/{name}"},
            "sourceSha": "a" * 40, "runId": 10, "runAttempt": 1,
            "sourceArtifact": {"id": "300", "digest": "b" * 64},
        }

    def perform_stage(self):
        return stage.stage_android_extension(self.inventory, self.output, self.provenance)

    def manifest(self):
        return json.loads((self.output / "assets/qfli-toolchain/manifest.json").read_text())

    def test_stage_writes_only_the_gradle_input_root_shape(self):
        self.perform_stage()
        self.assertEqual(
            sorted(path.relative_to(self.output).as_posix()
                   for path in self.output.rglob("*") if path.is_file()),
            [
                "assets/qfli-toolchain/capabilities.json",
                "assets/qfli-toolchain/manifest.json",
                "jniLibs/arm64-v8a/libc++_shared.so",
                "jniLibs/arm64-v8a/libqfli_toolchain.so",
                "jniLibs/x86_64/libc++_shared.so",
                "jniLibs/x86_64/libqfli_toolchain.so",
                "res/values/qfli_toolchain_metadata.xml",
            ],
        )
        xml = (self.output / "res/values/qfli_toolchain_metadata.xml").read_text(encoding="utf-8")
        for name in ("protocol", "language", "version", "actions", "commands",
                     "assets_version", "manifest"):
            self.assertIn(f'name="qfli_toolchain_{name}"', xml)
        self.assertTrue((self.provenance / "input-inventory.json").is_file())
        self.assertTrue((self.provenance / "SHA256SUMS").is_file())

    def test_same_logical_path_preserves_distinct_abi_bytes(self):
        rows = [self.asset("arm.h", "arm64-v8a", b"arm header"),
                self.asset("x64.h", "x86_64", b"x64 header")]
        self.inventory["assets"] = rows
        self.perform_stage()
        files = self.manifest()["assets"]["files"]
        self.assertEqual([item["path"] for item in files], ["sdk/include/value.h"] * 2)
        self.assertEqual(len({item["source"]["assetPath"] for item in files}), 2)
        for row in rows:
            asset_path = row["manifestSource"]["assetPath"]
            self.assertEqual((self.output / "assets" / asset_path).read_bytes(),
                             (self.root / row["source"]["path"]).read_bytes())

    def test_local_provenance_is_never_a_wire_source(self):
        row = self.asset("header.h", "common", b"header")
        del row["manifestSource"]
        self.inventory["commonAssets"] = [row]
        with self.assertRaisesRegex(stage.StageError, "explicit manifestSource"):
            self.perform_stage()

    def test_wire_source_rejects_extra_fields(self):
        row = self.asset("header.h", "common", b"header")
        row["manifestSource"]["root"] = str(self.root)
        self.inventory["commonAssets"] = [row]
        with self.assertRaisesRegex(stage.StageError, "only assetPath"):
            self.perform_stage()

    def test_overlapping_output_directories_fail_before_writes(self):
        for suffix, stage_path, provenance_path in (
            ("same", self.root / "same", self.root / "same"),
            ("inside", self.root / "stage", self.root / "stage/provenance"),
            ("outside", self.root / "provenance/stage", self.root / "provenance"),
        ):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(stage.StageError, "disjoint"):
                stage.stage_android_extension(self.inventory, stage_path, provenance_path)
            self.assertFalse(stage_path.exists())
            self.assertFalse(provenance_path.exists())

    def test_missing_same_abi_runtime_dependency_fails(self):
        self.inventory["abis"]["x86_64"]["members"] = []
        with self.assertRaisesRegex(stage.StageError, "lacks shared dependency"):
            self.perform_stage()

    def test_stale_template_links_do_not_survive(self):
        self.inventory["manifest"]["assets"]["links"] = [
            {"path": "stale", "nativeFile": "missing.so", "abi": "x86_64"},
        ]
        self.perform_stage()
        self.assertEqual(self.manifest()["assets"]["links"], [])

    def test_archive_entry_keeps_closed_wire_source_and_member_bytes(self):
        import zipfile
        archive_path = self.root / "headers.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("include/value.h", b"archive header")
        archive_bytes = archive_path.read_bytes()
        common_identity = {
            "sourceSha": "a" * 40, "runId": 10, "runAttempt": 1,
            "sourceArtifact": {"id": "300", "digest": "b" * 64},
        }
        archive_source = {"kind": "archive", "root": str(self.root), "path": "headers.zip"}
        self.inventory["archives"] = [{
            **common_identity, "id": "headers", "abi": "common",
            "assetPath": "qfli-toolchain/data/headers.zip",
            "size": len(archive_bytes), "sha256": hashlib.sha256(archive_bytes).hexdigest(),
            "source": archive_source,
        }]
        self.inventory["commonAssets"] = [{
            **common_identity, "abi": "common", "path": "sdk/include/value.h",
            "size": 14, "sha256": hashlib.sha256(b"archive header").hexdigest(),
            "source": {**archive_source, "entry": "include/value.h"},
            "manifestSource": {"archive": "headers", "entry": "include/value.h"},
        }]
        self.perform_stage()
        manifest = self.manifest()
        self.assertEqual(manifest["assets"]["files"][0]["source"],
                         {"archive": "headers", "entry": "include/value.h"})
        self.assertEqual((self.output / "assets/qfli-toolchain/data/headers.zip").read_bytes(),
                         archive_bytes)
        self.assertFalse((self.output / "assets/qfli-toolchain/sdk/include/value.h").exists())

    def test_android_json_resource_escaping_is_not_xml_only(self):
        from xml.etree import ElementTree
        metadata = dict(self.inventory["metadata"])
        metadata["actions"] = '["compile","run"]'
        metadata["commands"] = '{"cpp":"libquote\\\\name.so"}'
        root = ElementTree.fromstring(stage._metadata_xml(metadata))
        strings = {node.attrib["name"]: node.text for node in root}
        # These are Android resource source spellings, not a substitute for
        # the hosted AAPT compiled-resource equality gate.
        self.assertEqual(strings["qfli_toolchain_actions"], r'"[\"compile\",\"run\"]"')
        self.assertEqual(strings["qfli_toolchain_commands"],
                         r'"{\"cpp\":\"libquote\\\\name.so\"}"')


class DataElfBoundaryTest(unittest.TestCase):
    def _zip_info(self, name: str, size: int):
        info = stage.zipfile.ZipInfo(name)
        info.file_size = size
        return info

    def _assert_archive_preflight_rejects(
        self,
        infos,
        *,
        row_size: int,
        entry: str,
        message: str,
        max_bytes: int = 8,
        max_files: int = 100,
    ):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "source.zip"
            archive_path.write_bytes(b"z")
            fake_archive = mock.MagicMock()
            fake_archive.__enter__.return_value = fake_archive
            fake_archive.infolist.return_value = infos
            row = {
                "size": row_size,
                "source": {"kind": "archive", "root": str(root),
                           "path": archive_path.name, "entry": entry},
            }
            with mock.patch.object(stage, "MAX_ASSET_BYTES", max_bytes), \
                    mock.patch.object(stage, "MAX_ASSET_FILES", max_files), \
                    mock.patch.object(stage.zipfile, "ZipFile", return_value=fake_archive):
                with self.assertRaisesRegex(stage.StageError, message):
                    stage._read_asset_source(row, "hostile")
            fake_archive.open.assert_not_called()

    def test_declared_member_over_asset_limit_is_rejected_before_read(self):
        self._assert_archive_preflight_rejects(
            [self._zip_info("selected.bin", 9)], row_size=8,
            entry="selected.bin", message="declared archive expansion exceeds the data limit",
        )

    def test_selected_member_over_row_size_is_rejected_before_read(self):
        self._assert_archive_preflight_rejects(
            [self._zip_info("selected.bin", 5)], row_size=4,
            entry="selected.bin",
            message="declared archive member exceeds its expected asset size",
        )

    def test_aggregate_member_size_is_rejected_before_read(self):
        self._assert_archive_preflight_rejects(
            [self._zip_info("selected.bin", 5), self._zip_info("other.bin", 4)],
            row_size=5, entry="selected.bin",
            message="declared archive expansion exceeds the data limit",
        )

    def test_archive_entry_count_is_rejected_before_read(self):
        self._assert_archive_preflight_rejects(
            [self._zip_info("one", 0), self._zip_info("two", 0),
             self._zip_info("three", 0)],
            row_size=0, entry="one", message="archive entry count exceeds the asset file limit",
            max_files=2,
        )

    def test_actual_member_expansion_reads_only_one_byte_past_declared_size(self):
        class ExpandingStream:
            def __init__(self):
                self.payload = b"x" * 100
                self.offset = 0
                self.requests = []
                self.bytes_read = 0

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def read(self, size=-1):
                self.requests.append(size)
                end = min(self.offset + size, len(self.payload))
                chunk = self.payload[self.offset:end]
                self.offset = end
                self.bytes_read += len(chunk)
                return chunk

        stream = ExpandingStream()
        archive = mock.MagicMock()
        archive.open.return_value = stream
        info = self._zip_info("selected.bin", 4)
        with mock.patch.object(stage, "MAX_ASSET_BYTES", 8), \
                mock.patch.object(stage, "ZIP_READ_CHUNK_BYTES", 3):
            with self.assertRaisesRegex(
                    stage.StageError, "actual archive expansion exceeds its declared size"):
                stage._read_zip_member_bounded(
                    archive, info, 8, "hostile member", retain=False)
        self.assertEqual(stream.requests, [3, 2])
        self.assertEqual(stream.bytes_read, 5)

    def test_archive_with_elf_member_is_rejected_as_asset_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "sysroot.zip"
            import zipfile
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("usr/include/stdio.h", b"header")
                output.writestr("usr/lib/libstub.so", ElfFixture.make())
            row = {
                "path": "data/sysroot.zip",
                "abi": "common",
                "size": archive.stat().st_size,
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "source": {"kind": "archive", "root": str(root), "path": "sysroot.zip",
                            "entry": "usr/include/stdio.h"},
            }
            # The entire archive is inspected before a selected member is copied.
            with self.assertRaisesRegex(stage.StageError, "ELF data payload"):
                stage._read_asset_source(row, "sysroot")


if __name__ == "__main__":
    unittest.main()
