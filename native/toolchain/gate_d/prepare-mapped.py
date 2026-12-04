#!/usr/bin/env python3
"""Hosted-only generation: replace exactly one diagnostic self-name assertion.

The baseline translation unit is compiled directly, without any substitutions.
The mapped source differs by this one assertion, not by global strcmp wrapping.
"""
from pathlib import Path
import sys


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: prepare-mapped.py <public-driver.c> <fresh-copy.c>")
    source, destination = map(Path, sys.argv[1:])
    if destination.exists() or destination.is_symlink():
        raise SystemExit("mapped diagnostic copy must be fresh")
    original = source.read_bytes()
    old = b'strcmp(slash + 1, "libqfli_toolchain.so") != 0'
    new = b'strcmp(slash + 1, "libqfli_gate_d_mapped.so") != 0'
    if original.count(old) != 1:
        raise SystemExit("public driver basename assertion drifted")
    with destination.open("xb") as output:
        output.write(original.replace(old, new, 1))


if __name__ == "__main__":
    main()
