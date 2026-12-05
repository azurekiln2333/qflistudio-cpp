"""Hosted regression tests for the Gate D interpreter resolver helpers.

The suite compiles native/toolchain/gate_d/resolver_helpers.c as one host
translation unit. That file includes the exact shipped
native/toolchain/gate_d/load_observer.c with GATE_D_LOAD_OBSERVER_TEST_SEAM, so
the helpers under test are the shipped source rather than a second
implementation. The production diagnostic PIE in build.sh, the hosted NDK
source compile and every device run leave the macro undefined, so no shipped
object gains a test entry point.

Expected values are independent literals. The executable also parses actual
anonymous and file mappings on the hosted Linux runner.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
GATE_D = ROOT / "native/toolchain/gate_d"
HELPERS = GATE_D / "resolver_helpers.c"
SHA256 = ROOT / "native/toolchain/android-toolchain-driver-sha256.c"

WRAPPER = r"""
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#include "load_observer_seam.h"

static unsigned failures;

static void fail(const char *name, const char *detail) {
    printf("FAIL %s: %s\n", name, detail);
    ++failures;
}

static void row(const char *name, const char *text, size_t length, int want) {
    gate_d_map_row parsed;
    memset(&parsed, 0, sizeof(parsed));
    const int observed = gate_d_map_row_parse(text, length, &parsed);
    if (observed != want) { fail(name, "row verdict differs"); return; }
    printf("VERDICT %s %d\n", name, observed);
    if (want != 1) return;
    printf("ROW %s start=0x%llx end=0x%llx offset=0x%llx inode=%llu major=%u minor=%u file=%d\n",
           name, (unsigned long long)parsed.start, (unsigned long long)parsed.end,
           (unsigned long long)parsed.offset, (unsigned long long)parsed.inode,
           parsed.device_major, parsed.device_minor, parsed.file_backed ? 1 : 0);
    printf("PERMS %s =%s\n", name, parsed.permissions);
    printf("PATH %s =%s\n", name, parsed.path);
}

static void path(const char *name, const char *text) {
    if (!gate_d_canonical_linker_path(text)) fail(name, "canonical path was refused");
    printf("CANON %s 1\n", name);
}

static void other(const char *name, const char *text) {
    if (gate_d_canonical_linker_path(text)) fail(name, "non-canonical path was accepted");
    printf("CANON %s 0\n", name);
}

static void slot(const char *name, const char *strings, size_t size, size_t offset, int want) {
    if (gate_d_loader_symbol_slot(strings, size, offset) != want) fail(name, "symbol slot differs");
    printf("SYMBOL %s\n", name);
}

