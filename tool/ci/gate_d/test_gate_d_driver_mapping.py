"""Hosted regression tests for the diagnostic-only mapped source generator."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
GENERATOR = ROOT / "native/toolchain/gate_d/prepare-mapped.py"
PUBLIC_DRIVER = ROOT / "native/toolchain/android-toolchain-driver.c"
ASSERTION = b'strcmp(slash + 1, "libqfli_toolchain.so") != 0'
MAPPED_ASSERTION = b'strcmp(slash + 1, "libqfli_gate_d_mapped.so") != 0'


class MappedDriverGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(
            prefix="gate-d-driver-", dir=os.environ.get("RUNNER_TEMP")
        )
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "driver.c"
        self.destination = self.root / "mapped.c"

    def generate(self) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-I", "-B", str(GENERATOR),
             str(self.source), str(self.destination)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=10,
        )

    def test_public_driver_changes_only_its_self_name_assertion(self) -> None:
        original = PUBLIC_DRIVER.read_bytes()
        self.source.write_bytes(original)
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        prefix, separator, suffix = original.partition(ASSERTION)
        self.assertTrue(separator)
        self.assertEqual(self.destination.read_bytes(), prefix + MAPPED_ASSERTION + suffix)
        self.assertEqual(self.source.read_bytes(), original)

    def test_other_comparisons_bytes_and_line_endings_are_preserved(self) -> None:
        prefix = (b'/* \xff \xfe */\r\nconst char *name = "libqfli_toolchain.so";\r\n'
                  b'if (strcmp(other, "libqfli_toolchain.so") != 0) return 2;\r\nif (')
        suffix = b') return 2;\r\n/* trailing bytes \x00 \x80 */\r\n'
        original = prefix + ASSERTION + suffix
        self.source.write_bytes(original)
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(self.destination.read_bytes(), prefix + MAPPED_ASSERTION + suffix)
        self.assertEqual(self.source.read_bytes(), original)

    def test_missing_or_duplicated_assertion_does_not_publish_copy(self) -> None:
        for original in (b"int main(void) { return 0; }\n", ASSERTION * 2):
            with self.subTest(original=original):
                self.source.write_bytes(original)
                result = self.generate()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"basename assertion drifted", result.stderr)
                self.assertFalse(self.destination.exists())
                self.assertEqual(self.source.read_bytes(), original)

    def test_existing_destination_is_not_overwritten(self) -> None:
        self.source.write_bytes(ASSERTION)
        self.destination.write_bytes(b"existing evidence")
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"must be fresh", result.stderr)
        self.assertEqual(self.destination.read_bytes(), b"existing evidence")

    def test_symlink_destination_is_not_followed(self) -> None:
        self.source.write_bytes(ASSERTION)
        target = self.root / "absent-target.c"
        self.destination.symlink_to(target)
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"must be fresh", result.stderr)
        self.assertTrue(self.destination.is_symlink())
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
