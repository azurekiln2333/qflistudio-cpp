#ifndef QFLI_ANDROID_TOOLCHAIN_REQUEST_H
#define QFLI_ANDROID_TOOLCHAIN_REQUEST_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

#define QFLI_TOOLCHAIN_REQUEST_MAX_BYTES 65536u
#define QFLI_TOOLCHAIN_REQUEST_MAX_DEPTH 32u
#define QFLI_TOOLCHAIN_REQUEST_MAX_NODES 4096u
#define QFLI_TOOLCHAIN_REQUEST_MAX_ENTRIES 1024u
/* One decoded string may use the whole request ceiling. Raw JSON UTF-8 never
 * expands, and every \u escape shrinks, so decoded bytes stay at or below the
 * 64 KiB request bound. Field-specific limits are semantic, not lexical. */
#define QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES 65536u
#define QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES 4096u
#define QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES 240u
#define QFLI_TOOLCHAIN_REQUEST_MAX_ARGC 64u
#define QFLI_TOOLCHAIN_REQUEST_MAX_ARG_BYTES 16384u
#define QFLI_TOOLCHAIN_REQUEST_MAX_ARG_STRING_BYTES 4096u

typedef struct qfli_toolchain_request_value qfli_toolchain_request_value;
typedef struct qfli_toolchain_request_json qfli_toolchain_request_json;

typedef enum {
    QFLI_TOOLCHAIN_REQUEST_OK = 0,
    QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT,
    QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED,
    QFLI_TOOLCHAIN_REQUEST_WRITE_FAILED,
    QFLI_TOOLCHAIN_REQUEST_NOT_REGULAR,
    QFLI_TOOLCHAIN_REQUEST_WRONG_OWNER,
    QFLI_TOOLCHAIN_REQUEST_WRONG_MODE,
    QFLI_TOOLCHAIN_REQUEST_TOO_LARGE,
    QFLI_TOOLCHAIN_REQUEST_READ_FAILED,
    QFLI_TOOLCHAIN_REQUEST_NO_MEMORY,
    QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8,
    QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX,
    QFLI_TOOLCHAIN_REQUEST_DUPLICATE_KEY,
    QFLI_TOOLCHAIN_REQUEST_NON_INTEGER,
    QFLI_TOOLCHAIN_REQUEST_INTEGER_RANGE,
    QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED,
    QFLI_TOOLCHAIN_REQUEST_UNKNOWN_KEY,
    QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE,
    QFLI_TOOLCHAIN_REQUEST_INVALID_ENVELOPE,
    QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE,
    QFLI_TOOLCHAIN_REQUEST_INVALID_PATH,
    QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN
} qfli_toolchain_request_status;

typedef struct {
    qfli_toolchain_request_status status;
    size_t byte_offset;
} qfli_toolchain_request_error;

typedef enum {
    QFLI_TOOLCHAIN_REQUEST_NULL,
    QFLI_TOOLCHAIN_REQUEST_BOOLEAN,
    /* Any syntactically valid JSON number token, stored as exact lexical
     * text. Nothing is rounded, truncated or coerced during parsing. */
    QFLI_TOOLCHAIN_REQUEST_NUMBER,
    QFLI_TOOLCHAIN_REQUEST_STRING,
    QFLI_TOOLCHAIN_REQUEST_ARRAY,
    QFLI_TOOLCHAIN_REQUEST_OBJECT
} qfli_toolchain_request_value_type;

/* Integer suitability is decided from the accepted lexical token, never by
 * rejecting a number during syntax parsing. 1000.0, 1e3 and
 * 9223372036854775808 are all valid JSON numbers; only the first two are
 * non-integer tokens and the last is an integer beyond int64. */
typedef enum {
    QFLI_TOOLCHAIN_REQUEST_NUMBER_NONE = 0,
    QFLI_TOOLCHAIN_REQUEST_NUMBER_INTEGER,
    QFLI_TOOLCHAIN_REQUEST_NUMBER_NON_INTEGER,
    QFLI_TOOLCHAIN_REQUEST_NUMBER_OUT_OF_RANGE
} qfli_toolchain_request_number_kind;

/* Post-accept result of qfli_toolchain_request_validate. The driver has
 * already emitted `accepted`; any non-OK value becomes one structured error
 * frame (bad_request, or internal for the allocation failure) and no side
 * effect. */
typedef enum {
    QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK = 0,
    QFLI_TOOLCHAIN_REQUEST_SEMANTICS_BAD_REQUEST,
    QFLI_TOOLCHAIN_REQUEST_SEMANTICS_INTERNAL
} qfli_toolchain_request_semantics;

