#!/usr/bin/env python3
"""Hosted fixture tests for the bounded rollout source contracts."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("check_product_rollout", HERE / "check_product_rollout.py")
rollout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rollout)


class ReleaseManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for relative in (
            ".github/release-artifacts.json",
            ".github/workflows/app-installers.yml",
            "android/app/build.gradle.kts",
            "ohos/AppScope/app.json5",
            "tool/ci/package_app.py",
            "tool/ci/ohos_build.py",
        ):
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        self.manifest_path = self.root / ".github/release-artifacts.json"
        self.manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def save_manifest(self) -> None:
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_committed_manifest_matches_the_real_producers(self) -> None:
        rollout.check_release_manifest(self.root)

    def test_single_abi_selector_fails(self) -> None:
        self.manifest["android"]["artifact"] = "app-android-arm64-v8a"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "approved C\\+\\+ source contract"):
            rollout.check_release_manifest(self.root)

    def test_flutter_archive_selector_fails(self) -> None:
        self.manifest["ohos"]["artifact"] = "flutter-build-ohos"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "approved C\\+\\+ source contract"):
            rollout.check_release_manifest(self.root)

    def test_android_and_ohos_ids_cannot_be_conflated(self) -> None:
        self.manifest["android"]["applicationId"] = self.manifest["ohos"]["bundleName"]
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "approved C\\+\\+ source contract"):
            rollout.check_release_manifest(self.root)

    def test_boolean_schema_fails(self) -> None:
        self.manifest["schema"] = True
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "integer 1"):
            rollout.check_release_manifest(self.root)

    def test_missing_app_selector_fails(self) -> None:
        del self.manifest["ohos"]["app"]
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "approved C\\+\\+ source contract"):
            rollout.check_release_manifest(self.root)

    def test_producer_upload_rename_fails(self) -> None:
        path = self.root / ".github/workflows/app-installers.yml"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("name: app-ohos-arm64-unsigned", "name: renamed-ohos"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "OHOS upload artifact"):
            rollout.check_release_manifest(self.root)

    def test_producer_output_rename_fails(self) -> None:
        path = self.root / "tool/ci/ohos_build.py"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("qfli-forge-ohos-arm64-unsigned.app", "renamed.app"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "OHOS APP basename"):
            rollout.check_release_manifest(self.root)


class PublishedTemplatesTest(unittest.TestCase):
    def test_committed_templates_have_syntax_and_hook_targets(self) -> None:
        self.assertGreater(rollout.check_templates(ROOT), 0)

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.files = {
            ".agents/skills/example/SKILL.md": "# Published skill\n",
            ".codex/config.toml": "[agents]\nmax_depth = 1\n",
            ".codex/hooks/example.py": "print('fixture only')\n",
            ".codex/hooks.json": json.dumps({
                "hooks": {"UserPromptSubmit": [{"hooks": [{
                    "type": "command", "command": "python -X utf8 .codex/hooks/example.py",
                }]}]},
            }),
        }
        for relative, text in self.files.items():
            self.write(relative, text)
        self.write(".trellis/.version", "0.6.17")
        self.write(rollout.PROVENANCE, "@mindfoldhq/trellis 0.6.17\nWindows rendering uses python.\n")
        # Deliberately not the fixture file hashes: generation hashes must not
        # reject documented renderings/customizations or require ignored .pi.
        self.hashes = {name: "a" * 64 for name in self.files}
        self.hashes[".pi/settings.json"] = "b" * 64
        self.save_catalog()

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def save_catalog(self) -> None:
        self.write(".trellis/.template-hashes.json", json.dumps({"__version": 2, "hashes": self.hashes}))

    def test_published_scope_ignores_unused_catalog_paths_and_hash_equality(self) -> None:
        self.assertEqual(rollout.check_templates(self.root), len(self.files))

    def test_unrecorded_published_file_fails(self) -> None:
        del self.hashes[".codex/config.toml"]
        self.save_catalog()
        with self.assertRaisesRegex(ValueError, "generation record"):
            rollout.check_templates(self.root)

    def test_missing_hook_target_fails(self) -> None:
        self.write(".codex/hooks.json", json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{
            "type": "command", "command": "python .codex/hooks/missing.py",
        }]}]}}))
        with self.assertRaisesRegex(ValueError, "unpublished script"):
            rollout.check_templates(self.root)

    def test_python_syntax_fails_without_execution(self) -> None:
        self.write(".codex/hooks/example.py", "def broken(:\n")
        with self.assertRaises(SyntaxError):
            rollout.check_templates(self.root)

    def test_json_syntax_fails(self) -> None:
        self.write(".codex/hooks.json", "{invalid}")
        with self.assertRaises(ValueError):
            rollout.check_templates(self.root)

    def test_toml_syntax_fails(self) -> None:
        self.write(".codex/config.toml", "[agents\n")
        with self.assertRaises(ValueError):
            rollout.check_templates(self.root)

    def test_provenance_version_is_required(self) -> None:
        self.write(".trellis/.version", "0.6.18")
        with self.assertRaisesRegex(ValueError, "0.6.17"):
            rollout.check_templates(self.root)

    def test_archived_provenance_remains_readable(self) -> None:
        source = self.root / rollout.PROVENANCE
        target = self.root / (
            ".trellis/tasks/archive/2026-12/12-02-product-rollout/"
            "research/template-publication.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        self.assertEqual(rollout.check_templates(self.root), len(self.files))


if __name__ == "__main__":
    unittest.main()
