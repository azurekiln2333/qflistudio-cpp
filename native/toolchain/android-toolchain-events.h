#ifndef QFLI_ANDROID_TOOLCHAIN_EVENTS_H
#define QFLI_ANDROID_TOOLCHAIN_EVENTS_H

#include "android-toolchain-request.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Host ceilings from the frozen contract. Effective limits may be smaller,
 * never larger; the writer never enlarges them. */
#define QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES 65536u
#define QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES 4096u
#define QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES (1024u * 1024u)
#define QFLI_TOOLCHAIN_EVENT_MAX_COUNT 8192u

/* Capacity kept free for one artifact frame and one error terminal, so that
 * program text can never consume the frames the contract requires to survive
 * output limits. Both reserves are internal policy, not wire fields.
 *
 * Escaping is at most 6 bytes per scalar (a control byte becomes \u00XX);
 * quotes and backslashes become 2. With the bounded descriptor fields below
 * the worst case per frame is:
 *   text      4096 scalars * 6 + ~220 envelope bytes = 24796
 *   artifact  64/240/48/20/64/16/32 scalar fields   = 2676
 *   terminal  ~120 envelope + 22 code + 4096*6 text
 *             + ~40 exit tail                        = 24762
 * Text budget 1 MiB - 8192 - 53248 = 987136 leaves 61440 bytes free, which
 * still covers one maximum artifact plus one maximum terminal (about 27774).
 * The 53248 terminal reserve always covers a maximum terminal frame, so an
 * artifact can never crowd out the terminal, and all three frames stay under
 * 1 MiB even when text saturates the budget. */
#define QFLI_TOOLCHAIN_EVENT_ARTIFACT_RESERVE_BYTES 8192u
#define QFLI_TOOLCHAIN_EVENT_TERMINAL_RESERVE_BYTES 53248u

/* Incremental strict UTF-8 decoder state. One instance exists per program
 * stream; a scalar split across writes remains pending until its final byte.
 * Invalid bytes or invalid completed sequences become one deterministic
 * U+FFFD replacement each. */
typedef struct {
    unsigned char bytes[4];
    size_t length;
    size_t expected;
} qfli_toolchain_utf8_stream;

typedef struct {
    int fd;
    char session_id[33];
    uint64_t sequence;
    size_t serialized_bytes;
    size_t event_count;
    bool accepted;
    bool terminal;
    unsigned char text[QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES];
    size_t text_length;
    /* 0 = none, 1 = stdout, 2 = stderr. Names the stream holding `text`. */
    int pending_event;
    /* Sticky once the transport text budget is spent; later text calls fail
     * immediately so the driver can keep draining and still emit the artifact
     * and terminal frames. */
    bool text_exhausted;
    qfli_toolchain_utf8_stream stdout_stream;
    qfli_toolchain_utf8_stream stderr_stream;
} qfli_toolchain_event_writer;

typedef struct {
    /* The decoded artifact identifier is opaque ASCII in U+0021-U+007E,
     * with 1-64 characters. This private API accepts a NUL-terminated C
     * string, so embedded U+0000 cannot be represented; JSON escaping and
     * artifact path handling remain independent of the identifier. */
    const char *id;
    const char *path;
    const char *type;
    uint64_t size;
    const char *sha256;
    const char *abi;
    const char *run_mode;
} qfli_toolchain_artifact;

/* The writer is protocol-only. It emits no raw program output and never
 * creates a process, changes process groups, or reads an environment variable.
 *
 * One writer serializes seq allocation and writes for both program streams.
 * init zeroes the state; accepted must follow init before any other frame.
 * write_text accepts at most QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES raw
 * bytes per call, normalizes them through the per-stream incremental decoder,
 * and buffers the decoded text. Frames are emitted only when a pending chunk
 * is full and more text follows, when the stream switches, and before every
 * artifact or terminal frame. Consequences a caller may rely on:
 *
 * - Zero-length input emits no frame and is not an error.
 * - A frame carries at most 4096 decoded UTF-8 bytes; a multibyte scalar is
 *   never split across frames, and a scalar split across calls is reassembled.
 * - One call may emit zero to four frames (worst case is replacement text),
 *   so callers must not assume one frame per call.
 * - Invalid input never aborts the run: each maximal invalid subpart becomes
 *   U+FFFD, exactly one replacement per rejected byte or invalid sequence.
 * - finish_text flushes one stream and replaces a trailing incomplete scalar;
 *   artifact and terminal writers do the same for both streams automatically.
 * - Every admission check counts the trailing LF, both for the per-frame
 *   ceiling and for the 1 MiB aggregate ceiling.
 * - A 4096-byte chunk and a 4096-byte error text are accepted; the caps are
 *   inclusive, and only 4097 or more is rejected.
 * - Text that cannot fit the transport text budget is dropped, never the
 *   artifact or terminal frame. A drop is writer-observed: the writer ORs it
 *   into the terminal outputTruncated field, so done/error can report true
 *   even when the caller passed false. The caller's own flag may only add
 *   truncation, never remove it.
 * - Artifact fields are bounded and JSON-escaped; the artifact frame keeps the
 *   terminal reserve intact. A terminal closes the writer permanently. */
qfli_toolchain_request_status qfli_toolchain_events_init(
    qfli_toolchain_event_writer *writer, int fd,
    const qfli_toolchain_request *request);
qfli_toolchain_request_status qfli_toolchain_events_write_accepted(
    qfli_toolchain_event_writer *writer,
    const qfli_toolchain_request *request);
qfli_toolchain_request_status qfli_toolchain_events_write_text(
    qfli_toolchain_event_writer *writer, const char *event,
    const unsigned char *text, size_t length);
qfli_toolchain_request_status qfli_toolchain_events_finish_text(
    qfli_toolchain_event_writer *writer, const char *event);
qfli_toolchain_request_status qfli_toolchain_events_write_artifact(
    qfli_toolchain_event_writer *writer, const qfli_toolchain_artifact *artifact);
qfli_toolchain_request_status qfli_toolchain_events_write_done(
    qfli_toolchain_event_writer *writer, int exit_code, bool output_truncated);
qfli_toolchain_request_status qfli_toolchain_events_write_error(
    qfli_toolchain_event_writer *writer, const char *code,
    const unsigned char *text, size_t length, int exit_code,
    bool output_truncated);

#endif