typedef struct {
    const char *protocol;
    const char *session_id;
    const char *action;
    const char *language;
    const char *project_root;
    const char *entry;
    const char *output_dir;
    const char *assets_root;
    int64_t timeout_ms;
    bool stdin_present;
    const char *const *argv;
    size_t argc;
    size_t argv_bytes;
    const char *package_name;
    const char *long_version_code;
    const char *abi;
    const char *manifest_sha256;
    const qfli_toolchain_request_value *options;
    const qfli_toolchain_request_value *lease;
    const qfli_toolchain_request_value *root;
} qfli_toolchain_request;

typedef struct {
    qfli_toolchain_request_json *json;
    /* Correlated fields are valid after a successful parse; the remaining
     * fields are filled only by a successful validate. */
    qfli_toolchain_request request;
    char **argv_storage;
    bool semantics_validated;
} qfli_toolchain_request_document;

/* Phase 1, strict syntax and correlation. Accepts one UTF-8 JSON object, at
 * most 64 KiB, and performs only the checks that must fail before `accepted`:
 * JSON grammar including any valid number token, strict UTF-8, duplicate
 * decoded keys at any depth, the parser resource ceilings (request bytes,
 * nesting, node and entry counts), the closed top-level key set, the closed
 * lease key set, the exact protocol literal, the canonical sessionId, and a
 * valid lease value whose ABI equals the compiled ABI from
 * qfli_toolchain_request_compiled_abi. It never rejects a semantic field such
 * as action, entry, timeoutMs, stdinPresent or argv, including their value
 * ceilings; those are all post-accept decisions. A valid escaped U+0000
 * survives this phase inside a semantic string; NUL is only rejected here in
 * protocol/session/lease values.
 *
 * OK means protocol, session and lease correlation is trusted: the driver may
 * emit `accepted`. Every other value is an uncorrelatable pre-accept
 * rejection: emit no stdout/JSONL, one fixed raw-stderr diagnostic, exit 2. */
qfli_toolchain_request_status qfli_toolchain_request_parse(
    const unsigned char *bytes, size_t length,
    qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error);

/* Phase 2, semantic validation, called only after `accepted`. Checks action,
 * language, all three absolute roots, the entry path (<=240 bytes, relative,
 * no colon), timeoutMs as an integer lexical token in 1000..120000,
 * stdinPresent as a boolean, argv as up to 64 strings of at most 4096 bytes
 * with at most 16384 aggregate bytes, and options as absent or an empty
 * object; any nonempty options object is bad_request. An embedded NUL in
 * entry, argv or any root path is bad_request here, never a syntax failure.
 * Fills the remaining request fields on success. error->status carries the
 * precise detail token when the result is BAD_REQUEST. */
qfli_toolchain_request_semantics qfli_toolchain_request_validate(
    qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error);

/* ABI this translation unit was compiled for, derived only from compiler
 * architecture macros: "arm64-v8a" or "x86_64". Never an environment
 * variable, command-line override or test hook. */
const char *qfli_toolchain_request_compiled_abi(void);

/* Open exactly one absolute request path without following any link. Every
 * ancestor directory is opened with O_PATH|O_DIRECTORY|O_NOFOLLOW, which needs
 * only search permission, so /data and /data/user succeed without read or list
 * permission. The final component is opened O_NOFOLLOW with O_NONBLOCK, so a
 * FIFO is rejected instead of blocking; O_NONBLOCK is cleared only after fstat
 * proves a regular file. The file must be regular, owned by the effective UID
 * and mode 0600. Platforms without O_PATH fail closed. Parsing covers phase 1
 * only; call qfli_toolchain_request_validate after `accepted`. */
qfli_toolchain_request_status qfli_toolchain_request_read_owned_file(
    const char *path, qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error);

void qfli_toolchain_request_destroy(qfli_toolchain_request_document *document);

qfli_toolchain_request_value_type qfli_toolchain_request_value_kind(
    const qfli_toolchain_request_value *value);
const qfli_toolchain_request_value *qfli_toolchain_request_object_get(
    const qfli_toolchain_request_value *object, const char *key);
size_t qfli_toolchain_request_array_size(
    const qfli_toolchain_request_value *array);
const qfli_toolchain_request_value *qfli_toolchain_request_array_at(
    const qfli_toolchain_request_value *array, size_t index);
const char *qfli_toolchain_request_string(
    const qfli_toolchain_request_value *value, size_t *length);
bool qfli_toolchain_request_boolean(
    const qfli_toolchain_request_value *value, bool *result);
/* Exact JSON number token text, without a sign rewrite or reformatting. */
const char *qfli_toolchain_request_number(
    const qfli_toolchain_request_value *value, size_t *length);
qfli_toolchain_request_number_kind qfli_toolchain_request_number_kind_of(
    const qfli_toolchain_request_value *value);
/* True only for a NUMBER value whose token is integer-form and in int64. */
bool qfli_toolchain_request_integer_i64(
    const qfli_toolchain_request_value *value, int64_t *result);

#ifdef __cplusplus
}
#endif

#endif
