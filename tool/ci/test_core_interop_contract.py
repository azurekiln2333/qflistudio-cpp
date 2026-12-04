"""Hosted-only source tests for the narrow Core consumer contract gate.

Synthetic receiver bytes below test the verifier's rejection paths only. The
workflow separately runs Core's real --sync/--check and Dart producer, and
compiles the actual synced ETS plus CPP adapter with the selected ArkTS SDK.
"""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import check_core_interop_contract as gate


def setUpModule():
    gate.require_hosted(os.environ)


class HostedGuardTest(unittest.TestCase):
    def test_requires_both_real_hosted_values(self):
        gate.require_hosted({"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"})
        for environment in ({}, {"GITHUB_ACTIONS": "true"},
                            {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "self-hosted"},
                            {"GITHUB_ACTIONS": "TRUE", "RUNNER_ENVIRONMENT": "github-hosted"}):
            with self.subTest(environment=environment), self.assertRaises(gate.ContractError):
                gate.require_hosted(environment)

    def test_cli_refuses_before_reading_or_writing(self):
        with mock.patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "self-hosted"}), \
                mock.patch.object(gate, "verify_core") as verify:
            self.assertEqual(gate.main(["source-check"]), 1)
            verify.assert_not_called()

    def test_exact_implementation_pin_not_receipt(self):
        self.assertEqual(gate.CORE_REVISION, "97cad7ed134f6f9f3f1dae00a1a4a51586b4a524")
        self.assertEqual(gate.RECEIVER_MANIFEST_SHA256,
                         "075d71ab737c731414a804c094583484210efeb0ddd045df2e9f045a68c497de")

    def test_rejects_wrong_core_head_and_dirty_producer(self):
        with mock.patch.dict(os.environ, {"CORE_REVISION": gate.CORE_REVISION}):
            with mock.patch.object(gate, "_git", return_value=b"0" * 40 + b"\n"), \
                    self.assertRaisesRegex(gate.ContractError, "Core HEAD"):
                gate.verify_core(Path("synthetic-core"))
            with mock.patch.object(gate, "_git", side_effect=[gate.CORE_REVISION.encode(), b"diff"]), \
                    self.assertRaisesRegex(gate.ContractError, "differ"):
                gate.verify_core(Path("synthetic-core"))
            with mock.patch.object(gate, "_git", side_effect=[gate.CORE_REVISION.encode(), b"", b"unexpected"]), \
                    self.assertRaisesRegex(gate.ContractError, "untracked"):
                gate.verify_core(Path("synthetic-core"))


class TemporaryOutputTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"])
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.runner_temp = self.root / "runner-temp"
        self.runner_temp.mkdir()
        # Keep the synthetic checkout inside RUNNER_TEMP to exercise its
        # exclusion independently of the outer temporary-directory boundary.
        self.checkout = self.runner_temp / "qflistudio-cpp"
        self.checkout.mkdir()
        environment = mock.patch.dict(os.environ, {"RUNNER_TEMP": str(self.runner_temp)})
        environment.start()
        self.addCleanup(environment.stop)
        project = mock.patch.object(gate, "PROJECT", self.checkout)
        project.start()
        self.addCleanup(project.stop)

    def test_creates_fresh_child_and_missing_parents(self):
        output = self.runner_temp / "evidence" / "source-check"
        self.assertFalse(output.exists())
        self.assertEqual(gate._temporary_output(output), output)
        self.assertTrue(output.is_dir())
        self.assertEqual(list(output.iterdir()), [])

    def test_rejects_runner_temp_itself(self):
        with self.assertRaisesRegex(gate.ContractError, "below RUNNER_TEMP"):
            gate._temporary_output(self.runner_temp)
        self.assertTrue(self.runner_temp.is_dir())
        self.assertEqual(list(self.runner_temp.iterdir()), [self.checkout])

    def test_rejects_path_outside_runner_temp(self):
        output = self.root / "outside-evidence"
        with self.assertRaisesRegex(gate.ContractError, "below RUNNER_TEMP"):
            gate._temporary_output(output)
        self.assertFalse(output.exists())

    def test_rejects_checkout_root_inside_runner_temp(self):
        with self.assertRaisesRegex(gate.ContractError, "application checkout"):
            gate._temporary_output(self.checkout)
        self.assertTrue(self.checkout.is_dir())
        self.assertEqual(list(self.checkout.iterdir()), [])

    def test_rejects_fresh_checkout_child_inside_runner_temp(self):
        output = self.checkout / "generated" / "evidence"
        with self.assertRaisesRegex(gate.ContractError, "application checkout"):
            gate._temporary_output(output)
        self.assertFalse((self.checkout / "generated").exists())

    def test_rejects_existing_directory_and_file_without_changing_bytes(self):
        directory = self.runner_temp / "existing-directory"
        directory.mkdir()
        sentinel = directory / "sentinel.txt"
        sentinel.write_bytes(b"keep existing directory contents\n")
        existing_file = self.runner_temp / "existing-file"
        existing_file.write_bytes(b"keep existing file contents\n")
        for output in (directory, existing_file):
            with self.subTest(output=output), \
                    self.assertRaisesRegex(gate.ContractError, "fresh directory"):
                gate._temporary_output(output)
        self.assertEqual(list(directory.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep existing directory contents\n")
        self.assertEqual(existing_file.read_bytes(), b"keep existing file contents\n")

    def test_rejects_symlink_escape_without_creating_output(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.runner_temp / "escape"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(gate.ContractError, "below RUNNER_TEMP"):
            gate._temporary_output(link / "generated" / "evidence")
        self.assertTrue(link.is_symlink())
        self.assertEqual(list(outside.iterdir()), [])


class PackageConfigTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"])
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve() / "workspace with spaces"
        self.checkout = self.root / "qflistudio-cpp"
        self.core = self.root / "qflistudio-core"
        self.core.mkdir(parents=True)
        self.config = self.checkout / ".dart_tool" / "package_config.json"
        self.config.parent.mkdir(parents=True)

    def write_config(self, packages):
        self.config.write_text(json.dumps({"configVersion": 2, "packages": packages}),
                               encoding="utf-8")

    def test_accepts_exact_sibling_relative_and_file_uri(self):
        for uri in ("../../qflistudio-core/", self.core.as_uri() + "/"):
            with self.subTest(uri=uri):
                self.write_config([
                    {"name": "application", "rootUri": "../"},
                    {"name": "qfli_studio_core", "rootUri": uri, "packageUri": "lib/"},
                ])
                self.assertIsNone(gate.verify_package_config(self.config, self.core))

    def test_rejects_wrong_local_checkout_with_same_basename(self):
        wrong_core = self.root / "other-worktree" / "qflistudio-core"
        wrong_core.mkdir(parents=True)
        self.write_config([{"name": "qfli_studio_core", "rootUri": wrong_core.as_uri() + "/"}])
        with self.assertRaisesRegex(gate.ContractError, "not the accepted checkout"):
            gate.verify_package_config(self.config, self.core)

    def test_rejects_missing_core_package(self):
        for packages in ([], [{"name": "other_package", "rootUri": "../../qflistudio-core/"}]):
            with self.subTest(packages=packages):
                self.write_config(packages)
                with self.assertRaisesRegex(gate.ContractError, "exactly one qfli_studio_core"):
                    gate.verify_package_config(self.config, self.core)

    def test_rejects_duplicate_core_packages_even_with_identical_uri(self):
        package = {"name": "qfli_studio_core", "rootUri": "../../qflistudio-core/"}
        self.write_config([dict(package), dict(package)])
        with self.assertRaisesRegex(gate.ContractError, "exactly one qfli_studio_core"):
            gate.verify_package_config(self.config, self.core)

    def test_rejects_network_and_remote_file_uris(self):
        for uri in ("https://example.invalid/qflistudio-core/",
                    "file://example.invalid/qflistudio-core/",
                    "//example.invalid/qflistudio-core/"):
            with self.subTest(uri=uri):
                self.write_config([{"name": "qfli_studio_core", "rootUri": uri}])
                with self.assertRaisesRegex(gate.ContractError, "accepted local sibling checkout"):
                    gate.verify_package_config(self.config, self.core)


class CapabilityOutputTest(unittest.TestCase):
    def test_accepted_core_test_vector(self):
        gate.verify_capability_bytes(gate.CANONICAL_TEST_BYTES, gate.TEST_DIGEST)
        self.assertEqual(len(gate.CANONICAL_TEST_BYTES), 305)
        self.assertEqual(hashlib.sha256(gate.CANONICAL_TEST_BYTES).hexdigest().encode(), gate.TEST_DIGEST)
        fixture = json.loads((gate.PROJECT / gate.CAPABILITY_FIXTURE).read_text(encoding="utf-8"))
        self.assertEqual(fixture, json.loads(gate.CANONICAL_TEST_BYTES))
        for profile in fixture["platforms"].values():
            self.assertEqual(profile["actions"], [])
            self.assertEqual(profile["commands"], {})
            self.assertEqual(profile["delivery"], "none")
            self.assertFalse(profile["nestedPath"])

    def test_exact_bytes_not_semantic_json_equality(self):
        for content in (gate.CANONICAL_TEST_BYTES + b"\n", b" " + gate.CANONICAL_TEST_BYTES,
                        json.dumps(json.loads(gate.CANONICAL_TEST_BYTES)).encode()):
            with self.subTest(content=content), self.assertRaises(gate.ContractError):
                gate.verify_capability_bytes(content, gate.TEST_DIGEST)

    def test_digest_rejects_lf_crlf_uppercase_wrong_length_and_hash(self):
        for digest in (gate.TEST_DIGEST + b"\n", gate.TEST_DIGEST + b"\r\n", gate.TEST_DIGEST.upper(),
                       gate.TEST_DIGEST[:-1], b"0" * 64, b""):
            with self.subTest(digest=digest), self.assertRaises(gate.ContractError):
                gate.verify_capability_bytes(gate.CANONICAL_TEST_BYTES, digest)


class ReceiverProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.consumer = Path(self.temporary.name) / "ets"
        self.destination = self.consumer / gate.RECEIVER_DESTINATION
        self.destination.mkdir(parents=True)
        self.records = []
        for name in gate.RECEIVER_MODULES:
            content = f"// Synthetic verifier-negative fixture: {name}\n".encode()
            (self.destination / name).write_bytes(content)
            self.records.append({"path": name, "length": len(content),
                                 "sha256": hashlib.sha256(content).hexdigest()})
        self.document = {"schema": 1, "sourceRevision": gate.CORE_REVISION,
                         "sourcePath": gate.RECEIVER_SOURCE, "files": self.records}
        self.update_manifest()

    def update_manifest(self):
        raw = json.dumps(self.document, sort_keys=True, separators=(",", ":")).encode()
        (self.destination / gate.MANIFEST_NAME).write_bytes(raw)
        self.digest = hashlib.sha256(raw).hexdigest()
        (self.destination / gate.DIGEST_NAME).write_bytes((self.digest + "\n").encode())

    def verify_synthetic(self):
        # Only this test-specific expected digest is replaced; production always
        # requires the immutable accepted source-manifest digest.
        with mock.patch.object(gate, "RECEIVER_MANIFEST_SHA256", self.digest):
            return gate.verify_synced(self.consumer)

    def test_all_ten_files_and_lf_provenance_digest(self):
        document, raw = self.verify_synthetic()
        self.assertEqual(document, self.document)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), self.digest)

    def test_rejects_missing_modified_extra_and_provenance_drift(self):
        target = self.destination / gate.RECEIVER_MODULES[0]
        original = target.read_bytes()
        target.write_bytes(original + b"drift")
        with self.assertRaisesRegex(gate.ContractError, "bytes differ"):
            self.verify_synthetic()
        target.write_bytes(original)
        extra = self.destination / "unexpected.ets"
        extra.write_bytes(b"unexpected")
        with self.assertRaisesRegex(gate.ContractError, "inventory"):
            self.verify_synthetic()
        extra.unlink()
        target.unlink()
        with self.assertRaisesRegex(gate.ContractError, "inventory"):
            self.verify_synthetic()

    def test_rejects_manifest_and_digest_lf_mismatch(self):
        digest = self.destination / gate.DIGEST_NAME
        digest.write_bytes(self.digest.encode())
        with self.assertRaisesRegex(gate.ContractError, "plus LF"):
            self.verify_synthetic()
        digest.write_bytes((self.digest + "\n").encode())
        manifest = self.destination / gate.MANIFEST_NAME
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        with self.assertRaisesRegex(gate.ContractError, "exact-byte digest"):
            self.verify_synthetic()

    def test_rejects_wrong_source_revision_even_with_consistent_hash(self):
        self.document["sourceRevision"] = "0" * 40
        self.update_manifest()
        with self.assertRaisesRegex(gate.ContractError, "accepted Core source"):
            self.verify_synthetic()

    def test_rejects_nonregular_inventory(self):
        (self.destination / "unexpected-directory").mkdir()
        with self.assertRaisesRegex(gate.ContractError, "nonregular"):
            self.verify_synthetic()


class SelectedSdkTest(unittest.TestCase):
    def test_discovers_real_bundled_package_identity_not_basename(self):
        with tempfile.TemporaryDirectory() as temporary:
            tools = Path(temporary).resolve()
            for index, (name, entry) in enumerate((
                ("@ohos/hvigor", "bin/hvigor.js"), ("@ohos/hvigor-ohos-plugin", "index.js"),
            )):
                directory = tools / f"non-package-basename-{index}"
                (directory / entry).parent.mkdir(parents=True, exist_ok=True)
                (directory / entry).write_text("// hosted synthetic package fixture\n", encoding="utf-8")
                (directory / "package.json").write_text(
                    json.dumps({"name": name, "version": "6.26.4"}), encoding="utf-8")
            packages = gate.bundled_packages(tools)
            self.assertEqual(set(packages), {"@ohos/hvigor", "@ohos/hvigor-ohos-plugin"})
            duplicate = tools / "duplicate"
            (duplicate / "bin").mkdir(parents=True)
            (duplicate / "bin/hvigor.js").write_text("// duplicate\n", encoding="utf-8")
            (duplicate / "package.json").write_text(
                '{"name":"@ohos/hvigor","version":"6.26.4"}', encoding="utf-8")
            with self.assertRaisesRegex(gate.ContractError, "exactly one"):
                gate.bundled_packages(tools)

    def test_missing_bundled_sdk_packages_fails_without_install_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(gate.ContractError, "exactly one"):
                gate.bundled_packages(Path(temporary).resolve())


if __name__ == "__main__":
    unittest.main()
