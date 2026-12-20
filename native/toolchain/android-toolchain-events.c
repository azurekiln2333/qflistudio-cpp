#include "android-toolchain-events.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define QFLI_EVENT_TEXT_STREAM_NONE 0
#define QFLI_EVENT_TEXT_STREAM_STDOUT 1
#define QFLI_EVENT_TEXT_STREAM_STDERR 2

/* Text frames may not consume the last artifact/terminal bytes or slots. */
#define QFLI_EVENT_TEXT_BUDGET_BYTES                                   \
    (QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES -                        \
     QFLI_TOOLCHAIN_EVENT_ARTIFACT_RESERVE_BYTES -                       \
     QFLI_TOOLCHAIN_EVENT_TERMINAL_RESERVE_BYTES)
#define QFLI_EVENT_TEXT_SLOT_RESERVE 2u
static const unsigned char k_replacement[] = {0xef, 0xbf, 0xbd};

/* Exactly the closed revision-1 diagnostic token set. */
static const char *const k_known_codes[] = {
    "bad_request",
    "unsupported_action",
    "unsupported_language",
    "manifest_invalid",
    "signature_mismatch",
    "package_changed",
    "abi_unsupported",
    "toolchain_unavailable",
    "busy",
    "payload_too_large",
    "payload_integrity",
    "insufficient_space",
    "compile_failed",
    "run_failed",
    "output_limit",
    "protocol_error",
    "timeout",
    "cancelled",
    "internal",
};

typedef enum {
    QFLI_EVENT_FRAME_CONTROL,
    QFLI_EVENT_FRAME_TEXT,
    QFLI_EVENT_FRAME_ARTIFACT,
    QFLI_EVENT_FRAME_TERMINAL
} qfli_event_frame_kind;

static int event_stream_id(const char *event) {
    if (event == NULL) return QFLI_EVENT_TEXT_STREAM_NONE;
    if (strcmp(event, "stdout") == 0) return QFLI_EVENT_TEXT_STREAM_STDOUT;
    if (strcmp(event, "stderr") == 0) return QFLI_EVENT_TEXT_STREAM_STDERR;
    return QFLI_EVENT_TEXT_STREAM_NONE;
}

static const char *event_name(int pending_event) {
    return pending_event == QFLI_EVENT_TEXT_STREAM_STDERR ? "stderr" : "stdout";
}

/* Bounded descriptor fields from the frozen contract; rejecting oversize text
 * keeps one artifact frame far below the 64 KiB line and makes the reserved
 * artifact capacity meaningful. */
static bool bounded_field(const char *text, size_t maximum) {
    if (text == NULL) return false;
    const size_t length = strlen(text);
    return length > 0 && length <= maximum;
}

/* Amendment 4's opaque identifiers are decoded ASCII, not path or token
 * grammars. The C-string boundary is intentional: callers cannot represent
 * an embedded NUL through this private API, while every byte before the
 * terminator must remain in the printable ASCII range. */
static bool opaque_ascii_id(const char *text) {
    if (text == NULL) return false;
    for (size_t i = 0; i < 64u; ++i) {
        const unsigned char byte = (unsigned char)text[i];
        if (byte == 0u) return i != 0u;
        if (byte < 0x21u || byte > 0x7eu) return false;
    }
    return text[64] == '\0';
}

static bool known_code(const char *code) {
    for (size_t i = 0; i < sizeof(k_known_codes) / sizeof(k_known_codes[0]); ++i) {
        if (strcmp(code, k_known_codes[i]) == 0) return true;
    }
    return false;
}

static bool append_raw(char *buffer, size_t capacity, size_t *length,
                       const unsigned char *bytes, size_t count) {
    if (*length > capacity || count > capacity - *length) return false;
    memcpy(buffer + *length, bytes, count);
    *length += count;
    return true;
}

/* Strict scalar decoder over a possibly incomplete buffer. A truncated
 * sequence reports incomplete=true when the caller asks about it. */
