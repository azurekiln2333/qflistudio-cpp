"""Hosted archive identity regressions, independent of native execution."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import gate_d_input_formats as formats
from gate_d_input_package import InputError
from test_gate_d_input_package import digest, object_bytes


def ar_member(name, content):
    header = (name.ljust(16) + "0".ljust(12) + "0".ljust(6) + "0".ljust(6) +
              "100644".ljust(8) + str(len(content)).ljust(10) + "`\n").encode()
    return header + content + (b"\n" if len(content) % 2 else b"")


class ArchiveFormatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def archive(self, content, name="input.a"):
        path = self.root / name
        path.write_bytes(content)
        return path

    def test_duplicate_object_names_keep_distinct_ordinals_and_bytes(self):
        first = object_bytes("x86_64")
        second = first + b"second"
        rows = formats.archive_members(self.archive(b"!<arch>\n" + ar_member("same.o/", first) + ar_member("same.o/", second)))
        self.assertEqual([row["name"] for row in rows], ["same.o", "same.o"])
        self.assertEqual([row["ordinal"] for row in rows], [0, 1])
        self.assertEqual([row["sha256"] for row in rows], [digest(first), digest(second)])

    def test_gnu_long_names_and_symbol_offsets_are_retained(self):
        content = object_bytes("x86_64")
        names = ar_member("//", b"a-long-object-name.o/\n")
        symbol_content_size = 4 + 4 + len(b"answer\0")
        object_offset = 8 + 60 + symbol_content_size + symbol_content_size % 2 + len(names)
        symbols = (1).to_bytes(4, "big") + object_offset.to_bytes(4, "big") + b"answer\0"
        rows = formats.archive_members(self.archive(b"!<arch>\n" + ar_member("/", symbols) + names + ar_member("/0", content)))
        self.assertEqual(rows[2]["name"], "a-long-object-name.o")
        self.assertEqual(rows[0]["symbols"], [{"name": "answer", "memberOffset": object_offset, "memberOrdinal": 2}])

    def test_thin_nested_nonelf_bad_padding_and_external_names_reject(self):
        elf = object_bytes("x86_64")
        cases = [b"!<thin>\n", b"!<arch>\n" + ar_member("nested.a/", b"!<arch>\n"),
                 b"!<arch>\n" + ar_member("text.o/", b"text"),
                 b"!<arch>\n" + ar_member("../escape/", elf),
                 (b"!<arch>\n" + ar_member("odd.o/", elf + b"x"))[:-1] + b"x",
                 b"!<arch>\n" + ar_member("/0", elf)]
        for index, raw in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(InputError):
                formats.archive_members(self.archive(raw, f"bad-{index}.a"))

    def test_gnu_symbol_cannot_refer_to_nonobject_header(self):
        symbols = (1).to_bytes(4, "big") + (8).to_bytes(4, "big") + b"answer\0"
        raw = b"!<arch>\n" + ar_member("/", symbols) + ar_member("a.o/", object_bytes("x86_64"))
        with self.assertRaises(InputError):
            formats.archive_members(self.archive(raw))

    def test_multiple_archives_do_not_collide_in_scratch(self):
        raw = b"!<arch>\n" + ar_member("a.o/", object_bytes("x86_64"))
        first = self.archive(raw, "first.a")
        second = self.archive(raw, "second.a")
        inspector = formats.LlvmTools.__new__(formats.LlvmTools)
        seen = []
        def inspect(path, abi):
            seen.append(path)
            return {"header": formats.elf_identity(path, abi), "rawTable": "complete"}
        with mock.patch.object(inspector, "elf", side_effect=inspect):
            for path in (first, second):
                result = inspector.archive(path, "x86_64", self.root)
                self.assertEqual(result["members"][0]["profile"]["rawTable"], "complete")
        self.assertEqual(len(set(seen)), 2)

    def test_wrong_abi_truncated_and_class_reject(self):
        raw = object_bytes("x86_64")
        for index, content in enumerate((raw[:63], raw[:4] + b"\x01" + raw[5:], object_bytes("arm64-v8a"))):
            with self.subTest(index=index), self.assertRaises(InputError):
                formats.elf_identity(self.archive(content, f"wrong-{index}.o"), "x86_64")

    def test_complete_tool_tables_survive_without_prefix_truncation(self):
        path = self.archive(object_bytes("x86_64"), "value.o")
        inspector = formats.LlvmTools.__new__(formats.LlvmTools)
        inspector.readelf = self.root / "fixture-readelf"
        inspector.profile_bytes = 0
        text = "complete tables\n" + "symbol and relocation detail\n" * 10000 + "LAST ROW\n"
        with mock.patch.object(formats, "run_tool", return_value=text) as invoke:
            result = inspector.elf(path, "x86_64")
        self.assertEqual(result["tables"]["llvmReadelf"], text)
        self.assertEqual(result["tables"]["requested"], list(formats.TABLES))
        self.assertTrue(all(flag in invoke.call_args.args[0] for flag in formats.TABLES.values()))


if __name__ == "__main__":
    unittest.main()
