#ifndef QFLI_GATE_D_LOAD_OBSERVER_SEAM_H
#define QFLI_GATE_D_LOAD_OBSERVER_SEAM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Hosted-test seam for the isolated Gate D interpreter resolver.
 *
 * The definitions only exist in a translation unit compiled with
 * GATE_D_LOAD_OBSERVER_TEST_SEAM. The production diagnostic PIE in build.sh,
 * the hosted NDK source compile and the device run never define that macro,
 * so these helpers are not part of the shipped object and add no public
 * entry point. Each helper is pure: it parses supplied text or compares
 * supplied bytes and performs no path, procfs or tracee access. */

typedef struct {
    uint64_t start, end, offset, inode;
    unsigned device_major, device_minor;
    /* Absolute reported path without a deleted marker. This does not prove
     * that the mapped object is a regular file; production checks fstat. */
    bool file_backed;
    char permissions[5], path[4096];
} gate_d_map_row;

/* Validate one complete /proc maps row, including its terminating LF.
 *
 * Returns 1 for an accepted row and 0 for a malformed or truncated row.
 * A pathname-less anonymous row is accepted with an empty path and
 * file_backed false. A file row keeps
 * its exact reported path, including any " (deleted)" suffix, so the
 * caller can reject it. */
int gate_d_map_row_parse(const char *line, size_t length, gate_d_map_row *row);

/* Accept only the canonical platform interpreter path list. The apex form
 * allows an optional "@" followed by ASCII digits only. */
bool gate_d_canonical_linker_path(const char *path);

/* Match one ELF string-table entry against the two fixed loader exports.
 *
 * strings is the table, capacity is its byte length, and offset locates the
 * candidate. Returns slot 0 or 1 only for an exact target followed by NUL
 * inside the table. Returns -1 for every other candidate or invalid range.
 * Each call compares at most the two fixed target lengths, including NUL. */
int gate_d_loader_symbol_slot(const char *strings, size_t capacity, size_t offset);

/* Use the production duplicate-export guard after the same candidate lookup.
 * Nonmatches leave matches unchanged. Returns 0 on a duplicate target. */
int gate_d_loader_symbol_observe(unsigned matches[2], const char *strings,
                                 size_t capacity, size_t offset);

#endif