static bool decode_utf8(const unsigned char *bytes, size_t length,
                        uint32_t *codepoint, size_t *width, bool *incomplete) {
    if (incomplete != NULL) *incomplete = false;
    if (length == 0) return false;
    const unsigned char first = bytes[0];
    if (first < 0x80u) {
        *codepoint = first;
        *width = 1u;
        return true;
    }
    size_t count;
    uint32_t value;
    uint32_t minimum;
    if (first >= 0xc2u && first <= 0xdfu) {
        count = 2u;
        value = first & 0x1fu;
        minimum = 0x80u;
    } else if (first >= 0xe0u && first <= 0xefu) {
        count = 3u;
        value = first & 0x0fu;
        minimum = 0x800u;
    } else if (first >= 0xf0u && first <= 0xf4u) {
        count = 4u;
        value = first & 0x07u;
        minimum = 0x10000u;
    } else {
        return false;
    }
    for (size_t i = 1u; i < count; ++i) {
        if (i >= length) {
            if (incomplete != NULL) *incomplete = true;
            *width = count;
            return false;
        }
        if ((bytes[i] & 0xc0u) != 0x80u) return false;
        value = (value << 6) | (bytes[i] & 0x3fu);
    }
    if (value < minimum || value > 0x10ffffu ||
        (value >= 0xd800u && value <= 0xdfffu)) return false;
    *codepoint = value;
    *width = count;
    return true;
}

static bool append_escaped(char *buffer, size_t capacity, size_t *length,
                           uint32_t codepoint) {
    if (codepoint >= 0x20u && codepoint != '"' && codepoint != '\\') {
        unsigned char utf8[4];
        size_t width = 0;
        if (codepoint < 0x80u) {
            utf8[width++] = (unsigned char)codepoint;
        } else if (codepoint < 0x800u) {
            utf8[width++] = (unsigned char)(0xc0u | (codepoint >> 6));
            utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
        } else if (codepoint < 0x10000u) {
            utf8[width++] = (unsigned char)(0xe0u | (codepoint >> 12));
            utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
            utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
        } else {
            utf8[width++] = (unsigned char)(0xf0u | (codepoint >> 18));
            utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 12) & 0x3fu));
            utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
            utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
        }
        return append_raw(buffer, capacity, length, utf8, width);
    }
    const char *escape = NULL;
    switch (codepoint) {
        case '\b': escape = "\\b"; break;
        case '\f': escape = "\\f"; break;
        case '\n': escape = "\\n"; break;
        case '\r': escape = "\\r"; break;
        case '\t': escape = "\\t"; break;
        case '"': escape = "\\\""; break;
        case '\\': escape = "\\\\"; break;
        default: break;
    }
    if (escape != NULL) {
        return append_raw(buffer, capacity, length,
                          (const unsigned char *)escape, 2u);
    }
    const int written = snprintf(buffer + *length, capacity - *length,
                                 "\\u%04x", (unsigned)codepoint);
    if (written != 6 || (size_t)written >= capacity - *length) return false;
    *length += 6u;
    return true;
}

/* JSON-escapes UTF-8 that the incremental filter already normalized. An
 * isolated invalid byte still becomes one replacement and is never dropped. */
static bool append_json_string(char *buffer, size_t capacity, size_t *length,
                               const unsigned char *text, size_t text_length) {
    if (*length >= capacity || capacity - *length < 2u) return false;
    buffer[(*length)++] = '"';
    size_t i = 0;
    while (i < text_length) {
        uint32_t codepoint;
        size_t width = 0;
        if (!decode_utf8(text + i, text_length - i, &codepoint, &width, NULL)) {
            ++i;
            if (!append_raw(buffer, capacity, length, k_replacement,
                            sizeof(k_replacement))) return false;
            continue;
        }
        if (!append_escaped(buffer, capacity, length, codepoint)) return false;
        i += width;
    }
    if (*length >= capacity) return false;
    buffer[(*length)++] = '"';
    return true;
}

static bool append_json_key(char *buffer, size_t capacity, size_t *length,
                            const char *key) {
    return append_json_string(buffer, capacity, length,
                              (const unsigned char *)key, strlen(key));
}