static void symbols(void) {
    static const char first[] = "__loader_dlopen";
    static const char second[] = "__loader_android_dlopen_ext";
    static const char names[] = "\0__loader_dlopen\0__loader_android_dlopen_ext";
    static const char suffix[] = "__loader_dlopen_suffix";
    static const char second_suffix[] = "__loader_android_dlopen_ext_extra";
    static const char unrelated[] = "ordinary_function";
    slot("first", first, sizeof(first), 0, 0);
    slot("second", second, sizeof(second), 0, 1);
    slot("first-offset", names, sizeof(names), 1, 0);
    slot("second-offset", names, sizeof(names), 17, 1);
    slot("suffix", suffix, sizeof(suffix), 0, -1);
    slot("second-suffix", second_suffix, sizeof(second_suffix), 0, -1);
    slot("other", unrelated, sizeof(unrelated), 0, -1);
    slot("empty", names, sizeof(names), 0, -1);
    slot("middle", names, sizeof(names), 2, -1);
    slot("missing-nul", first, sizeof(first) - 1u, 0, -1);
    slot("short-name", first, sizeof(first) - 2u, 0, -1);
    slot("last-byte", names, sizeof(names), sizeof(names) - 1u, -1);
    slot("at-end", names, sizeof(names), sizeof(names), -1);
    slot("past-end", names, sizeof(names), SIZE_MAX, -1);
    slot("null-table", NULL, 0, 0, -1);
    slot("zero-capacity", first, 0, 0, -1);
    unsigned matches[2] = {0, 0};
    if (gate_d_loader_symbol_observe(matches, names, sizeof(names), 0) != 1 ||
        matches[0] != 0 || matches[1] != 0 ||
        gate_d_loader_symbol_observe(matches, names, sizeof(names), 1) != 1 ||
        gate_d_loader_symbol_observe(matches, names, sizeof(names), 17) != 1 ||
        matches[0] != 1 || matches[1] != 1 ||
        gate_d_loader_symbol_observe(matches, names, sizeof(names), 1) != 0)
        fail("symbol-observation", "two exact targets or duplicate guard differ");
    unsigned repeated_second[2] = {0, 0};
    if (gate_d_loader_symbol_observe(repeated_second, second, sizeof(second), 0) != 1 ||
        gate_d_loader_symbol_observe(repeated_second, second, sizeof(second), 0) != 0)
        fail("symbol-second-duplicate", "second target duplicate was accepted");
    printf("SYMBOL duplicates\n");

    /* End candidates abut an inaccessible page. A truncated capacity must
     * prevent even a fixed target comparison from crossing that boundary. */
    const long page_size = sysconf(_SC_PAGESIZE);
    if (page_size <= 0) { fail("symbol-guard", "page size unavailable"); return; }
    const size_t page = (size_t)page_size;
    char *guard = mmap(NULL, page * 2u, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (guard == MAP_FAILED) { fail("symbol-guard", "mmap failed"); return; }
    if (mprotect(guard + page, page, PROT_NONE) != 0) {
        fail("symbol-guard", "mprotect failed");
        (void)munmap(guard, page * 2u); return;
    }
    char *edge = guard + page - sizeof(second);
    memcpy(edge, second, sizeof(second));
    slot("guard-exact", edge, sizeof(second), 0, 1);
    slot("guard-truncated", edge, sizeof(second) - 1u, 0, -1);
    edge = guard + page - sizeof(first) + 1u;
    memcpy(edge, first, sizeof(first) - 1u);
    slot("guard-unterminated", edge, sizeof(first) - 1u, 0, -1);
    if (munmap(guard, page * 2u) != 0) fail("symbol-guard", "munmap failed");

    /* A repeated candidate in an 8 MiB table is a functional fixture, with
     * no timing assertion. Lookup must inspect only the fixed target bytes. */
    const size_t capacity = 8u * 1024u * 1024u;
    char *large = malloc(capacity);
    if (large == NULL) { fail("symbol-large", "allocation failed"); return; }
    memset(large, 'x', capacity); large[capacity - 1u] = '\0';
    for (unsigned i = 0; i < 262144u; ++i) {
        if (gate_d_loader_symbol_slot(large, capacity, 0) != -1) {
            fail("symbol-large", "repeated nonmatch was accepted"); break;
        }
    }
    memcpy(large + capacity - sizeof(second), second, sizeof(second));
    slot("large-tail", large, capacity, capacity - sizeof(second), 1);
    free(large);
    printf("SYMBOL repeated-262144\n");
}

static void real_maps(const char *filename) {
    const long page_size = sysconf(_SC_PAGESIZE);
    if (page_size <= 0) { fail("real-maps", "page size unavailable"); return; }
    const size_t page = (size_t)page_size;
    const int fd = open(filename, O_RDONLY | O_CLOEXEC);
    struct stat status;
    if (fd < 0) { fail("real-maps", "file open failed"); return; }
    if (fstat(fd, &status) != 0 || status.st_size < page_size) {
        fail("real-maps", "file too short"); close(fd); return;
    }
    void *anonymous = mmap(NULL, page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    void *backed = mmap(NULL, page, PROT_READ, MAP_PRIVATE, fd, 0);
    if (anonymous == MAP_FAILED || backed == MAP_FAILED) fail("real-maps", "mmap failed");
    else {
        FILE *maps = fopen("/proc/self/maps", "r");
        if (maps == NULL) fail("real-maps", "maps open failed");
        else {
            char *line = NULL; size_t capacity = 0; ssize_t length;
            unsigned anonymous_matches = 0, file_matches = 0;
            while ((length = getline(&line, &capacity, maps)) >= 0) {
                gate_d_map_row parsed;
                if (gate_d_map_row_parse(line, (size_t)length, &parsed) != 1) {
                    fail("real-maps", "kernel row was refused"); break;
                }
                const uint64_t anon_address = (uint64_t)(uintptr_t)anonymous;
                const uint64_t file_address = (uint64_t)(uintptr_t)backed;
                if (parsed.start <= anon_address && anon_address < parsed.end) {
                    ++anonymous_matches;
                    if (parsed.end - anon_address < page || strcmp(parsed.permissions, "rw-p") != 0 ||
                        parsed.path[0] != '\0' || parsed.inode != 0 || parsed.file_backed)
                        fail("real-anonymous", "range, permissions or empty pathname differ");
                }
                if (parsed.start <= file_address && file_address < parsed.end) {
                    ++file_matches;
                    if (parsed.start != file_address || parsed.end - file_address != page ||
                        parsed.offset != 0 || strcmp(parsed.permissions, "r--p") != 0 ||
                        strcmp(parsed.path, filename) != 0 || !parsed.file_backed ||
                        parsed.inode != (uint64_t)status.st_ino ||
                        parsed.device_major != major(status.st_dev) ||
                        parsed.device_minor != minor(status.st_dev))
                        fail("real-spaced-file", "range, permissions, path or file identity differ");
                }
            }
            if (ferror(maps) || anonymous_matches != 1u || file_matches != 1u)
                fail("real-maps", "read failed or mapping is missing/ambiguous");
            free(line); fclose(maps);
        }
    }
    if (anonymous != MAP_FAILED && munmap(anonymous, page) != 0) fail("real-maps", "anonymous cleanup failed");
    if (backed != MAP_FAILED && munmap(backed, page) != 0) fail("real-maps", "file cleanup failed");
    close(fd);
    printf("REAL anonymous-rw-p\nREAL spaced-file-r--p\n");
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    setvbuf(stdout, NULL, _IONBF, 0);
    symbols();
    real_maps(argv[1]);
    gate_d_map_row parsed;
    if (gate_d_map_row_parse(NULL, 1u, &parsed) != 0 ||
        gate_d_map_row_parse("\n", 1u, NULL) != 0 ||
        gate_d_canonical_linker_path(NULL)) fail("null-arguments", "NULL input was accepted");
"""

EPILOGUE = r"""
    printf("DONE failures=%u\n", failures);
    return failures == 0 ? 0 : 1;
}
"""


def row_bytes(*, start: int, end: int, permissions: str = "rw-p", offset: int = 0,
              major: int = 0, minor: int = 0, inode: int = 0, name: str = "",
              lf: bool = True) -> bytes:
    """One padded maps fixture; explicit byte cases cover other field widths."""
    text = (f"{start:012x}-{end:012x} {permissions} {offset:08x} "
            f"{major:02x}:{minor:02x} {inode:8d}")
    if name:
        text += " " + name
    if lf:
        text += "\n"
    return text.encode("utf-8")


# case name -> (source row bytes, expected verdict, expected decoded fields)
ROW_CASES: dict[str, tuple[bytes, int, dict[str, object] | None]] = {
    # Ordinary pathname-less rows are ordinary kernel rows. They are accepted
    # as byte ranges; the resolver separately requires interpreter identity.
    "anonymous-empty": (row_bytes(start=0x7550, end=0x77E000), 1, {
        "start": 0x7550, "end": 0x77E000, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "anonymous-wide-hex": (row_bytes(start=0xFFFFFFFFFFFF, end=0xFFFFFFFFFFFF + 4096,
                                     permissions="r-xp"), 1, {
        "start": 0xFFFFFFFFFFFF, "end": 0xFFFFFFFFFFFF + 4096, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "r-xp"}),
    "anonymous-with-inode-text": (row_bytes(start=0x7FFD0000, end=0x7FFF1000,
                                            permissions="rwxp", inode=0x12345678), 1, {
        "start": 0x7FFD0000, "end": 0x7FFF1000, "offset": 0, "inode": 0x12345678,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rwxp"}),
    "anonymous-shared-flag": (row_bytes(start=0x1000, end=0x2000, permissions="r--s"), 1, {
        "start": 0x1000, "end": 0x2000, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "r--s"}),
    # An absolute reported path does not establish a regular file.
    "device-zero-row": (row_bytes(start=0x1000, end=0x2000, permissions="r--s", major=1,
                                  minor=5, inode=1234, name="/dev/zero"), 1, {
        "start": 0x1000, "end": 0x2000, "offset": 0, "inode": 1234,
        "major": 1, "minor": 5, "file": 1, "path": "/dev/zero", "perms": "r--s"}),
    # File rows keep their exact reported text so the caller can compare it.
    "file-interpreter": (row_bytes(start=0x7F0000000000, end=0x7F0000010000,
                                   permissions="r-xp", major=253, minor=1, inode=987654,
                                   name="/system/bin/linker64"), 1, {
        "start": 0x7F0000000000, "end": 0x7F0000010000, "offset": 0, "inode": 987654,
        "major": 253, "minor": 1, "file": 1, "path": "/system/bin/linker64",
        "perms": "r-xp"}),
    "file-apex-interpreter": (row_bytes(start=0x7F0000000000, end=0x7F0000010000,
                                        permissions="r-xp", major=253, minor=2, inode=424242,
                                        name="/apex/com.android.runtime@1/bin/linker64"), 1, {
        "start": 0x7F0000000000, "end": 0x7F0000010000, "offset": 0, "inode": 424242,
        "major": 253, "minor": 2, "file": 1,
        "path": "/apex/com.android.runtime@1/bin/linker64", "perms": "r-xp"}),
    "file-code-offset": (row_bytes(start=0x7F0000010000, end=0x7F0000020000,
                                   permissions="r-xp", offset=0x20000, major=253, minor=3,
                                   inode=5150, name="/apex/com.android.runtime@7/bin/linker64"), 1, {
        "start": 0x7F0000010000, "end": 0x7F0000020000, "offset": 0x20000, "inode": 5150,
        "major": 253, "minor": 3, "file": 1,
        "path": "/apex/com.android.runtime@7/bin/linker64", "perms": "r-xp"}),
    "file-deleted": (row_bytes(start=0x6000, end=0x7000, permissions="r-xp", major=0x1D,
                               minor=2, inode=31337,
                               name="/data/app/x/linker64 (deleted)"), 1, {
        "start": 0x6000, "end": 0x7000, "offset": 0, "inode": 31337,
        "major": 0x1D, "minor": 2, "file": 0,
        "path": "/data/app/x/linker64 (deleted)", "perms": "r-xp"}),
    "file-space-in-name": (row_bytes(start=0x8000, end=0x9000, permissions="r--p", inode=7,
                                     name="/data/app/x y/libq.so"), 1, {
        "start": 0x8000, "end": 0x9000, "offset": 0, "inode": 7,
        "major": 0, "minor": 0, "file": 1, "path": "/data/app/x y/libq.so", "perms": "r--p"}),
    "file-relative-name": (row_bytes(start=0x8000, end=0x9000, permissions="r--p", inode=8,
                                     name="linker64"), 1, {
        "start": 0x8000, "end": 0x9000, "offset": 0, "inode": 8,
        "major": 0, "minor": 0, "file": 0, "path": "linker64", "perms": "r--p"}),
    # Malformed rows cannot be skipped as though they were absent.
    "malformed-empty": (b"\n", 0, None),
    "malformed-blank": (b" \n", 0, None),
    "malformed-no-lf": (row_bytes(start=0x1000, end=0x2000, lf=False), 0, None),
    "malformed-partial-lf": (row_bytes(start=0x1000, end=0x2000) + b"more\n", 0, None),
    "malformed-truncated-address": (b"75500000-7550", 0, None),
    "malformed-truncated-permissions": (b"75500000-75501000 rw-p", 0, None),
    "malformed-truncated-offset": (b"75500000-75501000 rw-p 00000000", 0, None),
    "malformed-truncated-device": (b"75500000-75501000 rw-p 00000000 00", 0, None),
    "malformed-truncated-minor": (b"75500000-75501000 rw-p 00000000 00:00", 0, None),
    "malformed-missing-inode": (b"75500000-75501000 rw-p 00000000 00:00 \n", 0, None),
    "malformed-nonnumeric-inode": (b"75500000-75501000 rw-p 00000000 00:00 x\n", 0, None),
    "malformed-signed-inode": (b"75500000-75501000 rw-p 00000000 00:00 -12\n", 0, None),
    "variable-address-width": (b"7550000-75501000 rw-p 00000000 00:00 0 \n", 1, {
        "start": 0x7550000, "end": 0x75501000, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "malformed-inverted-wide-address": (b"7550000000000-75501000 rw-p 00000000 00:00 0 \n", 0, None),
    "malformed-nonhex-address": (b"75500000-7550100g rw-p 00000000 00:00 0 \n", 0, None),
    "variable-offset-width": (b"75500000-75501000 rw-p 0000 00:00 0 \n", 1, {
        "start": 0x75500000, "end": 0x75501000, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "malformed-bad-permission": (b"75500000-75501000 rw-z 00000000 00:00 0 \n", 0, None),
    "malformed-short-permissions": (b"75500000-75501000 rw 00000000 00:00 0 \n", 0, None),
    "malformed-permission-padding": (b"75500000-75501000 rw-px 00000000 00:00 0 \n", 0, None),
    "malformed-missing-device-colon": (b"75500000-75501000 rw-p 00000000 0000 0 \n", 0, None),
    "variable-device-width": (b"75500000-75501000 rw-p 00000000 10000:00 0 \n", 1, {
        "start": 0x75500000, "end": 0x75501000, "offset": 0, "inode": 0,
        "major": 0x10000, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "field-padding": (b"75500000-75501000  rw-p 00000000 00:00 0 \n", 1, {
        "start": 0x75500000, "end": 0x75501000, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "malformed-inverted-range": (row_bytes(start=0x3000, end=0x2000), 0, None),
    "malformed-empty-range": (row_bytes(start=0x3000, end=0x3000), 0, None),
    "malformed-inode-overflow": (b"75500000-75501000 rw-p 00000000 00:00 "
                                 b"99999999999999999999999999 \n", 0, None),
    "malformed-tab-separator": (b"75500000-75501000\trw-p 00000000 00:00 0 \n", 0, None),
    "malformed-nul-in-path": (row_bytes(start=0x1000, end=0x2000,
                                        name="/system/bin/linker64\x00extra"), 0, None),
    "malformed-path-too-long": (row_bytes(start=0x1000, end=0x2000,
                                          name="/" + "a" * 4100), 0, None),
    "malformed-row-too-long": (row_bytes(start=0x1000, end=0x2000,
                                         name="/" + "a" * 4700), 0, None),
}

ROW_CASES.update({
    "minimum-hex-width": (b"1-2 ---s 0 0:0 0\n", 1, {
        "start": 1, "end": 2, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "---s"}),
    "anonymous-alignment": (b"1-2 rw-p 0 0:0 0          \n", 1, {
        "start": 1, "end": 2, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 0, "path": "", "perms": "rw-p"}),
    "numeric-limits": (
        b"fffffffffffffffe-ffffffffffffffff -wxp ffffffffffffffff FFFFFFFF:FFFFFFFF "
        b"18446744073709551615    /wide path  \n", 1, {
            "start": 0xFFFFFFFFFFFFFFFE, "end": 0xFFFFFFFFFFFFFFFF,
            "offset": 0xFFFFFFFFFFFFFFFF, "inode": 0xFFFFFFFFFFFFFFFF,
            "major": 0xFFFFFFFF, "minor": 0xFFFFFFFF, "file": 1,
            "path": "/wide path  ", "perms": "-wxp"}),
    "padded-inode-and-path": (
        b"1000-2000 rw-s 0000 a:b          00000000000000000007    [anon:name with spaces]\n",
        1, {"start": 0x1000, "end": 0x2000, "offset": 0, "inode": 7,
            "major": 10, "minor": 11, "file": 0,
            "path": "[anon:name with spaces]", "perms": "rw-s"}),
    "maximum-path": (row_bytes(start=1, end=2, name="/" + "a" * 4094), 1, {
        "start": 1, "end": 2, "offset": 0, "inode": 0,
        "major": 0, "minor": 0, "file": 1, "path": "/" + "a" * 4094, "perms": "rw-p"}),
    "malformed-extra-lf": (b"1-2 r--p 0 0:0 0\n\n", 0, None),
    "malformed-address-overflow": (b"1-10000000000000000 r--p 0 0:0 0\n", 0, None),
    "malformed-address-too-many-zeroes": (b"00000000000000001-2 r--p 0 0:0 0\n", 0, None),
    "malformed-offset-overflow": (b"1-2 r--p 10000000000000000 0:0 0\n", 0, None),
    "malformed-offset-too-many-zeroes": (b"1-2 r--p 00000000000000000 0:0 0\n", 0, None),
    "malformed-major-overflow": (b"1-2 r--p 0 100000000:0 0\n", 0, None),
    "malformed-minor-overflow": (b"1-2 r--p 0 0:100000000 0\n", 0, None),
    "malformed-inode-limit": (b"1-2 r--p 0 0:0 18446744073709551616\n", 0, None),
    "malformed-missing-end-separator": (b"1-2r--p 0 0:0 0\n", 0, None),
    "malformed-missing-permission-separator": (b"1-2 r--p0 0:0 0\n", 0, None),
    "malformed-missing-offset-separator": (b"1-2 r--p 00:0 0\n", 0, None),
    "malformed-missing-inode-separator": (b"1-2 r--p 0 0:00/path\n", 0, None),
    "malformed-missing-path-separator": (b"1-2 r--p 0 0:0 0/path\n", 0, None),
    "malformed-reordered-read": (b"1-2 wr-p 0 0:0 0\n", 0, None),
    "malformed-reordered-execute": (b"1-2 r-xw 0 0:0 0\n", 0, None),
    "malformed-nul-in-fields": (b"1-2 r--p 0 0:0 0\0\n", 0, None),
    "malformed-path-4096": (row_bytes(start=1, end=2, name="/" + "a" * 4095), 0, None),
})

for read in ("r", "-"):
    for write in ("w", "-"):
        for execute in ("x", "-"):
            for share in ("p", "s"):
                permissions = read + write + execute + share
                ROW_CASES["permissions-" + permissions] = (
                    row_bytes(start=1, end=2, permissions=permissions), 1, {
                        "start": 1, "end": 2, "offset": 0, "inode": 0, "major": 0,
                        "minor": 0, "file": 0, "path": "", "perms": permissions})

complete_row = b"123-456 r-xp 78 9a:bc 123    /a spaced path\n"
for length in range(len(complete_row)):
    ROW_CASES[f"truncated-prefix-{length}"] = (complete_row[:length], 0, None)

PATH_ACCEPTED = (
    "/system/bin/linker64",
    "/apex/com.android.runtime/bin/linker64",
    "/apex/com.android.runtime@1/bin/linker64",
    "/apex/com.android.runtime@12345/bin/linker64",
    "/apex/com.android.runtime@007/bin/linker64",
    "/apex/com.android.runtime@123456789012/bin/linker64",
    "/apex/com.android.runtime@1234567890123/bin/linker64",
    "/apex/com.android.runtime@" + "9" * 512 + "/bin/linker64",
)

PATH_REJECTED = (
    "",
    "linker64",
    "/system/bin/linker64 ",
    "/system/bin/linker64\n",
    "/system/bin/linker64 (deleted)",
    "/system/bin/linker64x",
    "/system/bin/linker6",
    "/system/bin//linker64",
    "/system/bin/./linker64",
    "/system/bin/../bin/linker64",
    "/systemx/bin/linker64",
    "/system/bin/linker64.so",
    "/apex/com.android.runtime/linker64",
    "/apex/com.android.runtime/bin/linker64/extra",
    "/apex/com.android.runtime@/bin/linker64",
    "/apex/com.android.runtime@-1/bin/linker64",
    "/apex/com.android.runtime@1.2/bin/linker64",
    "/apex/com.android.runtime@ 1/bin/linker64",
    "/apex/com.android.runtime@1x/bin/linker64",
    "/apex/com.android.runtime@\uff11\uff12/bin/linker64",
    "/apex/com.android.runtime@\u0661/bin/linker64",
    "/apex/com.android.runtime@1 (deleted)/bin/linker64",
    "/apex/com.android.runtime@1@2/bin/linker64",
    "/apex/com.android.runtimex/bin/linker64",
    "/apex/com.android.runtim@1/bin/linker64",
    "/apex/com.android.runtime@1/bin//linker64",
    "/product/bin/linker64",
    "/tmp/linker64",
    "/data/local/tmp/linker64",
    "/data/app/~~abc==/com.example-1/lib/x86_64/linker64",
)


def byte_literal(data: bytes) -> str:
    return '"' + "".join(f"\\{byte:03o}" for byte in data) + '"'


def text_literal(text: str) -> str:
    return byte_literal(text.encode("utf-8"))


def build_wrapper() -> str:
    lines = [WRAPPER]
    for name, (text, want, _fields) in ROW_CASES.items():
        lines.append(f'    row("{name}", {byte_literal(text)}, {len(text)}, {want});')
    for index, text in enumerate(PATH_ACCEPTED):
        lines.append(f'    path("path-accept-{index}", {text_literal(text)});')
    for index, text in enumerate(PATH_REJECTED):
        lines.append(f'    other("path-reject-{index}", {text_literal(text)});')
    lines.append(EPILOGUE)
    return "\n".join(lines)


def find_host_compiler() -> str | None:
    for name in ("cc", "clang", "gcc", "clang-18", "gcc-13", "gcc-12"):
        found = shutil.which(name)
        if found is not None:
            return found
    return None


class ResolverHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.compiler = find_host_compiler()
        if cls.compiler is None:
            raise unittest.SkipTest("no host C compiler is published on this runner")
        cls.directory = tempfile.TemporaryDirectory(
            prefix="gate-d-load-observer-", dir=os.environ.get("RUNNER_TEMP")
        )
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name).resolve()
        cls.source = cls.root / "cases.c"
        cls.binary = cls.root / "cases"
        cls.mapped_file = cls.root / "mapped file with spaces.bin"
        cls.mapped_file.write_bytes(bytes(65536))
        cls.source.write_text(build_wrapper(), encoding="utf-8")
        compiled = subprocess.run(
            [cls.compiler, "-std=c17", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
             "-D_FILE_OFFSET_BITS=64", f"-I{GATE_D}",
             str(HELPERS), str(SHA256), str(cls.source), "-o", str(cls.binary)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=180,
        )
        if compiled.returncode != 0:
            raise AssertionError(compiled.stderr.decode("utf-8", "replace"))

        cls.completed = subprocess.run(
            [str(cls.binary), str(cls.mapped_file)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False, timeout=120,
        )

    def run_cases(self) -> dict[str, list[str]]:
        completed = self.completed
        output = completed.stdout.decode("utf-8", "replace")
        self.assertEqual(completed.returncode, 0,
                         output + completed.stderr.decode("utf-8", "replace"))
        self.assertIn("DONE failures=0", output)
        self.assertNotIn("FAIL ", output)
        grouped: dict[str, list[str]] = {}
        for line in output.splitlines():
            if line.startswith("DONE"):
                continue
            grouped.setdefault(line.split(" ", 1)[0], []).append(line)
        return grouped

    def test_anonymous_malformed_and_extra_rows(self) -> None:
        grouped = self.run_cases()
        rows = {line.split(" ")[1]: line for line in grouped.get("ROW", [])}
        paths = {line.split(" ")[1]: line.split("=", 1)[1] for line in grouped.get("PATH", [])}
        perms = {line.split(" ")[1]: line.split("=", 1)[1] for line in grouped.get("PERMS", [])}
        verdicts = {parts[1]: int(parts[2]) for parts in
                    (line.split() for line in grouped.get("VERDICT", []))}
        self.assertEqual(verdicts, {name: case[1] for name, case in ROW_CASES.items()})
        for name, (_text, want, fields) in ROW_CASES.items():
            if want != 1:
                self.assertNotIn(name, rows, name)
                continue
            self.assertIn(name, rows, name)
            self.assertIsNotNone(fields)
            actual = {key: int(value, 0) for key, value in
                      (part.split("=", 1) for part in rows[name].split()[2:])}
            self.assertEqual(actual, {key: fields[key] for key in
                                     ("start", "end", "offset", "inode", "major", "minor", "file")}, name)
            self.assertEqual(paths[name], fields["path"], name)
            self.assertEqual(perms[name], fields["perms"], name)

    def test_interpreter_path_grammar(self) -> None:
        grouped = self.run_cases()
        self.assertEqual(grouped.get("CANON"),
                         [f"CANON path-accept-{index} 1" for index in range(len(PATH_ACCEPTED))] +
                         [f"CANON path-reject-{index} 0" for index in range(len(PATH_REJECTED))])

    def test_symbols_bounds_duplicates_and_repeated_candidates(self) -> None:
        grouped = self.run_cases()
        self.assertEqual(grouped.get("SYMBOL"), ["SYMBOL " + name for name in (
            "first", "second", "first-offset", "second-offset", "suffix",
            "second-suffix", "other", "empty", "middle", "missing-nul", "short-name",
            "last-byte", "at-end", "past-end", "null-table", "zero-capacity", "duplicates",
            "guard-exact", "guard-truncated", "guard-unterminated", "large-tail", "repeated-262144")])

    def test_real_kernel_mapping_fields_and_permissions(self) -> None:
        grouped = self.run_cases()
        self.assertEqual(grouped.get("REAL"), ["REAL anonymous-rw-p", "REAL spaced-file-r--p"])


if __name__ == "__main__":
    unittest.main()
