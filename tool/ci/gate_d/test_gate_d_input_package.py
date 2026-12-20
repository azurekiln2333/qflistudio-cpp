"""Hosted-only package/collector regressions using small original-byte fixtures."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

import collect_inputs as collect
import gate_d_input_package as package
from gate_d_input_formats import elf_identity

SOURCE = "e" * 40
ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("gate_d_existing_elf_fixture",
                                           ROOT / "tool/ci/test_android_extension_staging.py")
FIXTURES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXTURES)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def native_bytes(abi, shared=False):
    raw = bytearray(FIXTURES.ElfFixture.make(abi, interpreter=None if shared else "/system/bin/linker64",
                                           entry=0 if shared else 0x100, pie_flag=not shared))
    raw[6] = 1
    return bytes(raw)


def object_bytes(abi):
    raw = bytearray(64)
    raw[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQQIHHHHHH", raw, 16, 1, collect.ABI_INFO[abi]["machine"],
                     1, 0, 0, 0, 0, 64, 0, 0, 0, 0, 0)
    return bytes(raw)


def rewrite_inventory(root, abi):
    name = f"SHA256SUMS-{abi}"
    rows = [f"{digest(path.read_bytes())}  {path.relative_to(root).as_posix()}\n"
            for path in sorted(root.rglob("*")) if path.is_file() and path.name != name]
    (root / name).write_text("".join(rows), encoding="utf-8")


def make_package(root, abi, *, source=SOURCE, run="42", attempt=1):
    root.mkdir()
    native = root / "jniLibs" / abi
    native.mkdir(parents=True)
    binaries = {}
    for name, role in collect.NATIVE_FILES:
        raw = native_bytes(abi, role == "shared")
        (native / name).write_bytes(raw)
        binaries[name] = {"sha256": digest(raw)}
    triple = collect.ABI_INFO[abi]["triple"]
    toolchain = {"architecture": abi, "targetTriple": triple, "apiLevel": 21,
                 "llvmVersion": collect.LLVM_VERSION, "ndkVersion": collect.NDK_VERSION,
                 "sysroot": "sysroot", "resourceDirectory": "lib/clang/15.0.7",
                 "binaryMetadata": binaries}
    raw_manifest = json.dumps(toolchain).encode()
    resources = root / "assets/qfli_toolchain"
    resources.mkdir(parents=True)
    resource = resources / f"{abi}.zip"
    with zipfile.ZipFile(resource, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("toolchain.json", raw_manifest)
        for name, (_, _, kind) in collect.LINK_SOURCES.items():
            archive.writestr(f"sysroot/usr/lib/{triple}/21/{name}",
                             object_bytes(abi) if kind == "elf-rel" else native_bytes(abi, True))
        for prefix in ("21/", ""):
            archive.writestr(f"sysroot/usr/lib/{triple}/{prefix}libc++.so", b"INPUT(-lc++_shared)\n")
        archive.writestr(f"sysroot/usr/lib/{triple}/libc++_shared.so", native_bytes(abi, True))
        archive.writestr("sysroot/usr/include/stdio.h", b"/* complete original header */\n")
    resource.with_suffix(".zip.sha256").write_text(f"{digest(resource.read_bytes())}  {abi}.zip\n")
    manifests = root / "manifests"
    manifests.mkdir()
    (manifests / f"{abi}.json").write_bytes(raw_manifest)
    build = {"platform": "android", "architecture": abi, "sourceCommit": source,
             "sourceDirty": False, "runId": run, "runAttempt": str(attempt),
             "packagerSha256": digest((ROOT / "native/toolchain/package-ci-artifact.py").read_bytes())}
    (manifests / f"build-{abi}.json").write_text(json.dumps(build))
    rewrite_inventory(root, abi)
    return root


class FixtureTools:
    description = {"ndkVersion": collect.NDK_VERSION, "fixtureOnly": True}

    def elf(self, path, abi):
        header = elf_identity(path, abi)
        return {"kind": "elf", "header": header,
                "needed": [] if header["eType"] == 1 else ["libc.so"],
                "rpath": [], "runpath": [], "soname": None,
                "tables": {"llvmReadelf": "complete fixture tables"}}


def collect_fixture(root, output, abi):
    args = argparse.Namespace(package_root=root, abi=abi, source_sha=SOURCE, producer_run="42",
                              producer_attempt=1, producer_job="101" if abi == "arm64-v8a" else "102",
                              output_dir=output)
    with mock.patch.object(collect, "LlvmTools", FixtureTools):
        result = collect.collect(args)
    (output / "input-profile.json").write_text(json.dumps(result))
    return result


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_both_abi_collection_preserves_originals_and_complete_profile(self):
        for abi in collect.ABI_INFO:
            with self.subTest(abi=abi):
                root = make_package(self.root / abi, abi)
                before = package.inspect_package(root, abi)
                profile = collect_fixture(root, self.root / (abi + "-profile"), abi)
                self.assertEqual(package.inspect_package(root, abi), before)
                self.assertEqual(profile["source"]["sha"], SOURCE)
                self.assertEqual(len(profile["nativeFiles"]), 4)
                self.assertEqual(len(profile["linkInputs"]), 5)
                self.assertIsNone(profile["observedLinkerReads"])
                for row in profile["linkInputs"]:
                    self.assertEqual(digest((self.root / (abi + "-profile") / row["outputPath"]).read_bytes()), row["sha256"])
                    self.assertEqual(row["profile"]["tables"]["llvmReadelf"], "complete fixture tables")

    def test_package_missing_or_extra_or_changed_member_rejects(self):
        for mutation in ("missing", "extra", "changed"):
            with self.subTest(mutation=mutation):
                root = make_package(self.root / mutation, "x86_64")
                target = root / "jniLibs/x86_64/libqfli_clang.so"
                if mutation == "missing":
                    target.unlink()
                elif mutation == "extra":
                    (root / "extra").write_bytes(b"extra")
                else:
                    target.write_bytes(b"modified")
                with self.assertRaises(package.InputError):
                    package.inspect_package(root, "x86_64")

    def test_package_symlinks_and_hardlinks_reject(self):
        for mode in ("symlink", "hardlink"):
            root = make_package(self.root / mode, "x86_64")
            source = root / "jniLibs/x86_64/libqfli_clang.so"
            target = root / "linked"
            if mode == "symlink":
                target.symlink_to(source)
            else:
                os.link(source, target)
            with self.subTest(mode=mode), self.assertRaises(package.InputError):
                package.inspect_package(root, "x86_64")

    def test_source_and_attempt_mismatch_reject(self):
        for field, value in (("sourceCommit", "a" * 40), ("runAttempt", "2"), ("sourceDirty", True)):
            with self.subTest(field=field):
                root = make_package(self.root / field, "x86_64")
                path = root / "manifests/build-x86_64.json"
                manifest = json.loads(path.read_text())
                manifest[field] = value
                path.write_text(json.dumps(manifest))
                rewrite_inventory(root, "x86_64")
                with self.assertRaises(package.InputError):
                    collect_fixture(root, self.root / (field + "-out"), "x86_64")

    def test_checksum_duplicates_and_incomplete_lines_reject(self):
        line = "a" * 64 + "  file\n"
        for raw in (line + line, line[:-1], "A" * 64 + "  file\n", "a" * 64 + "  ../file\n"):
            with self.subTest(raw=raw), self.assertRaises(package.InputError):
                package.checksum_inventory(raw.encode())

    def test_strict_json_rejects_duplicates_nonfinite_and_wrong_root(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'[]', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(package.InputError):
                package.strict_json(raw, "fixture")

    def test_zip_paths_duplicates_links_and_ancestor_collisions_reject(self):
        cases = [["../escape"], ["/absolute"], ["a\\b"], ["a", "a"], ["a", "a/b"], ["a/../b"]]
        for names in cases:
            raw = io.BytesIO()
            with zipfile.ZipFile(raw, "w") as writer:
                for name in names:
                    writer.writestr(name, b"content")
            with self.subTest(names=names), zipfile.ZipFile(raw) as archive, self.assertRaises(package.InputError):
                package.zip_members(archive)
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as writer:
            entry = zipfile.ZipInfo("link")
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            writer.writestr(entry, b"target")
        with zipfile.ZipFile(raw) as archive, self.assertRaises(package.InputError):
            package.zip_members(archive)

    def test_zip_declared_and_total_caps_reject(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as writer:
            writer.writestr("first", b"a" * 8)
            writer.writestr("second", b"b" * 8)
        with zipfile.ZipFile(raw) as archive:
            with self.assertRaises(package.InputError):
                package.zip_members(archive, maximum=7)
            with mock.patch.object(package, "MAX_TOTAL_BYTES", 15), self.assertRaises(package.InputError):
                package.zip_members(archive)

    def test_thin_archive_is_routed_to_rejection_not_generic_data(self):
        self.assertEqual(collect.classify(b"!<thin>\n"), "ar")


if __name__ == "__main__":
    unittest.main()