static bool append_json_field(char *buffer, size_t capacity, size_t *length,
                              const char *key, const char *value) {
    return append_json_key(buffer, capacity, length, key) &&
           append_raw(buffer, capacity, length, (const unsigned char *)":", 1u) &&
           append_json_string(buffer, capacity, length,
                              (const unsigned char *)value, strlen(value));
}

static bool append_prefix(char *buffer, size_t capacity, size_t *length,
                          const char *event,
                          const qfli_toolchain_event_writer *writer) {
    const int written = snprintf(buffer + *length, capacity - *length,
                                 "{\"protocol\":\"qfli-toolchain/1\",\"sessionId\":\"%s\",\"seq\":%llu,\"event\":",
                                 writer->session_id,
                                 (unsigned long long)(writer->sequence + 1u));
    if (written < 0 || (size_t)written >= capacity - *length) return false;
    *length += (size_t)written;
    return append_json_key(buffer, capacity, length, event);
}

static bool text_frame_fits(const qfli_toolchain_event_writer *writer,
                            size_t length) {
    /* This frame plus one artifact and one terminal slot must still fit. */
    if (writer->event_count + 1u + QFLI_EVENT_TEXT_SLOT_RESERVE >
        QFLI_TOOLCHAIN_EVENT_MAX_COUNT) return false;
    if (writer->serialized_bytes >= QFLI_EVENT_TEXT_BUDGET_BYTES) return false;
    return length + 1u <= QFLI_EVENT_TEXT_BUDGET_BYTES - writer->serialized_bytes;
}

static bool artifact_frame_fits(const qfli_toolchain_event_writer *writer,
                                size_t length) {
    if (writer->event_count + 1u >= QFLI_TOOLCHAIN_EVENT_MAX_COUNT) return false;
    if (writer->serialized_bytes + QFLI_TOOLCHAIN_EVENT_TERMINAL_RESERVE_BYTES >=
        QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES) return false;
    return length + 1u <= QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES -
                              QFLI_TOOLCHAIN_EVENT_TERMINAL_RESERVE_BYTES -
                              writer->serialized_bytes;
}

static bool plain_frame_fits(const qfli_toolchain_event_writer *writer,
                             size_t length) {
    if (writer->event_count >= QFLI_TOOLCHAIN_EVENT_MAX_COUNT) return false;
    if (writer->serialized_bytes >=
        QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES) return false;
    return length + 1u <=
           QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES - writer->serialized_bytes;
}

static bool frame_fits(const qfli_toolchain_event_writer *writer, size_t length,
                       qfli_event_frame_kind kind) {
    switch (kind) {
        case QFLI_EVENT_FRAME_TEXT: return text_frame_fits(writer, length);
        case QFLI_EVENT_FRAME_ARTIFACT: return artifact_frame_fits(writer, length);
        case QFLI_EVENT_FRAME_CONTROL: return plain_frame_fits(writer, length);
        case QFLI_EVENT_FRAME_TERMINAL: return plain_frame_fits(writer, length);
    }
    return false;
}

