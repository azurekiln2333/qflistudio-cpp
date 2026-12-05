/* Hosted utility tests only. This is not the action driver or its CLI.
 * Link the actual production request/event sources; never ship this executable.
 */
#define _POSIX_C_SOURCE 200809L
#include "android-toolchain-request.h"
#include "android-toolchain-events.h"

#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define TRANSPORT_LIMIT (1024u * 1024u)
#define EVENT_LIMIT 8192u
#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "harness assertion at line %d\n", __LINE__); \
        return 1; \
    } \
} while (0)

static qfli_toolchain_request fixture_request(void) {
    qfli_toolchain_request request = {0};
    request.protocol = "qfli-toolchain/1";
    request.session_id = "0123456789abcdef0123456789abcdef";
    request.package_name = "com.azurekiln.qfli.cpp.toolchain";
    request.long_version_code = "1";
    request.abi = "x86_64";
    request.manifest_sha256 =
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    return request;
}

static int read_input(unsigned char **bytes, size_t *length) {
    const size_t capacity = QFLI_TOOLCHAIN_REQUEST_MAX_BYTES + 1u;
    *bytes = malloc(capacity);
    if (*bytes == NULL) return 1;
    *length = 0;
    while (*length < capacity) {
        const ssize_t count = read(STDIN_FILENO, *bytes + *length,
                                   capacity - *length);
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) { free(*bytes); *bytes = NULL; return 1; }
        if (count == 0) break;
        *length += (size_t)count;
    }
    return 0;
}

static void print_hex(const char *label, const char *text, size_t length) {
    fprintf(stderr, "%s=", label);
    for (size_t i = 0; i < length; ++i) {
        fprintf(stderr, "%02x", (unsigned)(unsigned char)text[i]);
    }
    fputc('\n', stderr);
}

static void inspect_strings(const qfli_toolchain_request *request) {
    static const char *const fields[] = {
        "action", "language", "projectRoot", "entry", "outputDir", "assetsRoot"
    };
    for (size_t i = 0; i < sizeof(fields) / sizeof(fields[0]); ++i) {
        size_t length = 0;
        const char *text = qfli_toolchain_request_string(
            qfli_toolchain_request_object_get(request->root, fields[i]), &length);
        if (text != NULL) print_hex(fields[i], text, length);
    }
    const qfli_toolchain_request_value *args =
        qfli_toolchain_request_object_get(request->root, "argv");
    for (size_t i = 0; i < qfli_toolchain_request_array_size(args); ++i) {
        size_t length = 0;
        const char *text = qfli_toolchain_request_string(
            qfli_toolchain_request_array_at(args, i), &length);
        if (text != NULL) {
            char label[48];
            (void)snprintf(label, sizeof(label), "argv.%zu", i);
            print_hex(label, text, length);
        }
    }
}

static const char *request_status_name(qfli_toolchain_request_status status) {
    switch (status) {
        case QFLI_TOOLCHAIN_REQUEST_OK: return "ok";
        case QFLI_TOOLCHAIN_REQUEST_NON_INTEGER: return "non_integer";
        case QFLI_TOOLCHAIN_REQUEST_INTEGER_RANGE: return "integer_range";
        case QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED: return "limit_exceeded";
        case QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE: return "wrong_type";
        case QFLI_TOOLCHAIN_REQUEST_UNKNOWN_KEY: return "unknown_key";
        case QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN: return "invalid_token";
        case QFLI_TOOLCHAIN_REQUEST_INVALID_PATH: return "invalid_path";
        default: return "other";
    }
}