/* length is the serialized frame without its LF; the LF is admitted too. */
static qfli_toolchain_request_status write_line(
    qfli_toolchain_event_writer *writer, const char *line, size_t length,
    qfli_event_frame_kind kind) {
    if (writer == NULL || writer->fd < 0 || writer->terminal) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    if (length == 0 || length + 1u > QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    if (!frame_fits(writer, length, kind)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    size_t written = 0;
    while (written < length) {
        const ssize_t count = write(writer->fd, line + written, length - written);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return QFLI_TOOLCHAIN_REQUEST_WRITE_FAILED;
        written += (size_t)count;
    }
    const char newline = '\n';
    while (true) {
        const ssize_t count = write(writer->fd, &newline, 1u);
        if (count < 0 && errno == EINTR) continue;
        if (count != 1) return QFLI_TOOLCHAIN_REQUEST_WRITE_FAILED;
        break;
    }
    writer->serialized_bytes += length + 1u;
    ++writer->event_count;
    writer->sequence++;
    if (kind == QFLI_EVENT_FRAME_TERMINAL) writer->terminal = true;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_utf8_stream *stream_state(
    qfli_toolchain_event_writer *writer, int stream_id) {
    return stream_id == QFLI_EVENT_TEXT_STREAM_STDERR ? &writer->stderr_stream
                                                      : &writer->stdout_stream;
}

/* Encodes one normalized scalar into the pending chunk, never splitting it. */
static bool append_scalar(qfli_toolchain_event_writer *writer, uint32_t codepoint) {
    unsigned char utf8[4];
    size_t width = 0;
    if (codepoint < 0x80u) {
        utf8[width++] = (unsigned char)codepoint;
    } else if (codepoint < 0x800u) {
        utf8[width++] = (unsigned char)(0xc0u | (codepoint >> 6));
        utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    } else if (codepoint < 0x10000u) {
        utf8[width++] = (unsigned char)(0xe0u | (codepoint >> 12));
        utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
        utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    } else {
        utf8[width++] = (unsigned char)(0xf0u | (codepoint >> 18));
        utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 12) & 0x3fu));
        utf8[width++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
        utf8[width++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    }
    if (width > QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES - writer->text_length) {
        return false;
    }
    memcpy(writer->text + writer->text_length, utf8, width);
    writer->text_length += width;
    return true;
}

static qfli_toolchain_request_status flush_text_frame(
    qfli_toolchain_event_writer *writer) {
    if (!writer->pending_event || writer->text_length == 0) {
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    const char *event = event_name(writer->pending_event);
    char line[QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES];
    size_t used = 0;
    if (!append_prefix(line, sizeof(line), &used, event, writer) ||
        !append_raw(line, sizeof(line), &used,
                    (const unsigned char *)",\"text\":", 8u) ||
        !append_json_string(line, sizeof(line), &used, writer->text,
                            writer->text_length) ||
        used + 1u > sizeof(line)) {
        writer->text_length = 0;
        writer->text_exhausted = true;
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    line[used++] = '}';
    if (!text_frame_fits(writer, used)) {
        /* Transport text budget exhausted: drop this chunk and permanently
         * refuse further text so artifact/terminal frames stay possible. */
        writer->text_length = 0;
        writer->text_exhausted = true;
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    const qfli_toolchain_request_status status =
        write_line(writer, line, used, QFLI_EVENT_FRAME_TEXT);
    if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
        writer->text_length = 0;
        writer->text_exhausted = true;
        return status;
    }
    if (status == QFLI_TOOLCHAIN_REQUEST_OK) writer->text_length = 0;
    return status;
}

static qfli_toolchain_request_status emit_scalar(
    qfli_toolchain_event_writer *writer, uint32_t codepoint) {
    if (append_scalar(writer, codepoint)) return QFLI_TOOLCHAIN_REQUEST_OK;
    const qfli_toolchain_request_status status = flush_text_frame(writer);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    if (!append_scalar(writer, codepoint)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

/* Pending text always precedes an artifact or terminal. Any scalar still
 * incomplete at terminal time is replaced once, deterministically, and the
 * pending chunk is flushed, so a caller that skips finish_text still cannot
 * lose a valid prefix.
 *
 * Dropping text here never blocks the artifact or terminal frame. A drop is
 * never silent: flush_text_frame sets writer->text_exhausted, which the
 * terminal writers OR into outputTruncated. */
static qfli_toolchain_request_status flush_text_before_terminal(
    qfli_toolchain_event_writer *writer) {
    qfli_toolchain_request_status status = flush_text_frame(writer);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK &&
        status != QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
        return status;
    }
    if (writer->text_exhausted) return QFLI_TOOLCHAIN_REQUEST_OK;
    for (int stream_id = QFLI_EVENT_TEXT_STREAM_STDOUT;
         stream_id <= QFLI_EVENT_TEXT_STREAM_STDERR; ++stream_id) {
        qfli_toolchain_utf8_stream *stream = stream_state(writer, stream_id);
        if (stream->length == 0) continue;
        stream->length = 0;
        stream->expected = 0;
        writer->pending_event = stream_id;
        status = emit_scalar(writer, 0xfffdu);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) {
            return status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED
                       ? QFLI_TOOLCHAIN_REQUEST_OK
                       : status;
        }
        status = flush_text_frame(writer);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) {
            return status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED
                       ? QFLI_TOOLCHAIN_REQUEST_OK
                       : status;
        }
    }
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

/* Feeds one raw byte through the per-stream incremental UTF-8 filter.
 * Incomplete scalars stay pending across calls and are resolved at EOF.
 * Replacement is deterministic: an invalid lead byte, a bad continuation
 * byte, or a completed sequence that fails the strict checks (overlong,
 * surrogate, >U+10FFFF) each emit exactly one U+FFFD. A byte rejected as a
 * continuation is re-examined as a potential lead, so no input byte is
 * silently dropped. */
static qfli_toolchain_request_status normalize_byte(
    qfli_toolchain_event_writer *writer, int stream_id, unsigned char byte) {
    qfli_toolchain_utf8_stream *stream = stream_state(writer, stream_id);
    qfli_toolchain_request_status status;
    for (;;) {
        if (stream->length == 0) {
            size_t expected;
            if (byte < 0x80u) {
                return emit_scalar(writer, byte);
            } else if (byte >= 0xc2u && byte <= 0xdfu) {
                expected = 2u;
            } else if (byte >= 0xe0u && byte <= 0xefu) {
                expected = 3u;
            } else if (byte >= 0xf0u && byte <= 0xf4u) {
                expected = 4u;
            } else {
                return emit_scalar(writer, 0xfffdu);
            }
            stream->bytes[0] = byte;
            stream->length = 1u;
            stream->expected = expected;
            return QFLI_TOOLCHAIN_REQUEST_OK;
        }
        if ((byte & 0xc0u) != 0x80u) {
            stream->length = 0;
            stream->expected = 0;
            status = emit_scalar(writer, 0xfffdu);
            if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
            continue;
        }
        stream->bytes[stream->length++] = byte;
        if (stream->length < stream->expected) {
            return QFLI_TOOLCHAIN_REQUEST_OK;
        }
        uint32_t codepoint;
        size_t width = 0;
        bool incomplete = false;
        const size_t expected = stream->expected;
        const bool valid = decode_utf8(stream->bytes, stream->length,
                                       &codepoint, &width, &incomplete);
        stream->length = 0;
        stream->expected = 0;
        if (!valid) return emit_scalar(writer, 0xfffdu);
        if (incomplete || width != expected) {
            return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
        }
        return emit_scalar(writer, codepoint);
    }
}

qfli_toolchain_request_status qfli_toolchain_events_init(
    qfli_toolchain_event_writer *writer, int fd,
    const qfli_toolchain_request *request) {
    if (writer == NULL || request == NULL || fd < 0 ||
        request->session_id == NULL || strlen(request->session_id) != 32u) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    memset(writer, 0, sizeof(*writer));
    writer->fd = fd;
    memcpy(writer->session_id, request->session_id, 32u);
    writer->session_id[32] = '\0';
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

qfli_toolchain_request_status qfli_toolchain_events_write_accepted(
    qfli_toolchain_event_writer *writer,
    const qfli_toolchain_request *request) {
    if (writer == NULL || request == NULL || writer->accepted ||
        writer->sequence != 0u) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    /* The request parser validated the decoded lease. Preserve every legal
     * amendment-5 package name, including names above the old 128-byte cap. */
    if (request->package_name == NULL || request->long_version_code == NULL ||
        request->abi == NULL || request->manifest_sha256 == NULL ||
        !bounded_field(request->package_name, 223u) ||
        !bounded_field(request->long_version_code, 20u) ||
        !bounded_field(request->abi, 16u) ||
        !bounded_field(request->manifest_sha256, 64u) ||
        strlen(request->manifest_sha256) != 64u) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    char line[QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES];
    size_t length = 0;
    if (!append_prefix(line, sizeof(line), &length, "accepted", writer) ||
        !append_raw(line, sizeof(line), &length,
                    (const unsigned char *)",\"lease\":{", 10u) ||
        !append_json_field(line, sizeof(line), &length, "packageName",
                           request->package_name) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "longVersionCode",
                           request->long_version_code) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "abi", request->abi) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "manifestSha256",
                           request->manifest_sha256) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)"}}", 2u)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    const qfli_toolchain_request_status status =
        write_line(writer, line, length, QFLI_EVENT_FRAME_CONTROL);
    if (status == QFLI_TOOLCHAIN_REQUEST_OK) writer->accepted = true;
    return status;
}

qfli_toolchain_request_status qfli_toolchain_events_write_text(
    qfli_toolchain_event_writer *writer, const char *event,
    const unsigned char *text, size_t length) {
    const int stream_id = event_stream_id(event);
    if (writer == NULL || !writer->accepted || writer->terminal ||
        stream_id == QFLI_EVENT_TEXT_STREAM_NONE ||
        (text == NULL && length != 0)) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    if (length == 0) return QFLI_TOOLCHAIN_REQUEST_OK;
    /* One call carries at most one chunk, per the frozen 4096-byte text frame
     * rule; the driver splits larger reads before calling. */
    if (length > QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    /* Sticky exhaustion: the transport text budget is spent, so further text
     * is refused immediately and never buffered. */
    if (writer->text_exhausted) return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    if (writer->serialized_bytes >= QFLI_EVENT_TEXT_BUDGET_BYTES) {
        writer->text_exhausted = true;
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    qfli_toolchain_request_status status = QFLI_TOOLCHAIN_REQUEST_OK;
    if (writer->pending_event != QFLI_EVENT_TEXT_STREAM_NONE &&
        writer->pending_event != stream_id) {
        status = flush_text_frame(writer);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    }
    writer->pending_event = stream_id;
    for (size_t i = 0; i < length; ++i) {
        status = normalize_byte(writer, stream_id, text[i]);
        if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
            /* The chunk was dropped; keep the stream consistent and stop. */
            writer->pending_event = QFLI_EVENT_TEXT_STREAM_NONE;
            writer->text_length = 0;
            qfli_toolchain_utf8_stream *pending = stream_state(writer, stream_id);
            pending->length = 0;
            pending->expected = 0;
            return status;
        }
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    }
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

qfli_toolchain_request_status qfli_toolchain_events_finish_text(
    qfli_toolchain_event_writer *writer, const char *event) {
    const int stream_id = event_stream_id(event);
    if (writer == NULL || !writer->accepted || writer->terminal ||
        stream_id == QFLI_EVENT_TEXT_STREAM_NONE) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    qfli_toolchain_request_status status = QFLI_TOOLCHAIN_REQUEST_OK;
    if (writer->pending_event != QFLI_EVENT_TEXT_STREAM_NONE &&
        writer->pending_event != stream_id) {
        status = flush_text_frame(writer);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    }
    qfli_toolchain_utf8_stream *stream = stream_state(writer, stream_id);
    if (stream->length != 0) {
        stream->length = 0;
        stream->expected = 0;
        writer->pending_event = stream_id;
        status = emit_scalar(writer, 0xfffdu);
        if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
            /* The replacement scalar could not be buffered. The text is lost,
             * so report it rather than returning OK silently; the drop is also
             * recorded in text_exhausted and surfaces in the terminal frame. */
            writer->text_length = 0;
            writer->text_exhausted = true;
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    }
    return flush_text_frame(writer);
}

qfli_toolchain_request_status qfli_toolchain_events_write_artifact(
    qfli_toolchain_event_writer *writer, const qfli_toolchain_artifact *artifact) {
    if (writer == NULL || artifact == NULL || !writer->accepted ||
        writer->terminal || artifact->id == NULL || artifact->path == NULL ||
        artifact->type == NULL || artifact->sha256 == NULL ||
        artifact->abi == NULL || artifact->run_mode == NULL) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    if (!opaque_ascii_id(artifact->id) ||
        !bounded_field(artifact->path, 240u) ||
        !bounded_field(artifact->type, 48u) ||
        !bounded_field(artifact->sha256, 64u) ||
        strlen(artifact->sha256) != 64u ||
        !bounded_field(artifact->abi, 16u) ||
        !bounded_field(artifact->run_mode, 32u)) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    qfli_toolchain_request_status status = flush_text_before_terminal(writer);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    char line[QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES];
    size_t length = 0;
    char size_text[24];
    const int size_written = snprintf(size_text, sizeof(size_text), "%llu",
                                      (unsigned long long)artifact->size);
    if (size_written <= 0 || (size_t)size_written >= sizeof(size_text)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    if (!append_prefix(line, sizeof(line), &length, "artifact", writer) ||
        !append_raw(line, sizeof(line), &length,
                    (const unsigned char *)",\"artifact\":{", 13u) ||
        !append_json_field(line, sizeof(line), &length, "id", artifact->id) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "path", artifact->path) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "type", artifact->type) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_key(line, sizeof(line), &length, "size") ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)":", 1u) ||
        !append_raw(line, sizeof(line), &length,
                    (const unsigned char *)size_text, (size_t)size_written) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "sha256",
                           artifact->sha256) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "abi", artifact->abi) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)",", 1u) ||
        !append_json_field(line, sizeof(line), &length, "runMode",
                           artifact->run_mode) ||
        !append_raw(line, sizeof(line), &length, (const unsigned char *)"}}", 2u)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    return write_line(writer, line, length, QFLI_EVENT_FRAME_ARTIFACT);
}

qfli_toolchain_request_status qfli_toolchain_events_write_done(
    qfli_toolchain_event_writer *writer, int exit_code, bool output_truncated) {
    if (writer == NULL || !writer->accepted || writer->terminal ||
        exit_code < 0 || exit_code > 255) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    qfli_toolchain_request_status status = flush_text_before_terminal(writer);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    char line[QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES];
    size_t length = 0;
    if (!append_prefix(line, sizeof(line), &length, "done", writer)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    /* The writer drops text that cannot fit the transport budget. That loss is
     * writer-observed, so the terminal must never report it as untruncated. */
    const bool truncated = output_truncated || writer->text_exhausted;
    const int written = snprintf(line + length, sizeof(line) - length,
                                 ",\"exitCode\":%d,\"outputTruncated\":%s}",
                                 exit_code, truncated ? "true" : "false");
    if (written < 0 || (size_t)written >= sizeof(line) - length) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    length += (size_t)written;
    return write_line(writer, line, length, QFLI_EVENT_FRAME_TERMINAL);
}

qfli_toolchain_request_status qfli_toolchain_events_write_error(
    qfli_toolchain_event_writer *writer, const char *code,
    const unsigned char *text, size_t length, int exit_code,
    bool output_truncated) {
    if (writer == NULL || !writer->accepted || writer->terminal || code == NULL ||
        (text == NULL && length != 0) ||
        length > QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES ||
        exit_code < 1 || exit_code > 255 || !known_code(code)) {
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    qfli_toolchain_request_status status = flush_text_before_terminal(writer);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    char line[QFLI_TOOLCHAIN_EVENT_MAX_LINE_BYTES];
    size_t used = 0;
    if (!append_prefix(line, sizeof(line), &used, "error", writer) ||
        !append_raw(line, sizeof(line), &used,
                    (const unsigned char *)",\"code\":", 8u) ||
        !append_json_string(line, sizeof(line), &used,
                            (const unsigned char *)code, strlen(code)) ||
        !append_raw(line, sizeof(line), &used,
                    (const unsigned char *)",\"text\":", 8u) ||
        !append_json_string(line, sizeof(line), &used, text, length)) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    /* Same rule as write_done: writer-observed text loss is truncation. */
    const bool truncated = output_truncated || writer->text_exhausted;
    const int written = snprintf(line + used, sizeof(line) - used,
                                 ",\"exitCode\":%d,\"outputTruncated\":%s}",
                                 exit_code, truncated ? "true" : "false");
    if (written < 0 || (size_t)written >= sizeof(line) - used) {
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    used += (size_t)written;
    return write_line(writer, line, used, QFLI_EVENT_FRAME_TERMINAL);
}