static int request_case(const char *path, bool null_error) {
    qfli_toolchain_request_document document = {0};
    qfli_toolchain_request_error error = {0};
    qfli_toolchain_request_status status;
    if (path != NULL) {
        status = qfli_toolchain_request_read_owned_file(path, &document, &error);
    } else {
        unsigned char *bytes = NULL;
        size_t length = 0;
        CHECK(read_input(&bytes, &length) == 0);
        status = qfli_toolchain_request_parse(bytes, length, &document,
                                               null_error ? NULL : &error);
        free(bytes);
    }
    fprintf(stderr, "request_status=%d\n", (int)status);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) {
        qfli_toolchain_request_destroy(&document);
        return 2;
    }
    inspect_strings(&document.request);
    qfli_toolchain_event_writer writer;
    CHECK(qfli_toolchain_events_init(&writer, STDOUT_FILENO, &document.request) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    CHECK(qfli_toolchain_events_write_accepted(&writer, &document.request) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    const qfli_toolchain_request_semantics semantics =
        qfli_toolchain_request_validate(&document, null_error ? NULL : &error);
    fprintf(stderr, "semantic_status=%s\n",
            null_error ? "unreported" : request_status_name(error.status));
    if (semantics == QFLI_TOOLCHAIN_REQUEST_SEMANTICS_BAD_REQUEST) {
        static const unsigned char text[] = "bad_request";
        CHECK(qfli_toolchain_events_write_error(&writer, "bad_request", text,
              sizeof(text) - 1u, 2, false) == QFLI_TOOLCHAIN_REQUEST_OK);
        qfli_toolchain_request_destroy(&document);
        return 2;
    }
    if (semantics == QFLI_TOOLCHAIN_REQUEST_SEMANTICS_INTERNAL) {
        static const unsigned char text[] = "internal";
        CHECK(qfli_toolchain_events_write_error(&writer, "internal", text,
              sizeof(text) - 1u, 70, false) == QFLI_TOOLCHAIN_REQUEST_OK);
        qfli_toolchain_request_destroy(&document);
        return 70;
    }
    CHECK(semantics == QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK);
    CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    qfli_toolchain_request_destroy(&document);
    return 0;
}

static int null_error_arguments_case(void) {
    qfli_toolchain_request_document document = {0};
    CHECK(qfli_toolchain_request_parse(NULL, 0u, &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
    qfli_toolchain_request_destroy(&document);
    unsigned char oversized[QFLI_TOOLCHAIN_REQUEST_MAX_BYTES + 1u] = {0};
    CHECK(qfli_toolchain_request_parse(oversized, sizeof(oversized), &document,
                                      NULL) == QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
    qfli_toolchain_request_destroy(&document);
    CHECK(qfli_toolchain_request_parse((const unsigned char *)"{", 1u,
                                      &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
    qfli_toolchain_request_destroy(&document);
    unsigned char *bytes = NULL;
    size_t length = 0;
    CHECK(read_input(&bytes, &length) == 0);
    CHECK(qfli_toolchain_request_parse(bytes, length, &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    qfli_toolchain_request_destroy(&document);
    CHECK(qfli_toolchain_request_parse(bytes, length, &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    CHECK(qfli_toolchain_request_validate(&document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK);
    qfli_toolchain_request_destroy(&document);
    free(bytes);
    return 0;
}

static int owned_null_error_case(const char *path) {
    qfli_toolchain_request_document document = {0};
    CHECK(qfli_toolchain_request_read_owned_file(NULL, &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
    qfli_toolchain_request_destroy(&document);
    CHECK(qfli_toolchain_request_read_owned_file(path, &document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_OK);
    CHECK(qfli_toolchain_request_validate(&document, NULL) ==
          QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK);
    qfli_toolchain_request_destroy(&document);
    return 0;
}

static int writer_case(const char *name, const char *argument) {
    qfli_toolchain_request request = fixture_request();
    qfli_toolchain_event_writer writer;
    CHECK(qfli_toolchain_events_init(&writer, STDOUT_FILENO, &request) ==
          QFLI_TOOLCHAIN_REQUEST_OK);

    if (strcmp(name, "budget") == 0 || strcmp(name, "count") == 0) {
        char *end = NULL;
        CHECK(argument != NULL);
        errno = 0;
        const unsigned long remaining = strtoul(argument, &end, 10);
        CHECK(errno == 0 && end != argument && *end == '\0');
        CHECK(remaining <= TRANSPORT_LIMIT);
        writer.accepted = true;
        writer.sequence = 1u;
        writer.event_count = 1u;
        if (strcmp(name, "budget") == 0) {
            writer.serialized_bytes = TRANSPORT_LIMIT - (size_t)remaining;
        } else {
            CHECK(remaining <= EVENT_LIMIT);
            writer.event_count = EVENT_LIMIT - (size_t)remaining;
        }
        const size_t before_bytes = writer.serialized_bytes;
        const size_t before_count = writer.event_count;
        const qfli_toolchain_request_status status =
            qfli_toolchain_events_write_done(&writer, 0, false);
        fprintf(stderr, "writer_status=%d\nbytes_before=%zu\nbytes_after=%zu\n"
                        "count_before=%zu\ncount_after=%zu\n",
                (int)status, before_bytes, writer.serialized_bytes,
                before_count, writer.event_count);
        return status == QFLI_TOOLCHAIN_REQUEST_OK ? 0 : 2;
    }

    CHECK(qfli_toolchain_events_write_text(&writer, "stdout",
          (const unsigned char *)"premature", 9u) != QFLI_TOOLCHAIN_REQUEST_OK);
    CHECK(qfli_toolchain_events_write_accepted(&writer, &request) ==
          QFLI_TOOLCHAIN_REQUEST_OK);

    if (strcmp(name, "chunk-boundary") == 0 || strcmp(name, "chunk-overflow") == 0) {
        unsigned char chunk[QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES + 1u];
        memset(chunk, 'x', sizeof(chunk));
        const size_t length = strcmp(name, "chunk-boundary") == 0
                                  ? QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES
                                  : sizeof(chunk);
        const qfli_toolchain_request_status status =
            qfli_toolchain_events_write_text(&writer, "stdout", chunk, length);
        if (length == QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES) {
            CHECK(status == QFLI_TOOLCHAIN_REQUEST_OK);
        } else {
            CHECK(status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        }
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "finish-loss") == 0 || strcmp(name, "done-loss") == 0 ||
        strcmp(name, "error-loss") == 0) {
        static const unsigned char buffered[] = "last-buffered-text\xe2\x82";
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", buffered,
                                               sizeof(buffered) - 1u) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        writer.serialized_bytes =
            QFLI_TOOLCHAIN_EVENT_MAX_SERIALIZED_BYTES -
            QFLI_TOOLCHAIN_EVENT_ARTIFACT_RESERVE_BYTES -
            QFLI_TOOLCHAIN_EVENT_TERMINAL_RESERVE_BYTES - 1u;
        if (strcmp(name, "finish-loss") == 0) {
            CHECK(qfli_toolchain_events_finish_text(&writer, "stdout") ==
                  QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
            CHECK(writer.text_exhausted && writer.text_length == 0u);
        }
        if (strcmp(name, "error-loss") == 0) {
            static const unsigned char text[] = "output limit";
            CHECK(qfli_toolchain_events_write_error(&writer, "output_limit", text,
                  sizeof(text) - 1u, 2, false) == QFLI_TOOLCHAIN_REQUEST_OK);
            CHECK(writer.text_exhausted);
            return 2;
        }
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(writer.text_exhausted);
        return 0;
    }
    if (strcmp(name, "error-boundary") == 0 || strcmp(name, "error-overflow") == 0) {
        unsigned char text[QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES + 1u];
        memset(text, 'e', sizeof(text));
        const size_t length = strcmp(name, "error-boundary") == 0
                                  ? QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES
                                  : sizeof(text);
        const qfli_toolchain_request_status status =
            qfli_toolchain_events_write_error(&writer, "bad_request", text,
                                               length, 2, false);
        if (length == QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES) {
            CHECK(status == QFLI_TOOLCHAIN_REQUEST_OK);
            return 2;
        }
        CHECK(status == QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }

    if (strcmp(name, "roundtrip") == 0) {
        static const unsigned char out[] =
            "quotes\"\\\t\r\n\n\0" "\xc3\xa9\xe4\xb8\xad\xf0\x9f\x99\x82";
        static const unsigned char err[] = "stderr\r\nlast-without-newline";
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", out,
                                               sizeof(out) - 1u) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_text(&writer, "stderr", err,
                                               sizeof(err) - 1u) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 7, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 7;
    }
    if (strcmp(name, "split-utf8") == 0) {
        static const unsigned char first[] = {0xc3};
        static const unsigned char second[] = {0xa9};
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", first,
                                               sizeof(first)) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", second,
                                               sizeof(second)) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_finish_text(&writer, "stdout") ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "invalid-tail") == 0) {
        static const unsigned char invalid[] = {'A', 0xff, 'B', 0xe2, 0x82};
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", invalid,
                                               sizeof(invalid)) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_finish_text(&writer, "stdout") ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "saturate") == 0) {
        unsigned char chunk[QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES];
        memset(chunk, 'x', sizeof(chunk));
        bool exhausted = false;
        for (size_t i = 0; i < 1024u; ++i) {
            const qfli_toolchain_request_status status =
                qfli_toolchain_events_write_text(&writer, "stdout", chunk,
                                                  sizeof(chunk));
            if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
                exhausted = true;
                break;
            }
            CHECK(status == QFLI_TOOLCHAIN_REQUEST_OK);
        }
        CHECK(exhausted);
        const qfli_toolchain_artifact artifact = {
            "program", "program.so", "native-shared-object", 1u,
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "x86_64", "native-shared-object"
        };
        CHECK(qfli_toolchain_events_write_artifact(&writer, &artifact) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, true) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "error-invalid") == 0) {
        static const unsigned char text[] = "must not be emitted";
        CHECK(qfli_toolchain_events_write_error(&writer, "unknown_code", text,
              sizeof(text) - 1u, 1, false) ==
              QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
        CHECK(qfli_toolchain_events_write_error(&writer,
              "bad_request_bad_request_bad_request_bad_request_bad_request", text,
              sizeof(text) - 1u, 1, false) ==
              QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "artifact-invalid") == 0) {
        static const char control_id[] = { 'c', 'o', 'n', 't', 'r', 'o', 'l',
                                           '\x01', '\0' };
        static const char del_id[] = { 'd', 'e', 'l', '\x7f', '\0' };
        static const char non_ascii_id[] = { 'c', 'a', 'f', '\xc3', '\xa9', '\0' };
        char oversized_id[66];
        memset(oversized_id, 'x', sizeof(oversized_id) - 1u);
        oversized_id[sizeof(oversized_id) - 1u] = '\0';
        const char *const invalid_ids[] = {
            "",
            "has space",
            control_id,
            del_id,
            non_ascii_id,
            oversized_id,
        };
        for (size_t i = 0; i < sizeof(invalid_ids) / sizeof(invalid_ids[0]); ++i) {
            const qfli_toolchain_artifact artifact = {
                invalid_ids[i], "program.so", "native-shared-object", 1u,
                "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                "x86_64", "native-shared-object"
            };
            CHECK(qfli_toolchain_events_write_artifact(&writer, &artifact) ==
                  QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT);
        }
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "artifact-max-id") == 0) {
        char id[65];
        for (size_t i = 0; i < sizeof(id) - 1u; ++i) {
            id[i] = i % 2u == 0u ? '"' : '\\';
        }
        id[sizeof(id) - 1u] = '\0';
        const qfli_toolchain_artifact artifact = {
            id, "program.so", "native-shared-object", 1u,
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "x86_64", "native-shared-object"
        };
        CHECK(qfli_toolchain_events_write_artifact(&writer, &artifact) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "artifact-min-id") == 0) {
        const qfli_toolchain_artifact artifact = {
            "!", "program.so", "native-shared-object", 1u,
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "x86_64", "native-shared-object"
        };
        CHECK(qfli_toolchain_events_write_artifact(&writer, &artifact) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "artifact") == 0) {
        const qfli_toolchain_artifact artifact = {
            "!#$%&'()*+,-./:;<=>?@[\\]^_{}~\"",
            "nested/quote\"-\xc3\xa9.so", "native-shared-object", 17u,
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            "x86_64", "native-shared-object"
        };
        CHECK(qfli_toolchain_events_write_artifact(&writer, &artifact) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "guards") == 0) {
        unsigned char oversized[4097];
        memset(oversized, 'x', sizeof(oversized));
        CHECK(qfli_toolchain_events_write_accepted(&writer, &request) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_text(&writer, "done", oversized, 1u) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", oversized,
                                                sizeof(oversized)) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, -1, false) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 256, false) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_error(&writer, "bad_request",
              (const unsigned char *)"bad", 3u, 0, false) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(writer.sequence == 1u && writer.event_count == 1u && !writer.terminal);
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout",
              (const unsigned char *)"still-open", 10u) == QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 17, true) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        const size_t bytes = writer.serialized_bytes;
        CHECK(qfli_toolchain_events_write_text(&writer, "stderr",
              (const unsigned char *)"late", 4u) != QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_error(&writer, "internal",
              (const unsigned char *)"late", 4u, 1, false) !=
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(writer.serialized_bytes == bytes && writer.sequence == 3u &&
              writer.event_count == 3u && writer.terminal);
        return 17;
    }
    if (strcmp(name, "escaped-chunk") == 0) {
        unsigned char controls[4096];
        memset(controls, 1, sizeof(controls));
        CHECK(qfli_toolchain_events_write_text(&writer, "stdout", controls,
                                                sizeof(controls)) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        CHECK(qfli_toolchain_events_write_done(&writer, 0, false) ==
              QFLI_TOOLCHAIN_REQUEST_OK);
        return 0;
    }
    if (strcmp(name, "error") == 0) {
        static const unsigned char text[] = "bad \"input\"\n\xc3\xa9";
        CHECK(qfli_toolchain_events_write_error(&writer, "bad_request", text,
              sizeof(text) - 1u, 2, false) == QFLI_TOOLCHAIN_REQUEST_OK);
        return 2;
    }
    fprintf(stderr, "unknown harness case\n");
    return 1;
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "parse") == 0) return request_case(NULL, false);
    if (argc == 2 && strcmp(argv[1], "parse-null-error") == 0) {
        return request_case(NULL, true);
    }
    if (argc == 2 && strcmp(argv[1], "null-error-arguments") == 0) {
        return null_error_arguments_case();
    }
    if (argc == 3 && strcmp(argv[1], "owned") == 0) return request_case(argv[2], false);
    if (argc == 3 && strcmp(argv[1], "owned-null-error") == 0) {
        return owned_null_error_case(argv[2]);
    }
    if ((argc == 3 || argc == 4) && strcmp(argv[1], "events") == 0) {
        return writer_case(argv[2], argc == 4 ? argv[3] : NULL);
    }
    fprintf(stderr, "invalid harness invocation\n");
    return 1;
}
